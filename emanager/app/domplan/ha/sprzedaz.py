"""Sprzedaż z baterii do sieci: rozładowanie w wybranych godzinach (to samo co ładowanie, tylko w drugą stronę).

Kiedy sprzedawać, decyduje plan (stan EXPORT); tutaj jest wykonanie, krok strażnika co minutę, jedno dla wszystkich marek:
  • START: zapamiętaj obecne wartości ustawień, wpisz ustawienia sprzedaży (tylko te, które się różnią),
  • KONIEC (koniec bloku, bateria na wybranym poziomie, zmiana planu, wyłączenie funkcji): wpisz z powrotem poprzednie.
Wspólne zasady: sprzedaż jest domyślnie wyłączona; Próba tylko zapisuje w dzienniku, co by zrobiła; każdy zapis ma odczyt
kontrolny; po dwóch nieudanych próbach dziennie przerwa do jutra; cudzych ustawień nie cofamy; nic nie zapisujemy, gdy
falownik nie podaje obecnej wartości. Stan trwającej sprzedaży jest na dysku, więc restart dodatku jej nie gubi.

Profile sprawdzone na kodzie integracji i na udawanych falownikach. Czego się nie da, mówi „problem” (z powodem).
"""
from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta

from . import sterowniki as SW
from .data import _num, pct

MODES = ("wyl", "proba", "sterowanie")
LEVELS = (20, 95)        # dozwolony poziom baterii, poniżej którego nie sprzedajemy
LEVEL = 50               # domyślny
MIN_GAIN_P = 10.0        # sprzedaż musi dać co najmniej tyle na 48 h (inaczej szkoda baterii i pamięci falownika)
MAX_STARTS = 4           # tyle razy na dobę wolno zacząć sprzedaż
REST_MIN = 30            # przerwa między sprzedażami (plan, który się waha, nie przełącza falownika w kółko)
FAILS = 2                # tyle nieudanych prób dziennie → przerwa do jutra
STALE_H = 3              # plan starszy niż tyle godzin – nie sprzedajemy
NO_SOC_MIN = 10          # tyle minut bez odczytu baterii → koniec sprzedaży
CHECK_MIN = 10           # po tylu minutach prąd musi już płynąć do sieci
CAR_W = 500              # auto bierze więcej = ładuje się (tak samo w ev.py)
TEST_MIN = 10            # krótka próba na prawdziwym falowniku
HOLD_MIN = 3             # tyle minut przed startem auto i grzałka mają na zatrzymanie
ASK_AGAIN_MIN = 30       # auto się nie zatrzymało → następna próba dopiero po tym czasie
RETRY_MIN = 15           # co ile ponawiamy nieudane przywracanie ustawień


def _b(pl: str, en: str) -> dict:
    return {"pl": pl, "en": en}


def normal(x) -> dict:
    """Ustawienia z pliku albo z interfejsu → zawsze poprawne."""
    x = x if isinstance(x, dict) else {}
    lvl = _num(x.get("min_soc"))
    return {"tryb": x.get("tryb") if x.get("tryb") in MODES else "wyl",
            "min_soc": int(min(max(lvl, LEVELS[0]), LEVELS[1])) if lvl is not None else LEVEL}


def mode(control: dict) -> str:
    """Co sprzedaż naprawdę robi: „sterowanie” tylko wtedy, gdy cały eManager steruje falownikiem."""
    s = normal(control.get("sprzedaz"))["tryb"]
    if s == "wyl" or control.get("tryb") not in ("proba", "sterowanie") or not (control.get("urzadzenia") or {}).get("falownik"):
        return "wyl"
    return "sterowanie" if s == control.get("tryb") == "sterowanie" else "proba"


# ---------------------------------------------------------------------------------------------------------------
# Plan → bloki sprzedaży
# ---------------------------------------------------------------------------------------------------------------
def blocks(plans: list, site, floor_pct: float, hours: int = 24) -> list[dict]:
    """Sprzedaż z planu (najbliższa doba) → [{od, do, z %, cel %, kwh}]: osobno dla każdej ceny, pełną mocą od początku.
    „cel” to poziom baterii po sprzedaniu zaplanowanej ilości – na nim sprzedaż się kończy, a dom bierze z baterii dalej."""
    from ..brain import _same_price
    from ..model import SLOT_HOURS
    from ..planner import sell_delta
    cap, out, i, soc = site.battery.capacity_kwh, [], 0, None
    plans = list(plans[:hours * 2])
    while i < len(plans):
        run = [] if plans[i].slot.bonus_eks_p else _same_price(plans, i)      # płatne wezwanie sieci ma własne godziny i granicę (wezwania.py)
        if not run:
            i, soc = i + 1, None
            continue
        soc = run[0].soc_start_kwh if soc is None else soc       # po wcześniejszej sprzedaży o innej cenie: poziom po niej
        start, left, end, floor = soc, sum(p.export_kwh for p in run), None, cap * floor_pct / 100
        kwh, cel = left, soc
        for p in run:
            delta, part = sell_delta(site, p.slot, soc, left, floor)
            if part > 0 and left > 0.01:
                cel, end = soc + delta * part, p.slot.end
                left -= -delta * site.battery.discharge_eff - (p.slot.load_kwh + site.battery.own_kwh(SLOT_HOURS) - p.slot.pv_kwh)
            soc += delta
        if end is not None:
            out.append({"od": run[0].slot.start.strftime("%Y-%m-%dT%H:%M"), "do": end.strftime("%Y-%m-%dT%H:%M"), "z": round(100 * start / cap),
                        "cel": int(max(floor_pct, math.ceil(100 * cel / cap - 0.01))), "kwh": round(kwh - max(left, 0), 1)})
        i += len(run)
    return out


def _dt(s) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s)[:19])
    except ValueError:
        return None


def current(snap: dict | None, now: datetime, floor: float) -> dict | None:
    """Blok sprzedaży, który trwa teraz → {od, do, cel} albo None."""
    t = _dt((snap or {}).get("czas"))
    if t is None or now - t > timedelta(hours=STALE_H):
        return None
    for b in ((snap or {}).get("sprzedaz") or {}).get("bloki") or []:
        a, z = _dt(b.get("od")), _dt(b.get("do"))
        if a and z and a <= now < z:
            return {"od": a, "do": z, "cel": max(int(b.get("cel") or 0), int(math.ceil(floor)))}
    return None


# ---------------------------------------------------------------------------------------------------------------
# Profile: jakie ustawienia włączają sprzedaż w danej integracji
# ---------------------------------------------------------------------------------------------------------------
def _pick(es: list[dict], keys: tuple, domains: tuple) -> dict | None:
    """Encja po końcówce stałego klucza albo nazwy (kolejność = pierwszeństwo)."""
    for k in keys:
        if e := SW.find(es, k, domains):
            return e
    for k in keys:                                   # np. „time_charging_discharge_start_slot_1_2” albo „…-number-solis_…”
        hit = [e for e in es if e["domena"] in domains and any(k in str(x or "").lower() for x in (e["id"], e.get("uid"), e.get("klucz")))]
        if hit:
            return sorted(hit, key=lambda e: len(e["id"]))[0]
    return None


