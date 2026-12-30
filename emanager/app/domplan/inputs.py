"""Tariffs and simple forecast profiles.

In the real app these come from adapters (Octopus, Solcast, history). For the
prototype they are simple, deterministic profiles based on the owner's system.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from .model import SLOT_HOURS, SLOT_MINUTES, Slot


@dataclass(frozen=True)
class Rate:
    start: time
    end: time
    pence: float
    days: str = "all"                     # „all” – każdy dzień, „work” – dni robocze, „off” – weekendy i święta (np. G12w, G13)
    months: tuple[int, ...] = ()          # puste = cały rok; np. (4, 5, 6, 7, 8, 9) = lato w G13

    def covers(self, t: time) -> bool:
        if self.start < self.end:
            return self.start <= t < self.end
        return t >= self.start or t < self.end  # wraps midnight

    def applies(self, dt: datetime, off: bool) -> bool:
        """Czy stawka obowiązuje w tej chwili: miesiąc, rodzaj dnia i godzina."""
        if self.months and dt.month not in self.months:
            return False
        if (self.days == "work" and off) or (self.days == "off" and not off):
            return False
        return self.covers(dt.time())


DAYS = ("all", "work", "off")


def rate_from_row(r: dict, parse) -> Rate:
    """Wiersz taryfy z ustawień ({od, do, pensy, dni?, miesiace?}) → Rate. „parse” zamienia „HH:MM” na time."""
    days = r.get("dni") if r.get("dni") in DAYS else "all"
    months = tuple(sorted({int(m) for m in (r.get("miesiace") or []) if 1 <= int(m) <= 12}))
    return Rate(parse(r["od"]), parse(r["do"]), float(r["pensy"]), days, months if len(months) < 12 else ())


def _slot_key(dt: datetime) -> str:
    """Klucz półgodziny: lokalny czas początku slotu „RRRR-MM-DDTHH:MM” (bez strefy)."""
    m = 0 if dt.minute < 30 else 30
    return dt.replace(minute=m, second=0, microsecond=0, tzinfo=None).strftime("%Y-%m-%dT%H:%M")


@dataclass(frozen=True)
class Tariff:
    import_rates: tuple[Rate, ...]
    export_pence: float
    # Ceny półgodzinne z integracji (np. Octopus Agile): ((klucz slotu, pensy), ...) na dziś + jutro.
    # Gdy slot jest w mapie – używamy prawdziwej ceny; poza mapą (dalej niż jutro) – wzorzec „import_rates”.
    half_hourly: tuple[tuple[str, float], ...] = ()
    half_hourly_export: tuple[tuple[str, float], ...] = ()
    okazje: tuple[tuple[str, float], ...] = ()      # pojedyncze półgodziny po niższej cenie (Octopus ładuje auto): wygrywa niższa
    holidays: str | None = None           # region świąt dla stawek „work/off” (np. „PL”); None = jak model zużycia

    def __post_init__(self):
        object.__setattr__(self, "_imp", dict(self.half_hourly))
        object.__setattr__(self, "_exp", dict(self.half_hourly_export))
        object.__setattr__(self, "_okazje", dict(self.okazje))

    def import_at(self, dt: datetime) -> float:
        p = self._import_at(dt)
        return min(p, self._okazje.get(_slot_key(dt), p)) if self._okazje else p

    def _import_at(self, dt: datetime) -> float:
        hh = self._imp.get(_slot_key(dt))
        if hh is not None:
            return hh
        if any(r.days != "all" or r.months for r in self.import_rates):
            from .holidays_uk import is_day_off
            off = is_day_off(dt.date(), self.holidays)
            for r in self.import_rates:
                if r.applies(dt, off):
                    return r.pence
        for r in self.import_rates:
            if r.covers(dt.time()):
                return r.pence
        raise ValueError(f"No import rate covers {dt}")

    def export_at(self, dt: datetime) -> float:
        return self._exp.get(_slot_key(dt), self.export_pence)

    @property
    def is_half_hourly(self) -> bool:
        """Czy taryfa ma ceny półgodzinne (Agile) – wtedy plan liczy z prawdziwej krzywej, nie z pasm."""
        return bool(self._imp)


# The owner's current tariff (from apps.yaml)
OWNER_TARIFF = Tariff(
    import_rates=(
        Rate(time(0, 30), time(7, 30), 15.0),
        Rate(time(7, 30), time(0, 30), 30.0),
    ),
    export_pence=12.0,
)


def pv_profile(day_kwh: float, sunrise: float, sunset: float):
    """Bell-shaped PV curve. Returns f(hour) -> kW such that the day sums to day_kwh."""
    span = sunset - sunrise

    def shape(h: float) -> float:
        if h <= sunrise or h >= sunset:
            return 0.0
        return math.sin(math.pi * (h - sunrise) / span) ** 2

    # integral of sin^2 over the span is span/2
    peak = day_kwh / (span / 2)
    return lambda h: peak * shape(h)


def load_profile(day_kwh: float):
    """Typical household shape: low overnight, morning bump, evening peak."""
    weights = [
        0.5, 0.45, 0.4, 0.4, 0.4, 0.45, 0.7, 1.1, 1.2, 1.0, 0.9, 0.9,
        1.0, 0.9, 0.9, 1.0, 1.3, 1.8, 2.0, 1.8, 1.5, 1.2, 0.9, 0.7,
    ]
    total = sum(weights)
    return lambda h: day_kwh * weights[int(h) % 24] / total  # kW averaged over the hour


SCENARIOS = {
    # 5.6 kWp in Northern Ireland: dull December day vs good June day
    "winter": dict(pv_kwh=4.0, sunrise=8.5, sunset=16.0, load_kwh=16.0),
    "spring": dict(pv_kwh=16.0, sunrise=6.5, sunset=19.5, load_kwh=13.0),
    "summer": dict(pv_kwh=30.0, sunrise=5.0, sunset=22.0, load_kwh=11.0),
}


def build_slots(start: datetime, hours: int, tariff: Tariff, pv_kwh: float,
                sunrise: float, sunset: float, load_kwh: float) -> list[Slot]:
    pv = pv_profile(pv_kwh, sunrise, sunset)
    load = load_profile(load_kwh)
    slots = []
    for i in range(int(hours * 60 / SLOT_MINUTES)):
        t = start + timedelta(minutes=i * SLOT_MINUTES)
        mid = t.hour + t.minute / 60 + SLOT_HOURS / 2
        slots.append(Slot(
            start=t,
            pv_kwh=pv(mid) * SLOT_HOURS,
            load_kwh=load(mid) * SLOT_HOURS,
            import_p=tariff.import_at(t),
            export_p=tariff.export_at(t),
        ))
    return slots
