"""Pilnowanie ustawień falownika: czy ktoś zmienił je POZA eManager (aplikacja falownika, HA, automatyzacja, przypadek).

Krok strażnika co minutę, dla wszystkich marek. Zmianę bierzemy pod uwagę, gdy utrzyma się przez dwa kolejne odczyty
(ktoś ustawia godzinę, a potem minuty – to jedna zmiana, nie dwie). Zmianę, którą zrobił sam eManager, poznajemy po
dzienniku zapisów.

Co dalej (celowej zmiany nie da się odróżnić od pomyłki):
  • plan chce czegoś innego → tryb Sterowanie sam wraca do planu po WAIT_MIN minutach, gdy dwa przeliczenia z rzędu
    dały ten sam wynik (decyzja Pawła, 26 gru), bez czekania na 14 godzin przed terminem. Do tego czasu można
    nacisnąć „Zostaw moje”. Monitor i Próba tylko informują;
  • „Zostaw” → eManager nie rusza tego ustawienia do końca najbliższego taniego okna;
  • plan się zgadza albo tego ustawienia eManager sam nie zmienia → tylko informacja.
Gdy coś ciągle przestawia to samo ustawienie (FIGHT razy na dobę wraca po naszej korekcie), eManager przestaje je
poprawiać i mówi o tym – inaczej obie strony zużywałyby pamięć falownika w kółko.
"""
from __future__ import annotations

import functools
import threading
import uuid
from datetime import datetime, timedelta

from .data import _num

WAIT_MIN = 10            # po tylu minutach Sterowanie wraca do planu…
AGREE = 2                # …jeśli tyle przeliczeń z rzędu dało ten sam wynik
RUN_GAP_MIN = 4          # przeliczenia bliżej siebie liczymy jako jedno (jak w apply.py i zapisy.py)
OWN_MIN = 30             # zapis eManager tłumaczy zmianę odczytu najwyżej tyle minut (GivTCP odświeża się wolno)
FIGHT = 3                # tyle korekt tego samego ustawienia w ciągu doby → przestajemy poprawiać
INFO_H = 24              # zwykłą informację pokazujemy najwyżej tyle godzin
SEED_H = 48              # pierwsze uruchomienie: zmiana z dziennika nie starsza niż tyle godzin też dostaje pytanie
MIN_P = 10.0             # poniżej tej oszczędności Sterowanie samo nic nie zapisuje (apply.FLAP_MIN_P)
DEAD = (None, "", "unknown", "unavailable", "none")

WIN = ("ladowanie_start_godzina", "ladowanie_start_minuta", "ladowanie_stop_godzina", "ladowanie_stop_minuta")
# klucz (jak w dzienniku zmian) → rola zapisu w apply.py
ROLE = {"prad_tou": "prad_ladowania_tou", "max_rozl": "max_prad_rozladowania", "prad_rozl_tou": "prad_rozladowania_tou"}
KEY_OF = {**{r: "okno" for r in WIN}, **{v: k for k, v in ROLE.items()}}
CHANGE_KEY = {"chg.window": "okno", "chg.tou_zero": "prad_tou", "chg.tou_current": "prad_tou",
              "chg.discharge_restore": "max_rozl", "chg.hold": "max_rozl"}


_LOCK = threading.RLock()                 # strażnik, pętla planu i interfejs zmieniają ten sam stan


def _locked(fn):
    @functools.wraps(fn)
    def run(*a, **k):
        with _LOCK:
            return fn(*a, **k)
    return run


def _b(pl: str, en: str) -> dict:
    return {"pl": pl, "en": en}


def _norm(v):
    """Wartość do porównań: liczba, „HH:MM” albo tekst małymi literami."""
    n = _num(v)
    if n is not None:
        return round(n, 3)
    s = str(v).strip()
    p = s.split(":")
    if len(p) in (2, 3) and all(x.isdigit() for x in p):
        return f"{int(p[0]):02d}:{int(p[1]):02d}"
    return s.lower()


def _eq(a, b, tol: float = 0.01) -> bool:
    x, y = _norm(a), _norm(b)
    return abs(x - y) <= tol if isinstance(x, float) and isinstance(y, float) else x == y


