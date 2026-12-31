"""Główny licznik (CT) nie podaje odczytów: dom ma zostać poniżej głównego bezpiecznika, choć nie widać, ile bierze.

Podział miejsca, w tej kolejności: dom (największe zużycie z jego historii) → ładowanie baterii z sieci → reszta dla auta.
  • auto (od razu)     – najwyżej 6 A, a gdy nie ma na nie miejsca, czeka (ev.py); drugie i dalsze auto czeka,
  • Eddi (po 2 min)    – nie zaczyna i przerywa dogrzewanie z sieci (eddi.py). Nadwyżkę słońca mierzy własny czujnik Eddi, więc jej nie ruszamy,
  • bateria (po 5 min bez odczytu albo 10 min tych samych liczb) – tylko gdy dom i pełna moc ładowania razem się nie mieszczą: prąd ładowania spada do tego, co zostaje obok domu.
    Godziny zapisane w falowniku zostają, zmienia się tylko prąd. Krótka przerwa nic nie zapisuje,
  • pompa ciepła (po 5 min) – w trybie Inteligentnym pracuje oszczędniej, gdy się nie mieści; nigdy nie jest wyłączana.
To samo robimy, gdy zamilknie ładowarka auta (chmura, internet, OCPP), a CT działa: auta nie da się wtedy ograniczyć, więc miejsce robi bateria i pompa.
Po powrocie: auto i Eddi od razu, bateria i pompa po 5 min pewnych odczytów (po drugiej utracie tego dnia po godzinie).
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

from .data import _num

EDDI_S, ZAPIS_S, WROC_S, WROC_DLUGO_S = 120, 300, 300, 3600
STOI_S = 360                 # sama sieć co do wata ta sama tak długo, choć reszta domu się zmienia = CT stoi
RUCH_W = 300
ZACIECIE_S = 600             # te same liczby to słabszy dowód niż brak odczytu: do falownika i na telefon piszemy po 10 minutach, auto schodzi od razu
PONOW_S, PROBY = 600, 3


def _b(pl: str, en: str) -> dict:
    return {"pl": pl, "en": en}


POWOD = {("ct", False): _b("główny CT bez odczytu", "main CT not reading"), ("ct", True): _b("odczyty CT wróciły", "main CT readings are back"),
         ("auto", False): _b("ładowarka auta nie odpowiada", "the car charger isn't answering"), ("auto", True): _b("ładowarka auta znów odpowiada", "the car charger is answering again")}


def jest_ct(cfg, devices: list[dict]) -> bool:
    """Czy użytkownik w ogóle wskazał czujnik sieci – bez niego nie ma czego tracić."""
    return bool((cfg.entities.inverter or {}).get("moc_sieci_falownik")) or \
        any(d.get("kategoria") == "licznik" and (d.get("encje") or {}).get("moc_sieci") for d in devices or [])


class Pamiec:
    def __init__(self):
        self.od = self.dobrze = self.siec = self.znowu = None
        self.bilans, self.powiadomione, self.utraty = [], False, []


def _mem(store) -> Pamiec:
    m = getattr(store, "_licznik_pam", None)
    if m is None:
        m = store._licznik_pam = Pamiec()
    return m


def _stoi_sam(M: Pamiec, f: dict, now: datetime) -> datetime | None:
    """Od kiedy stoi sam odczyt sieci, choć z domu, słońca i baterii wynika, że musiał się wyraźnie zmienić. Małe wartości się nie
    liczą: przy zasilaniu z baterii w sieci bywa stałe kilka watów."""
    siec, inne = f.get("siec"), [_num(f.get(k)) or 0.0 for k in ("dom", "bateria", "pv")]
    if M.siec is None or M.siec[0] != siec:
        M.siec, M.bilans = (siec, now), []
    M.bilans = [*M.bilans, inne[0] + inne[1] - inne[2]][-240:]
    if siec is None or abs(siec) < 50 or max(M.bilans) - min(M.bilans) < RUCH_W or (now - M.siec[1]).total_seconds() < STOI_S:
        return None
    return M.siec[1]


def _pola(cfg, client, devices, states) -> list[dict]:
    """Prąd albo moc ładowania z sieci, którą da się zmniejszyć w tym falowniku."""
    from . import apply as AP
    from . import moc
    brand = getattr(cfg, "inverter_brand", None)
    if brand in moc.POLA:
        fs = [f for f in moc.read(client, brand, devices, states) if f["wolne"]]
        return [f for f in fs if f["rola"] == "siec"][:1] or [f for f in fs if f["rola"] == "ladowanie"][:1]
    return [f | {"apply": True} for f in AP.amp_fields(dict(cfg.entities.inverter or {}), states) if f["rola"] == "prad_ladowania_tou"]


def _ile(f: dict, wolne_w: float, bat_w: float, volt: float | None) -> float:
    """Moc w watach → wartość tego pola, zaokrąglona w dół."""
    v = 57.0 if not volt or 40 <= volt <= 60 else volt                  # 48 V: liczymy z najwyższym napięciem baterii
    x = {"W": wolne_w, "kW": wolne_w / 1000, "A": wolne_w / v}.get(f["jedn"], (f["teraz"] or 100) * wolne_w / max(1.0, bat_w))
    k = f["krok"] or 1
    return max(f["min"], round(math.floor(x / k + 1e-6) * k, 3))


def _zapisz(client, store, f: dict, x: float, now: datetime) -> dict:
    from .ev import _entry
    v = int(x) if float(x).is_integer() else x
    rec = {"rola": f["rola"] if f.get("apply") else "moc_" + f["rola"], "co": f["co"], "encja": f["encja"], "bylo": f["teraz"], "ustaw": x, "stan": "potwierdzone"}
    try:
        if f.get("apply"):
            client.set_number(f["encja"], v, confirmed=True)
        else:
            client.inverter_call("number", "set_value", {"entity_id": f["encja"], "value": v}, confirmed=True)
    except Exception as ex:  # noqa: BLE001
        rec.update(stan="blad", blad=str(ex)[:200])
    e = {"dla_auta": True} | _entry("auto", [rec], now, "falownik")
    e["opis"] = {lg: f"{f['co'][lg]}: {f['teraz']:g} → {x:g} {f['jedn']} ({t})" for lg, t in POWOD[f.get("powod") or "ct", bool(f.get("wraca"))].items()}
    if rec["stan"] == "blad":
        e["wynik"] = "blad"
    store.add_write(e)
    return rec


def _bateria(client, store, cfg, devices, states, now, flow, wolne_w: float, bat_w: float, ster: bool, pilne: bool, wroc: bool, powod: str = "ct") -> dict | None:
    """Zmniejsza ładowanie z sieci albo przywraca poprzednią wartość. → stan ograniczenia (ev.json „ogranicz”) albo None."""
    T = store.ev_copy().get("ogranicz")
    if T:
        cur = _num((states.get(T["encja"]) or {}).get("state"))
        if cur is None:
            return T                                         # falownik milczy: spróbujemy za minutę
        tol = T.get("tol") or .01
        nasze, stare = abs(cur - T["ustaw"]) <= tol, abs(cur - T["bylo"]) <= tol
        if not nasze and not stare or stare and (wroc or T["proby"] >= PROBY):
            store.ev_update(ogranicz=None)                    # ktoś zmienił je sam albo falownik nie przyjął naszej
            return None
        dosc = (now - datetime.fromisoformat(T["czas"])).total_seconds() >= PONOW_S
        if wroc and (dosc or not T.get("wraca")):
            r = _zapisz(client, store, {**T, "teraz": cur, "wraca": True}, T["bylo"], now)
            T |= {"wraca": True, "czas": now.isoformat(timespec="seconds")}
            store.ev_update(ogranicz=T if r["stan"] == "blad" else None)
            return T if r["stan"] == "blad" else None
        if stare and dosc:
            _zapisz(client, store, {**T, "teraz": cur}, T["ustaw"], now)
            T |= {"proby": T["proby"] + 1, "czas": now.isoformat(timespec="seconds")}
            store.ev_update(ogranicz=T)
        return T
    if not ster or not pilne:
        return None
    volt = _num((states.get((cfg.entities.inverter or {}).get("napiecie_baterii") or "") or {}).get("state"))
    for f in _pola(cfg, client, devices, states):
        if f["teraz"] is None:
            continue
        f["powod"] = powod
        x = _ile(f, max(0.0, wolne_w), bat_w, volt)
        if x >= f["teraz"]:
            return {"mieści": True}
        T = {k: f.get(k) for k in ("rola", "co", "encja", "jedn", "tol", "apply", "powod")} | {"bylo": f["teraz"], "ustaw": x, "od": now.isoformat(timespec="seconds"),
                                                                                       "czas": now.isoformat(timespec="seconds"), "proby": 1}
        store.ev_update(ogranicz=T)                           # najpierw na dysk: po restarcie wiadomo, co przywrócić
        if _zapisz(client, store, f, x, now)["stan"] == "blad":
            T["proby"] = PROBY
        return T
    return {"nie_da_sie": True}


def krok(client, store, cfg, devices: list[dict], states: dict, flow: dict, now: datetime, notice=None) -> dict:
    """Jeden krok (co minutę), przed autem, wodą i pompą. Dopisuje do flow „bez_licznika” i „ladowanie_max_w”."""
    from . import ev as EV
    from .adapter import in_window
    M, c = _mem(store), store.control_copy()
    ct = jest_ct(cfg, devices)
    sam = _stoi_sam(M, flow, now)
    brak = ct and "moc_sieci_falownik" in (flow.get("brakuje") or [])
    stracony = brak or bool(ct and (flow.get("zaciety") or sam))
    if stracony:
        M.od = M.od or sam or (flow.get("zaciety_od") if flow.get("zaciety") and not brak else None) or now
        M.znowu = M.znowu or now                              # chwilowa przerwa po powrocie nie zaczyna liczenia od nowa: inaczej ładowanie zostałoby zmniejszone na godziny
        if (now - M.znowu).total_seconds() >= (ZAPIS_S if brak else ZACIECIE_S - STOI_S):
            M.dobrze = None
    elif M.od or store.ev_copy().get("ogranicz"):
        M.dobrze, M.znowu = M.dobrze or now, None
        if M.od and not M.powiadomione and (now - M.dobrze).total_seconds() >= 60:
            M.od = None                                      # krótka przerwa: nic się nie działo
    ster = c.get("tryb") == "sterowanie"
    on = c.get("urzadzenia") or {}
    bat_ster = ster and bool(on.get("falownik"))
    ile_s = (now - M.od).total_seconds() if M.od else 0
    zapis_s = ZAPIS_S if brak else ZACIECIE_S
    dawno = [t for t in M.utraty if now - t < timedelta(hours=24)]
    wroc_s = WROC_DLUGO_S if len(dawno) >= 2 else WROC_S
    wrocil = not stracony and M.dobrze is not None and (now - M.dobrze).total_seconds() >= wroc_s
    fuse = float(getattr(cfg, "main_fuse_a", 0) or 0)
    flow["bez_licznika"], flow["bez_licznika_s"] = stracony, ile_s if stracony else 0
    bat_w, dom_w = EV._ladowanie_w(cfg, flow), max(EV._szczyt_domu(flow), 0.0)
    auto_w = EV.bez_lacznosci_w(store, devices, now) if ster and (c.get("urzadzenia") or {}).get("ev") else 0.0      # ładowarka milczy: auta nie da się zmniejszyć
    wolne = fuse * EV.V * EV.FUSE_MARGIN - dom_w - auto_w
    za_chwile = (now + timedelta(minutes=10)).time()
    laduje = bool(flow.get("laduje_plan")) or in_window(now.time(), *cfg.cheap_window) or in_window(za_chwile, *cfg.cheap_window)
    ciasno = bool(fuse) and bat_w > wolne
    from . import wezwania as WZ
    sprzedaz = bool(store.sale_copy().get("trwa")) or WZ.zajety(store, now)
    T = _bateria(client, store, cfg, devices, states, now, flow, wolne, bat_w, bat_ster and not sprzedaz, (stracony and ile_s >= zapis_s or auto_w > 0) and laduje and ciasno,
                 (wrocil and not auto_w) or not bat_ster, "ct" if stracony or not auto_w else "auto")
    if T and T.get("ustaw") is not None and not T.get("wraca"):
        flow["ladowanie_max_w"] = max(0.0, wolne)
    pompa = stracony and ile_s >= zapis_s and ciasno or bool(fuse) and auto_w > 0 and wolne < 0
    if stracony and ile_s >= zapis_s:
        co = ogranicza(c, devices, T, ciasno, laduje, pompa, fuse)
        if getattr(store, "licznik", None) is None:
            M.utraty = [*dawno, now]
        store.licznik = {"od": M.od.strftime("%H:%M"), "co": co}
        if not M.powiadomione:
            M.powiadomione = True
            if notice:
                t = tekst(store.licznik)
                notice("auto_licznik:" + now.strftime("%Y-%m-%dT%H:%M"), t["pl"], t["en"])
    elif not stracony and M.od and M.dobrze and (now - M.dobrze).total_seconds() >= min(ZAPIS_S, WROC_S):
        if M.powiadomione and notice:
            od = M.od.strftime("%H:%M")
            notice("auto_licznik:" + now.strftime("%Y-%m-%dT%H:%M"),
                   f"Główny czujnik prądu (CT) znów podaje odczyty. Nie działał od {od} do {M.dobrze:%H:%M}." + (" Wracają zwykłe ustawienia." if store.control_copy().get("tryb") == "sterowanie" else ""),
                   f"The main current sensor (CT) is reading again. It was out from {od} to {M.dobrze:%H:%M}." + (" Normal settings are coming back." if store.control_copy().get("tryb") == "sterowanie" else ""))
        M.od, M.powiadomione, store.licznik = None, False, None
        if not store.ev_copy().get("ogranicz"):
            M.dobrze = None
    return {"stracony": stracony, "pompa": pompa, "auto": auto_w > 0}


def ogranicza(c: dict, devices: list[dict], T: dict | None, ciasno: bool, laduje: bool, pompa: bool, fuse: float) -> dict:
    """Co jest teraz ograniczone, jednym zdaniem."""
    from .pompa_ster import normal
    if c.get("tryb") != "sterowanie":
        return _b("eManager niczego teraz nie ogranicza, bo Sterowanie jest wyłączone.", "eManager isn't limiting anything, because Control is off.")
    on, pl, en = c.get("urzadzenia") or {}, [], []
    kat = {d.get("kategoria") for d in devices or []}

    def dodaj(a, b):
        pl.append(a)
        en.append(b)
    if on.get("ev") and "ev" in kat:
        dodaj("auto bierze najwyżej 6 A albo czeka", "the car takes 6 A at most, or waits")
    if on.get("ciepla_woda") and "ciepla_woda" in kat:
        dodaj("grzałka wody nie grzeje z sieci", "the immersion doesn't heat from the grid")
    if T and T.get("ustaw") is not None:
        dodaj(f"ładowanie baterii zmniejszone do {T['ustaw']:g} {T['jedn']}", f"battery charging is cut to {T['ustaw']:g} {T['jedn']}")
    elif on.get("falownik") and T and T.get("nie_da_sie"):
        dodaj("ładowania baterii nie mogę teraz zmniejszyć w falowniku", "battery charging can't be reduced in the inverter right now")
    elif on.get("falownik") and fuse:
        dodaj(*(("bateria nie ładuje się teraz z sieci", "the battery isn't charging from the grid now") if ciasno and not laduje else
                ("ładowanie baterii bez zmian, bo mieści się obok domu", "battery charging is unchanged, as it fits next to the house")))
    if pompa and normal(c.get("pompa"))["tryb"] == "inteligentny" and "pompa" in " ".join(str(k) for k in kat):
        dodaj("pompa ciepła pracuje oszczędniej", "the heat pump runs more gently")
    if not pl:
        return _b("eManager niczego teraz nie ogranicza.", "eManager isn't limiting anything.")
    return _b("Dla bezpieczeństwa: " + ", ".join(pl) + ".", "To stay safe: " + ", ".join(en) + ".")


def tekst(x: dict) -> dict:
    return _b(f"Główny czujnik prądu (CT) nie podaje odczytów od {x['od']}, więc nie widać, ile dom bierze z sieci. {x['co']['pl']} Sprawdź falownik albo licznik i jego połączenie z Home Assistant.",
              f"The main current sensor (CT) hasn't been reading since {x['od']}, so I can't see how much the house takes from the grid. {x['co']['en']} Check the inverter or meter and its connection to Home Assistant.")


def pompa_zamiar(wynik: dict, chce: dict) -> dict:
    """Pompa: bez odczytu z CT nie robi zapasu ciepła, a gdy miejsca jest za mało, pracuje oszczędniej."""
    if wynik.get("pompa") and not wynik.get("stracony"):
        return {"zamiar": "oszczedzaj", "do": None, "powod": _b("ładowarka auta nie odpowiada, więc nie da się jej ograniczyć", "the car charger isn't answering, so it can't be limited")}
    if wynik.get("pompa"):
        return {"zamiar": "oszczedzaj", "do": None, "powod": _b("główny czujnik prądu nie podaje odczytów", "the main current sensor isn't reading")}
    if wynik.get("stracony") and chce.get("zamiar") == "magazynuj":
        return {"zamiar": "normalnie", "do": None, "powod": _b("główny czujnik prądu nie podaje odczytów", "the main current sensor isn't reading")}
    return chce
