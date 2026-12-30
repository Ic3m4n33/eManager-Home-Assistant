"""Pompy innych marek: udawany dom z encjami i kluczami spisanymi z kodu każdej integracji, prawdziwe wykrywanie i prawdziwy sterownik.
Nazwy encji są celowo przypadkowe: rozpoznanie musi działać tylko po integracji i stałym kluczu."""
from datetime import datetime, timedelta

import pytest

from domplan.ha import devices as DV
from domplan.ha import drivers as DRV
from domplan.ha import flow as FL
from domplan.ha import pompa_ster as PS
from domplan.ha import pompy as P
from domplan.ha.client import HAClient, HAError
from domplan.ha.store import Store

M, T0 = timedelta(minutes=1), datetime(2026, 12, 29, 17)
WHY = {"pl": "bateria sprzedaje teraz prąd", "en": "the battery is selling power now"}
SAVE, REST, HEAT = ({"zamiar": z, "do": None, "powod": WHY} for z in ("oszczedzaj", "normalnie", "magazynuj"))
C = {"unit_of_measurement": "°C"}
W, KW = {"unit_of_measurement": "W", "device_class": "power"}, {"unit_of_measurement": "kW", "device_class": "power"}


def clim(t, lo=10, hi=30, step=0.5, cur=21, **kw):
    return {"temperature": t, "min_temp": lo, "max_temp": hi, "target_temp_step": step, "current_temperature": cur, "supported_features": 1, **kw}


def tank(t, cur=49, lo=40, hi=60, f=3):
    return {"temperature": t, "min_temp": lo, "max_temp": hi, "current_temperature": cur, "supported_features": f}


def num(lo, hi, step=1, **kw):
    return {"min": lo, "max": hi, "step": step, **kw}


