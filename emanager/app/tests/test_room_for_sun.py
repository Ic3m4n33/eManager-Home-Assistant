"""Opcja „Miejsce na słońce”: pośredni poziom ładowania na taryfie i baterii jak w domu Pawła (dane z 30.12.2026)."""
from datetime import datetime, time, timedelta

import pytest

from domplan.brain import Brain
from domplan.model import BatterySpec, BatteryState as B, HotWaterSpec, SiteSpec, Slot
from domplan.planner import PlannerConfig

CAP, T0 = 20.2, datetime(2026, 12, 30, 1)
SUN = {18: .02, 19: .07, 20: .53, 21: .63, 22: .84, 23: .96, 24: .93, 25: .6, 26: .29, 27: .32, 28: .41, 29: .33, 30: .13}      # 6,1 kWh, z Solcast


def decide(sun, use, soc, moving=False):
    inside = lambda s: 1 <= s.start.hour < 8                                                                                       # noqa: E731
    site = SiteSpec(battery=BatterySpec(capacity_kwh=CAP, reserve_pct=10, max_charge_w=3200, max_discharge_w=3200, charge_eff=.854, discharge_eff=.854),
                    inverter_ac_w=3000, export_limit_w=3000, tou_charge_w=3200)
    b = Brain(site, PlannerConfig(normal_blocks_discharge=inside, export_allowed=lambda s: False), HotWaterSpec(daily_need_kwh=0))
    b.tou_window, b.moving = (time(1), time(8)), moving
    sl = []
    for k in range(96):
        t = T0 + k * timedelta(minutes=30)
        sl.append(Slot(t, sun / 6.06 * SUN.get(t.hour * 2 + t.minute // 30, 0), use / 48 * (1.8 if 17 <= t.hour < 22 else .8), 17.82 if inside(Slot(t, 0, 0, 0, 0)) else 37.27, 10.32))
    b.pv_band = ([s.pv_kwh * .5 for s in sl], [s.pv_kwh * 1.4 for s in sl])
    return b.decide(sl, [s.load_kwh * .75 for s in sl], [s.load_kwh * 1.3 for s in sl], .3, soc * CAP, B.CHARGE, inside)


def test_leaves_room_when_there_will_be_more_sun_than_the_house_uses():
    d = decide(8, 10, .66)
    room = next(c for c in d.candidates if c.key == "plan_room")
    full, best = (next(e for e in d.evaluations if e.key == k) for k in ("current_settings", d.chosen.key))
    assert d.chosen.key != "current_settings" and best.expected < full.expected - 8
    assert .66 < room.level < 1 and max(p.soc_end_kwh for p in d.chosen.plan[:14]) < .97 * CAP


def test_charges_to_full_when_a_dull_day_needs_it():
    d = decide(1, 19, .3)
    assert max(p.soc_end_kwh for p in d.chosen.plan[:14]) > .97 * CAP


def test_only_one_level_is_shown_and_never_below_what_the_battery_has():
    for soc in (.3, .66, .93):
        rooms = [c for c in decide(6, 13, soc).candidates if c.key == "plan_room"]
        assert len(rooms) == 1 and rooms[0].level > soc
    assert not [c for c in decide(6, 13, .97).candidates if c.key == "plan_room"]


def test_not_used_with_a_moving_charge_window():
    assert "plan_room" not in [c.key for c in decide(6, 13, .5, moving=True).candidates]
