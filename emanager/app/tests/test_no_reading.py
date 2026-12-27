"""Falownik chwilowo nie podaje wartości albo podaje bzdurę: eManager niczego nie zapisuje w ciemno i niczego nie pokazuje jako NaN."""
import pytest
from test_inverter_writes import CHEAP, INV, Solis, Store, D, giv, win

from domplan.ha import apply as A
from domplan.ha import flow as F
from domplan.ha import zapisy as Z
from domplan.ha.data import _num, pct

DEAD = ["unavailable", "unknown", "nan", "", None]
NOON = D.replace(hour=12)


class Silent(Solis):
    """Falownik, który na odczyt odpowiada tylko tym jednym słowem."""

    def __init__(self, says):
        super().__init__()
        self.says = says

    def state(self, e):
        return {"state": self.says, "attributes": {}}


@pytest.mark.parametrize("says", DEAD)
def test_control_and_button_write_nothing_without_a_reading(says):
    c, s = Silent(says), Store()
    snap = {"czas": "t", "oszczednosc_p": 90, "zmiany": [win("01:00–04:00")]}
    for k in range(6):
        assert A.decide(c, s, INV, snap, CHEAP, NOON.replace(minute=5 * k)) is None
    e = A.apply(c, s, INV, snap, "t", now=NOON, verify=False)
    assert c.sent == [] and e["wynik"] == "blad" and all(r["stan"] == "blad" for r in e["zmiany"])


@pytest.mark.parametrize("says", ["unavailable", "unknown"])
def test_givenergy_writes_nothing_without_a_reading(monkeypatch, says):
    log, store, *_ = giv(monkeypatch, D, 8, D.replace(hour=1), D.replace(hour=8), state=(says,) * 4)
    assert log == [] and store.w == []


def test_button_entity_has_no_reading_and_that_is_fine():
    st = {"time.a": {"state": "01:00:00"}, "button.b": {"state": "unknown"}}
    assert not Z.unread([{"encja": "time.a", "jak": "czas"}, {"encja": "button.b", "jak": "brak"}], st)
    assert Z.unread([{"encja": "time.a", "jak": "czas"}, {"encja": "time.c", "jak": "czas"}], st)


@pytest.mark.parametrize("v", ["nan", "inf", "-inf", "unavailable", None, ""])
def test_not_a_number_is_no_reading(v):
    assert _num(v) is None and pct(v) is None
    assert F.watts({"sensor.x": {"state": v, "attributes": {"unit_of_measurement": "kW"}}}, "sensor.x") is None


@pytest.mark.parametrize("v,ok", [("-500", None), ("999999", None), ("0", 0), ("100", 100), ("57.5", 57.5)])
def test_battery_level_only_from_0_to_100(v, ok):
    assert pct(v) == ok
