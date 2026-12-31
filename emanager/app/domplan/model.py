"""Universal model shared by the planner, the UI and every device adapter.

Everything here uses the same units: W, kWh, %, pence, local time.
Device-specific units (amps, registers, bitmasks) never appear outside adapters.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum

SLOT_MINUTES = 30
SLOT_HOURS = SLOT_MINUTES / 60


class BatteryState(str, Enum):
    """The five universal battery states. Every inverter is driven through these."""

    NORMAL = "normal"   # self-use: solar -> house, battery covers the rest
    CHARGE = "charge"   # charge from grid up to target %
    HOLD = "hold"       # do not discharge; solar may still top up
    EXPORT = "export"   # discharge to grid down to target %
    OFF = "off"         # battery idle


class HeatSource(str, Enum):
    NONE = "none"
    SOLAR = "solar"     # surplus PV through the diverter (Eddi)
    GRID = "grid"       # immersion from grid electricity
    OIL = "oil"         # oil boiler


@dataclass(frozen=True)
class BatterySpec:
    capacity_kwh: float = 9.6
    reserve_pct: float = 20.0
    max_charge_w: float = 3200.0
    max_discharge_w: float = 3200.0
    charge_eff: float = 0.95
    discharge_eff: float = 0.95
    wear_p_per_kwh: float = 0.0     # zużycie baterii: pensy za każdą kWh włożoną LUB wyjętą (0 = nie liczymy)

    # prawie pełna bateria przyjmuje mniej: ((od ilu %, najwyżej tyle W), …) rosnąco; puste = zawsze pełna moc
    taper: tuple = ()

    @property
    def min_kwh(self) -> float:
        return self.capacity_kwh * self.reserve_pct / 100

    def _bands(self, soc_kwh: float, power_w: float):
        """Kolejne odcinki ładowania od danego poziomu: (dokąd w kWh, ile kWh na godzinę przybywa)."""
        cap, w = self.capacity_kwh, power_w
        for pct, lim in self.taper:
            top = cap * pct / 100
            if top > soc_kwh + 1e-9:
                yield top, w / 1000 * self.charge_eff
            w = min(w, lim)
        yield cap, w / 1000 * self.charge_eff

    def charge_gain(self, soc_kwh: float, power_w: float, hours: float) -> float:
        """Ile kWh przybędzie w baterii przez ten czas, gdy dostaje tyle mocy, ile chce i może przyjąć."""
        full = power_w / 1000 * hours * self.charge_eff
        if not self.taper or soc_kwh + full <= self.capacity_kwh * self.taper[0][0] / 100:
            return full
        x, left = soc_kwh, hours
        for top, rate in self._bands(soc_kwh, power_w):
            if rate <= 0:
                break
            h = (top - x) / rate
            if h >= left:
                return x + rate * left - soc_kwh
            x, left = top, left - h
        return max(0.0, x - soc_kwh)

    def charge_hours(self, soc_kwh: float, target_kwh: float, power_w: float) -> float:
        """Ile godzin trwa ładowanie do danego poziomu (nieskończoność, gdy bateria go nie osiągnie)."""
        x, h, target = soc_kwh, 0.0, min(target_kwh, self.capacity_kwh)
        for top, rate in self._bands(soc_kwh, power_w):
            if x >= target - 1e-9:
                break
            if rate <= 0:
                return float("inf")
            h, x = h + (min(top, target) - x) / rate, min(top, target)
        return h


@dataclass(frozen=True)
class Requirement:
    """Życzenie: tyle kWh w baterii o danej chwili (od = do) albo przez cały czas od–do (zapas).
    Kara jest tylko do wyboru planu i nigdy nie trafia do kosztów na ekranie."""
    od: datetime
    do: datetime
    kwh: float
    penalty_p: float                   # pensy za każdą brakującą kWh w każdej półgodzinie

    def missing_p(self, t: datetime, soc_kwh: float) -> float:
        return self.penalty_p * max(0.0, self.kwh - soc_kwh - 0.05) if self.od <= t <= self.do else 0.0

    def holds(self, t: datetime) -> bool:
        return self.od < self.do and self.od <= t <= self.do


@dataclass(frozen=True)
class SiteSpec:
    """Physical limits of the site, mostly filled in from the device profile."""

    battery: BatterySpec = field(default_factory=BatterySpec)
    inverter_ac_w: float = 3000.0      # AC output limit (Solis RHI-3K)
    export_limit_w: float = 3200.0
    grid_charge_w: float = 3200.0      # max power drawn from grid to charge
    tou_charge_w: float | None = None  # prąd ładowania TOU × napięcie: sufit ładowania Z SIECI (słońce ładuje do max_charge_w)
    reduced: tuple[datetime, float] | None = None      # (do kiedy, W): ładowanie z sieci chwilowo zmniejszone

    @property
    def planned_charge_w(self) -> float:
        """Moc baterii w stanie „ładuj z sieci”."""
        return min(self.battery.max_charge_w, self.tou_charge_w) if self.tou_charge_w else self.battery.max_charge_w

    def charge_w(self, start: datetime) -> float:
        """Moc „ładuj z sieci” w tej półgodzinie: eManager mógł ją zmniejszyć na jakiś czas (brak odczytu z głównego licznika)."""
        return min(self.planned_charge_w, self.reduced[1]) if self.reduced and start < self.reduced[0] else self.planned_charge_w


@dataclass(frozen=True)
class HotWaterSpec:
    daily_need_kwh: float = 4.0        # heat needed in the cylinder per day
    ready_by_hour: int = 18            # must be hot by this local hour
    skip_days: frozenset = frozenset() # dni, w których nikogo nie ma w domu: ciepła woda niepotrzebna
    diverter_max_w: float = 3000.0     # Eddi element
    oil_price_per_litre: float = 1.0   # £/L
    oil_kwh_per_litre: float = 10.35   # kerosene, approx.
    boiler_eff: float = 0.70           # hot-water-only boiler efficiency (realistic, not rated)
    from_grid: bool = True             # may the plan switch the immersion on from the grid
    room_kwh: float | None = None      # how much more heat the cylinder can take on the first day (None = unknown)
    other_p: float | None = None       # home without oil: what a kWh of heat costs when the sun doesn't give it

    @property
    def oil_pence_per_kwh_heat(self) -> float:
        return self.other_p if self.other_p is not None else self.oil_price_per_litre * 100 / self.oil_kwh_per_litre / self.boiler_eff


@dataclass
class Slot:
    """One 30-minute slot of forecast and price data. Energies in kWh for the slot."""

    start: datetime
    pv_kwh: float
    load_kwh: float
    import_p: float     # pence per kWh
    export_p: float     # pence per kWh
    bonus_p: float = 0.0  # sesja Octopus: ile dodatkowo warta jest kWh mniej pobrana (albo więcej oddana); tylko do wyboru planu
    bonus_eks_p: float = 0.0  # płatne wezwanie sieci (wezwania.py): dopłata za każdą kWh oddaną; tylko do wyboru planu

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=SLOT_MINUTES)


@dataclass
class SlotPlan:
    slot: Slot
    state: BatteryState
    soc_start_kwh: float
    soc_end_kwh: float
    import_kwh: float
    export_kwh: float
    curtailed_kwh: float
    cost_p: float
    heat_source: HeatSource = HeatSource.NONE
    heat_kwh: float = 0.0
    heat_cost_p: float = 0.0
    oil_cost_p: float = 0.0               # oil part of heat_cost_p
    diverted_curtailed_kwh: float = 0.0   # solar that would have been wasted, sent to hot water
    reserve: bool = False                 # „ładuj” trwa dalej, choć cel osiągnięty: bateria trzyma zapas (Requirement)

    def soc_pct(self, spec: BatterySpec, end: bool = True) -> float:
        kwh = self.soc_end_kwh if end else self.soc_start_kwh
        return 100 * kwh / spec.capacity_kwh


@dataclass(frozen=True)
class Intent:
    """What the planner wants the battery to do *now*. Adapters translate this."""

    state: BatteryState
    target_pct: float | None = None   # for CHARGE / EXPORT
    power_w: float | None = None      # max power for CHARGE / EXPORT
    until: datetime | None = None