def _call(eid: str, v) -> tuple:
    dom = eid.split(".", 1)[0]
    if dom == "time":
        return "time", "set_value", {"entity_id": eid, "time": str(v)}
    if dom == "select":
        return "select", "select_option", {"entity_id": eid, "option": str(v)}
    if dom == "switch":
        return "switch", "turn_on" if str(v).lower() == "on" else "turn_off", {"entity_id": eid}
    n = _num(v)
    return dom, "set_value", {"entity_id": eid, "value": int(n) if n is not None and float(n).is_integer() else n}


def _s(rola: str, e, ustaw, jak: str, pl: str, en: str, **kw) -> dict:
    """Jedno ustawienie sprzedaży. kw: czytaj (encja do odczytu kontrolnego), zostaw (bez przywracania), wroc (inna wartość
    na koniec), start / stop (akcja HA zamiast zwykłego zapisu), luzny (wartość może się sama zmieniać)."""
    return {"rola": "sprzedaz_" + rola, "encja": e if isinstance(e, str) else e["id"], "ustaw": ustaw, "jak": jak, "co": _b(pl, en), **kw}


def _state(states: dict, eid: str | None):
    return (states.get(eid or "") or {}).get("state")


def _options(states: dict, eid: str) -> list:
    return ((states.get(eid) or {}).get("attributes") or {}).get("options") or []


def _power(cfg) -> int:
    from .capacity import power_limits
    from ..model import BatterySpec
    bat, _ = power_limits(cfg)
    return int(bat.get("max_discharge_w") or BatterySpec(capacity_kwh=10).max_discharge_w)


def _m(t: datetime) -> int:
    return t.hour * 60 + t.minute


START_TXT, END_TXT = ("Start sprzedaży", "Export start"), ("Koniec sprzedaży", "Export end")


def solis(x: dict):
    """Solis (Solax Modbus, Solis Modbus, ESPHome, Solarman): okno rozładowania TOU i jego prąd."""
    es, st, out = x["es"], x["states"], []
    mode_txt = str(_state(st, (x["inv"] or {}).get("tryby")) or "")
    head = mode_txt.split(":")[0].strip()
    if "no timed" in mode_txt.lower() or (_num(head) is not None and not int(_num(head)) & 2):
        return [], _b("Tryb pracy falownika ma wyłączone godziny ładowania i rozładowania (Time of Use). Włącz je w falowniku.",
                      "The inverter's working mode has timed charge and discharge (Time of Use) switched off. Switch it on in the inverter."), None
    A = _pick(es, ("time_charging_discharge_start_slot_1", "timed_discharge_start"), ("time",))
    B = _pick(es, ("time_charging_discharge_end_slot_1", "timed_discharge_end"), ("time",))
    if A and B:
        out += [_s("start", A, SW._hms(_m(x["od"])), "czas", *START_TXT), _s("koniec", B, SW._hms(_m(x["do"])), "czas", *END_TXT)]
    else:
        num = ("number", "input_number")
        keys = {"start_g": ("timed_discharge_start_hours", "rozladowanie_start_godzina", "tou_start_rozladowania_h", "discharge_start_hour"),
                "start_m": ("timed_discharge_start_minutes", "rozladowanie_start_minuta", "tou_start_rozladowania_m", "discharge_start_minute"),
                "koniec_g": ("timed_discharge_end_hours", "rozladowanie_stop_godzina", "tou_zakonczenia_rozladowania_h", "discharge_end_hour", "discharge_stop_hour"),
                "koniec_m": ("timed_discharge_end_minutes", "rozladowanie_stop_minuta", "tou_zakonczenia_rozladowania_m", "discharge_end_minute", "discharge_stop_minute")}
        got = {k: _pick(es, v, num) for k, v in keys.items()}
        if not all(got.values()):
            return [], _b("Nie widzę w Home Assistant godzin rozładowania tego falownika (start i koniec), które da się zmieniać.",
                          "I can't see this inverter's discharge times (start and end) in Home Assistant as settings that can be changed."), None
        for k, v, (pl, en) in (("start_g", x["od"].hour, START_TXT), ("start_m", x["od"].minute, START_TXT),
                               ("koniec_g", x["do"].hour, END_TXT), ("koniec_m", x["do"].minute, END_TXT)):
            h = k.endswith("_g")
            out.append(_s(k, got[k], v, "num", pl + (" – godzina" if h else " – minuta"), en + (" – hour" if h else " – minute")))
    # Solax Modbus trzyma godziny u siebie; do falownika wysyła je przycisk, a prawdziwą wartość ma czujnik o tym samym kluczu
    btn = None
    if any(e.get("platforma") == "solax_modbus" for e in es):
        by = {e["id"]: e for e in es}
        for r in out:
            uid = (by.get(r["encja"]) or {}).get("uid")
            if (c := next((e for e in es if e["domena"] == "sensor" and uid and e.get("uid") == uid), None)):
                r["czytaj"] = c["id"]
        b = SW.find(es, "update_charge_discharge_times", ("button",))
        if not b:
            return [], _b("Brak przycisku „Update Charge/Discharge Times”, który wysyła godziny do falownika.",
                          "The “Update Charge/Discharge Times” button, which sends the times to the inverter, is missing."), None
        btn = b["id"]
    inv = x["inv"] or {}
    amp = inv.get("prad_rozladowania_tou")
    if str(amp or "").split(".")[0] not in ("number", "input_number"):
        e = _pick(es, ("timed_discharge_current", "time_charging_discharge_current", "prad_rozladowania_tou", "tou_prad_rozladowania"), ("number",))
        amp = e["id"] if e else None
    if amp:
        cur, top = _num(_state(st, amp)), _num(((st.get(amp) or {}).get("attributes") or {}).get("max")) or 100
        lim = _num(_state(st, inv.get("max_prad_rozladowania")))
        want = min(top, 100, lim if lim else top)
        if x["trwa"].get(amp) is not None or cur is None or cur < want - 0.5:
            out.append(_s("prad", amp, x["trwa"].get(amp, want), "num", "Prąd rozładowania TOU", "TOU discharge current"))
    return out, None, btn


