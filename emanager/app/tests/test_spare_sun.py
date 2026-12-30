"""Dzień jak u Pawła 30.12.2026: panele dały dużo więcej, niż mówiła prognoza, bateria była pełna, woda doszła do 59 °C i słońce poszło do sieci."""
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import pytest

from domplan.ha import nadmiar as ND
from domplan.ha import woda as WO
from domplan.ha.notify import due
from domplan.ha.store import Store
from domplan.model import BatteryState as B, HotWaterSpec, Slot
from domplan.planner import SlotPlan, plan_hot_water

D0 = datetime(2026, 12, 30, 1)
DEV = {"encje": {"temperatura": "sensor.woda"}}
T = lambda c: {"sensor.woda": {"state": str(c)}}                                          # noqa: E731


def plan(start=D0, n=94, sun=lambda t: 1.0 if 10 <= t.hour < 14 else 0.0, state=B.NORMAL, export=10.32):
    out = []
    for i in range(n):
        t = start + i * timedelta(minutes=30)
        s = sun(t)
        out.append(SlotPlan(Slot(t, s + .2, .2, 37.0, export), state, 20.0, 20.0, 0.0, s, 0.0, -s * export))
    return out


def test_a_hot_tank_takes_no_more_sun_than_it_has_room_for():
    assert WO.zmiesci(DEV, T(59), {"limit_c": 60, "kwh_c": .127}, D0.replace(hour=13)) == pytest.approx(.13, abs=.01)
    cold = WO.zmiesci(DEV, T(37), {"limit_c": 60, "kwh_c": .127}, D0.replace(hour=11))
    assert 2.8 < cold < 3.2                                                              # tego dnia weszło 2,8 kWh
    assert WO.zmiesci(DEV, T(70), {"limit_c": 60}, D0.replace(hour=13)) == 0
    assert WO.zmiesci(DEV, {}, {}, D0) is None and WO.zmiesci({"encje": {}}, T(50), {}, D0) is None


def cost(room, sun_kwh, oil=1.3):
    p = plan(sun=lambda t: sun_kwh / 8 if 10 <= t.hour < 14 and t.day == 30 else 0.0, n=48)
    plan_hot_water(p, HotWaterSpec(room_kwh=room, from_grid=False, oil_price_per_litre=oil))
    return sum(x.cost_p + x.oil_cost_p for x in p)


def test_the_night_plan_values_surplus_only_as_far_as_the_tank_can_take_it():
    """Woda jest warta więcej niż eksport tylko do pełna: dalsze kWh to już cena eksportu, więc miejsce w baterii jest warte więcej."""
    oil_p = HotWaterSpec(oil_price_per_litre=1.3).oil_pence_per_kwh_heat
    assert cost(1.0, 1.0) - cost(1.0, 0.0) == pytest.approx(-oil_p, abs=.01)
    assert cost(1.0, 4.0) - cost(1.0, 3.0) == pytest.approx(-10.32, abs=.01)
    assert cost(4.0, 4.0) - cost(4.0, 3.0) == pytest.approx(-oil_p, abs=.01)
    assert cost(4.0, 1.0, oil=.6) - cost(4.0, 0.0, oil=.6) == pytest.approx(-10.32, abs=.01)      # tani olej: lepiej sprzedać


def test_learns_how_much_heat_a_degree_takes_and_where_the_heater_stops():
    s, mem = Store(None), {}
    for i in range(66):
        WO.ucz(s, mem, 37 + 22 * i / 65, 2550, True, 100)
    for _ in range(3):
        WO.ucz(s, mem, 59, 0, True, 2300)
    e = s.eddi_copy()
    assert e["kwh_c"] == pytest.approx(.127, abs=.005) and e["limit_c"] == 59
    for i in range(20):                                                                  # chmura w połowie: to nie jest pełny zbiornik
        WO.ucz(s, mem, 40 + i * .5, 2500, True, 0)
    for _ in range(3):
        WO.ucz(s, mem, 50, 0, True, 0)
    assert s.eddi_copy()["limit_c"] == 59


def test_warns_ahead_of_the_sun_that_will_go_to_the_grid():
    now = D0.replace(hour=8)
    r = ND.policz(plan(now), 2.8, None, now)
    assert r["kwh"] == 5.2 and not r["jutro"] and r["od"][11:] == "11:00" and r["do"][11:] == "14:00"
    assert ND.policz(plan(now), 7.5, None, now) is None                                  # woda weźmie prawie wszystko
    assert ND.policz(plan(now, state=B.EXPORT), 0, None, now) is None                    # sprzedaż z baterii to nie strata
    assert ND.policz(plan(D0.replace(hour=19)), 0, None, D0.replace(hour=19))["jutro"]
    car = {"godziny": [{"od": f"2026-12-30T{h}:{m}", "kwh": 1.0, "skad": "slonce"} for h in range(10, 14) for m in ("00", "30")]}
    assert ND.policz(plan(now), 0, car, now) is None


def flow(w, batt=0):
    return {"pv": 2600, "siec": -w, "bateria": batt, "siec_znana": True, "bateria_znana": True}


def test_live_hint_comes_after_ten_minutes_and_does_not_flicker():
    s, t = NS(), D0.replace(hour=12, minute=43)
    seen = [ND.na_zywo(s, flow(2300 if i % 5 else 900), 100, False, t + i * timedelta(minutes=1)) for i in range(20)]
    assert seen[4] is None and all(seen[8:])
    assert ND.na_zywo(s, flow(0), 100, False, t + timedelta(minutes=20)) is not None     # jeden czajnik nic nie zmienia
    assert ND.na_zywo(s, flow(2300), 80, False, t + timedelta(minutes=21)) is None        # bateria znów ma miejsce
    s = NS()
    assert not any(ND.na_zywo(s, flow(2300, -2300), 100, False, t + i * timedelta(minutes=1)) for i in range(20))      # to prąd z baterii
    s = NS()
    assert not any(ND.na_zywo(s, flow(2300), 100, True, t + i * timedelta(minutes=1)) for i in range(20))


def test_one_notification_a_day_in_the_chosen_language():
    now, snap = D0.replace(hour=9), {"nadmiar": {"od": "2026-12-30T11:00", "do": "2026-12-30T14:00", "kwh": 3.2, "jutro": False}}
    say = lambda sent, **k: [x for x in due({"uslugi": ["notify.x"], **k.pop("s", {})}, sent, now, snap, None, None, "pl", **k) if x[0] == "nadmiar"]      # noqa: E731
    first = say({})
    assert "3,2 kWh" in first[0][2] and "11:00 a 14:00" in first[0][2]
    assert "2,3 kW" in say({}, zywo={"w": 2300})[0][2]
    assert "going to the grid" in say({}, zywo={"w": 2300}, s={"jezyk": "en"})[0][2]
    assert not say({"nadmiar": first[0][3]}, zywo={"w": 2300}) and not say({}, s={"nadmiar": False})
