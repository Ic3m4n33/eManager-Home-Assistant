"""Podejście do ryzyka: każde szykuje baterię na inny dzień. 1.01.2027 zmiana na „Ostrożne” niczego nie zmieniła, bo wszystkie trzy wybierały ten sam plan.
Liczy się wynik: ile jest rano w baterii, czy starcza do taniego prądu, ile to kosztuje i czy Sterowanie naprawdę to wpisuje."""
from dataclasses import replace
from datetime import datetime, time, timedelta

import pytest
import test_both_nights as N
import test_robust_plan as R
import test_zero_amps_night as Z
from test_both_nights import decyzja, ekran, mozg, najtaniej  # noqa: F401 – ekran to fixture
from test_zero_amps_night import T0

from domplan.brain import MODES, Brain
from domplan.ha import live as LV
from domplan.model import BatterySpec, BatteryState as B, HotWaterSpec, SiteSpec, Slot
from domplan.planner import PlannerConfig

CAP, H = N.CAP, timedelta(minutes=30)


def rano(b, d, c=None, sl=None):
    """% baterii o 8:00 po najbliższej nocy – odegrany, a nie z tabeli."""
    sl = sl or d.slots
    p, _ = b[0].follow(c or d.chosen, sl, d.soc, B.NORMAL)
    i = next(i for i, s in enumerate(sl) if b[1](s))
    while b[1](sl[i + 1]):
        i += 1
    return 100 * p[i].soc_end_kwh / b[0].site.battery.capacity_kwh


def trzy(bateria=.97, poprzedni="plan_expected", **kw):
    out = {}
    for m in MODES:
        b = mozg(m, poprzedni)
        d = decyzja(b=b, bateria=bateria, **kw)
        d.soc = bateria * CAP
        out[m] = (b, d, rano(b, d))
    return out


@pytest.mark.parametrize("kw", [{}, {"slonce": .74, "start": 27, "bateria": .66}, {"slonce": 2.0}, {"start": 27, "bateria": .66}, {"start": 31, "bateria": .6}])
def test_each_attitude_has_its_own_morning_level(kw):
    """Sytuacje jak na ekranach z 31.12 i 1.01, także z planem „na typowy dzień” wybranym przed zmianą podejścia."""
    w = trzy(**kw)
    odw, zr, ostr = (w[m][2] for m in MODES)
    assert odw + 2 <= zr and zr + 5 <= ostr, (odw, zr, ostr)
    d = w["cautious"][1]
    sred, poch = ([d.modes[m][1].expected for m in MODES], [d.modes[m][1].costs["dull"] for m in MODES])
    assert sred[0] <= sred[1] + 1 <= sred[2] + 2 and poch[0] > poch[1] > poch[2]      # zapas średnio kosztuje, a w pochmurny dzień się zwraca


@pytest.mark.parametrize("kw", [{}, {"slonce": .74, "start": 27, "bateria": .66}, {"slonce": 2.0}])
def test_cautious_lasts_until_the_next_cheap_power_on_a_dull_day(kw):
    """W dzień pochmurny i z większym zużyciem dom na „Ostrożnym” nie bierze drogiego prądu od 8:00 do 1:00. Na „Odważnym” bierze."""
    drogi = {}
    for m, (b, d, _) in trzy(**kw).items():
        sl = d.scenarios[1].slots
        p, _ = b[0].follow(d.chosen, sl, d.soc, B.NORMAL)
        z = next(i for i in range(1, 96) if b[1](sl[i - 1]) and not b[1](sl[i]))
        drogi[m] = sum(x.import_kwh for x in p[z:z + 34])
    assert drogi["cautious"] < .3 and drogi["bold"] > drogi["balanced"] > drogi["cautious"], drogi


def test_bold_is_the_cheapest_on_average():
    b = mozg("bold", None)
    mam, najlepszy = najtaniej(b[0], decyzja(b=b), .97)
    assert mam <= najlepszy + 6


@pytest.mark.parametrize("kw", [{"slonce": .1, "zuzycie": 1.3}, {"slonce": .1, "zuzycie": 1.3, "start": 31, "bateria": 1.0}])
def test_dark_winter_gives_the_same_full_battery(kw):
    d = [x[2] for x in trzy(**kw).values()]
    assert min(d) >= 93 and max(d) - min(d) <= 6, d