def solax(x: dict):
    """SolaX: zdalne sterowanie mocą („Mode 1”). Polecenie samo wygasa, więc po awarii HA falownik wraca do swojej pracy."""
    es = x["es"]
    if SW.find(es, "timed_discharge_start_hours", ("number",)):
        return solis(x)
    ctl, pw = SW.find(es, "remotecontrol_power_control", ("select",)), SW.find(es, "remotecontrol_active_power", ("number",))
    rep, btn = SW.find(es, "remotecontrol_autorepeat_duration", ("number",)), SW.find(es, "remotecontrol_trigger", ("button",))
    OPT = "Enabled Battery Control"
    if not (ctl and pw and rep and btn) or OPT not in _options(x["states"], ctl["id"]):
        return [], _b("Ten SolaX nie ma zdalnego sterowania mocą („Remote Control, Mode 1”). Mają je modele GEN4, GEN5 i GEN6; jeśli to jeden z nich, włącz te encje w Home Assistant.",
                      "This SolaX has no remote power control (“Remote Control, Mode 1”). GEN4, GEN5 and GEN6 have it; if yours is one of them, enable those entities in Home Assistant."), None
    cur = str(_state(x["states"], ctl["id"]))
    if ctl["id"] not in x["trwa"] and cur.lower() not in ("disabled", "unknown", "unavailable", "none"):
        return [], _b("Zdalne sterowanie SolaX jest już używane przez coś innego.", "SolaX remote control is already in use by something else."), None
    lo = _num(((x["states"].get(pw["id"]) or {}).get("attributes") or {}).get("min"))
    w = x["trwa"].get(pw["id"], -min(_power(x["cfg"]), -lo if lo and lo < 0 else 30000))
    sec = max(60, int((x["do"] - x["now"]).total_seconds()) + 60)
    if (old := _num(x["trwa"].get(rep["id"]))) is not None and not x["dalej"]:
        sec = int(old)
    return [_s("moc", pw, w, "num", "Moc sprzedaży", "Export power", zostaw=True),
            _s("czas", rep, sec, "num", "Czas sprzedaży (s)", "Export time (s)", zostaw=True, luzny=True),
            _s("tryb", ctl, OPT, "tekst", "Zdalne sterowanie", "Remote control", wroc="Disabled")], None, btn["id"]


def deye(x: dict):
    """Deye / Sunsynk: Work Mode „Export First” (dodatek Sunsynk: „Allow Export”) i SOC programów, w których trwa sprzedaż."""
    es, st = x["es"], x["states"]
    sun = SW.find(es, "prog1_time") is not None
    kt, ks, kc = ("prog{}_time", "prog{}_capacity", "prog{}_charge") if sun else ("program_{}_time", "program_{}_soc", "program_{}_charging")
    T, S, C = ([SW.find(es, k.format(i)) for i in range(1, 7)] for k in (kt, ks, kc))
    wm = SW.find(es, "load_limit" if sun else "work_mode", ("select",))
    names = ("allow export", "selling first", "export first")
    opt = next((o for o in _options(st, (wm or {}).get("id") or "") if str(o).lower() in names), None)
    if not (all(T) and all(S)) or not opt:
        return [], _b("Nie widzę w tym falowniku programów (godzina, SOC) albo trybu „Export First”.",
                      "I can't see the programs (time, SOC) or the “Export First” mode on this inverter."), None
    times = [SW._mins(_state(st, e["id"])) for e in T]
    if any(t is None for t in times):
        return [], _b("Godziny programów nie mają teraz wartości.", "The program times have no value right now."), None
    out = []
    a, b = _m(x["od"]), _m(x["do"])
    for i in range(6):
        p, q = times[i], times[(i + 1) % 6]
        if p == q or not any(SW._inside((a + k) % 1440, p, q) for k in range(0, (b - a) % 1440, 5)):
            continue
        if C[i] and SW._flags(_state(st, C[i]["id"]))[0]:
            return [], _b(f"Program {i + 1} ładuje wtedy z sieci, więc nie może sprzedawać.", f"Program {i + 1} charges from the grid at that time, so it can't sell."), None
        out.append(_s(f"program_{i + 1}_soc", S[i], x["cel"], "num", f"Program {i + 1} – SOC", f"Program {i + 1} – SOC"))
    tou = SW.find(es, "time_of_use", ("select",))
    if tou and (str(_state(st, tou["id"])).lower() == "disabled" or tou["id"] in x["trwa"]):
        on = next((o for o in ("Week", "Enabled") if o in _options(st, tou["id"])), None)
        if on:
            out.append(_s("tou", tou, on, "tekst", "Time of Use", "Time of Use"))
    return out + [_s("tryb", wm, opt, "tekst", "Tryb pracy", "Work mode")], None, None


def window(x: dict):
    """Inne falowniki przez Solarman: Sofar G3 HYD, Kstar i Solis mają okno rozładowania; Afore nie."""
    es, st = x["es"], x["states"]
    sel = SW.find(es, "timed_control", ("select",))
    A, B = SW.find(es, "timed_discharge_start", ("time",)), SW.find(es, "timed_discharge_end", ("time",))
    if sel and A and B:                                                       # Sofar G3 HYD
        prog = SW.find(es, "timed_program", ("number",))
        cur = str(x["bylo"].get(sel["id"], _state(st, sel["id"])))
        out = [_s("start", A, SW._hms(_m(x["od"])), "czas", *START_TXT), _s("koniec", B, SW._hms(_m(x["do"])), "czas", *END_TXT)]
        pw = SW.find(es, "timed_discharge_power", ("number",))
        if prog and (_num(_state(st, prog["id"])) or 0) != 0:
            return [], _b("W falowniku wybrany jest inny program czasowy niż pierwszy.", "A timed program other than the first is selected on the inverter."), None
        if pw and ((_num(_state(st, pw["id"])) or 0) < 100 or pw["id"] in x["trwa"]):
            out.append(_s("moc", pw, x["trwa"].get(pw["id"], _power(x["cfg"])), "num", "Moc sprzedaży", "Export power"))
        out.append(_s("tryb", sel, "Both" if cur.lower() in ("charge", "both") else "Discharge", "tekst", "Rozładowanie czasowe", "Timed discharging"))
        b = SW.find(es, "timed_set_program", ("button",))
        return out, None, b["id"] if b else None
    if SW.find(es, "timed_discharge_current", ("number",)) and A and B:       # Solis przez Solarman
        return solis(x)
    A, B, wm = SW.find(es, "timed_discharge_1_start", ("time",)), SW.find(es, "timed_discharge_1_end", ("time",)), SW.find(es, "work_mode", ("select",))
    if A and B and wm and "Time of Use" in _options(st, wm["id"]):            # Kstar
        return [_s("start", A, SW._hms(_m(x["od"])), "czas", *START_TXT), _s("koniec", B, SW._hms(_m(x["do"])), "czas", *END_TXT),
                _s("tryb", wm, "Time of Use", "tekst", "Tryb pracy", "Work mode")], None, None
    return [], _b("Integracja tego falownika (np. Afore) nie ma okna rozładowania, więc eManager nie może z niego sprzedawać.",
                  "This inverter's integration (e.g. Afore) has no discharge window, so eManager can't sell from it."), None


def huawei(x: dict):
    es, st, out = x["es"], x["states"], []
    for dev in sorted({e["urzadzenie"] for e in es if e.get("klucz") == "storage_state_of_capacity" and e.get("urzadzenie")}):
        mine = [e for e in es if e.get("urzadzenie") == dev]
        s = SW.find(mine, "forcible_charge_summary", ("sensor",)) or SW.find(es, "forcible_charge_summary", ("sensor",))
        if s and s["id"] not in [r["encja"] for r in out]:
            p = _num(_state(st, (SW.find(mine, "storage_maximum_discharging_power", ("number",)) or {}).get("id"))) or _power(x["cfg"])
            out.append(_s("huawei", s, "Discharging", "poczatek", "Wymuszone rozładowanie", "Forcible discharge", wroc="Stopped",
                          start=["huawei_solar", "forcible_discharge_soc", {"device_id": dev, "target_soc": x["cel"], "power": str(int(p))}],
                          stop=["huawei_solar", "stop_forcible_charge", {"device_id": dev}]))
    if not out:
        return [], _b("Brak czujnika „Forcible charge” – w integracji Huawei Solar włącz zmianę ustawień (uprawnienia do zapisu).",
                      "No “Forcible charge” sensor – enable settings changes (write access) in the Huawei Solar integration."), None
    return out, None, None


