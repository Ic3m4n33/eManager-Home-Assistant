"""Drugi falownik marki z programami (Deye, Sunsynk przez Solarman / dodatek): dostaje ten sam plan po głównym."""
from datetime import datetime, timedelta

import pytest
from domplan.ha import devices as DV
from domplan.ha import falowniki as FA
from domplan.ha import sterowniki as SW
from domplan.ha.store import Store
from house import config
from test_inverter_writes import plan, set_state

D = datetime(2026, 12, 20)
MARKA = "deye_solarman"


def falownik(n, sun=False, godziny=("01:00", "05:00", "08:00", "13:00", "17:00", "21:00")):
    """Encje jednego falownika w rejestrze HA; nazwy nic nie mówią, rozpoznaje je klucz integracji."""
    t, s, c = ("prog{}_time", "prog{}_capacity", "prog{}_charge") if sun else ("program_{}_time", "program_{}_soc", "program_{}_charging")
    low, sw = ("battery_low_capacity", "grid_charge_enabled") if sun else ("battery_low_soc", "battery_grid_charging")
    es, st = [], {}

    def dodaj(dom, key, v, **a):
        e = f"{dom}.x{n}_{len(es)}"
        es.append({"id": e, "domena": dom, "klucz": key, "uid": f"sn{n}_{key}", "urzadzenie": f"dev{n}", "wpis": f"w{n}", "platforma": "solarman",
                   "nazwa": e, "nazwa_urz": f"Inverter {n}", "producent": "Deye", "model": "SUN", "stan": v, "jednostka": None, "klasa": None})
        st[e] = {"entity_id": e, "state": v, "attributes": a}
        return e
    ids = {"soc": dodaj("sensor", "battery", "50", unit_of_measurement="%"), "low": dodaj("number", low, "20"), "sw": dodaj("switch", sw, "on")}
    for i, g in enumerate(godziny, 1):
        ids[f"t{i}"] = dodaj("time", t.format(i), g + ":00")
        ids[f"s{i}"] = dodaj("number", s.format(i), "90" if i < 3 else "20")
        ids[f"c{i}"] = dodaj("select", c.format(i), "Grid" if i < 3 else "Disabled", options=["Disabled", "Grid"])
    return es, st, ids


class HA:
    def __init__(self, *f, odmawia=()):
        self.es, self.st, self.log, self.odmawia = [e for x in f for e in x[0]], {k: v for x in f for k, v in x[1].items()}, [], odmawia

    def states(self):
        return self.st

    def inverter_call(self, dom, srv, data, confirmed=False):
        assert confirmed
        self.log.append(data["entity_id"])
        if data["entity_id"].split("_")[0][-1] in self.odmawia:
            raise RuntimeError("nie")
        set_state(self.st, srv, data)


def swiat(monkeypatch, tryb="sterowanie", on=True, drugi=None, **kw):
    a, b = falownik(1), drugi or falownik(2)
    h = HA(a, b, **kw)
    monkeypatch.setattr(SW, "registry", lambda c: {"x": 1})
    monkeypatch.setattr(DV, "entity_list", lambda st, reg: h.es)
    s = Store(None)
    s.set_control({**s.control_copy(), "tryb": tryb, "urzadzenia": {"falownik": on}})
    glowny = {"kategoria": "falownik", "marka": MARKA, "encje": {"bateria_procent": a[2]["soc"]}}
    d2 = {"id": "f2", "kategoria": "falownik2", "marka": MARKA, "nazwa": "Garaż", "encje": {"bateria_procent": b[2]["soc"]}, "parametry": {"pojemnosc_baterii_kwh": 10}}
    cfg = FA.razem(config(inverter_brand=MARKA), [d2])
    return h, s, cfg, [glowny, d2], a[2], b[2]


def doba(h, s, cfg, devs, start, minut, a, b, cel=80, glowny=True, notice=None):
    for m in range(minut):
        now = start + timedelta(minutes=m)
        if m % 30 == 0:
            snap = plan(now, a, b, lambda n: cel)
            s.snapshot = lambda snap=snap: snap
        if glowny:
            SW.step(h, s, cfg, devs, h.st, s.snapshot(), now, notice)
        FA.krok(h, s, cfg, now, notice, devs)


def stan(h, ids):
    return [str(h.st[ids[k]]["state"]) for k in sorted(ids) if k[0] in "tsc" and k[1:].isdigit()]


def test_second_gets_the_plan_after_the_main_one(monkeypatch):
    h, s, cfg, devs, a, b = swiat(monkeypatch)
    doba(h, s, cfg, devs, D.replace(hour=0), 24 * 60, D.replace(hour=1), D.replace(hour=8))
    assert stan(h, a) == stan(h, b) and h.st[b["s1"]]["state"] == "81"
    pierwszy = lambda ids: min(i for i, e in enumerate(h.log) if e in ids.values())      # noqa: E731
    assert pierwszy(a) < pierwszy(b)
    moje = [w for w in s.writes_copy() if w["urzadzenie"] == FA.KAT]
    assert len(moje) == 1 and all(r["stan"] == "potwierdzone" for r in moje[0]["zmiany"]) and moje[0]["opis"]["en"].startswith("Garaż")
    from domplan.ha.apply import writes_today
    assert writes_today(s, "2026-12-20") == len([e for e in h.log if e in a.values()])      # limit głównego liczy tylko główny


