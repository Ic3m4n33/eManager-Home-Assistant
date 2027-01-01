"""Serwer interfejsu (GUI) – tylko biblioteka standardowa Pythona.

W dodatku HA działa przez „ingress”: Home Assistant pokazuje stronę w swoim panelu
bocznym (także zdalnie), sam pilnuje logowania, a do nas łączy się wyłącznie jego
proxy (172.30.32.2). Dlatego przyjmujemy połączenia TYLKO z adresów z listy `allow`.

Adresy w stronie są względne („api/stan”), bo HA podaje ją pod ścieżką
/api/hassio_ingress/<token>/ – względne adresy trafiają zawsze we właściwe miejsce.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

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
            try:
                DRV.set_energy(runner.client.energy_roles())
            except Exception:  # noqa: BLE001 – brak panelu Energia to nie błąd
                pass
            plat["t"] = time.monotonic()
            DRV.set_registry(plat["v"] if plat["v"] and isinstance(next(iter(plat["v"].values())), dict) else {})
        return plat["v"]

    trend = {"t": 0.0, "v": 0}
    names_cache = {"v": None}                                # nazwy integracji (manifest) – raz na uruchomienie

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

    def connections_view():
        """Krok „Jak łączysz się z falownikiem?”: integracje z tego domu i ich falowniki (świeżo z HA, nic nie zapisuje)."""
        from .inverters import connections, search_list
        plat["t"] = -1e9
        ents = DV.entity_list(ha_states(max_age=0) or {}, ha_platforms())
        try:
            names = runner.client.integration_names()
        except Exception:  # noqa: BLE001 – bez nazw: domena integracji
            names = {}
        return {"rejestr": any(e["platforma"] for e in ents), "polaczenia": connections(ents, names),
                "urzadzenia": [u | {"integracja_nazwa": names.get(u["integracja"], u["integracja"])} for u in search_list(ents)]}

    wiz = {"col": None, "ids": None}

    def wizard_view():
        """Kreator, krok 1: co znaleziono w tym domu (nic nie zapisuje)."""
        from . import verify as VF
        plat["t"] = -1e9                                     # „Szukaj ponownie” ma widzieć świeżo dodaną integrację
        st = ha_states(max_age=0) or {}
        ents = DV.entity_list(st, ha_platforms())
        cfg = runner.cfg_factory()
        devs = {d["id"]: d for d in DV.all_devices(cfg, store.devices_copy()) if d.get("rdzen")}
        from .live import setup_missing
        miss = setup_missing(cfg)
        out = {"ha": bool(st), "brakuje": miss}
        inv = devs["falownik"]
        ready = "falownik" not in miss
        brand = inv.get("marka") if ready else DV.driver_for(ents)
        from .inverters import find, public
        units = find(ents)
        res = DV.detect("falownik", brand, ents, set(), used=[v for v in (inv["encje"] or {}).values() if v])
        # kilka falowników (także różnych marek): niczego nie wybieramy za użytkownika
        if not ready and len(units) > 1:
            res = {"encje": {}, "kandydaci": {}, "stan": "wybierz"}
        # poza głównymi odczytami bierzemy tylko PEWNE trafienia (wzorzec integracji) – użytkownik ich tu nie widzi
        sure = {k: v for k, v in res["encje"].items()
                if v and ("stan" in res or k in ("bateria_procent", "moc_pv", "zuzycie_domu") or DRV.pattern_bonus(brand, k, v) > 0)}
        # moc baterii i sieci u nieznanego falownika: tylko, gdy nazwa naprawdę o nich mówi (nie „power” z lodówki);
        # inaczej szuka ich bilans energii w następnym kroku
        names = {x["id"]: DV._text(x) for x in ents}
        for k, ws in (("moc_baterii", ("bat", "akku", "accu", "speicher")), ("moc_sieci_falownik", ("grid", "siec", "sieci", "netz", "meter", "licznik"))):
            v = res["encje"].get(k)
            if v and k not in sure and any(w in names.get(v, "") for w in ws):
                sure[k] = v
        e = {**sure, **{k: v for k, v in (inv["encje"] or {}).items() if v}}
        out["falownik"] = {"marka": brand, "encje": e, "kandydaci": {r: res["kandydaci"].get(r, [])[:12] for r in DV.INV_ROLES},
                           "parametry": inv["parametry"], "nazwa": inv.get("nazwa"), "jest": ready,
                           "stan": res.get("stan"), "jednostka": res.get("jednostka"), "falowniki": [public(u) for u in units],
                           "komplet": all(e.get(r) for r in ("bateria_procent", "moc_pv", "zuzycie_domu"))}
        wx = devs["pogoda"]
        good = [x["id"] for x in ents if x["domena"] == "weather"]
        hourly = [x for x in good if int((st[x].get("attributes") or {}).get("supported_features") or 0) & 2]
        w = wx["encje"].get("pogoda") or (hourly or good or [None])[0]
        from datetime import date as _date
        from . import pvsources as PV
        pr = {}
        for kind in ("solcast", "openmeteo"):
            found = PV.by_offset(PV.discover(st, kind), _date.fromisoformat(runner.local_now().date().isoformat())) if st else {}
            if found.get(0) or found.get(1):
                pr = {"zrodlo": kind, "encje": {r: found.get(i) for i, r in enumerate(("solcast_dzis", "solcast_jutro", "solcast_dzien_3"))}}
                break
        temp = DV.detect("pogoda", "inny", ents, set())["encje"].get("temperatura_zewnetrzna")
        out["pogoda"] = {"encje": {"temperatura_zewnetrzna": temp, **(pr.get("encje") or {}), **{k: v for k, v in wx["encje"].items() if v}, "pogoda": w},
                         "marka": wx.get("marka") if "pogoda" not in miss else (pr.get("zrodlo") or "met"), "do_wyboru": hourly or good,
                         "slonce": pr.get("zrodlo"), "jest": "pogoda" not in miss, "parametry": wx["parametry"], "nazwa": wx.get("nazwa")}
        try:
            hc = runner.client._req("GET", "/api/config") or {}
        except Exception:  # noqa: BLE001
            hc = {}
        out["waluta"], out["kraj"] = hc.get("currency"), hc.get("country")
        return out

    def wizard_check(body: dict):
        """Kreator, krok 2: jeden odczyt + wszystkie dowody zebrane do tej pory. Wołane co kilka sekund."""
        from . import verify as VF
        st = ha_states(max_age=2) or {}
        encje = {str(k): str(v) for k, v in (body.get("encje") or {}).items() if v and k in DV.ROLES}
        cands = {r: [str(x) for x in (body.get("kandydaci") or {}).get(r, [])][:12] for r in VF.CORE}
        ids = tuple(encje.get(r) for r in VF.CORE)
        if wiz["col"] is None or body.get("nowy"):
            wiz["col"], wiz["ids"] = VF.Collector(), ids
        c, now = wiz["col"], datetime.now()
        # nowy odczyt liczy się, gdy zmienił się któryś z czujników ALBO kandydatów (przy szukaniu lepszego zestawu)
        c.add(st, ids)
        if body.get("czajnik"):
            c.kettle_start(st, now)
        k = c.kettle_check(st, encje, now)
        bal = VF.balance(list(c.samples), encje)
        proofs = {VF.key(r, encje[r]): "bilans" for r in bal["potwierdza"]}
        if k and k.get("stan") == "ok":
            proofs.update({VF.key(r, encje[r]): "czajnik" for r in k["potwierdza"] if encje.get(r)})
        store.verify_add(proofs, now)
        fix = VF.better_set(list(c.samples), encje, cands) if bal["stan"] in ("zle", "brak") else None
        dev = {"id": "falownik", "kategoria": "falownik", "rdzen": True, "encje": encje}
        q = VF._four(VF.powers(st), encje)
        batt = None
        if q:                                               # kierunek baterii z bilansu – do pytania „czy tak jest?”
            batt = round(q[2] * VF._fits(*q)[2][0])
        show = set(encje.values()) | set((fix or {}).values()) | set((k or {}).get("czujniki") or [])
        return {"wynik": VF.verdict(dev, st, store.verify_copy(), bal), "bilans": bal, "zamiana": fix, "czajnik": k,
                "bateria_w": batt, "stany": {i: _live(st, i) for i in show if i in st}}

    def _live(st: dict, eid: str) -> dict:
        a = st[eid].get("attributes") or {}
        return {"stan": st[eid].get("state"), "temp": a.get("current_temperature"), "jednostka": a.get("unit_of_measurement"), "nazwa": a.get("friendly_name") or eid}

    def heating_view():
        """Ogrzewanie NA ŻYWO: te same stany HA, które apka i tak ma w pamięci (najwyżej co 15 s jedno zapytanie
        dla wszystkich otwartych stron). Tylko odczyt – plan i sterowanie z tego nie korzystają."""
        from . import heating as HE
        st = ha_states(max_age=15)
        if not st:
            return {"ha": False}
        age = time.monotonic() - cache["t"]                   # HA nie odpowiada → stary odczyt nie udaje świeżego
        if age > 90:
            return {"ha": False}
        return {"ha": True, "ogrzewanie": HE.overview(st, DV.all_devices(runner.cfg_factory(), store.devices_copy()))}

    def verify_view():
        """Wynik sprawdzenia wszystkich podłączonych urządzeń (po dodaniu i na kartach)."""
        from . import verify as VF
        st = ha_states(max_age=4) or {}
        if not st:
            return {"ha": False, "urzadzenia": []}
        devs = DV.all_devices(runner.cfg_factory(), store.devices_copy())
        pr, out = store.verify_copy(), []
        for d in devs:
            if d["kategoria"] in ("taryfa", "obwody"):
                continue
            bal = VF.balance(list(runner.collector.samples), d.get("razem") or d["encje"]) if d["kategoria"] == "falownik" else None
            out.append(VF.verdict(d, st, pr, bal))
        ck = store.clock_copy().get("stan")
        from .clock import message
        return {"ha": True, "urzadzenia": out, "zegar": message(ck, st) if ck and ck.get("zle") else None}

    def standing() -> float:
        try:
            return float(runner.cfg_factory().standing_pence or 0) if runner is not None else 0.0
        except Exception:  # noqa: BLE001
            return 0.0

    energia = {"t": -1e9, "v": []}

    def circuits_view(fresh: bool = False, every: bool = False):
        """Mierniki obwodów znalezione w HA (propozycje do zatwierdzenia) z bieżącym odczytem."""
        from . import obwody as OB
        st = ha_states(max_age=5) or {}
        if fresh:
            plat["t"] = energia["t"] = -1e9                    # świeżo dodany miernik ma być widoczny od razu
        reg = ha_platforms()
        if time.monotonic() - energia["t"] > 300:
            try:
                energia["v"] = runner.client.energy_devices() or []
            except Exception:  # noqa: BLE001 – brak panelu Energia to nie błąd
                energia["v"] = []
            energia["t"] = time.monotonic()
        ents, devs = DV.entity_list(st, reg), DV.all_devices(runner.cfg_factory(), store.devices_copy(), True)
        hit = OB.find(ents, devs, energia["v"]) if st else []
        return (hit, OB.others(ents, devs, hit)) if every else hit

    def history_view():
        from datetime import date as _date
        from . import reports as RP
        snap = store.snapshot() or {}
        today = _date.fromisoformat(str(snap.get("czas"))[:10]) if snap.get("czas") else _date.today()
        try:
            standing = float(runner.cfg_factory().standing_pence or 0) if runner is not None else 0.0
        except Exception:  # noqa: BLE001 – bez konfiguracji: koszt bez opłaty stałej
            standing = 0.0
        try:
            cap = float(runner.cfg_factory().battery_kwh or 0) if runner is not None else 0.0
        except Exception:  # noqa: BLE001
            cap = 0.0
        out = RP.history(store.days_copy(), store.halves_copy(), standing, today)
        from . import obwody as OB
        out["obwody"] = OB.view(store, dod) if OB.devices_row(dod := store.devices_copy().get("dodatkowe", [])) else None
        out["pojemnosc_kwh"] = cap or None          # do szacunku poboru i oddawania co pół godziny (zmiana % baterii → kWh)
        return out

    def tariff_now():
        """Obecna taryfa w postaci formularza: od niej najłatwiej zacząć wpisywanie innej."""
        try:
            c = runner.cfg_factory()
        except Exception:  # noqa: BLE001 – bez konfiguracji: pusty formularz
            return None
        return {"stawki": [{"od": r.start.strftime("%H:%M"), "do": r.end.strftime("%H:%M"), "pensy": r.pence, **({"dni": r.days} if r.days != "all" else {}),
                            **({"miesiace": list(r.months)} if r.months else {})} for r in c.tariff.import_rates], "eksport": c.tariff.export_pence, "stala": c.standing_pence or 0,
                "polgodzinna": c.tariff.is_half_hourly, "pv_kwp": c.pv_kwp, "bateria_kwh": c.battery_kwh}

    def flow_view():
        from . import flow as FL
        cfg = runner.cfg_factory()
        st = ha_states(max_age=4) or {}
        if not st:
            return {"blad": "ha"}
        return FL.compute(st, cfg, DV.all_devices(cfg, store.devices_copy()), soc_trend(cfg), now=runner.local_now())

    def devices_view():
        cfg = runner.cfg_factory()
        devs = DV.all_devices(cfg, store.devices_copy(), True)
        states = ha_states() or {}
        ctl = store.control_copy()
        for d in devs:
            d["udzial"] = DV.involvement(d, ctl)                 # napis na karcie: steruje / może / w planie / podgląd
        live = {}
        for d in devs:
            for eid in d["encje"].values():
                if eid and eid in states:
                    st = states[eid]
                    a = st.get("attributes") or {}
                    live[eid] = {"stan": st.get("state"), "temp": a.get("current_temperature"), "jednostka": a.get("unit_of_measurement"),
                                 "nazwa": a.get("friendly_name") or eid, "zmiana": st.get("last_changed")}
        props = DV.suggest(DV.entity_list(states, ha_platforms()), devs) if states else []
        for pr in props:
            for eid in pr["encje"].values():
                if eid in states:
                    a = states[eid].get("attributes") or {}
                    live[eid] = {"stan": states[eid].get("state"), "temp": a.get("current_temperature"), "jednostka": a.get("unit_of_measurement"),
                                 "nazwa": a.get("friendly_name") or eid, "zmiana": states[eid].get("last_changed")}
        from .capacity import from_entities
        cap = ((store.snapshot() or {}).get("pojemnosc_wykryta")) or (from_entities(states) if states else None)
        # kandydaci cen Octopus: encje zdarzeń integracji (import + eksport „current_day_rates”) do wyboru w taryfie
        from . import ceny as CN                             # integracje z cenami (Octopus, RCE, ENTSO-e, Nord Pool, Energy Hub…)
        reg = ha_platforms() if runner is not None else {}
        reg = reg if reg and isinstance(next(iter(reg.values())), dict) else {}
        octo = CN.octopus_rates(reg)                         # po integracji i jej stałym kluczu, nie po nazwie encji
        octo = {k: [e for e in v if e in states] for k, v in octo.items()}
        try:
            if names_cache["v"] is None and runner is not None:
                try:
                    names_cache["v"] = runner.client.integration_names()
                except Exception:  # noqa: BLE001 – bez nazw: domena integracji
                    names_cache["v"] = {}
            ceny = CN.detect(states, reg, names_cache["v"] or {})
        except Exception:  # noqa: BLE001 – wykrywanie cen nie może zepsuć listy urządzeń
            ceny = []
        kraj = None                                          # kraj z HA → które gotowe taryfy pokazać najpierw
        if runner is not None:
            try:
                kraj = (runner.client._req("GET", "/api/config") or {}).get("country")
            except Exception:  # noqa: BLE001
                kraj = None
        obw = None                                           # mierniki obwodów znalezione, a jeszcze niedodane → propozycja do podpisania
        if states and not any(d["kategoria"] == "obwody" for d in devs):
            try:
                hit = [r for r in circuits_view() if r["polecany"]]
                if len(hit) >= 2:
                    obw = {"ile": len(hit), "mierniki": sorted({r["miernik"] for r in hit}), "nazwy": [r["nazwa"] for r in hit][:6]}
            except Exception:  # noqa: BLE001 – propozycja nie może zepsuć listy urządzeń
                obw = None
        return {"katalog": DV.catalog_for_ui(), "urzadzenia": devs, "obwody_znalezione": obw, "stany": live, "ha": states != {}, "propozycje": props,
                "octopus": octo, "ceny": ceny, "kraj": kraj,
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
                stt = store.status()
                try:                                      # czy ten falownik w ogóle da się ustawiać (Deye, Huawei… – tylko odczyt)
                    stt["falownik_zapis"] = DRV.can_write(getattr(runner.cfg_factory(), "inverter_brand", None)) if runner else True
                    # „Zastosuj” zna tylko okno i prąd Solisa; GivEnergy i inne marki ustawia ich sterownik w trybie Sterowanie
                    stt["falownik_przycisk"] = DRV.controller(getattr(runner.cfg_factory(), "inverter_brand", None)) is None if runner else True
                except Exception:  # noqa: BLE001
                    stt["falownik_zapis"] = True
                try:                                      # ustawienia falownika zmienione poza eManager – pytanie na zakładce Teraz
                    from . import pilnuj as PI
                    stt["zmiany_poza"] = PI.view(store, runner.local_now() if runner else datetime.now())
                except Exception:  # noqa: BLE001
                    stt["zmiany_poza"] = []
                stt["jezyk_app"] = store.app_lang(runner.cfg.lang if runner else "pl")
                stt["zamiary"] = store.intents_copy()      # to, co wpisał użytkownik – także zanim plan się przeliczy
                return self._json({"status": stt, "wynik": store.snapshot()})
            if path == "/api/historia":
                return self._json(list(reversed(store.history_list())))
            if path == "/api/taryfy":                  # porównanie taryf i kalkulator roku (Raporty)
                return self._json({**store.tariffs_copy(), "trwa": store.sim, "obecna": tariff_now()})
            if path == "/api/dziennik":
                return self._json(store.log_list())
            if path in ("/api/eksport", "/api/eksport-dni.csv", "/api/eksport-polgodziny.csv"):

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
                from . import sprzedaz as SP
                tr_ = store.trial_copy()
                for x in tr_:
                    x.pop("sig", None)
                licznik = None
                try:
                    from . import zapisy as ZP
                    licznik = ZP.stats(store, runner.local_now(), getattr(runner.cfg_factory(), "inverter_brand", None)) if runner else None
                except Exception:  # noqa: BLE001 – bez licznika karta i tak działa
                    pass
                pam = None
                try:
                    from . import pamiec as PA
                    if runner:
                        pam = PA.widok(runner.cfg_factory(), store.control_copy(), PA.zapisane(store, runner.local_now()),
                                       bool((store.snapshot() or {}).get("kilka_por")), (store.replay_copy() or {}).get("pamiec"), runner.local_now())
                except Exception:  # noqa: BLE001 – bez tego reszta ustawień i tak działa
                    pass
                return self._json({"ustawienia": store.control_copy(), "licznik": licznik, "pamiec": pam, "proba": list(reversed(tr_))[:100],
                                   "zapisy": list(reversed(store.writes_copy()))[:100],
                                   "sprzedaz": SP.view(store)})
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
                res = DG.checks(store, cfg, devs, DV.catalog_for_ui(), ha_states(), fl, _dt.now().astimezone())
                try:                                              # telefon do powiadomień zniknął / zmienił nazwę?
                    if (gone := DG.lost_phones(store.notify, runner.client.notify_services())):
                        res["kontrole"].append(gone)
                except Exception:  # noqa: BLE001 – bez listy usług nie zgadujemy
                    pass
                return self._json(res)
            if path == "/api/prad":                    # karta „Prąd baterii”: co ustawione i w jakim zakresie
                from . import apply as AP
                from . import moc as MC
                from .drivers import can_write, controller
                if runner is None:
                    return self._json({"pola": []})
                cfg = runner.cfg_factory()
                br, inv = getattr(cfg, "inverter_brand", None), dict(cfg.entities.inverter or {})
                if not can_write(br) or not store.control_copy().get("przycisk", True):
                    return self._json({"pola": []})
                st = ha_states(max_age=5) or {}
                if controller(br):
                    pola = MC.read(runner.client, br, DV.all_devices(cfg, store.devices_copy()), st)
                else:
                    pola = [{**f, "pewny": f["pewny"] and (not br or str(br).startswith(("solis", "solax")))} for f in AP.amp_fields(inv, st)]
                volt = AP._num((st.get(inv.get("napiecie_baterii") or "") or {}).get("state"))
                return self._json({"pola": pola, "uwaga": MC.note(br, pola) if st else None, "napiecie": volt, "solis": not controller(br),
                                   "granice": MC.bounds(cfg, inv, st)})
            if path == "/api/taryfa/plan":             # strefy i ceny z integracji taryfy → wiersze formularza
                if runner is None:
                    return self._json({"blad": {"pl": "Brak połączenia z Home Assistant.", "en": "No Home Assistant connection."}})
                from . import ceny as CN
                eid = (parse_qs(urlparse(self.path).query).get("encja") or [""])[0]
                rows, prob = CN.plan_rows(runner.client, ha_platforms(), ha_states(max_age=5) or {}, eid, fresh=True)
                return self._json({"taryfa": rows} if rows else {"blad": prob})
            if path == "/api/taryfa/falownik":         # godziny programów / okna z falownika → pasma taryfy
                if runner is None:
                    return self._json({"blad": {"pl": "Brak połączenia z Home Assistant.", "en": "No Home Assistant connection."}})
                from . import sterowniki as SW
                cfg = runner.cfg_factory()
                st = ha_states(max_age=5) or {}
                return self._json(SW.inverter_times(cfg, DV.all_devices(cfg, store.devices_copy()), st, SW.registry(runner.client)))
            if path == "/api/urzadzenia":
                if runner is None:
                    return self._json({"blad": "brak"}, 503)
                return self._json(devices_view())
            if path == "/api/obwody":                 # lista do zatwierdzenia i podpisania (arkusz „Obwody domu”)
                if runner is None:
                    return self._json({"blad": "brak"}, 503)
                from .obwody import KINDS
                hit, rest = circuits_view(fresh=True, every=True)
                return self._json({"znalezione": hit, "pozostale": rest, "rodzaje": [{"k": k, "pl": v["pl"], "en": v["en"], "typ": v["typ"]} for k, v in KINDS.items()],
                                   "podwojne": ((store.snapshot() or {}).get("obwody") or {}).get("podwojne")})
            if path == "/api/ogrzewanie":
                return self._json(heating_view() if runner is not None else {"ha": False})
            if path in ("/api/kreator", "/api/weryfikacja"):
                if runner is None:
                    return self._json({"blad": "brak"}, 503)
                return self._json(wizard_view() if path.endswith("kreator") else verify_view())
            if path == "/api/przeplyw":
                if runner is None:
                    return self._json({"blad": "brak"}, 503)
                return self._json(flow_view())
            if path == "/api/pompa":                  # widok pompy: wykresy z 24 godzin (tylko na żądanie)
                from . import pompa as PO
                q = parse_qs(urlparse(self.path).query)
                want, back = (q.get("id") or [""])[0], (q.get("cofnij") or ["0"])[0]
                back = min(PO.BACK, int(back)) if back.isdigit() else 0
                dev = next((d for d in (store.devices_copy() or {}).get("dodatkowe", []) if d["id"] == want and d["kategoria"] == "pompa_ciepla"), None)
                if runner is None or dev is None:
                    return self._json({"blad": "brak"}, 404)
                if (q.get("ster") or [""])[0]:           # tylko karta sterowania (bez historii)
                    from . import pompa_ster as PS
                    return self._json(PS.view(runner.client, store, dev, ha_states(max_age=5) or {}))
                try:
                    return self._json(PO.view(dev, runner.client, datetime.now(timezone.utc), runner.local_now(), back))
                except Exception:  # noqa: BLE001 – HA nie oddał historii
                    return self._json({"blad": "ha"}, 502)
            if path == "/api/powiadomienia":
                from . import notify as NT
                uslugi = []
                try:
                    uslugi = runner.client.notify_services() if runner else []
                except Exception:  # noqa: BLE001
                    pass
                return self._json({"uslugi": uslugi, "ustawienia": {**NT.DEFAULTS, **store.notify, "uslugi": NT.targets(store.notify)}})
            if path == "/api/falowniki":
                return self._json(connections_view() if runner is not None else {"rejestr": False, "polaczenia": []})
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
            if path in ("/api/kreator/sprawdz", "/api/weryfikacja/potwierdz"):
                if runner is None:
                    return self._json({"blad": "brak"}, 503)
                try:
                    body = self._body()
                except DV.DeviceError as e:
                    return self._json({"ok": False, "blad": e.msg}, 400)
                if path.endswith("sprawdz"):
                    return self._json(wizard_check(body))
                from .verify import key as _key                    # odpowiedź na pytanie „czy tak pokazuje aplikacja falownika?”
                ks = [_key(str(r), str(i)) for r, i in (body.get("encje") or {}).items() if i and r in DV.ROLES]
                if body.get("tak"):
                    store.verify_add({k: "uzytkownik" for k in ks}, datetime.now())
                else:
                    store.verify_drop(ks)
                return self._json({"ok": True})
            if path.startswith("/api/urzadzenia") or path == "/api/wykryj":
                if runner is None:
                    return self._json({"blad": "brak"}, 503)
                try:
                    body = self._body()
                    st = ha_states(max_age=5)
                    if path == "/api/wykryj":
                        taken = {e for d in DV.all_devices(runner.cfg_factory(), store.devices_copy(), True)
                                 for e in d["encje"].values() if e and d.get("id") != body.get("id")}
                        kat = body.get("kategoria")
                        if kat not in DV.CATALOG:
                            return self._json({"encje": {}, "kandydaci": {}})
                        if kat == "falownik":
                            plat["t"] = -1e9                     # świeżo dodana integracja ma być widoczna od razu
                        own = next((d["encje"] for d in DV.all_devices(runner.cfg_factory(), store.devices_copy(), True)
                                    if d.get("id") == body.get("id") and d.get("marka") == body.get("marka")), {})
                        res = DV.detect(kat, body.get("marka"), DV.entity_list(st or {}, ha_platforms()), taken,
                                        unit=body.get("jednostka"), used=[e for e in own.values() if e])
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
                        inv = str(body.get("id")) == "falownik"
                        store.set_devices(DV.remove_device(old, str(body.get("id"))), planned or inv)
                        if inv:                           # bez falownika nic do niego nie zapisujemy
                            c = store.control_copy()
                            store.set_control({**c, "urzadzenia": {**(c.get("urzadzenia") or {}), "falownik": False}})
                        store.wake.set()                  # bez usuniętego urządzenia od razu: plan, ostrzeżenia i powiadomienia nie mogą go pamiętać do następnej półgodziny
                        return self._json({"ok": True, "przelicz": True})
                    if path == "/api/urzadzenia":
                        old = {d["id"] for d in store.devices_copy().get("dodatkowe", [])}
                        ov, core = DV.save_device(store.devices_copy(), body, set(st) if st else None, DV.core_devices(runner.cfg_factory(), store.devices_copy()))
                        store.set_devices(ov, core)
                        store.wake.set()                  # nowa nazwa, inny czujnik albo odznaczony obwód mają być widoczne wszędzie od razu
                        # id zapisanego urządzenia – interfejs od razu sprawdza, czy działa
                        nid = body.get("id") or next((d["id"] for d in ov["dodatkowe"] if d["id"] not in old), None)
                        if body.get("kategoria") == "falownik":
                            nid = "falownik"
                        return self._json({"ok": True, "przelicz": True, "id": nid})
                except DV.DeviceError as e:
                    return self._json({"ok": False, "blad": e.msg}, 400)
            if path == "/api/jezyk":                 # język powiadomień: ten, który ostatnio wybrano w aplikacji
                try:
                    body = self._body()
                except DV.DeviceError as e:
                    return self._json({"ok": False, "blad": e.msg}, 400)
                if body.get("jezyk") not in ("pl", "en"):
                    return self._json({"ok": False, "blad": "pl | en"}, 400)
                return self._json({"ok": True, "jezyk": store.set_lang(body["jezyk"], body.get("pierwszy") is True)})
            if path in ("/api/powiadomienia", "/api/powiadomienia/test", "/api/powiadomienia/wieczorne"):
                from . import notify as NT
                try:
                    body = self._body()
                except DV.DeviceError as e:
                    return self._json({"ok": False, "blad": e.msg}, 400)
                if not path.endswith("/powiadomienia"):   # test albo wieczorna wiadomość jeszcze raz (nie zmienia tego, co już wysłano)
                    usl = NT.targets(body) or NT.targets(store.notify)
                    if not usl:
                        return self._json({"ok": False, "blad": "notify.*"}, 400)
                    lang = store.notify.get("jezyk") or (runner.cfg.lang if runner else "pl")
                    out = NT.test_message(lang) if path.endswith("/test") else NT.wieczorna(store.notify, runner.local_now(), store.snapshot(), lang)
                    if not out:
                        return self._json({"ok": False, "powod": "plan"}, 400)
                    title, msg = out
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
                store.set_notify(clean, keep_lang=True)           # język zmienia tylko /api/jezyk; stara otwarta strona nie może go cofnąć
                return self._json({"ok": True})
            if path == "/api/zmiana":                # zmiana zrobiona poza eManager: zostaw / wróć do planu / przywróć / ok
                from . import apply as AP
                from . import pilnuj as PI
                try:
                    body = self._body()
                    if runner is None:
                        raise AP.ApplyError("Brak połączenia z Home Assistant.", "No Home Assistant connection.", 503)
                    now, cfg, what = runner.local_now(), runner.cfg_factory(), body.get("wybor")
                    x = next((v for v in PI.view(store, now) if v["id"] == body.get("id")), None)
                    if x is None:
                        raise AP.ApplyError("Ta zmiana jest już nieaktualna.", "This change is out of date.", 409)
                    if what == "plan" and not x["sterowanie"]:
                        raise AP.ApplyError("eManager sam wraca do planu tylko w trybie Sterowanie.",
                                            "eManager goes back to the plan itself only in Control mode.", 403)
                    if what == "przywroc":            # poprzednia wartość prądu – zapis PO potwierdzeniu, jak „Zastosuj”
                        if body.get("potwierdzam") is not True:
                            raise AP.ApplyError("Brak potwierdzenia.", "Not confirmed.")
                        if not x["cofnij"] or not isinstance(x["bylo"], (int, float)):
                            raise AP.ApplyError("Tego ustawienia eManager nie zmienia – zrób to w aplikacji falownika.",
                                                "eManager doesn't change this setting – do it in the inverter's app.")
                        entry = AP.apply(runner.client, store, dict(cfg.entities.inverter or {}), None, None, now=now, source="reczne",
                                         changes=[{"klucz": "reczne", "rola": PI.ROLE[x["klucz"]], "co": x["co"], "teraz": x["jest"], "powinno": x["bylo"]}])
                        if entry["wynik"] != "blad":
                            PI.answer(store, x["id"], "ok", now)
                        return self._json({"ok": entry["wynik"] != "blad", "zapis": entry})
                    if PI.answer(store, x["id"], what, now, cfg.cheap_window) is None:
                        raise AP.ApplyError("Nieznana odpowiedź.", "Unknown answer.")
                except AP.ApplyError as e:
                    return self._json({"ok": False, "blad": e.msg}, e.code)
                except DV.DeviceError as e:
                    return self._json({"ok": False, "blad": e.msg}, 400)
                if what == "plan":
                    store.wake.set()                  # przelicz i zapisz teraz, nie za kilka minut
                return self._json({"ok": True})
            if path == "/api/pompa":                 # tryb ręczny pompy: jedna wartość, zapis PO potwierdzeniu
                from . import pompa_ster as PS
                try:
                    body = self._body()
                    if runner is None:
                        raise PS.PumpError("Brak połączenia z Home Assistant.", "No Home Assistant connection.", 503)
                    if isinstance(body.get("ustawienia"), dict):          # tryb i granice; zapisy robi potem strażnik
                        c = store.control_copy()
                        store.set_control({**c, "pompa": PS.normal({**(c.get("pompa") or {}), **body["ustawienia"]})})
                        return self._json({"ok": True})
                    if body.get("potwierdzam") is not True:
                        raise PS.PumpError("Brak potwierdzenia.", "Not confirmed.")
                    dev = next((d for d in (store.devices_copy() or {}).get("dodatkowe", []) if d["id"] == body.get("id") and d["kategoria"] == "pompa_ciepla"), None)
                    if dev is None:
                        raise PS.PumpError("Nie ma takiej pompy.", "There is no such pump.", 404)
                    with runner._step:                # nie w połowie kroku strażnika
                        return self._json(PS.set_manual(runner.client, store, dev, runner.client.states(), str(body.get("klucz")), body.get("wartosc"), runner.local_now()))
                except (PS.PumpError, DV.DeviceError) as e:
                    return self._json({"ok": False, "blad": e.msg}, getattr(e, "code", 400))
                except Exception as e:  # noqa: BLE001 – HA nie odpowiada: nic nie zapisujemy
                    return self._json({"ok": False, "blad": {"pl": f"Nie udało się zapisać: {e}", "en": f"Couldn't write: {e}"}}, 502)
            if path == "/api/taryfy":                # tylko obliczenia: nic nie zmienia w planie ani w obecnej taryfie
                from . import taryfy as TA
                try:
                    b, lista = self._body(), store.tariffs_copy().get("lista") or []
                    if b.get("co") == "rok":
                        ok = runner is not None and runner.calc_year(b)
                    else:
                        if b.get("co") == "zapisz":
                            t = TA.sprawdz(b)
                            if len(lista) >= TA.ILE and all(x["id"] != t["id"] for x in lista):
                                raise TA.TariffError(f"Można porównać najwyżej {TA.ILE} taryf naraz.", f"You can compare up to {TA.ILE} tariffs at once.")
                            lista = [t if x["id"] == t["id"] else x for x in lista] + ([] if any(x["id"] == t["id"] for x in lista) else [t])
                        elif b.get("co") == "usun":
                            lista = [x for x in lista if x["id"] != b.get("id")]
                        store.set_tariffs(lista=lista)
                        ok = runner is not None and runner.compare_tariffs()
                except (TA.TariffError, DV.DeviceError) as e:
                    return self._json({"ok": False, "blad": e.msg}, 400)
                return self._json({"ok": True, "liczy": ok, "lista": lista})
            if path == "/api/zamiary":               # wyjazd, bateria na godzinę, zmywarka i pralka – zmienia tylko plan
                from . import zamiary as ZM
                try:
                    store.set_intents(ZM.zmien(store.intents_copy(), self._body(), runner.local_now() if runner is not None else datetime.now()))
                except (ZM.IntentError, DV.DeviceError) as e:
                    return self._json({"ok": False, "blad": e.msg}, 400)
                store.wake.set()
                return self._json({"ok": True, "zamiary": store.intents_copy()})
            if path == "/api/ev":                    # „Ładuj teraz” / „Wróć do taniego okna”
                from . import ev as EV
                body = self._body()
                now = runner.local_now() if runner is not None else datetime.now()
                kto = body.get("id") if body.get("id") in (store.ev_copy().get("auta") or {}) else None      # drugie i dalsze auto
                EV.charge_now(store, bool(body.get("teraz")), now, kto)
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
                    from .drivers import controller
                    if controller(getattr(cfg, "inverter_brand", None)):
                        raise AP.ApplyError("Ten falownik eManager ustawia sam w trybie Sterowanie (Ustawienia → Tryb).",
                                            "eManager sets this inverter itself in Control mode (Settings → Mode).", 403)
                    entry = AP.apply(runner.client, store, dict(cfg.entities.inverter or {}), store.snapshot(), body.get("czas"),
                                     now=runner.local_now())
                except AP.ApplyError as e:
                    return self._json({"ok": False, "blad": e.msg}, e.code)
                except DV.DeviceError as e:
                    return self._json({"ok": False, "blad": e.msg}, 400)
                return self._json({"ok": entry["wynik"] != "blad", "zapis": entry})
            if path == "/api/moc-falownika":         # co potrafi falownik – tylko do obliczeń, bez zapisu do falownika
                try:
                    store.set_devices(DV.save_inverter_power(store.devices_copy(), self._body()), True)
                except DV.DeviceError as e:
                    return self._json({"ok": False, "blad": e.msg}, 400)
                store.wake.set()
                return self._json({"ok": True})
            if path == "/api/prad":                  # prąd wpisany przez użytkownika – zapis PO potwierdzeniu
                from . import apply as AP
                from .drivers import can_write, cloud, controller
                try:
                    body = self._body()
                    if runner is None:
                        raise AP.ApplyError("Brak połączenia z Home Assistant.", "No Home Assistant connection.", 503)
                    if body.get("potwierdzam") is not True:
                        raise AP.ApplyError("Brak potwierdzenia.", "Not confirmed.")
                    cfg = runner.cfg_factory()
                    br = getattr(cfg, "inverter_brand", None)
                    if not can_write(br):
                        raise AP.ApplyError("Mocy tego falownika eManager nie może zmienić – zrób to w aplikacji falownika.",
                                            "eManager can't change this inverter's power – do it in the inverter's app.", 403)
                    if not store.control_copy().get("przycisk", True):
                        raise AP.ApplyError("Przycisk „Zastosuj” jest wyłączony w Ustawieniach → Tryb.",
                                            "The Apply button is switched off in Settings → Mode.", 403)
                    want, states = body.get("prady"), runner.client.states()
                    want = want if isinstance(want, dict) else {}
                    if controller(br):
                        from . import moc as MC
                        entry = MC.set_power(runner.client, store, MC.read(runner.client, br, DV.all_devices(cfg, store.devices_copy()), states),
                                             want, runner.local_now(), slow=cloud(br))
                    else:
                        entry = AP.set_amps(runner.client, store, dict(cfg.entities.inverter or {}), states, want, runner.local_now())
                except (AP.ApplyError, DV.DeviceError) as e:
                    return self._json({"ok": False, "blad": e.msg}, getattr(e, "code", 400))
                except Exception as e:  # noqa: BLE001 – HA nie odpowiada: nic nie zapisujemy
                    return self._json({"ok": False, "blad": {"pl": f"Nie udało się zapisać: {e}", "en": f"Couldn't write: {e}"}}, 502)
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
                from . import sprzedaz as SP
                from . import rozdzielacz as RZ
                from . import tryby as TR
                from . import pompa_ster as PS
                from . import pamiec as PA
                sale, was = SP.normal(body.get("sprzedaz") or store.control.get("sprzedaz")), SP.normal(store.control.get("sprzedaz"))
                if sale["tryb"] == "sterowanie" and was["tryb"] != "sterowanie" and body.get("potwierdzam_sprzedaz") is not True:
                    return self._json({"ok": False, "blad": {"pl": "Sprzedaż z baterii trzeba potwierdzić.",
                                                             "en": "Selling from the battery has to be confirmed."}}, 400)
                dev = {k: bool((body.get("urzadzenia") or {}).get(k, v)) for k, v in CONTROL_DEVICES.items()}
                # ciepła woda (Eddi): przełącznik działa normalnie; sterownik i tak rusza tylko z encją trybu pracy (eddi.step)
                from .store import INTERVALS
                iv, lim = body.get("interwal_min"), body.get("limit_dzienny")
                store.set_control({"tryb": mode, "urzadzenia": dev, "debug": bool(body.get("debug")),
                                   "interwal_min": iv if iv in INTERVALS else None,
                                   "przycisk": body.get("przycisk", True) is not False, "sprzedaz": sale,
                                   "tryby": TR.normal(body.get("tryby") or store.control.get("tryby")),
                                   "pompa": PS.normal(body.get("pompa") or store.control.get("pompa")),
                                   "nadwyzka": RZ.normal(body.get("nadwyzka") or store.control.get("nadwyzka")),
                                   "pamiec": PA.normal(body.get("pamiec") or store.control.get("pamiec")),
                                   "limit_dzienny": lim if lim in (2, 4, 6) else 4})
                store.wake.set()                      # nowy odstęp / tryb – przelicz od razu
                return self._json({"ok": True})
            if path == "/api/sprzedaz_test":      # krótka próba sprzedaży na prawdziwym falowniku – tylko po potwierdzeniu
                from datetime import timedelta as _td

                from . import sprzedaz as SP
                from .drivers import can_write
                try:
                    body = self._body()
                except DV.DeviceError as e:
                    return self._json({"ok": False, "blad": e.msg}, 400)
                if runner is None or body.get("potwierdzam") is not True:
                    return self._json({"ok": False, "blad": {"pl": "Próbę trzeba potwierdzić.", "en": "The test has to be confirmed."}}, 400)
                S = store.sale_copy()
                if body.get("stop"):
                    if S.get("trwa"):
                        with runner._step:            # nie w połowie kroku strażnika
                            SP.stop(runner.client, store, runner.cfg_factory(), runner.client.states(), runner.local_now(), None, "wylaczona")
                    store.sale_update(test_do=None)
                    return self._json({"ok": True})
                if S.get("trwa"):
                    return self._json({"ok": False, "blad": {"pl": "Sprzedaż już trwa.", "en": "Selling is already running."}}, 409)
                cfg, now = runner.cfg_factory(), runner.local_now()
                if store.control.get("tryb") != "sterowanie" or not can_write(getattr(cfg, "inverter_brand", None)):
                    return self._json({"ok": False, "blad": {"pl": "Najpierw włącz tryb Sterowanie.", "en": "Switch Control mode on first."}}, 409)
                info = SP.check(runner.client, store, cfg, DV.all_devices(cfg, store.devices_copy()), runner.client.states(), now)
                if not info["moze"]:
                    return self._json({"ok": False, "blad": info["powod"]}, 409)
                from .data import pct
                from .flow import plan_state_now
                soc = pct((runner.client.state(cfg.entities.soc) or {}).get("state"))
                low = max(SP.normal(store.control.get("sprzedaz"))["min_soc"], getattr(cfg, "battery_min_pct", 0) or 0)
                if soc is None or soc < low + 5:
                    return self._json({"ok": False, "blad": {"pl": f"Do próby bateria musi mieć co najmniej {low + 5:.0f}%.", "en": f"The test needs the battery at {low + 5:.0f}% or more."}}, 409)
                if plan_state_now(store.snapshot(), now) in ("charge", "hold") or store.ev_copy().get("trzyma"):
                    return self._json({"ok": False, "blad": {"pl": "Teraz bateria się ładuje albo jest trzymana. Zrób próbę później.",
                                                             "en": "The battery is charging or being held now. Run the test later."}}, 409)
                store.sale_update(test_do=(now + _td(minutes=SP.TEST_MIN + 1)).strftime("%Y-%m-%dT%H:%M:00"))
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
