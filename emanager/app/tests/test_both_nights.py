"""31.12.2026, 09:46, ekran Pawła na 0.39.1: jutro dużo słońca w prognozie, a plan nie ładuje baterii w żadną z dwóch nocy.
Plan z ładowaniem do ok. 60 % był tak samo tani, a w pochmurny dzień o 91 p tańszy. Tu cały program pracuje w domu, w którym bateria robi tylko to,
co jest naprawdę wpisane w falowniku, i liczy się wynik: czy w nocy przybyło prądu i ile zapłacił dom."""
from dataclasses import replace
from datetime import datetime, time, timedelta

import pytest
import test_zero_amps_night as Z
from house import CAP
from test_zero_amps_night import T0, dom_o, przebieg

from domplan.brain import Brain, Candidate
from domplan.model import BatterySpec, BatteryState as B, HotWaterSpec, SiteSpec, Slot
from domplan.planner import PlannerConfig

PROGNOZA = {30: 2.0, 31: 2.4, 1: 12.9, 2: 11.7}                      # kWh z ekranu i z Solcast


class Dom(Z.Dom):
    """Prognoza mówi jedno, a słońce może zrobić co innego."""
    naprawde = PROGNOZA

    def krok(self):
        stare = dict(Z.SUN)
        Z.SUN.update(self.naprawde)
        try:
            super().krok()
        finally:
            Z.SUN.update(stare)


@pytest.fixture
def ekran(monkeypatch):
    for d, v in PROGNOZA.items():
        monkeypatch.setitem(Z.SUN, d, v)
    monkeypatch.setattr(Z, "Dom", Dom)

    def start(godzina=3.0, soc=97.0, **naprawde):
        dom = dom_o(godzina, soc, amps=62.5, dni_zuzycie=14.7)
        dom.naprawde = {**PROGNOZA, **{int(k[1:]): v for k, v in naprawde.items()}}
        return dom
    return start


def rachunek(dom, od):
    """Ile dom zapłacił (p), z wyceną prądu, który został w baterii, po cenie nocnej."""
    p, prev = 0.0, None
    for t, v in dom.rows:
        if t < od:
            prev = v
            continue
        d = v["sensor.imp"] - (prev["sensor.imp"] if v["sensor.imp"] >= prev["sensor.imp"] else 0)
        p, prev = p + d * (17.82 if 1 <= t.hour < 8 else 37.27), v
    return p - dom.level / 100 * CAP * 17.82 / .85


# Dokładnie ekran z 09:46: zużycie z tabeli i wykresu, słońce z Solcast (jutro 9,5, pojutrze 8,7 kWh) × 1,35, jak liczył eManager, bateria 97 %.
ZUZYCIE = [.21, .22, .24, .25, .29, .28, .26, .36, .42, .38, .36, .32, .32, .37, .40, .44, .42, .42, .45, .45, .47, .38, .37, .41, .33, .34, .30, .29, .28, .33, .35, .34, .33, .28,
           .25, .21, .20, .19, .19, .18, .18, .16, .18, .21, .22, .22, .22, .20]
DZIS = {19: .02, 20: .03, 21: .06, 22: .11, 23: .2, 24: .27, 25: .31, 26: .32, 27: .42, 28: .36, 29: .14, 30: .08, 31: .03}
JUTRO = [.07, .36, .82, 1.27, 1.55, 1.75, 1.94, 2.04, 2.06, 2.11, 2.10, 1.78, 1.07, .15]                       # kW od 09:00
JUTRO_10 = [.02, .05, .10, .14, .18, .20, .22, .22, .20, .18, .14, .10, .06, .02]
JUTRO_90 = [.14, .73, 1.33, 1.86, 2.25, 2.60, 2.92, 3.05, 2.95, 2.84, 2.69, 2.27, 1.49, .28]

POJUTRZE = [.07, .43, .96, 1.42, 1.80, 2.12, 2.33, 2.28, 2.09, 1.87, 1.36, .48, .13, .04]
POJUTRZE_10 = [.02, .07, .11, .17, .22, .28, .29, .26, .22, .17, .12, .07, .04, .01]
POJUTRZE_90 = [.11, .64, 1.23, 1.77, 2.17, 2.52, 2.88, 3.09, 3.07, 2.98, 2.82, 2.29, 1.46, .28]


