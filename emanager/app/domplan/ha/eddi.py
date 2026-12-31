"""Sterowanie grzałką ciepłej wody (myenergi Eddi) w trybie Sterowanie – krok strażnika co minutę.

Pomysł (inteligentne, bezpieczne): nadwyżkę słońca chcą i bateria, i grzałka. Na żywo, na średnich z ostatnich
minut (zużycie domu, pobór/oddawanie do sieci, bateria, słońce): „Normal”, gdy bateria ≥95% i przez 5 min oddajesz
średnio ≥400 W ZE SŁOŃCA (nigdy <150 W; prąd z baterii się nie liczy, a gdy eManager z niej sprzedaje, grzałka stoi); „Stopped”, gdy przez 3 min średnio idzie >300 W z sieci albo grzałka grzeje z baterii
(potem 15 min przerwy), bateria spadnie <90% albo słońce przez 10 min jest poniżej zużycia domu. Filtry przeciw
włączaniu/wyłączaniu co chwilę: min. 20 min grzania, min. 10 min przerwy, najwyżej 4 przełączenia na godzinę.
Dalej: Bateria jest cenniejsza
(wodę da się zagrzać tanim prądem w nocy albo olejem), więc domyślnie najpierw ma się naładować bateria.
Dopiero gdy prognoza jest OPTYMISTYCZNA – plan przewiduje, że bateria dojdzie prawie do pełna i i tak
zostanie nadwyżka słońca – pozwalamy grzałce brać słońce na wodę (inaczej ta nadwyżka poszłaby w eksport
po ~10 p). To decyzja mózgu (ten sam zespół prognoz co reszta planu), nie sztywny próg.

Sterowanie = przełączanie encji trybu select.*_operating_mode:
  • „Normal” (albo pierwsza opcja dywersji) – grzałka bierze nadwyżkę słońca,
  • „Stopped” – nie bierze; bateria ładuje się pierwsza.
Przełączamy TYLKO przy zmianie decyzji (zwykle 1–2 razy dziennie) – minimum zapisów. Próba: ta sama decyzja,
tylko wpis do dziennika, bez zapisu. Grzałka to nie falownik – te zapisy nie zużywają pamięci EEPROM falownika.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import bezpiecznik as BC
from . import tryby as TR
from .adapter import in_window
from .data import _num, pct
from .ev import _entry          # ten sam format wpisu do śladu „Zmiany”
from .flow import bez_slonca, noc, solar_surplus_w, temperature

# Nazwy opcji trybu Eddi w różnych wersjach integracji (bierzemy pierwszą, która pasuje do odczytanych opcji)
ON_OPTIONS = ("Normal", "On", "Boost", "Auto")
OFF_OPTIONS = ("Stopped", "Stop", "Off")
NEAR_FULL_LIVE = 95        # grzałkę włączamy dopiero, gdy bateria naprawdę jest już blisko pełna (%)

# Na żywo (co minutę), na MEDIANACH z ostatnich minut – nie na pojedynczym odczycie (czajnik czy chmura na chwilę
# nic nie przełączają). eManager sam patrzy na zużycie domu, pobór i oddawanie do sieci, słońce i baterię:
EXPORT_ON_W = 400          # włącz „Normal”: zwykle (mediana) oddajesz do sieci co najmniej tyle (to dostanie grzałka)…
EXPORT_MIN_W = 150         # …i przez cały ten czas oddawanie nie spadło poniżej tego (stała nadwyżka, nie skok)
ON_WIN = 5                 # …w oknie tylu minut
IMPORT_OFF_W = 300         # zatrzymaj: zwykle (mediana) z sieci idzie więcej niż tyle…
OFF_WIN = 3                # …w oknie tylu minut
BATT_OFF_W = 300           # zatrzymaj: bateria średnio się rozładowuje o tyle, a grzałka grzeje – czyli woda z baterii
SUN_OFF_W = 250            # zatrzymaj: słońce ponad zużycie domu (bez grzałki) średnio poniżej tego…
SUN_WIN = 10               # …w oknie tylu minut (po minimalnym czasie grzania)
SOC_OFF = 90               # zatrzymaj, gdy bateria spadnie poniżej tego % (histereza względem 95%)
COOLDOWN_MIN = 15          # po zatrzymaniu przez pobór z sieci / z baterii – tyle minut przerwy
BACK_MIN, BACK_W, BACK_H = 5, 800, 6   # po przelotnej chmurze wraca już po tylu minutach, gdy przez 3 min do sieci równo idzie
                           # co najmniej tyle W; w taki dzień wolno do 6 przełączeń na godzinę
MIN_ON_MIN = 20            # raz włączona grzeje co najmniej tyle (chyba że pobór z sieci, z baterii albo bateria <90%)
MIN_OFF_MIN = 10           # raz zatrzymana stoi co najmniej tyle, zanim znów się włączy
BRAK_S = 300                # po tylu sekundach bez odpowiedzi Eddi karta mówi o braku połączenia
MAX_SWITCH_H = 4           # najwyżej tyle przełączeń na godzinę – potem trzymamy stan (zabezpieczenie przed „pętlą”)
KEEP_MIN = 30              # ile minut próbek trzymamy w pamięci
TEMP_MIN, TEMP_HIST = 50.0, 3.0   # Komfort: cel nocnego dogrzewania (°C) i o ile woda musi być chłodniejsza, żeby zacząć
BOOST_MIN = 30             # dogrzewamy po tyle minut i sprawdzamy temperaturę
SALE_WAIT_MIN = 3          # tyle minut sprzedaż z baterii czeka, aż grzałka potwierdzi zatrzymanie


def _mem(store) -> dict:
    """Liczniki czasu warunków i przełączeń – w pamięci dodatku (po restarcie liczymy od nowa, bezpiecznie)."""
    m = getattr(store, "_eddi_live", None)
    if m is None:
        m = {}
        try:
            setattr(store, "_eddi_live", m)
        except AttributeError:
            pass
    return m


def live_view(flow: dict | None, devices: list[dict], d: dict) -> dict:
    """Jedna próbka: słońce, dom BEZ grzałki, sieć (+ pobór / − oddawanie), bateria (+ ładowanie), grzałka – W."""
    f = flow or {}
    pv, home, grid, batt = _num(f.get("pv")), _num(f.get("dom")), _num(f.get("siec")), _num(f.get("bateria"))
    heater = 0.0
    for x in f.get("urzadzenia") or []:                   # moc samej grzałki (zużycie domu ją zawiera)
        if x.get("id") == d.get("id") or x.get("kategoria") == "ciepla_woda":
            heater = max(heater, _num(x.get("w")) or 0.0)
    house = None if home is None else max(0.0, home - heater)
    return {"pv": pv, "dom": house, "siec": grid if f.get("siec_znana", True) else None,
            "bateria": batt if f.get("bateria_znana", True) else None, "grzalka": heater,
            "nadwyzka_w": None if pv is None or house is None else pv - house, "siec_w": grid, "bez": bez_slonca(flow),
            "eksport": solar_surplus_w(flow) if flow else None}      # oddawanie ZE SŁOŃCA, bez tego, co oddaje bateria


def dlaczego_stop(T: dict, now: datetime, devices: list[dict], states: dict, bateria: bool) -> tuple[str, str]:
    """Powód zatrzymania w liczbach. Samo „grzała z baterii” myliło: za oknem świeciło słońce, a grzałka stawała."""
    pv, dom = (sum(v) / len(v) if (v := [r[k] for r in T.get("probki", [])[-2:] if r.get(k) is not None and r.get("bez") != "brak_pv"]) else None for k in ("pv", "dom"))
    if pv is None or dom is None:
        return (("Grzałka wstrzymana, bo brała prąd z baterii domu. " if bateria else "Grzałka wstrzymana, bo brała prąd z sieci. ") + "Włączę ją znowu, gdy wróci nadwyżka słońca.",
                ("Immersion paused because it was taking power from the home battery. " if bateria else "Immersion paused because it was taking power from the grid. ") + "I'll switch it on again when there is spare sun.")
    from . import obwody as OB
    rows = [r for r in OB.rows_of(devices) if r.get("rodzaj") != "ciepla_woda"]
    parents, top = {r.get("nad") for r in rows}, (0.0, None)
    for r in rows:                                             # co w domu bierze najwięcej (gdy są mierniki obwodów)
        x = states.get(r["encja"]) or {}
        w = (_num(x.get("state")) or 0.0) * (1000 if (x.get("attributes") or {}).get("unit_of_measurement") == "kW" else 1)
        if r["encja"] not in parents and w >= 500:
            top = max(top, (w, r.get("nazwa")), key=lambda t: t[0])
    kw = lambda v, pl: f"{v / 1000:.1f}".replace(".", "," if pl else ".") + " kW"                                     # noqa: E731
    wpl, wen = (f" (najwięcej: {top[1]}, {kw(top[0], True)})", f" (mostly {top[1]}, {kw(top[0], False)})") if top[1] else ("", "")
    return (f"Grzałka wstrzymana: słońce dawało około {kw(pv, True)}, a reszta domu brała {kw(dom, True)}{wpl}. "
            f"Na wodę słońca nie starczało i dokładała się {'bateria' if bateria else 'sieć'}. Włączę ją znowu, gdy wróci nadwyżka.",
            f"Immersion paused: the sun was giving about {kw(pv, False)} while the rest of the home used {kw(dom, False)}{wen}. "
            f"There wasn't enough sun for the water, so the {'battery' if bateria else 'grid'} was helping out. I'll switch it on again when there is spare sun.")


def _push(T: dict, s: dict, now: datetime) -> None:
    rows = [r for r in T.get("probki", []) if (now - r["t"]).total_seconds() < KEEP_MIN * 60]
    rows.append({**s, "t": now})
    T["probki"] = rows


def _win(T: dict, key: str, now: datetime, minutes: int, how: str = "med") -> float | None:
    """Mediana (albo średnia / min / max) z ostatnich minut. Mediana – jeden skok (czajnik, chmura) jej nie rusza.
    None, gdy odczyty nie obejmują całego okna (za krótko po starcie albo przerwa) – wtedy nie decydujemy."""
    rows = [r for r in T.get("probki", []) if r.get(key) is not None and (now - r["t"]).total_seconds() <= minutes * 60]
    if len(rows) < max(2, round(0.6 * minutes)) or (now - rows[0]["t"]).total_seconds() < (minutes - 1) * 60:
        return None
    vals = sorted(r[key] for r in rows)
    if how == "min":
        return vals[0]
    if how == "max":
        return vals[-1]
    if how == "avg":
        return sum(vals) / len(vals)
    n = len(vals)
    return vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2


def eddi_device(devices: list[dict]) -> dict | None:
    """Grzałka ciepłej wody z zapisywalnym trybem pracy (select) – tylko taką możemy sterować."""
    for d in devices:
        if d.get("kategoria") == "ciepla_woda" and (d.get("encje") or {}).get("tryb_pracy"):
            return d
    return None


def _pick(options: list[str], wanted: tuple[str, ...]) -> str | None:
    """Dopasuj naszą intencję (ON/OFF) do rzeczywistej nazwy opcji w HA (ignorując wielkość liter)."""
    low = {str(o).lower(): o for o in (options or [])}
    for w in wanted:
        if w.lower() in low:
            return low[w.lower()]
    return None


def step(client, store, cfg, devices: list[dict], states: dict, snap: dict | None, now: datetime, notice=None,
         flow: dict | None = None, selling: bool = False, przydzial: dict | None = None) -> dict | None:
    """Jeden krok (co minutę). przydzial – decyzja rozdzielacza nadwyżki (gdy steruje). selling – eManager sprzedaje z baterii: grzałka stoi (sama brałaby ten prąd ze swojego miernika). Zwraca {"stan", ...} albo None (grzałka nie jest sterowana)."""
    c = store.control_copy()
    mode, on = c.get("tryb"), (c.get("urzadzenia") or {}).get("ciepla_woda")
    d = eddi_device(devices)
    if not any(x.get("kategoria") == "ciepla_woda" for x in devices) and store.eddi_copy():
        store.eddi_forget()                               # grzałka usunięta z Urządzeń: ani jej stan, ani wyuczony zbiornik nie przechodzą na następną
    if mode not in ("sterowanie", "proba") or not on or not d:
        return None
    dry = mode == "proba"
    E = d.get("encje") or {}
    mode_e = E["tryb_pracy"]
    st = states.get(mode_e) or {}
    options = (st.get("attributes") or {}).get("options") or []
    cur = st.get("state")
    if cur in (None, "", "unavailable", "unknown"):       # integracja grzałki chwilowo bez danych – nic nie zapisujemy
        T = _mem(store)
        T.setdefault("brak_od", now)
        if (now - T["brak_od"]).total_seconds() >= BRAK_S:      # dłużej niż mignięcie: karta mówi o tym także w nocy, zamiast pokazywać stary stan
            store.eddi_update(stan="niedostepna", bez_slonca=None, teraz_w=None, siec_w=None, dom_w=None, grzalka_w=None, blad=False)
        return {"stan": "niedostepna"}                    # (inaczej „unavailable” wyglądało jak „wyłączona” i szedł zapis)
    on_opt, off_opt = _pick(options, ON_OPTIONS), _pick(options, OFF_OPTIONS)
    if not on_opt or not off_opt:                         # nieznane opcje trybu – nie ryzykujemy zapisu
        return {"stan": "nieznany_tryb"}

    # „Optymistyczna prognoza” liczona w run_once (ten sam zespół prognoz): bateria dojdzie prawie do pełna
    # i zostanie nadwyżka słońca na wodę. Dodatkowo bateria MUSI już teraz być blisko pełna (nie zabieramy jej słońca).
    wc = (snap or {}).get("ciepla_woda_ster") or {}
    soc = pct((states.get(cfg.entities.soc) or {}).get("state"))
    T = _mem(store)
    T.pop("brak_od", None)
    T["noc"] = noc(flow, now, T.get("noc", False))
    optimistic = bool(wc.get("gate"))
    is_on = cur is not None and str(cur).lower() == str(on_opt).lower()
    lv = live_view(flow, devices, d)
    _push(T, lv, now)
    for r in T["probki"]:                                     # nadwyżka słońca ponad dom (bez grzałki)
        r["nadw"] = None if r.get("pv") is None or r.get("dom") is None else r["pv"] - r["dom"]
    exp_avg, exp_min = _win(T, "eksport", now, ON_WIN), _win(T, "eksport", now, ON_WIN, "min")
    imp_avg = _win(T, "siec", now, OFF_WIN)
    bat_avg, heat_avg = _win(T, "bateria", now, OFF_WIN), _win(T, "grzalka", now, OFF_WIN)
    sun_avg = _win(T, "nadw", now, SUN_WIN)
    sun_now = _win(T, "nadw", now, ON_WIN)                    # dobra prognoza to za mało: panele muszą już dawać więcej, niż bierze dom
    optimistic_now = optimistic and sun_now is not None and sun_now > 0
    sun_ok = exp_avg is not None and exp_min is not None and exp_avg >= EXPORT_ON_W and exp_min >= EXPORT_MIN_W
    from_grid = imp_avg is not None and imp_avg > IMPORT_OFF_W
    from_batt = bat_avg is not None and heat_avg is not None and bat_avg < -BATT_OFF_W and heat_avg >= 200
    if is_on and (from_grid or from_batt):
        T["stop_pobor"] = now
    cool = "stop_pobor" in T and (now - T["stop_pobor"]).total_seconds() / 60 < COOLDOWN_MIN
    # chmura przeszła i słońce mocno wraca do sieci: nie czekaj całej przerwy
    since = (now - T["stop_pobor"]).total_seconds() / 60 if "stop_pobor" in T else 1e9
    b_avg, b_min = _win(T, "eksport", now, OFF_WIN), _win(T, "eksport", now, OFF_WIN, "min")
    back = since >= BACK_MIN and b_avg is not None and b_min is not None and b_avg >= BACK_W and b_min >= EXPORT_ON_W
    cool = cool and not back
    last = T.get("zmiana")                                   # ostatnie przełączenie przez eManagera
    held = (now - last).total_seconds() / 60 if last else 1e9
    sw = [x for x in T.get("przelaczenia", []) if (now - x).total_seconds() < 3600]
    T["przelaczenia"] = sw
    komfort = TR.tryb(c, "ciepla_woda") == "komfort"
    e0 = store.eddi_copy()
    boost = bool(e0.get("boost_do")) and now < datetime.fromisoformat(e0["boost_do"]) and not selling
    if komfort:
        boost = _boost(client, store, cfg, d, states, flow, now, dry, selling, notice, is_on)
    slepo = boost and (flow or {}).get("bez_licznika_s", 0) >= BC.EDDI_S      # główny CT nie podaje odczytów: grzanie z sieci nie może iść w ciemno
    if slepo:
        store.eddi_update(boost_do=None)
    if selling:
        divert, why = False, "sprzedaz"
    elif slepo:
        divert, why = False, "odczyty"
    elif boost:
        divert, why = True, "tani_prad"
    elif przydzial is not None and not przydzial["woda"]:         # rozdzielacz: to słońce jest gdzie indziej więcej warte
        divert, why = False, "kolej"
    elif is_on:
        # włączona: trzymamy, dopóki nie ma powodu do zatrzymania (histereza – bez przełączania co chwilę)
        if from_grid:
            divert, why = False, "pobor"
        elif from_batt:
            divert, why = False, "z_baterii"
        elif soc is not None and soc < SOC_OFF and not komfort:
            divert, why = False, "bateria"
        elif not optimistic and held >= MIN_ON_MIN and sun_avg is not None and sun_avg < SUN_OFF_W:
            divert, why = False, "czeka"                      # słońce zeszło poniżej zużycia domu – na 10 min
        elif not optimistic and held >= MIN_ON_MIN and lv["nadwyzka_w"] is None:
            divert, why = False, "czeka"                      # brak odczytów na żywo i słaba prognoza
        else:
            divert, why = True, "slonce"
    else:
        battery_ready = komfort or soc is None or soc >= NEAR_FULL_LIVE
        if not battery_ready:
            divert, why = False, ("bateria" if optimistic or sun_ok else "czeka")
        elif cool:
            divert, why = False, T.get("powod", "pobor")
        elif held < MIN_OFF_MIN and not back:                               # dopiero co zatrzymana – chwila przerwy
            divert, why = False, "czeka" if T.get("powod") in ("sprzedaz", "kolej") else T.get("powod", "czeka")
        elif optimistic_now or sun_ok or back and since < COOLDOWN_MIN:
            divert, why = True, "slonce"
        else:
            divert, why = False, "czeka"
    if why == "pobor" and (flow or {}).get("bez_licznika"):       # to nie brak słońca: w ciemno nie grzejemy z sieci
        why = "odczyty"
    want = on_opt if divert else off_opt
    changing = cur is not None and str(cur).lower() != str(want).lower()
    if changing and len(sw) >= (BACK_H if back else MAX_SWITCH_H) and why not in ("pobor", "z_baterii", "sprzedaz", "odczyty"):   # za dużo przełączeń – trzymamy obecny stan
        divert, want, why = is_on, cur, "slonce" if is_on else "czeka"
        changing = False
    if changing:
        T["zmiana"] = now
        T["przelaczenia"] = sw + [now]
        T["powod"] = why

    from . import woda as WO                                  # ile kWh mieści zbiornik i przy ilu °C grzałka sama kończy
    WO.ucz(store, T, WO.temperatura(d, states), lv["grzalka"], is_on, exp_avg)
    r1 = lambda v: None if v is None else round(v)   # noqa: E731
    store.eddi_update(stan=why, tryb=want, bez_slonca=lv["bez"], noc=T["noc"], blad=T.get("bledy", 0) >= 3 and str(cur).lower() != str(want).lower(), nadwyzka=wc.get("solar_kwh"),
                      teraz_w=r1(_win(T, "nadw", now, ON_WIN) if lv["nadwyzka_w"] is not None else None),
                      siec_w=r1(_win(T, "siec", now, OFF_WIN) if lv["siec"] is not None else None),
                      dom_w=r1(lv["dom"]), grzalka_w=r1(lv["grzalka"]))
    if cur is not None and str(cur).lower() == str(want).lower():
        return {"stan": why, "tryb": cur}

    rec = {"rola": "woda_tryb", "co": {"pl": "Grzałka – tryb pracy", "en": "Immersion – operating mode"},
           "encja": mode_e, "bylo": cur, "ustaw": want}
    if dry:                                               # Próba: wpis do dziennika, bez zapisu
        sig = f"eddi|{why}|{want}"
        if not any(x.get("sig") == sig and str(x.get("czas", ""))[:13] == now.strftime("%Y-%m-%dT%H") for x in store.trial_copy()):
            store.add_trial({"czas": now.strftime("%Y-%m-%dT%H:%M"), "dry": True, "sig": sig, "stan": "zapis", "ile": 0,
                             "zmiany": [{"co": rec["co"], "encja": mode_e, "teraz": cur, "powinno": want}], "limit": 0, "uzyte": 0})
        return {"stan": why, "tryb": want, "proba": True}
    try:
        client.set_select(mode_e, want, confirmed=True)
        rec["stan"] = "potwierdzone"
    except Exception as e:  # noqa: BLE001
        rec.update(stan="blad", blad=str(e)[:200])
    entry = _entry("auto", [rec], now, dev="eddi")
    if rec["stan"] == "blad":
        entry["wynik"] = "blad"
    store.add_write(entry)
    T["bledy"] = T.get("bledy", 0) + 1 if rec["stan"] == "blad" else 0
    if rec["stan"] == "blad":
        if notice and T["bledy"] == 3:
            notice("eddi_glucha:" + now.strftime("%Y-%m-%d"), f"Eddi nie przyjmuje zmiany trybu na {want}, więc eManager nie może teraz sterować grzałką wody. Sprawdź Eddi w aplikacji myenergi; próbuję dalej.",
                   f"The Eddi isn't accepting the change to {want}, so eManager can't control the immersion right now. Check it in the myenergi app; I keep trying.")
    elif notice and why in ("pobor", "z_baterii"):
        notice("auto:" + entry["id"], *dlaczego_stop(T, now, devices, states, why == "z_baterii"))
    elif notice and why != "odczyty":                     # o CT powie jedno wspólne powiadomienie (bezpiecznik.py); powiadomienie tylko przy zmianie (włącz/wyłącz dywersję)
        notice("auto:" + entry["id"],
               "Grzałka włączona: tryb Komfort dogrzeje wodę tanim prądem." if why == "tani_prad" else
               "Grzałka bierze nadwyżkę słońca – bateria naładowana, słońca jest aż nadto." if divert else
               "Grzałka wstrzymana na czas sprzedaży z baterii." if why == "sprzedaz" else
               "Grzałka wstrzymana – panele nie dają teraz prądu." if lv["bez"] == "zero" else
               "Grzałka wstrzymana – nie ma odczytu mocy paneli, więc nie wiadomo, czy jest nadwyżka słońca." if lv["bez"] else
               "Grzałka wstrzymana – nadwyżka słońca bardziej opłaca się gdzie indziej." if why == "kolej" else
               "Grzałka wstrzymana – najpierw niech naładuje się bateria." if why == "bateria" else
               "Grzałka wstrzymana – prognoza słońca zbyt słaba, woda z nocy lub oleju wyjdzie taniej.",
               "Immersion on: Comfort mode will heat the water with cheap power." if why == "tani_prad" else
               "Immersion is taking surplus solar – the battery is full and there's more than enough sun." if divert else
               "Immersion paused while the battery sells to the grid." if why == "sprzedaz" else
               "Immersion paused – the panels are giving no power now." if lv["bez"] == "zero" else
               "Immersion paused – there is no reading of the panels' power, so I can't tell whether there is spare sun." if lv["bez"] else
               "Immersion paused – surplus solar is worth more elsewhere." if why == "kolej" else
               "Immersion paused – let the battery charge first." if why == "bateria" else
               "Immersion paused – the solar forecast is too weak; night-rate or oil will be cheaper for water.")
    return {"stan": why, "tryb": want}


def dogrzewa(d: dict | None, control: dict) -> bool:
    """Czy Komfort może dogrzać wodę tanim prądem z sieci: potrzebny jest czujnik temperatury i Eddi (umie grzać na czas)."""
    return bool(d) and TR.tryb(control, "ciepla_woda") == "komfort" and d.get("marka") == "eddi" and bool((d.get("encje") or {}).get("temperatura"))


def _boost(client, store, cfg, d, states, flow, now, dry, selling, notice, is_on) -> bool:
    """Komfort: w tanim oknie woda chłodniejsza niż ustawiona → grzałka grzeje z sieci po pół godziny, najwyżej do końca okna.
    Eddi samo kończy po podanym czasie, więc zerwane połączenie ani restart nie zostawią grzałki włączonej. True = teraz dogrzewa."""
    from . import okna as OK
    from .ev import HEATER_A, fuse_headroom_a
    e = store.eddi_copy()
    do = datetime.fromisoformat(e["boost_do"]) if e.get("boost_do") else None
    from . import zamiary as ZM
    if now.date() in ZM.dni_bez_wody(ZM.normal(store.intents_copy())):         # wyjazd: nikt nie potrzebuje dziś ciepłej wody
        return False
    if selling or not dogrzewa(d, store.control_copy()) or not OK.bateria_stoi(cfg, store.snapshot(), states, now):
        return False
    if (flow or {}).get("bateria_znana") and (_num(flow.get("bateria")) or 0.0) < -150:      # bateria właśnie zasila dom: grzałka brałaby z niej
        return do is not None and now < do
    t = temperature(states, d["encje"]["temperatura"])
    cel = _num((d.get("parametry") or {}).get("temp_min")) or TEMP_MIN
    trwa = do is not None and now < do
    if trwa and (do - now).total_seconds() > 90:
        return True                                        # następne pół godziny zamawiamy tuż przed końcem, bez przerwy
    grzal = do is not None and (now - do).total_seconds() < 300
    if t is None or t >= (cel if grzal else cel - TEMP_HIST):
        return trwa
    k = OK.koniec(cfg, store.snapshot(), states, now)
    minut = min(BOOST_MIN, int((k - now).total_seconds() // 60))
    fuse = float(getattr(cfg, "main_fuse_a", 0) or 0)
    if minut < 5:
        return trwa
    if (flow or {}).get("bez_licznika"):                   # w ciemno nie zaczynamy, więc auto nie musi robić miejsca
        return trwa
    store.eddi_update(czeka_na_moc=now.isoformat(timespec="seconds"))          # auto robi miejsce na bezpieczniku (ev.py)
    if fuse and fuse_headroom_a(cfg, flow or {}, live_view(flow, [], d)["grzalka"], fuse, True) < HEATER_A - 1:      # auto oddaje o 1 A więcej, niż bierze grzałka
        return trwa
    if not is_on and not dry:                              # dogrzewanie działa tylko w „Normal”: najpierw tryb, za minutę grzanie
        return True
    rec = {"rola": "woda_boost", "co": {"pl": "Grzałka – dogrzanie z sieci (min)", "en": "Immersion – grid boost (min)"},
           "encja": d["encje"]["tryb_pracy"], "bylo": None, "ustaw": minut}
    if dry:
        sig = f"eddi|boost|{minut}"
        if not any(x.get("sig") == sig and str(x.get("czas", ""))[:13] == now.strftime("%Y-%m-%dT%H") for x in store.trial_copy()):
            store.add_trial({"czas": now.strftime("%Y-%m-%dT%H:%M"), "dry": True, "sig": sig, "stan": "zapis", "ile": 0,
                             "zmiany": [{"co": rec["co"], "encja": rec["encja"], "teraz": None, "powinno": minut}], "limit": 0, "uzyte": 0})
        return True
    try:
        client.boost_eddi(rec["encja"], minut, confirmed=True)
        rec["stan"] = "potwierdzone"
        store.eddi_update(boost_do=(now + timedelta(minutes=minut)).isoformat(timespec="seconds"))
    except Exception as ex:  # noqa: BLE001
        rec.update(stan="blad", blad=str(ex)[:200])
        store.eddi_update(boost_do=None)
    entry = _entry("auto", [rec], now, dev="eddi")
    if rec["stan"] == "blad":
        entry["wynik"] = "blad"
    store.add_write(entry)
    if notice and not grzal and rec["stan"] != "blad":
        notice("auto:" + entry["id"], f"Woda ma {t:.0f} °C, więc grzałka dogrzewa ją tanim prądem (tryb Komfort).",
               f"The water is at {t:.0f} °C, so the immersion heats it with cheap power (Comfort mode).")
    return rec["stan"] != "blad"


def ready_for_sale(client, store, cfg, devices: list[dict], states: dict, snap: dict | None, now: datetime, notice=None,
                   flow: dict | None = None) -> bool:
    """Przed startem sprzedaży z baterii: zatrzymaj grzałkę. False = jeszcze grzeje, sprzedaż niech poczeka minutę.
    Najwyżej SALE_WAIT_MIN minut; grzałki, której eManager nie steruje (albo tylko w Próbie), nie zatrzymamy – nie czekamy."""
    c, d = store.control_copy(), eddi_device(devices)
    if c.get("tryb") != "sterowanie" or not (c.get("urzadzenia") or {}).get("ciepla_woda") or not d:
        return True
    st = states.get(d["encje"]["tryb_pracy"]) or {}
    on_opt = _pick((st.get("attributes") or {}).get("options") or [], ON_OPTIONS)
    if not on_opt or str(st.get("state")).lower() != str(on_opt).lower():
        return True
    T = _mem(store)
    asked = T.get("sprzedaz_od")
    if asked is None or (now - asked).total_seconds() > 600:
        asked = T["sprzedaz_od"] = now
    step(client, store, cfg, devices, states, snap, now, notice, flow, selling=True)
    return (now - asked).total_seconds() >= SALE_WAIT_MIN * 60
