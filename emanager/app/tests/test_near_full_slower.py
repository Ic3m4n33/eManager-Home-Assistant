"""Prawie pełna bateria ładuje się wolniej: eManager mierzy to z własnych nocy i liczy tak plan, godzinę „pełna” i powtórkę dni."""
from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

from domplan.brain import Brain, Candidate
from domplan.ha import capacity as CP
from domplan.model import BatterySpec, BatteryState, HotWaterSpec, SiteSpec, Slot
from domplan.planner import PlannerConfig, natural_delta, plan
from house import CAP, House, check_screens, config, typical_days

H = timedelta(minutes=30)
TAPER = ((90.0, 1500.0), (95.0, 800.0))
D0 = datetime(2026, 12, 1)


def spec(**k):
    return BatterySpec(capacity_kwh=10, reserve_pct=10, max_charge_w=3000, charge_eff=1.0, discharge_eff=1.0, **k)


def slots(n=96, pv=0.0):
    return [Slot(D0 + i * H, pv, 0.3, 10.0 if (D0 + i * H).hour < 7 else 30.0, 5.0) for i in range(n)]


def test_gain_and_hours_agree_with_each_other():
    b = spec(taper=TAPER)
    assert b.charge_gain(5.0, 3000, 0.5) == 1.5                              # daleko od pełnej: pełna moc
    assert b.charge_gain(8.5, 3000, 0.5) == pytest.approx(0.5 + 1.5 / 3)     # 10 min pełną mocą, 20 min po 1,5 kW
    for a in (2.0, 8.9, 9.2, 9.7):
        assert b.charge_hours(a, a + b.charge_gain(a, 3000, 0.25), 3000) == pytest.approx(0.25)
    assert b.charge_gain(10.0, 3000, 1) == 0 and b.charge_hours(10, 10, 3000) == 0
    assert b.charge_gain(9.6, 500, 0.5) == 0.25                              # słabszy prąd niż granica: liczy się prąd


def test_without_taper_nothing_changes():
    b = spec()
    assert b.charge_gain(9.9, 3000, 0.5) == 1.5 and b.charge_hours(1, 4, 3000) == 1.0


def test_plan_charges_slower_near_full_and_the_played_plan_agrees():
    s = SiteSpec(battery=spec(taper=TAPER), grid_charge_w=3000)
    cfg = PlannerConfig(export_allowed=lambda x: False, normal_blocks_discharge=lambda x: x.start.hour < 7)
    p = plan(s, slots(), 7.0, cfg)
    for a in p:
        assert a.soc_end_kwh - a.soc_start_kwh <= s.battery.charge_gain(a.soc_start_kwh, 3000, 0.5) + 0.06
    full = lambda q: next(x.slot.end for x in q if x.soc_end_kwh > 9.95)          # noqa: E731
    fast = plan(SiteSpec(battery=spec(), grid_charge_w=3000), slots(), 7.0, cfg)
    assert full(p) > full(fast)
    played, _ = Brain(s, cfg, HotWaterSpec()).follow(Candidate("x", p), slots(), 7.0)
    assert abs((full(played) - full(p)).total_seconds()) <= 1800


def test_short_cheap_window_is_used_in_full_when_the_end_is_slow():
    """Z wolną końcówką trzeba zacząć wcześniej: plan nie zostawia ładowania na ostatnią chwilę."""
    s = SiteSpec(battery=spec(taper=((80.0, 600.0),)), grid_charge_w=3000)
    p = plan(s, slots(), 6.0, PlannerConfig(export_allowed=lambda x: False))
    at7 = next(x for x in p if x.slot.start.hour == 7).soc_start_kwh
    assert at7 > 9.9


def test_sun_also_charges_slower():
    s = SiteSpec(battery=spec(taper=TAPER))
    assert natural_delta(s, Slot(D0, 1.8, 0.3, 30, 5), 9.6) == pytest.approx(0.4)
    assert natural_delta(s, Slot(D0, 1.8, 0.3, 30, 5), 5.0) == pytest.approx(1.5)