def mozg(ryzyko="balanced", poprzedni=None, cap=CAP, okno=(1.0, 8.0)):
    w_oknie = lambda s: okno[0] <= s.start.hour + s.start.minute / 60 < okno[1]                                  # noqa: E731
    dom = SiteSpec(battery=BatterySpec(capacity_kwh=cap, reserve_pct=10, max_charge_w=3200, max_discharge_w=3200, charge_eff=.854, discharge_eff=.854, wear_p_per_kwh=1.0),
                   inverter_ac_w=3000, export_limit_w=3000, tou_charge_w=3200)
    b = Brain(dom, PlannerConfig(normal_blocks_discharge=w_oknie, export_allowed=lambda s: False), HotWaterSpec(daily_need_kwh=0), risk=ryzyko)
    b.tou_window, b.last_key = tuple(time(int(x), int(x % 1 * 60)) for x in okno), poprzedni
    return b, w_oknie


def decyzja(ryzyko="balanced", rozrzut="solcast", poprzedni="plan_expected", b=None, okno=(1.0, 8.0), slonce=1.0, zuzycie=1.0, start=0, bateria=.97, cap=CAP):
    """Jedno przeliczenie planu `start` półgodzin po 09:30. slonce / zuzycie: ile razy więcej niż na ekranie."""
    b, w_oknie = b or mozg(ryzyko, poprzedni, cap, okno)
    sl, lo, hi = [], [], []
    for k in range(start, start + 96):
        t = datetime(2026, 12, 31, 9, 30) + k * timedelta(minutes=30)
        i = t.hour * 2 + t.minute // 30
        dzien = [DZIS.get(i, 0.0)] * 3 if t.day == 31 else [x[i - 18] / 2 * 1.35 * slonce if 18 <= i < 32 else 0.0 for x in ((JUTRO_10, JUTRO, JUTRO_90) if t.day == 1 else (POJUTRZE_10, POJUTRZE, POJUTRZE_90))]
        lo.append(dzien[0])
        hi.append(dzien[2])
        sl.append(Slot(t, dzien[1], ZUZYCIE[k % 48] * zuzycie, 17.82 if w_oknie(Slot(t, 0, 0, 0, 0)) else 37.27, 10.32))
    b.pv_band, b.pv_spread = ((lo, hi), None) if rozrzut == "solcast" else (None, rozrzut)
    d = b.decide(sl, [s.load_kwh * .65 for s in sl], [s.load_kwh * 1.45 for s in sl], .3, bateria * b.site.battery.capacity_kwh, B.NORMAL, w_oknie)
    d.slots = sl
    return d


def noce(d):
    return [[p for p in d.chosen.plan if p.slot.start.day == dz and p.slot.import_p < 20] for dz in (1, 2)]


def laduje(noc_):
    return any(p.state is B.CHARGE and p.soc_end_kwh > p.soc_start_kwh + .3 for p in noc_)


def najtaniej(b, d, bateria):
    """Niezależna kontrola: każde z 49 połączeń „do ilu % pierwszej i drugiej nocy” (0 = bez ładowania) przegrane przez te same przyszłości pogody.
    Zwraca (średni koszt ze zużyciem baterii wybranego planu, koszt najlepszego połączenia)."""
    cap = b.site.battery.capacity_kwh

    def koszt(plan_):
        w = [b.follow(Candidate("x", plan_), sl, bateria * cap)[0] for sl in b._futures]
        return sum(b.cost(x, b.hw) + b.wear(x) for x in w) / len(w)
    poziomy, wynik = (0, .5, .6, .7, .8, .9, 1.0), []
    for q1 in poziomy:
        for q2 in poziomy:
            wynik.append(koszt([replace(p, state=B.CHARGE if q else B.NORMAL, soc_end_kwh=q * cap) for p in d.chosen.plan
                                for q in [{1: q1, 2: q2}.get(p.slot.start.day, 0) if p.slot.import_p < 20 else 0]]))
    return koszt(d.chosen.plan), min(wynik)