# integracja: (encje [(domena, unique_id, stan, atrybuty)], role, które muszą się znaleźć, {klucz uid: wartość przy oszczędzaniu}, {… przy zapasie})
V = "mypyllant_ab12"
HOMES = {
    "melcloud": ([("water_heater", "SN1", "heat_pump", tank(50)), ("climate", "SN1-1", "heat", clim(20.5)), ("select", "SN1-1-operation_mode", "room", {}),
                  ("number", "SN1-1-flow_temperature", "unavailable", num(25, 60)), ("sensor", "SN1-MAC-outside_temperature", "6", C), ("sensor", "SN1-MAC-tank_temperature", "49", C),
                  ("sensor", "SN1-MAC-system_flow_temperature", "38", C)], {"temperatura", "temp_zasilania", "temp_zewn_pompy"}, {"SN1-1": 19.5, "SN1": 42}, {"SN1-1": 21.5, "SN1": 55}),
    "melcloudhome": ([("water_heater", "u1_tank", "eco", tank(50)), ("climate", "u1_zone_1", "heat", clim(21, preset_mode="room")), ("sensor", "u1_tank_temperature", "49", C),
                      ("sensor", "u1_outdoor_temperature", "6", C), ("sensor", "u1_flow_temperature", "38", C), ("sensor", "u1_operation_status", "heating_zones", {})],
                     {"temperatura", "temp_zasilania", "temp_zewn_pompy", "co_grzeje"}, {"u1_zone_1": 20, "u1_tank": 42}, {"u1_zone_1": 22, "u1_tank": 55}),
    "melcloud_home": ([("water_heater", "u1_hot_water", "heat_pump", tank(50)), ("climate", "u1_zone_1", "heat", clim(21)), ("sensor", "u1_tank_water_temperature", "49", C),
                       ("sensor", "u1_outdoor_temperature", "6", C), ("sensor", "u1_operation_status", "heating_water", {})],
                      {"temperatura", "temp_zewn_pompy", "co_grzeje"}, {"u1_hot_water": 42}, {"u1_hot_water": 55}),
    "mypyllant": ([("water_heater", f"{V}_domestic_hot_water_255_base", "Time Controlled", tank(50)), ("climate", f"{V}_zone_0_climate", "heat_cool", clim(21, preset_mode="none")),
                   ("sensor", f"{V}_home_outdoor_temperature", "6", C), ("sensor", f"{V}_home_system_flow_temperature", "38", C), ("sensor", f"{V}_home_energy_manager_state", "HEATING", {}),
                   ("sensor", f"{V}_domestic_hot_water_255_tank_temperature", "49", C), ("sensor", f"{V}_device_77_aa_current_power", "900", W)],
                  {"moc", "temperatura", "temp_zasilania", "temp_zewn_pompy", "co_grzeje"}, {f"{V}_zone_0_climate": 20, f"{V}_domestic_hot_water_255_base": 42},
                  {f"{V}_zone_0_climate": 22, f"{V}_domestic_hot_water_255_base": 55}),
    "daikin_onecta": ([("water_heater", "gw1_tk", "heat_pump", tank(50)), ("climate", "gw1_mz_roomTemperature", "heat", clim(21)), ("number", "gw1_mz_leavingWaterOffset", "0", num(-10, 10)),
                       ("sensor", "gw1_mz_sensory_data_outdoorTemperature", "6", C), ("sensor", "gw1_mz_sensory_data_leavingWaterTemperature", "38", C), ("sensor", "gw1_tk_sensory_data_tankTemperature", "49", C)],
                      {"temperatura", "temp_zasilania", "temp_zewn_pompy"}, {"gw1_mz_leavingWaterOffset": -3, "gw1_tk": 42}, {"gw1_mz_leavingWaterOffset": 2, "gw1_tk": 55}),
    "daikin_altherma": ([("water_heater", "S9-heater", "heat_pump", tank(50)), ("number", "S9-SpaceHeating-temp-control", "40", num(25, 55)), ("sensor", "S9-SpaceHeating-OutdoorTemperature", "6", C),
                         ("sensor", "S9-SpaceHeating-LeavingWaterTemperatureCurrent", "38", C), ("sensor", "S9-HotWaterTank-current-temperature", "49", C)],
                        {"temperatura", "temp_zasilania", "temp_zewn_pompy"}, {"S9-SpaceHeating-temp-control": 35, "S9-heater": 42}, {"S9-heater": 55}),
    "smartthings": ([("water_heater", "d1_main", "eco", tank(50)), ("climate", "d1_INDOOR1", "heat", clim(38, 25, 65, 1)), ("sensor", "d1_main_powerConsumptionReport_powerConsumption_power_meter", "900", W),
                     ("sensor", "d1_INDOOR_samsungce.ehsDiverterValve_position_position", "room", {})], {"moc", "temperatura", "co_grzeje"}, {"d1_INDOOR1": 33, "d1_main": 42}, {"d1_INDOOR1": 40, "d1_main": 55}),
    "vicare": ([("binary_sensor", "g_d-compressor_active-0", "on", {}), ("number", "g_d-heating curve shift-0", "0", num(-13, 40)), ("climate", "g_d-heating-0", "auto", clim(21)),
                ("number", "g_d-dhw_temperature", "50", num(10, 60)), ("sensor", "g_d-outside_temperature", "6", C), ("sensor", "g_d-supply_temperature-0", "38", C),
                ("sensor", "g_d-dhw_storage_temperature", "49", C), ("sensor", "g_d-power_consumption_current", "900", W)],
               {"moc", "temperatura", "temp_zasilania", "temp_zewn_pompy"}, {"g_d-heating curve shift-0": -3, "g_d-dhw_temperature": 42}, {"g_d-heating curve shift-0": 2, "g_d-dhw_temperature": 55}),
    "lg_thinq": ([("climate", "d_climate_system_boiler", "heat", clim(21, 16, 30, 1)), ("water_heater", "d_water_heater", "heat_pump", tank(50)), ("sensor", "d_room_out_water_current_temperature", "38", C)],
                 {"temperatura", "temp_zasilania"}, {"d_climate_system_boiler": 20, "d_water_heater": 42}, {"d_climate_system_boiler": 22, "d_water_heater": 55}),
    "lg_heatpump": ([("water_heater", "e1_dhw", "on", tank(50)), ("climate", "e1_circuit_1", "auto", clim(None, 16, 30)), ("number", "e1_shift_in_auto_mode_circuit_1", "0", num(-5, 5)),
                     ("sensor", "e1_outdoor_temperature", "6", C), ("sensor", "e1_water_outlet_temperature", "38", C), ("sensor", "e1_dhw_tank_temperature", "49", C)],
                    {"temperatura", "temp_zasilania", "temp_zewn_pompy"}, {"e1_shift_in_auto_mode_circuit_1": -3, "e1_dhw": 42}, {"e1_shift_in_auto_mode_circuit_1": 2, "e1_dhw": 55}),
    "grant_aerona3": ([("sensor", "ashp_e1_input_9", "38", C), ("sensor", "ashp_e1_input_16", "49", C), ("sensor", "ashp_e1_input_6", "6", C), ("sensor", "ashp_e1_current_power", "900", W),
                       ("binary_sensor", "ashp_e1_defrost_active", "off", {}), ("number", "e1_number_holding_28", "50", num(40, 60))],
                      {"moc", "temperatura", "temp_zasilania", "temp_zewn_pompy", "odszranianie"}, {"e1_number_holding_28": 42}, {"e1_number_holding_28": 55}),
    "econet24_cloud": ([("sensor", "U_compressor_freq", "40", {"unit_of_measurement": "Hz"}), ("sensor", "U_electric_power", "0.9", KW), ("sensor", "U_heating_power", "3.2", KW), ("sensor", "U_dhw_temp", "49", C),
                        ("sensor", "U_flow_temp", "38", C), ("sensor", "U_outdoor_temp", "6", C), ("sensor", "U_three_way_valve", "heating", {}), ("number", "U_dhw_target", "50", num(35, 65)),
                        ("select", "U_dhw_mode", "schedule", {}), ("number", "U_circuit1_curve_shift", "0", num(-20, 20)), ("number", "U_circuit2_curve_shift", "0", num(-20, 20)),
                        ("number", "U_fixed_flow_temp", "40", num(24, 75)), ("select", "U_circuit1_regulation", "weather", {}), ("select", "U_circuit1_mode", "schedule", {}),
                        ("select", "U_circuit2_mode", "off", {}), ("select", "U_season_mode", "auto", {})],
                       {"moc", "moc_cieplna", "temperatura", "temp_zasilania", "temp_zewn_pompy", "sprezarka", "co_grzeje"}, {"U_circuit1_curve_shift": -3, "U_dhw_target": 42}, {"U_circuit1_curve_shift": 2, "U_dhw_target": 55}),
    "ems_esp": ([("sensor", "boiler_hpactivity", "heating", {}), ("sensor", "boiler_hpcurrpower", "900", W), ("sensor", "boiler_curflowtemp", "38", C), ("sensor", "boiler_outdoortemp", "6", C),
                 ("sensor", "boiler_dhw_curtemp", "49", C), ("number", "thermostat_dhw_settemp", "50", num(30, 80)), ("select", "thermostat_dhw_mode", "comfort", {}),
                 ("number", "thermostat_hc1_seltemp", "20.5", num(5, 30, .5)), ("select", "thermostat_hc1_mode", "auto", {}), ("switch", "boiler_dhw_disinfecting", "off", {})],
                {"moc", "temperatura", "temp_zasilania", "temp_zewn_pompy", "co_grzeje"}, {"thermostat_hc1_seltemp": 19.5, "thermostat_dhw_settemp": 42}, {"thermostat_hc1_seltemp": 21.5, "thermostat_dhw_settemp": 55}),
    "bosch_homecom": ([("climate", "D-hc1", "auto", clim(21, 5, 30)), ("water_heater", "D-dhw1", "manual", tank(50)), ("sensor", "D-outdoor-temperature", "6", C), ("sensor", "D-hs-supply-temperature", "38", C),
                       ("sensor", "D-local_compressor_power", "900", W)], {"moc", "temperatura", "temp_zasilania", "temp_zewn_pompy"}, {"D-hc1": 20, "D-dhw1": 42}, {"D-hc1": 22, "D-dhw1": 55}),
    "nibe_heatpump": ([("sensor", "E-40004", "6", C), ("sensor", "E-40008", "38", C), ("sensor", "E-40013", "49", C), ("sensor", "E-43086", "Heat", {}), ("number", "E-47011", "0", num(-10, 10))],
                      {"temperatura", "temp_zasilania", "temp_zewn_pompy", "co_grzeje"}, {"E-47011": -2}, {"E-47011": 2}),
    "myuplink": ([("sensor", "X-40004", "6", C), ("sensor", "X-40008", "38", C), ("sensor", "X-40013", "49", C), ("number", "X-47011", "0", num(-10, 10))],
                 {"temperatura", "temp_zasilania", "temp_zewn_pompy"}, {"X-47011": -2}, {"X-47011": 2}),
    "hitachi_yutaki": ([("sensor", "h_water_outlet_temp", "38", C), ("sensor", "h_outdoor_temp", "6", C), ("sensor", "h_electrical_power", "0.9", KW), ("binary_sensor", "h_defrost", "off", {}),
                        ("water_heater", "h_dhw", "heat_pump", tank(50)), ("climate", "h_circuit1_climate", "heat", clim(21, 5, 35)), ("binary_sensor", "h_antilegionella_cycle", "off", {})],
                       {"moc", "temperatura", "temp_zasilania", "temp_zewn_pompy", "odszranianie"}, {"h_circuit1_climate": 20, "h_dhw": 42}, {"h_circuit1_climate": 22, "h_dhw": 55}),
    "stiebel_eltron_isg": ([("sensor", "s_outdoor_temperature", "6", C), ("sensor", "s_flow_temperature", "38", C), ("sensor", "s_actual_temperature_water", "49", C), ("sensor", "s_current_power_consumption", "0.9", KW),
                            ("number", "s_comfort_temperature_target_hk1", "21", num(5, 30, .1)), ("number", "s_comfort_water_temperature_target", "50", num(10, 60, .1))],
                           {"moc", "temperatura", "temp_zasilania", "temp_zewn_pompy"}, {"s_comfort_temperature_target_hk1": 20, "s_comfort_water_temperature_target": 42},
                           {"s_comfort_temperature_target_hk1": 22, "s_comfort_water_temperature_target": 55}),
    "luxtronik2": ([("sensor", "sensor.lx_flow_in_temperature", "38", C), ("sensor", "sensor.lx_outdoor_temperature", "6", C), ("sensor", "sensor.lx_dhw_temperature", "49", C), ("sensor", "sensor.lx_status", "heating", {}),
                    ("sensor", "sensor.lx_current_power_consumption", "900", W), ("number", "number.lx_dhw_target_temperature", "50", num(30, 65, .5)), ("number", "number.lx_heating_target_correction", "0", num(-5, 5, .5)),
                    ("select", "select.lx_heating_mode", "automatic", {}), ("water_heater", "water_heater.lx_domestic_water", "heat_pump", tank(50))],
                   {"moc", "temperatura", "temp_zasilania", "temp_zewn_pompy", "co_grzeje"}, {"number.lx_heating_target_correction": -3, "number.lx_dhw_target_temperature": 42},
                   {"number.lx_heating_target_correction": 2, "number.lx_dhw_target_temperature": 55}),
    "midea_ac_lan": ([("climate", "midea_ac_lan.9_climate_zone1", "heat", clim(38, 25, 55, 1)), ("water_heater", "midea_ac_lan.9_water_heater", "on", tank(50)), ("switch", "midea_ac_lan.9_zone1_curve", "off", {}),
                      ("sensor", "midea_ac_lan.9_tank_actual_temperature", "49", C), ("sensor", "midea_ac_lan.9_temp_tw_out", "38", C), ("sensor", "midea_ac_lan.9_outdoor_temperature", "6", C),
                      ("sensor", "midea_ac_lan.9_instant_power0", "900", W), ("switch", "midea_ac_lan.9_fast_dhw", "off", {})],
                     {"moc", "temperatura", "temp_zasilania", "temp_zewn_pompy"}, {"midea_ac_lan.9_climate_zone1": 33, "midea_ac_lan.9_water_heater": 42}, {"midea_ac_lan.9_climate_zone1": 40, "midea_ac_lan.9_water_heater": 55}),
}
MODEL = {"mypyllant": "aroTHERM plus VWL 75/6", "bosch_homecom": "Compress 5800i"}
ALL = sorted(HOMES)


