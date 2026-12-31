"""Aktualizacja z 0.38.2: pliki w upgrade_from_0_38_2 zapisała prawdziwa wersja 0.38.2, w połowie sprzedaży i w połowie „Ładuj teraz” (bateria wstrzymana).
Nowa wersja ma dokończyć zaczęte, oddać ustawienia falownika, zachować wybory użytkownika i sama niczego nowego nie włączyć."""
import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from house import House, check_screens, config, typical_days
from test_battery_export_house import WIN, M, World

from domplan.ha.store import Store

DANE = Path(__file__).parent / "upgrade_from_0_38_2"


def dom(monkeypatch, tmp_path, co):
    f = tmp_path / co
    shutil.copytree(DANE / co, f)
    s = json.loads((f / "swiat.json").read_text())
    w = World(monkeypatch, block=("17:00", "19:00", 50) if co == "sprzedaz" else ("00:00", "00:00", 50))
    w.v, w.now, w.soc, w.car = s["v"], datetime.fromisoformat(s["now"]), s["soc"], s["car"]
    w.store = Store(f)
    w.boot()
    return w, json.loads((f / "sterowanie.json").read_text())["ustawienia"]


@pytest.mark.parametrize("co", ["sprzedaz", "auto"])
def test_what_was_started_is_finished_and_settings_come_back(monkeypatch, tmp_path, co):
    w, stare = dom(monkeypatch, tmp_path, co)
    c = w.store.control_copy()
    for k, v in stare.items():                                                                         # wybory użytkownika bez zmian
        assert c[k] == v or isinstance(v, dict) and v.items() <= c[k].items(), k
    assert len(w.store.devices["dodatkowe"]) == 2 and w.store.notify["uslugi"] == ["notify.phone"]
    w.run(w.now + 5 * M)
    if co == "sprzedaz":
        assert w.sell_on() and len(w.store.sale_copy()["starty"]) == 1                                # sprzedaż trwa dalej, nie zaczyna się od nowa
    else:
        assert w.v["number.d"] in ("0", "0.0") and float(w.v["number.car"]) == 32
        w.car = False                                                                                  # auto odjechało
    w.run(w.at(20))
    assert [float(w.v[e]) for e in WIN] == [0] * 4 and float(w.v["number.d"]) == 40
    w.run(w.at(23, 59))
    assert [float(w.v[e]) for e in WIN] == [0] * 4 and float(w.v["number.d"]) == 40
    assert not [n for n in w.notes if n.startswith(("axle", "octopus", "auto_petla", "auto_blad"))]


def test_nothing_new_starts_by_itself_and_screens_agree(tmp_path):
    f = tmp_path / "dom"
    shutil.copytree(DANE / "dom", f)
    s = Store(f)
    c = s.control_copy()
    assert c["pamiec"]["wybor"] == "automat" and c["tryb"] == "sterowanie" and c["urzadzenia"]["falownik"]
    assert not c["urzadzenia"]["ev"]                                                                   # Zaptec był tylko odczytywany: sterowanie włącza użytkownik
    assert c["sprzedaz"]["tryb"] == "wyl" and not s.sale_copy().get("axle")
    assert not (c.get("octopus") or {}).get("dolaczaj") and not s.snapshot().get("axle")
    now = datetime(2026, 12, 29, 18, 30, tzinfo=timezone.utc)
    h = House(typical_days(now + timedelta(days=1)), lambda n, d: [2 / 9 if 20 <= i < 29 else 0 for i in range(48)])
    r, snap, out = h.run(now, config("pl"), s)
    assert not check_screens(r, snap, out) and len(s.days) == len(json.loads((DANE / "dom" / "dni.json").read_text()))
    s.set_control({**c, "urzadzenia": {**c["urzadzenia"], "ev": True}})
    assert Store(f).control_copy()["urzadzenia"]["ev"]                                                 # świadomy wybór zostaje po restarcie
