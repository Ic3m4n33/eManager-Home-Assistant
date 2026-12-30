"""Pompy ciepła: stałe szablony integracji Home Assistanta (odczyty i encje do ustawiania) dla marek spoza Panasonica.

Definicja integracji się nie zmienia: użytkownik może nadać encji dowolną nazwę, ale jej klucz (unique_id) nadaje integracja.
Dlatego wszystko poniżej to domena + stała końcówka klucza, spisane z kodu integracji (grudzień 2026). Początek klucza („p”) to
numer pompy albo wpisu: encje jednej pompy mają ten sam początek, więc dom z dwiema pompami nigdy ich nie pomiesza.
Użytkownik wybiera markę, a integrację rozpoznajemy sami.

Nowa pompa = nowy wpis: „integracja”, „kotwica” (encja, po której wiadomo, że to pompa ciepła, a nie kocioł czy klimatyzator),
„role” (odczyty), „encje” (nastawy i to, od czego zależy ich znaczenie), „strefy” (co znaczy nastawa ogrzewania).
Jak bezpiecznie zmieniać nastawy, wie pompa_ster.py – tutaj są tylko fakty o integracjach.
"""
from __future__ import annotations

import re


def _k(dom: str, koniec: str, start: str = r".+"):
    return dom, re.compile(rf"^(?P<p>{start}){koniec}$", re.I)


# ---- skróty: s = sensor, b = binary_sensor, n = number, c = climate, w = water_heater, e = select, x = switch ----
s, b, n, c, w, e, x = ((lambda k, st=r".+", d=d: _k(d, k, st)) for d in ("sensor", "binary_sensor", "number", "climate", "water_heater", "select", "switch"))
UUID = r"[^_]+"

# Strefa: (klucz encji, rodzaj, warunek). Rodzaj: „pokoj” / „woda” / „krzywa” / „zakres” (rozstrzyga zakres nastawy).
# Warunek: None, (klucz encji, atrybut lub None = stan, {dozwolone wartości}, powód, gdy inna) albo lista takich warunków.
# None w zbiorze wartości = może nie być takiej encji; powód None = ta nastawa jest po prostu nieużywana (działa inna).


_ECO = {"schedule", "day", "night", None}              # ecoNET24: tryby obwodu, w których grzeje


def _ems(co: str) -> str:
    return rf"boiler_{co}"


