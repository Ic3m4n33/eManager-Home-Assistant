"""Sterowniki (profile) falownika: jak nazywają się encje w danej integracji i jak czytać ich znaki.

eManager rozmawia z falownikiem przez Home Assistant, więc „sterownik” to wiedza o integracji:
  • wzorce nazw encji dla każdego odczytu i ustawienia (wykrywanie bez zgadywania),
  • konwencja znaków (bateria / sieć) – eManager i tak sprawdza je bilansem energii,
  • (etap sterowania) które encje są do zapisu i w jakich jednostkach.

Obsługiwane połączenia z Solisem:
  • Solax Modbus (wills106) – RS485 → Ethernet (Modbus TCP), wtyczka Solis
  • Solis Modbus (Pho3niX90) – RS485 → Ethernet / USB
  • ESPHome – moduł RS485 na ESP32 (własna konfiguracja; wzorce obejmują typowe nazwy PL/EN)
  • SolisCloud – tylko przez internet: odczyty „Solis Inverter”, ustawienia „Solis Cloud Control”
oraz SolaX przez Solax Modbus, Deye / Sunsynk przez Solarman (davidrapan/ha-solarman)
i Huawei SUN2000 przez Huawei Solar (wlcrs/huawei_solar).

Wzorzec kończący się na „$” = nazwa encji musi się na nim KOŃCZYĆ (np. Solarman nazywa poziom baterii
po prostu „sensor.inverter_battery” – samo „battery” pasowałoby do wszystkiego).
Klucz „brak” = role, których ta integracja nie ma (nie zgadujemy ich po słowach – lepiej puste niż złe).
Klucz „zapis” = False → eManager tylko czyta i doradza. „sterownik” = givtcp / profil → własny sterownik (givtcp.py, sterowniki.py) zamiast okna i prądu Solisa.
"""
from __future__ import annotations

import re

# rola → fragmenty nazw encji (od najbardziej charakterystycznych). Dopasowanie = wysoki wynik w wykrywaniu.
_SOLAX_MODBUS = {
    "zegar": ["_rtc$"],
    "bateria_procent": ["battery_capacity", "battery_soc"],
    "moc_pv": ["pv_power_total", "pv_total_power", "total_pv_power"],
    "zuzycie_domu": ["house_load", "load_power"],
    "moc_baterii": ["battery_power_charge", "battery_power"],
    "moc_sieci_falownik": ["measured_power", "grid_power", "meter_active_power"],
    "prad_ladowania_tou": ["timed_charge_current", "charge_current_1", "battery_charge_max_current"],
    "prad_rozladowania_tou": ["timed_discharge_current", "discharge_current_1", "battery_discharge_max_current"],
    "ladowanie_start_godzina": ["timed_charge_start_hours", "charge_start_time_1", "charging_period_1_start"],
    "ladowanie_start_minuta": ["timed_charge_start_minutes"],
    "ladowanie_stop_godzina": ["timed_charge_end_hours", "charge_end_time_1", "charging_period_1_end"],
    "ladowanie_stop_minuta": ["timed_charge_end_minutes"],
    "tryby": ["energy_storage_control_switch", "storage_control", "charger_use_mode", "work_mode"],
    "status_falownika": ["run_mode", "inverter_status", "operating_status"],
    "energia_import_dzis": ["today_s_import_energy", "grid_import_today", "import_energy_today"],
    "energia_eksport_dzis": ["today_s_export_energy", "grid_export_today", "export_energy_today"],
    "prad_baterii": ["battery_current"],
    "zdrowie_baterii": ["battery_soh", "bms_battery_soh", "battery_state_of_health"],
    "temperatura_baterii": ["battery_temperature", "bms_battery_temperature"],
    "napiecie_baterii": ["battery_voltage"],
    "min_soc_falownika": ["battery_minimum_capacity", "overdischarge_soc", "battery_minimum_soc"],
    "wymuszenie_soc_falownika": ["force_charge_soc", "battery_force_charge_soc"],
    "temperatura_falownika": ["inverter_temperature"],
    "moc_ac_falownika": ["active_power"],
    "moc_backup": ["backup_load_power"],
    "max_prad_rozladowania": ["battery_discharge_current"],        # Solis 43118 (osobno od limitu BMS „…_current_limit”)
    "pv1_napiecie": ["pv_voltage_1", "pv1_voltage", "dc_voltage_1"],
    "pv1_prad": ["pv_current_1", "pv1_current", "dc_current_1"],
    "pv2_napiecie": ["pv_voltage_2", "pv2_voltage", "dc_voltage_2"],
    "pv2_prad": ["pv_current_2", "pv2_current", "dc_current_2"],
    "bms_limit_ladowania": ["bms_charge_current_limit", "battery_charge_current_limit", "bms_charge_limit"],
    "bms_limit_rozladowania": ["bms_discharge_current_limit", "battery_discharge_current_limit", "bms_discharge_limit"],
}
_SOLIS_MODBUS = {
    "zegar": ["_rtc$", "inverter_time"],
    "bateria_procent": ["battery_soc"],
    "moc_pv": ["total_dc_output", "pv_total", "total_pv_power"],
    "zuzycie_domu": ["house_load", "household_load", "load_power"],
    "moc_baterii": ["battery_power"],
    "moc_backup": ["backup_load_power"],
    "moc_sieci_falownik": ["ac_grid_port_power", "meter_total_active_power", "grid_power"],
    "prad_ladowania_tou": ["time_charging_charge_current", "timed_charge_current"],
    "prad_rozladowania_tou": ["time_charging_discharge_current", "timed_discharge_current"],
    "ladowanie_start_godzina": ["time_charging_charge_start_hour", "charge_start_hour"],
    "ladowanie_start_minuta": ["time_charging_charge_start_minute", "charge_start_minute"],
    "ladowanie_stop_godzina": ["time_charging_charge_end_hour", "charge_end_hour"],
    "ladowanie_stop_minuta": ["time_charging_charge_end_minute", "charge_end_minute"],
    "tryby": ["energy_storage_control", "storage_control_switch", "work_mode"],
    "status_falownika": ["inverter_status", "operating_status", "current_status"],
    "energia_import_dzis": ["daily_energy_imported", "grid_import_today", "today_imported"],
    "energia_eksport_dzis": ["daily_energy_exported", "grid_export_today", "today_exported"],
    "prad_baterii": ["battery_current"],
    "zdrowie_baterii": ["battery_soh", "bms_battery_soh", "battery_health"],
    "temperatura_baterii": ["battery_temperature", "bms_battery_temperature"],
    "napiecie_baterii": ["battery_voltage"],
    "min_soc_falownika": ["overdischarge_soc", "battery_overdischarge_soc", "minimum_soc"],
    "wymuszenie_soc_falownika": ["force_charge_soc", "battery_force_charge_soc"],
    "pv1_napiecie": ["pv_voltage_1", "pv1_voltage", "dc_voltage_1"],
    "pv1_prad": ["pv_current_1", "pv1_current", "dc_current_1"],
    "pv2_napiecie": ["pv_voltage_2", "pv2_voltage", "dc_voltage_2"],
    "pv2_prad": ["pv_current_2", "pv2_current", "dc_current_2"],
    "bms_limit_ladowania": ["bms_charge_current_limit", "battery_charge_current_limit", "bms_charge_limit"],
    "bms_limit_rozladowania": ["bms_discharge_current_limit", "battery_discharge_current_limit", "bms_discharge_limit"],
}
_ESPHOME = {   # typowe nazwy z konfiguracji ESPHome (polskie i angielskie)
    "zegar_godzina": ["zegar_godzina", "clock_hour", "rtc_hour"],
    "zegar_minuta": ["zegar_minuta", "clock_minute", "rtc_minute"],
    "zegar": ["inverter_clock", "inverter_time", "inverter_datetime"],
    "temperatura_falownika": ["temperatura_falownika", "inverter_temperature"],
    "moc_backup": ["moc_wyjscia_backup", "backup_power", "backup_load_power"],
    "moc_ac_falownika": ["moc_wyjscia_ac_falownika", "inverter_active_power", "active_power"],
    "bateria_procent": ["poziom_naladowania_baterii", "battery_soc", "battery_level", "bateria_soc"],
    "moc_pv": ["aktualna_moc_pv", "moc_pv", "pv_power", "solar_power"],
    "zuzycie_domu": ["aktualne_zuzycie_domu", "zuzycie_domu", "house_load", "load_power"],
    "moc_baterii": ["kierunek_baterii", "moc_baterii", "battery_power"],
    "moc_sieci_falownik": ["sygnowana_moc_licznika", "moc_licznika", "meter_power", "grid_power"],
    "prad_ladowania_tou": ["tou_prad_ladowania", "max_prad_ladowanie_tou", "prad_ladowania", "charge_current"],
    "prad_rozladowania_tou": ["tou_prad_rozladowania", "prad_rozladowania", "discharge_current"],
    "ladowanie_start_godzina": ["tou_start_ladowania_h", "ladowanie_start_godzina", "charge_start_hour"],
    "ladowanie_start_minuta": ["tou_start_ladowania_m", "ladowanie_start_minuta", "charge_start_minute"],
    "ladowanie_stop_godzina": ["tou_zakonczenia_ladowania_h", "tou_zakonczenia_ladownia_h", "ladowanie_stop_godzina", "charge_end_hour"],
    "ladowanie_stop_minuta": ["tou_zakonczenia_ladowania_m", "tou_zakonczenia_ladownia_m", "ladowanie_stop_minuta", "charge_end_minute"],
    "tryby": ["wszystkie_aktywne_tryby", "aktywne_tryby", "tryb_bitmaska", "storage_mode"],
    "status_falownika": ["status_pracy", "working_status", "inverter_status"],
    "energia_import_dzis": ["pobor_z_sieci_dzisiaj", "pobor_dzisiaj", "import_dzisiaj", "grid_import_today"],
    "energia_eksport_dzis": ["oddanie_do_sieci_dzisiaj", "oddanie_dzisiaj", "eksport_dzisiaj", "grid_export_today"],
    "prad_baterii": ["prad_baterii", "bateria_prad", "battery_current"],
    "zdrowie_baterii": ["zdrowie_baterii", "soh_baterii", "stan_zdrowia_baterii", "battery_soh", "battery_health", "bms_soh"],
    "temperatura_baterii": ["temperatura_baterii", "bateria_temperatura", "battery_temperature"],
    "napiecie_baterii": ["napiecie_baterii", "bateria_napiecie", "battery_voltage"],
    "min_soc_falownika": ["min_rozladowanie_baterii_soc", "min_rozladowanie", "overdischarge_soc", "min_soc"],
    "wymuszenie_soc_falownika": ["wymuszanie_ladowania_baterii_soc", "wymuszanie_ladowania", "force_charge_soc"],
    "pv1_napiecie": ["pv1_napiecie", "napiecie_pv1", "pv1_voltage"],
    "pv1_prad": ["pv1_prad", "prad_pv1", "pv1_current"],
    "pv2_napiecie": ["pv2_napiecie", "napiecie_pv2", "pv2_voltage"],
    "pv2_prad": ["pv2_prad", "prad_pv2", "pv2_current"],
    "bms_limit_ladowania": ["bms_limit_pradu_ladowania", "bms_limit_ladowania", "bms_charge_current_limit"],
    "bms_limit_rozladowania": ["bms_limit_pradu_rozladowania", "bms_limit_rozladowania", "bms_discharge_current_limit"],
}

