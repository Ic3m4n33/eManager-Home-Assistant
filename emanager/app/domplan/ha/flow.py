"""Przepływ energii TERAZ – dane do żywego schematu (słońce, sieć, bateria, dom i urządzenia).

Różne integracje podają znaki mocy różnie (bateria: „+” = ładowanie albo rozładowanie; sieć: „+” = pobór
albo oddawanie). Zamiast pytać o to użytkownika, eManager ustala znaki sam:
  • gdy zna i baterię, i sieć – wybiera kombinację znaków, przy której bilans się zgadza
    (słońce + pobór z sieci = dom + ładowanie baterii),
  • gdy zna tylko jedno z nich – kierunek baterii bierze z tego, czy % baterii rośnie, czy maleje,
  • gdy nie zna żadnego – sieć i bateria są „nieznane” (schemat pokazuje tylko słońce i dom).
Wszystkie moce w watach. Konwencja wyniku: bateria > 0 = ładowanie, sieć > 0 = pobór z sieci.
"""
from __future__ import annotations

import re
from collections import deque

from datetime import datetime

from .data import _num, pct

POWER_ROLES = ("moc", "moc_sieci")          # odczyt mocy urządzenia dodatkowego


def watts(states: dict, eid: str | None) -> float | None:
    """Stan encji jako waty (kW → W); None, gdy brak lub niedostępna."""
    st = states.get(eid) if eid else None
    if not st:
        return None
    v = _num(st.get("state"))
    if v is None:
        return None
    unit = (st.get("attributes") or {}).get("unit_of_measurement", "W")
    return v * 1000 if unit == "kW" else v


# Konwencja znaków czujników nauczona przy większej mocy (gdy bilans jednoznacznie wskazuje kierunek).
# Przy małej mocy (np. 100 W w nocy) straty falownika są tej samej wielkości co moc baterii i sam bilans
# nie rozstrzyga – wtedy używamy nauczonej konwencji. Klucz: (encja baterii, encja sieci) → (znak baterii, znak sieci).
LEARNED: dict[tuple, tuple[int, int]] = {}
LEARN_W = 500.0          # od tej mocy baterii bilans jest jednoznaczny


BAL_N = 6                   # tyle kolejnych złych bilansów, zanim pokażemy ostrzeżenie
_BAL: "deque[bool]" = deque(maxlen=BAL_N)
LEARN_N = 3                 # tyle jednoznacznych, zgodnych odczytów, zanim zapamiętamy konwencję znaków
_SEEN: dict[tuple, list] = {}   # klucz czujników → ostatnie jednoznaczne odczyty (kandydaci konwencji)


def _learn(key, ranked, cost, tol, thr) -> None:
    """Zapamiętaj konwencję znaków tylko, gdy odczyt jest jednoznaczny (najlepszy wariant zamyka bilans, każdy inny
    jest wyraźnie gorszy) – i to LEARN_N razy z rzędu tak samo. Sprzeczne jednoznaczne odczyty zaczynają od nowa
    (np. po zmianie czujnika)."""
    best = ranked[0]
    clear = cost(best) <= max(2 * tol, 0.10 * thr) and all(cost(s) >= cost(best) + max(500.0, 0.25 * thr) for s in ranked[1:])
    if not clear:
        return
    seen = _SEEN.setdefault(key, [])
    if seen and seen[-1] != best:
        seen.clear()
    seen.append(best)
    del seen[:-LEARN_N]
    if len(seen) >= LEARN_N:
        LEARNED[key] = best


def noise_w(pv: float, load: float, batt: float, grid: float) -> float:
    """Dopuszczalny „ujemny” błąd bilansu – niedokładność czujników (straty falownika są zawsze dodatnie)."""
    return max(60.0, 0.04 * (pv + load + abs(batt) + abs(grid)))


