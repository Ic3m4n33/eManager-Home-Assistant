"""Moc baterii u każdej marki: właściwa encja, jednostka i zakres (jak w kodzie integracji), zapis i wpływ na plan."""
import threading
from datetime import datetime

import pytest

from domplan.ha import moc as M
from domplan.ha.apply import ApplyError, verify_writes

NOW = datetime(2026, 12, 25, 12)
# marka: [(encja, klucz, stan, min, max, krok, jednostka)] – nazwy i zakresy z kodu integracji, plus encje-pułapki
B = {
    "deye_solarman": [("number.inv_battery_grid_charging_current", "battery_grid_charging_current", 60, 0, 240, 1, "A"),
                      ("number.inv_battery_max_charging_current", "battery_max_charging_current", 100, 0, 240, 1, "A"),
                      ("number.inv_battery_max_discharging_current", "battery_max_discharging_current", 120, 0, 240, 1, "A"),
                      ("number.inv_battery_generator_charging_current", "battery_generator_charging_current", 7, 0, 240, 1, "A"),
                      ("sensor.inv_battery_bms_max_charging_current", "battery_bms_max_charging_current", 9, None, None, None, "A")],
    "sunsynk_kellerza": [("number.ss_grid_charge_battery_current", "grid_charge_battery_current", 40, 0, 185, 1, "A"),
                         ("number.ss_battery_max_charge_current", "battery_max_charge_current", 90, 0, 185, 1, "A"),
                         ("number.ss_battery_max_discharge_current", "battery_max_discharge_current", 90, 0, 185, 1, "A")],
    "huawei_solar": [("number.b_storage_power_of_charge_from_grid", "storage_power_of_charge_from_grid", 4000, 0, 5000, 1, "W"),
                     ("number.b_storage_maximum_charging_power", "storage_maximum_charging_power", 5000, 0, 5000, 1, "W"),
                     ("number.b_storage_maximum_discharging_power", "storage_maximum_discharging_power", 5000, 0, 5000, 1, "W")],
    "givenergy_givtcp": [("number.givtcp_x_battery_charge_rate", "battery_charge_rate", 3600, 0, 3600, 1, None),
                         ("number.givtcp_x_battery_discharge_rate", "battery_discharge_rate", 3600, 0, 3600, 1, None),
                         ("number.givtcp_x_battery_charge_rate_ac", "battery_charge_rate_ac", 100, 0, 100, 1, None)],
    "foxess_modbus": [("number.max_charge_current", "max_charge_current", 35, 0, 50, 0.1, "A"),
                      ("number.max_discharge_current", "max_discharge_current", 35, 0, 50, 0.1, "A")],
    "solaredge_modbus": [("number.se_storage_charge_limit", "storage_charge_limit", 5000, 0, 1000000, 1, "W"),
                         ("number.se_storage_discharge_limit", "storage_discharge_limit", 5000, 0, 1000000, 1, "W")],
    "sigenergy": [("number.s_plant_ess_max_charging_limit", "plant_ess_max_charging_limit", 6, 0, 100, 0.001, "kW"),
                  ("number.s_plant_ess_max_discharging_limit", "plant_ess_max_discharging_limit", "unknown", 0, 100, 0.001, "kW")],
}


def setup(brand):
    es, st = [], {}
    for eid, key, v, lo, hi, step, uom in B[brand]:
        es.append({"id": eid, "domena": eid.split(".")[0], "klucz": key, "uid": "x_" + key, "urzadzenie": "d"})
        st[eid] = {"state": str(v), "attributes": {k: x for k, x in (("min", lo), ("max", hi), ("step", step), ("unit_of_measurement", uom)) if x is not None}}
    return es, st


class Store:
    def __init__(self): self.w, self.wake = [], threading.Event()
    def add_write(self, e): self.w.append(e)
    def writes_copy(self): return list(self.w)

    def update_write(self, wid, fn):
        for e in self.w:
            if e["id"] == wid:
                fn(e)
                return e


