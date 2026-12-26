"""Nauka prognozy słońca: mnożnik z właściwego źródła, bez skoku w nocy i bez dni z wyłączonymi panelami."""
from datetime import datetime, timedelta

import pytest

from domplan.ha.learning import learn, window_start

SLOT = timedelta(minutes=30)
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
    # Solcast zawyża 2×, zachmurzenie trafia; do wczoraj plan (pole „pv”) szedł z Solcast
    real = {1: 1, 2: 5, 3: 2, 4: 6, 5: 1, 6: 4, 7: 3}
    wrong_shape = {1: 6, 2: 6, 3: 8, 4: 7, 5: 5, 6: 5, 7: 6}
    now = datetime(2026, 12, 26, 12)
    arch, act = _data({d: (s, {"glowna": s, "chmury": real[d] * (1 + 0.05 * (-1) ** d)}, real[d]) for d, s in wrong_shape.items()}, now)
    L = learn(arch, act, now)
    assert L.pv_mode.get("id") == "chmury" or L.pv_mode["wagi"]["chmury"] > 0.9
    assert L.pv_scale() == pytest.approx(1.0, abs=0.06)          # było 0,6: mnożnik Solcast na prognozie z zachmurzenia


def test_scale_of_a_blend_uses_the_blend():
    # błędy obu źródeł się znoszą → mieszanka; jej mnożnik to 1, choć „pv” w archiwum było 2× za duże
    now = datetime(2026, 12, 26, 12)
    arch, act = _data({d: (8, {"glowna": 4 + (-1) ** d, "chmury": 4 - (-1) ** d}, 4) for d in range(1, 8)}, now)
    L = learn(arch, act, now)
    assert L.pv_mode["tryb"] == "mix"
    assert L.pv_scale() == pytest.approx(1.0, abs=0.15)      # stare: 0,6


def test_scale_does_not_change_during_the_night():
    ratio = {1: .5, 2: .6, 3: .7, 4: .8, 5: 1.1, 6: 1.2, 7: 1.3, 8: 1.4}
    seen = set()
    for hm in ((1, 0), (4, 0), (4, 30), (7, 30)):
        now = datetime(2026, 12, 26, *hm)
        arch, act = _data({d: (4, {"glowna": 4}, 4 * r) for d, r in ratio.items()}, now)
        L = learn(arch, act, now)
        seen.add((L.pv_days, L.pv_scale(), L.pv_spread()))
    assert len(seen) == 1 and next(iter(seen))[0] == 7


def test_days_with_panels_off_are_ignored():
    now = datetime(2026, 12, 26, 12)
    days = {d: (4, {"glowna": 4}, 4) for d in range(1, 8)}
    days[2] = days[3] = (4, {"glowna": 4}, 0)          # falownik wyłączony: 0 kWh przez całą dobę
    arch, act = _data(days, now)
    L = learn(arch, act, now)
    assert L.pv_days == 5 and L.pv_scale() == pytest.approx(1.0) and L.pv_spread()[0] == pytest.approx(1.0)


def test_old_archive_without_sources_still_works():
    now = datetime(2026, 12, 26, 12)
    arch, act = _data({d: (4, {}, 3) for d in range(1, 8)}, now)
    assert learn(arch, act, now).pv_scale() == pytest.approx(0.75)


def test_near_tie_keeps_the_blend():
    # źródła prawie równe: przewaga rzędu 1 % to przypadek, więc żadne nie wypada z gry
    now = datetime(2026, 12, 26, 12)
    arch, act = _data({d: (4, {"glowna": 5 if d % 2 else 3, "chmury": 5.02 if d % 2 else 2.98}, 4) for d in range(1, 8)}, now)
    m = learn(arch, act, now).pv_mode
    assert m["tryb"] == "mix" and m["wagi"]["glowna"] == pytest.approx(0.5, abs=0.02)