# Deye / Sunsynk / Sol-Ark przez Solarman (Marketplace: davidrapan/ha-solarman), profil deye_p3 (3 fazy, np. SUN-8K-SG04LP3)
# albo deye_hybrid (1 faza). Domyślna nazwa urządzenia „Inverter” → sensor.inverter_battery, sensor.inverter_pv_power…
_DEYE_SOLARMAN = {
    "bateria_procent": ["inverter_battery$", "battery_soc", "_battery$"],
    "moc_pv": ["pv_power"],
    "zuzycie_domu": ["house_load_power", "load_power", "activepower_load_sys"],
    "moc_baterii": ["battery_power"],
    "moc_sieci_falownik": ["grid_power", "external_power", "meter_active_power_total", "meter_active_power", "activepower_pcc_total"],
    "prad_ladowania_tou": ["battery_grid_charging_current"],
    "prad_rozladowania_tou": ["battery_max_discharging_current"],
    "tryby": ["work_mode", "energy_pattern"],
    "status_falownika": ["device_state", "running_status", "inverter_status"],
    "energia_import_dzis": ["today_energy_import"],
    "energia_eksport_dzis": ["today_energy_export"],
    "prad_baterii": ["battery_current"],
    "zdrowie_baterii": ["battery_soh", "battery_bms_soh", "battery_state_of_health"],
    "temperatura_baterii": ["battery_temperature", "battery_bms_temperature"],
    "napiecie_baterii": ["battery_voltage"],
    "min_soc_falownika": ["battery_shutdown_soc"],
    "pv1_napiecie": ["pv1_voltage"],
    "pv1_prad": ["pv1_current"],
    "pv2_napiecie": ["pv2_voltage"],
    "pv2_prad": ["pv2_current"],
    "bms_limit_ladowania": ["battery_bms_charging_current_limit", "bms_charging_current_limit", "bms_charge_current_limit"],
    "bms_limit_rozladowania": ["battery_bms_discharging_current_limit", "bms_discharging_current_limit", "bms_discharge_current_limit"],
}
# Huawei SUN2000 (+ LUNA2000) przez Huawei Solar (Marketplace: wlcrs/huawei_solar). Urządzenia w HA: „Inverter”,
# „Batteries”, „Power meter” → sensor.inverter_input_power, sensor.batteries_state_of_capacity, sensor.power_meter_active_power…
# Huawei nie ma czujnika zużycia domu – trzeba pomocnika „Szablon” (opis w DOCS.md); wzorce łapią typowe nazwy.
_HUAWEI_SOLAR = {
    "bateria_procent": ["batteries_state_of_capacity", "battery_state_of_capacity", "battery_1_state_of_capacity",
                        "state_of_capacity"],  # stały fragment klucza – łapie też „storage_state_of_capacity”
    "moc_pv": ["inverter_input_power", "input_power", "pv_output_power"],
    "zuzycie_domu": ["house_consumption", "house_load", "home_consumption", "house_power", "load_power"],
    "moc_baterii": ["batteries_charge_discharge_power", "battery_charge_discharge_power", "battery_1_charge_discharge_power",
                    "charge_discharge_power"],  # j.w. – „storage_charge_discharge_power” itp.
    "moc_sieci_falownik": ["power_meter_active_power", "grid_active_power", "meter_active_power", "feed_in_power", "sdongle_grid_power"],
    "tryby": ["batteries_working_mode", "working_mode"],
    "status_falownika": ["inverter_device_status", "device_status"],
    "energia_import_dzis": ["grid_imported_daily", "grid_import_daily", "power_supply_from_grid_today"],
    "energia_eksport_dzis": ["grid_exported_daily", "grid_export_daily", "feed_in_to_grid_today"],
    "prad_baterii": ["batteries_bus_current", "battery_1_bus_current"],
    "zdrowie_baterii": ["batteries_state_of_health", "battery_1_state_of_health", "state_of_health"],
    "temperatura_baterii": ["battery_1_temperature", "batteries_temperature", "bms_temperature"],
    "napiecie_baterii": ["batteries_bus_voltage", "battery_1_bus_voltage"],
    "min_soc_falownika": ["batteries_end_of_discharge_soc", "end_of_discharge_soc"],
    "pv1_napiecie": ["pv_1_voltage", "pv1_voltage"],
    "pv1_prad": ["pv_1_current", "pv1_current"],
    "pv2_napiecie": ["pv_2_voltage", "pv2_voltage"],
    "pv2_prad": ["pv_2_current", "pv2_current"],
}
# Solis tylko przez chmurę SolisCloud: odczyty daje „Solis Inverter” (HACS: hultenvp/solis-sensor, domena „solis”),
# ustawienia zmienia osobna integracja „Solis Cloud Control” (HACS: mkuthan/solis-cloud-control) – patrz sterowniki.py.
# Stały klucz to „<numer seryjny><nazwa z podkreśleniami>”, np. „1031…Solis_Battery_Power”. Sumy mocy paneli ta integracja
# nie podaje (tylko każdy string osobno), więc moc paneli wskazuje użytkownik – pomocnik „suma”, opis w DOCS.md.
_SOLIS_CLOUD = {
    "bateria_procent": ["remaining_battery_capacity"],
    "zuzycie_domu": ["total_consumption_power"],
    "moc_baterii": ["battery_power"],
    "moc_sieci_falownik": ["power_grid_total_power"],
    "status_falownika": ["_status$"],
    "energia_import_dzis": ["daily_grid_energy_purchased"],
    "energia_eksport_dzis": ["daily_on-grid_energy", "daily_on_grid_energy"],
    "prad_baterii": ["battery_current"],
    "napiecie_baterii": ["battery_voltage"],
    "zdrowie_baterii": ["battery_state_of_health"],
    "moc_ac_falownika": ["ac_output_total_power"],
    "moc_backup": ["backup_load_power"],
    "pv1_napiecie": ["dc_voltage_pv1$"],
    "pv1_prad": ["dc_current_pv1$"],
    "pv2_napiecie": ["dc_voltage_pv2$"],
    "pv2_prad": ["dc_current_pv2$"],
}
_TOU_ROLES = ["ladowanie_start_godzina", "ladowanie_start_minuta", "ladowanie_stop_godzina", "ladowanie_stop_minuta"]

