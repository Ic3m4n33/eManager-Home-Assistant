"""Nauka nie zmienia kosztu skokiem: ani gdy historia dochodzi do 28 dni (wtedy włącza się wyuczony model zużycia),
ani o północy, gdy do nauki dochodzi zakończony dzień. Oba skoki były na prawdziwym domu 30.12.2026 (−71 p i −£1,08)."""
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from house import H, House, check_screens, config

from domplan.forecast import SLOTS_PER_DAY, ForecastManager, LoadModel, _trust
from domplan.ha.learning import learn, window_start
from domplan.ha.live import _neutral_oil
from domplan.ha.store import Store
from domplan.history import Record

SUN = range(20, 29)
SHAPE = np.repeat([.35] * 7 + [.5, .55, .6, .65, .9, 1.0, .9, 1.2, 1.0, 1.1, 1.3, 1.2, 1.1, 1.3, .9, .6, .45], 2)


def lively(first, days, seed=1, sun=3.4):
    """Dom, w którym każdy dzień jest inny: weekend, pranie, goście. Średnia i wyuczony model wychodzą prawie równo."""
    rng, out = np.random.default_rng(seed), {}
    for d in range(days):
        d0 = first + timedelta(days=d)
        use = SHAPE / SHAPE.sum() * 16 * (1.25 if d0.weekday() >= 5 else 1.0) * rng.lognormal(0, .12) * rng.lognormal(0, .35, 48)
        for i in range(48):
            out[d0 + i * H] = (float(use[i]), sun / 9 if i in SUN else 0.0)
    return out


def records(halves):
    return [Record(t, u, s, s, 5.0) for t, (u, s) in sorted(halves.items())]


def costs(house, start, n, store=None):
    rows, bad = [], []
    for k in range(n):
        r, s, out = house.run(start + k * H + timedelta(minutes=1), config(), store)
        bad += check_screens(r, s, out)
        c = r.decision.chosen
        rows.append((s["czas"][5:16], next(o for o in s["decyzja"]["opcje"] if o["wybrana"])["oczekiwany_p"], s["dzis"]["zu_kwh"], s["dzis"]["pv_kwh"], c.key))
    return rows, bad


def steps(rows, most):
    return [f"{a[0]} {a[1]:.0f} → {b[0]} {b[1]:.0f} p (zużycie {a[2]} → {b[2]}, słońce {a[3]} → {b[3]})" for a, b in zip(rows, rows[1:]) if abs(b[1] - a[1]) > most]


@pytest.mark.parametrize("seed", [3])
def test_cost_is_steady_when_history_reaches_28_days(seed):
    first = datetime(2026, 12, 1)
    h = House(lively(first, 32, seed), lambda now, d0: [3.4 / 9 if i in SUN else 0.0 for i in range(48)])
    rows, bad = costs(h, datetime(2026, 12, 28, 22, tzinfo=timezone.utc), 60)          # 28 dni mija 29.12 o 00:00
    assert bad == [] and steps(rows, 55) == []


def test_cost_is_steady_at_midnight_when_a_finished_day_changes_what_was_learnt():
    first = datetime(2026, 12, 10)
    halves = lively(first, 22)
    real = {29: 1.6, 28: 1.5, 27: 1.55, 26: 1.5, 25: .5, 24: 1.6, 23: 1.5, 22: .2, 21: 1.4, 20: .4}      # ile razy więcej słońca niż w prognozie
    arch = {}
    for t, (u, s) in list(halves.items()):
        arch[t.strftime("%Y-%m-%dT%H:%M")] = {"pv": s, "zu": u * (1.3 if t.day == 29 else .9), "zrodla": {"glowna": s}}
        halves[t] = (u, s * real.get(t.day, 1.0))
    h, st = House(halves, lambda now, d0: [3.4 / 9 if i in SUN else 0.0 for i in range(48)]), Store(None)
    st.forecasts = arch
    rows, bad = costs(h, datetime(2026, 12, 29, 20, tzinfo=timezone.utc), 16, st)
    assert bad == [] and steps(rows, 55) == []
    a, b = [r for r in rows if r[0] in ("12-29T23:31", "12-30T00:01")] or rows[7:9]
    assert abs(b[3] - a[3]) < 0.15 and abs(b[2] - a[2]) < 0.4          # słońce i zużycie na dobę


