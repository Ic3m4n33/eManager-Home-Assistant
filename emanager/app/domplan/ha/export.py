"""Eksport danych eManagera – do porównania z innymi narzędziami i do kopii zapasowej.

  • bundle()     – wszystko w jednym pliku JSON: konfiguracja (BEZ tokenu Home Assistant), urządzenia,
                   powiadomienia, aktualny plan z uzasadnieniem, historia przeliczeń, dziennik, dni, półgodziny
  • days_csv()   – dzień po dniu (koszt jak na rachunku, pobór, eksport, słońce, zużycie, bateria) – do arkusza
  • halves_csv() – co pół godziny (zużycie domu, słońce, % baterii) – do porównania przebiegu doby
"""
from __future__ import annotations

import csv
import io
from dataclasses import asdict, is_dataclass
from datetime import datetime

SECRET = {"token", "url"}          # nigdy nie wychodzą z dodatku
DROP = {"predbat"}                 # dane innych narzędzi – nie należą do eksportu eManagera

# Eksport po angielsku: klucze tłumaczone (te same dane, czytelne nazwy); teksty zapisane w obu językach
# ({"pl": …, "en": …}) – tylko w wybranym języku. Klucze, których tu nie ma, zostają bez zmian.
KEYS_EN = {
 "sprzedaz": "battery_export", "min_soc": "min_soc", "bloki": "blocks", "zysk_p": "gain_p", "cena_max_p": "highest_export_price_p", "aktywna": "active",
 "alarm": "alarm", "bateria": "battery", "bateria_in_kwh": "battery_in_kwh", "bateria_kwh": "battery_kwh", "bateria_out_kwh": "battery_out_kwh",
 "biezacy": "current_month", "blad": "error", "blad_proc": "error_pct", "bledy": "errors", "cel": "target", "cel_proc": "target_pct",
 "cena": "price", "cena_eks": "export_price", "ciepla_woda": "hot_water", "cieplo": "heat", "cykle": "cycles", "cykle_dzien": "cycles_per_day",
 "cykle_razem": "cycles_total", "czas": "time", "czas_s": "duration_s", "data": "date", "decyzja": "decision", "dni": "days",
 "dni_historii": "history_days", "dni_w_miesiacu": "days_in_month", "do": "to", "do_godz": "until", "do_teraz_p": "so_far_p",
 "dodatkowe": "extra_devices", "dziennik": "log", "dzis": "today", "eksport": "export", "eksport_kwh": "export_kwh", "eksport_bat_kwh": "export_battery_kwh", "eksport_p": "export_p",
 "eksport_pensy": "export_pence", "encje": "entities", "falownik": "inverter", "grzalka_droga_p": "immersion_peak_p",
 "grzalka_tania_p": "immersion_cheap_p", "jak": "how", "jednostka": "unit", "jezyk": "language", "jutro_p": "tomorrow_p",
 "kategoria": "category", "klucz": "key", "konfiguracja": "configuration", "koniec_dnia_p": "end_of_day_p", "koszt_dzis": "cost_today",
 "koszt_p": "cost_p", "liczone": "calculated", "ma_wynik": "has_result", "marka": "brand", "metoda": "method", "miesiac": "month",
 "miesiace": "months", "moc": "power", "moc_baterii": "battery_power", "moc_pv": "solar_power", "moc_sieci_falownik": "grid_power",
 "na_dzien_p": "per_day_p", "najgorszy_p": "worst_p", "najlepsze_14": "best_14", "najlepsze_wczesniej": "best_before",
 "nastepna_zmiana": "next_change", "zmiany_przed": "changes_before", "pozniej": "planned_later", "ustawienia_falownika": "inverter_settings", "okno": "window", "prad_tou": "tou_current", "max_rozl": "max_discharge", "zapisy_falownika": "inverter_changes", "bylo": "was", "ustaw": "set_to", "wynik": "result", "plan_czas": "plan_time", "rola": "role", "przycisk": "apply_button", "nastepny": "next", "nauka": "learning", "nazwa": "name", "noc": "night", "noc_godz": "evening_time",
 "noc_proc": "night_pct", "obecne_p": "current_p", "ocena": "rating", "oczekiwany_p": "expected_p", "od": "from", "olej": "oil",
 "olej_cena_l": "oil_price_per_litre", "olej_dni": "oil_days", "olej_dni_danych": "oil_data_days", "olej_litry": "oil_litres", "olej_p": "oil_p",
 "olej_polaczony": "oil_connected", "olej_prog": "oil_threshold", "opcje": "options", "opis": "description", "oplata_p": "standing_p",
 "oplata_stala_p": "standing_charge_p", "ostrzezenia": "warnings", "oszczednosc_p": "saving_p", "panele": "panels", "parametry": "parameters",
 "pasmo": "band", "pensy": "pence", "plan": "plan", "pochmurno_roznica_p": "dull_day_difference_p", "pogoda": "weather",
 "pojemnosc_najwyzsza": "capacity_highest", "pojemnosc_teraz": "capacity_now", "pojemnosc_ustawiona": "capacity_set",
 "pojemnosc_wykryta": "capacity_detected", "polgodziny": "half_hours", "pomiary": "measurements", "pominiete": "skipped",
 "pompa_droga_p": "heat_pump_peak_p", "pompa_tania_p": "heat_pump_cheap_p", "poprzedni": "previous_month", "porownanie": "comparison",
 "potrzebne": "needed", "powiadomienia": "notifications", "powody": "reasons", "podejscia": "risk_attitudes", "opcja": "option", "pochmurno_p": "dull_day_p", "wybrane": "selected", "wymagane": "reserve_required", "powtorka": "replay", "prad_ladowania_tou": "tou_charge_current",
 "prognozy": "forecasts", "przeliczenia": "calculation_runs", "pv_jutro_kwh": "solar_tomorrow_kwh", "pv_kwh": "solar_kwh",
 "pv_proc_mozliwej": "solar_pct_of_possible", "pv_zakres": "solar_range", "raporty": "reports", "rdzen": "core", "reszta_p": "rest_of_day_p",
 "rodzaj": "kind", "ryzyko": "risk", "samowystarczalnosc": "self_sufficiency_pct", "siec_kwh": "grid_kwh", "skala": "scale",
 "slonce_proc": "sun_pct", "slonce_zakres_proc": "sun_range_pct", "solcast_dzis": "solcast_today", "solcast_jutro": "solcast_tomorrow",
 "sprawnosc_kotla": "boiler_efficiency", "wlasne_w": "inverter_own_use_w", "srednia_cena_p": "average_price_p", "stan": "state", "start_proc": "start_pct",
 "status_falownika": "inverter_status", "szacunek_miesiac_p": "month_estimate_p", "tanie": "cheap", "tanie_okno": "cheap_window",
 "taryfa": "tariff", "temperatura": "temperature", "teraz": "now", "trwa": "running", "tryb": "mode", "tryby": "working_modes",
 "tydzien": "week", "udzial": "share", "urzadzenia": "devices", "uslugi": "phones", "ustawienia": "settings", "ustawienie": "setting",
 "uzyte": "used", "waga": "weight", "warianty": "variants", "wersja": "version", "wybrana": "chosen", "wyeksportowano": "exported_at",
 "z_licznika": "from_meter", "z_sieci_kwh": "from_grid_kwh", "zapisy": "writes", "zapisy_p": "writes_p", "zmiany": "changes",
 "zrodla_pv": "solar_sources", "zrodlo": "source", "zu": "use", "zu_hi": "use_high", "zu_kwh": "house_use_kwh", "zu_lo": "use_low",
 "zuzycie": "use", "zuzycie_jutro_kwh": "use_tomorrow_kwh", "bateria_procent": "battery_level", "zuzycie_domu": "house_load",
 "ladowanie_start_godzina": "charge_start_hour", "ladowanie_start_minuta": "charge_start_minute", "ladowanie_stop_godzina": "charge_end_hour",
 "ladowanie_stop_minuta": "charge_end_minute", "prad_rozladowania_tou": "tou_discharge_current", "max_prad_rozladowania": "max_discharge_current",
 "energia_import_dzis": "grid_import_meter", "energia_eksport_dzis": "grid_export_meter", "energia_p": "energy_p", "import_kwh": "import_kwh",
 "cena_oleju_za_litr": "oil_price_per_litre", "pojemnosc_baterii_kwh": "battery_capacity_kwh", "moc_paneli_kwp": "solar_kwp",
 "bezpiecznik_a": "main_fuse_a", "oplata_stala_pensy": "standing_charge_p", "soc": "battery_pct", "temperatura_zewnetrzna": "outdoor_temperature",
 "przelacznik": "switch", "podlaczony": "car_connected", "bateria_auta": "car_battery", "energia_sesji": "session_energy",
 "temperatura_baterii": "battery_temperature", "temperatura_baterii_2": "battery_2_temperature", "temp_baterii": "battery_temperatures", "moc_backup": "backup_power", "napiecie_baterii": "battery_voltage",
 "min_soc_falownika": "inverter_min_soc", "wymuszenie_soc_falownika": "inverter_force_charge_soc",
 "pv1_napiecie": "pv1_voltage", "pv1_prad": "pv1_current", "pv2_napiecie": "pv2_voltage", "pv2_prad": "pv2_current",
 "bms_limit_ladowania": "bms_charge_limit", "bms_limit_rozladowania": "bms_discharge_limit",
 "moc_ladowania_w": "charge_w", "moc_rozladowania_w": "discharge_w",
 "limit_falownika_w": "inverter_ac_w", "moc_z_sieci_w": "grid_charge_max_w", "limit_eksportu_w": "export_limit_w",
 "cena_baterii_gbp": "battery_price_gbp", "cykle_baterii": "battery_cycles",
 "osoba_1": "person_1", "osoba_2": "person_2", "dzien_roboczy": "workday", "domownicy": "household",
 **{f"pokoj_{n}": f"room_{n}" for n in range(1, 13)}, "ciepla_woda_stan": "hot_water_state",
 "stawka_p": "rate_p", "moze": "possible", "nie_da_sie": "why_not", "historia": "history", "miesiac_p": "month_p", "ile": "count", "kier": "direction", "liczy": "will_export", "dno": "lowest_pct", "oplaca": "worth_it", "kto": "who_exports", "wezwanie_min": "event_min_pct", "wezwanie_stawka": "event_rate_p", "axle_historia": "axle_history",
 "nadmiar": "spare_sun", "jutro": "tomorrow", "kwh_c": "kwh_per_c", "limit_c": "limit_c", "obwody": "circuits", "lista": "list", "encja": "entity", "nad": "part_of", "podwojne": "double_count", "limit_pradu": "current_limit", "sterowanie": "charge_control", "wyslane": "sent", "kwh": "kwh", "pv": "solar",
}

