"""Ładowarki samochodu sterowane przez ich własne integracje w Home Assistant. Jeden język dla ev.py: „tyle amperów” albo „stop”.

  • OCPP i podobne – limit prądu przyjmuje 0 A (dotychczasowa droga, ev.py zapisuje sam),
  • Wallbox (wbudowana)          – number „max_charging_current” (od 6 A) i switch „paused” (włączony = ładuje),
  • Hypervolt (gndean)           – number „max_current” (od 6 A) i switch „charging”; stan po „charging_readiness”,
  • myenergi Zappi (ha-myenergi) – select „charge_mode”: Fast / Eco / Eco+ / Stopped; amperów nie da się podać. Na słońcu Eco+
    samo dopasowuje moc do nadwyżki, a główny bezpiecznik pilnuje dodatkowo sama ładowarka,
  • Ohme (wbudowana)             – select „charge_mode”: smart_charge / max_charge / paused; też bez amperów,
  • Zaptec Go / Go 2 (custom-components/zaptec) – switch „Charging” (stop / wznów) i number z prądem. Zaptec zaleca zmieniać „Available current”
    instalacji, a nie maksimum ładowarki, i nie częściej niż co 15 min. Prąd ładowarki ustawiamy tylko, gdy instalacja ma kilka ładowarek.
    Obniżyć prąd wolno zawsze (bezpiecznik), drugi raz w ciągu 15 min od razu do minimum, żeby zmian było mało.
Ta sama ładowarka dodana i przez OCPP, i przez chmurę: steruje tylko OCPP (podwojne), nigdy obie drogi naraz.
Encje rozpoznaje drivers.py po stałych kluczach integracji, więc nazwy i język Home Assistant nie mają znaczenia.
To, co ładowarka miała ustawione wcześniej, zapamiętujemy i oddajemy, gdy eManager przestaje nią sterować.
Integracje pytają swoją chmurę co 30–60 s, dlatego polecenie powtarzamy dopiero, gdy naprawdę nie zadziałało.
"""
from __future__ import annotations

import math
from datetime import datetime

from .data import _num

V = 230.0
MIN_A, MAX_A = 6, 32
POWTORZ_S = 240           # tyle czekamy, aż integracja pokaże nowy stan
WLACZ_S = 600             # po wstrzymaniu najwcześniej po 10 min włączamy znowu (chyba że prosi o to użytkownik)
KROK_A = 3                # przez chmurę: mniejszych zmian prądu nie wysyłamy
PROBY = 3                 # tyle razy bez skutku → przerwa i wpis w dzienniku
PRZERWA_S = 1800
NA_DZIEN = 60
ODLACZONE = ("available", "unavailable", "unknown", "faulted", "none", "", "disconnected", "unplugged", "ev disconnected", "ready_no_car", "fault", "error", "off")
TRYBY = {"zappi": {"pelna": "Fast", "slonce": "Eco+", "stop": "Stopped"}, "ohme": {"pelna": "max_charge", "slonce": None, "stop": "paused"}}
MARKI = ("zappi", "ohme", "wallbox", "hypervolt", "zaptec")
ZAPTEC = ("zaptec_go", "zaptec_go2")
PRAD_CO_S = 900           # Zaptec: podnosić prąd najwyżej co 15 min; tyle samo odstępu między wstrzymaniem a wznowieniem
LUZ_A = 2                 # Zaptec: o tyle amperów bezpiecznik ma zapas, więc dla tak małej różnicy prądu nie zmieniamy
SLONCE_ZAPAS = 0.8        # Zaptec na słońcu: bierzemy 80% nadwyżki, bo prądu nie można poprawiać co minutę
SPOZNIENIE_S = 150        # tyle po poleceniu odczyt mocy z chmury może jeszcze być stary
BRAK = ("unavailable", "unknown", "none", "")
SN: dict[str, str] = {}   # urządzenie OCPP → numer seryjny, który podała ładowarka


