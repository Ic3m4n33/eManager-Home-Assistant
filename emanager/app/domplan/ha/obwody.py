"""Obwody domu: mierniki poszczególnych obwodów (Emporia, ESPHome, Shelly, Sonoff…) – co w domu zużywa prąd i ile to kosztuje.

Po co planowi obwody:
  • jedno wyjątkowe gotowanie nie zmienia prognozy zużycia na kolejne dni (bez_wyjatkow),
  • obwód auta albo grzałki zastępuje ich własny pomiar, gdy nie ma go w Urządzeniach (wlasne),
  • zmierzone przebiegi zmywarki, pralki i suszarki dla podpowiedzi najtańszej godziny (typowy).
Po co użytkownikowi: koszt każdego obwodu w Raportach i ostrzeżenie, gdy lodówka stanęła albo coś zostało włączone.

Wyłącznie ODCZYT. Obwody nie trafiają do bilansu na żywo (flow.py), więc nie mogą włączyć auta, grzałki ani sprzedaży.
Nic nie liczy się dwa razy: obwód główny i „reszta” nie są sumowane, podobwód jest odejmowany od nadrzędnego,
a obwód auta, wody lub pompy, które eManager już mierzy, zastępuje tamten pomiar w zestawieniu kosztów.
Miernik rozpoznajemy po integracji w Home Assistant; nazwy (zwłaszcza w ESPHome) nadaje użytkownik, więc z nazwy bierze się
tylko podpowiedź rodzaju, a listę zatwierdza użytkownik.
"""
from __future__ import annotations

import re
import statistics
import unicodedata
from datetime import datetime, timedelta

import numpy as np

SLOT = timedelta(minutes=30)
DAY = 48
MAX_ROWS = 80
MAX_W = 50_000.0

# integracja w HA → nazwa miernika. Każda daje czujniki mocy (W) lub energii (kWh) z jednostką i klasą, więc nie trzeba znać nazw encji.
METERS = {
    "emporia_vue": "Emporia Vue", "esphome": "ESPHome", "sonoff": "Sonoff (SonoffLAN)", "shelly": "Shelly", "refoss": "Refoss", "refoss_lan": "Refoss",
    "refoss_rpc": "Refoss", "iotawatt": "IoTaWatt", "smappee": "Smappee", "sense": "Sense", "span_panel": "SPAN", "span": "SPAN", "tasmota": "Tasmota",
    "tplink": "TP-Link Tapo / Kasa", "tuya": "Tuya", "localtuya": "Tuya (LocalTuya)", "tuya_local": "Tuya Local", "meross_lan": "Meross", "meross_cloud": "Meross",
    "homewizard": "HomeWizard", "zha": "Zigbee (ZHA)", "mqtt": "MQTT (Zigbee2MQTT…)", "zwave_js": "Z-Wave", "matter": "Matter", "fibaro": "Fibaro",
    "fritzbox": "FRITZ!", "mystrom": "myStrom", "wemo": "Wemo", "switchbot_cloud": "SwitchBot", "smartthings": "SmartThings", "efergy": "Efergy",
    "greeneye_monitor": "GreenEye Monitor", "egauge": "eGauge", "curb": "Curb", "aqara": "Aqara", "xiaomi_miot": "Xiaomi", "homematicip_cloud": "Homematic IP", "homematicip_local": "Homematic IP", "knx": "KNX", "loxone": "Loxone", "plugwise": "Plugwise", "netatmo": "Netatmo / Legrand",
    "modbus": "Modbus", "powercalc": "Powercalc", "homekit_controller": "HomeKit", "deconz": "deCONZ (Zigbee)", "rfxtrx": "RFXtrx (OWL, Efergy)", "bosch_shc": "Bosch Smart Home",
    "vesync": "VeSync", "emonitor": "SiteSage Emonitor", "tapo": "TP-Link Tapo", "wiser": "Drayton Wiser", "dirigera_platform": "IKEA Dirigera", "wyzeapi": "Wyze",
    "homee": "homee", "bthome": "BTHome", "velbus": "Velbus", "emoncms": "Emoncms", "wiz": "WiZ",
}
WATTS = {"mW": 0.001, "W": 1, "kW": 1000, "MW": 1e6}
KWH = ("Wh", "kWh", "MWh")
ESTIMATE = {"powercalc"}                     # to szacunek, nie pomiar – mówimy o tym przy wyborze


def K(pl, en, typ, words=()):
    return {"pl": pl, "en": en, "typ": typ, "words": tuple(words)}


