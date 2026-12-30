"""Raporty: historia dni/tygodni/miesięcy, raport miesięczny, zdrowie baterii i paneli, olej kontra prąd.

Wszystko z pomiarów zapisanych przez eManager (dni.json, ~400 dni) – działa także wtedy, gdy Home Assistant
dawno usunął starą historię. Nic tu nie jest prognozą, poza wyraźnie oznaczonym „szacunkiem na cały miesiąc”.
"""
from __future__ import annotations

import calendar
import math
from datetime import date, datetime

OIL_KWH_PER_L = 10.35      # energia w litrze oleju opałowego (kerosyna 28 s)
BOILER_EFF = 0.90          # sprawność typowego kotła kondensacyjnego
HEAT_PUMP_COP = 3.0        # typowa średnia sezonowa sprawność pompy ciepła (SCOP)


def _avg(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def _sum(rows, k):
    return round(sum(r.get(k) or 0 for r in rows), 1)


def _month_summary(rows: list[dict], month: str) -> dict | None:
    if not rows:
        return None
    y, m = map(int, month.split("-"))
    n_days = calendar.monthrange(y, m)[1]
    cost = sum(r.get("koszt_p") or 0 for r in rows)
    per_day = cost / len(rows)
    return {"miesiac": month, "dni": len(rows), "dni_w_miesiacu": n_days,
            "koszt_p": round(cost, 1), "na_dzien_p": round(per_day, 1), "szacunek_miesiac_p": round(per_day * n_days, 1),
            "import_kwh": _sum(rows, "import_kwh"), "eksport_kwh": _sum(rows, "eksport_kwh"),
            "pv_kwh": _sum(rows, "pv_kwh"), "zu_kwh": _sum(rows, "zu_kwh"),
            "samowystarczalnosc": _self({k: sum(r.get(k) or 0 for r in rows) for k in ("zu_kwh", "import_kwh", "eksport_kwh", "eksport_bat_kwh", "pv_kwh")}),
            "cykle": round(sum(r.get("cykle") or 0 for r in rows), 1)}


def _with_standing(v: dict, standing: float) -> dict:
    """Koszt dnia = energia (pobór − zarobek za oddawanie) + opłata stała – tak jak na rachunku."""
    c = v.get("koszt_p")
    return dict(v, energia_p=c, koszt_p=None if c is None else round(c + standing, 1), samowystarczalnosc=_self(v))


def _self(r: dict) -> int | None:
    """Samowystarczalność z zapisanych kWh dnia – tak samo dla dni zapisanych przez starsze wersje."""
    from .live import self_sufficiency
    if r.get("zu_kwh") is None or r.get("import_kwh") is None:
        return r.get("samowystarczalnosc")
    return self_sufficiency(r.get("pv_kwh") or 0.0, r["import_kwh"], r.get("eksport_kwh") or 0.0, r["zu_kwh"], r.get("eksport_bat_kwh") or 0.0)


def halves(actual, soc_hist, meter=None, osobno=None) -> dict:
    """Pomiary co pół godziny pogrupowane po dniach: {dzień: {zu: [48], pv: [48], soc: [48]}} (kWh, kWh, %),
    a z licznikami falownika także pobór (imp) i oddanie (exp) w kWh."""
    def ok(v, nd):
        return None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), nd)
    out: dict[str, dict] = {}

    def day(t):
        return out.setdefault(t.strftime("%Y-%m-%d"), {"zu": [None] * 48, "pv": [None] * 48, "soc": [None] * 48})
    for t, zu, pv in actual or []:
        d, i = day(t), t.hour * 2 + t.minute // 30
        d["zu"][i], d["pv"][i] = ok(zu, 3), ok(pv, 3)
    for t, s in soc_hist or []:
        if s is not None:
            day(t)["soc"][t.hour * 2 + t.minute // 30] = ok(s, 0)
    for t, (imp, exp) in (meter or {}).items():
        d, i = day(t), t.hour * 2 + t.minute // 30
        d.setdefault("imp", [None] * 48)[i], d.setdefault("exp", [None] * 48)[i] = ok(imp, 3), ok(exp, 3)
    for co, v in (osobno or {}).items():                       # auto (ev), grzałka (dhw) i dom bez nich (dom) – do porównania taryf
        for t, x in v:
            day(t).setdefault(co, [None] * 48)[t.hour * 2 + t.minute // 30] = ok(x, 3)
    return out


def history(days: dict, halves_by_day: dict, standing: float, today: date) -> dict:
    """Dane do karty Historia (osobne zapytanie, tylko gdy otwarta zakładka Raporty): wszystkie zapisane dni
    z kosztem jak na rachunku i półgodziny ostatnich tygodni."""
    keep = ("data", "koszt_p", "energia_p", "import_kwh", "eksport_kwh", "eksport_bat_kwh", "pv_kwh", "zu_kwh", "samowystarczalnosc", "z_licznika")
    rows = [{k: r.get(k) for k in keep} for r in
            (_with_standing(dict(v, data=k), standing) for k, v in sorted(days.items()) if v.get("zu_kwh") is not None)]
    return {"dni": rows, "polgodziny": halves_by_day, "oplata_p": standing, "dzis": today.isoformat()}


def build(days: dict, cfg, today: date, actual=None, soc_hist=None) -> dict:
    standing = float(getattr(cfg, "standing_pence", 0) or 0)
    rows = [_with_standing(dict(v, data=k), standing) for k, v in sorted(days.items()) if v.get("zu_kwh") is not None]
    full = [r for r in rows if r["data"] < today.isoformat()]          # tylko pełne dni (bez dzisiejszego)

    # ---- miesiące (do 13) i raport bieżący / poprzedni
    by_month: dict[str, list] = {}
    for r in full:
        by_month.setdefault(r["data"][:7], []).append(r)
    months = [_month_summary(v, k) for k, v in sorted(by_month.items())][-13:]
    this_m = today.strftime("%Y-%m")
    prev_m = (date(today.year - 1, 12, 1) if today.month == 1 else date(today.year, today.month - 1, 1)).strftime("%Y-%m")
    cur, prev = _month_summary(by_month.get(this_m, []), this_m), _month_summary(by_month.get(prev_m, []), prev_m)

    # ---- bateria: zmierzona pojemność w czasie, cykle
    since = getattr(cfg, "battery_since", None) or ""          # po wymianie baterii zdrowie liczymy od nowa
    caps = [(r["data"], r["pojemnosc_kwh"]) for r in rows if r.get("pojemnosc_kwh") and r["data"] >= since]
    cyc7 = _avg([r.get("cykle") for r in full[-7:]])
    battery = {"pojemnosc_ustawiona": cfg.battery_kwh, "pomiary": caps[-60:],
               "pojemnosc_teraz": caps[-1][1] if caps else None,
               "sprawnosc": next((r["sprawnosc"] for r in reversed(rows) if r.get("sprawnosc") and r["data"] >= since), None),
               "pojemnosc_najwyzsza": max(c for _, c in caps) if caps else None,
               "cykle_dzien": None if cyc7 is None else round(cyc7, 2),
               "cykle_razem": round(sum(r.get("cykle") or 0 for r in full if r["data"] >= since), 1),
               "dni": len([r for r in full if r["data"] >= since]), "od": since or None}
    if caps and battery["pojemnosc_najwyzsza"]:
        battery["zdrowie_proc"] = round(100 * battery["pojemnosc_teraz"] / battery["pojemnosc_najwyzsza"])

    # ---- panele: % produkcji przy czystym niebie; najlepsze dni pokazują stan paneli (pogoda ich nie zaniża)
    raw = [(r["data"], r["pv_proc_mozliwej"]) for r in full if r.get("pv_proc_mozliwej") is not None]
    # skala względem NAJLEPSZYCH dni w całej historii (95. percentyl = 100 %): model nieba nie zna Twojego dachu,
    # ale porównanie z własnymi najlepszymi dniami pokazuje spadek (brud, cień, awaria łańcucha)
    ref = sorted(v for _, v in raw)[int(0.95 * (len(raw) - 1))] if raw else None
    perf = [(d, min(100, round(100 * v / ref))) for d, v in raw] if ref else []

    def best(window):
        vals = sorted(v for _, v in window)
        return vals[int(0.9 * (len(vals) - 1))] if len(vals) >= 5 else None
    solar = {"dni": perf[-400:],     # ponad rok – karta paneli ma historię po miesiącach
              "najlepsze_14": best(perf[-14:]), "najlepsze_wczesniej": best(perf[-44:-30]) if len(perf) >= 35 else None}

    # ---- olej kontra prąd: koszt 1 kWh CIEPŁA
    rates = sorted({r.pence for r in cfg.tariff.import_rates}) if cfg.tariff.import_rates else []
    oil_p = cfg.oil_price_per_litre * 100 / (OIL_KWH_PER_L * BOILER_EFF) if cfg.oil_price_per_litre else None
    heat = None
    if oil_p and rates:
        cheap, peak = rates[0], rates[-1]
        heat = {"olej_p": round(oil_p, 1), "grzalka_tania_p": round(cheap, 1), "grzalka_droga_p": round(peak, 1),
                "pompa_tania_p": round(cheap / HEAT_PUMP_COP, 1), "pompa_droga_p": round(peak / HEAT_PUMP_COP, 1),
                "cop": HEAT_PUMP_COP, "sprawnosc_kotla": BOILER_EFF, "olej_cena_l": cfg.oil_price_per_litre,
                "eksport_p": cfg.tariff.export_pence}

    return {"miesiace": months,
            "biezacy": cur, "poprzedni": prev, "bateria": battery, "panele": solar, "cieplo": heat,
            "oplata_p": standing, "liczone": datetime.now().strftime("%H:%M")}
