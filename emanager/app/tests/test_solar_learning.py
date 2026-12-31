"""Nauka prognozy słońca: mnożnik z właściwego źródła, bez skoku w nocy i bez dni z wyłączonymi panelami."""
from datetime import datetime, timedelta

import pytest

from domplan.ha.learning import learn, window_start

SLOT = timedelta(minutes=30)
IDS = ["glowna", "drugie"]                            # dwie prognozy dodane w Urządzeniach
SUN = range(20, 28)                                    # 10:00–14:00


def _data(days, now, first=None):
    """days: {ile dni temu: (pv z archiwum, {źródło: kWh/dzień}, pomiar kWh/dzień)} → (archiwum, pomiary)."""
    arch, act = {}, []
    t = first or window_start(now)
    while t < now:
        pv, src, real = days.get((now.date() - t.date()).days, (0, {}, 0))
        k = 1 / len(SUN) if t.hour * 2 + t.minute // 30 in SUN else 0
        arch[t.strftime("%Y-%m-%dT%H:%M")] = {"pv": pv * k, "zu": 0.3, "zrodla": {i: v * k for i, v in src.items()}}
        act.append((t, 0.3, real * k))
        t += SLOT
    return arch, act


def test_scale_comes_from_the_source_in_use():
    # Solcast zawyża 2×, drugie źródło trafia; do wczoraj plan (pole „pv”) szedł z Solcast
    real = {1: 1, 2: 5, 3: 2, 4: 6, 5: 1, 6: 4, 7: 3}
    wrong_shape = {1: 6, 2: 6, 3: 8, 4: 7, 5: 5, 6: 5, 7: 6}
    now = datetime(2026, 12, 26, 12)
    arch, act = _data({d: (s, {"glowna": s, "drugie": real[d] * (1 + 0.05 * (-1) ** d)}, real[d]) for d, s in wrong_shape.items()}, now)
    L = learn(arch, act, now, IDS)
    assert L.pv_mode.get("id") == "drugie" or L.pv_mode["wagi"]["drugie"] > 0.9
    assert L.pv_scale() == pytest.approx(1.0, abs=0.06)          # było 0,6: mnożnik Solcast na prognozie drugiego źródła


def test_scale_of_a_blend_uses_the_blend():
    # błędy obu źródeł się znoszą → mieszanka; jej mnożnik to 1, choć „pv” w archiwum było 2× za duże
    now = datetime(2026, 12, 26, 12)
    arch, act = _data({d: (8, {"glowna": 4 + (-1) ** d, "drugie": 4 - (-1) ** d}, 4) for d in range(1, 8)}, now)
    L = learn(arch, act, now, IDS)
    assert L.pv_mode["tryb"] == "mix"
    assert L.pv_scale() == pytest.approx(1.0, abs=0.15)      # stare: 0,6


def test_scale_does_not_jump_during_the_night():
    ratio = {1: .5, 2: .6, 3: .7, 4: .8, 5: 1.1, 6: 1.2, 7: 1.3, 8: 1.4}
    seen = []
    for hm in ((1, 0), (4, 0), (4, 30), (7, 30)):
        now = datetime(2026, 12, 26, *hm)
        arch, act = _data({d: (4, {"glowna": 4}, 4 * r) for d, r in ratio.items()}, now)
        L = learn(arch, act, now, IDS)
        seen.append((L.pv_scale(), *L.pv_spread()))
        assert L.pv_days == 7
    # nauka przesuwa się równo przez całą dobę, więc przez noc zmienia się tylko odrobinę (kiedyś: skok o 04:30)
    assert all(max(abs(x - y) for x, y in zip(a, b)) < .015 for a, b in zip(seen, seen[1:]))


def test_days_with_panels_off_are_ignored():
    now = datetime(2026, 12, 26, 12)
    days = {d: (4, {"glowna": 4}, 4) for d in range(1, 8)}
    days[2] = days[3] = (4, {"glowna": 4}, 0)          # falownik wyłączony: 0 kWh przez całą dobę
    arch, act = _data(days, now)
    L = learn(arch, act, now, IDS)
    assert L.pv_days == 5 and L.pv_scale() == pytest.approx(1.0) and L.pv_spread()[0] == pytest.approx(1.0)


def test_old_archive_without_sources_still_works():
    now = datetime(2026, 12, 26, 12)
    arch, act = _data({d: (4, {}, 3) for d in range(1, 8)}, now)
    assert learn(arch, act, now, IDS).pv_scale() == pytest.approx(0.75)


