"""W dzień przestaje przychodzić odczyt z paneli: jedna wiadomość, nic nie rusza na słońcu, a noc i krótka przerwa to nie awaria."""
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

from domplan.ha import panele as PN
from domplan.ha.notify import PROBLEM_KEYS
from domplan.ha.store import Store

CFG = NS(entities=NS(pv_power="sensor.pv"))


class Dom:
    def __init__(self, start=datetime(2026, 12, 31, 11, 0)):
        self.s, self.now, self.msg = Store(None), start, []

    def run(self, minutes, znane=False, **kw):
        for _ in range(minutes):
            self.now += timedelta(minutes=1)
            PN.krok(self.s, CFG, {"pv_znane": znane, "ciemno": False, "slonce_znane": True, **kw}, self.now, lambda k, pl, en: self.msg.append((k, pl, en)))
        return self


def test_one_message_then_one_when_it_is_back():
    d = Dom().run(14)
    assert not d.msg and d.s.status()["panele"] is None
    d.run(60)
    assert len(d.msg) == 1 and "od 11:01" in d.msg[0][1] and "since 11:01" in d.msg[0][2] and d.s.status()["panele"] == {"od": "11:01"}
    d.run(3, True).run(2).run(3, True)
    assert len(d.msg) == 1                                      # odczyt miga
    d.run(6, True)
    assert len(d.msg) == 2 and "znów" in d.msg[1][1] and d.s.status()["panele"] is None
    d.run(60)
    assert len(d.msg) == 2 and d.s.status()["panele"]           # druga awaria tego dnia: na ekranie, bez kolejnej wiadomości
    assert d.msg[0][0].partition(":")[0] in PROBLEM_KEYS        # idzie od razu także przy „tylko problemy”


def test_night_short_gaps_and_a_silent_inverter_say_nothing_extra():
    assert not Dom().run(600, ciemno=True).msg
    d = Dom()
    for _ in range(10):
        d.run(10).run(1, True)
    assert not d.msg
    assert not Dom(datetime(2026, 12, 31, 20, 0)).run(300, slonce_znane=False).msg      # brak encji sun.sun: w nocy cisza
    assert Dom().run(30, slonce_znane=False).msg
    d = Dom()
    d.s.licznik = {"od": "11:00", "co": {}}                       # milczy cały falownik: powiedział o tym już bezpiecznik.py
    assert not d.run(60).msg
    d.s.licznik = None
    assert len(d.run(1).msg) == 1


def test_an_outage_that_lasts_overnight_is_closed_in_the_morning():
    d = Dom().run(30).run(600, ciemno=True)
    assert len(d.msg) == 1 and d.s.status()["panele"] is None
    assert len(d.run(10, True).msg) == 2


def test_the_whole_house_with_everything_on(monkeypatch):
    """Cały strażnik: 3 kW słońca, pełna bateria, Eddi grzeje. Panele milkną na dwie godziny: jedna wiadomość, Eddi nic nie zaczyna,
    wieczorna sprzedaż idzie jak zwykle, a po powrocie odczytu słońce znów grzeje wodę."""
    from test_solar_surplus import EddiHome

    class Dom(EddiHome):
        def flows(self):                                          # słońce zasila dom, bateria stoi pełna, dom lekko się zmienia
            if not self.pv:
                return super().flows()
            load = 500 + 7 * (self.now.minute % 9)
            heat = min(2500, self.pv - load) if self.eddi == "Normal" else 0
            return load + heat, 0, 0, load + heat - self.pv

        def heater(self):
            return self.flows()[0] - 500 - 7 * (self.now.minute % 9) if self.pv else super().heater()

        def states(self):
            st = super().states()
            st["sun.sun"] = {"entity_id": "sun.sun", "state": "above_horizon", "attributes": {"elevation": 12 if 9 <= self.now.hour < 16 else -20}}
            if 11 <= self.now.hour < 13:
                st["sensor.pv"]["state"] = "unavailable"
            return st
    w = Dom(monkeypatch, pv=3000, soc=99.0)
    w.now = w.at(11)
    w.run(w.at(12, 59))
    assert w.notes.count("auto_panele") == 1 and w.store.status()["panele"]["od"] == "11:00"
    assert not [x for x in w.eddi_log if x[1] == "Normal"] and w.store.eddi_copy()["bez_slonca"] == "brak_pv"
    w.run(w.at(15))
    assert w.notes.count("auto_panele") == 2 and w.eddi == "Normal" and w.store.status()["panele"] is None
    w.pv = 0
    w.run(w.at(20))
    assert w.notes.count("auto_panele") == 2 and max(p for _, _, p in w.power) > 1500 and w.clean()