def resolve(pv: float, load: float, batt: float | None, grid: float | None, soc_trend: int = 0, key: tuple | None = None):
    """→ (bateria W [+ ładowanie], sieć W [+ pobór], czy bateria znana, czy sieć znana).

    Znaki czujników baterii i sieci bywają odwrotne (Solis: minus = ładowanie / pobór). Ustalamy je z bilansu
    słońce + sieć = dom + bateria (+ straty):
      1. wygrywa wariant z NAJMNIEJSZĄ różnicą; ujemna różnica (dom dostaje więcej, niż wpływa) liczy się
         podwójnie, ale NIE wyklucza wariantu – odczyty licznika i baterii nie są z tej samej chwili (np. o 01:00
         bateria rusza z ładowaniem: −0,56 kW przy ładowaniu vs +5,56 kW przy „rozładowaniu” – to ładowanie),
      2. nauczona konwencja czujników (znaki się nie zmieniają) obowiązuje przy KAŻDEJ mocy – chyba że bilans
         wyraźnie jej przeczy,
      3. przy małej mocy (< LEARN_W) rozstrzyga trend % baterii (zmierzony w ostatnich minutach), jeśli jest,
      4. konwencję zapamiętujemy dopiero po LEARN_N jednoznacznych, zgodnych odczytach przy dużej mocy."""
    if batt is not None and grid is not None:
        tol = noise_w(pv, load, batt, grid)
        thr = pv + load + abs(batt) + abs(grid)
        combos = [(sb, sg) for sb in (1, -1) for sg in (1, -1)]

        def cost(s):
            r = pv + s[1] * grid - load - s[0] * batt
            return abs(r) * (2.0 if r < -tol else 1.0)

        ranked = sorted(combos, key=cost)
        best = ranked[0]
        small = abs(batt) < LEARN_W
        if small and soc_trend:
            # mała moc: liczy się kierunek, w którym naprawdę zmienia się % baterii
            agree = [s for s in ranked if (s[0] * batt) * soc_trend > 0]
            if agree:
                best = agree[0]
        elif key and key in LEARNED:
            L = LEARNED[key]
            if cost(L) <= cost(best) + max(300.0, 0.10 * thr):    # nauczona konwencja – o ile bilans wyraźnie nie przeczy
                best = L
        elif len(ranked) > 1 and soc_trend:
            # bez nauki: przy prawie równym bilansie dwóch kierunków baterii rozstrzyga trend %
            alt = next((s for s in ranked[1:] if s[0] != best[0]), None)
            if alt and cost(alt) - cost(best) <= tol and (alt[0] * batt) * soc_trend > 0 and (best[0] * batt) * soc_trend < 0:
                best = alt
        if key and not small and abs(grid) >= 100:
            _learn(key, ranked, cost, tol, thr)
        return best[0] * batt, best[1] * grid, True, True
    if batt is not None:
        b = batt
        if soc_trend and b * soc_trend < 0:                  # % rośnie, a moc mówi „rozładowanie” → odwrotny znak
            b = -b
        elif not soc_trend and abs(load - pv + b) > abs(load - pv - b):
            b = -b                                           # bez trendu: wersja, przy której sieć jest mniejsza
        return b, load - pv + b, True, True
    if grid is not None:
        g = grid
        b = pv + g - load
        if soc_trend and b * soc_trend < 0 and (pv - g - load) * soc_trend >= 0:
            g = -g                                           # kierunek baterii z trendu % → znak sieci
        elif not soc_trend and abs(pv - g - load) < abs(b):
            g = -g
        return pv + g - load, g, True, True
    return None, None, False, False


def estimate(pv: float, load: float, soc_trend: int):
    """Bez czujników mocy baterii i sieci: kierunek z tego, czy % baterii rośnie / maleje / stoi.
    → (bateria W albo None, sieć W, kierunek baterii) – wartości przybliżone (≈)."""
    short = max(0.0, load - pv)
    if soc_trend < 0:                       # bateria oddaje – pokrywa to, czego brakuje
        return -short, 0.0, "discharge"
    if soc_trend > 0:                       # bateria się ładuje; z sieci co najmniej to, czego brakuje domowi
        surplus = max(0.0, pv - load)
        return (surplus if surplus > 15 else None), short, "charge"
    return 0.0, short - max(0.0, pv - load), "idle"   # stoi: dom z sieci, nadwyżka słońca do sieci