# ---------------------------------------------------------------------------------------------------------------
# Co czytamy (tylko ustawienia – nie pomiary i nie chwilowe limity baterii)
# ---------------------------------------------------------------------------------------------------------------
def _row(states, eid, pl, en, auto=False, jedn="", tol=0.01, back=False) -> dict | None:
    v = (states.get(eid or "") or {}).get("state")
    if not eid or str(v).lower() in DEAD:
        return None
    n = _num(v)
    return {"co": _b(pl, en), "encje": [eid], "wart": n if n is not None else str(v), "auto": auto, "jedn": jedn, "tol": tol, "cofnij": back}


def _solis(inv: dict, states: dict) -> dict:
    out = {}
    v = [_num((states.get(inv.get(r) or "") or {}).get("state")) for r in WIN]
    if all(x is not None for x in v):
        out["okno"] = {"co": _b("Okno ładowania", "Charge window"), "encje": [inv[r] for r in WIN], "auto": True, "jedn": "", "tol": 0.01,
                       "wart": f"{int(v[0]):02d}:{int(v[1]):02d}–{int(v[2]):02d}:{int(v[3]):02d}", "cofnij": False}
    for k, pl, en, auto in (("prad_tou", "Prąd ładowania TOU", "TOU charge current", True),
                            ("max_rozl", "Maks. prąd rozładowania", "Max discharge current", True),
                            ("prad_rozl_tou", "Prąd rozładowania TOU", "TOU discharge current", False)):
        eid = inv.get(ROLE[k])
        out[k] = _row(states, eid, pl, en, auto, "A", back=str(eid or "").split(".")[0] in ("number", "input_number"))
    return out


def _wspolne(inv: dict, states: dict) -> dict:
    return {"tryby": _row(states, inv.get("tryby"), "Tryb pracy falownika", "Inverter working mode"),
            "min_soc": _row(states, inv.get("min_soc_falownika"), "Minimalny poziom baterii", "Minimum battery level", jedn="%"),
            "wymuszenie_soc": _row(states, inv.get("wymuszenie_soc_falownika"), "Poziom wymuszonego ładowania", "Forced charge level", jedn="%")}


GIVTCP = (("gt_ladowanie_start", "Start okna ładowania", "Charge window start", ""), ("gt_ladowanie_koniec", "Koniec okna ładowania", "Charge window end", ""),
          ("gt_docelowy_soc", "Docelowy SOC ładowania", "Charge target SOC", "%"), ("gt_wlacz_ladowanie", "Ładowanie z sieci", "Grid charge", ""))


