"""Zaptec Go / Go 2 przez chmurę (custom-components/zaptec) i przez OCPP: rozpoznanie, zasady prądu, jedna droga sterowania
i to, co dzieje się z całym domem, gdy ładowarka przestaje odpowiadać. Wszystko w symulacji, nie na prawdziwej ładowarce."""
from datetime import datetime, time, timedelta
from types import SimpleNamespace as NS

import pytest
from test_whole_house import DAY, Dom, M, check, streak

from domplan.ha import devices as DV
from domplan.ha import drivers as DR
from domplan.ha import ev as EV
from domplan.ha import ladowarki as LA
from domplan.ha.client import HAError
from domplan.ha.store import Store

NOC, DZIEN = datetime(2026, 6, 10, 2), datetime(2026, 6, 10, 13)
# (urządzenie, domena, stały klucz, jednostka, stan, nazwa po polsku) – ze źródeł integracji
ENC = [("box", "sensor", "total_charge_power", "W", "0", "moc_ladowania"), ("box", "sensor", "charger_operation_mode", None, "connected_charging", "tryb_ladowarki"),
       ("box", "switch", "charger_operation_mode", None, "on", "ladowanie"), ("box", "sensor", "total_charge_power_session", "kWh", "1", "laczna_moc_ladowania_sesji"),
       ("box", "sensor", "completed_session.Energy", "kWh", "9", "zuzycie_w_zakonczonej"), ("box", "number", "charger_max_current", "A", "32", "maksymalny_prad_ladowarki"),
       ("box", "number", "charger_min_current", "A", "6", "minimalny_prad_ladowarki"), ("box", "number", "hmi_brightness", "%", "50", "jasnosc"),
       ("box", "switch", "permanent_cable_lock", None, "off", "stala_blokada_kabla"), ("box", "binary_sensor", "is_online", None, "on", "online"),
       ("box", "sensor", "charge_current_set", "A", "16", "przydzielony_prad"), ("inst", "number", "available_current", "A", "25", "dostepny_prad"),
       ("inst", "number", "three_to_one_phase_switch_current", "A", "0", "prad_przelaczania")]
JEZYK = {"polski": lambda k, d, i: f"garaz_{ENC[i][5]}", "angielski": lambda k, d, i: f"zap123_{k}".lower().replace(".", "_"), "niemiecki": lambda k, d, i: f"wandladestation_wert_{i}"}


def zaptec(nazwy="polski", nr="1", sn="ZAP000001"):
    """→ (stany, rejestr, {klucz albo klucz:domena: encja})"""
    st, reg, by = {}, {}, {}
    for i, (u, d, k, unit, s, _) in enumerate(ENC):
        if u == "inst" and nr != "1":
            continue
        e = f"{d}.{JEZYK[nazwy](k, d, i)}" + ("" if nr == "1" else "_" + nr)
        st[e] = {"entity_id": e, "state": s, "attributes": {"unit_of_measurement": unit, **({"max": 32, "min": 0} if d == "number" else {})}}
        reg[e] = {"platforma": "zaptec", "klucz": "", "uid": f"{u}{nr}_{k}", "urzadzenie": u + (nr if u == "box" else ""), "via": "inst" if u == "box" else "", "wpis": "w",
                  "producent": "Zaptec", "model": "Zaptec Go 2", "sn": sn if u == "box" else ""}
        by[k if k not in by else k + ":" + d] = e
    return st, reg, by


