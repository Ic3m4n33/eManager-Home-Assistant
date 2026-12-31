"""Marki z marki.py na udawanych falownikach: rozpoznawanie, ładowanie z sieci, oddanie ustawień, awarie.

Klucze, unique_id i zachowanie pochodzą z kodu integracji (grudzień 2026), nie z żywego sprzętu. Sprzedaż: test_battery_export.py,
cały dom naraz: test_whole_house_inverters.py."""
import random
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import pytest
from test_inverter_writes import Store, plan

from domplan.ha import devices as DV
from domplan.ha import drivers as D
from domplan.ha import inverters as INV
from domplan.ha import marki as MK
from domplan.ha import pilnuj as P
from domplan.ha import sterowniki as SW
from domplan.ha.client import HAClient, HAError

T = datetime(2026, 12, 25)
M = timedelta(minutes=1)
W, KW, PC = ("W", "power"), ("kW", "power"), ("%", "battery")


@pytest.fixture(autouse=True)
def _reg():
    old = D.REG
    D.set_registry({})
    yield
    D.set_registry(old)


# ---- rozpoznawanie: nazwy encji są przypadkowe, liczy się tylko to, co daje integracja ----------------------------------
R5 = ("bateria_procent", "moc_pv", "zuzycie_domu", "moc_baterii", "moc_sieci_falownik")
# (integracja, marka, wzór unique_id, czy jest translation_key, {rola: klucz}, co jeszcze jest obok (mylące))
SEEN = [
    ("lxp_modbus", "luxpower", "01ENT_{n}_{k}", False, dict(zip(R5, ("battery_soc", "pv_power", "load_power", "battery_flow", "grid_flow"))), ["pv1_power", "eps_power", "battery_voltage", "charge_power"]),
    ("eg4_web_monitor", "luxpower", "4512670001_{k}", False, dict(zip(R5, ("state_of_charge", "pv_total_power", "consumption_power", "battery_power", "grid_power"))), ["pv1_power", "grid_power_l1", "grid_power_l2", "eps_power"]),
    ("growatt_modbus", "growatt_modbus", "01ENT_{k}", False, dict(zip(R5, ("battery_soc", "pv_total_power", "house_consumption", "battery_power", "grid_power"))), ["pv1_power", "battery_charge_power", "power_to_grid", "ac_power"]),
    ("growatt_server", "growatt_cloud", "TLX1-{k}", True, dict(zip(R5[:3], ("tlx_statement_of_charge", "tlx_internal_wattage", "tlx_pac_to_local_load"))), ["tlx_wattage_1", "tlx_battery_1_charge_w", "tlx_pac_to_grid_total"]),
    ("victron_gx", "victron_gx", "c0619ab_system_0_{k}", True, dict(zip(R5, ("system_dc_battery_soc", "system_dc_pv_power", "system_consumption_power_l1", "system_dc_battery_power", "system_grid_power_l1"))),
     ["system_ac_loads_l1x", "system_dc_battery_charge_power", "system_critical_loads_l1"]),
    ("fronius", "fronius", "SN9-{k}", True, dict(zip(R5, ("state_of_charge", "power_photovoltaics", "power_load", "power_battery", "power_grid"))), ["power_battery_charge", "power_battery_discharge", "power_grid_import", "power_grid_export", "power_ac"]),
    ("fronius_modbus", "fronius_modbus", "fm_{k}", False, dict(zip(R5, ("soc", "pv_power", "load", "storage_power", "m1_power"))), ["soc_minimum_x", "mppt1_power", "max_power", "ac_power"]),
    ("teslemetry", "tesla_cloud", "12345-{k}", True, dict(zip(R5, ("percentage_charged", "solar_power", "load_power", "battery_power", "grid_power"))), ["generator_power", "grid_services_power"]),
    ("tesla_fleet", "tesla_cloud", "12345-{k}", True, dict(zip(R5, ("percentage_charged", "solar_power", "load_power", "battery_power", "grid_power"))), ["generator_power"]),
    ("enphase_envoy", "enphase", "1220_{k}", True, dict(zip(R5, ("aggregated_soc", "current_power_production", "current_power_consumption", "battery_discharge", "balanced_net_consumption"))), ["production_phase_l1", "available_energy"]),
    ("alphaess_modbus", "alphaess_modbus", "alphaess_{k}", False, dict(zip(R5, ("soc_battery", "current_pv_production", "current_house_load", "power_battery", "power_grid"))), ["power_inverter", "pv1_power"]),
    ("alphaess", "alphaess_cloud", "01ENT_AL700 - {k}", False, dict(zip(R5, ("Instantaneous Battery SOC", "Instantaneous Generation", "Instantaneous Load", "Instantaneous Battery I/O", "Instantaneous Grid I/O Total"))),
     ["Instantaneous Grid I/O L1", "Instantaneous PPV1", "Solar Production"]),
    ("anker_x1", "anker_x1", "ax1_{k}", False, dict(zip(R5, ("soc", "pv_power", None, "battery_power", "meter_total_power"))), ["pv1_power", "active_power"]),
    ("ep_cube", "ep_cube", "dev7_{k}", True, dict(zip(R5, ("battery_soc", "solar_power", "load_power", "battery_power", "grid_power"))), ["backup_loads_power", "ev_power"]),
    ("hanchuess", "hanchu", "HC123_{k}", True, dict(zip(R5, ("battery_soc", "pv_power", "load_power", "battery_power", "grid_power"))), ["bypass_power", "pv1_power"]),
    ("kostal_plenticore", "kostal", "ko_{k}", True, dict(zip(R5, ("battery_soc", "solar_power", "home_power", "battery_power", "grid_power"))), ["home_power_from_solar", "dc_power"]),
    ("foxess", "foxess_cloud", "60BH5020A1{k}", False, dict(zip(R5[:3], ("bat-soc", "pv-power", "load-power"))), ["pv1-power", "bat-soc1", "s-power"]),
]