def test_near_tie_keeps_the_blend():
    # źródła prawie równe: przewaga rzędu 1 % to przypadek, więc żadne nie wypada z gry
    now = datetime(2026, 12, 26, 12)
    arch, act = _data({d: (4, {"glowna": 5 if d % 2 else 3, "drugie": 5.02 if d % 2 else 2.98}, 4) for d in range(1, 8)}, now)
    m = learn(arch, act, now, IDS).pv_mode
    assert m["tryb"] == "mix" and m["wagi"]["glowna"] == pytest.approx(0.5, abs=0.02)


def test_steady_error_is_corrected_fully_but_weather_noise_is_not():
    now = datetime(2026, 12, 26, 12)
    steady = {d: (4, {"glowna": 4}, 4 * r) for d, r in enumerate((.78, .8, .82, .8, .79, .81, .8), 1)}
    noisy = {d: (4, {"glowna": 4}, 4 * r) for d, r in enumerate((.35, 1.6, .7, .4, 1.5, .8, .5), 1)}
    k = lambda days: learn(*_data(days, now), now, IDS)
    assert k(steady).pv_scale() == pytest.approx(0.8, abs=0.01)
    L = k(noisy)
    assert (1 - L.pv_scale()) < 0.5 * (1 - L.pv_p50)      # z odchylenia mediany zostaje mniej niż połowa
    lo, hi = L.pv_spread()                                 # pasmo dalej obejmuje dni, które naprawdę były
    assert lo * L.pv_scale() == pytest.approx(L.pv_p10, abs=0.01) and hi * L.pv_scale() == pytest.approx(L.pv_p90, abs=0.01)


def test_blend_weights_stay_close_to_equal():
    now = datetime(2026, 12, 26, 12)
    arch, act = _data({d: (4, {"glowna": 4 + 1.5 * (-1) ** d, "drugie": 4 - (-1) ** d}, 4) for d in range(1, 8)}, now)
    m = learn(arch, act, now, IDS).pv_mode
    assert m["tryb"] == "mix" and 0.5 < m["wagi"]["drugie"] <= 0.75      # samo 1/błąd² dałoby ok. 0,9


def test_dark_days_do_not_inflate_a_sunny_day():
    # w pochmurne dni 0,6 → 1,1 kWh (×1,8), w słoneczne trafia: jutrzejsze słońce ma zostać bez podbicia
    now = datetime(2026, 12, 26, 12)
    days = {d: (0.6, {"glowna": 0.6}, 1.1) for d in (1, 2, 4, 6)} | {d: (8, {"glowna": 8}, 7.8) for d in (3, 5, 7)}
    assert learn(*_data(days, now), now).pv_scale() == pytest.approx(1.0, abs=0.05)


def test_source_that_was_not_added_is_not_learned_from():
    now = datetime(2026, 12, 26, 12)
    arch, act = _data({d: (4, {"glowna": 8, "drugie": 4}, 4) for d in range(1, 8)}, now)
    L = learn(arch, act, now, ["glowna"])
    assert L.pv_mode is None and list(L.sources) == ["glowna"] and L.pv_scale() == pytest.approx(0.6)
    assert learn(arch, act, now, ["nowe"]).pv_days == 0


def test_more_sun_than_forecast_does_not_raise_tomorrow():
    """31.12.2026: tydzień ciemnych dni ze słońcem ponad prognozę zrobił z 9,5 kWh na jutro 13 i skasował nocne ładowanie.
    Decyzja Pawła: kilka dni to za mało. Mnożnik zostaje 1 przez cały dzień, a ekran nadal wie, że słońca było więcej."""
    dni = {d: (f, {"glowna": f}, 1.5 * f) for d, f in {1: 2.0, 2: 1.4, 3: 4.7, 4: .9, 5: 3.1, 6: 2.2, 7: 1.8, 8: 2.0, 9: 2.4}.items()}
    for h in range(0, 24):
        now = datetime(2026, 12, 31, h, 25)
        arch, act = _data(dni, now)
        L = learn(arch, act, now, IDS[:1])
        assert L.pv_scale() == 1.0 and L.pv_seen() > 1.2, h
        lo, hi = L.pv_spread()
        assert .3 <= lo <= 1.0 <= hi < 1.3                        # rozrzut też nie podnosi prognozy
    assert L.to_dict()["pv_scale"] == 1.0 and L.to_dict()["pv_seen"] == pytest.approx(L.pv_seen())


def test_a_forecast_that_always_promises_too_much_is_still_lowered():
    now = datetime(2026, 12, 31, 12)
    arch, act = _data({d: (6, {"glowna": 6}, 4.2) for d in range(1, 10)}, now)
    L = learn(arch, act, now, IDS[:1])
    assert L.pv_scale() == L.pv_seen() == pytest.approx(.7, abs=.03)
