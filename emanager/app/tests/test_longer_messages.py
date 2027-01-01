"""Dłuższe powiadomienia: wieczorne, poranne i poniedziałkowe. Liczby zgodne z planem i raportami, a braki nazwane wprost."""
import copy
from datetime import datetime, timedelta, timezone

import pytest
from house import House, config, typical_days
from test_failures_always_notify import TEL, Dom

from domplan.ha import notify as NT
from domplan.ha import tresc as TR
from domplan.ha.store import Store
from domplan.i18n import money

W = datetime(2027, 1, 3, 21, 5)               # niedziela wieczorem
R = datetime(2027, 1, 4, 5, 40)               # poniedziałek, po tanim oknie
PLAN = {"od": "2027-01-04T00:30", "do": "2027-01-04T05:30", "cel": 80}
NOC = {"rodzaj": "partial", "cel_proc": 80, "start_proc": 34, "od": PLAN["od"], "do": PLAN["do"], "z_sieci_kwh": 7.4, "pv_jutro_kwh": 6.2,
       "zuzycie_jutro_kwh": 12.4, "slonce_proc": 21, "pv_zakres": [4.1, 8.0]}


def snap_w(**noc):
    return {"czas": "2027-01-03T21:00", "noc": {**NOC, **noc}, "koszt_dzis": {"koniec_dnia_p": 171, "jutro_p": 148}}


def snap_r(wymuszone=(), typ=3.0, **noc):
    return {"czas": "2027-01-04T05:31", "ustawienia": {"bateria_kwh": 16.0}, "koszt_dzis": {"koniec_dnia_p": 148},
            "ladowanie": {"typowa_moc_kw": typ, "wymuszone": list(wymuszone),
                          "noc": {"data": "2027-01-04", "koniec_o": "05:30", "start_proc": 34, "koniec_proc": 80, "pelna_o": None, "moc_kw": 2.9, "szczyt_proc": 80, "szczyt_o": "05:30", **noc}},
            "dni": [{"data": "2027-01-04", "dzis": True, "pv_kwh": 0.0, "zu_kwh": 2.4, "koszt_p": 40}],
            "plan": [{"t": "2027-01-04T10:00", "pv": 6.2, "zu": 10.0}, {"t": "2027-01-05T10:00", "pv": 9, "zu": 9}]}


def wez(klucz, snap, now, sent=None, pl=True):
    hit = [x for x in NT.due({"uslugi": [TEL]}, sent or {}, now, snap, None, None, "pl" if pl else "en") if x[0] == klucz]
    assert len(hit) <= 1
    return (hit[0][1], hit[0][2].split("\n")) if hit else None


def test_evening_says_everything_in_both_languages():
    assert wez("noc", snap_w(), W) == ("🌙 Dziś w nocy: ładowanie do 80%", [
        "Bateria: z 34% do 80% w tanich godzinach 00:30–05:30, z sieci ok. 7.4 kWh.", "Słońce jutro: ok. 6.2 kWh (od 4.1 do 8.0), doładuje baterię o ok. 21%.",
        "Zużycie jutro: ok. 12.4 kWh.", f"Koszt: dziś ok. {money(171)}, jutro ok. {money(148)}."])
    t, lines = wez("noc", snap_w(), W, pl=False)
    assert t == "🌙 Tonight: charge to 80%" and lines[0] == "Battery: from 34% to 80% in the cheap hours 00:30–05:30, about 7.4 kWh from the grid."
    t, lines = wez("noc", snap_w(rodzaj="none", start_proc=45, cel_proc=38, z_sieci_kwh=0.0), W)
    assert t == "🌙 Dziś w nocy: bez ładowania z sieci" and lines[0] == "Bateria: ok. 45% o 00:30 i ok. 38% o 05:30."
    assert wez("noc", snap_w(rodzaj="full", cel_proc=100), W)[0] == "🌙 Dziś w nocy: ładowanie do pełna"


def test_evening_names_what_is_missing():
    s = snap_w(pv_jutro_kwh=0.0, slonce_proc=0, pv_zakres=None) | {"koszt_dzis": None, "ostrzezenia_klucze": ["w.no_solar_data"]}
    txt = "\n".join(wez("noc", s, W)[1])
    assert "brak prognozy" in txt and "0.0 kWh" not in txt and "za mało dzisiejszych pomiarów" in txt
    assert wez("noc", snap_w() | {"koszt_dzis": {"koniec_dnia_p": 171, "jutro_p": None}}, W)[1][-1] == f"Koszt: dziś ok. {money(171)}."


