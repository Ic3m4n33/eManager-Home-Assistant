"""„Popraw” przy brakującej prognozie słońca otwiera pole, w którym jest ta encja."""
from domplan.ha.diagnostics import _missing_forecast
from domplan.i18n import t as tx

DEVS = [{"id": "pogoda", "encje": {"pogoda": "weather.home", "solcast_dzis": "sensor.pv_today", "solcast_jutro": "sensor.pv_today_2"}}]


def test_points_at_the_field_with_the_missing_entity():
    for lang in ("pl", "en"):
        assert _missing_forecast(tx("w.solcast_missing", lang, entity="sensor.pv_today_2"), DEVS) == {"urzadzenie": "pogoda", "pole": "solcast_jutro"}
    assert _missing_forecast(tx("w.solcast_missing", "en", entity="sensor.other"), DEVS) is None


def test_battery_charging_check_shows_the_current_set_on_the_inverter():
    from datetime import datetime, timezone

    from house import INV, House, config, typical_days

    from domplan.ha.diagnostics import checks
    from domplan.ha.store import Store

    now = datetime(2026, 12, 26, 19, 24, tzinfo=timezone.utc)
    house = House(typical_days(now), lambda n, d: [0.0] * 48)
    house.now = now
    states, cfg = house.states(), config(inverter_ac_w=3300, grid_charge_max_w=3300)

    def text(lang="en", **v):
        for k, x in v.items():
            states[INV[k]]["state"] = x
        rows = checks(Store(None), cfg, [], {}, states, None, now)["kontrole"]
        return next(r["opis"][lang] for r in rows if r["tytul"]["en"] == "Battery charging")

    for volts in ("51.2", "52.1", "52.9", "54"):                       # liczba nie zależy od napięcia baterii
        assert "allows 62.5 A" in text(napiecie_baterii=volts, bms_limit_ladowania="80")
        assert "62,5 A" in text("pl")
    assert "less than the inverter (62.5 A)" in text(bms_limit_ladowania="40")
    assert "allows 41 A" in text(bms_limit_ladowania="80", napiecie_baterii="80")     # tu naprawdę ogranicza moc falownika
