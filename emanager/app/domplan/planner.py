"""48-hour battery planner (dynamic programming over battery energy).

For each 30-minute slot the planner chooses one universal BatteryState and how
far to charge/discharge. It minimises the electricity bill plus a small penalty
every time the state changes, so the plan stays stable and the inverter is not
re-written for tiny gains.
"""
from __future__ import annotations

import math

from dataclasses import dataclass

from .model import (SLOT_HOURS, BatteryState, HeatSource, HotWaterSpec,
                    SiteSpec, Slot, SlotPlan)

STEP_KWH = 0.1  # battery energy resolution (~1% of a 9.6 kWh battery)


@dataclass
class Flows:
    import_kwh: float
    export_kwh: float
    curtailed_kwh: float
    grid_to_battery_kwh: float

    def cost(self, slot: Slot) -> float:
        return self.import_kwh * slot.import_p - self.export_kwh * slot.export_p


def slot_flows(site: SiteSpec, slot: Slot, delta_kwh: float,
               hours: float = SLOT_HOURS) -> Flows:
    """Energy flows in one slot for a given change in stored battery energy.

    Hybrid (DC-coupled) model: PV can charge the battery on the DC side, but
    everything leaving the inverter on the AC side is limited to inverter_ac_w.
    A working inverter also uses a constant power itself (battery.own_w); an idle one (no sun, battery resting) does not.
    """
    b = site.battery
    ac_cap = site.inverter_ac_w / 1000 * hours
    export_cap = site.export_limit_w / 1000 * hours
    pv, load = slot.pv_kwh, slot.load_kwh
    grid_to_bat = rest = 0.0
    own = b.own_kwh(hours)

    if delta_kwh > 0:
        need = delta_kwh / b.charge_eff
        pv_to_bat = min(pv, need)
        grid_to_bat = need - pv_to_bat
        own = min(own, pv + need)                # gdy energii przepływa mniej, falownik pracował tylko chwilę
        left = max(pv - pv_to_bat - own, 0.0)
        rest = max(own - (pv - pv_to_bat), 0.0)  # czego nie dało słońce, falownik bierze z sieci
        ac_out = min(left, ac_cap)
        curtailed = left - ac_out
    else:
        out = -delta_kwh * b.discharge_eff
        left = pv + out - min(own, pv + out)
        ac_out = min(left, ac_cap)
        curtailed = max(left - ac_cap, 0.0)  # (only PV is ever really curtailed)

    net = load - ac_out + grid_to_bat + rest
    imp = max(net, 0.0)
    exp = max(-net, 0.0)
    if exp > export_cap:
        curtailed += exp - export_cap
        exp = export_cap
    return Flows(imp, exp, curtailed, grid_to_bat)


def natural_delta(site: SiteSpec, slot: Slot, soc_kwh: float,
                  hours: float = SLOT_HOURS, max_discharge_w: float | None = None) -> float:
    """What plain self-use would do to the battery this slot."""
    b = site.battery
    max_dis = (b.max_discharge_w if max_discharge_w is None else max_discharge_w) / 1000 * hours
    own = b.own_kwh(hours)                                     # pracujący falownik sam też zużywa prąd
    surplus = slot.pv_kwh - own - slot.load_kwh
    if surplus >= 0:
        stored = min(surplus * b.charge_eff, b.charge_gain(soc_kwh, b.max_charge_w, hours))
        return min(stored, b.capacity_kwh - soc_kwh)
    # falownik odda na dom najwyżej swoją moc AC, a słońce zajmuje jej część – więcej bateria nie oddaje
    out = min(-surplus, max(site.inverter_ac_w / 1000 * hours + own - slot.pv_kwh, 0.0))
    stored_out = min(out / b.discharge_eff, max_dis)
    return -min(stored_out, max(soc_kwh - b.min_kwh, 0.0))     # poniżej rezerwy bateria stoi (nie ładuje się sama)