class HA:
    def __init__(self, st, off=0): self.st, self.sent, self.off = st, [], off
    def inverter_call(self, d, s, data, confirmed=False):
        assert confirmed and (d, s) == ("number", "set_value")
        self.sent.append((data["entity_id"], data["value"]))
        self.st[data["entity_id"]] = {"state": str(data["value"] - self.off)}

    def state(self, e): return self.st[e]
    def logbook(self, *a): pass
    def publish(self, *a): pass


@pytest.mark.parametrize("brand,roles,unit,sure", [
    ("deye_solarman", 3, "A", False), ("sunsynk_kellerza", 3, "A", False), ("huawei_solar", 3, "W", True), ("givenergy_givtcp", 2, "W", True),
    ("foxess_modbus", 2, "A", False), ("solaredge_modbus", 2, "W", False), ("sigenergy", 2, "kW", False)])
def test_every_brand_reads_and_writes_the_right_entity(brand, roles, unit, sure):
    es, st = setup(brand)
    fs = M.fields(brand, es, st)
    assert len(fs) == roles and {f["jedn"] for f in fs} == {unit} and {f["pewny"] for f in fs} == {sure}
    assert M.note(brand, fs) is None
    ha, store = HA(st), Store()
    f = next(x for x in fs if x["rola"] == "ladowanie")
    e = M.set_power(ha, store, fs, {"ladowanie": 5 if unit == "kW" else f["teraz"] - 10}, NOW, verify=False)
    assert ha.sent == [(f["encja"], 5 if unit == "kW" else f["teraz"] - 10)] and e["reczne"] and e["zrodlo"] == "przycisk"
    verify_writes(ha, store, e["id"], timeout=0)
    assert store.w[0]["zmiany"][0]["stan"] == "potwierdzone"


def test_every_controlled_brand_is_covered():
    from domplan.ha.drivers import DRIVERS
    assert {k for k, v in DRIVERS.items() if v.get("sterownik")} == set(M.POLA) | M.BEZ_KARTY and not set(M.POLA) & M.BEZ_KARTY
    assert all(M.note(b, [])["pl"] and M.note(b, [])["en"] for b in M.BEZ_KARTY)          # bez pustej karty: jest napisane, gdzie to zmienić


def test_givtcp_rounding_is_accepted_but_ignored_change_is_not():
    for off, stan in ((190, "potwierdzone"), (1600, "niepotwierdzone")):
        es, st = setup("givenergy_givtcp")
        ha, store = HA(st, off), Store()
        e = M.set_power(ha, store, M.fields("givenergy_givtcp", es, st), {"ladowanie": 2000}, NOW, verify=False)
        verify_writes(ha, store, e["id"], timeout=0)
        assert store.w[0]["zmiany"][0]["stan"] == stan


def test_one_bad_value_writes_nothing_and_absurd_range_is_cut():
    es, st = setup("solaredge_modbus")
    fs, ha = M.fields("solaredge_modbus", es, st), HA(st)
    assert fs[0]["max"] == 30000
    for want in ({"ladowanie": 3000, "rozladowanie": 40000}, {"siec": 100}, {"ladowanie": -5}, {"ladowanie": "x"}, {}):
        with pytest.raises(ApplyError):
            M.set_power(ha, Store(), fs, want, NOW, verify=False)
    assert ha.sent == []


def test_solaredge_outside_remote_control_and_missing_entities_explain_what_to_do():
    es, st = setup("solaredge_modbus")
    for s in st.values():
        s["state"] = "unavailable"
    fs = M.fields("solaredge_modbus", es, st)
    assert not any(f["wolne"] for f in fs) and "Remote Control" in M.note("solaredge_modbus", fs)["en"]
    with pytest.raises(ApplyError):
        M.set_power(HA(st), Store(), fs, {"ladowanie": 3000}, NOW, verify=False)
    assert "ESS Max" in M.note("sigenergy", M.fields("sigenergy", [], {}))["en"]
    assert M.fields("deye_solarman", None, {}) == [] and M.fields("tesla_powerwall", [], {}) == []


