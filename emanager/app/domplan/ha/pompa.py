"""Widok pompy ciepła (po dotknięciu kafelka na zakładce Teraz): ostatnie 24 godziny i wszystkie odczyty. Tylko odczyt."""
from __future__ import annotations

from datetime import datetime, timedelta

from .flow import PUMP_ON_W, pump_doing, pump_says

BINS, STEP = 96, timedelta(minutes=15)
BACK = 9                                         # Home Assistant trzyma zwykle 10 dni szczegółowej historii
POWER = ("moc", "moc_cieplna")
TEMPS = ("temp_zasilania", "temperatura", "temp_zewn_pompy", "temp_pokoju")
STATE = ("co_grzeje", "odszranianie")


def _num(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


def mean_bins(rows: list[tuple[datetime, object]], start: datetime, end: datetime) -> list[float | None]:
    """Średnia ważona czasem w każdym kwadransie; stan trwa do następnego odczytu, „unavailable” to przerwa (None)."""
    total, secs = [0.0] * BINS, [0.0] * BINS
    for i, (t, v) in enumerate(rows):
        a, b = max(t, start), min(rows[i + 1][0] if i + 1 < len(rows) else end, end)
        x = _num(v)
        while x is not None and a < b:
            k = int((a - start) / STEP)
            if k >= BINS:
                break
            e = min(b, start + (k + 1) * STEP)
            s = (e - a).total_seconds()
            total[k] += x * s
            secs[k] += s
            a = e
    return [round(t / s, 2) if s >= 60 else None for t, s in zip(total, secs)]


def longest(rows: list[tuple[datetime, object]], start: datetime, end: datetime) -> list[str | None]:
    """Stan, który trwał najdłużej w każdym kwadransie."""
    secs: list[dict] = [{} for _ in range(BINS)]
    for i, (t, v) in enumerate(rows):
        a, b = max(t, start), min(rows[i + 1][0] if i + 1 < len(rows) else end, end)
        while a < b:
            k = int((a - start) / STEP)
            if k >= BINS:
                break
            e = min(b, start + (k + 1) * STEP)
            secs[k][v] = secs[k].get(v, 0) + (e - a).total_seconds()
            a = e
    return [max(d, key=d.get) if d else None for d in secs]


def _kwh(w: list) -> float | None:
    known = [x for x in w if x is not None]
    return round(sum(known) * 0.25 / 1000, 1) if known else None


def view(d: dict, client, now: datetime, local: datetime, back: int = 0) -> dict:
    """Szeregi co 15 minut z historii Home Assistant. „now” ze strefą (do historii), „local” = ta sama chwila na
    zegarze domu (do podpisów); „back” = o ile dób wstecz."""
    now, local = now - back * BINS * STEP, local - back * BINS * STEP
    start, enc = now - BINS * STEP, {r: e for r, e in d["encje"].items() if e}
    attr = {r for r in TEMPS if enc.get(r, "").startswith(("climate.", "water_heater."))}      # temperatura jest w atrybucie, stan to tryb
    want = {r: enc[r] for r in POWER + TEMPS + STATE + ("tryb",) if r in enc and r not in attr}
    h = client.history(list(dict.fromkeys(want.values())), start, now) if want else {}
    rows = {r: h.get(e) or [] for r, e in want.items()}
    for r in attr:
        rows[r] = client.attribute_history(enc[r], "current_temperature", start, now)
    out = {r: mean_bins(rows[r], start, now) for r in POWER + TEMPS if rows.get(r)}
    out = {r: v for r, v in out.items() if any(x is not None for x in v)}
    st = {r: longest(rows.get(r) or [], start, now) for r in STATE + ("tryb",)}
    doing = [None if w is None else pump_doing(w, st["tryb"][i], st["co_grzeje"][i], st["odszranianie"][i])
             for i, w in enumerate(out.get("moc") or [])]
    if not doing and any(st["co_grzeje"]):                                  # bez czujnika mocy: pasek z tego, co pompa sama mówi, że grzeje
        doing = [pump_says(v) for v in st["co_grzeje"]]
    e, c = _kwh(out.get("moc") or []), _kwh(out.get("moc_cieplna") or [])
    both = [(a, b) for a, b in zip(out.get("moc") or [], out.get("moc_cieplna") or []) if a is not None and b is not None]
    used = sum(a for a, _ in both)                                          # COP tylko z chwil, w których znamy obie liczby
    return {"od": (local - BINS * STEP).isoformat(timespec="minutes"), "cofnij": back, "serie": out, "robi": doing, "prad_kwh": e, "cieplo_kwh": c,
            "cop": round(sum(b for _, b in both) / used, 1) if used * 0.25 >= 4 * PUMP_ON_W else None}