def test_evening_with_an_old_plan():
    assert wez("noc", snap_w() | {"czas": "2027-01-03T14:05"}, W)[1][-1].startswith("Uwaga: to plan z 14:05.")
    minal = snap_w(od="2027-01-03T00:30", do="2027-01-03T05:30") | {"czas": "2027-01-02T23:00"}
    assert wez("noc", minal, W) is None and NT.wieczorna({"uslugi": [TEL]}, W, minal, "pl") is None


RANO = [  # (odczyty nocy, plan nocy, czy ⚠, tytuł)
    ({}, 80, False, "Noc zgodnie z planem: bateria 80%"),
    ({"koniec_proc": 77, "szczyt_proc": 77}, 80, False, "Noc zgodnie z planem: bateria 77%"),
    ({"koniec_proc": 62, "szczyt_proc": 62}, 80, True, "Bateria 62% zamiast 80% z planu"),
    ({"koniec_proc": 100, "szczyt_proc": 100, "pelna_o": "04:30"}, 100, False, "Noc zgodnie z planem: bateria 100%"),
    ({"start_proc": 45, "koniec_proc": 38, "szczyt_proc": 45, "moc_kw": None}, 38, False, "Noc zgodnie z planem: bateria 38%"),
    ({"start_proc": 76, "moc_kw": 0.9}, 80, False, "Noc zgodnie z planem: bateria 80%"),        # krótkie doładowanie to nie „wolne ładowanie”
    ({"moc_kw": 1.6}, 80, True, "Bateria 80%, ładowanie wolniejsze niż zwykle"),
    ({}, None, False, "Bateria rano: 80%"),
    ({"koniec_proc": 95, "szczyt_proc": 95}, 80, False, "Bateria rano: 95%"),
]


@pytest.mark.parametrize("noc,cel,ostrzega,tytul", RANO)
def test_morning_titles(noc, cel, ostrzega, tytul):
    sent = {"noc_plan": {**PLAN, "cel": cel}} if cel is not None else {}
    assert wez("rano", snap_r(**noc), R, sent)[0] == ("⚠ " if ostrzega else "🔋 ") + tytul
    assert wez("rano", snap_r(**noc), R, sent, pl=False)[0].startswith("⚠" if ostrzega else "🔋")


def test_morning_lines():
    sent = {"noc_plan": PLAN}
    assert wez("rano", snap_r(), R, sent)[1] == ["Ładowanie: z 34% do 80%, z sieci ok. 7.4 kWh, moc do 2.9 kW.", "Słońce dziś: ok. 6.2 kWh.", "Zużycie dziś: ok. 12.4 kWh.",
                                                 f"Koszt dziś: ok. {money(148)} na koniec dnia."]
    t, lines = wez("rano", snap_r(wymuszone=[{"kwh": 1.5, "koszt_p": 42}]), R, sent)
    assert t == "⚠ Bateria 80%, było ładowanie poza tanim oknem" and f"Ładowanie poza tanim oknem: 1.5 kWh, ok. {money(42)}." in lines
    assert "Bez ładowania w nocy: bateria z 45% do 38%." in wez("rano", snap_r(start_proc=45, koniec_proc=38, szczyt_proc=45, moc_kw=None), R)[1]
    assert "Najwyżej 80% o 03:00, potem 71% na koniec taniego okna." in wez("rano", snap_r(koniec_proc=71, szczyt_o="03:00"), R, sent)[1]


def test_morning_names_what_is_missing():
    s = snap_r(start_proc=None, szczyt_proc=None) | {"koszt_dzis": None, "dni": [], "ostrzezenia_klucze": ["w.no_solar_data"]}
    lines = wez("rano", s, R, {"noc_plan": PLAN})[1]
    assert lines[0].startswith("Ładowanie: brak odczytu baterii z początku nocy") and "Słońce dziś: brak prognozy." in lines
    assert "Zużycie do końca dnia: ok. 10.0 kWh." in lines and lines[-1].startswith("Koszt dziś: za mało pomiarów")


def test_plan_of_another_window_is_not_compared():
    assert wez("rano", snap_r(koniec_proc=62, szczyt_proc=62), R, {"noc_plan": {**PLAN, "do": "2027-01-04T16:00"}})[0] == "🔋 Bateria rano: 62%"


