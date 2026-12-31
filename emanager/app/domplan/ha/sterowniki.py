"""Sterowanie falownikami, które ustawia się inaczej niż Solis (tryb Sterowanie / Próba), krok strażnika co minutę.

Solis ma jedno okno ładowania (godzina/minuta) i prąd – to robi apply.py. Inne integracje mają własny układ ustawień,
więc każda dostaje tu swój „profil”: z planu bierzemy TĘ SAMĄ decyzję (najbliższy blok ładowania z sieci: od–do i do
ilu %), a profil zamienia ją na zapisy w encjach albo akcjach tej integracji.

Encje bierzemy WYŁĄCZNIE z falownika wybranego przez użytkownika (inverters.scope) i rozpoznajemy po stałych kluczach
integracji (nie po nazwach, nie po języku). Zapisujemy tylko to, co się różni. Każdy zapis ma odczyt kontrolny;
dwa niepotwierdzone zapisy jednego dnia → przerwa do jutra. Monitor – nic; Próba – wpis do dziennika; Sterowanie – zapis.

Profile (sprawdzone na kodzie integracji, nie na żywym sprzęcie):
  • programy Deye (Solarman, dodatek Sunsynk): 6 programów (godzina startu, SOC, ładowanie z sieci),
  • okno ładowania (inne falowniki przez Solarman: Kstar, Afore, Sofar, Solis): start, koniec, włącznik, SOC,
  • Huawei Solar: wymuszone ładowanie do SOC (akcja integracji), gdy plan ładuje z sieci,
  • Fox ESS (foxess_modbus): okresy ładowania 1 i 2 (akcja integracji, okres nie może przechodzić przez północ),
  • Sigenergy: zdalny EMS „Command Charging (Grid First)”, gdy plan ładuje z sieci,
  • SolarEdge (Modbus Multi): sterowanie baterią „Remote Control” + „Charge from Solar Power and Grid”,
  • LuxPower / EG4, Growatt, Victron, Fronius, Tesla, Enphase, AlphaESS, Anker, EP Cube, Hanchu: marki.py,
  • Solis przez chmurę (Solis Cloud Control): slot ładowania 1 (godziny jako tekst, SOC i włącznik – jeśli falownik je ma).
"""
from __future__ import annotations

import time as _time
from datetime import datetime, timedelta

from .data import _num, pct
from .zapisy import SOC_STEP, keep_start, settle, unread

PENDING_MIN = 5          # tyle minut czekamy na potwierdzenie zapisu (potem „niepotwierdzone”)
FAILS_PAUSE = 2          # tyle niepotwierdzonych zapisów dziś → przerwa do jutra
AHEAD_H = 24             # jak daleko w przód szukamy ładowania z sieci. Okno w falowniku powtarza się co dobę, więc dalej nie wolno
START_GAP = 3            # wymuszone ładowanie (Huawei, Sigenergy, SolarEdge) zaczynamy, gdy brakuje ≥ tylu % do celu
# Chmura (drivers.cloud): integracja od razu pokazuje wartość, którą dopiero wysłała, a prawdziwą odczytuje później
# (10 s przerwy + do 3 min prób). Wcześniejszy „odczyt kontrolny” potwierdzałby więc sam siebie.
CLOUD_SETTLE_MIN = 4     # dopiero po tylu minutach wierzymy odczytowi kontrolnemu
CLOUD_PENDING_MIN = 15   # tyle czekamy na potwierdzenie (integracja czyta falownik co 5 min)
CLOUD_TIMEOUT_S = 75     # integracja ponawia zapis do ok. 60 s; krótszy limit HA zgłaszałby błąd mimo udanego zapisu
CLOUD_FAILS = 5          # chmura miewa krótkie awarie: tyle nieudanych prób dziś (coraz rzadszych) → przerwa do jutra
CLOUD_RETRY_MIN = 5      # odstęp po nieudanej próbie: 5, 10, 20, 40 min
CLOUD_STALE_MIN = 45     # dane z falownika starsze niż tyle minut → nic nie zapisujemy
SLAD = ("rola", "co", "encja", "bylo", "ustaw", "jak", "sprawdz", "czytaj", "etap", "do", "kotwica", "trzyma")      # co z zapisu trafia do dziennika
REG_TTL = 1800           # rejestr HA odświeżamy najwyżej co 30 min (strażnik działa co minutę)

_REG = {"t": -1e9, "v": {}}


# ---------------------------------------------------------------------------------------------------------------
# Plan → decyzja (ta sama dla wszystkich marek)
# ---------------------------------------------------------------------------------------------------------------
def charge_block(plan: list[dict], now: datetime) -> dict | None:
    """Najbliższy spójny blok ładowania Z SIECI w ciągu AHEAD_H → {od, do (datetime), cel %}. None = plan nie ładuje z sieci."""
    block = []
    for p in plan or []:
        try:
            t = datetime.fromisoformat(p["t"])
        except (KeyError, ValueError, TypeError):
            continue
        if t + timedelta(minutes=30) <= now:
            continue
        if t + timedelta(minutes=30) > now + timedelta(hours=AHEAD_H):      # dalej okno objęłoby też „teraz”
            break
        if p.get("stan") == "charge" and (p.get("import") or 0) > 1e-6:
            block.append((t, p))
        elif block:
            break
    if not block:
        return None
    cel = min(100, int(round(max(float(p.get("bateria") or 0) for _, p in block))) + 1)
    return {"od": block[0][0], "do": block[-1][0] + timedelta(minutes=30), "cel": cel}


def tani_ciag(plan: list[dict], now: datetime) -> list[tuple[datetime, dict]]:
    """Trwające albo najbliższe tanie godziny z planu, bez przerwy i w jednej cenie."""
    out = []
    for p in plan or []:
        try:
            t = datetime.fromisoformat(p["t"])
        except (KeyError, ValueError, TypeError):
            continue
        if t + timedelta(minutes=30) <= now:
            continue
        if t + timedelta(minutes=30) > now + timedelta(hours=AHEAD_H):
            break
        if p.get("tanie") and p.get("stan") != "export" and (not out or abs((p.get("cena") or 0) - (out[0][1].get("cena") or 0)) < .01):
            out.append((t, p))
        elif out:
            break
    return out


def z_trzymaniem(block: dict | None, plan: list[dict], now: datetime, dno: float = 0) -> dict | None:
    """Auto albo woda biorą prąd z sieci w tanich godzinach: okno falownika obejmuje je całe, bo po dojściu do celu bateria w oknie stoi,
    a za oknem zasilałaby auto. Bez ładowania w planie cel to obecny poziom. Dla falowników, które mają cel (SOC) okna."""
    ciag = tani_ciag(plan, now)
    if not ciag:
        return block
    od, do = ciag[0][0], ciag[-1][0] + timedelta(minutes=30)
    if block and block["od"] < do and block["do"] > od:
        cena = next((p.get("cena") for p in plan if p.get("t") == block["od"].strftime("%Y-%m-%dT%H:%M")), None)
        return {**block, "od": min(od, block["od"]), "do": max(do, block["do"])} if cena is None or abs(cena - (ciag[0][1].get("cena") or 0)) < .01 else block
    cel = int(round(float(ciag[0][1].get("bateria") or 0)))
    return {"od": od, "do": do, "cel": min(100, cel)} if cel > dno + 1 else block


def pilnuje(store, devices: list[dict]) -> bool:
    """Czy eManager steruje autem albo grzałką: tylko wtedy bateria musi stać przez całe tanie godziny."""
    on = store.control_copy().get("urzadzenia") or {}
    return any(d.get("kategoria") in ("ev", "ciepla_woda") and on.get(d.get("kategoria")) for d in devices or [])


def _mins(v) -> int | None:
    """„1:00”, „01:00”, „01:00:00” → minuty od północy."""
    try:
        parts = str(v).strip().split(":")
        return (int(parts[0]) % 24) * 60 + int(parts[1])
    except (ValueError, IndexError, TypeError):
        return None


def _hms(m: int) -> str:
    return f"{(m // 60) % 24:02d}:{m % 60:02d}:00"


def _inside(x: int, a: int, b: int) -> bool:
    """x w [a, b) na tarczy zegara (przez północ)."""
    return a != b and (x - a) % 1440 < (b - a) % 1440


