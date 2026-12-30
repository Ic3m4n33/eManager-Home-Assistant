"""Falowniki naprawdę podłączone do Home Assistant.

Kolejność jest jedna i nie ma w niej zgadywania po nazwach:
  marka → jej integracja w rejestrze HA → urządzenie falownika w tej integracji → odczyty TYLKO z niego.
Gdy integracji nie ma – mówimy o tym. Gdy falowników jest kilka – wybiera użytkownik.
"""
from __future__ import annotations

import re

from .drivers import DRIVERS, _names, cloud, exact

_FAZA = re.compile(r"(system_grid_power|system_consumption_power|system_ac_loads)_l?[123]$")
_FOX = re.compile(r"(bat-soc|load-power|pv-power)$", re.I)
DEAD = (None, "", "unavailable", "unknown")


def prepare(reg: dict[str, dict]) -> dict[str, dict]:
    """Integracje, które nie opisują falownika wprost, sprowadzone do wspólnej postaci (integracja → urządzenie → klucz):
    • GivTCP i Sunsynk to dodatki wysyłające dane przez MQTT – w HA widać „mqtt”. Poznajemy je po producencie / modelu
      urządzenia, a encje jednego falownika (GivTCP rozkłada je na kilka urządzeń) łączy numer w stałym identyfikatorze.
    • SolarEdge daje falownikowi, baterii i licznikowi te same klucze („dc_power”) – rozróżnia je rodzaj urządzenia.
    • ESPHome: stałym kluczem jest nazwa czujnika z konfiguracji płytki."""
    mqtt = {"givtcp": lambda r: "givenergy" in str(r.get("producent")).lower(),
            "sunsynk": lambda r: "inverter (**" in str(r.get("model")).lower()}
    for name, mine in mqtt.items():
        rows = [r for r in reg.values() if r.get("platforma") == "mqtt" and mine(r) and r.get("uid")]
        heads = [(str(r["uid"])[:-len("_pv_power")], r) for r in rows if str(r["uid"]).lower().endswith("_pv_power")]
        for head, main in heads:                             # każdy falownik ma dokładnie jedną sumę mocy paneli
            no = head.split("_")[-1]
            for r in rows:
                if str(r["uid"]).startswith(head + "_"):
                    r.update(platforma=name, urzadzenie=head, klucz=str(r["uid"])[len(head) + 1:].lower(), via="",
                             nazwa_urz=" ".join(x for x in (main.get("model"), no) if x) if name == "givtcp" else r.get("nazwa_urz"))
    kind: dict[str, str] = {}
    se = [r for r in reg.values() if r.get("platforma") == "solaredge_modbus_multi"]
    for r in se:
        for end, k in (("_battery_soe", "b1"), ("_meter_events", "m1"), ("_temp_sink", "i1")):
            if str(r.get("uid")).endswith(end):
                kind[r["urzadzenie"]] = k
    for r in se:
        for end, key in (("_battery_soe", "state_of_energy"), ("_battery_soh", "state_of_health"), ("_avg_temp", "temperature"),
                         ("_dc_power", "dc_power"), ("_ac_power", "ac_power"), ("_status", "status")):
            if (k := kind.get(r["urzadzenie"])) and str(r.get("uid")).endswith(end):
                r["klucz"] = f"{k}_{key}"
    # Victron: moc sieci i zużycie osobno dla faz. Przy jednej fazie to jest cała moc; przy trzech potrzebna jest suma (pomocnik).
    fazy: dict[tuple, list[dict]] = {}
    for r in reg.values():
        if r.get("platforma") in ("victron_gx", "victron_mqtt") and (m := _FAZA.search(str(r.get("uid")).lower())):
            fazy.setdefault((r.get("wpis"), r["urzadzenie"], m[1]), []).append(r)
    for (_, _, base), rows in fazy.items():
        if len(rows) == 1:
            rows[0]["klucz"] = base + "_total"
    for r in reg.values():
        uid = str(r.get("uid"))
        if r.get("platforma") == "alphaess" and " - " in uid:     # „<wpis>_<numer> - Instantaneous Battery SOC”
            r["klucz"] = uid.rsplit(" - ", 1)[-1].strip().lower().replace(" ", "_")
        elif r.get("platforma") == "fronius_modbus" and re.search(r"_meter_\d+_power$", uid):      # numer licznika to jego adres Modbus
            r["klucz"] = "meter_power"
        elif r.get("platforma") == "foxess" and (m := _FOX.search(uid)):      # „<numer>pv-power”
            r["klucz"] = m[1].lower()
    for r in reg.values():
        if r.get("platforma") == "esphome" and str(r.get("uid")).count("-") >= 2:
            r["klucz"] = str(r["uid"]).rsplit("-", 1)[-1].lower()
    return reg


