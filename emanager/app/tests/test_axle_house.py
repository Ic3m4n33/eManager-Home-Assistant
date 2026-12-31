"""Cały dom w dniu wezwania Axle: słońce, auto, grzałka, pompa, sprzedaż, zerwane połączenia i restart, na każdej marce, która oddaje prąd.

Zasady z test_whole_house.py obowiązują tak samo. Do tego: eManager oddaje prąd tylko w wezwaniu, a gdy falownikiem steruje Axle, nie zapisuje w nim nic."""
import random
from datetime import timedelta

import pytest
from test_axle import LOST, axle, feed
from test_battery_export import BRANDS, NAME
from test_battery_export_house import AMP, WIN
from test_more_inverters import INW
from test_whole_house import DAY, M, Dom, check
from test_whole_house_inverters import SPRZ, Inny, zostaly

from domplan.ha import devices as DV
from domplan.ha import sterowniki as SW

h = lambda x: DAY + timedelta(hours=x)      # noqa: E731


class Wezwanie:
    """Dokłada do domu urządzenie Axle z jednym wezwaniem."""

    def wezwij(self, mp, seed, kto, awarie=True, poziom=30, start=None):
        R = random.Random(seed + 5000)
        self.kto_ax, a = kto, start or R.randrange(24, 43) / 2
        self.ax_od, self.ax_do = a, a + R.choice([.5, 1, 1, 2])
        self.ax_znane, self.ax_poziom = a - R.choice([2, 6, 20]), poziom
        self.ax_brak = (lambda x: (x, x + R.uniform(.1, 1.5)))(R.uniform(a - 1, a + 1)) if awarie and R.random() < .4 else (99, 99)
        self.licz_brak = (lambda x: (x, x + R.uniform(.05, .6)))(R.uniform(a - .3, a + 1)) if awarie and R.random() < .3 else (99, 99)
        dom = DV.all_devices()
        mp.setattr("domplan.ha.devices.all_devices", lambda *_: [*dom, axle(kto, poziom)])
        if kto == "axle":
            self.obcy = (h(a) - 11 * M, h(self.ax_do) + 32 * M)
            self.nacisk = h(self.press) if self.press else self.nacisk
        self.boot()

    def states(self):
        out, t = super().states(), self.hour()
        f = LOST if self.ax_brak[0] <= t < self.ax_brak[1] else feed(h(self.ax_od), h(self.ax_do)) if self.ax_znane <= t < self.ax_do else feed(None, None)
        if self.licz_brak[0] <= t < self.licz_brak[1]:
            out["sensor.grid"] = {**out["sensor.grid"], "state": "unavailable"}
        return out | {e: {"entity_id": e, "attributes": {}, **s} for e, s in f.items()}

    def w_oknie(self, przed=0.0, po=0.0):
        return [r for r in self.rows if self.ax_od - przed <= (r[0] - DAY).total_seconds() / 3600 < self.ax_do + po]

    def zapisy(self, przed, po):
        """Zapisy do falownika (nie do auta, grzałki ani pompy) w tym czasie."""
        obce = ("number.car", "number.car2", "select.eddi", "boost", "box")
        return [x for x in self.log if h(self.ax_od - przed) <= x[0] < h(self.ax_do + po) and x[1] not in obce]