def ha(platforma, wzor, klucze, dev="d", tkey=True, n0=0, seed=1):
    """→ (stany, rejestr, {klucz: encja}); nazwy encji przypadkowe, jak po zmianie nazw albo w innym języku."""
    r, st, reg, ids = random.Random(seed), {}, {}, {}
    for i, k in enumerate(klucze):
        eid = f"sensor.{r.choice(['akku', 'dom', 'wr', 'haus'])}_{n0 + i}"
        pct = "soc" in k.lower() or k in ("state_of_charge", "percentage_charged") or k.endswith("statement_of_charge")
        st[eid] = {"state": "50" if pct else str(100 + i), "attributes": {"unit_of_measurement": "%" if pct else "W", "device_class": "battery" if pct else "power"}}
        reg[eid] = {"platforma": platforma, "klucz": k.lower() if tkey else "", "uid": wzor.format(k=k, n=i), "urzadzenie": dev, "producent": "", "model": "", "nazwa_urz": dev, "wpis": "e1", "sn": "", "via": ""}
        ids[k] = eid
    return st, reg, ids


@pytest.mark.parametrize("plat,marka,wzor,tkey,role,obok", SEEN, ids=[s[0] for s in SEEN])
def test_recognised_in_any_home(plat, marka, wzor, tkey, role, obok):
    st, reg, ids = ha(plat, wzor, [*[k for k in role.values() if k], *obok], tkey=tkey)
    INV.prepare(reg)
    D.set_registry(reg)
    ents = DV.entity_list(st, reg)
    assert D.guess(list(st)) == marka == DV.driver_for(ents)
    got = DV.detect("falownik", marka, ents)["encje"]
    assert {r: got.get(r) for r in role} == {r: ids.get(k) for r, k in role.items()}


def test_victron_three_phases_are_not_one():
    """Jedna faza z trzech to nie cały dom: eManager jej nie bierze, tylko daje do wyboru."""
    keys = ["system_dc_battery_soc", "system_dc_pv_power", "system_dc_battery_power", *[f"system_{x}_power_l{i}" for x in ("grid", "consumption") for i in (1, 2, 3)]]
    st, reg, _ = ha("victron_gx", "c0_system_0_{k}", keys)
    INV.prepare(reg)
    D.set_registry(reg)
    got = DV.detect("falownik", "victron_gx", DV.entity_list(st, reg))["encje"]
    assert got["moc_pv"] and got.get("moc_sieci_falownik") is None and got.get("zuzycie_domu") is None


def test_a_tesla_car_is_not_an_inverter():
    st, reg, _ = ha("teslemetry", "LRW1-{k}", ["battery_level", "charger_power", "battery_range", "drive_state_power"], dev="auto")
    D.set_registry(reg)
    ents = DV.entity_list(st, reg)
    assert D.guess(list(st)) is None and INV.find(ents) == []
    st2, reg2, ids = ha("teslemetry", "99-{k}", ["percentage_charged", "solar_power", "load_power", "battery_power", "grid_power"], dev="dom", n0=50)
    st, reg = {**st, **st2}, {**reg, **reg2}
    D.set_registry(reg)
    ents = DV.entity_list(st, reg)
    assert [u["marka"] for u in INV.find(ents)] == ["tesla_cloud"] and set(ids.values()) == INV.find(ents)[0]["ids"]