def by_platform() -> dict[str, list[str]]:
    """integracja HA → sterowniki, które z niej korzystają (solax_modbus obsługuje i Solisa, i SolaX)."""
    out: dict[str, list[str]] = {}
    for key, d in DRIVERS.items():
        if d.get("kat", "falownik") == "falownik":
            for p in d.get("integracja") or []:
                out.setdefault(p, []).append(key)
    return out


def brand_from(brands: list[str], text: str, maker: str = "") -> str:
    """Wspólna integracja kilku marek: rozstrzyga producent / model urządzenia z rejestru HA.
    Inny producent (solax_modbus obsługuje też Growatta, Sofara…) → „obcy” (pola wskazuje użytkownik), a nie „pewnie Solis”."""
    if len(brands) > 1:
        t = text.lower().replace("solax_modbus", " ")        # nazwa integracji nic nie mówi o marce falownika
        for b in brands:
            if b.split("_")[0] in t:
                return b
        if maker:
            return "obcy"
    return brands[0]


def keys(e: dict) -> list[str]:
    return list(dict.fromkeys([x.lower() for x in (e.get("klucz") or "", e.get("uid") or "") if x] + _names(e["id"])))


def _has(es: list[dict], brands: list[str], role: str) -> bool:
    units = ("%",) if role == "bateria_procent" else ("W", "kW")
    return any(e["domena"] == "sensor" and e.get("jednostka") in units and exact(b, role, keys(e)) for e in es for b in brands)


def find(entities: list[dict]) -> list[dict]:
    """Lista falowników: {id, marka, integracja, nazwa, model, dziala, calosc, ids}.
    Bateria należy do swojego falownika; licznik i moduł komunikacji są wspólne dla falowników z tego samego wpisu."""
    out = []
    for plat, brands in by_platform().items():
        mine = [e for e in entities if (e.get("platforma") or "").lower() == plat]
        if not mine:
            continue
        sure = any(DRIVERS[b].get("pewne") or DRIVERS[b].get("mieszana") for b in brands)  # integracja nie tylko do falowników (ESPHome)
        aux = tuple(w for b in brands for w in DRIVERS[b].get("wspolne") or [])
        devs: dict[str, list[dict]] = {}
        for e in mine:
            devs.setdefault(e.get("urzadzenie") or "", []).append(e)
        entry = {d: es[0].get("wpis") or "" for d, es in devs.items()}
        via = {d: es[0].get("via") or "" for d, es in devs.items()}
        main_role = DRIVERS[brands[0]].get("glowny") or "moc_pv"          # SolisCloud nie ma sumy mocy paneli
        mains = [d for d, es in devs.items() if _has(es, brands, main_role)
                 and (not sure or _has(es, brands, "bateria_procent"))
                 and not (aux and any((e.get("klucz") or "").startswith(aux) for e in es))]
        if sure:
            devs = {d: devs[d] for d in mains}
        # urządzenie z odczytami całej instalacji (Huawei EMMA, Sigenergy „plant”) obok pojedynczych falowników
        whole = {m for m in mains if all(_has(devs[m], brands, r) for r in ("bateria_procent", "zuzycie_domu"))
                 and any(o != m and entry[o] == entry[m] and not _has(devs[o], brands, "zuzycie_domu") for o in mains)}
        for w in whole:
            subs = [m for m in mains if m not in whole and entry[m] == entry[w]]
            if len(subs) == 1:                               # jeden falownik = to samo co całość
                mains.remove(subs[0])
        groups: dict[str, list[str]] = {m: [m] for m in mains}
        for d in devs:
            if d in groups:
                continue
            p, seen = via[d], set()
            while p and p not in groups and p not in seen:
                seen.add(p)
                p = via.get(p, "")
            own = _has(devs[d], brands, "bateria_procent") or _has(devs[d], brands, "moc_baterii")
            for m in ([p] if own and p in groups else [m for m in mains if entry[m] == entry[d] and not (own and m in whole)]):
                groups[m].append(d)
        if not mains and not sure:                                        # nie widać mocy paneli → cały wpis integracji to jeden falownik
            for d in devs:
                groups.setdefault("wpis:" + (entry[d] or plat), []).append(d)
        for gid, ds in groups.items():
            es = [e for d in ds for e in devs[d]]
            head = devs[ds[0]][0]
            text = " ".join(str(e.get("pochodzenie") or "") + " " + str(e.get("nazwa_urz") or "") + " " + e["id"] for e in es)
            b = brand_from(brands, text, head.get("producent") or "")
            out.append({"id": plat + "|" + gid, "marka": b, "marki": ["obcy", "inny"] if b == "obcy" else brands, "integracja": plat,
                        "nazwa": head.get("nazwa_urz") or "", "model": head.get("model") or "", "producent": head.get("producent") or "",
                        "calosc": gid in whole or "gateway" in str(head.get("model")).lower(), "dziala": any(e["domena"] == "sensor" and e.get("stan") not in DEAD for e in es),
                        "ids": {e["id"] for e in es}})
    return sorted(out, key=lambda u: (cloud(u["marka"]), not u["calosc"], u["marka"], u["nazwa"], u["id"]))      # chmura na końcu