# typ: stale – pracuje cały czas; cykl – osobne przebiegi; reczne – używane od czasu do czasu; pogoda – zależy od temperatury;
#      zwykle – mieszany obwód; wlasne – eManager ma to też w Urządzeniach; pomin – nie jest zużyciem jednego obwodu
KINDS = {
    "lodowka": K("Lodówka", "Fridge", "stale", ("lodowk", "fridge", "refrigerator", "kuhlschrank", "frigo", "refrigerateur", "koelkast", "frigorifico", "nevera", "frigorifero", "geladeira", "lednice", "kylskap", "kjoleskap", "koleskab", "jaakaappi")),
    "zamrazarka": K("Zamrażarka", "Freezer", "stale", ("zamrazar", "freezer", "gefrier", "tiefkuhl", "congelateur", "vriezer", "diepvries", "congelador", "congelatore", "mraznic", "frys")),
    "stale": K("Pracuje cały czas (np. router, rekuperator)", "Always on (e.g. router, ventilation)", "stale",
               ("router", "serwer", "server", "rekuper", "mvhr", "alarm", "nas ", "internet")),
    "zmywarka": K("Zmywarka", "Dishwasher", "cykl", ("zmywark", "dishwasher", "geschirrspul", "spulmaschine", "lave vaisselle", "vaatwasser", "lavavajillas", "lavastoviglie", "lava louca", "mycka", "diskmaskin", "oppvaskmaskin", "opvaskemaskine", "astianpesukone")),
    "pralka": K("Pralka", "Washing machine", "cykl", ("pralk", "washing", "washer", "waschmaschine", "lave linge", "wasmachine", "lavadora", "lavatrice", "maquina de lavar", "pracka", "tvattmaskin", "vaskemaskin", "pesukone")),
    "suszarka": K("Suszarka", "Tumble dryer", "cykl", ("suszark", "dryer", "drier", "tumble", "trockner", "waschetrockner", "seche linge", "wasdroger", "droger", "secadora", "asciugatrice", "susicka", "torktumlare", "torketrommel")),
    "piekarnik": K("Piekarnik", "Oven", "reczne", ("piekarnik", "oven", "backofen", "ofen", " four ", "horno", "forno", "trouba", "ugn", "stekeovn")),
    "plyta": K("Płyta / kuchenka", "Hob / cooker", "reczne", ("plyta", "kuchenk", "indukc", "hob", "cooker", "stove", "induction", "kochfeld", "herd", "plaque de cuisson", "cuisiniere", "kookplaat", "fornuis", "vitroceramica", "piano cottura", "varna deska", " spis ")),
    "prysznic": K("Prysznic elektryczny", "Electric shower", "reczne", ("prysznic", "shower", "durchlauferhitzer", "dusche", "douche")),
    "kuchnia": K("Kuchnia (gniazdka)", "Kitchen (sockets)", "zwykle", ("kuchni", "kitchen", "kuche", "cuisine", "keuken", "cocina", "cucina", "cozinha", "kuchyn", " kok ", "kjokken")),
    "gniazdka": K("Gniazdka", "Sockets", "zwykle", ("gniazd", "socket", "plug", "ring", "steckdose", "prise", "stopcontact", "enchufe", "presa", "tomada", "zasuvk", "uttag")),
    "swiatlo": K("Oświetlenie", "Lighting", "zwykle", ("swiatl", "oswietl", "light", "licht", "beleuchtung", "lumiere", "eclairage", "verlichting", "luz", "iluminacion", "luci ", "illuminazione", "svetl", "belysning")),
    "ogrzewanie": K("Ogrzewanie elektryczne", "Electric heating", "pogoda", ("grzejnik", "ogrzew", "podlogow", "heater", "heating", "radiator", "underfloor", "heizung", "heizkorper", "fussbodenheizung", "chauffage", "radiateur", "verwarming", "calefaccion", "riscaldamento", "aquecimento", "topeni", "varme", "golvvarme")),
    "klimatyzacja": K("Klimatyzacja", "Air conditioning", "pogoda", ("klimatyz", "aircon", "air con", "air_con", "klimaanlage", "klimagerat", "climatisation", "airco", "aire acondicionado", "condizionatore", "ar condicionado", "klimatizace", "luftkonditionering")),
    "auto": K("Ładowarka samochodu", "EV charger", "wlasne", ("ladowark", "samochod", "zappi", "zaptec", "ev charger", "car charger", "evse", "charger", " ev ", "wallbox", "ladestation", "borne de recharge", "laadpaal", "cargador", "colonnina", "carregador", "nabijec", "laddbox", "elbil")),
    "woda": K("Grzałka wody (Eddi, bojler)", "Water heater (Eddi, immersion)", "wlasne", ("eddi", "immersion", "bojler", "grzalk", "hot water", "ciepla woda", "water heater", "warmwasser", "chauffe eau", "heizstab", "termo electrico", "scaldabagno", "varmvatten")),
    "pompa": K("Pompa ciepła", "Heat pump", "wlasne", ("pompa ciepla", "heat pump", "heatpump", "ashp", "warmepumpe", "pompe a chaleur", "warmtepomp", "bomba de calor", "pompa di calore", "tepelne cerpadlo", "varmepump")),
    "inne": K("Coś innego", "Something else", "zwykle"),
    "glowny": K("Cały dom (obwód główny)", "Whole house (main circuit)", "pomin",
                ("total", "mains", "main ", "glown", "calkowit", "caly dom", "whole house", "phase", "faza", "grid", "siec ", "gesamt", "hauszahler", "hauptzahler", "netzbezug", "compteur general", "totaal", "hoofdmeter", "hele huis", "totale", "celkem", "huvud", "main panel")),
    "zrodlo": K("Panele, falownik lub bateria", "Solar, inverter or battery", "pomin", ("solar", "panele", " pv", "inverter", "inwerter", "falownik", "bateri", "battery", "photovoltaik", "pv anlage", "wechselrichter", "speicher", "solaire", "onduleur", "batterie", "zonnepanelen", "omvormer", "batterij", "inversor", "placas solares", "fotovolta", "generation", "production")),
    "reszta": K("Reszta (to, czego miernik nie rozpisuje)", "Balance (what the meter doesn't split out)", "pomin", ("balance", "reszta", "other", "untracked", "rest ", "always on")),
}
OWN = {"auto": "ev", "woda": "ciepla_woda", "pompa": "pompa_ciepla"}
CLEAN = {"piekarnik", "plyta", "prysznic", "kuchnia", "zmywarka", "pralka", "suszarka"}      # tylko tu wyjątkowy dzień to na pewno nie pogoda ani nowy zwyczaj
# oddawanie do sieci, moc bierna i pozorna, średnie i szczyty: nazwa po ludzku i stały klucz integracji (ten jest zawsze po angielsku)
SKIP = re.compile(r"\b(return(ed)?|export(ed)?|injection|injected|teruglever\w*|einspeis\w*|ruckspeis\w*|oddan\w*|reactiv[ae]|reactive|apparent[ea]?|"
                  r"blind\w*|schein\w*|biern\w*|pozorn\w*|factor|produced|peak|target|avg)\b")


def kind(row: dict) -> dict:
    return KINDS.get(row.get("rodzaj")) or KINDS["inne"]


def counted(row: dict) -> bool:
    return kind(row)["typ"] != "pomin"


def _plain(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "").lower().translate(str.maketrans({"ł": "l", "ß": "ss", "ø": "o", "æ": "ae", "đ": "d"})))
    return " " + re.sub(r"[^a-z0-9]+", " ", "".join(c for c in s if not unicodedata.combining(c))).strip() + " "


def guess_kind(*texts) -> str:
    """Podpowiedź rodzaju z nazwy (Home Assistant bywa w dowolnym języku). Słowo musi zaczynać się od początku wyrazu; najdłuższe pasujące słowo wygrywa („dishwasher” przed „washer”). Nic nie pasuje → inne."""
    text = _plain(" ".join(str(t or "") for t in texts))
    best, size = "inne", 0
    for k, v in KINDS.items():
        for w in v["words"]:
            if len(w.strip()) > size and " " + w.replace("_", " ").lstrip() in text:
                best, size = k, len(w.strip())
    return best


# ---------------------------------------------------------------- wykrywanie
def devices_row(devices: list[dict]) -> dict | None:
    return next((d for d in devices or [] if d.get("kategoria") == "obwody"), None)


def rows_of(devices: list[dict]) -> list[dict]:
    return list(((devices_row(devices) or {}).get("parametry") or {}).get("lista") or [])


def _emporia(e: dict) -> str | None:
    """Kanał Emporii ze stałego identyfikatora „sensor.emporia_vue.instant.123-1,2,3”: główny / reszta / None (zwykły) / pomiń."""
    m = re.match(r"sensor\.emporia_vue\.[^.]+\.\d+-(.+)$", e.get("uid") or "")
    ch = (m.group(1) if m else "").lower()
    if not ch or ch.isdigit():
        return None
    return "reszta" if ch == "balance" else "glowny" if ch.startswith("1,2,3") or ch == "mains" else "pomin"


def _defined(e: dict) -> str | None:
    """Co mówi sama integracja (stały identyfikator, klucz i model z jej kodu, niezależne od języka i nazw): „glowny” / „reszta” / „pomin” / None."""
    plat, key, uid, model = e.get("platforma") or "", str(e.get("klucz") or "").lower(), str(e.get("uid") or "").lower(), str(e.get("model") or "").lower()
    if plat == "emporia_vue":
        return _emporia(e)
    if plat == "sense":                                        # „<nr>-active-usage” = cały dom, „…-production” = panele, reszta to urządzenia
        return "glowny" if uid.endswith("active-usage") else "pomin" if "production" in uid else "reszta" if re.search(r"-(always_on|unknown)-", uid) else None
    if plat == "homewizard":                                   # licznik P1 to cały dom; gniazdko i licznik kWh mają ten sam klucz
        return "pomin" if re.search(r"battery|production|_l\d_", key + uid) else "glowny" if "p1" in model else None
    if plat == "plugwise":
        return "glowny" if "electricity_consumed_point" in key or "net_electricity" in key else "pomin" if "produced" in key or "phase" in key or "peak" in key else None
    if plat == "smappee":
        return "glowny" if "total_power" in uid else "reszta" if "alwayson" in uid else "pomin" if "solar_power" in uid else None
    if plat == "shelly":                                       # trójfazowy: suma trzech faz to osobny czujnik
        return "glowny" if "total_act_power" in key + uid else None
    if plat in ("span_panel", "span"):
        return "glowny" if key == "instant_grid_power" else "pomin" if key.startswith(("feedthrough", "battery_power", "pv_power", "bess", "grid_power", "site_power")) else None
    return None


