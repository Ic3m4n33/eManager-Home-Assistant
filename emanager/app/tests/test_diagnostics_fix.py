"""„Popraw” przy brakującej prognozie słońca otwiera pole, w którym jest ta encja."""
from domplan.ha.diagnostics import _missing_forecast
from domplan.i18n import t as tx

DEVS = [{"id": "pogoda", "encje": {"pogoda": "weather.home", "solcast_dzis": "sensor.pv_today", "solcast_jutro": "sensor.pv_today_2"}}]


def test_points_at_the_field_with_the_missing_entity():
    for lang in ("pl", "en"):
        assert _missing_forecast(tx("w.solcast_missing", lang, entity="sensor.pv_today_2"), DEVS) == {"urzadzenie": "pogoda", "pole": "solcast_jutro"}
    assert _missing_forecast(tx("w.solcast_missing", "en", entity="sensor.other"), DEVS) is None


def test_battery_charging_check_uses_the_power_set_for_this_inverter():
    from house import INV, House, config, typical_days
    from datetime import datetime, timezone

    from domplan.ha.diagnostics import checks
    from domplan.ha.store import Store

    now = datetime(2026, 12, 26, 19, 24, tzinfo=timezone.utc)
    house = House(typical_days(now), lambda n, d: [0.0] * 48)
    house.now = now
    states = house.states()
    for limit, want in (("80", "~62 A (≈3.3 kW)"), ("40", "From 80% charge this is normal")):
        states["sensor.bms"]["state"] = limit
        rows = checks(Store(None), config(inverter_ac_w=3300, grid_charge_max_w=3300), [{"id": "f", "kategoria": "falownik", "encje": INV}], {}, states, None, now)
        assert any(want in r["opis"]["en"] for r in rows["kontrole"]), [r["opis"]["en"] for r in rows["kontrole"]]