def sell_delta(site: SiteSpec, slot: Slot, soc_kwh: float, left_kwh: float, floor_kwh: float) -> tuple[float, float]:
    """Sprzedaż z baterii pełną mocą w tej półgodzinie → (zmiana energii w baterii, jaka część półgodziny wystarczy).
    left_kwh – ile jeszcze ma pójść do sieci; bateria zasila przy tym dom i nie schodzi sprzedażą poniżej floor_kwh."""
    b, hours = site.battery, SLOT_HOURS
    own = b.own_kwh(hours)
    need = slot.load_kwh + own - slot.pv_kwh
    out = min(b.max_discharge_w / 1000 * hours * b.discharge_eff, max(site.inverter_ac_w / 1000 * hours + own - slot.pv_kwh, 0.0),
              max(soc_kwh - max(b.min_kwh, floor_kwh), 0.0) * b.discharge_eff)
    top = min(out - need, site.export_limit_w / 1000 * hours)
    if top <= 1e-6 or left_kwh <= 1e-6:
        return natural_delta(site, slot, soc_kwh), 0.0
    sold = min(top, left_kwh)
    return min(-(sold + need) / b.discharge_eff, natural_delta(site, slot, soc_kwh)), sold / top


def end_worth(site: SiteSpec, slots: list[Slot]):
    """Ile warta jest energia zostająca w baterii na końcu horyzontu: funkcja (kWh w baterii) → pensy.

    Horyzont (48 h) kończy się o dowolnej porze, np. o 17:30, w środku drogiej taryfy. To, co dom zużyje od tej
    chwili do najbliższego taniego prądu, zastąpi DROGI prąd z sieci. Reszta zmniejsza następne nocne ładowanie:
    jest warta tyle, ile kosztowałoby włożenie jej do baterii. Wyjątek: miejsce, które zajmie jutrzejsze słońce –
    ta część liczy się po najtańszej cenie. Gdy horyzont kończy się tuż przed końcem taniej taryfy (np. o 06:00), część,
    której nie zdąży się już doładować, też jest warta tyle, co drogi prąd. Gdyby całość liczyć po najtańszej cenie, pełna
    bateria pod koniec horyzontu wyglądałaby na stratę, a oszczędność planu na większą, niż jest (i rosłaby w nocy).
    Zużycie i ceny po horyzoncie: takie jak o tej samej porze w jego ostatniej dobie."""
    b = site.battery
    prices = [s.import_p for s in slots]
    cheap, top = min(prices), max(prices)
    base = cheap * b.discharge_eff
    wear = getattr(b, "wear_p_per_kwh", 0.0) or 0.0
    max_dis = b.max_discharge_w / 1000 * SLOT_HOURS
    steps: list[tuple[float, float]] = []            # (kWh z baterii, ile ponad najtańszą cenę za kWh)
    day = slots[-48:] if len(slots) >= 48 else []
    limit = cheap + 0.25 * (top - cheap)
    sun = left_sun = after = 0.0
    own = b.own_kwh(SLOT_HOURS)                      # w drogich godzinach falownik pracuje: jego zużycie też pokrywa bateria
    for s in day:
        if s.import_p <= limit:
            break                                    # znów tani prąd
        if s.pv_kwh > s.load_kwh + own:              # słońce ładuje baterię: ta energia pokryje najpierw to, co po nim
            sun += (s.pv_kwh - own - s.load_kwh) * b.charge_eff
            left_sun += (s.pv_kwh - own - s.load_kwh) * b.charge_eff
            continue
        kwh = min((s.load_kwh + own - s.pv_kwh) / b.discharge_eff, max_dis)
        own = min(left_sun, kwh)
        left_sun, kwh = left_sun - own, kwh - own
        if sun:                                      # przez słońce przetrwa tylko tyle, ile zmieści się obok niego
            kwh = min(kwh, max(0.0, b.capacity_kwh - b.min_kwh - sun - after))
            after += kwh
        if kwh > 0:
            steps.append((kwh, max(0.0, (s.import_p - cheap) * b.discharge_eff - wear)))
    dear = [s for s in day if s.import_p > limit]     # drogie godziny następnej doby: na nie ładuje się bateria w nocy
    if dear:
        surplus = sum(max(0.0, s.pv_kwh - own - s.load_kwh) for s in dear) * b.charge_eff    # tyle miejsca zajmie słońce
        need = sum(max(0.0, s.load_kwh + own - s.pv_kwh) for s in dear) / b.discharge_eff - surplus
        short = need > 0
        room = b.capacity_kwh - b.min_kwh - surplus if short else 0.0
        use = sum(s.import_p for s in dear) / len(dear) * b.discharge_eff - wear      # ile da w drogich godzinach
        refill = min(cheap / b.charge_eff, use) - base                                # ile kosztuje włożenie jej w nocy
        if day[0].import_p <= limit:                  # horyzont kończy się w taniej taryfie: ile jeszcze zdąży się doładować do jej końca?
            left_cheap = next(i for i, s in enumerate(day) if s.import_p > limit)
            late = need - left_cheap * site.planned_charge_w / 1000 * SLOT_HOURS * b.charge_eff
            if late > 0 and use > base:               # tego już nie zdąży, więc brak trzeba by kupić drogo
                steps.append((min(late, room), use - base))
                room -= min(late, room)
        if room > 0 and refill > 0:
            steps.append((room, refill))

    def worth(soc_kwh: float) -> float:
        left, v = soc_kwh - b.min_kwh, soc_kwh * base
        for kwh, extra in steps:
            if left <= 0:
                break
            v += min(kwh, left) * extra
            left -= kwh
        return v
    return worth


