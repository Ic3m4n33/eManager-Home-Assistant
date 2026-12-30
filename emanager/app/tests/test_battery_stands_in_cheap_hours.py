"""Zasada: auto i woda nigdy nie biorą prądu z baterii domu. Falowniki „na żądanie” (Huawei, Sigenergy, SolarEdge) i z godzinami
ładowania (GivEnergy, Deye / Sunsynk, Fox ESS) po dojściu do celu wracają do zwykłej pracy – wtedy, choć jest jeszcze tanio, bateria
zasilałaby auto. Dom z test_whole_house, ale bateria robi tylko to, co każą jej ustawienia danego falownika."""
from datetime import timedelta

import pytest
from test_battery_export import ent, opt
from test_whole_house import DAY, SEL, Dom, M

from domplan.ha import sterowniki as SW

SE = ("Solar Power Only (Off)", "Charge from Solar Power", "Charge from Solar Power and Grid", "Discharge to Maximize Export", "Maximize Self Consumption")
MARKI = {
    "huawei_solar": [("sensor.soc2", "storage_state_of_capacity", "50", {}), ("sensor.f", "forcible_charge_summary", "Stopped", {}), ("number.md", "storage_maximum_discharging_power", "5000", {"min": 0, "max": 5000})],
    "sigenergy": [("switch.e", "plant_remote_ems_enable", "off", {}), ("select.m", "plant_remote_ems_control_mode", "Maximum Self Consumption", opt("Maximum Self Consumption", "Command Charging (Grid First)", "Command Discharging (ESS First)", "Standby"))],
    "solaredge_modbus": [("select.a", "storage_control_mode", "Maximize Self Consumption", opt("Maximize Self Consumption", "Remote Control")), ("select.b", "storage_command_mode", "unavailable", opt(*SE)), ("number.t", "storage_command_timeout", "unavailable", {"max": 86400})],
    "foxess_modbus": [("select.w", "work_mode", "Self Use", opt("Self Use", "Force Charge", "Force Discharge"))],
}


class Falownik(Dom):
    def __init__(self, mp, marka, seed=3, cel=60, **k):
        super().__init__(mp, seed, faults=False, **k)
        self.marka, self.cel, self.press, self.block, self.spikes = marka, cel, None, ("00:00", "00:00", 50), set()
        self.fv = {e: s for e, _, s, _ in MARKI[marka]}
        self.fa = {e: a for e, _, _, a in MARKI[marka]}
        self.pierwsze, self.wyslane = dict(self.fv), []
        es = [ent(e, k_) for e, k_, *_ in MARKI[marka]]
        mp.setattr(SW, "inverter_entities", lambda *a: es)
        self.cfg.inverter_brand, self.cfg.charge_w = marka, 3000
        self.cfg.entities.inverter = {"moc_sieci_falownik": "sensor.grid"}
        self.now, self.soc, self.plug = DAY - 60 * M, 45.0, (0, 24)
        self.boot()

    def praca(self):
        f, soc = self.fv, self.soc
        if self.marka == "huawei_solar":
            if f["sensor.f"].startswith("Charging") and soc >= self.do_soc:
                f["sensor.f"] = "Stopped"                       # falownik sam kończy po dojściu do celu
            return "laduj" if f["sensor.f"].startswith("Charging") else "stoi" if float(f["number.md"]) == 0 else "dom"
        if self.marka == "sigenergy":
            return "dom" if f["switch.e"] == "off" else {"Command Charging (Grid First)": "laduj", "Standby": "stoi"}.get(f["select.m"], "dom")
        if self.marka == "solaredge_modbus":
            return "dom" if f["select.a"] != "Remote Control" else {SE[2]: "laduj", SE[0]: "stoi", SE[1]: "stoi"}.get(f["select.b"], "dom")
        return "laduj" if f["select.w"] == "Force Charge" else "dom"

    def sell_on(self):
        return False

    def full(self):
        h, praca = self.hour(), self.praca()
        pv, base, amp = self.sun(h), 400 + self.hp_w(), float(self.v["number.car"])
        car = amp * 230 if self.car and amp >= 6 and (self.car_soc or 0) < 100 else 0.0
        self.car2, left = 0.0, pv - base - car
        bat = (3000 if self.soc < 100 else 0) if praca == "laduj" else (min(left, 3000) if self.soc < 100 else 0) if left >= 0 else 0 if praca == "stoi" else -min(-left, 3000) if self.soc > 10 else 0
        water = min(3000, max(0.0, left - bat)) if self.v[SEL] == "Normal" and self.tank < self.tank_max else 0.0
        if self.boost and self.now < self.boost and self.tank < self.tank_max:
            water = 3000.0
            bat = -min(water + base + car - pv, 3000) if praca == "dom" and self.soc > 10 else bat
        return base + car + water, car, bat, base + car + water + bat - pv, pv, water

    def states(self):
        return super().states() | {e: {"entity_id": e, "state": s, "attributes": self.fa[e]} for e, s in self.fv.items()}

    def inverter_call(self, dom, srv, data, confirmed=False, timeout=None):
        assert confirmed
        self.wyslane.append((self.now, srv, data))
        if dom == "huawei_solar":
            self.do_soc = data.get("target_soc")
            self.fv["sensor.f"] = f"Charging until {self.do_soc}%" if srv == "forcible_charge_soc" else "Stopped"
            return
        v = data.get("option", data.get("value"))
        self.fv[data["entity_id"]] = str(v) if v is not None else srv.replace("turn_", "")
        if self.marka == "solaredge_modbus":
            r = self.fv["select.a"] == "Remote Control"
            for e, x in (("select.b", SE[4]), ("number.t", "3600")):
                if not r or self.fv[e] == "unavailable":
                    self.fv[e] = x if r else "unavailable"

    def snapshot(self):
        super().snapshot()
        soc = self.soc
        for p in self.store.latest["plan"]:                     # plan ładuje do celu, potem do końca tanich godzin nic nie kupuje do baterii
            if p["tanie"]:
                kup = soc < self.cel - 1
                soc = min(self.cel, soc + 7.4) if kup else soc
                p |= {"stan": "charge" if kup else "normal", "import": 1.5 if kup else 0.2, "bateria": max(soc, self.soc)}


