"""Drugi (i dalszy) falownik w tym samym domu.

Plan widzi dom jako całość: jedną baterię (suma pojemności, średni poziom), jedne panele i jedną moc. Sumy są „czujnikami”
o nazwach sensor.emanager_suma_…, które istnieją tylko wewnątrz eManagera (Klient niżej), także w historii.
Główny falownik obsługują te same moduły co dotąd. Drugi go naśladuje (krok): po każdej zmianie w głównym dostaje te same
godziny ładowania, a gdy główny wstrzymuje ładowanie z sieci albo oddawanie prądu, wstrzymuje je też drugi.
Naśladowanie działa, gdy oba są tej samej marki i godziny ładowania zostają zapisane w falowniku: polami (Solis, SolaX) albo
programami / oknem (Deye, Sunsynk i inne przez Solarman: krok_programy). Marki ładujące na polecenie (np. Huawei) są tylko liczone
w planie: dwa niezależne polecenia mogłyby się rozjechać. Różne marki też, bo znaczą co innego tymi samymi ustawieniami."""
from __future__ import annotations

import time as _time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

from .data import _num, pct

PRE = "sensor.emanager_suma_"
KAT = "falownik2"
GODZINY = ("ladowanie_start_godzina", "ladowanie_start_minuta", "ladowanie_stop_godzina", "ladowanie_stop_minuta")
PRADY = ("prad_ladowania_tou", "max_prad_rozladowania")
# rola głównego → (rola drugiego, końcówka nazwy sumy, co gdy drugiego jeszcze nie było: True = liczy się sam główny)
SUMY = {"moc_pv": ("moc_pv", "slonce", False), "zuzycie_domu": ("dom_drugi", "dom", True), "moc_baterii": ("moc_baterii", "bateria", True),
        "moc_ac_falownika": ("moc_ac_falownika", "wyjscie", False), "moc_backup": ("moc_backup", "backup", True),
        "prad_baterii": ("prad_baterii", "prad", False)}
PROBY = 3                 # tyle odmów drugiego falownika jednego dnia i przestajemy próbować
ODSTEP_MIN = 10
DZIENNIE = 12             # tyle zmian drugiego falownika na dobę; więcej znaczy, że coś innego stale przestawia go z powrotem
PROGRAMY = ("deye_solarman", "sunsynk_kellerza")      # godziny zostają w falowniku, a ustawienia wynikają z planu i z niego samego


def drugie(devices: list[dict] | None) -> list[dict]:
    return [d for d in devices or [] if d.get("kategoria") == KAT and any((d.get("encje") or {}).values())]


def nasladuje(marka: str | None, d: dict) -> bool:
    """Czy eManager może ustawiać ten falownik tak jak główny."""
    from .drivers import can_write, controller
    e = d.get("encje") or {}
    if marka in PROGRAMY:
        return d.get("marka") == marka and bool(e.get("bateria_procent"))
    return bool(marka) and d.get("marka") == marka and controller(marka) is None and can_write(marka) and bool(e.get("bateria_procent")) \
        and (all(e.get(r) for r in GODZINY) or any(e.get(r) for r in PRADY))


def razem(cfg, devices: list[dict]):
    """Konfiguracja całego domu. cfg.glowny zostaje przy samym głównym falowniku (karta w Urządzeniach)."""
    ds = drugie(devices)
    if not ds or not cfg.entities.soc:
        return cfg
    E, inv, kw = cfg.entities, dict(cfg.entities.inverter or {}), {}
    main = {"moc_pv": E.pv_power, "zuzycie_domu": E.load_power, **inv}
    for rola, (r2, k, _) in SUMY.items():
        ile = [d for d in ds if d["encje"].get(r2)]
        bat = [d for d in ds if d["encje"].get("bateria_procent")]
        if rola in ("moc_baterii", "prad_baterii") and main.get(rola) and len(ile) < len(bat):
            inv.pop(rola)                                 # suma bez jednej z baterii byłaby nieprawdą – lepiej żadna
        elif main.get(rola) and ile:
            main[rola] = PRE + k
            if rola in inv:
                inv[rola] = PRE + k
    bat = [d for d in ds if d["encje"].get("bateria_procent")]
    cap = sum(_p(d, "pojemnosc_baterii_kwh") or 0 for d in bat)
    if bat and inv.get("min_soc_falownika") and all(d["encje"].get("min_soc_falownika") for d in bat):
        inv["min_soc_falownika"] = PRE + "min"
    if cap:
        kw["battery_kwh"] = round(cfg.battery_kwh + cap, 2)
        if getattr(cfg, "battery_price_gbp", None):       # cenę podano za baterię głównego: druga kosztuje tyle samo za kWh
            kw["battery_price_gbp"] = cfg.battery_price_gbp * kw["battery_kwh"] / cfg.battery_kwh
    kw["pv_kwp"] = cfg.pv_kwp + sum(_p(d, "moc_paneli_kwp") or 0 for d in ds)
    ent = replace(E, soc=PRE + "poziom" if bat else E.soc, pv_power=main["moc_pv"], load_power=main["zuzycie_domu"], inverter=inv)
    return replace(cfg, entities=ent, drugie=tuple(ds), glowny=cfg, **kw)


