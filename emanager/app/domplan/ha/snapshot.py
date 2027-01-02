"""Zamienia wynik przebiegu (LiveResult) na prosty JSON dla interfejsu (GUI).

Interfejs dostaje tylko liczby i klucze (np. stan „charge”) – teksty dla ludzi
składa sam, po polsku albo po angielsku. Powody decyzji przychodzą już gotowe
(z i18n), żeby GUI, dziennik i czujnik HA mówiły dokładnie to samo.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from ..i18n import currency as _currency
from ..i18n import name, reason_text
from ..i18n import t as tx
from .adapter import in_window
from .live import next_change_text, shown_state

VERSION = "0.39.10"
LANGS = ("pl", "en")


def bi(fn) -> dict:
    """Ten sam tekst w obu językach: {"pl": ..., "en": ...} – interfejs przełącza język bez przeliczania."""
    return {lg: fn(lg) for lg in LANGS}


def _hm(t: time | None) -> str | None:
    return t.strftime("%H:%M") if t else None


def _reports(res, cfg, store) -> dict | None:
    """Zapisz dzisiejsze statystyki na stałe i zbuduj raporty (historia, miesiące, bateria, panele, ciepło)."""
    from . import reports as RP
    days = getattr(res, "days_stats", None) or []
    since = getattr(cfg, "battery_since", None)
    if since:          # dni sprzed wymiany baterii: zapisane liczby zostają (stara pojemność), nie nadpisujemy
        days = [d for d in days if d.get("data", "") >= since]
    if store is not None:
        store.record_halves(RP.halves(getattr(res, "actual", None), getattr(res, "soc_hist", None), getattr(res, "meter", None), getattr(res, "osobno", None)))
        cap = getattr(res, "capacity_found", None)
        extra = {res.now.strftime("%Y-%m-%d"): {"pojemnosc_kwh": cap["kwh"], **({"sprawnosc": cap["sprawnosc"], "sprawnosc_n": min(cap["zdarzenia_lad"], cap["zdarzenia_rozl"])}
                                                                                             if cap.get("sprawnosc") else {})}} \
            if cap and cap.get("zrodlo") == "pomiary" else {}
        from .capacity import OWN_DAYS
        if (own := getattr(res, "own_w", None)) is not None:
            extra.setdefault(res.now.strftime("%Y-%m-%d"), {}).update(wlasne_w=own, wlasne_n=OWN_DAYS)
        store.record_days(days, extra)
        all_days = store.days_copy()
    else:
        all_days = {d["data"]: d for d in days}
    try:
        return RP.build(all_days, cfg, res.now.date(), getattr(res, "actual", None), getattr(res, "soc_hist", None))
    except Exception:  # noqa: BLE001 – raporty nie mogą zatrzymać planu
        return None


def _days_before_change(res, cfg, store) -> list:
    """Ostatnie dni do karty „7 dni”. Dni sprzed wymiany baterii – liczby zapisane wtedy (ze starą pojemnością),
    nie przeliczone na nowo z nową pojemnością."""
    days = getattr(res, "days_stats", None) or []
    since = getattr(cfg, "battery_since", None)
    if not since or store is None:
        return days
    stored = store.days_copy()
    return [dict(stored[d["data"]], data=d["data"]) if d.get("data", "") < since and d.get("data") in stored else d
            for d in days if d.get("data", "") >= since or d.get("data") in stored]


def _week(res, cfg, store) -> list:
    """7 pełnych dni przed dzisiejszym do poniedziałkowego powiadomienia (karta „7 dni” liczy dzisiejszy jako siódmy).
    Dni z zapisanej historii; koszt z opłatą stałą, tak jak na karcie."""
    saved = store.days_copy() if store is not None else {d["data"]: d for d in getattr(res, "days_stats", None) or []}
    days = [(res.now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7, 0, -1)]
    return [{**saved[d], "data": d, "koszt_p": round(saved[d]["koszt_p"] + (cfg.standing_pence or 0), 1)}
            for d in days if (saved.get(d) or {}).get("koszt_p") is not None]


def _band(res, i, k):
    """Zakres słońca dla półgodziny: pasmo Solcast albo wyuczony rozrzut (None, gdy brak)."""
    b = getattr(res, "pv_band", None)
    if b and i < len(b[k]) and b[k][i] is not None:
        return round(b[k][i], 3)
    return None


def _grade(rel: float | None) -> str | None:
    """Ocena prognozy słowami (do GUI): błąd względny → bardzo dobra / dobra / przeciętna / słaba."""
    if rel is None:
        return None
    return "bardzo_dobra" if rel < 0.15 else "dobra" if rel < 0.30 else "przecietna" if rel < 0.5 else "slaba"


def _usage(act, now) -> dict | None:
    """„Twoje zużycie” dla zakładki Nauka: dziś godzina po godzinie kontra typowy dzień tego samego rodzaju
    (roboczy / wolny – weekend i święta), oraz ostatnie pełne dni. Z prawdziwych pomiarów (ostatnie ~8 dni)."""
    from ..holidays_uk import is_day_off
    dh: dict = {}
    for t, zu, _pv in act or []:
        if zu is None:
            continue
        key = (t.date(), t.hour)
        dh[key] = dh.get(key, 0.0) + zu
    if not dh:
        return None
    today = now.date()
    per_day: dict = {}
    for (d, h), v in dh.items():
        per_day.setdefault(d, {})[h] = v
    full = {d: hs for d, hs in per_day.items() if d != today and len(hs) >= 22}     # prawie pełne doby
    typ_today = "wolny" if is_day_off(today) else "roboczy"

    def profile(kind):
        days = [hs for d, hs in full.items() if ("wolny" if is_day_off(d) else "roboczy") == kind]
        if not days:
            days = list(full.values())
        return [round(sum(hs.get(h, 0.0) for hs in days) / len(days), 3) if days else None for h in range(24)]

    typical = profile(typ_today)
    today_h = [round(per_day.get(today, {}).get(h, 0.0), 3) if h <= now.hour else None for h in range(24)]
    so_far = sum(v for v in today_h if v is not None)
    typ_so_far = sum(typical[h] for h in range(now.hour + 1)) if typical[0] is not None else None
    days = [{"data": d.isoformat(), "kwh": round(sum(hs.values()), 1), "wolny": is_day_off(d)} for d, hs in sorted(full.items())]
    avg = lambda xs: round(sum(xs) / len(xs), 1) if xs else None
    return {"dzis_h": today_h, "typowy_h": typical, "rodzaj": typ_today, "dzis_kwh": round(so_far, 1),
            "typowo_do_teraz_kwh": round(typ_so_far, 1) if typ_so_far is not None else None,
            "typowy_dzien_kwh": round(sum(typical), 1) if typical[0] is not None else None,
            "dni": days[-8:], "sr_robocze": avg([x["kwh"] for x in days if not x["wolny"]]),
            "sr_wolne": avg([x["kwh"] for x in days if x["wolny"]]),
            "szczyt_h": max(range(24), key=lambda h: typical[h] or 0) if typical[0] is not None else None}


def build(res, cfg, store=None, run_seconds: float | None = None) -> dict:
    L = cfg.lang
    d = res.decision
    cap = cfg.battery_kwh
    win = res.cheap_window or cfg.cheap_window

    # ---- plan na 48 h (odegrany na prognozie typowej) ----
    plan, auto = [], getattr(res, "auto_plan", None) or {}
    inne, wszystkie = getattr(res, "auto_plany", None) or {}, {}
    for a in (auto, *inne.values()):
        for k, v in (a.get("sloty") or {}).items():
            wszystkie[k] = round(wszystkie.get(k, 0) + v[0], 3)
    for i, p in enumerate(res.played):
        s = p.slot
        plan.append({
            "t": s.start.strftime("%Y-%m-%dT%H:%M"),
            "stan": shown_state(p), **({"zapas": True} if p.reserve and p.soc_end_kwh - p.soc_start_kwh < 0.01 else {}),
            "bateria": round(100 * p.soc_end_kwh / cap, 1),
            "import": round(p.import_kwh, 3), "eksport": round(p.export_kwh, 3),
            "pv": round(s.pv_kwh, 3), "zu": round(s.load_kwh, 3),
            "pv_lo": _band(res, i, 0), "pv_hi": _band(res, i, 1),
            "zu_lo": round(res.band_lo[i], 3) if i < len(res.band_lo) else None,
            "zu_hi": round(res.band_hi[i], 3) if i < len(res.band_hi) else None,
            "cena": round(s.import_p, 2), "cena_eks": round(s.export_p, 2), **({"bonus": round(s.bonus_p, 2)} if s.bonus_p else {}),
            "tanie": in_window(s.start.time(), *win),
            **({"auto": wszystkie[k]} if (k := s.start.strftime("%Y-%m-%dT%H:%M")) in wszystkie else {}),
        })

    # ---- opcje i warianty pogody ----
    opcje = [{"klucz": e.key, "nazwa": bi(lambda lg, k=e.key: name(k, lg)), "oczekiwany_p": round(e.expected, 1),
              "najgorszy_p": round(e.worst, 1), "zapisy_p": round(e.writes_p, 1),
              "zuzycie_baterii_p": round(getattr(e, "wear_p", 0.0), 1), "przyszlosci": getattr(e, "futures", 0),
              "siec_kwh": round(e.grid_charge_kwh, 1), "wybrana": e.key == d.chosen.key, "pochmurno_p": round(e.costs["dull"], 1),
              "noc_proc": (getattr(res, "options_how", {}).get(e.key) or {}).get("noc_proc"),
              "jak": [{"co": bi(lambda lg, w=w: tx(w, lg)), "teraz": cur, "powinno": want}
                      for w, cur, want in (getattr(res, "options_how", {}).get(e.key) or {}).get("zmiany", [])]}
             for e in d.evaluations]
    how = getattr(res, "podejscia", None) or {}
    podejscia = [{"klucz": m, "opcja": c.key, "oczekiwany_p": round(e.expected, 1), "najgorszy_p": round(e.worst, 1), "pochmurno_p": round(e.costs["dull"], 1), "zapisy_p": round(e.writes_p, 1),
                  "wybrane": m == res.risk_used, "noc_proc": (how.get(m) or {}).get("noc_proc"),
                  "jak": [{"co": bi(lambda lg, w=w: tx(w, lg)), "teraz": cur, "powinno": want} for w, cur, want in (how.get(m) or {}).get("zmiany", [])]}
                 for m, (c, e, _) in getattr(d, "modes", {}).items()]
    warianty = [{"klucz": sc.key, "nazwa": bi(lambda lg, k=sc.key: name(k, lg)), "waga": round(sc.weight, 2),
                 "pv_kwh": round(sc.pv_kwh, 1), "zu_kwh": round(sc.load_kwh, 1)} for sc in d.scenarios]

    # ---- jakość prognoz (test na ostatnich 7 dniach) ----
    act = res.actual
    zu_vals = [a[1] for a in act if a[1] is not None]
    pv_vals = [a[2] for a in act if a[2] is not None and a[2] > 0.01]
    mean = {"load": (sum(zu_vals) / len(zu_vals)) if zu_vals else None,
            "solar": (sum(pv_vals) / len(pv_vals)) if pv_vals else None}
    prognozy = {}
    for k, (metoda, mae, unit) in res.forecast_methods.items():
        if k == "oil" and not cfg.entities.oil_litres:
            continue                                       # dom bez oleju nie ogląda pustego wiersza
        rel = (mae / mean[k]) if mae is not None and k in mean and mean[k] else None
        prognozy[k] = {"nazwa": bi(lambda lg, k=k: name(k, lg)), "metoda": bi(lambda lg, m=metoda: m[lg] if isinstance(m, dict) else tx(m, lg)), "blad": round(mae, 3) if (unit and mae is not None) else None,
                       "jednostka": unit, "blad_proc": round(100 * rel) if rel is not None else None,
                       "ocena": _grade(rel) if k != "oil" else None}

    # ---- prognoza vs rzeczywistość (z archiwum prognoz „na dzień przed”) ----
    porownanie = {"dni": [], "dzis": []}
    if store is not None:
        # archiwum: SUROWA prognoza (przed korektami z nauki) – tylko z nią nauka jest uczciwa
        store.archive_forecasts(res.raw_fc or [(p.slot.start, p.slot.pv_kwh, p.slot.load_kwh) for p in res.played[:48]], res.now)
        store.remember_days(getattr(getattr(res, "learned", None), "days", None))
        arch = store.forecasts_copy()
        by_day: dict[str, list] = {}
        for t, zu, pv in act:
            k = t.strftime("%Y-%m-%dT%H:%M")
            f = arch.get(k)
            if f is None or zu is None or pv is None:
                continue
            by_day.setdefault(t.strftime("%Y-%m-%d"), []).append((t, f, zu, pv))
        today = res.now.strftime("%Y-%m-%d")
        # korekta z nauki (błąd zużycia per godzina) – żeby pokazać „nauczone" vs „przewidziane" vs „realne”
        lrn = getattr(res, "learned", None)
        _bias = lrn.load_bias if (lrn is not None and getattr(lrn, "load_active", False)) else None
        for day in sorted(by_day):
            rows = by_day[day]
            if day == today:
                porownanie["dzis"] = [{"t": t.strftime("%H:%M"), "pv_prog": f["pv"], "pv": round(pv, 3),
                                       "zu_prog": f["zu"], "zu": round(zu, 3)} for t, f, zu, pv in rows]
            elif len(rows) >= 40:                       # tylko prawie pełne doby
                porownanie["dni"].append({
                    "data": day,
                    "pv_prog": round(sum(f["pv"] for _, f, _, _ in rows), 1), "pv": round(sum(r[3] for r in rows), 1),
                    "zu_prog": round(sum(f["zu"] for _, f, _, _ in rows), 1), "zu": round(sum(r[2] for r in rows), 1),
                    "zu_nauka": round(sum(max(0.02, f["zu"] + _bias[t.hour]) for t, f, _, _ in rows), 1) if _bias else None})
        porownanie["dni"] = porownanie["dni"][-14:]

    from . import heating as HE
    dev_list = (store.devices_copy() or {}).get("dodatkowe", []) if store is not None else []
    it = res.intent
    later = getattr(res, "later", None)
    if later and store is not None:                       # 0 A z tej nocy znika zaraz po taniej taryfie, a nie na 14 godzin przed następną
        from .zatrzymanie import kiedy_wroci
        later = {**later, "od": kiedy_wroci(store, cfg, res.now, [c.what for c in later["zmiany"]], later["czas"]) or later["od"]}
    by = {e.key: e for e in d.evaluations}
    return {
        "wersja": VERSION, "jezyk": L, "tryb": "doradca",
        "czas": res.now.strftime("%Y-%m-%dT%H:%M"),
        "czas_s": round(run_seconds, 1) if run_seconds is not None else None,
        "teraz": {"stan": it.state.value, "cel": it.target_pct,
                  "do": it.until.strftime("%H:%M") if it.until else None,
                  "bateria": round(res.soc_pct, 1), "falownik": res.state_now.value,
                  "status_falownika": getattr(res, "inverter_status", None)},
        "decyzja": {"klucz": d.chosen.key, "nazwa": bi(lambda lg: name(d.chosen.key, lg)),
                    "powody": bi(lambda lg: [reason_text(k, v, lg) for k, v in d.reasons]),
                    "powody_klucze": [k for k, _ in d.reasons],
                    "opcje": opcje, "podejscia": podejscia, "warianty": warianty,
                    "obecne_p": round(by["current_settings"].expected, 1) if "current_settings" in by else None},
        "sprzedaz": getattr(res, "sale", None),
        "zamiary": getattr(res, "intents", None),
        "octopus": getattr(res, "octopus", None), "axle": getattr(res, "axle", None), "burza": getattr(res, "storm", None),
        "ceny_prognoza": getattr(res, "price_fc", None),
        "auto_plan": {k: v for k, v in auto.items() if k != "sloty"} or None,
        "nadmiar": getattr(res, "nadmiar", None),
        "auto_plany": {i: {k: v for k, v in a.items() if k != "sloty"} for i, a in inne.items()},
        "pompa_plan": getattr(res, "pump_plan", None),
        "okna_zyczenie": bool(getattr(res, "okna_zyczenie", False)),
        "za_planem": bool(getattr(res, "za_planem", False)),
        "zwykle_okno": cfg.cheap_window[0] != cfg.cheap_window[1],      # jest do czego wrócić po pętli
        "kilka_por": bool(getattr(res, "kilka_por", False)),
        "okna_toczone": bool(getattr(res, "okna_toczone", False)),
        "wymagane": bool(getattr(d, "must", False)),       # zmiana potrzebna przez zapas wybranego podejścia, choć kosztuje
        "oszczednosc_p": None if res.savings_p is None else round(res.savings_p, 1),
        "zmiany": [{"klucz": c.what, "co": bi(lambda lg, w=c.what: tx(w, lg)), "encja": c.entity, "teraz": c.current, "powinno": c.wanted}
                   for c in res.changes if c.needed],
        "nastepna_zmiana": bi(lambda lg: next_change_text(res.next_change_data, lg)) if res.next_change_data else None,
        "ustawienia_falownika": getattr(res, "inv_settings", None),
        # doradca: co ustawić w falowniku ZAWCZASU (np. przed snem), żeby noc poszła zgodnie z planem
        "zmiany_przed": {"czas": res.ahead_at.strftime("%Y-%m-%dT%H:%M"),
                         "zmiany": [{"klucz": c.what, "co": bi(lambda lg, w=c.what: tx(w, lg)), "encja": c.entity, "teraz": c.current, "powinno": c.wanted}
                                    for c in res.ahead_changes]} if getattr(res, "ahead_at", None) else None,
        # to samo, ale do terminu jest jeszcze daleko: kiedy eManager się tym zajmie („od”) i na kiedy to potrzebne („czas”)
        "pozniej": {"od": later["od"].strftime("%Y-%m-%dT%H:%M"), "czas": later["czas"].strftime("%Y-%m-%dT%H:%M"),
                    "zmiany": [{"klucz": c.what, "co": bi(lambda lg, w=c.what: tx(w, lg)), "encja": c.entity, "teraz": c.current, "powinno": c.wanted}
                               for c in later["zmiany"]]} if later else None,
        "dzis": {"pv_kwh": round(res.pv_today_kwh, 1), "zu_kwh": round(res.load_today_kwh, 1)},
        "ciepla_woda": [{"zrodlo": k, "nazwa": bi(lambda lg, k=k: tx("heat." + k, lg)), "kwh": round(v, 1)}
                        for k, v in res.heat_plan.items()],
        "ciepla_woda_ster": getattr(res, "water_control", None),   # Sterowanie Eddi: czy prognoza pozwala oddać nadwyżkę na wodę
        "olej_dni": None if res.oil_days_left is None else round(res.oil_days_left, 1),
        "olej_litry": getattr(res, "oil_now", None), "olej_dni_danych": getattr(res, "oil_days_n", 0),
        "olej_polaczony": bool(cfg.entities.oil_litres),
        "pojemnosc_wykryta": getattr(res, "capacity_found", None),
        "dom_szczyt_w": getattr(res, "dom_szczyt_w", None),
        "ladowanie": getattr(res, "charge_report", None),          # ostatnia noc + wymuszone ładowania (poranne sprawdzenie)
        # ostatnie dni: koszt z opłatą stałą – tak jak na rachunku i w „Koszt prądu dzisiaj”
        "dni": [dict(d, koszt_p=round(d["koszt_p"] + (cfg.standing_pence or 0), 1)) if d.get("koszt_p") is not None else d
                for d in _days_before_change(res, cfg, store)],
        "raporty": _reports(res, cfg, store),
        "tydzien": _week(res, cfg, store),                         # po _reports: ono zapisuje ostatnie dni w historii
        "prognozy": prognozy,
        "porownanie": porownanie,
        "ogrzewanie": HE.overview(getattr(res, "heat_states", {}), dev_list),
        "uzycie": _usage(act, res.now),
        "obwody": o if (o := getattr(res, "obwody", None)) and "ostrzezenia" in o else None,      # ostrzeżenia obwodów i podwójne liczenie
        "falownik_teraz": getattr(res, "inverter_view", None),
        "ostrzezenia": bi(lambda lg: [tx(k, lg, **v) for k, v in res.warning_keys]),
        "ostrzezenia_klucze": [k for k, _ in res.warning_keys],        # do diagnostyki: informacja czy uwaga
        "noc": res.night,
        "nauka": res.learned.to_dict() if res.learned is not None else None,
        "zrodla_pv": getattr(res, "pv_sources", None) or [],
        "koszt_dzis": getattr(res, "today_cost", None),
        "zapisy": {"potrzebne": sum(1 for c in res.changes if c.needed),
                   "pominiete": [bi(lambda lg, k=k: tx(k, lg)) for k in dict.fromkeys(res.avoided_writes)]},
        "ryzyko": {"ustawienie": cfg.risk, "uzyte": res.risk_used},
        "powtorka": store.replay_copy() if store is not None else None,
        "plan": plan,
        "ustawienia": {
            "bateria_kwh": cap, "pv_kwp": cfg.pv_kwp, "ryzyko": cfg.risk, "dni_historii": cfg.history_days,
            "tanie_okno": [_hm(win[0]), _hm(win[1])],
            "taryfa": [{"od": _hm(r.start), "do": _hm(r.end), "pensy": r.pence,
                        **({"dni": r.days} if r.days != "all" else {}), **({"miesiace": list(r.months)} if r.months else {})}
                       for r in cfg.tariff.import_rates],
            "eksport_pensy": cfg.tariff.export_pence,
            "waluta": _currency(getattr(cfg, "currency", "GBP")),
            "encje": {k: v for k, v in {
                "bateria": cfg.entities.soc, "moc_pv": cfg.entities.pv_power, "zuzycie": cfg.entities.load_power,
                "pogoda": cfg.entities.weather, "temperatura": cfg.entities.outdoor_temp,
                "olej": cfg.entities.oil_litres, "solcast_dzis": cfg.entities.solcast_today,
                "solcast_jutro": cfg.entities.solcast_tomorrow, "solcast_dzien_3": cfg.entities.solcast_day3}.items() if v},
            "falownik": dict(cfg.entities.inverter or {}),
        },
    }


def history_entry(res, snap: dict, seconds: float) -> dict:
    return {"czas": snap["czas"], "ok": True, "stan": snap["teraz"]["stan"], "decyzja": snap["decyzja"]["nazwa"],   # {pl, en}
            "oszczednosc_p": snap["oszczednosc_p"], "bateria": snap["teraz"]["bateria"], "czas_s": round(seconds, 1),
            "zmiany": len(snap["zmiany"])}


def error_entry(text, seconds: float) -> dict:
    """text: zwykły napis albo {"pl": ..., "en": ...} (błędy eManager mają oba języki)."""
    cut = {k: v[:300] for k, v in text.items()} if isinstance(text, dict) else str(text)[:300]
    return {"czas": datetime.now().strftime("%Y-%m-%dT%H:%M"), "ok": False, "blad": cut, "czas_s": round(seconds, 1)}