@pytest.mark.parametrize("rozrzut", [(.65, 1.3), (.3, 1.3), "solcast"])
@pytest.mark.parametrize("ryzyko", ["bold", "balanced", "cautious"])
def test_the_screen_from_09_46_is_never_flat_for_two_nights(ryzyko, rozrzut):
    b = mozg(ryzyko, "plan_expected")                                 # tak było u Pawła: poprzedni plan nie ładował
    d = decyzja(b=b, rozrzut=rozrzut)
    n1, n2 = noce(d)
    assert laduje(n1) and .55 * CAP <= n1[-1].soc_end_kwh <= (.9 if ryzyko == "cautious" else .8) * CAP      # tej nocy część, bo jutro ma być słońce; „Ostrożne” trzyma zapas na pochmurny dzień
    assert laduje(n2) or n2[-1].soc_end_kwh >= .55 * CAP              # następnej: ładuje albo ma zapas z pierwszej
    mam, najlepszy = najtaniej(b[0], d, .97)
    assert mam <= najlepszy + {"bold": 6, "balanced": 20, "cautious": 60}[ryzyko]      # zapas wybranego podejścia średnio trochę kosztuje (od 0.39.6)


def test_options_for_tonight_differ_only_tonight():
    """Druga noc jest w każdej opcji taka sama, więc „ładuj dziś” i „nie ładuj dziś” porównuje się uczciwie."""
    d = decyzja("balanced", "solcast")
    jutro = {tuple((p.state, round(p.soc_end_kwh, 1) if p.state is B.CHARGE else 0) for p in c.plan if p.slot.start.day == 2 and 1 <= p.slot.start.hour < 8)
             for c in d.candidates if c.key != "current_settings"}
    assert len(d.candidates) > 2 and len(jutro) == 1


def test_a_much_better_bad_day_beats_the_habit_of_keeping_the_last_plan():
    """Poprzedni plan ma pierwszeństwo o 10 p, ale nie wtedy, gdy w pochmurny dzień kosztuje dużo więcej. Po zmianie plan nie wraca."""
    assert {decyzja("balanced", "solcast", x).chosen.key for x in ("plan_expected", "plan_room", None)} == {"plan_room"}


@pytest.mark.parametrize("slonce", [9.5, 2.0])
def test_the_battery_really_charges_and_it_pays(monkeypatch, ekran, slonce):
    """Od 23:00 do następnej północy. Prognoza się sprawdza albo dzień jest pochmurny; dla porównania ten sam dom bez ładowania (0 A).
    Prognoza jak z Solcast: 9,5 kWh. Przy 12,9 (tyle robiło z niej podnoszenie) ładowanie i jego brak kosztują prawie tyle samo i plan nie ładuje."""
    monkeypatch.setitem(Z.SUN, 1, 9.5)
    od = T0 + timedelta(hours=16.5)
    dom = ekran(16.5, 51.0, d1=slonce)
    przebieg(monkeypatch, dom, "bold", T0 + timedelta(hours=41.5))
    rano = next(v["sensor.soc"] for t, v in dom.rows if t >= T0 + timedelta(hours=25.5))
    bez = ekran(16.5, 51.0, d1=slonce)
    bez.nast["number.a"] = 0.0
    while bez.now < dom.now:
        bez.krok()
        bez.now += Z.M5
    a, b = rachunek(dom, od), rachunek(bez, od)
    print("słońce", slonce, "rano", rano, "z sieci do baterii", round(dom.pobor, 1), "rachunek", round(a), "bez ładowania", round(b), [(f"{t:%d %H:%M}", e, v) for t, e, v in dom.zapisy])
    assert 55 <= rano <= 82 and dom.pobor > 1.5
    assert len(dom.zapisy) <= 4, dom.zapisy
    assert a < b + 45 if slonce > 5 else a < b - 20      # ładowanie przed słonecznym dniem kosztuje trochę, przed pochmurnym oddaje


@pytest.mark.parametrize("cap,okno,slonce,zuzycie,bateria", [
    (CAP, (1.0, 8.0), 1.0, 1.0, .97),                                 # ekran z 09:46
    (CAP, (1.0, 8.0), .1, 1.3, .97),                                  # ciemna zima
    (CAP, (1.0, 8.0), 2.0, .8, .97),                                  # dużo słońca
    (CAP, (0.5, 5.5), 1.0, 1.0, .97), (CAP, (0.5, 5.5), .3, 1.0, .6),    # krótsze tanie okno
    (10.0, (1.0, 8.0), 1.0, 1.0, .97), (10.0, (1.0, 8.0), .3, 1.0, .6),  # mniejsze baterie
    (5.0, (1.0, 8.0), 1.0, 1.0, .97), (5.0, (0.5, 5.5), .3, 1.0, .6)])
