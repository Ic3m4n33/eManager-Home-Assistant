"""Sprzedaż z baterii do sieci – każda marka na udawanym falowniku: start, koniec, poziom, przywracanie, Próba, awarie."""
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import pytest

from domplan.brain import Brain, Candidate
from domplan.ha import sprzedaz as SP
from domplan.ha import sterowniki as SW
from domplan.ha.store import Store
from domplan.model import BatterySpec, BatteryState, HotWaterSpec, SiteSpec, Slot
from domplan.planner import PlannerConfig, plan

D = datetime(2026, 12, 29, 16, 0)
M = timedelta(minutes=1)


def ent(eid, key, dev="d", platforma=""):
    return {"id": eid, "domena": eid.split(".")[0], "klucz": key, "uid": "x_" + key, "urzadzenie": dev, "platforma": platforma}


def home(rows, platforma=""):
    """[(encja, klucz, stan, atrybuty)] → (encje, stany)"""
    return [ent(r[0], r[1], platforma=platforma) for r in rows], {r[0]: {"state": r[2], "attributes": r[3] if len(r) > 3 else {}} for r in rows}


def opt(*o):
    return {"options": list(o)}


HM = [("number.i_rozladowanie_start_godzina", "", "0.0"), ("number.i_rozladowanie_start_minuta", "", "0.0"),
      ("number.i_rozladowanie_stop_godzina", "", "0.0"), ("number.i_rozladowanie_stop_minuta", "", "0.0"),
      ("number.i_maksymalny_prad_rozladowania_tou", "", "62.5", {"max": 62.5}), ("sensor.tryb", "", "35: Self-Use + TOU")]
SOLAX_SOLIS = [("number.h1", "timed_discharge_start_hours", "0"), ("number.m1", "timed_discharge_start_minutes", "0"),
               ("number.h2", "timed_discharge_end_hours", "0"), ("number.m2", "timed_discharge_end_minutes", "0"),
               ("number.amp", "timed_discharge_current", "5", {"max": 100}), ("button.send", "update_charge_discharge_times", "x")]
TIMES = ("00:00:00", "05:30:00", "09:00:00", "16:00:00", "18:30:00", "23:30:00")


def deye(sun=False):
    t, s, c = ("prog{}_time", "prog{}_capacity", "prog{}_charge") if sun else ("program_{}_time", "program_{}_soc", "program_{}_charging")
    r = []
    for i, at in enumerate(TIMES, 1):
        r += [(f"time.p{i}", t.format(i), at), (f"number.s{i}", s.format(i), "20"), (f"select.c{i}", c.format(i), "Grid" if i in (1, 6) else "Disabled", opt("Disabled", "Grid"))]
    return r + [("select.wm", "load_limit" if sun else "work_mode", "Zero Export", opt("Allow Export" if sun else "Export First", "Zero Export")),
                ("select.tou", "time_of_use", "Week", opt("Disabled", "Week"))]


