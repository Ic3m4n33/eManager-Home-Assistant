"""Obwody domu: rozpoznanie mierników, nic nie liczy się dwa razy, wyjątkowy dzień nie zmienia prognozy, koszty, przebiegi, ostrzeżenia."""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from house import House, config, typical_days

from domplan.ha import devices as DV
from domplan.ha import notify as NT
from domplan.ha import obwody as OB
from domplan.ha.live import run_once
from domplan.ha.store import Store
from domplan.inputs import Rate, Tariff

UTC = ZoneInfo("UTC")
S0 = datetime(2026, 12, 1)
D48 = 48


def ent(i, plat, name=None, dev="d1", devname="", uid="", unit="W", klasa="power", stan="120", klucz="", model=""):
    return {"klucz": klucz or uid, "model": model, "id": i, "nazwa": name or i, "stan": stan, "jednostka": unit, "domena": "sensor", "klasa": klasa, "platforma": plat, "uid": uid,
            "urzadzenie": dev, "nazwa_urz": devname}


def row(i, kd="inne", nad=None, name=None):
    return {"encja": i, "nazwa": name or i, "rodzaj": kd, "nad": nad}


def starts(days):
    return [S0 + timedelta(minutes=30 * i) for i in range(days * D48)]


# ------------------------------------------------------------ wykrywanie
def test_emporia_cloud_channels_are_told_apart_by_their_fixed_id():
    g = "sensor.emporia_vue.instant.99-"
    found = {r["encja"]: r for r in OB.find([
        ent("sensor.dom", "emporia_vue", "Dom Power Minute Average", uid=g + "1,2,3"),
        ent("sensor.a", "emporia_vue", "Kitchen Power Minute Average", "d2", uid=g + "4"),
        ent("sensor.a_kwh", "emporia_vue", "Kitchen Energy Today", "d2", uid="sensor.emporia_vue.1D.99-4", unit="kWh", klasa="energy"),
        ent("sensor.bal", "emporia_vue", "Dom Balance Power", "d3", uid=g + "Balance"),
        ent("sensor.do_sieci", "emporia_vue", "Dom MainsToGrid Power", "d4", uid=g + "MainsToGrid")], [])}
    assert {k: v["rodzaj"] for k, v in found.items()} == {"sensor.dom": "glowny", "sensor.a": "kuchnia", "sensor.bal": "reszta"}
    assert [k for k, v in found.items() if v["polecany"]] == ["sensor.a"] and found["sensor.a"]["nazwa"] == "Kitchen"


def test_esphome_names_are_the_users_own_and_the_inverter_on_esphome_is_not_a_circuit():
    es = [ent("sensor.vue_pralka_moc", "esphome", "Emporia Pralka Moc", "vue", "Emporia"), ent("sensor.vue_lod", "esphome", "Emporia Lodówka", "vue", "Emporia"),
          ent("sensor.vue_c7", "esphome", "Emporia Circuit 7 Power", "vue", "Emporia"), ent("sensor.vue_total", "esphome", "Emporia Total Power", "vue", "Emporia"),
          ent("sensor.vue_ret", "esphome", "Emporia Total Power Return", "vue", "Emporia"), ent("sensor.vue_xyz", "esphome", "Emporia Zosia", "vue", "Emporia"),
          ent("sensor.inw_dom", "esphome", "Inwerter Moc domu", "inw", "Inwerter"), ent("sensor.inw_backup", "esphome", "Inwerter Backup", "inw", "Inwerter")]
    f = {r["encja"]: r for r in OB.find(es, [{"kategoria": "falownik", "encje": {"zuzycie_domu": "sensor.inw_dom"}}])}
    assert {k: v["rodzaj"] for k, v in f.items()} == {"sensor.vue_pralka_moc": "pralka", "sensor.vue_lod": "lodowka", "sensor.vue_c7": "inne",
                                                      "sensor.vue_total": "glowny", "sensor.vue_xyz": "inne"}
    assert f["sensor.vue_pralka_moc"]["nazwa"] == "Pralka" and f["sensor.vue_xyz"]["polecany"] and not f["sensor.vue_c7"]["polecany"]


@pytest.mark.parametrize("plat", sorted(OB.METERS))
def test_every_meter_integration_is_found_without_knowing_entity_names(plat):
    assert [r["encja"] for r in OB.find([ent("sensor.cokolwiek", plat, "Zmywarka"), ent("sensor.v", plat, "Zmywarka V", unit="V", klasa="voltage")], [])] == ["sensor.cokolwiek"]


def test_things_that_are_not_circuits_are_left_out():
    e = [ent("sensor.emanager_x", "mqtt"), ent("sensor.plug", "shelly", "Zmywarka"), ent("sensor.obce", "solcast_solar"), ent("sensor.q", "shelly", "Kitchen reactive power", klasa="reactive_power")]
    assert OB.find(e, [{"kategoria": "gniazdko", "encje": {"moc": "sensor.plug"}}]) == []


