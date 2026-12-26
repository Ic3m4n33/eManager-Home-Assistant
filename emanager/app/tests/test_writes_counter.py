"""licznik zapisów do falownika od początku i archiwum starszych wpisów dziennika."""
import json
from datetime import datetime, timedelta

from domplan.ha.store import Store


def _w(i, t, src="auto", dev="falownik", rows=({"stan": "potwierdzone"}, {"stan": "pominiete"})):
    return {"id": str(i), "czas": t.strftime("%Y-%m-%dT%H:%M:%S"), "zrodlo": src, "urzadzenie": dev, "zmiany": [dict(r) for r in rows]}


def test_counter_keeps_everything_beyond_the_500_log(tmp_path):
    st, t0 = Store(tmp_path), datetime(2026, 11, 1, 3, 0)
    for i in range(505):
        st.add_write(_w(i, t0 + timedelta(hours=3 * i)))
    end = t0 + timedelta(hours=3 * 505)
    st.add_write(_w("e", end, src="zewnetrzna", rows=({"stan": "zewnetrzna"},)))
    st.add_write(_w("ev", end, dev="ev"))                      # ładowarka nie liczy się do pamięci falownika
    day = end.strftime("%Y-%m-%d")
    s = st.writes_stats(day)
    assert len(st.writes) == 500
    assert len((tmp_path / "zapisy_archiwum.jsonl").read_text().splitlines()) == 7
    assert s["total"] == 505 and s["since"] == "2026-11-01" and s["outside_total"] == 1 and s["outside_today"] == 1
    assert Store(tmp_path).writes_stats(day)["total"] == 505   # po restarcie
    assert "zapisy_licznik.json" in Store.BACKUP_FILES


def test_counter_starts_from_an_existing_log(tmp_path):
    t0 = datetime(2026, 12, 1, 3, 0)
    (tmp_path / "zapisy.json").write_text(json.dumps([_w(i, t0 + timedelta(days=i)) for i in range(3)]))
    st = Store(tmp_path)
    assert st.writes_stats("2026-12-03") == {"today": 1, "total": 3, "since": "2026-12-01", "avg_7_days": 1.0,
                                             "avg_30_days": 1.0, "outside_today": 0, "outside_total": 0}