# integracje, w których jeden wpis to wiele niezwiązanych urządzeń – tam falownikiem jest pojedyncze urządzenie
SHARED = {"mqtt", "esphome", "zha", "matter", "zwave_js", "tuya", "localtuya", "smartthings", "deconz", "homekit_controller"}
NOT_HERE = {"template", "group", "utility_meter", "integration", "derivative", "statistics", "min_max", "threshold", "filter", "sql", "rest",
            "mobile_app", "backup", "hassio", "sun", "person", "energy", "forecast_solar", "solcast_solar", "open_meteo_solar_forecast", "systemmonitor"}


def others(entities: list[dict]) -> list[dict]:
    """Falowniki z integracji, których eManager nie zna: urządzenia, które HA opisuje mocą (W) i baterią (%) albo mocą
    i energią. Żadnej listy marek – liczy się to, co HA mówi o czujnikach. „pewne” = jest bateria i moc."""
    known, groups = set(by_platform()), {}
    for e in entities:
        p = (e.get("platforma") or "").lower()
        if p and p not in known and p not in NOT_HERE and e.get("urzadzenie"):
            groups.setdefault((p, e["urzadzenie"] if p in SHARED else e.get("wpis") or e["urzadzenie"]), []).append(e)
    out = []
    for (p, gid), es in groups.items():
        def has(rows, cls, units):
            return sum(1 for e in rows if e["domena"] == "sensor" and (e.get("klasa") or "").lower() == cls and e.get("jednostka") in units)
        devs: dict[str, list[dict]] = {}
        for e in es:
            devs.setdefault(e["urzadzenie"], []).append(e)
        full = [d for d, r in devs.items() if has(r, "battery", ("%",)) and has(r, "power", ("W", "kW"))]
        for key, rows in ([(d, devs[d]) for d in full] if len(full) > 1 else [(gid, es)]):     # kilka kompletnych = kilka falowników
            batt, pw, en = has(rows, "battery", ("%",)), has(rows, "power", ("W", "kW")), has(rows, "energy", ("kWh", "Wh", "MWh"))
            if not (batt and pw or pw >= 2 and en):
                continue
            head = next((e for e in rows if (e.get("klasa") or "").lower() == "power"), rows[0])
            out.append({"id": p + "|" + key, "marka": "obcy", "marki": ["obcy", "inny"], "integracja": p, "nazwa": head.get("nazwa_urz") or "",
                        "model": head.get("model") or "", "producent": head.get("producent") or "", "calosc": False, "pewne": bool(batt and pw),
                        "dziala": any(e["domena"] == "sensor" and e.get("stan") not in DEAD for e in rows), "ids": {e["id"] for e in rows}})
    return sorted(out, key=lambda u: (not u["pewne"], u["nazwa"], u["id"]))


