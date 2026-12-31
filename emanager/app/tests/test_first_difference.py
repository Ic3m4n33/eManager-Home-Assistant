"""„Plan różni się od obecnych ustawień”: poziom na koniec nocnego ładowania, a nie po jego pierwszej półgodzinie
(31.12.2026: karta pisała „70% zamiast 73%”, choć obecne ustawienia ładowały baterię do pełna)."""
from datetime import datetime, timedelta, timezone

import pytest
from house import House, config, typical_days

from domplan.ha.live import next_change_text

NOW = datetime(2026, 12, 26, 20, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("sun", [12.0, 16.0])
def test_difference_is_the_level_at_the_end_of_the_night(sun):
    fc = [sun / 9 if 20 <= i < 29 else 0.0 for i in range(48)]
    house = House(typical_days(NOW + timedelta(days=1)), lambda now, day: fc, socs={NOW.replace(tzinfo=None, minute=0): 66.0})
    r, s, out = house.run(NOW, config())
    nc, options = r.next_change_data, {o["klucz"]: o for o in s["decyzja"]["opcje"]}
    chosen = next(o for o in options.values() if o["wybrana"])
    assert chosen["klucz"] != "current_settings" and "01:00" <= nc["godz"] < "08:00"                  # inaczej ten test niczego nie sprawdza
    assert abs(nc["py"] - options["current_settings"]["noc_proc"]) <= 1 and nc["py"] >= 95
    assert abs(nc["px"] - s["noc"]["cel_proc"]) <= 1 and nc["px"] < nc["py"] - 5
    for lang, word in (("pl", "zamiast"), ("en", "instead of")):                            # to samo zdanie: Plan, czujniki i dziennik
        assert f"{nc['px']}% {word} {nc['py']}%" in next_change_text(nc, lang)
    assert f"{nc['py']}%" in str(out["sensor.emanager_decision"])
