"""Nauka na minionych dniach: dopiero z dość dużej liczby dni, tylko gdy naprawdę pomaga, i nigdy z dni, które nic nie mówią."""
import json
from datetime import date, datetime, time, timedelta, timezone

import pytest

from domplan.ha.learning import KEEP_DAYS, learn, merge_days
from domplan.ha.store import Store

SLOT = timedelta(minutes=30)
IDS = ["glowna", "drugie"]                            # dwie prognozy dodane w Urządzeniach
SUN = range(20, 28)                                    # 10:00–14:00


def _data(days, now, first=None):
    """days: {ile dni temu: (pv z archiwum, {źródło: kWh/dzień}, pomiar kWh/dzień)} → (archiwum, pomiary)."""
    arch, act = {}, []
    t = first or datetime.combine(now.date() - timedelta(days=max(days, default=1) + 2), time(0))
    while t < now:
        pv, src, real = days.get((now.date() - t.date()).days, (0, {}, 0))
        k = 1 / len(SUN) if t.hour * 2 + t.minute // 30 in SUN else 0
        arch[t.strftime("%Y-%m-%dT%H:%M")] = {"pv": pv * k, "zu": 0.3, "zrodla": {i: v * k for i, v in src.items()}}
        act.append((t, 0.3, real * k))
        t += SLOT
    return arch, act


NOW = datetime(2026, 12, 31, 12)
CLEAR = lambda d: 4.0                                  # model czystego nieba na dzień (kWh); najlepsze dni dają 10


def _one(f, r, d):
    return {d: (f, {"glowna": f}, r)}


def _sun(days, now=NOW, ids=("glowna",), **kw):
    return learn(*_data(days, now), now, list(ids), full=CLEAR, ahead=kw.pop("ahead", [2.5]), **kw)


def _sunny(n, ratio=.7, first=3):
    """n słonecznych dni (co drugi dzień), pomiędzy nimi pochmurne, w których prognoza trafia."""
    out = {}
    for i in range(n):
        out |= _one(9, 9 * (ratio(i) if callable(ratio) else ratio), first + 2 * i) | _one(1.5, 1.5, first + 1 + 2 * i)
    return out


# ---- słońce: ile dni i czy pomaga
def test_five_sunny_days_change_nothing():
    L = _sun(_sunny(5))
    assert L.pv_days == 5 and L.pv_scale(.9) == 1.0 and L.pv_spread(.9) is None and not L.pv_active


def test_from_seven_sunny_days_the_correction_works_and_grows():
    k = [_sun(_sunny(n)).pv_scale(.9) for n in (6, 7, 10, 14, 20)]
    assert k[0] == 1.0 and k[1] == pytest.approx(.85, abs=.01) and k[1] > k[2] > k[3] == pytest.approx(.7, abs=.01) == pytest.approx(k[4], abs=.01)


def test_many_days_that_would_not_help_change_nothing():
    """Prognoza raz zawyża, raz zaniża: poprawka ze średniej nic nie daje na dniach, z których się nie uczyła."""
    L = _sun(_sunny(20, lambda i: (.45, 1.35, .7, 1.4, .95)[i % 5]))
    assert L.pv_days >= 20 and L.pv_scale(.9) == pytest.approx(1.0, abs=.01) and not L.pv_better
    lo, hi, w = L.pv_spread(.9)
    assert lo < .6 and hi > 1.1 and w == pytest.approx(1)                         # za to rozrzut jest już znany


def test_more_sun_than_forecast_never_raises_it():
    for h in range(0, 24, 3):
        L = _sun(_sunny(15, 1.4), datetime(2026, 12, 31, h, 25))
        assert L.pv_scale(.9) == 1.0 and L.pv_mean > 1.3
        lo, hi, _ = L.pv_spread(.9)
        assert lo <= 1.0 <= hi < 1.1                                              # rozrzut też nie podnosi prognozy


