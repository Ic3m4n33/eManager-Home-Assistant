"""Uczenie się na własnych błędach.

Każdy przebieg zapisuje prognozę „na dzień przed” (SUROWĄ – przed korektami). Gdy doba minie, powstaje z niej
jeden zapis dnia: prognozy i pomiary co pół godziny. Zapisy dni zostają ponad rok (nauka.json), bo dni
podobnych do jutra, np. słonecznych w grudniu, zbiera się tylko kilka w miesiącu.

Zanim cokolwiek z tego wpłynie na plan, muszą być spełnione DWA warunki:
  1. dość dni DO PORÓWNANIA – próg zależy od tego, czego dotyczy nauka (słońce: 7 słonecznych dni z podobnej pory
     roku, osobno 7 pochmurnych; zużycie domu: 7 dni, najlepiej 28);
  2. na minionych dniach poprawka naprawdę zmniejszyła błąd, sprawdzana zawsze na dniu, z którego się NIE uczyła.
Potem wpływ rośnie razem z liczbą dni. Gdy któryś warunek nie jest spełniony, plan bierze surową prognozę.

  • SŁOŃCE – stosunek „naprawdę / prognoza”. Średni błąd koryguje prognozę TYLKO W DÓŁ, a rozrzut (10. i 90.
    percentyl) wyznacza wariant pochmurny i słoneczny. Dni słoneczne i pochmurne uczą się osobno: w ciemny dzień
    0,6 kWh zamiast 1,1 nie mówi nic o tym, ile da dzień zapowiadany na 10 kWh.
  • ZUŻYCIE – średni błąd dla każdej godziny doby (np. niedoszacowane wieczory).

Korekty liczone są zawsze względem prognoz surowych, więc nie nakładają się same na siebie.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta

import numpy as np

from ..forecast import _trust

MIN_SUN_DAYS = 7         # tyle dni tego samego rodzaju (słonecznych albo pochmurnych) musi być do porównania
FULL_SUN_DAYS = 14       # od tylu dni poprawka słońca działa w całości; przy 7 w połowie
MIN_LOAD_DAYS = 7        # od tylu dni zużycie może być korygowane
LOAD_DAYS = 28           # tyle ostatnich dni uczy zużycia (4 pełne tygodnie)
SUNNY = 0.40             # dzień słoneczny: zapowiedziane co najmniej 40 % tego, co te panele dają w najlepsze dni o tej porze roku
SUNNY_RAMP = (0.30, 0.50)  # pomiędzy: płynne przejście, żeby 39 → 41 % niczego nie przestawiało
MIN_SUN_KWH = 0.5        # dzień prawie bez słońca nic nie mówi o błędzie
SEASON_DAYS = 60         # słońce porównujemy z dniami o podobnej wysokości słońca: do 60 dni wstecz…
YEAR_DAYS = 45           # …albo ± 45 dni od tej samej daty rok temu
PV_HALF_LIFE = 30.0
LOAD_HALF_LIFE = 14.0
BLEND_DAYS = 2           # nauka z dziś, wczoraj i przedwczoraj przechodzi w siebie płynnie (bez skoku o północy)
SHRINK = 16.0            # „ściąganie do zera” poprawki godziny: waga n / (n + SHRINK), n = liczba półgodzin
FULL = 40                # z tylu z 48 półgodzin powstaje pełny dzień
SOURCE_DAYS = 40         # najwyżej tyle ostatnich dni ocenia źródła prognozy słońca
KEEP_DAYS = 400          # zapisy dni zostają ponad rok
REDO_DAYS = 8            # w tylu ostatnich dniach późno odzyskany pomiar jeszcze poprawia zapis


@dataclass
class Learned:
    pv_days: int = 0                   # dni SŁONECZNE do porównania
    pv_dark_days: int = 0              # pochmurne
    pv_need: int = MIN_SUN_DAYS
    pv_k: float = 1.0                  # poprawka dni słonecznych, która działa w planie (1 = bez poprawki)
    pv_k_dark: float = 1.0
    pv_mean: float = 1.0               # ile razy więcej (mniej) słońca niż w prognozie było w dni słoneczne
    pv_range: list | None = None       # (waga 0–1, dół, góra): rozrzut dni słonecznych względem prognozy po poprawce
    pv_range_dark: list | None = None
    pv_better: bool = False            # poprawka dni słonecznych sprawdziła się na dniach, z których się nie uczyła
    pv_best: float | None = None       # najlepszy dzień tych paneli ÷ model czystego nieba (model nie zna kąta dachu)
    pv_history: list = field(default_factory=list)      # [(data, prognoza kWh, pomiar kWh)] – ostatnie dni
    load_days: int = 0
    load_need: int = MIN_LOAD_DAYS
    load_best: int = LOAD_DAYS
    load_better: bool = False
    load_bias: list = field(default_factory=lambda: [0.0] * 24)   # kWh na półgodzinę, dla każdej godziny
    pv_mae: float | None = None                         # średni błąd prognozy PV (kWh na półgodzinę, za dnia)
    load_mae_before: float | None = None                # błąd zużycia na dniach, z których poprawka się NIE uczyła
    load_mae_after: float | None = None
    sources: dict = field(default_factory=dict)        # trafność każdego źródła prognozy słońca
    pv_mode: dict | None = None                         # jak łączyć źródła (None = domyślna kolejność)

    @property
    def pv_active(self) -> bool:
        """Czy poprawka dni słonecznych działa w planie."""
        return self.pv_k < 0.995

    @property
    def load_active(self) -> bool:
        return self.load_days >= MIN_LOAD_DAYS and any(self.load_bias)

    def _sunny(self, share: float | None) -> float:
        lo, hi = SUNNY_RAMP
        return 1.0 if share is None else float(np.clip((share - lo) / (hi - lo), 0.0, 1.0))

    def pv_scale(self, share: float | None = None) -> float:
        """Mnożnik prognozy dnia, w którym zapowiedziano `share` słońca najlepszego dnia: tylko w dół. Kilka ciemnych dni,
        w których słońca było więcej, niż zapowiadano (31.12.2026), podniosło jutrzejsze 9,5 kWh do 13 i skasowało nocne
        ładowanie; pomyłka w drugą stronę kosztuje tylko trochę taniego prądu."""
        s = self._sunny(share)
        return min(1.0, s * self.pv_k + (1 - s) * self.pv_k_dark)

    def pv_spread(self, share: float | None = None) -> tuple[float, float, float] | None:
        """(dół, góra, waga): rozrzut z własnych pomiarów względem prognozy po poprawce. Waga < 1 = jeszcze częściowo pasmo źródła."""
        s = self._sunny(share)
        have = [(w * r[0], r) for w, r in ((s, self.pv_range), (1 - s, self.pv_range_dark)) if r and w * r[0] > 0]
        if not have:
            return None
        n = sum(w for w, _ in have)
        return sum(w * r[1] for w, r in have) / n, sum(w * r[2] for w, r in have) / n, min(1.0, n)

    def band(self, days: list, pv: list, p10: list, p90: list, err: float, shares: dict) -> tuple[list, list] | None:
        """Pasmo słońca dla każdej półgodziny planu: własny rozrzut tam, gdzie jest dość dni tego rodzaju, a gdzie indziej pasmo
        źródła albo ostrożny domyślny błąd. None = nie ma ani jednego, ani drugiego (plan przyjmie domyślny błąd)."""
        sp = {d: self.pv_spread(shares.get(d)) for d in set(days)}
        if not any(sp.values()):
            return (list(p10), list(p90)) if any(v is not None for v in p10) else None
        e = max(0.08, min(err, 0.5)) * 0.7               # to samo założenie, które robi plan bez żadnego pasma
        lo, hi = [], []
        for d, v, a, b in zip(days, pv, p10, p90):
            a, b = (v * (1 - e), v * (1 + e)) if a is None or b is None else (a, b)
            if sp[d]:
                f0, f1, w = sp[d]
                a, b = w * v * f0 + (1 - w) * a, w * v * f1 + (1 - w) * b
            lo.append(float(a))
            hi.append(float(b))
        return lo, hi

    def to_dict(self) -> dict:
        d = asdict(self)
        d.update(pv_active=self.pv_active, load_active=self.load_active, pv_scale=self.pv_scale())
        return d


def window_start(now: datetime) -> datetime:
    """Początek pomiarów do pokazania i porównań: zawsze północ (okno od bieżącej półgodziny gubiło najstarszy dzień o 04:30)."""
    return datetime.combine(now.date() - timedelta(days=9), time(0))


# ---- zapis dnia ------------------------------------------------------------------------------------------------
def day_records(archive: dict, actual: list, now: datetime, full=None, kwp: float | None = None, ents: dict | None = None) -> dict:
    """Skończone dni z prognozą zrobioną dzień wcześniej → {data: zapis}.
    full(dzień) → kWh z modelu czystego nieba; kwp i ents (źródło → encja) pozwalają pominąć dni sprzed zmiany paneli albo prognozy."""
    act: dict = {}
    for t, zu, pv in actual:
        if t.date() < now.date():
            act.setdefault(t.date(), {})[t.hour * 2 + t.minute // 30] = (zu, pv)
    out = {}
    r4 = lambda v: None if v is None else round(float(v), 3)                       # noqa: E731
    for d, rows in act.items():
        f = [archive.get(f"{d.isoformat()}T{i // 2:02d}:{i % 2 * 30:02d}") for i in range(48)]
        if sum(x is not None for x in f) < FULL:
            continue
        ids = sorted({i for x in f if x for i in x.get("zrodla") or {}})
        out[d.isoformat()] = {
            "p": [None if x is None else r4(x.get("pv")) for x in f], "u": [None if x is None else r4(x.get("zu")) for x in f],
            **({"z": {i: [None if x is None else r4((x.get("zrodla") or {}).get(i)) for x in f] for i in ids}} if ids else {}),
            "rp": [r4((rows.get(i) or (None, None))[1]) for i in range(48)], "ru": [r4((rows.get(i) or (None, None))[0]) for i in range(48)],
            **({"max": round(float(full(d)), 2)} if full else {}), **({"kwp": round(float(kwp), 2)} if kwp else {}),
            **({"e": {i: ents[i] for i in ids if ents.get(i)}} if ents else {})}
    return out


def merge_days(past: dict | None, new: dict, now: datetime) -> dict:
    """Stare zapisy + nowe. Zapis dnia jest stały: w ostatnich dniach nowy zastępuje stary, jeśli ma nie mniej pomiarów
    (Home Assistant po kilku dniach kasuje historię i dawny dzień wracałby pusty)."""
    good = lambda r: sum(v is not None for v in r["rp"]) + sum(v is not None for v in r["ru"])        # noqa: E731
    out = {d: r for d, r in (past or {}).items() if _valid(r)}
    fresh = (now.date() - timedelta(days=REDO_DAYS)).isoformat()
    for d, r in new.items():
        old = out.get(d)
        if old is None:
            out[d] = r
        elif d >= fresh and good(r) >= good(old):
            out[d] = {**r, **{k: old[k] for k in ("max", "kwp", "e") if k in old}}      # to, co obowiązywało tamtego dnia, zostaje
    cut = (now.date() - timedelta(days=KEEP_DAYS)).isoformat()
    return {d: out[d] for d in sorted(out) if cut <= d < now.date().isoformat()}


def _valid(r) -> bool:
    try:
        return all(isinstance(r[k], list) and len(r[k]) == 48 and all(v is None or isinstance(v, (int, float)) for v in r[k]) for k in ("p", "u", "rp", "ru")) \
            and all(len(v) == 48 for v in (r.get("z") or {}).values())
    except (KeyError, TypeError, AttributeError):
        return False


class _Day:
    """Zapis dnia jako tablice (nan = brak)."""

    def __init__(self, iso: str, r: dict, kwp: float | None, ents: dict | None):
        a = lambda v: np.array(v, dtype=float)                                     # noqa: E731
        self.d, self.p, self.u, self.rp, self.ru = date.fromisoformat(iso), a(r["p"]), a(r["u"]), a(r["rp"]), a(r["ru"])
        self.z = {i: a(v) for i, v in (r.get("z") or {}).items()}
        for i in [i for i in self.z if (r.get("e") or {}).get(i, (ents or {}).get(i)) != (ents or {}).get(i)]:
            del self.z[i]                                # pod tym samym źródłem była wtedy inna prognoza
        self.named = bool(r.get("z"))
        self.max = r.get("max")
        # inne panele niż dziś albo zero przez całą dobę (wyłączone, awaria): to nie pogoda ani błąd prognozy
        k = r.get("kwp")
        self.sun = not (k and kwp and abs(k / kwp - 1) > 0.05) and (~np.isnan(self.rp)).sum() >= FULL and np.nansum(self.rp) > 0

    def source(self, mode: dict | None, ids) -> np.ndarray | None:
        """Prognoza z TEGO źródła (lub mieszanki), z którego plan korzysta teraz; None = nie było go. Pole „p” zawiera to, co było
        wybrane danego dnia, a mnożnik policzony z jednego źródła nie pasuje do drugiego."""
        if not self.named:                               # zapis ze starej wersji, bez podziału na źródła
            return self.p
        if mode and mode.get("tryb") == "mix":
            have = [(self.z[i], w) for i, w in mode["wagi"].items() if i in self.z]
            if not have:
                return None
            ws = sum(np.where(np.isnan(v), 0.0, w) for v, w in have)
            with np.errstate(invalid="ignore", divide="ignore"):
                return np.where(ws > 0, sum(np.nan_to_num(v) * w for v, w in have) / ws, np.nan)
        order = [mode["id"]] if mode else ids            # bez oceny plan bierze pierwsze źródło z danymi – tu tak samo
        out = np.full(48, np.nan)
        for i in order:
            if i in self.z:
                out = np.where(np.isnan(out), self.z[i], out)
        return None if np.isnan(out).all() else out

    def pair(self, fc: np.ndarray | None) -> tuple[float, float] | None:
        """(prognoza, pomiar) kWh z półgodzin, które mają jedno i drugie; None = dzień niepełny."""
        if fc is None:
            return None
        ok = ~np.isnan(fc) & ~np.isnan(self.rp)
        return (float(fc[ok].sum()), float(self.rp[ok].sum())) if ok.sum() >= FULL else None

    def sunny(self, kwh: float, best: float | None) -> bool:
        return not (self.max and best) or kwh / (self.max * best) >= SUNNY


def _season_age(d: date, today: date) -> float | None:
    """Ile „dni temu” był ten dzień dla nauki słońca; None = inna pora roku."""
    n = (today - d).days
    if n <= SEASON_DAYS:
        return float(n)
    return float(SEASON_DAYS / 2 + abs(n - 365)) if abs(n - 365) <= YEAR_DAYS else None


def _best_day(days: list, ids, ahead: list) -> float | None:
    """Ile razy więcej niż model czystego nieba dają te panele w najlepszy dzień. Model liczy płaskie panele, a zimą dach o dobrym kącie daje
    trzy razy tyle, więc bez tego prawie każdy grudniowy dzień byłby „słoneczny”. Drugi najlepszy wynik (jeden błędny odczyt się nie liczy),
    ale nie mniej niż najbliższe dni planu: po ciemnym miesiącu dni po 2 kWh nie uczą niczego o jutrze zapowiadanym na 9."""
    v = sorted((x / d.max for d in days if d.max and d.max > 0.1 for p in [d.pair(d.source(None, ids))] if p for x in p), reverse=True)
    top = [v[min(1, len(v) - 1)]] if v else []
    return max(top + [a for a in ahead if a]) if top else None


def _wquantile(x: np.ndarray, w: np.ndarray, q: float) -> float:
    o = np.argsort(x)
    x, w = x[o], w[o]
    c = np.cumsum(w) - 0.5 * w
    return float(np.interp(q * w.sum(), c, x))


def _trusted_scale(r: np.ndarray, w: np.ndarray) -> float:
    """Mnożnik korekty ściągnięty do 1 o tyle, ile w odchyleniu może być przypadku. r: pomiar/prognoza dla dni.
    Wagi w zawierają prognozowane kWh, bo dzień 0,6 → 1,1 kWh to „1,8×”, a mówi mniej niż dzień 8 → 8 kWh.
    Stały błąd (każdy dzień +12 %) korygujemy prawie w całości; gdy raz jest 0,3×, a raz 2×, wynik
    to głównie pogoda, nie błąd źródła, i poprawianie nim jutra pogarsza prognozę."""
    m = float(np.average(r, weights=w))
    d = m - 1.0
    if abs(d) < 1e-9 or len(r) < 2:
        return m
    n_eff = w.sum() ** 2 / (w ** 2).sum()
    se2 = np.average((r - m) ** 2, weights=w) / max(n_eff - 1.0, 1.0)
    return float(1.0 + d * max(0.0, 1.0 - se2 / d ** 2))


def _sun_group(rows: list) -> dict:
    """rows: [(prognoza kWh, pomiar kWh, waga)] dni jednego rodzaju → poprawka, rozrzut i to, czy poprawka się sprawdziła."""
    out = {"n": len(rows), "k": 1.0, "mean": 1.0, "better": False, "range": None}
    if len(rows) < 2:
        return out
    f, a, w = (np.array(x, dtype=float) for x in zip(*rows))
    r = a / f
    fit = lambda m: float(np.clip(_trusted_scale(r[m], (w * f)[m]), 0.6, 1.5))     # noqa: E731
    seen = out["mean"] = fit(np.ones(len(r), bool))
    if len(rows) < MIN_SUN_DAYS:
        return out
    # każdy dzień po kolei poprawiany tym, czego nauczyły pozostałe
    held = np.array([min(1.0, fit(np.arange(len(r)) != i)) for i in range(len(r))])
    base = float((w * np.abs(a - f)).sum())
    trust = _trust(1 - float((w * np.abs(a - held * f)).sum()) / base) if base > 0 else 0.0
    out["better"] = trust > 0
    k = out["k"] = 1.0 + (min(1.0, seen) - 1.0) * trust * min(1.0, len(rows) / FULL_SUN_DAYS)
    c = max(k, seen) if seen > 1 else k                  # dni lepsze od prognozy nie mogą jej podnosić tylnymi drzwiami
    out["range"] = (float(np.clip(_wquantile(r, w, 0.1) / c, 0.2, 1.0)), float(np.clip(_wquantile(r, w, 0.9) / c, 1.0, 2.0)))
    return out


# ---- nauka -----------------------------------------------------------------------------------------------------
def learn(archive: dict, actual: list, now: datetime, ids: list[str] | tuple = ("glowna",), past: dict | None = None,
          full=None, kwp: float | None = None, ents: dict | None = None, ahead: list | tuple = ()) -> Learned:
    """Nauka bez skoku o północy. Jeden nowy dzień potrafił zmienić mnożnik słońca z 1,0 na 1,5 między 23:56 a 00:01
    (koszt 48 h: −£1,08). Dlatego liczy się średnia z nauki na koniec trzech ostatnich dni, z wagami przesuwającymi się
    równo przez dobę: o 00:00 nowy dzień waży zero, a potem rośnie.
    ahead: prognozy najbliższych pełnych dni ÷ model czystego nieba (do podziału na dni słoneczne i pochmurne);
    past: zapisy minionych dni (nauka.json); wynik po dołożeniu nowych jest w polu `days`."""
    merged = merge_days(past, day_records(archive, actual, now, full, kwp, ents), now)
    oldest = now.date() - timedelta(days=365 + YEAR_DAYS + BLEND_DAYS)
    days = [_Day(d, r, kwp, ents) for d, r in merged.items() if date.fromisoformat(d) >= oldest]
    f = (now - datetime.combine(now.date(), time(0))) / timedelta(days=1)
    parts = [(_learn_until(days, now.date() - timedelta(days=k), ids, list(ahead)), w / BLEND_DAYS)
             for k, w in enumerate((f, *[1.0] * (BLEND_DAYS - 1), 1 - f))]
    L = parts[0][0]                                     # dane do pokazania (dni, trafność) – najnowsze
    mix = lambda get: float(sum(w * get(p) for p, w in parts))                     # noqa: E731
    L.pv_k, L.pv_k_dark = mix(lambda p: p.pv_k), mix(lambda p: p.pv_k_dark)
    for name in ("pv_range", "pv_range_dark"):
        on = [(getattr(p, name), w) for p, w in parts if getattr(p, name) and w > 0]
        n = sum(w for _, w in on)
        setattr(L, name, [n, *(sum(w * r[i] for r, w in on) / n for i in (1, 2))] if on else None)
    L.load_bias = [round(mix(lambda p: p.load_bias[h]), 4) for h in range(24)]
    L.pv_mode = _blend_modes([(p.pv_mode, w) for p, w in parts], ids)
    L.days = merged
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


def _learn_until(days: list, today: date, ids: list[str] | tuple, ahead: list | tuple = ()) -> Learned:
    """Czego nauczyły go pełne dni przed `today`. ids: źródła prognozy słońca dodane w Urządzeniach – inne się nie liczą."""
    L = Learned()
    days = [x for x in days if x.d < today]
    sun = [(x, age) for x in days if x.sun and (age := _season_age(x.d, today)) is not None]
    best = L.pv_best = _best_day([x for x, age in sun if age <= YEAR_DAYS], ids, list(ahead))
    L.sources, L.pv_mode = score_sources([x for x, _ in sun], ids, best)
    # ---- słońce: dni słoneczne i pochmurne osobno
    groups: dict = {True: [], False: []}
    errs = []
    for x, age in sun:
        fc = x.source(L.pv_mode, ids)
        p = x.pair(fc)
        if p is None:
            continue
        if age <= 14:
            L.pv_history.append((x.d.isoformat(), round(p[0], 2), round(p[1], 2)))
            day = (fc > 0.01) | (x.rp > 0.01)
            errs.append(np.abs(x.rp - fc)[day & ~np.isnan(fc) & ~np.isnan(x.rp)])
        if p[0] >= MIN_SUN_KWH:
            groups[x.sunny(p[0], best)].append((*p, 0.5 ** (age / PV_HALF_LIFE)))
    hot, dark = _sun_group(groups[True]), _sun_group(groups[False])
    L.pv_days, L.pv_dark_days, L.pv_mean, L.pv_better = hot["n"], dark["n"], hot["mean"], hot["better"]
    L.pv_k, L.pv_k_dark = hot["k"], dark["k"]
    L.pv_range = [1.0, *hot["range"]] if hot["range"] else None
    L.pv_range_dark = [1.0, *dark["range"]] if dark["range"] else None
    if errs and len(e := np.concatenate(errs)):
        L.pv_mae = round(float(e.mean()), 4)
    _learn_use(L, [x for x in days if (today - x.d).days <= LOAD_DAYS], today)
    return L


def _learn_use(L: Learned, days: list, today: date) -> None:
    """Zużycie: błąd dla każdej godziny doby. Każdy dzień sprawdzany jest poprawką z pozostałych dni."""
    days = [x for x in days if (~np.isnan(x.u) & ~np.isnan(x.ru)).sum() >= FULL]
    L.load_days = len(days)
    if not days:
        return
    err = np.array([x.ru - x.u for x in days])
    fc = np.array([x.u for x in days])
    w = np.array([0.5 ** ((today - x.d).days / LOAD_HALF_LIFE) for x in days])[:, None]
    ok = ~np.isnan(err)
    by_hour = lambda m: m.reshape(len(days), 24, 2).sum(axis=2)                    # noqa: E731
    E, W, N = by_hour(np.where(ok, err, 0.0) * w), by_hour(ok * w), by_hour(ok.astype(float))

    def bias(E, W, N):
        return np.where(W > 0, E / np.maximum(W, 1e-9), 0.0) * (N / (N + SHRINK))
    L.load_mae_before = round(float(np.abs(err[ok]).mean()), 4)
    if len(days) < MIN_LOAD_DAYS:
        return
    held = np.repeat(bias(E.sum(0) - E, W.sum(0) - W, N.sum(0) - N), 2, axis=1)     # wiersz = dzień, poprawka bez niego
    after = np.abs(fc + err - np.maximum(0.02, fc + held))
    base = float(np.where(ok, np.abs(err) * w, 0.0).sum())
    trust = _trust(1 - float(np.where(ok, after * w, 0.0).sum()) / base) if base > 0 else 0.0
    L.load_better = trust > 0
    used = np.abs(fc + err - np.maximum(0.02, fc + trust * held))
    L.load_mae_after = round(float(used[ok].mean()), 4)
    L.load_bias = [round(float(b), 4) for b in trust * bias(E.sum(0), W.sum(0), N.sum(0))]


# ---- źródła prognozy słońca ------------------------------------------------------------------------------------
BEST_GAIN = 0.90       # jedno źródło musi być ≥ 10 % lepsze od mieszanki, inaczej bierzemy mieszankę
MIX_TOLERANCE = 1.02   # mieszanka nie może być gorsza od domyślnego źródła (różnica do 2 % to przypadek)


def score_sources(days: list, ids: list[str] | tuple, top: float | None = None) -> tuple[dict, dict | None]:
    """Które źródło prognozy słońca trafia najlepiej na TYM dachu?

    Każde źródło oceniane jest po usunięciu jego stałego błędu (np. Open-Meteo stale +12 %), policzonego z POZOSTAŁYCH dni –
    liczy się, czy dobrze trafia w kształt pogody. Gdy ≥ 2 źródła mają po 7 słonecznych dni: mieszanka (wagi 1/błąd² uśrednione
    z równymi) sprawdzona na dniach, z których nie policzono wag; pojedyncze źródło wygrywa tylko, gdy jest od niej wyraźnie
    lepsze. Różnice rzędu kilku % to przypadek – wybór „najlepszego” przeskakiwał co parę dni i odrzucał połowę informacji."""
    out, ratio = {}, {}
    sunny = lambda x: any((p := x.pair(x.z.get(i))) and x.sunny(p[0], top) and p[0] >= MIN_SUN_KWH for i in ids)      # noqa: E731
    days = sorted((x for x in days if x.named), key=lambda x: x.d)[-SOURCE_DAYS:]
    bright = {x.d for x in days if sunny(x)}

    def scales(s, use):                                 # mnożnik źródła dla każdego dnia: mediana pozostałych
        r = {x.d: p[1] / p[0] for x in use if (p := x.pair(x.z[s])) and p[0] >= MIN_SUN_KWH and p[1] > 0}
        rest = lambda d: [v for k, v in r.items() if k != d]                       # noqa: E731
        return {x.d: float(np.clip(np.median(rest(x.d)), 0.5, 2.0)) if rest(x.d) else 1.0 for x in use}

    def error(fc, real):
        m = ~np.isnan(fc) & ~np.isnan(real) & ((np.nan_to_num(fc) > 0.01) | (np.nan_to_num(real) > 0.01))
        return float(np.abs(real - fc)[m].sum()), int(m.sum())
    mean = lambda e: sum(a for a, _ in e) / max(1, sum(n for _, n in e))           # noqa: E731
    for s in ids:
        use = [x for x in days if x.pair(x.z.get(s))]
        if not use:
            continue
        ratio[s] = scales(s, use)
        e = [error(x.z[s] * ratio[s][x.d], x.rp) for x in use]
        med = [p[1] / p[0] for x in use if (p := x.pair(x.z[s])) and p[0] >= MIN_SUN_KWH]
        out[s] = {"dni": sum(x.d in bright for x in use), "skala": round(float(np.clip(np.median(med), 0.5, 2.0)), 3) if med else 1.0,
                  "blad": round(mean(e), 4) if sum(n for _, n in e) else None}
    q = [s for s in out if out[s]["dni"] >= MIN_SUN_DAYS and out[s]["blad"]]
    use = [x for x in days if all(x.pair(x.z.get(s)) for s in q)]
    if len(q) < 2 or sum(x.d in bright for x in use) < MIN_SUN_DAYS:      # nie ma z czym porównać – zostaje domyślna kolejność
        return out, None

    def weights(errs):                                  # w połowie drogi do równych wag: różnica błędów to w dużej części przypadek
        w = {s: 1 / max(errs[s], 1e-4) ** 2 for s in q}
        return {s: 0.5 * v / sum(w.values()) + 0.5 / len(q) for s, v in w.items()}
    per = {s: [error(x.z[s] * ratio[s][x.d], x.rp) for x in use] for s in q}
    got = []
    for i, x in enumerate(use):
        w = weights({s: mean(per[s][:i] + per[s][i + 1:]) for s in q})
        got.append((sum(w[s] * x.z[s] for s in q), x))
    r = {x.d: p[1] / p[0] for fc, x in got if (p := x.pair(fc)) and p[0] >= MIN_SUN_KWH}
    rest = lambda d: [v for k, v in r.items() if k != d]                           # noqa: E731
    m_mix = mean([error(fc * (float(np.clip(np.median(rest(x.d)), 0.5, 2.0)) if rest(x.d) else 1.0), x.rp) for fc, x in got])
    m = {s: mean(per[s]) for s in q}
    best = min(q, key=lambda s: m[s])
    plain = next((s for s in ids if s in q), best)
    if m[best] < BEST_GAIN * m_mix:
        return out, {"tryb": "najlepsze", "id": best, "blad": out[best]["blad"], "blad_mieszanki": round(m_mix, 4)}
    if m_mix > MIX_TOLERANCE * m[plain]:                # mieszanka nic nie dała: zostaje źródło, z którego plan korzystałby bez nauki
        return out, {"tryb": "najlepsze", "id": plain, "blad": out[plain]["blad"], "blad_mieszanki": round(m_mix, 4)}
    return out, {"tryb": "mix", "wagi": {s: round(v, 3) for s, v in weights(m).items()}, "blad": round(m_mix, 4), "blad_najlepszego": round(m[best], 4)}


def correct_load(load: np.ndarray, starts: list[datetime], learned: Learned) -> np.ndarray:
    if not learned.load_active:
        return load
    b = np.array([learned.load_bias[t.hour] for t in starts])
    return np.maximum(0.02, load + b)
