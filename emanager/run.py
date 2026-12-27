"""Start dodatku eManager: opcje z interfejsu HA → konfiguracja → pętla doradcy + interfejs WWW.

- Połączenie z HA przez Supervisora (http://supervisor/core) z tokenem SUPERVISOR_TOKEN.
- Interfejs (GUI) na porcie 8099 – Home Assistant pokazuje go w panelu bocznym („eManager”),
  wpuszczamy wyłącznie proxy Supervisora (ingress), więc logowanie pilnuje samo HA.
- Historia, prognozy i ostatni wynik w /data (prywatny katalog dodatku) – przetrwają restart.
- Do falownika eManager zapisuje wyłącznie po naciśnięciu „Zastosuj” (z potwierdzeniem) albo w trybie Sterowanie;
  w trybach Monitor i Próba niczego nie zmienia. Wyniki publikuje jako czujniki sensor.emanager_*.
"""
import json
import os
import signal
import sys
import threading
import time
from datetime import datetime

from domplan.ha.client import HAClient
from domplan.ha.config import LiveConfig
from domplan.ha.devices import apply_overrides
from domplan.ha.live import Runner
from domplan.ha.store import Store
from domplan.ha.web import serve

OPTIONS = "/data/options.json"
CACHE = "/data/historia_cache.json"
DATA = "/data/gui"


def log(msg: str) -> None:
    # Zakładka „Dziennik” dodatku pokazuje standardowe wyjście
    print(f"{datetime.now():%H:%M:%S} {msg}" if not msg.startswith("\n") else msg, flush=True)


def clean(d: dict) -> dict:
    """Puste pola z interfejsu („”) traktujemy jak brak encji."""
    return {k: v for k, v in (d or {}).items() if v not in ("", None)}


def build_config(o: dict, token: str) -> LiveConfig:
    """Opcje dodatku → konfiguracja. Każde pole może być puste (świeża instalacja) –
    brakujące rzeczy użytkownik łączy w aplikacji, a ta prowadzi go krok po kroku."""
    encje = clean(o.get("encje"))
    encje["falownik"] = clean(o.get("falownik"))
    return LiveConfig.from_dict({
        "home_assistant": {"url": "http://supervisor/core", "token": token},
        "encje": encje,
        "taryfa": {"import": o.get("taryfa_import") or [], "eksport_pensy": o.get("eksport_pensy", 0),
                   "oplata_stala_pensy": o.get("oplata_stala_pensy", 0)},
        "tanie_okno": {"od": o.get("tanie_okno_od", "01:00"), "do": o.get("tanie_okno_do", "08:00")},
        "moc_paneli_kwp": o.get("moc_paneli_kwp", 4.0),
        "pojemnosc_baterii_kwh": o.get("pojemnosc_baterii_kwh", 5.0),
        "dni_historii": o.get("dni_historii", 30),
        "cena_oleju_za_litr": o.get("cena_oleju_za_litr", 0.9),
        "ryzyko": o.get("ryzyko", "auto"),
        "jezyk": o.get("jezyk", "pl"),
    })


def stop(runner) -> None:
    """Spokojne zatrzymanie: to, co trwa, ma 8 s na dokończenie (potem Supervisor i tak zabija kontener)."""
    runner.stop()
    time.sleep(8)
    os._exit(0)


def main() -> None:
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        log("[eManager] Brak SUPERVISOR_TOKEN – czy w config.yaml jest homeassistant_api: true?")
        sys.exit(1)
    with open(OPTIONS, encoding="utf-8") as f:
        o = json.load(f)
    base = build_config(o, token)
    store = Store(DATA)
    # konfiguracja = opcje dodatku + zmiany urządzeń z zakładki „Urządzenia” (zmiany wygrywają)
    factory = lambda: apply_overrides(base, store.devices_copy())  # noqa: E731
    cfg = factory()
    runner = Runner(cfg, HAClient(cfg.url, cfg.token, timeout=120), o.get("co_ile_minut", 30),
                    publish=not o.get("tylko_log"), cache_path=CACHE, store=store, log=log, cfg_factory=factory)
    serve(store, runner, host="0.0.0.0", port=8099)          # tylko proxy ingress (172.30.32.2)
    tryb = "TYLKO DZIENNIK (bez publikacji czujników)" if o.get("tylko_log") else "publikuje sensor.emanager_*"
    log(f"[eManager] {o.get('co_ile_minut', 30)} min, {tryb}. Tryb / mode: {store.control_copy().get('tryb')}.")
    # Bez tego „docker stop” nic nie dawał (Python jako PID 1 pomija SIGTERM): po 10 s kontener był zabijany, kod 137
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=stop, args=(runner,), daemon=True).start())
    runner.run_forever()
    log("[eManager] stop")


if __name__ == "__main__":
    main()