def _p(d: dict, k: str) -> float | None:
    return _num((d.get("parametry") or {}).get(k))


def moce(cfg, states: dict) -> tuple[dict, dict]:
    """Ile dokładają pozostałe falowniki: (do BatterySpec, do SiteSpec). Tak samo jak główny: ustawienia, BMS i prądy w falowniku."""
    from ..model import BatterySpec, SiteSpec
    from .adapter import ReadOnlyHAAdapter
    from .capacity import amp_limits, power_limits
    from .live import bms_limits_w
    bat, site = {"max_charge_w": 0.0, "max_discharge_w": 0.0}, {"inverter_ac_w": 0.0, "grid_charge_w": 0.0, "tou_charge_w": 0.0, "export_limit_w": 0.0}
    for d in getattr(cfg, "drugie", ()) or ():
        e = d["encje"]
        c = NS(charge_w=_p(d, "moc_ladowania_w"), discharge_w=_p(d, "moc_rozladowania_w"), inverter_ac_w=_p(d, "limit_falownika_w"), export_limit_w=None)
        b, s = power_limits(c)
        s = {"inverter_ac_w": SiteSpec.inverter_ac_w, "grid_charge_w": SiteSpec.grid_charge_w, **s}
        site["inverter_ac_w"] += s["inverter_ac_w"]
        site["export_limit_w"] += s["inverter_ac_w"]
        if not e.get("bateria_procent"):
            continue
        b = {"max_charge_w": BatterySpec.max_charge_w, "max_discharge_w": BatterySpec.max_discharge_w, **b}
        volts = _num((states.get(e.get("napiecie_baterii") or "") or {}).get("state"))
        ad = ReadOnlyHAAdapter(e, cfg.cheap_window)
        ad.read(states)
        a_b, a_s = amp_limits(ad.view, volts)
        b["max_discharge_w"] = min(b["max_discharge_w"], a_b.get("max_discharge_w") or 1e9)
        b.update(bms_limits_w(e, states, pct((states.get(e["bateria_procent"]) or {}).get("state")), BatterySpec(**b)))
        for k in bat:
            bat[k] += b[k]
        site["grid_charge_w"] += s["grid_charge_w"]
        site["tou_charge_w"] += min(b["max_charge_w"], a_s.get("tou_charge_w") or 1e9, c.inverter_ac_w or 1e9)
    return bat, site


