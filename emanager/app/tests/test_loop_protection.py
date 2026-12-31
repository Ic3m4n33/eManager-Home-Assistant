"""„Automat” nie ma dziennego limitu zapisów: pilnuje go zabezpieczenie przed pętlą. Po pętli wracają zwykłe tanie godziny, Sterowanie działa dalej."""
from datetime import timedelta, timezone

import pytest
from test_charge_windows import CFG, H, M, T0, Zycie, _reg, blok  # noqa: F401
from test_inverter_memory import TANIE, dom, krok, okno, plan_dnia, poza

from domplan.ha import apply as AP
from domplan.ha import okna as OK
from domplan.ha import pamiec as PA
from domplan.ha import sterowniki as SW
from domplan.ha import zapisy as ZP
from domplan.ha.store import Store

PLAN = {"za_planem": True, "zwykle_okno": True, "kilka_por": True}


def wpis(s, t, okno, ident):
    s.add_write({"id": ident, "czas": t.strftime("%Y-%m-%dT%H:%M:%S"), "zrodlo": "auto", "sterownik": OK.NAZWA, "okno": okno, "wynik": "ok",
                 "zmiany": [{"rola": "ladowanie_start_minuta", "encja": "number.sm", "ustaw": 0, "stan": "potwierdzone"}]})


def tam_i_z_powrotem(s, t, ile=5):
    for k in range(ile):
        wpis(s, t - (ile - k) * 30 * M, ["13:00–14:00", "15:00–16:00"][k % 2], f"{t:%d%H%M}-{k}")


def po_petli(limit=8, wybor="automat", **kw):
    """Solis z pętlą w dzienniku; krok sterownika ją wykrywa. → (dom, store, powiadomienia, plan)"""
    h, s = dom(wybor, limit, soc=30, window=(13, 0, 14, 0), **kw)
    tam_i_z_powrotem(s, T0)
    said, snap = [], {**blok(T0, T0 + 6 * H, 90), **PLAN}
    assert krok(h, s, snap, T0, lambda *x: said.append(x))["stan"] == "petla"
    return h, s, said, snap