def ocpp(sn=None, producent="Zaptec"):
    st, reg = {}, {}
    for e, s in (("number.wallbox_maximum_current", "16"), ("sensor.wallbox_status_connector", "Charging"), ("sensor.wallbox_power_active_import", "0"), ("sensor.wallbox_serial", sn or "unknown")):
        st[e] = {"entity_id": e, "state": s, "attributes": {"max": 32} if e.startswith("number") else {"unit_of_measurement": "W" if "power" in e else None}}
        reg[e] = {"platforma": "ocpp", "uid": e, "urzadzenie": "cp", "producent": producent, "model": "", "klucz": "", "via": "", "wpis": "o", "sn": ""}
    return st, reg, {"id": "o", "kategoria": "ev", "marka": "ocpp", "nazwa": "OCPP", "parametry": {},
                     "encje": {"limit_pradu": "number.wallbox_maximum_current", "stan": "sensor.wallbox_status_connector", "moc": "sensor.wallbox_power_active_import"}}


@pytest.fixture(autouse=True)
def _clean():
    LA.SN.clear()
    yield
    DR.set_registry({})
    LA.SN.clear()


class H:
    """Jeden Zaptec i strażnik, minuta po minucie."""

    def __init__(self, grid=400.0, pv=0.0, fuse=60, drugi=False, **par):
        self.st, reg, self.by = zaptec()
        if drugi:
            s2, r2, _ = zaptec(nr="2")
            self.st |= s2
            reg |= r2
        DR.set_registry(reg)
        self.E = DV.detect("ev", "zaptec_go2", DV.entity_list(self.st, reg))["encje"]
        self.dev = [{"id": "ev", "kategoria": "ev", "marka": "zaptec_go2", "encje": self.E, "parametry": par}]
        self.s, self.calls, self.dziala, self.notes, self.ctl = Store(None), [], True, [], {"tryb": "sterowanie", "urzadzenia": {"ev": True}}
        self.s.control_copy = lambda: dict(self.ctl)
        self.cfg = NS(entities=NS(soc="sensor.soc", inverter={}), cheap_window=(time(1), time(8)), main_fuse_a=fuse)
        self.flow = {"pv": pv, "dom": 400, "siec": grid, "bateria": 0, "siec_znana": True, "bateria_znana": True, "urzadzenia": [{"id": "ev", "w": 0}]}
        self.inst, self.sw, self.stan = self.by["available_current"], self.E["sterowanie"], self.E["stan"]

    def charger_call(self, dom_, svc, x, confirmed=False):
        assert confirmed
        self.calls.append((svc, x["entity_id"], x.get("value")))
        if not self.dziala:
            raise HAError("500")
        if dom_ == "number":
            self.st[x["entity_id"]]["state"] = str(x["value"])
        else:
            on = svc == "turn_on"
            self.st[self.sw]["state"], self.st[self.stan]["state"] = "on" if on else "off", "connected_charging" if on else "connected_finished"

    def krok(self, now, **k):
        n = len(self.calls)
        r = EV.step(self, self.s, self.cfg, self.dev, self.st, self.flow, now, lambda *a: self.notes.append(a), **k)
        return r and r["stan"], [(a, c) for a, _, c in self.calls[n:]]


# ---- rozpoznanie --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("nazwy", JEZYK)
def test_recognised_in_any_language_and_uses_the_installation_current(nazwy):
    st, reg, by = zaptec(nazwy)
    DR.set_registry(reg)
    ents = DV.entity_list(st, reg)
    E = DV.detect("ev", "zaptec_go2", ents)["encje"]
    assert E["moc"] == by["total_charge_power"] and E["stan"] == by["charger_operation_mode"] and E["sterowanie"] == by["charger_operation_mode:switch"]
    assert E["limit_pradu"] == by["charger_max_current"] and E["energia_sesji"] == by["total_charge_power_session"]
    d = {"id": "a", "kategoria": "ev", "marka": "zaptec_go2", "encje": E}
    assert LA.rodzaj(d) == "zaptec" and LA.limit_e(d, st) == by["available_current"]
    z = [x for x in DV.suggest(ents, []) if x["kategoria"] == "ev"]
    assert len(z) == 1 and z[0]["marka"] == "zaptec_go2"


def test_installation_with_two_chargers_uses_the_chargers_own_limit():
    h = H(drugi=True)
    assert LA.limit_e(h.dev[0], h.st) == h.by["charger_max_current"]