G = "select.givtcp_ab_"
BRANDS = {
    "solis_esphome": (HM, {"number.i_rozladowanie_start_godzina": "17", "number.i_rozladowanie_stop_godzina": "19"}),
    "solis_solax_modbus": (SOLAX_SOLIS, {"number.h1": "17", "number.h2": "19", "number.amp": "100"}),
    "solis_modbus": ([("time.a_time_charging_discharge_start_slot_1", "", "00:00:00"), ("time.a_time_charging_discharge_end_slot_1", "", "00:00:00")],
                     {"time.a_time_charging_discharge_start_slot_1": "17:00:00", "time.a_time_charging_discharge_end_slot_1": "19:00:00"}),
    "solax_modbus": ([("select.rc", "remotecontrol_power_control", "Disabled", opt("Disabled", "Enabled Battery Control")),
                      ("select.rc8", "remotecontrol_power_control_mode", "Disabled", opt("Disabled")), ("number.w", "remotecontrol_active_power", "0", {"min": -30000}),
                      ("number.t", "remotecontrol_autorepeat_duration", "0"), ("button.go", "remotecontrol_trigger", "x")],
                     {"select.rc": "Enabled Battery Control", "number.w": "-3200"}),
    "deye_solarman": (deye(), {"select.wm": "Export First", "number.s4": "50", "number.s5": "50", "number.s3": "20"}),
    "sunsynk_kellerza": (deye(True), {"select.wm": "Allow Export", "number.s4": "50", "number.s5": "50"}),
    "sofar": ([("time.a", "timed_discharge_start", "00:00"), ("time.b", "timed_discharge_end", "00:00"), ("select.c", "timed_control", "Charge", opt("Disable", "Charge", "Discharge", "Both")),
               ("number.p", "timed_discharge_power", "0"), ("number.prog", "timed_program", "0"), ("button.set", "timed_set_program", "x")],
              {"time.a": "17:00:00", "time.b": "19:00:00", "select.c": "Both", "number.p": "3200"}),
    "kstar": ([("time.a", "timed_discharge_1_start", "00:00"), ("time.b", "timed_discharge_1_end", "00:00"), ("select.w", "work_mode", "Self Use", opt("Self Use", "Time of Use"))],
              {"time.a": "17:00:00", "time.b": "19:00:00", "select.w": "Time of Use"}),
    "huawei_solar": ([("sensor.soc2", "storage_state_of_capacity", "80"), ("sensor.f", "forcible_charge_summary", "Stopped")], {"sensor.f": "Discharging at 3200W until 50%"}),
    "foxess_modbus": ([("select.w", "work_mode", "Self Use", opt("Self Use", "Force Discharge"))], {"select.w": "Force Discharge"}),
    "sigenergy": ([("switch.e", "plant_remote_ems_enable", "off"), ("select.m", "plant_remote_ems_control_mode", "Maximum Self Consumption", opt("Maximum Self Consumption", "Command Discharging (ESS First)")),
                   ("number.c", "plant_discharge_cut_off_soc", "5")], {"switch.e": "on", "select.m": "Command Discharging (ESS First)", "number.c": "50"}),
    "solaredge_modbus": ([("select.a", "storage_control_mode", "Maximize Self Consumption"), ("select.b", "storage_command_mode", "unavailable"), ("number.t", "storage_command_timeout", "unavailable")],
                         {"select.a": "Remote Control", "select.b": "Discharge to Maximize Export"}),
    "givenergy_givtcp": ([(G + "charge_start_time_slot_1", "", "01:00:00"), (G + "discharge_start_time_slot_1", "", "00:00:00", opt(*[f"{h:02d}:{m:02d}:00" for h in range(24) for m in range(60)])),
                          (G + "discharge_end_time_slot_1", "", "00:00:00", opt(*[f"{h:02d}:{m:02d}:00" for h in range(24) for m in range(60)])),
                          ("number.givtcp_ab_discharge_target_soc_1", "", "4"), (G + "mode", "", "Eco", opt("Eco", "Timed Export"))],
                         {G + "discharge_start_time_slot_1": "17:00:00", G + "discharge_end_time_slot_1": "19:00:00", G + "mode": "Timed Export", "number.givtcp_ab_discharge_target_soc_1": "50"}),
}
# --- marki z marki.py ---
W = {"min": -10000, "max": 10000}
BRANDS |= {
    "luxpower": ([("time.ca", "ac_charging_start_time", "01:00:00"), ("time.cb", "ac_charging_end_time", "08:00:00"), ("time.a", "forced_discharge_start_time", "00:00:00"), ("time.b", "forced_discharge_end_time", "00:00:00"),
                  ("switch.d", "forced_discharge", "off"), ("number.s", "forced_discharge_soc_limit", "20"), ("number.p", "forced_discharge_power", "0", {"max": 100})],
                 {"time.a": "17:00:00", "time.b": "19:00:00", "switch.d": "on", "number.s": "50", "number.p": "100"}),
    "eg4": ([("time.a", "forced_discharge_start_time_1", "00:00:00"), ("time.b", "forced_discharge_end_time_1", "00:00:00"), ("switch.d", "forced_dischg_en", "off"), ("number.s", "forced_discharge_soc_limit", "20")],
            {"time.a": "17:00:00", "time.b": "19:00:00", "switch.d": "on"}),
    "growatt_modbus": ([("time.a", "grid_first_time_period_7_start", "00:00:00"), ("time.b", "grid_first_time_period_7_end", "00:00:00"), ("select.e", "grid_first_time_period_7_enable", "Disabled", opt("Disabled", "Enabled")),
                        ("number.s", "discharge_stopped_soc", "10")], {"time.a": "17:00:00", "time.b": "19:00:00", "select.e": "Enabled", "number.s": "50"}),
    "growatt_mod": ([("time.a", "mod_tou_9_start", "00:00:00"), ("time.b", "mod_tou_9_end", "00:00:00"), ("select.e", "mod_tou_9_enable", "Disabled", opt("Disabled", "Enabled")),
                     ("select.p", "mod_tou_9_priority", "Load Priority", opt("Load Priority", "Battery Priority", "Grid Priority"))], {"time.a": "17:00:00", "time.b": "19:00:00", "select.e": "Enabled", "select.p": "Grid Priority"}),
    "victron_gx": ([("number.w", "system_ac_power_set_point", "50", W), ("number.s", "system_ess_min_soc_limit", "10")], {"number.w": "-3200", "number.s": "50"}),
    "fronius": ([("number.c", "battery_charge_power_limit", "100"), ("switch.c", "battery_charge_power_limit_enabled", "off"), ("number.d", "battery_discharge_power_limit", "100"),
                 ("switch.d", "battery_discharge_power_limit_enabled", "off"), ("number.r", "battery_minimum_reserve", "7")], {"number.c": "-100", "switch.c": "on", "number.r": "50"}),
    "fronius_modbus": ([("select.m", "ext_control_mode", "auto", opt("auto", "charge_from_grid", "discharge_to_grid")), ("number.dp", "grid_discharge_power", "0", {"max": 10000}), ("number.r", "soc_minimum", "7")],
                       {"select.m": "discharge_to_grid", "number.r": "50"}),
    "alphaess_modbus": ([("switch.f", "force_discharging", "off"), ("switch.g", "force_charging", "off"), ("number.p", "force_discharging_power", "5", {"max": 20}), ("number.s", "force_discharging_cutoff_soc", "10"),
                         ("number.t", "force_discharging_duration", "120")], {"switch.f": "on", "number.p": "3.2", "number.s": "50"}),
    "anker_x1": ([("switch.m", "modbus_control", "off"), ("number.w", "battery_setpoint", "0", W), ("sensor.w", "battery_setpoint", "0")], {"switch.m": "on", "sensor.w": "3200"}),
    "ep_cube": ([("sensor.m", "operating_mode", "self_consumption")], {"sensor.m": "force_export"}),
    "hanchu": ([("sensor.f", "inverter_status", "idle"), ("switch.fc", "fast_charge", "off"), ("switch.fd", "fast_discharge", "off")], {"sensor.f": "fast_discharging"}),
}
NAME = {"sofar": "deye_solarman", "kstar": "deye_solarman", "eg4": "luxpower", "growatt_mod": "growatt_modbus"}
IGNORE = {"solax_modbus": {"number.w", "number.t"}, "solaredge_modbus": {"select.b", "number.t"},
          "fronius_modbus": {"number.dp"}, "alphaess_modbus": {"number.p", "number.s", "number.t"}, "anker_x1": {"number.w", "sensor.w"}}      # wartości bez skutku po zakończeniu