def _weather_now(states: dict, eid: str | None) -> dict | None:
    """Pogoda teraz dla makiety 3D: stan encji weather.* (sunny, cloudy, rainy…) i zachmurzenie w % (jeśli encja je podaje)."""
    st = states.get(eid) if eid else None
    if not st or st.get("state") in (None, "", "unavailable", "unknown"):
        return None
    a = st.get("attributes") or {}
    return {"stan": st["state"], "chmury": _f(a.get("cloud_coverage")), "wiatr": _f(a.get("wind_speed"))}


def _f(x):
    """Liczba ze stanu encji (None, gdy niedostępna)."""
    v = _num(x)
    return None if v is None else round(v, 1)


DIR_MIN_W = 20            # poniżej tylu watów kierunek nic nie znaczy (szum pomiaru)
DIR_SURE_W = 300          # od tylu watów słońce i bateria pewnie mówią, w którą stronę płynie moc


def _inverter_dir(w: float, through: float | None) -> str | None:
    """Kierunek mocy AC falownika: „oddaje” (na dom i do sieci) albo „pobiera” (z sieci). w – odczyt ze znakiem (plus = oddaje),
    through – słońce − bateria (plus = falownik ma co oddać). Niektóre integracje mają odwrotny znak albo nie mają go wcale,
    a odczyty bywają z różnych chwil – dlatego przy dużej mocy decyduje bilans, a znak czujnika tylko przy małej."""
    if abs(w) < DIR_MIN_W:
        return None
    sure = through is not None and abs(through) >= DIR_SURE_W
    return "oddaje" if (through if sure else w) > 0 else "pobiera"


def _inverter_load(states: dict, inv: dict, cfg, pv: float, batt: float | None, batt_known: bool) -> dict | None:
    """Obciążenie falownika: moc po stronie AC ÷ limit falownika (Urządzenia → Falownik i bateria).
    Z czujnika „Moc wyjścia AC falownika”, a bez niego – w przybliżeniu |słońce − bateria| (to, co przechodzi przez falownik;
    bateria dodatnia = ładowanie). Bez limitu falownika – sama moc, bez procentów (nie ma do czego porównać)."""
    mx = float(getattr(cfg, "inverter_ac_w", 0) or 0)
    w, est = None, False
    through = pv - batt if batt_known and batt is not None else None
    e = inv.get("moc_ac_falownika")
    if e and e in states:
        v = _num(states[e].get("state"))                # bez zaokrąglania – 0,54 kW to 540 W, nie 500
        if v is not None:
            unit = (states[e].get("attributes") or {}).get("unit_of_measurement")
            w = v * 1000 if unit == "kW" else v
    if w is None and through is not None:
        w, est = through, True
    if w is None:
        return None
    kier, w = _inverter_dir(w, through), abs(w)
    backup = watts(states, inv.get("moc_backup"))          # część domu na wyjściu zapasowym (EPS); 0 W = nic do pokazania
    return {"w": round(w), "kierunek": kier, "backup": round(backup) if backup and backup >= 1 else None, "max": round(mx) if mx > 0 else None, "proc": round(100 * w / mx) if mx > 0 else None, "szac": est}


PUMP_ON_W = 100                                  # poniżej tej mocy sprężarka stoi (pompa bierze tylko prąd na sterowanie)


# Słowa z integracji: HeishaMon (Tank/Room), MELCloud Home, SmartThings, EMS-ESP, NIBE, Luxtronik, ecoNET24, myVAILLANT
PUMP_HEATS = {k: "woda" for k in ("tank", "dhw", "hot_water", "heating_water", "domestic_hot_water", "legionella_prevention", "legionella", "domestic_hot_water_heating")} | \
    {k: "dom" for k in ("room", "heating", "heat", "heating_zones", "space_heating", "heat_zones")}


