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

import hashlib
import math
from collections import OrderedDict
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
FULL_TRUST_AT = 0.10     # from 10% better it is used alone; in between the two are mixed
MEAN_DAYS, MEAN_HALF_LIFE, OTHER_KIND, SOFTEN = 28, 10.0, 0.35, 0.25      # the simple usage forecast, see LoadModel.fallback
TRAIN_DAYS = MIN_DAYS_FOR_ML + 7      # whole calendar days one daily training looks at (21 to learn + 7 to test)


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
        """The simple forecast: a weighted average of the same half-hour over the (up to) 28 days before.
        Newer days count more, days of the same kind (working day or day off) count more than the others, and each half-hour is
        softened with its neighbours, because nobody switches the oven on at exactly the same minute. On a year of readings from
        a real home this was about 5% closer per half-hour than the plain 7-day mean used before. Works from one day of history."""
        k = max(1, min(MEAN_DAYS, len(recs) // SLOTS_PER_DAY))
        past = recs[-k * SLOTS_PER_DAY:]
        loads = np.array([r.load_kwh for r in past]).reshape(k, SLOTS_PER_DAY)
        off = {}
        def is_off(t: datetime) -> bool:
            return off.setdefault(t.date(), is_day_off(t.date()))
        kind = np.array([is_off(r.start) for r in past]).reshape(k, SLOTS_PER_DAY)
        age = 0.5 ** (np.arange(k)[::-1] / MEAN_HALF_LIFE)
        day = {}
        for q in (False, True):
            w = age[:, None] * np.where(kind == q, 1.0, OTHER_KIND)
            x = (loads * w).sum(0) / w.sum(0)
            day[q] = (1 - 2 * SOFTEN) * x + SOFTEN * (np.roll(x, 1) + np.roll(x, -1))
        first = past[-1].start + timedelta(minutes=SLOT_MINUTES)
        return np.array([day[is_off(first + timedelta(minutes=SLOT_MINUTES * i))][i % SLOTS_PER_DAY] for i in range(n)])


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


# ---------------------------------------------------------------- once a day, never in steps
def _trust(gain: float) -> float:
    """How much of the learned model to use (0..1): grows with how much better it was, so there is no switch to flip."""
    return float(np.clip((gain - MUST_BEAT_BY) / (FULL_TRUST_AT - MUST_BEAT_BY), 0.0, 1.0))


@dataclass
class Learnt:
    """A model trained and tested on whole calendar days, and how far to trust it (0 = not at all)."""
    trust: float = 0.0
    model: object = None
    mae: float = math.inf


_done: OrderedDict = OrderedDict()      # training is slow and its data do not change during the day: keep the last few


def _once(kind: str, recs: list[Record], fields: tuple[str, ...], work) -> Learnt:
    data = np.array([[getattr(r, f) for f in fields] for r in recs])
    key = (kind, recs[0].start, len(recs), hashlib.sha1(data.tobytes()).digest()) if recs else None
    if key not in _done:
        _done[key] = work(recs)
        while len(_done) > 6:
            _done.popitem(last=False)
    _done.move_to_end(key)
    return _done[key]


def _whole_days(recs: list[Record], midnight: datetime, most: int | None = None) -> list[Record]:
    """The whole calendar days before `midnight` (at most the last `most`)."""
    if not recs:
        return []
    end = round((midnight - recs[0].start) / timedelta(minutes=SLOT_MINUTES))
    # the history starts at the current time of day, so its first day is cut short except at exactly 00:00: always leave
    # it out, or the model would get one more day of data for that single half hour and the forecast would jump
    days = max(0, (min(end, len(recs)) - 1) // SLOTS_PER_DAY)
    days = min(days, most) if most else days
    return recs[end - days * SLOTS_PER_DAY: end] if 0 < end <= len(recs) else []


def _today(recs: list[Record]) -> tuple[datetime, float]:
    """Last midnight and the part of the day that has passed (0..1) at the end of the history."""
    now = recs[-1].start + timedelta(minutes=SLOT_MINUTES)
    midnight = now.replace(hour=0, minute=0)
    return midnight, (now - midnight) / timedelta(days=1)


def _learn_load(recs: list[Record]) -> Learnt:
    days = len(recs) // SLOTS_PER_DAY
    if days - 7 < MIN_DAYS_FOR_ML:
        return Learnt()
    lm = LoadModel().fit(recs[: (days - 7) * SLOTS_PER_DAY])
    fb, ml = [], []
    for d in range(days - 7, days):                   # day-ahead back-test, each day sees only its past
        past, day = recs[: d * SLOTS_PER_DAY], recs[d * SLOTS_PER_DAY:(d + 1) * SLOTS_PER_DAY]
        fb.append(LoadModel.fallback(past, SLOTS_PER_DAY))
        ml.append(lm.predict(past, [r.start for r in day], np.array([r.temp_c for r in day]),
                             np.array([r.pv_forecast_kwh for r in day])))
    actual = np.array([r.load_kwh for r in recs[(days - 7) * SLOTS_PER_DAY:]])
    base, mae = _mae(np.concatenate(fb), actual), _mae(np.concatenate(ml), actual)
    trust = _trust(1 - mae / base) if base else 0.0
    return Learnt(trust, LoadModel().fit(recs) if trust else None, mae)


def _learn_solar(recs: list[Record]) -> Learnt:
    n = len(recs) - 7 * SLOTS_PER_DAY
    if n < 7 * SLOTS_PER_DAY or not any(r.pv_forecast_kwh > 0.005 for r in recs[:n]):
        return Learnt()
    test = recs[n:]
    raw, act = np.array([r.pv_forecast_kwh for r in test]), np.array([r.pv_kwh for r in test])
    fixed = SolarCorrector().fit(recs[:n]).correct([r.start for r in test], raw, np.array([r.temp_c for r in test]))
    base, mae = _mae(raw, act), _mae(fixed, act)
    trust = _trust(1 - mae / base) if base else 0.0
    return Learnt(trust, SolarCorrector().fit(recs) if trust else None, mae)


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
    """Trains, back-tests and chooses forecasts. `mode`: 'ml', 'average' or 'perfect'.

    eManager recalculates every few minutes, so nothing here may depend on a choice made afresh each time: that made
    the usage forecast, and with it the 48 h cost, jump by up to 70 p when the learned model and the average were
    nearly equal. The models are trained once per calendar day, trusted in proportion to how much better they were,
    and yesterday's result gives way to today's gradually through the day."""

    mode: str = "ml"
    load_models: tuple[Learnt, Learnt] = (Learnt(), Learnt())        # (yesterday's, today's)
    solar_models: tuple[Learnt, Learnt] = (Learnt(), Learnt())
    oil: OilModel | None = None
    accuracy: dict[str, Accuracy] = field(default_factory=dict)

    def train(self, recs: list[Record], oil_days: list[DayOil], allow_solar_fix: bool = True) -> "ForecastManager":
        """Back-test on the last 7 days (models trained only on data before them), then train on everything."""
        days = len(recs) // SLOTS_PER_DAY
        want_ml = self.mode == "ml"
        midnight, f = _today(recs)
        ends = (midnight - timedelta(days=1), midnight)
        test_recs = recs[(days - 7) * SLOTS_PER_DAY: days * SLOTS_PER_DAY]
        if want_ml:
            self.load_models = tuple(_once("load", _whole_days(recs, m, TRAIN_DAYS), ("load_kwh", "temp_c", "pv_forecast_kwh"),
                                           _learn_load) for m in ends)

        # ---- house load
        fb_pred = [LoadModel.fallback(recs[: d * SLOTS_PER_DAY], SLOTS_PER_DAY) for d in range(days - 7, days)]
        fb_mae = _mae(np.concatenate(fb_pred), np.array([r.load_kwh for r in test_recs]))
        self.accuracy["load"] = self._accuracy(self.load_models, f, fb_mae, "average")

        # ---- solar correction
        raw_mae = _mae(np.array([r.pv_forecast_kwh for r in test_recs]), np.array([r.pv_kwh for r in test_recs]))
        if want_ml and allow_solar_fix:
            self.solar_models = tuple(_once("solar", _whole_days(recs, m, TRAIN_DAYS), ("pv_kwh", "pv_forecast_kwh", "temp_c"),
                                            _learn_solar) for m in ends)
        self.accuracy["solar"] = self._accuracy(self.solar_models, f, raw_mae, "solcast")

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

    @staticmethod
    def _accuracy(models: tuple[Learnt, Learnt], f: float, plain: float, name: str) -> Accuracy:
        """Which method is in use and its error: a mix of the two errors in the same proportion as the forecast."""
        mae, used = plain, 0.0
        for m, w in zip(models, (1 - f, f)):
            if m.trust * w:
                used += m.trust * w
                mae += m.trust * w * (m.mae - plain)
        return Accuracy("ml" if used >= 0.5 else name, mae, plain, "kWh")

    def _series(self, history: list[Record], future: list[Record], temp_fc: np.ndarray):
        times = [r.start for r in future]
        pv_raw = np.array([r.pv_forecast_kwh for r in future])
        if self.mode == "perfect":
            load = np.array([r.load_kwh for r in future])
            pv = np.array([r.pv_kwh for r in future])
            return times, load, load, load, pv
        load = LoadModel.fallback(history, len(times))
        lo, hi = LoadModel.fallback_band(history, len(times))
        lo, hi = np.minimum(lo, load), np.maximum(hi, load)
        midnight, f = _today(history)
        steps, pv = [], pv_raw.copy()
        for k, w in ((0, 1 - f), (1, f)):
            m, end = self.load_models[k], midnight - timedelta(days=1 - k)
            past = _whole_days(history, end)
            if m.trust * w and len(past) >= 7 * SLOTS_PER_DAY:
                got = m.model.predict(past, times, temp_fc, pv_raw, band=True)
                steps += [(m.trust * w, [g - v for g, v in zip(got, (load, lo, hi))])]
            m = self.solar_models[k]
            if m.trust * w:
                pv = pv + m.trust * w * (m.model.correct(times, pv_raw, temp_fc) - pv_raw)
        load, lo, hi = (v + sum(w * d[i] for w, d in steps) for i, v in enumerate((load, lo, hi)))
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
