"""Ustawienia falownika zmienione poza eManager (pilnuj.py) – wykrycie, pytanie, powrót do planu. Bez Home Assistant."""
import json
from datetime import datetime, time, timedelta
from types import SimpleNamespace as NS

import pytest
from test_inverter_writes import CHEAP, E, INV, Solis, auto, deye, giv

from domplan.ha import apply as A
from domplan.ha import pilnuj as P
from domplan.ha import sterowniki as SW
from domplan.ha.store import Store as RealStore

class Store(RealStore):
    w = property(lambda self: self.writes)      # nazwa z udawanego magazynu w test_inverter_writes


T0 = datetime(2026, 12, 26, 8, 57)
CW = (time(1), time(8))


def mins(n):
    return T0 + timedelta(minutes=n)


class Home:
    """Udawany dom z Solisem: strażnik co minutę, przeliczenie co 5 min i od razu, gdy strażnik obudzi."""

    def __init__(self, tmp_path=None, mode="sterowanie", gain=86, want=CHEAP):
        self.c, self.s = Solis(), Store(tmp_path)
        self.s.set_control({**self.s.control, "tryb": mode, "urzadzenia": {"falownik": True}})
        self.gain, self.want, self.notes, self.when = gain, want, [], []

    def rows(self):
        return P.readings("solis_modbus", {**INV, "tryby": "sensor.m"}, {e: {"state": str(v)} for e, v in {**self.c.v, "sensor.m": 35}.items()})

    def calc(self, t):
        cur = self.rows()["okno"]["wart"]
        ch = [{"klucz": "chg.window", "teraz": cur, "powinno": self.want}] if cur != self.want and self.gain else []
        # tak jak live.run_once: do terminu daleko, więc zmianę widać tylko, gdy zrobiono ją poza eManager
        ch = ch if "okno" in P.outside(self.s) else []
        n = len(self.c.sent)
        A.guard_plan(self.s, {"zmiany": ch, "oszczednosc_p": self.gain}, CHEAP, t, t)
        auto(self.c, self.s, ch, t, self.gain)
        if len(self.c.sent) > n:
            self.when.append(t)

    def run(self, a, b):
        for m in range(a, b):
            t = mins(m)
            new = P.tick(self.s, self.rows(), t, "solis_modbus")
            wake = P.wants_run(self.s, t, bool(new), True)
            if wake:
                P.woke(self.s, t)
            if wake or m % 5 == 0:
                self.calc(t)
            self.notes += P.messages(self.s, t)

    def user(self, stop):
        self.c.v[INV["ladowanie_stop_godzina"]] = stop

    def view(self, m):
        return P.view(self.s, mins(m))


def test_wrong_window_is_corrected_after_10_minutes_not_14_hours():
    h = Home()
    h.run(0, 3)
    h.user(6)
    h.run(3, 10)
    v, = h.view(9)
    assert (v["typ"], v["bylo"], v["jest"], v["plan"]) == ("pytanie", "01:00–08:00", "01:00–06:00", "01:00–08:00")
    assert h.c.sent == [] and len(h.notes) == 1
    h.run(10, 60)
    assert h.c.sent == [(INV["ladowanie_stop_godzina"], 8)] and h.when == [mins(14)]       # wykryte w 4. minucie + 10
    assert h.view(60) == [] and len(h.notes) == 1


def test_plan_that_changes_its_mind_has_to_agree_twice():
    h = Home()
    h.run(0, 3); h.user(6)
    calc, n = h.calc, []
    def wavering(t):                        # co przeliczenie inny wynik, a od 30. minuty stały
        n.append(t)
        h.want = CHEAP if t >= mins(30) or len(n) % 2 else "01:00–07:00"
        calc(t)
    h.calc = wavering
    h.run(3, 30)
    assert h.c.sent == [] and h.view(29)[0]["typ"] == "pytanie" and h.view(29)[0]["drugie"]
    h.run(30, 45)
    assert h.c.sent == [(INV["ladowanie_stop_godzina"], 8)]


