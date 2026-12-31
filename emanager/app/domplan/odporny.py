"""Plan odporny na pomyłki prognozy: taryfy z kilkoma tanimi porami i ładowanie, które wolno zaczynać kilka razy na dobę.

Zwykły planer (planner.py) zna jedną przyszłość i układa pod nią plan co do kilowatogodziny. Gdy dom zużyje więcej albo
słońce da mniej, bateria kończy się tuż przed tanią porą i resztę trzeba kupić drogo. Tu decyzja o każdej półgodzinie
zapada bez znajomości przyszłości: ma być najtańsza średnio we wszystkich przyszłościach naraz (te same, którymi mózg
ocenia plany: brain.ensemble), a od niej każda przyszłość toczy się dalej własnym zużyciem i słońcem. Zapas w baterii
bierze się więc z rachunku – tyle, ile naprawdę się opłaca – a nie z ustalonego z góry marginesu.

Blok ładowania wygląda tak, jak robi go falownik: pełną mocą do celu. Gdy godziny ładowania mają w falowniku swój cel
w procentach, bateria stoi potem na tym celu do końca bloku, a dom bierze prąd z sieci – plan umie to wykorzystać przed
drogą porą (stanie=True). Inne falowniki stoją tylko z pełną baterią, więc przy nich plan na postój nie liczy.

Czego ten plan nie robi: nie sprzedaje z baterii i nie zna życzeń (bateria pełna na godzinę, zapas na burzę). Wtedy
zostaje zwykły planer – rozstrzyga o tym brain.py.
"""
from __future__ import annotations

import numpy as np

from .model import SLOT_HOURS, BatteryState, SiteSpec, Slot, SlotPlan
from .planner import DEFAULT_ENTRY_PENALTY, PlannerConfig, end_worth, natural_delta, slot_flows

CZESCI = 12              # ile poziomów doładowania rozważa w pół godziny (ostatni = ile się zdąży)
POZIOMY = 80             # na ile poziomów dzieli baterię
PELNA = 0.98             # od tego poziomu bateria stoi w każdym falowniku, dopóki trwa okno ładowania
ZAKAZ = 1e6
OGON = 0.2               # „zły dzień” = średnia z 20 % najdroższych przyszłości (jak w brain.py)


def _przeplywy(site: SiteSpec, pv, load, delta):
    """slot_flows dla całych tablic: (import, eksport, prąd z sieci do baterii)."""
    b = site.battery
    ac, lim = site.inverter_ac_w / 1000 * SLOT_HOURS, site.export_limit_w / 1000 * SLOT_HOURS
    need, out = np.maximum(delta, 0.0) / b.charge_eff, np.maximum(-delta, 0.0) * b.discharge_eff
    sun = np.minimum(pv, need)
    own, left = np.minimum(b.own_kwh(SLOT_HOURS), pv + need + out), pv - sun + out      # zużycie samego falownika, gdy pracuje
    net = load - np.minimum(np.maximum(left - own, 0.0), ac) + need - sun + np.maximum(own - left, 0.0)
    return np.maximum(net, 0.0), np.minimum(np.maximum(-net, 0.0), lim), need - sun