def _grid(x: float) -> int:
    return int(round(x / STEP_KWH))


DEFAULT_ENTRY_PENALTY = {
    # Pence-equivalent cost of switching INTO a state. Roughly proportional to the
    # number of inverter writes it takes, so the plan only changes state when the
    # saving is worth the EEPROM wear.
    BatteryState.NORMAL: 1.0,
    BatteryState.CHARGE: 3.0,
    BatteryState.HOLD: 6.0,
    BatteryState.EXPORT: 8.0,
    BatteryState.OFF: 3.0,
}


@dataclass
class PlannerConfig:
    entry_penalty_p: dict = None       # see DEFAULT_ENTRY_PENALTY
    # Device behaviour: slots where NORMAL cannot discharge the battery (e.g. Solis
    # holds the battery inside its TOU charge window even at 0 A). From the adapter.
    normal_blocks_discharge: object = None   # callable(Slot) -> bool
    export_allowed: object = None            # callable(Slot) -> bool
    charge_allowed: object = None            # callable(Slot) -> bool; None = wszędzie (sprzedaż nie może opierać się na ładowaniu w drogich godzinach)
    hold_allowed: object = None              # callable(Slot) -> bool; None = wszędzie
    # True: falownik ładuje zawsze pełną mocą, a po osiągnięciu celu kończy (okno przestawiane, okna.py). Ładowanie „po trochu” przez
    # drogie półgodziny, żeby nie zaczynać od nowa, byłoby planem, którego nie da się wykonać – więc niepełna moc kończy ładowanie.
    full_power: bool = False
    export_floor_kwh: float = 0.0            # sprzedaż z baterii nigdy poniżej tej energii
    export_floor: object = None              # callable(Slot) -> kWh | None: inna granica w tej półgodzinie (płatne wezwanie sieci)
    # Extra device-specific cost of entering a state in a given slot, e.g. Solis must
    # rewrite its charge window to grid-charge outside the cheap period.
    extra_entry_penalty: object = None       # callable(Slot, BatteryState) -> float
    requirements: tuple = ()                 # życzenia użytkownika co do poziomu baterii (model.Requirement)
    end_value_p_per_kwh: float | None = None  # value of energy left at the end of the horizon

    def __post_init__(self):
        if self.entry_penalty_p is None:
            self.entry_penalty_p = dict(DEFAULT_ENTRY_PENALTY)

    def floor_kwh(self, slot: Slot) -> float:
        own = self.export_floor(slot) if self.export_floor else None
        return self.export_floor_kwh if own is None else own


