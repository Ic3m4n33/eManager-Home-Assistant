"""Kierunek mocy na kafelku „Obciążenie falownika” i moc wyjścia backup."""
from types import SimpleNamespace

from domplan.ha import devices as DV
from domplan.ha import flow as FL


def load(pv, batt, ac=None, unit="W", backup=None, limit=3300):
    st, inv = {}, {}
    if ac is not None:
        st["s.ac"] = {"state": str(ac), "attributes": {"unit_of_measurement": unit}}
        inv["moc_ac_falownika"] = "s.ac"
    if backup is not None:
        st["s.b"] = {"state": str(backup), "attributes": {"unit_of_measurement": "W"}}
        inv["moc_backup"] = "s.b"
    return FL._inverter_load(st, inv, SimpleNamespace(inverter_ac_w=limit), pv, batt, batt is not None)


def test_small_power_follows_the_sensor_sign():
    r = load(0, 0, ac=-90, backup=35)
    assert (r["w"], r["kierunek"], r["backup"], r["proc"]) == (90, "pobiera", 35, 3)
    assert load(0, -80, ac=60)["kierunek"] == "oddaje"


def test_no_direction_in_the_noise():
    assert load(0, 0, ac=-8)["kierunek"] is None


def test_night_charge_and_supply():
    assert load(0, 2800, ac=-3.0, unit="kW")["kierunek"] == "pobiera"
    r = load(1500, -700, ac=2.1, unit="kW")
    assert (r["w"], r["kierunek"]) == (2100, "oddaje")


def test_unsigned_or_reversed_sensor():
    assert load(0, 2800, ac=3000)["kierunek"] == "pobiera"       # czujnik bez znaku
    assert load(1500, -700, ac=-2100)["kierunek"] == "oddaje"    # odwrotny znak


def test_estimated_without_ac_sensor():
    r = load(0, 2500)
    assert (r["w"], r["kierunek"], r["szac"]) == (2500, "pobiera", True)
    assert load(0, None) is None


def test_backup_hidden_when_idle_or_unavailable():
    assert load(0, 0, ac=90, backup=0)["backup"] is None
    assert load(0, 0, ac=90, backup="unavailable")["backup"] is None


def ent(eid, unit="W"):
    return {"id": eid, "domena": "sensor", "nazwa": eid, "jednostka": unit, "stan": "0", "urzadzenie": "x"}


def test_backup_sensor_only_by_name():
    b = "sensor.inwerter_moc_wyjscia_backup"
    assert DV.detect("falownik", "solis_esphome", [ent("sensor.inwerter_steps_power"), ent(b)])["encje"]["moc_backup"] == b
    assert DV.detect("falownik", "solis_esphome", [ent("sensor.inwerter_steps_power")])["encje"]["moc_backup"] is None
