"""Ładowarka samochodu (OCPP, np. Zaptec Go 2) w trybie Sterowanie – krok strażnika co minutę.

Wybór użytkownika:
- ładowanie w tanim oknie z taryfy, poza nim pauza (limit prądu 0 A) – chyba że „Ładuj teraz” w aplikacji,
- nie przekraczać głównego bezpiecznika (limit prądu auta = zapas przyłącza, z marginesem),
- bateria domu nie ładuje auta: w tanim oknie i tak nie rozładowuje (okno TOU); przy „Ładuj teraz” poza oknem
  eManager trzyma baterię (maks. prąd rozładowania 0 A) i przywraca poprzednią wartość, gdy auto skończy.

Zapis do ładowarki to limit prądu (number.*_maximum_current integracji OCPP) – pauza = 0 A (profil ładowania),
bez przerywania sesji. Każda zmiana w śladzie „Zmiany”. Próba: to samo, tylko wpis w dzienniku, bez zapisu.
"""
from __future__ import annotations

import math
import uuid
from datetime import datetime, time, timedelta

from ..model import SiteSpec
from . import autoplan as AP
from . import ladowarki as LA
from . import tryby as TR
from .adapter import in_window
from .apply import _num, _same, writes_today, AUTO_LIMIT_DEFAULT
from .flow import solar_surplus_w

V = 230.0
MIN_A = 6                 # poniżej 6 A samochód nie ładuje (norma IEC 61851)
MAX_A = 32
HEATER_A = 14             # tyle bierze grzałka wody (3 kW z zapasem)
IDLE_S = 600              # auto tyle sekund nic nie bierze → uznajemy, że skończyło
FUSE_MARGIN = 0.9         # zostaw 10% zapasu bezpiecznika
STEP_A = 2                # mniejsze zmiany limitu nie są warte zapisu
RAISE_EVERY_S = 120       # podnoszenie limitu najwyżej co 2 min (obniżanie – od razu)
NOW_HOURS = 6             # „Ładuj teraz” wygasa po 6 h albo po odłączeniu auta
IDLE = ("available", "unavailable", "unknown", "faulted", "none", "")


def ev_device(devices: list[dict]) -> dict | None:
    """Pierwsza ładowarka, którą eManager umie sterować: OCPP albo Zappi, Ohme, Wallbox i Hypervolt przez ich integracje (ladowarki.py)."""
    return next((d for d in devices if d.get("kategoria") == "ev" and LA.rodzaj(d)), None)


def _entry(src: str, recs: list[dict], now: datetime, dev: str = "ev") -> dict:
    opis = {lg: "; ".join(f"{r['co'][lg]}: {_v(r['bylo'])} → {_v(r['ustaw'])}" for r in recs) for lg in ("pl", "en")}
    return {"id": uuid.uuid4().hex[:12], "czas": now.strftime("%Y-%m-%dT%H:%M:%S"), "zrodlo": src, "urzadzenie": dev,
            "zmiany": recs, "wynik": "ok", "opis": opis}


def _v(x):
    return "?" if x is None else (f"{x:.0f} A" if isinstance(x, (int, float)) else str(x))


def wants_solar(store, cfg, d: dict, states: dict, now: datetime) -> bool:
    """Czy auto czeka teraz na słońce: podłączone, z włączoną opcją, nienaładowane i poza tanim oknem / „Ładuj teraz”."""
    E, p, over = d.get("encje") or {}, d.get("parametry") or {}, store.ev_copy().get("teraz_do")
    status = LA.status(d, states)
    soc, target = _num((states.get(E.get("bateria_auta")) or {}).get("state")), float(p.get("cel_proc") or 0)
    if AP.teraz(store.snapshot(), now) in ("siec", "okazja") or TR.tryb(store.control_copy(), "ev") == "komfort":
        return False                                                # zaplanowana półgodzina z sieci albo Komfort (bierze i tak)
    return bool(p.get("slonce")) and status not in IDLE and not (over and now < datetime.fromisoformat(over)) \
        and not (target and soc is not None and soc >= target) and not in_window(now.time(), *cfg.cheap_window)


def after_departure(dep: str | None, t: time, window: tuple[time, time]) -> bool:
    """Czy w TYM tanim oknie minęła już godzina wyjazdu (t jest w oknie). Liczymy od początku okna, także przez północ:
    wyjazd 07:30 kończy okno 01:00–08:00 pół godziny wcześniej, ale nie dotyczy okna, które zacznie się o 23:30."""
    try:
        h, m = (int(x) for x in str(dep or "").split(":")[:2])
    except ValueError:
        return False
    since = lambda x: (x.hour * 60 + x.minute - window[0].hour * 60 - window[0].minute) % 1440      # noqa: E731
    d = since(time(h % 24, m % 60))
    return 0 < d <= since(t)


ODDAJE_W, ODDAJE_S = 300, 180                             # bateria, która miała stać, oddaje tyle i tak długo: auto czeka
LACZ_S, LACZ_CO_S = 300, 6 * 3600                         # po 5 min bez odpowiedzi tryb bezpieczny i powiadomienie; następne najwcześniej po 6 h
DOM_ZAPAS_W = 2500                                        # tyle zostaje dla domu, gdy nikt nie patrzy na licznik, a historii jeszcze nie ma


def _ladowanie_w(cfg, flow: dict | None = None) -> float:
    pelna = float(getattr(cfg, "grid_charge_max_w", None) or getattr(cfg, "charge_w", None) or (flow or {}).get("ladowanie_w") or SiteSpec().grid_charge_w)
    ogr = (flow or {}).get("ladowanie_max_w")                # bez odczytu z CT ładowanie bywa zmniejszone (bezpiecznik.py)
    return pelna if ogr is None else min(pelna, float(ogr))


def _szczyt_domu(flow: dict | None) -> float:
    """Ile ten dom potrafi wziąć naraz: z jego historii, a do czasu pomiarów DOM_ZAPAS_W."""
    return float((flow or {}).get("dom_szczyt_w") or DOM_ZAPAS_W)


