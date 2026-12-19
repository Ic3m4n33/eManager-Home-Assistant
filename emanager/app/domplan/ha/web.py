"""Serwer interfejsu (GUI) – tylko biblioteka standardowa Pythona.

W dodatku HA działa przez „ingress”: Home Assistant pokazuje stronę w swoim panelu
bocznym (także zdalnie), sam pilnuje logowania, a do nas łączy się wyłącznie jego
proxy (172.30.32.2). Dlatego przyjmujemy połączenia TYLKO z adresów z listy `allow`.

Adresy w stronie są względne („api/stan”), bo HA podaje ją pod ścieżką
/api/hassio_ingress/<token>/ – względne adresy trafiają zawsze we właściwe miejsce.
"""
from __future__ import annotations

import json
from datetime import datetime
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import devices as DV
from . import drivers as DRV

PAGE = Path(__file__).with_name("web") / "index.html"
WEB = Path(__file__).with_name("web")
# Pliki statyczne sceny 3D (0.34.0): tylko te z folderu web, tylko .js/.txt, bez wychodzenia poza folder.
# Lista ustalana raz przy starcie – adres spoza niej to 404 (żadnego czytania dowolnych ścieżek).
STATIC = {"/" + f.relative_to(WEB).as_posix(): f for f in WEB.rglob("*")
          if f.is_file() and f.suffix in (".js", ".txt")}
INGRESS_PROXY = ("172.30.32.2",)


