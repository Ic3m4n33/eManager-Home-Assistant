"""Dodatki Octopus i zapas przed burzą: rozpoznanie w każdym domu, wpływ na plan, auto, baterię, ekran i powiadomienia."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import pytest

from domplan.ha import burza as BZ
from domplan.ha import devices as DV
from domplan.ha import drivers as DR
from domplan.ha import ev as EV
from domplan.ha import notify as NT
from domplan.ha import octopus_dod as OD
from domplan.ha import snapshot as SN
from domplan.ha.live import run_once
from domplan.ha.store import Store
from house import CAP, House, check_screens, config, typical_days

NOW = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
N, TZ = NOW.replace(tzinfo=None), ZoneInfo("Europe/London")
H = timedelta(hours=1)
DISP, DOWN, UP, MA = "binary_sensor.d", "event.down", "event.up", "binary_sensor.kent"
CTRL = {"control": {"tryb": "sterowanie", "urzadzenia": {"falownik": True, "ev": True}}, "ev": {}}
iso = lambda t: t.replace(tzinfo=timezone.utc).isoformat()      # noqa: E731


def octo(**p):
    return {"id": "o", "kategoria": "dostawca", "marka": "octopus", "encje": {"dyspozycje": DISP, "sesje_dol": DOWN, "sesje_gora": UP}, "parametry": {"okna": True, "sesje": True, **p}}


def meteo(**p):
    return {"id": "m", "kategoria": "ostrzezenia", "marka": "meteoalarm", "encje": {"ostrzezenie": MA}, "parametry": {"prog": 3, "zapas_proc": 80, **p}}


def disp(*planned, on="off", src="SMART", **k):
    return {DISP: {"state": on, "attributes": {"planned_dispatches": [{"start": iso(a), "end": iso(b), "source": src} for a, b in planned], "completed_dispatches": [], "started_dispatches": [], **k}}}


def down(a, b, pts=2000, joined=True):
    x = [{"id": 1, "start": iso(a), "end": iso(b), "octopoints_per_kwh": pts}]
    return {DOWN: {"state": "2026-12-20T09:00:00+00:00", "attributes": {"joined_events": x if joined else [], "available_events": [] if joined else x}}}


def warn(a, b, lvl="3; orange; Severe", typ="1; Wind", on="on"):
    return {MA: {"state": on, "attributes": {"awareness_level": lvl, "awareness_type": typ, "onset": iso(a), "expires": iso(b)}}}


class Dom(House):
    dod = {}

    def states(self):
        return {**super().states(), **{e: {"entity_id": e, **s} for e, s in self.dod.items()}}


def run(dod, devices, now=NOW, car=CTRL, sun=2.0, brand="solis", cfg=None, prev=None, use=16.0, axle=None):
    h = Dom(typical_days(now, sun=sun, use=use), lambda *_: [sun / 9 if 20 <= i < 29 else 0 for i in range(48)])
    h.now, h.out, h.dod = now, {}, dod
    cfg = cfg or config(**({"inverter_brand": brand} if brand else {}))
    r = run_once(cfg, h, now, publish=True, car=car, devices=devices, previous=prev, axle=axle)
    return r, SN.build(r, cfg, Store(None), 1.0), h.out


def at(r, t):
    return next(p for p in r.played if p.slot.start == t)


# ---- rozpoznanie ------------------------------------------------------------------------------------------------------
OCT = {"binary_sensor.moje_auto_tani_prad": "octopus_energy_00000000-0002-4000_intelligent_dispatching", "event.sesje_grudzien": "octopus_energy_a-1_octoplus_power_down_events",
       "event.stare_sesje": "octopus_energy_a-1_octoplus_saving_session_events", "event.darmowy": "octopus_energy_a-1_octoplus_power_up_events", "sensor.punkty": "octopus_energy_a-1_octoplus_points"}


@pytest.fixture(autouse=True)
def _clean():
    yield
    DR.set_registry({})


def test_octopus_and_warnings_are_found_whatever_their_names():
    reg = {e: {"platforma": "octopus_energy", "uid": u, "klucz": None} for e, u in OCT.items()} | {"binary_sensor.wielkopolskie": {"platforma": "meteoalarm", "uid": "01HX", "klucz": None},
           "binary_sensor.drzwi": {"platforma": "zha", "uid": "1", "klucz": None}}
    DR.set_registry(reg)
    es = DV.entity_list({e: {"state": "off", "attributes": {}} for e in reg}, reg)
    assert DV.detect("dostawca", "octopus", es)["encje"] == {"dyspozycje": "binary_sensor.moje_auto_tani_prad", "dyspozycje_2": None, "sesje_dol": "event.sesje_grudzien", "sesje_gora": "event.darmowy"}
    assert DV.detect("ostrzezenia", "meteoalarm", es)["encje"] == {"ostrzezenie": "binary_sensor.wielkopolskie"}
    got = {(s["kategoria"], s["marka"]) for s in DV.suggest(es, [])}
    assert {("dostawca", "octopus"), ("ostrzezenia", "meteoalarm")} <= got
    # bez Intelligent, tylko ze starymi sesjami – nadal znajduje
    es2 = [e for e in es if e["id"] == "event.stare_sesje"]
    assert next(s for s in DV.suggest(es2, []) if s["kategoria"] == "dostawca")["encje"] == {"sesje_dol": "event.stare_sesje"}
    # bez rejestru HA – po końcówce nazwy
    e3 = "binary_sensor.octopus_energy_00000000_intelligent_dispatching"
    assert DV.detect("dostawca", "octopus", DV.entity_list({e3: {"state": "off"}}))["encje"]["dyspozycje"] == e3
    assert not DV.suggest(DV.entity_list({"binary_sensor.drzwi": {"state": "off"}, "event.dzwonek": {"state": "x"}}), [])


def test_saving_the_devices():
    known = {DISP, DOWN, UP, MA}
    ov, planned = DV.save_device({}, {**octo(), "id": None}, known)
    assert planned and ov["dodatkowe"][0]["parametry"] == {"okna": True, "sesje": True, "dolacz": False, "gora_zapisany": False}
    ov, _ = DV.save_device(ov, {**meteo(zapas_proc=60, prog=4), "id": None}, known)
    assert ov["dodatkowe"][1]["parametry"] == {"zapas_proc": 60.0, "prog": 4}
    with pytest.raises(DV.DeviceError):
        DV.save_device(ov, {**meteo(zapas_proc=5), "id": None}, known)


# ---- Intelligent Go ---------------------------------------------------------------------------------------------------
def halves(dod, now=N, w=None):
    return [(t.strftime("%d %H:%M"), k) for t, k in OD.tanie(octo(), dod, TZ, now, w)]


def test_which_halves_are_cheap():
    assert halves(disp((N + 3 * H, N + 4 * H))) == [("20 13:00", "plan"), ("20 13:30", "plan")]
    assert halves(disp((N + 3 * H, N + 3 * H + timedelta(minutes=35)))) == [("20 13:00", "plan")]                       # skrawek 5 minut to nie tania półgodzina
    assert not halves(disp((N + 3 * H, N + 4 * H), src="BOOST"))
    long = disp((N + 3 * H, N + 11 * H))
    assert len(halves(long)) == 12                                                                                     # 6 godzin na dobę
    assert len(halves(disp((N + 3 * H, N + 11 * H), (N + 27 * H, N + 28 * H)))) == 14                                    # od południa nowa doba
    now = N + timedelta(minutes=10)
    assert halves(disp((N, N + H), on="on"), now, 7000) == [("20 10:00", "teraz"), ("20 10:30", "plan")]
    assert halves(disp((N, N + H), on="on"), now, 0) == [("20 10:30", "plan")]                                            # auto nie ładuje: zwykła cena
    summer = datetime(2026, 7, 1, 12, 0)
    assert OD.tanie(octo(), disp((summer, summer + H)), TZ, summer, None)[0][0] == datetime(2026, 7, 1, 13)              # UTC → czas lokalny
    assert not halves({DISP: {"state": "unavailable", "attributes": {"planned_dispatches": [{"start": iso(N), "end": iso(N + H)}]}}})


def test_plan_charges_the_battery_in_the_extra_hours_and_costs_less():
    dod = disp((N + 3 * H, N + 6 * H))
    base, sb, _ = run({}, [octo()], use=30.0)
    r, s, out = run(dod, [octo()], use=30.0)
    assert at(r, N + 3 * H).slot.import_p == at(base, N + 16 * H).slot.import_p < at(base, N + 3 * H).slot.import_p
    assert r.okna_toczone and any(p.state.value == "charge" for p in r.played if N + 3 * H <= p.slot.start < N + 6 * H)
    assert sum(p.cost_p for p in r.played) < sum(p.cost_p for p in base.played) - 20
    assert s["octopus"]["tanie"] == [{"od": "2026-12-20T13:00", "do": "2026-12-20T16:00", "p": at(r, N + 3 * H).slot.import_p}] and not sb["octopus"]["tanie"]
    assert r.okna_zyczenie and not r.kilka_por      # także przy ochronie pamięci falownika, bez pytania o wybór
    pelno, _, _ = run(dod, [octo()], use=30.0, car={"control": {**CTRL["control"], "pamiec": {"wybor": "chron", "limit": 12}}, "ev": {}, "zapisy_dzis": 12})
    assert not pelno.okna_toczone                  # dzienny limit zapisów obowiązuje i tutaj
    assert not check_screens(r, s, out)
    off, _, _ = run(dod, [octo(okna=False)], use=30.0)
    none, _, _ = run(dod, [], use=30.0)
    assert [p.slot.import_p for p in off.played] == [p.slot.import_p for p in none.played] == [p.slot.import_p for p in base.played]


def test_small_fuse_leaves_the_battery_out():
    cfg = replace(config(inverter_brand="solis"), main_fuse_a=40)
    r, s, _ = run(disp((N + 3 * H, N + 6 * H)), [octo()], cfg=cfg)
    assert s["octopus"]["za_maly_bezpiecznik"] and not s["octopus"]["tanie"] and at(r, N + 3 * H).slot.import_p > 20


class Client:
    def __init__(self):
        self.v = {"number.d": "40"}
        self.log = []

    def state(self, e):
        return {"state": self.v[e]}

    def set_number(self, e, v, confirmed=False):
        self.log.append((e, float(v)))
        self.v[e] = str(v)


def test_octopus_keeps_the_charger_and_the_battery_does_not_feed_the_car():
    c, s = Client(), Store(None)
    s.control_copy = lambda: {"tryb": "sterowanie", "urzadzenia": {"ev": True, "falownik": True}}
    cfg = NS(entities=NS(soc="x", inverter={"max_prad_rozladowania": "number.d"}), cheap_window=(datetime(2026, 1, 1, 1).time(), datetime(2026, 1, 1, 8).time()), main_fuse_a=60)
    ev = {"id": "ev", "kategoria": "ev", "marka": "ocpp", "encje": {"limit_pradu": "number.l_maximum_current", "stan": "sensor.s", "moc": "sensor.w"}, "parametry": {"slonce": True}}
    st = {**disp((N, N + H), on="on"), "sensor.w": {"state": "7.2", "attributes": {"unit_of_measurement": "kW"}}, "sensor.s": {"state": "Charging"}, "number.l_maximum_current": {"state": "32"}}
    step = lambda t: EV.step(c, s, cfg, [ev, octo()], st, {"urzadzenia": [], "siec": 500}, t)["stan"]                # noqa: E731
    assert step(N + timedelta(minutes=1)) == "octopus" and c.log == [("number.d", 0.0)]
    st["sensor.w"]["state"] = "0"
    assert step(N + timedelta(minutes=40)) == "octopus" and c.log[-1] == ("number.d", 40.0) and len(c.log) == 2       # ładowarki nikt nie ruszył
    st["sensor.w"]["state"] = "7.2"
    step(N.replace(hour=3))
    assert len(c.log) == 2                                                                                           # w tanim oknie bateria i tak stoi


# ---- sesje ------------------------------------------------------------------------------------------------------------
def test_power_down_the_battery_is_ready_and_the_price_on_screen_is_real():
    a, b = N + 7 * H, N + 8 * H
    base, sb, _ = run({}, [octo()], brand=None)
    r, s, out = run(down(a, b), [octo()], brand=None)
    grid = lambda x: sum(p.import_kwh for p in x.played if a <= p.slot.start < b)                                      # noqa: E731
    assert grid(r) <= grid(base) + 1e-6 and grid(r) < 0.05
    assert at(r, a).slot.bonus_p == 250 and at(r, a).slot.import_p == at(base, a).slot.import_p
    assert abs(sum(p.cost_p for p in r.played) - sum(p.cost_p for p in base.played)) < 60                             # koszt nie skacze o nagrodę
    assert s["octopus"]["sesje"] == [{"rodzaj": "dol", "od": "2026-12-20T17:00", "do": "2026-12-20T18:00", "p": 250.0, "moja": True}]
    assert not check_screens(r, s, out)


def test_not_joined_changes_nothing_but_tells_the_user():
    a, b = N + 7 * H, N + 8 * H
    r, s, _ = run(down(a, b, joined=False), [octo()])
    base, _, _ = run({}, [octo()])
    assert [p.state for p in r.played] == [p.state for p in base.played] and not at(r, a).slot.bonus_p
    set_ = {**NT.DEFAULTS, "uslugi": ["notify.x"]}
    msg = [m for m in NT.due(set_, {}, N, s, None, None, 'pl') if m[0] == "sesja_dol"]
    assert len(msg) == 1 and "dołącz" in msg[0][2]
    assert not [m for m in NT.due(set_, {"sesja_dol": msg[0][3]}, N, s, None, None, 'pl') if m[0] == "sesja_dol"]


def test_power_up_only_when_the_user_says_they_join():
    a, b = N + 3 * H, N + 5 * H
    dod = {UP: {"state": "x", "attributes": {"events": [{"code": "1", "start": iso(a), "end": iso(b)}], "available_events": []}}}
    r, _, _ = run(dod, [octo()])
    assert not at(r, a).slot.bonus_p
    r, s, out = run(dod, [octo(gora_zapisany=True)])
    assert at(r, a).slot.bonus_p == -at(r, a).slot.import_p
    assert not check_screens(r, s, out)


# ---- burza ------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("x, ok", [(dict(), True), (dict(lvl="2; yellow; Moderate"), False), (dict(typ="8; forest-fire"), False), (dict(typ="3; Thunderstorm"), True), (dict(on="off"), False), (dict(lvl=None), False)])
def test_which_warnings_count(x, ok):
    assert bool(BZ.ostrzezenie([meteo()], warn(N + 4 * H, N + 12 * H, **x), TZ, N)) is ok
    assert not BZ.ostrzezenie([], warn(N, N + H), TZ, N)


@pytest.mark.parametrize("brand, zapas", [("solis", 100), ("givenergy", 80)])
def test_the_reserve_is_there_all_through_the_storm(brand, zapas):
    a, b = N + 8 * H, N + 14 * H
    r, s, out = run(warn(a, b), [meteo()], brand=brand)
    lvl = [100 * p.soc_start_kwh / CAP for p in r.played if a <= p.slot.start < b]
    assert s["burza"]["zapas"] in (zapas, 100) and min(lvl) >= s["burza"]["zapas"] - 3
    after = [100 * p.soc_end_kwh / CAP for p in r.played if b + 20 * H <= p.slot.start]
    assert min(after) < 70                                                                                          # potem zwykły plan
    assert not check_screens(r, s, out)
    m = [x for x in NT.due({**NT.DEFAULTS, "uslugi": ["notify.x"]}, {}, N, s, None, None, "pl") if x[0] == "burza"]
    assert len(m) == 1 and "wiatr" in m[0][2]


def test_all_at_once_and_a_broken_entity():
    dod = {**disp((N + 3 * H, N + 5 * H)), **down(N + 7 * H, N + 8 * H), **warn(N + 10 * H, N + 20 * H)}
    r, s, out = run(dod, [octo(gora_zapisany=True), meteo()])
    assert not check_screens(r, s, out)
    assert s["octopus"]["tanie"] and s["octopus"]["sesje"] and s["burza"]
    zle = {DISP: {"state": "on", "attributes": {"planned_dispatches": "x", "completed_dispatches": [None, {"start": "?", "end": None}]}}, DOWN: {"state": None},
           MA: {"state": "on", "attributes": {"awareness_level": "?", "awareness_type": 5, "expires": "?"}}}
    r, s, out = run(zle, [octo(), meteo()])
    assert not s["burza"] and not s["octopus"]["tanie"] and not s["octopus"]["sesje"]


def test_signature_changes_only_with_the_news():
    d, dv = disp((N + 3 * H, N + 4 * H)), [octo(), meteo()]
    a = OD.podpis(dv, d, TZ, N)
    assert a == OD.podpis(dv, d, TZ, N + timedelta(minutes=9)) != OD.podpis(dv, disp(), TZ, N)
    assert OD.podpis([], d, TZ, N) is None
