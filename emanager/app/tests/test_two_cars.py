"""Dwa auta: jeden bezpiecznik, jedno słońce, jedna bateria domu – i każde auto ma swój plan i swój przycisk."""
from datetime import datetime, time, timedelta
from types import SimpleNamespace as NS

import pytest

from domplan.ha import ev as EV
from domplan.ha import rozdzielacz as RZ
from domplan.ha.live import run_once
from domplan.ha import snapshot as SN
from domplan.ha.store import Store
from house import House, check_screens, config, typical_days
from datetime import timezone

D = datetime(2026, 6, 10)
M = timedelta(minutes=1)


class Dom:
    """Dwie ładowarki OCPP, licznik, bateria i słońce; auto bierze tyle, na ile pozwala ładowarka."""

    def __init__(self, fuse=60, slonce=False, base=600.0, pv=0.0, soc=(None, None), window=(1, 8), cars=("a", "b"), **p):
        self.v = {"number.d": 50.0, **{f"number.{c}_maximum_current": 0.0 for c in cars}}
        self.cars, self.base, self.pv, self.log, self.plug = cars, base, pv, [], set(cars)
        self.dev = [{"id": c, "kategoria": "ev", "marka": "ocpp", "nazwa": "Auto " + c, "encje": {"limit_pradu": f"number.{c}_maximum_current", "stan": "sensor.s" + c, "moc": "sensor.w" + c},
                     "parametry": {"slonce": slonce, **p}} for c in cars]
        self.s = Store(None)
        self.ctl = {"tryb": "sterowanie", "urzadzenia": {"ev": True, "falownik": True}, "nadwyzka": {"tryb": "sterowanie"}}
        self.s.control_copy = lambda: dict(self.ctl)
        self.cfg = NS(entities=NS(soc="sensor.soc", inverter={"max_prad_rozladowania": "number.d"}), cheap_window=(time(window[0]), time(window[1])), main_fuse_a=fuse, battery_min_pct=10)

    def w(self, c):
        a = self.v[f"number.{c}_maximum_current"]
        return a * 230 if a >= 6 and c in self.plug else 0.0

    def state(self, e):
        return {"state": str(self.v[e])}

    def set_number(self, e, v, confirmed=False):
        assert confirmed
        self.log.append((e, float(v)))
        self.v[e] = float(v)

    def states(self):
        st = {e: {"state": str(v), "attributes": {"max": 32}} for e, v in self.v.items()}
        for c in self.cars:
            st["sensor.s" + c] = {"state": "Charging" if c in self.plug else "Available"}
            st["sensor.w" + c] = {"state": str(self.w(c)), "attributes": {"unit_of_measurement": "W"}}
        return st

    def bat(self):
        return -min(self.v["number.d"] * 50, max(0.0, self.base + sum(self.w(c) for c in self.cars) - self.pv))

    def grid(self, t=None):
        b = 0 if t and self.cfg.cheap_window[0] <= t.time() < self.cfg.cheap_window[1] else self.bat()
        return self.base + sum(self.w(c) for c in self.cars) - self.pv + b

    def krok(self, t, share=False):
        f = {"pv": self.pv, "dom": self.base + sum(self.w(c) for c in self.cars), "siec": self.grid(t), "bateria": self.grid(t) - self.grid() + self.bat() if False else 0, "siec_znana": True,
             "bateria_znana": True, "dom_znany": True, "urzadzenia": [{"id": c, "kategoria": "ev", "w": self.w(c)} for c in self.cars]}
        z = RZ.krok(self.s, self.cfg, self.dev, self.states(), f, self.s.snapshot(), t)["przydzial"] if share else None
        return EV.step(self, self.s, self.cfg, self.dev, self.states(), f, t, None, przydzial=z)


@pytest.mark.parametrize("fuse", [40, 60, 80, 100])
def test_together_never_over_the_fuse(fuse):
    h, peak = Dom(fuse=fuse), 0
    for k in range(60):
        h.base = 600 if k % 13 < 9 else 5000                                       # czajnik i piekarnik
        t = D.replace(hour=2) + k * M
        h.krok(t)
        peak = max(peak, h.grid(t))
        assert h.grid(t) <= fuse * 230, (k, h.v)
    assert peak > fuse * 230 * .6 and all(h.w(c) > 0 for c in ("a", "b")[:1])