# kilka wartości, które są identyfikatorami (kategoria urządzenia, tryb pracy) – też po angielsku
VALUES_EN = {"kategoria": {"falownik": "inverter", "pogoda": "weather", "olej": "oil", "taryfa": "tariff", "ciepla_woda": "hot_water",
                           "ev": "ev_charger", "pompa_ciepla": "heat_pump", "licznik": "meter", "gniazdko": "smart_plug",
                           "prognoza_pv": "solar_forecast", "domownicy": "household", "obwody": "circuits"},
             "tryb": {"doradca": "advisor"}}


def localize(obj, lang: str = "pl"):
    """Dane eksportu w wybranym języku (klucze i teksty dwujęzyczne)."""
    if isinstance(obj, dict):
        if obj and set(obj) <= {"pl", "en"}:
            return obj.get(lang, obj.get("pl", obj.get("en")))
        out = {}
        for k, v in obj.items():
            if k in DROP:
                continue
            v = localize(v, lang)
            if lang == "en":
                if isinstance(v, str) and k in VALUES_EN:
                    v = VALUES_EN[k].get(v, v)
                k = KEYS_EN.get(k, k) if isinstance(k, str) else k
            out[k] = v
        return out
    if isinstance(obj, list):
        return [localize(x, lang) for x in obj]
    return obj


