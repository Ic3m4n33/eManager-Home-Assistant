"""Sterowanie pompą: udawany HeishaMon (encje i klucze z definicji integracji), prawdziwy sterownik minuta po minucie."""
from datetime import datetime, timedelta

import pytest
from test_heishamon import home

from domplan.ha import drivers as DRV
from domplan.ha import pompa_ster as PS
from domplan.ha.client import HAClient, HAError
from domplan.ha.store import Store

M = timedelta(minutes=1)
T0 = datetime(2026, 12, 29, 17)
WHY = {"pl": "bateria sprzedaje teraz prąd", "en": "the battery is selling power now"}
SAVE, REST, HEAT = ({"zamiar": z, "do": None, "powod": WHY} for z in ("oszczedzaj", "normalnie", "magazynuj"))
WRITE = {"SET5": ("number", "0"), "SET7": ("number", "0"), "SET11": ("number", "50"), "SET3": ("select", "Off"), "SET17": ("select", "Zone 1"), "SET45": ("select", "free"),
         "SET46": ("number", "-10"), "SET10": ("switch", "off"), "SET13": ("switch", "off"), "SET1": ("switch", "on"), "TOP76": ("sensor", "compensation curve"),
         "TOP112": ("sensor", "Water Temperature"), "TOP111": ("sensor", "Water Temperature")}


class Pump:
    """Pompa w HA. Klucze jak w integracji; nazwy encji dowolne; przyjmuje zapis po minucie albo wcale (deaf)."""

    def __init__(self, rename=None, entry="e1"):
        self.st, self.reg, self.ids = home(entry, rename)
        self.entry, self.calls, self.deaf, self.silent, self.fail, self.now, self.notes = entry, [], False, False, False, T0, []
        for i, (uid, (dom, v)) in enumerate(WRITE.items()):
            old = next((e for e, x in self.reg.items() if x["uid"] == f"{entry}-{uid}" and e.startswith(dom)), None)
            e = old or f"{dom}.{rename or 'panasonic'}_w{i}"
            self.st[e] = {"state": v, "attributes": {}}
            self.reg[e] = {"platforma": "aquarea", "uid": f"{entry}-{uid}", "wpis": entry}
        # pułapka z definicji: odczyt „tylko do podglądu” ma ten sam klucz co przełącznik
        self.st["binary_sensor.mirror"] = {"state": "off", "attributes": {}}
        self.reg["binary_sensor.mirror"] = {"platforma": "aquarea", "uid": f"{entry}-SET10", "wpis": entry}
        self.st["sensor.salon"] = {"state": "21", "attributes": {"unit_of_measurement": "°C"}}
        self.dev = {"id": "hp", "kategoria": "pompa_ciepla", "marka": "panasonic_heishamon", "encje": {**self.ids, "temp_pokoju": "sensor.salon"}}
        self.store = Store(None)
        self.mode("inteligentny")

    def mode(self, m, glob="sterowanie", **kw):
        self.store.set_control({**self.store.control_copy(), "tryb": glob, "pompa": {"tryb": m, "min_pokoj": 19, "min_woda": 42, **kw}})

    def eid(self, uid):
        return next(e for e, x in self.reg.items() if x["uid"] == f"{self.entry}-{uid}" and not e.startswith("binary"))

    def get(self, uid):
        return self.st[self.eid(uid)]["state"]

    def set(self, uid, v):
        self.st[self.eid(uid)]["state"] = str(v)

    def registry(self):
        return self.reg

    def pump_call(self, dom, srv, data, confirmed=False):
        assert confirmed and (dom, srv) in HAClient.PUMP_CALLS
        if self.fail:
            raise HAError("nie działa")
        v = data.get("value", data.get("option"))
        self.calls.append((self.now, self.reg[data["entity_id"]]["uid"].split("-")[1], v))
        if not self.deaf:
            self.st[data["entity_id"]]["state"] = str(v)

    def step(self, want, n=1, devs=None):
        for _ in range(n):
            DRV.set_registry(self.reg)
            st = {e: {**x, "state": "unavailable"} for e, x in self.st.items()} if self.silent else {e: dict(x) for e, x in self.st.items()}
            r = PS.step(self, self.store, None, [self.dev] if devs is None else devs, st, self.now, want, lambda k, pl, en: self.notes.append(k))
            self.now += M
        return r

    def back(self):
        return self.get("SET5") == "0" and self.get("SET11") == "50" and not self.store.pump_copy().get("trwa")


