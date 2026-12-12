"""Simulate one day on the virtual Solis: optimised (planner + adapter) vs baseline
(today's fixed settings: charge 01:00-08:00 at full current, hot water on oil)."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from .devices.sim_solis import SimulatedSolis
from .devices.solis import SOLIS_RHI_3K, SolisAdapter
from .inputs import OWNER_TARIFF, SCENARIOS, Tariff, build_slots
from .model import (SLOT_MINUTES, BatteryState, HeatSource, HotWaterSpec, Intent,
                    SlotPlan)
from .planner import PlannerConfig, plan, plan_hot_water
from .safety import Outcome, WriteGuard

HORIZON_SLOTS = 96  # 48 h


@dataclass
class HourRow:
    hour: int
    state: str
    soc_pct: float
    pv: float = 0.0
    load: float = 0.0
    imp: float = 0.0
    exp: float = 0.0
    curtailed: float = 0.0


@dataclass
class DayResult:
    name: str
    electricity_p: float = 0.0
    hot_water_p: float = 0.0
    import_kwh: float = 0.0
    export_kwh: float = 0.0
    curtailed_kwh: float = 0.0
    heat: Counter = field(default_factory=Counter)
    rows: list[HourRow] = field(default_factory=list)
    register_writes: dict[int, int] = field(default_factory=dict)
    bus_writes: int = 0
    guard_outcomes: Counter = field(default_factory=Counter)
    end_soc_pct: float = 0.0

    @property
    def total_p(self) -> float:
        return self.electricity_p + self.hot_water_p


def intent_from_plan(plans: list[SlotPlan], cap: float | None = None) -> Intent:
    """Turn the first planned slot (and the run of identical slots after it) into an Intent.
    cap = pojemność baterii w kWh (domyślnie profil testowy; w HA zawsze podawana z konfiguracji)."""
    first = plans[0]
    run_end = first
    for p in plans[1:]:
        if p.state is not first.state:
            break
        run_end = p
    cap = cap or SOLIS_RHI_3K.site.battery.capacity_kwh
    target = None
    if first.state in (BatteryState.CHARGE, BatteryState.EXPORT):
        target = round(100 * run_end.soc_end_kwh / cap)
    return Intent(first.state, target_pct=target, until=run_end.slot.end)


def run_days(scenario: str, days: int = 3, start_soc_pct: float = 50.0, optimised: bool = True,
             tariff: Tariff = OWNER_TARIFF, hw: HotWaterSpec | None = None,
             step_min: int = 5, day: datetime = datetime(2026, 12, 6)) -> list[DayResult]:
    """Simulate several identical days back to back. Day 1 is warm-up; later days
    show the steady-state result, independent of the starting battery level."""
    hw = hw or HotWaterSpec()
    profile = SOLIS_RHI_3K
    site = profile.site
    slots = build_slots(day, days * 24 + 48, tariff, **SCENARIOS[scenario])
    inv = SimulatedSolis(site, soc_kwh=site.battery.capacity_kwh * start_soc_pct / 100)
    guard = WriteGuard(inv, profile.registers)
    adapter = SolisAdapter(guard)
    name = "Optimised" if optimised else "Baseline (today's settings)"
    results: list[DayResult] = []
    cfg = PlannerConfig(normal_blocks_discharge=adapter.normal_blocks_discharge,
                        export_allowed=adapter.export_allowed,
                        extra_entry_penalty=adapter.extra_entry_penalty)
    day_start_soc = inv.soc_kwh
    writes_before: dict[int, int] = {}
    bus_before = 0

    plans: list[SlotPlan] = []
    intent = Intent(BatteryState.NORMAL)
    state = BatteryState.NORMAL
    steps_per_slot = SLOT_MINUTES // step_min

    steps_per_day = 24 * 60 // step_min
    for k in range(days * steps_per_day):
        now = day + timedelta(minutes=k * step_min)
        si = k // steps_per_slot
        slot = slots[si]
        if k % steps_per_day == 0:
            res = DayResult(name)
            results.append(res)
            if not optimised:
                res.hot_water_p = hw.daily_need_kwh * hw.oil_pence_per_kwh_heat
                res.heat[HeatSource.OIL.value] = hw.daily_need_kwh

        if optimised and k % steps_per_slot == 0:
            plans = plan(site, slots[si:si + HORIZON_SLOTS], inv.soc_kwh, cfg, current_state=state)
            if k % steps_per_day == 0:
                plan_hot_water(plans, hw)
                for p in plans:
                    if p.slot.start.date() == now.date():
                        res.hot_water_p += p.heat_cost_p
                        res.curtailed_kwh -= p.diverted_curtailed_kwh
                        if p.heat_kwh:
                            res.heat[p.heat_source.value] += p.heat_kwh
            if adapter.sync_window(now, plans):
                # window changed: the device now behaves differently, so plan again
                plans = plan(site, slots[si:si + HORIZON_SLOTS], inv.soc_kwh, cfg, current_state=state)
            intent = intent_from_plan(plans)
            state = intent.state
        if optimised:
            adapter.apply(now, intent)

        pv = slot.pv_kwh / steps_per_slot
        load = slot.load_kwh / steps_per_slot
        f = inv.step(now, step_min / 60, pv, load)
        res.electricity_p += f.import_kwh * slot.import_p - f.export_kwh * slot.export_p
        res.import_kwh += f.import_kwh
        res.export_kwh += f.export_kwh
        res.curtailed_kwh += f.curtailed_kwh

        if now.minute == 0 and k % (60 // step_min) == 0:
            res.rows.append(HourRow(now.hour, state.value if optimised else "fixed",
                                    100 * inv.soc_kwh / site.battery.capacity_kwh))
        row = res.rows[-1]
        row.pv += pv
        row.load += load
        row.imp += f.import_kwh
        row.exp += f.export_kwh
        row.curtailed += f.curtailed_kwh

        if (k + 1) % steps_per_day == 0:   # close the day
            # Value the change in stored energy at the cheap rate, so a day cannot
            # look cheaper just by ending with an emptier battery.
            cheap = min(x.import_p for x in slots[:48])
            res.electricity_p -= (inv.soc_kwh - day_start_soc) * cheap
            day_start_soc = inv.soc_kwh
            res.curtailed_kwh = max(res.curtailed_kwh, 0.0)
            res.end_soc_pct = 100 * inv.soc_kwh / site.battery.capacity_kwh
            res.register_writes = {a: n - writes_before.get(a, 0)
                                   for a, n in inv.register_writes.items()
                                   if n - writes_before.get(a, 0)}
            writes_before = dict(inv.register_writes)
            res.bus_writes = inv.bus_writes - bus_before
            bus_before = inv.bus_writes
            res.guard_outcomes = Counter(e.outcome for e in guard.log
                                         if e.when.date() == now.date())
    return results


# =====================================================================================
# Realistic simulation: noisy actual days, forecasts from the ML forecaster, and three
# ways of running the house: today's settings, the planner alone, or the brain.
# =====================================================================================
@dataclass
class RealDay(DayResult):
    decision: object = None            # brain Decision made at the start of the day
    oil_days_left: float | None = None
    oil_empty: datetime | None = None


def run_real(scenario: str, days: int = 2, strategy: str = "brain", forecast: str = "ml",
             history_days: int = 60, seed: int = 7, hw: HotWaterSpec | None = None,
             risk: str = "balanced", oil_litres: float = 693.0, step_min: int = 5,
             start: datetime = datetime(2026, 12, 6), tariff: Tariff = OWNER_TARIFF,
             fm=None):
    """strategy: 'baseline' (today's fixed settings) | 'planner' | 'brain'.
    forecast: 'ml' | 'average' | 'perfect'. Returns (list[RealDay], ForecastManager)."""
    import numpy as np

    from .brain import Brain
    from .devices.solis import _in_window
    from .forecast import ForecastManager
    from .history import HistoryGenerator

    hw = hw or HotWaterSpec()
    profile = SOLIS_RHI_3K
    site = profile.site
    recs, oil_days = HistoryGenerator(scenario, seed).generate(
        start - timedelta(days=history_days), history_days + days + 3)
    h0 = history_days * 48
    if fm is None:   # (pass a trained one in to compare strategies on identical forecasts)
        fm = ForecastManager(forecast).train(recs[:h0], oil_days[:history_days])
    rng = np.random.default_rng(seed + 1)
    temp_fc = np.array([r.temp_c for r in recs]) + rng.normal(0, 1.2, len(recs))  # weather forecast error

    inv = SimulatedSolis(site, soc_kwh=site.battery.capacity_kwh * 0.5)
    guard = WriteGuard(inv, profile.registers)
    adapter = SolisAdapter(guard)
    cfg = PlannerConfig(normal_blocks_discharge=adapter.normal_blocks_discharge,
                        export_allowed=adapter.export_allowed,
                        extra_entry_penalty=adapter.extra_entry_penalty)
    brain = Brain(site, cfg, hw, risk=risk)
    cheap_window = lambda s: _in_window(s.start.time(), *adapter.default_window)  # noqa: E731

    results: list[RealDay] = []
    steps_per_slot = SLOT_MINUTES // step_min
    steps_per_day = 24 * 60 // step_min
    brain_every = 2 * steps_per_slot                  # the brain re-decides every hour
    plans: list[SlotPlan] = []
    plan_slot0 = 0
    state = BatteryState.NORMAL
    day_start_soc = inv.soc_kwh
    writes_before: dict[int, int] = {}
    oil_left = oil_litres
    fc = lo = hi = None

    for k in range(days * steps_per_day):
        now = start + timedelta(minutes=k * step_min)
        gi = h0 + k // steps_per_slot                 # index into recs
        actual = recs[gi]

        if k % steps_per_day == 0:                    # ---- new day: forecasts, oil
            res = RealDay(strategy)
            results.append(res)
            day_gi = gi
            future = recs[gi:gi + 144]
            fc = fm.slots(recs[:gi], future, temp_fc[gi:gi + 144], tariff)
            lo, _, hi = fm.load_band(recs[:gi], future, temp_fc[gi:gi + 144])
            pv_day = sum(s.pv_kwh for s in fc[:48]) or 0.1
            solar_err = fm.accuracy["solar"].mae * 48 / pv_day
            daily_t = [float(np.mean(temp_fc[gi + 48 * d: gi + 48 * (d + 1)])) for d in range(3)]
            res.oil_days_left = fm.oil.days_remaining(oil_left, daily_t)
            res.oil_empty = now + timedelta(days=res.oil_days_left)
            if strategy == "baseline":
                res.hot_water_p = hw.daily_need_kwh * hw.oil_pence_per_kwh_heat
                res.heat[HeatSource.OIL.value] = hw.daily_need_kwh

        if strategy != "baseline" and k % steps_per_slot == 0:
            j = gi - day_gi
            window = fc[j:j + HORIZON_SLOTS]
            decide_now = strategy == "planner" or k % brain_every == 0 or not plans
            if decide_now:
                if strategy == "brain":
                    d = brain.decide(window, lo[j:j + HORIZON_SLOTS], hi[j:j + HORIZON_SLOTS],
                                     solar_err, inv.soc_kwh, state, cheap_window, res.oil_days_left)
                    plans = d.chosen.plan
                    if res.decision is None:
                        res.decision = d
                else:
                    plans = plan(site, window, inv.soc_kwh, cfg, current_state=state)
                plan_slot0 = j
                if adapter.sync_window(now, plans) and strategy == "planner":
                    plans = plan(site, window, inv.soc_kwh, cfg, current_state=state)
                if k % steps_per_day == 0:            # hot water decided once a day
                    hw_plans = [replace(p) for p in plans]
                    plan_hot_water(hw_plans, hw)
                    for p in hw_plans:
                        if p.slot.start.date() == now.date():
                            res.hot_water_p += p.heat_cost_p
                            res.curtailed_kwh -= p.diverted_curtailed_kwh
                            if p.heat_kwh:
                                res.heat[p.heat_source.value] += p.heat_kwh
            intent = intent_from_plan(plans[j - plan_slot0:] or plans)
            state = intent.state
        if strategy != "baseline":
            adapter.apply(now, intent)

        pv = actual.pv_kwh / steps_per_slot
        load = actual.load_kwh / steps_per_slot
        f = inv.step(now, step_min / 60, pv, load)
        price = tariff.import_at(now)
        res.electricity_p += f.import_kwh * price - f.export_kwh * tariff.export_pence
        res.import_kwh += f.import_kwh
        res.export_kwh += f.export_kwh
        res.curtailed_kwh += f.curtailed_kwh

        if k % (60 // step_min) == 0:
            res.rows.append(HourRow(now.hour, state.value if strategy != "baseline" else "fixed",
                                    100 * inv.soc_kwh / site.battery.capacity_kwh))
        row = res.rows[-1]
        row.pv += pv
        row.load += load
        row.imp += f.import_kwh
        row.exp += f.export_kwh
        row.curtailed += f.curtailed_kwh

        if (k + 1) % steps_per_day == 0:              # ---- close the day
            oil_left -= oil_days[history_days + k // steps_per_day].litres
            cheap = min(r.pence for r in tariff.import_rates)
            res.electricity_p -= (inv.soc_kwh - day_start_soc) * cheap
            day_start_soc = inv.soc_kwh
            res.curtailed_kwh = max(res.curtailed_kwh, 0.0)
            res.end_soc_pct = 100 * inv.soc_kwh / site.battery.capacity_kwh
            res.register_writes = {a: n - writes_before.get(a, 0)
                                   for a, n in inv.register_writes.items() if n - writes_before.get(a, 0)}
            writes_before = dict(inv.register_writes)
            res.guard_outcomes = Counter(e.outcome for e in guard.log if e.when.date() == now.date())
    return results, fm
