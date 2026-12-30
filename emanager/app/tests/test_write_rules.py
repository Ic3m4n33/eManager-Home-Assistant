"""Zasady zapisu do falownika (apply.py, zapisy.py, ev.py) – jedna zasada, jeden test. Udawany falownik, bez Home Assistant.

Zastępuje stare testy z czasów 0.36.9 („plan chce zmiany → zapis od razu”). Od 0.36.10 niepilna zmiana czeka na dwa
przeliczenia z rzędu i godzinę od poprzedniej; od razu idzie tylko to, co pilne.
"""
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import pytest
from test_inverter_writes import CHEAP, FULL, INV, ZERO, Solis, Store, auto, win

from domplan.ha import apply as A
from domplan.ha import ev as EV
from domplan.ha import zapisy as Z
from domplan.ha.store import Store as RealStore

NOON = datetime(2026, 12, 25, 12)
NIGHT = datetime(2026, 12, 25, 2)
TOU, STOP_H = INV["prad_ladowania_tou"], INV["ladowanie_stop_godzina"]
HOLD = INV["max_prad_rozladowania"]
STOP_AT_4 = (STOP_H, 4)


def mins(n, t=NOON):
    return t + timedelta(minutes=n)


def wrote(role, value, when, src="auto", stan="potwierdzone", **kw):
    """Wpis w dzienniku zapisów."""
    return {"id": f"{role}{when}", "czas": when.isoformat(), "zrodlo": src, "wynik": "ok" if stan == "potwierdzone" else stan,
            "zmiany": [{"rola": role, "encja": INV.get(role, role), "ustaw": value, "stan": stan}], **kw}


def press(c, s, changes, seen="t", **kw):
    """Przycisk „Zastosuj”: na karcie były te zmiany, policzone o „t”."""
    return A.apply(c, s, INV, {"czas": "t", "zmiany": changes}, seen, now=NOON, verify=False, **kw)


def control(c, s, changes, now, gain=50):
    """Jedno przeliczenie w trybie Sterowanie. → powiadomienia"""
    notes = []
    A.auto(c, s, INV, {"czas": str(now), "oszczednosc_p": gain, "zmiany": changes}, CHEAP, now, notice=lambda k, pl, en: notes.append(k))
    return notes


# ---- przycisk „Zastosuj” ------------------------------------------------------------------------------------------
def test_button_writes_only_values_that_differ():
    c, s = Solis(), Store()
    e = press(c, s, [win("01:00–04:00")])
    assert c.sent == [STOP_AT_4]
    assert [r["stan"] for r in e["zmiany"]] == ["juz", "juz", "wyslane", "juz"]


def test_button_writes_nothing_when_the_inverter_already_has_it():
    c, s = Solis(), Store()
    assert press(c, s, [win(CHEAP)])["wynik"] == "juz" and c.sent == []


def test_button_refuses_a_plan_recalculated_in_the_meantime():
    c, s = Solis(), Store()
    with pytest.raises(A.ApplyError) as e:
        press(c, s, [ZERO], seen="wcześniej")
    assert e.value.code == 409 and c.sent == [] and s.w == []


def test_button_switched_off_in_settings():
    c, s = Solis(), Store()
    s.control["przycisk"] = False
    with pytest.raises(A.ApplyError) as e:
        press(c, s, [ZERO])
    assert e.value.code == 403 and c.sent == []


@pytest.mark.parametrize("bad", [
    {"klucz": "chg.export", "powinno": 5},                     # tego eManager nie zapisuje
    win("25:00–08:00"), win("bzdura"),
    {"klucz": "chg.tou_current", "powinno": 101}, {"klucz": "chg.tou_current", "powinno": -1}, {"klucz": "chg.tou_current", "powinno": None},
])
def test_one_wrong_change_stops_all_of_them(bad):
    c, s = Solis(), Store()
    with pytest.raises(A.ApplyError):
        press(c, s, [win("01:00–04:00"), bad])
    assert c.sent == [] and s.w == []


def test_setting_without_an_entity_stops_everything():
    c, s = Solis(), Store()
    with pytest.raises(A.ApplyError):
        A.apply(c, s, {**INV, "prad_ladowania_tou": None}, {"czas": "t", "zmiany": [win("01:00–04:00"), ZERO]}, "t", now=NOON, verify=False)
    assert c.sent == []