def fuse_headroom_a(cfg, flow: dict, car_w: float, fuse: float, cheap: bool) -> int:
    """Ile amperów może wziąć auto, żeby pobór z sieci nie przekroczył głównego bezpiecznika (z marginesem).
    Oddawanie do sieci nie zabiera miejsca, bo auto je zmniejsza (ale też go nie dodaje: słońce może zniknąć w każdej chwili).
    Bez odczytu z licznika sieci liczymy ostrożnie: cały dom z sieci i, w tanim oknie, bateria ładowana pełną mocą.
    Gdy nie ma nawet zużycia domu albo odczyty stanęły – najwyżej najmniejszy prąd ładowania, a gdy obok największego zużycia
    tego domu i ładującej się baterii nie zmieści się nawet on, auto czeka."""
    bateria = cheap or flow.get("laduje_plan")
    grid = _num(flow.get("siec"))
    if grid is not None and flow.get("siec_znana", True) and not flow.get("przyblizone") or flow.get("bez_licznika") and _num(flow.get("dom")) is not None and flow.get("dom_znany", True):
        grid = grid or 0.0
        wchodzi = max(0.0, grid) + (_num(flow.get("pv")) or 0.0) + max(0.0, -(_num(flow.get("bateria")) or 0.0))
        # auto bierze więcej, niż w ogóle wchodzi do domu: licznik się zaciął i pokazuje dom sprzed ładowania
        rest = max(0.0, grid) if car_w > wchodzi + 300 else max(0.0, grid - car_w)
        if flow.get("zaciety") or flow.get("bez_licznika"):                             # odczyt stoi w miejscu: nie widać, co dom właśnie włączył ani czy bateria zaczęła się ładować
            dom = _num(flow.get("dom")) or 0.0
            rest = max(rest, max(dom - min(car_w, dom), _szczyt_domu(flow)) + (_ladowanie_w(cfg, flow) if bateria else 0.0))
            return min(MIN_A, int(fuse * FUSE_MARGIN - rest / V))
    else:
        home = _num(flow.get("dom")) if flow.get("dom_znany", True) else None
        if home is None:
            return min(MIN_A, int(fuse * FUSE_MARGIN - (_szczyt_domu(flow) + (_ladowanie_w(cfg, flow) if bateria else 0.0)) / V))
        rest = home - car_w if home >= car_w else home
        if bateria:
            rest += _ladowanie_w(cfg, flow)
    return int(fuse * FUSE_MARGIN - rest / V)


def woda_czeka(store, now: datetime) -> bool:
    t = getattr(store, "eddi_copy", dict)().get("czeka_na_moc")
    return bool(t) and 0 <= (now - datetime.fromisoformat(t)).total_seconds() < 150


WSPOLNE = ("trzyma", "trzyma_bylo", "trzyma_dla")           # bateria domu jest jedna, więc trzymanie jest wspólne dla wszystkich aut


def auta(devices: list[dict]) -> list[dict]:
    """Wszystkie ładowarki, którymi eManager umie sterować – w kolejności z Urządzeń."""
    return [d for d in devices or [] if d.get("kategoria") == "ev" and LA.rodzaj(d)]


class Kolejne:
    """Store widziany oczami drugiej i dalszych ładowarek: własny stan (ev.json → „auta” → id) i własny plan, reszta wspólna."""

    def __init__(self, store, kto: str):
        self._store, self.kto = store, kto

    def __getattr__(self, n):
        return getattr(self._store, n)

    def ev_copy(self) -> dict:
        e = self._store.ev_copy()
        return {**((e.get("auta") or {}).get(self.kto) or {}), **{k: e[k] for k in WSPOLNE if k in e}}

    def ev_update(self, **kw) -> None:
        own = {k: v for k, v in kw.items() if k not in WSPOLNE}
        if len(own) < len(kw):
            self._store.ev_update(**{k: kw[k] for k in kw if k in WSPOLNE})
        if own:
            a = self._store.ev_copy().get("auta") or {}
            self._store.ev_update(auta={**a, self.kto: {**(a.get(self.kto) or {}), **own}})

    def snapshot(self) -> dict | None:
        s = self._store.snapshot()
        return s and {**s, "auto_plan": (s.get("auto_plany") or {}).get(self.kto)}


def widok(store, devices: list[dict], d: dict | None):
    """Store właściwy dla tej ładowarki: pierwsza ma stan główny, następne własny."""
    pierwsza = ev_device(devices)
    return store if d is None or pierwsza is None or d["id"] == pierwsza["id"] else Kolejne(store, d["id"])


def _porzadek(store, cars: list[dict]) -> None:
    """Usunięto pierwszą ładowarkę albo zmieniła się kolejność: stan idzie za swoją ładowarką, a stan usuniętych znika."""
    e = store.ev_copy()
    ids, a = [c["id"] for c in cars], dict(e.get("auta") or {})
    if e.get("dev") not in (None, ids[0]):
        glowny = {k: v for k, v in e.items() if k not in (*WSPOLNE, "auta")}
        nowy = a.pop(ids[0], {})
        if e["dev"] in ids:
            a[e["dev"]] = glowny
        store.ev_update(**{**{k: None for k in glowny}, **nowy, "dev": ids[0], "auta": a})
    elif e.get("dev") is None or set(a) - set(ids):
        store.ev_update(dev=ids[0], auta={k: v for k, v in a.items() if k in ids})


def _zwolnij_usuniete(client, store, states: dict, now: datetime, ids: set) -> None:
    """Ładowarka usunięta z Urządzeń: dostaje z powrotem swoje ustawienia, a jej „Ładuj teraz” nie przechodzi na następną."""
    e = store.ev_copy()
    if (e.get("marka") or {}).get("id", None) not in (None, *ids):
        _oddaj(client, store, None, states, e, now)
    for k, a in (e.get("auta") or {}).items():
        if k not in ids and a.get("marka"):
            _oddaj(client, Kolejne(store, k), None, states, a, now)
    if not ids and (e.get("teraz_do") or e.get("auta") or e.get("dev")):
        store.ev_update(teraz_do=None, auta={}, dev=None)


def step(client, store, cfg, devices: list[dict], states: dict, flow: dict, now: datetime, notice=None, selling: bool = False,
         przydzial: dict | None = None) -> dict | None:
    """Jeden krok dla wszystkich ładowarek (co minutę). Każda następna widzi na liczniku to, co przed chwilą dostały poprzednie,
    więc razem nie przekroczą bezpiecznika ani nie podzielą dwa razy tego samego słońca. Zwraca wynik pierwszej."""
    cars = auta(devices)
    _zwolnij_usuniete(client, store, states, now, {c["id"] for c in cars})
    if len(cars) < 2:
        if cars and store.ev_copy().get("auta"):
            _porzadek(store, cars)
        return _step(client, store, cfg, devices, states, flow, now, notice, selling, przydzial)
    _porzadek(store, cars)
    reszta, zajete, out = [d for d in devices if d.get("kategoria") != "ev"], 0.0, None
    for d in cars:
        f = dict(flow)
        for k in ("siec", "dom"):
            if zajete and _num(f.get(k)) is not None:
                f[k] = f[k] + zajete
        share = przydzial if przydzial is None or przydzial.get("auto_id") in (None, d["id"]) else {**przydzial, "auto_w": 0}
        r = _step(client, widok(store, devices, d), cfg, [d, *reszta], states, f, now, notice, selling, share)
        out = r if d is cars[0] else out
        w = next((x.get("w") or 0 for x in flow.get("urzadzenia") or [] if x.get("id") == d["id"]), 0) or 0
        faz, znane = LA.fazy(d, widok(store, devices, d).ev_copy())
        zajete += max(0.0, ((r or {}).get("prad") or 0) * V * faz - w)
        if not znane and (r or {}).get("stan") == "slonce":           # to auto na razie sprawdza, ile bierze: reszta słońca czeka na nie, a nie na następne
            zajete = max(zajete, (solar_surplus_w(f, w) or 0.0) - w)
    return out