def _st(states, e):
    return (states.get(e) or {}).get("state") if e else None


def _reg() -> dict:
    """Rejestr HA: ten z interfejsu albo pobrany przez strażnika."""
    from . import drivers as DR
    from . import sterowniki as SW
    return DR.REG or SW._REG["v"]


def _zaptec(d: dict) -> dict:
    """Encje Zapteca, których nie ma w formularzu: {rola: encja}. Szukamy w rejestrze HA po stałych kluczach, na tej ładowarce i jej instalacji."""
    reg, E = _reg(), d.get("encje") or {}
    ja = next((r for e in (E.get("limit_pradu"), E.get("sterowanie"), E.get("stan"), E.get("moc")) if e and (r := reg.get(e)) and r.get("platforma") == "zaptec"), None)
    if not ja or not ja.get("urzadzenie"):
        return {}
    box, inst, out = ja["urzadzenie"], ja.get("via"), {}
    chce = {(box, "number", "charger_max_current"): "maks", (box, "number", "charger_min_current"): "min", (box, "binary_sensor", "is_online"): "online",
            (box, "sensor", "charge_current_set"): "przydzielony", (inst, "number", "available_current"): "instalacja"}
    obok = set()
    for e, r in reg.items():
        if r.get("platforma") != "zaptec":
            continue
        uid, dom = str(r.get("uid") or ""), e.split(".", 1)[0]
        if inst and r.get("via") == inst:
            obok.add(r.get("urzadzenie"))
        for (u, dm, k), rola in chce.items():
            if u and r.get("urzadzenie") == u and dom == dm and uid.endswith("_" + k):
                out[rola] = e
    if len(obok) != 1:                                        # prąd instalacji jest wspólny dla wszystkich jej ładowarek
        out.pop("instalacja", None)
    return out


def limit_e(d: dict, states: dict) -> str | None:
    """Encja, którą ustawiamy prąd. Zaptec z jedną ładowarką: prąd instalacji, tak jak zaleca producent."""
    e = (d.get("encje") or {}).get("limit_pradu")
    if rodzaj(d) == "zaptec" and (i := _zaptec(d).get("instalacja")) and i in states:
        return i
    return e


def min_a(d: dict, states: dict) -> float:
    """Poniżej tego prądu ładowarka nie ładuje: 6 A albo więcej, gdy tak ustawiono w Zaptecu."""
    return max(MIN_A, math.ceil(_num(_st(states, _zaptec(d).get("min"))) or 0)) if rodzaj(d) == "zaptec" else MIN_A


def numery(states: dict) -> None:
    """Zapamiętuje numery seryjne ładowarek OCPP (czujnik „Serial”), także na czas, gdy ładowarka milczy."""
    for e, r in _reg().items():
        if r.get("platforma") == "ocpp" and e.startswith("sensor.") and (e.endswith("_serial") or str(r.get("uid") or "").lower().endswith(".serial")):
            if str(s := _st(states, e) or "").lower() not in BRAK:
                SN[r.get("urzadzenie") or ""] = str(s).upper()


def podwojne(devices: list[dict]) -> dict[str, str]:
    """Ta sama ładowarka Zaptec dodana dwa razy: {id tej z chmury: id tej z OCPP}. W trybie OCPP Zaptec słucha tylko OCPP, więc zostaje ta droga.
    Rozstrzyga numer seryjny. Gdy go nie znamy, a jest po jednej z każdej strony i ta z OCPP nie jest innej marki, uznajemy je za jedną:
    lepiej nie sterować drugą, niż wysyłać sprzeczne polecenia do tej samej."""
    ev = [d for d in devices if d.get("kategoria") == "ev"]
    chmura = [d for d in ev if rodzaj(d) == "zaptec" or d.get("marka") in ZAPTEC and rodzaj(d) is None]
    ocpp = [d for d in ev if d.get("marka") == "ocpp" and rodzaj(d) == "amp"]
    if not chmura or not ocpp:
        return {}
    reg, out = _reg(), {}
    w = lambda d: next((r for e in (d.get("encje") or {}).values() if e and (r := reg.get(e)) and r.get("platforma") in ("zaptec", "ocpp")), {})      # noqa: E731
    for c in chmura:
        sn = str(w(c).get("sn") or "").upper()
        for o in ocpp:
            r = w(o)
            so = SN.get(r.get("urzadzenie") or "") or str(r.get("sn") or "").upper()
            kto = f"{r.get('producent') or ''} {r.get('model') or ''}".lower().strip()
            if sn == so if sn and so else len(chmura) == len(ocpp) == 1 and (not kto or "zaptec" in kto):
                out[c["id"]] = o["id"]
    return out