def foxess(x: dict):
    wm = SW.find(x["es"], "work_mode", ("select",))
    if not wm or "Force Discharge" not in _options(x["states"], wm["id"]):
        return [], _b("Ten model Fox ESS nie ma w integracji trybu „Force Discharge”, więc eManager nie może z niego sprzedawać.",
                      "This Fox ESS model has no “Force Discharge” mode in the integration, so eManager can't sell from it."), None
    return [_s("tryb", wm, "Force Discharge", "tekst", "Tryb pracy", "Work mode")], None, None


def sigen(x: dict):
    es, OPT = x["es"], "Command Discharging (ESS First)"
    sw, sel = SW.find(es, "plant_remote_ems_enable", ("switch",)), SW.find(es, "plant_remote_ems_control_mode", ("select",))
    if not sw or not sel:
        return [], _b("Włącz w Home Assistant encje „Remote EMS” Sigenergy (domyślnie są wyłączone).", "Enable the Sigenergy “Remote EMS” entities in Home Assistant (they're off by default)."), None
    out = []
    if (cut := SW.find(es, "plant_discharge_cut_off_soc", ("number",))) and str(_state(x["states"], cut["id"])).lower() not in ("none", "unknown", "unavailable"):
        out.append(_s("dol", cut, x["cel"], "num", "Koniec rozładowania (SOC)", "Discharge cut-off (SOC)"))
    # przywracanie idzie od końca: najpierw wyłącznik EMS, potem tryb
    return out + [_s("tryb", sel, OPT, "tekst", "Tryb EMS", "EMS mode"), _s("ems", sw, "on", "tekst", "Zdalne sterowanie (EMS)", "Remote EMS")], None, None


def solaredge(x: dict):
    es, st, OPT = x["es"], x["states"], "Discharge to Maximize Export"
    ctl, cmd = SW.find(es, "storage_control_mode", ("select",)), SW.find(es, "storage_command_mode", ("select",))
    if not ctl or not cmd:
        return [], _b("Włącz w integracji SolarEdge Modbus Multi „Storage Control” (sterowanie baterią).", "Enable “Storage Control” in the SolarEdge Modbus Multi integration."), None
    out = [_s("tryb", ctl, "Remote Control", "tekst", "Sterowanie baterią", "Storage control mode")]
    # polecenie i jego czas integracja udostępnia dopiero po włączeniu „Remote Control” – dopisujemy je minutę później
    if str(_state(st, ctl["id"])) == "Remote Control":
        tmo = SW.find(es, "storage_command_timeout", ("number",))
        if tmo and _num(_state(st, tmo["id"])) is not None:
            old = _num(x["trwa"].get(tmo["id"]))
            sec = int(old) if old is not None and not x["dalej"] else max(300, int((x["do"] - x["now"]).total_seconds()) + 120)
            out.append(_s("czas", tmo, sec, "num", "Czas polecenia", "Command timeout", zostaw=True, luzny=True))
        if str(_state(st, cmd["id"])).lower() not in ("none", "unknown", "unavailable"):
            out.append(_s("polecenie", cmd, OPT, "tekst", "Polecenie dla baterii", "Storage command mode", luzny=True,
                          zostaw=str(x["bylo"].get(ctl["id"], "Remote Control")) != "Remote Control"))   # poza „Remote Control” nie ma znaczenia
    return out, None, None


def givtcp(x: dict):
    """GivEnergy: okno rozładowania 1, docelowy SOC i tryb „Timed Export”. Encje tego samego falownika co okno ładowania."""
    st, base = x["states"], str((x["giv"] or {}).get("gt_ladowanie_start") or "")
    pre = base.split(".", 1)[-1].replace("_charge_start_time_slot_1", "")

    def eid(domains, *ends):
        return next((f"{d}.{pre}{e}" for e in ends for d in domains if f"{d}.{pre}{e}" in st), None)
    A, B = eid(("select", "time"), "_discharge_start_time_slot_1"), eid(("select", "time"), "_discharge_end_time_slot_1")
    m = eid(("select",), "_mode")
    if not (base and A and B and m) or "Timed Export" not in _options(st, m):
        return [], _b("Nie widzę w GivTCP okna rozładowania 1 albo trybu „Timed Export” tego falownika.",
                      "I can't see this inverter's discharge slot 1 or the “Timed Export” mode in GivTCP."), None

    def at(e, t, later):
        want = _m(t)
        opts = {SW._mins(o): o for o in _options(st, e) if SW._mins(o) is not None}
        if not e.startswith("select.") or not opts:
            return SW._hms(want)
        return opts[min(opts, key=lambda o: (o - want) % 1440 if later else (want - o) % 1440)]
    out = [_s("start", A, at(A, x["od"], False), "czas", *START_TXT), _s("koniec", B, at(B, x["do"], True), "czas", *END_TXT)]
    if soc := eid(("number",), "_discharge_target_soc_1"):
        out.append(_s("soc", soc, x["cel"], "num", "Sprzedaj do (SOC)", "Export down to (SOC)"))
    return out + [_s("tryb", m, "Timed Export", "tekst", "Tryb falownika", "Inverter mode")], None, None


def _driver(brand: str | None, es: list[dict]):
    from .drivers import can_write, controller
    c = controller(brand)
    if not can_write(brand):
        return None
    if c == "givtcp":
        return givtcp
    if c is None:
        return solax if brand == "solax_modbus" else solis
    from . import marki as MK
    if brand in MK.SPRZEDAZ:
        return MK.SPRZEDAZ[brand]
    return {"huawei": huawei, "sigenergy": sigen, "solaredge": solaredge, "foxess": foxess, "programy": deye, "okno": window}.get(SW.profile(brand, es)[1])


