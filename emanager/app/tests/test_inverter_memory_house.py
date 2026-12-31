"""Pamięć falownika w całym domu naraz: kilka tanich pór, okno jedzie za planem, w tanich i drogich godzinach ładuje się auto, a bateria sprzedaje."""
from datetime import time, timedelta, timezone

import pytest
from house import CAP, INV, config
from test_charge_windows import COSY, H, M, T0, Zycie, _reg  # noqa: F401

from domplan.ha import ev as EV
from domplan.ha import okna as OK
from domplan.ha import pamiec as PA
from domplan.ha import snapshot as SN
from domplan.ha import sterowniki as SW
from domplan.ha.live import run_once
from domplan.ha.store import Store

CAR = {"id": "auto", "kategoria": "ev", "marka": "zaptec", "nazwa": "Auto", "encje": {"limit_pradu": "number.car", "stan": "sensor.carst", "moc": "sensor.carw"}, "parametry": {}}


class Dom(Zycie):
    """Auto stoi w domu od 12 do rana i bierze tyle, na ile pozwala ładowarka. Gdy falownik nie jest w oknie i nie jest zatrzymany, karmi je bateria."""

    def __init__(self, **k):
        super().__init__(**k)
        self.v["number.car"], self.z_baterii, self.auto_kwh = 0.0, 0.0, 0.0

    def auto_w(self):
        return self.v["number.car"] * 230 if self.v["number.car"] >= 6 else 0

    def states(self, pelne=True):
        st = super().states(pelne)
        st["number.car"]["attributes"] = {"max": 32}
        st["sensor.carst"] = {"state": "Charging" if self.auto_w() else "Connected", "attributes": {}}
        st["sensor.carw"] = {"state": str(self.auto_w()), "attributes": {"unit_of_measurement": "W"}}
        return st

    def state(self, e):
        return self.states()[e]

    def set_number(self, e, v, confirmed=False):
        self.calls.append((self.now, e, float(v)))
        self.v[e] = float(v)

    def logbook(self, *a, **k):
        pass

    def fizyka(self, tariff, t):
        o = OK.okno(INV, self.states(False))
        super().fizyka(tariff, t)
        kwh = self.auto_w() / 60000
        self.auto_kwh += kwh
        if kwh and not OK.pokrycie(o)(t.hour * 60 + t.minute) and self.v["number.d"] > 0:      # bateria oddaje do auta, ile może
            self.z_baterii += min(kwh, 3.2 / 60)


def test_car_and_moving_window_within_the_limit(monkeypatch):
    chron, wiecej, automat = _doba(monkeypatch, "chron", 0), _doba(monkeypatch, "chron", 12), _doba(monkeypatch, "automat", 0)
    print("koszt z wyceną baterii: chron", round(chron), "limit 12", round(wiecej), "automat", round(automat))
    assert max(wiecej, automat) < chron                                                  # po to są te zapisy


def _doba(monkeypatch, wybor, limit):
    h, store = Dom(window=(4, 0, 7, 0)), Store(None)
    cfg = config(tariff=COSY, cheap_window=(time(4), time(7)), inverter_brand="solis_modbus")
    monkeypatch.setattr("domplan.ha.devices.all_devices", lambda *a: [CAR])
    store.set_control({**store.control_copy(), "tryb": "sterowanie", "urzadzenia": {"falownik": True, "ev": True}, "pamiec": {"wybor": wybor, "limit": limit}})
    snap, key, dni = None, None, {}
    for i in range(30 * 60):
        t = T0 + i * M
        h.now = t.replace(tzinfo=timezone.utc)
        if i % 60 == 0:
            r = run_once(cfg, h, h.now, publish=False, archive=store.forecasts_copy(), previous=key,
                         car={"ev": store.ev_copy(), "control": store.control_copy(), "zapisy_dzis": PA.zapisane(store, t)}, devices=[CAR])
            key, snap = r.decision.chosen.key, SN.build(r, cfg, store, 1.0)
            store.latest = snap
        SW.step(h, store, cfg, [CAR], h.states(), snap, t)
        EV.step(h, store, cfg, [CAR], h.states(), {"siec": 500 + h.auto_w(), "pv": 0, "dom": 500, "bateria": 0, "siec_znana": True,
                                                       "urzadzenia": [{"id": "auto", "w": h.auto_w()}]}, t)      # bez mocy auta eManager po 10 min uznaje je za pełne i puszcza baterię
        h.fizyka(COSY, t)
        dni[t.date()] = PA.zapisane(store, t)
    print(wybor, "zapisy", dni, "auto kWh", round(h.auto_kwh, 1), "z baterii", round(h.z_baterii, 2), "okno", OK.okno(INV, h.states(False)), "koszt", round(h.p))
    assert h.auto_kwh > 5 and h.z_baterii < 0.6                            # auto się ładuje, ale nie z baterii domu
    okna = [c for c in h.calls if c[1] in {INV[r] for r in OK.ROLE}]
    assert store.control_copy()["tryb"] == "sterowanie" and not store.control_copy().get("pauza_petli")      # zwykły dzień to nie pętla
    if not limit and wybor == "chron":
        assert not okna and OK.okno(INV, h.states(False)) == (240, 420)
    else:
        for d in dni:
            assert wybor == "automat" or sum(c[0].date() == d for c in okna) <= limit
        assert okna
    return h.p - (h.pct - 40.0) * CAP / 100 * 13
