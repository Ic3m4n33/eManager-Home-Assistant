"""Losowe domy z usterkami: prawdziwy program (przeliczenia co 30 minut i strażnik co minutę) w całkowicie udawanym domu.

Każdy numer to inny dom: pora roku, taryfa, cena oddawania, bateria, falownik, panele, zużycie, auto, grzałka, pompa, tryby i usterki.
Bateria, licznik, auto, woda i pompa działają według ustawień, które eManager NAPRAWDĘ zapisał przez zwykłego klienta Home Assistant.
Ten sam dom liczymy drugi raz bez eManagera: falownik co noc ładuje do 100% w najtańszych godzinach, auto też, grzałka bierze nadwyżkę.
    python tests/losowe_domy.py OD DO PLIK.jsonl       (jeden dom = jedna linia; kilka procesów naraz = kilka zakresów)
    python tests/losowe_domy.py raport PLIK.jsonl …"""
import datetime as _d
import json
import math
import random
import sys
import tempfile
import time as _time
from pathlib import Path

REAL = _d.datetime


class _Meta(type(REAL)):
    def __instancecheck__(cls, x):
        return isinstance(x, REAL)


class datetime(REAL, metaclass=_Meta):                       # noqa: N801 – zegar całego programu: czas udawanego domu
    AT = REAL(2026, 1, 1, tzinfo=_d.timezone.utc)

    @classmethod
    def now(cls, tz=None):
        return cls.AT.astimezone(tz) if tz else cls.AT.replace(tzinfo=None)

    @classmethod
    def today(cls):
        return cls.now()

    @classmethod
    def utcnow(cls):
        return cls.now()


def _sleep(s):
    datetime.AT += _d.timedelta(seconds=s)


sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]
from domplan.ha import client as _load  # noqa: E402,F401 – biblioteki (sieć, wątki) ładują się z prawdziwym zegarem
import numpy  # noqa: E402,F401
import sklearn.ensemble  # noqa: E402,F401

for _m in [m for m in sys.modules if m.startswith("domplan")]:
    del sys.modules[_m]
_d.datetime = datetime
_mono = _time.monotonic
_time.sleep, _time.monotonic, _time.time = _sleep, (lambda: datetime.AT.timestamp()), (lambda: datetime.AT.timestamp())

from zoneinfo import ZoneInfo  # noqa: E402

from domplan.ha import devices as DV  # noqa: E402
from domplan.ha import drivers as DRV  # noqa: E402
from domplan.ha import ev as EV  # noqa: E402
from domplan.ha import live as LV  # noqa: E402
from domplan.ha import sterowniki as SW  # noqa: E402
from domplan.ha.client import HAClient, HAError  # noqa: E402
from domplan.ha.config import LiveConfig  # noqa: E402
from domplan.ha.flow import Watchdog  # noqa: E402
from domplan.ha.store import Store  # noqa: E402
from test_pump_control import Pump  # noqa: E402

from domplan import forecast as FC  # noqa: E402

_FIT, _KNOWN = FC.LoadModel.fit, {}


def _fit_once(self, recs):                                    # te same dane = ten sam model: licz go raz na dobę, nie co pół godziny
    X, y = self._dataset(recs)
    k = hash((X.tobytes(), y.tobytes()))
    if k not in _KNOWN:
        if len(_KNOWN) > 12:
            _KNOWN.pop(next(iter(_KNOWN)))
        _FIT(self, recs)
        _KNOWN[k] = (self.point, self.q10, self.q90)
    self.point, self.q10, self.q90 = _KNOWN[k]
    return self


FC.LoadModel.fit = _fit_once
UTC, M, S = _d.timezone.utc, _d.timedelta(minutes=1), "inwerter_solis_"
N, X = "number." + S, "sensor." + S
HELD, AMP, CH = N + "maksymalny_prad_rozladowania", N + "tou_prad_rozladowania", N + "tou_prad_ladowania"
WIN = [N + x for x in ("tou_start_ladowania_h", "tou_start_ladowania_m", "tou_zakonczenia_ladowania_h", "tou_zakonczenia_ladowania_m")]
SELL = [N + "rozladowanie_" + x for x in ("start_godzina", "start_minuta", "stop_godzina", "stop_minuta")]
SEL, CAR = "select.eddi_1_operating_mode", "number.charger_maximum_current"

TARIFFS = {                                                  # [(od, do, cena)], waluta w pensach; najtańsze okno dostaje „zwykły” licznik czasowy
    "dwie strefy 1–8": [("01:00", "08:00", 17.8), ("08:00", "01:00", 37.3)],
    "tania noc 00:30–05:30": [("00:30", "05:30", 8.5), ("05:30", "00:30", 29.0)],
    "jedna cena": [("00:00", "00:00", 27.0)],
    "trzy tanie okna": [("04:00", "07:00", 14.0), ("07:00", "13:00", 28.0), ("13:00", "16:00", 14.0), ("16:00", "19:00", 43.0), ("19:00", "22:00", 28.0), ("22:00", "00:00", 14.0), ("00:00", "04:00", 28.0)],
    "G12": [("22:00", "06:00", 14.5), ("06:00", "13:00", 24.0), ("13:00", "15:00", 14.5), ("15:00", "22:00", 24.0)],
    "co dwie godziny inna": None}


def mins(s):
    return int(s[:2]) * 60 + int(s[3:])


