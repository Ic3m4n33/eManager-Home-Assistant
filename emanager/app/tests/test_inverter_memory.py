"""Pamięć falownika (EEPROM): „automat” domyślnie, ochrona z wybranym limitem i powrót do zwykłego okna."""
from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace as NS

import pytest
from house import INV, config
from test_charge_windows import COSY, CFG, H, M, T0, ZWYKLA, Zycie, _reg, blok, zyj  # noqa: F401

from domplan.ha import okna as OK
from domplan.ha import pamiec as PA
from domplan.ha import sterowniki as SW
from domplan.ha.live import run_once
from domplan.ha.store import Store

TANIE = [4, 0, 7, 0]


def dom(wybor="chron", limit=8, tryb="sterowanie", **kw):
    h, s = Zycie(**kw), Store(None)
    s.set_control({**s.control_copy(), "tryb": tryb, "urzadzenia": {"falownik": True}, "pamiec": {"wybor": wybor, "limit": limit}})
    return h, s


def krok(h, s, snap, t, notice=None, states=None):
    h.now = t.replace(tzinfo=timezone.utc)
    return SW.step(h, s, CFG, [], states or h.states(False), snap, t, notice)


def okno(h):
    return [h.v[INV[r]] for r in OK.ROLE]


def plan_dnia(wybor, soc=40.0, uzyte=0, limit=0, brand="solis_modbus", cw=(time(4), time(7)), **kw):
    h = Zycie(soc=soc)
    h.now = T0.replace(tzinfo=timezone.utc)
    ctl = {"tryb": "sterowanie", "urzadzenia": {"falownik": True}, "pamiec": {"wybor": wybor, "limit": limit}}
    return run_once(config(tariff=COSY, cheap_window=cw, inverter_brand=brand), h, h.now, publish=False, archive={},
                    car={"ev": {}, "control": ctl, "zapisy_dzis": uzyte}, **kw)


def poza(r):
    return [p.slot.start for p in r.decision.chosen.plan if p.state.value == "charge" and not 4 <= p.slot.start.hour < 7]


def test_saving_money_is_the_default_and_protection_reaches_the_plan():
    assert Store(None).control_copy()["pamiec"] == {"wybor": "automat", "limit": 8}
    assert PA.czesto(Store(None).control_copy())                      # także Solis planuje „na każdą pogodę”
    r = plan_dnia("chron")
    assert r.kilka_por and not r.okna_toczone and not poza(r)              # plan nie liczy na ładowanie, którego nie będzie
    r = plan_dnia("automat", uzyte=99)                                     # automat nie liczy zapisów
    assert r.okna_toczone and poza(r) and r.czesto
    r = plan_dnia("chron", limit=12)
    assert r.okna_toczone and poza(r) and not r.czesto                     # w limicie przestawia, ale oszczędnie
    r = plan_dnia("chron", limit=12, uzyte=6)                              # limit wyczerpany: jak najmniej
    assert not r.okna_toczone and not poza(r)


def test_no_cheap_window_is_never_locked_out_of_charging():
    r = plan_dnia("chron", cw=(time(0), time(0)))
    assert r.okna_toczone and poza(r)


def test_which_inverters_have_the_choice():
    c = {"pamiec": {"wybor": "chron", "limit": 12}}
    def w(brand, dotyczy=True):
        return PA.widok(config(tariff=COSY, cheap_window=(time(4), time(7)), inverter_brand=brand), c, 0, dotyczy, None)
    assert w("solis_modbus")["wybierz"] and w("solax_modbus")["skad"] == "producent"
    assert w("huawei_solar")["wybierz"] and w("huawei_solar")["rodzaj"] == "nieznana"         # nie wiemy = jak ograniczona
    deye = w("deye_solarman")                                             # duża pamięć, ale dane są sprzeczne: właściciel też może ją chronić
    assert deye["wybierz"] and deye["rodzaj"] == "duza" and deye["sprzeczne"] and deye["wlasny"] and w("givenergy_givtcp")["wybierz"] and not w("solis_modbus")["wlasny"]
    assert not PA.wiecej(NS(inverter_brand="deye_solarman", cheap_window=(time(4), time(7))), c, 99)
    for brand in ("deye_solarman", "givenergy_givtcp"):
        assert poza(plan_dnia("automat", uzyte=99, brand=brand)) and not poza(plan_dnia("chron", limit=12, uzyte=6, brand=brand)) and not poza(plan_dnia("chron", brand=brand))
    assert not w("solis_modbus", False)["wybierz"] and w("tesla_powerwall") is None
    m = PA.widok(CFG, {"pamiec": {"wybor": "chron", "limit": 12}}, 5, True, {"dni": 7, "zysk_p": 5.4, "zapisy": 10.0, "zapisy_chron": 0})
    assert m["limit_lata_od"] == 2.3 and w("huawei_solar")["limit_lata_od"] is None
    assert m["wyczerpany"] and m["pomiar"]["lata_od"] == 2.7 and m["pomiar"]["lata_do"] == 27.4