def temperature(states: dict, eid) -> float | None:
    """Temperatura zmierzona: czujnik ma ją w stanie, termostat i zasobnik w atrybucie (ich stan to tryb pracy)."""
    st = states.get(eid) or {}
    return _f((st.get("attributes") or {}).get("current_temperature") if str(eid or "").startswith(("climate.", "water_heater.")) else st.get("state"))


def pump_heats(valve) -> str | None:
    """Zawór 3-drogowy: „woda” (zasobnik), „dom” albo None, gdy nie wiadomo."""
    return PUMP_HEATS.get(re.sub(r"[\s-]+", "_", str(valve).strip().lower()))


def pump_says(status) -> str | None:
    """Co pompa robi według własnego statusu, gdy nie znamy jej mocy. Samo położenie zaworu (Room/Tank) nie mówi, czy pracuje."""
    v = str(status or "").strip().lower()
    if v in ("", "none", "unknown", "unavailable", "room", "tank"):
        return None
    if "defrost" in v:
        return "odszrania"
    return "chlodzi" if "cool" in v else pump_heats(v) or ("czeka" if v in ("idle", "off", "standby", "no_request", "no request", "0") else None)


def pump_doing(w: float, mode, valve=None, defrost=None) -> str:
    """Co pompa robi: wylaczona | czeka | odszrania | woda | dom | chlodzi | pracuje (nie wiadomo co dokładnie)."""
    m, where = str(mode or "").lower(), pump_heats(valve)
    if str(defrost).lower() == "on" or "defrost" in str(valve).lower():
        return "odszrania"
    if w <= PUMP_ON_W:
        return "wylaczona" if m == "off" or "wył" in m else "czeka"
    water = bool(re.search(r"dhw|hot.?water|ciep\S* wod", m))
    heat, cool = bool(re.search(r"heat|grz", m)), bool(re.search(r"cool|chłod", m))
    if where == "woda" or (where is None and water and not (heat or cool or "auto" in m)):
        return "woda"
    if where is None and water or heat and cool:            # tryb łączony (np. „Heat+DHW”) bez zaworu: nie zgadujemy
        return "pracuje"
    return "chlodzi" if cool else "dom" if heat or where == "dom" else "pracuje"


def _pump(d: dict, states: dict) -> dict:
    """Pompa ciepła: temperatura zasilania (gdy jej nie ma – wody w zbiorniku) i tryb z integracji. Tylko to, co da się odczytać."""
    out = {}
    for role, what in (("temp_zasilania", "zasilanie"), ("temperatura", "woda")):
        tv = temperature(states, d["encje"].get(role))
        if tv is not None and -30 < tv < 120:
            out.update(temp=round(tv, 1), temp_co=what)
            break
    mode = (states.get(d["encje"].get("tryb")) or {}).get("state")
    if mode not in (None, "", "unknown", "unavailable"):
        out["tryb"] = str(mode)
    raw = lambda r: (states.get(d["encje"].get(r)) or {}).get("state")   # noqa: E731
    if (p := watts(states, d["encje"].get("moc"))) is not None:
        out["robi"] = pump_doing(p, mode, raw("co_grzeje"), raw("odszranianie"))
    elif (now := pump_says(raw("co_grzeje"))) is not None:       # integracja bez pomiaru mocy, ale mówi, co pompa robi
        out["robi"] = now
    heat = watts(states, d["encje"].get("moc_cieplna"))
    if heat is not None and heat >= 0:
        out["cieplo_w"] = round(heat)
        if p and p > PUMP_ON_W and out.get("robi") != "odszrania" and 0.5 <= heat / p <= 12:   # przy rozruchu i odszranianiu COP nic nie mówi
            out["cop"] = round(heat / p, 1)
    return out