INTEGRACJE: dict[str, dict] = {
    # ---------------------------------------------------------------- Mitsubishi Ecodan
    "melcloud": {
        "marka": "ecodan", "nazwa": "MELCloud", "integracja": "melcloud", "kotwica": ("woda",),
        "role": {"temperatura": [s(r"-[^-]+-tank_temperature"), w("")], "temp_zasilania": [s(r"-[^-]+-system_flow_temperature"), s(r"-[^-]+-flow_temperature")],
                 "temp_powrotu": [s(r"-[^-]+-system_return_temperature"), s(r"-[^-]+-return_temperature")], "temp_zewn_pompy": [s(r"-[^-]+-outside_temperature")],
                 "sprezarka": [s(r"-[^-]+-fan_frequency")]},
        "encje": {"woda": w("", r"[^-_]+"), "dom1": c("-1"), "dom2": c("-2"), "zas1": n("-1-flow_temperature"), "zas2": n("-2-flow_temperature"),
                  "rodzaj1": e("-1-operation_mode"), "rodzaj2": e("-2-operation_mode")},
        "strefy": [("dom1", "pokoj", ("rodzaj1", None, {"room"}, "krzywa_sama")), ("zas1", "woda", ("rodzaj1", None, {"flow"}, "krzywa_sama")),
                   ("dom2", "pokoj", ("rodzaj2", None, {"room"}, "krzywa_sama")), ("zas2", "woda", ("rodzaj2", None, {"flow"}, "krzywa_sama"))]},
    "melcloudhome": {
        "marka": "ecodan", "nazwa": "MELCloud Home (HACS)", "integracja": "melcloudhome", "kotwica": ("woda",),
        "role": {"temperatura": [s("_tank_temperature"), w("_tank")], "temp_zasilania": [s("_flow_temperature")], "temp_powrotu": [s("_return_temperature")],
                 "temp_zewn_pompy": [s("_outdoor_temperature")], "co_grzeje": [s("_operation_status")]},
        "encje": {"woda": w("_tank"), "dom1": c("_zone_1"), "dom2": c("_zone_2")},
        "strefy": [("dom1", "pokoj", ("dom1", "preset_mode", {"room"}, "krzywa_sama")), ("dom2", "pokoj", ("dom2", "preset_mode", {"room"}, "krzywa_sama"))]},
    "melcloud_home": {
        "marka": "ecodan", "nazwa": "MELCloud Home", "integracja": "melcloud_home", "kotwica": ("woda",),
        "role": {"temperatura": [s("_tank_water_temperature"), w("_hot_water")], "temp_zewn_pompy": [s("_outdoor_temperature")], "co_grzeje": [s("_operation_status")]},
        "encje": {"woda": w("_hot_water")}, "strefy": [], "nie": {"dom": "nie_mowi"}},
    # ---------------------------------------------------------------- Vaillant
    "mypyllant": {
        "marka": "vaillant", "nazwa": "myVAILLANT (HACS)", "integracja": "mypyllant", "kotwica": ("dom1", "woda"), "pewna": r"arotherm|flexotherm|geotherm|versotherm|recocompact|heat.?pump|w[aä]rmepumpe",
        "role": {"moc": [s(r"_device_.+_current_power", r"mypyllant_.+?")], "temperatura": [s(r"_domestic_hot_water_\d+_tank_temperature", r"mypyllant_.+?"), w(r"_domestic_hot_water_\d+_base", r"mypyllant_.+?")],
                 "temp_zasilania": [s(r"_home_system_flow_temperature", r"mypyllant_.+?"), s(r"_circuit_\d+_flow_temperature", r"mypyllant_.+?")],
                 "temp_zewn_pompy": [s("_home_outdoor_temperature", r"mypyllant_.+?")], "co_grzeje": [s(r"_home_energy_manager_state", r"mypyllant_.+?")]},
        "encje": {"woda": w(r"_domestic_hot_water_\d+_base", r"mypyllant_.+?"), "dom1": c("_zone_0_climate", r"mypyllant_.+?"), "dom2": c("_zone_1_climate", r"mypyllant_.+?")},
        # harmonogram myVAILLANT: zmieniamy go tylko „na chwilę” (Quick Veto, które samo wygasa), nigdy sam harmonogram
        "strefy": [("dom1", "pokoj", ("dom1", "preset_mode", {"none", "comfort", "eco", ""}, "wlasny_tryb")), ("dom2", "pokoj", ("dom2", "preset_mode", {"none", "comfort", "eco", ""}, "wlasny_tryb"))],
        "weto": True},
    # ---------------------------------------------------------------- Daikin
    "daikin_onecta": {
        "marka": "daikin", "nazwa": "Daikin Onecta (HACS)", "integracja": "daikin_onecta", "kotwica": ("woda", "lwt", "lwo", "zas", "krz"),
        "role": {"temperatura": [s("_[^_]+_sensory_data_tankTemperature", UUID), w("_[^_]+", UUID)], "temp_zasilania": [s("_[^_]+_sensory_data_leavingWaterTemperature", UUID)],
                 "temp_zewn_pompy": [s("_[^_]+_sensory_data_outdoorTemperature", UUID)], "tryb": [s("_[^_]+_operationMode", UUID)]},
        "encje": {"woda": w("_[^_]+", UUID), "dom1": c("_[^_]+_roomTemperature", UUID), "lwt": c("_[^_]+_leavingWaterTemperature", UUID), "lwo": c("_[^_]+_leavingWaterOffset", UUID),
                  "zas": n("_[^_]+_leavingWaterTemperature", UUID), "krz": n("_[^_]+_leavingWaterOffset", UUID)},
        # przesunięcie krzywej działa najłagodniej, więc ma pierwszeństwo; jedna nastawa wystarczy
        "strefy": [("krz", "krzywa", None), ("lwo", "krzywa", None), ("dom1", "pokoj", None), ("lwt", "woda", None), ("zas", "woda", None)], "jedna": True},
    "daikin_altherma": {
        "marka": "daikin", "nazwa": "Daikin Altherma (HACS, LAN)", "integracja": "daikin_altherma", "kotwica": ("woda", "zas"),
        "role": {"temperatura": [s("-HotWaterTank-current-temperature"), w("-heater")], "temp_zasilania": [s("-SpaceHeating-LeavingWaterTemperatureCurrent")],
                 "temp_zewn_pompy": [s("-SpaceHeating-OutdoorTemperature")]},
        "encje": {"woda": w("-heater"), "zas": n("-SpaceHeating-temp-control"), "dom1": n("-SpaceHeating-room-temp")},
        "strefy": [("zas", "zakres", None), ("dom1", "pokoj", None)], "jedna": True},
    # ---------------------------------------------------------------- Samsung
    "smartthings": {
        "marka": "samsung", "nazwa": "SmartThings", "integracja": "smartthings", "kotwica": ("woda", "dom1", "dom2"),
        "role": {"moc": [s("_main_powerConsumptionReport_powerConsumption_power_meter", UUID)], "temperatura": [w("_main", UUID)],
                 "co_grzeje": [s("_[^_]+_samsungce.ehsDiverterValve_position_position", UUID)]},
        "encje": {"woda": w("_main", UUID), "dom1": c("_INDOOR1?", UUID), "dom2": c("_INDOOR2", UUID)},
        "strefy": [("dom1", "zakres", None), ("dom2", "zakres", None)]},
    # ---------------------------------------------------------------- Viessmann
    "vicare": {
        "marka": "viessmann", "nazwa": "ViCare", "integracja": "vicare", "kotwica": ("sprezarka",),
        "role": {"moc": [s("-power_consumption_current(-.+)?")], "temperatura": [s("-dhw_storage_temperature"), s("-dhw_storage_top_temperature"), w(r"-\d+", r".+?")],
                 "temp_zasilania": [s(r"-supply_temperature-\d+"), s("-secondary_circuit_supply_temperature")], "temp_zewn_pompy": [s("-outside_temperature")], "temp_powrotu": [s("-return_temperature")],
                 "moc_cieplna": []},
        "encje": {"woda": n("-dhw_temperature"), "krz1": n("-heating curve shift-0"), "krz2": n("-heating curve shift-1"), "tryb1": c("-heating-0"), "tryb2": c("-heating-1"),
                  "sprezarka": b(r"-compressor_active-\d+")},
        "strefy": [("krz1", "krzywa", ("tryb1", None, {"heat", "auto", "heat_cool"}, "nie_grzeje")), ("krz2", "krzywa", ("tryb2", None, {"heat", "auto", "heat_cool"}, "nie_grzeje"))]},
    # ---------------------------------------------------------------- LG Therma V
    "lg_thinq": {
        "marka": "lg", "nazwa": "LG ThinQ", "integracja": "lg_thinq", "kotwica": ("dom1",),
        "role": {"temperatura": [w("_water_heater")], "temp_zasilania": [s("_room_out_water_current_temperature")], "temp_powrotu": [s("_room_in_water_current_temperature")]},
        "encje": {"woda": w("_water_heater"), "dom1": c("_climate_system_boiler")}, "strefy": [("dom1", "zakres", None)]},
    "lg_heatpump": {
        "marka": "lg", "nazwa": "LG Heat Pump (HACS, Modbus)", "integracja": "lg_heatpump", "kotwica": ("woda", "dom1", "krz1"),
        "role": {"temperatura": [s("_dhw_tank_temperature"), w("_dhw")], "temp_zasilania": [s("_water_outlet_temperature")], "temp_powrotu": [s("_water_inlet_temperature")],
                 "temp_zewn_pompy": [s("_outdoor_temperature")], "sprezarka": [s("_compressor_speed")]},
        "encje": {"woda": w("_dhw"), "dom1": c("_circuit_1"), "dom2": c("_circuit_2"), "krz1": n("_shift_in_auto_mode_circuit_1"), "krz2": n("_shift_in_auto_mode_circuit_2"),
                  "odszr": b("_defrosting")},
        # nastawę temperatury w pokoju ta integracja sama blokuje (niesprawdzona przez jej autorów)
        "strefy": [("krz1", "krzywa", ("dom1", None, {"auto"}, None)), ("dom1", "tylko_woda", ("dom1", None, {"heat"}, "nie_grzeje")),
                   ("krz2", "krzywa", ("dom2", None, {"auto"}, None)), ("dom2", "tylko_woda", ("dom2", None, {"heat"}, "nie_grzeje"))]},
    # ---------------------------------------------------------------- Grant
    "grant_aerona3": {
        "marka": "grant", "nazwa": "Grant Aerona3 (HACS, Modbus)", "integracja": "grant_aerona3", "kotwica": ("znak",),
        "role": {"moc": [s("_current_power")], "temperatura": [s("_input_16")], "temp_zasilania": [s("_input_9")], "temp_powrotu": [s("_input_0")], "temp_zewn_pompy": [s("_input_6")],
                 "sprezarka": [s("_input_1")], "odszranianie": [b("_defrost_active")]},
        "encje": {"znak": s("_input_9"), "woda": _k("number", "_number_holding_28", r".+")}, "przedrostek": "ashp_", "strefy": [], "nie": {"dom": "krzywa_sama"}},
    "econet24_cloud": {
        "marka": "grant", "nazwa": "ecoNET24 (HACS)", "integracja": "econet24_cloud", "kotwica": ("znak",),
        "role": {"moc": [s("_electric_power")], "moc_cieplna": [s("_heating_power")], "temperatura": [s("_dhw_temp")], "temp_zasilania": [s("_flow_temp_precise"), s("_flow_temp")],
                 "temp_powrotu": [s("_return_temp_precise"), s("_return_temp")], "temp_zewn_pompy": [s("_outdoor_temp")], "sprezarka": [s("_compressor_freq")], "co_grzeje": [s("_three_way_valve")]},
        "encje": {"znak": s("_compressor_freq"), "woda": n("_dhw_target"), "trybwody": e("_dhw_mode"), "sta1": n("(?<!circuit2)_fixed_flow_temp"), "krz1": n("_circuit1_curve_shift"), "krz2": n("_circuit2_curve_shift"),
                  "tryb1": e("_circuit1_mode"), "tryb2": e("_circuit2_mode"), "reg1": e("_circuit1_regulation"), "sezon": e("_season_mode")},
        "strefy": [("krz1", "krzywa", [("reg1", None, {"weather", None}, None), ("tryb1", None, _ECO, "nie_grzeje"), ("sezon", None, {"winter", "auto", None}, "nie_grzeje")]),
                   ("sta1", "woda", [("reg1", None, {"fixed"}, None), ("tryb1", None, _ECO, "nie_grzeje"), ("sezon", None, {"winter", "auto", None}, "nie_grzeje")]),
                   ("krz2", "krzywa", [("tryb2", None, _ECO - {None}, "nie_grzeje"), ("sezon", None, {"winter", "auto", None}, "nie_grzeje")])]},
    # ---------------------------------------------------------------- Bosch / Worcester / Buderus
    "ems_esp": {
        "marka": "bosch", "nazwa": "EMS-ESP", "integracja": "mqtt", "kotwica": ("hp",),
        "role": {"moc": [s(_ems("hpcurrpower"), ".*")], "moc_cieplna": [s(_ems("hppower"), ".*")], "temperatura": [s(_ems("dhw1?_curtemp"), ".*"), s(_ems("dhw1?_curtemp2"), ".*"), s(_ems("wwcurtemp"), ".*")],
                 "temp_zasilania": [s(_ems("curflowtemp"), ".*")], "temp_powrotu": [s(_ems("rettemp"), ".*")], "temp_zewn_pompy": [s(_ems("outdoortemp"), ".*")],
                 "co_grzeje": [s(_ems("hpactivity"), ".*")]},
        "encje": {"hp": s(_ems("hpactivity"), ".*"), "woda": n("thermostat_dhw1?_settemp", ".*"), "trybwody": e("thermostat_dhw1?_mode", ".*"), "dezynfekcja": x(_ems("dhw1?_disinfecting"), ".*"),
                  "wymus_wode": x(_ems("dhw1?_onetime"), ".*"), "dom1": n("thermostat_hc1_seltemp", ".*"), "dom2": n("thermostat_hc2_seltemp", ".*"),
                  "tryb1": e("thermostat_hc1_mode", ".*"), "tryb2": e("thermostat_hc2_mode", ".*")},
        "strefy": [("dom1", "pokoj", ("tryb1", None, {"auto", "manual", "heat"}, "nie_grzeje")), ("dom2", "pokoj", ("tryb2", None, {"auto", "manual", "heat"}, "nie_grzeje"))],
        "woda_tylko": {"comfort", "auto"}},
    "bosch_homecom": {
        "marka": "bosch", "nazwa": "Bosch HomeCom (HACS)", "integracja": "bosch_homecom", "kotwica": ("dom1", "woda"), "pewna": r"heat.?pump|compress|w[aä]rmepumpe|refrigerant|pompa ciep",
        "role": {"moc": [s("-local_compressor_power")], "moc_cieplna": [s("-local_heat_output")], "temperatura": [s(r"-dhw\d+-actual-temp"), w(r"-dhw\d+")],
                 "temp_zasilania": [s("-hs-supply-temperature"), s("-local_condenser_supply_temp")], "temp_powrotu": [s("-hs-return-temperature")], "temp_zewn_pompy": [s("-outdoor-temperature")]},
        "encje": {"woda": w(r"-dhw\d+"), "dom1": c("-hc1"), "dom2": c("-hc2")},
        "strefy": [("dom1", "pokoj", None), ("dom2", "pokoj", None)],
        "woda_tylko": {"manual"}},                       # w innym trybie integracja przy zapisie przełącza wodę na ręczny
    # ---------------------------------------------------------------- NIBE
    "nibe_heatpump": {
        "marka": "nibe", "nazwa": "Nibe Heat Pump", "integracja": "nibe_heatpump", "kotwica": ("krz1", "znak"),
        "role": {"moc": [s("-31049"), s("-32177")], "temperatura": [s("-40013"), s("-40014"), s("-30009"), s("-30010")], "temp_zasilania": [s("-40008"), s("-30006")],
                 "temp_powrotu": [s("-40012"), s("-30008")], "temp_zewn_pompy": [s("-40004"), s("-30002")], "co_grzeje": [s("-43086"), s("-31029")]},
        "encje": {"krz1": n("-(47011|40031)"), "krz2": n("-47010"), "znak": s("-(40004|30002)")},
        "strefy": [("krz1", "krzywa", None)], "nie": {"woda": "stopnie"}, "krok": 2},
    "myuplink": {
        "marka": "nibe", "nazwa": "myUplink", "integracja": "myuplink", "kotwica": ("krz1", "znak"),
        "role": {"temperatura": [s("-40013"), s("-40014")], "temp_zasilania": [s("-40008"), s("-40047")], "temp_powrotu": [s("-40012"), s("-40048")], "temp_zewn_pompy": [s("-40004"), s("-40067")]},
        "encje": {"krz1": n("-47011"), "znak": s("-(40008|40067)")},
        "strefy": [("krz1", "krzywa", None)], "nie": {"woda": "stopnie"}, "krok": 2},
    # ---------------------------------------------------------------- Hitachi
    "hitachi_yutaki": {
        "marka": "hitachi", "nazwa": "Hitachi (HACS)", "integracja": "hitachi_yutaki", "kotwica": ("znak",),
        "role": {"moc": [s("_electrical_power")], "moc_cieplna": [s("_thermal_power_heating")], "temperatura": [w("_dhw")], "temp_zasilania": [s("_water_outlet_temp")], "temp_powrotu": [s("_water_inlet_temp")],
                 "temp_zewn_pompy": [s("_outdoor_temp")], "sprezarka": [s("_compressor_frequency")], "odszranianie": [b("_defrost")]},
        "encje": {"znak": s("_water_outlet_temp"), "woda": w("_dhw"), "dom1": c("_circuit1_climate"), "dom2": c("_circuit2_climate"), "dezynfekcja": b("_antilegionella_cycle")},
        "strefy": [("dom1", "pokoj", None), ("dom2", "pokoj", None)]},
    # ---------------------------------------------------------------- Stiebel Eltron
    "stiebel_eltron_isg": {
        "marka": "stiebel", "nazwa": "Stiebel Eltron ISG (HACS)", "integracja": "stiebel_eltron_isg", "kotwica": ("znak",),
        "role": {"moc": [s("_current_power_consumption")], "temperatura": [s("_actual_temperature_water")], "temp_zasilania": [s("_flow_temperature"), s("_flow_temperature_wp1")],
                 "temp_powrotu": [s("_return_temperature"), s("_return_temperature_wp1")], "temp_zewn_pompy": [s("_outdoor_temperature")], "odszranianie": [b("_evaporator_defrost")]},
        "encje": {"znak": s("_outdoor_temperature"), "woda": n("_comfort_water_temperature_target"), "dom1": n("_comfort_temperature_target_hk1"), "dom2": n("_comfort_temperature_target_hk2")},
        "strefy": [("dom1", "pokoj", None), ("dom2", "pokoj", None)]},
    # ---------------------------------------------------------------- Alpha Innotec / Novelan
    "luxtronik2": {
        "marka": "luxtronik", "nazwa": "Luxtronik (HACS)", "integracja": "luxtronik2", "kotwica": ("znak",),
        "role": {"moc": [s("_current_power_consumption", r"sensor\..+")], "moc_cieplna": [s("_current_heat_output", r"sensor\..+")], "temperatura": [s("_dhw_temperature", r"sensor\..+")],
                 "temp_zasilania": [s("_flow_in_temperature", r"sensor\..+")], "temp_powrotu": [s("_flow_out_temperature", r"sensor\..+")], "temp_zewn_pompy": [s("_outdoor_temperature", r"sensor\..+")],
                 "co_grzeje": [s("_status", r"sensor\..+")]},
        "encje": {"znak": s("_flow_in_temperature", r"sensor\..+"), "woda": n("_dhw_target_temperature", r"number\.(?!.*extra).+"), "krz1": n("_heating_target_correction", r"number\..+"),
                  "trybdomu": e("_heating_mode", r"select\..+"), "trybwody": w("_domestic_water", r"water_heater\..+")},
        "strefy": [("krz1", "krzywa", ("trybdomu", None, {"automatic", "second_heatsource", "second heatsource", "party", None}, "nie_grzeje"))], "dziedzina": True},
    # ---------------------------------------------------------------- Midea i marki na jej elektronice
    "midea_ac_lan": {
        "marka": "midea", "nazwa": "Midea AC LAN (HACS)", "integracja": "midea_ac_lan", "kotwica": ("dom1",),
        "role": {"moc": [s("_instant_power0")], "temperatura": [s("_tank_actual_temperature"), w("_water_heater")], "temp_zasilania": [s("_temp_tw_out")], "temp_powrotu": [s("_temp_tw_in")],
                 "temp_zewn_pompy": [s("_outdoor_temperature"), s("_temp_t4")]},
        "encje": {"woda": w("_water_heater"), "dom1": c("_climate_zone1"), "dom2": c("_climate_zone2"), "krzywa1": x("_zone1_curve"), "krzywa2": x("_zone2_curve"),
                  "dezynfekcja": b("_disinfect_run"), "wymus_wode": x("_fast_dhw")},
        "strefy": [("dom1", "zakres", ("krzywa1", None, {"off", None}, "krzywa_sama")), ("dom2", "zakres", ("krzywa2", None, {"off", None}, "krzywa_sama"))]},
}
for _p in INTEGRACJE.values():
    _p.setdefault("nie", {})