class Rig:
    def __init__(self, monkeypatch, brand, tryb="sterowanie", glob="sterowanie", min_soc=50, soc=90.0, accept=True, rows=None):
        rows = rows or BRANDS[brand][0]
        self.brand, self.es, self.st = brand, *home(rows, "solax_modbus" if "solax" in brand else "")
        self.first = {k: v["state"] for k, v in self.st.items()}
        self.soc, self.accept, self.log, self.notes, self.now, self.rate = soc, accept, [], [], D, 0.25
        self.on = {k: v for k, v in BRANDS[brand][1].items()}
        monkeypatch.setattr(SW, "inverter_entities", lambda *a: self.es)
        monkeypatch.setattr(SW, "registry", lambda c: {})
        self.store = Store(None)
        self.store.set_control({"tryb": glob, "urzadzenia": {"falownik": True}, "przycisk": True, "sprzedaz": {"tryb": tryb, "min_soc": min_soc}})
        inv = {"tryby": "sensor.tryb"} if brand == "solis_esphome" else {}
        self.cfg = NS(inverter_brand=NAME.get(brand, brand), entities=NS(soc="sensor.soc", inverter=inv), battery_min_pct=10)
        self.blocks = [("2026-12-29T17:00", "2026-12-29T19:00", 50)]
        self.fresh = True

    def notice(self, k, pl, en):
        self.notes.append(k.split(":")[0])

    def inverter_call(self, dom, srv, data, confirmed=False):
        assert confirmed
        self.log.append((self.now, srv, data))
        if not self.accept:
            return
        if dom == "huawei_solar":
            self.st["sensor.f"]["state"] = "Discharging at 3200W until 50%" if srv == "forcible_discharge_soc" else "Stopped"
        elif dom == "ep_cube":
            self.st["sensor.m"]["state"] = "force_export" if srv == "force_export" else "self_consumption"
        elif dom == "hanchuess":
            assert data["sn"] == "x"
            self.st["sensor.f"]["state"] = "fast_discharging" if data["act"] == 3 else "idle"
        elif srv != "press":
            v = data.get("time", data.get("option", data.get("value")))
            self.st[data["entity_id"]]["state"] = str(v) if v is not None else srv.replace("turn_", "")
        if self.brand == "anker_x1":                              # zadana moc działa (i jest widoczna) tylko przy włączonym sterowaniu
            self.st["sensor.w"]["state"] = self.st["number.w"]["state"] if self.st["switch.m"]["state"] == "on" else "0"
        if self.brand == "fronius_modbus":                        # moc można wpisać dopiero w tym trybie
            m = self.st["select.m"]["state"] == "discharge_to_grid"
            self.st["number.dp"]["state"] = ("0" if self.st["number.dp"]["state"] == "unavailable" else self.st["number.dp"]["state"]) if m else "unavailable"
        if self.brand == "solaredge_modbus":                      # integracja: polecenie widać tylko w „Remote Control”
            r = self.st["select.a"]["state"] == "Remote Control"
            for e, v in (("select.b", "Maximize Self Consumption"), ("number.t", "3600")):
                if not r or self.st[e]["state"] == "unavailable":
                    self.st[e]["state"] = v if r else "unavailable"

    def set_givtcp(self, e, v, confirmed=False):
        from domplan.ha.client import HAClient
        HAClient._req, keep = lambda *a, **k: None, HAClient._req
        try:
            HAClient("http://x", "t").set_givtcp(e, v, confirmed=confirmed)      # prawdziwa lista dozwolonych encji
        finally:
            HAClient._req = keep
        self.inverter_call(e.split(".")[0], "set", {"entity_id": e, "option": v}, confirmed=True)

    def selling(self):
        return all(SW.matches(self.st[e]["state"], v, "czas") or str(self.st[e]["state"]).removesuffix(".0") == v for e, v in self.on.items() if e in self.st) and bool(self.on)

    def run(self, until, grid=-3000, each=None):
        while self.now < until:
            if self.selling():
                self.soc -= self.rate
            self.st["sensor.soc"] = {"state": str(round(self.soc))}
            if self.now.minute % 30 == 0 or not hasattr(self, "snap"):
                if self.fresh:
                    self.store.latest = self.snap = {"czas": self.now.strftime("%Y-%m-%dT%H:%M"), "sprzedaz": {"bloki": [
                        {"od": max(a, self.now.strftime("%Y-%m-%dT%H:%M")), "do": b, "cel": c} for a, b, c in self.blocks if b > self.now.strftime("%Y-%m-%dT%H:%M")]}}
            if each:
                each(self)
            self.last = SP.step(self, self.store, self.cfg, [{"kategoria": "falownik", "encje": {"gt_ladowanie_start": G + "charge_start_time_slot_1"}}],
                                self.st, self.snap, self.now, self.notice, {"siec": grid if self.selling() else 300})
            self.now += M

    def restored(self):
        skip = {"sensor.soc"} | IGNORE.get(self.brand, set())
        return {k: (self.first[k], v["state"]) for k, v in self.st.items() if k in self.first and k not in skip
                and not SW.matches(v["state"], self.first[k], "num") and not SW.matches(v["state"], self.first[k], "czas") and v["state"] != self.first[k]}