def _battery_temps(states: dict, inv: dict) -> list[dict]:
    """Temperatury podłączonych baterii: [{nr, c}]. c = None, gdy ten czujnik chwilowo nie ma odczytu; żaden nie ma → pusta lista."""
    out = [{"nr": i, "c": _f((states.get(inv[r]) or {}).get("state"))}
           for i, r in enumerate(("temperatura_baterii", "temperatura_baterii_2"), 1) if inv.get(r)]
    return out if any(x["c"] is not None for x in out) else []


def compute(states: dict, cfg, devices: list[dict], soc_trend: int = 0, now: datetime | None = None) -> dict:
    """Wszystko, czego potrzebuje schemat: węzły rdzenia + każde urządzenie z odczytem mocy.
    Moc baterii i sieci tylko z encji wskazanych w Urządzeniach – bez nich przepływ jest szacowany (≈)."""
    from .verify import slonce_nisko
    E, inv = cfg.entities, cfg.entities.inverter or {}
    pv = max(0.0, watts(states, E.pv_power) or 0.0)
    load = max(0.0, watts(states, E.load_power) or 0.0)
    b_id = inv.get("moc_baterii")
    g_id = inv.get("moc_sieci_falownik")
    batt_raw, grid_raw = watts(states, b_id), watts(states, g_id)
    extra = []
    for d in devices:
        if d.get("rdzen"):
            continue
        role = next((r for r in POWER_ROLES if d["encje"].get(r)), None)
        pump = _pump(d, states) if d["kategoria"] == "pompa_ciepla" else {}
        if not role and not pump:                              # pompa bez czujnika mocy: sama temperatura / tryb też wystarczy
            continue
        w = watts(states, d["encje"][role]) if role else None
        if d["kategoria"] == "licznik" and role == "moc_sieci":
            if grid_raw is None:
                grid_raw = w                                  # licznik sieci zastępuje brakujący odczyt z falownika
            continue
        item = {"id": d["id"], "kategoria": d["kategoria"], "marka": d.get("marka"),
                "nazwa": d.get("nazwa"), "w": None if w is None else round(max(0.0, w)), **pump}
        te = d["encje"].get("temperatura")
        if d["kategoria"] == "ciepla_woda" and te:              # temperatura wody w zbiorniku (do makiety 3D)
            tv = temperature(states, te)
            if tv is not None and -20 < tv < 120:                 # 127 °C = brak sondy
                item["temp"] = round(tv, 1)
        se = d["encje"].get("stan") if d["kategoria"] == "ciepla_woda" else None
        if se:                                                     # stan grzałki z integracji (np. Paused, Diverting…)
            sv = (states.get(se) or {}).get("state")
            if sv not in (None, "unknown", "unavailable"):
                item["stan"] = str(sv)
        extra.append(item)
    batt, grid, bk, gk = resolve(pv, load, batt_raw, grid_raw, soc_trend, key=(b_id, g_id))
    # samosprawdzenie: słońce + pobór z sieci powinno ≈ dom + ładowanie baterii (różnica = straty falownika itp.)
    check = None
    pv_ok, ciemno = watts(states, E.pv_power) is not None, slonce_nisko(states)      # wiele falowników zasypia na noc: wtedy brak odczytu to nie awaria
    if bk and batt_raw is not None and grid_raw is not None and (pv_ok or ciemno):  # bez odczytu z paneli nie ma czego sprawdzać
        diff = pv + grid - load - batt
        # dodatnia różnica = straty falownika (zwykle 50–150 W); ujemna ponad niedokładność czujników = coś się nie zgadza
        tol = noise_w(pv, load, batt, grid)
        ok_now = -tol <= diff <= max(250.0, 0.15 * (pv + load + abs(batt) + abs(grid)))
        # chwilowa różnica (np. bateria rusza o 01:00, odczyty z różnych chwil) to nie błąd czujników –
        # ostrzegamy dopiero, gdy utrzymuje się przez BAL_N kolejnych odczytów (~30 s)
        _BAL.append(ok_now)
        ok = ok_now or len(_BAL) < BAL_N or any(list(_BAL)[-BAL_N:])
        check = {"roznica_w": round(diff), "ok": ok, "straty": ok_now and diff >= 0}
    approx, kier = False, None
    if not bk:                                            # brak czujników → przybliżenie z trendu % baterii
        batt, grid, kier = estimate(pv, load, soc_trend)
        approx = True
    # koszt TERAZ (pensy na godzinę): pobór × cena w tej chwili, oddawanie × cena eksportu
    tariff, price, exp_p, cost_ph = getattr(cfg, "tariff", None), None, None, None
    if tariff is not None and tariff.import_rates and grid is not None:
        price, exp_p = tariff.import_at(now or datetime.now()), tariff.export_at(now or datetime.now())
        cost_ph = round(grid / 1000 * price if grid >= 0 else grid / 1000 * exp_p, 1)
    # obciążenie przyłącza: prąd przez bezpiecznik w amperach (230 V) – w obie strony, bo oddawanie też go obciąża
    fuse, conn = float(getattr(cfg, "main_fuse_a", 0) or 0), None
    if fuse and grid is not None and not approx:
        amps = abs(grid) / 230.0
        conn = {"a": round(amps, 1), "max": fuse, "proc": round(100 * amps / fuse)}
    soc = pct(states.get(E.soc, {}).get("state"))
    return {"czas": datetime.now().strftime("%H:%M:%S"), "pv": round(pv), "dom": round(load),
            "pv_znane": pv_ok, "ciemno": bool(ciemno), "slonce_znane": ciemno is not None,
            "bateria": None if batt is None else round(batt), "siec": None if grid is None else round(grid),
            "dom_znany": watts(states, E.load_power) is not None, "bateria_znana": bk or approx, "siec_znana": gk or approx, "przyblizone": approx, "kierunek": kier,
            "soc": soc, "urzadzenia": extra, "bilans": check, "przylacze": conn,
            "cena_teraz": price, "eksport_cena": exp_p, "koszt_teraz_ph": cost_ph,
            "status": (states.get(inv.get("status_falownika")) or {}).get("state") if inv.get("status_falownika") else None,
            "prad_baterii_a": _f((states.get(inv.get("prad_baterii")) or {}).get("state")) if inv.get("prad_baterii") else None,
            "soh": _f((states.get(inv.get("zdrowie_baterii")) or {}).get("state")) if inv.get("zdrowie_baterii") else None,
            "temp_baterii": _battery_temps(states, inv),
            "napiecie_baterii_v": _f((states.get(inv.get("napiecie_baterii")) or {}).get("state")) if inv.get("napiecie_baterii") else None,
            "temp_falownika_c": _f((states.get(inv.get("temperatura_falownika")) or {}).get("state")) if inv.get("temperatura_falownika") else None,
            "falownik": _inverter_load(states, inv, cfg, pv, batt, bk),
            "pogoda": _weather_now(states, getattr(E, "weather", None)),
            "brakuje": [r for r, v in (("moc_baterii", batt_raw), ("moc_sieci_falownik", grid_raw)) if v is None]}


