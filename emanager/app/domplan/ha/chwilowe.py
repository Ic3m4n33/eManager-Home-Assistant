"""Ustawienia falownika, które eManager zmienił tylko na chwilę: ładowanie zmniejszone bez głównego licznika (bezpiecznik.py),
bateria trzymana dla auta (ev.py), poziom podniesiony na czas sprzedaży (sprzedaz.py) albo ładowania „na żądanie” (marki.py).

Plan na 48 godzin nie może wziąć takiej wartości za zwykłe ustawienie domu: liczy z tą, do której falownik wróci. Wyjątek to
zmniejszone ładowanie: do końca najbliższych tanich godzin obowiązuje naprawdę, więc tylko tam plan liczy z mniejszą mocą.
Wartość, którą w międzyczasie zmienił ktoś inny, zostaje taka, jaka jest."""
from __future__ import annotations

from datetime import datetime, timedelta

from .data import _num

_NIC = (None, "", "unknown", "unavailable")


def zmiany(store, cfg, now: datetime) -> dict:
    """→ {encja: {ustaw, bylo, jak}}; „bylo” = wartość, która wróci."""
    from . import marki as MK
    out: dict[str, dict] = {}

    def dodaj(encja, ustaw, bylo, jak="num"):
        if encja and ustaw not in _NIC and bylo not in _NIC:
            out[encja] = {"ustaw": ustaw, "bylo": bylo, "jak": jak or "tekst"}

    ws = store.writes_copy()
    for e in {r.get("encja") for w in ws[-60:] for r in w.get("zmiany") or [] if r.get("etap") == "laduj"}:
        if m := MK.moje(ws, e, now):
            dodaj(e, m["ustaw"], m["bylo"], m["jak"])
    ev = store.ev_copy()
    if T := ev.get("ogranicz"):
        dodaj(T["encja"], T["ustaw"], T["bylo"])
    if ev.get("trzyma"):
        dodaj((cfg.entities.inverter or {}).get("max_prad_rozladowania"), 0, ev.get("trzyma_bylo"))
    for r in (store.sale_copy().get("trwa") or {}).get("nast") or []:
        wczesniej = out.get(r["encja"])                       # sprzedaż zaczęta, gdy trwała inna chwilowa zmiana: wraca wartość sprzed obu
        bylo = r.get("wroc", r.get("bylo"))
        if wczesniej and str(wczesniej["ustaw"]) == str(bylo):
            bylo = wczesniej["bylo"]
        dodaj(r["encja"], r.get("ustaw"), bylo, r.get("jak"))
    return out


def nasze(store, cfg, states: dict, now: datetime) -> dict:
    """Czy w falowniku stoi nasza przerwa w ładowaniu (0 A) albo nasze okno ładowania, a nie ustawienie użytkownika.
    → {prad0, okno, zwrot}; zwrot = okno po przestawianiu za planem, które sterownik zaraz odda (okna.do_zwrotu)."""
    from . import okna as OK
    inv, prad, okno = cfg.entities.inverter or {}, None, None
    for w in reversed(store.writes_copy()):
        if w.get("wynik") == "blad":
            continue
        obce = w.get("zrodlo") == "zewnetrzna" or bool(w.get("reczne"))
        for r in w.get("zmiany") or []:
            if prad is None and r.get("rola") in ("prad_ladowania_tou", "prad_tou") and r.get("stan") != "blad":
                prad = not obce and _num(r.get("ustaw")) == 0
            if okno is None and r.get("rola") in (*OK.ROLE, "okno"):
                okno = not obce
        if prad is not None and okno is not None:
            break
    stoi, tanie = OK.okno(inv, states), OK._tanie(cfg)
    inne = stoi is not None and stoi != tanie and tanie[0] != tanie[1]
    T = store.ev_copy().get("ogranicz")                       # brak miejsca na bezpieczniku bez licznika: 0 A też jest nasze
    if T and not T["ustaw"] and T["encja"] == inv.get("prad_ladowania_tou"):
        prad = True
    return {"prad0": bool(prad), "okno": bool(okno and inne), "zwrot": OK.do_zwrotu(cfg, store, store.snapshot(), states, now)}


def zwykle(states: dict, zm: dict | None) -> dict:
    """Stany z HA, w których chwilowe wartości eManagera zastąpiono tymi, które wrócą."""
    from . import sterowniki as SW
    inne = {}
    for e, m in (zm or {}).items():
        st = states.get(e)
        if st and SW.matches(st.get("state"), m["ustaw"], m["jak"]):
            inne[e] = {**st, "state": str(m["bylo"])}
    return {**states, **inne} if inne else states


def slabsze_ladowanie(ev: dict | None, states: dict, volts: float | None, zwykla_w: float, okno, now: datetime) -> tuple[datetime, float] | None:
    """Ładowanie z sieci zmniejszone przez eManager → (do kiedy tak liczyć, ile watów). Do końca najbliższych tanich godzin;
    dalej plan liczy zwykłą moc, a gdy licznik nadal milczy, kolejne przeliczenie przesuwa tę granicę."""
    from .moc import _watts
    T = (ev or {}).get("ogranicz")
    cur = _num((states.get((T or {}).get("encja")) or {}).get("state"))
    if not T or cur is None or abs(cur - T["ustaw"]) > (T.get("tol") or .01):
        return None
    w = 0.0 if cur <= 0 else _watts({"teraz": cur, "jedn": T["jedn"]}, volts)
    if w is None:                                             # procenty albo nieznane napięcie: ta sama część zwykłej mocy
        w = zwykla_w * cur / T["bylo"] if T["bylo"] else 0.0
    koniec = now.replace(hour=okno[1].hour, minute=okno[1].minute, second=0, microsecond=0)
    return koniec if koniec > now else koniec + timedelta(days=1), min(w, zwykla_w)
