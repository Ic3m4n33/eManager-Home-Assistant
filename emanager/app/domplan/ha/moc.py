"""Moc ładowania i rozładowania w falownikach z własnym sterownikiem (GivEnergy, Deye / Sunsynk, Huawei, Fox ESS, SolarEdge,
Sigenergy) – karta „Prąd baterii” i limity dla planu. Solis i SolaX obsługuje apply.py (amp_fields, set_amps).

Każda integracja ma inną nazwę i jednostkę (A, W, kW, %). Klucze, jednostki i zakresy sprawdzone w kodzie integracji
(grudzień 2026), nie na żywym sprzęcie. Encje bierzemy wyłącznie z falownika wybranego przez użytkownika.

„pewny” = zakres encji to prawdziwe maksimum TEGO falownika (Huawei i GivTCP czytają je z urządzenia). U pozostałych
zakres jest wspólny dla wielu modeli (np. Deye 0–240 A, Sigenergy 0–100 kW), więc nie proponujemy „Maksimum”, a przy
podnoszeniu wartości interfejs każe sprawdzić dane baterii.
"""
from __future__ import annotations

from datetime import datetime

from .apply import ApplyError, _fmt, _num, _same, _trace
from .sterowniki import find

CO = {"siec": {"pl": "Ładowanie z sieci w tanich godzinach", "en": "Charging from the grid in cheap hours"},
      "ladowanie": {"pl": "Ładowanie z sieci i słońca", "en": "Charging from grid and solar"},
      "rozladowanie": {"pl": "Zasilanie domu z baterii", "en": "Powering the house from the battery"}}
# marka → (pewny zakres, [(pole, klucze encji, jednostka)], tolerancja odczytu w jednostce pola)
# Marki z marki.py: mocy ładowania i rozładowania eManager tu nie zmienia (część integracji jej nie udostępnia, w Froniusie używa
# tych samych limitów samo sterowanie). Karta mówi wtedy, gdzie to zrobić.
BEZ_KARTY = {"luxpower", "growatt_modbus", "victron_gx", "fronius", "fronius_modbus", "tesla_cloud", "enphase", "alphaess_modbus", "anker_x1", "ep_cube", "hanchu"}
POLA = {
    "deye_solarman": (False, [
        ("siec", ("battery_grid_charging_current", "timed_charge_current"), "A"), ("siec", ("program_charge_power",), "W"),
        ("siec", ("timed_charging_power",), "%"),
        ("ladowanie", ("battery_max_charging_current", "battery_max_charge_current"), "A"),
        ("rozladowanie", ("battery_max_discharging_current", "battery_max_discharge_current"), "A")], 0.6),
    "sunsynk_kellerza": (False, [
        ("siec", ("grid_charge_battery_current",), "A"), ("ladowanie", ("battery_max_charge_current",), "A"),
        ("rozladowanie", ("battery_max_discharge_current",), "A")], 0.6),
    "huawei_solar": (True, [
        ("siec", ("storage_power_of_charge_from_grid",), "W"), ("ladowanie", ("storage_maximum_charging_power",), "W"),
        ("rozladowanie", ("storage_maximum_discharging_power",), "W")], 5),
    # GivTCP zamienia waty na całe procenty pojemności baterii, więc falownik pokaże wartość trochę inną niż wpisana
    "givenergy_givtcp": (True, [("ladowanie", ("battery_charge_rate",), "W"), ("rozladowanie", ("battery_discharge_rate",), "W")], 300),
    # Solis przez chmurę: „siec” to prąd slotu 1, pozostałe dwa to granice baterii w falowniku (całe ampery)
    "solis_cloud": (False, [("siec", ("slot1_charge_current", "slot1_charge_current_v1"), "A"), ("ladowanie", ("battery_max_charge_current",), "A"),
                            ("rozladowanie", ("battery_max_discharge_current",), "A")], 0.6),
    "foxess_modbus": (False, [("ladowanie", ("max_charge_current",), "A"), ("rozladowanie", ("max_discharge_current",), "A")], 0.15),
    "solaredge_modbus": (False, [("ladowanie", ("storage_charge_limit",), "W"), ("rozladowanie", ("storage_discharge_limit",), "W")], 5),
    "sigenergy": (False, [("ladowanie", ("plant_ess_max_charging_limit",), "kW"), ("rozladowanie", ("plant_ess_max_discharging_limit",), "kW")], 0.02),
}
TOP = {"A": 300, "W": 30000, "kW": 100, "%": 100}      # rozsądny sufit, gdy integracja podaje absurdalny zakres
UWAGI = {
    "sigenergy": {"pl": "Włącz w Home Assistant encje „ESS Max Charging Limit” i „ESS Max Discharging Limit” – integracja domyślnie je wyłącza.",
                  "en": "Enable the “ESS Max Charging Limit” and “ESS Max Discharging Limit” entities in Home Assistant – the integration has them off by default."},
    "solaredge_modbus": {"pl": "SolarEdge pozwala zmienić te limity tylko wtedy, gdy bateria jest w trybie „Remote Control” (np. gdy eManager ładuje z sieci).",
                         "en": "SolarEdge lets you change these limits only while the battery is in “Remote Control” (for example while eManager charges from the grid)."},
    "solis_cloud": {"pl": "Zmiana prądu wymaga integracji „Solis Cloud Control” (HACS) dla tego samego falownika.",
                    "en": "Changing the current needs the “Solis Cloud Control” integration (HACS) for the same inverter."},
    "huawei_solar": {"pl": "Włącz zmianę ustawień (uprawnienia do zapisu) w opcjach integracji Huawei Solar.",
                     "en": "Enable settings changes (write access) in the Huawei Solar integration's options."},
}
BRAK = {"pl": "Nie widzę w tym falowniku encji do zmiany mocy baterii. Sprawdź w Home Assistant, czy nie są wyłączone.",
        "en": "I can't see entities for changing battery power on this inverter. Check in Home Assistant whether they are disabled."}


