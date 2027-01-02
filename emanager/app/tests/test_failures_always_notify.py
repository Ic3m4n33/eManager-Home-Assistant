"""Wyłączenie albo zbieranie zwykłych zmian nigdy nie wycisza awarii."""
import ast
import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from domplan.ha import notify as NT
from domplan.ha.client import HAClient
from domplan.ha.live import Runner
from domplan.ha.store import Store

HA = Path(NT.__file__).parent
TEL = "notify.mobile_app_tel"
AWARIE = ("auto_licznik", "auto_panele", "ev_lacznosc", "ev_glucha", "auto_blad", "auto_pauza", "auto_petla", "auto_limit", "auto_oddanie", "eddi_glucha", "sprzedaz_blad",
          "sprzedaz_pauza", "sprzedaz_problem", "axle_problem", "octopus_zapis", "zegar", "ceny_brak", "prad_powrot", "nauka_plik", "zewn_spor", "nowy_klucz")


class Dom:
    def __init__(self, ust, zepsute=(), folder=None):
        self.poszlo, self.zepsute = [], zepsute
        self.store = Store(folder)
        self.store.set_notify(ust)
        self.r = Runner.__new__(Runner)
        self.r.client, self.r.store, self.r.cfg = self, self.store, NS(lang="pl")
        self.r.log, self.r.local_now = lambda *_: None, lambda: datetime(2026, 12, 31, 8, 0)

    def notify(self, svc, title, msg, data=None):
        if svc in self.zepsute:
            raise OSError("brak")
        self.poszlo.append((svc, title, msg, data))


USTAWIENIA = [{"zmiany": False}, *({"zmiany_czest": f} for f in NT.CZEST), {"zmiany": False, "zmiany_czest": "dzien"},
              {k: False for k, v in NT.DEFAULTS.items() if v is True}]


@pytest.mark.parametrize("ust", USTAWIENIA)
@pytest.mark.parametrize("klucz", AWARIE)
def test_no_setting_silences_a_failure(ust, klucz):
    d = Dom({"uslugi": [TEL], **ust})
    assert d.r.notice(klucz + ":2026-12-31", "Awaria", "Failure") == 1
    assert d.poszlo[0][:3] == (TEL, "⚠ eManager", "Awaria") and d.poszlo[0][3]["channel"] == "eManager alarm"
    assert not d.store.notify_sent.get("zmiany_kolejka")


def test_ordinary_changes_still_obey_the_switch_and_the_frequency():
    for k in NT.ZWYKLE_KEYS + NT.WAZNE_KEYS:
        d = Dom({"uslugi": [TEL], "zmiany": False})
        assert d.r.notice(k + ":1", "Zmiana", "Change") == 0 and not d.poszlo
        d = Dom({"uslugi": [TEL], "zmiany_czest": "godzina"})
        assert d.r.notice(k + ":1", "Zmiana", "Change") == (k in NT.WAZNE_KEYS)
        assert len(d.store.notify_sent.get("zmiany_kolejka") or []) == (k in NT.ZWYKLE_KEYS)
        d = Dom({})
        assert d.r.notice(k + ":1", "Zmiana", "Change") == 0 and not d.poszlo              # bez telefonu zwykła zmiana nie zaśmieca Home Assistant


def test_without_a_working_phone_the_failure_goes_to_home_assistant():
    for d in (Dom({}), Dom({"zmiany": False}), Dom({"uslugi": [TEL]}, zepsute=(TEL,))):
        for _ in range(3):
            d.r.notice("auto_pauza:2026-12-31", "Falownik nie przyjął zmiany", "x")
        assert [x[0] for x in d.poszlo] == [NT.DZWONEK]
    d = Dom({"uslugi": [TEL, "notify.dom"]}, zepsute=(TEL,))
    d.r.notice("auto_licznik:1", "Licznik", "Meter")
    assert [x[0] for x in d.poszlo] == ["notify.dom"] and d.poszlo[0][3] is None           # inne usługi mogą nie znać danych telefonu
    d = Dom({"uslugi": [TEL]}, zepsute=(TEL, NT.DZWONEK))
    assert d.r.notice("auto_pauza:1", "A", "A") == 0 and not d.store.notify_sent           # nic nie doszło: spróbuje znowu


