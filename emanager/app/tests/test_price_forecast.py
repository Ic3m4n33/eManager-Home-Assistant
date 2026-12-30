"""Prognoza cen półgodzinnych: uczciwa ocena, prawdziwa cena wygrywa, prognoza nigdy nie trafia do zapisanych cen."""
import random
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from domplan.ha import cena_prognoza as CP
from domplan.ha import devices as DV
from domplan.ha import live as LV
from domplan.ha import snapshot as SN
from domplan.ha.store import Store
from domplan.inputs import Rate, Tariff
from house import House, check_screens, config, typical_days

NOW = datetime(2026, 12, 16, 11, 0, tzinfo=timezone.utc)
N = NOW.replace(tzinfo=None)
H = timedelta(minutes=30)
weekend = lambda d: d.weekday() >= 5      # noqa: E731


def cena(t, poziom=0.0, szum=0.0, r=random.Random(1)):
    h = t.hour + t.minute / 60
    return round(16 + (14 if 16 <= h < 19 else -8 if 1 <= h < 5 else 0) - (4 if weekend(t) else 0) + poziom + r.gauss(0, szum), 2)


def historia(dni=40, szum=1.0, f=cena, do=None):
    d0 = datetime.combine(N.date(), datetime.min.time()) - timedelta(days=dni)
    return {(d0 + i * H).strftime(CP.FMT): [f(d0 + i * H, szum=szum), 8.0] for i in range(dni * 48)}


def dzis(n=48):
    d0 = datetime.combine(N.date(), datetime.min.time())
    return tuple(((d0 + i * H).strftime(CP.FMT), cena(d0 + i * H)) for i in range(n))


def tar(n=48):
    return Tariff((Rate(datetime.min.time(), datetime.min.time(), 16.0),), 8.0, half_hourly=dzis(n))


def test_forecast_finds_the_evening_peak_and_the_real_price_wins():
    t, o = CP.uzupelnij(tar(), historia(), N, weekend)
    assert o["stan"] == "prognoza" and o["od"] == "2026-12-17T00:00" and o["blad_p"] < o["srednia_p"] / 2
    assert t.import_at(N) == cena(N)
    j = datetime(2026, 12, 17)
    assert t.import_at(j.replace(hour=17)) > 27 and t.import_at(j.replace(hour=3)) < 11
    full, o = CP.uzupelnij(tar(400), historia(), N, weekend)
    assert o["stan"] == "znane" and full.half_hourly == tar(400).half_hourly


def test_level_follows_the_last_days():
    drogo = {k: [v[0] + (10 if k >= "2026-12-14" else 0), v[1]] for k, v in historia(szum=0).items()}
    a, _ = CP.uzupelnij(tar(), historia(szum=0), N, weekend)
    b, o = CP.uzupelnij(tar(), drogo, N, weekend)
    x = datetime(2026, 12, 17, 12)
    assert a.import_at(x) + 2 < b.import_at(x) < a.import_at(x) + 10


@pytest.mark.parametrize("ceny, stan", [({}, "za_malo"), (historia(9), "za_malo"), (historia(f=lambda t, szum: random.Random(str(t)).uniform(0, 40)), "slaba"),
                                        ({**historia(9), "x": [1], "2026-12-01T00:00": None}, "za_malo")])
def test_without_a_good_reason_nothing_changes(ceny, stan):
    t, o = CP.uzupelnij(tar(), ceny, N, weekend)
    assert o["stan"] == stan and t == tar()
    flat = Tariff((Rate(datetime.min.time(), datetime.min.time(), 16.0),), 8.0)
    assert CP.uzupelnij(flat, historia(), N, weekend) == (flat, {"stan": "bez_polgodzin"})


def dom(on, prices):
    h = House(typical_days(NOW), lambda *_: [2 / 9 if 20 <= i < 29 else 0 for i in range(48)])
    h.now, h.out = NOW, {}
    cfg = replace(config(inverter_brand="solis"), tariff=tar(), price_forecast=on, main_fuse_a=60)
    r = LV.run_once(cfg, h, NOW, publish=True, prices=prices, car={"control": {"tryb": "sterowanie", "urzadzenia": {"falownik": True}}, "ev": {}})
    return r, SN.build(r, cfg, Store(None), 1.0), h.out, cfg


def test_whole_plan_uses_it_and_only_real_prices_are_stored():
    r, s, out, cfg = dom(True, historia())
    assert s["ceny_prognoza"]["stan"] == "prognoza" and not check_screens(r, s, out)
    jutro = {p.slot.start: p.slot.import_p for p in r.played if p.slot.start.date() == date(2026, 12, 17)}
    assert max(jutro.values()) - min(jutro.values()) > 15
    assert r.tariff.half_hourly == cfg.tariff.half_hourly                          # prognoza nie udaje prawdziwej ceny
    r0, s0, _, _ = dom(False, historia())
    assert s0["ceny_prognoza"] is None and len({p.slot.import_p for p in r0.played if p.slot.start.date() == date(2026, 12, 17)}) == 1


def test_runner_keeps_the_prices_from_the_integration():
    """Ceny z integracji zna tylko przeliczenie. Wcześniej zapisywała się taryfa z ustawień, czyli nic."""
    r, _, _, cfg = dom(False, {})
    s = Store(None)
    R = LV.Runner(replace(cfg, tariff=replace(cfg.tariff, half_hourly=())), None, 30, publish=False, store=s, log=lambda m: None)
    R.maybe_tariffs(r)
    assert len(s.prices_copy()) == 48 and R._sim_cfg.tariff.is_half_hourly


def test_the_switch_is_saved_only_for_half_hourly_prices():
    dev = {"id": "taryfa", "kategoria": "taryfa", "marka": "wlasna", "encje": {}, "parametry": {"taryfa": [{"od": "00:00", "do": "00:00", "pensy": 20}], "eksport_pensy": 5, "tanie_okno": ["00:00", "00:00"],
           "zrodlo": "octopus", "octopus_import": "event.a_current_day_rates", "prognoza_cen": True}}
    v = DV.validate(dev, None)
    assert v["parametry"]["prognoza_cen"] is True
    dev["parametry"]["zrodlo"] = "custom"
    assert DV.validate(dev, None)["parametry"]["prognoza_cen"] is False
