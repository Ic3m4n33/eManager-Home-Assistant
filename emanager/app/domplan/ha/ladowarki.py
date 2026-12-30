"""Ładowarki samochodu sterowane przez ich własne integracje w Home Assistant. Jeden język dla ev.py: „tyle amperów” albo „stop”.

  • OCPP i podobne – limit prądu przyjmuje 0 A (dotychczasowa droga, ev.py zapisuje sam),
  • Wallbox (wbudowana)          – number „max_charging_current” (od 6 A) i switch „paused” (włączony = ładuje),
  • Hypervolt (gndean)           – number „max_current” (od 6 A) i switch „charging”; stan po „charging_readiness”,
  • myenergi Zappi (ha-myenergi) – select „charge_mode”: Fast / Eco / Eco+ / Stopped; amperów nie da się podać. Na słońcu Eco+
    samo dopasowuje moc do nadwyżki, a główny bezpiecznik pilnuje dodatkowo sama ładowarka,
  • Ohme (wbudowana)             – select „charge_mode”: smart_charge / max_charge / paused; też bez amperów.
Encje rozpoznaje drivers.py po stałych kluczach integracji, więc nazwy i język Home Assistant nie mają znaczenia.
To, co ładowarka miała ustawione wcześniej, zapamiętujemy i oddajemy, gdy eManager przestaje nią sterować.
Integracje pytają swoją chmurę co 30–60 s, dlatego polecenie powtarzamy dopiero, gdy naprawdę nie zadziałało.
"""
from __future__ import annotations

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
MARKI = ("zappi", "ohme", "wallbox", "hypervolt")


def _st(states, e):
    return (states.get(e) or {}).get("state") if e else None


def rodzaj(d: dict) -> str | None:
    """amp – limit prądu z 0 A (OCPP); marka – jedna z MARKI; None – tej ładowarki eManager nie ustawia."""
    from .drivers import can_write
    E, m = d.get("encje") or {}, d.get("marka")
    lim = E.get("limit_pradu") or ""
    if lim.endswith("_maximum_current"):                       # Zaptec, Zappi… podłączone dodatkowo przez OCPP: ta droga jest lokalna i dokładna
        return "amp"
    if m in TRYBY:
        return m if str(E.get("tryb") or "").startswith("select.") else None
    if m in ("wallbox", "hypervolt"):
        return m if str(E.get("sterowanie") or "").startswith("switch.") and lim.startswith("number.") else None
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
    a = ((states.get((d.get("encje") or {}).get("limit_pradu")) or {}).get("attributes") or {}).get("max")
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
    sw, lim = str(_st(states, E.get("sterowanie")) or "").lower(), _num(_st(states, E.get("limit_pradu")))
    if sw not in ("on", "off") or lim is None:
        return None
    if r == "hypervolt":                                       # switch mówi „ładuje”, a nie „wolno ładować” – rozstrzyga gotowość
        g = str(_st(states, E.get("stan")) or "").lower()
        return 0.0 if "stopped" in g or (not g and sw == "off") else lim
    return lim if sw == "on" else 0.0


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
    if amp < MIN_A:
        return [("switch", "turn_off", {"entity_id": E["sterowanie"]})] if teraz else []
    lim = _num(_st(states, E["limit_pradu"]))
    if lim is None or amp < lim or amp - lim >= KROK_A:        # w dół zawsze (bezpiecznik), w górę dopiero od 3 A
        if lim is None or round(lim) != round(amp):
            out.append(("number", "set_value", {"entity_id": E["limit_pradu"], "value": int(amp)}))
    if not teraz:
        out.append(("switch", "turn_on", {"entity_id": E["sterowanie"]}))
    return out


def zapamietaj(d: dict, states: dict) -> dict:
    """Stan sprzed pierwszego polecenia – do oddania po wyłączeniu sterowania."""
    E, r = d.get("encje") or {}, rodzaj(d)
    if r in TRYBY:
        return {"tryb": _st(states, E["tryb"])}
    return {"limit_pradu": _num(_st(states, E["limit_pradu"]))}


def wolno_wyslac(ev: dict, kom: list, now: datetime, prosba: bool, obniza: bool = False) -> str | None:
    """None = wyślij; inaczej powód, dla którego czekamy. ev: stan z ev.json (pole „marka”)."""
    M = ev.get("marka") or {}
    ago = lambda k: (now - datetime.fromisoformat(M[k])).total_seconds() if M.get(k) else 1e9          # noqa: E731
    if M.get("dzien") == now.strftime("%Y-%m-%d") and M.get("ile", 0) >= NA_DZIEN and not obniza:           # wstrzymać i obniżyć prąd wolno zawsze (bezpiecznik)
        return "limit"
    if M.get("kom") == kom and ago("t") < (POWTORZ_S if M.get("razy", 0) < PROBY else PRZERWA_S):
        return "czeka_na_stan"
    wlacza = kom[-1][1] == "turn_on" or kom[-1][1] == "select_option" and str(kom[-1][2]["option"]).lower() not in ("stopped", "paused")
    if wlacza and not prosba and M.get("stop") and ago("stop") < WLACZ_S:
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
    if b.get("limit_pradu") and _num(_st(states, E.get("limit_pradu"))) != b["limit_pradu"]:
        out.append(("number", "set_value", {"entity_id": E["limit_pradu"], "value": int(b["limit_pradu"])}))
    if "limit_pradu" in b and prad(d, states) == 0:
        out.append(("switch", "turn_on", {"entity_id": E["sterowanie"]}))
    return out


def opis(d: dict, kom: list, states: dict) -> list[dict]:
    """Ślad do zakładki „Zmiany”."""
    n = {"select": ("Ładowarka – tryb", "Charger – mode"), "number": ("Ładowarka – limit prądu", "Charger – current limit"), "switch": ("Ładowarka – ładowanie", "Charger – charging")}
    out = []
    for dom, svc, x in kom:
        e, s = x["entity_id"], _st(states, x["entity_id"])
        out.append({"rola": "ev_limit", "co": {"pl": n[dom][0], "en": n[dom][1]}, "encja": e, "bylo": _num(s) if dom == "number" else s,
                    "ustaw": float(x["value"]) if dom == "number" else x.get("option") or svc.replace("turn_", "")})
    return out