def settings(cfg, devices: list[dict], states: dict, reg: dict, now: datetime, od: datetime, do: datetime, cel: int, trwa=None, dalej=False):
    """→ (ustawienia sprzedaży dla tego falownika, problem albo None, przycisk „wyślij”)."""
    brand = getattr(cfg, "inverter_brand", None)
    inv, trwa = dict(cfg.entities.inverter or {}), trwa or {}
    from .drivers import controller
    if any(d["encje"].get("bateria_procent") for d in getattr(cfg, "drugie", ()) or ()) and not trwa:
        return [], _b("Przy dwóch falownikach z bateriami eManager nie sprzedaje prądu do sieci: druga bateria mogłaby ładować się prądem oddawanym przez pierwszą.",
                      "With two battery inverters eManager doesn't sell to the grid: the second battery could charge itself from what the first one gives out."), None
    es = SW.inverter_entities(brand, devices, states, reg) or []
    if not es and controller(brand) is None:           # marka bez własnej integracji: urządzenie, z którego jest okno ładowania
        from . import devices as DV
        dev = (reg.get(inv.get("ladowanie_start_godzina") or "") or {}).get("urzadzenie")
        es = [e for e in DV.entity_list(states, reg) if dev and e.get("urzadzenie") == dev]
    if not es and controller(brand) != "givtcp":
        return [], _b("Nie znalazłem wybranego falownika w Home Assistant.", "I couldn't find the chosen inverter in Home Assistant."), None
    fn = _driver(brand, es)
    if fn is None:
        return [], _b("Integracja tego falownika nie pozwala zmieniać ustawień baterii, więc eManager nie może z niego sprzedawać.",
                      "This inverter's integration doesn't allow battery settings to be changed, so eManager can't sell from it."), None
    giv = next(((d.get("encje") or {}) for d in devices if d.get("kategoria") == "falownik"), {})
    return fn({"es": es, "states": states, "inv": inv, "giv": giv, "cfg": cfg, "now": now, "od": od, "do": do, "cel": cel, "dalej": dalej,
               "trwa": {k: r["ustaw"] for k, r in trwa.items()}, "bylo": {k: r["bylo"] for k, r in trwa.items()}})


def check(client, store, cfg, devices: list[dict], states: dict, now: datetime) -> dict:
    """Czy z tego falownika da się sprzedawać (do interfejsu i planu) → {moze, powod}."""
    if (T := store.sale_copy().get("trwa")) and not T.get("zamyka"):
        store.sale_info = {"moze": True, "powod": None}
        return store.sale_info
    _, bad, _ = settings(cfg, devices, states, SW.registry(client), now, now, now + timedelta(minutes=30), 50)
    store.sale_info = {"moze": bad is None, "powod": bad}
    return store.sale_info


def for_plan(store, now: datetime | None = None) -> dict | None:
    """Co plan ma wiedzieć o sprzedaży. None = wyłączona. aktywna = plan może na nią liczyć, bo eManager ją wykona."""
    c = store.control_copy()
    m = mode(c)
    if m == "wyl":
        return None
    S, info = store.sale_copy(), getattr(store, "sale_info", None) or {}
    paused = S.get("pauza") == (now or datetime.now()).strftime("%Y-%m-%d")
    T = S.get("trwa") or {}
    return {"tryb": m, "min_soc": normal(c.get("sprzedaz"))["min_soc"], "aktywna": m == "sterowanie" and bool(info.get("moze")) and not paused,
            "trwa": bool(T) and not T.get("zamyka") and not T.get("test")}


# ---------------------------------------------------------------------------------------------------------------
# Krok co minutę
# ---------------------------------------------------------------------------------------------------------------
def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%S")


def _read(states: dict, r: dict):
    v = _state(states, r.get("czytaj") or r["encja"])
    return None if str(v).lower() in ("none", "", "unknown", "unavailable") else v


def _send(client, store, cfg, rows: list[dict], btn: str | None, now: datetime, why: dict) -> dict:
    """Wyślij wiersze [{…, bylo, ustaw}] do falownika i dopisz do dziennika zmian."""
    from .drivers import controller
    from .ev import _entry
    giv, recs = controller(getattr(cfg, "inverter_brand", None)) == "givtcp", []
    for r in rows:
        rec = {k: r[k] for k in ("rola", "co", "encja", "bylo", "ustaw", "jak")} | {"sprawdz": r["ustaw"]}
        if r.get("czytaj"):
            rec["czytaj"] = r["czytaj"]
        if r.get("luzny"):
            rec["jak"] = "brak"
        try:
            if r.get("akcja"):
                client.inverter_call(*r["akcja"], confirmed=True)
            elif giv:
                client.set_givtcp(r["encja"], r["ustaw"], confirmed=True)
            else:
                client.inverter_call(*_call(r["encja"], r["ustaw"]), confirmed=True)
            rec["stan"] = "wyslane"
        except Exception as ex:  # noqa: BLE001
            rec.update(stan="blad", blad=str(ex)[:200])
        recs.append(rec)
    if btn and any(r["stan"] == "wyslane" for r in recs):
        try:
            client.inverter_call("button", "press", {"entity_id": btn}, confirmed=True)
        except Exception as ex:  # noqa: BLE001
            for r in recs:
                r.update(stan="blad", blad=str(ex)[:200])
    e = _entry("auto", recs, now, dev="sprzedaz")
    e["sterownik"] = "sprzedaz"
    e["wynik"] = "blad" if any(r["stan"] == "blad" for r in recs) else "ok"
    e["opis"] = {lg: why[lg] + ": " + "; ".join(f"{r['co'][lg]}: {_txt(r['bylo'])} → {_txt(r['ustaw'])}" for r in recs) for lg in ("pl", "en")}
    store.add_write(e)
    return e


def _txt(v) -> str:
    n = _num(v)
    return f"{n:g}" if n is not None else "?" if v is None else str(v)


def _known(T: dict) -> dict:
    return {r["encja"]: r for r in T["nast"]}


def _diff(rows: list[dict], states: dict) -> list[dict] | None:
    """Które ustawienia trzeba zmienić. None = któregoś nie da się teraz odczytać (nie zapisujemy w ciemno)."""
    out = []
    for r in rows:
        cur = _read(states, r)
        if cur is None:
            return None
        if not SW.matches(cur, r["ustaw"], r["jak"]):
            out.append({**r, "bylo": cur, "akcja": r.get("start")})
    return out


def _notice(notice, key: str, pl: str, en: str) -> None:
    if notice:
        notice(key, pl, en)


def _car(store, flow: dict | None) -> bool:
    """Czy auto się ładuje albo bateria jest przez nie trzymana (ev.py)."""
    held = (store.ev_copy() if hasattr(store, "ev_copy") else {}).get("trzyma")
    return bool(held) or any(d.get("kategoria") == "ev" and (d.get("w") or 0) > CAR_W for d in (flow or {}).get("urzadzenia") or [])


def _auto_car(store) -> bool:
    """Czy auto ładuje się, bo tak zdecydował eManager (tanie okno, słońce), a nie użytkownik („Ładuj teraz”) ani sama ładowarka."""
    c, ev = store.control_copy(), store.ev_copy() if hasattr(store, "ev_copy") else {}
    return c.get("tryb") == "sterowanie" and bool((c.get("urzadzenia") or {}).get("ev")) and ev.get("stan") in ("okno", "slonce") and (ev.get("prad") or 0) > 0


def holding(store, now: datetime) -> bool:
    """Czy eManager ma teraz niczego sam nie włączać (auto, grzałka): sprzedaż trwa albo zaraz ruszy.
    Gdy falownik nie przyjmuje końca sprzedaży, nie blokujemy innych urządzeń bez końca."""
    from . import wezwania as WZ
    S = store.sale_copy()
    T, asked = S.get("trwa"), _dt(S.get("szykuje"))
    if T:
        return not (T.get("zamyka") and (T.get("proby") or 0) >= 3)
    return WZ.cisza(store, now) or asked is not None and timedelta(0) <= now - asked < timedelta(minutes=HOLD_MIN)


