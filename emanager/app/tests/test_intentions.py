"""Zamiary domowników w planie: wyjazd, bateria na godzinę, zmywarka i pralka – razem z całym domem i wszystkimi ekranami."""
from datetime import date, datetime, time, timedelta, timezone

import numpy as np
import pytest

from domplan.brain import Brain, Candidate
from domplan.ha import notify as NT
from domplan.ha import zamiary as ZM
from domplan.ha.live import run_once
from domplan.ha import snapshot as SN
from domplan.ha.store import Store
from domplan.model import BatterySpec, BatteryState, HotWaterSpec, Requirement, SiteSpec, Slot
from domplan.planner import PlannerConfig, plan
from house import CAP, House, check_screens, config, typical_days

H = timedelta(minutes=30)
NOW = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
N = NOW.replace(tzinfo=None)
CTRL = {"control": {"tryb": "sterowanie", "urzadzenia": {"falownik": True}}, "ev": {}}


def run(zam=None, now=NOW, car=None, sun=2.0, days=None, brand=None, prev=None, **kw):
    h = House(days or typical_days(now, sun=sun), lambda *_: [sun / 9 if 20 <= i < 29 else 0 for i in range(48)])
    h.now, h.out = now, {}
    cfg = config(**({"inverter_brand": brand} if brand else {}))
    r = run_once(cfg, h, now, publish=True, car=car, intents=zam, previous=prev, **kw)
    return r, SN.build(r, cfg, Store(None), 1.0), h.out


# ---- model ----------------------------------------------------------------------------------------------------------
def slots(n=96, cheap=range(0, 7), load=0.4):
    d = datetime(2026, 12, 1)
    return [Slot(d + i * H, 0.0, load, 10.0 if (d + i * H).hour in cheap else 30.0, 5.0) for i in range(n)]


def site():
    return SiteSpec(battery=BatterySpec(capacity_kwh=10, reserve_pct=10, max_charge_w=3000, charge_eff=.95, discharge_eff=.95), grid_charge_w=3000)


def test_wish_is_met_at_the_lowest_cost():
    t = datetime(2026, 12, 1, 17)
    cfg = PlannerConfig(export_allowed=lambda s: False, requirements=(Requirement(t, t, 10.0, 90.0),))
    p = plan(site(), slots(), 5.0, cfg)
    assert next(x for x in p if x.slot.start == t).soc_start_kwh >= 9.85
    free = plan(site(), slots(), 5.0, PlannerConfig(export_allowed=lambda s: False))
    assert next(x for x in free if x.slot.start == t).soc_start_kwh < 8                          # bez życzenia by się nie naładowała
    dear = sum(x.import_kwh for x in p if x.state is BatteryState.CHARGE and x.slot.start.hour >= 7 and x.slot.start < t)
    assert dear < 11                                                                              # noc wykorzystana, w dzień tylko uzupełnienie


def test_reserve_stands_and_the_house_uses_the_grid():
    a, z = datetime(2026, 12, 1, 9), datetime(2026, 12, 1, 20)
    cfg = PlannerConfig(export_allowed=lambda s: False, hold_allowed=lambda s: False, full_power=True, requirements=(Requirement(a, z, 10.0, 90.0),))
    p = plan(site(), slots(), 9.0, cfg)
    b = Brain(site(), cfg, HotWaterSpec())
    q, _ = b.follow(Candidate("x", p), slots(), 9.0)
    for x in (p, q):
        assert min(y.soc_start_kwh for y in x if a <= y.slot.start <= z) >= 9.8
    assert all(y.state is BatteryState.CHARGE and y.reserve for y in q if a <= y.slot.start < z)
    assert b.short(q) < 1


def test_penalty_never_reaches_the_costs():
    t = datetime(2026, 12, 1, 2)
    b = Brain(site(), PlannerConfig(export_allowed=lambda s: False, requirements=(Requirement(t, t, 10.0, 90.0),)), HotWaterSpec(daily_need_kwh=0))
    s = slots()
    d = b.decide(s, [x.load_kwh * .8 for x in s], [x.load_kwh * 1.2 for x in s], .2, 1.0, BatteryState.NORMAL, lambda x: False)
    assert all(e.expected < 1300 for e in d.evaluations) and max(e.short_p for e in d.evaluations) > 50


# ---- bateria na godzinę, cały dom -------------------------------------------------------------------------------------
@pytest.mark.parametrize("brand", ["solis", None])
def test_battery_full_by_five(brand):
    zam = ZM.zmien({}, {"co": "pelna", "o": "17:00", "proc": 100}, N)
    r, s, out = run(zam, car=CTRL, brand=brand)
    p = s["zamiary"]["pelna"]
    assert p["na"] == "2026-12-20T17:00" and p["bedzie_proc"] >= 98 and p["koszt_p"] > 0
    assert check_screens(r, s, out) == []
    base, _, _ = run(car=CTRL, brand=brand)
    assert next(x for x in base.played if x.slot.start.hour == 17).soc_start_kwh < .8 * CAP
    if brand:                                                                                    # falownik z jednym oknem: przestawia je sterownik co minutę
        assert r.okna_toczone and not base.okna_toczone
    assert "wish" in s["decyzja"]["powody_klucze"]