def laczy(d: dict, states: dict) -> bool:
    """Czy ładowarka odpowiada: są odczyty jej ustawień, a Zaptec mówi, że sama jest połączona ze swoją chmurą."""
    if rodzaj(d) == "zaptec" and str(_st(states, _zaptec(d).get("online")) or "").lower() == "off":
        return False
    return prad(d, states) is not None


def rodzaj(d: dict) -> str | None:
    """amp – limit prądu z 0 A (OCPP); marka – jedna z MARKI; None – tej ładowarki eManager nie ustawia."""
    from .drivers import can_write
    E, m = d.get("encje") or {}, d.get("marka")
    if d.get("dubel"):                                         # ta sama ładowarka jest już sterowana przez OCPP
        return None
    lim = E.get("limit_pradu") or ""
    if lim.endswith("_maximum_current"):                       # Zaptec, Zappi… podłączone dodatkowo przez OCPP: ta droga jest lokalna i dokładna
        return "amp"
    if m in TRYBY:
        return m if str(E.get("tryb") or "").startswith("select.") else None
    if m in ("wallbox", "hypervolt"):
        return m if str(E.get("sterowanie") or "").startswith("switch.") and lim.startswith("number.") else None
    if m in ZAPTEC:
        return "zaptec" if str(E.get("sterowanie") or "").startswith("switch.") and lim.startswith("number.") and E.get("stan") else None
    return "amp" if lim and can_write(m) else None


def status(d: dict, states: dict) -> str:
    """Stan połączenia z autem: „available” = nie ma auta (albo nie wiadomo). Bez encji stanu – zakładamy, że auto stoi."""
    E, r = d.get("encje") or {}, d.get("marka")
    plug = _st(states, E.get("podlaczony"))
    if plug is not None and str(plug).lower() not in ("unknown", "unavailable", ""):
        return "available" if str(plug).lower() in ODLACZONE else "charging"
    if not E.get("stan"):
        return "charging" if not E.get("podlaczony") else "available"
    s = str(_st(states, E["stan"]) or "").lower()
    if r == "wallbox" and s in ("ready", "locked", "updating"):          # Wallbox: „Ready” = gotowa, ale bez auta
        return "available"
    return "available" if s in ODLACZONE and s not in ("unavailable", "unknown", "none", "") else s


def max_a(d: dict, states: dict) -> float:
    a = ((states.get(limit_e(d, states)) or {}).get("attributes") or {}).get("max")
    if rodzaj(d) == "zaptec" and limit_e(d, states) != d["encje"]["limit_pradu"]:        # prąd instalacji nie może przekroczyć maksimum samej ładowarki
        return min(x for x in (MAX_A, _num(a), _num(_st(states, _zaptec(d).get("maks")))) if x)
    return min(MAX_A, _num(a) or MAX_A) if rodzaj(d) not in TRYBY else MAX_A