# Kolejność = popularność w Wielkiej Brytanii, Irlandii i Polsce. Panasonic ma własny, starszy szablon (drivers.py).
MARKI = {
    "ecodan": ("Mitsubishi Ecodan", ["melcloud", "ecodan"]), "vaillant": ("Vaillant", ["mypyllant", "vaillant"]), "daikin": ("Daikin Altherma", ["daikin"]),
    "samsung": ("Samsung EHS", ["samsung", "smartthings"]), "viessmann": ("Viessmann", ["vicare", "viessmann"]), "grant": ("Grant Aerona", ["grant", "aerona", "econet24"]),
    "bosch": ("Bosch / Worcester / Buderus", ["ems-esp", "ems_esp", "bosch_homecom"]), "lg": ("LG Therma V", ["lg_thinq", "lg_heatpump", "therma"]),
    "nibe": ("NIBE", ["nibe", "myuplink"]), "midea": ({"pl": "Midea i pokrewne", "en": "Midea and related"}, ["midea"]),
    "hitachi": ("Hitachi Yutaki", ["hitachi", "yutaki"]), "stiebel": ("Stiebel Eltron", ["stiebel"]), "luxtronik": ("Alpha Innotec / Novelan", ["luxtronik"]),
}


OGRZ, WODA = {"pl": "ogrzewaniem", "en": "heating"}, {"pl": "ciepłą wodą", "en": "hot water"}


