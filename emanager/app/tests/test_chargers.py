"""Zappi, Ohme, Wallbox i Hypervolt przez ich własne integracje: rozpoznanie w cudzym domu i bezpieczne sterowanie."""
from datetime import datetime, time, timedelta
from types import SimpleNamespace as NS

import pytest

from domplan.ha import devices as DV
from domplan.ha import drivers as DR
from domplan.ha import ev as EV
from domplan.ha import ladowarki as LA
from domplan.ha.client import HAClient, HAError
from domplan.ha.store import Store

NOC, DZIEN = datetime(2026, 6, 10, 2), datetime(2026, 6, 10, 13)
# (domena, stały klucz tłumaczenia, unikalny numer, jednostka, stan) – ze źródeł integracji
BOX = {
    "zappi": ("myenergi", [("sensor", None, "abc-1234-power-ct_internal_load", "W", "0"), ("sensor", None, "abc-1234-overall_status", None, "Paused"),
                           ("sensor", None, "abc-1234-sta", None, "Paused"), ("sensor", None, "abc-1234-plug_status", None, "EV Connected"),
                           ("select", None, "abc-1234-charge_mode", None, "Fast"), ("select", "phase_setting", "abc-1234-phase_setting_select", None, "1"),
                           ("sensor", None, "abc-1234-charge_added", "kWh", "1.2"), ("number", None, "abc-1234-minimum_green_level", "%", "50")]),
    "ohme": ("ohme", [("sensor", "status", "sn1_status", None, "plugged_in"), ("sensor", None, "sn1_power", "kW", "0"), ("sensor", None, "sn1_current", "A", "0"),
                      ("sensor", "vehicle_battery", "sn1_battery", "%", "44"), ("select", "charge_mode", "sn1_charge_mode", None, "smart_charge"),
                      ("select", "vehicle", "sn1_vehicle", None, "Kia"), ("number", "target_percentage", "sn1_target_percentage", "%", "80"), ("sensor", None, "sn1_energy", "Wh", "900")]),
    "wallbox": ("wallbox", [("sensor", "charging_power", "charging_power-99", "kW", "0"), ("sensor", "max_available_power", "max_available_power-99", "A", "32"),
                            ("sensor", "status_description", "status_description-99", None, "Paused"), ("sensor", "added_energy", "added_energy-99", "kWh", "3"),
                            ("sensor", "max_charging_current", "max_charging_current-99", "A", "32"), ("number", "maximum_charging_current", "max_charging_current-99", "A", "32"),
                            ("number", "maximum_icp_current", "icp_max_current-99", "A", "40"), ("switch", "pause_resume", "paused-99", None, "off"), ("sensor", "state_of_charge", "state_of_charge-99", "%", "50")]),
    "hypervolt": ("hypervolt_charger", [("sensor", None, "77_EV_Power", "W", "0"), ("sensor", None, "77_Session_Power", "W", "0"), ("sensor", None, "77_House_Power", "W", "300"),
                                        ("sensor", None, "77_charging_readiness", None, "Ready"), ("binary_sensor", None, "77_car_plugged", None, "on"), ("select", None, "77_charge_mode", None, "Boost"),
                                        ("select", None, "77_activation_mode", None, "Plug and Charge"), ("number", None, "77_max_current", "A", "32"), ("number", None, "77_led_brightness", "%", "50"),
                                        ("switch", None, "77_charging", None, "off"), ("switch", None, "77_lock_state", None, "off"), ("sensor", None, "77_Session_Energy", "kWh", "0")]),
}
WANT = {"zappi": {"moc": 0, "stan": 1, "podlaczony": 3, "tryb": 4, "energia_sesji": 6}, "ohme": {"moc": 1, "stan": 0, "tryb": 4, "bateria_auta": 3, "energia_sesji": 7},
        "wallbox": {"moc": 0, "stan": 2, "energia_sesji": 3, "limit_pradu": 5, "sterowanie": 7, "bateria_auta": 8},
        "hypervolt": {"moc": 0, "stan": 3, "podlaczony": 4, "tryb": 5, "limit_pradu": 7, "sterowanie": 9, "energia_sesji": 11}}
OBCE = {"sensor.dom_moc": ("W", "500", "shelly"), "sensor.telefon_battery": ("%", "80", "mobile_app"), "switch.lampa": (None, "on", "hue"),
        "number.falownik_max_current": ("A", "50", "solis"), "sensor.eddi_status": (None, "Diverting", "myenergi")}


