"""Pamięć aplikacji dla interfejsu (GUI): ostatni wynik, historia przebiegów,
archiwum prognoz (do porównania „prognoza vs rzeczywistość”) i dziennik.

Wszystko w /data (dodatek HA) – przetrwa restart. Dostęp z dwóch wątków
(obliczenia + serwer WWW), więc każda operacja jest pod blokadą.
"""
from __future__ import annotations

import json
import os
import threading
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

HISTORY_KEEP = 7 * 48          # ok. 7 dni przebiegów co 30 min
FORECAST_KEEP_DAYS = 21
LOG_KEEP = 600
PRICES_KEEP = 48 * 120                      # półgodziny z cenami (4 miesiące)
HALVES_KEEP = 62                               # dni z półgodzinami (widok „Doba” wstecz)
MODES = ("doradca", "proba", "sterowanie")     # sterowanie: automatycznie tylko okno ładowania (powrót do taniego okna)
CONTROL_DEVICES = {"falownik": True, "ev": False, "ciepla_woda": False}
TRIAL_KEEP = 300
WRITES_KEEP = 500                 # ślad zmian w falowniku (zapisy.json)
INTERVALS = (5, 10, 15, 30)                     # co ile minut pełne przeliczenie (wybór w aplikacji)


def sun_settings(x) -> dict:
    from .rozdzielacz import normal
    return normal(x)


def device_modes(x) -> dict:
    from .tryby import normal
    return normal(x)


def sale_settings(x) -> dict:
    from .sprzedaz import normal
    return normal(x)


def inverter_memory(x) -> dict:
    from .pamiec import normal
    return normal(x)


def pump_settings(x) -> dict:
    from .pompa_ster import normal
    return normal(x)


