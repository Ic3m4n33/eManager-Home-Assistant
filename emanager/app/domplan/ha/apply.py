"""Przycisk „Zastosuj”: zapis zmian do falownika – WYŁĄCZNIE po naciśnięciu i potwierdzeniu przez użytkownika.

Zasady (każda sprawdzana tu, po stronie serwera – nie ufamy przeglądarce):
- zapisujemy dokładnie to, co karta pokazała przy ostatnim przeliczeniu (podpis = czas przeliczenia),
- tylko dozwolone ustawienia: okno TOU (godziny i minuty), prąd ładowania TOU, maks. prąd rozładowania,
  i tylko w bezpiecznych granicach (godzina 0–23, minuta 0–59, prąd 0…max encji, najwyżej 100 A),
- PRZED każdym zapisem świeży odczyt: wartość już taka sama → bez zapisu (każdy zapis zużywa pamięć falownika),
- PO zapisie odczyt kontrolny (falownik po RS485 potrzebuje chwili); wynik trafia do śladu.

Ślad każdej zmiany: dziennik „Zmiany w falowniku” w eManager (zapisy.json), wpis w dzienniku Home Assistant
(Logbook – widoczny także w historii zmienionej encji) i czujnik sensor.emanager_ostatnia_zmiana_falownika.
"""
from __future__ import annotations

import threading
import time as _time
import uuid
from datetime import datetime, timedelta

from .data import _num

# rola → (min, max, etykieta PL, etykieta EN)
LIMITS = {
    "ladowanie_start_godzina": (0, 23, "Start ładowania – godzina", "Charge start – hour"),
    "ladowanie_start_minuta": (0, 59, "Start ładowania – minuta", "Charge start – minute"),
    "ladowanie_stop_godzina": (0, 23, "Koniec ładowania – godzina", "Charge end – hour"),
    "ladowanie_stop_minuta": (0, 59, "Koniec ładowania – minuta", "Charge end – minute"),
    "prad_ladowania_tou": (0, 100, "Prąd ładowania TOU", "TOU charge current"),
    "max_prad_rozladowania": (0, 100, "Maks. prąd rozładowania", "Max discharge current"),
    "prad_rozladowania_tou": (0, 100, "Prąd rozładowania TOU", "TOU discharge current"),
}
AMP_ROLES = ("prad_ladowania_tou", "max_prad_rozladowania", "prad_rozladowania_tou")    # karta „Prąd baterii” (Urządzenia)
SENSOR = "sensor.emanager_ostatnia_zmiana_falownika"
TIME_ROLES = ("ladowanie_start_godzina", "ladowanie_start_minuta", "ladowanie_stop_godzina", "ladowanie_stop_minuta")
SOLAX_COMMIT = "update_charge_discharge_times"   # SolaX Modbus (Solis): godziny trzyma lokalnie, do falownika wysyła ten przycisk


def _solax_prepare(reg: dict, plan: list[dict]) -> str | None:
    """Solis przez SolaX Modbus: godziny TOU to wartości LOKALNE integracji (bez zapisu do falownika). Do falownika
    trafiają dopiero po naciśnięciu przycisku „Update Charge/Discharge Times” tego samego urządzenia. Odczyt kontrolny
    robimy z czujnika o tym samym kluczu (czyta rejestr falownika), a nie z pola number (pokazuje wartość lokalną).
    → encja przycisku albo None (to nie SolaX Modbus / brak godzin do zapisania). Szukamy po rejestrze HA, nie po nazwach."""
    button = None
    for w in plan:
        r = (reg or {}).get(w["encja"]) or {}
        if r.get("platforma") != "solax_modbus":
            continue
        uid, dev = r.get("uid") or "", r.get("urzadzenie") or ""
        w["sprawdz"] = next((e for e, x in reg.items() if e.startswith("sensor.") and x.get("platforma") == "solax_modbus"
                             and uid and x.get("uid") == uid), None)
        if w["rola"] in TIME_ROLES and button is None:
            button = next((e for e, x in reg.items() if e.startswith("button.") and x.get("platforma") == "solax_modbus"
                           and x.get("urzadzenie") == dev and (x.get("uid") or "").endswith(SOLAX_COMMIT)), None) or ""
    return button
VERIFY_S = 90           # ile czekamy na potwierdzenie z falownika
VERIFY_EVERY_S = 3


class ApplyError(Exception):
    def __init__(self, pl: str, en: str, code: int = 400):
        super().__init__(en)
        self.msg, self.code = {"pl": pl, "en": en}, code


def pending(snap: dict | None) -> list[dict]:
    """Zmiany pokazane na karcie: najpierw „teraz”, a gdy ich brak – „zmień przed …”."""
    snap = snap or {}
    return list(snap.get("zmiany") or []) or list((snap.get("zmiany_przed") or {}).get("zmiany") or [])


def _window(txt) -> tuple[int, int, int, int]:
    """„01:00–08:00” → (1, 0, 8, 0)."""
    a, b = str(txt).replace("-", "–").split("–")
    (h1, m1), (h2, m2) = (int(x) for x in a.strip().split(":")), (int(x) for x in b.strip().split(":"))
    return h1, m1, h2, m2


def targets(changes: list[dict], inv: dict) -> list[dict]:
    """Zmiany z karty → pojedyncze zapisy [{rola, encja, ustaw}]. Niedozwolona zmiana → ApplyError (nic nie zapisujemy)."""
    out = []
    for c in changes:
        k, want = c.get("klucz"), c.get("powinno")
        if k == "chg.window":
            try:
                vals = _window(want)
            except (ValueError, TypeError):
                raise ApplyError(f"Nieczytelne okno ładowania: {want}", f"Unreadable charge window: {want}")
            roles = ("ladowanie_start_godzina", "ladowanie_start_minuta", "ladowanie_stop_godzina", "ladowanie_stop_minuta")
            out += [{"rola": r, "ustaw": float(v)} for r, v in zip(roles, vals)]
        elif k in ("chg.tou_current", "chg.tou_zero"):
            out.append({"rola": "prad_ladowania_tou", "ustaw": _num(want)})
        elif k in ("chg.hold", "chg.discharge_restore"):
            out.append({"rola": "max_prad_rozladowania", "ustaw": _num(want)})
        elif k == "reczne" and c.get("rola") in AMP_ROLES:
            out.append({"rola": c["rola"], "ustaw": _num(want)})
        else:
            raise ApplyError("Tej zmiany eManager nie zapisuje (np. eksport baterii) – ustaw ją ręcznie.",
                             "eManager doesn't write this change (e.g. battery export) – set it by hand.")
    for w in out:
        lo, hi, _, _ = LIMITS[w["rola"]]
        w["encja"] = inv.get(w["rola"])
        if not w["encja"]:
            raise ApplyError(f"Brak encji: {LIMITS[w['rola']][2]} – przypisz ją w Urządzeniach.",
                             f"No entity for: {LIMITS[w['rola']][3]} – map it in Devices.")
        if w["ustaw"] is None or not lo <= w["ustaw"] <= hi:
            raise ApplyError(f"Wartość poza zakresem: {LIMITS[w['rola']][2]} = {w['ustaw']}",
                             f"Value out of range: {LIMITS[w['rola']][3]} = {w['ustaw']}")
    return out


