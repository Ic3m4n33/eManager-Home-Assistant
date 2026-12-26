"""Zapisy do falownika w trybie Sterowanie – na udawanych falownikach (bez Home Assistant)."""
import copy
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import pytest

from domplan.ha import apply as A
from domplan.ha import givtcp as G
from domplan.ha import sterowniki as SW
from domplan.ha import zapisy as Z

D = datetime(2026, 12, 25)


class Store:
    def __init__(self, mode="sterowanie"):
        self.w, self.t, self.wake = [], [], threading.Event()
        self.control = {"tryb": mode, "przycisk": True, "urzadzenia": {"falownik": True}}

    guard: dict = {}

    def guard_copy(self): return copy.deepcopy(self.guard)
    def guard_update(self, **kw): self.guard = {**self.guard, **copy.deepcopy(kw)}
    def control_copy(self): return dict(self.control)
    def set_control(self, c): self.control = c
    def writes_copy(self): return list(self.w)
    def trial_copy(self): return list(self.t)
    def add_write(self, e): self.w.append(e)
    def add_trial(self, e): self.t.append(e)

    def update_write(self, wid, fn):
        for e in self.w:
            if e["id"] == wid:
                fn(e)
                return e


def plan(now, a, b, cel=lambda now: 90, daily=True):
    """Plan od bieżącej półgodziny; ładowanie z sieci w [a, b), domyślnie co noc."""
    s = now.replace(minute=now.minute // 30 * 30)
    out = []
    for k in range(96):
        t = s + timedelta(minutes=30 * k)
        on = any(a <= t - timedelta(days=d) < b for d in ((-1, 0, 1, 2) if daily else (0,)))
        out.append({"t": t.isoformat(), "stan": "charge" if on else "normal", "import": 1 if on else 0, "bateria": cel(now) if on else 40})
    return {"czas": now.isoformat(), "plan": out}


# ---- GivEnergy ----------------------------------------------------------------------------------------------
E = {"gt_ladowanie_start": "time.a", "gt_ladowanie_koniec": "time.b", "gt_docelowy_soc": "number.c", "gt_wlacz_ladowanie": "switch.d"}


def giv(monkeypatch, start, hours, a, b, accept=True, state=("01:00:00", "08:00:00", "91", "on"), cel=lambda now: 90, mode="sterowanie"):
    monkeypatch.setattr(G, "inverter_device", lambda cfg, d: {"encje": E})
    st = {e: {"state": v} for e, v in zip(E.values(), state)}
    log, store, notes = [], Store(mode), []

    class C:
        def set_givtcp(self, ent, v, confirmed=False):
            log.append((now, ent, v))
            if accept:
                st[ent] = {"state": str(v)}
    snap = None
    for m in range(int(hours * 60)):
        now = start + timedelta(minutes=m)
        if m % 30 == 0:
            snap = plan(now, a, b, cel)
        G.step(C(), store, NS(), [], st, snap, now, lambda k, pl, en: notes.append(k))
    return log, store, st, notes


def test_giv_running_window_is_left_alone(monkeypatch):
    log, *_ = giv(monkeypatch, D.replace(hour=1), 7, D.replace(hour=1), D.replace(hour=8))
    assert log == []


def test_giv_refused_change_pauses(monkeypatch):
    log, store, _, notes = giv(monkeypatch, D.replace(hour=1), 7, D.replace(hour=1), D.replace(hour=8), accept=False,
                               state=("01:00:00", "08:00:00", "50", "off"))
    assert len({t for t, *_ in log}) == 2 and len(log) <= 6
    assert store.control["tryb"] == "sterowanie" and any(k.startswith("auto_pauza") for k in notes)


def test_giv_small_target_noise_is_not_written(monkeypatch):
    log, *_ = giv(monkeypatch, D.replace(hour=12), 20, D + timedelta(days=1, hours=1), D + timedelta(days=1, hours=8),
                  cel=lambda now: 89 + now.hour % 3)
    assert log == []


def test_giv_missing_charge_is_set_at_once(monkeypatch):
    log, _, st, _ = giv(monkeypatch, D.replace(hour=0, minute=30), 0.1, D.replace(hour=1), D.replace(hour=8), state=("02:00:00", "05:00:00", "50", "off"))
    assert log and log[0][0] == D.replace(hour=0, minute=30)
    assert [st[e]["state"] for e in E.values()] == ["01:00:00", "08:00:00", "91", "on"]


def test_giv_change_for_later_waits_for_second_run(monkeypatch):
    log, _, st, _ = giv(monkeypatch, D.replace(hour=12), 2, D + timedelta(days=1, hours=2), D + timedelta(days=1, hours=5))
    assert {t for t, *_ in log} == {D.replace(hour=12, minute=30)}
    assert st["time.a"]["state"] == "02:00:00" and st["time.b"]["state"] == "05:00:00"


def test_giv_window_over_midnight(monkeypatch):
    log, *_ = giv(monkeypatch, D.replace(hour=20), 12, D.replace(hour=23, minute=30), D + timedelta(days=1, hours=5, minutes=30),
                  state=("23:30:00", "05:30:00", "91", "on"))
    assert log == []


def test_giv_trial_never_writes(monkeypatch):
    log, store, *_ = giv(monkeypatch, D.replace(hour=0, minute=30), 3, D.replace(hour=1), D.replace(hour=8), state=("02:00:00", "05:00:00", "50", "off"), mode="proba")
    assert log == [] and len(store.t) >= 1


# ---- Deye, Fox ESS, Huawei ------------------------------------------------------------------------------------
def ent(eid, key, dev="d"):
    return {"id": eid, "domena": eid.split(".")[0], "klucz": key, "uid": key, "urzadzenie": dev}


def brand(monkeypatch, name, es, st, act, start, hours, a, b, cel=lambda now: 90, soc=60):
    from domplan.ha import drivers
    monkeypatch.setattr(drivers, "controller", lambda b_: "profil")
    monkeypatch.setattr(SW, "inverter_entities", lambda *x: es)
    monkeypatch.setattr(SW, "registry", lambda c: {})
    st["sensor.soc"] = {"state": str(soc)}
    log, store = [], Store()

    class C:
        def inverter_call(self, dom, srv, data, confirmed=False):
            log.append((now, srv, data))
            act(st, srv, data)
    snap = None
    for m in range(int(hours * 60)):
        now = start + timedelta(minutes=m)
        if m % 30 == 0:
            snap = plan(now, a, b, cel)
        SW.step(C(), store, NS(inverter_brand=name, entities=NS(soc="sensor.soc")), [], st, snap, now)
    return log, store


def deye():
    es, st = [ent("number.low", "battery_low_soc"), ent("switch.g", "battery_grid_charging")], {"number.low": {"state": "20"}, "switch.g": {"state": "on"}}
    for i, (t, on) in enumerate(zip(("01:00", "05:00", "08:00", "13:00", "17:00", "21:00"), (1, 1, 0, 0, 0, 0)), 1):
        es += [ent(f"time.p{i}", f"program_{i}_time"), ent(f"number.s{i}", f"program_{i}_soc"), ent(f"select.c{i}", f"program_{i}_charging")]
        st |= {f"time.p{i}": {"state": t + ":00"}, f"number.s{i}": {"state": "91" if on else "20"},
               f"select.c{i}": {"state": "Grid" if on else "Disabled", "attributes": {"options": ["Disabled", "Grid", "Generator", "Both"]}}}
    return es, st


def set_state(st, srv, data):
    v = data.get("time") or data.get("option") or data.get("value")
    st[data["entity_id"]] = {**st.get(data["entity_id"], {}), "state": str(v if v is not None else srv.replace("turn_", ""))}


def test_deye_two_programs_in_window_are_left_alone(monkeypatch):
    es, st = deye()
    log, _ = brand(monkeypatch, "deye_solarman", es, st, set_state, D.replace(hour=0), 24, D.replace(hour=1), D.replace(hour=8))
    assert log == []


def test_deye_refused_change_pauses(monkeypatch):
    es, st = deye()
    st["switch.g"]["state"] = "off"
    log, _ = brand(monkeypatch, "deye_solarman", es, st, lambda *a: None, D.replace(hour=1), 6, D.replace(hour=1), D.replace(hour=8))
    assert len(log) == 2


def test_fox_window_over_midnight_is_left_alone(monkeypatch):
    es, st = [], {}
    for i, (a, b) in enumerate((("23:30:00", "23:59:00"), ("00:00:00", "05:30:00")), 1):
        for k, v in (("start", a), ("end", b), ("enable_force_charge", "on"), ("enable_charge_from_grid", "on")):
            es.append(ent(f"sensor.t{i}_{k}", f"time_period_{i}_{k}"))
            st[f"sensor.t{i}_{k}"] = {"state": v}
    log, _ = brand(monkeypatch, "foxess_modbus", es, st, lambda *a: None, D.replace(hour=20), 11, D.replace(hour=23, minute=30), D + timedelta(days=1, hours=5, minutes=30))
    assert log == []


@pytest.mark.parametrize("show_target", [True, False])
def test_huawei_starts_and_stops_on_time_without_resending(monkeypatch, show_target):
    es = [ent("sensor.soc2", "storage_state_of_capacity"), ent("sensor.f", "forcible_charge_summary")]
    st = {"sensor.f": {"state": "Stopped", "attributes": {}}}

    def act(st, srv, data):
        st["sensor.f"] = {"state": "Charging", "attributes": {"target_soc": data["target_soc"]} if show_target else {}} \
            if srv == "forcible_charge_soc" else {"state": "Stopped", "attributes": {}}
    log, _ = brand(monkeypatch, "huawei_solar", es, st, act, D, 9, D.replace(hour=1), D.replace(hour=4), cel=lambda now: 89 + now.hour % 3)
    assert [(t, s) for t, s, _ in log] == [(D.replace(hour=1), "forcible_charge_soc"), (D.replace(hour=4), "stop_forcible_charge")]


# ---- Solis / SolaX ----------------------------------------------------------------------------------------------
INV = {r: "number." + r for r in A.LIMITS}
CHEAP = "01:00–08:00"


class Solis:
    def __init__(self, tou=62.5, stop=8, start=1):
        self.v, self.sent = {INV["ladowanie_start_godzina"]: start, INV["ladowanie_start_minuta"]: 0, INV["ladowanie_stop_godzina"]: stop,
                             INV["ladowanie_stop_minuta"]: 0, INV["prad_ladowania_tou"]: tou}, []

    def state(self, e): return {"state": str(self.v.get(e, 0)), "attributes": {"max": 100}}
    def set_number(self, e, v, confirmed=False): self.sent.append((e, v)); self.v[e] = v
    def logbook(self, *a): pass
    def publish(self, *a): pass


def auto(c, s, changes, now, gain=50):
    real, A.verify_writes = A.verify_writes, lambda client, store, wid, on_done=None: [r.update(stan="potwierdzone") for r in store.w[-1]["zmiany"] if r["stan"] == "wyslane"]
    try:
        A.auto(c, s, INV, {"czas": str(now), "oszczednosc_p": gain, "zmiany": changes}, CHEAP, now)
        for t in threading.enumerate():
            if t is not threading.current_thread() and t.daemon:
                t.join(1)
    finally:
        A.verify_writes = real


def win(to): return {"klucz": "chg.window", "teraz": CHEAP, "powinno": to}


ZERO, FULL = {"klucz": "chg.tou_zero", "teraz": 62.5, "powinno": 0}, {"klucz": "chg.tou_current", "teraz": 0, "powinno": 62.5}


def test_solis_blocked_window_is_not_written_with_current():
    c, s, t = Solis(), Store(), D.replace(hour=2)
    s.w.append({"id": "x", "czas": (t - timedelta(minutes=20)).isoformat(), "zrodlo": "auto", "wynik": "ok",
                "zmiany": [{"rola": "ladowanie_stop_godzina", "ustaw": 8, "stan": "potwierdzone", "encja": INV["ladowanie_stop_godzina"]}]})
    auto(c, s, [win("01:00–04:00"), ZERO], t)
    auto(c, s, [win("01:00–04:00"), ZERO], t + timedelta(minutes=30))
    assert c.sent == [(INV["prad_ladowania_tou"], 0)]


def test_solis_needs_two_runs():
    c, s, t = Solis(), Store(), D.replace(hour=2)
    auto(c, s, [win("01:00–04:00")], t)
    auto(c, s, [win("01:00–04:00")], t + timedelta(minutes=1))
    assert c.sent == []
    auto(c, s, [win("01:00–04:00")], t + timedelta(minutes=30))
    assert c.sent == [(INV["ladowanie_stop_godzina"], 4)]


def test_solis_two_runs_must_be_in_a_row():
    c, s, t = Solis(), Store(), D.replace(hour=12)
    for i, ch in enumerate(([ZERO], [], [ZERO])):
        auto(c, s, ch, t + timedelta(minutes=30 * i))
    assert c.sent == []


@pytest.mark.parametrize("every", [5, 30, 120, 240])
def test_solis_change_gets_through_at_any_interval(every):
    c, s = Solis(), Store()
    for i in range(3):
        auto(c, s, [ZERO], D.replace(hour=12) + timedelta(minutes=i * every))
    assert c.sent == [(INV["prad_ladowania_tou"], 0)]


def test_solis_small_saving_is_not_written():
    c, s = Solis(), Store()
    for i in range(4):
        auto(c, s, [ZERO], D.replace(hour=12) + timedelta(minutes=30 * i), gain=5)
    assert c.sent == []


def test_solis_back_to_charging_at_once_but_window_waits():
    c, s = Solis(tou=0), Store()
    auto(c, s, [FULL, win("01:00–04:00")], D.replace(hour=2))
    assert c.sent == [(INV["prad_ladowania_tou"], 62.5)]


def test_solis_window_restored_just_before_cheap_rate():
    c, s = Solis(start=9, stop=10), Store()
    auto(c, s, [win(CHEAP)], D.replace(hour=0, minute=40))
    assert (INV["ladowanie_start_godzina"], 1) in c.sent and (INV["ladowanie_stop_godzina"], 8) in c.sent


# ---- licznik ----------------------------------------------------------------------------------------------------
def test_counter_and_warning():
    s, now, notes = Store(), D.replace(hour=12), []
    for i in range(11):
        s.w.append({"id": str(i), "czas": now.isoformat(), "zrodlo": "auto", "urzadzenie": "falownik", "zmiany": [{"stan": "potwierdzone"}]})
    for d in ("ev", "eddi"):
        s.w.append({"id": d, "czas": now.isoformat(), "zrodlo": "auto", "urzadzenie": d, "zmiany": [{"stan": "potwierdzone"}]})
    assert Z.stats(s, now)["dzis"] == 11 == A.writes_today(s, "2026-12-25")
    assert Z.warn(s, now, "solis", lambda *a: notes.append(a[0])) and notes == ["auto_duzo:2026-12-25"]
    assert not Z.warn(s, now, "givenergy_givtcp", lambda *a: notes.append(a[0]))


def test_giv_nothing_to_write_for_two_days_when_plan_is_the_same(monkeypatch):
    log, *_ = giv(monkeypatch, D.replace(hour=0), 48, D.replace(hour=1), D.replace(hour=8))
    assert log == []


def test_giv_short_window_is_not_switched_off_in_the_morning(monkeypatch):
    log, *_ = giv(monkeypatch, D.replace(hour=0), 48, D.replace(hour=2), D.replace(hour=5), state=("02:00:00", "05:00:00", "91", "on"))
    assert log == []


def test_block_never_covers_now_on_the_next_day():
    now = D.replace(hour=10)
    p = plan(now, D + timedelta(days=1, hours=9), D + timedelta(days=1, hours=12), daily=False)["plan"]
    assert SW.charge_block(p, now)["do"] == now + timedelta(days=1)


def test_charging_is_switched_off_when_the_plan_no_longer_wants_it(monkeypatch):
    real = plan
    monkeypatch.setitem(globals(), "plan", lambda now, a, b, cel: real(now, a, b, cel, daily=False))
    log, _, st, _ = giv(monkeypatch, D.replace(hour=1), 9, D.replace(hour=1), D.replace(hour=8))
    assert [(e, v) for _, e, v in log] == [("switch.d", "off")]


def test_control_ignores_old_switches(tmp_path):
    """Dawne przełączniki (auto_prad / auto_okno) wyłączone w zapisanych ustawieniach: Sterowanie i tak robi wszystko."""
    import json

    from domplan.ha.store import Store
    (tmp_path / "sterowanie.json").write_text(json.dumps({"ustawienia": {
        "tryb": "sterowanie", "urzadzenia": {"falownik": True}, "auto_prad": False, "auto_okno": False, "auto_okno_v": 2}}))
    c = Store(str(tmp_path)).control_copy()
    assert c["tryb"] == "sterowanie" and "auto_prad" not in c and "auto_okno" not in c


def test_control_shortens_window_and_sets_current(monkeypatch):
    """Sterowanie samo kończy okno wcześniej i zmienia prąd TOU, także gdy w ustawieniach zostały stare „wyłączone”."""
    store = Store()
    store.control |= {"auto_prad": False, "auto_okno": False}
    want = [{"klucz": "chg.window", "teraz": "01:00–08:00", "powinno": "01:00–06:00"}, {"klucz": "chg.tou_zero", "teraz": 62.5, "powinno": 0}]
    seen = []
    monkeypatch.setattr(A, "pending", lambda snap: want)
    monkeypatch.setattr(A, "targets", lambda ch, inv: seen.append([x["klucz"] for x in ch]) or [])
    A.decide(NS(), store, {}, {"czas": "x"}, "01:00–08:00", D.replace(hour=22))
    assert seen and seen[0] == ["chg.window", "chg.tou_zero"]