def step(client, store, cfg, devices: list[dict], states: dict, snap: dict | None, now: datetime, notice=None, flow: dict | None = None, ready=None) -> dict | None:
    """ready() – ostatnie pytanie przed startem (grzałka już stoi?); False = spróbuj za minutę.
    → {"stan"}: „sprzedaje” / „konczy” (wtedy sterownik ładowania czeka), „proba”, „czeka”, „pauza” albo None."""
    S = store.sale_copy()
    c = store.control_copy()
    m, floor = mode(c), max(normal(c.get("sprzedaz"))["min_soc"], getattr(cfg, "battery_min_pct", 0) or 0)
    soc = pct(_state(states, getattr(cfg.entities, "soc", None)))
    from . import wezwania as WZ
    ax = WZ.blok(store, devices, cfg, now)                       # płatne wezwanie sieci: ma pierwszeństwo przed zwykłą sprzedażą i własny poziom baterii
    if ax:
        m, floor = ax["tryb"], ax["cel"]
    obcy = WZ.zajety(store, now)                                 # falownikiem steruje Axle
    if S.get("trwa"):
        if obcy and not S["trwa"].get("zamyka"):
            return stop(client, store, cfg, states, now, notice, "axle", S["trwa"])
        return _running(client, store, cfg, devices, states, snap, now, notice, flow, S, m, floor, soc, ax)
    if obcy:
        return {"stan": "axle"}
    if ax:
        r = _start(client, store, cfg, devices, states, snap, now, notice, flow, ready, S, m, floor, soc, ax)
        if m == "sterowanie" and r and r["stan"] != "sprzedaje":
            WZ.nie_ruszylo(store, now, r.get("problem") or CZEKA.get(r.get("czemu")) or CZEKA["stan"], notice)
        return r
    return _start(client, store, cfg, devices, states, snap, now, notice, flow, ready, S, m, floor, soc)


CZEKA = {"poziom": _b("bateria jest za blisko ustawionego poziomu, poniżej którego nie oddaje prądu", "the battery is too close to the level below which it doesn't export"),
         "soc": _b("nie ma odczytu poziomu baterii", "there is no battery level reading"), "licznik": _b("licznik sieci nie podaje odczytów", "the grid meter gives no readings"),
         "auto": _b("ładuje się auto", "the car is charging"), "pauza": _b("falownik dwa razy nie przyjął dziś ustawień", "the inverter refused the settings twice today"),
         "inne": _b("ktoś zmienił ustawienia falownika", "someone changed the inverter settings"), "starty": _b("oddawanie kilka razy się przerwało", "exporting stopped several times"),
         "brak": _b("falownik nie podaje obecnych ustawień", "the inverter doesn't report its current settings"), "stan": _b("falownik nie jest jeszcze gotowy", "the inverter isn't ready yet")}


def _start(client, store, cfg, devices, states, snap, now, notice, flow, ready, S, m, floor, soc, ax=None) -> dict | None:
    from . import wezwania as WZ
    test = _dt(S.get("test_do"))
    test = test if test and now < test and not ax else None
    if m == "wyl" and not test:
        return None
    want = {"od": now.replace(second=0, microsecond=0), "do": test, "cel": max(int(math.ceil(floor)), int(soc or 0) - 10)} if test else {"od": now.replace(second=0, microsecond=0), "do": ax["do"], "cel": ax["cel"]} if ax else current(snap, now, floor)
    day = now.strftime("%Y-%m-%d")
    if not want:
        if m != "wyl":
            check(client, store, cfg, devices, states, now)
        return {"stan": "czeka"}
    if soc is None or soc < want["cel"] + SW.START_GAP or _dt(S.get("nie_przed")) and now < _dt(S["nie_przed"]) and not test:
        return {"stan": "czeka", "czemu": "soc" if soc is None else "poziom" if soc < want["cel"] + SW.START_GAP else "inne"}
    if S.get("pauza") == day and not test:
        return {"stan": "pauza", "czemu": "pauza"}
    if ax and not WZ.licznik_ok(flow):                           # bez licznika nie widać, czy prąd idzie do sieci, ani ile się należy
        return {"stan": "czeka", "czemu": "licznik"}
    starts = [t for t in S.get("starty") or [] if str(t)[:10] == day]
    if ax and len([t for t in S.get("starty") or [] if _dt(t) >= ax["od"]]) >= WZ.STARTY:
        return {"stan": "czeka", "czemu": "starty"}
    if not test and not ax and (len(starts) >= MAX_STARTS or (_dt(S.get("koniec")) and now - _dt(S["koniec"]) < timedelta(minutes=REST_MIN))):
        return {"stan": "czeka"}
    if _car(store, flow) and not _auto_car(store):               # auto się ładuje: prąd z baterii poszedłby do auta, nie do sieci
        return {"stan": "czeka", "czemu": "auto"}
    rows, bad, btn = settings(cfg, devices, states, SW.registry(client), now, want["od"], want["do"], want["cel"])
    store.sale_info = {"moze": bad is None, "powod": bad}
    if bad:
        return {"stan": "nie_da_sie", "problem": bad}
    from . import marki as MK
    if MK.trwa(store, states, now):                              # bateria jeszcze ładuje się z sieci: najpierw oddajemy tamte ustawienia (sterowniki.step)
        return {"stan": "czeka"}
    need = _diff(rows, states)
    if need is None:
        return {"stan": "brak_odczytu", "czemu": "brak"}
    if m != "sterowanie" and not test:                           # Próba: ta sama decyzja, tylko wpis do dziennika
        sig = f"sprzedaz|{want['od']:%H:%M}|" + ";".join(f"{w['encja']}={w['ustaw']}" for w in need)
        until = _dt(S.get("proba_do"))
        if need and not (until and now < until):                 # jeden wpis na jedną sprzedaż
            store.add_trial({"czas": now.strftime("%Y-%m-%dT%H:%M"), "dry": True, "sig": sig, "stan": "zapis", "sprzedaz": True,
                             "zmiany": [{"co": w["co"], "encja": w["encja"], "teraz": w["bylo"], "powinno": w["ustaw"]} for w in need],
                             "ile": len(need), "uzyte": 0, "limit": None})
        store.sale_update(proba_do=_iso(want["do"]))
        return {"stan": "proba", "zmiany": len(need)}
    from . import pilnuj as PI
    theirs = {e for x in (store.guard_copy().get("sprawy") or {}).values() if x["stan"] in ("czeka", "zostaw") for e in x["encje"]}
    if theirs & {r["encja"] for r in rows}:                      # ktoś właśnie zmienił to ustawienie poza eManager
        return {"stan": "czeka", "czemu": "inne"}
    if _auto_car(store):                                         # auto ładowane przez eManager: najpierw je zatrzymujemy (ev.py), potem sprzedaż
        asked = _dt(S.get("szykuje"))
        if asked is None or now - asked >= timedelta(minutes=ASK_AGAIN_MIN):
            store.sale_update(szykuje=_iso(now))
        return {"stan": "czeka"}
    if ready and not ready():                                    # grzałka jeszcze grzeje – wzięłaby prąd z baterii
        return {"stan": "czeka"}
    span = f"{want['od']:%H:%M}–{want['do']:%H:%M}"
    known = [{**r, "bylo": _read(states, r), "pewne": False} for r in rows]
    T = {"id": uuid.uuid4().hex[:12], "od": _iso(want["od"]), "start": _iso(now), "do": _iso(want["do"]), "cel": want["cel"], "cel_f": want["cel"],
         "soc": soc, "axle": bool(ax), "wezwanie": ((store.sale_copy().get("axle") or {}).get("od") if ax else None), "nast": known, "przycisk": btn, "test": bool(test), "zamyka": False, "zapis": None}
    store.sale_update(trwa=T, starty=starts + [_iso(now)], test_do=None, szykuje=None)     # najpierw na dysk: po awarii wiadomo, co cofnąć
    if need:
        e = _send(client, store, cfg, need, btn, now, _b("Sprzedaż z baterii", "Battery export"))
        PI.written(store, e["zmiany"], now)
        T["zapis"] = e["id"]
        store.sale_update(trwa=T)
    if ax:
        _notice(notice, "sprzedaz:" + T["id"], f"eManager oddaje prąd na wezwanie Axle: {span}, najniżej do {want['cel']}%.",
                f"eManager is exporting for the Axle event: {span}, down to {want['cel']}% at the lowest.")
        return {"stan": "sprzedaje", "zmiany": len(need)}
    _notice(notice, "sprzedaz:" + T["id"], f"eManager zaczął sprzedaż z baterii: {span}, najniżej do {want['cel']}%.",
            f"eManager started selling from the battery: {span}, down to {want['cel']}% at the lowest.")
    return {"stan": "sprzedaje", "zmiany": len(need)}


