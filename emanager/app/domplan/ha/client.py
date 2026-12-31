"""Minimalny klient REST API Home Assistant – bez zewnętrznych bibliotek.

Używa długoterminowego tokenu (Profil → Bezpieczeństwo → Tokeny o długim czasie życia).
Odczyt jest zawsze bezpieczny. Zapis do urządzeń (call_service) jest ZABLOKOWANY,
chyba że wywołujący wprost na to pozwoli – w trybie doradcy nigdy tego nie robimy.
Wyjątek: set_number() – pojedyncza wartość po naciśnięciu i potwierdzeniu „Zastosuj” przez użytkownika.
Jedyny zapis, jaki doradca wykonuje, to publikacja własnych czujników sensor.emanager_*
(POST /api/states), które nie sterują żadnym urządzeniem.
"""
from __future__ import annotations

import http.client
import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone


class HAError(RuntimeError):
    """transient: chwilowy brak połączenia (restart/aktualizacja HA lub Supervisora) – warto ponowić.
    safe_retry: zapytanie na pewno nie dotarło do HA (połączenie nie powstało) – wolno ponowić nawet zapis."""

    def __init__(self, msg: str, transient: bool = False, safe_retry: bool = False):
        super().__init__(msg)
        self.transient = transient
        self.safe_retry = safe_retry


def _is_refused(reason) -> bool:
    return isinstance(reason, ConnectionRefusedError) or getattr(reason, "errno", None) == 111


