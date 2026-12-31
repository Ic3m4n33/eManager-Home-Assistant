"""Sterowanie pompą ciepła przez jej integrację w Home Assistant – krok strażnika co minutę.

Plan domu mówi tylko, CZEGO chce („zamiar”): normalnie / oszczedzaj (pompa ma brać mniej, np. gdy bateria sprzedaje prąd)
/ magazynuj (tani albo darmowy prąd: zrób zapas ciepła). JAK to zrobić, wie wyłącznie ten plik, z profilu integracji.

Szablon integracji jest stały: użytkownik może zmienić nazwę encji, ale nie jej klucz (unique_id). Dlatego encje do
sterowania znajdujemy same, po tych kluczach, w tej samej instalacji pompy, z której są odczyty – nie trzeba ich wybierać.
Panasonic ma własny profil (PROFILES), pozostałe marki – szablony z katalogu pompy.py i wspólną logikę z pompa_kat.py.
Bezpieczniki poniżej są wspólne dla wszystkich.

Tryby (wybiera użytkownik): komfort – pompa robi swoje, eManager nic nie zmienia; inteligentny – słucha planu;
reczny – ustawia ją tylko użytkownik, przyciskami w widoku pompy.

Czego nie robimy NIGDY: nie wyłączamy pompy i nie zmieniamy jej trybu pracy. Zmieniamy tylko temperatury zadane, a potem
wpisujemy z powrotem poprzednie (stan jest na dysku, więc restart dodatku ich nie gubi). Reszta zasad:
  • dom nie schodzi poniżej najniższej temperatury, a zbiornik poniżej najniższej temperatury wody – wtedy wracamy od razu;
    bez czujnika w domu nie umiemy tego dopilnować, więc ogrzewania nie ruszamy,
  • na mrozie ogrzewania nie ruszamy: nadrabianie uruchomiłoby grzałkę elektryczną w pompie,
  • mało zapisów (pamięć pompy): najwyżej MAX_STARTS zmian na dobę, przerwa REST_MIN, najwyżej MAX_H godzin,
  • odszranianie, wymuszone grzanie wody i dezynfekcja zbiornika mają pierwszeństwo,
  • ustawienie zmienione w tym czasie przez kogoś innego zostaje takie, jak jest.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

from .data import _num
from .flow import PUMP_ON_W, pump_doing, temperature, watts

MODES = ("komfort", "inteligentny", "reczny")
INTENTS = ("normalnie", "oszczedzaj", "magazynuj")
ROOM, WATER = (15.0, 23.0), (40.0, 55.0)      # dozwolone najniższe temperatury: dom, woda
ROOM_DEF, WATER_DEF = 19.0, 42.0
ROOM_OVER = 3.0          # magazynowanie: dom najwyżej o tyle cieplejszy niż najniższa temperatura
MARGIN = 0.3             # oszczędzać zaczynamy, gdy dom jest co najmniej o tyle cieplejszy niż najniższa temperatura
FROST = 2.0              # tyle stopni powyżej progu grzałki elektrycznej ogrzewania już nie ruszamy
COLD = -7.0              # …a gdy grzałka jest zablokowana albo jej progu nie znamy – poniżej tej temperatury na dworze
MAX_H = 3                # najdłużej tyle godzin bez przerwy
REST_MIN = 30            # przerwa między zmianami
MAX_STARTS = 4           # tyle razy na dobę
SEEN_MIN = 5             # po tylu minutach pompa musi pokazać nową wartość; potem ponawiamy
TRIES = 3                # tyle prób zapisu jednej wartości
RETRY_MIN = 30           # nieudane przywracanie ponawiamy co tyle minut, aż się uda
WATT_MIN = 10            # po tylu minutach wiadomo, o ile mniej bierze
KEEP = 20                # ile ostatnich zmierzonych spadków mocy pamiętamy


def _b(pl: str, en: str) -> dict:
    return {"pl": pl, "en": en}


TANK = _b("Pompa – ciepła woda", "Heat pump – hot water")
HOUSE = {"krzywa": _b("Pompa – przesunięcie krzywej grzania", "Heat pump – heating curve shift"),
         "woda": _b("Pompa – temperatura wody w ogrzewaniu", "Heat pump – heating water temperature"),
         "pokoj": _b("Pompa – temperatura w domu", "Heat pump – house temperature")}
WHY = {
    "komfort": _b("Pompa pracuje sama, eManager nic w niej nie zmienia.", "The pump runs by itself, eManager changes nothing."),
    "reczny": _b("Pompę ustawiasz Ty, eManager sam nic w niej nie zmienia.", "You set the pump, eManager changes nothing by itself."),
    "doradca": _b("Tryb Monitor: eManager niczego nie zmienia. Włącz Próbę albo Sterowanie w Ustawieniach.",
                  "Monitor mode: eManager changes nothing. Switch on Trial or Control in Settings."),
    "profil": _b("eManager tylko czyta tę pompę, niczego w niej nie zmienia. Steruje wtedy, gdy odczyty pochodzą z integracji, której ustawienia zna; ich lista jest przy marce w Ustawienia → Urządzenia.",
                 "eManager only reads this pump and changes nothing in it. It can control a pump whose readings come from an integration it knows; the list is next to the brand in Settings → Devices."),
    "encje": _b("Nie widzę w Home Assistant encji do ustawiania tej pompy. Sprawdź, czy integracja działa i czy encje nie są wyłączone.",
                "I can't see the entities that set this pump in Home Assistant. Check that the integration works and the entities aren't disabled."),
    "nie_odpowiada": _b("Pompa nie podaje teraz swoich ustawień, więc niczego nie zmieniam.", "The pump isn't reporting its settings now, so I change nothing."),
    "wylaczona": _b("Pompa jest wyłączona.", "The pump is off."),
    "odszrania": _b("Pompa się odszrania, czekam aż skończy.", "The pump is defrosting, waiting until it's done."),
    "przerwa": _b("Dopiero co zmieniałem ustawienia pompy, robię przerwę.", "The pump's settings were changed a moment ago, taking a break."),
    "limit": _b("Dziś zmieniałem już ustawienia pompy tyle razy, ile wolno. Dalej pracuje normalnie.",
                "The pump's settings were changed as often as allowed today. It keeps running normally."),
    "uzytkownik": _b("Ktoś zmienił ustawienie pompy albo zrobił to jej harmonogram, więc zostawiam je do końca tej zmiany planu.", "Someone or the pump's own schedule changed its setting, so I leave it until this part of the plan ends."),
    "normalnie": _b("Pompa pracuje normalnie, nie ma teraz powodu nic zmieniać.", "The pump runs normally, there's no reason to change anything now."),
    "za_dlugo": _b("Wracam do poprzednich ustawień, bo oszczędzanie trwało już najdłużej, jak wolno.", "Back to the previous settings: easing lasted as long as allowed."),
    # dlaczego danej części (ogrzewanie / woda) teraz nie ruszamy
    "brak_czujnika": _b("bez czujnika temperatury w domu nie przyciszam ogrzewania", "without an indoor temperature sensor I don't ease the heating"),
    "zimno": _b("w domu jest już blisko najniższej temperatury", "the house is already close to its lowest temperature"),
    "cieplo": _b("w domu jest już wystarczająco ciepło", "the house is already warm enough"),
    "mroz": _b("na dworze jest za zimno, nadrabianie włączyłoby grzałkę elektryczną", "it's too cold outside, catching up would start the electric heater"),
    "termostat": _b("temperaturą rządzi zewnętrzny termostat", "an external thermostat controls the temperature"),
    "nie_grzeje": _b("ogrzewanie domu jest w pompie wyłączone", "house heating is switched off in the pump"),
    "zakres": _b("temperatura jest już na granicy", "the temperature is already at its limit"),
    "bez_wody": _b("pompa nie grzeje teraz wody", "the pump isn't set to heat water"),
    "woda_zimna": _b("woda jest już blisko najniższej temperatury", "the water is already close to its lowest temperature"),
    "woda_musi": _b("pompa właśnie wymusza grzanie wody", "the pump is forcing water heating now"),
    "glucha": _b("pompa nie przyjęła zmiany", "the pump didn't take the change"),
    "brak_zewn": _b("nie znam temperatury na dworze; wskaż jej czujnik w ustawieniach tej pompy", "the outdoor temperature is unknown; choose its sensor in this pump's settings"),
    # czego dana integracja nie pozwala bezpiecznie zmieniać
    "krzywa_sama": _b("pompa sama liczy temperaturę z krzywej grzania, a integracja nie pozwala jej przesunąć", "the pump works out the temperature from its heating curve and the integration can't shift it"),
    "nie_mowi": _b("integracja nie mówi, czy ta liczba oznacza pokój, czy wodę w grzejnikach, więc jej nie zmieniam", "the integration doesn't say whether this number means the room or the heating water, so I don't change it"),
    "pokoj_zablokowany": _b("integracja nie pozwala zapisać temperatury w domu", "the integration doesn't allow the house temperature to be written"),
    "brak_nastaw": _b("integracja nie podaje takiego ustawienia", "the integration has no such setting"),
    "stopnie": _b("temperatura wody zależy od poziomu komfortu wybranego w pompie, więc jej nie zmieniam", "the water temperature depends on the comfort level chosen in the pump, so I don't change it"),
    "wlasny_tryb": _b("włączona jest już chwilowa albo specjalna zmiana temperatury", "a temporary or special temperature is already on"),
    "woda_tryb": _b("w obecnym trybie ciepłej wody ta temperatura nie działa albo jej zmiana przestawiłaby tryb pompy", "in the current hot water mode this temperature has no effect, or changing it would switch the pump's mode"),
    "odczyt": _b("nie mam potrzebnego odczytu z pompy", "a reading needed from the pump is missing"),
}


def normal(x) -> dict:
    """Ustawienia z pliku albo z interfejsu → zawsze poprawne. Domyślnie „komfort”: eManager nic nie zmienia."""
    x = x if isinstance(x, dict) else {}
    lim = lambda k, r, d: d if (v := _num(x.get(k))) is None else min(max(round(v * 2) / 2, r[0]), r[1])   # noqa: E731
    return {"tryb": x.get("tryb") if x.get("tryb") in MODES else "komfort",
            "min_pokoj": lim("min_pokoj", ROOM, ROOM_DEF), "min_woda": lim("min_woda", WATER, WATER_DEF)}


# ---------------------------------------------------------------------------------------------------------------
# Encje pompy: po stałych kluczach integracji
# ---------------------------------------------------------------------------------------------------------------
def reading(states: dict, eid):
    """Nastawa z encji: termostat i zasobnik trzymają temperaturę zadaną w atrybucie, ich stan to tryb pracy."""
    st = states.get(eid) or {}
    v = (st.get("attributes") or {}).get("temperature") if str(eid or "").startswith(("climate.", "water_heater.")) and st.get("state") not in ("unavailable", "unknown") else st.get("state")
    return None if str(v).lower() in ("none", "", "unknown", "unavailable") else v


class Pompa:
    """Jedna pompa w tej minucie: jej encje (po kluczach profilu) i odczyty."""

    def __init__(self, d: dict, profile: dict, states: dict, reg: dict, s: dict):
        self.d, self.profile, self.states, self.s = d, profile, states, s
        self.ids = profile["gotowe"] if "gotowe" in profile else entities(d, profile, reg)

    def raw(self, eid):
        v = (self.states.get(eid) or {}).get("state")
        return None if str(v).lower() in ("none", "", "unknown", "unavailable") else v

    def v(self, key):
        return self.raw(self.ids.get(key))

    def n(self, key):
        return _num(self.v(key))

    def nast(self, key) -> float | None:
        return _num(reading(self.states, self.ids.get(key)))

    def temp(self, role) -> float | None:
        return temperature(self.states, (self.d.get("encje") or {}).get(role))

    def role(self, role):
        return self.raw((self.d.get("encje") or {}).get(role))

    def room(self) -> float | None:
        """Temperatura w domu z czujnika wybranego przez użytkownika (czujnik albo termostat)."""
        v = self.temp("temp_pokoju")
        return v if v is not None and 0 < v < 45 else None      # 0 = HeishaMon bez termostatu

    def outside(self) -> float | None:
        v = self.temp("temp_zewn_pompy")
        return v if v is not None and -40 < v < 50 else None

    def tank(self) -> float | None:
        v = self.temp("temperatura")
        return v if v is not None and 0 < v < 90 else None

    def row(self, key: str, value, part: str, co: dict) -> dict:
        return {"klucz": key, "encja": self.ids[key], "bylo": reading(self.states, self.ids[key]), "ustaw": value, "czesc": part, "co": co}


def entities(d: dict, profile: dict, reg: dict) -> dict:
    """{klucz profilu: encja}. Szukamy tylko we wpisie integracji, z którego pochodzą odczyty tej pompy (dom z dwiema
    pompami). Same nazwy encji niczego nie rozstrzygają: bez rejestru HA nie sterujemy."""
    mine = {e: x for e, x in reg.items() if x.get("platforma") == profile["integracja"]}
    entry = {mine[e].get("wpis") for e in (d.get("encje") or {}).values() if e in mine}
    entry = entry or {x.get("wpis") for x in mine.values()}      # odczyty z innego źródła, ale taka pompa jest w domu tylko jedna
    if len(entry) != 1:
        return {}
    wpis, out = next(iter(entry)), {}
    for key, (dom, uid) in profile["encje"].items():
        for e, x in mine.items():
            if x.get("wpis") == wpis and e.startswith(dom + ".") and str(x.get("uid") or "").lower() == f"{wpis}-{uid}".lower():
                out[key] = e
    return out


# ---------------------------------------------------------------------------------------------------------------
# Profil: Panasonic Aquarea przez HeishaMon (HACS: kamaradclimber/heishamon-homeassistant, definicje z grudnia 2026)
# ---------------------------------------------------------------------------------------------------------------
def _limits(x: Pompa, key: str, lo: float, hi: float) -> tuple[float, float]:
    a = (x.states.get(x.ids.get(key)) or {}).get("attributes") or {}
    return max(lo, lo if (m := _num(a.get("min"))) is None else m), min(hi, hi if (m := _num(a.get("max"))) is None else m)


def _hm_kind(x: Pompa, zone: str) -> tuple[str | None, str | None]:
    """Co znaczy „żądana temperatura” strefy (ta sama encja, trzy znaczenia): przesunięcie krzywej −5…+5, temperatura
    wody albo temperatura w pokoju. Rozstrzygają o tym dwa ustawienia pompy, nie sama liczba. → (rodzaj, powód)"""
    sensor, mode = x.v("czujnik" + zone), x.v("krzywa")
    if sensor == "External Thermostat":
        return None, "termostat"
    if sensor in ("Internal Thermostat", "Thermistor"):
        return "pokoj", None
    if sensor == "Water Temperature" and mode in ("compensation curve", "direct"):
        return "krzywa" if mode == "compensation curve" else "woda", None
    return None, "odczyt"


HM_RANGE = {"krzywa": (-5, 5), "woda": (20, 55), "pokoj": (10, 30)}
HM_EASE = {"krzywa": 3, "woda": 5, "pokoj": 1}
HM_STORE = {"krzywa": 2, "woda": 3, "pokoj": 1}
HM_FLOW_TOP = 40          # magazynowanie: wody w ogrzewaniu nie podnosimy powyżej tego (podłogówka)
HM_ZONES = {"Zone 1": ("1",), "Zone 2": ("2",), "Zones 1 + 2": ("1", "2")}


def _hm_zones(x: Pompa) -> list[tuple[str, str, float]]:
    """Czynne strefy: (nr, rodzaj, obecna wartość). Tylko te, których wartość pasuje do rodzaju."""
    out = []
    for z in HM_ZONES.get(x.v("strefy"), ("1",)):
        kind, _ = _hm_kind(x, z)
        cur = x.n("dom" + z)
        if kind and cur is not None and HM_RANGE[kind][0] <= cur <= HM_RANGE[kind][1]:
            out.append((z, kind, cur))
    return out


def _hm_house(x: Pompa, intent: str):
    if "heat" not in str(x.v("tryb") or x.role("tryb") or "").lower():
        return "nie_grzeje"
    zones, rows = _hm_zones(x), []
    if not zones:
        return _hm_kind(x, HM_ZONES.get(x.v("strefy"), ("1",))[0])[1] or "odczyt"
    for z, kind, cur in zones:
        lo, hi = _limits(x, "dom" + z, *HM_RANGE[kind])
        if intent == "oszczedzaj":
            new = max(lo, cur - HM_EASE[kind], math.ceil(x.s["min_pokoj"]) if kind == "pokoj" else lo)
            ok = new < cur
        else:
            new = min(hi, cur + HM_STORE[kind], {"woda": HM_FLOW_TOP, "pokoj": math.floor(x.s["min_pokoj"] + ROOM_OVER)}.get(kind, hi))
            ok = new > cur
        if ok:
            rows.append(x.row("dom" + z, new, "dom", HOUSE[kind]))
    return rows or "zakres"


def _hm_water(x: Pompa, intent: str):
    if "dhw" not in str(x.v("tryb") or x.role("tryb") or "").lower():
        return "bez_wody"
    if x.v("wymus_wode") == "on" or x.v("dezynfekcja") == "on":
        return "woda_musi"
    cur = x.n("woda")
    if cur is None:
        return "odczyt"
    lo, hi = _limits(x, "woda", 40, 75)
    new = max(lo, math.ceil(x.s["min_woda"])) if intent == "oszczedzaj" else min(hi, cur + 5, WATER[1])   # wyżej grzeje już grzałka
    return [x.row("woda", new, "woda", TANK)] if (new < cur if intent == "oszczedzaj" else new > cur) else "zakres"


def _hm_heater(x: Pompa) -> float | None:
    """Od jakiej temperatury na dworze wolno się włączyć grzałce elektrycznej. None = zablokowana albo nie wiemy."""
    return None if x.v("grzalka") == "blocked" else x.n("grzalka_od")


def _hm_manual(x: Pompa) -> list[dict]:
    """Co użytkownik może ustawić sam: [{klucz, rodzaj, min, max, teraz}]."""
    out = []
    for z, kind, cur in _hm_zones(x):
        lo, hi = _limits(x, "dom" + z, *HM_RANGE[kind])
        out.append({"klucz": "dom" + z, "rodzaj": kind, "strefa": z if x.v("strefy") == "Zones 1 + 2" else None, "min": lo, "max": hi, "teraz": cur, "co": HOUSE[kind]})
    if x.n("woda") is not None and "dhw" in str(x.v("tryb") or x.role("tryb") or "").lower():
        lo, hi = _limits(x, "woda", 40, 65)
        out.append({"klucz": "woda", "rodzaj": "zbiornik", "min": lo, "max": hi, "teraz": x.n("woda"), "co": TANK})
    if x.v("cisza") is not None:
        out.append({"klucz": "cisza", "rodzaj": "cisza", "opcje": ["Off", "1", "2", "3"], "teraz": x.v("cisza"), "co": _b("Pompa – cicha praca", "Heat pump – quiet mode")})
    return out


PROFILES = {
    "panasonic_heishamon": {
        "integracja": "aquarea",
        # klucz: (domena, stały koniec unique_id = numer polecenia / odczytu z listy HeishaMon)
        "encje": {"dom1": ("number", "SET5"), "dom2": ("number", "SET7"), "woda": ("number", "SET11"), "cisza": ("select", "SET3"),
                  "tryb": ("select", "SET9"), "strefy": ("select", "SET17"), "krzywa": ("sensor", "TOP76"), "czujnik1": ("sensor", "TOP112"),
                  "czujnik2": ("sensor", "TOP111"), "grzalka": ("select", "SET45"), "grzalka_od": ("number", "SET46"),
                  "wymus_wode": ("switch", "SET10"), "dezynfekcja": ("switch", "SET13"), "zasilanie": ("switch", "SET1")},
        "potrzebne": ("dom1", "woda"),           # bez żadnej z nich nie ma czym sterować
        "dom": _hm_house, "woda": _hm_water, "grzalka_od": _hm_heater, "recznie": _hm_manual,
    },
}


def profile_of(d: dict, reg: dict | None = None) -> dict | None:
    """Szablon sterowania tej pompy. Panasonic po marce, reszta po tym, z jakiej integracji naprawdę są jej odczyty."""
    if d.get("marka") in PROFILES:
        return PROFILES[d["marka"]]
    from . import drivers as DRV
    from . import pompa_kat as PK
    from . import pompy
    found = pompy.ktora(d, DRV.REG if reg is None else reg)
    p = PK.profile(*found) if found else None
    return p if p and any(k in p["gotowe"] for k in p["potrzebne"]) else None


def pump_device(devices: list[dict], reg: dict | None = None) -> dict | None:
    """Pierwsza pompa ciepła, której integrację umiemy ustawiać."""
    return next((d for d in devices if d.get("kategoria") == "pompa_ciepla" and profile_of(d, reg)), None)


def _pump(client, d: dict | None, states: dict, s: dict) -> Pompa | None:
    from . import sterowniki as SW
    reg = SW.registry(client) if d else {}
    p = profile_of(d, reg) if d else None
    return Pompa(d, p, states, reg, s) if p else None


# ---------------------------------------------------------------------------------------------------------------
# Zamiar planu
# ---------------------------------------------------------------------------------------------------------------
def zamiar(store, now: datetime) -> dict:
    """Czego plan domu chce teraz od pompy. Najpierw sprzedaż z baterii (każdy wat, którego pompa nie weźmie, idzie do sieci),
    potem godziny wybrane w planie (pompaplan.py). Rozpoczęta zmiana trwa do swojej godziny: nowe przeliczenie co pół godziny
    nie ma jej przerywać i zaczynać od nowa."""
    from . import pompaplan as PP
    from . import sprzedaz as SP
    snap = store.snapshot()
    from . import wezwania as WZ
    if SP.holding(store, now):
        if not WZ.cisza(store, now) and ((snap or {}).get("pompa_plan") or {}).get("sprzedaz_oplaca") is False:
            return {"zamiar": "normalnie", "do": None, "powod": _b("nadrobienie ciepła kosztowałoby więcej, niż da sprzedaż", "making up the heat would cost more than the sale pays")}
        T = store.sale_copy().get("trwa") or {}
        if WZ.cisza(store, now):
            return {"zamiar": "oszczedzaj", "do": store.sale_copy()["axle"]["do"], "powod": _b("trwa płatne wezwanie sieci (Axle)", "a paid grid event is on (Axle)")}
        return {"zamiar": "oszczedzaj", "do": T.get("do"), "powod": _b("bateria sprzedaje teraz prąd", "the battery is selling power now")}
    T = store.pump_copy().get("trwa") or {}
    if T.get("plan_do") and T.get("zamiar") in INTENTS and (t := _t(T["plan_do"])) and now.replace(tzinfo=None) < t:
        return {"zamiar": T["zamiar"], "do": T["plan_do"], "plan_do": T["plan_do"], "powod": T["powod"]}
    b = PP.teraz(snap, now)
    if b:
        g = b["do"][11:]
        why = _b(f"do {g} prąd jest droższy niż zaraz potem", f"power costs more until {g} than right after") if b["zamiar"] == "oszczedzaj" else \
            _b(f"do {g} prąd jest wyraźnie tańszy niż zaraz potem", f"power is much cheaper until {g} than right after")
        return {"zamiar": b["zamiar"], "do": b["do"], "plan_do": b["do"], "powod": why}
    return {"zamiar": "normalnie", "do": None, "powod": _b("nic nie jest teraz potrzebne", "nothing is needed now")}


# ---------------------------------------------------------------------------------------------------------------
# Krok strażnika
# ---------------------------------------------------------------------------------------------------------------
def _t(s) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s))
    except (TypeError, ValueError):
        return None


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%S")


def _mins(now: datetime, s) -> float:
    t = _t(s)
    return 1e9 if t is None or t > now + timedelta(minutes=5) else (now - t).total_seconds() / 60     # cofnięty zegar nie blokuje


def _same(a, b) -> bool:
    x, y = _num(a), _num(b)
    return abs(x - y) < 0.5 if x is not None and y is not None else str(a) == str(b)


def _fmt(v, key: str = "") -> str:
    n = _num(v)
    return "?" if v is None else str(v) if n is None or key == "cisza" else f"{n:g}°C".replace("-", "−")


def _call(dom: str, r: dict) -> tuple[str, str, dict]:
    """Wiersz → akcja Home Assistanta. Tylko temperatura albo opcja: nigdy tryb pracy ani wyłączenie."""
    e = {"entity_id": r["encja"]}
    if r.get("weto"):                                         # Vaillant: zmiana na chwilę, harmonogram zostaje
        return ("mypyllant", "cancel_quick_veto", e) if r.get("koniec") else ("mypyllant", "set_quick_veto", {**e, "temperature": float(r["ustaw"]), "duration_hours": MAX_H})
    if dom == "select":
        return dom, "select_option", {**e, "option": str(r["ustaw"])}
    v = float(_num(r["ustaw"]))
    v = int(v) if v.is_integer() else v                       # 20,5 wraca jako 20,5
    return (dom, "set_value", {**e, "value": v}) if dom == "number" else (dom, "set_temperature", {**e, "temperature": v})


def _write(client, store, rows: list[dict], now: datetime, why: dict, manual: bool = False) -> list[dict]:
    """Wyślij wiersze [{encja, bylo, ustaw, co}] do pompy i dopisz do dziennika zmian. → wiersze, które przyjął Home Assistant."""
    from .ev import _entry
    recs = []
    for r in rows:
        rec = {"rola": "pompa_" + r["klucz"], "co": r["co"], "encja": r["encja"], "bylo": r["bylo"], "ustaw": r["ustaw"]}
        dom = r["encja"].split(".", 1)[0]
        try:
            client.pump_call(*_call(dom, r), confirmed=True)
            rec["stan"] = "wyslane"
        except Exception as ex:  # noqa: BLE001
            rec.update(stan="blad", blad=str(ex)[:200])
        recs.append(rec)
    e = _entry("przycisk" if manual else "auto", recs, now, dev="pompa")
    if manual:
        e["reczne"] = True
    e["wynik"] = "blad" if any(r["stan"] == "blad" for r in recs) else "ok"
    e["opis"] = {lg: why[lg] + ": " + "; ".join(f"{r['co'][lg]}: {_fmt(r['bylo'], r['rola'][6:])} → {_fmt(r['ustaw'], r['rola'][6:])}" for r in recs) for lg in ("pl", "en")}
    store.add_write(e)
    ok = {r["encja"] for r in recs if r["stan"] == "wyslane"}
    return [r for r in rows if r["encja"] in ok]


def _watts(store, x: Pompa, now: datetime) -> list:
    """Moc pompy z ostatnich minut (w pamięci dodatku)."""
    rows = getattr(store, "_pompa_moc", [])
    rows = [r for r in rows if timedelta(0) <= now - r[0] < timedelta(minutes=45)]
    p = watts(x.states, (x.d.get("encje") or {}).get("moc"))
    if p is not None:
        rows.append((now, p, pump_doing(p, x.role("tryb"), x.role("co_grzeje"), x.role("odszranianie"))))
    store._pompa_moc = rows
    return rows


def _median(v: list) -> float | None:
    v = sorted(v)
    return v[len(v) // 2] if v else None


def _saved(rows: list, T: dict, now: datetime) -> int | None:
    """O ile mniej pompa bierze niż tuż przed zmianą – z pomiaru. None, gdy pomiar nic nie mówi (za wcześnie, pompa stała,
    odszraniała się)."""
    base = T.get("przed_w")
    last = [p for t, p, k in rows if now - t < timedelta(minutes=WATT_MIN) and k != "odszrania"]
    if base is None or _mins(now, T["od"]) < WATT_MIN + 2 or len(last) < WATT_MIN // 2:
        return None
    return max(0, round(base - _median(last)))


def _guard(x: Pompa, part: str, intent: str, running: bool) -> str | None:
    """Czy tej części (dom / woda) wolno teraz zmieniać ustawienia → powód odmowy albo None."""
    if part == "dom":
        room, low, m = x.room(), x.s["min_pokoj"], 0.0 if running else MARGIN
        if room is None:
            return "brak_czujnika"
        if intent == "magazynuj":
            return "cieplo" if room >= low + ROOM_OVER - m else None
        if room <= low + m:
            return "zimno"
        out, heater = x.outside(), x.profile["grzalka_od"](x)
        if out is None:
            return "brak_zewn"
        return "mroz" if out <= (COLD if heater is None else heater + FROST) - (1 if running else 0) else None
    tank = x.tank()
    if tank is None:
        return "odczyt"
    return "woda_zimna" if intent == "oszczedzaj" and tank <= x.s["min_woda"] + (0 if running else 1) else None


def _off(x: Pompa) -> bool:
    return x.v("zasilanie") == "off" or str(x.role("tryb") or "").lower() == "off"


def _plan_rows(x: Pompa, intent: str) -> tuple[list[dict], dict]:
    """Co zmienić, żeby spełnić zamiar → (wiersze, {część: powód, dla którego jej nie ruszamy})."""
    rows, no = [], {}
    for part in ("dom", "woda"):
        why = _guard(x, part, intent, False)
        got = why or x.profile[part](x, intent)
        if isinstance(got, str):
            no[part] = got
        else:
            rows += got
    return rows, no


def _say(intent: str, why: dict, rows: list[dict], no: dict, dry: bool = False) -> dict:
    """Pełne zdanie dla użytkownika: co, dlaczego i czego nie ruszamy."""
    out = {}
    for i, lg in enumerate(("pl", "en")):
        reason = str(why.get(lg) or why.get("pl") or "")
        head = {"oszczedzaj": ("Pompa bierze mniej prądu, bo ", "The pump uses less power, because "),
                "magazynuj": ("Pompa robi zapas ciepła, bo ", "The pump is storing heat, because ")}[intent][i]
        if dry:
            head = {"oszczedzaj": ("Próba: przyciszyłbym pompę, bo ", "Trial: I would ease the pump, because "),
                    "magazynuj": ("Próba: zrobiłbym zapas ciepła, bo ", "Trial: I would store heat, because ")}[intent][i]
        if not rows:
            head = ("Pompy nie ruszam, chociaż ", "I leave the pump alone, although ")[i]
        name = {"dom": ("Ogrzewanie domu", "House heating"), "woda": ("Woda", "Water")}
        parts = [f"{r['co'][lg].split(' – ', 1)[-1].capitalize()}: {_fmt(r['bylo'])} → {_fmt(r['ustaw'])}" for r in rows]
        parts += [f"{name[p][i]} {('bez zmian', 'unchanged')[i]}: {WHY[w][lg]}" for p, w in no.items()]
        out[lg] = head + reason + ". " + ". ".join(parts) + ("." if parts else "")
    return out


def _reg(client, devices: list[dict]) -> dict:
    from . import sterowniki as SW
    return SW.registry(client) if any(d.get("kategoria") == "pompa_ciepla" for d in devices) else {}


def step(client, store, cfg, devices: list[dict], states: dict, now: datetime, chce: dict, notice=None) -> dict | None:
    """Jeden krok. chce – zamiar planu {"zamiar", "do", "powod"}. → {"stan", "zmniejszone_w", "powod"} albo None (nie ma takiej pompy).
    zmniejszone_w – zmierzone, o ile mniej pompa bierze; None, gdy jeszcze nie wiadomo."""
    c, S = store.control_copy(), store.pump_copy()
    s, T, d = normal(c.get("pompa")), S.get("trwa"), pump_device(devices, _reg(client, devices))
    if d is None and not T:
        if S.get("stan"):
            store.pump_update(stan=None, powod=None, zmniejszone_w=None)
        return None
    x = _pump(client, d, states, s)
    power = _watts(store, x, now) if x else []
    glob = c.get("tryb")
    live = s["tryb"] == "inteligentny" and glob in ("sterowanie", "proba") and x is not None
    intent = chce.get("zamiar") if live and chce.get("zamiar") in INTENTS else "normalnie"

    def out(stan: str, why: dict, saved=None, **kw) -> dict:
        kw |= {"stan": stan, "powod": why, "zmniejszone_w": saved}
        if any(S.get(k) != v for k, v in kw.items()):
            store.pump_update(**kw)
        return {"stan": stan, "zmniejszone_w": saved, "powod": why}

    if intent == "normalnie" and S.get("odpust"):
        store.pump_update(odpust=False)                      # ta zmiana planu się skończyła
        S["odpust"] = False
    if T:
        return _running(client, store, x, states, now, notice, S, T, intent, glob, chce, power, out)
    if s["tryb"] != "inteligentny":
        return out(s["tryb"], WHY[s["tryb"]])
    if not live:
        return out("doradca", WHY["doradca"])
    if not any(k in x.ids for k in x.profile["potrzebne"]):
        return out("brak", WHY["encje"])
    if intent == "normalnie":
        return out("normalnie", WHY["normalnie"])
    if _off(x):
        return out("normalnie", WHY["wylaczona"])
    if S.get("odpust"):
        return out("normalnie", S["odpust"])                 # raz na jedną zmianę planu: skończone albo zmienione przez kogoś
    if pump_doing(PUMP_ON_W + 1, x.role("tryb"), x.role("co_grzeje"), x.role("odszranianie")) == "odszrania":
        return out("czeka", WHY["odszrania"])
    rows, no = _plan_rows(x, intent)
    if any(r["bylo"] is None for r in rows):
        return out("czeka", WHY["nie_odpowiada"])
    if not rows:
        return out("normalnie", _say(intent, chce["powod"], [], no))
    if glob == "proba":
        sig = "pompa|" + intent + "|" + "|".join(f"{r['klucz']}={r['ustaw']:g}" for r in rows)
        if not any(t.get("sig") == sig and str(t.get("czas", ""))[:13] == now.strftime("%Y-%m-%dT%H") for t in store.trial_copy()):
            store.add_trial({"czas": now.strftime("%Y-%m-%dT%H:%M"), "dry": True, "sig": sig, "stan": "zapis", "ile": 0, "limit": 0, "uzyte": 0,
                             "zmiany": [{"co": r["co"], "encja": r["encja"], "teraz": r["bylo"], "powinno": r["ustaw"]} for r in rows]})
        return out("proba", _say(intent, chce["powod"], rows, no, dry=True))
    if _mins(now, S.get("koniec")) < REST_MIN:
        return out("czeka", WHY["przerwa"])
    starts = [t for t in S.get("starty") or [] if _mins(now, t) < 1440]
    if len(starts) >= MAX_STARTS:
        return out("normalnie", WHY["limit"])
    # Najpierw na dysk, potem do pompy: gdyby dodatek padł między zapisami, i tak wiadomo, co przywrócić
    before = _median([p for t, p, k in power if k in ("dom", "woda", "pracuje") and now - t < timedelta(minutes=15)])
    T = {"zamiar": intent, "od": _iso(now), "powod": chce["powod"], "nie": no, "przed_w": before, "plan_do": chce.get("plan_do"),
         "nast": [{k: r[k] for k in ("klucz", "encja", "bylo", "ustaw", "czesc", "co", "weto") if k in r} | {"wyslano": _iso(now), "proby": 1} for r in rows]}
    store.pump_update(trwa=T, starty=starts + [_iso(now)])
    why = _b("Plan domu, " + chce["powod"]["pl"], "Home plan, " + chce["powod"]["en"])
    _write(client, store, T["nast"], now, why)
    return out(intent, _say(intent, chce["powod"], rows, no))


def _running(client, store, x: Pompa | None, states: dict, now: datetime, notice, S: dict, T: dict, intent: str, glob: str, chce: dict, power: list, out) -> dict:
    """Zmiana trwa: pilnuj granic, sprawdź, czy pompa przyjęła wartości, i w porę wpisz z powrotem poprzednie."""
    all_back = intent != T["zamiar"] or glob != "sterowanie" or _mins(now, T["od"]) >= MAX_H * 60
    long = _mins(now, T["od"]) >= MAX_H * 60 and intent == T["zamiar"]
    off = x is not None and _off(x)
    keep, back, retry, user, why_part = [], [], [], bool(S.get("odpust")), dict(T.get("nie") or {})
    for r in T["nast"]:
        cur = reading(states, r["encja"])
        if cur is None:                                      # pompa milczy: nic w ciemno, poczekamy na odczyt
            keep.append(r)
            continue
        if r.get("wraca"):
            if r.get("weto") and ((states.get(r["encja"]) or {}).get("attributes") or {}).get("preset_mode") != "boost":
                continue                                     # chwilowa zmiana (Quick Veto) się skończyła, działa harmonogram
            if _same(cur, r["bylo"]):
                continue                                     # poprzednia wartość wróciła
            if not _same(cur, r["ustaw"]):
                continue                                     # ktoś ustawił w tym czasie coś innego – jego wybór zostaje
            due = SEEN_MIN if r["proby"] < TRIES else RETRY_MIN
            (back if _mins(now, r["wyslano"]) >= due else keep).append(r)
            continue
        seen, fresh = r.get("widac") or _same(cur, r["ustaw"]), _mins(now, r["wyslano"]) < SEEN_MIN
        r["widac"] = seen
        if seen and not _same(cur, r["ustaw"]) or not seen and not _same(cur, r["bylo"]):
            user = True                                      # ktoś zmienił to sam: zostaje jego wartość
            continue
        stop = None if x is None or all_back else _guard(x, r["czesc"], T["zamiar"], True)
        if all_back or off or x is None or stop:
            if stop:
                why_part[r["czesc"]] = stop
            if seen or fresh:                                # wartość dotarła albo może jeszcze dotrzeć
                back.append({**r, "proby": 0})
            continue
        if seen or fresh:
            keep.append(r)
        elif r["proby"] < TRIES:
            retry.append(r)
        else:
            why_part[r["czesc"]] = "glucha"                  # pompa nie przyjmuje tej wartości – zostaje poprzednia
            if notice:
                notice("auto_blad:pompa", "Pompa ciepła nie przyjęła zmiany ustawień. Zostawiam ją w spokoju; sprawdź połączenie z pompą.",
                       "The heat pump didn't take the change of its settings. I'm leaving it alone; check the connection to the pump.")
    for r in retry:
        r.update(proby=r["proby"] + 1, wyslano=_iso(now))
    if retry:
        _write(client, store, retry, now, _b("Ponowny zapis do pompy", "Writing to the pump again"))
    for r in back:
        r.update(wraca=True, proby=r["proby"] + 1, wyslano=_iso(now))
    left = keep + retry + back
    saved = _saved(power, T, now) if T["zamiar"] == "oszczedzaj" and x is not None else None
    T.update(nast=left, nie=why_part, **({"spadek_w": saved} if saved is not None and not any(r.get("wraca") for r in left) else {}))
    if user:
        S["odpust"] = WHY["uzytkownik"]
    if not left:                                             # wszystko przywrócone
        drops = (S.get("spadki") or []) + ([T["spadek_w"]] if T.get("spadek_w") is not None else [])
        why = WHY["uzytkownik"] if user and intent != "normalnie" else WHY["za_dlugo"] if long else WHY["normalnie"]
        if why_part and intent == T["zamiar"] and not (user or long):
            why = _say(T["zamiar"], T["powod"], [], why_part)
        # dopóki plan chce tego samego, nie zaczynamy od nowa: mniej zapisów i żadnego kołysania temperaturą
        store.pump_update(trwa=None, koniec=_iso(now), odpust=why if intent == T["zamiar"] else False, spadki=drops[-KEEP:])
        return out("normalnie", why)
    store.pump_update(trwa=T, odpust=S.get("odpust") or False)
    if back:                                                 # po zapisaniu na dysku, że wracamy
        done = _write(client, store, [{**r, "bylo": r["ustaw"], "ustaw": r["bylo"], "koniec": True} for r in back], now, _b("Powrót do poprzednich ustawień pompy", "Back to the pump's previous settings"))
        if len(done) < len(back) and notice and any(r["proby"] == TRIES for r in back):
            notice("auto_blad:pompa", "Nie udało się przywrócić ustawień pompy ciepła. Próbuję dalej; sprawdź połączenie z pompą.",
                   "Couldn't put the heat pump's settings back. Still trying; check the connection to the pump.")
    act = [r for r in left if not r.get("wraca")]
    if not act:
        return out("wraca", _b("Wpisuję z powrotem poprzednie ustawienia pompy.", "Putting the pump's previous settings back."), saved)
    return out(T["zamiar"], _say(T["zamiar"], T["powod"], act, why_part), saved)


# ---------------------------------------------------------------------------------------------------------------
# Interfejs: widok i tryb ręczny
# ---------------------------------------------------------------------------------------------------------------
class PumpError(ValueError):
    def __init__(self, pl: str, en: str, code: int = 400):
        super().__init__(pl)
        self.msg, self.code = _b(pl, en), code


def view(client, store, d: dict, states: dict) -> dict:
    """Karta sterowania w widoku pompy: tryb, granice, co eManager robi i dlaczego, a w trybie ręcznym pola do ustawienia."""
    s, S = normal(store.control_copy().get("pompa")), store.pump_copy()
    out = {"ustawienia": s, "zakres": {"pokoj": list(ROOM), "woda": list(WATER)}, "czesci": ["dom", "woda"], "moze": False, "powod": WHY["profil"], "recznie": [], "zmniejszone_w": None}
    x = _pump(client, d, states, s)
    if x is None:
        return out
    if "kat" in x.profile:
        from . import pompa_kat as PK
        out |= {"nazwa": x.profile["nazwa"], "opis": PK.opis(x), "braki": PK.braki(x),
                "czesci": [c for c, ks in (("dom", [k for k, _, _ in x.profile["kat"]["strefy"]]), ("woda", ["woda"])) if any(k in x.ids for k in ks)]}
    if not any(k in x.ids for k in x.profile["potrzebne"]):
        return out | {"powod": WHY["encje"]}
    now_why = S.get("powod") if s["tryb"] == "inteligentny" and S.get("stan") not in (None, "komfort", "reczny") else WHY[s["tryb"]] if s["tryb"] != "inteligentny" else None
    return out | {"moze": True, "powod": now_why, "stan": S.get("stan"), "zmniejszone_w": S.get("zmniejszone_w"), "czujnik": x.room() is not None,
                  "recznie": x.profile["recznie"](x) if s["tryb"] == "reczny" else []}


def set_manual(client, store, d: dict, states: dict, key: str, value, now: datetime) -> dict:
    """Tryb ręczny: jedna wartość wybrana i potwierdzona przez użytkownika, tylko z listy profilu i w jej zakresie."""
    s = normal(store.control_copy().get("pompa"))
    if s["tryb"] != "reczny":
        raise PumpError("Najpierw wybierz tryb Ręczny.", "Choose Manual mode first.", 409)
    if store.pump_copy().get("trwa"):
        raise PumpError("eManager wpisuje jeszcze z powrotem poprzednie ustawienia pompy. Spróbuj za kilka minut.",
                        "eManager is still putting the pump's previous settings back. Try again in a few minutes.", 409)
    x = _pump(client, d, states, s)
    f = next((f for f in (x.profile["recznie"](x) if x else []) if f["klucz"] == key), None)
    if f is None:
        raise PumpError("Pompa nie podaje teraz tego ustawienia.", "The pump isn't reporting this setting now.", 409)
    if f.get("opcje"):
        if value not in f["opcje"]:
            raise PumpError("Nie ma takiej opcji.", "There is no such option.")
    else:
        v, half = _num(value), "krok" in f                    # katalog: nastawa bywa co pół stopnia; Panasonic tylko co stopień
        if v is None or not float(v * 2 if half else v).is_integer() or not f["min"] <= v <= f["max"]:
            raise PumpError(f"Podaj liczbę {'' if half else 'całkowitą '}od {f['min']:g} do {f['max']:g}.", f"Enter a {'' if half else 'whole '}number from {f['min']:g} to {f['max']:g}.")
        value = int(v) if float(v).is_integer() else float(v)
    if not _write(client, store, [{"klucz": key, "encja": x.ids[key], "bylo": reading(states, x.ids[key]), "ustaw": value, "co": f["co"]} | ({"weto": True} if f.get("weto") else {})], now,
                  _b("Ustawione przez Ciebie", "Set by you"), manual=True):
        raise PumpError("Pompa nie przyjęła zmiany. Sprawdź, czy integracja działa.", "The pump didn't take the change. Check that the integration works.", 502)
    return {"ok": True}
