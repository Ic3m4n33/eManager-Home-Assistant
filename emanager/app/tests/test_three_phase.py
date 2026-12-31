"""Auto trójfazowe na słońcu: te same ampery to trzy razy więcej prądu. Auto nie może brać więcej, niż dają panele, u żadnej marki ładowarki."""
from datetime import datetime, time, timedelta
from types import SimpleNamespace as NS

import pytest

from domplan.ha import autoplan as AP
from domplan.ha import drivers as DR
from domplan.ha import ev as EV
from domplan.ha import ladowarki as LA
from domplan.ha import rozdzielacz as RZ
from domplan.ha.store import Store
from test_whole_house import DAY, Dom, check
from test_zaptec import zaptec

T0, M = datetime(2026, 6, 10, 9), timedelta(minutes=1)
MARKI = ("ocpp", "wallbox", "hypervolt", "zaptec_go2")


@pytest.fixture(autouse=True)
def _clean():
    yield
    DR.set_registry({})


class Dach:
    """Panele, dom 400 W i jedno auto; moc auta z chmury producenta jest spóźniona o dwie minuty."""

    def __init__(self, marka="ocpp", fazy=3, share=True, maks=16, miernik=True):
        self.marka, self.fazy, self.share, self.maks, self.auto, self.log, self.now = marka, fazy, share, maks, True, [], T0
        self.lim, self.on, self.hist, self.koniec = 32.0 if marka != "ocpp" else 0.0, marka == "ocpp", [], None
        E = {"limit_pradu": "number.x_maximum_current" if marka == "ocpp" else "number.x", "stan": "sensor.s", "sterowanie": "switch.x", "moc": "sensor.w"}
        self.st0 = {}
        if marka == "zaptec_go2":
            self.st0, reg, by = zaptec()
            DR.set_registry(reg)
            E = {"limit_pradu": by["charger_max_current"], "stan": by["charger_operation_mode"], "sterowanie": by["charger_operation_mode:switch"], "moc": by["total_charge_power"]}
            self.inst, self.przydz = by["available_current"], by["charge_current_set"]
        if not miernik:
            E.pop("moc")
        self.E, self.d = E, {"id": "ev", "kategoria": "ev", "marka": marka, "encje": E, "parametry": {"slonce": True}}
        self.s = Store(None)
        self.ctl = {"tryb": "sterowanie", "urzadzenia": {"ev": True}, "nadwyzka": {"tryb": "sterowanie", "kolejnosc": "auto"}}
        self.s.control_copy = lambda: dict(self.ctl)
        self.s.latest = {"plan": [{"t": (T0 + k * 30 * M).strftime("%Y-%m-%dT%H:%M"), "cena": 25.0 if k > 2 else 24.0, "cena_eks": 5.0, "bateria": 100, "eksport": 1.0, "tanie": False} for k in range(-20, 40)]}
        self.cfg = NS(entities=NS(soc="sensor.soc", inverter={}, oil_litres=None), cheap_window=(time(1), time(5)), main_fuse_a=60, battery_min_pct=10)

    def w(self):
        a = min(self.lim, self.maks) if self.on and self.lim >= 6 and self.auto else 0
        return min(a * 230.0 * self.fazy, self.koniec or 1e9)

    def set_number(self, e, v, confirmed=False):
        self.lim = float(v)
        self.log.append((self.now, float(v)))

    def charger_call(self, dom, svc, x, confirmed=False):
        if dom == "number":
            return self.set_number(None, x["value"])
        self.on = svc == "turn_on"
        self.log.append((self.now, svc))

    def states(self):
        self.hist.append(self.w())
        wolno = self.hist[-1] if self.marka == "ocpp" else self.hist[max(0, len(self.hist) - 3)]
        stan = {"ocpp": "Charging", "wallbox": "Charging", "hypervolt": "Ready" if self.on else "Stopped", "zaptec_go2": "connected_charging" if self.on else "connected_finished"}[self.marka]
        out = dict(self.st0)
        out[self.E["limit_pradu"]] = {"state": str(self.lim) if self.marka != "zaptec_go2" else "32", "attributes": {"max": 32}}
        if self.marka == "zaptec_go2":
            out[self.przydz] = {"state": str(self.lim), "attributes": {}}
            out[self.inst] = {"state": str(self.lim), "attributes": {"max": 32}}
        out[self.E["stan"]] = {"state": stan if self.auto else {"zaptec_go2": "disconnected", "wallbox": "Disconnected"}.get(self.marka, "Available"), "attributes": {}}
        out[self.E["sterowanie"]] = {"state": "on" if self.on else "off", "attributes": {}}
        out["sensor.soc"] = {"state": "100"}
        self.wolno = wolno
        return out

    def graj(self, minut, slonce):
        """→ [(moc auta, nadwyżka)] po każdej minucie; slonce: nadwyżka w W."""
        out = []
        for _ in range(minut):
            st, pv, w = self.states(), slonce + 400.0, self.w()
            f = {"pv": pv, "dom": 400 + w, "siec": 400 + w - pv, "bateria": 0.0, "siec_znana": True, "bateria_znana": True, "dom_znany": True,
                 "urzadzenia": [{"id": "ev", "kategoria": "ev", "w": self.wolno if "moc" in self.E else None}]}
            p = RZ.krok(self.s, self.cfg, [self.d], st, f, self.s.snapshot(), self.now)["przydzial"] if self.share else None
            EV.step(self, self.s, self.cfg, [self.d], st, f, self.now, None, przydzial=p)
            self.now += M
            out.append((self.w(), slonce))
        return out


def za_duzo(r):
    """Ile Wh auto wzięło ponad słońce."""
    return sum(max(0.0, w - s) for w, s in r) / 60