@pytest.mark.parametrize("brand", BRANDS)
def test_sells_in_the_planned_hours_and_puts_everything_back(monkeypatch, brand):
    r = Rig(monkeypatch, brand)
    r.run(D.replace(hour=16, minute=59))
    assert r.log == []
    r.run(D.replace(hour=17, minute=5))
    assert r.selling(), {e: r.st[e]["state"] for e in r.on}
    n = len(r.log)
    r.run(D.replace(hour=18, minute=59))
    assert len(r.log) == n, r.log[n:]                              # w trakcie nic nie jest przepisywane
    r.run(D.replace(hour=20))
    assert r.restored() == {} and not r.store.sale_copy().get("trwa")
    assert "sprzedaz" in r.notes and "sprzedaz_koniec" in r.notes and "sprzedaz_blad" not in r.notes
    assert {t for t, s, _ in r.log if t > D.replace(hour=17, minute=5)} == {D.replace(hour=19)}


@pytest.mark.parametrize("brand", BRANDS)
def test_stops_at_the_chosen_level(monkeypatch, brand):
    r = Rig(monkeypatch, brand, soc=60.0, min_soc=55)
    r.blocks = [("2026-12-29T17:00", "2026-12-29T19:00", 40)]      # nawet gdyby plan chciał zejść niżej
    r.on = {k: "55" if v == "50" and k.startswith("number") else v for k, v in r.on.items()}
    r.run(D.replace(hour=20))
    assert 53.9 < r.soc <= 55.5 and r.restored() == {}


@pytest.mark.parametrize("brand", BRANDS)
def test_trial_and_off_never_write(monkeypatch, brand):
    for tryb, glob, n in (("proba", "sterowanie", 1), ("sterowanie", "proba", 1), ("wyl", "sterowanie", 0), ("sterowanie", "doradca", 0)):
        r = Rig(monkeypatch, brand, tryb, glob)
        r.run(D.replace(hour=20))
        assert r.log == [] and len([x for x in r.store.trial_copy() if x.get("sprzedaz")]) == n


