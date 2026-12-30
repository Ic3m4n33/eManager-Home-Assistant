"""Ładowarka samochodu (OCPP, np. Zaptec Go 2) w trybie Sterowanie – krok strażnika co minutę.

Wybór użytkownika:
- ładowanie w tanim oknie z taryfy, poza nim pauza (limit prądu 0 A) – chyba że „Ładuj teraz” w aplikacji,
- nie przekraczać głównego bezpiecznika (limit prądu auta = zapas przyłącza, z marginesem),
- bateria domu nie ładuje auta: w tanim oknie i tak nie rozładowuje (okno TOU); przy „Ładuj teraz” poza oknem
  eManager trzyma baterię (maks. prąd rozładowania 0 A) i przywraca poprzednią wartość, gdy auto skończy.

Zapis do ładowarki to limit prądu (number.*_maximum_current integracji OCPP) – pauza = 0 A (profil ładowania),
bez przerywania sesji. Każda zmiana w śladzie „Zmiany”. Próba: to samo, tylko wpis w dzienniku, bez zapisu.
"""
from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta

from .adapter import in_window
from .apply import _num, _same, writes_today, AUTO_LIMIT_DEFAULT
from .flow import solar_surplus_w

V = 230.0
MIN_A = 6                 # poniżej 6 A samochód nie ładuje (norma IEC 61851)
MAX_A = 32
FUSE_MARGIN = 0.9         # zostaw 10% zapasu bezpiecznika
STEP_A = 2                # mniejsze zmiany limitu nie są warte zapisu
RAISE_EVERY_S = 120       # podnoszenie limitu najwyżej co 2 min (obniżanie – od razu)
NOW_HOURS = 6             # „Ładuj teraz” wygasa po 6 h albo po odłączeniu auta
IDLE = ("available", "unavailable", "unknown", "faulted", "none", "")


def ev_device(devices: list[dict]) -> dict | None:
    """Pierwsza ładowarka z polem „limit prądu”, którą eManager może sterować (dziś: OCPP i „Inna” z ręcznym limitem)."""
    from .drivers import can_write          # szablony chmurowe (Zappi, Ohme, Wallbox…) – tylko odczyt, bez sterowania
    def ok(d):
        lim = (d.get("encje") or {}).get("limit_pradu") or ""
        # limit z integracji OCPP („…_maximum_current”) przyjmuje 0 A – sterujemy, nawet gdy wybrano markę (np. Zaptec Go 2)
        return bool(lim) and (can_write(d.get("marka")) or lim.endswith("_maximum_current"))
    return next((d for d in devices if d.get("kategoria") == "ev" and ok(d)), None)


def _entry(src: str, recs: list[dict], now: datetime, dev: str = "ev") -> dict:
    opis = {lg: "; ".join(f"{r['co'][lg]}: {_v(r['bylo'])} → {_v(r['ustaw'])}" for r in recs) for lg in ("pl", "en")}
    return {"id": uuid.uuid4().hex[:12], "czas": now.strftime("%Y-%m-%dT%H:%M:%S"), "zrodlo": src, "urzadzenie": dev,
            "zmiany": recs, "wynik": "ok", "opis": opis}


def _v(x):
    return "?" if x is None else (f"{x:.0f} A" if isinstance(x, (int, float)) else str(x))


