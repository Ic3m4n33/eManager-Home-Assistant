"""Integracja z cenami prądu przestaje podawać ceny: plan nie staje, nie zgaduje po cichu i mówi o tym."""
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from domplan.ha import live as LV
from domplan.ha import snapshot as SN
from domplan.ha.store import Store
from domplan.inputs import Tariff
from house import House, check_screens, config, typical_days
from test_price_forecast import NOW, N, cena, historia, tar

H = timedelta(minutes=30)
DZIS = {k: [v, 8.0] for k, v in tar(96).half_hourly}


def przebieg(prices, stawki=(), ceny=None, zrodlo="octopus", store=None, sell=None):
    h = House(typical_days(NOW), lambda *_: [2 / 9 if 20 <= i < 29 else 0 for i in range(48)])
    h.now, h.out = NOW, {}
    if ceny:
        h.st["sensor.ceny"] = ceny
    cfg = replace(config(inverter_brand="solis"), tariff=Tariff(stawki, 8.0), tariff_source=zrodlo, octopus_import_entity="event.x_current_day_rates", price_entity="sensor.ceny")
    r = LV.run_once(cfg, h, NOW, publish=True, prices=prices, sell=sell, car={"control": {"tryb": "sterowanie", "urzadzenia": {"falownik": True}}, "ev": {}})
    return r, SN.build(r, cfg, store or Store(None), 1.0), h.out


@pytest.mark.parametrize("zrodlo", ["octopus", "encja"])
def test_prices_published_earlier_stay_then_the_typed_rates(zrodlo):
    r, s, out = przebieg({**historia(), **DZIS}, tar().import_rates, zrodlo=zrodlo)
    p = {x.slot.start: x.slot.import_p for x in r.played}
    assert all(abs(v - cena(t)) < 0.01 for t, v in p.items() if t < datetime(2026, 12, 18)) and "w.no_prices" in s["ostrzezenia_klucze"]
    assert not check_screens(r, s, out)


def test_no_typed_rates_average_of_recent_days_is_not_taken_for_a_real_price():
    r, s, out = przebieg(historia())
    p = {x.slot.start: x.slot.import_p for x in r.played}
    noc, wieczor = p[datetime(2026, 12, 17, 2)], p[datetime(2026, 12, 17, 17)]
    assert wieczor - noc > 15 and "w.no_prices_avg" in s["ostrzezenia_klucze"] and not r.tariff.half_hourly
    assert not check_screens(r, s, out)


def test_nothing_known_is_a_clear_error_not_free_electricity():
    with pytest.raises(LV.LiveError) as e:
        przebieg({})
    assert "Integracja z cenami" in e.value.text("pl") and "price integration" in e.value.text("en")


def test_one_message_a_day_and_none_for_a_short_gap(monkeypatch):
    s = Store(None)
    R = LV.Runner(config(inverter_brand="solis"), None, 30, publish=False, store=s, log=lambda m: None)
    out = []
    monkeypatch.setattr(R, "notice", lambda k, pl, en: out.append(k))
    zle = {"ostrzezenia_klucze": ["w.no_prices"], "ostrzezenia": {"pl": ["a"], "en": ["b"]}}
    for x in (zle, {}, zle):
        R._ceny_brak(x, N)
    assert not out
    R._ceny_brak(zle, N)
    assert out == [f"ceny_brak:{N:%Y-%m-%d}"]