def _profil(brand: str, es: list[dict], states: dict) -> dict:
    """Ustawienia, które czyta albo zapisuje sterownik tej marki (sterowniki.py) – te same stałe klucze integracji."""
    from . import sterowniki as SW
    fn, name = SW.profile(brand, es)
    out: dict = {}
    rows: list[tuple] = []                       # (klucz encji, domeny, pl, en, auto, jednostka)
    if name == "programy":
        sun = SW.find(es, "prog1_time") is not None
        kt, ks, kc = ("prog{}_time", "prog{}_capacity", "prog{}_charge") if sun else ("program_{}_time", "program_{}_soc", "program_{}_charging")
        for i in range(1, 7):
            rows += [(kt.format(i), (), f"Program {i} – godzina", f"Program {i} – time", True, ""),
                     (ks.format(i), (), f"Program {i} – SOC", f"Program {i} – SOC", True, "%"),
                     (kc.format(i), (), f"Program {i} – ładowanie", f"Program {i} – charging", True, "")]
        rows += [("time_of_use", ("select",), "Time of Use", "Time of Use", True, ""),
                 ("grid_charge_enabled" if sun else "battery_grid_charging", ("switch",), "Ładowanie z sieci", "Grid charging", True, ""),
                 ("battery_low_capacity" if sun else "battery_low_soc", ("number",), "Battery Low SOC", "Battery Low SOC", False, "%")]
    elif name == "okno":
        for _, a, b, sw, sel, soc, _btn in SW.WINDOWS:
            if SW.find(es, a, ("time",)) and SW.find(es, b, ("time",)) and not (sel and not SW.find(es, sel[0], ("select",))):
                rows = [(a, ("time",), "Start ładowania", "Charge start", True, ""), (b, ("time",), "Koniec ładowania", "Charge end", True, "")]
                rows += [(sw, ("switch",), "Ładowanie z sieci", "Grid charging", True, "")] if sw else []
                rows += [(sel[0], ("select",), "Ładowanie czasowe", "Timed charging", True, "")] if sel else []
                rows += [(soc, ("number",), "Ładuj do (SOC)", "Charge to (SOC)", True, "%")] if soc else []
                break
    elif name == "solis_chmura":
        es = [e for e in es if e.get("platforma") == "solis_cloud_control"]
        slot, new, _ = SW.solis_slots(es)
        out = {"slot1_charge_time": _row(states, slot["id"], "Slot 1 – godziny ładowania", "Slot 1 – charge hours", True, "")} if slot else {}
        rows = [("slot1_charge_switch", ("switch",), "Slot 1 – ładowanie", "Slot 1 – charging", True, ""),
                ("slot1_charge_soc", ("number",), "Slot 1 – ładuj do (SOC)", "Slot 1 – charge to (SOC)", True, "%"),
                ("allow_grid_charging", ("switch",), "Ładowanie z sieci", "Grid charging", True, ""),
                ("time_of_use_switch", ("switch",), "Time of Use", "Time of Use", True, ""),
                ("storage_mode", ("select",), "Tryb pracy falownika", "Inverter working mode", False, ""),
                ("battery_over_discharge_soc", ("number",), "Minimalny poziom baterii", "Minimum battery level", False, "%")]
    elif name == "foxess":
        for i in (1, 2):
            rows += [(f"time_period_{i}_start", (), f"Okres {i} – start", f"Period {i} – start", True, ""),
                     (f"time_period_{i}_end", (), f"Okres {i} – koniec", f"Period {i} – end", True, ""),
                     (f"time_period_{i}_enable_force_charge", (), f"Okres {i} – ładowanie", f"Period {i} – charging", True, ""),
                     (f"time_period_{i}_enable_charge_from_grid", (), f"Okres {i} – z sieci", f"Period {i} – from grid", True, "")]
    elif name == "huawei":
        # „Forcible charge” pomijamy: sam gaśnie po osiągnięciu celu, więc to nie jest zmiana zrobiona przez kogoś
        rows = [("storage_charge_from_grid_function", ("switch",), "Ładowanie z sieci", "Charge from grid", True, "")]
    elif name == "sigenergy":
        rows = [("plant_remote_ems_enable", ("switch",), "Zdalne sterowanie (EMS)", "Remote EMS", True, ""),
                ("plant_remote_ems_control_mode", ("select",), "Tryb EMS", "EMS mode", True, "")]
    elif name == "solaredge":
        # „Command mode” pomijamy: falownik sam go cofa po upływie czasu polecenia
        rows = [("storage_control_mode", ("select",), "Sterowanie baterią", "Storage control mode", True, ""),
                ("ac_charge_policy", ("select",), "Zasady ładowania z sieci", "AC charge policy", False, "")]
    from . import marki as MK
    if name in MK.OKNEM:                                      # marki „na żądanie” pomijamy: ładowanie kończy się tam samo albo oddajemy je my
        out = {e["id"]: _row(states, e["id"], pl, en, True, j) for e, pl, en, j in MK.ustawienia_okna(name, es)}
    for key, dom, pl, en, auto, jedn in rows:
        e = SW.find(es, key, dom)
        if e:
            out[key] = _row(states, e["id"], pl, en, auto, jedn)
    return out


def readings(brand: str | None, inv: dict, states: dict, devices=(), es: list[dict] | None = None) -> dict:
    """→ {klucz: {co, encje, wart, auto (eManager umie to sam poprawić), jedn, tol, cofnij}} – tylko to, co ma teraz wartość."""
    from .drivers import controller
    from . import moc as MC
    c = controller(brand)
    out = _wspolne(inv, states)
    if c is None:
        out.update(_solis(inv, states))
    elif c == "givtcp":
        e = next(((d.get("encje") or {}) for d in devices if d.get("kategoria") == "falownik"), {})
        out.update({r: _row(states, e.get(r), pl, en, True, j) for r, pl, en, j in GIVTCP})
    elif es:
        out.update(_profil(brand, es, states))
    if c is not None and es:
        for f in MC.fields(brand, es, states):
            if f["teraz"] is not None:
                out["moc_" + f["rola"]] = {"co": f["co"], "encje": [f["encja"]], "wart": f["teraz"], "auto": False, "jedn": f["jedn"],
                                           "tol": max(0.01, f.get("tol") or 0), "cofnij": False}
    return {k: v for k, v in out.items() if v}