def serve(store, runner, host: str = "0.0.0.0", port: int = 8099, allow=INGRESS_PROXY):
    page = PAGE.read_bytes()
    cache = {"t": 0.0, "states": None}
    cache_lock = threading.Lock()

    def ha_states(max_age=20.0):
        """Stany encji z HA (pamiętane 20 s). None = HA niedostępny."""
        if runner is None:
            return None
        with cache_lock:
            if cache["states"] is not None and time.monotonic() - cache["t"] < max_age:
                return cache["states"]
            try:
                cache["states"] = runner.client.states()
                cache["t"] = time.monotonic()
            except Exception:  # noqa: BLE001
                return cache["states"]
            return cache["states"]

    plat = {"t": -1e9, "v": {}}

    def ha_platforms() -> dict:
        """Rejestr encji z HA (integracja, stały klucz, urządzenie), pamiętany 5 min – wykrywanie urządzeń
        niezależne od języka i nazw. Gdy WebSocket niedostępny: sama integracja (szablon), a przy błędzie –
        ostatni znany rejestr."""
        if runner is None:
            return {}
        if time.monotonic() - plat["t"] > 300:
            try:
                plat["v"] = runner.client.registry()
            except Exception:  # noqa: BLE001
                try:
                    plat["v"] = plat["v"] or runner.client.platforms(DV.PLATFORMS)
                except Exception:  # noqa: BLE001
                    pass
            plat["t"] = time.monotonic()
            DRV.set_registry(plat["v"] if plat["v"] and isinstance(next(iter(plat["v"].values())), dict) else {})
        return plat["v"]

    trend = {"t": 0.0, "v": 0}

    def soc_trend(cfg) -> int:
        """Czy % baterii w ostatnich 20 min rośnie (+1), maleje (−1), czy stoi (0) – odświeżane co 2 min."""
        if time.monotonic() - trend["t"] < 120 or not cfg.entities.soc:
            return trend["v"]
        trend["t"] = time.monotonic()
        try:
            from datetime import datetime as _dt, timedelta as _td, timezone as _tz
            now = _dt.now(_tz.utc)
            rows = [float(v) for _, v in runner.client.history([cfg.entities.soc], now - _td(minutes=20), now)
                    .get(cfg.entities.soc, []) if v not in (None, "unknown", "unavailable")]
            trend["v"] = 0 if len(rows) < 2 or abs(rows[-1] - rows[0]) < 0.5 else (1 if rows[-1] > rows[0] else -1)
        except Exception:  # noqa: BLE001 – schemat ma działać także bez historii
            pass
        return trend["v"]

    def standing() -> float:
        try:
            return float(runner.cfg_factory().standing_pence or 0) if runner is not None else 0.0
        except Exception:  # noqa: BLE001
            return 0.0

    def history_view():
        from datetime import date as _date
        from . import reports as RP
        snap = store.snapshot() or {}
        today = _date.fromisoformat(str(snap.get("czas"))[:10]) if snap.get("czas") else _date.today()
        try:
            standing = float(runner.cfg_factory().standing_pence or 0) if runner is not None else 0.0
        except Exception:  # noqa: BLE001 – bez konfiguracji: koszt bez opłaty stałej
            standing = 0.0
        return RP.history(store.days_copy(), store.halves_copy(), standing, today)

    def flow_view():
        from . import flow as FL
        cfg = runner.cfg_factory()
        st = ha_states(max_age=4) or {}
        if not st:
            return {"blad": "ha"}
        inv = cfg.entities.inverter or {}
        auto = {}
        if not (inv.get("moc_baterii") and inv.get("moc_sieci_falownik")):
            # czujniki mocy baterii i sieci nie wskazane → poszukaj ich sam (sprawdzane bilansem energii)
            taken = {e for d in DV.all_devices(cfg, store.devices_copy()) for e in d["encje"].values() if e}
            ents = DV.entity_list(st, ha_platforms())
            found = DV.detect("falownik", DV.driver_for(ents), ents, taken)["encje"]
            names = {e["id"]: (e["id"] + " " + str(e["nazwa"])).lower() for e in ents}
            # tylko jednoznaczne nazwy (nie „power” z gniazdka pralki) – i tylko w parze, bo parę da się sprawdzić bilansem
            must = {"moc_baterii": ("bateri", "battery"), "moc_sieci_falownik": ("grid", "sieci", "siec_", "meter")}
            auto = {r: found.get(r) for r in must
                    if not inv.get(r) and found.get(r) and any(w in names.get(found[r], "") for w in must[r])}
            if len(auto) + sum(1 for r in must if inv.get(r)) < 2:
                auto = {}
        return FL.compute(st, cfg, DV.all_devices(cfg, store.devices_copy()), soc_trend(cfg), auto, now=runner.local_now())

    def devices_view():
        cfg = runner.cfg_factory()
        devs = DV.all_devices(cfg, store.devices_copy())
        states = ha_states() or {}
        from datetime import date as _date
        from . import pvsources as PV
        for d in devs:
            if d["id"] == "pogoda":
                roles = ("solcast_dzis", "solcast_jutro", "solcast_dzien_3")
                snap = store.snapshot() or {}
                today = _date.fromisoformat(str(snap.get("czas", ""))[:10]) if snap.get("czas") else _date.today()
                ents, auto = PV.resolve_main({i: d["encje"].get(r) for i, r in enumerate(roles)}, states, today)
                if auto:
                    d["encje"].update({r: ents[i] for i, r in enumerate(roles)})
                    d["auto"] = auto
        live = {}
        for d in devs:
            for eid in d["encje"].values():
                if eid and eid in states:
                    st = states[eid]
                    a = st.get("attributes") or {}
                    live[eid] = {"stan": st.get("state"), "jednostka": a.get("unit_of_measurement"),
                                 "nazwa": a.get("friendly_name") or eid, "zmiana": st.get("last_changed")}
        props = DV.suggest(DV.entity_list(states, ha_platforms()), devs) if states else []
        for pr in props:
            for eid in pr["encje"].values():
                if eid in states:
                    a = states[eid].get("attributes") or {}
                    live[eid] = {"stan": states[eid].get("state"), "jednostka": a.get("unit_of_measurement"),
                                 "nazwa": a.get("friendly_name") or eid, "zmiana": states[eid].get("last_changed")}
        from .capacity import from_entities
        cap = ((store.snapshot() or {}).get("pojemnosc_wykryta")) or (from_entities(states) if states else None)
        # kandydaci cen Octopus: encje zdarzeń integracji (import + eksport „current_day_rates”) do wyboru w taryfie
        octo = {"import": [], "eksport": []}
        for eid in states:
            if eid.startswith("event.octopus_energy_electricity_") and eid.endswith("current_day_rates") and "previous" not in eid and "next" not in eid:
                (octo["eksport"] if "export" in eid else octo["import"]).append(eid)
        octo = {k: sorted(v) for k, v in octo.items()}
        return {"katalog": DV.catalog_for_ui(), "urzadzenia": devs, "stany": live, "ha": states != {}, "propozycje": props,
                "octopus": octo,
                "pojemnosc": cap}

    class H(BaseHTTPRequestHandler):
        server_version = "eManager"

        def log_message(self, *a):          # bez zaśmiecania dziennika dodatku
            pass

        def _ok_client(self) -> bool:
            if allow and self.client_address[0] not in allow:
                self._send(403, b"Forbidden", "text/plain")
                return False
            return True

        def _send(self, code, body: bytes, ctype="application/json; charset=utf-8", filename: str | None = None,
                  cache: str = "no-store"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            if filename:                          # plik do pobrania (eksport)
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode())

        def do_GET(self):
            if not self._ok_client():
                return
            path = urlparse(self.path).path.rstrip("/") or "/"
            if path in ("/", "/index.html"):
                return self._send(200, page, "text/html; charset=utf-8")
            if path in STATIC:                    # scena 3D: biblioteka (vendor/…) i em3d.js
                f = STATIC[path]
                ct = "text/javascript; charset=utf-8" if f.suffix == ".js" else "text/plain; charset=utf-8"
                # biblioteka się nie zmienia – pamięć podręczna na dobę; em3d.js zmienia się z wersją dodatku
                return self._send(200, f.read_bytes(), ct, cache="max-age=86400" if "/vendor/" in path else "no-cache")
            if path == "/api/stan":
                return self._json({"status": store.status(), "wynik": store.snapshot()})
            if path == "/api/historia":
                return self._json(list(reversed(store.history_list())))
            if path == "/api/dziennik":
                return self._json(store.log_list())
            if path in ("/api/eksport", "/api/eksport-dni.csv", "/api/eksport-polgodziny.csv"):
                from urllib.parse import parse_qs

                from . import export as EX
                lang = "en" if (parse_qs(urlparse(self.path).query).get("lang") or ["pl"])[0] == "en" else "pl"
                today = (str((store.snapshot() or {}).get("czas") or "")[:10]) or "dane"
                en = lang == "en"                     # nazwa pliku i zawartość w języku interfejsu
                if path.endswith("dni.csv"):
                    return self._send(200, EX.days_csv(store, standing(), lang).encode("utf-8-sig"), "text/csv; charset=utf-8",
                                      f"emanager-{'days' if en else 'dni'}-{today}.csv")
                if path.endswith("polgodziny.csv"):
                    return self._send(200, EX.halves_csv(store, lang).encode("utf-8-sig"), "text/csv; charset=utf-8",
                                      f"emanager-{'half-hours' if en else 'polgodziny'}-{today}.csv")
                cfg = None
                try:
                    cfg = runner.cfg_factory() if runner is not None else None
                except Exception:  # noqa: BLE001
                    pass
                body = json.dumps(EX.bundle(store, cfg, lang), ensure_ascii=False, indent=1, default=str).encode()
                return self._send(200, body, "application/json; charset=utf-8", f"emanager-{'export' if en else 'eksport'}-{today}.json")
            if path == "/api/wykres":                 # karta Historia: wszystkie dni + półgodziny (tylko na żądanie)
                return self._json(history_view())
            if path == "/api/sterowanie":             # tryb pracy, przełączniki urządzeń, dziennik próby
                tr_ = store.trial_copy()
                for x in tr_:
                    x.pop("sig", None)
                return self._json({"ustawienia": store.control_copy(), "proba": list(reversed(tr_))[:100],
                                   "zapisy": list(reversed(store.writes_copy()))[:100]})
            if path == "/api/diagnostyka":
                from datetime import datetime as _dt

                from . import diagnostics as DG
                if runner is None:
                    return self._json({"kontrole": [], "problemy": []})
                cfg = runner.cfg_factory()
                try:
                    fl = flow_view()
                except Exception:  # noqa: BLE001
                    fl = None
                devs = DV.all_devices(cfg, store.devices_copy())
                return self._json(DG.checks(store, cfg, devs, DV.catalog_for_ui(), ha_states(), fl, _dt.now().astimezone()))
            if path == "/api/urzadzenia":
                if runner is None:
                    return self._json({"blad": "brak"}, 503)
                return self._json(devices_view())
            if path == "/api/przeplyw":
                if runner is None:
                    return self._json({"blad": "brak"}, 503)
                return self._json(flow_view())
            if path == "/api/powiadomienia":
                from . import notify as NT
                uslugi = []
                try:
                    uslugi = runner.client.notify_services() if runner else []
                except Exception:  # noqa: BLE001
                    pass
                return self._json({"uslugi": uslugi, "ustawienia": {**NT.DEFAULTS, **store.notify, "uslugi": NT.targets(store.notify)}})
            if path == "/api/encje":
                st = ha_states()
                return self._json(DV.entity_list(st, ha_platforms()) if st else [])
            if path == "/api/kopia":                  # Kopia zapasowa: pobierz cały stan jako plik (przenosiny bez terminala)
                body = json.dumps(store.export_bundle(), ensure_ascii=False).encode()
                fname = "emanager-backup-" + datetime.now().strftime("%Y-%m-%d") + ".json"
                return self._send(200, body, filename=fname)
            if path == "/api/debug":                  # Log do debugowania: wersja, tryb, urządzenia, błąd, wpisy (bez tokenu)
                body = json.dumps(store.debug_bundle(), ensure_ascii=False, indent=2).encode()
                fname = "emanager-debug-" + datetime.now().strftime("%Y-%m-%d-%H%M") + ".json"
                return self._send(200, body, filename=fname)
            return self._json({"blad": "nie ma takiej strony"}, 404)

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 65536:
                raise DV.DeviceError("Za duże zapytanie", "Request too large")
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                raise DV.DeviceError("Złe dane", "Bad data") from None

        def do_POST(self):
            if not self._ok_client():
                return
            path = urlparse(self.path).path.rstrip("/")
            if path.startswith("/api/urzadzenia") or path == "/api/wykryj":
                if runner is None:
                    return self._json({"blad": "brak"}, 503)
                try:
                    body = self._body()
                    st = ha_states(max_age=5)
                    if path == "/api/wykryj":
                        taken = {e for d in DV.all_devices(runner.cfg_factory(), store.devices_copy())
                                 for e in d["encje"].values() if e and d.get("id") != body.get("id")}
                        kat = body.get("kategoria")
                        if kat not in DV.CATALOG:
                            return self._json({"encje": {}, "kandydaci": {}})
                        res = DV.detect(kat, body.get("marka"), DV.entity_list(st or {}, ha_platforms()), taken)
                        # prognozy słońca rozpoznajemy po ZAWARTOŚCI (nazwy encji zależą od języka HA)
                        roles = {"pogoda": ("solcast_dzis", "solcast_jutro", "solcast_dzien_3"),
                                 "prognoza_pv": ("pv_dzis", "pv_jutro", "pv_dzien_3")}.get(kat)
                        if roles and st:
                            from datetime import date as _date
                            from . import pvsources as PV
                            snap = store.snapshot() or {}
                            today = _date.fromisoformat(snap["czas"][:10]) if snap.get("czas") else _date.today()
                            kind = "openmeteo" if body.get("marka") in ("openmeteo", "forecastsolar") else "solcast"
                            found = PV.by_offset(PV.discover(st, kind), today)
                            for i, role in enumerate(roles):
                                e = found.get(i)
                                if e and (kat == "pogoda" or e not in taken):
                                    res["encje"][role] = e
                                    res["kandydaci"][role] = [e] + [x for x in res["kandydaci"].get(role, []) if x != e]
                        return self._json(res)
                    if path == "/api/urzadzenia/usun":
                        old = store.devices_copy()
                        planned = any(d.get("id") == str(body.get("id")) and DV.CATALOG.get(d.get("kategoria"), {}).get("planned")
                                      for d in old.get("dodatkowe", []))
                        store.set_devices(DV.remove_device(old, str(body.get("id"))), planned)
                        if planned:
                            store.wake.set()              # usunięto źródło prognozy → przelicz plan
                        return self._json({"ok": True, "przelicz": planned})
                    if path == "/api/urzadzenia":
                        ov, core = DV.save_device(store.devices_copy(), body, set(st) if st else None)
                        store.set_devices(ov, core)
                        if core:
                            store.wake.set()              # rdzeń zmieniony → przelicz plan od razu
                        return self._json({"ok": True, "przelicz": core})
                except DV.DeviceError as e:
                    return self._json({"ok": False, "blad": e.msg}, 400)
            if path in ("/api/powiadomienia", "/api/powiadomienia/test"):
                from . import notify as NT
                try:
                    body = self._body()
                except DV.DeviceError as e:
                    return self._json({"ok": False, "blad": e.msg}, 400)
                if path.endswith("/test"):
                    usl = NT.targets(body) or NT.targets(store.notify)
                    if not usl:
                        return self._json({"ok": False, "blad": "notify.*"}, 400)
                    title, msg = NT.test_message(runner.cfg.lang if runner else "pl")
                    bad = []
                    for svc in usl:                       # test na każdy wybrany telefon
                        try:
                            runner.client.notify(svc, title, msg)
                        except Exception as e:  # noqa: BLE001
                            bad.append(f"{svc}: {str(e)[:120]}")
                    return self._json({"ok": not bad, "wyslano": len(usl) - len(bad), "blad": "; ".join(bad) or None},
                                      200 if not bad else 400)
                clean = {k: body.get(k, v) for k, v in NT.DEFAULTS.items()}
                raw = body.get("uslugi")
                if raw is not None and (not isinstance(raw, list) or any(not str(x).startswith("notify.") for x in raw)):
                    return self._json({"ok": False, "blad": "notify.*"}, 400)
                clean["uslugi"] = NT.targets(body)
                if clean.get("zmiany_czest") not in NT.CZEST:
                    clean["zmiany_czest"] = "kazda"
                store.set_notify(clean)
                return self._json({"ok": True})
            if path == "/api/ev":                    # „Ładuj teraz” / „Wróć do taniego okna”
                from . import ev as EV
                body = self._body()
                now = runner.local_now() if runner is not None else datetime.now()
                EV.charge_now(store, bool(body.get("teraz")), now)
                return self._json({"ok": True, "ev": store.status().get("ev")})
            if path == "/api/zastosuj":              # przycisk „Zastosuj” – zapis do falownika PO potwierdzeniu
                if runner is None:
                    return self._json({"ok": False, "blad": {"pl": "Brak połączenia z Home Assistant.", "en": "No Home Assistant connection."}}, 503)
                from . import apply as AP
                try:
                    body = self._body()
                    if body.get("potwierdzam") is not True:
                        raise AP.ApplyError("Brak potwierdzenia.", "Not confirmed.")
                    cfg = runner.cfg_factory()
                    from .drivers import can_write
                    if not can_write(getattr(cfg, "inverter_brand", None)):
                        raise AP.ApplyError("Tego falownika eManager jeszcze nie ustawia – zmień ustawienia w aplikacji falownika "
                                            "(eManager pokazuje, co i na ile).",
                                            "eManager can't set this inverter yet – change the settings in the inverter's app "
                                            "(eManager shows what to set).", 403)
                    entry = AP.apply(runner.client, store, dict(cfg.entities.inverter or {}), store.snapshot(), body.get("czas"),
                                     now=runner.local_now())
                except AP.ApplyError as e:
                    return self._json({"ok": False, "blad": e.msg}, e.code)
                except DV.DeviceError as e:
                    return self._json({"ok": False, "blad": e.msg}, 400)
                return self._json({"ok": entry["wynik"] != "blad", "zapis": entry})
            if path == "/api/sterowanie":
                try:
                    body = self._body()
                except DV.DeviceError as e:
                    return self._json({"ok": False, "blad": e.msg}, 400)
                from .store import CONTROL_DEVICES, MODES
                mode = body.get("tryb")
                if mode not in MODES:
                    return self._json({"ok": False, "blad": {"pl": "Nieznany tryb.", "en": "Unknown mode."}}, 400)
                if mode == "sterowanie" and store.control.get("tryb") != "sterowanie" and body.get("potwierdzam") is not True:
                    # włączenie zmian automatycznych – tylko świadomie (potwierdzenie w interfejsie)
                    return self._json({"ok": False, "blad": {"pl": "Sterowanie trzeba potwierdzić.",
                                                             "en": "Control has to be confirmed."}}, 400)
                dev = {k: bool((body.get("urzadzenia") or {}).get(k, v)) for k, v in CONTROL_DEVICES.items()}
                dev["ciepla_woda"] = False                # Eddi – jeszcze nie
                from .store import INTERVALS
                iv, lim = body.get("interwal_min"), body.get("limit_dzienny")
                store.set_control({"tryb": mode, "urzadzenia": dev, "debug": bool(body.get("debug")),
                                   "interwal_min": iv if iv in INTERVALS else None,
                                   "przycisk": body.get("przycisk", True) is not False,
                                   "limit_dzienny": lim if lim in (2, 4, 6) else 4,
                                   "auto_prad": body.get("auto_prad", True) is not False,
                                   "auto_okno": body.get("auto_okno", True) is not False})
                store.wake.set()                      # nowy odstęp / tryb – przelicz od razu
                return self._json({"ok": True})
            if path == "/api/wyczysc":            # wyczyść błędy i sprawdź wszystko od nowa
                n = store.clear_errors()
                if runner is not None and not store.running:
                    store.wake.set()
                return self._json({"ok": True, "usuniete": n})
            if path == "/api/przelicz":
                if store.running:
                    return self._json({"ok": False, "powod": "trwa"})
                if runner is not None:
                    store.wake.set()              # pętla obliczeń rusza od razu
                return self._json({"ok": True})
            if path == "/api/kopia/przywroc":        # Kopia zapasowa: wgraj plik i przeładuj stan
                n = int(self.headers.get("Content-Length") or 0)
                if n > 16 * 1024 * 1024:             # kopia bywa duża (historia, raporty) – do 16 MiB
                    return self._json({"ok": False, "blad": {"pl": "Plik za duży (>16 MB).", "en": "File too large (>16 MB)."}}, 413)
                try:
                    data = json.loads(self.rfile.read(n) or b"{}")
                    restored = store.import_bundle(data)
                except ValueError as ex:
                    return self._json({"ok": False, "blad": {"pl": f"Nie wczytano kopii: {ex}", "en": f"Couldn't read the backup: {ex}"}}, 400)
                if runner is not None:
                    store.wake.set()                 # przelicz plan na przywróconych danych
                return self._json({"ok": True, "pliki": restored, "ile": len(restored)})
            return self._json({"blad": "nie ma takiej strony"}, 404)

    srv = ThreadingHTTPServer((host, port), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True, name="emanager-www").start()
    return srv