def plan(site: SiteSpec, slots: list[Slot], soc_kwh: float,
         cfg: PlannerConfig | None = None,
         current_state: BatteryState = BatteryState.NORMAL) -> list[SlotPlan]:
    """Backward dynamic programming over (battery level, previous state).

    Controlled moves (CHARGE / EXPORT / HOLD) land exactly on the energy grid.
    Self-use (NORMAL) follows the exact physical flow and the value of the
    resulting level is interpolated between grid points, so rounding can neither
    create nor destroy energy (the optimiser cannot exploit rounding).
    """
    cfg = cfg or PlannerConfig()
    b = site.battery
    lo, hi = _grid(b.min_kwh), _grid(b.capacity_kwh)
    states = list(BatteryState)
    NORMAL = states.index(BatteryState.NORMAL)
    CHARGE, index = BatteryState.CHARGE, {st: i for i, st in enumerate(states)}
    CH, EX = index[CHARGE], index[BatteryState.EXPORT]
    # ile zdąży się naładować w pół godziny z danego poziomu (prawie pełna bateria przyjmuje mniej, ale zawsze rusza dalej)
    max_ch = {s: max(1, _grid(b.charge_gain(s * STEP_KWH, site.planned_charge_w, SLOT_HOURS))) if site.planned_charge_w > 0 else 0
              for s in range(lo, hi + 1)}
    max_dis = _grid(b.max_discharge_w / 1000 * SLOT_HOURS)
    end_value = cfg.end_value_p_per_kwh
    worth = end_worth(site, slots) if end_value is None else lambda kwh: kwh * end_value

    ac_cap = site.inverter_ac_w / 1000 * SLOT_HOURS
    wear = getattr(b, "wear_p_per_kwh", 0.0) or 0.0   # koszt zużycia baterii za każdą przepływającą kWh
    n = len(slots)
    INF = float("inf")
    V_next = {s: [-worth(s * STEP_KWH)] * len(states) for s in range(lo, hi + 1)}
    choice: list[dict] = [None] * n

    def normal_delta(slot: Slot, soc: float, blocked: bool) -> float:
        nd = natural_delta(site, slot, soc)
        return 0.0 if blocked and nd < 0 else nd

    def interp(V: dict, x: float, si: int) -> float:
        x = min(max(x, lo), hi)
        i0 = int(math.floor(x))
        w = x - i0
        if w < 1e-9 or i0 >= hi:
            return V[min(i0, hi)][si]
        return (1 - w) * V[i0][si] + w * V[i0 + 1][si]

    for t in range(n - 1, -1, -1):
        slot = slots[t]
        V_t, ch_t = {}, {}
        move: dict[int, tuple] = {}          # sterowany ruch o d kroków kosztuje w tej półgodzinie tyle samo z każdego poziomu: (koszt, czy bierze z sieci)
        blocked = bool(cfg.normal_blocks_discharge and cfg.normal_blocks_discharge(slot))
        entry_cost = [cfg.entry_penalty_p[st] + (cfg.extra_entry_penalty(slot, st)
                      if cfg.extra_entry_penalty else 0.0) for st in states]
        ac_room = max(ac_cap + b.own_kwh(SLOT_HOURS) - slot.pv_kwh, 0.0)
        can_charge = not cfg.charge_allowed or cfg.charge_allowed(slot)
        can_export = not cfg.export_allowed or cfg.export_allowed(slot)
        lo_exp = max(lo, math.ceil(cfg.floor_kwh(slot) / STEP_KWH - 1e-6))
        reserve = any(r.holds(slot.start) for r in cfg.requirements)
        wanted = [r for r in cfg.requirements if r.od <= slot.start <= r.do]

        def cost_of(d: int) -> tuple:
            f = slot_flows(site, slot, d * STEP_KWH)
            tie = f.grid_to_battery_kwh * t * 1e-4   # equal prices: charge earlier
            move[d] = m = (f.cost(slot) + slot.bonus_p * (f.import_kwh - f.export_kwh) - slot.bonus_eks_p * f.export_kwh + wear * abs(d) * STEP_KWH + tie, f.grid_to_battery_kwh > 1e-9)
            return m

        for s in range(lo, hi + 1):
            best_state = [INF] * len(states)
            arg_state = [None] * len(states)

            # NORMAL: exact self-use flow, interpolated value
            nd = normal_delta(slot, s * STEP_KWH, blocked)
            f = slot_flows(site, slot, nd)
            best_state[NORMAL] = f.cost(slot) + slot.bonus_p * (f.import_kwh - f.export_kwh) - slot.bonus_eks_p * f.export_kwh + wear * abs(nd) + interp(V_next, s + nd / STEP_KWH, NORMAL)
            arg_state[NORMAL] = (None, BatteryState.NORMAL)
            nat = nd / STEP_KWH

            # ruchy sterowane: trzymanie, ładowanie z sieci, sprzedaż
            if (reserve and can_charge) or (nd < -1e-9 and (not cfg.hold_allowed or cfg.hold_allowed(slot))):
                st = CHARGE if reserve and can_charge else BatteryState.HOLD     # zapas: okno ładowania trwa, bateria stoi, dom bierze z sieci
                m = move.get(0) or cost_of(0)
                if st is not CHARGE or m[1] or reserve:
                    best_state[index[st]] = m[0] + V_next[s][index[st]]
                    arg_state[index[st]] = (0, st)
            if can_charge:
                top = min(max_ch[s], hi - s)
                for d in range(max(math.floor(nat), 0) + 1, top + 1):
                    cost, grid = move.get(d) or cost_of(d)
                    if grid:                           # samo słońce to po prostu NORMAL
                        v = cost + V_next[s + d][NORMAL if cfg.full_power and d < top and not reserve else CH]
                        if v < best_state[CH]:
                            best_state[CH] = v
                            arg_state[CH] = (d, CHARGE)
            if can_export:
                for d in range(-min(max_dis, max(s - lo_exp, 0)), min(math.ceil(nat), 0)):
                    if -d * STEP_KWH * b.discharge_eff <= ac_room + 1e-9:
                        v = (move.get(d) or cost_of(d))[0] + V_next[s + d][EX]
                        if v < best_state[EX]:
                            best_state[EX] = v
                            arg_state[EX] = (d, BatteryState.EXPORT)

            best_by_prev = [INF] * len(states)
            arg_by_prev = [None] * len(states)
            can = [si for si in range(len(states)) if arg_state[si] is not None]
            for pi in range(len(states)):
                for si in can:
                    v = best_state[si] + (0.0 if pi == si else entry_cost[si])
                    if v < best_by_prev[pi]:
                        best_by_prev[pi] = v
                        arg_by_prev[pi] = arg_state[si]
            if wanted:                                 # za mało w baterii o tej porze: kara, więc plan naładuje wcześniej
                short = sum(r.missing_p(slot.start, s * STEP_KWH) for r in wanted)
                best_by_prev = [v + short for v in best_by_prev]
            V_t[s] = best_by_prev
            ch_t[s] = arg_by_prev
        V_next = V_t
        choice[t] = ch_t

    # forward pass with the exact battery level
    soc = min(max(soc_kwh, lo * STEP_KWH), hi * STEP_KWH)
    prev = states.index(current_state)
    out: list[SlotPlan] = []
    for t, slot in enumerate(slots):
        s = min(max(_grid(soc), lo), hi)
        d, st = choice[t][s][prev]
        if st is BatteryState.NORMAL:
            blocked = bool(cfg.normal_blocks_discharge and cfg.normal_blocks_discharge(slot))
            delta = normal_delta(slot, soc, blocked)
        else:
            delta = (s + d) * STEP_KWH - soc
        f = slot_flows(site, slot, delta)
        out.append(SlotPlan(slot, st, soc, soc + delta,
                            f.import_kwh, f.export_kwh, f.curtailed_kwh, f.cost(slot)))
        soc += delta
        part = cfg.full_power and st is BatteryState.CHARGE and d < min(max_ch[s], hi - s) and not any(r.holds(slot.start) for r in cfg.requirements)
        prev = NORMAL if part else states.index(st)
    return out