def dom(brand, names, extra=(), drop=()):
    """Udawany dom: te same klucze integracji, ale nazwy i język takie, jakie nadał użytkownik."""
    pl, rows = BOX[brand]
    st, reg, ids = {}, {}, []
    for i, (d, tk, uid, unit, s) in enumerate(rows):
        e = f"{d}.{names(d, i, uid)}"
        ids.append(e)
        if i in drop:
            continue
        opts = {"options": ["Fast", "Eco", "Eco+", "Stopped"]} if brand == "zappi" and "charge_mode" in uid else {}
        st[e] = {"entity_id": e, "state": s, "attributes": {"unit_of_measurement": unit, **opts, **({"max": 32, "min": 6} if d == "number" else {})}}
        reg[e] = {"platforma": pl, "klucz": tk, "uid": uid, "urzadzenie": "dev-" + brand, "wpis": "w"}
    for e, (u, s, p) in {**OBCE, **dict(extra)}.items():
        st[e] = {"entity_id": e, "state": s, "attributes": {"unit_of_measurement": u}}
        reg[e] = {"platforma": p, "klucz": None, "uid": e, "urzadzenie": "dev-" + p, "wpis": "x"}
    DR.set_registry(reg)
    return st, DV.entity_list(st, reg), ids


@pytest.fixture(autouse=True)
def _clean():
    yield
    DR.set_registry({})


NAMES = {"angielskie": lambda d, i, uid: "garage_" + uid.lower().replace("-", "_"), "polskie": lambda d, i, uid: f"ladowarka_na_podjezdzie_pole_{i}",
         "niemieckie": lambda d, i, uid: f"wandladestation_{'leistung' if i == 0 else 'wert'}_{i}"}


@pytest.mark.parametrize("names", NAMES.values(), ids=NAMES)
@pytest.mark.parametrize("brand", BOX)
def test_recognised_whatever_the_names_and_language(brand, names):
    st, ents, ids = dom(brand, names)
    r = DV.detect("ev", brand, ents)["encje"]
    for role, i in WANT[brand].items():
        assert r[role] == ids[i], role
    assert not {v for v in r.values() if v} & set(OBCE)
    assert LA.rodzaj({"marka": brand, "encje": r}) == brand
    assert any(s["marka"] == brand and s["encje"].get("moc") == ids[WANT[brand]["moc"]] for s in DV.suggest(ents, []))


@pytest.mark.parametrize("brand", BOX)
def test_missing_sensor_is_left_for_the_user_with_hints(brand):
    st, ents, ids = dom(brand, NAMES["polskie"], drop=(WANT[brand]["moc"],))
    r = DV.detect("ev", brand, ents)
    assert r["encje"]["moc"] is None and "sensor.dom_moc" in r["kandydaci"]["moc"]
    assert LA.rodzaj({"marka": brand, "encje": r["encje"]}) == brand                               # bez mocy nadal da się sterować


def test_two_boxes_of_the_same_brand_are_two_devices():
    st, ents, ids = dom("ohme", NAMES["polskie"])
    more = [{**e, "id": e["id"] + "_b", "urzadzenie": "dev-ohme2"} for e in ents if e["platforma"] == "ohme"]
    DR.set_registry({**DR.REG, **{e["id"]: {"platforma": "ohme", "klucz": e["klucz"], "uid": e["uid"], "urzadzenie": "dev-ohme2"} for e in more}})
    first = DV.detect("ev", "ohme", ents + more)["encje"]
    second = DV.detect("ev", "ohme", ents + more, {v for v in first.values() if v})["encje"]
    znalezione = DV.suggest(ents + more, [{"kategoria": "ev", "marka": "ohme", "encje": first}])
    assert [z["encje"]["tryb"] for z in znalezione if z["marka"] == "ohme"] == [ids[4] + "_b"]                 # druga też jest proponowana
    assert first["tryb"] == ids[4] and second["tryb"] == ids[4] + "_b" and second["moc"].endswith("_b")


