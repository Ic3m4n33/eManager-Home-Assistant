"""Solis tylko przez chmurę: odczyty z „Solis Inverter” (solis), ustawienia przez „Solis Cloud Control”.

Symulacja robi to, co ta integracja: po zapisie OD RAZU pokazuje nową wartość, a prawdziwą czyta z falownika po 10 s
i potem co 5 min. Klucze i nazwy encji pochodzą z kodu obu integracji (grudzień 2026), nie z żywego sprzętu."""
import time
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import pytest

from domplan.ha import devices as DV
from domplan.ha import drivers as D
from domplan.ha import inverters as INV
from domplan.ha import moc as M
from domplan.ha import pilnuj as P
from domplan.ha import sterowniki as SW
from domplan.ha.client import HAClient, HAError

SN = "1031234567890001"
T0 = datetime(2026, 12, 29, 22, 0)
READ = {   # nazwa z integracji: (stan, jednostka, klasa)
    "Remaining Battery Capacity": (40, "%", "battery"), "Battery Power": (-600, "W", "power"), "Total Consumption power": (900, "W", "power"),
    "Power Grid total power": (-300, "W", "power"), "Backup Load Power": (0, "W", "power"), "AC Output Total Power": (600, "W", "power"),
    "Plant Total Consumption power": (900, "W", "power"), "DC Power PV1": (100, "W", "power"), "DC Power PV2": (50, "W", "power"),
    "Battery Voltage": (52.1, "V", "voltage"), "Battery Current": (-11, "A", "current"), "Battery State Of Health": (99, "%", "battery"),
    "Status": ("Online", None, None), "Battery Status": ("1", None, None), "Daily Grid Energy Purchased": (4.1, "kWh", "energy"),
    "Daily On-grid Energy": (0.3, "kWh", "energy"), "Force Charge SOC": (15, "%", "battery")}


def control(v2=True, **over):
    """{klucz: (domena, stan, atrybuty)} – nowy układ (6 slotów z włącznikiem i SOC) albo starszy (3 sloty)."""
    A, out = {"min": 0, "max": 62, "step": 1, "unit_of_measurement": "A"}, {}
    s = "" if v2 else "_v1"
    for i in range(1, 7 if v2 else 4):
        for k in ("charge", "discharge"):
            out[f"slot{i}_{k}_time{s}"] = ("text", "00:00-00:00", {})
            out[f"slot{i}_{k}_current{s}"] = ("number", 50, A)
            if v2:
                out[f"slot{i}_{k}_soc"] = ("number", 50, {"min": 21, "max": 95, "step": 1, "unit_of_measurement": "%"})
                out[f"slot{i}_{k}_switch"] = ("switch", "off", {})
    if not v2:
        out["time_of_use_switch"] = ("switch", "on", {})
    out |= {"allow_grid_charging": ("switch", "on", {}), "battery_reserve": ("switch", "off", {}), "allow_export_switch": ("switch", "on", {}),
            "storage_mode": ("select", "Self-Use", {"options": ["Self-Use", "Feed-In Priority", "Off-Grid", "Peak-Shaving"]}),
            "battery_over_discharge_soc": ("number", 20, {"min": 0, "max": 100}), "battery_max_charge_current": ("number", 62, A | {"max": 1000}),
            "battery_max_discharge_current": ("number", 62, A | {"max": 1000})}
    for k, v in over.items():
        out[k] = (out[k][0], v, out[k][2])
    return out


