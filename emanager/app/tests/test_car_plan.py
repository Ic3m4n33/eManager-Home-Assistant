"""Auto w planie: ile, na kiedy, w których godzinach i za ile; tryby Komfort / Inteligentny / Ręczny; próg baterii."""
from datetime import datetime, time, timedelta
from types import SimpleNamespace as NS

import pytest

from domplan.ha import apply as AY
from domplan.ha import autoplan as AP
from domplan.ha import eddi as ED
from domplan.ha import ev as EV
from domplan.ha import rozdzielacz as RZ
from domplan.ha import tryby as TR
from domplan.ha.store import Store

D0 = datetime(2026, 6, 10, 18, 0)
LIM, ST, W, SOC = "number.car", "sensor.st", "sensor.w", "sensor.carsoc"
CFG = NS(entities=NS(soc="sensor.soc", inverter={"max_prad_rozladowania": "number.dis"}, oil_litres=None), cheap_window=(time(1), time(8)), main_fuse_a=60, battery_min_pct=20)


def rows(price=None, start=D0, n=60, **per):
    out = []
    for i in range(n):
        t = start + i * AP.HALF
        cheap = 1 <= t.hour < 8
        r = {"t": t.strftime("%Y-%m-%dT%H:%M"), "cena": 15.0 if cheap else 30.0, "cena_eks": 5.0, "tanie": cheap, "import": 0.2, "eksport": 0.0, "stan": "normal", "bateria": 60}
        r.update({k: f(t) for k, f in per.items()})
        if price:
            r["cena"] = price(t)
        out.append(r)
    return out


def car(**p):
    return {"id": "a", "kategoria": "ev", "marka": "zaptec", "encje": {"limit_pradu": LIM, "stan": ST, "moc": W, "bateria_auta": SOC}, "parametry": p}


def st(soc=50, status="charging", amp=0, w=0):
    return {LIM: {"state": str(amp), "attributes": {"max": 32}}, ST: {"state": status}, W: {"state": str(w)}, SOC: {"state": str(soc)}, "number.dis": {"state": "62"}}


def ctl(tryb="inteligentny", mode="sterowanie"):
    return {"tryb": mode, "urzadzenia": {"ev": tryb != "reczny", "ciepla_woda": tryb != "reczny"}, "tryby": {"ev": tryb, "ciepla_woda": tryb}}


def plan(r=None, now=D0, soc=50, c=None, ev=None, status="charging", cfg=CFG, **p):
    return AP.policz(car(**p), ev or {}, c or ctl(), st(soc, status), cfg, r or rows(), now)


def test_cheapest_hours_before_departure():
    a = plan(cel_proc=80, pojemnosc_auta_kwh=60, wyjazd="07:00")
    assert a["potrzeba_kwh"] == 20.0 and a["do"] == "2026-06-11T07:00" and a["zabraknie_kwh"] == 0
    assert [(b["od"][11:], b["skad"]) for b in a["godziny"]] == [("01:00", "siec")] and a["godziny"][0]["do"][11:] == "04:00"
    assert abs(a["koszt_p"] - 300) < 1


def test_half_hourly_prices_choose_separate_hours():
    cheap = {(20, 0), (20, 30), (3, 0), (3, 30)}
    r = rows(lambda t: 8.0 if (t.hour, t.minute) in cheap else 15.0 if 1 <= t.hour < 8 else 30.0)
    a = plan(r, cel_kwh=14, wyjazd="07:00", ev={"sesja_kwh": 0}, soc="unknown")
    assert [b["od"][11:] for b in a["godziny"]] == ["20:00", "03:00"]


def test_not_enough_cheap_time_is_said_and_dearer_only_with_consent():
    now = datetime(2026, 6, 10, 23)
    a = plan(rows(start=now), now=now, cel_kwh=40, wyjazd="03:00", soc="unknown")
    b = plan(rows(start=now), now=now, cel_kwh=40, wyjazd="03:00", soc="unknown", drozej=True)
    assert a["zabraknie_kwh"] > 20 and all(x["od"][11:] >= "01:00" and x["od"][:10] == "2026-06-11" for x in a["godziny"])
    assert b["zabraknie_kwh"] < a["zabraknie_kwh"] and b["koszt_p"] > a["koszt_p"]


