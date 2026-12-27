"""Koszt na 48 h nie skacze co pół godziny, gdy prognoza i plan się nie zmieniają (0.36–0.37.6: £3.61 → £4.42)."""
from datetime import datetime, time, timedelta

import numpy as np

from domplan.brain import Brain, Candidate
from domplan.inputs import Rate, Tariff
from domplan.model import BatterySpec, BatteryState, HotWaterSpec, SiteSpec, Slot, SlotPlan
from domplan.planner import PlannerConfig

H = timedelta(minutes=30)
T = Tariff((Rate(time(1), time(8), 17.82), Rate(time(8), time(1), 37.27)), 10.32)
USE = [.2] * 7 + [.3, .3, .35, .35, .5, .55, .5, .65, .55, .6, .7, .65, .6, .7, .5, .35, .25]


def window(s):
    return 1 <= s.start.hour < 8


def slots(t0):
    """Codziennie to samo zużycie i trochę zimowego słońca: jedyne, co się zmienia, to pora liczenia."""
    out = []
    for i in range(96):
        t = t0 + i * H
        pv = 0.05 if 10 <= t.hour < 15 else 0.0
        out.append(Slot(t, pv, USE[t.hour], T.import_at(t), T.export_at(t)))
    return out


def brain():
    b = Brain(SiteSpec(battery=BatterySpec(capacity_kwh=20.2, reserve_pct=10, charge_eff=.854, discharge_eff=.854)),
              PlannerConfig(normal_blocks_discharge=window), HotWaterSpec())
    b.pv_spread = (0.5, 1.5)
    return b


def futures(b, sl):
    return b.ensemble(sl, [s.load_kwh * .55 for s in sl], [s.load_kwh * 1.6 for s in sl], 0.3)


def test_moving_window_keeps_the_same_futures():
    b, t0 = brain(), datetime(2026, 12, 27, 11, 30)
    old, new = futures(b, slots(t0)), futures(b, slots(t0 + H))
    assert len(old) == b.ensemble_n
    for x, y in zip(old, new):
        assert [(s.pv_kwh, s.load_kwh) for s in x[1:]] == [(s.pv_kwh, s.load_kwh) for s in y[:-1]]


def test_futures_differ_between_days_and_average_to_the_forecast():
    b = brain()
    sl = slots(datetime(2026, 12, 27))
    z = np.array([[s.load_kwh for s in f] for f in futures(b, sl)])
    assert not np.allclose(z[:, :48], z[:, 48:])
    assert len({tuple(r) for r in z.round(6)}) == b.ensemble_n
    b.pv_spread = (0.7, 1.3)
    even = b.ensemble(sl, [s.load_kwh * .8 for s in sl], [s.load_kwh * 1.2 for s in sl], 0.3)      # pasmo symetryczne
    assert abs(np.mean([[s.load_kwh for s in f] for f in even]) - np.mean([s.load_kwh for s in sl])) < 0.002


def test_cost_moves_only_as_much_as_the_plan_itself():
    """Każda zmiana średniego kosztu i „złego dnia” ma być bliska zmianie jednego przebiegu bez losowania."""
    b, soc, rows = brain(), 19.0, []
    for k in range(48):
        sl = slots(datetime(2026, 12, 27, 8) + k * H)
        c = Candidate("current_settings", [SlotPlan(s, BatteryState.CHARGE if window(s) else BatteryState.NORMAL,
                                                    0, 20.2 if window(s) else 0, 0, 0, 0, 0) for s in sl])
        ec = sorted(b.cost(b.follow(c, f, soc)[0], b.hw) for f in futures(b, sl))
        played = b.follow(c, sl, soc)[0]
        one = b.cost(played, b.hw)
        rows.append((np.mean(ec), np.mean(ec[-5:]), one))
        soc = played[0].soc_end_kwh
    step = np.diff(np.array(rows), axis=0)
    assert np.abs(step[:, 0] - step[:, 2]).max() < 25          # stare losowanie: ponad 100 p
    assert np.abs(step[:, 1] - step[:, 2]).max() < 45          # stare losowanie: ponad 200 p
    assert np.abs(step[:, 2]).max() < 55                       # o 00:30 trzecia doba ciepłej wody dodawała 60 p


def test_hot_water_counts_two_days_also_at_half_past_midnight():
    def oil(t0):
        b, sl = brain(), slots(t0)
        c = Candidate("normal", [SlotPlan(s, BatteryState.NORMAL, 0, 0, 0, 0, 0, 0) for s in sl])
        played, _ = b.follow(c, sl, 10.0)
        b.cost(played, b.hw)
        return sum(p.heat_kwh for p in played)
    d = datetime(2026, 12, 28)
    assert [round(oil(d + k * H), 3) for k in range(4)] == [8.0] * 4
