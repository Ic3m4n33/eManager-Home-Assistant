"""Plan odporny na pomyłki prognozy (odporny.py): kiedy działa, kiedy ustępuje i czy naprawdę liczy się z gorszym dniem."""
from dataclasses import replace
from datetime import datetime, time, timedelta

import numpy as np
import pytest

from domplan.brain import Brain
from domplan.ha import okna as OK
from domplan.ha import pamiec as PA
from domplan.model import BatterySpec, BatteryState, HotWaterSpec, Requirement, SiteSpec, Slot
from domplan.odporny import plan_odporny
from domplan.planner import plan

T0, H, C = datetime(2026, 12, 15), timedelta(minutes=30), BatteryState.CHARGE
SITE = SiteSpec(battery=BatterySpec(capacity_kwh=9.6, max_charge_w=3000, max_discharge_w=3000))


def cosy(t):
    return 14.0 if t.hour in (4, 5, 6, 13, 14, 15, 22, 23) else 43.0 if t.hour in (16, 17, 18) else 28.0


def dzien(dom=0.35, slonce=0.0, cena=cosy, n=96):
    return [Slot(T0 + i * H, slonce if 9 <= (T0 + i * H).hour < 15 else 0.0, dom, cena(T0 + i * H), 10.0) for i in range(n)]


def swiaty(sl, *razy):
    return [[replace(s, load_kwh=s.load_kwh * r) for s in sl] for r in razy]


def test_keeps_a_reserve_only_when_the_forecast_can_be_wrong():
    """Do 13:00 typowemu domowi wystarczy mało, ale w co trzeciej przyszłości zużycie jest dwa razy większe."""
    sl, cfg = dzien(), OK.plan_cfg(True)
    rano = lambda p: next(x.soc_end_kwh for x in p if x.slot.start == T0 + 13 * H)      # noqa: E731 – 7:00, koniec taniej pory
    pewny, odporny = plan_odporny(SITE, sl, swiaty(sl, 1, 1, 1), 3.0, cfg), plan_odporny(SITE, sl, swiaty(sl, 1, 1, 2, 2), 3.0, cfg)
    assert rano(odporny) > rano(pewny) + 0.5
    # przy pewnej prognozie nie jest droższy niż zwykły planer (do dokładności siatki)
    zwykly = plan(SITE, sl, 3.0, cfg)
    koszt = lambda p: sum(x.cost_p for x in p) - 14 * p[-1].soc_end_kwh / .95      # noqa: E731
    assert koszt(pewny) < koszt(zwykly) + 6


@pytest.mark.parametrize("pojemnosc", [2.0, 9.6, 30.0])
def test_plan_can_be_carried_out(pojemnosc):
    site = SiteSpec(battery=BatterySpec(capacity_kwh=pojemnosc, max_charge_w=3000, max_discharge_w=3000, taper=((90, 1000),)))
    sl = dzien(slonce=0.8)
    p = plan_odporny(site, sl, swiaty(sl, .7, 1.4), pojemnosc * .3, OK.plan_cfg(True))
    b = site.battery
    assert len(p) == len(sl) and any(x.state is C for x in p)
    for x, y in zip(p, p[1:]):
        assert abs(x.soc_end_kwh - y.soc_start_kwh) < 1e-9 and b.min_kwh - 1e-6 <= x.soc_end_kwh <= pojemnosc + 1e-6
        assert x.soc_end_kwh - x.soc_start_kwh <= b.charge_gain(x.soc_start_kwh, 3000, .5) + 1e-6
        if x.state is C and y.state is C and y.soc_end_kwh > y.soc_start_kwh + .05:      # ładuje pełną mocą, niepełna tylko na końcu
            assert x.soc_end_kwh - x.soc_start_kwh > b.charge_gain(x.soc_start_kwh, 3000, .5) * .9
    assert not any(x.state is C and x.slot.import_p > 40 for x in p)


