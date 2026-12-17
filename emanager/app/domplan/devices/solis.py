"""Solis RHI-xK-48ES-5G adapter (Modbus via ESPHome / RS485).

Strategy (designed to write as little as possible):
  * The charge window is fixed to the cheap tariff period and normally never rewritten.
  * Grid charging is controlled by the TOU charge current only (one register).
  * Target SoC is emulated: the current is set to 0 when the target is reached,
    because this inverter cannot stop at a target % by itself.
  * The mode register only ever receives one of four known values.
  * Settings that only matter inside a window are written lazily, just before
    the window starts, never "just in case".

Register map and scaling follow the owner's working ESPHome config. Items marked
VERIFY must be confirmed on real hardware before the profile is set verified=True.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from ..model import BatteryState, BatterySpec, Intent, SiteSpec
from ..safety import RegisterRule, Storage, WriteGuard
from .base import BatteryAdapter, DeviceProfile, Reading

# --- input registers (read-only) ---
SOC = 33139            # %
BATT_V = 33133         # 0.1 V
MODE_MIRROR = 33132    # same value as 43110
# --- holding registers ---
MODE = 43110           # energy storage control word
MAX_DISCHARGE_I = 43118  # global max discharge current, 0.1 A  (VERIFY: used for HOLD)
CHG_I = 43141          # TOU charge current, 0.1 A
DIS_I = 43142          # TOU discharge current, 0.1 A
CHG_WIN = 43143        # 4 registers: start h, start m, end h, end m
DIS_WIN = 43147        # 4 registers

MODE_SELF_USE_TOU_GRID = 35   # Self-Use + TOU + grid charge allowed
MODE_TOU_NO_GRID = 3
MODE_SELF_USE_ONLY = 1
MODE_FEED_IN = 98             # Feed-in priority + TOU + grid charge

AMP_MAX = 625  # 62.5 A


def _hm(addr: int, name: str, max_v: int) -> RegisterRule:
    return RegisterRule(addr, name, Storage.UNKNOWN, min_value=0, max_value=max_v,
                        daily_budget=4, critical_reserve=1)


SOLIS_RHI_3K = DeviceProfile(
    brand="Solis",
    model="RHI-3K-48ES-5G",
    site=SiteSpec(battery=BatterySpec(capacity_kwh=9.6, reserve_pct=20.0),
                  inverter_ac_w=3000, export_limit_w=3124, grid_charge_w=3124),
    native_states=frozenset({BatteryState.NORMAL, BatteryState.CHARGE, BatteryState.EXPORT}),
    emulated_states=frozenset({BatteryState.HOLD, BatteryState.OFF}),
    native_target_soc=False,
    registers={r.address: r for r in [
        RegisterRule(MODE, "Storage control mode", Storage.UNKNOWN,
                     allowed=frozenset({1, 3, 35, 98}), daily_budget=6, critical_reserve=2),
        RegisterRule(CHG_I, "TOU charge current", Storage.UNKNOWN,
                     min_value=0, max_value=AMP_MAX, daily_budget=12, critical_reserve=2, deadband=25),
        RegisterRule(DIS_I, "TOU discharge current", Storage.UNKNOWN,
                     min_value=0, max_value=AMP_MAX, daily_budget=8, critical_reserve=2, deadband=25),
        RegisterRule(MAX_DISCHARGE_I, "Max discharge current", Storage.UNKNOWN,
                     min_value=0, max_value=AMP_MAX, daily_budget=8, critical_reserve=2, deadband=25),
        _hm(CHG_WIN, "Charge start hour", 23), _hm(CHG_WIN + 1, "Charge start minute", 59),
        _hm(CHG_WIN + 2, "Charge end hour", 23), _hm(CHG_WIN + 3, "Charge end minute", 59),
        _hm(DIS_WIN, "Discharge start hour", 23), _hm(DIS_WIN + 1, "Discharge start minute", 59),
        _hm(DIS_WIN + 2, "Discharge end hour", 23), _hm(DIS_WIN + 3, "Discharge end minute", 59),
    ]},
    verified=False,
    notes=(
        "Which holding registers are EEPROM-backed is not documented by Solis; all are budgeted.",
        "VERIFY: 43118 = 0 stops discharge (used to emulate HOLD).",
        "VERIFY: charge/discharge windows must be written as one 4-register block.",
    ),
)


def _in_window(now: time, start: time, end: time) -> bool:
    if start == end:
        return False
    if start < end:
        return start <= now < end
    return now >= start or now < end


class SolisAdapter(BatteryAdapter):
    LOOKAHEAD = timedelta(minutes=10)   # prepare window-dependent settings this early

    def __init__(self, guard: WriteGuard, cheap_window: tuple[time, time] = (time(1), time(8)),
                 profile: DeviceProfile = SOLIS_RHI_3K):
        self.guard = guard
        self.profile = profile
        self.default_window = cheap_window
        self._latched: BatteryState | None = None   # state whose target was reached

    HYSTERESIS_PCT = 5  # restart only when SoC moves this far back past the target

    def _target_reached(self, intent: Intent, soc: float, target: float, charging: bool) -> bool:
        # Latch per state, not per exact target: re-planning every 30 min nudges the
        # target by a few %, which must not restart charging/export each time.
        key = intent.state
        if self._latched is not None and self._latched != key:
            self._latched = None
        if self._latched == key:
            back = soc < target - self.HYSTERESIS_PCT if charging else soc > target + self.HYSTERESIS_PCT
            if not back:
                return True
            self._latched = None
        reached = soc >= target if charging else soc <= target
        if reached:
            self._latched = key
        return reached

    # ---- device behaviour, told to the planner -------------------------------
    def _live_charge_window(self) -> tuple[time, time]:
        w = self.guard.transport.read(CHG_WIN, 4)
        return time(w[0], w[1]), time(w[2], w[3])

    def normal_blocks_discharge(self, slot) -> bool:
        """Inside an enabled TOU charge window the battery does not discharge in
        NORMAL, even at 0 A. (VERIFY on hardware.)"""
        return _in_window(slot.start.time(), *self._live_charge_window())

    def export_allowed(self, slot) -> bool:
        """Forced export cannot overlap the charge window."""
        return not _in_window(slot.start.time(), *self._live_charge_window())

    def extra_entry_penalty(self, slot, state: BatteryState) -> float:
        """Grid charging outside the cheap window means rewriting the 4-register
        window twice (move it, then restore it)."""
        if state is BatteryState.CHARGE and not _in_window(slot.start.time(), *self.default_window):
            return 8.0
        return 0.0

    def sync_window(self, now: datetime, plans) -> list[str]:
        """Seasonal switch, written rarely: keep the cheap charge window only while
        the plan actually wants grid charging in the next 24 h. Without it the battery
        is free to cover the night load (spring/summer)."""
        start, end = self._live_charge_window()
        enabled = start != end
        horizon = now + timedelta(hours=24)
        wants_charge = any(p.state is BatteryState.CHARGE for p in plans if p.slot.start < horizon)
        if enabled and not wants_charge and not _in_window(now.time(), start, end):
            self.guard.write_block(now, CHG_WIN, [0, 0, 0, 0],
                                   "no grid charging planned: disable charge window")
            return ["Charge window disabled - battery can cover the night load"]
        if not enabled and wants_charge:
            s, e = self.default_window
            self.guard.write_block(now, CHG_WIN, [s.hour, s.minute, e.hour, e.minute],
                                   "grid charging planned: enable charge window", critical=True)
            return ["Charge window enabled for tonight's grid charge"]
        return []

    # ---- reading ------------------------------------------------------------
    def read(self) -> Reading:
        t = self.guard.transport
        chg = t.read(CHG_WIN, 4)
        dis = t.read(DIS_WIN, 4)
        return Reading(
            soc_pct=t.read(SOC)[0],
            battery_v=t.read(BATT_V)[0] / 10,
            extra=dict(mode=t.read(MODE)[0], charge_window=(time(chg[0], chg[1]), time(chg[2], chg[3])),
                       discharge_window=(time(dis[0], dis[1]), time(dis[2], dis[3]))),
        )

    # ---- control ------------------------------------------------------------
    def apply(self, now: datetime, intent: Intent) -> list[str]:
        r = self.read()
        g = self.guard
        notes: list[str] = []
        st = intent.state
        chg_start, chg_end = r.extra["charge_window"]
        soon = (now + self.LOOKAHEAD).time()
        in_chg = _in_window(now.time(), chg_start, chg_end) or _in_window(soon, chg_start, chg_end)

        def amps(power_w: float | None) -> int:
            p = power_w if power_w is not None else self.profile.site.battery.max_charge_w
            a = round(p / r.battery_v * 2) / 2          # 0.5 A steps
            return int(min(max(a, 0), AMP_MAX / 10) * 10)

        # 1. mode: only two values are used in normal operation
        mode = MODE_FEED_IN if st is BatteryState.EXPORT else MODE_SELF_USE_TOU_GRID
        g.write(now, MODE, mode, f"mode for {st.value}")

        # 2. HOLD / OFF: stop discharge with the global limit; otherwise allow full discharge
        # Inside the charge window, 0 A charge current already stops discharge, so the
        # global limit is only needed for HOLD outside the window. (VERIFY on hardware)
        hold = st in (BatteryState.HOLD, BatteryState.OFF)
        in_chg_now = _in_window(now.time(), chg_start, chg_end)
        if hold and not in_chg_now:
            g.write(now, MAX_DISCHARGE_I, 0, f"stop discharge for {st.value}")
        elif not hold:
            g.write(now, MAX_DISCHARGE_I, AMP_MAX, f"allow discharge ({st.value})")

        # 3. grid charging
        if st is BatteryState.CHARGE:
            target = intent.target_pct if intent.target_pct is not None else 100
            if not in_chg:
                end = (intent.until or now + timedelta(minutes=30)).time()
                start = time(now.hour, (now.minute // 30) * 30)
                g.write_block(now, CHG_WIN, [start.hour, start.minute, end.hour, end.minute],
                              "charge outside the cheap window: move window")
                notes.append("Charge window moved (outside the usual cheap period)")
            if self._target_reached(intent, r.soc_pct, target, charging=True):
                g.write(now, CHG_I, 0, f"target {target:.0f}% reached - stop charging", critical=True)
                notes.append(f"Target {target:.0f}% reached")
            else:
                g.write(now, CHG_I, AMP_MAX, f"charge to {target:.0f}% (full inverter current)")
        else:
            if in_chg:
                g.write(now, CHG_I, 0, f"no grid charge in window ({st.value})", critical=True)
            elif chg_start != chg_end and (chg_start, chg_end) != self.default_window:
                s, e = self.default_window
                g.write_block(now, CHG_WIN, [s.hour, s.minute, e.hour, e.minute],
                              "restore cheap charge window")

        # 4. forced export
        if st is BatteryState.EXPORT:
            end = (intent.until or now + timedelta(minutes=30)).time()
            start = time(now.hour, (now.minute // 30) * 30)
            d_start, d_end = r.extra["discharge_window"]
            if not _in_window(now.time(), d_start, d_end):
                g.write_block(now, DIS_WIN, [start.hour, start.minute, end.hour, end.minute],
                              "export window")
            floor = intent.target_pct if intent.target_pct is not None else self.profile.site.battery.reserve_pct
            if self._target_reached(intent, r.soc_pct, floor, charging=False):
                g.write(now, DIS_I, 0, f"export floor {floor:.0f}% reached", critical=True)
            else:
                g.write(now, DIS_I, amps(intent.power_w), "export")
        else:
            d_start, d_end = r.extra["discharge_window"]
            if _in_window(now.time(), d_start, d_end) or _in_window(soon, d_start, d_end):
                g.write(now, DIS_I, 0, "no forced export", critical=True)
        return notes
