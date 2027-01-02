"""2.01.2027, 02:00: alarm „ładuje się z sieci poza planem” przyszedł 3 minuty przed tym, jak eManager sam wpisał 0 A.
Dom z test_zero_amps_night (bateria robi tylko to, co jest w falowniku), a obok prawdziwy strażnik co minutę."""
import time as _time
from datetime import datetime, timedelta

import pytest
from test_zero_amps_night import SUN, T0, UTC, Dom, Zegar, dom_o
from house import config

from domplan.ha import apply as AP
from domplan.ha import live as LV
from domplan.ha import zatrzymanie as ZA
from domplan.ha.flow import Watchdog
from domplan.ha.store import Store

M = timedelta(minutes=1)
NOC = datetime(2027, 1, 1, tzinfo=UTC)


class Noc:
    """Runner w trybie Sterowanie minuta po minucie: przeliczenia co `co` minut (i na żądanie), strażnik co minutę."""

    def __init__(self, mp, co=5, soc=70.0, od="01:31", tryb="sterowanie", uparta=False, **k):
        mp.setattr(LV, "datetime", Zegar)
        mp.setattr(AP.verify_writes, "__defaults__", (.05, .01, None, 0.0))
        mp.setitem(SUN, 1, 8.0)
        self.co, self.uparta, self.alarmy, self.zle, self.brak = co, uparta, [], [], ()
        self.d = dom_o(18.0, soc, amps=62.5, **k)
        self.d.now = NOC.replace(hour=int(od[:2]), minute=int(od[3:]))
        self.d.rows[-1] = (self.d.now, self.d.rows[-1][1])
        self.s = Store(None)
        self.s.set_control({**self.s.control_copy(), "tryb": tryb, "przycisk": True, "urzadzenia": {"falownik": True}})
        self.s.set_replay({"autostrojenie": {"ryzyko": "balanced"}, "policzono": "2099-01-01T00:00", "dni": []})
        self.stany = self.d.states
        self.d.states = self.widok
        cfg = config("pl", risk="auto")
        cfg.entities.inverter = {**cfg.entities.inverter, "moc_sieci_falownik": "sensor.grid"}
        self.r = LV.Runner(cfg, self.d, co, publish=False, store=self.s, log=self.log)
        self.r.maybe_replay = self.r.maybe_tariffs = lambda *a, **k: None
        self.r.local_now = lambda: self.d.now.replace(tzinfo=None)         # jak w programie: czas domu bez strefy
        self.wd, self.bat = Watchdog(), 0.0

    def log(self, m):
        if "błąd" in str(m) or "BŁĄD" in str(m):
            self.zle.append(m)

    def widok(self):
        st = self.stany()
        w = st["sensor.bat"]["attributes"]
        st["sensor.bat"] = {**st["sensor.bat"], "state": str(round(self.bat))}
        st["sensor.grid"] = {"entity_id": "sensor.grid", "state": str(round(-(350 + self.bat))), "attributes": w}
        for e in self.brak:
            st[e] = {**st[e], "state": "unavailable"}
        return st

    def moc(self):
        n, t = self.d.nast, self.d.now
        okno = n["number.sh"] <= t.hour < n["number.eh"]
        return 3040.0 if okno and self.d.level < 100 and (n["number.a"] > 0 or self.uparta) else 0.0 if okno else -350.0

    def do(self, h, m=0, co_minute=None):
        end = NOC.replace(hour=h, minute=m)
        while self.d.now < end:
            t = Zegar.AT = self.d.now
            self.bat = self.moc()
            if co_minute:
                co_minute(self)
            if (t.hour * 60 + t.minute) % self.co == 1 % self.co or self.s.wake.is_set() or not self.s.latest:
                self.s.wake.clear()
                self.r._last_event = -1e9
                assert self.r.run_now() and not self.s.last_error, self.s.last_error
                _time.sleep(.12)
                self.bat = self.moc()
            a = self.r.watch_once(self.wd, self.r.local_now())
            if a:
                self.alarmy.append((t.strftime("%H:%M"), a["klucz"], a["od"]))
            self.d.level = min(100.0, max(10.0, self.d.level + (self.bat * .85 if self.bat > 0 else self.bat / .93) / 60000 / 20.2 * 100))
            last = self.d.rows[-1][1]
            self.d.rows.append((t, {**last, "sensor.soc": round(self.d.level), "sensor.bat": self.bat, "sensor.load": 350, "sensor.pv": 0}))
            self.d.now += M
        assert not self.zle, self.zle[:2]
        return self

    def zera(self):
        return [t for t, e, v in self.d.zapisy if e == "number.a" and v == 0]