def test_value_above_the_inverters_own_maximum_is_not_sent():
    c, s = Solis(tou=0), Store()
    c.state = lambda e: {"state": "0", "attributes": {"max": 50}}
    e = press(c, s, [FULL])
    assert c.sent == [] and e["wynik"] == "blad" and e["zmiany"][0]["blad"] == "max 50"


def test_one_failed_write_is_logged_and_does_not_hide_the_other():
    c, s = Solis(), Store()
    real = c.set_number

    def fail(e, v, confirmed=False):
        if e == TOU:
            raise RuntimeError("brak odpowiedzi")
        real(e, v)
    c.set_number = fail
    e = press(c, s, [win("01:00–04:00"), ZERO])
    assert c.sent == [STOP_AT_4] and e["wynik"] == "blad" and s.w == [e]
    assert e["zmiany"][-1]["blad"] == "brak odpowiedzi"


# ---- odczyt kontrolny -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("taken,result", [(True, "ok"), (False, "niepotwierdzone")])
def test_every_write_is_read_back(taken, result):
    c, s = Solis(), Store()
    e = press(c, s, [ZERO])
    if not taken:
        c.v[TOU] = 62.5                                        # falownik został przy starej wartości
    e = A.verify_writes(c, s, e["id"], timeout=0)
    assert e["wynik"] == result and e["zmiany"][0]["stan"] == ("potwierdzone" if taken else "niepotwierdzone")
    assert s.wake.is_set()                                     # plan liczy się od nowa


# ---- Solis przez SolaX Modbus: godziny idą dopiero po naciśnięciu przycisku integracji ----------------------------------
class Solax(Solis):
    """Pola number są lokalne; prawdziwą wartość falownika pokazuje czujnik o tym samym kluczu."""

    def __init__(self, button=True, **kw):
        super().__init__(**kw)
        self.pressed = []
        self.reg = {}
        for role, e in INV.items():
            self.reg[e] = {"platforma": "solax_modbus", "uid": role, "urzadzenie": "d"}
            self.reg["sensor." + role] = {"platforma": "solax_modbus", "uid": role, "urzadzenie": "d"}
        if button:
            self.reg["button.b"] = {"platforma": "solax_modbus", "uid": "x_" + A.SOLAX_COMMIT, "urzadzenie": "d"}
            self.reg["button.other"] = {"platforma": "solax_modbus", "uid": "y_" + A.SOLAX_COMMIT, "urzadzenie": "inny falownik"}

    def inverter_call(self, dom, srv, data, confirmed=False):
        assert confirmed
        self.pressed.append((dom, srv, data["entity_id"], len(self.sent)))


@pytest.fixture
def solax(monkeypatch):
    from domplan.ha import sterowniki as SW
    monkeypatch.setattr(SW, "registry", lambda c: c.reg)
    return Solax


def test_solax_button_is_pressed_once_after_all_the_times(solax):
    c, s = solax(start=2, stop=5), Store()
    e = press(c, s, [win(CHEAP)])
    assert len(c.sent) == 2 and c.pressed == [("button", "press", "button.b", 2)] and e["wynik"] == "ok"
    assert e["zmiany"][0]["sprawdz"] == "sensor.ladowanie_start_godzina"


@pytest.mark.parametrize("change", [win(CHEAP), ZERO])
def test_solax_button_is_not_pressed_when_no_time_changed(solax, change):
    c, s = solax(), Store()
    press(c, s, [change])
    assert c.pressed == []


def test_solax_without_the_button_is_an_error_not_a_silent_success(solax):
    c, s = solax(button=False), Store()
    e = press(c, s, [win("01:00–04:00")])
    assert e["wynik"] == "blad" and [r["stan"] for r in e["zmiany"]].count("blad") == 1


def test_solax_is_confirmed_by_the_inverter_not_by_the_local_field(solax):
    c, s = solax(), Store()
    e = press(c, s, [win("01:00–04:00")])
    c.v["sensor.ladowanie_stop_godzina"] = 8                   # pole pokazuje 4, falownik dalej ma 8
    assert A.verify_writes(c, s, e["id"], timeout=0)["wynik"] == "niepotwierdzone"


# ---- Sterowanie: kiedy wolno zapisać ---------------------------------------------------------------------------------
def test_urgent_back_to_charging_ignores_the_hour_and_small_saving():
    c, s = Solis(tou=0), Store()
    s.w.append(wrote("prad_ladowania_tou", 0, mins(-5)))
    auto(c, s, [FULL], NOON, gain=0)
    assert c.sent == [(TOU, 62.5)]


