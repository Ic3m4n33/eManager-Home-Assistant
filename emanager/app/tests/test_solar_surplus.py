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
    r.store.ev_update(fazy={"id": "ev", "ile": 1, "pewne": True, "naj": 1})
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


# ---- zasada: gdy bateria sprzedaje, eManager sam nie włącza niczego innego ----------------------------------------
class FullHome(EddiHome):
    """Panele, Eddi i auto ładowane ze słońca naraz."""

    def __init__(self, monkeypatch, stubborn=False, **kw):
        self.stubborn, self.seen = stubborn, []
        super().__init__(monkeypatch, **kw)
        car = {"id": "auto", "kategoria": "ev", "marka": "zaptec", "nazwa": "Auto", "encje": {"limit_pradu": "number.car", "stan": "sensor.carst", "moc": "sensor.carw"}, "parametry": {"slonce": True}}
        eddi = {"id": "eddi", "kategoria": "ciepla_woda", "marka": "eddi", "nazwa": "Eddi", "encje": {"tryb_pracy": SEL, "moc": "sensor.eddiw"}, "parametry": {}}
        monkeypatch.setattr("domplan.ha.devices.all_devices", lambda *a: [car, eddi])

    def set_number(self, e, v, confirmed=False):
        if e == "number.car" and self.stubborn and v == 0:
            self.log.append((self.now, e, 0.0))
            return
        super().set_number(e, v, confirmed)

    def amps(self):
        return float(self.v["number.car"])


def _watch(w):
    w.seen.append((w.now, bool(w.store.sale_copy().get("trwa")), w.amps(), w.heater()))


def test_solar_car_is_paused_before_a_sale_and_comes_back_after(monkeypatch):
    """Auto ładuje się ze słońca, gdy przychodzi godzina sprzedaży: najpierw auto staje, potem sprzedaż idzie bez przerwy do końca."""
    w = FullHome(monkeypatch, soc=99.0, pv=4500, block=("17:00", "18:00", 50))
    w.car = True
    w.run(w.at(16, 58), _watch)
    assert w.amps() >= 6                                          # przed sprzedażą słońce ładuje auto
    w.run(w.at(18, 40), _watch)
    sale = [x for x in w.seen if x[1]]
    assert w.at(17, 1) <= sale[0][0] <= w.at(17, 4) and len(sale) >= 55
    assert all(a == 0 and h == 0 for _, _, a, h in sale)
    assert len(w.store.sale_copy()["starty"]) == 1 and w.store.sale_copy()["ostatnia"]["powod"] == "koniec"
    assert w.amps() >= 6 and w.clean()


def test_cheap_window_does_not_start_the_car_during_a_sale(monkeypatch):
    """Krótka próba zachodzi na tanie okno: auto rusza dopiero po niej."""
    w = FullHome(monkeypatch, soc=90.0, block=("00:00", "00:01", 50))
    w.car = True
    w.now = w.at(0, 55) + timedelta(days=1)
    w.v["number.sh"] = "3"                                        # falownik jeszcze nie ładuje
    w.store.sale_update(test_do="2026-12-30T01:05:00")
    w.run(w.at(1, 20) + timedelta(days=1), _watch)
    sale = [x for x in w.seen if x[1]]
    assert any(t.hour == 1 for t, *_ in sale) and all(a == 0 for _, _, a, _ in sale)
    assert w.amps() >= 6 and w.clean()


def test_a_car_that_ignores_the_pause_is_not_asked_every_minute(monkeypatch):
    w = FullHome(monkeypatch, soc=99.0, pv=4500, stubborn=True, block=("17:00", "18:00", 50))
    w.car = True
    w.run(w.at(18), _watch)
    assert not any(x[1] for x in w.seen) and w.clean()
    assert len([x for x in w.log if x[1] == "number.car" and x[2] == 0]) <= 8


def test_charge_now_still_ends_the_sale(monkeypatch):
    w = FullHome(monkeypatch, soc=95.0)
    w.run(w.at(17, 20))
    assert w.sell_on()
    w.car = True
    w.store.ev_update(teraz_do="2026-12-29T18:10:00")
    w.run(w.at(17, 30))
    assert w.amps() >= 6 and w.clean() and w.store.sale_copy()["ostatnia"]["powod"] == "auto"


def test_control_does_not_touch_the_charging_settings_during_a_sale(monkeypatch):
    from domplan.ha import apply as AP
    calls = []
    monkeypatch.setattr(AP, "auto", lambda *a, **k: calls.append(1))
    w = FullHome(monkeypatch)
    w.r.auto_control({})
    assert calls == [1]
    w.store.sale_update(trwa={"id": "x"})
    w.r.auto_control({})
    assert calls == [1]
    w.store.sale_update(trwa=None)
    w.r.auto_control({})
    assert calls == [1, 1]


def test_a_stuck_end_of_sale_does_not_block_the_house_all_night():
    from domplan.ha import sprzedaz as SP
    s = Store(None)
    s.sale_update(trwa={"zamyka": True, "proby": 1})
    assert SP.holding(s, datetime(2026, 12, 29, 19))
    s.sale_update(trwa={"zamyka": True, "proby": 3})
    assert not SP.holding(s, datetime(2026, 12, 29, 19))