def test_names_and_parents_from_the_energy_panel_carry_over():
    e = [ent("sensor.kitchen_power", "esphome", "K1"), ent("sensor.kitchen_daily_energy", "esphome", "K1 E", unit="kWh", klasa="energy"),
         ent("sensor.oven_power", "nieznana", "O", "d9"), ent("sensor.oven_energy", "nieznana", "O E", "d9", unit="kWh", klasa="energy"),
         ent("sensor.licznik_kwh", "nieznana", "Freezer", "d8", unit="kWh", klasa="energy"), ent("sensor.other_power", "esphome", "X")]
    f = {r["encja"]: r for r in OB.find(e, [], [{"energia": "sensor.kitchen_daily_energy", "nazwa": "Kitchen ring"}, {"energia": "sensor.oven_energy", "moc": None, "nazwa": "Oven", "nad": "sensor.kitchen_daily_energy"},
                                                {"energia": "sensor.licznik_kwh"}])}
    assert f["sensor.kitchen_power"]["nazwa"] == "Kitchen ring" and f["sensor.oven_power"]["nad"] == "sensor.kitchen_power" and f["sensor.oven_power"]["rodzaj"] == "piekarnik"
    assert f["sensor.licznik_kwh"]["rodzaj"] == "zamrazarka" and "sensor.kitchen_daily_energy" not in f


@pytest.mark.parametrize("name,want", [("Dishwasher", "zmywarka"), ("Washer", "pralka"), ("Tumble Dryer", "suszarka"), ("Zmywarka", "zmywarka"), ("Lodówka w garażu", "lodowka"),
                                       ("Heat Pump", "pompa"), ("Pompa ciepła", "pompa"), ("Płyta indukcyjna", "plyta"), ("EV Charger", "auto"), ("Level 2", "inne"), ("Ring main upstairs", "gniazdka"),
                                       ("Bedroom", "inne"), ("Underfloor heating", "ogrzewanie"), ("Phase A Power", "glowny"), ("Oświetlenie", "swiatlo"), ("Water heater", "woda")])
def test_kind_is_only_a_hint_from_the_name(name, want):
    assert OB.guess_kind(name) == want


# ten sam dom, inne integracje: identyfikatory i klucze z kodu integracji, nazwy w różnych językach
HOMES = {
    "Shelly Pro 3EM po niemiecku": ([ent("sensor.a", "shelly", "Zähler Phase A Leistung", devname="Zähler", uid="x-em:0-a_act_power", klucz="power_with_phase_name"),
                                     ent("sensor.t", "shelly", "Zähler Leistung", devname="Zähler", uid="x-em:0-total_act_power"),
                                     ent("sensor.s", "shelly", "Zähler Scheinleistung", devname="Zähler", uid="x-em:0-total_aprt_power")], {"sensor.a": "glowny", "sensor.t": "glowny"}, []),
    "Shelly Pro EM-50 z nazwanymi kanałami": ([ent("sensor.c0", "shelly", "Rozdzielnia Geschirrspüler Leistung", devname="Rozdzielnia", uid="x-em1:0-power_em1", klucz="power_with_channel_name"),
                                               ent("sensor.c1", "shelly", "Rozdzielnia Energy meter 1 power", devname="Rozdzielnia", uid="x-em1:1-power_em1")],
                                              {"sensor.c0": "zmywarka", "sensor.c1": "inne"}, ["sensor.c0"]),
    "gniazdka po francusku": ([ent("sensor.f1", "tplink", "Lave-linge Consommation actuelle", "f1", "Lave-linge", "a_current_power_w", klucz="current_consumption"),
                               ent("sensor.f2", "tapo", "Réfrigérateur Puissance", "f2", "Réfrigérateur"), ent("sensor.f3", "zha", "Sèche-linge Puissance", "f3", "Sèche-linge", unit="kW")],
                              {"sensor.f1": "pralka", "sensor.f2": "lodowka", "sensor.f3": "suszarka"}, ["sensor.f1", "sensor.f2", "sensor.f3"]),
    "HomeWizard po niderlandzku": ([ent("sensor.p1", "homewizard", "P1 Vermogen", "p", "P1 meter", "x_active_power_w", model="Wi-Fi P1 Meter"),
                                    ent("sensor.sk", "homewizard", "Vaatwasser Vermogen", "s", "Vaatwasser", "y_active_power_w", model="Wi-Fi Energy Socket")],
                                   {"sensor.p1": "glowny", "sensor.sk": "zmywarka"}, ["sensor.sk"]),
    "Sense": ([ent("sensor.m", "sense", "Sense Usage", "m", "Sense", "77-active-usage"), ent("sensor.pr", "sense", "Sense Production", "m", "Sense", "77-active-production"),
               ent("sensor.on", "sense", "Always On Power", "on", "Always On", "77-always_on-usage"), ent("sensor.fr", "sense", "Fridge Power", "fr", "Fridge", "77-ab12-usage")],
              {"sensor.m": "glowny", "sensor.on": "reszta", "sensor.fr": "lodowka"}, ["sensor.fr"]),
    "gniazdko tylko z licznikiem kWh": ([ent("sensor.z", "zha", "Waschmaschine Energie", "z", "Waschmaschine", unit="kWh", klasa="energy"),
                                         ent("sensor.x1", "tuya", "A", "q", unit="kWh", klasa="energy"), ent("sensor.x2", "tuya", "B", "q", unit="kWh", klasa="energy")],
                                        {"sensor.z": "pralka"}, ["sensor.z"]),
    "miernik chwilowo bez odczytu": ([ent("sensor.u", "sonoff", "Lodówka Moc", stan="unavailable")], {"sensor.u": "lodowka"}, ["sensor.u"]),
}


