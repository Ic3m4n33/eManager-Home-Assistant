"""Taryfy z kilkoma tanimi porami i falownik z jednym oknem ładowania (Solis lokalnie, SolaX): okno jedzie za planem."""
from datetime import datetime, time, timedelta
from types import SimpleNamespace as NS

import pytest
from house import CAP, INV, House, config, typical_days

from domplan.ha import apply as AP
from domplan.ha import okna as OK
from domplan.ha import snapshot as SN
from domplan.ha import sterowniki as SW
from domplan.ha.live import run_once
from domplan.ha.store import Store
from domplan.inputs import Rate, Tariff

M, H = timedelta(minutes=1), timedelta(minutes=30)
T0 = datetime(2026, 12, 15, 12, 0)                       # wtorek
COSY = Tariff((Rate(time(0), time(4), 27), Rate(time(4), time(7), 13), Rate(time(7), time(13), 27), Rate(time(13), time(16), 13),
               Rate(time(16), time(19), 41), Rate(time(19), time(22), 27), Rate(time(22), time(0), 13)), 12.0)
ZWYKLA = Tariff((Rate(time(1), time(8), 17.82), Rate(time(8), time(1), 37.27)), 10.32)


def agile():
    base = [18, 17, 16, 15, 15, 16, 18, 22, 25, 24, 21, 17, 13, 12, 15, 20, 38, 41, 39, 28, 25, 23, 20, 19]
    rows, t = [], T0.replace(hour=0)
    for i in range(24 * 6 * 2):
        s = t + i * H
        rows.append((s.strftime("%Y-%m-%dT%H:%M"), base[s.hour] + (i * 7 % 5) - 2 + (6 if s.day % 2 and s.hour < 6 else 0)))
    return Tariff((Rate(time(0), time(0), 24),), 10.0, half_hourly=tuple(rows))


