"""Sterowanie falownikiem GivEnergy przez GivTCP (tryb Sterowanie / Próba) – krok strażnika co minutę.

GivTCP działa inaczej niż Solis: zamiast godzin/minut startu i prądu ładowania ma **slot czasowy** (time/select
„HH:MM:SS”) i **docelowy SOC** (number) – falownik ładuje z sieci w oknie, aż dojdzie do docelowego SOC, potem
sam przestaje. Dlatego mamy osobny sterownik (nie adapter Solisa).

eManager wykonuje tę samą decyzję, co dla Solisa – tyle że zapisuje ją po GivTCP:
  • jest w planie nocne ładowanie z sieci → ustaw okno = spójny blok ładowania z planu, docelowy SOC = szczyt
    tego bloku, włącz ładowanie z sieci;
  • nie ma ładowania z sieci → wyłącz ładowanie z sieci (autokonsumpcja).
Zapisujemy TYLKO to, co się różni (każdy zapis zużywa pamięć falownika), z zasadami z zapisy.py, z odczytem kontrolnym
(dwa niepotwierdzone zapisy jednego dnia → przerwa do jutra) i śladem w dzienniku zmian. Monitor – nic; Próba – tylko wpis do dziennika; Sterowanie – zapis.
"""
from __future__ import annotations

from datetime import datetime

from .ev import _entry
from .zapisy import keep_start, settle, unread

ON_SELECT = ("Timed Charge", "Timed", "Charge", "Timed Export")   # tryby select „ładuj z sieci”
OFF_SELECT = ("Eco", "Eco (Paused)", "Off", "Normal")             # tryby select „autokonsumpcja”
PENDING_MIN = 10      # GivTCP odświeża encje co kilka minut – tyle czekamy na potwierdzenie
HOW = {"gt_ladowanie_start": "czas", "gt_ladowanie_koniec": "czas", "gt_docelowy_soc": "num"}   # jak porównać odczyt


def inverter_device(cfg, devices: list[dict]) -> dict | None:
    """Falownik sterowany przez GivTCP, z kompletem encji okna + docelowego SOC + włącznika."""
    from .drivers import controller
    if controller(getattr(cfg, "inverter_brand", None)) != "givtcp":
        return None
    for d in devices:
        if d.get("kategoria") != "falownik":
            continue
        e = d.get("encje") or {}
        if e.get("gt_ladowanie_start") and e.get("gt_docelowy_soc") and e.get("gt_wlacz_ladowanie"):
            return d
    return None


def _hhmm(t) -> str:
    return f"{t.hour:02d}:{t.minute:02d}:00"


def _norm_time(v) -> str:
    """„08:00”, „08:00:00”, „8:0” → „08:00:00” (do porównań)."""
    if v is None:
        return ""
    parts = str(v).strip().split(":")
    try:
        h, m = int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
    except (ValueError, IndexError):
        return str(v)
    return f"{h:02d}:{m:02d}:00"


def covered(e: dict, states: dict):
    """→ funkcja(minuta doby): czy GivEnergy przy obecnych ustawieniach ładuje wtedy z sieci."""
    from .sterowniki import _mins

    def val(role):
        return (states.get(e.get(role) or "") or {}).get("state")
    a, b = _mins(val("gt_ladowanie_start")), _mins(val("gt_ladowanie_koniec"))
    on = str(val("gt_wlacz_ladowanie")).lower() in ("on", *(x.lower() for x in ON_SELECT))
    if not on or a is None or b is None or a == b:
        return lambda m: False
    return lambda m: a <= m < b if a < b else (m >= a or m < b)


def _pick(options: list[str], wanted: tuple[str, ...]) -> str | None:
    low = {str(o).lower(): o for o in (options or [])}
    for w in wanted:
        if w.lower() in low:
            return low[w.lower()]
    return None