def _same(a, b, tol: float = 0.01) -> bool:
    return a is not None and b is not None and abs(a - b) < tol


def _fmt(v) -> str:
    return "?" if v is None else f"{v:.0f}" if float(v).is_integer() else f"{v:g}"


def apply(client, store, inv: dict, snap: dict | None, seen: str | None, now: datetime | None = None,
          verify: bool = True, source: str = "przycisk", changes: list | None = None, on_done=None) -> dict:
    """Zapisz zmiany z karty. seen = czas przeliczenia, które użytkownik widział (inny → odmowa: plan się zmienił).
    source „auto” = tryb Sterowanie (wybrane zmiany podaje auto()); on_done(wpis) – po odczycie kontrolnym."""
    if source in ("przycisk", "reczne") and not store.control.get("przycisk", True):
        raise ApplyError("Przycisk „Zastosuj” jest wyłączony w Ustawieniach → Tryb.",
                         "The Apply button is switched off in Settings → Mode.", 403)
    if source != "reczne" and (not snap or snap.get("czas") != seen):
        raise ApplyError("Plan właśnie się przeliczył – sprawdź kartę jeszcze raz i naciśnij ponownie.",
                         "The plan has just been recalculated – check the card again and press once more.", 409)
    changes = pending(snap) if changes is None else changes
    if not changes:
        raise ApplyError("Nic do zmiany – ustawienia są zgodne z planem.", "Nothing to change – the settings match the plan.", 409)
    plan = targets(changes, inv)
    try:
        from .sterowniki import registry as _registry
        commit = _solax_prepare(_registry(client), plan)
    except Exception:  # noqa: BLE001 – bez rejestru: zwykły zapis (jak dotąd)
        commit = None
    now = now or datetime.now()
    entry = {"id": uuid.uuid4().hex[:12], "czas": now.strftime("%Y-%m-%dT%H:%M:%S"), "zrodlo": "przycisk" if source == "reczne" else source,
             "plan_czas": seen, "zmiany": [], "wynik": "ok"}
    if source == "reczne":                              # wartość wybrał użytkownik – do niej wracamy po 0 A (adapter.user_amps)
        entry["reczne"] = True
    for w in plan:
        lo, hi, pl, en = LIMITS[w["rola"]]
        rec = {"rola": w["rola"], "co": {"pl": pl, "en": en}, "encja": w["encja"], "ustaw": w["ustaw"]}
        if w.get("sprawdz"):
            rec["sprawdz"] = w["sprawdz"]                # odczyt kontrolny z rejestru falownika (SolaX Modbus)
        try:
            st = client.state(w["encja"])           # świeży odczyt – nie z pamięci podręcznej
        except Exception as e:  # noqa: BLE001
            rec.update(bylo=None, stan="blad", blad=str(e)[:200])
            entry["zmiany"].append(rec)
            continue
        cur = _num((st or {}).get("state"))
        rec["bylo"] = cur
        a = (st or {}).get("attributes") or {}
        emax = _num(a.get("max"))
        if emax is not None and w["ustaw"] > emax:      # granica samej encji (np. 62 A)
            rec.update(stan="blad", blad=f"max {emax:g}")
        elif cur is None:                               # falownik nie podaje obecnej wartości (brak łączności) – nie zapisujemy w ciemno
            rec.update(stan="blad", blad="brak odczytu z falownika / no reading from the inverter")
        elif _same(cur, w["ustaw"]):
            rec["stan"] = "juz"                          # już tak ustawione – bez zapisu
        else:
            try:
                client.set_number(w["encja"], w["ustaw"], confirmed=True)
                rec["stan"] = "wyslane"
            except Exception as e:  # noqa: BLE001
                rec.update(stan="blad", blad=str(e)[:200])
        entry["zmiany"].append(rec)
    sent = [r for r in entry["zmiany"] if r["stan"] == "wyslane"]
    if commit is not None and any(r["rola"] in TIME_ROLES for r in sent):
        # SolaX Modbus: wyślij godziny do falownika przyciskiem integracji (tylko gdy któraś godzina się zmieniła)
        try:
            if not commit:
                raise RuntimeError("no Update Charge/Discharge Times button on this inverter")
            client.inverter_call("button", "press", {"entity_id": commit}, confirmed=True)
            entry["przycisk"] = commit
        except Exception as e:  # noqa: BLE001
            for r in sent:
                if r["rola"] in TIME_ROLES:
                    r.update(stan="blad", blad=("brak przycisku wysyłającego godziny / " if not commit else "") + str(e)[:160])
        sent = [r for r in entry["zmiany"] if r["stan"] == "wyslane"]
    if any(r["stan"] == "blad" for r in entry["zmiany"]):
        entry["wynik"] = "blad"
    elif not sent:
        entry["wynik"] = "juz"
    entry["opis"] = {lg: _summary(changes, lg) for lg in ("pl", "en")}
    store.add_write(entry)
    _trace(client, store, entry)
    if sent and verify:
        threading.Thread(target=verify_writes, args=(client, store, entry["id"]), kwargs={"on_done": on_done},
                         daemon=True).start()
    else:
        if not sent:
            store.wake.set()
        if on_done is not None and (entry["wynik"] == "blad" or not verify):
            on_done(entry)
    return entry


