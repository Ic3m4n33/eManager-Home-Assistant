"""Udawany dom z Home Assistant i falownikiem: do testów całego wieczoru i nocy (bez sieci i bez prawdziwych danych).

`check_screens` porównuje te same liczby na wszystkich zakładkach i w encjach publikowanych do Home Assistant."""
import math
from datetime import datetime, time, timedelta, timezone

from domplan.ha import snapshot as SN
from domplan.ha.config import Entities, LiveConfig
from domplan.ha.live import run_once
from domplan.ha.store import Store
from domplan.inputs import Rate, Tariff

CAP, H = 20.2, timedelta(minutes=30)
AC_KWH = 1.5              # falownik 3 kW przez pół godziny
INV = {"prad_ladowania_tou": "number.a", "max_prad_rozladowania": "number.d", "ladowanie_start_godzina": "number.sh",
       "ladowanie_start_minuta": "number.sm", "ladowanie_stop_godzina": "number.eh", "ladowanie_stop_minuta": "number.em",
       "moc_baterii": "sensor.bat", "energia_import_dzis": "sensor.imp", "energia_eksport_dzis": "sensor.exp",
       "napiecie_baterii": "sensor.v", "bms_limit_ladowania": "sensor.bms", "bms_limit_rozladowania": "sensor.bmsd"}
UNITS = {"sensor.load": "W", "sensor.pv": "W", "sensor.soc": "%", "sensor.bat": "W", "sensor.imp": "kWh", "sensor.exp": "kWh",
         "sensor.temp": "°C", "sensor.v": "V", "sensor.bms": "A", "sensor.bmsd": "A"}


def bms(soc, before):
    """Limit ładowania z BMS: przy pełnej 0 A, blisko pełnej 40/80 A; po szczycie wraca dopiero, gdy bateria spadnie."""
    raw = 0 if soc >= 99.5 else 40 if soc >= 95 else 80 if soc >= 90 else 160 if soc >= 80 else 200
    return min(raw, 40 if before <= 40 else 200) if soc >= 89 else raw


def config(lang="en", **kw):
    e = Entities(load_power="sensor.load", pv_power="sensor.pv", soc="sensor.soc", weather="weather.home", outdoor_temp="sensor.temp",
                 solcast_today="sensor.s0", solcast_tomorrow="sensor.s1", solcast_day3="sensor.s2", inverter=INV)
    par = dict(url="http://ha", token="x", entities=e, battery_kwh=CAP, standing_pence=13.8, lang=lang, battery_rt=0.73, battery_min_pct=10.0,
               tariff=Tariff((Rate(time(1), time(8), 17.82), Rate(time(8), time(1), 37.27)), 10.32))
    return LiveConfig(**{**par, **kw})


