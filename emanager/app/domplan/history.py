"""Realistic synthetic history for development and simulation.

In the real app this comes from the inverter, Solcast, the weather and the oil
sensor. Here a seeded generator produces data with the same kinds of patterns
and noise, so the forecaster can be trained and tested honestly:

* house load: daily shape, weekend shift, colder days use more, random appliances
* solar: a Solcast-like forecast and an "actual" that differs (cloud error and a
  systematic morning shading loss the forecaster can learn)
* outdoor temperature
* heating oil: litres per day driven by heating degree days
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

from .inputs import load_profile, pv_profile
from .model import SLOT_HOURS, SLOT_MINUTES

SEASONS = {
    #          mean °C, clear-sky PV kWh, sunrise, sunset, mean load kWh, cloud range
    "winter": (5.0, 6.5, 8.5, 16.0, 16.0, (0.25, 1.0)),
    "spring": (10.0, 22.0, 6.5, 19.5, 13.0, (0.35, 1.0)),
    "summer": (16.0, 36.0, 5.0, 22.0, 11.0, (0.45, 1.0)),
}
HDD_BASE_C = 15.5


@dataclass
class Record:
    start: datetime
    load_kwh: float
    pv_kwh: float            # what the panels actually produced
    pv_forecast_kwh: float   # what Solcast said the day before
    temp_c: float


@dataclass
class DayOil:
    day: datetime
    litres: float
    mean_temp_c: float


class HistoryGenerator:
    def __init__(self, season: str, seed: int = 7):
        self.season = season
        self.rng = np.random.default_rng(seed)
        (self.t_mean, self.clear_kwh, self.sunrise, self.sunset,
         self.load_kwh, self.cloud) = SEASONS[season]
        self._pv = pv_profile(self.clear_kwh, self.sunrise, self.sunset)
        self._load = load_profile(1.0)

    def generate(self, start: datetime, days: int) -> tuple[list[Record], list[DayOil]]:
        rng = self.rng
        recs: list[Record] = []
        oil: list[DayOil] = []
        temp_level = self.t_mean
        slots = int(24 * 60 / SLOT_MINUTES)
        for d in range(days):
            day = start + timedelta(days=d)
            temp_level += 0.6 * (self.t_mean - temp_level) + rng.normal(0, 2.0)
            weekend = day.weekday() >= 5
            cloud = rng.uniform(*self.cloud)
            cloud_fc = float(np.clip(cloud + rng.normal(0, 0.12), 0.1, 1.0))
            oven_day = rng.random() < 0.4
            day_temps = []
            for i in range(slots):
                t = day + timedelta(minutes=i * SLOT_MINUTES)
                h = t.hour + t.minute / 60 + SLOT_HOURS / 2
                temp = temp_level + 3.5 * math.sin(2 * math.pi * (h - 9) / 24)
                day_temps.append(temp)

                # load: shape x level x weekend x cold x noise (+ oven)
                shape = self._load(h) * SLOT_HOURS * self.load_kwh
                if weekend:
                    shape *= 1.25 if 9 <= h < 16 else (0.8 if 6 <= h < 9 else 1.0)
                cold = 1 + 0.025 * max(0.0, 12 - temp)
                load = shape * cold * rng.lognormal(0, 0.18)
                if oven_day and 17 <= h < 18:
                    load += 1.0
                # solar: actual vs forecast, with morning shading the forecast ignores
                clear = self._pv(h) * SLOT_HOURS
                shade = 0.65 if h < 10 else 1.0
                pv = clear * cloud * shade * float(np.clip(rng.normal(1, 0.08), 0.7, 1.3))
                pv_fc = clear * cloud_fc
                recs.append(Record(t, load, pv, pv_fc, temp))
            mean_t = float(np.mean(day_temps))
            hdd = max(0.0, HDD_BASE_C - mean_t)
            litres = max(0.0, 4.0 + 1.6 * hdd + rng.normal(0, 1.5))   # heating + hot water
            oil.append(DayOil(day, litres, mean_t))
        return recs, oil