def test_dark_month_says_nothing_about_a_sunny_tomorrow():
    """31.12.2026: ciemne dni po 0,5–4,7 kWh zmieniły prognozę 9,5 kWh. Teraz uczą tylko dni pochmurnych, także gdy słonecznych nie było wcale."""
    for r in (.5, 1.6):
        L = _sun({d: (2, {"glowna": 2}, 2 * r) for d in range(1, 31)}, ahead=[9.5 / 4])
        assert L.pv_days == 0 and L.pv_dark_days >= 28 and L.pv_scale(.95) == 1.0 and L.pv_spread(.95) is None
        assert L.pv_scale(.2) == (pytest.approx(.6, abs=.02) if r < 1 else 1.0)   # 0,6 = najmocniejsza poprawka
    # bez tej prognozy 2 kWh byłoby „najlepszym dniem”; próg rośnie razem z zapowiedzianym słońcem
    assert _sun({d: (2, {"glowna": 2}, 1) for d in range(1, 31)}, ahead=[]).pv_days > 0


def test_day_between_cloudy_and_sunny_changes_smoothly():
    L = _sun(_sunny(14))
    k = [L.pv_scale(x / 100) for x in range(0, 101)]
    assert k[0] == 1.0 and k[-1] == pytest.approx(.7, abs=.01) and max(abs(a - b) for a, b in zip(k, k[1:])) < .02


def test_last_winter_counts_and_last_summer_does_not():
    past = lambda first: _sun(_sunny(9), datetime.combine(first, time(12))).days  # noqa: E731
    now = datetime(2026, 12, 31, 12)
    assert _sun({}, now, past=past(date(2026, 1, 10))).pv_days == 9
    assert _sun({}, now, past=past(date(2026, 7, 10))).pv_days == 0


# ---- awarie i zmiany w domu
def _later(past, **kw):
    """Tylko z zapisanych dni: Home Assistant nie ma już nic."""
    return learn({}, [], NOW, ["glowna"], past=past, full=CLEAR, ahead=[2.5], **kw)


def test_panels_off_other_panels_other_forecast_and_gaps_teach_nothing():
    days = _sunny(9)
    ok = _sun(days, kwp=5.0, ents={"glowna": "sensor.a"})
    assert ok.pv_days == 9 and ok.pv_active
    off = {d: (f, z, 0.0) for d, (f, z, _) in days.items()}
    assert _sun(off).pv_days == 0 and _sun(off).pv_scale(.9) == 1.0               # panele wyłączone przez cały czas
    assert _later(ok.days, kwp=8.0).pv_days == 0                             # więcej paneli niż wtedy
    assert _later(ok.days, kwp=5.0, ents={"glowna": "sensor.b"}).pv_days == 0 # inna prognoza pod tą samą nazwą
    assert _later(ok.days, kwp=5.0, ents={"glowna": "sensor.a"}).pv_days == 9
    arch, act = _data(days, NOW)
    gap = [(t, zu, None if 9 <= t.hour < 15 else pv) for t, zu, pv in act]        # licznik milczał w środku dnia
    assert learn(arch, gap, NOW, IDS[:1], full=CLEAR).pv_days == 0
    assert learn({}, act, NOW, IDS[:1], full=CLEAR).pv_days == 0                  # nie było prognozy
    assert learn({}, [], NOW, IDS[:1], full=CLEAR).pv_scale(.9) == 1.0


def test_days_stay_over_a_year_even_when_home_assistant_forgets_them():
    past = _sun(_sunny(9)).days
    later = NOW + timedelta(days=390 - 21)
    got = merge_days(past, {}, later)
    assert len(got) == sum(date.fromisoformat(d) >= later.date() - timedelta(days=KEEP_DAYS) for d in past) > 10
    d = max(past)
    empty = {**past[d], "rp": [None] * 48, "ru": [None] * 48}
    assert merge_days(past, {d: empty}, NOW)[d] == past[d]                         # pusta historia nie kasuje zapisanego dnia
    fuller = {**past[d], "rp": [1.0] * 48}
    assert merge_days(past, {d: fuller}, NOW)[d]["rp"][0] == 1.0                   # późno odzyskany pomiar poprawia go
    assert merge_days({"2026-12-20": {"p": "zepsute"}, "2026-12-21": None}, {}, NOW) == {}


