"""Prąd, który zużywa sam falownik: mierzony w każdym domu osobno i doliczany w planie."""
import random
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace as NS

import numpy as np
import pytest

from domplan import odporny, planner
from domplan.ha import capacity as CP
from domplan.ha import live as LV
from domplan.ha.store import Store
from domplan.model import SLOT_HOURS, BatterySpec, SiteSpec, Slot
from domplan.planner import natural_delta, sell_delta, slot_flows
from house import CAP, House, check_screens, config, typical_days

T0 = datetime(2026, 12, 14, 18, 0)
NOW = datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc)


def site(own=0.0, **k):
    return SiteSpec(battery=BatterySpec(capacity_kwh=10, reserve_pct=10, own_w=own, **k))


def slot(pv=0.0, load=0.2, t=T0):
    return Slot(t, pv, load, 37.0, 10.0)


def evenings(days=5, own=140.0, load=350.0, eff=CP.INV_RT ** .5, n=10, **ch):
    """Półgodziny jak z historii: (dzień, z baterii, dom, % od, % do, licznik)."""
    return [(date(2026, 12, 1) + timedelta(days=d), ch.get("bat", (load / eff + own) / 2000), load / 2000, 80 - i, 79 - i, ch.get("m")) for d in range(days) for i in range(n)]


# ---- pomiar -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("own", [0, 40, 140, 250])
def test_measures_what_this_inverter_uses(own):
    assert CP.own_use(evenings(own=own)) == pytest.approx(own, abs=5)


def test_too_little_data_means_not_known_and_not_zero():
    assert CP.own_use(evenings(days=4)) is None and CP.own_use(evenings(days=5)) is not None
    assert CP.own_use(evenings(n=5)) is None
    assert CP.own_use([]) is None


def test_sale_car_grid_help_and_bad_readings_do_not_count():
    dobre, nan = evenings(), float("nan")
    zle = evenings(bat=1.6) + evenings(bat=.1) + evenings(bat=None) + evenings(bat=nan) + evenings(own=400, m=(.3, 0)) + evenings(own=400, m=(0, .3))
    assert CP.own_use(zle) is None
    assert CP.own_use(dobre + zle) == CP.own_use(dobre)


def test_one_strange_evening_changes_nothing_and_disagreeing_sensors_are_refused():
    dziwny = [(date(2026, 12, 20), *r[1:]) for r in evenings(days=1, own=500)]
    assert CP.own_use(evenings() + dziwny) == pytest.approx(140, abs=5)
    assert CP.own_use(evenings(own=450)) is None                          # tyle nie zużywa falownik: czujniki się nie zgadzają
    assert CP.own_use(evenings(own=330), inverter_w=12000) == 330         # duży falownik może więcej


# ---- plan -------------------------------------------------------------------------------------------------------
def test_battery_gives_the_house_and_the_inverter_but_rests_for_free():
    a, b, s = site(), site(140), slot()
    assert -(natural_delta(b, s, 8) - natural_delta(a, s, 8)) * .95 == pytest.approx(.07)
    f = slot_flows(b, s, natural_delta(b, s, 8))
    assert f.import_kwh == pytest.approx(0) and f.export_kwh == pytest.approx(0)
    assert slot_flows(b, s, 0).import_kwh == pytest.approx(s.load_kwh)    # bateria stoi w nocy: falownik nic nie dolicza
    assert natural_delta(b, s, 1.0) == 0


def test_energy_always_adds_up():
    r = random.Random(3)
    for _ in range(3000):
        st = site(r.choice([0, 60, 140, 300]))
        b, s, soc = st.battery, slot(r.choice([0, r.uniform(0, 2.5)]), r.uniform(.02, 2)), r.uniform(1, 10)
        for d in (natural_delta(st, s, soc), 0.0, r.uniform(0, 1.2), sell_delta(st, s, soc, r.uniform(0, 2), 2)[0]):
            f = slot_flows(st, s, d)
            dc = d / b.charge_eff if d > 0 else d * b.discharge_eff
            own = min(b.own_kwh(SLOT_HOURS), s.pv_kwh + abs(dc))
            assert f.import_kwh + s.pv_kwh == pytest.approx(s.load_kwh + own + dc + f.export_kwh + f.curtailed_kwh, abs=1e-9)
            assert min(f.import_kwh, f.export_kwh, f.curtailed_kwh) >= 0
            imp, exp, g = odporny._przeplywy(st, np.array(s.pv_kwh), np.array(s.load_kwh), np.array(d))
            assert (float(imp), float(exp), float(g)) == pytest.approx((f.import_kwh, f.export_kwh, f.grid_to_battery_kwh))


def test_sun_below_the_inverters_own_use_does_not_charge():
    assert natural_delta(site(140), slot(pv=.25, load=.2), 5) < 0 < natural_delta(site(), slot(pv=.25, load=.2), 5)