# --- Najpopularniejsze w Wielkiej Brytanii (tylko odczyt i rady) ---
# GivEnergy przez GivTCP (dodatek): sensor.givtcp_<numer seryjny>_soc, …_pv_power, …_load_power, …_grid_power
_GIVTCP = {
    "zegar": ["invertor_time", "inverter_time"],
    "bateria_procent": ["_soc$"],
    "moc_pv": ["_pv_power$"],
    "zuzycie_domu": ["_load_power$"],
    "moc_baterii": ["_battery_power$"],
    "moc_sieci_falownik": ["_grid_power$"],
    "status_falownika": ["invertor_status", "inverter_status"],
    "tryby": ["mode_select", "battery_power_mode"],
    "energia_import_dzis": ["import_energy_today_kwh"],
    "energia_eksport_dzis": ["export_energy_today_kwh"],
    "temperatura_baterii": ["battery_temperature"],
    "napiecie_baterii": ["battery_voltage"],
    "min_soc_falownika": ["battery_power_reserve"],
    "pv1_napiecie": ["pv_voltage_string_1"],
    "pv1_prad": ["pv_current_string_1"],
    "pv2_napiecie": ["pv_voltage_string_2"],
    "pv2_prad": ["pv_current_string_2"],
    # Sterowanie (GivTCP): okno ładowania to sloty time/select, docelowy SOC to number, włącznik ładowania z sieci
    "gt_ladowanie_start": ["_charge_start_time_slot_1$"],
    "gt_ladowanie_koniec": ["_charge_end_time_slot_1$"],
    "gt_docelowy_soc": ["_target_soc$", "_charge_target_soc$", "_charge_target_soc_1$"],
    "gt_wlacz_ladowanie": ["_enable_ac_charge$", "_ac_charge$", "_enable_charge_schedule$", "_enable_charge_target$"],
}
# Role sterujące GivEnergy (GivTCP) – inny model niż Solis (sloty + docelowy SOC zamiast godzin/minut + prądu)
_GIVTCP_CONTROL = ["gt_ladowanie_start", "gt_ladowanie_koniec", "gt_docelowy_soc", "gt_wlacz_ladowanie"]
# Fox ESS przez foxess_modbus (Marketplace: nathanmarlor/foxess_modbus), bez prefiksu: sensor.battery_soc, sensor.pv_power_now…
_FOXESS = {
    "bateria_procent": ["battery_soc"],
    "moc_pv": ["pv_power_now"],
    "zuzycie_domu": ["load_power"],
    "moc_baterii": ["invbatpower", "battery_power"],
    "moc_sieci_falownik": ["grid_ct"],
    "status_falownika": ["inverter_state"],
    "tryby": ["work_mode"],
    "energia_import_dzis": ["grid_consumption_energy_today"],
    "energia_eksport_dzis": ["feed_in_energy_today"],
    "temperatura_baterii": ["battery_temp", "bms_cell_temp_high"],
    "napiecie_baterii": ["invbatvolt", "battery_voltage"],
    "prad_baterii": ["invbatcurrent", "battery_current"],
    "min_soc_falownika": ["min_soc_on_grid", "min_soc"],
    "pv1_napiecie": ["pv1_voltage"],
    "pv1_prad": ["pv1_current"],
    "pv2_napiecie": ["pv2_voltage"],
    "pv2_prad": ["pv2_current"],
}
# Sunsynk (i Deye) przez dodatek kellerza/sunsynk (MQTT), zwykle z prefiksem „ss_”: sensor.ss_battery_soc…
_SUNSYNK = {
    "bateria_procent": ["battery_soc", "battery_1_bms_soc"],
    "moc_pv": ["pv_power"],
    "zuzycie_domu": ["load_power", "essential_power"],
    "moc_baterii": ["battery_power"],
    "moc_sieci_falownik": ["grid_ct_power", "grid_power"],
    "status_falownika": ["overall_state"],
    "energia_import_dzis": ["day_grid_import"],
    "energia_eksport_dzis": ["day_grid_export"],
    "prad_baterii": ["battery_current"],
    "zdrowie_baterii": ["battery_bms_soh"],
    "temperatura_baterii": ["battery_temperature"],
    "napiecie_baterii": ["battery_voltage"],
    "min_soc_falownika": ["battery_shutdown_capacity"],
    "pv1_napiecie": ["pv1_voltage"],
    "pv1_prad": ["pv1_current"],
    "pv2_napiecie": ["pv2_voltage"],
    "pv2_prad": ["pv2_current"],
}
# SolarEdge przez SolarEdge Modbus Multi (Marketplace: WillCodeForCats): sensor.solaredge_i1_…, …_b1_…, …_m1_…
# Słońce i zużycie domu najlepiej z pomocników „Szablon” (przepis w DOCS.md) – wzorce łapią ich typowe nazwy.
_SOLAREDGE = {
    "bateria_procent": ["b1_state_of_energy"],
    "moc_pv": ["power_solar_generation", "solar_panel_production", "i1_dc_power"],
    "zuzycie_domu": ["power_consumption", "house_consumption", "home_consumption", "load_power"],
    "moc_baterii": ["b1_dc_power"],
    "moc_sieci_falownik": ["m1_ac_power"],
    "status_falownika": ["i1_status"],
    "zdrowie_baterii": ["b1_state_of_health"],
    "temperatura_baterii": ["b1_temperature"],
}
# Tesla Powerwall (wbudowana integracja HA): sensor.powerwall_charge, …_solar_power, …_load_power (moce w kW)
_POWERWALL = {
    "bateria_procent": ["powerwall_charge", "_charge$"],
    "moc_pv": ["powerwall_solar_power", "powerwall_solar_now", "solar_instant_power"],
    "zuzycie_domu": ["powerwall_load_power", "powerwall_load_now", "load_instant_power"],
    "moc_baterii": ["powerwall_battery_power", "powerwall_battery_now", "battery_instant_power"],
    "moc_sieci_falownik": ["powerwall_site_power", "powerwall_site_now", "site_instant_power"],
    "min_soc_falownika": ["powerwall_backup_reserve"],
}
_NO_CONTROL = _TOU_ROLES + ["prad_ladowania_tou", "prad_rozladowania_tou", "max_prad_rozladowania", "wymuszenie_soc_falownika"]

# --- Kolejne marki (sterowanie w marki.py). Klucze z kodu integracji; „brak” = tego odczytu integracja nie ma. ---
_BEZ_SZCZEGOLOW = _NO_CONTROL + ["tryby", "bms_limit_ladowania", "bms_limit_rozladowania", "pv1_napiecie", "pv1_prad", "pv2_napiecie", "pv2_prad"]


def _bez(patterns: dict) -> list[str]:
    """Odczyty, których ta integracja nie podaje: nie zgadujemy ich po słowach i nie pokazujemy w formularzu."""
    dodatkowe = ["energia_import_dzis", "energia_eksport_dzis", "prad_baterii", "napiecie_baterii", "zdrowie_baterii", "temperatura_baterii",
                 "min_soc_falownika", "status_falownika", "temperatura_falownika", "moc_ac_falownika", "moc_backup"]
    return _BEZ_SZCZEGOLOW + [r for r in dodatkowe if r not in patterns]


# LuxPower: HACS „LuxPower Inverter (Modbus)” (ant0nkr, domena lxp_modbus; klucz to koniec unique_id) i „EG4 Web Monitor” (joyfulhouse)
_LUXPOWER = {
    "bateria_procent": ["battery_soc", "state_of_charge"],
    "moc_pv": ["pv_total_power", "pv_power"],
    "zuzycie_domu": ["consumption_power", "load_power"],
    "moc_baterii": ["battery_flow", "battery_power"],
    "moc_sieci_falownik": ["grid_flow", "grid_power"],
}
# Growatt lokalnie: HACS „Growatt Modbus” (0xAHA, domena growatt_modbus)
_GROWATT_MODBUS = {
    "bateria_procent": ["battery_soc"],
    "moc_pv": ["pv_total_power"],
    "zuzycie_domu": ["house_consumption"],
    "moc_baterii": ["battery_power"],
    "moc_sieci_falownik": ["grid_power"],
}
# Growatt przez chmurę (integracja wbudowana): MIN/TLX i MIX/SPH mają różne klucze. Pobór i oddawanie są osobno, bez jednej mocy ze znakiem.
_GROWATT_CLOUD = {
    "bateria_procent": ["tlx_statement_of_charge", "mix_statement_of_charge"],
    "moc_pv": ["tlx_internal_wattage", "mix_wattage_pv_all"],
    "zuzycie_domu": ["tlx_pac_to_local_load", "mix_load_consumption"],
    "energia_import_dzis": ["tlx_import_from_grid_today", "mix_import_from_grid_today"],
    "energia_eksport_dzis": ["tlx_export_to_grid_today", "mix_export_to_grid_today"],
    "napiecie_baterii": ["mix_battery_voltage"],
}
# Victron: wbudowana „Victron GX”, HACS „Victron MQTT” (te same klucze) i HACS „Victron” po Modbus (tylko odczyt).
# Moc sieci i zużycie są podane osobno dla faz; przy jednej fazie inverters.prepare nazywa je „…_total”.
_VICTRON = {
    "bateria_procent": ["system_dc_battery_soc", "system_battery_soc"],
    "moc_pv": ["system_dc_pv_power"],
    "zuzycie_domu": ["system_consumption_power_total", "system_ac_loads_total"],
    "moc_baterii": ["system_dc_battery_power", "system_battery_power"],
    "moc_sieci_falownik": ["system_grid_power_total"],
    "min_soc_falownika": ["system_ess_min_soc_limit"],
}
_FRONIUS = {
    "bateria_procent": ["state_of_charge"],
    "moc_pv": ["power_photovoltaics"],
    "zuzycie_domu": ["power_load_consumed", "power_load"],
    "moc_baterii": ["power_battery"],
    "moc_sieci_falownik": ["power_grid"],
    "min_soc_falownika": ["battery_minimum_reserve"],
}
_FRONIUS_MODBUS = {   # HACS: callifo / redpomodoro „Fronius Modbus”
    "bateria_procent": ["soc"],
    "moc_pv": ["pv_power"],
    "zuzycie_domu": ["load"],
    "moc_baterii": ["storage_power"],
    "moc_sieci_falownik": ["meter_power", "m1_power"],
    "min_soc_falownika": ["soc_minimum", "minimum_reserve"],
}
# Tesla przez internet: wbudowane „Tesla Fleet”, „Teslemetry” i „Tessie” mają te same klucze; auta są w tej samej integracji
_TESLA_CLOUD = {
    "bateria_procent": ["percentage_charged"],
    "moc_pv": ["solar_power"],
    "zuzycie_domu": ["load_power"],
    "moc_baterii": ["battery_power"],
    "moc_sieci_falownik": ["grid_power"],
    "min_soc_falownika": ["backup_reserve_percent"],
}
_ENPHASE = {
    "bateria_procent": ["aggregated_soc", "battery_level"],
    "moc_pv": ["current_power_production"],
    "zuzycie_domu": ["current_power_consumption"],
    "moc_baterii": ["battery_discharge"],
    "moc_sieci_falownik": ["balanced_net_consumption", "net_consumption"],
    "min_soc_falownika": ["reserve_soc"],
}
_ALPHAESS_MODBUS = {   # HACS: senalse „AlphaESS Modbus”
    "bateria_procent": ["soc_battery"],
    "moc_pv": ["current_pv_production"],
    "zuzycie_domu": ["current_house_load"],
    "moc_baterii": ["power_battery"],
    "moc_sieci_falownik": ["power_grid"],
    "zdrowie_baterii": ["soh_battery"],
}
_ALPHAESS_CLOUD = {   # HACS: CharlesGillanders „Alpha ESS” – klucze nadaje inverters.prepare z angielskiej nazwy w unique_id
    "bateria_procent": ["instantaneous_battery_soc"],
    "moc_pv": ["instantaneous_generation"],
    "zuzycie_domu": ["instantaneous_load"],
    "moc_baterii": ["instantaneous_battery_i/o"],
    "moc_sieci_falownik": ["instantaneous_grid_i/o_total"],
}
_ANKER_X1 = {
    "bateria_procent": ["soc"],
    "moc_pv": ["pv_power"],
    "zuzycie_domu": ["house_consumption", "home_consumption", "house_load"],      # integracja go nie podaje – pomocnik „Szablon”
    "moc_baterii": ["battery_power"],
    "moc_sieci_falownik": ["meter_total_power"],
    "zdrowie_baterii": ["soh"],
}
_EP_CUBE = {
    "bateria_procent": ["battery_soc"],
    "moc_pv": ["solar_power"],
    "zuzycie_domu": ["load_power"],
    "moc_baterii": ["battery_power"],
    "moc_sieci_falownik": ["grid_power"],
    "min_soc_falownika": ["self_consumption_reserve"],
}
_HANCHU = {
    "bateria_procent": ["battery_soc"],
    "moc_pv": ["pv_power"],
    "zuzycie_domu": ["load_power"],
    "moc_baterii": ["battery_power"],
    "moc_sieci_falownik": ["grid_power"],
    "status_falownika": ["inverter_status"],
}
_KOSTAL = {
    "bateria_procent": ["battery_soc"],
    "moc_pv": ["solar_power"],
    "zuzycie_domu": ["home_power"],
    "moc_baterii": ["battery_power"],
    "moc_sieci_falownik": ["grid_power"],
}
_FOXESS_CLOUD = {   # HACS: macxq „FoxESS Cloud” – unique_id to numer seryjny + klucz bez odstępu, porządkuje to inverters.prepare
    "bateria_procent": ["bat-soc"],
    "moc_pv": ["pv-power"],
    "zuzycie_domu": ["load-power"],
}