def test_loop_puts_the_usual_hours_back_and_control_stays_on():
    h, s, said, snap = po_petli()
    c = s.control_copy()
    assert c["tryb"] == "sterowanie" and PA.pauza(c, T0 + M) and s.wake.is_set()       # auto, woda i bezpiecznik działają dalej
    assert len(said) == 1 and said[0][0].startswith("auto_petla") and "24 h" in said[0][1] and "24 h" in said[0][2]
    for k in range(1, 4 * 60):                                            # nawet stary plan i życzenie nie przestawią okna
        krok(h, s, {**snap, "okna_zyczenie": True, "czas": (T0 + k // 30 * H).strftime("%Y-%m-%dT%H:%M")}, T0 + k * M, lambda *x: said.append(x))
    assert okno(h) == TANIE and sum(x[0].startswith("auto_petla") for x in said) == 1 and s.control_copy()["tryb"] == "sterowanie"
    n = len(h.calls)
    krok(h, s, {**snap, "czas": "x"}, T0 + timedelta(hours=23))
    assert len(h.calls) == n
    later = T0 + timedelta(hours=25)                                      # po dobie „automat” wraca do pracy
    assert not PA.pauza(s.control_copy(), later) and PA.wiecej(CFG, s.control_copy(), now=later)
    assert krok(h, s, {**blok(later, later + 4 * H, 90, later), **PLAN}, later)["stan"] == "zapis"


def test_no_reading_during_the_pause_writes_nothing_blind():
    h, s, _, snap = po_petli()
    zle = {**h.states(False), "number.sh": {"state": "unavailable", "attributes": {}}}
    for k in range(1, 120):
        krok(h, s, {**snap, "czas": str(k // 30)}, T0 + k * M, states=zle)
    assert not h.calls
    for k in range(120, 300):
        krok(h, s, {**snap, "czas": str(k // 30)}, T0 + k * M)
    assert okno(h) == TANIE


def test_second_loop_during_the_pause_switches_control_off():
    h, s, said, snap = po_petli()
    assert AP.loop_detected(s, T0 + M, snap) is None                       # to, co było przed przerwą, już się nie liczy
    tam_i_z_powrotem(s, T0 + 5 * H)
    said.clear()
    for k in range(90):
        krok(h, s, {**snap, "czas": str(k // 30)}, T0 + 5 * H + k * M, lambda *x: said.append(x))
    c = s.control_copy()
    assert c["tryb"] == "doradca" and c["petla"] and "pauza_petli" not in c and sum(x[0].startswith("auto_petla") for x in said) == 1


def test_many_different_changes_are_a_loop_too():
    s = Store(None)
    s.set_control({**s.control_copy(), "tryb": "sterowanie"})
    for k in range(AP.LOOP_CHANGES - 1):
        wpis(s, T0 + k * 20 * M, f"{k}", str(k))
    now = T0 + 5 * 60 * M
    assert AP.loop_detected(s, now, PLAN) is None
    wpis(s, now, "x", "x")
    assert AP.loop_detected(s, now, PLAN)["rola"] == "wiele" and AP.loop_detected(s, now, {}) is None


def test_without_usual_hours_control_goes_off_as_before():
    for snap in ({}, {"za_planem": True, "zwykle_okno": False}, {"za_planem": False, "zwykle_okno": True}):
        s = Store(None)
        s.set_control({**s.control_copy(), "tryb": "sterowanie"})
        AP.petla(s, T0, {"rola": "okno", "zapisy": 5}, None, snap)
        assert s.control_copy()["tryb"] == "doradca"


def test_pause_survives_settings_and_restart(tmp_path):
    s = Store(tmp_path)
    s.set_control({**s.control_copy(), "tryb": "sterowanie", "urzadzenia": {"falownik": True}})
    AP.petla(s, T0, {"rola": "okno", "zapisy": 5}, None, PLAN)
    c = {k: v for k, v in s.control_copy().items() if k != "pauza_petli"}      # tak zapisuje ekran ustawień
    s.set_control({**c, "pamiec": {"wybor": "chron", "limit": 12}})
    assert PA.pauza(s.control_copy(), T0 + H) and PA.pauza(Store(tmp_path).control_copy(), T0 + H)
    s.set_control({**c, "tryb": "doradca"})
    s.set_control({**c, "tryb": "sterowanie"})
    assert not PA.pauza(s.control_copy(), T0 + H)                          # użytkownik włączył od nowa


@pytest.mark.parametrize("brand", ["solis_modbus", "deye_solarman", "givenergy_givtcp"])
def test_plan_knows_about_the_pause(brand, monkeypatch):
    p = {"od": T0.strftime("%Y-%m-%dT%H:%M"), "do": (T0 + 48 * H).strftime("%Y-%m-%dT%H:%M")}
    assert poza(plan_dnia("automat", brand=brand))
    monkeypatch.setattr(PA, "pauza", lambda c, now: p if now else None)
    r = plan_dnia("automat", brand=brand)
    assert not poza(r) and not r.za_planem and not r.okna_toczone


def test_own_drivers_wait_for_the_safe_plan(monkeypatch):
    s = Store(None)
    s.set_control({**s.control_copy(), "tryb": "sterowanie", "urzadzenia": {"falownik": True}})
    AP.petla(s, T0, {"rola": "okno", "zapisy": 5}, None, PLAN)
    h = Zycie()
    h.now = T0.replace(tzinfo=timezone.utc)
    deye = type(CFG)(**{**CFG.__dict__, "inverter_brand": "deye_solarman"})
    assert SW.step(h, s, deye, [], h.states(), {**blok(T0, T0 + H, 90), "okna_toczone": False, **PLAN}, T0 + M) == {"stan": "petla"} and not h.calls


def test_many_writes_warning_follows_the_choice():
    s = Store(None)
    for wybor, limit, kilka, prog in (("automat", 8, True, None), ("chron", 20, True, 20), ("chron", 0, True, 10), ("automat", 8, False, 10)):
        s.set_control({**s.control_copy(), "pamiec": {"wybor": wybor, "limit": limit}})
        s.latest = {"kilka_por": kilka}
        assert ZP.stats(s, T0, "solis_modbus")["prog"] == prog
    s.set_control({**s.control_copy(), "pamiec": {"wybor": "automat"}})
    s.latest = {"kilka_por": True}
    for k in range(30):
        wpis(s, T0 - k * M, str(k), str(k))
    assert ZP.warn(s, T0, "solis_modbus", lambda *a: pytest.fail("automat nie ostrzega")) is False


def test_usual_hours_return_before_the_night_even_if_the_last_window_is_for_tomorrow():
    h, s = dom("automat", soc=30, window=(13, 0, 14, 0))
    t = T0 + 5 * H                                                       # 14:30: okno 13–14 odbyłoby się dopiero jutro
    tam_i_z_powrotem(s, t)
    for k in range(120):
        krok(h, s, {**blok(t, t + 6 * H, 90), **PLAN, "czas": str(k // 30)}, t + k * M)
    assert s.control_copy()["tryb"] == "sterowanie" and okno(h) == TANIE
