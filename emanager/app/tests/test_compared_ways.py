"""Zakładka Dlaczego: „Rano w baterii” musi zgadzać się z tym, co naprawdę zrobi bateria w danej opcji."""
from datetime import datetime, timedelta

from domplan.brain import Brain
from domplan.ha.live import _morning_pct
from domplan.model import BatteryState, HotWaterSpec, SiteSpec, Slot
from domplan.planner import PlannerConfig


def test_without_grid_charging_the_battery_is_not_full_in_the_morning():
    t0 = datetime(2026, 12, 26, 18)
    slots = []
    for i in range(96):                                       # noc 01:00–08:00 tania, prawie bez słońca
        t = t0 + timedelta(minutes=30 * i)
        slots.append(Slot(t, 0.1 if 10 <= t.hour < 15 else 0.0, 0.3, 14.8 if 1 <= t.hour < 8 else 29.9, 12.0))
    brain, cheap = Brain(SiteSpec(), PlannerConfig(), HotWaterSpec()), lambda s: 1 <= s.start.hour < 8
    scen = brain.scenarios(slots, [0.2] * 96, [0.4] * 96, 0.2)
    c = {x.key: x for x in brain.candidates(scen, 5.0, BatteryState.NORMAL, cheap)}
    pct = {k: _morning_pct(brain, x, slots, 5.0, BatteryState.NORMAL, 9.6, cheap) for k, x in c.items()}
    assert pct["plan_expected"] >= 90 and pct["current_settings"] == 100
    assert pct["no_grid_charge"] <= 21                       # do minimum 20%, a nie poziom z planu z ładowaniem


def test_current_settings_stay_in_the_comparison_when_they_equal_the_plan():
    """Falownik nie ładuje z sieci i plan też nie: to wciąż „obecne ustawienia”, oszczędność 0, a nie brak liczby."""
    t0 = datetime(2026, 9, 22, 12)
    slots = [Slot(t0 + timedelta(minutes=30 * i), 0.5 if 20 <= (24 + i) % 48 < 29 else 0.0, 0.1, 28.0, 15.0) for i in range(96)]
    d = Brain(SiteSpec(), PlannerConfig(), HotWaterSpec()).decide(slots, [0.08] * 96, [0.12] * 96, 0.2, 5.0, BatteryState.NORMAL, lambda s: False)
    assert "current_settings" in {e.key for e in d.evaluations}
    assert d.chosen.key == "current_settings"