class House:
    """Historia co 5 minut z półgodzin {czas: (zużycie kWh, słońce kWh)}; bateria i liczniki liczone jak w prawdziwym falowniku."""

    def __init__(self, halves, solcast, soc=60.0, socs=None, window=(1, 8), own=0.0):
        # own: ile watów zużywa sam falownik, gdy pracuje
        self.rows, self.solcast, self.window, self.now, self.out, self.key = [], solcast, window, None, {}, None
        imp = exp = 0.0
        lim, h = 200, 1 / 12
        for t0 in sorted(halves):
            use, sun = halves[t0]
            if socs and socs.get(t0) is not None:
                soc = socs[t0]
            for k in range(6):
                t = t0 + k * timedelta(minutes=5)
                if t.hour == t.minute == 0:
                    imp = exp = 0.0
                ld, pv = use * 2000, sun * 2000
                lim = bms(soc, lim)
                if window[0] <= t.hour < window[1]:
                    bat = min(62.5, lim or 0) * 52 if soc < 100 else 0.0
                    grid = ld - pv + bat / 0.93
                elif ld + own > pv:
                    bat = -min((ld - pv) / 0.9 + own, 3200) if soc > 10 else 0.0
                    grid = ld - pv + (bat + own) * 0.9 if bat else ld - max(0.0, pv - own)
                else:
                    bat = min(pv - own - ld, lim * 52) if soc < 100 else 0.0
                    grid = ld + own - pv + bat
                soc = min(100.0, max(10.0, soc + bat * h / 10 / CAP))
                imp, exp = imp + max(0, grid) * h / 1000, exp + max(0, -grid) * h / 1000
                self.rows.append((t.replace(tzinfo=timezone.utc), {
                    "sensor.load": ld, "sensor.pv": pv, "sensor.soc": round(soc), "sensor.bat": bat, "sensor.imp": round(imp, 1),
                    "sensor.exp": round(exp, 1), "sensor.temp": 5.0, "sensor.v": 52.8, "sensor.bms": lim, "sensor.bmsd": 160}))

    # --- to, o co pyta eManager ---
    def _req(self, *a, **k):
        return {"time_zone": "UTC", "latitude": 52.0, "longitude": 0.0, "country": "GB"}

    def states(self):
        cur = [v for t, v in self.rows if t <= self.now][-1]
        st = {k: {"state": str(v), "attributes": {"unit_of_measurement": UNITS[k]}} for k, v in cur.items()}
        st |= {k: {"state": v, "attributes": {"max": 62.5}} for k, v in {"number.a": "62.5", "number.d": "62.5", "number.sm": "0", "number.em": "0",
               "number.sh": str(self.window[0]), "number.eh": str(self.window[1])}.items()}
        for i in range(3):
            d0 = self.now.replace(hour=0, minute=0) + timedelta(days=i)
            f = self.solcast(self.now, d0)
            st[f"sensor.s{i}"] = {"state": str(round(sum(f), 2)), "attributes": {"unit_of_measurement": "kWh", "detailedForecast": [
                {"period_start": (d0 + n * H).isoformat(), "pv_estimate": 2 * x, "pv_estimate10": x, "pv_estimate90": 3 * x} for n, x in enumerate(f)]}}
        for k, v in st.items():
            v["entity_id"] = k
        return st

    def history(self, ids, a, b):
        part = [(t, v) for t, v in self.rows if a <= t < min(b, self.now)]
        known, st = self.rows[0][1], self.states()               # przed początkiem historii HA nie ma nic (nie „stan teraz”)
        return {e: [(t, v[e]) for t, v in part] if e in known else [(a, st[e]["state"])] if e in st else [] for e in ids}

    def attribute_history(self, _e, _a, a, _b):
        return [(a, 85)]

    def forecasts(self, _e, kind):
        return [{"datetime": (self.now + timedelta(hours=h)).isoformat(), "temperature": 5, "cloud_coverage": 85} for h in range(72)] if kind == "hourly" else []

    def publish(self, eid, state, attrs=None, **_):
        self.out[eid] = (state, attrs or {})

    def config_entries(self, *a):
        return []

    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return lambda *a, **k: {}

    def run(self, now, cfg, store=None):
        self.now, self.out = now, {}
        store = store or Store(None)
        r = run_once(cfg, self, now, publish=True, archive=store.forecasts_copy(), previous=self.key)
        self.key = r.decision.chosen.key
        return r, SN.build(r, cfg, store, 1.0), self.out