@pytest.mark.parametrize("gain,writes", [(9.9, 0), (10, 1), (None, 1)])
def test_saving_needed_for_a_change_that_is_not_urgent(gain, writes):
    c, s = Solis(), Store()
    for i in range(3):
        auto(c, s, [ZERO], mins(30 * i), gain=gain)
    assert len(c.sent) == writes


def test_same_setting_waits_an_hour_after_the_last_change():
    c, s = Solis(), Store()
    s.w.append(wrote("prad_ladowania_tou", 62.5, NOON))
    for m in range(5, 60, 5):
        auto(c, s, [ZERO], mins(m))
    assert c.sent == []
    auto(c, s, [ZERO], mins(60))
    assert c.sent == [(TOU, 0)]


def test_plan_that_changes_its_mind_starts_the_two_runs_again():
    c, s = Solis(), Store()
    for i, to in enumerate(("01:00–04:00", "01:00–05:00", "01:00–04:00", "01:00–05:00")):
        auto(c, s, [win(to)], mins(30 * i))
    assert c.sent == []
    auto(c, s, [win("01:00–05:00")], mins(120))
    assert c.sent == [(STOP_H, 5)]


def test_two_runs_more_than_260_minutes_apart_do_not_count():
    c, s = Solis(), Store()
    auto(c, s, [ZERO], NOON)
    auto(c, s, [ZERO], mins(261))
    assert c.sent == []


def test_window_back_just_before_cheap_rate_still_needs_the_saving():
    c, s = Solis(stop=5), Store()
    auto(c, s, [win(CHEAP)], datetime(2026, 12, 25, 0, 30), gain=5)
    assert c.sent == []


def test_nothing_new_while_the_last_write_is_being_checked():
    c, s = Solis(tou=0), Store()
    s.w.append(wrote("prad_ladowania_tou", 0, mins(-1), stan="wyslane"))
    control(c, s, [FULL], NOON)
    assert c.sent == []


@pytest.mark.parametrize("change", [
    win("03:00–06:00"), win("01:00–09:00"),                    # nie „tanie okno” i nie jego wcześniejszy koniec
    {"klucz": "chg.hold", "teraz": 62.5, "powinno": 0}, {"klucz": "chg.discharge_restore", "teraz": 0, "powinno": 62.5},
    {"klucz": "chg.export", "teraz": 0, "powinno": 5},
])
def test_control_leaves_these_changes_to_the_user(change):
    c, s = Solis(), Store()
    for i in range(3):
        auto(c, s, [change], mins(30 * i))
    assert c.sent == [] and s.w == []


@pytest.mark.parametrize("cheap,to,early", [
    ("01:00–08:00", "01:00–07:30", True), ("01:00–08:00", "01:00–08:00", False), ("01:00–08:00", "01:00–08:30", False),
    ("01:00–08:00", "01:00–01:00", False), ("01:00–08:00", "02:00–07:00", False),
    ("23:30–05:30", "23:30–03:00", True), ("23:30–05:30", "23:30–23:45", True), ("23:30–05:30", "23:30–06:00", False),
    ("01:00–08:00", None, False),
])
def test_what_counts_as_an_earlier_end(cheap, to, early):
    assert A.is_early_end(win(to), cheap) is early


def test_window_shortened_by_hand_is_kept_until_the_night_ends():
    c, s = Solis(stop=5), Store()
    s.w.append({"id": "u", "czas": mins(-30, NIGHT).isoformat(), "zrodlo": "zewnetrzna", "wynik": "zewnetrzna",
                "zmiany": [{"rola": "okno", "bylo": CHEAP, "ustaw": "01:00–05:00", "stan": "zewnetrzna"}]})
    for m in range(0, 360, 30):
        auto(c, s, [win(CHEAP)], mins(m, NIGHT))
    assert c.sent == []
    for m in (360, 390):                                       # po 8:00
        auto(c, s, [win(CHEAP)], mins(m, NIGHT))
    assert c.sent == [(STOP_H, 8)]


def test_window_shortened_by_emanager_can_go_back_the_same_night():
    c, s = Solis(stop=5), Store()
    s.w.append(wrote("ladowanie_stop_godzina", 5, mins(-60, NIGHT)))
    auto(c, s, [win(CHEAP)], NIGHT)
    auto(c, s, [win(CHEAP)], mins(30, NIGHT))
    assert c.sent == [(STOP_H, 8)]