class Home:
    """Home Assistant z obiema integracjami + falownik, który odpowiada z opóźnieniem."""

    def __init__(self, v2=True, sn=SN, ctl=True, rename=False, age_min=2, **over):
        self.st, self.reg, self.real, self.t, self.refresh = {}, {}, {}, T0, []
        self.sent, self.ignore, self.fail, self.stale = [], set(), None, False
        for n, (v, u, k) in {**READ, "Timestamp Measurements Received": (time.time() - age_min * 60, None, None)}.items():
            eid = "sensor.solis_" + n.lower().replace(" ", "_").replace("-", "_")
            self.st[eid] = {"state": str(v), "attributes": {"unit_of_measurement": u, "device_class": k}}
            self.reg[eid] = {"platforma": "solis", "klucz": "", "uid": f"{SN}Solis_{n}".replace(" ", "_"), "urzadzenie": "d1", "producent": "Solis",
                             "nazwa_urz": "Solis_Inverter_" + SN, "wpis": "e1", "sn": ""}
        for k, (dom, v, a) in (control(v2, **over) if ctl else {}).items():
            eid = f"{dom}.x{len(self.reg)}" if rename else f"{dom}.inverter_control_{sn}_{k.replace('_v1', '')}"
            self.st[eid] = {"state": str(v), "attributes": a}
            self.reg[eid] = {"platforma": "solis_cloud_control", "klucz": "", "uid": f"01ABC_{k}", "urzadzenie": "d2", "producent": "Solis",
                             "nazwa_urz": "Inverter Control " + sn, "wpis": "e2", "sn": sn}
            self.real[eid] = str(v)
        self.key = {r["uid"].split("_", 1)[1]: e for e, r in self.reg.items() if r["platforma"] == "solis_cloud_control"}

    def registry(self): return self.reg
    def states(self): return self.st
    def now(self, k): return self.st[self.key[k]]["state"]
    def ents(self): return DV.entity_list(self.st, self.reg)

    def inverter_call(self, dom, svc, data, confirmed=False, timeout=None):
        assert confirmed and (dom, svc) in HAClient.INVERTER_CALLS and timeout == SW.CLOUD_TIMEOUT_S
        eid = data["entity_id"]
        assert self.reg[eid]["platforma"] == "solis_cloud_control" and eid.split(".")[0] == dom
        v = {"turn_on": "on", "turn_off": "off"}.get(svc) or str(data.get("value", data.get("option")))
        key = self.reg[eid]["uid"].split("_", 1)[1]
        self.sent.append((key, v))
        if self.fail == "blad":
            raise HAError("HTTP 500")
        self.st[eid]["state"] = v                                # integracja pokazuje od razu to, co wysłała
        if key not in self.ignore:
            self.real[eid] = v
        self.refresh.append(self.t + timedelta(minutes=3))       # prawdziwy odczyt później
        if self.fail == "brak_odpowiedzi":
            raise TimeoutError("timed out")

    def tick(self, t):
        self.t = t
        if any(x <= t for x in self.refresh) or t.minute % 5 == 0 and not self.refresh:
            self.refresh = [x for x in self.refresh if x > t]
            for e, v in self.real.items():
                self.st[e]["state"] = v


class Store:
    def __init__(self): self.w, self.tr, self.g, self.inverter_ctl, self.mode = [], [], {}, None, "sterowanie"
    def control_copy(self): return {"tryb": self.mode, "urzadzenia": {"falownik": True}}
    def writes_copy(self): return list(self.w)
    def trial_copy(self): return list(self.tr)
    def add_write(self, e): self.w.append(e)
    def add_trial(self, e): self.tr.append(e)
    def guard_copy(self): return dict(self.g)
    def guard_update(self, **k): self.g.update(k)

    def update_write(self, wid, fn):
        e = next(x for x in self.w if x["id"] == wid)
        fn(e)
        return e


CFG = NS(inverter_brand="solis_cloud", entities=NS(soc="sensor.solis_remaining_battery_capacity", inverter={}), charge_w=None)


def plan(a, b, cel=80, run=T0):
    out, t = [], a
    while t < b:
        out.append({"t": t.isoformat(), "stan": "charge", "import": 1.0, "bateria": cel})
        t += timedelta(minutes=30)
    return {"czas": run.isoformat(), "plan": out}


@pytest.fixture(autouse=True)
def _reg():
    old = D.REG
    D.set_registry({})
    yield
    D.set_registry(old)


