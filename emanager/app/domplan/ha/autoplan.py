"""Auto w planie: ile prądu potrzebuje, na którą godzinę i w których półgodzinach dostanie go najtaniej.

Potrzeba: do ustawionego % (gdy znamy baterię auta i jej pojemność) albo tyle kWh, ile dołożyć po każdym podłączeniu.
Bez tych danych nie zgadujemy – auto ładuje się po staremu, przez całe tanie okno (ev.py), a plan nie podaje kosztu.

Zasady wyboru półgodzin (plan 48 h baterii jest już policzony i auto go nie zmienia):
  • od najtańszej, przy równej cenie od najwcześniejszej; przed godziną wyjazdu,
  • najwyżej tyle mocy, ile zostaje na głównym bezpieczniku po domu i ładowaniu baterii,
  • nigdy w czasie sprzedaży z baterii,
  • poza tanim oknem tylko wtedy, gdy umiemy na ten czas zatrzymać rozładowanie baterii (bateria domu nie ładuje auta),
  • drożej niż tanie okno tylko za zgodą („zdąż na czas, nawet drożej”) albo w trybie Komfort (tam: od razu, po kolei),
  • na słońce z prognozy liczymy tylko tyle, ile w razie chmur da się jeszcze tanio dołożyć po nim.
Wybrane godziny wykonuje ev.step; to samo, co jest na ekranie, jest tym, co robi ładowarka.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from .data import _num
from .tryby import tryb

V, MIN_KW = 230.0, 6 * 230 / 1000
EFF = 0.9                 # z gniazdka do baterii auta
FUSE_MARGIN = 0.9
SUN_PART = 0.6            # tyle z prognozowanej nadwyżki słońca uznajemy za pewne
HALF = timedelta(minutes=30)
PUSTA_PCT = 1.0           # tyle ponad zapas to wciąż „pusta bateria” (dokładność odczytu)
STALE = timedelta(hours=2)  # starszego planu ładowarka nie słucha
GAP_S = 300               # dłuższej przerwy w odczytach nie doliczamy do energii sesji
LOST_H = 6                # po tak długiej przerwie nie wiadomo, czy to wciąż to samo podłączenie


def _state(states, e):
    return (states.get(e) or {}).get("state") if e else None


def sesja(ev: dict, E: dict, states: dict, car_w: float, status: str, now: datetime) -> dict:
    """Ile kWh auto dostało od podłączenia (co minutę) → pola do zapisania w ev.json."""
    if status in ("available", "none"):
        return {"sesja_kwh": 0.0, "sesja_t": None}
    t0 = ev.get("sesja_t")
    dt = (now - datetime.fromisoformat(t0)).total_seconds() if t0 else 0.0
    kwh = 0.0 if dt > LOST_H * 3600 else float(ev.get("sesja_kwh") or 0)
    if 0 < dt <= GAP_S:
        kwh += max(0.0, car_w) * dt / 3.6e6
    out = {"sesja_kwh": round(kwh, 4), "sesja_t": now.isoformat(timespec="seconds")}
    s = states.get(E.get("energia_sesji")) or {}
    if (x := _num(s.get("state"))) is not None:          # ładowarka liczy sama – jej licznik jest dokładniejszy
        out["sesja_kwh"] = round(x / 1000 if str((s.get("attributes") or {}).get("unit_of_measurement")).lower() == "wh" else x, 3)
    return out


def brakuje_kwh(d: dict, ev: dict, states: dict, komfort: bool = False, reszta: bool = False) -> float | None:
    """Ile kWh auto ma jeszcze dostać z sieci na wyznaczoną godzinę (reszta=True: ile brakuje do górnego celu). None = nie wiadomo.
    Tryb inteligentny z ustawionym minimum: z sieci tylko do minimum; wyżej słońce albo prąd tańszy od własnego słońca."""
    p, E = d.get("parametry") or {}, d.get("encje") or {}
    soc, cel, poj = _num(_state(states, E.get("bateria_auta"))), _num(p.get("cel_proc")), _num(p.get("pojemnosc_auta_kwh"))
    if soc is not None and not komfort and not reszta and _num(p.get("min_proc")):
        cel = min(cel or 100.0, _num(p.get("min_proc")))
    if soc is not None and (cel or poj):
        cel = cel or 100.0
        return 0.0 if soc >= cel else (cel - soc) / 100 * poj / EFF if poj else None
    ile = _num(p.get("cel_kwh"))
    if not ile or not (E.get("moc") or E.get("energia_sesji")):
        return None
    return max(0.0, ile - float(ev.get("sesja_kwh") or 0))


def gotowe_na(wyjazd, okno, now: datetime) -> datetime:
    """Najbliższa godzina wyjazdu; bez niej – koniec najbliższego taniego okna."""
    try:
        h, m = (int(x) for x in str(wyjazd or "").split(":")[:2])
        t = time(h % 24, m % 60)
    except ValueError:
        t = okno[1]
    now = now.replace(tzinfo=None)
    d = datetime.combine(now.date(), t)
    return d if d > now else d + timedelta(days=1)


def moze_trzymac(cfg, d: dict) -> bool:
    """Czy poza tanim oknem umiemy zatrzymać rozładowanie baterii domu i zobaczyć, kiedy auto skończyło (żeby ją puścić)."""
    return bool((cfg.entities.inverter or {}).get("max_prad_rozladowania")) and bool((d.get("encje") or {}).get("moc"))


def policz(d: dict | None, ev: dict, control: dict, states: dict, cfg, rows: list[dict], now: datetime) -> dict | None:
    """Plan auta z planu domu. rows: t, cena, cena_eks, tanie, import, eksport, stan. None = auta nie ma albo nie wiadomo, ile potrzebuje."""
    from . import ladowarki as LA
    from .ev import IDLE, MAX_A
    if not d or control.get("tryb") not in ("proba", "sterowanie") or not (control.get("urzadzenia") or {}).get("ev"):
        return None
    E, p = d.get("encje") or {}, d.get("parametry") or {}
    if LA.status(d, states) in IDLE:
        return None
    komfort = tryb(control, "ev") == "komfort"
    kwh = brakuje_kwh(d, ev, states, komfort)
    if kwh is None or not rows:
        return None
    lim = LA.max_a(d, states)
    faz = LA.fazy(d, ev)[0]
    kw = min(MAX_A, lim) * V * faz / 1000
    kw = min(kw, max(MIN_KW, float(ev["moc_max_w"]) / 1000)) if ev.get("moc_max_w") else kw
    do = gotowe_na(p.get("wyjazd"), cfg.cheap_window, now)
    w = wybierz(rows, kwh, now, do, kw, float(getattr(cfg, "main_fuse_a", 0) or 0), moze_trzymac(cfg, d),
                bool(p.get("drozej")) or komfort, bool(p.get("slonce")) and not komfort, zaraz=komfort, fazy=faz, bez=None if ev.get("trzyma") else ev.get("bez_trzymania"),
                pusta=float(getattr(cfg, "battery_min_pct", 0) or 0) + PUSTA_PCT, wiecej=0.0 if komfort or not _num(p.get("min_proc")) else (brakuje_kwh(d, ev, states, reszta=True) or 0.0) - kwh)
    return {**w, "potrzeba_kwh": round(kwh, 1), "do": do.strftime("%Y-%m-%dT%H:%M"), "wykonuje": control.get("tryb") == "sterowanie"}


def wybierz(rows, kwh, now, do, kw, fuse_a, trzyma, drozej, slonce, zaraz=False, wiecej=0.0, bez=None, pusta=0.0, fazy=1) -> dict:
    """zaraz: od razu po kolei zamiast od najtańszej (Komfort). wiecej: ile ponad minimum wolno dołożyć prądem tańszym od własnego słońca.
    bez: dzień, w którym baterii nie da się już zatrzymać (limit zapisów). pusta: od tego poziomu w dół bateria i tak nic nie odda, więc nie trzeba jej trzymać."""
    now = now.replace(tzinfo=None)
    tanie_do = max((r["cena"] for r in rows if r.get("tanie")), default=None)
    # bez taniego okna (jedna cena przez całą dobę) żadna godzina nie jest „droższa”: auto dostaje najtańsze z tych, które są
    cala_doba = all(r.get("tanie") for r in rows)
    siec, panele = [], []
    for r in rows:
        t = datetime.fromisoformat(r["t"])
        a, z = max(t, now), min(t + HALF, do)
        h = (z - a).total_seconds() / 3600
        if h <= 0.02 or r.get("stan") == "export":
            continue
        wolne = kw if not fuse_a else min(kw, fuse_a * FUSE_MARGIN * V / 1000 - (r.get("import") or 0) * 2)
        tani = r.get("tanie") or tanie_do is None or (tanie_do is not None and r["cena"] <= tanie_do + 0.01)
        pusty = (r.get("bateria") if r.get("bateria") is not None else 100) <= pusta
        if wolne >= MIN_KW and (r.get("tanie") or pusty or (trzyma and r["t"][:10] != bez)) and (tani or drozej):
            # przy tej samej cenie najpierw godziny, w których bateria i tak stoi: wieczorem niech zasila dom, a auto poczeka do nocy
            wolna = pusty or (r.get("tanie") and not cala_doba)
            siec.append((0 if zaraz else round(r["cena"], 1) + (0 if wolna else .01), t, wolne * h, r["cena"], (r.get("cena_eks") or 0) - r["cena"]))
        slon = min(kw, (r.get("eksport") or 0) * 2)
        if slonce and not r.get("tanie") and slon >= MIN_KW * fazy and (r.get("cena_eks") or 0) < r["cena"]:
            panele.append((t, slon * h * SUN_PART, r.get("cena_eks") or 0.0))
    # słońce: tylko tyle, ile po jego zachodzie da się jeszcze tanio dołożyć, gdyby nie zaświeciło
    ost = max((t for t, *_ in panele), default=None)
    zapas = sum(x[2] for x in siec if x[1] > ost and (tanie_do is None or x[3] <= tanie_do + 0.01)) if ost else 0.0
    left, sloty = min(kwh, zapas), {}
    for t, e, c in panele:
        if left > 0.01:
            sloty[t] = [min(e, left), c, "slonce"]
            left -= sloty[t][0]
    left = kwh - sum(x[0] for x in sloty.values())
    for _, t, e, c, _ in sorted(siec):
        if left <= 0.01:
            break
        if t in sloty:                                    # ta półgodzina jest już dla słońca
            continue
        sloty[t] = [min(e, left), c, "siec"]
        left -= sloty[t][0]
    # ponad minimum: tylko półgodziny, w których prąd z sieci kosztuje mniej, niż sieć płaci za własne słońce
    for _, t, e, c, zysk in sorted(siec):
        if wiecej > 0.3 and zysk > 0.01 and t not in sloty:
            sloty[t] = [min(e, wiecej), c, "okazja"]
            wiecej -= sloty[t][0]
    bloki = []
    for t in sorted(sloty):
        e, c, skad = sloty[t]
        z = min(t + HALF, do).strftime("%Y-%m-%dT%H:%M")
        if bloki and bloki[-1]["do"] == t.strftime("%Y-%m-%dT%H:%M") and bloki[-1]["skad"] == skad:
            bloki[-1].update(do=z, kwh=bloki[-1]["kwh"] + e, koszt_p=bloki[-1]["koszt_p"] + e * c)
        else:
            bloki.append({"od": t.strftime("%Y-%m-%dT%H:%M"), "do": z, "kwh": e, "koszt_p": e * c, "skad": skad})
    for b in bloki:
        b.update(kwh=round(b["kwh"], 1), koszt_p=round(b["koszt_p"], 1))
    # sieć była tania, ale falownik nie umie zatrzymać baterii domu: ekran musi to powiedzieć, bo z „nie ma tanich godzin” nic nie wynika
    return {"brak": "bateria" if left > 0.3 and not trzyma and len(siec) < len(rows) else None, "godziny": bloki, "koszt_p": round(sum(e * c for e, c, _ in sloty.values()), 1),
            "zabraknie_kwh": round(max(0.0, left), 1) if left > 0.3 else 0.0,
            "sloty": {t.strftime("%Y-%m-%dT%H:%M"): [round(e, 3), round(e * c, 2)] for t, (e, c, _) in sorted(sloty.items())}}


def dolicz(koszt: dict | None, auto: dict | None, dzis) -> dict | None:
    """Koszt auta do kosztu dnia i jutra – tylko gdy eManager naprawdę będzie je ładował."""
    if not koszt or not auto or not auto["wykonuje"]:
        return koszt
    ile = lambda d: sum(p for t, (_, p) in auto["sloty"].items() if t[:10] == d.isoformat())      # noqa: E731
    a, b, out = ile(dzis), ile(dzis + timedelta(days=1)), dict(koszt)
    out.update(reszta_p=round(koszt["reszta_p"] + a, 1), koniec_dnia_p=round(koszt["koniec_dnia_p"] + a, 1))
    if koszt.get("jutro_p") is not None:
        out["jutro_p"] = round(koszt["jutro_p"] + b, 1)
    return out


def jedna_cena(snap: dict | None) -> bool:
    """Prąd kosztuje tyle samo o każdej porze – czekanie na tanie okno nic nie da."""
    c = [r.get("cena") for r in (snap or {}).get("plan") or [] if r.get("cena") is not None]
    return len(c) >= 24 and max(c) - min(c) < 0.05


def teraz(snap: dict | None, now: datetime) -> str | None:
    """Co plan mówi o tej minucie: „siec” (ładuj), „okazja” (ładuj ponad minimum, bo prąd jest wyjątkowo tani), „czekaj”, None = planu auta nie ma albo jest nieaktualny."""
    a = (snap or {}).get("auto_plan")
    now = now.replace(tzinfo=None)
    if not a or not snap.get("czas") or now - datetime.fromisoformat(snap["czas"]) > STALE or now >= datetime.fromisoformat(a["do"]):
        return None
    return next((b["skad"] for b in a["godziny"] if b["skad"] != "slonce" and datetime.fromisoformat(b["od"]) <= now < datetime.fromisoformat(b["do"])), "czekaj")
