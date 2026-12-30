"""Kolejne marki falowników: sterowanie ładowaniem z sieci i sprzedażą, zbudowane z definicji ich integracji w Home Assistant.

sterowniki.py zna marki, które mają własny, niepowtarzalny układ ustawień. Tu są pozostałe, opisane dwoma wspólnymi wzorami:

  • OKNO: falownik ma godziny ładowania (LuxPower / EG4, Growatt, Victron). eManager wpisuje je z góry, więc bateria
    naładuje się także wtedy, gdy Home Assistant nie działa. Okno przez północ dzielimy na dwa (te falowniki liczą godziny
    w obrębie doby); Victron ma start i długość, więc dzielić nie trzeba.
  • NA ŻĄDANIE: falownik ma tylko „ładuj teraz” (Fronius, Tesla, Enphase, AlphaESS, Anker, EP Cube, Hanchu). eManager włącza to
    na czas ładowania, po dojściu do celu TRZYMA baterię do końca tanich godzin (inaczej zasilałaby z niej auto i dom,
    chociaż prąd z sieci jest tani) i ODDAJE poprzednie ustawienia: po naładowaniu, po zmianie planu, po wyjściu ze Sterowania
    i przy zatrzymaniu dodatku. Poprzednią wartość bierze z dziennika zmian, więc restart jej nie gubi. Gdy w tym czasie
    ktoś ustawił coś innego, zostaje jego ustawienie.

Klucze encji i akcje pochodzą z kodu integracji; nikt jeszcze nie sprawdził tego na prawdziwych falownikach tych marek.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

from . import sterowniki as SW
from .data import _num

ODDAJ_MIN = 15           # co ile minut ponawiamy nieudane oddanie ustawień
DAWNO_H = 36             # starszych zapisów ładowania już nie cofamy – od tego czasu ustawienia należą do użytkownika


def _b(pl: str, en: str) -> dict:
    return {"pl": pl, "en": en}


def _call(eid: str, v) -> tuple:
    from .sprzedaz import _call as c
    return c(eid, v)


def _stan(states: dict, e: dict | None) -> str:
    return str((states.get((e or {}).get("id") or "") or {}).get("state") or "")


def _atr(states: dict, e: dict | None, k: str):
    return ((states.get((e or {}).get("id") or "") or {}).get("attributes") or {}).get(k)


def _jest(states: dict, e: dict | None) -> bool:
    return e is not None and _stan(states, e).lower() not in ("", "none", "unknown", "unavailable")


def _opcja(states: dict, e: dict | None, *names: str) -> str | None:
    """Opcja listy niezależnie od zapisu: „charge_from_grid” i „Charge from Grid” to to samo."""
    norm = lambda s: str(s).lower().replace("_", " ").strip()      # noqa: E731
    return next((o for n in names for o in _atr(states, e, "options") or [] if norm(o) == norm(n)), None)


def moc_ladowania(cfg) -> int:
    """Ile watów wolno brać z sieci do baterii: moc ładowania baterii, ale nie więcej niż granica wpisana przez użytkownika."""
    from ..model import BatterySpec
    from .capacity import power_limits
    bat, _ = power_limits(cfg)
    w = bat.get("max_charge_w") or BatterySpec(capacity_kwh=10).max_charge_w
    lim = getattr(cfg, "grid_charge_max_w", None)
    return int(min(w, lim) if lim else w)


# ---------------------------------------------------------------------------------------------------------------
# Wzór 1: godziny ładowania w falowniku
# ---------------------------------------------------------------------------------------------------------------
_LUX_TYP = lambda s: "time" in s.lower()                           # noqa: E731 – „According to Time”, „…SOC and Time”
_SIEC, _SOC = ("Ładowanie z sieci", "Grid charging"), ("Ładuj do (SOC)", "Charge to (SOC)")
# sloty: (start, koniec, [włączniki slotu]); wspolne: włączniki całego ładowania. Włącznik: (klucz, wartość włączona, wyłączona
# albo None = przy wyłączaniu nie ruszamy, (pl, en), czy obecna wartość już wystarcza). obce: sloty użytkownika – tylko ostrzegamy.
OKNA: dict[str, list[dict]] = {
    "luxpower": [
        {"sloty": [("ac_charging_start_time", "ac_charging_end_time", []), ("ac_charging_start_time_1", "ac_charging_end_time_1", [])],
         "wspolne": [("ac_charge_type", "According to Time", None, ("Sposób ładowania z sieci", "AC charge type"), _LUX_TYP), ("ac_charging", "on", "off", _SIEC, None)],
         "soc": "ac_charge_soc_limit", "obce": [("ac_charging_start_time_2", "ac_charging_end_time_2", None)]},
        {"sloty": [("ac_charge_start_time_1", "ac_charge_end_time_1", []), ("ac_charge_start_time_2", "ac_charge_end_time_2", [])],
         "wspolne": [("ac_charge", "on", "off", _SIEC, None)], "soc": "ac_charge_soc_limit", "obce": [("ac_charge_start_time_3", "ac_charge_end_time_3", None)]},
    ],
    "growatt_modbus": [
        {"sloty": [(f"time_period_{i}_start", f"time_period_{i}_end", [(f"time_period_{i}_enable", "Enabled", "Disabled", (f"Okres {i}", f"Period {i}"), None)]) for i in (1, 2)],
         "wspolne": [("ac_charge_enable", "Enabled", None, _SIEC, None)], "soc": "charge_stopped_soc",
         "obce": [("time_period_3_start", "time_period_3_end", "time_period_3_enable")]},
        {"sloty": [(f"mod_tou_{i}_start", f"mod_tou_{i}_end", [(f"mod_tou_{i}_priority", "Battery Priority", None, (f"Okres {i} – pierwszeństwo", f"Period {i} – priority"), None),
                                                               (f"mod_tou_{i}_enable", "Enabled", "Disabled", (f"Okres {i}", f"Period {i}"), None)]) for i in (1, 2)],
         "wspolne": [("allow_grid_charge", "Enabled", None, _SIEC, None)], "soc": None,
         "obce": [(f"mod_tou_{i}_start", f"mod_tou_{i}_end", f"mod_tou_{i}_enable", f"mod_tou_{i}_priority") for i in range(3, 10)]},
    ],
}
_BRAK_OKNA = {
    "luxpower": _b("Nie widzę godzin ładowania z sieci („AC charge start / end time”). W integracji EG4 te encje są domyślnie wyłączone – włącz je w Home Assistant. W integracji LuxPower wyłącz „tylko odczyt”.",
                   "I can't see the grid charge times (“AC charge start / end time”). The EG4 integration has these entities off by default – enable them in Home Assistant. In the LuxPower integration, switch “read only” off."),
    "growatt_modbus": _b("Nie widzę okresów ładowania tego Growatta (okres 1: start, koniec, włącznik). Włącz te encje w Home Assistant; w części modeli integracja nie pozwala ich zmieniać.",
                         "I can't see this Growatt's charge periods (period 1: start, end, enable). Enable those entities in Home Assistant; on some models the integration doesn't allow changing them."),
    "victron_gx": _b("Nie widzę „Scheduled charging” z ESS. eManager steruje Victronem przez wbudowaną integrację „Victron GX” (albo „Victron MQTT” z HACS) i potrzebuje włączonego ESS.",
                     "I can't see ESS “Scheduled charging”. eManager controls Victron through the built-in “Victron GX” integration (or “Victron MQTT” from HACS) and needs ESS enabled."),
}


def _wariant(brand: str, es: list[dict]) -> dict | None:
    return next((v for v in OKNA.get(brand, ()) if all(SW.find(es, k, ("time",)) for k in v["sloty"][0][:2])
                 and all(SW.find(es, w[0], ("select", "switch")) for w in v["sloty"][0][2])), None)


def _victron(es: list[dict]) -> dict | None:
    """Pierwszy slot „Scheduled charging” → {start, dlugosc, soc, dni, wl}. Klucz tłumaczenia jest wspólny dla slotów, więc numer bierzemy z unique_id."""
    for i in range(0, 6):
        got = {n: SW.find(es, f"system_ess_schedule_charge_{i}_{k}", (d,)) for n, k, d in
               (("start", "start", "time"), ("dlugosc", "duration", "number"), ("soc", "soc", "number"), ("dni", "days", "select"), ("wl", "enabled", "switch"))}
        if got["start"] and got["dlugosc"] and got["dni"] and got["wl"]:
            return got | {"nr": i}
    return None


def _ust(rola: str, states: dict, e: dict, v, jak: str, pl: str, en: str) -> list[dict]:
    """Zapis tylko wtedy, gdy wartość się różni."""
    cur = _stan(states, e)
    return [] if SW.matches(cur, v, jak) else [SW._w(rola, e, cur, str(v)[:5] if jak == "czas" else v, pl, en, _call(e["id"], v), jak)]


def _okno_victron(es, states, want) -> tuple[list[dict], dict | None]:
    s = _victron(es)
    if not s:
        return [], _BRAK_OKNA["victron_gx"]
    if not want:
        return _ust("okno_wlacz", states, s["wl"], "off", "tekst", "Ładowanie według godzin", "Scheduled charging"), None
    if "external" in _stan(states, SW.find(es, "system_ess_batterylife_state", ("select", "sensor"))).lower():
        return [], _b("ESS w Victronie jest w trybie „External control”, w którym nie ładuje według godzin. Przełącz go na „Optimized”.",
                      "Victron's ESS is in “External control” mode, which doesn't charge by the clock. Switch it to “Optimized”.")
    a = want["od"].hour * 60 + want["od"].minute
    ile = min(1440, int((want["do"] - want["od"]).total_seconds() // 60))
    out = _ust("okno_start", states, s["start"], SW._hms(a), "czas", "Start ładowania", "Charge start")
    out += _ust("okno_dlugosc", states, s["dlugosc"], ile, "num", "Czas ładowania (min)", "Charge duration (min)")
    if s["soc"]:
        out += _ust("soc", states, s["soc"], want["cel"], "num", *_SOC)
    dni = _ust("okno_dni", states, s["dni"], _opcja(states, s["dni"], "every_day") or "every_day", "tekst", "Dni ładowania", "Charge days")
    return out + dni + _ust("okno_wlacz", states, s["wl"], "on", "tekst", "Ładowanie według godzin", "Scheduled charging"), None


def okno(brand: str):
    """Profil „okno” tej marki: (es, states, want, now, soc, cfg) → (zapisy, problem)."""
    def fn(es, states, want, now, soc, cfg):
        if brand == "victron_gx":
            return _okno_victron(es, states, want)
        v = _wariant(brand, es)
        if not v:
            return [], _BRAK_OKNA[brand]
        if want:
            a, b = want["od"].hour * 60 + want["od"].minute, want["do"].hour * 60 + want["do"].minute
            per = [(a, b)] if a < b else [(a, 1439)] + ([(0, b)] if b else [])
        else:
            per = []
        slots = [(SW.find(es, s, ("time",)), SW.find(es, k, ("time",)), wl) for s, k, wl in v["sloty"]]
        if len(per) > 1 and not all(slots[1][:2]):
            return [], _b("Tanie godziny przechodzą przez północ, a nie widzę drugiego okna ładowania. Włącz jego encje w Home Assistant.",
                          "The cheap hours run past midnight and I can't see the second charge window. Enable its entities in Home Assistant.")
        out: list[dict] = []
        # bez włącznika slotu wyłączamy całe ładowanie wspólnym włącznikiem, a godzin nie ruszamy
        for i, (s, k, wl) in enumerate(slots):
            if not (s and k):
                continue
            nr = f" {i + 1}" if len(slots) > 1 else ""
            pr = per[i] if i < len(per) else (None if wl or not per else (0, 0))
            if pr is not None:
                pusty = SW._mins(_stan(states, s)) == SW._mins(_stan(states, k)) and pr == (0, 0)
                if not pusty:
                    out += _ust(f"okno{i + 1}_start", states, s, SW._hms(pr[0]), "czas", "Start ładowania" + nr, "Charge start" + nr)
                    out += _ust(f"okno{i + 1}_koniec", states, k, SW._hms(pr[1]), "czas", "Koniec ładowania" + nr, "Charge end" + nr)
            for key, on, off, (pl, en), _ in wl:
                if (e := SW.find(es, key, ("select", "switch"))) and (val := on if i < len(per) else off):
                    out += _ust(f"okno{i + 1}_{key.rsplit('_', 1)[-1]}", states, e, val, "tekst", pl, en)
        if per and v["soc"] and (e := SW.find(es, v["soc"], ("number",))):
            top = _num(_atr(states, e, "max"))
            out += _ust("soc", states, e, int(min(want["cel"], top) if top else want["cel"]), "num", *_SOC)
        for key, on, off, (pl, en), ok in v["wspolne"]:
            e, val = SW.find(es, key, ("select", "switch")), on if per else off
            if e and val and not (per and ok and ok(_stan(states, e))):
                out += _ust("ladowanie_" + key, states, e, val, "tekst", pl, en)
        return out, _obce(es, states, v)
    return fn


def _slot_dziala(es, states, s, k, wl=None, prio=None) -> tuple | None:
    a, b = (SW._mins(_stan(states, SW.find(es, x, ("time",)))) for x in (s, k))
    if a is None or b is None or a == b:
        return None
    if wl and _stan(states, SW.find(es, wl, ("select", "switch"))).lower() not in ("on", "enabled"):
        return None
    if prio and "battery" not in _stan(states, SW.find(es, prio, ("select",))).lower():
        return None
    return a, 1440 if b == 1439 else b


def _obce(es, states, v) -> dict | None:
    """Pozostałe okna ładowania są użytkownika: nie ruszamy ich, ale mówimy, że bateria ładuje się także wtedy."""
    if not any(_slot_dziala(es, states, *o) for o in v["obce"]):
        return None
    return _b("eManager ustawia tylko pierwsze dwa okna ładowania. Włączone jest też kolejne, więc bateria ładuje się wtedy poza planem. Wyłącz je w aplikacji falownika.",
              "eManager only sets the first two charge windows. Another one is on too, so the battery also charges outside the plan. Switch it off in the inverter's app.")


def okresy(brand: str, es, states) -> list[tuple]:
    """Kiedy falownik przy OBECNYCH ustawieniach ładuje z sieci → [(od, do)] w minutach doby (dla sterowniki.covered)."""
    if brand == "victron_gx":
        s = _victron(es)
        a, ile = (SW._mins(_stan(states, s["start"])), _num(_stan(states, s["dlugosc"]))) if s else (None, None)
        if a is None or not ile or _stan(states, s["wl"]).lower() != "on" or _stan(states, s["dni"]).lower().replace(" ", "_") != "every_day":
            return []
        return [(0, 1440)] if ile >= 1440 else [(a, (a + int(ile)) % 1440)]
    v = _wariant(brand, es)
    if not v or any((e := SW.find(es, k, ("select", "switch"))) and not (ok(_stan(states, e)) if ok else _stan(states, e).lower() == on.lower())
                    for k, on, _, _, ok in v["wspolne"]):
        return []
    out = []
    for s, k, wl in v["sloty"]:
        en, pr = next((w[0] for w in wl if w[0].endswith("enable")), None), next((w[0] for w in wl if w[0].endswith("priority")), None)
        if r := _slot_dziala(es, states, s, k, en, pr):
            out.append(r)
    return out


def ustawienia_okna(brand: str, es) -> list[tuple]:
    """Co pilnować przed zmianami spoza eManager (pilnuj.py) → [(encja, pl, en, jednostka)]."""
    if brand == "victron_gx":
        s = _victron(es) or {}
        rows = [("start", "Start ładowania", "Charge start", ""), ("dlugosc", "Czas ładowania", "Charge duration", "min"), ("soc", *_SOC, "%"), ("wl", "Ładowanie według godzin", "Scheduled charging", "")]
        return [(s[k], pl, en, j) for k, pl, en, j in rows if s.get(k)]
    v = _wariant(brand, es)
    if not v:
        return []
    out = []
    for i, (s, k, wl) in enumerate(v["sloty"], 1):
        out += [(s, ("time",), f"Start ładowania {i}", f"Charge start {i}", ""), (k, ("time",), f"Koniec ładowania {i}", f"Charge end {i}", "")]
        out += [(w[0], ("select", "switch"), *w[3], "") for w in wl]
    out += [(w[0], ("select", "switch"), *w[3], "") for w in v["wspolne"]] + ([(v["soc"], ("number",), *_SOC, "%")] if v["soc"] else [])
    return [(e, pl, en, j) for key, dom, pl, en, j in out if (e := SW.find(es, key, dom))]


# ---------------------------------------------------------------------------------------------------------------
# Wzór 2: „ładuj teraz” i oddanie poprzednich ustawień
# ---------------------------------------------------------------------------------------------------------------
def _czas(s) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s)[:19])
    except ValueError:
        return None


def moje(writes: list[dict], encja: str, now: datetime | None = None) -> dict | None:
    """Czy to ustawienie jest teraz takie, bo eManager ładuje baterię → {ustaw, bylo (wartość sprzed ładowania), do}."""
    got = None
    for w in reversed(writes):
        for r in reversed(w.get("zmiany") or []):
            if r.get("encja") != encja:
                continue
            etap, stan = r.get("etap"), r.get("stan")
            if w.get("zrodlo") == "auto" and stan == "blad" or etap == "wroc" and stan == "niepotwierdzone":
                continue                                     # nieudane – falownik ma to, co przedtem
            t = _czas(w.get("czas"))
            if w.get("zrodlo") != "auto" or etap != "laduj" or now and t and now - t > timedelta(hours=DAWNO_H):
                return got
            if got is None:
                got = {"ustaw": r.get("ustaw"), "bylo": r.get("bylo"), "do": r.get("do"), "jak": r.get("jak"), "trzyma": bool(r.get("trzyma"))}
            elif SW.matches(got["bylo"], r.get("ustaw"), r.get("jak") or "tekst"):
                got["bylo"] = r.get("bylo")                  # zmieniliśmy to kilka razy z rzędu – liczy się wartość sprzed pierwszej
            else:
                return got                                   # pomiędzy ktoś ustawił swoje
    return got


def _nadal(m: dict | None, states: dict, encja: str, now: datetime, czytaj: str | None = None) -> bool:
    """Czy nasze ustawienie jeszcze trwa (falownik go nie zakończył i nikt go nie zmienił)."""
    if not m:
        return False
    if m.get("do"):
        end = _czas(m["do"])
        return end is not None and now < end and (m["jak"] == "brak" or SW.matches((states.get(encja) or {}).get("state"), m["ustaw"], m["jak"]))
    return SW.matches((states.get(czytaj or encja) or {}).get("state"), m["ustaw"], m["jak"] or "tekst")


def trwa(store, states: dict, now: datetime) -> bool:
    """Czy trwa ładowanie „na żądanie” włączone przez eManager (sprzedaż czeka, aż ustawienia zostaną oddane)."""
    ws = store.writes_copy()
    ids = {(r["encja"], r.get("czytaj")) for w in ws[-60:] for r in w.get("zmiany") or [] if r.get("etap") == "laduj" and r.get("kotwica")}
    return any(_nadal(moje(ws, e, now), states, e, now, c) for e, c in ids)


def _r(rola: str, e: dict, ustaw, jak: str, pl: str, en: str, **kw) -> dict:
    """Jedno ustawienie ładowania. kw: kotwica (to ono naprawdę włącza ładowanie), start (wpisywane tylko przed włączeniem),
    zostaw (bez przywracania), wroc (inna wartość na koniec), czytaj (skąd odczyt), wlacz / wylacz (akcja HA), do (samo się skończy)."""
    return {"rola": rola, "e": e, "ustaw": ustaw, "jak": jak, "co": (pl, en), **kw}


class _X:
    """Wszystko, czego potrzebuje opis marki, żeby powiedzieć „ładuj teraz”."""
    def __init__(self, es, states, want, now, soc, cfg, ws, trzymaj=False):
        self.trzymaj = trzymaj                               # cel osiągnięty: bateria ma już nie ładować, ale i nie oddawać
        self.es, self.st, self.now, self.soc, self.cfg, self.ws = es, states, now, soc, cfg, ws
        self.cel = int((want or {}).get("cel") or 100)
        self.do = (want or {}).get("do") or now + timedelta(minutes=30)
        self.minut = max(1, math.ceil((self.do - now).total_seconds() / 60))
        self.w = moc_ladowania(cfg)

    def e(self, key, *dom):
        return SW.find(self.es, key, dom)

    def s(self, e):
        return _stan(self.st, e)

    def moje(self, e):
        m = moje(self.ws, e["id"], self.now)
        return m if _nadal(m, self.st, e["id"], self.now) else None


def _fronius(x: _X):
    """Integracja wbudowana: limit rozładowania poniżej zera każe ładować z sieci. Integracja sama odnawia limit co chwilę,
    a po utracie łączności falownik wraca do zwykłej pracy (gdy w opcjach jest czas powrotu)."""
    lim, wl, siec = x.e("battery_discharge_power_limit", "number"), x.e("battery_discharge_power_limit_enabled", "switch"), x.e("battery_grid_charging", "switch")
    if not (lim and wl):
        return [], _b("Nie widzę limitów baterii Froniusa. Włącz w falowniku „Inverter control via Modbus” (Communication → Modbus) i odśwież integrację Fronius.",
                      "I can't see the Fronius battery limits. Enable “Inverter control via Modbus” on the inverter (Communication → Modbus) and reload the Fronius integration.")
    proc = 100
    if getattr(x.cfg, "grid_charge_max_w", None):
        full = getattr(x.cfg, "charge_w", None) or x.w
        proc = max(5, min(100, round(100 * x.w / full)))
    cl, cwl = x.e("battery_charge_power_limit", "number"), x.e("battery_charge_power_limit_enabled", "switch")
    if x.s(cwl).lower() == "on" and (v := _num(x.s(cl))) is not None:
        if v <= 0:
            return [], _b("W Froniusie jest włączony limit ładowania baterii 0% lub mniej, więc nie da się jej ładować z sieci.",
                          "The Fronius battery charge limit is on at 0% or less, so the battery can't charge from the grid.")
        proc = min(proc, int(v))                             # suma obu limitów poniżej zera jest odrzucana przez falownik
    if x.trzymaj:
        proc = 0                                             # 0% = bateria nie oddaje prądu, a ze słońca nadal się ładuje
    rows = [_r("ladowanie_z_sieci", siec, "on", "tekst", *_SIEC)] if siec else []
    return rows + [_r("limit_rozladowania", lim, -proc, "num", "Limit rozładowania (poniżej 0 = ładuj)", "Discharge limit (below 0 = charge)"),
                   _r("limit_wlacz", wl, "on", "tekst", "Limit rozładowania włączony", "Discharge limit on", kotwica=True)], None


def _fronius_tryb(x, nazwa: tuple, moc: str, w: int, nasze: bool = False):
    """Integracja Fronius Modbus z HACS: tryb baterii i moc (moc widać dopiero po włączeniu trybu)."""
    sel, p = x["e"]("ext_control_mode", "select"), x["e"](moc, "number")
    opt, auto = _opcja(x["st"], sel, *nazwa), _opcja(x["st"], sel, "auto")
    if not (sel and p and opt and auto):
        return None, _b("Nie widzę trybu baterii („Storage control mode”) w integracji Fronius Modbus. Włącz w falowniku sterowanie przez Modbus.",
                        "I can't see the battery mode (“Storage control mode”) in the Fronius Modbus integration. Enable control via Modbus on the inverter.")
    cur = _stan(x["st"], sel)
    if cur not in (auto, opt) and not nasze and _jest(x["st"], sel):
        return None, _b(f"Bateria Froniusa jest w trybie „{cur}”, ustawionym poza eManagerem. Ustaw „Auto”, żeby eManager mógł nią sterować.",
                        f"The Fronius battery is in “{cur}” mode, set outside eManager. Set it to “Auto” so that eManager can control it.")
    top = _num(_atr(x["st"], p, "max"))
    return (sel, opt, auto, p, int(min(w, top) if top else w), cur == opt and _jest(x["st"], p)), None


def _fronius_modbus(x: _X):
    sel = x.e("ext_control_mode", "select")
    stop = _opcja(x.st, sel, "block_discharging")
    got, bad = _fronius_tryb({"e": x.e, "st": x.st}, ("charge_from_grid",), "grid_charge_power", x.w, bool(sel and x.moje(sel)))
    if bad:
        return [], bad
    sel, opt, auto, p, w, gotowe = got
    if x.trzymaj:
        return ([_r("tryb_baterii", sel, stop, "tekst", "Tryb baterii", "Battery mode", kotwica=True, wroc=auto)] if stop else []), None
    rows = [_r("tryb_baterii", sel, opt, "tekst", "Tryb baterii", "Battery mode", kotwica=True, wroc=auto)]
    return rows + ([_r("moc", p, w, "moc", "Moc ładowania z sieci", "Grid charge power", zostaw=True)] if gotowe else []), None


def _tesla(x: _X):
    """Powerwall nie ma „ładuj teraz”: gdy rezerwa jest wyższa niż poziom baterii, dobiera prąd z sieci. Rezerwy 81–99% nie przyjmuje.
    Po dojściu do celu rezerwa zostaje na nim do końca tanich godzin, żeby bateria nie zaczęła oddawać prądu za wcześnie."""
    rez, siec = x.e("backup_reserve_percent", "number"), x.e("components_disallow_charge_from_grid_with_solar_installed", "switch")
    if not rez:
        return [], _b("Nie widzę rezerwy Powerwalla („Backup reserve”). Integracja potrzebuje zgody na zarządzanie instalacją (Energy Product Settings).",
                      "I can't see the Powerwall's “Backup reserve”. The integration needs permission to manage the energy site (Energy Product Settings).")
    m, cur = x.moje(rez), _num(x.s(rez))
    swoja = _num(m["bylo"]) if m else cur
    laduje = m is not None and _num(m["ustaw"]) == 100
    if x.cel <= 82:
        v = min(x.cel, 80)
    elif x.cel >= 97:
        v = 100
    elif x.soc is None or not m:
        v = 80 if x.trzymaj else 100
    elif laduje:
        v = 100 if x.soc < x.cel else 80
    else:                                                    # już naładowana: dobieramy ubytek raz, w ostatniej godzinie, zamiast przełączać w kółko
        v = 100 if x.minut <= 60 and x.soc < x.cel - SW.START_GAP else 80
    v = max(v, int(swoja or 0))
    rows = [_r("ladowanie_z_sieci", siec, "on", "tekst", *_SIEC)] if siec else []
    return rows + [_r("rezerwa", rez, v, "num", "Rezerwa baterii", "Backup reserve", kotwica=True)], None


def _enphase(x: _X):
    siec, tryb = x.e("charge_from_grid", "switch"), x.e("storage_mode", "select")
    opt = _opcja(x.st, tryb, "backup")
    if not (siec and opt):
        return [], _b("Nie widzę ustawień baterii Enphase („Storage mode”, „Charge from grid”). Envoy udostępnia je tylko z baterią IQ i kontem instalatora lub właściciela z prawem zmian.",
                      "I can't see the Enphase battery settings (“Storage mode”, “Charge from grid”). The Envoy offers them only with an IQ Battery and an account that may change settings.")
    return [_r("ladowanie_z_sieci", siec, "off" if x.trzymaj else "on", "tekst", *_SIEC), _r("tryb_baterii", tryb, opt, "tekst", "Tryb baterii", "Storage mode", kotwica=True)], None


def _alpha_wiersze(e, st, kier: str, w: int, cel: int, minut: int):
    sw = e(f"force_{kier}", "switch")
    n = {k: e(f"force_{kier}_{k}", "number") for k in ("power", "cutoff_soc", "duration")}
    if not sw or not all(n.values()):
        return None
    top = _num(_atr(st, n["power"], "max")) or 20
    return sw, n, round(min(w / 1000, top), 1), cel, min(480, 5 * math.ceil((minut + 2) / 5))


_ALPHA_BRAK = _b("Nie widzę „Force Charging / Force Discharging” w integracji AlphaESS Modbus. Włącz te encje w Home Assistant.",
                 "I can't see “Force Charging / Force Discharging” in the AlphaESS Modbus integration. Enable those entities in Home Assistant.")


def _alphaess(x: _X):
    """Wymuszone ładowanie z mocą, celem i czasem. Czas pilnuje sam falownik, więc po awarii HA wraca do zwykłej pracy."""
    got = _alpha_wiersze(x.e, x.st, "charging", x.w, x.cel, x.minut)
    if not got:
        return [], _ALPHA_BRAK
    sw, n, kw, cel, minut = got
    if x.trzymaj:                                            # najmniejsza moc ładowania = bateria stoi, a domu nie zasila
        kw, cel = 0.1, 100
    return [_r("moc", n["power"], kw, "moc", "Moc ładowania (kW)", "Charge power (kW)", start=True, zostaw=True),
            _r("cel_soc", n["cutoff_soc"], cel, "num", *_SOC, start=True, zostaw=True),
            _r("czas", n["duration"], minut, "num", "Czas ładowania (min)", "Charge time (min)", start=True, zostaw=True),
            _r("wymuszone_ladowanie", sw, "on", "tekst", "Wymuszone ładowanie", "Force charging", kotwica=True)], None


_ANKER_BRAK = _b("Włącz w Home Assistant encje „Modbus Control” i „Battery Setpoint” integracji Anker X1 (domyślnie są wyłączone).",
                 "Enable the “Modbus Control” and “Battery Setpoint” entities of the Anker X1 integration in Home Assistant (they're off by default).")
_ANKER_ZAJETY = _b("Sterowanie Ankerem przez Modbus jest już włączone przez coś innego.", "Anker's Modbus control is already switched on by something else.")


def _anker(x: _X):
    """Zadana moc baterii (minus = ładuj). Gdy HA zamilknie, falownik sam wraca do zwykłej pracy."""
    sw, p, czyt = x.e("modbus_control", "switch"), x.e("battery_setpoint", "number"), x.e("battery_setpoint", "sensor")
    if not (sw and p and czyt):
        return [], _ANKER_BRAK
    if x.s(sw).lower() == "on" and not x.moje(sw):
        return [], _ANKER_ZAJETY
    lo = _num(_atr(x.st, p, "min"))
    return [_r("sterowanie", sw, "on", "tekst", "Sterowanie przez Modbus", "Modbus control", kotwica=True),
            _r("moc", p, 0 if x.trzymaj else -int(min(x.w, -lo) if lo else x.w), "moc", "Moc baterii (minus = ładuj)", "Battery power (minus = charge)", czytaj=czyt["id"], zostaw=True)], None


def _ep_tryb(es: list[dict]) -> dict | None:
    return SW.find(es, "operating_mode_select", ("select",)) or SW.find(es, "operating_mode", ("select",))


def _epcube(x: _X):
    """Akcja „force_charge” integracji: sama kończy się po czasie i przywraca poprzedni tryb."""
    e = x.e("operating_mode", "sensor") or _ep_tryb(x.es)
    if not e:
        return [], _b("Nie widzę trybu pracy EP Cube w Home Assistant.", "I can't see the EP Cube operating mode in Home Assistant.")
    if x.trzymaj:
        s = _ep_tryb(x.es)
        opt = _opcja(x.st, s, "backup")
        return ([_r("tryb_baterii", s, opt, "tekst", "Tryb pracy", "Operating mode", kotwica=True)] if opt else []), None
    minut = min(240, x.minut)
    dev = {"device_id": e["urzadzenie"]} if e.get("urzadzenie") else {}
    return [_r("wymuszone_ladowanie", e, f"{x.cel}%", "brak", "Wymuszone ładowanie", "Forced charge", kotwica=True, do=x.now + timedelta(minutes=minut),
               wlacz=("ep_cube", "force_charge", {**dev, "duration_minutes": minut, "target_pct": x.cel}), wylacz=("ep_cube", "force_charge_stop", dev))], None


def _hanchu_sn(e: dict) -> str:
    return str(e.get("uid") or "")[:-len("_inverter_status")] if str(e.get("uid") or "").endswith("_inverter_status") else ""


_HANCHU_BRAK = _b("Ten model Hanchu nie ma w integracji szybkiego ładowania („Fast Charge”), więc eManager tylko go czyta.",
                  "This Hanchu model has no “Fast Charge” in the integration, so eManager only reads it.")


def _hanchu(x: _X):
    """Szybkie ładowanie z czasem trwania: po czasie falownik sam wraca do zwykłej pracy."""
    e = x.e("inverter_status", "sensor")
    if not (e and x.e("fast_charge", "switch") and (sn := _hanchu_sn(e))):
        return [], _HANCHU_BRAK
    if x.trzymaj:
        s = x.e("work_mode", "select")
        opt = _opcja(x.st, s, "backup_energy")
        return ([_r("tryb_baterii", s, opt, "tekst", "Tryb pracy", "Work mode", kotwica=True)] if opt and _jest(x.st, s) else []), None
    return [_r("szybkie_ladowanie", e, "fast_charging", "tekst", "Szybkie ładowanie", "Fast charge", kotwica=True, do=x.now + timedelta(minutes=x.minut + 2),
               wlacz=("hanchuess", "fast_charge", {"sn": sn, "act": 2, "duration": (x.minut + 2) * 60}), wylacz=("hanchuess", "fast_charge", {"sn": sn, "act": -2, "duration": 0}))], None


NA_ZADANIE = {"fronius": _fronius, "fronius_modbus": _fronius_modbus, "tesla_cloud": _tesla, "enphase": _enphase, "alphaess_modbus": _alphaess,
              "anker_x1": _anker, "ep_cube": _epcube, "hanchu": _hanchu}
OKNEM = ("luxpower", "growatt_modbus", "victron_gx")


def _zapis(r: dict, bylo, ustaw, etap: str, call: tuple) -> dict:
    w = SW._w(r["rola"], r["e"], bylo, ustaw, *r["co"], call, r["jak"]) | {"etap": etap}
    if etap == "wroc" and r.get("wylacz") and r["jak"] != "brak":      # koniec poznajemy po tym, że falownik nie pokazuje już ładowania
        w |= {"jak": "nie", "sprawdz": r["ustaw"]}
    if r.get("czytaj"):
        w["czytaj"] = r["czytaj"]
    if r.get("kotwica"):
        w["kotwica"] = True
    if r.get("trzyma") and etap == "laduj":
        w["trzyma"] = True
    if etap == "laduj" and r.get("do"):
        w["do"] = r["do"].strftime("%Y-%m-%dT%H:%M:%S")
    return w


def na_zadanie(brand: str):
    """Profil „na żądanie” tej marki: (es, states, want, now, soc, cfg, store) → (zapisy, problem)."""
    def fn(es, states, want, now, soc, cfg, store=None):
        ws = store.writes_copy() if store is not None else []
        lad, bad = NA_ZADANIE[brand](_X(es, states, want, now, soc, cfg, ws))
        trz = [{**r, "trzyma": True} for r in NA_ZADANIE[brand](_X(es, states, want, now, soc, cfg, ws, True))[0]]
        if not lad and not trz:
            return [], bad
        ids = lambda rows: {r["e"]["id"] for r in rows}      # noqa: E731
        stan = next(((r, m) for r in lad + trz if r.get("kotwica") and _nadal(m := moje(ws, r["e"]["id"], now), states, r["e"]["id"], now)), None)
        nasze = stan is not None and not stan[1]["trzyma"]
        if not want or not want["od"] <= now < want["do"]:
            return _oddaj(lad + [r for r in trz if r["e"]["id"] not in ids(lad)], ws, states, now), bad
        rows = lad if SW._active(want, now, soc, nasze) else trz
        if stan and (inne := _oddaj([r for r in lad + trz if r["e"]["id"] not in ids(rows)], ws, states, now)):
            return inne, bad                                 # najpierw kończymy poprzednie polecenie, nowe dopiero w następnej minucie
        out = []
        for r in rows:
            m = stan and stan[1]
            if m and m["trzyma"] == bool(r.get("trzyma")) and (r.get("start") or r.get("kotwica") and r.get("do")):
                continue                                     # wpisane przed włączeniem – w trakcie nie zmieniamy
            cur = (states.get(r.get("czytaj") or r["e"]["id"]) or {}).get("state")
            if r["jak"] == "brak" or not SW.matches(cur, r["ustaw"], r["jak"]):
                out.append(_zapis(r, cur, r["ustaw"], "laduj", r.get("wlacz") or _call(r["e"]["id"], r["ustaw"])))
        return out, bad
    return fn


def _oddaj(rows: list[dict], ws: list[dict], states: dict, now: datetime) -> list[dict]:
    """Koniec ładowania: poprzednie wartości, od wyłącznika począwszy, tylko tam, gdzie nadal jest nasze ustawienie."""
    out = []
    for r in sorted(reversed(rows), key=lambda r: not r.get("kotwica")):
        if r.get("zostaw"):
            continue
        eid = r["e"]["id"]
        m = moje(ws, eid, now)
        if not _nadal(m, states, eid, now, r.get("czytaj")):
            continue
        cur = (states.get(eid) or {}).get("state")
        if r.get("wylacz"):
            out.append(_zapis(r, cur, "koniec", "wroc", r["wylacz"]))
            continue
        back = r.get("wroc", m["bylo"])
        if back is not None and str(back).lower() not in ("unknown", "unavailable", "none") and not SW.matches(cur, back, r["jak"]):
            out.append(_zapis(r, cur, back, "wroc", _call(eid, back)))
    return out


def nieudane_oddanie(store, now: datetime) -> bool:
    """Czy przed chwilą falownik nie przyjął oddania ustawień (następna próba dopiero po ODDAJ_MIN)."""
    for w in reversed(store.writes_copy()[-20:]):
        if any(r.get("etap") == "wroc" for r in w.get("zmiany") or []) and w.get("wynik") in ("blad", "niepotwierdzone"):
            t = _czas(w.get("czas"))
            return t is not None and timedelta(0) <= now - t < timedelta(minutes=ODDAJ_MIN)
    return False


def oddaj(client, store, cfg, devices: list[dict], states: dict, now: datetime) -> dict | None:
    """Sterowanie wyłączone albo dodatek się zatrzymuje w trakcie ładowania „na żądanie”: oddaj ustawienia falownika."""
    from . import pilnuj as PI
    from .ev import _entry
    brand = getattr(cfg, "inverter_brand", None)
    if brand not in NA_ZADANIE or not trwa(store, states, now) or nieudane_oddanie(store, now):
        return None
    es = SW.inverter_entities(brand, devices, states, SW.registry(client))
    if not es:
        return None
    rows = na_zadanie(brand)(es, states, None, now, None, cfg, store)[0]
    recs = []
    for w in rows:
        rec = {k: w[k] for k in SW.SLAD if k in w}
        try:
            client.inverter_call(*w["call"], confirmed=True)
            rec["stan"] = "wyslane"
        except Exception as ex:  # noqa: BLE001
            rec.update(stan="blad", blad=str(ex)[:200])
        recs.append(rec)
    if not recs:
        return None
    e = _entry("auto", recs, now, dev="falownik")
    e |= {"sterownik": brand, "wynik": "blad" if any(r["stan"] == "blad" for r in recs) else "ok",
          "opis": {lg: {"pl": "Koniec ładowania z sieci", "en": "Grid charging ended"}[lg] + ": " + "; ".join(f"{r['co'][lg]}: {r.get('bylo')} → {r['ustaw']}" for r in recs) for lg in ("pl", "en")}}
    PI.written(store, recs, now)
    store.add_write(e)
    return {"stan": "zapis", "zmiany": len(recs)}


# ---------------------------------------------------------------------------------------------------------------
# Sprzedaż z baterii (sprzedaz.py): → (ustawienia, problem, przycisk)
# ---------------------------------------------------------------------------------------------------------------
def _stale(x: dict, e: dict, v):
    """Wartość wpisana na początku sprzedaży zostaje, dopóki plan jej nie wydłuży (bez przepisywania co minutę)."""
    old = x["trwa"].get(e["id"])
    return old if old is not None and not x["dalej"] else v


def _minut(x: dict) -> int:
    return max(1, math.ceil((x["do"] - x["now"]).total_seconds() / 60))


def _podloga(x: dict, e: dict | None, pl: str, en: str) -> list[dict]:
    """Najniższy poziom baterii w samym falowniku: gdyby HA przestał działać w trakcie sprzedaży, bateria i tak się na nim zatrzyma."""
    from . import sprzedaz as SP
    if not _jest(x["states"], e):
        return []
    swoj = _num(x["bylo"].get(e["id"], _stan(x["states"], e))) or 0
    return [SP._s("dol", e, int(max(x["cel"], swoj)), "num", pl, en)]


_DOL = ("Najniższy poziom baterii", "Lowest battery level")


def _sprzedaz_okno(x: dict, starts, ends, wl: list, soc: str | None, brak: dict):
    from . import sprzedaz as SP
    es, st = x["es"], x["states"]
    A = next((e for k in starts if (e := SW.find(es, k, ("time",)))), None)
    B = next((e for k in ends if (e := SW.find(es, k, ("time",)))), None)
    W = [(next((e for k in keys if (e := SW.find(es, k, ("select", "switch")))), None), v, pl, en) for keys, v, pl, en in wl]
    if not (A and B and all(w[0] for w in W)):
        return [], brak, None
    a, b = SP._m(x["od"]), SP._m(x["do"])
    b = 1439 if b <= a else b                                # te falowniki liczą godziny w obrębie doby
    out = [SP._s("start", A, SW._hms(a), "czas", *SP.START_TXT), SP._s("koniec", B, SW._hms(b), "czas", *SP.END_TXT)]
    if soc:
        out += _podloga(x, SW.find(es, soc, ("number",)), "Sprzedaj do (SOC)", "Export down to (SOC)")
    p = SW.find(es, "forced_discharge_power", ("number",))
    if p and (_num(_stan(st, p)) == 0 or p["id"] in x["trwa"]):          # moc 0 = godziny by nic nie dały
        out.append(SP._s("moc", p, _stale(x, p, _num(_atr(st, p, "max")) or 100), "num", "Moc sprzedaży", "Export power"))
    return out + [SP._s(f"wlacz{i or ''}", e, v, "tekst", pl, en) for i, (e, v, pl, en) in enumerate(W)], None, None


def sell_lux(x):
    return _sprzedaz_okno(x, ("forced_discharge_start_time", "forced_discharge_start_time_1"), ("forced_discharge_end_time", "forced_discharge_end_time_1"),
                          [(("forced_discharge", "forced_dischg_en"), "on", "Wymuszone rozładowanie", "Forced discharge")], "forced_discharge_soc_limit",
                          _b("Nie widzę godzin wymuszonego rozładowania („Forced discharge”). Włącz te encje w Home Assistant.",
                             "I can't see the “Forced discharge” times. Enable those entities in Home Assistant."))


def sell_growatt(x):
    brak = _b("Nie widzę okresów „Grid First” tego Growatta (start, koniec, włącznik). Włącz te encje w Home Assistant; w części modeli integracja ich nie ma.",
              "I can't see this Growatt's “Grid First” periods (start, end, enable). Enable those entities in Home Assistant; on some models the integration doesn't have them.")
    if SW.find(x["es"], "grid_first_time_period_7_start", ("time",)):
        return _sprzedaz_okno(x, ("grid_first_time_period_7_start",), ("grid_first_time_period_7_end",),
                              [(("grid_first_time_period_7_enable",), "Enabled", "Okres „Grid First”", "“Grid First” period")], "discharge_stopped_soc", brak)
    n = next((i for i in range(9, 2, -1) if SW.find(x["es"], f"mod_tou_{i}_start", ("time",))), 9)     # ostatni okres – ładowanie używa pierwszych dwóch
    return _sprzedaz_okno(x, (f"mod_tou_{n}_start",), (f"mod_tou_{n}_end",),
                          [((f"mod_tou_{n}_priority",), "Grid Priority", f"Okres {n} – pierwszeństwo", f"Period {n} – priority"),
                           ((f"mod_tou_{n}_enable",), "Enabled", f"Okres {n}", f"Period {n}")], "grid_first_discharge_stopped_soc", brak)


def sell_victron(x):
    from . import sprzedaz as SP
    sp, dol = SW.find(x["es"], "system_ac_power_set_point", ("number",)), SW.find(x["es"], "system_ess_min_soc_limit", ("number",))
    if not (sp and dol):
        return [], _b("Nie widzę „Grid setpoint” i „Minimum SOC” z ESS. Sprzedaż działa przez integrację „Victron GX” (albo „Victron MQTT”) i tylko z włączonym ESS.",
                      "I can't see the ESS “Grid setpoint” and “Minimum SOC”. Selling works through the “Victron GX” integration (or “Victron MQTT”) and only with ESS enabled."), None
    lo = _num(_atr(x["states"], sp, "min"))
    w = int(min(SP._power(x["cfg"]), -lo) if lo and lo < 0 else SP._power(x["cfg"]))
    return _podloga(x, dol, *_DOL) + [SP._s("moc", sp, _stale(x, sp, -w), "num", "Moc na przyłączu (minus = oddawanie)", "Grid setpoint (minus = export)")], None, None


def sell_fronius(x):
    from . import sprzedaz as SP
    f = lambda k, d: SW.find(x["es"], k, (d,))      # noqa: E731
    lim, wl, rez = f("battery_charge_power_limit", "number"), f("battery_charge_power_limit_enabled", "switch"), f("battery_minimum_reserve", "number")
    if not (lim and wl):
        return [], _b("Nie widzę limitów baterii Froniusa. Włącz w falowniku „Inverter control via Modbus” (Communication → Modbus) i odśwież integrację Fronius.",
                      "I can't see the Fronius battery limits. Enable “Inverter control via Modbus” on the inverter (Communication → Modbus) and reload the Fronius integration."), None
    d = _num(_stan(x["states"], f("battery_discharge_power_limit", "number")))
    proc = 100
    if _stan(x["states"], f("battery_discharge_power_limit_enabled", "switch")).lower() == "on" and d is not None:
        if d <= 0:
            return [], _b("W Froniusie jest włączony limit rozładowania 0% lub mniej, więc bateria nie może oddawać prądu.",
                          "The Fronius discharge limit is on at 0% or less, so the battery can't give out power."), None
        proc = min(100, int(d))
    return _podloga(x, rez, *_DOL) + [SP._s("limit", lim, _stale(x, lim, -proc), "num", "Limit ładowania (poniżej 0 = oddawaj)", "Charge limit (below 0 = discharge)"),
                                      SP._s("wlacz", wl, "on", "tekst", "Limit ładowania włączony", "Charge limit on")], None, None


def sell_fronius_modbus(x):
    from . import sprzedaz as SP
    e = lambda k, *d: SW.find(x["es"], k, d)      # noqa: E731
    got, bad = _fronius_tryb({"e": e, "st": x["states"]}, ("discharge_to_grid",), "grid_discharge_power", SP._power(x["cfg"]))
    if bad:
        return [], bad, None
    sel, opt, auto, p, w, gotowe = got
    out = _podloga(x, e("soc_minimum", "number"), *_DOL) + [SP._s("tryb", sel, opt, "tekst", "Tryb baterii", "Battery mode", wroc=auto)]
    if gotowe:                                               # moc jest dostępna dopiero w tym trybie – dopisujemy ją minutę później
        out.append(SP._s("moc", p, _stale(x, p, w), "moc", "Moc sprzedaży", "Export power", zostaw=True, luzny=True))
    return out, None, None


def sell_alphaess(x):
    from . import sprzedaz as SP
    got = _alpha_wiersze(lambda k, *d: SW.find(x["es"], k, d), x["states"], "discharging", SP._power(x["cfg"]), x["cel"], _minut(x))
    if not got:
        return [], _ALPHA_BRAK, None
    sw, n, kw, cel, minut = got
    if _stan(x["states"], SW.find(x["es"], "force_charging", ("switch",))).lower() == "on":
        return [], _b("W AlphaESS trwa wymuszone ładowanie, więc bateria nie może teraz sprzedawać.", "AlphaESS is force charging, so the battery can't sell right now."), None
    return [SP._s("moc", n["power"], _stale(x, n["power"], kw), "moc", "Moc sprzedaży (kW)", "Export power (kW)", zostaw=True),
            SP._s("dol", n["cutoff_soc"], cel, "num", "Sprzedaj do (SOC)", "Export down to (SOC)", zostaw=True),
            SP._s("czas", n["duration"], _stale(x, n["duration"], minut), "num", "Czas sprzedaży (min)", "Export time (min)", zostaw=True, luzny=True),
            SP._s("wlacz", sw, "on", "tekst", "Wymuszone rozładowanie", "Force discharging")], None, None


def sell_anker(x):
    from . import sprzedaz as SP
    f = lambda k, d: SW.find(x["es"], k, (d,))      # noqa: E731
    sw, p, czyt = f("modbus_control", "switch"), f("battery_setpoint", "number"), f("battery_setpoint", "sensor")
    if not (sw and p and czyt):
        return [], _ANKER_BRAK, None
    if _stan(x["states"], sw).lower() == "on" and sw["id"] not in x["trwa"]:
        return [], _ANKER_ZAJETY, None
    top = _num(_atr(x["states"], p, "max"))
    w = int(min(SP._power(x["cfg"]), top) if top else SP._power(x["cfg"]))
    return [SP._s("sterowanie", sw, "on", "tekst", "Sterowanie przez Modbus", "Modbus control", wroc="off"),
            SP._s("moc", p, _stale(x, p, w), "moc", "Moc baterii", "Battery power", czytaj=czyt["id"], zostaw=True)], None, None


def sell_epcube(x):
    from . import sprzedaz as SP
    e = SW.find(x["es"], "operating_mode", ("sensor",)) or _ep_tryb(x["es"])
    if not e:
        return [], _b("Nie widzę trybu pracy EP Cube w Home Assistant.", "I can't see the EP Cube operating mode in Home Assistant."), None
    dev = {"device_id": e["urzadzenie"]} if e.get("urzadzenie") else {}
    return [SP._s("epcube", e, "force_export", "tekst", "Wymuszona sprzedaż", "Forced export", luzny=True,
                  start=["ep_cube", "force_export", {**dev, "duration_minutes": min(240, _minut(x)), "reserve_pct": x["cel"]}], stop=["ep_cube", "force_export_stop", dev])], None, None


def sell_hanchu(x):
    from . import sprzedaz as SP
    e = SW.find(x["es"], "inverter_status", ("sensor",))
    if not (e and SW.find(x["es"], "fast_discharge", ("switch",)) and (sn := _hanchu_sn(e))):
        return [], _HANCHU_BRAK, None
    return [SP._s("hanchu", e, "fast_discharging", "tekst", "Szybkie rozładowanie", "Fast discharge", wroc="idle",
                  start=["hanchuess", "fast_charge", {"sn": sn, "act": 3, "duration": (_minut(x) + 2) * 60}], stop=["hanchuess", "fast_charge", {"sn": sn, "act": -3, "duration": 0}])], None, None


def _nie(pl: str, en: str):
    return lambda x: ([], _b(pl, en), None)


SPRZEDAZ = {
    "luxpower": sell_lux, "growatt_modbus": sell_growatt, "victron_gx": sell_victron, "fronius": sell_fronius, "fronius_modbus": sell_fronius_modbus,
    "alphaess_modbus": sell_alphaess, "anker_x1": sell_anker, "ep_cube": sell_epcube, "hanchu": sell_hanchu,
    "tesla_cloud": _nie("Powerwall nie ma polecenia „oddawaj do sieci”. O sprzedaży decyduje sama Tesla według taryfy wpisanej w jej aplikacji.",
                        "The Powerwall has no “export now” command. Tesla itself decides when to sell, from the tariff set in its app."),
    "enphase": _nie("Enphase nie udostępnia w Home Assistant polecenia oddawania prądu z baterii do sieci.", "Enphase doesn't offer a command to export from the battery in Home Assistant."),
}