@pytest.mark.parametrize("home", HOMES)
def test_other_peoples_homes(home):
    ents, kinds, ticked = HOMES[home]
    f = OB.find(ents, [])
    assert {r["encja"]: r["rodzaj"] for r in f} == kinds and sorted(r["encja"] for r in f if r["polecany"]) == ticked
    left = {r["encja"] for r in OB.others(ents, [], f)}
    assert left == {e["id"] for e in ents} - set(kinds)                                # nierozpoznane da się wskazać z listy


def test_names_lose_the_word_power_in_any_language():
    e = [ent("sensor.f1", "tplink", "Lave-linge Consommation", "f1", "Lave-linge"), ent("sensor.f2", "shelly", "Küche Leistung", "f2", "Küche"), ent("sensor.f3", "sonoff", "Moc", "f3", "Pralka")]
    assert [r["nazwa"] for r in sorted(OB.find(e, []), key=lambda r: r["encja"])] == ["Lave-linge", "Küche", "Pralka"]


def test_an_unknown_meter_can_be_pointed_at_and_saved():
    e = [ent("sensor.dziwny", "moj_wlasny", "Coś"), ent("sensor.temp", "moj_wlasny", "T", unit="°C", klasa="temperature")]
    assert OB.find(e, []) == [] and [r["encja"] for r in OB.others(e, [], [])] == ["sensor.dziwny"]
    lista = OB.validate({"lista": [row("sensor.dziwny", "pralka")]}, {"sensor.dziwny"}, set())["lista"]
    assert [r["encja"] for r in OB.find(e, [{"kategoria": "obwody", "encje": {}, "parametry": {"lista": lista}}])] == ["sensor.dziwny"]


def test_statistics_of_an_energy_counter_become_power():
    out = {}
    OB._fill(out, [{"start": 1767225600000, "change": .5}, {"start": 1767229200000, "change": -3}], 60, UTC)
    assert len(out) == 24 and sorted(set(out.values())) == [0, 500]


# ------------------------------------------------------------ zapis
def test_saving_checks_the_list_and_keeps_one_list_per_home():
    dev = {"kategoria": "obwody", "parametry": {"lista": [row("sensor.a", "kuchnia"), row("sensor.b", "piekarnik", "sensor.a"), row("sensor.t", "glowny"), row("sensor.c", "inne", "sensor.t")]}}
    known = {f"sensor.{x}" for x in "abct"} | {"sensor.load"}
    ov, recalc = DV.save_device({}, dev, known)
    assert recalc and [r["nad"] for r in ov["dodatkowe"][0]["parametry"]["lista"]] == [None, "sensor.a", None, None]
    ov2, _ = DV.save_device(ov, dev, known)
    assert len(ov2["dodatkowe"]) == 1 and ov2["dodatkowe"][0]["id"] == ov["dodatkowe"][0]["id"]
    for bad in ([], [row("sensor.nie_ma")], [row("sensor.load")], [row("switch.a")], [row("sensor.a", nad="sensor.b"), row("sensor.b", nad="sensor.a")]):
        with pytest.raises(DV.DeviceError):
            DV.save_device({}, {"kategoria": "obwody", "parametry": {"lista": bad}}, known, [{"kategoria": "falownik", "encje": {"zuzycie_domu": "sensor.load"}}])


# ------------------------------------------------------------ bez podwójnego liczenia
def test_nothing_is_counted_twice():
    st, n = starts(8), 8 * D48
    kitchen, oven, car = np.full(n, .3), np.zeros(n), np.zeros(n)
    oven[36::D48] = .25
    car[2::D48] = car[3::D48] = 3.5
    load = kitchen + car + .1
    rows = [row("t", "glowny"), row("k", "kuchnia"), row("o", "piekarnik", "k"), row("b", "reszta")]
    kwh = {"t": load, "k": kitchen, "o": oven, "b": np.full(n, .1)}
    ex = OB.exclusive(rows, kwh)
    assert set(ex) == {"k", "o"} and np.allclose(ex["k"] + ex["o"], kitchen)
    days = OB.costs(st, rows, kwh, ex, {"sensor.zaptec": ("ev", car)}, load, np.full(n, 20.0))
    d = days["2026-12-03"]
    assert set(d) == {"k", "o", "@auto", "@reszta"}
    assert d["k"][0] + d["@auto"][0] + d["@reszta"][0] == pytest.approx(load[:D48].sum(), abs=.01) and d["@reszta"][0] == pytest.approx(4.8, abs=.01)
    # ten sam samochód zmierzony obwodem o obojętnej nazwie: jeden wiersz, nie dwa
    rows2 = OB.mark_same([*rows, row("g", "gniazdka", name="Garaż")], {**kwh, "g": car * 1.02}, {"sensor.zaptec": ("ev", car)})
    assert rows2[-1]["rodzaj"] == "auto"
    d2 = OB.costs(st, rows2, {**kwh, "g": car}, OB.exclusive(rows2, {**kwh, "g": car}), {"sensor.zaptec": ("ev", car)}, load, np.full(n, 20.0))["2026-12-03"]
    assert "@auto" not in d2 and d2["g"][0] == 7 and d2["@reszta"][0] == pytest.approx(4.8, abs=.01)