# ---------------------------------------------------------------------------------------------------------------
# Sumy dla planu i schematu: „czujniki”, których nie ma w Home Assistant
# ---------------------------------------------------------------------------------------------------------------
class Klient:
    """Połączenie z HA, które zna też sumy z kilku falowników. Zapisy i cała reszta idą bez zmian."""

    def __init__(self, client, cfg):
        self._c, self._cfg = client, cfg if callable(cfg) else (lambda: cfg)
        self._jedn: dict[str, str] = {}
        self._znak: dict[str, tuple] = {}

    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return getattr(self._c, n)

    def __setattr__(self, n, v):                           # np. client.on_retry: ustawiamy w prawdziwym połączeniu
        if n[0] == "_" or not hasattr(self._c, n):
            object.__setattr__(self, n, v)
        else:
            setattr(self._c, n, v)

    def _opis(self) -> dict[str, list]:
        """suma → [(encja, waga, czy pominąć, gdy jeszcze jej nie było)]; pierwszy jest główny."""
        cfg = self._cfg()
        ds, g = getattr(cfg, "drugie", ()) or (), getattr(cfg, "glowny", None)
        if not ds or g is None:
            return {}
        inv = g.entities.inverter or {}
        main = {"moc_pv": g.entities.pv_power, "zuzycie_domu": g.entities.load_power, **inv}
        out = {PRE + k: [(main[r], 1.0, True)] + [(d["encje"][r2], self._zwrot(g, d) if r in ("moc_baterii", "prad_baterii") else 1.0, sam) for d in ds if d["encje"].get(r2)]
               for r, (r2, k, sam) in SUMY.items() if main.get(r)}
        bat = [d for d in ds if d["encje"].get("bateria_procent")]
        for k, r, m in (("poziom", "bateria_procent", g.entities.soc), ("min", "min_soc_falownika", inv.get("min_soc_falownika"))):
            if m and bat:
                out[PRE + k] = [(m, g.battery_kwh, True)] + [(d["encje"][r], _p(d, "pojemnosc_baterii_kwh") or 0.0, True) for d in bat if d["encje"].get(r)]
        return {k: v for k, v in out.items() if len(v) > 1}

    def _zwrot(self, g, d: dict) -> float:
        """Różne marki różnie znakują moc baterii (plus = ładowanie albo oddawanie). Sprawdzamy to na ostatnich 2 dniach:
        poziom baterii rośnie, gdy się ładuje. Suma ma znak głównego falownika."""
        if d.get("marka") == _marka(g):
            return 1.0
        klucz, t = d["encje"].get("moc_baterii") or "", _time.monotonic()
        w, kiedy = self._znak.get(klucz, (1.0, -1e9))
        if klucz and t - kiedy > 6 * 3600:
            self._znak[klucz] = (w, t)
            a = self._kierunek(g.entities.soc, (g.entities.inverter or {}).get("moc_baterii"))
            b = self._kierunek(d["encje"].get("bateria_procent"), klucz)
            if a and b:
                w = 1.0 if a == b else -1.0
            self._znak[klucz] = (w, t if a and b else t - 5 * 3600)
        return w

    def _kierunek(self, soc: str | None, moc: str | None) -> int:
        if not soc or not moc:
            return 0
        try:
            now = datetime.now(timezone.utc)
            h = self._c.history([soc, moc], now - timedelta(days=2), now)
        except Exception:  # noqa: BLE001 – bez historii przyjmujemy, że znaki są takie same
            return 0
        return kierunek(h.get(soc) or [], h.get(moc) or [])

    def states(self) -> dict:
        st = self._c.states()
        for eid, parts in self._opis().items():
            vals = []
            for e, w, _ in parts:
                a = (st.get(e) or {}).get("attributes") or {}
                if a.get("unit_of_measurement"):
                    self._jedn[e] = a["unit_of_measurement"]
                vals.append(_num((st.get(e) or {}).get("state")))
            v = _licz(eid, parts, vals, self._jedn)
            m = st.get(parts[0][0]) or {}
            st[eid] = {**{k: m[k] for k in ("last_changed", "last_updated") if k in m}, "entity_id": eid, "state": "unavailable" if v is None else str(v),
                       "attributes": {"unit_of_measurement": _jednostka(eid), "friendly_name": eid.split(".", 1)[1]}}
        return st

    def state(self, entity_id: str) -> dict:
        return self.states().get(entity_id) or {} if str(entity_id).startswith(PRE) else self._c.state(entity_id)

    def history(self, entity_ids, start, end) -> dict:
        op = self._opis() if any(str(e).startswith(PRE) for e in entity_ids) else {}
        if not op:
            return self._c.history(entity_ids, start, end)
        if not self._jedn:
            self.states()
        prawdziwe = list(dict.fromkeys([e for e in entity_ids if e not in op] + [p[0] for e in entity_ids for p in op.get(e, [])]))
        h = self._c.history(prawdziwe, start, end)
        return {e: _sklej(e, op[e], h, self._jedn) if e in op else h.get(e, []) for e in entity_ids}


def klient(client, cfg):
    return client if isinstance(client, Klient) or not getattr(cfg, "drugie", ()) else Klient(client, cfg)