@pytest.mark.parametrize("share", [True, False])
@pytest.mark.parametrize("marka", MARKI)
@pytest.mark.parametrize("fazy", [2, 3])
def test_little_sun_only_a_short_check(marka, fazy, share):
    h = Dach(marka, fazy, share)
    r = h.graj(120, 2000)
    assert za_duzo(r) <= 220 and max(w for w, _ in r) <= 6 * 230 * fazy, (za_duzo(r), h.log)      # jedno sprawdzenie najmniejszym prądem
    assert sum(w > 0 for w, _ in r) <= 8 and r[-1][0] == 0
    assert za_duzo(h.graj(240, 2500)) == 0                                                         # do odłączenia auta już bez prób
    h.auto = False
    h.graj(3, 2500)
    h.auto = True
    assert 0 < za_duzo(h.graj(60, 2000)) <= 220                                                    # następne podłączenie może być innym autem


@pytest.mark.parametrize("share", [True, False])
@pytest.mark.parametrize("marka", MARKI)
@pytest.mark.parametrize("fazy, maks", [(1, 32), (3, 16)])
def test_a_lot_of_sun_is_used_but_never_exceeded(marka, fazy, maks, share):
    h, slonce = Dach(marka, fazy, share, maks), 5200 if fazy == 1 else 8000
    r = h.graj(90, slonce)
    assert za_duzo(r) == 0 and r[-1][0] >= (.5 if marka == "zaptec_go2" else .72) * slonce, (h.log, r[-1])
    w = h.graj(30, slonce / 1.6)                                                                    # chmura: moc schodzi razem ze słońcem
    assert za_duzo(w[3:]) == 0 and w[-1][0] > 0


def test_the_same_single_phase_car_needs_no_check_next_time():
    h = Dach(fazy=1, maks=32)
    h.graj(30, 5200)
    h.auto = False
    h.graj(3, 5200)
    h.auto, n = True, len(h.log)
    h.graj(12, 5200)
    assert h.log[n:][-1][1] >= 20 and 6 not in [v for _, v in h.log[n:]]


def test_a_car_that_is_nearly_full_stays_three_phase():
    h = Dach(share=False)
    h.graj(30, 8000)
    h.koniec = 1300.0                                                                               # pod koniec bierze mało, jak jednofazowe
    h.graj(30, 8000)
    assert LA.fazy(h.d, h.s.ev_copy()) == (3, True)


def test_without_a_power_reading_only_the_lowest_current():
    h = Dach(miernik=False, share=False)
    h.graj(60, 8000)
    assert max(v for _, v in h.log) == 6


def test_night_charging_teaches_the_phases():
    h = Dach(share=False)
    h.now = datetime(2026, 6, 10, 2)
    h.graj(5, 0)
    assert h.w() == 3 * 16 * 230 and LA.fazy(h.d, h.s.ev_copy()) == (3, True)
    h.now = T0
    assert za_duzo(h.graj(3, 3000)[1:]) == 0


def test_ohme_waits_for_the_whole_power_of_the_car():
    d = {"id": "ev", "kategoria": "ev", "marka": "ohme", "encje": {"tryb": "select.t"}, "parametry": {"slonce": True}}
    s, wyslane = Store(None), []
    s.control_copy = lambda: {"tryb": "sterowanie", "urzadzenia": {"ev": True}}
    s.ev_update(moc_max_w=11040)
    k = NS(charger_call=lambda a, b, x, confirmed=False: wyslane.append(x["option"]))
    cfg = NS(entities=NS(soc="sensor.soc", inverter={}), cheap_window=(time(1), time(5)), main_fuse_a=60)
    f = {"pv": 8400, "dom": 400, "siec": -8000, "bateria": 0.0, "siec_znana": True, "bateria_znana": True, "urzadzenia": [{"id": "ev", "w": 0}]}
    st = {"select.t": {"state": "paused", "attributes": {"options": ["smart_charge", "max_charge", "paused"]}}}
    EV.step(k, s, cfg, [d], st, f, T0)
    assert wyslane == []


def test_plan_counts_on_the_sun_only_when_it_is_enough_for_three_phases():
    rows = [{"t": (T0 + k * 30 * M).strftime("%Y-%m-%dT%H:%M"), "cena": 10.0 if k >= 10 else 30.0, "cena_eks": 5.0, "tanie": k >= 10, "import": 0, "eksport": 1.5 if k < 10 else 0, "stan": ""} for k in range(24)]
    ile = lambda f: sum(b["kwh"] for b in AP.wybierz(rows, 10, T0, T0 + 12 * 60 * M, 7.4, 60, True, False, True, fazy=f)["godziny"] if b["skad"] == "slonce")      # noqa: E731
    assert ile(1) > 5 and ile(3) == 0


@pytest.mark.parametrize("box", [None, "wallbox"])
@pytest.mark.parametrize("seed", range(8))
def test_three_phase_car_in_the_whole_house(monkeypatch, seed, box):
    """Cały dzień: auto trójfazowe, bateria, grzałka, pompa, sprzedaż, chmury i awarie naraz."""
    w = Dom(monkeypatch, 700 + seed, ("proba", "sterowanie")[seed % 2], ("oplacalnosc", "auto")[seed // 2 % 2], exp=(5.0, 14.5)[seed // 4], box=box)
    w.fazy = 3
    w.press = None
    w.day()
    check(w)
    poza = [r for r in w.rows if not w.cheap(w.hour(r[0]))]
    brak = sum(max(0.0, r[3] - max(0.0, r[1] - r[2])) for r in poza) / 60000
    assert brak < 0.9, f"ponad słońce: {brak:.2f} kWh"