def plaski(cena_noc, cena_dzien, m):
    w = lambda s: 1 <= s.start.hour < 8      # noqa: E731
    dom = SiteSpec(battery=BatterySpec(capacity_kwh=CAP, reserve_pct=10, charge_eff=.854, discharge_eff=.854, wear_p_per_kwh=1.0))
    b = Brain(dom, PlannerConfig(normal_blocks_discharge=w, export_allowed=lambda s: False), HotWaterSpec(daily_need_kwh=0), risk=m)
    b.tou_window = (time(1), time(8))
    sl = [Slot(t := datetime(2026, 12, 31, 20) + i * H, .5 if 10 <= t.hour < 15 else 0.0, .3, cena_noc if 1 <= t.hour < 8 else cena_dzien, 5.0) for i in range(96)]
    return b, b.decide(sl, [.2] * 96, [.45] * 96, .3, .3 * CAP, B.NORMAL, lambda s: False)


@pytest.mark.parametrize("ceny", [(25.0, 25.0), (24.0, 30.0)])
def test_no_reserve_when_it_can_only_lose_money(ceny):
    """Jedna cena albo różnica mniejsza niż straty baterii: żadne podejście nie kupuje na zapas."""
    for m in MODES:
        _, d = plaski(*ceny, m)
        assert not any(p.state is B.CHARGE and p.soc_end_kwh > p.soc_start_kwh + .1 for p in d.chosen.plan), m


@pytest.mark.parametrize("slonce,start", [(0.0, 3.0), (.5, 5.0), (1.2, 2.0)])
def test_many_cheap_periods_cautious_never_buys_less(slonce, start):
    sl, wynik = R.dzien(slonce=slonce), {}
    for m in MODES:
        b = R.mozg()
        b.risk = m
        d = b.decide(sl, [s.load_kwh * .7 for s in sl], [s.load_kwh * 1.6 for s in sl], .35, start, B.NORMAL, lambda s: False)
        assert d.chosen.risk == m
        wynik[m] = [d.chosen.plan[k].soc_start_kwh for k in (14, 62)]      # 7:00 obu dni: koniec nocnej taniej pory
    assert all(c >= z - .1 and z >= o - .1 for o, z, c in zip(*(wynik[m] for m in MODES))), wynik
    assert sum(wynik["cautious"]) >= sum(wynik["bold"]) + (.5 if slonce else 0), wynik


@pytest.mark.parametrize("m", MODES)
def test_selling_from_the_battery_still_works_in_every_attitude(m):
    """Zapas nie wyłącza sprzedaży: wieczorem bateria oddaje prąd po dobrej cenie, a rano i tak ma tyle, ile każe podejście."""
    b, w = mozg(m, None)
    b.cfg = replace(b.cfg, export_allowed=lambda s: 17 <= s.start.hour < 20, export_floor_kwh=.25 * CAP)
    sl = [Slot(t := datetime(2026, 12, 31, 15) + i * H, .6 if 10 <= t.hour < 15 else 0.0, .3, 15.0 if 1 <= t.hour < 8 else 37.0, 45.0 if 17 <= t.hour < 20 else 8.0) for i in range(96)]
    d = b.decide(sl, [.2] * 96, [.45] * 96, .3, .95 * CAP, B.NORMAL, w)
    d.soc, p = .95 * CAP, b.follow(d.chosen, sl, .95 * CAP, B.NORMAL)[0]
    assert sum(x.export_kwh for x in p[:12] if x.state is B.EXPORT) > 2
    assert not any(x.state is B.EXPORT for x in p if w(x.slot))
    if m == "cautious":
        assert rano((b, w), d, sl=sl) / 100 * CAP >= b._need - .02 * CAP


# ---- cały program w domu, w którym bateria robi tylko to, co naprawdę wpisano ----
@pytest.fixture
def niepewne(monkeypatch, ekran):      # noqa: F811
    """Prognoza jak z Solcast w grudniu: dużo słońca, ale w zły dzień tylko 15 % tego (u zwykłego domu z testów było 50 %)."""
    def start(godzina, soc, jutro, bylo=None):
        monkeypatch.setitem(Z.SUN, 1, jutro)
        dom = ekran(godzina, soc, d1=jutro if bylo is None else bylo)
        stany = dom.states

        def states():
            out = stany()
            for k in ("sensor.s0", "sensor.s1", "sensor.s2"):
                for rows in out[k]["attributes"].values():
                    for x in rows if isinstance(rows, list) else ():
                        x.update(pv_estimate10=.15 * x["pv_estimate"], pv_estimate90=1.4 * x["pv_estimate"])
            return out
        monkeypatch.setattr(dom, "states", states)
        return dom
    return start


