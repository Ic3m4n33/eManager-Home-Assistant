"""Zamiana danych z Home Assistant na wejścia planera.

- historia mocy (W, zmiany stanu) → energia w 30-minutowych slotach (kWh)
- prognoza PV: Solcast (jeśli jest) albo model czystego nieba × zachmurzenie z prognozy pogody,
  skalibrowany na Twojej własnej historii produkcji
- prognoza temperatury z encji pogody
Wszystkie czasy wewnątrz planera są lokalne (bez strefy), jak w symulacji.
"""
from __future__ import annotations

from bisect import bisect_right
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np

from ..history import DayOil, Record
from ..model import SLOT_MINUTES

SLOT = timedelta(minutes=SLOT_MINUTES)
SLOTS_PER_DAY = 48


def floor_slot(dt: datetime) -> datetime:
    return dt.replace(minute=(dt.minute // SLOT_MINUTES) * SLOT_MINUTES, second=0, microsecond=0)


def _num(s) -> float | None:
    try:
        v = float(s)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None          # 'unavailable', 'unknown', ...


def pct(s) -> float | None:
    """Procent baterii: tylko 0–100. Liczba spoza zakresu to błąd czujnika; plan z baterią 9000% albo −5% byłby bez sensu."""
    v = _num(s)
    return v if v is not None and 0 <= v <= 100 else None


def to_local(series: list[tuple[datetime, str]], tz: ZoneInfo) -> list[tuple[datetime, float | None]]:
    return [(t.astimezone(tz).replace(tzinfo=None), _num(v)) for t, v in series]


def slot_energy_kwh(series: list[tuple[datetime, float | None]], starts: list[datetime]) -> np.ndarray:
    """Energia (kWh) w każdym slocie z historii mocy w W (stan obowiązuje do następnej zmiany).
    Sloty bez żadnych danych = NaN (uzupełniane później typowym profilem)."""
    out = np.full(len(starts), np.nan)
    if not series:
        return out
    times = [t for t, _ in series]
    for i, s0 in enumerate(starts):
        s1 = s0 + SLOT
        # wartość obowiązująca na początku slotu = ostatnia zmiana przed s0
        j = max(0, bisect_right(times, s0) - 1)
        if times[j] > s0 and j == 0:
            cur_t, cur_v = s0, None              # brak danych sprzed slotu
        else:
            cur_t, cur_v = s0, series[j][1]
        e, covered = 0.0, 0.0
        k = j + 1
        while True:
            nxt = times[k] if k < len(times) else s1
            seg_end = min(nxt, s1)
            if seg_end > cur_t and cur_v is not None:
                h = (seg_end - cur_t).total_seconds() / 3600
                e += max(0.0, cur_v) * h / 1000
                covered += h
            if nxt >= s1 or k >= len(times):
                break
            cur_t, cur_v = nxt, series[k][1]
            k += 1
        if covered >= 0.25 * SLOT_MINUTES / 60:   # min. 25% slotu pokryte danymi
            out[i] = e * (SLOT_MINUTES / 60) / covered   # przeskaluj na pełny slot
    return out


def inside(load: np.ndarray, dev: np.ndarray, quiet: np.ndarray | None = None) -> bool:
    """Czy czujnik zużycia domu obejmuje to urządzenie: w czasie jego pracy dom brał więcej niż zwykle o tej porze o mniej więcej tyle, ile ono."""
    u = np.nan_to_num(dev)
    quiet = (u < 0.05) & ~np.isnan(load) if quiet is None else quiet
    on = (u > 0.25) & ~np.isnan(load)
    if not on.any() or not quiet.any():
        return False
    usual = float(np.median(load[quiet]))
    base = np.array([np.median(v) if len(v := load[i % SLOTS_PER_DAY::SLOTS_PER_DAY][quiet[i % SLOTS_PER_DAY::SLOTS_PER_DAY]]) else usual
                     for i in np.flatnonzero(on)])
    return float(np.sum(load[on] - base)) >= 0.5 * float(np.sum(u[on]))


def without_devices(load: np.ndarray, devices: list[np.ndarray]) -> np.ndarray:
    """Zużycie domu bez auta i grzałki – z niego uczy się prognoza. Jedno ładowanie auta to nie zwyczaj domu.

    Czujnik zużycia raz obejmuje ładowarkę, a raz nie. Rozstrzygają pomiary (inside). Gdy nie – nic nie odejmujemy."""
    house = load.copy()
    used = [np.nan_to_num(d) for d in devices]
    quiet = np.all([u < 0.05 for u in used], axis=0) & ~np.isnan(load) if used else None
    for u in used:
        if inside(load, u, quiet):
            house = np.maximum(0.0, house - u)            # NaN zostaje NaN
    return house


def fill_typical(x: np.ndarray) -> np.ndarray:
    """Uzupełnia braki medianą z tej samej pory dnia (a gdy jej brak – medianą całości)."""
    x = x.copy()
    days = len(x) // SLOTS_PER_DAY
    grid = x[: days * SLOTS_PER_DAY].reshape(days, SLOTS_PER_DAY)
    med = np.nanmedian(np.where(np.isnan(grid), np.nan, grid), axis=0) if days else np.array([])
    overall = np.nanmedian(x) if np.any(~np.isnan(x)) else 0.0
    for i in range(len(x)):
        if np.isnan(x[i]):
            m = med[i % SLOTS_PER_DAY] if len(med) else np.nan
            x[i] = m if not np.isnan(m) else overall
    return x


def slot_mean(series: list[tuple[datetime, float | None]], starts: list[datetime], default: float) -> np.ndarray:
    """Średnia wartość (np. temperatury) w slocie; braki → poprzednia wartość / domyślna."""
    out, last = np.empty(len(starts)), default
    vals = [(t, v) for t, v in series if v is not None]
    j = 0
    for i, s0 in enumerate(starts):
        s1 = s0 + SLOT
        bucket = []
        while j < len(vals) and vals[j][0] < s1:
            if vals[j][0] >= s0 - SLOT:
                bucket.append(vals[j][1])
            last = vals[j][1]
            j += 1
        out[i] = float(np.mean(bucket)) if bucket else last
    return out


# ---------------------------------------------------------------- słońce i PV
def solar_elevation_sin(dt_utc: datetime, lat: float, lon: float) -> float:
    """sin(wysokości słońca) – prosty, wystarczająco dokładny model astronomiczny."""
    doy = dt_utc.timetuple().tm_yday
    hour = dt_utc.hour + dt_utc.minute / 60
    decl = math.radians(23.44) * math.sin(math.radians(360 / 365 * (doy - 81)))
    b = math.radians(360 / 365 * (doy - 81))
    eot = 9.87 * math.sin(2 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)   # równanie czasu (min)
    solar_time = hour + lon / 15 + eot / 60
    ha = math.radians(15 * (solar_time - 12))
    la = math.radians(lat)
    return math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)


def clear_sky_kwh(start_local: datetime, tz: ZoneInfo, lat: float, lon: float, kwp: float) -> float:
    """Produkcja przy bezchmurnym niebie w 30-min slocie (kWh), środek slotu."""
    mid = (start_local + SLOT / 2).replace(tzinfo=tz).astimezone(ZoneInfo("UTC"))
    s = solar_elevation_sin(mid, lat, lon)
    if s <= 0:
        return 0.0
    return kwp * 0.85 * (s ** 1.15) * (SLOT_MINUTES / 60)


CLOUD_BY_CONDITION = {   # gdy prognoza nie podaje zachmurzenia w %
    "sunny": 10, "clear-night": 10, "partlycloudy": 50, "cloudy": 90, "fog": 95, "rainy": 95,
    "pouring": 100, "snowy": 95, "snowy-rainy": 95, "lightning": 90, "lightning-rainy": 95,
    "hail": 95, "windy": 50, "windy-variant": 70, "exceptional": 80,
}


TYPICAL_CLOUD_PCT = 70.0   # typowe zachmurzenie w Irlandii Płn., gdy brak danych


def cloud_factor(cloud_pct: float) -> float:
    """Kasten–Czeplak: ile światła przechodzi przy danym zachmurzeniu."""
    n = max(0.0, min(1.0, cloud_pct / 100))
    return 1 - 0.75 * n ** 3.4


def calibrate_clear_sky(actual_pv: np.ndarray, clear: np.ndarray) -> float:
    """Skala modelu do Twojej instalacji: porównuje najlepsze (najbardziej słoneczne)
    sloty z historii z modelem czystego nieba. Zakres 0,3–1,3."""
    mask = clear > 0.05
    if mask.sum() < 20:
        return 1.0
    ratio = actual_pv[mask] / clear[mask]
    k = float(np.nanpercentile(ratio, 95))
    return max(0.3, min(1.3, k))


@dataclass
class WeatherHour:
    start: datetime          # lokalny czas
    temp_c: float
    cloud_pct: float


def parse_hourly(fc: list[dict], tz: ZoneInfo) -> list[WeatherHour]:
    out = []
    for f in fc:
        t = datetime.fromisoformat(f["datetime"].replace("Z", "+00:00")).astimezone(tz).replace(tzinfo=None)
        cloud = f.get("cloud_coverage")
        if cloud is None:
            cloud = CLOUD_BY_CONDITION.get(f.get("condition", ""), 70)
        out.append(WeatherHour(t, float(f.get("temperature", 8.0)), float(cloud)))
    return out


def parse_daily_temps(fc: list[dict]) -> list[float]:
    """Średnie dobowe temperatury z prognozy dziennej (dla modelu oleju)."""
    out = []
    for f in fc:
        hi, lo = f.get("temperature"), f.get("templow")
        if hi is None:
            continue
        out.append((float(hi) + float(lo if lo is not None else hi)) / 2)
    return out


def at_hour(hours: list[WeatherHour], t: datetime, field: str, default: float) -> float:
    best, val = None, default
    for h in hours:
        d = abs((h.start - t).total_seconds())
        if best is None or d < best:
            best, val = d, getattr(h, field)
    return val if best is not None and best <= 3 * 3600 else default


def solcast_slots(attrs: dict, tz: ZoneInfo) -> dict[datetime, tuple[float, float, float]]:
    """Solcast detailedForecast → {początek slotu (lokalnie): (P50, P10, P90) w kWh}.
    Integracja podaje ŚREDNIĄ MOC w kW dla półgodziny (nie kWh) → kWh = kW × 0,5 h.
    P10 = „gorszy” dzień (1 na 10), P90 = „lepszy” (1 na 10)."""
    out = {}
    rows = attrs.get("detailedForecast") or attrs.get("DetailedForecast") or []
    h = SLOT_MINUTES / 60
    for row in rows:
        try:
            t = datetime.fromisoformat(str(row["period_start"]).replace("Z", "+00:00")).astimezone(tz).replace(tzinfo=None)
            p50 = float(row.get("pv_estimate", 0.0)) * h
            p10 = float(row.get("pv_estimate10", row.get("pv_estimate", 0.0))) * h
            p90 = float(row.get("pv_estimate90", row.get("pv_estimate", 0.0))) * h
        except (KeyError, TypeError, ValueError):
            continue
        out[floor_slot(t)] = (p50, min(p10, p50), max(p90, p50))
    return out


def oil_days_from_history(levels: list[tuple[datetime, float | None]], temps_by_day: dict) -> list[DayOil]:
    """Dzienne zużycie oleju z historii poziomu (tankowania = wzrost poziomu są pomijane)."""
    by_day: dict = {}
    for t, v in levels:
        if v is not None:
            by_day.setdefault(t.date(), []).append(v)
    days = sorted(by_day)
    out = []
    for a, b in zip(days, days[1:]):
        used = by_day[a][-1] - by_day[b][-1]
        if used < 0 or used > 60:           # tankowanie albo błąd odczytu
            continue
        out.append(DayOil(datetime.combine(b, datetime.min.time()), float(used), temps_by_day.get(b, 8.0)))
    return out


def build_records(starts: list[datetime], load: np.ndarray, pv: np.ndarray, temps: np.ndarray,
                  pv_fc: np.ndarray | None = None) -> list[Record]:
    pv_fc = pv if pv_fc is None else pv_fc
    return [Record(s, float(l), float(p), float(f), float(t))
            for s, l, p, f, t in zip(starts, load, pv, pv_fc, temps)]


def slot_value_at(series: list[tuple[datetime, float | None]], starts: list[datetime]) -> np.ndarray:
    """Wartość obowiązująca dokładnie na początku każdego slotu (np. % baterii o 13:30) – NaN, gdy brak."""
    vals = [(t, v) for t, v in series if v is not None]
    out = np.full(len(starts), np.nan)
    j, last = 0, np.nan
    for i, s0 in enumerate(starts):
        while j < len(vals) and vals[j][0] <= s0:
            last = vals[j][1]
            j += 1
        out[i] = last
    return out
