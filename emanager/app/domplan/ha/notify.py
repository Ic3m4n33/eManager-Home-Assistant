"""Powiadomienia na telefon (aplikacja Home Assistant) – krótkie, tylko gdy coś warto wiedzieć.

Rodzaje (każdy włączany osobno w zakładce Urządzenia → Powiadomienia):
  • alarm      – strażnik baterii wykrył, że bateria robi coś innego niż plan (raz na alarm)
  • noc        – wieczorem (domyślnie 21:00): co eManager radzi na noc i ile słońca jutro
  • olej       – olej poniżej progu (raz dziennie, po 9:00)
  • tydzien    – w poniedziałek o 8:00: koszt i samowystarczalność z ostatnich 7 dni
  • bledy      – eManager nie może policzyć planu (raz dziennie)
  • obwody     – obwód domu: lodówka stanęła, coś bierze wyraźnie więcej niż zwykle albo zostało włączone (raz na zdarzenie)
  • rano       – po końcu taniego okna: czy bateria się naładowała, z jaką mocą, i czy były ładowania wymuszone
Każde powiadomienie ma klucz „wysłane” (np. data), więc nie powtarza się po restarcie.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

DEFAULTS = {"uslugi": [], "rano": True, "zmiany": True, "alarm": True, "noc": True, "noc_godz": "21:00", "olej": True, "olej_prog": 600,
            "tydzien": True, "obwody": True, "nadmiar": True, "bledy": True, "zamiary": True, "sesje": True, "burza": True, "jezyk": "", "zmiany_czest": "kazda"}

# Jak często o zmianach automatycznych (18 gru): każda od razu / zbiorczo co godzinę / raz dziennie (o godzinie
# wieczornej) / tylko ważniejsze („problemy” – nazwa z zapisanych ustawień).
CZEST = ("kazda", "godzina", "dzien", "problemy")
# Zwykłe zmiany: podlegają wyłącznikowi „zmiany” i wybranej częstotliwości.
ZWYKLE_KEYS = ("auto", "sprzedaz", "sprzedaz_koniec", "sprzedaz_test")
# Ważniejsze, ale nie awarie: ten sam wyłącznik, za to zawsze od razu.
WAZNE_KEYS = ("zewn", "auto_duzo", "auto_limit_dnia")
# KAŻDY inny klucz to awaria (także nowy, o którym ktoś zapomni tu napisać): idzie zawsze i od razu, żaden wyłącznik jej nie wycisza.
RAZ_DZIENNIE = ("auto_limit", "auto_limit_dnia", "auto_pauza", "auto_petla", "auto_duzo", "auto_oddanie", "ceny_brak")
DZWONEK = "notify.persistent_notification"      # powiadomienia w samym Home Assistant: awaria trafia tu, gdy nie doszła na żaden telefon


def awaria(key: str) -> bool:
    return key.partition(":")[0] not in ZWYKLE_KEYS + WAZNE_KEYS


def ten_sam(txt: str) -> str:
    """Treść bez liczb: dwie różne awarie jednego rodzaju tego samego dnia to dwie wiadomości, a ta sama z inną liczbą – jedna."""
    return re.sub(r"\d+", "", txt)[:80]


def dane(service: str) -> dict | None:
    """Awaria na telefonie: osobny kanał (własny dźwięk w Androidzie) i dostarczenie od razu, także do uśpionego telefonu."""
    if not service.startswith("notify.mobile_app_"):
        return None
    return {"channel": "eManager alarm", "importance": "high", "ttl": 0, "priority": "high", "push": {"interruption-level": "time-sensitive"}}


SUM_MAX = 8              # tyle zmian wypisujemy w podsumowaniu, reszta jako „+N”


def freq(settings: dict | None) -> str:
    f = ({**DEFAULTS, **(settings or {})}).get("zmiany_czest")
    return f if f in CZEST else "kazda"


def _summary(queue: list, pl: bool, daily: bool) -> str:
    lg = "pl" if pl else "en"
    items = [f"{str(x.get('czas', ''))[11:16]} {x.get(lg) or x.get('pl') or ''}".strip() for x in queue[:SUM_MAX]]
    more = len(queue) - len(items)
    head = (f"Zmiany eManager {'dziś' if daily else 'w ostatniej godzinie'} ({len(queue)}):" if pl
            else f"eManager changes {'today' if daily else 'in the last hour'} ({len(queue)}):")
    return head + "\n• " + "\n• ".join(items) + (f"\n… i {more} więcej" if pl and more > 0 else f"\n… and {more} more" if more > 0 else "")


def targets(settings: dict | None) -> list[str]:
    """Telefony (usługi notify.*), na które wysyłamy – lista; stare ustawienie „usluga” (jedna) też działa."""
    s = settings or {}
    out = [str(x) for x in (s.get("uslugi") or []) if x]
    if not out and s.get("usluga"):
        out = [str(s["usluga"])]
    return list(dict.fromkeys(x for x in out if x.startswith("notify.")))


def _money(p: float) -> str:
    from ..i18n import money
    return money(p)


def due(settings: dict, sent: dict, now: datetime, snap: dict | None, alarm: dict | None,
        error: dict | None, lang: str, zywo: dict | None = None) -> list[tuple[str, str, str, str]]:
    """→ [(klucz, tytuł, treść, znacznik)] – co wysłać teraz. Znacznik zapisujemy jako „wysłane”."""
    s = {**DEFAULTS, **(settings or {})}
    if not targets(settings):                              # bez telefonu zostają alarm i błąd planu: pokaże je Home Assistant
        s = {k: v if k in ("alarm", "bledy") or not isinstance(v, bool) else False for k, v in s.items()}
    pl = (s["jezyk"] or lang) == "pl"
    out = []
    today = now.strftime("%Y-%m-%d")

    if s["alarm"] and alarm and sent.get("alarm") != today + alarm["od"]:
        from ..i18n import t as tx
        w = alarm.get("bateria_w")
        out.append(("alarm", "⚠ eManager", tx(alarm["klucz"], "pl" if pl else "en")
                    + (f" – od {alarm['od']}" if pl else f" – since {alarm['od']}")
                    + (f" ({abs(w) / 1000:.1f} kW)" if w is not None else ""), today + alarm["od"]))

    hh, mm = (int(x) for x in str(s["noc_godz"]).split(":"))
    # zebrane zmiany automatyczne – podsumowanie co godzinę albo raz dziennie (o godzinie wieczornej)
    queue, f = list(sent.get("zmiany_kolejka") or []), freq(s)
    if s["zmiany"] and queue and f in ("godzina", "dzien"):
        try:
            oldest = datetime.strptime(str(queue[0].get("czas"))[:16], "%Y-%m-%dT%H:%M")
        except ValueError:
            oldest = now - timedelta(hours=2)
        go = (now - oldest >= timedelta(hours=1)) if f == "godzina" else \
            ((now.hour, now.minute) >= (hh, mm) and sent.get("zmiany_sum") != today)
        if go:
            out.append(("zmiany_sum", "⚙ eManager", _summary(queue, pl, f == "dzien"), today if f == "dzien" else now.isoformat()))
            out.append(("zmiany_kolejka", "", "", len(queue)))   # znacznik: usuń wysłane z kolejki
    # zmiany w falowniku potrzebne ZAWCZASU (np. okno TOU przestawione na 09:00–10:00, a plan ładuje o 01:00)
    przed = (snap or {}).get("zmiany_przed") if s["noc"] else None
    przed_txt, przed_sig, przed_at = "", "", None
    if przed and przed.get("zmiany"):
        przed_at = datetime.fromisoformat(przed["czas"])
        lg = "pl" if pl else "en"
        v = lambda x: "?" if x is None else f"{x:.0f}" if isinstance(x, float) else str(x)
        items = "; ".join(f"{(c['co'] or {}).get(lg, '')}: {v(c['teraz'])} → {v(c['powinno'])}" for c in przed["zmiany"])
        soon = przed_at <= now                         # już obowiązuje (np. drogie okno TOU trwa) → „teraz”
        przed_txt = ((f"Zmień w falowniku teraz: {items}." if soon else f"Zmień w falowniku przed {przed_at:%H:%M}: {items}.") if pl
                     else (f"Change on the inverter now: {items}." if soon else f"Change on the inverter before {przed_at:%H:%M}: {items}."))
        przed_sig = przed["czas"] + "|" + ";".join(f"{c.get('encja')}={c['powinno']}" for c in przed["zmiany"])
    if s["noc"] and snap and snap.get("noc") and (now.hour, now.minute) >= (hh, mm) and sent.get("noc") != today:
        n = snap["noc"]
        what = {"full": ("ładowanie baterii do pełna", "charge the battery to full"),
                "partial": (f"ładowanie tylko do {n['cel_proc']}%", f"charge only to {n['cel_proc']}%"),
                "none": ("bez ładowania z sieci", "no grid charging")}[n["rodzaj"]][0 if pl else 1]
        sun = n.get("slonce_proc")
        msg = (f"Dziś w nocy: {what}. Jutro słońce ok. {n['pv_jutro_kwh']:.1f} kWh"
               + (f" (+{sun}% baterii)" if sun else "") + f", zużycie ok. {n['zuzycie_jutro_kwh']:.1f} kWh.") if pl else \
              (f"Tonight: {what}. Tomorrow's sun about {n['pv_jutro_kwh']:.1f} kWh"
               + (f" (+{sun}% battery)" if sun else "") + f", use about {n['zuzycie_jutro_kwh']:.1f} kWh.")
        c = snap.get("koszt_dzis") or {}
        if c.get("jutro_p") is not None:
            msg += (f" Koszt jutro ok. {_money(c['jutro_p'])}." if pl else f" Tomorrow's cost about {_money(c['jutro_p'])}.")
        if przed_txt:                                    # co ustawić w falowniku przed nocą – w tym samym powiadomieniu
            msg += " " + przed_txt
        out.append(("noc", "🌙 eManager", msg, today))
        if przed_txt:
            out.append(("przed", "", "", przed_sig))     # pusta treść = tylko znacznik (już wysłane w wieczornym)
    elif przed_txt and przed_sig != sent.get("przed") and przed_at > now - timedelta(hours=2) and \
            ((now.hour, now.minute) >= (hh, mm) or przed_at - now <= timedelta(hours=4)):
        # ustawienia zmienione PO wieczornym powiadomieniu (albo tuż przed oknem) – osobne ostrzeżenie
        out.append(("przed", "⚙ eManager", przed_txt, przed_sig))

    noc = ((snap or {}).get("ladowanie") or {}).get("noc")
    if s["rano"] and noc and noc.get("data") == today and now.hour < 12 and sent.get("rano") != today:
        end, kw, full = noc.get("koniec_proc"), noc.get("moc_kw"), noc.get("pelna_o")
        typ = ((snap or {}).get("ladowanie") or {}).get("typowa_moc_kw")
        slow = kw is not None and typ is not None and kw < 0.8 * typ          # wolniej niż zwykle – BMS / temperatura?
        if full:
            msg = (f"Bateria pełna o {full}" if pl else f"Battery full at {full}")
        else:
            pk, pko = noc.get("szczyt_proc"), noc.get("szczyt_o")
            if pk is not None and pk > (end or 0) + 1:          # okno skończone wcześniej – najpierw szczyt nocy
                msg = (f"Bateria najwyżej {pk:.0f}% o {pko}, {end:.0f}% na koniec taniego okna" if pl else
                       f"Battery at most {pk:.0f}% at {pko}, {end:.0f}% at the end of the cheap window")
            else:
                msg = (f"Bateria {end:.0f}% na koniec taniego okna" if pl else f"Battery {end:.0f}% at the end of the cheap window")
        if kw:
            msg += (f", ładowanie {kw:.1f} kW" if pl else f", charging at {kw:.1f} kW")
            if slow:
                msg += (f" – wolniej niż zwykle ({typ:.1f} kW)" if pl else f" – slower than usual ({typ:.1f} kW)")
        msg += "."
        forced = ((snap or {}).get("ladowanie") or {}).get("wymuszone") or []
        if forced:
            kwh, cost = sum(f["kwh"] for f in forced), sum(f["koszt_p"] for f in forced)
            msg += (f" Ładowanie wymuszone poza tanim oknem: {kwh:.1f} kWh ≈ {_money(cost)}." if pl else
                    f" Forced charging outside the cheap window: {kwh:.1f} kWh ≈ {_money(cost)}.")
        out.append(("rano", "🔋 eManager" if (full and not slow and not forced) else "⚠ eManager", msg, today))

    if s["zamiary"]:                                       # zaplanowana zmywarka albo pralka: teraz trzeba ją włączyć
        from .zamiary import powiadom
        for w in powiadom(snap, now):
            key, what = "sprzet_" + w["rodzaj"], {"zmywarka": ("zmywarkę", "the dishwasher"), "pralka": ("pralkę", "the washing machine"),
                                                  "suszarka": ("suszarkę", "the tumble dryer")}[w["rodzaj"]]
            if sent.get(key) != w["plan"]:
                out.append((key, "🧺 eManager", f"Włącz teraz {what[0]}. To najtańsza pora: ok. {_money(w['plan_p'] or 0)}." if pl else
                            f"Switch on {what[1]} now. This is the cheapest time: about {_money(w['plan_p'] or 0)}.", w["plan"]))

    W = (snap or {}).get("burza")
    if s["burza"] and W and sent.get("burza") != (sig := f"{W['od']}|{W['rodzaj']}|{W['poziom']}"):
        co = {"wiatr": ("silny wiatr", "strong wind"), "snieg": ("śnieg lub lód", "snow or ice"), "burza": ("burze", "thunderstorms")}[W["rodzaj"]]
        a, b = (datetime.fromisoformat(W[k]).strftime("%d.%m %H:%M" if pl else "%d/%m %H:%M") for k in ("od", "do"))
        out.append(("burza", "⛈ eManager", f"Ostrzeżenie: {co[0]}, {a} do {b}. Do tego czasu eManager trzyma w baterii {W['zapas']}% na wypadek przerwy w prądzie." if pl else
                    f"Warning: {co[1]}, {a} to {b}. Until then eManager keeps {W['zapas']}% in the battery in case of a power cut.", sig))
    if s["sesje"]:
        from .wezwania import ogloszenie
        if (w := ogloszenie((snap or {}).get("axle"), now, pl, _money)) and sent.get("axle") != w[1]:
            out.append(("axle", "⚡ eManager", w[0], w[1]))
        for x in ((snap or {}).get("octopus") or {}).get("sesje") or []:
            a, b, key = datetime.fromisoformat(x["od"]), datetime.fromisoformat(x["do"]), "sesja_" + x["rodzaj"]
            sig = f"{x['do']}|{x['moja']}"
            if sent.get(key) == sig or b <= now.replace(tzinfo=None) or x["rodzaj"] == "dol" and not x["moja"] and snap["octopus"].get("zapisze"):      # eManager zapisuje się sam
                continue
            n, kiedy = {"dol": "Power Down", "gora": "Power Up"}[x["rodzaj"]], f"{a:%d.%m %H:%M}–{b:%H:%M}" if pl else f"{a:%d/%m %H:%M}–{b:%H:%M}"
            if x["moja"]:
                msg = ((f"Sesja {n} {kiedy}. " + ("Plan przygotuje baterię, żeby wtedy brać z sieci jak najmniej." if x["rodzaj"] == "dol" else "Plan naładuje wtedy baterię, a pralkę i zmywarkę też warto włączyć w tym czasie.")) if pl else
                       (f"{n} session {kiedy}. " + ("The plan prepares the battery so you take as little as possible from the grid." if x["rodzaj"] == "dol" else "The plan charges the battery then; it's also a good time for the washing machine and dishwasher.")))
            else:
                msg = (f"Octopus ogłosił sesję {n} {kiedy}. Żeby zdobyć nagrodę, dołącz w aplikacji Octopus. Wtedy eManager uwzględni ją w planie." if pl else
                       f"Octopus announced a {n} session {kiedy}. To earn the reward, join in the Octopus app. eManager will then include it in the plan.")
            out.append((key, "🐙 eManager", msg, sig))
            break
    for a in ((snap or {}).get("obwody") or {}).get("ostrzezenia") or [] if s["obwody"] else []:
        # „duzo” powtarzamy najwyżej raz na tydzień; „stoi” i „wlaczone” raz na każde zdarzenie (od której godziny)
        key = f"obwod|{a['encja']}|{a['co']}"
        mark = a.get("od") or today
        was = sent.get(key)
        if was == mark or (a["co"] == "duzo" and was and (now.date() - datetime.fromisoformat(was).date()).days < 7):
            continue
        out.append((key, "⚠ eManager", a["tekst"]["pl" if pl else "en"], mark))

    if s["nadmiar"] and sent.get("nadmiar") != today and 8 <= now.hour < 18:       # raz dziennie: zapowiedź rano albo to, co dzieje się teraz
        from .nadmiar import tekst
        if msg := tekst(zywo, (snap or {}).get("nadmiar"), now, pl):
            out.append(("nadmiar", "☀ eManager", msg, today))

    if s["olej"] and snap and snap.get("olej_litry") is not None and now.hour >= 9 and sent.get("olej") != today:
        litres, prog = float(snap["olej_litry"]), float(s["olej_prog"])
        if litres < prog:
            days = snap.get("olej_dni")
            msg = (f"Olej: {litres:.0f} L (próg {prog:.0f} L)" + (f" – starczy na ok. {days:.0f} dni" if days else "") + ". Czas zamówić.") if pl else \
                  (f"Oil: {litres:.0f} L (threshold {prog:.0f} L)" + (f" – lasts about {days:.0f} days" if days else "") + ". Time to order.")
            out.append(("olej", "🛢 eManager", msg, today))

    if s["tydzien"] and snap and now.weekday() == 0 and now.hour >= 8 and sent.get("tydzien") != today:
        days = [d for d in (snap.get("dni") or []) if not d.get("dzis")][-7:]
        if days:
            cost = sum(d["koszt_p"] for d in days)
            selfs = [d["samowystarczalnosc"] for d in days if d.get("samowystarczalnosc") is not None]
            sf = f"{sum(selfs) / len(selfs):.0f}%" if selfs else "—"
            msg = (f"Ostatnie 7 dni: prąd {_money(cost)} (średnio {_money(cost / len(days))} dziennie), "
                   f"samowystarczalność {sf}.") if pl else \
                  (f"Last 7 days: electricity {_money(cost)} (about {_money(cost / len(days))} a day), self-sufficiency {sf}.")
            out.append(("tydzien", "📊 eManager", msg, today))

    if s["bledy"] and error and sent.get("bledy") != today:
        txt = error.get("tekst")
        txt = (txt.get("pl" if pl else "en") if isinstance(txt, dict) else str(txt))[:200]
        if error.get("klucz") != "e.setup":
            out.append(("bledy", "eManager", ("Nie mogę policzyć planu: " if pl else "Can't work out the plan: ") + txt, today))
    return out


def wieczorna(settings: dict, now: datetime, snap: dict | None, lang: str) -> tuple[str, str] | None:
    """Wieczorna wiadomość na żądanie: obecny plan i język, także przed 21:00 i gdy dziś już poszła. None: nie ma planu na noc."""
    s = {k: False if isinstance(v, bool) else v for k, v in {**DEFAULTS, **(settings or {})}.items()}
    s.update(uslugi=targets(settings) or ["notify.x"], noc=True, noc_godz="00:00")
    return next(((t, m) for k, t, m, _ in due(s, {}, now, snap, None, None, lang) if k == "noc" and m), None)


def test_message(lang: str) -> tuple[str, str]:
    return ("eManager", "Powiadomienia działają ✓" if lang == "pl" else "Notifications work ✓")
