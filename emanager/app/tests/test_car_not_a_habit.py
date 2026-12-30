"""Dawne ładowanie auta i grzanie wody nie są zwyczajem domu; woda liczy się w planie tylko tam, gdzie jest grzałka."""
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from house import H, House, config, typical_days

from domplan.ha import data as D
from domplan.ha.live import run_once

NOW = datetime(2026, 6, 10, 22, 1, tzinfo=timezone.utc)
CAR = {"id": "a", "kategoria": "ev", "encje": {"moc": "sensor.car"}}
EDDI = {"id": "e", "kategoria": "ciepla_woda", "encje": {"moc": "sensor.car", "tryb_pracy": "select.e"}}


class CarHouse(House):
    """Auto ładowane wczoraj w południe: 7 kW przez 3 godziny (21 kWh)."""

    def __init__(self, inside=True):
        days = typical_days(NOW + timedelta(days=1), sun=22.0, use=12.0)
        self.car = {t for t in days if t.date() == (NOW - timedelta(days=1)).date() and 11 <= t.hour < 14}
        super().__init__({t: (u + (3.5 if inside and t in self.car else 0), s) for t, (u, s) in days.items()}, lambda n, d: [22 / 9 if 20 <= i < 29 else 0.0 for i in range(48)])
        for t, v in self.rows:
            v["sensor.car"] = 7000 if t.replace(tzinfo=None, minute=t.minute // 30 * 30) in self.car else 0

    def states(self):
        import house as HS
        HS.UNITS["sensor.car"] = "W"
        return super().states()


def forecast(h, devices):
    h.now = NOW
    r = run_once(config(), h, NOW, publish=False, devices=devices)
    return r.load_today_kwh, r


def test_one_day_of_car_charging_does_not_change_the_forecast():
    plain = House(typical_days(NOW + timedelta(days=1), sun=22.0, use=12.0), lambda n, d: [22 / 9 if 20 <= i < 29 else 0.0 for i in range(48)])
    want = forecast(plain, [])[0]
    before, fixed = forecast(CarHouse(), [])[0], forecast(CarHouse(), [CAR])[0]
    assert before > want + 1 and fixed == pytest.approx(want, abs=0.2)
    assert forecast(CarHouse(inside=False), [CAR])[0] == pytest.approx(want, abs=0.2)      # czujnik bez ładowarki: nic nie odejmujemy


def test_what_the_meter_covers_is_read_from_the_data():
    R = np.random.default_rng(1)
    load = .3 + .1 * R.random(48 * 8)
    car = np.zeros(48 * 8)
    car[100:106] = 3.5
    assert np.allclose(D.without_devices(load + car, [car]), load)
    assert np.allclose(D.without_devices(load, [car]), load)
    gap = load + car
    gap[102] = np.nan
    assert np.isnan(D.without_devices(gap, [car])[102])
    assert np.allclose(D.without_devices(load, []), load) and np.allclose(D.without_devices(load, [np.full(48 * 8, np.nan)]), load)


def test_hot_water_is_costed_only_where_there_is_a_heater():
    r = forecast(CarHouse(), [])[1]
    assert r.heat_plan == {} and all(p.oil_cost_p == 0 for p in r.decision.chosen.plan)
    r = forecast(CarHouse(), [EDDI])[1]
    assert r.heat_plan.get("solar", 0) > 0
    for p in r.decision.chosen.plan:                               # eManager nie włącza grzałki na sieć – plan też nie
        assert p.import_kwh <= max(0, p.slot.load_kwh - p.slot.pv_kwh) + 2.5