def desired_writes(e: dict, states: dict, want: tuple | None) -> list[dict]:
    """Co trzeba zmienić w GivTCP (tylko różnice). want=None → wyłącz ładowanie z sieci."""
    out: list[dict] = []

    def st(role):
        return states.get(e.get(role) or "") or {}

    def val(role):
        return (st(role).get("state"))

    enable_e = e.get("gt_wlacz_ladowanie")
    if want is None:
        # tylko wyłącz ładowanie z sieci – okna i SOC nie ruszamy (bez skutku, a to zbędny zapis)
        _enable(out, enable_e, st("gt_wlacz_ladowanie"), on=False)
        return out
    start, end, target = want
    if _norm_time(val("gt_ladowanie_start")) != _norm_time(start):
        out.append({"rola": "gt_ladowanie_start", "encja": e["gt_ladowanie_start"], "bylo": val("gt_ladowanie_start"), "ustaw": start,
                    "co": {"pl": "Start okna ładowania", "en": "Charge window start"}})
    if e.get("gt_ladowanie_koniec") and _norm_time(val("gt_ladowanie_koniec")) != _norm_time(end):
        out.append({"rola": "gt_ladowanie_koniec", "encja": e["gt_ladowanie_koniec"], "bylo": val("gt_ladowanie_koniec"), "ustaw": end,
                    "co": {"pl": "Koniec okna ładowania", "en": "Charge window end"}})
    cur_soc = val("gt_docelowy_soc")
    try:
        same_soc = cur_soc is not None and abs(float(cur_soc) - target) < 0.5
    except (TypeError, ValueError):
        same_soc = False
    if not same_soc:
        out.append({"rola": "gt_docelowy_soc", "encja": e["gt_docelowy_soc"], "bylo": cur_soc, "ustaw": target,
                    "co": {"pl": "Docelowy SOC ładowania", "en": "Charge target SOC"}})
    _enable(out, enable_e, st("gt_wlacz_ladowanie"), on=True)
    return out


def _enable(out: list[dict], entity: str | None, state: dict, on: bool) -> None:
    """Włącz/wyłącz ładowanie z sieci – switch (on/off) albo tryb select (Timed Charge / Eco)."""
    if not entity:
        return
    cur = state.get("state")
    if entity.startswith("switch."):
        want = "on" if on else "off"
        if str(cur).lower() != want:
            out.append({"rola": "gt_wlacz_ladowanie", "encja": entity, "bylo": cur, "ustaw": want,
                        "co": {"pl": "Ładowanie z sieci", "en": "Grid charge"}})
    else:  # select trybu
        opts = (state.get("attributes") or {}).get("options") or []
        want = _pick(opts, ON_SELECT if on else OFF_SELECT)
        if want and str(cur) != str(want):
            out.append({"rola": "gt_wlacz_ladowanie", "encja": entity, "bylo": cur, "ustaw": want,
                        "co": {"pl": "Tryb falownika", "en": "Inverter mode"}})