def run(h, store, snap, start, minutes, watch=True, notes=None):
    """Strażnik co minutę; plan przelicza się co 10 minut."""
    D.set_registry(h.reg)
    dev, out = [{"kategoria": "falownik", "encje": {"bateria_procent": CFG.entities.soc}}], []
    for m in range(minutes):
        t = start + timedelta(minutes=m)
        h.tick(t)
        if watch:
            es = SW.inverter_entities("solis_cloud", dev, h.st, h.reg)
            P.tick(store, P.readings("solis_cloud", {}, h.st, dev, es), t, "solis_cloud")
        s = snap and {**snap, "czas": (t - timedelta(minutes=t.minute % 10)).isoformat()}
        out.append((SW.step(h, store, CFG, dev, h.st, s or {"czas": t.isoformat(), "plan": []}, t, notice=(lambda *a: notes.append(a)) if notes is not None else None) or {}).get("stan"))
    return out


NIGHT = plan(datetime(2026, 12, 30, 0, 30), datetime(2026, 12, 30, 5, 30))


# ---- rozpoznawanie ---------------------------------------------------------------------------------------------
def test_found_and_filled_in():
    h = Home()
    D.set_registry(h.reg)
    assert D.guess(list(h.st)) == "solis_cloud" == DV.driver_for(h.ents())
    r = DV.detect("falownik", "solis_cloud", h.ents())
    s = "sensor.solis_"
    want = {"bateria_procent": s + "remaining_battery_capacity", "zuzycie_domu": s + "total_consumption_power", "moc_baterii": s + "battery_power",
            "moc_sieci_falownik": s + "power_grid_total_power", "status_falownika": s + "status", "napiecie_baterii": s + "battery_voltage",
            "prad_baterii": s + "battery_current", "zdrowie_baterii": s + "battery_state_of_health", "moc_backup": s + "backup_load_power",
            "energia_import_dzis": s + "daily_grid_energy_purchased", "energia_eksport_dzis": s + "daily_on_grid_energy"}
    assert r["stan"] == "ok" and {k: r["encje"].get(k) for k in want} == want


def test_one_string_is_never_taken_for_the_whole_roof():
    h = Home()
    D.set_registry(h.reg)
    r = DV.detect("falownik", "solis_cloud", h.ents())
    assert r["encje"]["moc_pv"] is None and {"sensor.solis_dc_power_pv1", "sensor.solis_dc_power_pv2"} <= set(r["kandydaci"]["moc_pv"])


def test_local_connection_wins_over_the_cloud():
    h = Home()
    for k, u in (("total_dc_output", "W"), ("battery_soc", "%"), ("battery_power", "W")):
        h.st["sensor.lok_" + k] = {"state": "5", "attributes": {"unit_of_measurement": u}}
        h.reg["sensor.lok_" + k] = {"platforma": "solis_modbus", "klucz": k, "uid": "m_" + k, "urzadzenie": "dl", "producent": "Solis", "wpis": "el"}
    D.set_registry(h.reg)
    assert D.guess(list(h.st)) == "solis_modbus" == DV.driver_for(h.ents())
    assert [u["marka"] for u in INV.find(h.ents())] == ["solis_modbus", "solis_cloud"]


# ---- zapis -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("rename", [False, True])
def test_new_layout_sets_hours_target_and_switch_last(rename):
    h, s = Home(rename=rename), Store()
    out = run(h, s, NIGHT, T0, 60)
    assert h.sent == [("slot1_charge_time", "00:30-05:30"), ("slot1_charge_soc", "81"), ("slot1_charge_switch", "on")]
    assert "zapis" in out and s.w[0]["wynik"] == "ok" and {r["stan"] for r in s.w[0]["zmiany"]} == {"potwierdzone"}
    assert not [w for w in s.w if w["zrodlo"] == "zewnetrzna"] and s.inverter_ctl["stan"] == "ok"


@pytest.mark.parametrize("rename", [False, True])
def test_old_layout_sets_only_hours(rename):
    h, s = Home(v2=False, rename=rename), Store()
    run(h, s, NIGHT, T0, 60)
    assert h.sent == [("slot1_charge_time_v1", "00:30-05:30")]
    run(h, s, None, datetime(2026, 12, 30, 7), 120)
    assert h.sent[1:] == [("slot1_charge_time_v1", "00:00-00:00")]