@pytest.fixture(autouse=True)
def _reg():
    yield
    DRV.set_registry({})


@pytest.mark.parametrize("rename", [None, "kotlownia"])
def test_sale_eases_heating_and_water_and_then_puts_both_back(rename):
    p = Pump(rename)
    r = p.step(SAVE)
    assert p.calls == [(T0, "SET5", -3), (T0, "SET11", 42)] and r["stan"] == "oszczedzaj" and r["zmniejszone_w"] is None
    assert "+" not in r["powod"]["pl"] and "0°C → −3°C" in r["powod"]["pl"] and "bateria sprzedaje" in r["powod"]["pl"]
    p.step(SAVE, 60)
    assert len(p.calls) == 2                                     # przez godzinę ani jednego zapisu więcej
    p.step(REST, 3)
    assert p.back() and len(p.calls) == 4 and p.get("SET1") == "on"
    assert {w["urzadzenie"] for w in p.store.writes_copy()} == {"pompa"}


@pytest.mark.parametrize("sensor,mode,cur,eased,stored", [
    ("Water Temperature", "compensation curve", 1, -2, 3), ("Water Temperature", "compensation curve", -4, -5, -2), ("Water Temperature", "direct", 38, 33, 40),
    ("Water Temperature", "direct", 22, 20, 25), ("Internal Thermostat", "direct", 21, 20, 22), ("Thermistor", "compensation curve", 21, 20, 22),
    ("External Thermostat", "direct", 35, None, None), ("Water Temperature", "compensation curve", 35, None, None), ("Water Temperature", "nowy tryb", 0, None, None)])
def test_the_same_number_means_three_things(sensor, mode, cur, eased, stored):
    for want, target in ((SAVE, eased), (HEAT, stored)):
        p = Pump()
        p.set("TOP112", sensor), p.set("TOP76", mode), p.set("SET5", cur)
        p.step(want)
        assert [v for _, k, v in p.calls if k == "SET5"] == ([] if target is None else [target])
        p.step(REST, 2)
        assert float(p.get("SET5")) == cur


def test_two_zones():
    p = Pump()
    p.set("SET17", "Zones 1 + 2"), p.set("TOP111", "Internal Thermostat"), p.set("SET7", 21)
    p.step(SAVE)
    assert {(k, v) for _, k, v in p.calls} == {("SET5", -3), ("SET7", 20), ("SET11", 42)}


def test_cold_house_gets_its_heating_back_at_once_but_water_waits():
    p = Pump()
    p.step(SAVE, 10)
    p.st["sensor.salon"]["state"] = "19"
    p.step(SAVE, 2)
    assert p.get("SET5") == "0" and p.get("SET11") == "42" and "blisko najniższej" in p.store.pump_copy()["powod"]["pl"]
    p.st["sensor.salon"]["state"] = "21"
    p.step(SAVE, 30)
    assert p.get("SET5") == "0"                                  # w tej samej sprzedaży nie obniżamy drugi raz
    p.step(REST, 2)
    assert p.back()


@pytest.mark.parametrize("what,left", [
    (lambda p: p.dev["encje"].pop("temp_pokoju"), {"SET11"}), (lambda p: p.st["sensor.salon"].update(state="unavailable"), {"SET11"}),
    (lambda p: p.st["sensor.salon"].update(state="19.2"), {"SET11"}), (lambda p: p.st[p.ids["temp_zewn_pompy"]].update(state="-8"), {"SET11"}),
    (lambda p: (p.st[p.ids["temp_zewn_pompy"]].update(state="-8"), p.set("SET45", "blocked")), {"SET11"}), (lambda p: p.set("SET9", "DHW only"), {"SET11"}),
    (lambda p: p.set("SET9", "Heat only"), {"SET5"}), (lambda p: p.st[p.ids["temperatura"]].update(state="42"), {"SET5"}),
    (lambda p: p.set("SET10", "on"), {"SET5"}), (lambda p: p.set("SET13", "on"), {"SET5"}),
    (lambda p: p.set("SET1", "off"), set()), (lambda p: p.st[p.ids["odszranianie"]].update(state="on"), set()), (lambda p: p.mode("komfort"), set()),
    (lambda p: p.mode("reczny"), set()), (lambda p: p.mode("inteligentny", "doradca"), set()), (lambda p: p.mode("inteligentny", "proba"), set())])
