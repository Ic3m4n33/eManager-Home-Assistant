"""Ile słońca przyjmie jeszcze zbiornik wody: tylko tyle, ile brakuje mu do temperatury, przy której grzałka sama kończy.

Obie liczby eManager mierzy w tym domu, w czasie zwykłej pracy grzałki:
  • kwh_c   – ile kWh podnosi wodę o 1 °C (z całych grzań, co najmniej 5 °C),
  • limit_c – temperatura, przy której grzałka przestała brać prąd, choć była włączona i słońce dalej szło do sieci.
Dopóki ich nie zna, przyjmuje typowe. Bez czujnika temperatury wynik to None i plan liczy zwykłą dobową porcję ciepła.
"""
from __future__ import annotations

from datetime import datetime

from ..model import HotWaterSpec
from .data import _num

KWH_C, LIMIT_C = 0.16, 60.0       # zbiornik ok. 140 l; zwykłe ustawienie termostatu
GRZEJE_W, STOI_W = 200, 50
KONIEC_MIN = 3                    # tyle minut bez poboru = koniec grzania
MIN_DT, MIN_KWH, MIN_LIMIT_C = 5.0, 0.5, 45.0


def temperatura(d: dict | None, states: dict) -> float | None:
    t = _num((states.get(((d or {}).get("encje") or {}).get("temperatura")) or {}).get("state"))
    return t if t is not None and 0 < t < 100 else None


def ucz(store, mem: dict, temp: float | None, heater_w: float, wlaczona: bool, eksport_w: float | None) -> None:
    """Krok co minutę. mem – pamięć strażnika (po restarcie zaczynamy od następnego grzania)."""
    if temp is None:
        mem.pop("grzanie", None)
        return
    g = mem.get("grzanie")
    if heater_w >= GRZEJE_W:
        g = mem.setdefault("grzanie", {"od_c": temp, "kwh": 0.0})
        g["kwh"] += heater_w / 60000
        g["stoi"] = 0
        return
    if g is None or heater_w >= STOI_W:
        return
    g["stoi"] = g.get("stoi", 0) + 1
    if g["stoi"] < KONIEC_MIN:
        return
    mem.pop("grzanie")
    e, new = store.eddi_copy(), {}
    if temp - g["od_c"] >= MIN_DT and g["kwh"] >= MIN_KWH:
        r = min(0.6, max(0.03, g["kwh"] / (temp - g["od_c"])))
        old = _num(e.get("kwh_c"))
        new["kwh_c"] = round(r if old is None else old + 0.3 * (r - old), 3)
    if wlaczona and eksport_w is not None and eksport_w >= 400 and temp >= MIN_LIMIT_C:      # słońce było, a grzałka już nie chciała
        new["limit_c"] = round(temp, 1)
    if new:
        store.eddi_update(**new)


def zmiesci(d: dict | None, states: dict, eddi: dict | None, now: datetime) -> float | None:
    """Ile kWh słońca przyjmie woda dziś (w nocy: w najbliższym dniu, razem z tym, co domownicy zużyją do południa)."""
    t = temperatura(d, states)
    if t is None:
        return None
    e = eddi or {}
    limit, k = _num(e.get("limit_c")) or LIMIT_C, _num(e.get("kwh_c")) or KWH_C
    h = now.hour + now.minute / 60
    do_poludnia = 12 - h if h <= 12 else 36 - h if h >= HotWaterSpec.ready_by_hour else 0.0
    return round(max(0.0, limit - t) * k + HotWaterSpec.daily_need_kwh * do_poludnia / 24, 2)
