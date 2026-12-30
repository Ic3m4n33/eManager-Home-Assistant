"""Sterowanie pompami z katalogu (pompy.py): jedna, wspólna logika dla wszystkich marek poza Panasonikiem.

Integracje dają trzy rodzaje nastaw: temperatura w domu, temperatura wody w ogrzewaniu i przesunięcie krzywej grzania,
a do tego temperatura ciepłej wody. Rodzaj wynika z szablonu integracji albo z zakresu, jaki sama podaje. Gdy nie wiadomo
na pewno, co znaczy dana liczba, niczego nie zmieniamy i mówimy dlaczego. Bezpieczniki (najniższa temperatura, mróz,
liczba zmian, przywracanie) są w pompa_ster.py, wspólne z Panasonikiem.
"""
from __future__ import annotations

import math

from . import pompy
from .pompa_ster import HM_EASE as EASE, HM_FLOW_TOP as FLOW_TOP, HM_STORE as STORE, HOUSE, ROOM_OVER, TANK, WATER, WHY, _b, Pompa, reading
from .data import _num

SPAN = {"krzywa": (-20, 20), "woda": (20, 60), "pokoj": (7, 30)}
NOT_HEATING = {"off", "cool", "dry", "fan_only"}
FORCED = {"high_demand", "performance", "electric", "force", "boost", "cylinder boost", "cylinder_boost"}    # pompa ma teraz zagrzać wodę za wszelką cenę
MIN_DIFF = 0.5                      # mniejszej zmiany pompa i tak by nie poczuła


def attrs(x: Pompa, key: str) -> dict:
    return (x.states.get(x.ids.get(key)) or {}).get("attributes") or {}


def _bounds(x: Pompa, key: str, lo: float, hi: float) -> tuple[float, float]:
    """Zakres, który podaje sama integracja, zawężony do rozsądnego."""
    a = attrs(x, key)
    low, high = (_num(a.get(k)) if a.get(k) is not None else _num(a.get(k2)) for k, k2 in (("min", "min_temp"), ("max", "max_temp")))
    return max(lo, lo if low is None else low), min(hi, hi if high is None else high)


def _step(x: Pompa, key: str) -> float:
    s = _num(attrs(x, key).get("target_temp_step") or attrs(x, key).get("step"))
    return 1.0 if s is None or s <= 0 or s >= 1 else 0.5


def _kind(x: Pompa, key: str) -> str | None:
    """Rodzaj nastawy po zakresie: 16–30 to pokój, 25–65 to woda w ogrzewaniu, −10…+10 to przesunięcie krzywej."""
    a = attrs(x, key)
    lo, hi = (_num(a.get(k)) if a.get(k) is not None else _num(a.get(k2)) for k, k2 in (("min", "min_temp"), ("max", "max_temp")))
    if lo is None or hi is None:
        return None
    if lo < 0 and hi <= 40:
        return "krzywa"
    if lo >= 4 and hi <= 35:
        return "pokoj"
    return "woda" if lo >= 15 and hi > 35 else None


def _allowed(x: Pompa, cond) -> tuple[bool, str | None]:
    """Czy nastawa ma teraz znaczenie → (tak/nie, powód)."""
    for key, attr, ok, why in cond if isinstance(cond, list) else [cond] if cond else []:
        if key not in x.ids:
            if None in ok:
                continue
            return False, why or "odczyt"
        v = attrs(x, key).get(attr) if attr else x.v(key)
        if v is None:
            if attr and "" in ok:
                continue
            return False, "odczyt"
        if str(v).lower() not in {str(o).lower() for o in ok if o is not None}:
            return False, why
    return True, None


def zones(x: Pompa) -> tuple[list[tuple], str | None]:
    """Nastawy ogrzewania, które teraz działają: ([(klucz, rodzaj, wartość, min, max)], powód, gdy nie ma żadnej)."""
    kat, out, whys = x.profile["kat"], [], []
    for key, kind, cond in kat["strefy"]:
        if key not in x.ids:
            continue
        ok, why = _allowed(x, cond)
        if ok:
            why = "odczyt"
            if x.ids[key].startswith("climate."):
                a = attrs(x, key)
                if str(x.v(key)).lower() in NOT_HEATING or str(a.get("hvac_action")).lower() == "cooling":
                    whys.append("nie_grzeje")
                    continue
                if a.get("supported_features") is not None and not int(_num(a["supported_features"]) or 0) & 1:
                    whys.append("krzywa_sama")               # termostat bez temperatury zadanej: o wszystkim decyduje pompa
                    continue
            found = _kind(x, key)
            k = found if kind == "zakres" else "woda" if kind == "tylko_woda" else kind
            if kind == "tylko_woda" and found != "woda":
                whys.append("nie_mowi" if found is None else "pokoj_zablokowany")
                continue
            cur = x.nast(key)
            if k is None:
                why = "nie_mowi"
            elif cur is not None:
                lo, hi = _bounds(x, key, *SPAN[k])
                if lo <= cur <= hi:
                    out.append((key, k, cur, lo, hi))
                    if kat.get("jedna"):
                        break
                    continue
        if why:
            whys.append(why)
    return out, None if out else whys[0] if whys else kat["nie"].get("dom", "brak_nastaw")


