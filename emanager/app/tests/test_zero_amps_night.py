"""31.12.2026: o 04:06, przy pełnej baterii, eManager wpisał 0 A, a potem brał to za „obecne ustawienia” na dwie doby: następna noc bez ładowania.
Tu cały program (Runner w trybie Sterowanie) pracuje w domu, w którym bateria robi tylko to, co NAPRAWDĘ jest wpisane w falowniku."""
import datetime as _d
import time as _time
from datetime import timedelta, timezone

import pytest
from house import CAP, INV, House, config, typical_days

from domplan.ha import apply as AP
from domplan.ha import live as LV
from domplan.ha.store import Store

UTC, M5 = timezone.utc, timedelta(minutes=5)
T0 = _d.datetime(2026, 12, 31, 6, 30, tzinfo=UTC)
SUN = {30: 2.0, 31: 2.3, 1: 8.0, 2: 3.0}                             # kWh: dziś pochmurno, jutro słońce (jak u Pawła)


class _Meta(type(_d.datetime)):
    def __instancecheck__(cls, x):
        return isinstance(x, _d.datetime)


class Zegar(_d.datetime, metaclass=_Meta):
    AT = T0

    @classmethod
    def now(cls, tz=None):
        return cls.AT.astimezone(tz) if tz else cls.AT.replace(tzinfo=None)


def sun(day):
    return [SUN.get(day, 2.0) / 9 if 20 <= i < 29 else 0.0 for i in range(48)]


