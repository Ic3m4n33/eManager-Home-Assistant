"""Sterowanie falownikiem GivEnergy przez GivTCP (tryb Sterowanie / Próba) – krok strażnika co minutę.

GivTCP działa inaczej niż Solis: zamiast godzin/minut startu i prądu ładowania ma **slot czasowy** (time/select
„HH:MM:SS”) i **docelowy SOC** (number) – falownik ładuje z sieci w oknie, aż dojdzie do docelowego SOC, potem
sam przestaje. Dlatego mamy osobny sterownik (nie adapter Solisa).

eManager wykonuje tę samą decyzję, co dla Solisa – tyle że zapisuje ją po GivTCP:
  • jest w planie nocne ładowanie z sieci → ustaw okno = spójny blok ładowania z planu, docelowy SOC = szczyt
    tego bloku, włącz ładowanie z sieci;
  • nie ma ładowania z sieci → wyłącz ładowanie z sieci (autokonsumpcja).
Zapisujemy TYLKO to, co się różni (każdy zapis zużywa pamięć falownika), z dziennym limitem zapisów, potwierdzone,
ze śladem w dzienniku zmian. Monitor – nic; Próba – tylko wpis do dziennika; Sterowanie – zapis.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .ev import _entry

ON_SELECT = ("Timed Charge", "Timed", "Charge", "Timed Export")   # tryby select „ładuj z sieci”
OFF_SELECT = ("Eco", "Eco (Paused)", "Off", "Normal")             # tryby select „autokonsumpcja”
AHEAD_H = 18          # jak daleko w przód szukamy najbliższego nocnego ładowania
MARGIN_PCT = 1        # docelowy SOC podnosimy o tyle, by falownik na pewno dobił do planu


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


def plan_charge(plan: list[dict], now: datetime) -> tuple[str, str, int] | None:
    """Z planu: najbliższy spójny blok ładowania z sieci w ciągu ~18 h → (start „HH:MM:SS”, koniec, docelowy SOC %).
    None = plan nie ładuje z sieci (autokonsumpcja)."""
    horizon = now + timedelta(hours=AHEAD_H)
    block = []
    for p in plan:
        try:
            t = datetime.fromisoformat(p["t"])
        except (KeyError, ValueError):
            continue
        if t > horizon:
            break
        if p.get("stan") == "charge" and p.get("import", 0) > 1e-6:   # ładowanie Z SIECI (nie samo słońce)
            block.append((t, p))
        elif block:
            break                                                      # koniec pierwszego bloku
    if not block:
        return None
    start = block[0][0]
    end = block[-1][0] + timedelta(minutes=30)
    target = min(100, int(round(max(p["bateria"] for _, p in block))) + MARGIN_PCT)
    return _hhmm(start), _hhmm(end), target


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
    e = d.get("encje") or {}
    want = plan_charge(snap.get("plan") or [], now)
    writes = desired_writes(e, states, want)
    if not writes:
        return {"stan": "laduj" if want else "autokonsumpcja", "zmiany": 0}

    from . import apply as AP
    from .drivers import write_cap
    day = now.strftime("%Y-%m-%d")
    limit = write_cap(getattr(cfg, "inverter_brand", None))   # cichy bezpiecznik (GivEnergy nie zużywa EEPROM → luźny)
    used = AP.writes_today(store, day)
    dry = mode == "proba"

    if dry:                                                   # Próba: wpis do dziennika, bez zapisu
        sig = "givtcp|" + ";".join(f"{w['encja']}={w['ustaw']}" for w in writes)
        if not any(x.get("sig") == sig and str(x.get("czas", ""))[:10] == day for x in store.trial_copy()):
            store.add_trial({"czas": now.strftime("%Y-%m-%dT%H:%M"), "dry": True, "sig": sig,
                             "stan": "limit" if used + len(writes) > limit else "zapis",
                             "zmiany": [{"co": w["co"], "encja": w["encja"], "teraz": w["bylo"], "powinno": w["ustaw"]} for w in writes],
                             "ile": len(writes), "uzyte": used, "limit": limit})
        return {"stan": "proba", "zmiany": len(writes)}

    if used + len(writes) > limit:                            # limit dzienny – nie zapisujemy, powiadom
        if notice:
            notice("auto_limit:" + day,
                   f"Limit zapisów na dziś ({limit}) – eManager NIE zmienił ustawień GivEnergy. Ustaw je sam albo naciśnij „Zastosuj”.",
                   f"Daily write limit ({limit}) reached – eManager did NOT change the GivEnergy settings. Set them yourself or press Apply.")
        return {"stan": "limit", "zmiany": len(writes)}

    recs = []
    for w in writes:
        rec = {"rola": w["rola"], "co": w["co"], "encja": w["encja"], "bylo": w["bylo"], "ustaw": w["ustaw"]}
        try:
            client.set_givtcp(w["encja"], w["ustaw"], confirmed=True)
            rec["stan"] = "wyslane"
        except Exception as ex:  # noqa: BLE001
            rec.update(stan="blad", blad=str(ex)[:200])
        recs.append(rec)
    entry = _entry("auto", recs, now, dev="givtcp")
    entry["opis"] = {lg: "; ".join(f"{r['co'][lg]}: {r.get('bylo')} → {r['ustaw']}" for r in recs) for lg in ("pl", "en")}
    if any(r["stan"] == "blad" for r in recs):
        entry["wynik"] = "blad"
    store.add_write(entry)
    if notice:
        notice("auto:" + entry["id"],
               ("eManager ustawił GivEnergy: ładowanie z sieci do " + str(want[2]) + "% w oknie " + want[0][:5] + "–" + want[1][:5] + ".")
               if want else "eManager wyłączył ładowanie GivEnergy z sieci – dom na autokonsumpcji.",
               ("eManager set GivEnergy: grid charge to " + str(want[2]) + "% in the " + want[0][:5] + "–" + want[1][:5] + " window.")
               if want else "eManager turned GivEnergy grid charging off – the house runs on self-use.")
    return {"stan": "laduj" if want else "autokonsumpcja", "zmiany": len(writes)}
