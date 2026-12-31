"""Wykrywanie pojemności baterii – żeby nie trzeba jej było znać ani wpisywać.

Dwa sposoby (pierwszy, który da wynik):
  1. ENCJA: integracja falownika czasem podaje pojemność wprost (kWh) albo w Ah – wtedy × napięcie baterii.
  2. POMIARY: ile energii (z czujnika „Moc baterii”) weszło/wyszło, gdy % baterii zmieniał się o co najmniej
     25 punktów. Pojemność = energia ÷ zmiana %. Mediana z kilku takich ładowań/rozładowań odcina pomyłki.
     (Zawiera straty baterii, więc wynik bywa o kilka % wyższy niż na tabliczce – do planu to właściwa liczba,
     bo plan też liczy energię „z gniazdka”.)
"""
from __future__ import annotations

import statistics

from .data import _num as _liczba

MIN_SWING = 25.0          # minimalna zmiana % w jednym ładowaniu/rozładowaniu, żeby wynik był wiarygodny
NOMINAL_V = 51.2          # typowe napięcie znamionowe baterii 48 V (LiFePO4, 16 ogniw)


def _num(st) -> float | None:
    return _liczba((st or {}).get("state"))


def from_entities(states: dict) -> dict | None:
    """Pojemność z encji integracji (np. „Battery Capacity”, „Pojemność baterii”)."""
    volt = None
    for eid, st in states.items():
        text = (eid + " " + str((st.get("attributes") or {}).get("friendly_name", ""))).lower()
        if any(w in text for w in ("bater", "battery")) and any(w in text for w in ("voltage", "napi")):
            v = _num(st)
            if v and 40 <= v <= 60:
                volt = v
    best = None
    for eid, st in states.items():
        a = st.get("attributes") or {}
        text = (eid + " " + str(a.get("friendly_name", ""))).lower()
        if not (any(w in text for w in ("bater", "battery")) and any(w in text for w in ("capacity", "pojemno"))):
            continue
        v, unit = _num(st), a.get("unit_of_measurement")
        if v is None:
            continue
        kwh = v if unit == "kWh" else v / 1000 if unit == "Wh" else (v * (NOMINAL_V if not volt else max(48.0, min(volt, 54.0))) / 1000
                                                                     if unit == "Ah" else None)
        if kwh and 1 <= kwh <= 100:
            best = {"kwh": round(kwh, 1), "zrodlo": "encja", "encja": eid}
            if unit == "kWh":
                break
    return best


BATTERY_DAYS = 22        # z tylu ostatnich dni eManager uczy się baterii (3 tygodnie nocy + dzisiejszy)
MIN_EFF_EVENTS = 4      # tyle ładowań i tyle rozładowań (każde ≥ MIN_SWING punktów %), zanim podamy sprawność
INV_RT = 0.95           # straty przetwarzania w falowniku (AC↔DC) w obie strony – nie widać ich czujnikiem baterii


def power_limits(cfg) -> tuple[dict, dict]:
    """Limity mocy z ustawień (Urządzenia → Falownik i bateria) – (do BatterySpec, do SiteSpec).
    Puste pola = domyślne wartości modelu (Solis RHI-3K). Ładowanie z sieci idzie przez falownik (AC),
    więc nie przekroczy jego limitu – capujemy je limitem falownika, nawet jeśli bateria przyjęłaby więcej (DC)."""
    bat, site = {}, {}
    if getattr(cfg, "charge_w", None):
        bat["max_charge_w"] = site["grid_charge_w"] = float(cfg.charge_w)
    elif getattr(cfg, "battery_moc_w", None):               # nikt nie wpisał mocy: liczy się zmierzona, a nie domyślna 3,2 kW
        bat["max_charge_w"] = site["grid_charge_w"] = float(cfg.battery_moc_w)
    if getattr(cfg, "discharge_w", None):
        bat["max_discharge_w"] = float(cfg.discharge_w)
    if getattr(cfg, "inverter_ac_w", None):
        site["inverter_ac_w"] = float(cfg.inverter_ac_w)
        if "grid_charge_w" in site:                     # ładowanie z sieci ≤ limit falownika AC
            site["grid_charge_w"] = min(site["grid_charge_w"], float(cfg.inverter_ac_w))
    if getattr(cfg, "export_limit_w", None):
        site["export_limit_w"] = float(cfg.export_limit_w)
    return bat, site


