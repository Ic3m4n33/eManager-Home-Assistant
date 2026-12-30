"""Dwa falowniki: plan widzi jeden dom, a drugi falownik naśladuje główny."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import house
import pytest

from domplan.ha import devices as DV
from domplan.ha import falowniki as FA
from domplan.ha import snapshot as SN
from domplan.ha import sprzedaz as SP
from domplan.ha.live import Runner, run_once
from domplan.ha.store import Store
from house import INV, House, check_screens, config, typical_days

NOW = datetime(2026, 12, 20, 20, 0, tzinfo=timezone.utc)
TWO = {**{r: v.replace("number.", "number.x") for r, v in INV.items() if v.startswith("number.")},
       "bateria_procent": "sensor.soc2", "moc_pv": "sensor.pv2", "moc_baterii": "sensor.bat2"}


def drugi(marka="solis", cap=10.0, **enc):
    return {"id": "f2", "kategoria": "falownik2", "marka": marka, "nazwa": None, "encje": {**TWO, **enc}, "parametry": {"pojemnosc_baterii_kwh": cap, "moc_paneli_kwp": 2}}


def cfg2(d=None, **kw):
    kw = {"battery_kwh": 20.2, **kw}
    return FA.razem(config(inverter_brand="solis", **kw), [d or drugi()])


class Dom2(House):
    """Ten sam dom, a obok drugi falownik: poziom, panele i moc baterii w podanej proporcji do głównego."""
    znak, soc2, kw = 1, 40, False

    def ustaw(self, **pola):
        self.pola = {**{"number.xa": "62.5", "number.xd": "62.5", "number.xsh": "1", "number.xsm": "0", "number.xeh": "8", "number.xem": "0"}, **pola}
        return self

    def states(self):
        st = super().states()
        k = 1000 if self.kw else 1
        for e, v, u in (("sensor.soc2", self.soc2, "%"), ("sensor.pv2", float(st["sensor.pv"]["state"]) / 2 / k, "kW" if self.kw else "W"),
                        ("sensor.bat2", self.znak * float(st["sensor.bat"]["state"]) / 2 / k, "kW" if self.kw else "W")):
            st[e] = {"entity_id": e, "state": str(v), "attributes": {"unit_of_measurement": u}}
        return st | {e: {"entity_id": e, "state": v, "attributes": {"max": 62.5}} for e, v in getattr(self, "pola", {}).items()}

    def history(self, ids, a, b):
        h = super().history([*ids, "sensor.pv", "sensor.bat", "sensor.soc"], a, b)
        k = 1000 if self.kw else 1
        out = {e: h.get(e, []) for e in ids}
        for e, src, f in (("sensor.pv2", "sensor.pv", .5 / k), ("sensor.bat2", "sensor.bat", self.znak * .5 / k), ("sensor.soc2", "sensor.soc", 1)):
            if e in ids:
                out[e] = [(t, float(v) * f) for t, v in h[src]]
        return out


def dom(**k):
    h = Dom2(typical_days(NOW), lambda *_: [2 / 9 if 20 <= i < 29 else 0 for i in range(48)]).ustaw()
    for a, b in k.items():
        setattr(h, a, b)
    h.now, h.out = NOW, {}
    return h


@pytest.mark.parametrize("kw", [False, True])
def test_the_plan_sees_one_home(kw, monkeypatch):
    monkeypatch.setattr(house, "CAP", 30.2)
    h, c = dom(kw=kw), cfg2()
    one = run_once(config(inverter_brand="solis"), dom(), NOW, publish=True)
    r = run_once(c, h, NOW, publish=True)
    s = SN.build(r, c, Store(None), 1.0)
    assert c.battery_kwh == pytest.approx(30.2) and c.pv_kwp == 7
    soc1 = float(h.states()["sensor.soc"]["state"])
    assert r.soc_pct == pytest.approx((soc1 * 20.2 + 40 * 10) / 30.2, abs=.1)
    p1, p2 = one.inverter_view["plan"], r.inverter_view["plan"]
    assert p2["ladowanie_w"] == p1["ladowanie_w"] + 3200 and p2["z_sieci_w"] == p1["z_sieci_w"] + 3200 and p2["wyjscie_ac_w"] == 6000
    assert not [x for x in check_screens(r, s, h.out) if "bateria skacze o 9%" not in x] and not any("suma" in e for e in h.out)      # dwa razy większa moc: 9% w pół godziny jest prawdą


def test_history_and_live_readings_add_up_and_missing_reading_is_not_zero():
    h, c = dom(kw=True), cfg2()
    k = FA.klient(h, c)
    st = k.states()
    assert float(st[c.entities.pv_power]["state"]) == pytest.approx(float(st["sensor.pv"]["state"]) * 1.5)
    a, b = NOW - timedelta(days=2), NOW - timedelta(days=1)
    pv, main = k.history([c.entities.pv_power], a, b)[c.entities.pv_power], h.history(["sensor.pv"], a, b)["sensor.pv"]
    assert max(float(v) for _, v in pv) == pytest.approx(1.5 * max(v for _, v in main), abs=.1)
    h.soc2 = "unavailable"
    assert k.states()[c.entities.soc]["state"] == "unavailable"
    t0 = NOW
    row = lambda *v: [(t0 + timedelta(minutes=i), x) for i, x in enumerate(v)]          # noqa: E731
    parts = [("a", 20.0, True), ("b", 10.0, True)]
    out = FA._sklej(FA.PRE + "poziom", parts, {"a": row("60", "60", "unavailable", "60"), "b": row("30", "30")[1:]}, {})
    assert [v for _, v in out] == ["60.0", "50.0", "unavailable", "50.0"]                # zanim był drugi: sam główny; brak odczytu to nie zero


def test_other_brand_with_opposite_sign_is_recognised(monkeypatch):
    monkeypatch.setattr(FA, "datetime", NS(now=lambda tz: NOW))
    h, c = dom(znak=-1), cfg2(drugi("deye"))
    k = FA.klient(h, c)
    bat = float(k.states()[c.entities.inverter["moc_baterii"]]["state"])
    assert abs(bat) == pytest.approx(1.5 * abs(float(h.states()["sensor.bat"]["state"])), abs=.2) and bat != 0


def test_battery_sum_is_not_shown_when_one_power_is_missing():
    d = drugi()
    d["encje"]["moc_baterii"] = None
    assert "moc_baterii" not in cfg2(d).entities.inverter


def test_solar_only_second_inverter():
    d = {**drugi(), "encje": {"moc_pv": "sensor.pv2"}, "parametry": {"moc_paneli_kwp": 3}}
    c = cfg2(d)
    assert c.battery_kwh == 20.2 and c.entities.soc == "sensor.soc" and c.pv_kwp == 8 and c.entities.pv_power.startswith(FA.PRE)
    h = dom()
    r = run_once(c, h, NOW, publish=True)
    assert r.inverter_view["plan"]["ladowanie_w"] == 3800 and r.inverter_view["plan"]["ladowanie_zrodlo"] == "zmierzone" and not check_screens(r, SN.build(r, c, Store(None), 1.0), h.out)


class Fal:
    """Pola obu falowników; zapis zmienia pole od razu, chyba że falownik odmawia."""

    def __init__(self, odmawia=False, **v):
        self.v = {"number.a": 62.5, "number.d": 62.5, "number.sh": 1.0, "number.sm": 0.0, "number.eh": 8.0, "number.em": 0.0,
                  "number.xa": 50.0, "number.xd": 40.0, "number.xsh": 1.0, "number.xsm": 0.0, "number.xeh": 8.0, "number.xem": 0.0, **v}
        self.log, self.odmawia = [], odmawia

    def states(self):
        return {e: {"state": "unavailable" if v is None else str(v), "attributes": {"max": 62.5}} for e, v in self.v.items()}

    def state(self, e):
        return self.states()[e]

    def registry(self):
        return {}

    def set_number(self, e, v, confirmed=False):
        assert confirmed
        self.log.append((e, v))
        if self.odmawia:
            raise RuntimeError("nie")
        self.v[e] = float(v)


def sklep(tryb="sterowanie", on=True):
    s = Store(None)
    s.control_copy = lambda: {"tryb": tryb, "urzadzenia": {"falownik": on}}
    return s


def test_second_follows_the_main_one_and_keeps_its_own_currents():
    f, s, c = Fal(), sklep(), cfg2()
    t = datetime(2026, 12, 20, 1, 0)
    assert FA.krok(f, s, c, t) == []                                    # tyle samo: żadnego zapisu, choć prądy są inne
    f.v.update({"number.eh": 5.0, "number.em": 30.0, "number.d": 0.0})
    FA.krok(f, s, c, t + timedelta(minutes=1))
    assert dict(f.log) == {"number.xeh": 5.0, "number.xem": 30.0, "number.xd": 0.0}
    for k in range(2, 5):
        FA.krok(f, s, c, t + timedelta(minutes=k))
    assert len(f.log) == 3 and all(r["stan"] == "potwierdzone" for w in s.writes_copy() for r in w["zmiany"])
    f.v["number.d"] = 62.5
    FA.krok(f, s, c, t + timedelta(minutes=6))
    assert f.v["number.xd"] == 40.0                                       # wraca JEGO prąd, nie prąd głównego
    from domplan.ha.apply import writes_today
    assert writes_today(s, "2026-12-20") == 0                             # zapisy drugiego nie zużywają limitu głównego


@pytest.mark.parametrize("tryb,on", [("doradca", True), ("proba", True), ("sterowanie", False)])
def test_nothing_is_written_without_control(tryb, on):
    f = Fal(**{"number.eh": 5.0})
    assert FA.krok(f, sklep(tryb, on), cfg2(), datetime(2026, 12, 20, 1)) == [] and not f.log


def test_no_write_without_a_reading_nor_to_another_brand():
    t = datetime(2026, 12, 20, 1)
    f = Fal(**{"number.eh": 5.0, "number.xsm": None})
    FA.krok(f, sklep(), cfg2(), t)
    f2 = Fal(**{"number.eh": 5.0, "number.sm": None})
    FA.krok(f2, sklep(), cfg2(), t)
    f3 = Fal(**{"number.eh": 5.0})
    FA.krok(f3, sklep(), cfg2(drugi("deye")), t)
    assert not f.log and not f2.log and not f3.log


def test_refusing_inverter_is_left_alone_after_three_tries_and_the_user_knows():
    f, s, msg = Fal(odmawia=True, **{"number.eh": 5.0}), sklep(), []
    for k in range(120):
        FA.krok(f, s, cfg2(), datetime(2026, 12, 20, 9) + timedelta(minutes=k), lambda *a: msg.append(a))
    assert len(f.log) == 3 and msg


def test_no_selling_with_two_batteries():
    _, why, _ = SP.settings(cfg2(), [], {}, {}, NOW, NOW, NOW, 50)
    assert "dwóch" in why["pl"]


def test_main_card_shows_its_own_readings():
    c = cfg2()
    d = DV.all_devices(c, {"rdzen": {"falownik": {"marka": "solis"}}, "dodatkowe": [drugi()]})
    g = d[0]
    assert g["encje"]["bateria_procent"] == "sensor.soc" and g["parametry"]["pojemnosc_baterii_kwh"] == 20.2 and g["razem"]["moc_pv"].startswith(FA.PRE)
    assert not any(e["id"].startswith(FA.PRE) for e in DV.entity_list(FA.klient(dom(), c).states()))
    assert DV.involvement(d[-1], {"tryb": "sterowanie", "urzadzenia": {"falownik": True}}) == "steruje"
    assert DV.involvement({**d[-1], "marka": "deye", "jak_glowny": False}, {"tryb": "sterowanie", "urzadzenia": {"falownik": True}}) == "plan"


def test_form_needs_capacity_for_a_battery():
    with pytest.raises(DV.DeviceError):
        DV.validate({**drugi(), "parametry": {}}, None)
    ov, plan = DV.save_device({}, {**drugi(), "id": None}, None)
    assert plan and DV.apply_overrides(config(inverter_brand="solis"), ov).battery_kwh == pytest.approx(30.2)


def test_whole_minute_loop_with_two_inverters():
    h, s = dom(), Store(None)
    ov = {"dodatkowe": [drugi()]}
    s.devices_copy = lambda: ov
    r = Runner(cfg2(), h, store=s, publish=False, every_min=30, log=lambda *_: None)
    lines = []
    r._log = lines.append
    r.watch_once(NS(step=lambda *a, **k: None), datetime(2026, 12, 20, 20))
    assert not [x for x in lines if "błąd" in str(x) or "error" in str(x)], lines


def _reg(n, dev, entry, **k):
    """Falownik Solis z integracji solis_modbus, nazwy encji po polsku i nic niemówiące."""
    out = []
    for i, (key, unit, dom) in enumerate((("total_dc_output", "W", "sensor"), ("battery_soc", "%", "sensor"),
                                          ("battery_power", "W", "sensor"))):
        out.append({"id": f"{dom}.czujnik_{n}_{i}", "nazwa": f"czujnik {i}", "stan": "5", "jednostka": unit, "domena": dom, "klasa": "battery" if unit == "%" else "power",
                    "platforma": "solis_modbus", "klucz": key, "uid": f"{n}_{key}", "urzadzenie": dev, "wpis": entry, "nazwa_urz": f"Falownik {n}", "producent": "Solis", "model": "S6"})
    return out


def test_second_inverter_is_found_and_the_main_one_is_never_offered_again(monkeypatch):
    es = _reg(1, "d1", "e1") + _reg(2, "d2", "e2")
    monkeypatch.setattr("domplan.ha.drivers.REG", {e["id"]: e for e in es + _reg(3, "d3", "e3")})
    main = {"id": "falownik", "kategoria": "falownik", "rdzen": True, "marka": "solis_modbus", "encje": {"moc_pv": "sensor.czujnik_1_0", "bateria_procent": "sensor.czujnik_1_1"}}
    r = DV.detect("falownik2", "solis_modbus", es, {"sensor.czujnik_1_0", "sensor.czujnik_1_1"})
    assert r["stan"] == "ok" and r["encje"]["moc_pv"] == "sensor.czujnik_2_0" and r["encje"]["bateria_procent"] == "sensor.czujnik_2_1" and not r["encje"]["dom_drugi"]
    p = [x for x in DV.suggest(es, [main]) if x["kategoria"] == "falownik2"]
    assert len(p) == 1 and p[0]["encje"]["moc_pv"] == "sensor.czujnik_2_0"
    assert DV.detect("falownik2", "solis_modbus", es[:3], {"sensor.czujnik_1_0", "sensor.czujnik_1_1"})["stan"] == "zajety"
    assert not [x for x in DV.suggest(es[:3], [main]) if x["kategoria"] == "falownik2"]
    three = es + _reg(3, "d3", "e3")
    r = DV.detect("falownik2", "solis_modbus", three, {"sensor.czujnik_1_0", "sensor.czujnik_1_1"})
    assert r["stan"] == "wybierz" and len(r["falowniki"]) == 2
