"""Adapter contract. Every supported device implements this, nothing more."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime

from ..model import BatteryState, Intent, SiteSpec
from ..safety import RegisterRule


@dataclass(frozen=True)
class DeviceProfile:
    """What a device is and what it can safely do. Shipped as data, verified per model."""

    brand: str
    model: str
    site: SiteSpec
    native_states: frozenset[BatteryState]      # states the device does directly
    emulated_states: frozenset[BatteryState]    # states the adapter emulates
    native_target_soc: bool                     # can the device stop at X% by itself?
    registers: dict[int, RegisterRule] = field(default_factory=dict)
    verified: bool = False                      # False -> advice-only until confirmed
    notes: tuple[str, ...] = ()


@dataclass
class Reading:
    """Live state read from the device. Reading is always free."""

    soc_pct: float
    battery_v: float
    extra: dict = field(default_factory=dict)


class BatteryAdapter(ABC):
    profile: DeviceProfile

    @abstractmethod
    def read(self) -> Reading: ...

    @abstractmethod
    def apply(self, now: datetime, intent: Intent) -> list[str]:
        """Make the device follow the intent, writing as little as possible.

        Returns human-readable notes about what was done (for the UI log).
        """