def test_a_sale_sells_what_was_planned():
    st, s = site(140), slot()
    d, part = sell_delta(st, s, 9, .5, 2)
    assert slot_flows(st, s, d).export_kwh == pytest.approx(.5) and 0 < part < 1


def test_night_charge_covers_the_inverter_too():
    """Drogi dzień bez słońca: z większym zużyciem własnym plan ładuje w nocy odpowiednio więcej, a nie kupuje drogo w dzień."""
    sl = [Slot(datetime(2026, 12, 14, 1) + i * timedelta(minutes=30), 0, .15, 17.8 if i < 14 else 37.3, 10.3) for i in range(48)]
    def rano(own):
        p = planner.plan(site(own), sl, 1.0, planner.PlannerConfig(export_allowed=lambda s: False))
        return p[13].soc_end_kwh, sum(x.import_kwh for x in p[14:])
    (a, _), (b, drogo) = rano(0), rano(140)
    assert b - a == pytest.approx(34 * .07 / .95, abs=.5) and drogo < .1


# ---- cały program -----------------------------------------------------------------------------------------------
def dom(own):
    return House(typical_days(NOW), lambda now, d0: [0.0] * 48, own=own)


def test_whole_app_measures_it_shows_it_and_the_evening_agrees_with_the_house():
    h, st, cfg = dom(140), Store(None), config("pl")
    r, s, _ = h.run(NOW, cfg, st)
    assert r.own_w is not None and s["falownik_teraz"]["plan"]["wlasne_w"] is None        # pierwsze przeliczenie dopiero mierzy
    cfg = LV._with_measured_rt(cfg, st)
    bez = h.run(NOW, replace(cfg, battery_own_w=None))[0].played
    r, s, out = h.run(NOW, cfg, st)
    assert s["falownik_teraz"]["plan"]["wlasne_w"] == r.own_w and check_screens(r, s, out) == []
    # w udawanym domu sama strata procentowa jest większa niż w planie, dlatego pomiar wychodzi ponad 140
    assert 135 <= r.own_w <= 230
    # tyle procent ma ta bateria naprawdę po wieczorze (o 01:00); plan ma to przewidzieć, a bez zużycia falownika obiecywał za dużo
    naprawde = next(v["sensor.soc"] for t, v in h.rows if t == NOW + timedelta(hours=7))
    plan, stary = (100 * p[13].soc_end_kwh / CAP for p in (r.played, bez))
    assert abs(plan - naprawde) <= 2 and stary - naprawde >= 4, (naprawde, plan, stary)


def test_the_last_good_measurement_stays_when_the_battery_sensor_dies():
    h, st, cfg = dom(140), Store(None), config()
    r, *_ = h.run(NOW, cfg, st)
    w = r.own_w
    for _, v in h.rows:
        v["sensor.bat"] = "unavailable"
    cfg = LV._with_measured_rt(cfg, st)
    r, s, out = h.run(NOW, cfg, st)
    assert r.own_w is None and s["falownik_teraz"]["plan"]["wlasne_w"] == w and r.played and check_screens(r, s, out) == []
    assert LV._with_measured_rt(cfg, st).battery_own_w == w
    assert LV._with_measured_rt(config(battery_since="2027-01-01"), st).battery_own_w is None      # po wymianie baterii mierzymy od nowa


def test_home_without_a_battery_power_sensor_plans_as_before():
    h, cfg = dom(140), config()
    inv = {k: v for k, v in cfg.entities.inverter.items() if k != "moc_baterii"}
    r, s, _ = h.run(NOW, replace(cfg, entities=replace(cfg.entities, inverter=inv)))
    assert r.own_w is None and s["falownik_teraz"]["plan"]["wlasne_w"] is None and r.played


def test_end_value_counts_the_inverter_as_a_bit_more_house_use():
    """Bez zużycia falownika wycena baterii ma być dokładnie taka jak przedtem, a z nim taka, jakby dom brał o tyle więcej."""
    def sl(extra):
        return [Slot(datetime(2026, 12, 14, 9) + i * timedelta(minutes=30), .6 if 6 <= i < 12 else 0.0, .2 + extra, 17.8 if 32 <= i % 48 < 46 else 37.3, 10.3) for i in range(48)]
    a, b, c = planner.end_worth(site(140), sl(0)), planner.end_worth(site(), sl(.07)), planner.end_worth(site(), sl(0))
    for kwh in (1, 2, 4, 6, 8, 10):
        assert a(kwh) == pytest.approx(b(kwh))
    assert a(6) > c(6)


def test_a_value_from_three_evenings_in_0_39_3_waits_for_five():
    days = {"2026-12-30": {"wlasne_w": 140.0}}
    own = lambda: LV._with_measured_rt(config(), NS(days_copy=lambda: days)).battery_own_w      # noqa: E731
    assert own() is None
    days["2026-12-31"] = {"wlasne_w": 0.0, "wlasne_n": 5}
    assert own() == 0.0                                                    # zmierzone zero to też wynik
