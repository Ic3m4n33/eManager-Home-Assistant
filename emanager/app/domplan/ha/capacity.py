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

MIN_SWING = 25.0          # minimalna zmiana % w jednym ładowaniu/rozładowaniu, żeby wynik był wiarygodny
NOMINAL_V = 51.2          # typowe napięcie znamionowe baterii 48 V (LiFePO4, 16 ogniw)


def _num(st) -> float | None:
    try:
        return float((st or {}).get("state"))
    except (TypeError, ValueError):
        return None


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


MIN_EFF_EVENTS = 2      # tyle ładowań i tyle rozładowań (każde ≥ MIN_SWING punktów %), zanim podamy sprawność
INV_RT = 0.95           # straty przetwarzania w falowniku (AC↔DC) w obie strony – nie widać ich czujnikiem baterii


def power_limits(cfg) -> tuple[dict, dict]:
    """Limity mocy z ustawień (Urządzenia → Falownik i bateria) – (do BatterySpec, do SiteSpec).
    Puste pola = domyślne wartości modelu (Solis RHI-3K). Ładowanie z sieci idzie przez falownik (AC),
    więc nie przekroczy jego limitu – capujemy je limitem falownika, nawet jeśli bateria przyjęłaby więcej (DC)."""
    bat, site = {}, {}
    if getattr(cfg, "charge_w", None):
        bat["max_charge_w"] = site["grid_charge_w"] = float(cfg.charge_w)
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


def wear_p_per_kwh(cfg) -> float:
    """Koszt zużycia baterii w pensach za każdą kWh włożoną LUB wyjętą:
    cena ÷ (cykle × 2 × pojemność użytkowa). Pełny cykl = naładowanie i rozładowanie całej pojemności użytkowej.
    Puste ustawienia → 0 (plan bez kosztu zużycia, jak dotąd)."""
    price, cycles = getattr(cfg, "battery_price_gbp", None), getattr(cfg, "battery_cycles", None)
    usable = getattr(cfg, "battery_kwh", 0) * (1 - getattr(cfg, "battery_min_pct", 20.0) / 100)
    if not price or not cycles or usable <= 0:
        return 0.0
    return round(price * 100 / (cycles * 2 * usable), 3)


def plan_efficiency(rt: float | None) -> float | None:
    """Zmierzona sprawność baterii → sprawność ładowania i rozładowania w planie (każda = √(bateria × falownik))."""
    if not rt or not 0.70 <= rt <= 1.0:
        return None
    return round(min(0.98, max(0.85, (rt * INV_RT) ** 0.5)), 3)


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