def test_without_grid_charging_in_the_plan_the_slot_is_switched_off():
    h, s = Home(slot1_charge_switch="on", slot1_charge_time="01:00-05:00"), Store()
    run(h, s, None, T0, 90)
    assert h.sent == [("slot1_charge_switch", "off")] and h.now("slot1_charge_time") == "01:00-05:00"


def test_whole_night_does_not_write_again():
    h, s = Home(), Store()
    run(h, s, NIGHT, T0, 60)
    n = len(h.sent)
    late = plan(datetime(2026, 12, 30, 2, 0), datetime(2026, 12, 30, 5, 30))     # plan zaczyna się zawsze od „teraz”
    run(h, s, late, datetime(2026, 12, 30, 2, 0), 60)
    assert len(h.sent) == n


def test_target_stays_in_the_range_of_the_inverter():
    h, s = Home(), Store()
    run(h, s, plan(datetime(2026, 12, 30, 0, 30), datetime(2026, 12, 30, 5, 30), cel=100), T0, 60)
    assert ("slot1_charge_soc", "95") in h.sent


def test_trial_writes_nothing():
    h, s = Home(), Store()
    s.mode = "proba"
    run(h, s, NIGHT, T0, 60)
    assert h.sent == [] and s.tr


# ---- chmura kłamie, milczy albo nie działa ---------------------------------------------------------------------
def test_value_shown_right_after_writing_is_not_a_confirmation():
    """Falownik po cichu odrzucił godziny: integracja pokazuje je przez 3 minuty, a potem starą wartość."""
    h, s = Home(), Store()
    h.ignore = {"slot1_charge_time"}
    run(h, s, NIGHT, T0, 30)
    rows = {r["rola"]: r["stan"] for r in s.w[0]["zmiany"]}
    assert rows["slot_1_okno"] == "niepotwierdzone" and rows["slot_1"] == "potwierdzone" and s.w[0]["wynik"] == "niepotwierdzone"


def test_our_own_slow_write_is_not_an_outside_change():
    h, s = Home(), Store()
    h.ignore = {"slot1_charge_time"}
    run(h, s, NIGHT, T0, 30)
    assert not [w for w in s.w if w["zrodlo"] == "zewnetrzna"]


def test_real_outside_change_is_still_noticed():
    h, s = Home(), Store()
    run(h, s, NIGHT, T0, 60)
    h.real[h.key["slot1_charge_time"]] = "02:00-03:00"
    run(h, s, NIGHT, T0 + timedelta(minutes=60), 8)
    assert [w["zmiany"][0]["ustaw"] for w in s.w if w["zrodlo"] == "zewnetrzna"] == ["02:00-03:00"]


def test_lost_answer_is_checked_not_repeated():
    h, s = Home(), Store()
    h.fail = "brak_odpowiedzi"
    run(h, s, NIGHT, T0, 18)
    assert h.sent[0][0] == "slot1_charge_time" and s.w[0]["zmiany"][0]["stan"] == "potwierdzone" and len(s.w[0]["zmiany"]) == 1
    h.fail = None
    run(h, s, NIGHT, T0 + timedelta(minutes=18), 100)
    assert h.now("slot1_charge_switch") == "on" and [k for k, _ in h.sent].count("slot1_charge_time") == 1


def test_failed_hours_never_switch_the_slot_on_and_retries_slow_down():
    h, s, notes = Home(slot1_charge_time="12:00-15:00"), Store(), []
    h.fail = "blad"
    out = run(h, s, NIGHT, T0, 118, notes=notes)
    assert {k for k, _ in h.sent} == {"slot1_charge_time"} and h.now("slot1_charge_switch") == "off"
    assert len(h.sent) == SW.CLOUD_FAILS and out[-1] == "pauza" and any(n[0].startswith("auto_pauza") for n in notes)


def test_short_outage_does_not_lose_the_night():
    h, s = Home(), Store()
    h.fail = "blad"
    run(h, s, NIGHT, T0, 30)
    h.fail = None
    run(h, s, NIGHT, T0 + timedelta(minutes=30), 60)
    assert h.now("slot1_charge_time") == "00:30-05:30" and h.now("slot1_charge_switch") == "on"


