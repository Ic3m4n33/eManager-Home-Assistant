"""Pompa ciepła na stronie głównej: moc, temperatura i tryb; bez czujnika mocy też się pokazuje."""
from types import SimpleNamespace

from domplan.ha import flow as FL

CFG = SimpleNamespace(lang="en", entities=SimpleNamespace(pv_power="s.pv", load_power="s.l", soc="s.soc", inverter={}))
ST = {k: {"state": v, "attributes": {"unit_of_measurement": u}} for k, v, u in (
    ("s.pv", "0", "W"), ("s.l", "2500", "W"), ("s.soc", "57", "%"), ("s.p", "1.65", "kW"), ("s.f", "38.4", "°C"),
    ("s.w", "47", "°C"), ("s.m", "heat", None), ("s.bad", "unavailable", None))}


def pump(**e):
    out = FL.compute(ST, CFG, [{"id": "hp", "kategoria": "pompa_ciepla", "marka": "inny", "encje": e}])["urzadzenia"]
    return out[0] if out else None


def test_power_temperature_and_mode():
    x = pump(moc="s.p", temp_zasilania="s.f", temperatura="s.w", tryb="s.m")
    assert (x["w"], x["temp"], x["temp_co"], x["tryb"]) == (1650, 38.4, "zasilanie", "heat")


def test_without_power_sensor():
    x = pump(temperatura="s.w", temp_zasilania="s.bad")
    assert x["w"] is None and (x["temp"], x["temp_co"]) == (47, "woda") and "tryb" not in x


def test_nothing_readable_is_not_shown():
    assert pump(temp_zasilania="s.bad", tryb="s.bad") is None