def test_second_calculation_comes_soon_even_with_a_long_interval():
    h = Home()
    calc = h.calc
    for m in range(0, 25):                  # zwykłe przeliczenie tylko w minucie 0; reszta wyłącznie z budzenia
        t = mins(m)
        if m == 3:
            h.user(6)
        new = P.tick(h.s, h.rows(), t, "solis_modbus")
        if P.wants_run(h.s, t, bool(new), True):
            P.woke(h.s, t)
            calc(t)
    assert h.when == [mins(14)]


def test_keep_is_respected_until_the_cheap_window_ends_then_plan_returns():
    h = Home()
    h.run(0, 3); h.user(6); h.run(3, 10)
    c = P.answer(h.s, h.view(9)[0]["id"], "zostaw", mins(10), CW)
    assert c["do"] == "2026-12-27T08:00:00"
    h.run(10, 23 * 60)
    assert h.c.sent == [] and h.view(700)[0]["typ"] == "zostaje"
    h.run(23 * 60, 23 * 60 + 20)
    assert h.c.sent == [(INV["ladowanie_stop_godzina"], 8)]


def test_back_to_plan_button_does_not_wait_and_ignores_small_saving():
    h = Home(gain=6)
    h.run(0, 3); h.user(6); h.run(3, 40)
    assert h.c.sent == [] and h.view(40)[0]["typ"] == "roznica" and h.view(40)[0]["mala"]
    P.answer(h.s, h.view(40)[0]["id"], "plan", mins(40), CW)
    h.run(40, 43)
    assert h.c.sent == [(INV["ladowanie_stop_godzina"], 8)]


def test_change_that_fits_the_plan_is_left_alone_without_a_message():
    h = Home(want="01:00–06:00")
    h.run(0, 3); h.user(6); h.run(3, 60)
    assert h.c.sent == [] and h.notes == [] and h.view(60)[0]["typ"] == "pasuje"


def test_monitor_only_tells():
    h = Home(mode="doradca")
    h.run(0, 3); h.user(6); h.run(3, 60)
    assert h.c.sent == [] and h.view(60)[0]["typ"] == "roznica" and len(h.notes) == 1


def test_hour_and_minute_set_one_after_another_are_one_change():
    h = Home()
    h.run(0, 3)
    h.c.v[INV["ladowanie_stop_godzina"]] = 6
    h.run(3, 4)
    h.c.v[INV["ladowanie_stop_minuta"]] = 30
    h.run(4, 8)
    ext = [w for w in h.s.writes_copy() if w["zrodlo"] == "zewnetrzna"]
    assert len(ext) == 1 and ext[0]["zmiany"][0]["ustaw"] == "01:00–06:30"


def test_user_undoing_the_mistake_closes_the_question():
    h = Home()
    h.run(0, 3); h.user(6); h.run(3, 8); h.user(8); h.run(8, 40)
    assert h.view(40) == [] and h.c.sent == []


def test_own_writes_are_not_outside_changes():
    h = Home()
    h.run(0, 3); h.user(6); h.run(3, 120)
    assert sum(w["zrodlo"] == "zewnetrzna" for w in h.s.writes_copy()) == 1


def test_something_that_keeps_changing_it_back_is_not_fought_forever():
    h = Home()
    h.run(0, 3)
    for m in range(3, 603):
        if h.c.v[INV["ladowanie_stop_godzina"]] == 8 and m % 30 == 3:
            h.user(6)
        h.run(m, m + 1)
    assert len(h.c.sent) == P.FIGHT and h.view(603)[0]["typ"] == "spor"
    assert "przestał je poprawiać" in h.notes[-1][1]


def test_every_solis_setting_is_checked():
    inv = {**INV, "tryby": "sensor.m", "min_soc_falownika": "number.s"}
    st = {**{e: {"state": "5"} for e in INV.values()}, "sensor.m": {"state": "35"}, "number.s": {"state": "20"}}
    s = Store()
    P.tick(s, P.readings("solis_modbus", inv, st), T0, "solis_modbus")
    st = {e: {"state": str(float(v["state"]) + 1)} for e, v in st.items()}
    for m in (1, 2):
        new = P.tick(s, P.readings("solis_modbus", inv, st), mins(m), "solis_modbus")
    assert {x["rola"] for x in new} == {"okno", "prad_tou", "max_rozl", "prad_rozl_tou", "tryby", "min_soc"}
    assert {v["klucz"] for v in P.view(s, mins(2)) if v["typ"] == "info"} == {"prad_rozl_tou", "tryby", "min_soc"}