def test_a_car_wired_before_the_house_sensor_does_not_shrink_the_rest():
    n = 8 * D48
    car, load = np.zeros(n), np.full(n, .4)
    car[2::D48] = 3.5
    d = OB.costs(starts(8), [row("g", "auto")], {"g": car}, {"g": car}, {}, load, np.full(n, 10.0))["2026-12-02"]
    assert d["@reszta"][0] == pytest.approx(19.2, abs=.01) and d["g"][0] == 3.5


def test_a_pump_that_never_stops_is_still_part_of_the_house():
    n = 8 * D48
    load, pump = np.full(n, .7), np.full(n, .3)
    assert OB.covered(load, pump) and OB.covered(load, np.full(n, .1)) and not OB.covered(np.full(n, .2), pump)


def test_a_hidden_subcircuit_is_noticed():
    n = 10 * D48
    ring = np.full(n, .3)
    oven = np.where(np.arange(n) % D48 == 36, .28, 0.0)
    load = ring + .02
    rows = [row("a", "gniazdka", name="Dół"), row("o", "piekarnik", name="Piekarnik"), row("x", name="X")]
    kwh = {"a": ring, "o": oven, "x": np.where(np.arange(n) % D48 < 10, .29, 0.0)}
    assert OB.too_much(rows[:1], OB.exclusive(rows[:1], kwh), load) is None
    hit = OB.too_much(rows, OB.exclusive(rows, kwh), load)
    assert hit["w_czym"] == "Dół" and hit["co"] == "X"
    fixed = [{**r, "nad": "a"} if r["encja"] != "a" else r for r in rows]
    assert OB.too_much(fixed, OB.exclusive(fixed, kwh), load) is None


def test_car_circuit_replaces_a_missing_car_device_but_never_adds_to_it():
    rows, ex = [row("g", "auto")], {"g": np.ones(3)}
    assert len(OB.own_series(rows, ex, [])) == 1
    assert OB.own_series(rows, ex, [{"kategoria": "ev", "encje": {"moc": "sensor.z"}}]) == []


# ------------------------------------------------------------ prognoza
def cook(days, big=(), size=9.0):
    v = np.zeros(days * D48)
    for d in range(days):
        v[d * D48 + 35:d * D48 + 37] = .5
        if d in big:
            v[d * D48 + 24:d * D48 + 36] += size / 12
    return v


def test_one_big_cooking_day_is_trimmed_and_habits_stay():
    st, base = starts(15), np.full(15 * D48, .25)
    rows = [row("o", "piekarnik")]

    def after(big, kd="piekarnik"):
        v = cook(15, big)
        h, odd = OB.without_exceptions(base + v, st, [row("o", kd)], {"o": v})
        return (base + v - h).reshape(15, D48).sum(axis=1), odd
    cut, odd = after({11})
    assert cut[11] == pytest.approx(10 - 2.5) and cut.sum() == pytest.approx(cut[11]) and odd[0]["dzien"] == "2026-12-12"
    assert after({4, 11})[0].sum() == 0                       # co tydzień: zwyczaj
    assert after({10, 11, 12})[0].sum() == 0                  # trzy dni w tygodniu: zwyczaj
    assert after({11}, "ogrzewanie")[0].sum() == after({11}, "inne")[0].sum() == 0      # mróz to nie wyjątek
    gap = cook(15, {11})
    gap[11 * D48 + 30] = np.nan
    assert not np.isnan(OB.without_exceptions(base + np.nan_to_num(gap), st, rows, {"o": gap})[0]).any()


# ------------------------------------------------------------ koszt
TAR = Tariff((Rate(time(1), time(8), 10.0), Rate(time(8), time(1), 40.0)), 5.0)


def test_evening_power_from_the_battery_costs_the_night_price_and_the_sum_matches_the_bill():
    st, n = starts(6), 6 * D48
    load, pv = np.full(n, .25), np.zeros(n)
    meter = {t: ((.25 + 8.5 / .85 / 14, 0.0) if 1 <= t.hour < 8 else (0.0, 0.0)) for t in st}
    p = OB.slot_prices(st, load, pv, TAR, meter, .85, 10)
    day = slice(4 * D48, 5 * D48)
    assert p[4 * D48 + 5] == 10 and p[4 * D48 + 40] == pytest.approx(10 / .85, abs=.2)
    bill = sum(meter[t][0] * TAR.import_at(t) for t in st[day])
    assert float((p[day] * load[day]).sum()) == pytest.approx(bill, rel=.03)


def test_sun_is_free_and_without_a_meter_the_tariff_is_used():
    p = OB.slot_prices(starts(1), np.full(D48, .5), np.where(np.arange(D48) == 24, 2.0, 0.0), TAR, None, .85, 10)
    assert p[24] == 0 and p[30] == 40 and p[4] == 10


# ------------------------------------------------------------ przebiegi
def wash(t0, watts):
    return {t0 + timedelta(minutes=5 * i): w for i, w in enumerate(watts)}


