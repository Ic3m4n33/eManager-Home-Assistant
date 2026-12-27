"""Przegląd ogrzewania domu – tylko odczyt.

Pokoje i ciepłą wodę użytkownik wybiera w Urządzeniach – eManager niczego nie dobiera sam. Pokój to encja
``climate.*`` (np. Drayton Wiser) z temperaturą bieżącą, celem i akcją (``hvac_action``: heating/idle).
Zapotrzebowanie to udział pokoi wołających o ciepło.

eManager NIE steruje ogrzewaniem: przy ogrzewaniu olejowym nie oszczędza to prądu. To jedynie podgląd,
żeby widzieć stan domu obok reszty energii.
"""
from __future__ import annotations

from .data import _num as _liczba


def _num(v):
    v = _liczba(v)
    return None if v is None else round(v, 1)


def _nazwa(eid: str, attrs: dict) -> str:
    """Nazwa pokoju: friendly_name bez przedrostka „Wiser”, inaczej z entity_id."""
    name = (attrs.get("friendly_name") or "").strip()
    if name:
        low = name.lower()
        for pre in ("drayton wiser ", "wiser ", "drayton "):
            if low.startswith(pre):
                return name[len(pre):].strip() or name
        return name
    tail = eid.split(".", 1)[-1]
    for pre in ("wiser_", "wiser-"):
        if tail.startswith(pre):
            tail = tail[len(pre):]
            break
    return tail.replace("_", " ").strip().title() or eid


def _grzeje(action: str, temp, cel) -> bool:
    if action:
        return action == "heating"
    if temp is not None and cel is not None:
        return temp < cel - 0.1                 # brak hvac_action – przybliżamy z temperatury
    return False


def _hot_water_on(st: dict, attrs: dict):
    action = (attrs.get("hvac_action") or "").lower()
    if action:
        return action in ("heating", "on")
    state = (st.get("state") or "").lower()
    if state in ("on", "heat", "heating"):
        return True
    if state in ("off", "idle"):
        return False
    return None


def overview(states: dict | None, devices: list | None) -> dict | None:
    """Przegląd ogrzewania: WYŁĄCZNIE encje wybrane w Urządzeniach → Ogrzewanie domu. Nic nie wybrano → None.

    devices: lista urządzeń dodatkowych (każde ma „kategoria”, „marka” i „encje”).
    """
    dev = next((d for d in (devices or []) if d.get("kategoria") == "ogrzewanie" and any((d.get("encje") or {}).values())), None)
    if dev is None:
        return None
    states, picked = states or {}, dev["encje"]
    rooms, hw = [], None
    for eid in dict.fromkeys(e for r, e in picked.items() if r.startswith("pokoj_") and e):     # każda encja raz
        st = states.get(eid)
        if st is None:
            continue
        a = st.get("attributes") or {}
        temp, cel = _num(a.get("current_temperature")), _num(a.get("temperature"))
        rooms.append({"nazwa": _nazwa(eid, a), "temp": temp, "cel": cel,
                      "grzeje": _grzeje((a.get("hvac_action") or "").lower(), temp, cel),
                      "tryb": st.get("state")})
    eid = picked.get("ciepla_woda_stan")
    if eid and eid in states:
        st, a = states[eid], states[eid].get("attributes") or {}
        hw = {"nazwa": _nazwa(eid, a), "wlaczona": _hot_water_on(st, a),
              "temp": _num(a.get("current_temperature")), "cel": _num(a.get("temperature"))}
    rooms.sort(key=lambda r: r["nazwa"].lower())
    grzeje_n = sum(1 for r in rooms if r["grzeje"])
    temps = [r["temp"] for r in rooms if r["temp"] is not None]
    return {"marka": dev.get("marka"), "pokoje": rooms, "pokoi": len(rooms), "grzeje": grzeje_n,
            "zapotrzebowanie": round(100 * grzeje_n / len(rooms)) if rooms else None, "ciepla_woda": hw,
            "srednia_temp": round(sum(temps) / len(temps), 1) if temps else None}