def test_impossible_wish_says_so_and_does_not_panic():
    zam = ZM.zmien({}, {"co": "pelna", "o": "21:00", "proc": 100}, N)
    r, s, out = run(zam, NOW + timedelta(hours=9), car=CTRL, brand="solis")
    assert 20 < s["zamiary"]["pelna"]["bedzie_proc"] < 95 and check_screens(r, s, out) == []
    assert ZM.sprzatnij(zam, N + timedelta(hours=11))["pelna"] is None                             # jednorazowe życzenie znika po godzinie
    day = ZM.zmien({}, {"co": "pelna", "o": "11:00", "proc": 90, "codziennie": True}, N)
    assert ZM.sprzatnij(day, N + timedelta(days=5))["pelna"]["proc"] == 90


def test_wish_inside_the_cheap_window_leaves_the_window_alone():
    zam = ZM.zmien({}, {"co": "pelna", "o": "08:00", "proc": 100, "codziennie": True}, N)
    r, _, _ = run(zam, car=CTRL, brand="solis")
    assert not r.okna_toczone


# ---- wyjazd ---------------------------------------------------------------------------------------------------------
def test_away_uses_less_and_charges_less():
    zam = ZM.zmien({}, {"co": "wyjazd", "od": "2026-12-20T12:00", "do": "2026-12-23T18:00"}, N)
    r, s, out = run(zam)
    base, b, _ = run()
    assert sum(p["zu"] for p in s["plan"]) < .75 * sum(p["zu"] for p in b["plan"])
    assert s["koszt_dzis"]["jutro_p"] < b["koszt_dzis"]["jutro_p"] - 50
    assert check_screens(r, s, out) == []


def test_days_away_do_not_teach_the_forecast():
    days = typical_days(NOW)
    zam = {"byly": [{"od": "2026-12-15T08:00", "do": "2026-12-18T20:00"}]}
    for t in days:
        if ZM.nieobecny(ZM.normal(zam), t):
            days[t] = (0.08, days[t][1])
    base, _, _ = run()
    bad, _, _ = run(days=days)
    good, _, _ = run(zam, days=days)
    use = lambda r: sum(p.slot.load_kwh for p in r.played)                                        # noqa: E731
    assert abs(use(good) / use(base) - 1) < .06 and use(bad) < use(good) - 1
    assert good.intents_state["byly"][0]["kwh"] == pytest.approx(0.08, abs=.01)                  # a następny wyjazd liczy się z tego


def test_no_hot_water_while_away_but_ready_on_return():
    s = ZM.normal({"wyjazd": {"od": "2026-12-20T12:00", "do": "2026-12-22T15:00"}})
    assert ZM.dni_bez_wody(s) == {date(2026, 12, 20), date(2026, 12, 21)}


def test_early_return_ends_the_trip_and_is_remembered():
    zam = ZM.zmien({}, {"co": "wyjazd", "od": "2026-12-20T08:00", "do": "2026-12-23T18:00"}, N)
    back = ZM.zmien(zam, {"co": "powrot"}, N + timedelta(hours=9))
    assert back["wyjazd"] is None and back["byly"][0]["do"] == "2026-12-20T19:00"
    plan_only = ZM.zmien(ZM.zmien({}, {"co": "wyjazd", "od": "2026-12-22T08:00", "do": "2026-12-23T18:00"}, N), {"co": "powrot"}, N)
    assert plan_only["byly"] == []


# ---- zmywarka i pralka ------------------------------------------------------------------------------------------------
def test_best_hour_is_really_the_cheapest_when_replayed():
    r, s, _ = run(sun=14.0)
    w = next(x for x in s["zamiary"]["sprzety"] if x["rodzaj"] == "zmywarka")
    assert w["koszt_p"] <= min(p for _, p in w["godziny"]) + 1 and w["koszt_p"] <= w["teraz_p"]
    assert all(7 <= datetime.fromisoformat(t).hour < 22 or t == w["godziny"][0][0] for t, _ in w["godziny"])
    night, _, _ = run({"sprzety": {"zmywarka": {"kwh": 1.0, "h": 2, "noc": True}}})
    v = next(x for x in night.intents["sprzety"] if x["rodzaj"] == "zmywarka")
    assert 1 <= datetime.fromisoformat(v["start"]).hour < 8                                       # z opóźnionym startem: tania taryfa


def test_planned_run_moves_the_use_and_does_not_add_it_twice():
    zam = ZM.zmien({"sprzety": {"pralka": {"kwh": 1.2, "h": 2}}}, {"co": "zaplanuj", "rodzaj": "pralka", "start": "2026-12-20T13:00"}, N)
    r, s, out = run(zam)
    base, b, _ = run()
    day = lambda x: sum(p["zu"] for p in x["plan"] if p["t"] < "2026-12-21")                       # noqa: E731
    at = lambda x: next(p["zu"] for p in x["plan"] if p["t"].endswith("20T13:00"))                 # noqa: E731
    assert at(s) > at(b) + .2 and abs(day(s) - day(b)) < .15
    assert check_screens(r, s, out) == []