def _marka(cfg) -> str | None:
    return getattr(cfg, "inverter_brand", None)


def _jednostka(eid: str) -> str:
    return "%" if eid[len(PRE):] in ("poziom", "min") else "A" if eid.endswith("prad") else "W"


def _licz(eid: str, parts: list, vals: list, jedn: dict) -> float | None:
    if any(v is None for v in vals):
        return None
    if _jednostka(eid) == "%":
        waga = sum(p[1] for p in parts)
        return round(sum(p[1] * v for p, v in zip(parts, vals)) / waga, 2) if waga else vals[0]
    return round(sum(p[1] * v * (1000.0 if jedn.get(p[0]) == "kW" else 1.0) for p, v in zip(parts, vals)), 1)


def _sklej(eid: str, parts: list, h: dict, jedn: dict) -> list:
    """Historia sumy: nowa wartość przy każdej zmianie któregoś składnika. Zanim drugi falownik pojawił się w domu,
    bateria i dom to sam główny; paneli wtedy nie znamy w porównywalnej postaci, więc tych dni nie zgadujemy."""
    ev = sorted(((t, i, v) for i, p in enumerate(parts) for t, v in h.get(p[0]) or []), key=lambda x: x[0])
    last, out = [False] * len(parts), []                    # False = jeszcze nie było, None = brak odczytu
    for n, (t, i, v) in enumerate(ev):
        last[i] = _num(v)
        if n + 1 < len(ev) and ev[n + 1][0] == t or last[0] is False:
            continue
        if any(x is False and not p[2] for x, p in zip(last, parts)):
            r = None
        else:
            r = _licz(eid, [p for x, p in zip(last, parts) if x is not False], [x for x in last if x is not False], jedn)
        s = "unavailable" if r is None else str(r)
        if not out or out[-1][1] != s:
            out.append((t, s))
    return out


def kierunek(soc: list, moc: list) -> int:
    """+1: dodatnia moc = ładowanie, −1: dodatnia moc = oddawanie, 0: nie wiadomo (za mało danych albo czujnik bez znaku)."""
    pts = [(t, v) for t, s in soc if (v := pct(s)) is not None]
    pw = [(t, v) for t, s in moc if (v := _num(s)) is not None]
    za = przeciw = 0.0
    i = 0
    for (t0, a), (t1, b) in zip(pts, pts[1:]):
        if a == b or (t1 - t0) > timedelta(hours=3):
            continue
        while i < len(pw) and pw[i][0] < t0:
            i += 1
        sr = [v for t, v in pw[i:i + 400] if t <= t1]
        if not sr:
            continue
        m = sum(sr) / len(sr)
        if (b - a) * m > 0:
            za += abs(b - a)
        elif m:
            przeciw += abs(b - a)
    if za + przeciw < 5:
        return 0
    return 1 if za >= 4 * przeciw else -1 if przeciw >= 4 * za else 0


# ---------------------------------------------------------------------------------------------------------------
# Drugi falownik naśladuje główny (co minutę, tylko w trybie Sterowanie)
# ---------------------------------------------------------------------------------------------------------------
def _przed_zerem(store, did: str, rola: str) -> float | None:
    """Prąd, który drugi falownik miał, zanim eManager go wstrzymał."""
    for w in reversed(store.writes_copy()):
        if w.get("urzadzenie") == KAT and w.get("id_urz") == did:
            for r in w.get("zmiany") or []:
                if r.get("rola") == rola and r.get("ustaw") == 0 and r.get("bylo"):
                    return float(r["bylo"])
    return None