def test_fuse_leaves_room_for_the_house_and_its_battery():
    a = plan(rows(**{"import": lambda t: 5.0 if t.hour < 4 else 0.2}), cel_kwh=10, wyjazd="08:00", soc="unknown")
    assert a["godziny"][0]["do"][11:] == "04:30"            # do 4:00 tylko 2,4 kW, bo bateria domu ładuje się z sieci
    full = plan(rows(**{"import": lambda t: 7.0}), cel_kwh=10, wyjazd="08:00", soc="unknown")
    assert not full["godziny"] and full["zabraknie_kwh"] == 10


def test_never_in_a_sale_and_never_outside_the_window_without_a_way_to_hold_the_battery():
    r = rows(lambda t: 5.0 if t.hour == 20 else 15.0 if 1 <= t.hour < 8 else 30.0, stan=lambda t: "export" if t.hour == 20 else "normal")
    assert plan(r, cel_kwh=5, wyjazd="08:00", soc="unknown")["godziny"][0]["od"][11:] == "01:00"
    r = rows(lambda t: 5.0 if t.hour == 20 else 15.0 if 1 <= t.hour < 8 else 30.0)
    no = NS(**{**CFG.__dict__, "entities": NS(soc="sensor.soc", inverter={})})
    assert plan(r, cel_kwh=5, wyjazd="08:00", soc="unknown")["godziny"][0]["od"][11:] == "20:00"
    assert plan(r, cel_kwh=5, wyjazd="08:00", soc="unknown", cfg=no)["godziny"][0]["od"][11:] == "01:00"


def test_sun_counts_only_when_the_night_can_make_up_for_clouds():
    now = datetime(2026, 6, 10, 9)
    r = rows(start=now, eksport=lambda t: 2.0 if 11 <= t.hour < 15 else 0.0)
    a = plan(r, now=now, cel_kwh=20, wyjazd="07:00", slonce=True, soc="unknown")
    b = plan(r, now=now, cel_kwh=20, wyjazd="17:00", slonce=True, soc="unknown")
    assert {x["skad"] for x in a["godziny"]} == {"slonce", "siec"} and a["koszt_p"] < 20 * 15
    assert not any(x["skad"] == "slonce" for x in b["godziny"]) and b["zabraknie_kwh"] == 20


def test_minimum_from_the_grid_and_the_rest_only_from_sun_or_really_cheap_power():
    p = dict(cel_proc=80, min_proc=40, pojemnosc_auta_kwh=60, wyjazd="07:00")
    assert plan(soc=30, **p)["potrzeba_kwh"] == 6.7 and not plan(soc=50, **p)["godziny"]
    r = rows(lambda t: 2.0 if t.hour == 3 else 15.0 if 1 <= t.hour < 8 else 30.0)
    a = plan(r, soc=50, **p)
    assert [(b["od"][11:], b["skad"]) for b in a["godziny"]] == [("03:00", "okazja")]


def test_comfort_starts_at_once_and_manual_plans_nothing():
    a = plan(c=ctl("komfort"), cel_proc=80, min_proc=40, pojemnosc_auta_kwh=60, wyjazd="07:00")
    assert a["godziny"][0]["od"][11:] == "18:00" and a["potrzeba_kwh"] == 20.0
    assert plan(c=ctl("reczny"), cel_kwh=5) is None and plan(status="available", cel_kwh=5) is None
    assert plan(cel_proc=80) is None                       # bez pojemności auta nie zgadujemy