def test_second_keeps_its_own_lowest_level(monkeypatch):
    h, s, cfg, devs, a, b = swiat(monkeypatch)
    h.st[b["low"]]["state"] = "35"
    doba(h, s, cfg, devs, D.replace(hour=0), 60, D.replace(hour=1), D.replace(hour=8))
    assert float(h.st[b["s4"]]["state"]) == 35 and float(h.st[a["s4"]]["state"]) == 20


@pytest.mark.parametrize("tryb,on", [("doradca", True), ("proba", True), ("sterowanie", False)])
def test_nothing_without_control(monkeypatch, tryb, on):
    h, s, cfg, devs, *_ = swiat(monkeypatch, tryb, on)
    doba(h, s, cfg, devs, D.replace(hour=0), 120, D.replace(hour=1), D.replace(hour=8))
    assert not h.log


def test_waits_when_the_main_one_is_not_set(monkeypatch):
    h, s, cfg, devs, a, b = swiat(monkeypatch)
    doba(h, s, cfg, devs, D.replace(hour=0), 60, D.replace(hour=1), D.replace(hour=8), glowny=False)
    assert not h.log
    h, s, cfg, devs, a, b = swiat(monkeypatch, odmawia=("1",))
    doba(h, s, cfg, devs, D.replace(hour=0), 60, D.replace(hour=1), D.replace(hour=8))
    assert h.log and not set(h.log) & set(b.values())


def test_missing_reading_writes_nothing(monkeypatch):
    for k in ("low", "t2", "c1", "s1"):
        h, s, cfg, devs, a, b = swiat(monkeypatch)
        h.st[b[k]]["state"] = "unavailable"
        doba(h, s, cfg, devs, D.replace(hour=0), 60, D.replace(hour=1), D.replace(hour=8))
        assert not set(h.log) & set(b.values()), k


def test_refusal_stops_only_the_second_and_tells_the_user(monkeypatch):
    msg = []
    h, s, cfg, devs, a, b = swiat(monkeypatch, odmawia=("2",))
    doba(h, s, cfg, devs, D.replace(hour=0), 240, D.replace(hour=1), D.replace(hour=8), notice=lambda *x: msg.append(x))
    assert len([w for w in s.writes_copy() if w["urzadzenie"] == FA.KAT]) == FA.PROBY
    assert any("Garaż isn't accepting" in m[2] for m in msg) and not any("Inverter control paused" in m[2] for m in msg)
    assert s.control_copy()["tryb"] == "sterowanie" and h.st[a["s1"]]["state"] == "81"


def test_something_else_keeps_changing_it_back(monkeypatch):
    msg = []
    h, s, cfg, devs, a, b = swiat(monkeypatch)
    for m in range(600):
        if m % 10 == 0:
            h.st[b["s1"]]["state"] = "55"
        doba(h, s, cfg, devs, D + timedelta(minutes=m), 1, D.replace(hour=1), D.replace(hour=8), notice=lambda *x: msg.append(x))
    assert len([w for w in s.writes_copy() if w["urzadzenie"] == FA.KAT]) == FA.DZIENNIE and any("keeps changing" in m[2] for m in msg)


def test_unclear_which_inverter_means_no_write(monkeypatch):
    h, s, cfg, devs, a, b = swiat(monkeypatch)
    cfg.drugie[0]["encje"]["bateria_procent"] = a["soc"]      # wskazano poziom z głównego falownika
    doba(h, s, cfg, devs, D.replace(hour=0), 60, D.replace(hour=1), D.replace(hour=8))
    assert not set(h.log) & set(b.values())


def test_card_says_what_happens():
    d = {"kategoria": "falownik2", "marka": MARKA, "encje": {"bateria_procent": "sensor.s"}}
    assert FA.nasladuje(MARKA, d) and not FA.nasladuje("sunsynk_kellerza", d) and not FA.nasladuje("huawei_solar", {**d, "marka": "huawei_solar"})
    assert MARKA in DV.catalog_for_ui()["programy2"]


def test_both_are_held_together_while_the_car_charges(monkeypatch):
    """Plan skończył ładować o 4:00, ale tani prąd trwa do 8:00 i auto się ładuje: żadna bateria nie może go wtedy zasilać."""
    h, s, cfg, devs, a, b = swiat(monkeypatch)
    monkeypatch.setattr(SW, "pilnuje", lambda *x: True)
    monkeypatch.setattr(SW, "z_trzymaniem", lambda want, *x: want and {**want, "do": want["do"].replace(hour=8)})
    doba(h, s, cfg, devs, D.replace(hour=0), 420, D.replace(hour=1), D.replace(hour=4))
    assert stan(h, a) == stan(h, b) and SW.covered("programy", [e for e in h.es if e["urzadzenie"] == "dev2"], h.st)(7 * 60)