def _between(x: int, a: int, b: int) -> bool:
    """x ściśle pomiędzy a i b na tarczy zegara (sąsiednie programy Deye)."""
    return a != b and 0 < (x - a) % 1440 < (b - a) % 1440


# ---------------------------------------------------------------------------------------------------------------
# Encje wybranego falownika
# ---------------------------------------------------------------------------------------------------------------
def registry(client) -> dict:
    """Rejestr HA (integracja, stały klucz, urządzenie). Ten sam, który ma interfejs; inaczej pobierany co 30 min."""
    from . import drivers as DRV
    if DRV.REG:
        return DRV.REG
    if _time.monotonic() - _REG["t"] > REG_TTL:
        _REG["t"] = _time.monotonic()
        try:
            _REG["v"] = client.registry()
        except Exception:  # noqa: BLE001 – bez rejestru nie sterujemy (nie zgadujemy po nazwach)
            _REG["v"] = {}
    return _REG["v"]


def inverter_entities(brand: str, devices: list[dict], states: dict, reg: dict) -> list[dict] | None:
    """Encje TYLKO z falownika, którego używa eManager (ten sam wybór, co przy dodawaniu falownika)."""
    from . import devices as DV
    from . import inverters as INV
    from .drivers import DRIVERS
    ents = DV.entity_list(states, reg)
    dev = next((d for d in devices if d.get("kategoria") == "falownik"), None)
    used = [e for e in ((dev or {}).get("encje") or {}).values() if e]
    sc = INV.scope(brand, ents, used=used)
    if not sc or sc.get("stan") not in ("ok", "nie_odpowiada") or not sc.get("ids"):
        return None
    mine = [e for e in ents if e["id"] in sc["ids"]]
    # ustawienia w osobnej integracji (Solis Cloud Control): tylko urządzenie o TYM SAMYM numerze seryjnym
    if other := (DRIVERS.get(brand) or {}).get("zapis_przez"):
        uids = [e["uid"].lower() for e in mine if e.get("uid")]
        mine += [e for e in ents if e.get("platforma") == other and e.get("sn") and any(u.startswith(e["sn"].lower()) for u in uids)]
    return mine


def find(es: list[dict], key: str, domains: tuple = ()) -> dict | None:
    """Encja o stałym kluczu integracji: najpierw klucz (translation_key), potem koniec unique_id, na końcu entity_id."""
    key = key.lower()
    pool = [e for e in es if not domains or e["domena"] in domains]
    for test in (lambda e: (e.get("klucz") or "").lower() == key,
                 lambda e: (e.get("uid") or "").lower() == key or (e.get("uid") or "").lower().endswith("_" + key),
                 lambda e: e["id"].split(".", 1)[1].lower().endswith("_" + key) or e["id"].split(".", 1)[1].lower() == key):
        hit = [e for e in pool if test(e)]
        if hit:
            return sorted(hit, key=lambda e: len(e["id"]))[0]
    return None


def _st(states: dict, e: dict | None) -> dict:
    return states.get((e or {}).get("id") or "") or {}


def _w(rola: str, e: dict, bylo, ustaw, pl: str, en: str, call: tuple, jak: str = "tekst", encja: str | None = None,
       sprawdz=None) -> dict:
    """Jeden zapis: co, gdzie, z czego na co, którą akcją HA, i jak potwierdzić (num / czas / tekst / poczatek / fox / brak).
    „sprawdz” = czego szukać w stanie encji przy odczycie kontrolnym (domyślnie to, co ustawiamy)."""
    return {"rola": rola, "encja": encja or e["id"], "bylo": bylo, "ustaw": ustaw, "co": {"pl": pl, "en": en},
            "call": call, "jak": jak, "sprawdz": ustaw if sprawdz is None else sprawdz}


def matches(state, want, how: str) -> bool:
    if how == "num":
        a, b = _num(state), _num(want)
        return a is not None and b is not None and abs(a - b) < 0.5
    if how == "nie":                              # polecenie „zakończ”: ma być cokolwiek innego
        return str(state).strip().lower() not in (str(want).strip().lower(), "", "none", "unknown", "unavailable")
    if how == "moc":                              # falownik zaokrągla moc (np. do całych %)
        a, b = _num(state), _num(want)
        return a is not None and b is not None and abs(a - b) <= 0.03 * abs(b) + 0.05
    if how == "czas":
        return _mins(state) is not None and _mins(state) == _mins(want)
    if how == "poczatek":
        return str(state or "").lower().startswith(str(want).lower())
    return str(state or "").strip().lower() == str(want).strip().lower()


# ---------------------------------------------------------------------------------------------------------------
# Profil: programy Deye (Solarman „deye_hybrid / deye_p3” i dodatek Sunsynk – te same rejestry)
# ---------------------------------------------------------------------------------------------------------------
def _flags(opt: str) -> tuple[bool, bool]:
    """Opcja „ładowanie” programu → (z sieci, z generatora). Solarman: Disabled/Grid/Generator/Both;
    Sunsynk: No Grid or Gen / Allow Grid / Allow Gen / Allow Grid & Gen."""
    o = str(opt).lower()
    if o in ("disabled", "none", "off") or o.startswith("no "):
        return False, False
    if o == "both":
        return True, True
    return "grid" in o, "gen" in o


def _opt_with(options: list, grid: bool, gen: bool) -> str | None:
    for o in options or []:
        if _flags(o) == (grid, gen):
            return o
    return None