# ---- falowniki --------------------------------------------------------------------------------------------------------
def tak(*o):
    return {"options": list(o)}


EN = tak("Disabled", "Enabled")
PR = tak("Load Priority", "Battery Priority", "Grid Priority")
INW = {   # nazwa: (marka, {encja: (klucz, stan, atrybuty)})
    "lux": ("luxpower", {"time.a": ("ac_charging_start_time", "00:00:00", {}), "time.b": ("ac_charging_end_time", "00:00:00", {}), "time.a1": ("ac_charging_start_time_1", "00:00:00", {}), "time.b1": ("ac_charging_end_time_1", "00:00:00", {}),
                         "switch.on": ("ac_charging", "off", {}), "number.soc": ("ac_charge_soc_limit", "100", {"max": 101}), "select.t": ("ac_charge_type", "Disable", tak("Disable", "According to Time", "According to SOC and Time"))}),
    "eg4": ("luxpower", {"time.a": ("ac_charge_start_time_1", "00:00:00", {}), "time.b": ("ac_charge_end_time_1", "00:00:00", {}), "time.a1": ("ac_charge_start_time_2", "00:00:00", {}), "time.b1": ("ac_charge_end_time_2", "00:00:00", {}),
                         "switch.on": ("ac_charge", "off", {}), "number.soc": ("ac_charge_soc_limit", "100", {})}),
    "sph": ("growatt_modbus", {f"{d}.{n}{i}": (f"time_period_{i}_{k}", v, a) for i in (1, 2, 3) for d, n, k, v, a in (("time", "a", "start", "00:00:00", {}), ("time", "b", "end", "00:00:00", {}), ("select", "e", "enable", "Disabled", EN))}
            | {"select.ac": ("ac_charge_enable", "Disabled", EN), "number.soc": ("charge_stopped_soc", "100", {})}),
    "mod": ("growatt_modbus", {f"{d}.{n}{i}": (f"mod_tou_{i}_{k}", v, a) for i in range(1, 10) for d, n, k, v, a in (("time", "a", "start", "00:00:00", {}), ("time", "b", "end", "00:00:00", {}), ("select", "e", "enable", "Disabled", EN),
                                                                                                                       ("select", "p", "priority", "Load Priority", PR))} | {"select.ac": ("allow_grid_charge", "Disabled", EN)}),
    "victron": ("victron_gx", {f"{d}.{n}{i}": (f"system_ess_schedule_charge_{i}_{k}", v, a) for i in range(5) for d, n, k, v, a in (("time", "a", "start", "00:00:00", {}), ("number", "d", "duration", "0", {"max": 1440}), ("number", "s", "soc", "100", {}),
                                                                                                                                      ("select", "w", "days", "disabled_every_day", tak("every_day", "disabled_every_day", "weekdays")), ("switch", "e", "enabled", "off", {}))}),
    "fronius": ("fronius", {"number.c": ("battery_charge_power_limit", "100", {}), "switch.c": ("battery_charge_power_limit_enabled", "off", {}), "number.d": ("battery_discharge_power_limit", "80", {}),
                            "switch.d": ("battery_discharge_power_limit_enabled", "off", {}), "switch.g": ("battery_grid_charging", "off", {})}),
    "froniusmb": ("fronius_modbus", {"select.m": ("ext_control_mode", "Auto", tak("Auto", "Charge from Grid", "Discharge to Grid", "Block Charging", "Block Discharging")), "number.p": ("grid_charge_power", "unavailable", {"max": 5000})}),
    "tesla": ("tesla_cloud", {"number.r": ("backup_reserve_percent", "20", {}), "switch.g": ("components_disallow_charge_from_grid_with_solar_installed", "off", {})}),
    "enphase": ("enphase", {"switch.g": ("charge_from_grid", "off", {}), "select.m": ("storage_mode", "self_consumption", tak("backup", "self_consumption", "savings"))}),
    "alpha": ("alphaess_modbus", {"switch.f": ("force_charging", "off", {}), "number.p": ("force_charging_power", "5", {"max": 20}), "number.s": ("force_charging_cutoff_soc", "100", {}), "number.t": ("force_charging_duration", "120", {})}),
    "anker": ("anker_x1", {"switch.m": ("modbus_control", "off", {}), "number.w": ("battery_setpoint", "0", {"min": -6000, "max": 6000}), "sensor.w": ("battery_setpoint", "0", {})}),
    "epcube": ("ep_cube", {"sensor.m": ("operating_mode", "self_consumption", {}), "select.m": ("operating_mode_select", "self_consumption", tak("self_consumption", "time_of_use", "backup"))}),
    "hanchu": ("hanchu", {"sensor.f": ("inverter_status", "idle", {}), "switch.fc": ("fast_charge", "off", {}), "switch.fd": ("fast_discharge", "off", {}), "select.m": ("work_mode", "Self-consumption", tak("Self-consumption", "Backup Energy", "User-defined", "Off-grid"))}),
}
OKNA = ("lux", "eg4", "sph", "mod", "victron")
ZAD = [k for k in INW if k not in OKNA]
ZOSTAJE = {"froniusmb": {"number.p"}, "alpha": {"number.p", "number.s", "number.t"}, "anker": {"number.w", "sensor.w"}}      # działają tylko przy włączonym sterowaniu