def amp_fields(inv: dict, states: dict) -> list[dict]:
    """Karta „Prąd baterii”: prądy, które da się ustawić w tym falowniku, z jego własnym zakresem i krokiem."""
    out = []
    for role in AMP_ROLES:
        eid = inv.get(role)
        if not eid or eid.split(".", 1)[0] not in ("number", "input_number"):
            continue
        st = states.get(eid) or {}
        a, cur = st.get("attributes") or {}, _num(st.get("state"))
        lo, hi, pl, en = LIMITS[role]
        if cur is None or a.get("unit_of_measurement") not in (None, "", "A"):
            continue
        out.append({"rola": role, "encja": eid, "co": {"pl": pl, "en": en}, "teraz": cur, "min": max(lo, _num(a.get("min")) or 0),
                    "max": min(hi, _num(a.get("max")) or hi), "krok": _num(a.get("step")) or 0.5,
                    "jedn": "A", "pewny": _num(a.get("max")) is not None, "wolne": True})
    return out


def set_amps(client, store, inv: dict, states: dict, want: dict, now: datetime, verify: bool = True) -> dict:
    """Prądy wpisane przez użytkownika ({rola: A}) – po potwierdzeniu, w zakresie falownika, z odczytem kontrolnym."""
    have, ch = {f["rola"]: f for f in amp_fields(inv, states)}, []
    for role, v in (want or {}).items():
        f, x = have.get(role), _num(v)
        if f is None:
            raise ApplyError("Tego prądu nie da się ustawić w tym falowniku.", "This current can't be set on this inverter.")
        if x is None or not f["min"] <= x <= f["max"]:
            raise ApplyError(f"{f['co']['pl']}: podaj od {_fmt(f['min'])} do {_fmt(f['max'])} A.",
                             f"{f['co']['en']}: enter {_fmt(f['min'])} to {_fmt(f['max'])} A.")
        x = round(round(x / f["krok"]) * f["krok"], 2)
        if not _same(x, f["teraz"]):
            ch.append({"klucz": "reczne", "rola": role, "co": f["co"], "teraz": f["teraz"], "powinno": min(x, f["max"])})
    if not ch:
        raise ApplyError("Nic do zmiany – takie wartości są już w falowniku.", "Nothing to change – the inverter already has these values.", 409)
    return apply(client, store, inv, None, None, now=now, verify=verify, source="reczne", changes=ch)


def _summary(changes: list[dict], lg: str) -> str:
    return "; ".join(f"{(c.get('co') or {}).get(lg, c.get('klucz'))}: {_v(c.get('teraz'))} → {_v(c.get('powinno'))}" for c in changes)


def _v(x):
    return _fmt(x) if isinstance(x, (int, float)) else ("?" if x is None else str(x))


def verify_writes(client, store, wid: str, timeout: float = VERIFY_S, every: float = VERIFY_EVERY_S, on_done=None, first: float = 0.0) -> dict | None:
    """Odczyt kontrolny: czy falownik przyjął wartości. Potem przeliczenie planu (nowe ustawienia).
    first – tyle sekund czekamy przed pierwszym odczytem (chmura: wcześniej widać tylko to, co sami wysłaliśmy)."""
    _time.sleep(first)
    end = _time.monotonic() + timeout
    while True:
        entry = next((w for w in store.writes_copy() if w.get("id") == wid), None)
        if entry is None:
            return None
        todo = [r for r in entry["zmiany"] if r["stan"] == "wyslane"]
        ok = set()
        for r in todo:
            try:
                if _same(_num((client.state(r.get("sprawdz") or r["encja"]) or {}).get("state")), r["ustaw"], r.get("tol") or 0.01):
                    ok.add(r["encja"] + r["rola"])
            except Exception:  # noqa: BLE001
                pass
        last = _time.monotonic() >= end

        def upd(w, ok=ok, last=last):
            for r in w["zmiany"]:
                if r["stan"] == "wyslane" and r["encja"] + r["rola"] in ok:
                    r["stan"] = "potwierdzone"
                elif r["stan"] == "wyslane" and last:
                    r["stan"] = "niepotwierdzone"
            if any(r["stan"] == "niepotwierdzone" for r in w["zmiany"]) and w["wynik"] == "ok":
                w["wynik"] = "niepotwierdzone"
        entry = store.update_write(wid, upd)
        if not any(r["stan"] == "wyslane" for r in entry["zmiany"]):
            _trace(client, store, entry, logbook=False)
            store.wake.set()                           # nowe ustawienia falownika → przelicz plan
            if on_done is not None:
                try:
                    on_done(entry)
                except Exception:  # noqa: BLE001 – powiadomienie nie może zatrzymać pętli
                    pass
            return entry
        _time.sleep(every)


def _trace(client, store, entry: dict, logbook: bool = True) -> None:
    """Ślad w Home Assistant: wpis w dzienniku (Logbook) przy zmienionej encji + czujnik z ostatnią zmianą.
    Błąd tutaj nie cofa zapisu – ślad w eManager (zapisy.json) jest już zapisany."""
    sent = [r for r in entry["zmiany"] if r["stan"] in ("wyslane", "potwierdzone", "niepotwierdzone")]
    if logbook:
        how = "automatic – Control" if entry.get("zrodlo") == "auto" else "Apply"
        for r in sent:
            try:
                client.logbook(f"eManager ({how}): {r['co']['en']} {_fmt(r['bylo'])} → {_fmt(r['ustaw'])}", r["encja"])
            except Exception:  # noqa: BLE001
                pass
    today = entry["czas"][:10]
    n_today = sum(1 for w in store.writes_copy() if str(w.get("czas", ""))[:10] == today
                  for r in w["zmiany"] if r["stan"] in ("wyslane", "potwierdzone", "niepotwierdzone"))
    if not sent:
        return
    try:
        client.publish(SENSOR, entry["czas"].replace("T", " ")[:16], {
                "friendly_name": "eManager – ostatnia zmiana w falowniku", "icon": "mdi:file-document-edit-outline",
                "zmiany": entry["opis"]["pl"], "changes": entry["opis"]["en"], "wynik": entry["wynik"],
                "zapisy_dzis": n_today,
                "szczegoly": [{"encja": r["encja"], "bylo": r["bylo"], "ustawiono": r["ustaw"], "stan": r["stan"]} for r in entry["zmiany"]]})
    except Exception:  # noqa: BLE001
        pass
    try:                                               # angielska encja (0.37) – takie same pola u każdego
        from .live import fname
        lang = getattr(store, "lang", None) or "en"
        client.publish("sensor.emanager_last_inverter_change", entry["czas"].replace("T", " ")[:16], {
            "friendly_name": fname("last_inverter_change", lang), "icon": "mdi:file-document-edit-outline",
            "changes": entry["opis"]["en"], "result": entry["wynik"], "writes_today": n_today,
            "details": [{"entity": r["encja"], "was": r["bylo"], "set": r["ustaw"], "status": r["stan"]} for r in entry["zmiany"]]})
        publish_writes(client, store, datetime.fromisoformat(entry["czas"]), lang)
    except Exception:  # noqa: BLE001
        pass