class House:
    def __init__(self, name, entry="e1", tag="a", without=()):
        self.changed = set()
        self.name, self.st, self.reg, self.by, self.calls, self.now, self.notes, self.store = name, {}, {}, {}, [], T0, [], Store(None)
        self.add(name, entry, tag, without)
        self.st["sensor.salon"] = {"state": "21", "attributes": C}
        self.st["sensor.dwor"] = {"state": "6", "attributes": C}
        self.dev = {"id": "hp", "kategoria": "pompa_ciepla", "marka": P.INTEGRACJE[name]["marka"], "encje": {"temp_zewn_pompy": "sensor.dwor", **(self.detect() or {}), "temp_pokoju": "sensor.salon"}}
        self.mode("inteligentny")

    def add(self, name, entry="e1", tag="a", without=(), other=None):
        for i, (dom, uid, state, a) in enumerate(HOMES[name][0]):
            if uid in without:
                continue
            e = f"{dom}.moja_{tag}{i}"
            uid = other(uid) if other else uid
            self.st[e], self.reg[e] = {"state": state, "attributes": dict(a)}, {"platforma": P.INTEGRACJE[name]["integracja"], "uid": uid, "wpis": entry, "model": MODEL.get(name, "")}
            self.by[uid] = e

    def ents(self):
        return DV.entity_list(self.st, self.reg)

    def detect(self, taken=()):
        return P.wykryj(P.INTEGRACJE[self.name]["marka"], self.ents(), taken)

    def mode(self, m, glob="sterowanie", **kw):
        self.store.set_control({**self.store.control_copy(), "tryb": glob, "pompa": {"tryb": m, "min_pokoj": 19, "min_woda": 42, **kw}})

    def registry(self):
        return self.reg

    def val(self, uid):
        return float(PS.reading(self.st, self.by[uid]))

    def pump_call(self, dom, srv, data, confirmed=False):
        kind, fields = HAClient.PUMP_CALLS[(dom, srv)]                      # ta sama lista, której pilnuje prawdziwy klient
        e = data["entity_id"]
        assert confirmed and e.startswith(kind + ".") and set(data) <= fields | {"entity_id"}
        v, st = data.get("value", data.get("temperature")), self.st[e]
        self.calls.append((self.reg[e]["uid"], srv, v))
        self.changed.add(e)
        if srv == "cancel_quick_veto":
            st["attributes"].update(temperature=self.schedule, preset_mode="none")
        elif srv == "set_quick_veto":
            self.schedule = st["attributes"]["temperature"]
            st["attributes"].update(temperature=v, preset_mode="boost")
        elif kind == "number":
            st["state"] = str(v)
        else:
            st["attributes"]["temperature"] = v

    def step(self, want, n=1):
        for _ in range(n):
            DRV.set_registry(self.reg)
            r = PS.step(self, self.store, None, [self.dev], {e: {**x, "attributes": dict(x["attributes"])} for e, x in self.st.items()}, self.now, want, lambda k, *a: self.notes.append(k))
            self.now += M
        return r

    def view(self):
        DRV.set_registry(self.reg)
        return PS.view(self, self.store, self.dev, self.st)


