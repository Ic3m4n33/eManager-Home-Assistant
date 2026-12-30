"""Zapas w baterii przed burzą: ostrzeżenia MeteoAlarm (wbudowana integracja Home Assistant). Tylko odczyt.

Urządzenie „Ostrzeżenia pogodowe” dodaje się w Urządzeniach. Gdy przychodzi ostrzeżenie o wietrze, śniegu lub lodzie albo o burzy z piorunami na
wybranym poziomie (albo wyższym), plan trzyma w baterii ustawiony zapas od początku ostrzeżenia do jego końca. Potem wraca zwykły plan.
Zapas to życzenie w planie (model.Requirement), więc bateria dochodzi do niego najtańszą drogą, zanim zacznie się burza.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from ..model import Requirement
from .data import _num

HALF = timedelta(minutes=30)
FMT = "%Y-%m-%dT%H:%M"
RODZAJE = {1: "wiatr", 2: "snieg", 3: "burza"}      # numery typów MeteoAlarm; tylko te zrywają linie
PROG, ZAPAS = 3, 80                                 # pomarańczowy; procent baterii
NAJDLUZEJ_H = 36
ZDALNE_H = 48                                       # dalszych ostrzeżeń plan i tak nie obejmuje


def urzadzenie(devices: list[dict] | None) -> dict | None:
    return next((d for d in devices or [] if d.get("kategoria") == "ostrzezenia"), None)


def _numer(s) -> int | None:
    x = _num(str(s or "").split(";")[0].strip())
    return int(x) if x is not None else None


def _t(s, tz) -> datetime | None:
    try:
        t = s if isinstance(s, datetime) else datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.astimezone(tz).replace(tzinfo=None) if t.tzinfo else t


def ostrzezenie(devices, states: dict, tz, now: datetime) -> dict | None:
    """Ostrzeżenie, które teraz liczy się dla baterii: {od, do, rodzaj, poziom, zapas}."""
    d = urzadzenie(devices)
    s = states.get((d or {}).get("encje", {}).get("ostrzezenie") or "") or {}
    if not d or s.get("state") != "on":
        return None
    a, p, now = s.get("attributes") or {}, d.get("parametry") or {}, now.replace(tzinfo=None)
    lvl, typ = _numer(a.get("awareness_level")), _numer(a.get("awareness_type"))
    if typ not in RODZAJE or lvl is None or lvl < (_num(p.get("prog")) or PROG):
        return None
    od, do = _t(a.get("onset") or a.get("effective"), tz) or now, _t(a.get("expires"), tz)
    if do is None:
        do = max(od, now) + timedelta(hours=6)              # bez godziny końca: dopóki ostrzeżenie jest, zapas jest na 6 godzin do przodu
    do = min(do, od + timedelta(hours=NAJDLUZEJ_H))
    if do <= now or od > now + timedelta(hours=ZDALNE_H):
        return None
    return {"od": od.strftime(FMT), "do": do.strftime(FMT), "rodzaj": RODZAJE[typ], "poziom": lvl, "zapas": int(_num(p.get("zapas_proc")) or ZAPAS)}


def zyczenia(w: dict | None, slots: list, cap: float, pelna: bool) -> tuple:
    """pelna: falownik z jednym oknem ładowania (Solis, SolaX) trzyma baterię tylko w tym oknie, a w nim ładuje do pełna – zapas to wtedy 100%."""
    if not w or not slots:
        return ()
    od, do = datetime.fromisoformat(w["od"]), datetime.fromisoformat(w["do"])
    od = max(od.replace(minute=od.minute // 30 * 30), slots[0].start)
    if od >= do or od > slots[-1].start:
        return ()
    kara = 3 * max(max(x.import_p for x in slots), 10.0)
    return (Requirement(od, do, cap if pelna else cap * w["zapas"] / 100, kara),)