def test_the_chargers_own_maximum_is_respected():
    h = H()
    h.st[h.by["charger_max_current"]]["state"] = "16"
    assert LA.max_a(h.dev[0], h.st) == 16


# ---- zasady prądu ---------------------------------------------------------------------------------------------------
def test_waits_by_day_charges_at_night_and_gives_the_settings_back():
    h = H()
    assert h.krok(DZIEN) == ("czeka", [("turn_off", None)])
    assert all(h.krok(DZIEN + k * M)[1] == [] for k in range(1, 40))
    assert h.krok(NOC + timedelta(days=1)) == ("okno", [("set_value", 32), ("turn_on", None)])
    h.krok(DZIEN + timedelta(days=1))
    h.ctl["urzadzenia"] = {}
    h.krok(DZIEN + timedelta(days=1, minutes=1))
    assert h.st[h.inst]["state"] == "25" and h.st[h.sw]["state"] == "on" and not h.s.ev_copy().get("marka")


def test_current_goes_up_every_15_minutes_and_down_at_once():
    h = H(grid=6900.0)                                                                             # miejsca na 24 A
    h.st[h.inst]["state"] = "32"
    assert h.krok(NOC)[1] == [("set_value", 24)]
    h.flow["urzadzenia"][0]["w"] = 24 * 230
    h.flow["siec"] = 24 * 230 + 400
    assert all(h.krok(NOC + k * M)[1] == [] for k in range(1, 15))                                   # jest miejsce, ale za wcześnie
    assert h.krok(NOC + 16 * M)[1] == [("set_value", 32)]
    h.flow["urzadzenia"][0]["w"], h.flow["siec"] = 32 * 230, 32 * 230 + 6000                        # dom włączył 6 kW
    assert h.krok(NOC + 20 * M)[1] == [("set_value", 6)]                                             # druga zmiana w 15 min: od razu minimum
    h.flow["urzadzenia"][0]["w"], h.flow["siec"] = 6 * 230, 14500
    assert h.krok(NOC + 21 * M) == ("bezpiecznik", [("turn_off", None)])


def test_late_power_reading_after_a_start_does_not_lower_the_current():
    h = H()
    h.krok(NOC)
    h.flow["siec"] = 32 * 230 + 400                                                                  # licznik już widzi auto, chmura jeszcze pokazuje 0 W
    assert h.krok(NOC + M)[1] == [] and h.krok(NOC + 2 * M)[1] == []
    h.flow["siec"] = 60 * 230                                                                        # prawdziwe przeciążenie obniża zawsze
    assert h.krok(NOC + 2 * M)[1]


def test_sun_leaves_a_margin_and_a_sale_stops_the_car():
    h = H(grid=-4600.0, pv=5000.0, slonce=True)
    h.s.ev_update(fazy={"id": "ev", "ile": 1, "pewne": True, "naj": 1})
    assert h.krok(DZIEN) == ("slonce", [("set_value", 16)])                                          # 80% z 20 A
    assert h.krok(DZIEN + 20 * M, selling=True) == ("sprzedaz", [("turn_off", None)])


def test_trial_writes_nothing_and_a_full_car_is_left_alone():
    h = H()
    h.ctl["tryb"] = "proba"
    h.krok(DZIEN)
    assert h.calls == [] and len(h.s.trial_copy()) == 1
    h = H()
    h.st[h.stan]["state"], h.st[h.sw]["state"] = "connected_finished", "unavailable"                  # auto samo skończyło: przełącznik jest niedostępny
    h.krok(NOC)
    assert not [c for c in h.calls if c[0].startswith("turn")]


def test_refused_commands_are_repeated_a_few_times_and_the_user_learns_why():
    h = H()
    h.dziala = False
    for k in range(60):
        h.krok(DZIEN + k * M)
    assert 3 <= len(h.calls) <= 6 and sum("Owner" in n[1] for n in h.notes) == 1


