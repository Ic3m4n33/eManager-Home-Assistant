"""Główny CT nie podaje odczytów (brak albo zacięcie), a w domu działa naraz wszystko: bateria ładuje się w godzinach zapisanych
w falowniku (Solis), auto na „Ładuj teraz”, Eddi dogrzewa wodę, pompa pracuje i dom włącza coś dużego. Razem ma się zmieścić
na głównym bezpieczniku, a potem wszystko wraca do poprzednich ustawień."""
from datetime import datetime

import pytest
from test_battery_export import ent
from test_whole_house import DAY, SEL, Dom, M

from domplan.ha import bezpiecznik as BC
from domplan.ha import sterowniki as SW

CH = "number.a"


class BezCT(Dom):
    def __init__(self, mp, jak, od=2.0, do=5.0, szczyt=10000, fuse=60, falownik_zyje=True):
        self.jak, self.od_h, self.do_h, self.szczyt, self.zyje, self.stary = jak, od, do, szczyt, falownik_zyje, None
        super().__init__(mp, 3, faults=False, auto={"soc_max": 100}, tryby={"ciepla_woda": "komfort"})
        self.now, self.soc, self.plug, self.press, self.car_soc, self.spikes, self.crash = DAY, 15.0, (0, 24), None, 5.0, set(), None
        self.block, self.cfg.main_fuse_a, self.tank, self.txt = ("00:00", "00:00", 50), fuse, 0.0, []
        self.cfg.charge_w, self.dhw_on, self.car = 3000, False, True
        self.boot()

    def boot(self):
        super().boot()
        self.r.notice = lambda k, pl, en: self.txt.append((self.now, k.split(":")[0], pl)) or 0

    def bez(self):
        return self.od_h <= self.hour() < self.do_h

    def full(self):
        load, car, bat, grid, pv, water = super().full()
        dom = 8000 if self.bez() and self.hour() >= self.od_h + .3 else 0          # piekarnik, płyta, czajnik – nie widać ich
        if bat > 0 and self.cheap(self.hour()):
            bat = min(bat, float(self.v[CH]) * 52)
        water = water if self.v[SEL] == "Normal" else 0.0                           # „Stopped” przerywa też dogrzewanie
        load = 400 + int(self.hour() * 60) * 37 % 91 + self.hp_w() + dom + car + water      # prawdziwy dom nigdy nie stoi co do wata
        return load, car, bat, load + bat - pv, pv, water

    def states(self):
        out = super().states()
        if self.bez():
            if self.jak == "brak":
                out["sensor.grid"]["state"] = "unavailable"
            elif self.jak == "sam_ct":
                self.stary = self.stary or {"sensor.grid": out["sensor.grid"]}
                out |= self.stary
            else:
                self.stary = self.stary or {k: out[k] for k in ("sensor.grid", "sensor.load", "sensor.bat", "sensor.pv")}
                out |= self.stary
            if not self.zyje:
                for k in (CH, "sensor.soc", "sensor.load", "sensor.bat", "sensor.pv"):
                    out[k] = {**out[k], "state": "unavailable"}
        return out

    def set_number(self, e, v, confirmed=False):
        assert self.zyje or not self.bez() or e == "number.car"
        super().set_number(e, v, confirmed)

    def snapshot(self):
        super().snapshot()
        self.store.latest["dom_szczyt_w"] = self.szczyt


def noc(w, godz=8):
    from domplan.ha import ev as EV
    EV.charge_now(w.store, True, w.now)
    w.rows = []
    w.ct = []
    while w.now < DAY + int(godz * 60) * M:
        w.run(w.now + M)
        w.now -= M
        r = w.full()
        w.now += M
        w.rows.append((w.now, w.hour(), r[3], r[1], r[5], r[2]))
        w.heat()
        w.tank += r[5] / 60000
        w.ct.append((getattr(w.store, "licznik", None) or {}).get("co", {}).get("pl"))
    return w


@pytest.mark.parametrize("jak, wolno_min", [("brak", 1), ("zaciety", 7), ("sam_ct", 7)])
def test_everything_at_once_stays_under_the_main_fuse(monkeypatch, jak, wolno_min):
    w = noc(BezCT(monkeypatch, jak))
    limit = w.cfg.main_fuse_a * 230
    zle = [r for r in w.rows if r[2] > limit]
    assert len(zle) <= wolno_min, [(round(r[1], 2), round(r[2])) for r in zle][:20]
    przed = [r for r in w.rows if 1.2 < r[1] < 2]
    assert max(r[5] for r in przed) > 2900 and max(r[3] for r in przed) > 1300, "przed utratą bateria i auto naprawdę brały prąd"
    w_trakcie = [r for r in w.rows if 2.3 < r[1] < 5]
    assert max(r[3] for r in w_trakcie) <= 6 * 230 and max(r[4] for r in w_trakcie) == 0
    assert 0 < max(r[5] for r in w_trakcie) < 2400, "bateria ładuje się wolniej, w godzinach zapisanych w falowniku"
    ch = [(round((t - DAY).total_seconds() / 3600, 2), v) for t, e, v in w.log if e == CH]
    assert len(ch) == 2 and ch[-1][1] == 62.5 and float(w.v[CH]) == 62.5, ch                 # jeden zapis w dół, jeden z powrotem
    ct = [x for x in w.txt if x[1] == "auto_licznik"]
    assert len(ct) == 2 and "nie podaje odczytów od 02:0" in ct[0][2] and "zmniejszone do" in ct[0][2] and "znów podaje" in ct[1][2], ct
    assert w.ct[-1] is None and any(w.ct)
    assert max(r[3] for r in w.rows if r[1] > 5.3) > 1300, "auto wróciło"
    assert w.hp.get("SET1") == "on" and {k: float(w.hp.get(k)) for k in w.hp_first} == {k: float(v) for k, v in w.hp_first.items()}
    assert any(k == "SET5" for _, k, _ in w.hp.calls), "pompa pracowała oszczędniej"


