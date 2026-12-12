"""Sterowanie grzałką ciepłej wody (myenergi Eddi) w trybie Sterowanie – krok strażnika co minutę.

Pomysł (inteligentne, bezpieczne): nadwyżkę słońca chcą i bateria, i grzałka. Bateria jest cenniejsza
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

from datetime import datetime

from .ev import _entry          # ten sam format wpisu do śladu „Zmiany”

# Nazwy opcji trybu Eddi w różnych wersjach integracji (bierzemy pierwszą, która pasuje do odczytanych opcji)
ON_OPTIONS = ("Normal", "On", "Boost", "Auto")
OFF_OPTIONS = ("Stopped", "Stop", "Off")
NEAR_FULL_LIVE = 95        # grzałkę włączamy dopiero, gdy bateria naprawdę jest już blisko pełna (%)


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


def step(client, store, cfg, devices: list[dict], states: dict, snap: dict | None, now: datetime, notice=None) -> dict | None:
    """Jeden krok (co minutę). Zwraca {"stan", ...} albo None (grzałka nie jest sterowana)."""
    c = store.control_copy()
    mode, on = c.get("tryb"), (c.get("urzadzenia") or {}).get("ciepla_woda")
    d = eddi_device(devices)
    if mode not in ("sterowanie", "proba") or not on or not d:
        return None
    dry = mode == "proba"
    E = d.get("encje") or {}
    mode_e = E["tryb_pracy"]
    st = states.get(mode_e) or {}
    options = (st.get("attributes") or {}).get("options") or []
    cur = st.get("state")
    on_opt, off_opt = _pick(options, ON_OPTIONS), _pick(options, OFF_OPTIONS)
    if not on_opt or not off_opt:                         # nieznane opcje trybu – nie ryzykujemy zapisu
        return {"stan": "nieznany_tryb"}

    # „Optymistyczna prognoza” liczona w run_once (ten sam zespół prognoz): bateria dojdzie prawie do pełna
    # i zostanie nadwyżka słońca na wodę. Dodatkowo bateria MUSI już teraz być blisko pełna (nie zabieramy jej słońca).
    wc = (snap or {}).get("ciepla_woda_ster") or {}
    soc = None
    try:
        soc = float((states.get(cfg.entities.soc) or {}).get("state"))
    except (TypeError, ValueError):
        pass
    optimistic = bool(wc.get("gate"))
    battery_ready = soc is None or soc >= NEAR_FULL_LIVE
    divert = optimistic and battery_ready
    why = "slonce" if divert else ("bateria" if optimistic else "czeka")
    want = on_opt if divert else off_opt

    store.eddi_update(stan=why, tryb=want, nadwyzka=wc.get("solar_kwh"))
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
    if notice:                                            # powiadomienie tylko przy zmianie (włącz/wyłącz dywersję)
        notice("auto:" + entry["id"],
               "Grzałka bierze nadwyżkę słońca – bateria naładowana, słońca jest aż nadto." if divert else
               "Grzałka wstrzymana – najpierw niech naładuje się bateria." if optimistic else
               "Grzałka wstrzymana – prognoza słońca zbyt słaba, woda z nocy lub oleju wyjdzie taniej.",
               "Immersion is taking surplus solar – the battery is full and there's more than enough sun." if divert else
               "Immersion paused – let the battery charge first." if optimistic else
               "Immersion paused – the solar forecast is too weak; night-rate or oil will be cheaper for water.")
    return {"stan": why, "tryb": want}