def prad(d: dict, states: dict, pelny: float = MAX_A) -> float | None:
    """Ile amperów ładowarka ma teraz pozwolone. 0 = wstrzymana, None = brak odczytu."""
    E, r = d.get("encje") or {}, rodzaj(d)
    if r == "amp":
        return _num(_st(states, E.get("limit_pradu")))
    if r in TRYBY:
        s = _st(states, E.get("tryb"))
        if s is None or str(s).lower() in ("unavailable", "unknown", ""):
            return None
        return 0.0 if str(s).lower() == TRYBY[r]["stop"].lower() else pelny
    sw, lim = str(_st(states, E.get("sterowanie")) or "").lower(), _num(_st(states, limit_e(d, states)))
    if r == "zaptec":                                          # przełącznika „nie ma”, gdy nie da się go użyć (brak auta, auto pełne), więc rozstrzyga stan ładowarki
        s = str(_st(states, E.get("stan")) or "").lower()
        if s in BRAK or lim is None:
            return None
        return 0.0 if lim < min_a(d, states) or s != "connected_charging" and sw == "off" else lim
    if sw not in ("on", "off") or lim is None:
        return None
    if r == "hypervolt":                                       # switch mówi „ładuje”, a nie „wolno ładować” – rozstrzyga gotowość
        g = str(_st(states, E.get("stan")) or "").lower()
        return 0.0 if "stopped" in g or (not g and sw == "off") else lim
    return lim if sw == "on" else 0.0


FAZY_S = {"amp": 90}      # tyle prąd musi stać bez zmian, żeby odczyt mocy na pewno był już nowy; ładowarki przez chmurę: FAZY_CHMURA_S
FAZY_CHMURA_S = 180


def fazy(d: dict, ev: dict) -> tuple[int, bool]:
    """Na ilu fazach ładuje to auto → (fazy, czy wiadomo). Dopóki nie wiadomo, ze słońca wolno dać tylko najmniejszy prąd:
    to samo 6 A to 1,4 kW na jednej fazie i 4,1 kW na trzech. Ładowarka, która zawsze ładowała na jednej fazie, nie musi tego sprawdzać co podłączenie."""
    if rodzaj(d) in TRYBY:                                     # bez amperów: Zappi samo dopasowuje moc, Ohme liczymy z całej mocy auta
        return 1, True
    F = ev.get("fazy") or {}
    if F.get("id") != d.get("id"):
        return 1, False
    return (F["ile"], True) if F.get("pewne") else (1, F.get("naj") == 1)


def poznaj_fazy(d: dict, ev: dict, cur: float | None, car_w: float, now: datetime) -> dict | None:
    """Uczy się faz z mocy, którą auto bierze przy znanym prądzie → nowe pole „fazy” w ev.json albo None (bez zmian).
    W czasie jednego podłączenia liczba faz może tylko rosnąć: pod koniec ładowania auto trójfazowe bierze mniej i wygląda jak jednofazowe."""
    if rodzaj(d) in TRYBY:
        return None
    F0 = ev.get("fazy") or {}
    F = dict(F0) if F0.get("id") == d.get("id") else {"id": d.get("id")}
    if not cur or F.get("a") != cur:
        F.update(a=cur or 0, od=now.isoformat(timespec="seconds"))
        return F if F != F0 else None
    x = car_w / (cur * V)
    if x < 0.6 or (now - datetime.fromisoformat(F["od"])).total_seconds() < FAZY_S.get(rodzaj(d), FAZY_CHMURA_S):
        return None
    ile = 1 if x <= 1.4 else 3 if x > 2.4 or cur > 16 else 2      # powyżej 16 A auto bierze mniej, niż wolno (11 kW przy 32 A), więc liczymy ostrożnie
    F.update(ile=max(ile, F.get("ile") or 1) if F.get("pewne") else ile, pewne=True)
    F["naj"] = max(F.get("naj") or 1, F["ile"])
    return F if F != F0 else None


def stary_odczyt(d: dict, ev: dict, now: datetime) -> bool:
    """Czy odczyt mocy z chmury może być jeszcze sprzed ostatniego polecenia."""
    M = ev.get("marka") or {}
    return rodzaj(d) in MARKI and M.get("id") == d.get("id") and bool(M.get("t")) and (now - datetime.fromisoformat(M["t"])).total_seconds() < FAZY_CHMURA_S