def test_a_charger_that_ignores_the_current_is_only_started_or_stopped():
    h = H(grid=6900.0)
    h.st[h.by["charge_current_set"]]["state"] = "32"                                                 # „stand-alone”: bierze 32 A mimo 24 A
    for k in range(12):
        h.krok(NOC + k * M)
    assert h.st[h.sw]["state"] == "off" and sum("stand-alone" in n[1] for n in h.notes) == 1


# ---- OCPP i chmura naraz -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("so, producent, razem", [("ZAP000001", "Zaptec", True), ("ZAP000009", "Zaptec", False), (None, "Zaptec", True), (None, "Easee", False)])
def test_the_same_charger_is_controlled_and_counted_once(so, producent, razem, monkeypatch):
    h = H()
    st, reg, o = ocpp(so, producent)
    DR.set_registry({**DR.REG, **reg})
    LA.numery(st)
    monkeypatch.setattr(DV, "core_devices", lambda *a: [])
    ov = {"dodatkowe": [h.dev[0], o]}
    assert [d["id"] for d in DV.all_devices(None, ov)] == (["o"] if razem else ["ev", "o"])
    widac = {d["id"]: d for d in DV.all_devices(None, ov, True)}
    assert len(widac) == 2 and widac["ev"].get("dubel") == ("o" if razem else None) and "dubel" not in ov["dodatkowe"][0]
    if razem:
        assert DV.involvement(widac["ev"], {"tryb": "sterowanie", "urzadzenia": {"ev": True}}) == "podglad"
        st["number.wallbox_maximum_current"]["state"] = "unavailable"                                   # OCPP milczy: nie przeskakujemy na chmurę
        assert [d["id"] for d in DV.all_devices(None, ov)] == ["o"]


def test_ocpp_refusing_the_current_is_reported_once_and_not_every_minute():
    h = H()
    st, reg, o = ocpp()
    h.dev, h.st, n = [o], st, []

    def odmowa(*a, **k):
        n.append(1)
        raise HAError("Rejected")
    h.set_number = odmowa
    for k in range(30):
        h.krok(DZIEN + k * M)
    assert 3 <= len(n) <= 9 and sum(x[0].startswith("ev_glucha") for x in h.notes) == 1


