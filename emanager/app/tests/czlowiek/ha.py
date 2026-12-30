"""Udawany Home Assistant po prawdziwym HTTP i WebSocket, taki, jaki dodatek widzi przez Supervisora. Tylko do testów.

Dom: Solis przez ESPHome, bateria 20 kWh, Solcast, Eddi, ładowarka Zaptec, pompa Panasonic (HeishaMon), Emporia przez ESPHome,
olej i termometry. Zapisy naprawdę zmieniają stany, a falownik działa według swoich ustawień.
Użycie: python ha.py PORT.   Sterowanie testem: POST /test/awaria {"tryb": "500"|"zerwij"|null, "bez": [encje]}, GET /test/zapisy"""
import asyncio
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aiohttp import WSMsgType, web

sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parents[2])]
from test_pump_control import Pump  # noqa: E402

SOLIS = "inwerter_solis_"
UTC = timezone.utc


def sun_w(t):
    h = t.hour + t.minute / 60
    return round(max(0.0, math.sin(math.pi * (h - 8) / 8)) * 2600 * (.6 + .4 * math.sin(t.toordinal()))) if 8 < h < 16 else 0


def load_w(t):
    h = t.hour
    base = 320 + 700 * (17 <= h < 22) + 250 * (7 <= h < 9)
    return round(base * (1 + .15 * math.sin(t.toordinal() * 7 + h + t.minute / 9)))


def soc_at(t):
    h = t.hour + t.minute / 60
    return round(100 - (h - 6) * 3.2 if h >= 6 else 42 + h * 9.6)


