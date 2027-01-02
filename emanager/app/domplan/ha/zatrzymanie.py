"""Alarm „bateria ładuje się z sieci poza planem” czeka na to samo potwierdzenie co polecenie „stop”.

Plan zmienia się co pół godziny od razu, a 0 A idzie do falownika dopiero po dwóch zgodnych przeliczeniach (apply.anti_flap).
2.01.2027 o 02:00 alarm wyprzedził przez to „stop” o 3 minuty. W trybie Sterowanie czeka więc, aż eManager skończy ładowanie,
najwyżej LIMIT_MIN minut. Gdy falownik odmówi albo ładuje mimo zapisu, alarm przychodzi z prawdziwą godziną początku."""
from __future__ import annotations

from datetime import datetime, timedelta

KLUCZ = "a.grid_charge_unplanned"
LIMIT_MIN = 20           # tyle najdłużej alarm czeka
STANIE_MIN = 5           # tyle po zapisie bateria ma na zatrzymanie (odczyty przychodzą z opóźnieniem)
STOP = ("chg.tou_zero", "chg.window")


def trwa(store, snap: dict | None, now: datetime) -> bool:
    """Czy eManager właśnie kończy ładowanie: czeka na przeliczenie, na drugie zgodne przeliczenie albo na odczyt kontrolny?"""
    from . import apply as AP
    from . import pilnuj as PI
    c, snap, t = store.control_copy(), snap or {}, now.replace(tzinfo=None)
    if c.get("tryb") != "sterowanie" or not (c.get("urzadzenia") or {}).get("falownik") or PI.blocked(store, now) & {"okno", "prad_tou"}:
        return False
    last = next((w for w in reversed(store.writes_copy()) if w.get("zrodlo") == "auto" and w.get("urzadzenie") not in AP.OTHER_DEVICES), None)
    kiedy = AP._when(last.get("czas")) if last else None
    if kiedy and timedelta(0) <= t - kiedy < timedelta(minutes=LIMIT_MIN):
        if last.get("wynik") in ("blad", "niepotwierdzone"):
            return False                                  # falownik odmówił: alarm od razu
        if t - kiedy < timedelta(minutes=STANIE_MIN):
            return True
    return stary(snap, now) or any(x.get("klucz") in STOP for x in snap.get("zmiany") or [])


def stary(snap: dict | None, now: datetime) -> bool:
    """Od początku tej półgodziny plan jeszcze się nie przeliczył."""
    return str((snap or {}).get("czas") or "") < now.strftime("%Y-%m-%dT%H:") + ("00" if now.minute < 30 else "30")


class Zatrzymanie:
    """Pamięć strażnika: od kiedy bateria ładuje się poza planem i o które przeliczenie już poprosił."""

    def __init__(self):
        self.od, self.obudzone = None, None

    def step(self, store, snap, f: dict, now: datetime, problem: str | None) -> tuple[str | None, object]:
        """→ (problem dla alarmu, przeliczenie, o które trzeba poprosić, albo None)."""
        if problem != KLUCZ:
            if problem or not (f.get("przyblizone") or f.get("bateria_znana") is False):      # chwilowy brak odczytu nie zeruje czasu
                self.od = self.obudzone = None
            return problem, None
        self.od = self.od or now
        if now - self.od >= timedelta(minutes=LIMIT_MIN) or not trwa(store, snap, now):
            return problem, None
        # Bez tego przy rzadkim przeliczaniu „stop” czekałby na następne przeliczenie nawet kilka godzin.
        from .apply import STABLE_MIN_MIN
        chce, k = getattr(store, "_chce", None), None
        if stary(snap, now):
            k = "plan"
        elif chce and now.replace(tzinfo=None) - chce[1].replace(tzinfo=None) >= timedelta(minutes=STABLE_MIN_MIN):
            k = chce[1]
        return None, k if k != self.obudzone and now - self.od >= timedelta(minutes=2) else None


# ---- po nocy bez ładowania: zwykły prąd wraca do falownika od razu po taniej taryfie -----------------------------------
# Falownik pamięta nastawę. Gdyby 0 A czekało na następny plan, a w tym czasie padło połączenie, bateria nie naładowałaby się w nocy.
ALARM_MIN = 15           # po tylu minutach bez skutku idzie powiadomienie
PONOW_MIN = 5            # odstęp po nieudanym zapisie: 5, 10, 20, 40, potem co 60 minut


def nasze_zero(store, cfg, now: datetime) -> bool:
    """Czy 0 A w falowniku wpisał eManager na noc, która już się skończyła? Zero wpisane ręcznie albo już na następną noc zostaje."""
    from .apply import TOU_ROLE, _when
    t, (od, do) = now.replace(tzinfo=None), cfg.cheap_window
    koniec = t.replace(hour=do.hour, minute=do.minute, second=0, microsecond=0)
    koniec -= timedelta(days=koniec > t)
    if od == do or t < koniec + timedelta(minutes=1):
        return False
    for w in reversed(store.writes_copy()):
        for r in w.get("zmiany") or []:
            if r.get("rola") in (TOU_ROLE, "prad_tou") and r.get("stan") in ("wyslane", "potwierdzone", "niepotwierdzone", "zewnetrzna"):
                try:
                    zero = float(r.get("ustaw")) <= 0
                except (TypeError, ValueError):
                    return False
                if w.get("powrot") and r.get("stan") != "potwierdzone":
                    continue                              # nasz powrót w trakcie albo nieudany: w falowniku dalej może być zero z nocy
                kiedy = _when(w.get("czas"))
                return bool(zero and w.get("zrodlo") in ("auto", "przycisk") and not w.get("reczne") and kiedy and kiedy < koniec)
    return False


