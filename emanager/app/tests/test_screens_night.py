"""Cały wieczór i noc w udawanym domu, z baterią prawie pełną i BMS ograniczającym prąd: co godzinę wszystkie zakładki
i encje mają pokazywać te same liczby, a plan nie może się zmieniać tylko dlatego, że minęła godzina."""
from datetime import datetime, timedelta, timezone

import pytest
from house import House, check_screens, config, typical_days

START, END = datetime(2026, 12, 26, 16, 1, tzinfo=timezone.utc), datetime(2026, 12, 27, 10, 1, tzinfo=timezone.utc)


def night(sun, step=2, lang="en", start=START, **kw):
    fc = [sun / 9 if 20 <= i < 29 else 0.0 for i in range(48)]
    house = House(typical_days(END), lambda now, day: fc, socs={START.replace(tzinfo=None, minute=0): 99.0}, **kw)
    cfg, t, out = config(lang), start, []
    while t < END:
        out.append(house.run(t, cfg))
        t += timedelta(hours=step)
    return house, out


@pytest.mark.parametrize("sun, lang", [(0.5, "pl"), (4.0, "en"), (12.0, "pl")])
def test_all_screens_and_entities_agree_all_night(sun, lang):
    _, runs = night(sun, lang=lang)
    assert [x for r, s, out in runs for x in check_screens(r, s, out)] == []


def test_dull_winter_night_is_the_same_every_hour():
    _, runs = night(0.5, step=1)
    evening = [s for _, s, _ in runs if s["czas"] < "2026-12-27T01:30"]
    assert any(80 <= s["teraz"]["bateria"] <= 91 for s in evening)                       # bateria prawie pełna, BMS ogranicza prąd
    full = [int(s["noc"]["pelna_o"][:2]) * 60 + int(s["noc"]["pelna_o"][3:]) for s in evening]
    assert max(full) - min(full) <= 30                                                    # dawniej 06:00 zamiast 04:00
    assert {s["noc"]["cel_proc"] for s in evening} <= {99, 100}
    assert max(s["oszczednosc_p"] for _, s, _ in runs) < 5                                # dawniej rosła nocą do 95 p


def test_plan_matches_what_the_inverter_really_did():
    house, runs = night(0.5, step=9)
    promised = runs[0][1]["noc"]["pelna_o"]
    real = next(t for t, v in house.rows if t > START + timedelta(hours=9) and v["sensor.soc"] >= 100)
    want = real.replace(hour=int(promised[:2]), minute=int(promised[3:]))
    assert abs((real - want).total_seconds()) <= 75 * 60


def test_near_tie_keeps_the_plan_chosen_half_an_hour_earlier():
    """Prawie równe wyniki: bez pamięci poprzedniego wyboru plan przeskakiwał między „ostrożnym” a „typowym”."""
    house, runs = night(12.0, step=9)
    now = START + timedelta(hours=6)
    house.key = None
    bez_zapasu = config(risk="bold")                     # w pozostałych podejściach część opcji odpada, bo ma za mały albo za duży zapas (od 0.39.6)
    r, _, _ = house.run(now, bez_zapasu)
    score = {e.key: e.score for e in r.decision.evaluations}
    others = [k for k in score if k not in (r.decision.chosen.key, "current_settings")]
    close = min(others, key=score.get)
    house.key = close
    again = house.run(now, bez_zapasu)[0].decision
    assert (again.chosen.key == close) == (score[close] < score[r.decision.chosen.key] + 3 - 0.5)
