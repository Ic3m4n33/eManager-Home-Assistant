"""Urządzenia: katalog (kategorie → marki → potrzebne odczyty), automatyczne wykrywanie encji
w Home Assistant, zapis zmian z interfejsu i nałożenie ich na konfigurację planera.

Dwa rodzaje urządzeń:
  • RDZEŃ – używane przez planer: falownik i bateria, pogoda/prognoza, olej, taryfa.
    Zmiana z interfejsu nadpisuje konfigurację dodatku i od razu przelicza plan.
  • DODATKOWE – np. Eddi, ładowarka EV, pompa ciepła, gniazdko. Interfejs pokazuje ich
    odczyty na żywo; planowanie tych urządzeń to następny etap (oznaczone „wkrótce”).
Wszystko tylko do ODCZYTU – eManager niczego w urządzeniach nie przełącza.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import replace
from datetime import date, datetime, time

from ..i18n import CURRENCIES
from ..inputs import Rate, Tariff, rate_from_row
from . import pompy
from .config import Entities, LiveConfig

# ----------------------------------------------------------------------------------------------
# Odczyty (role). domains = dozwolone typy encji; units = pasujące jednostki; words = słowa w nazwie
# ----------------------------------------------------------------------------------------------
def R(label_pl, label_en, domains, words=(), units=(), required=False, help_pl="", help_en=""):
    return {"label": {"pl": label_pl, "en": label_en}, "domains": list(domains), "words": list(words),
            "units": list(units), "required": required, "help": {"pl": help_pl, "en": help_en}}

POWER = ("W", "kW")
HEAT_ROOMS = 12            # tyle pokoi można wybrać w „Ogrzewanie domu”
from .data import _num
from .drivers import DRIVERS, can_write, controller, guess, guess_ev, missing, owned_by_other, pattern_bonus  # noqa: E402 – profile integracji falownika

ROLES = {
    # --- falownik i bateria (rdzeń) ---
    "bateria_procent": R("Poziom baterii", "Battery level", ["sensor"], ["battery", "bateri", "soc", "naladowania", "pojemnosc", "capacity", "poziom", "charge_level"], ["%"], True,
                         "Procent naładowania baterii.", "Battery state of charge in %."),
    "moc_pv": R("Moc paneli", "Solar power", ["sensor"], ["pv", "solar", "panel", "wejsciowa", "input_power"], POWER, True,
                "Ile paneli produkują teraz (W).", "Current solar production (W)."),
    "zuzycie_domu": R("Zużycie domu", "House load", ["sensor"], ["load", "house", "zuzycie", "consumption", "domu"], POWER, True,
                      "Ile prądu dom zużywa teraz (W).", "Current house consumption (W)."),
    "prad_ladowania_tou": R("Prąd ładowania TOU", "TOU charge current", ["number", "sensor"], ["charge", "ladowan", "tou", "current", "prad"], ["A"],
                            help_pl="Odczyt ustawienia falownika (tylko podgląd).", help_en="Inverter setting (read only)."),
    "ladowanie_start_godzina": R("Start ładowania – godzina", "Charge start – hour", ["number", "sensor"], ["start", "godzina", "hour"]),
    "ladowanie_start_minuta": R("Start ładowania – minuta", "Charge start – minute", ["number", "sensor"], ["start", "minut"]),
    "ladowanie_stop_godzina": R("Koniec ładowania – godzina", "Charge end – hour", ["number", "sensor"], ["stop", "end", "godzina", "hour"]),
    "ladowanie_stop_minuta": R("Koniec ładowania – minuta", "Charge end – minute", ["number", "sensor"], ["stop", "end", "minut"]),
    "tryby": R("Tryby pracy", "Working modes", ["sensor", "select"], ["mode", "tryb"]),
    # Sterowanie GivEnergy (GivTCP): sloty czasowe ładowania (time/select „HH:MM:SS”), docelowy SOC i włącznik
    # ładowania z sieci. Osobne od ról Solisa (godziny/minuty + prąd), bo GivTCP działa inaczej.
    "gt_ladowanie_start": R("Start okna ładowania (GivTCP)", "Charge window start (GivTCP)", ["time", "select"],
                            ["charge_start_time_slot_1"], (),
                            help_pl="GivTCP: time/select „…charge_start_time_slot_1”. eManager ustawia tu początek taniego okna.",
                            help_en="GivTCP: time/select “…charge_start_time_slot_1”. eManager sets the cheap-window start here."),
    "gt_ladowanie_koniec": R("Koniec okna ładowania (GivTCP)", "Charge window end (GivTCP)", ["time", "select"],
                             ["charge_end_time_slot_1"], (),
                             help_pl="GivTCP: time/select „…charge_end_time_slot_1”.",
                             help_en="GivTCP: time/select “…charge_end_time_slot_1”."),
    "gt_docelowy_soc": R("Docelowy SOC ładowania (GivTCP)", "Charge target SOC (GivTCP)", ["number"],
                         ["target_soc", "charge_target_soc"], ["%"],
                         help_pl="GivTCP: number „…target_soc”. Do ilu % ładować baterię w tanim oknie.",
                         help_en="GivTCP: number “…target_soc”. How far to charge the battery in the cheap window."),
    "gt_wlacz_ladowanie": R("Włącznik ładowania z sieci (GivTCP)", "Grid-charge enable (GivTCP)", ["switch", "select"],
                            ["enable_ac_charge", "ac_charge", "enable_charge_schedule", "enable_charge_target", "battery_power_mode"], (),
                            help_pl="GivTCP: switch „…enable_ac_charge” (albo tryb). eManager włącza ładowanie z sieci w oknie, poza nim wyłącza (autokonsumpcja).",
                            help_en="GivTCP: switch “…enable_ac_charge” (or mode). eManager turns grid charging on in the window and off outside it (self-use)."),
    "prad_rozladowania_tou": R("Prąd rozładowania TOU", "TOU discharge current", ["number", "sensor"], ["discharge", "rozladow", "tou"], ["A"],
                               help_pl="Opcjonalnie – eManager wie wtedy, czy zmiana jest w ogóle potrzebna.",
                               help_en="Optional – lets eManager know whether a change is needed at all."),
    "status_falownika": R("Status falownika", "Inverter status", ["sensor", "select"], ["status", "stan", "praca", "work", "running", "state"], (),
                          help_pl="Opcjonalnie – tekst stanu falownika (np. Solis: „Status Pracy Inwertera”), pokazywany na zakładce Teraz.",
                          help_en="Optional – the inverter's status text (e.g. Solis: “Inverter Working Status”), shown on the Now tab."),
    "moc_baterii": R("Moc baterii", "Battery power", ["sensor"], ["battery_power", "moc_baterii", "bateri", "battery", "power"], POWER,
                     help_pl="Opcjonalnie – do schematu energii. Znak dowolny: eManager sam rozpozna ładowanie/rozładowanie. "
                             "Najlepiej czujnik ze znakiem (Solis: „Aktualna Mocy Kierunek Baterii”, minus = ładowanie).",
                     help_en="Optional – for the energy diagram. Any sign: eManager works out charging/discharging itself. "
                             "Best a signed sensor (Solis: “Battery Power Direction”, minus = charging)."),
    "moc_sieci_falownik": R("Moc sieci", "Grid power", ["sensor"], ["grid", "sieci", "siec", "meter", "licznik", "import", "export"], POWER,
                   help_pl="Opcjonalnie – do schematu energii. Znak dowolny: eManager sam rozpozna pobór/oddawanie. "
                           "Najlepiej czujnik ze znakiem (Solis: „Sygnowana Moc Licznika”, minus = pobór).",
                   help_en="Optional – for the energy diagram. Any sign: eManager works out import/export itself. "
                           "Best a signed sensor (Solis: “Meter Signed Power”, minus = import)."),
    "prad_baterii": R("Prąd baterii", "Battery current", ["sensor"], ["battery_current", "prad_baterii", "current", "prad"], ["A"],
                      help_pl="Opcjonalnie – prąd ładowania/rozładowania baterii (A), widoczny na zakładce Teraz.",
                      help_en="Optional – battery charge/discharge current (A), shown on the Now tab."),
    "zdrowie_baterii": R("Zdrowie baterii (SoH)", "Battery health (SoH)", ["sensor"], ["soh", "health", "zdrowie"], ["%"],
                         help_pl="Opcjonalnie – stan zdrowia baterii podawany przez falownik/BMS (%), w Raportach i Diagnostyce.",
                         help_en="Optional – battery state of health reported by the inverter/BMS (%), in Reports and Diagnostics."),
    "temperatura_baterii": R("Temperatura baterii", "Battery temperature", ["sensor"],
                             ["battery_temp", "temperatura_baterii", "bateri", "battery", "temp"], ["°C"],
                             help_pl="Opcjonalnie – w zimne noce BMS zwalnia ładowanie. eManager pokazuje temperaturę i ostrzega, "
                                     "gdy jest tak zimno, że nocne ładowanie może nie zdążyć.",
                             help_en="Optional – on cold nights the BMS slows charging. eManager shows the temperature and warns "
                                     "when it is cold enough that the night charge may not finish."),
    "temperatura_baterii_2": R("Temperatura drugiej baterii", "Second battery temperature", ["sensor"],
                               ["battery_temp", "temperatura_baterii", "bateri", "battery", "temp"], ["°C"],
                               help_pl="Tylko gdy masz dwie baterie – obie temperatury są wtedy na kafelku Bateria na zakładce Teraz.",
                               help_en="Only if you have two batteries – both temperatures are then on the Battery tile on the Now tab."),
    "napiecie_baterii": R("Napięcie baterii", "Battery voltage", ["sensor"],
                          ["battery_voltage", "napiecie_baterii", "bateri", "battery", "volt", "napiec"], ["V"],
                          help_pl="Opcjonalnie – razem z prądem baterii eManager sprawdza czujnik mocy baterii (V × A).",
                          help_en="Optional – together with the battery current, eManager cross-checks the battery power sensor (V × A)."),
    "temperatura_falownika": R("Temperatura falownika", "Inverter temperature", ["sensor"],
                               ["inverter_temp", "temperatura_falownika", "falownik", "inverter", "temp"], ["°C"],
                               help_pl="Opcjonalnie – pokazywana na zakładce Teraz pod schematem energii.",
                               help_en="Optional – shown on the Now tab under the energy diagram."),
    "moc_ac_falownika": R("Moc wyjścia AC falownika", "Inverter AC output power", ["sensor"],
                          ["active_power", "moc_wyjscia_ac", "ac_power", "output_power", "inverter_power"], POWER,
                          help_pl="Opcjonalnie – moc po stronie AC falownika. Z niej (i z limitu falownika w Urządzeniach) "
                                  "eManager pokazuje obciążenie falownika na zakładce Teraz.",
                          help_en="Optional – the inverter's AC-side power. With the inverter limit in Devices, eManager shows "
                                  "how loaded the inverter is on the Now tab."),
    "moc_backup": R("Moc wyjścia zapasowego (backup)", "Backup output power", ["sensor"],
                    ["backup", "eps"], POWER,
                    help_pl="Opcjonalnie – moc urządzeń podłączonych do wyjścia backup (EPS) falownika. Widać ją przy obciążeniu "
                            "falownika na zakładce Teraz.",
                    help_en="Optional – power of whatever is wired to the inverter's backup (EPS) output. Shown with the inverter "
                            "load on the Now tab."),
    "min_soc_falownika": R("Minimalny poziom (falownik)", "Minimum level (inverter)", ["sensor", "number"],
                           ["min_rozladowanie", "overdischarge", "over_discharge", "min_soc", "discharge_soc"], ["%"],
                           help_pl="Opcjonalnie – minimalny poziom baterii ustawiony W FALOWNIKU. Gdy jest podłączony, eManager planuje "
                                   "z nim zamiast z wartością wpisaną ręcznie – plan i falownik nigdy się nie rozjadą.",
                           help_en="Optional – the battery minimum set IN THE INVERTER. When connected, eManager plans with it instead "
                                   "of the value typed in by hand, so the plan and the inverter can never disagree."),
    "wymuszenie_soc_falownika": R("Wymuszone ładowanie (falownik)", "Force-charge level (inverter)", ["sensor", "number"],
                                  ["wymuszanie_ladowania", "force_charge", "forcecharge"], ["%"],
                                  help_pl="Opcjonalnie – poniżej tego poziomu falownik sam ładuje baterię z sieci (siatka bezpieczeństwa).",
                                  help_en="Optional – below this level the inverter charges the battery from the grid by itself (safety net)."),
    "pv1_napiecie": R("PV1 – napięcie", "PV1 – voltage", ["sensor"], ["pv1", "napiec", "volt"], ["V"],
                      help_pl="Opcjonalnie – napięcie pierwszego wejścia paneli. Z prądem pokazuje, czy wejście dochodzi do limitu falownika.",
                      help_en="Optional – voltage of the first solar input. With the current it shows whether the input reaches the inverter's limit."),
    "pv1_prad": R("PV1 – prąd", "PV1 – current", ["sensor"], ["pv1", "prad", "current"], ["A"],
                  help_pl="Opcjonalnie – prąd pierwszego wejścia paneli (Solis RHI-3K: maks. 11 A na wejście).",
                  help_en="Optional – current of the first solar input (Solis RHI-3K: max 11 A per input)."),
    "pv2_napiecie": R("PV2 – napięcie", "PV2 – voltage", ["sensor"], ["pv2", "napiec", "volt"], ["V"],
                      help_pl="Opcjonalnie – napięcie drugiego wejścia paneli.", help_en="Optional – voltage of the second solar input."),
    "pv2_prad": R("PV2 – prąd", "PV2 – current", ["sensor"], ["pv2", "prad", "current"], ["A"],
                  help_pl="Opcjonalnie – prąd drugiego wejścia paneli.", help_en="Optional – current of the second solar input."),
    "zegar_godzina": R("Zegar falownika – godzina", "Inverter clock – hour", ["sensor", "number"], ["zegar_godzina", "clock_hour", "rtc_hour"],
                       help_pl="Opcjonalnie – eManager sprawdzi, czy zegar falownika chodzi równo.",
                       help_en="Optional – eManager checks that the inverter's clock is right."),
    "zegar_minuta": R("Zegar falownika – minuta", "Inverter clock – minute", ["sensor", "number"], ["zegar_minuta", "clock_minute", "rtc_minute"],
                      help_pl="Opcjonalnie – razem z godziną.", help_en="Optional – goes with the hour."),
    "zegar": R("Zegar falownika – data i godzina", "Inverter clock – date and time", ["sensor", "datetime"], ["inverter_clock", "inverter_time"],
               help_pl="Opcjonalnie – gdy integracja podaje cały czas w jednym czujniku.",
               help_en="Optional – when the integration gives the whole time in one sensor."),
    "bms_limit_ladowania": R("BMS – limit prądu ładowania", "BMS – charge current limit", ["sensor"],
                             ["bms", "limit", "charge", "ladowan"], ["A"],
                             help_pl="Opcjonalnie – ile amperów bateria pozwala teraz przyjąć (spada przy zimnie i pod koniec ładowania). "
                                     "eManager planuje ładowanie z mniejszym z dwóch limitów: falownika albo baterii.",
                             help_en="Optional – how many amps the battery accepts right now (drops when cold and near full). "
                                     "eManager plans charging with the lower of the two limits: the inverter's or the battery's."),
    "bms_limit_rozladowania": R("BMS – limit prądu rozładowania", "BMS – discharge current limit", ["sensor"],
                                ["bms", "limit", "discharge", "rozladow"], ["A"],
                                help_pl="Opcjonalnie – ile amperów bateria pozwala teraz oddać.",
                                help_en="Optional – how many amps the battery can give right now."),
    "dom_drugi": R("Prąd do domu, którego główny falownik nie widzi", "Power to the house that the main inverter can't see", ["sensor"], [], POWER,
                   help_pl="Zostaw puste, gdy „Zużycie domu” głównego falownika obejmuje cały dom. Gdy pokazuje za mało, wybierz moc wyjścia AC drugiego falownika albo jego własne zużycie domu; eManager doda obie liczby.",
                   help_en="Leave empty when the main inverter's “House usage” covers the whole house. If it reads too low, pick this inverter's AC output power or its own house usage; eManager adds the two."),
    "max_prad_rozladowania": R("Maks. prąd rozładowania", "Max discharge current", ["number", "sensor"], ["discharge", "rozladow", "max"], ["A"],
                               help_pl="Opcjonalnie – 0 A oznacza baterię „wstrzymaną”.", help_en="Optional – 0 A means the battery is on hold."),
    # --- domownicy (odczyt; w następnej wersji – decyzje o ładowaniu samochodu: noc czy słońce) ---
    "osoba_1": R("Osoba 1", "Person 1", ["person", "device_tracker"], ["person"], (),
                 help_pl="Najlepiej wybierz osobę („person…”), a nie telefon – osoba łączy wszystkie jej urządzenia.",
                 help_en="Best to pick a person (“person…”), not a phone – a person combines all of their devices."),
    "osoba_2": R("Osoba 2", "Person 2", ["person", "device_tracker"], ["person"], (),
                 help_pl="Opcjonalnie – druga osoba.", help_en="Optional – a second person."),
    "dzien_roboczy": R("Dzień pracy", "Workday", ["binary_sensor"], ["workday", "dzien_roboczy", "dzien_pracy"], (),
                       help_pl="Integracja Workday (Ustawienia → Urządzenia i usługi → Dodaj integrację → Workday) – "
                               "wie o weekendach i świętach. Bez edycji configuration.yaml.",
                       help_en="The Workday integration (Settings → Devices & services → Add integration → Workday) – "
                               "knows weekends and bank holidays. No configuration.yaml editing."),
    # --- ogrzewanie domu (tylko podgląd) ---
    **{f"pokoj_{n}": R(f"Pokój {n}", f"Room {n}", ["climate"], ["wiser"], (),
                       help_pl="Termostat pokoju (encja „climate…”)." if n == 1 else "", help_en="The room's thermostat (a “climate…” entity)." if n == 1 else "")
       for n in range(1, HEAT_ROOMS + 1)},
    "ciepla_woda_stan": R("Ciepła woda z kotła", "Hot water from the boiler", ["climate", "water_heater", "binary_sensor"],
                          ["hot_water", "hotwater", "ciepla_woda"], (),
                          help_pl="Opcjonalnie – pokazuje, czy woda się teraz grzeje.", help_en="Optional – shows whether the water is heating now."),
    # --- pogoda (rdzeń) ---
    "pogoda": R("Prognoza pogody", "Weather forecast", ["weather"], ["forecast", "met", "home"], (), True,
                "Encja pogody z prognozą godzinową (np. Met Éireann, Met.no).", "Weather entity with hourly forecast (e.g. Met.no)."),
    "temperatura_zewnetrzna": R("Temperatura na zewnątrz", "Outdoor temperature", ["sensor"], ["outdoor", "outside", "zewn", "temperature"], ["°C"],
                                help_pl="Opcjonalnie – poprawia prognozę zużycia.", help_en="Optional – improves the usage forecast."),
    # prognoza słońca z integracji – eManager sam rozpoznaje format (Solcast, Open-Meteo, Forecast.Solar, szablon, suma dnia)
    "solcast_dzis": R("Prognoza słońca – dziś", "Solar forecast – today", ["sensor"],
                      ["solcast", "forecast_today", "energy_production_today", "production_today"], ["kWh", "Wh"],
                      help_pl="Opcjonalnie – Solcast, Open-Meteo Solar Forecast, Forecast.Solar albo inna. Bez niej eManager liczy słońce z zachmurzenia.",
                      help_en="Optional – Solcast, Open-Meteo Solar Forecast, Forecast.Solar or another. Without it eManager uses cloud cover."),
    "solcast_jutro": R("Prognoza słońca – jutro", "Solar forecast – tomorrow", ["sensor"],
                       ["solcast", "forecast_tomorrow", "energy_production_tomorrow", "production_tomorrow"], ["kWh", "Wh"]),
    "solcast_dzien_3": R("Prognoza słońca – dzień 3", "Solar forecast – day 3", ["sensor"],
                         ["solcast", "forecast_day_3", "day_3", "d2"], ["kWh", "Wh"],
                         help_pl="Opcjonalnie – w Solcast domyślnie wyłączona (włącz encję w HA).",
                         help_en="Optional – disabled by default in Solcast (enable the entity in HA)."),
    "pv_dzis": R("Prognoza – dziś", "Forecast – today", ["sensor"],
                 ["forecast_today", "energy_production_today", "production_today", "today"], ["kWh", "Wh"], True),
    "pv_jutro": R("Prognoza – jutro", "Forecast – tomorrow", ["sensor"],
                  ["forecast_tomorrow", "energy_production_tomorrow", "production_tomorrow", "tomorrow"], ["kWh", "Wh"]),
    "pv_dzien_3": R("Prognoza – dzień 3", "Forecast – day 3", ["sensor"], ["day_3", "d2"], ["kWh", "Wh"],
                    help_pl="Opcjonalnie.", help_en="Optional."),
    # --- olej (rdzeń) ---
    "olej_litry": R("Olej w zbiorniku", "Oil in tank", ["sensor"], ["oil", "olej", "level", "tank"], ["L", "l"], False,
                    "Litry oleju (np. Kingspan Watchman).", "Litres of oil (e.g. Kingspan Watchman)."),
    # --- urządzenia dodatkowe ---
    "moc": R("Moc", "Power", ["sensor"], ["power", "moc", "charge_power", "diversion", "watt"], POWER, True,
             "Ile urządzenie pobiera teraz.", "Current power draw."),
    "temperatura": R("Temperatura wody", "Water temperature", ["sensor", "water_heater"], ["temp", "tank", "water"], ["°C"]),
    "stan": R("Stan", "Status", ["sensor", "select", "binary_sensor"], ["status", "state", "stan", "operation_mode", "operating_mode"]),
    # Tryb pracy grzałki do STEROWANIA (np. select.*_operating_mode Eddi: „Normal” = bierze nadwyżkę słońca, „Stopped” = nie).
    # Osobny od „stan”, bo musi być zapisywalny (domena select) – używany tylko w trybie Sterowanie.
    "tryb_pracy": R("Tryb pracy (sterowanie)", "Operating mode (control)", ["select"], ["operating_mode", "operation_mode", "mode"], (),
                    help_pl="Do sterowania: eManager przełącza grzałkę między „Normal” (bierze nadwyżkę słońca) a „Stopped”. Tylko myenergi Eddi.",
                    help_en="For control: eManager switches the heater between “Normal” (takes surplus solar) and “Stopped”. myenergi Eddi only."),
    "tryb": R("Tryb ładowania", "Charging mode", ["select", "sensor"], ["mode", "tryb"], (),
              help_pl="Przy Zappi i Ohme tym eManager włącza i wstrzymuje ładowanie.", help_en="On Zappi and Ohme, eManager uses this to start and pause charging."),
    "podlaczony": R("Samochód podłączony", "Car connected", ["binary_sensor", "sensor"], ["plug", "connected", "car"], (),
                    help_pl="Czy kabel jest w samochodzie.", help_en="Whether the cable is in the car."),
    "bateria_auta": R("Bateria samochodu", "Car battery", ["sensor"], ["battery", "soc", "range"], ["%"],
                      help_pl="Opcjonalnie – z integracji samochodu.", help_en="Optional – from the car's integration."),
    "energia_import_dzis": R("Pobór z sieci – licznik (kWh)", "Grid import – meter (kWh)", ["sensor"],
                             ["pobor_z_sieci", "import", "pobrana", "grid_import", "bought"], ["kWh", "Wh"],
                             help_pl="Licznik falownika „pobór z sieci dzisiaj”. Z nim koszt jest dokładny jak na rachunku (bez niego ~5–10% za mało).",
                             help_en="The inverter's 'grid import today' counter. With it, cost is exact like your bill (without it, ~5–10% low)."),
    "energia_eksport_dzis": R("Oddanie do sieci – licznik (kWh)", "Grid export – meter (kWh)", ["sensor"],
                              ["oddanie_do_sieci", "export", "oddana", "grid_export", "sold"], ["kWh", "Wh"],
                              help_pl="Licznik falownika „oddanie do sieci dzisiaj”.", help_en="The inverter's 'grid export today' counter."),
    "limit_pradu": R("Limit prądu ładowania", "Charging current limit", ["number"], ["maximum_current", "current_limit", "max_current", "charge_current"], ["A"],
                     help_pl="Tym eManager ustawia, ile amperów może brać samochód.", help_en="eManager uses this to set how many amps the car may draw."),
    "sterowanie": R("Włącz / wstrzymaj ładowanie", "Start / pause charging", ["switch"], ["charge_control", "charging", "charge"],
                    help_pl="Tym eManager włącza i wstrzymuje ładowanie.", help_en="eManager uses this to start and pause charging."),
    "energia_sesji": R("Energia w tej sesji", "Session energy", ["sensor"], ["session", "added", "energy", "charge", "completed_session"], ["kWh", "Wh"]),
    "dyspozycje": R("Ładowanie auta przez Octopus (Intelligent)", "Octopus car charging (Intelligent)", ["binary_sensor"], ["intelligent_dispatching"], (),
                    help_pl="Encja kończąca się na „intelligent_dispatching”. Mówi, kiedy Octopus ładuje auto.", help_en="The entity ending in “intelligent_dispatching”. Says when Octopus charges the car."),
    "dyspozycje_2": R("Drugie auto (Intelligent)", "Second car (Intelligent)", ["binary_sensor"], ["intelligent_dispatching"], (),
                      help_pl="Tylko gdy Octopus ładuje dwa auta.", help_en="Only when Octopus charges two cars."),
    "sesje_dol": R("Sesje Power Down", "Power Down sessions", ["event"], ["power_down_events", "saving_session_events"], (),
                   help_pl="Encja kończąca się na „octoplus_power_down_events”.", help_en="The entity ending in “octoplus_power_down_events”."),
    "sesje_gora": R("Sesje Power Up", "Power Up sessions", ["event"], ["power_up_events", "free_electricity_session_events"], (),
                    help_pl="Encja kończąca się na „octoplus_power_up_events”. Integracja domyślnie ją wyłącza: włącz ją w Home Assistant na stronie urządzenia Octopus.",
                    help_en="The entity ending in “octoplus_power_up_events”. The integration disables it by default: enable it in Home Assistant on the Octopus device page."),
    "wezwanie_od": R("Początek wezwania", "Event start", ["sensor"], ["axle"], (), help_pl="Encja „Event start” z integracji Axle Energy.", help_en="The “Event start” entity from the Axle Energy integration."),
    "wezwanie_do": R("Koniec wezwania", "Event end", ["sensor"], ["axle"], (), help_pl="Encja „Event end”.", help_en="The “Event end” entity."),
    "wezwanie_rodzaj": R("Rodzaj wezwania", "Event type", ["sensor"], ["axle"], (), help_pl="Encja „Event type”: oddawanie albo pobieranie prądu.", help_en="The “Event type” entity: export or import."),
    "udzial": R("Udział", "Participation", ["binary_sensor"], ["axle"], (), help_pl="Encja „Participation”. Gdy się wypiszesz, eManager przestaje oddawać prąd.", help_en="The “Participation” entity. When you opt out, eManager stops exporting."),
    "ostrzezenie": R("Ostrzeżenie pogodowe", "Weather warning", ["binary_sensor"], ["meteoalarm"], (),
                     help_pl="Encja z integracji MeteoAlarm. Zwykle nazywa się tak, jak Twój region.", help_en="The entity from the MeteoAlarm integration. Usually named after your region."),
    "przelacznik": R("Włącznik lub skrypt doładowania", "Switch or boost script", ["switch", "script", "button"],
                     ["boost", "switch", "plug", "immersion"],
                     help_pl="Opcjonalnie – np. skrypt, który włącza doładowanie Eddi przez integrację myenergi. Na razie tylko odczyt.",
                     help_en="Optional – e.g. a script that starts an Eddi boost through the myenergi integration. Read only for now."),
    "temp_zasilania": R("Temperatura zasilania", "Flow temperature", ["sensor"], ["flow", "zasil", "leaving"], ["°C"]),
    "co_grzeje": R("Co teraz grzeje (zawór 3-drogowy)", "What it is heating (3-way valve)", ["sensor", "binary_sensor"], ["valve", "zawor"], (),
                   help_pl="Opcjonalnie – czy pompa grzeje teraz dom, czy wodę w zasobniku.",
                   help_en="Optional – whether the pump is heating the house or the hot water tank."),
    "temp_pokoju": R("Temperatura w domu", "Indoor temperature", ["sensor", "climate"], ["room", "pokoj", "salon", "living", "indoor"], ["°C"],
                     help_pl="Opcjonalnie – czujnik lub termostat w pokoju, który najlepiej pokazuje, czy w domu jest ciepło. Wybierz go sam: "
                             "czujnik w sterowniku pompy bywa w kotłowni.",
                     help_en="Optional – a sensor or thermostat in the room that best shows whether the house is warm. Pick it yourself: "
                             "the sensor in the pump's controller is sometimes in the boiler room."),
    "moc_cieplna": R("Oddawane ciepło", "Heat output", ["sensor"], ["production", "heat_output", "cieplna", "thermal"], POWER,
                     help_pl="Opcjonalnie – ile ciepła pompa oddaje teraz (nie prąd). Z niego eManager liczy COP.",
                     help_en="Optional – how much heat the pump gives now (not electricity). eManager works out the COP from it."),
    "odszranianie": R("Odszranianie", "Defrost", ["binary_sensor", "switch"], ["defrost", "odszran"], (),
                      help_pl="Opcjonalnie – tylko odczyt, czy pompa właśnie się odszrania.", help_en="Optional – read only: whether the pump is defrosting now."),
    "temp_zewn_pompy": R("Temperatura na zewnątrz (z pompy)", "Outdoor temperature (from the pump)", ["sensor"], ["outside", "outdoor", "zewn"], ["°C"]),
    "temp_powrotu": R("Temperatura powrotu", "Return temperature", ["sensor"], ["return", "inlet", "powrot"], ["°C"]),
    "sprezarka": R("Sprężarka", "Compressor", ["sensor"], ["compressor", "sprezark"], ["Hz", "rpm"]),
    "moc_sieci": R("Moc z/do sieci", "Grid power", ["sensor"], ["grid", "siec", "import", "meter"], POWER, True),
    "energia_import": R("Energia pobrana (licznik)", "Energy imported (meter)", ["sensor"], ["import", "consumption"], ["kWh"]),
    "energia_eksport": R("Energia oddana (licznik)", "Energy exported (meter)", ["sensor"], ["export", "feed"], ["kWh"]),
}

def C(label_pl, label_en, icon, desc_pl, desc_en, roles, brands, core=False, planned=False):
    return {"label": {"pl": label_pl, "en": label_en}, "icon": icon, "desc": {"pl": desc_pl, "en": desc_en},
            "roles": roles, "brands": brands, "core": core, "planned": planned}

INV_ROLES = ["bateria_procent", "moc_pv", "zuzycie_domu", "prad_ladowania_tou", "ladowanie_start_godzina",
             "ladowanie_start_minuta", "ladowanie_stop_godzina", "ladowanie_stop_minuta", "tryby",
             "prad_rozladowania_tou", "max_prad_rozladowania", "moc_baterii", "moc_sieci_falownik", "status_falownika",
             "energia_import_dzis", "energia_eksport_dzis", "prad_baterii", "zdrowie_baterii",
             "temperatura_baterii", "temperatura_baterii_2", "napiecie_baterii", "temperatura_falownika", "moc_ac_falownika", "moc_backup",
             "min_soc_falownika", "wymuszenie_soc_falownika",
             "bms_limit_ladowania", "bms_limit_rozladowania", "pv1_napiecie", "pv1_prad", "pv2_napiecie", "pv2_prad",
             "zegar_godzina", "zegar_minuta", "zegar",                     # 0.36: kontrola zegara falownika
             "gt_ladowanie_start", "gt_ladowanie_koniec", "gt_docelowy_soc", "gt_wlacz_ladowanie"]
FAL2_ROLES = ["moc_pv", "bateria_procent", "moc_baterii", "dom_drugi", "napiecie_baterii", "bms_limit_ladowania", "bms_limit_rozladowania", "min_soc_falownika",
              "prad_baterii", "moc_ac_falownika", "moc_backup", "status_falownika",
              "ladowanie_start_godzina", "ladowanie_start_minuta", "ladowanie_stop_godzina", "ladowanie_stop_minuta", "prad_ladowania_tou", "max_prad_rozladowania"]
CATALOG = {
    "falownik": C("Falownik i bateria", "Inverter and battery", "batt",
                  "Panele, bateria i falownik – serce planu.", "Solar, battery and inverter – the heart of the plan.",
                  INV_ROLES, {**{k: (v["label"], v["words"]) for k, v in DRIVERS.items() if v.get("kat", "falownik") == "falownik"},
                              "solis": ("Solis", ["solis"]), "sofar": ("Sofar", ["sofar"]), "solax": ("SolaX", ["solax"]),
                              "growatt": ("Growatt", ["growatt"]), "victron": ("Victron", ["victron"]),
                              "obcy": ({"pl": "Inna integracja", "en": "Other integration"}, []),
                              "inny": ({"pl": "Inny", "en": "Other"}, [])}, core=True, planned=True),
    "falownik2": C("Drugi falownik", "Second inverter", "batt",
                   "Drugi falownik w tym samym domu, z baterią albo z samymi panelami. Plan liczy oba razem. Nie dodawaj tu głównego falownika drugi raz.",
                   "Another inverter in the same home, with a battery or with panels only. The plan counts both together. Don't add the main inverter here again.",
                   FAL2_ROLES, {}, planned=True),
    "pogoda": C("Pogoda i prognoza słońca", "Weather and solar forecast", "sun",
                "Skąd eManager wie, ile będzie słońca i jak zimno.", "Where eManager learns how sunny and cold it will be.",
                ["pogoda", "temperatura_zewnetrzna", "solcast_dzis", "solcast_jutro", "solcast_dzien_3"],
                {"solcast": ("Solcast", ["solcast"]), "openmeteo": ("Open-Meteo Solar Forecast", ["open_meteo", "energy_production"]),
                 "forecastsolar": ("Forecast.Solar", ["energy_production", "forecast_solar"]),
                 "met": ({"pl": "Tylko pogoda (bez integracji słońca)", "en": "Weather only (no solar integration)"}, ["met", "forecast"]),
                 "inny": ({"pl": "Inna", "en": "Other"}, [])},
                core=True, planned=True),
    "prognoza_pv": C("Dodatkowa prognoza słońca", "Extra solar forecast", "sun",
                     "Opcjonalnie. Główna prognoza (np. Solcast) jest już w karcie „Pogoda i prognoza słońca”. "
                     "Tu dodasz kolejną, np. Open-Meteo – eManager porówna je i użyje najdokładniejszej.",
                     "Optional. Your main forecast (e.g. Solcast) is already in the “Weather and solar forecast” card. "
                     "Add another one here, e.g. Open-Meteo – eManager compares them and uses the most accurate.",
                     ["pv_dzis", "pv_jutro", "pv_dzien_3"],
                     {"openmeteo": ({"pl": "Open-Meteo Solar Forecast (bez klucza)", "en": "Open-Meteo Solar Forecast (no key)"}, ["open_meteo", "energy_production"]),
                      "forecastsolar": ({"pl": "Forecast.Solar (bez klucza)", "en": "Forecast.Solar (no key)"}, ["energy_production", "forecast_solar"]),
                      "solcast": ({"pl": "Solcast (klucz API)", "en": "Solcast (API key)"}, ["solcast"]),
                      "inny": ({"pl": "Inna / własny szablon", "en": "Other / custom template"}, [])}, planned=True),
    "olej": C("Olej opałowy", "Heating oil", "drop", "Zbiornik oleju – ile zostało i na jak długo.",
              "Oil tank – how much is left and for how long.", ["olej_litry"],
              {"kingspan": ("Kingspan Watchman", ["kingspan", "oil", "olej", "watchman"]), "inny": ({"pl": "Inny", "en": "Other"}, [])}, core=True, planned=True),
    "taryfa": C("Taryfa prądu", "Electricity tariff", "pound", "Ceny prądu o różnych godzinach i cena eksportu.",
                "Electricity prices by time of day and the export rate.", [], {"wlasna": ({"pl": "Własna (godziny i ceny)", "en": "Custom (times and prices)"}, [])},
                core=True, planned=True),
    "ciepla_woda": C("Ciepła woda", "Hot water", "water", "Grzałka w zbiorniku ciepłej wody.", "Immersion heater in the hot water tank.",
                     ["moc", "temperatura", "tryb_pracy", "stan", "przelacznik"],
                     {"eddi": ("myenergi Eddi", ["eddi"]), "iboost": ("Marlec iBoost", ["iboost"]),
                      "gniazdko": ({"pl": "Grzałka na gniazdku", "en": "Immersion on a smart plug"}, ["immersion", "grzalka", "boiler"]), "inny": ({"pl": "Inna", "en": "Other"}, [])}),
    "ev": C("Ładowarka samochodu", "EV charger", "car", "Ładowanie samochodu elektrycznego.", "Charging an electric car.",
            ["moc", "podlaczony", "stan", "tryb", "bateria_auta", "energia_sesji", "limit_pradu", "sterowanie"],
            {"ocpp": (DRIVERS["ocpp"]["label"], []), "zappi": ("myenergi Zappi", ["zappi"]), "ohme": ("Ohme", ["ohme"]), "wallbox": ("Wallbox", ["wallbox"]),
             "easee": ("Easee", ["easee"]), "hypervolt": ("Hypervolt", ["hypervolt"]), "podpoint": ("Pod Point", ["pod_point", "podpoint"]),
             "tesla": ("Tesla Wall Connector", ["wall_connector"]),
             "zaptec_go": ("Zaptec Go", ["zaptec", "zap_"]), "zaptec_go2": ("Zaptec Go 2", ["zaptec", "zap_"]),
             "inny": ({"pl": "Inna", "en": "Other"}, [])}),
    "pompa_ciepla": C("Pompa ciepła", "Heat pump", "heat", "Ogrzewanie i ciepła woda z pompy ciepła.", "Heating and hot water from a heat pump.",
                      ["moc", "temperatura", "temp_zasilania", "tryb", "co_grzeje", "temp_pokoju", "moc_cieplna", "odszranianie", "temp_zewn_pompy", "temp_powrotu", "sprezarka"],
                      {"panasonic_heishamon": (DRIVERS["panasonic_heishamon"]["label"], DRIVERS["panasonic_heishamon"]["words"]), **pompy.MARKI,
                       "inny": ({"pl": "Inna", "en": "Other"}, [])}),
    "ogrzewanie": C("Ogrzewanie i ciepła woda (Wiser)", "Heating and hot water (Wiser)", "heat",
                    "Podgląd z Wiser lub innych termostatów: czy woda się grzeje, temperatury pokoi i co teraz grzeje. "
                    "Wybierz ciepłą wodę i pokoje, które chcesz widzieć – eManager nie dobiera ich sam. Tylko odczyt: eManager nie steruje "
                    "ogrzewaniem (przy ogrzewaniu olejowym nie oszczędza to prądu).",
                    "Overview from Wiser or other thermostats: whether the water is heating, room temperatures and what's calling for heat. "
                    "Pick the hot water and the rooms you want to see – eManager doesn't add any by itself. Read only: eManager does not "
                    "control heating (with oil it saves no electricity).",
                    ["ciepla_woda_stan"] + [f"pokoj_{n}" for n in range(1, HEAT_ROOMS + 1)], {"wiser": ("Drayton Wiser", ["wiser"]), "inny": ({"pl": "Inne", "en": "Other"}, [])}),
    "dostawca": C("Dostawca prądu", "Energy supplier", "bolt",
                  "Dodatkowe tanie godziny i sesje z nagrodami, które ogłasza Twój dostawca. eManager zapisze Cię na sesje Power Down tylko wtedy, gdy włączysz to w ustawieniach dostawcy.",
                  "Extra cheap hours and reward sessions your supplier announces. eManager joins Power Down sessions for you only if you switch that on in the supplier's settings.",
                  ["dyspozycje", "dyspozycje_2", "sesje_dol", "sesje_gora"], {"octopus": ("Octopus Energy", ["octopus"])}, planned=True),
    "wezwania": C("Płatne wezwania sieci (Axle)", "Paid grid events (Axle)", "bolt",
                  "Axle płaci za prąd oddany z baterii w ogłoszonych godzinach. Tylko dla mieszkańców Wielkiej Brytanii, z kontem w Axle.",
                  "Axle pays for power your battery exports in announced hours. Only for residents of Great Britain with an Axle account.",
                  ["wezwanie_od", "wezwanie_do", "wezwanie_rodzaj", "udzial"], {"axle": ("Axle Energy", ["axle"])}, planned=True),
    "ostrzezenia": C("Ostrzeżenia pogodowe", "Weather warnings", "cloud",
                     "Zapas w baterii przed wichurą, śnieżycą i burzą, na wypadek przerwy w prądzie.",
                     "A battery reserve before gales, snow and thunderstorms, in case of a power cut.",
                     ["ostrzezenie"], {"meteoalarm": ("MeteoAlarm", ["meteoalarm"])}, planned=True),
    "gniazdko": C("Gniazdko / urządzenie", "Smart plug / appliance", "plug", "Pralka, zmywarka, osuszacz – wszystko na inteligentnym gniazdku.",
                  "Washer, dishwasher, dehumidifier – anything on a smart plug.", ["moc", "przelacznik"],
                  {"shelly": ("Shelly", ["shelly"]), "tapo": ("TP-Link Tapo / Kasa", ["tapo", "kasa"]), "sonoff": ("Sonoff", ["sonoff"]),
                   "zigbee": ({"pl": "Zigbee (inne)", "en": "Zigbee (other)"}, ["plug", "gniazd"]), "inny": ({"pl": "Inne", "en": "Other"}, [])}),
    "obwody": C("Obwody domu", "Home circuits", "plug",
                "Mierniki obwodów: Emporia, ESPHome, Shelly, Sonoff i inne. Podpisujesz, co jest czym, a eManager liczy koszt każdego obwodu, "
                "dokładniej przewiduje zużycie i ostrzega, gdy np. lodówka stanie. Tylko odczyt.",
                "Circuit meters: Emporia, ESPHome, Shelly, Sonoff and others. You label what each one is; eManager works out what each circuit costs, "
                "forecasts usage better and warns you when, say, the fridge stops. Read only.",
                [], {"auto": ({"pl": "Rozpoznane w Home Assistant", "en": "Found in Home Assistant"}, [])}, planned=True),
    "domownicy": C("Domownicy i dni pracy", "Household and workdays", "home",
                   "Kto jest w domu i czy jutro jest dzień pracy. "
                   "Tylko podgląd – nie wpływa na plan.",
                   "Who is home and whether tomorrow is a workday. "
                   "View only – it doesn't affect the plan.",
                   ["osoba_1", "osoba_2", "dzien_roboczy"],
                   {"ha": ({"pl": "Home Assistant (osoby + Workday)", "en": "Home Assistant (people + Workday)"}, ["person", "workday"]),
                    "inny": ({"pl": "Inne", "en": "Other"}, [])}),
    "licznik": C("Licznik / sieć", "Meter / grid", "chart", "Pomiar energii z i do sieci.", "Energy to and from the grid.",
                 ["moc_sieci", "energia_import", "energia_eksport"],
                 {"glow": ("Hildebrand Glow (CAD)", ["glow", "smart_meter"]), "octopus": ("Octopus Home Mini", ["octopus"]),
                  "shelly": ("Shelly EM", ["shelly", "_em"]), "inny": ({"pl": "Inny", "en": "Other"}, [])}),
}

CATALOG["falownik2"]["brands"] = CATALOG["falownik"]["brands"]

OPTIONAL_PARAMS = {"wezwanie_min", "wezwanie_stawka", "cena_baterii_gbp", "cykle_baterii",       # mogą zostać puste
                   "moc_ladowania_w", "moc_rozladowania_w", "limit_falownika_w", "moc_z_sieci_w", "limit_eksportu_w", "cel_proc",
                   "cel_kwh", "pojemnosc_auta_kwh", "min_proc", "temp_min", "moc_paneli_kwp", "pojemnosc_baterii_kwh"}
ENTITY_RE = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
CORE_PARAMS = {"falownik2": {"pojemnosc_baterii_kwh": (1, 200), "moc_paneli_kwp": (0.3, 100), "moc_ladowania_w": (100, 30000),
                             "moc_rozladowania_w": (100, 30000), "limit_falownika_w": (500, 30000)},
               "falownik": {"pojemnosc_baterii_kwh": (1, 200), "moc_paneli_kwp": (0.3, 100), "min_bateria_proc": (0, 60),
                            "cena_baterii_gbp": (0, 100000), "cykle_baterii": (100, 50000),
                            "moc_ladowania_w": (100, 30000), "moc_rozladowania_w": (100, 30000),
                            "limit_falownika_w": (500, 30000), "moc_z_sieci_w": (100, 30000), "limit_eksportu_w": (0, 30000)},
               "olej": {"cena_oleju_za_litr": (0, 5)}, "ostrzezenia": {"zapas_proc": (20, 100)}, "wezwania": {"wezwanie_min": (10, 95), "wezwanie_stawka": (1, 1000)},
               "ciepla_woda": {"temp_min": (30, 65)},          # Komfort: poniżej tylu °C woda dogrzewa się tanim prądem w nocy
               "ev": {"min_proc": (0, 100), "cel_proc": (0, 100), "pojemnosc_auta_kwh": (0, 250), "cel_kwh": (0, 200)}}          # cel ładowania auta (%); 0/puste = ładuj zawsze w tanim oknie


# ----------------------------------------------------------------------------------------------
# Wykrywanie encji
# ----------------------------------------------------------------------------------------------
# integracje, których encje rozpoznajemy po pochodzeniu (nazwa encji może nie zawierać marki – np. po polsku)
PLATFORMS = ["zaptec", "ohme", "easee", "wallbox", "myenergi", "hypervolt", "tesla_custom", "tessie", "ocpp", "sigen", "sigenergy"]   # zapas, gdy rejestr niedostępny


def entity_list(states: dict[str, dict], registry: dict | None = None) -> list[dict]:
    """Encje do wykrywania. „registry” = rejestr encji z HA: encja → {platforma, klucz, uid, urzadzenie,
    producent, model} (albo starsza postać: encja → nazwa integracji). Stały klucz i integracja nie zależą
    od języka HA ani od nazw nadanych przez użytkownika, więc wykrywanie działa tak samo wszędzie."""
    out, reg = [], registry or {}
    for eid, st in states.items():
        if eid.startswith("sensor.emanager_suma_"):             # sumy z dwóch falowników istnieją tylko wewnątrz eManagera
            continue
        a = st.get("attributes") or {}
        r = reg.get(eid) or {}
        if isinstance(r, str):
            r = {"platforma": r}
        out.append({"id": eid, "nazwa": a.get("friendly_name") or eid, "stan": st.get("state"), "temp": a.get("current_temperature"),
                    "jednostka": a.get("unit_of_measurement"), "domena": eid.split(".")[0],
                    "klasa": a.get("device_class") or r.get("klasa"),
                    "platforma": r.get("platforma") or "", "klucz": r.get("klucz") or r.get("uid") or "",
                    "urzadzenie": r.get("urzadzenie") or "", "uid": r.get("uid") or "", "model": r.get("model") or "",
                    "producent": r.get("producent") or "",
                    "nazwa_urz": r.get("nazwa_urz") or "", "via": r.get("via") or "", "wpis": r.get("wpis") or "", "sn": r.get("sn") or "", "pokoj": r.get("pokoj") or "",
                    "pochodzenie": " ".join(str(r.get(k) or "") for k in ("platforma", "producent", "model"))})
    return sorted(out, key=lambda e: e["id"])


def _text(e: dict) -> str:
    """Wszystko, po czym rozpoznajemy encję: nazwa, stały klucz z rejestru, integracja, producent i model."""
    return " ".join(str(e.get(k) or "") for k in ("id", "nazwa", "klucz", "pochodzenie")).lower()


def implausible(e: dict, role_key: str) -> bool:
    """Wartość, której czujnik nie może naprawdę mieć: brak sondy (Eddi podaje 127 °C), brak odczytu.
    Takiej encji nie wybieramy automatycznie – niezależnie od nazwy (użytkownik może ją wskazać sam)."""
    s = str(e.get("stan") if e.get("stan") is not None else "").lower()
    if role_key == "temperatura":
        try:
            v = float(s)
        except ValueError:
            return s in ("unavailable", "unknown", "")
        return v >= 120 or v <= -40
    return False


# Druga bateria: te same nazwy co pierwsza, więc nigdy nie wybieramy jej po nazwach – tylko propozycje albo pewna para (second_battery).
SECOND = "temperatura_baterii_2"
BATT_TEMP = ("temperatura_baterii", SECOND)


def second_battery(first: str | None, entities: list[dict]) -> str | None:
    """Czujnik drugiej baterii do pary z pierwszym: „…_temperature_max” → „…_temperature_max_2” na tym samym urządzeniu
    albo „battery_1_…” → „battery_2_…”. Bez takiej pary: nic."""
    by = {e["id"]: e for e in entities}
    a = by.get(first or "")
    if not a:
        return None
    b = by.get(a["id"] + "_2")
    if not (b and a.get("urzadzenie") and a.get("urzadzenie") == b.get("urzadzenie")):
        b = by.get(re.sub(r"((?:^|[._])(?:b|battery_?|bateria_?|pack_?))1(?=_)", r"\g<1>2", a["id"], count=1))
    return b["id"] if b and b["id"] != a["id"] and b.get("jednostka") == a.get("jednostka") else None


def _score(e: dict, role: dict, brand_words: list[str], brand: str = "", role_key: str = "") -> float:
    if e["domena"] not in role["domains"] or implausible(e, role_key):
        return -1
    if role_key == SECOND:
        role_key = "temperatura_baterii"
    text = _text(e)
    # „temperatura” jest w domu wiele – baterii tylko wtedy, gdy nazwa albo klucz naprawdę mówi o baterii
    if role_key == "temperatura_baterii" and not any(w in text for w in ("bat", "bms", "akku", "accu", "pylon", "dyness")):
        return -1
    # wyjście zapasowe – tylko gdy nazwa naprawdę tak mówi (sama jednostka W to za mało)
    if role_key == "moc_backup" and not re.search(r"backup|(?<![a-z])eps(?![a-z])", text):
        return -1
    # temperatura falownika – nie baterii, nie wody, nie pokoju
    if role_key == "temperatura_falownika" and (any(w in text for w in ("bat", "bms", "akku", "tank", "water", "wod", "room", "pokoj"))
                                                or not any(w in text for w in ("inverter", "falownik", "inwerter", "radiator", "heatsink", "igbt"))):
        return -1
    sc = 0.0
    if brand_words and any(w in text for w in brand_words):
        sc += 5
    sc += sum(2 for w in role["words"] if w in text)
    if role["units"]:
        u = (e["jednostka"] or "")
        sc += 2 if u in role["units"] else -2
    if e["stan"] in ("unavailable", "unknown", None):
        sc -= 1
    if e["id"].split(".", 1)[-1].startswith("predbat_"):   # kopie encji tworzone przez inny program – oryginał lepszy
        sc -= 3
    if brand in DRIVERS:                                    # sterownik zna dokładne nazwy encji tej integracji
        if missing(brand, role_key) or owned_by_other(brand, role_key, e["id"]):
            return -1                                       # tej roli integracja nie ma / encja należy do innej roli
        u = e["jednostka"] or ""
        if not (role["units"] and u and u not in role["units"]):   # np. energia dzienna (kWh) to nie moc (W)
            sc += pattern_bonus(brand, role_key, e["id"], e.get("platforma", ""))
    return sc


def _hints(entities: list[dict]) -> dict[str, str]:
    """Podpowiedź bez kluczy i nazw: device_class + urządzenie. Tylko gdy odpowiedź jest JEDNA – inaczej nic."""
    def power(dev=None):
        return [e for e in entities if (e.get("klasa") or "").lower() == "power" and e.get("jednostka") in ("W", "kW")
                and (dev is None or e.get("urzadzenie") == dev)]
    out, soc = {}, [e for e in entities if (e.get("klasa") or "").lower() == "battery" and e.get("jednostka") == "%"]
    if not soc:                                              # integracja nie nadaje klasy – jedyny procent też jest jednoznaczny
        soc = [e for e in entities if e["domena"] == "sensor" and e.get("jednostka") == "%" and not e.get("klasa")
               and any(w in _text(e) for w in ROLES["bateria_procent"]["words"])]
    if len(soc) != 1 or not soc[0].get("urzadzenie"):
        return out
    batt = soc[0]["urzadzenie"]
    out["bateria_procent"] = soc[0]["id"]
    rest = {e.get("urzadzenie") for e in power()} - {batt}
    if not rest:                                             # wszystko na jednym urządzeniu – mocy tak nie rozróżnimy
        return out
    if len(p := power(batt)) == 1:
        out["moc_baterii"] = p[0]["id"]
    text = {e.get("urzadzenie") for e in entities if e["domena"] == "sensor" and not e.get("jednostka")
            and (e.get("klasa") or "").lower() in ("", "enum") and not str(e.get("stan")).replace(".", "").lstrip("-").isdigit()}
    inv = rest & text                                        # urządzenie z tekstowym statusem = falownik, drugie = licznik
    if len(rest) == 2 and len(inv) == 1:
        for role, dev in (("moc_pv", next(iter(inv))), ("moc_sieci_falownik", next(iter(rest - inv)))):
            if len(p := power(dev)) == 1:
                out[role] = p[0]["id"]
    return out


def _detect_scoped(brand: str, entities: list[dict], taken: set[str], roles=None) -> dict:
    """Odczyty z JEDNEGO, wskazanego falownika. Wstawiamy tylko to, co jest jednoznaczne; reszta to propozycje do wyboru."""
    from . import drivers as _D
    from .drivers import exact
    from .inverters import keys as _keys
    hints, best, cands = _hints(entities), {}, {}
    known = (DRIVERS.get(brand) or {}).get("patterns", {})
    by, taken = {e["id"]: e for e in entities}, set(taken)
    for role in roles or CATALOG["falownik"]["roles"]:
        r, rows = ROLES[role], []
        for e in entities:
            if (s := _score(e, r, [], brand, role)) < 0:
                continue
            key = pattern_bonus(brand, role, e["id"], e.get("platforma", ""))
            unit_ok = not r["units"] or (e["jednostka"] or "") in r["units"]
            word = any(w in " ".join((e["id"], str(e["nazwa"]), e.get("klucz") or "")).lower() for w in r["words"])
            # siła dowodu: 4 = tak jest ustawione w panelu Energia HA, 3 = stały klucz integracji, 2 = klasa + urządzenie, 1 = słowo i jednostka, 0 = tylko propozycja
            ex = exact(brand, role, _keys(e)) if key > 0 and unit_ok else 0
            lvl = 4 if e["id"] in _D.ENERGY.get(role, []) and unit_ok else 3 if ex else 2 if hints.get(role) == e["id"] else 1 if word and unit_ok else 0
            if lvl == 3 and e["domena"] in ("number", "select") and "sensor" in r["domains"]:
                key += 100                                   # ustawienie, które da się zmienić, przed samym podglądem
            rows.append((lvl, key + ex if lvl == 3 else s, -len(e.get("klucz") or e.get("uid") or e["id"]), e["id"]))
        rows.sort(reverse=True)
        cands[role] = [x[3] for x in rows if x[0]][:40] + [x[3] for x in rows if not x[0]][:12]
        # samo słowo w nazwie to za mało, także przy integracji, której nie znamy: podpowiadamy, wybiera użytkownik
        free = [x for x in rows if x[3] not in taken and x[0] >= 2 and role != SECOND]
        best[role] = None
        if free:
            top = [x for x in free if x[:2] == free[0][:2]]
            same_dev = len({by[x[3]].get("urzadzenie") for x in top}) == 1
            # remis: przy stałym kluczu na tym samym urządzeniu wygrywa najkrótsza nazwa; w innym razie wybiera użytkownik
            if len(top) == 1 or (top[0][0] == 3 and same_dev and (len(top) < 2 or top[0][2] > top[1][2])):
                best[role] = top[0][3]
                taken.add(top[0][3])
    return {"encje": best, "kandydaci": cands}


# bez tych odczytów urządzenie nie działa w pełni: formularz mówi wprost, czego nie rozpoznano, i prowadzi do pola
TRZEBA = {"zappi": ["tryb", "stan"], "ohme": ["tryb", "stan"], "wallbox": ["limit_pradu", "sterowanie", "stan"], "hypervolt": ["limit_pradu", "sterowanie", "stan"],
          "zaptec_go": ["limit_pradu", "sterowanie", "stan", "moc"], "zaptec_go2": ["limit_pradu", "sterowanie", "stan", "moc"],
          "ocpp": ["moc", "limit_pradu"], "meteoalarm": ["ostrzezenie"], "axle": ["wezwanie_od", "wezwanie_do", "wezwanie_rodzaj"], "easee": ["moc"], "tesla": ["moc"], "eddi": ["moc", "tryb_pracy"]}
CHARGER_PLATFORM = {"zappi": "myenergi", "ohme": "ohme", "wallbox": "wallbox", "hypervolt": "hypervolt_charger", "zaptec_go": "zaptec", "zaptec_go2": "zaptec"}


# usługi z integracji HA: rozpoznajemy je po platformie i stałym numerze encji (uid), nie po nazwie; bez rejestru – po końcówce nazwy encji
USLUGI = {"dostawca": ("octopus_energy", {"dyspozycje": ["_intelligent_dispatching"], "dyspozycje_2": ["_intelligent_dispatching"],
                                          "sesje_dol": ["_octoplus_power_down_events", "_octoplus_saving_session_events"],
                                          "sesje_gora": ["_octoplus_power_up_events", "_octoplus_free_electricity_session_events"]}),
          # „:” = tylko po stałym numerze z integracji; samo „_start” w nazwie encji nic nie mówi
          "wezwania": ("axle_energy", {"wezwanie_od": ["axle_energy_event_start", ":_start"], "wezwanie_do": ["axle_energy_event_end", ":_end"],
                                       "wezwanie_rodzaj": ["axle_energy_event_type", ":_import_export"], "udzial": ["axle_energy_participation", ":_participation"]}),
          "ostrzezenia": ("meteoalarm", {"ostrzezenie": [""]})}


def _second_units(brand: str | None, entities: list[dict], taken: set) -> list[dict]:
    """Falowniki, których odczytów mocy i baterii nie używa jeszcze żadne urządzenie. Wspólny licznik nie przeszkadza."""
    from .drivers import exact
    from .inverters import find, full_names, keys
    by = {e["id"]: e for e in entities}
    zajete = lambda u: any(exact(b, r, keys(by[i])) for i in u["ids"] & taken for b in u["marki"] for r in ("moc_pv", "bateria_procent", "moc_baterii") if b in DRIVERS)   # noqa: E731
    return [u for u in full_names(find(entities), entities) if (brand is None or brand in u["marki"]) and not u["calosc"] and not zajete(u)]


def _detect_second(brand: str, entities: list[dict], taken: set, unit: str | None, used) -> dict:
    """Jak przy głównym falowniku: odczyty z jednego urządzenia integracji. Główny (już dodany) nie jest proponowany."""
    from .inverters import scope
    empty = {"encje": dict.fromkeys(FAL2_ROLES), "kandydaci": {r: [] for r in FAL2_ROLES}}
    sc = scope(brand, entities, unit, used)
    if sc is None:                                       # brak rejestru albo marka bez własnej integracji: tylko podpowiedzi, wybiera użytkownik
        for r in FAL2_ROLES:
            rows = sorted(((s, e["id"]) for e in entities if e["id"] not in taken and (s := _score(e, ROLES[r], [], brand, r)) >= 0), key=lambda x: (-x[0], x[1]))
            empty["kandydaci"][r] = [i for _, i in rows[:40]]
        return empty
    ids = sc.pop("ids")
    if not (unit or used):
        wolne = _second_units(brand, entities, taken)
        if sc["falowniki"] and not wolne:
            return {**sc, "stan": "zajety", "jednostka": None} | empty
        if len(wolne) == 1:
            sc = scope(brand, entities, wolne[0]["id"], ()) or {}
            ids = sc.pop("ids", set())
        elif wolne:
            sc, ids = {**sc, "stan": "wybierz", "jednostka": None, "falowniki": [p for p in sc["falowniki"] if p["id"] in {u["id"] for u in wolne}]}, set()
    res = _detect_scoped(brand, [e for e in entities if e["id"] in ids], taken, FAL2_ROLES)
    if res["encje"].get("moc_ac_falownika"):              # nigdy automat, ale to najczęstszy wybór
        res["kandydaci"]["dom_drugi"] = [res["encje"]["moc_ac_falownika"]]
    return sc | res


def _detect_service(category: str, entities: list[dict], taken: set) -> dict:
    pl, wzory = USLUGI[category]
    best, cands, mam = {}, {}, set(taken)
    for role, konce in wzory.items():
        pasuje = [e for e in entities if e["domena"] in ROLES[role]["domains"]]
        z_rejestru = [e for e in pasuje if e.get("platforma") == pl]
        sure = [e["id"] for k0 in konce if z_rejestru or not k0.startswith(":") for k in [k0.lstrip(":")] for e in (z_rejestru or [x for x in pasuje if k and not x.get("platforma")]) if (e.get("uid") or e["id"]).lower().endswith(k) or e["id"].endswith(k)]
        best[role] = next((i for i in sure if i not in mam), None)
        mam |= {best[role]} - {None}
        cands[role] = list(dict.fromkeys(sure + [e["id"] for e in z_rejestru] + [e["id"] for e in pasuje if any(w in _text(e) for w in ROLES[role]["words"])]))[:40]
    return {"encje": best, "kandydaci": cands}


def _charger_box(brand: str, entities: list[dict], taken: set) -> list[dict]:
    """Encje jednej ładowarki tej marki: wszystkie z tego samego urządzenia integracji. Pierwsza, której jeszcze nie dodano."""
    pl = CHARGER_PLATFORM.get(brand)
    key = "tryb" if brand in ("zappi", "ohme") else "limit_pradu"
    boxes: dict[str, list] = {}
    for e in entities:
        if pl and e.get("platforma") == pl:
            boxes.setdefault(e.get("urzadzenie") or e.get("wpis") or "", []).append(e)
    for dev in sorted(boxes):
        main = [e["id"] for e in boxes[dev] if e["domena"] in ROLES[key]["domains"] and e["domena"] in ("select", "number") and pattern_bonus(brand, key, e["id"], f"{pl} {brand}")]
        if main and not set(main) & taken:
            return [{**e, "platforma": f"{pl} {brand}"} for e in boxes[dev]]      # np. myenergi: tryb ładowania ma tylko Zappi, więc to urządzenie nim jest
    return []


def detect(category: str, brand: str, entities: list[dict], taken: set[str] = frozenset(), unit: str | None = None,
           used=()) -> dict:
    """Najlepsza encja dla każdego odczytu + lista kandydatów (najpierw najlepsze).
    Falownik z własną integracją: odczyty wyłącznie z niej (patrz inverters.py); w wyniku także „stan” i lista falowników."""
    cat = CATALOG[category]
    if category == "falownik":
        from .inverters import scope
        if (sc := scope(brand, entities, unit, used)) is not None:
            ids = sc.pop("ids")
            res = _detect_scoped(brand, [e for e in entities if e["id"] in ids], set(taken))
            # czujnik spoza falownika wskazany w panelu Energia (np. osobny licznik): pierwsza propozycja, nigdy automat
            from . import drivers as _D
            have = {e["id"] for e in entities}
            for role, es in _D.ENERGY.items():
                if sc["jednostka"] and role in res["kandydaci"]:
                    res["kandydaci"][role] = (c := res["kandydaci"][role])[:1 if res["encje"].get(role) else 0] + [x for x in es if x in have and x not in ids] + c[1 if res["encje"].get(role) else 0:]
            # bateria bywa osobnym urządzeniem (np. Dyness przez własną integrację) – jej temperatury też proponujemy
            for role in BATT_TEMP:
                if role in res["kandydaci"]:
                    more = sorted(((s, e["id"]) for e in entities if e["id"] not in ids and e.get("jednostka") in ROLES[role]["units"]
                                   and (s := _score(e, ROLES[role], [], brand, role)) >= 0), key=lambda x: (-x[0], x[1]))
                    res["kandydaci"][role] = list(dict.fromkeys(res["kandydaci"][role] + [i for _, i in more]))[:40]
            return sc | res
    if category == "falownik2":
        return _detect_second(brand, entities, set(taken), unit, used)
    if category in USLUGI:
        return _detect_service(category, entities, set(taken))
    if category == "ev" and (box := _charger_box(brand, entities, set(taken))):
        # ładowarka znana z rejestru HA: odczyty z jednego urządzenia i po stałych kluczach, więc język i nazwy nie mają znaczenia
        res = _detect_scoped(brand, box, set(taken), cat["roles"])
        for role in cat["roles"]:                            # czego ładowarka nie podaje (np. bateria samochodu), wskazuje użytkownik – z podpowiedziami
            more = sorted(((s, e["id"]) for e in entities if (s := _score(e, ROLES[role], [], "", role)) >= 2), key=lambda x: (-x[0], x[1]))
            res["kandydaci"][role] = list(dict.fromkeys(res["kandydaci"].get(role, []) + [i for _, i in more]))[:40]
        return res
    words = cat["brands"].get(brand, ("", []))[1]
    # Nazwy encji często nie zawierają marki (np. własne polskie nazwy) – wtedy szukamy jak dla „Inny”
    if words and not any(w in _text(e) for e in entities for w in words):
        words = []
    best, cands, dev = {}, {}, ""
    devof = {e["id"]: e.get("urzadzenie") or "" for e in entities}
    # Rejestr HA jest, a falownika tej marki w nim nie rozpoznaliśmy → NICZEGO nie wstawiamy po nazwach. Tylko propozycje.
    only_hint = category == "falownik" and any(e.get("platforma") for e in entities)
    # Pompa z katalogu integracji: odczyty z szablonu, nigdy po samych nazwach (chyba że Home Assistant nie dał rejestru)
    pump = pompy.wykryj(brand, entities, taken) if category == "pompa_ciepla" and brand in pompy.MARKI else None
    only_hint = only_hint or category == "pompa_ciepla" and brand in pompy.MARKI and any(e.get("platforma") for e in entities)
    # Pompa z gotowym szablonem: wstawiamy tylko encje, które szablon zna, i tylko z jednej pompy; czujnik w domu wskazuje użytkownik
    drv = DRIVERS.get(brand) or {}
    exact_only, entry, entry_of = drv.get("kat") == "pompa_ciepla", None, {e["id"]: e.get("wpis") or "" for e in entities}
    never = {e["id"] for e in entities if category == "falownik" and e.get("platforma") in NOT_INVERTER}
    for role in cat["roles"]:
        r = ROLES[role]
        scored = sorted(((s + (4 if dev and devof.get(e["id"]) == dev else 0), e["id"]) for e in entities
                         if e["id"] not in never and (s := _score(e, r, words, brand, role)) >= 0), reverse=True)
        cands[role] = [i for _, i in scored[:40]]
        if exact_only:
            sure = [i for _, i in scored if role != "temp_pokoju" and pattern_bonus(brand, role, i) and i not in taken
                    and entry in (None, entry_of[i])]
            pick = sure[0] if sure else None
            entry = entry_of[pick] if pick and entry is None else entry
        else:
            pick = None if only_hint or role in (SECOND, "temp_pokoju") else next((i for s, i in scored if s >= (7 if words else 4) and i not in taken), None)
        best[role] = pick
        if pick:
            taken = set(taken) | {pick}
            dev = dev or devof.get(pick, "")
    for role, eid in (pump or {}).items():
        best[role] = eid
        cands[role] = [eid] + [i for i in cands[role] if i != eid]
    return {"encje": best, "kandydaci": cands}


# Integracje, które nigdy nie są falownikiem (gdy marki nie da się sprawdzić po integracji, np. „Inny”)
NOT_INVERTER = {"backup", "hassio", "update", "person", "sun", "device_tracker", "script", "automation", "zone", "schedule",
                "timer", "counter", "mobile_app"}


# Marki, które eManager sam wyszukuje w HA i proponuje dodać jednym dotknięciem
# (tylko charakterystyczne nazwy integracji – ogólne słowa typu „plug” dawałyby fałszywe trafienia).
DISCOVERABLE = {
    "ciepla_woda": ["eddi", "iboost"],
    "ev": ["ocpp", "zappi", "zaptec_go", "zaptec_go2", "ohme", "wallbox", "easee", "hypervolt", "podpoint", "tesla"],
    "pompa_ciepla": ["panasonic_heishamon", *pompy.MARKI],
    "licznik": ["glow", "octopus"],
    "domownicy": ["ha"],
    "dostawca": ["octopus"], "wezwania": ["axle"], "ostrzezenia": ["meteoalarm"],
}


def suggest(entities: list[dict], devices: list[dict]) -> list[dict]:
    """Urządzenia znalezione w HA, których jeszcze nie ma w eManager – gotowe do dodania jednym dotknięciem."""
    used = {e for d in devices for e in d["encje"].values() if e}
    have = {(d["kategoria"], d.get("marka")) for d in devices}
    out, seen = [], set()
    models = " ".join(e.get("pochodzenie", "") for e in entities).lower().replace(" ", "")
    for cat, brands in DISCOVERABLE.items():
        # marka, której nazwa jest w modelu urządzenia z rejestru (np. „Zaptec Go2”), idzie pierwsza
        lab = lambda b: str(CATALOG[cat]["brands"][b][0]).lower().replace(" ", "")   # noqa: E731
        brands = sorted(brands, key=lambda b: (lab(b) not in models, -len(lab(b))))   # najdłuższa pasująca: „Go 2” przed „Go”
        for b in brands:
            if (cat, b) in have and not (cat == "ev" and _charger_box(b, entities, used)):      # druga ładowarka tej samej marki to osobne urządzenie
                continue
            words = CATALOG[cat]["brands"][b][1]
            if b in pompy.MARKI:                              # po szablonie integracji; pompa bez czujnika mocy też jest w pełni dobra
                got = pompy.wykryj(b, entities, used | seen) if pompy.na_pewno(b, entities) else None
                if got:
                    seen |= set(got.values())
                    out.append({"kategoria": cat, "marka": b, "encje": {r: got[r] for r in CATALOG[cat]["roles"] if r in got}})
                continue
            if b == "ocpp":     # ładowarka OCPP: encje z tym samym początkiem nazwy co „…_power_active_import”
                pre = {e["id"].split(".", 1)[-1].split("power_active_import")[0] for e in entities if "power_active_import" in e["id"]}
                mine = [e for e in entities if any(p and e["id"].split(".", 1)[-1].startswith(p) for p in pre)]
            else:
                mine = entities if cat in USLUGI else [e for e in entities if any(w in _text(e) for w in words)] or (_charger_box(b, entities, used) if cat == "ev" else [])
                if cat == "ev" and mine and b in CHARGER_PLATFORM and (box := _charger_box(b, entities, used)):
                    ids = {e["id"] for e in box}
                    mine = [e for e in entities if e["id"] in ids]          # całe urządzenie, także encje bez nazwy marki
            if not mine:
                continue
            res = detect(cat, b, mine, used)
            first = next((v for v in res["encje"].values() if v), None) if cat in USLUGI else res["encje"].get(CATALOG[cat]["roles"][0])
            if not first or first in seen:
                continue
            seen.add(first)
            out.append({"kategoria": cat, "marka": b, "encje": {k: v for k, v in res["encje"].items() if v}})
    # drugi falownik z tej samej integracji co główny (ten sam falownik widziany przez inną integrację to nie drugi falownik)
    main = next((d for d in devices if d["kategoria"] == "falownik"), None)
    if main and (soc := (main.get("encje") or {}).get("bateria_procent")):
        from .inverters import find
        units = find(entities)
        mine = next((u for u in units if soc in u["ids"]), None)
        if mine and not mine["calosc"]:
            for u in _second_units(None, entities, used):
                if u["integracja"] == mine["integracja"] and u["id"] != mine["id"] and u["dziala"] and u["marka"] in CATALOG["falownik2"]["brands"]:
                    enc = {k: v for k, v in _detect_second(u["marka"], entities, used, u["id"], ())["encje"].items() if v}
                    if enc.get("moc_pv") or enc.get("bateria_procent"):
                        out.append({"kategoria": "falownik2", "marka": u["marka"], "nazwa": u.get("pelna"), "encje": enc})
    return out


# ----------------------------------------------------------------------------------------------
# Urządzenia rdzenia z konfiguracji + nadpisania z interfejsu
# ----------------------------------------------------------------------------------------------
def _guess_brand(category: str, ids: list[str]) -> str:
    ids = [i.lower() for i in ids if i]
    if category == "falownik" and (drv := guess(ids)):   # sterownik rozpoznany po wzorcach nazw encji
        return drv
    if category == "ev" and (drv := guess_ev(ids)):      # ładowarka przez OCPP (lokalnie)
        return drv
    text = " ".join(ids)
    for key, (_, words) in CATALOG[category]["brands"].items():
        if key in DRIVERS:                                   # sterownik tylko po wzorcach – nie po samym słowie „solis”
            continue
        if words and any(w in text for w in words):
            return key
    return "inny" if "inny" in CATALOG[category]["brands"] else next(iter(CATALOG[category]["brands"]))


def driver_for(entities: list[dict]) -> str:
    """Sterownik falownika pasujący do encji w HA (dla wykrywania bez wskazanej marki)."""
    from .inverters import find
    units = [u for u in find(entities) if u["dziala"]] or find(entities)
    if units:
        return units[0]["marka"]
    if any(e.get("platforma") for e in entities):            # rejestr jest i nie ma w nim znanego falownika – nie zgadujemy
        return "inny"
    return guess([e["id"].lower() for e in entities]) or "inny"


# Stawki wpisane fabrycznie w konfiguracji dodatku. To nie są ceny użytkownika, więc przewodnik i tak o nie pyta
EXAMPLE_RATES = [("00:30", "07:30", 15.0), ("07:30", "00:30", 30.0)]


def core_devices(cfg: LiveConfig, overrides: dict | None = None) -> list[dict]:
    suma = cfg.entities if getattr(cfg, "glowny", None) else None
    cfg = getattr(cfg, "glowny", None) or cfg              # karta głównego falownika: jego własne odczyty, nie sumy
    E = cfg.entities
    ov = (overrides or {}).get("rdzen", {})
    inv = {"bateria_procent": E.soc, "moc_pv": E.pv_power, "zuzycie_domu": E.load_power, **(E.inverter or {})}
    devs = [
        {"id": "falownik", "kategoria": "falownik", "rdzen": True, "encje": inv,
         "parametry": {"pojemnosc_baterii_kwh": cfg.battery_kwh, "moc_paneli_kwp": cfg.pv_kwp, "ryzyko": cfg.risk,
                       "min_bateria_proc": getattr(cfg, "battery_min_pct", 20.0),
                       "bateria_od": getattr(cfg, "battery_since", None),
                       "cena_baterii_gbp": getattr(cfg, "battery_price_gbp", None),
                       "cykle_baterii": getattr(cfg, "battery_cycles", None),
                       "moc_ladowania_w": getattr(cfg, "charge_w", None),
                       "moc_rozladowania_w": getattr(cfg, "discharge_w", None),
                       "limit_falownika_w": getattr(cfg, "inverter_ac_w", None),
                       "moc_z_sieci_w": getattr(cfg, "grid_charge_max_w", None),
                       "limit_eksportu_w": getattr(cfg, "export_limit_w", None)}},
        {"id": "pogoda", "kategoria": "pogoda", "rdzen": True,
         "encje": {"pogoda": E.weather, "temperatura_zewnetrzna": E.outdoor_temp, "solcast_dzis": E.solcast_today,
                   "solcast_jutro": E.solcast_tomorrow, "solcast_dzien_3": E.solcast_day3}, "parametry": {}},
        {"id": "olej", "kategoria": "olej", "rdzen": True, "encje": {"olej_litry": E.oil_litres},
         "parametry": {"cena_oleju_za_litr": cfg.oil_price_per_litre}},
        {"id": "taryfa", "kategoria": "taryfa", "rdzen": True, "encje": {},
         "parametry": {"taryfa": [{"od": r.start.strftime("%H:%M"), "do": r.end.strftime("%H:%M"), "pensy": r.pence}
                                  for r in cfg.tariff.import_rates],
                       "eksport_pensy": cfg.tariff.export_pence, "oplata_stala_pensy": cfg.standing_pence,
                       "waluta": getattr(cfg, "currency", "GBP"),
                       "zrodlo": getattr(cfg, "tariff_source", "custom"),
                       "octopus_import": getattr(cfg, "octopus_import_entity", None),
                       "octopus_eksport": getattr(cfg, "octopus_export_entity", None),
                       "cena_encja": getattr(cfg, "price_entity", None),
                       "doplata": getattr(cfg, "price_addon", 0.0) or 0.0, "prognoza_cen": bool(getattr(cfg, "price_forecast", False)),
                       "bezpiecznik_a": getattr(cfg, "main_fuse_a", 0) or 0,
                       "tanie_okno": [cfg.cheap_window[0].strftime("%H:%M"), cfg.cheap_window[1].strftime("%H:%M")]}},
    ]
    if suma:                                                # do sprawdzania bilansu: dom widziany jako całość
        devs[0]["razem"] = {**inv, "bateria_procent": suma.soc, "moc_pv": suma.pv_power, "zuzycie_domu": suma.load_power, **(suma.inverter or {})}
    for d in devs:
        o = ov.get(d["id"], {})
        d["marka"] = o.get("marka") or _guess_brand(d["kategoria"], list(d["encje"].values()))
        d["nazwa"] = o.get("nazwa") or None
        if d["id"] == "taryfa":                                # który gotowy plan wybrano (tylko do pokazania)
            d["parametry"]["plan"] = (o.get("parametry") or {}).get("plan")
            d["przyklad"] = not o and [(r["od"], r["do"], r["pensy"]) for r in d["parametry"]["taryfa"]] == EXAMPLE_RATES
    return devs


def all_devices(cfg: LiveConfig, overrides: dict | None, podwojne: bool = False) -> list[dict]:
    """Urządzenia domu. Ta sama ładowarka dodana przez OCPP i przez chmurę liczy się i jest sterowana raz (OCPP).
    podwojne=True (ekran Urządzenia): pokazujemy obie, a ta z chmury ma „dubel” = id tej z OCPP."""
    from .ladowarki import podwojne as dwa_razy
    core = core_devices(cfg, overrides)
    out = core + [dict(d, rdzen=False, **({"jak_glowny": d.get("marka") == core[0]["marka"]} if d.get("kategoria") == "falownik2" else {}))
                   for d in (overrides or {}).get("dodatkowe", [])]
    dub = dwa_razy(out)
    return [{**d, "dubel": dub[d["id"]]} if d["id"] in dub else d for d in out if podwojne or d["id"] not in dub] if dub else out


def _t(s: str) -> time:
    h, m = str(s).split(":")
    return time(int(h), int(m))


def apply_overrides(cfg: LiveConfig, overrides: dict | None) -> LiveConfig:
    """Konfiguracja dodatku + zmiany z interfejsu (zmiany wygrywają)."""
    ov = (overrides or {}).get("rdzen", {})
    if not ov and not any(d.get("kategoria") in ("prognoza_pv", "falownik2") for d in (overrides or {}).get("dodatkowe", [])):
        return cfg
    E = cfg.entities
    ent = dict(soc=E.soc, pv_power=E.pv_power, load_power=E.load_power, weather=E.weather, outdoor_temp=E.outdoor_temp,
               solcast_today=E.solcast_today, solcast_tomorrow=E.solcast_tomorrow, solcast_day3=E.solcast_day3,
               oil_litres=E.oil_litres,
               inverter=dict(E.inverter or {}))
    kw = {}
    if "falownik" in ov:
        e = ov["falownik"].get("encje", {})
        ent["soc"] = e.get("bateria_procent", ent["soc"])
        ent["pv_power"] = e.get("moc_pv", ent["pv_power"])
        ent["load_power"] = e.get("zuzycie_domu", ent["load_power"])
        for role in INV_ROLES[3:]:
            if role in e:
                if e[role]:
                    ent["inverter"][role] = e[role]
                else:
                    ent["inverter"].pop(role, None)
        if ov["falownik"].get("marka"):
            kw["inverter_brand"] = ov["falownik"]["marka"]
        p = ov["falownik"].get("parametry", {})
        if "pojemnosc_baterii_kwh" in p:
            kw["battery_kwh"] = float(p["pojemnosc_baterii_kwh"])
        if "bateria_od" in p:                         # puste = brak wymiany (np. cofnięte)
            kw["battery_since"] = p.get("bateria_od") or None
        if "moc_paneli_kwp" in p:
            kw["pv_kwp"] = float(p["moc_paneli_kwp"])
        if p.get("min_bateria_proc") is not None:
            kw["battery_min_pct"] = float(p["min_bateria_proc"])
        for k, f in (("cena_baterii_gbp", "battery_price_gbp"), ("cykle_baterii", "battery_cycles"),
                     ("moc_ladowania_w", "charge_w"), ("moc_rozladowania_w", "discharge_w"),
                     ("limit_falownika_w", "inverter_ac_w"), ("moc_z_sieci_w", "grid_charge_max_w"), ("limit_eksportu_w", "export_limit_w")):
            if k in p:                                # puste = wyłączone (koszt zużycia 0)
                kw[f] = float(p[k]) if p[k] not in (None, "") else None
        if p.get("ryzyko") in ("auto", "cautious", "balanced", "bold"):   # podejście do ryzyka z interfejsu
            kw["risk"] = str(p["ryzyko"])
    if "pogoda" in ov:
        e = ov["pogoda"].get("encje", {})
        for role, f in (("pogoda", "weather"), ("temperatura_zewnetrzna", "outdoor_temp"),
                        ("solcast_dzis", "solcast_today"), ("solcast_jutro", "solcast_tomorrow"), ("solcast_dzien_3", "solcast_day3")):
            if role in e:
                ent[f] = e[role] or (None if f != "weather" else ent[f])
    if "olej" in ov:
        e = ov["olej"].get("encje", {})
        if "olej_litry" in e:
            ent["oil_litres"] = e["olej_litry"] or None
        p = ov["olej"].get("parametry", {})
        if "cena_oleju_za_litr" in p:
            kw["oil_price_per_litre"] = float(p["cena_oleju_za_litr"])
    if "taryfa" in ov:
        p = ov["taryfa"].get("parametry", {})
        if p.get("taryfa"):
            rates = tuple(rate_from_row(r, _t) for r in p["taryfa"])
            kw["tariff"] = Tariff(rates, float(p.get("eksport_pensy", cfg.tariff.export_pence)))
        if p.get("oplata_stala_pensy") is not None:
            kw["standing_pence"] = float(p["oplata_stala_pensy"])
        if p.get("waluta"):
            kw["currency"] = str(p["waluta"])
        if p.get("zrodlo"):
            kw["tariff_source"] = str(p["zrodlo"])
        if "octopus_import" in p:
            kw["octopus_import_entity"] = p["octopus_import"] or None
        if "octopus_eksport" in p:
            kw["octopus_export_entity"] = p["octopus_eksport"] or None
        if "cena_encja" in p:
            kw["price_entity"] = p["cena_encja"] or None
        if "doplata" in p:
            kw["price_addon"] = float(p["doplata"] or 0)
        if "prognoza_cen" in p:
            kw["price_forecast"] = bool(p["prognoza_cen"])
        if p.get("bezpiecznik_a") is not None:
            kw["main_fuse_a"] = float(p["bezpiecznik_a"])
        cw = p.get("tanie_okno")
        seasonal = any(r.get("miesiace") for r in p.get("taryfa") or [])
        if (not cw or cw[0] == cw[1] or seasonal) and p.get("taryfa"):  # brak / 00:00–00:00 / taryfa sezonowa → z najtańszej stawki
            cw = cheap_window_from(p["taryfa"]) or cw
        if cw:
            kw["cheap_window"] = (_t(cw[0]), _t(cw[1]))
    ent["pv_sources"] = tuple({"id": d["id"], "nazwa": {"pl": d["nazwa"], "en": d["nazwa"]} if d.get("nazwa") else None,
                               "dzis": d["encje"].get("pv_dzis"), "jutro": d["encje"].get("pv_jutro"),
                               "dzien_3": d["encje"].get("pv_dzien_3")}
                              for d in (overrides or {}).get("dodatkowe", []) if d.get("kategoria") == "prognoza_pv")
    from .falowniki import razem
    return razem(replace(cfg, entities=Entities(**ent), **kw), (overrides or {}).get("dodatkowe", []))


# ----------------------------------------------------------------------------------------------
# Walidacja i zapis zmian z interfejsu
# ----------------------------------------------------------------------------------------------
class DeviceError(ValueError):
    def __init__(self, pl: str, en: str):
        super().__init__(pl)
        self.msg = {"pl": pl, "en": en}


def _check_time(s) -> str:
    if not isinstance(s, str) or not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", s):
        raise DeviceError(f"Zła godzina: {s} (format GG:MM)", f"Bad time: {s} (format HH:MM)")
    return s


def validate(dev: dict, known_entities: set[str] | None, taken: set[str] = frozenset()) -> dict:
    cat = dev.get("kategoria")
    if cat not in CATALOG:
        raise DeviceError("Nieznana kategoria urządzenia", "Unknown device category")
    c = CATALOG[cat]
    if cat == "obwody":                                        # lista obwodów zamiast odczytów o stałych rolach
        from .obwody import validate as rows
        return {"id": str(dev.get("id") or ""), "kategoria": cat, "marka": "auto", "nazwa": str(dev.get("nazwa") or "").strip()[:60] or None,
                "encje": {}, "parametry": rows(dev.get("parametry"), known_entities, taken)}
    brand = dev.get("marka") if dev.get("marka") in c["brands"] else next(iter(c["brands"]))
    ents = {}
    for role, eid in (dev.get("encje") or {}).items():
        if role not in c["roles"]:
            continue
        eid = (eid or "").strip()
        if not eid:
            ents[role] = None
            continue
        if not ENTITY_RE.match(eid):
            raise DeviceError(f"Zła nazwa encji: {eid}", f"Bad entity id: {eid}")
        if eid.split(".")[0] not in ROLES[role]["domains"]:
            raise DeviceError(f"{eid}: zły typ encji dla „{ROLES[role]['label']['pl']}”",
                              f"{eid}: wrong entity type for “{ROLES[role]['label']['en']}”")
        if known_entities is not None and eid not in known_entities:
            raise DeviceError(f"Nie ma takiej encji w Home Assistant: {eid}", f"No such entity in Home Assistant: {eid}")
        ents[role] = eid
    for role in c["roles"]:
        if cat == "pompa_ciepla":                              # wiele integracji (np. MELCloud) nie podaje mocy: wystarczy dowolny odczyt
            if not any(ents.values()):
                raise DeviceError("Wybierz przynajmniej jeden odczyt pompy", "Choose at least one reading of the pump")
            continue
        if cat != "falownik2" and ROLES[role]["required"] and not ents.get(role) and (c["core"] or role == c["roles"][0]):
            raise DeviceError(f"Wybierz encję: {ROLES[role]['label']['pl']}", f"Choose an entity: {ROLES[role]['label']['en']}")
    if cat == "falownik2":
        if not ents.get("moc_pv") and not ents.get("bateria_procent"):
            raise DeviceError("Wybierz moc paneli albo poziom baterii drugiego falownika.", "Choose the second inverter's solar power or battery level.")
        if ents.get("bateria_procent") and not _num((dev.get("parametry") or {}).get("pojemnosc_baterii_kwh")):
            raise DeviceError("Wpisz pojemność baterii drugiego falownika (kWh).", "Enter the second inverter's battery capacity (kWh).")
    params = {}
    for k, (lo, hi) in CORE_PARAMS.get(cat, {}).items():
        if k in (dev.get("parametry") or {}):
            if dev["parametry"][k] in (None, "") and k in OPTIONAL_PARAMS:
                params[k] = None                      # pole opcjonalne zostawione puste
                continue
            try:
                v = float(dev["parametry"][k])
            except (TypeError, ValueError):
                raise DeviceError(f"Zła liczba: {k}", f"Bad number: {k}") from None
            if not lo <= v <= hi:
                raise DeviceError(f"{k}: wartość poza zakresem {lo}–{hi}", f"{k}: value out of range {lo}–{hi}")
            params[k] = v
    if cat == "falownik" and (dev.get("parametry") or {}).get("ryzyko") in ("auto", "cautious", "balanced", "bold"):
        params["ryzyko"] = dev["parametry"]["ryzyko"]   # enum – nie liczba, więc poza pętlą CORE_PARAMS
    if cat == "taryfa":
        p = dev.get("parametry") or {}
        src = str(p.get("zrodlo") or "custom")
        octo_imp = (p.get("octopus_import") or None) if src == "octopus" else None
        octo_exp = (p.get("octopus_eksport") or None) if src == "octopus" else None
        if src not in ("custom", "octopus", "encja", "plan"):
            src = "custom"
        price_ent = (str(p.get("cena_encja") or "") or None) if src in ("encja", "plan") else None
        if price_ent and not re.fullmatch(r"(sensor|event)\.[a-z0-9_]+", price_ent):
            raise DeviceError("Zła encja cen", "Bad price entity")
        try:
            addon = float(p.get("doplata") or 0)
        except (TypeError, ValueError):
            raise DeviceError("Zła dopłata", "Bad surcharge") from None
        if not -100 <= addon <= 500:
            raise DeviceError("Dopłata poza zakresem −100–500", "Surcharge out of range −100–500")
        rates = []
        for r in p.get("taryfa", []):
            try:
                price = float(r.get("pensy"))
            except (TypeError, ValueError):
                raise DeviceError(f"Wpisz cenę dla {r.get('od')}–{r.get('do')}", f"Enter the price for {r.get('od')}–{r.get('do')}") from None
            row = {"od": _check_time(r.get("od")), "do": _check_time(r.get("do")), "pensy": price}
            if r.get("dni") in ("work", "off"):                 # tylko dni robocze / tylko weekendy i święta
                row["dni"] = r["dni"]
            try:
                mon = sorted({int(x) for x in (r.get("miesiace") or [])})
            except (TypeError, ValueError):
                raise DeviceError("Złe miesiące w taryfie", "Bad months in the tariff") from None
            if any(not 1 <= x <= 12 for x in mon):
                raise DeviceError("Złe miesiące w taryfie", "Bad months in the tariff")
            if mon and len(mon) < 12:                           # np. lato kwiecień–wrzesień w G13
                row["miesiace"] = mon
            rates.append(row)
        # Octopus (Agile): ceny bierzemy z integracji, więc wpisane stawki nie są wymagane (służą tylko jako zapas).
        if src in ("encja", "plan") and not price_ent:
            raise DeviceError("Wybierz encję z cenami prądu", "Pick the electricity price entity")
        if not rates and src not in ("octopus", "encja"):
            raise DeviceError("Dodaj co najmniej jedną stawkę", "Add at least one rate")
        if src == "octopus" and not octo_imp:
            raise DeviceError("Wybierz encję cen Octopus (…current_day_rates)", "Pick the Octopus rates entity (…current_day_rates)")
        if any(not 0 <= r["pensy"] <= 200 for r in rates):
            raise DeviceError("Cena poza zakresem 0–200 p", "Price out of range 0–200 p")
        if rates:                                               # przy wpisanych stawkach wymagamy pełnej doby
            tar = Tariff(tuple(rate_from_row(r, _t) for r in rates), 0)
            mnames = ("", "sty", "lut", "mar", "kwi", "maj", "cze", "lip", "sie", "wrz", "paź", "lis", "gru")
            for mo in range(1, 13):                             # każda półgodzina doby, w każdym miesiącu,
                for off in (False, True):                       # w dzień roboczy i w weekend musi mieć cenę
                    for h in range(48):
                        tt = time(h // 2, 30 * (h % 2))
                        if any(r.applies(datetime(2026, mo, 1, tt.hour, tt.minute), off) for r in tar.import_rates):
                            continue
                        kiedy = ("weekend, " if off else "dzień roboczy, ") + mnames[mo] if any(
                            r.days != "all" or r.months for r in tar.import_rates) else ""
                        raise DeviceError(f"Brak ceny o {tt:%H:%M}{' (' + kiedy + ')' if kiedy else ''} – stawki muszą pokryć całą dobę",
                                          f"No price at {tt:%H:%M}{' (' + ('weekend' if off else 'weekday') + ', month ' + str(mo) + ')' if kiedy else ''} – rates must cover the whole day")
        cw = [_check_time(x) for x in (p.get("tanie_okno") or ["00:00", "00:00"])]
        if cw[0] == cw[1]:                       # nie ustawione → wykryj z taryfy (najtańsza stawka)
            cw = cheap_window_from(rates) or cw
        st = float(p.get("oplata_stala_pensy") or 0)
        if not 0 <= st <= 300:
            raise DeviceError("Opłata stała poza zakresem 0–300 p", "Standing charge out of range 0–300 p")
        fuse = float(p.get("bezpiecznik_a") or 0)
        if fuse and not 16 <= fuse <= 200:
            raise DeviceError("Bezpiecznik główny poza zakresem 16–200 A", "Main fuse out of range 16–200 A")
        cur = str(p.get("waluta") or "GBP")
        if cur not in CURRENCIES:
            cur = "GBP"
        plan = str(p.get("plan") or "")                         # gotowa taryfa wybrana w formularzu (np. „pl:g13”)
        plan = plan if re.fullmatch(r"(uk|pl):[a-z0-9_]{1,20}", plan) else None
        params = {"taryfa": rates, "eksport_pensy": float(p.get("eksport_pensy", 0)), "tanie_okno": cw,
                  "oplata_stala_pensy": st, "waluta": cur, "bezpiecznik_a": fuse,
                  "zrodlo": src, "octopus_import": octo_imp, "octopus_eksport": octo_exp, "plan": plan,
                  "cena_encja": price_ent, "doplata": addon if src == "encja" else 0.0, "prognoza_cen": bool(p.get("prognoza_cen")) and src in ("octopus", "encja")}
    if cat == "dostawca":                        # samo dodanie nic nie włącza po cichu: przełączniki są w formularzu
        q = dev.get("parametry") or {}
        params.update(okna=bool(q.get("okna", True)), sesje=bool(q.get("sesje", True)), gora_zapisany=bool(q.get("gora_zapisany")), dolacz=bool(q.get("dolacz")))
    if cat == "wezwania":                        # domyślnie nic nie robi: kto oddaje prąd, wybiera użytkownik
        from .wezwania import KTO, POZIOM, STAWKA_P
        kto = (dev.get("parametry") or {}).get("kto")
        params["kto"] = kto if kto in KTO else "wyl"
        params["wezwanie_min"], params["wezwanie_stawka"] = params.get("wezwanie_min") or POZIOM, params.get("wezwanie_stawka") or STAWKA_P
    if cat == "ostrzezenia":
        q = dev.get("parametry") or {}
        params["prog"] = int(q.get("prog")) if str(q.get("prog")) in ("2", "3", "4") else 3
        params["zapas_proc"] = params.get("zapas_proc") or 80.0
    if cat == "ev":                              # optymalizator auta: nadwyżka słońca (tak/nie) i godzina wyjazdu
        q = dev.get("parametry") or {}
        params["slonce"] = bool(q.get("slonce"))
        params["drozej"] = bool(q.get("drozej"))
        w = (q.get("wyjazd") or "").strip()
        if w:
            try:
                hh, mm = (int(x) for x in w.split(":")[:2])
                if not (0 <= hh <= 23 and 0 <= mm <= 59):
                    raise ValueError
                params["wyjazd"] = f"{hh:02d}:{mm:02d}"
            except (ValueError, IndexError):
                raise DeviceError(f"Zła godzina wyjazdu: {w}", f"Bad departure time: {w}") from None
        else:
            params["wyjazd"] = None
    if cat == "falownik":                        # data wymiany / rozbudowy baterii (pomiary pojemności od nowa)
        bo = (dev.get("parametry") or {}).get("bateria_od")
        if bo:
            try:
                params["bateria_od"] = date.fromisoformat(str(bo)[:10]).isoformat()
            except ValueError:
                raise DeviceError("Zła data wymiany baterii", "Bad battery change date") from None
    name = str(dev.get("nazwa") or "").strip()[:60] or None
    return {"id": dev.get("id"), "kategoria": cat, "marka": brand, "nazwa": name, "encje": ents, "parametry": params}


def cheap_window_from(rates: list[dict], today: date | None = None) -> list[str] | None:
    """Tanie okno = najtańsza stawka taryfy (sąsiednie wiersze z tą samą ceną są łączone,
    np. 00:00–01:00 i 01:00–05:00 → 00:00–05:00). Przy taryfie płaskiej – None.
    Liczymy z dni roboczych bieżącego sezonu (G13: zimą 21–7, latem 22–7); weekendowe „cała doba” pomijamy."""
    m = (today or date.today()).month
    rates = [r for r in rates if r.get("dni", "all") != "off" and (not r.get("miesiace") or m in r["miesiace"])]
    prices = [float(r["pensy"]) for r in rates]
    if not prices or max(prices) - min(prices) < 0.01:
        return None
    low = sorted((r for r in rates if abs(float(r["pensy"]) - min(prices)) < 0.01), key=lambda r: r["od"])
    best, best_len = None, -1
    for first in low:                                # każdy ciąg sąsiednich tanich wierszy; wygrywa najdłuższy
        od, do = first["od"], first["do"]
        changed = True
        while changed:                               # dołączaj sąsiadów (także przez północ)
            changed = False
            for r in low:
                if r["od"] == do and r["do"] != od:
                    do, changed = r["do"], True
                elif r["do"] == od and r["od"] != do:
                    od, changed = r["od"], True
        mins = lambda x: int(x[:2]) * 60 + int(x[3:])  # noqa: E731
        span = (mins(do) - mins(od)) % 1440 or 1440
        if span > best_len:
            best, best_len = [od, do], span
    return best


def save_device(overrides: dict, dev: dict, known_entities: set[str] | None, core: list[dict] = ()) -> tuple[dict, bool]:
    """Zwraca (nowe nadpisania, czy zmienił się rdzeń → przeliczyć plan). core: urządzenia rdzenia (ich encje nie mogą być obwodami)."""
    others = [d for d in [*core, *overrides.get("dodatkowe", [])] if d.get("kategoria") != "obwody"]
    v = validate(dev, known_entities, {e for d in others for e in (d.get("encje") or {}).values() if e})
    if v["kategoria"] == "obwody" and not v["id"]:             # jedna lista obwodów w domu: ponowne dodanie zmienia tę samą
        v["id"] = next((d["id"] for d in overrides.get("dodatkowe", []) if d["kategoria"] == "obwody"), "")
    ov = {"rdzen": dict(overrides.get("rdzen", {})), "dodatkowe": list(overrides.get("dodatkowe", []))}
    if overrides.get("auto"):
        ov["auto"] = list(overrides["auto"])                 # role już raz podłączone automatycznie
    if CATALOG[v["kategoria"]]["core"]:
        ov["rdzen"][v["kategoria"]] = {"marka": v["marka"], "nazwa": v["nazwa"], "encje": v["encje"], "parametry": v["parametry"]}
        return ov, True
    if not v["id"]:
        v["id"] = uuid.uuid4().hex[:10]
        ov["dodatkowe"].append(v)
    else:
        ov["dodatkowe"] = [v if d["id"] == v["id"] else d for d in ov["dodatkowe"]]
        if not any(d["id"] == v["id"] for d in ov["dodatkowe"]):
            raise DeviceError("Nie znaleziono urządzenia", "Device not found")
    return ov, CATALOG[v["kategoria"]]["planned"]          # źródło prognozy → przelicz plan od razu


def save_inverter_power(overrides: dict, params: dict) -> dict:
    """Karta szybkości baterii: zapisz TYLKO „ile falownik oddaje” i „ile ładuje z sieci” – reszta ustawień bez zmian."""
    new = {}
    for k in ("limit_falownika_w", "moc_z_sieci_w"):
        if k not in (params or {}):
            continue
        lo, hi = CORE_PARAMS["falownik"][k]
        if params[k] in (None, ""):
            new[k] = None
            continue
        try:
            v = float(params[k])
        except (TypeError, ValueError):
            v = -1.0
        if not lo <= v <= hi:
            raise DeviceError(f"Podaj moc od {lo} do {hi} W.", f"Enter a power from {lo} to {hi} W.")
        new[k] = v
    if not new:
        raise DeviceError("Nic do zapisania.", "Nothing to save.")
    ov = json.loads(json.dumps(overrides or {}))
    core = ov.setdefault("rdzen", {}).setdefault("falownik", {})
    core.setdefault("encje", {})
    core["parametry"] = {**(core.get("parametry") or {}), **new}
    ov.setdefault("dodatkowe", [])
    return ov


SOLAR_KEPT = "prognoza_slonca"      # znacznik w „auto”: przejście na prognozę tylko z Urządzeń już zrobione


def keep_solar(cfg: LiveConfig, overrides: dict, client, archive: dict, today) -> tuple[dict | None, list[str]]:
    """Starsze wersje same znajdowały Solcast w HA, gdy nie było go w Urządzeniach. Teraz liczy się tylko to, co jest
    w Urządzeniach, więc JEDEN raz wpisujemy tam Solcast, z którego plan naprawdę korzystał (jest w zapisie prognoz).
    Nowa instalacja nic takiego nie dostaje. → (nowe nadpisania albo None, dodane encje)."""
    from . import pvsources as PV
    if SOLAR_KEPT in (overrides.get("auto") or []):
        return None, []
    ov = {**overrides, "rdzen": dict(overrides.get("rdzen") or {}), "auto": sorted({*(overrides.get("auto") or []), SOLAR_KEPT})}
    if not any("glowna" in (f.get("zrodla") or {}) for f in archive.values()):
        return ov, []
    states = client.states()
    E = cfg.entities
    if any(e and e in states for e in (E.solcast_today, E.solcast_tomorrow, E.solcast_day3)):
        return ov, []
    found = PV.by_offset(PV.discover_solcast(states), today)
    if not found[0] and not found[1]:
        return None, []                                  # HA jeszcze startuje? – sprawdzimy przy kolejnym przeliczeniu
    wx = next(d for d in core_devices(cfg, overrides) if d["id"] == "pogoda")
    cur = dict(ov["rdzen"].get("pogoda") or {})
    enc = {**wx["encje"], **(cur.get("encje") or {}), **{r: found[i] for i, r in enumerate(("solcast_dzis", "solcast_jutro", "solcast_dzien_3"))}}
    ov["rdzen"]["pogoda"] = {**cur, "marka": "solcast", "nazwa": cur.get("nazwa"), "encje": enc, "parametry": cur.get("parametry") or {}}
    return ov, [e for e in found.values() if e]


def involvement(dev: dict, control: dict) -> str:
    """Co eManager NAPRAWDĘ robi z urządzeniem (napis na karcie):
      steruje – sterowanie włączone; proba – tylko dziennik; moze – potrafi, ale wyłączone;
      plan – używane w planie; podglad – same odczyty."""
    from .drivers import can_write
    from .eddi import eddi_device
    from .ev import ev_device
    kat, mode, on = dev.get("kategoria"), control.get("tryb"), control.get("urzadzenia") or {}
    able = (can_write(dev.get("marka")) and bool((dev.get("encje") or {}).get("bateria_procent")) if kat == "falownik"
            else ev_device([dev]) is not None if kat == "ev" else eddi_device([dev]) is not None if kat == "ciepla_woda" else False)
    if kat == "pompa_ciepla":                                  # pompa ma własny tryb (pompa_ster.py)
        from .pompa_ster import normal, pump_device
        pump = normal(control.get("pompa"))["tryb"]
        if pump_device([dev]):
            return "steruje" if pump == "reczny" or pump == "inteligentny" and mode == "sterowanie" else "proba" if pump == "inteligentny" and mode == "proba" else "moze"
    if kat == "falownik2":                                     # naśladuje główny falownik (falowniki.py)
        from .falowniki import nasladuje
        able, kat = nasladuje(dev.get("marka"), dev) and bool(dev.get("jak_glowny", True)), "falownik"
    if able and on.get(kat) and mode in ("sterowanie", "proba"):
        return "steruje" if mode == "sterowanie" else "proba"
    if kat == "obwody":
        return "plan"
    if CATALOG[kat]["core"] or CATALOG[kat]["planned"]:
        used = kat == "taryfa" or any((dev.get("encje") or {}).values())
        return "plan" if used else "brak"                      # np. dom bez oleju: karta nie udaje, że coś planuje
    return "moze" if able else "podglad"


def remove_device(overrides: dict, dev_id: str) -> dict:
    ov = {"rdzen": dict(overrides.get("rdzen", {})), "dodatkowe": [d for d in overrides.get("dodatkowe", []) if d["id"] != dev_id]}
    if dev_id == "falownik":
        # falownik jest w rdzeniu: odłączamy go (marka, nazwa, wszystkie odczyty), parametry baterii i paneli zostają.
        # Plan czeka wtedy na nowy falownik („połącz falownik i baterię w Urządzeniach”).
        old = dict(ov["rdzen"].get("falownik") or {})
        ov["rdzen"]["falownik"] = {"marka": None, "nazwa": None, "encje": {r: None for r in CATALOG["falownik"]["roles"]},
                                   "parametry": dict(old.get("parametry") or {})}
    if overrides.get("auto"):
        ov["auto"] = list(overrides["auto"])
    return ov


def _drv_missing(brand: str, role: str) -> bool:
    """Odczyt, którego ta integracja nie ma (np. pola GivTCP przy Solisie) – formularz go nie pokazuje."""
    from .drivers import missing
    return missing(brand, role)


def catalog_for_ui() -> dict:
    from .falowniki import PROGRAMY
    return {"kategorie": {k: {kk: vv for kk, vv in c.items() if kk != "brands"} | {"marki": {b: n for b, (n, _) in c["brands"].items()}}
                          for k, c in CATALOG.items()},
            # podpowiedź o znakach mocy dla sterowników falownika (pokazywana pod wyborem marki)
            "znaki": {k: v["znaki"] for k, v in DRIVERS.items() if v.get("znaki")} | {k: pompy.opis(k) for k in pompy.MARKI},
            # odczyty, których integracja danej marki w ogóle nie ma – formularz ich nie pokazuje
            "trzeba": TRZEBA,
            "programy2": list(PROGRAMY),                       # te marki drugi falownik też naśladuje (falowniki.py)
            "pola": [b for b in CATALOG["falownik"]["brands"] if can_write(b) and controller(b) is None and b not in ("inny", "obcy")],
            "brak": {k: [r for r in ROLES if _drv_missing(k, r)] for k in DRIVERS if any(_drv_missing(k, r) for r in ROLES)},
            "odczyty": {k: {"label": r["label"], "help": r["help"], "required": r["required"], "domains": r["domains"], "units": r["units"]}
                        for k, r in ROLES.items()},
            "parametry": {k: {p: list(rng) for p, rng in v.items()} for k, v in CORE_PARAMS.items()}}
