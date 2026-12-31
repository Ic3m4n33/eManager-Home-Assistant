"""Powtórka minionych dni na PRAWDZIWYCH danych – uczciwe porównanie strategii i autostrojenie.

Dla każdej zakończonej doby (zużycie, słońce i % baterii z Home Assistant) liczymy koszt prądu:
  • RZECZYWISTOŚĆ – to, co naprawdę się stało (np. pod sterowaniem innego programu): przepływy energii
    odtworzone z prawdziwego % baterii co pół godziny,
  • STAŁE TOU     – ładowanie do 100 % w tanim oknie, poza nim normalna praca,
  • eMANAGER      – decyzja co godzinę, WYŁĄCZNIE na prognozach, które eManager miał w danej chwili
    (archiwum „na dzień przed” – bez zaglądania w przyszłość), odegrana na prawdziwej pogodzie,
  • SUFIT         – plan, który znałby prawdziwą pogodę z góry (lepiej się nie da).
Wszystko tym samym modelem baterii i tą samą taryfą, a różnica stanu baterii na koniec doby
wyceniana jest po tym, ile kosztuje włożenie jej z powrotem w taniej porze – żeby nikt nie „zyskał” na pustej baterii o północy.
Liczymy też zapisy do falownika: rzeczywiste (z historii encji ustawień) i eManager (z tymi samymi
regułami pomijania zbędnych zapisów co na żywo).
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, time, timedelta

from ..brain import Brain, Candidate
from ..model import BatterySpec, BatteryState, HotWaterSpec, SiteSpec, Slot, SlotPlan
from ..planner import PlannerConfig, plan, slot_flows
from ..simulate import intent_from_plan
from .adapter import InverterView, ReadOnlyHAAdapter, in_window
from .okna import ZMIANA_P, plan_cfg

SLOT = timedelta(minutes=30)
RISKS = ("cautious", "balanced", "bold")


def _key(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M")


class Replayer:
    def __init__(self, cfg, archive: dict, actual: list, soc_hist: list, inv_changes: dict, solar_err: float = 0.2,
                 pv_spread=None, toczone: bool = False, chron: bool = False, czesto: bool = False, stanie: bool = False):
        self.cfg = cfg
        self.cap = cfg.battery_kwh
        from .capacity import power_limits, wear_p_per_kwh
        lim_bat, lim_site = power_limits(cfg)
        self.site = SiteSpec(battery=BatterySpec(capacity_kwh=cfg.battery_kwh, reserve_pct=getattr(cfg, "battery_min_pct", 20.0),
                                                 wear_p_per_kwh=wear_p_per_kwh(cfg), **_eff(cfg), **lim_bat), **lim_site)
        self.win = cfg.cheap_window
        self.archive = archive
        self.act = {_key(t): (zu, pv) for t, zu, pv in actual}
        self.soc = {_key(t): v for t, v in soc_hist}
        self.inv_changes = inv_changes
        self.solar_err = solar_err
        self.pv_spread = pv_spread
        self.tariff = cfg.tariff
        self.cheap = min(r.pence for r in cfg.tariff.import_rates)
        wo = lambda s: in_window(s.start.time(), *self.win)  # noqa: E731
        self.window_open = wo
        self.toczone = toczone                      # taryfa z kilkoma tanimi porami: okno jedzie za planem (okna.py), jak na żywo
        self.odporny, self.stanie = toczone and czesto, stanie
        self.pcfg = plan_cfg(czesto) if toczone else \
            PlannerConfig(normal_blocks_discharge=wo, export_allowed=lambda s: False,          # powtórka bez sprzedaży z baterii (ustawienie mogło być wtedy inne)
                                  extra_entry_penalty=lambda s, st: (1000.0 if chron else 8.0) if st is BatteryState.CHARGE and not wo(s) else 0.0)
        self.solis = replace(self.pcfg, normal_blocks_discharge=wo, hold_allowed=None, full_power=False)       # „zawsze do 100%”: okno stoi w tanich godzinach

    # ---- dane -------------------------------------------------------------------------
    def _slot(self, t: datetime, zu: float, pv: float) -> Slot:
        return Slot(t, pv, zu, self.tariff.import_at(t), self.tariff.export_at(t))

    def actual_slots(self, d0: datetime) -> list[Slot] | None:
        out = []
        for k in range(48):
            t = d0 + k * SLOT
            v = self.act.get(_key(t))
            if v is None or v[0] is None or v[1] is None:
                return None
            out.append(self._slot(t, v[0], v[1]))
        return out

    def forecast_at(self, decided: datetime, n: int) -> list[Slot] | None:
        """Prognoza na n slotów od `decided` – tylko taka, jaką eManager MIAŁ w chwili decyzji.
        Brak prognozy z tamtej chwili → prognoza tej samej pory dzień wcześniej (też znana wtedy)."""
        out = []
        dk = _key(decided)
        for k in range(n):
            t = decided + k * SLOT
            f = None
            for back in (0, 1, 2):
                c = self.archive.get(_key(t - timedelta(days=back)))
                if c is not None and c.get("zrobiona", "") <= dk:
                    f = c
                    break
            if f is None:
                return None
            out.append(self._slot(t, f["zu"], f["pv"]))
        return out

    # ---- strategie ---------------------------------------------------------------------
    def _settle(self, played: list[SlotPlan], soc0: float) -> float:
        cost = sum(p.cost_p for p in played)
        return cost - (played[-1].soc_end_kwh - soc0) * self.cheap / self.site.battery.charge_eff     # tyle kosztuje włożenie tej kWh z powrotem

    def reality(self, slots: list[Slot], d0: datetime) -> float | None:
        socs = [self.soc.get(_key(d0 + k * SLOT)) for k in range(49)]
        if any(v is None for v in socs):
            return None
        kwh = [v * self.cap / 100 for v in socs]
        played = []
        for k, s in enumerate(slots):
            f = slot_flows(self.site, s, kwh[k + 1] - kwh[k])
            played.append(SlotPlan(s, BatteryState.NORMAL, kwh[k], kwh[k + 1], f.import_kwh, f.export_kwh,
                                   f.curtailed_kwh, f.cost(s)))
        return self._settle(played, kwh[0])

    def fixed(self, slots: list[Slot], soc0: float) -> float:
        b = Brain(self.site, self.solis, HotWaterSpec())
        cand = Candidate("current_settings", [SlotPlan(s, BatteryState.CHARGE if self.window_open(s) else BatteryState.NORMAL,
                                                        0, self.cap if self.window_open(s) else 0, 0, 0, 0, 0) for s in slots])
        played, _ = b.follow(cand, slots, soc0)
        return self._settle(played, soc0)

    def ceiling(self, slots: list[Slot], soc0: float, next_slots: list[Slot] | None) -> float:
        horizon = slots + (next_slots or [])
        b = Brain(self.site, self.pcfg, HotWaterSpec())
        best = plan(self.site, horizon, soc0, self.pcfg, BatteryState.NORMAL)
        played, _ = b.follow(Candidate("ceiling", best[:48]), slots, soc0)
        return self._settle(played, soc0)

    def emanager(self, slots: list[Slot], d0: datetime, soc0: float, risk: str, every: int = 2) -> tuple[float, int] | None:
        """Decyzja co `every` sloty (domyślnie co godzinę) na prognozie z tamtej chwili."""
        b = Brain(self.site, self.pcfg, HotWaterSpec(), risk=risk)
        b.pv_spread, b.moving, b.odporny, b.stanie = self.pv_spread, self.toczone, self.odporny, self.stanie
        if self.toczone:
            b.SWITCH_COST_P = ZMIANA_P
        ad = ReadOnlyHAAdapter({}, self.win)
        ad.view = InverterView(charge_a=50, charge_start=self.win[0], charge_end=self.win[1], max_discharge_a=62)
        soc, state, played_all, writes = soc0, BatteryState.NORMAL, [], 0
        for k in range(0, 48, every):
            t = d0 + k * SLOT
            fc = self.forecast_at(t, 96)
            if fc is None:
                return None
            lo = [s.load_kwh * 0.75 for s in fc]
            hi = [s.load_kwh * 1.3 for s in fc]
            dec = b.decide(fc, lo, hi, self.solar_err, soc, state, self.window_open)
            intent = intent_from_plan(dec.chosen.plan, self.cap)
            if self.toczone:                                          # nowe ładowanie = nowe godziny w oknie
                writes += 4 * sum(p.state is BatteryState.CHARGE and (q := ([None] + dec.chosen.plan)[i]) is not None and q.state is not BatteryState.CHARGE
                                  for i, p in enumerate(dec.chosen.plan[:every]))
            for c in () if self.toczone else ad.describe(t, intent, 100 * soc / self.cap):    # te same reguły pomijania zapisów co na żywo
                writes += 1
                if c.what == "chg.tou_zero":
                    ad.view.charge_a = 0
                elif c.what == "chg.tou_current":
                    ad.view.charge_a = float(c.wanted)
                elif c.what == "chg.hold":
                    ad.view.max_discharge_a = 0
                elif c.what == "chg.discharge_restore":
                    ad.view.max_discharge_a = 62
            played, _ = b.follow(Candidate("x", dec.chosen.plan[:every]), slots[k:k + every], soc, state)
            played_all += played
            soc, state = played[-1].soc_end_kwh, played[-1].state
        return self._settle(played_all, soc0), writes

    # ---- samoocena --------------------------------------------------------------------------
    def ocena(self, row: dict, slots: list[Slot], d0: datetime) -> dict | None:
        """Ocena jednego dnia: ile zabrakło do planu idealnego i co to kosztowało najwięcej.
        Strata = błąd prognozy (plan eManagera kontra idealny) + reszta (bateria pracowała inaczej, niż chciał plan)."""
        em = (row["emanager"].get("balanced") or {}).get("koszt_p")
        rz, sufit = row["rzeczywistosc_p"], row["sufit_p"]
        if rz is None or em is None:
            return None
        strata, prog = max(0.0, rz - sufit), max(0.0, em - sufit)
        reszta = max(0.0, strata - prog)
        prog = strata - reszta
        prad = sum(s.load_kwh * s.import_p for s in slots) or 1.0          # ile kosztowałby dom bez słońca i baterii – miara dnia
        rel = strata / prad
        out = {"slowo": "bardzo_dobra" if rel < 0.03 else "dobra" if rel < 0.08 else "przecietna" if rel < 0.15 else "slaba",
               "strata_p": round(strata, 1), "powod": "nic"}
        if rel < 0.03:
            return out
        if reszta > prog:
            return out | {"powod": "bateria", "powod_p": round(reszta, 1)}
        fc = self.forecast_at(d0, 48)
        sl, zu = ((sum(s.pv_kwh for s in fc), sum(s.pv_kwh for s in slots)), (sum(s.load_kwh for s in fc), sum(s.load_kwh for s in slots))) if fc else ((0, 0), (0, 0))
        a, b, co = (*sl, "slonce") if abs(sl[0] - sl[1]) >= abs(zu[0] - zu[1]) else (*zu, "zuzycie")
        if abs(a - b) < 0.05 * max(b, 1.0):
            return out | {"powod": "pora", "powod_p": round(prog, 1)}      # suma dnia się zgadza, godziny nie
        return out | {"powod": co + ("_mniej" if b < a else "_wiecej"), "powod_p": round(prog, 1), "prognoza_kwh": round(a, 1), "bylo_kwh": round(b, 1)}

    # ---- całość ---------------------------------------------------------------------------
    def run(self, today: datetime, days: int = 7, risks=RISKS) -> dict:
        out = []
        for back in range(days, 0, -1):
            d0 = datetime.combine((today - timedelta(days=back)).date(), time(0))
            slots = self.actual_slots(d0)
            if slots is None:
                continue
            soc0v = self.soc.get(_key(d0))
            soc0 = (soc0v if soc0v is not None else 50.0) * self.cap / 100
            row = {"data": d0.strftime("%Y-%m-%d"), "rzeczywistosc_p": self.reality(slots, d0),
                   "stale_p": round(self.fixed(slots, soc0), 1),
                   "sufit_p": round(self.ceiling(slots, soc0, self.actual_slots(d0 + timedelta(days=1))), 1),
                   "zapisy_rzeczywiste": self.inv_changes.get(d0.strftime("%Y-%m-%d")), "emanager": {}}
            if row["rzeczywistosc_p"] is not None:
                row["rzeczywistosc_p"] = round(row["rzeczywistosc_p"], 1)
            for r in risks:
                e = self.emanager(slots, d0, soc0, r)
                if e is not None:
                    row["emanager"][r] = {"koszt_p": round(e[0], 1), "zapisy": e[1]}
            # „idealny” to najlepszy ze sposobów: plan patrzy dwie doby naprzód, więc sam jeden dzień mógłby wypaść gorzej niż prostszy sposób
            row["sufit_p"] = min([row["sufit_p"], row["stale_p"]] + [e["koszt_p"] for e in row["emanager"].values()])
            row["ocena"] = self.ocena(row, slots, d0)
            out.append(row)
        # autostrojenie: które podejście do ryzyka byłoby najtańsze na tych dniach
        full = [r for r in out if len(r["emanager"]) == len(risks)]
        tuned = None
        if len(full) >= 3:
            tot = {k: sum(r["emanager"][k]["koszt_p"] for r in full) for k in risks}
            best = min(tot, key=tot.get)
            tuned = {"ryzyko": best if tot[best] < tot["balanced"] - 1 else "balanced", "dni": len(full),
                     "suma_p": {k: round(v, 1) for k, v in tot.items()}}
        return {"dni": out, "autostrojenie": tuned, "policzono": today.strftime("%Y-%m-%dT%H:%M")}


def pamiec(args: tuple, toczone: bool, wynik: dict, today: datetime, czesto: bool = False) -> dict | None:
    """Ile na dniach TEGO domu daje przestawianie okna za planem w porównaniu z oknem stojącym w taniej porze i ile to zapisów
    (pamiec.py). Jeden ze sposobów policzyła już powtórka (wynik), drugi liczymy tu na tych samych dniach."""
    inny = Replayer(*args[:7], toczone=not toczone, chron=toczone, czesto=czesto)
    rows = []
    for d in wynik.get("dni") or []:
        e = (d.get("emanager") or {}).get("balanced")
        d0 = datetime.strptime(d["data"], "%Y-%m-%d")
        slots = inny.actual_slots(d0)
        if not e or slots is None:
            continue
        soc0 = inny.soc.get(_key(d0))
        x = inny.emanager(slots, d0, (50.0 if soc0 is None else soc0) * inny.cap / 100, "balanced")
        if x is not None:
            ja, on = (e["koszt_p"], e["zapisy"]), x
            rows.append((on, ja) if toczone else (ja, on))           # (chron, wiecej)
    if len(rows) < 3:
        return None
    n = len(rows)
    return {"dni": n, "zysk_p": round(sum(a[0] - b[0] for a, b in rows) / n, 1), "zapisy": round(sum(b[1] for _, b in rows) / n, 1),
            "zapisy_chron": round(sum(a[1] for a, _ in rows) / n, 1)}


def _eff(cfg) -> dict:
    """Sprawność baterii w planie: zmierzona (Raporty → Bateria), a do czasu pomiarów – domyślna 95% × 95%."""
    from .capacity import plan_efficiency
    e, w, o = plan_efficiency(getattr(cfg, "battery_rt", None)), getattr(cfg, "battery_taper", None), getattr(cfg, "battery_own_w", None)
    return ({"charge_eff": e, "discharge_eff": e} if e else {}) | ({"taper": tuple(w)} if w else {}) | ({"own_w": o} if o else {})
