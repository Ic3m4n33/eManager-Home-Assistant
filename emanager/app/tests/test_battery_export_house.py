"""Sprzedaż z baterii razem z resztą eManagera: prawdziwy strażnik (Runner.watch_once) co minutę na udawanym Solisie z autem.

Sam sterownik sprzedaży i wszystkie marki sprawdza test_battery_export.py; tu chodzi o to, co dzieje się MIĘDZY funkcjami."""
from datetime import datetime, timedelta

import pytest
from house import INV, config
from test_battery_export import HM, ent

from domplan.ha import sprzedaz as SP
from domplan.ha import sterowniki as SW
from domplan.ha.flow import Watchdog
from domplan.ha.live import Runner, self_sufficiency
from domplan.ha.store import Store
from domplan.model import BatteryState, HotWaterSpec, Slot, SlotPlan
from domplan.planner import plan_hot_water

D = datetime(2026, 12, 29, 16, 50)
M = timedelta(minutes=1)
WIN = [r[0] for r in HM[:4]]
AMP = "number.i_maksymalny_prad_rozladowania_tou"


class World:
    """Home Assistant z Solisem (ESPHome) i ładowarką; bateria i licznik liczone z tego, co jest ustawione w falowniku."""

    def __init__(self, monkeypatch, min_soc=50, soc=90.0, reserve=10.0, same_amp=False, block=("17:00", "19:00", 50), charge=()):
        self.now, self.soc, self.car, self.dead, self.log, self.notes, self.power, self.levels = D, soc, False, False, [], [], [], []
        self.v = {r[0]: r[2] for r in HM} | {"number.a": "62.5", "number.d": "40", "number.sh": "1", "number.sm": "0", "number.eh": "8", "number.em": "0", "number.car": "0", AMP: "50"}
        self.block, self.charge = block, charge
        inv = {**INV, "moc_sieci_falownik": "sensor.grid", "tryby": "sensor.tryb", "prad_rozladowania_tou": AMP}
        if same_amp:                                             # Solis z jedną encją prądu rozładowania w obu rolach
            inv["max_prad_rozladowania"] = AMP
        self.held = inv["max_prad_rozladowania"]
        self.cfg = config("pl", battery_min_pct=reserve)
        self.cfg.entities.inverter = inv
        self.store = Store(None)
        self.store.set_control({"tryb": "sterowanie", "urzadzenia": {"falownik": True, "ev": True}, "przycisk": True, "sprzedaz": {"tryb": "sterowanie", "min_soc": min_soc}})
        es = [ent(r[0], r[1]) for r in HM]
        monkeypatch.setattr(SW, "inverter_entities", lambda *a: es)
        monkeypatch.setattr(SW, "registry", lambda c: {})
        car = {"id": "auto", "kategoria": "ev", "marka": "zaptec", "nazwa": "Auto", "encje": {"limit_pradu": "number.car", "stan": "sensor.carst", "moc": "sensor.carw"}, "parametry": {}}
        monkeypatch.setattr("domplan.ha.devices.all_devices", lambda *a: [car])
        self.boot()

    def boot(self):
        """Nowy proces dodatku: zostaje tylko to, co zapisane w store."""
        self.r = Runner(self.cfg, self, 30, publish=False, store=self.store, log=lambda m: self.log_txt(m))
        self.r.local_now = lambda: self.now
        self.r.notice = lambda k, pl, en: self.notes.append(k.split(":")[0]) or 0
        self.wd = Watchdog()

    def log_txt(self, m):
        assert "błąd" not in str(m), m                           # żaden krok strażnika nie może się wywrócić

    # --- Home Assistant ---
    def sell_on(self):
        a, b = (int(float(self.v[WIN[i]])) * 60 + int(float(self.v[WIN[i + 1]])) for i in (0, 2))
        return a <= self.now.hour * 60 + self.now.minute < b and self.soc > 10

    def flows(self):
        car = float(self.v["number.car"]) * 230 if self.car else 0.0
        load, cap = 500 + car, min(3200, float(self.v[self.held]) * 52)
        if 1 <= self.now.hour < 8:
            return load, car, 3000 if self.soc < 100 else 0, load + (3000 if self.soc < 100 else 0)
        out = min(cap, float(self.v[AMP]) * 52) if self.sell_on() else min(load, cap)
        return load, car, -out, load - out

    def states(self):
        if self.dead:
            return {k: {"entity_id": k, "state": "unavailable", "attributes": {}} for k in (*self.v, "sensor.soc", "sensor.load", "sensor.pv", "sensor.bat", "sensor.grid")}
        load, car, bat, grid = self.flows()
        st = {k: {"state": str(v), "attributes": {"max": 62.5}} for k, v in self.v.items()}
        st |= {k: {"state": str(round(x)), "attributes": {"unit_of_measurement": u}} for k, x, u in (
            ("sensor.load", load, "W"), ("sensor.pv", 0, "W"), ("sensor.bat", bat, "W"), ("sensor.grid", grid, "W"), ("sensor.soc", self.soc, "%"), ("sensor.carw", car, "W"))}
        st["sensor.carst"] = {"state": "Charging" if self.car else "Disconnected", "attributes": {}}
        return {k: {**x, "entity_id": k} for k, x in st.items()}

    def state(self, e):
        return self.states()[e]

    def history(self, ids, a, b):
        return {}

    def set_number(self, e, v, confirmed=False):
        assert confirmed and not self.dead, e
        self.log.append((self.now, e, float(v)))
        self.v[e] = str(float(v))

    def inverter_call(self, dom, srv, data, confirmed=False):
        self.set_number(data["entity_id"], data["value"], confirmed)

    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return lambda *a, **k: {}

    # --- czas ---
    def snapshot(self):
        """Plan jak z przeliczenia co pół godziny."""
        t = self.now.replace(minute=self.now.minute // 30 * 30)
        a, b, cel = self.block
        rows = [t + i * 30 * M for i in range(48)]
        on = lambda x: a <= f"{x:%H:%M}" < b and x.date() == D.date()                         # noqa: E731
        left = b > f"{self.now:%H:%M}" and self.now.date() == D.date()
        self.store.latest = {"czas": f"{t:%Y-%m-%dT%H:%M}", "plan": [{"t": f"{x:%Y-%m-%dT%H:%M}", "stan": "charge" if 1 <= x.hour < 8 else "export" if on(x) else "normal"} for x in rows],
                             "sprzedaz": {"aktywna": True, "bloki": [{"od": f"2026-12-29T{max(a, f'{self.now:%H:%M}')}", "do": f"2026-12-29T{b}", "cel": cel}] if left else []}}

    def run(self, until, each=None):
        while self.now < until:
            if self.now.minute % 30 == 0 or not self.store.latest:
                self.snapshot()
            if each:
                each(self)
            self.alarm = self.r.watch_once(self.wd, self.now)
            load, car, bat, grid = self.flows()
            self.power.append((self.now, -bat, -grid))
            self.soc = min(100.0, self.soc + bat / 60 / 1000 / 20.2 * 100)
            self.levels.append(self.soc)
            self.now += M

    def at(self, h, m=0):
        return D.replace(hour=h, minute=m)

    def clean(self):
        return [float(self.v[e]) for e in WIN] == [0, 0, 0, 0] and not self.store.sale_copy().get("trwa")


def test_a_normal_evening_leaves_no_trace(monkeypatch):
    """Sprzedaż nie zgłasza sama siebie jako obcej zmiany, nie budzi alarmu i zostawia ustawienia, jakie były."""
    w = World(monkeypatch)
    before = dict(w.v)
    alarms = []
    w.run(w.at(23), lambda w: alarms.append(getattr(w.store, "alarm", None)))
    assert w.v == {k: str(float(v)) if k in {e for _, e, _ in w.log} else v for k, v in before.items()} and w.clean()
    assert max(p for t, _, p in w.power if w.at(17, 5) <= t < w.at(18, 50)) > 1000
    assert not any(alarms) and not (w.store.guard_copy().get("sprawy") or {})
    assert w.notes.count("sprzedaz") == 1 and w.notes.count("sprzedaz_koniec") == 1


@pytest.mark.parametrize("same_amp", [False, True])
def test_charge_now_for_the_car_ends_selling_and_every_current_comes_back(monkeypatch, same_amp):
    """„Ładuj teraz” w trakcie sprzedaży: bateria ma być trzymana, a sprzedaż ustępuje i nie liczy się jako nieudana."""
    w = World(monkeypatch, same_amp=same_amp)
    first = float(w.v[w.held])
    w.run(w.at(17, 20))
    assert w.sell_on()
    w.car = True
    w.store.ev_update(teraz_do="2026-12-29T18:10:00")
    w.run(w.at(17, 30))
    assert w.clean() and float(w.v[w.held]) == 0 and w.store.sale_copy()["ostatnia"]["powod"] == "auto"
    assert not w.store.sale_copy().get("nieudane")
    w.run(w.at(18, 5))
    assert w.clean()                                              # dopóki auto się ładuje, sprzedaż nie rusza ponownie
    w.run(w.at(18, 14))
    w.car = False
    w.run(w.at(23))
    assert float(w.v[w.held]) == first and float(w.v[AMP]) == 50 and w.clean()


def test_a_car_already_charging_keeps_selling_from_starting(monkeypatch):
    w = World(monkeypatch)
    w.car = True
    w.store.ev_update(teraz_do="2026-12-29T18:00:00")
    w.run(w.at(17, 55))
    assert not [e for _, e, _ in w.log if e in WIN]
    w.car = False
    w.run(w.at(18, 30))
    assert w.sell_on() and float(w.v[w.held]) == 40
    w.run(w.at(20))
    assert w.clean()


def test_the_higher_of_reserve_and_level_wins(monkeypatch):
    w = World(monkeypatch, min_soc=50, reserve=70.0, soc=78.0, block=("17:00", "23:00", 50))
    w.run(w.at(22, 30))
    sold = [t for t, _, p in w.power if p > 100]
    assert sold and w.clean() and w.store.sale_copy()["ostatnia"]["powod"] == "poziom"
    assert len(sold) < 60                                         # 8% z 20 kWh to około pół godziny


def test_night_charging_window_is_untouched(monkeypatch):
    w = World(monkeypatch, block=("22:00", "23:59", 50))
    w.run(w.at(8) + timedelta(days=1))
    assert w.clean() and not [x for x in w.log if x[1] in ("number.sh", "number.sm", "number.eh", "number.em", "number.a")]
    assert max(w.levels) > 99                            # i bateria naładowała się do pełna


@pytest.mark.parametrize("change", [{"tryb": "proba"}, {"tryb": "doradca"}, {"sprzedaz": {"tryb": "proba", "min_soc": 50}}, {"urzadzenia": {"falownik": False}}])
def test_leaving_control_during_selling_puts_settings_back(monkeypatch, change):
    w = World(monkeypatch)
    w.run(w.at(17, 20))
    assert w.sell_on()
    w.store.set_control({**w.store.control_copy(), **change})
    w.run(w.at(17, 24))
    n = len(w.log)
    assert w.clean()
    w.run(w.at(20))
    assert len(w.log) == n                                        # potem już ani jednego zapisu


def test_manual_change_during_selling_is_respected(monkeypatch):
    """Ktoś przestawia koniec rozładowania w falowniku: eManager kończy, nie nadpisuje tej wartości i nie zaczyna od nowa."""
    w = World(monkeypatch)
    w.run(w.at(17, 20))
    w.v[WIN[2]] = "18.0"
    w.run(w.at(20))
    assert float(w.v[WIN[2]]) == 18.0 and [float(w.v[e]) for e in WIN[:2]] == [0, 0] and not w.store.sale_copy().get("trwa")
    assert w.store.sale_copy()["ostatnia"]["powod"] == "inne" and len(w.store.sale_copy()["starty"]) == 1


@pytest.mark.parametrize("back", [(18, 0), (21, 30)])
def test_restart_in_the_middle(monkeypatch, back):
    """Dodatek pada bez pożegnania i wraca przed końcem okna albo długo po nim."""
    w = World(monkeypatch)
    w.run(w.at(17, 20))
    w.now = w.at(*back)
    w.boot()
    w.run(w.at(23))
    assert w.clean() and float(w.v[AMP]) == 50 and float(w.v[w.held]) == 40


@pytest.mark.parametrize("until", [(17, 25), (18, 0), (21, 0)])
def test_lost_connection_in_the_middle(monkeypatch, until):
    """Falownik znika z Home Assistant: bez zapisów w ciemno, a po powrocie wszystko jest przywrócone."""
    w = World(monkeypatch)
    w.run(w.at(17, 20))
    w.dead = True
    n = len(w.log)
    w.run(w.at(*until))
    assert len(w.log) == n
    w.dead = False
    w.run(w.at(23))
    assert w.clean() and float(w.v[AMP]) == 50 and "sprzedaz_blad" not in w.notes


def test_sold_battery_energy_is_not_solar_water():
    t = datetime(2026, 12, 29)
    rows = [SlotPlan(Slot(t + i * 30 * M, 0.0, 0.3, 30, 5), BatteryState.EXPORT, 10, 9, 0, 1.2, 0, -6) for i in range(12)]
    plan_hot_water(rows, HotWaterSpec(oil_price_per_litre=200.0))
    assert sum(p.export_kwh for p in rows) == pytest.approx(12 * 1.2)


def test_self_sufficiency_ignores_what_only_passed_through_the_battery():
    """Dzień: słońce 3, dom 10, pobór 7. Kupione nocą i sprzedane 5 kWh nie zmienia tego, ile domu pokryło słońce."""
    assert self_sufficiency(3, 12, 5, 10, 5) == self_sufficiency(3, 7, 0, 10) == 30
    assert self_sufficiency(3, 12, 5, 10) < 30                     # tak liczyło się bez tej poprawki


@pytest.mark.parametrize("soc,sold", [((50, 50), 0.0), ((50, 40), 0.3), ((None, None), 0.0)])
def test_mixed_cloud_is_not_a_battery_sale(soc, sold):
    """Pół godziny zmiennych chmur: oddane 0,3 i pobrane 0,5 kWh przy bezczynnej baterii to nie sprzedaż z baterii."""
    from domplan.ha.live import _days_stats
    now = datetime(2026, 12, 29, 12)
    ts = [now.replace(hour=0) + i * 30 * M for i in range(24)]
    act = [(t, 1.2, 1.0) if t.hour == 10 and t.minute == 0 else (t, 0.3, 0.0) for t in ts]
    meter = {t: (0.5, 0.3) if t.hour == 10 and t.minute == 0 else (0.3, 0.0) for t in ts}
    socs = [(t, soc[0] if t <= now.replace(hour=10) else soc[1]) for t in ts]
    d = _days_stats(config("pl"), None, act, socs, soc[1], now, days=1, meter=meter)[0]
    assert d["eksport_bat_kwh"] == sold


def test_cost_now_uses_the_export_price_of_this_half_hour():
    from domplan.ha import flow as FL
    from domplan.inputs import Rate, Tariff
    from datetime import time
    cfg = config("pl", tariff=Tariff((Rate(time(0), time(0), 30.0),), 5.0, half_hourly_export=(("2026-12-29T17:00", 60.0),)))
    cfg.entities.inverter = {**INV, "moc_sieci_falownik": "sensor.grid"}
    st = {k: {"state": v, "attributes": {"unit_of_measurement": "W"}} for k, v in (("sensor.load", "500"), ("sensor.pv", "0"), ("sensor.bat", "-3000"), ("sensor.grid", "-2500"), ("sensor.soc", "80"))}
    f = FL.compute(st, cfg, [], -1, now=datetime(2026, 12, 29, 17, 10))
    assert f["eksport_cena"] == 60 and f["koszt_teraz_ph"] == -150