# ---- sterowanie ----------------------------------------------------------------------------------------------------
class Dom:
    def __init__(self, brand, grid=400.0, pv=0.0, fuse=60, **par):
        self.st, ents, _ = dom(brand, NAMES["polskie"])
        self.E, self.brand = DV.detect("ev", brand, ents)["encje"], brand
        self.dev = [{"id": "ev", "kategoria": "ev", "marka": brand, "encje": self.E, "parametry": par}]
        self.s, self.calls, self.dziala, self.ctl = Store(None), [], True, {"tryb": "sterowanie", "urzadzenia": {"ev": True}}
        self.s.control_copy = lambda: dict(self.ctl)
        self.cfg = NS(entities=NS(soc="sensor.soc", inverter={}), cheap_window=(time(1), time(8)), main_fuse_a=fuse)
        self.flow = {"pv": pv, "dom": 400, "siec": grid, "bateria": 0, "siec_znana": True, "bateria_znana": True, "urzadzenia": [{"id": "ev", "w": 0}]}
        self.notes = []

    def charger_call(self, dom_, svc, x, confirmed=False):
        assert confirmed and x["entity_id"] in self.E.values()
        self.calls.append((svc, x.get("option") or x.get("value")))
        if self.dziala:
            e = self.st[x["entity_id"]]
            e["state"] = x.get("option") or (str(x["value"]) if "value" in x else svc[5:])
            if self.brand == "hypervolt" and dom_ == "switch":
                self.st[self.E["stan"]]["state"] = "Charging" if svc == "turn_on" else "Not Ready - Force Stopped"

    def krok(self, now, **k):
        n = len(self.calls)
        r = EV.step(self, self.s, self.cfg, self.dev, self.st, self.flow, now, lambda *a: self.notes.append(a), **k)
        return r and r["stan"], self.calls[n:]


ON = {"zappi": [("select_option", "Fast")], "ohme": [("select_option", "max_charge")], "wallbox": [("turn_on", None)], "hypervolt": [("turn_on", None)]}
OFF = {"zappi": [("select_option", "Stopped")], "ohme": [("select_option", "paused")], "wallbox": [("turn_off", None)], "hypervolt": [("turn_off", None)]}


@pytest.mark.parametrize("brand", BOX)
def test_waits_by_day_charges_at_night_and_gives_the_charger_back(brand):
    h = Dom(brand)
    if brand == "wallbox":
        h.st[h.E["sterowanie"]]["state"] = "on"
    was = {e: h.st[e]["state"] for e in h.E.values() if e}
    assert h.krok(DZIEN) == ("czeka", OFF[brand])
    assert all(h.krok(DZIEN + timedelta(minutes=k))[1] == [] for k in range(1, 30))                  # raz, nie co minutę
    assert h.krok(NOC + timedelta(days=1)) == ("okno", ON[brand])
    h.krok(DZIEN + timedelta(days=1))
    h.ctl["urzadzenia"] = {}
    h.krok(DZIEN + timedelta(days=1, minutes=1))                                                 # koniec sterowania: wszystko jak wcześniej
    now = {e: h.st[e]["state"] for e in h.E.values() if e}
    if brand == "hypervolt":
        was.pop(h.E["stan"]), now.pop(h.E["stan"]), was.pop(h.E["sterowanie"]), now.pop(h.E["sterowanie"])
        assert LA.prad(h.dev[0], h.st) == 32
    assert now == was and not h.s.ev_copy().get("marka")
    assert h.krok(DZIEN + timedelta(days=1, minutes=2)) == (None, [])


@pytest.mark.parametrize("brand", BOX)
def test_trial_only_writes_a_note(brand):
    h = Dom(brand)
    h.ctl["tryb"] = "proba"
    h.krok(NOC if brand in ("wallbox",) else DZIEN)
    assert h.calls == [] and len(h.s.trial_copy()) == 1


@pytest.mark.parametrize("brand", BOX)
def test_no_reading_means_no_command(brand):
    h = Dom(brand)
    for r in ("tryb", "limit_pradu", "sterowanie"):
        if h.E.get(r):
            h.st[h.E[r]]["state"] = "unavailable"
    assert h.krok(DZIEN)[1] == [] and h.krok(NOC)[1] == []


@pytest.mark.parametrize("brand, stan", [("zappi", "EV Disconnected"), ("ohme", "unplugged"), ("wallbox", "Ready"), ("wallbox", "Disconnected"), ("hypervolt", "off")])
def test_unplugged_car(brand, stan):
    h = Dom(brand)
    h.st[h.E["podlaczony"] or h.E["stan"]]["state"] = stan
    assert h.krok(NOC) == ("brak_auta", [])


def test_fuse_lowers_the_current_or_pauses_when_amps_are_not_known():
    h = Dom("wallbox", grid=6900.0)                                                              # 54 A minus 30 A domu
    assert h.krok(NOC) == ("okno", [("set_value", 24), ("turn_on", None)])
    for b in ("zappi", "ohme"):
        h = Dom(b, grid=6900.0)
        assert h.krok(NOC) == ("bezpiecznik", OFF[b])                                              # pełne 32 A się nie mieści
        h = Dom(b, grid=6900.0)
        h.s.ev_update(moc_max_w=3600)                                                            # to auto bierze tylko 16 A – mieści się
        assert h.krok(NOC)[0] == "okno" and h.krok(NOC)[1] == []
        assert LA.prad(h.dev[0], h.st, 16) == 16


