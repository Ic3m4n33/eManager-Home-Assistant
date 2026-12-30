"""Bilans energii i rozdzielacz nadwyżki: skąd jest każdy wat, ile jest wart i kto go dostaje."""
import random
from datetime import datetime, timedelta

import pytest

from domplan.ha import bilans as BL
from domplan.ha import rozdzielacz as RZ
from domplan.ha.flow import solar_surplus_w

NOW = datetime(2026, 6, 1, 12, 0)


def flow(pv=0, dom=500, bat=0, car=0, water=0, **kw):
    load = dom + car + water
    return {"pv": pv, "dom": load, "bateria": bat, "siec": load + bat - pv, "siec_znana": True, "bateria_znana": True, "dom_znany": True,
            "urzadzenia": [{"id": "auto", "kategoria": "ev", "w": car}, {"id": "eddi", "kategoria": "ciepla_woda", "w": water}], **kw}


def test_every_watt_has_one_source_and_one_sink():
    R = random.Random(1)
    for _ in range(3000):
        f = flow(R.uniform(0, 8000), R.uniform(0, 4000), R.uniform(-5000, 5000), R.choice([0, R.uniform(0, 7400)]), R.choice([0, R.uniform(0, 3000)]))
        b = BL.licz(f)
        assert b.pewny and abs(b.straty) < 1e-6
        assert all(abs(sum(b.skad[k].values()) - b.moc[k]) < 1e-6 for k in BL.SINKS)
        assert abs(sum(b.z(k, "slonce") for k in BL.SINKS) - f["pv"]) < 1e-6
        assert b.z("bateria", "bateria") == b.z("eksport", "siec") == 0


def test_the_balance_agrees_with_the_solar_surplus_rule():
    R = random.Random(2)
    for _ in range(3000):
        f = flow(R.uniform(0, 8000), R.uniform(0, 4000), R.uniform(-5000, 5000), R.uniform(0, 7400), R.choice([0, 2000]))
        assert max(0, solar_surplus_w(f, f["urzadzenia"][0]["w"])) == pytest.approx(BL.licz(f).nadwyzka(["auto"]), abs=1e-6)


def test_battery_sold_to_the_grid_is_not_surplus():
    b = BL.licz(flow(pv=300, dom=500, bat=-3000))
    assert b.nadwyzka() == 0 and b.z("eksport", "bateria") == 2800


@pytest.mark.parametrize("gap", [{"siec_znana": False}, {"bateria_znana": False}, {"dom_znany": False}, {"przyblizone": True}, {"pv": None}])
def test_a_missing_reading_makes_the_balance_uncertain(gap):
    assert not BL.licz({**flow(pv=5000), **gap}).pewny


def rows(level, exp=5.0, eks=0.0):
    return [{"t": f"{NOW + i * timedelta(minutes=30):%Y-%m-%dT%H:%M}", "cena": 15.0 if i >= 26 else 30.0, "tanie": i >= 26, "cena_eks": exp,
             "bateria": level(i), "eksport": eks if level(i) >= 97 else 0, "stan": "normal"} for i in range(40)]


def test_what_a_kwh_of_sun_is_worth():
    empty, enough, full = (RZ.wartosci(rows(f, eks=1.0), 10, 13.8, False) for f in (lambda i: max(10, 60 - 4 * i), lambda i: 60, lambda i: min(100, 80 + 5 * i)))
    assert (empty["bateria"], enough["bateria"][1], full["bateria"]) == ((27.0, "wieczor"), "noc", (5.0, "pelna"))
    later = rows(lambda i: 60)
    later[14].update(stan="export", cena_eks=40.0)                 # wieczorem plan sprzedaje z baterii za 40 p
    assert RZ.wartosci(later, 10, None, False)["bateria"] == (36.0, "sprzeda")
    assert empty["woda"] == (13.8, "olej") and RZ.wartosci(rows(lambda i: 60), 10, None, False)["woda"] == (15.0, "tanie")
    assert RZ.wartosci(rows(lambda i: 60), 10, 13.8, True)["woda"][0] == 0 and RZ.wartosci([], 10, None, False) is None


def test_order_follows_value_but_not_small_changes():
    v = lambda car, water: {"bateria": (27, ""), "auto": (car, ""), "woda": (water, ""), "siec": (5, "")}      # noqa: E731
    first = RZ.kolejnosc(v(15, 13.8), "oplacalnosc", [])
    assert first == ["bateria", "auto", "woda", "siec"]
    assert RZ.kolejnosc(v(13.5, 13.8), "oplacalnosc", first) == first
    assert RZ.kolejnosc(v(12.5, 13.8), "oplacalnosc", first)[1] == "woda"
    assert RZ.kolejnosc(v(15, 13.8), "woda", [])[:3] == ["bateria", "woda", "auto"]


def share(f, order, minutes=6, M=None):
    M, b = M or RZ.Pamiec(), BL.licz(f)
    for i in range(minutes):
        p = RZ.rozdziel(b, {}, order, M, NOW + timedelta(minutes=i), True, True, 32)
    return p


def test_two_devices_never_get_the_same_watt():
    f = flow(pv=5500, dom=500)
    p = share(f, ["bateria", "woda", "auto", "siec"])
    assert p["woda"] and p["auto_w"] == 2000                      # 5 kW nadwyżki: 3 kW wody zostaje nietknięte
    assert share(f, ["bateria", "auto", "woda", "siec"])["auto_w"] == 5000
    p = share(f, ["bateria", "siec", "auto", "woda"])              # sieć płaci najwięcej – nikt nie bierze
    assert p["auto_w"] == 0 and not p["woda"]


def test_the_car_waits_for_steady_sun_and_survives_a_short_cloud():
    order, M = ["bateria", "auto", "woda", "siec"], RZ.Pamiec()
    assert share(flow(pv=3000), order, 4, M)["auto_w"] == 0
    assert share(flow(pv=3000), order, 5, M)["auto_w"] == 2500
    assert share(flow(pv=600), order, 2, M)["auto_w"] == 1380
    assert share(flow(pv=600), order, 1, M)["auto_w"] == 0


def test_the_reason_is_a_full_sentence_in_both_languages():
    val = {"bateria": (27, "wieczor"), "auto": (15, "tanie"), "woda": (13.8, "olej"), "siec": (5, "sprzedaz")}
    base = {"auto": True, "woda": True, "przydzial": {"auto_w": 2500}, "kolej": [{"co": k} for k in val]}
    for stan, f in (("auto", flow(pv=3000)), ("woda", flow(pv=3000)), ("siec", flow(pv=3000)), ("bateria", flow(pv=2000, bat=1500)), ("brak_slonca", flow())):
        for reason in ("wieczor", "noc", "pelna", "sprzeda"):
            z = RZ.zdanie({**base, "stan": stan}, BL.licz(f), {**val, "bateria": (27, reason)}, "oplacalnosc")
            assert all(z[k][0].isupper() and z[k].endswith(".") and len(z[k]) > 40 for k in ("pl", "en"))
    assert RZ.zdanie({**base, "stan": "auto"}, BL.licz(flow(pv=3000)), val, "auto")["pl"] == (
        "Bateria bierze tyle słońca, ile może, a pozostałe 2,5 kW najlepiej dać teraz autu: ładowanie go w najtańszych godzinach "
        "kosztowałoby 15 p za kWh, a sieć płaci teraz 5 p. Ma pierwszeństwo zgodnie z Twoim wyborem.")