def night(day, slow, until=100):
    """Jedna noc od 60%: 20% na godzinę, od 95% `slow` razy wolniej."""
    t, out, v = D0 + timedelta(days=day, hours=1), [(D0 + timedelta(days=day), 60)], 60
    while v < until:
        t += timedelta(minutes=3 * (slow if v >= 95 else 1))
        v += 1
        out.append((t, v))
    return out + [(D0 + timedelta(days=day, hours=12), 60)]


def learned(nights):
    pts = [x for n in nights for x in n]
    sl = [D0 + i * H for i in range(48 * 10)]
    sp = CP.charge_speed(pts, sl)
    return CP.taper({b: [(t.date(), x) for t, x in zip(sl, v) if x == x] for b, v in sp.items()}, 10.0, 1.0)


def test_learns_the_slowdown_from_own_nights_only_when_it_is_sure():
    assert learned([night(d, 2) for d in range(5)]) == ((95.0, 1000.0),)
    assert learned([night(d, 2) for d in range(4)]) == ()                     # za mało nocy
    assert learned([night(d, 1) for d in range(6)]) == ()                     # nie zwalnia
    assert learned([night(d, 2, until=94) for d in range(6)]) == ()           # nigdy tam nie doszła
    assert learned([night(0, 9)] + [night(d, 1) for d in range(1, 7)]) == ()  # jedna dziwna noc niczego nie zmienia


def test_a_gap_in_readings_is_not_slow_charging():
    pts = night(0, 1)
    cut = [(t, None if v == 96 else v) for t, v in pts]
    sp = CP.charge_speed(cut, [D0 + i * H for i in range(48)])
    assert all(x != x or x > 19 for x in sp[95])


def test_whole_app_learns_it_and_every_screen_agrees():
    now = datetime(2026, 12, 20, 21, 0, tzinfo=timezone.utc)
    h = House(typical_days(now), lambda *_: [2 / 9 / 2 if 20 <= i < 29 else 0 for i in range(48)])
    r, s, out = h.run(now, config())
    assert r.taper and r.taper[-1][0] == 95.0 and 1700 <= r.taper[-1][1] <= 3000            # naprawdę 40 A × 52 V ÷ 0,85 = 2,4 kW; odczyt co 5 min zaokrągla
    assert s["falownik_teraz"]["plan"]["wolniej"] == [[95, r.taper[-1][1]]]
    assert check_screens(r, s, out) == []
    assert s["noc"]["zdazy"]


def test_measures_the_charging_power_nobody_entered():
    def moc(nights):
        pts = [x for n in nights for x in n]
        sl = [D0 + i * H for i in range(48 * 10)]
        return CP.moc_ladowania({b: [(t.date(), x) for t, x in zip(sl, v) if x == x] for b, v in CP.charge_speed(pts, sl).items()}, 40.0, 1.0)
    assert moc([night(d, 1) for d in range(5)]) == 8000 and moc([night(d, 1) for d in range(4)]) is None
    c = NS(charge_w=None, discharge_w=None, inverter_ac_w=None, export_limit_w=None, battery_moc_w=8000.0)
    assert CP.power_limits(c)[0]["max_charge_w"] == 8000
    assert CP.power_limits(NS(**{**c.__dict__, "charge_w": 5000}))[0]["max_charge_w"] == 5000      # wpisana moc jest ważniejsza


def test_battery_efficiency_needs_four_charges_and_four_discharges():
    def cykle(n):
        e, soc = [], [20.0]
        for _ in range(n):
            for d, k in ((20, 2.1), (20, 2.1), (-20, 1.9), (-20, 1.9)):
                e.append(k)
                soc.append(soc[-1] + d)
        return CP.from_history(e, soc)
    assert "sprawnosc" not in cykle(3) and cykle(3)["kwh"] and cykle(4)["sprawnosc"] == pytest.approx(1.9 / 2.1, abs=.001)


def test_efficiency_measured_by_an_old_version_from_two_charges_is_not_used():
    from domplan.ha.live import _with_measured_rt
    old, new = {"2026-12-30": {"sprawnosc": .8}}, {"2026-12-30": {"sprawnosc": .9, "sprawnosc_n": 4}}
    rt = lambda days: _with_measured_rt(config(battery_rt=None), NS(days_copy=lambda: days)).battery_rt      # noqa: E731
    assert rt(old) is None and rt(new) == .9