def opis(marka: str) -> dict:
    """Podpowiedź pod wyborem marki: które integracje rozpoznajemy i czym w każdej z nich eManager umie sterować."""
    out = {}
    for lg in ("pl", "en"):
        rows = []
        for k in integracje(marka):
            p = INTEGRACJE[k]
            co = ([OGRZ[lg]] if p["strefy"] else []) + ([WODA[lg]] if "woda" in p["encje"] else [])
            rows.append(p["nazwa"] + (": odczyty i sterowanie " if lg == "pl" else ": readings and control of ") + (" i " if lg == "pl" else " and ").join(co)
                        + ({"pl": " (samego ogrzewania ta integracja nie pozwala bezpiecznie zmieniać)", "en": " (this integration doesn't let the heating be changed safely)"}[lg] if not p["strefy"]
                           else {"pl": " (temperaturę wody nastawia się tylko w pompie)", "en": " (the water temperature can only be set in the pump)"}[lg] if "woda" not in p["encje"] else ""))
        head = {"pl": "eManager sam rozpoznaje pompę z tych integracji Home Assistanta. ", "en": "eManager recognises the pump from these Home Assistant integrations by itself. "}[lg]
        tail = {"pl": ". Przy innym połączeniu, na przykład przez własny sterownik ESPHome, wskaż odczyty z listy; takiej pompy eManager nie ustawia, tylko ją czyta.",
                "en": ". With any other connection, for example your own ESPHome controller, pick the readings from the list; eManager only reads such a pump and doesn't set it."}[lg]
        out[lg] = head + "; ".join(rows) + tail
    return out