# „moc” w językach Home Assistanta: w nazwie obwodu nic nie wnosi
POWER_WORDS = re.compile(r"\b(power minute average|minute average|active power|power consumption|current consumption|power|moc|consumption|watts?|zużycie energii|pobór mocy|"
                         r"wirkleistung|leistungsaufnahme|leistung|verbrauch|puissance|consommation|vermogen|verbruik|potencia|potenza|potência|consumo|výkon|spotřeba|effekt|förbrukning|forbruk|teho)\b", re.I)


def _tidy(name: str, dev: str, empty: str = "") -> str:
    """„Emporia Vue Kitchen Power” → „Kitchen”: bez nazwy miernika i słowa „moc”."""
    s = name
    if dev and s.lower().startswith(dev.lower()) and len(s) > len(dev) + 1:
        s = s[len(dev):]
    s = POWER_WORDS.sub(" ", s)
    s = re.sub(r"[_\s]+", " ", s).strip(" -–:·")
    return (s or empty or name)[:60]


def find(ents: list[dict], devices: list[dict], energy: list[dict] = ()) -> list[dict]:
    """Mierniki obwodów w tym domu – PROPOZYCJE. energy: „Pojedyncze urządzenia” z panelu Energia HA (nazwy i podrzędność już nadane)."""
    by = {e["id"]: e for e in ents}
    used = {e for d in devices for e in (d.get("encje") or {}).values() if e}
    inverter = {by[e]["urzadzenie"] for d in devices if d.get("kategoria") in ("falownik", "falownik2", "ev", "ciepla_woda", "pompa_ciepla", "licznik", "pogoda")
                for e in (d.get("encje") or {}).values() if e in by and by[e].get("urzadzenie")}
    have = {r["encja"] for r in rows_of(devices)}
    power = {e["id"]: e for e in ents if e["domena"] == "sensor" and e.get("jednostka") in WATTS and (e.get("klasa") or "power") == "power"}
    per_dev: dict[str, list[str]] = {}
    for i, e in power.items():
        if e.get("urzadzenie"):
            per_dev.setdefault(e["urzadzenie"], []).append(i)
    counter = {}                                               # miernik bez czujnika mocy (np. tanie gniazdko Zigbee): bierzemy jego licznik kWh
    for e in ents:
        if e["domena"] == "sensor" and e.get("jednostka") in KWH and (e.get("klasa") or "energy") == "energy" and e.get("platforma") in METERS and e.get("urzadzenie") and e["urzadzenie"] not in per_dev:
            counter.setdefault(e["urzadzenie"], []).append(e)
    counter = {x[0]["id"]: x[0] for x in counter.values() if len(x) == 1}        # kilka liczników: nie zgadujemy, użytkownik wskaże z listy
    panel, stat_to = {}, {}
    for x in energy or ():
        stat, rate = x.get("energia"), x.get("moc")
        dev = (by.get(stat) or {}).get("urzadzenie")
        near = per_dev.get(dev, []) if dev else []
        eid = rate if rate in power else _twin(stat, near, by) or (near[0] if len(near) == 1 else stat if stat in by else None)
        if eid:
            stat_to[stat], panel[eid] = eid, x
    out = []
    for i in list(dict.fromkeys([*power, *counter, *panel])):
        e, x, plat = by[i], panel.get(i), by[i].get("platforma") or ""
        if i in used or i.split(".", 1)[1].startswith("emanager_") or (e.get("urzadzenie") in inverter and not x and i not in have):
            continue
        if not x and i not in have and plat not in METERS:
            continue
        key_ = e.get("klucz") if e.get("klucz") != e.get("uid") else ""             # klucz z kodu integracji; uid bywa złożony z nazw
        text = _plain(f"{e['nazwa']} {key_}")
        channel = _defined(e)
        if (channel == "pomin" and i not in have) or (SKIP.search(text) and i not in have):
            continue
        dev = e.get("nazwa_urz") or ""
        name = (x or {}).get("nazwa") or _tidy(e["nazwa"], dev if len(per_dev.get(e.get("urzadzenie"), [])) > 1 else "", dev)
        kd = channel if channel in KINDS else guess_kind(name)
        if kd == "inne":
            kd = guess_kind(name, dev) if len(per_dev.get(e.get("urzadzenie"), [])) == 1 else kd
        blank = bool(re.fullmatch(r"\s*((circuit|obwod|cir|ct|clamp|channel|kanal|canal|output|input|switch|power|moc|energy|energia|meter|licznik|em|stromkreis|circuito|phase|faza)\s*)*[a-z]?\s*\d*\s*", _plain(name)))
        out.append({"encja": i, "nazwa": name, "rodzaj": kd, "nad": None, "miernik": METERS.get(plat, plat or "Home Assistant"), "integracja": plat,
                    "urzadzenie": dev, "szacunek": plat in ESTIMATE, "stan": e.get("stan"), "jednostka": e.get("jednostka"),
                    "licznik": i in counter or e.get("jednostka") in KWH, "para": _pair(e, power, per_dev, by),
                    "z_panelu": bool(x), "polecany": not (i in panel and i not in power and per_dev.get(e.get("urzadzenie"))) and (bool(x) or (KINDS[kd]["typ"] != "pomin" and not blank))})
    ids = {r["encja"] for r in out}
    for r in out:                                             # podrzędność ustawiona już w panelu Energia
        up = stat_to.get((panel.get(r["encja"]) or {}).get("nad"))
        r["nad"] = up if up in ids and up != r["encja"] else None
    return sorted(out, key=lambda r: (r["miernik"], r["urzadzenie"], not r["polecany"], _natural(r["nazwa"])))


def others(ents: list[dict], devices: list[dict], found: list[dict]) -> list[dict]:
    """Czujniki mocy i energii, których nie rozpoznaliśmy jako obwód: użytkownik może wskazać je sam z listy (np. miernik nieznanej integracji)."""
    by = {e["id"]: e for e in ents}
    power = {e["id"]: e for e in ents if e["domena"] == "sensor" and e.get("jednostka") in WATTS and (e.get("klasa") or "power") == "power"}
    per_dev: dict[str, list[str]] = {}
    for i, e in power.items():
        if e.get("urzadzenie"):
            per_dev.setdefault(e["urzadzenie"], []).append(i)
    skip = {r["encja"] for r in found} | {e for d in devices if d.get("kategoria") != "obwody" for e in (d.get("encje") or {}).values() if e}
    out = [{"encja": e["id"], "nazwa": e["nazwa"], "urzadzenie": e.get("nazwa_urz") or "", "miernik": METERS.get(e.get("platforma") or "", e.get("platforma") or "Home Assistant"),
            "stan": e.get("stan"), "jednostka": e.get("jednostka"), "rodzaj": guess_kind(e["nazwa"]), "para": _pair(e, power, per_dev, by)}
           for e in ents if e["domena"] == "sensor" and e["id"] not in skip and not e["id"].startswith("sensor.emanager_")
           and ((e.get("jednostka") in WATTS and (e.get("klasa") or "power") == "power") or (e.get("jednostka") in KWH and e.get("klasa") == "energy"))]
    return sorted(out, key=lambda r: (r["jednostka"] in KWH, r["miernik"], _natural(r["nazwa"])))