def amp_limits(view, volts: float | None) -> tuple[dict, dict]:
    """Prądy ustawione w falowniku → (do BatterySpec, do SiteSpec). Mniejszy prąd = wolniejsze ładowanie z sieci i
    rozładowanie, więc plan musi to wiedzieć. 0 A (eManager wstrzymał) nie jest limitem – liczy się prąd, który wróci.
    Bateria 48 V: napięcie nominalne 51,2 V (62,5 A = 3200 W). Bateria wysokonapięciowa: zmierzone napięcie."""
    v = 51.2 if volts is None or 40 <= volts <= 60 else volts if 60 < volts <= 1000 else None
    if v is None or (volts is None and max(view.charge_a_max or 0, view.discharge_a_max or 0) < 40):
        return {}, {}                                   # nieznane napięcie, a mały prąd wygląda na baterię wysokonapięciową
    bat, site = {}, {}
    if view.charge_a is not None:
        site["tou_charge_w"] = round((view.charge_a if view.charge_a > 0 else view.back_charge_a) * v)
    if view.max_discharge_a:
        bat["max_discharge_w"] = round(view.max_discharge_a * v)
    return bat, site


def szczyt_domu(kwh) -> float | None:
    """Ile watów ten dom (bez auta i wody) potrafi wziąć naraz: prawie najwyższa półgodzina z historii z ćwiercią zapasu,
    bo w środku półgodziny bywa więcej. Jedna na dwieście najwyższych się nie liczy (błąd odczytu)."""
    v = sorted(float(x) for x in kwh if x is not None and x == x)
    return round(v[int(len(v) * .995) - 1] * 2000 * 1.25) if len(v) >= 3 * 48 else None


# Szacunek, gdy nikt nie podał ceny baterii: bateria LiFePO4 za około 160 funtów za kWh i 8000 cykli, czyli 1 pens za każdą
# kWh włożoną lub wyjętą. W innych walutach ta sama kwota w przybliżeniu.
ZUZYCIE_SZACUNEK = {"GBP": 1.0, "EUR": 1.2, "USD": 1.3, "PLN": 5.0}


def zuzycie_szacowane(cfg) -> bool:
    """Cena 0 = użytkownik nie chce liczyć zużycia; brak ceny albo cykli = szacunek."""
    price = getattr(cfg, "battery_price_gbp", None)
    return price != 0 and not (price and getattr(cfg, "battery_cycles", None)) and wear_p_per_kwh(cfg) > 0


def wear_p_per_kwh(cfg) -> float:
    """Koszt zużycia baterii w pensach za każdą kWh włożoną LUB wyjętą:
    cena ÷ (cykle × 2 × pojemność użytkowa). Pełny cykl = naładowanie i rozładowanie całej pojemności użytkowej.
    Puste ustawienia → szacunek dla typowej baterii; cena 0 → plan bez kosztu zużycia."""
    price, cycles = getattr(cfg, "battery_price_gbp", None), getattr(cfg, "battery_cycles", None)
    usable = getattr(cfg, "battery_kwh", 0) * (1 - getattr(cfg, "battery_min_pct", 20.0) / 100)
    if price == 0 or usable <= 0:
        return 0.0
    if not price or not cycles:
        return ZUZYCIE_SZACUNEK.get(str(getattr(cfg, "currency", "GBP") or "GBP").upper(), 0.0)
    return round(price * 100 / (cycles * 2 * usable), 3)


def plan_efficiency(rt: float | None) -> float | None:
    """Zmierzona sprawność baterii → sprawność ładowania i rozładowania w planie (każda = √(bateria × falownik))."""
    if not rt or not 0.70 <= rt <= 1.0:
        return None
    return round(min(0.98, max(0.85, (rt * INV_RT) ** 0.5)), 3)