@pytest.mark.parametrize("x", [None, 5, {"wybor": "zle", "limit": 999}, {"limit": "12"}, {"wybor": "wiecej"}, {"limit": True}])
def test_bad_settings_mean_the_default(x):
    assert PA.normal(x) == {"wybor": "automat", "limit": 8}


def test_daily_limit_gives_the_usual_window_back():
    h, s = dom(limit=8, soc=30)
    said = []
    t = T0 + 90 * M
    while t < T0 + 11 * H * 2:                                             # plan co 30 minut chce czegoś innego
        k = (t.hour * 2 + t.minute // 30) * H
        a = T0.replace(hour=0) + k + H
        krok(h, s, {**blok(a, a + 3 * H, 90, T0), "czas": t.strftime("%Y-%m-%dT%H:%M")}, t, lambda *x: said.append(x[0]))
        t += 5 * M
    assert okno(h) == TANIE and 4 < len(h.calls) <= 8                      # nigdy ponad limit i na koniec zwykłe godziny
    assert sum(x.startswith("auto_limit") for x in said) >= 1


def test_choosing_protection_or_a_new_tariff_puts_the_window_back():
    h, s = dom(limit=20)
    krok(h, s, blok(T0 + 2 * H, T0 + 6 * H, 90), T0)
    assert okno(h) == [13, 0, 15, 0]
    s.set_control({**s.control_copy(), "pamiec": {"wybor": "chron", "limit": 0}})
    krok(h, s, {**blok(T0, T0, 90), "okna_toczone": False}, T0 + 70 * M)
    assert okno(h) == [13, 0, 15, 0]                                       # trwające ładowanie kończy się spokojnie
    for k in range(180, 190):
        krok(h, s, {**blok(T0, T0, 90), "okna_toczone": False}, T0 + k * M)
    assert okno(h) == TANIE
    n = len(h.calls)
    for k in range(190, 900, 10):
        krok(h, s, {**blok(T0, T0, 90), "okna_toczone": False}, T0 + k * M)
    assert len(h.calls) == n


def test_window_is_not_returned_blind_or_against_the_user():
    h, s = dom(limit=20)
    krok(h, s, blok(T0 + 2 * H, T0 + 6 * H, 90), T0)
    s.set_control({**s.control_copy(), "pamiec": {"wybor": "chron", "limit": 20}})
    n, plain = len(h.calls), {**blok(T0, T0, 90), "okna_toczone": False}
    bad = {**h.states(False), INV[OK.ROLE[0]]: {"state": "unavailable", "attributes": {}}}
    krok(h, s, plain, T0 + 4 * H * 2, states=bad)
    assert len(h.calls) == n                                               # falownik nie odpowiada: czekamy na odczyt
    s.set_control({**s.control_copy(), "tryb": "doradca"})
    krok(h, s, plain, T0 + 4 * H * 2 + M)
    assert len(h.calls) == n                                               # Doradca niczego nie zapisuje
    s.set_control({**s.control_copy(), "tryb": "sterowanie"})
    krok(h, s, plain, T0 + 4 * H * 2 + 2 * M)
    assert okno(h) == TANIE


def test_a_wish_beats_protection():
    """Bateria pełna na godzinę: użytkownik prosi o to sam, więc okno przestawia się także przy ochronie pamięci."""
    cfg = config(tariff=ZWYKLA, cheap_window=(time(1), time(8)), inverter_brand="solis_modbus")
    c = {"tryb": "sterowanie", "urzadzenia": {"falownik": True}, "pamiec": {"wybor": "chron", "limit": 12}}
    assert OK.toczy(cfg, c, [], True, False) and not OK.toczy(cfg, c, [(T0, 1.0), (T0 + H, 30.0)], False, False)
    h, s = dom("chron")
    snap = {**blok(T0, T0 + 4 * H, 90), "okna_zyczenie": True}
    assert krok(h, s, snap, T0)["stan"] == "zapis" and okno(h) == [12, 0, 14, 0]