def do_zmiany(store, glowny: dict, d: dict, states: dict, reg: dict | None = None) -> tuple[list[dict], str | None]:
    """→ (co zapisać w drugim falowniku, przycisk „wyślij” SolaX). Nic, gdy któregoś odczytu brakuje."""
    from .apply import LIMITS, _solax_prepare
    e, out = d["encje"], []
    a = [{"rola": r, "encja": glowny[r]} for r in (*GODZINY, *PRADY) if glowny.get(r) and e.get(r)]
    b = [{"rola": x["rola"], "encja": e[x["rola"]]} for x in a]
    _solax_prepare(reg or {}, a)
    guzik = _solax_prepare(reg or {}, b)
    val = lambda x: _num((states.get(x.get("sprawdz") or x["encja"]) or {}).get("state"))      # noqa: E731
    G, D = {x["rola"]: val(x) for x in a}, {x["rola"]: val(x) for x in b}
    okno = [r for r in GODZINY if r in G]
    if any(G[r] is None or D[r] is None for r in okno):      # pół okna to złe okno
        okno = []
    for x in b:
        r, ma = x["rola"], D[x["rola"]]
        lo, hi, pl, en = LIMITS[r]
        if r in GODZINY:
            if r not in okno or ma == G[r]:
                continue
            cel = G[r]
        else:
            if ma is None or G[r] is None or (G[r] == 0) == (ma == 0):      # jego własny prąd zostaje: wstrzymujemy i przywracamy razem z głównym
                continue
            emax = _num(((states.get(x["encja"]) or {}).get("attributes") or {}).get("max"))
            cel = 0.0 if G[r] == 0 else min(_przed_zerem(store, d["id"], r) or G[r], hi, emax or hi)
        if not lo <= cel <= hi:
            continue
        nazwa = d.get("nazwa")
        out.append({"rola": r, "co": {"pl": f"{nazwa or 'Drugi falownik'}: {pl}", "en": f"{nazwa or 'Second inverter'}: {en}"}, "encja": x["encja"],
                    "bylo": ma, "ustaw": float(cel), "jak": "num", "sprawdz": float(cel), **({"czytaj": x["sprawdz"]} if x.get("sprawdz") else {})})
    return out, guzik


def _dosc(store, d: dict, now: datetime, notice=None) -> bool:
    """Czy dziś tego falownika już nie ruszamy: odmawia, dopiero co odmówił albo coś stale przestawia go z powrotem."""
    dzis, n = now.strftime("%Y-%m-%d"), d.get("nazwa")
    moje = [w for w in store.writes_copy() if w.get("urzadzenie") == KAT and w.get("id_urz") == d["id"] and str(w.get("czas"))[:10] == dzis]
    zle = [w for w in moje if w.get("wynik") != "ok"]
    if len(zle) >= PROBY:
        if notice:
            notice("auto_pauza:" + dzis, f"{n or 'Drugi falownik'} nie przyjmuje zmian. eManager dziś już nie próbuje; sprawdź godziny ładowania w tym falowniku.",
                   f"{n or 'The second inverter'} isn't accepting changes. eManager won't try again today; check the charge hours in that inverter.")
        return True
    if len(moje) >= DZIENNIE:
        if notice:
            notice("auto_pauza:" + dzis, f"{n or 'Drugi falownik'}: {len(moje)} zmian dzisiaj, więc eManager do jutra go nie rusza. Sprawdź, czy coś innego nie przestawia jego godzin ładowania.",
                   f"{n or 'The second inverter'}: {len(moje)} changes today, so eManager leaves it alone until tomorrow. Check whether something else keeps changing its charge hours.")
        return True
    return bool(zle and now - datetime.fromisoformat(zle[-1]["czas"]) < timedelta(minutes=ODSTEP_MIN))


