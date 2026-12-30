"""Nadwyżka to tylko prąd z paneli: ani grzałka (Eddi), ani auto nie ruszają od prądu, który oddaje bateria."""
from datetime import datetime, time, timedelta
from types import SimpleNamespace as NS

import pytest

from domplan.ha import eddi as ED
from domplan.ha import ev as EV
from domplan.ha.flow import solar_surplus_w
from domplan.ha.store import Store
from test_battery_export_house import WIN, World

T0 = datetime(2026, 12, 29, 8, 50)
SEL, LIM = "select.eddi_operating_mode", "number.ev_limit"
CFG = NS(entities=NS(soc="sensor.soc", inverter={}), cheap_window=(time(1), time(8)), main_fuse_a=80)
DEV = [{"id": "eddi", "kategoria": "ciepla_woda", "encje": {"tryb_pracy": SEL}},
       {"id": "ev", "kategoria": "ev", "encje": {"limit_pradu": LIM}, "parametry": {"slonce": True}}]


def flow(pv, dom, bat, heater=0, car=0):
    """bat > 0 = ładowanie; sieć wynika z bilansu (dom zawiera grzałkę i auto)."""
    return {"pv": pv, "dom": dom, "bateria": bat, "siec": dom + bat - pv, "siec_znana": True, "bateria_znana": True,
            "urzadzenia": [{"id": "eddi", "kategoria": "ciepla_woda", "w": heater}, {"id": "ev", "kategoria": "ev", "w": car}]}


class Rig:
    def __init__(self, cur="Stopped", soc=98, gate=False, tryb="sterowanie"):
        self.store, self.cur, self.soc, self.notes, self.now, self.accept = Store(None), cur, soc, [], T0, True
        self.store.control_copy = lambda: {"tryb": tryb, "urzadzenia": {"ciepla_woda": True, "ev": True}}
        self.snap = {"ciepla_woda_ster": {"gate": gate, "solar_kwh": 3}}

    def set_select(self, eid, v, confirmed=False):
        if self.accept:
            self.cur = v

    @property
    def states(self):
        return {SEL: {"state": self.cur, "attributes": {"options": ["Normal", "Stopped"]}}, "sensor.soc": {"state": str(self.soc)}}

    def note(self, key, pl, en):
        self.notes.append(pl)

    def run(self, fl, minutes, selling=False):
        for _ in range(minutes):
            self.now += timedelta(minutes=1)
            r = ED.step(self, self.store, CFG, DEV, self.states, self.snap, self.now, self.note, flow=fl, selling=selling)
        return r

    def ready(self, fl):
        self.now += timedelta(minutes=1)
        return ED.ready_for_sale(self, self.store, CFG, DEV, self.states, self.snap, self.now, self.note, fl)


@pytest.mark.parametrize("fl, own, want", [
    (flow(0, 300, -3000), 0, -300),             # 29.12.2026: panele 0 W, bateria oddaje 2,7 kW do sieci
    (flow(3000, 500, 0), 0, 2500),              # prawdziwa nadwyżka
    (flow(3000, 500, -2000), 0, 2500),          # słońce i bateria razem: liczy się tylko część ze słońca
    (flow(3000, 3500, 0, car=3000), 3000, 2500),  # auto już bierze nadwyżkę
    (flow(100, 2000, 0), 0, -1900),             # pobór z sieci
])
def test_surplus(fl, own, want):
    assert solar_surplus_w(fl, own) == want


def test_unknown_grid():
    assert solar_surplus_w(None) is None and solar_surplus_w({"siec": None, "pv": 3000}) is None
    assert solar_surplus_w({**flow(3000, 500, 0), "siec_znana": False}) is None


@pytest.mark.parametrize("gate", [False, True])
def test_battery_export_does_not_start_heater(gate):
    r = Rig(gate=gate)
    r.run(flow(0, 300, -3000), 30)
    assert r.cur == "Stopped" and not r.notes


@pytest.mark.parametrize("gate", [False, True])
def test_real_sun_starts_heater(gate):
    r = Rig(gate=gate)
    r.run(flow(3000, 500, 0), 8)
    assert r.cur == "Normal" and "nadwyżkę słońca" in r.notes[0]


def test_sale_stops_heater_and_sun_brings_it_back():
    r = Rig()
    r.run(flow(3000, 500, 0), 8)
    assert r.cur == "Normal"
    fl = flow(3000, 3000, -2500, heater=2500)
    assert not r.ready(fl) and r.cur == "Stopped" and "sprzedaży" in r.notes[-1]
    assert r.ready(fl)                                        # zatrzymana → sprzedaż rusza minutę później
    r.run(flow(3000, 500, -2500), 40, selling=True)
    assert r.cur == "Stopped" and len(r.notes) == 2           # przez całą sprzedaż stoi, bez kolejnych powiadomień
    r.run(flow(3000, 500, 0), 8)
    assert r.cur == "Normal"