def _group(entities: list[dict], dev: str) -> list[dict]:
    """Urządzenie + to, co do niego należy: podrzędne (via) i – w zwykłej integracji – reszta tego samego wpisu."""
    head = next((e for e in entities if e.get("urzadzenie") == dev), None)
    if not head:
        return []
    via = {e["urzadzenie"]: e.get("via") or "" for e in entities if e.get("urzadzenie")}
    ids = {dev}
    for _ in range(4):
        ids |= {d for d, v in via.items() if v in ids}
    p = head.get("platforma")
    return [e for e in entities if e.get("platforma") == p and (e.get("urzadzenie") in ids
            or p not in SHARED and head.get("wpis") and e.get("wpis") == head["wpis"])]


def by_device(entities: list[dict], unit: str | None) -> dict | None:
    """Falownik wskazany przez użytkownika po nazwie urządzenia („integracja|dev:id”)."""
    if not unit or "|dev:" not in unit or not (es := _group(entities, unit.split("|dev:", 1)[1])):
        return None
    head = next(e for e in es if e.get("urzadzenie") == unit.split("|dev:", 1)[1])
    return {"id": unit, "marka": "obcy", "marki": ["obcy", "inny"], "integracja": head.get("platforma") or "", "nazwa": head.get("nazwa_urz") or "",
            "model": head.get("model") or "", "producent": head.get("producent") or "", "calosc": False,
            "dziala": any(e["domena"] == "sensor" and e.get("stan") not in DEAD for e in es), "ids": {e["id"] for e in es}, "_dev": head["urzadzenie"]}


def full_names(units: list[dict], entities: list[dict]) -> list[dict]:
    """Pełna nazwa. Gdy w HA są dwa urządzenia o tej samej nazwie, dokładamy to, czym NAPRAWDĘ się różnią:
    model, pokój, numer seryjny, a na końcu początek nazw encji (ten zawsze jest inny)."""
    by = {e["id"]: e for e in entities}
    groups: dict[str, list[dict]] = {}
    for u in units:
        u["pelna"] = u["nazwa"] or u["model"] or u["integracja"]
        groups.setdefault(u["pelna"].strip().lower(), []).append(u)

    def start(u):
        ids = sorted(i.split(".", 1)[1] for i in u["ids"] if i.startswith("sensor.")) or sorted(u["ids"])
        a, b, n = ids[0], ids[-1], 0
        while n < min(len(a), len(b)) and a[n] == b[n]:
            n += 1
        return (a[:n] if n > 2 else a).strip("_")
    for same in groups.values():
        if len(same) < 2:
            continue
        for u in same:
            e = next((by[i] for i in u["ids"] if by[i].get("nazwa_urz") == u["nazwa"]), None) or by[next(iter(u["ids"]))]
            sn = e.get("sn") or ""
            u["_roznice"] = [u["model"], e.get("pokoj") or "", ("SN " + sn) if sn else "", start(u), u["id"][-6:]]
        for k in range(5):
            vals = [u["_roznice"][k] for u in same]
            if len(set(vals)) > 1:
                for u, v in zip(same, vals):
                    u["pelna"] += f" ({v})" if v else ""
                if len({u["pelna"] for u in same}) == len(same):
                    break
    return units


def search_list(entities: list[dict]) -> list[dict]:
    """Do pola „wpisz nazwę z Home Assistant”: każde urządzenie z pomiarem mocy albo procentem baterii."""
    units, out, seen = find(entities) + others(entities), [], set()
    heads: dict[str, dict] = {}
    for e in entities:
        p, d = (e.get("platforma") or "").lower(), e.get("urzadzenie")
        if d and p not in NOT_HERE and e["domena"] == "sensor" and e.get("jednostka") in ("W", "kW", "%"):
            if e["jednostka"] != "%" or (e.get("klasa") or "") == "battery":
                heads.setdefault(d, e)
    for d, e in heads.items():
        u = next((x for x in units if e["id"] in x["ids"]), None) or by_device(entities, f"{e['platforma']}|dev:{d}")
        if u and u["id"] not in seen:
            seen.add(u["id"])
            out.append(u)
    return [public(u) for u in sorted(full_names(out, entities), key=lambda u: u["pelna"].lower())]