class Dom:
    """Falownik jednej marki z baterią: ładuje się dokładnie wtedy, kiedy każą mu to jego ustawienia."""

    def __init__(self, monkeypatch, typ, soc=60.0, mode="sterowanie", accept=True, mix=False, **over):
        self.typ, (self.marka, rows) = typ, INW[typ]
        self.st = {e: {"state": over.get(e.replace(".", "_"), v), "attributes": dict(a)} for e, (k, v, a) in rows.items()}
        self.es = [{"id": e, "domena": e.split(".")[0], "klucz": "" if mix else k, "uid": "x_" + k, "urzadzenie": "d", "platforma": ""} for e, (k, *_) in rows.items()]
        self.first = {e: s["state"] for e, s in self.st.items()}
        self.soc, self.accept, self.sent, self.notes, self.lad, self.timer, self.now = soc, accept, [], [], [], None, T
        self.store = Store(mode)
        self.cfg = NS(inverter_brand=self.marka, entities=NS(soc="sensor.soc", inverter={}), charge_w=4000, grid_charge_max_w=None)
        monkeypatch.setattr(SW, "inverter_entities", lambda *a: self.es)
        monkeypatch.setattr(SW, "registry", lambda c: {})
        self.fizyka()

    def v(self, e): return self.st[e]["state"]

    def inverter_call(self, dom, srv, data, confirmed=False, timeout=None):
        assert confirmed and (dom, srv) in HAClient.INVERTER_CALLS, (dom, srv)
        self.sent.append((self.now, data.get("entity_id", srv), data.get("time", data.get("option", data.get("value", data.get("act", srv))))))
        if not self.accept:
            if dom == "ep_cube":                              # tu nie ma czego odczytać: odmowę zgłasza sama akcja
                raise HAError("HTTP 500")
            return
        if dom == "ep_cube":
            self.timer = (self.now + data["duration_minutes"] * M, data["target_pct"]) if srv == "force_charge" else None
        elif dom == "hanchuess":
            assert data["sn"] == "x"
            self.timer = (self.now + timedelta(seconds=data["duration"]), 100) if data["act"] == 2 else None
        else:
            e, x = data["entity_id"], data.get("time", data.get("option", data.get("value")))
            assert self.v(e) != "unavailable", f"{e} jest teraz niedostępne"
            assert "options" not in self.st[e]["attributes"] or x in self.st[e]["attributes"]["options"], (e, x)
            if self.typ == "tesla" and e == "number.r":
                assert not 80 < float(x) < 100, "Tesla nie przyjmuje rezerwy 81–99%"
            self.st[e]["state"] = str(x) if x is not None else srv.replace("turn_", "")
            if self.typ == "alpha" and e == "switch.f":
                self.timer = self.now + float(self.v("number.t")) * M if self.v(e) == "on" else None
            if self.typ == "victron" and e[:8] in ("select.w", "switch.e"):       # włącznik i dni to w Victronie ta sama liczba (ze znakiem)
                on = self.v(e) in ("on", "every_day")
                self.st["select.w" + e[8:]]["state"], self.st["switch.e" + e[8:]]["state"] = "every_day" if on else "disabled_every_day", "on" if on else "off"
        self.fizyka()

    def fizyka(self):
        """To, co integracja albo falownik robi sam."""
        if self.typ == "froniusmb":
            on = self.v("select.m") == "Charge from Grid"
            self.st["number.p"]["state"] = ("0" if self.v("number.p") == "unavailable" else self.v("number.p")) if on else "unavailable"
        if self.typ == "epcube":
            self.st["sensor.m"]["state"] = self.v("select.m")
        if self.typ == "alpha" and self.timer and (self.now >= self.timer or self.soc >= float(self.v("number.s"))):
            self.st["switch.f"]["state"], self.timer = "off", None
        if self.typ in ("epcube", "hanchu") and self.timer and (self.now >= self.timer[0] or self.soc >= self.timer[1]):
            self.timer = None
        if self.typ == "hanchu":
            self.st["sensor.f"]["state"] = "fast_charging" if self.timer else "idle"
        if self.typ == "anker":
            self.st["sensor.w"]["state"] = self.v("number.w") if self.v("switch.m") == "on" else "0"

    def w_oknie(self, a, b):
        a, b, t = SW._mins(self.v(a)), SW._mins(self.v(b)), self.now.hour * 60 + self.now.minute
        return a <= t < (1440 if b == 1439 else b)

    def laduje(self):
        """Czy przy tych ustawieniach falownik bierze teraz prąd z sieci do baterii."""
        v, t = self.v, self.typ
        if t in ("lux", "eg4"):
            return v("switch.on") == "on" and (t == "eg4" or "Time" in v("select.t")) and self.soc < float(v("number.soc")) and (self.w_oknie("time.a", "time.b") or self.w_oknie("time.a1", "time.b1"))
        if t == "sph":
            return v("select.ac") == "Enabled" and self.soc < float(v("number.soc")) and any(v(f"select.e{i}") == "Enabled" and self.w_oknie(f"time.a{i}", f"time.b{i}") for i in (1, 2, 3))
        if t == "mod":
            return v("select.ac") == "Enabled" and self.soc < 100 and any(v(f"select.e{i}") == "Enabled" and v(f"select.p{i}") == "Battery Priority" and self.w_oknie(f"time.a{i}", f"time.b{i}") for i in range(1, 10))
        if t == "victron":
            x = self.now.hour * 60 + self.now.minute
            return any(v(f"switch.e{i}") == "on" and (x - SW._mins(v(f"time.a{i}"))) % 1440 < float(v(f"number.d{i}")) and self.soc < float(v(f"number.s{i}")) for i in range(5))
        if t == "fronius":
            return v("switch.g") == "on" and v("switch.d") == "on" and float(v("number.d")) < 0 and self.soc < 100
        if t == "froniusmb":
            return v("select.m") == "Charge from Grid" and v("number.p") not in ("unavailable", "0") and self.soc < 100
        if t == "tesla":
            return v("switch.g") == "on" and self.soc < float(v("number.r"))
        if t == "enphase":
            return v("switch.g") == "on" and v("select.m") == "backup" and self.soc < 100
        if t == "alpha":
            return v("switch.f") == "on" and self.soc < float(v("number.s")) and float(v("number.p")) > .5
        if t == "anker":
            return v("switch.m") == "on" and float(v("number.w")) < 0 and self.soc < 100
        return bool(self.timer)

    def trzyma(self):
        """Czy przy tych ustawieniach bateria nie oddaje prądu, chociaż się nie ładuje."""
        v, t, x = self.v, self.typ, self.now.hour * 60 + self.now.minute
        if t in OKNA:                                         # w oknie ładowania (także po dojściu do celu) dom bierze prąd z sieci
            if t == "victron":
                return any(v(f"switch.e{i}") == "on" and (x - SW._mins(v(f"time.a{i}"))) % 1440 < float(v(f"number.d{i}")) for i in range(5))
            soc, self.soc = self.soc, 0
            try:
                return self.laduje()
            finally:
                self.soc = soc
        return {"fronius": lambda: v("switch.d") == "on" and float(v("number.d")) <= 0, "froniusmb": lambda: v("select.m") in ("Charge from Grid", "Block Discharging"), "tesla": lambda: self.soc <= float(v("number.r")),
                "enphase": lambda: v("select.m") == "backup", "alpha": lambda: v("switch.f") == "on", "anker": lambda: v("switch.m") == "on", "epcube": lambda: bool(self.timer) or v("select.m") == "backup",
                "hanchu": lambda: bool(self.timer) or v("select.m") == "Backup Energy"}[t]()

    def run(self, start, hours, a=None, b=None, cel=90, each=None, daily=True):
        self.now = start
        for m in range(int(hours * 60)):
            self.now = start + m * M
            if m % 30 == 0:
                snap = plan(self.now, a, b, lambda n: cel, daily) if a else {"czas": self.now.isoformat(), "plan": []}
            self.fizyka()
            if each:
                each(self)
            on = self.laduje()
            self.soc = min(100.0, self.soc + .35) if on else self.soc if self.trzyma() else max(10.0, self.soc - .05)
            self.lad.append((self.now, on, self.soc))
            self.st["sensor.soc"] = {"state": str(round(self.soc)), "attributes": {}}
            P.tick(self.store, P.readings(self.marka, {}, self.st, [], self.es), self.now, self.marka)
            self.last = SW.step(self, self.store, self.cfg, [], self.st, snap, self.now, lambda k, pl, en: self.notes.append(k.split(":")[0]))
        return self

    def zmienione(self):
        return {e: (x, self.v(e)) for e, x in self.first.items() if e not in ZOSTAJE.get(self.typ, ()) and not SW.matches(self.v(e), x, "czas") and str(self.v(e)).removesuffix(".0") != x}

    def poza(self, a, b):
        """Minuty ładowania poza [a, b) – z minutą na reakcję."""
        return [t for t, on, _ in self.lad if on and not a <= t.hour * 60 + t.minute <= b + 1]