def test_sun_uses_eco_plus_on_zappi_and_only_full_power_on_ohme():
    h = Dom("zappi", grid=-3000.0, pv=3400.0, slonce=True)
    assert h.krok(DZIEN) == ("slonce", [("select_option", "Eco+")])
    h = Dom("ohme", grid=-3000.0, pv=3400.0, slonce=True)
    assert h.krok(DZIEN) == ("bezpiecznik", OFF["ohme"]) or h.st[h.E["tryb"]]["state"] == "paused"   # 13 A słońca to za mało na pełną moc
    h = Dom("ohme", grid=-7600.0, pv=8000.0, slonce=True)
    assert h.krok(DZIEN) == ("slonce", ON["ohme"])


@pytest.mark.parametrize("brand", BOX)
def test_nothing_charges_while_the_battery_sells(brand):
    h = Dom(brand, grid=-5000.0, slonce=True)
    if brand == "wallbox":
        h.st[h.E["sterowanie"]]["state"] = "on"
    assert h.krok(NOC, selling=True) == ("sprzedaz", OFF[brand])


def test_no_switching_on_again_too_soon_but_the_button_works_at_once():
    h = Dom("zappi", grid=-3000.0, pv=3400.0, slonce=True)
    h.krok(DZIEN)
    h.flow.update(siec=300.0, pv=300.0)
    assert h.krok(DZIEN + timedelta(minutes=5))[1] == OFF["zappi"]
    h.flow.update(siec=-3000.0, pv=3400.0)
    assert h.krok(DZIEN + timedelta(minutes=8))[1] == []                                            # chmury: nie co chwilę
    assert h.krok(DZIEN + timedelta(minutes=16))[1] == [("select_option", "Eco+")]
    h.flow.update(siec=300.0, pv=300.0)
    h.krok(DZIEN + timedelta(minutes=20))
    EV.charge_now(h.s, True, DZIEN + timedelta(minutes=21))
    assert h.krok(DZIEN + timedelta(minutes=21)) == ("teraz", ON["zappi"])


def test_deaf_charger_is_not_flooded_and_the_user_is_told():
    h = Dom("ohme")
    h.dziala = False
    for k in range(0, 60):
        h.krok(DZIEN + timedelta(minutes=k))
    assert 3 <= len(h.calls) <= 5 and sum(n[0].startswith("ev_glucha") for n in h.notes) == 1


def test_plan_knows_the_car_on_every_brand():
    from domplan.ha import autoplan as AP
    rows = [{"t": (NOC + timedelta(minutes=30 * k)).strftime("%Y-%m-%dT%H:%M"), "cena": 10 if k < 10 else 30, "cena_eks": 5, "tanie": k < 10, "import": .2, "eksport": 0, "stan": "normal"} for k in range(40)]
    for b in BOX:
        h = Dom(b, cel_kwh=10)
        p = AP.policz(h.dev[0], {"sesja_kwh": 0}, h.ctl, h.st, h.cfg, rows, NOC)
        assert p and p["potrzeba_kwh"] == 10 and sum(g["kwh"] for g in p["godziny"]) == pytest.approx(10, abs=.1)


def test_client_only_touches_the_allowed_kinds():
    c = HAClient.__new__(HAClient)
    sent = []
    c._req = lambda *a, **k: sent.append((a, k))
    c.charger_call("select", "select_option", {"entity_id": "select.a", "option": "Fast"}, confirmed=True)
    assert len(sent) == 1
    for a in (("light", "turn_on", {"entity_id": "light.a"}), ("switch", "turn_on", {"entity_id": "light.a"}), ("lock", "unlock", {"entity_id": "lock.a"})):
        with pytest.raises(HAError):
            c.charger_call(*a, confirmed=True)
    with pytest.raises(HAError):
        c.charger_call("switch", "turn_on", {"entity_id": "switch.a"})


def test_daily_limit_never_blocks_a_stop():
    h = Dom("wallbox")
    h.krok(NOC)
    h.s.ev_update(marka={**h.s.ev_copy()["marka"], "ile": 99, "dzien": NOC.strftime("%Y-%m-%d")})
    h.flow["siec"] = 14000.0
    assert h.krok(NOC + timedelta(minutes=10))[1] == OFF["wallbox"]
    h.flow["siec"] = 400.0
    assert h.krok(NOC + timedelta(minutes=30))[1] == []
