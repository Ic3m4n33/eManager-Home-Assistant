"""Cały dom (test_whole_house.py) z falownikami z marki.py: ładowanie z sieci także po południu, zaraz po nim sprzedaż,
a obok słońce, auto, grzałka, pompa, zerwane połączenie i restart. Bateria robi tylko to, co każą jej ustawienia tego falownika."""
import pytest
from test_battery_export import BRANDS
from test_more_inverters import INW, ZAD, ZOSTAJE
from test_more_inverters import Dom as Falownik
from test_whole_house import DAY, SEL, Dom, M, check

from domplan.ha import marki as MK
from domplan.ha import sterowniki as SW

SPRZ = {"lux": "luxpower", "eg4": "eg4", "sph": "growatt_modbus", "mod": "growatt_mod", "victron": "victron_gx", "fronius": "fronius", "froniusmb": "fronius_modbus", "alpha": "alphaess_modbus",
        "anker": "anker_x1", "epcube": "ep_cube", "hanchu": "hanchu"}       # Tesla i Enphase nie sprzedają


class Fal(Falownik):
    """Falownik z ładowaniem (test_more_inverters) i sprzedażą (test_battery_export) naraz."""

    def __init__(self, mp, typ):
        super().__init__(mp, typ)
        self.sprz, keys = [], {k: e for e, (k, *_) in INW[typ][1].items()}
        for e, k, v, *a in BRANDS[SPRZ[typ]][0] if typ in SPRZ else []:
            dom = e.split(".")[0]
            if keys.get(k, "").split(".")[0] != dom and not (typ == "anker" and k == "battery_setpoint"):
                e2 = f"{dom}.s_{e.split('.')[1]}"
                self.st[e2], self.first[e2] = {"state": v, "attributes": dict(a[0]) if a else {}}, v
                self.es.append({"id": e2, "domena": dom, "klucz": k, "uid": "x_" + k, "urzadzenie": "d", "platforma": ""})
        if typ == "fronius":
            self.st["switch.c"]["state"] = "off"
        self.export, self.s = None, lambda k, *d: self.v(SW.find(self.es, k, d)["id"])

    def inverter_call(self, dom, srv, data, confirmed=False, timeout=None):
        if srv in ("force_export", "force_export_stop") or srv == "fast_charge" and abs(data["act"]) == 3:
            self.sent.append((self.now, srv, data))
            on = srv == "force_export" or data.get("act") == 3
            self.export = self.now + (data["duration_minutes"] * M if dom == "ep_cube" else data["duration"] / 60 * M) if on else None
            return self.fizyka()
        super().inverter_call(dom, srv, data, confirmed, timeout)
        if self.typ == "alpha" and str(data.get("entity_id")).startswith("switch.s_"):
            self.export = self.now + float(self.s("force_discharging_duration")) * M if self.s("force_discharging") == "on" else None

    def fizyka(self):
        super().fizyka()
        if not hasattr(self, "export"):
            return
        if self.export and self.now >= self.export:
            self.export = None
            if self.typ == "alpha":
                self.st["switch.s_f"]["state"] = "off"
        if self.typ == "froniusmb":
            on = self.v("select.m") == "Discharge to Grid"
            e = self.st["number.s_dp"]
            e["state"] = ("0" if e["state"] == "unavailable" else e["state"]) if on else "unavailable"
        if self.typ == "epcube":
            self.st["sensor.m"]["state"] = "force_export" if self.export else self.v("select.m")
        if self.typ == "hanchu" and self.export:
            self.st["sensor.f"]["state"] = "fast_discharging"

    def sprzedaje(self):
        s, t = self.s, self.typ
        x = self.now.hour * 60 + self.now.minute
        okno = lambda a, b: SW._mins(s(a, "time")) <= x < SW._mins(s(b, "time"))      # noqa: E731
        if t in ("lux", "eg4"):
            n = "" if t == "lux" else "_1"
            return s("forced_discharge" if t == "lux" else "forced_dischg_en", "switch") == "on" and okno("forced_discharge_start_time" + n, "forced_discharge_end_time" + n) and self.soc > float(s("forced_discharge_soc_limit"))
        if t == "sph":
            return s("grid_first_time_period_7_enable") == "Enabled" and okno("grid_first_time_period_7_start", "grid_first_time_period_7_end") and self.soc > float(s("discharge_stopped_soc"))
        if t == "mod":
            return s("mod_tou_9_enable") == "Enabled" and s("mod_tou_9_priority") == "Grid Priority" and okno("mod_tou_9_start", "mod_tou_9_end")
        if t == "victron":
            return float(s("system_ac_power_set_point")) < 0 and self.soc > float(s("system_ess_min_soc_limit"))
        if t == "fronius":
            return self.v("switch.c") == "on" and float(self.v("number.c")) < 0 and self.soc > float(s("battery_minimum_reserve"))
        if t == "froniusmb":
            return self.v("select.m") == "Discharge to Grid" and float(self.v("number.s_dp") if self.v("number.s_dp") != "unavailable" else 0) > 0
        if t == "anker":
            return self.v("switch.m") == "on" and float(self.v("number.w")) > 0
        return bool(self.export) if t in ("alpha", "epcube", "hanchu") else False


