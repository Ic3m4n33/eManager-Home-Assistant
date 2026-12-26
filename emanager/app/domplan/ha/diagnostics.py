"""Diagnostyka: lista kontroli z kolorem (ok / uwaga / błąd / info) i ostatnie problemy – żeby od razu było
widać, co nie działa i dlaczego, bez czytania całego dziennika.

Każda kontrola: {"stan": "ok"|"warn"|"err"|"info", "tytul": {pl, en}, "opis": {pl, en}}.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

# ESPHome i wiele integracji wysyłają wartość tylko, gdy się ZMIENI – brak zgłoszeń przy stałej wartości
# (0 W słońca w nocy, % baterii w pełnych procentach przy małej mocy) jest normalny. Ostrzegamy tylko, gdy wartość powinna się zmieniać.
POWER_ROLES = {"moc_pv", "zuzycie_domu", "moc_baterii", "moc_sieci_falownik", "moc"}
_VI_SEEN: list[bool] = []    # ostatnie porównania napięcie × prąd z czujnikiem mocy baterii (True = rozjazd)


def _spread(eids, states) -> float | None:
    """Ile sekund dzieli najstarszy i najnowszy odczyt tych czujników (None = nie wiadomo)."""
    from datetime import datetime as _dt
    ts = []
    for e in eids:
        s = (states or {}).get(e or "") or {}
        try:
            ts.append(_dt.fromisoformat(str(s.get("last_updated") or s.get("last_changed")).replace("Z", "+00:00")))
        except (TypeError, ValueError):
            return None
    return (max(ts) - min(ts)).total_seconds() if ts else None
STALE_MIN = 30             # wyraźna moc (≥ MOVING_W) bez zmian tak długo – podejrzane (duża moc zawsze „pływa”)
STALE_SOC_MIN = 60         # % baterii bez zmian, choć bateria wyraźnie ładuje / oddaje
MOVING_W = 300
INFO_WARNINGS = {"w.recorder_short", "w.cloud_hist"}       # informacja, nie problem


def _missing_forecast(txt: str, devices: list[dict]) -> dict | None:
    """„Popraw” przy brakującej prognozie słońca: urządzenie i pole, w którym wpisana jest ta encja."""
    words = txt.split()
    return next(({"urzadzenie": d.get("id"), "pole": r} for d in devices for r, e in (d.get("encje") or {}).items() if e and e in words), None)


def _b(pl: str, en: str) -> dict:
    pl = re.sub(r"(?<![\d.])(\d+)\.(\d+)(?= (?:kWh|kW|A|V|°C)\b)", r"\1,\2", pl)      # po polsku liczby z przecinkiem
    return {"pl": pl, "en": en}


def _age_min(st: dict, now: datetime) -> float | None:
    """Ile minut temu integracja ostatnio zgłosiła stan (last_reported – także bez zmiany wartości)."""
    raw = st.get("last_reported")
    if not raw:
        return None
    try:
        t = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return (now.astimezone(t.tzinfo) - t).total_seconds() / 60 if t.tzinfo else None
    except ValueError:
        return None


def lost_phones(settings: dict | None, services: list[str]) -> dict | None:
    """Telefon zaznaczony do powiadomień, którego usługi nie ma już w HA (np. po zmianie nazwy) – cicho przestałyby przychodzić."""
    from .notify import targets
    gone = [t for t in targets(settings) if t not in services] if services else []
    if not gone:
        return None
    n = ", ".join(gone)
    return {"stan": "warn", "tytul": _b("Powiadomienia", "Notifications"),
            "opis": _b(f"Nie ma już w Home Assistant: {n}. Telefon pewnie zmienił nazwę – zaznacz go ponownie w Ustawienia → Powiadomienia.",
                       f"No longer in Home Assistant: {n}. The phone was probably renamed – tick it again in Settings → Notifications."),
            "akcja": {"idz": "powiadomienia"}}


def checks(store, cfg, devices: list[dict], catalog: dict, states: dict | None, flow: dict | None,
           now: datetime) -> dict:
    out = []
    def add(s, t, o, akcja=None):
        """akcja: co naprawić od razu z Diagnostyki – {"urzadzenie": id, "pole": rola|parametr} albo {"idz": zakładka}."""
        out.append({"stan": s, "tytul": t, "opis": o, **({"akcja": akcja} if akcja else {})})
    inv_dev = next((d for d in devices if d.get("kategoria") == "falownik"), {})
    wx_dev = next((d for d in devices if d.get("kategoria") == "pogoda"), {})
    c = store.control_copy()
    mode = c.get("tryb")
    from .drivers import can_write, controller
    inv_ok = can_write(getattr(cfg, "inverter_brand", None))
    own = controller(getattr(cfg, "inverter_brand", None)) is not None    # GivEnergy, Deye, Huawei…: własny sterownik, bez „Zastosuj”
    ap = c.get("przycisk", True) and inv_ok and not own
    add("info", _b("Tryb pracy", "Mode"),
        _b("Sterowanie – eManager sam ustawia ładowanie baterii z sieci według planu, z bezpiecznikami – każdy zapis "
           "w Dzienniku zmian."
           if mode == "sterowanie" and inv_ok and own else
           "Sterowanie – eManager sam ustawia okno ładowania i prąd TOU według planu (powrót do taniego okna, w słoneczne "
           "dni wcześniejszy koniec okna), z bezpiecznikami – każdy zapis w Dzienniku zmian."
           if mode == "sterowanie" and inv_ok else
           "Sterowanie – ładowarka i ciepła woda. Tego falownika eManager nie ustawia, tylko doradza."
           if mode == "sterowanie" else
           ("Monitor" if mode == "doradca" else "Próba – eManager zapisuje w dzienniku, co by zmienił")
           + (". Ustawienia falownika zmienia tylko po „Zastosuj” i potwierdzeniu." if ap else ". Żadnych zapisów do falownika."),
           "Control – eManager sets grid charging of the battery to follow the plan itself, with safeguards – every "
           "write in the Change log."
           if mode == "sterowanie" and inv_ok and own else
           "Control – eManager sets the charge window and TOU current to follow the plan itself (back to the cheap window, "
           "an earlier end on sunny days), with safeguards – every write in the Change log."
           if mode == "sterowanie" and inv_ok else
           "Control – the EV charger and hot water. eManager doesn't set this inverter, it only advises."
           if mode == "sterowanie" else
           ("Monitor" if mode == "doradca" else "Trial – eManager logs what it would change")
           + (". Changes inverter settings only when you press Apply and confirm." if ap else ". No writes to the inverter.")))
    # zegar falownika – według niego rusza tanie ładowanie
    ck = store.clock_copy().get("stan") if hasattr(store, "clock_copy") else None
    if ck:
        from .clock import message
        if ck.get("zle"):
            add("warn", _b("Zegar falownika", "Inverter clock"), message(ck, states or {}))
        elif ck.get("zrodlo") == "zegar":
            add("ok", _b("Zegar falownika", "Inverter clock"), _b("Chodzi równo.", "Keeps the right time."))
    # zdrowie baterii podawane przez falownik / BMS (SoH)
    inv_e = getattr(cfg.entities, "inverter", None) or {}
    if inv_e.get("zdrowie_baterii") and states is not None:
        try:
            soh = float((states.get(inv_e["zdrowie_baterii"]) or {}).get("state"))
        except (TypeError, ValueError):
            soh = None
        if soh is not None:
            add("ok" if soh >= 80 else "warn", _b("Zdrowie baterii (falownik)", "Battery health (inverter)"),
                _b(f"SoH {soh:.0f}%" + ("." if soh >= 80 else " – poniżej 80%, warto sprawdzić baterię."),
                   f"SoH {soh:.0f}%" + ("." if soh >= 80 else " – below 80%; worth having the battery checked.")))
    def _val(role):
        eid = inv_e.get(role)
        if not eid or states is None:
            return None
        try:
            return float((states.get(eid) or {}).get("state"))
        except (TypeError, ValueError):
            return None
    # minimalny poziom i wymuszone ładowanie – prosto z falownika
    mn, fc = _val("min_soc_falownika"), _val("wymuszenie_soc_falownika")
    if mn is not None and 0 <= mn <= 60:
        typed = getattr(cfg, "battery_min_pct", None)
        diff = typed is not None and abs(typed - mn) >= 0.5
        fpl = f", wymuszone ładowanie {fc:.0f}%" if fc is not None else ""
        fen = f", force charge {fc:.0f}%" if fc is not None else ""
        add("info" if diff else "ok", _b("Minimalny poziom baterii", "Battery minimum level"),
            _b(f"Odczytany z falownika: {mn:.0f}%{fpl}. Plan używa tej wartości"
               + (f" (w ustawieniach wpisano {typed:.0f}% – wartość z falownika ma pierwszeństwo)." if diff else "."),
               f"Read from the inverter: {mn:.0f}%{fen}. The plan uses this value"
               + (f" (settings say {typed:.0f}% – the inverter's value wins)." if diff else ".")))
    # temperatura baterii – w zimne noce BMS zwalnia ładowanie
    # dwie baterie: liczy się ta, która jest bliżej kłopotu – zimniejsza, a przy upale cieplejsza
    tbs = [t for r in ("temperatura_baterii", "temperatura_baterii_2") if (t := _val(r)) is not None and -40 <= t <= 80]
    if tbs:
        tb = max(tbs) if min(tbs) >= 5 and max(tbs) > 45 else min(tbs)
        if tb < 0:
            st, pl, en = "warn", f"{tb:.1f} °C – poniżej zera. Bateria najpierw się ogrzewa (jeśli ma grzanie), ładowanie może być wolniejsze i nie zdążyć do końca taniego okna.", \
                f"{tb:.1f} °C – below freezing. The battery warms itself first (if it has heating); charging may be slower and not finish in the cheap window."
        elif tb < 5:
            st, pl, en = "info", f"{tb:.1f} °C – zimno, BMS może ograniczać prąd ładowania.", f"{tb:.1f} °C – cold; the BMS may limit the charge current."
        elif tb > 45:
            st, pl, en = "warn", f"{tb:.1f} °C – gorąco, warto zapewnić cień i przewiew.", f"{tb:.1f} °C – hot; shade and airflow help."
        else:
            st, pl, en = "ok", f"{tb:.1f} °C.", f"{tb:.1f} °C."
        add(st, _b("Temperatura baterii", "Battery temperature"), _b(pl, en))
    # kontrola czujnika mocy baterii: napięcie × prąd
    vb, ib = _val("napiecie_baterii"), _val("prad_baterii")
    pb = (flow or {}).get("bateria") if flow else None
    if vb and ib is not None and pb is not None and 30 <= vb <= 1000:
        va = abs(vb * ib)
        # czujniki odświeżają się w różnych chwilach (prąd co kilka s, moc co ~minutę) – przy zmiennym obciążeniu
        # jeden odczyt potrafi „rozjechać się” o 70% (18 gru: 582 W vs 149 W, chwilę później 751 = 751 W).
        # Porównujemy tylko odczyty z tej samej chwili (≤ 30 s) i ostrzegamy, gdy różnica powtórzy się 3 razy z rzędu.
        spread = _spread([inv_e.get("napiecie_baterii"), inv_e.get("prad_baterii"), inv_e.get("moc_baterii")], states)
        if va >= 300 and (spread is None or spread <= 30):
            dev = abs(abs(pb) - va) / va
            _VI_SEEN.append(dev > 0.25)
            del _VI_SEEN[:-3]
            ok = not (len(_VI_SEEN) == 3 and all(_VI_SEEN))
            add("ok" if ok else "warn", _b("Czujnik mocy baterii", "Battery power sensor"),
                _b(f"Napięcie × prąd = {va:.0f} W, czujnik mocy pokazuje {abs(pb):.0f} W"
                   + ((" – zgadza się." if dev <= 0.25 else f" – chwilowa różnica {dev * 100:.0f}% (zmienne obciążenie), sprawdzam dalej.")
                      if ok else f" – różnica {dev * 100:.0f}% w 3 kolejnych sprawdzeniach. Sprawdź, czy wybrany jest właściwy czujnik mocy baterii."),
                   f"Voltage × current = {va:.0f} W, the power sensor shows {abs(pb):.0f} W"
                   + ((" – matches." if dev <= 0.25 else f" – a momentary {dev * 100:.0f}% gap (changing load), still checking.")
                      if ok else f" – {dev * 100:.0f}% apart in 3 checks in a row. Check the right battery power sensor is selected.")),
                None if ok else ({"urzadzenie": inv_dev.get("id"), "pole": "moc_baterii"} if inv_dev else None))
    # limit BMS kontra limit falownika – kto naprawdę ogranicza ładowanie
    from .live import BMS_NEAR_FULL
    lc = _val("bms_limit_ladowania")
    if lc is not None and lc >= 0:
        vb2 = _val("napiecie_baterii")
        inv_w = getattr(cfg, "grid_charge_max_w", None) or getattr(cfg, "inverter_ac_w", None) or 3200      # to samo, co w Urządzeniach
        inv_a = inv_w / vb2 if vb2 and 20 <= vb2 <= 1000 else None
        if inv_a and lc < inv_a - 1:
            add("info", _b("Ładowanie baterii", "Battery charging"),
                _b(f"BMS pozwala teraz na {lc:.0f} A – mniej niż falownik (~{inv_a:.0f} A). Ogranicza bateria "
                   f"(zimno albo koniec ładowania). Od {BMS_NEAR_FULL:.0f}% naładowania to normalne i plan na noc tego nie liczy.",
                   f"The BMS allows {lc:.0f} A right now – less than the inverter (~{inv_a:.0f} A). The battery is the limit "
                   f"(cold or nearly full). From {BMS_NEAR_FULL:.0f}% charge this is normal and the night plan ignores it."))
        else:
            add("ok", _b("Ładowanie baterii", "Battery charging"),
                _b(f"BMS pozwala na {lc:.0f} A" + (f", falownik daje ~{inv_a:.0f} A (≈{inv_w / 1000:.1f} kW) – ogranicza falownik, nie bateria."
                                                     if inv_a else "."),
                   f"The BMS allows {lc:.0f} A" + (f"; the inverter gives ~{inv_a:.0f} A (≈{inv_w / 1000:.1f} kW) – the inverter is the limit, not the battery."
                                                     if inv_a else ".")))
    # wejścia paneli: czy któreś dochodzi do limitu prądu falownika (11 A w RHI-3K)
    pv_in = [(n, _val(f"pv{n}_prad"), _val(f"pv{n}_napiecie")) for n in (1, 2)]
    pv_in = [(n, a, v) for n, a, v in pv_in if a is not None]
    if pv_in and any(a > 0.5 for _, a, _ in pv_in):
        near = [(n, a) for n, a, _ in pv_in if a >= 10.5]
        desc_pl = " · ".join(f"PV{n} {a:.1f} A" + (f" × {v:.0f} V" if v else "") for n, a, v in pv_in)
        add("info" if near else "ok", _b("Wejścia paneli", "Solar inputs"),
            _b(desc_pl + (f". {', '.join(f'PV{n}' for n, _ in near)} przy limicie 11 A falownika – moc ponad to jest ścinana na wejściu."
                          if near else " – poniżej limitu 11 A na wejście."),
               desc_pl + (f". {', '.join(f'PV{n}' for n, _ in near)} at the inverter's 11 A limit – power above it is cut at the input."
                          if near else " – below the 11 A per-input limit.")))
    # ślad zmian: ostatnia zmiana przyciskiem – czy falownik ją przyjął
    last = next((w for w in reversed(store.writes_copy()) if w.get("zrodlo") in ("przycisk", "auto") and w.get("wynik") != "juz"), None)
    if last:
        bad = last.get("wynik") in ("blad", "niepotwierdzone")
        pend = any(r.get("stan") == "wyslane" for r in last.get("zmiany") or [])
        when = last["czas"][:16].replace("T", " ")
        add("warn" if bad else "info" if pend else "ok", _b("Ostatnia zmiana w falowniku", "Last change on the inverter"),
            _b(f"{when}: {last['opis']['pl']}" + (" – falownik jej nie potwierdził, sprawdź ustawienia." if bad
                                                 else " – sprawdzam, czy falownik ją przyjął." if pend else " – potwierdzona."),
               f"{when}: {last['opis']['en']}" + (" – the inverter didn't confirm it; check the settings." if bad
                                                 else " – checking that the inverter took it." if pend else " – confirmed.")))
    # 1) Home Assistant
    if states is None:
        add("err", _b("Połączenie z Home Assistant", "Home Assistant connection"),
            _b("Brak odpowiedzi z Home Assistant.", "No answer from Home Assistant."))
    else:
        add("ok", _b("Połączenie z Home Assistant", "Home Assistant connection"),
            _b(f"Działa – {len(states)} encji.", f"Working – {len(states)} entities."))
    # 2) ostatnie przeliczenie
    st = store.status()
    snap = store.snapshot() or {}
    hist = store.history_list()
    if st.get("blad"):
        txt = st["blad"].get("tekst")
        add("err", _b("Ostatnie przeliczenie", "Last calculation"),
            txt if isinstance(txt, dict) else _b(str(txt), str(txt)))
    elif snap.get("czas"):
        last = next((h for h in reversed(hist) if h.get("ok")), {})
        add("ok", _b("Ostatnie przeliczenie", "Last calculation"),
            _b(f"{snap['czas'][11:16]}, trwało {last.get('czas_s', '?')} s.", f"{snap['czas'][11:16]}, took {last.get('czas_s', '?')} s."))
    cut = (now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M")
    bad = [h for h in hist if not h.get("ok") and str(h.get("czas", "")) >= cut]
    if bad:
        add("warn", _b("Błędy w ostatnich 24 h", "Errors in the last 24 h"),
            _b(f"{len(bad)} nieudanych przeliczeń – szczegóły niżej.", f"{len(bad)} failed calculations – details below."),
            {"idz": "historia"})
    # 3) alarm strażnika
    if st.get("alarm"):
        add("err", _b("Strażnik baterii", "Battery watchdog"),
            _b("Bateria robi coś innego niż plan – zobacz alarm na „Teraz”.", "The battery isn't following the plan – see the alarm on Now."),
            {"idz": "teraz"})
    # 4) encje: istnieją, mają wartość, są świeże; ta sama encja w dwóch polach
    roles = catalog.get("odczyty", {})
    cats = catalog.get("kategorie", {})

    def num(s):
        try:
            return float(s.get("state"))
        except (TypeError, ValueError, AttributeError):
            return None
    if states is not None:
        for d in devices:
            fix = lambda r, d=d: {"urzadzenie": d.get("id"), "pole": r}  # noqa: E731
            lab_c = (cats.get(d.get("kategoria")) or {}).get("label") or {}
            nm = {"pl": d.get("nazwa") or lab_c.get("pl") or d.get("kategoria"), "en": d.get("nazwa") or lab_c.get("en") or d.get("kategoria")}
            name = nm["pl"]
            bp = states.get((d.get("encje") or {}).get("moc_baterii") or "")
            batt_moving = bp is not None and num(bp) is not None and abs(num(bp)) >= MOVING_W
            seen: dict = {}
            for r, eid in (d.get("encje") or {}).items():
                if not eid or r not in roles:
                    continue
                lab = roles[r]["label"]
                if eid in seen:
                    add("warn", _b(f"{nm['pl']}: ta sama encja w dwóch polach", f"{nm['en']}: same entity in two fields"),
                        _b(f"{eid} – „{seen[eid]['pl']}” i „{lab['pl']}”.", f"{eid} – '{seen[eid]['en']}' and '{lab['en']}'."), fix(r))
                seen[eid] = lab
                s = states.get(eid)
                if s is None:
                    add("err", _b(f"{nm['pl']}: brak encji", f"{nm['en']}: entity missing"),
                        _b(f"„{lab['pl']}”: {eid} nie istnieje w Home Assistant.", f"'{lab['en']}': {eid} doesn't exist in Home Assistant."), fix(r))
                    continue
                if r.startswith("osoba") and s.get("state") in ("unavailable", "unknown", None):
                    from .verify import reading
                    add("info", _b(f"{nm['pl']}: brak lokalizacji", f"{nm['en']}: no location"), reading(r, eid, states), fix(r))
                    continue
                if s.get("state") in ("unavailable", "unknown", None):
                    add("err", _b(f"{nm['pl']}: brak odczytu", f"{nm['en']}: no reading"),
                        _b(f"„{lab['pl']}”: {eid} = {s.get('state')}.", f"'{lab['en']}': {eid} = {s.get('state')}."), fix(r))
                    continue
                age, v = _age_min(s, now), num(s)
                stuck = age is not None and (
                    (r in POWER_ROLES and v is not None and abs(v) >= MOVING_W and age > STALE_MIN) or    # duża moc bez zmian
                    # (mała stała moc, np. ~100 W zużycia własnego falownika w nocy, może nie zmieniać się długo – to normalne)
                    (r == "bateria_procent" and batt_moving and age > STALE_SOC_MIN))                      # bateria pracuje, % stoi
                if stuck:
                    add("warn", _b(f"{nm['pl']}: odczyt się nie zmienia", f"{nm['en']}: reading isn't changing"),
                        _b(f"„{lab['pl']}”: {eid} pokazuje {s.get('state')} bez zmian od {age:.0f} min, choć powinien się zmieniać.",
                           f"'{lab['en']}': {eid} has shown {s.get('state')} for {age:.0f} min although it should be changing."), fix(r))
    # 5) liczniki i status falownika
    inv = (cfg.entities.inverter or {}) if cfg is not None else {}
    if not (inv.get("energia_import_dzis") and inv.get("energia_eksport_dzis")):
        add("info", _b("Liczniki energii", "Energy meters"),
            _b("Nie podłączone – koszt liczony z modelu (zwykle 5–10% za mało).",
               "Not connected – cost is worked out from a model (usually 5–10% low)."),
            {"urzadzenie": inv_dev.get("id"), "pole": "energia_import_dzis"} if inv_dev else None)
    if not inv.get("status_falownika"):
        add("info", _b("Status falownika", "Inverter status"),
            _b("Nie podłączony – eManager widzi tylko zachowanie baterii, nie komunikaty falownika.",
               "Not connected – eManager only sees how the battery behaves, not the inverter's messages."),
            {"urzadzenie": inv_dev.get("id"), "pole": "status_falownika"} if inv_dev else None)
    # 6) bilans czujników mocy
    bal = (flow or {}).get("bilans")
    if bal:
        add("ok" if bal.get("ok") else "warn", _b("Bilans czujników mocy", "Power sensor balance"),
            _b(f"Słońce + sieć − dom − bateria = {bal.get('roznica_w')} W.", f"Solar + grid − home − battery = {bal.get('roznica_w')} W."), None if bal.get("ok") or not inv_dev else {"urzadzenie": inv_dev.get("id"), "pole": "moc_baterii"})
    # 6b) ostatnie nocne ładowanie i ładowania wymuszone (np. falownik ratuje baterię przy 15% – w drogiej taryfie)
    lad = snap.get("ladowanie") or {}
    noc = lad.get("noc")
    if noc:
        full, kw, typ = noc.get("pelna_o"), noc.get("moc_kw"), lad.get("typowa_moc_kw")
        slow = kw is not None and typ is not None and kw < 0.8 * typ
        # niepełna bateria to NIE błąd: plan często ładuje częściowo albo kończy okno wcześniej (słońce jutro);
        # ostrzegamy tylko, gdy ładowanie szło wolniej niż zwykle (18 gru: „Tylko 92%” po celowym końcu o 05:30)
        pk, pko = noc.get("szczyt_proc"), noc.get("szczyt_o")
        top_pl = f"najwyżej {pk:.0f}% o {pko}, " if pk is not None and not full and pk > noc.get("koniec_proc", 0) + 1 else ""
        top_en = f"at most {pk:.0f}% at {pko}, " if top_pl else ""
        add("warn" if slow else "ok", _b("Ostatnie nocne ładowanie", "Last night's charging"),
            _b((f"Pełna o {full}" if full else f"{top_pl}{noc.get('koniec_proc', 0):.0f}% na koniec taniego okna")
               + (f", {kw:.1f} kW" if kw else "") + (f" – wolniej niż zwykle ({typ:.1f} kW)" if slow else "") + ".",
               (f"Full at {full}" if full else f"{top_en}{noc.get('koniec_proc', 0):.0f}% at the end of the cheap window")
               + (f", {kw:.1f} kW" if kw else "") + (f" – slower than usual ({typ:.1f} kW)" if slow else "") + "."))
    forced = lad.get("wymuszone") or []
    if forced:
        kwh, cost = sum(f["kwh"] for f in forced), sum(f["koszt_p"] for f in forced)
        from ..i18n import money as _m
        add("warn", _b("Ładowanie wymuszone", "Forced charging"),
            _b(f"W ostatnich 24 h falownik ładował baterię z sieci poza tanim oknem: {kwh:.1f} kWh ≈ {_m(cost)} "
               f"(bateria spadła do progu wymuszonego ładowania).",
               f"In the last 24 h the inverter charged the battery from the grid outside the cheap window: {kwh:.1f} kWh ≈ {_m(cost)} "
               f"(the battery dropped to its force-charge level)."),
            {"urzadzenie": inv_dev.get("id"), "pole": "p_min_bateria_proc"} if inv_dev else None)
    # 7) pojemność baterii
    cap = snap.get("pojemnosc_wykryta") or {}
    if cfg is not None and cap.get("kwh") and abs(cap["kwh"] - cfg.battery_kwh) / max(cfg.battery_kwh, 0.1) > 0.1:
        add("warn", _b("Pojemność baterii", "Battery capacity"),
            _b(f"Zmierzona {cap['kwh']:.1f} kWh, ustawiona {cfg.battery_kwh:.1f} kWh.",
               f"Measured {cap['kwh']:.1f} kWh, set to {cfg.battery_kwh:.1f} kWh."),
            {"urzadzenie": inv_dev.get("id"), "pole": "p_pojemnosc_baterii_kwh"} if inv_dev else None)
    # 8) ostrzeżenia z ostatniego przeliczenia (np. prognoza słońca)
    w, keys = snap.get("ostrzezenia") or {}, snap.get("ostrzezenia_klucze") or []
    for i, txt in enumerate((w.get("pl") or []) if isinstance(w, dict) else []):
        info = i < len(keys) and keys[i] in INFO_WARNINGS
        k = keys[i] if i < len(keys) else ""
        act = ({"urzadzenie": wx_dev.get("id"), "pole": "temperatura_zewnetrzna"} if k == "w.no_temp" and wx_dev else
               {"urzadzenie": inv_dev.get("id"), "pole": "bateria_procent"} if k.startswith("w.soc") and inv_dev else
               _missing_forecast(txt, devices) if k == "w.solcast_missing" else None)
        add("info" if info else "warn", _b("Informacja" if info else "Uwaga do planu", "Information" if info else "Plan note"),
            _b(txt, (w.get("en") or [txt])[i] if i < len(w.get("en") or []) else txt), act)
    order = {"err": 0, "warn": 1, "info": 2, "ok": 3}
    out.sort(key=lambda x: order[x["stan"]])
    # ostatnie problemy: nieudane przeliczenia (7 dni) i błędy z dziennika
    cut7 = (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M")
    problems = [{"czas": h.get("czas"), "tekst": h.get("blad")} for h in hist if not h.get("ok") and str(h.get("czas", "")) >= cut7]
    problems += [{"czas": x.get("czas"), "tekst": x.get("tekst")} for x in store.log_list(300) if x.get("blad")]
    problems.sort(key=lambda x: str(x["czas"]), reverse=True)
    return {"kontrole": out, "problemy": problems[:40]}