def test_when_a_part_is_left_alone(what, left):
    p = Pump()
    what(p)
    r = p.step(SAVE, 5)
    assert {k for _, k, _ in p.calls} == left and r["powod"]["pl"] and r["powod"]["en"]
    assert len([t for t in p.store.trial_copy() if t.get("dry")]) == (p.store.control_copy()["tryb"] == "proba")


def test_blocked_heater_lets_it_work_in_light_frost():
    p = Pump()
    p.set("SET46", 0), p.st[p.ids["temp_zewn_pompy"]].update(state="1")
    p.step(SAVE)
    assert "SET5" not in {k for _, k, _ in p.calls}
    p = Pump()
    p.set("SET46", 0), p.set("SET45", "blocked"), p.st[p.ids["temp_zewn_pompy"]].update(state="1")
    p.step(SAVE)
    assert "SET5" in {k for _, k, _ in p.calls}


def test_settings_come_back_after_a_restart(tmp_path):
    p = Pump()
    p.store = Store(str(tmp_path))
    p.mode("inteligentny")
    p.step(SAVE, 3)
    p.store = Store(str(tmp_path))
    p.step(REST, 3)
    assert p.back()


@pytest.mark.parametrize("leave", [lambda p: p.mode("komfort"), lambda p: p.mode("reczny"), lambda p: p.mode("inteligentny", "doradca"), lambda p: p.mode("inteligentny", "proba")])
def test_leaving_smart_mode_puts_settings_back(leave):
    p = Pump()
    p.step(SAVE, 5)
    leave(p)
    p.step(SAVE, 3)
    assert p.back()


def test_removed_device_still_gets_its_settings_back():
    p = Pump()
    p.step(SAVE, 5)
    p.step(SAVE, 3, devs=[])
    assert p.back()


def test_someone_elses_change_stays():
    p = Pump()
    p.step(SAVE, 5)
    p.set("SET5", 2)
    p.step(SAVE, 60)
    p.step(REST, 3)
    assert p.get("SET5") == "2" and p.get("SET11") == "50" and [k for _, k, _ in p.calls].count("SET5") == 1


def test_silent_pump_is_not_written_to_and_is_restored_later():
    p = Pump()
    p.step(SAVE, 5)
    n, p.silent = len(p.calls), True
    p.step(REST, 30)
    assert len(p.calls) == n
    p.silent = False
    p.step(REST, 3)
    assert p.back()
    p.silent = True
    assert p.step(SAVE, 5)["stan"] in ("czeka", "normalnie") and len(p.calls) == n + 2


def test_deaf_pump_gets_only_three_tries():
    p = Pump()
    p.deaf = True
    p.step(SAVE, 120)
    assert len(p.calls) == 2 * PS.TRIES and not p.store.pump_copy().get("trwa") and p.notes.count("auto_blad:pompa") <= 2


def test_failed_restore_is_repeated_until_it_works():
    p = Pump()
    p.step(SAVE, 5)
    p.fail = True
    p.step(REST, 60)
    assert p.store.pump_copy()["trwa"] and "auto_blad:pompa" in p.notes and p.notes.count("auto_blad:pompa") == 1
    p.fail = False
    p.step(REST, 40)
    assert p.back()