# ---- ile prądu zużywa sam falownik ------------------------------------------------------------------------------
# Gdy bateria zasila dom, wychodzi z niej więcej, niż dom zużywa, także przy małym poborze: falownik sam potrzebuje stałej mocy.
# Każdy model innej, więc mierzymy ją w tym domu, a nie wpisujemy jednej dla wszystkich.
OWN_SLOTS, OWN_DAYS = 6, 3             # tyle półgodzin w dniu i tyle dni musi to pokazać
OWN_MAX_W = 300.0                      # więcej (albo > 3 % mocy dużego falownika) to nie falownik, tylko niezgodne czujniki
OWN_ODD_W = (-100.0, 600.0)            # taka pojedyncza półgodzina to sprzedaż, auto poza czujnikiem domu albo zły odczyt


def own_use(rows: list, min_pct: float = 20.0, inverter_w: float | None = None) -> float | None:
    """rows: ciemne półgodziny poza tanią taryfą (dzień, kWh z baterii, kWh domu, % na początku, % na końcu, licznik (pobór, oddanie) albo None)
    → stała moc w W, której nie tłumaczą straty procentowe; 0 = nic ponad nie; None = za mało danych albo czujniki się nie zgadzają.
    Liczy się tylko czas, gdy dom zasilała sama bateria. Mediana dni: jeden dziwny wieczór niczego nie zmienia."""
    by: dict = {}
    for day, bat, load, s0, s1, m in rows:
        if any(x is None or x != x for x in (bat, load, s0, s1)) or load <= 0.01 or bat < load:
            continue
        if s1 > s0 or s1 <= min_pct + 2 or (m and max(m) > 0.05):
            continue
        w = (bat - load / INV_RT ** 0.5) * 2000
        if OWN_ODD_W[0] <= w <= OWN_ODD_W[1]:
            by.setdefault(day, []).append(w)
    days = [statistics.mean(v) for v in by.values() if len(v) >= OWN_SLOTS]
    if len(days) < OWN_DAYS:
        return None
    w = statistics.median(days)
    if w > max(OWN_MAX_W, 0.03 * (inverter_w or 0)):
        return None
    return max(0.0, round(w / 5) * 5.0) if w >= 10 else 0.0


def from_history(energy_kwh: list, soc_start: list) -> dict | None:
    """energy_kwh[i]: |energia| baterii w półgodzinie i (kWh); soc_start[i]: % na początku półgodziny i
    (o jeden element dłuższa lista – ostatni to % na końcu)."""
    events, i, n = [], 0, min(len(energy_kwh), len(soc_start) - 1)
    while i < n:
        s0 = soc_start[i]
        if s0 is None or soc_start[i + 1] is None or energy_kwh[i] is None:
            i += 1
            continue
        sign = 1 if soc_start[i + 1] > s0 else -1 if soc_start[i + 1] < s0 else 0
        if sign == 0:
            i += 1
            continue
        j, e = i, 0.0
        while j < n and energy_kwh[j] is not None and soc_start[j + 1] is not None and soc_start[j] is not None \
                and (soc_start[j + 1] - soc_start[j]) * sign > 0:
            e += energy_kwh[j]
            j += 1
        swing = abs(soc_start[j] - s0)
        if swing >= MIN_SWING and e > 0:
            events.append((sign, e / (swing / 100)))
        i = max(j, i + 1)
    events = [(s, c) for s, c in events if 1 <= c <= 100]
    if len(events) < 2:
        return None
    out = {"kwh": round(statistics.median(c for _, c in events), 1), "zrodlo": "pomiary", "zdarzenia": len(events)}
    # sprawność baterii „w obie strony”: ile energii oddaje na 1% w stosunku do tego, ile trzeba włożyć na 1%
    # (mierzone czujnikiem mocy baterii – po stronie baterii, bez strat przetwarzania w falowniku)
    ch = [c for s, c in events if s > 0]
    dis = [c for s, c in events if s < 0]
    if len(ch) >= MIN_EFF_EVENTS and len(dis) >= MIN_EFF_EVENTS:
        cin, cout = statistics.median(ch), statistics.median(dis)
        rt = cout / cin
        if 0.70 <= rt <= 1.0:
            out.update(kwh_lad=round(cin, 2), kwh_rozl=round(cout, 2), sprawnosc=round(rt, 3), zdarzenia_lad=len(ch),
                       zdarzenia_rozl=len(dis))
    return out