@pytest.fixture(autouse=True)
def _reg():
    yield
    DRV.set_registry({})


def test_every_integration_in_the_catalogue_is_tested():
    assert set(HOMES) == set(P.INTEGRACJE)
    assert set(P.MARKI) == {p["marka"] for p in P.INTEGRACJE.values()} and set(P.MARKI) <= set(DV.CATALOG["pompa_ciepla"]["brands"])


@pytest.mark.parametrize("name", ALL)
def test_pump_is_found_by_itself_with_all_its_readings(name):
    h = House(name)
    got = DV.suggest(h.ents(), [])
    assert [(g["kategoria"], g["marka"]) for g in got] == [("pompa_ciepla", P.INTEGRACJE[name]["marka"])]
    assert set(got[0]["encje"]) == HOMES[name][1]
    ok = DV.validate({**got[0], "nazwa": "Pompa"}, set(h.st))                 # to samo, co przycisk Dodaj i Zapisz
    assert {r: e for r, e in ok["encje"].items() if e} == got[0]["encje"]
    assert DV.suggest(h.ents(), [ok]) == []                                   # dodanej pompy nie proponujemy drugi raz
    x = FL._pump({"encje": got[0]["encje"]}, h.st)
    assert x["temp"] == (38 if "temp_zasilania" in got[0]["encje"] else 49)