def test_cost_joins_today_and_tomorrow_only_when_it_will_really_happen():
    k = {"reszta_p": 100.0, "koniec_dnia_p": 200.0, "jutro_p": 300.0}
    a = plan(cel_kwh=20, wyjazd="07:00", soc="unknown")
    assert AP.dolicz(k, a, D0.date()) == {"reszta_p": 100.0, "koniec_dnia_p": 200.0, "jutro_p": 600.0}
    assert AP.dolicz(k, plan(c=ctl(mode="proba"), cel_kwh=20, soc="unknown"), D0.date()) == k


# ---------- ładowarka słucha planu ----------
class Client:
    def __init__(self):
        self.v = {LIM: 0.0, "number.dis": 62.0}

    def set_number(self, e, v, confirmed=False):
        self.v[e] = float(v)

    def state(self, e):
        return {"state": str(self.v[e])}


def drive(p, r, tryb="inteligentny", start=D0, hours=16, soc=50.0, full=100.0, cfg=CFG, sale=lambda t: False, btn=None, pv=0):
    """Co minutę prawdziwy ev.step, co pół godziny nowy plan; auto 60 kWh ładuje się tyle, ile pozwala limit."""
    s, c, log = Store(None), Client(), []
    s.control_copy = lambda: ctl(tryb)
    for m in range(int(hours * 60)):
        now = start + timedelta(minutes=m)
        amp = c.v[LIM]
        w = amp * 230 if amp >= 6 and soc < full else 0.0
        x = st(round(soc, 2), "charging", amp, w)
        x["number.dis"] = {"state": str(c.v["number.dis"])}
        if m % 30 == 0:
            s.latest = {"czas": now.strftime("%Y-%m-%dT%H:%M"), "plan": r,
                        "auto_plan": AP.policz(car(**p), s.ev_copy(), s.control_copy(), x, cfg, [q for q in r if q["t"] >= now.strftime("%Y-%m-%dT%H:%M")], now)}
        if btn == m:
            EV.charge_now(s, True, now)
        out = EV.step(c, s, cfg, [car(**p)], x, {"pv": pv, "dom": 400 + w, "siec": 400 + w - pv, "bateria": 0, "siec_znana": True, "bateria_znana": True, "urzadzenia": [{"id": "a", "w": w}]}, now, selling=sale(now))
        soc += w / 60000 / 60 * 100 * AP.EFF
        log.append((now, w, c.v["number.dis"], out["stan"]))
    return soc, log, c, s


def test_the_charger_does_what_the_plan_shows():
    soc, log, c, _ = drive(dict(cel_proc=80, pojemnosc_auta_kwh=60, wyjazd="07:00"), rows())
    on = [t for t, w, *_ in log if w]
    assert 79.5 <= soc <= 81 and on[0].strftime("%H:%M") == "01:01" and on[-1].hour < 5
    assert c.v == {LIM: 0.0, "number.dis": 62.0}


def test_cheap_hours_in_the_evening_hold_the_house_battery():
    r = rows(lambda t: 5.0 if 20 <= t.hour < 22 else 15.0 if 1 <= t.hour < 8 else 30.0)
    soc, log, c, _ = drive(dict(cel_proc=70, pojemnosc_auta_kwh=60, wyjazd="07:00"), r)
    assert soc >= 69.5 and all(20 <= t.hour < 22 for t, w, *_ in log if w)
    assert sum(d != 0 for t, w, d, _ in log if w) <= 1 and c.v["number.dis"] == 62      # najwyżej minuta przełączania


def test_comfort_charges_now_and_gives_the_battery_back_when_the_car_is_full():
    soc, log, c, _ = drive({}, rows(), "komfort", hours=8, full=60.0)
    assert soc >= 60 and log[2][1] > 5000 and all(d == 0 for _, w, d, _ in log if w)
    assert c.v["number.dis"] == 62 and c.v[LIM] == 32         # pełne auto nie trzyma baterii domu


def test_comfort_waits_for_the_sale_and_obeys_the_fuse_target():
    _, log, *_ = drive(dict(cel_proc=55, pojemnosc_auta_kwh=60), rows(), "komfort", hours=5, sale=lambda t: t.hour == 19)
    assert all(w == 0 for t, w, *_ in log if t.hour == 19 and t.minute > 1)


