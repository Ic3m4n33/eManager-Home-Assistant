"""Cały dom naraz: słońce z chmurami, bateria, auto, grzałka, sprzedaż, zerwane połączenie i restart – prawdziwy strażnik co minutę.

Każda funkcja osobno ma swoje testy. Tu pilnujemy zasad, których nie wolno złamać ŻADNEJ kombinacji funkcji:
  1. bateria domu nie grzeje wody i nie ładuje auta,
  2. pobór z sieci nie przekracza głównego bezpiecznika,
  3. w czasie sprzedaży z baterii żaden odbiornik nie zabiera tego prądu,
  4. pompa ciepła nigdy nie jest wyłączana, dom i woda nie schodzą poniżej najniższych temperatur, a jej ustawienia wracają,
  5. nic nie przełącza się w kółko, a na koniec dnia falownik ma ustawienia sprzed dnia.
Nowa funkcja, która coś włącza lub zapisuje, musi zostać dodana do tego domu.
"""
import math
import random
from datetime import datetime, timedelta

import pytest
from test_battery_export_house import AMP, WIN, World
from test_other_pumps import HOMES, House as Other
from test_pump_control import Pump

from domplan.ha import sterowniki as SW

M = timedelta(minutes=1)
DAY = datetime(2026, 12, 29)                              # data z World (bloki sprzedaży); słońce jest letnie
FUSE = 40
SEL = "select.eddi"


