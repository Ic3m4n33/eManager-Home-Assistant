"""Minimalny klient REST API Home Assistant – bez zewnętrznych bibliotek.

Używa długoterminowego tokenu (Profil → Bezpieczeństwo → Tokeny o długim czasie życia).
Odczyt jest zawsze bezpieczny. Zapis do urządzeń (call_service) jest ZABLOKOWANY,
chyba że wywołujący wprost na to pozwoli – w trybie doradcy nigdy tego nie robimy.
Wyjątek: set_number() – pojedyncza wartość po naciśnięciu i potwierdzeniu „Zastosuj” przez użytkownika.
Jedyny zapis, jaki doradca wykonuje, to publikacja własnych czujników sensor.emanager_*
(POST /api/states), które nie sterują żadnym urządzeniem.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone


class HAError(RuntimeError):
    pass


class HAClient:
    def __init__(self, url: str, token: str, timeout: float = 20.0):
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout

    # ---- niskopoziomowe ----------------------------------------------------
    def _req(self, method: str, path: str, body: dict | None = None, query: dict | None = None):
        q = ("?" + urllib.parse.urlencode(query, safe=",:")) if query else ""
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path + q, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        })
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            raise HAError(f"HA {method} {path}: HTTP {e.code} {e.read()[:200]!r}") from e
        except urllib.error.URLError as e:
            raise HAError(f"HA {method} {path}: brak połączenia ({e.reason})") from e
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

    def notify_services(self) -> list[str]:
        """Usługi powiadomień w HA (np. notify.mobile_app_telefon) – do wyboru w interfejsie."""
        res = self._req("GET", "/api/services") or []
        return sorted(f"notify.{s}" for d in res if d.get("domain") == "notify" for s in (d.get("services") or {})
                      if s not in ("notify", "send_message", "persistent_notification"))

    def notify(self, service: str, title: str, message: str) -> None:
        """Wysłanie powiadomienia – WYŁĄCZNIE domena notify (to nie steruje żadnym urządzeniem)."""
        domain, _, name = service.partition(".")
        if domain != "notify" or not name or "/" in name:
            raise HAError(f"Dozwolone są tylko usługi powiadomień notify.*, nie {service}")
        self._req("POST", f"/api/services/notify/{name}", body={"title": title, "message": message})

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

    # ---- Sterowanie falownikiem GivEnergy (GivTCP) ------------------------------------------------
    # GivTCP ma inny model niż Solis: zamiast godzin/minut i prądu – sloty czasowe (time/select „HH:MM:SS”),
    # docelowy SOC (number) i włącznik ładowania z sieci (switch albo tryb select). Zapis TYLKO tutaj, po
    # potwierdzeniu, i TYLKO do encji z „givtcp” w nazwie i dozwolonym końcu – nic innego nie ruszamy.
    GIVTCP_TIME_SUFFIX = ("_charge_start_time_slot_1", "_charge_end_time_slot_1")
    GIVTCP_NUM_SUFFIX = ("_target_soc", "_charge_target_soc", "_charge_target_soc_1", "_battery_charge_rate", "_charge_rate")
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