@pytest.mark.parametrize("brand", BRANDS)
def test_inverter_that_refuses_is_tried_twice_then_paused(monkeypatch, brand):
    r = Rig(monkeypatch, brand, accept=False)
    r.run(D.replace(hour=20))
    assert r.restored() == {} and "sprzedaz_pauza" in r.notes and not r.store.sale_copy().get("trwa")
    assert len(r.store.sale_copy()["starty"]) == 2


@pytest.mark.parametrize("brand", BRANDS)
def test_switching_off_stops_at_once(monkeypatch, brand):
    r = Rig(monkeypatch, brand)
    r.run(D.replace(hour=17, minute=20))
    r.store.set_control({**r.store.control_copy(), "tryb": "doradca"})
    r.run(D.replace(hour=17, minute=40))
    assert r.restored() == {} and not r.store.sale_copy().get("trwa")


@pytest.mark.parametrize("brand", BRANDS)
def test_stop_right_after_start_also_puts_back(monkeypatch, brand):
    r = Rig(monkeypatch, brand)
    r.run(D.replace(hour=17, minute=1))
    r.store.set_control({**r.store.control_copy(), "tryb": "proba"})
    r.run(D.replace(hour=17, minute=20))
    assert r.restored() == {} and not r.store.sale_copy().get("trwa")


@pytest.mark.parametrize("brand", BRANDS)
def test_unreadable_inverter_is_left_alone(monkeypatch, brand):
    r = Rig(monkeypatch, brand)
    for e in r.on:
        r.st[e]["state"] = "unavailable"
    r.run(D.replace(hour=18))
    assert r.log == []


@pytest.mark.parametrize("brand", BRANDS)
def test_plan_that_grows_is_followed(monkeypatch, brand):
    r = Rig(monkeypatch, brand)
    r.rate = 0.1

    def later(x):
        if x.now == D.replace(hour=18):
            x.blocks = [("2026-12-29T17:00", "2026-12-29T20:00", 50)]
            x.on.update({k: v.replace("19", "20") for k, v in x.on.items()})
    r.run(D.replace(hour=19, minute=50), each=later)
    assert r.store.sale_copy()["trwa"] and r.last["stan"] == "sprzedaje"
    assert all("19" not in str(r.st[e]["state"]) for e in r.on)
    r.run(D.replace(hour=21))
    assert r.restored() == {} and not r.store.sale_copy().get("trwa")


def test_plan_change_stops_and_waits_before_the_next_start(monkeypatch):
    r = Rig(monkeypatch, "foxess_modbus")

    def flip(x):
        if x.now.minute % 30 == 0:
            x.blocks = [("2026-12-29T17:00", "2026-12-29T19:00", 50)] if x.now.hour % 2 and x.now.minute == 0 else []
    r.run(D + timedelta(hours=8), each=flip)
    assert len(r.store.sale_copy().get("starty") or []) <= SP.MAX_STARTS and r.restored() == {}


def test_someone_else_changes_the_setting(monkeypatch):
    r = Rig(monkeypatch, "foxess_modbus")
    r.run(D.replace(hour=17, minute=20))
    r.st["select.w"]["state"] = "Back-up"
    r.run(D.replace(hour=20))
    assert r.st["select.w"]["state"] == "Back-up" and len(r.log) == 1      # cudzej zmiany nie cofamy i nie sprzedajemy dalej


def test_no_battery_reading_or_old_plan_ends_selling(monkeypatch):
    r = Rig(monkeypatch, "sigenergy")
    r.run(D.replace(hour=17, minute=10))
    r.run(D.replace(hour=17, minute=30), each=lambda x: x.st.update({"sensor.soc": {"state": "unavailable"}}))
    assert r.restored() == {} and not r.store.sale_copy().get("trwa")
    r = Rig(monkeypatch, "sigenergy")
    r.blocks = [("2026-12-29T17:00", "2026-12-30T04:00", 50)]
    r.rate = 0
    r.run(D.replace(hour=17, minute=10))
    r.fresh = False
    r.run(D.replace(hour=21))
    assert r.restored() == {} and not r.store.sale_copy().get("trwa")


def test_no_power_to_the_grid_is_noticed(monkeypatch):
    r = Rig(monkeypatch, "solis_esphome")
    r.run(D.replace(hour=20), grid=200)
    assert "sprzedaz_pauza" in r.notes and r.restored() == {}