class Dom:
    def __init__(self):
        self.pump, self.calls, self.fail, self.gone, self.published = Pump(), [], None, set(), {}
        N = lambda s, u=None, **a: {"state": str(s), "attributes": {**({"unit_of_measurement": u} if u else {}), **a}}                          # noqa: E731
        S = SOLIS
        self.fixed = {
            f"number.{S}tou_prad_ladowania": N(62.5, "A", min=0, max=62.5, step=.1), f"number.{S}tou_prad_rozladowania": N(50, "A", min=0, max=62.5, step=.1),
            f"number.{S}tou_start_ladowania_h": N(1, min=0, max=23), f"number.{S}tou_start_ladowania_m": N(0, min=0, max=59),
            f"number.{S}tou_zakonczenia_ladowania_h": N(8, min=0, max=23), f"number.{S}tou_zakonczenia_ladowania_m": N(0, min=0, max=59),
            f"number.{S}rozladowanie_start_godzina": N(0, min=0, max=23), f"number.{S}rozladowanie_start_minuta": N(0, min=0, max=59),
            f"number.{S}rozladowanie_stop_godzina": N(0, min=0, max=23), f"number.{S}rozladowanie_stop_minuta": N(0, min=0, max=59),
            f"number.{S}maksymalny_prad_rozladowania": N(62.5, "A", min=0, max=62.5, step=.1),
            f"sensor.{S}aktywne_tryby": N("35: Self-Use + TOU"), f"sensor.{S}status_pracy": N("Normal"), f"sensor.{S}napiecie_baterii": N(52.9, "V"),
            f"sensor.{S}zdrowie_baterii": N(98, "%"), f"sensor.{S}temperatura_baterii": N(18, "°C"),
            f"sensor.{S}bms_limit_pradu_ladowania": N(160, "A"), f"sensor.{S}bms_limit_pradu_rozladowania": N(160, "A"),
            "select.eddi_13213729_operating_mode": N("Normal", options=["Normal", "Stopped"]), "sensor.eddi_13213729_power_ct_internal_load": N(0, "W", device_class="power"),
            "sensor.eddi_13213729_temp_1": N(48, "°C", device_class="temperature"), "sensor.eddi_13213729_status": N("Paused"),
            "number.zaptec_go_charger_max_current": N(16, "A", min=0, max=32), "sensor.zaptec_go_charger_mode": N("Connected_Finishing"),
            "sensor.zaptec_go_charge_power": N(0, "W", device_class="power"), "switch.zaptec_go_charging": N("off"), "sensor.zaptec_go_session_total_charge": N(4.2, "kWh"),
            "sensor.auto_battery_level": N(55, "%", device_class="battery"),
            "sensor.zbiornik_oleju_litry": N(845, "L"), "sensor.salon_temperatura": N(21.1, "°C", device_class="temperature"),
            "sensor.na_zewnatrz_temperatura": N(5.4, "°C", device_class="temperature"),
            "climate.salon": N("heat", current_temperature=20.6, temperature=21, hvac_action="heating", friendly_name="Salon"),
            "climate.sypialnia": N("heat", current_temperature=18.9, temperature=18.5, hvac_action="idle", friendly_name="Sypialnia"),
            "weather.forecast_dom": N("cloudy", temperature=5, cloud_coverage=80),
            "switch.gniazdko_pralka": N("off"), "sensor.gniazdko_pralka_power": N(3, "W", device_class="power"),
            "person.anna": N("home"), "person.jan": N("not_home"),
        }
        for i, n in enumerate(("total", "kuchnia", "lodowka", "zmywarka", "circuit_7")):
            self.fixed[f"sensor.emporia_{n}_power"] = N((900, 310, 62, 0, 14)[i], "W", device_class="power", state_class="measurement", friendly_name="Emporia " + n)
        self.fixed |= {e: {"state": x["state"], "attributes": dict(x["attributes"])} for e, x in self.pump.st.items() if e != "sensor.salon"}

    # --- odczyty zależne od czasu ---
    def moving(self, t):
        v = lambda n: float(self.fixed[f"number.{SOLIS}{n}"]["state"])                                                                            # noqa: E731
        pv, load, soc, h = sun_w(t), load_w(t), soc_at(t), t.hour + t.minute / 60
        a, b = v("tou_start_ladowania_h") + v("tou_start_ladowania_m") / 60, v("tou_zakonczenia_ladowania_h") + v("tou_zakonczenia_ladowania_m") / 60
        bat = (min(3000, v("tou_prad_ladowania") * 52) if soc < 100 else 0) if a <= h < b else max(-3000, min(3000 if soc < 100 else 0, pv - load)) if soc > 10 else 0
        grid = load + bat - pv
        day = t.replace(hour=0, minute=0, second=0, microsecond=0)
        imp = sum(max(0, load_w(day + timedelta(hours=k)) + (3000 if 1 <= k < 6 else -load_w(day + timedelta(hours=k)))) for k in range(t.hour)) / 1000
        W = {"unit_of_measurement": "W", "device_class": "power", "state_class": "measurement"}
        K = {"unit_of_measurement": "kWh", "device_class": "energy", "state_class": "total_increasing"}
        S = "sensor." + SOLIS
        return {S + "aktualna_moc_pv": (pv, W), S + "aktualne_zuzycie_domu": (load, W), S + "kierunek_baterii": (round(bat), W), S + "sygnowana_moc_licznika": (round(grid), W),
                S + "poziom_naladowania_baterii": (max(10, min(100, soc)), {"unit_of_measurement": "%", "device_class": "battery"}),
                S + "pobor_z_sieci_dzisiaj": (round(imp, 1), K), S + "oddanie_do_sieci_dzisiaj": (round(max(0, t.hour - 11) * .1, 1), K)}

    def solcast(self, t):
        out = {}
        for i, n in enumerate(("today", "tomorrow", "day_3")):
            d = t.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=i)
            f = [{"period_start": (d + timedelta(minutes=30 * k)).isoformat(), "pv_estimate": (p := sun_w(d + timedelta(minutes=30 * k)) / 1000), "pv_estimate10": p * .5, "pv_estimate90": p * 1.4} for k in range(48)]
            out[f"sensor.solcast_pv_forecast_forecast_{n}"] = (round(sum(x["pv_estimate"] for x in f) / 2, 2), {"unit_of_measurement": "kWh", "detailedForecast": f, "friendly_name": "Solcast " + n})
        return out

    def states(self):
        t = datetime.now(UTC)
        rows = {e: (x["state"], x["attributes"]) for e, x in self.fixed.items()} | self.moving(t) | self.solcast(t) | self.published
        ts = t.isoformat()
        return [{"entity_id": e, "state": "unavailable" if e in self.gone else str(s), "attributes": {"friendly_name": e.split(".")[1].replace("_", " "), **a}, "last_changed": ts, "last_updated": ts, "context": {"id": "x"}}
                for e, (s, a) in rows.items()]

    def history(self, ids, a, b, slim):
        out, fixed, now = [], {x["entity_id"]: x for x in self.states()}, datetime.now(UTC)
        b, a = min(b, now), max(a, now - timedelta(days=10))              # Recorder trzyma 10 dni
        for e in ids:
            if e not in fixed:
                continue
            rows, t = [], a.replace(second=0, microsecond=0)
            moves = e in self.moving(now)
            while t <= b:
                r = {"state": str(self.moving(t)[e][0]) if moves else fixed[e]["state"], "last_changed": t.isoformat()}
                if not slim or not rows:
                    r |= {"entity_id": e, "attributes": fixed[e]["attributes"], "last_updated": t.isoformat()}
                rows.append(r)
                t += timedelta(minutes=5 if moves else 360)
            if rows:
                out.append(rows)
        return out

    def registry(self):
        plat = lambda e: ("solcast_solar" if "solcast" in e else "myenergi" if "eddi" in e else "zaptec" if "zaptec" in e else "esphome" if SOLIS in e or "emporia" in e else "met" if e.startswith("weather") else "shelly" if "gniazdko" in e else "mqtt")   # noqa: E731
        ents, devs = [], {}
        for s in self.states():
            e = s["entity_id"]
            p = self.pump.reg.get(e)
            dev = "pompa" if p else "solis" if SOLIS in e else "emporia" if "emporia" in e else "eddi" if "eddi" in e else "zaptec" if "zaptec" in e else e.split(".")[1].split("_")[0]
            devs[dev] = {"id": dev, "name": dev.capitalize(), "manufacturer": {"solis": "Solis", "eddi": "myenergi", "zaptec": "Zaptec", "pompa": "Aquarea"}.get(dev, "x"), "model": dev, "serial_number": "1", "via_device_id": None, "area_id": None}
            ents.append({"entity_id": e, "platform": p["platforma"] if p else plat(e), "unique_id": p["uid"] if p else "u_" + e, "translation_key": None, "device_id": dev, "config_entry_id": p["wpis"] if p else "w_" + dev,
                         "original_device_class": s["attributes"].get("device_class")})
        return ents, list(devs.values())