WHY = {"koniec": _b("koniec zaplanowanego czasu", "end of the planned time"), "poziom": _b("bateria doszła do wybranego poziomu", "the battery reached the chosen level"),
       "plan": _b("plan się zmienił", "the plan changed"), "wylaczona": _b("sprzedaż została wyłączona", "selling was switched off"),
       "odczyt": _b("nie ma odczytu poziomu baterii", "there is no battery level reading"), "odmowa": _b("falownik nie przyjął ustawień", "the inverter didn't take the settings"),
       "inne": _b("ktoś zmienił ustawienia falownika", "someone changed the inverter settings"), "brak_pradu": _b("prąd nie popłynął do sieci", "no power went to the grid"),
       "auto": _b("ładuje się auto", "the car is charging"), "axle": _b("zaraz zaczyna się wezwanie, przy którym falownikiem steruje Axle", "an event is about to start in which Axle controls the inverter"),
       "wypisany": _b("nie bierzesz już udziału w wezwaniu Axle", "you have opted out of the Axle event"), "licznik": _b("licznik sieci przestał podawać odczyty", "the grid meter stopped reading"),
       "stop": _b("eManager jest zatrzymywany", "eManager is being stopped"), "falownik": _b("zmienił się wybrany falownik", "the chosen inverter changed")}


def _running(client, store, cfg, devices, states, snap, now, notice, flow, S, m, floor, soc, ax=None) -> dict:
    from . import wezwania as WZ
    from .drivers import controller
    T = S["trwa"]
    byl, T["axle"] = T.get("axle"), bool(ax) and not T["test"]  # zwykła sprzedaż płynnie przechodzi w wezwanie i z powrotem
    A = store.sale_copy().get("axle") or {}
    wait = 10 if controller(getattr(cfg, "inverter_brand", None)) == "givtcp" else SW.PENDING_MIN
    waiting = SW._confirm(client, store, states, now, "sprzedaz", wait)
    for r in T["nast"]:                                          # ustawienie choć raz odczytane jako nasze
        r["pewne"] = r["pewne"] or SW.matches(_read(states, r), r["ustaw"], r["jak"])
    if T["zamyka"]:
        return _close(client, store, cfg, states, now, notice, T, waiting)
    T["bez_soc"] = None if soc is not None else T.get("bez_soc") or _iso(now)
    block = {"do": _dt(T["do"]), "cel": T["cel"]} if T["test"] else {"do": ax["do"], "cel": ax["cel"]} if ax else current(snap, now, floor)
    entry = next((w for w in reversed(store.writes_copy()) if w.get("id") == T["zapis"]), None)
    why = None
    if ax:
        T["wezwanie"] = A.get("od")
    if byl and not ax and (block is None or m != "sterowanie"):
        why = "wypisany" if A.get("koniec") == "wypisany" else "koniec" if now >= _dt(T["do"]) - timedelta(minutes=1) else "wylaczona"
    elif not T["test"] and m != "sterowanie":
        why = "wylaczona"
    elif ax and ((flow or {}).get("bez_licznika") or _dt(A.get("bez_licznika")) and now - _dt(A["bez_licznika"]) >= timedelta(minutes=WZ.LICZNIK_MIN)):
        why = "licznik"
    elif _car(store, flow):
        why = "auto"
    elif T["bez_soc"] and now - _dt(T["bez_soc"]) >= timedelta(minutes=NO_SOC_MIN):
        why = "odczyt"
    elif entry and entry.get("wynik") in ("blad", "niepotwierdzone"):
        why = "odmowa"
    elif now >= _dt(T["do"]) and not (block and block["do"] > now):
        why = "koniec"
    elif block is None:
        why = "koniec" if now >= _dt(T["do"]) - timedelta(minutes=1) else "plan"
    elif soc is not None and soc <= max(block["cel"], floor):
        why = "poziom"
    elif not waiting and any(r["pewne"] and not r.get("luzny") and _read(states, r) is not None
                             and not SW.matches(_read(states, r), r["ustaw"], r["jak"]) for r in T["nast"]):
        why = "inne"
    if flow and not flow.get("przyblizone") and flow.get("siec") is not None:
        T["sprzedal_w"] = max(T.get("sprzedal_w") or 0, round(-float(flow["siec"])))
        late = now - _dt(T["start"]) >= timedelta(minutes=CHECK_MIN)
        if why is None and late and (T.get("sprzedal_w") or 0) < 200:
            why = "brak_pradu"
    if why:
        if ax and why == "poziom":
            WZ.zakoncz(store, "poziom")                      # cel osiągnięty: nie zaczynamy od nowa i nie blokujemy reszty domu
        return stop(client, store, cfg, states, now, notice, why, T)
    # plan przedłużył sprzedaż (albo pozwala zejść niżej): zapis dopiero, gdy falownik zaraz sam by skończył
    longer = block["do"] > _dt(T["do"]) and now >= _dt(T["do"]) - timedelta(minutes=5)
    lower = soc is not None and block["cel"] <= T["cel_f"] - 3 and soc <= T["cel_f"] + 1
    T["cel"] = block["cel"]
    if not waiting:
        do, cel = block["do"] if longer else _dt(T["do"]), block["cel"] if lower else T["cel_f"]
        rows, bad, btn = settings(cfg, devices, states, SW.registry(client), now, _dt(T["od"]), do, cel, _known(T), longer or lower)
        known = _known(T)
        new = [r for r in rows if r["encja"] not in known or ((longer or lower) and (r.get("start") or not SW.matches(known[r["encja"]]["ustaw"], r["ustaw"], r["jak"])))]
        if not bad and new and all(_read(states, r) is not None for r in new):
            e = _send(client, store, cfg, [{**r, "bylo": _read(states, r), "akcja": r.get("start")} for r in new], btn, now, _b("Sprzedaż z baterii – dalej", "Battery export – continued"))
            for r in new:
                known[r["encja"]] = {**r, "bylo": known.get(r["encja"], {}).get("bylo", _read(states, r)), "pewne": False}
            T.update(nast=list(known.values()), zapis=e["id"])
            T.update(do=_iso(do), cel_f=cel)
    store.sale_update(trwa=T)
    return {"stan": "sprzedaje"}