def _round(v: float, step: float, up: bool) -> float:
    return (math.ceil if up else math.floor)(round(v / step, 6)) * step


def _veto(x: Pompa, key: str) -> bool:
    """Vaillant z harmonogramem: temperaturę zmieniamy „na chwilę” (Quick Veto), harmonogram zostaje nietknięty."""
    return bool(x.profile["kat"].get("weto")) and str(x.v(key)).lower() == "auto"


def house(x: Pompa, intent: str):
    if "cool" in str(x.role("co_grzeje") or "").lower():
        return "nie_grzeje"
    got, why = zones(x)
    if not got:
        return why
    rows, k = [], x.profile["kat"].get("krok")
    for key, kind, cur, lo, hi in got:
        st = _step(x, key)
        if intent == "oszczedzaj":
            new = max(lo, cur - (k if k and kind == "krzywa" else EASE[kind]), _round(x.s["min_pokoj"], st, True) if kind == "pokoj" else lo)
            ok = new <= cur - MIN_DIFF
        else:
            top = {"woda": FLOW_TOP, "pokoj": _round(x.s["min_pokoj"] + ROOM_OVER, st, False)}.get(kind, hi)
            new = min(hi, cur + STORE[kind], top)
            ok = new >= cur + MIN_DIFF
        if ok:
            rows.append(x.row(key, new, "dom", HOUSE[kind]) | ({"weto": True} if _veto(x, key) else {}))
    return rows or "zakres"


def water_state(x: Pompa) -> str | None:
    """Czy temperatura ciepłej wody ma teraz znaczenie → powód, dla którego nie, albo None."""
    kat = x.profile["kat"]
    if "woda" not in x.ids:
        return kat["nie"].get("woda", "brak_nastaw")
    if x.v("wymus_wode") == "on" or x.v("dezynfekcja") == "on" or re_legio(x.role("co_grzeje")):
        return "woda_musi"
    boiler = x.ids["woda"].startswith("water_heater.")
    mode = str(x.v("trybwody") if "trybwody" in x.ids else x.v("woda") if boiler else "").lower()
    if boiler or "trybwody" in x.ids:
        if mode in ("", "none"):
            return "odczyt"
        if mode == "off":
            return "bez_wody"
        if mode in FORCED:
            return "woda_musi"
        if kat.get("woda_tylko") and mode not in kat["woda_tylko"]:
            return "woda_tryb"
    f = attrs(x, "woda").get("supported_features")
    if boiler and f is not None and not int(_num(f) or 0) & 1:
        return "woda_tryb"
    return "odczyt" if x.nast("woda") is None else None


def re_legio(v) -> bool:
    return "legionella" in str(v or "").lower() or "disinfect" in str(v or "").lower()


def water(x: Pompa, intent: str):
    if why := water_state(x):
        return why
    cur, (lo, hi) = x.nast("woda"), _bounds(x, "woda", 40, 75)
    new = max(lo, math.ceil(x.s["min_woda"])) if intent == "oszczedzaj" else min(hi, cur + 5, WATER[1])      # wyżej grzeje już grzałka
    return [x.row("woda", new, "woda", TANK)] if (new <= cur - MIN_DIFF if intent == "oszczedzaj" else new >= cur + MIN_DIFF) else "zakres"


def manual(x: Pompa) -> list[dict]:
    got, out = zones(x)[0], []
    for key, kind, cur, lo, hi in got:
        out.append({"klucz": key, "rodzaj": kind, "strefa": key[-1] if len(got) > 1 else None, "min": lo, "max": hi, "teraz": cur, "co": HOUSE[kind],
                    "krok": _step(x, key) if kind == "pokoj" else 1} | ({"weto": True} if _veto(x, key) else {}))
    if water_state(x) is None:
        lo, hi = _bounds(x, "woda", 40, 65)
        out.append({"klucz": "woda", "rodzaj": "zbiornik", "min": lo, "max": hi, "teraz": x.nast("woda"), "co": TANK, "krok": 1})
    return out


def profile(name: str, ents: dict) -> dict:
    """Szablon z katalogu + encje znalezione dla TEJ pompy → profil w tej samej postaci, co Panasonic."""
    kat = pompy.INTEGRACJE[name]
    ids = {k: i for k, w in kat["encje"].items() if (i := pompy.znajdz(kat, ents, [w]))}
    return {"kat": kat, "nazwa": kat["nazwa"], "integracja": kat["integracja"], "gotowe": ids,
            "potrzebne": tuple(k for k, _, _ in kat["strefy"]) + ("woda",), "dom": house, "woda": water, "grzalka_od": lambda x: None, "recznie": manual}