def test_two_different_failures_on_one_day_are_two_messages(tmp_path):
    d = Dom({"uslugi": [TEL]}, folder=tmp_path)
    d.store.mark_sent("auto_petla", "2026-12-31")                                         # zapis z 0.39.0: ta awaria już dziś była
    for t in ("Główny falownik: 2 odmowy", "Główny falownik: 3 odmowy", "Drugi falownik: 2 odmowy"):
        d.r.notice("auto_pauza:2026-12-31", t, t)
    assert d.r.notice("auto_petla:2026-12-31", "Pętla", "Loop") == 0 and len(d.poszlo) == 2
    d.store = d.r.store = Store(tmp_path)                                                  # restart
    assert d.r.notice("auto_pauza:2026-12-31", "Główny falownik: 9 odmowy", "") == 0
    assert d.r.notice("auto_pauza:2027-01-01", "Główny falownik: 2 odmowy", "") == 1


@pytest.mark.parametrize("ust, ile", [({}, 2), ({"zmiany": False}, 2), ({"alarm": False}, 1), ({"alarm": False, "bledy": False}, 0)])
def test_alarm_and_plan_error_without_a_phone(ust, ile):
    out = NT.due(ust, {}, datetime(2026, 12, 31, 21, 30), {"olej_litry": 10}, {"od": "21:00", "klucz": "x", "bateria_w": None}, {"tekst": "brak"}, "pl")
    assert len(out) == ile and all(x[0] in ("alarm", "bledy") for x in out)


def test_every_key_in_the_program_is_on_the_right_side():
    """Nowe powiadomienie bez decyzji jest awarią, a zwykłe muszą być na liście i nie mogą opisywać kłopotu."""
    znane = set(AWARIE + NT.ZWYKLE_KEYS + NT.WAZNE_KEYS)
    klucze = set()
    for f in HA.glob("*.py"):
        for n in ast.walk(ast.parse(f.read_text())):
            if isinstance(n, ast.Call) and (getattr(n.func, "id", "") or getattr(n.func, "attr", "")) in ("notice", "_notice"):
                klucze |= {c.value.partition(":")[0] for c in ast.walk(n.args[(getattr(n.func, "id", "") or n.func.attr) == "_notice"]) if isinstance(c, ast.Constant) and isinstance(c.value, str) and ":" in c.value and " " not in c.value.partition(":")[0] and c.value.partition(":")[0].isidentifier()}
    assert len(klucze) > 15 and klucze <= znane, klucze - znane


def test_payload_sent_to_home_assistant():
    c, w = HAClient.__new__(HAClient), []
    c._req = lambda *a, **k: w.append((a[1], k["body"]))
    c.notify(TEL, "t", "m")
    c.notify(TEL, "t", "m", NT.dane(TEL))
    c.notify(NT.DZWONEK, "t", "m")
    assert w[0] == ("/api/services/notify/mobile_app_tel", {"title": "t", "message": "m"}) and w[1][1]["data"]["ttl"] == 0
    assert w[2][0] == "/api/services/notify/persistent_notification" and json.dumps(w)


def test_battery_not_released_after_the_car_is_reported_once():
    from domplan.ha import ev as EV
    s, m = Store(None), []
    s.ev_update(trzyma=True, trzyma_bylo=40.0)

    class C:
        zle = True

        def set_number(self, *a, **k):
            if self.zle:
                raise OSError("odmowa")
    c, cfg = C(), NS(entities=NS(inverter={"max_prad_rozladowania": "number.d"}))
    now = datetime(2026, 12, 31, 8, 0)
    for i in range(10):
        EV._release_hold(c, s, cfg, s.ev_copy(), now + timedelta(minutes=i), lambda k, pl, en: m.append((k, pl)))
    assert len(m) == 1 and m[0][0].startswith("auto_oddanie") and "40 A" in m[0][1]
    c.zle = False
    EV._release_hold(c, s, cfg, s.ev_copy(), now, None)
    assert not s.ev_copy()["trzyma"] and s.ev_copy()["trzyma_bledy"] == 0


