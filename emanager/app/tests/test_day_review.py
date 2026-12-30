"""Ocena dnia: ile zabrakło do planu idealnego i co kosztowało najwięcej (słońce, zużycie, pora czy praca baterii)."""
from datetime import datetime, time, timedelta

import pytest
from house import config
from test_charge_windows import COSY

from domplan.ha.replay import Replayer

H = timedelta(minutes=30)
D0 = datetime(2026, 12, 14)


def powtorka(pv_prog=0.1, zu_prog=0.4, pv=0.1, zu=0.4, soc=None, tariff=None, toczone=False, cw=(time(1), time(8)), przesun=0):
    sun = lambda n, x: x if 20 <= n < 30 else 0.0             # noqa: E731
    use = lambda n, x: x                                      # noqa: E731
    act, arch, hist = [], {}, []
    for i in range(-48, 97):
        t, n = D0 + i * H, i % 48
        act.append((t, use(n, zu), sun(n, pv)))
        arch[t.strftime("%Y-%m-%dT%H:%M")] = {"zu": use(n, zu_prog), "pv": sun((n - przesun) % 48, pv_prog), "zrobiona": (D0 - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M")}
        hist.append((t, soc(t) if soc else 50))
    cfg = config(cheap_window=cw, **({"tariff": tariff} if tariff else {}))
    r = Replayer(cfg, arch, act, hist, {}, toczone=toczone)
    slots = r.actual_slots(D0)
    s0 = (soc(D0) if soc else 50) * cfg.battery_kwh / 100
    row = {"rzeczywistosc_p": r.reality(slots, D0), "sufit_p": r.ceiling(slots, s0, r.actual_slots(D0 + timedelta(days=1))),
           "stale_p": r.fixed(slots, s0), "emanager": {"balanced": {"koszt_p": r.emanager(slots, D0, s0, "balanced", every=8)[0]}}}
    return r, row, slots


def test_battery_that_did_nothing_is_named():
    r, row, slots = powtorka()
    o = r.ocena(row, slots, D0)
    assert o["powod"] == "bateria" and o["strata_p"] > 0 and o["slowo"] in ("przecietna", "slaba")


@pytest.mark.parametrize("kw,powod", [({"pv_prog": 1.2, "pv": 0.1}, "slonce_mniej"), ({"pv_prog": 0.1, "pv": 1.2}, "slonce_wiecej"),
                                      ({"zu_prog": 0.8, "zu": 0.3}, "zuzycie_mniej"), ({"zu_prog": 0.2, "zu": 0.7}, "zuzycie_wiecej"),
                                      ({"pv_prog": 0.8, "pv": 0.8, "przesun": 6}, "pora")])
def test_wrong_forecast_is_named(kw, powod):
    r, row, slots = powtorka(**kw)
    row["emanager"]["balanced"]["koszt_p"] = row["sufit_p"] + 80                    # plan stracił na prognozie, bateria go wykonała
    o = r.ocena(row | {"rzeczywistosc_p": row["sufit_p"] + 85}, slots, D0)
    assert o["powod"] == powod and o["powod_p"] == pytest.approx(80, abs=.2) and o["strata_p"] == pytest.approx(85, abs=.2)


def test_perfect_day_and_missing_data():
    r, row, slots = powtorka()
    ok = r.ocena(row | {"rzeczywistosc_p": row["sufit_p"] - 3}, slots, D0)
    assert ok == {"slowo": "bardzo_dobra", "strata_p": 0.0, "powod": "nic"}
    assert r.ocena(row | {"rzeczywistosc_p": None}, slots, D0) is None
    assert r.ocena(row | {"emanager": {}}, slots, D0) is None


def test_several_cheap_periods_are_replayed_like_live():
    _, one, _ = powtorka(tariff=COSY, cw=(time(4), time(7)))
    _, many, _ = powtorka(tariff=COSY, cw=(time(4), time(7)), toczone=True)
    assert many["stale_p"] == pytest.approx(one["stale_p"])
    em = many["emanager"]["balanced"]["koszt_p"]
    assert many["sufit_p"] - 1 <= em < many["stale_p"]                     # plan z oknem jadącym za ceną wygrywa z jednym stałym oknem
