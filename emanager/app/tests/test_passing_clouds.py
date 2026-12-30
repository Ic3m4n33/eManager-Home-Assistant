"""30.12.2026: chmury i kuchenka, grzałka brała z baterii i stanęła (słusznie), ale powiadomienie myliło, a po chmurze słońce szło do sieci."""
import random

import pytest

from domplan.brain import Brain
from domplan.ha import eddi as ED
from domplan.i18n import reason_text
from test_solar_surplus import DEV, Rig, flow

HOB = {"id": "ob", "kategoria": "obwody", "parametry": {"lista": [{"encja": "sensor.vue_all", "nazwa": "Całość", "rodzaj": "inne", "nad": None},
                                                                {"encja": "sensor.vue_hob", "nazwa": "Kuchenka", "rodzaj": "plyta", "nad": "sensor.vue_all"}]}}


def cloudy_day(seed, monkeypatch, back=None):
    """Pięć godzin: słońce 2,5 kW, co 20–45 min chmura na 3–8 min, czasem kuchenka. Zwraca (Wh do sieci, przełączenia, Wh z baterii do wody)."""
    if back is not None:
        monkeypatch.setattr(ED, "BACK_W", back)
    R, r = random.Random(seed), Rig("Normal", gate=True)
    lost = drawn = n = 0
    cloud, hob, t = 0, 0, R.randint(20, 45)
    for _ in range(300):
        t -= 1
        if t <= 0:
            cloud, hob, t = R.randint(3, 8), R.choice([0, 0, 15]), R.randint(20, 45)
        pv, base = (450 if cloud > 0 else 2500), 400 + (2000 if hob > 0 else 0)
        cloud, hob = cloud - 1, hob - 1
        heat = max(1300 if cloud > 0 else 0, min(2300, pv - base)) if r.cur == "Normal" else 0         # Eddi puszcza powoli, brak pokrywa bateria
        bat = -max(0, base + heat - pv)
        was = r.cur
        r.run(flow(pv, base + heat, bat, heater=heat), 1)
        n += r.cur != was
        lost += max(0, pv - base - heat) / 60
        drawn += min(heat, -bat) / 60
    return lost, n, drawn


def test_heater_comes_back_soon_after_a_cloud(monkeypatch):
    new = [cloudy_day(s, monkeypatch) for s in range(12)]
    old = [cloudy_day(s, monkeypatch, back=1e9) for s in range(12)]
    avg = lambda rows, i: sum(r[i] for r in rows) / len(rows)                                             # noqa: E731
    print("do sieci Wh", avg(old, 0), "→", avg(new, 0), "przełączeń", avg(old, 1), "→", avg(new, 1), "z baterii Wh", avg(old, 2), "→", avg(new, 2))
    assert avg(new, 0) < .75 * avg(old, 0) and max(r[1] for r in new) <= 20 and avg(new, 2) < avg(old, 2) + 150


def test_message_says_why_in_numbers(monkeypatch):
    r = Rig("Normal")
    r.run(flow(2500, 2500, 0, heater=2000), 5)
    monkeypatch.setattr("test_solar_surplus.DEV", [*DEV, HOB])
    st = {"sensor.vue_all": {"state": "2.6", "attributes": {"unit_of_measurement": "kW"}}, "sensor.vue_hob": {"state": "2100", "attributes": {"unit_of_measurement": "W"}}}
    monkeypatch.setattr(Rig, "states", property(lambda s, old=Rig.states: old.fget(s) | st))
    r.run(flow(500, 4100, -3600, heater=1500), 5)
    assert r.cur == "Stopped" and len(r.notes) == 1
    assert "2,6 kW" in r.notes[0] and "Kuchenka, 2,1 kW" in r.notes[0] and "bateria" in r.notes[0] and "Włączę ją znowu" in r.notes[0], r.notes


@pytest.mark.parametrize("lang", ["pl", "en"])
def test_log_does_not_say_the_writes_eat_what_they_leave(lang):
    t = reason_text("not_worth_switch", {"name": "plan_cautious", "saving": 16, "writes": 8, "left": 8, "need": 10}, lang)
    assert "16 p" in t and "10 p" in t and "całą" not in t and "whole" not in t and Brain.SWITCH_COST_P == 10