def test_no_simple_way_of_charging_both_nights_is_clearly_cheaper(cap, okno, slonce, zuzycie, bateria):
    """Nie pytamy planu, czy jest dobry: liczymy osobno wszystkie proste sposoby na obie noce. Żaden nie może być tańszy o więcej niż 10 p.
    Sprawdza podejście bez zapasu: od 0.39.6 „Zrównoważone” i „Ostrożne” celowo dokładają zapas, który średnio kosztuje."""
    b = mozg("bold", None, cap, okno)
    d = decyzja(b=b, slonce=slonce, zuzycie=zuzycie, bateria=bateria)
    mam, najlepszy = najtaniej(b[0], d, bateria)
    assert mam <= najlepszy + 10, (d.chosen.key, round(mam), round(najlepszy))


@pytest.mark.parametrize("ryzyko", ["bold", "balanced", "cautious"])
def test_dark_winter_fills_the_battery_and_a_sunny_summer_buys_nothing(ryzyko):
    zima = decyzja(ryzyko, slonce=.1, zuzycie=1.3)
    assert min(n[-1].soc_end_kwh for n in noce(zima)) >= .9 * CAP
    lato = decyzja(ryzyko, rozrzut=(.65, 1.3), slonce=2.5, zuzycie=.8)
    assert not any(map(laduje, noce(lato)))


