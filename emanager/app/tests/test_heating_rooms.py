"""Ogrzewanie: widać tylko pokoje i ciepłą wodę wybrane w Urządzeniach."""
from domplan.ha import devices as DV
from domplan.ha.heating import overview

ROOM = lambda name, t, goal, act: {"state": "auto", "attributes": {"friendly_name": f"Wiser {name}", "current_temperature": t, "temperature": goal, "hvac_action": act}}
ST = {"climate.wiser_kuchnia": ROOM("Kuchnia", 19, 21, "heating"), "climate.wiser_biuro": ROOM("Biuro", 22, 21, "idle"),
      "climate.wiser_salon": ROOM("Salon", 20, 21, "heating"), "water_heater.wiser_hot_water": {"state": "on", "attributes": {}},
      "sensor.wiser_heating_demand": {"state": "77", "attributes": {}}}


def _dev(**encje):
    ov, _ = DV.save_device({}, {"kategoria": "ogrzewanie", "marka": "wiser", "encje": encje}, set(ST))
    return ov["dodatkowe"]


def test_nothing_picked_shows_nothing():
    assert overview(ST, _dev()) is None and overview(ST, []) is None


def test_only_picked_rooms_and_hot_water():
    h = overview(ST, _dev(pokoj_1="climate.wiser_kuchnia", pokoj_2="climate.wiser_biuro"))
    assert [r["nazwa"] for r in h["pokoje"]] == ["Biuro", "Kuchnia"] and h["grzeje"] == 1
    assert h["zapotrzebowanie"] == 50 and h["ciepla_woda"] is None
    assert overview(ST, _dev(ciepla_woda_stan="water_heater.wiser_hot_water"))["ciepla_woda"]["wlaczona"] is True


def test_missing_entity_does_not_break_the_view():
    assert overview({}, _dev(pokoj_1="climate.wiser_kuchnia"))["pokoje"] == []


def test_wiser_suggestions_put_hot_water_in_its_own_field():
    ids = ["climate.wiser_hot_water", "climate.wiser_kuchnia", "climate.wiser_biuro", "sensor.wiser_hot_water_operation_mode", "binary_sensor.wiser_hot_water_hot_water_active"]
    ents = DV.entity_list({i: {"state": "off", "attributes": {}} for i in ids}, {i: {"platforma": "wiser"} for i in ids})
    r = DV.detect("ogrzewanie", "wiser", ents)
    assert r["encje"]["ciepla_woda_stan"] == "climate.wiser_hot_water"
    assert {r["encje"]["pokoj_1"], r["encje"]["pokoj_2"]} == set(ids[1:3])


def test_hot_water_off_and_on():
    dev = [{"kategoria": "ogrzewanie", "marka": "wiser", "encje": {"ciepla_woda_stan": "climate.wiser_hot_water"}}]
    st = lambda s, act: {"climate.wiser_hot_water": {"state": s, "attributes": {"hvac_action": act}}}
    assert overview(st("off", "idle"), dev)["ciepla_woda"]["wlaczona"] is False
    assert overview(st("auto", "heating"), dev)["ciepla_woda"]["wlaczona"] is True
