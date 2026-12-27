"""Główne liczby przez całą dobę, przeliczane co pół godziny jak w prawdziwym dodatku: nic nie skacze bez powodu,
a wszystkie ekrany zgadzają się ze sobą. Do uruchomienia przed KAŻDYM wydaniem (razem z test_screen_jumps.py).

Pogoda i zużycie są codziennie takie same, więc jedynym powodem zmiany jest to, że bateria pracuje, a okno 48 h się przesuwa."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from house import H, House, check_screens, config, typical_days

from domplan.ha.live import LiveError

MIDNIGHT = datetime(2026, 12, 26, tzinfo=timezone.utc)
# dom: (słońce kWh/dobę, zużycie kWh/dobę, okno ładowania w falowniku). Falownik robi to, co radzi plan: zimą ładuje w nocy, latem nie.
HOMES = {"zima": (2.0, 16.0, (1, 8)), "mroz": (0.5, 24.0, (1, 8)), "lato": (22.0, 12.0, (1, 1))}


def minutes(hhmm):
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


def day(sun, use, window, start=MIDNIGHT):
    fc = [sun / 9 if 20 <= i < 29 else 0.0 for i in range(48)]
    h, rows, bad = House(typical_days(start + timedelta(days=1), sun=sun, use=use), lambda now, d0: fc, window=window), [], []
    for k in range(49):                                  # 00:01, 00:31 … 00:01 następnego dnia
        r, s, out = h.run(start + k * H + timedelta(minutes=1), config())
        bad += check_screens(r, s, out)
        ch = next(o for o in s["decyzja"]["opcje"] if o["wybrana"])
        rows.append({"o": s["czas"][11:16], "plan": ch["klucz"], "koszt": ch["oczekiwany_p"], "zly_dzien": ch["najgorszy_p"],
                     "oszczednosc": s["oszczednosc_p"], "bateria": s["teraz"]["bateria"], "pelna": (s["noc"] or {}).get("pelna_o"),
                     "koniec_dnia": s["koszt_dzis"]["koniec_dnia_p"], "jutro": s["koszt_dzis"]["jutro_p"]})
    return rows, bad


# największa dopuszczalna zmiana między przeliczeniami (pensy; bateria w punktach %)
MOST = {"koszt": 55, "zly_dzien": 60, "oszczednosc": 15, "bateria": 12, "koniec_dnia": 15, "jutro": 15}


@pytest.mark.parametrize("home", HOMES)
def test_numbers_do_not_jump_through_the_day(home):
    rows, bad = day(*HOMES[home])
    assert bad == []
    wrong = []
    for a, b in zip(rows, rows[1:]):
        new_day = b["o"] < a["o"]                        # o północy „dziś” i „jutro” to już inne dni
        for k, most in MOST.items():
            if a[k] is None or b[k] is None or (new_day and k in ("koniec_dnia", "jutro")):
                continue
            if abs(b[k] - a[k]) > most:
                wrong.append(f"{a['o']} → {b['o']}: {k} {a[k]} → {b[k]}")
        if a["pelna"] and b["pelna"] and minutes(b["o"]) // 30 != 16:          # od 08:00 karta mówi już o następnej nocy
            if abs(minutes(a["pelna"]) - minutes(b["pelna"])) > 30:
                wrong.append(f"{b['o']}: pełna o {a['pelna']} → {b['pelna']}")
    assert wrong == []
    changes = [(b["o"], a["plan"], b["plan"]) for a, b in zip(rows, rows[1:]) if a["plan"] != b["plan"]]
    assert len(changes) <= 2, changes


class Broken(House):
    """Jeden czujnik od sześciu godzin podaje bzdurę."""
    fault = (None, None)

    def states(self):
        st, (e, v) = super().states(), self.fault
        if e:
            st[e] = {**st[e], "state": v, "attributes": {} if e == "sensor.s1" else st[e]["attributes"]}
        return st

    def history(self, ids, a, b):
        r, (e, v) = super().history(ids, a, b), self.fault
        if e in r:
            r[e] = [(t, x if t < self.now - timedelta(hours=6) else v) for t, x in r[e]]
        return r


@pytest.mark.parametrize("value", ["nan", "-500", "999999", "unavailable"])
def test_nonsense_reading_never_becomes_a_number_on_the_screen(value):
    now = MIDNIGHT + timedelta(hours=20, minutes=1)
    h = Broken(typical_days(MIDNIGHT + timedelta(days=1)), lambda n, d0: [2 / 9 if 20 <= i < 29 else 0.0 for i in range(48)])
    h.fault = ("sensor.soc", value)
    with pytest.raises(LiveError) as e:                  # bez poziomu baterii planu nie ma, jest jasny komunikat
        h.run(now, config())
    assert e.value.key == "e.no_soc"
    for eid in ("sensor.load", "sensor.pv", "sensor.s1", "number.a", "number.eh", "sensor.bms", "sensor.imp"):
        h.fault, h.key = (eid, value), None
        r, s, out = h.run(now, config())
        assert check_screens(r, s, out) == [], eid
        cost = next(o for o in s["decyzja"]["opcje"] if o["wybrana"])["oczekiwany_p"]
        assert 400 < cost < 650, (eid, cost)             # zwykły koszt tego domu to ok. 510 p
        assert not r.changes, (eid, r.changes)           # żadnej rady zmiany ustawień z powodu złego odczytu


class London(House):
    def _req(self, *a, **k):
        return {**super()._req(), "time_zone": "Europe/London"}


@pytest.mark.parametrize("start", ["2026-10-24T23:01", "2027-03-27T23:31", "2026-12-31T22:31", "2028-02-28T22:31"])
def test_clock_change_new_year_and_leap_day(start):
    now = datetime.fromisoformat(start).replace(tzinfo=ZoneInfo("Europe/London")).astimezone(timezone.utc)
    h = London(typical_days(now + timedelta(days=2), days=14), lambda n, d0: [2 / 9 if 20 <= i < 29 else 0.0 for i in range(48)])
    for k in range(8):
        r, s, out = h.run(now + k * H, config())
        assert check_screens(r, s, out) == [], s["czas"]