def integracje(marka: str) -> list[str]:
    return [k for k, p in INTEGRACJE.items() if p["marka"] == marka]


def _p_of(profile: dict, rx, uid: str) -> str | None:
    """Początek klucza (numer pompy), gdy klucz pasuje do szablonu."""
    m = rx.match(uid)
    if not m:
        return None
    p = m["p"].lower()
    if profile.get("dziedzina"):                             # Luxtronik: klucz = „sensor.<przedrostek>_…”
        p = p.split(".", 1)[-1]
    pre = profile.get("przedrostek", "")
    return p[len(pre):] if pre and p.startswith(pre) else p


def _wzorce(profile: dict):
    yield from profile["encje"].values()
    for ws in profile.get("role", {}).values():
        yield from ws


def pompy(profile: dict, reg: dict) -> dict[tuple, dict]:
    """Wszystkie pompy tej integracji: {(wpis, początek klucza): {encja: rejestr}} – tylko te, które mają „kotwicę”."""
    mine = {i: r for i, r in reg.items() if r.get("platforma") == profile["integracja"] and r.get("uid")}
    out: dict[tuple, dict] = {}
    for k in profile["kotwica"]:
        dom, rx = profile["encje"][k]
        for i, r in mine.items():
            if i.startswith(dom + ".") and (p := _p_of(profile, rx, str(r["uid"]))) is not None:
                out.setdefault((r.get("wpis") or "", p), {})
    for i, r in mine.items():
        for dom, rx in _wzorce(profile):
            if i.startswith(dom + ".") and (p := _p_of(profile, rx, str(r["uid"]))) is not None and (key := (r.get("wpis") or "", p)) in out:
                out[key][i] = r
                break
    return out