# Sigenergy (SigenStor, Sigen Hybrid, Sigen PV): integracja „Sigenergy ESS” (Marketplace: TypQxQ/Sigenergy-Local-Modbus,
# domena „sigen”, lokalnie po Modbus TCP) albo chmura (domena „sigenergy”). Odczyty całej instalacji („plant”):
# sensor.sigen_plant_battery_state_of_charge, …_plant_pv_power, …_plant_consumed_power, …_plant_battery_power,
# …_plant_grid_active_power. Wzorce sprawdzane też na stałych kluczach z rejestru – działa w każdym języku HA.
_SIGEN = {
    "bateria_procent": ["plant_battery_state_of_charge", "plant_battery_soc", "plant_ess_soc", "battery_state_of_charge",
                        "system_soc", "battery_soc"],
    "moc_pv": ["plant_pv_power", "plant_photovoltaic_power", "plant_total_pv_power", "pv_power"],
    "zuzycie_domu": ["plant_consumed_power", "consumed_power", "load_power"],
    "moc_baterii": ["plant_battery_power", "plant_ess_power", "ess_power", "battery_power"],
    "moc_sieci_falownik": ["plant_grid_active_power", "grid_sensor_active_power", "grid_active_power", "grid_power"],
    "energia_import_dzis": ["daily_grid_import_energy", "daily_imported_energy"],
    "energia_eksport_dzis": ["daily_grid_export_energy", "daily_exported_energy"],
    "zdrowie_baterii": ["battery_state_of_health", "battery_soh"],
    "status_falownika": ["plant_running_state", "running_state"],
}

# myenergi Eddi (Marketplace: CJNE/ha-myenergi): sensor.myenergi_eddi_<numer>_temp_tank_1, …_power_ct_internal_load,
# …_status, select.…_operating_mode. Zbiornik 1 to główny czujnik; zbiornik 2 bez sondy podaje 127 °C.
_EDDI = {
    "moc": ["power_ct_internal_load", "internal_load_ct1", "_power$"],
    "temperatura": ["temp_tank_1", "temp_tank_2"],
    "stan": ["_status$"],
    "tryb_pracy": ["operating_mode"],
}

# Panasonic Aquarea przez HeishaMon (HACS: kamaradclimber/heishamon-homeassistant, integracja „aquarea”).
# Stały klucz encji to „<wpis>-TOP6” (numer z listy HeishaMon) – taki sam po zmianie nazwy i w każdym języku; dalej domyślna nazwa.
# Moc to suma ogrzewania, wody i chłodzenia; „…_power_production” to oddawane CIEPŁO, nie prąd, więc jej tu nie ma.
_HP_HEISHAMON = {
    "moc": ["heishamon_w_consumption$"],
    "temperatura": ["-top10$", "_main_dhw_temp$"],
    "temp_zasilania": ["-top6$", "_main_main_outlet_temp$"],
    "tryb": ["-set9$", "_main_operating_mode_state$"],
    "co_grzeje": ["-top20$", "_main_threeway_valve_state$"],
    "moc_cieplna": ["heishamon_w_production$"],
    "odszranianie": ["-set12$", "_main_defrosting_state$"],
    "temp_zewn_pompy": ["-top14$", "_main_outside_temp$"],
    "temp_powrotu": ["-top5$", "_main_main_inlet_temp$"],
    "sprezarka": ["-top8$", "_main_compressor_freq$"],
    "temp_pokoju": ["-top33$", "_main_room_thermostat_temp$"],
}

# Ładowarka przez OCPP (integracja „OCPP” z Marketplace – serwer OCPP w Home Assistant, wszystko lokalnie).
# Nazwy encji = identyfikator ładowarki (domyślnie „charger”) + nazwa pomiaru, np. sensor.charger_power_active_import.
_OCPP = {
    "moc": ["power_active_import"],
    "stan": ["status_connector"],
    "energia_sesji": ["energy_session"],
    "limit_pradu": ["maximum_current"],
    "sterowanie": ["charge_control"],
    "bateria_auta": ["_soc"],
}

# --- Ładowarki samochodu popularne w UK ---
# Integracje chmurowe nie przyjmują limitu 0 A (Wallbox, Hypervolt) albo nie mają limitu w amperach
# (Zappi, Ohme, Pod Point – tryby / harmonogramy). Zappi, Ohme, Wallbox, Hypervolt i Zaptec steruje ladowarki.py, pozostałe tylko czytamy.
_EV_READONLY = ["limit_pradu", "sterowanie"]
# myenergi Zappi (Marketplace: CJNE/ha-myenergi): sensor.myenergi_zappi_<numer>_power_ct_internal_load, …_plug_status…
_EV_ZAPPI = {
    "moc": ["power_ct_internal_load", "power-ct_internal_load"],
    "podlaczony": ["plug_status"],
    "stan": ["overall_status", "_status$"],
    "tryb": ["charge_mode"],
    "energia_sesji": ["charge_added_session", "charge_added"],
}
# Ohme (wbudowana integracja HA): sensor.ohme_home_pro_power (kW), …_status, select …_charge_mode, …_vehicle_battery
_EV_OHME = {
    "moc": ["_power$"],
    "stan": ["_status$"],
    "tryb": ["charge_mode"],
    "bateria_auta": ["vehicle_battery", "_battery$"],
    "energia_sesji": ["session_energy", "_energy$"],
}
# Wallbox (wbudowana integracja HA): sensor.wallbox_<nazwa>_charging_power (kW), …_added_energy, …_status_description
_EV_WALLBOX = {
    "moc": ["charging_power"],
    "stan": ["status_description"],
    "energia_sesji": ["added_energy"],
    "bateria_auta": ["state_of_charge"],
    "limit_pradu": ["maximum_charging_current", "max_charging_current"],
    "sterowanie": ["pause_resume", "paused-"],                    # uid: „paused-<numer>”
}
# Easee (Marketplace: nordicopen/easee_hass): sensor.<ładowarka>_power, …_status, …_session_energy, switch …_is_enabled
_EV_EASEE = {
    "moc": ["_power$"],
    "stan": ["_status$"],
    "energia_sesji": ["session_energy"],
    "sterowanie": ["is_enabled"],
}
# Hypervolt (Marketplace: gndean/home-assistant-hypervolt-charger): sensor.hypervolt_ev_power, …_session_energy, select …_charge_mode
_EV_HYPERVOLT = {
    "moc": ["ev_power"],
    "podlaczony": ["car_plugged"],
    "stan": ["charging_readiness"],
    "tryb": ["charge_mode"],
    "energia_sesji": ["session_energy"],
    "limit_pradu": ["max_current"],
    "sterowanie": ["_charging$"],
}
# Pod Point (Marketplace: mattrayner/pod-point-home-assistant-component): sensor.psl_<numer>_status, binary_sensor …_cable_status,
# switch …_charging_allowed. Pod Point nie podaje mocy na żywo – moc z miernika na obwodzie (np. Emporia) wybierz ręcznie.
_EV_PODPOINT = {
    "stan": ["_status$"],
    "podlaczony": ["cable_status"],
    "tryb": ["charge_mode"],
    "energia_sesji": ["current_energy"],
    "sterowanie": ["charging_allowed"],
}
# Tesla Wall Connector (wbudowana integracja HA): sensor.tesla_wall_connector_power, …_session_energy, …_vehicle_connected
_EV_TESLA = {
    "moc": ["wall_connector_power", "_power$"],
    "podlaczony": ["vehicle_connected"],
    "stan": ["_status$", "_state$"],
    "energia_sesji": ["session_energy"],
}
# Zaptec przez chmurę (Marketplace: custom-components/zaptec): sensor.<nazwa>_charge_power, …_charger_mode, …_session_energy
# Nazwy encji zależą od języka HA: po polsku np. sensor.<nazwa>_moc_ladowania, …_tryb_ladowarki,
# …_laczna_moc_ladowania_sesji, number.<nazwa>_maksymalny_prad_ladowarki, switch.<nazwa>_ladowanie
_EV_ZAPTEC = {
    "moc": ["charge_power$", "moc_ladowania$"],
    "stan": ["charger_operation_mode", "charger_mode", "tryb_ladowarki"],
    "energia_sesji": ["total_charge_power_session", "session_total_charge", "laczna_moc_ladowania_sesji", "session_energy"],   # bieżąca sesja przed „zakończoną”
    "limit_pradu": ["charger_max_current", "maksymalny_prad_ladowarki"],      # „Available current” instalacji eManager znajduje sam (ladowarki.py)
    "sterowanie": ["charger_operation_mode", "_charging$", "_ladowanie$"],
}