def _natural(s: str) -> list:
    return [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"(\d+)", s.lower()) if x]


# słowa, które mówią, CO czujnik mierzy, a nie KTÓRY obwód. Po ich usunięciu moc i licznik kWh tego samego obwodu mają tę samą nazwę
ENERGY_WORDS = set("energy energia energie energii energi kwh wh daily today dzienna dzienne dzienny dziennie dzis total calkowita calkowite monthly weekly yearly month week year miesieczne "
                   "tagesverbrauch tages taglich quotidienne journaliere jour dagelijks dag diaria diario hoy oggi giornaliero licznik".split())
MEASURE_WORDS = ENERGY_WORDS | set("power moc watt watts w kw current currently aktualna aktualne aktualny biezace biezaca biezacy obecne chwilowa chwilowe teraz now active minute average live zuzycie pradu usage "
                                   "consumption verbrauch stromverbrauch aktuell aktueller leistung wirkleistung puissance consommation actuelle vermogen verbruik huidig potencia potenza consumo actual attuale instant".split())


def _core(text: str) -> str:
    return " ".join(w for w in _plain(text).split() if w not in MEASURE_WORDS)


def _twin(stat: str | None, near: list[str], by: dict | None = None) -> str | None:
    """Czujnik mocy do licznika energii na tym samym urządzeniu: ta sama nazwa bez słów „moc”, „dzienne zużycie”, „daily energy”."""
    if not stat:
        return None
    name = lambda i: _core(((by or {}).get(i) or {}).get("nazwa") or "")                     # noqa: E731
    for core in (lambda i: _core(i.split(".", 1)[-1]), name):
        mine = core(stat)
        hit = [i for i in near if i != stat and mine and core(i) == mine]
        if len(hit) == 1:
            return hit[0]
    return None


def _pair(e: dict, power: dict, per_dev: dict, by: dict) -> str | None:
    """Wspólny znak mocy i licznika kWh jednego obwodu (encja mocy): wybierak pozwala zaznaczyć tylko jedno z nich."""
    return e["id"] if e["id"] in power else _twin(e["id"], per_dev.get(e.get("urzadzenie"), []), by)


def validate(params: dict, known: set[str] | None, taken: set[str]) -> dict:
    """Lista obwodów od użytkownika → sprawdzona. Błąd = DeviceError z tekstem dla użytkownika."""
    from .devices import ENTITY_RE, DeviceError
    out, seen = [], set()
    for r in (params or {}).get("lista") or []:
        eid = str((r or {}).get("encja") or "").strip()
        if not ENTITY_RE.match(eid) or not eid.startswith("sensor."):
            raise DeviceError(f"Zła nazwa encji: {eid}", f"Bad entity id: {eid}")
        if eid in seen:
            continue
        if known is not None and eid not in known:
            raise DeviceError(f"Nie ma takiej encji w Home Assistant: {eid}", f"No such entity in Home Assistant: {eid}")
        if eid in taken:
            raise DeviceError(f"{eid} jest już użyta w innym urządzeniu eManagera.", f"{eid} is already used by another device in eManager.")
        seen.add(eid)
        kd = r.get("rodzaj") if r.get("rodzaj") in KINDS else "inne"
        out.append({"encja": eid, "nazwa": str(r.get("nazwa") or "").strip()[:60] or KINDS[kd]["pl"], "rodzaj": kd, "nad": r.get("nad") or None})
    if not out:
        raise DeviceError("Zaznacz co najmniej jeden obwód.", "Tick at least one circuit.")
    if len(out) > MAX_ROWS:
        raise DeviceError(f"Najwyżej {MAX_ROWS} obwodów.", f"At most {MAX_ROWS} circuits.")
    by = {r["encja"]: r for r in out}
    for r in out:
        up = by.get(r["nad"])
        r["nad"] = r["nad"] if up and up is not r and counted(r) and counted(up) else None      # „cały dom” i tak nie jest sumowany
    for r in out:
        path, x = {r["encja"]}, r
        while x["nad"]:
            if x["nad"] in path:
                raise DeviceError(f"„{r['nazwa']}” nie może być częścią samego siebie.", f"“{r['nazwa']}” can't be part of itself.")
            path.add(x["nad"])
            x = by[x["nad"]]
    return {"lista": out}


# ---------------------------------------------------------------- pomiary
def _when(v, tz) -> datetime:
    from datetime import timezone
    t = datetime.fromtimestamp(v / 1000, timezone.utc) if isinstance(v, (int, float)) else datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return t.astimezone(tz).replace(tzinfo=None)


def _fill(cur: dict, rows: list, minutes: int, tz) -> None:
    """Statystyki HA (średnia moc albo przyrost licznika) → średnia moc W w kawałkach po 5 minut (czas → W)."""
    for x in rows or []:
        w = x.get("mean")
        if w is None and x.get("change") is not None:
            w = max(0.0, x["change"]) * 60_000 / minutes
        if w is None or abs(w) > MAX_W:
            continue
        t = _when(x["start"], tz)
        for k in range(0, minutes, 5):
            cur.setdefault(t + timedelta(minutes=k), max(0.0, float(w)))


def power_5min(client, ids: list[str], a: datetime, b: datetime, tz, hourly_from: datetime | None = None) -> dict[str, dict[datetime, float]]:
    """Moc obwodów co 5 minut z gotowych statystyk Home Assistant. Surowa historia miernika to setki tysięcy odczytów na dzień, a statystyki HA
    liczy sam. Czujnik bez statystyk czytamy z historii. Starsze niż ok. 10 dni są już tylko średnie godzinowe (hourly_from)."""
    out: dict[str, dict] = {i: {} for i in ids}
    try:
        for i, rows in client.statistics(ids, a.replace(tzinfo=tz), b.replace(tzinfo=tz), "5minute").items():
            _fill(out[i], rows, 5, tz)
        if hourly_from and hourly_from < a:
            for i, rows in client.statistics(ids, hourly_from.replace(tzinfo=tz), a.replace(tzinfo=tz), "hour").items():
                _fill(out[i], rows, 60, tz)
    except Exception:  # noqa: BLE001 – bez statystyk (stary HA, wyłączony WebSocket): niżej zwykła historia
        pass
    missing = [i for i in ids if not out[i]]
    if missing:
        from .live import _units
        units = _units(client)
        for i in (i for i in missing if units.get(i) in WATTS or units.get(i) is None):       # pojedynczo i po dobie: mniej naraz w pamięci
            k, t = WATTS.get(units.get(i), 1), a
            while t < b:
                e = min(b, t + timedelta(days=1))
                _steps(out[i], [(x.astimezone(tz).replace(tzinfo=None), v) for x, v in client.history([i], t.replace(tzinfo=tz), e.replace(tzinfo=tz)).get(i, [])], t, e, k)
                t = e
    return out