@pytest.mark.parametrize("name", ALL)
def test_eases_during_a_sale_stores_when_cheap_and_puts_everything_back(name):
    for want, expect in ((SAVE, HOMES[name][2]), (HEAT, HOMES[name][3])):
        h = House(name)
        before = {uid: h.val(uid) for uid in expect}
        r = h.step(want)
        assert {u: v for u, _, v in h.calls} == expect, r["powod"]
        h.step(want, 60)
        assert len(h.calls) == len(expect)                                    # ani jednego zapisu więcej
        h.step(REST, 3)
        assert {uid: h.val(uid) for uid in expect} == before and not h.store.pump_copy().get("trwa") and len(h.calls) == 2 * len(expect)
        assert not h.notes


@pytest.mark.parametrize("name", ALL)
def test_trial_and_comfort_write_nothing(name):
    h = House(name)
    h.mode("inteligentny", "proba")
    assert h.step(SAVE, 5)["stan"] == "proba"
    h.mode("komfort")
    h.step(SAVE, 5)
    assert not h.calls


@pytest.mark.parametrize("name", ALL)
def test_manual_mode_writes_one_chosen_value(name):
    h = House(name)
    h.mode("reczny")
    fields = h.view()["recznie"]
    assert len(fields) == len(HOMES[name][2])
    for f in fields:
        PS.set_manual(h, h.store, h.dev, h.st, f["klucz"], f["teraz"] - 1, T0)
        with pytest.raises(PS.PumpError):
            PS.set_manual(h, h.store, h.dev, h.st, f["klucz"], f["max"] + 1, T0)
    assert len(h.calls) == len(fields)