def test_runs_with_a_pause_are_one_run_and_the_running_one_waits():
    prog = [2000] * 4 + [60] * 6 + [5] * 4 + [2000] * 3 + [40] * 6
    a, b = wash(S0 + timedelta(hours=20), prog), wash(S0 + timedelta(hours=44), prog)
    got, going = OB.runs({**{S0 + timedelta(minutes=5 * i): 1.0 for i in range(600)}, **a, **b}, S0 + timedelta(hours=60))
    assert going is None and [x["min"] for x in got] == [115, 115] and got[0]["kwh"] == pytest.approx((14000 + 600) / 12000, abs=.002) and len(got[0]["profil"]) == 4
    got, going = OB.runs({**a, **dict(list(b.items())[:10])}, S0 + timedelta(hours=44, minutes=50))
    assert len(got) == 1 and going == S0 + timedelta(hours=44)
    st = {"biegi": {"sensor.z": {"rodzaj": "zmywarka", "lista": got}}}
    t = OB.typowy(st, "zmywarka")
    assert t["przebiegi"] == 1 and not t["pewny"] and sum(t["profil"]) == pytest.approx(t["kwh"], abs=.01) and t["ostatni"] == "2026-12-01T21:55"
    assert OB.typowy(st, "pralka") is None and OB.typowy({}, "zmywarka") is None


