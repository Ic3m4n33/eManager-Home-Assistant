"""Two languages: Polish (pl) and English (en). Every user-facing text lives here.

Usage:  t("forecast", lang, load=12.3, pv=4.0)   or   name("plan_cautious", lang)
"""
from __future__ import annotations

LANGS = ("pl", "en")
DEFAULT_LANG = "pl"

TEXT: dict[str, dict[str, str]] = {
    # ---- forecast kinds (nazwy prognoz w czujniku HA)
    "fc.load": {"en": "house load", "pl": "zużycie domu"},
    "fc.solar": {"en": "solar production", "pl": "produkcja PV"},
    "fc.oil": {"en": "heating oil", "pl": "olej opałowy"},
    # ---- uwagi z przebiegu (warnings) ----
    "w.recorder_short": {"pl": "eManager zbiera własną historię: {avail} z {days} dni – prognozy będą się poprawiać same, nic nie trzeba ustawiać",
                         "en": "eManager is building its own history: {avail} of {days} days – forecasts will improve by themselves, nothing to set up"},
    "w.gaps": {"pl": "Dużo braków w historii zużycia ({gaps} półgodzin) – prognoza mniej dokładna",
               "en": "Many gaps in the usage history ({gaps} half-hours) – forecast less accurate"},
    "w.obwody": {"pl": "Nie udało się pobrać pomiarów obwodów domu ({e}) – plan liczy tym razem bez nich",
                 "en": "Couldn't read the home circuits ({e}) – this time the plan is worked out without them"},
    "w.no_temp": {"pl": "Brak czujnika temperatury zewnętrznej – model zużycia nie uwzględni pogody wstecz",
                  "en": "No outdoor temperature sensor – the usage model can't account for past weather"},
    "w.cloud_hist": {"pl": "Historia zachmurzenia: {have} z {need} dni – korekta PV włączy się sama, gdy HA zbierze dane (błąd PV na razie zawyżony)",
                     "en": "Cloud history: {have} of {need} days – the solar correction switches on by itself once HA has the data (solar error overstated for now)"},
    "w.learn_lost": {"pl": "Plik z minionymi dniami, z których eManager się uczy, był uszkodzony. Nauka zaczyna od dni, które ma jeszcze Home Assistant; do tego czasu plan bierze prognozy bez poprawek. Nic nie trzeba robić.",
                     "en": "The file with the past days eManager learns from was damaged. Learning starts again from the days Home Assistant still has; until then the plan uses the forecasts uncorrected. There is nothing you need to do."},
    "w.solcast_missing": {"pl": "Nie ma encji prognozy słońca {entity} – wybierz właściwą w Urządzenia → Pogoda i prognoza słońca",
                          "en": "Solar forecast entity {entity} not found – pick the right one in Devices → Weather and solar forecast"},
    "w.no_solcast": {"pl": "Nie dodano prognozy słońca, więc liczę ją z zachmurzenia – mniej dokładnie. Dodaj w Urządzeniach np. Open-Meteo Solar Forecast (za darmo, bez klucza)",
                     "en": "No solar forecast added, so I work it out from cloud cover – less accurate. Add one in Devices, for example Open-Meteo Solar Forecast (free, no key)"},
    "w.no_solar_data": {"pl": "Prognoza słońca z Urządzeń nie podaje danych na najbliższą dobę – plan liczy te godziny bez słońca",
                        "en": "The solar forecast from Devices has no data for the next 24 hours – the plan counts those hours without sun"},
    # ---- błędy przebiegu ----
    "e.min_days_cfg": {"pl": "dni_historii musi wynosić co najmniej {need} (7 dni testu prognoz + 7 dni wcześniejszych)",
                       "en": "history days must be at least {need} (7 days of forecast testing + 7 days before them)"},
    "a.discharge_on_charge": {"pl": "Bateria się rozładowuje, choć plan zakłada ładowanie z sieci",
                              "en": "The battery is discharging although the plan says charge from the grid"},
    "a.discharge_on_hold": {"pl": "Bateria się rozładowuje, choć miała być wstrzymana (oszczędzana na droższe godziny)",
                            "en": "The battery is discharging although it should be on hold (saved for pricier hours)"},
    "a.grid_charge_unplanned": {"pl": "Bateria ładuje się z sieci poza planem",
                                "en": "The battery is charging from the grid outside the plan"},
    "su.falownik": {"pl": "falownik i bateria", "en": "inverter and battery"},
    "su.pogoda": {"pl": "pogoda", "en": "weather"},
    "su.taryfa": {"pl": "taryfa prądu", "en": "electricity tariff"},
    "e.setup": {"pl": "Do pierwszego planu brakuje: {missing} – połącz je w zakładce Urządzenia.",
                "en": "Still needed for the first plan: {missing} – connect them on the Devices tab."},
    "e.history_short": {"pl": "eManager zbiera historię zużycia: {avail} z {need} potrzebnych dni. Plan pojawi się sam – nic nie trzeba ustawiać.",
                        "en": "eManager is collecting usage history: {avail} of the {need} days it needs. The plan will appear by itself – nothing to set up."},
    "e.no_prices": {"pl": "Integracja z cenami prądu nie podaje cen i nie ma zapisanych wcześniejszych. Sprawdź ją w Home Assistant albo wpisz stawki w Urządzenia → Taryfa",
                    "en": "The electricity price integration gives no prices and none were saved earlier. Check it in Home Assistant or enter your rates in Devices → Tariff"},
    "w.no_prices": {"pl": "Integracja z cenami prądu nie podaje cen. Plan liczy z cen pobranych wcześniej, a dalej ze stawek wpisanych w Urządzenia → Taryfa. Sprawdź tę integrację w Home Assistant",
                    "en": "The electricity price integration gives no prices. The plan uses the prices fetched earlier, then the rates entered in Devices → Tariff. Check that integration in Home Assistant"},
    "w.no_prices_avg": {"pl": "Integracja z cenami prądu nie podaje cen. Plan liczy z cen pobranych wcześniej, a dalej ze średniej z ostatnich dni, i po takiej średniej nie sprzedaje prądu z baterii. Sprawdź tę integrację w Home Assistant",
                        "en": "The electricity price integration gives no prices. The plan uses the prices fetched earlier, then the average of recent days, and does not sell battery power on that average. Check that integration in Home Assistant"},
    "e.no_soc": {"pl": "Brak odczytu poziomu baterii z {entity}", "en": "No battery level reading from {entity}"},
    # ---- zmiany w falowniku (tryb doradcy: tylko opis) ----
    "chg.tou_current": {"pl": "Prąd ładowania TOU", "en": "TOU charge current"},
    "chg.window": {"pl": "Okno ładowania", "en": "Charge window"},
    "chg.tou_zero": {"pl": "Prąd ładowania TOU (bez ładowania z sieci)", "en": "TOU charge current (no grid charging)"},
    "chg.hold": {"pl": "Maks. prąd rozładowania (wstrzymanie baterii)", "en": "Max discharge current (battery hold)"},
    "chg.export": {"pl": "Okno i prąd rozładowania (eksport)", "en": "Discharge window and current (export)"},
    "chg.discharge_restore": {"pl": "Maks. prąd rozładowania (przywrócenie)", "en": "Max discharge current (restore)"},
    # ---- zapisy pominięte, bo nic by nie zmieniły ----
    "skip.full": {"pl": "Bateria pełna – falownik sam przestaje ładować, zmiana prądu ładowania byłaby zbędnym zapisem",
                  "en": "Battery full – the inverter stops charging by itself, changing the charge current would be a pointless write"},
    "skip.pause_in_window": {"pl": "Plan i tak dokończy ładowanie w tym samym tanim oknie – przerwa (0 A teraz, pełny prąd później) nic by nie dała, a kosztowałaby 2 zapisy",
                             "en": "The plan finishes charging in the same cheap window anyway – pausing (0 A now, full current later) would gain nothing and cost 2 writes"},
    "skip.hold_in_window": {"pl": "W oknie ładowania TOU falownik i tak nie rozładowuje baterii – zmiana prądu rozładowania byłaby zbędnym zapisem",
                            "en": "In the TOU charge window the inverter doesn't discharge anyway – changing the discharge current would be a pointless write"},
    "skip.same": {"pl": "Ustawienie już ma właściwą wartość – bez zapisu", "en": "The setting already has the right value – no write"},
    # ---- metody prognoz ----
    "m.load_ml": {"pl": "ML (pogoda, pora dnia)", "en": "ML (weather, time of day)"},
    "m.load_avg": {"pl": "średnia z ostatnich dni", "en": "average of recent days"},
    "m.solar_solcast": {"pl": "Solcast", "en": "Solcast"},
    "m.solar_solcast_ml": {"pl": "Solcast + korekta ML", "en": "Solcast + ML correction"},
    "m.solar_none": {"pl": "brak danych z prognozy słońca", "en": "no data from the solar forecast"},
    "m.solar_cloud": {"pl": "zachmurzenie z prognozy pogody", "en": "cloud cover from the weather forecast"},
    "m.solar_cloud_ml": {"pl": "zachmurzenie z prognozy pogody + korekta ML", "en": "cloud cover from the weather forecast + ML correction"},
    "m.oil_dd": {"pl": "model stopniodni", "en": "degree-day model"},
    "m.oil_avg": {"pl": "średnia dzienna", "en": "daily average"},
    "m.oil_none": {"pl": "brak czujnika / za mało danych", "en": "no sensor / not enough data"},
    # ---- następna różnica względem obecnych ustawień ----
    "nc.today": {"pl": "dziś o {t}", "en": "today at {t}"},
    "nc.tomorrow": {"pl": "jutro o {t}", "en": "tomorrow at {t}"},
    "nc.after": {"pl": "pojutrze o {t}", "en": "in 2 days at {t}"},
    "nc.state": {"pl": "{when}: {plan} zamiast {cur} (bateria {px}% zamiast {py}%)",
                 "en": "{when}: {plan} instead of {cur} (battery {px}% instead of {py}%)"},
    "nc.soc": {"pl": "{when}: {plan} – bateria {px}% zamiast {py}%", "en": "{when}: {plan} – battery {px}% instead of {py}%"},
    # ---- battery states
    "state.normal": {"en": "normal", "pl": "normalnie"},
    "state.charge": {"en": "charge", "pl": "ładowanie"},
    "state.hold": {"en": "hold", "pl": "wstrzymanie"},
    "state.export": {"en": "export", "pl": "eksport"},
    "state.off": {"en": "off", "pl": "wyłączona"},
    "state.fixed": {"en": "fixed", "pl": "stałe"},
    # ---- strategies (candidates)
    "cand.plan_expected": {"en": "Plan for the expected day", "pl": "Plan na typowy dzień"},
    "cand.plan_cautious": {"en": "Cautious plan (dull, busy day)",
                           "pl": "Plan ostrożny (pochmurno, większe zużycie)"},
    "cand.plan_bold": {"en": "Bold plan (sunny, quiet day)",
                       "pl": "Plan odważny (słonecznie, mniejsze zużycie)"},
    "cand.current_settings": {"en": "Keep current settings", "pl": "Obecne ustawienia"},
    "cand.no_grid_charge": {"en": "No grid charging", "pl": "Bez ładowania z sieci"},
    "cand.plan_early": {"en": "Use the battery earlier", "pl": "Wcześniej z baterii"},
    "cand.plan_room": {"en": "Leave room for the sun", "pl": "Miejsce na słońce"},
    "cand.plan_robust": {"en": "Plan for every weather", "pl": "Plan na każdą pogodę"},
    # ---- scenarios
    "scen.expected": {"en": "typical", "pl": "typowy"},
    "scen.dull": {"en": "dull & busy", "pl": "pochmurny"},
    "scen.sunny": {"en": "sunny & quiet", "pl": "słoneczny"},
    # ---- heat sources / forecast methods
    "heat.solar": {"en": "solar", "pl": "słońce"},
    "heat.grid": {"en": "grid", "pl": "sieć"},
    "heat.oil": {"en": "oil", "pl": "olej"},
    "method.ml": {"en": "machine learning", "pl": "uczenie maszynowe"},
    "method.average": {"en": "7-day average", "pl": "średnia z 7 dni"},
    "method.solcast": {"en": "Solcast (uncorrected)", "pl": "Solcast (bez korekty)"},
    "fc.load": {"en": "House usage", "pl": "Zużycie domu"},
    "fc.solar": {"en": "Solar", "pl": "Produkcja PV"},
    "fc.oil": {"en": "Heating oil", "pl": "Olej opałowy"},

    # ---- brain reasons
    "r.forecast": {
        "en": "Forecast for the next 24 h: {load:.1f} kWh usage, {pv:.1f} kWh solar "
              "(dull, busy variant: {load_hi:.1f} kWh usage, {pv_lo:.1f} kWh solar).",
        "pl": "Prognoza na 24 h: zużycie {load:.1f} kWh, słońce {pv:.1f} kWh "
              "(gorszy wariant: zużycie {load_hi:.1f} kWh, słońce {pv_lo:.1f} kWh)."},
    # Kwoty w powodach: zwykłym językiem i w funtach (np. „ok. £5,85”), różnice słowami („drożej o 12 p”).
    "r.chosen": {
        "en": "Chosen: {name}. Expected electricity cost for the next 2 days: about {expected} "
              "(on a bad day – the average of the worst 20% of futures: {worst}). Grid charging in the next 24 h: {grid:.1f} kWh.",
        "pl": "Wybrano: {name}. Przewidywany koszt prądu na najbliższe 2 doby: ok. {expected} "
              "(w zły dzień – średnio z 20% najgorszych przyszłości: {worst}). Ładowanie z sieci w ciągu doby: {grid:.1f} kWh."},
    "r.vs": {
        "en": "Next best: {name} – {exp_diff} with the expected weather, {worst_diff} if the weather is worse.",
        "pl": "Następna w kolejce: {name} – przy przewidywanej pogodzie {exp_diff}, przy gorszej {worst_diff}."},
    "r.vs_current": {
        "en": "That is about {saving} cheaper than keeping your current settings.",
        "pl": "To ok. {saving} taniej niż obecne ustawienia."},
    "r.not_worth": {
        "en": "{name} would be about {saving} cheaper with the expected weather, but it needs inverter changes "
              "(wear on its memory and on the battery worth ≈{writes}) and loses more if the forecast is wrong – not worth it.",
        "pl": "{name} byłby ok. {saving} tańszy przy przewidywanej pogodzie, ale wymaga zmian w falowniku "
              "(zużycie jego pamięci i baterii warte ≈{writes}) i traci więcej przy błędnej prognozie – nie warto."},
    "r.not_worth_writes": {
        "en": "{name} would be about {saving} cheaper, but the inverter changes it needs "
              "(wear on its memory and on the battery worth ≈{writes}) eat the whole saving – not worth it.",
        "pl": "{name} byłby ok. {saving} tańszy, ale potrzebne zmiany w falowniku "
              "(zużycie jego pamięci i baterii warte ≈{writes}) zjadają całą oszczędność – nie warto."},
    "r.not_worth_switch": {
        "en": "{name} would be about {saving} cheaper. After the wear on the inverter's memory and on the battery (worth ≈{writes}) about {left} would be left. "
              "I change the plan only when it clearly pays, from about {need}, because the forecast shifts a little every half hour.",
        "pl": "{name} byłby ok. {saving} tańszy. Po odjęciu zużycia pamięci falownika i baterii (warte ≈{writes}) zostałoby ok. {left}. "
              "Plan zmieniam dopiero wtedy, gdy to się wyraźnie opłaca, od ok. {need}, bo prognoza co pół godziny trochę się zmienia."},
    "r.robust": {
        "en": "{name} would be about {saving} cheaper if the day goes exactly as forecast. I chose the plan that is cheapest on average, "
              "because days rarely go exactly as forecast.",
        "pl": "{name} byłby ok. {saving} tańszy, gdyby dzień był dokładnie taki jak w prognozie. Wybieram plan najtańszy średnio, "
              "bo prognoza rzadko sprawdza się co do joty."},
    "r.reserve": {
        "en": "{name} would be about {saving} cheaper on average, but it leaves a different reserve in the battery than your risk attitude.",
        "pl": "{name} byłby średnio ok. {saving} tańszy, ale zostawia w baterii inny zapas niż wybrane podejście do ryzyka."},
    "r.current_is_best": {
        "en": "Your current inverter settings are already the best choice - nothing to change.",
        "pl": "Obecne ustawienia falownika są już najlepsze - nic nie trzeba zmieniać."},
    "r.not_ready": {
        "en": "{name} would be about {saving} cheaper, but the battery would not be charged when you want it to be.",
        "pl": "{name} byłby ok. {saving} tańszy, ale bateria nie byłaby naładowana wtedy, kiedy chcesz."},
    "r.wish": {
        "en": "Your current settings would not charge the battery as you asked. Doing it costs about {more} more over 2 days.",
        "pl": "Obecne ustawienia nie naładują baterii tak, jak chcesz. Spełnienie tego życzenia kosztuje ok. {more} więcej przez 2 doby."},
    "r.oil_low": {
        "en": "Oil is running low (about {days:.0f} days left): hot water uses electricity where it helps save oil.",
        "pl": "Kończy się olej (ok. {days:.0f} dni): ciepła woda z prądu tam, gdzie to oszczędza olej."},

    # ---- units / register names
    "unit.L/day": {"en": "L/day", "pl": "L/dzień"},
    "unit.kWh": {"en": "kWh", "pl": "kWh"},
    "cli.score": {"en": "score", "pl": "wynik"},
    "reg.Storage control mode": {"en": "Storage control mode", "pl": "Tryb pracy magazynu"},
    "reg.TOU charge current": {"en": "TOU charge current", "pl": "Prąd ładowania TOU"},
    "reg.TOU discharge current": {"en": "TOU discharge current", "pl": "Prąd rozładowania TOU"},
    "reg.Max discharge current": {"en": "Max discharge current", "pl": "Maks. prąd rozładowania"},
    "reg.Charge start hour": {"en": "Charge start hour", "pl": "Ładowanie start - godzina"},
    "reg.Charge start minute": {"en": "Charge start minute", "pl": "Ładowanie start - minuta"},
    "reg.Charge end hour": {"en": "Charge end hour", "pl": "Ładowanie stop - godzina"},
    "reg.Charge end minute": {"en": "Charge end minute", "pl": "Ładowanie stop - minuta"},
    "reg.Discharge start hour": {"en": "Discharge start hour", "pl": "Rozładowanie start - godzina"},
    "reg.Discharge start minute": {"en": "Discharge start minute", "pl": "Rozładowanie start - minuta"},
    "reg.Discharge end hour": {"en": "Discharge end hour", "pl": "Rozładowanie stop - godzina"},
    "reg.Discharge end minute": {"en": "Discharge end minute", "pl": "Rozładowanie stop - minuta"},

    # ---- CLI
    "cli.header": {"en": "scenario '{sc}': {pv:.0f} kWh solar (clear sky), {load:.0f} kWh house load",
                   "pl": "scenariusz '{sc}': {pv:.0f} kWh PV (bezchmurnie), zużycie {load:.0f} kWh"},
    "cli.tariff": {"en": "Tariff 15p (00:30-07:30) / 30p, export 12p | oil {oil:.1f}p per kWh of heat",
                   "pl": "Taryfa 15p (00:30-07:30) / 30p, eksport 12p | olej {oil:.1f}p za kWh ciepła"},
    "cli.forecasts": {"en": "Forecasts (back-tested on the last 7 days, engine: {engine})",
                      "pl": "Prognozy (sprawdzone na ostatnich 7 dniach, silnik: {engine})"},
    "cli.fc_line": {"en": "{what:15s} {method:22s} error ±{mae:.2f} {unit} ({imp:+.0f}% vs simple)",
                    "pl": "{what:15s} {method:22s} błąd ±{mae:.2f} {unit} ({imp:+.0f}% vs prosta)"},
    "cli.oil_days": {"en": "Oil: {litres:.0f} L lasts about {days:.0f} days with the weather forecast (until {date})",
                     "pl": "Olej: {litres:.0f} L wystarczy na ok. {days:.0f} dni wg prognozy pogody (do {date})"},
    "cli.brain": {"en": "Brain - options compared tonight", "pl": "Mózg - porównanie opcji na dziś"},
    "cli.brain_cols": {"en": "{c:38s}{a:>9s}{b:>9s}{d:>9s}{e:>8s}",
                       "pl": "{c:38s}{a:>9s}{b:>9s}{d:>9s}{e:>8s}"},
    "cli.compare": {"en": "Result of the simulated day (actual weather and usage)",
                    "pl": "Wynik symulowanego dnia (rzeczywista pogoda i zużycie)"},
    "cli.col_now": {"en": "Today's settings", "pl": "Obecne ustawienia"},
    "cli.col_plan": {"en": "Planner", "pl": "Planer"},
    "cli.col_brain": {"en": "Brain", "pl": "Mózg"},
    "cli.row_elec": {"en": "Electricity (p)", "pl": "Prąd (p)"},
    "cli.row_hw": {"en": "Hot water (p)", "pl": "Ciepła woda (p)"},
    "cli.row_total": {"en": "Total (p)", "pl": "Razem (p)"},
    "cli.row_import": {"en": "Grid import (kWh)", "pl": "Pobór z sieci (kWh)"},
    "cli.row_export": {"en": "Export (kWh)", "pl": "Eksport (kWh)"},
    "cli.row_wasted": {"en": "Solar wasted (kWh)", "pl": "Zmarnowane PV (kWh)"},
    "cli.row_writes": {"en": "Inverter writes", "pl": "Zapisy do falownika"},
    "cli.hourly": {"en": "Hour  State         SoC%    PV   Load  Import Export Wasted",
                   "pl": "Godz. Stan          SoC%    PV  Zużyc.  Pobór Eksp.  Strata"},
    "cli.writes": {"en": "Register writes today:", "pl": "Zapisy rejestrów dziś:"},
    "cli.why": {"en": "Why?", "pl": "Dlaczego?"},
    "cli.tips": {"en": "Tips:", "pl": "Porady:"},

    # ---- tips
    "tip.saving": {"en": "Following the brain saves about {p:.0f}p a day (~£{m:.0f} a month in similar weather).",
                   "pl": "Mózg oszczędza ok. {p:.0f}p dziennie (~{m:.0f} £ miesięcznie przy podobnej pogodzie)."},
    "tip.no_saving": {"en": "Your current settings are already close to the best for days like this.",
                      "pl": "Twoje obecne ustawienia są już bliskie najlepszych na takie dni."},
    "tip.less_charge": {"en": "Charge less overnight: {kwh:.1f} kWh less from the grid, solar fills the battery instead.",
                        "pl": "Mniej ładowania w nocy: {kwh:.1f} kWh mniej z sieci, baterię naładuje słońce."},
    "tip.wasted": {"en": "With today's settings {a:.1f} kWh of solar is wasted (3 kW inverter limit, full battery); "
                         "with the brain {b:.1f} kWh.",
                   "pl": "Przy obecnych ustawieniach marnuje się {a:.1f} kWh słońca (limit 3 kW, pełna bateria); "
                         "z mózgiem {b:.1f} kWh."},
    "tip.no_grid_water": {"en": "Don't heat water with grid electricity: even the cheap rate ({r:.2f}p) "
                                "costs more than oil ({o:.1f}p per kWh of heat).",
                          "pl": "Nie grzej wody prądem z sieci: nawet tania taryfa ({r:.2f}p) "
                                "jest droższa niż olej ({o:.1f}p za kWh ciepła)."},
    "tip.grid_water_ok": {"en": "Cheap-rate electricity ({r:.2f}p) beats oil ({o:.1f}p per kWh of heat) for hot water.",
                          "pl": "Tani prąd ({r:.2f}p) jest tańszy od oleju ({o:.1f}p za kWh ciepła) do grzania wody."},
    "tip.solar_water": {"en": "Send surplus solar to the Eddi: {kwh:.1f} kWh of hot water from the sun "
                              "instead of exporting it at {e:.2f}p.",
                        "pl": "Nadwyżkę słońca kieruj do Eddi: {kwh:.1f} kWh ciepłej wody ze słońca "
                              "zamiast eksportu po {e:.2f}p."},
    "tip.writes": {"en": "Inverter settings changed {n} time(s) today ({ok}).",
                   "pl": "Ustawienia falownika zmienione {n} raz(y) dziś ({ok})."},
    "tip.writes_none": {"en": "no changes needed", "pl": "bez zmian"},
    "tip.writes_ok": {"en": "within the safe daily budget", "pl": "w bezpiecznym limicie"},
}