def bez_lacznosci_w(store, devices: list[dict], now: datetime) -> float:
    """Ile watów może brać auto, którego eManager nie może teraz ograniczyć: ładowarka nie odpowiada od 5 minut albo nie przyjmuje poleceń."""
    out = 0.0
    for d in auta(devices):
        ev = widok(store, devices, d).ev_copy()
        L, M = ev.get("lacz") or {}, ev.get("marka") or {}
        if L.get("w") and (now - datetime.fromisoformat(L["od"])).total_seconds() >= LACZ_S:
            out += L["w"]
        elif not L and (M.get("blad") and M.get("razy", 0) >= LA.PROBY and M.get("id") == d["id"] or (ev.get("bledy") or 0) >= LA.PROBY) and (ev.get("ostatni") or {}).get("w"):
            out += ev["ostatni"]["w"]
    return out


def _bez_lacznosci(client, store, cfg, d, states, ev, flow, now, notice, dry) -> dict:
    """Ładowarka nie odpowiada (chmura producenta, internet, Wi-Fi albo OCPP). Nic do niej nie wysyłamy i nie zakładamy, że auto stoi:
    rezerwujemy mu prąd, który ostatnio brało (bezpiecznik.py), i nie pozwalamy zasilać go z baterii domu."""
    L, ost = dict(ev.get("lacz") or {}), ev.get("ostatni") or {}
    if not L:
        L = {"od": now.isoformat(timespec="seconds"), "w": ost.get("w") or 0, "auto": bool(ost.get("auto"))}
        if L["w"] and LA.prad(d, states) is not None:                # ładowarka straciła swoją chmurę i sama dobiera prąd: liczymy tyle, ile to auto potrafi wziąć
            calosc = LA.max_a(d, states) * V * LA.fazy(d, ev)[0]
            L["w"] = max(L["w"], round(min(calosc, ev.get("moc_max_w") or calosc)))
    if L["w"]:                                                       # dom bierze dużo mniej niż samo auto: ono już nie ładuje
        dom = _num(flow.get("dom")) if flow.get("dom_znany", True) and not flow.get("zaciety") else None
        L["bez"] = L.get("bez", 0) + 1 if dom is not None and dom < 0.7 * L["w"] else 0
        if L["bez"] >= 3:
            L["w"] = 0
    bat = (_num(flow.get("bateria")) or 0.0) if flow.get("bateria_znana", True) else 0.0
    if dry or not L["w"]:
        _release_hold(client, store, cfg, ev, now, notice)
    elif not ev.get("trzyma") and bat < -ODDAJE_W and AP.moze_trzymac(cfg, d):
        _hold(client, store, cfg, ev, now, notice, ponad=4)
    od = datetime.fromisoformat(L["od"])
    if not L.get("powiadom") and (now - od).total_seconds() >= LACZ_S:
        L["powiadom"] = True
        ostatnio = ev.get("lacz_t")
        if L["auto"] and notice and not (ostatnio and (now - datetime.fromisoformat(ostatnio)).total_seconds() < LACZ_CO_S):      # chmura, która zrywa co chwilę, nie zasypie telefonu
            store.ev_update(lacz_t=now.isoformat(timespec="seconds"))
            L["napisane"] = True
            notice("ev_lacznosc:" + now.strftime("%Y-%m-%dT%H:%M"), *_tekst_lacznosci(d, L, od, dry))
    store.ev_update(lacz=L, stan="brak_lacznosci" if L["auto"] else "brak_auta", prad=None)
    return {"stan": "brak_lacznosci" if L["auto"] else "brak_auta"}


def _tekst_lacznosci(d: dict, L: dict, od: datetime, dry: bool) -> tuple[str, str]:
    amp = LA.rodzaj(d) == "amp"
    pl = f"Ładowarka auta nie odpowiada od {od:%H:%M}, więc eManager nie może jej teraz zatrzymać ani zmienić prądu. "
    en = f"The car charger hasn't answered since {od:%H:%M}, so eManager can't stop it or change its current right now. "
    if L["w"] and not dry:
        pl += "Auto może nadal ładować się tak jak wcześniej, dlatego bateria domu go nie zasila, a jej ładowanie z sieci zmniejszę, gdyby razem nie mieściły się na bezpieczniku. "
        en += "The car may still be charging as before, so the home battery won't feed it, and I'll reduce the battery's grid charging if both don't fit on the main fuse. "
    elif not L["w"]:
        pl += "Gdy odłączyła się, auto nie ładowało się. "
        en += "The car wasn't charging when it dropped out. "
    return (pl + ("Sprawdź sieć ładowarki i integrację OCPP w Home Assistant." if amp else "Sprawdź internet, Wi-Fi ładowarki i aplikację producenta."),
            en + ("Check the charger's network and the OCPP integration in Home Assistant." if amp else "Check the internet, the charger's Wi-Fi and the maker's app."))


def _lacznosc_wrocila(store, ev, now, notice) -> None:
    L = ev["lacz"]
    store.ev_update(lacz=None)
    if L.get("napisane") and notice:
        od = datetime.fromisoformat(L["od"])
        notice("ev_lacznosc:" + now.strftime("%Y-%m-%dT%H:%M"), f"Ładowarka auta znów odpowiada. Nie było z nią połączenia od {od:%H:%M} do {now:%H:%M}.",
               f"The car charger is answering again. It was out from {od:%H:%M} to {now:%H:%M}.")


def _inne_laduja(store, flow: dict, id_: str | None) -> bool:
    """Czy to kolejne auto, a któreś wcześniejsze właśnie ładuje (dostało prąd albo go bierze)."""
    kto = getattr(store, "kto", "")
    if not kto:
        return False
    e = store._store.ev_copy()
    return any((_num(x.get("prad")) or 0) > 0 for x in (e, *(v for k, v in (e.get("auta") or {}).items() if k != kto))) or \
        any(x.get("kategoria") == "ev" and x.get("id") != id_ and (_num(x.get("w")) or 0) > 300 for x in flow.get("urzadzenia") or [])