def test_comfort_without_a_way_to_hold_the_battery_waits_unless_asked():
    no = NS(**{**CFG.__dict__, "entities": NS(soc="sensor.soc", inverter={})})
    _, log, *_ = drive({}, rows(), "komfort", hours=3, cfg=no)
    assert not any(w for _, w, *_ in log) and log[-1][3] == "bez_trzymania"
    soc, _, _, s = drive({}, rows(), "komfort", hours=3, cfg=no, btn=30)
    assert soc > 60 and s.ev_copy()["z_baterii"] and s.status()["ev"]["z_baterii"]      # „Ładuj teraz” rusza, a ekran mówi, że część może iść z baterii


def test_comfort_takes_the_spare_sun_when_the_battery_cannot_be_held():
    """Znalezione przez losowe domy: bateria pełna, słońce szło do sieci, a auto stało i czekało na noc."""
    no = NS(**{**CFG.__dict__, "entities": NS(soc="sensor.soc", inverter={})})
    _, log, *_ = drive({}, rows(), "komfort", hours=3, cfg=no, pv=3000)
    on = [w for _, w, *_ in log[5:]]
    assert min(on) >= 1380 and max(on) <= 2600 and log[-1][3] == "slonce"       # tylko słońce: nic z sieci ani z baterii domu


def test_one_price_and_no_way_to_hold_the_battery_charges_once_it_is_empty():
    """Losowy dom 3: jedna cena, baterii nie da się zatrzymać – auto nie dostało nic. Pusta bateria i tak nic nie odda, więc wtedy wolno."""
    no = NS(**{**CFG.__dict__, "entities": NS(soc="sensor.soc", inverter={})})
    r = rows(lambda t: 27.0, tanie=lambda t: False, bateria=lambda t: 20 if t.hour < 8 else 60)
    assert plan(r, cel_proc=80, pojemnosc_auta_kwh=60, wyjazd="07:00")["godziny"][0]["od"][11:] == "00:00"      # da się trzymać, ale po co: ta sama cena, a wieczorem bateria zasila dom
    a = plan(r, cfg=no, cel_proc=80, pojemnosc_auta_kwh=60, wyjazd="07:00")
    assert a["zabraknie_kwh"] == 0 and all(b["od"][11:] < "07:00" for b in a["godziny"])


def test_a_frozen_grid_reading_does_not_hide_the_house_behind_the_car():
    """Losowy dom 114: licznik zaciął się na 2,1 kW sprzed ładowania, auto brało 7,4 kW i razem wyszło ponad bezpiecznik 40 A."""
    f = {"pv": 0, "dom": 2100, "siec": 2100, "bateria": 0, "siec_znana": True}
    assert EV.fuse_headroom_a(CFG, f, 7360, 40, False) == 26                      # dom dalej się liczy
    assert EV.fuse_headroom_a(CFG, {**f, "siec": 9460}, 7360, 40, False) == 26    # sprawny licznik: tyle samo
    assert EV.fuse_headroom_a(CFG, {**f, "pv": 6000, "siec": 1500}, 7360, 40, False) == 36      # część daje słońce: licznik jest w porządku
    k = NS(**{**CFG.__dict__, "charge_w": 5000})                                  # losowy dom 402: odczyt stanął, a bateria zaczęła się ładować
    g = {**f, "dom": 9460, "siec": 9460}
    assert EV.fuse_headroom_a(k, {**g, "zaciety": True, "laduje_plan": True}, 7360, 40, False) == 3 and EV.fuse_headroom_a(k, g, 7360, 40, False) == 26


