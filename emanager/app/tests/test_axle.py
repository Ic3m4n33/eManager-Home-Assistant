"""Płatne wezwania sieci (Axle) na każdej obsługiwanej marce falownika: start, poziom, koniec, przywracanie, awarie. Cały dom: test_axle_house.py."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from house import check_screens
from test_battery_export import BRANDS, HM, NAME, D, M, Rig, opt
from test_octopus_storm import N, at, down, meteo, octo, run, warn

from domplan.ha import devices as DV
from domplan.ha import drivers as DR
from domplan.ha import notify as NT
from domplan.ha import sprzedaz as SP
from domplan.ha import wezwania as WZ
from domplan.ha.store import Store

TZ, H = ZoneInfo("Europe/London"), timedelta(hours=1)
E = {"wezwanie_od": "sensor.as", "wezwanie_do": "sensor.ae", "wezwanie_rodzaj": "sensor.at", "udzial": "binary_sensor.ap"}
A, B = D.replace(hour=17), D.replace(hour=19)


def axle(kto="emanager", poziom=50, **p):
    return {"id": "ax", "kategoria": "wezwania", "marka": "axle", "encje": E, "parametry": {"kto": kto, "wezwanie_min": poziom, "wezwanie_stawka": 100, **p}}


def feed(a=A, b=B, rodzaj="export", udzial="on"):
    """Encje integracji axle_energy: czasy w UTC, „unknown” bez wezwania."""
    iso = lambda t: t.replace(tzinfo=TZ).astimezone(timezone.utc).isoformat() if t else "unknown"      # noqa: E731
    return {E["wezwanie_od"]: {"state": iso(a)}, E["wezwanie_do"]: {"state": iso(b)}, E["wezwanie_rodzaj"]: {"state": rodzaj if a else "unknown"}, E["udzial"]: {"state": udzial}}


LOST = {e: {"state": "unavailable"} for e in E.values()}


class Ax(Rig):
    """Falownik z test_battery_export.py i Axle; co minutę najpierw wezwanie, potem sprzedaż, jak w strażniku."""

    def __init__(self, mp, brand, kto="emanager", poziom=50, glob="sterowanie", sale="wyl", **k):
        super().__init__(mp, brand, sale, glob, **k)
        self.blocks, self.dev, self.f, self.meter, self.ruch = [], axle(kto, poziom), feed(), True, []

    def run(self, until, each=None, grid=-3000):
        while self.now < until:
            if each:
                each(self)
            sell = self.selling()
            self.soc -= self.rate * sell
            self.st["sensor.soc"] = {"state": str(round(self.soc))} if self.soc_ok else {"state": "unavailable"}
            t = self.now.strftime("%Y-%m-%dT%H:%M")
            if self.now.minute % 30 == 0 or not hasattr(self, "snap"):
                self.store.latest = self.snap = {"czas": t, "sprzedaz": {"bloki": [{"od": max(a, t), "do": b, "cel": c} for a, b, c in self.blocks if b > t]}}
            st, dev = self.st | self.f, [{"kategoria": "falownik", "encje": {"gt_ladowanie_start": "select.givtcp_ab_charge_start_time_slot_1"}}, *([self.dev] if self.dev else [])]
            flow = {"siec": (grid if sell else 300) if self.meter else None}
            self.store.axle_ust = WZ.ustawienia(WZ.urzadzenie(dev))
            WZ.krok(self.store, dev, st, flow, TZ, self.now, self.notice)
            self.last = SP.step(self, self.store, self.cfg, dev, st, self.snap, self.now, self.notice, flow)
            self.ruch.append((self.now, sell))
            self.now += M

    soc_ok = True

    def at(self, h, m=0):
        return D.replace(hour=h, minute=m)

    def czysto(self):
        return self.restored() == {} and not self.store.sale_copy().get("trwa")


ALL = pytest.mark.parametrize("brand", BRANDS)


# ---- eManager oddaje prąd: każda marka, która to potrafi --------------------------------------------------------------
@ALL
def test_exports_exactly_in_the_event_and_puts_everything_back(monkeypatch, brand):
    r = Ax(monkeypatch, brand)
    r.run(r.at(16, 59))
    assert r.log == []                                             # przed wezwaniem ani jednego zapisu
    r.run(r.at(17, 3))
    assert r.selling() and r.store.sale_copy()["trwa"]["axle"]
    n = len(r.log)
    r.run(r.at(18, 59))
    assert len(r.log) == n                                         # w trakcie nic nie jest przepisywane
    r.run(r.at(20, 30))
    assert r.czysto() and not any(s for t, s in r.ruch if t > B + 2 * M)
    h, = r.store.sale_copy()["axle_historia"]
    assert h["kwh"] == pytest.approx(5.9, abs=.2) and h["p"] == pytest.approx(100 * h["kwh"], abs=.1) and h["kto"] == "emanager"
    assert r.notes == ["sprzedaz", "sprzedaz_koniec"]


@ALL
def test_never_below_the_chosen_level(monkeypatch, brand):
    r = Ax(monkeypatch, brand, poziom=55, soc=65.0)
    r.on = {k: "55" if v == "50" and k.startswith("number") else v for k, v in r.on.items()}
    r.run(r.at(20))
    assert 53.9 < r.soc <= 55.5 and r.czysto() and len(r.store.sale_copy()["starty"]) == 1


@ALL
@pytest.mark.parametrize("kto,glob", [("wyl", "sterowanie"), ("axle", "sterowanie"), ("emanager", "proba"), ("emanager", "doradca")])
def test_writes_nothing_unless_emanager_is_to_export(monkeypatch, brand, kto, glob):
    r = Ax(monkeypatch, brand, kto, glob=glob)
    r.run(r.at(20))
    assert r.log == []
    assert len([x for x in r.store.trial_copy() if x.get("sprzedaz")]) == (glob == "proba")


@ALL
def test_refusing_inverter_is_tried_twice_and_the_user_knows(monkeypatch, brand):
    r = Ax(monkeypatch, brand, accept=False)
    r.run(r.at(20))
    assert r.czysto() and len(r.store.sale_copy()["starty"]) == 2 and "sprzedaz_pauza" in r.notes


@ALL
def test_unreadable_inverter_is_left_alone_and_the_user_knows(monkeypatch, brand):
    r = Ax(monkeypatch, brand)
    for e in r.on:
        r.st[e]["state"] = "unavailable"
    r.run(r.at(20))
    assert r.log == [] and r.notes == ["axle_problem"]


@ALL
def test_axle_controls_the_inverter_so_a_planned_sale_steps_aside(monkeypatch, brand):
    """Tryb Events Only i zwykła sprzedaż w planie 16–20: eManager kończy ją 10 minut przed wezwaniem i do 30 minut po nim nie zapisuje nic."""
    r = Ax(monkeypatch, brand, "axle", sale="sterowanie")
    r.blocks, r.rate = [("2026-12-29T16:00", "2026-12-29T20:00", 50)], 0.02
    r.on = {k: v.replace("17", "16").replace("19", "20") if ":" in v or k.endswith("godzina") else v for k, v in r.on.items()}
    r.run(r.at(16, 45))
    assert r.store.sale_copy()["trwa"] and r.log
    r.run(r.at(17))
    assert r.czysto() and r.store.sale_copy()["ostatnia"]["powod"] == "axle"
    r.run(r.at(19, 45))
    assert not [t for t, *_ in r.log if r.at(16, 54) <= t < r.at(19, 30)]
    r.run(r.at(21))
    assert r.czysto()


@ALL
def test_planned_sale_flows_into_the_event_and_back(monkeypatch, brand):
    """Sprzedaż 16:30–19:30 z planu i wezwanie w środku: jeden ciąg, a po wszystkim dawne ustawienia."""
    r = Ax(monkeypatch, brand, sale="sterowanie", poziom=40)
    r.blocks, r.rate = [("2026-12-29T16:30", "2026-12-29T19:30", 50)], 0.05
    r.run(r.at(21))
    assert r.czysto() and len(r.store.sale_copy()["starty"]) <= 2, r.store.sale_copy()
    trwalo = [t for t, *_ in r.log]
    assert trwalo and min(trwalo) == r.at(16, 30) and max(trwalo) <= r.at(19, 40)


# ---- marki, z których nie da się oddawać: jasny komunikat i ani jednego zapisu --------------------------------------
CANNOT = [
    ("deye_solarman", [("time.a", "timed_charge_1_start", "00:00"), ("time.b", "timed_charge_1_end", "00:00")], "Afore"),
    ("foxess_modbus", [("select.w", "work_mode", "Self Use", opt("Self Use", "Back-up"))], "Force Discharge"),
    ("solax_modbus", [("select.w", "charger_use_mode", "Self Use Mode")], "GEN4"),
    ("solis_esphome", [("number.i_ladowanie_start_godzina", "", "1")], "godzin rozładowania"),
    ("solis_esphome", HM[:-1] + [("sensor.tryb", "", "33: Self-Use")], "Time of Use"),
] + [(b, [("sensor.x", "x", "1"), ("number.r", "backup_reserve_percent", "20"), ("switch.g", "charge_from_grid", "off")], "") for b in
     ("solis_cloud", "tesla_powerwall", "tesla_cloud", "enphase", "growatt_cloud", "alphaess_cloud", "kostal", "foxess_cloud", "solis", "solax", "growatt", "victron", "obcy", "inny")]


@pytest.mark.parametrize("brand,rows,text", CANNOT, ids=[f"{b}-{i}" for i, (b, *_) in enumerate(CANNOT)])
def test_inverter_that_cannot_export_says_so_and_is_never_touched(monkeypatch, brand, rows, text):
    monkeypatch.setitem(BRANDS, brand, (rows, {}))
    r = Ax(monkeypatch, brand)
    texts = []
    r.notice = lambda k, pl, en: texts.append((k, pl, en))
    r.run(r.at(20))
    assert r.log == [] and r.store.sale_info["moze"] is False
    (k, pl, en), = texts                                           # jedno powiadomienie, w obu językach, z powodem
    assert k.startswith("axle_problem") and "nie oddaje prądu: " in pl and len(pl) > 90 and "isn't exporting: " in en and text in pl
    s = WZ.dla_planu(r.store, [r.dev], r.cfg) or {}
    assert s.get("moze") is False and s["nie_da_sie"]["pl"] and not s.get("liczy")
    r2 = Ax(monkeypatch, brand, "axle")                            # gdy steruje Axle, eManager też niczego nie dotyka
    r2.run(r2.at(20))
    assert r2.log == [] and r2.notes == []


def test_every_brand_from_the_list_is_tested_here():
    known = set(DV.CATALOG["falownik"]["brands"])
    assert known <= {NAME.get(b, b) for b in BRANDS} | set(BRANDS) | {b for b, *_ in CANNOT}


def test_two_battery_inverters_do_not_export(monkeypatch):
    r = Ax(monkeypatch, "deye_solarman")
    r.cfg.drugie = ({"encje": {"bateria_procent": "sensor.soc2"}},)
    r.run(r.at(20))
    assert r.log == [] and r.notes == ["axle_problem"] and "dwóch" in r.store.sale_info["powod"]["pl"]


# ---- awarie i zmiany w trakcie: sterowanie wpisami (Solis), godzinami i poleceniami ------------------------------------
KINDS = pytest.mark.parametrize("brand", ["solis_esphome", "deye_solarman", "huawei_solar", "fronius_modbus", "givenergy_givtcp"])


def od(r, h, m, **k):
    """Od tej godziny ustaw pola udawanego domu."""
    return lambda x: x.now >= r.at(h, m) and x.__dict__.update(k)


@KINDS
def test_axle_lost_before_the_start_means_no_export_until_it_is_back(monkeypatch, brand):
    r = Ax(monkeypatch, brand)
    r.run(r.at(17, 30), each=od(r, 16, 30, f=LOST))
    assert r.log == [] and r.notes == ["axle_problem"]
    r.f = feed()
    r.on = {k: v.replace("17:00:00", "17:30:00") for k, v in r.on.items()}      # GivTCP dostaje godzinę prawdziwego startu
    r.run(r.at(20))
    assert "sprzedaz" in r.notes and r.czysto() and r.store.sale_copy()["axle_historia"][0]["kwh"] > 3


@KINDS
def test_one_missed_poll_does_not_cancel_the_event(monkeypatch, brand):
    r = Ax(monkeypatch, brand)
    r.run(r.at(17, 5), each=od(r, 16, 50, f=LOST))
    assert r.selling() and r.notes == ["sprzedaz"]


@KINDS
def test_axle_lost_during_the_event_ends_at_the_known_time(monkeypatch, brand):
    r = Ax(monkeypatch, brand)
    r.run(r.at(20), each=od(r, 17, 20, f=LOST))
    assert r.czysto() and max(t for t, s in r.ruch if s) >= r.at(18, 58) and len(r.store.sale_copy()["starty"]) == 1


@KINDS
def test_opting_out_stops_at_once(monkeypatch, brand):
    r = Ax(monkeypatch, brand)
    r.run(r.at(20), each=od(r, 17, 20, f=feed(None, None, udzial="off")))
    assert r.czysto() and max(t for t, s in r.ruch if s) <= r.at(17, 25) and r.store.sale_copy()["ostatnia"]["powod"] == "wypisany"


@KINDS
def test_meter_lost_stops_and_tells(monkeypatch, brand):
    r = Ax(monkeypatch, brand)
    r.run(r.at(20), each=od(r, 17, 20, meter=False))
    assert r.czysto() and r.at(17, 28) <= max(t for t, s in r.ruch if s) <= r.at(17, 34) and "axle_problem" in r.notes
    r = Ax(monkeypatch, brand)                                     # licznik nie działa od początku: nie zaczynamy
    r.meter = False
    r.run(r.at(20))
    assert r.log == [] and r.notes == ["axle_problem"]


@KINDS
def test_battery_reading_lost_stops_and_tells(monkeypatch, brand):
    r = Ax(monkeypatch, brand)
    r.run(r.at(20), each=od(r, 17, 20, soc_ok=False))
    assert r.czysto() and max(t for t, s in r.ruch if s) <= r.at(17, 40) and "axle_problem" in r.notes


@KINDS
def test_restart_in_the_middle(monkeypatch, brand, tmp_path):
    r = Ax(monkeypatch, brand)
    s = Store(tmp_path)
    s.set_control(r.store.control_copy())
    r.store = s
    r.run(r.at(17, 20))
    r.store, r.f = Store(tmp_path), LOST                           # po restarcie Axle jeszcze milczy: rozpoczęte wezwanie trwa do znanej godziny
    r.run(r.at(18, 30))
    assert r.selling() and len(r.store.sale_copy()["starty"]) == 1
    r.run(r.at(20))
    assert r.czysto()


@KINDS
def test_event_cancelled_or_moved_before_the_start(monkeypatch, brand):
    r = Ax(monkeypatch, brand)
    r.run(r.at(20), each=od(r, 16, 40, f=feed(None, None)))
    assert r.log == [] and r.notes == []
    r = Ax(monkeypatch, brand)
    r.on = {k: v.replace("17", "18") if ":" in v else v for k, v in r.on.items()}
    r.run(r.at(17, 59), each=od(r, 16, 40, f=feed(r.at(18), B)))
    assert r.log == []
    r.run(r.at(20))
    assert "sprzedaz" in r.notes and r.czysto()


@KINDS
def test_switching_off_or_removing_the_device_in_the_middle(monkeypatch, brand):
    for zmiana in (lambda x: setattr(x, "dev", axle("wyl")), lambda x: setattr(x, "dev", None), lambda x: setattr(x, "dev", axle("axle")),
                   lambda x: x.store.set_control({**x.store.control_copy(), "tryb": "doradca"})):
        r = Ax(monkeypatch, brand)
        r.run(r.at(17, 20))
        zmiana(r)
        r.run(r.at(20))
        assert r.czysto() and max(t for t, s in r.ruch if s) <= r.at(17, 24)
        if r.dev is None:
            assert not r.store.sale_copy().get("axle") and not r.store.sale_copy().get("axle_historia")


@KINDS
def test_empty_battery_and_import_event(monkeypatch, brand):
    r = Ax(monkeypatch, brand, soc=51.0)
    r.run(r.at(20))
    assert r.log == [] and r.notes == ["axle_problem"]
    r = Ax(monkeypatch, brand)
    r.f = feed(rodzaj="import")
    r.run(r.at(20))
    assert r.log == [] and r.notes == [] and not r.store.sale_copy().get("axle_historia")


def test_axle_that_forgets_to_stop_the_discharge_is_noticed(monkeypatch):
    r = Ax(monkeypatch, "solis_esphome", "axle")
    st = {**r.st, **feed()}
    for i in range(300):
        now, oddaje = r.at(16) + i * M, i >= 60
        WZ.krok(r.store, [r.dev], st, {"siec": -2500 if oddaje else 300, "bateria": -3000 if oddaje else 0}, TZ, now, r.notice)
    assert r.notes == ["axle_problem"] and r.store.sale_copy()["axle_historia"][0]["kwh"] == pytest.approx(5, abs=.2)


@pytest.mark.parametrize("dane", [feed(B, A), feed(A, A + 12 * H), feed(rodzaj="cos"), {**feed(), E["wezwanie_do"]: {"state": "unknown"}}, {**feed(), E["wezwanie_od"]: {"state": "wtorek"}}, {}])
def test_broken_data_never_starts_anything(monkeypatch, dane):
    r = Ax(monkeypatch, "solis_esphome")
    r.f = dane
    r.run(r.at(20))
    assert r.log == []


# ---- urządzenie: znalezienie, zapis, odwrotnie ------------------------------------------------------------------------
def test_axle_is_found_whatever_the_entity_names():
    uid = {"sensor.poczatek": "01J_start", "sensor.koniec": "01J_end", "sensor.rodzaj": "01J_import_export", "binary_sensor.udzial": "01J_participation", "binary_sensor.trwa": "01J_event_in_progress"}
    reg = {e: {"platforma": "axle_energy", "uid": u, "klucz": None} for e, u in uid.items()} | {"sensor.zmywarka_start": {"platforma": "x", "uid": "z_start", "klucz": None}}
    DR.set_registry(reg)
    try:
        es = DV.entity_list({e: {"state": "unknown", "attributes": {}} for e in reg}, reg)
        want = {"wezwanie_od": "sensor.poczatek", "wezwanie_do": "sensor.koniec", "wezwanie_rodzaj": "sensor.rodzaj", "udzial": "binary_sensor.udzial"}
        assert DV.detect("wezwania", "axle", es)["encje"] == want
        assert ("wezwania", "axle") in {(s["kategoria"], s["marka"]) for s in DV.suggest(es, [])}
    finally:
        DR.set_registry({})
    assert not DV.suggest(DV.entity_list({"sensor.zmywarka_start": {"state": "x"}, "sensor.kurs_end": {"state": "x"}}), [])


def test_added_device_does_nothing_until_the_user_chooses():
    ov, planned = DV.save_device({}, {**axle(), "id": None, "parametry": {}}, set(E.values()))
    p = ov["dodatkowe"][0]["parametry"]
    assert planned and p["kto"] == "wyl" and p["wezwanie_min"] == 30 and p["wezwanie_stawka"] == 100
    ov, _ = DV.save_device({}, {**axle("emanager", 45), "id": None}, set(E.values()))
    assert ov["dodatkowe"][0]["parametry"]["kto"] == "emanager" and ov["dodatkowe"][0]["parametry"]["wezwanie_min"] == 45
    for zle in (5, 99):
        with pytest.raises(DV.DeviceError):
            DV.save_device({}, {**axle(poziom=zle), "id": None}, set(E.values()))


def test_no_event_is_not_a_fault_but_a_lost_integration_is():
    from domplan.ha import verify as VF
    assert VF.verdict(axle(), feed(None, None), {})["stan"] == "potwierdzone"
    assert VF.verdict(axle(), LOST, {})["stan"] == "zle"
    from domplan.ha.diagnostics import checks
    from domplan.ha.store import Store
    from house import config
    ile = lambda st: sum("Axle" in w["tytul"]["en"] and w["stan"] != "ok" for w in checks(Store(None), config(), [axle()], DV.catalog_for_ui(), st, None, datetime(2026, 12, 29, 12, tzinfo=timezone.utc))["kontrole"])      # noqa: E731
    assert ile(feed(None, None)) == 0 and ile(LOST) >= 3               # Diagnostyka też nie woła o brak wezwania


# ---- plan 48 h, ekrany, powiadomienia ----------------------------------------------------------------------------------
def ogl(od, do, kto="emanager", dno=30):
    return {"kto": kto, "min_proc": dno, "stawka_p": 100.0, "tryb": "sterowanie", "moze": True, "nie_da_sie": None, "stan": "ok", "historia": None,
            "od": WZ._iso(od)[:16], "do": WZ._iso(do)[:16], "kier": "export", "liczy": kto != "wyl", "dno": dno if kto == "emanager" else 10}


def plan_axle(kto="emanager", **k):
    r, s, out = run({}, [], axle=ogl(N + 7 * H, N + 8 * H, kto), **k)
    assert not check_screens(r, s, out)
    return r, s, out


@pytest.mark.parametrize("brand", ["solis", "deye_solarman", "givenergy", "huawei_solar", "victron_gx", "fronius", "luxpower"])
def test_plan_keeps_power_for_the_event(brand):
    r, s, _ = plan_axle(brand=brand)
    x = [p for p in r.played if N + 7 * H <= p.slot.start < N + 8 * H]
    # falownik 3 kW: cała jego moc idzie na dom i do sieci
    assert all(p.export_kwh + p.slot.load_kwh > 1.3 for p in x) and all(p.state.value == "export" for p in x)
    assert min(100 * p.soc_end_kwh / 20.2 for p in x) >= 29 and s["axle"]["oplaca"] and s["axle"]["kwh"] > 1.4
    assert not [p for p in r.played if p.state.value == "export" and p not in x]            # poza wezwaniem bateria nic nie sprzedaje


def test_the_price_on_the_screen_does_not_contain_the_reward():
    """Nagrodę płaci Axle osobno i dopiero po fakcie: koszt prądu na ekranie nie może przez nią spaść."""
    r, *_ = plan_axle()
    for p in r.played:
        assert p.cost_p == pytest.approx(p.import_kwh * p.slot.import_p - p.export_kwh * p.slot.export_p, abs=.02)


def test_only_shown_events_change_nothing_in_the_plan():
    r, s, _ = plan_axle(kto="wyl")
    b, *_ = run({}, [])
    assert [(p.state, round(p.import_kwh, 3)) for p in r.played] == [(p.state, round(p.import_kwh, 3)) for p in b.played] and s["axle"]["kto"] == "wyl"


def test_storm_reserve_wins_over_the_event():
    r, s, _ = run(warn(N + 8 * H, N + 14 * H), [meteo()], axle=ogl(N + 9 * H, N + 10 * H))
    assert s["burza"] and min(100 * p.soc_start_kwh / 20.2 for p in r.played if N + 8 * H <= p.slot.start < N + 14 * H) >= s["burza"]["zapas"] - 4


def test_event_together_with_an_octopus_session():
    r, s, _ = run(down(N + 7 * H, N + 8 * H), [octo()], axle=ogl(N + 7 * H, N + 8 * H))
    assert at(r, N + 7 * H).export_kwh > .7 and s["octopus"]["sesje"] and s["axle"]["kwh"] > 1.4


@pytest.mark.parametrize("kto,moze,tryb,pl", [("emanager", True, "sterowanie", "odda do sieci około"), ("emanager", False, "sterowanie", "nie odda prądu"), ("emanager", True, "proba", "nie jest w trybie Sterowanie"),
                                              ("axle", None, "sterowanie", "steruje wtedy Axle"), ("wyl", None, "sterowanie", "tylko o tym informuje")])
def test_one_notification_per_event_says_what_will_happen(kto, moze, tryb, pl):
    ax = {"kto": kto, "moze": moze, "tryb": tryb, "nie_da_sie": {"pl": "Powód.", "en": "Reason."}, "od": "2026-12-29T17:00", "do": "2026-12-29T19:00", "kier": "export", "stawka_p": 100.0, "dno": 30, "kwh": 5.0, "cel": 30}
    s = {**NT.DEFAULTS, "sesje": True, "uslugi": ["notify.x"]}
    got = [x for x in NT.due(s, {}, D, {"axle": ax, "jezyk": "pl"}, None, None, "pl") if x[0] == "axle"]
    assert len(got) == 1 and pl in got[0][2]
    assert not [x for x in NT.due(s, {"axle": got[0][3]}, D, {"axle": ax, "jezyk": "pl"}, None, None, "pl") if x[0] == "axle"]