@pytest.mark.parametrize("mix", [False, True], ids=["klucz", "uid"])
@pytest.mark.parametrize("typ", INW)
def test_charges_in_the_planned_hours_only(monkeypatch, typ, mix):
    d = Dom(monkeypatch, typ, mix=mix).run(T, 24, T.replace(hour=2), T.replace(hour=5))
    top = max(s for *_, s in d.lad)
    assert top >= (99 if typ == "mod" else 88), f"bateria doszła tylko do {top}"
    assert typ == "mod" or top <= 91.5
    assert not d.poza(120, 300)
    assert min(s for t, _, s in d.lad if t.hour == 4 and t.minute > 50) >= 87, "do końca tanich godzin bateria trzyma to, co naładowała"
    assert {w["wynik"] for w in d.store.w} == {"ok"} and not d.notes.count("auto_pauza"), d.store.w
    assert not [w for w in d.store.w if w.get("zrodlo") == "zewnetrzna"]
    if typ in ZAD:
        assert not d.zmienione(), "po ładowaniu wracają poprzednie ustawienia"


@pytest.mark.parametrize("typ", INW)
def test_few_writes_over_two_days(monkeypatch, typ):
    d = Dom(monkeypatch, typ).run(T, 48, T.replace(hour=2), T.replace(hour=5))
    assert len([1 for t, *_ in d.sent if t >= T + timedelta(days=1)]) <= (0 if typ in OKNA else 12), d.sent