def _step(client, store, cfg, devices: list[dict], states: dict, flow: dict, now: datetime, notice=None, selling: bool = False,
         przydzial: dict | None = None) -> dict | None:
    """Jeden krok (co minutę). przydzial – decyzja rozdzielacza nadwyżki (gdy steruje); None = auto samo liczy nadwyżkę. Zwraca {"stan", "prad", ...} albo None (ładowarka nie jest sterowana)."""
    c = store.control_copy()
    if (o := _przy_octopusie(client, store, cfg, devices, states, now, c, notice)) is not None:
        if store.ev_copy().get("marka"):
            _oddaj(client, store, next((x for x in devices if x.get("id") == store.ev_copy()["marka"].get("id")), None), states, store.ev_copy(), now)
        return o
    mode, on = c.get("tryb"), (c.get("urzadzenia") or {}).get("ev")
    ev = store.ev_copy()
    d = ev_device(devices)
    was = (ev.get("marka") or {}).get("urz")
    if d and was and was["id"] == d["id"] and (was["marka"], was["encje"]) != (d.get("marka"), d.get("encje")):      # pod tą samą nazwą jest już inna ładowarka
        _oddaj(client, store, None, states, ev, now)
        store.ev_update(marka=None)
        ev = store.ev_copy()
    if ev.get("marka") and d and (mode != "sterowanie" or not on):
        _oddaj(client, store, next((x for x in devices if x.get("id") == ev["marka"].get("id")), None), states, ev, now,
               _po_petli_a(cfg, flow) if c.get("petla") else None)
    if mode not in ("sterowanie", "proba") or not on or not d:
        _release_hold(client, store, cfg, ev, now, notice)          # bezpiecznie: nic nie trzymamy
        if ev.get("stan") and c.get("petla") and d and on:
            _po_petli(client, store, cfg, d, states, now, flow)
        if ev.get("stan") or ev.get("lacz"):
            store.ev_update(stan=None, prad=None, lacz=None, ostatni=None)
        return None
    dry = mode == "proba"
    E = d.get("encje") or {}
    marka = LA.rodzaj(d) in LA.MARKI
    lim_e = E.get("limit_pradu")
    if not LA.laczy(d, states) and (ev.get("lacz") or ev.get("ostatni")):       # odpowiadała i przestała
        return _bez_lacznosci(client, store, cfg, d, states, ev, flow, now, notice, dry)
    if ev.get("lacz"):
        _lacznosc_wrocila(store, ev, now, notice)
        ev = store.ev_copy()
    status = LA.status(d, states)
    connected = status not in IDLE
    over = ev.get("teraz_do")
    override = bool(over) and now < datetime.fromisoformat(over)
    if not connected or (over and not override):
        if over:
            store.ev_update(teraz_do=None)                          # odłączone albo wygasło → koniec „Ładuj teraz”
        override = False
    car_w = next((x.get("w") or 0 for x in flow.get("urzadzenia") or [] if x.get("id") == d.get("id")), 0) or 0
    store.ev_update(**AP.sesja(ev, E, states, car_w, status, now))
    if not connected:
        if (ev.get("fazy") or {}).get("pewne"):                       # następne może być inne auto
            store.ev_update(fazy={**ev["fazy"], "pewne": False, "a": 0})
        _release_hold(client, store, cfg, ev, now, notice)
        store.ev_update(stan="brak_auta", prad=None, ostatni={"auto": False, "w": 0})
        return {"stan": "brak_auta"}
    p = d.get("parametry") or {}
    from . import live
    from . import okna as OK
    cheap_now = in_window(now.time(), *cfg.cheap_window)
    cheap = cheap_now and not selling                               # w czasie sprzedaży z baterii samo nic się nie włącza; tylko „Ładuj teraz”
    # zapas bezpiecznika: wszystko, co idzie przez licznik, oprócz samego auta
    emax = LA.max_a(d, states)
    fuse = float(getattr(cfg, "main_fuse_a", 0) or 0)
    head = fuse_headroom_a(cfg, flow, car_w, fuse, cheap) if fuse else min(MIN_A, int(emax)) if flow.get("bez_licznika") else int(emax)
    if flow.get("bez_licznika") and _inne_laduja(store, flow, d.get("id")):       # nie widać, ile bierze dom: drugie auto czeka na pierwsze, żeby dwa razy 6 A nie zajęło tego samego miejsca
        head -= MIN_A
    min_a, teraz_a = LA.min_a(d, states), LA.prad(d, states)
    if nowe := LA.poznaj_fazy(d, ev, teraz_a, car_w, now):
        store.ev_update(fazy=nowe)
        ev = store.ev_copy()
    faz, znane = LA.fazy(d, ev)                                      # słońce liczymy w watach, a ładowarka chce amperów na fazę
    # po poleceniu moc auta z chmury bywa jeszcze stara (0 W), a licznik już je widzi: to nie jest nowe zużycie domu, więc nie obniżamy prądu bez potrzeby
    spozniona = bool(teraz_a) and LA.po_poleceniu(d, ev, now) and car_w < teraz_a * V * 0.5 and _num(flow.get("siec")) is not None and flow.get("siec_znana", True) and not flow.get("bez_licznika")
    if spozniona and fuse and flow["siec"] <= fuse * FUSE_MARGIN * V:
        head = max(head, int(teraz_a))
    if marka and car_w < 500 and not cheap_now and flow.get("bateria_znana", True):   # poza tanim oknem bateria na czas ładowania staje: dom przejdzie wtedy na sieć
        head -= math.ceil(max(0.0, -(_num(flow.get("bateria")) or 0.0)) / V)
    if woda_czeka(store, now):                                       # Komfort wody czeka na miejsce: auto ustępuje grzałce
        head -= HEATER_A
    from . import wezwania as WZ
    if override and WZ.zajety(store, now):                           # falownikiem steruje Axle, więc baterii nie da się zatrzymać: „Ładuj teraz” najmniejszym prądem, żeby auto nie opróżniło baterii
        head = min(head, MIN_A)
    # cel SOC auta: ładuj aż bateria auta osiągnie próg (gdy jest encja SOC i ustawiony cel)
    soc = _num((states.get(E.get("bateria_auta")) or {}).get("state")) if E.get("bateria_auta") else None
    target_pct = float(p.get("cel_proc") or 0)
    komfort = TR.tryb(c, "ev") == "komfort"
    left_kwh = AP.brakuje_kwh(d, store.ev_copy(), states, komfort)
    done = soc is not None and target_pct and soc >= target_pct
    dostalo = left_kwh == 0 and not done                             # „dołóż N kWh” gotowe: z sieci już nie, darmowe słońce nadal może
    plan = AP.teraz(store.snapshot(), now) if left_kwh is not None else None      # None = po staremu: całe tanie okno
    if left_kwh is None and AP.jedna_cena(store.snapshot()):          # nie wiemy, ile auto potrzebuje, a taniego okna nie ma: od razu, a ze słońcem – nocą to, czego nie dało
        plan = "siec" if not p.get("slonce") or now.hour < 6 else "czekaj"
    if komfort:
        plan = "siec"                                                # Komfort: od razu, o każdej porze
    if dostalo and plan != "okazja":
        plan = "czekaj"
    if plan:                                                         # godziny wybrane w planie, także poza tanim oknem
        cheap = plan in ("siec", "okazja") and not selling
    past_dep = plan is None and cheap and after_departure(p.get("wyjazd"), now.time(), cfg.cheap_window)
    # nadwyżka słońca (opcja): moc z paneli, która BEZ auta poszłaby w eksport; prąd z baterii się nie liczy (flow.solar_surplus_w),
    # a gdy eManager sprzedaje z baterii (selling), auto z nadwyżki nie ładuje.
    # Bateria domu ma pierwszeństwo samoistnie: gdy się ładuje, eksportu nie ma, więc nadwyżki dla auta też nie.
    moc_w = LA.moc_teraz(d, ev, states, car_w, now)
    solar_a = max(0.0, (solar_surplus_w(flow, moc_w) or 0.0) / (V * faz)) if (p.get("slonce") or komfort) and not selling else 0.0
    if przydzial is not None and p.get("slonce"):
        solar_a = przydzial["auto_w"] / (V * faz) + 1e-6
    if not znane and solar_a >= min_a:                               # nie wiadomo, na ilu fazach ładuje auto: najpierw najmniejszy prąd, po zmierzeniu mocy reszta
        solar_a = min_a
    stary = LA.stary_odczyt(d, ev, now)
    zlecone = (ev["marka"].get("amp") if stary else None) or teraz_a or 0
    if marka and LA.rodzaj(d) not in LA.TRYBY and ev.get("stan") == "slonce" and not selling and zlecone:
        F = ev.get("fazy") or {}
        if not znane and zlecone == min_a and (stary or F.get("a") == min_a and (now - datetime.fromisoformat(F["od"])).total_seconds() < LA.FAZY_CHMURA_S):
            solar_a = min_a                                          # sprawdzenie faz trwa do końca, żeby nie trzeba było go powtarzać
        elif stary:
            solar_a = min(solar_a, zlecone)                          # prąd podnosimy dopiero, gdy widać skutek poprzedniej zmiany
    if spozniona and ev.get("stan") == "slonce" and not selling and flow["siec"] <= ODDAJE_W and (_num(flow.get("bateria")) or 0.0) >= -ODDAJE_W:
        solar_a = max(solar_a, teraz_a)
    solar_ok = solar_a >= min_a
    allowed = (not done) and ((cheap and not past_dep) or override or solar_ok)
    cap = head if ((cheap and not past_dep) or override) else (min(head, int(solar_a)) if solar_ok else 0)   # ze słońca tylko tyle, ile daje słońce
    target = float(min(emax, cap)) if allowed else 0.0
    if target < min_a:                                               # także ujemny zapas: przeciążony bezpiecznik → 0 A, nigdy „minus”
        target = 0.0                                                 # za mało zapasu/słońca, by w ogóle ładować
    pelny = min(emax, max(MIN_A, round((ev.get("moc_max_w") or emax * V) / V)))       # tyle bierze to auto, gdy ładowarka nie zna amperów
    ze_slonca = solar_ok and not (cheap and not past_dep) and not override
    if marka:
        target = LA.cel(d, target, ze_slonca, max(pelny, round((ev.get("moc_max_w") or 0) / V)) if ze_slonca else pelny, teraz_a == 0)      # auto 11 kW z Ohme rusza ze słońca dopiero, gdy jest całe 11 kW
        target = _nieposluszna(store, d, states, ev, target, emax, now, notice)
    cur = LA.prad(d, states, pelny)
    if car_w > 1000 and cur and not LA.stary_odczyt(d, ev, now) and (cur >= emax - STEP_A or car_w < cur * V * faz * 0.85) and car_w > (ev.get("moc_max_w") or 0):
        store.ev_update(moc_max_w=round(car_w))                      # ile to auto naprawdę bierze – z tą mocą liczy plan
    toczone = bool((store.snapshot() or {}).get("okna_toczone"))
    stoi = OK.bateria_stoi(cfg, store.snapshot(), states, now) if toczone else cheap_now       # okno falownika nie zawsze jest całym tanim oknem
    if not stoi and not ev.get("trzyma") and flow.get("bateria_znana", True) and (_num(flow.get("bateria")) or 0.0) > -100:      # pusta bateria nic nie odda: nie ma czego trzymać; trzymana też pokazuje 0 W
        dom_soc = _num((states.get(getattr(cfg.entities, "soc", None)) or {}).get("state"))
        dno = live.inverter_min_pct(getattr(cfg.entities, "inverter", None) or {}, states)
        dno = dno if dno is not None else float(getattr(cfg, "battery_min_pct", 0) or 0)
        stoi = dom_soc is not None and dom_soc <= dno + AP.PUSTA_PCT
    if cheap_now and not toczone:                                    # falownik miał stać w tanich godzinach, a oddaje prąd: auto nie może z tego korzystać
        bat = _num(flow.get("bateria")) if flow.get("bateria_znana", True) else None
        od = ev.get("oddaje_od")
        if bat is not None and bat < -ODDAJE_W:
            store.ev_update(oddaje_od=od or now.isoformat(timespec="seconds"))
        elif od and not ev.get("trzyma"):
            store.ev_update(oddaje_od=None)
            od = None
        oddaje = bool(od) and (now - datetime.fromisoformat(od)).total_seconds() >= ODDAJE_S
        stoi = stoi and not oddaje
    else:
        oddaje = False
        if ev.get("oddaje_od"):
            store.ev_update(oddaje_od=None)
    poza = (bool(plan) or toczone or oddaje) and not override and cheap and not stoi and target > 0      # z sieci poza tanim oknem: bateria domu musi stać
    if car_w > 500 or not cur:
        store.ev_update(pobor_t=now.isoformat(timespec="seconds"))
    bierze = car_w > 500 or not cur or not ev.get("pobor_t") or (now - datetime.fromisoformat(ev["pobor_t"])).total_seconds() < IDLE_S
    tylko_slonce = False
    trzyma = poza and bierze                                         # auto pełne i nic nie bierze → bateria domu wraca do pracy
    if trzyma and not dry:
        if AP.moze_trzymac(cfg, d):
            _hold(client, store, cfg, ev, now, notice)
        if not store.ev_copy().get("trzyma"):
            tylko_slonce = solar_ok and head >= MIN_A                 # baterii nie da się zatrzymać: z sieci czekamy, ale słońce, które idzie do sieci, auto bierze od razu
            target = float(min(emax, head, int(solar_a))) if tylko_slonce else 0.0
            if tylko_slonce and marka:
                target = LA.cel(d, target, True, pelny, cur == 0)
                target = _nieposluszna(store, d, states, ev, target, emax, now, notice)
            ze_slonca = ze_slonca or tylko_slonce
            store.ev_update(bez_trzymania=now.strftime("%Y-%m-%d"))  # dziś już się nie uda (np. limit zapisów) – plan wybierze inne godziny
    why = ("pelne" if done else ("komfort" if komfort else "okno") if cheap and not past_dep
           else "teraz" if override else "slonce" if solar_ok else "po_wyjezdzie" if past_dep else "dostalo" if dostalo else "plan" if plan else "czeka")
    if tylko_slonce and target:
        why = "slonce"
    if allowed and target == 0:
        why = "bez_trzymania" if poza else "bezpiecznik"
    if selling and why in ("czeka", "plan", "dostalo"):
        why = "sprzedaz"
    dane = max(cur or 0.0, target) * V * faz                                # tyle auto może brać, gdyby ładowarka zaraz zamilkła
    store.ev_update(ostatni={"auto": True, "w": round(max(car_w, min(dane, ev.get("moc_max_w") or dane))) if bierze else 0})
    store.ev_update(stan=why, prad=target, cel=(target_pct or None) if soc is not None else None, soc=soc)
    z_baterii = False
    # trzymanie baterii: tylko „Ładuj teraz” poza tanim oknem, gdy auto naprawdę ładuje
    if dry:                                                          # Próba nie trzyma; to, co trzymało Sterowanie, zwalniamy
        _release_hold(client, store, cfg, ev, now, notice)
    elif trzyma and target > 0:
        pass                                                         # już trzyma (wyżej)
    elif marka and override and why in ("bezpiecznik", "teraz") and car_w <= 500 and ev.get("trzyma") and LA.swiezy_stop(ev, now):
        pass                                                         # krótka przerwa na czajnik: bez dwóch zapisów do falownika
    elif override and not stoi and car_w > 500:
        _hold(client, store, cfg, ev, now, notice, ponad=10)
        z_baterii = not store.ev_copy().get("trzyma")                # „Ładuj teraz” idzie dalej, ale ekran mówi, skąd może iść prąd
    else:
        _release_hold(client, store, cfg, ev, now, notice)
    if bool(ev.get("z_baterii")) != z_baterii:
        store.ev_update(z_baterii=z_baterii)
    if marka:
        return _krok_marki(client, store, d, states, ev, now, notice, dry, target, ze_slonca, why, override, plan)
    if cur is not None and (_same(cur, target) or (target > 0 and cur > 0 and abs(target - cur) < STEP_A)):
        return {"stan": why, "prad": cur}
    if cur is not None and target > cur > 0:                        # podnoszenie – nie częściej niż co 2 min
        last = ev.get("podniesiono")
        if last and (now - datetime.fromisoformat(last)).total_seconds() < RAISE_EVERY_S:
            return {"stan": why, "prad": cur}
    rec = {"rola": "ev_limit", "co": {"pl": "Ładowarka – limit prądu", "en": "Charger – current limit"},
           "encja": lim_e, "bylo": cur, "ustaw": target}
    if dry:                                                          # Próba: wpis, bez zapisu
        sig = f"ev|{why}|{target:.0f}"
        if not any(x.get("sig") == sig and str(x.get("czas", ""))[:13] == now.strftime("%Y-%m-%dT%H") for x in store.trial_copy()):
            store.add_trial({"czas": now.strftime("%Y-%m-%dT%H:%M"), "dry": True, "sig": sig, "stan": "zapis", "ile": 0,
                             "zmiany": [{"co": rec["co"], "encja": lim_e, "teraz": cur, "powinno": target}], "limit": 0, "uzyte": 0})
        return {"stan": why, "prad": target, "proba": True}
    bledy, proba_t = ev.get("bledy") or 0, ev.get("blad_t")
    if bledy >= LA.PROBY and proba_t and (now - datetime.fromisoformat(proba_t)).total_seconds() < LACZ_S:
        return {"stan": why, "prad": cur, "czeka": "odmowa"}           # ładowarka odmawia: następna próba co 5 min
    try:
        client.set_number(lim_e, target, confirmed=True)
        rec["stan"] = "potwierdzone"
    except Exception as e:  # noqa: BLE001
        rec.update(stan="blad", blad=str(e)[:200])
    entry = _entry("auto", [rec], now)
    if rec["stan"] == "blad":
        entry["wynik"] = "blad"
        store.ev_update(bledy=bledy + 1, blad_t=now.isoformat(timespec="seconds"))
        if bledy + 1 == LA.PROBY and notice:
            notice("ev_glucha:" + now.strftime("%Y-%m-%d"), "Ładowarka odrzuca zmianę prądu wysyłaną przez OCPP, więc eManager nie może jej teraz ograniczyć. Sprawdź integrację OCPP w Home Assistant i czy ładowarka obsługuje Smart Charging. Próbuję dalej co 5 minut.",
                   "The charger refuses the current change sent over OCPP, so eManager can't limit it right now. Check the OCPP integration in Home Assistant and that the charger supports Smart Charging. I'll keep trying every 5 minutes.")
    elif bledy:
        store.ev_update(bledy=0, blad_t=None)
    store.add_write(entry)
    if rec["stan"] == "blad":
        return {"stan": why, "prad": cur, "czeka": "odmowa"}
    if target > (cur or 0):
        store.ev_update(podniesiono=now.isoformat(timespec="seconds"))
    # powiadomienia tylko przy pauzie / wznowieniu (nie przy każdej korekcie limitu)
    _powiedz(notice, entry, cur, target, why, plan, target_pct)
    return {"stan": why, "prad": target}