def wolno(store, cfg, now: datetime) -> bool:
    """Czy eManager sam przywraca prąd w tym falowniku: Sterowanie, Solis albo SolaX, bez ustawienia zatrzymanego przez użytkownika."""
    from . import pilnuj as PI
    from .apply import TOU_ROLE
    from .drivers import can_write, controller
    brand, c = getattr(cfg, "inverter_brand", None), store.control_copy()
    return bool(c.get("tryb") == "sterowanie" and (c.get("urzadzenia") or {}).get("falownik") and can_write(brand) and controller(brand) is None
                and (cfg.entities.inverter or {}).get(TOU_ROLE) and "prad_tou" not in PI.blocked(store, now))


def kiedy_wroci(store, cfg, now: datetime, klucze: list[str], termin: datetime) -> datetime | None:
    """Karta „Zmiana jest już zaplanowana”: o której wróci prąd po 0 A wpisanym przez eManagera. None = godzina z planu, jak dotąd."""
    if klucze != ["chg.tou_current"] or not wolno(store, cfg, now) or store.ev_copy().get("ogranicz"):
        return None
    do = cfg.cheap_window[1]
    koniec = now.replace(hour=do.hour, minute=do.minute, second=0, microsecond=0) + timedelta(minutes=1)
    if koniec <= now and not nasze_zero(store, cfg, now):
        koniec += timedelta(days=1)                       # 0 A jest już na następną noc
    return koniec if koniec < termin and nasze_zero(store, cfg, koniec) else None


def oddaj_prad(client, store, cfg, states: dict, now: datetime, notice, verify: bool = True) -> dict | None:
    """Co minutę w trybie Sterowanie. → wpis zapisu albo None. Nie czeka na plan, drugie przeliczenie ani na to, czy następna noc ładuje."""
    from . import apply as AP
    from .adapter import ReadOnlyHAAdapter, in_window, user_amps
    inv = dict(cfg.entities.inverter or {})
    if not wolno(store, cfg, now) or not nasze_zero(store, cfg, now):
        store._prad_od = None
        return None
    v = ReadOnlyHAAdapter(inv, cfg.cheap_window, user_amps=user_amps(store.writes_copy())).read(states)
    if v.charge_a is not None and v.charge_a > 0 or in_window(now.time(), *cfg.cheap_window):
        store._prad_od = None
        return None
    od = store._prad_od = getattr(store, "_prad_od", None) or now
    if now - od >= timedelta(minutes=ALARM_MIN):
        a, h = f"{v.back_charge_a:g}", f"{cfg.cheap_window[0]:%H:%M}"
        notice(f"prad_powrot:{now:%Y-%m-%d}",
               f"Nie mogę przywrócić prądu ładowania baterii: w falowniku zostało 0 A. Próbuję dalej. Jeśli to się nie uda do {h}, bateria nie naładuje się w nocy. Ustaw wtedy prąd ładowania {a.replace('.', ',')} A w falowniku.",
               f"I can't restore the battery's charge current: the inverter still has 0 A. I keep trying. If it doesn't work by {h}, the battery won't charge tonight. In that case set the charge current to {a} A on the inverter.")
    if v.charge_a is None:
        return None                                       # brak odczytu z falownika: sprawdzimy za minutę
    proby = [w for w in store.writes_copy() if w.get("powrot") and (AP._when(w.get("czas")) or datetime.min) >= od.replace(tzinfo=None)]
    if any(r.get("stan") == "wyslane" for w in proby[-1:] for r in w.get("zmiany") or []):
        return None
    if proby and now.replace(tzinfo=None) - AP._when(proby[-1]["czas"]) < timedelta(minutes=min(60, PONOW_MIN * 2 ** (len(proby) - 1))):
        return None

    def gotowe(e):
        if e.get("wynik") in ("ok", "juz"):               # niepowodzenie zgłosi powyższe powiadomienie, raz, a nie przy każdej próbie
            notice("auto:" + e["id"], f"eManager zmienił: {e['opis']['pl']} – potwierdzone.", f"eManager changed: {e['opis']['en']} – confirmed.")
    from ..i18n import t as tx
    ch = [{"klucz": "chg.tou_current", "co": {lg: tx("chg.tou_current", lg) for lg in ("pl", "en")}, "teraz": v.charge_a, "powinno": v.back_charge_a}]
    e = AP.apply(client, store, inv, {"czas": "powrot"}, "powrot", now=now.replace(tzinfo=None), verify=verify, source="auto", changes=ch, on_done=gotowe)
    store.update_write(e["id"], lambda w: w.update(powrot=True))
    return e
