"""Brak odczytu mocy paneli w dzień: użytkownik ma się o tym dowiedzieć, a nie widzieć 0 W, jakby nie było słońca.

Bezpiecznie jest od razu: decyzje liczą brak odczytu jako 0 W, więc auto, Eddi i podpowiedzi nie ruszają na słońcu, którego nie widać.
Wiadomość idzie po 15 minutach, najwyżej raz dziennie, i tylko gdy słońce jest już wyraźnie nad horyzontem: wiele falowników zasypia
na noc. Gdy milczy cały falownik, wystarczy wiadomość o głównym liczniku (bezpiecznik.py)."""
from __future__ import annotations

from datetime import datetime

BRAK_S, WROC_S = 900, 300


def _b(pl: str, en: str) -> dict:
    return {"pl": pl, "en": en}


def tekst(od: str) -> dict:
    return _b(f"Panele nie podają odczytu mocy od {od}, więc nie widać, ile daje słońce. Dopóki odczyt nie wróci, eManager nie włącza niczego na nadwyżce słońca. Sprawdź falownik i jego połączenie z Home Assistant.",
              f"There has been no reading of the panels' power since {od}, so I can't see how much the sun is giving. Until it is back, eManager won't switch anything on from surplus sun. Check the inverter and its connection to Home Assistant.")


def krok(store, cfg, flow: dict, now: datetime, notice=None) -> None:
    """Co minutę, po bezpiecznik.krok (on ustala store.licznik)."""
    m = getattr(store, "_panele_pam", None)
    if m is None:
        m = store._panele_pam = {"od": None, "dobrze": None, "powiedziane": False}
    if not cfg.entities.pv_power:
        return
    if flow.get("pv_znane", True):
        if m["od"] is None:
            return
        m["dobrze"] = m["dobrze"] or now
        if m["powiedziane"] and (now - m["dobrze"]).total_seconds() < WROC_S:
            return                                            # odczyt miga: jeszcze nie ogłaszamy powrotu
        if m["powiedziane"] and notice:
            notice("auto_panele:" + now.strftime("%Y-%m-%dT%H:%M"), f"Panele znów podają odczyt mocy (od {m['dobrze']:%H:%M}).", f"The panels' power is being read again (since {m['dobrze']:%H:%M}).")
        m.update(od=None, dobrze=None, powiedziane=False)
        store.panele = None
        return
    m["dobrze"] = None
    dzien = not flow.get("ciemno") and (flow.get("slonce_znane") or 10 <= now.hour < 15)      # bez encji sun.sun: tylko środek dnia
    if not dzien:
        if not m["powiedziane"]:
            m["od"] = None                                    # noc: przerwę liczymy od rana
        store.panele = None
        return
    m["od"] = m["od"] or now
    if (now - m["od"]).total_seconds() < BRAK_S:
        return
    store.panele = {"od": m["od"].strftime("%H:%M")}
    if m["powiedziane"] or getattr(store, "licznik", None):
        return
    dzis = now.strftime("%Y-%m-%d")
    if store.notify_sent.get("panele") == dzis:
        return
    m["powiedziane"] = True
    store.mark_sent("panele", dzis)
    if notice:
        t = tekst(store.panele["od"])
        notice("auto_panele:" + now.strftime("%Y-%m-%dT%H:%M"), t["pl"], t["en"])