# ------------------------------------------------------------ ostrzeżenia
def warn(kd, v):
    return [(a["co"], a.get("od")) for a in OB.alerts([row("x", kd, name="X")], {"x": v}, starts(len(v) // D48))]


def test_alerts_only_when_sure():
    R = np.random.default_rng(1)
    fridge = np.where(np.arange(15 * D48) % 2, .03, .015) * R.uniform(.7, 1.3, 15 * D48)
    assert warn("lodowka", fridge) == []
    stop = fridge.copy()
    stop[-14:] = 0
    assert warn("lodowka", stop) == [("stoi", "2026-12-15T17:00")]
    gone = fridge.copy()
    gone[-14:] = np.nan
    assert warn("lodowka", gone) == [] and warn("lodowka", stop[-5 * D48:]) == []       # miernik bez łączności, za mało danych
    one, two = fridge.copy(), fridge.copy()
    one[-D48:] *= 2.5
    two[-2 * D48:] *= 2.5
    assert warn("lodowka", one) == [] and warn("lodowka", two) == [("duzo", None)]
    oven = cook(15)
    assert warn("piekarnik", oven) == []
    oven[-18:] = .4
    assert warn("piekarnik", oven) == [("wlaczone", "2026-12-15T15:00")]


def test_each_alert_is_sent_once():
    a = {"encja": "x", "nazwa": "Lodówka", "co": "stoi", "od": "2026-12-15T17:00"}
    snap = {"obwody": {"ostrzezenia": [{**a, "tekst": {lg: OB.alert_text(a, lg) for lg in ("pl", "en")}}]}}
    now, s = datetime(2026, 12, 15, 23, 30), {"uslugi": ["notify.x"], "noc": False}
    out = NT.due(s, {}, now, snap, None, None, "pl")
    assert len(out) == 1 and "Lodówka nie pobiera prądu od 17:00" in out[0][2]
    assert NT.due(s, {out[0][0]: out[0][3]}, now, snap, None, None, "pl") == [] and NT.due({**s, "obwody": False}, {}, now, snap, None, None, "pl") == []


# ------------------------------------------------------------ cały przebieg na udawanym domu
NOW = datetime(2026, 12, 29, 21, 1, tzinfo=timezone.utc)
LIST = [row("sensor.oven", "piekarnik", name="Piekarnik"), row("sensor.dish", "zmywarka", name="Zmywarka"), row("sensor.total", "glowny", name="Dom")]


class CircuitHouse(House):
    """Zwykły dom z piekarnikiem i zmywarką; w wybrane dni wielkie gotowanie (12 kWh). stats=False: Home Assistant bez statystyk."""

    def __init__(self, feast=(), stats=True):
        days = typical_days(NOW + timedelta(days=1), days=16, use=14.0)
        self.asked, self.stats = [], stats
        use = lambda t: (.4 if t.hour == 17 else 0) + (1.5 if (NOW.date() - t.date()).days in feast and 11 <= t.hour < 15 else 0)     # noqa: E731
        self.oven = {t: use(t) for t in days}
        super().__init__({t: (u + self.oven[t], s) for t, (u, s) in days.items()}, lambda n, d: [2 / 9 if 20 <= i < 29 else 0.0 for i in range(48)])
        for t, v in self.rows:
            h = t.replace(tzinfo=None, minute=t.minute // 30 * 30)
            v["sensor.oven"], v["sensor.dish"], v["sensor.total"] = self.oven[h] * 2000, 1000 if t.hour == 20 else 0, v["sensor.load"]

    def states(self):
        import house as HS
        HS.UNITS.update({k: "W" for k in ("sensor.oven", "sensor.dish", "sensor.total", "sensor.oven2", "sensor.oven_dzienne_zuzycie", "sensor.inny")})
        return super().states()

    def statistics(self, ids, a, b, period):
        if not self.stats:
            raise OSError("brak")
        self.asked.append((tuple(ids), period, a))
        step = 1 if period == "5minute" else 12
        part = [(t, v) for t, v in self.rows if a <= t < min(b, self.now)]
        return {i: [{"start": t.timestamp() * 1000, "mean": float(np.mean([w[i] for _, w in part[k:k + step]]))} for k, (t, _) in enumerate(part) if k % step == 0 and (step == 1 or t.minute == 0)] for i in ids}


def forecast(h, rows=None, cache=None, store=None):
    h.now = NOW
    devs = [{"id": "o", "kategoria": "obwody", "encje": {}, "parametry": {"lista": rows}}] if rows else []
    cfg = config()
    r = run_once(cfg, h, NOW, publish=False, devices=devs, cache_path=cache)
    info = OB.after_run(h, store or Store(None), r.obwody, cfg, r.meter, r.now, r.tz)
    return r, info


@pytest.mark.parametrize("stats", [True, False])
def test_one_feast_does_not_change_the_plan(tmp_path, stats):
    want = forecast(CircuitHouse())[0].load_today_kwh
    before = forecast(CircuitHouse(feast=(1,)))[0].load_today_kwh
    store = Store(tmp_path)
    r, info = forecast(CircuitHouse(feast=(1,), stats=stats), LIST, store=store)
    assert abs(r.load_today_kwh - want) < .4 * abs(before - want) and before > want + .5
    assert info == {"ostrzezenia": [], "podwojne": None, "raz": []} and not [w for w in r.warning_keys if w[0] == "w.obwody"]
    s = Store(tmp_path).obwody_copy()                                   # po restarcie
    d = s["dni"]["2026-12-28"]
    assert set(d) == {"sensor.oven", "sensor.dish", "@reszta"} and d["sensor.oven"][0] == pytest.approx(12.8, abs=.1)
    load = sum(a for t, a, _ in r.actual if t.date().isoformat() == "2026-12-28")
    assert sum(v[0] for v in d.values()) == pytest.approx(load, abs=.05)      # suma obwodów i reszty = dom
    t = OB.typowy(s, "zmywarka")
    assert t["pewny"] and t["min"] == 60 and t["kwh"] == pytest.approx(1.0, abs=.01) and t["profil"] == [.5, .5]


def test_next_runs_ask_only_for_the_last_half_hours(tmp_path):
    h, c = CircuitHouse(), str(tmp_path / "c.json")
    forecast(h, LIST[:2], c)
    h.asked.clear()
    r, _ = forecast(h, LIST[:2], c)
    assert all(NOW - a <= timedelta(hours=3) for ids, _, a in h.asked if len(ids) == 2)
    h.asked.clear()
    forecast(h, LIST, c)                                                # nowy obwód: pozostałych nie pobieramy od początku
    assert [ids for ids, _, a in h.asked if NOW - a > timedelta(days=5) and "sensor.oven" in ids] == []


def test_a_broken_meter_never_stops_the_plan(monkeypatch):
    monkeypatch.setattr(OB, "load_cache", lambda *a: 1 / 0)
    r, info = forecast(CircuitHouse(), LIST)
    assert r.played and info is None and [k for k, _ in r.warning_keys if k == "w.obwody"]


# ------------------------------------------------------------ cały dom naraz
class FullHouse(CircuitHouse):
    """Do tego auto (wczoraj 3 h po 7 kW), Eddi w południe i pompa cały czas. Każde ma miernik w Urządzeniach ORAZ własny obwód."""

    def __init__(self, extra=True, **k):
        super().__init__(**k)
        for t, v in self.rows:
            yday = (NOW.date() - t.date()).days
            w = {"car": 7000 if yday == 1 and 11 <= t.hour < 14 else 0, "eddi": 2500 if yday % 3 == 0 and 12 <= t.hour < 13 else 0, "hp": 600}
            for n, x in w.items():
                v["sensor." + n] = x
                v["sensor.obw_" + n] = round(x * 1.02)
                if extra and n != "hp":
                    v["sensor.load"] += x
            v["sensor.load"] += 600

    def states(self):
        import house as HS
        HS.UNITS.update({f"sensor.{p}{n}": "W" for p in ("", "obw_") for n in ("car", "eddi", "hp")})
        return super().states()


OWN_DEVS = [{"id": "a", "kategoria": "ev", "marka": "zaptec", "encje": {"moc": "sensor.car"}, "parametry": {}}, {"id": "e", "kategoria": "ciepla_woda", "marka": "eddi", "encje": {"moc": "sensor.eddi", "tryb_pracy": "select.e"}, "parametry": {}},
            {"id": "p", "kategoria": "pompa_ciepla", "marka": "panasonic_heishamon", "encje": {"moc": "sensor.hp"}, "parametry": {}}]
OWN_ROWS = [row("sensor.obw_car", "auto", name="Garaż"), row("sensor.obw_eddi", "woda", name="Eddi"), row("sensor.obw_hp", "pompa", name="Pompa")]


def full(h, rows, own=True):
    h.now = NOW
    devs = (OWN_DEVS if own else []) + ([{"id": "o", "kategoria": "obwody", "encje": {}, "parametry": {"lista": rows}}] if rows else [])
    cfg, s = config(), Store(None)
    r = run_once(cfg, h, NOW, publish=False, devices=devs)
    return r, OB.after_run(h, s, r.obwody, cfg, r.meter, r.now, r.tz), s


def test_car_water_and_pump_with_two_meters_each_are_counted_once():
    plain = full(FullHouse(), [])[0]
    r, info, s = full(FullHouse(), LIST + OWN_ROWS)
    assert abs(r.load_today_kwh - plain.load_today_kwh) < .35 and info["ostrzezenia"] == [] and info["podwojne"] is None
    d = s.obwody_copy()["dni"]["2026-12-28"]
    assert not {"@auto", "@woda", "@pompa"} & set(d) and d["sensor.obw_car"][0] == pytest.approx(21.4, abs=.1)
    load = sum(a for t, a, _ in r.actual if t.date().isoformat() == "2026-12-28")
    assert sum(v[0] for v in d.values()) == pytest.approx(load, abs=.8)                    # 2% różnicy dwóch mierników
    # bez własnych urządzeń obwody auta i grzałki robią to samo: ładowanie nie staje się zwyczajem domu
    alone, bare = full(FullHouse(), LIST + OWN_ROWS, own=False)[0], full(FullHouse(), [], own=False)[0]
    assert abs(alone.load_today_kwh - plain.load_today_kwh) < .6 < bare.load_today_kwh - plain.load_today_kwh
    assert {k: v for k, v in full(FullHouse(), LIST)[2].obwody_copy()["dni"]["2026-12-28"].items() if k[0] == "@"}.keys() == {"@auto", "@woda", "@pompa", "@reszta"}


def test_the_cost_stays_steady_while_a_feast_goes_on():
    """Wieczór po wielkim gotowaniu i północ: koszt następnego dnia nie skacze bardziej niż bez obwodów."""
    from domplan.ha import snapshot as SN

    def steps(rows):
        h, out, prev = CircuitHouse(feast=(0,)), [], None
        devs = [{"id": "o", "kategoria": "obwody", "encje": {}, "parametry": {"lista": rows}}] if rows else []
        cfg, s = config(), Store(None)
        for k in range(8):
            h.now = NOW.replace(hour=20) + timedelta(minutes=45 * k)
            r = run_once(cfg, h, h.now, publish=False, devices=devs, previous=prev)
            prev = r.decision.chosen.key
            out.append(SN.build(r, cfg, s, 1.0)["koszt_dzis"]["jutro_p" if h.now.date() == NOW.date() else "koniec_dnia_p"])      # zawsze koszt 30 grudnia
        return out
    a, b = steps([]), steps(LIST)
    jump = lambda x: max(abs(q - p) for p, q in zip(x, x[1:]))      # noqa: E731
    print([round(x) for x in a], [round(x) for x in b])
    assert jump(b) <= jump(a) + 5


@pytest.mark.parametrize("seed", [0, 3, 7])
def test_circuits_never_switch_anything(monkeypatch, seed):
    """Minuta po minucie: bateria, sprzedaż, auto, Eddi i pompa robią dokładnie to samo z obwodami i bez nich."""
    from test_whole_house import Dom, check

    def one(rows):
        w = Dom(monkeypatch, seed, exp=14.5)
        if rows:
            real = DV.all_devices
            monkeypatch.setattr("domplan.ha.devices.all_devices", lambda *a: [*real(*a), {"id": "o", "kategoria": "obwody", "marka": "auto", "encje": {}, "parametry": {"lista": LIST + OWN_ROWS}}])
            states = w.states
            w.states = lambda: {**states(), **{r["encja"]: {"entity_id": r["encja"], "state": "9000", "attributes": {"unit_of_measurement": "W"}} for r in LIST + OWN_ROWS}}
        w.day()
        check(w)
        return w.log, w.hp.calls, w.rows
    assert one(LIST) == one([])


# ------------------------------------------------------------ odznaczenie, usunięcie, zmiana nazwy i wymiana obwodu
def device(rows):
    return [{"id": "o", "kategoria": "obwody", "encje": {}, "parametry": {"lista": rows}}]


def day_store(day, house, lista=()):
    s = Store(None)
    s.days["2026-12-28"] = {"zu_kwh": house}
    s.obwody = {"dni": {"2026-12-28": day}, "lista": list(lista)}
    return s


def test_an_unticked_circuit_leaves_every_day_at_once_and_the_day_still_adds_up():
    day = {"p": [10, 200], "dzienne": [10, 200], "@reszta": [5, 100]}          # tak zapisał 0.38.1: ten sam prąd dwa razy
    v = OB.view(day_store(day, 15.0), device([row("p")]))
    assert v["dni"]["2026-12-28"] == {"p": [10, 200], "@reszta": [5, 100]} and [r["encja"] for r in v["lista"]] == ["p"]
    day = {"p": [10, 200], "stary": [4, 60], "@reszta": [1, 20]}               # prawdziwy obwód: jego prąd wraca do reszty domu
    s = day_store(day, 15.0)
    assert OB.view(s, device([row("p")]))["dni"]["2026-12-28"] == {"p": [10, 200], "@reszta": [5, 80]}
    assert OB.view(s, device([row("p"), row("stary")]))["dni"]["2026-12-28"] == day          # ponowne zaznaczenie przywraca historię
    sub = {"p": [10, 200], "pod": [4, 60], "@reszta": [5, 100]}                 # podobwód jest już w obwodzie nadrzędnym
    assert OB.view(day_store(sub, 15.0), device([row("p")]))["dni"]["2026-12-28"]["@reszta"] == [5, 100]
    assert OB.view(day_store(sub, 15.0), device([row("p"), row("pod", nad="p")]))["dni"]["2026-12-28"] == sub
    assert OB.view(day_store({"p": [10, 200], "dz": [10, 200], "x": [2, 30], "@reszta": [5, 100]}, None), device([row("p")]))["dni"]["2026-12-28"]["@reszta"] == [7, 130]


def test_the_update_cleans_what_the_old_version_saved(tmp_path):
    """Dane z 0.38.1 (dzienne zużycie zaznaczone, potem odznaczone) po pierwszym przeliczeniu: ani śladu, a suma dnia to dom."""
    s = Store(tmp_path)
    day = {"sensor.oven": [12.8, 300], "sensor.oven_dzienne_zuzycie": [12.8, 300], "sensor.dish": [1, 20], "@auto": [7, 100], "@reszta": [2, 40]}
    s.obwody_days({"2026-12-28": day, "2026-12-26": day}, "2026-12-28", LIST[:2])
    r, info = forecast(CircuitHouse(feast=(1,)), LIST[:2], store=s)
    dni = Store(tmp_path).obwody_copy()["dni"]
    assert all(set(d) == {"sensor.oven", "sensor.dish", "@reszta"} for d in dni.values()) and info["raz"] == []
    for d in ("2026-12-26", "2026-12-28"):
        assert sum(v[0] for v in dni[d].values()) == pytest.approx(sum(a for t, a, _ in r.actual if t.date().isoformat() == d), abs=.05)
    # zmiana miejsca, wymiana miernika i usunięcie całej listy
    swapped = [row("sensor.oven2", "kuchnia"), row("sensor.dish", "zmywarka", "sensor.oven2")]
    h = CircuitHouse()
    for _, v in h.rows:
        v["sensor.oven2"] = v["sensor.dish"] + 100
    forecast(h, swapped, store=s)
    assert all(set(d) == {"sensor.oven2", "sensor.dish", "@reszta"} for d in s.obwody_copy()["dni"].values())
    assert OB.typowy(s.obwody_copy(), "zmywarka")
    forecast(CircuitHouse(), store=s)
    assert OB.typowy(s.obwody_copy(), "zmywarka") is None                                 # po usunięciu nie zostaje w podpowiedziach


def test_power_and_daily_counter_of_one_circuit_are_counted_once():
    h = CircuitHouse(feast=(1,))
    for t, v in h.rows:
        v["sensor.oven_dzienne_zuzycie"], v["sensor.inny"] = v["sensor.oven"] * 1.01, v["sensor.oven"] * .99
    both = [row("sensor.oven_dzienne_zuzycie", "piekarnik", name="Licznik"), *LIST[:2]]
    s = Store(None)
    r, info = forecast(h, both, store=s)
    assert info["raz"] == ["Licznik"] and info["podwojne"] is None and r.load_today_kwh == pytest.approx(forecast(h, LIST[:2])[0].load_today_kwh)
    assert set(s.obwody_copy()["dni"]["2026-12-28"]) == {"sensor.oven", "sensor.dish", "@reszta"} == set(OB.view(s, device(both))["dni"]["2026-12-28"])
    _, info = forecast(h, [*LIST[:2], row("sensor.inny", name="Inny")])                    # nazwa się nie zgadza: nie zgadujemy, mówimy
    assert info["podwojne"]["to_samo"] and {info["podwojne"]["co"], info["podwojne"]["w_czym"]} == {"Inny", "Piekarnik"}


def test_the_picker_proposes_power_and_knows_its_daily_counter():
    """Emporia na ESPHome po polsku, dzienne liczniki dodane do panelu Energia: propozycja ma być jedna na obwód."""
    e = []
    for n in ("gabinet_kontakty", "kuchnia_swiatla", "boiler"):
        e += [ent(f"sensor.esp_emporia_{n}_aktualne_zuzycie", "esphome", f"Emporia {n} Aktualne zużycie"),
              ent(f"sensor.esp_emporia_{n}_dzienne_zuzycie", "esphome", f"Emporia {n} Dzienne zużycie", unit="kWh", klasa="energy")]
    e += [ent("sensor.esp_a1", "esphome", "Garage power"), ent("sensor.esp_b7", "esphome", "Garage daily energy", unit="kWh", klasa="energy"),
          ent("sensor.zagadka_kwh", "esphome", "Zagadka", unit="kWh", klasa="energy")]
    f = {r["encja"]: r for r in OB.find(e, [], [{"energia": x["id"], "nazwa": "N " + x["nazwa"]} for x in e if x["jednostka"] == "kWh"])}
    assert {k for k, r in f.items() if r["polecany"]} == {x["id"] for x in e if x["jednostka"] == "W"}
    assert set(f) - {x["id"] for x in e if x["jednostka"] == "W"} == {"sensor.zagadka_kwh"}
    left = {r["encja"]: r["para"] for r in OB.others(e, [], list(f.values()))}
    assert left["sensor.esp_emporia_boiler_dzienne_zuzycie"] == "sensor.esp_emporia_boiler_aktualne_zuzycie" == f["sensor.esp_emporia_boiler_aktualne_zuzycie"]["para"] and left["sensor.esp_b7"] == "sensor.esp_a1"