def publish_writes(client, store, now: datetime, lang: str = "en") -> None:
    """Liczniki zapisów do falownika (bez ładowarki i grzałki): dziś i od początku – do wykresów i statystyk w HA."""
    from .live import fname
    try:
        st = store.writes_stats(now.strftime("%Y-%m-%d"))
        client.publish("sensor.emanager_inverter_writes_today", st["today"], {
            "friendly_name": fname("inverter_writes_today", lang), "icon": "mdi:counter", "state_class": "total_increasing",
            "unit_of_measurement": "writes", "avg_7_days": st["avg_7_days"], "avg_30_days": st["avg_30_days"],
            "outside_emanager_today": st["outside_today"]})
        client.publish("sensor.emanager_inverter_writes_total", st["total"], {
            "friendly_name": fname("inverter_writes_total", lang), "icon": "mdi:counter", "state_class": "total_increasing",
            "unit_of_measurement": "writes", "counting_since": st["since"], "outside_emanager_total": st["outside_total"]})
    except Exception:  # noqa: BLE001 – licznik nigdy nie psuje przebiegu
        pass


# ---- zmiany zrobione POZA eManager (aplikacja falownika, HA, automatyzacja) – też w śladzie ----------------------
WATCH = (("okno", "Okno ładowania", "Charge window"), ("prad_tou", "Prąd ładowania TOU", "TOU charge current"),
         ("max_rozl", "Maks. prąd rozładowania", "Max discharge current"))


def external_changes(prev: dict | None, cur: dict | None, writes: list[dict], now: datetime, seen=()) -> dict | None:
    """Porównaj ustawienia falownika z poprzednim przeliczeniem. Zmiana, której nie wyjaśnia niedawny zapis
    eManager (≤ 15 min, ta sama wartość docelowa) → wpis „zmienione poza eManager”."""
    if not prev or not cur:
        return None
    seen = seen or ()                                   # te ustawienia sprawdza co minutę pilnuj.tick() – bez drugiego wpisu
    recent = [w for w in writes if w.get("zrodlo") in ("przycisk", "auto")
              and (now - datetime.fromisoformat(w["czas"])).total_seconds() <= 900]
    mine = {r["rola"]: r["ustaw"] for w in recent for r in w["zmiany"]}
    out = []
    for key, pl, en in WATCH:
        a, b = prev.get(key), cur.get(key)
        if a is None or b is None or a == b or key in seen:
            continue
        if key == "okno" and b and all(r in mine for r in LIMITS if r.startswith("ladowanie_")):
            try:
                h1, m1, h2, m2 = _window(b)
                if (mine["ladowanie_start_godzina"], mine["ladowanie_start_minuta"],
                        mine["ladowanie_stop_godzina"], mine["ladowanie_stop_minuta"]) == (h1, m1, h2, m2):
                    continue
            except (ValueError, TypeError):
                pass
        role = {"prad_tou": "prad_ladowania_tou", "max_rozl": "max_prad_rozladowania"}.get(key)
        if role and role in mine and _same(_num(b), mine[role]):
            continue
        out.append({"rola": key, "co": {"pl": pl, "en": en}, "encja": None, "bylo": a, "ustaw": b, "stan": "zewnetrzna"})
    if not out:
        return None
    return {"id": uuid.uuid4().hex[:12], "czas": now.strftime("%Y-%m-%dT%H:%M:%S"), "zrodlo": "zewnetrzna",
            "zmiany": out, "wynik": "zewnetrzna",
            "opis": {lg: "; ".join(f"{r['co'][lg]}: {_v(r['bylo'])} → {_v(r['ustaw'])}" for r in out) for lg in ("pl", "en")}}


# ---- tryb Sterowanie: zmiany automatyczne ------------------------------------------------------------------
# Wybór użytkownika: automatycznie TYLKO okno ładowania i TYLKO powrót do taniego okna z taryfy (np. 01:00–08:00).
# Wszystko inne (prąd TOU, trzymanie baterii, okno poza tanim oknem) zostaje radą z przyciskiem „Zastosuj”.
AUTO_LIMIT_DEFAULT = 4           # tylko trzymanie baterii przy aucie (ev.py): najwyżej tyle wartości dziennie
AUTO_FAILS_PAUSE = 2             # po tylu nieudanych próbach dziś – automatyka wstrzymana do jutra


OTHER_DEVICES = ("ev", "eddi", "pompa", "sprzedaz", "falownik2")    # ładowarka, grzałka, pompa i sprzedaż z baterii mają własne zasady (sprzedaz.py)


def writes_today(store, day: str, rola: str | None = None) -> int:
    """Wartości naprawdę zapisane dziś do falownika przez eManager (przycisk i automat) – do limitu. rola: tylko ta jedna wartość."""
    return sum(1 for w in store.writes_copy() if str(w.get("czas", ""))[:10] == day and w.get("zrodlo") in ("przycisk", "auto")
               and w.get("urzadzenie") not in OTHER_DEVICES
               for r in w["zmiany"] if r.get("stan") in ("wyslane", "potwierdzone", "niepotwierdzone") and rola in (None, r.get("rola")))


TOU_ROLE = "prad_ladowania_tou"


def is_early_end(x: dict, cheap: str) -> bool:
    """Zmiana „Wcześniej z baterii”: okno z tym samym początkiem co tanie okno, ale z WCZEŚNIEJSZYM końcem
    (w środku taniego okna). Tylko taką zmianę okna – poza powrotem do taniego okna – Sterowanie robi samo."""
    if x.get("klucz") != "chg.window":
        return False
    try:
        a1, b1, a2, b2 = _window(cheap)
        c1, d1, c2, d2 = _window(x.get("powinno"))
    except (ValueError, TypeError):
        return False
    s, e = a1 * 60 + b1, a2 * 60 + b2
    ne = c2 * 60 + d2
    if (c1, d1) != (a1, b1) or ne == e or ne == s:
        return False
    rel = lambda m: (m - s) % 1440                    # noqa: E731 – minuty od początku taniego okna (przez północ)
    return 0 < rel(ne) < rel(e)