class HAClient:
    # Chwilowy brak połączenia (np. automatyczna aktualizacja Supervisora trwa ~20 s): ponów po 5, 10 i 20 s.
    RETRY_DELAYS = (5.0, 10.0, 20.0)
    # Gdy ponawianie już raz nie pomogło, przez tyle sekund kolejne zapytania nie czekają (HA na pewno leży).
    DOWN_HOLD_S = 60.0

    def __init__(self, url: str, token: str, timeout: float = 20.0):
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.retry_delays = self.RETRY_DELAYS
        self.on_retry = None                 # on_retry({"pl", "en"}) – spokojny wpis w dzienniku (to nie błąd)
        self._sleep = time.sleep
        self._down_until = 0.0

    # ---- niskopoziomowe ----------------------------------------------------
    def _req(self, method: str, path: str, body: dict | None = None, query: dict | None = None, **kw):
        """Zapytanie z ponawianiem przy CHWILOWYM braku połączenia. GET ponawiamy zawsze; zapis (POST) tylko,
        gdy połączenie w ogóle nie powstało (safe_retry) – wtedy na pewno nic się nie wykonało."""
        delays = () if time.monotonic() < self._down_until else self.retry_delays
        for attempt in range(len(delays) + 1):
            try:
                return self._req_once(method, path, body, query, **kw)
            except HAError as e:
                if not e.transient or (method != "GET" and not e.safe_retry):
                    raise
                if attempt >= len(delays):
                    self._down_until = time.monotonic() + self.DOWN_HOLD_S
                    raise
                wait = delays[attempt]
                if self.on_retry:
                    n = len(delays) + 1
                    self.on_retry({"pl": f"[eManager] Home Assistant chwilowo nie odpowiada – ponawiam za {wait:.0f} s "
                                         f"(próba {attempt + 2} z {n})",
                                   "en": f"[eManager] Home Assistant isn't answering for a moment – retrying in {wait:.0f} s "
                                         f"(attempt {attempt + 2} of {n})"})
                self._sleep(wait)

    def _req_once(self, method: str, path: str, body: dict | None = None, query: dict | None = None, timeout: float | None = None):
        q = ("?" + urllib.parse.urlencode(query, safe=",:")) if query else ""
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path + q, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            # 502/503: Supervisor nie dosięgnął HA Core (restart) – zapytanie nie zostało wykonane;
            # 504: przekroczony czas – HA mógł je jednak wykonać, więc zapisu wtedy nie ponawiamy
            raise HAError(f"HA {method} {path}: HTTP {e.code} {e.read()[:200]!r}",
                          transient=e.code in (502, 503, 504), safe_retry=e.code in (502, 503)) from e
        except urllib.error.URLError as e:
            refused = _is_refused(e.reason)
            dns = isinstance(e.reason, socket.gaierror)          # nazwa „supervisor” chwilowo nieznana (restart)
            reset = isinstance(e.reason, (ConnectionResetError, ConnectionAbortedError))
            raise HAError(f"HA {method} {path}: brak połączenia ({e.reason})",
                          transient=refused or dns or reset, safe_retry=refused or dns) from e
        except (ConnectionResetError, ConnectionAbortedError, http.client.RemoteDisconnected) as e:
            # połączenie zerwane w trakcie – odczyt można ponowić, zapis nie (mógł się wykonać)
            raise HAError(f"HA {method} {path}: połączenie przerwane ({e})", transient=True) from e
        return json.loads(raw) if raw else None

    # ---- odczyt --------------------------------------------------------------
    def ping(self) -> bool:
        return (self._req("GET", "/api/") or {}).get("message") == "API running."

    def states(self) -> dict[str, dict]:
        return {s["entity_id"]: s for s in self._req("GET", "/api/states")}

    def state(self, entity_id: str) -> dict:
        return self._req("GET", f"/api/states/{entity_id}")

    def history(self, entity_ids: list[str], start: datetime, end: datetime) -> dict[str, list[tuple[datetime, str]]]:
        """Historia stanów: {encja: [(czas, stan), ...]} posortowana rosnąco."""
        path = "/api/history/period/" + urllib.parse.quote(start.astimezone(timezone.utc).isoformat())
        res = self._req("GET", path, query={
            "filter_entity_id": ",".join(entity_ids),
            "end_time": end.astimezone(timezone.utc).isoformat(),
            "minimal_response": "", "no_attributes": "", "significant_changes_only": "0",
        }) or []
        out: dict[str, list[tuple[datetime, str]]] = {e: [] for e in entity_ids}
        for series in res:
            eid = None
            for row in series:
                eid = row.get("entity_id", eid)      # minimal_response: entity_id tylko w 1. wierszu
                ts = row.get("last_changed") or row.get("last_updated")
                if eid in out and ts:
                    out[eid].append((datetime.fromisoformat(ts.replace("Z", "+00:00")), row.get("state")))
        for v in out.values():
            v.sort(key=lambda x: x[0])
        return out

    def attribute_history(self, entity_id: str, attribute: str, start: datetime, end: datetime) -> list[tuple[datetime, object]]:
        """Historia jednego atrybutu (np. zachmurzenia z encji pogody): [(czas, wartość), ...]."""
        path = "/api/history/period/" + urllib.parse.quote(start.astimezone(timezone.utc).isoformat())
        res = self._req("GET", path, query={
            "filter_entity_id": entity_id,
            "end_time": end.astimezone(timezone.utc).isoformat(),
            "significant_changes_only": "0",
        }) or []
        out = []
        for series in res:
            for row in series:
                ts = row.get("last_updated") or row.get("last_changed")
                val = (row.get("attributes") or {}).get(attribute)
                if ts and val is not None:
                    out.append((datetime.fromisoformat(ts.replace("Z", "+00:00")), val))
        out.sort(key=lambda x: x[0])
        return out

    def forecasts(self, weather_entity: str, kind: str) -> list[dict]:
        """Prognoza pogody (hourly / daily) przez usługę weather.get_forecasts."""
        res = self._req("POST", "/api/services/weather/get_forecasts",
                        body={"entity_id": weather_entity, "type": kind},
                        query={"return_response": ""}) or {}
        resp = res.get("service_response", res)
        return (resp.get(weather_entity) or {}).get("forecast", [])

    # Akcje, które TYLKO ZWRACAJĄ dane (nic nie zmieniają w domu ani w HA) – jedyne dozwolone wywołania.
    READ_ONLY_SERVICES = {("weather", "get_forecasts"), ("forecast_solar", "get_forecast")}

    def read_service(self, domain: str, service: str, data: dict) -> dict:
        """Akcja „tylko odczyt” z odpowiedzią (np. godzinowa prognoza Forecast.Solar)."""
        if (domain, service) not in self.READ_ONLY_SERVICES:
            raise HAError(f"Akcja {domain}.{service} nie jest na liście „tylko odczyt”")
        res = self._req("POST", f"/api/services/{domain}/{service}", body=data, query={"return_response": ""}) or {}
        return res.get("service_response", res) if isinstance(res, dict) else {}

    def entry_diagnostics(self, entry_id: str) -> dict:
        """Diagnostyka wpisu integracji (tylko odczyt) – np. strefy taryfy z ustawień Energy Hub Poland."""
        if not entry_id or not all(c.isalnum() for c in entry_id):
            return {}
        res = self._req("GET", f"/api/diagnostics/config_entry/{entry_id}")
        return res if isinstance(res, dict) else {}

    def ws_url(self) -> str:
        """Adres WebSocket HA: przez Supervisora …/core/websocket, bezpośrednio …/api/websocket."""
        base = ("wss://" + self.url[8:]) if self.url.startswith("https://") else ("ws://" + self.url.split("://", 1)[-1])
        return base + ("/websocket" if base.endswith("/core") else "/api/websocket")

    def registry(self) -> dict[str, dict]:
        """Rejestr encji i urządzeń z HA (WebSocket, tylko odczyt): encja → {platforma, klucz, uid, urzadzenie,
        producent, model, klasa}. „klucz” (translation_key) i „uid” (unique_id) są stałe – nie zależą od języka HA
        ani od nazwy nadanej przez użytkownika, więc po nich rozpoznajemy, czym encja jest."""
        from .ws import ws_calls
        ents, devs = ws_calls(self.ws_url(), self.token, ["config/entity_registry/list", "config/device_registry/list"],
                              timeout=self.timeout)
        try:                                                 # pokoje tylko do odróżnienia dwóch takich samych urządzeń
            areas = {a.get("area_id"): a.get("name") for a in ws_calls(self.ws_url(), self.token, ["config/area_registry/list"], timeout=self.timeout)[0] or []}
        except Exception:  # noqa: BLE001
            areas = {}
        dmap = {d.get("id"): d for d in devs or [] if isinstance(d, dict)}
        out = {}
        for e in ents or []:
            if not isinstance(e, dict) or not e.get("entity_id"):
                continue
            d = dmap.get(e.get("device_id")) or {}
            uid = str(e.get("unique_id") or "")
            out[e["entity_id"]] = {"platforma": e.get("platform") or "", "klucz": e.get("translation_key") or "",
                                   "uid": uid, "urzadzenie": e.get("device_id") or "",
                                   "producent": d.get("manufacturer") or "", "model": d.get("model") or "",
                                   "nazwa_urz": d.get("name_by_user") or d.get("name") or "",
                                   "via": d.get("via_device_id") or "", "wpis": e.get("config_entry_id") or "",
                                   "sn": str(d.get("serial_number") or ""), "pokoj": areas.get(d.get("area_id")) or "",
                                   "klasa": e.get("original_device_class") or e.get("device_class") or ""}
        from .inverters import prepare
        return prepare(out)

    def integration_names(self) -> dict[str, str]:
        """domena → nazwa integracji tak, jak pokazuje ją Home Assistant. Tylko odczyt."""
        from .ws import ws_calls
        return {m["domain"]: m.get("name") or m["domain"] for m in ws_calls(self.ws_url(), self.token, ["manifest/list"], timeout=self.timeout)[0] or []
                if isinstance(m, dict) and m.get("domain")}

    def energy_roles(self) -> dict[str, list[str]]:
        """Co użytkownik sam wskazał w panelu Energia HA: rola → encje (moc sieci, paneli, baterii, domu, % baterii).
        To najlepsza klasyfikacja, bo zrobiona w HA – bez nazw i bez naszej listy kluczy. Tylko odczyt."""
        from .ws import ws_calls
        prefs = ws_calls(self.ws_url(), self.token, ["energy/get_prefs"], timeout=self.timeout)[0] or {}
        rows = prefs.get("energy_sources") or [s for k, v in prefs.items() if k.endswith("_sources") for s in (v or [])
                                               if s.setdefault("type", k[:-8])]
        role = {"grid": "moc_sieci_falownik", "solar": "moc_pv", "battery": "moc_baterii", "home": "zuzycie_domu"}
        out: dict[str, list[str]] = {}
        for s in rows:
            if not (r := role.get(s.get("type"))):
                continue
            cfg = s.get("rate_config") or s.get("power_config") or {}
            old = [p.get("stat_rate") for p in s.get("power") or []]
            for e in [s.get("stat_rate"), cfg.get("stat_rate"), cfg.get("stat_rate_inverted"), *old]:
                if e and "." in e and e not in out.setdefault(r, []):
                    out[r].append(e)
            if s.get("type") == "battery" and "." in (s.get("stat_soc") or ""):
                out.setdefault("bateria_procent", []).append(s["stat_soc"])
        return out

    def energy_devices(self) -> list[dict]:
        """„Pojedyncze urządzenia” z panelu Energia HA: {energia, moc, nazwa, nad} – nazwy i podrzędność nadane już przez użytkownika. Tylko odczyt."""
        from .ws import ws_calls
        prefs = ws_calls(self.ws_url(), self.token, ["energy/get_prefs"], timeout=self.timeout)[0] or {}
        return [{"energia": d.get("stat_consumption"), "moc": d.get("stat_rate"), "nazwa": d.get("name"), "nad": d.get("included_in_stat")}
                for d in prefs.get("device_consumption") or [] if isinstance(d, dict)]

    def statistics(self, ids: list[str], start: datetime, end: datetime, period: str) -> dict[str, list[dict]]:
        """Gotowe statystyki HA (średnia mocy w W, przyrost licznika w kWh) dla „5minute” albo „hour”. Tylko odczyt."""
        from .ws import ws_calls
        cmd = {"type": "recorder/statistics_during_period", "start_time": start.astimezone(timezone.utc).isoformat(), "end_time": end.astimezone(timezone.utc).isoformat(),
               "statistic_ids": ids, "period": period, "types": ["mean", "change"], "units": {"power": "W", "energy": "kWh"}}
        res = ws_calls(self.ws_url(), self.token, [cmd], timeout=max(60.0, self.timeout))[0] or {}
        return {i: res.get(i) or [] for i in ids}

    def platforms(self, domains: list[str]) -> dict[str, str]:
        """encja → integracja, dla wskazanych integracji (np. Zaptec z Marketplace). Nazwy encji bywają po polsku
        i bez nazwy marki („sensor.garaz_ladowarka_moc_ladowania”), a integracja zawsze jest ta sama. Tylko odczyt."""
        tpl = "{{ {" + ", ".join(f"'{d}': integration_entities('{d}')" for d in domains) + "} | tojson }}"
        res = self._req("POST", "/api/template", body={"template": tpl}) or {}
        return {e: d for d, ids in (res.items() if isinstance(res, dict) else []) for e in ids or []}

    def notify_services(self) -> list[str]:
        """Usługi powiadomień w HA (np. notify.mobile_app_telefon) – do wyboru w interfejsie."""
        res = self._req("GET", "/api/services") or []
        return sorted(f"notify.{s}" for d in res if d.get("domain") == "notify" for s in (d.get("services") or {})
                      if s not in ("notify", "send_message", "persistent_notification"))

    def notify(self, service: str, title: str, message: str, data: dict | None = None) -> None:
        """Wysłanie powiadomienia – WYŁĄCZNIE domena notify (to nie steruje żadnym urządzeniem)."""
        domain, _, name = service.partition(".")
        if domain != "notify" or not name or "/" in name:
            raise HAError(f"Dozwolone są tylko usługi powiadomień notify.*, nie {service}")
        self._req("POST", f"/api/services/notify/{name}", body={"title": title, "message": message, **({"data": data} if data else {})})

    def config_entries(self, domain: str) -> list[str]:
        """Identyfikatory wpisów integracji (np. każda połać dachu w Forecast.Solar)."""
        res = self._req("GET", "/api/config/config_entries/entry", query={"domain": domain}) or []
        return [e["entry_id"] for e in res if e.get("domain", domain) == domain and e.get("state", "loaded") == "loaded"]

    # ---- publikacja wyników doradcy (nie steruje urządzeniami) ---------------
    def publish(self, entity_id: str, state, attributes: dict) -> None:
        if not entity_id.startswith("sensor.emanager_"):
            raise HAError("Doradca publikuje wyłącznie czujniki sensor.emanager_*")
        self._req("POST", f"/api/states/{entity_id}", body={"state": state, "attributes": attributes})

    # ---- przycisk „Zastosuj”: zapis JEDNEJ wartości liczbowej, tylko po potwierdzeniu użytkownika ------------
    WRITE_DOMAINS = ("number", "input_number")

    def set_number(self, entity_id: str, value: float, *, confirmed: bool = False) -> None:
        """Ustaw wartość encji number.* / input_number.* (np. godzina startu TOU). Bez confirmed=True – odmowa:
        jedyna droga zapisu to przycisk „Zastosuj” potwierdzony przez użytkownika."""
        if not confirmed:
            raise HAError(f"Zapis bez potwierdzenia użytkownika zablokowany: {entity_id}")
        domain = entity_id.split(".", 1)[0]
        if domain not in self.WRITE_DOMAINS or "/" in entity_id:
            raise HAError(f"Można zapisywać tylko encje number.* / input_number.*, nie {entity_id}")
        v = int(value) if float(value).is_integer() else float(value)
        self._req("POST", f"/api/services/{domain}/set_value", body={"entity_id": entity_id, "value": v})

    # ---- Sterowanie grzałką (Eddi): przełączenie trybu select.*_operating_mode, tylko po potwierdzeniu ----
    SELECT_WRITE_SUFFIX = ("_operating_mode", "_operation_mode")

    def set_select(self, entity_id: str, option: str, *, confirmed: bool = False) -> None:
        """Ustaw opcję encji select.* trybu pracy grzałki (np. Eddi „Normal”/„Stopped”). Bez confirmed=True – odmowa.
        Dozwolone tylko encje select.*_operating_mode / _operation_mode (tryb myenergi Eddi) – nic innego nie sterujemy."""
        if not confirmed:
            raise HAError(f"Zapis bez potwierdzenia użytkownika zablokowany: {entity_id}")
        if not entity_id.startswith("select.") or "/" in entity_id or not entity_id.endswith(self.SELECT_WRITE_SUFFIX):
            raise HAError(f"Można ustawiać tylko tryb pracy grzałki (select.*_operating_mode), nie {entity_id}")
        self._req("POST", "/api/services/select/select_option", body={"entity_id": entity_id, "option": option})

    def boost_eddi(self, entity_id: str, minutes: int, *, confirmed: bool = False) -> None:
        """Dogrzanie wody prądem z sieci przez podaną liczbę minut (akcja integracji myenergi). Eddi samo kończy po tym czasie."""
        if not confirmed:
            raise HAError(f"Zapis bez potwierdzenia użytkownika zablokowany: {entity_id}")
        if not entity_id.startswith("select.") or "/" in entity_id or not entity_id.endswith(self.SELECT_WRITE_SUFFIX):
            raise HAError(f"To nie jest tryb pracy grzałki: {entity_id}")
        self._req("POST", "/api/services/myenergi/myenergi_eddi_boost",
                  body={"entity_id": entity_id, "target": "Heater 1", "time": max(1, min(240, int(minutes)))})

    # ---- Sterowanie falownikiem GivEnergy (GivTCP) ------------------------------------------------
    # GivTCP ma inny model niż Solis: zamiast godzin/minut i prądu – sloty czasowe (time/select „HH:MM:SS”),
    # docelowy SOC (number) i włącznik ładowania z sieci (switch albo tryb select). Zapis TYLKO tutaj, po
    # potwierdzeniu, i TYLKO do encji z „givtcp” w nazwie i dozwolonym końcu – nic innego nie ruszamy.
    GIVTCP_TIME_SUFFIX = ("_charge_start_time_slot_1", "_charge_end_time_slot_1", "_discharge_start_time_slot_1", "_discharge_end_time_slot_1")
    GIVTCP_NUM_SUFFIX = ("_target_soc", "_charge_target_soc", "_charge_target_soc_1", "_discharge_target_soc_1", "_battery_charge_rate", "_charge_rate")
    GIVTCP_SWITCH_SUFFIX = ("_enable_ac_charge", "_ac_charge", "_enable_charge_schedule", "_enable_charge_target", "_enable_charge")
    GIVTCP_MODE_SUFFIX = ("_mode", "_battery_power_mode", "_charge_control")

    def _givtcp_ok(self, entity_id: str, domain: str, suffix: tuple) -> None:
        if not entity_id.startswith(domain + ".") or "/" in entity_id:
            raise HAError(f"Zła domena encji GivTCP: {entity_id}")
        if "givtcp" not in entity_id.lower() or not entity_id.endswith(suffix):
            raise HAError(f"Można sterować tylko encjami GivTCP (ładowanie/SOC), nie {entity_id}")

    def set_givtcp(self, entity_id: str, value, *, confirmed: bool = False) -> None:
        """Zapis jednej encji sterującej GivTCP (slot czasu / docelowy SOC / włącznik / tryb). Bez confirmed – odmowa."""
        if not confirmed:
            raise HAError(f"Zapis bez potwierdzenia użytkownika zablokowany: {entity_id}")
        dom = entity_id.split(".", 1)[0]
        if dom == "time":
            self._givtcp_ok(entity_id, "time", self.GIVTCP_TIME_SUFFIX)
            self._req("POST", "/api/services/time/set_value", body={"entity_id": entity_id, "time": str(value)})
        elif dom == "select":
            self._givtcp_ok(entity_id, "select", self.GIVTCP_TIME_SUFFIX + self.GIVTCP_MODE_SUFFIX)
            self._req("POST", "/api/services/select/select_option", body={"entity_id": entity_id, "option": str(value)})
        elif dom in ("number", "input_number"):
            self._givtcp_ok(entity_id, dom, self.GIVTCP_NUM_SUFFIX)
            v = int(value) if float(value).is_integer() else float(value)
            self._req("POST", f"/api/services/{dom}/set_value", body={"entity_id": entity_id, "value": v})
        elif dom == "switch":
            self._givtcp_ok(entity_id, "switch", self.GIVTCP_SWITCH_SUFFIX)
            svc = "turn_on" if value in (True, "on", "On", 1, "1") else "turn_off"
            self._req("POST", f"/api/services/switch/{svc}", body={"entity_id": entity_id})
        else:
            raise HAError(f"Nieobsługiwana domena do sterowania GivTCP: {entity_id}")

    # ---- Sterowanie innymi falownikami (sterowniki.py) ---------------------------------------------------------
    # Tylko te akcje i tylko po potwierdzeniu. Encje wybiera sterownik WYŁĄCZNIE z falownika wskazanego przez
    # użytkownika (po stałych kluczach integracji), więc niczego poza falownikiem tu nie zmieniamy.
    INVERTER_CALLS = {("time", "set_value"), ("input_number", "set_value"), ("text", "set_value"), ("select", "select_option"), ("number", "set_value"), ("switch", "turn_on"),
                      ("switch", "turn_off"), ("button", "press"), ("huawei_solar", "forcible_charge_soc"),
                      ("huawei_solar", "stop_forcible_charge"), ("huawei_solar", "forcible_discharge_soc"),
                      ("input_number", "set_value"), ("foxess_modbus", "update_all_charge_periods"),
                      ("hanchuess", "fast_charge"), ("ep_cube", "force_charge"), ("ep_cube", "force_charge_stop"),
                      ("ep_cube", "force_export"), ("ep_cube", "force_export_stop")}

    def inverter_call(self, domain: str, service: str, data: dict, *, confirmed: bool = False, timeout: float | None = None) -> None:
        if not confirmed:
            raise HAError(f"Zapis bez potwierdzenia zablokowany: {domain}.{service}")
        if (domain, service) not in self.INVERTER_CALLS:
            raise HAError(f"Tej akcji eManager nie używa do sterowania falownikiem: {domain}.{service}")
        eid = str(data.get("entity_id") or "")
        if eid and ("/" in eid or eid.split(".", 1)[0] != domain):
            raise HAError(f"Zła encja dla {domain}.{service}: {eid}")
        self._req("POST", f"/api/services/{domain}/{service}", body=data, **({"timeout": timeout} if timeout else {}))

    # ---- Sterowanie pompą ciepła (pompa_ster.py): tylko temperatury zadane i cicha praca. Bez włączników, więc pompy nie da się stąd wyłączyć.
    # Quick Veto (Vaillant) to zmiana temperatury na kilka godzin, która sama wygasa. Klucz = akcja, wartość = domena encji i dozwolone pola.
    PUMP_CALLS = {("number", "set_value"): ("number", {"value"}), ("select", "select_option"): ("select", {"option"}),
                  ("climate", "set_temperature"): ("climate", {"temperature"}), ("water_heater", "set_temperature"): ("water_heater", {"temperature"}),
                  ("mypyllant", "set_quick_veto"): ("climate", {"temperature", "duration_hours"}), ("mypyllant", "cancel_quick_veto"): ("climate", set())}

    def pump_call(self, domain: str, service: str, data: dict, *, confirmed: bool = False) -> None:
        eid = str(data.get("entity_id") or "")
        kind, fields = self.PUMP_CALLS.get((domain, service)) or (None, set())
        if not confirmed or kind is None or "/" in eid or eid.split(".", 1)[0] != kind or set(data) - fields - {"entity_id"}:
            raise HAError(f"Tej akcji eManager nie używa do sterowania pompą: {domain}.{service} {eid}")
        self._req("POST", f"/api/services/{domain}/{service}", body=data)

    # ---- Sterowanie ładowarką samochodu przez jej integrację (ladowarki.py): tryb, limit prądu, wstrzymaj/wznów – tylko encje tej ładowarki
    CHARGER_CALLS = {("select", "select_option"), ("number", "set_value"), ("switch", "turn_on"), ("switch", "turn_off")}

    def charger_call(self, domain: str, service: str, data: dict, *, confirmed: bool = False) -> None:
        eid = str(data.get("entity_id") or "")
        if not confirmed or (domain, service) not in self.CHARGER_CALLS or "/" in eid or eid.split(".", 1)[0] != domain:
            raise HAError(f"Tej akcji eManager nie używa do sterowania ładowarką: {domain}.{service} {eid}")
        self._req("POST", f"/api/services/{domain}/{service}", body=data)

    def octopus_join(self, event_entity: str, code: str, *, confirmed: bool = False) -> None:
        """Zapis na sesję Power Down przez integrację Octopus Energy (octopus_dod.zapisz_sie). Jedyna rzecz, jaką eManager wysyła do Octopusa."""
        if not confirmed or not str(event_entity).startswith("event.") or "/" in event_entity or not code:
            raise HAError(f"Zapis na sesję zablokowany: {event_entity}")
        old = "saving_session" in event_entity
        self._req("POST", "/api/services/octopus_energy/" + ("join_octoplus_saving_session_event" if old else "join_octoplus_power_down_session_event"),
                  body={"entity_id": event_entity, "event_code": code})

    def logbook(self, message: str, entity_id: str | None = None) -> None:
        """Wpis w dzienniku HA (Logbook) – ślad zmiany widoczny też w historii encji. Nic nie steruje."""
        body = {"name": "eManager", "message": message}
        if entity_id:
            body["entity_id"] = entity_id
        self._req("POST", "/api/services/logbook/log", body=body)

    # ---- sterowanie (zablokowane w trybie doradcy) ---------------------------
    def call_service(self, domain: str, service: str, data: dict, *, allow_writes: bool = False):
        if not allow_writes:
            raise HAError(f"Zapis zablokowany (tryb doradcy): {domain}.{service} {data}")
        return self._req("POST", f"/api/services/{domain}/{service}", body=data)