def _steps(cur: dict, rows: list, a: datetime, b: datetime, k: float) -> None:
    from .data import _num
    M5 = timedelta(minutes=5)
    t, j, val = a.replace(minute=a.minute // 5 * 5, second=0, microsecond=0), 0, None
    while t < b:
        e, tot, cov, at = t + M5, 0.0, 0.0, t
        while j < len(rows) and rows[j][0] < e:
            x, v = rows[j]
            if x > at and val is not None:
                tot, cov = tot + val * (x - at).total_seconds(), cov + (x - at).total_seconds()
            at, j = max(at, x), j + 1
            v = _num(v)
            val = None if v is None or abs(v * k) > MAX_W else max(0.0, v * k)
        if val is not None:
            s = (min(e, b) - at).total_seconds()
            tot, cov = tot + val * s, cov + s
        if cov >= 60:
            cur.setdefault(t, tot / cov)
        t = e


def slots(pts: dict[datetime, float], starts: list[datetime]) -> np.ndarray:
    """Moc co 5 minut → kWh w półgodzinach (NaN, gdy brak pomiaru przez co najmniej połowę półgodziny)."""
    out = np.full(len(starts), np.nan)
    for i, s in enumerate(starts):
        v = [w for k in range(6) if (w := pts.get(s + timedelta(minutes=5 * k))) is not None]
        if len(v) >= 3:
            out[i] = sum(v) / len(v) / 2000
    return out


def load_cache(client, cache, rows: list[dict], starts: list[datetime], now: datetime, tz) -> list[str]:
    """Dolicz brakujące półgodziny obwodów w pamięci podręcznej. Pierwszy raz: cały okres, potem ostatnie pół godziny. → klucze w pamięci."""
    ids = [r["encja"] for r in rows]
    need = {i: set(cache.missing(key(i), starts)) for i in ids}
    groups: dict[datetime, list[str]] = {}
    for i in ids:
        groups.setdefault(min(need[i]), []).append(i)          # nowo dodany obwód nie zmusza pozostałych do ponownego pobierania
    for first, some in groups.items():
        recent = max(first, now - timedelta(days=9))
        pts = power_5min(client, some, recent - timedelta(hours=1), now, tz, first if first < recent else None)
        sub = [s for s in starts if s >= first]
        for i in some:
            cache.put(key(i), sub, slots(pts[i], sub), need[i])
    return [key(i) for i in ids]


def key(eid: str) -> str:
    return eid + "@obwod"


# ---------------------------------------------------------------- bez podwójnego liczenia
def exclusive(rows: list[dict], kwh: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Zużycie każdego obwodu BEZ jego podobwodów; bez obwodu głównego, źródeł i „reszty”. Suma = suma obwodów najwyższego poziomu."""
    out = {r["encja"]: kwh[r["encja"]] for r in rows if counted(r) and r["encja"] in kwh}
    for r in rows:
        if r.get("nad") in out and r["encja"] in out:
            out[r["nad"]] = np.maximum(0.0, out[r["nad"]] - np.nan_to_num(kwh[r["encja"]]))
    return out


def same(a: np.ndarray, b: np.ndarray) -> bool:
    """Czy dwa mierniki mierzą to samo urządzenie (np. obwód „Garaż” i ładowarka auta)."""
    ok = ~np.isnan(a) & ~np.isnan(b)
    x, y = a[ok], b[ok]
    on = np.maximum(x, y) > 0.25
    return bool(on.sum() >= 4 and np.abs(x - y)[on].sum() <= 0.2 * np.maximum(x, y)[on].sum())


def alike(a: np.ndarray, b: np.ndarray) -> bool:
    """Czy dwa czujniki pokazują to samo zużycie półgodzina po półgodzinie (np. moc i licznik kWh jednego obwodu, także małego)."""
    ok = ~np.isnan(a) & ~np.isnan(b)
    x, y = a[ok], b[ok]
    if len(x) < DAY or max(x.sum(), y.sum()) < 0.3 or x.std() < 1e-3 or y.std() < 1e-3:       # stały pobór niczego nie dowodzi
        return False
    return bool(abs(x.sum() - y.sum()) <= 0.03 * max(x.sum(), y.sum()) and np.corrcoef(x, y)[0, 1] >= 0.98)


def drop_twins(rows: list[dict], kwh: dict) -> tuple[list[dict], list[dict]]:
    """Moc i licznik kWh tego samego obwodu, zaznaczone razem: zostaje jedno (moc, bo jest dokładniejsza). → (obwody, pominięte).

    Pomijamy sami tylko wtedy, gdy zgadza się i nazwa, i pomiar. Gdy zgadza się sam pomiar, decyduje użytkownik (too_much)."""
    core = lambda r: _core(r["encja"].split(".", 1)[-1])                                    # noqa: E731
    counter = lambda r: bool(ENERGY_WORDS & set(_plain(r["encja"]).split()))                 # noqa: E731
    keep, out = list(rows), []
    for r in sorted((r for r in rows if counted(r)), key=counter, reverse=True):             # najpierw liczniki kWh
        other = next((o for o in keep if o is not r and counted(o) and core(o) and core(o) == core(r) and alike(kwh[o["encja"]], kwh[r["encja"]])), None)
        if other and r in keep:
            keep.remove(r)
            out.append({"encja": r["encja"], "co": r["nazwa"], "w": other["encja"]})
    to = {x["encja"]: x["w"] for x in out}
    return [{**r, "nad": None if to.get(r["nad"], r["nad"]) == r["encja"] else to.get(r["nad"], r["nad"])} for r in keep], out


def mark_same(rows: list[dict], kwh: dict, own: dict[str, tuple[str, np.ndarray]]) -> list[dict]:
    """Obwód, który mierzy to samo co auto / woda / pompa z Urządzeń, traktujemy jako to urządzenie, choćby podpis był inny."""
    back, out = {v: k for k, v in OWN.items()}, []
    for r in rows:
        hit = next((cat for cat, v in own.values() if cat in back and counted(r) and r["encja"] in kwh and same(kwh[r["encja"]], v)), None)
        out.append({**r, "rodzaj": back[hit], "to_samo": True} if hit and r["rodzaj"] != back[hit] else r)
    return out


def own_series(rows: list[dict], excl: dict, devices: list[dict]) -> list[np.ndarray]:
    """Obwody auta i grzałki, których nie ma w Urządzeniach: ich zużycie nie jest zwyczajem domu (tak jak auto z Urządzeń)."""
    have = {d.get("kategoria") for d in devices if (d.get("encje") or {}).get("moc")}
    return [excl[r["encja"]] for r in rows if r["rodzaj"] in ("auto", "woda") and OWN[r["rodzaj"]] not in have and r["encja"] in excl]


def too_much(rows: list[dict], excl: dict, load: np.ndarray) -> dict | None:
    """Obwody razem biorą wyraźnie więcej niż cały dom: któryś zawiera się w innym. → podpowiedź pary albo None."""
    if not excl:
        return None
    tot, n = sum(np.nan_to_num(v) for v in excl.values()), min(len(load), 7 * DAY)
    ok = ~np.isnan(load[-n:])
    a, b = float(tot[-n:][ok].sum()), float(load[-n:][ok].sum())
    outside = sum(float(np.nan_to_num(excl[r["encja"]])[-n:][ok].sum()) for r in rows if r["rodzaj"] in OWN and r["encja"] in excl)      # auto bywa podłączone przed czujnikiem domu
    if ok.sum() < DAY:
        return None
    ids = [r for r in rows if r["encja"] in excl]
    for k, p in enumerate(ids):                                # dwa czujniki tego samego, choć suma domu jeszcze tego nie zdradza
        for c in ids[k + 1:]:
            if p["encja"] != c.get("nad") and c["encja"] != p.get("nad") and alike(excl[p["encja"]][-n:], excl[c["encja"]][-n:]):
                return {"to_samo": True, "obwody_kwh": round(a, 1), "dom_kwh": round(b, 1), "co": c["nazwa"], "w_czym": p["nazwa"]}
    if a - outside <= 1.1 * b + 0.5:
        return None
    best = None
    for p in rows:
        for c in rows:
            if p is c or p["encja"] not in excl or c["encja"] not in excl or c.get("nad") or p.get("nad") == c["encja"]:
                continue
            x, y = excl[p["encja"]][-n:], excl[c["encja"]][-n:]
            on = ~np.isnan(x) & ~np.isnan(y) & (y > 0.05)
            if on.sum() >= 6 and np.mean(x[on] >= 0.95 * y[on]) >= 0.98:
                s = float(y[on].sum())
                if best is None or s > best[0]:
                    best = (s, c["nazwa"], p["nazwa"])
    return {"obwody_kwh": round(a, 1), "dom_kwh": round(b, 1), "co": best and best[1], "w_czym": best and best[2]}


# ---------------------------------------------------------------- prognoza: wyjątkowy dzień to nie zwyczaj
def _daily(v: np.ndarray) -> np.ndarray:
    """Sumy kalendarzowych dób; doba z mniej niż 40 półgodzinami pomiaru = NaN."""
    g = v.reshape(-1, DAY)
    return np.where((~np.isnan(g)).sum(axis=1) >= 40, np.nansum(np.nan_to_num(g), axis=1), np.nan)


def without_exceptions(load: np.ndarray, starts: list[datetime], rows: list[dict], excl: dict) -> tuple[np.ndarray, list[dict]]:
    """Zużycie domu, w którym wyjątkowo duży dzień jednego obwodu (świąteczne gotowanie, 6 prań) jest przycięty do górnej granicy zwykłego dnia.

    Tylko obwody, w których wiadomo, że to nie pogoda (CLEAN). Zostaje bez zmian to, co wygląda na zwyczaj: podobny dzień tydzień wcześniej
    lub później albo co najmniej 3 takie dni w ostatnim tygodniu. Przycięcie do granicy, a nie do średniej, zmienia się płynnie."""
    house, done = load.copy(), []
    lead = (DAY - (starts[0].hour * 2 + starts[0].minute // 30)) % DAY              # pełne doby kalendarzowe
    full = (len(starts) - lead) // DAY
    if full < 7:
        return house, done
    for r in rows:
        v = excl.get(r["encja"])
        if r["rodzaj"] not in CLEAN or v is None:
            continue
        day = _daily(v[lead:lead + full * DAY])
        known = day[~np.isnan(day)]
        if len(known) < 7:
            continue
        med = float(np.median(known))
        cap = max(2.5 * med, med + 3 * 1.4826 * float(np.median(np.abs(known - med))), med + 1.0)
        tot = np.append(day, np.nansum(np.nan_to_num(v[lead + full * DAY:])))          # ostatnia: dzisiejsza, niepełna doba
        big = np.nan_to_num(tot) > cap
        for d in np.flatnonzero(big):
            habit = (d >= 7 and big[d - 7]) or (d + 7 < len(big) and big[d + 7]) or big[max(0, d - 6):d + 7].sum() >= 3
            if habit:
                continue
            i, j = lead + d * DAY, min(len(house), lead + (d + 1) * DAY)
            cut = np.nan_to_num(v[i:j]) * (1 - cap / tot[d])
            before = np.nansum(house[i:j])
            house[i:j] = np.maximum(0.0, house[i:j] - cut)                            # NaN zostaje NaN
            done.append({"encja": r["encja"], "dzien": starts[i].strftime("%Y-%m-%d"), "kwh": round(float(before - np.nansum(house[i:j])), 2)})
    return house, done


# ---------------------------------------------------------------- koszt
def slot_prices(starts, load, pv, tariff, meter: dict | None, rt: float, cap: float) -> np.ndarray:
    """Ile kosztowała 1 kWh zużyta w domu w każdej półgodzinie (p). Słońce: 0. Sieć: cena z tej półgodziny. Bateria: średnia cena,
    za jaką ją naładowano, ze stratami – więc prąd z taniej nocy zużyty wieczorem kosztuje tyle, co w nocy, a nie tyle, co wieczorem."""
    cheap = min(tariff.import_at(t) for t in starts)
    u, stock, out = cheap / rt, 0.3 * cap, np.full(len(starts), np.nan)
    for i, t in enumerate(starts):
        L, S = load[i], pv[i]
        if np.isnan(L) or np.isnan(S):
            continue
        rate, sun = tariff.import_at(t), min(L, S)
        m = (meter or {}).get(t)
        need = L - sun
        imp = m[0] if m else need
        exp = m[1] if m else 0.0
        grid = min(need, imp)
        out[i] = (grid * rate + (need - grid) * u) / L if L > 1e-6 else rate
        from_grid, from_sun = max(0.0, imp - grid), max(0.0, S - sun - exp)           # do baterii
        got = (from_grid + from_sun) * rt
        if got > 0:
            u, stock = (u * stock + from_grid * rate) / (stock + got), min(cap, stock + got)
        stock = max(0.0, stock - (need - grid) - max(0.0, exp - max(0.0, S - sun)))
    return out


def covered(load: np.ndarray, v: np.ndarray) -> bool:
    """Czy czujnik domu obejmuje auto / wodę / pompę. Włączanie i wyłączanie widać w zużyciu domu (data.inside). Pompa, która pracuje prawie bez przerwy,
    nie daje z czym porównać: wtedy jest w domu, jeśli dom nigdy nie brał mniej niż ona."""
    from .data import inside
    ok = ~np.isnan(load) & ~np.isnan(v)
    on = ok & (v > 0.05)
    if not on.any():
        return True
    if np.mean(load[on] < 0.9 * v[on]) > 0.05:
        return False
    return inside(load, v) if (ok & ~on).sum() >= DAY and (v[on] > 0.25).any() else True


def costs(starts, rows, kwh: dict, excl: dict, extra: dict, load, prices) -> dict:
    """{dzień: {id: [kWh, p]}}. id: encja obwodu (razem z podobwodami) albo „@kategoria” (auto, woda, pompa z Urządzeń bez własnego obwodu);
    „@reszta” = dom bez wszystkich obwodów. Suma najwyższego poziomu i reszty = cały dom."""
    top = {r["encja"]: kwh[r["encja"]] for r in rows if counted(r) and r["encja"] in kwh}
    owned = {r["rodzaj"] for r in rows}
    for name, (cat, v) in extra.items():
        kd = next((k for k, c in OWN.items() if c == cat), None)
        if kd and kd not in owned:
            top["@" + kd] = v if "@" + kd not in top else np.nansum([top["@" + kd], v], axis=0)
    parts = list(excl.values()) + [v for k, v in top.items() if k.startswith("@")]
    own = {r["encja"] for r in rows if r["rodzaj"] in OWN}
    within = [v for k, v in [*excl.items(), *((k, v) for k, v in top.items() if k.startswith("@"))] if not (k in own or k.startswith("@")) or covered(load, v)]
    rest = np.maximum(0.0, load - (sum(np.nan_to_num(v) for v in within) if within else 0.0))
    out: dict[str, dict] = {}
    if not parts:
        return out
    for k, v in [*top.items(), ("@reszta", rest)]:
        for t, e, p in zip(starts, v, prices):
            if np.isnan(e) or np.isnan(p):
                continue
            c = out.setdefault(t.strftime("%Y-%m-%d"), {}).setdefault(k, [0.0, 0.0])
            c[0] += float(e)
            c[1] += float(e * p)
    return {d: {k: [round(a, 3), round(b, 2)] for k, (a, b) in x.items()} for d, x in out.items()}


# ---------------------------------------------------------------- przebiegi zmywarki, pralki, suszarki
ON_W, GAP, MIN_KWH, MIN_LEN = 15.0, timedelta(minutes=25), 0.12, timedelta(minutes=10)
KEEP_RUNS = 40


def runs(pts: dict[datetime, float], end: datetime) -> tuple[list[dict], datetime | None]:
    """Przebiegi z mocy co 5 minut. Przerwa do 25 min (moczenie, suszenie) nie dzieli przebiegu. → (zakończone, początek trwającego)."""
    M5, out, cur = timedelta(minutes=5), [], []

    def close():
        kwh = sum(w for _, w in cur) / 12000
        if kwh >= MIN_KWH and cur[-1][0] + M5 - cur[0][0] >= MIN_LEN:
            prof = [0.0] * (int((cur[-1][0] - cur[0][0]) / SLOT) + 1)
            for t, w in cur:
                prof[int((t - cur[0][0]) / SLOT)] += w / 12000
            out.append({"od": cur[0][0].strftime("%Y-%m-%dT%H:%M"), "min": int((cur[-1][0] + M5 - cur[0][0]).total_seconds() // 60),
                        "kwh": round(kwh, 3), "profil": [round(x, 3) for x in prof]})
    for t in sorted(pts):
        if pts[t] < ON_W:
            continue
        if cur and t - cur[-1][0] > GAP:
            close()
            cur = []
        cur.append((t, pts[t]))
    if cur and end - cur[-1][0] <= GAP + M5:
        return out, cur[0][0]
    if cur:
        close()
    return out, None


def typowy(state: dict, rodzaj: str) -> dict | None:
    """Zmierzony typowy przebieg (mediana z ostatnich 12) dla podpowiedzi najtańszej godziny. None = obwodu nie ma albo jeszcze nic nie zmierzono."""
    all_ = [x for b in (state.get("biegi") or {}).values() if b.get("rodzaj") == rodzaj for x in b.get("lista") or []]
    last = sorted(all_, key=lambda x: x["od"])[-12:]
    if not last:
        return None
    n = max(1, round(statistics.median(len(x["profil"]) for x in last)))
    prof = [statistics.mean((x["profil"] + [0.0] * n)[k] for x in last) for k in range(n)]
    kwh, k = statistics.median(x["kwh"] for x in last), sum(prof)
    end = datetime.fromisoformat(last[-1]["od"]) + timedelta(minutes=last[-1]["min"])
    return {"kwh": round(kwh, 2), "min": round(statistics.median(x["min"] for x in last)), "profil": [round(p * kwh / k, 3) if k else 0.0 for p in prof],
            "przebiegi": len(all_), "pewny": len(all_) >= 3, "ostatni": end.strftime("%Y-%m-%dT%H:%M")}


def track_runs(client, store, rows: list[dict], now: datetime, tz) -> None:
    old, new = (store.obwody_copy().get("biegi") or {}), {}
    for r in rows:
        if kind(r)["typ"] != "cykl":
            continue
        b = old.get(r["encja"]) or {}
        since = max(datetime.fromisoformat(b["do"]) if b.get("do") else now - timedelta(days=9), now - timedelta(days=9))
        got, going = runs(power_5min(client, [r["encja"]], since, now, tz)[r["encja"]], now)
        seen = {x["od"]: x for x in [*(b.get("lista") or []), *got]}
        new[r["encja"]] = {"rodzaj": r["rodzaj"], "do": (going or now - GAP).strftime("%Y-%m-%dT%H:%M"), "lista": [seen[k] for k in sorted(seen)][-KEEP_RUNS:]}
    if new != old:
        store.obwody_update(biegi=new)


# ---------------------------------------------------------------- ostrzeżenia
ALERT_DAYS = 7
LEFT_ON = {"piekarnik", "plyta"}


def alerts(rows: list[dict], excl: dict, starts: list[datetime]) -> list[dict]:
    """Tylko trzy rzeczy, które da się rozpoznać pewnie (fałszywe alarmy zniechęcają): lodówka stanęła, coś stałego bierze wyraźnie więcej, coś zostało włączone."""
    out = []
    for r in rows:
        v = excl.get(r["encja"])
        if v is None or len(v) < (ALERT_DAYS + 2) * DAY:
            continue
        x = {"encja": r["encja"], "nazwa": r["nazwa"], "rodzaj": r["rodzaj"]}
        if kind(r)["typ"] == "stale":
            back = v[:len(v) - 2 * DAY]
            days = _daily(back[len(back) % DAY:])
            days = days[~np.isnan(days)]
            if len(days) < ALERT_DAYS:
                continue
            med, six = float(np.median(days)), v[-12:]
            if r["rodzaj"] in ("lodowka", "zamrazarka") and med >= 0.2 and not np.isnan(six).any() and six.sum() < 0.08 * med / 4:
                q = len(v)
                while q > 0 and not np.isnan(v[q - 1]) and v[q - 1] < 0.1 * med / DAY:
                    q -= 1
                if q > 0 and len(v) - q >= 12:
                    out.append({**x, "co": "stoi", "od": starts[q].strftime("%Y-%m-%dT%H:%M"), "zwykle": round(med, 2)})
                    continue
            a, b = _daily(v[-DAY:])[0], _daily(v[-2 * DAY:-DAY])[0]
            if a > max(1.6 * med, med + 0.5) and b > max(1.4 * med, med + 0.3):          # dwie doby z rzędu: pełna lodówka po zakupach to nie awaria
                out.append({**x, "co": "duzo", "kwh": round(float(a), 1), "zwykle": round(med, 1)})
        elif r["rodzaj"] in LEFT_ON:
            on = np.nan_to_num(v) > 0.05
            run, best, cur = 0, 0, 0
            while run < len(on) and on[len(on) - 1 - run]:
                run += 1
            for z in on[:len(on) - run]:
                cur = cur + 1 if z else 0
                best = max(best, cur)
            if run >= max(8, 1.5 * best):
                out.append({**x, "co": "wlaczone", "od": starts[len(v) - run].strftime("%Y-%m-%dT%H:%M"), "godz": run / 2})
    return out


def _n(v: float, pl: bool) -> str:
    s = f"{v:.1f}"
    return s.replace(".", ",") if pl else s


def alert_text(a: dict, lang: str) -> str:
    pl, n = lang == "pl", a["nazwa"]
    od = (a.get("od") or "")[11:16]
    if a["co"] == "stoi":
        return (f"{n} nie pobiera prądu od {od}. Sprawdź, czy działa i czy jest podłączona." if pl
                else f"{n} has used no electricity since {od}. Check that it is working and plugged in.")
    if a["co"] == "duzo":
        return (f"{n} zużywa wyraźnie więcej niż zwykle: {_n(a['kwh'], pl)} kWh w ostatniej dobie, a zwykle {_n(a['zwykle'], pl)} kWh. Tak jest już drugą dobę." if pl
                else f"{n} is using clearly more than usual: {_n(a['kwh'], pl)} kWh in the last 24 hours, usually {_n(a['zwykle'], pl)} kWh. This is the second day in a row.")
    return (f"{n} jest włączone od {od}, dłużej niż kiedykolwiek wcześniej. Sprawdź, czy nie zostało włączone przez pomyłkę." if pl
            else f"{n} has been on since {od}, longer than ever before. Check that it wasn't left on by mistake.")


# ---------------------------------------------------------------- w przebiegu eManagera
def gather(client, cache, devices: list[dict], starts: list[datetime], now: datetime, tz, load, pv, known: list[str]) -> dict | None:
    """Pomiary obwodów do tego przebiegu. known: moce auta i grzałki, które ten przebieg już pobrał. None = nie ma obwodów."""
    rows = rows_of(devices)
    if not rows:
        return None
    cat = {e: d["kategoria"] for d in devices if d.get("kategoria") in OWN.values() and (e := (d.get("encje") or {}).get("moc"))}
    more = [{"encja": e} for e in cat if e not in known]                          # pompa: jej pomiaru plan domu osobno nie pobiera
    keys = load_cache(client, cache, rows + more, starts, now, tz)
    kwh = {r["encja"]: cache.get(k, starts) for r, k in zip(rows, keys)}
    own = {e: (c, cache.get(e if e in known else key(e), starts)) for e, c in cat.items()}
    rows, twins = drop_twins(rows, kwh)
    rows = mark_same(rows, kwh, own)
    return {"blizniaki": twins, "rows": rows, "kwh": kwh, "excl": exclusive(rows, kwh), "own": own, "starts": list(starts), "keys": keys, "load": load.copy(), "pv": pv.copy()}


def visible(day: dict, ids: set[str], house: float | None) -> dict:
    """Zapisany dzień tak, jak widzi go dzisiejsza lista obwodów. Zużycie odznaczonego obwodu wraca do „reszty domu”, ale tylko tyle, ile
    naprawdę mieści się w zużyciu domu tego dnia: gdy ten sam prąd liczy już inny obwód, nic nie dochodzi. Suma dnia = dom."""
    out = {k: v for k, v in day.items() if k[0] == "@" or k in ids}
    gone = {k: v for k, v in day.items() if k not in out}
    if not gone:
        return out
    if house is None:                                         # bez licznika domu: to samo zużycie co w innym obwodzie = podwójny pomiar
        gone = {k: v for k, v in gone.items() if not any(abs(v[0] - o[0]) <= 0.05 * max(v[0], 0.2) for o in out.values())}
        room = sum(v[0] for v in gone.values())
    else:
        room = max(0.0, house - sum(v[0] for v in out.values()))
    kwh, p = sum(v[0] for v in gone.values()), sum(v[1] for v in gone.values())
    if kwh > 0 and room > 0:
        part, rest = min(1.0, room / kwh), out.get("@reszta") or [0.0, 0.0]
        out["@reszta"] = [round(rest[0] + part * kwh, 3), round(rest[1] + part * p, 2)]
    return out


def view(store, devices: list[dict] | None = None) -> dict:
    """Dane karty „Na co idzie prąd” w Raportach: lista (nazwy, podrzędność) i sumy dni. Zawsze według obecnej listy z Urządzeń, więc odznaczony
    obwód znika od razu, także z minionych dni. Zapisanych dni nie kasujemy: ponowne zaznaczenie przywraca historię."""
    s = store.obwody_copy()
    twins = {x["encja"] for x in s.get("blizniaki") or []}
    rows = [r for r in rows_of(devices) if counted(r) and r["encja"] not in twins] if devices is not None else s.get("lista") or []
    ids, sub = {r["encja"] for r in rows}, {r["encja"] for r in rows if r.get("nad")}
    house = {d: v.get("zu_kwh") for d, v in store.days_copy().items()}
    out = {}
    for d, day in (s.get("dni") or {}).items():
        h, inner = house.get(d), sum(v[0] for k, v in day.items() if k in sub)               # podobwody są już w obwodzie nadrzędnym
        out[d] = visible(day, ids, None if h is None else h + inner)
    return {"lista": [{k: r.get(k) for k in ("encja", "nazwa", "rodzaj", "nad")} for r in rows], "dni": out}


def after_run(client, store, g: dict | None, cfg, meter: dict | None, now: datetime, tz, failed: bool = False) -> dict | None:
    """Po przeliczeniu planu: zapisz koszty dni, przebiegi i ostrzeżenia. → skrót do wyniku (ostrzeżenia, podwójne liczenie)."""
    if not g:
        if store.obwody_copy().get("biegi") and not failed:    # obwody usunięte: zmierzone przebiegi zmywarki nie zostają w podpowiedziach
            store.obwody_update(biegi={})
        return None
    starts, rows, load, pv = g["starts"], g["rows"], g["load"], g["pv"]
    warn = alerts(rows, g["excl"], starts)
    n = min(len(starts), 8 * DAY)
    cut = lambda d: {k: v[-n:] for k, v in d.items()}                                    # noqa: E731
    price = slot_prices(starts[-n:], load[-n:], pv[-n:], cfg.tariff, meter, getattr(cfg, "battery_rt", None) or 0.85, cfg.battery_kwh)
    days = costs(starts[-n:], rows, cut(g["kwh"]), cut(g["excl"]), {k: (c, v[-n:]) for k, (c, v) in g["own"].items()}, load[-n:], price)
    whole = starts[-n].strftime("%Y-%m-%d") if starts[-n].hour or starts[-n].minute else None      # pierwsza doba okna bywa niepełna
    store.obwody_days({d: v for d, v in days.items() if d != whole}, (now - timedelta(days=1)).strftime("%Y-%m-%d"),
                      [{k: r.get(k) for k in ("encja", "nazwa", "rodzaj", "nad")} for r in rows if counted(r)], g.get("blizniaki") or [])
    track_runs(client, store, rows, now, tz)
    return {"ostrzezenia": [{**a, "tekst": {lg: alert_text(a, lg) for lg in ("pl", "en")}} for a in warn], "podwojne": too_much(rows, g["excl"], load),
            "raz": [x["co"] for x in g.get("blizniaki") or []]}