@pytest.mark.parametrize("ryzyko", ["bold", "balanced", "cautious"])
def test_a_forecast_that_changes_during_the_day_does_not_lose_the_nights(ryzyko):
    """Jak 31.12.: o 08:51 przyszła lepsza prognoza i ładowanie zniknęło z planu. Od 09:30 do 00:00 co pół godziny, prognoza zmienia się 5 razy."""
    b, poziomy = mozg(ryzyko, "plan_room"), []
    for k in range(30):
        slonce = (.75, 1.0, .85, 1.1, .7)[k // 6]
        d = decyzja(b=b, slonce=slonce, start=k, bateria=.97 - .0163 * k)
        a, c = noce(d)
        assert laduje(a) or laduje(c), (k, d.chosen.key)
        poziomy.append((slonce, round(a[-1].soc_end_kwh / CAP, 1)))
    zmiany = [(x, y) for x, y in zip(poziomy, poziomy[1:]) if abs(x[1] - y[1]) > .11]
    assert len(zmiany) <= 5, poziomy


def test_without_a_solar_forecast_the_plan_does_not_count_on_sun(monkeypatch, ekran):
    dom = ekran(16.5, 49.0)
    stany = dom.states
    monkeypatch.setattr(dom, "states", lambda: {k: ({**v, "state": "unavailable", "attributes": {}} if k in ("sensor.s0", "sensor.s1", "sensor.s2") else v) for k, v in stany().items()})
    plany, _ = przebieg(monkeypatch, dom, "bold", T0 + timedelta(hours=17))
    x = next(iter(plany.values()))
    print("bez prognozy: słońce w planie", round(sum(p["pv"] for p in x["plan"][:48]), 1), x["decyzja"]["klucz"], [p["bateria"] for p in x["plan"]][17:19])
    assert sum(p["pv"] for p in x["plan"][:48]) < 4                   # w historii dni po 2 kWh, a nie 12,9 z ostatniej prognozy
    assert any(p["stan"] == "charge" for p in Z.noc(x, "01")) and Z.noc(x, "01")[-1]["bateria"] >= 70


def test_without_a_battery_reading_nothing_is_written(monkeypatch, ekran):
    dom = ekran(16.5, 49.0)
    stany = dom.states
    monkeypatch.setattr(dom, "states", lambda: {k: ({**v, "state": "unavailable"} if k == "sensor.soc" else v) for k, v in stany().items()})
    monkeypatch.setattr(Z.LV, "datetime", Z.Zegar)
    s = Z.Store(None)
    s.set_control({**s.control_copy(), "tryb": "sterowanie", "przycisk": True, "urzadzenia": {"falownik": True}})
    r = Z.LV.Runner(Z.config("pl", risk="auto"), dom, 30, publish=False, store=s, log=lambda *_: None)
    r.maybe_replay = r.maybe_tariffs = lambda *a, **k: None
    for _ in range(4):
        Z.Zegar.AT = dom.now
        r.run_now()
        dom.krok()
        dom.now += Z.M5 * 6
    assert not dom.zapisy and s.last_error                            # i ekran mówi, że czegoś brakuje


def test_a_restart_in_the_middle_of_the_night_goes_on_charging(monkeypatch, ekran):
    """Home Assistant wstaje o 03:00: nowy program, bateria w trakcie ładowania przed pochmurnym dniem."""
    monkeypatch.setitem(Z.SUN, 1, 1.0)
    dom = ekran(18.0, 47.0, d1=1.0)                                   # 00:30
    przebieg(monkeypatch, dom, "balanced", T0 + timedelta(hours=20.5))
    przed, zapisy = dom.level, len(dom.zapisy)
    przebieg(monkeypatch, dom, "balanced", T0 + timedelta(hours=25.5))      # nowy Runner i pusta pamięć programu
    print("restart: przed", round(przed), "rano", round(dom.level), dom.zapisy)
    assert przed > 52 and dom.level > 85 and len(dom.zapisy) - zapisy <= 1


# ---- 31.12.2026, 11:06: 0.39.1 zapisała 0 A na 14 godzin naprzód; w poprawce bateria pięła się w nocy ponad poziom z planu ----
SLONECZNE = {"d1": 30.0, "d2": 30.0}


def sloneczny(monkeypatch, ekran, godzina, soc, **k):
    for d, v in ((1, 30.0), (2, 30.0)):
        monkeypatch.setitem(Z.SUN, d, v)
    return ekran(godzina, soc, **SLONECZNE, **k)


def prad(dom):
    return [(t, v) for t, e, v in dom.zapisy if e == "number.a"]


@pytest.mark.parametrize("ryzyko,jutro", [("bold", 5.0), ("bold", 12.9), ("balanced", 9.0), ("balanced", 5.0), ("cautious", 9.0)])      # cała noc co 5 minut: ok. 2 min każda
def test_in_the_morning_the_battery_is_where_the_evening_plan_said(monkeypatch, ekran, ryzyko, jutro):
    monkeypatch.setitem(Z.SUN, 1, jutro)
    dom = ekran(17.5, 48.0, d1=jutro)                                 # 00:00, przeliczenie co 5 minut jak u Pawła
    plany, _ = przebieg(monkeypatch, dom, ryzyko, T0 + timedelta(hours=25.5), co=5)
    wieczor = Z.noc(next(iter(plany.values())), "01")[-1]["bateria"]
    print("rano", ryzyko, jutro, "plan", wieczor, "bateria", round(dom.level), len(dom.zapisy))
    assert abs(dom.level - wieczor) <= 6 and len(dom.zapisy) <= 3, (wieczor, dom.level, dom.zapisy)


def test_a_much_worse_forecast_in_the_night_may_raise_the_level(monkeypatch, ekran):
    dom = ekran(17.5, 48.0, d1=1.0)
    krok = dom.krok

    def z_prognoza():                                                 # o 02:30 przychodzi nowa prognoza: 1 kWh zamiast 12,9
        if dom.now >= T0 + timedelta(hours=20):
            monkeypatch.setitem(Z.SUN, 1, 1.0)
        krok()
    monkeypatch.setattr(dom, "krok", z_prognoza)
    plany, _ = przebieg(monkeypatch, dom, "balanced", T0 + timedelta(hours=25.5), co=5)
    wieczor = Z.noc(next(iter(plany.values())), "01")[-1]["bateria"]
    assert wieczor < 75 and dom.level > 85, (wieczor, dom.level, dom.zapisy)


@pytest.mark.parametrize("co", [5, 30])
def test_zero_amps_waits_until_just_before_the_cheap_hours(monkeypatch, ekran, co):
    dom = sloneczny(monkeypatch, ekran, 3.0, 97.0)                    # 09:30, jutro dużo słońca: bez ładowania
    plany, _ = przebieg(monkeypatch, dom, "bold", T0 + timedelta(hours=25.5), co=co)
    z = prad(dom)
    zapas = {5: 20, 30: 65}[co]                                       # minut przed 01:00: dwa zgodne przeliczenia muszą zdążyć
    assert [v for _, v in z] == [0] and T0 + timedelta(hours=18.5, minutes=-zapas) <= z[0][0] <= T0 + timedelta(hours=18.5), dom.zapisy
    assert all(t >= T0 + timedelta(hours=18.5, minutes=-zapas) for t, *_ in dom.zapisy), dom.zapisy      # w dzień żadnych zapisów
    x = plany[min(plany, key=lambda t: abs(t - (T0 + timedelta(hours=7))))]
    assert x["pozniej"]["od"][11:16] == {5: "00:40", 30: "23:55"}[co] and not (x.get("zmiany_przed") or {}).get("zmiany")     # karta mówi, kiedy to zrobi


def test_when_zero_is_refused_or_the_program_dies_the_battery_just_charges(monkeypatch, ekran):
    dom = sloneczny(monkeypatch, ekran, 18.0, 48.0)
    dom.odmowa = True                                                 # falownik nie przyjmuje zmian
    przebieg(monkeypatch, dom, "bold", T0 + timedelta(hours=20), co=5)
    assert dom.nast["number.a"] == 62.5 and dom.level > 50
    dom = sloneczny(monkeypatch, ekran, 17.5, 48.0)
    przebieg(monkeypatch, dom, "bold", T0 + timedelta(hours=18, minutes=5), co=5)       # do 00:35 nic; potem restart o 00:45
    assert not dom.zapisy
    while dom.now < T0 + timedelta(hours=18, minutes=15):
        dom.krok()
        dom.now += Z.M5
    przebieg(monkeypatch, dom, "bold", T0 + timedelta(hours=25.5), co=5)
    assert [v for _, v in prad(dom)] == [0] and prad(dom)[0][0] <= T0 + timedelta(hours=18, minutes=45), dom.zapisy


def test_zero_amps_left_since_the_morning_goes_back_at_once(monkeypatch, ekran):
    dom = ekran(4.75, 96.0)                                           # 11:15, w falowniku 0 A z 11:06
    dom.nast["number.a"] = 0.0
    dom.rows[-1] = (dom.now, {**dom.rows[-1][1]})
    monkeypatch.setitem(Z.SUN, 1, 6.0)
    dom.naprawde[1] = 6.0
    przebieg(monkeypatch, dom, "bold", T0 + timedelta(hours=25.5), co=15)
    assert prad(dom)[0][1] == 62.5 and prad(dom)[0][0] <= T0 + timedelta(hours=6), dom.zapisy
    assert dom.level > 55, (dom.level, dom.zapisy)


def test_the_advisor_still_tells_14_hours_before(monkeypatch, ekran):
    dom = sloneczny(monkeypatch, ekran, 6.0, 96.0)                    # 12:30, zmiany robi człowiek
    monkeypatch.setattr(Z.LV, "datetime", Z.Zegar)
    s = Z.Store(None)
    s.set_control({**s.control_copy(), "tryb": "doradca"})
    s.set_replay({"autostrojenie": {"ryzyko": "bold"}, "policzono": "2099-01-01T00:00", "dni": []})
    r = Z.LV.Runner(Z.config("pl", risk="auto"), dom, 30, publish=False, store=s, log=lambda *_: None)
    r.maybe_replay = r.maybe_tariffs = lambda *a, **k: None
    Z.Zegar.AT = dom.now
    assert r.run_now(), s.last_error
    assert [x["klucz"] for x in s.latest["zmiany_przed"]["zmiany"]] == ["chg.tou_zero"] and not dom.zapisy


def test_the_night_of_31_december_with_the_forecast_as_solcast_gave_it(monkeypatch, ekran):
    """9,5 kWh na jutro, a nie 12,9 podniesione przez eManagera. Rano bateria ma poziom z wieczornego planu i dom nie wraca do pustej."""
    monkeypatch.setitem(Z.SUN, 1, 9.5)
    dom = ekran(4.75, 96.0, d1=9.5)                                   # 11:15
    plany, _ = przebieg(monkeypatch, dom, "bold", T0 + timedelta(hours=25.5), co=5)
    wieczor = plany[min(plany, key=lambda t: abs(t - (T0 + timedelta(hours=18))))]
    cel = Z.noc(wieczor, "01")[-1]["bateria"]
    print("noc 31.12: o północy plan", cel, "rano", round(dom.level), dom.zapisy)
    assert abs(dom.level - cel) <= 6 and dom.level >= 55 and len(dom.zapisy) <= 3, (cel, dom.level, dom.zapisy)