def app(home):
    r = web.RouteTableDef()

    @web.middleware
    async def broken(req, handler):
        if not req.path.startswith("/test"):
            if home.fail == "500":
                return web.json_response({"message": "awaria"}, status=502)
            if home.fail == "zerwij":
                req.transport.close()
                return web.Response()
            if req.headers.get("Authorization") != "Bearer tajny" and "websocket" not in req.path:
                return web.json_response({}, status=401)
        return await handler(req)

    @r.post("/test/awaria")
    async def _(q):
        b = await q.json()
        home.fail, home.gone = b.get("tryb"), set(b.get("bez") or [])
        return web.json_response({})

    @r.get("/test/zapisy")
    async def _(q):
        return web.json_response(home.calls)

    @r.get("/core/api/")
    async def _(q):
        return web.json_response({"message": "API running."})

    @r.get("/core/api/config")
    async def _(q):
        return web.json_response({"time_zone": "Europe/London", "latitude": 51.5, "longitude": -1.0, "country": "GB", "currency": "GBP", "version": "2026.12.4", "language": "pl", "components": []})

    @r.get("/core/api/states")
    async def _(q):
        return web.json_response(home.states())

    @r.get("/core/api/states/{e}")
    async def _(q):
        s = next((x for x in home.states() if x["entity_id"] == q.match_info["e"]), None)
        return web.json_response(s or {"message": "Entity not found."}, status=200 if s else 404)

    @r.post("/core/api/states/{e}")
    async def _(q):
        b = await q.json()
        home.published[q.match_info["e"]] = (b["state"], b.get("attributes") or {})
        return web.json_response({})

    @r.get("/core/api/history/period/{t}")
    async def _(q):
        p = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00").replace(" ", "+"))                                     # noqa: E731
        return web.json_response(home.history(q.query["filter_entity_id"].split(","), p(q.match_info["t"]), p(q.query["end_time"]), "minimal_response" in q.query))

    @r.get("/core/api/services")
    async def _(q):
        return web.json_response([{"domain": "notify", "services": {"mobile_app_telefon": {}, "mobile_app_tablet": {}, "notify": {}}}])

    @r.get("/core/api/config/config_entries/entry")
    async def _(q):
        return web.json_response([])

    @r.post("/core/api/template")
    async def _(q):
        return web.json_response({})

    @r.post("/core/api/services/{d}/{s}")
    async def _(q):
        d, s, b = q.match_info["d"], q.match_info["s"], await q.json()
        if (d, s) == ("weather", "get_forecasts"):
            now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
            step = timedelta(hours=1) if b["type"] == "hourly" else timedelta(days=1)
            return web.json_response({"service_response": {b["entity_id"]: {"forecast": [{"datetime": (now + k * step).isoformat(), "temperature": 5, "templow": 1, "cloud_coverage": 80, "condition": "cloudy"} for k in range(72 if b["type"] == "hourly" else 7)]}}})
        home.calls.append({"czas": datetime.now(UTC).isoformat(), "co": f"{d}.{s}", "dane": b})
        x = home.fixed.get(b.get("entity_id"))
        if x:
            x["state"] = str(b.get("value", b.get("option", {"turn_on": "on", "turn_off": "off"}.get(s, x["state"]))))
        elif d != "notify":
            return web.json_response({"message": "nieznana encja"}, status=400)
        return web.json_response([])

    @r.get("/core/websocket")
    async def _(q):
        ws = web.WebSocketResponse(max_msg_size=0)
        await ws.prepare(q)
        await ws.send_json({"type": "auth_required"})
        await ws.receive_json()
        await ws.send_json({"type": "auth_ok"})
        async for m in ws:
            if m.type != WSMsgType.TEXT:
                break
            c = json.loads(m.data)
            ents, devs = home.registry()
            res = {"config/entity_registry/list": ents, "config/device_registry/list": devs, "config/area_registry/list": [],
                   "manifest/list": [{"domain": x, "name": x.capitalize()} for x in sorted({e["platform"] for e in ents})],
                   "energy/get_prefs": {"energy_sources": [], "device_consumption": []},
                   "recorder/statistics_during_period": {i: stats(home, i, c) for i in c.get("statistic_ids", [])}}.get(c["type"], {})
            await ws.send_json({"id": c["id"], "type": "result", "success": True, "result": res})
        return ws

    a = web.Application(middlewares=[broken], client_max_size=2 ** 26)
    a.add_routes(r)
    return a


def stats(home, e, c):
    a, b = (datetime.fromisoformat(c[k]) for k in ("start_time", "end_time"))
    step, out, w = timedelta(minutes=5) if c["period"] == "5minute" else timedelta(hours=1), [], float(next((x["state"] for x in home.states() if x["entity_id"] == e), 0) or 0)
    a = max(a, datetime.now(UTC) - timedelta(days=10 if step.seconds == 300 else 60)).replace(minute=0, second=0, microsecond=0)
    while a < b:
        out.append({"start": int(a.timestamp() * 1000), "end": int((a + step).timestamp() * 1000), "mean": w})
        a += step
    return out


if __name__ == "__main__":
    web.run_app(app(Dom()), host="0.0.0.0", port=int(sys.argv[1]), print=None)