def test_sale_does_not_wait_forever_or_for_foreign_heater():
    r = Rig("Normal")
    r.accept = False                                          # Eddi nie odpowiada
    fl = flow(0, 300, 0)
    assert [r.ready(fl) for _ in range(4)] == [False, False, False, True]
    trial = Rig("Normal", tryb="proba")
    assert trial.ready(fl) and trial.cur == "Normal"          # Próba nic nie zapisuje


@pytest.mark.parametrize("fl, selling, amps", [
    (flow(0, 300, -3000), False, 0), (flow(3000, 500, 0), False, 10), (flow(3000, 500, -3000), True, 0), (flow(3000, 500, -3000), False, 10)])
def test_car(fl, selling, amps):
    r, sent = Rig(), []
    r.set_number = lambda eid, v, confirmed=False: sent.append(v)
    st = {**r.states, LIM: {"state": "0", "attributes": {"max": 32}}}
    EV.step(r, r.store, CFG, DEV, st, fl, datetime(2026, 12, 29, 11, 0), selling=selling)
    assert (int(sent[-1]) if sent else 0) == amps


def test_car_stops_when_the_sun_goes_and_the_battery_covers_it():
    """Słońce spada z 3500 do 300 W, auto już ładuje: bateria domu je pokrywa, licznik pokazuje 0 W – ładowanie ma się skończyć."""
    r, sent = Rig(), []
    r.set_number = lambda eid, v, confirmed=False: sent.append(v)
    st = {**r.states, LIM: {"state": "13", "attributes": {"max": 32}}}
    fl = flow(300, 3500, -3200, car=3000)
    assert fl["siec"] == 0
    EV.step(r, r.store, CFG, DEV, st, fl, datetime(2026, 12, 29, 13, 0))
    assert sent == [0]


class EddiHome(World):
    """Cały dom z test_battery_export_house plus Eddi, który – jak prawdziwy – sam bierze ze swojego miernika każdy prąd idący do sieci."""

    def __init__(self, monkeypatch, eddi="Stopped", pv=0, **kw):
        self.eddi, self.pv, self.heat, self.lost, self.eddi_log = eddi, pv, [], False, []
        super().__init__(monkeypatch, **kw)
        c = self.store.control_copy()
        self.store.set_control({**c, "urzadzenia": {**c["urzadzenia"], "ciepla_woda": True}})
        eddi_dev = {"id": "eddi", "kategoria": "ciepla_woda", "marka": "eddi", "nazwa": "Eddi", "encje": {"tryb_pracy": SEL, "moc": "sensor.eddiw"}, "parametry": {}}
        monkeypatch.setattr("domplan.ha.devices.all_devices", lambda *a: [eddi_dev])

    def heater(self):
        load, _, bat, _ = super().flows()
        return min(2500, max(0, self.pv - bat - load)) if self.eddi == "Normal" else 0

    def flows(self):
        load, car, bat, _ = super().flows()
        h = self.heater()
        return load + h, car, bat, load + h + bat - self.pv

    def states(self):
        st = super().states()
        if not self.dead:
            st["sensor.pv"]["state"] = str(self.pv)
            st["sensor.eddiw"] = {"entity_id": "sensor.eddiw", "state": str(round(self.heater())), "attributes": {"unit_of_measurement": "W"}}
            st[SEL] = {"entity_id": SEL, "state": self.eddi, "attributes": {"options": ["Normal", "Stopped"]}}
        return st

    def set_select(self, eid, v, confirmed=False):
        assert confirmed and eid == SEL
        self.eddi_log.append((self.now, v))
        if not self.lost:
            self.eddi = v


def test_selling_never_heats_water(monkeypatch):
    """Panele 0 W, bateria sprzedaje dwie godziny: Eddi ani razu się nie włącza."""
    w = EddiHome(monkeypatch, soc=98.0)
    w.run(w.at(20), lambda w: w.heat.append(w.heater()))
    assert max(p for _, _, p in w.power) > 1500 and max(w.heat) == 0 and not w.eddi_log and w.clean()


def test_eddi_left_on_is_stopped_before_selling_starts(monkeypatch):
    w = EddiHome(monkeypatch, eddi="Normal", soc=98.0)
    w.run(w.at(20), lambda w: w.heat.append(w.heater()))
    start = next(t for t, e, _ in w.log if e in WIN)
    assert w.eddi_log[0][1] == "Stopped" and w.eddi_log[0][0] < start and max(w.heat) == 0
    assert max(p for _, _, p in w.power) > 1500 and w.clean()


def test_silent_eddi_does_not_block_selling(monkeypatch):
    w = EddiHome(monkeypatch, eddi="Normal", soc=98.0)
    w.lost = True
    w.run(w.at(17, 10))
    assert w.sell_on()
