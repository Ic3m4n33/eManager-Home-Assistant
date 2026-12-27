"""Panasonic przez HeishaMon: encje takie, jakie tworzy integracja „aquarea” (kamaradclimber/heishamon-homeassistant)."""
from datetime import datetime, timedelta, timezone

import pytest

from domplan.ha import devices as DV
from domplan.ha import drivers as D
from domplan.ha import flow as FL
from domplan.ha import pompa as PO
from test_flow_heat_pump import CFG, ST

P = "panasonic_heat_pump_main_"
# rola: (domena, domyślna nazwa, stały klucz bez wpisu, stan, jednostka)
GOOD = {
    "moc": ("sensor", "panasonic_heat_pump_consumption", "heishamon_w_consumption", "1650", "W"),
    "temperatura": ("sensor", P + "dhw_temp", "TOP10", "47", "°C"),
    "temp_zasilania": ("sensor", P + "main_outlet_temp", "TOP6", "38", "°C"),
    "tryb": ("select", P + "operating_mode_state", "SET9", "Heat+DHW", None),
    "co_grzeje": ("sensor", P + "threeway_valve_state", "TOP20", "Tank", None),
    "moc_cieplna": ("sensor", "panasonic_heat_pump_production", "heishamon_w_production", "6200", "W"),
    "odszranianie": ("switch", P + "defrosting_state", "SET12", "off", None),
    "temp_zewn_pompy": ("sensor", P + "outside_temp", "TOP14", "4", "°C"),
    "temp_powrotu": ("sensor", P + "main_inlet_temp", "TOP5", "33", "°C"),
    "sprezarka": ("sensor", P + "compressor_freq", "TOP8", "42", "Hz"),
}
OTHER = [
    ("sensor", "aquarea_pump_total_consumption_integration", "heishamon_w_consumption_integration", "812", "kWh"),
    ("sensor", P + "heat_power_consumption", "TOP16", "1650", "W"), ("sensor", P + "dhw_power_consumption", "TOP41", "0", "W"),
    ("sensor", P + "main_target_temp", "TOP7", "40", "°C"), ("sensor", P + "main_hex_outlet_temp", "TOP49", "39", "°C"),
    ("sensor", P + "bivalent_operating_mode", "TOP180", "Auto", None),
    ("sensor", P + "twoway_valve_state", "TOP125", "Heat", None), ("select", P + "quiet_mode_level", "SET3", "Off", None),
    ("sensor", P + "room_thermostat_temp", "TOP33", "21", "°C"), ("water_heater", P + "dhw_target_temp", "water_heater", "eco", None),
]


def home(entry="e1", rename=None, skip=()):
    """(encje, nazwa encji każdej roli); „rename” – użytkownik zmienił nazwy na własne."""
    states, reg, ids = {}, {}, {}
    rows = [(r, *x) for r, x in GOOD.items() if r not in skip] + [(None, *x) for x in OTHER]
    for i, (role, dom, name, uid, state, unit) in enumerate(rows):
        eid = f"{dom}.{rename}_{i}" if rename else f"{dom}.{name}"
        states[eid] = {"state": state, "attributes": {"unit_of_measurement": unit, "friendly_name": f"{rename} {i}" if rename else name}}
        reg[eid] = {"platforma": "aquarea", "uid": f"{entry}-{uid}", "producent": "Aquarea", "urzadzenie": f"{entry}-in", "wpis": entry}
        ids[role] = eid
    ids.pop(None)
    return states, reg, ids


@pytest.fixture
def ha():
    def load(*homes):
        st, reg = {}, {}
        for h in homes:
            st |= h[0]
            reg |= h[1]
        D.set_registry(reg)
        return DV.entity_list(st, reg)
    yield load
    D.set_registry({})


@pytest.mark.parametrize("rename", [None, "kotlownia"])
def test_found_and_filled_in(ha, rename):
    h = home(rename=rename)
    assert DV.suggest(ha(h), []) == [{"kategoria": "pompa_ciepla", "marka": "panasonic_heishamon", "encje": h[2]}]


def test_room_sensor_is_only_offered(ha):
    h = home()
    r = DV.detect("pompa_ciepla", "panasonic_heishamon", ha(h))
    assert r["encje"]["temp_pokoju"] is None and r["kandydaci"]["temp_pokoju"][0] == "sensor." + P + "room_thermostat_temp"


