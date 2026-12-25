"""Prąd ładowania TOU: zostaje to, co ustawione w falowniku; po 0 A wraca ustawienie użytkownika albo maksimum."""
from datetime import datetime, time, timedelta

import pytest

from domplan.ha.adapter import ReadOnlyHAAdapter, user_amps
from domplan.model import BatteryState, Intent

INV = {"prad_ladowania_tou": "number.tou", "max_prad_rozladowania": "number.dis"}
NOW = datetime(2026, 12, 25, 2)


def want(cur, top=62.5, writes=(), power=3124, state=BatteryState.CHARGE, now=NOW, dis=62.5):
    ad = ReadOnlyHAAdapter(INV, (time(1), time(8)), user_amps=user_amps(list(writes)))
    ad.read({"number.tou": {"state": str(cur), "attributes": {} if top is None else {"max": top}},
             "number.dis": {"state": str(dis), "attributes": {} if top is None else {"max": top}}})
    ch = ad.describe(now, Intent(state=state, power_w=power, until=NOW + timedelta(hours=3)), 50)
    return [(c.what, c.wanted) for c in ch]


def rec(src, a, b, role="prad_ladowania_tou"):
    return {"zrodlo": src, "zmiany": [{"rola": role, "bylo": a, "ustaw": b, "stan": "zewnetrzna" if src == "zewnetrzna" else "potwierdzone"}]}


@pytest.mark.parametrize("cur", [62.5, 61, 40, 5])
def test_set_current_is_left_alone(cur):
    assert want(cur) == []


@pytest.mark.parametrize("top,exp", [(62.5, 62.5), (25, 25), (100, 100), (150, 100), (None, 62.5)])
def test_from_zero_to_inverter_maximum(top, exp):
    assert want(0, top) == [("chg.tou_current", exp)]


def test_from_zero_back_to_users_setting():
    assert want(0, writes=[rec("auto", 40, 0)]) == [("chg.tou_current", 40)]
    assert want(0, writes=[rec("auto", 40, 0), rec("auto", 0, 40), rec("auto", 40, 0)]) == [("chg.tou_current", 40)]
    assert want(0, writes=[rec("auto", 40, 0), rec("auto", 0, 40), rec("zewnetrzna", 40, 50, "prad_tou"), rec("auto", 50, 0)]) == [("chg.tou_current", 50)]


def test_old_61_written_by_emanager_is_not_kept():
    assert want(0, writes=[rec("auto", 0, 61), rec("auto", 61, 0)]) == [("chg.tou_current", 62.5)]


def test_users_setting_never_above_inverter_maximum():
    assert want(0, 25, [rec("auto", 40, 0)]) == [("chg.tou_current", 25)]


def test_discharge_restored_after_hold():
    noon = NOW.replace(hour=12)
    assert want(62.5, state=BatteryState.NORMAL, now=noon, dis=0) == [("chg.discharge_restore", 62.5)]
    assert want(62.5, state=BatteryState.NORMAL, now=noon, dis=0, writes=[rec("auto", 50, 0, "max_prad_rozladowania")]) == [("chg.discharge_restore", 50)]
