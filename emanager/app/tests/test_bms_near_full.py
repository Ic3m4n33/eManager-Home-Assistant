"""Prawie pełna bateria: BMS ścina prąd ładowania, ale plan na noc ma liczyć z normalną mocą."""
from domplan.ha.live import bms_limits_w

INV = {"napiecie_baterii": "sensor.v", "bms_limit_ladowania": "sensor.a"}
STATES = {"sensor.v": {"state": "52.8"}, "sensor.a": {"state": "40"}}


def test_near_full_battery_does_not_slow_the_night_plan():
    for soc in (80, 85, 89, 95, 100):
        assert "max_charge_w" not in bms_limits_w(INV, STATES, soc)


def test_low_limit_on_a_half_empty_battery_still_counts():
    assert bms_limits_w(INV, STATES, 50)["max_charge_w"] == 2112


def test_home_assistant_entities_show_the_played_battery_level():
    """Przy „zostaw ustawienia” encja pokazywała cel (100%) już w pierwszej godzinie ładowania."""
    import inspect

    from domplan.ha import live
    for fn in (live._publish, live._publish_en):
        assert "r.played or d.chosen.plan" in inspect.getsource(fn)