def test_a_short_dropout_writes_and_says_nothing(monkeypatch):
    w = noc(BezCT(monkeypatch, "brak", 2.0, 2.05), 4)
    assert not [x for x in w.log if x[1] == CH] and not [x for x in w.txt if x[1] == "auto_licznik"] and not any(w.ct)
    assert max(r[3] for r in w.rows if 2.02 < r[1] < 2.05) <= 6 * 230                          # auto i tak od razu


def test_when_it_fits_the_battery_is_left_alone(monkeypatch):
    w = noc(BezCT(monkeypatch, "brak", szczyt=10000, fuse=100), 6)
    assert not [x for x in w.log if x[1] == CH]
    assert any("mieści się obok domu" in x[2] for x in w.txt if x[1] == "auto_licznik")
    assert max(r[2] for r in w.rows) <= 100 * 230 and max(r[3] for r in w.rows if 2.1 < r[1] < 5) == 6 * 230


def test_a_silent_inverter_is_said_plainly_and_the_car_waits(monkeypatch):
    w = noc(BezCT(monkeypatch, "brak", falownik_zyje=False), 6)
    assert not [x for x in w.log if x[1] == CH]
    assert any("nie mogę teraz zmniejszyć" in x[2] for x in w.txt if x[1] == "auto_licznik")
    assert max(r[2] for r in w.rows if 2.05 < r[1] < 5) <= w.cfg.main_fuse_a * 230


def test_restart_and_control_off_bring_the_current_back(monkeypatch):
    w = BezCT(monkeypatch, "brak", 2.0, 7.0)
    noc(w, 3)
    assert float(w.v[CH]) < 62.5
    w.boot()
    if hasattr(w.store, "_licznik_pam"):
        del w.store._licznik_pam
    w.run(w.now + 3 * M)
    assert float(w.v[CH]) < 62.5 and w.store.ev_copy()["ogranicz"]["bylo"] == 62.5
    w.store.set_control({**w.store.control_copy(), "tryb": "podglad"})
    w.run(w.now + 3 * M)
    assert float(w.v[CH]) == 62.5 and not w.store.ev_copy().get("ogranicz")


def test_a_home_without_a_grid_sensor_never_gets_the_warning():
    from types import SimpleNamespace as NS
    assert not BC.jest_ct(NS(entities=NS(inverter={})), [])
    assert BC.jest_ct(NS(entities=NS(inverter={"moc_sieci_falownik": "sensor.x"})), [])


@pytest.mark.parametrize("marka, e, klucz, jedn, teraz, chce", [
    ("huawei_solar", "number.g", "storage_power_of_charge_from_grid", "W", "5000", 2280), ("givenergy_givtcp", "number.g", "battery_charge_rate", "W", "3000", 2280),
    ("foxess_modbus", "number.g", "max_charge_current", "A", "60", 40), ("sigenergy", "number.g", "plant_ess_max_charging_limit", "kW", "5", 2.28), ("deye_solarman", "number.g", "timed_charge_current", "A", "60", 40)])
def test_other_brands_reduce_their_own_setting(monkeypatch, marka, e, klucz, jedn, teraz, chce):
    from types import SimpleNamespace as NS

    from domplan.ha.store import Store
    monkeypatch.setattr(SW, "inverter_entities", lambda *a: [ent(e, klucz)])
    monkeypatch.setattr(SW, "registry", lambda c: {})
    st = {e: {"state": teraz, "attributes": {"unit_of_measurement": jedn, "min": 0, "max": 10000 if jedn == "W" else 100, "step": .01 if jedn == "kW" else 1}}}
    cl = NS(inverter_call=lambda d, s, x, confirmed=False, **k: st[e].update(state=str(x["value"])))
    cfg, store, now = NS(inverter_brand=marka, entities=NS(inverter={})), Store(None), datetime(2026, 12, 30, 2)
    BC._bateria(cl, store, cfg, [], st, now, {}, 2280.0, 3000.0, True, True, False)
    assert float(st[e]["state"]) == pytest.approx(chce, abs=.011)
    BC._bateria(cl, store, cfg, [], st, now + 60 * M, {}, 2280.0, 3000.0, True, False, True)
    assert float(st[e]["state"]) == float(teraz) and not store.ev_copy().get("ogranicz")


def test_short_freezes_after_the_failure_do_not_keep_the_battery_slowed(monkeypatch):
    """Licznik wrócił, ale co kilkanaście minut na chwilę staje: bateria nie może zostać z małym prądem do rana."""
    class Rwany(BezCT):
        def bez(self):
            h = self.hour()
            self.stary = self.stary if (teraz := 2 <= h < 3 or 3 <= h and round(h * 60) % 16 < 8) else None
            return teraz

        def full(self):
            self.od_h = 2.0 if self.hour() < 3 else 99.0
            return super().full()
    w = noc(Rwany(monkeypatch, "stoi"), 6)
    ch = [(round((t - DAY).total_seconds() / 3600, 1), v) for t, e, v in w.log if e == CH]
    assert len(ch) >= 2 and ch[0][1] < 62.5 and ch[1] == (ch[1][0], 62.5) and ch[1][0] < 4.5, ch