@pytest.mark.parametrize("name", ALL)
def test_text_says_exactly_what_this_pump_allows(name):
    h = House(name)
    v = h.view()
    eased = HOMES[name][2]
    for lg, only, stop in (("pl", "tylko czytam", "Nie rusza teraz"), ("en", "is read only", "It leaves")):
        assert (v["braki"] is None) == (len(eased) == 2)
        if v["braki"]:
            assert only in v["braki"][lg] and stop in v["opis"]["n"][lg]
        assert len(v["czesci"]) == len(eased)                                  # granicy, która nic nie robi, nie pokazujemy
        assert "test" not in (v["opis"]["d"][lg] + v["opis"]["n"][lg]).lower()
    assert v["moze"] and DV.involvement(h.dev, h.store.control_copy()) == "steruje"


@pytest.mark.parametrize("name", ALL)
def test_two_pumps_are_never_mixed(name):
    h = House(name)
    mark = {"mypyllant": "ab12", "luxtronik2": ".lx_", "grant_aerona3": "e1_", "midea_ac_lan": "lan.9"}.get(name)       # numer pompy w kluczu
    h.add(name, "e2", "b", other=(lambda u: u.replace(mark, mark[0] + "7" + mark[1:])) if mark else lambda u: "Z" + u)
    first = h.detect()
    second = h.detect(first.values())
    assert second and not set(first.values()) & set(second.values()) and set(second) == set(first)
    h.dev["encje"] = {"temp_zewn_pompy": "sensor.dwor", **second, "temp_pokoju": "sensor.salon"}
    h.step(SAVE)
    assert len(h.calls) == len(HOMES[name][2]) and {h.reg[e]["wpis"] for e in h.changed} == {"e2"}


@pytest.mark.parametrize("name", ALL)
def test_cold_house_frost_and_missing_sensor_leave_heating_alone(name):
    heat = [k for k in HOMES[name][2]][:-1] if len(HOMES[name][2]) == 2 else ([] if P.INTEGRACJE[name]["nie"].get("dom") else list(HOMES[name][2]))
    for change in (lambda h: h.dev["encje"].pop("temp_pokoju"), lambda h: h.st["sensor.salon"].update(state="19.1"), lambda h: h.st[h.dev["encje"]["temp_zewn_pompy"]].update(state="-9"),
                   lambda h: h.dev["encje"].pop("temp_zewn_pompy")):
        h = House(name)
        change(h)
        h.step(SAVE, 10)
        assert not {u for u, *_ in h.calls} & set(heat)


def one(name, uid, state=None, **attrs):
    h = House(name)
    x = h.st[h.by[uid]]
    x["state"] = state or x["state"]
    x["attributes"].update(attrs)
    h.step(SAVE)
    return h, {u for u, *_ in h.calls}


