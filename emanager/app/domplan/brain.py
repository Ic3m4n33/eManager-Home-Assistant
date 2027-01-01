"""The decision brain.

The planner finds the cheapest plan for ONE forecast. Real life never matches the
forecast, so the brain reasons over several possible futures at once:

  1. Scenarios - from the ML forecast and its uncertainty band:
       expected (P50), "dull & busy" (more usage, less sun), "sunny & quiet".
  2. Candidates - several strategies: the plan for each scenario, "keep current
     settings", "no grid charging" and "use the battery earlier" (end the inverter's
     charge window as soon as charging is done, so the battery can power the house
     in the rest of the cheap window - worth it only when its energy would otherwise
     be wasted, e.g. a full battery before a sunny day).
  3. Stress test - every candidate is played through every scenario with the same
     physics (battery, inverter limits, prices), including tomorrow's hot water
     (solar / grid / oil) and the oil tank level.
  4. Score = expected cost + risk x (worst case - expected) + cost of inverter writes.
  5. Choose the lowest score and explain the choice in plain language.

It is deterministic and explainable: the same data always gives the same choice,
and every number in the explanation can be traced back.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import date

import numpy as np

from .model import BatteryState, HotWaterSpec, SiteSpec, Slot, SlotPlan
from .planner import (DEFAULT_ENTRY_PENALTY, PlannerConfig, end_worth, natural_delta,
                      plan, plan_hot_water, sell_delta, slot_flows)
from .model import SLOT_HOURS

# „Odważne” też liczy się ze złym dniem, tylko słabiej: przy 0,0 plan bez ładowania wygrywał z równie tanim, który w pochmurny dzień był o 91 p lepszy (31.12.2026).
RISK_LAMBDA = {"cautious": 0.5, "balanced": 0.2, "bold": 0.1}
# Podejście do ryzyka mówi, na jaki dzień bateria ma rano starczyć. Sama waga złego dnia nie wystarczała: 1.01.2027 wszystkie trzy podejścia
# wybierały ten sam plan. Odważne: poziom najtańszy średnio, bez zapasu. Ostrożne: tyle, żeby do następnej taniej pory starczyło też w dzień
# pochmurny i z większym zużyciem. Zrównoważone: jedna trzecia drogi między nimi. Ostrożne nigdy nie ma więc rano mniej niż zrównoważone, a ono mniej niż odważne.
MODES = ("bold", "balanced", "cautious")
RESERVE = {"bold": 0.0, "balanced": 1 / 3, "cautious": 1.0}

# Zespół możliwych przyszłości (Brain 2): tyle losowych, ale realistycznych wariantów pogody i zużycia
# ocenia każdą strategię. Losowanie jest powtarzalne (ziarno z daty) – te same dane = ta sama decyzja.
ENSEMBLE_N = 24
# „Wcześniej z baterii”: zmiana końca okna ładowania to 2 zapisy (godzina + minuta) i zwykle powrót
# następnej nocy – w ocenie liczymy je jak zapisy, żeby opcja wygrywała tylko z wyraźnym zyskiem.
EARLY_WRITE_P = 4.0
CVAR_Q = 0.2          # „zły dzień” = średnia z 20 % najdroższych wariantów (zamiast jednego skrajnego)
Z90 = 1.2816          # P10 / P90 w rozkładzie normalnym


def _latent(days: list[date], n: int, salt: int, rho: float, w_day: float) -> dict[date, np.ndarray]:
    """Ukryty „czynnik pogody” dla każdej półgodziny doby: {data: tablica 48 × n przyszłości}. Wspólny dla całego dnia
    (pochmurny dzień jest pochmurny od rana) + powoli zmienne odchylenia w ciągu dnia (AR(1)). Rozkład ~ N(0, 1).

    Losowanie zależy od DATY, a nie od chwili liczenia: gdy okno 48 h przesuwa się o pół godziny, wspólne godziny
    zachowują te same przyszłości. Ziarno z początku okna dawało co pół godziny zupełnie nowe przyszłości, więc
    koszt skakał (27 gru 12:00: £3.61 → £4.42), choć prognoza i plan stały w miejscu.
    Przyszłości są parami przeciwne (z, −z), więc ich średnia nie odchyla się od prognozy."""
    m, k, out = (n + 1) // 2, math.sqrt(1 - rho * rho), {}
    for d in days:
        rng = np.random.default_rng([d.toordinal(), salt])
        day, x, e = rng.standard_normal(m), rng.standard_normal(m), rng.standard_normal((48, m))
        ar = np.empty((48, m))
        for i in range(48):
            x = rho * x + k * e[i]
            ar[i] = x
        z = w_day * day + math.sqrt(1 - w_day * w_day) * ar
        out[d] = np.concatenate([z, -z], axis=1)[:, :n]
    return out


def _from_z(z: np.ndarray, p10: np.ndarray, p50: np.ndarray, p90: np.ndarray) -> np.ndarray:
    """Czynnik N(0,1) → wartość z przedziału P10–P50–P90 (liniowo po obu stronach mediany, ogony dalej liniowo)."""
    lo, hi = (p50 - p10) / Z90, (p90 - p50) / Z90
    return np.where(z < 0, p50 + lo * z, p50 + hi * z)


@dataclass
class Scenario:
    key: str            # expected | dull | sunny
    weight: float
    slots: list[Slot]

    @property
    def load_kwh(self) -> float:
        return sum(s.load_kwh for s in self.slots[:48])

    @property
    def pv_kwh(self) -> float:
        return sum(s.pv_kwh for s in self.slots[:48])


@dataclass
class Candidate:
    key: str            # plan_expected | plan_cautious | plan_bold | current_settings | no_grid_charge | plan_early | plan_room | plan_robust
    plan: list[SlotPlan]
    blocked: object = None          # własne okno blokady rozładowania (plan_early); None = okno z falownika
    window: tuple | None = None     # (start, koniec) okna ładowania, które ta opcja potrzebuje (plan_early)
    level: float = 0.0              # do ilu (0..1) ładować najbliższej nocy (plan_room)
    risk: str | None = None         # plan odporny liczy się osobno dla każdego podejścia do ryzyka


@dataclass
class Evaluation:
    key: str
    costs: dict[str, float]           # per scenario, pence
    expected: float
    worst: float                      # zły dzień: średnia z 20 % najdroższych przyszłości (CVaR) – bez zespołu: najgorszy wariant
    writes_p: float                   # pence-equivalent of inverter writes
    score: float
    grid_charge_kwh: float            # in the next 24 h (expected scenario)
    wear_p: float = 0.0               # koszt zużycia baterii (pensy) – część oceny, nie rachunku
    short_p: float = 0.0              # kara za niespełnione życzenie co do poziomu baterii – tylko w ocenie, nigdy w kosztach
    futures: int = 0                  # ile przyszłości oceniono (3 nazwane + zespół)


@dataclass
class Decision:
    chosen: Candidate
    evaluations: list[Evaluation]     # best first
    scenarios: list[Scenario]
    reasons: list[tuple[str, dict]] = field(default_factory=list)   # (message key, values) for i18n
    candidates: list = field(default_factory=list)                  # every option compared (for "how to set it")
    modes: dict = field(default_factory=dict)   # podejście → (Candidate, Evaluation, rano 0..1 albo None): co wybrałoby każde z trzech podejść
    must: bool = False                          # obecne ustawienia nie dają zapasu wybranego podejścia: zmiana jest potrzebna, choć kosztuje


class Brain:
    def __init__(self, site: SiteSpec, cfg: PlannerConfig, hw: HotWaterSpec,
                 risk: str = "balanced", oil_order_days: float = 7.0):
        self.site, self.cfg, self.hw = site, cfg, hw
        self.risk = risk
        self.oil_order_days = oil_order_days
        self.last_key: str | None = None
        self.last_level: float | None = None    # w trwającym tanim oknie: do ilu (0..1) miało być naładowane rano według poprzedniego planu
        # okno ładowania ustawione teraz w falowniku (start, koniec) – podaje je live; None = opcji
        # „wcześniej z baterii” nie liczymy (np. falownik bez okna TOU)
        self.tou_window: tuple | None = None
        # okno w falowniku i tak przestawia się kilka razy na dobę (okna.py): „obecne ustawienia” nie są wtedy darmowe
        self.moving = False
        self.stanie = False             # falownik trzyma baterię na celu do końca godzin ładowania
        self._need: float | None = None  # ile (kWh) bateria ma mieć rano, żeby starczyła w pochmurny dzień; None = nie ma nocy, na którą warto kupować zapas
        self._dawn = 0                  # ile półgodzin do końca najbliższej taniej pory
        self.odporny = False            # ładowanie wolno zaczynać często: plan liczony na wszystkich przyszłościach naraz (odporny.py)

    # Zmiana wybranego wariantu dopiero, gdy nowy jest lepszy o tyle pensów na 48 h (tyle samo co apply.FLAP_MIN_P: mniejszej
    # oszczędności Sterowanie i tak nie zapisuje). Przy 3 p prawie równe warianty zamieniały się co godzinę, a z nimi
    # oszczędność i koszt jutra na ekranie.
    SWITCH_COST_P = 10.0
    TIE_P = 2.0           # tyle pensów różnicy w ocenie to remis
    BAD_DAY_P = 20.0      # o tyle tańszy zły dzień to już nie wahanie prognozy: poprzedni plan traci pierwszeństwo

    # ---- 1. scenarios ---------------------------------------------------------
    # Per-slot P10/P90 added up over a whole day would be far too extreme (slots are
    # not all high at once), so whole-day scenarios use half the band.
    BAND_SCALE = 0.5

    @staticmethod
    def scenarios(expected: list[Slot], load_lo, load_hi, solar_rel_err: float,
                  pv_spread: tuple[float, float] | None = None, pv_band=None) -> list[Scenario]:
        """pv_spread = (mnożnik dnia pochmurnego, słonecznego) wyuczony z WŁASNYCH błędów prognozy
        (eManager: learning.py). Bez niego: symetryczny błąd z testu prognozy."""
        k = Brain.BAND_SCALE
        e = max(0.08, min(solar_rel_err, 0.5)) * 0.7
        f_dull, f_sunny = pv_spread if pv_spread else (1 - e, 1 + e)
        # pv_band = (P10, P90) dla każdej półgodziny (np. z Solcast) – gdy jest, ma pierwszeństwo
        lo_b, hi_b = pv_band if pv_band else ([None] * len(expected), [None] * len(expected))
        pick = lambda b, i, s, f: b[i] if i < len(b) and b[i] is not None else s.pv_kwh * f  # noqa: E731
        dull = [replace(s, load_kwh=float(s.load_kwh + k * (h - s.load_kwh)), pv_kwh=pick(lo_b, i, s, f_dull))
                for i, (s, h) in enumerate(zip(expected, load_hi))]
        sunny = [replace(s, load_kwh=float(s.load_kwh - k * (s.load_kwh - lo)), pv_kwh=pick(hi_b, i, s, f_sunny))
                 for i, (s, lo) in enumerate(zip(expected, load_lo))]
        return [Scenario("expected", 0.5, expected), Scenario("dull", 0.25, dull),
                Scenario("sunny", 0.25, sunny)]

    ensemble_n = ENSEMBLE_N

    def ensemble(self, expected: list[Slot], load_lo, load_hi, solar_rel_err: float) -> list[list[Slot]]:
        """Brain 2: wiele realistycznych przyszłości zamiast trzech.
        Słońce: pasmo P10/P90 dla każdej półgodziny (Solcast) albo – bez niego – wyuczony rozrzut własnych błędów
        prognozy; zużycie: P10/P90 z modelu zużycia. Wartości w ciągu dnia są ze sobą powiązane (pochmurny
        poranek zwykle oznacza pochmurne popołudnie), dni między sobą – niezależne."""
        n = self.ensemble_n
        if not n or not expected:
            return []
        pv50 = np.array([s.pv_kwh for s in expected], float)
        ld50 = np.array([s.load_kwh for s in expected], float)
        band = getattr(self, "pv_band", None)
        spread = getattr(self, "pv_spread", None)
        if band and any(v is not None for v in band[0]):
            pv10 = np.array([a if a is not None else p for a, p in zip(band[0], pv50)], float)[:len(pv50)]
            pv90 = np.array([a if a is not None else p for a, p in zip(band[1], pv50)], float)[:len(pv50)]
            if len(pv10) < len(pv50):              # pasmo krótsze niż horyzont – reszta jak mediana
                pv10 = np.concatenate([pv10, pv50[len(pv10):]])
                pv90 = np.concatenate([pv90, pv50[len(pv90):]])
        else:
            e = max(0.08, min(solar_rel_err, 0.6))
            f_lo, f_hi = spread if spread else (max(0.1, 1 - Z90 * e), 1 + Z90 * e)
            pv10, pv90 = pv50 * f_lo, pv50 * f_hi
        pv10, pv90 = np.minimum(pv10, pv50), np.maximum(pv90, pv50)
        l10 = np.minimum(np.array(load_lo, float)[:len(ld50)], ld50)
        l90 = np.maximum(np.array(load_hi, float)[:len(ld50)], ld50)
        days = sorted({s.start.date() for s in expected})
        z_pv, z_ld = _latent(days, n, 1, 0.9, 0.75), _latent(days, n, 2, 0.7, 0.5)
        at = [(s.start.date(), s.start.hour * 2 + s.start.minute // 30) for s in expected]
        z_pv, z_ld = np.array([z_pv[d][i] for d, i in at]), np.array([z_ld[d][i] for d, i in at])
        pv_cap = np.maximum(pv90 * 1.15, pv50)                 # bez „słońca ponad niebo”
        out = []
        for j in range(n):
            pv = np.clip(_from_z(z_pv[:, j], pv10, pv50, pv90), 0.0, pv_cap)
            ld = np.clip(_from_z(z_ld[:, j], l10, ld50, l90), 0.02, None)
            out.append([replace(s, pv_kwh=float(p), load_kwh=float(q)) for s, p, q in zip(expected, pv, ld)])
        return out

    def wear(self, played: list[SlotPlan]) -> float:
        """Koszt zużycia baterii w pensach: każda kWh włożona albo wyjęta × stawka z ustawień (0 = nie liczymy)."""
        w = getattr(self.site.battery, "wear_p_per_kwh", 0.0) or 0.0
        return w * sum(abs(p.soc_end_kwh - p.soc_start_kwh) for p in played) if w else 0.0

    def short(self, played: list[SlotPlan]) -> float:
        """Ile brakuje do życzeń użytkownika (bateria pełna na godzinę, zapas) – w pensach kary – i ile daje sesja Octopus (bonus_p)."""
        out = sum(p.slot.bonus_p * (p.import_kwh - p.export_kwh) for p in played if p.slot.bonus_p) - sum(p.slot.bonus_eks_p * p.export_kwh for p in played if p.slot.bonus_eks_p)
        return out + (sum(r.missing_p(p.slot.start, p.soc_start_kwh) for r in self.cfg.requirements for p in played) if self.cfg.requirements else 0.0)

    # ---- 2. candidates --------------------------------------------------------
    def candidates(self, scen: list[Scenario], soc: float, state: BatteryState,
                   window_open) -> list[Candidate]:
        by = {s.key: s for s in scen}
        exp = by["expected"].slots
        out = [
            Candidate("plan_expected", plan(self.site, exp, soc, self.cfg, state)),
            Candidate("plan_cautious", plan(self.site, by["dull"].slots, soc, self.cfg, state)),
            Candidate("plan_bold", plan(self.site, by["sunny"].slots, soc, self.cfg, state)),
        ]
        # fixed strategies, expressed as plans so they are judged the same way
        fixed = []
        for p in out[0].plan:
            in_win = window_open(p.slot)
            fixed.append(replace(p, state=BatteryState.CHARGE if in_win else BatteryState.NORMAL,
                                 soc_end_kwh=self.site.battery.capacity_kwh if in_win else p.soc_end_kwh))
        out.append(Candidate("current_settings", fixed))
        out.append(Candidate("no_grid_charge",
                             [replace(p, state=BatteryState.NORMAL) for p in out[0].plan]))
        early = self._early(exp, soc, state)
        if early is not None:
            out.append(early)
        room, wspolna = self._room(out[3], soc, exp)
        if wspolna is not None:
            # Każda opcja na najbliższą noc ma te same kolejne noce. Inaczej porównanie mówiłoby o jutrze, a nie o dziś.
            od, rest = wspolna
            out = [c if c.key == "current_settings" else replace(c, plan=c.plan[:od] + rest[od:]) for c in out]
        out += room
        self._plans = {c.key: c.plan for c in out}
        # drop duplicates (same states for the next 24 h); the current settings always stay:
        # without them there is no saving to show and "nothing to change" looks like a different plan
        seen, unique = set(), []
        for c in out:
            sig = tuple((p.state, round(p.soc_end_kwh, 1)) for p in c.plan[:48])
            if sig not in seen or c.key == "current_settings":
                seen.add(sig)
                unique.append(c)
        return unique

    def _robust(self, exp: list[Slot], ens: list, soc: float, state: BatteryState) -> list[Candidate]:
        """Plan odporny na pomyłki prognozy. Życzeń co do poziomu baterii i sprzedaży nie zna: wtedy zostają zwykłe plany."""
        if not (self.odporny and self.moving and ens) or self.cfg.requirements or self.cfg.export_allowed and any(map(self.cfg.export_allowed, exp)):
            return []
        from .odporny import plan_odporny
        return [Candidate("plan_robust", p, risk=m) for m in MODES if (p := plan_odporny(self.site, exp, ens, soc, self.cfg, state, self.ROBUST[m], self.stanie))]

    ROBUST = {"bold": 0.0, "balanced": 0.3, "cautious": 1.0}      # ile w planie odpornym liczy się średnia z najdroższych przyszłości

    def need(self, z: int, end: int) -> float | None:
        """Ile kWh ma być w baterii o z-tej półgodzinie, żeby w pochmurny dzień z większym zużyciem starczyło do półgodziny `end` (następna tania pora).
        Za końcem horyzontu liczy się ta sama pora dobę wcześniej. Wynik zależy tylko od prognozy, a nie od tego, ile bateria ma teraz,
        więc w trakcie ładowania się nie przesuwa."""
        sl, b = getattr(self, "_dull", None), self.site.battery
        if not sl or end <= z or z < 1:
            return None
        day = [sl[i if i < len(sl) else i - 48] for i in range(z, end)]
        if sl[z - 1].import_p / (b.charge_eff * b.discharge_eff) + 2 * (getattr(b, "wear_p_per_kwh", 0.0) or 0.0) >= max(s.import_p for s in day):
            return None                                    # zapas z taniej pory nic nie daje: straty zjadłyby różnicę cen
        r = b.min_kwh
        for s in reversed(day):
            d = natural_delta(self.site, s, b.capacity_kwh)
            r = max(b.min_kwh, r - (d if d < 0 else natural_delta(self.site, s, b.min_kwh)))
        return min(r, b.capacity_kwh)

    ROOM = (.95, .9, .85, .8, .7, .6, .5)

    def _room(self, now: Candidate, soc: float, exp: list[Slot]) -> tuple[list[Candidate], tuple[int, list[SlotPlan]] | None]:
        """Opcja „miejsce na słońce”: obecne okno, ale najbliższej nocy ładowanie tylko do 50–95 %.

        Plany na typowy, pochmurny i słoneczny dzień dają tylko trzy poziomy, każdy dobry dla jednej pogody. Pośredni
        często jest lepszy od każdego z nich: zostawia miejsce na słońce, a w gorszy dzień i tak wystarcza do taniej taryfy.
        Następna noc ma własny poziom, dobrany w `_later`: wtedy eManager i tak zdecyduje od nowa, a sztywne „do pełna” z falownika
        doliczało do tej opcji prąd, którego nikt by nie kupił, i przez to przegrywała z planem bez ładowania.
        Zwraca opcje i (od którego slotu, plan kolejnych nocy) – wspólny dla wszystkich opcji – albo None."""
        cap, plan0, levels = self.site.battery.capacity_kwh, now.plan, self.ROOM
        zero = False
        if self.moving:
            return [], None
        if not any(p.state is BatteryState.CHARGE for p in plan0) and (w := self.tou_window) and w[0] != w[1]:
            # W falowniku jest 0 A: to przerwa zrobiona na jedną noc, a nie wybór na zawsze. Następna noc ma te same poziomy
            # do wyboru co przy zwykłym prądzie; bez nich zostawało „pełna albo wcale” i ładowanie, które się opłaca, odpadało.
            lo_p, hi_p = min(p.slot.import_p for p in plan0), max(p.slot.import_p for p in plan0)
            if hi_p - lo_p < 0.01:
                return [], None
            tanio = lambda p: _in_win(p.slot.start.time(), *w) and p.slot.import_p <= lo_p + 0.25 * (hi_p - lo_p)      # noqa: E731
            plan0 = [replace(p, state=BatteryState.CHARGE, soc_end_kwh=cap) if tanio(p) else p for p in plan0]
            levels, zero = (1.0, *self.ROOM), True
        on = [p.state is BatteryState.CHARGE for p in plan0]

        self._level = None

        def noc(i: int) -> tuple[int, int] | None:
            """Najbliższe ładowanie od i-tej półgodziny, zaczynające się w ciągu doby: (początek, koniec)."""
            a = next((k for k in range(i, min(48, len(on))) if on[k]), None)
            return None if a is None else (a, next((k for k in range(a, len(on)) if not on[k]), len(on)))

        blok = noc(0)
        if blok and blok[0] == 0 and self.ROOM[0] * cap <= soc:      # końcówka tej nocy, bateria już pełna: wybiera się poziom na następną
            blok = noc(blok[1])
        if not blok:
            return [], None
        (a, z), out = blok, []
        self._dawn, self._need = z, self.need(z, next((i for i in range(z, len(on)) if on[i]), a + 48))
        rest, dobrana = self._later(plan0, (a, z), soc, exp, zero)

        def level(q: float, around: list[SlotPlan] | None) -> Candidate | None:
            """Najbliższej nocy dokładnie do q. Gdy plan `around` sprzedaje z baterii, poza nocą zostaje on, żeby zapas nie wyłączał sprzedaży."""
            if a == 0 and q * cap <= soc + .005 * cap:
                return None
            poza = around if around and any(p.state is BatteryState.EXPORT for p in around) else rest
            return Candidate("plan_room", [replace(p, soc_end_kwh=q * cap) if a <= i < z else poza[i] for i, p in enumerate(plan0)], level=q)
        self._level = level
        for q in levels:
            if a == 0 and q * cap <= soc:              # już tyle ma: niżej się nie da, bo w oknie bateria stoi
                # „Wystarczy”: bez tej opcji najniższym poziomem był następny (50 → 60 → 70…) i bateria pięła się co pół godziny do pełna
                out.append(Candidate("plan_room", [replace(p, state=BatteryState.NORMAL, soc_end_kwh=soc) if i < z else rest[i]
                                                   for i, p in enumerate(plan0)], level=soc / cap))
                break
            out.append(Candidate("plan_room", [replace(p, soc_end_kwh=q * cap) if a <= i < z else rest[i]
                                               for i, p in enumerate(plan0)], level=q))
        return out, (next(i for i in range(z, len(on)) if on[i]), rest) if dobrana else None

    def _later(self, plan0: list[SlotPlan], night: tuple[int, int], soc: float, exp: list[Slot], zero: bool) -> tuple[list[SlotPlan], bool]:
        """Kolejne noce po najbliższej (a, z): jak w falowniku, plan na typowy dzień albo jeden z poziomów 50–100 %.
        Wygrywa najtańszy średnio we wszystkich przyszłościach, z uwzględnieniem złego dnia i zużycia baterii.
        Drugi wynik: czy wybrano poziom, który warto dać wszystkim opcjom (plan na typowy dzień każda ma własny)."""
        (a, z), cap = night, self.site.battery.capacity_kwh
        if z >= len(plan0):
            return plan0, False
        typical = plan0[:z] + plan(self.site, exp[z:], .8 * cap, self.cfg)
        futures = getattr(self, "_futures", None)
        on = [i for i in range(z, len(plan0)) if plan0[i].state is BatteryState.CHARGE]
        if not futures or not on:
            return (typical if zero else plan0), False
        on = set(on)
        options = [typical] + [[replace(p, soc_end_kwh=q * cap) if i in on else p for i, p in enumerate(plan0)]
                               for q in (*reversed(self.ROOM), 1.0)]
        if not zero:
            options.append(plan0)
        half = futures[::2]                                  # co druga: pary (z, −z) leżą o 12 od siebie, więc obie z pary zostają
        lam = RISK_LAMBDA[self.risk]

        def score(rest: list[SlotPlan]) -> float:
            c = Candidate("plan_room", [replace(p, soc_end_kwh=max(.7 * cap, soc if a == 0 else 0.0)) if a <= i < z else rest[i] for i, p in enumerate(plan0)])
            res = []
            for sl in half:
                played, _ = self.follow(c, sl, soc)
                res.append(self.cost(played, self.hw) + self.wear(played))
            mean, k = float(np.mean(res)), max(1, round(len(res) * CVAR_Q))
            return round(mean + lam * (float(np.mean(sorted(res)[-k:])) - mean))
        best, k1, cap_ = min(options, key=score), max(on) + 1, self.LEVEL_TOL * cap
        if RESERVE[self.risk] and (need := self.need(k1, k1 + 48 - len(on))) and need > best[k1 - 1].soc_end_kwh + cap_:      # kolejna noc też trzyma się wybranego podejścia
            q = best[k1 - 1].soc_end_kwh + RESERVE[self.risk] * (need - best[k1 - 1].soc_end_kwh)
            return [replace(p, state=BatteryState.CHARGE, soc_end_kwh=q) if i in on else p for i, p in enumerate(plan0)], True
        return best, best is not typical

    def _early(self, exp: list[Slot], soc: float, state: BatteryState) -> Candidate | None:
        """Opcja „wcześniej z baterii”: koniec okna ładowania zaraz po ostatnim ładowaniu tej nocy.

        W oknie ładowania falownik (Solis) nie oddaje energii z baterii – dom bierze prąd z sieci,
        nawet gdy bateria jest już pełna (np. o 6:00). Plan bez tej blokady pokazuje, czy bateria
        zasilająca dom przed końcem taniej taryfy da taniej (zwykle tylko wtedy, gdy jej energia i tak
        by przepadła: pełna bateria przed słonecznym dniem → nadwyżka do sieci za grosze).
        Zwraca opcję z krótszym oknem albo None (nie ma czego skracać / plan i tak trzyma baterię)."""
        win = self.tou_window
        if not win or win[0] == win[1] or not self.cfg.normal_blocks_discharge:
            return None
        a, b = win
        rp = plan(self.site, exp, soc, replace(self.cfg, normal_blocks_discharge=None), state)
        day = rp[:48]
        run: list[int] = []                       # najbliższe okno ładowania (kolejne półgodziny)
        for i, p in enumerate(day):
            if _in_win(p.slot.start.time(), a, b):
                run.append(i)
            elif run:
                break
        if not run:
            return None
        charge = [i for i in run if rp[i].state is BatteryState.CHARGE]
        if charge:
            last = charge[-1]
            if last == run[-1]:
                return None                       # ładuje do końca okna – nie ma czego skracać
            end, after = rp[last].slot.end.time(), [i for i in run if i > last]
        elif run[0] == 0:
            end, after = rp[0].slot.start.time(), run   # jesteśmy w oknie, ładowanie już skończone
        else:
            return None
        if end == a or end == b:
            return None
        if not any(rp[i].state is BatteryState.NORMAL and rp[i].soc_end_kwh < rp[i].soc_start_kwh - 0.05 for i in after):
            return None                           # plan i tak nie chce brać z baterii przed końcem okna

        def blk(slot: Slot, a=a, end=end) -> bool:
            return _in_win(slot.start.time(), a, end)

        # Tylko zmiana okna: ładowanie z planu zostaje, a poza nim zwykła autokonsumpcja (bez eksportu baterii –
        # ten pomysł ocenia osobno „Plan na typowy dzień”), żeby porównanie mówiło o samym oknie.
        p2 = plan(self.site, exp, soc, replace(self.cfg, normal_blocks_discharge=blk), state)
        p2 = [replace(p, state=BatteryState.NORMAL) if p.state is BatteryState.EXPORT else p for p in p2]
        return Candidate("plan_early", p2, blocked=blk, window=(a, end))

    # ---- 3. stress test ---------------------------------------------------------
    def follow(self, cand: Candidate, slots: list[Slot], soc: float,
               current: BatteryState | None = None) -> tuple[list[SlotPlan], float]:
        """Play a candidate's states through a scenario with real physics.
        Switching away from the state the inverter is in right now also counts."""
        b = self.site.battery
        res, writes, prev = [], 0.0, current
        # Falownik ładuje pełną mocą aż do celu całego ładowania. Poziomy „po drodze” są z prognozy, dla której plan
        # powstał – gdy bateria zaczyna pełniejsza, sztucznie spowalniały ładowanie (pierwsza półgodzina bez ładowania).
        goal = [p.soc_end_kwh for p in cand.plan]
        for i in range(len(goal) - 2, -1, -1):
            a, z = cand.plan[i], cand.plan[i + 1]
            if a.state is z.state is BatteryState.CHARGE and abs(a.slot.import_p - z.slot.import_p) < 0.01:
                goal[i] = max(goal[i], goal[i + 1])
        # Falownik sprzedaje pełną mocą, aż do sieci pójdzie tyle, ile chce plan (w godzinach o tej samej cenie); potem zwykła praca.
        left, last = 0.0, None
        for i, (p, s, target) in enumerate(zip(cand.plan, slots, goal)):
            st = p.state
            if st is BatteryState.EXPORT:
                if last is None or abs(last.export_p - p.slot.export_p) > 0.01 or last.bonus_eks_p != p.slot.bonus_eks_p:
                    left = sum(x.export_kwh for x in _same_price(cand.plan, i))
                last = p.slot
                st = st if left > 0.01 else BatteryState.NORMAL
            else:
                last = None
            nat = natural_delta(self.site, s, soc)
            blk = cand.blocked or self.cfg.normal_blocks_discharge   # opcja z własnym oknem (plan_early)
            blocked = blk and blk(s)
            if st is BatteryState.CHARGE:
                delta = min(max(target - soc, 0.0), b.charge_gain(soc, self.site.planned_charge_w, SLOT_HOURS), b.capacity_kwh - soc)
                delta = max(delta, nat if nat > 0 else 0.0)
            elif st is BatteryState.EXPORT:
                delta, _ = sell_delta(self.site, s, soc, left, self.cfg.floor_kwh(s))
            elif st in (BatteryState.HOLD, BatteryState.OFF) or (blocked and nat < 0):
                delta = max(nat, 0.0)
            else:
                delta = nat
            f = slot_flows(self.site, s, delta)
            res.append(SlotPlan(s, st, soc, soc + delta, f.import_kwh, f.export_kwh, f.curtailed_kwh, f.cost(s),
                                reserve=st is BatteryState.CHARGE and any(r.holds(s.start) for r in self.cfg.requirements)))
            left -= f.export_kwh if st is BatteryState.EXPORT else 0.0
            soc += delta
            if prev is not None and st is not prev:
                writes += self.cfg.entry_penalty_p.get(st, DEFAULT_ENTRY_PENALTY[st])
            prev = st
        return res, writes

    def cost(self, played: list[SlotPlan], hw: HotWaterSpec) -> float:
        plan_hot_water(played, hw)
        end_value = end_worth(self.site, [p.slot for p in played])(played[-1].soc_end_kwh)
        # electricity incl. solar/grid hot water (inside cost_p) + oil for hot water
        return sum(p.cost_p + p.oil_cost_p for p in played) - end_value

    # ---- 4 + 5. choose and explain --------------------------------------------
    def decide(self, expected: list[Slot], load_lo, load_hi, solar_rel_err: float,
               soc: float, state: BatteryState, window_open,
               oil_days_left: float | None = None) -> Decision:
        hw = self.hw
        reasons: list[tuple[str, dict]] = []
        if oil_days_left is not None and oil_days_left < self.oil_order_days:
            # oil is running out: treat it as dearer, so hot water uses electricity
            hw = replace(hw, oil_price_per_litre=hw.oil_price_per_litre * 1.5)
            reasons.append(("oil_low", {"days": oil_days_left}))

        scen = self.scenarios(expected, load_lo, load_hi, solar_rel_err, getattr(self, "pv_spread", None),
                              getattr(self, "pv_band", None))
        self._need, self._dawn, self._level, self._dull = None, 0, None, next(s for s in scen if s.key == "dull").slots
        ens = self._futures = self.ensemble(expected, load_lo, load_hi, solar_rel_err)
        cands = self.candidates(scen, soc, state, window_open)
        cands += self._robust(expected, ens, soc, state)
        # Trwa tania noc: pierwszeństwo ma poziom z poprzedniego planu, a nie jego nazwa. „Miejsce na słońce” do 60 % i do 90 % nazywa się tak samo.
        dawn = 0
        if self.last_level is not None and not self.moving and (w := self.tou_window) and w[0] != w[1]:
            dawn = next((i for i, s in enumerate(expected) if not _in_win(s.start.time(), *w)), 0)
        rows = []                                          # (Evaluation bez wagi ryzyka, opcja, czy to poprzedni plan, koszty w ocenie, % rano, dopłata za zmianę planu)
        def judge(c: Candidate):
            costs, writes, wear, short = {}, 0.0, 0.0, 0.0
            for sc in scen:
                played, w = self.follow(c, sc.slots, soc, state)
                costs[sc.key] = self.cost(played, hw)
                if sc.key == "expected":
                    writes = w
                    wear, short = self.wear(played), self.short(played)
                    grid = sum(p.import_kwh for p in played[:48] if p.state is BatteryState.CHARGE)
                    rano = played[dawn - 1].soc_end_kwh / self.site.battery.capacity_kwh if dawn else 0.0
                    level = played[self._dawn - 1].soc_end_kwh / self.site.battery.capacity_kwh if self._dawn else None
            if c.key == "current_settings" and not self.moving:
                writes = 0.0          # already set on the inverter: nothing to write
            if c.key == "plan_early":
                writes += EARLY_WRITE_P   # zmiana końca okna ładowania (i powrót)
            if ens:
                # Brain 2: koszt oczekiwany = średnia ze wszystkich przyszłości (3 nazwane wg wag + zespół po równo),
                # „zły dzień” = średnia z 20 % najdroższych (CVaR) – odporne na jeden skrajny przypadek
                ec, ew, es = [], [], []
                for sl in ens:
                    played, _ = self.follow(c, sl, soc, state)
                    ec.append(self.cost(played, hw))
                    ew.append(self.wear(played))
                    es.append(self.short(played))
                named = sum(sc.weight * costs[sc.key] for sc in scen)
                exp_cost = 0.25 * named + 0.75 * float(np.mean(ec))
                allc = sorted(ec + list(costs.values()))
                k = max(1, round(len(allc) * CVAR_Q))
                worst = max(float(np.mean(allc[-k:])), exp_cost)
                wear = 0.25 * wear + 0.75 * float(np.mean(ew))
                short = 0.25 * short + 0.75 * float(np.mean(es))
            else:
                exp_cost = sum(sc.weight * costs[sc.key] for sc in scen)
                worst = max(costs.values())
            # stickiness: changing strategy hour to hour must be clearly worth it (leaving the inverter alone never costs extra)
            if dawn:                                   # poziom z planu już jest: „ten sam” znaczy, że więcej nie ładuje
                # (dobicie z 79 do 80 % też nie: to dwa zapisy w falowniku dla 1 %, a przy rzadkim przeliczaniu bateria dojdzie do 90 %)
                now_ = soc / self.site.battery.capacity_kwh
                same = rano <= now_ + .005 if now_ >= self.last_level - .02 else abs(rano - self.last_level) <= .03
            else:
                same = self.last_key is None or c.key == self.last_key
            stick = 0.0 if same or c.key == "current_settings" and not self.moving and not dawn else self.SWITCH_COST_P
            if c.key == "plan_room":                   # zmienia tylko najbliższą noc, kolejne zostają jak w falowniku
                pen = self.cfg.entry_penalty_p
                writes = min(writes, sum(pen.get(s, DEFAULT_ENTRY_PENALTY[s]) for s in (BatteryState.CHARGE, BatteryState.NORMAL)))
            rows.append((Evaluation(c.key, costs, exp_cost, worst, writes, 0.0, grid, wear_p=round(wear, 2), short_p=round(short, 1),
                                    futures=len(scen) + len(ens)), c, same, writes + wear + short, level, stick))
            return rows[-1]

        for c in cands:
            judge(c)
        modes, evals, base = {}, [], None
        if self._need and self._level:                     # poziom bez zapasu już znamy: dokładamy opcje z zapasem dokładnie takim, jaki daje każde podejście
            base = self._rank(rows, "bold", dawn, None, self.risk == "bold")[1]      # w „Odważnym” z pierwszeństwem poprzedniego planu, jak dotąd
            for m in ("balanced", "cautious"):
                q = self._target(m, base)
                if q > base + self.LEVEL_TOL and (c := self._level(q, self._plans.get("plan_cautious" if m == "cautious" else "plan_expected"))) is not None:
                    judge(c)
        for m in MODES:
            ranked, lv, must, out_ = self._rank(rows, m, dawn, base, m == self.risk)
            modes[m] = (ranked[0][1], ranked[0][0], lv)
            if m == self.risk:
                evals, cands, needed = [e for e, _ in ranked], [c for _, c in ranked], must
                reserve = out_                             # odpadły nie przez koszt, tylko dlatego, że nie pasują do wybranego podejścia
        chosen = cands[0]
        self.last_key = chosen.key

        best, by = evals[0], {e.key: e for e in evals}
        e_exp = next(s for s in scen if s.key == "expected")
        reasons.insert(0, ("forecast", {"load": e_exp.load_kwh, "pv": e_exp.pv_kwh,
                                        "load_hi": sum(scen[1].slots[i].load_kwh for i in range(48)),
                                        "pv_lo": scen[1].pv_kwh}))
        reasons.append(("chosen", {"name": best.key, "expected": best.expected, "worst": best.worst,
                                   "grid": best.grid_charge_kwh}))
        distinct = [e for e in evals[1:]
                    if abs(e.expected - best.expected) > 0.5 or abs(e.worst - best.worst) > 0.5]
        if distinct:
            runner = min(distinct, key=lambda e: e.score) if best.key == "plan_robust" else distinct[0]
            reasons.append(("vs", {"name": runner.key, "diff": runner.score - best.score,
                                   "exp_diff": runner.expected - best.expected,
                                   "worst_diff": runner.worst - best.worst}))
            if runner.expected < best.expected - 0.5 and runner.key in reserve:
                reasons.append(("reserve", {"name": runner.key, "saving": best.expected - runner.expected}))
            elif runner.expected < best.expected - 0.5 and best.key == "plan_robust":
                reasons.append(("robust", {"name": runner.key, "saving": best.expected - runner.expected}))
            elif runner.expected < best.expected - 0.5:
                # tańszy w typowym dniu, a jednak przegrał: wyjaśnij dlaczego (zapisy / ryzyko)
                wear = runner.writes_p + max(0.0, runner.wear_p - best.wear_p)      # zapisy i bateria: jedno i drugie jest w ocenie, więc oba są w wyjaśnieniu
                left = best.expected - runner.expected - (runner.writes_p - best.writes_p) - (runner.wear_p - best.wear_p)
                key = "not_ready" if runner.short_p > best.short_p + 1 else "not_worth" if runner.worst > best.worst + 0.5 else "not_worth_switch" if left > 0.5 else "not_worth_writes"
                reasons.append((key, {"name": runner.key, "saving": best.expected - runner.expected,
                                              "writes": wear, "left": max(left, 0.0), "need": self.SWITCH_COST_P}))
        cur = by.get("current_settings")
        if cur and cur.key != best.key and cur.short_p > best.short_p + 1:
            reasons.append(("wish", {"more": max(0.0, best.expected - cur.expected)}))
        elif cur and cur.key != best.key:
            reasons.append(("vs_current", {"saving": cur.expected - best.expected}))
        elif cur:
            reasons.append(("current_is_best", {}))
        return Decision(chosen, evals, scen, reasons, cands, modes, needed and chosen.key != "current_settings")

    LEVEL_TOL = 0.01      # tyle (0..1) poziomu baterii to ten sam poziom
    KEEP_TOL = 0.03       # dla mniejszej różnicy nie warto zmieniać ustawień falownika ani poziomu z poprzedniego planu

    def _target(self, risk: str, base: float) -> float:
        """Poziom (0..1) rano w tym podejściu: najtańszy średnio (base) i część tego, czego brakuje do pochmurnego dnia."""
        return base + RESERVE[risk] * max(0.0, self._need / self.site.battery.capacity_kwh - base)

    def _allowed(self, rows: list, risk: str, base: float | None, active: bool) -> list[bool]:
        """Które opcje pasują do podejścia: rano w baterii tyle, ile ono każe. Gdy nie ma jednej taniej nocy (ceny zmieniają się kilka razy
        na dobę), zamiast poziomu rano porównuje się, ile prądu z sieci opcja kupuje na zapas."""
        cap = self.site.battery.capacity_kwh
        if self._need:
            if base is None:
                return [True] * len(rows)
            lo, got = self._target(risk, base), [r[4] for r in rows]
            hi = {"bold": base, "balanced": self._target("cautious", base), "cautious": 1.0}[risk]
            if active and self.last_level is not None and (risk != "cautious" or lo - self.last_level <= 2 * self.KEEP_TOL):
                lo = min(lo, self.last_level - .02)        # trwa noc: poziom, do którego bateria już dochodzi, nie pnie się za jej stanem (te same 2 % co w „już jest” wyżej)
                hi = max(hi, self.last_level)
            tol = (self.LEVEL_TOL, self.KEEP_TOL)
        else:
            grid = {r[0].key: r[0].grid_charge_kwh for r in rows}
            mid = grid.get("plan_expected", 0.0)
            dull = max(mid, grid.get("plan_cautious", mid))
            (lo, hi), got = {"bold": (0.0, mid), "balanced": (mid, dull), "cautious": (dull, math.inf)}[risk], [r[0].grid_charge_kwh for r in rows]
            tol = (.02 * cap, .04 * cap)
        lo, hi = min(lo, max(got)), max(hi, min(got))      # więcej niż się zdąży albo mniej niż już jest: najbliższa możliwa opcja
        out = []
        for (e, *_), g in zip(rows, got):
            cur = e.key == "current_settings" and not self.moving
            # obecne ustawienia nic nie kosztują, więc wolno im mieć więcej, niż trzeba – ale nie mniej
            out.append(g >= lo - tol[cur] and (cur or g <= max(hi, lo) + tol[0]))
        # życzenie użytkownika (pełna bateria na godzinę, zapas na burzę) jest ważniejsze niż podejście do ryzyka
        wish = min(r[0].short_p for r in rows)
        if any(r[0].short_p <= wish + 1 and not ok for r, ok in zip(rows, out)) and not any(r[0].short_p <= wish + 1 and ok for r, ok in zip(rows, out)):
            out = [ok or r[0].short_p <= wish + 1 for r, ok in zip(rows, out)]
        return out

    def _rank(self, rows: list, risk: str, dawn: int, base: float | None, active: bool) -> tuple[list, float | None, bool, set]:
        """Kolejność opcji w danym podejściu: najpierw te, które do niego pasują, od najlepszej. Zwraca ([(ocena, opcja)], % rano, czy obecne ustawienia odpadły, klucze opcji spoza podejścia)."""
        rows = [r for r in rows if r[1].risk in (None, risk)]
        lam, fits = RISK_LAMBDA[risk], self._allowed(rows, risk, base, active)
        own = [(replace(e, score=e.expected + lam * (e.worst - e.expected) + extra + (stick if active else 0.0)), c, same, ok or e.key == "plan_robust", lv)
               for (e, c, same, extra, lv, stick), ok in zip(rows, fits)]
        if active and not self.moving and not dawn and self.last_key is not None and (stay := [e for e, _, same, _, _ in own if same]):
            # Pierwszeństwo poprzedniego planu chroni przed skakaniem o kilka pensów, a nie przed wyraźnie lepszym złym dniem.
            # W trakcie nocy nie: każde 10 % więcej to ok. 20 p mniej w zły dzień, więc poziom rósłby krok po kroku do pełna,
            # choć wieczorny plan już ten zły dzień policzył. Nowa, gorsza prognoza i tak zmieni wynik o więcej niż SWITCH_COST_P.
            for e, _, same, _, _ in own:
                if not same and e.key != "current_settings" and e.worst <= stay[0].worst - self.BAD_DAY_P:
                    e.score -= self.SWITCH_COST_P
        # z poziomów „miejsca na słońce” zostaje jeden: najwyższy z tych, które kosztują prawie tyle samo co najlepszy
        room = [x for x in own if x[0].key == "plan_room"]
        if room:
            room = [x for x in room if x[3]] or room
            low = min(x[0].score for x in room)
            keep = next(x for x in room if x[0].score <= low + 1)
            own = [x for x in own if x[0].key != "plan_room" or x is keep]
        # lowest score wins; on a (near) tie prefer changing nothing, then the simplest plan
        order = ["current_settings", "plan_expected", "plan_cautious", "plan_bold", "no_grid_charge", "plan_early", "plan_room", "plan_robust"]
        # plan odporny już sam porównał wszystkie ruchy we wszystkich przyszłościach i w ciągu dnia dopasowuje się do tego, co się
        # dzieje; tu jest widać tylko jego pierwszy przebieg, więc ta ocena byłaby dla niego zaniżona
        own.sort(key=lambda x: (x[0].key != "plan_robust", not x[3], round(x[0].score), order.index(x[0].key)))
        # Prawie remis między planami, które i tak coś zmieniają: wygrywa ten, który mniej traci w zły dzień. Różnica 1–2 p na 48 h
        # jest mniejsza niż błąd prognozy, a w zły dzień bywa to pół funta. Obecne ustawienia i plan odporny zostają, jak były.
        if own[0][0].key not in ("current_settings", "plan_robust"):
            near = [x for x in own if x[3] and x[0].score <= own[0][0].score + self.TIE_P and x[0].key not in ("current_settings", "plan_robust")]
            safe = min(near, key=lambda x: round(x[0].worst))
            own.remove(safe)
            own.insert(0, safe)
        return [(e, c) for e, c, *_ in own], own[0][4], any(e.key == "current_settings" and not ok for e, _, _, ok, _ in own), {e.key for e, _, _, ok, _ in own if not ok}


def _same_price(plans: list[SlotPlan], i: int) -> list[SlotPlan]:
    """Sprzedaż od i-tej półgodziny, dopóki trwa bez przerwy i po tej samej cenie."""
    out = []
    for p in plans[i:]:
        if p.state is not BatteryState.EXPORT or abs(p.slot.export_p - plans[i].slot.export_p) > 0.01 or p.slot.bonus_eks_p != plans[i].slot.bonus_eks_p:
            break
        out.append(p)
    return out


def _in_win(t, start, end) -> bool:
    """Czy godzina t jest w oknie [start, end) – także przez północ (jak w falowniku)."""
    if start == end:
        return False
    if start < end:
        return start <= t < end
    return t >= start or t < end