def t(key: str, lang: str = DEFAULT_LANG, **kw) -> str:
    entry = TEXT.get(key) or TEXT.get("r." + key)
    if entry is None:
        return key
    s = entry.get(lang) or entry["en"]
    if lang == "pl":
        # Polish decimal comma for formatted numbers
        return _pl_numbers(s.format(**kw))
    return s.format(**kw)


def name(key: str, lang: str = DEFAULT_LANG) -> str:
    for prefix in ("cand.", "state.", "scen.", "fc.", "heat.", "method."):
        if prefix + key in TEXT:
            return t(prefix + key, lang)
    return key


def _pl_numbers(s: str) -> str:
    """12.5 -> 12,5 (Polish decimal comma), but leave dates like 03.01.2027 alone."""
    import re
    parts = re.split(r"(\b\d{2}\.\d{2}\.\d{4}\b)", s)
    return "".join(p if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", p)
                   else re.sub(r"(?<=\d)\.(?=\d)", ",", p) for p in parts)


# Obsługiwane waluty. Wszystkie ceny w aplikacji trzymamy w setnych (pensy / centy / grosze), tak jak dotąd.
#   sym   – symbol jednostki głównej (£, €, zł, $)
#   minor – symbol jednostki drobnej (p, c, gr, ¢)
#   pre   – czy symbol główny stoi przed kwotą (£5.85, $5.85) czy po niej (5,85 zł, 5,85 €)
CURRENCIES = {
    "GBP": {"sym": "£", "minor": "p", "pre": True},
    "EUR": {"sym": "€", "minor": "c", "pre": False},
    "PLN": {"sym": "zł", "minor": "gr", "pre": False},
    "USD": {"sym": "$", "minor": "¢", "pre": True},
}
_CUR = "GBP"   # bieżąca waluta formatowania – ustawiana raz na przebieg z ustawień (set_currency)


