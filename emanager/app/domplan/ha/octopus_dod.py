"""Dodatki Octopus Energy: tanie godziny ładowania auta (Intelligent Go) i sesje Power Down / Power Up. Tylko odczyt.

Urządzenie „Octopus Energy” dodaje się w Urządzeniach (integracja octopus_energy, BottlecapDave). Bez niego nic z tego nie działa.
  • binary_sensor …_intelligent_dispatching – kiedy Octopus sam ładuje auto. W tych półgodzinach cały dom płaci tanią stawkę, o ile auto naprawdę
    się ładuje i mieści się w 6 godzinach na dobę (liczonych od południa do południa). Godziny „boost” są po zwykłej cenie.
  • event …_octoplus_power_down_events – sesje, w których Octopus płaci punkty za mniejszy pobór albo większe oddawanie (800 punktów = 1 funt),
  • event …_octoplus_power_up_events – sesje, w których prąd pobrany ponad zwykłe zużycie jest za darmo.
Liczą się tylko sesje, do których użytkownik dołączył. eManager zapisuje się sam wyłącznie po włączeniu przełącznika „dolacz” (domyślnie
wyłączony), tylko na Power Down i tylko w trybie Sterowanie. Power Up za żetony wybiera zawsze użytkownik, bo żetony się zużywają.
Ładowaniem auta w tej taryfie steruje Octopus, więc eManager zostawia je w spokoju i pilnuje tylko, żeby auto nie brało prądu z baterii domu.
Nagroda za sesję działa wyłącznie na wybór planu (Slot.bonus_p), nigdy nie wchodzi do kosztów na ekranie: ile naprawdę wyniesie, wie dopiero Octopus.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

from .data import _num

HALF = timedelta(minutes=30)
FMT = "%Y-%m-%dT%H:%M"
LIMIT_H = 6.0                 # tyle godzin ładowania auta na dobę jest po taniej stawce
MIN_CZESC = timedelta(minutes=10)      # krótszego skrawka półgodziny nie bierzemy za tani
CZEKAMY_MIN = 6               # tyle minut od początku półgodziny auto ma na rozpoczęcie ładowania
AUTO_W = 500
PUNKTY_ZA_P = 8.0             # 800 punktów = 1 funt
STAWKA_NIEZNANA_P = 20.0      # gdy Octopus nie podał punktów za kWh: ostrożnie, zwykle jest dużo więcej
DOM_KW = 1.0


def urzadzenie(devices: list[dict] | None) -> dict | None:
    return next((d for d in devices or [] if d.get("kategoria") == "dostawca" and d.get("marka") == "octopus"), None)


def _wl(d: dict, k: str) -> bool:
    return bool((d.get("parametry") or {}).get(k))


def _t(s, tz) -> datetime | None:
    try:
        t = s if isinstance(s, datetime) else datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.astimezone(tz).replace(tzinfo=None) if t.tzinfo else t


def _okres(x, tz) -> tuple[datetime, datetime] | None:
    a, b = _t(x.get("start"), tz), _t(x.get("end"), tz)
    return (a, b) if a and b and a < b and b - a < timedelta(hours=24) else None


def _attr(states: dict, e: str | None) -> dict:
    s = states.get(e or "") or {}
    return {} if s.get("state") in (None, "unavailable") else s.get("attributes") or {}


def _lista(x) -> list[dict]:
    return [i for i in x if isinstance(i, dict)] if isinstance(x, (list, tuple)) else []


def steruje_autem(devices, states) -> bool:
    """Czy auto ładuje Octopus (Intelligent Go): wtedy eManager nie rusza ładowarki."""
    d = urzadzenie(devices)
    return bool(d) and any((d.get("encje") or {}).get(r) and (states.get(d["encje"][r]) or {}).get("state") not in (None, "unavailable") for r in ("dyspozycje", "dyspozycje_2"))


def auto_w(devices, states) -> float | None:
    """Ile bierze teraz auto (wszystkie ładowarki). None = nie mierzy tego żaden czujnik."""
    out = None
    for d in devices or []:
        if d.get("kategoria") == "ev" and (e := (d.get("encje") or {}).get("moc")):
            s = states.get(e) or {}
            if (v := _num(s.get("state"))) is not None:
                out = (out or 0.0) + v * (1000 if (s.get("attributes") or {}).get("unit_of_measurement") == "kW" else 1)
    return out


def tanie(d: dict, states: dict, tz, now: datetime, moc_auta: float | None) -> list[tuple[datetime, str]]:
    """Półgodziny, w których Octopus ładuje auto: [(początek, „bylo” | „teraz” | „plan”)], najwyżej 6 godzin na dobę."""
    now, out = now.replace(tzinfo=None), {}
    slot = now.replace(minute=now.minute // 30 * 30, second=0, microsecond=0)
    for rola in ("dyspozycje", "dyspozycje_2"):
        e, ile, okresy = (d.get("encje") or {}).get(rola), {}, []
        a = _attr(states, e)
        for k in ("completed_dispatches", "started_dispatches", "planned_dispatches"):
            for x in _lista(a.get(k)):
                if str(x.get("source") or "").lower() in ("boost", "bump-charge", "test"):
                    continue
                if (o := _okres(x, tz)) and o not in okresy:
                    okresy.append(o)
        pol = set()
        for p, q in okresy:
            t = p.replace(minute=p.minute // 30 * 30, second=0, microsecond=0)
            while t < q:
                if min(q, t + HALF) - max(p, t) >= MIN_CZESC:
                    pol.add(t)
                t += HALF
        for t in sorted(pol):
            doba = (t - timedelta(hours=12)).date()
            ile[doba] = ile.get(doba, 0.0) + 0.5
            if ile[doba] > LIMIT_H:
                continue
            if t == slot and now - slot >= timedelta(minutes=CZEKAMY_MIN) and (moc_auta < AUTO_W if moc_auta is not None else states[e].get("state") != "on"):
                continue                                       # miało ładować, a nie ładuje: ta półgodzina będzie po zwykłej cenie
            out[t] = "bylo" if t < slot else "teraz" if t == slot else "plan"
    return sorted(out.items())


def sesje(d: dict, states: dict, tz, now: datetime) -> list[dict]:
    """Sesje, które trwają albo dopiero będą: {rodzaj: „dol” | „gora”, od, do, p, moja}. p = pensy za kWh z punktów (tylko „dol”)."""
    E, out, now = d.get("encje") or {}, {}, now.replace(tzinfo=None)
    for rodzaj, rola in (("dol", "sesje_dol"), ("gora", "sesje_gora")):
        a = _attr(states, E.get(rola))
        moje = _lista(a.get("joined_events")) if rodzaj == "dol" else _lista(a.get("events")) if _wl(d, "gora_zapisany") else []
        inne = _lista(a.get("available_events")) + ([] if rodzaj == "dol" or _wl(d, "gora_zapisany") else _lista(a.get("events")))
        for lista, moja in ((moje, True), (inne, False)):
            for x in lista:
                if not (o := _okres(x, tz)) or o[1] <= now or (rodzaj, *o) in out:
                    continue
                pkt = _num(x.get("octopoints_per_kwh"))
                out[(rodzaj, *o)] = {"rodzaj": rodzaj, "od": o[0].strftime(FMT), "do": o[1].strftime(FMT), "moja": moja,
                                     "p": None if rodzaj == "gora" or not pkt else round(pkt / PUNKTY_ZA_P, 1)}
    return sorted(out.values(), key=lambda s: (s["od"], s["do"]))


def miesci_sie(cfg, moc_auta_kw: float = 7.4) -> bool:
    """Czy główny bezpiecznik zniesie auto ładowane przez Octopus i baterię naraz. Gdy nie – bateria w tych godzinach się nie ładuje."""
    a = float(getattr(cfg, "main_fuse_a", 0) or 0)
    bat = float(getattr(cfg, "grid_charge_max_w", None) or getattr(cfg, "charge_w", None) or 3200) / 1000
    return not a or a * 0.9 * 0.23 >= moc_auta_kw + bat + DOM_KW


def zastosuj(cfg, devices, states: dict, tz, now: datetime):
    """→ (cfg z tanią stawką w dodatkowych godzinach, opis do ekranu albo None)."""
    d = urzadzenie(devices)
    if not d:
        return cfg, None
    info = {"tanie": [], "sesje": sesje(d, states, tz, now) if _wl(d, "sesje") else [], "auto": steruje_autem(devices, states), "za_maly_bezpiecznik": False}
    T = cfg.tariff
    if _wl(d, "okna"):
        godz = tanie(d, states, tz, now, auto_w(devices, states))
        base = now.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
        low = min(T.import_at(base + i * HALF) for i in range(48))
        nowe = [(t, k) for t, k in godz if T.import_at(t) > low + 0.01]              # nocne tanie okno jest tanie i bez tego
        if any(k != "bylo" for _, k in nowe) and not miesci_sie(cfg):
            info["za_maly_bezpiecznik"], nowe = True, [x for x in nowe if x[1] == "bylo"]
        if nowe:
            cfg = replace(cfg, tariff=replace(T, okazje=tuple((t.strftime("%Y-%m-%dT%H:%M"), low) for t, _ in nowe)))
        for t, k in nowe:
            if k == "bylo":
                continue
            if info["tanie"] and info["tanie"][-1]["do"] == t.strftime(FMT):
                info["tanie"][-1]["do"] = (t + HALF).strftime(FMT)
            else:
                info["tanie"].append({"od": t.strftime(FMT), "do": (t + HALF).strftime(FMT), "p": round(low, 2)})
    return cfg, info


def bonusy(slots: list, info: dict | None) -> list:
    """Sesje, do których użytkownik dołączył, zmieniają wartość prądu w planie (nie koszt na ekranie)."""
    moje = [s for s in (info or {}).get("sesje") or [] if s["moja"]]
    if not moje:
        return slots
    out = []
    for x in slots:
        b = 0.0
        for s in moje:
            od, do = datetime.fromisoformat(s["od"]), datetime.fromisoformat(s["do"])
            cz = (min(do, x.start + HALF) - max(od, x.start)) / HALF
            if cz > 0:
                b += cz * ((s["p"] or STAWKA_NIEZNANA_P) if s["rodzaj"] == "dol" else -max(0.0, x.import_p))
        out.append(replace(x, bonus_p=round(b, 3)) if b else x)
    return out


def podpis(devices, states: dict, tz, now: datetime) -> tuple | None:
    """Zmiana podpisu = plan trzeba policzyć od razu (nowe godziny, nowa sesja, auto nie zaczęło ładować)."""
    d = urzadzenie(devices)
    if not d:
        return None
    g = tanie(d, states, tz, now, auto_w(devices, states)) if _wl(d, "okna") else []
    s = sesje(d, states, tz, now) if _wl(d, "sesje") else []
    teraz = now.replace(tzinfo=None)
    return (tuple(t.strftime(FMT) for t, k in g if k != "bylo" and t + HALF > teraz), tuple((x["rodzaj"], x["do"], x["moja"]) for x in s))


# ---- samodzielny zapis na Power Down (przełącznik „dolacz”) -----------------------------------------------------------------------
PROBY = 2                     # tyle razy próbujemy zapisać się na jedną sesję
PONOW_MIN = 15                # tyle minut czekamy, aż zapis pokaże się w integracji (odświeża się co kilka minut)
PRZED_MIN = 5                 # sesji, która zaczyna się szybciej, już nie zapisujemy


def sam_zapisze(devices, control: dict | None) -> bool:
    d = urzadzenie(devices)
    return bool(d and _wl(d, "dolacz") and _wl(d, "sesje") and (control or {}).get("tryb") == "sterowanie")


def do_zapisu(d: dict | None, states: dict, tz, now: datetime) -> list[dict]:
    """Ogłoszone sesje Power Down, na które można się jeszcze zapisać: [{kod, od, do, p}]."""
    if not d or not (_wl(d, "dolacz") and _wl(d, "sesje")):
        return []
    a, now, out = _attr(states, (d.get("encje") or {}).get("sesje_dol")), now.replace(tzinfo=None), []
    moje = {o for x in _lista(a.get("joined_events")) if (o := _okres(x, tz))}
    for x in _lista(a.get("available_events")):
        o, kod = _okres(x, tz), x.get("code")
        if o and isinstance(kod, str) and kod.strip() and o not in moje and o[0] - now >= timedelta(minutes=PRZED_MIN):
            pkt = _num(x.get("octopoints_per_kwh"))
            out.append({"kod": kod, "od": o[0], "do": o[1], "p": round(pkt / PUNKTY_ZA_P, 1) if pkt else None})
    return sorted(out, key=lambda s: s["od"])


def zapisz_sie(client, store, devices, states: dict, tz, now: datetime, notice=None) -> dict | None:
    """Jeden krok (co minutę): najwyżej jeden zapis naraz. → {"stan": „zapis” | „proba” | „blad”, "pl", "en"} do dziennika albo None.
    Powiadomienie o udanym zapisie wysyła zwykłe powiadomienie o sesji, gdy integracja pokaże ją jako naszą."""
    tryb = store.control_copy().get("tryb")
    d = urzadzenie(devices)
    if tryb not in ("sterowanie", "proba"):
        return None
    pam = store.octo_zapisy = getattr(store, "octo_zapisy", None) or {}      # kod → {n, kiedy}
    teraz = now.replace(tzinfo=None)
    for s in do_zapisu(d, states, tz, now):
        w, kiedy = pam.get(s["kod"]), (f"{s['od']:%d.%m %H:%M}–{s['do']:%H:%M}", f"{s['od']:%d/%m %H:%M}–{s['do']:%H:%M}")
        if w and teraz - w["kiedy"] < timedelta(minutes=PONOW_MIN):
            continue
        if tryb == "proba":
            if w:
                continue
            pam[s["kod"]] = {"n": 1, "kiedy": teraz}
            return {"stan": "proba", "pl": f"PRÓBA: teraz zapisałbym Cię na Power Down {kiedy[0]}", "en": f"TRIAL: would now join Power Down {kiedy[1]}"}
        if w and w["n"] >= PROBY:
            if not w.get("koniec"):
                w["koniec"] = True
                if notice:
                    notice("octopus_zapis:" + s["kod"], f"Nie udało się zapisać na sesję Power Down {kiedy[0]}. Dołącz w aplikacji Octopus, jeśli chcesz nagrodę.",
                           f"Couldn't join the Power Down session {kiedy[1]}. Join in the Octopus app if you want the reward.")
                return {"stan": "blad", "pl": f"Power Down {kiedy[0]}: zapis się nie udał", "en": f"Power Down {kiedy[1]}: joining failed"}
            continue
        pam[s["kod"]] = {"n": (w or {"n": 0})["n"] + 1, "kiedy": teraz}
        try:
            client.octopus_join(d["encje"]["sesje_dol"], s["kod"], confirmed=True)
        except Exception as ex:  # noqa: BLE001 – ponowimy raz, potem powiadomienie
            return {"stan": "blad", "pl": f"Power Down {kiedy[0]}: zapis odrzucony ({str(ex)[:120]})", "en": f"Power Down {kiedy[1]}: joining refused ({str(ex)[:120]})"}
        return {"stan": "zapis", "pl": f"wysłano zapis na Power Down {kiedy[0]}", "en": f"asked to join Power Down {kiedy[1]}"}
    return None