class Dom(World):
    fazy = 1                                              # na ilu fazach ładuje pierwsze auto (na trzech bierze najwyżej 16 A na fazę)
    obcy, nacisk = (datetime.max, datetime.max), datetime.max

    def __init__(self, monkeypatch, seed, share="sterowanie", order="oplacalnosc", exp=5.0, faults=True, tryby=None, auto=None, prog=None, price=None, pump="inteligentny", box=None, dwa=False):
        R = random.Random(seed)
        self.R, self.exp, self.peak, self.tank, self.tank_max = R, exp, R.choice([1200, 3500, 5000]), 0.0, 9
        self.clouds = [(R.uniform(8, 18), R.uniform(.05, .8), R.uniform(.02, .5)) for _ in range(R.randint(0, 9))]
        self.plug = sorted(R.uniform(7, 22) for _ in range(2)) if R.random() < .8 else (0, 24)
        self.press = R.uniform(9, 21) if R.random() < .4 else None
        self.spikes = {R.randrange(1440) + i for _ in range(6) for i in range(4)}
        self.gone = (lambda a: (a, a + R.uniform(.1, 1)))(R.uniform(8, 20)) if faults and R.random() < .5 else (99, 99)
        self.crash = R.uniform(8, 21) if faults and R.random() < .5 else None
        a = R.randint(16, 19)
        super().__init__(monkeypatch, min_soc=50, soc=R.uniform(20, 100), block=(f"{a}:00", f"{a + 2}:00", 50) if R.random() < .6 else ("00:00", "00:00", 50))
        self.now, self.cfg.main_fuse_a = DAY + 6 * 60 * M, FUSE
        self.v[SEL] = "Stopped"
        car = {"id": "auto", "kategoria": "ev", "marka": "zaptec", "encje": {"limit_pradu": "number.car", "stan": "sensor.carst", "moc": "sensor.carw", "bateria_auta": "sensor.carsoc"}, "parametry": {"slonce": True, **(auto or {})}}
        drugie = {**car, "id": "auto2", "encje": {"limit_pradu": "number.car2", "stan": "sensor.carst2", "moc": "sensor.carw2"}, "parametry": {"slonce": True}}
        self.dwa, self.plug2 = dwa, sorted(R.uniform(7, 24) for _ in range(2)) if dwa else (99, 99)
        if dwa:
            self.v["number.car2"] = "0"
        self.box, self.swoje, self.widac = box, {"tryb": "Eco", "on": "off", "lim": 32}, None                 # ładowarka przez własną integrację (box)
        if box in ("zappi", "ohme"):
            car["marka"], car["encje"]["tryb"] = box, "select.car"
            del car["encje"]["limit_pradu"]
            self.swoje["tryb"] = {"zappi": "Eco", "ohme": "smart_charge"}[box]
        elif box:
            car["marka"], car["encje"]["sterowanie"] = box, "switch.car"
        self.box_first, self.poprz = dict(self.swoje), None
        eddi = {"id": "eddi", "kategoria": "ciepla_woda", "marka": "eddi", "encje": {"tryb_pracy": SEL, "moc": "sensor.eddiw", "temperatura": "sensor.tank"}, "parametry": {}}
        self.hp, self.room, self.dhw, self.dhw_on = Pump("kotlownia"), R.uniform(19.2, 21.5), R.uniform(43, 50), False
        self.hp.st[self.hp.ids["temp_zewn_pompy"]]["state"] = str(R.randint(-14, 9))
        self.cool, self.hp_first = R.uniform(.05, .5), {k: self.hp.get(k) for k in ("SET5", "SET11")}
        monkeypatch.setattr(SW, "registry", lambda c: self.hp.reg)
        monkeypatch.setattr("domplan.ha.devices.all_devices", lambda *a: [car, *([drugie] if dwa else []), eddi, self.hp.dev])
        self.store.set_control({**self.store.control_copy(), "urzadzenia": {"falownik": True, "ev": True, "ciepla_woda": True}, "pompa": {"tryb": pump, "min_pokoj": 19, "min_woda": 42}, "tryby": tryby or {}, "nadwyzka": {"tryb": share, "kolejnosc": order, "prog_baterii": prog}})
        self.car_dev, self.car_soc, self.boost, self.price = car, R.uniform(15, 70) if auto else None, None, price
        self.first, self.rows, self.money, self.warm = dict(self.v), [], 0.0, []

    # --- fizyka ---
    def hour(self, t=None):
        t = t or self.now
        return (t - DAY).total_seconds() / 3600

    def sun(self, h):
        w = self.peak * max(0.0, math.sin(math.pi * (h - 6) / 14)) if 6 < h < 20 else 0.0
        for at, long, part in self.clouds:
            if at <= h < at + long:
                w *= part
        return w

    def cheap(self, h):
        return 1 <= h % 24 < 8

    def hp_w(self):
        """Pompa: przesunięcie krzywej o −3 to około 30% mniej prądu; niższy cel wody = na razie jej nie grzeje."""
        return (1100 + 130 * float(self.hp.get("SET5")) + 700 * self.dhw_on) * (self.hp.get("SET1") == "on")

    def heat(self):
        """Minuta w domu: przy zwykłej krzywej dom trzyma temperaturę, przy niższej powoli stygnie."""
        shift = float(self.hp.get("SET5"))
        self.room += self.cool / 60 * shift / 3 if shift < 0 else min(.01, max(0, 21 - self.room) / 60)
        goal = float(self.hp.get("SET11"))
        self.dhw_on = self.dhw < (goal if self.dhw_on else goal - 5)      # grzeje dopiero 5° poniżej celu, potem aż do celu
        self.dhw += .3 if self.dhw_on else -.03
        self.hp.st["sensor.salon"]["state"], self.hp.st[self.hp.ids["temperatura"]]["state"] = f"{self.room:.2f}", str(round(self.dhw))

    def pump_call(self, dom, srv, data, confirmed=False):
        self.hp.now = self.now
        self.hp.pump_call(dom, srv, data, confirmed)

    def flows(self):
        return self.full()[:4]

    def full(self):
        h = self.hour()
        pv, base = self.sun(h), 400 + self.hp_w() + 2500 * (int(h * 60) in self.spikes)
        amp = float(self.v["number.car"])
        if self.box in ("wallbox", "hypervolt"):
            amp = self.swoje["lim"] if self.swoje["on"] == "on" else 0
        elif self.box:                                    # Eco+ bierze tylko to, co szłoby do sieci; ładowarka sama dopasowuje moc
            wolne = pv - base - (min(3000, max(0, pv - base)) if self.soc < 100 else 0)
            amp = {"Fast": 32, "max_charge": 32, "Eco+": int(max(0, wolne) / 230), "Stopped": 0, "paused": 0}.get(self.swoje["tryb"], 0)
        car = amp * 230 if self.car and amp >= 6 and (self.car_soc or 0) < 100 else 0.0
        car = min(car, 16 * 230) * self.fazy if self.fazy > 1 else car
        self.car2 = a2 * 230 if self.dwa and (a2 := float(self.v["number.car2"])) >= 6 and self.plug2[0] <= h % 24 < self.plug2[1] else 0.0
        car += self.car2
        left, cap = pv - base - car, min(3000 - min(pv, 2900), float(self.v[self.held]) * 52)
        if self.cheap(h):
            bat = 3000 if self.soc < 100 else 0
        elif self.sell_on():
            bat = -min(cap, float(self.v[AMP]) * 52)
        elif left >= 0:
            bat = min(left, 3000) if self.soc < 100 else 0
        else:
            bat = -min(-left, cap) if self.soc > 10 else 0
        spare = left - bat
        water = min(3000, max(0.0, spare)) if self.v[SEL] == "Normal" and self.tank < self.tank_max else 0.0
        if self.boost and self.now < self.boost and self.tank < self.tank_max:
            water = 3000.0
        return base + car + water, car, bat, base + car + water + bat - pv, pv, water

    def states(self):
        load, car, bat, grid, pv, water = self.full()
        out = super().states()
        if not self.dead:
            out["sensor.pv"]["state"] = str(round(pv))
        # ładowarka i grzałka mają własne połączenie: działają także, gdy znika falownik
        out["number.car"] = {"state": self.v["number.car"], "attributes": {"max": 32}}
        out[SEL] = {"state": self.v[SEL], "attributes": {"options": ["Normal", "Stopped"]}}
        if self.dwa:
            out["number.car2"] = {"state": self.v["number.car2"], "attributes": {"max": 32}}
            out["sensor.carst2"] = {"state": "Charging" if self.plug2[0] <= self.hour() % 24 < self.plug2[1] else "Disconnected", "attributes": {}}
            out["sensor.carw2"] = {"state": str(round(self.car2)), "attributes": {"unit_of_measurement": "W"}}
        for k, w in (("sensor.carw", car - self.car2), ("sensor.eddiw", water)):
            out[k] = {"state": str(round(w)), "attributes": {"unit_of_measurement": "W"}}
        out["sensor.tank"] = {"state": str(38 + 3 * self.tank), "attributes": {"unit_of_measurement": "°C"}}
        if self.car_soc is not None:
            out["sensor.carsoc"] = {"state": str(round(self.car_soc, 1)), "attributes": {}}
        out["sensor.carst"] = {"state": "Charging" if self.car else "Disconnected", "attributes": {}}
        if self.box:                                      # chmura producenta: nowy stan widać dopiero po minucie
            s = self.widac or self.swoje
            out["select.car"] = {"state": s["tryb"], "attributes": {"options": ["Fast", "Eco", "Eco+", "Stopped"] if self.box == "zappi" else ["smart_charge", "max_charge", "paused"]}}
            out["switch.car"], out["number.car"] = {"state": s["on"], "attributes": {}}, {"state": str(s["lim"]), "attributes": {"max": 32, "min": 6}}
        self.hp.st[self.hp.ids["moc"]]["state"] = str(round(self.hp_w()))
        return out | {e: {**x, "entity_id": e} for e, x in self.hp.st.items()}

    def set_number(self, e, v, confirmed=False):
        if self.dead and e.startswith("number.car"):
            self.log.append((self.now, e, float(v)))
            self.v[e] = str(float(v))
            return
        super().set_number(e, v, confirmed)

    def charger_call(self, dom, srv, x, confirmed=False):
        assert confirmed and x["entity_id"] == dom + ".car" and self.box
        self.log.append((self.now, "box", x.get("option") or x.get("value") or srv))
        self.swoje = {**self.swoje, **({"tryb": x["option"]} if dom == "select" else {"lim": x["value"]} if dom == "number" else {"on": srv[5:]})}

    def set_select(self, e, v, confirmed=False):
        self.log.append((self.now, e, v))
        self.v[e] = v

    def boost_eddi(self, e, minutes, confirmed=False):
        self.log.append((self.now, "boost", minutes))
        self.boost = self.now + minutes * M

    def snapshot(self):
        """Plan co pół godziny z prostą prognozą (bez chmur) – ceny, bateria i oddawanie, jak w prawdziwym."""
        super().snapshot()
        soc = self.soc
        for r in self.store.latest["plan"]:
            h = self.hour(datetime.fromisoformat(r["t"]))
            pv = self.peak * max(0.0, math.sin(math.pi * (h % 24 - 6) / 14)) if 6 < h % 24 < 20 else 0.0
            d = 3000 if self.cheap(h) else pv - 400
            new = min(100.0, max(10.0, soc + d / 2000 / 20.2 * 100))
            r |= {"cena": self.price(h % 24) if self.price else 15.0 if self.cheap(h) else 30.0, "cena_eks": self.exp, "tanie": self.cheap(h), "bateria": new,
                  "eksport": max(0.0, d / 2000 - (new - soc) / 100 * 20.2) if not self.cheap(h) else 0.0}
            soc = new
        from domplan.ha import autoplan as AP
        rows = [{"import": 3.3 if r["tanie"] else 0.0, **r} for r in self.store.latest["plan"] if r["t"] >= (self.now - 30 * M).strftime("%Y-%m-%dT%H:%M")]
        self.store.latest["auto_plan"] = AP.policz(self.car_dev, self.store.ev_copy(), self.store.control_copy(), self.states(), self.cfg, rows, self.now)
        from domplan.ha import pompaplan as PP
        self.store.latest["pompa_plan"] = PP.policz(rows, self.store.control_copy(), True, self.now, self.cfg.main_fuse_a)
        self.store.latest["ciepla_woda_ster"] = {"gate": False, "solar_kwh": 0, "oil_p": 13.8}

    def day(self):
        def each(w):
            h = w.hour()
            w.widac, w.poprz = w.poprz, dict(w.swoje)
            w.car = w.plug[0] <= h < w.plug[1]
            w.dead = w.gone[0] <= h < w.gone[1]
            if w.press and h >= w.press:
                from domplan.ha import ev as EV
                EV.charge_now(w.store, True, w.now)
                if w.dwa:
                    EV.charge_now(w.store, True, w.now, "auto2")
                w.press = None
            if w.crash and h >= w.crash:
                w.crash = None
                w.boot()
                for a in ("_rozdzielacz", "_eddi_live"):
                    if hasattr(w.store, a):
                        delattr(w.store, a)
            w.selling = w.sell_on()
        while self.now < DAY + 24 * 60 * M:
            self.run(self.now + M, each)
            self.now -= M                                 # stan po decyzjach tej minuty
            load, car, bat, grid, pv, water = self.full()
            self.now += M
            self.tank += water / 60000
            if self.car_soc is not None:
                self.car_soc += car / 60000 * .9 / 60 * 100
            self.heat()
            eased = (float(self.hp.get("SET5")) < 0, float(self.hp.get("SET11")) < 50)
            self.warm.append((self.room, self.dhw, *eased, self.rows and self.rows[-1][7]))
            self.rows.append((self.now, pv, load - car - water, car, water, bat, grid, self.selling and self.sell_on()))
            self.money += (max(0, grid) * (15 if self.cheap(self.hour()) else 30) - max(0, -grid) * self.exp - car * 15 - water * 13.8 - bat * 15) / 60000
        return self