@pytest.mark.parametrize("name,uid,state,attrs,left", [
    ("melcloud", "SN1-1-operation_mode", "curve", {}, {"SN1"}), ("melcloud", "SN1", "off", {}, {"SN1-1"}), ("melcloud", "SN1", "performance", {}, {"SN1-1"}),
    ("melcloud", "SN1-1", "off", {}, {"SN1"}), ("melcloud", "SN1-1", "cool", {}, {"SN1"}),
    ("melcloudhome", "u1_zone_1", None, {"preset_mode": "curve"}, {"u1_tank"}), ("melcloudhome", "u1_operation_status", "legionella_prevention", {}, {"u1_zone_1"}),
    ("mypyllant", f"{V}_zone_0_climate", None, {"preset_mode": "boost"}, {f"{V}_domestic_hot_water_255_base"}), ("mypyllant", f"{V}_domestic_hot_water_255_base", "Cylinder Boost", {}, {f"{V}_zone_0_climate"}),
    ("smartthings", "d1_INDOOR1", "auto", {"temperature": None}, {"d1_main"}), ("smartthings", "d1_main", "heat_pump", {"supported_features": 2}, {"d1_INDOOR1"}),
    ("smartthings", "d1_INDOOR1", None, {"min_temp": 12, "max_temp": 50}, {"d1_main"}),
    ("vicare", "g_d-heating-0", "off", {}, {"g_d-dhw_temperature"}), ("econet24_cloud", "U_circuit1_regulation", "fixed", {}, {"U_fixed_flow_temp", "U_dhw_target"}),
    ("econet24_cloud", "U_season_mode", "summer", {}, {"U_dhw_target"}), ("econet24_cloud", "U_dhw_mode", "off", {}, {"U_circuit1_curve_shift"}),
    ("ems_esp", "thermostat_dhw_mode", "eco", {}, {"thermostat_hc1_seltemp"}), ("ems_esp", "boiler_dhw_disinfecting", "on", {}, {"thermostat_hc1_seltemp"}),
    ("ems_esp", "thermostat_hc1_mode", "off", {}, {"thermostat_dhw_settemp"}), ("bosch_homecom", "D-dhw1", "auto", {}, {"D-hc1"}), ("bosch_homecom", "D-hc1", "auto", {"hvac_action": "cooling"}, {"D-dhw1"}),
    ("lg_heatpump", "e1_circuit_1", "heat", {"temperature": 38, "min_temp": 20, "max_temp": 60}, {"e1_circuit_1", "e1_dhw"}), ("lg_heatpump", "e1_circuit_1", "heat", {"temperature": 21}, {"e1_dhw"}),
    ("midea_ac_lan", "midea_ac_lan.9_zone1_curve", "on", {}, {"midea_ac_lan.9_water_heater"}), ("midea_ac_lan", "midea_ac_lan.9_fast_dhw", "on", {}, {"midea_ac_lan.9_climate_zone1"}),
    ("luxtronik2", "water_heater.lx_domestic_water", "off", {}, {"number.lx_heating_target_correction"}), ("luxtronik2", "select.lx_heating_mode", "off", {}, {"number.lx_dhw_target_temperature"}),
    ("hitachi_yutaki", "h_antilegionella_cycle", "on", {}, {"h_circuit1_climate"}), ("hitachi_yutaki", "h_defrost", "on", {}, set()),
])
def test_only_settings_that_mean_something_now(name, uid, state, attrs, left):
    assert one(name, uid, state, **attrs)[1] == left


def test_vaillant_schedule_is_never_rewritten():
    h, uid = House("mypyllant"), f"{V}_zone_0_climate"
    h.st[h.by[uid]]["state"] = "auto"
    h.step(SAVE, 30)
    assert (uid, "set_quick_veto", 20.0) in h.calls and not [c for c in h.calls if c[0] == uid and c[1] == "set_temperature"]
    h.schedule = 20.0                                                          # w tym czasie harmonogram przeszedł na chłodniejszą porę
    h.step(REST, 3)
    assert (uid, "cancel_quick_veto", None) in h.calls and not h.store.pump_copy().get("trwa") and h.val(uid) == 20
    h.step(REST, 60)
    assert len([c for c in h.calls if c[0] == uid]) == 2
    assert "Quick Veto" in h.view()["opis"]["d"]["pl"] or h.st[h.by[uid]]["state"] != "auto"


def test_half_degrees_come_back_exactly():
    h = House("melcloud")
    h.step(SAVE, 5), h.step(REST, 3)
    assert h.calls[0][2] == 19.5 and h.val("SN1-1") == 20.5