@pytest.mark.parametrize("co", [5, 30, 240])
def test_no_alarm_and_the_charge_ends_within_minutes(monkeypatch, co):
    n = Noc(monkeypatch, co=co).do(4)
    assert n.zera(), (n.d.zapisy, n.d.level)                                       # plan kończy ładowanie w środku taniej nocy
    assert not n.alarmy, n.alarmy
    stop = n.zera()[0]
    plan = next(p["t"] for p in n.s.latest["plan"]) if n.s.latest else ""
    assert n.d.level < 97, (n.d.level, plan)                                       # bateria stanęła na poziomie z planu, a nie ładuje się do pełna
    assert stop.hour < 7
    n.czas_stop = stop


def snap(t, stan="normal", zmiany=("chg.tou_zero",), gain=35.7, **k):
    return {"czas": t, "plan": [{"t": f"2027-01-01T{h:02}:{m}", "stan": "charge" if h < 2 else stan} for h in range(24) for m in ("00", "30")],
            "zmiany": [{"klucz": z, "powinno": 0.0} for z in zmiany], "oszczednosc_p": gain, **k}


class Straz(Noc):
    """Ten sam dom i strażnik, ale plan podany z góry – do awarii, których prawdziwy plan sam nie wywoła."""

    def __init__(self, mp, plan, **k):
        super().__init__(mp, co=10_000, od="01:50", soc=70.0, **k)
        self.plan = plan

    def do(self, h, m=0, co_minute=None):
        def krok(s):
            s.s.latest = s.plan(s.d.now)
            s.s.wake.clear()
            if co_minute:
                co_minute(s)
        return super().do(h, m, krok)


def swiezy(**k):
    return lambda t: snap(f"{t:%Y-%m-%dT%H:%M}", **k)


def wpis(t, wynik="ok", stan="potwierdzone", ustaw=0.0):
    return {"id": f"w{t}", "czas": f"2027-01-01T{t}", "zrodlo": "auto", "wynik": wynik, "zmiany": [{"rola": AP.TOU_ROLE, "encja": "number.a", "stan": stan, "ustaw": ustaw, "bylo": 62.5}]}


def test_refused_write_alarms_at_once(monkeypatch):
    n = Straz(monkeypatch, swiezy())
    n.s.add_write(wpis("02:00:00", "blad", "blad"))
    n.do(2, 10)
    assert n.alarmy[0] == ("02:02", ZA.KLUCZ, "02:00")


def test_inverter_says_zero_but_keeps_charging(monkeypatch):
    def zero(s):
        if s.d.now.strftime("%H:%M") == "02:06":
            s.d.nast["number.a"] = 0.0
            s.s.add_write(wpis("02:06:00"))
    plan = lambda t: swiezy(zmiany=() if t.strftime("%H:%M") >= "02:06" else ("chg.tou_zero",))(t)      # noqa: E731 – 0 A już jest, nic do zmiany
    n = Straz(monkeypatch, plan, uparta=True).do(2, 30, zero)
    assert "02:11" <= n.alarmy[0][0] <= "02:14" and n.alarmy[0][2] == "02:00", n.alarmy[:1]


def test_stuck_stop_alarms_after_twenty_minutes_with_the_true_start(monkeypatch):
    n = Straz(monkeypatch, swiezy()).do(2, 40)
    assert "02:20" <= n.alarmy[0][0] <= "02:23" and {a[2] for a in n.alarmy} == {"02:00"}, n.alarmy[:1]