def moc_teraz(d: dict, ev: dict, states: dict, w: float, now: datetime) -> float:
    """Moc auta tuż po poleceniu przez chmurę: odczyt jest jeszcze sprzed zmiany, więc liczymy ją z ustawionego prądu. Inaczej nadwyżka wychodzi za duża albo za mała."""
    a = (ev.get("marka") or {}).get("amp")                      # tyle zleciliśmy: stan ładowarki też bywa jeszcze stary
    a = prad(d, states) if a is None else a
    if rodzaj(d) in TRYBY or a is None or not stary_odczyt(d, ev, now):
        return w
    return min(a * V * fazy(d, ev)[0], ev.get("moc_max_w") or 1e9)


def cel(d: dict, amp: float, slonce: bool, pelny: float, stoi: bool = False) -> float:
    """Ładowarka bez amperów: albo pełna moc (gdy się mieści), albo stop. Zappi na słońcu sam dopasowuje moc."""
    r = rodzaj(d)
    if r not in TRYBY or amp < MIN_A:
        return amp
    if slonce and TRYBY[r]["slonce"]:
        return amp
    return pelny if amp >= (pelny if stoi else pelny - 1) else 0.0          # żeby ruszyć, trzeba odrobiny więcej miejsca niż żeby ładować dalej


def _opcja(states, e, chce: str) -> str:
    """Dokładna pisownia opcji z encji (integracje zmieniają wielkość liter)."""
    for o in ((states.get(e) or {}).get("attributes") or {}).get("options") or []:
        if str(o).lower() == chce.lower():
            return o
    return chce


def polecenia(d: dict, states: dict, amp: float, slonce: bool) -> list[tuple[str, str, dict]]:
    """Co trzeba wysłać, żeby ładowarka dawała tyle amperów. Pusta lista = już tak jest."""
    E, r = d.get("encje") or {}, rodzaj(d)
    if r in TRYBY:
        e, T = E["tryb"], TRYBY[r]
        chce = _opcja(states, e, T["stop"] if amp < MIN_A else T["slonce"] if slonce and T["slonce"] else T["pelna"])
        return [] if str(_st(states, e)).lower() == chce.lower() else [("select", "select_option", {"entity_id": e, "option": chce})]
    out, teraz = [], prad(d, states)
    if r == "zaptec":
        sw, e = str(_st(states, E["sterowanie"]) or "").lower(), limit_e(d, states)
        if amp < min_a(d, states):                             # zatrzymać można tylko to, co ładuje; auto, które ruszy samo, zatrzymamy za minutę
            return [("switch", "turn_off", {"entity_id": E["sterowanie"]})] if sw == "on" else []
        lim = _num(_st(states, e))
        if lim is not None and (amp < lim or amp - lim >= KROK_A or lim < min_a(d, states)) and int(amp) != round(lim):
            out.append(("number", "set_value", {"entity_id": e, "value": int(amp)}))
        if sw == "off":                                        # „off” = wstrzymana poleceniem i da się wznowić
            out.append(("switch", "turn_on", {"entity_id": E["sterowanie"]}))
        return out
    if amp < MIN_A:
        return [("switch", "turn_off", {"entity_id": E["sterowanie"]})] if teraz else []
    lim = _num(_st(states, E["limit_pradu"]))
    if lim is None or amp < lim or amp - lim >= KROK_A:        # w dół zawsze (bezpiecznik), w górę dopiero od 3 A
        if lim is None or round(lim) != round(amp):
            out.append(("number", "set_value", {"entity_id": E["limit_pradu"], "value": int(amp)}))
    if not teraz:
        out.append(("switch", "turn_on", {"entity_id": E["sterowanie"]}))
    return out


