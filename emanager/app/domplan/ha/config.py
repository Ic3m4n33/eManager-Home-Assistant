"""Konfiguracja połączenia z Home Assistant – plik YAML z polskimi komentarzami.

Każda „rola” (np. poziom baterii) wskazuje encję w Twoim HA. Dzięki temu ten sam
program działa z dowolnym falownikiem – zmieniasz tylko nazwy encji w pliku.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time
from pathlib import Path

import yaml

from ..inputs import Rate, Tariff, rate_from_row  # noqa: F401


@dataclass
class Entities:
    soc: str                               # % naładowania baterii
    pv_power: str                          # moc z paneli teraz (W)
    load_power: str                        # zużycie domu teraz (W)
    weather: str                           # encja pogody (prognoza temperatury i zachmurzenia)
    outdoor_temp: str | None = None        # opcjonalnie: czujnik temperatury na zewnątrz
    solcast_today: str | None = None       # opcjonalnie: Solcast – prognoza PV na dziś
    solcast_tomorrow: str | None = None    # opcjonalnie: Solcast – prognoza PV na jutro
    solcast_day3: str | None = None        # opcjonalnie: Solcast – dzień 3 (w HA domyślnie wyłączona)
    oil_litres: str | None = None          # opcjonalnie: olej w zbiorniku (L)
    inverter: dict = field(default_factory=dict)   # encje ustawień falownika (tylko odczyt)
    pv_sources: tuple = ()                 # dodatkowe źródła prognozy słońca: ({id, nazwa, dzis, jutro, dzien_3}, ...)


@dataclass
class LiveConfig:
    url: str
    token: str
    entities: Entities
    tariff: Tariff
    pv_kwp: float = 5.0
    battery_kwh: float = 10.0
    history_days: int = 21
    cheap_window: tuple[time, time] = (time(1), time(8))
    lang: str = "pl"
    risk: str = "balanced"
    oil_price_per_litre: float = 1.0
    standing_pence: float = 0.0            # opłata stała (p za dzień) – tylko do „kosztu dziś”, nie zmienia planu
    currency: str = "GBP"                  # waluta wyświetlania (GBP/EUR/PLN/USD) – ceny i tak trzymamy w setnych
    tariff_source: str = "custom"          # „custom” = wpisane stawki, „octopus” = ceny półgodzinne z integracji Octopus
    octopus_import_entity: str | None = None   # event.octopus_energy_electricity_…_current_day_rates
    octopus_export_entity: str | None = None   # event.octopus_energy_electricity_…_export_current_day_rates
    price_entity: str | None = None        # „encja”: encja z cenami na dziś/jutro (RCE, ENTSO-e, Nord Pool, EPEX…)
    price_forecast: bool = False           # prognoza cen półgodzinnych do czasu ogłoszenia prawdziwych (cena_prognoza.py)
    price_addon: float = 0.0               # dopłata do ceny z encji (dystrybucja, opłaty) w groszach/pensach za kWh
    main_fuse_a: float = 0.0               # główny bezpiecznik domu (A); 0 = nie podano
    battery_since: str | None = None       # „2026-12-09” – od tego dnia nowa / rozbudowana bateria (pomiary od nowa)
    battery_min_pct: float = 20.0
    inverter_brand: str | None = None     # sterownik falownika (Urządzenia) – czy eManager może do niego zapisywać
    battery_price_gbp: float | None = None   # cena baterii (£) – do kosztu zużycia w planie (puste = bez kosztu zużycia)
    battery_cycles: float | None = None      # deklarowana liczba pełnych cykli (np. 6000)
    # limity mocy (W) – puste = wartości dla Solis RHI-3K (ładowanie/rozładowanie/eksport 3200 W, wyjście AC 3000 W)
    charge_w: float | None = None
    discharge_w: float | None = None
    inverter_ac_w: float | None = None
    grid_charge_max_w: float | None = None   # ile falownik najwyżej ładuje baterię z sieci (puste = jak moc AC); bywa mniejsze niż oddawanie
    export_limit_w: float | None = None
    battery_taper: tuple = ()              # zmierzone: ((od ilu %, najwyżej tyle W), …) – prawie pełna bateria ładuje się wolniej (capacity.taper)
    battery_moc_w: float | None = None     # zmierzone ostatnimi nocami: z jaką mocą naprawdę ładuje się bateria; używane, gdy charge_w puste (capacity.moc_ladowania)
    battery_own_w: float | None = None     # zmierzone zużycie własne pracującego falownika w W (capacity.own_use); None = jeszcze nie wiadomo
    battery_rt: float | None = None        # zmierzona sprawność baterii w obie strony (z Raportów) – do planu          # minimalny poziom baterii – ten sam co w falowniku (over-discharge SoC)
    drugie: tuple = ()                     # pozostałe falowniki tego domu (falowniki.py); sumy są już wliczone w pola wyżej
    glowny: "LiveConfig | None" = None     # ta sama konfiguracja z samym głównym falownikiem
    allow_writes: bool = False             # ZAWSZE False w tej wersji (tryb doradcy)

    @staticmethod
    def load(path: str | Path) -> "LiveConfig":
        return LiveConfig.from_dict(yaml.safe_load(Path(path).read_text(encoding="utf-8")))

    @staticmethod
    def from_dict(raw: dict) -> "LiveConfig":
        """Ten sam format co emanager.yaml (używany też przez dodatek HA)."""
        # Wszystko może być puste (świeża instalacja) – brakujące rzeczy użytkownik ustawia w zakładce Urządzenia.
        ha, e, tar = raw["home_assistant"], raw.get("encje") or {}, raw.get("taryfa") or {}
        rates = tuple(rate_from_row(r, _t) for r in (tar.get("import") or []))
        cw = raw.get("tanie_okno", {"od": "01:00", "do": "08:00"})
        return LiveConfig(
            url=ha["url"], token=ha["token"],
            entities=Entities(
                soc=e.get("bateria_procent"), pv_power=e.get("moc_pv"), load_power=e.get("zuzycie_domu"),
                weather=e.get("pogoda"), outdoor_temp=e.get("temperatura_zewnetrzna"),
                solcast_today=e.get("solcast_dzis"), solcast_tomorrow=e.get("solcast_jutro"),
                solcast_day3=e.get("solcast_dzien_3"),
                oil_litres=e.get("olej_litry"), inverter=e.get("falownik", {}) or {}),
            tariff=Tariff(rates, float(tar.get("eksport_pensy") or 0)),
            pv_kwp=float(raw.get("moc_paneli_kwp", 5.0)),
            battery_kwh=float(raw.get("pojemnosc_baterii_kwh", 10.0)),
            history_days=int(raw.get("dni_historii", 21)),
            cheap_window=(_t(cw["od"]), _t(cw["do"])),
            lang=raw.get("jezyk", "pl"), risk=raw.get("ryzyko", "auto"),
            oil_price_per_litre=float(raw.get("cena_oleju_za_litr", 1.0)),
            standing_pence=float(tar.get("oplata_stala_pensy") or 0),
            currency=str(tar.get("waluta") or "GBP"),
            tariff_source=str(tar.get("zrodlo") or "custom"),
            octopus_import_entity=tar.get("octopus_import") or None,
            octopus_export_entity=tar.get("octopus_eksport") or None,
            price_entity=tar.get("cena_encja") or None,
            price_addon=float(tar.get("doplata") or 0), price_forecast=bool(tar.get("prognoza_cen")),
            main_fuse_a=float(tar.get("bezpiecznik_a") or 0),
            allow_writes=False,   # celowo ignorujemy ustawienie z pliku w tej wersji
        )


def _t(s: str) -> time:
    h, m = str(s).split(":")
    return time(int(h), int(m))