class Dom(House):
    """Historia jak w House, a od T0 bateria według nastaw: 0 A = nie ładuje, w oknie nie oddaje, poza oknem zasila dom."""

    def __init__(self, soc=100.0, amps=0.0, odmowa=False, dni_zuzycie=15.0):
        super().__init__({t: v for t, v in typical_days(T0 + timedelta(days=1), days=16, use=dni_zuzycie).items() if t < T0.replace(tzinfo=None)},
                         lambda now, d0: sun(d0.day), soc=60.0)
        self.now, self.level, self.odmowa, self.zapisy, self.pobor = T0, soc, odmowa, [], 0.0
        self.nast = {"number.a": amps, "number.d": 62.5, "number.sh": 1.0, "number.sm": 0.0, "number.eh": 8.0, "number.em": 0.0}
        self.use = {t.time(): v[0] for t, v in typical_days(T0, days=2, use=dni_zuzycie).items()}
        self.rows.append((T0, {**self.rows[-1][1], "sensor.soc": round(soc)}))

    def krok(self):
        n, t = self.nast, self.now
        h = t.hour + t.minute / 60
        ld = 2000 * self.use[t.replace(minute=t.minute // 30 * 30, tzinfo=None).time()]
        pv = 2000 * sun(t.day)[t.hour * 2 + t.minute // 30]
        okno = n["number.sh"] + n["number.sm"] / 60 <= h < n["number.eh"] + n["number.em"] / 60
        if pv > ld:
            bat = min(pv - ld, 3200) if self.level < 100 else 0.0
        elif okno:
            bat = min(n["number.a"] * 52, 3000) if self.level < 100 else 0.0
            self.pobor += bat / 12000
        else:
            bat = -min((ld - pv) / .9, 3000) if self.level > 10 else 0.0
        self.level = min(100.0, max(10.0, self.level + (bat * .85 if bat > 0 else bat / .93) / 12000 / CAP * 100))
        last = self.rows[-1][1]
        z = t.hour == t.minute == 0
        siec = ld - pv + bat
        self.rows.append((t, {**last, "sensor.load": ld, "sensor.pv": pv, "sensor.soc": round(self.level), "sensor.bat": bat, "sensor.bms": 200,
                              "sensor.imp": round((0 if z else last["sensor.imp"]) + max(0, siec) / 12000, 3), "sensor.exp": round((0 if z else last["sensor.exp"]) + max(0, -siec) / 12000, 3)}))

    def states(self):
        st = super().states()
        for k, v in self.nast.items():
            st[k] = {"entity_id": k, "state": str(v), "attributes": {"min": 0, "max": 62.5 if k in ("number.a", "number.d") else 59, "step": .5 if k in ("number.a", "number.d") else 1}}
        return st

    def state(self, e):
        return self.states().get(e)

    def set_number(self, e, v, confirmed=False):
        assert confirmed and e in self.nast, e
        self.zapisy.append((self.now, e, float(v)))
        if not self.odmowa:
            self.nast[e] = float(v)

    def notify_services(self):
        return []

    def registry(self):
        return {}


def przebieg(mp, dom, ryzyko, do, od=None, co=30, log=None):
    """Program przelicza plan co `co` minut (i po każdym zapisie), dom żyje co 5 minut. Zwraca plany z ekranu: {czas: tabela półgodzin}."""
    mp.setattr(LV, "datetime", Zegar)
    mp.setattr(AP.verify_writes, "__defaults__", (.05, .01, None, 0.0))        # odczyt kontrolny jak w programie, tylko szybciej
    s, plany = Store(None), {}
    s.set_control({**s.control_copy(), "tryb": "sterowanie", "przycisk": True, "urzadzenia": {"falownik": True}})
    s.set_replay({"autostrojenie": {"ryzyko": ryzyko}, "policzono": "2099-01-01T00:00", "dni": []})
    r = LV.Runner(config("pl", risk="auto"), dom, co, publish=False, store=s, log=log or (lambda *_: None))
    r.maybe_replay = r.maybe_tariffs = lambda *a, **k: None
    while dom.now < do:
        Zegar.AT = dom.now
        if (od is None or dom.now >= od) and (dom.now.minute % co == 0 or s.wake.is_set()):
            s.wake.clear()
            assert r.run_now() and not s.last_error, s.last_error
            plany[dom.now] = s.latest
            _time.sleep(.12)                                          # odczyt kontrolny po zapisie działa w tle
        dom.krok()
        dom.now += M5
    return plany, s


def dom_o(godzina, soc, **k):
    d = Dom(**k)
    d.now, d.level = T0 + timedelta(hours=godzina), soc
    d.rows[-1] = (d.now, {**d.rows[-1][1], "sensor.soc": round(soc)})
    return d


def noc(snap, dzien):
    """Półgodziny taniej nocy danego dnia z tabeli na zakładce Plan (te same liczby rysuje wykres)."""
    return [p for p in snap["plan"] if str(p["t"])[8:10] == dzien and 1 <= int(str(p["t"])[11:13]) < 8]


@pytest.mark.parametrize("ryzyko", ["bold", "balanced"])
def test_dull_tomorrow_the_battery_charges_tonight(monkeypatch, ryzyko):
    monkeypatch.setitem(SUN, 1, 1.0)
    dom = dom_o(16.5, 49.0)                                               # 23:00
    plany, _ = przebieg(monkeypatch, dom, ryzyko, T0 + timedelta(hours=25, minutes=30))      # do 08:00
    prad = [(t, v) for t, e, v in dom.zapisy if e == "number.a"]
    assert prad and prad[0][1] == 62.5 and prad[0][0] < T0.replace(hour=1) + timedelta(days=1), dom.zapisy     # pełny prąd przed 01:00
    assert (dom.nast["number.sh"], dom.nast["number.eh"]) == (1, 8) and len(dom.zapisy) <= 2
    first = noc(next(iter(plany.values())), "01")
    assert any(p["stan"] == "charge" for p in first) and first[-1]["bateria"] > 80                             # tabela i wykres
    assert dom.level > 80 and dom.pobor > 7, (dom.level, dom.pobor)                                            # bateria naprawdę


def test_sunny_tomorrow_the_plan_never_leaves_both_nights_at_zero(monkeypatch):
    """Pogoda jak na zrzucie Pawła: jutro dużo słońca. Od 08:30 druga noc jest cała na wykresie i musi mieć ładowanie albo zapas z pierwszej,
    a gdy przychodzi, bateria naprawdę się ładuje."""
    dom = dom_o(2.0, 99.0)                                                # 08:30
    plany, _ = przebieg(monkeypatch, dom, "bold", T0 + timedelta(hours=49, minutes=30), co=30)
    for t, x in plany.items():
        if t < T0 + timedelta(hours=18):
            a, b = noc(x, "01"), noc(x, "02")
            assert any(p["stan"] == "charge" for p in a + b), t
            assert b[-1]["bateria"] > 40, (t, b[-1]["bateria"])           # na zrzucie: 20 %
    druga = [p for p in dom.rows if p[0] >= T0.replace(hour=0) + timedelta(days=2)]
    assert dom.nast["number.a"] == 62.5 or dom.pobor > 7
    assert max(v["sensor.soc"] for _, v in druga) > 75 and dom.pobor > 7, dom.zapisy
    assert len(dom.zapisy) <= 4, dom.zapisy


def test_when_the_inverter_refuses_the_user_is_told(monkeypatch):
    """Awaria: Solis nie przyjmuje prądu. eManager nie może udawać, że ładowanie jest ustawione, ani próbować bez końca."""
    monkeypatch.setitem(SUN, 1, 1.0)
    dom, powiadomienia = dom_o(16.5, 49.0, odmowa=True), []
    monkeypatch.setattr(LV.Runner, "notice", lambda self, klucz, pl, en, *a, **k: powiadomienia.append((klucz, pl)))
    przebieg(monkeypatch, dom, "balanced", T0 + timedelta(hours=20))      # do 02:30
    assert any(k.startswith("auto_blad:") and "NIE potwierdził" in pl for k, pl in powiadomienia), powiadomienia
    assert 1 <= len(dom.zapisy) <= 4, dom.zapisy                          # najwyżej dwie próby na dobę (31.12 i 1.01)
    assert dom.nast["number.a"] == 0 and dom.pobor == 0


def test_a_full_battery_in_the_cheap_hours_is_left_alone(monkeypatch):
    """Pytanie Pawła: po co 0 A, skoro pełna bateria w oknie i tak stoi? Zapis z 31.12. o 04:06 nic nie dawał, a zepsuł następną noc."""
    for d in (30, 31, 1, 2):
        monkeypatch.setitem(SUN, d, 22.0)                                 # tyle słońca, że plan naprawdę nie chce ładować z sieci
    dom = dom_o(21.0, 100.0, amps=62.5)                                   # 03:30, pełna
    plany, _ = przebieg(monkeypatch, dom, "bold", T0 + timedelta(hours=27))                  # do 09:30
    assert not any(p["stan"] == "charge" for p in noc(plany[max(plany)], "02"))
    assert not dom.zapisy, dom.zapisy


def test_zero_amps_still_stops_a_battery_that_is_not_full():
    """Solis nie ma własnego celu w %, więc ładowanie do 80 % kończy właśnie 0 A."""
    from datetime import time

    from domplan.ha.adapter import ReadOnlyHAAdapter
    from domplan.model import BatteryState, Slot, SlotPlan
    now = _d.datetime(2027, 1, 1, 4, 6)
    for soc, kiedy in ((.8, 1), (1.0, 2)):                                # 80 %: jeszcze tej nocy; 100 %: dopiero przed następną
        a = ReadOnlyHAAdapter(INV, (time(1), time(8)))
        a.read({"number.a": {"state": "62.5", "attributes": {"max": 62.5}}, "number.d": {"state": "62.5"}, "number.sh": {"state": "1"}, "number.sm": {"state": "0"},
                "number.eh": {"state": "8"}, "number.em": {"state": "0"}})
        t = [now.replace(minute=0) + k * timedelta(minutes=30) for k in range(96)]
        plan = [SlotPlan(Slot(x, 0, .3, 17.82 if 1 <= x.hour < 8 else 37.27, 10), BatteryState.NORMAL, soc * CAP, soc * CAP, 0, 0, 0, 0) for x in t]
        at, ch = a.ahead(now, plan, CAP)
        assert [c.what for c in ch if c.needed] == ["chg.tou_zero"] and at.day == kiedy, (soc, at)