def test_planned_hour_stays_unless_clearly_worse():
    s = slots()
    dear = {i: (0.0 if s[i].start.hour == 12 else 20.0) for i in range(96)}
    koszt = lambda dod: float(sum(v * dear[i] for i, v in enumerate(dod)))                       # noqa: E731
    zam = ZM.normal({"zlecenia": [{"rodzaj": "zmywarka", "start": "2026-12-01T15:00"}]})
    rows, new = ZM.podpowiedzi(zam, s, koszt, ["normal"] * 96, datetime(2026, 12, 1, 9))
    assert new["zlecenia"][0]["start"] == "2026-12-01T11:00" or rows[0]["plan"][11:13] in ("11", "12")
    rows, new = ZM.podpowiedzi(zam, s, koszt, ["normal"] * 96, datetime(2026, 12, 1, 14, 20))
    assert new["zlecenia"][0]["start"] == "2026-12-01T15:00"                                      # za późno na zmianę


def test_never_during_a_battery_sale():
    st = ["normal"] * 20 + ["export"] * 6 + ["normal"] * 70
    k = ZM.godziny(slots(), lambda d: float(d.sum()), [.5] * 4, True, st)
    assert all(not (t + 4 * H > slots()[20].start and t < slots()[26].start) for t, _ in k)


def test_measured_run_wins_over_typed_and_typed_over_default():
    s = ZM.normal({"sprzety": {"pralka": {"kwh": 1.5, "h": 1}}})
    assert ZM.profil(s, "pralka", lambda r: {"profil": [.6, .1], "pewny": True}) == ([.6, .1], "pomiar")
    assert ZM.profil(s, "pralka", lambda r: {"profil": [.6, .1], "pewny": False}) == ([.75, .75], "wpisane")
    assert ZM.profil(s, "zmywarka", lambda r: 1 / 0)[1] == "domyslne"


def test_phone_message_once_at_the_right_time():
    w = {"rodzaj": "zmywarka", "plan": "2026-12-20T13:00", "plan_p": 4.0, "teraz_p": 30.0, "noc": False}
    snap = {"zamiary": {"sprzety": [w]}}
    cfg = {"uslugi": ["notify.x"]}
    at = lambda h, m, sent={}: [x for x in NT.due(cfg, sent, datetime(2026, 12, 20, h, m), snap, None, None, "pl") if x[0] == "sprzet_zmywarka"]      # noqa: E731, B006
    assert at(12, 59) == [] and len(at(13, 1)) == 1 and "zmywarkę" in at(13, 1)[0][2] and at(13, 40) == []
    assert at(13, 2, {"sprzet_zmywarka": w["plan"]}) == []
    w["noc"] = True
    assert at(13, 1) == []                                                                       # opóźniony start ustawia się w sprzęcie


# ---- wpisywanie ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("body", [
    {"co": "wyjazd", "od": "2026-12-22T10:00", "do": "2026-12-21T10:00"}, {"co": "wyjazd", "od": "x", "do": None},
    {"co": "wyjazd", "od": "2026-12-22T10:00", "do": "2027-12-21T10:00"}, {"co": "pelna", "o": "25:00", "proc": 90},
    {"co": "pelna", "o": "10:00", "proc": "nan"}, {"co": "sprzet", "rodzaj": "piec", "kwh": 1, "h": 1},
    {"co": "sprzet", "rodzaj": "pralka", "kwh": 99, "h": 1}, {"co": "zaplanuj", "rodzaj": "pralka", "start": "2020-01-01T10:00"}, {}])
def test_nonsense_is_refused_with_both_languages(body):
    with pytest.raises(ZM.IntentError) as e:
        ZM.zmien({}, body, N)
    assert e.value.msg["pl"] and e.value.msg["en"]


def test_broken_file_and_a_change_made_while_calculating(tmp_path):
    assert ZM.normal({"wyjazd": 3, "pelna": [], "byly": None, "sprzety": 1, "zlecenia": [1, {"rodzaj": "x"}]}) == ZM.normal({})
    st = Store(tmp_path)
    st.set_intents({"a": 1})
    was = st.intents_copy()
    st.set_intents({"a": 2})
    assert not st.set_intents({"a": 3}, was=was) and Store(tmp_path).intents_copy() == {"a": 2}


def test_cost_does_not_jump_when_nothing_changes():
    zam = ZM.zmien({}, {"co": "pelna", "o": "18:00", "proc": 100, "codziennie": True}, N)
    cost, prev = [], None
    for k in range(0, 8):
        r, s, _ = run(zam, NOW + k * H, car=CTRL, brand="solis", days=typical_days(NOW + timedelta(days=1)), prev=prev)
        prev = r.decision.chosen.key
        cost.append(s["koszt_dzis"]["koniec_dnia_p"])
    assert max(abs(a - b) for a, b in zip(cost, cost[1:])) < 45, cost