def tydz(ile=7):
    k = [212, 131, 268, 159, 204, 163, 182][:ile]
    return [{"data": f"2026-12-{28 + i}" if i < 4 else f"2027-01-0{i - 3}", "koszt_p": c, "pv_kwh": 5.0, "zu_kwh": 13.0, "import_kwh": 9.0, "eksport_kwh": 1.0, "samowystarczalnosc": 29} for i, c in enumerate(k)]


def test_monday():
    rano = datetime(2027, 1, 4, 8, 1)
    assert wez("tydzien", {"tydzien": tydz()}, rano) == (f"📊 Ostatnie 7 dni: {money(1319)} za prąd", [
        f"Średnio {money(1319 / 7)} dziennie. Najtaniej wtorek {money(131)}, najdrożej środa {money(268)}.", "Słońce: 35.0 kWh. Zużycie domu: 91.0 kWh.",
        "Z sieci: 63.0 kWh. Do sieci: 7.0 kWh.", "Samowystarczalność: 29%."])
    assert wez("tydzien", {"tydzien": tydz(5)}, rano)[1][-1] == "Pomiary są tylko z 5 z 7 dni."
    assert "Cheapest Tuesday" in wez("tydzien", {"tydzien": tydz()}, rano, pl=False)[1][0]
    assert wez("tydzien", {"tydzien": []}, rano) is None


def test_the_planned_level_follows_late_forecasts_but_not_a_failing_charge():
    at = lambda h, m, od, cel, zap: TR.plan_nocy({"noc": {"od": od, "do": PLAN["do"], "cel_proc": cel}}, zap, datetime(2027, 1, 4, h, m))      # noqa: E731
    assert TR.plan_nocy({"noc": NOC}, None, W) == PLAN and TR.plan_nocy({"noc": NOC}, PLAN, W) is None
    assert at(0, 40, "2027-01-04T00:30", 60, PLAN) == {**PLAN, "cel": 60}                # nowa prognoza o 00:30
    assert at(3, 0, "2027-01-04T03:00", 50, PLAN) is None                                # ładowanie nie idzie: cel zostaje
    assert at(0, 40, "2027-01-04T00:30", 60, None) is None                               # zainstalowany w środku nocy: nie zgadujemy
    assert TR.plan_nocy({"noc": {**NOC, "od": "2027-01-05T00:30", "do": "2027-01-05T05:30"}}, PLAN, R) is None


def test_whole_night_with_a_restart(tmp_path):
    ust = {"uslugi": [TEL]}
    d = Dom(ust, folder=tmp_path)
    d.store.snapshot = lambda: snap_w()
    for m in range(5, 9):
        d.r.notify_tick(W.replace(minute=m))
    assert [x[1] for x in d.poszlo] == ["🌙 Dziś w nocy: ładowanie do 80%"]
    e = Dom(ust, folder=tmp_path)                                                        # restart w nocy
    e.store.notify_sent = Store(tmp_path).notify_sent
    e.store.snapshot = lambda: snap_r(koniec_proc=62, szczyt_proc=62)
    for m in range(40, 44):
        e.r.notify_tick(R.replace(minute=m))
    assert [x[1] for x in e.poszlo] == ["⚠ Bateria 62% zamiast 80% z planu"]
    assert e.poszlo[0][3] is None                                                        # to nie awaria: zwykły kanał telefonu


def test_numbers_match_the_plan_of_a_whole_house():
    now = datetime(2027, 1, 4, 20, 5, tzinfo=timezone.utc)
    house = House(typical_days(now + timedelta(days=1)), lambda n, d: [2 / 9 if 20 <= i < 29 else 0.0 for i in range(48)])
    store = Store(None)
    _, snap, _ = house.run(now, config("pl"), store)
    przed = copy.deepcopy(snap)
    t, lines = wez("noc", snap, now.replace(hour=21, tzinfo=None))
    n = snap["noc"]
    txt = "\n".join(lines)
    print(t, txt, sep="\n")
    assert f"{n['start_proc']}%" in txt and f"{n['cel_proc']}%" in txt and f"{n['pv_jutro_kwh']:.1f} kWh" in txt and money(snap["koszt_dzis"]["jutro_p"]) in txt
    dni = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7, 0, -1)]
    assert [x["data"] for x in snap["tydzien"]] == dni[-len(snap["tydzien"]):] and len(snap["tydzien"]) >= 6
    karta = {x["data"]: x["koszt_p"] for x in snap["dni"]}
    assert all(karta[x["data"]] == x["koszt_p"] for x in snap["tydzien"] if x["data"] in karta)      # ten sam koszt co na karcie
    assert snap == przed