DRIVERS = {
    "ocpp": {"kat": "ev", "label": {"pl": "OCPP – lokalnie (np. Zaptec Go 2)", "en": "OCPP – local (e.g. Zaptec Go 2)"},
             "words": [], "patterns": _OCPP,
             "znaki": {"pl": "Ładowarka łączy się z Home Assistant (integracja OCPP), bez chmury producenta.",
                       "en": "The charger talks to Home Assistant (OCPP integration), without the maker's cloud."}},
    "zappi": {"kat": "ev", "label": {"pl": "myenergi Zappi", "en": "myenergi Zappi"}, "words": ["zappi"], "patterns": _EV_ZAPPI, "zapis": True,
              "brak": _EV_READONLY + ["bateria_auta"],
              "znaki": {"pl": "Integracja myenergi (Marketplace). eManager przełącza tryby Fast, Eco+ i Stopped.",
                        "en": "myenergi integration (Marketplace). eManager switches between Fast, Eco+ and Stopped."}},
    "ohme": {"kat": "ev", "label": {"pl": "Ohme", "en": "Ohme"}, "words": ["ohme"], "patterns": _EV_OHME, "zapis": True,
              "brak": _EV_READONLY + ["podlaczony"],
              "znaki": {"pl": "Wbudowana integracja Ohme. eManager przełącza ładowanie i pauzę. Prądu w amperach Ohme nie pozwala ustawić.",
                        "en": "Built-in Ohme integration. eManager switches between charging and pause. Ohme doesn't allow setting the current in amps."}},
    "wallbox": {"kat": "ev", "label": {"pl": "Wallbox", "en": "Wallbox"}, "words": ["wallbox"], "patterns": _EV_WALLBOX, "zapis": True,
              "brak": ["podlaczony", "tryb"],
              "znaki": {"pl": "Wbudowana integracja Wallbox. eManager ustawia prąd ładowania i pauzę.",
                        "en": "Built-in Wallbox integration. eManager sets the charging current and pause."}},
    "easee": {"kat": "ev", "label": {"pl": "Easee", "en": "Easee"}, "words": [], "patterns": _EV_EASEE, "zapis": False,
              "brak": ["limit_pradu", "podlaczony", "tryb", "bateria_auta"],
              "znaki": {"pl": "Integracja Easee (Marketplace). eManager czyta ładowarkę i liczy ją w planie; sterować może przez OCPP.",
                        "en": "Easee integration (Marketplace). eManager reads the charger and counts it in the plan; it can control it over OCPP."}},
    "hypervolt": {"kat": "ev", "label": {"pl": "Hypervolt", "en": "Hypervolt"}, "words": ["hypervolt"], "patterns": _EV_HYPERVOLT, "zapis": True,
              "brak": ["bateria_auta"],
              "znaki": {"pl": "Integracja Hypervolt (Marketplace). eManager ustawia prąd ładowania i pauzę.",
                        "en": "Hypervolt integration (Marketplace). eManager sets the charging current and pause."}},
    "podpoint": {"kat": "ev", "label": {"pl": "Pod Point", "en": "Pod Point"}, "words": ["psl_", "pod_point", "podpoint"], "patterns": _EV_PODPOINT, "zapis": False,
              "brak": ["moc", "limit_pradu", "bateria_auta"],
              "znaki": {"pl": "Integracja Pod Point (Marketplace) – bez mocy na żywo. eManager czyta ładowarkę i liczy ją w planie; sterować może przez OCPP.",
                        "en": "Pod Point integration (Marketplace) – no live power. eManager reads the charger and counts it in the plan; it can control it over OCPP."}},
    "tesla": {"kat": "ev", "label": {"pl": "Tesla Wall Connector", "en": "Tesla Wall Connector"}, "words": ["wall_connector"], "patterns": _EV_TESLA, "zapis": False,
              "brak": _EV_READONLY + ["tryb", "bateria_auta"],
              "znaki": {"pl": "Wbudowana integracja Tesla Wall Connector. eManager czyta ładowarkę i liczy ją w planie; sterować może przez OCPP.",
                        "en": "Built-in Tesla Wall Connector integration. eManager reads the charger and counts it in the plan; it can control it over OCPP."}},
    "eddi": {"kat": "ciepla_woda", "label": {"pl": "myenergi Eddi", "en": "myenergi Eddi"}, "words": ["eddi"], "patterns": _EDDI, "zapis": True},
    "panasonic_heishamon": {"kat": "pompa_ciepla", "label": {"pl": "Panasonic Aquarea (HeishaMon)", "en": "Panasonic Aquarea (HeishaMon)"},
             "words": ["heishamon", "aquarea", "panasonic_heat_pump"], "patterns": _HP_HEISHAMON, "zapis": False,
             "znaki": {"pl": "Integracja HeishaMon (HACS). eManager czyta pompę i może nią sterować: tryb wybierasz po dotknięciu pompy na zakładce Teraz. Encje do sterowania znajduje sam.",
                       "en": "HeishaMon integration (HACS). eManager reads the pump and can control it: tap the pump on Now to choose the mode. It finds the control entities itself."}},
    "zaptec_go": {"kat": "ev", "label": {"pl": "Zaptec Go", "en": "Zaptec Go"}, "words": ["zaptec", "zap_"], "patterns": _EV_ZAPTEC, "zapis": True,
              "brak": ["podlaczony", "tryb", "bateria_auta"],
              "znaki": {"pl": "Integracja Zaptec (Marketplace, chmura). eManager wstrzymuje i wznawia ładowanie oraz ustawia prąd. Prąd podnosi najwyżej co 15 minut, tak jak zaleca Zaptec. Konto Zaptec musi mieć rolę Owner albo Service, a w Zaptec Portal trzeba wyłączyć tryb stand-alone i Zaptec Sense. Dokładniejsze sterowanie, także bez internetu, daje OCPP.",
                        "en": "Zaptec integration (Marketplace, cloud). eManager pauses and resumes charging and sets the current. It raises the current at most every 15 minutes, as Zaptec recommends. The Zaptec account needs the Owner or Service role, and stand-alone mode and Zaptec Sense must be off in the Zaptec Portal. OCPP gives finer control that also works without the internet."}},
    "zaptec_go2": {"kat": "ev", "label": {"pl": "Zaptec Go 2", "en": "Zaptec Go 2"}, "words": ["zaptec", "zap_"], "patterns": _EV_ZAPTEC, "zapis": True,
              "brak": ["podlaczony", "tryb", "bateria_auta"],
              "znaki": {"pl": "Integracja Zaptec (Marketplace, chmura). eManager wstrzymuje i wznawia ładowanie oraz ustawia prąd. Prąd podnosi najwyżej co 15 minut, tak jak zaleca Zaptec. Konto Zaptec musi mieć rolę Owner albo Service, a w Zaptec Portal trzeba wyłączyć tryb stand-alone i Zaptec Sense. Dokładniejsze sterowanie, także bez internetu, daje OCPP.",
                        "en": "Zaptec integration (Marketplace, cloud). eManager pauses and resumes charging and sets the current. It raises the current at most every 15 minutes, as Zaptec recommends. The Zaptec account needs the Owner or Service role, and stand-alone mode and Zaptec Sense must be off in the Zaptec Portal. OCPP gives finer control that also works without the internet."}},
    "solis_solax_modbus": {"integracja": ['solax_modbus'], "label": {"pl": "Solis – Solax Modbus (RS485 → Ethernet)", "en": "Solis – Solax Modbus (RS485 → Ethernet)"},
                           "words": ["solax", "solis"], "patterns": _SOLAX_MODBUS,
                           "znaki": {"pl": "Moc z licznika: plus = oddawanie, minus = pobór.", "en": "Meter power: plus = export, minus = import."}},
    "solis_modbus": {"integracja": ['solis_modbus'], "label": {"pl": "Solis – Solis Modbus (RS485 → Ethernet)", "en": "Solis – Solis Modbus (RS485 → Ethernet)"},
                     "words": ["solis"], "patterns": _SOLIS_MODBUS, "znaki": None},
    "solis_esphome": {"integracja": ['esphome'], "pewne": True, "label": {"pl": "Solis – ESPHome (RS485)", "en": "Solis – ESPHome (RS485)"},
                      "words": [], "patterns": _ESPHOME,
                      "znaki": {"pl": "Typowo: bateria minus = ładowanie, licznik minus = pobór.", "en": "Typically: battery minus = charging, meter minus = import."}},
    "solis_cloud": {"integracja": ['solis'], "zapis_przez": "solis_cloud_control", "chmura": True, "glowny": "moc_baterii",
                    "label": {"pl": "Solis – chmura SolisCloud", "en": "Solis – SolisCloud (cloud)"},
                    "words": [], "patterns": _SOLIS_CLOUD, "zapis": True, "sterownik": "profil",
                    "brak": _NO_CONTROL + ["tryby", "bms_limit_ladowania", "bms_limit_rozladowania", "temperatura_baterii", "min_soc_falownika"],
                    "znaki": {"pl": "Przez internet, bez kabla do falownika. Odczyty daje integracja „Solis Inverter” (HACS) i odświeża je co ok. 5 minut. "
                                    "Do Sterowania potrzebna jest druga integracja, „Solis Cloud Control” (HACS), dla tego samego falownika. "
                                    "Moc paneli: gdy masz dwa stringi, dodaj pomocnika, który je sumuje – opis jest w Dokumentacji.",
                              "en": "Over the internet, no cable to the inverter. Readings come from the “Solis Inverter” integration (HACS), refreshed about every 5 minutes. "
                                    "Control also needs a second integration, “Solis Cloud Control” (HACS), for the same inverter. "
                                    "Solar power: with two strings, add a helper that sums them – see the Documentation."}},
    "solax_modbus": {"integracja": ['solax_modbus'], "label": {"pl": "SolaX – Solax Modbus", "en": "SolaX – Solax Modbus"},
                     "words": ["solax"], "patterns": _SOLAX_MODBUS,
                     "znaki": {"pl": "Moc z licznika: plus = oddawanie, minus = pobór.", "en": "Meter power: plus = export, minus = import."}},
    "deye_solarman": {"integracja": ['solarman', 'deye_solarman', 'deye'], "label": {"pl": "Deye / Sunsynk – Solarman (np. SUN-8K-SG04LP3)", "en": "Deye / Sunsynk – Solarman (e.g. SUN-8K-SG04LP3)"},
                      "words": [], "patterns": _DEYE_SOLARMAN, "zapis": True, "sterownik": "profil",
                      "brak": _TOU_ROLES + ["max_prad_rozladowania", "wymuszenie_soc_falownika"],
                      "znaki": {"pl": "Integracja Solarman (Marketplace). W trybie Sterowanie eManager ustawia programy Time of Use "
                                      "(godzina, SOC, ładowanie z sieci). Znaki baterii i sieci eManager sprawdza sam.",
                                "en": "Solarman integration (Marketplace). In Control mode eManager sets the Time of Use programs "
                                      "(time, SOC, grid charging). eManager checks the battery and grid signs itself."}},
    "huawei_solar": {"integracja": ['huawei_solar'], "wspolne": ["sdongle_"], "label": {"pl": "Huawei SUN2000 – Huawei Solar (Modbus)", "en": "Huawei SUN2000 – Huawei Solar (Modbus)"},
                     "words": [], "patterns": _HUAWEI_SOLAR, "zapis": True, "sterownik": "profil",
                     "brak": _TOU_ROLES + ["prad_ladowania_tou", "prad_rozladowania_tou", "max_prad_rozladowania",
                                           "wymuszenie_soc_falownika", "bms_limit_ladowania", "bms_limit_rozladowania"],
                     "znaki": {"pl": "Integracja Huawei Solar (Marketplace). Bateria plus = ładowanie, licznik plus = oddawanie. "
                                     "Zużycie domu podaje tylko EMMA albo SDongle; bez nich dodaj pomocnika „Szablon” (Ustawienia → Urządzenia → Pomocnicy), "
                                     "przepis jest w Dokumentacji. W trybie Sterowanie eManager włącza wymuszone ładowanie baterii z sieci do wybranego %; integracja musi mieć włączoną zmianę ustawień.",
                               "en": "Huawei Solar integration (Marketplace). Battery plus = charging, meter plus = export. "
                                     "House load comes only from an EMMA or SDongle; without one, add a “Template” helper (Settings → Devices → Helpers); "
                                     "the recipe is in the Documentation. In Control mode eManager starts a forcible battery charge from the grid to the planned %; the integration needs settings changes enabled."}},
    "givenergy_givtcp": {"integracja": ['givtcp'], "label": {"pl": "GivEnergy – GivTCP", "en": "GivEnergy – GivTCP"},
              "words": ["givtcp"], "patterns": _GIVTCP, "zapis": True, "sterownik": "givtcp",
              "brak": _NO_CONTROL + ["bms_limit_ladowania", "bms_limit_rozladowania", "prad_baterii", "zdrowie_baterii"],
              "znaki": {"pl": "Dodatek GivTCP (lokalnie). W trybie Sterowanie eManager ustawia okno ładowania, docelowy SOC i ładowanie z sieci.", "en": "GivTCP add-on (local). In Control mode eManager sets the charge window, target SOC and grid charging."}},
    "foxess_modbus": {"integracja": ['foxess_modbus'], "label": {"pl": "Fox ESS – foxess_modbus", "en": "Fox ESS – foxess_modbus"},
              "words": [], "patterns": _FOXESS, "zapis": True, "sterownik": "profil", "brak": _NO_CONTROL + ["bms_limit_ladowania", "bms_limit_rozladowania", "zdrowie_baterii"],
              "znaki": {"pl": "Integracja foxess_modbus (Marketplace, lokalnie). W trybie Sterowanie eManager ustawia okresy ładowania z sieci (bateria ładuje się do „Max SoC”).", "en": "foxess_modbus integration (Marketplace, local). In Control mode eManager sets the grid charge periods (the battery charges to “Max SoC”)."}},
    "sunsynk_kellerza": {"integracja": ['sunsynk'], "label": {"pl": "Sunsynk / Deye – dodatek Sunsynk (kellerza)", "en": "Sunsynk / Deye – Sunsynk add-on (kellerza)"},
              "words": [], "patterns": _SUNSYNK, "zapis": True, "sterownik": "profil", "brak": _NO_CONTROL + ["tryby", "bms_limit_ladowania", "bms_limit_rozladowania"],
              "znaki": {"pl": "Dodatek Sunsynk (kellerza, MQTT). W trybie Sterowanie eManager ustawia programy (godzina, SOC, ładowanie z sieci).", "en": "Sunsynk add-on (kellerza, MQTT). In Control mode eManager sets the programs (time, SOC, grid charging)."}},
    "solaredge_modbus": {"integracja": ['solaredge_modbus_multi', 'solaredge_modbus'], "label": {"pl": "SolarEdge – SolarEdge Modbus Multi", "en": "SolarEdge – SolarEdge Modbus Multi"},
              "words": ["solaredge"], "patterns": _SOLAREDGE, "zapis": True, "sterownik": "profil", "brak": _NO_CONTROL + ["tryby", "energia_import_dzis", "energia_eksport_dzis", "prad_baterii", "napiecie_baterii", "min_soc_falownika", "bms_limit_ladowania", "bms_limit_rozladowania", "pv1_napiecie", "pv1_prad", "pv2_napiecie", "pv2_prad"],
              "znaki": {"pl": "SolarEdge Modbus Multi (Marketplace). Licznik plus = oddawanie. Słońce i zużycie domu – pomocniki „Szablon” z Dokumentacji. W trybie Sterowanie eManager ładuje baterię z sieci przez „Storage Control: Remote Control”.", "en": "SolarEdge Modbus Multi (Marketplace). Meter plus = export. Solar and house load – “Template” helpers from the Documentation. In Control mode eManager charges the battery from the grid via “Storage Control: Remote Control”."}},
    "sigenergy": {"integracja": ['sigen', 'sigenergy'], "label": {"pl": "Sigenergy – Sigenergy ESS (SigenStor, Hybrid)", "en": "Sigenergy – Sigenergy ESS (SigenStor, Hybrid)"},
              "words": ["sigen"], "patterns": _SIGEN, "zapis": True, "sterownik": "profil",
              "brak": _NO_CONTROL + ["tryby", "bms_limit_ladowania", "bms_limit_rozladowania", "prad_baterii", "napiecie_baterii",
                                     "temperatura_baterii", "min_soc_falownika", "pv1_napiecie", "pv1_prad", "pv2_napiecie", "pv2_prad"],
              "znaki": {"pl": "Integracja Sigenergy ESS (Marketplace, lokalnie po Modbus) albo chmura Sigenergy. Odczyty całej instalacji "
                              "(„plant”). Znak mocy baterii i sieci eManager rozpozna sam. W trybie Sterowanie eManager ładuje "
                              "baterię z sieci przez zdalny EMS (encje „Remote EMS” trzeba włączyć w HA).",
                        "en": "Sigenergy ESS integration (Marketplace, local Modbus) or the Sigenergy cloud. Whole-system (“plant”) readings. "
                              "eManager works out the sign of battery and grid power itself. In Control mode eManager charges "
                              "the battery from the grid via Remote EMS (enable the “Remote EMS” entities in HA)."}},
    "tesla_powerwall": {"integracja": ['powerwall'], "label": {"pl": "Tesla Powerwall", "en": "Tesla Powerwall"},
              "words": ["powerwall"], "patterns": _POWERWALL, "zapis": False, "brak": _NO_CONTROL + ["tryby", "status_falownika", "energia_import_dzis", "energia_eksport_dzis", "prad_baterii", "zdrowie_baterii", "temperatura_baterii", "napiecie_baterii", "bms_limit_ladowania", "bms_limit_rozladowania", "pv1_napiecie", "pv1_prad", "pv2_napiecie", "pv2_prad"],
              "znaki": {"pl": "Wbudowana integracja Powerwall. Bateria plus = rozładowanie, „site” plus = pobór z sieci. Lokalna integracja nie pozwala ustawiać ładowania – eManager czyta i doradza.", "en": "Built-in Powerwall integration. Battery plus = discharging, “site” plus = grid import. The local integration can't change charging – eManager reads and advises."}},
    "luxpower": {"integracja": ["lxp_modbus", "eg4_web_monitor"], "label": {"pl": "LuxPower / EG4", "en": "LuxPower / EG4"},
              "words": [], "patterns": _LUXPOWER, "zapis": True, "sterownik": "profil", "brak": _bez(_LUXPOWER),
              "znaki": {"pl": "Integracja LuxPower (lxp_modbus) albo EG4 Web Monitor z HACS. W trybie Sterowanie eManager ustawia okna ładowania z sieci 1 i 2, cel i włącznik „AC Charge”, a przy sprzedaży okno „Forced discharge”. "
                              "W integracji LuxPower wyłącz „tylko odczyt”; w EG4 włącz w Home Assistant encje z godzinami.",
                        "en": "LuxPower (lxp_modbus) or EG4 Web Monitor integration from HACS. In Control mode eManager sets grid charge windows 1 and 2, the target and the “AC Charge” switch; when selling, the “Forced discharge” window. "
                              "In the LuxPower integration switch “read only” off; for EG4 enable the time entities in Home Assistant."}},
    "growatt_modbus": {"integracja": ["growatt_modbus"], "label": {"pl": "Growatt – Growatt Modbus (lokalnie)", "en": "Growatt – Growatt Modbus (local)"},
              "words": [], "patterns": _GROWATT_MODBUS, "zapis": True, "sterownik": "profil", "brak": _bez(_GROWATT_MODBUS),
              "znaki": {"pl": "Integracja Growatt Modbus (HACS). W trybie Sterowanie eManager ustawia okresy 1 i 2 na „Battery First” z ładowaniem z sieci, a przy sprzedaży okres „Grid First”. "
                              "W modelach SPH bateria ładuje się do celu z planu; w MIN, MOD i MID do poziomu ustawionego w falowniku, bo ta sama granica zatrzymywałaby też ładowanie ze słońca.",
                        "en": "Growatt Modbus integration (HACS). In Control mode eManager sets periods 1 and 2 to “Battery First” with grid charging; when selling, a “Grid First” period. "
                              "On SPH models the battery charges to the planned target; on MIN, MOD and MID to the level set on the inverter, because the same limit would also stop solar charging."}},
    "growatt_cloud": {"integracja": ["growatt_server"], "chmura": True, "glowny": "bateria_procent", "label": {"pl": "Growatt – chmura (tylko odczyt)", "en": "Growatt – cloud (read only)"},
              "words": [], "patterns": _GROWATT_CLOUD, "zapis": False, "brak": _bez(_GROWATT_CLOUD),
              "znaki": {"pl": "Wbudowana integracja Growatt Server. eManager czyta i doradza, ale nie steruje: Home Assistant nie pokazuje godzin zapisanych w chmurze, więc nie dałoby się sprawdzić, czy falownik je przyjął. Do sterowania użyj Growatt Modbus (lokalnie). "
                              "Moc baterii i sieci są tu rozbite na dwa czujniki; pomocnik „Szablon” z jedną mocą ze znakiem opisuje Dokumentacja.",
                        "en": "Built-in Growatt Server integration. eManager reads and advises but doesn't control: Home Assistant doesn't show the times stored in the cloud, so there would be no way to check that the inverter took them. For control use Growatt Modbus (local). "
                              "Battery and grid power come as two sensors each; the Documentation has a “Template” helper that joins them into one signed value."}},
    "victron_gx": {"integracja": ["victron_gx", "victron_mqtt", "victron"], "label": {"pl": "Victron – Venus GX (ESS)", "en": "Victron – Venus GX (ESS)"},
              "words": [], "patterns": _VICTRON, "zapis": True, "sterownik": "profil", "brak": _bez(_VICTRON),
              "znaki": {"pl": "Wbudowana integracja Victron GX albo Victron MQTT z HACS. W trybie Sterowanie eManager ustawia pierwsze „Scheduled charging” w ESS (start, czas, cel), a przy sprzedaży „Grid setpoint” i „Minimum SOC”. Integracja „Victron” po Modbus z HACS daje tylko odczyty. "
                              "Przy trzech fazach dodaj pomocnika, który sumuje moc sieci i zużycie (opis w Dokumentacji).",
                        "en": "Built-in Victron GX integration or Victron MQTT from HACS. In Control mode eManager sets the first ESS “Scheduled charging” slot (start, duration, target); when selling, the “Grid setpoint” and “Minimum SOC”. The HACS “Victron” Modbus integration gives readings only. "
                              "With three phases add a helper that sums grid power and consumption (see the Documentation)."}},
    "fronius": {"integracja": ["fronius"], "label": {"pl": "Fronius GEN24 – integracja wbudowana", "en": "Fronius GEN24 – built-in integration"},
              "words": [], "patterns": _FRONIUS, "zapis": True, "sterownik": "profil", "brak": _bez(_FRONIUS),
              "znaki": {"pl": "Wbudowana integracja Fronius. Do Sterowania włącz w falowniku „Inverter control via Modbus”. eManager ładuje i sprzedaje przez limity mocy baterii, a potem przywraca poprzednie. "
                              "Ustaw w opcjach integracji czas powrotu: gdy Home Assistant przestanie działać, falownik sam wróci do zwykłej pracy.",
                        "en": "Built-in Fronius integration. For Control enable “Inverter control via Modbus” on the inverter. eManager charges and sells through the battery power limits, then restores the previous ones. "
                              "Set the fallback time in the integration's options: if Home Assistant stops, the inverter returns to normal by itself."}},
    "fronius_modbus": {"integracja": ["fronius_modbus"], "label": {"pl": "Fronius GEN24 – Fronius Modbus (HACS)", "en": "Fronius GEN24 – Fronius Modbus (HACS)"},
              "words": [], "patterns": _FRONIUS_MODBUS, "zapis": True, "sterownik": "profil", "brak": _bez(_FRONIUS_MODBUS),
              "znaki": {"pl": "Integracja Fronius Modbus (HACS). eManager włącza tryb baterii „Charge from grid” (przy sprzedaży „Discharge to grid”), a potem wraca do „Auto”. "
                              "Gdy Home Assistant przestanie działać w trakcie, falownik zostaje w tym trybie; bezpieczniejsza jest integracja wbudowana, która ma czas powrotu.",
                        "en": "Fronius Modbus integration (HACS). eManager switches the battery to “Charge from grid” (when selling, “Discharge to grid”), then back to “Auto”. "
                              "If Home Assistant stops meanwhile, the inverter stays in that mode; the built-in integration is safer because it has a fallback time."}},
    "tesla_cloud": {"integracja": ["tesla_fleet", "teslemetry", "tessie"], "mieszana": True, "glowny": "bateria_procent", "label": {"pl": "Tesla Powerwall – Tesla Fleet, Teslemetry, Tessie", "en": "Tesla Powerwall – Tesla Fleet, Teslemetry, Tessie"},
              "words": [], "patterns": _TESLA_CLOUD, "zapis": True, "sterownik": "profil", "brak": _bez(_TESLA_CLOUD),
              "znaki": {"pl": "Przez internet. W trybie Sterowanie eManager na czas tanich godzin podnosi rezerwę Powerwalla (wtedy dobiera on prąd z sieci), a potem przywraca Twoją. Do końca tanich godzin bateria nie zasila domu. Sprzedaży z baterii tą drogą nie ma.",
                        "en": "Over the internet. In Control mode eManager raises the Powerwall's reserve during the cheap hours (it then charges from the grid) and restores yours afterwards. Until the cheap hours end the battery doesn't power the house. Selling from the battery isn't available this way."}},
    "enphase": {"integracja": ["enphase_envoy"], "label": {"pl": "Enphase – IQ Battery (Envoy)", "en": "Enphase – IQ Battery (Envoy)"},
              "words": [], "patterns": _ENPHASE, "zapis": True, "sterownik": "profil", "brak": _bez(_ENPHASE),
              "znaki": {"pl": "Wbudowana integracja Enphase Envoy. W trybie Sterowanie eManager na czas ładowania włącza „Charge from grid” i tryb „Backup”, a potem przywraca poprzedni. Moc sieci („Balanced net power consumption”) jest w Home Assistant domyślnie wyłączona – włącz ją. Sprzedaży z baterii Enphase nie udostępnia.",
                        "en": "Built-in Enphase Envoy integration. In Control mode eManager turns on “Charge from grid” and “Backup” mode while charging, then restores the previous mode. Grid power (“Balanced net power consumption”) is off by default in Home Assistant – enable it. Enphase doesn't offer selling from the battery."}},
    "alphaess_modbus": {"integracja": ["alphaess_modbus"], "label": {"pl": "AlphaESS – AlphaESS Modbus (lokalnie)", "en": "AlphaESS – AlphaESS Modbus (local)"},
              "words": [], "patterns": _ALPHAESS_MODBUS, "zapis": True, "sterownik": "profil", "brak": _bez(_ALPHAESS_MODBUS),
              "znaki": {"pl": "Integracja AlphaESS Modbus (HACS). eManager używa „Force Charging” i „Force Discharging” z mocą, poziomem i czasem; po tym czasie falownik sam wraca do zwykłej pracy.",
                        "en": "AlphaESS Modbus integration (HACS). eManager uses “Force Charging” and “Force Discharging” with a power, level and time; after that time the inverter returns to normal by itself."}},
    "alphaess_cloud": {"integracja": ["alphaess"], "chmura": True, "glowny": "bateria_procent", "label": {"pl": "AlphaESS – chmura (tylko odczyt)", "en": "AlphaESS – cloud (read only)"},
              "words": [], "patterns": _ALPHAESS_CLOUD, "zapis": False, "brak": _bez(_ALPHAESS_CLOUD),
              "znaki": {"pl": "Integracja Alpha ESS (HACS, przez internet). eManager czyta i doradza, ale nie steruje: chmura przyjmuje tylko cały harmonogram ładowania i rozładowania naraz, więc zmiana jednej godziny mogłaby nadpisać Twoje ustawienia. Do sterowania użyj AlphaESS Modbus (lokalnie).",
                        "en": "Alpha ESS integration (HACS, over the internet). eManager reads and advises but doesn't control: the cloud only takes the whole charge and discharge schedule at once, so changing one time could overwrite your settings. For control use AlphaESS Modbus (local)."}},
    "anker_x1": {"integracja": ["anker_x1"], "label": {"pl": "Anker SOLIX X1", "en": "Anker SOLIX X1"},
              "words": [], "patterns": _ANKER_X1, "zapis": True, "sterownik": "profil", "brak": _bez(_ANKER_X1),
              "znaki": {"pl": "Integracja Anker X1 (HACS, lokalnie). Do Sterowania włącz w Home Assistant encje „Modbus Control” i „Battery Setpoint”. Gdy Home Assistant przestanie działać, falownik sam wraca do zwykłej pracy. Zużycie domu dodaj pomocnikiem „Szablon” (opis w Dokumentacji).",
                        "en": "Anker X1 integration (HACS, local). For Control enable the “Modbus Control” and “Battery Setpoint” entities in Home Assistant. If Home Assistant stops, the inverter returns to normal by itself. Add house load with a “Template” helper (see the Documentation)."}},
    "ep_cube": {"integracja": ["ep_cube"], "label": {"pl": "Canadian Solar EP Cube", "en": "Canadian Solar EP Cube"},
              "words": [], "patterns": _EP_CUBE, "zapis": True, "sterownik": "profil", "brak": _bez(_EP_CUBE),
              "znaki": {"pl": "Integracja EP Cube (HACS, przez internet). eManager używa jej „Force charge” i „Force export”, które same kończą się po czasie. Sprzedaż wymaga taryfy „Dynamic” ustawionej wcześniej w aplikacji EP Cube.",
                        "en": "EP Cube integration (HACS, over the internet). eManager uses its “Force charge” and “Force export”, which end by themselves after the set time. Selling needs the “Dynamic” tariff already set up in the EP Cube app."}},
    "hanchu": {"integracja": ["hanchuess"], "label": {"pl": "Hanchu ESS", "en": "Hanchu ESS"},
              "words": [], "patterns": _HANCHU, "zapis": True, "sterownik": "profil", "brak": _bez(_HANCHU),
              "znaki": {"pl": "Integracja Hanchuess (HACS, przez internet). eManager używa „Fast Charge” i „Fast Discharge” z czasem trwania; po nim falownik sam wraca do zwykłej pracy. Modele bez „Fast Charge” (np. 12K-S) eManager tylko czyta.",
                        "en": "Hanchuess integration (HACS, over the internet). eManager uses “Fast Charge” and “Fast Discharge” with a duration; after it the inverter returns to normal by itself. Models without “Fast Charge” (e.g. 12K-S) are only read."}},
    "kostal": {"integracja": ["kostal_plenticore"], "label": {"pl": "Kostal Plenticore (tylko odczyt)", "en": "Kostal Plenticore (read only)"},
              "words": [], "patterns": _KOSTAL, "zapis": False, "brak": _bez(_KOSTAL),
              "znaki": {"pl": "Wbudowana integracja Kostal Plenticore. eManager czyta i doradza, ale nie steruje: integracja nie ma ładowania baterii z sieci.",
                        "en": "Built-in Kostal Plenticore integration. eManager reads and advises but doesn't control: the integration has no grid charging of the battery."}},
    "foxess_cloud": {"integracja": ["foxess"], "chmura": True, "glowny": "bateria_procent", "label": {"pl": "Fox ESS – chmura (tylko odczyt)", "en": "Fox ESS – cloud (read only)"},
              "words": [], "patterns": _FOXESS_CLOUD, "zapis": False, "brak": _bez(_FOXESS_CLOUD),
              "znaki": {"pl": "Integracja FoxESS Cloud (HACS, przez internet). eManager czyta i doradza, ale nie steruje: integracja nie pokazuje godzin zapisanych w falowniku, więc nie dałoby się sprawdzić, czy je przyjął. Do sterowania użyj foxess_modbus (lokalnie). Moc baterii i sieci dodaj pomocnikiem „Szablon”.",
                        "en": "FoxESS Cloud integration (HACS, over the internet). eManager reads and advises but doesn't control: the integration doesn't show the times stored on the inverter, so there would be no way to check that it took them. For control use foxess_modbus (local). Add battery and grid power with a “Template” helper."}},
}


