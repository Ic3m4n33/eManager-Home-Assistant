"""Karta „Prąd baterii”: zapis po potwierdzeniu, zakres falownika, i plan liczony z ustawionym prądem."""
import threading
from datetime import datetime, timedelta

import pytest

from domplan.ha import apply as A
from domplan.ha.adapter import InverterView, user_amps
from domplan.ha.capacity import amp_limits
from domplan.model import BatterySpec, BatteryState, SiteSpec, Slot
from domplan.planner import plan

INV = {"prad_ladowania_tou": "number.c", "prad_rozladowania_tou": "number.d", "max_prad_rozladowania": "sensor.m"}
NOW = datetime(2026, 12, 25, 12)


class Store:
    def __init__(self, on=True): self.w, self.control, self.wake = [], {"przycisk": on}, threading.Event()
    def add_write(self, e): self.w.append(e)
    def writes_copy(self): return list(self.w)


class HA:
    def __init__(self, c=62.5, d=62.5, top=62.5):
        self.s = {k: {"state": str(v), "attributes": {"min": 0, "max": top, "step": 0.5}} for k, v in (("number.c", c), ("number.d", d))}
        self.s["sensor.m"] = {"state": "65", "attributes": {}}
        self.sent = []

    def state(self, e): return self.s[e]
    def set_number(self, e, v, confirmed=False): assert confirmed; self.sent.append((e, v)); self.s[e]["state"] = str(v)
    def logbook(self, *a): pass
    def publish(self, *a): pass


def put(ha, want, store=None):
    store = store or Store()
    return A.set_amps(ha, store, INV, ha.s, want, NOW, verify=False), store


def test_only_settable_currents_are_offered():
    assert [f["rola"] for f in A.amp_fields(INV, HA().s)] == ["prad_ladowania_tou", "prad_rozladowania_tou"]
    s = HA().s
    s["number.c"]["state"] = "unavailable"
    assert [f["rola"] for f in A.amp_fields(INV, s)] == ["prad_rozladowania_tou"]


def test_writes_only_what_changed_and_is_users_value():
    ha = HA()
    e, store = put(ha, {"prad_ladowania_tou": 40, "prad_rozladowania_tou": 62.5})
    assert ha.sent == [("number.c", 40)] and e["reczne"] and e["zrodlo"] == "przycisk"
    assert user_amps(store.w) == {"prad_ladowania_tou": 40}


@pytest.mark.parametrize("bad", [70, -1, "x", None])
def test_out_of_range_is_refused(bad):
    ha = HA()
    with pytest.raises(A.ApplyError):
        put(ha, {"prad_ladowania_tou": bad})
    assert ha.sent == []


def test_one_bad_value_writes_nothing():
    ha = HA()
    with pytest.raises(A.ApplyError):
        put(ha, {"prad_ladowania_tou": 40, "prad_rozladowania_tou": 99})
    assert ha.sent == []


def test_rounded_to_inverter_step_and_unknown_role_and_switched_off():
    ha = HA()
    put(ha, {"prad_ladowania_tou": 40.3})
    assert ha.sent == [("number.c", 40.5)]
    for want, store in (({"ladowanie_start_godzina": 3}, None), ({"max_prad_rozladowania": 20}, None), ({"prad_ladowania_tou": 30}, Store(on=False))):
        with pytest.raises(A.ApplyError):
            put(ha, want, store)
    assert len(ha.sent) == 1


def test_limits_from_currents():
    lim = lambda v=53.5, **k: amp_limits(InverterView(**{"charge_a_max": 62.5, "discharge_a_max": 62.5, **k}), v)   # noqa: E731
    assert lim(charge_a=62.5, max_discharge_a=62.5) == ({"max_discharge_w": 3200}, {"tou_charge_w": 3200})
    assert lim(charge_a=20) == ({}, {"tou_charge_w": 1024})
    assert lim(charge_a=0, max_discharge_a=0) == ({}, {"tou_charge_w": 3200})       # wstrzymanie to nie limit
    assert lim(charge_a=0, charge_a_user=30) == ({}, {"tou_charge_w": 1536})
    assert lim(300, charge_a=20, charge_a_max=25) == ({}, {"tou_charge_w": 6000})
    assert lim(None, charge_a=20, charge_a_max=25, discharge_a_max=25) == ({}, {})


def night(tou):
    s0 = datetime(2026, 12, 25, 1)
    slots = [Slot(s0 + timedelta(minutes=30 * i), 0.0, 0.3, 10 if i < 14 else 30, 5) for i in range(48)]
    p = plan(SiteSpec(battery=BatterySpec(capacity_kwh=20), tou_charge_w=tou), slots, 4.0)
    return [x for x in p if x.state is BatteryState.CHARGE]


def test_plan_charges_slower_with_lower_current():
    full, slow = night(None), night(1024)
    step = lambda ch: max(x.soc_end_kwh - x.soc_start_kwh for x in ch)                # noqa: E731
    assert step(full) == pytest.approx(1.5, abs=0.06) and step(slow) == pytest.approx(0.49, abs=0.06)
    assert slow[-1].soc_end_kwh < full[-1].soc_end_kwh - 3                          # cała noc wolnego ładowania nie wystarcza
    assert [x.soc_end_kwh for x in night(3200)] == [x.soc_end_kwh for x in full]