def znajdz(profile: dict, ents: dict, wzorce) -> str | None:
    """Pierwsza encja pasująca do listy szablonów (kolejność szablonów = pierwszeństwo)."""
    for dom, rx in wzorce:
        hit = sorted(i for i, r in ents.items() if i.startswith(dom + ".") and rx.match(str(r["uid"])))
        if hit:
            return hit[0]
    return None


def odczyty(profile: dict, ents: dict) -> dict:
    out, used = {}, set()
    for rola, ws in profile["role"].items():
        i = znajdz(profile, {a: r for a, r in ents.items() if a not in used}, ws)
        if i:
            out[rola] = i
            used.add(i)
    return out


def ktora(d: dict, reg: dict, profiles: dict | None = None) -> tuple[str, dict] | None:
    """Z której integracji i z której pompy są odczyty tego urządzenia → (klucz profilu, encje tej pompy) albo None.
    Nazwa marki niczego nie rozstrzyga: liczy się to, skąd naprawdę są encje. Bez rejestru HA nie zgadujemy."""
    enc = [i for i in (d.get("encje") or {}).values() if i]
    for name, prof in (profiles or INTEGRACJE).items():
        found = pompy(prof, reg)
        if not found:
            continue
        mine = {k: es for k, es in found.items() if any(i in es for i in enc)}
        if not mine:                                         # odczyty z innej encji tego samego wpisu
            wpisy = {(reg.get(i) or {}).get("wpis") for i in enc if (reg.get(i) or {}).get("platforma") == prof["integracja"]}
            mine = {k: es for k, es in found.items() if k[0] in wpisy}
        if not mine and prof["marka"] == d.get("marka"):     # odczyty skądinąd (np. licznik prądu), ale taka pompa jest w domu tylko jedna
            mine = found
        if len(mine) == 1:
            return name, next(iter(mine.values()))
    return None


