"""Rozdzielacz nadwyżki słońca: jedna decyzja dla całego domu zamiast „kto pierwszy, ten lepszy”.

Co minutę, z jednego bilansu (bilans.py), liczy w pensach, ile warta jest kilowatogodzina słońca w każdym miejscu:
  • bateria – prąd, którego zabraknie wieczorem (drogi), albo mniejsze nocne ładowanie (tani); gdy bateria i tak
    naładuje się dziś do pełna, tylko tyle, ile kosztuje oddanie tego prądu do sieci później,
  • auto    – tyle, za ile naładowałoby się w najtańszych godzinach,
  • woda    – tyle, ile kosztuje ciepło z oleju (gdy dom ma olej) albo z najtańszego prądu; gorąca woda – nic,
  • sieć    – cena sprzedaży w tej półgodzinie.
Kolejność wynika z tych kwot; użytkownik może ustawić własną. Bateria ładuje się sama, zanim cokolwiek trafi do sieci,
więc „bateria wyżej niż auto” znaczy: auto dostaje tylko to, czego bateria nie bierze.

Tryb „proba” (domyślny): decyzja jest liczona i pokazywana, a auto i grzałka działają po staremu. „sterowanie”: słuchają jej.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import bilans as BL
from . import tryby as TR
from .capacity import wear_p_per_kwh
from .data import _num, pct
from .flow import bez_slonca, noc

MODES = ("proba", "sterowanie")
ORDERS = ("oplacalnosc", "auto", "woda")
MARGIN_P = 1.0            # tyle pensów musi być różnicy, żeby zamienić miejscami to, co już dostaje prąd
EFF = 0.9                 # bateria: droga w obie strony
HOT_C, WARM_C = 60.0, 55.0  # od tej temperatury woda nie potrzebuje słońca; znów potrzebuje, gdy spadnie poniżej drugiej
HEATER_W = 3000.0         # grzałka w zbiorniku bierze najwyżej tyle
V, MIN_A = 230.0, 6
START_MIN = 5             # auto rusza, gdy nadwyżka starcza przez tyle minut…
STOP_MIN = 3              # …i staje dopiero, gdy brakuje jej przez tyle (chmura nie przerywa ładowania)
FULL_MIN = 60             # grzałka nic nie bierze mimo nadwyżki → woda gorąca przez tyle minut
PROG_HIST = 3             # % – tyle musi spaść bateria poniżej progu, żeby znów była pierwsza
KEEP = 20                 # ile ostatnich zmian decyzji pokazujemy

NAME = {"bateria": ("bateria", "battery"), "auto": ("auto", "car"), "woda": ("woda", "hot water"), "siec": ("sieć", "grid")}
WHY = {
    "wieczor": ("zabraknie jej wieczorem", "it will run out in the evening"),
    "noc": ("mniej ładowania w nocy", "less to charge at night"),
    "sprzeda": ("sprzeda ją później drożej", "it will sell it later at a higher price"),
    "pelna": ("i tak naładuje się dziś do pełna", "it will fill up today anyway"),
    "tanie": ("tyle kosztuje najtańszy prąd", "the cheapest rate costs this much"),
    "olej": ("tyle kosztuje ciepło z oleju", "heat from oil costs this much"),
    "goraca": ("woda jest już gorąca", "the water is already hot"),
    "sprzedaz": ("cena sprzedaży teraz", "export price now"),
}


def normal(x) -> dict:
    x = x if isinstance(x, dict) else {}
    return {"tryb": x.get("tryb") if x.get("tryb") in MODES else "proba",
            "kolejnosc": x.get("kolejnosc") if x.get("kolejnosc") in ORDERS else "oplacalnosc",
            "prog_baterii": min(100, max(10, int(p))) if (p := _num(x.get("prog_baterii"))) else None}


def _rows(snap: dict | None, now: datetime) -> list[dict]:
    """Plan od bieżącej półgodziny na dobę do przodu."""
    a = now.replace(minute=now.minute // 30 * 30, second=0, microsecond=0, tzinfo=None)
    lo, hi = a.strftime("%Y-%m-%dT%H:%M"), (a + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M")
    return [r for r in (snap or {}).get("plan") or [] if lo <= str(r.get("t")) < hi]


def wartosci(rows: list[dict], reserve: float, olej_p: float | None, goraca: bool, zuzycie: float = 0.0) -> dict | None:
    """Ile pensów warta jest kWh słońca w każdym miejscu → {co: (pensy, powód)}. None = brak planu z cenami.
    zuzycie: koszt zużycia baterii za kWh włożoną lub wyjętą. Przy „mniej ładowania w nocy” nic nie zmienia: cykl jest ten sam."""
    if not rows or any(_num(r.get("cena")) is None for r in rows):
        return None
    cheap = min(r["cena"] for r in rows)
    exp = lambda r: (_num(r.get("cena_eks")) or 0.0) + (_num(r.get("bonus")) or 0.0)                                   # noqa: E731
    ahead = []                                                                       # do najbliższego taniego okna
    for r in rows:
        if r.get("tanie") and ahead:
            break
        if not r.get("tanie"):
            ahead.append(r)
    lvl = lambda r: _num(r.get("bateria")) if r.get("bateria") is not None else 50.0  # noqa: E731
    full = next((i for i, r in enumerate(ahead) if lvl(r) >= 97), None)
    spare = [r for r in ahead[full:] if (_num(r.get("eksport")) or 0) > 0 and r.get("stan") != "export"] if full is not None else []
    empty = next((i for i, r in enumerate(ahead) if lvl(r) <= reserve + 2), None)
    if sum(r["eksport"] for r in spare) >= 0.3:
        bat = (min(exp(r) for r in spare), "pelna")
    elif empty is not None:
        dear = [r["cena"] for r in ahead[empty:]]
        bat = (max(0.0, sum(dear) / len(dear) * EFF - 2 * zuzycie), "wieczor")
    else:
        bat = (cheap / EFF, "noc")
    sold = max((exp(r) for r in ahead if r.get("stan") == "export"), default=0.0) * EFF - 2 * zuzycie
    if bat[1] != "pelna" and sold > bat[0]:                  # plan sprzeda tę energię później drożej, niż oszczędziłaby w domu
        bat = (sold, "sprzeda")
    return {"bateria": bat, "auto": (cheap, "tanie"),
            "woda": (0.0, "goraca") if goraca else (olej_p, "olej") if olej_p else (cheap, "tanie"),
            "siec": (exp(rows[0]), "sprzedaz")}


def kolejnosc(val: dict, wybor: str, ostatnia: list[str]) -> list[str]:
    """Od najcenniejszego. Różnica poniżej MARGIN_P nie zmienia poprzedniej kolejności."""
    out = sorted(val, key=lambda k: -val[k][0])
    if sorted(ostatnia) == sorted(out):
        kept = list(ostatnia)
        for _ in kept:
            for i in range(len(kept) - 1):
                a, b = kept[i], kept[i + 1]
                if val[b][0] >= val[a][0] + MARGIN_P:
                    kept[i], kept[i + 1] = b, a
        out = kept
    if wybor in ("auto", "woda"):                        # własny wybór: przed wodą / autem i przed sprzedażą, ale po baterii
        other = "woda" if wybor == "auto" else "auto"
        head = ["bateria"] + [wybor, other]
        out = head + ["siec"]
        if val["woda"][1] == "goraca":
            out = [k for k in out if k != "woda"] + ["woda"]
    return out


def z_progiem(kolej: list[str], prog: int | None, soc: float | None, przed: bool) -> tuple[list[str], bool]:
    """Własny próg: poniżej niego bateria jest przed autem, od niego auto przed baterią. Woda i sieć zostają na swoich miejscach
    względem auta (dom, który wybrał „najpierw woda”, dalej ma ją przed autem). → (kolejność, czy auto jest teraz przed baterią)"""
    if not prog or soc is None:
        return kolej, False
    przed = soc >= (prog - PROG_HIST if przed else prog)
    out = [k for k in kolej if k != "bateria"]
    i = out.index("auto")
    out.insert(i + 1 if przed else 0, "bateria")
    return out, przed


class Pamiec:
    """Pamięć między minutami (po restarcie liczymy od nowa: auto czeka START_MIN)."""

    def __init__(self):
        self.noc = False
        self.pula, self.krotko, self.jedzie, self.zimna, self.pelna_do, self.kolej, self.historia, self.ost = [], 0, False, 0, None, [], [], None
        self.goraca = self.przed = False
        self.fazy = 1


def _mem(store) -> Pamiec:
    m = getattr(store, "_rozdzielacz", None)
    if m is None:
        m = Pamiec()
        store._rozdzielacz = m
    return m


def rozdziel(b: BL.Bilans, val: dict, kolej: list[str], M: Pamiec, now: datetime, auto: bool, woda: bool, max_a: float, fazy: int = 1) -> dict:
    """Ile słońca dostaje auto (W) i czy grzałka może brać resztę. Suma nigdy nie przekracza nadwyżki."""
    at = {k: i for i, k in enumerate(kolej)}
    pula = b.nadwyzka([k for k, on in (("auto", auto), ("woda", woda)) if on])
    if auto and at["auto"] < at["bateria"]:              # auto cenniejsze niż bateria: może wziąć też słońce, które ją ładuje
        pula_auta = pula + b.z("bateria", "slonce")
    else:
        pula_auta = pula
    woda_ok = woda and at["woda"] < at["siec"]
    auto_ok = auto and at["auto"] < at["siec"]
    dla_wody = min(pula, HEATER_W) if woda_ok and at["woda"] < at["auto"] else 0.0
    wolne = pula_auta - dla_wody if auto_ok else 0.0
    amp_w = V * fazy                                     # jeden amper na każdej fazie; auto trójfazowe potrzebuje co najmniej 4,1 kW
    if M.fazy != fazy:                                   # właśnie zmierzono, że auto bierze trzy razy więcej: bez czekania, jeśli słońca na to nie ma
        if M.jedzie and wolne < MIN_A * amp_w:
            M.jedzie, M.krotko = False, 0
        M.fazy = fazy
    M.pula = [(t, w) for t, w in M.pula if (now - t).total_seconds() < START_MIN * 60 - 1] + [(now, wolne)]
    if not auto_ok:
        M.jedzie = False
    elif M.jedzie:
        M.krotko = M.krotko + 1 if wolne < MIN_A * amp_w else 0
        if M.krotko >= STOP_MIN:
            M.jedzie, M.krotko = False, 0
    elif len(M.pula) >= START_MIN and min(w for _, w in M.pula) >= MIN_A * amp_w:
        M.jedzie, M.krotko = True, 0
    auto_w = min(max(wolne, MIN_A * amp_w), max_a * amp_w) if M.jedzie else 0.0
    return {"pula_w": round(max(pula, pula_auta)), "auto_w": round(auto_w), "woda": woda_ok}


def krok(store, cfg, devices: list[dict], states: dict, flow: dict, snap: dict | None, now: datetime, selling: bool = False) -> dict:
    """Jedna decyzja (co minutę) → widok dla interfejsu; „przydzial” to polecenie dla auta i grzałki, gdy tryb = sterowanie."""
    from . import eddi as ED
    from . import ev as EV
    from . import ladowarki as LA
    moce = {x["id"]: LA.moc_teraz(x, EV.widok(store, devices, x).ev_copy(), states, 0.0, now) for x in EV.auta(devices)}
    c, M, b = store.control_copy(), _mem(store), BL.licz({**flow, "urzadzenia": [{**u, "w": moce[u["id"]]} if moce.get(u.get("id")) else u for u in flow.get("urzadzenia") or []]} if any(moce.values()) else flow)
    ust = normal(c.get("nadwyzka"))
    woda_komfort = TR.tryb(c, "ciepla_woda") == "komfort"
    if woda_komfort:                                      # Komfort wody: jej słońce idzie przed autem i przed sprzedażą
        ust["kolejnosc"] = "woda"
    on = c.get("urzadzenia") or {}
    glob = c.get("tryb")
    cars, heater = EV.auta(devices), ED.eddi_device(devices)
    # kilka aut: słońce dostaje pierwsze, które na nie czeka; gdy skończy – następne
    car = next((x for x in cars if EV.wants_solar(EV.widok(store, devices, x), cfg, x, states, now)), cars[0] if cars else None)
    out = {**ust, "bilans": b.widok(), "auto": bool(car), "woda": bool(heater), "czas": now.strftime("%Y-%m-%dT%H:%M"),
           "steruje": ust["tryb"] == glob == "sterowanie", "przydzial": None, "historia": M.historia}
    out["noc"] = M.noc = noc(flow, now, M.noc)            # w nocy karta znika z Teraz, a przebieg dnia jest w Dlaczego
    temp = next((x.get("temp") for x in flow.get("urzadzenia") or [] if heater and x.get("id") == heater.get("id")), None)
    tryb_grz = str((states.get(((heater or {}).get("encje") or {}).get("tryb_pracy")) or {}).get("state") or "")
    # grzałka „Normal”, słońce idzie do sieci, a ona nic nie bierze → woda osiągnęła temperaturę termostatu
    idle = tryb_grz.lower() in {x.lower() for x in ED.ON_OPTIONS} and b.moc.get("woda", 0) < 100 and b.z("eksport", "slonce") > 500
    M.zimna = M.zimna + 1 if idle else 0
    if b.moc.get("woda", 0) >= 100:
        M.pelna_do = None                                 # znów grzeje – termostat uznał, że woda ostygła
    elif M.zimna >= 3:
        M.pelna_do = now + timedelta(minutes=FULL_MIN)
    M.goraca = temp is not None and temp >= (WARM_C if M.goraca else HOT_C)
    pelna = bool(M.pelna_do and now < M.pelna_do)         # termostat odciął: grzałki nie wyłączamy, bo i tak nic nie bierze
    goraca = M.goraca or pelna
    olej = (((snap or {}).get("ciepla_woda_ster") or {}).get("oil_p")) if getattr(cfg.entities, "oil_litres", None) else None
    val = wartosci(_rows(snap, now), getattr(cfg, "battery_min_pct", 0) or 0, olej, goraca, wear_p_per_kwh(cfg))
    stan = "sprzedaz" if selling else "brak_odczytu" if not b.pewny else "brak_planu" if val is None else None
    if stan:                                              # nie wiadomo, skąd jest prąd – z nadwyżki nie bierze nikt
        M.jedzie, M.pula = False, []
        out.update(stan=stan, przydzial={"auto_w": 0, "woda": False, "pula_w": 0}, zdanie=_b(STOJ[stan]))
        return _zapisz(store, M, out, now)
    M.kolej = kolejnosc(val, ust["kolejnosc"], M.kolej if ust["kolejnosc"] == "oplacalnosc" else [])
    # grzałka rusza dopiero przy (prawie) pełnej baterii (eddi.py) – do tego czasu nie rezerwujemy dla niej słońca
    soc = pct((states.get(cfg.entities.soc) or {}).get("state"))
    kolej, M.przed = z_progiem(M.kolej, ust["prog_baterii"] if car else None, soc, M.przed)
    grzeje = tryb_grz.lower() in {x.lower() for x in ED.ON_OPTIONS}
    gotowa = bool(heater) and (woda_komfort or soc is None or soc >= (ED.SOC_OFF if grzeje else ED.NEAR_FULL_LIVE))
    chce = bool(car) and EV.wants_solar(EV.widok(store, devices, car), cfg, car, states, now)
    lim = LA.max_a(car, states) if car else None
    ster = lambda k: glob not in ("proba", "sterowanie") or on.get(k)        # noqa: E731 – w Monitorze pokazujemy, co by było
    p = rozdziel(b, val, kolej, M, now, chce and bool(ster("ev")), gotowa and bool(ster("ciepla_woda")), min(EV.MAX_A, _num(lim) or EV.MAX_A),
                 LA.fazy(car, EV.widok(store, devices, car).ev_copy())[0] if car else 1)
    p["auto_id"] = car["id"] if car else None
    p["woda"] = p["woda"] or (pelna and not M.goraca and grzeje)
    mam = {"bateria": True, "siec": True, "auto": chce, "woda": bool(heater)}
    out.update(przydzial=p, kolej=[{"co": k, "nazwa": _b(NAME[k]), "p": round(val[k][0], 1), "powod": _b(WHY[val[k][1]])} for k in kolej if mam[k]],
               stan=BEZ[sl] if (sl := bez_slonca(flow)) else ("bateria" if b.z("bateria", "slonce") >= 150 else "brak_slonca") if b.nadwyzka() < 150 and not p["auto_w"] else "auto" if p["auto_w"] else
               "woda" if p["woda"] and not goraca and (b.moc.get("woda", 0) >= 100 or p["pula_w"] >= ED.EXPORT_ON_W) else "siec")
    out["zdanie"] = zdanie(out, b, val, ust["kolejnosc"])
    if chce and ust["prog_baterii"] and soc is not None and out["stan"] in ("auto", "bateria"):
        n = ust["prog_baterii"]
        x = (f" Bateria ma już co najmniej {n}%, więc zgodnie z Twoim ustawieniem auto jest teraz przed nią.", f" The battery is at {n}% or more, so by your setting the car now goes before it.") \
            if M.przed else (f" Do {n}% bateria jest przed autem, zgodnie z Twoim ustawieniem.", f" Up to {n}% the battery goes before the car, by your setting.")
        out["zdanie"] = {"pl": out["zdanie"]["pl"] + x[0], "en": out["zdanie"]["en"] + x[1]}
    return _zapisz(store, M, out, now)


def zdanie(o: dict, b: BL.Bilans, val: dict, wybor: str) -> dict:
    """Decyzja i jej powód pełnym zdaniem. „Opłaca się” – to samo w Próbie i w Sterowaniu."""
    s, kw = o["stan"], lambda w: f"{w / 1000:.1f}"                                    # noqa: E731
    P = {k: f"{v[0]:.0f}" for k, v in val.items()}
    if s in SWIATLO:
        return _b(SWIATLO[s])
    if s == "brak_slonca":
        return {"pl": "Nie ma teraz nadwyżki słońca do podziału: wszystko, co dają panele, zużywa dom.",
                "en": "There is no surplus sun to share right now: the house uses everything the panels give."}
    if s == "bateria":
        w, why = kw(b.z("bateria", "slonce")), val["bateria"][1]
        return {"pl": f"Słońce ({w.replace('.', ',')} kW) ładuje teraz baterię" + {
                    "wieczor": f": bez tego wieczorem zabrakłoby jej prądu i trzeba by kupować drogi, więc ta energia jest warta ok. {P['bateria']} p za kWh.",
                    "sprzeda": f", bo później sprzeda ten prąd drożej. Po stratach w baterii da to ok. {P['bateria']} p za kWh.",
                    "noc": f", dzięki czemu w nocy trzeba będzie mniej dokupić. To oszczędza ok. {P['bateria']} p na kWh.",
                    "pelna": ". Według planu i tak naładuje się dziś do pełna, więc potem zostanie słońce dla innych urządzeń."}[why],
                "en": f"The sun ({w} kW) is charging the battery" + {
                    "wieczor": f": without it the battery would run out in the evening and you would buy expensive power, so this energy is worth about {P['bateria']}p per kWh.",
                    "sprzeda": f", because it will sell this power later at a higher price. After battery losses that brings about {P['bateria']}p per kWh.",
                    "noc": f", so less has to be bought at night. That saves about {P['bateria']}p per kWh.",
                    "pelna": ". The plan expects it to fill up today anyway, so there will be sun left for other devices later."}[why]}
    w = kw(o["przydzial"]["auto_w"] if s == "auto" else b.nadwyzka())
    wl = w.replace(".", ",")
    first = next((k["co"] for k in o["kolej"] if k["co"] in ("bateria", s)), s) == "bateria"       # bateria wyżej: tu mowa o tym, czego nie bierze
    start = (f"Bateria bierze tyle słońca, ile może, a pozostałe {wl} kW najlepiej dać teraz", f"The battery takes all the sun it can, and the remaining {w} kW is best used") \
        if first else (f"Słońce ({wl} kW) najlepiej dać teraz", f"The sun ({w} kW) is best used")
    if s == "auto":
        pl = f"{start[0]} autu: ładowanie go w najtańszych godzinach kosztowałoby {P['auto']} p za kWh, a sieć płaci teraz {P['siec']} p."
        en = f"{start[1]} in the car now: charging it at the cheapest rate would cost {P['auto']}p per kWh, and the grid pays {P['siec']}p."
    elif s == "woda":
        ol = val["woda"][1] == "olej"
        pl = f"{start[0]} na ciepłą wodę: {'z oleju' if ol else 'z najtańszego prądu'} kosztowałaby {P['woda']} p za kWh, a sieć płaci teraz {P['siec']} p."
        en = f"{start[1]} for hot water now: heating it with {'oil' if ol else 'the cheapest power'} would cost {P['woda']}p per kWh, and the grid pays {P['siec']}p."
    else:
        more = max((val[k][0] for k in ("auto", "woda") if o[k]), default=0) < val["siec"][0]
        hot = o["woda"] and val["woda"][1] == "goraca"
        pl = f"Nadwyżka słońca ({wl} kW) idzie do sieci za {P['siec']} p za kWh" + (
            ", bo to więcej, niż dałaby w domu." if more else ", bo woda jest już gorąca, a auto jej nie potrzebuje lub nie może teraz wziąć." if hot and o["auto"] else
            ", bo woda jest już gorąca." if hot else ", bo żadne urządzenie nie może jej teraz wziąć.")
        en = f"The surplus sun ({w} kW) goes to the grid at {P['siec']}p per kWh" + (
            ", because that is more than it would save at home." if more else ", because the water is already hot and the car doesn't need it or can't take it now." if hot and o["auto"] else
            ", because the water is already hot." if hot else ", because no device can take it right now.")
    if wybor == s:
        pl, en = pl + " Ma pierwszeństwo zgodnie z Twoim wyborem.", en + " It goes first because you chose so."
    return {"pl": pl, "en": en}


BEZ = {"zero": "nie_swieci", "brak_pv": "brak_pv"}
SWIATLO = {
    "nie_swieci": ("Panele nie dają teraz prądu, więc nie ma nadwyżki słońca do podziału.", "The panels are giving no power now, so there is no surplus sun to share."),
    "brak_pv": ("Nie ma odczytu mocy paneli, więc nie wiadomo, czy jest nadwyżka słońca. Dopóki odczyt nie wróci, auto i grzałka jej nie dostają. Sprawdź falownik i jego połączenie z Home Assistant.",
                "There is no reading of the panels' power, so eManager can't tell whether there is surplus sun. Until it is back, the car and the immersion get none. Check the inverter and its connection to Home Assistant."),
}
STOJ = {
    "sprzedaz": ("Bateria sprzedaje teraz prąd do sieci, więc auto i grzałka nie dostają nadwyżki.", "The battery is selling to the grid, so the car and the immersion get no surplus."),
    "brak_odczytu": ("Brakuje pewnego odczytu z falownika, więc nie wiadomo, czy to prąd ze słońca. Nadwyżka nie jest rozdzielana, dopóki odczyt nie wróci.",
                     "A reliable inverter reading is missing, so eManager can't tell whether this is solar power. Nothing is shared out until the reading is back."),
    "brak_planu": ("Czekam na plan z cenami prądu. Bez niego nie da się porównać, co się bardziej opłaca.", "Waiting for a plan with electricity prices. Without it there is nothing to compare."),
}


def _b(x: tuple) -> dict:
    return {"pl": x[0], "en": x[1]}


def _zapisz(store, M: Pamiec, out: dict, now: datetime) -> dict:
    if out["stan"] != M.ost:                              # dziennik zmian decyzji
        M.historia.insert(0, {"czas": out["czas"], "stan": out["stan"], "pula_w": out["przydzial"]["pula_w"]})
        del M.historia[KEEP:]
        M.ost = out["stan"]
    store.rozdzial = out
    return out