# ---------------------------------------------------------------------------------------------------------------
# Czyja to zmiana
# ---------------------------------------------------------------------------------------------------------------
def _own(writes: list[dict], r: dict, was, now: datetime) -> bool:
    """Czy nową wartość wpisał eManager (Sterowanie, „Zastosuj”, karta mocy)?"""
    want, fox = {}, False
    for w in writes:
        if w.get("zrodlo") not in ("auto", "przycisk"):
            continue
        try:
            if not timedelta(minutes=-1) <= now - datetime.fromisoformat(str(w.get("czas"))[:19]) <= timedelta(minutes=OWN_MIN):
                continue
        except ValueError:
            continue
        for x in w.get("zmiany") or []:
            if x.get("stan") in ("wyslane", "potwierdzone", "niepotwierdzone"):
                want[x.get("encja")] = x.get("ustaw")
                fox = fox or x.get("jak") == "fox"
    if fox and str(r["co"]["en"]).startswith("Period "):         # Fox ESS: jedna akcja ustawia oba okresy naraz
        return True
    if len(r["encje"]) == 1:
        return r["encje"][0] in want and _eq(want[r["encje"][0]], r["wart"], r["tol"])
    try:                                                          # okno: każda zmieniona część musi być nasza
        a, b = [str(x).replace("–", ":").split(":") for x in (was, r["wart"])]
        return all(int(x) == int(y) or _eq(want.get(e, "brak"), int(y)) for e, x, y in zip(r["encje"], a, b))
    except ValueError:
        return False


# ---------------------------------------------------------------------------------------------------------------
# Krok co minutę
# ---------------------------------------------------------------------------------------------------------------
def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%S")


def _t(s) -> datetime:
    return datetime.fromisoformat(str(s)[:19])


def _fresh(key, r, was, now) -> dict:
    return {"id": uuid.uuid4().hex[:12], "klucz": key, "co": r["co"], "jedn": r["jedn"], "auto": r["auto"], "cofnij": r["cofnij"], "encje": r["encje"],
            "bylo": was, "jest": r["wart"], "czas": _iso(now), "termin": _iso(now + timedelta(minutes=WAIT_MIN)), "stan": "czeka", "plan": None,
            "sprawdzone": False, "zgloszone": False}