# ---- tryby ------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("mode,inverter", [("doradca", True), ("proba", True), ("sterowanie", False)])
def test_only_control_with_the_inverter_switched_on_writes(mode, inverter):
    c, s = Solis(tou=0), Store(mode)
    s.control["urzadzenia"] = {"falownik": inverter}
    auto(c, s, [FULL], NOON)
    assert c.sent == [] and s.w == []


def test_trial_decides_like_control_but_only_logs_it_once_a_day():
    c, s = Solis(), Store("proba")
    for i in range(6):
        t = mins(30 * i)
        A.dry_run(c, s, INV, {"czas": t.isoformat(), "oszczednosc_p": 50, "zmiany": [ZERO]}, CHEAP, t)
    assert c.sent == [] and s.w == [] and len(s.t) == 1
    assert s.t[0]["czas"] == mins(30).isoformat() and s.t[0]["zmiany"][0]["powinno"] == 0


# ---- falownik nie przyjmuje zmian, pętla --------------------------------------------------------------------------------
def test_two_refused_changes_pause_control_until_tomorrow():
    c, s = Solis(tou=0), Store()
    s.w += [wrote("prad_ladowania_tou", 62.5, mins(-m), stan="niepotwierdzone") for m in (90, 60)]
    assert control(c, s, [FULL], NOON) == ["auto_pauza:2026-12-25"] and c.sent == []
    assert s.control["tryb"] == "sterowanie"
    auto(c, s, [FULL], NOON + timedelta(days=1))
    assert c.sent == [(TOU, 62.5)]


def test_one_refused_change_does_not_pause():
    c, s = Solis(tou=0), Store()
    s.w.append(wrote("prad_ladowania_tou", 62.5, mins(-60), stan="niepotwierdzone"))
    auto(c, s, [FULL], NOON)
    assert c.sent == [(TOU, 62.5)]


def flips(n, last=0, role="prad_ladowania_tou", **kw):
    return [wrote(role, (0, 62.5)[i % 2], mins(last - 60 * (n - 1 - i)), **kw) for i in range(n)]


def test_same_setting_flipped_back_and_forth_switches_control_off():
    c, s = Solis(tou=0), Store()
    s.w += flips(4)
    assert A.loop_detected(s, NOON) is None
    s.w = flips(5)
    assert control(c, s, [FULL], NOON) == ["auto_petla:2026-12-25"]
    assert s.control["tryb"] == "doradca" and c.sent == []


def test_changes_in_one_direction_or_spread_over_the_day_are_not_a_loop():
    s = Store()
    s.w = [wrote("ladowanie_stop_godzina", v, mins(-30 * i)) for i, v in enumerate((3, 4, 5, 6, 7, 8))]
    assert A.loop_detected(s, NOON) is None
    s.w = [wrote("prad_ladowania_tou", (0, 62.5)[i % 2], mins(-150 * i)) for i in range(8)]
    assert A.loop_detected(s, NOON) is None
    s.w = flips(6, src="przycisk")                             # użytkownik klikał sam
    assert A.loop_detected(s, NOON) is None


# ---- zmiany poza eManager w dzienniku ------------------------------------------------------------------------------------
@pytest.mark.parametrize("age,value,outside", [(5, 0, False), (5, 30, True), (16, 0, True)])
def test_own_recent_write_is_not_reported_as_an_outside_change(age, value, outside):
    e = A.external_changes({"prad_tou": 62.5}, {"prad_tou": 0}, [wrote("prad_ladowania_tou", value, mins(-age))], NOON)
    assert (e is not None) is outside


# ---- marki z własnym sterownikiem: zapisy.settle ---------------------------------------------------------------------------
def settle(s, cel, bylo, now, run, od=20, do=23, covered=lambda m: False):
    want = {"od": NOON.replace(hour=od), "do": NOON.replace(hour=do), "cel": cel}
    return Z.settle(s, [{"rola": "x_soc", "bylo": bylo, "ustaw": cel}], want, {"czas": run}, now, covered, "t")


@pytest.mark.parametrize("bylo,writes", [(88, 0), (87, 1)])
def test_target_change_under_3_percent_is_skipped(bylo, writes):
    s = Store()
    settle(s, 90, bylo, NOON, "a")
    assert len(settle(s, 90, bylo, mins(30), "b")) == writes


def test_plan_that_keeps_wavering_is_written_after_an_hour():
    s, got = Store(), []
    for i in range(7):
        got.append(bool(settle(s, 90, 50, mins(10 * i), i, do=22 + i % 2)))
    assert got == [False] * 6 + [True]