def spokojnie(d: dict, states: dict, amp: float, ev: dict, now: datetime, slonce: bool, prosba: bool) -> float:
    """Zaptec: prąd, który wolno ustawić teraz. W górę co 15 min, w dół od razu, a drugi raz w tym czasie do minimum."""
    m = min_a(d, states)
    if rodzaj(d) != "zaptec" or amp < m:
        return amp
    lim, teraz, t = _num(_st(states, limit_e(d, states))) or 0.0, prad(d, states), (ev.get("marka") or {}).get("prad_t")
    swieza = bool(t) and (now - datetime.fromisoformat(t)).total_seconds() < PRAD_CO_S
    if amp > lim:
        if swieza and not prosba and lim >= m:
            return lim
        return max(m, math.floor(amp * SLONCE_ZAPAS), lim) if slonce else amp
    if amp == lim or not slonce and teraz and lim - amp <= LUZ_A:      # tyle mieści się w 10% zapasu bezpiecznika
        return lim
    return m if swieza and teraz else max(m, math.floor(amp * SLONCE_ZAPAS)) if slonce else amp


def po_poleceniu(d: dict, ev: dict, now: datetime) -> bool:
    """Czy polecenie poszło przed chwilą, więc moc auta w chmurze może być jeszcze stara."""
    M = ev.get("marka") or {}
    return rodzaj(d) == "zaptec" and M.get("id") == d.get("id") and bool(M.get("t")) and (now - datetime.fromisoformat(M["t"])).total_seconds() < SPOZNIENIE_S


def nie_slucha(d: dict, states: dict) -> bool:
    """Zaptec przydziela autu wyraźnie więcej, niż mu pozwoliliśmy (np. tryb „stand-alone” albo Zaptec Sense)."""
    if rodzaj(d) != "zaptec" or str(_st(states, d["encje"].get("stan")) or "").lower() != "connected_charging":
        return False
    p, lim = _num(_st(states, _zaptec(d).get("przydzielony"))), _num(_st(states, limit_e(d, states)))
    return p is not None and lim is not None and p > lim + 1


def zapamietaj(d: dict, states: dict) -> dict:
    """Stan sprzed pierwszego polecenia – do oddania po wyłączeniu sterowania."""
    E, r = d.get("encje") or {}, rodzaj(d)
    if r in TRYBY:
        return {"tryb": _st(states, E["tryb"])}
    e = limit_e(d, states)
    return {"limit_pradu": _num(_st(states, e)), **({"encja": e} if r == "zaptec" else {})}


def wolno_wyslac(ev: dict, kom: list, now: datetime, prosba: bool, obniza: bool = False, przerwa: int = WLACZ_S) -> str | None:
    """None = wyślij; inaczej powód, dla którego czekamy. ev: stan z ev.json (pole „marka”)."""
    M = ev.get("marka") or {}
    ago = lambda k: (now - datetime.fromisoformat(M[k])).total_seconds() if M.get(k) else 1e9          # noqa: E731
    if M.get("dzien") == now.strftime("%Y-%m-%d") and M.get("ile", 0) >= NA_DZIEN and not obniza:           # wstrzymać i obniżyć prąd wolno zawsze (bezpiecznik)
        return "limit"
    if M.get("kom") == kom and ago("t") < (PRZERWA_S if M.get("razy", 0) >= PROBY else 50 if M.get("blad") else POWTORZ_S):
        return "czeka_na_stan"
    wlacza = kom[-1][1] == "turn_on" or kom[-1][1] == "select_option" and str(kom[-1][2]["option"]).lower() not in ("stopped", "paused")
    if wlacza and not prosba and M.get("stop") and ago("stop") < przerwa:
        return "za_wczesnie"
    return None


def swiezy_stop(ev: dict, now: datetime) -> bool:
    """Czy ładowanie wstrzymano przed chwilą – zaraz może ruszyć znowu."""
    t = (ev.get("marka") or {}).get("stop")
    return not t or (now - datetime.fromisoformat(t)).total_seconds() < WLACZ_S + 120