def _hit(p: str, obj: str) -> bool:
    """Wzorzec pasuje do nazwy encji: „…$” = nazwa się nim kończy, inaczej = zawiera."""
    return obj.endswith(p[:-1]) if p.endswith("$") else p in obj


# Rejestr encji z Home Assistant (encja → integracja, stały klucz, urządzenie). Stały klucz (translation_key
# albo unique_id) NIE zależy od języka HA ani od nazwy nadanej przez użytkownika – np. „charge_power” zamiast
# „sensor.garaz_ladowarka_moc_ladowania”. Wzorce sterowników sprawdzamy na obu: nazwie encji i stałym kluczu.
REG: dict[str, dict] = {}


ENERGY: dict[str, list[str]] = {}          # rola → encje wskazane w panelu Energia HA


def set_energy(roles: dict[str, list[str]]) -> None:
    global ENERGY
    ENERGY = dict(roles or {})


def set_registry(reg: dict[str, dict]) -> None:
    global REG
    REG = dict(reg or {})


def _names(entity_id: str) -> list[str]:
    """Nazwy, po których rozpoznajemy encję: obiekt z entity_id + stały klucz z rejestru (jeśli jest)."""
    eid = entity_id.lower()
    out = [eid.split(".", 1)[-1]]
    r = REG.get(eid) or REG.get(entity_id) or {}
    for k in ("klucz", "uid"):
        if r.get(k):
            out.append(str(r[k]).lower())
    return out