def typical_days(now, days=12, sun=2.0, use=16.0):
    """Zwykły dom: spokojna noc, szczyt w południe i wieczorem."""
    shape = [.35] * 7 + [.5, .55, .6, .65, .9, 1.0, .9, 1.2, 1.0, 1.1, 1.3, 1.2, 1.1, 1.3, .9, .6, .45]
    t, out = (now - timedelta(days=days)).replace(hour=0, minute=0, tzinfo=None), {}
    while t < now.replace(tzinfo=None) + timedelta(days=1):
        out[t] = (shape[t.hour] / sum(shape) * use / 2 * (1 + .1 * math.sin(t.day)), sun / 9 if 20 <= t.hour * 2 + t.minute // 30 < 29 else 0.0)
        t += H
    return out


def check_screens(r, s, out) -> list[str]:
    """Lista sprzeczności między zakładkami i encjami (pusta = wszystko się zgadza)."""
    bad, plan, night, d = [], s["plan"], s["noc"], s["decyzja"]
    say = lambda what, a, b: bad.append(f"{s['czas']} {what}: {a} ≠ {b}")          # noqa: E731
    chosen = next(o for o in d["opcje"] if o["wybrana"])
    # bateria: Plan = wykres w Teraz = encje, i nigdy nie skacze szybciej, niż pozwala moc
    for eid, lst, pct, state in (("sensor.emanager_decision", "plan_24h", "battery_pct", "state"), ("sensor.emanager_decyzja", "plan_24h", "bateria_proc", None)):
        ent = out[eid][1][lst]
        for p, e in zip(plan, ent):
            if abs(p["bateria"] - e[pct]) > 0.51:
                say(f"{eid} {p['t'][11:]} bateria", e[pct], p["bateria"])
                break
            if state and p["stan"] != e[state]:
                say(f"{eid} {p['t'][11:]} stan", e[state], p["stan"])
                break
    lvl = [s["teraz"]["bateria"]] + [p["bateria"] for p in plan]
    jump = max(abs(b - a) for a, b in zip(lvl, lvl[1:]))
    if jump > 100 * 3.3 / 2 / 0.85 / CAP + 0.6:
        bad.append(f"{s['czas']} bateria skacze o {jump:.0f}% w pół godziny")
    # noc: karta w Teraz = wiersze w Planie = Dlaczego = encja
    if night:
        rows = [p for p in plan if night["od"] <= p["t"] < night["do"]]
        if abs(rows[-1]["bateria"] - night["cel_proc"]) > 0.6:
            say("cel nocy a Plan", night["cel_proc"], rows[-1]["bateria"])
        if chosen["noc_proc"] is not None and abs(chosen["noc_proc"] - night["cel_proc"]) > 1:
            say("cel nocy a Dlaczego", night["cel_proc"], chosen["noc_proc"])
        if out["sensor.emanager_night_charge"][0] != night["cel_proc"]:
            say("cel nocy a encja", night["cel_proc"], out["sensor.emanager_night_charge"][0])
        charge = [p for p in rows if p["stan"] == "charge"]
        if charge and night.get("zdazy") and night.get("pelna_o"):
            end = (datetime.fromisoformat(charge[-1]["t"]) + H).strftime("%H:%M")
            if end != night["pelna_o"]:
                say("godzina pełnej baterii: Teraz a Plan", night["pelna_o"], end)
    # pieniądze: oszczędność = różnica w Dlaczego = encja; „bez zmian” tylko bez oszczędności
    if d["obecne_p"] is not None:
        gain = d["obecne_p"] - chosen["oczekiwany_p"]
        if abs(gain - s["oszczednosc_p"]) > 0.15:
            say("oszczędność: Teraz a Dlaczego", s["oszczednosc_p"], round(gain, 1))
        if abs(float(out["sensor.emanager_savings_48h"][0]) - s["oszczednosc_p"]) > 0.06:
            say("oszczędność a encja", s["oszczednosc_p"], out["sensor.emanager_savings_48h"][0])
    for key, col in (("pv_kwh", "pv"), ("zu_kwh", "zu")):
        total = sum(p[col] for p in plan[:48])
        if abs(total - s["dzis"][key]) > 0.1:
            say(f"24 h {col}: Teraz a Plan", s["dzis"][key], round(total, 1))
    # bilans energii w każdym wierszu: nic nie znika ani nie powstaje
    for p, a, b in zip(plan, lvl, lvl[1:]):
        diff, bat = p["import"] + p["pv"] - p["zu"] - p["eksport"], (b - a) / 100 * CAP
        lo, hi = (bat - .05, bat / .7 + .05) if bat >= 0 else (bat - .05, bat * .7 + .05)
        if p["zu"] + p["eksport"] >= AC_KWH - .01:                  # falownik na maksimum: reszta słońca przepada
            hi += max(0.0, p["pv"] - AC_KWH)
        if not lo <= diff <= hi:
            say(f"bilans {p['t'][11:]}", round(diff, 2), round(bat, 2))
            break
    return bad