def krok_programy(client, store, cfg, ds: list[dict], devices: list[dict], states: dict, reg: dict, now: datetime, notice=None) -> list[dict]:
    """Deye, Sunsynk i inne z programami lub oknem: ten sam plan, zapisany w encjach drugiego falownika.
    Drugi rusza dopiero, gdy główny już stoi zgodnie z planem, więc dziedziczy jego zasady: ochronę pamięci, odstępy między
    zmianami, pauzę po odmowie i czekanie na odpowiedź, gdy ktoś zmienił ustawienia poza eManagerem."""
    from . import sterowniki as SW
    from .ev import _entry
    marka, snap, wpisy = _marka(cfg), store.snapshot(), []
    es1 = SW.inverter_entities(marka, devices, states, reg)
    if not es1 or not snap:
        return []
    trzymaj = SW.pilnuje(store, devices)

    def chce(es):
        return SW.plan_writes(marka, es, states, snap, now, None, cfg, store, trzymaj=trzymaj)
    g = chce(es1)
    if g["problem"] or g["zapisy"]:
        return []
    ids1 = {e["id"] for e in es1}
    for d in ds:
        if _dosc(store, d, now, notice):
            continue
        es = SW.inverter_entities(marka, [{"kategoria": "falownik", "encje": d["encje"]}], states, reg)
        if not es or ids1 & {e["id"] for e in es}:         # nie wiadomo, który to falownik: lepiej nic nie zapisać
            continue
        res = chce(es)
        if res["problem"] or not res["zapisy"] or res["profil"] != g["profil"] or SW.unread(res["zapisy"], states):
            continue
        rows, nazwa = [], d.get("nazwa")
        for w in res["zapisy"]:
            r = {k: w[k] for k in ("rola", "encja", "bylo", "ustaw", "jak", "sprawdz", "czytaj") if k in w}
            r["co"] = {"pl": f"{nazwa or 'Drugi falownik'}: {w['co']['pl']}", "en": f"{nazwa or 'Second inverter'}: {w['co']['en']}"}
            try:
                client.inverter_call(*w["call"], confirmed=True)
                r["stan"] = "wyslane"
            except Exception as ex:  # noqa: BLE001
                r.update(stan="blad", blad=str(ex)[:200])
            rows.append(r)
        e = _entry("auto", rows, now, dev=KAT) | {"id_urz": d["id"], "sterownik": res["profil"]}
        e["opis"] = {lg: "; ".join(f"{r['co'][lg]}: {r.get('bylo')} → {r['ustaw']}" for r in rows) for lg in ("pl", "en")}
        if any(r["stan"] == "blad" for r in rows):
            e["wynik"] = "blad"
        store.add_write(e)
        wpisy.append(e)
    return wpisy


def krok(client, store, cfg, now: datetime, notice=None, devices: list[dict] | None = None) -> list[dict]:
    """Ustaw pozostałe falowniki tak, jak stoi główny. → wpisy do dziennika."""
    from . import sterowniki as SW
    from .ev import _entry
    c, g, wpisy = store.control_copy(), getattr(cfg, "glowny", None), []
    if g is None or c.get("tryb") != "sterowanie" or not (c.get("urzadzenia") or {}).get("falownik"):
        return []
    ds = [d for d in cfg.drugie if nasladuje(_marka(cfg), d)]
    if not ds:
        return []
    states, reg = client.states(), SW.registry(client)
    if SW._confirm(client, store, states, now, dev=KAT):
        return []
    if _marka(cfg) in PROGRAMY:
        return krok_programy(client, store, cfg, ds, devices or [], states, reg, now, notice)
    for d in ds:
        if _dosc(store, d, now, notice):
            continue
        rows, guzik = do_zmiany(store, dict(g.entities.inverter or {}), d, states, reg)
        # główny jest w trakcie zmiany okna: poczekajmy na całość. Wstrzymanie baterii nie czeka.
        if any(r.get("stan") == "wyslane" for w in store.writes_copy()[-5:] if w.get("urzadzenie") != KAT for r in w.get("zmiany") or []):
            rows = [r for r in rows if r["rola"] == "max_prad_rozladowania"]
        if not rows:
            continue
        for r in rows:
            try:
                client.set_number(r["encja"], r["ustaw"], confirmed=True)
                r["stan"] = "wyslane"
            except Exception as ex:  # noqa: BLE001
                r.update(stan="blad", blad=str(ex)[:200])
        if guzik is not None and any(r["rola"] in GODZINY and r["stan"] == "wyslane" for r in rows):
            try:
                if not guzik:
                    raise RuntimeError("no Update Charge/Discharge Times button on this inverter")
                client.inverter_call("button", "press", {"entity_id": guzik}, confirmed=True)
            except Exception as ex:  # noqa: BLE001
                for r in rows:
                    if r["rola"] in GODZINY:
                        r.update(stan="blad", blad=str(ex)[:200])
        w = _entry("auto", rows, now, dev=KAT) | {"id_urz": d["id"], "sterownik": True}
        w["opis"] = {lg: "; ".join(f"{r['co'][lg]}: {r['bylo']:g} → {r['ustaw']:g}" for r in rows) for lg in ("pl", "en")}
        if any(r["stan"] == "blad" for r in rows):
            w["wynik"] = "blad"
        store.add_write(w)
        wpisy.append(w)
    return wpisy
