"""Pompa w planie: ile naprawdę kosztuje dodatkowa kWh, kiedy przyciszyć pompę, kiedy zrobić zapas, a kiedy jej nie ruszać."""
from datetime import datetime, timedelta

from test_pump_control import Pump

from domplan.ha import pompa_ster as PS
from domplan.ha import pompaplan as PP
from domplan.ha.store import Store

D0 = datetime(2026, 12, 29)
CTL = {"tryb": "sterowanie", "pompa": {"tryb": "inteligentny"}}


def rows(price, n=96, **per):
    out = []
    for i in range(n):
        t = D0 + i * PP.HALF
        r = {"t": t.strftime("%Y-%m-%dT%H:%M"), "cena": price(t.hour), "cena_eks": 5.0, "tanie": t.hour < 7, "import": 0.5, "eksport": 0.0, "stan": "normal"}
        r.update({k: f(t.hour) for k, f in per.items()})
        out.append(r)
    return out


night = lambda h: 8.0 if h < 7 else 25.0                                       # noqa: E731
peak = lambda h: 45.0 if 16 <= h < 19 else 25.0                                # noqa: E731


def hours(p):
    return [(b["od"][8:13], b["do"][8:13], b["zamiar"]) for b in p["godziny"]]


def test_dear_peak_is_eased_after_storing_heat():
    p = PP.policz(rows(peak), CTL, True, D0)
    assert hours(p) == [("29T12", "29T15", "magazynuj"), ("29T16", "29T19", "oszczedzaj"), ("30T12", "30T15", "magazynuj"), ("30T16", "30T19", "oszczedzaj")]
    assert p["godziny"][1]["zysk_p_kwh"] == 20


def test_heat_is_stored_just_before_power_gets_dear():
    p = PP.policz(rows(night), CTL, True, D0)
    assert hours(p) == [("29T04", "29T07", "magazynuj"), ("29T21", "30T00", "oszczedzaj"), ("30T04", "30T07", "magazynuj")]
    assert p["godziny"][0]["zysk_p_kwh"] == 12.0                               # 25 / 1,25 − 8


def test_battery_that_lasts_makes_every_hour_cost_the_same():
    """Dom na baterii do tanich godzin: przesuwanie ciepła nic nie daje, choć taryfa ma 8 i 25 pensów."""
    r = rows(night, **{"import": lambda h: 2.0 if h < 7 else 0.0})
    v = PP.wartosci(r)
    assert v[0] == 8.0 and abs(v[20] - 8 / .9) < 1e-9 and not PP.policz(r, CTL, True, D0)["godziny"]


def test_battery_that_runs_out_makes_the_whole_day_dear():
    r = rows(night, **{"import": lambda h: 2.0 if h < 7 else 0.5 if h >= 20 else 0.0})
    assert PP.wartosci(r)[20] == 25.0 and hours(PP.policz(r, CTL, True, D0))[0] == ("29T04", "29T07", "magazynuj")


def test_small_differences_and_full_fuse_leave_the_pump_alone():
    assert not PP.policz(rows(lambda h: 28.0 if 16 <= h < 19 else 25.0), CTL, True, D0)["godziny"]
    r = rows(night, **{"import": lambda h: 5.0 if h < 7 else 0.5})
    store = lambda a: [x for x in hours(PP.policz(r, CTL, True, D0, a)) if x[2] == "magazynuj"]                # noqa: E731
    assert not store(60) and store(100)


def test_only_smart_mode_and_only_a_pump_we_can_set():
    for c, jest in (({**CTL, "pompa": {"tryb": "komfort"}}, True), ({**CTL, "pompa": {"tryb": "reczny"}}, True), ({**CTL, "tryb": "doradca"}, True), (CTL, False)):
        assert PP.policz(rows(peak), c, jest, D0) is None
    assert PP.policz(rows(peak), {**CTL, "tryb": "proba"}, True, D0)["wykonuje"] is False


def test_plan_keeps_away_from_a_sale_and_judges_it():
    sale = lambda h: "export" if 17 <= h < 19 else "normal"                    # noqa: E731
    out = lambda h: 1.0 if 17 <= h < 19 else 0.0                               # noqa: E731
    good = PP.policz(rows(lambda h: 25.0, stan=sale, eksport=out, cena_eks=lambda h: 40.0), CTL, True, D0)
    bad = PP.policz(rows(lambda h: 25.0, stan=sale, eksport=out, cena_eks=lambda h: 20.0), CTL, True, D0)
    assert good["sprzedaz_oplaca"] is True and bad["sprzedaz_oplaca"] is False
    for b in good["godziny"]:
        assert b["do"][8:] <= "29T16:00" or b["od"][8:] >= "29T20:00"


def snap(p, z="oszczedzaj", od=17, do=19, **kw):
    p.store.latest = {"czas": p.now.strftime("%Y-%m-%dT%H:%M"), "pompa_plan": {"godziny": [
        {"od": f"2026-12-29T{od}:00", "do": f"2026-12-29T{do}:00", "zamiar": z, "zysk_p_kwh": 20.0}] if z else [], "sprzedaz_oplaca": None, **kw}}


def go(p, n):
    for _ in range(n):
        r = p.step(PS.zamiar(p.store, p.now))
    return r


def test_pump_follows_the_plan_and_gets_its_settings_back():
    for z, curve in (("oszczedzaj", "-3"), ("magazynuj", "2")):
        p = Pump()
        snap(p, z)
        r = go(p, 30)
        assert p.get("SET5") == curve and r["stan"] == z and "19:00" in r["powod"]["pl"]
        snap(p, None)                                                          # nowe przeliczenie już tego bloku nie widzi
        go(p, 60)
        assert p.get("SET5") == curve and len(p.calls) == 2                    # zaczęta zmiana trwa do swojej godziny
        go(p, 45)
        assert p.back() and len(p.calls) == 4


def test_old_plan_is_not_followed():
    p = Pump()
    snap(p)
    p.store.latest["czas"] = (p.now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M")
    go(p, 5)
    assert not p.calls


def test_sale_comes_first_unless_making_up_the_heat_costs_more():
    now, s = D0 + timedelta(hours=17), Store(None)
    s.sale_update(trwa={"od": "2026-12-29T17:00:00", "do": "19:00"})
    s.latest = {"czas": "2026-12-29T17:00", "pompa_plan": {"godziny": [], "sprzedaz_oplaca": True}}
    assert PS.zamiar(s, now)["zamiar"] == "oszczedzaj"
    s.latest["pompa_plan"]["sprzedaz_oplaca"] = False
    assert PS.zamiar(s, now)["zamiar"] == "normalnie"
