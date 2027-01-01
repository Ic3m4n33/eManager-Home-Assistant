"""Treść trzech dłuższych powiadomień: wieczornego, porannego i poniedziałkowego.

Tytuł niesie najważniejszą wiadomość (zwinięte powiadomienie pokazuje niewiele więcej), szczegóły są w osobnych liniach.
Brakujący odczyt albo prognoza: linia mówi, czego nie ma; nigdy nie pokazujemy zera ani zgadniętej liczby."""
from __future__ import annotations

from datetime import datetime, timedelta

DNI = (("poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"),
       ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"))
STARY_PLAN = timedelta(hours=2)          # starszy plan: wiadomość mówi, z której jest godziny
TOLERANCJA = 5                           # o tyle punktów % bateria może się różnić od planu, zanim to powiemy
ZMIANA_PLANU = timedelta(hours=1)        # tyle po starcie okna plan może się jeszcze poprawić (np. nowa prognoza o 00:30)


def _t(x) -> datetime | None:
    return datetime.fromisoformat(x) if x else None


def _stary(snap: dict, now: datetime, pl: bool) -> list[str]:
    c = _t(snap.get("czas"))
    if c is None or now.replace(tzinfo=None) - c <= STARY_PLAN:
        return []
    h = c.strftime("%H:%M" if c.date() == now.date() else "%d.%m %H:%M" if pl else "%d/%m %H:%M")
    return [f"Uwaga: to plan z {h}. Nowszego nie udało się policzyć." if pl else f"Note: this plan is from {h}. A newer one couldn't be worked out."]


def _bez_prognozy(snap: dict) -> bool:
    return "w.no_solar_data" in (snap.get("ostrzezenia_klucze") or [])


def wieczor(snap: dict, now: datetime, pl: bool, money) -> tuple[str, list[str]] | None:
    """(tytuł, linie) o nadchodzącej nocy. None: plan dotyczy okna, które już minęło."""
    n = snap["noc"]
    od, do = _t(n.get("od")), _t(n.get("do"))
    if do is not None and do <= now.replace(tzinfo=None):
        return None
    cel, start, L = n["cel_proc"], n.get("start_proc"), []
    title = {"full": ("ładowanie do pełna", "charge to full"), "partial": (f"ładowanie do {cel}%", f"charge to {cel}%"),
             "none": ("bez ładowania z sieci", "no grid charging")}[n["rodzaj"]][0 if pl else 1]
    if od and do and start is not None:
        a, b, kwh = f"{od:%H:%M}", f"{do:%H:%M}", n.get("z_sieci_kwh")
        if n["rodzaj"] == "none":
            L.append(f"Bateria: ok. {start}% o {a} i ok. {cel}% o {b}." if pl else f"Battery: about {start}% at {a} and about {cel}% at {b}.")
        else:
            grid = "" if kwh is None else f", z sieci ok. {kwh:.1f} kWh" if pl else f", about {kwh:.1f} kWh from the grid"
            L.append(f"Bateria: z {start}% do {cel}% w tanich godzinach {a}–{b}{grid}." if pl else
                     f"Battery: from {start}% to {cel}% in the cheap hours {a}–{b}{grid}.")
    if _bez_prognozy(snap):
        L.append("Słońce jutro: brak prognozy, więc plan liczy te godziny bez słońca." if pl else
                 "Sun tomorrow: no forecast, so the plan counts those hours without sun.")
    else:
        z, p = n.get("pv_zakres"), n.get("slonce_proc")
        rng = "" if not z else f" (od {z[0]:.1f} do {z[1]:.1f})" if pl else f" ({z[0]:.1f} to {z[1]:.1f})"
        bat = "" if not p else f", doładuje baterię o ok. {p}%" if pl else f", adds about {p}% to the battery"
        L.append((f"Słońce jutro: ok. {n['pv_jutro_kwh']:.1f} kWh" if pl else f"Sun tomorrow: about {n['pv_jutro_kwh']:.1f} kWh") + rng + bat + ".")
    L.append(f"Zużycie jutro: ok. {n['zuzycie_jutro_kwh']:.1f} kWh." if pl else f"Use tomorrow: about {n['zuzycie_jutro_kwh']:.1f} kWh.")
    c = snap.get("koszt_dzis")
    if c:
        cz = [(("dziś ok. ", "today about "), c.get("koniec_dnia_p")), (("jutro ok. ", "tomorrow about "), c.get("jutro_p"))]
        cz = [w[0 if pl else 1] + money(v) for w, v in cz if v is not None]
        if cz:
            L.append(("Koszt: " if pl else "Cost: ") + ", ".join(cz) + ".")
    else:
        L.append("Koszt: za mało dzisiejszych pomiarów, żeby go podać." if pl else "Cost: too few readings today to give one.")
    return ("Dziś w nocy: " if pl else "Tonight: ") + title, L + _stary(snap, now, pl)


def plan_nocy(snap: dict | None, zapisany: dict | None, now: datetime) -> dict | None:
    """Plan nocy do porannego porównania, zapisywany na dysku. None: nic nowego do zapisania.
    Po starcie okna przez godzinę przyjmujemy poprawki; potem już nie, bo przy nieudanym ładowaniu cel planu sam by malał."""
    n, now = (snap or {}).get("noc") or {}, now.replace(tzinfo=None)
    od, do = _t(n.get("od")), _t(n.get("do"))
    if od is None or do is None or n.get("cel_proc") is None or do <= now:
        return None
    if now < od <= now + timedelta(hours=10):
        nowy = {"od": n["od"], "do": n["do"], "cel": n["cel_proc"]}
    elif od <= now and zapisany and zapisany.get("do") == n["do"] and now < _t(zapisany["od"]) + ZMIANA_PLANU:
        nowy = {**zapisany, "cel": n["cel_proc"]}
    else:
        return None
    return nowy if nowy != zapisany else None


def rano(snap: dict, zapisany: dict | None, now: datetime, pl: bool, money) -> tuple[bool, str, list[str]]:
    """(czy ostrzeżenie, tytuł, linie) po końcu taniego okna."""
    lad = snap["ladowanie"]
    noc, typ, forced = lad["noc"], lad.get("typowa_moc_kw"), lad.get("wymuszone") or []
    start, end, kw, full, pk, pko = (noc.get(k) for k in ("start_proc", "koniec_proc", "moc_kw", "pelna_o", "szczyt_proc", "szczyt_o"))
    cap = (snap.get("ustawienia") or {}).get("bateria_kwh")
    top = max(end, pk or 0)
    kwh = max(0.0, top - start) / 100 * cap if start is not None and cap else None
    ten = zapisany and zapisany["do"][:10] == noc["data"] and zapisany["do"][11:16] == noc.get("koniec_o")      # plan tego samego okna
    cel = zapisany["cel"] if ten else None
    malo = cel is not None and end < cel - TOLERANCJA
    # jedna krótka półgodzina ładowania nie mówi nic o mocy, więc wolne ładowanie zgłaszamy od godziny pracy
    wolno = kw is not None and typ is not None and kw < 0.8 * typ and (kwh is None or kwh >= typ)
    if malo:
        title = f"Bateria {end:.0f}% zamiast {cel:.0f}% z planu" if pl else f"Battery {end:.0f}% instead of the planned {cel:.0f}%"
    elif forced:
        title = f"Bateria {end:.0f}%, było ładowanie poza tanim oknem" if pl else f"Battery {end:.0f}%, charged outside the cheap window"
    elif wolno:
        title = f"Bateria {end:.0f}%, ładowanie wolniejsze niż zwykle" if pl else f"Battery {end:.0f}%, charging slower than usual"
    elif cel is not None and end <= cel + TOLERANCJA:
        title = f"Noc zgodnie z planem: bateria {end:.0f}%" if pl else f"Night went to plan: battery {end:.0f}%"
    else:
        title = f"Bateria rano: {end:.0f}%" if pl else f"Battery this morning: {end:.0f}%"
    L = []
    if start is not None and top - start < 1:
        L.append(f"Bez ładowania w nocy: bateria z {start:.0f}% do {end:.0f}%." if pl else f"No charging at night: battery from {start:.0f}% to {end:.0f}%.")
    else:
        if start is None:
            t = "Ładowanie: brak odczytu baterii z początku nocy" if pl else "Charging: no battery reading from the start of the night"
        else:
            t = f"Ładowanie: z {start:.0f}% do {top:.0f}%" if pl else f"Charging: from {start:.0f}% to {top:.0f}%"
            if kwh:
                t += f", z sieci ok. {kwh:.1f} kWh" if pl else f", about {kwh:.1f} kWh from the grid"
        if kw:
            t += f", moc do {kw:.1f} kW" if pl else f", up to {kw:.1f} kW"
            if wolno:
                t += f" (zwykle {typ:.1f} kW)" if pl else f" (usually {typ:.1f} kW)"
        L.append(t + ".")
        if full:
            L.append(f"Bateria pełna o {full}." if pl else f"Battery full at {full}.")
        elif pk is not None and pk > end + 1:                    # okno skończone wcześniej: po szczycie bateria już oddawała
            L.append(f"Najwyżej {pk:.0f}% o {pko}, potem {end:.0f}% na koniec taniego okna." if pl else
                     f"At most {pk:.0f}% at {pko}, then {end:.0f}% at the end of the cheap window.")
    if forced:
        f, c = sum(x["kwh"] for x in forced), sum(x["koszt_p"] for x in forced)
        L.append(f"Ładowanie poza tanim oknem: {f:.1f} kWh, ok. {money(c)}." if pl else f"Charging outside the cheap window: {f:.1f} kWh, about {money(c)}.")
    # dzisiejszy dzień: zmierzone do teraz + plan na resztę; bez pomiarów z nocy tylko reszta dnia, i tak to nazywamy
    dzis = now.strftime("%Y-%m-%d")
    rest = [p for p in snap.get("plan") or [] if p["t"][:10] == dzis]
    juz = next((d for d in snap.get("dni") or [] if d.get("dzis")), None)
    kiedy = ("dziś" if juz else "do końca dnia") if pl else ("today" if juz else "for the rest of the day")
    if rest:
        pv, zu = (sum(p[k] for p in rest) + ((juz or {}).get(k + "_kwh") or 0) for k in ("pv", "zu"))
        if _bez_prognozy(snap):
            L.append("Słońce dziś: brak prognozy." if pl else "Sun today: no forecast.")
        else:
            L.append(f"Słońce {kiedy}: ok. {pv:.1f} kWh." if pl else f"Sun {kiedy}: about {pv:.1f} kWh.")
        L.append(f"Zużycie {kiedy}: ok. {zu:.1f} kWh." if pl else f"Use {kiedy}: about {zu:.1f} kWh.")
    c = (snap.get("koszt_dzis") or {}).get("koniec_dnia_p")
    L.append((f"Koszt dziś: ok. {money(c)} na koniec dnia." if pl else f"Cost today: about {money(c)} by the end of the day.") if c is not None else
             "Koszt dziś: za mało pomiarów, żeby go podać." if pl else "Cost today: too few readings to give one.")
    return bool(malo or forced or wolno), title, L + _stary(snap, now, pl)


def tydzien(days: list[dict], pl: bool, money) -> tuple[str, list[str]]:
    """(tytuł, linie) z ostatnich 7 pełnych dni; przy brakach mówi, z ilu dni są dane."""
    cost, n = sum(d["koszt_p"] for d in days), len(days)
    L = [f"Średnio {money(cost / n)} dziennie." if pl else f"About {money(cost / n)} a day."]
    if n >= 3:
        lo, hi = min(days, key=lambda d: d["koszt_p"]), max(days, key=lambda d: d["koszt_p"])
        nazwa = lambda d: DNI[0 if pl else 1][datetime.fromisoformat(d["data"]).weekday()]      # noqa: E731
        L[0] += (f" Najtaniej {nazwa(lo)} {money(lo['koszt_p'])}, najdrożej {nazwa(hi)} {money(hi['koszt_p'])}." if pl else
                 f" Cheapest {nazwa(lo)} {money(lo['koszt_p'])}, dearest {nazwa(hi)} {money(hi['koszt_p'])}.")
    s = lambda k: sum(d.get(k) or 0 for d in days)      # noqa: E731
    L.append(f"Słońce: {s('pv_kwh'):.1f} kWh. Zużycie domu: {s('zu_kwh'):.1f} kWh." if pl else f"Sun: {s('pv_kwh'):.1f} kWh. Home use: {s('zu_kwh'):.1f} kWh.")
    L.append(f"Z sieci: {s('import_kwh'):.1f} kWh. Do sieci: {s('eksport_kwh'):.1f} kWh." if pl else
             f"From the grid: {s('import_kwh'):.1f} kWh. To the grid: {s('eksport_kwh'):.1f} kWh.")
    selfs = [d["samowystarczalnosc"] for d in days if d.get("samowystarczalnosc") is not None]
    if selfs:
        L.append(("Samowystarczalność: " if pl else "Self-sufficiency: ") + f"{sum(selfs) / len(selfs):.0f}%.")
    if n < 7:
        L.append(f"Pomiary są tylko z {n} z 7 dni." if pl else f"Readings cover only {n} of the 7 days.")
    return (f"Ostatnie 7 dni: {money(cost)} za prąd" if pl else f"Last 7 days: {money(cost)} for electricity"), L