def _przy_octopusie(client, store, cfg, devices, states, now, c, notice) -> dict | None:
    """Intelligent Go: ładowaniem steruje Octopus, więc ładowarki nie ruszamy. Pilnujemy tylko, żeby auto nie brało prądu z baterii domu."""
    from . import octopus_dod as OD
    from . import okna as OK
    if not OD.steruje_autem(devices, states):
        return None
    ev, w = store.ev_copy(), OD.auto_w(devices, states)
    trzymac = c.get("tryb") == "sterowanie" and (c.get("urzadzenia") or {}).get("falownik")
    stoi = OK.bateria_stoi(cfg, store.snapshot(), states, now) if (store.snapshot() or {}).get("okna_toczone") else in_window(now.time(), *cfg.cheap_window)
    if trzymac and not stoi and (w or 0) > 500:
        _hold(client, store, cfg, ev, now, notice, ponad=4)
    else:
        _release_hold(client, store, cfg, ev, now, notice)
    store.ev_update(stan="octopus", prad=None, teraz_do=None)
    return {"stan": "octopus"}


def _nieposluszna(store, d, states, ev, target: float, emax: float, now: datetime, notice) -> float:
    """Zaptec daje autu więcej, niż mu pozwoliliśmy, przez 5 minut: limitowi nie można ufać, więc do końca dnia tylko pełny prąd albo stop."""
    dzis = now.strftime("%Y-%m-%d")
    if LA.nie_slucha(d, states) and not LA.po_poleceniu(d, ev, now):
        od = ev.get("nie_slucha_od") or now.isoformat(timespec="seconds")
        if (now - datetime.fromisoformat(od)).total_seconds() >= LACZ_S and ev.get("bez_limitu") != dzis:
            store.ev_update(bez_limitu=dzis)
            ev = {**ev, "bez_limitu": dzis}
            if notice:
                notice("ev_glucha:" + dzis, "Ładowarka Zaptec daje autu więcej prądu, niż ustawił eManager. Dziś będę ją tylko włączać na pełny prąd albo zatrzymywać, żeby nie przeciążyć bezpiecznika. Wyłącz w Zaptec Portal tryb stand-alone i Zaptec Sense.",
                       "The Zaptec charger gives the car more current than eManager set. For today I'll only run it at full current or stop it, to protect the main fuse. In the Zaptec Portal, turn off stand-alone mode and Zaptec Sense.")
        if not ev.get("nie_slucha_od"):
            store.ev_update(nie_slucha_od=od)
    elif ev.get("nie_slucha_od"):
        store.ev_update(nie_slucha_od=None)
    return target if ev.get("bez_limitu") != dzis or target >= emax - 1 else 0.0