def test_file_is_written_once_a_day_survives_damage_and_is_in_the_backup(tmp_path, monkeypatch):
    st = Store(tmp_path)
    days = _sun(_sunny(9)).days
    names, real = [], st._save
    monkeypatch.setattr(st, "_save", lambda n, o: (names.append(n), real(n, o)))
    st.remember_days(days)
    st.remember_days(json.loads(json.dumps(days)))
    assert names == ["nauka.json"]                                                 # drugi raz to samo = bez zapisu na kartę
    assert Store(tmp_path).learn_days == days and "nauka.json" in st.export_bundle()["pliki"]
    (tmp_path / "ostatni.json").write_text('{"x": 1}')
    for zly in ("{ucięty", "[1, 2]"):
        for n in ("nauka.json", "prognozy.json"):
            (tmp_path / n).write_text(zly)
        x = Store(tmp_path)
        assert x.learn_days == {} and x.forecasts == {} and x.learn_lost and x.latest == {"x": 1}      # reszta danych cała
        assert (tmp_path / "nauka.json.uszkodzony").exists()
    x.learn_reported()
    fresh = Store(tmp_path)
    assert not fresh.learn_lost

    def full_disk(*_):
        raise OSError("No space left")
    monkeypatch.setattr(fresh, "_save", full_disk)
    fresh.remember_days(days)
    assert fresh.learn_days == days


# ---- zużycie domu
def _use(n, extra, now=NOW):
    """n dni: prognoza 0,3 kWh na półgodzinę; extra(dzień, godzina) = o ile więcej naprawdę."""
    arch, act = _data({d: (0, {}, 0) for d in range(1, n + 1)}, now)
    first = now.date() - timedelta(days=n)
    act = [(t, .3 + extra(t.toordinal(), t.hour), p) for t, _, p in act if t.date() >= first]
    return learn(arch, act, now, [])


def test_house_use_is_corrected_from_seven_days_only_when_it_helps():
    evening = lambda d, h: .4 if h == 18 else 0                                    # noqa: E731
    assert not _use(6, evening).load_active
    a, b = _use(9, evening), _use(28, evening)
    assert a.load_active and 0 < a.load_bias[18] < b.load_bias[18] < .4 and a.load_bias[3] == 0
    assert b.load_mae_after < b.load_mae_before
    noise = lambda d, h: ((d * 7919 + h * 104729) % 100 / 100 - .5) * .5           # noqa: E731
    L = _use(28, noise)
    assert L.load_days == 28 and not L.load_active and not L.load_better


# ---- kilka źródeł prognozy
def _src(n, a, b, real=6, step=1):
    return {d: (a(d), {"glowna": a(d), "drugie": b(d)}, real if not callable(real) else real(d)) for d in range(1, n * step + 1, step)}


def test_sources_are_chosen_only_after_seven_sunny_days():
    a, b = (lambda d: 9 if d % 2 else 3.5), (lambda d: 6 + .1 * (-1) ** d)
    kw = dict(ids=IDS, ahead=[1.8])
    assert _sun(_src(6, a, b), **kw).pv_mode is None
    m = _sun(_src(12, a, b), **kw).pv_mode
    assert m.get("id") == "drugie" or m["wagi"]["drugie"] > .9


def test_blend_only_when_it_is_not_worse_than_the_first_source():
    kw = dict(ids=IDS, ahead=[1.8])
    m = _sun(_src(14, lambda d: 6 + 2 * (-1) ** d, lambda d: 6 - 2 * (-1) ** d), **kw).pv_mode      # błędy się znoszą
    assert m["tryb"] == "mix" and .4 < m["wagi"]["glowna"] < .6
    m = _sun(_src(14, lambda d: 6 + .3 * (-1) ** d, lambda d: 9 if d % 2 else 3.5), **kw).pv_mode
    assert m == {**m, "tryb": "najlepsze", "id": "glowna"}
    assert _sun(_src(14, lambda d: 6, lambda d: 6), ids=["nowe"]).pv_days == 0
    L = _sun(_src(14, lambda d: 12, lambda d: 6), ids=["glowna"], ahead=[3])
    assert L.pv_mode is None and list(L.sources) == ["glowna"] and L.pv_scale(.9) == pytest.approx(.6, abs=.04)


def test_old_archive_without_sources_still_works():
    arch, act = _data({d: (8, {}, 6) for d in range(1, 16)}, NOW)
    assert learn(arch, act, NOW, IDS, full=CLEAR, ahead=[2]).pv_scale(.9) == pytest.approx(.75, abs=.01)


