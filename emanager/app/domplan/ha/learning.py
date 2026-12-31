"""Uczenie się na własnych błędach.

Każdy przebieg zapisuje prognozę „na dzień przed” (SUROWĄ – przed korektami). Gdy minie
dana półgodzina, mamy pomiar. Z par (prognoza, pomiar) liczymy:

  • SŁOŃCE – stosunek „naprawdę / prognoza” dla każdego minionego dnia. Średni błąd koryguje
    prognozę TYLKO W DÓŁ (np. Met Éireann stale zawyża słońce o 15 % → mnożnik 0,85; gdy dni są bardzo
    rozrzucone, korekta jest słabsza), a rozrzut (10. i 90.
    percentyl) wyznacza wariant „pochmurny” i „słoneczny” – na tej podstawie eManager
    decyduje, czy w nocy ładować baterię, czy zostawić miejsce na słońce.
  • ZUŻYCIE – średni błąd dla każdej godziny doby (np. niedoszacowane wieczory),
    ściągany do zera, dopóki danych jest mało (żeby kilka dziwnych dni nie namieszało).

Nowsze dni ważą więcej (połowa wagi po 10 dniach dla słońca, po 7 dla zużycia).
Korekty liczone są zawsze względem prognoz surowych, więc nie nakładają się same na siebie.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, time, timedelta

import numpy as np

MIN_PV_DAYS = 5          # od tylu dni słońce jest korygowane
MIN_LOAD_DAYS = 3        # od tylu dni zużycie jest korygowane
PV_HALF_LIFE = 10.0
LOAD_HALF_LIFE = 7.0
LEARN_DAYS = 7           # tyle ostatnich PEŁNYCH dni bierze udział w nauce
BLEND_DAYS = 2           # nauka z dziś, wczoraj i przedwczoraj przechodzi w siebie płynnie (bez skoku o północy)
SHRINK = 8.0             # „ściąganie do zera”: waga n / (n + SHRINK)


@dataclass
class Learned:
    pv_days: int = 0
    pv_p10: float | None = None        # stosunek pomiar/prognoza – 10. percentyl (dzień gorszy niż prognoza)
    pv_p50: float | None = None        # mediana – mnożnik korekty
    pv_p90: float | None = None
    pv_k: float | None = None          # mnożnik korekty: średni błąd ważony kWh, tym bliżej 1, im większy rozrzut dni
    pv_history: list = field(default_factory=list)      # [(data, prognoza kWh, pomiar kWh)]
    load_days: int = 0
    load_bias: list = field(default_factory=lambda: [0.0] * 24)   # kWh na półgodzinę, dla każdej godziny
    pv_mae: float | None = None                         # średni błąd prognozy PV (kWh na półgodzinę, za dnia)
    load_mae_before: float | None = None
    load_mae_after: float | None = None
    sources: dict = field(default_factory=dict)        # trafność każdego źródła prognozy słońca
    pv_mode: dict | None = None                         # jak łączyć źródła (None = domyślna kolejność)

    @property
    def pv_active(self) -> bool:
        return self.pv_days >= MIN_PV_DAYS and self.pv_p50 is not None

    @property
    def load_active(self) -> bool:
        return self.load_days >= MIN_LOAD_DAYS

    def pv_seen(self) -> float:
        """Ile razy więcej (mniej) słońca niż w prognozie było ostatnio – do pokazania i do środka rozrzutu, nie do korekty."""
        k = self.pv_p50 if self.pv_k is None else self.pv_k
        return float(np.clip(k, 0.6, 1.5)) if self.pv_active else 1.0

    def pv_scale(self) -> float:
        """Mnożnik prognozy: tylko w dół. Kilka ciemnych dni, w których słońca było więcej, niż zapowiadano (31.12.2026: 0,5–4,7 kWh dziennie),
        podniosło jutrzejsze 9,5 kWh do 13 i skasowało nocne ładowanie. Tydzień to za mało danych, żeby liczyć na słońce, którego prognoza nie widzi;
        pomyłka w drugą stronę kosztuje tylko trochę taniego prądu."""
        return min(1.0, self.pv_seen())

    def pv_spread(self) -> tuple[float, float] | None:
        """Mnożniki wariantu pochmurnego i słonecznego względem prognozy już skorygowanej."""
        if not self.pv_active:
            return None
        k = self.pv_seen()                       # sam rozrzut: dni lepsze od prognozy nie mogą jej podnosić tylnymi drzwiami
        lo = float(np.clip(self.pv_p10 / k, 0.3, 1.0))
        hi = float(np.clip(self.pv_p90 / k, 1.0, 2.0))
        return lo, hi

    def to_dict(self) -> dict:
        d = asdict(self)
        d.update(pv_active=self.pv_active, load_active=self.load_active, pv_scale=self.pv_scale(), pv_seen=self.pv_seen(),
                 pv_spread=self.pv_spread())
        return d


def _wquantile(x: np.ndarray, w: np.ndarray, q: float) -> float:
    o = np.argsort(x)
    x, w = x[o], w[o]
    c = np.cumsum(w) - 0.5 * w
    return float(np.interp(q * w.sum(), c, x))


def _trusted_scale(r: np.ndarray, w: np.ndarray) -> float:
    """Mnożnik korekty ściągnięty do 1 o tyle, ile w odchyleniu może być przypadku. r: pomiar/prognoza dla dni.
    Wagi w zawierają prognozowane kWh, bo dzień 0,6 → 1,1 kWh to „1,8×”, a mówi mniej niż dzień 8 → 8 kWh.
    Stały błąd (każdy dzień +12 %) korygujemy prawie w całości; gdy raz jest 0,3×, a raz 2×, wynik z tygodnia
    to głównie pogoda, nie błąd źródła, i poprawianie nim jutra pogarsza prognozę."""
    m = float(np.average(r, weights=w))
    d = m - 1.0
    if abs(d) < 1e-9 or len(r) < 2:
        return m
    n_eff = w.sum() ** 2 / (w ** 2).sum()
    se2 = np.average((r - m) ** 2, weights=w) / max(n_eff - 1.0, 1.0)
    return float(1.0 + d * max(0.0, 1.0 - se2 / d ** 2))


def window_start(now: datetime) -> datetime:
    """Początek danych do nauki: zawsze północ. Okno liczone od bieżącej półgodziny gubiło najstarszy dzień
    o 04:30 (< 40 z 48 półgodzin), więc korekta słońca skakała w środku nocnego ładowania bez nowych danych."""
    return datetime.combine(now.date() - timedelta(days=LEARN_DAYS + BLEND_DAYS), time(0))


def _source_pv(f: dict, mode: dict | None, ids: list[str]) -> float | None:
    """Archiwalna prognoza słońca z TEGO źródła (lub mieszanki), z którego plan korzysta teraz; None = nie było go.
    Wspólne pole „pv” zawiera to, co było wybrane danego dnia (np. raz Solcast, raz zachmurzenie), a mnożnik
    policzony z jednego źródła nie pasuje do drugiego."""
    z = f.get("zrodla") or {}
    if not z:                                    # zapis ze starej wersji, bez podziału na źródła
        return f["pv"]
    if mode and mode.get("tryb") == "mix":
        have = [(z[i], w) for i, w in mode["wagi"].items() if z.get(i) is not None]
        ws = sum(w for _, w in have)
        return sum(v * w for v, w in have) / ws if ws else None
    order = [mode["id"]] if mode else ids        # bez oceny plan bierze pierwsze źródło z danymi – tu tak samo
    return next((z[i] for i in order if z.get(i) is not None), None)


def learn(archive: dict, actual: list, now: datetime, ids: list[str] | tuple = ("glowna",)) -> Learned:
    """Nauka bez skoku o północy. Jeden nowy dzień potrafił zmienić mnożnik słońca z 1,0 na 1,5 między 23:56 a 00:01
    (koszt 48 h: −£1,08), bo o północy cały dochodził do nauki, a najstarszy cały z niej wypadał. Teraz liczy się
    średnia z nauki na koniec trzech ostatnich dni, z wagami przesuwającymi się równo przez dobę: o 00:00 nowy dzień
    waży zero, a potem rośnie."""
    f = (now - datetime.combine(now.date(), time(0))) / timedelta(days=1)
    parts = [(_learn_until(archive, actual, now.date() - timedelta(days=k), ids), w / BLEND_DAYS)
             for k, w in enumerate((f, *[1.0] * (BLEND_DAYS - 1), 1 - f))]
    L = parts[0][0]                                     # dane do pokazania (dni, trafność) – najnowsze
    on = [(p, w) for p, w in parts if p.pv_active]
    if on:
        scales = sum(w * p.pv_seen() for p, w in parts)           # nauka jeszcze nieczynna = bez korekty (×1)
        n = sum(w for _, w in on)
        low, high = [sum(w * p.pv_spread()[i] for p, w in on) / n if n else on[0][0].pv_spread()[i] for i in (0, 1)]
        L.pv_days, L.pv_k = max(p.pv_days for p, _ in on), scales
        L.pv_p10, L.pv_p90 = low * scales, high * scales
        L.pv_p50 = scales if L.pv_p50 is None else L.pv_p50
    L.load_bias = [round(sum(w * p.load_bias[h] for p, w in parts if p.load_active), 4) for h in range(24)] \
        if any(p.load_active for p, _ in parts) else L.load_bias
    L.load_days = max(p.load_days for p, _ in parts)
    L.pv_mode = _blend_modes([(p.pv_mode, w) for p, w in parts], ids)
    return L


def _blend_modes(modes: list, ids: list[str] | tuple) -> dict | None:
    """Wybór źródeł prognozy też zmienia się stopniowo: wagi są średnią z kolejnych dni."""
    first = lambda m: (m["wagi"] if m["tryb"] == "mix" else {m["id"]: 1.0}) if m else {ids[0]: 1.0} if ids else {}      # noqa: E731
    new = modes[0][0]
    old = [m for m, _ in modes if m]
    if not old or all(m and first(m) == first(new) for m, _ in modes):
        return new
    out: dict = {}
    for m, w in modes:
        for i, v in first(m).items():
            out[i] = out.get(i, 0.0) + w * v
    base = new or old[0]
    return {"tryb": "mix", "wagi": {i: round(v, 4) for i, v in out.items() if v > 0}, "blad": base["blad"],
            "blad_najlepszego": base.get("blad_najlepszego", base["blad"])}


def _learn_until(archive: dict, actual: list, today, ids: list[str] | tuple) -> Learned:
    """Czego nauczyły go pełne dni przed `today` (LEARN_DAYS ostatnich).
    archive: {"YYYY-MM-DDTHH:MM": {"pv": kWh, "zu": kWh, ...}} – surowe prognozy z wyprzedzeniem;
    actual: [(start, zużycie kWh | None, PV kWh | None)] – pomiary;
    ids: źródła prognozy słońca dodane w Urządzeniach – inne (np. dawny zapis zachmurzenia) się nie liczą."""
    L = Learned()
    actual = [x for x in actual if today - timedelta(days=LEARN_DAYS) <= x[0].date() < today]
    L.sources, L.pv_mode = score_sources(archive, actual, today, ids)
    pairs = []
    for t, zu, pv in actual:
        f = archive.get(t.strftime("%Y-%m-%dT%H:%M"))
        if f is not None and zu is not None and pv is not None and t.date() < today:
            pairs.append((t, _source_pv(f, L.pv_mode, ids), pv, f["zu"], zu))
    if not pairs:
        return L
    # ---- słońce: dzień po dniu
    by_day: dict = {}
    for t, fpv, apv, _, _ in pairs:
        if fpv is None:
            continue
        by_day.setdefault(t.date(), []).append((fpv, apv))
    rat, wts, kwh = [], [], []
    for d, rows in sorted(by_day.items()):
        if len(rows) < 40:
            continue
        fc, ac = sum(r[0] for r in rows), sum(r[1] for r in rows)
        L.pv_history.append((d.isoformat(), round(fc, 2), round(ac, 2)))
        # dni prawie bez słońca nic nie mówią o błędzie, a równe 0 przez całą dobę to wyłączone panele, nie pogoda
        if fc >= 0.5 and ac > 0:
            rat.append(ac / fc)
            wts.append(0.5 ** ((today - d).days / PV_HALF_LIFE))
            kwh.append(fc)
    L.pv_days = len(rat)
    if rat:
        r, w = np.array(rat), np.array(wts)
        L.pv_p10, L.pv_p50, L.pv_p90 = (_wquantile(r, w, q) for q in (0.1, 0.5, 0.9))
        L.pv_k = _trusted_scale(r, w * np.array(kwh))
    day_pairs = [(p[1], p[2]) for p in pairs if p[1] is not None and (p[1] > 0.01 or p[2] > 0.01)]
    if day_pairs:
        L.pv_mae = round(float(np.mean([abs(a - f) for f, a in day_pairs])), 4)
    # ---- zużycie: błąd dla każdej godziny doby
    err = np.zeros(24); wsum = np.zeros(24); cnt = np.zeros(24)
    days = set()
    for t, _, _, fzu, azu in pairs:
        w = 0.5 ** ((today - t.date()).days / LOAD_HALF_LIFE)
        err[t.hour] += w * (azu - fzu); wsum[t.hour] += w; cnt[t.hour] += 1
        days.add(t.date())
    L.load_days = len(days)
    bias = np.where(wsum > 0, err / np.maximum(wsum, 1e-9), 0.0) * (cnt / (cnt + SHRINK))
    L.load_bias = [round(float(b), 4) for b in bias]
    a = np.array([[p[3], p[4], bias[p[0].hour]] for p in pairs])
    L.load_mae_before = round(float(np.mean(np.abs(a[:, 1] - a[:, 0]))), 4)
    L.load_mae_after = round(float(np.mean(np.abs(a[:, 1] - np.maximum(0.02, a[:, 0] + a[:, 2])))), 4)
    return L


def _daily_scale(rows_by_day: dict) -> float:
    """Mediana stosunku „pomiar / prognoza” z pełnych dni – usuwa stałe zawyżanie/zaniżanie źródła."""
    r = [a / f for rows in rows_by_day.values()
         if len(rows) >= 40 and (f := sum(f for f, _ in rows)) >= 0.5 and (a := sum(a for _, a in rows)) > 0]
    return float(np.clip(np.median(r), 0.5, 2.0)) if r else 1.0


def _mae(rows, scale: float) -> float | None:
    e = [abs(a - scale * f) for f, a in rows if f > 0.01 or a > 0.01]
    return float(np.mean(e)) if e else None


BEST_GAIN = 0.90       # jedno źródło musi być ≥ 10 % lepsze od mieszanki, inaczej bierzemy mieszankę


def score_sources(archive: dict, actual: list, today, ids: list[str] | tuple) -> tuple[dict, dict | None]:
    """Które źródło prognozy słońca trafia najlepiej na TYM dachu?

    Każde źródło oceniane jest po usunięciu jego stałego błędu (np. Open-Meteo stale +12 %),
    bo ten i tak koryguje nauka – liczy się, czy dobrze trafia w KSZTAŁT pogody.
    Gdy ≥ 2 źródła mają ≥ 5 pełnych dni: mieszanka (wagi 1/błąd² uśrednione z równymi) sprawdzona na tych samych
    dniach; pojedyncze źródło wygrywa tylko, gdy jest od niej wyraźnie lepsze. Przy kilku dniach danych różnice
    rzędu kilku % to przypadek – wybór „najlepszego” przeskakiwał co parę dni i odrzucał połowę informacji."""
    per: dict = {}
    for t, _, a in actual:
        if a is None or t.date() >= today:
            continue
        f = archive.get(t.strftime("%Y-%m-%dT%H:%M"))
        for sid, v in ((f or {}).get("zrodla") or {}).items():
            if v is not None and sid in ids:
                per.setdefault(sid, {}).setdefault(t.date(), {})[t] = (float(v), float(a))
    out, rows_of = {}, {}
    for sid, days in per.items():
        full = {d: list(r.values()) for d, r in days.items() if len(r) >= 40 and any(a > 0 for _, a in r.values())}
        if not full:
            continue
        sc = _daily_scale(full)
        rows = [x for r in full.values() for x in r]
        m = _mae(rows, sc)
        out[sid] = {"dni": len(full), "skala": round(sc, 3), "blad": None if m is None else round(m, 4)}
        rows_of[sid] = {t: v for d in full for t, v in days[d].items()}
    q = [s for s in out if out[s]["dni"] >= MIN_PV_DAYS and out[s]["blad"]]
    if len(q) < 2:                               # nie ma z czym porównać – zostaje domyślna kolejność
        return out, None
    best = min(q, key=lambda s: out[s]["blad"])
    w = {s: 1 / max(out[s]["blad"], 1e-4) ** 2 for s in q}
    tot = sum(w.values())
    # w połowie drogi do równych wag: różnica błędów z tygodnia to w dużej części przypadek
    w = {s: round(0.5 * v / tot + 0.5 / len(q), 3) for s, v in w.items()}
    common = set.intersection(*(set(rows_of[s]) for s in q))
    by_day: dict = {}
    for t in common:
        fb = sum(w[s] * rows_of[s][t][0] for s in q)
        by_day.setdefault(t.date(), []).append((fb, rows_of[q[0]][t][1], rows_of[best][t][0]))
    mix_rows = {d: [(fb, a) for fb, a, _ in r] for d, r in by_day.items()}
    best_rows = {d: [(fbest, a) for _, a, fbest in r] for d, r in by_day.items()}
    m_mix = _mae([x for r in mix_rows.values() for x in r], _daily_scale(mix_rows))
    m_best = _mae([x for r in best_rows.values() for x in r], out[best]["skala"])
    if m_mix is not None and m_best is not None and m_best >= BEST_GAIN * m_mix:
        return out, {"tryb": "mix", "wagi": w, "blad": round(m_mix, 4), "blad_najlepszego": round(m_best, 4)}
    return out, {"tryb": "najlepsze", "id": best, "blad": out[best]["blad"],
                 "blad_mieszanki": None if m_mix is None else round(m_mix, 4)}


def correct_load(load: np.ndarray, starts: list[datetime], learned: Learned) -> np.ndarray:
    if not learned.load_active:
        return load
    b = np.array([learned.load_bias[t.hour] for t in starts])
    return np.maximum(0.02, load + b)