def _krok_marki(client, store, d, states, ev, now, notice, dry, target, slonce, why, prosba, plan) -> dict:
    """Zappi, Ohme, Wallbox, Hypervolt: polecenia ich integracji zamiast limitu 0 A."""
    ev, cur = store.ev_copy(), LA.prad(d, states)
    od_prosby = datetime.fromisoformat(ev["teraz_do"]) - timedelta(hours=NOW_HOURS) if prosba and ev.get("teraz_do") else None
    zmiana = (ev.get("marka") or {}).get("prad_t")                    # prośba użytkownika podnosi prąd od razu, ale tylko raz
    target = LA.spokojnie(d, states, target, ev, now, slonce, bool(od_prosby) and (not zmiana or od_prosby >= datetime.fromisoformat(zmiana)))
    kom = [list(k) for k in LA.polecenia(d, states, target, slonce)] if cur is not None else []      # bez odczytu nic nie zapisujemy
    if not kom:
        if cur is not None and (ev.get("marka") or {}).get("blad"):
            store.ev_update(marka={**ev["marka"], "blad": False})      # ładowarka jest już tam, gdzie miała być
        return {"stan": why, "prad": target if cur else cur}
    recs = LA.opis(d, kom, states)
    if dry:
        sig = f"ev|{why}|{recs[-1]['ustaw']}"
        if not any(x.get("sig") == sig and str(x.get("czas", ""))[:13] == now.strftime("%Y-%m-%dT%H") for x in store.trial_copy()):
            store.add_trial({"czas": now.strftime("%Y-%m-%dT%H:%M"), "dry": True, "sig": sig, "stan": "zapis", "ile": 0,
                             "zmiany": [{"co": r["co"], "encja": r["encja"], "teraz": r["bylo"], "powinno": r["ustaw"]} for r in recs], "limit": 0, "uzyte": 0})
        return {"stan": why, "prad": target, "proba": True}
    # „Ładuj teraz” włącza od razu, ale po wstrzymaniu przez bezpiecznik i ono czeka: inaczej ładowarka i bateria przełączałyby się w kółko
    stop = (ev.get("marka") or {}).get("stop")
    nowa = prosba and ev.get("teraz_do") and (not stop or datetime.fromisoformat(ev["teraz_do"]) - timedelta(hours=NOW_HOURS) >= datetime.fromisoformat(stop))
    if czemu := LA.wolno_wyslac(ev, kom, now, bool(nowa), obniza=target < (cur or 0), przerwa=LA.PRAD_CO_S if LA.rodzaj(d) == "zaptec" else LA.WLACZ_S):
        return {"stan": why, "prad": cur, "czeka": czemu}
    M = {**LA.zanotuj(ev, kom, now, LA.zapamietaj(d, states)), "id": d.get("id"), "amp": target,
         "urz": {k: d.get(k) for k in ("id", "kategoria", "marka", "encje")}}         # komu oddać ustawienia, także po usunięciu albo wymianie ładowarki
    try:
        for dom, svc, x in kom:
            client.charger_call(dom, svc, x, confirmed=True)
        for r in recs:
            r["stan"] = "potwierdzone"
    except Exception as e:  # noqa: BLE001
        for r in recs:
            r.update(stan=r.get("stan") or "blad", blad=str(e)[:200])
    store.ev_update(marka=M)
    entry = _entry("auto", recs, now)
    M["blad"] = any(r["stan"] == "blad" for r in recs)
    store.ev_update(marka=M)
    if M["blad"]:
        entry["wynik"] = "blad"
    store.add_write(entry)
    if M["razy"] == LA.PROBY and notice:
        z = LA.rodzaj(d) == "zaptec"
        notice("ev_glucha:" + now.strftime("%Y-%m-%d"), "Ładowarka nie wykonuje poleceń eManagera. Sprawdź ją w aplikacji producenta; spróbuję znowu za pół godziny."
               + (" Konto w integracji Zaptec musi mieć rolę Owner albo Service." if z else ""),
               "The charger isn't following eManager's commands. Check it in the maker's app; I'll try again in half an hour."
               + (" The account in the Zaptec integration needs the Owner or Service role." if z else ""))
    elif M["razy"] == 1:
        _powiedz(notice, entry, cur, target, why, plan, float((d.get("parametry") or {}).get("cel_proc") or 0), marka=True)
    return {"stan": why, "prad": target}


