"""Porównanie taryf i kalkulator roku: liczby muszą się zgadzać z rachunkiem, którego da się dopilnować na palcach."""
import math
from dataclasses import replace
from datetime import date, datetime, time, timedelta

import pytest

from domplan.ha import dni as DN
from domplan.ha import reports as RP
from domplan.ha import taryfy as TA
from domplan.ha.store import Store
from domplan.inputs import Rate, Tariff
from house import config

DZIS = date(2026, 12, 20)
ECO = {"nazwa": "Eco", "stawki": [{"od": "00:30", "do": "07:30", "pensy": 15}, {"od": "07:30", "do": "00:30", "pensy": 30}], "eksport": 5, "stala": 60}


def cfg(**k):
    return config(**{"battery_kwh": 9.5, "tariff": Tariff((Rate(time(0), time(0), 25.0),), 5.0), "standing_pence": 60.0} | k)


def halves(n=16, sun=6.0, ev=False, load=.25):
    out = {}
    for k in range(1, n + 1):
        s = sun * (1.4 if k % 2 else .6)
        out[(DZIS - timedelta(days=k)).isoformat()] = {"zu": [load] * 48, "soc": [50] * 48, "pv": [s * max(0, math.sin((i - 16) / 16 * math.pi)) / 10.15 if 16 < i < 32 else 0 for i in range(48)],
                                                        **({"ev": [3.5 if 36 <= i < 40 and k % 3 == 0 else 0 for i in range(48)], "dom": [load] * 48} if ev else {})}
    return out


def test_same_tariff_costs_the_same_and_cheap_nights_win():
    t = [TA.sprawdz({"nazwa": "Kopia", "stawki": [{"od": "00:00", "do": "00:00", "pensy": 25}], "eksport": 5, "stala": 60}), TA.sprawdz(ECO)]
    w = TA.porownaj(cfg(), t, halves(), {}, DZIS)
    a, b, c = w["taryfy"]
    assert a["id"] == "obecna" and b["razem"] == a["razem"] and b["taniej_p"] == 0 and w["ile"] == 16 and not w["malo"]
    assert c["taniej_p"] > 25 and c["niepewnosc_p"] < c["taniej_p"]
    # na palcach: 12 kWh domu − 6 kWh słońca (część traci bateria); stała cena 25 p + opłata 60 p
    assert 60 + 25 * 5.5 < a["razem"] < 60 + 25 * 8.5
    for r in w["taryfy"]:
        assert sum(r["dni"]) / 16 == pytest.approx(r["razem"], abs=.1)


def test_without_battery_the_bill_is_exact():
    w = TA.porownaj(cfg(battery_kwh=.01), [TA.sprawdz(ECO)], halves(sun=0), {}, DZIS)
    assert w["taryfy"][0]["dom"] == pytest.approx(12 * 25, rel=.01) and w["taryfy"][1]["dom"] == pytest.approx(.25 * (14 * 15 + 34 * 30), rel=.01)


def test_car_moves_to_cheap_hours_and_never_uses_the_battery():
    h = halves(15, sun=0, ev=True)
    w = TA.porownaj(cfg(), [TA.sprawdz(ECO)], h, {}, DZIS)
    a, e = w["taryfy"]
    assert w["auto"] and a["auto"] == pytest.approx(14 / 3 * 25, rel=.02) and e["auto"] == pytest.approx(14 / 3 * 15, rel=.02)
    bez = TA.porownaj(cfg(), [], halves(15, sun=0), {}, DZIS)["taryfy"][0]
    assert a["dom"] == pytest.approx(bez["dom"], abs=.1)


def test_surplus_goes_to_the_heater_before_the_grid():
    sl = DN._sloty(DZIS, [0.0] * 48, [0.0] * 48, Tariff((Rate(time(0), time(0), 20.0),), 5.0))
    eks = [1.0 if i == 26 else 0.0 for i in range(48)]
    koszt, kwh = DN._luzny([.5 if i in (26, 27) else 0 for i in range(48)], sl, eks)
    assert eks[26] == .5 and (koszt, kwh) == (10.0, .5)


def test_export_price_by_the_hour():
    t = TA.sprawdz({**ECO, "stawki": [ECO["stawki"][0], {"od": "07:30", "do": "16:00", "pensy": 27}, {"od": "16:00", "do": "19:00", "pensy": 40, "eks": 33}, {"od": "19:00", "do": "00:30", "pensy": 27}]})
    tar = TA.zbuduj(t, [DZIS], None)
    assert tar.export_at(datetime(2026, 12, 20, 17)) == 33 and tar.export_at(datetime(2026, 12, 20, 12)) == 5 and tar.import_at(datetime(2026, 12, 20, 17)) == 40
    bez, z = (TA.porownaj(cfg(), [t], halves(), {}, DZIS, s)["taryfy"][1] for s in (None, 20))
    assert z["eksport"] > bez["eksport"] + 20 and z["razem"] < bez["razem"]                        # sprzedaż z baterii liczona tylko, gdy jest włączona


def test_half_hourly_current_tariff_uses_only_days_with_real_prices():
    c = cfg(tariff=Tariff((), 5.0, half_hourly=(("2026-12-20T00:00", 9.0),)))
    ceny = {(datetime(2026, 12, 10) + i * DN.HALF).strftime("%Y-%m-%dT%H:%M"): [10.0 + 20 * (i % 48 in range(32, 38)), None] for i in range(48 * 10)}
    w = TA.porownaj(c, [TA.sprawdz(ECO)], halves(), ceny, DZIS)
    assert w["od"] == "2026-12-10" and w["ile"] == 10 and w["malo"] and w["taryfy"][0]["razem"] < w["taryfy"][1]["razem"]
    assert TA.porownaj(c, [TA.sprawdz(ECO)], halves(), {}, DZIS)["za_malo"] == 0