def program(mp, dom, ustawienie, log=None):
    """Jeden działający eManager, któremu w trakcie można zmienić podejście, jak w Ustawieniach."""
    mp.setattr(LV, "datetime", Z.Zegar)
    mp.setattr(Z.AP.verify_writes, "__defaults__", (.05, .01, None, 0.0))
    s = Z.Store(None)
    s.set_control({**s.control_copy(), "tryb": "sterowanie", "przycisk": True, "urzadzenia": {"falownik": True}})
    r = LV.Runner(Z.config("pl", risk=ustawienie), dom, 5, publish=False, store=s, log=log or (lambda *_: None))
    r.maybe_replay = r.maybe_tariffs = lambda *a, **k: None

    def jedz(do, co=5):
        plany = []
        while dom.now < do:
            Z.Zegar.AT = dom.now
            if dom.now.minute % co == 0 or s.wake.is_set():
                s.wake.clear()
                assert r.run_now() and not s.last_error, s.last_error
                plany.append(s.latest)
                Z._time.sleep(.12)
            dom.krok()
            dom.now += Z.M5
        return plany
    return r, s, jedz


@pytest.mark.parametrize("godzina", [13.5, 20.0])                       # 20:00 wieczorem i 2:30 w środku taniej nocy
def test_changing_to_cautious_works_at_once_and_the_battery_really_gets_the_reserve(monkeypatch, niepewne, godzina):
    dom = niepewne(godzina, 58.0 if godzina < 18 else 50.0, 12.9)
    r, s, jedz = program(monkeypatch, dom, "bold")
    przed = jedz(dom.now + timedelta(minutes=10))[-1]
    r.cfg = replace(r.cfg, risk="cautious")
    po = jedz(dom.now + timedelta(minutes=5))[-1]
    a, b = (Z.noc(x, "01")[-1]["bateria"] for x in (przed, po))
    assert b >= a + 8 and po["ryzyko"] == {"ustawienie": "cautious", "uzyte": "cautious"}, (a, b)
    assert [x["klucz"] for x in po["decyzja"]["podejscia"] if x["wybrane"]] == ["cautious"]
    jedz(T0 + timedelta(hours=25.5), co=10)
    assert abs(dom.level - b) <= 7 and len(dom.zapisy) <= 4, (b, dom.level, dom.zapisy)


def test_control_charges_the_reserve_even_when_it_costs_a_little(monkeypatch, niepewne):
    """W falowniku jest 0 A (bez ładowania). Zapas „Ostrożnego” średnio kosztuje, więc dawniej Sterowanie by go nie wpisało."""
    dom = niepewne(17.0, 50.0, 20.0)
    dom.nast["number.a"] = 0.0
    _, s, jedz = program(monkeypatch, dom, "cautious")
    x = jedz(dom.now + timedelta(minutes=5))[-1]
    print("oszczędność", x["oszczednosc_p"], x["wymagane"], [(p["klucz"], p["noc_proc"], p["oczekiwany_p"]) for p in x["decyzja"]["podejscia"]])
    assert x["wymagane"] and x["oszczednosc_p"] < 10
    jedz(T0 + timedelta(hours=25.5), co=10)
    assert dom.level >= Z.noc(x, "01")[-1]["bateria"] - 7 and dom.pobor > 1.5, (dom.level, dom.zapisy)


def test_a_lost_forecast_keeps_the_reserve_and_a_lost_battery_reading_writes_nothing(monkeypatch, ekran):      # noqa: F811
    monkeypatch.setitem(Z.SUN, 1, 9.0)
    dom = ekran(17.5, 50.0, d1=1.0)
    stany = dom.states
    brak = {"sensor.s0", "sensor.s1", "sensor.s2"}
    monkeypatch.setattr(dom, "states", lambda: {k: ({**v, "state": "unavailable", "attributes": {}} if k in brak else v) for k, v in stany().items()})
    r, s, jedz = program(monkeypatch, dom, "cautious")
    x = jedz(dom.now + timedelta(minutes=5))[-1]
    assert Z.noc(x, "01")[-1]["bateria"] >= 75                         # bez prognozy słońca nie liczy na słońce
    brak.add("sensor.soc")
    ile = len(dom.zapisy)
    for _ in range(3):
        dom.krok()
        dom.now += Z.M5
        Z.Zegar.AT = dom.now
        r.run_now()
    assert s.last_error and len(dom.zapisy) == ile                      # nic na ślepo, a ekran mówi dlaczego


def test_a_plan_from_before_the_change_loses_its_priority():
    plan = [{"t": f"2027-01-01T0{h}:{m}", "tanie": 1 <= h < 8, "bateria": 60} for h in range(9) for m in ("00", "30")]
    snap, now = {"decyzja": {"klucz": "plan_room"}, "ryzyko": {"ustawienie": "bold"}, "plan": plan}, datetime(2027, 1, 1, 3)
    cfg = lambda r: Z.config("pl", risk=r)      # noqa: E731
    assert LV._before(snap, cfg("bold"), now) == ("plan_room", .6) and LV._before(snap, cfg("cautious"), now) == (None, None)
    assert LV._before(None, cfg("bold"), now) == (None, None)