def plan_hot_water(plans: list[SlotPlan], hw: HotWaterSpec) -> None:
    """Choose the cheapest heat source for each day's hot water and update the plan.

    Order of preference is purely by cost per kWh of heat:
      curtailed solar (free) -> exported solar (lose export rate) ->
      grid immersion (import rate) vs oil (oil price / boiler efficiency).
    Battery energy is never used for the immersion.
    """
    oil_p = hw.oil_pence_per_kwh_heat
    slot_cap = hw.diverter_max_w / 1000 * SLOT_HOURS
    days: dict = {}
    for i, p in enumerate(plans):
        if p.slot.start.hour < hw.ready_by_hour and p.slot.start.date() not in hw.skip_days:
            days.setdefault(p.slot.start.date(), []).append(i)

    for idxs in days.values():
        # Only plan days whose full window (from midnight) is in the horizon
        # (o 00:30 dzisiejszy dzień jest już zaczęty: liczony jako pełny dawał trzecią dobę wody i skok kosztu)
        first = plans[idxs[0]].slot.start
        part = bool(first.hour or first.minute)
        if part and hw.room_kwh is None:
            continue
        chunks = []  # (cost_p_per_kwh, slot_index, kind, kwh)
        for i in idxs:
            p = plans[i]
            if p.curtailed_kwh > 0:
                chunks.append((0.0, i, "curtailed", min(p.curtailed_kwh, slot_cap)))
            sun = p.export_kwh if p.state is not BatteryState.EXPORT else min(p.export_kwh, max(0.0, p.slot.pv_kwh - p.slot.load_kwh))
            if sun > 0:                                # prąd sprzedawany z baterii to nie nadwyżka słońca
                chunks.append((p.slot.export_p, i, "export", sun))
            if hw.from_grid and not part:
                chunks.append((p.slot.import_p, i, "grid", slot_cap))
        chunks.sort(key=lambda c: c[0])

        need = hw.daily_need_kwh
        if hw.room_kwh is not None and idxs[0] == 0:      # a hot cylinder takes no more sun, however much there is
            need = min(need, hw.room_kwh)
        used_in_slot: dict[int, float] = {}
        for cost, i, kind, kwh in chunks:
            if need <= 1e-9 or cost >= oil_p:
                break
            room = slot_cap - used_in_slot.get(i, 0.0)
            take = min(kwh, need, room)
            if take <= 1e-9:
                continue
            p = plans[i]
            if kind == "curtailed":
                p.curtailed_kwh -= take
                p.diverted_curtailed_kwh += take
                src = HeatSource.SOLAR
            elif kind == "export":
                p.export_kwh -= take
                src = HeatSource.SOLAR
            else:
                p.import_kwh += take
                src = HeatSource.GRID
            p.cost_p += cost * take
            p.heat_cost_p += cost * take
            p.heat_source, p.heat_kwh = src, p.heat_kwh + take
            used_in_slot[i] = used_in_slot.get(i, 0.0) + take
            need -= take
            if part:                       # day already under way: only what the sun saves, no cost for the whole day's water
                p.oil_cost_p -= oil_p * take

        if need > 1e-9 and not part:  # the rest comes from oil, just before it is needed
            p = plans[idxs[-1]]
            other = HeatSource.GRID if hw.other_p is not None else HeatSource.OIL
            p.heat_source = other if p.heat_kwh == 0 else p.heat_source
            p.heat_kwh += need
            p.heat_cost_p += need * oil_p
            p.oil_cost_p += need * oil_p