def step(client, store, cfg, devices: list[dict], states: dict, flow: dict, now: datetime, notice=None, selling: bool = False) -> dict | None:
    """Jeden krok (co minutę). Zwraca {"stan", "prad", ...} albo None (ładowarka nie jest sterowana)."""
    c = store.control_copy()
    mode, on = c.get("tryb"), (c.get("urzadzenia") or {}).get("ev")
    ev = store.ev_copy()
    d = ev_device(devices)
    if mode not in ("sterowanie", "proba") or not on or not d:
        _release_hold(client, store, cfg, ev, now, notice)          # bezpiecznie: nic nie trzymamy
        if ev.get("stan"):
            store.ev_update(stan=None, prad=None)
        return None
    dry = mode == "proba"
    E = d.get("encje") or {}
    lim_e = E["limit_pradu"]
    status = str((states.get(E.get("stan")) or {}).get("state") or "").lower() if E.get("stan") else "charging"
    connected = status not in IDLE
    over = ev.get("teraz_do")
    override = bool(over) and now < datetime.fromisoformat(over)
    if not connected or (over and not override):
        if over:
            store.ev_update(teraz_do=None)                          # odłączone albo wygasło → koniec „Ładuj teraz”
        override = False
    if not connected:
        _release_hold(client, store, cfg, ev, now, notice)
        store.ev_update(stan="brak_auta", prad=None)
        return {"stan": "brak_auta"}
    p = d.get("parametry") or {}
    cheap_now = in_window(now.time(), *cfg.cheap_window)
    cheap = cheap_now and not selling                               # w czasie sprzedaży z baterii samo nic się nie włącza; tylko „Ładuj teraz”
    # zapas bezpiecznika: wszystko, co idzie przez licznik, oprócz samego auta
    car_w = next((x.get("w") or 0 for x in flow.get("urzadzenia") or [] if x.get("id") == d.get("id")), 0) or 0
    grid_w = flow.get("siec") or 0
    attrs = (states.get(lim_e) or {}).get("attributes") or {}
    emax = min(MAX_A, _num(attrs.get("max")) or MAX_A)
    fuse = float(getattr(cfg, "main_fuse_a", 0) or 0)
    head = int(fuse * FUSE_MARGIN - max(0.0, abs(grid_w) - car_w) / V) if fuse else int(emax)
    # cel SOC auta: ładuj aż bateria auta osiągnie próg (gdy jest encja SOC i ustawiony cel)
    soc = _num((states.get(E.get("bateria_auta")) or {}).get("state")) if E.get("bateria_auta") else None
    target_pct = float(p.get("cel_proc") or 0)
    done = soc is not None and target_pct and soc >= target_pct
    # „gotowe na” (wyjazd): po tej godzinie nie zaczynamy (auto zwykle odjechało / nie zdążymy taniej)
    past_dep = False
    if p.get("wyjazd"):
        try:
            dh, dm = (int(x) for x in str(p["wyjazd"]).split(":")[:2])
            past_dep = now.time() >= time(dh % 24, dm % 60)
        except (ValueError, IndexError):
            past_dep = False
    # nadwyżka słońca (opcja): moc z paneli, która BEZ auta poszłaby w eksport; prąd z baterii się nie liczy (flow.solar_surplus_w),
    # a gdy eManager sprzedaje z baterii (selling), auto z nadwyżki nie ładuje.
    # Bateria domu ma pierwszeństwo samoistnie: gdy się ładuje, eksportu nie ma, więc nadwyżki dla auta też nie.
    solar_a = max(0.0, (solar_surplus_w(flow, car_w) or 0.0) / V) if p.get("slonce") and not selling else 0.0
    solar_ok = solar_a >= MIN_A
    allowed = (not done) and (not past_dep) and (cheap or override or solar_ok)
    cap = head if (cheap or override) else (min(head, int(solar_a)) if solar_ok else 0)   # ze słońca tylko tyle, ile daje słońce
    target = float(min(emax, cap)) if allowed else 0.0
    if target < MIN_A:                                               # także ujemny zapas: przeciążony bezpiecznik → 0 A, nigdy „minus”
        target = 0.0                                                 # za mało zapasu/słońca, by w ogóle ładować
    cur = _num((states.get(lim_e) or {}).get("state"))
    why = ("pelne" if done else "po_wyjezdzie" if past_dep else "okno" if cheap
           else "teraz" if override else "slonce" if solar_ok else "czeka")
    if allowed and target == 0:
        why = "bezpiecznik"
    if selling and why == "czeka":
        why = "sprzedaz"
    store.ev_update(stan=why, prad=target, cel=target_pct or None, soc=soc)
    # trzymanie baterii: tylko „Ładuj teraz” poza tanim oknem, gdy auto naprawdę ładuje
    if dry:                                                          # Próba nie trzyma; to, co trzymało Sterowanie, zwalniamy
        _release_hold(client, store, cfg, ev, now, notice)
    elif override and not cheap_now and car_w > 500:
        _hold(client, store, cfg, ev, now, notice)
    else:
        _release_hold(client, store, cfg, ev, now, notice)
    if cur is not None and (_same(cur, target) or (target > 0 and cur > 0 and abs(target - cur) < STEP_A)):
        return {"stan": why, "prad": cur}
    if cur is not None and target > cur > 0:                        # podnoszenie – nie częściej niż co 2 min
        last = ev.get("podniesiono")
        if last and (now - datetime.fromisoformat(last)).total_seconds() < RAISE_EVERY_S:
            return {"stan": why, "prad": cur}
    rec = {"rola": "ev_limit", "co": {"pl": "Ładowarka – limit prądu", "en": "Charger – current limit"},
           "encja": lim_e, "bylo": cur, "ustaw": target}
    if dry:                                                          # Próba: wpis, bez zapisu
        sig = f"ev|{why}|{target:.0f}"
        if not any(x.get("sig") == sig and str(x.get("czas", ""))[:13] == now.strftime("%Y-%m-%dT%H") for x in store.trial_copy()):
            store.add_trial({"czas": now.strftime("%Y-%m-%dT%H:%M"), "dry": True, "sig": sig, "stan": "zapis", "ile": 0,
                             "zmiany": [{"co": rec["co"], "encja": lim_e, "teraz": cur, "powinno": target}], "limit": 0, "uzyte": 0})
        return {"stan": why, "prad": target, "proba": True}
    try:
        client.set_number(lim_e, target, confirmed=True)
        rec["stan"] = "potwierdzone"
    except Exception as e:  # noqa: BLE001
        rec.update(stan="blad", blad=str(e)[:200])
    entry = _entry("auto", [rec], now)
    if rec["stan"] == "blad":
        entry["wynik"] = "blad"
    store.add_write(entry)
    if target > (cur or 0):
        store.ev_update(podniesiono=now.isoformat(timespec="seconds"))
    # powiadomienia tylko przy pauzie / wznowieniu (nie przy każdej korekcie limitu)
    if notice and ((cur or 0) == 0) != (target == 0):
        t = target == 0
        src_pl = " (słońce)." if why == "slonce" else " (tanie okno)." if cheap else " („Ładuj teraz”)."
        src_en = " (solar)." if why == "slonce" else " (cheap window)." if cheap else " (Charge now)."
        notice("auto:" + entry["id"],
               f"Auto naładowane do celu ({target_pct:.0f}%)." if t and why == "pelne" else
               "Ładowanie auta wstrzymane – czeka na tanie okno lub słońce." if t and why == "czeka" else
               "Ładowanie auta wstrzymane na czas sprzedaży z baterii." if t and why == "sprzedaz" else
               "Ładowanie auta wstrzymane – brak zapasu na bezpieczniku." if t else
               f"Ładowanie auta: {target:.0f} A" + src_pl,
               f"Car charged to target ({target_pct:.0f}%)." if t and why == "pelne" else
               "Car charging paused – waiting for the cheap window or sun." if t and why == "czeka" else
               "Car charging paused while the battery sells to the grid." if t and why == "sprzedaz" else
               "Car charging paused – no headroom on the main fuse." if t else
               f"Car charging: {target:.0f} A" + src_en)
    return {"stan": why, "prad": target}