def _origin(entity_id: str) -> str:
    """Integracja i urządzenie (producent, model) encji – do rozpoznania marki niezależnie od nazwy."""
    r = REG.get(entity_id.lower()) or REG.get(entity_id) or {}
    return " ".join(str(r.get(k) or "") for k in ("platforma", "producent", "model")).lower()


def can_write(brand: str | None) -> bool:
    """Czy przy tym falowniku można włączyć „Zastosuj” i Sterowanie. O trybie decyduje użytkownik – także przy integracji,
    której nie znamy: zapis idzie tylko do pól (okno ładowania, prądy), które sam wskazał. False mają sterowniki,
    dla których eManager nie ma jeszcze zapisu (np. Deye, Huawei: ich ustawienia wyglądają inaczej)."""
    return (DRIVERS.get(brand) or {}).get("zapis", True)



def cloud(brand: str | None) -> bool:
    """Falownik ustawiany przez chmurę producenta: zapis trwa dłużej, a odczyt po zapisie dociera z opóźnieniem."""
    return bool((DRIVERS.get(brand) or {}).get("chmura"))


def controller(brand: str | None) -> str | None:
    """Którym sterownikiem pisać do falownika: None = model Solis (okno TOU + prądy), „givtcp” = GivEnergy (sloty + SOC)."""
    return (DRIVERS.get(brand) or {}).get("sterownik")


