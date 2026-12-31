"""Opisy mówią prawdę, gdy panele nic nie dają (30.12.2026, 4:22: „dom zużywa wszystko, co dają panele” przy 0 W) i gdy nie ma ich odczytu."""
from datetime import timedelta
from types import SimpleNamespace as NS

import pytest

from domplan.ha import eddi as ED
from domplan.ha import ev as EV
from domplan.ha import flow as FL
from domplan.ha import rozdzielacz as RZ
from test_solar_surplus import CFG, DEV, LIM, Rig, flow

NOC = {"state": "below_horizon", "attributes": {"elevation": -30}}
DZIEN = {"state": "above_horizon", "attributes": {"elevation": 12}}


def rows(now, n=48):
    return [{"t": (now + timedelta(minutes=30 * i)).strftime("%Y-%m-%dT%H:%M"), "cena": 18.0, "cena_eks": 10.0, "bateria": 60, "tanie": False} for i in range(n)]


@pytest.mark.parametrize("pv, sun, want", [
    ("0", NOC, "zero"), ("0", DZIEN, "zero"), ("3", DZIEN, "zero"), ("60", DZIEN, None),
    ("unavailable", DZIEN, "brak_pv"), (None, DZIEN, "brak_pv"), ("unknown", None, "brak_pv"),
    ("unavailable", {"state": "above_horizon", "attributes": {"elevation": 1}}, "zero"), ("unavailable", {"state": "unavailable", "attributes": {}}, "brak_pv"),
    ("unavailable", NOC, "zero")])                                   # falownik śpi w nocy: to nie awaria
def test_no_sun_is_not_the_same_as_no_reading(pv, sun, want):
    st = {"sensor.load": {"state": "271", "attributes": {}}, "sensor.soc": {"state": "100"}}
    st |= {"sensor.pv": {"state": pv, "attributes": {}}} if pv is not None else {}
    st |= {"sun.sun": sun} if sun else {}
    f = FL.compute(st, NS(entities=NS(soc="sensor.soc", pv_power="sensor.pv", load_power="sensor.load", inverter={}, weather=None)), [])
    assert FL.bez_slonca(f) == want


def krok(fl, minutes=1, **kw):
    r, z = Rig(**kw), None
    cfg = NS(**vars(CFG), battery_min_pct=10)
    for _ in range(minutes):
        r.now += timedelta(minutes=1)
        r.snap["plan"] = rows(r.now.replace(minute=r.now.minute // 30 * 30))
        z = RZ.krok(r.store, cfg, DEV, {**r.states, LIM: {"state": "0", "attributes": {"max": 32}}}, {**fl, "dom_znany": True}, r.snap, r.now)
    return z


def test_the_surplus_card_says_why_there_is_none():
    noc, brak, malo = krok(flow(0, 271, 0)), krok({**flow(0, 271, 0), "pv_znane": False}), krok(flow(200, 271, 0))
    assert noc["stan"] == "nie_swieci" and "nie dają teraz prądu" in noc["zdanie"]["pl"] and "no power now" in noc["zdanie"]["en"]
    assert brak["stan"] == "brak_pv" and "Nie ma odczytu" in brak["zdanie"]["pl"] and "no reading" in brak["zdanie"]["en"]
    assert malo["stan"] == "brak_slonca" and "zużywa dom" in malo["zdanie"]["pl"]
    assert krok({**flow(0, 271, 0), "pv_znane": False, "ciemno": True})["stan"] == "nie_swieci"
    assert krok(flow(4000, 300, 0), 6)["stan"] in ("auto", "woda")


def test_the_decision_itself_is_the_same_as_before():
    """Brak odczytu i 0 W dają to samo polecenie: nic nie rusza na słońcu, którego nie widać."""
    a, b = krok(flow(0, 271, 0), 8)["przydzial"], krok({**flow(0, 271, 0), "pv_znane": False}, 8)["przydzial"]
    assert a == b and a["auto_w"] == 0 and a["pula_w"] == 0


@pytest.mark.parametrize("fl, bez", [(flow(0, 271, 0), "zero"), ({**flow(0, 271, 0), "pv_znane": False}, "brak_pv"), (flow(200, 271, 0), None)])
def test_hot_water_knows_why_and_nothing_starts(fl, bez):
    r, sent = Rig(gate=True), []
    r.run(fl, 30)
    assert r.cur == "Stopped" and not r.notes and r.store.eddi_copy()["bez_slonca"] == bez
    r.set_number = lambda eid, v, confirmed=False: sent.append(v)
    EV.step(r, r.store, CFG, DEV, {**r.states, LIM: {"state": "0", "attributes": {"max": 32}}}, fl, r.now.replace(hour=11))
    assert not any(sent)


@pytest.mark.parametrize("znane, text", [(True, "panele nie dają teraz prądu"), (False, "nie ma odczytu mocy paneli")])
def test_the_message_when_the_heater_stops_is_true(znane, text):
    r = Rig()
    r.run(flow(3000, 500, 0), 8)
    assert r.cur == "Normal"
    r.run({**flow(0, 200, 0), "pv_znane": znane}, 40)
    assert r.cur == "Stopped" and text in r.notes[-1]


def test_no_false_zero_kilowatts_when_the_panels_are_not_read():
    r = Rig("Normal")
    r.run({**flow(0, 2800, 0, heater=2500), "pv_znane": False}, 5)
    assert r.cur == "Stopped" and "słońce dawało" not in r.notes[-1] and "brała prąd z sieci" in r.notes[-1]
    assert ED.live_view({**flow(0, 271, 0), "pv_znane": False}, DEV, DEV[0])["bez"] == "brak_pv"


@pytest.mark.parametrize("pv, sun, sprawdza", [("0", DZIEN, True), ("unavailable", DZIEN, False), ("unavailable", NOC, True)])
def test_readings_are_not_called_consistent_without_the_panels(pv, sun, sprawdza):
    st = {"sensor.load": "271", "sensor.soc": "100", "sensor.pv": pv, "sensor.bat": "10", "sensor.grid": "288"}
    st = {k: {"state": v, "attributes": {}} for k, v in st.items()} | {"sun.sun": sun}
    E = NS(soc="sensor.soc", pv_power="sensor.pv", load_power="sensor.load", weather=None, inverter={"moc_baterii": "sensor.bat", "moc_sieci_falownik": "sensor.grid"})
    assert (FL.compute(st, NS(entities=E), [])["bilans"] is not None) == sprawdza