def test_restart_during_selling(monkeypatch, tmp_path):
    r = Rig(monkeypatch, "solis_esphome")
    s = Store(tmp_path)
    s.set_control(r.store.control_copy())
    r.store = s
    r.run(D.replace(hour=17, minute=10))
    r.store = Store(tmp_path)
    assert r.store.sale_copy()["trwa"] and r.store.control["sprzedaz"] == {"tryb": "sterowanie", "min_soc": 50}
    r.run(D.replace(hour=20))
    assert r.restored() == {}


def test_a_refused_end_keeps_trying_and_warns(monkeypatch):
    r = Rig(monkeypatch, "foxess_modbus")
    r.run(D.replace(hour=18, minute=59))
    r.accept = False
    r.run(D.replace(hour=20))
    assert "sprzedaz_blad" in r.notes and r.store.sale_copy()["trwa"]
    r.accept = True
    r.run(D.replace(hour=21))
    assert r.restored() == {} and not r.store.sale_copy().get("trwa")


def test_short_test_on_a_real_inverter(monkeypatch):
    """Krótka próba: działa też, gdy plan nie sprzedaje, i sama się kończy."""
    r = Rig(monkeypatch, "solis_esphome", tryb="wyl")
    r.blocks, r.on = [], {"number.i_rozladowanie_start_godzina": "16", "number.i_rozladowanie_stop_minuta": "21"}
    r.run(D.replace(minute=10))
    r.store.sale_update(test_do="2026-12-29T16:21:00")
    r.run(D.replace(minute=15))
    assert r.selling()
    r.run(D.replace(minute=40))
    assert r.restored() == {} and "sprzedaz_test" in r.notes and r.store.sale_copy()["ostatnia"]["moc_w"] == 3000
    n = len(r.log)
    r.run(D.replace(hour=20))
    assert len(r.log) == n


def test_solax_modbus_sends_the_times_with_the_button(monkeypatch):
    r = Rig(monkeypatch, "solis_solax_modbus")
    r.run(D.replace(hour=20))
    assert [s for _, s, _ in r.log].count("press") == 2 and r.log[-1][1] == "press"


@pytest.mark.parametrize("brand,rows,text", [
    ("deye_solarman", [("time.a", "timed_charge_1_start", "00:00"), ("time.b", "timed_charge_1_end", "00:00")], "Afore"),
    ("foxess_modbus", [("select.w", "work_mode", "Self Use", opt("Self Use", "Back-up"))], "Force Discharge"),
    ("solax_modbus", [("select.w", "charger_use_mode", "Self Use Mode")], "GEN4"),
    ("solis_esphome", [("number.i_ladowanie_start_godzina", "", "1")], "godzin rozładowania"),
    ("tesla_powerwall", [("sensor.x", "x", "1")], "nie pozwala")])
def test_says_why_an_inverter_cannot_sell(monkeypatch, brand, rows, text):
    monkeypatch.setitem(BRANDS, brand, (rows, {}))
    r = Rig(monkeypatch, brand)
    r.run(D.replace(hour=18))
    assert r.log == [] and not r.store.sale_info["moze"] and text in r.store.sale_info["powod"]["pl"]


def test_solis_without_timed_mode_says_so(monkeypatch):
    r = Rig(monkeypatch, "solis_esphome", rows=HM[:-1] + [("sensor.tryb", "", "33: Self-Use")])
    r.run(D.replace(hour=18))
    assert r.log == [] and "Time of Use" in r.store.sale_info["powod"]["pl"]


def test_charging_controller_does_not_undo_the_sale():
    """Błędy sprzedaży nie wstrzymują ładowania i nie wyglądają jak pętla."""
    from domplan.ha import apply as A
    s = Store(None)
    for i in range(10):
        s.add_write({"id": str(i), "czas": (D + i * M).strftime("%Y-%m-%dT%H:%M:%S"), "zrodlo": "auto", "urzadzenie": "sprzedaz", "sterownik": "sprzedaz", "wynik": "blad",
                     "zmiany": [{"rola": "sprzedaz_tryb", "encja": "select.w", "ustaw": "ab"[i % 2], "stan": "wyslane"}]})
    assert A.loop_detected(s, D + timedelta(hours=1)) is None
    assert s.writes_stats("2026-12-29")["today"] == 10               # ale licznik pamięci falownika je widzi


# ---- plan -----------------------------------------------------------------------------------------------------
def slots(export):
    return [Slot(D.replace(hour=0) + i * timedelta(minutes=30), 0.0, 0.3, 10 if 2 <= i % 48 < 12 else 30, export if 34 <= i % 48 < 38 else 5) for i in range(96)]


SITE = SiteSpec(battery=BatterySpec(capacity_kwh=20, reserve_pct=10), export_limit_w=5000)