def _in_cheap(now: datetime, cheap: str) -> bool:
    try:
        h1, m1, h2, m2 = _window(cheap)
    except (ValueError, TypeError):
        return False
    a, b, t = h1 * 60 + m1, h2 * 60 + m2, now.hour * 60 + now.minute
    return (a <= t < b) if a < b else (t >= a or t < b) if a != b else False


def _night(t: datetime) -> str:
    """Noc ładowania liczona od 12:00 do 12:00 – jeden klucz na jedną noc."""
    return (t - timedelta(hours=12)).strftime("%Y-%m-%d")


def early_ends_tonight(store, inv: dict, now: datetime, cheap: str, dry: bool = False, manual: bool = True) -> int:
    """Ile razy tej nocy Sterowanie (dry=True: Próba) SKRÓCIŁO okno ładowania – zapis końca okna innego niż koniec
    taniego okna. Powrót do taniego okna się nie liczy."""
    try:
        _, _, eh, em = _window(cheap)
    except (ValueError, TypeError):
        return 0
    cheap_val = {"ladowanie_stop_godzina": eh, "ladowanie_stop_minuta": em}
    role_of = {inv.get(r): r for r in cheap_val if inv.get(r)}
    night, n = _night(now), 0
    if dry:
        src = [(x.get("czas"), [(role_of.get(r.get("encja")), r.get("powinno")) for r in x.get("zmiany") or []])
               for x in store.trial_copy() if x.get("dry") and x.get("stan") == "zapis"]
    else:
        # zapisy eManager (automat, przycisk) ORAZ ręczne zmiany zauważone jako „zmienione poza eManager”
        # (rola „okno”, wartość „01:00–04:00”) – ręcznego skrócenia też nie cofamy w trakcie tej samej nocy
        src = [(w.get("czas"), [(r.get("rola"), r.get("ustaw")) for r in w.get("zmiany") or []
                                if r.get("stan") in ("wyslane", "potwierdzone", "niepotwierdzone", "zewnetrzna")])
               for w in store.writes_copy()
               if w.get("zrodlo") in (("auto", "przycisk", "zewnetrzna") if manual else ("auto",))]
    for czas, recs in src:
        s = str(czas or "")
        try:
            when = datetime.strptime(s[:16], "%Y-%m-%dT%H:%M")
        except ValueError:
            continue
        if _night(when) != night:
            continue
        if any((r in cheap_val and _num(v) != cheap_val[r])
               or (r == "okno" and is_early_end({"klucz": "chg.window", "powinno": v}, cheap)) for r, v in recs):
            n += 1
    return n


FLAP_GAP_MIN = 60        # ta sama nastawa najwcześniej godzinę po poprzedniej zmianie eManagera (bez przełączania w kółko)
FLAP_MIN_P = 10.0        # zmiana tylko, gdy plan oszczędza co najmniej tyle pensów (nie przy drobnych różnicach)
STABLE_MAX_MIN = 260     # „dwa przebiegi z rzędu”: poprzedni przebieg najdawniej tyle minut temu (odstęp do 240 min)
STABLE_MIN_MIN = 4       # przebiegi bliżej siebie (np. zaraz po zapisie) liczymy jako jeden
SOON_MIN = 60            # powrót do taniego okna tuż przed jego początkiem nie czeka na drugi przebieg
WINDOW_ROLES = ("ladowanie_start_godzina", "ladowanie_start_minuta", "ladowanie_stop_godzina", "ladowanie_stop_minuta")


def _when(s) -> datetime | None:
    s = str(s or "")
    for fmt, n in (("%Y-%m-%dT%H:%M:%S", 19), ("%Y-%m-%dT%H:%M", 16)):
        try:
            return datetime.strptime(s[:n], fmt)
        except ValueError:
            continue
    return None


def last_auto_write(store, inv: dict, roles, dry: bool = False) -> datetime | None:
    """Kiedy eManager (Sterowanie; dry=True: Próba) ostatnio zmienił którąś z tych nastaw."""
    encs = {inv.get(r) for r in roles if inv.get(r)}
    if dry:
        times = [_when(x.get("czas")) for x in store.trial_copy() if x.get("dry") and x.get("stan") == "zapis"
                 and any(r.get("encja") in encs for r in x.get("zmiany") or [])]
    else:
        times = [_when(w.get("czas")) for w in store.writes_copy() if w.get("zrodlo") == "auto"
                 and any(r.get("rola") in roles and r.get("stan") in ("wyslane", "potwierdzone", "niepotwierdzone")
                         for r in w.get("zmiany") or [])]
    times = [x for x in times if x]
    return max(times) if times else None


def zysk(snap: dict | None) -> float | None:
    """Ile da zmiana tego, co stoi w falowniku teraz. Pokazywana oszczędność liczy się od zwykłych ustawień domu, więc po naszej
    przerwie (0 A) bywa zerem, a powrót do ładowania i tak jest konieczny."""
    s = snap or {}
    return s["zysk_zmiany_p"] if s.get("zysk_zmiany_p") is not None else s.get("oszczednosc_p")


def _soon(cheap: str | None, now: datetime) -> bool:
    """Tanie okno zaczyna się w ciągu SOON_MIN minut."""
    try:
        h, m, _, _ = _window(cheap)
    except (ValueError, TypeError):
        return False
    return 0 < (h * 60 + m - now.hour * 60 - now.minute) % 1440 <= SOON_MIN