def _po_petli_a(cfg, flow) -> float | None:
    """Prąd, z którym ładowarkę można zostawić bez opieki; None = bezpiecznik nieznany."""
    fuse = float(getattr(cfg, "main_fuse_a", 0) or 0)
    if not fuse:
        return None
    moze = math.floor(fuse - (_ladowanie_w(cfg, flow) + _szczyt_domu(flow)) / V)
    return float(moze) if moze >= MIN_A else 0.0


def _po_petli(client, store, cfg, d, states, now, flow) -> None:
    """Sterowanie wyłączyło się samo: nikt już nie pilnuje bezpiecznika, więc ładowarka zostaje z prądem, który zmieści się
    obok ładującej się baterii i zwykłego zużycia domu."""
    e, moze = (d.get("encje") or {}).get("limit_pradu"), _po_petli_a(cfg, flow)
    cur = _num((states.get(e) or {}).get("state")) if e else None
    if moze is None or not cur or LA.rodzaj(d) in LA.MARKI:           # marki: _oddaj
        return
    if cur <= moze:
        return
    try:
        client.set_number(e, moze, confirmed=True)
        store.add_write(_entry("auto", [{"rola": "ev_limit", "co": {"pl": "Ładowarka – limit prądu", "en": "Charger – current limit"},
                                          "encja": e, "bylo": cur, "ustaw": moze, "stan": "potwierdzone"}], now))
    except Exception:  # noqa: BLE001 – strażnik i tak już tylko patrzy
        pass


def _oddaj(client, store, d, states, ev, now, najwyzej: float | None = None) -> None:
    """Koniec sterowania: ładowarka wraca do ustawień, które miała wcześniej. najwyzej: nikt już nie pilnuje bezpiecznika, więc nie więcej niż tyle."""
    d = (ev.get("marka") or {}).get("urz") or d
    kom = LA.oddaj(d, states, ev)
    if d and najwyzej is not None and LA.rodzaj(d) == "zaptec":
        kom = LA.oddaj_najwyzej(d, states, kom, najwyzej)
    if kom and LA.prad(d, states) is None:
        return                                                       # bez odczytu spróbujemy za minutę
    recs = LA.opis(d, kom, states) if kom else []
    try:
        for dom, svc, x in kom:
            client.charger_call(dom, svc, x, confirmed=True)
        for r in recs:
            r["stan"] = "potwierdzone"
        if recs:
            store.add_write(_entry("auto", recs, now))
        store.ev_update(marka=None)
    except Exception:  # noqa: BLE001
        pass


