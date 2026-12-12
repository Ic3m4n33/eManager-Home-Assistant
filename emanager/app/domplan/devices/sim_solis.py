"""A simulated Solis hybrid: a register bank plus simple physics.

The physics reads only the registers, exactly like the real inverter would, so the
whole chain planner -> intent -> adapter -> registers -> battery is tested end to end.
Behaviour inside windows is modelled on community reports and must be confirmed
against the real inverter.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time

from ..model import SiteSpec, Slot
from ..planner import Flows, natural_delta, slot_flows
from . import solis as S


@dataclass
class SimulatedSolis:
    site: SiteSpec
    soc_kwh: float
    battery_v: float = 50.0
    regs: dict[int, int] = field(default_factory=dict)
    bus_writes: int = 0          # Modbus write transactions
    register_writes: dict[int, int] = field(default_factory=dict)  # per-register (EEPROM wear)

    def __post_init__(self):
        defaults = {
            S.MODE: S.MODE_SELF_USE_TOU_GRID,
            S.MAX_DISCHARGE_I: S.AMP_MAX,
            S.CHG_I: S.AMP_MAX, S.DIS_I: S.AMP_MAX,
            S.CHG_WIN: 1, S.CHG_WIN + 1: 0, S.CHG_WIN + 2: 8, S.CHG_WIN + 3: 0,
            S.DIS_WIN: 0, S.DIS_WIN + 1: 0, S.DIS_WIN + 2: 0, S.DIS_WIN + 3: 0,
        }
        for k, v in defaults.items():
            self.regs.setdefault(k, v)
        self._sync_inputs()

    # ---- Transport ---------------------------------------------------------
    def read(self, address: int, count: int = 1) -> list[int]:
        self._sync_inputs()
        return [self.regs.get(a, 0) for a in range(address, address + count)]

    def write(self, address: int, value: int) -> None:
        self.write_block(address, [value])

    def write_block(self, address: int, values: list[int]) -> None:
        self.bus_writes += 1
        for i, v in enumerate(values):
            a = address + i
            if self.regs.get(a) != v:
                self.register_writes[a] = self.register_writes.get(a, 0) + 1
            self.regs[a] = v

    # ---- physics -----------------------------------------------------------
    def _sync_inputs(self):
        self.regs[S.SOC] = round(100 * self.soc_kwh / self.site.battery.capacity_kwh)
        self.regs[S.BATT_V] = int(self.battery_v * 10)
        self.regs[S.MODE_MIRROR] = self.regs.get(S.MODE, 0)

    def _window(self, base: int) -> tuple[time, time]:
        r = self.regs
        return time(r[base], r[base + 1]), time(r[base + 2], r[base + 3])

    def step(self, now: datetime, hours: float, pv_kwh: float, load_kwh: float) -> Flows:
        b = self.site.battery
        mode = self.regs[S.MODE]
        tou, grid_ok = bool(mode & 0x02), bool(mode & 0x20)
        in_chg = tou and S._in_window(now.time(), *self._window(S.CHG_WIN))
        in_dis = tou and S._in_window(now.time(), *self._window(S.DIS_WIN))
        v = self.battery_v
        chg_i = self.regs[S.CHG_I] / 10
        dis_i = self.regs[S.DIS_I] / 10
        max_dis_w = self.regs[S.MAX_DISCHARGE_I] / 10 * v
        sub = Slot(now, pv_kwh, load_kwh, 0, 0)
        room = b.capacity_kwh - self.soc_kwh
        floor = self.soc_kwh - b.min_kwh

        if in_chg and grid_ok and chg_i > 0:
            p = min(chg_i * v, b.max_charge_w) / 1000 * hours
            nat = natural_delta(self.site, sub, self.soc_kwh, hours)
            delta = min(max(p * b.charge_eff, nat), room)
        elif in_chg:  # window with 0 A: battery does not discharge (VERIFY on hardware)
            delta = max(natural_delta(self.site, sub, self.soc_kwh, hours), 0.0)
        elif in_dis and dis_i > 0:
            p = min(dis_i * v, b.max_discharge_w) / 1000 * hours
            ac_room = max(self.site.inverter_ac_w / 1000 * hours - pv_kwh, 0.0)
            delta = -min(p, ac_room / b.discharge_eff, floor)
        else:
            delta = natural_delta(self.site, sub, self.soc_kwh, hours, max_discharge_w=max_dis_w)

        flows = slot_flows(self.site, sub, delta, hours)
        self.soc_kwh += delta
        return flows