# ---- bateria trzymana, gdy auto ładuje się poza tanim oknem -------------------------------------------------------------------
class CarStore(Store):
    def __init__(self):
        super().__init__()
        self.ev = {}

    def ev_copy(self): return dict(self.ev)
    def snapshot(self): return None
    def ev_update(self, **kw): self.ev.update(kw)


CFG = NS(entities=NS(inverter=INV))


def test_battery_hold_puts_the_previous_current_back():
    c, s = Solis(), CarStore()
    c.v[HOLD] = 50
    EV._hold(c, s, CFG, s.ev_copy(), NOON, None)
    EV._hold(c, s, CFG, s.ev_copy(), mins(1), None)
    EV._release_hold(c, s, CFG, s.ev_copy(), mins(60), None)
    EV._release_hold(c, s, CFG, s.ev_copy(), mins(61), None)
    assert c.sent == [(HOLD, 0), (HOLD, 50)]


def test_battery_hold_keeps_room_for_putting_it_back():
    c, s, notes = Solis(), CarStore(), []
    s.w += [wrote("prad_ladowania_tou", i, mins(-i)) for i in range(1, 4)]
    EV._hold(c, s, CFG, {}, NOON, lambda k, pl, en: notes.append(k))
    assert c.sent == [] and notes == ["auto_limit:2026-12-25"]


# ---- błędy z 0.36.20 ----
@pytest.mark.parametrize("device", ["ev", "eddi"])
def test_failed_charger_or_heater_write_does_not_pause_the_inverter(device):
    c, s = Solis(tou=0), Store()
    s.w += [wrote("inne", 6, mins(-m), stan="blad", urzadzenie=device) for m in (2, 1)]
    auto(c, s, [FULL], NOON)
    assert c.sent == [(TOU, 62.5)]


def test_heater_following_the_sun_is_not_an_inverter_loop():
    s = Store()
    s.w += [wrote("woda_tryb", ("Normal", "Stopped")[i % 2], mins(-60 * i), urzadzenie="eddi") for i in range(5)]
    assert A.loop_detected(s, NOON) is None


def test_control_switched_back_on_after_a_loop_starts_counting_again(tmp_path):
    c, s = Solis(tou=0), RealStore(tmp_path)
    web = {"tryb": "sterowanie", "urzadzenia": {"falownik": True}, "przycisk": True}     # tyle przysyła zakładka Ustawienia
    s.set_control(web)
    for w in flips(5):
        s.add_write(w)
    control(c, s, [FULL], NOON)
    assert s.control["tryb"] == "doradca" and c.sent == []
    s.set_control(web)                                         # użytkownik sprawdził i włączył, jak mówi powiadomienie
    s.set_control(web)                                         # zapis innych ustawień nic tu nie zmienia
    s = RealStore(tmp_path)                                    # restart dodatku też nie
    control(c, s, [], mins(10))
    assert s.control["tryb"] == "sterowanie"
    for w in flips(5, last=300):                               # coś dalej przestawia: nowa pętla znowu wyłącza
        s.add_write(w)
    s.set_control(web)
    control(c, s, [], mins(300))
    assert s.control["tryb"] == "doradca"


def test_battery_is_not_held_when_the_current_cannot_be_read():
    c, s = Solis(), CarStore()
    c.v[HOLD] = "unavailable"
    EV._hold(c, s, CFG, s.ev_copy(), NOON, None)
    EV._release_hold(c, s, CFG, s.ev_copy(), mins(60), None)
    assert c.v[HOLD] != 0


def test_switching_to_trial_releases_the_held_battery(monkeypatch):
    c, s = Solis(), CarStore()
    c.v[HOLD] = 50
    EV._hold(c, s, CFG, s.ev_copy(), NOON, None)
    assert c.v[HOLD] == 0 or pytest.fail("bateria nie była trzymana")
    s.control = {"tryb": "proba", "urzadzenia": {"falownik": True, "ev": True}}
    monkeypatch.setattr(EV, "ev_device", lambda d: {"id": "ev", "encje": {"limit_pradu": "number.ev", "stan": "sensor.ev"}})
    cfg = NS(entities=CFG.entities, cheap_window=(NOON.replace(hour=1).time(), NOON.replace(hour=8).time()), main_fuse_a=0)
    EV.step(c, s, cfg, [], {"sensor.ev": {"state": "charging"}, "number.ev": {"state": "0"}}, {}, mins(30))
    assert c.v[HOLD] == 50