def test_other_devices_are_not_taken_for_a_heat_pump():
    ent = lambda plat, *rows: DV.entity_list({f"{d}.x{i}": {"state": s, "attributes": a} for i, (d, u, s, a) in enumerate(rows)},      # noqa: E731
                                             {f"{d}.x{i}": {"platforma": plat, "uid": u, "wpis": "e", "model": "Model"} for i, (d, u, s, a) in enumerate(rows)})
    for es in (ent("melcloud", ("climate", "SN-MAC", "cool", clim(21)), ("sensor", "SN-MAC-room_temperature", "21", C)),                       # klimatyzator
               ent("daikin_onecta", ("climate", "gw_cc_roomTemperature", "cool", clim(21)), ("sensor", "gw_cc_sensory_data_outdoorTemperature", "6", C)),
               ent("smartthings", ("sensor", "f_main_powerConsumptionReport_powerConsumption_power_meter", "90", W), ("climate", "k_main", "cool", clim(21))),   # lodówka
               ent("mypyllant", ("climate", "mypyllant_a_zone_0_climate", "auto", clim(21)), ("water_heater", "mypyllant_a_domestic_hot_water_0_base", "on", tank(50))),   # kocioł gazowy
               ent("mqtt", ("sensor", "boiler_curflowtemp", "50", C), ("sensor", "boiler_outdoortemp", "6", C), ("number", "thermostat_hc1_seltemp", "21", num(5, 30))),       # kocioł przez EMS-ESP
               ent("vicare", ("sensor", "g-outside_temperature", "6", C), ("number", "g-heating curve shift-0", "0", num(-13, 40))),
               ent("lg_thinq", ("sensor", "p_power", "90", W)), ent("midea_ac_lan", ("climate", "midea_ac_lan.1_climate", "cool", clim(21)))):
        assert [g for g in DV.suggest(es, []) if g["kategoria"] == "pompa_ciepla"] == []


def test_unknown_connection_is_read_only_and_says_so():
    h = House("melcloud")
    for r in h.reg.values():
        r["platforma"] = "esphome"
    h.dev["marka"] = "samsung"
    assert h.detect() is None and h.step(SAVE) is None and not h.calls
    v = h.view()
    assert not v["moze"] and "tylko czyta" in v["powod"]["pl"] and DV.involvement(h.dev, h.store.control_copy()) == "podglad"
    # sam nic nie wstawia, ale z listy można wybrać wszystko
    d = DV.detect("pompa_ciepla", "samsung", h.ents())
    assert not any(d["encje"].values()) and h.by["SN1-MAC-tank_temperature"] in d["kandydaci"]["temperatura"]


def test_brand_picked_wrongly_still_works():
    h = House("daikin_onecta")
    h.dev["marka"] = "inny"
    h.step(SAVE)
    assert h.calls


def test_client_lets_only_temperatures_through():
    c = HAClient.__new__(HAClient)
    sent = []
    c._req = lambda *a, **k: sent.append(a)
    c.pump_call("climate", "set_temperature", {"entity_id": "climate.x", "temperature": 20}, confirmed=True)
    c.pump_call("mypyllant", "set_quick_veto", {"entity_id": "climate.x", "temperature": 20, "duration_hours": 3}, confirmed=True)
    assert len(sent) == 2
    for dom, srv, data in (("climate", "set_temperature", {"entity_id": "climate.x", "temperature": 20, "hvac_mode": "off"}), ("climate", "set_hvac_mode", {"entity_id": "climate.x"}),
                           ("climate", "turn_off", {"entity_id": "climate.x"}), ("water_heater", "set_operation_mode", {"entity_id": "water_heater.x"}),
                           ("climate", "set_temperature", {"entity_id": "switch.x", "temperature": 20}), ("mypyllant", "set_holiday", {"entity_id": "climate.x"})):
        with pytest.raises(HAError):
            c.pump_call(dom, srv, data, confirmed=True)
    assert len(sent) == 2


def test_pump_without_a_power_sensor_still_says_what_it_does():
    h = House("melcloud_home")
    f = FL._pump(h.dev, h.st)
    assert f["robi"] == "woda" and f["temp"] == 49
    assert FL.pump_says("tank") is None and FL.pump_says("idle") == "czeka" and FL.pump_says("defrost") == "odszrania"