# ---- cały dom ------------------------------------------------------------------------------------------------------
class DomZ(Dom):
    """Dom z testów całej doby, w którym ładowarką jest Zaptec. Auto po podłączeniu rusza samo, a odczyty z chmury spóźniają się o minutę."""

    def __init__(self, mp, seed, droga="chmura", brak=(99, 99), jak="chmura", **k):
        super().__init__(mp, seed, box="wallbox", **k)
        self.droga, self.brak, self.jak, self.txt = droga, brak, jak, []
        self.swoje, self.bylo_auto, self.moc_przed = {"tryb": "", "on": "on", "lim": 32}, False, 0
        if droga == "chmura":
            self.car_dev.update(marka="zaptec_go2")
            w = {"moc": "sensor.carw", "stan": "sensor.carst", "sterowanie": "switch.car", "limit_pradu": "number.carmax"}
            self.car_dev["encje"].update(w)
            uid = {"sensor.carw": "total_charge_power", "sensor.carst": "charger_operation_mode", "switch.car": "charger_operation_mode", "number.carmax": "charger_max_current",
                   "binary_sensor.car": "is_online", "sensor.carset": "charge_current_set"}
            reg = {e: {"platforma": "zaptec", "uid": "b_" + u, "urzadzenie": "b", "via": "i"} for e, u in uid.items()}
            DR.set_registry({**self.hp.reg, **reg, "number.car": {"platforma": "zaptec", "uid": "i_available_current", "urzadzenie": "i", "via": ""}})
        else:
            self.car_dev.update(marka="ocpp")
            del self.car_dev["encje"]["sterowanie"]
        self.boot()

    def boot(self):
        super().boot()
        self.r.notice = lambda k, pl, en: self.txt.append((self.now, k.split(":")[0], pl)) or 0

    def bez(self):
        return self.brak[0] <= self.hour() < self.brak[1]

    def full(self):
        if self.car and not self.bylo_auto:
            self.swoje = {**self.swoje, "on": "on"}
        self.bylo_auto = self.car
        load, car, bat, grid, pv, water = super().full()
        x = int(self.hour() * 60) * 37 % 91                          # prawdziwy dom nigdy nie stoi co do wata
        load, grid = load + x, grid + x
        if bat > 0 and self.cheap(self.hour()) and (x := float(self.v["number.a"]) * 52) < bat:     # prąd ładowania ustawiony w falowniku
            grid, bat = grid - bat + x, x
        return load, car, bat, grid, pv, water

    def states(self):
        out = super().states()
        s, car = self.widac or self.swoje, self.full()[1]
        pelne = (self.car_soc or 0) >= 100
        laduje = self.car and s["on"] == "on" and s["lim"] >= 6 and not pelne
        U = {"attributes": {}}
        if self.droga == "ocpp":
            out["number.car"] = {"state": str(s["lim"]), "attributes": {"max": 32}}
            out["sensor.carst"] = {"state": "Charging" if self.car else "Available", **U}
        else:
            out["sensor.carst"] = {"state": "disconnected" if not self.car else "connected_charging" if laduje else "connected_requesting" if s["on"] == "on" and not pelne else "connected_finished", **U}
            out["switch.car"] = {"state": "on" if laduje else "off" if self.car and s["on"] == "off" else "unavailable", **U}
            out["number.car"], out["number.carmax"] = {"state": str(s["lim"]), "attributes": {"max": 40}}, {"state": "32", "attributes": {"max": 32}}
            out["binary_sensor.car"], out["sensor.carset"] = {"state": "on", **U}, {"state": str(s["lim"] if laduje else 0), **U}
            out["sensor.carw"]["state"] = str(round(self.moc_przed))
        self.moc_przed = car
        if self.bez():
            if self.jak == "offline":
                out["binary_sensor.car"]["state"] = "off"
            else:
                for e in ("number.car", "number.carmax", "switch.car", "sensor.carst", "sensor.carw", "binary_sensor.car", "sensor.carset"):
                    out[e] = {"state": "unavailable", **U}
        return {e: {**x, "entity_id": e} for e, x in out.items()}

    def charger_call(self, dom, srv, x, confirmed=False):
        assert confirmed and x["entity_id"] in ("switch.car", "number.car") and self.droga == "chmura"
        assert not self.bez(), "polecenie do ładowarki, która nie odpowiada"
        self.log.append((self.now, "prad" if dom == "number" else srv, x.get("value")))
        self.swoje = {**self.swoje, **({"lim": x["value"]} if dom == "number" else {"on": srv[5:]})}

    def set_number(self, e, v, confirmed=False):
        if e != "number.car":
            return super().set_number(e, v, confirmed)
        assert self.droga == "ocpp" and not self.bez()
        self.log.append((self.now, "prad", v))
        self.swoje = {**self.swoje, "lim": v}


