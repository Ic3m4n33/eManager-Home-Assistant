"""W nocy „Nadwyżka słońca” i „Ciepła woda” nie mają o czym mówić (31.12.2026, 22:47: „panele nie dają teraz prądu” na dwóch kartach).
Rano wracają same, a przy awarii w dzień i przy kłopotach z Eddi karta jest zawsze."""
from datetime import datetime, timedelta

import pytest

from domplan.ha import rozdzielacz as RZ
from domplan.ha.flow import noc
from test_no_sun_texts import krok
from test_solar_surplus import SEL, Rig, flow

NIGHT, DAY = {"ciemno": True, "slonce_znane": True}, {"ciemno": False, "slonce_znane": True}
H22, H12, H7 = (datetime(2026, 12, 31, h, 47) for h in (22, 12, 7))


@pytest.mark.parametrize("light, pv, now, byla, want", [
    (NIGHT, 0, H22, False, True), (NIGHT, None, H22, False, True),                 # noc, także gdy falownik śpi
    (NIGHT, 20, H7, True, True), (NIGHT, 60, H7, True, False), (DAY, 0, H7, True, False),      # świt: raz, bez migania
    (NIGHT, 300, H22, False, False),                                              # lato: słońce nisko, a panele jeszcze pracują
    (DAY, 0, H12, False, False), (DAY, None, H12, False, False),                    # w południe 0 W albo brak odczytu to możliwa awaria
    ({}, 0, H12, False, False), ({}, 0, H22, False, True)])                         # bez encji słońca: tylko późna noc
def test_what_counts_as_night(light, pv, now, byla, want):
    assert noc({"pv": pv, **light}, now, byla) is want


def test_surplus_card_knows_it_is_night_and_still_gives_nothing_away():
    n, d = krok({**flow(0, 271, 0), **NIGHT}), krok({**flow(0, 271, 0), "pv_znane": False, **DAY})
    assert n["noc"] and not d["noc"] and d["stan"] == "brak_pv"
    assert n["przydzial"]["auto_w"] == 0 and n["przydzial"]["pula_w"] == 0


def test_eddi_night_and_faults():
    r = Rig()
    r.run({**flow(0, 271, 0), **NIGHT}, 5)
    assert r.store.eddi_copy()["noc"] and not r.store.eddi_copy()["blad"]
    r.run({**flow(0, 271, 0), **DAY}, 2)
    assert not r.store.eddi_copy()["noc"]
    r.cur = "unavailable"
    r.run({**flow(0, 271, 0), **NIGHT}, 3)
    assert r.store.eddi_copy()["stan"] != "niedostepna"                             # mignięcie połączenia
    r.run({**flow(0, 271, 0), **NIGHT}, 5)
    assert r.store.eddi_copy()["stan"] == "niedostepna"
    r.cur = "Stopped"
    r.run({**flow(0, 271, 0), **NIGHT}, 1)
    assert r.store.eddi_copy()["stan"] == "czeka"


def test_eddi_that_ignores_commands_is_a_fault_until_it_obeys():
    r = Rig("Normal")

    def glucha(*_a, **_k):
        raise RuntimeError("nie działa")
    ok, r.set_select = r.set_select, glucha
    r.run({**flow(0, 2800, 0, heater=2500), **NIGHT}, 8)
    assert r.store.eddi_copy()["blad"]
    r.set_select = ok
    r.run({**flow(0, 300, 0), **NIGHT}, 3)
    assert r.cur == "Stopped" and not r.store.eddi_copy()["blad"]