def streak(rows, bad):
    best = n = 0
    for r in rows:
        n = n + 1 if bad(r) else 0
        best = max(best, n)
    return best


def check(w, starty=12):
    from_battery = lambda r: min(r[3] + r[4], max(0.0, -r[5] - max(0.0, r[2] - r[1]) - max(0.0, -r[6])))      # noqa: E731
    # tak samo, gdy falownikiem steruje akurat Axle (test_axle_house.py)
    axle = lambda r: w.nacisk <= r[0] and w.obcy[0] <= r[0] <= w.obcy[1] and r[4] <= 100 and r[3] <= 6 * 230 * (1 + w.dwa)      # noqa: E731
    kwh = sum(from_battery(r) for r in w.rows if not axle(r)) / 60000
    # gdy falownik nie odpowiada, eManager nie może wstrzymać baterii: auto na prośbę „Ładuj teraz” idzie wtedy najmniejszym prądem (6 A)
    slepo = lambda r: w.gone[0] <= (r[0] - DAY).total_seconds() / 3600 <= w.gone[1] + .05 and r[3] <= 6 * 230 * (1 + w.dwa)      # noqa: E731
    assert kwh < 0.6 and streak(w.rows, lambda r: from_battery(r) > 300 and not slepo(r) and not axle(r)) <= 5, f"z baterii do auta i wody: {kwh:.2f} kWh"
    assert streak(w.rows, lambda r: r[6] - r[3] * (1 - 1 / w.fazy) > w.cfg.main_fuse_a * 230) <= 1, "bezpiecznik"
    assert streak(w.rows, lambda r: r[7] and r[4] > 100) <= 1, "grzałka w czasie sprzedaży"
    assert streak(w.rows, lambda r: r[7] and r[3] > 100 and not w.store.ev_copy().get("teraz_do") and not axle(r)) <= 1, "auto samo ładuje się w czasie sprzedaży"
    heat = [t for t, e, _ in w.log if e == SEL]
    assert len(heat) <= 14 and all(sum(t <= x < t + 60 * M for x in heat) <= 5 for t in heat), "grzałka przełącza się w kółko"
    starts = [t for (t, *_, ), a, b in zip(w.rows[1:], w.rows, w.rows[1:]) if a[3] == 0 < b[3]]
    assert len(starts) <= starty, f"auto rusza {len(starts)} razy"
    assert [float(w.v[e]) for e in WIN] == [0, 0, 0, 0] and all(float(w.v[k]) == float(w.first[k]) for k in (w.held, AMP)), "ustawienia nie wróciły"
    p = w.hp
    assert p.get("SET1") == "on" and p.get("SET9") == "Heat+DHW" and {k for _, k, _ in p.calls} <= {"SET5", "SET11"}, "pompa: tylko temperatury"
    assert {k: float(p.get(k)) for k in w.hp_first} == {k: float(v) for k, v in w.hp_first.items()}, "ustawienia pompy nie wróciły"
    assert len(p.calls) <= 16, "za dużo zapisów do pompy"
    assert max(x[1] for x in w.warm) <= 56, "woda za gorąca"
    assert not [1 for room, tank, heat, water, _ in w.warm if heat and room < 18.9 or water and tank < 41], "za zimno przy obniżonych ustawieniach"