def test_old_data_from_the_inverter_stops_writing():
    h, s = Home(age_min=120), Store()
    run(h, s, NIGHT, T0, 60)
    assert h.sent == [] and "SolisCloud" in s.inverter_ctl["opis"]["en"]


def test_unavailable_settings_are_not_overwritten():
    h, s = Home(), Store()
    for e in h.key.values():
        h.real[e] = h.st[e]["state"] = "unavailable"
    run(h, s, NIGHT, T0, 60)
    assert h.sent == []


# ---- kiedy eManager odmawia i mówi dlaczego --------------------------------------------------------------------
@pytest.mark.parametrize("home,text", [
    (dict(ctl=False), "install the “Solis Cloud Control”"), (dict(sn="1031234567890999"), "same inverter"),
    (dict(slot1_charge_current=0), "0 A"), (dict(storage_mode="Off-Grid"), "Self-Use"),
    (dict(v2=False, time_of_use_switch="off", slot2_discharge_time_v1="17:00-19:00"), "slot 2 has battery discharge hours")])
def test_refuses_and_says_what_to_do(home, text):
    h, s = Home(**home), Store()
    run(h, s, NIGHT, T0, 60)
    assert h.sent == [] and s.inverter_ctl["stan"] == "problem" and text in s.inverter_ctl["opis"]["en"]


def test_time_of_use_and_grid_charging_are_switched_on_when_safe():
    h, s = Home(v2=False, time_of_use_switch="off", allow_grid_charging="off"), Store()
    run(h, s, NIGHT, T0, 60)
    assert h.sent == [("allow_grid_charging", "on"), ("slot1_charge_time_v1", "00:30-05:30"), ("time_of_use_switch", "on")]


def test_other_slots_are_left_alone_but_mentioned():
    h, s = Home(slot3_charge_switch="on", slot3_charge_time="13:00-16:00"), Store()
    run(h, s, NIGHT, T0, 60)
    assert all(k.startswith("slot1_") for k, _ in h.sent) and h.sent and "slot 3" in s.inverter_ctl["opis"]["en"]


# ---- prądy, godziny taryfy, klient -----------------------------------------------------------------------------
@pytest.mark.parametrize("v2", [True, False])
def test_currents_come_from_the_control_integration(v2):
    h = Home(v2=v2)
    D.set_registry(h.reg)
    dev = [{"kategoria": "falownik", "encje": {}}]
    f = M.fields("solis_cloud", SW.inverter_entities("solis_cloud", dev, h.st, h.reg), h.st)
    assert [(x["rola"], x["teraz"], x["jedn"]) for x in f] == [("siec", 50, "A"), ("ladowanie", 62, "A"), ("rozladowanie", 62, "A")]
    s = Store()
    M.set_power(h, s, f, {"siec": 40}, T0, verify=False, slow=True)
    assert h.sent == [("slot1_charge_current" + ("" if v2 else "_v1"), "40")]


def test_tariff_hours_hint_from_the_slot():
    h = Home(slot1_charge_time="00:30-05:30")
    D.set_registry(h.reg)
    assert SW.inverter_times(CFG, [{"kategoria": "falownik", "encje": {}}], h.st, h.reg)["granice"] == [30, 330]


def test_client_uses_the_long_time_limit_only_when_asked(monkeypatch):
    c, seen = HAClient("http://ha", "t"), []

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self): return b"[]"
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout: seen.append((req.full_url, timeout)) or R())
    c.inverter_call("text", "set_value", {"entity_id": "text.a", "value": "00:30-05:30"}, confirmed=True, timeout=75)
    c.inverter_call("text", "set_value", {"entity_id": "text.a", "value": "00:30-05:30"}, confirmed=True)
    assert seen == [("http://ha/api/services/text/set_value", 75), ("http://ha/api/services/text/set_value", 20.0)]
    with pytest.raises(HAError):
        c.inverter_call("text", "set_value", {"entity_id": "text.a", "value": "x"})