def set_currency(code: str | None) -> None:
    """Ustaw walutę używaną przez money()/diff_money() (display – nie zmienia planu ani liczb)."""
    global _CUR
    _CUR = code if code in CURRENCIES else "GBP"


def currency(code: str | None = None) -> dict:
    """Opis waluty (symbol, jednostka drobna, pozycja) – też dla interfejsu w snapshotcie."""
    return {"kod": code or _CUR, **CURRENCIES.get(code or _CUR, CURRENCIES["GBP"])}


def money(p: float, lang: str = DEFAULT_LANG) -> str:
    """Setne → czytelna kwota: poniżej 1 jednostki w drobnych („45 p”), wyżej w głównej („£5.85”)."""
    a = abs(p)
    sign = "−" if p < -0.5 else ""
    c = CURRENCIES.get(_CUR, CURRENCIES["GBP"])
    if a < 99.5:
        return f"{sign}{a:.0f} {c['minor']}"
    return f"{sign}{c['sym']}{a / 100:.2f}" if c["pre"] else f"{sign}{a / 100:.2f} {c['sym']}"


def diff_money(p: float, lang: str = DEFAULT_LANG) -> str:
    """Różnica kosztu słowami: „drożej o 12 p” / „taniej o £1.20” / „tyle samo”."""
    if abs(p) < 0.5:
        return "tyle samo" if lang == "pl" else "the same"
    m = money(abs(p), lang)
    if lang == "pl":
        return f"drożej o {m}" if p > 0 else f"taniej o {m}"
    return f"{m} more" if p > 0 else f"{m} less"


MONEY_KEYS = ("more", "left", "need", "expected", "worst", "saving", "writes")
DIFF_KEYS = ("exp_diff", "worst_diff")


def reason_text(key: str, values: dict, lang: str = DEFAULT_LANG) -> str:
    v = dict(values)
    if "name" in v:
        v["name"] = name(v["name"], lang)
    for k in MONEY_KEYS:
        if isinstance(v.get(k), (int, float)):
            v[k] = money(v[k], lang)
    for k in DIFF_KEYS:
        if isinstance(v.get(k), (int, float)):
            v[k] = diff_money(v[k], lang)
    return t("r." + key, lang, **v)
