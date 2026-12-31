"""Płatne wezwania sieci (Axle Energy, tylko Wielka Brytania): w ogłoszonych godzinach operator płaci za każdą kWh oddaną do sieci.

Godziny przychodzą z integracji Home Assistant „Axle Energy” (axle_energy, od HA 2026.10). Ona tylko czyta: co 10 minut pyta Axle o bieżące albo
najbliższe wezwanie. Kto wtedy oddaje prąd, użytkownik wybiera na swoim koncie Axle, a integracja tego nie podaje, więc to samo trzeba wskazać tutaj:
  • „wyl”       – eManager pokazuje wezwanie i nic więcej (domyślnie),
  • „emanager”  – tryb Self-Dispatch: Axle nie wysyła falownikowi poleceń, prąd oddaje eManager (sprzedaz.py), nigdy poniżej ustawionego poziomu,
  • „axle”      – tryb Events Only: falownikiem steruje Axle. Dwóch sterujących naraz to najgorsze, co może się stać, więc eManager od PRZED_MIN minut
                  przed wezwaniem do PO_MIN minut po nim niczego do falownika nie wpisuje i nie bierze zmian Axle za cudze. Poziomu baterii nie pilnuje.
W obu trybach auto, grzałka i pompa w czasie wezwania same się nie włączają, a plan ładuje wcześniej baterię.

Awarie: bez świeżego potwierdzenia z Axle (SWIEZE_MIN) eManager nie zaczyna oddawać; rozpoczęte wezwanie kończy się o znanej godzinie, bo Axle nie
zmienia godzin po starcie. Wyjątek: użytkownik się wypisał. Bez odczytu licznika albo baterii sprzedaz.py kończy i przywraca ustawienia.
Pieniądze pokazujemy tylko z tego, co zmierzył licznik; ostateczną kwotę zna Axle.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .data import _num

KTO = ("wyl", "emanager", "axle")
POZIOM, POZIOMY = 30, (10, 95)      # domyślny i dozwolony poziom baterii, poniżej którego eManager nie oddaje prądu na wezwanie
STAWKA_P = 100.0         # Axle płaci funta za kWh
SWIEZE_MIN = 15          # integracja pyta co 10 minut: jedno nieudane pytanie nie odwołuje wezwania
HOLD_MIN = 3             # tyle minut wcześniej zatrzymują się auto i grzałka
PRZED_MIN, PO_MIN = 10, 30      # tryb „axle”: tyle minut przed i po wezwaniu falownik należy do Axle (oddaje go zwykle w pół godziny)
ZOSTAL_MIN = 60          # tak długo sprawdzamy, czy po Axle nie zostało włączone rozładowanie
NIE_RUSZYLO_MIN = 5      # po tylu minutach bez startu mówimy dlaczego
LICZNIK_MIN = 10         # tyle minut bez odczytu licznika → koniec oddawania
STARTY = 3               # najwyżej tyle startów w jednym wezwaniu
MAX_H = 6                # dłuższe „wezwanie” to błąd danych
HISTORIA = 60


def _b(pl: str, en: str) -> dict:
    return {"pl": pl, "en": en}


def urzadzenie(devices) -> dict | None:
    return next((d for d in devices or [] if d.get("kategoria") == "wezwania" and d.get("marka") == "axle"), None)


def ustawienia(d: dict | None) -> dict:
    p = (d or {}).get("parametry") or {}
    lvl, st = _num(p.get("wezwanie_min")), _num(p.get("wezwanie_stawka"))
    return {"kto": p.get("kto") if p.get("kto") in KTO else "wyl",
            "min_proc": int(min(max(lvl, POZIOMY[0]), POZIOMY[1])) if lvl is not None else POZIOM,
            "stawka_p": st if st is not None and 0 < st <= 1000 else STAWKA_P}


def _t(s) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s)[:19]) if s else None
    except ValueError:
        return None


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%S")


def _czas(s, tz) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t.astimezone(tz) if t.tzinfo else t).replace(tzinfo=None, microsecond=0)


def odczyt(d: dict, states: dict, tz) -> dict:
    """→ {"stan": „brak” (integracja nie odpowiada) | „ok” | „wypisany” | „bledne”, "w": {od, do, kier} albo None (nic nie ogłoszono)}"""
    E = d.get("encje") or {}
    v = {r: str((states.get(E.get(r) or "") or {}).get("state")).lower() for r in ("wezwanie_od", "wezwanie_do", "wezwanie_rodzaj", "udzial")}
    if any(v[r] in ("unavailable", "none", "") for r in ("wezwanie_od", "wezwanie_do", "wezwanie_rodzaj")):
        return {"stan": "brak", "w": None}
    if v["udzial"] == "off":
        return {"stan": "wypisany", "w": None}
    if v["wezwanie_od"] == v["wezwanie_do"] == "unknown":
        return {"stan": "ok", "w": None}
    a, b = _czas(v["wezwanie_od"], tz), _czas(v["wezwanie_do"], tz)
    if not a or not b or not timedelta(0) < b - a <= timedelta(hours=MAX_H) or v["wezwanie_rodzaj"] not in ("import", "export"):
        return {"stan": "bledne", "w": None}
    return {"stan": "ok", "w": {"od": _iso(a), "do": _iso(b), "kier": v["wezwanie_rodzaj"]}}


def licznik_ok(flow: dict | None) -> bool:
    return bool(flow) and flow.get("siec") is not None and not flow.get("przyblizone") and not flow.get("zaciety") and not flow.get("bez_licznika")


def steruje(control: dict) -> str:
    """Czy eManager może ustawić falownik: „sterowanie” | „proba” | „wyl”."""
    t = control.get("tryb")
    return t if t in ("sterowanie", "proba") and (control.get("urzadzenia") or {}).get("falownik") else "wyl"


# ---------------------------------------------------------------------------------------------------------------
# Krok co minutę: co wiemy o wezwaniu (przed autem, grzałką, pompą i sprzedażą)
# ---------------------------------------------------------------------------------------------------------------
def krok(store, devices: list[dict], states: dict, flow: dict | None, tz, now: datetime, notice=None) -> dict | None:
    """Zapisuje w sale.json („axle”), co wiadomo o wezwaniu, żeby przetrwało restart i przerwę w łączności. → to samo albo None."""
    d, now = urzadzenie(devices), now.replace(tzinfo=None)
    S = store.sale_copy()
    A = S.get("axle")
    if d is None:
        if A or S.get("axle_historia"):
            store.sale_update(axle=None, axle_historia=None)       # usunięte urządzenie nic po sobie nie zostawia
        return None
    U, o, przed = ustawienia(d), odczyt(d, states, tz), A and dict(A)
    if o["stan"] in ("ok", "wypisany"):
        store.axle_widziane = now
    widz = getattr(store, "axle_widziane", None)
    swieze = widz is not None and now - widz <= timedelta(minutes=SWIEZE_MIN)
    store.axle_stan = {"stan": o["stan"], "swieze": swieze}
    if A and now >= _t(A["do"]) + timedelta(minutes=ZOSTAL_MIN if A["kto"] == "axle" else 0):
        _zapisz_wynik(store, A)
        A = None
    trwa = bool(A) and _t(A["od"]) <= now
    if o["stan"] == "wypisany":
        if A and now < _t(A["do"]):
            A = {**A, "koniec": "wypisany"} if trwa and A.get("zaczete") else None
    elif o["stan"] == "ok" and A and A.get("koniec") == "wypisany" and o["w"]:      # użytkownik jednak bierze udział
        A = {**A, "koniec": None}
    elif o["stan"] == "ok" and not (trwa and A.get("zaczete")):
        w = o["w"]
        if w and _t(w["do"]) <= now:                               # integracja pokazuje minione wezwanie, dopóki Axle nie poda następnego
            w = None
        if w and (not A or any(A[k] != w[k] for k in w)):
            A = {**w}
        elif not w:
            A = None
    if A and A.get("kto") != U["kto"]:
        A["kto"] = U["kto"]
    if A and _t(A["od"]) <= now < _t(A["do"]):
        if not A.get("zaczete") and (swieze or U["kto"] == "axle"):       # w trybie „axle” wezwanie i tak się odbędzie
            A["zaczete"] = _iso(now)
        if not A.get("zaczete") and not A.get("bez_axle") and U["kto"] == "emanager" and A["kier"] == "export":
            A["bez_axle"] = True
            if notice:
                notice("axle_problem:lacze" + A["od"], "Axle nie odpowiada, więc nie wiem, czy wezwanie nadal obowiązuje. Nie zaczynam oddawać prądu. Zacznę, gdy połączenie wróci. Sprawdź integrację Axle Energy w Home Assistant.",
                       "Axle isn't answering, so I can't tell whether the event still stands. I'm not exporting. I'll start when the connection is back. Check the Axle Energy integration in Home Assistant.")
        if A.get("zaczete"):
            A["bez_licznika"] = None if licznik_ok(flow) else A.get("bez_licznika") or _iso(now)
            _mierz(A, devices, states, flow, now)
    if A and A["kto"] == "axle" and A["kier"] == "export" and not A.get("koniec"):
        _po_axle(store, A, flow, now, notice)
    if A != przed:
        store.sale_update(axle=A)
    return A


def _mierz(A: dict, devices, states, flow, now: datetime) -> None:
    """Ile kWh poszło do sieci: z mocy licznika co minutę i, gdy jest, z licznika kWh (dokładniejszy)."""
    was = _t(A.get("mierzone"))
    if licznik_ok(flow):
        if was:
            A["kwh"] = round((A.get("kwh") or 0.0) + max(0.0, -float(flow["siec"])) * min((now - was).total_seconds(), 120) / 3.6e6, 4)
        A["mierzone"] = _iso(now)
    e = next((x["encje"]["energia_eksport_dzis"] for x in devices if (x.get("encje") or {}).get("energia_eksport_dzis")), None)
    s = states.get(e or "") or {}
    v = _num(s.get("state"))
    if v is not None:
        v = v / 1000 if (s.get("attributes") or {}).get("unit_of_measurement") == "Wh" else v
        A.setdefault("licznik_od", v)
        A["licznik_do"] = v


def wynik(A: dict) -> float | None:
    a, b = A.get("licznik_od"), A.get("licznik_do")
    moc = A.get("kwh")
    if a is not None and b is not None and b > a and (moc is None or abs((b - a) - moc) <= max(0.3, 0.3 * moc)):
        return round(b - a, 2)
    return None if moc is None else round(moc, 2)                  # licznik wyzerował się o północy albo stoi: liczymy z mocy


def _zapisz_wynik(store, A: dict) -> None:
    if not A.get("zaczete") or A["kier"] != "export" or A["kto"] == "wyl":
        return
    U = ustawienia_z(store)
    kwh = wynik(A)
    h = [x for x in store.sale_copy().get("axle_historia") or [] if x["od"] != A["od"]]
    store.sale_update(axle_historia=(h + [{"od": A["od"], "do": A["do"], "kto": A["kto"], "kwh": kwh, "p": None if kwh is None else round(kwh * U["stawka_p"], 1),
                                           "koniec": A.get("koniec"), "powod": A.get("powod")}])[-HISTORIA:])


def ustawienia_z(store) -> dict:
    return getattr(store, "axle_ust", None) or ustawienia(None)


def _po_axle(store, A: dict, flow, now: datetime, notice) -> None:
    """Axle czasem nie cofa swoich ustawień: bateria oddaje prąd dalej, już za darmo."""
    if now < _t(A["do"]) + timedelta(minutes=15) or A.get("zostal") or store.sale_copy().get("trwa"):
        return
    oddaje = licznik_ok(flow) and (_num(flow.get("bateria")) or 0) < -300 and float(flow["siec"]) < -300
    A["zostaje"] = (A.get("zostaje") or 0) + 1 if oddaje else 0
    if A["zostaje"] >= 3:
        A["zostal"] = True
        if notice:
            notice("axle_problem:zostal" + A["od"], "Wezwanie Axle się skończyło, a bateria nadal oddaje prąd do sieci. Axle mogło nie wyłączyć rozładowania. Sprawdź falownik; na koncie Axle może być opcja usunięcia ich ustawień.",
                   "The Axle event is over, but the battery is still exporting. Axle may not have switched the discharge off. Check the inverter; your Axle account may have an option to remove their settings.")


# ---------------------------------------------------------------------------------------------------------------
# Pytania innych części
# ---------------------------------------------------------------------------------------------------------------
def zajety(store, now: datetime) -> bool:
    """Falownik należy teraz do Axle: eManager niczego w nim nie zmienia."""
    A, now = getattr(store, "sale_copy", dict)().get("axle"), now.replace(tzinfo=None)
    return bool(A) and A.get("kto") == "axle" and not A.get("koniec") and \
        _t(A["od"]) - timedelta(minutes=PRZED_MIN) <= now < _t(A["do"]) + timedelta(minutes=PO_MIN)


def cisza(store, now: datetime) -> bool:
    """Wezwanie trwa albo zaraz ruszy: auto, grzałka i pompa same się nie włączają, bo zjadłyby płatny eksport."""
    S, now = store.sale_copy(), now.replace(tzinfo=None)
    A = S.get("axle")
    if not A or A["kier"] != "export" or A.get("koniec") or not _t(A["od"]) - timedelta(minutes=HOLD_MIN) <= now < _t(A["do"]):
        return False
    if A["kto"] == "axle":
        return True
    if A["kto"] != "emanager" or steruje(store.control_copy()) != "sterowanie" or (getattr(store, "sale_info", None) or {}).get("moze") is False:
        return False
    if now < _t(A["od"]):
        return True
    return bool(A.get("zaczete")) and (bool(S.get("trwa")) or now < _t(A["zaczete"]) + timedelta(minutes=NIE_RUSZYLO_MIN))      # nie ruszyło: nie blokujemy domu bez powodu


def blok(store, devices, cfg, now: datetime) -> dict | None:
    """Wezwanie, na które prąd ma teraz oddawać eManager → {od, do, cel, tryb} albo None."""
    A, now = store.sale_copy().get("axle"), now.replace(tzinfo=None)
    U = ustawienia(urzadzenie(devices))
    if not A or U["kto"] != "emanager" or A["kier"] != "export" or not A.get("zaczete") or A.get("koniec") or not _t(A["od"]) <= now < _t(A["do"]):
        return None
    m = steruje(store.control_copy())
    if m == "wyl":
        return None
    cel = max(U["min_proc"], getattr(cfg, "battery_min_pct", 0) or 0)
    W = (store.snapshot() or {}).get("axle") or {}
    if W.get("od") == A["od"][:16]:
        if W.get("oplaca") is False:                               # w planie prąd z baterii jest wart więcej niż wezwanie (np. ceny ponad funta)
            return None
        cel = max(cel, W.get("cel") or 0)                          # zapas przed burzą albo „bateria pełna na godzinę” zaraz po wezwaniu
    import math
    return {"od": _t(A["od"]), "do": _t(A["do"]), "cel": int(math.ceil(cel)), "tryb": m}


def nie_ruszylo(store, now: datetime, powod: dict, notice=None) -> None:
    """Wezwanie trwa, a eManager nie oddaje: raz powiedz dlaczego."""
    A = store.sale_copy().get("axle")
    if not A or A.get("powod") or any(_t(t) >= _t(A["od"]) for t in store.sale_copy().get("starty") or []) or now.replace(tzinfo=None) < _t(A["zaczete"]) + timedelta(minutes=NIE_RUSZYLO_MIN):
        return
    store.sale_update(axle={**A, "powod": powod})
    if notice:
        notice("axle_problem:start" + A["od"], f"Trwa wezwanie Axle, ale eManager nie oddaje prądu: {powod['pl']}.", f"An Axle event is on, but eManager isn't exporting: {powod['en']}.")


def podsumowanie(store, od: str) -> tuple[str, str]:
    """„Do sieci poszło…” – z licznika; nic nie zmierzono → pusty tekst."""
    from ..i18n import money
    S = store.sale_copy()
    A = S.get("axle") or {}
    kwh = wynik(A) if A.get("od") == od else next((x["kwh"] for x in S.get("axle_historia") or [] if x["od"] == od), None)
    if not kwh:
        return "", ""
    p = money(kwh * ustawienia_z(store)["stawka_p"])
    return f" Do sieci poszło {kwh:.1f} kWh, czyli około {p} od Axle.", f" {kwh:.1f} kWh went to the grid, about {p} from Axle."


def zakoncz(store, why: str) -> None:
    A = store.sale_copy().get("axle")
    if A:
        store.sale_update(axle={**A, "koniec": why})


# ---------------------------------------------------------------------------------------------------------------
# Plan i ekran
# ---------------------------------------------------------------------------------------------------------------
def dla_planu(store, devices, cfg) -> dict | None:
    """Co plan ma wiedzieć o wezwaniu. liczy = prąd naprawdę zostanie oddany (przez eManager albo przez Axle)."""
    d = urzadzenie(devices)
    if d is None:
        return None
    U, A = ustawienia(d), store.sale_copy().get("axle")
    info, m = getattr(store, "sale_info", None) or {}, steruje(store.control_copy())
    out = {"kto": U["kto"], "min_proc": U["min_proc"], "stawka_p": U["stawka_p"], "tryb": m, "moze": info.get("moze"), "nie_da_sie": info.get("powod"),
           "stan": (getattr(store, "axle_stan", None) or {}).get("stan"), "historia": None}
    h = store.sale_copy().get("axle_historia") or []
    if h:
        ten = [x["p"] or 0 for x in h if x["od"][:7] == h[-1]["od"][:7]]
        out["historia"] = {**h[-1], "miesiac_p": round(sum(ten), 1), "ile": len(ten)}
    if A and not A.get("koniec"):
        dzis = store.sale_copy().get("pauza") == A["od"][:10]         # falownik dwa razy odmówił: do jutra nic nie oddamy
        liczy = A["kier"] == "export" and (U["kto"] == "axle" or U["kto"] == "emanager" and m == "sterowanie" and info.get("moze") is not False and not dzis)
        out |= {"od": A["od"][:16], "do": A["do"][:16], "kier": A["kier"], "liczy": liczy,
                "dno": max(U["min_proc"] if U["kto"] == "emanager" else 0, getattr(cfg, "battery_min_pct", 0) or 0)}
    return out


def czesc(s: dict | None, start: datetime) -> float:
    """Jaka część tej półgodziny należy do liczonego wezwania (0–1)."""
    if not s or not s.get("liczy"):
        return 0.0
    H = timedelta(minutes=30)
    return max(0.0, (min(_t(s["do"]), start + H) - max(_t(s["od"]), start)) / H)


def bonusy(slots: list, s: dict | None) -> list:
    """Nagroda należy się tylko za prąd ODDANY, więc wchodzi do Slot.bonus_eks_p (nie bonus_p, który nagradza też mniejszy pobór)."""
    from dataclasses import replace
    return [replace(x, bonus_eks_p=round(c * s["stawka_p"], 3)) if (c := czesc(s, x.start)) > 0 else x for x in slots]


def z_planu(s: dict | None, played: list, cfg, wymogi=()) -> dict | None:
    """Uzupełnia opis wezwania o to, co wyszło w planie: czy się opłaca, ile pójdzie do sieci i do jakiego poziomu."""
    if not s or not s.get("liczy"):
        return s
    rows = [p for p in played if czesc(s, p.slot.start) > 0]
    if not rows:
        return s
    exp = [p for p in rows if p.state.value == "export"]
    a, b = _t(s["od"]), _t(s["do"])
    zyczenie = any(r.od <= b + timedelta(hours=4) and r.do >= a for r in wymogi)
    pelne = rows[0].soc_start_kwh > cfg.battery_kwh * (s["dno"] + 3) / 100
    return {**s, "oplaca": False if s["kto"] == "emanager" and pelne and not exp else True,
            "kwh": round(sum(p.export_kwh * czesc(s, p.slot.start) for p in rows), 1),
            "start_proc": round(100 * rows[0].soc_start_kwh / cfg.battery_kwh),
            "cel": max(s["dno"], int(100 * exp[-1].soc_end_kwh / cfg.battery_kwh)) if zyczenie and exp else s["dno"]}


def podpis(store) -> tuple | None:
    A = store.sale_copy().get("axle")
    return tuple(A.get(k) for k in ("od", "do", "kier", "kto", "koniec")) if A else None


def ogloszenie(s: dict | None, now: datetime, pl: bool, money) -> tuple[str, str] | None:
    """Powiadomienie o nowym wezwaniu → (treść, znacznik) albo None."""
    if not s or not s.get("od") or _t(s["do"]) <= now.replace(tzinfo=None):
        return None
    a, b = _t(s["od"]), _t(s["do"])
    kiedy = f"{a:%d.%m %H:%M}–{b:%H:%M}" if pl else f"{a:%d/%m %H:%M}–{b:%H:%M}"
    if s["kier"] == "import":
        co = _b("Axle chce wtedy, żeby domy pobierały prąd. eManager nic w związku z tym nie robi.", "Axle wants homes to take power then. eManager does nothing about it.")
    elif s["kto"] == "wyl":
        co = _b("eManager tylko o tym informuje. Kto ma oddawać prąd, ustawisz w Urządzeniach przy Axle Energy.", "eManager only tells you. Choose who exports in Devices, under Axle Energy.")
    elif s["kto"] == "axle":
        co = _b("Falownikiem steruje wtedy Axle. eManager naładuje wcześniej baterię i nie będzie nic w nim zmieniać.", "Axle controls the inverter then. eManager charges the battery beforehand and changes nothing on it.")
    elif s.get("moze") is False:
        n = s.get("nie_da_sie") or _b("", "")
        co = _b("eManager nie odda prądu. " + n["pl"], "eManager won't export. " + n["en"])
    elif s["tryb"] != "sterowanie":
        co = _b("eManager nie odda prądu, bo nie jest w trybie Sterowanie.", "eManager won't export because it isn't in Control mode.")
    elif s.get("oplaca") is False:
        co = _b("Według planu prąd w baterii jest wtedy wart więcej, więc eManager go nie odda.", "By the plan the power in the battery is worth more then, so eManager won't export it.")
    else:
        co = _b(f"eManager odda do sieci około {s.get('kwh') or 0:.1f} kWh ({money((s.get('kwh') or 0) * s['stawka_p'])}), najniżej do {s.get('cel') or s['dno']:.0f}%.",
                f"eManager will export about {s.get('kwh') or 0:.1f} kWh ({money((s.get('kwh') or 0) * s['stawka_p'])}), down to {s.get('cel') or s['dno']:.0f}% at the lowest.")
    return (f"Wezwanie Axle {kiedy}. {co['pl']}" if pl else f"Axle event {kiedy}. {co['en']}"), f"{s['od']}|{s['do']}|{s['kto']}"