def stop(client, store, cfg, states: dict, now: datetime, notice, why: str, T: dict | None = None) -> dict | None:
    """Zakończ sprzedaż: przywróć poprzednie ustawienia (tylko te, które nadal są nasze)."""
    T = T or store.sale_copy().get("trwa")
    if not T:
        return None
    day, S = now.strftime("%Y-%m-%d"), store.sale_copy()
    T.update(zamyka=True, powod=why, proby=0, ostatnia=None)
    if why in ("odmowa", "brak_pradu") and not T["test"]:
        n = (S.get("nieudane") or {}).get(day, 0) + 1
        store.sale_update(nieudane={day: n}, **({"pauza": day} if n >= FAILS else {}))
        if n >= FAILS:
            _notice(notice, "sprzedaz_pauza:" + day, "Sprzedaż z baterii wstrzymana do jutra: " + WHY[why]["pl"] + ". Sprawdź falownik.",
                    "Battery export paused until tomorrow: " + WHY[why]["en"] + ". Check the inverter.")
    if why == "auto" and hasattr(store, "ev_copy") and store.ev_copy().get("trzyma"):
        held = (cfg.entities.inverter or {}).get("max_prad_rozladowania")
        r = next((r for r in T["nast"] if r["encja"] == held), None)
        if r and r.get("wroc", r["bylo"]) is not None:           # to samo ustawienie trzyma teraz ładowarka: ona odda wartość sprzed sprzedaży
            store.ev_update(trzyma_bylo=_num(r.get("wroc", r["bylo"])))
            r["zostaw"] = True
    if why == "inne":
        store.sale_update(nie_przed=T["do"])                     # do końca tego bloku ustawienia należą do użytkownika
    store.sale_update(trwa=T)
    return _close(client, store, cfg, states, now, notice, T, False)


def _close(client, store, cfg, states, now, notice, T: dict, waiting: bool) -> dict:
    if waiting:
        return {"stan": "konczy"}
    back, blind = [], False
    for r in reversed(T["nast"]):
        if r.get("zostaw"):
            continue
        want, cur = r.get("wroc", r["bylo"]), _read(states, r)
        if want is None:
            continue
        if cur is None:
            blind = True
            continue
        if SW.matches(cur, want, r["jak"]) and (r["pewne"] or T["proby"]):
            continue                                             # już jest tak, jak było
        if r["pewne"] and not SW.matches(cur, r["ustaw"], r["jak"]):
            continue                                             # ktoś ustawił tu coś innego – zostaje
        back.append({**r, "bylo": cur, "ustaw": want, "akcja": r.get("stop"), "luzny": False})
    why = WHY.get(T.get("powod"), WHY["koniec"])
    if not back and not blind:
        store.sale_update(trwa=None, koniec=None if T.get("powod") == "poziom" else _iso(now), ostatnia={"od": T["start"], "do": _iso(now), "powod": T.get("powod"), "test": T["test"], "moc_w": T.get("sprzedal_w")})
        w = T.get("sprzedal_w")
        if T["test"]:
            good = (w or 0) >= 200
            _notice(notice, ("sprzedaz_test:" if good else "sprzedaz_problem:") + T["id"], f"Krótka próba sprzedaży skończona. Do sieci szło najwyżej {w or 0} W. " + ("Działa." if good else "Prąd nie popłynął do sieci.") + " Ustawienia przywrócone.",
                    f"The short export test is over. At most {w or 0} W went to the grid. " + ("It works." if good else "No power went to the grid.") + " Settings restored.")
        elif T.get("wezwanie"):
            from . import wezwania as WZ
            pl, en = WZ.podsumowanie(store, T["wezwanie"])
            _notice(notice, ("axle_problem:" if T.get("powod") in ("licznik", "odczyt", "odmowa", "brak_pradu") else "sprzedaz_koniec:") + T["id"],
                    f"eManager skończył oddawać prąd na wezwanie Axle ({why['pl']}).{pl} Ustawienia przywrócone.",
                    f"eManager stopped exporting for the Axle event ({why['en']}).{en} Settings restored.")
        else:
            _notice(notice, ("sprzedaz_problem:" if T.get("powod") in ("licznik", "odczyt", "odmowa", "brak_pradu") else "sprzedaz_koniec:") + T["id"], f"eManager skończył sprzedaż z baterii ({why['pl']}). Ustawienia przywrócone.",
                    f"eManager stopped selling from the battery ({why['en']}). Settings restored.")
        return {"stan": "konczy"}
    last = _dt(T.get("ostatnia"))
    if back and (T["proby"] < 3 or last is None or now - last >= timedelta(minutes=RETRY_MIN)):
        T.update(proby=T["proby"] + 1, ostatnia=_iso(now))
        _send(client, store, cfg, back, T.get("przycisk"), now, _b("Koniec sprzedaży – " + why["pl"], "Export finished – " + why["en"]))
        if T["proby"] == 3:
            names = ", ".join(f"{r['co']['pl']} = {_txt(r['ustaw'])}" for r in back), ", ".join(f"{r['co']['en']} = {_txt(r['ustaw'])}" for r in back)
            _notice(notice, "sprzedaz_blad:" + T["id"], f"UWAGA: falownik nie przyjął końca sprzedaży z baterii. Ustaw w nim sam: {names[0]}. eManager próbuje dalej.",
                    f"WARNING: the inverter didn't take the end of battery export. Set it yourself: {names[1]}. eManager keeps trying.")
        store.sale_update(trwa=T)
    return {"stan": "konczy"}


def view(store) -> dict:
    """Do interfejsu: ustawienie, czy się da, co trwa i co wynika z planu."""
    S, c = store.sale_copy(), store.control_copy()
    T = S.get("trwa")
    return {**normal(c.get("sprzedaz")), "dziala": mode(c), "info": getattr(store, "sale_info", None),
            "trwa": {k: T.get(k) for k in ("start", "do", "cel", "zamyka", "test", "sprzedal_w")} if T else None,
            "ostatnia": S.get("ostatnia"), "pauza": S.get("pauza"), "plan": (store.snapshot() or {}).get("sprzedaz")}