def deye_programs(es, states, want, now, soc, cfg) -> tuple[list[dict], dict | None]:
    sun = find(es, "prog1_time") is not None
    k_time, k_soc, k_chg = (("prog{}_time", "prog{}_capacity", "prog{}_charge") if sun else
                            ("program_{}_time", "program_{}_soc", "program_{}_charging"))
    T, S, C = ([find(es, k.format(i)) for i in range(1, 7)] for k in (k_time, k_soc, k_chg))
    if not all(T) or not all(C):
        return [], {"pl": "Nie widzę 6 programów (godzina i „ładowanie”) w tym falowniku.", "en": "I can't see the 6 programs (time and “charging”) on this inverter."}
    times = [_mins(_st(states, e).get("state")) for e in T]
    if any(t is None for t in times):
        return [], {"pl": "Godziny programów nie mają teraz wartości – falownik nie odpowiada.", "en": "The program times have no value right now – the inverter isn't responding."}
    out: list[dict] = []
    tou = find(es, "time_of_use", ("select",))
    tou_off = tou is not None and str(_st(states, tou).get("state")).lower() == "disabled"
    if want:
        a, b = want["od"].hour * 60 + want["od"].minute, want["do"].hour * 60 + want["do"].minute
        moved = set()
        for edge in (a, b):                      # przesuń najbliższy program na początek / koniec okna (bez psucia kolejności)
            if edge in times:
                moved.add(times.index(edge))
                continue
            for i in sorted(range(6), key=lambda k: min((times[k] - edge) % 1440, (edge - times[k]) % 1440)):
                if i in moved or not _between(edge, times[(i - 1) % 6], times[(i + 1) % 6]):
                    continue
                e = T[i]
                if e["domena"] == "time":
                    call = ("time", "set_value", {"entity_id": e["id"], "time": _hms(edge)})
                else:                            # Sunsynk: godzina jest listą (select) – tylko dozwolona opcja
                    opt = next((o for o in (_st(states, e).get("attributes") or {}).get("options") or [] if _mins(o) == edge), None)
                    if not opt:
                        continue
                    call = ("select", "select_option", {"entity_id": e["id"], "option": opt})
                out.append(_w(f"program_{i + 1}_czas", e, _st(states, e).get("state"), _hms(edge)[:5],
                              f"Program {i + 1} – godzina", f"Program {i + 1} – time", call, "czas"))
                times[i] = edge
                moved.add(i)
                break
    low = _num(_st(states, find(es, "battery_low_capacity" if sun else "battery_low_soc", ("number",))).get("state"))
    low = int(low) if low is not None and float(low).is_integer() else low
    if low is None:
        return [], {"pl": "Nie widzę „Battery Low SOC” w tym falowniku – bez niego programy mogłyby trzymać baterię pełną.",
                    "en": "I can't see “Battery Low SOC” on this inverter – without it the programs could keep the battery full."}
    for i in range(6):                           # które programy ładują z sieci
        mid = (times[i] + ((times[(i + 1) % 6] - times[i]) % 1440 or 1440) // 2) % 1440
        grid = bool(want) and _inside(mid, want["od"].hour * 60 + want["od"].minute, want["do"].hour * 60 + want["do"].minute)
        st = _st(states, C[i])
        cur = st.get("state")
        g, gen = _flags(cur)
        if g != grid:
            opt = _opt_with((st.get("attributes") or {}).get("options") or [], grid, gen)
            if opt:
                out.append(_w(f"program_{i + 1}_siec", C[i], cur, opt, f"Program {i + 1} – ładowanie", f"Program {i + 1} – charging",
                              ("select", "select_option", {"entity_id": C[i]["id"], "option": opt})))
        if grid and S[i] and not matches(_st(states, S[i]).get("state"), want["cel"], "num"):
            out.append(_w(f"program_{i + 1}_soc", S[i], _st(states, S[i]).get("state"), want["cel"],
                          f"Program {i + 1} – SOC", f"Program {i + 1} – SOC",
                          ("number", "set_value", {"entity_id": S[i]["id"], "value": want["cel"]}), "num"))
        elif not grid and S[i]:
            # W programie bez sieci SOC to poziom, poniżej którego bateria NIE oddaje prądu domowi. Plan zakłada, że
            # bateria pracuje do swojego minimum, więc dostaje „Battery Low SOC” (jak przy wyłączonym Time of Use).
            # Bez tego np. 100% w programie od 13:00 trzymałoby baterię pełną do wieczora, a dom brałby z sieci.
            if low is not None and not matches(_st(states, S[i]).get("state"), low, "num"):
                out.append(_w(f"program_{i + 1}_soc", S[i], _st(states, S[i]).get("state"), low,
                              f"Program {i + 1} – SOC", f"Program {i + 1} – SOC",
                              ("number", "set_value", {"entity_id": S[i]["id"], "value": low}), "num"))
    if want:
        sw = find(es, "grid_charge_enabled" if sun else "battery_grid_charging", ("switch",))
        if sw and str(_st(states, sw).get("state")).lower() == "off":
            out.append(_w("ladowanie_z_sieci", sw, "off", "on", "Ładowanie z sieci", "Grid charging",
                          ("switch", "turn_on", {"entity_id": sw["id"]})))
        if tou_off:
            opts = (_st(states, tou).get("attributes") or {}).get("options") or []
            on = next((o for o in ("Week", "Enabled") if o in opts), None)
            if on:
                out.append(_w("time_of_use", tou, "Disabled", on, "Time of Use", "Time of Use",
                              ("select", "select_option", {"entity_id": tou["id"], "option": on})))
    return out, None


# ---------------------------------------------------------------------------------------------------------------
# Profil: jedno okno ładowania (inne falowniki przez Solarman)
# ---------------------------------------------------------------------------------------------------------------
WINDOWS = (   # (nazwa, start, koniec, włącznik switch, wybór select (opcja: ładuj), SOC, przycisk „zapisz program”)
    ("sofar_g3hyd", "timed_charge_start", "timed_charge_end", None, ("timed_control", "Charge"), None, "timed_set_program"),
    ("kstar", "battery_grid_charging_start", "battery_grid_charging_end", "battery_grid_charging", None, "battery_grid_max_charge", None),
    ("afore", "timed_charge_1_start", "timed_charge_1_end", None, None, "timed_max_charge", None),
    ("sofar_hybrid", "program_start", "program_end", "program", None, "program_soc", None),
    ("solis_solarman", "timed_charge_start", "timed_charge_end", None, None, None, None),
)


def window_profile(es, states, want, now, soc, cfg) -> tuple[list[dict], dict | None]:
    for name, k_a, k_b, k_sw, k_sel, k_soc, k_btn in WINDOWS:
        A, B = find(es, k_a, ("time",)), find(es, k_b, ("time",))
        if not (A and B) or (k_sel and not find(es, k_sel[0], ("select",))):
            continue
        out: list[dict] = []
        sw = find(es, k_sw, ("switch",)) if k_sw else None
        sel = find(es, k_sel[0], ("select",)) if k_sel else None
        if want:
            a, b = _hms(want["od"].hour * 60 + want["od"].minute), _hms(want["do"].hour * 60 + want["do"].minute)
        elif sw or sel:
            a = b = None                                  # wyłączamy włącznikiem, okna nie ruszamy
        else:
            a = b = "00:00:00"                            # bez włącznika: puste okno = brak ładowania z sieci
        for e, v, rola, pl, en in ((A, a, "okno_start", "Start ładowania", "Charge start"), (B, b, "okno_koniec", "Koniec ładowania", "Charge end")):
            if v is not None and not matches(_st(states, e).get("state"), v, "czas"):
                out.append(_w(rola, e, _st(states, e).get("state"), v[:5], pl, en,
                              ("time", "set_value", {"entity_id": e["id"], "time": v}), "czas"))
        if sw:
            want_sw = "on" if want else "off"
            if str(_st(states, sw).get("state")).lower() != want_sw:
                out.append(_w("ladowanie_z_sieci", sw, _st(states, sw).get("state"), want_sw, "Ładowanie z sieci", "Grid charging",
                              ("switch", "turn_" + want_sw, {"entity_id": sw["id"]})))
        if sel:
            st = _st(states, sel)
            cur, opts = str(st.get("state")), (st.get("attributes") or {}).get("options") or []
            charge = "charge" in cur.lower() or cur.lower() == "both"
            if want and not charge:
                opt = "Both" if cur.lower() == "discharge" and "Both" in opts else k_sel[1]
            elif not want and charge:
                opt = "Discharge" if cur.lower() == "both" and "Discharge" in opts else "Disable"
            else:
                opt = None
            if opt and opt in opts:
                out.append(_w("ladowanie_z_sieci", sel, cur, opt, "Ładowanie czasowe", "Timed charging",
                              ("select", "select_option", {"entity_id": sel["id"], "option": opt})))
        if want and k_soc and (e := find(es, k_soc, ("number",))) and not matches(_st(states, e).get("state"), want["cel"], "num"):
            out.append(_w("soc", e, _st(states, e).get("state"), want["cel"], "Ładuj do (SOC)", "Charge to (SOC)",
                          ("number", "set_value", {"entity_id": e["id"], "value": want["cel"]}), "num"))
        if out and k_btn and (btn := find(es, k_btn, ("button",))):
            out.append(_w("zapisz_program", btn, None, "naciśnięty", "Zapisz program", "Save program",
                          ("button", "press", {"entity_id": btn["id"]}), "brak"))
        return out, None
    return [], {"pl": "Nie widzę w tym falowniku ustawień okna ładowania z sieci.", "en": "I can't see grid-charge window settings on this inverter."}


# ---------------------------------------------------------------------------------------------------------------
# Profile „na żądanie”: ładuj teraz / przestań (Huawei, Sigenergy, SolarEdge)
# ---------------------------------------------------------------------------------------------------------------
def _active(want, now, soc, running: bool) -> bool:
    """Teraz trwa blok ładowania z sieci, a do celu brakuje. Już trwające ładowanie trwa do celu (bez przełączania co minutę)."""
    if not want or not want["od"] <= now < want["do"]:
        return False
    if soc is None:
        return True
    return soc < want["cel"] - (0 if running else START_GAP)


def _ours(store, encja: str, value: str) -> bool:
    """Czy to eManager (dziś lub wczoraj) włączył ten stan – cudzych ustawień nie wyłączamy."""
    for w in reversed(store.writes_copy()):
        for r in w.get("zmiany") or []:
            if r.get("encja") == encja:
                return w.get("zrodlo") == "auto" and str(r.get("ustaw")).lower().startswith(str(value).lower())
    return False


def huawei(es, states, want, now, soc, cfg, store=None, trzymaj=False) -> tuple[list[dict], dict | None]:
    batts = {e["urzadzenie"] for e in es if (e.get("klucz") or "") in ("storage_state_of_capacity",) and e.get("urzadzenie")}
    if not batts:
        return [], {"pl": "Nie widzę baterii Huawei w tym falowniku.", "en": "I can't see a Huawei battery on this inverter."}
    out, problem = [], None
    for dev in sorted(batts):
        mine = [e for e in es if e.get("urzadzenie") == dev]
        summ = find(mine, "forcible_charge_summary", ("sensor",)) or find(es, "forcible_charge_summary", ("sensor",))
        if not summ:
            problem = {"pl": "Brak czujnika „Forcible charge” – w integracji Huawei Solar włącz zmianę ustawień (uprawnienia do zapisu).", "en": "No “Forcible charge” sensor – enable settings changes (write access) in the Huawei Solar integration."}
            continue
        cur = str(_st(states, summ).get("state") or "")
        running = cur.lower().startswith("charging")
        if _active(want, now, soc, running):
            sw = find(es, "storage_charge_from_grid_function", ("switch",))
            if sw and str(_st(states, sw).get("state")).lower() == "off":
                out.append(_w("ladowanie_z_sieci", sw, "off", "on", "Ładowanie z sieci", "Charge from grid",
                              ("switch", "turn_on", {"entity_id": sw["id"]})))
            tgt = _num((_st(states, summ).get("attributes") or {}).get("target_soc"))
            if not running or (tgt is not None and abs(tgt - want["cel"]) >= SOC_STEP):
                p = _num(_st(states, find(es, "storage_maximum_charging_power", ("number",))).get("state")) \
                    or getattr(cfg, "charge_w", None) or 2500
                out.append(_w("wymuszone_ladowanie", summ, cur, f"Charging {int(p)} W → {want['cel']}%",
                              "Wymuszone ładowanie", "Forcible charge",
                              ("huawei_solar", "forcible_charge_soc", {"device_id": dev, "target_soc": want["cel"], "power": str(int(p))}),
                              "poczatek", sprawdz="Charging"))
                out[-1]["cel"] = running               # trwa już – to tylko nowy cel, może poczekać
        elif running and store is not None and _ours(store, summ["id"], "charging"):
            out.append(_w("wymuszone_ladowanie", summ, cur, "Stopped", "Wymuszone ładowanie", "Forcible charge",
                          ("huawei_solar", "stop_forcible_charge", {"device_id": dev}), "poczatek"))
        lim = find(mine, "storage_maximum_discharging_power", ("number",))      # po naładowaniu: bateria nie oddaje, dopóki jest tanio
        moc = _num(_st(states, lim).get("state"))
        if lim and moc is not None and store is not None:
            bylo = _przed(store, lim["id"], 0)
            ile = 0 if trzymaj and moc > 0 else bylo if not trzymaj and moc == 0 and bylo else None
            if ile is not None:
                out.append(_w("trzymanie_baterii", lim, _st(states, lim).get("state"), ile, "Maks. moc rozładowania", "Max discharge power",
                              ("number", "set_value", {"entity_id": lim["id"], "value": ile}), "num"))
    return out, problem


def _przed(store, encja: str, nasze) -> float | None:
    """Wartość sprzed naszego zapisu – tylko gdy ostatni zapis tej encji jest nasz i nadal obowiązuje."""
    for w in reversed(store.writes_copy()):
        for r in w.get("zmiany") or []:
            if r.get("encja") == encja:
                return _num(r.get("bylo")) if w.get("zrodlo") == "auto" and _num(r.get("ustaw")) == nasze else None
    return None


def sigen(es, states, want, now, soc, cfg, store=None, trzymaj=False) -> tuple[list[dict], dict | None]:
    sw, sel = find(es, "plant_remote_ems_enable", ("switch",)), find(es, "plant_remote_ems_control_mode", ("select",))
    if not sw or not sel:
        return [], {"pl": "Włącz w Home Assistant encje „Remote EMS” Sigenergy (domyślnie są wyłączone).", "en": "Enable the Sigenergy “Remote EMS” entities in Home Assistant (they're off by default)."}
    on = str(_st(states, sw).get("state")).lower() == "on"
    mode = str(_st(states, sel).get("state") or "")
    GRID, STOI = "Command Charging (Grid First)", "Standby"
    running = on and mode == GRID
    out = []
    if _active(want, now, soc, running):
        if not on:
            out.append(_w("zdalny_ems", sw, "off", "on", "Zdalne sterowanie (EMS)", "Remote EMS", ("switch", "turn_on", {"entity_id": sw["id"]})))
        if mode != GRID:
            out.append(_w("tryb_ems", sel, mode, GRID, "Tryb EMS", "EMS mode", ("select", "select_option", {"entity_id": sel["id"], "option": GRID})))
    elif trzymaj and (not on or store is not None and _ours(store, sw["id"], "on")):       # cel osiągnięty: bateria stoi do końca tanich godzin
        if mode != STOI:
            out.append(_w("tryb_ems", sel, mode, STOI, "Tryb EMS", "EMS mode", ("select", "select_option", {"entity_id": sel["id"], "option": STOI})))
        if not on:
            out.append(_w("zdalny_ems", sw, "off", "on", "Zdalne sterowanie (EMS)", "Remote EMS", ("switch", "turn_on", {"entity_id": sw["id"]})))
    elif on and store is not None and _ours(store, sw["id"], "on"):
        out.append(_w("zdalny_ems", sw, "on", "off", "Zdalne sterowanie (EMS)", "Remote EMS", ("switch", "turn_off", {"entity_id": sw["id"]})))
    return out, None


def solaredge(es, states, want, now, soc, cfg, store=None, trzymaj=False) -> tuple[list[dict], dict | None]:
    ctl, cmd = find(es, "storage_control_mode", ("select",)), find(es, "storage_command_mode", ("select",))
    if not ctl or not cmd:
        return [], {"pl": "Włącz w integracji SolarEdge Modbus Multi „Storage Control” (sterowanie baterią).", "en": "Enable “Storage Control” in the SolarEdge Modbus Multi integration."}
    pol = find(es, "ac_charge_policy", ("select",))
    if pol and str(_st(states, pol).get("state")).lower() == "disabled":
        return [], {"pl": "W falowniku SolarEdge ładowanie z sieci jest zablokowane („AC Charge Policy: Disabled”).", "en": "Grid charging is blocked on the SolarEdge inverter (“AC Charge Policy: Disabled”)."}
    c_now, m_now = str(_st(states, ctl).get("state") or ""), str(_st(states, cmd).get("state") or "")
    CHG = "Charge from Solar Power and Grid"
    running = c_now == "Remote Control" and m_now == CHG
    out = []
    laduj = _active(want, now, soc, running)
    if laduj or trzymaj and (c_now != "Remote Control" or store is not None and _ours(store, ctl["id"], "remote control")):
        CHG = CHG if laduj else "Charge from Solar Power"         # cel osiągnięty: bateria bierze najwyżej słońce i niczego nie oddaje
        if c_now != "Remote Control":
            out.append(_w("sterowanie_baterii", ctl, c_now, "Remote Control", "Sterowanie baterią", "Storage control mode",
                          ("select", "select_option", {"entity_id": ctl["id"], "option": "Remote Control"})))
        remote = c_now == "Remote Control"        # polecenie i jego czas są dostępne w HA dopiero po włączeniu „Remote Control”
        if m_now != CHG and (remote or m_now.lower() != "unavailable"):
            out.append(_w("polecenie_baterii", cmd, m_now, CHG, "Polecenie dla baterii", "Storage command mode",
                          ("select", "select_option", {"entity_id": cmd["id"], "option": CHG})))
        tmo = find(es, "storage_command_timeout", ("number",))
        if tmo and (remote or str(_st(states, tmo).get("state")).lower() != "unavailable") and (_num(_st(states, tmo).get("state")) or 0) < 600:
            out.append(_w("czas_polecenia", tmo, _st(states, tmo).get("state"), 3600, "Czas polecenia", "Command timeout",
                          ("number", "set_value", {"entity_id": tmo["id"], "value": 3600}), "num"))
    elif c_now == "Remote Control" and store is not None and _ours(store, ctl["id"], "remote control"):
        back = next((r.get("bylo") for w in reversed(store.writes_copy()) for r in w.get("zmiany") or []
                     if r.get("encja") == ctl["id"] and str(r.get("ustaw")) == "Remote Control"), None) or "Maximize Self Consumption"
        out.append(_w("sterowanie_baterii", ctl, c_now, back, "Sterowanie baterią", "Storage control mode",
                      ("select", "select_option", {"entity_id": ctl["id"], "option": back})))
    return out, None


def foxess(es, states, want, now, soc, cfg, store=None) -> tuple[list[dict], dict | None]:
    s1, e1 = find(es, "time_period_1_start"), find(es, "time_period_1_end")
    f1, f2 = find(es, "time_period_1_enable_force_charge"), find(es, "time_period_2_enable_force_charge")
    if not (s1 and e1 and f1):
        return [], {"pl": "Nie widzę okresów ładowania Fox ESS (Period 1) w tym falowniku.", "en": "I can't see the Fox ESS charge periods (Period 1) on this inverter."}
    s2, e2 = find(es, "time_period_2_start"), find(es, "time_period_2_end")
    g1, g2 = find(es, "time_period_1_enable_charge_from_grid"), find(es, "time_period_2_enable_charge_from_grid")
    if want:
        a, b = want["od"].hour * 60 + want["od"].minute, want["do"].hour * 60 + want["do"].minute
        per = [(a, b)] if a < b else [(a, 1439), (0, b)] if b > 0 else [(a, 1439)]
    else:
        per = []
    wanted = [{"enable_force_charge": True, "enable_charge_from_grid": True, "start": _hms(x), "end": _hms(y)} for x, y in per]
    while len(wanted) < 2:
        wanted.append({"enable_force_charge": False, "enable_charge_from_grid": False})
    now_ = []
    for s, e, f, g in ((s1, e1, f1, g1), (s2, e2, f2, g2)):
        on = str(_st(states, f).get("state")).lower() == "on" if f else False
        now_.append({"on": on, "grid": str(_st(states, g).get("state")).lower() == "on" if g else on,
                     "a": _mins(_st(states, s).get("state")) if s else None, "b": _mins(_st(states, e).get("state")) if e else None})
    same = all((w["enable_force_charge"] == c["on"]) and (not w["enable_force_charge"] or
               (c["grid"] and c["a"] == _mins(w["start"]) and c["b"] == _mins(w["end"]))) for w, c in zip(wanted, now_))
    if same:
        return [], None
    dev = s1.get("urzadzenie")
    show = f"{wanted[0]['start'][:5]}–{(wanted[-1] if len(per) > 1 else wanted[0])['end'][:5]}" if per else "wyłączone"
    was = f"{_hms(now_[0]['a'])[:5]}–{_hms(now_[0]['b'])[:5]}" if now_[0]["on"] and now_[0]["a"] is not None else "wyłączone"
    return [_w("okresy_ladowania", s1, was, show, "Okresy ładowania z sieci", "Grid charge periods",
               ("foxess_modbus", "update_all_charge_periods", {"inverter": dev, "charge_periods": wanted}), "fox",
               encja=s1["id"])], None


# ---------------------------------------------------------------------------------------------------------------
# Profil: Solis przez chmurę (integracja Solis Cloud Control)
# ---------------------------------------------------------------------------------------------------------------
SOLIS_OFF = "00:00-00:00"


def solis_slots(es: list[dict]) -> tuple[dict | None, bool, dict]:
    """→ (pole godzin slotu 1, czy nowszy układ: 6 slotów z włącznikiem i SOC, {numer slotu: pole godzin})."""
    cc = [e for e in es if e.get("platforma") == "solis_cloud_control"]
    new = find(cc, "slot1_charge_switch", ("switch",)) is not None
    T = {i: find(cc, f"slot{i}_charge_time" + ("" if new else "_v1"), ("text",)) or find(cc, f"slot{i}_charge_time", ("text",))
         for i in range(1, 7 if new else 4)}
    return T[1], new, {i: e for i, e in T.items() if e}


def _slot(v) -> tuple[int, int] | None:
    """„01:00-05:30” → (60, 330); puste okno albo brak odczytu → None."""
    a, _, b = str(v or "").replace("–", "-").partition("-")
    x, y = _mins(a), _mins(b)
    return None if x is None or y is None or x == y else (x, y)


def solis_cloud(es, states, want, now, soc, cfg) -> tuple[list[dict], dict | None]:
    slot, new, slots = solis_slots(es)
    if not slot:
        return [], {"pl": "Do Sterowania zainstaluj w Home Assistant integrację „Solis Cloud Control” (HACS) i wybierz w niej ten sam falownik.",
                    "en": "For Control, install the “Solis Cloud Control” integration (HACS) in Home Assistant and choose the same inverter in it."}
    fresh = _num(_st(states, find(es, "timestamp_measurements_received", ("sensor",))).get("state"))
    if fresh is not None and _time.time() - fresh > CLOUD_STALE_MIN * 60:
        return [], {"pl": "Chmura Solisa od dawna nie dostała danych z falownika. Czekam, aż wrócą – do tego czasu nic nie zmieniam.",
                    "en": "SolisCloud hasn't had data from the inverter for a while. Waiting for it to return – nothing is changed until then."}
    cc = [e for e in es if e.get("platforma") == "solis_cloud_control"]

    def val(e):
        return str(_st(states, e).get("state") or "")

    def switch(rola, e, to, pl, en):
        return _w(rola, e, val(e), to, pl, en, ("switch", "turn_" + to, {"entity_id": e["id"]}))
    sw = find(cc, "slot1_charge_switch", ("switch",)) if new else None
    if not want:
        if sw:                                            # wyłączamy włącznikiem, godzin nie ruszamy
            return ([switch("slot_1", sw, "off", "Slot 1 – ładowanie", "Slot 1 – charging")] if val(sw).lower() == "on" else []), _solis_other(states, cc, slots, new)
        out = [] if val(slot) == SOLIS_OFF else [_w("slot_1_okno", slot, val(slot), SOLIS_OFF, "Slot 1 – godziny ładowania", "Slot 1 – charge hours",
                                                    ("text", "set_value", {"entity_id": slot["id"], "value": SOLIS_OFF}))]
        if _slot(val(slot)) is None and val(slot).lower() not in ("", "unknown", "unavailable"):
            out = []                                      # okno już puste (np. 05:00-05:00)
        return out, _solis_other(states, cc, slots, new)
    if val(find(cc, "storage_mode", ("select",))) in ("Off-Grid", "Peak-Shaving"):
        return [], {"pl": "Falownik jest w trybie „Off-Grid” albo „Peak-Shaving”, w którym nie ładuje według godzin. Przełącz go na „Self-Use” albo „Feed-In Priority”.",
                    "en": "The inverter is in “Off-Grid” or “Peak-Shaving” mode, which doesn't charge by the clock. Switch it to “Self-Use” or “Feed-In Priority”."}
    amps = find(cc, "slot1_charge_current" + ("" if new else "_v1"), ("number",)) or find(cc, "slot1_charge_current", ("number",))
    if amps and _num(val(amps)) == 0:
        return [], {"pl": "Prąd ładowania w slocie 1 to 0 A, więc bateria nie ładowałaby się z sieci. Ustaw go raz w Urządzeniach → Prąd baterii.",
                    "en": "The slot 1 charge current is 0 A, so the battery wouldn't charge from the grid. Set it once in Devices → Battery current."}
    out: list[dict] = []
    tou = None if new else find(cc, "time_of_use_switch", ("switch",))
    if tou and val(tou).lower() == "off":
        for i in range(1, 4):                             # Time of Use włącza też rozładowanie według godzin – nie robimy tego za plecami
            d = find(cc, f"slot{i}_discharge_time_v1", ("text",)) or find(cc, f"slot{i}_discharge_time", ("text",))
            a = find(cc, f"slot{i}_discharge_current_v1", ("number",)) or find(cc, f"slot{i}_discharge_current", ("number",))
            if _slot(val(d)) and _num(val(a)) != 0:
                return [], {"pl": f"„Time of Use” jest wyłączone, a w slocie {i} są godziny rozładowania baterii – po włączeniu zaczęłyby działać. Wyczyść je albo włącz „Time of Use” sam.",
                            "en": f"“Time of Use” is off and slot {i} has battery discharge hours that would become active. Clear them, or switch “Time of Use” on yourself."}
    grid = find(cc, "allow_grid_charging", ("switch",))
    if grid and val(grid).lower() == "off":
        out.append(switch("ladowanie_z_sieci", grid, "on", "Ładowanie z sieci", "Grid charging"))
    span = f"{want['od']:%H:%M}-{want['do']:%H:%M}"
    if val(slot) != span:
        out.append(_w("slot_1_okno", slot, val(slot), span, "Slot 1 – godziny ładowania", "Slot 1 – charge hours",
                      ("text", "set_value", {"entity_id": slot["id"], "value": span})))
    if new and (e := find(cc, "slot1_charge_soc", ("number",))):
        a = _st(states, e).get("attributes") or {}        # zakres zależy od granic baterii ustawionych w falowniku
        cel = int(max(_num(a.get("min")) or 0, min(_num(a.get("max")) or 100, want["cel"])))
        if not matches(val(e), cel, "num"):
            out.append(_w("slot_1_soc", e, val(e), cel, "Slot 1 – ładuj do (SOC)", "Slot 1 – charge to (SOC)",
                          ("number", "set_value", {"entity_id": e["id"], "value": cel}), "num"))
    if tou and val(tou).lower() == "off":
        out.append(switch("time_of_use", tou, "on", "Time of Use", "Time of Use"))
    if sw and val(sw).lower() == "off":                   # włącznik na końcu: slot rusza dopiero z nowymi godzinami i celem
        out.append(switch("slot_1", sw, "on", "Slot 1 – ładowanie", "Slot 1 – charging"))
    return out, _solis_other(states, cc, slots, new)


def _solis_other(states, cc, slots, new) -> dict | None:
    """Inne sloty ładowania są użytkownika – nie ruszamy ich, ale mówimy, że bateria będzie się ładować także wtedy."""
    on = [str(i) for i, e in slots.items() if i > 1 and _slot(_st(states, e).get("state"))
          and (not new or str(_st(states, find(cc, f"slot{i}_charge_switch", ("switch",))).get("state")).lower() == "on")]
    if not on:
        return None
    return {"pl": f"eManager ustawia tylko slot 1. Włączone są też inne godziny ładowania (slot {', '.join(on)}) – bateria ładuje się wtedy poza planem. Wyłącz je w aplikacji Solisa.",
            "en": f"eManager only sets slot 1. Other charge hours are on too (slot {', '.join(on)}), so the battery also charges outside the plan. Switch them off in the Solis app."}


# ---------------------------------------------------------------------------------------------------------------
# Który profil – po integracji i po tym, jakie ustawienia ma wybrany falownik
# ---------------------------------------------------------------------------------------------------------------
def profile(brand: str, es: list[dict]):
    from . import marki as MK
    if brand in MK.OKNEM:
        return MK.okno(brand), brand
    if brand in MK.NA_ZADANIE:
        return MK.na_zadanie(brand), brand
    if brand == "huawei_solar":
        return huawei, "huawei"
    if brand == "sigenergy":
        return sigen, "sigenergy"
    if brand == "solaredge_modbus":
        return solaredge, "solaredge"
    if brand == "foxess_modbus":
        return foxess, "foxess"
    if brand == "solis_cloud":
        return solis_cloud, "solis_chmura"
    if brand in ("deye_solarman", "sunsynk_kellerza"):
        if find(es, "prog1_time") or find(es, "program_1_time"):
            return deye_programs, "programy"
        return window_profile, "okno"
    return None, None


def stoi_na_celu(client, brand: str, devices: list[dict], states: dict) -> bool:
    """Czy po dojściu do celu bateria stoi do końca godzin ładowania, a dom bierze z sieci: GivEnergy oraz programy Deye i Sunsynk.
    Bez pewności „nie”: plan po prostu na postój nie liczy."""
    from .drivers import controller
    if controller(brand) == "givtcp":
        return True
    if brand not in ("deye_solarman", "sunsynk_kellerza"):
        return False
    try:
        return profile(brand, inverter_entities(brand, devices, states, registry(client)) or [])[1] == "programy"
    except Exception:  # noqa: BLE001 – brak listy encji nie może zatrzymać planu
        return False


def covered(name: str, es, states):
    """→ funkcja(minuta doby): czy falownik przy OBECNYCH ustawieniach ładuje wtedy z sieci. None = marka „na żądanie”
    (Huawei, Sigenergy, SolarEdge) – tam nie ma okna, jest tylko start i stop."""
    def on(e, default=True):
        return default if e is None else str(_st(states, e).get("state")).lower() == "on"

    def mins(e):
        return _mins(_st(states, e).get("state")) if e else None
    from . import marki as MK
    per: list[tuple] = []
    if name in MK.OKNEM:
        per = MK.okresy(name, es, states)
    elif name == "programy":
        sun = find(es, "prog1_time") is not None
        T = [mins(find(es, ("prog{}_time" if sun else "program_{}_time").format(i))) for i in range(1, 7)]
        C = [_st(states, find(es, ("prog{}_charge" if sun else "program_{}_charging").format(i))).get("state") for i in range(1, 7)]
        tou = find(es, "time_of_use", ("select",))
        if on(find(es, "grid_charge_enabled" if sun else "battery_grid_charging", ("switch",))) \
                and not (tou and str(_st(states, tou).get("state")).lower() == "disabled"):
            per = [(T[i], T[(i + 1) % 6]) for i in range(6) if C[i] is not None and _flags(C[i])[0]]
    elif name == "okno":
        for _, k_a, k_b, k_sw, k_sel, _, _ in WINDOWS:
            A, B = find(es, k_a, ("time",)), find(es, k_b, ("time",))
            if not (A and B) or (k_sel and not find(es, k_sel[0], ("select",))):
                continue
            sel = str(_st(states, find(es, k_sel[0], ("select",))).get("state")).lower() if k_sel else "charge"
            if on(find(es, k_sw, ("switch",)) if k_sw else None) and ("charge" in sel.replace("discharge", "") or sel == "both"):
                per = [(mins(A), mins(B))]
            break
    elif name == "foxess":
        for i in (1, 2):
            f, g = find(es, f"time_period_{i}_enable_force_charge"), find(es, f"time_period_{i}_enable_charge_from_grid")
            a, b = mins(find(es, f"time_period_{i}_start")), mins(find(es, f"time_period_{i}_end"))
            if f and on(f) and on(g):
                per.append((a, 1440 if b == 1439 else b))       # 23:59 = do północy
    elif name == "solis_chmura":
        slot, new, _ = solis_slots(es)
        cc = [e for e in es if e.get("platforma") == "solis_cloud_control"]
        if on(find(cc, "allow_grid_charging", ("switch",))) and on(find(cc, "slot1_charge_switch" if new else "time_of_use_switch", ("switch",))) \
                and (s := _slot(_st(states, slot).get("state"))):
            per = [s]
    else:
        return None
    per = [(a, b) for a, b in per if a is not None and b is not None and a != b]
    return lambda m: any(a <= m < b if a < b else (m >= a or m < b) for a, b in per)


NA_ZADANIE = ("huawei", "sigenergy", "solaredge")


def _okno_ma_cel(es) -> bool:
    w = next((w for w in WINDOWS if find(es, w[1], ("time",)) and find(es, w[2], ("time",)) and (not w[4] or find(es, w[4][0], ("select",)))), None)
    return bool(w and w[5] and find(es, w[5], ("number",)))


def _oddaj(client, store, cfg, devices, states, brand, now) -> None:
    """Sterowanie wyłączone w trakcie: falownik „na żądanie” nie może zostać w naszym ładowaniu ani z zatrzymaną baterią."""
    ost = next((w for w in reversed(store.writes_copy()) if w.get("sterownik") in NA_ZADANIE and w.get("zrodlo") == "auto" and w.get("urzadzenie") != "sprzedaz"), None)
    last = getattr(store, "_oddane", None)
    if not ost or last and last[0] == ost.get("id") and now - last[1] < timedelta(minutes=15):
        return
    es = inverter_entities(brand, devices, states, registry(client))
    fn, name = profile(brand, es or [])
    if name not in NA_ZADANIE:
        return
    ws = fn(es, states, None, now, None, cfg, store=store)[0]
    if not ws or unread(ws, states):
        return
    from .ev import _entry
    recs = []
    for w in ws:
        rec = {k: w[k] for k in ("rola", "co", "encja", "bylo", "ustaw", "jak", "sprawdz", "czytaj") if k in w}
        try:
            client.inverter_call(*w["call"], confirmed=True)
            rec["stan"] = "potwierdzone"
        except Exception as ex:  # noqa: BLE001
            rec.update(stan="blad", blad=str(ex)[:200])
        recs.append(rec)
    e = {**_entry("auto", recs, now, dev="falownik"), "sterownik": name}
    if any(r["stan"] == "blad" for r in recs):
        store._oddane = (ost.get("id"), now)                  # nie udało się: jeszcze raz za kwadrans, bez zaśmiecania dziennika
        return
    store.add_write(e)


def plan_writes(brand, es, states, snap, now, soc, cfg, store=None, trzymaj=False) -> dict:
    """Co trzeba teraz zapisać → {"profil", "zapisy", "problem", "decyzja"}. Bez zapisu – też do Próby i testów."""
    fn, name = profile(brand, es)
    if not fn:
        return {"profil": None, "zapisy": [], "problem": {"pl": "Tego falownika eManager nie umie jeszcze ustawiać.", "en": "eManager can't set this inverter yet."}, "decyzja": None}
    cov = covered(name, es, states)
    want = keep_start(charge_block((snap or {}).get("plan") or [], now), now, cov)
    from . import marki as MK
    kw = {"store": store} if name in ("huawei", "sigenergy", "solaredge", "foxess", *MK.NA_ZADANIE) else {}
    if trzymaj:
        rows = (snap or {}).get("plan") or []
        if name in NA_ZADANIE:
            ciag = tani_ciag(rows, now)
            kw["trzymaj"] = bool(ciag) and ciag[0][0] <= now
        elif name in ("programy", "solis_chmura") or name == "okno" and _okno_ma_cel(es):
            want = keep_start(z_trzymaniem(want, rows, now, getattr(cfg, "battery_min_pct", 0) or 0), now, cov)
    out, problem = fn(es, states, want, now, soc, cfg, **kw)
    return {"profil": name, "zapisy": out, "problem": problem, "decyzja": want, "pokrycie": cov}


def _confirm(client, store, states: dict, now: datetime, dev: str = "falownik", wait: int = PENDING_MIN, settle_min: int = 0) -> bool:
    """Odczyt kontrolny poprzednich zapisów tego sterownika. → True, gdy któryś jeszcze czeka (nic nowego nie wysyłamy)."""
    waiting = False
    for w in store.writes_copy()[-10:]:
        if w.get("urzadzenie") != dev or not w.get("sterownik"):
            continue
        rows = [r for r in w.get("zmiany") or [] if r.get("stan") == "wyslane"]
        if not rows:
            continue
        age = (now - datetime.fromisoformat(w["czas"])).total_seconds() / 60
        if 0 <= age < settle_min:
            waiting = True
            continue

        def upd(x, age=age):
            for r in x["zmiany"]:
                if r.get("stan") != "wyslane":
                    continue
                st = (states.get(r.get("czytaj") or r["encja"]) or {}).get("state")
                if r.get("jak") == "brak" or (r.get("jak") != "fox" and matches(st, r.get("sprawdz", r["ustaw"]), r.get("jak") or "tekst")) \
                        or (r.get("jak") == "fox" and r.get("ustaw") != "wyłączone" and _mins(st) == _mins(str(r["ustaw"])[:5])) \
                        or (r.get("jak") == "fox" and r.get("ustaw") == "wyłączone" and age >= 1):
                    r["stan"] = "potwierdzone"
                elif age >= wait:
                    r["stan"] = "niepotwierdzone"
            if any(r.get("stan") == "niepotwierdzone" for r in x["zmiany"]) and x.get("wynik") == "ok":
                x["wynik"] = "niepotwierdzone"
        e = store.update_write(w["id"], upd)
        waiting = waiting or any(r.get("stan") == "wyslane" for r in (e or {}).get("zmiany") or [])
    return waiting


def lost_answer(ex: Exception) -> bool:
    """Zapytanie dotarło, ale nie doczekaliśmy się odpowiedzi – nie wiadomo, czy zapis się udał."""
    return isinstance(ex, TimeoutError) or bool(getattr(ex, "transient", False) and not getattr(ex, "safe_retry", False))


def step(client, store, cfg, devices: list[dict], states: dict, snap: dict | None, now: datetime, notice=None) -> dict | None:
    """Jeden krok (co minutę). → podsumowanie albo None (ten falownik nie ma tu sterownika / tryb bez zapisu)."""
    from .drivers import can_write, cloud, controller
    brand = getattr(cfg, "inverter_brand", None)
    from . import okna as OK
    powrot = controller(brand) is None and can_write(brand) and OK.do_zwrotu(cfg, store, snap, states, now)
    okna = controller(brand) is None and (powrot or bool((snap or {}).get("okna_toczone")))      # Solis / SolaX: jedno okno, przestawiane kilka razy na dobę
    if controller(brand) != "profil" and not okna:
        return None
    c = store.control_copy()
    mode, on = c.get("tryb"), (c.get("urzadzenia") or {}).get("falownik")
    if (mode != "sterowanie" or not on) and brand in ("huawei_solar", "sigenergy", "solaredge_modbus"):
        _oddaj(client, store, cfg, devices, states, brand, now)
    from . import marki as MK
    if brand in MK.NA_ZADANIE and (mode != "sterowanie" or not on) and (r := MK.oddaj(client, store, cfg, devices, states, now)):
        return r                                              # Sterowanie wyłączone w trakcie ładowania: oddaj ustawienia falownika
    if mode not in ("sterowanie", "proba") or not on or not snap:
        return None
    from . import pamiec as PA
    if not okna and snap.get("za_planem") and PA.pauza(c, now):     # po pętli: czekamy na plan ze zwykłymi godzinami
        return {"stan": "petla"}
    if powrot and notice and mode == "sterowanie" and not PA.pauza(c, now):
        if PA.wiecej(cfg, c) and not PA.wiecej(cfg, c, PA.zapisane(store, now)):
            notice("auto_limit_dnia:" + now.strftime("%Y-%m-%d"),
                   "Dzienny limit zapisów do falownika wyczerpany. eManager wpisuje zwykłe tanie godziny i do północy już ich nie przestawia. Limit zmienisz w Ustawieniach → Tryb.",
                   "Today's inverter write limit is used up. eManager puts the usual cheap hours back and won't move them again until midnight. You can change the limit in Settings → Mode.")
    if okna and not powrot and OK.wstrzymane(cfg, store, snap, now):      # zwykłe godziny już wpisane: do północy nic nie przestawiamy
        return {"stan": "limit"}
    es = [] if okna else inverter_entities(brand, devices, states, registry(client))
    if es is None:
        store.inverter_ctl = {"stan": "brak", "opis": {"pl": "Nie znalazłem wybranego falownika w Home Assistant.", "en": "I couldn't find the chosen inverter in Home Assistant."}}
        return {"stan": "brak"}
    soc = pct((states.get(getattr(cfg.entities, "soc", None) or "") or {}).get("state"))
    slow = cloud(brand)
    if mode == "sterowanie" and _confirm(client, store, states, now, **({"wait": CLOUD_PENDING_MIN, "settle_min": CLOUD_SETTLE_MIN} if slow else {})):
        return {"stan": "czeka"}
    if okna:
        res = OK.zapisy(cfg, states, registry(client), store, snap, now, soc, powrot)
    else:
        res = plan_writes(brand, es, states, snap, now, soc, cfg, store, trzymaj=pilnuje(store, devices))
    store.inverter_ctl = {"stan": "problem" if res["problem"] else "ok", "profil": res["profil"], "opis": res["problem"]}
    from . import pilnuj as PI
    need = res["zapisy"]
    if unread(need, states):
        return {"stan": "brak_odczytu", "problem": res["problem"]}
    writes, at_once = PI.filter_writes(store, need, now, snap, only=("okno", "prad_tou") if okna else None)      # zmienione poza eManager: czekamy na odpowiedź albo wracamy od razu
    if need and not writes:
        return {"stan": "czeka", "problem": res["problem"]}
    if not writes:
        settle(store, [], res["decyzja"], snap, now, res.get("pokrycie"), "profil", mode == "proba")
        return {"stan": "bez_zmian", "problem": res["problem"]}
    if not at_once and not res.get("pilne"):
        writes = settle(store, writes, res["decyzja"], snap, now, res.get("pokrycie"), "profil", mode == "proba")
    if not writes:                                            # drobna zmiana albo za wcześnie – nie zużywamy pamięci falownika
        return {"stan": "czeka", "problem": res["problem"]}
    day = now.strftime("%Y-%m-%d")
    from . import apply as AP
    if mode == "proba":                                       # Próba: ta sama decyzja, tylko wpis do dziennika
        sig = "profil|" + ";".join(f"{w['encja']}={w['ustaw']}" for w in writes)
        if not any(x.get("sig") == sig and str(x.get("czas", ""))[:10] == day for x in store.trial_copy()):
            store.add_trial({"czas": now.strftime("%Y-%m-%dT%H:%M"), "dry": True, "sig": sig, "stan": "zapis",
                             "zmiany": [{"co": w["co"], "encja": w["encja"], "teraz": w["bylo"], "powinno": w["ustaw"]} for w in writes],
                             "ile": len(writes), "uzyte": AP.writes_today(store, day), "limit": None})
        return {"stan": "proba", "zmiany": len(writes)}
    fails = [w for w in store.writes_copy() if w.get("sterownik") and w.get("urzadzenie") not in ("sprzedaz", "falownik2") and str(w.get("czas", ""))[:10] == day
             and w.get("wynik") in ("blad", "niepotwierdzone")]
    oddanie = all(w.get("etap") == "wroc" for w in writes)      # koniec ładowania ponawiamy do skutku – inaczej bateria ładowałaby się dalej
    if oddanie and MK.nieudane_oddanie(store, now):
        return {"stan": "czeka"}
    if not oddanie and len(fails) >= (CLOUD_FAILS if slow else FAILS_PAUSE):
        if notice:
            notice("auto_pauza:" + day,
                   f"Sterowanie falownikiem wstrzymane do jutra: falownik {'pięć' if slow else 'dwa'} razy nie przyjął zmiany. Sprawdź ustawienia w aplikacji falownika.",
                   f"Inverter control paused until tomorrow: the inverter {'five times' if slow else 'twice'} didn't take a change. Check its settings in the inverter's app.")
        return {"stan": "pauza"}
    if slow and fails and timedelta(0) <= now - datetime.fromisoformat(fails[-1]["czas"]) < timedelta(minutes=CLOUD_RETRY_MIN * 2 ** (len(fails) - 1)):
        return {"stan": "czeka"}
    loop = None if oddanie else AP.loop_detected(store, now, snap)
    if loop:
        AP.petla(store, now, loop, notice, snap)
        return {"stan": "petla"}
    from .ev import _entry
    recs = []
    for w in writes:
        rec = {k: w[k] for k in SLAD if k in w}
        try:
            client.inverter_call(*w["call"], confirmed=True, **({"timeout": CLOUD_TIMEOUT_S} if slow else {}))
            rec["stan"] = "wyslane"
        except Exception as ex:  # noqa: BLE001
            # chmura: brak odpowiedzi na czas to nie odmowa – zapis mógł się udać, rozstrzygnie odczyt kontrolny
            rec.update(stan="wyslane" if slow and lost_answer(ex) else "blad", blad=str(ex)[:200])
        recs.append(rec)
        if slow and rec.get("blad"):                      # nie włączamy slotu, którego godzin albo celu nie udało się ustawić
            break
    if res.get("przycisk") and any(r["stan"] == "wyslane" for r in recs):      # Solax Modbus: godziny wysyła do falownika przycisk
        try:
            client.inverter_call("button", "press", {"entity_id": res["przycisk"]}, confirmed=True)
        except Exception as ex:  # noqa: BLE001
            for r in recs:
                r.update(stan="blad", blad=str(ex)[:200])
    entry = _entry("auto", recs, now, dev="falownik")
    entry["sterownik"] = res["profil"]
    if res.get("okno"):
        entry["okno"] = res["okno"]                       # całe okno naraz – tak je porównuje wykrywanie pętli
    entry["opis"] = {lg: "; ".join(f"{r['co'][lg]}: {r.get('bylo')} → {r['ustaw']}" for r in recs) for lg in ("pl", "en")}
    if any(r["stan"] == "blad" for r in recs):
        entry["wynik"] = "blad"
    else:
        PI.written(store, recs, now)
    store.add_write(entry)
    zle = [w for w in fails if any(r.get("etap") == "wroc" for r in w.get("zmiany") or [])] if oddanie else []
    if notice and zle:                                        # to już ponowienie: falownik odmówił albo zmiany nie widać w odczycie
        notice("auto_oddanie:" + day, "UWAGA: falownik nie przyjmuje końca ładowania z sieci, więc bateria może ładować się dalej. Sprawdź ją w aplikacji falownika; próbuję dalej.",
               "WARNING: the inverter isn't accepting the end of grid charging, so the battery may keep charging. Check it in the inverter's app; I keep trying.")
    elif notice and entry["wynik"] != "blad":                 # odmowa to nie zmiana; dwie z rzędu ogłosi „wstrzymane do jutra”
        notice("auto:" + entry["id"], "eManager zmienił w falowniku: " + entry["opis"]["pl"],
               "eManager changed the inverter: " + entry["opis"]["en"])
    return {"stan": "zapis", "zmiany": len(recs)}


def inverter_times(cfg, devices: list[dict], states: dict, reg: dict) -> dict:
    """Godziny, o których falownik zmienia zachowanie (programy Time of Use / okno ładowania) – podpowiedź pasm taryfy.
    Falownik zna tylko godziny, nie ceny. → {"granice": [minuty], "skad": {pl, en}} albo {"blad": {pl, en}}."""
    brand = getattr(cfg, "inverter_brand", None)
    es = inverter_entities(brand, devices, states, reg) if reg else None
    mins: list[int] = []
    skad = None
    if es:
        for keys, pl, en in ((["program_{}_time".format(i) for i in range(1, 7)], "programy Time of Use", "Time of Use programs"),
                             (["prog{}_time".format(i) for i in range(1, 7)], "programy (Sunsynk)", "programs (Sunsynk)")):
            got = [_mins(_st(states, find(es, k)).get("state")) for k in keys]
            if all(m is not None for m in got):
                mins, skad = got, {"pl": pl, "en": en}
                break
        if not mins and brand == "solis_cloud" and (s := _slot(_st(states, solis_slots(es)[0]).get("state"))):
            mins, skad = list(s), {"pl": "slot ładowania 1", "en": "charge slot 1"}
        if not mins:
            for _n, a, b, *_ in WINDOWS:
                A, B = find(es, a, ("time",)), find(es, b, ("time",))
                ma, mb = (_mins(_st(states, A).get("state")), _mins(_st(states, B).get("state"))) if A and B else (None, None)
                if ma is not None and mb is not None and ma != mb:
                    mins, skad = [ma, mb], {"pl": "okno ładowania z sieci", "en": "grid charge window"}
                    break
    if not mins:                                              # Solis / SolaX: okno TOU z pól wskazanych w Urządzeniach
        inv = (getattr(cfg.entities, "inverter", None) or {}) if cfg is not None else {}

        def hm(h, m):
            vh, vm = _num(_st(states, {"id": inv.get(h)}).get("state")), _num(_st(states, {"id": inv.get(m)}).get("state"))
            return None if vh is None else int(vh) % 24 * 60 + int(vm or 0)
        ma, mb = hm("ladowanie_start_godzina", "ladowanie_start_minuta"), hm("ladowanie_stop_godzina", "ladowanie_stop_minuta")
        if ma is not None and mb is not None and ma != mb:
            mins, skad = [ma, mb], {"pl": "okno ładowania TOU", "en": "TOU charge window"}
    if not mins:
        return {"blad": {"pl": "W falowniku nie znalazłem godzin programów ani okna ładowania.",
                         "en": "I couldn't find program times or a charge window on the inverter."}}
    return {"granice": sorted(set(mins)), "skad": skad}
