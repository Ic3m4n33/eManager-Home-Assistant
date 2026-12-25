"""„Popraw” przy brakującej prognozie słońca otwiera pole, w którym jest ta encja."""
from domplan.ha.diagnostics import _missing_forecast
from domplan.i18n import t as tx

DEVS = [{"id": "pogoda", "encje": {"pogoda": "weather.home", "solcast_dzis": "sensor.pv_today", "solcast_jutro": "sensor.pv_today_2"}}]


def test_points_at_the_field_with_the_missing_entity():
    for lang in ("pl", "en"):
        assert _missing_forecast(tx("w.solcast_missing", lang, entity="sensor.pv_today_2"), DEVS) == {"urzadzenie": "pogoda", "pole": "solcast_jutro"}
    assert _missing_forecast(tx("w.solcast_missing", "en", entity="sensor.other"), DEVS) is None