def _powiedz(notice, entry, cur, target, why, plan, target_pct, marka: bool = False) -> None:
    """Powiadomienie tylko przy pauzie i wznowieniu."""
    if notice and ((cur or 0) == 0) != (target == 0):
        t = target == 0
        src_pl = " (słońce)." if why == "slonce" else (" (najtańsze godziny)." if plan else " (tanie okno).") if why == "okno" else " (tryb Komfort)." if why == "komfort" else " („Ładuj teraz”)."
        src_en = " (solar)." if why == "slonce" else (" (cheapest hours)." if plan else " (cheap window).") if why == "okno" else " (Comfort mode)." if why == "komfort" else " (Charge now)."
        notice("auto:" + entry["id"],
               f"Auto naładowane do celu ({target_pct:.0f}%)." if t and why == "pelne" else
               "Ładowanie auta wstrzymane – czeka na tanie okno lub słońce." if t and why == "czeka" else
               "Auto dostało tyle prądu, ile miało dostać." if t and why == "dostalo" else
               "Ładowanie auta wstrzymane – czeka na godziny wybrane w planie." if t and why == "plan" else
               "Ładowanie auta wstrzymane – poza tanim oknem nie udało się zatrzymać baterii domu." if t and why == "bez_trzymania" else
               "Ładowanie auta wstrzymane – minęła godzina wyjazdu." if t and why == "po_wyjezdzie" else
               "Ładowanie auta wstrzymane na czas sprzedaży z baterii." if t and why == "sprzedaz" else
               "Ładowanie auta wstrzymane – brak zapasu na bezpieczniku." if t else
               ("Auto się ładuje" if marka else f"Ładowanie auta: {target:.0f} A") + src_pl,
               f"Car charged to target ({target_pct:.0f}%)." if t and why == "pelne" else
               "Car charging paused – waiting for the cheap window or sun." if t and why == "czeka" else
               "The car has received the amount you set." if t and why == "dostalo" else
               "Car charging paused – waiting for the hours chosen in the plan." if t and why == "plan" else
               "Car charging paused – outside the cheap window the house battery could not be held." if t and why == "bez_trzymania" else
               "Car charging paused – the departure time has passed." if t and why == "po_wyjezdzie" else
               "Car charging paused while the battery sells to the grid." if t and why == "sprzedaz" else
               "Car charging paused – no headroom on the main fuse." if t else
               ("The car is charging" if marka else f"Car charging: {target:.0f} A") + src_en)


def _hold(client, store, cfg, ev, now, notice, ponad: int = 0) -> None:
    """Bateria domu nie zasila auta: maks. prąd rozładowania 0 A (zapamiętaj poprzednią wartość)."""
    kto, dla = getattr(store, "kto", ""), store.ev_copy().get("trzyma_dla") or []
    from . import wezwania as WZ
    if WZ.zajety(store, now):                                        # falownikiem steruje Axle: zatrzymana bateria nic by nie oddała, a zapis kłóciłby się z Axle
        return _release_hold(client, store, cfg, store.ev_copy(), now, notice)
    if ev.get("trzyma") or store.ev_copy().get("trzyma"):
        if kto not in dla:
            store.ev_update(trzyma_dla=[*dla, kto])
        return
    e = (cfg.entities.inverter or {}).get("max_prad_rozladowania")
    if not e:
        return
    limit = (store.control_copy().get("limit_dzienny") or AUTO_LIMIT_DEFAULT) + ponad      # „Ładuj teraz” to świadoma prośba: wolno odrobinę ponad limit
    # przestawianie okna ładowania (kilka tanich pór na dobę) ma własne zasady i nie zabiera miejsca trzymaniu baterii; prośby użytkownika też nie
    rola = "max_prad_rozladowania" if ponad or (store.snapshot() or {}).get("okna_toczone") else None
    if writes_today(store, now.strftime("%Y-%m-%d"), rola) + 2 > limit:   # trzymanie + przywrócenie
        if notice:
            notice("auto_limit:" + now.strftime("%Y-%m-%d"), "Limit zapisów na dziś – bateria NIE jest trzymana przy ładowaniu auta.",
                   "Daily write limit reached – the house battery is NOT held while the car charges.")
        return
    try:
        was = _num((client.state(e) or {}).get("state"))
        if was is None:                                              # nie wiemy, do czego wrócić – spróbujemy za minutę
            return
        client.set_number(e, 0, confirmed=True)
        store.ev_update(trzyma=True, trzyma_bylo=was, trzyma_dla=[kto])
        store.add_write({"dla_auta": True} | _entry("auto", [{"rola": "max_prad_rozladowania", "co": {"pl": "Maks. prąd rozładowania", "en": "Max discharge current"},
                                          "encja": e, "bylo": was, "ustaw": 0.0, "stan": "potwierdzone"}], now, "falownik"))
    except Exception:  # noqa: BLE001
        pass


def _release_hold(client, store, cfg, ev, now, notice) -> None:
    """Przywróć maks. prąd rozładowania sprzed trzymania (zawsze, gdy powód minął)."""
    if not ev.get("trzyma"):
        return
    kto, dla = getattr(store, "kto", ""), store.ev_copy().get("trzyma_dla") or []
    if [x for x in dla if x != kto]:                                  # inne auto nadal ładuje: bateria stoi dalej
        store.ev_update(trzyma_dla=[x for x in dla if x != kto])
        return
    e = (cfg.entities.inverter or {}).get("max_prad_rozladowania")
    was = ev.get("trzyma_bylo")
    if not e or was is None:
        store.ev_update(trzyma=False)
        return
    try:
        client.set_number(e, was, confirmed=True)
        store.ev_update(trzyma=False, trzyma_bylo=None, trzyma_bledy=0)
        store.add_write({"dla_auta": True} | _entry("auto", [{"rola": "max_prad_rozladowania", "co": {"pl": "Maks. prąd rozładowania", "en": "Max discharge current"},
                                          "encja": e, "bylo": 0.0, "ustaw": was, "stan": "potwierdzone"}], now, "falownik"))
    except Exception:  # noqa: BLE001 – spróbujemy w następnym kroku
        n = (ev.get("trzyma_bledy") or 0) + 1
        store.ev_update(trzyma_bledy=n)
        if n == LA.PROBY and notice:
            notice("auto_oddanie:" + now.strftime("%Y-%m-%d"), f"UWAGA: falownik nie przyjmuje powrotu prądu rozładowania po ładowaniu auta, więc dom bierze prąd z sieci zamiast z baterii. Ustaw go w falowniku na {was:.0f} A; próbuję dalej.",
                   f"WARNING: the inverter isn't taking back its discharge current after the car charged, so the house runs on the grid instead of the battery. Set it to {was:.0f} A on the inverter; I keep trying.")


def charge_now(store, on: bool, now: datetime, kto: str | None = None) -> None:
    """kto: id drugiej albo dalszej ładowarki; None = pierwsza."""
    (Kolejne(store, kto) if kto else store).ev_update(teraz_do=(now + timedelta(hours=NOW_HOURS)).isoformat(timespec="seconds") if on else None)