def anti_flap(store, inv: dict, out: list[dict], snap: dict | None, now: datetime, dry: bool = False,
              cheap: str | None = None, force: dict | None = None) -> list[dict]:
    """Ochrona przed przełączaniem w kółko (zamiast sztywnych limitów zapisów, 18 gru):
    • powrót z 0 A do ładowania – zawsze od razu (bateria musi móc się naładować),
    • pozostałe zmiany tylko, gdy: plan oszczędza ≥ FLAP_MIN_P, poprzedni przebieg chciał tego samego,
      a tej samej nastawy eManager nie zmieniał w ostatniej godzinie,
    • force (pilnuj.due): zmiana zrobiona poza eManager, na którą minął czas odpowiedzi – od razu; gdy użytkownik sam
      wybrał „Wróć do planu”, także przy małej oszczędności."""
    key = "_chce_dry" if dry else "_chce"
    # powrót do ładowania – bez czekania, ale tylko ten jeden zapis; okno zmieniane przy okazji ma zwykłe zasady
    now_ = [w for w in out if w["rola"] == TOU_ROLE and (_num(w.get("bylo")) or 0) <= 0 and (_num(w["ustaw"]) or 0) > 0]
    if force:
        from .pilnuj import KEY_OF
        g = zysk(snap)
        for w in out:
            k = KEY_OF.get(w["rola"])
            if w not in now_ and k in force and (force[k] or k == "max_rozl" or g is None or g >= FLAP_MIN_P):
                now_.append(w)
    rest = [w for w in out if w not in now_]
    prev = getattr(store, key, None)
    if not rest:
        setattr(store, key, None)
        return now_
    sig = ";".join(sorted(f"{w['rola']}={w['ustaw']}" for w in rest))
    if prev is None or prev[0] != sig or not timedelta(0) <= now - prev[1] <= timedelta(minutes=STABLE_MAX_MIN):
        setattr(store, key, (sig, now))
        twice = False
    else:
        twice = now - prev[1] >= timedelta(minutes=STABLE_MIN_MIN)
    gain = zysk(snap)
    if gain is not None and gain < FLAP_MIN_P:
        return now_
    back = False                                                # powrót całego okna do taniego okna, które zaraz się zacznie
    if _soon(cheap, now) and all(w["rola"] in WINDOW_ROLES for w in rest):
        want = dict(zip(WINDOW_ROLES, map(float, _window(cheap))))
        back = all(_same(_num(w["ustaw"]), want[w["rola"]]) for w in rest)
    if not (twice or back):
        return now_                                             # jeszcze raz w następnym przebiegu – czy plan dalej tego chce
    keep = []
    for group in ((TOU_ROLE,), WINDOW_ROLES, ("max_prad_rozladowania",)):
        ws = [w for w in rest if w["rola"] in group]
        last = last_auto_write(store, inv, group, dry) if ws else None
        if ws and not (last and timedelta(0) <= now - last < timedelta(minutes=FLAP_GAP_MIN)):
            keep += ws
    return now_ + keep


LOOP_H = 6               # okno obserwacji pętli (godziny)
LOOP_REVERSALS = 3       # tyle cofnięć tej samej nastawy (A→B→A→B→A) w LOOP_H = pętla
LOOP_CHANGES = 15        # tyle osobnych zmian ustawień w LOOP_H też jest pętlą, choćby każda była inna (najwięcej w symulacjach: 7)
PAUZA_H = 24             # po pętli przy przestawianiu za planem: tyle godzin stoją zwykłe tanie godziny


def loop_detected(store, now: datetime, snap: dict | None = None) -> dict | None:
    """Wykrywanie pętli (zamiast limitów liczby zapisów, 18 gru). Pętla to nie „dużo zmian”, tylko ta sama
    nastawa przestawiana TAM I Z POWROTEM: zapis, który przywraca wartość sprzed poprzedniego zapisu (A→B→A).
    ≥ LOOP_REVERSALS takich cofnięć jednej nastawy w ostatnich LOOP_H godzinach → {rola, zapisy}, inaczej None.
    Zmiany w jedną stronę (np. kolejne skrócenia okna, ładowanie → przerwa) pętlą nie są. Dotyczy falownika
    (każdego: model Solis i GivEnergy); ładowarka samochodu i grzałka mają własne zasady.
    Przy przestawianiu za planem (snap „za_planem”) nie ma dziennego limitu, więc pętlą jest też samo LOOP_CHANGES zmian.
    Liczą się tylko zapisy po ostatnim włączeniu Sterowania – inaczej włączone ponownie po pętli zaraz by zgasło."""
    since, seq, writes = now - timedelta(hours=LOOP_H), {}, store.writes_copy()
    mark = store.control_copy().get("od_zapisu")
    marks = {mark, (store.control_copy().get("pauza_petli") or {}).get("po")} - {None}      # to, co było przed przerwą, już się nie liczy
    start = max((i + 1 for i, w in enumerate(writes) if w.get("id") in marks), default=0)
    ile = 0
    for w in writes[start:]:
        if w.get("zrodlo") != "auto" or w.get("urzadzenie") in OTHER_DEVICES or w.get("dla_auta"):      # bateria staje na czas ładowania auta i wraca: ma własny limit
            continue
        t = _when(w.get("czas"))
        if not t or not since <= t <= now + timedelta(minutes=1):
            continue
        ile += w.get("wynik") != "blad"
        if w.get("okno"):                                 # okno przestawiane kilka razy na dobę: 0 i 30 minut na zmianę to nie pętla
            if w.get("wynik") != "blad":
                seq.setdefault("okno", []).append((t, w["okno"]))
            continue
        for r in w.get("zmiany") or []:
            if r.get("stan") in ("wyslane", "potwierdzone", "niepotwierdzone"):
                v = r.get("ustaw")
                v = f"{_num(v):g}" if _num(v) is not None else str(v).lower()
                seq.setdefault(r.get("rola") or r.get("encja"), []).append((t, v))
    for role, vals in seq.items():
        v = [x for _, x in sorted(vals, key=lambda p: p[0])]
        back = sum(1 for i in range(2, len(v)) if v[i] == v[i - 2] and v[i] != v[i - 1])
        if back >= LOOP_REVERSALS:
            return {"rola": role, "zapisy": len(v)}
    return {"rola": "wiele", "zapisy": ile} if ile >= LOOP_CHANGES and (snap or {}).get("za_planem") else None


def petla(store, now: datetime, info: dict, notice=None, snap: dict | None = None) -> None:
    """Pętla wykryta → bezpieczne ustawienie i powiadomienie.
    Gdy falownik jest przestawiany za planem (kilka tanich pór), wracają zwykłe tanie godziny i stoją przez PAUZA_H: bateria co noc
    się ładuje, a auto, woda i bezpiecznik są dalej pilnowane. Gdy zwykłych godzin nie ma albo pętla trwa także w przerwie –
    nie pomaga nic, co wpisuje eManager, więc wyłącza się całe Sterowanie (trip)."""
    from .pamiec import pauza
    c, s = store.control_copy(), snap or {}
    if c.get("tryb") != "sterowanie":
        return
    if pauza(c, now) or not (s.get("za_planem") and s.get("zwykle_okno")):
        trip(store, now, info, notice)
        return
    writes, f = store.writes_copy(), "%Y-%m-%dT%H:%M"
    store.set_control({**c, "pauza_petli": {"od": now.strftime(f), "do": (now + timedelta(hours=PAUZA_H)).strftime(f), "po": writes[-1].get("id") if writes else None, **info}})
    store.wake.set()                                      # plan od razu na nowo, już bez przestawiania
    if notice:
        notice("auto_petla:" + now.strftime("%Y-%m-%d"),
               f"Zabezpieczenie przed pętlą: ustawienia falownika zmieniały się za często ({info.get('zapisy')} razy w {LOOP_H} h). "
               f"eManager wpisuje zwykłe tanie godziny i nie przestawia ich przez {PAUZA_H} h. Reszta działa normalnie. Zmiany zobaczysz w zakładce Zmiany.",
               f"Loop protection: the inverter's settings were changing too often ({info.get('zapisy')} times in {LOOP_H} h). "
               f"eManager puts the usual cheap hours back and leaves them alone for {PAUZA_H} h. Everything else works as usual. The Changes tab lists them.")