def missing(brand: str, role: str) -> bool:
    """Tej roli w tej integracji nie ma – nie zgadujemy jej po słowach."""
    # Role sterujące GivTCP istnieją tylko dla GivEnergy (inaczej zaśmiecałyby listę ról Solisa i reszty)
    if role in _GIVTCP_CONTROL and controller(brand) != "givtcp":
        return True
    role = "temperatura_baterii" if role == "temperatura_baterii_2" else role
    return role in ((DRIVERS.get(brand) or {}).get("brak") or [])


def pattern_bonus(brand: str, role: str, entity_id: str, platform: str = "") -> float:
    """Dodatkowe punkty w wykrywaniu: nazwa LUB stały klucz encji pasuje do wzorca sterownika
    (pierwszy wzorzec = najwięcej)."""
    drv = DRIVERS.get(brand) or {}
    pats = drv.get("patterns", {}).get(role) or []
    names = _names(entity_id)
    # ładowarka z charakterystycznym słowem marki (np. „zappi”): wzorzec liczy się tylko dla jej encji –
    # inaczej „…_status” Eddi z tej samej integracji myenergi wyglądałby jak stan Zappi.
    # Encja z integracji / urządzenia tej marki (np. „zaptec”) liczy się zawsze, w każdym języku.
    if drv.get("kat") == "ev" and drv.get("words"):
        where = " ".join(names) + " " + platform + " " + _origin(entity_id)
        if not any(w in where for w in drv["words"]):
            return 0.0
    for i, p in enumerate(pats):
        if any(_hit(p, n) for n in names):
            return 30.0 - 5 * i                # wyraźnie ponad zwykłe dopasowanie słów; kolejność wzorców decyduje
    return 0.0


_PHASE = re.compile(r"(^|_)(l[123]|[rst]_phase|phase_[abcrst123])(_|$)")


def exact(brand: str, role: str, keys: list[str]) -> int:
    """Czy klucz to DOKŁADNIE ten odczyt: 2 = stały klucz integracji, 1 = kończy się nim (np. „SN_input_power”),
    0 = tylko go zawiera (np. „…_power_l1” – jedna faza, nie całość)."""
    drv = DRIVERS.get(brand) or {}
    pats = [p.strip("_$-") for p in drv.get("patterns", {}).get(role) or []]
    if drv.get("kat") == "ev":                                            # np. myenergi: „…-SN-charge_mode”, „power-ct_internal_load”
        pats, keys = [p.replace("-", "_") for p in pats], [k.replace("-", "_") for k in keys]
    keys = [k for k in keys if k in pats or not _PHASE.search(k)]         # jedna faza to nie cały odczyt
    if any(k == p for p in pats for k in keys):
        return 2
    return int(any(k.endswith("_" + p) for p in pats for k in keys))


def owned_by_other(brand: str, role: str, entity_id: str) -> bool:
    """Encja pasuje do wzorca INNEJ roli (a nie tej) – np. „run_mode” to status, nie „tryby”."""
    pats = (DRIVERS.get(brand) or {}).get("patterns", {})
    names = _names(entity_id)
    if any(_hit(p, n) for p in pats.get(role, []) for n in names):
        return False
    return any(_hit(p, n) for r, ps in pats.items() if r != role for p in ps for n in names)


def _platform(entity_id: str) -> str:
    r = REG.get(entity_id.lower()) or REG.get(entity_id) or {}
    return str(r.get("platforma") or "").lower()


def guess(entity_ids: list[str]) -> str | None:
    """Który sterownik pasuje do encji w HA. Najpewniej: po INTEGRACJI z rejestru (np. „huawei_solar”) –
    nie zależy od języka ani nazw. Dopiero gdy integracja niczego nie wskaże, po wzorcach nazw/kluczy ról rdzenia
    (min. 3 z 5), a przy remisie – najwięcej rozpoznanych ról (Deye i ESPHome mają podobne nazwy mocy, ale tylko
    Deye zna „battery_shutdown_soc”, „today_energy_import”…)."""
    # 1) Po integracji z rejestru; wspólną integrację kilku marek (solax_modbus) rozstrzyga producent urządzenia.
    from .inverters import brand_from, by_platform
    plats, present = by_platform(), {}
    for e in entity_ids:
        if (p := _platform(e)) in plats and not DRIVERS[plats[p][0]].get("pewne"):
            present.setdefault(p, []).append(e)
    for p in [p for p in present if DRIVERS[plats[p][0]].get("mieszana")]:      # np. Tesla: w tej samej integracji są auta
        ks = [_names(e) for e in present[p]]
        if not all(any(exact(plats[p][0], r, k) for k in ks) for r in ("bateria_procent", "moc_baterii")):
            del present[p]
    if present:
        p = max(present, key=lambda x: (not cloud(plats[x][0]), len(present[x])))     # lokalne połączenie przed chmurą
        b = brand_from(plats[p], " ".join(_origin(e) + " " + e for e in present[p]),
                       next((str(r.get("producent") or "") for e in present[p] if (r := REG.get(e))), ""))
        return None if b == "obcy" else b

    # 2) Fallback: po wzorcach nazw/kluczy (gdy integracja falownika nie jest w rejestrze, np. Solis przez ESPHome).
    best, score = None, (0, 0, 0)
    sens = [n for e in entity_ids if e.startswith("sensor.") for n in _names(e)]
    alls = [n for e in entity_ids for n in _names(e)]
    for key, drv in DRIVERS.items():
        if drv.get("kat", "falownik") != "falownik":
            continue
        pats = drv["patterns"]
        core = sum(1 for role in ("bateria_procent", "moc_pv", "zuzycie_domu", "moc_baterii", "moc_sieci_falownik")
                   if any(_hit(p, o) for p in pats.get(role, []) for o in sens))
        extra = sum(1 for ps in pats.values() if any(_hit(p, o) for p in ps for o in alls))
        if drv["words"] and not any(w in e.lower() + " " + _origin(e) for w in drv["words"] for e in entity_ids):
            core = extra = 0
        safe = 0 if drv.get("zapis", True) and drv.get("sterownik") != "profil" else 1   # remis → jak dotąd (te marki długo były tylko do odczytu)
        if (core, extra, safe) > score:
            best, score = key, (core, extra, safe)
    return best if score[0] >= 3 else None


def guess_ev(entity_ids: list[str]) -> str | None:
    """Ładowarka: OCPP (moc „power_active_import” i stan „status_connector”), a jeśli nie – szablon ładowarki
    z najwięcej trafieniami wzorców (min. 2 role i słowo marki w nazwach, gdy marka je ma)."""
    ids = [e.lower() for e in entity_ids]
    if any("power_active_import" in " ".join(_names(e)) for e in ids) and any("status_connector" in " ".join(_names(e)) for e in ids):
        return "ocpp"
    objs = [n for e in ids for n in _names(e)]
    best, score = None, 0
    for key, drv in DRIVERS.items():
        if drv.get("kat") != "ev" or key == "ocpp":
            continue
        if drv["words"] and not any(w in e + " " + _origin(e) for w in drv["words"] for e in ids):
            continue
        hits = sum(1 for ps in drv["patterns"].values() if any(_hit(p, o) for p in ps for o in objs))
        if hits > score:
            best, score = key, hits
    return best if score >= 2 else None