@pytest.mark.parametrize("share", ["proba", "sterowanie"])
@pytest.mark.parametrize("seed", range(20))
def test_a_day_in_the_house(monkeypatch, seed, share):
    order = ("oplacalnosc", "auto", "woda")[seed % 3]
    check(Dom(monkeypatch, seed, share, order, exp=(5.0, 14.5, 20.0)[seed // 3 % 3]).day())


class OtherPump(Other):
    """Pompa z katalogu w tym samym domu: SET5 = zmiana ogrzewania od zwykłego ustawienia, SET11 = temperatura ciepłej wody."""
    brand = "melcloud"

    def __init__(self, *_):
        super().__init__(self.brand)
        self.ids, keys = self.dev["encje"], list(HOMES[self.brand][2])
        self.keys = {"SET5": keys[0], "SET11": keys[1]}
        self.base, self.k = self.val(keys[0]), 3 / (self.val(keys[0]) - HOMES[self.brand][2][keys[0]])

    def get(self, k):
        return {"SET1": "on", "SET9": "Heat+DHW"}.get(k) or str((self.val(self.keys["SET5"]) - self.base) * self.k if k == "SET5" else self.val(self.keys["SET11"]))


@pytest.mark.parametrize("seed,brand", list(enumerate(["melcloud", "melcloudhome", "mypyllant", "vicare", "ems_esp", "hitachi_yutaki", "luxtronik2", "stiebel_eltron_isg"])))
def test_a_day_with_another_brand_of_pump(monkeypatch, seed, brand):
    monkeypatch.setattr(OtherPump, "brand", brand)
    monkeypatch.setitem(globals(), "Pump", OtherPump)
    w = Dom(monkeypatch, 3 + seed, "sterowanie", exp=20.0)
    w.hp.ids.setdefault("moc", "sensor.hpw")
    w.hp.st.setdefault("sensor.hpw", {"state": "0", "attributes": {"unit_of_measurement": "W"}})
    w.block, w.soc, w.room = ("17:00", "19:00", 50), 95, 21.0
    w.hp.st[w.hp.ids["temp_zewn_pompy"]]["state"] = "5"
    w.day()
    assert w.hp.calls and {u for u, *_ in w.hp.calls} <= set(w.hp.keys.values())
    w.hp.calls = [(None, {v: k for k, v in w.hp.keys.items()}[u], v) for u, _, v in w.hp.calls]
    check(w)


def test_pump_leaves_more_power_for_the_sale(monkeypatch):
    """Ta sama sprzedaż z pompą w trybie Komfort i Inteligentny: więcej prądu do sieci, a rano pompa ma swoje ustawienia."""
    def one(mode):
        w = Dom(monkeypatch, 3, exp=20.0, faults=False, pump=mode)
        w.block, w.soc, w.room, w.cool, w.plug = ("17:00", "19:00", 50), 95, 21.0, .2, (23.9, 24)
        w.hp.st[w.hp.ids["temp_zewn_pompy"]]["state"] = "5"
        check(w.day())
        return w, sum(max(0, -r[6]) for r in w.rows if r[7]) / 60000
    (a, comfort), (b, smart) = one("komfort"), one("inteligentny")
    print(f"sprzedane: komfort {comfort:.2f} kWh, inteligentny {smart:.2f} kWh, dom {min(x[0] for x in b.warm):.1f}°C, pomiar {b.store.pump_copy().get('spadki')}")
    assert not a.hp.calls and b.hp.calls and smart > comfort + .3 and b.store.pump_copy()["spadki"][0] > 200


@pytest.mark.parametrize("share", ["proba", "sterowanie"])
@pytest.mark.parametrize("sale", [("13:00", "15:00", 50), ("16:00", "18:00", 50)])
def test_the_heater_and_the_car_stand_still_while_the_battery_sells(monkeypatch, share, sale):
    """Dokładnie ten błąd, od którego zaczęła się przebudowa: słoneczny dzień, grzałka grzeje, auto czeka, a bateria zaczyna sprzedawać."""
    w = Dom(monkeypatch, 1, share, faults=False)
    w.peak, w.clouds, w.spikes, w.press, w.tank_max, w.soc, w.block, w.plug = 5000, [], set(), None, 99, 95.0, sale, (12, 20)
    w.day()
    sold = [r for r in w.rows if r[7]]
    before = [r for r in w.rows if r[0].hour == int(sale[0][:2]) - 1]
    assert len(sold) > 60 and any(r[4] > 100 or r[3] > 100 for r in before), "ten dzień miał sprawdzić sprzedaż przy grzejącej wodzie lub aucie"
    check(w)


@pytest.mark.parametrize("seed", range(16))
def test_every_work_mode_in_the_house(monkeypatch, seed):
    """Komfort i Inteligentny auta i wody we wszystkich połączeniach, z celem auta, progiem baterii i tanimi godzinami także po południu."""
    R = random.Random(seed)
    auto = {"cel_proc": R.choice([60, 80, 100]), "pojemnosc_auta_kwh": 60, "wyjazd": R.choice(["07:00", "17:00", None]), "drozej": R.random() < .5,
            "min_proc": R.choice([None, 40])}
    price = (lambda h: 9.0 if 13 <= h < 15 else 15.0 if 1 <= h < 8 else 30.0) if seed % 2 else None
    w = Dom(monkeypatch, 100 + seed, ("proba", "sterowanie")[seed // 2 % 2], exp=(5.0, 14.5)[seed // 8], auto=auto, prog=R.choice([None, 60, 80]), price=price,
            tryby={"ev": ("komfort", "inteligentny")[seed // 4 % 2], "ciepla_woda": R.choice(["komfort", "inteligentny"])})
    w.day()
    check(w)
    assert all(w.cheap(w.hour(t)) for t, e, _ in w.log if e == "boost"), "woda z sieci poza tanim oknem"


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("box", ["zappi", "ohme", "wallbox", "hypervolt"])
def test_own_brand_charger_in_the_house(monkeypatch, box, seed):
    """Ładowarka sterowana przez własną integrację: te same zasady domu, mało poleceń, a po wyłączeniu sterowania dawne ustawienia."""
    w = Dom(monkeypatch, 200 + seed, ("proba", "sterowanie")[seed % 2], exp=(5.0, 14.5)[seed // 2], box=box,
            auto={"cel_proc": 80, "pojemnosc_auta_kwh": 60}, tryby={"ev": "inteligentny"})
    w.day()
    check(w)
    ile = [t for t, e, _ in w.log if e == "box"]
    assert len(ile) <= 60 and all(sum(t <= x < t + 60 * M for x in ile) <= 12 for t in ile), f"za dużo poleceń: {len(ile)}"
    w.store.set_control({**w.store.control_copy(), "tryb": "monitor"})
    w.run(w.now + 3 * M)
    if ile:
        assert w.swoje["tryb"] == w.box_first["tryb"] and w.swoje["lim"] == 32


@pytest.mark.parametrize("seed", range(16))
def test_two_cars_in_the_house(monkeypatch, seed):
    """Dwa auta, grzałka, pompa, sprzedaż i jeden bezpiecznik 40 A: te same zasady co przy jednym."""
    w = Dom(monkeypatch, 300 + seed, ("proba", "sterowanie")[seed % 2], ("oplacalnosc", "auto", "woda")[seed % 3], exp=(5.0, 14.5)[seed // 2 % 2], dwa=True)
    w.day()
    check(w, 24)
