"""Dom odegrany dzień po dniu pod dowolną taryfą, baterią i panelami – wspólny silnik porównania taryf i kalkulatora na rok.

Każdy wariant liczy ten sam planer co na żywo i ten sam model baterii, a wie tylko to, co można było wiedzieć o danej porze:
prognozą jest średnia z trzech poprzednich dni. Dzięki temu żadna taryfa nie wygrywa dlatego, że plan „znał przyszłość”.
Auto i grzałka mają swoje zasady jak w aplikacji: nigdy z baterii; najpierw z nadwyżki słońca w godzinach, w których naprawdę
pracowały, a reszta w najtańszych godzinach nocy albo w tych samych godzinach co naprawdę – co tańsze.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta

from ..brain import Brain, Candidate
from ..inputs import Tariff
from ..model import BatterySpec, BatteryState, HotWaterSpec, SiteSpec, Slot
from ..planner import PlannerConfig, plan
from .okna import KARA_P

HALF = timedelta(minutes=30)
KROK = 24                      # nowy plan co 12 godzin (co 3 i 6 godzin wychodziło to samo co do pensa, a liczyło się 4 razy dłużej)
HORYZONT = 72                  # na 36 godzin
NOC = set(range(0, 14)) | set(range(44, 48))        # 22:00–07:00: wtedy auto stoi w domu, a bojler może grzać


@dataclass
class Dzien:
    data: date
    dom: list[float]                                # kWh na półgodzinę, bez auta i grzałki
    pv: list[float]
    luzne: dict[str, list[float]] = field(default_factory=dict)      # auto, woda: zmierzone kWh na półgodzinę


def miejsce(cfg) -> SiteSpec:
    """Ta sama bateria i falownik co w planie na żywo."""
    from .capacity import power_limits, wear_p_per_kwh
    from .replay import _eff
    bat, site = power_limits(cfg)
    return SiteSpec(battery=BatterySpec(capacity_kwh=cfg.battery_kwh, reserve_pct=getattr(cfg, "battery_min_pct", 20.0),
                                        wear_p_per_kwh=wear_p_per_kwh(cfg), **_eff(cfg), **bat), **site)


def _sloty(d: date, dom, pv, tar: Tariff, od: int = 0) -> list[Slot]:
    d0 = datetime.combine(d, time(0))
    out = []
    for i in range(od, od + len(dom)):
        t = d0 + i * HALF
        out.append(Slot(t, pv[i - od], dom[i - od], tar.import_at(t), tar.export_at(t)))
    return out


def odegraj(site: SiteSpec, dni: list[Dzien], tar: Tariff, sprzedaz: float | None = None, soc0: float | None = None, stop=lambda: False) -> list[dict] | None:
    """→ koszt każdego dnia w pensach: dom (z baterią i słońcem), auto, woda, eksport (zarobek), import_kwh. None = przerwano.
    sprzedaz: najniższy poziom baterii (kWh), do którego wolno ją sprzedawać do sieci; None = bez sprzedaży."""
    if not dni:
        return []
    bat = site.battery
    soc = max(bat.min_kwh, 0.3 * bat.capacity_kwh) if soc0 is None else soc0
    ma = bat.capacity_kwh > 0.1
    # to samo co na żywo przy oknach toczonych: pełna moc ładowania, bez trzymania baterii między oknami
    cfg = PlannerConfig(export_allowed=lambda s: False, hold_allowed=lambda s: False, full_power=True,
                        extra_entry_penalty=lambda s, st: KARA_P if st is BatteryState.CHARGE else 0.0)
    b, state, out = Brain(site, cfg, HotWaterSpec()), BatteryState.NORMAL, []
    for n, d in enumerate(dni):
        if stop():
            return None
        wzor = dni[max(0, n - 3):n] or [d]
        sr = [sum(getattr(w, k)[i] for w in wzor) / len(wzor) for k in ("dom", "pv") for i in range(48)]
        fdom, fpv = sr[:48], sr[48:]
        sl, played = _sloty(d.data, d.dom, d.pv, tar), []
        for k in range(0, 48, KROK):
            if ma:
                idx = [(k + i) % 48 for i in range(HORYZONT)]
                fc = _sloty(d.data, [fdom[i] for i in idx], [fpv[i] for i in idx], tar, k)
                c = cfg
                if sprzedaz is not None:
                    lo, hi = min(s.import_p for s in fc), max(s.import_p for s in fc)
                    c = replace(cfg, export_allowed=lambda s, g=lo + 0.25 * (hi - lo): s.import_p > g + 1e-9, export_floor_kwh=sprzedaz)
                b.cfg = c
                kroki = plan(site, fc, soc, c, state)[:KROK]
            else:
                from ..model import SlotPlan
                kroki = [SlotPlan(s, BatteryState.NORMAL, 0, 0, 0, 0, 0, 0) for s in sl[k:k + KROK]]
            q, _ = b.follow(Candidate("x", kroki), sl[k:k + KROK], soc, state)
            played += q
            soc, state = q[-1].soc_end_kwh, q[-1].state
        eks = [p.export_kwh for p in played]
        imp = sum(p.import_kwh for p in played)
        row = {"data": d.data.isoformat(), "dom": sum(p.import_kwh * p.slot.import_p for p in played), "eksport": 0.0}
        for co, m in d.luzne.items():
            row[co], kwh = _luzny(m, sl, eks)
            imp += kwh
        row["eksport"] = sum(e * s.export_p for e, s in zip(eks, sl))
        row["import_kwh"], row["eksport_kwh"], row["soc"] = imp, sum(eks), soc
        out.append(row)
    # bateria na końcu pełniejsza niż na początku to prąd już kupiony, ale jeszcze niezużyty
    tani = min(tar.import_at(datetime.combine(dni[-1].data, time(0)) + i * HALF) for i in range(48))
    start = max(bat.min_kwh, 0.3 * bat.capacity_kwh) if soc0 is None else soc0
    if ma:
        out[-1]["dom"] -= (soc - start) * tani / bat.charge_eff
    return out


def _luzny(m: list[float], sl: list[Slot], eks: list[float]) -> tuple[float, float]:
    """Auto albo grzałka jednego dnia → (koszt w pensach, kWh z sieci). Nadwyżkę zabiera z eks (nie zostanie sprzedana)."""
    left, moc = sum(m), max(m, default=0.0)
    if left <= 0.01:
        return 0.0, 0.0
    for i, v in enumerate(m):                           # słońce w godzinach, w których naprawdę pracowało
        x = min(v, eks[i], left)
        if x > 0:
            eks[i] -= x
            left -= x
    koszt = kwh = 0.0
    for p, i in sorted((sl[i].import_p, i) for i in range(48) if i in NOC or m[i] > 0.01):
        x = min(moc, left)
        if x <= 0.001:
            break
        koszt, kwh, left = koszt + x * p, kwh + x, left - x
    return koszt, kwh


def razem(dni: list[dict], stala: float) -> dict:
    """Średnio na dzień, w pensach."""
    n = max(1, len(dni))
    s = lambda k: round(sum(d.get(k, 0.0) for d in dni) / n, 2)          # noqa: E731
    out = {"dom": s("dom"), "auto": s("auto"), "woda": s("woda"), "eksport": s("eksport"), "stala": round(stala, 2), "import_kwh": s("import_kwh"), "eksport_kwh": s("eksport_kwh")}
    out["razem"] = round(out["dom"] + out["auto"] + out["woda"] - out["eksport"] + stala, 2)
    return out
