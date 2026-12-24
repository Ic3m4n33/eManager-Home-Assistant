"""Dni wolne od pracy w Wielkiej Brytanii (bank holidays) – liczone lokalnie, bez internetu.

Model zużycia traktuje je jak weekend (dom zachowuje się wtedy podobnie). Region:
  • "GB"  – Anglia, Walia (Szkocja ma inne dni – dla niej zwykły weekend),
  • "NIR" – Irlandia Północna: dodatkowo Dzień Świętego Patryka (17.03) i bitwa nad Boyne (12.07),
  • None  – tylko weekendy.
Dni przypadające w weekend przechodzą na najbliższy wolny dzień roboczy (substitute day).
"""
from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache

REGION: str | None = None      # ustawiane przez dodatek z lokalizacji Home Assistant


def _easter(y: int) -> date:
    """Wielkanoc (algorytm anonimowy, kalendarz gregoriański)."""
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    return date(y, month, (h + l - 7 * m + 114) % 31 + 1)


def _first_monday(y: int, m: int) -> date:
    d = date(y, m, 1)
    return d + timedelta(days=(7 - d.weekday()) % 7)


def _last_monday(y: int, m: int) -> date:
    d = (date(y, m + 1, 1) if m < 12 else date(y + 1, 1, 1)) - timedelta(days=1)
    return d - timedelta(days=d.weekday())


def _poland(y: int) -> frozenset:
    """Dni ustawowo wolne w Polsce (bez przenoszenia z weekendu). Wigilia od 2025 r."""
    e = _easter(y)
    out = {date(y, 1, 1), date(y, 1, 6), e, e + timedelta(days=1), date(y, 5, 1), date(y, 5, 3),
           e + timedelta(days=49), e + timedelta(days=60),                 # Zielone Świątki, Boże Ciało
           date(y, 8, 15), date(y, 11, 1), date(y, 11, 11), date(y, 12, 25), date(y, 12, 26)}
    if y >= 2025:
        out.add(date(y, 12, 24))
    return frozenset(out)


@lru_cache(maxsize=64)
def bank_holidays(y: int, region: str | None) -> frozenset:
    if region == "PL":
        return _poland(y)
    if region not in ("GB", "NIR"):
        return frozenset()
    fixed = [date(y, 1, 1)]
    if region == "NIR":
        fixed += [date(y, 3, 17), date(y, 7, 12)]
    out, taken = set(), set()
    for d in fixed:                                   # w weekend → najbliższy wolny poniedziałek/wtorek
        while d.weekday() >= 5 or d in taken:
            d += timedelta(days=1)
        out.add(d)
        taken.add(d)
    e = _easter(y)
    out |= {e - timedelta(days=2), e + timedelta(days=1),           # Wielki Piątek, Poniedziałek Wielkanocny
            _first_monday(y, 5), _last_monday(y, 5), _last_monday(y, 8)}
    xmas, box = date(y, 12, 25), date(y, 12, 26)                    # Boże Narodzenie i drugi dzień świąt
    if xmas.weekday() == 5:
        xmas, box = date(y, 12, 27), date(y, 12, 28)
    elif xmas.weekday() == 6:
        xmas, box = date(y, 12, 27), date(y, 12, 26)
    elif box.weekday() == 5:
        box = date(y, 12, 28)
    out |= {xmas, box}
    return frozenset(out)


def is_day_off(d: date, region: str | None = None) -> bool:
    """Weekend albo dzień ustawowo wolny."""
    region = REGION if region is None else region
    return d.weekday() >= 5 or d in bank_holidays(d.year, region)


def region_from_location(country: str | None, lat: float, lon: float) -> str | None:
    """Z ustawień Home Assistant: kraj + współrzędne (Irlandia Północna ma własne dni wolne)."""
    if (country or "").upper() == "PL":
        return "PL"
    if (country or "").upper() not in ("GB", "UK"):
        return None
    if 54.0 <= lat <= 55.35 and -8.2 <= lon <= -5.4:
        return "NIR"
    if lat > 55.8:
        return None                                    # Szkocja – inne dni wolne, zostaje sam weekend
    return "GB"