def _rej(entities: list[dict]) -> dict:
    return {x["id"]: x for x in entities if x.get("platforma") and x.get("uid")}


def wykryj(marka: str, entities: list[dict], taken=()) -> dict | None:
    """Odczyty pompy tej marki, gotowe do wstawienia: {rola: encja}. Najpełniejsza pompa, której jeszcze nie ma w eManagerze."""
    best = None
    for name in integracje(marka):
        prof = INTEGRACJE[name]
        for key, ents in sorted(pompy(prof, _rej(entities)).items()):
            r = odczyty(prof, ents)
            if r and not set(r.values()) & set(taken) and (best is None or len(r) > len(best[1])):
                best = (name, r)
    return best[1] if best else None


def na_pewno(marka: str, entities: list[dict]) -> bool:
    """Czy wolno SAMEMU zaproponować tę pompę. Integracje Vaillanta i Boscha obsługują też kotły gazowe – proponujemy tylko,
    gdy coś w ich encjach naprawdę mówi o pompie ciepła (model urządzenia, nazwa albo wartość)."""
    for name in integracje(marka):
        prof = INTEGRACJE[name]
        if not pompy(prof, _rej(entities)):
            continue
        rx = prof.get("pewna")
        if rx is None or any(re.search(rx, " ".join(str(i.get(k) or "") for k in ("nazwa", "uid", "model", "stan", "nazwa_urz")), re.I)
                             for i in entities if i.get("platforma") == prof["integracja"]):
            return True
    return False