def test_days_with_holes_are_left_out():
    h = halves(6)
    k = sorted(h)
    h[k[0]]["zu"][10:20] = [None] * 10
    h[k[1]]["zu"][10] = None
    d = TA.dni_domu(h, DZIS)
    assert len(d) == 5 and d[0].dom[10] == .25


@pytest.mark.parametrize("b", [{}, {"nazwa": "x"}, {"nazwa": "x", "stawki": [{"od": "00:00", "do": "07:00", "pensy": 5}]}, {**ECO, "stala": "abc"}, {**ECO, "eksport": -1},
                               {"nazwa": "x", "stawki": [{"od": "00:00", "do": "00:00", "pensy": ""}]}, {"nazwa": "x", "stawki": [{"od": "00:00", "do": "00:00", "pensy": 5, "dni": "work"}]}])
def test_bad_tariff_is_refused_in_both_languages(b):
    with pytest.raises(TA.TariffError) as e:
        TA.sprawdz(b)
    assert e.value.msg["pl"] and e.value.msg["en"]


# ---- rok ------------------------------------------------------------------------------------------------------------
def niebo(t):
    h, dl = t.hour + t.minute / 60, 12 - 4 * math.cos(2 * math.pi * (t.timetuple().tm_yday + 10) / 365)
    x = (h - 12 + dl / 2) / dl
    return 2 * math.sin(x * math.pi) if 0 < x < 1 else 0.0


def rok(c=None, z=None, days=None, lista=(), **k):
    c = c or cfg()
    b = TA.rok_domu(c, days or {}, halves(ev=k.pop("ev", False)), niebo, DZIS, k.get("zuzycie_rok"))
    return b, TA.policz_rok(c, list(lista), b, TA.zmiana({**(z or {}), **k}), {})


def test_no_change_means_no_saving_and_the_months_make_sense():
    b, w = rok()
    assert w["dzis"] == w["po"] and w["taniej_p"] == 0 and b["zmierzone"] == []
    assert w["dzis"]["miesiace"][6] < w["dzis"]["miesiace"][0] and 3500 < b["zu_rok"] < 4500 and b["pv_rok"] > 1000


def test_bigger_battery_and_cheap_nights_pay_back():
    t = TA.sprawdz(ECO)
    _, a = rok(z={"taryfa": t["id"]}, lista=[t])
    _, b = rok(z={"taryfa": t["id"], "bateria_kwh": 0.0}, lista=[t])
    assert a["po"]["rok_p"] < b["po"]["rok_p"] - 5000 and a["taniej_p"] > 3000
    _, c = rok(z={"pv_kwp": 10, "cena": 4000})
    assert c["taniej_p"] > 0 and c["zwrot_lat"] == round(400000 / c["taniej_p"], 1)


def test_measured_months_replace_guesses_and_bill_scales():
    days = {(DZIS - timedelta(days=k)).isoformat(): {"zu_kwh": 20.0, "pv_kwh": 3.0} for k in range(1, 60)}
    b, _ = rok(days=days)
    assert b["zmierzone"] == [11, 12] and sum(sum(d.dom) for d in b["dni"][44:48]) / 4 == pytest.approx(20, abs=.1)
    b, _ = rok(days=days, zuzycie_rok=5000)
    assert b["zu_rok"] == pytest.approx(5000, abs=2)


def test_heat_pump_and_car_added():
    _, w = rok(z={"cieplo_kwh": 12000, "scop": 4, "stare_ogrzewanie": 1200})
    assert w["po"]["import_kwh"] - w["dzis"]["import_kwh"] == pytest.approx(3000, rel=.2) and w["stare_p"] == 120000
    _, w = rok(z={"auto_kwh": 2500})
    assert w["po"]["import_kwh"] - w["dzis"]["import_kwh"] == pytest.approx(2500, rel=.05)


# ---- zapis ----------------------------------------------------------------------------------------------------------
def test_separate_readings_and_prices_are_kept(tmp_path):
    t = datetime(2026, 12, 1, 10)
    st = Store(tmp_path)
    st.record_halves(RP.halves([(t, .5, .1)], [], None, {"ev": [(t, 3.5)], "dom": [(t, .5)]}))
    st.record_halves(RP.halves([(t + DN.HALF, .6, .1)], []))                                     # bez auta w tym przebiegu: stare zostaje
    assert st.halves_copy()["2026-12-01"]["ev"][20] == 3.5 and st.halves_copy()["2026-12-01"]["zu"][20:22] == [.5, .6]
    st.record_prices((("2026-12-01T10:00", 12.3456),), None)
    assert Store(tmp_path).prices_copy() == {"2026-12-01T10:00": [12.346, None]}
    st.set_tariffs(lista=[TA.sprawdz(ECO)])
    assert st.export_bundle() and Store(tmp_path).tariffs_copy()["lista"][0]["nazwa"] == "Eco"


def test_dataclass_days_are_not_changed_by_the_what_if():
    d = [DN.Dzien(date(2026, 1, 7), [1.0] * 48, [0.0] * 48)]
    TA._wariant(cfg(), d, TA.zmiana({"cieplo_kwh": 1000, "auto_kwh": 1000}))
    assert d[0].dom[0] == 1.0 and d[0].luzne == {} and replace(d[0]) == d[0]