class Solis(Wezwanie, Dom):
    """W trybie „axle” godziny rozładowania wpisuje do Solisa samo Axle: 2 minuty przed wezwaniem, a czyści je kilka minut po nim."""
    zapis_axle = False

    def flows(self):
        if self.kto_ax == "axle" and not self.dead:
            t, on = self.hour(), self.ax_od - .03 <= self.hour() < self.ax_do + .08
            if on != self.zapis_axle:
                self.zapis_axle = on
                a, b = int(self.ax_od * 60), int(self.ax_do * 60)
                self.v |= dict(zip(WIN, map(str, (a // 60, a % 60, b // 60, b % 60) if on else (0, 0, 0, 0))))
        return super().flows()

    kto_ax = "wyl"


@pytest.mark.parametrize("kto", ["emanager", "axle"])
@pytest.mark.parametrize("seed", range(24))
def test_a_day_with_an_event(monkeypatch, seed, kto):
    w = Solis(monkeypatch, 700 + seed, ("proba", "sterowanie")[seed % 2], ("oplacalnosc", "auto", "woda")[seed % 3], exp=(5.0, 14.5, 20.0)[seed // 3 % 3])
    w.wezwij(monkeypatch, seed, kto)
    w.day()
    check(w, 24)
    if kto == "axle":
        assert not w.zapisy(.16, .49), "falownikiem steruje Axle, a eManager też w nim zapisuje"
    else:
        assert min([l for r, l in zip(w.rows, w.levels) if r[7]], default=100) > 28.5, "poniżej ustawionego poziomu"


def test_the_event_really_exports_and_the_house_stands_still(monkeypatch):
    """Zabezpieczenie testu: naładowana bateria naprawdę oddaje prąd, a auto i grzałka, które chwilę wcześniej pracowały, stoją."""
    for kto in ("emanager", "axle"):
        w = Solis(monkeypatch, 1, "sterowanie", faults=False)
        w.peak, w.clouds, w.spikes, w.press, w.tank_max, w.soc, w.block, w.plug = 5000, [], set(), None, 99, 95.0, ("00:00", "00:00", 50), (12, 20)
        w.wezwij(monkeypatch, 1, kto, awarie=False, start=14)
        w.ax_do = 16
        w.day()
        check(w)
        r = w.w_oknie(-.1)
        assert sum(x[7] for x in r) > 100 and max(x[3] + x[4] for x in r) < 100
        assert any(x[3] + x[4] > 100 for x in w.w_oknie(1) if x[0] < h(13.9))
        k, = w.store.sale_copy()["axle_historia"]
        assert k["kwh"] == pytest.approx(sum(max(0, -x[6]) for x in w.w_oknie()) / 60000, rel=.05) and k["kwh"] > 2


STARE = [b for b in BRANDS if b not in SPRZ.values() and not b.startswith("solis")]


class Stary(Wezwanie, Dom):
    """Marki z test_battery_export.py w całym domu: bateria oddaje prąd, gdy falownik ma wszystkie ustawienia oddawania."""

    def __init__(self, mp, seed, brand, **k):
        from test_battery_export import Rig
        self.g = Rig(mp, brand)
        super().__init__(mp, seed, **k)
        mp.setattr(SW, "inverter_entities", lambda *a: self.g.es)
        if brand == "givenergy_givtcp":
            dom = DV.all_devices()
            mp.setattr("domplan.ha.devices.all_devices", lambda *_: [*dom, {"id": "f", "kategoria": "falownik", "marka": brand, "parametry": {}, "encje": {"gt_ladowanie_start": "select.givtcp_ab_charge_start_time_slot_1"}}])
        self.cfg.inverter_brand, self.cfg.charge_w, self.press = NAME.get(brand, brand), 3000, None
        self.cfg.entities.inverter = {"moc_sieci_falownik": "sensor.grid"}
        self.boot()

    def sell_on(self):
        jest = lambda e, v: str(self.g.st[e]["state"]) == v if e.split(".")[0] in ("select", "switch") and "time_slot" not in e else e.startswith("number.s") or str(self.g.st[e]["state"]) != self.g.first[e]      # noqa: E731
        return self.soc > 10 and all(jest(e, v) for e, v in self.g.on.items())

    def states(self):
        out = super().states()
        return out | {e: {"entity_id": e, "attributes": s.get("attributes") or {}, "state": "unavailable" if self.dead else s["state"]} for e, s in self.g.st.items() if e != "sensor.soc"}

    def inverter_call(self, dom, srv, data, confirmed=False, timeout=None):
        assert not self.dead
        self.log.append((self.now, data.get("entity_id", srv), srv))
        self.g.inverter_call(dom, srv, data, confirmed)

    def set_givtcp(self, e, v, confirmed=False):
        self.log.append((self.now, e, v))
        self.g.set_givtcp(e, v, confirmed)


@pytest.mark.parametrize("kto", ["emanager", "axle"])
@pytest.mark.parametrize("seed", range(3))
@pytest.mark.parametrize("brand", STARE)
def test_a_day_with_an_event_on_this_inverter(monkeypatch, brand, seed, kto):
    w = Stary(monkeypatch, 800 + 7 * seed + STARE.index(brand), brand, share=("proba", "sterowanie")[seed % 2], exp=(5.0, 20.0)[seed // 2])
    if not seed:
        w.soc, w.block, w.gone, w.crash = 95.0, ("00:00", "00:00", 50), (99, 99), None
    w.wezwij(monkeypatch, seed, kto, awarie=bool(seed))
    w.day()
    check(w, 24)
    zostalo = w.g.restored()
    if brand == "sigenergy" and w.g.st["switch.e"]["state"] == "off":
        zostalo.pop("select.m", None)                             # bez zdalnego sterowania ten tryb nic nie robi
    assert zostalo == {}, "ustawienia falownika nie wróciły"
    if kto == "axle":
        assert not w.zapisy(.16, .49)
    elif not seed:
        assert sum(r[7] for r in w.w_oknie()) > 15


class Nowy(Wezwanie, Inny):
    pass


@pytest.mark.parametrize("kto", ["emanager", "axle"])
@pytest.mark.parametrize("seed", range(3))
@pytest.mark.parametrize("typ", INW)
def test_a_day_with_an_event_on_the_new_brands(monkeypatch, typ, seed, kto):
    w = Nowy(monkeypatch, 950 + 13 * seed + list(INW).index(typ), typ, share=("proba", "sterowanie")[seed % 2], exp=(5.0, 20.0)[seed // 2])
    if not seed:
        w.block, w.gone, w.crash = ("00:00", "00:00", 50), (99, 99), None
    w.wezwij(monkeypatch, seed, kto, awarie=bool(seed), start=None if seed else 15)      # przy seed 0 zaraz po ładowaniu z sieci
    w.day()
    check(w, 24)
    assert not zostaly(w), "ustawienia falownika nie wróciły"
    if kto == "axle":
        assert not w.zapisy(.16, .49)
    elif not seed and w.po_poludniu:
        assert sum(r[7] for r in w.w_oknie()) > (15 if typ in SPRZ else -1)
    if typ not in SPRZ:
        assert not any(r[7] for r in w.rows)


def test_silent_charger_during_an_axle_event_does_not_touch_the_inverter(monkeypatch):
    """Ładowarka przestaje odpowiadać tuż przed wezwaniem, którym steruje Axle: tryb bezpieczny ładowarki nie zapisuje nic do falownika."""
    from domplan.ha import ev as EV
    from domplan.ha import wezwania as WZ
    from test_zaptec import H, DZIEN
    h = H(grid=3000.0)
    h.cfg.entities.inverter = {"max_prad_rozladowania": "number.d"}
    zapisy = []
    h.state, h.set_number = lambda e: {"state": "50"}, lambda e, v, confirmed=False: zapisy.append((e, v))
    monkeypatch.setattr(WZ, "zajety", lambda s, n: True)
    EV.charge_now(h.s, True, DZIEN)
    for k in range(4):
        h.krok(DZIEN + k * M)
    h.flow.update(bateria=-3000, dom=8000)
    for k in h.st:
        h.st[k] = {**h.st[k], "state": "unavailable"}
    for k in range(4, 15):
        h.krok(DZIEN + k * M)
    assert zapisy == [] and any("ev_lacznosc" in n[0] for n in h.notes), (h.s.ev_copy(), h.notes)
    monkeypatch.setattr(WZ, "zajety", lambda s, n: False)                      # po wezwaniu bateria znów jest chroniona
    h.krok(DZIEN + 16 * M)
    assert zapisy == [("number.d", 0)]