class Store:
    def __init__(self, folder: str | Path | None = None):
        self.dir = Path(folder) if folder else None
        self.lock = threading.Lock()
        self.wake = threading.Event()             # „Przelicz teraz” budzi pętlę
        self.latest: dict | None = None
        self.running = False
        self.next_run: datetime | None = None
        self.last_error: dict | None = None
        self.history: deque = deque(maxlen=HISTORY_KEEP)
        self.forecasts: dict[str, dict] = {}      # „2026-12-07T13:30” → {pv, zu, zrobiona}
        self.learn_days: dict[str, dict] = {}     # „2026-12-07” → prognoza i pomiar tego dnia co pół godziny (learning.day_records), ponad rok
        self.learn_lost = False                    # plik z tymi dniami był uszkodzony
        self.learn_told = False                    # i użytkownik dostał o tym powiadomienie
        self.logs: deque = deque(maxlen=LOG_KEEP)
        self.devices: dict = {"rdzen": {}, "dodatkowe": []}   # zmiany urządzeń z interfejsu
        self.cfg_dirty = False                                 # rdzeń zmieniony → przed przebiegiem odśwież konfigurację
        self.replay: dict | None = None                        # powtórka minionych dni + autostrojenie (raz na dobę)
        self.replay_running = False
        self.days: dict[str, dict] = {}          # „2026-12-08” → statystyki dnia (trwałe, do raportów; ~400 dni)
        self.halves: dict[str, dict] = {}        # „2026-12-08” → półgodziny {zu, pv, soc} po 48 (trwałe; ~62 dni)
        # tryb pracy: „doradca” (tylko odczyt) albo „proba” (zapisuje w dzienniku, co BY zmienił – nadal bez zapisów)
        self.control: dict = {"tryb": "doradca", "urzadzenia": dict(CONTROL_DEVICES), "debug": False, "interwal_min": None,
                              "przycisk": True,      # przycisk „Zastosuj” (zapis TYLKO po potwierdzeniu użytkownika)
                              "nadwyzka": sun_settings(None), "tryby": device_modes(None),   # Komfort / Inteligentny (ręczny = wyłączone wyżej)
                              "sprzedaz": sale_settings(None),   # sprzedaż z baterii do sieci: domyślnie wyłączona
                              "pompa": pump_settings(None),      # pompa ciepła: domyślnie „komfort”, eManager nic nie zmienia
                              "pamiec": inverter_memory(None),   # pamięć falownika: domyślnie „automat”
                              "limit_dzienny": 4}    # Sterowanie: ile wartości dziennie wolno zapisać do falownika
        self.ev: dict = {}                        # stan sterowania ładowarką (ev.json): „ładuj teraz”, trzymanie baterii
        self.verify: dict = {}                     # potwierdzone czujniki (sprawdzenie.json): „rola|encja” → dowód
        self.clock: dict = {}                      # zegar falownika (zegar.json): noce, stan, kiedy zgłoszono
        self.guard: dict = {}                      # ustawienia falownika zmienione poza eManager (pilnuj.json, pilnuj.py)
        self.sale: dict = {}                       # sprzedaż z baterii (sprzedaz.json): co trwa i co przywrócić
        self.pump: dict = {}                       # sterowanie pompą ciepła (pompa_ster.json): co trwa i co przywrócić
        self.tariffs: dict = {}                    # porównanie taryf i kalkulator roku (taryfy.json): lista, wynik, rok
        self.prices: dict = {}                     # prawdziwe ceny półgodzinne: czas → [zakup, eksport] (ceny.json)
        self.sim: dict | None = None               # trwające liczenie: {co, proc}
        self.intents: dict = {}                    # zamiary domowników (zamiary.json): wyjazd, bateria na godzinę, zmywarka i pralka
        self.obwody: dict = {}                     # obwody domu (obwody.json): koszty dni, przebiegi zmywarki i pralki
        self.sale_info: dict | None = None         # czy z tego falownika da się sprzedawać
        self.eddi: dict = {}                       # stan sterowania grzałką (eddi.json): tryb teraz, nadwyżka słońca
        self.writes: list = []                    # ślad zmian w falowniku: kiedy, co, z czego na co, czy potwierdzone
        self.wcount: dict = {"dni": {}, "zewn": {}}   # zapisy do falownika w każdym dniu od początku (zapisy_licznik.json)
        self.trial: list = []                     # dziennik próby: kiedy i co eManager zmieniłby w urządzeniach
        self.notify: dict = {}                     # ustawienia powiadomień na telefon
        self.notify_sent: dict = {}                # co i kiedy już wysłano (żeby nie powtarzać)
        self._load()

    # ---- trwałość ------------------------------------------------------------
    def _p(self, name):
        return self.dir / name if self.dir else None

    def _load(self):
        if not self.dir:
            return
        try:
            h = self._p("historia.json")
            if h.exists():
                self.history.extend(json.loads(h.read_text()))
            self._load_learning()
            s = self._p("ostatni.json")
            if s.exists():
                self.latest = json.loads(s.read_text())
            u = self._p("urzadzenia.json")
            if u.exists():
                self.devices = json.loads(u.read_text())
            r = self._p("powtorka.json")
            if r.exists():
                self.replay = json.loads(r.read_text())
            dn = self._p("dni.json")
            if dn.exists():
                self.days = json.loads(dn.read_text())
            try:                                   # osobno: uszkodzony plik półgodzin nie blokuje reszty
                ph = self._p("polgodziny.json")
                if ph.exists():
                    self.halves = json.loads(ph.read_text())
            except (ValueError, OSError):
                self.halves = {}
            try:
                sc = self._p("sterowanie.json")
                if sc.exists():
                    raw = json.loads(sc.read_text())
                    c = raw.get("ustawienia") or {}
                    # zapis z 0.38.2 albo starszej: Zapteca przez chmurę tylko odczytywaliśmy, więc po aktualizacji nie zaczyna się sterować sam
                    marki = {d.get("marka") for d in (self.devices or {}).get("dodatkowe") or [] if d.get("kategoria") == "ev"}
                    if "pamiec" not in c and marki and marki <= {"zaptec_go", "zaptec_go2"}:
                        c = {**c, "urzadzenia": {**(c.get("urzadzenia") or {}), "ev": False}}
                    self.control = {"tryb": c.get("tryb") if c.get("tryb") in MODES else "doradca",
                                    "urzadzenia": {**CONTROL_DEVICES, **{k: bool(v) for k, v in (c.get("urzadzenia") or {}).items()
                                                                         if k in CONTROL_DEVICES}},
                                    "debug": bool(c.get("debug")),
                                    "interwal_min": c.get("interwal_min") if c.get("interwal_min") in INTERVALS else None,
                                    "przycisk": c.get("przycisk", True) is not False,
                                    "od_zapisu": c.get("od_zapisu"),
                                    **({"pauza_petli": c["pauza_petli"]} if isinstance(c.get("pauza_petli"), dict) else {}),
                                    "sprzedaz": sale_settings(c.get("sprzedaz")),
                                    "nadwyzka": sun_settings(c.get("nadwyzka")), "tryby": device_modes(c.get("tryby")),
                                    "pompa": pump_settings(c.get("pompa")),
                                    "pamiec": inverter_memory(c.get("pamiec")),
                                    "limit_dzienny": c.get("limit_dzienny") if c.get("limit_dzienny") in (2, 4, 6) else 4}
                    # dawne przełączniki auto_prad / auto_okno są pomijane: Sterowanie robi jedno i drugie zawsze
                    self.trial = list(raw.get("proba") or [])[-TRIAL_KEEP:]
            except (ValueError, OSError):
                pass
            try:
                ep = self._p("ev.json")
                if ep.exists():
                    self.ev = dict(json.loads(ep.read_text()) or {})
            except (ValueError, OSError):
                pass
            try:
                dp = self._p("eddi.json")
                if dp.exists():
                    self.eddi = dict(json.loads(dp.read_text()) or {})
            except (ValueError, OSError):
                pass
            for name, attr in (("sprawdzenie.json", "verify"), ("zegar.json", "clock"), ("pilnuj.json", "guard"), ("sprzedaz.json", "sale"), ("pompa_ster.json", "pump"), ("zamiary.json", "intents"), ("obwody.json", "obwody"), ("taryfy.json", "tariffs"), ("ceny.json", "prices")):
                try:
                    vp = self._p(name)
                    if vp.exists():
                        setattr(self, attr, dict(json.loads(vp.read_text()) or {}))
                except (ValueError, OSError):
                    pass
            try:
                zp = self._p("zapisy.json")
                if zp.exists():
                    self.writes = list(json.loads(zp.read_text()) or [])[-WRITES_KEEP:]
            except (ValueError, OSError):
                pass
            try:                                       # licznik zapisów od początku (dzień → liczba) – nie znika z dziennikiem
                lp = self._p("zapisy_licznik.json")
                self.wcount = dict(json.loads(lp.read_text())) if lp.exists() else {}
            except (ValueError, OSError):
                self.wcount = {}
            self.wcount.setdefault("dni", {}); self.wcount.setdefault("zewn", {})
            if not self.wcount.get("od"):
                self._recount_writes(save=bool(self.writes))
            nt = self._p("powiadomienia.json")
            if nt.exists():
                raw = json.loads(nt.read_text())
                self.notify, self.notify_sent = raw.get("ustawienia", {}), raw.get("wyslane", {})
        except (ValueError, OSError):
            pass                                   # uszkodzony plik → zaczynamy od nowa

    def _load_learning(self):
        """Prognozy i zapisy dni osobno: uszkodzony plik nie blokuje reszty. Zostaje odłożony obok, a eManager zbiera dni od nowa
        (te z ostatnich tygodni od razu odtworzy z drugiego pliku i historii Home Assistant)."""
        for name, attr in (("prognozy.json", "forecasts"), ("nauka.json", "learn_days")):
            p = self._p(name)
            try:
                if p.exists():
                    raw = json.loads(p.read_text())
                    if not isinstance(raw, dict) or not all(isinstance(v, dict) for v in raw.values()):
                        raise ValueError(name)
                    setattr(self, attr, raw)
            except (ValueError, OSError):
                setattr(self, attr, {})
                self.learn_lost = True
                try:
                    os.replace(p, self._p(name + ".uszkodzony"))
                except OSError:
                    pass
            self.learn_lost |= self._p(name + ".uszkodzony").exists()      # odłożony wcześniej, a powiadomienie jeszcze nie doszło

    def learn_reported(self) -> None:
        """Powiadomienie o uszkodzonym pliku doszło: po ponownym uruchomieniu nie przyjdzie drugi raz."""
        self.learn_told = True
        for name in ("prognozy.json", "nauka.json") if self.dir else ():
            try:
                os.replace(self._p(name + ".uszkodzony"), self._p(name + ".uszkodzony-zgloszony"))
            except OSError:
                pass

    def remember_days(self, days: dict | None) -> None:
        """Zapisy dni do nauki. Plik zmienia się raz na dobę (nowy dzień), a nie przy każdym przeliczeniu – mniej zapisów na kartę SD."""
        if days is None or days == self.learn_days:
            return
        with self.lock:
            self.learn_days = dict(days)
            try:
                self._save("nauka.json", self.learn_days)
            except OSError:                        # pełny dysk: plan działa dalej, zapis spróbuje przy następnym dniu
                pass

    def _save(self, name, obj):
        if not self.dir:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self._p(name + ".tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
        os.replace(tmp, self._p(name))             # zapis atomowy

    # ---- kopia zapasowa (eksport/import) – przeniesienie historii i ustawień bez terminala -----------------
    # Wszystkie pliki stanu: nauczone dane, historia, dziennik zmian, raporty, urządzenia, taryfa, powiadomienia.
    # NIE ma tu tokenu ani adresu HA (te dostajemy od Supervisora), więc kopia jest bezpieczna do przenoszenia.
    BACKUP_FILES = ("historia.json", "prognozy.json", "nauka.json", "ostatni.json", "urzadzenia.json", "powtorka.json",
                    "dni.json", "polgodziny.json", "sterowanie.json", "ev.json", "eddi.json",
                    "zapisy.json", "zapisy_licznik.json", "powiadomienia.json", "sprawdzenie.json", "zegar.json", "pilnuj.json", "zamiary.json", "obwody.json", "taryfy.json", "ceny.json")

    def export_bundle(self) -> dict:
        """Spakuj cały stan eManagera do jednego obiektu (do pobrania jako plik)."""
        pliki = {}
        for name in self.BACKUP_FILES:
            p = self._p(name)
            if p and p.exists():
                try:
                    pliki[name] = json.loads(p.read_text())
                except (ValueError, OSError):
                    pass
        from .snapshot import VERSION
        return {"app": "eManager", "wersja": VERSION, "czas": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "pliki": pliki}

    def import_bundle(self, data: dict) -> list[str]:
        """Wgraj kopię zapasową: zapisz pliki stanu i przeładuj pamięć. Zwraca nazwy przywróconych plików.
        Przyjmuje tylko znane pliki (allowlist) i poprawny JSON – nic innego nie dotykamy."""
        if not isinstance(data, dict) or not isinstance(data.get("pliki"), dict):
            raise ValueError("Niepoprawny plik kopii (brak sekcji „pliki”).")
        if not self.dir:
            raise ValueError("Brak katalogu danych.")
        restored = []
        with self.lock:
            for name, obj in data["pliki"].items():
                if name not in self.BACKUP_FILES:
                    continue                                   # tylko znane pliki stanu
                self._save(name, obj)
                restored.append(name)
            if not restored:
                raise ValueError("Kopia nie zawiera żadnych znanych danych eManagera.")
            # wyczyść pamięć i wczytaj od nowa z właśnie zapisanych plików (historia to deque – inaczej by się podwoiła)
            self.history.clear()
            self.forecasts, self.latest, self.replay, self.days, self.halves = {}, None, None, {}, {}
            self.learn_days, self.learn_lost, self.learn_told = {}, False, False
            self.devices = {"rdzen": {}, "dodatkowe": []}
            self.control = {"tryb": "doradca", "urzadzenia": dict(CONTROL_DEVICES), "debug": False, "interwal_min": None,
                            "przycisk": True, "pamiec": inverter_memory(None), "limit_dzienny": 4}
            self.verify, self.clock, self.guard, self.intents, self.tariffs, self.prices, self.obwody = {}, {}, {}, {}, {}, {}, {}
            self.ev, self.eddi, self.writes, self.trial, self.notify, self.notify_sent = {}, {}, [], [], {}, {}
            self.wcount = {}
            self._load()
            self.cfg_dirty = True
        self.wake.set()                                        # przelicz plan na przywróconych ustawieniach
        return restored

    # ---- dziennik ------------------------------------------------------------
    def log(self, msg) -> None:
        """Wpis dziennika: tekst albo {"pl": ..., "en": ...} – interfejs pokazuje język wybrany przez użytkownika."""
        if isinstance(msg, dict):
            parts = {lg: [x for x in str(v).rstrip("\n").split("\n") if x.strip()] for lg, v in msg.items()}
            n = max((len(v) for v in parts.values()), default=0)
            rows = [{lg: (v[i] if i < len(v) else "") for lg, v in parts.items()} for i in range(n)]
        else:
            rows = [x for x in str(msg).rstrip("\n").split("\n") if x.strip()]
        with self.lock:
            for part in rows:
                txt = " ".join(part.values()) if isinstance(part, dict) else part
                self.logs.append({"czas": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "tekst": part,
                                  "blad": "BŁĄD" in txt or "ERROR" in txt})

    # ---- wyniki ----------------------------------------------------------------
    def archive_forecasts(self, slots: list[tuple], made: datetime) -> None:
        """Zapamiętaj prognozę na sloty z najbliższych 24 h – tylko PIERWSZĄ dla danego slotu
        (to prognoza „na dzień przed”, czyli ta, na której opiera się plan)."""
        with self.lock:
            for row in slots:
                t, pv, zu = row[:3]
                k = t.strftime("%Y-%m-%dT%H:%M")
                old = self.forecasts.get(k)
                if old is not None and len(row) >= 6 and row[5]:
                    # źródło, którego nie było przy pierwszym zapisie (np. Solcast „jutro” chwilowo puste, dodany
                    # później, limit API) – dopisz jego PIERWSZĄ dostępną prognozę; istniejących wartości nie ruszamy.
                    # Bez tego takie źródło nigdy nie miało „pełnych dni” i zostawało na „ocena za 0/5 dni”.
                    zr = old.setdefault("zrodla", {})
                    for i, v in row[5].items():
                        if v is not None and i not in zr:
                            zr[i] = round(v, 4)
                if old is None:
                    f = {"pv": round(pv, 4), "zu": round(zu, 4), "zrobiona": made.strftime("%Y-%m-%dT%H:%M")}
                    if len(row) >= 5 and row[3] is not None:          # pasmo Solcast P10/P90
                        f["pv10"], f["pv90"] = round(row[3], 4), round(row[4], 4)
                    if len(row) >= 6 and row[5]:                      # każde źródło prognozy słońca osobno
                        f["zrodla"] = {i: round(v, 4) for i, v in row[5].items() if v is not None}
                    self.forecasts[k] = f
            cut = (made - timedelta(days=FORECAST_KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M")
            self.forecasts = {k: v for k, v in self.forecasts.items() if k >= cut}
            self._save("prognozy.json", self.forecasts)

    def set_result(self, snapshot: dict, entry: dict) -> None:
        with self.lock:
            # ślad: ustawienia falownika zmienione POZA eManager od poprzedniego przeliczenia (np. TOU w aplikacji)
            try:
                from .apply import external_changes
                ext = external_changes((self.latest or {}).get("ustawienia_falownika"), snapshot.get("ustawienia_falownika"),
                                       self.writes, datetime.fromisoformat(snapshot["czas"]), seen=set(self.guard.get("baza") or {}))
            except (KeyError, ValueError, TypeError):
                ext = None
            if ext:
                self.writes.append(ext)
                self._trim_writes()
                self._save("zapisy.json", self.writes)
                self._recount_writes()
            self.latest = snapshot
            self.last_error = None
            self.history.append(entry)
            self._record_trial(snapshot)
            self._save("ostatni.json", snapshot)
            self._save("historia.json", list(self.history))

    def set_error(self, text, entry: dict, key: str | None = None, items=None) -> None:
        """key/items: rodzaj błędu (np. „e.setup” + czego brakuje) – interfejs pokazuje wtedy przewodnik."""
        with self.lock:
            self.last_error = {"czas": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "tekst": text,
                               "klucz": key, "brakuje": items}
            self.history.append(entry)
            self._save("historia.json", list(self.history))

    def set_devices(self, devices: dict, core_changed: bool) -> None:
        with self.lock:
            self.devices = devices
            if core_changed:
                self.cfg_dirty = True
            self._save("urzadzenia.json", devices)

    def set_replay(self, rep: dict) -> None:
        with self.lock:
            self.replay = rep
            self._save("powtorka.json", rep)

    def replay_copy(self) -> dict | None:
        with self.lock:
            return json.loads(json.dumps(self.replay)) if self.replay else None

    # ---- statystyki dni (raporty) ------------------------------------------------
    def record_days(self, days: list[dict], extra: dict | None = None) -> None:
        """Zapamiętaj statystyki dni (z pomiarów) na stałe; extra: {data: {pole: wartość}} – np. pojemność baterii."""
        with self.lock:
            for d in days:
                old = self.days.get(d["data"], {})
                self.days[d["data"]] = {**old, **{k: v for k, v in d.items() if k != "dzis"}}
            for day, vals in (extra or {}).items():
                self.days.setdefault(day, {}).update(vals)
            for k in sorted(self.days)[:-400]:
                del self.days[k]
            self._save("dni.json", self.days)

    def days_copy(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.days))

    def record_halves(self, halves: dict) -> None:
        """Zapamiętaj półgodzinne pomiary dni (słońce, zużycie, % baterii) – do widoku „Doba” wstecz.
        Nowa wartość zastępuje starą tylko, gdy jest (brak pomiaru nie kasuje zapisanego)."""
        if not halves:
            return
        with self.lock:
            for day, cols in halves.items():
                old = self.halves.get(day, {})
                self.halves[day] = old | {k: [n if n is not None else (old.get(k) or [None] * 48)[i] for i, n in enumerate(v)]
                                    for k, v in cols.items()}
            for k in sorted(self.halves)[:-HALVES_KEEP]:
                del self.halves[k]
            self._save("polgodziny.json", self.halves)

    def halves_copy(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.halves))

    # ---- powiadomienia ------------------------------------------------------------
    def app_lang(self, default: str) -> dict:
        """Język powiadomień. wspolny=False: po aktualizacji nikt go jeszcze nie ustalił, zrobi to pierwszy otwarty ekran."""
        with self.lock:
            return {"jezyk": self.notify.get("jezyk") or default, "wspolny": bool(self.notify.get("jezyk_wspolny"))}

    def set_lang(self, lang: str, first: bool = False) -> str:
        """Zapisz język powiadomień. first: tylko gdy nikt go jeszcze nie ustalił. → język, który obowiązuje."""
        with self.lock:
            if not (first and self.notify.get("jezyk_wspolny")):
                self.notify = {**self.notify, "jezyk": lang, "jezyk_wspolny": True}
                self._save("powiadomienia.json", {"ustawienia": self.notify, "wyslane": self.notify_sent})
            return self.notify["jezyk"]

    def set_notify(self, settings: dict, keep_lang: bool = False) -> None:
        with self.lock:
            if keep_lang:
                settings = {**settings, "jezyk": self.notify.get("jezyk") or "", "jezyk_wspolny": bool(self.notify.get("jezyk_wspolny"))}
            self.notify = settings
            self._save("powiadomienia.json", {"ustawienia": self.notify, "wyslane": self.notify_sent})

    def push_change(self, item: dict) -> None:
        """Zmiana automatyczna do późniejszego podsumowania (powiadomienia „co godzinę” / „raz dziennie”)."""
        with self.lock:
            self.notify_sent["zmiany_kolejka"] = (list(self.notify_sent.get("zmiany_kolejka") or []) + [item])[-200:]
            self._save("powiadomienia.json", {"ustawienia": self.notify, "wyslane": self.notify_sent})

    def drop_changes(self, n: int) -> None:
        """Usuń n najstarszych (już wysłanych w podsumowaniu) – nowe, dopisane w międzyczasie, zostają."""
        with self.lock:
            self.notify_sent["zmiany_kolejka"] = list(self.notify_sent.get("zmiany_kolejka") or [])[int(n):]
            self._save("powiadomienia.json", {"ustawienia": self.notify, "wyslane": self.notify_sent})

    def mark_sent(self, key: str, value: str) -> None:
        with self.lock:
            self.notify_sent[key] = value
            self._save("powiadomienia.json", {"ustawienia": self.notify, "wyslane": self.notify_sent})

    def devices_copy(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.devices))

    # ---- odczyt dla serwera WWW ---------------------------------------------------
    # ---- tryb pracy i próba --------------------------------------------------------
    def control_copy(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.control))

    def set_control(self, c: dict) -> None:
        with self.lock:
            prev, old = self.control, self.control.get("tryb")
            self.control = dict(c)
            # ostatni zapis sprzed włączenia Sterowania – wykrywanie pętli (apply.loop_detected) liczy dopiero następne
            mark = prev.get("od_zapisu") if old == "sterowanie" else self.writes[-1].get("id") if self.writes else None
            self.control["od_zapisu"] = mark
            if old != "sterowanie" or c["tryb"] != "sterowanie":      # włączone na nowo = przerwa po pętli skończona
                self.control.pop("pauza_petli", None)
            elif prev.get("pauza_petli") and "pauza_petli" not in c:
                self.control["pauza_petli"] = prev["pauza_petli"]
            if c["tryb"] == "proba" and old != "proba":
                self.trial.append({"czas": datetime.now().strftime("%Y-%m-%dT%H:%M"), "start": True, "zmiany": []})
            self._save_control()

    # ---- ślad zmian w falowniku (przycisk „Zastosuj”) ----------------------------------
    def add_write(self, entry: dict) -> None:
        with self.lock:
            self.writes.append(entry)
            self._trim_writes()
            self._save("zapisy.json", self.writes)
            self._recount_writes()

    # ---- pełna historia zapisów: dziennik trzyma 500 ostatnich wpisów, ale nic nie ginie --------------------------
    # • starsze wpisy trafiają na koniec zapisy_archiwum.jsonl (jeden wpis w linii, tylko dopisywanie),
    # • zapisy_licznik.json: liczba zapisów do falownika i zmian poza eManagerem w każdym dniu – od pierwszego dnia.
    def _trim_writes(self) -> None:
        if len(self.writes) <= WRITES_KEEP:
            return
        old, self.writes = self.writes[:-WRITES_KEEP], self.writes[-WRITES_KEEP:]
        if self.dir:
            try:
                with open(self._p("zapisy_archiwum.jsonl"), "a", encoding="utf-8") as f:
                    for w in old:
                        f.write(json.dumps(w, ensure_ascii=False, separators=(",", ":")) + "\n")
            except OSError:
                pass

    def _recount_writes(self, save: bool = True) -> None:
        """Przelicz dni, które są jeszcze w dzienniku. Najstarszy dzień dziennika mógł częściowo wypaść – tam bierzemy
        większą z liczb (zapisanej i policzonej), żeby licznik nigdy nie malał."""
        from collections import Counter
        inv, ext = Counter(), Counter()
        for w in self.writes:
            d = str(w.get("czas", ""))[:10]
            if not d:
                continue
            if w.get("zrodlo") in ("przycisk", "auto") and w.get("urzadzenie") not in ("ev", "eddi", "pompa", "falownik2"):
                inv[d] += sum(1 for r in w.get("zmiany") or [] if r.get("stan") in ("wyslane", "potwierdzone", "niepotwierdzone"))
            elif w.get("zrodlo") == "zewnetrzna":
                ext[d] += len(w.get("zmiany") or [])
        days = sorted({str(w.get("czas", ""))[:10] for w in self.writes if w.get("czas")})
        first = days[0] if days else None
        wc = self.wcount
        for key, cnt in (("dni", inv), ("zewn", ext)):
            for d in days:
                n = cnt.get(d, 0)
                wc[key][d] = max(n, wc[key].get(d, 0)) if d == first else n
        if not wc.get("od") and first:
            wc["od"] = first
        if save:
            self._save("zapisy_licznik.json", wc)

    def writes_stats(self, today: str) -> dict:
        """Liczby do czujników w HA: dziś, od początku, średnie z 7 i 30 pełnych dni."""
        from datetime import date as _d, timedelta as _td
        with self.lock:
            dni, zewn, od = dict(self.wcount.get("dni") or {}), dict(self.wcount.get("zewn") or {}), self.wcount.get("od")
        t = _d.fromisoformat(today)
        def avg(n):
            ds = [(t - _td(days=k)).isoformat() for k in range(1, n + 1)]
            ds = [d for d in ds if od and d >= od]
            return round(sum(dni.get(d, 0) for d in ds) / len(ds), 1) if ds else None
        return {"today": dni.get(today, 0), "total": sum(dni.values()), "since": od,
                "avg_7_days": avg(7), "avg_30_days": avg(30),
                "outside_today": zewn.get(today, 0), "outside_total": sum(zewn.values())}

    def update_write(self, wid: str, fn) -> dict | None:
        """Zmień wpis (np. po odczycie kontrolnym) – fn(wpis) modyfikuje go w miejscu."""
        with self.lock:
            for w in reversed(self.writes):
                if w.get("id") == wid:
                    fn(w)
                    self._save("zapisy.json", self.writes)
                    self._recount_writes()
                    return json.loads(json.dumps(w))
        return None

    def ev_copy(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.ev))

    def ev_update(self, **kw) -> None:
        with self.lock:
            self.ev.update(kw)
            self._save("ev.json", self.ev)

    def sale_copy(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.sale))

    def sale_update(self, **kw) -> None:
        with self.lock:
            self.sale.update(json.loads(json.dumps(kw)))
            self._save("sprzedaz.json", self.sale)

    def pump_copy(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.pump))

    def pump_update(self, **kw) -> None:
        with self.lock:
            self.pump.update(json.loads(json.dumps(kw)))
            self._save("pompa_ster.json", self.pump)

    def tariffs_copy(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.tariffs))

    def set_tariffs(self, **zmiany) -> None:
        with self.lock:
            self.tariffs = {**self.tariffs, **zmiany}
            self._save("taryfy.json", self.tariffs)

    def record_prices(self, imp, exp) -> None:
        """Zapamiętaj ceny z integracji: porównanie taryf i prognoza cen potrzebują więcej niż dziś i jutro."""
        e = dict(exp or ())
        new = {k: [round(v, 3), round(e[k], 3) if k in e else None] for k, v in imp or ()}
        with self.lock:
            if any(self.prices.get(k) != v for k, v in new.items()):
                x = {**self.prices, **new}
                self.prices = {k: x[k] for k in sorted(x)[-PRICES_KEEP:]}
                self._save("ceny.json", self.prices)

    def prices_copy(self) -> dict:
        with self.lock:
            return {k: list(v) for k, v in self.prices.items()}

    def intents_copy(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.intents))

    def set_intents(self, new: dict, was: dict | None = None) -> bool:
        """was: stan, od którego zaczęło się przeliczenie – gdy użytkownik zmienił coś w międzyczasie, jego zmiana wygrywa."""
        with self.lock:
            if was is not None and was != self.intents:
                return False
            if new != self.intents:
                self.intents = new
                self._save("zamiary.json", new)
            return True

    def obwody_copy(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.obwody))

    def obwody_update(self, **kw) -> None:
        with self.lock:
            self.obwody.update(json.loads(json.dumps(kw)))
            self._save("obwody.json", self.obwody)

    def obwody_days(self, days: dict, fresh: str, rows: list[dict], twins: list[dict] = ()) -> None:
        """Koszty obwodów w dniach. Dni od „fresh” liczone od nowa. Starsze są ostateczne, chyba że zmieniła się lista obwodów (doszedł, ubył, zmienił
        miejsce): wtedy „reszta” też jest inna, więc cały dzień zastępujemy policzonym teraz. Nigdy nie łączymy starego dnia z nowym."""
        with self.lock:
            all_ = self.obwody.setdefault("dni", {})
            what = lambda x: sorted((r["encja"], r.get("nad") or "") for r in x)          # noqa: E731
            changed = what(self.obwody.get("lista") or []) != what(rows)
            for d, vals in days.items():
                old = all_.get(d, {})
                if d >= fresh or changed or set(old) != set(vals):
                    all_[d] = vals
            for d in sorted(all_)[:-400]:
                del all_[d]
            self.obwody["lista"], self.obwody["blizniaki"] = rows, list(twins)
            self._save("obwody.json", self.obwody)

    def eddi_copy(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.eddi))

    def eddi_update(self, **kw) -> None:
        with self.lock:
            self.eddi.update(kw)
            self._save("eddi.json", self.eddi)

    def eddi_forget(self) -> None:
        with self.lock:
            self.eddi = {}
            self._save("eddi.json", self.eddi)

    def verify_copy(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.verify))

    def verify_add(self, proofs: dict, now) -> list[str]:
        """Nowe dowody („rola|encja” → rodzaj). Zapis na dysk tylko, gdy coś doszło. → lista nowych."""
        with self.lock:
            new = [k for k in proofs if k not in self.verify]
            for k in new:
                self.verify[k] = {"dowod": proofs[k], "od": now.strftime("%Y-%m-%d")}
            if new:
                self._save("sprawdzenie.json", self.verify)
            return new

    def verify_drop(self, keys) -> None:
        """Cofnij potwierdzenie (użytkownik mówi „nie zgadza się” albo bilans przestał się zamykać)."""
        with self.lock:
            hit = [k for k in keys if self.verify.pop(k, None) is not None]
            if hit:
                self._save("sprawdzenie.json", self.verify)

    def clock_copy(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.clock))

    def clock_update(self, **kw) -> None:
        with self.lock:
            self.clock.update(kw)
            self._save("zegar.json", self.clock)

    def guard_copy(self) -> dict:
        with self.lock:
            return json.loads(json.dumps(self.guard))

    def guard_update(self, **kw) -> None:
        with self.lock:
            self.guard.update(json.loads(json.dumps(kw)))
            self._save("pilnuj.json", self.guard)

    def _last_write(self) -> dict | None:
        """Ostatnia zmiana w falowniku (dla karty na „Teraz”) – bez szczegółów."""
        w = next((x for x in reversed(self.writes) if x.get("wynik") != "juz"), None)
        if not w:
            return None
        return {"czas": w.get("czas"), "zrodlo": w.get("zrodlo"), "wynik": w.get("wynik"), "opis": w.get("opis"),
                "sprawdzam": any(r.get("stan") == "wyslane" for r in w.get("zmiany") or [])}

    def writes_copy(self) -> list:
        with self.lock:
            return json.loads(json.dumps(self.writes))

    def trial_copy(self) -> list:
        with self.lock:
            return json.loads(json.dumps(self.trial))

    def _save_control(self) -> None:
        self._save("sterowanie.json", {"ustawienia": self.control, "proba": self.trial[-TRIAL_KEEP:]})

    def _record_trial(self, snap: dict) -> None:
        """Próba: raz dziennie wieczorem (od 20:00) wpis „sprawdzone” – widać, że eManager pracuje, także gdy nic nie
        zmienia. Co Sterowanie by ZAPISAŁO, dopisuje apply.dry_run() (ta sama decyzja co Sterowanie, bez zapisu)."""
        if self.control.get("tryb") != "proba" or not self.control["urzadzenia"].get("falownik"):
            return
        from .apply import pending
        day, hh = str(snap.get("czas") or "")[:10], str(snap.get("czas") or "")[11:13]
        if day and hh >= "20" and not any(x.get("sprawdzenie") and str(x.get("czas", ""))[:10] == day for x in self.trial):
            self.trial.append({"czas": snap.get("czas"), "sprawdzenie": True, "zmiany": pending(snap),
                               "opcje": len((snap.get("decyzja") or {}).get("opcje") or []),
                               "decyzja": (snap.get("decyzja") or {}).get("nazwa"), "oszczednosc_p": snap.get("oszczednosc_p")})
            self.trial = self.trial[-TRIAL_KEEP:]
            self._save_control()

    def add_trial(self, entry: dict) -> None:
        with self.lock:
            self.trial.append(entry)
            self.trial = self.trial[-TRIAL_KEEP:]
            self._save_control()

    def status(self) -> dict:
        with self.lock:
            return {"trwa": self.running, "powtorka": self.replay_running,
                    "sterowanie": {"tryb": self.control.get("tryb"), "debug": self.control.get("debug"),
                                   "przycisk": self.control.get("przycisk", True)},
                    "ostatni_zapis": self._last_write(),
                    "ev": {**{k: self.ev.get(k) for k in ("stan", "teraz_do", "prad", "trzyma", "z_baterii", "cel", "soc")},
                           "auta": {i: {k: a.get(k) for k in ("stan", "teraz_do", "prad", "z_baterii", "cel", "soc")} for i, a in (self.ev.get("auta") or {}).items()}},
                    "eddi": {k: self.eddi.get(k) for k in ("stan", "tryb", "nadwyzka", "bez_slonca", "teraz_w", "siec_w", "dom_w", "grzalka_w")},
                    "nastepny": self.next_run.isoformat(timespec="seconds") if self.next_run else None,
                    "blad": self.last_error, "ma_wynik": self.latest is not None,
                    "alarm": getattr(self, "alarm", None),
                    "licznik": getattr(self, "licznik", None),               # główny CT nie podaje odczytów (bezpiecznik.py)
                    "panele": getattr(self, "panele", None),                 # w dzień brak odczytu mocy paneli (panele.py)
                    "nadmiar": getattr(self, "nadmiar", None),               # słońce idzie do sieci przy pełnej baterii (nadmiar.py)
                    "nadwyzka": getattr(self, "rozdzial", None),             # rozdzielacz nadwyżki słońca (rozdzielacz.py)
                    "falownik_sterownik": getattr(self, "inverter_ctl", None)}

    def snapshot(self) -> dict | None:
        with self.lock:
            return self.latest

    def clear_errors(self) -> int:
        """Usuń zapisane błędy (przebiegi z błędem, ostatni błąd, oznaczenia w dzienniku) – przed ponownym sprawdzeniem."""
        with self.lock:
            before = len(self.history)
            kept = [h for h in self.history if h.get("ok")]
            self.history.clear()
            self.history.extend(kept)
            self.last_error = None
            for row in self.logs:
                row["blad"] = False
            self._save("historia.json", list(self.history))
            return before - len(kept)

    def history_list(self) -> list:
        with self.lock:
            return list(self.history)

    def log_list(self, n: int = 300) -> list:
        with self.lock:
            return list(self.logs)[-n:]

    def debug_bundle(self) -> dict:
        """Zrzut do debugowania (do pobrania): wersja, tryb, urządzenia z encjami, ostatni błąd, ostatnie wpisy.
        BEZ tokenu i adresu HA – bezpieczny do wysłania."""
        from .snapshot import VERSION
        with self.lock:
            devs = json.loads(json.dumps(self.devices))
            snap = self.latest or {}
            return {"app": "eManager", "wersja": VERSION, "czas": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                    "sterowanie": dict(self.control), "urzadzenia": devs,
                    "ostatni_blad": self.last_error,
                    "ostatnie_przeliczenie": {"czas": snap.get("czas"), "decyzja": (snap.get("decyzja") or {}).get("nazwa")},
                    "dni_danych": len(self.days), "polgodziny_dni": len(self.halves),
                    "wpisy": list(self.logs)[-400:]}

    def forecasts_copy(self) -> dict:
        with self.lock:
            return dict(self.forecasts)