@pytest.mark.parametrize("ust", [{"zmiany": False}, {"zmiany_czest": "dzien"}, {"zmiany_czest": "problemy"}])
def test_whole_house_meter_lost_with_ordinary_messages_off(monkeypatch, ust):
    """Prawdziwy strażnik i prawdziwa wysyłka: bateria, auto i woda pracują naraz, licznik milknie na 3 godziny."""
    from test_main_ct_lost import BezCT, noc
    w = BezCT(monkeypatch, "brak")
    poszlo = []
    w.r.notice = Runner.notice.__get__(w.r)
    w.notify = lambda svc, title, msg, data=None: poszlo.append((title, msg))
    w.store.set_notify({"uslugi": [TEL], **ust})
    noc(w)
    assert [t for t, _ in poszlo] == ["⚠ eManager"] * 2, poszlo                             # nie działa, działa znowu; żadnej zwykłej zmiany
    assert "licznik" in poszlo[0][1].lower() or "CT" in poszlo[0][1]
    assert "znów" in poszlo[1][1]


def test_eddi_refusing_is_a_failure_not_a_change():
    from test_solar_surplus import Rig, flow
    m, r = [], Rig()
    r.note = lambda k, pl, en: m.append((k.partition(":")[0], pl))

    def nie(*a, **k):
        raise OSError("odmowa")
    r.set_select = nie
    r.run(flow(3000, 500, 0), 60)
    assert [k for k, _ in m] == ["eddi_glucha"], m


def test_givenergy_refusing_is_a_failure_not_a_change(monkeypatch):
    from domplan.ha import givtcp as G
    from test_inverter_writes import E, D, Store as Zapisy, plan
    monkeypatch.setattr(G, "inverter_device", lambda cfg, d: {"encje": E})
    st = {e: {"state": v} for e, v in zip(E.values(), ("01:00:00", "08:00:00", "50", "off"))}
    s, m = Zapisy(), []

    class C:
        def set_givtcp(self, *a, **k):
            raise OSError("odmowa")
    a = D + timedelta(hours=1)
    for i in range(30):
        now = a + timedelta(minutes=i)
        G.step(C(), s, NS(cheap_window=(a.time(), (a + timedelta(hours=7)).time())), [], st, plan(now, a, a + timedelta(hours=7)), now, lambda k, pl, en: m.append(k.partition(":")[0]))
    assert m and set(m) == {"auto_pauza"}, m


@pytest.mark.parametrize("plik", ["nauka.json", "prognozy.json"])
def test_damaged_learning_file_is_reported_once_even_if_it_takes_a_restart(tmp_path, plik):
    (tmp_path / plik).write_text("{uci")
    d = Dom({"uslugi": [TEL], "zmiany": False}, zepsute=(TEL, NT.DZWONEK), folder=tmp_path)
    d.r._nauka_plik()
    assert not d.poszlo and not d.store.learn_told                                        # nic nie doszło
    d.store = d.r.store = Store(tmp_path)                                                  # restart: plik już odłożony, awaria nadal niezgłoszona
    assert d.store.learn_lost
    d.store.set_notify({"uslugi": [TEL], "zmiany": False})
    d.zepsute = ()
    for _ in range(3):
        d.r._nauka_plik()
    assert len(d.poszlo) == 1 and d.poszlo[0][0] == TEL and "uszkodzony" in d.poszlo[0][2] and d.poszlo[0][3]["channel"] == "eManager alarm"
    d.store = d.r.store = Store(tmp_path)
    d.r._nauka_plik()
    assert len(d.poszlo) == 1 and not d.store.learn_lost
    assert (tmp_path / f"{plik}.uszkodzony-zgloszony").exists()                            # kopia zostaje


def test_damaged_learning_file_without_a_phone_goes_to_the_bell_and_a_good_one_is_silent(tmp_path):
    Dom({}, folder=tmp_path).r._nauka_plik()
    (tmp_path / "nauka.json").write_text("[]")
    d = Dom({}, folder=tmp_path)
    d.r._nauka_plik()
    assert [x[0] for x in d.poszlo] == [NT.DZWONEK]
