"""Powiadomienia, awarie, dzwonek, podsumowanie i test idą w języku ostatnio wybranym w aplikacji; wieczorna wiadomość jeszcze raz."""
import json
import urllib.error
import urllib.request
from datetime import datetime, timedelta

import pytest
from test_failures_always_notify import TEL, Dom

from domplan.ha import notify as NT
from domplan.ha import web
from domplan.ha.store import Store

TERAZ = datetime(2026, 12, 31, 21, 5)


@pytest.fixture
def dom(tmp_path):
    """Dom jak u użytkownika: zapisany polski sprzed aktualizacji, dodatek po polsku, prawdziwy serwer."""
    d = Dom({**NT.DEFAULTS, "uslugi": [TEL], "jezyk": "pl", "zmiany_czest": "godzina"}, folder=tmp_path)
    d.r.cfg_factory = lambda: d.r.cfg
    srv = web.serve(d.store, d.r, "127.0.0.1", 0, allow=("127.0.0.1",))
    d.folder, d.url = tmp_path, f"http://127.0.0.1:{srv.server_address[1]}/api/"
    yield d
    srv.shutdown()


def post(d, path, body):
    q = urllib.request.Request(d.url + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(q, timeout=5))


def jezyk(d):
    return json.load(urllib.request.urlopen(d.url + "stan", timeout=5))["status"]["jezyk_app"]


def wszystkie(d):
    """Treści każdego rodzaju: awaria na telefon, awaria pod dzwonek, podsumowanie, wieczorne, błąd planu, test."""
    d.poszlo.clear()
    d.store.notify_sent.clear()
    d.r.notice("auto_pauza:1", "Awaria", "Failure")
    d.zepsute = (TEL,)
    d.r.notice("auto_blad:2", "Awaria", "Failure")
    d.zepsute = ()
    d.r.notice("auto:3", "Zmiana", "Change")
    snap = {"noc": {"rodzaj": "full", "cel_proc": 100, "pv_jutro_kwh": 3, "zuzycie_jutro_kwh": 12}}
    todo = NT.due(d.store.notify, d.store.notify_sent, TERAZ + timedelta(hours=2), snap, None, {"tekst": {"pl": "Brak", "en": "None"}}, d.r.cfg.lang)
    d.poszlo += [(k, t, m, None) for k, t, m, _ in todo if m]
    assert post(d, "powiadomienia/test", {"uslugi": [TEL], "jezyk": "pl"})["ok"]          # język z przeglądarki już się nie liczy
    assert [x[0] for x in d.poszlo] == [TEL, NT.DZWONEK, "zmiany_sum", "noc", "bledy", TEL]
    return " | ".join(x[1] + "\n" + x[2] for x in d.poszlo)


PL = ("Awaria", "Zmiany eManager", "Zmiana", "Dziś w nocy", "Nie mogę policzyć planu", "Powiadomienia działają")
EN = ("Failure", "eManager changes", "Change", "Tonight", "Can't work out the plan", "Notifications work")


def sprawdz(d, sa, nie_ma):
    txt = wszystkie(d)
    assert all(x in txt for x in sa) and not any(x in txt for x in nie_ma), txt


def test_saved_polish_corrects_itself_and_every_message_follows_the_app(dom):
    assert jezyk(dom) == {"jezyk": "pl", "wspolny": False}
    assert post(dom, "jezyk", {"jezyk": "en", "pierwszy": True})["jezyk"] == "en"          # pierwszy ekran po aktualizacji
    sprawdz(dom, EN, PL)
    assert post(dom, "jezyk", {"jezyk": "pl", "pierwszy": True})["jezyk"] == "en"          # drugi ekran już niczego nie przestawia
    assert post(dom, "jezyk", {"jezyk": "pl"})["jezyk"] == "pl"                            # a kliknięcie tak
    sprawdz(dom, PL, EN)


def test_old_page_and_restart_keep_the_language_and_the_phones(dom):
    post(dom, "jezyk", {"jezyk": "en"})
    assert dom.store.notify["uslugi"] == [TEL] and dom.store.notify["zmiany_czest"] == "godzina"
    assert post(dom, "powiadomienia", {**NT.DEFAULTS, "uslugi": [TEL], "jezyk": "pl", "olej": False})["ok"]
    assert jezyk(dom) == {"jezyk": "en", "wspolny": True} and dom.store.notify["olej"] is False
    po = Store(dom.folder)
    assert po.app_lang("pl") == {"jezyk": "en", "wspolny": True} and po.notify["uslugi"] == [TEL]


def test_wrong_language_is_refused(dom):
    with pytest.raises(urllib.error.HTTPError):
        post(dom, "jezyk", {"jezyk": "de"})
    assert jezyk(dom)["jezyk"] == "pl"


def test_evening_message_again(dom):
    post(dom, "jezyk", {"jezyk": "en"})
    snap = {"noc": {"rodzaj": "full", "cel_proc": 100, "pv_jutro_kwh": 3, "zuzycie_jutro_kwh": 12}}
    dom.store.snapshot = lambda: snap
    dom.store.set_notify({**dom.store.notify, "noc": False, "noc_godz": "21:00"})
    dom.store.mark_sent("noc", "2026-12-31")                                              # dziś już poszła
    przed = dict(dom.store.notify_sent)
    for jezyk_, tekst in (("en", "Tonight: charge"), ("pl", "Dziś w nocy: ładowanie")):   # 08:00, dwa razy, po zmianie języka
        post(dom, "jezyk", {"jezyk": jezyk_})
        dom.poszlo.clear()
        assert post(dom, "powiadomienia/wieczorne", {"uslugi": [TEL]}) == {"ok": True, "wyslano": 1, "blad": None}
        assert len(dom.poszlo) == 1 and dom.poszlo[0][0] == TEL and tekst in dom.poszlo[0][1]
    assert dom.store.notify_sent == przed                                                 # zwykła wieczorna przyjdzie jak zawsze


@pytest.mark.parametrize("co", ["telefon", "plan"])
def test_evening_message_again_says_when_it_fails(dom, co):
    dom.store.snapshot = lambda: {"noc": {"rodzaj": "none", "cel_proc": 20, "pv_jutro_kwh": 3, "zuzycie_jutro_kwh": 12}} if co == "telefon" else None
    dom.zepsute = (TEL,) if co == "telefon" else ()
    with pytest.raises(urllib.error.HTTPError) as e:
        post(dom, "powiadomienia/wieczorne", {"uslugi": [TEL]})
    r = json.loads(e.value.read())
    assert r["ok"] is False and (r.get("powod") == "plan" if co == "plan" else TEL in r["blad"]) and not dom.poszlo