def z_baterii(w):
    """kWh, które auto i woda wzięły z baterii w tanich godzinach."""
    tanio = [r for r in w.rows if 1 <= r[0].hour < 8]
    return sum(max(0.0, -r[5] - max(0.0, r[2] - r[1])) for r in tanio if r[3] + r[4] > 0) / 60000


def noc(w):
    from domplan.ha import ev as EV
    EV.charge_now(w.store, True, w.now)                          # auto na życzenie: całą noc pełnym prądem
    w.day()
    return w


@pytest.mark.parametrize("marka", ["huawei_solar", "sigenergy", "solaredge_modbus"])
def test_the_battery_does_not_feed_the_car_after_reaching_its_target(monkeypatch, marka):
    w = noc(Falownik(monkeypatch, marka, auto={"soc_max": 100}))
    tanio = [r for r in w.rows if 1 <= r[0].hour < 8]
    assert sum(r[3] for r in tanio) / 60000 > 5, "auto w ogóle nie ładowało"
    assert sum(r[5] > 2000 for r in tanio) > 45, "bateria w ogóle nie ładowała"
    assert z_baterii(w) < 0.3, f"{z_baterii(w):.1f} kWh z baterii do auta"
    zostalo = {e: v for e, v in w.fv.items() if e not in ("select.m",) and str(v).removesuffix(".0") != w.pierwsze[e]}
    assert not zostalo, zostalo
    assert len(w.wyslane) <= 12, w.wyslane


def test_an_inverter_that_cannot_hold_makes_the_car_wait(monkeypatch):
    """Fox ESS nie ma w integracji zatrzymania baterii: po dojściu do celu auto czeka albo ładuje się bez prądu z baterii."""
    w = Falownik(monkeypatch, "foxess_modbus", auto={"soc_max": 100})
    w.day()
    assert z_baterii(w) < 0.6, f"{z_baterii(w):.1f} kWh z baterii do auta"


@pytest.mark.parametrize("marka", ["huawei_solar", "sigenergy", "solaredge_modbus"])
def test_switching_control_off_gives_the_inverter_back(monkeypatch, marka):
    w = Falownik(monkeypatch, marka)
    w.run(DAY + 6 * 60 * M)
    assert w.praca() == "stoi"
    w.store.set_control({**w.store.control_copy(), "tryb": "podglad"})
    w.run(w.now + timedelta(minutes=5))
    assert w.praca() == "dom"
    n = len(w.wyslane)
    w.run(w.now + timedelta(minutes=30))
    assert len(w.wyslane) == n


@pytest.mark.parametrize("auto", [True, False])
def test_window_brands_keep_the_window_to_the_end_of_cheap_hours(monkeypatch, auto):
    """Deye / Sunsynk, GivEnergy: w swoim oknie po dojściu do celu bateria stoi, więc okno obejmuje całe tanie godziny – ale tylko, gdy jest co chronić."""
    from types import SimpleNamespace as NS

    from test_inverter_writes import D, deye
    es, st = deye()
    now = D.replace(hour=0, minute=30)
    rows = [{"t": f"{now + i * 30 * M:%Y-%m-%dT%H:%M}", "stan": "charge" if 1 <= i < 5 else "normal", "tanie": 1 <= i < 15, "cena": 7.0 if 1 <= i < 15 else 30.0, "bateria": 80, "import": 1.5 if 1 <= i < 5 else 0} for i in range(40)]
    snap = {"czas": f"{now:%Y-%m-%dT%H:%M}", "plan": rows}
    r = SW.plan_writes("deye_solarman", es, st, snap, now, 50, NS(battery_min_pct=10), None, trzymaj=auto)
    assert f"{r['decyzja']['od']:%H:%M}–{r['decyzja']['do']:%H:%M}" == ("01:00–08:00" if auto else "01:00–03:00")
    pelna = [{**p, "stan": "normal", "import": 0} for p in rows]                  # nic do kupienia, ale auto i tak ładuje się w tanich godzinach
    r = SW.plan_writes("deye_solarman", es, st, {**snap, "plan": pelna}, now, 80, NS(battery_min_pct=10), None, trzymaj=auto)
    assert (r["decyzja"] or {}).get("cel") == (80 if auto else None)


def test_only_a_controlled_car_or_heater_needs_it():
    from types import SimpleNamespace as NS
    store = NS(control_copy=lambda: {"urzadzenia": {"ev": False, "falownik": True}})
    assert not SW.pilnuje(store, [{"kategoria": "ev"}])
    store = NS(control_copy=lambda: {"urzadzenia": {"ev": True}})
    assert SW.pilnuje(store, [{"kategoria": "ev"}]) and not SW.pilnuje(store, [{"kategoria": "pompa"}])