@_locked
def tick(store, rows: dict, now: datetime, brand: str | None = None) -> list[dict]:
    """Porównaj odczyty z zapamiętanymi. → lista NOWYCH zmian spoza eManager (już dopisanych do dziennika)."""
    st = store.guard_copy()
    first = st.get("marka") != brand or not st.get("baza")
    base = {} if first else st["baza"]
    cand, cases = ({}, {}) if first else (st.get("kandydat") or {}, st.get("sprawy") or {})
    before = (dict(base), dict(cand), {k: dict(v) for k, v in cases.items()})
    writes, new = store.writes_copy(), []
    from .drivers import cloud
    if cloud(brand):
        # chmura przez kilka minut po naszym zapisie może jeszcze pokazać starą wartość – to nie jest zmiana zrobiona przez kogoś
        wait = {x.get("encja") for w in writes if w.get("urzadzenie") == "falownik" for x in w.get("zmiany") or [] if x.get("stan") == "wyslane"
                and now - _t(w["czas"]) < timedelta(minutes=OWN_MIN)}
        rows = {k: r for k, r in rows.items() if not wait & set(r["encje"])}
    for key, r in rows.items():
        b = base.get(key)
        if b is None or b["encje"] != r["encje"]:                  # pierwszy odczyt albo inna encja – tylko zapamiętaj
            base[key] = {"encje": r["encje"], "wart": r["wart"]}
            cand.pop(key, None)
            old = _seed(writes, key, r, now) if first else None
            if old is not None:
                cases[key] = _fresh(key, r, old, now)
            continue
        if _eq(b["wart"], r["wart"], r["tol"]):
            cand.pop(key, None)
            continue
        if _own(writes, r, b["wart"], now):
            base[key] = {"encje": r["encje"], "wart": r["wart"]}
            cand.pop(key, None)
            cases.pop(key, None)
            continue
        c = cand.get(key)
        if c is None or not _eq(c, r["wart"], r["tol"]):
            cand[key] = r["wart"]                                  # poczekaj na drugi taki sam odczyt
            continue
        cand.pop(key, None)
        was, base[key] = b["wart"], {"encje": r["encje"], "wart": r["wart"]}
        prev = cases.pop(key, None)
        if prev is None or not _eq(prev["bylo"], r["wart"], r["tol"]):       # powrót do poprzedniej wartości zamyka sprawę
            cases[key] = _fresh(key, r, prev["bylo"] if prev else was, now)
        new.append({"rola": key, "co": r["co"], "encja": r["encje"][0] if len(r["encje"]) == 1 else None, "bylo": was, "ustaw": r["wart"], "stan": "zewnetrzna"})
    for key, c in list(cases.items()):
        if c["stan"] == "zostaw" and now >= _t(c["do"]):
            c["stan"] = "wroc"                                     # koniec „Zostaw”: od teraz znowu plan
        if (c["stan"] == "info" or (c["sprawdzone"] and not c["plan"] and c["stan"] != "zostaw")) and now - _t(c["czas"]) > timedelta(hours=INFO_H):
            cases.pop(key)
    if new:
        store.add_write({"id": uuid.uuid4().hex[:12], "czas": _iso(now), "zrodlo": "zewnetrzna", "zmiany": new, "wynik": "zewnetrzna",
                         "opis": {lg: "; ".join(f"{x['co'][lg]}: {_v(x['bylo'])} → {_v(x['ustaw'])}" for x in new) for lg in ("pl", "en")}})
    if first or (base, cand, cases) != before:
        store.guard_update(marka=brand, baza=base, kandydat=cand, sprawy=cases)
    return new


def _seed(writes: list[dict], key: str, r: dict, now: datetime):
    """Pierwsze uruchomienie po aktualizacji: ostatnią zmianą tego ustawienia była niedawna zmiana spoza eManager → jej „było”."""
    for w in reversed(writes):
        for x in w.get("zmiany") or []:
            if KEY_OF.get(x.get("rola"), x.get("rola")) != key:
                continue
            ok = w.get("zrodlo") == "zewnetrzna" and _eq(x.get("ustaw"), r["wart"], r["tol"]) and now - _t(w["czas"]) <= timedelta(hours=SEED_H)
            return x.get("bylo") if ok else None
    return None


def _v(x) -> str:
    return "?" if x is None else f"{x:g}" if isinstance(x, (int, float)) else str(x)


# ---------------------------------------------------------------------------------------------------------------
# Plan i Sterowanie
# ---------------------------------------------------------------------------------------------------------------
def outside(store) -> frozenset:
    """Ustawienia zmienione poza eManager, przy których plan nie czeka na 14 godzin przed terminem."""
    return frozenset(k for k, c in (store.guard_copy().get("sprawy") or {}).items() if c["stan"] in ("czeka", "wroc"))


def _fights(st: dict, key: str, now: datetime) -> int:
    return sum(1 for t in (st.get("poprawki") or {}).get(key, []) if now - _t(t) <= timedelta(hours=24))