# ---- prawie pełna bateria ładuje się wolniej -------------------------------------------------------------------
# BMS ścina prąd, gdy bateria dochodzi do pełna; każda robi to inaczej. Zamiast zgadywać, mierzymy czas między kolejnymi
# procentami z ostatnich nocy i porównujemy go z tempem tej samej nocy na niższym poziomie.
TAPER_BANDS = (0, 80, 90, 95, 98)      # od ilu % zaczyna się przedział; 0 = zwykłe tempo, z którym porównujemy
TAPER_NIGHTS = 5                       # tyle nocy musi to pokazać (to stała cecha baterii i falownika, więc mniej niż przy pogodzie)
TAPER_FROM = 0.85                      # wolniej niż tyle zwykłego tempa – dopiero to zwalnianie, a nie szum
STEP_MAX_H = 1.0                       # dłuższa przerwa między procentami = ładowanie stało


def charge_speed(points: list, slots: list) -> dict:
    """Odczyty % (czas, wartość) → {przedział: [tempo w % na godzinę dla każdej półgodziny albo nan]}.
    Pierwszy procent po postoju pomijamy: nie wiadomo, kiedy ładowanie ruszyło."""
    from datetime import timedelta
    nan, half = float("nan"), timedelta(minutes=30)
    acc = {b: [[0.0, 0.0] for _ in slots] for b in TAPER_BANDS}
    idx = {s: i for i, s in enumerate(slots)}
    last = prev = None                                # ostatni odczyt i ostatni wzrost: (czas, %)
    for t, v in points:
        if v is None:                                 # brak odczytu: nie wiadomo, co działo się w przerwie
            last = prev = None
            continue
        if last is not None and v > last[1]:
            h = (t - prev[0]).total_seconds() / 3600 if prev else 0.0
            if prev and 0 < h <= STEP_MAX_H and v - prev[1] <= 3:
                i = idx.get(t.replace(minute=t.minute // 30 * 30, second=0, microsecond=0))
                b = max(x for x in TAPER_BANDS if x <= prev[1])
                # krok przez granicę przedziału jest mieszany (czujnik zaokrągla: „95%” to już 94,5) – nie mówi nic o żadnym z nich
                if i is not None and not any(prev[1] <= x < v for x in TAPER_BANDS[1:]):
                    acc[b][i][0] += v - prev[1]
                    acc[b][i][1] += h
            prev = (t, v)
        elif last is not None and v < last[1]:
            prev = None
        last = (t, v)
    return {b: [p / h if h > 0 else nan for p, h in a] for b, a in acc.items()}


def moc_ladowania(speed: dict, cap_kwh: float, charge_eff: float) -> float | None:
    """Tempo ładowania z ciemnych, tanich godzin → moc w W, z jaką bateria naprawdę się ładuje; None = za mało nocy.
    Drugi najlepszy dzień: słabsza noc (mniejszy prąd, krótkie okno) nie zaniża, a jeden dziwny odczyt nie zawyża."""
    by = {}
    for d, v in speed.get(0) or []:
        by.setdefault(d, []).append(v)
    if len(by) < TAPER_NIGHTS:
        return None
    w = sorted((statistics.median(v) for v in by.values()), reverse=True)[1] / 100 * cap_kwh * 1000 / charge_eff
    return max(500.0, round(w / 100) * 100.0)


def taper(speed: dict, cap_kwh: float, charge_eff: float) -> tuple:
    """Tempo z nocy {przedział: [(dzień, % na godzinę)]} → ((od ilu %, najwyżej tyle W), …) dla planu; puste = nie zwalnia albo nie wiadomo."""
    by = {b: {} for b in TAPER_BANDS}
    for b, rows in speed.items():
        for d, v in rows:
            by[b].setdefault(d, []).append(v)
    base = {d: statistics.median(v) for d, v in by[0].items()}
    out, low = [], None
    for b in TAPER_BANDS[1:]:
        both = [d for d in by[b] if base.get(d)]
        if len(both) < TAPER_NIGHTS:
            continue
        if statistics.median(statistics.median(by[b][d]) / base[d] for d in both) >= TAPER_FROM:
            continue
        w = statistics.median(statistics.median(by[b][d]) for d in both) / 100 * cap_kwh * 1000 / charge_eff
        w = max(100.0, round(w / 100) * 100.0)
        if low is None or w < low:                    # wyżej nigdy nie jest szybciej
            out.append((float(b), w))
            low = w
    return tuple(out)