class Dom(HAClient):
    """Home Assistant z domem w środku. Dziedziczy po prawdziwym kliencie, więc działają też jego blokady zapisu."""

    def __init__(self, seed, bare=False):
        super().__init__("http://ha", "x")
        R, self.seed, self.bare = random.Random(seed), seed, bare
        self.tz = ZoneInfo(R.choice(["Europe/London", "Europe/London", "Europe/Dublin", "Europe/Warsaw"]))
        self.season = R.choice(["zima", "wiosna", "lato", "jesień"])
        self.d0 = REAL(2026, {"zima": 1, "wiosna": 4, "lato": 7, "jesień": 10}[self.season], R.randint(2, 22), tzinfo=self.tz)
        self.cap, self.inv_w = R.choice([5.0, 9.5, 13.5, 20.2, 30.0]), R.choice([3000, 3600, 5000, 8000])
        self.amax = round(min(self.inv_w, self.cap * 500) / 52, 1)
        self.kwp, self.use, self.eta, self.reserve = R.choice([2.0, 3.6, 5.2, 8.0]), R.uniform(6, 24), R.uniform(.88, .95), R.choice([10, 15, 20])
        self.tname = R.choice(list(TARIFFS))
        self.tariff = TARIFFS[self.tname] or [(f"{h:02d}:00", f"{(h + 2) % 24:02d}:00", round(R.uniform(7, 40), 1)) for h in range(0, 24, 2)]
        self.exp = R.choice([0.0, 5.0, 10.3, 15.0, 27.0])
        self.fuse, self.weather_seed = R.choice([40, 60, 80, 100]), R.random()
        self.sun_day = [R.choice([.15, .4, .7, 1.0]) * R.uniform(.8, 1.2) for _ in range(40)]
        self.fc_err = [R.uniform(.7, 1.4) for _ in range(40)]
        self.has = {"ev": R.random() < .75, "eddi": R.random() < .7, "pompa": R.random() < .5}
        self.mode = {"ev": R.choice(["komfort", "inteligentny", "inteligentny"]), "ciepla_woda": R.choice(["komfort", "inteligentny", "inteligentny"]),
                     "pompa": R.choice(["komfort", "inteligentny"]), "sprzedaz": R.choice(["wyl", "sterowanie"]), "nadwyzka": R.choice(["proba", "sterowanie"])}
        self.par = {"slonce": True, "cel_proc": R.choice([60, 80, 100]), "pojemnosc_auta_kwh": 60, "wyjazd": R.choice(["07:00", "08:30", "17:00", None]), "drozej": R.random() < .5, "min_proc": R.choice([None, 40])}
        self.prog, self.sale_min = R.choice([None, 60, 80]), R.choice([20, 40, 60])
        a, b = R.uniform(14, 21), R.uniform(30, 34)          # auto wraca po południu i wyjeżdża rano następnego dnia (godziny od północy doby 1)
        self.plug = [(a, b), (a + 24, b + 24)]
        self.car0, self.drive = R.uniform(15, 80), R.uniform(5, 45)
        # --- usterki: {co: (od, do)} w godzinach od początku próby ---
        kinds = ["falownik milczy", "brak HA", "restart HA", "restart eManagera", "brak prognozy słońca", "zła prognoza", "brak pogody", "auto nagle odjeżdża i wraca",
                 "zapis się nie udaje", "bzdurny odczyt", "zamarznięty odczyt", "nagły duży odbiór"]
        self.faults, F = {}, random.Random(seed * 7 + 1)
        for k in F.sample(kinds, F.choice([0, 1, 2, 3, 4])):
            t = F.uniform(1, 40)
            self.faults[k] = (t, t + {"brak HA": F.choice([.05, .3, 2]), "restart HA": .08, "restart eManagera": 0, "brak prognozy słońca": 12, "brak pogody": 12, "zła prognoza": 48, "zapis się nie udaje": F.choice([.3, 3]), "bzdurny odczyt": .15,
                                 "zamarznięty odczyt": 1, "auto nagle odjeżdża i wraca": .4, "nagły duży odbiór": 1.5}.get(k, F.choice([.1, 1, 4])))
        if bare:                                              # to, co dzieje się w samym domu, spotyka też dom ze zwykłym licznikiem
            self.faults = {k: v for k, v in self.faults.items() if k in ("nagły duży odbiór", "auto nagle odjeżdża i wraca")}
        if "zła prognoza" in self.faults:
            self.fc_err = [F.choice([.25, 3.0])] * 40
        self.now_w = R.uniform(18, 40) if R.random() < .35 else None                    # „Ładuj teraz” naciśnięte ręcznie
        self.t0 = self.d0.astimezone(UTC)                     # początek próby (północ), przed nią 14 dni historii
        cw = self.cheapest()
        self.v = {CH: self.amax, HELD: self.amax, AMP: self.amax, CAR: 0.0, SEL: "Stopped" if not bare else "Normal", **dict(zip(SELL, (0, 0, 0, 0))),
                  **dict(zip(WIN, (cw[0] // 60, cw[0] % 60, cw[1] // 60 % 24, cw[1] % 60)))}
        self.first = dict(self.v)
        self.pump = Pump() if self.has["pompa"] else None
        self.soc, self.car_soc, self.tank, self.boost, self.dhw_on, self.room, self.dhw = R.uniform(30, 90), self.car0, 45.0, None, False, 20.5, 47.0
        self.cold = {"zima": 3, "wiosna": 10, "lato": 19, "jesień": 10}[self.season] + R.uniform(-4, 4)
        self.rows, self.hist, self.calls, self.notes, self.imp, self.exp_k, self.last, self.logs = [], [], [], [], 0.0, 0.0, None, []
        self.trip = 0

    # --- taryfa i pogoda ---
    def price(self, t):
        m = t.astimezone(self.tz)
        m = m.hour * 60 + m.minute
        return next(p for a, b, p in self.tariff if mins(a) <= m < (mins(b) or 1440) or (mins(b) and mins(a) > mins(b) and (m >= mins(a) or m < mins(b))))

    def cheapest(self):
        low = min(p for *_, p in self.tariff)
        if len(self.tariff) == 1:
            return (0, 0)
        best = max((x for x in self.tariff if x[2] == low), key=lambda x: (mins(x[1]) - mins(x[0])) % 1440)
        return mins(best[0]), mins(best[1])

    def local(self, t):
        m = t.astimezone(self.tz)
        return m.hour + m.minute / 60, (m.date() - self.d0.date()).days + 15

    def sun_w(self, t, fc=False):
        h, d = self.local(t)
        dawn, dusk, top = {"zima": (8.2, 16, .45), "wiosna": (6.3, 20, .85), "lato": (5, 21.3, 1.0), "jesień": (7.5, 18.2, .65)}[self.season]
        if not dawn < h < dusk:
            return 0.0
        w = self.kwp * 850 * top * math.sin(math.pi * (h - dawn) / (dusk - dawn)) ** 1.3 * min(1.1, self.sun_day[d])
        return w * self.fc_err[d] if fc else w * (1 + .35 * math.sin(h * 9 + d) * math.sin(h * 31 + self.weather_seed * 9))

    def base_w(self, t):
        h, d = self.local(t)
        shape = [.35] * 7 + [.5, .55, .6, .65, .9, 1.0, .9, 1.2, 1.0, 1.1, 1.3, 1.2, 1.1, 1.3, .9, .6, .45]
        k = random.Random(self.seed * 1000003 + d * 97 + int(h * 4))
        w = shape[int(h)] / sum(shape) * self.use * 1000 * k.uniform(.7, 1.35)
        return w + (2200 if k.random() < .035 else 0)

    def bad(self, k):
        a, b = self.faults.get(k, (1e9, 1e9))
        return a <= (datetime.AT - self.t0).total_seconds() / 3600 < b

    # --- fizyka jednej chwili ---
    def flows(self, t):
        hr = (t - self.t0).total_seconds() / 3600
        pv, base = min(self.sun_w(t), self.inv_w * 1.3), self.base_w(t) + (6000 if self.bad("nagły duży odbiór") else 0)
        base += int(hr * 60) * 37 % 91                          # prawdziwy pobór nigdy nie stoi co do wata: bez tego spokojny dom wygląda jak zacięty licznik
        if self.pump:
            base += (400 + 45 * max(0, 18 - self.cold) + 60 * float(self.pump.get("SET5")) + 700 * self.dhw_on) * (self.pump.get("SET1") == "on")
        here = self.has["ev"] and any(a <= hr < b for a, b in self.plug) and not self.bad("auto nagle odjeżdża i wraca")
        amp = float(self.v[CAR])
        car = min(32, amp) * 230 if here and amp >= 6 and self.car_soc < 100 else 0.0
        m = t.astimezone(self.tz)
        m = m.hour * 60 + m.minute
        inside = lambda e: (lambda a, b: a != b and (a <= m < b if a < b else m >= a or m < b))(*(int(float(self.v[e[i]])) * 60 + int(float(self.v[e[i + 1]])) for i in (0, 2)))   # noqa: E731
        amps = lambda e: float(self.v[e]) * 52                  # noqa: E731
        net, room = pv - base - car, max(0.0, self.inv_w - min(pv, self.inv_w))
        full, empty = self.soc >= 100, self.soc <= self.reserve
        if inside(WIN):
            bat = min(self.inv_w, self.amax * 52, amps(CH)) if not full else 0.0
        elif inside(SELL) and not empty:
            bat = -min(amps(AMP), amps(HELD), room)
        elif net >= 0:
            bat = min(net, self.amax * 52) if not full else 0.0
        else:
            bat = -min(-net, amps(HELD), room) if not empty else 0.0
        spare, water = net - bat, 0.0
        if self.has["eddi"] and self.tank < 60:
            if self.boost and t < self.boost:
                water = 3000.0
            elif self.v[SEL] == "Normal":
                water = min(3000.0, max(0.0, spare))
        return {"pv": pv, "base": base, "car": car, "water": water, "bat": bat, "grid": base + car + water + bat - pv, "sell": inside(SELL) and not empty and not inside(WIN), "here": here}

    def tick(self):
        """Minuta mija: bateria, auto, woda i liczniki."""
        t = datetime.AT
        f = self.flows(t)
        h, _ = self.local(t)
        if h == 0:
            self.imp = self.exp_k = 0.0
        e = f["bat"] / 60000 * (self.eta if f["bat"] > 0 else 1 / self.eta)
        self.soc = min(100.0, max(0.0, self.soc + e / self.cap * 100))
        self.car_soc = min(100.0, self.car_soc + f["car"] / 60000 * .9 / 60 * 100)
        self.tank += f["water"] / 60000 / .16 - .02 - (.35 if int(h * 60) in (7 * 60, 7 * 60 + 1, 19 * 60, 19 * 60 + 1, 21 * 60) else 0) * 15
        self.tank = max(15.0, self.tank)
        if self.pump:
            s, goal = float(self.pump.get("SET5")), float(self.pump.get("SET11"))
            self.room += .2 / 60 * s / 3 if s < 0 else min(.01, max(0, 21 - self.room) / 60)
            self.dhw_on = self.dhw < (goal if self.dhw_on else goal - 5)
            self.dhw += .3 if self.dhw_on else -.03
            for uid, x in (("sensor.salon", f"{self.room:.2f}"), (self.pump.ids["temperatura"], str(round(self.dhw))), (self.pump.ids["temp_zewn_pompy"], str(round(self.cold)))):
                self.pump.st[uid]["state"] = x
        self.imp, self.exp_k = self.imp + max(0, f["grid"]) / 60000, self.exp_k + max(0, -f["grid"]) / 60000
        hr = (t - self.t0).total_seconds() / 3600
        if self.trip < len(self.plug) and hr >= self.plug[self.trip][1]:
            self.trip, self.car_soc = self.trip + 1, max(10.0, self.car_soc - self.drive)
        if t.minute % 5 == 0:
            self.hist.append((t, self.live(f)))
        return f

    def live(self, f):
        return {X + "aktualna_moc_pv": round(f["pv"]), X + "aktualne_zuzycie_domu": round(f["base"] + f["car"] + f["water"]), X + "kierunek_baterii": round(f["bat"]), X + "sygnowana_moc_licznika": round(f["grid"]),
                X + "poziom_naladowania_baterii": round(self.soc), X + "pobor_z_sieci_dzisiaj": round(self.imp, 1), X + "oddanie_do_sieci_dzisiaj": round(self.exp_k, 1),
                "sensor.charger_power_active_import": round(f["car"]), "sensor.eddi_1_power_ct_internal_load": round(f["water"]), "sensor.eddi_1_temp_1": round(self.tank, 1), "sensor.auto_battery_level": round(self.car_soc)}

    UNIT = {"kwh": ("_dzisiaj",), "%": ("_baterii_proc", "naladowania_baterii", "battery_level"), "°C": ("temp_1",)}

    def ents(self):
        t = datetime.AT
        f = self.flows(t)
        live = self.live(f)
        if self.bad("zamarznięty odczyt"):
            self.last = self.last or live
            live = {**live, **{k: v for k, v in self.last.items() if S in k}}
        if self.bad("bzdurny odczyt"):
            live |= {X + "poziom_naladowania_baterii": 0, X + "aktualne_zuzycie_domu": 999999}
        unit = lambda k: next((u.replace("kwh", "kWh") for u, e in self.UNIT.items() if k.endswith(e)), "W")            # noqa: E731
        o = {k: (v, {"unit_of_measurement": unit(k)}) for k, v in live.items()}
        for k, v in self.v.items():
            o[k] = (v, {"options": ["Normal", "Stopped"]} if k == SEL else {"min": 0, "max": 32 if k == CAR else self.amax if "prad" in k else 59 if "minut" in k or k.endswith("_m") else 23, "unit_of_measurement": "A" if "prad" in k or k == CAR else None, "step": .1 if "prad" in k else 1})
        o |= {X + "aktywne_tryby": ("35: Self-Use + TOU", {}), X + "status_pracy": ("Normal", {}), X + "napiecie_baterii": (52.0, {"unit_of_measurement": "V"}),
              X + "bms_limit_pradu_ladowania": (200, {"unit_of_measurement": "A"}), X + "bms_limit_pradu_rozladowania": (200, {"unit_of_measurement": "A"}),
              "sensor.charger_status_connector": ("Charging" if f["car"] else "SuspendedEVSE" if f["here"] else "Available", {}),
              "sensor.eddi_1_status": ("Diverting" if f["water"] else "Paused", {}), "sensor.na_zewnatrz_temperatura": (round(self.cold, 1), {"unit_of_measurement": "°C"}),
              "weather.forecast_dom": ("unavailable" if self.bad("brak pogody") else "cloudy", {"temperature": 5, "cloud_coverage": 60})}
        if not self.bad("brak prognozy słońca"):
            day = t.astimezone(self.tz).replace(hour=0, minute=0, second=0, microsecond=0)
            for i, n in enumerate(("today", "tomorrow", "day_3")):
                d = day + _d.timedelta(days=i)
                p = [(d + 30 * k * M, self.sun_w(d + (30 * k + 15) * M, True) / 1000) for k in range(48)]
                o[f"sensor.solcast_pv_forecast_forecast_{n}"] = (round(sum(x for _, x in p) / 2, 2), {"unit_of_measurement": "kWh", "detailedForecast": [{"period_start": a.isoformat(), "pv_estimate": x, "pv_estimate10": x * .6, "pv_estimate90": x * 1.3} for a, x in p]})
        if not self.has["ev"]:
            o = {k: v for k, v in o.items() if "charger_" not in k and "auto_" not in k}
        if not self.has["eddi"]:
            o = {k: v for k, v in o.items() if "eddi" not in k}
        if self.pump:
            self.pump.st[self.pump.ids["moc"]]["state"] = str(round(400 + 700 * self.dhw_on))
            o |= {e: (x["state"], x["attributes"]) for e, x in self.pump.st.items()}
        if self.bad("falownik milczy"):
            o = {k: ("unavailable" if S in k else a, b) for k, (a, b) in o.items()}
        if self.bad("restart HA"):
            o = {k: ("unknown" if i % 3 else "unavailable", b) for i, (k, (a, b)) in enumerate(o.items())}
        return o

    # --- Home Assistant ---
    def _req(self, method, path, body=None, query=None, **kw):
        if self.bad("brak HA"):
            raise HAError("brak połączenia (próba)", transient=True, safe_retry=True)
        p = path.split("/")
        iso = datetime.AT.isoformat()
        if method == "GET" and path == "/api/config":
            return {"time_zone": str(self.tz), "latitude": 52.0, "longitude": 0.0, "country": "GB"}
        if method == "GET" and path.startswith("/api/states"):
            rows = [{"entity_id": e, "state": str(s), "attributes": a, "last_changed": iso, "last_updated": iso} for e, (s, a) in self.ents().items()]
            if len(p) < 4:
                return rows
            r = next((x for x in rows if x["entity_id"] == p[3]), None)
            if r is None:
                raise HAError("HTTP 404")
            return r
        if method == "GET" and path.startswith("/api/history"):
            import urllib.parse as up
            a, b = REAL.fromisoformat(up.unquote(p[4])), REAL.fromisoformat(query["end_time"])
            out, now = [], None
            part = [(t.isoformat(), v) for t, v in self.hist if a <= t < b]
            for e in query["filter_entity_id"].split(","):
                if part and e in part[0][1]:
                    out.append([{"entity_id": e, "state": str(v[e]), "last_changed": t, "attributes": {}} for t, v in part])
                else:
                    now = now or self.ents()
                    if e in now and self.hist and b > self.hist[0][0] and e not in self.hist[0][1]:       # przed początkiem historii nie ma nic
                        out.append([{"entity_id": e, "state": str(now[e][0]), "last_changed": a.isoformat(), "attributes": now[e][1]}])
            return out
        if "get_forecasts" in path:
            step = _d.timedelta(hours=1) if body["type"] == "hourly" else _d.timedelta(days=1)
            fc = [] if self.bad("brak pogody") else [{"datetime": (datetime.AT + k * step).isoformat(), "temperature": round(self.cold), "templow": 0, "cloud_coverage": 60, "condition": "cloudy"} for k in range(72)]
            return {"service_response": {body["entity_id"]: {"forecast": fc}}}
        if method == "POST" and path.startswith("/api/services/"):
            d, s = p[3], p[4]
            if self.bad("zapis się nie udaje") or self.bad("falownik milczy") and S in str(body.get("entity_id")):
                raise HAError("HTTP 500 (próba: zapis się nie udaje)")
            e, v = body.get("entity_id"), body.get("value", body.get("option"))
            self.calls.append((datetime.AT, f"{d}.{s}", e, v))
            if s == "update_entity":                          # prośba o świeży odczyt, nie zapis
                return []
            if e in self.v and d not in ("logbook", "notify"):
                if v is None:
                    import traceback
                    self.pusty = "".join(traceback.format_stack(limit=9)[:-1])
                    raise AssertionError(f"zapis bez wartości: {d}.{s} {body}")
                self.v[e] = v
            elif self.pump and e in self.pump.st:
                self.pump.st[e]["state"] = str(v)
            elif d == "myenergi":
                self.boost = datetime.AT + float(body.get("time", body.get("minutes", 30))) * M
            elif d not in ("notify", "logbook", "persistent_notification"):
                self.logs.append(f"nieznany zapis {d}.{s} {body}")
            return []
        return {}

    def registry(self):
        plat = lambda e: "solcast_solar" if "solcast" in e else "myenergi" if "eddi" in e else "ocpp" if "charger_" in e else "esphome" if S in e else "met" if e.startswith("weather") else "mqtt"        # noqa: E731
        reg = {e: {"platforma": plat(e), "uid": "u_" + e, "producent": "", "urzadzenie": plat(e), "wpis": plat(e)} for e in self.ents()}
        return reg | (self.pump.reg if self.pump else {})

    def platforms(self, *_):
        return {e: x["platforma"] for e, x in self.registry().items()}

    def statistics(self, *_a, **_k):
        return {}

    def integration_names(self):
        return {}

    def energy_roles(self):
        return {}

    def energy_devices(self):
        return []

    def config_entries(self, *_):
        return []

    def publish(self, *_a, **_k):
        if self.bad("brak HA"):
            raise HAError("brak połączenia (próba)", transient=True, safe_retry=True)


class Proba:
    """eManager uruchomiony w tym domu na dwie doby."""

    def __init__(self, dom, folder):
        self.d, self.folder, self.logs = dom, folder, []
        d = dom
        base = LiveConfig.from_dict({"home_assistant": {"url": "http://ha", "token": "x"}, "encje": {"falownik": {}}, "taryfa": {"import": [], "eksport_pensy": 0}, "jezyk": "pl", "dni_historii": 30, "ryzyko": "auto"})
        self.base, st, reg = base, d.states(), d.registry()
        store = Store(folder)
        DRV.set_registry(reg)

        def add(kat, brand, par, more=None):
            enc = {}
            if brand:
                enc = {k: v for k, v in DV.detect(kat, brand, DV.entity_list(st, reg), set())["encje"].items() if v}
            dev = {"kategoria": kat, "marka": brand or "inny", "nazwa": "", "encje": {**enc, **(more or {})}, "parametry": par}
            if kat in ("falownik", "taryfa", "pogoda"):
                dev["id"] = kat
            cfg = DV.apply_overrides(base, store.devices_copy())
            ov, core = DV.save_device(store.devices_copy(), dev, set(st), DV.core_devices(cfg, store.devices_copy()))
            store.set_devices(ov, core)
            return enc
        self.enc = add("falownik", "solis_esphome", {"pojemnosc_baterii_kwh": d.cap, "moc_paneli_kwp": d.kwp, **({"limit_falownika_w": d.inv_w, "moc_ladowania_w": d.inv_w, "moc_rozladowania_w": d.inv_w} if d.seed % 3 else {})}, {"max_prad_rozladowania": HELD} if d.seed % 3 else None)      # co trzeci dom bez tej encji
        low = d.cheapest()
        hm = lambda x: f"{x // 60 % 24:02d}:{x % 60:02d}"                                    # noqa: E731
        add("taryfa", None, {"taryfa": [{"od": a, "do": b, "pensy": p} for a, b, p in d.tariff], "eksport_pensy": d.exp, "oplata_stala_pensy": 40, "waluta": "GBP", "zrodlo": "custom", "tanie_okno": [hm(low[0]), hm(low[1])], "bezpiecznik_a": d.fuse})
        add("pogoda", None, {}, {"pogoda": "weather.forecast_dom", "temperatura_zewnetrzna": "sensor.na_zewnatrz_temperatura", **{k: f"sensor.solcast_pv_forecast_forecast_{n}" for k, n in (("solcast_dzis", "today"), ("solcast_jutro", "tomorrow"), ("solcast_dzien_3", "day_3"))}})
        if d.has["ev"]:
            self.enc_ev = add("ev", "ocpp", d.par, {"bateria_auta": "sensor.auto_battery_level", "limit_pradu": CAR, "stan": "sensor.charger_status_connector", "moc": "sensor.charger_power_active_import"})
        if d.has["eddi"]:
            self.enc_ed = add("ciepla_woda", "eddi", {})
        if d.pump:
            add("pompa_ciepla", "panasonic_heishamon", {}, {**{k: v for k, v in d.pump.dev["encje"].items()}})
        store.set_control({**store.control_copy(), "tryb": "sterowanie", "przycisk": True, "urzadzenia": {"falownik": True, "ev": True, "ciepla_woda": True},
                           "pompa": {"tryb": d.mode["pompa"], "min_pokoj": 19, "min_woda": 42}, "tryby": {k: d.mode[k] for k in ("ev", "ciepla_woda")},
                           "sprzedaz": {"tryb": d.mode["sprzedaz"], "min_soc": d.sale_min}, "nadwyzka": {"tryb": d.mode["nadwyzka"], "kolejnosc": "oplacalnosc", "prog_baterii": d.prog}})
        self.boot()

    def boot(self):
        """Nowy proces: zostaje tylko to, co zapisane na dysku."""
        store = Store(self.folder)
        make = lambda: DV.apply_overrides(self.base, store.devices_copy())                  # noqa: E731
        self.r = LV.Runner(make(), self.d, 30, publish=True, store=store, log=self.log, cfg_factory=make)
        self.r.maybe_replay = lambda *a, **k: None
        self.wd, self.next = Watchdog(), datetime.AT
        SW._REG["t"] = -1e9

    def log(self, m):
        if any(w in str(m) for w in ("BŁĄD", "błąd:", "Traceback")):
            self.logs.append((datetime.AT, str(m)[:260]))


def simulate(seed, bare=False, hours=48):
    d = Dom(seed, bare)
    datetime.AT = datetime.fromtimestamp(d.t0.timestamp(), UTC) - _d.timedelta(days=14)
    keep, d.faults, now_w = d.faults, {}, d.now_w
    plug, d.plug, d.has["ev"], ev = d.plug, [], False, d.has["ev"]
    while datetime.AT < d.t0:                                 # historia: zwykły licznik czasowy, bez auta
        d.tick()
        datetime.AT += M
    d.has["ev"], d.plug, d.faults, d.v[SEL] = ev, plug, keep, "Normal" if bare else "Stopped"
    soc0, car0, tank0, prob, dog = d.soc, d.car_soc, d.tank, None, 0
    if not bare:
        prob = Proba(d, tempfile.mkdtemp(prefix="dom"))
    end, rows, car_kwh, crashed, plan_err = d.t0 + _d.timedelta(hours=hours), [], 0.0, False, 0
    socs = []
    while datetime.AT < end:
        t = datetime.AT.replace(second=0, microsecond=0)
        datetime.AT = t
        hr = (t - d.t0).total_seconds() / 3600
        if prob:
            r = prob.r
            if "restart eManagera" in d.faults and hr >= d.faults["restart eManagera"][0] and not crashed:
                crashed = True
                prob.boot()
                r = prob.r
            if now_w and hr >= now_w and d.flows(t)["here"]:
                EV.charge_now(r.store, True, r.local_now())
                now_w = None
            if t >= prob.next or r.store.wake.is_set():
                r.store.wake.clear()
                r.run_now()
                plan_err += bool((r.store.status() or {}).get("blad"))
                m = 30 - datetime.AT.minute % 30
                prob.next = t + (2 if r._retry_soon else m) * M
                r._retry_soon = False
                datetime.AT = t
            if r.store.snapshot():
                try:
                    r.watch_once(prob.wd)
                except HAError:
                    dog += 1
                datetime.AT = t
        elif d.has["ev"]:                                     # zwykły licznik czasowy ładowarki: pełna moc w najtańszych godzinach (w trybie Komfort od razu), do celu
            low = d.mode["ev"] == "komfort" or d.price(t) == min(p for *_, p in d.tariff) and len(d.tariff) > 1 or len(d.tariff) == 1 and d.local(t)[0] < 8
            d.v[CAR] = 16.0 if low and d.car_soc < d.par["cel_proc"] else 0.0
        f = d.tick()
        car_kwh += f["car"] / 60000
        rows.append((hr, f["pv"], f["base"], f["car"], f["water"], f["bat"], f["grid"], f["sell"], bool(prob and prob.r.store.ev_copy().get("teraz_do")), d.price(t)))
        socs.append(d.soc)
        datetime.AT = t + M
    return d, prob, rows, {"soc0": soc0, "car0": car0, "tank0": tank0, "car_kwh": car_kwh, "plan_err": plan_err, "socs": socs}


def bill(d, rows, x):
    """Koszt prądu domu i baterii przez dwie doby, bez tego, co wzięły auto i woda: w obu domach wzięły inne ilości, więc ich prąd
    odejmujemy po cenie, jaką naprawdę kosztował w tej minucie (z sieci: cena z sieci, ze słońca: cena oddawania). To, co zostało w baterii,
    liczy się po najtańszym prądzie. Zwraca (koszt, średnia cena kWh dla auta)."""
    low = min(p for *_, p in d.tariff)
    avg = sum(r[9] for r in rows) / len(rows)
    keep = low / .9 if len(d.tariff) > 1 else min(avg, max(d.exp, avg * .6))
    p = own = car = 0.0
    for _, pv, base, ev, water, bat, grid, _, _, price in rows:
        sun = min(ev + water, max(0.0, pv - base - max(0.0, bat)))
        net = min(ev + water - sun, max(0.0, grid))                                       # reszta poszła z baterii domu
        each = (sun * d.exp + net * price + (ev + water - sun - net) * keep) / (ev + water) if ev + water else 0.0
        p += max(0, grid) * price - max(0, -grid) * d.exp - (ev + water) * each
        car, own = car + ev * each, own + ev
    return p / 60000 - (d.soc - x["soc0"]) / 100 * d.cap * keep, car / own if own else None


def streaks(rows, bad):
    best, n, at = 0, 0, None
    for r in rows:
        n = n + 1 if bad(r) else 0
        if n > best:
            best, at = n, r[0]
    return best, at


def judge(seed):
    d, prob, rows, x = simulate(seed)
    store, broken = prob.r.store, []
    forced = lambda r: r[8] and not (store.ev_copy().get("trzyma") or d.seed % 3)       # „Ładuj teraz” w domu, w którym baterii nie da się zatrzymać: życzenie użytkownika, ekran o tym mówi     # noqa: E731
    from_bat = lambda r: 0.0 if forced(r) else min(r[3] + r[4], max(0.0, -r[5] - max(0.0, r[2] - r[1]) - max(0.0, -r[6])))        # noqa: E731
    kwh = sum(from_bat(r) for r in rows) / 60000
    f1 = lambda h: f"{h // 24:.0f}d {h % 24:.2f}h"                                           # noqa: E731
    n, at = streaks(rows, lambda r: from_bat(r) > 300)
    if kwh > 1.2 or n > 8:
        broken.append(f"auto/woda z baterii: {kwh:.2f} kWh, {n} min do {f1(at or 0)}")
    n, at = streaks(rows, lambda r: r[6] > d.fuse * 230 and r[3] + r[4] > 0)
    a, b = d.faults.get("zamarznięty odczyt", (0, 0))
    if n > (4 if a <= at <= b + .1 else 2) if n else False:            # przy zaciętym liczniku nikt nie wie, że w domu przybyło; parę minut tuż nad granicą bezpiecznik wytrzyma
        broken.append(f"bezpiecznik {d.fuse} A przekroczony {n} min do {f1(at)}")
    n, at = streaks(rows, lambda r: r[7] and r[4] > 100)
    if n > 1:
        broken.append(f"grzałka w czasie sprzedaży {n} min do {f1(at)}")
    n, at = streaks(rows, lambda r: r[7] and r[3] > 100 and not r[8])
    if n > 1:
        broken.append(f"auto w czasie sprzedaży {n} min do {f1(at)}")
    inv = [c for c in d.calls if S in str(c[2])]
    days = [sum(d.t0 + _d.timedelta(days=k) <= c[0] < d.t0 + _d.timedelta(days=k + 1) for c in inv) for k in (0, 1)]
    if max(days) > ({0: 12, 1: 40, 2: 60}[(d.mode["sprzedaz"] != "wyl") + (len(d.tariff) > 2)]):      # sprzedaż i kilka okien na dobę mają osobne zapisy
        broken.append(f"zapisów do falownika {max(days)} na dobę")
    if min(x["socs"]) < d.reserve - 2 and x["soc0"] > d.reserve:
        broken.append(f"bateria zeszła do {min(x['socs']):.0f}% przy rezerwie {d.reserve}%")
    if d.pump:
        if d.pump.get("SET1") != "on" or d.dhw > 57 or d.room < 18.5:
            broken.append(f"pompa: {d.pump.get('SET1')}, woda {d.dhw:.0f}, pokój {d.room:.1f}")
    if d.logs:
        broken.append("; ".join(d.logs[:2]))
    quiet = {"brak HA", "restart HA", "zapis się nie udaje", "falownik milczy", "bzdurny odczyt", "zamarznięty odczyt", "brak pogody"}
    odd = [(t, m) for t, m in prob.logs if not any(a - .1 <= (t - d.t0).total_seconds() / 3600 <= b + .7 for k, (a, b) in d.faults.items() if k in quiet)]
    if odd:
        broken.append(f"błąd programu {f1((odd[0][0] - d.t0).total_seconds() / 3600)}: {odd[0][1]}")
    if not store.snapshot():
        broken.append("nie powstał plan")
    b, _, rb, xb = simulate(seed, True)
    (mine, cm), (plain, cp) = bill(d, rows, x), bill(b, rb, xb)
    return {"dom": seed, "pora": d.season, "taryfa": d.tname, "eksport": d.exp, "bateria": d.cap, "falownik": d.inv_w, "kwp": d.kwp, "zuzycie": round(d.use, 1), "ma": [k for k, v in d.has.items() if v], "tryby": d.mode,
            "usterki": {k: [round(z, 1) for z in v] for k, v in d.faults.items()}, "zlamane": broken, "koszt": round(mine / 2, 1), "zwykly": round(plain / 2, 1), "zapisy": days, "wszystkie_zapisy": len(d.calls),
            "sprzedane": round(sum(max(0, -r[6]) for r in rows if r[7]) / 60000, 1), "auto_kwh": round(x["car_kwh"], 1), "auto_zwykle": round(xb["car_kwh"], 1), "auto_p": cm and round(cm, 1), "auto_p_zwykle": cp and round(cp, 1), "woda": round(sum(r[4] for r in rows) / 60000, 1), "z_baterii": round(kwh, 2), "bez_planu": x["plan_err"]}


def report(files):
    rows = [json.loads(x) for f in files for x in open(f, encoding="utf-8")]
    bad = [r for r in rows if r["zlamane"]]
    gain = sorted(r["zwykly"] - r["koszt"] for r in rows if "koszt" in r)
    print(f"domów {len(rows)}, złamana zasada w {len(bad)}; z usterkami {sum(bool(r.get('usterki')) for r in rows)}")
    if gain:
        print(f"taniej od ładowania do pełna: średnio {sum(gain) / len(gain):.1f} p na dobę, mediana {gain[len(gain) // 2]:.1f}, najgorzej {gain[0]:.1f}, najlepiej {gain[-1]:.1f}; drożej o ponad 5 p: {sum(g < -5 for g in gain)}")
        cars = [r for r in rows if r.get("auto_p") and r.get("auto_p_zwykle")]
        for t in ("inteligentny", "komfort"):
            c = [r for r in cars if r["tryby"]["ev"] == t]
            if c:
                print(f"auto, {t}: {sum(r['auto_p'] for r in c) / len(c):.1f} p/kWh wobec {sum(r['auto_p_zwykle'] for r in c) / len(c):.1f} p/kWh na liczniku czasowym, energii {sum(r['auto_kwh'] for r in c):.0f} i {sum(r['auto_zwykle'] for r in c):.0f} kWh, domów {len(c)}")
        print("zapisy do falownika na dobę: średnio", round(sum(sum(r["zapisy"]) for r in rows) / 2 / len(rows), 1), "najwięcej", max(max(r["zapisy"]) for r in rows))
    for r in bad:
        print(r["dom"], r.get("taryfa"), r.get("usterki"), "|", " | ".join(r["zlamane"]))
    for r in sorted((r for r in rows if "koszt" in r and r["zwykly"] - r["koszt"] < -5), key=lambda r: r["zwykly"] - r["koszt"]):
        print("drożej", {k: r[k] for k in ("dom", "pora", "taryfa", "eksport", "bateria", "kwp", "ma", "usterki", "koszt", "zwykly", "auto_kwh", "auto_zwykle", "woda", "sprzedane")})


if __name__ == "__main__":
    if sys.argv[1] == "raport":
        report(sys.argv[2:])
    else:
        with open(sys.argv[3], "a", encoding="utf-8") as out:
            for s in range(int(sys.argv[1]), int(sys.argv[2])):
                t = _mono()
                try:
                    row = judge(s)
                except Exception as e:  # noqa: BLE001 – wywrotka też jest wynikiem
                    import traceback
                    row = {"dom": s, "zlamane": [f"wywrotka: {type(e).__name__} {e} " + traceback.format_exc()[-700:]]}
                out.write(json.dumps({**row, "sek": round(_mono() - t)}, ensure_ascii=False) + "\n")
                out.flush()
