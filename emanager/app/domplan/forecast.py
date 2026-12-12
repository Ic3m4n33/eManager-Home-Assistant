"""Local machine-learning forecasts, always with a simple fallback.

Models (pure numpy, small enough for a Raspberry Pi, trained on the owner's own data):

* LoadModel        - ridge regression for house usage per 30-min slot. Features: the
                     same-slot average of the last 7 days, time of day, weekend, temperature.
* SolarCorrector   - learns, per hour of day, how real production differs from the
                     Solcast forecast (shading, panel angle) and corrects it.
* OilModel         - litres per day from heating degree days, so "days remaining"
                     follows the weather forecast, not just the last few days.

Every model is back-tested on the most recent week. If it is not clearly better than
the simple method (or there is too little history), the simple method is used, and the
UI is told which one and how accurate it has been.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np

from .history import HDD_BASE_C, DayOil, Record
from .holidays_uk import is_day_off
from .inputs import Tariff
from .model import SLOT_MINUTES, Slot

SLOTS_PER_DAY = 24 * 60 // SLOT_MINUTES
MIN_DAYS_FOR_ML = 21
MUST_BEAT_BY = 0.03      # ML must be at least 3% better than the fallback


# ---------------------------------------------------------------- helpers
def _mae(a, b) -> float:
    return float(np.mean(np.abs(np.asarray(a) - np.asarray(b))))


def _gbm(loss: str = "squared_error", quantile: float | None = None, seed: int = 0):
    """Gradient-boosted trees. LightGBM when installed (production on HA Green /
    Raspberry Pi), otherwise scikit-learn's histogram GBM - the same algorithm."""
    try:
        import lightgbm as lgb  # type: ignore
        kw = dict(n_estimators=400, learning_rate=0.05, num_leaves=31, min_child_samples=20,
                  subsample=0.9, subsample_freq=1, colsample_bytree=0.9, random_state=seed, verbose=-1)
        if quantile is not None:
            return lgb.LGBMRegressor(objective="quantile", alpha=quantile, **kw)
        return lgb.LGBMRegressor(objective="l1" if loss == "absolute_error" else "regression", **kw)
    except ImportError:
        from sklearn.ensemble import HistGradientBoostingRegressor
        kw = dict(max_iter=400, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=20,
                  l2_regularization=1.0, early_stopping=False, random_state=seed)
        if quantile is not None:
            return HistGradientBoostingRegressor(loss="quantile", quantile=quantile, **kw)
        return HistGradientBoostingRegressor(loss=loss, **kw)


def backend_name() -> str:
    try:
        import lightgbm  # noqa: F401
        return "LightGBM"
    except ImportError:
        return "scikit-learn HistGradientBoosting"


# ---------------------------------------------------------------- load
FEATURES = ["hour", "weekday", "weekend", "temp", "hdd",
            "same_slot_7d", "same_slot_1d", "day_mean_1d", "day_mean_7d", "slot_std_7d",
            "pv_forecast", "horizon_days"]