# ---- co dokładnie eManager robi z TĄ pompą: te same zdania w Ustawieniach i w widoku pompy ----
def _parts(x: Pompa) -> tuple[list[str], str | None, bool, str | None]:
    """Rodzaje nastaw ogrzewania, które ta pompa ma, i powody, dla których części nie ruszamy."""
    got, why = zones(x)
    kinds = list(dict.fromkeys(k for _, k, *_ in got))
    w = water_state(x)
    return kinds, why, w is None or w in ("woda_musi", "odczyt"), w


def opis(x: Pompa) -> dict:
    """{"d": co robi, "n": czego nie robi} dla trybu Inteligentnego – z liczbami tej pompy, nie ogólnie."""
    kinds, why, can_water, wwhy = _parts(x)
    ease = {k: (x.profile["kat"].get("krok") or EASE[k]) if k == "krzywa" else EASE[k] for k in EASE}
    veto = any(_veto(x, key) for key, *_ in zones(x)[0])
    d, n = {}, {}
    for lg in ("pl", "en"):
        pl = lg == "pl"
        name = {"krzywa": ("krzywą grzania", "the heating curve"), "woda": ("wodę w ogrzewaniu", "the heating water"), "pokoj": ("temperaturę w domu", "the house temperature")}
        less = [f"{name[k][0]} o {ease[k]}°C" if pl else f"{name[k][1]} by {ease[k]}°C" for k in kinds]
        more = [f"{name[k][0]} o {STORE[k]}°C" if pl else f"{name[k][1]} by {STORE[k]}°C" for k in kinds]
        if can_water:
            less.append("ciepłą wodę do najniższej temperatury z „Ustaw szczegóły”" if pl else "hot water to the lowest temperature from Set the details")
            more.append("ciepłą wodę o 5°C" if pl else "hot water by 5°C")
        et = " i " if pl else " and "
        d[lg] = (f"Przesuwa pracę pompy na tańsze godziny. Gdy prąd jest drogi albo bateria go sprzedaje, obniża {et.join(less)}. "
                 f"Gdy prąd jest wyraźnie tańszy niż zaraz potem, robi zapas ciepła i podnosi {et.join(more)}. "
                 "Jedna zmiana trwa najwyżej 3 godziny, potem wracają Twoje ustawienia. Godziny widać w zakładce Plan." if pl else
                 f"Moves the pump's work to cheaper hours. When power is dear or the battery is selling it, it lowers {et.join(less)}. "
                 f"When power is much cheaper than right after, it stores heat and raises {et.join(more)}. "
                 "One change lasts 3 hours at most, then your settings come back. The hours are on the Plan tab.") if less else \
            ("Teraz nie ma w tej pompie nic do zmiany, więc pracuje według własnych ustawień." if pl else "There's nothing to change in this pump now, so it follows its own settings.")
        if veto and less:
            d[lg] += (" Harmonogramu w myVAILLANT nie zmienia: używa chwilowej zmiany temperatury (Quick Veto), która sama wygasa po 3 godzinach." if pl else
                      " It doesn't change your myVAILLANT schedule: it uses a temporary temperature (Quick Veto) that ends by itself after 3 hours.")
        t = "Nie wyłącza pompy i nie zmienia jej trybu pracy. " if pl else "It never switches the pump off or changes its operating mode. "
        if not kinds:
            t += f"Nie rusza teraz ogrzewania domu: {WHY[why][lg]}. " if pl else f"It leaves house heating alone now: {WHY[why][lg]}. "
        else:
            t += "Nie obniża ogrzewania na mrozie ani gdy w domu jest już blisko najniższej temperatury. Robiąc zapas, nie grzeje domu więcej niż 3°C ponad najniższą temperaturę. " if pl else \
                "It doesn't lower the heating in frost or when the house is already close to its lowest temperature. When storing heat it never takes the house more than 3°C above its lowest temperature. "
        if not can_water:
            t += f"Nie rusza teraz ciepłej wody: {WHY[wwhy][lg]}. " if pl else f"It leaves hot water alone now: {WHY[wwhy][lg]}. "
        else:
            t += "Nie grzeje wody ponad 55°C. " if pl else "It never heats water above 55°C. "
        n[lg] = t + ("Nie rusza pompy, gdy zysk jest mniejszy niż 5 pensów na kWh, i nie robi więcej niż 4 zmian na dobę." if pl else
                     "It leaves the pump alone when the gain is under 5 pence per kWh, and makes no more than 4 changes a day.")
    return {"d": d, "n": n}


def braki(x: Pompa) -> dict | None:
    """Jedno zdanie pod sterowaniem: czego w tej pompie nie da się ustawiać z Home Assistanta. None = wszystko się da."""
    kinds, why, can_water, wwhy = _parts(x)
    if kinds and can_water:
        return None
    return _b(*(" ".join([f"{a}: {WHY[why][lg]}." if not kinds else "", f"{b}: {WHY[wwhy][lg]}." if not can_water else ""]).strip()
                for lg, a, b in (("pl", "Ogrzewanie domu tylko czytam", "Ciepłą wodę tylko czytam"), ("en", "House heating is read only", "Hot water is read only"))))