# ---- bez skoków
def test_nothing_jumps_at_midnight_or_when_the_seventh_day_arrives():
    seen, now = [], datetime(2026, 12, 14, 12)
    first = datetime(2026, 12, 10)
    arch, act, t = {}, [], datetime(2026, 12, 1)
    while t < datetime(2026, 12, 24):
        k = 1 / len(SUN) if t.hour * 2 + t.minute // 30 in SUN else 0
        arch[t.strftime("%Y-%m-%dT%H:%M")] = {"pv": 9 * k, "zu": .3, "zrodla": {"glowna": 9 * k}}
        act.append((t, .3 + (.3 if t.hour == 18 else 0), 9 * k * (.6 if t >= first else .8)))
        t += SLOT
    past = {}
    now = datetime(2026, 12, 6, 12)
    while now < datetime(2026, 12, 20):
        L = learn(arch, [x for x in act if now - timedelta(days=9) <= x[0] < now], now, IDS[:1], past=past, full=CLEAR, ahead=[2.5])
        past = L.days
        lo, hi = L.band([0], [1.0], [.5], [1.3], .3, {0: .9})
        seen.append((L.pv_scale(.9), lo[0], hi[0], sum(L.load_bias)))
        now += timedelta(minutes=15)
    d = [max(abs(a[i] - b[i]) for a, b in zip(seen, seen[1:])) for i in range(4)]
    assert max(d) < .03 and seen[0][0] == 1.0 and seen[-1][0] < .75, d


# ---- cały dom: plan, ekrany, awaria, aktualizacja
def _house(sunny_days, soc_days=20):
    """Dom z historią; Solcast na słoneczne dni zapowiada 9 kWh, a panele dają 5,4."""
    from house import House, typical_days
    now = datetime(2026, 12, 20, 21, tzinfo=timezone.utc)
    halves, arch = typical_days(now, days=soc_days), {}
    bright = {(now - timedelta(days=2 * i + 1)).date() for i in range(sunny_days)}
    for t, (use, _) in list(halves.items()):
        i = t.hour * 2 + t.minute // 30
        fc = (9 if t.date() in bright else 1.5) / 9 if 20 <= i < 29 else 0.0
        halves[t] = (use, fc * (.6 if t.date() in bright else 1))
        arch[t.strftime("%Y-%m-%dT%H:%M")] = {"pv": fc, "zu": round(use, 4), "zrodla": {"glowna": fc}, "zrobiona": "2026-12-01T00:00"}
    st = Store(None)
    st.forecasts = {k: v for k, v in arch.items() if k < now.strftime("%Y-%m-%dT%H:%M")}
    return House(halves, lambda *_: [1.0 if 20 <= i < 29 else 0.0 for i in range(48)]), now, st


@pytest.mark.parametrize("n, k", [(5, 1.0), (9, None)])
def test_whole_house_uses_the_correction_only_with_enough_sunny_days(n, k):
    from house import check_screens, config
    h, now, st = _house(n)
    r, s, out = h.run(now, config(), st)
    assert check_screens(r, s, out) == []
    tomorrow = sum(p.slot.pv_kwh for p in r.played if p.slot.start.date() == (now + timedelta(days=1)).date())
    assert s["nauka"]["pv_days"] == n and s["nauka"]["pv_need"] == 7
    if k:
        assert tomorrow == pytest.approx(9, abs=.05)
        assert r.pv_band[0][30] == pytest.approx(r.played[30].slot.pv_kwh * .5, abs=.01)           # pasmo prosto z Solcast
    else:
        assert 5.4 < tomorrow < 8.2
        assert s["noc"]["pv_zakres"][0] <= s["noc"]["pv_jutro_kwh"] <= s["noc"]["pv_zakres"][1]
    assert len(st.learn_days) >= 18 and max(st.learn_days) == "2026-12-19"                        # aktualizacja: stare prognozy od razu w nowym zapisie
    assert "days" not in s["nauka"]                                                                 # rok danych nie jedzie do przeglądarki


def test_whole_house_with_a_damaged_file_plans_and_says_so():
    from house import config
    from domplan.ha.live import run_once
    h, now, st = _house(5)
    h.now = now
    r = run_once(config(), h, now, archive={}, past={}, past_lost=True)
    assert "w.learn_lost" in [k for k, _ in r.warning_keys] and r.played and r.learned.pv_scale() == 1.0
    r = run_once(config(), h, now, archive=st.forecasts_copy(), past={"2026-12-10": {"p": 1}})
    assert r.learned.pv_days == 5