@dataclass
class LoadModel:
    """House usage per slot: point forecast + P10/P90, gradient-boosted trees.

    Every feature is something known at forecast time, so the model is trained
    exactly the way it is used (no peeking at the future).
    """
    point: object = None
    q10: object = None
    q90: object = None

    @staticmethod
    def _profile7(loads: np.ndarray, day: int) -> np.ndarray:
        """Same-slot mean over the (up to) 7 days before `day` (also the fallback forecast).
        Średnia z tylu dni, ile jest (min. 1) – dzięki temu eManager działa od 10 dni historii."""
        k = max(1, min(7, day))
        past = loads[(day - k) * SLOTS_PER_DAY: day * SLOTS_PER_DAY].reshape(k, SLOTS_PER_DAY)
        return past.mean(axis=0)

    @staticmethod
    def _features(loads: np.ndarray, cutoff_day: int, times: list[datetime],
                  temps: np.ndarray, pv_fc: np.ndarray) -> np.ndarray:
        past7 = loads[(cutoff_day - 7) * SLOTS_PER_DAY: cutoff_day * SLOTS_PER_DAY].reshape(7, SLOTS_PER_DAY)
        last = past7[-1]
        t0 = times[0].replace(hour=0, minute=0)
        rows = []
        for i, (t, tc, pv) in enumerate(zip(times, temps, pv_fc)):
            s = (t.hour * 60 + t.minute) // SLOT_MINUTES
            rows.append([
                t.hour + t.minute / 60, t.weekday(), 1.0 if is_day_off(t.date()) else 0.0,   # weekend lub święto
                tc, max(0.0, HDD_BASE_C - tc),
                past7[:, s].mean(), last[s], last.mean(), past7.mean(), past7[:, s].std(),
                pv, (t - t0).days,
            ])
        return np.array(rows)

    def _dataset(self, recs: list[Record]):
        loads = np.array([r.load_kwh for r in recs])
        days = len(recs) // SLOTS_PER_DAY
        X, y = [], []
        for d in range(7, days):
            # train each day as if forecast from 0, 1 and 2 days earlier (the horizons we use)
            for h in (0, 1, 2):
                cut = d - h
                if cut < 7:
                    continue
                sl = slice(d * SLOTS_PER_DAY, (d + 1) * SLOTS_PER_DAY)
                day_recs = recs[sl]
                times = [r.start for r in day_recs]
                feats = self._features(loads, cut, times, np.array([r.temp_c for r in day_recs]),
                                       np.array([r.pv_forecast_kwh for r in day_recs]))
                feats[:, -1] = h
                X.append(feats)
                y.append(loads[sl])
        return np.vstack(X), np.concatenate(y)

    def fit(self, recs: list[Record]) -> "LoadModel":
        X, y = self._dataset(recs)
        self.point = _gbm(loss="absolute_error").fit(X, y)   # robust to one-off spikes
        self.q10 = _gbm(quantile=0.1).fit(X, y)
        self.q90 = _gbm(quantile=0.9).fit(X, y)
        return self

    def predict(self, recs: list[Record], times: list[datetime], temps: np.ndarray,
                pv_fc: np.ndarray | None = None, band: bool = False):
        loads = np.array([r.load_kwh for r in recs])
        cut = len(recs) // SLOTS_PER_DAY
        pv_fc = np.zeros(len(times)) if pv_fc is None else pv_fc
        X = self._features(loads, cut, times, temps, pv_fc)
        p = np.maximum(self.point.predict(X), 0.02)
        if not band:
            return p
        lo = np.minimum(np.maximum(self.q10.predict(X), 0.0), p)
        hi = np.maximum(self.q90.predict(X), p)
        return p, lo, hi

    @staticmethod
    def fallback_band(recs: list[Record], n: int) -> tuple[np.ndarray, np.ndarray]:
        """Zakres zużycia bez ML: 10. i 90. percentyl tej samej półgodziny z ostatnich (do) 14 dni.
        (Wcześniej zakres był zerowy, więc wariant „gorszy dzień” nie różnił się od typowego.)"""
        loads = np.array([r.load_kwh for r in recs])
        days = len(loads) // SLOTS_PER_DAY
        k = max(1, min(14, days))
        past = loads[(days - k) * SLOTS_PER_DAY: days * SLOTS_PER_DAY].reshape(k, SLOTS_PER_DAY)
        lo, hi = np.quantile(past, 0.1, axis=0), np.quantile(past, 0.9, axis=0)
        # przesunięcie: kolejne półgodziny przyszłości zaczynają się od pory „teraz”, nie od północy
        start = (len(loads) - days * SLOTS_PER_DAY) % SLOTS_PER_DAY
        idx = [(start + i) % SLOTS_PER_DAY for i in range(n)]
        return lo[idx], hi[idx]

    @staticmethod
    def fallback(recs: list[Record], n: int) -> np.ndarray:
        loads = np.array([r.load_kwh for r in recs])
        return np.resize(LoadModel._profile7(loads, len(recs) // SLOTS_PER_DAY), n)


# ---------------------------------------------------------------- solar
@dataclass
class SolarCorrector:
    """Corrects the Solcast forecast for this particular roof.

    Gradient-boosted trees learn actual / forecast from hour, season, the forecast
    itself and how cloudy the day is forecast to be (shading, panel angle, local
    weather bias). Night slots stay at zero.
    """
    model: object = None

    @staticmethod
    def _features(times: list[datetime], pv_fc: np.ndarray, temps: np.ndarray) -> np.ndarray:
        day_tot: dict = {}
        for t, p in zip(times, pv_fc):
            day_tot[t.date()] = day_tot.get(t.date(), 0.0) + p
        rows = []
        for t, p, tc in zip(times, pv_fc, temps):
            doy = t.timetuple().tm_yday
            rows.append([t.hour + t.minute / 60, math.sin(2 * math.pi * doy / 365),
                         math.cos(2 * math.pi * doy / 365), p, day_tot[t.date()], tc])
        return np.array(rows)

    def fit(self, recs: list[Record]) -> "SolarCorrector":
        times = [r.start for r in recs]
        fc = np.array([r.pv_forecast_kwh for r in recs])
        act = np.array([r.pv_kwh for r in recs])
        day = fc > 0.005
        X = self._features(times, fc, np.array([r.temp_c for r in recs]))[day]
        self.model = _gbm().fit(X, act[day])
        return self

    def correct(self, times: list[datetime], pv_fc: np.ndarray, temps: np.ndarray | None = None) -> np.ndarray:
        temps = np.zeros(len(times)) if temps is None else temps
        out = np.zeros(len(times))
        day = pv_fc > 0.005
        if day.any():
            X = self._features(times, pv_fc, temps)[day]
            out[day] = np.maximum(self.model.predict(X), 0.0)
        return out


# ---------------------------------------------------------------- oil
@dataclass
class OilModel:
    a: float = 0.0
    b: float = 0.0
    fallback_lpd: float = 0.0

    def fit(self, days: list[DayOil]) -> "OilModel":
        hdd = np.array([max(0.0, HDD_BASE_C - d.mean_temp_c) for d in days])
        lit = np.array([d.litres for d in days])
        A = np.c_[np.ones(len(hdd)), hdd]
        self.a, self.b = np.linalg.lstsq(A, lit, rcond=None)[0]
        self.fallback_lpd = float(lit[-7:].mean())
        return self

    def litres_per_day(self, mean_temp_c: float) -> float:
        return max(0.0, self.a + self.b * max(0.0, HDD_BASE_C - mean_temp_c))

    def days_remaining(self, litres: float, daily_temps: list[float], reserve_l: float = 0.0) -> float:
        """Walk through the temperature forecast; after it ends, assume its last day repeats."""
        left, days = litres - reserve_l, 0.0
        i = 0
        while left > 0 and days < 365:
            t = daily_temps[min(i, len(daily_temps) - 1)]
            use = self.litres_per_day(t)
            if use <= 0:
                return 365.0
            if left < use:
                return days + left / use
            left -= use
            days += 1
            i += 1
        return days


# ---------------------------------------------------------------- manager
@dataclass
class Accuracy:
    name: str                # which method is in use
    mae: float               # mean absolute error on the last 7 days
    fallback_mae: float
    unit: str

    @property
    def improvement_pct(self) -> float:
        return 100 * (1 - self.mae / self.fallback_mae) if self.fallback_mae else 0.0


@dataclass
class ForecastManager:
    """Trains, back-tests and chooses forecasts. `mode`: 'ml', 'average' or 'perfect'."""

    mode: str = "ml"
    load_model: LoadModel | None = None
    solar: SolarCorrector | None = None
    oil: OilModel | None = None
    use_ml_load: bool = False
    use_solar_fix: bool = False
    accuracy: dict[str, Accuracy] = field(default_factory=dict)

    def train(self, recs: list[Record], oil_days: list[DayOil], allow_solar_fix: bool = True) -> "ForecastManager":
        """Back-test on the last 7 days (models trained only on data before them),
        keep ML only where it is clearly better, then retrain on everything."""
        days = len(recs) // SLOTS_PER_DAY
        n_train = (days - 7) * SLOTS_PER_DAY
        test = slice(n_train, days * SLOTS_PER_DAY)
        train_recs = recs[:n_train]
        test_recs = recs[test]
        times = [r.start for r in test_recs]
        temps = np.array([r.temp_c for r in test_recs])
        pv_raw = np.array([r.pv_forecast_kwh for r in test_recs])
        actual = np.array([r.load_kwh for r in test_recs])
        want_ml = self.mode == "ml"

        # ---- house load (day-ahead back-test, each day sees only its past)
        lm = LoadModel().fit(train_recs) if want_ml and days - 7 >= MIN_DAYS_FOR_ML else None
        fb_pred, ml_pred = [], []
        for d in range(days - 7, days):
            past = recs[: d * SLOTS_PER_DAY]
            day_recs = recs[d * SLOTS_PER_DAY:(d + 1) * SLOTS_PER_DAY]
            fb_pred.append(LoadModel.fallback(past, SLOTS_PER_DAY))
            if lm:
                ml_pred.append(lm.predict(past, [r.start for r in day_recs],
                                          np.array([r.temp_c for r in day_recs]),
                                          np.array([r.pv_forecast_kwh for r in day_recs])))
        fb_mae = _mae(np.concatenate(fb_pred), actual)
        ml_mae = _mae(np.concatenate(ml_pred), actual) if lm else math.inf
        self.use_ml_load = want_ml and ml_mae < fb_mae * (1 - MUST_BEAT_BY)
        self.load_model = LoadModel().fit(recs) if self.use_ml_load else None
        self.accuracy["load"] = Accuracy("ml" if self.use_ml_load else "average",
                                         ml_mae if self.use_ml_load else fb_mae, fb_mae, "kWh")

        # ---- solar correction
        pv_act = np.array([r.pv_kwh for r in test_recs])
        raw_mae = _mae(pv_raw, pv_act)
        fix_mae = math.inf
        if want_ml and allow_solar_fix:
            fix_mae = _mae(SolarCorrector().fit(train_recs).correct(times, pv_raw, temps), pv_act)
        self.use_solar_fix = want_ml and allow_solar_fix and fix_mae < raw_mae * (1 - MUST_BEAT_BY)
        self.solar = SolarCorrector().fit(recs) if self.use_solar_fix else None
        self.accuracy["solar"] = Accuracy("ml" if self.use_solar_fix else "solcast",
                                          fix_mae if self.use_solar_fix else raw_mae, raw_mae, "kWh")

        # ---- heating oil (daily; physics-based degree-day model is the right tool
        #      for ~daily data - trees need far more days than a household has)
        om = OilModel().fit(oil_days[:-7])
        test_days = oil_days[-7:]
        ml_oil = _mae([om.litres_per_day(d.mean_temp_c) for d in test_days], [d.litres for d in test_days])
        fb_oil = _mae([om.fallback_lpd] * 7, [d.litres for d in test_days])
        self.oil = OilModel().fit(oil_days)
        use_oil_ml = want_ml and ml_oil < fb_oil * (1 - MUST_BEAT_BY)
        if not use_oil_ml:
            self.oil.a, self.oil.b = self.oil.fallback_lpd, 0.0
        self.accuracy["oil"] = Accuracy("ml" if use_oil_ml else "average",
                                        ml_oil if use_oil_ml else fb_oil, fb_oil, "L/day")
        return self

    def _series(self, history: list[Record], future: list[Record], temp_fc: np.ndarray):
        times = [r.start for r in future]
        pv_raw = np.array([r.pv_forecast_kwh for r in future])
        if self.mode == "perfect":
            load = np.array([r.load_kwh for r in future])
            pv = np.array([r.pv_kwh for r in future])
            return times, load, load, load, pv
        if self.use_ml_load:
            load, lo, hi = self.load_model.predict(history, times, temp_fc, pv_raw, band=True)
        else:
            load = LoadModel.fallback(history, len(times))
            lo, hi = LoadModel.fallback_band(history, len(times))
            lo, hi = np.minimum(lo, load), np.maximum(hi, load)
        pv = self.solar.correct(times, pv_raw, temp_fc) if self.use_solar_fix else pv_raw
        return times, load, lo, hi, pv

    def slots(self, history: list[Record], future: list[Record], temp_fc: np.ndarray,
              tariff: Tariff) -> list[Slot]:
        """Forecast slots for the planner (prices from the tariff)."""
        times, load, _, _, pv = self._series(history, future, temp_fc)
        return [Slot(t, float(p), float(l), tariff.import_at(t), tariff.export_at(t))
                for t, p, l in zip(times, pv, load)]

    def load_band(self, history: list[Record], future: list[Record], temp_fc: np.ndarray):
        """P10 / P50 / P90 of house usage, for the UI's uncertainty band."""
        _, load, lo, hi, _ = self._series(history, future, temp_fc)
        return lo, load, hi