def zanotuj(ev: dict, kom: list, now: datetime, bylo: dict) -> dict:
    """Nowa wartość pola „marka” w ev.json po wysłaniu polecenia."""
    M, dz = dict(ev.get("marka") or {}), now.strftime("%Y-%m-%d")
    stop = kom[-1][1] == "turn_off" or str(kom[-1][2].get("option", "")).lower() in ("stopped", "paused")
    M.update(razy=M.get("razy", 0) + 1 if M.get("kom") == kom else 1, kom=kom, t=now.isoformat(timespec="seconds"),
             ile=(M.get("ile", 0) if M.get("dzien") == dz else 0) + 1, dzien=dz, bylo=M.get("bylo") or bylo)
    if any(k[0] == "number" for k in kom):
        M["prad_t"] = M["t"]
    if stop:
        M["stop"] = M["t"]
    return M


def oddaj(d: dict | None, states: dict, ev: dict) -> list[tuple[str, str, dict]]:
    """Polecenia, które przywracają ustawienia sprzed sterowania."""
    b = (ev.get("marka") or {}).get("bylo") or {}
    if not d or not b or rodzaj(d) not in MARKI:
        return []
    E, out = d.get("encje") or {}, []
    if b.get("tryb") and str(_st(states, E.get("tryb"))).lower() != str(b["tryb"]).lower():
        return [("select", "select_option", {"entity_id": E["tryb"], "option": _opcja(states, E["tryb"], b["tryb"])})]
    if b.get("encja") in states and b.get("limit_pradu") is not None:                # Zaptec: ta sama encja, którą zmienialiśmy
        if _num(_st(states, b["encja"])) != b["limit_pradu"]:
            out.append(("number", "set_value", {"entity_id": b["encja"], "value": int(x) if float(x := b["limit_pradu"]).is_integer() else x}))
        if str(_st(states, E.get("sterowanie")) or "").lower() == "off" and (ev.get("marka") or {}).get("stop"):
            out.append(("switch", "turn_on", {"entity_id": E["sterowanie"]}))
        return out
    if b.get("limit_pradu") and _num(_st(states, E.get("limit_pradu"))) != b["limit_pradu"]:
        out.append(("number", "set_value", {"entity_id": E["limit_pradu"], "value": int(b["limit_pradu"])}))
    if "limit_pradu" in b and prad(d, states) == 0:
        out.append(("switch", "turn_on", {"entity_id": E["sterowanie"]}))
    return out


def oddaj_najwyzej(d: dict, states: dict, kom: list, a: float) -> list[tuple[str, str, dict]]:
    """Zaptec po samoczynnym wyłączeniu Sterowania: poprzedni prąd, ale nie większy niż a. Gdy nie ma miejsca nawet na najmniejszy – stoi."""
    if a < min_a(d, states):
        return polecenia(d, states, 0, False)
    e = limit_e(d, states)
    num = next((k for k in kom if k[0] == "number"), None)
    ma = min(a, num[2]["value"] if num else _num(_st(states, e)) or a)
    out = [("number", "set_value", {"entity_id": num[2]["entity_id"] if num else e, "value": int(ma)})] if num or ma != _num(_st(states, e)) else []
    return out + [k for k in kom if k[0] == "switch"]


def opis(d: dict, kom: list, states: dict) -> list[dict]:
    """Ślad do zakładki „Zmiany”."""
    n = {"select": ("Ładowarka – tryb", "Charger – mode"), "number": ("Ładowarka – limit prądu", "Charger – current limit"), "switch": ("Ładowarka – ładowanie", "Charger – charging")}
    out = []
    for dom, svc, x in kom:
        e, s = x["entity_id"], _st(states, x["entity_id"])
        out.append({"rola": "ev_limit", "co": {"pl": n[dom][0], "en": n[dom][1]}, "encja": e, "bylo": _num(s) if dom == "number" else s,
                    "ustaw": float(x["value"]) if dom == "number" else x.get("option") or svc.replace("turn_", "")})
    return out
