"""Ładowarka auta: godzina wyjazdu, główny bezpiecznik i brak odczytu z sieci."""
from datetime import datetime, time
from types import SimpleNamespace as NS

import pytest

from domplan.ha import ev as EV
from domplan.ha import flow as FL
from domplan.ha.store import Store

LIM, ST = "number.ev_limit", "sensor.ev"
W18, W23 = (time(1), time(8)), (time(23, 30), time(5, 30))


class Client:
    def set_number(self, e, v, confirmed=False):
        self.v = v


def go(hhmm, flow, window=W18, fuse=60, now_btn=False, **par):
    now = datetime.combine(datetime(2026, 6, 10).date(), time.fromisoformat(hhmm))
    s = Store(None)
    s.control_copy = lambda: {"tryb": "sterowanie", "urzadzenia": {"ev": True}}
    if now_btn:
        EV.charge_now(s, True, now)
    cfg = NS(entities=NS(soc="sensor.soc", inverter={}), cheap_window=window, main_fuse_a=fuse)
    dev = [{"id": "ev", "kategoria": "ev", "encje": {"limit_pradu": LIM, "stan": ST}, "parametry": par}]
    r = EV.step(Client(), s, cfg, dev, {LIM: {"state": "0", "attributes": {"max": 32}}, ST: {"state": "charging"}}, flow, now)
    return r["stan"], r["prad"]


def grid(w, pv=0, car=0):
    return {"pv": pv, "dom": 400, "siec": w, "bateria": 0, "siec_znana": True, "bateria_znana": True,
            "urzadzenia": [{"id": "ev", "w": car}]}


@pytest.mark.parametrize("at, window, btn, want", [
    ("14:00", W18, True, ("teraz", 32)),            # wyjazd rano nie blokuje „Ładuj teraz” po południu
    ("07:45", W18, True, ("teraz", 32)),
    ("23:40", W23, False, ("okno", 32)),            # nowe okno przed północą to już następny wyjazd
    ("03:00", W23, False, ("okno", 32)),
    ("07:00", W18, False, ("okno", 32)),
    ("07:30", W18, False, ("po_wyjezdzie", 0)),     # to okno kończy się na wyjeździe
    ("14:00", W18, False, ("czeka", 0)),
])
def test_departure(at, window, btn, want):
    assert go(at, grid(400), window, now_btn=btn, wyjazd="07:30") == want


def test_departure_leaves_solar_charging():
    assert go("12:00", grid(-3000, pv=3400), slonce=True, wyjazd="07:30") == ("slonce", 6)      # nie wiadomo jeszcze, na ilu fazach ładuje auto


@pytest.mark.parametrize("w, car, want", [(-9000, 0, 32), (7000, 0, 23), (12000, 0, 0), (16000, 0, 0), (7360 + 4600, 7360, 32), (3000, 7360, 32)])
def test_only_import_uses_the_fuse(w, car, want):
    assert go("14:00", grid(w, car=car), now_btn=True)[1] == want


def approx(load):
    """Prawdziwy przepływ bez czujników baterii i sieci (np. zerwane połączenie z falownikiem)."""
    cfg = NS(entities=NS(soc="soc", pv_power="pv", load_power="load", inverter={}), main_fuse_a=40)
    return FL.compute({"load": {"state": load}, "pv": {"state": "0"}}, cfg, [])


@pytest.mark.parametrize("at, load, want", [
    ("14:00", "4600", 16),                          # 36 A minus cały dom z sieci
    ("02:00", "460", 20),                           # do tego bateria ładowana w tanim oknie
    ("02:00", "unavailable", 6),                    # nie wiemy nic – najmniejszy prąd
])
def test_missing_grid_reading_keeps_the_fuse_safe(at, load, want):
    assert go(at, approx(load), fuse=40, now_btn=True)[1] == want