@pytest.mark.parametrize("typ", OKNA)
def test_window_over_midnight(monkeypatch, typ):
    d = Dom(monkeypatch, typ, soc=20.0).run(T.replace(hour=20), 24, T.replace(hour=23, minute=30), T.replace(hour=5) + timedelta(days=1))
    noc = [on for t, on, s in d.lad if (t.hour * 60 + t.minute >= 1412 or t.hour < 2) and s < 88]
    assert sum(noc) >= len(noc) - 3 and not [t for t, on, _ in d.lad if on and 301 <= t.hour * 60 + t.minute < 1408]


@pytest.mark.parametrize("typ", OKNA)
def test_no_charging_in_the_plan_switches_the_window_off_and_keeps_the_hours(monkeypatch, typ):
    d = Dom(monkeypatch, typ).run(T, 6, T.replace(hour=2), T.replace(hour=5), daily=False)
    hours = {e: d.v(e) for e in d.st if e.startswith("time.")}
    d.lad.clear()
    d.run(T.replace(hour=6), 30)
    assert not any(on for _, on, _ in d.lad) and {e: d.v(e) for e in hours} == hours


@pytest.mark.parametrize("typ", ZAD)
def test_plan_change_in_the_middle_stops_and_gives_back(monkeypatch, typ):
    d = Dom(monkeypatch, typ, soc=30.0).run(T.replace(hour=1, minute=30), 1, T.replace(hour=2), T.replace(hour=5))
    assert d.laduje()
    d.run(T.replace(hour=2, minute=30), 1)
    assert not d.laduje() and not d.zmienione()


@pytest.mark.parametrize("jak", ["doradca", "proba", "wylaczony"])
@pytest.mark.parametrize("typ", ZAD)
def test_leaving_control_gives_the_settings_back(monkeypatch, typ, jak):
    d = Dom(monkeypatch, typ, soc=30.0).run(T.replace(hour=1, minute=30), 1, T.replace(hour=2), T.replace(hour=5))
    assert d.laduje()
    d.store.control = {"tryb": "sterowanie", "urzadzenia": {"falownik": False}} if jak == "wylaczony" else {"tryb": jak, "urzadzenia": {"falownik": True}}
    n = len(d.sent)
    d.run(T.replace(hour=2, minute=30), 1, T.replace(hour=2), T.replace(hour=5))
    assert not d.laduje() and not d.zmienione() and 1 <= len(d.sent) - n <= 4