@_locked
def note_plan(store, wants: dict, now: datetime, gain: float | None = None, calculated: datetime | None = None, only=None,
              manual=(), run: datetime | None = None) -> None:
    """Czego chce plan ({klucz: wartość}) – po przeliczeniu. Sprawy, których plan nie dotyczy, zostają informacją.
    manual – zmiany, których Sterowanie samo nie robi (zostają radą). calculated – kiedy zaczęło się przeliczenie: starsze niż zmiana nic o niej nie wie.
    run – to samo dla marek z własnym sterownikiem (wołane co minutę, więc liczymy tylko nowe przeliczenia)."""
    st = store.guard_copy()
    cases, ch = st.get("sprawy") or {}, False
    for key, c in list(cases.items()):
        if (only is not None and key not in only) or (calculated is not None and calculated < _t(c["czas"])):
            continue
        if key not in wants and c["stan"] == "wroc":
            cases.pop(key)                                         # plan już niczego tu nie chce
            ch = True
            continue
        upd = {"plan": wants.get(key), "sprawdzone": True, "reka": key in manual, "mala": key in wants and gain is not None and gain < MIN_P}
        t = calculated or run
        if t is not None and t >= _t(c["czas"]).replace(second=0):
            last, same = c.get("przeliczone"), c.get("plan") == wants.get(key) and key in wants
            if last is None or not same:
                upd |= {"zgodne": 1, "przeliczone": _iso(t)} if last is None or t > _t(last) else {}
            elif t - _t(last) >= timedelta(minutes=RUN_GAP_MIN):
                upd |= {"zgodne": min(AGREE, c.get("zgodne", 0) + 1), "przeliczone": _iso(t)}
        if any(c.get(k) != v for k, v in upd.items()):
            c.update(upd)
            ch = True
    if ch:
        store.guard_update(sprawy=cases)


def _ready(c: dict, now: datetime) -> bool:
    """Czy Sterowanie może już samo wrócić do planu: minął czas i dwa przeliczenia z rzędu dały to samo."""
    return bool(c.get("wybrane")) or (now >= _t(c["termin"]) and c.get("zgodne", 0) >= AGREE)


def blocked(store, now: datetime) -> set:
    """Ustawienia, których Sterowanie teraz NIE rusza: czekamy na odpowiedź, użytkownik je zostawił albo ktoś wciąż je przestawia."""
    st, out = store.guard_copy(), set()
    for k, c in (st.get("sprawy") or {}).items():
        if c["stan"] == "zostaw" or not _ready(c, now) or (c["stan"] == "czeka" and _fights(st, k, now) >= FIGHT):
            out.add(k)
    return out


def due(store, now: datetime) -> dict:
    """{klucz: czy użytkownik sam wybrał powrót} – ustawienia, w których Sterowanie wraca do planu od razu."""
    st, stop = store.guard_copy(), blocked(store, now)
    return {k: bool(c.get("wybrane")) for k, c in (st.get("sprawy") or {}).items() if k not in stop and c["stan"] in ("czeka", "wroc")}


@_locked
def corrected(store, keys, now: datetime) -> None:
    """Sterowanie właśnie wróciło do planu w tych ustawieniach – zapamiętaj (wykrywanie „ktoś ciągle to przestawia”)."""
    st = store.guard_copy()
    cases, fix = st.get("sprawy") or {}, st.get("poprawki") or {}
    hit = [k for k in keys if k in cases]
    for k in hit:
        cases.pop(k)
        fix[k] = [t for t in fix.get(k, []) if now - _t(t) <= timedelta(hours=24)] + [_iso(now)]
    if hit:
        store.guard_update(sprawy=cases, poprawki=fix)


@_locked
def filter_writes(store, writes: list[dict], now: datetime, snap: dict | None = None, only=None) -> tuple[list[dict], bool]:
    """Falowniki z własnym sterownikiem (GivTCP, sterowniki.py): → (co wolno teraz zapisać, czy od razu, bez settle()).
    Ustawienia jednego okna idą razem: jedno wstrzymane wstrzymuje całość."""
    cases = store.guard_copy().get("sprawy") or {}
    if not cases:
        return writes, False
    of = {e: k for k, c in cases.items() for e in c["encje"]}
    from .zapisy import SOC_STEP
    tiny = bool(writes) and all(str(w["rola"]).endswith("soc") and abs((_num(w["bylo"]) or 0) - (_num(w["ustaw"]) or 0)) < SOC_STEP for w in writes)
    wants = {} if tiny else {of[w["encja"]]: w["ustaw"] for w in writes if w["encja"] in of}      # drobnej zmiany celu i tak nie zapisujemy
    if any(w.get("jak") == "fox" for w in writes):                 # Fox ESS: jeden zapis obejmuje wszystkie okresy
        wants.update({k: writes[0]["ustaw"] for k in cases if k.startswith("time_period_")})
    try:
        run = _t((snap or {}).get("czas"))
    except ValueError:
        run = None
    note_plan(store, wants, now, run=run, only={k for k, c in cases.items() if c["auto"] and (only is None or k in only)})
    if not wants:
        return writes, False
    if set(wants) & blocked(store, now):
        return [], False
    return writes, bool(set(wants) & set(due(store, now)))