def trip(store, now: datetime, info: dict, notice=None) -> None:
    """Pętla wykryta → Sterowanie wyłącza się (tryb Doradca), falownik zostaje z ostatnimi ustawieniami,
    powiadomienie na telefon. Włączenie z powrotem – jednym przełącznikiem w Ustawieniach."""
    c = store.control_copy()
    if c.get("tryb") != "sterowanie":
        return
    store.set_control({**c, "tryb": "doradca", "petla": {"czas": now.strftime("%Y-%m-%dT%H:%M"), **info}})
    if notice:
        notice("auto_petla:" + now.strftime("%Y-%m-%d"),
               f"eManager WYŁĄCZYŁ Sterowanie: {'ustawienia zmieniały się za często' if info.get('rola') == 'wiele' else 'ta sama nastawa (' + str(info.get('rola')) + ') była przestawiana tam i z powrotem'} "
               f"({info.get('zapisy')} zapisów w {LOOP_H} h) – to wygląda na pętlę. Falownik zostaje z ostatnimi ustawieniami. "
               "Sprawdź zakładkę Zmiany i włącz Sterowanie ponownie w Ustawieniach.",
               f"eManager SWITCHED Control OFF: {'the settings were changing too often' if info.get('rola') == 'wiele' else 'the same setting (' + str(info.get('rola')) + ') was flipped back and forth'} "
               f"({info.get('zapisy')} writes in {LOOP_H} h) – that looks like a loop. The inverter keeps its last settings. "
               "Check the Changes tab and switch Control back on in Settings.")


def does_alone(x: dict, cheap: str) -> bool:
    """Zmiany, które Sterowanie robi samo: powrót do taniego okna, wcześniejszy koniec okna i prąd TOU (0 A albo pełny prąd)."""
    return (x.get("klucz") == "chg.window" and x.get("powinno") == cheap) or x.get("klucz") in ("chg.tou_zero", "chg.tou_current") \
        or is_early_end(x, cheap)


def guard_plan(store, snap: dict | None, cheap: str, calculated: datetime, now: datetime, flat: bool = False, only=None) -> None:
    """Po przeliczeniu: czego plan chce w ustawieniach zmienionych poza eManager (pilnuj.py)."""
    from . import pilnuj as PI
    snap = snap or {}
    wants, manual = {}, set()
    for x in list(snap.get("zmiany") or []) + list((snap.get("zmiany_przed") or {}).get("zmiany") or []):
        k = PI.CHANGE_KEY.get(x.get("klucz"))
        if k and k not in wants:
            wants[k] = x.get("powinno")
            if flat or not (does_alone(x, cheap) or x.get("klucz") == "chg.discharge_restore"):
                manual.add(k)
    PI.note_plan(store, wants, now, zysk(snap), calculated, only=only, manual=manual)


def decide(client, store, inv: dict, snap: dict | None, cheap: str, now: datetime, dry: bool = False, cap: int | None = None) -> dict | None:
    """WSPÓLNA decyzja Sterowania i Próby (Próba = dokładnie to samo, tylko bez zapisu): czy teraz zapisać
    powrót okna TOU do taniego okna. Świeży odczyt każdej wartości – liczą się tylko te, które się różnią.
    → None (nic do zrobienia) albo {"stan": "zapis" | "limit" | "pauza", "zmiany", "zapisy": [{rola, encja, bylo,
    ustaw}], "ile", "uzyte", "limit"}. dry=True: limit liczony z zapisów, które Próba by dziś zrobiła."""
    c = store.control_copy()
    if not (c.get("urzadzenia") or {}).get("falownik") or not snap:
        return None
    # Sterowanie obejmuje wszystko, bez osobnych przełączników: powrót do taniego okna, wcześniejszy koniec okna
    # i prąd TOU (0 A albo pełny prąd z planu). Kiedy czego użyć, decyduje plan (z podejściem do ryzyka).
    # Ustawienia zmienione poza eManager (pilnuj.py): czekające na odpowiedź i zostawione przez użytkownika – nie ruszamy;
    # po czasie na odpowiedź – wracamy do planu od razu, także gdy termin jest dopiero jutro.
    from . import pilnuj as PI
    stop, force = PI.blocked(store, now), PI.due(store, now)
    cand = pending(snap)
    cand += [x for x in (snap.get("zmiany_przed") or {}).get("zmiany") or [] if x not in cand and PI.CHANGE_KEY.get(x.get("klucz")) in force
             and not any(PI.CHANGE_KEY.get(y.get("klucz")) == PI.CHANGE_KEY.get(x.get("klucz")) for y in cand)]
    ch = [x for x in cand if PI.CHANGE_KEY.get(x.get("klucz")) not in stop
          and (does_alone(x, cheap) or (x.get("klucz") == "chg.discharge_restore" and "max_rozl" in force))]
    # bez limitu „raz na noc” (18 gru); przed przełączaniem w kółko chroni anti_flap()
    if any(x.get("klucz") == "chg.window" and x.get("powinno") == cheap for x in ch) and "okno" not in force and _in_cheap(now, cheap) \
            and early_ends_tonight(store, inv, now, cheap, dry) > early_ends_tonight(store, inv, now, cheap, dry, manual=False):
        # okna skróconego RĘCZNIE nie cofamy w trakcie tej samej nocy – dopiero po końcu taniego okna;
        # własne skrócenie eManager może cofnąć, gdy plan się zmieni
        ch = [x for x in ch if not (x.get("klucz") == "chg.window" and x.get("powinno") == cheap)]
    if not ch:
        setattr(store, "_chce_dry" if dry else "_chce", None)     # przebieg bez zmian przerywa „dwa z rzędu”
        return None
    day = now.strftime("%Y-%m-%d")
    if not dry:
        writes = store.writes_copy()
        if any(r.get("stan") == "wyslane" for w in writes[-5:] for r in w.get("zmiany") or []):
            return None                                   # poprzedni zapis jeszcze w sprawdzaniu
        fails = [w for w in writes if w.get("zrodlo") == "auto" and str(w.get("czas", ""))[:10] == day
                 and w.get("urzadzenie") not in OTHER_DEVICES                # odmowa ładowarki czy grzałki to nie odmowa falownika
                 and w.get("wynik") in ("blad", "niepotwierdzone")]
        if len(fails) >= AUTO_FAILS_PAUSE:
            return {"stan": "pauza", "zmiany": ch, "zapisy": [], "ile": 0, "uzyte": 0, "limit": 0}
    out = []
    for w in targets(ch, inv):                            # które wartości naprawdę trzeba zapisać
        try:
            cur = _num((client.state(w["encja"]) or {}).get("state"))
        except Exception:  # noqa: BLE001
            cur = None
        if cur is None:                                   # brak łączności z falownikiem: poczekaj na odczyt, to nie odmowa
            setattr(store, "_chce_dry" if dry else "_chce", None)
            return None
        if not _same(cur, w["ustaw"]):
            out.append({"rola": w["rola"], "encja": w["encja"], "bylo": cur, "ustaw": w["ustaw"],
                        "co": {"pl": LIMITS[w["rola"]][2], "en": LIMITS[w["rola"]][3]}})
    out = anti_flap(store, inv, out, snap, now, dry, cheap, force)   # bez limitów liczby zapisów (18 gru)
    if not out:
        return None
    # do zapisu idą TYLKO zmiany, które przeszły ochronę (apply() dostaje tę listę, nie wszystkie potrzebne)
    ok = {w["rola"] for w in out}
    ch = [x for x in ch if any(t["rola"] in ok for t in targets([x], inv))]
    used = (sum(x.get("ile", 0) for x in store.trial_copy() if x.get("dry") and x.get("stan") == "zapis"
                and str(x.get("czas", ""))[:10] == day) if dry else writes_today(store, day))
    return {"stan": "zapis", "zmiany": ch, "zapisy": out, "ile": len(out), "uzyte": used, "limit": None}