def test_frozen_or_missing_readings_limit_the_car_at_once():
    """Nie widać, co dom właśnie włączył: auto schodzi na 6 A, a gdy obok największego zużycia tego domu nie ma miejsca nawet na tyle, czeka."""
    f = {"pv": 0, "dom": 7760, "siec": 7760, "bateria": 0, "siec_znana": True}
    assert EV.fuse_headroom_a(CFG, f, 7360, 80, False) == 70
    assert EV.fuse_headroom_a(CFG, {**f, "zaciety": True}, 7360, 80, False) == 6
    assert EV.fuse_headroom_a(CFG, {**f, "zaciety": True, "dom_szczyt_w": 9000}, 7360, 40, False) < 6
    brak = {"siec_znana": False, "dom_znany": False}
    assert EV.fuse_headroom_a(CFG, brak, 7360, 80, True) == 6 and EV.fuse_headroom_a(CFG, {**brak, "dom_szczyt_w": 9000}, 7360, 40, False) < 6


def test_house_peak_comes_from_history():
    from domplan.ha import capacity as CP
    dni = [.2] * 40 + [1.0] * 6 + [2.0, 2.0]
    assert CP.szczyt_domu(dni * 10 + [40.0]) == 5000 and CP.szczyt_domu(dni) is None        # jeden bzdurny odczyt się nie liczy; za krótka historia


def test_battery_wear_is_always_counted():
    from domplan.ha import capacity as CP
    from domplan.ha import rozdzielacz as RZ
    c = lambda **k: NS(**{"battery_kwh": 10, "battery_min_pct": 20, "battery_price_gbp": None, "battery_cycles": None, "currency": "GBP", **k})      # noqa: E731
    assert CP.wear_p_per_kwh(c()) == 1.0 and CP.zuzycie_szacowane(c()) and CP.wear_p_per_kwh(c(currency="PLN")) == 5.0
    assert CP.wear_p_per_kwh(c(battery_price_gbp=0)) == 0 and not CP.zuzycie_szacowane(c(battery_price_gbp=0))
    own = c(battery_price_gbp=1920, battery_cycles=6000)
    assert CP.wear_p_per_kwh(own) == 2.0 and not CP.zuzycie_szacowane(own)
    r = [{"t": f"2026-12-30T{i // 2:02d}:{i % 2 * 30:02d}", "cena": 30.0, "cena_eks": 5.0, "tanie": False, "stan": "normal", "bateria": max(10, 60 - 4 * i), "eksport": 0} for i in range(40)]
    bez, z = (RZ.wartosci(r, 10, None, False, w)["bateria"][0] for w in (0, 1))
    assert round(bez - z, 6) == 2.0                                                # włożyć i wyjąć


def test_window_writes_do_not_use_up_the_battery_hold():
    """Losowy dom 16: ceny co dwie godziny, okno falownika przestawiane cały dzień, więc na zatrzymanie baterii przy aucie brakło limitu."""
    s, c = Store(None), Client()
    s.latest = {"okna_toczone": True}
    s.add_write({"czas": D0.isoformat(), "zrodlo": "auto", "urzadzenie": "falownik", "zmiany": [{"rola": "ladowanie_start_godzina", "stan": "potwierdzone"}] * 20})
    EV._hold(c, s, CFG, {}, D0, None)
    assert c.v["number.dis"] == 0 and s.ev_copy()["trzyma"]


def test_manual_never_touches_the_charger():
    s, c = Store(None), Client()
    s.control_copy = lambda: ctl("reczny")
    assert EV.step(c, s, CFG, [car(cel_kwh=9)], st(), {"siec": 0}, D0) is None and c.v[LIM] == 0


def test_amount_per_connection_counts_and_starts_again_after_unplugging():
    s = Store(None)
    e = {}
    for m in range(61):
        e.update(AP.sesja(e, {}, {}, 7200.0, "charging", D0 + timedelta(minutes=m)))
    assert abs(e["sesja_kwh"] - 7.2) < .01
    assert AP.brakuje_kwh({"encje": {"moc": W}, "parametry": {"cel_kwh": 10}}, e, {}) == pytest.approx(2.8)
    e.update(AP.sesja(e, {}, {}, 0, "unavailable", D0 + timedelta(minutes=70)))
    assert e["sesja_kwh"] > 7                              # chwilowy brak odczytu to nie odłączenie
    assert AP.sesja(e, {}, {}, 0, "available", D0)["sesja_kwh"] == 0
    del s


