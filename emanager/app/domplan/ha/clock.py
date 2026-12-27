"""Zegar falownika: czy chodzi równo z Home Assistant?

Falownik włącza tanie ładowanie według WŁASNEGO zegara. Gdy ten się spieszy o kilka minut, bateria co noc ładuje się
chwilę po drogiej cenie (a eManager zgłaszał co noc „ładowanie poza planem”). Zamiast alarmu co noc – jeden jasny komunikat.
  • z czujnikiem zegara (godzina + minuta albo pełny czas) różnicę mierzymy wprost,
  • bez czujnika – wnioskujemy: 3 noce z rzędu ładowanie zaczyna się przed oknem ładowania.
eManager zegara NIE przestawia – tylko mówi, co zrobić (i wskazuje przycisk, jeśli integracja go ma)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from .data import _num

LIMIT_MIN = 2.0          # od tej różnicy warto coś zrobić
NEAR_MIN = 20            # ładowanie tyle minut przed oknem = okno według zegara falownika, a nie awaria
NIGHTS = 3
REMIND_DAYS = 14
MAX_AGE_MIN = 3          # zegar, który tyle nie „tyknął”, nie jest aktualny


def _b(pl, en):
    return {"pl": pl, "en": en}


def _dt(s):
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else None
    except ValueError:
        return None


def _wrap(m: float) -> float:
    """Różnica na tarczy zegara: −720…720 minut."""
    return (m + 720) % 1440 - 720


def offset(states: dict, inv: dict, now: datetime) -> float | None:
    """O ile minut zegar falownika się spieszy (+) / spóźnia (−). None = nie wiadomo. now – czas lokalny ze strefą."""
    def st(role):
        s = states.get(inv.get(role) or "")
        return s if s and s.get("state") not in (None, "unknown", "unavailable", "") else None

    full, hh, mm = st("zegar"), st("zegar_godzina"), st("zegar_minuta")
    if hh and mm:
        h, m = _num(hh["state"]), _num(mm["state"])
        if h is None or m is None:
            return None
        val, src = h * 60 + m, mm
        if not 0 <= val < 1440:
            return None
    elif full:
        d = _dt(full["state"])
        if d is not None:
            d = d.astimezone(now.tzinfo)
            val = d.hour * 60 + d.minute + d.second / 60
        else:
            m = re.search(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?(?!\d)", str(full["state"]))
            if not m:
                return None
            val = int(m[1]) * 60 + int(m[2]) + int(m[3] or 0) / 60
        src = full
    else:
        return None
    seen = _dt(src.get("last_updated") or src.get("last_changed"))
    if seen is None or now - seen > timedelta(minutes=MAX_AGE_MIN):
        return None                                      # zegar stoi (brak łączności) – nie oceniamy
    seen = seen.astimezone(now.tzinfo)
    return round(_wrap(val - (seen.hour * 60 + seen.minute + seen.second / 60)), 1)


def window(states: dict, inv: dict, cheap) -> tuple[int, int] | None:
    """Okno ładowania ustawione w falowniku (minuty doby), a gdy nieznane – tanie okno taryfy."""
    v = []
    for r in ("ladowanie_start_godzina", "ladowanie_start_minuta", "ladowanie_stop_godzina", "ladowanie_stop_minuta"):
        x = _num((states.get(inv.get(r) or "") or {}).get("state"))
        if x is None or not 0 <= x < (24 if r.endswith("godzina") else 60):
            break
        v.append(int(x))
    if len(v) == 4 and (v[0], v[1]) != (v[2], v[3]):
        return v[0] * 60 + v[1], v[2] * 60 + v[3]
    if cheap and cheap[0] != cheap[1]:
        return cheap[0].hour * 60 + cheap[0].minute, cheap[1].hour * 60 + cheap[1].minute
    return None


def explains(problem: str | None, now: datetime, win, off: float | None) -> bool:
    """Czy „ładowanie poza planem” to tylko okno ładowania według zegara falownika (a nie awaria)."""
    if problem != "a.grid_charge_unplanned" or not win:
        return False
    m = now.hour * 60 + now.minute + now.second / 60
    before, after = _wrap(win[0] - m), _wrap(m - win[1])
    if off is None:                                      # brak czujnika zegara: tuż przed oknem – notujemy zamiast alarmu
        return 0 < before <= NEAR_MIN
    return (off > 0 and 0 < before <= off + 2) or (off < 0 and 0 <= after <= -off + 2)


class Clock:
    """Stan zegara: ostatnie pomiary i noce z za wczesnym ładowaniem (store.clock → zegar.json)."""

    def __init__(self):
        self.last: list[float] = []

    def step(self, store, states: dict, inv: dict, now: datetime, problem: str | None, cheap) -> tuple[bool, dict | None]:
        """→ (czy ten problem tłumaczy zegar, stan do pokazania)."""
        o = offset(states, inv, now)
        if o is not None:
            self.last = (self.last + [o])[-5:]
        elif not ((inv.get("zegar_godzina") and inv.get("zegar_minuta")) or inv.get("zegar")):
            self.last = []
        off = sorted(self.last)[len(self.last) // 2] if len(self.last) >= 3 else None
        win = window(states, inv, cheap)
        mine = explains(problem, now, win, off)
        c = store.clock_copy()
        nights = dict(c.get("noce") or {})
        if off is None and win:
            m = now.hour * 60 + now.minute
            day = (now + timedelta(minutes=NEAR_MIN)).date().isoformat()      # noc należy do dnia, w którym otwiera się okno
            if mine:
                nights[day] = max(nights.get(day, 0), round(_wrap(win[0] - m)))
            elif 0 <= _wrap(m - win[0]) < 2 and day not in nights:
                nights[day] = 0                                               # okno się otwarło, nic nie ruszyło wcześniej
            nights = dict(sorted(nights.items())[-7:])
        view = state(off, nights)
        if nights != (c.get("noce") or {}) or view != c.get("stan"):
            store.clock_update(noce=nights, stan=view)
        return mine, view


def state(off: float | None, nights: dict) -> dict | None:
    if off is not None:
        return {"zrodlo": "zegar", "min": off, "zle": abs(off) >= LIMIT_MIN}
    v = [x for _, x in sorted(nights.items())][-NIGHTS:]
    if len(v) == NIGHTS and all(x >= LIMIT_MIN for x in v):
        return {"zrodlo": "noce", "min": float(sorted(v)[NIGHTS // 2]), "zle": True}
    return None


def set_button(states: dict) -> str | None:
    """Przycisk w HA, który ustawia zegar falownika (np. z ESPHome) – po nazwie albo stałym kluczu z rejestru."""
    from .drivers import _names
    for eid in sorted(states):
        if not eid.startswith("button."):
            continue
        t = " ".join(_names(eid)) + " " + str((states[eid].get("attributes") or {}).get("friendly_name", "")).lower()
        if any(w in t for w in ("zegar", "clock", "rtc", "uhrzeit", "sync_time", "set_time", "time_sync", "sync time", "set time")):
            return eid
    return None


def message(v: dict, states: dict) -> dict:
    """Jeden jasny komunikat: co, skutek i co zrobić."""
    m = abs(v["min"])
    n = f"{m:.0f}"
    if abs(m - 60) <= 4:
        return _with_fix(_b("Zegar falownika różni się o godzinę – pewnie nie przestawił się na czas letni lub zimowy.",
                            "The inverter's clock is an hour out – it probably missed the summer/winter time change."), states)
    if v["zrodlo"] == "noce":
        return _with_fix(_b(f"Od 3 nocy bateria zaczyna się ładować ok. {n} min przed tanią taryfą. Najpewniej spieszy się zegar falownika.",
                            f"For 3 nights the battery has started charging about {n} min before the cheap rate. "
                            "The inverter's clock is most likely fast."), states)
    if v["min"] > 0:
        return _with_fix(_b(f"Zegar falownika spieszy się o {n} min, więc bateria co noc zaczyna ładowanie za wcześnie, po drogiej cenie.",
                            f"The inverter's clock is {n} min fast, so every night the battery starts charging too early, at the expensive rate."), states)
    return _with_fix(_b(f"Zegar falownika spóźnia się o {n} min, więc ładowanie co noc trwa jeszcze po końcu taniej taryfy.",
                        f"The inverter's clock is {n} min slow, so every night charging runs on after the cheap rate ends."), states)


def _with_fix(t: dict, states: dict) -> dict:
    b = set_button(states)
    if b:
        nm = (states[b].get("attributes") or {}).get("friendly_name") or b
        return _b(f"{t['pl']} Naciśnij w Home Assistant przycisk „{nm}”.", f"{t['en']} Press “{nm}” in Home Assistant.")
    return _b(f"{t['pl']} Ustaw godzinę w aplikacji albo na ekranie falownika.",
              f"{t['en']} Set the time in the inverter's app or on its screen.")


def notify_due(store, v: dict | None, now: datetime) -> bool:
    """Czy wysłać komunikat: raz, potem najwyżej co 14 dni; po naprawie licznik się zeruje."""
    c = store.clock_copy()
    if not v or not v.get("zle"):
        if v and c.get("zgloszone"):
            store.clock_update(zgloszone=None)
        return False
    last = c.get("zgloszone")
    if last and (now.date() - datetime.fromisoformat(last).date()).days < REMIND_DAYS:
        return False
    store.clock_update(zgloszone=now.date().isoformat())
    return True