def test_learning_moves_evenly_through_the_day():
    """Mnożnik co 5 minut przez trzy doby: żadnego skoku, a na końcu nowe dni są w pełni uwzględnione."""
    ratio = {n: 1.5 if n >= 26 else .7 for n in range(10, 31)}
    arch, act = {}, []
    for t, (u, s) in lively(datetime(2026, 12, 10), 22, sun=4).items():
        arch[t.strftime("%Y-%m-%dT%H:%M")] = {"pv": s, "zu": .3, "zrodla": {"glowna": s}}
        act.append((t, .3 + (.2 if t.day >= 28 else 0), s * ratio.get(t.day, 1)))
    now, seen = datetime(2026, 12, 27, 12), []
    while now < datetime(2026, 12, 30, 12):
        L = learn(arch, [x for x in act if window_start(now) <= x[0] < now], now)
        seen.append((L.pv_scale(), *L.pv_spread(), sum(L.load_bias) * 2))
        now += timedelta(minutes=5)
    assert np.abs(np.diff(np.array(seen), axis=0)).max() < .05 and seen[-1][0] > seen[0][0] + .1


def test_old_and_new_sources_change_over_gradually():
    arch, act = {}, []
    for t, (_, s) in lively(datetime(2026, 12, 10), 22, sun=4).items():
        good = t.day >= 27                                             # źródło „b” trafia dopiero od niedawna
        arch[t.strftime("%Y-%m-%dT%H:%M")] = {"pv": s, "zu": .3, "zrodla": {"a": s * (1 + .5 * (-1) ** t.day), "b": s * (1 + (.01 if good else .8) * (-1) ** t.day)}}
        act.append((t, .3, s))
    share = []
    for k in range(24 * 12):
        now = datetime(2026, 12, 29) + timedelta(minutes=15 * k)
        m = learn(arch, [x for x in act if window_start(now) <= x[0] < now], now, ["a", "b"]).pv_mode
        share.append(m["wagi"].get("b", 0.0) if m["tryb"] == "mix" else float(m["id"] == "b"))
    assert max(abs(b - a) for a, b in zip(share, share[1:])) < .03


@pytest.mark.parametrize("seed", [1, 3, 4, 6])
def test_usage_forecast_does_not_flip_between_the_model_and_the_average(seed):
    """Od 27. do 31. dnia historii, co pół godziny: stary wybór „model albo średnia” skakał o ponad 2 kWh na dobę."""
    recs, use = records(lively(datetime(2026, 12, 1), 32, seed)), []
    for end in range(27 * 48, 31 * 48 + 1, 2):
        r = recs[max(0, end - 30 * 48) + end % 48 * (end < 30 * 48): end]                   # pełne doby kończące się teraz
        fm = ForecastManager("ml").train(r, _neutral_oil(r), allow_solar_fix=False)
        fut = [Record(r[-1].start + (i + 1) * H, 0.0, 0.0, 3.4 / 9 if i in SUN else 0.0, 5.0) for i in range(48)]
        use.append(fm.load_band(r, fut, np.full(48, 5.0))[1].sum())
    assert np.abs(np.diff(use)).max() < .8


def test_trust_grows_evenly_and_never_flips():
    assert _trust(-.2) == _trust(.03) == 0 and _trust(.10) == _trust(.5) == 1
    assert 0 < _trust(.04) < .2                                         # tuż nad progiem: prawie sama średnia


def test_learned_model_is_still_used_when_it_is_clearly_better():
    """Zużycie zależy od dnia tygodnia: średnia tego nie widzi, model tak."""
    recs = []
    for d in range(35):
        for i in range(48):
            t = datetime(2026, 11, 2) + timedelta(days=d) + i * H
            recs.append(Record(t, (.9 if t.weekday() >= 5 else .2) + .01 * (i % 3), 0.0, 0.0, 5.0))
    fm = ForecastManager("ml").train(recs, _neutral_oil(recs), allow_solar_fix=False)
    assert fm.accuracy["load"].name == "ml" and fm.accuracy["load"].mae < .5 * fm.accuracy["load"].fallback_mae
    times = [recs[-1].start + (i + 1) * H for i in range(7 * SLOTS_PER_DAY)]
    fut = [Record(t, 0.0, 0.0, 0.0, 5.0) for t in times]
    lo, got, hi = fm.load_band(recs, fut, np.full(len(fut), 5.0))
    monday, saturday = got[:48].mean(), got[5 * 48:6 * 48].mean()
    assert saturday > 2 * monday and (lo <= got + 1e-9).all() and (got <= hi + 1e-9).all()


def test_short_history_uses_the_average_only():
    recs = records(lively(datetime(2026, 12, 1), 20))
    fm = ForecastManager("ml").train(recs, _neutral_oil(recs), allow_solar_fix=False)
    fut = [Record(recs[-1].start + (i + 1) * H, 0.0, 0.0, 0.0, 5.0) for i in range(48)]
    assert fm.accuracy["load"].name == "average"
    assert np.allclose(fm.load_band(recs, fut, np.full(48, 5.0))[1], LoadModel.fallback(recs, 48))