class Inny(Dom):
    def __init__(self, mp, seed, typ, **k):
        self.f = Fal(mp, typ)
        super().__init__(mp, seed, **k)
        mp.setattr(SW, "inverter_entities", lambda *a: self.f.es)
        self.cfg.inverter_brand, self.cfg.charge_w = INW[typ][0], 3000
        self.cfg.entities.inverter = {"moc_sieci_falownik": "sensor.grid"}        # tych marek nie da się wstrzymać prądem rozładowania
        self.press = None
        self.po_poludniu = self.R.random() < .7
        if self.po_poludniu:
            self.block = ("15:00", "17:00", 50) if self.R.random() < .7 else self.block
        self.sprzedawal = self.ladowal = 0
        self.boot()

    def cheap(self, h):
        return 1 <= h % 24 < 8 or self.po_poludniu and 13 <= h % 24 < 15

    def sync(self):
        self.f.now, self.f.soc = self.now, self.soc
        self.f.fizyka()

    def sell_on(self):
        self.sync()
        return self.soc > 10 and self.f.sprzedaje()

    def full(self):
        self.sync()
        h, lad, sell = self.hour(), self.f.laduje(), self.sell_on()
        assert not (lad and sell), "falownik ma naraz ładować z sieci i sprzedawać"
        pv, base = self.sun(h), 400 + self.hp_w() + 2500 * (int(h * 60) in self.spikes)
        amp = float(self.v["number.car"])
        car = amp * 230 if self.car and amp >= 6 and (self.car_soc or 0) < 100 else 0.0
        self.car2, left, cap = 0.0, pv - base - car, 3000 - min(pv, 2900)
        trzyma = self.f.trzyma()
        bat = (3000 if self.soc < 100 else 0) if lad else -cap if sell else (min(left, 3000) if self.soc < 100 else 0) if left >= 0 else 0 if trzyma else -min(-left, cap) if self.soc > 10 else 0
        spare = left - bat
        water = min(3000, max(0.0, spare)) if self.v[SEL] == "Normal" and self.tank < self.tank_max else 0.0
        if self.boost and self.now < self.boost and self.tank < self.tank_max:
            water = 3000.0
        self.ladowal, self.sprzedawal = self.ladowal + lad, self.sprzedawal + sell
        return base + car + water, car, bat, base + car + water + bat - pv, pv, water

    def states(self):
        out = super().states()
        self.sync()
        return out | {e: {"entity_id": e, "state": "unavailable" if self.dead else s["state"], "attributes": s["attributes"]} for e, s in self.f.st.items()}

    def inverter_call(self, dom, srv, data, confirmed=False, timeout=None):
        assert not self.dead
        self.sync()
        self.log.append((self.now, data.get("entity_id", srv), srv))
        self.f.inverter_call(dom, srv, data, confirmed, timeout)

    def snapshot(self):
        super().snapshot()
        for p in self.store.latest["plan"]:
            h = int(p["t"][11:13])
            if self.cheap(h):
                p |= {"stan": "charge", "import": 1.5}


def zostaly(w):
    """Co zostało przestawione po dniu; godzin ładowania w falowniku i wartości bez skutku nie liczymy."""
    skip = set(ZOSTAJE.get(w.f.typ, set()))
    if w.f.typ in ("alpha", "froniusmb"):
        skip |= {"number.s_dp"} if w.f.typ == "froniusmb" else {"number.s_p", "number.s_s", "number.s_t"}
    if w.f.typ not in ZAD:
        skip |= set(INW[w.f.typ][1])
    return {e: (x, w.f.v(e)) for e, x in w.f.first.items() if e not in skip and str(w.f.v(e)).removesuffix(".0") != x and not SW.matches(w.f.v(e), x, "czas")}


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("typ", INW)
def test_a_day_with_this_inverter(monkeypatch, typ, seed):
    w = Inny(monkeypatch, 900 + 13 * seed + list(INW).index(typ), typ, share=("proba", "sterowanie")[seed % 2], exp=(5.0, 20.0)[seed // 2])
    w.day()
    check(w, 24)
    assert not zostaly(w), "ustawienia falownika nie wróciły"
    tanio = [r for r in w.rows if not w.cheap((r[0] - DAY).total_seconds() / 3600) and not w.cheap((r[0] - DAY).total_seconds() / 3600 - .1) and r[5] > 2900 and r[1] - r[2] < 2000]
    assert not tanio, f"ładowanie z sieci w drogich godzinach: {len(tanio)} min"
    assert len([x for x in w.f.sent]) <= 45, len(w.f.sent)


@pytest.mark.parametrize("typ", INW)
def test_charging_then_selling_without_faults(monkeypatch, typ):
    """Zabezpieczenie testu: bateria naprawdę ładuje się po południu i zaraz potem naprawdę sprzedaje."""
    w = Inny(monkeypatch, 7, typ, faults=False)
    w.po_poludniu, w.block, w.soc, w.peak, w.spikes = True, ("15:00", "17:00", 50), 40.0, 1200, set()
    w.day()
    check(w, 24)
    at = lambda a, b: [r for r in w.rows if a <= (r[0] - DAY).total_seconds() / 3600 < b]      # noqa: E731
    assert sum(r[5] > 2900 for r in at(13, 15)) > 90
    assert sum(r[7] for r in at(15, 17)) > (15 if typ in SPRZ else -1) and (typ in SPRZ or not any(r[7] for r in w.rows))
    assert not zostaly(w) and not MK.trwa(w.store, w.states(), w.now)