@pytest.mark.parametrize("typ", ZAD)
def test_stopping_the_addon_gives_the_settings_back(monkeypatch, typ):
    d = Dom(monkeypatch, typ, soc=30.0).run(T.replace(hour=1, minute=30), 1, T.replace(hour=2), T.replace(hour=5))
    MK.oddaj(d, d.store, d.cfg, [], d.st, d.now + M)
    assert not d.laduje() and not d.zmienione()
    assert MK.oddaj(d, d.store, d.cfg, [], d.st, d.now + 2 * M) is None


@pytest.mark.parametrize("typ", ZAD)
def test_a_refused_end_is_repeated_until_it_works(monkeypatch, typ):
    d = Dom(monkeypatch, typ, soc=30.0).run(T.replace(hour=1, minute=30), 1, T.replace(hour=2), T.replace(hour=5))
    d.accept = False
    n = len(d.sent)
    d.run(T.replace(hour=2, minute=30), 1.5)
    assert d.laduje() and 2 <= len(d.sent) - n <= 20
    assert "auto_oddanie" in d.notes                                     # bateria nadal się ładuje: to awaria, nie „zmieniono”
    d.accept = True
    d.run(T.replace(hour=4), 1)
    assert not d.laduje() and not d.zmienione()


@pytest.mark.parametrize("typ", INW)
def test_refused_start_pauses_until_tomorrow(monkeypatch, typ):
    d = Dom(monkeypatch, typ, soc=30.0, accept=False).run(T.replace(hour=2), 5, T.replace(hour=2), T.replace(hour=8))
    assert "auto_pauza" in d.notes and len(d.store.w) == 2


@pytest.mark.parametrize("typ", INW)
def test_trial_never_writes(monkeypatch, typ):
    d = Dom(monkeypatch, typ, soc=30.0, mode="proba").run(T, 8, T.replace(hour=2), T.replace(hour=5))
    assert d.sent == [] and d.store.t


@pytest.mark.parametrize("typ", INW)
def test_missing_entities_say_what_to_do(monkeypatch, typ):
    d = Dom(monkeypatch, typ)
    d.es = [{**d.es[0], "id": "sensor.inny", "domena": "sensor", "klucz": "cos", "uid": "x_cos"}]
    d.run(T, 4, T.replace(hour=2), T.replace(hour=5))
    assert d.sent == [] and d.store.inverter_ctl["stan"] == "problem" and set(d.store.inverter_ctl["opis"]) == {"pl", "en"}


@pytest.mark.parametrize("typ", ZAD)
def test_someone_changes_it_during_charging(monkeypatch, typ):
    """Użytkownik w trakcie ładowania ustawia coś swojego: po ładowaniu eManager nie nadpisuje tego starą wartością."""
    swoje = {"fronius": ("number.d", "50"), "tesla": ("number.r", "35"), "enphase": ("select.m", "savings"), "froniusmb": ("select.m", "Block Charging")}
    if typ not in swoje:
        pytest.skip("tu nie ma wartości do zmiany – tylko włącz / wyłącz")
    d = Dom(monkeypatch, typ, soc=30.0).run(T.replace(hour=1, minute=30), 1, T.replace(hour=2), T.replace(hour=5))
    e, x = swoje[typ]
    d.st[e]["state"] = x
    d.run(T.replace(hour=2, minute=30), 1)
    assert d.v(e) == x


@pytest.mark.parametrize("typ", ZAD)
def test_own_settings_of_the_user_are_never_switched_off(monkeypatch, typ):
    """Coś innego już ładuje baterię: bez planu ładowania eManager niczego nie dotyka."""
    d = Dom(monkeypatch, typ)
    for e, x in {"fronius": {"number.d": "-50", "switch.d": "on", "switch.g": "on"}, "froniusmb": {"select.m": "Charge from Grid"}, "tesla": {"number.r": "100"}, "enphase": {"select.m": "backup", "switch.g": "on"},
                 "alpha": {"switch.f": "on"}, "anker": {"switch.m": "on"}}.get(typ, {}).items():
        d.st[e]["state"] = x
    d.run(T.replace(hour=12), 6)
    assert d.sent == []