def test_the_sun_is_not_given_out_twice():
    h = Dom(slonce=True, pv=4800, base=400)
    for k in range(40):
        t = D.replace(hour=12) + k * M
        h.krok(t)
        assert sum(h.w(c) for c in "ab") <= h.pv - h.base + 1, (k, h.v)
    assert h.w("a") > 3000 and h.w("b") == 0
    h.plug.discard("a")                                                               # pierwsze odjechało – słońce bierze drugie
    for k in range(40, 60):
        h.krok(D.replace(hour=12) + k * M)
    assert h.w("b") > 3000


def test_battery_is_held_until_both_cars_finish():
    h = Dom()
    t = D.replace(hour=14)
    h.krok(t)
    EV.charge_now(h.s, True, t)
    EV.charge_now(h.s, True, t, "b")
    for k in range(1, 5):
        h.krok(t + k * M)
    assert h.w("a") and h.w("b") and h.v["number.d"] == 0 and sum(e == "number.d" for e, _ in h.log) == 1
    EV.charge_now(h.s, False, t + 5 * M)
    for k in range(5, 8):
        h.krok(t + k * M)
    assert not h.w("a") and h.w("b") and h.v["number.d"] == 0                                # b nadal ładuje, bateria stoi
    EV.charge_now(h.s, False, t + 9 * M, "b")
    for k in range(9, 12):
        h.krok(t + k * M)
    assert not h.w("b") and h.v["number.d"] == 50 and sum(e == "number.d" for e, _ in h.log) == 2
    assert not h.s.ev_copy().get("trzyma")


def test_state_follows_its_own_charger_when_one_is_removed():
    h = Dom()
    t = D.replace(hour=14)
    h.krok(t)
    EV.charge_now(h.s, True, t, "b")
    h.krok(t + M)
    do = h.s.ev_copy()["auta"]["b"]["teraz_do"]
    h.dev = h.dev[1:]
    h.krok(t + 2 * M)
    e = h.s.ev_copy()
    assert e["dev"] == "b" and e["teraz_do"] == do and not e["auta"] and e["stan"] == "teraz"


def test_one_car_works_as_before():
    h = Dom(cars=("a",))
    h.krok(D.replace(hour=2))
    assert h.v["number.a_maximum_current"] == 32 and "auta" not in h.s.ev_copy()


def test_each_car_has_its_plan_and_they_share_the_fuse():
    now = datetime(2026, 12, 20, 20, 0, tzinfo=timezone.utc)
    h = House(typical_days(now), lambda *_: [2 / 9 if 20 <= i < 29 else 0 for i in range(48)])
    real, extra = h.states, {}
    for c in "ab":
        extra |= {"sensor.s" + c: {"entity_id": "sensor.s" + c, "state": "Charging", "attributes": {}}, f"number.{c}_maximum_current": {"entity_id": c, "state": "0", "attributes": {"max": 32}},
                  "sensor.w" + c: {"entity_id": c, "state": "0", "attributes": {"unit_of_measurement": "W"}}}
    h.states = lambda: {**real(), **extra}
    h.now, h.out = now, {}
    cfg = config(inverter_brand="solis", main_fuse_a=63)
    dev = Dom(cel_kwh=25).dev
    r = run_once(cfg, h, now, publish=True, devices=dev, car={"ev": {}, "control": {"tryb": "sterowanie", "urzadzenia": {"falownik": True, "ev": True}}})
    s = SN.build(r, cfg, Store(None), 1.0)
    a, b = r.auto_plan, r.auto_plany["b"]
    assert sum(g["kwh"] for g in a["godziny"]) == pytest.approx(25, abs=.3) and sum(g["kwh"] for g in b["godziny"]) == pytest.approx(25, abs=.3)
    kw = {k: 2 * (a["sloty"].get(k, (0,))[0] + b["sloty"].get(k, (0,))[0]) for k in {**a["sloty"], **b["sloty"]}}
    imp = {p.slot.start.strftime("%Y-%m-%dT%H:%M"): 2 * p.import_kwh for p in r.played}
    assert max(kw[k] + imp[k] for k in kw) <= 63 * .23 * .9 + .05
    assert s["auto_plany"]["b"]["nazwa"] == "Auto b" and sum(p.get("auto") or 0 for p in s["plan"]) == pytest.approx(50, abs=.5) and not check_screens(r, s, h.out)