@pytest.mark.parametrize("seed", range(10))
def test_a_day_with_zaptec_cloud(monkeypatch, seed):
    """Bateria, sprzedaż, Eddi, pompa i dwa tryby auta naraz: te same zasady domu, a prąd ładowarki zmieniany rzadko."""
    w = DomZ(monkeypatch, 400 + seed, share=("proba", "sterowanie")[seed % 2], exp=(5.0, 14.5)[seed // 2 % 2],
             auto={"cel_proc": 80, "pojemnosc_auta_kwh": 60}, tryby={"ev": ("inteligentny", "komfort")[seed // 4 % 2]})
    w.day()
    check(w)
    p = [(t, v) for t, e, v in w.log if e == "prad"]
    gora = [t for (_, a), (t, b) in zip(p, p[1:]) if b > a]
    assert all((b - a).total_seconds() >= 900 for a, b in zip(gora, gora[1:])) and len(p) <= 40, p
    w.store.set_control({**w.store.control_copy(), "tryb": "monitor"})
    w.run(w.now + 3 * M)
    assert not p or w.swoje["lim"] == 32


def noc(w, od, do):
    """Od wieczora do rana bez słońca, auto podłączone cały czas i bierze pełny prąd."""
    w.now, w.car, w.plug, w.press, w.crash, w.spikes, w.clouds, w.soc, w.car_soc = DAY + od * 60 * M, True, (0, 48), None, None, set(), [], 12.0, 5.0
    w.block, w.gone, w.tank, w.rows, w.store.latest = ("00:00", "00:00", 50), (99, 99), 99.0, [], {}
    w.v["number.a"], w.cfg.charge_w = "62.5", 3000
    while w.now < DAY + do * 60 * M:
        w.widac, w.poprz = w.poprz, dict(w.swoje)
        w.run(w.now + M)
        w.now -= M
        load, car, bat, grid, pv, water = w.full()
        w.now += M
        w.heat()
        w.rows.append((w.hour(), load - car, car, bat, grid))
    return w


@pytest.mark.parametrize("droga, jak", [("chmura", "chmura"), ("chmura", "offline"), ("ocpp", "chmura")])
def test_a_silent_charger_never_overloads_the_fuse_or_drains_the_battery(monkeypatch, droga, jak):
    """Komfort ładuje od wieczora, ładowarka milknie o 20:00, a o 1:00 falownik zaczyna ładować baterię obok auta, którego nie da się zmniejszyć."""
    w = DomZ(monkeypatch, 7, droga, (20, 28), jak, tryby={"ev": "komfort"}, auto={}, pump="reczny")
    w.cfg.main_fuse_a = 60
    noc(w, 18, 30)
    cisza = [r for r in w.rows if 20.1 < r[0] < 28]
    assert min(r[2] for r in cisza) > 5000, "auto ma naprawdę ładować się dalej"
    assert streak(w.rows, lambda r: r[4] > 60 * 230) <= 1, max(r[4] for r in w.rows)
    assert streak([r for r in w.rows if r[0] < 25], lambda r: r[3] < -300) <= 5, "bateria domu zasila auto"
    assert max(r[3] for r in cisza if r[0] > 25.2) < 2900 and max(r[3] for r in w.rows if r[0] > 28.5) > 2900, "ładowanie baterii zmniejszone i przywrócone"
    assert float(w.v["number.a"]) == 62.5
    n = [t for _, k, t in w.txt if k == "ev_lacznosc"]
    assert len(n) == 2 and "nie odpowiada od 20:0" in n[0] and "znów odpowiada" in n[1], n


def test_battery_is_released_when_the_house_shows_the_car_has_stopped(monkeypatch):
    w = DomZ(monkeypatch, 7, brak=(20, 24.9), tryby={"ev": "komfort"}, auto={}, pump="reczny")
    old = DomZ.full
    monkeypatch.setattr(DomZ, "full", lambda s: old(s) if s.hour() < 21 else (setattr(s, "car_soc", 100), old(s))[1])
    noc(w, 18, 24)
    assert max(-r[3] for r in w.rows if 20.2 < r[0] < 20.9) < 300 < max(-r[3] for r in w.rows if r[0] > 21.2)


def test_a_short_break_is_silent(monkeypatch):
    w = noc(DomZ(monkeypatch, 7, brak=(20, 20.05), tryby={"ev": "komfort"}, auto={}, pump="reczny"), 18, 22)
    assert not [x for x in w.txt if x[1] == "ev_lacznosc"] and w.store.ev_copy().get("lacz") is None