# ---- 0 A z nocy znika minutę po taniej taryfie, żeby awaria w ciągu dnia nie zabrała następnego ładowania ----
def rano(mp, zapis=None, prad=0.0, plan=()):
    n = Straz(mp, swiezy(zmiany=plan))
    n.d.now, n.uwagi = NOC.replace(hour=7, minute=55), []
    n.d.nast["number.a"] = prad
    n.r.notice = lambda k, pl, en: n.uwagi.append((n.d.now.strftime("%H:%M"), k.split(":")[0]))
    n.s.add_write(zapis or wpis("02:05:00"))
    n.do_ = lambda h, m, f=None: (n.do(h, m, f), _time.sleep(.3))[0]
    return n


def prady(n):
    return [(t.strftime("%H:%M"), v) for t, e, v in n.d.zapisy if e == "number.a"]


def test_usual_current_is_back_at_eight_oh_one(monkeypatch):
    n = rano(monkeypatch).do_(8, 20)
    assert prady(n) == [("08:01", 62.5)] and n.d.nast["number.a"] == 62.5 and [k for _, k in n.uwagi if k != "auto_licznik"] == ["auto"], (prady(n), n.uwagi)


def test_users_own_current_comes_back_and_their_own_zero_stays(monkeypatch):
    z = wpis("02:05:00")
    z["zmiany"][0]["bylo"] = 40.0
    assert prady(rano(monkeypatch, z).do_(8, 5)) == [("08:01", 40.0)]
    assert not prady(rano(monkeypatch, {**wpis("02:05:00"), "zrodlo": "przycisk", "reczne": True}).do_(8, 20))      # zero wpisane przez użytkownika
    assert not prady(rano(monkeypatch, wpis("08:00:30")).do_(8, 20))                                                # zero już na następną noc


def test_no_connection_at_eight_retries_and_tells(monkeypatch):
    def przerwa(s):
        s.brak = ("number.a",) if s.d.now.strftime("%H:%M") < "08:40" else ()
    n = rano(monkeypatch).do_(8, 50, przerwa)
    assert prady(n) == [("08:40", 62.5)] and next(x for x in n.uwagi if x[1] == "prad_powrot")[0] == "08:16", (prady(n), n.uwagi)


def test_refusing_inverter_is_retried_less_and_less_often(monkeypatch):
    n = rano(monkeypatch)
    n.d.odmowa = True
    n.do_(9, 0, lambda s: _time.sleep(.02))
    assert 3 <= len(prady(n)) <= 5 and "prad_powrot" in [k for _, k in n.uwagi] and "auto" not in [k for _, k in n.uwagi], (prady(n), n.uwagi)


# ---- karta „Zmiana jest już zaplanowana” (zdjęcie Pawła z 05:05: „today after 11:00”) ----
@pytest.mark.parametrize("czyje,od", [("auto", "08:01"), ("reczne", "11:00")])
def test_card_says_when_the_current_really_comes_back(monkeypatch, czyje, od):
    n = Noc(monkeypatch, od="05:01", soc=80.0)
    n.d.nast["number.a"] = 0.0
    n.s.add_write(wpis("02:05:00") | ({"zrodlo": "przycisk", "reczne": True} if czyje == "reczne" else {}))
    x = n.do(5, 3).s.latest["pozniej"]
    assert [z["klucz"] for z in x["zmiany"]] == ["chg.tou_current"] and (x["od"][8:], x["czas"][8:]) == ("01T" + od, "02T01:00"), x


def test_card_keeps_the_plan_time_in_other_cases(monkeypatch):
    n = Noc(monkeypatch)
    t, termin, k = n.d.now.replace(hour=5), n.d.now.replace(day=2, hour=1), ["chg.tou_current"]
    n.s.add_write(wpis("02:05:00"))
    kiedy = lambda *a: ZA.kiedy_wroci(n.s, n.r.cfg, *a)                            # noqa: E731
    assert kiedy(t, k, termin).strftime("%d %H:%M") == "01 08:01"
    assert kiedy(t, ["chg.window", *k], termin) is None and kiedy(t, k, t.replace(hour=7)) is None
    n.s.set_control({**n.s.control_copy(), "tryb": "doradca"})
    assert kiedy(t, k, termin) is None