@pytest.mark.parametrize("floor", [0, 30, 50, 80])
def test_plan_never_sells_below_the_level(floor):
    cfg = PlannerConfig(export_floor_kwh=20 * floor / 100)
    p = plan(SITE, slots(60), 18, cfg)
    sold = [x for x in p if x.state is BatteryState.EXPORT]
    assert sold and all(x.soc_end_kwh >= 20 * floor / 100 - 1e-6 for x in sold)
    b = Brain(SITE, cfg, HotWaterSpec())
    for start in (18, 9, 5):                                          # także gdy bateria jest pustsza, niż plan myślał
        played, _ = b.follow(Candidate("x", p), slots(60), start)
        for x in played:
            if x.state is BatteryState.EXPORT and x.export_kwh > 0.01:
                assert x.soc_end_kwh >= 20 * floor / 100 - 0.2


def test_plan_does_not_sell_when_it_does_not_pay():
    assert not [x for x in plan(SITE, slots(5), 18, PlannerConfig()) if x.state is BatteryState.EXPORT]


def test_blocks_from_the_plan():
    b = SP.blocks(plan(SITE, slots(60), 18, PlannerConfig(export_floor_kwh=10)), SITE, 50)
    assert len(b) == 1 and b[0]["od"].endswith("T17:00") and b[0]["cel"] >= 50 and b[0]["kwh"] > 1


def test_sells_the_planned_amount_first_and_leaves_the_rest_for_the_house():
    """Plan rozkłada małą sprzedaż na wiele godzin; falownik sprzedaje pełną mocą, więc cel nie może obejmować zużycia domu z tych godzin."""
    from dataclasses import replace
    p = plan(SITE, slots(5), 18, PlannerConfig(export_allowed=lambda s: False))
    small = [replace(x, state=BatteryState.EXPORT, export_kwh=0.2, soc_end_kwh=x.soc_end_kwh - 0.2 * (k + 1)) if 30 <= (k := i) < 40 else x for i, x in enumerate(p)]
    b, = SP.blocks(small, SITE, 20)
    assert b["kwh"] == 2.0 and b["do"].endswith("T16:00")            # 2 kWh to dwie półgodziny, nie pięć godzin
    start = small[30].soc_start_kwh
    assert start - 3.2 < b["cel"] / 5 < start - 2.0
    played, _ = Brain(SITE, PlannerConfig(), HotWaterSpec()).follow(Candidate("x", small), slots(5), 18)
    assert abs(sum(x.export_kwh for x in played) - 2.0) < 0.05 and [x.state for x in played].count(BatteryState.EXPORT) == 2


# ---- cały przebieg: od taryfy do wybranego planu --------------------------------------------------------------
def test_whole_run_plans_selling_only_when_it_will_be_done():
    from datetime import time, timezone

    from house import House, check_screens, config, typical_days

    from domplan.inputs import Rate, Tariff
    now = datetime(2026, 12, 26, 14, 1, tzinfo=timezone.utc)
    cfg = config(tariff=Tariff((Rate(time(1), time(8), 5.0), Rate(time(8), time(1), 30.0)), 28.0))
    import domplan.ha.snapshot as SN
    from domplan.ha.live import run_once

    def go(sell):
        h = House(typical_days(now + timedelta(days=1)), lambda n, d: [0.0] * 48, soc=90)
        h.now, h.out = now, {}
        r = run_once(cfg, h, now, publish=True, sell=sell)
        s = SN.build(r, cfg, Store(None), 1.0)
        assert check_screens(r, s, h.out) == []
        return s
    off = go(None)
    assert off["sprzedaz"] is None and not [p for p in off["plan"] if p["stan"] == "export"]
    trial = go({"tryb": "proba", "min_soc": 40, "aktywna": False, "trwa": False})
    assert not [p for p in trial["plan"] if p["stan"] == "export"] and trial["sprzedaz"]["bloki"] and trial["sprzedaz"]["zysk_p"] > 10
    on = go({"tryb": "sterowanie", "min_soc": 40, "aktywna": True, "trwa": False})
    assert [p for p in on["plan"] if p["stan"] == "export"] and on["sprzedaz"]["bloki"] and all(b["cel"] >= 40 for b in on["sprzedaz"]["bloki"])
    assert not [c for c in on["zmiany"] if c["klucz"] == "chg.export"]