def fields(brand: str, es: list[dict] | None, states: dict) -> list[dict]:
    """→ pola karty: {rola, encja, co, teraz (None = bez limitu), min, max, krok, jedn, pewny, wolne (można zmienić teraz)}."""
    sure, defs, tol = POLA.get(brand, (False, [], 0))
    out: list[dict] = []
    for role, keys, unit in defs:
        if any(f["rola"] == role for f in out):
            continue
        e = next((x for x in (find(es or [], k, ("number",)) for k in keys) if x), None)
        if e is None:
            continue
        st = states.get(e["id"]) or {}
        a, uom = st.get("attributes") or {}, (st.get("attributes") or {}).get("unit_of_measurement")
        if uom in ("W", "kW") and unit in ("W", "kW"):      # użytkownik mógł zmienić jednostkę encji w HA
            unit = uom
        elif uom and uom != unit:
            continue                                        # inna jednostka, niż znamy – nie zgadujemy
        s = str(st.get("state"))
        out.append({"rola": role, "encja": e["id"], "co": CO[role], "jedn": unit, "teraz": _num(st.get("state")) if s not in ("unknown", "unavailable") else None,
                    "min": max(0.0, _num(a.get("min")) or 0.0), "max": min(TOP[unit], _num(a.get("max")) or TOP[unit]),
                    "krok": _num(a.get("step")) or (0.1 if unit == "kW" else 1.0), "pewny": sure and _num(a.get("max")) is not None,
                    "tol": tol * (0.001 if unit == "kW" and brand != "sigenergy" else 1), "wolne": bool(st) and s != "unavailable"})
    return out


def note(brand: str, fs: list[dict]) -> dict | None:
    """Co zrobić, gdy pól nie ma albo nie da się ich teraz zmienić."""
    if brand in BEZ_KARTY:
        return {"pl": "Moc ładowania i rozładowania tej marki zmienisz w aplikacji falownika. Tu wpisz tylko, ile falownik potrafi, żeby plan liczył poprawnie.",
                "en": "Change this brand's charge and discharge power in the inverter's app. Here, just enter what the inverter can do, so the plan is right."}
    if brand not in POLA or (fs and all(f["wolne"] for f in fs)):
        return None
    return UWAGI.get(brand, BRAK)


SET_WINS = 0.97        # ustawiony prąd wygrywa, dopóki moc falownika nie jest niższa o więcej niż 3 %


def bounds(cfg, inv: dict, states: dict) -> dict:
    """Granice, których nie zmienia ustawiony prąd: moc AC falownika (W) i ile teraz przyjmie / odda bateria (BMS, A)."""
    def amps(role):
        a = _num((states.get(inv.get(role) or "") or {}).get("state"))
        return a if a is not None and a >= 5 else None      # chwilowe 0 A (np. grzanie ogniw) to nie granica
    ac, grid = getattr(cfg, "inverter_ac_w", None), getattr(cfg, "grid_charge_max_w", None)
    return {"ac_w": float(ac or 3000), "ac_domyslne": not ac, "siec_w": float(grid or ac or 3000), "siec_wpisane": grid, "bms_lad_a": amps("bms_limit_ladowania"), "bms_rozl_a": amps("bms_limit_rozladowania")}


def charge_limit(cfg, inv: dict, states: dict) -> tuple[float, float] | None:
    """Ile falownik da na ładowanie z sieci: (A, W). Liczy się prąd ustawiony w falowniku (np. 62,5 A). Moc falownika tylko
    wtedy, gdy jest wyraźnie niższa – inaczej wynik skakałby razem z napięciem baterii. Ta sama reguła co w Urządzeniach (ampReal)."""
    def num(role):
        return _num((states.get(inv.get(role) or "") or {}).get("state"))
    v, a, ac = num("napiecie_baterii"), num("prad_ladowania_tou"), bounds(cfg, inv, states)["siec_w"]
    if v is None or not 20 <= v <= 1000:
        return None
    return (a, a * v) if a and a * v * SET_WINS <= ac else (round(ac / v), ac)