def test_few_writes_even_if_the_plan_keeps_changing_its_mind():
    p = Pump()
    for i in range(1440):
        p.step(SAVE if i // 7 % 2 else REST)
    assert len(p.calls) <= PS.MAX_STARTS * 4
    p = Pump()
    p.step(SAVE, 600)                                           # po najdłuższym dozwolonym czasie wraca i już nie zaczyna
    assert p.back() and len(p.calls) == 4
    p.step(REST), p.step(SAVE, 2)
    assert len(p.calls) == 6


def test_saving_is_measured_not_guessed():
    p = Pump()
    p.step(REST, 15)
    p.step(SAVE, 3)
    p.st[p.ids["moc"]]["state"] = "900"
    assert p.step(SAVE, 5)["zmniejszone_w"] is None
    assert p.step(SAVE, 15)["zmniejszone_w"] == 750
    p.step(REST, 3)
    assert p.store.pump_copy()["spadki"] == [750]


def test_two_pumps_only_the_chosen_one():
    a, b = Pump(entry="e1"), Pump("druga", entry="e2")
    a.st |= b.st
    a.reg |= b.reg
    a.step(SAVE)
    assert {a.reg[e]["wpis"] for w in a.store.writes_copy() for e in [r["encja"] for r in w["zmiany"]]} == {"e1"}


def test_another_pump_is_only_a_new_profile(monkeypatch):
    """Inna marka: same klucze i dwie funkcje. Bezpieczniki, powroty i dziennik są wspólne."""
    def water(x, intent):
        return [x.row("woda", 41, "woda", PS.TANK)]
    monkeypatch.setitem(PS.PROFILES, "inna", {"integracja": "innapompa", "encje": {"woda": ("number", "dhw_setpoint")}, "potrzebne": ("woda",), "dom": lambda x, i: "nie_grzeje",
                                              "woda": water, "grzalka_od": lambda x: None, "recznie": lambda x: []})
    p = Pump()
    p.st["number.zmieniona"] = {"state": "48", "attributes": {}}
    p.reg = {"number.zmieniona": {"platforma": "innapompa", "uid": "e1-dhw_setpoint", "wpis": "e1"}}
    p.dev = {**p.dev, "marka": "inna"}
    p.step(SAVE, 3)
    assert p.st["number.zmieniona"]["state"] == "41"
    p.step(REST, 3)
    assert p.st["number.zmieniona"]["state"] == "48"


def test_manual_mode():
    p = Pump()
    p.mode("reczny")
    DRV.set_registry(p.reg)
    v = PS.view(p, p.store, p.dev, p.st)
    assert v["moze"] and [(f["klucz"], f["min"], f["max"], f["teraz"]) for f in v["recznie"][:2]] == [("dom1", -5, 5, 0), ("woda", 40, 65, 50)]
    PS.set_manual(p, p.store, p.dev, p.st, "woda", 48, p.now)
    PS.set_manual(p, p.store, p.dev, p.st, "cisza", "2", p.now)
    assert p.get("SET11") == "48" and p.get("SET3") == "2"
    for k, val in (("woda", 80), ("woda", 48.5), ("woda", None), ("woda", "x"), ("dom1", 30), ("cisza", "9"), ("zasilanie", "off"), ("tryb", "Cool only")):
        with pytest.raises(PS.PumpError):
            PS.set_manual(p, p.store, p.dev, p.st, k, val, p.now)
    p.mode("komfort")
    with pytest.raises(PS.PumpError):
        PS.set_manual(p, p.store, p.dev, p.st, "woda", 45, p.now)
    assert len(p.calls) == 2


def test_client_refuses_everything_but_temperatures_and_quiet_mode():
    c = HAClient.__new__(HAClient)
    c._req = lambda *a, **k: pytest.fail("poszło do HA")
    for dom, srv, e in (("switch", "turn_off", "switch.x"), ("select", "select_option", "number.x"), ("climate", "set_hvac_mode", "climate.x"), ("number", "set_value", "number.x/../y")):
        with pytest.raises(HAError):
            c.pump_call(dom, srv, {"entity_id": e}, confirmed=True)
    with pytest.raises(HAError):
        c.pump_call("number", "set_value", {"entity_id": "number.x", "value": 1})


def test_settings_are_always_valid():
    assert PS.normal(None) == {"tryb": "komfort", "min_pokoj": 19.0, "min_woda": 42.0}
    assert PS.normal({"tryb": "x", "min_pokoj": 2, "min_woda": "99"}) == {"tryb": "komfort", "min_pokoj": 15.0, "min_woda": 55.0}