@_locked
def written(store, writes: list[dict], now: datetime) -> None:
    """Po zapisie sterownika (GivTCP, sterowniki.py)."""
    es = {w["encja"] for w in writes}
    fox = any(w.get("jak") == "fox" for w in writes)
    corrected(store, [k for k, c in (store.guard_copy().get("sprawy") or {}).items()
                      if es & set(c["encje"]) or (fox and k.startswith("time_period_"))], now)


# ---------------------------------------------------------------------------------------------------------------
# Odpowiedź użytkownika, widok i powiadomienie
# ---------------------------------------------------------------------------------------------------------------
def keep_until(now: datetime, cheap) -> datetime:
    """Koniec najbliższego taniego okna (trwającego albo następnego); bez taniego okna – doba."""
    if not cheap or cheap[0] == cheap[1]:
        return now + timedelta(hours=24)
    end = datetime.combine(now.date(), cheap[1])
    return end if end > now else end + timedelta(days=1)


@_locked
def answer(store, cid: str, choice: str, now: datetime, cheap=None) -> dict | None:
    """„zostaw” – nie ruszaj do końca najbliższego taniego okna; „plan” – wróć do planu teraz; „ok” – schowaj informację."""
    cases = store.guard_copy().get("sprawy") or {}
    c = next((x for x in cases.values() if x["id"] == cid), None)
    if c is None or choice not in ("zostaw", "plan", "ok"):
        return None
    if choice == "ok":
        cases.pop(c["klucz"])
    elif choice == "zostaw":
        c.update(stan="zostaw", do=_iso(keep_until(now, cheap)))
    else:
        c.update(stan="wroc", wybrane=True)
    store.guard_update(sprawy=cases)
    return c


def view(store, now: datetime) -> list[dict]:
    """Karta na „Teraz”. typ: licze | pytanie | wraca | zostaje | spor | roznica (tryb bez zapisu albo mała oszczędność)
    | pasuje | liczy (prąd: plan przyjął nową wartość) | info."""
    st, c = store.guard_copy(), store.control_copy()
    ctl = c.get("tryb") == "sterowanie" and (c.get("urzadzenia") or {}).get("falownik")
    out = []
    for k, x in sorted((st.get("sprawy") or {}).items(), key=lambda p: p[1]["czas"]):
        if x["stan"] == "zostaw":
            typ = "zostaje"
        elif not x["auto"]:
            typ = "info"
        elif not x["sprawdzone"]:
            typ = "licze"
        elif not x["plan"] and x["plan"] != 0:
            typ = "liczy" if x["jedn"] == "A" else "pasuje"        # prąd: plan dostosował się do nowej wartości – mógł to być błąd
        elif not ctl or x.get("reka") or (x.get("mala") and not x.get("wybrane")):
            typ = "roznica"
        elif x["stan"] == "czeka" and _fights(st, k, now) >= FIGHT:
            typ = "spor"
        else:
            typ = "wraca" if _ready(x, now) else "pytanie"
        out.append({**{f: x.get(f) for f in ("id", "klucz", "co", "jedn", "bylo", "jest", "plan", "czas", "termin", "do", "cofnij")}, "typ": typ, "sterowanie": bool(ctl), "drugie": now >= _t(x["termin"]) and not _ready(x, now), "mala": bool(x.get("mala"))})
    return out


