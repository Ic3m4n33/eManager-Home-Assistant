"""Write guard: the only path through which any adapter may change a device setting.

Rules, enforced for every write:
  1. Read the live value first. If it already matches (within the deadband), skip.
  2. Only allowed values / ranges reach the device (e.g. mode register: 1, 3, 35, 98).
  3. Each register has a daily write budget from the device profile. The last part
     of the budget is reserved for critical writes (e.g. stop grid charging at peak).
  4. Registers that must change together (time windows) are written as one block.
  5. Every decision - written, skipped or refused - is logged with a reason.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Protocol


class Transport(Protocol):
    def read(self, address: int, count: int = 1) -> list[int]: ...
    def write(self, address: int, value: int) -> None: ...
    def write_block(self, address: int, values: list[int]) -> None: ...


class Storage(str, Enum):
    EEPROM = "eeprom"     # wears out - budgeted
    VOLATILE = "volatile" # safe to write often
    UNKNOWN = "unknown"   # treated as EEPROM until confirmed


@dataclass(frozen=True)
class RegisterRule:
    address: int
    name: str
    storage: Storage = Storage.UNKNOWN
    allowed: frozenset[int] | None = None
    min_value: int | None = None
    max_value: int | None = None
    daily_budget: int = 4
    critical_reserve: int = 1      # writes held back for critical actions
    deadband: int = 0              # |new - current| <= deadband -> skip


class Outcome(str, Enum):
    WRITTEN = "written"
    SKIPPED_SAME = "skipped: already set"
    REFUSED_VALUE = "refused: value not allowed"
    REFUSED_BUDGET = "refused: daily write budget used"
    REFUSED_UNKNOWN = "refused: register not in device profile"


@dataclass
class LogEntry:
    when: datetime
    address: int
    name: str
    old: int | None
    new: int | None
    outcome: Outcome
    reason: str


@dataclass
class WriteGuard:
    transport: Transport
    rules: dict[int, RegisterRule]
    log: list[LogEntry] = field(default_factory=list)
    _counts: dict[tuple[date, int], int] = field(default_factory=dict)
    _refused: set = field(default_factory=set)

    # ---- public API -------------------------------------------------------
    def write(self, now: datetime, address: int, value: int, reason: str,
              critical: bool = False) -> Outcome:
        return self.write_block(now, address, [value], reason, critical)

    def write_block(self, now: datetime, address: int, values: list[int], reason: str,
                    critical: bool = False) -> Outcome:
        addrs = list(range(address, address + len(values)))
        rules = [self.rules.get(a) for a in addrs]
        if any(r is None for r in rules):
            return self._record(now, address, None, values[0], Outcome.REFUSED_UNKNOWN, reason)

        for r, v in zip(rules, values):
            if not self._value_ok(r, v):
                return self._record(now, r.address, None, v, Outcome.REFUSED_VALUE, reason)

        current = self.transport.read(address, len(values))       # rule 1: read first
        changed = [abs(c - v) > r.deadband for r, c, v in zip(rules, current, values)]
        if not any(changed):
            return self._record(now, address, current[0], values[0], Outcome.SKIPPED_SAME, reason)

        for r, ch in zip(rules, changed):                          # rule 3: budget
            if ch and not self._budget_ok(now.date(), r, critical):
                return self._record(now, r.address, None, None, Outcome.REFUSED_BUDGET, reason)

        if len(values) == 1:
            self.transport.write(address, values[0])
        else:
            self.transport.write_block(address, values)            # rule 4: one transaction
        for r, ch in zip(rules, changed):
            if ch:
                key = (now.date(), r.address)
                self._counts[key] = self._counts.get(key, 0) + 1
        return self._record(now, address, current[0], values[0], Outcome.WRITTEN, reason)

    def writes_today(self, day: date, address: int | None = None) -> int:
        return sum(n for (d, a), n in self._counts.items()
                   if d == day and (address is None or a == address))

    def budget_left(self, day: date, address: int) -> int:
        r = self.rules[address]
        return r.daily_budget - self._counts.get((day, address), 0)

    # ---- internals --------------------------------------------------------
    @staticmethod
    def _value_ok(r: RegisterRule, v: int) -> bool:
        if r.allowed is not None and v not in r.allowed:
            return False
        if r.min_value is not None and v < r.min_value:
            return False
        if r.max_value is not None and v > r.max_value:
            return False
        return True

    def _budget_ok(self, day: date, r: RegisterRule, critical: bool) -> bool:
        if r.storage is Storage.VOLATILE:
            return True
        used = self._counts.get((day, r.address), 0)
        limit = r.daily_budget if critical else r.daily_budget - r.critical_reserve
        return used < limit

    def _record(self, now, address, old, new, outcome, reason) -> Outcome:
        r = self.rules.get(address)
        if outcome.value.startswith("refused"):
            # log each refusal once per day per register, not on every retry
            key = (now.date(), address, outcome)
            if key in self._refused:
                return outcome
            self._refused.add(key)
        self.log.append(LogEntry(now, address, r.name if r else "?", old, new, outcome, reason))
        return outcome