def test_missing_readings_stay_empty(ha):
    r = DV.detect("pompa_ciepla", "panasonic_heishamon", ha(home(skip=("temperatura", "co_grzeje"))))["encje"]
    assert r["temperatura"] is None and r["co_grzeje"] is None and r["moc"]


def test_two_pumps_are_not_mixed(ha):
    a, b = home("e1", "a"), home("e2", "b", skip=("temperatura",))
    r = DV.detect("pompa_ciepla", "panasonic_heishamon", ha(a, b))["encje"]
    assert len({x.split(".")[1].split("_")[0] for x in r.values() if x}) == 1


def test_not_taken_for_an_inverter(ha):
    e = ha(home())
    assert D.guess([x["id"] for x in e]) is None and not D.can_write("panasonic_heishamon")


@pytest.mark.parametrize("mode,valve,w,want", [
    ("Heat+DHW", "Tank", 900, "woda"), ("Heat+DHW", "Room", 900, "dom"), ("Auto(Heat)+DHW", "Room", 900, "dom"), ("Auto(Cool)+DHW", "Room", 900, "chlodzi"),
    ("Heat+DHW", None, 900, "pracuje"), ("Heat+DHW", "Tank", 5, "czeka"), ("DHW only", None, 900, "woda"), ("Heat only", None, 900, "dom"),
    ("heat", None, 900, "dom"), ("heat_cool", None, 900, "pracuje"), ("cool", None, 900, "chlodzi"), ("hot_water", None, 900, "woda"), ("off", None, 5, "wylaczona")])
def test_what_it_is_doing(mode, valve, w, want):
    """„Heat+DHW” to nie zawsze grzanie wody – rozstrzyga zawór, a bez niego nie zgadujemy."""
    assert FL.pump_doing(w, mode, valve) == want
    assert FL.pump_doing(w, mode, valve, "on") == "odszrania"


def test_cop_only_when_it_means_something():
    def cop(w, heat, defrost="off"):
        st = ST | {"s.e": {"state": w, "attributes": {"unit_of_measurement": "W"}}, "s.h": {"state": heat, "attributes": {"unit_of_measurement": "W"}}, "s.d": {"state": defrost}}
        e = {"moc": "s.e", "moc_cieplna": "s.h", "odszranianie": "s.d"}
        return FL.compute(st, CFG, [{"id": "hp", "kategoria": "pompa_ciepla", "encje": e}])["urzadzenia"][0].get("cop")
    assert cop("1000", "3800") == 3.8
    assert cop("50", "3800") is None and cop("1000", "0") is None and cop("1000", "3800", "on") is None


def test_charts_from_history():
    now, h = datetime(2026, 12, 27, 12, tzinfo=timezone.utc), timedelta(hours=1)

    class HA:
        def history(self, ids, a, b):
            assert b - a == 24 * h
            rows = {"s.e": [(a - h, "1000"), (a + 12 * h, "0"), (a + 18 * h, "unavailable")], "s.h": [(a, "4000"), (a + 12 * h, "0")],
                    "s.v": [(a, "Room"), (a + 6 * h, "Tank")], "s.m": [(a, "Heat+DHW")]}
            return {i: rows.get(i, []) for i in ids}

        def attribute_history(self, eid, attr, a, b):
            return [(a, 20.5)]
    e = {"moc": "s.e", "moc_cieplna": "s.h", "co_grzeje": "s.v", "tryb": "s.m", "temp_pokoju": "climate.salon", "temperatura": "s.none", "sprezarka": None}
    v = PO.view({"encje": e}, HA(), now, datetime(2026, 12, 27, 13), back=1)
    assert v["od"] == "2026-12-25T13:00" and set(v["serie"]) == {"moc", "moc_cieplna", "temp_pokoju"}
    assert (v["prad_kwh"], v["cieplo_kwh"], v["cop"]) == (12.0, 48.0, 4.0)
    assert [v["robi"][i] for i in (0, 30, 60, 90)] == ["dom", "woda", "czeka", None]
    assert all(len(x) == PO.BINS for x in v["serie"].values()) and v["serie"]["moc"][90] is None