# ----------------------------------------------------------------------------------------------
# Strażnik: czy bateria robi to, co zakłada plan? (co minutę, niezależnie od interfejsu)
# ----------------------------------------------------------------------------------------------
PV_ZERO_W = 5             # poniżej tylu watów panele nic nie dają (szum pomiaru)


def bez_slonca(flow: dict | None) -> str | None:
    """Dlaczego nie ma mowy o nadwyżce słońca: „zero” – panele nie dają prądu (noc, śnieg, wyłączone), „brak_pv” – nie wiadomo, bo w dzień
    nie ma odczytu z paneli. None = panele dają prąd. Tylko do opisów: decyzje liczą brak odczytu jako 0 W (nic nie rusza na słońcu)."""
    f = flow or {}
    if not f.get("ciemno") and (f.get("pv_znane") is False or _num(f.get("pv")) is None):
        return "brak_pv"
    return "zero" if (_num(f.get("pv")) or 0.0) < PV_ZERO_W else None


def noc(flow: dict | None, now: datetime, byla: bool = False) -> bool:
    """Noc: jest ciemno i panele nie dają prądu, więc o nadwyżce słońca nie ma co mówić. 0 W albo brak odczytu w dzień to nie noc.
    Rano noc kończy się dopiero przy 50 W, żeby karty nie migały o świcie. Bez encji sun.sun: tylko 21:00–5:00."""
    f = flow or {}
    ciemno = f.get("ciemno") if f.get("slonce_znane") else now.hour >= 21 or now.hour < 5
    return bool(ciemno) and (_num(f.get("pv")) or 0.0) < (50 if byla else PV_ZERO_W)