# ---------- próg baterii ----------
@pytest.mark.parametrize("soc, przed, want", [(70, False, ["bateria", "auto", "woda", "siec"]), (80, False, ["auto", "bateria", "woda", "siec"]), (78, True, ["auto", "bateria", "woda", "siec"]), (76, True, ["bateria", "auto", "woda", "siec"])])
def test_battery_level_before_the_car(soc, przed, want):
    assert RZ.z_progiem(["bateria", "auto", "woda", "siec"], 80, soc, przed)[0] == want


def test_no_level_keeps_the_calculated_order_and_settings_survive_a_restart(tmp_path):
    assert RZ.z_progiem(["auto", "bateria", "siec"], None, 50, False)[0] == ["auto", "bateria", "siec"]
    s = Store(str(tmp_path))
    s.set_control({**s.control_copy(), "urzadzenia": {"falownik": True, "ev": True, "ciepla_woda": True}, "tryby": {"ev": "komfort", "ciepla_woda": "inteligentny"},
                   "nadwyzka": {"tryb": "sterowanie", "kolejnosc": "auto", "prog_baterii": 80}})
    c = Store(str(tmp_path)).control_copy()
    assert TR.tryb(c, "ev") == "komfort" and c["nadwyzka"] == {"tryb": "sterowanie", "kolejnosc": "auto", "prog_baterii": 80}


# ---------- woda: Komfort ----------
def water(tryb, temp0, hours=10, start=datetime(2026, 6, 10, 23), brand="eddi", rise=0.16, sensor=True, soc="60"):
    s, calls, v, temp, until = Store(None), [], {"m": "Stopped"}, temp0, None
    s.control_copy = lambda: ctl(tryb)
    cl = NS(set_select=lambda e, o, confirmed=False: v.update(m=o), boost_eddi=lambda e, n, confirmed=False: calls.append((now, n)))
    E = {"tryb_pracy": "select.eddi_operating_mode", **({"temperatura": "sensor.t"} if sensor else {})}
    d = {"id": "e", "kategoria": "ciepla_woda", "marka": brand, "encje": E, "parametry": {}}
    for m in range(hours * 60):
        now = start + timedelta(minutes=m)
        n = len(calls)
        heat = 3000.0 if until and now < until else 0.0
        temp += rise if heat else -0.005
        ED.step(cl, s, CFG, [d], {E["tryb_pracy"]: {"state": v["m"], "attributes": {"options": ["Stopped", "Normal"]}}, "sensor.t": {"state": str(temp)}, "sensor.soc": {"state": soc}},
                {}, now, flow={"pv": 0, "dom": 300 + heat, "siec": 300 + heat, "bateria": 0, "siec_znana": True, "bateria_znana": True, "urzadzenia": [{"id": "e", "kategoria": "ciepla_woda", "w": heat}]})
        if len(calls) > n:
            until = now + timedelta(minutes=calls[-1][1])
    return temp, calls, v["m"]


def test_comfort_heats_cold_water_only_in_the_cheap_window():
    temp, calls, mode = water("komfort", 40)
    assert temp >= 49 and calls and all(1 <= t.hour < 8 for t, _ in calls) and len(calls) <= 4 and mode == "Stopped"


def test_warm_water_smart_mode_or_no_sensor_never_boost():
    assert not water("komfort", 55)[1] and not water("inteligentny", 40)[1] and not water("komfort", 40, sensor=False)[1] and not water("reczny", 40)[1]


def test_a_boost_ends_with_the_cheap_window():
    _, calls, _ = water("komfort", 10, rise=0.01)
    t, n = calls[-1]
    assert (t + timedelta(minutes=n)).strftime("%H:%M") <= "08:00"


