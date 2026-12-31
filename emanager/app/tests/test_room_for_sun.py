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
        assert len(rooms) == 1 and rooms[0].level >= soc - 1e-9      # równy: „tyle już jest, więcej nie ładuj” w trakcie nocy
    assert not [c for c in decide(6, 13, .97).candidates if c.key == "plan_room"]


def test_not_used_with_a_moving_charge_window():
    assert "plan_room" not in [c.key for c in decide(6, 13, .5, moving=True).candidates]


# ---- 31.12.2026: w falowniku 0 A po pełnej baterii, a plan nie chciał ładować następnej nocy -------------------------------------
USE = [.20, .21, .21, .21, .20, .22, .23, .25, .27, .30, .29, .27, .38, .44, .39, .38, .33, .33, .38, .40, .45, .43, .44, .47, .46, .49, .39, .38, .42, .34, .34,
       .31, .30, .29, .33, .35, .34, .34, .28, .25, .21, .20, .20, .19, .19, .18, .16, .18]                                                   # od 07:00, z ekranu Plan
SUN_1 = dict(zip(range(4, 18), [.02, .06, .10, .13, .18, .24, .27, .28, .28, .25, .20, .13, .08, .02]))
SUN_2 = dict(zip(range(52, 66), [.02, .09, .17, .35, .53, .68, .83, .93, 1., 1.03, 1.11, 1.10, .70, .06]))


def after_full_night(amps, risk="bold", start=0, soc=1.0, window=(time(1), time(8)), flat=False):
    inside = lambda s: window[0] <= s.start.time() < window[1]                                                                     # noqa: E731
    site = SiteSpec(battery=BatterySpec(capacity_kwh=CAP, reserve_pct=10, charge_eff=.854, discharge_eff=.854, wear_p_per_kwh=1.0),
                    inverter_ac_w=3000, export_limit_w=3000, tou_charge_w=3200)
    b = Brain(site, PlannerConfig(normal_blocks_discharge=inside, export_allowed=lambda s: False), HotWaterSpec(daily_need_kwh=0), risk=risk)
    b.tou_window, b.last_key, b.pv_spread, sl = window, "current_settings", (.65, 1.3), []
    for k in range(start, start + 96):
        t = datetime(2026, 12, 31, 7) + k * timedelta(minutes=30)
        sl.append(Slot(t, {**SUN_1, **SUN_2}.get(k, 0.0), USE[k % 48], 17.82 if flat or 1 <= t.hour < 8 else 37.27, 10.32))
    return b.decide(sl, [s.load_kwh * .72 for s in sl], [s.load_kwh * 1.55 for s in sl], .3, soc * CAP, B.NORMAL, lambda s: amps > 0 and inside(s))


@pytest.mark.parametrize("risk", ["bold", "balanced", "cautious"])
@pytest.mark.parametrize("start,soc", [(0, 1.0), (4, .97), (20, .82), (34, .49)])      # 07:00, 09:00, 17:00, 00:00
def test_zero_amps_after_a_full_night_does_not_cancel_the_next_night(risk, start, soc):
    d = after_full_night(0, risk, start, soc)
    e = {x.key: x for x in d.evaluations}
    night = [p for p in d.chosen.plan[:50 - start] if p.slot.start.day == 1 and 1 <= p.slot.start.hour < 8]
    assert d.chosen.key != "current_settings" and any(p.state is B.CHARGE for p in night)
    assert e["current_settings"].expected - e[d.chosen.key].expected > 15 and e["current_settings"].worst > e[d.chosen.key].worst + 60


def test_the_end_of_this_night_does_not_hide_the_levels_for_the_next():
    for amps in (0, 62.5):
        room = [c for c in after_full_night(amps).candidates if c.key == "plan_room"]
        assert len(room) == 1 and all(p.state is B.CHARGE and p.soc_end_kwh == pytest.approx(room[0].level * CAP) for p in room[0].plan[36:50])


def test_zero_amps_never_charges_at_a_dear_or_flat_price():
    d = after_full_night(0, window=(time(9), time(10)))                # okno w falowniku stoi w drogich godzinach
    assert not [c for c in d.candidates if c.key == "plan_room"]
    assert not [c for c in after_full_night(0, flat=True).candidates if c.key == "plan_room"]


@pytest.mark.parametrize("start", range(0, 36, 4))
def test_the_reason_never_says_enough_is_left_and_still_refuses(start):
    """31.12.2026 na ekranie: „zostałoby ok. 17 p, plan zmieniam od ok. 10 p” i brak zmiany, bo zużycie baterii było policzone, a nie pokazane."""
    for soc in (1.0, .8, .6):
        d = after_full_night(0, "bold", start, soc)
        e = {x.key: x for x in d.evaluations}
        for key, v in d.reasons:
            if key == "not_worth_switch":
                assert v["left"] < v["need"] + 1
                assert v["writes"] >= e[v["name"]].wear_p - e[d.chosen.key].wear_p


def test_the_second_night_is_planned_and_not_left_at_zero_amps():
    """Drugi zrzut z 31.12.: także następna noc stała płasko na 20 %, jakby 0 A miało zostać na zawsze."""
    seen = 0
    for start, soc in ((4, .97), (20, .82), (34, .49)):
        d = after_full_night(0, "bold", start, soc)
        room = next(c for c in d.candidates if c.key == "plan_room")
        b = Brain(SiteSpec(battery=BatterySpec(capacity_kwh=CAP, reserve_pct=10, charge_eff=.854, discharge_eff=.854), tou_charge_w=3200),
                  PlannerConfig(normal_blocks_discharge=lambda s: 1 <= s.start.hour < 8), HotWaterSpec(daily_need_kwh=0))
        played = b.follow(room, d.scenarios[0].slots, soc * CAP)[0]
        night = [p for p in played if p.slot.start.day == 2 and 1 <= p.slot.start.hour < 8]
        assert night[-1].soc_end_kwh > .4 * CAP
        if any(p.state is B.CHARGE for p in night):                       # „ładowanie” w tabeli znaczy, że bateria naprawdę rośnie
            seen += 1
            assert night[-1].soc_end_kwh > night[0].soc_start_kwh + .3
    assert seen