TITLES = {"solax_modbus": "SolaX Inverter Modbus", "solis_modbus": "Solis Modbus", "esphome": "ESPHome", "solarman": "Solarman", "huawei_solar": "Huawei Solar",
          "givtcp": "GivTCP (MQTT)", "sunsynk": "Sunsynk (MQTT)", "foxess_modbus": "FoxESS Modbus", "solaredge_modbus_multi": "SolarEdge Modbus Multi",
          "solaredge_modbus": "SolarEdge Modbus", "solis": "Solis Inverter (SolisCloud)", "sigen": "Sigenergy ESS", "sigenergy": "Sigenergy", "powerwall": "Tesla Powerwall",
          "lxp_modbus": "LuxPower Inverter (Modbus)", "eg4_web_monitor": "EG4 Web Monitor", "growatt_modbus": "Growatt Modbus", "growatt_server": "Growatt (chmura / cloud)",
          "victron_gx": "Victron GX", "victron_mqtt": "Victron MQTT", "victron": "Victron (Modbus)", "fronius": "Fronius", "fronius_modbus": "Fronius Modbus", "tesla_fleet": "Tesla Fleet",
          "teslemetry": "Teslemetry", "tessie": "Tessie", "enphase_envoy": "Enphase Envoy", "alphaess_modbus": "AlphaESS Modbus", "alphaess": "Alpha ESS (chmura / cloud)",
          "anker_x1": "Anker SOLIX X1", "ep_cube": "EP Cube", "hanchuess": "Hanchuess", "kostal_plenticore": "Kostal Plenticore", "foxess": "FoxESS (chmura / cloud)"}


def connections(entities: list[dict], names: dict[str, str] | None = None) -> list[dict]:
    """Czym falowniki są połączone z HA w TYM domu: [{integracja, nazwa, pewne, falowniki}]."""
    out: dict[str, dict] = {}
    for u in full_names(find(entities) + others(entities), entities):
        p = u["integracja"]
        c = out.setdefault(p, {"integracja": p, "nazwa": (names or {}).get(p) or TITLES.get(p) or p.replace("_", " ").capitalize(), "pewne": False, "falowniki": []})
        if p in ("givtcp", "sunsynk"):
            c["nazwa"] = TITLES[p]
        c["pewne"] = c["pewne"] or u.get("pewne", True)
        c["falowniki"].append(public(u))
    return sorted(out.values(), key=lambda c: (not c["pewne"], c["nazwa"].lower()))


def public(u: dict) -> dict:
    return {k: v for k, v in u.items() if k != "ids" and k[0] != "_"} | {"ile": len(u["ids"]), "pelna": u.get("pelna") or u["nazwa"]}


def scope(brand: str, entities: list[dict], unit: str | None = None, used=()) -> dict | None:
    """Z których encji wolno brać odczyty tej marki. None = nie da się tego sprawdzić (brak rejestru albo marka bez
    własnej integracji). „used” = encje już zapisane w urządzeniu – wskazują, o który falownik chodzi."""
    plats = (DRIVERS.get(brand) or {}).get("integracja")
    if not (plats or brand in ("inny", "obcy")) or not any(e.get("platforma") for e in entities):
        return None
    known = find(entities)
    mine = by_device(entities, unit) if brand in ("inny", "obcy") else None
    allu = full_names(known + ([mine] if mine else others(entities) if brand in ("inny", "obcy") else []), entities)
    mine = [u for u in allu if brand in u["marki"]]
    if not plats and not mine:
        return None
    plats = plats or [mine[0]["integracja"]]
    res = {"falowniki": [public(u) for u in mine], "inne": [public(u) for u in known if u not in mine],
           "jednostka": None, "ids": set(), "integracja": plats[0]}
    if not mine:
        return res | {"stan": "brak_integracji"}
    pick = next((u for u in mine if u["id"] == unit), None)
    if pick is None:
        hits = sorted(((len(u["ids"] & set(used)), i) for i, u in enumerate(mine)), reverse=True)
        if len(mine) == 1:
            pick = mine[0]
        elif hits[0][0] > hits[1][0]:
            pick = mine[hits[0][1]]
    if pick is None:
        return res | {"stan": "wybierz"}
    return res | {"stan": "ok" if pick["dziala"] else "nie_odpowiada", "jednostka": pick["id"], "ids": pick["ids"],
                  "integracja": pick["integracja"]}