def dry_run(client, store, inv: dict, snap: dict | None, cheap: str, now: datetime, cap: int | None = None) -> dict | None:
    """Próba: co Sterowanie zrobiłoby TERAZ – wpis do dziennika próby (bez zapisu do falownika). Ta sama sytuacja
    tego samego dnia – jeden wpis (nie co przeliczenie)."""
    if store.control_copy().get("tryb") != "proba":
        return None
    d = decide(client, store, inv, snap, cheap, now, dry=True, cap=cap)
    if not d:
        return None
    day = now.strftime("%Y-%m-%d")
    sig = d["stan"] + "|" + ";".join(f"{w['encja']}={w['ustaw']}" for w in d["zapisy"])
    if any(x.get("dry") and x.get("sig") == sig and str(x.get("czas", ""))[:10] == day for x in store.trial_copy()):
        return None
    entry = {"czas": (snap or {}).get("czas") or now.strftime("%Y-%m-%dT%H:%M"), "dry": True, "sig": sig, "stan": d["stan"],
             "zmiany": [{"co": w["co"], "encja": w["encja"], "teraz": w["bylo"], "powinno": w["ustaw"]} for w in d["zapisy"]],
             "ile": d["ile"], "uzyte": d["uzyte"], "limit": d["limit"], "oszczednosc_p": (snap or {}).get("oszczednosc_p")}
    store.add_trial(entry)
    return entry


def auto(client, store, inv: dict, snap: dict | None, cheap: str, now: datetime, notice=None, cap: int | None = None) -> dict | None:
    """Po każdym przeliczeniu w trybie Sterowanie: jeśli plan potrzebuje powrotu okna TOU do taniego okna –
    zapisz to sam (tylko różniące się wartości), z ochroną przed zbędnymi zapisami, odczytem kontrolnym i powiadomieniem.
    notice(klucz, pl, en) – powiadomienie na telefony. Zwraca wpis zapisu albo None (nic do zrobienia / nie wolno)."""
    if store.control_copy().get("tryb") != "sterowanie":
        return None
    loop = loop_detected(store, now, snap)
    if loop:                                              # pętla → Sterowanie wyłączone, nic nie zapisujemy
        petla(store, now, loop, notice, snap)
        return None
    d = decide(client, store, inv, snap, cheap, now, cap=cap)
    if not d:
        return None
    day, ch = now.strftime("%Y-%m-%d"), d["zmiany"]
    if d["stan"] == "pauza":
        if notice:
            notice("auto_pauza:" + day,
                   "Sterowanie wstrzymane do jutra: falownik dwa razy nie przyjął zmiany okna ładowania. Sprawdź ustawienia i ustaw okno sam.",
                   "Control paused until tomorrow: the inverter twice didn't take the charge-window change. Check it and set the window yourself.")
        return None
    if d["stan"] == "limit":
        if notice:
            notice("auto_limit:" + day,
                   f"Limit zapisów na dziś ({d['limit']}) – eManager NIE zmienił okna ładowania ({ch[0]['teraz']} → {ch[0]['powinno']}). "
                   "Ustaw je sam albo naciśnij „Zastosuj”.",
                   f"Daily write limit ({d['limit']}) reached – eManager did NOT change the charge window ({ch[0]['teraz']} → {ch[0]['powinno']}). "
                   "Set it yourself or press Apply.")
        return None

    def done(e):
        if not notice:
            return
        ok = e.get("wynik") in ("ok", "juz")
        notice(("auto:" if ok else "auto_blad:") + e["id"],                 # niepotwierdzone = problem → zawsze od razu
               f"eManager zmienił: {e['opis']['pl']}" + (" – potwierdzone." if ok else " – falownik NIE potwierdził, sprawdź ustawienia."),
               f"eManager changed: {e['opis']['en']}" + (" – confirmed." if ok else " – the inverter did NOT confirm it; check the settings."))
    e = apply(client, store, inv, snap, snap.get("czas"), now=now, source="auto", changes=ch, on_done=done)
    if e.get("wynik") != "blad":
        from . import pilnuj as PI
        PI.corrected(store, {PI.KEY_OF.get(r["rola"]) for r in e["zmiany"]}, now)
    return e