@_locked
def messages(store, now: datetime) -> list[tuple[str, str, str]]:
    """Powiadomienia do wysłania teraz: [(klucz, pl, en)] – każda zmiana raz, gdy wiadomo już, co na nią plan."""
    out, cases = [], store.guard_copy().get("sprawy") or {}
    for x in view(store, now):
        if x["typ"] in ("licze", "pasuje", "zostaje") or cases[x["klucz"]]["zgloszone"]:
            continue
        cases[x["klucz"]]["zgloszone"] = True
        u = f" {x['jedn']}" if x["jedn"] else ""
        was, cur, plan = (_v(x[f]) + u for f in ("bylo", "jest", "plan"))
        t = {lg: f"{x['co'][lg]}: {was} → {cur}." for lg in ("pl", "en")}
        tail = {"pytanie": _b(f"Plan chce {plan}. eManager sam wróci do planu około {x['termin'][11:16]}, gdy potwierdzi to drugie przeliczenie. Żeby zostawić swoje, naciśnij „Zostaw moje” na zakładce Teraz.",
                              f"The plan wants {plan}. eManager goes back to it by itself at about {x['termin'][11:16]}, once a second calculation agrees. To keep yours, press Keep mine on the Now tab."),
                "wraca": _b(f"Plan chce {plan}, więc eManager wraca do planu.", f"The plan wants {plan}, so eManager is going back to it."),
                "roznica": _b(f"Plan chce {plan}." + (" Różnica w kosztach jest mała, więc eManager sam tego nie zmienia." if x["mala"] else ""),
                              f"The plan wants {plan}." + (" The cost difference is small, so eManager doesn't change it itself." if x["mala"] else "")),
                "spor": _b("Coś ciągle przestawia to ustawienie, więc eManager przestał je poprawiać. Sprawdź automatyzacje i aplikację falownika.",
                           "Something keeps changing this setting, so eManager has stopped correcting it. Check your automations and the inverter's app."),
                "liczy": _b("Plan liczy już z nową wartością. Jeśli to pomyłka, przywróć poprzednią na zakładce Teraz.",
                            "The plan already uses the new value. If it was a mistake, restore the old one on the Now tab."),
                "info": _b("eManager sam tego nie poprawia. Sprawdź, czy tak ma być.", "eManager doesn't correct this itself. Check that it's what you want.")}[x["typ"]]
        out.append((("zewn_spor:" if x["typ"] == "spor" else "zewn:") + x["id"], f"Zmiana w falowniku poza eManager. {t['pl']} {tail['pl']}", f"Inverter changed outside eManager. {t['en']} {tail['en']}"))
    if out:
        store.guard_update(sprawy=cases)
    return out


# ---------------------------------------------------------------------------------------------------------------
# Kiedy przeliczyć plan od razu
# ---------------------------------------------------------------------------------------------------------------
WAKES = 3                # najwyżej tyle przeliczeń „od razu” na jedną sprawę na każdym etapie


def _needs(store, c: dict, st: dict, now: datetime) -> str | None:
    if not c["auto"]:
        return None
    if not c["sprawdzone"]:
        return "plan"                                              # nie wiemy jeszcze, co na to plan
    if c["plan"] is not None and c.get("zgodne", 0) < AGREE and c["stan"] == "czeka" and c.get("przeliczone") \
            and now - _t(c["przeliczone"]) >= timedelta(minutes=RUN_GAP_MIN + 1):
        return "drugie"                                            # drugie przeliczenie, także gdy odstęp jest długi (30 min)
    if c["plan"] is not None and c["klucz"] in due(store, now):
        return "powrot"                                            # można wracać – zapis robi się po przeliczeniu
    return None


def wants_run(store, now: datetime, new: bool, solis: bool) -> bool:
    """Marki z własnym sterownikiem zapisują co minutę bez przeliczenia, więc budzimy plan tylko przy nowej zmianie
    i do drugiego, potwierdzającego przeliczenia."""
    if new:
        return True
    st = store.guard_copy()
    return any((n := _needs(store, c, st, now)) and (solis or n == "drugie") and (c.get("obudzone") or {}).get(n, 0) < WAKES for c in (st.get("sprawy") or {}).values())


@_locked
def woke(store, now: datetime) -> None:
    st = store.guard_copy()
    cases = st.get("sprawy") or {}
    for c in cases.values():
        n = _needs(store, c, st, now)
        if n:
            c["obudzone"] = {**(c.get("obudzone") or {}), n: (c.get("obudzone") or {}).get(n, 0) + 1}
    store.guard_update(sprawy=cases)
