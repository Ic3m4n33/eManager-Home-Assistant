"""Przegląd ogrzewania domu – tylko odczyt.

Wiser (integracja Marketplace msp1974): każdy pokój to encja ``climate.wiser_*`` z temperaturą bieżącą,
celem i akcją (``hvac_action``: heating/idle). Ciepła woda jest osobną encją. Ogólne zapotrzebowanie
bierzemy z czujnika Wisera, jeśli jest, a jak nie – liczymy z udziału pokoi wołających o ciepło.

eManager NIE steruje ogrzewaniem: przy ogrzewaniu olejowym nie oszczędza to prądu. To jedynie podgląd,
żeby widzieć stan domu obok reszty energii.
"""
from __future__ import annotations


def _num(v):
    try:
        return round(float(v), 1)
    except (TypeError, ValueError):
        return None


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


def _is_wiser_climate(eid: str) -> bool:
    from .drivers import _origin              # integracja z rejestru HA – działa też po zmianie nazwy pokoju
    return eid.startswith("climate.") and ("wiser" in eid.lower() or "wiser" in _origin(eid))


def _is_hot_water(eid: str, attrs: dict) -> bool:
    hay = (eid + " " + (attrs.get("friendly_name") or "")).lower()
    return "wiser" in hay and any(w in hay for w in ("hotwater", "hot_water", "hot water", "dhw", "ciepla", "ciepła"))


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
    if state in ("on", "heat", "heating", "auto"):
        return True
    if state in ("off", "idle"):
        return False
    return None


def _zapotrzebowanie_czujnik(states: dict):
    """Czujnik ogólnego zapotrzebowania Wisera (sensor.* z „wiser” i „demand”/„heating”), w %."""
    for eid, st in states.items():
        low = eid.lower()
        if low.startswith("sensor.") and "wiser" in low and ("demand" in low or "heating" in low):
            v = _num(st.get("state"))
            if v is not None and 0 <= v <= 100:
                return round(v)
    return None


def overview(states: dict | None, devices: list | None) -> dict | None:
    """Przegląd ogrzewania, gdy skonfigurowano urządzenie kategorii „ogrzewanie”. Inaczej None.

    devices: lista urządzeń dodatkowych (każde ma „kategoria” i „marka”).
    """
    dev = next((d for d in (devices or []) if d.get("kategoria") == "ogrzewanie"), None)
    if dev is None:
        return None
    rooms, hw = [], None
    for eid, st in (states or {}).items():
        a = st.get("attributes") or {}
        if _is_hot_water(eid, a):
            hw = {"nazwa": _nazwa(eid, a), "wlaczona": _hot_water_on(st, a),
                  "temp": _num(a.get("current_temperature")), "cel": _num(a.get("temperature"))}
        elif _is_wiser_climate(eid):
            temp, cel = _num(a.get("current_temperature")), _num(a.get("temperature"))
            rooms.append({"nazwa": _nazwa(eid, a), "temp": temp, "cel": cel,
                          "grzeje": _grzeje((a.get("hvac_action") or "").lower(), temp, cel),
                          "tryb": st.get("state")})
    rooms.sort(key=lambda r: r["nazwa"].lower())
    grzeje_n = sum(1 for r in rooms if r["grzeje"])
    demand = _zapotrzebowanie_czujnik(states or {})
    if demand is None and rooms:
        demand = round(100 * grzeje_n / len(rooms))
    temps = [r["temp"] for r in rooms if r["temp"] is not None]
    return {"marka": dev.get("marka"), "pokoje": rooms, "pokoi": len(rooms), "grzeje": grzeje_n,
            "zapotrzebowanie": demand, "ciepla_woda": hw,
            "srednia_temp": round(sum(temps) / len(temps), 1) if temps else None}