def test_one_price_all_day_still_charges_the_car():
    """Znalezione przez losowe domy: bez taniego okna żadna godzina nie była „tania”, więc auto w trybie Inteligentnym nie ładowało się wcale."""
    flat = rows(lambda t: 27.0, tanie=lambda t: False)
    a = plan(flat, cel_proc=80, pojemnosc_auta_kwh=60, wyjazd="07:00")
    assert a["zabraknie_kwh"] == 0 and sum(b["kwh"] for b in a["godziny"]) == pytest.approx(20, abs=.2)
    assert AP.jedna_cena({"plan": flat}) and not AP.jedna_cena({"plan": rows()}) and not AP.jedna_cena(None)


def test_holding_the_battery_for_the_car_is_not_a_loop():
    """Losowy dom 602: trzy zatrzymania baterii w jeden wieczór wyłączały Sterowanie, a ładowarka zostawała na pełnym prądzie."""
    s, c, v = Store(), None, {"number.dis": 62.0}
    c = NS(state=lambda e: {"state": str(v[e])}, set_number=lambda e, x, confirmed=False: v.update({e: x}))
    s.set_control(ctl())
    for i in range(3):
        EV._hold(c, s, CFG, s.ev_copy(), D0 + timedelta(minutes=30 * i), None, ponad=20)
        assert v["number.dis"] == 0
        EV._release_hold(c, s, CFG, s.ev_copy(), D0 + timedelta(minutes=30 * i + 15), None)
        assert v["number.dis"] == 62
    assert AY.loop_detected(s, D0 + timedelta(hours=2)) is None


def test_after_control_switches_itself_off_the_charger_keeps_a_safe_current():
    s, v = Store(), {}
    c = NS(state=lambda e: {"state": "62"}, set_number=lambda e, x, confirmed=False: v.update({e: x}))
    s.set_control({**ctl(), "tryb": "doradca", "petla": {"czas": "x"}})
    s.ev_update(stan="komfort", prad=30)
    k = NS(**{**CFG.__dict__, "main_fuse_a": 60, "charge_w": 5000})
    for _ in range(2):
        EV.step(c, s, k, [car()], st(amp=30, w=6900), {"siec": 8000}, D0, None)
    assert v == {LIM: 27.0} and s.ev_copy()["stan"] is None


def test_a_nearly_empty_battery_is_held_once_not_every_minute():
    """Losowy dom 802: bateria 1% nad dnem. Trzymana pokazywała 0 W i wyglądała na pustą, więc eManager puszczał ją i zatrzymywał co minutę."""
    s, v, n = Store(), {"number.dis": 62.0, LIM: 32.0}, []
    c = NS(state=lambda e: {"state": str(v[e])}, set_number=lambda e, x, confirmed=False: (v.update({e: x}), n.append((e, x))))
    s.set_control(ctl("komfort"))
    for i in range(12):
        bat = 0 if v["number.dis"] == 0 else -2400
        x = {**st(amp=v[LIM], w=7360), "sensor.soc": {"state": "21"}, "number.dis": {"state": str(v["number.dis"])}}
        EV.step(c, s, CFG, [car(cel_proc=80, pojemnosc_auta_kwh=60)], x, {"pv": 0, "dom": 8000, "siec": 8000 + bat, "bateria": bat, "siec_znana": True, "bateria_znana": True, "urzadzenia": [{"id": "a", "kategoria": "ev", "w": 7360}]}, D0 + timedelta(minutes=i), None)
    assert [x for e, x in n if e == "number.dis"] == [0]


def test_the_plan_says_when_the_house_battery_is_the_reason():
    """Losowy dom 1011: auto z 19% nie dostało nic, a ekran mówił tylko, że nie ma tanich godzin."""
    no = NS(**{**CFG.__dict__, "entities": NS(soc="sensor.soc", inverter={})})
    r = rows(lambda t: 27.0, tanie=lambda t: False)
    a = plan(r, cfg=no, cel_proc=80, pojemnosc_auta_kwh=60, wyjazd="07:00")
    assert not a["godziny"] and a["brak"] == "bateria"
    assert plan(r, cel_proc=80, pojemnosc_auta_kwh=60, wyjazd="07:00")["brak"] is None