def test_never_charges_at_the_day_price_only_to_sell(monkeypatch):
    """Eksport droższy niż dzienny import: bez tej granicy plan ładowałby z sieci w dzień, żeby sprzedać. Solis ma jedno okno ładowania, więc by tego nie zrobił."""
    from datetime import time

    from domplan.ha import live as LV
    s = slots(45)
    s = [Slot(x.start, 0.0, 0.3, 8.5 if 1 <= i % 48 < 11 else 30, 45) for i, x in enumerate(s)]
    b = Brain(SITE, PlannerConfig(export_allowed=lambda x: False), HotWaterSpec())
    adapter = NS(export_allowed=lambda x: True)
    info, on = LV._sale_plan(b, s, 18, BatteryState.NORMAL, NS(battery_min_pct=10, battery_kwh=20, cheap_window=(time(0, 30), time(5, 30))), adapter, {"tryb": "sterowanie", "aktywna": True, "min_soc": 50})
    p = plan(SITE, s, 18, on)
    assert info["bloki"] and any(x.state is BatteryState.EXPORT for x in p)
    assert all(x.slot.import_p < 9 for x in p if x.state is BatteryState.CHARGE)
    free = plan(SITE, s, 18, PlannerConfig(export_floor_kwh=10))
    assert any(x.slot.import_p > 9 for x in free if x.state is BatteryState.CHARGE)      # bez granicy: błąd, który tu pilnujemy



@pytest.mark.parametrize("cheap,export,use", [(8.5, 45, 0.3), (7, 45, 0.5), (7, 60, 0.9), (28, 45, 0.3), (28, 60, 0.6)])
@pytest.mark.parametrize("soc", [4, 12, 19])
def test_selling_never_splits_or_moves_the_charging(cheap, export, use, soc):
    """Drogi eksport: bez sprzedaży w tanim oknie i bez ładowania w półgodzinach, w których plan bez sprzedaży nie ładuje. 28 p = jedna cena całą dobę."""
    from datetime import time

    from domplan.ha import live as LV
    flat = cheap == 28
    win = (time(0), time(0)) if flat else (time(0, 30), time(5, 30))
    s = [Slot(x.start, 0.0, use, cheap if 1 <= i % 48 < 11 else 28, export) for i, x in enumerate(slots(5))]
    in_win = lambda x: not flat and time(0, 30) <= x.start.time() < time(5, 30)      # noqa: E731
    b = Brain(SITE, PlannerConfig(export_allowed=lambda x: False), HotWaterSpec())
    base = {x.slot.start for x in plan(SITE, s, soc, b.cfg) if x.state is BatteryState.CHARGE}
    _, on = LV._sale_plan(b, s, soc, BatteryState.NORMAL, NS(battery_min_pct=10, battery_kwh=20, cheap_window=win), NS(export_allowed=lambda x: True), {"tryb": "sterowanie", "aktywna": True, "min_soc": 30})
    p = plan(SITE, s, soc, on)
    assert not [x.slot.start for x in p if x.state is BatteryState.EXPORT and in_win(x.slot)]
    assert not [x.slot.start for x in p if x.state is BatteryState.CHARGE and not in_win(x.slot) and x.slot.start not in base]


# ---- interfejs --------------------------------------------------------------------------------------------------
def test_settings_page_saves_selling_only_after_confirmation(monkeypatch):
    import json
    import threading
    import urllib.error
    import urllib.request

    from domplan.ha import web
    r = Rig(monkeypatch, "solis_esphome", tryb="wyl")
    r.store.latest = {"czas": "2026-12-29T16:00", "plan": []}
    r.states = lambda: r.st
    r.state = lambda e: {"state": "80"}
    run = NS(client=r, cfg_factory=lambda: r.cfg, local_now=lambda: D, _step=threading.Lock(), collector=None)
    r.cfg.entities.missing = []
    monkeypatch.setattr("domplan.ha.devices.all_devices", lambda *a: [])
    srv = web.serve(r.store, run, "127.0.0.1", 0, allow=("127.0.0.1",))
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def post(path, body):
        q = urllib.request.Request(base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            return json.loads(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(q).read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read())
    ctl = {"tryb": "sterowanie", "urzadzenia": {"falownik": True}}
    try:
        assert not post("/api/sterowanie", {**ctl, "sprzedaz": {"tryb": "sterowanie", "min_soc": 40}})["ok"]
        assert SP.mode(r.store.control_copy()) == "wyl"
        assert post("/api/sterowanie", {**ctl, "sprzedaz": {"tryb": "sterowanie", "min_soc": 40}, "potwierdzam_sprzedaz": True})["ok"]
        assert SP.mode(r.store.control_copy()) == "sterowanie"
        assert post("/api/sterowanie", {**ctl, "debug": True})["ok"]                  # inna zmiana niczego tu nie kasuje
        assert SP.normal(r.store.control["sprzedaz"]) == {"tryb": "sterowanie", "min_soc": 40}
        assert not post("/api/sprzedaz_test", {})["ok"] and post("/api/sprzedaz_test", {"potwierdzam": True})["ok"]
        assert r.store.sale_copy()["test_do"] == "2026-12-29T16:11:00"
    finally:
        srv.shutdown()
