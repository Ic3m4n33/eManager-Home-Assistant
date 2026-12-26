"""Zakładki nie mogą sobie przeczyć: te same liczby w Teraz, Planie, Dlaczego i Raportach."""
from datetime import date, datetime, timedelta

import pytest

from domplan.brain import Brain, Candidate
from domplan.ha import reports as RP
from domplan.ha.live import _fill_check, _full_at, self_sufficiency, shown_state
from domplan.model import BatterySpec, BatteryState, HotWaterSpec, SiteSpec, Slot, SlotPlan
from domplan.planner import PlannerConfig, end_worth, plan

SITE = SiteSpec(battery=BatterySpec(capacity_kwh=20.2, reserve_pct=10, charge_eff=0.85, discharge_eff=0.85))
CHEAP = lambda s: 1 <= s.start.hour < 8  # noqa: E731


def _slots(t0, n=96, load=0.36, flat=False):
    out = []
    for i in range(n):
        t = t0 + timedelta(minutes=30 * i)
        out.append(Slot(t, 0.0, load, 17.82 if flat or 1 <= t.hour < 8 else 37.27, 10.32))
    return out


def test_charging_runs_at_full_power_even_when_the_battery_starts_fuller_than_the_plan_assumed():
    slots = _slots(datetime(2026, 12, 27, 1), 14)
    p = [SlotPlan(s, BatteryState.CHARGE, 0, min(20.2, 9.0 + 1.36 * (i + 1)), 0, 0, 0, 0) for i, s in enumerate(slots)]
    played, _ = Brain(SITE, PlannerConfig(), HotWaterSpec()).follow(Candidate("plan_cautious", p), slots, 11.1)
    assert played[0].soc_end_kwh == pytest.approx(11.1 + 1.36)          # wcześniej 0: poziom z planu był niższy niż bateria
    night = {"od": "2026-12-27T01:00", "do": "2026-12-27T08:00", "cel_proc": 100, "start_proc": 55}
    full = _full_at(played, night, 20.2)
    last = max(x.slot.end for x in played if x.soc_end_kwh > x.soc_start_kwh + 1e-6)
    assert full == last.strftime("%H:%M") == "04:30"
    assert [shown_state(x) for x in played] == ["charge"] * 7 + ["normal"] * 7      # Plan kończy ładowanie o tej samej godzinie
    assert _fill_check(night, 20.2, 3.2, 3.2)["zdazy"]


def test_energy_left_in_the_evening_is_worth_the_peak_price_until_the_cheap_rate():
    slots = _slots(datetime(2026, 12, 26, 17, 30))                      # horyzont kończy się o 17:30, tani prąd od 01:00
    w, need = end_worth(SITE, slots), 15 * 0.36 / 0.85
    assert w(2.02 + need) - w(2.02) == pytest.approx(need * 37.27 * 0.85)
    assert w(20.2) - w(19.2) == pytest.approx(17.82 / 0.85)             # nadwyżka ponad wieczór zmniejsza następne ładowanie
    flat = end_worth(SITE, _slots(datetime(2026, 12, 26, 17, 30), flat=True))
    assert flat(10) == pytest.approx(10 * 17.82 * 0.85)


def test_night_charge_just_before_the_horizon_ends_is_not_a_loss():
    slots = _slots(datetime(2026, 12, 26, 5))                           # horyzont kończy się o 05:00, w środku taniego prądu
    w = end_worth(SITE, slots)
    assert w(20.2) - w(10.2) == pytest.approx(10 * 17.82 / 0.85)        # dawniej 10 × 17,82 × 0,85: „strata” 58 p na niby


def test_room_for_tomorrows_sun_is_not_worth_filling_at_night():
    slots = [Slot(s.start, 1.2 if 10 <= s.start.hour < 14 else 0.0, s.load_kwh, s.import_p, s.export_p)
             for s in _slots(datetime(2026, 12, 26, 5))]
    w = end_worth(SITE, slots)
    assert w(20.2) - w(19.2) == pytest.approx(17.82 * 0.85)
    assert w(4) - w(3) == pytest.approx(17.82 / 0.85)


def test_second_night_covers_the_evening_after_the_horizon():
    slots = _slots(datetime(2026, 12, 26, 17, 30))
    p = plan(SITE, slots, 18.2, PlannerConfig(normal_blocks_discharge=CHEAP, export_allowed=lambda s: not CHEAP(s)))
    left = p[-1].soc_end_kwh - SITE.battery.min_kwh
    assert left >= 0.8 * min(15 * 0.36 / 0.85, 20.2 - 2.02 - 19 * 0.36 / 0.85)


@pytest.mark.parametrize("pv, imp, exp, use, want", [
    (18.0, 100.0, 0.0, 90.0, 15),       # zima, bateria ładowana nocą z sieci: dawniej 0%
    (0.0, 20.0, 0.0, 14.0, 0),
    (10.0, 5.0, 2.0, 13.0, 62),
    (0.0, 0.1, 0.0, 10.0, 99),          # dzień na baterii naładowanej słońcem wcześniej
    (30.0, 0.0, 15.0, 12.0, 100),
    (0.0, 0.0, 0.0, 0.0, None)])
def test_self_sufficiency(pv, imp, exp, use, want):
    assert self_sufficiency(pv, imp, exp, use) == want


def test_reports_recount_old_days_and_keep_meter_half_hours():
    old = {"2026-12-26": {"zu_kwh": 10, "pv_kwh": 6, "import_kwh": 15, "eksport_kwh": 1, "koszt_p": 200, "samowystarczalnosc": 0}}
    assert RP.history(old, {}, 10, date(2026, 12, 26))["dni"][0]["samowystarczalnosc"] == 25
    t = datetime(2026, 12, 26, 14, 30)
    h = RP.halves([(t, 0.5, 0.6)], [(t, 99.0)], {t: (0.0, 0.1)})["2026-12-26"]
    assert (h["imp"][29], h["exp"][29], h["zu"][29], h["exp"][28]) == (0.0, 0.1, 0.5, None)
    assert "imp" not in RP.halves([(t, 0.5, 0.6)], [])["2026-12-26"]


def test_full_time_covers_the_last_half_percent_like_the_plan_does():
    slots = _slots(datetime(2026, 12, 27, 1), 14)
    levels = [14, 16, 18, 20.12, 20.2] + [20.2] * 9                     # 99,6% o 03:00 i jeszcze pół godziny ładowania
    played = [SlotPlan(s, BatteryState.CHARGE, a, b, 0, 0, 0, 0) for s, a, b in zip(slots, [12] + levels, levels)]
    night = {"od": "2026-12-27T01:00", "do": "2026-12-27T08:00", "cel_proc": 100, "start_proc": 60}
    last = [p for p in played if shown_state(p) == "charge"][-1]
    assert _full_at(played, night, 20.2) == last.slot.end.strftime("%H:%M") == "03:30"


def test_energy_that_cannot_be_refilled_before_the_cheap_rate_ends_is_worth_the_peak_price():
    w = end_worth(SITE, _slots(datetime(2026, 12, 26, 7)))              # po horyzoncie zostaje tylko godzina taniego prądu
    assert w(5) - w(4) == pytest.approx(37.27 * 0.85)
    assert w(20.2) - w(19.2) == pytest.approx(17.82 / 0.85)