def test_wrong_unit_is_not_guessed():
    es, st = setup("foxess_modbus")
    st["number.max_charge_current"]["attributes"]["unit_of_measurement"] = "W"
    assert [f["rola"] for f in M.fields("foxess_modbus", es, st)] == ["rozladowanie"]


@pytest.mark.parametrize("brand,volts,own,bat,site", [
    ("huawei_solar", None, None, {"max_charge_w": 5000, "max_discharge_w": 5000}, {"tou_charge_w": 4000}),
    ("huawei_solar", None, 2500, {"max_charge_w": 2500, "max_discharge_w": 5000}, {"tou_charge_w": 4000}),
    ("givenergy_givtcp", 52, None, {"max_charge_w": 3600, "max_discharge_w": 3600}, {}),
    ("deye_solarman", 52, 8000, {"max_charge_w": 5120, "max_discharge_w": 3200}, {"tou_charge_w": 3072}),
    ("deye_solarman", None, None, {}, {}),
    ("foxess_modbus", 200, 9000, {"max_charge_w": 7000, "max_discharge_w": 3200}, {}),
    ("sigenergy", None, 9000, {"max_charge_w": 6000}, {})])
def test_plan_uses_inverter_power(brand, volts, own, bat, site):
    es, st = setup(brand)
    assert M.limits(M.fields(brand, es, st), volts, own, None) == (bat, site)


def test_bounds_shown_next_to_the_set_value():
    from types import SimpleNamespace as NS
    inv, st = {"bms_limit_ladowania": "sensor.a", "bms_limit_rozladowania": "sensor.b"}, {"sensor.a": {"state": "80"}, "sensor.b": {"state": "0"}}
    assert M.bounds(NS(inverter_ac_w=5000), inv, st) == {"ac_w": 5000, "ac_domyslne": False, "siec_w": 5000, "siec_wpisane": None, "bms_lad_a": 80, "bms_rozl_a": None}
    assert M.bounds(NS(inverter_ac_w=None), {}, {}) == {"ac_w": 3000, "ac_domyslne": True, "siec_w": 3000, "siec_wpisane": None, "bms_lad_a": None, "bms_rozl_a": None}


def test_inverter_power_is_saved_without_touching_other_settings():
    from domplan.ha import devices as DV
    old = {"rdzen": {"falownik": {"marka": "solis_esphome", "nazwa": "S", "encje": {"moc_pv": "sensor.pv"}, "parametry": {"pojemnosc_baterii_kwh": 20.0, "limit_falownika_w": 3000.0}}}, "dodatkowe": [{"id": "a"}], "auto": ["x"]}
    new = DV.save_inverter_power(old, {"limit_falownika_w": "3300", "moc_z_sieci_w": 3050, "pojemnosc_baterii_kwh": 1})
    assert new["rdzen"]["falownik"]["parametry"] == {"pojemnosc_baterii_kwh": 20.0, "limit_falownika_w": 3300.0, "moc_z_sieci_w": 3050.0}
    assert new["rdzen"]["falownik"]["encje"] == {"moc_pv": "sensor.pv"} and new["rdzen"]["falownik"]["marka"] == "solis_esphome"
    assert new["auto"] == ["x"] and new["dodatkowe"] == [{"id": "a"}] and old["rdzen"]["falownik"]["parametry"]["limit_falownika_w"] == 3000.0
    assert DV.save_inverter_power(old, {"limit_falownika_w": ""})["rdzen"]["falownik"]["parametry"]["limit_falownika_w"] is None
    for bad in ({"limit_falownika_w": 50}, {"moc_z_sieci_w": "x"}, {}):
        with pytest.raises(DV.DeviceError):
            DV.save_inverter_power(old, bad)


def test_bounds_keep_output_and_grid_charging_apart():
    from types import SimpleNamespace as NS
    b = M.bounds(NS(inverter_ac_w=3300, grid_charge_max_w=3050), {}, {})
    assert (b["ac_w"], b["siec_w"], b["siec_wpisane"]) == (3300, 3050, 3050)
    b = M.bounds(NS(inverter_ac_w=3300, grid_charge_max_w=None), {}, {})
    assert (b["siec_w"], b["siec_wpisane"]) == (3300, None)
