"""Temperatura dwóch baterii: odczyt na kafelek „Bateria”, para czujników i propozycje spoza falownika."""
from types import SimpleNamespace

from domplan.ha import devices as DV
from domplan.ha import flow as FL

T1, T2 = "sensor.g3_temperature_max", "sensor.g3_temperature_max_2"


def temps(a="12.8", b="12.4", **inv):
    st = {"s.pv": {"state": "0"}, "s.l": {"state": "500"}, "s.soc": {"state": "96"}, T1: {"state": a}, T2: {"state": b}}
    cfg = SimpleNamespace(lang="pl", entities=SimpleNamespace(pv_power="s.pv", load_power="s.l", soc="s.soc", inverter=inv))
    return FL.compute(st, cfg, [])["temp_baterii"]


def test_both_batteries():
    assert temps(temperatura_baterii=T1, temperatura_baterii_2=T2) == [{"nr": 1, "c": 12.8}, {"nr": 2, "c": 12.4}]


def test_one_or_none_connected():
    assert temps(temperatura_baterii=T1) == [{"nr": 1, "c": 12.8}]
    assert temps() == []


def test_unavailable_sensor_keeps_its_place():
    both = dict(temperatura_baterii=T1, temperatura_baterii_2=T2)
    assert temps(a="unavailable", **both) == [{"nr": 1, "c": None}, {"nr": 2, "c": 12.4}]
    assert temps(a="unavailable", b="unknown", **both) == []


def ent(eid, dev="g3", unit="°C", name="Bateria PowerBox"):
    return {"id": eid, "domena": eid.split(".")[0], "nazwa": name, "jednostka": unit, "stan": "12", "urzadzenie": dev, "platforma": "mqtt"}


def test_pair_only_when_certain():
    assert DV.second_battery(T1, [ent(T1), ent(T2)]) == T2
    assert DV.second_battery(T1, [ent(T1), ent(T2, dev="inne")]) is None      # „_2” z innego urządzenia to nie druga bateria
    assert DV.second_battery(T2, [ent(T1), ent(T2)]) is None
    a, b = "sensor.battery_1_temperature", "sensor.battery_2_temperature"
    assert DV.second_battery(a, [ent(a, "x"), ent(b, "y")]) == b


def test_second_is_suggested_never_guessed():
    r = DV.detect("falownik", "inny", [ent(T1), ent(T2)])
    assert r["encje"]["temperatura_baterii_2"] is None and {T1, T2} <= set(r["kandydaci"]["temperatura_baterii_2"])


def test_second_battery_connects_itself_right_after_the_update():
    """Zaraz po starcie interfejs nie wczytał jeszcze rejestru HA – parę baterii i tak trzeba rozpoznać."""
    from domplan.ha.config import LiveConfig
    from domplan.ha.live import Runner
    from domplan.ha.store import Store

    reg = {T1: {"platforma": "dyness", "urzadzenie": "g3"}, T2: {"platforma": "dyness", "urzadzenie": "g3"}}
    st = {T1: {"state": "12.8", "attributes": {"unit_of_measurement": "°C"}}, T2: {"state": "12.4", "attributes": {"unit_of_measurement": "°C"}}}
    client = SimpleNamespace(states=lambda: st, registry=lambda: reg)
    store = Store(None)
    store.set_devices({"rdzen": {"falownik": {"marka": "solis_esphome", "encje": {"temperatura_baterii": T1}}}, "dodatkowe": []}, False)
    base = LiveConfig.from_dict({"home_assistant": {"url": "http://x", "token": "x"}})
    cfg = lambda: DV.apply_overrides(base, store.devices_copy())      # noqa: E731
    from domplan.ha import drivers as DRV
    from domplan.ha import sterowniki as SW
    old, old_t = DRV.REG, dict(SW._REG)
    DRV.set_registry({}), SW._REG.update(t=-1e9, v={})
    try:
        Runner(cfg(), client, 30, publish=False, store=store, log=lambda m: None, cfg_factory=cfg)._autofill()
    finally:
        DRV.set_registry(old), SW._REG.update(old_t)
    assert store.devices_copy()["rdzen"]["falownik"]["encje"]["temperatura_baterii_2"] == T2