def test_modes_already_in_use_are_left_alone(monkeypatch):
    for typ, e, x in (("froniusmb", "select.m", "Block Charging"), ("anker", "switch.m", "on")):
        d = Dom(monkeypatch, typ, soc=30.0, **{e.replace(".", "_"): x}).run(T, 6, T.replace(hour=2), T.replace(hour=5))
        assert d.sent == [] and d.store.inverter_ctl["stan"] == "problem"


def test_fronius_respects_the_charge_limit_and_the_grid_limit(monkeypatch):
    d = Dom(monkeypatch, "fronius", soc=30.0, number_c="60", switch_c="on").run(T.replace(hour=2), 1, T.replace(hour=2), T.replace(hour=5))
    assert float(d.v("number.d")) == -60
    d = Dom(monkeypatch, "fronius", soc=30.0)
    d.cfg.grid_charge_max_w = 1000
    d.run(T.replace(hour=2), 1, T.replace(hour=2), T.replace(hour=5))
    assert float(d.v("number.d")) == -25


@pytest.mark.parametrize("cel,reserve", [(60, {"61"}), (80, {"80"}), (90, {"100", "80"}), (100, {"100"})])
def test_tesla_reserve_goes_up_and_comes_back(monkeypatch, cel, reserve):
    d = Dom(monkeypatch, "tesla", soc=30.0).run(T, 12, T.replace(hour=1), T.replace(hour=7), cel=cel)
    vals = [str(x).removesuffix(".0") for _, e, x in d.sent if e == "number.r"]
    assert set(vals) == reserve | {"20"} and vals[-1] == "20" and len(vals) <= 5, vals
    assert d.lad[7 * 60][2] >= cel - 4 and min(s for t, _, s in d.lad if t.hour == 6) >= min(cel, 80) - 1.5, "bateria nie oddaje prądu przed końcem tanich godzin"


def test_tesla_keeps_a_higher_reserve_of_the_user(monkeypatch):
    d = Dom(monkeypatch, "tesla", soc=60.0, number_r="70", switch_g="on").run(T, 12, T.replace(hour=2), T.replace(hour=5), cel=60)
    assert not [x for x in d.sent if x[1] == "number.r"]


@pytest.mark.parametrize("typ", ZAD)
def test_restart_in_the_middle(monkeypatch, typ, tmp_path):
    from domplan.ha.store import Store as Real
    d = Dom(monkeypatch, typ, soc=30.0)
    d.store = Real(str(tmp_path / "s.json"))
    d.store.set_control({"tryb": "sterowanie", "urzadzenia": {"falownik": True}, "przycisk": True})
    d.run(T.replace(hour=1, minute=30), 1, T.replace(hour=2), T.replace(hour=5))
    d.store = Real(str(tmp_path / "s.json"))
    n = len(d.sent)
    d.run(T.replace(hour=2, minute=30), 5, T.replace(hour=2), T.replace(hour=5))
    assert max(s for *_, s in d.lad) >= 88 and not d.laduje() and not d.zmienione() and len(d.sent) - n <= 8


@pytest.mark.parametrize("typ", ZAD)
def test_no_readings_no_writes(monkeypatch, typ):
    d = Dom(monkeypatch, typ, soc=30.0)
    for e in d.st:
        d.st[e]["state"] = "unavailable"
    d.fizyka = lambda: None
    d.laduje = d.trzyma = lambda: False
    d.run(T, 4, T.replace(hour=2), T.replace(hour=5))
    assert typ == "epcube" or d.sent == []


def test_a_third_window_is_mentioned(monkeypatch):
    d = Dom(monkeypatch, "sph", time_a3="12:00:00", time_b3="13:00:00", select_e3="Enabled").run(T, 2, T.replace(hour=2), T.replace(hour=5))
    assert "kolejne" in d.store.inverter_ctl["opis"]["pl"] and d.v("select.e3") == "Enabled"


def test_every_brand_is_described_and_read_only_ones_have_no_control():
    for k in {s[1] for s in SEEN}:
        x = D.DRIVERS[k]
        assert all(len(x["znaki"][lg]) > 40 for lg in ("pl", "en")) and set(R5) <= {r for r in R5}
        assert (x.get("sterownik") == "profil") == bool(x["zapis"]) == (k in MK.OKNEM or k in MK.NA_ZADANIE) == (k in MK.SPRZEDAZ)
        assert x["zapis"] or "nie steruje" in x["znaki"]["pl"] and "doesn't control" in x["znaki"]["en"]
