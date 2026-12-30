"""Słońce, które pójdzie do sieci za grosze, bo bateria będzie pełna, a woda gorąca: kiedy i ile, żeby zdążyć je wykorzystać.

eManager nie włączy zmywarki ani pralki, więc o tym mówi: jedna karta na Teraz i najwyżej jedno powiadomienie dziennie.
  • policz  – z planu, z wyprzedzeniem (dziś, a wieczorem jutro),
  • na_zywo – z pomiarów, gdy słońce naprawdę idzie do sieci (prognoza bywa dużo za niska)."""
from __future__ import annotations

from datetime import datetime, timedelta

from ..model import BatteryState
from .flow import solar_surplus_w

MIN_KWH = 1.0                      # mniej nie wystarczy na jedno zmywanie
MIN_SLOT = 0.1
WIECZOR_H = 18                     # od tej godziny mówimy o jutrze
OKNO_MIN, WLACZ_W, WYLACZ_W = 10, 800, 300       # średnio tyle minut; próg pojawienia się i zniknięcia podpowiedzi
PELNA = 95


def policz(played: list, woda_kwh: float, auto_plany: list | dict | None, now: datetime) -> dict | None:
    """played – wybrany plan. woda_kwh – ile z tego weźmie grzałka (0, gdy jej nie ma). auto_plany – plany wszystkich aut."""
    dzien = now.date() + timedelta(days=1 if now.hour >= WIECZOR_H else 0)
    auto: dict = {}
    for a in [auto_plany] if isinstance(auto_plany, dict) else auto_plany or []:
        for g in (a or {}).get("godziny") or []:
            if g.get("skad") != "siec":
                auto[g["od"]] = auto.get(g["od"], 0.0) + (g.get("kwh") or 0.0)
    left, rows = woda_kwh, []
    for p in played:
        if p.slot.start.date() != dzien or p.state is BatteryState.EXPORT:       # sprzedaż z baterii to nie strata
            continue
        x = min(p.export_kwh, max(0.0, p.slot.pv_kwh - p.slot.load_kwh)) - auto.get(p.slot.start.strftime("%Y-%m-%dT%H:%M"), 0.0)
        w = min(left, max(0.0, x), 1.5)
        left -= w
        if x - w >= MIN_SLOT:
            rows.append((p.slot, x - w))
    kwh = sum(x for _, x in rows)
    if kwh < MIN_KWH:
        return None
    return {"od": rows[0][0].start.strftime("%Y-%m-%dT%H:%M"), "do": rows[-1][0].end.strftime("%Y-%m-%dT%H:%M"), "kwh": round(kwh, 1), "jutro": dzien != now.date()}


def na_zywo(store, flow: dict | None, soc: float | None, sprzedaz: bool, now: datetime) -> dict | None:
    """Co minutę. Zwraca {"w": …} dopóki słońce idzie do sieci przy pełnej baterii."""
    m = getattr(store, "_nadmiar_live", None)
    if m is None:
        m = store._nadmiar_live = {"p": [], "on": False}
    w = solar_surplus_w(flow)
    m["p"] = [r for r in m["p"] if (now - r[0]).total_seconds() < OKNO_MIN * 60]
    if w is None or sprzedaz or soc is None or soc < PELNA:
        m.update(p=[], on=False)
        return None
    m["p"].append((now, w))
    avg = sum(x for _, x in m["p"]) / len(m["p"])
    if not m["on"]:
        m["on"] = len(m["p"]) >= OKNO_MIN * .8 and avg >= WLACZ_W and w >= WYLACZ_W
    elif avg < WYLACZ_W:
        m["on"] = False
    return {"w": round(avg, -2)} if m["on"] else None


def tekst(zywo: dict | None, plan: dict | None, now: datetime, pl: bool) -> str | None:
    """Treść karty i powiadomienia: najpierw to, co dzieje się teraz, potem zapowiedź z planu."""
    if zywo:
        kw = f"{zywo['w'] / 1000:.1f}"
        return (f"Bateria jest pełna i około {kw.replace('.', ',')} kW słońca idzie teraz do sieci. To dobra chwila na zmywarkę, pralkę albo suszarkę." if pl else
                f"The battery is full and about {kw} kW of sun is going to the grid now. A good moment for the dishwasher, washing machine or dryer.")
    if not plan or datetime.fromisoformat(plan["do"]) <= now:
        return None
    od, do, kwh = plan["od"][11:], plan["do"][11:], f"{plan['kwh']:.1f}"
    jutro = datetime.fromisoformat(plan["od"]).date() > now.date()
    return ((f"{'Jutro' if jutro else 'Dziś'} około {kwh.replace('.', ',')} kWh słońca może pójść do sieci, mniej więcej między {od} a {do}. "
             "Zmywarkę, pralkę albo suszarkę najlepiej włączyć w tych godzinach.") if pl else
            (f"{'Tomorrow' if jutro else 'Today'} about {kwh} kWh of sun may go to the grid, roughly between {od} and {do}. "
             "That is the best time for the dishwasher, washing machine or dryer."))