def _cfg_dict(cfg) -> dict | None:
    if cfg is None or not is_dataclass(cfg):
        return None
    d = asdict(cfg)
    for k in SECRET:
        d.pop(k, None)
    return d


def bundle(store, cfg, lang: str = "pl") -> dict:
    from .snapshot import VERSION
    raw = {"eManager": VERSION, "wyeksportowano": datetime.now().isoformat(timespec="seconds"),
            "opis": {"pl": "Eksport eManagera: konfiguracja (bez tokenu Home Assistant), plan z uzasadnieniem, historia przeliczeń, "
                           "dziennik, dni i półgodziny. Energia w kWh, ceny i koszty w pensach.",
                     "en": "eManager export: configuration (without the Home Assistant token), the plan and its reasons, calculation "
                           "runs, log, days and half-hours. Energy in kWh, prices and costs in pence."},
            "konfiguracja": _cfg_dict(cfg),
            "urzadzenia": store.devices_copy(),
            "powiadomienia": {k: v for k, v in (store.notify or {}).items()},
            "stan": store.status(),
            "plan": store.snapshot(),
            "przeliczenia": store.history_list(),
            "dziennik": store.log_list(),
            "dni": store.days_copy(),
            "zapisy_falownika": store.writes_copy(),       # ślad zmian w falowniku (Zastosuj i zmiany poza eManager)
            "polgodziny": store.halves_copy()}
    return localize(raw, lang)


def days_csv(store, standing: float = 0.0, lang: str = "pl") -> str:
    cols = ["data", "koszt_p", "energia_p", "oplata_stala_p", "import_kwh", "eksport_kwh", "eksport_bat_kwh", "pv_kwh", "zu_kwh",
            "samowystarczalnosc", "bateria_in_kwh", "bateria_out_kwh", "cykle", "z_licznika"]
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([KEYS_EN.get(c, c) for c in cols] if lang == "en" else cols)
    for day, v in sorted(store.days_copy().items()):
        e = v.get("koszt_p")
        row = {**v, "data": day, "energia_p": e, "oplata_stala_p": standing,
               "koszt_p": None if e is None else round(e + standing, 1)}
        w.writerow(["" if row.get(c) is None else row.get(c) for c in cols])
    return out.getvalue()


def halves_csv(store, lang: str = "pl") -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["time", "house_use_kwh", "solar_kwh", "battery_pct", "import_kwh", "export_kwh"] if lang == "en"
               else ["czas", "zu_kwh", "pv_kwh", "bateria_proc", "import_kwh", "eksport_kwh"])
    for day, cols in sorted(store.halves_copy().items()):
        for i in range(48):
            vals = [(cols.get(k) or [None] * 48)[i] for k in ("zu", "pv", "soc", "imp", "exp")]
            if all(v is None for v in vals):
                continue
            w.writerow([f"{day} {i // 2:02d}:{30 * (i % 2):02d}"] + ["" if v is None else v for v in vals])
    return out.getvalue()