def test_zero_prices_no_battery_and_dead_forecast():
    assert plan_odporny(replace(SITE, battery=BatterySpec(capacity_kwh=0.1)), dzien(), [], 0.0, OK.plan_cfg(True)) == []
    assert plan_odporny(SITE, [], [], 5.0, OK.plan_cfg(True)) == []
    sl = dzien(dom=0.0, cena=lambda t: 0.0)
    assert all(np.isfinite(x.cost_p) for x in plan_odporny(SITE, sl, swiaty(sl, 1), 99.0, OK.plan_cfg(True)))


def mozg(**kw):
    b = Brain(SITE, OK.plan_cfg(True, **kw), HotWaterSpec(daily_need_kwh=0.0))
    b.moving = b.odporny = True
    return b


def wybor(b, sl):
    lo, hi = [s.load_kwh * .6 for s in sl], [s.load_kwh * 1.6 for s in sl]
    return b.decide(sl, lo, hi, .25, 3.0, BatteryState.NORMAL, lambda s: False)


def test_brain_uses_it_and_steps_aside_for_wishes_and_selling():
    sl = dzien()
    d = wybor(mozg(), sl)
    assert d.chosen.key == "plan_robust" and d.evaluations[0].key == "plan_robust"
    zyczenie = Requirement(od=T0 + 30 * H, do=T0 + 36 * H, kwh=9.0, penalty_p=50.0)
    assert wybor(mozg(requirements=(zyczenie,)), sl).chosen.key != "plan_robust"
    assert wybor(mozg(export_allowed=lambda s: s.start.hour == 17), sl).chosen.key != "plan_robust"
    b = mozg()
    b.ensemble_n = 0                                       # bez przyszłości do porównania zostaje zwykły plan
    assert wybor(b, sl).chosen.key != "plan_robust"


def test_only_when_writes_need_no_saving():
    cfg = lambda m: type("C", (), {"inverter_brand": m})()      # noqa: E731
    w = lambda x, n: {"pamiec": {"wybor": x, "limit": n}}      # noqa: E731
    assert PA.czesto(cfg("deye_solarman"), None) and PA.czesto(cfg("solis_modbus"), w("wiecej", 20))
    assert not PA.czesto(cfg("solis_modbus"), w("wiecej", 12)) and not PA.czesto(cfg("solis_modbus"), w("chron", 20)) and PA.czesto(cfg("nieznany"), None)      # domyślnie 20 zapisów


@pytest.mark.parametrize("lang", ["pl", "en"])
def test_reason_is_explained(lang):
    from domplan.i18n import reason_text
    t = reason_text("robust", {"name": "plan_expected", "saving": 4}, lang)
    assert "4 p" in t and "plan_" not in t


def test_battery_waits_at_its_target_only_where_the_inverter_can():
    """Tania pora kończy się przed bardzo drogą: postój na celu wolno planować tylko, gdy falownik go wykona, i widzi go sterownik."""
    from domplan.ha.sterowniki import charge_block, stoi_na_celu
    sl = dzien(dom=0.6, cena=lambda t: 25.0 if t.hour < 16 else 60.0 if t.hour < 22 else 26.0)
    site = replace(SITE, battery=BatterySpec(capacity_kwh=6.0, max_charge_w=3000, max_discharge_w=3000))
    a, b = (plan_odporny(site, sl, swiaty(sl, .8, 1.2), 4.0, OK.plan_cfg(True), stanie=x) for x in (False, True))
    stoi = lambda p: [x for x in p if x.state is C and x.soc_end_kwh - x.soc_start_kwh < 1e-6 and x.soc_end_kwh < 5.8]      # noqa: E731
    assert not stoi(a)
    assert sum(x.cost_p for x in b) <= sum(x.cost_p for x in a) + 3
    rows = [{"t": x.slot.start.isoformat(), "stan": x.state.value, "import": x.import_kwh, "bateria": 100 * x.soc_end_kwh / 6} for x in b]
    blok = charge_block(rows, T0)
    assert blok and blok["cel"] <= 100
    assert stoi_na_celu(None, "givenergy_givtcp", [], {}) and not stoi_na_celu(None, "solis_modbus", [], {}) and not stoi_na_celu(None, "deye_solarman", [], {})
