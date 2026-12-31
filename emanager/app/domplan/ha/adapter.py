"""Adapter „tylko odczyt” dla falownika widzianego przez Home Assistant.

Czyta aktualne ustawienia (okno i prąd ładowania TOU) i na tej podstawie:
- mówi planerowi, jak falownik się zachowuje (np. w oknie ładowania bateria nie oddaje energii),
- opisuje, CO zostałoby zmienione, żeby wykonać plan – ale niczego nie zapisuje.
Zmiany, które nie są potrzebne (wartość już jest taka sama), są liczone jako „zapisy oszczędzone”.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

from ..model import BatteryState, Intent, Slot
from .data import _num

MAX_A = 62.5              # zapas, gdy encja falownika nie podaje swojego maksimum (Solis RHI-3K: 62,5 A)
TOP_A = 100.0             # najwyższy prąd, jaki eManager w ogóle zapisuje (apply.LIMITS)


def in_window(t: time, start: time, end: time) -> bool:
    if start == end:
        return False
    if start < end:
        return start <= t < end
    return t >= start or t < end


@dataclass
class InverterView:
    """Aktualne ustawienia falownika odczytane z HA (None = brak encji)."""
    charge_a: float | None = None
    charge_start: time | None = None
    charge_end: time | None = None
    modes: str = ""
    discharge_a: float | None = None        # prąd rozładowania TOU (jeśli encja jest)
    max_discharge_a: float | None = None    # maks. prąd rozładowania (0 = bateria „wstrzymana”)
    charge_a_max: float | None = None       # najwyższy prąd, jaki przyjmuje falownik (atrybut „max” encji)
    discharge_a_max: float | None = None
    charge_a_user: float | None = None      # prąd ustawiony przez użytkownika, zanim eManager dał 0 A
    discharge_a_user: float | None = None

    @staticmethod
    def _back(user, top) -> float:
        top = min(top if top and top > 0 else MAX_A, TOP_A)
        return min(user, top) if user and user > 0 else top

    @property
    def back_charge_a(self) -> float:
        """Prąd po powrocie z 0 A: to, co było ustawione w falowniku, a gdy nie wiadomo – maksimum falownika."""
        return self._back(self.charge_a_user, self.charge_a_max)

    @property
    def back_discharge_a(self) -> float:
        return self._back(self.discharge_a_user, self.discharge_a_max)

    def window(self, fallback: tuple[time, time]) -> tuple[time, time]:
        if self.charge_start is not None and self.charge_end is not None:
            return self.charge_start, self.charge_end
        return fallback


@dataclass
class PlannedChange:
    what: str             # klucz tekstu (i18n), np. "chg.tou_current"
    entity: str | None
    current: object
    wanted: object

    @property
    def needed(self) -> bool:
        return self.current != self.wanted


@dataclass
class ReadOnlyHAAdapter:
    entities: dict                       # role → encja (z configu „falownik”)
    cheap_window: tuple[time, time]
    view: InverterView = field(default_factory=InverterView)
    selling: bool = False                # trwa sprzedaż z baterii (sprzedaz.py)
    user_amps: dict | None = None        # rola → prąd ustawiony przez użytkownika (user_amps() z dziennika zmian)

    # ---- odczyt ---------------------------------------------------------------
    def read(self, states: dict[str, dict]) -> InverterView:
        def num(role, top_v=1000.0):
            """Liczba z falownika albo None. Wartość niemożliwa (nan, ujemna, godzina 300) to błąd odczytu: liczona jako
            prawdziwa dawała plan z cudzym oknem ładowania i radę, żeby „poprawić” dobre ustawienie."""
            e = self.entities.get(role)
            v = _num(states[e].get("state")) if e and e in states else None
            return v if v is not None and 0 <= v <= top_v else None

        def hm(h_role, m_role):
            h, m = num(h_role, 24), num(m_role, 59)
            return time(int(h) % 24, int(m or 0) % 60) if h is not None else None

        def top(role):
            e = self.entities.get(role)
            return _num(((states.get(e) or {}).get("attributes") or {}).get("max")) if e else None

        user = self.user_amps or {}
        e_modes = self.entities.get("tryby")
        self.view = InverterView(
            charge_a=num("prad_ladowania_tou"),
            charge_start=hm("ladowanie_start_godzina", "ladowanie_start_minuta"),
            charge_end=hm("ladowanie_stop_godzina", "ladowanie_stop_minuta"),
            modes=str(states.get(e_modes, {}).get("state", "")) if e_modes else "",
            discharge_a=num("prad_rozladowania_tou"),
            max_discharge_a=num("max_prad_rozladowania"),
            charge_a_max=top("prad_ladowania_tou"), discharge_a_max=top("max_prad_rozladowania"),
            charge_a_user=user.get("prad_ladowania_tou"), discharge_a_user=user.get("max_prad_rozladowania"),
        )
        return self.view

    def current_state(self, now: datetime) -> BatteryState:
        """Co falownik robi według obecnych ustawień."""
        w = self.view.window(self.cheap_window)
        if self.selling:
            return BatteryState.EXPORT
        if in_window(now.time(), *w) and (self.view.charge_a or 0) > 0:
            return BatteryState.CHARGE
        return BatteryState.NORMAL

    # ---- zachowanie urządzenia (dla planera) ------------------------------------
    def normal_blocks_discharge(self, slot: Slot) -> bool:
        return in_window(slot.start.time(), *self.view.window(self.cheap_window))

    def export_allowed(self, slot: Slot) -> bool:
        return not in_window(slot.start.time(), *self.view.window(self.cheap_window))

    def extra_entry_penalty(self, slot: Slot, state: BatteryState) -> float:
        if state is BatteryState.CHARGE and not in_window(slot.start.time(), *self.cheap_window):
            return 8.0
        return 0.0

    # ---- „co bym zrobił” (bez zapisu) ---------------------------------------------
    def describe(self, now: datetime, intent: Intent, soc_pct: float | None = None) -> list[PlannedChange]:
        """Co trzeba by zmienić w falowniku, żeby wykonać plan – TYLKO zmiany, które naprawdę
        zmieniają działanie falownika. Zapisy bez skutku są pomijane, a powód trafia do
        self.avoided (np. „w oknie ładowania falownik i tak nie rozładowuje”). Każdy zapis
        zużywa pamięć falownika (EEPROM), więc zbędny zapis to czysta strata."""
        e, v = self.entities, self.view
        ch: list[PlannedChange] = []
        self.avoided: list[str] = []
        in_win = in_window(now.time(), *v.window(self.cheap_window))
        full = soc_pct is not None and soc_pct >= 99.0
        st = intent.state

        def need_charge_zero():
            # „nie ładuj z sieci” w oknie TOU: wystarczy prąd ładowania 0 A – chyba że bateria pełna
            if full:
                self.avoided.append("skip.full")
            elif v.charge_a is not None and v.charge_a <= 0:
                self.avoided.append("skip.same")
            else:
                ch.append(PlannedChange("chg.tou_zero", e.get("prad_ladowania_tou"), _r(v.charge_a), 0.0))

        if st is BatteryState.CHARGE:
            if in_win and full:
                self.avoided.append("skip.full")
            elif v.charge_a is not None and v.charge_a > 0:
                # prąd jest ustawiony w falowniku – zostaje; eManager zmienia go tylko, gdy jest 0 A
                self.avoided.append("skip.same")
            else:
                ch.append(PlannedChange("chg.tou_current", e.get("prad_ladowania_tou"), _r(v.charge_a), v.back_charge_a))
            if not in_win and intent.until:
                # koniec okna = koniec taniego okna, gdy ładowanie mieści się w nim (bez rozładowania do końca taniej ceny)
                cw, start = self.cheap_window, now.replace(second=0, microsecond=0)
                start = start.replace(minute=0 if start.minute < 30 else 30)
                last = intent.until - timedelta(minutes=30)
                # w tanim oknie → całe tanie okno (obejmie też jutrzejszą noc, bez skracania); poza nim → blok z planu
                want = cw if in_window(start.time(), *cw) and in_window(last.time(), *cw) else (start.time(), intent.until.time())
                ch.append(PlannedChange("chg.window", e.get("ladowanie_start_godzina"),
                                        _w(v.charge_start, v.charge_end), _w(*want)))
        elif st is BatteryState.NORMAL:
            if in_win:
                need_charge_zero()
            if v.max_discharge_a is not None and v.max_discharge_a <= 0 and not in_win:
                # wcześniejsze „wstrzymanie” zostawiło 0 A – przywróć rozładowanie
                ch.append(PlannedChange("chg.discharge_restore", e.get("max_prad_rozladowania"), 0.0, v.back_discharge_a))
        elif st is BatteryState.HOLD:
            if in_win:
                # W oknie ładowania falownik i tak NIE rozładowuje baterii → prąd rozładowania bez zmian.
                self.avoided.append("skip.hold_in_window")
                need_charge_zero()
            elif v.max_discharge_a is not None and v.max_discharge_a <= 0:
                self.avoided.append("skip.same")
            else:
                ch.append(PlannedChange("chg.hold", e.get("max_prad_rozladowania"), _r(v.max_discharge_a), 0.0))
        elif st is BatteryState.EXPORT:
            pass                                  # sprzedaż włącza i kończy sprzedaz.py (plan liczy na nią tylko wtedy)
        return ch

    # ---- doradca: co ustawić ZAWCZASU (użytkownik sam zmienia ustawienia, np. przed snem) -----------------
    def ahead(self, now: datetime, plans: list, cap: float, horizon_h: float = 24.0):
        """Doradca: jakie ustawienia falownika wykonają plan na najbliższą dobę – do zmiany ZAWCZASU
        (describe() mówi tylko, co zmienić w tej chwili, a o 01:00 użytkownik śpi). Jedna spójna odpowiedź:

        - okno TOU musi obejmować każde ładowanie z sieci z planu,
        - okno TOU nie może obejmować drogich półgodzin, w których plan NIE ładuje (falownik ładowałby z sieci
          po drogiej cenie albo trzymał baterię zamiast zasilać dom),
        - gdy któreś nie gra → okno = całe tanie okno (w oknie TOU falownik nie rozładowuje baterii aż do końca
          okna, więc nigdy go nie skracamy wewnątrz taniego okna); prąd TOU 0 A → pełny prąd,
        - plan bez ładowania z sieci, a TOU by ładowało → prąd TOU 0 A.
        Zwraca (od kiedy obowiązuje – może być już teraz, [PlannedChange])."""
        v, e, cw = self.view, self.entities, self.cheap_window
        tou = v.window(cw)
        has_win = v.charge_start is not None and v.charge_end is not None and tou[0] != tou[1]
        day = [p for p in plans if p.slot.end > now and p.slot.start < now + timedelta(hours=horizon_h)]
        if not day:
            return None, []
        cheap_p = min(p.slot.import_p for p in day)
        in_tou = lambda p: has_win and in_window(p.slot.start.time(), *tou)   # noqa: E731
        charge = [p for p in day if p.state is BatteryState.CHARGE and p.slot.start > now]   # bieżącą półgodzinę zna describe()
        miss = [p for p in charge if not in_tou(p)]
        dear = [p for p in day if in_tou(p) and p.state is not BatteryState.CHARGE and p.slot.import_p > cheap_p + 0.5]
        out: list[PlannedChange] = []
        when: list[datetime] = []
        if charge:
            a = charge[0].slot.start
            j = next((k for k, p in enumerate(day) if p is charge[0]), 0)
            while j + 1 < len(day) and day[j + 1].state is BatteryState.CHARGE:
                j += 1
            b = day[j].slot.end
            inside = all(in_window(p.slot.start.time(), *cw) for p in charge)
            want = cw if inside else (a.time(), b.time())
            if (miss or dear) and _w(*tou) != _w(*want):
                out.append(PlannedChange("chg.window", e.get("ladowanie_start_godzina"), _w(v.charge_start, v.charge_end), _w(*want)))
                when += [p.slot.start for p in (miss[:1] + dear[:1])]
            # prąd 0 A = falownik w ogóle nie ładuje z sieci; za niski prąd zgłasza osobno karta „Dziś w nocy” (czy zdąży)
            if v.charge_a is not None and v.charge_a <= 0:
                out.append(PlannedChange("chg.tou_current", e.get("prad_ladowania_tou"), _r(v.charge_a),
                                         v.back_charge_a))
                when.append(a)
        elif (v.charge_a or 0) > 0:
            rest = day
            if cap and day[0].soc_start_kwh >= .99 * cap and in_tou(day[0]):
                # Pełna bateria w trwającym oknie i tak stoi: 0 A nic by nie dało, a zostałoby w falowniku na następną noc
                # (31.12.2026, 04:06). Liczy się dopiero następne okno; na zmianę przed nim jest czas do wieczora.
                rest = day[next((k for k, p in enumerate(day) if not in_tou(p)), len(day)):]
            first = next((p for p in rest if in_tou(p) and p.slot.start > now), None)
            if first is not None:                      # plan nie ładuje z sieci, a TOU by ładowało
                out.append(PlannedChange("chg.tou_zero", e.get("prad_ladowania_tou"), _r(v.charge_a), 0.0))
                when.append(first.slot.start)
        if not out:
            return None, []
        return min(when), out


def user_amps(writes: list[dict], baza: dict | None = None) -> dict:
    return sledz_prad(writes, baza)["user"]


def sledz_prad(writes: list[dict], baza: dict | None = None) -> dict:
    """Z dziennika zmian: prąd, jaki miał ustawiony UŻYTKOWNIK (rola → A). Wartości wpisane przez eManagera się nie
    liczą (starsze wersje wyliczały np. 61 A) – wtedy wracamy do maksimum falownika. baza: to samo z wpisów, które wypadły już
    z dziennika (store.prady), inaczej po 500 zmianach prąd użytkownika byłby zapomniany."""
    same = {"prad_tou": "prad_ladowania_tou", "max_rozl": "max_prad_rozladowania"}
    user: dict[str, float] = dict((baza or {}).get("user") or {})
    mine: dict[str, float] = dict((baza or {}).get("mine") or {})
    for w in writes or []:
        for r in w.get("zmiany") or []:
            role = same.get(r.get("rola"), r.get("rola"))
            if role not in same.values() or r.get("stan") not in ("wyslane", "potwierdzone", "niepotwierdzone", "zewnetrzna"):
                continue
            if w.get("dla_auta") and role == "prad_ladowania_tou":      # ładowanie zmniejszone bez licznika i przywrócone (bezpiecznik.py): prąd użytkownika się nie zmienił
                continue
            try:
                new, old = float(r.get("ustaw")), float(r.get("bylo") or 0)
            except (TypeError, ValueError):
                continue
            if new <= 0:
                if old > 0 and old != mine.get(role):
                    user[role] = old
            elif w.get("zrodlo") == "zewnetrzna" or w.get("reczne"):
                user[role] = new
                mine.pop(role, None)
            else:
                mine[role] = new
    return {"user": user, "mine": mine}


def _r(x):
    # zaokrąglenie do 0,5 A (krok rejestru prądu) – 62,5 A zostaje 62,5, a nie 62
    return None if x is None else round(float(x) * 2) / 2


def _w(a: time | None, b: time | None) -> str | None:
    if a is None or b is None:
        return None
    return f"{a.strftime('%H:%M')}–{b.strftime('%H:%M')}"