def plan_odporny(site: SiteSpec, slots: list[Slot], przyszlosci: list[list[Slot]], soc_kwh: float, cfg: PlannerConfig,
                 current_state: BatteryState = BatteryState.NORMAL, ryzyko: float = 0.0,
                 stanie: bool = False) -> list[SlotPlan]:
    """slots: typowa prognoza (na niej rysuje się plan), przyszlosci: inne możliwe przebiegi tych samych półgodzin.
    ryzyko: o ile bardziej liczy się średnia z najdroższych przyszłości (0 = liczy się sama średnia)."""
    b, T = site.battery, len(slots)
    if not T or b.capacity_kwh - b.min_kwh < 0.2:
        return []
    swiat = [slots, *przyszlosci]
    pv, ld = (np.array([[getattr(s, k) for s in w] for w in swiat]).T for k in ("pv_kwh", "load_kwh"))       # [półgodzina, przyszłość]
    M, S = len(swiat), np.linspace(b.min_kwh, b.capacity_kwh, POZIOMY)
    krok, m = S[1] - S[0], np.arange(M)[None, :, None]
    hours, wear = SLOT_HOURS, getattr(b, "wear_p_per_kwh", 0.0) or 0.0
    zmiesci = np.array([min(b.charge_gain(s, site.planned_charge_w, hours), b.capacity_kwh - s) for s in S])      # z sieci
    slonce = np.array([min(b.charge_gain(s, b.max_charge_w, hours), b.capacity_kwh - s) for s in S])              # samo słońce
    czesci = np.arange(1, CZESCI + 1) / CZESCI
    worth = end_worth(site, slots)
    V = np.tile(np.array([-worth(s) for s in S]), (3, M, 1))              # [0 dom z baterii, 1 ładuje, 2 stoi na celu; przyszłość; poziom]
    bez_stania = 0.0 if stanie else np.where(S >= PELNA * b.capacity_kwh, 0.0, ZAKAZ)
    k = max(1, round(M * OGON))
    Q: list = [None] * T
    for t in range(T - 1, -1, -1):
        s0 = slots[t]
        P, L = pv[t][:, None], ld[t][:, None]
        W = b.own_kwh(hours)
        nad = np.maximum(P - W - L, 0.0) * b.charge_eff
        oddaje = np.minimum(np.minimum(np.maximum(L + W - P, 0.0), np.maximum(site.inverter_ac_w / 1000 * hours + W - P, 0.0)) / b.discharge_eff,
                            b.max_discharge_w / 1000 * hours)
        nat = np.minimum(nad, slonce) - np.minimum(oddaje, S - b.min_kwh)
        laduj = np.maximum(czesci[:, None, None] * zmiesci, np.maximum(nat, 0.0))
        delta = np.concatenate([nat[None], np.maximum(nat, 0.0)[None], np.broadcast_to(laduj, (CZESCI, M, POZIOMY))])      # dom z baterii, stoi, ładuje
        imp, exp, _ = _przeplywy(site, P, L, delta)
        koszt = imp * (s0.import_p + s0.bonus_p) - exp * (s0.export_p + s0.bonus_p + s0.bonus_eks_p) + wear * np.abs(delta) + 1e-4 * t * (delta > nat + 1e-9)
        if cfg.charge_allowed and not cfg.charge_allowed(s0):
            koszt[1:] += ZAKAZ
        koszt[1] += bez_stania
        x = (S + delta - S[0]) / krok
        i = np.clip(x.astype(int), 0, POZIOMY - 2)
        w = x - i
        po = np.empty_like(koszt)
        for gdzie, v in ((slice(0, 1), V[0]), (slice(1, -1), V[2]), (slice(-1, None), V[1])):      # niepełna moc albo postój: w tym bloku już nie ładuje
            po[gdzie] = v[m, i[gdzie]] * (1 - w[gdzie]) + v[m, i[gdzie] + 1] * w[gdzie]
        zostaje = koszt + po
        kara = {st: cfg.entry_penalty_p.get(st, DEFAULT_ENTRY_PENALTY[st]) + (cfg.extra_entry_penalty(s0, st) if cfg.extra_entry_penalty else 0.0)
                for st in (BatteryState.NORMAL, BatteryState.CHARGE)}
        nowa, ocena = np.empty_like(V), np.empty((3, CZESCI + 2, POZIOMY))
        for trwa in (0, 1, 2):
            q = zostaje.copy()
            if trwa:
                q[0] += kara[BatteryState.NORMAL]
            else:
                q[1:] += kara[BatteryState.CHARGE]
            if trwa == 2:
                q[2:] += ZAKAZ
            sr = q.mean(1)
            if ryzyko:
                sr += ryzyko * (np.partition(q, M - k, axis=1)[:, M - k:].mean(1) - sr)
            ocena[trwa] = sr
            nowa[trwa] = np.take_along_axis(q, sr.argmin(0)[None, None, :].repeat(M, 1), 0)[0]        # jedna decyzja dla wszystkich
        V, Q[t] = nowa, ocena

    # plan na typowej prognozie: tę decyzję, która zapadłaby przy takim poziomie baterii
    soc, trwa, out = min(max(soc_kwh, b.min_kwh), b.capacity_kwh), int(current_state is BatteryState.CHARGE), []
    for t, s in enumerate(slots):
        x = (soc - S[0]) / krok
        i = min(int(x), POZIOMY - 2)
        a = int((Q[t][trwa][:, i] * (1 - x + i) + Q[t][trwa][:, i + 1] * (x - i)).argmin())
        d, st = natural_delta(site, s, soc), BatteryState.NORMAL
        if a == 1:
            d, st = max(d, 0.0), BatteryState.CHARGE
        elif a:
            c = max((a - 1) / CZESCI * min(b.charge_gain(soc, site.planned_charge_w, hours), b.capacity_kwh - soc), d, 0.0)
            if slot_flows(site, s, c).grid_to_battery_kwh > 1e-6:           # samo słońce to zwykła praca
                d, st = c, BatteryState.CHARGE
        f = slot_flows(site, s, d)
        out.append(SlotPlan(s, st, soc, soc + d, f.import_kwh, f.export_kwh, f.curtailed_kwh, f.cost(s)))
        soc += d
        trwa = 0 if st is BatteryState.NORMAL else 1 if a == CZESCI + 1 else 2
    return out