def test_unavailable_is_not_a_change_and_restart_does_not_hide_one(tmp_path):
    h = Home(tmp_path)
    h.run(0, 3)
    P.tick(h.s, P.readings("solis_modbus", INV, {e: {"state": "unavailable"} for e in INV.values()}), mins(3), "solis_modbus")
    h.s = Store(tmp_path)                      # dodatek był wyłączony, w tym czasie ktoś zmienił okno
    h.user(6)
    h.run(4, 8)
    assert h.view(8)[0]["typ"] == "pytanie"
    assert "pilnuj.json" in Store.BACKUP_FILES and json.loads((tmp_path / "pilnuj.json").read_text())["sprawy"]


def test_change_made_before_the_update_also_gets_the_question():
    h = Home()
    h.user(6)
    h.s.add_write({"id": "a", "czas": "2026-12-26T08:40:00", "zrodlo": "zewnetrzna",
                   "zmiany": [{"rola": "okno", "bylo": CHEAP, "ustaw": "01:00–06:00", "stan": "zewnetrzna"}]})
    h.run(0, 20)
    assert h.when == [mins(10)]


def test_discharge_current_left_at_zero_is_restored():
    h = Home()
    h.c.v[INV["max_prad_rozladowania"]] = 62.5
    h.run(0, 3)
    h.c.v[INV["max_prad_rozladowania"]] = 0
    for m in range(3, 25):
        P.tick(h.s, h.rows(), mins(m), "solis_modbus")
        ch = [{"klucz": "chg.discharge_restore", "teraz": 0, "powinno": 62.5}] if not h.c.v[INV["max_prad_rozladowania"]] else []
        A.guard_plan(h.s, {"zmiany": ch, "oszczednosc_p": 0}, CHEAP, mins(m), mins(m))
        auto(h.c, h.s, ch, mins(m), 0)
    assert h.c.sent == [(INV["max_prad_rozladowania"], 62.5)]


# ---- inne marki -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("keep", [False, True])
def test_deye_program_changed_by_hand(keep):
    es, st = deye()
    s = Store()
    from test_inverter_writes import plan
    P.tick(s, P.readings("deye_solarman", {}, st, es=es), T0, "deye_solarman")
    st["select.c2"]["state"] = "Disabled"
    out = {}
    for m in range(1, 25):
        t = mins(m)
        P.tick(s, P.readings("deye_solarman", {}, st, es=es), t, "deye_solarman")
        r = SW.plan_writes("deye_solarman", es, st, plan(t, datetime(2026, 12, 27, 1), datetime(2026, 12, 27, 8)), t, 60, NS())
        out[m] = P.filter_writes(s, r["zapisy"], t, {"czas": mins(m - m % 5).isoformat()})
        if keep and m == 5:
            P.answer(s, P.view(s, t)[0]["id"], "zostaw", t, CW)
    assert out[1][0] and not out[2][0] and not out[11][0]             # od wykrycia do końca czasu na odpowiedź nic nie zapisuje
    assert (out[17][0] == [] if keep else {w["encja"] for w in out[17][0]} == {"select.c2"} and out[17][1])


def test_givenergy_switch_off_by_hand_waits_for_an_answer(monkeypatch):
    st = {e: {"state": v} for e, v in zip(E.values(), ("01:00:00", "08:00:00", "91", "off"))}
    rows = P.readings("givenergy_givtcp", {}, st, [{"kategoria": "falownik", "encje": E}])
    assert set(rows) == set(E) and all(r["auto"] for r in rows.values())
    log, *_ = giv(monkeypatch, datetime(2026, 12, 25, 1), 1, datetime(2026, 12, 25, 1), datetime(2026, 12, 25, 8))
    assert log == []