def _hold(client, store, cfg, ev, now, notice) -> None:
    """Bateria domu nie zasila auta: maks. prąd rozładowania 0 A (zapamiętaj poprzednią wartość)."""
    if ev.get("trzyma"):
        return
    e = (cfg.entities.inverter or {}).get("max_prad_rozladowania")
    if not e:
        return
    limit = store.control_copy().get("limit_dzienny") or AUTO_LIMIT_DEFAULT
    if writes_today(store, now.strftime("%Y-%m-%d")) + 2 > limit:   # trzymanie + przywrócenie
        if notice:
            notice("auto_limit:" + now.strftime("%Y-%m-%d"), "Limit zapisów na dziś – bateria NIE jest trzymana przy ładowaniu auta.",
                   "Daily write limit reached – the house battery is NOT held while the car charges.")
        return
    try:
        was = _num((client.state(e) or {}).get("state"))
        if was is None:                                              # nie wiemy, do czego wrócić – spróbujemy za minutę
            return
        client.set_number(e, 0, confirmed=True)
        store.ev_update(trzyma=True, trzyma_bylo=was)
        store.add_write(_entry("auto", [{"rola": "max_prad_rozladowania", "co": {"pl": "Maks. prąd rozładowania", "en": "Max discharge current"},
                                          "encja": e, "bylo": was, "ustaw": 0.0, "stan": "potwierdzone"}], now, "falownik"))
    except Exception:  # noqa: BLE001
        pass


def _release_hold(client, store, cfg, ev, now, notice) -> None:
    """Przywróć maks. prąd rozładowania sprzed trzymania (zawsze, gdy powód minął)."""
    if not ev.get("trzyma"):
        return
    e = (cfg.entities.inverter or {}).get("max_prad_rozladowania")
    was = ev.get("trzyma_bylo")
    if not e or was is None:
        store.ev_update(trzyma=False)
        return
    try:
        client.set_number(e, was, confirmed=True)
        store.ev_update(trzyma=False, trzyma_bylo=None)
        store.add_write(_entry("auto", [{"rola": "max_prad_rozladowania", "co": {"pl": "Maks. prąd rozładowania", "en": "Max discharge current"},
                                          "encja": e, "bylo": 0.0, "ustaw": was, "stan": "potwierdzone"}], now, "falownik"))
    except Exception:  # noqa: BLE001
        pass                                                         # spróbujemy w następnym kroku


def charge_now(store, on: bool, now: datetime) -> None:
    store.ev_update(teraz_do=(now + timedelta(hours=NOW_HOURS)).isoformat(timespec="seconds") if on else None)