def _watts(f: dict, volts: float | None) -> float | None:
    if not f["teraz"] or f["jedn"] == "%":
        return None                                         # 0 albo brak limitu: planu nie ograniczamy
    if f["jedn"] == "A":
        v = 51.2 if volts and 40 <= volts <= 60 else volts if volts and 60 < volts <= 1000 else None
        return f["teraz"] * v if v else None
    return f["teraz"] * (1000 if f["jedn"] == "kW" else 1)


def limits(fs: list[dict], volts: float | None, own_ch: float | None, own_dis: float | None) -> tuple[dict, dict]:
    """→ (do BatterySpec, do SiteSpec). own_* = moc wpisana w ustawieniach (puste = None). Gdy zakres jest pewny, a pole
    w ustawieniach puste, bierzemy moc z falownika (także większą niż domyślne 3200 W); inaczej tylko obniżamy."""
    bat, site = {}, {}
    for f in fs:
        w = _watts(f, volts)
        if not w:
            continue
        if f["rola"] == "siec":
            site["tou_charge_w"] = round(w)
            continue
        key, own = ("max_charge_w", own_ch) if f["rola"] == "ladowanie" else ("max_discharge_w", own_dis)
        bat[key] = round(w) if f["pewny"] and not own else round(min(w, own or 3200))
    return bat, site


def set_power(client, store, fs: list[dict], want: dict, now: datetime, verify: bool = True, slow: bool = False) -> dict:
    """Wartości wpisane przez użytkownika ({pole: liczba}) – sprawdzone wszystkie, zanim zapiszemy pierwszą."""
    from . import sterowniki as SW
    from .ev import _entry
    have, todo = {f["rola"]: f for f in fs}, []
    for role, v in (want or {}).items():
        f, x = have.get(role), _num(v)
        if f is None or not f["wolne"]:
            raise ApplyError("Tego ustawienia nie da się teraz zmienić w tym falowniku.", "This setting can't be changed on this inverter right now.")
        if x is None or not f["min"] <= x <= f["max"]:
            raise ApplyError(f"{f['co']['pl']}: podaj od {_fmt(f['min'])} do {_fmt(f['max'])} {f['jedn']}.",
                             f"{f['co']['en']}: enter {_fmt(f['min'])} to {_fmt(f['max'])} {f['jedn']}.")
        x = min(f["max"], round(round(x / f["krok"]) * f["krok"], 3))
        if not _same(x, f["teraz"]):
            todo.append((f, x))
    if not todo:
        raise ApplyError("Nic do zmiany – takie wartości są już w falowniku.", "Nothing to change – the inverter already has these values.", 409)
    recs = []
    for f, x in todo:
        rec = {"rola": "moc_" + f["rola"], "co": {lg: f"{t} ({f['jedn']})" for lg, t in f["co"].items()}, "encja": f["encja"],
               "bylo": f["teraz"], "ustaw": x, "tol": f["tol"], "stan": "wyslane"}
        try:
            client.inverter_call("number", "set_value", {"entity_id": f["encja"], "value": int(x) if float(x).is_integer() else x}, confirmed=True,
                                 **({"timeout": SW.CLOUD_TIMEOUT_S} if slow else {}))
        except Exception as ex:  # noqa: BLE001
            rec.update(stan="wyslane" if slow and SW.lost_answer(ex) else "blad", blad=str(ex)[:200])
        recs.append(rec)
    entry = _entry("przycisk", recs, now, dev="falownik")
    entry["reczne"] = True
    entry["opis"] = {lg: "; ".join(f"{r['co'][lg]}: {'–' if r['bylo'] is None else _fmt(r['bylo'])} → {_fmt(r['ustaw'])}" for r in recs) for lg in ("pl", "en")}
    if any(r["stan"] == "blad" for r in recs):
        entry["wynik"] = "blad"
    store.add_write(entry)
    _trace(client, store, entry)
    if verify and any(r["stan"] == "wyslane" for r in recs):
        import threading

        from .apply import verify_writes
        threading.Thread(target=verify_writes, args=(client, store, entry["id"]), kwargs={"timeout": 60.0 * SW.CLOUD_PENDING_MIN, "every": 30.0, "first": 60.0 * SW.CLOUD_SETTLE_MIN} if slow else {"timeout": 240.0, "every": 5.0},
                         daemon=True).start()
    return entry


def read(client, brand: str, devices: list[dict], states: dict) -> list[dict]:
    from .sterowniki import inverter_entities, registry
    return fields(brand, inverter_entities(brand, devices, states, registry(client)), states) if brand in POLA else []