class Zycie(House):
    """Dom, w którym falownik robi to, co ma wpisane w oknie: w oknie ładuje pełną mocą i nie oddaje, poza nim zwykła praca."""

    def __init__(self, soc=40.0, window=(4, 0, 7, 0), solax=False):
        super().__init__(typical_days(T0 + 3 * timedelta(days=1), days=16), lambda now, d0: [2.0 / 18 if 20 <= n < 38 else 0 for n in range(48)], soc=soc)
        self.halves = typical_days(T0 + 3 * timedelta(days=1), days=16)
        self.v = {"number.a": 62.5, "number.d": 62.5, **dict(zip((INV[r] for r in OK.ROLE), map(float, window)))}
        self.pct, self.calls, self.p, self.stay = soc, [], 0.0, set()

    def states(self, pelne=True):
        st = super().states() if pelne else {"sensor.soc": {}}             # sterownik czyta tylko okno i poziom baterii
        for k, v in self.v.items():
            st[k] = {"entity_id": k, "state": f"{v:g}", "attributes": {"max": 62.5}}
        st["sensor.soc"]["state"] = str(round(self.pct))
        return st

    def inverter_call(self, dom, svc, data, confirmed=False):
        assert confirmed and dom == "number" and svc == "set_value"
        self.calls.append((self.now, data["entity_id"], data["value"]))
        if data["entity_id"] not in self.stay:
            self.v[data["entity_id"]] = float(data["value"])

    def fizyka(self, tariff, t):
        use, sun = self.halves[t.replace(minute=t.minute // 30 * 30)]
        use, sun = use / 30, sun / 30
        o = (int(self.v["number.sh"] * 60 + self.v["number.sm"]), int(self.v["number.eh"] * 60 + self.v["number.em"]))
        kwh = self.pct * CAP / 100
        if OK.pokrycie(o)(t.hour * 60 + t.minute):
            d = min(self.v["number.a"] * 52 / 60000, CAP - kwh)
            grid = use - sun + d / 0.93
        elif use > sun:
            d = -min((use - sun) / 0.9, 3.2 / 60, max(0, kwh - 0.1 * CAP))
            grid = use - sun + d * 0.9
        else:
            d = min(sun - use, CAP - kwh)
            grid = use - sun + d
        self.pct = (kwh + d) * 100 / CAP
        self.p += max(grid, 0) * tariff.import_at(t) - max(-grid, 0) * tariff.export_at(t)


def zyj(tariff, cw, godzin=24, toczy=True, **kw):
    """Plan co godzinę, sterownik co minutę. → (dom, store, kosztu pensy razem z wyceną baterii)."""
    h, store = Zycie(**kw), Store(None)
    cfg = config(tariff=tariff, cheap_window=cw, inverter_brand="solis_modbus")
    ctl = {"tryb": "sterowanie" if toczy else "doradca", "urzadzenia": {"falownik": True}, "pamiec": {"wybor": "automat", "limit": 20}}
    store.set_control({**store.control_copy(), **ctl})
    snap, key, h.snaps, h.soc = None, None, [], []
    for i in range(godzin * 60):
        t = T0 + i * M
        h.now = t.replace(tzinfo=__import__("datetime").timezone.utc)
        if i % 60 == 0:
            r = run_once(cfg, h, h.now, publish=False, archive=store.forecasts_copy(), previous=key, car={"ev": {}, "control": store.control_copy()})
            key, snap = r.decision.chosen.key, SN.build(r, cfg, store, 1.0)
            h.snaps.append(snap)
        SW.step(h, store, cfg, [], h.states(False), snap, t)
        h.fizyka(tariff, t)
        h.soc.append(h.pct)
    return h, store, h.p - (h.pct - kw.get("soc", 40.0)) * CAP / 100 * 13


def okna_h(h):
    return sorted({t for t, *_ in h.calls})


@pytest.fixture(autouse=True)
def _reg(monkeypatch):
    monkeypatch.setattr(SW, "registry", lambda c: {})


def test_which_tariffs_move_the_window():
    ceny = lambda t: [(T0 + i * H, t.import_at(T0 + i * H)) for i in range(96)]          # noqa: E731
    assert OK.wiele(ceny(COSY), (time(4), time(7)))
    assert OK.wiele(ceny(agile()), (time(1), time(5)))
    assert not OK.wiele(ceny(ZWYKLA), (time(1), time(8)))
    assert not OK.wiele(ceny(Tariff((Rate(time(0), time(0), 25),), 10)), (time(0), time(0)))
    c = {"tryb": "sterowanie", "urzadzenia": {"falownik": True}}
    cfg = config(tariff=COSY, cheap_window=(time(4), time(7)), inverter_brand="solis_modbus")
    assert OK.toczy(cfg, c, ceny(COSY)) and not OK.toczy(cfg, {**c, "tryb": "doradca"}, ceny(COSY))
    assert not OK.toczy(config(tariff=ZWYKLA, cheap_window=(time(1), time(8)), inverter_brand="solis_modbus"), c, ceny(ZWYKLA))
    assert not OK.toczy(config(tariff=COSY, cheap_window=(time(4), time(7)), inverter_brand="deye_solarman"), c, ceny(COSY))


@pytest.mark.parametrize("nazwa", ["cosy", "agile"])
def test_window_follows_the_plan_and_saves(nazwa):
    tariff, cw = (COSY, (time(4), time(7))) if nazwa == "cosy" else (agile(), (time(1), time(5)))
    w = (cw[0].hour, 0, cw[1].hour, 0)
    h, store, p = zyj(tariff, cw, window=w)
    _, _, old = zyj(tariff, cw, window=w, toczy=False)
    print(nazwa, "pensy: jedno okno", round(old), "okno za planem", round(p), "zapisy", len(h.calls), [f"{t:%d %H:%M}" for t in okna_h(h)])
    assert all(s["okna_toczone"] for s in h.snaps)
    assert p < old - 20                                                    # w dobę wyraźnie taniej
    assert store.control_copy()["tryb"] == "sterowanie"                    # wykrywanie pętli się nie włączyło
    dni = [sum(c[0].date() == d for c in h.calls) for d in {c[0].date() for c in h.calls}]
    assert len(okna_h(h)) <= 12 and max(dni) <= 20                          # wybrany dzienny limit
    assert not any((s["zmiany"] or (s["zmiany_przed"] or {}).get("zmiany")) for s in h.snaps)      # nic do ręcznego ustawienia


def test_simple_tariff_is_untouched():
    h, _, _ = zyj(ZWYKLA, (time(1), time(8)), godzin=3, window=(1, 0, 8, 0))
    assert not h.calls and not any(s["okna_toczone"] for s in h.snaps)


# --- jeden krok, bez planowania ---
def blok(a, b, cel, start=T0):
    out, t, end = [], start.replace(hour=0, minute=0), start + timedelta(hours=40)
    while t < end:
        lad = any(x <= t < y for x, y in ((a, b),))
        out.append({"t": t.strftime("%Y-%m-%dT%H:%M"), "stan": "charge" if lad else "normal", "import": 1.0 if lad else 0.0, "bateria": cel})
        t += H
    return {"plan": out, "okna_toczone": True, "czas": start.strftime("%Y-%m-%dT%H:%M")}


CFG = config(tariff=COSY, cheap_window=(time(4), time(7)), inverter_brand="solis_modbus")


def dom(tryb="sterowanie", **kw):
    h, s = Zycie(**kw), Store(None)
    s.set_control({**s.control_copy(), "tryb": tryb, "urzadzenia": {"falownik": True}, "pamiec": {"wybor": "automat", "limit": 20}})
    return h, s


def krok(h, s, snap, t):
    h.now = t.replace(tzinfo=__import__("datetime").timezone.utc)
    return SW.step(h, s, CFG, [], h.states(), snap, t)


def test_target_reached_ends_the_window_early():
    h, s = dom(soc=50)
    snap = blok(T0, T0 + 4 * H, 60)
    assert krok(h, s, snap, T0)["stan"] == "zapis" and h.v["number.eh"] == 14
    krok(h, s, snap, T0 + M)
    h.pct = 61
    assert krok(h, s, snap, T0 + 40 * M)["stan"] == "zapis"
    assert [h.v[INV[r]] for r in OK.ROLE] == [0, 0, 0, 0]                  # nic więcej w planie → okno puste
    h.pct = 55
    n = len(h.calls)
    for k in range(41, 119):                                             # poziom spada – nie zaczynamy od nowa
        krok(h, s, snap, T0 + k * M)
    assert len(h.calls) == n
    krok(h, s, blok(T0, T0 + 4 * H, 75), T0 + 60 * M)                     # nowy plan chce wyraźnie więcej → ładuje dalej
    assert h.v["number.eh"] == 14


def test_full_battery_keeps_the_window():
    h, s = dom(soc=99)
    snap = blok(T0, T0 + 4 * H, 100)
    krok(h, s, snap, T0)
    h.pct, n = 100, len(h.calls)
    for k in range(1, 100):
        krok(h, s, snap, T0 + k * M)
    assert len(h.calls) == n


def test_trial_writes_nothing():
    h, s = dom("proba")
    assert krok(h, s, blok(T0, T0 + 4 * H, 90), T0)["stan"] == "proba"
    assert not h.calls and sum(1 for x in s.trial_copy() if x.get("dry")) == 1


def test_missing_reading_and_refused_writes():
    h, s = dom()
    snap = blok(T0, T0 + 8 * H, 90)
    st = h.states
    h.states = lambda: {**st(), "number.sh": {"state": "unavailable", "attributes": {}}}
    assert krok(h, s, snap, T0)["stan"] == "brak_odczytu" and not h.calls
    h.states, h.stay = st, {"number.sh", "number.eh"}
    for k in range(1, 60):
        krok(h, s, snap, T0 + k * M)
    assert len({t for t, *_ in h.calls}) == SW.FAILS_PAUSE                   # dwa razy nie przyjął → przerwa do jutra


def test_working_mode_without_timed_charging():
    h, s = dom()
    cfg = config(tariff=COSY, cheap_window=(time(4), time(7)), inverter_brand="solis_modbus")
    cfg.entities.inverter = {**INV, "tryby": "sensor.mode"}
    h.now = T0.replace(tzinfo=__import__("datetime").timezone.utc)
    st = {**h.states(), "sensor.mode": {"state": "Self-Use - No Timed Charge/Discharge", "attributes": {}}}
    r = SW.step(h, s, cfg, [], st, blok(T0, T0 + 4 * H, 90), T0)
    cfg.entities.inverter = INV
    assert r["problem"] and not h.calls


def test_solax_modbus_presses_the_button(monkeypatch):
    h, s = dom()
    reg = {INV[r]: {"platforma": "solax_modbus", "uid": f"u_{r}", "urzadzenie": "d"} for r in OK.ROLE}
    monkeypatch.setattr(SW, "registry", lambda c: reg)
    assert krok(h, s, blok(T0, T0 + 4 * H, 90), T0)["problem"] and not h.calls      # bez przycisku nic nie wysyłamy
    reg |= {"button.b": {"platforma": "solax_modbus", "uid": "x_update_charge_discharge_times", "urzadzenie": "d"}}
    got = []
    h.inverter_call = lambda dom, svc, data, confirmed=False: got.append((dom, data["entity_id"]))
    assert krok(h, s, blok(T0, T0 + 4 * H, 90), T0 + M)["stan"] == "zapis"
    assert got[-1] == ("button", "button.b") and got.count(("button", "button.b")) == 1


def test_moving_minutes_is_not_a_loop_but_the_same_window_back_and_forth_is():
    s = Store(None)

    def wpis(k, okno):
        s.add_write({"id": str(k), "czas": (T0 + k * H).strftime("%Y-%m-%dT%H:%M:%S"), "zrodlo": "auto", "sterownik": OK.NAZWA, "okno": okno, "wynik": "ok",
                     "zmiany": [{"rola": "ladowanie_start_minuta", "encja": "number.sm", "ustaw": 30 * (k % 2), "stan": "potwierdzone"}]})
    for k in range(8):
        wpis(k, f"{k:02d}:{30 * (k % 2):02d}–{k + 1:02d}:00")
    assert AP.loop_detected(s, T0 + 8 * H) is None
    for k in range(8, 14):
        wpis(k, ["01:00–02:00", "03:00–04:00"][k % 2])
    assert AP.loop_detected(s, T0 + 14 * H)


def test_battery_is_held_only_inside_the_written_window():
    h, _ = dom(window=(13, 0, 15, 0))
    h.now = T0.replace(tzinfo=__import__("datetime").timezone.utc)
    at = lambda g, snap: OK.bateria_stoi(CFG, snap, h.states(), T0.replace(hour=g))      # noqa: E731
    assert at(14, {"okna_toczone": True}) and not at(5, {"okna_toczone": True})
    assert at(5, {}) and not at(14, {})
    assert OK.koniec(CFG, {"okna_toczone": True}, h.states(), T0.replace(hour=14)) == T0.replace(hour=15)


def test_plan_never_trickles_through_dear_half_hours():
    """Falownik ładuje pełną mocą: ładowanie słabsze niż pełne może być tylko ostatnią półgodziną ładowania."""
    from domplan.model import BatterySpec, BatteryState, SiteSpec, Slot
    from domplan.planner import plan
    site, t = SiteSpec(battery=BatterySpec(capacity_kwh=10)), agile()
    sl = [Slot(T0 + i * H, 0.0, 0.4, t.import_at(T0 + i * H), 10.0) for i in range(96)]
    p = plan(site, sl, 2.0, OK.plan_cfg())
    gains = [x.soc_end_kwh - x.soc_start_kwh for x in p]
    top, C = max(gains), BatteryState.CHARGE
    assert sum(x.state is C for x in p) >= 4 and not any(x.state is BatteryState.HOLD for x in p)
    for i in range(len(p) - 1):
        if p[i].state is C and p[i + 1].state is C and gains[i + 1] > 0.05:
            assert gains[i] > top - 0.11 or p[i].soc_end_kwh > 9.8, f"{p[i].slot.start} {gains[i]:.2f}"


def test_selling_works_when_the_window_moves():
    """Drogi eksport o godzinie, którą obejmuje okno wpisane w falowniku: sprzedaż i tak trafia do planu."""
    tariff = Tariff(COSY.import_rates, 12.0, half_hourly_export=tuple(((T0.replace(hour=16) + i * H).strftime("%Y-%m-%dT%H:%M"), 60.0) for i in range(4)))
    h, store = Zycie(soc=95.0, window=(16, 0, 18, 0)), Store(None)
    ctl = {**store.control_copy(), "tryb": "sterowanie", "urzadzenia": {"falownik": True}, "pamiec": {"wybor": "automat", "limit": 20}}
    r = run_once(config(tariff=tariff, cheap_window=(time(4), time(7)), inverter_brand="solis_modbus"), _now(h), h.now, publish=False, archive={}, car={"ev": {}, "control": ctl},
                 sell={"tryb": "sterowanie", "aktywna": True, "min_soc": 30, "trwa": False})
    assert r.okna_toczone and r.sale["zysk_p"] > 50 and any(p.state.value == "export" for p in r.decision.chosen.plan[:12])


def _now(h):
    h.now = T0.replace(tzinfo=__import__("datetime").timezone.utc)
    return h


def _plan(brand, wybor, tryb="sterowanie"):
    h, store = Zycie(soc=30.0, window=(4, 0, 7, 0)), Store(None)
    ctl = {**store.control_copy(), "tryb": tryb, "urzadzenia": {"falownik": True}, "pamiec": {"wybor": wybor, "limit": 0}}
    return run_once(config(tariff=COSY, cheap_window=(time(4), time(7)), inverter_brand=brand), _now(h), h.now, publish=False, archive={},
                    car={"ev": {}, "control": ctl})


def _ladowania(r):
    p, C = [x.state.value for x in r.decision.chosen.plan[:48]], "charge"
    return sum(a == C and b != C for a, b in zip(p, p[1:] + [""]))


def test_brands_with_their_own_driver_plan_every_cheap_period():
    """Deye i podobne: plan ma te same zasady co przy przestawianym oknie, bo taki falownik też ładuje tylko w godzinach z planu."""
    deye, solis = _plan("deye_solarman", "automat"), _plan("solis_modbus", "automat")
    assert deye.za_planem and not deye.okna_toczone and solis.za_planem and solis.okna_toczone
    assert _plan("givenergy_givtcp", "automat").stanie and deye.czesto and deye.decision.chosen.key == "plan_robust" and not solis.stanie
    assert _ladowania(deye) >= 2 and _ladowania(solis) >= 2
    assert not any(p.state.value == "hold" for p in deye.decision.chosen.plan)      # tego sterownik nie wykona, więc plan na to nie liczy
    # bez sterowania i przy ochronie pamięci nic się nie zmienia
    assert not _plan("deye_solarman", "automat", "wyl").za_planem and not _plan("deye_solarman", "chron").za_planem and not _plan("solis_modbus", "chron").za_planem
