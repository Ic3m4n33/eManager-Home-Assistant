"""Źródła prognozy słońca – z kluczem API albo bez – i ich mądre łączenie.

eManager SAM rozpoznaje format danych z encji HA, więc działa z każdą popularną integracją:

  • Solcast PV Forecast (Marketplace, klucz API – darmowy dla domów, 10 odczytów/dobę)
      atrybut detailedForecast: średnia moc kW na półgodzinę + pasmo P10/P90 („gorszy/lepszy dzień”)
  • Open-Meteo Solar Forecast (Marketplace, BEZ klucza)
      atrybuty wh_period {czas: Wh} albo watts {czas: W}
  • Forecast.Solar (wbudowana w HA, BEZ klucza; płatny klucz = częstsze odczyty)
      czujniki mają tylko sumę dnia → godziny pobieramy akcją forecast_solar.get_forecast
      (tylko ODCZYT – akcja zwraca prognozę, którą HA już ma, niczego nie zmienia)
  • dowolny szablon (lista z czasem i wartością, np. period_start + pv_wh_estimate)
  • dowolny czujnik z samą SUMĄ kWh na dzień → kształt dnia z modelu słońca nad Twoim dachem
  • bez żadnej integracji: zachmurzenie z encji pogody (Met Éireann, Met.no…) – zawsze liczone

Każde źródło jest archiwizowane osobno. Po kilku dniach eManager wie, które trafia najlepiej
NA TWOIM DACHU, i albo wybiera najlepsze, albo miesza kilka (gdy mieszanka okazała się lepsza
w sprawdzianie na przeszłych dniach). Wszystko liczone w kWh na półgodzinę (czas lokalny).
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .data import SLOT_MINUTES, floor_slot

SLOT = timedelta(minutes=SLOT_MINUTES)
Band = tuple  # (P50, P10 | None, P90 | None) w kWh na półgodzinę

# nazwy źródeł (oba języki) – rodzaj → (nazwa, czy wymaga klucza API)
KINDS = {
    "solcast": ({"pl": "Solcast", "en": "Solcast"}, "klucz"),
    "openmeteo": ({"pl": "Open-Meteo Solar Forecast", "en": "Open-Meteo Solar Forecast"}, "bez"),
    "forecastsolar": ({"pl": "Forecast.Solar", "en": "Forecast.Solar"}, "bez"),
    "szablon": ({"pl": "Własny szablon", "en": "Custom template"}, "?"),
    "suma_dnia": ({"pl": "Suma dnia z czujnika", "en": "Daily total from a sensor"}, "?"),
    "chmury": ({"pl": "Pogoda – zachmurzenie", "en": "Weather – cloud cover"}, "bez"),
}

# klucze w listach słowników (szablony i różne integracje): nazwa → jednostka
TIME_KEYS = ("period_start", "datetime", "start", "time", "period")
VALUE_KEYS = (("pv_estimate", "kw"), ("pv_wh_estimate", "wh"), ("wh_period", "wh"), ("energy_wh", "wh"),
              ("wh", "wh"), ("watts", "w"), ("power_w", "w"), ("kwh", "kwh"), ("energy_kwh", "kwh"))


@dataclass
class PVSource:
    id: str                                    # "glowna", id urządzenia albo "chmury" (tylko bez żadnej integracji)
    kind: str                                  # klucz z KINDS
    slots: dict = field(default_factory=dict)  # {początek półgodziny: (P50, P10, P90)}
    name: dict | None = None                   # nazwa nadana przez użytkownika (oba języki)
    missing: list = field(default_factory=list)   # encje, których nie ma w HA

    def label(self) -> dict:
        return self.name or KINDS[self.kind][0]


# ----------------------------------------------------------------------------------------------
# Odczyt formatów
# ----------------------------------------------------------------------------------------------
def _t(v, tz: ZoneInfo) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t.astimezone(tz) if t.tzinfo else t).replace(tzinfo=None)


def _to_slots(points: list[tuple[datetime, float, float | None, float | None]], unit: str) -> dict:
    """[(początek okresu, wartość, P10, P90)] → energia w półgodzinach.
    Długość okresu = najczęstszy odstęp między punktami (15 min, 30 min, 1 h…);
    energia okresu dzielona jest proporcjonalnie na półgodziny, które przykrywa."""
    ok = lambda v: v is None or math.isfinite(v)      # noqa: E731 – „nan” z integracji to brak danych, nie prognoza
    points = sorted((p for p in points if p[1] is not None and all(ok(v) for v in p[1:])), key=lambda p: p[0])
    if not points:
        return {}
    gaps = [(b[0] - a[0]).total_seconds() / 60 for a, b in zip(points, points[1:]) if b[0] > a[0]]
    dt = statistics.mode(gaps) if gaps else 60.0
    dt = min(max(dt, 5.0), 180.0)
    h = dt / 60

    def energy(v):
        if v is None:
            return None
        return {"kw": v * h, "w": v / 1000 * h, "wh": v / 1000, "kwh": v}[unit]

    out: dict = {}
    for t, v, lo, hi in points:
        e = (energy(v), energy(lo), energy(hi))
        end = t + timedelta(minutes=dt)
        s = floor_slot(t)
        while s < end:
            ov = (min(end, s + SLOT) - max(t, s)).total_seconds() / 60
            if ov > 0:
                cur = out.get(s, (0.0, 0.0, 0.0))
                f = ov / dt
                out[s] = (cur[0] + e[0] * f,
                          None if cur[1] is None or e[1] is None else cur[1] + e[1] * f,
                          None if cur[2] is None or e[2] is None else cur[2] + e[2] * f)
            s += SLOT
    # pasmo musi obejmować P50 (zaokrąglenia integracji)
    return {k: (max(0.0, a), None if b is None else max(0.0, min(b, a)), None if c is None else max(c, a))
            for k, (a, b, c) in out.items()}


def parse_attrs(attrs: dict, tz: ZoneInfo) -> tuple[dict, str | None]:
    """Atrybuty encji → ({półgodzina: (P50, P10, P90)}, rodzaj) albo ({}, None), gdy brak szczegółów."""
    attrs = attrs or {}
    # 1) Solcast: detailedForecast (kW średnio na półgodzinę, z pasmem)
    rows = attrs.get("detailedForecast") or attrs.get("DetailedForecast")
    if isinstance(rows, list) and rows:
        pts = []
        for r in rows:
            if not isinstance(r, dict) or (t := _t(r.get("period_start"), tz)) is None:
                continue
            try:
                p = float(r.get("pv_estimate", 0.0))
                pts.append((t, p, float(r.get("pv_estimate10", p)), float(r.get("pv_estimate90", p))))
            except (TypeError, ValueError):
                continue
        if pts:
            return _to_slots(pts, "kw"), "solcast"
    # 2) Open-Meteo Solar Forecast (i stare szablony Forecast.Solar): słownik {czas: Wh} lub {czas: W}
    for key, unit in (("wh_period", "wh"), ("watts", "w")):
        dct = attrs.get(key)
        if isinstance(dct, dict) and dct:
            pts = [(t, float(v), None, None) for k, v in dct.items()
                   if (t := _t(k, tz)) is not None and isinstance(v, (int, float))]
            if pts:
                return _to_slots(pts, unit), "openmeteo"
    # 3) dowolna lista słowników z czasem i wartością (szablony)
    for v in attrs.values():
        if not (isinstance(v, list) and v and isinstance(v[0], dict)):
            continue
        tk = next((k for k in TIME_KEYS if k in v[0]), None)
        vk = next(((k, u) for k, u in VALUE_KEYS if k in v[0]), None)
        if not tk or not vk:
            continue
        pts = []
        for r in v:
            t = _t(r.get(tk), tz)
            if t is None:
                continue
            try:
                pts.append((t, float(r.get(vk[0])), None, None))
            except (TypeError, ValueError):
                continue
        if pts:
            return _to_slots(pts, vk[1]), "szablon"
    return {}, None


def daily_total(st: dict) -> float | None:
    """Stan czujnika jako suma kWh na dzień (Wh też rozumiemy)."""
    try:
        v = float(st.get("state"))
    except (TypeError, ValueError):
        return None
    u = (st.get("attributes") or {}).get("unit_of_measurement", "kWh")
    v = v / 1000 if u == "Wh" else v if u in ("kWh", None, "") else math.nan
    return v if 0 <= v <= MAX_DAY_KWH else None      # „nan”, ujemna albo niemożliwa suma dnia = brak prognozy


MAX_DAY_KWH = 1000.0     # tyle w dobę nie da żaden domowy dach


def _day(slots: dict, d: date) -> dict:
    return {t: v for t, v in slots.items() if t.date() == d}


def discover(states: dict, kind: str = "solcast") -> dict[str, str]:
    """Znajdź encje prognozy po ich ZAWARTOŚCI, nie po nazwie – nazwy encji zależą od języka HA
    (np. „…prognoza_na_dzisiaj”). kind: "solcast" (atrybut detailedForecast) albo "openmeteo" (wh_period).
    → {"RRRR-MM-DD": encja} – jedna na dzień (data pierwszego okresu prognozy)."""
    found: dict[str, list[str]] = {}
    for eid, st in states.items():
        if not eid.startswith("sensor."):
            continue
        a = st.get("attributes") or {}
        day = None
        if kind == "solcast":
            rows = a.get("detailedForecast")
            if isinstance(rows, list) and rows and isinstance(rows[0], dict) and rows[0].get("period_start"):
                day = str(rows[0]["period_start"])[:10]
        else:
            wh = a.get("wh_period")
            if isinstance(wh, dict) and wh and "remaining" not in eid and "pozosta" not in eid:
                day = sorted(str(k) for k in wh)[0][:10]
        if day:
            found.setdefault(day, []).append(eid)
    # przy kilku na ten sam dzień: najpierw te z nazwą integracji, potem najkrótsza nazwa
    tag = "solcast" if kind == "solcast" else "energy_production"
    return {d: sorted(ids, key=lambda e: (tag not in e, len(e)))[0] for d, ids in found.items()}


def discover_solcast(states: dict) -> dict[str, str]:
    return discover(states, "solcast")


def by_offset(found: dict[str, str], today: date) -> dict[int, str | None]:
    """{data: encja} → {0: dziś, 1: jutro, 2: dzień 3}."""
    return {off: found.get((today + timedelta(days=off)).isoformat()) for off in (0, 1, 2)}


# ----------------------------------------------------------------------------------------------
# Czytnik źródeł z jednego przebiegu
# ----------------------------------------------------------------------------------------------
class Reader:
    """shape(dzień) → {półgodzina: kWh} – kształt dnia z modelu słońca × zachmurzenie
    (dla czujników, które podają tylko sumę dnia)."""

    def __init__(self, client, states: dict, tz: ZoneInfo, shape, today: date, registry: dict | None = None):
        self.client, self.states, self.tz, self.shape, self.today = client, states, tz, shape, today
        self.registry = registry or {}           # rejestr HA: z której integracji jest encja
        self._fs: dict | None = None             # Forecast.Solar z akcji (raz na przebieg)

    def forecast_solar(self) -> dict:
        """Godzinowa prognoza Forecast.Solar dla WSZYSTKICH połaci dachu (suma wpisów integracji)."""
        if self._fs is None:
            self._fs = {}
            try:
                for entry in self.client.config_entries("forecast_solar"):
                    resp = self.client.read_service("forecast_solar", "get_forecast",
                                                    {"config_entry": entry, "resolution": "raw"})
                    pts = [(t, float(v), None, None) for k, v in (resp.get("wh_period") or {}).items()
                           if (t := _t(k, self.tz)) is not None and isinstance(v, (int, float))]
                    for t, v in _to_slots(pts, "wh").items():
                        a = self._fs.get(t, (0.0, None, None))
                        self._fs[t] = (a[0] + v[0], None, None)
            except Exception:                    # starsza wersja HA / brak uprawnień → zostaje suma dnia
                self._fs = {}
        return self._fs

    def read(self, sid: str, name: dict | None, by_day: dict[int, str | None]) -> PVSource:
        """by_day: {0: encja na dziś, 1: na jutro, 2: dzień 3}; jedna encja może mieć dane na kilka dni."""
        src = PVSource(sid, "suma_dnia", {}, name)
        kinds = []
        for off, eid in sorted(by_day.items()):
            if not eid:
                continue
            st = self.states.get(eid)
            if st is None:
                src.missing.append(eid)
                continue
            d = self.today + timedelta(days=off)
            slots, kind = parse_attrs(st.get("attributes") or {}, self.tz)
            total = daily_total(st)
            if kind:
                # jednostki w atrybutach bywają niejednoznaczne – suma dnia z czujnika jest pewna;
                # przy rażącej niezgodności (np. ×4) skalujemy kształt do sumy dnia
                mine = _day(slots, d)
                s = sum(v[0] for v in mine.values())
                if total and s > 0.05 and kind != "solcast" and not 0.67 <= total / s <= 1.5:
                    f = total / s
                    slots = {t: tuple(None if x is None else x * f for x in v) for t, v in slots.items()}
                for t, v in slots.items():          # wcześniejsza encja wygrywa dla swojego dnia
                    if t not in src.slots or t.date() == d:
                        src.slots[t] = v
                kinds.append(kind)
                continue
            # godziny z akcji Forecast.Solar tylko dla encji TEJ integracji – inaczej dodany czujnik innej prognozy
            # dostałby po cichu dane z Forecast.Solar, którego nikt nie dodał w Urządzeniach
            mine = (self.registry.get(eid) or {}).get("platforma") == "forecast_solar"
            fs = _day(self.forecast_solar(), d) if mine else {}
            if fs:
                src.slots.update(fs)
                kinds.append("forecastsolar")
                continue
            if total is not None:                   # sama suma dnia → kształt z modelu słońca
                sh = self.shape(d)
                ssum = sum(sh.values())
                if ssum > 0:
                    src.slots.update({t: (total * v / ssum, None, None) for t, v in sh.items()})
                kinds.append("suma_dnia")
        if kinds:
            src.kind = max(set(kinds), key=kinds.index)  # pierwszy rozpoznany rodzaj
        return src


# ----------------------------------------------------------------------------------------------
# Łączenie źródeł
# ----------------------------------------------------------------------------------------------
def gather(reader: Reader, main: dict[int, str | None], extra, archive: dict, starts: list[datetime]) -> list[PVSource]:
    """Źródła prognozy słońca dodane w Urządzeniach (główne + dodatkowe), także te chwilowo bez danych.
    Dziury zapełniamy TYLKO wcześniejszą prognozą tego samego źródła, nigdy innym źródłem."""
    out = [reader.read("glowna", None, main)] if any(main.values()) else []
    for x in extra or ():
        out.append(reader.read(x["id"], x.get("nazwa"), {0: x.get("dzis"), 1: x.get("jutro"), 2: x.get("dzien_3")}))
    for s in out:
        have = {t.date() for t in s.slots}         # dzień podany przez integrację zostaje bez zmian (brak = zero słońca)
        for t in starts:
            v = ((archive.get(t.strftime("%Y-%m-%dT%H:%M")) or {}).get("zrodla") or {}).get(s.id)
            if v is not None and t.date() not in have:
                s.slots[t] = (float(v), None, None)
        if not have and any("solcast" in (e or "") for e in (main.values() if s.id == "glowna" else ())):
            s.kind = "solcast"                     # nazwa źródła, gdy żyje tylko z zapisu
        # dni 3 i 4 (poza horyzontem integracji): powtarzamy ostatni dzień z danymi tego źródła
        for t in starts:
            prev = s.slots.get(t - timedelta(days=1))
            if t not in s.slots and prev is not None and t.date() >= starts[0].date() + timedelta(days=2):
                s.slots[t] = (prev[0], None, None)
    return out


def uncovered(sources: list[PVSource], sun: dict) -> bool:
    """Czy w najbliższej dobie brakuje prognozy na ponad 2 godziny dnia? sun: {półgodzina: kWh czystego nieba}."""
    return sum(1 for t, v in sun.items() if v > 0.05 and not any(t in s.slots for s in sources)) > 4


def combine(sources: list[PVSource], mode: dict | None, starts: list[datetime], share_slots: int = 48):
    """→ (P50, P10, P90 – listy dla każdej półgodziny; udział źródeł w energii najbliższej doby {id: część}).

    mode z nauki: {"tryb": "mix", "wagi": {id: w}} albo {"tryb": "najlepsze", "id": ...}.
    Bez nauki: pierwsze źródło z danymi (kolejność: główne, dodatkowe)."""
    by_id = {s.id: s for s in sources}
    if mode and mode.get("tryb") == "mix":
        weights = {i: w for i, w in mode["wagi"].items() if i in by_id}
    elif mode and mode.get("tryb") == "najlepsze" and mode.get("id") in by_id:
        weights = {mode["id"]: 1.0}
    else:
        weights = {}
    order = [s for s in sources if s.slots]
    p50, p10, p90, used = [], [], [], {}
    for n_t, t in enumerate(starts):
        have = [(by_id[i], w) for i, w in weights.items() if t in by_id[i].slots]
        if not have:                            # brak wyuczonych wag dla tej półgodziny → pierwsze z danymi
            first = next((s for s in order if t in s.slots), None)
            have = [(first, 1.0)] if first else []
        if not have:
            p50.append(0.0); p10.append(None); p90.append(None)
            continue
        ws = sum(w for _, w in have)
        v = sum(s.slots[t][0] * w for s, w in have) / ws
        p50.append(v)
        if n_t < share_slots:
            for s, w in have:
                used[s.id] = used.get(s.id, 0.0) + (w / ws) * max(v, 1e-6)
        # pasmo: względny rozrzut źródła, które je podaje (Solcast), przeniesiony na wynik
        bs = next((s for s, _ in have if s.slots[t][1] is not None), None) or \
            next((s for s in sources if t in s.slots and s.slots[t][1] is not None), None)
        if bs is not None and bs.slots[t][0] > 1e-6:
            b = bs.slots[t]
            p10.append(min(v, v * b[1] / b[0])); p90.append(max(v, v * b[2] / b[0]))
        elif bs is not None:
            p10.append(min(v, bs.slots[t][1])); p90.append(max(v, bs.slots[t][2]))
        else:
            p10.append(None); p90.append(None)
    n = sum(used.values()) or 1.0
    return p50, p10, p90, {i: round(u / n, 3) for i, u in used.items()}