def step(client, store, cfg, devices: list[dict], states: dict, snap: dict | None, now: datetime, notice=None) -> dict | None:
    """Jeden krok (co minutę) sterowania GivEnergy. Zwraca podsumowanie albo None (nie sterujemy)."""
    c = store.control_copy()
    mode, on = c.get("tryb"), (c.get("urzadzenia") or {}).get("falownik")
    d = inverter_device(cfg, devices)
    if mode not in ("sterowanie", "proba") or not on or not d or not snap:
        return None
    from . import pamiec as PA
    if snap.get("za_planem") and PA.pauza(c, now):            # po pętli: czekamy na plan ze zwykłymi godzinami
        return {"stan": "petla", "zmiany": 0}
    e = d.get("encje") or {}
    from . import sterowniki as SW
    dry = mode == "proba"
    if not dry and SW._confirm(client, store, states, now, "givtcp", PENDING_MIN):
        return {"stan": "czeka", "zmiany": 0}                 # poprzedni zapis jeszcze w sprawdzaniu
    cov = covered(e, states)                                  # ta sama decyzja co dla innych marek (sterowniki.charge_block)
    block = keep_start(SW.charge_block(snap.get("plan") or [], now), now, cov)
    if SW.pilnuje(store, devices):                            # auto w tanich godzinach: bateria stoi do ich końca
        block = keep_start(SW.z_trzymaniem(block, snap.get("plan") or [], now, getattr(cfg, "battery_min_pct", 0) or 0), now, cov)
    want = (_hhmm(block["od"]), _hhmm(block["do"]), block["cel"]) if block else None
    from . import pilnuj as PI
    need = desired_writes(e, states, want)
    if unread(need, states):
        return {"stan": "brak_odczytu", "zmiany": 0}
    writes, at_once = PI.filter_writes(store, need, now, snap)      # zmienione poza eManager: czekamy na odpowiedź albo wracamy od razu
    if need and not writes:
        return {"stan": "czeka", "zmiany": 0}
    if not at_once:
        writes = settle(store, writes, block, snap, now, cov, "givtcp", dry)
    if not writes:
        return {"stan": "laduj" if want else "autokonsumpcja", "zmiany": 0}

    from . import apply as AP
    day = now.strftime("%Y-%m-%d")
    used = AP.writes_today(store, day)

    if dry:                                                   # Próba: wpis do dziennika, bez zapisu
        sig = "givtcp|" + ";".join(f"{w['encja']}={w['ustaw']}" for w in writes)
        if not any(x.get("sig") == sig and str(x.get("czas", ""))[:10] == day for x in store.trial_copy()):
            store.add_trial({"czas": now.strftime("%Y-%m-%dT%H:%M"), "dry": True, "sig": sig, "stan": "zapis",
                             "zmiany": [{"co": w["co"], "encja": w["encja"], "teraz": w["bylo"], "powinno": w["ustaw"]} for w in writes],
                             "ile": len(writes), "uzyte": used, "limit": None})
        return {"stan": "proba", "zmiany": len(writes)}

    fails = [w for w in store.writes_copy() if w.get("sterownik") == "givtcp" and str(w.get("czas", ""))[:10] == day
             and w.get("wynik") in ("blad", "niepotwierdzone")]
    if len(fails) >= SW.FAILS_PAUSE:
        if notice:
            notice("auto_pauza:" + day,
                   "Sterowanie GivEnergy wstrzymane do jutra: falownik dwa razy nie przyjął zmiany. Sprawdź GivTCP i ustawienia falownika.",
                   "GivEnergy control paused until tomorrow: the inverter twice didn't take a change. Check GivTCP and the inverter's settings.")
        return {"stan": "pauza", "zmiany": 0}

    # bez limitu liczby zapisów (18 gru) – zamiast niego wykrywanie pętli (ta sama nastawa tam i z powrotem)
    loop = AP.loop_detected(store, now, snap)
    if loop:
        AP.petla(store, now, loop, notice, snap)
        return {"stan": "petla", "zmiany": 0}

    recs = []
    for w in writes:
        rec = {"rola": w["rola"], "co": w["co"], "encja": w["encja"], "bylo": w["bylo"], "ustaw": w["ustaw"],
               "jak": HOW.get(w["rola"], "tekst"), "sprawdz": w["ustaw"]}
        try:
            client.set_givtcp(w["encja"], w["ustaw"], confirmed=True)
            rec["stan"] = "wyslane"
        except Exception as ex:  # noqa: BLE001
            rec.update(stan="blad", blad=str(ex)[:200])
        recs.append(rec)
    entry = _entry("auto", recs, now, dev="givtcp")
    entry["sterownik"] = "givtcp"
    entry["opis"] = {lg: "; ".join(f"{r['co'][lg]}: {r.get('bylo')} → {r['ustaw']}" for r in recs) for lg in ("pl", "en")}
    if any(r["stan"] == "blad" for r in recs):
        entry["wynik"] = "blad"
    else:
        PI.written(store, recs, now)
    store.add_write(entry)
    if notice and entry["wynik"] != "blad":                   # dwie odmowy ogłosi „wstrzymane do jutra”
        notice("auto:" + entry["id"],
               ("eManager ustawił GivEnergy: ładowanie z sieci do " + str(want[2]) + "% w oknie " + want[0][:5] + "–" + want[1][:5] + ".")
               if want else "eManager wyłączył ładowanie GivEnergy z sieci – dom na autokonsumpcji.",
               ("eManager set GivEnergy: grid charge to " + str(want[2]) + "% in the " + want[0][:5] + "–" + want[1][:5] + " window.")
               if want else "eManager turned GivEnergy grid charging off – the house runs on self-use.")
    return {"stan": "laduj" if want else "autokonsumpcja", "zmiany": len(writes)}