def solar_surplus_w(flow: dict | None, own_w: float = 0.0) -> float | None:
    """Nadwyżka ze SŁOŃCA (W): to, co bez tego odbiornika (own_w – ile sam teraz bierze) szłoby do sieci, minus to, co oddaje
    bateria, i nigdy więcej, niż dają panele. Prąd z baterii (np. sprzedaż do sieci) to nie nadwyżka. Ujemna = pobór z sieci.
    None, gdy nie znamy sieci."""
    f = flow or {}
    grid = _num(f.get("siec"))
    if grid is None or not f.get("siec_znana", True):
        return None
    batt = _num(f.get("bateria")) if f.get("bateria_znana", True) else None
    return min(own_w - grid - max(0.0, -(batt or 0.0)), max(0.0, _num(f.get("pv")) or 0.0))


def plan_state_now(snapshot: dict | None, now: datetime) -> str | None:
    """Stan baterii z planu dla bieżącej półgodziny (plan liczony co 30 min, więc bierzemy właściwy slot)."""
    if not snapshot:
        return None
    key = now.strftime("%Y-%m-%dT%H:") + ("00" if now.minute < 30 else "30")
    return next((p["stan"] for p in snapshot.get("plan", []) if p.get("t") == key), None)


def check(plan_state: str | None, f: dict, soc_trend: int) -> str | None:
    """→ klucz problemu albo None. Moc baterii z czujnika (dokładnie) albo z trendu % (gdy brak czujnika).
    Progi 200 W i 97 % odcinają szum pomiaru i ostatnie procenty, gdy bateria „dobija” do pełna."""
    if not plan_state or f.get("bateria_znana") is False:
        return None
    b = None if f.get("przyblizone") else f.get("bateria")
    soc = f.get("soc")
    discharging = (b is not None and b < -200) or (b is None and soc_trend < 0)
    charging = (b is not None and b > 200) or (b is None and soc_trend > 0)
    grid_in = (f.get("siec") or 0) > 200 and not f.get("przyblizone")
    if plan_state == "charge" and discharging and (soc is None or soc < 97):
        return "a.discharge_on_charge"            # miało się ładować z sieci, a bateria oddaje
    if plan_state == "hold" and discharging:
        return "a.discharge_on_hold"              # bateria miała stać (oszczędzana na droższe godziny)
    if plan_state in ("normal", "hold") and charging and grid_in and f.get("pv", 0) < (b or 0):
        return "a.grid_charge_unplanned"          # ładuje się z sieci poza planem (np. drogą taryfą)
    return None


class Watchdog:
    """Sprawdza co minutę. Alarm dopiero po 3 kolejnych rozbieżnościach (żeby chwilowe skoki nie straszyły),
    znika sam, gdy wszystko wraca do normy."""

    NEED = 3

    def __init__(self):
        self.count, self.key, self.since = 0, None, None

    def step(self, key: str | None, now: datetime, f: dict, plan_state: str | None) -> dict | None:
        if key and key == self.key:
            self.count += 1
        else:
            self.key, self.count, self.since = key, (1 if key else 0), (now if key else None)
        if not key or self.count < self.NEED:
            return None
        return {"klucz": key, "od": self.since.strftime("%H:%M"), "bateria_w": f.get("bateria"),
                "siec_w": f.get("siec"), "plan": plan_state, "soc": f.get("soc")}
