"""Tryb doradcy na żywo: czyta Home Assistant, planuje, publikuje wynik.

    python -m domplan.ha.live --config emanager.yaml            # jeden przebieg
    python -m domplan.ha.live --config emanager.yaml --co 30    # co 30 minut

NIC nie jest zapisywane do falownika, baterii ani Eddi. Wynik trafia do czujników:
  sensor.emanager_decyzja      – wybrana strategia + powody + plan na 24 h
  sensor.emanager_teraz        – co bateria powinna robić teraz
  sensor.emanager_oszczednosc  – ile pensów planer oszczędza względem obecnych ustawień (24 h)
"""
from __future__ import annotations

import argparse
import sys
import threading
import time as _time
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np

from ..brain import Brain
from ..forecast import ForecastManager, OilModel
from ..i18n import money, name, reason_text
from ..i18n import t as tx
from ..model import BatterySpec, BatteryState, HotWaterSpec, SiteSpec
from ..model import Slot
from ..planner import PlannerConfig, plan_hot_water, slot_flows
from ..simulate import HORIZON_SLOTS, intent_from_plan
from . import data as D
from . import pvsources as PV
from .adapter import _w, PlannedChange, ReadOnlyHAAdapter, in_window
from .cache import SlotCache, chunks
from .capacity import amp_limits, power_limits, wear_p_per_kwh, zuzycie_szacowane
from .learning import correct_load, learn, window_start
from .client import HAClient
from .config import LiveConfig
from . import falowniki as FA
from . import obwody as OBW

FUTURE_SLOTS = 144        # 3 dni prognozy (jak w symulacji)
MIN_DAYS = 10             # minimum historii: 7 dni testu prognoz + 3 dni przed nimi (HA domyślnie trzyma 10 dni)
MIN_CLOUD_DAYS = 14       # ile dni historii zachmurzenia potrzeba do korekty ML prognozy PV: 7 dni nauki + 7 dni sprawdzianu


def setup_missing(cfg) -> list[str]:
    """Czego brakuje do pierwszego planu (klucze kroków przewodnika w interfejsie)."""
    E, out = cfg.entities, []
    if not (E.soc and E.pv_power and E.load_power):
        out.append("falownik")
    if not E.weather:
        out.append("pogoda")
    # Taryfa „gotowa”, gdy są wpisane stawki ALBO wybrano Octopus z encją cen (ceny przyjdą z integracji na żywo).
    octopus_ok = getattr(cfg, "tariff_source", "custom") == "octopus" and getattr(cfg, "octopus_import_entity", None)
    entity_ok = getattr(cfg, "tariff_source", "custom") in ("encja", "plan") and getattr(cfg, "price_entity", None)
    if not cfg.tariff.import_rates and not octopus_ok and not entity_ok:
        out.append("taryfa")
    return out


class LiveError(RuntimeError):
    """Błąd przebiegu z tekstem w obu językach (klucz i18n + wartości)."""

    def __init__(self, key: str, items=None, **kw):
        self.key, self.kw, self.items = key, kw, items
        super().__init__(self.text("pl"))

    def text(self, lang: str) -> str:
        kw = dict(self.kw)
        if self.items:                                   # nazwy brakujących kroków w danym języku
            kw["missing"] = ", ".join(tx("su." + i, lang) for i in self.items)
        return tx(self.key, lang, **kw)


@dataclass
class LiveResult:
    now: datetime
    soc_pct: float
    state_now: BatteryState
    decision: object
    intent: object
    changes: list
    forecast_methods: dict
    pv_today_kwh: float
    load_today_kwh: float
    oil_days_left: float | None
    savings_p: float | None
    heat_plan: dict = field(default_factory=dict)
    next_change: str | None = None
    # ---- dane dla interfejsu (GUI) ----
    played: list = field(default_factory=list)       # plan „odegrany” na prognozie typowej (96 slotów)
    band_lo: list = field(default_factory=list)      # dolna granica prognozy zużycia (kWh/slot)
    band_hi: list = field(default_factory=list)      # górna granica
    actual: list = field(default_factory=list)       # [(start, zużycie kWh, PV kWh)] – prawdziwe pomiary, ost. 8 dni
    cheap_window: tuple | None = None
    warning_keys: list = field(default_factory=list)  # [(klucz i18n, wartości)] – uwagi w obu językach
    next_change_data: dict | None = None
    avoided_writes: list = field(default_factory=list)  # klucze i18n „skip.*”: zapisy pominięte, bo nic by nie zmieniły
    learned: object = None                             # learning.Learned – czego się nauczył
    raw_fc: list = field(default_factory=list)         # [(start, PV, zużycie)] surowa prognoza 24 h – do archiwum
    night: dict | None = None                          # decyzja o nocnym ładowaniu (dla ludzi)
    inv_settings: dict | None = None                   # ustawienia falownika odczytane w tym przeliczeniu (do śladu zmian)
    ahead_at: datetime | None = None                   # do kiedy zmienić ustawienia (doradca: zawczasu)
    later: dict | None = None                          # zmiana zaplanowana, ale do terminu daleko: {od, czas, zmiany}
    ahead_changes: list = field(default_factory=list)  # [PlannedChange] – co zmienić przed ahead_at
    soc_hist: list = field(default_factory=list)       # [(start, % baterii na początku slotu)] – ostatnie 8 dni
    inv_changes: dict = field(default_factory=dict)    # {data: ile razy zmieniono ustawienia falownika}
    risk_used: str = "balanced"
    pv_band: tuple | None = None                        # (P10, P90) Solcast dla każdej półgodziny planu
    pv_sources: list = field(default_factory=list)      # źródła prognozy słońca: nazwa, trafność, udział
    today_cost: dict | None = None                      # koszt prądu dziś: do teraz + przewidywany na koniec dnia
    oil_now: float | None = None                        # litry w zbiorniku teraz
    oil_days_n: int = 0                                 # ile dni historii zużycia oleju jest
    inverter_status: str | None = None                  # tekst stanu falownika (z integracji), jeśli wskazany
    own_w: float | None = None                          # zmierzone zużycie własne falownika (capacity.own_use)
    capacity_found: dict | None = None                  # wykryta pojemność baterii (z encji albo z pomiarów)
    min_inverter: float | None = None                   # minimalny poziom baterii odczytany z falownika (%)
    inverter_view: dict | None = None                   # „Falownik teraz”: ustawienia z falownika + z czym liczy plan
    charge_report: dict | None = None                   # ostatnie nocne ładowanie + ładowania wymuszone (poranne sprawdzenie)
    podejscia: dict = field(default_factory=dict)       # podejście do ryzyka → to samo
    options_how: dict = field(default_factory=dict)     # opcja → potrzebne zmiany w falowniku + % baterii po nocy
    meter: dict = field(default_factory=dict)          # {start: (pobór, oddanie) kWh} z liczników falownika
    days_stats: list = field(default_factory=list)      # ostatnie dni: słońce, zużycie, sieć, koszt, samowystarczalność
    sale: dict | None = None                            # sprzedaż z baterii: bloki z planu i ile daje (sprzedaz.py)
    auto_plany: dict = field(default_factory=dict)      # to samo dla drugiego i dalszych aut: {id: plan}
    auto_plan: dict | None = None                       # auto: wybrane godziny i koszt (autoplan.py)
    pump_plan: dict | None = None                       # pompa ciepła: kiedy ma brać mniej, a kiedy zrobić zapas (pompaplan.py)
    okna_zyczenie: bool = False                         # okno jedzie za planem, bo prosił o to użytkownik (zamiary, zapas)
    kilka_por: bool = False                             # taryfa ma więcej niż jedną tanią porę na dobę
    za_planem: bool = False                             # ładowanie w każdej taniej porze: przestawiane okno albo własny sterownik falownika
    stanie: bool = False                                # falownik trzyma baterię na celu do końca godzin ładowania
    czesto: bool = False                                # za_planem, a zapisów nie trzeba oszczędzać (pamiec.czesto)
    okna_toczone: bool = False                          # okno w falowniku przestawiane za planem kilka razy na dobę (okna.py)
    intents: dict | None = None                         # zamiary domowników w planie: wyjazd, bateria na godzinę, sprzęty (zamiary.py)
    axle: dict | None = None                            # płatne wezwanie sieci (wezwania.py)
    octopus: dict | None = None                         # dodatkowe tanie godziny i sesje Octopus (octopus_dod.py)
    tariff: object = None                               # taryfa z prawdziwymi cenami tego przeliczenia (bez prognozy i dodatków)
    price_fc: dict | None = None                        # prognoza cen: od kiedy i jak się dotąd myliła (cena_prognoza.py)
    storm: dict | None = None                           # ostrzeżenie pogodowe, na które bateria trzyma zapas (burza.py)
    intents_state: dict | None = None                   # zamiary po posprzątaniu skończonych – do zapisania
    osobno: dict = field(default_factory=dict)          # {ev|dhw|dom: [(czas, kWh)]}
    polozenie: tuple | None = None                      # szerokość, długość, strefa czasowa
    moc_w: float | None = None                          # zmierzona moc ładowania baterii (capacity.moc_ladowania)
    dom_szczyt_w: float | None = None                   # ile ten dom potrafi wziąć naraz (capacity.szczyt_domu)
    taper: tuple = ()                                   # prawie pełna bateria ładuje się wolniej: ((od %, W), …), zmierzone (capacity.taper)
    tz: object = None
    nadmiar: dict | None = None                         # słońce, które według planu pójdzie do sieci (nadmiar.py)
    obwody: dict | None = None                          # pomiary obwodów domu z tego przebiegu (obwody.gather); po after_run: ostrzeżenia
    solar_err: float = 0.2
    warnings: list[str] = field(default_factory=list)
    water_control: dict | None = None                   # Sterowanie grzałką (Eddi): czy prognoza pozwala oddać nadwyżkę na wodę
    heat_states: dict = field(default_factory=dict)     # stany encji – przegląd ogrzewania bierze z nich tylko wybrane w Urządzeniach


# Sterowanie grzałką (Eddi): próg „optymistycznej prognozy”
WATER_NEAR_FULL = 0.97     # bateria w planie dochodzi ≥ 97 % pojemności (praktycznie pełna)
WATER_MIN_KWH = 0.5        # i zostaje co najmniej tyle nadwyżki słońca na wodę (inaczej poszłaby w eksport)


def run_once(cfg: LiveConfig, client: HAClient, now_utc: datetime | None = None, publish: bool = True,
             cache_path: str | None = None, archive: dict | None = None, risk_auto: str | None = None,
             mode: str | None = None, user_amps: dict | None = None, moc: list | None = None,
             outside: frozenset = frozenset(), previous: str | None = None, previous_level: float | None = None, sell: dict | None = None, axle: dict | None = None, devices: list[dict] | None = None,
             car: dict | None = None, intents: dict | None = None, measured=None, prices: dict | None = None, every_min: int = 5,
             past: dict | None = None, past_lost: bool = False) -> LiveResult:
    """archive: wcześniejsze prognozy (surowe) z eManager – do uczenia się na błędach;
    past: zapisy minionych dni (nauka.json: prognoza i pomiar); past_lost: ten plik był uszkodzony i nauka zaczyna od nowa;
    risk_auto: podejście do ryzyka wybrane przez autostrojenie (gdy w konfiguracji „auto”);
    outside: ustawienia falownika zmienione poza eManager (pilnuj.outside) – ich poprawka nie czeka na AHEAD_SHOW_H;
    devices: urządzenia z ustawień; auto i grzałka mają własne pomiary, więc nie uczą prognozy zużycia domu;
    car: stan ładowarki (ev.json) i ustawienia sterowania – z nich plan wie, ile auto ma dostać; None = bez auta;
    intents: zamiary domowników (zamiary.json); measured(rodzaj): zmierzony przebieg zmywarki, pralki albo suszarki;
    prices: zapisane ceny półgodzinne (ceny.json) – podstawa prognozy cen;
    sell: sprzedaż z baterii (sprzedaz.for_plan); None = wyłączona, wtedy plan jej nie zakłada;
    axle: płatne wezwanie sieci (wezwania.dla_planu); None = nie ma takiego urządzenia;
    previous_level: do ilu (0..1) w trwającym tanim oknie miała dojść bateria według poprzedniego planu;
    every_min: co ile minut program przelicza plan – 0 A na noc musi zdążyć przed tanim prądem, a zapis czeka na dwa zgodne przeliczenia;
    previous: plan wybrany przy poprzednim przeliczeniu – przy prawie równych wynikach zostaje, zamiast skakać co pół godziny."""
    client = FA.klient(client, cfg)
    ha_conf = client._req("GET", "/api/config") or {}
    tz = ZoneInfo(ha_conf.get("time_zone", "Europe/London"))
    lat, lon = float(ha_conf.get("latitude", 51.5)), float(ha_conf.get("longitude", -0.1))
    from .. import holidays_uk
    holidays_uk.REGION = holidays_uk.region_from_location(ha_conf.get("country"), lat, lon)   # święta w modelu zużycia
    now_utc = now_utc or datetime.now(ZoneInfo("UTC"))
    now = now_utc.astimezone(tz).replace(tzinfo=None)
    from ..i18n import set_currency
    set_currency(getattr(cfg, "currency", "GBP"))     # waluta wyświetlania na ten przebieg (money() w planie, dzienniku, czujnikach)
    slot_now = D.floor_slot(now)
    warn: list[tuple[str, dict]] = []                 # (klucz i18n, wartości) – tekst w języku użytkownika później
    E = cfg.entities

    # ---- 0. czy wszystko, co niezbędne, jest połączone? (świeża instalacja → przewodnik w interfejsie)
    missing = setup_missing(cfg)
    if missing:
        raise LiveError("e.setup", items=missing)

    # ---- 1. historia: równe doby kończące się na obecnym slocie
    days = cfg.history_days
    if days < MIN_DAYS:
        raise LiveError("e.min_days_cfg", need=MIN_DAYS)
    h_start = slot_now - timedelta(days=days)
    starts = [h_start + i * D.SLOT for i in range(days * D.SLOTS_PER_DAY)]
    # Pobieramy tylko sloty, których nie ma w pamięci podręcznej (pierwszy przebieg: cały okres,
    # kawałkami po 2 dni; kolejne: ostatnie ~30 min).
    cache = SlotCache(cache_path)
    slot_ids = [E.load_power, E.pv_power] + ([E.outdoor_temp] if E.outdoor_temp else [])
    own = sorted({e for x in devices or [] if x.get("kategoria") in ("ev", "ciepla_woda") and (e := (x.get("encje") or {}).get("moc")) and e not in slot_ids})
    slot_ids += own
    # zmiana encji (np. nowe połączenie z falownikiem) → historia przechodzi na nową encję, nie zaczyna się od zera
    for role, eid in (("zuzycie_domu", E.load_power), ("moc_pv", E.pv_power), ("temperatura", E.outdoor_temp)):
        cache.follow(role, eid)
    need = {e: set(cache.missing(e, starts)) for e in slot_ids}     # każda encja – tylko swoje brakujące sloty
    todo = sorted(set().union(*need.values()))
    if todo:
        f0 = todo[0]
        sub = [s for s in starts if s >= f0]
        hist = {e: [] for e in slot_ids}
        for c0, c1 in chunks(f0 - timedelta(hours=1), now):
            part = client.history(slot_ids, c0.replace(tzinfo=tz), c1.replace(tzinfo=tz))
            for e in slot_ids:
                hist[e].extend(part.get(e, []))
        for e in slot_ids:
            hist[e].sort(key=lambda x: x[0])
        units = _units(client)
        cache.put(E.load_power, sub, D.slot_energy_kwh(_dodatnie(_as_watts(D.to_local(hist[E.load_power], tz), units.get(E.load_power))), sub),
                  need[E.load_power])
        cache.put(E.pv_power, sub, D.slot_energy_kwh(_as_watts(D.to_local(hist[E.pv_power], tz), units.get(E.pv_power)), sub),
                  need[E.pv_power])
        for e in own:
            cache.put(e, sub, D.slot_energy_kwh(_as_watts(D.to_local(hist[e], tz), units.get(e)), sub), need[e])
        if E.outdoor_temp:
            cache.put(E.outdoor_temp, sub, D.slot_mean(D.to_local(hist[E.outdoor_temp], tz), sub, np.nan), need[E.outdoor_temp])
    obw = None
    try:                                      # obwody domu: tylko odczyt; bez nich plan liczy jak dotąd
        from . import obwody as OB
        obw = OB.gather(client, cache, devices or [], starts, now, tz, cache.get(E.load_power, starts), cache.get(E.pv_power, starts), own)
        slot_ids += (obw or {}).get("keys", [])
    except Exception as e:  # noqa: BLE001
        warn.append(("w.obwody", {"e": str(e)[:120]}))
        slot_ids += [OB.key(r["encja"]) for r in OB.rows_of(devices or [])]
    cache.prune(starts[0], set(slot_ids))     # klucze dodatków (% baterii, energia baterii) chroni mapa ról
    cache.save()
    load, pv = cache.get(E.load_power, starts), cache.get(E.pv_power, starts)
    own_kwh = [cache.get(e, starts) for e in own]
    house = D.without_devices(load, own_kwh + (OB.own_series(obw["rows"], obw["excl"], devices or []) if obw else []))
    if obw:                                   # wyjątkowy dzień jednego obwodu (świąteczne gotowanie) nie zmienia prognozy
        house, _ = OB.without_exceptions(house, starts, obw["rows"], obw["excl"])
    # Recorder w HA domyślnie trzyma tylko 10 dni. Bierzemy wyłącznie dni z prawdziwymi danymi
    # (nie dopisujemy „typowych” dni, których nie było – zafałszowałyby test prognoz).
    real = np.flatnonzero(~np.isnan(load))
    avail = 0 if not len(real) else (len(load) - real[0]) // D.SLOTS_PER_DAY
    if avail < MIN_DAYS:
        raise LiveError("e.history_short", avail=int(avail), need=MIN_DAYS)
    if avail < days:
        warn.append(("w.recorder_short", {"avail": int(avail), "days": days}))
        cut = len(load) - avail * D.SLOTS_PER_DAY
        load, pv, starts, house = load[cut:], pv[cut:], starts[cut:], house[cut:]
        h_start, days = starts[0], avail
    load_raw, pv_raw = load.copy(), pv.copy()       # prawdziwe pomiary (bez uzupełnień) – do porównań w GUI
    since = window_start(now)
    tail = next((i for i, s in enumerate(starts) if s >= since), len(starts))
    actual = [(starts[i], None if np.isnan(load_raw[i]) else float(load_raw[i]),
               None if np.isnan(pv_raw[i]) else float(pv_raw[i])) for i in range(tail, len(starts))]
    actual_house = [(t, None if np.isnan(house[tail + i]) else float(house[tail + i]), p) for i, (t, _, p) in enumerate(actual)]
    from . import zamiary as ZM                            # wyjazd, bateria na godzinę, zmywarka i pralka
    zam = ZM.sprzatnij(intents or {}, now, actual_house, measured)
    surowy_dom = [(t, None if np.isnan(z) or ZM.nieobecny(zam, t) else float(z), None if np.isnan(p) else float(p))
                  for t, z, p in zip(starts, house, pv_raw)]                       # cała historia: z niej powstają zapisy dni do nauki
    pusty = ZM.pusty_dom(zam, starts, house)
    house = ZM.bez_wyjazdow(zam, starts, house)            # dni wyjazdu nie uczą prognozy, ile dom zużywa
    actual_house = [(t, None if ZM.nieobecny(zam, t) else z, p) for t, z, p in actual_house]
    osobno = {}                                            # auto, grzałka i dom bez nich, osobno co pół godziny (porównanie taryf)
    for co, kat in (("ev", "ev"), ("dhw", "ciepla_woda")):
        w = [cache.get(e, starts) for e in sorted({(x.get("encje") or {}).get("moc") for x in devices or [] if x.get("kategoria") == kat} & set(own))]
        if w:
            osobno[co] = [(starts[i], None if all(np.isnan(x[i]) for x in w) else float(sum(np.nan_to_num(x[i]) for x in w))) for i in range(tail, len(starts))]
    if osobno:
        osobno["dom"] = [(starts[i], None if np.isnan(house[i]) else float(house[i])) for i in range(tail, len(starts))]
    gaps = int(np.isnan(load).sum())
    if gaps > len(load) * 0.3:
        warn.append(("w.gaps", {"gaps": gaps}))
    load, pv = D.fill_typical(house), D.fill_typical(pv)
    if E.outdoor_temp:
        temps = cache.get(E.outdoor_temp, starts)
        temps = _ffill(temps[-len(starts):], 8.0)
    else:
        temps = np.full(len(starts), 8.0)
        warn.append(("w.no_temp", {}))

    # Model czystego nieba dopasowany do Twojego dachu (najsłoneczniejsze sloty z historii).
    clear_hist = np.array([D.clear_sky_kwh(s, tz, lat, lon, cfg.pv_kwp) for s in starts])
    k = D.calibrate_clear_sky(pv, clear_hist)

    # „Prognoza z przeszłości”: HA nie zapisuje dawnych prognoz, więc odtwarzamy ją
    # z zapisanego zachmurzenia encji pogody – tak samo, jak liczymy prognozę na jutro.
    # NIGDY nie wstawiamy tu rzeczywistej produkcji (test prognozy oceniałby sam siebie).
    cloud_rows = [(t, float(v)) for t, v in D.to_local(
        client.attribute_history(E.weather, "cloud_coverage", h_start.replace(tzinfo=tz), now.replace(tzinfo=tz)), tz)
        if isinstance(v, (int, float))]
    cloud_days = 0.0
    if cloud_rows:
        first = cloud_rows[0][0]
        cl = D.slot_mean(cloud_rows, starts, D.TYPICAL_CLOUD_PCT)
        cl = np.where([s >= first for s in starts], cl, D.TYPICAL_CLOUD_PCT)
        cloud_days = (slot_now - max(first, h_start)).total_seconds() / 86400
    else:
        cl = np.full(len(starts), D.TYPICAL_CLOUD_PCT)
    pv_fc_hist = clear_hist * k * np.array([D.cloud_factor(c) for c in cl])
    # Korekta ML prognozy PV tylko gdy jest dość historii zachmurzenia (inaczej uczyłaby się na zgadywankach).
    solar_fix_ok = cloud_days >= MIN_CLOUD_DAYS
    if not solar_fix_ok:
        warn.append(("w.cloud_hist", {"have": int(round(cloud_days)), "need": MIN_CLOUD_DAYS}))
    recs = D.build_records(starts, load, pv, temps, pv_fc_hist)
    from .capacity import szczyt_domu
    szczyt_w = szczyt_domu(house)                          # największe zużycie tego domu: zapas na bezpieczniku, gdy odczyty staną

    # ---- 2. prognozy: pogoda i PV na 3 dni
    hourly = D.parse_hourly(client.forecasts(E.weather, "hourly"), tz)
    daily = D.parse_daily_temps(client.forecasts(E.weather, "daily"))
    fut_starts = [slot_now + i * D.SLOT for i in range(FUTURE_SLOTS)]
    temp_fc = np.array([D.at_hour(hourly, t, "temp_c", float(temps[-1])) for t in fut_starts])
    states = client.states()
    bez_cen = cfg.tariff
    # Taryfa Octopus (Agile): podmień ceny na prawdziwe półgodzinne z integracji (dziś + jutro) – tylko odczyt.
    if getattr(cfg, "tariff_source", "custom") == "octopus":
        from . import octopus as OCT
        from .sterowniki import registry as _registry
        cfg = OCT.apply(cfg, states, _registry(client))
    if getattr(cfg, "tariff_source", "custom") == "plan":           # strefy i ceny z integracji taryfy (Energy Hub Poland)
        from . import ceny as CN
        from .sterowniki import registry as _registry
        cfg = CN.apply_plan(cfg, client, _registry(client), states)
    if getattr(cfg, "tariff_source", "custom") == "encja":          # ceny z encji (RCE, ENTSO-e, Nord Pool…) – tylko odczyt
        from . import ceny as CN
        cfg = CN.apply(cfg, states)
    ceny_brak = False
    if getattr(cfg, "tariff_source", "custom") in ("octopus", "encja", "plan") and (
            cfg.tariff is bez_cen or (cfg.tariff.is_half_hourly and slot_now.strftime("%Y-%m-%dT%H:%M") not in dict(cfg.tariff.half_hourly))):
        # integracja nic nie podała albo podaje tylko minione ceny
        from . import ceny as CN
        zn, do_planu, pewna = CN.zapas(bez_cen, prices or {}, now)
        if do_planu is None:
            raise LiveError("e.no_prices")
        ceny_brak = True
        warn.append(("w.no_prices" if bez_cen.import_rates else "w.no_prices_avg", {}))
        cfg = replace(cfg, tariff=do_planu)
        if sell and not pewna and not bez_cen.import_rates:                        # po średniej cenie nie sprzedajemy
            sell = {**sell, "aktywna": False}
    znana = zn if ceny_brak else cfg.tariff                 # prawdziwe ceny: tylko te zapisujemy i na nich porównujemy taryfy
    ceny_pr = None
    if getattr(cfg, "price_forecast", False):              # do ogłoszenia cen na jutro plan liczy z prognozą z minionych tygodni
        from ..holidays_uk import is_day_off
        from . import cena_prognoza as CP
        tar_pr, ceny_pr = CP.uzupelnij(cfg.tariff, prices or {}, now, lambda d: is_day_off(d, cfg.tariff.holidays))
        cfg = replace(cfg, tariff=tar_pr)
    from . import burza as BZ                              # zapas przed burzą (MeteoAlarm) i dodatki Octopus – tylko gdy użytkownik je dodał
    from . import octopus_dod as OD
    cfg, octo = OD.zastosuj(cfg, devices, states, tz, now)
    if octo is not None:
        octo["zapisze"] = OD.sam_zapisze(devices, (car or {}).get("control"))
    storm = BZ.ostrzezenie(devices, states, tz, now)
    # minimalny poziom baterii prosto z falownika (gdy podłączony) – plan i falownik nigdy się nie rozjadą
    min_inv = inverter_min_pct(E.inverter or {}, states)
    if min_inv is not None and abs(min_inv - getattr(cfg, "battery_min_pct", 20.0)) >= 0.5:
        cfg = replace(cfg, battery_min_pct=min_inv)
    k_sky = k

    def sky(t):      # prognoza bez żadnej integracji: model słońca nad Twoim dachem × zachmurzenie z pogody
        return D.clear_sky_kwh(t, tz, lat, lon, cfg.pv_kwp) * k_sky * D.cloud_factor(
            D.at_hour(hourly, t, "cloud_pct", D.TYPICAL_CLOUD_PCT))

    def shape(day):  # kształt dnia – dla czujników, które podają tylko sumę kWh na dzień
        d0 = datetime.combine(day, datetime.min.time())
        return {d0 + i * D.SLOT: sky(d0 + i * D.SLOT) for i in range(D.SLOTS_PER_DAY)}

    from .sterowniki import registry as _reg
    reader = PV.Reader(client, states, tz, shape, now.date(), _reg(client))
    main_ents = {0: E.solcast_today, 1: E.solcast_tomorrow, 2: E.solcast_day3}
    # Słońce liczą TYLKO prognozy dodane w Urządzeniach; eManager nie szuka ich sam w HA. Zachmurzenie z pogody nie miesza się z nimi i nie zastępuje
    # ich po cichu; zostaje wyłącznie dla domów, w których nie dodano żadnej prognozy słońca.
    sources = PV.gather(reader, main_ents, E.pv_sources, archive or {}, fut_starts)
    for s in sources:
        warn.extend(("w.solcast_missing", {"entity": e}) for e in s.missing)
    external = bool(sources)
    if not external:
        sources = [PV.PVSource("chmury", "chmury", {t: (sky(t), None, None) for t in fut_starts})]
    elif PV.uncovered(sources, {t: D.clear_sky_kwh(t, tz, lat, lon, cfg.pv_kwp) * k_sky for t in fut_starts[:48]}):
        warn.append(("w.no_solar_data", {}))          # plan liczy te godziny bez słońca (bezpiecznie: więcej z taniej nocy)
    czyste = lambda d: sum(D.clear_sky_kwh(datetime.combine(d, datetime.min.time()) + i * D.SLOT, tz, lat, lon, cfg.pv_kwp) for i in range(D.SLOTS_PER_DAY))  # noqa: E731
    dni_dalej = [now.date() + timedelta(days=i) for i in (1, 2)]
    dalej = [max(sum(v[0] for t, v in s.slots.items() if t.date() == dz) for s in sources) / max(0.1, czyste(dz)) for dz in dni_dalej]
    encje = {"glowna": E.solcast_tomorrow or E.solcast_today, **{x["id"]: x.get("jutro") or x.get("dzis") for x in E.pv_sources or ()}}
    learned = learn(archive or {}, surowy_dom, now, [s.id for s in sources], past=past, full=czyste, kwp=cfg.pv_kwp,
                    ents={i: e for i, e in encje.items() if e}, ahead=dalej)                  # czego nauczył się na własnych błędach
    if past_lost:
        warn.append(("w.learn_lost", {}))
    pv_fc, pv_p10, pv_p90, pv_used = PV.combine(sources, learned.pv_mode, fut_starts)
    if external:      # historia zachmurzenia nie ma znaczenia, gdy słońce liczy Solcast / inna integracja
        warn[:] = [w for w in warn if w[0] != "w.cloud_hist"]
    if not external:
        warn.append(("w.no_solcast", {}))
    else:
        # Korekta ML uczona jest na dawnych prognozach Z ZACHMURZENIA (HA nie przechowuje dawnych prognoz
        # z integracji) – nie wolno jej stosować do Solcast i innych. Te kalibruje warstwa nauki (archiwum),
        # osobno dla każdego źródła.
        solar_fix_ok = False
    src_vals = [{s.id: s.slots[t][0] for s in sources if t in s.slots} for t in fut_starts[:48]]
    future = D.build_records(fut_starts, np.zeros(FUTURE_SLOTS), np.array(pv_fc), temp_fc, np.array(pv_fc))

    # ---- 3. olej (jeśli jest czujnik)
    oil_days = []
    if E.oil_litres:
        by_day = {}
        for s, tv in zip(starts, temps):
            by_day.setdefault(s.date(), []).append(tv)
        oil_hist = client.history([E.oil_litres], starts[0].replace(tzinfo=tz) - timedelta(days=1),
                                  now.replace(tzinfo=tz))      # olej zmienia się rzadko – mało danych
        oil_days = D.oil_days_from_history(D.to_local(oil_hist[E.oil_litres], tz),
                                           {d: float(np.mean(v)) for d, v in by_day.items()})

    # ---- 4. nauka prognoz (test na ostatnich 7 dniach, ML tylko gdy wyraźnie lepsze)
    fm = ForecastManager("ml")
    fm.train(recs, oil_days if len(oil_days) >= 10 else _neutral_oil(recs), allow_solar_fix=solar_fix_ok)
    fc = fm.slots(recs, future, temp_fc, cfg.tariff)
    lo, _, hi = fm.load_band(recs, future, temp_fc)
    # surowa prognoza (przed korektami) – archiwum do nauki; korekty liczone zawsze względem niej
    raw_fc = [(s.start, float(s.pv_kwh), float(s.load_kwh), pv_p10[i], pv_p90[i], src_vals[i]) for i, s in enumerate(fc[:48])]
    # ---- 4b. korekty z nauki na własnych błędach
    # Ile słońca zapowiada prognoza na każdy dzień planu wobec czystego nieba: dzień słoneczny i pochmurny mają osobną naukę.
    # Dzień, który już trwa, to prognoza na resztę dnia i zmierzony początek; ostatni, urwany dzień planu porównujemy tylko z jego godzinami.
    udzial, dni_fc = {}, [s.start.date() for s in fc]
    for dz in set(dni_fc):
        ma = {s.start: float(s.pv_kwh) for s in fc if s.start.date() == dz}
        if dz == now.date():
            ma = {t: p for t, _, p in actual if t.date() == dz and p is not None and t not in ma} | ma
        niebo = sum(D.clear_sky_kwh(t, tz, lat, lon, cfg.pv_kwp) for t in ma) * (learned.pv_best or 0)
        udzial[dz] = sum(ma.values()) / niebo if niebo > 0.2 else None
    if learned.pv_k < 1 or learned.pv_k_dark < 1 or learned.load_active:
        sts = [s.start for s in fc]
        zu = correct_load(np.array([s.load_kwh for s in fc]), sts, learned)
        shift = zu - np.array([s.load_kwh for s in fc])
        ks = [learned.pv_scale(udzial[dz]) for dz in dni_fc]
        fc = [replace(s, pv_kwh=s.pv_kwh * k, load_kwh=float(z)) for s, z, k in zip(fc, zu, ks)]
        pv_p10 = [None if v is None else v * k for v, k in zip(pv_p10, ks)]
        pv_p90 = [None if v is None else v * k for v, k in zip(pv_p90, ks)]
        lo = np.maximum(0.0, np.asarray(lo) + shift[:len(lo)])
        hi = np.maximum(lo, np.asarray(hi) + shift[:len(hi)])
    # ---- 4c. zamiary: podczas wyjazdu dom zużywa mało, a zaplanowana zmywarka przesuwa zużycie na swoją godzinę
    for dod in (ZM.prognoza_wyjazdu(zam, fc, pusty), ZM.dolicz_zlecenia(zam, fc, measured)):
        if dod.any():
            fc = [replace(s, load_kwh=max(0.02, float(s.load_kwh + x))) for s, x in zip(fc, dod)]
            lo = np.maximum(0.0, np.asarray(lo) + dod[:len(lo)])
            hi = np.maximum(lo, np.asarray(hi) + dod[:len(hi)])
    fc = OD.bonusy(fc, octo)
    from . import wezwania as WZ
    fc = WZ.bonusy(fc, axle)                              # płatne wezwanie sieci: dopłata za prąd oddany w jego godzinach
    pv_day = sum(s.pv_kwh for s in fc[:48]) or 0.1
    solar_err = fm.accuracy["solar"].mae * 48 / pv_day

    # ---- 5. stan teraz + ustawienia falownika
    soc_pct = D.pct(states.get(E.soc, {}).get("state"))
    if soc_pct is None:
        raise LiveError("e.no_soc", entity=E.soc)
    adapter = ReadOnlyHAAdapter(E.inverter, cfg.cheap_window, user_amps=user_amps, selling=bool((sell or {}).get("trwa")))
    adapter.read(states)
    state_now = adapter.current_state(now)

    # Na ile dni starczy oleju: od 10 dni historii – model stopniodni (pogoda z prognozy),
    # od 3 dni – średnie dzienne zużycie; wcześniej „zbieram dane”.
    oil_left, oil_now = None, None
    if E.oil_litres:
        oil_now = D._num(states.get(E.oil_litres, {}).get("state"))
        if oil_now is not None and len(oil_days) >= 10:
            oil_left = fm.oil.days_remaining(oil_now, daily or [float(np.mean(temp_fc))])
        elif oil_now is not None and len(oil_days) >= 3:
            avg = float(np.mean([d.litres for d in oil_days]))
            oil_left = oil_now / avg if avg > 0.1 else None

    # ---- 6. mózg: kandydaci × scenariusze → decyzja
    # limity BMS (0.12.1): gdy bateria pozwala TERAZ na mniej niż falownik (zimno), plan liczy z mniejszym
    soc_hist, inv_changes, capacity, meter, taper, moc_w, own_w = _history_extras(client, cfg, tz, starts, now, cache_path, pv, load)
    cfg = replace(cfg, battery_taper=taper, battery_moc_w=moc_w)              # prawie pełna bateria ładuje się wolniej – tak, jak naprawdę było ostatnimi nocami
    lim_bat, lim_site = power_limits(cfg)                  # limity mocy z ustawień (puste = Solis RHI-3K)
    volts = D._num((states.get((E.inverter or {}).get("napiecie_baterii") or "") or {}).get("state"))
    from .drivers import controller as _ctl
    from .moc import limits as _moc_limits
    own = _ctl(getattr(cfg, "inverter_brand", None)) is not None      # GivEnergy, Deye, Huawei…: moc z ich własnych ustawień
    m_bat, m_site = _moc_limits(moc or [], volts, getattr(cfg, "charge_w", None), getattr(cfg, "discharge_w", None)) if own else ({}, {})
    lim_bat.update(m_bat)
    lim_site.update(m_site)
    bms = bms_limits_w(E.inverter or {}, states, D._num(states.get(E.soc, {}).get("state")), BatterySpec(**lim_bat))
    # prądy ustawione w falowniku (karta „Prąd baterii” albo sam falownik): plan liczy z mocą, jaką naprawdę dadzą
    a_bat, a_site = ({}, {}) if own else amp_limits(adapter.view, volts)
    lim_site.update(a_site)
    if a_bat.get("max_discharge_w", 1e9) < {**BatterySpec().__dict__, **lim_bat, **bms}["max_discharge_w"]:
        lim_bat["max_discharge_w"] = a_bat["max_discharge_w"]
        bms.pop("max_discharge_w", None)
    # ładowanie z sieci idzie przez falownik: nie da więcej niż on, choćby prąd i bateria pozwalały (tylko gdy moc podano)
    grid_max = getattr(cfg, "grid_charge_max_w", None) or getattr(cfg, "inverter_ac_w", None)
    if grid_max:
        lim_site["tou_charge_w"] = min(lim_site.get("tou_charge_w") or 1e9, float(grid_max))
    if getattr(cfg, "drugie", ()):                         # drugi falownik: moce się dodają
        d_bat, d_site = FA.moce(cfg, states)
        one = {**BatterySpec().__dict__, **lim_bat, **bms}
        lim_site["tou_charge_w"] = min(one["max_charge_w"], lim_site.get("tou_charge_w") or 1e9) + d_site.pop("tou_charge_w")
        if getattr(cfg, "export_limit_w", None):           # limit oddawania wpisano dla całego przyłącza
            d_site.pop("export_limit_w")
        lim_bat.update({k: one[k] + v for k, v in d_bat.items()})
        for k in d_bat:
            bms.pop(k, None)
        lim_site.update({k: (lim_site.get(k) or getattr(SiteSpec, k)) + v for k, v in d_site.items()})
    site = SiteSpec(battery=BatterySpec(capacity_kwh=cfg.battery_kwh, reserve_pct=getattr(cfg, "battery_min_pct", 20.0),
                                        wear_p_per_kwh=wear_p_per_kwh(cfg), **_eff(cfg), **{**lim_bat, **bms}),
                    **lim_site)
    from . import okna as OK                               # taryfa z kilkoma tanimi porami: okno w falowniku jedzie za planem
    wymogi = ZM.zyczenia(zam, fc[:HORIZON_SLOTS], cfg.battery_kwh)
    jedno = not own and all((E.inverter or {}).get(r) for r in OK.ROLE)      # jedno okno ładowania: zapas trzyma się tylko w nim, czyli przy pełnej baterii
    zapas = BZ.zyczenia(storm, fc[:HORIZON_SLOTS], cfg.battery_kwh, jedno)
    wymogi += zapas
    if storm:
        storm["zapas"] = 100 if jedno else storm["zapas"]
    from . import pamiec as PA                             # pamięć falownika: czy wolno teraz pisać kilka razy na dobę
    ctl, ceny_48 = (car or {}).get("control"), [(s.start, s.import_p) for s in fc[:HORIZON_SLOTS]]
    kilka, wolno = OK.wiele(ceny_48, cfg.cheap_window), PA.wiecej(cfg, ctl, (car or {}).get("zapisy_dzis", 0), now)
    pauza = PA.pauza(ctl, now)                              # po wykrytej pętli nic nie rusza zwykłych godzin, także życzenia
    # dodatkowe tanie godziny Octopusa użytkownik włączył sam i zdarzają się rzadko: wolno je wykorzystać także przy ochronie pamięci
    dodatkowe = bool(octo and octo.get("tanie")) and PA.dodatkowe(ctl, (car or {}).get("zapisy_dzis", 0))
    zyczy = not pauza and (ZM.poza_oknem(wymogi, cfg.cheap_window) or dodatkowe)
    toczone = OK.toczy(cfg, ctl, ceny_48, zyczy, wolno)
    steruje = (ctl or {}).get("tryb") in ("sterowanie", "proba") and ((ctl or {}).get("urzadzenia") or {}).get("falownik")
    kara = adapter.extra_entry_penalty
    if steruje and kilka and not wolno and not zyczy:      # chronimy pamięć: ładowanie zostaje w taniej porze taryfy
        kara = lambda s, st: 1000.0 if st is BatteryState.CHARGE and not in_window(s.start.time(), *cfg.cheap_window) else 0.0      # noqa: E731
    # Falowniki z własnym sterownikiem też ładują tylko w godzinach z planu, a potem bateria zasila dom, także w taniej porze.
    # Przy kilku tanich porach plan ma więc te same zasady co przy przestawianym oknie, a nie zasady okna, które stoi w miejscu.
    za_planem = toczone or bool(own and steruje and kilka and wolno)
    czesto = za_planem and not wymogi and PA.czesto(ctl)    # zapisów nie trzeba oszczędzać → plan odporny na pomyłki prognozy (odporny.py); przy życzeniu działa zwykły plan, a z małą karą dobijałby pełną baterię co chwilę
    pcfg = OK.plan_cfg(czesto, requirements=wymogi) if za_planem else \
        PlannerConfig(normal_blocks_discharge=adapter.normal_blocks_discharge,
                      export_allowed=lambda s: False,         # sprzedaż tylko wtedy, gdy eManager naprawdę ją wykona (niżej)
                      extra_entry_penalty=kara, requirements=wymogi)
    # ciepła woda liczy się tylko tam, gdzie jest grzałka na nadwyżkę słońca. eManager nie włącza jej na prąd z sieci,
    # więc plan też tego nie zakłada: czego nie da słońce, to olej (gdy dom go ma) albo najtańszy prąd.
    heater = any(x.get("kategoria") == "ciepla_woda" and (x.get("encje") or {}).get("tryb_pracy") for x in devices or [])
    from . import eddi as _ED                              # Komfort wody dogrzewa ją z sieci w tanim oknie
    hw = HotWaterSpec(daily_need_kwh=HotWaterSpec.daily_need_kwh if heater else 0.0, oil_price_per_litre=cfg.oil_price_per_litre, from_grid=_ED.dogrzewa(_ED.eddi_device(devices or []), (car or {}).get("control") or {}),
                      other_p=None if E.oil_litres else min(s.import_p for s in fc[:48]), skip_days=ZM.dni_bez_wody(zam))
    from . import woda as WO                               # gorący zbiornik nie przyjmie więcej słońca
    woda_kwh = WO.zmiesci(_ED.eddi_device(devices or []), states, (car or {}).get("eddi"), now) if heater else 0.0
    hw = replace(hw, room_kwh=woda_kwh if heater else None)
    risk = cfg.risk if cfg.risk != "auto" else (risk_auto or "balanced")
    brain = Brain(site, pcfg, hw, risk=risk)
    brain.last_key, brain.last_level = previous, previous_level
    if za_planem:                                          # ładowanie i tak się przestawia, a drobnych zmian pilnuje zapisy.settle
        brain.SWITCH_COST_P, brain.moving, brain.odporny = OK.ZMIANA_P, True, czesto
        from . import sterowniki as SW
        brain.stanie = czesto and SW.stoi_na_celu(client, getattr(cfg, "inverter_brand", None), devices or [], states)
    if adapter.view.charge_start is not None and adapter.view.charge_end is not None:
        # okno ładowania z falownika → mózg liczy też opcję „wcześniej z baterii” (krótsze okno)
        brain.tou_window = adapter.view.window(cfg.cheap_window)
    # Wariant pochmurny i słoneczny: pasmo źródła (np. P10/P90 z Solcast), a gdy eManager ma dość własnych dni tego rodzaju
    # (słonecznych albo pochmurnych) – rozrzut z prawdziwych pomiarów.
    brain.pv_spread = None
    band = learned.band(dni_fc[:HORIZON_SLOTS], [float(s.pv_kwh) for s in fc[:HORIZON_SLOTS]], pv_p10[:HORIZON_SLOTS], pv_p90[:HORIZON_SLOTS],
                        float(solar_err), udzial)
    if band:
        brain.pv_band = band
    # Dwa RÓŻNE okna: tanie okno z TARYFY (noc, karta „Dziś w nocy”, raport ładowania, cieniowanie wykresu)
    # i okno TOU ustawione w FALOWNIKU (co falownik zrobi przy obecnych ustawieniach). Gdy użytkownik
    # przestawi TOU np. na 09:00–10:00, noc i tak jest 01:00–08:00 – a „obecne ustawienia” ładują o 9.
    win = cfg.cheap_window
    inv_win = adapter.view.window(cfg.cheap_window)
    # „obecne ustawienia” ładują z sieci tylko w oknie TOU I przy prądzie TOU > 0 (0 A = brak ładowania z sieci)
    inv_charges = adapter.view.charge_a is None or adapter.view.charge_a > 0
    inv_open = lambda s: inv_charges and in_window(s.start.time(), *inv_win)
    soc_kwh = cfg.battery_kwh * soc_pct / 100
    if axle and axle.get("liczy"):                         # wezwanie: w jego godzinach bateria oddaje prąd do sieci, do własnej granicy
        dno, zwykle = cfg.battery_kwh * axle["dno"] / 100, brain.cfg.export_allowed
        brain.cfg = replace(brain.cfg, export_allowed=lambda s: WZ.czesc(axle, s.start) > 0 or bool(zwykle and zwykle(s)),
                            export_floor=lambda s: dno if WZ.czesc(axle, s.start) > 0 else None)
    sale, with_sale = _sale_plan(brain, fc[:HORIZON_SLOTS], soc_kwh, state_now, cfg, adapter, sell, za_planem)
    if with_sale is not None and sell.get("aktywna") and (sale["zysk_p"] >= SALE_MIN_P or sell.get("trwa")):
        brain.cfg = with_sale
    d = brain.decide(fc[:HORIZON_SLOTS], lo[:HORIZON_SLOTS], hi[:HORIZON_SLOTS], solar_err,
                     soc_kwh, state_now, inv_open, oil_left)
    plans = d.chosen.plan
    if sale is not None and sell.get("aktywna"):           # wykonujemy dokładnie to, co jest w wybranym planie
        from .sprzedaz import blocks
        sale["bloki"] = blocks(plans, site, sale["min_soc"])
    intent = intent_from_plan(plans, cfg.battery_kwh)
    # Gdy najlepsze są obecne ustawienia, z definicji nic nie trzeba zmieniać.
    changes = adapter.describe(now, intent, soc_pct)        # tylko zapisy, które coś zmieniają
    avoided = list(adapter.avoided)
    # Przerwa w środku okna TOU („teraz nie ładuj, dokończ później w tym samym oknie”) przy stałej cenie w oknie
    # nic nie daje, a kosztuje 2 zapisy (0 A teraz, pełny prąd później) – i powodowała przełączanie 0 ↔ pełny prąd
    # co przebieg (16 gru: kilkanaście zapisów). Wtedy NIE przerywamy: kolejność ładowania w oknie nie zmienia kosztu.
    if any(c.what == "chg.tou_zero" for c in changes) and _resumes_in_window(plans, now, inv_win):
        changes = [c for c in changes if c.what != "chg.tou_zero"]
        avoided.append("skip.pause_in_window")
    # Zmiana warta mniej niż MIN_WORTH_P (48 h) to tylko zużycie pamięci falownika i uwagi użytkownika –
    # traktujemy wtedy obecne ustawienia jak dobre (np. dobicie baterii z 98% do 100% za 3 p).
    by_key = {e.key: e for e in d.evaluations}
    worth = (by_key["current_settings"].expected - by_key[d.chosen.key].expected) if "current_settings" in by_key else None
    wish = "current_settings" in by_key and by_key["current_settings"].short_p > by_key[d.chosen.key].short_p + 1   # życzenie użytkownika: liczy się, choć kosztuje
    small = worth is not None and worth < MIN_WORTH_P and not wish and not d.must      # d.must: zapas wybranego podejścia do ryzyka też się liczy, choć kosztuje
    if d.chosen.key == "current_settings" or small:
        changes = [c for c in changes if c.what == "chg.discharge_restore"]
    # doradca: co ustawić ZAWCZASU, przed najbliższym ładowaniem (o 01:00 użytkownik śpi)
    ahead_at, ahead, later = None, [], None
    from .pilnuj import CHANGE_KEY
    theirs = lambda c: CHANGE_KEY.get(c.what) in outside      # noqa: E731 – ustawienie zmienione poza eManager
    if d.chosen.key != "current_settings" and not small and not toczone:
        ahead_at, ahead = adapter.ahead(now, plans, cfg.battery_kwh)
        more, more_at = _after_window(adapter, brain, cfg, fc, lo, hi, solar_err, soc_kwh, soc_pct, state_now, oil_left, now, ahead)
        if more:
            ahead += more                             # prąd trzeba zmienić RAZEM z oknem
            ahead_at = min(x for x in (ahead_at, more_at) if x is not None)
        # zmiana na następną noc (np. o 01:10 – „przed jutrzejszą 01:00”) jeszcze nie teraz: na kartę trafia,
        # gdy do terminu zostaje ≤ AHEAD_SHOW_H, a wieczorne powiadomienie i tak przypomni o niej przed nocą
        # 0 A eManager zapisuje sam dopiero tuż przed tanim prądem, na najświeższej prognozie. Do tego czasu w falowniku zostaje zwykły prąd,
        # więc po awarii albo zmianie pogody bateria się naładuje. 31.12.2026 o 11:06 wpisał 0 A na 14 godzin naprzód.
        need = [c for c in ahead if c.needed]
        lead = max(ZERO_LEAD_H, (2 * every_min + 5) / 60) if steruje and need and all(c.what == "chg.tou_zero" for c in need) else AHEAD_SHOW_H
        if ahead_at is None or ahead_at > now + timedelta(hours=lead):
            if ahead_at is not None and any(c.needed and not theirs(c) for c in ahead):
                later = {"od": ahead_at - timedelta(hours=lead), "czas": ahead_at, "zmiany": [c for c in ahead if c.needed and not theirs(c)]}
            ahead = [c for c in ahead if theirs(c)]           # zmienione poza eManager (też przez pomyłkę) – nie czekamy
        if any(c.what == "chg.window" and c.needed for c in changes):
            # okno potrzebne JUŻ TERAZ (ładowanie trwa poza oknem) – w tanim oknie to całe tanie okno,
            # więc obejmie też następną noc; rada „zawczasu” o oknie byłaby powtórzeniem
            ahead = [c for c in ahead if c.what != "chg.window"]
        elif any(c.what == "chg.window" for c in ahead):
            # zmiana okna załatwia też to, co describe() chciał zrobić teraz prądem (np. 0 A w drogim oknie
            # 23:00–07:00) – jedna spójna rada zamiast „0 A teraz, a o 01:00 z powrotem pełny prąd”
            changes = [c for c in changes if c.what not in ("chg.tou_zero", "chg.tou_current")]
        now_what = {c.what for c in changes if c.needed}
        ahead = [c for c in ahead if c.needed and c.what not in now_what]
        ahead_at = ahead_at if ahead else None
    # „Wcześniej z baterii”: koniec okna ładowania zaraz po naładowaniu (np. pełna bateria o 6:00 zasila dom
    # do 8:00) – tylko gdy mózg policzył, że to taniej. W oknie teraz → zmiana na teraz; inaczej → przed oknem.
    def early_change(c):
        v = adapter.view
        return PlannedChange("chg.window", (E.inverter or {}).get("ladowanie_start_godzina"),
                             _w(v.charge_start, v.charge_end), _w(*c.window))
    if d.chosen.key == "plan_early" and not small:
        ech = early_change(d.chosen)
        if ech.needed:
            if in_window(now.time(), *inv_win):
                # wcześniejszy koniec okna sam kończy ładowanie z sieci – 0 A byłoby drugim, zbędnym zapisem
                changes = [c for c in changes if c.what not in ("chg.window", "chg.tou_zero")] + [ech]
            else:
                st = datetime.combine(now.date(), inv_win[0])
                st = st if st > now else st + timedelta(days=1)
                # okno zmienione poza eManager na inne niż tanie okno – poprawiamy bez czekania, jak wyżej
                odd = "okno" in outside and inv_win != tuple(win)
                if st > now + timedelta(hours=AHEAD_SHOW_H) and not odd:
                    later = {"od": st - timedelta(hours=AHEAD_SHOW_H), "czas": st, "zmiany": [ech]}
                else:
                    ahead = [c for c in ahead if c.what != "chg.window"] + [ech]
                    ahead_at = min(x for x in (ahead_at, st) if x is not None)
    if toczone:                                            # godziny wpisuje co minutę sterownik (sterowniki.step) – nie ma czego doradzać
        changes, ahead, ahead_at, later = [c for c in changes if c.what == "chg.discharge_restore"], [], None, None
    # Każda porównana opcja: co trzeba by ustawić w falowniku, żeby z niej skorzystać, i jak naładowana będzie
    # bateria po nocy – żeby użytkownik mógł świadomie wybrać inną opcję i zrobić to sam.
    options_how, typical = {}, next(sc for sc in d.scenarios if sc.key == "expected").slots
    for c in d.candidates:
        if c.key == d.chosen.key:
            ch = changes
        elif c.key == "current_settings":
            ch = []
        else:
            ch = [x for x in adapter.describe(now, intent_from_plan(c.plan, cfg.battery_kwh), soc_pct) if x.needed]
            if c.key == "plan_early" and early_change(c).needed:
                ch = [x for x in ch if x.what != "chg.window"] + [early_change(c)]
        options_how[c.key] = {"zmiany": [(x.what, x.current, x.wanted) for x in ch],
                              "noc_proc": _morning_pct(brain, c, typical, soc_kwh, state_now, cfg.battery_kwh, lambda s: in_window(s.start.time(), *win))}
    # trzy podejścia obok siebie: poziom rano i to, co trzeba by ustawić, gdyby użytkownik wybrał inne
    podejscia = {}
    for m, (c, _, _) in d.modes.items():
        mine = c is d.chosen
        ch = changes if mine else [] if c.key == "current_settings" else [x for x in adapter.describe(now, intent_from_plan(c.plan, cfg.battery_kwh), soc_pct) if x.needed]
        podejscia[m] = {"zmiany": [(x.what, x.current, x.wanted) for x in ch if x.needed],
                        "noc_proc": _morning_pct(brain, c, typical, soc_kwh, state_now, cfg.battery_kwh, lambda s: in_window(s.start.time(), *win))}
    upcoming = _first_difference(brain, d, soc_kwh, state_now, inv_open,
                                 now, cfg.battery_kwh, cfg.lang)

    # ciepła woda na dziś: skąd grzać (słońce / sieć / olej)
    hw_plans = [replace(p) for p in plans[:48]]
    plan_hot_water(hw_plans, hw)
    heat = {}
    for p in hw_plans:
        if p.heat_kwh:
            heat[p.heat_source.value] = heat.get(p.heat_source.value, 0.0) + p.heat_kwh

    by = {e.key: e for e in d.evaluations}
    savings = None
    if "current_settings" in by:
        savings = by["current_settings"].expected - by[d.chosen.key].expected

    # metody prognoz jako klucze i18n (tekst w obu językach: i18n „m.*”)
    acc = fm.accuracy
    methods = {
        "load": ("m.load_ml" if acc["load"].name == "ml" else "m.load_avg", acc["load"].mae, acc["load"].unit),
        "solar": (_sources_label(sources, pv_used), learned.pv_mae, "kWh") if external else
                 ("m.solar_cloud" + ("_ml" if acc["solar"].name == "ml" else ""), acc["solar"].mae, acc["solar"].unit),
        "oil": (("m.oil_dd" if acc["oil"].name == "ml" else "m.oil_avg"), acc["oil"].mae, acc["oil"].unit)
               if oil_left is not None else ("m.oil_none", 0.0, ""),
    }
    exp = next(sc for sc in d.scenarios if sc.key == "expected")
    played, _ = brain.follow(d.chosen, exp.slots, soc_kwh, state_now)
    night = _night_decision(played, d, cfg.battery_kwh, lambda s: in_window(s.start.time(), *win), band)
    # czy bateria zdąży się naładować w tanim oknie – z mocą ładowania zmierzoną w ostatnich nocach
    top_kw = float(lim_bat.get("max_charge_w") or 3200) / 1000        # z falownika albo z ustawień tego domu; puste = 3,2 kW
    cap_kw = min(top_kw, (site.tou_charge_w or 1e9) / 1000)        # realny sufit ładowania (prąd TOU / ustawiona moc)
    report = _charge_report(cfg, soc_hist, soc_pct, slot_now, actual, win, cap_kw)
    if night is not None:
        night.update(_fill_check(night, cfg.battery_kwh, report.get("typowa_moc_kw"), cap_kw, taper))
        if night.get("zdazy"):                         # ta sama godzina co w zakładce Plan
            night["pelna_o"] = _full_at(played, night, cfg.battery_kwh) or night["pelna_o"]
        if adapter.view.charge_start is not None and adapter.view.charge_end is not None:     # co NAPRAWDĘ ustawione w falowniku
            night["falownik_okno"] = [f"{x:%H:%M}" for x in (adapter.view.charge_start, adapter.view.charge_end)]
            night["falownik_laduje"] = inv_charges
    today_cost = _today_cost(cfg, site, actual, soc_hist, soc_pct, slot_now, played, meter)
    zam_view, zam = _intents_view(ZM, zam, brain, d, exp.slots, soc_kwh, state_now, played, cfg.battery_kwh, now, measured)
    from . import autoplan as AP                           # auto: godziny i koszt na tle gotowego planu domu
    from .ev import auta
    prows = [
        {"t": p.slot.start.strftime("%Y-%m-%dT%H:%M"), "cena": p.slot.import_p + p.slot.bonus_p, "cena_eks": p.slot.export_p + p.slot.bonus_p + p.slot.bonus_eks_p, "tanie": in_window(p.slot.start.time(), *win),
         "import": p.import_kwh, "eksport": p.export_kwh, "stan": shown_state(p),
         "bateria": 100 * max(p.soc_start_kwh, p.soc_end_kwh) / cfg.battery_kwh} for p in played]
    auto_plan, auto_plany, arows = None, {}, prows
    for i, a in enumerate([] if car is None or (octo and octo["auto"]) else auta(devices or [])):       # każde następne auto widzi w planie prąd poprzednich
        ap = AP.policz(a, car["ev"] if not i else {**((car["ev"].get("auta") or {}).get(a["id"]) or {}), "trzyma": car["ev"].get("trzyma")}, car["control"], states, cfg, arows, now)
        if ap:
            ap["nazwa"] = a.get("nazwa")
            arows = [{**r, "import": r["import"] + ap["sloty"].get(r["t"], (0,))[0]} for r in arows]
            if i:
                auto_plany[a["id"]] = ap
            else:
                auto_plan = ap
    from . import pompaplan as PP                          # pompa: kiedy brać mniej, a kiedy zrobić zapas ciepła
    from .pompa_ster import pump_device
    pump_plan = None if car is None else PP.policz(prows, car["control"], bool(pump_device(devices or [], _reg(client))), now, float(getattr(cfg, "main_fuse_a", 0) or 0))
    from . import nadmiar as ND                            # słońce, które pójdzie do sieci: kiedy włączyć zmywarkę
    nadmiar = ND.policz(played, HotWaterSpec.daily_need_kwh if woda_kwh is None else woda_kwh, [auto_plan, *auto_plany.values()], now)
    for ap in (auto_plan, *auto_plany.values()):
        today_cost = AP.dolicz(today_cost, ap, slot_now.date())
    # Sterowanie grzałką (Eddi): prognoza jest „optymistyczna”, gdy bateria w planie dochodzi prawie do pełna
    # I zostaje nadwyżka słońca, którą plan i tak przeznaczył na wodę (inaczej poszłaby w eksport po ~10 p).
    peak_soc = max((p.soc_end_kwh for p in played[:48]), default=0.0)
    water_solar = round(heat.get("solar", 0.0), 1)
    water_ctrl = {"gate": bool(peak_soc >= cfg.battery_kwh * WATER_NEAR_FULL and water_solar >= WATER_MIN_KWH),
                  "near_full": round(100 * peak_soc / cfg.battery_kwh), "solar_kwh": water_solar,
                  "export_p": cfg.tariff.export_pence, "oil_p": round(HotWaterSpec(oil_price_per_litre=cfg.oil_price_per_litre).oil_pence_per_kwh_heat, 1)}
    res = LiveResult(now, soc_pct, state_now, d, intent, changes, methods,
                     float(sum(s.pv_kwh for s in fc[:48])), float(sum(s.load_kwh for s in fc[:48])),
                     oil_left, savings, heat_plan=heat, warnings=[tx(k, cfg.lang, **v) for k, v in warn],
                     next_change=next_change_text(upcoming, cfg.lang), next_change_data=upcoming, warning_keys=warn, avoided_writes=avoided,
                     ahead_at=ahead_at, ahead_changes=ahead, later=later if not (changes or ahead) else None,
                     inv_settings={"okno": _w(adapter.view.charge_start, adapter.view.charge_end),
                                   "prad_tou": adapter.view.charge_a, "max_rozl": adapter.view.max_discharge_a},
                     played=played, band_lo=[float(x) for x in lo[:HORIZON_SLOTS]],
                     band_hi=[float(x) for x in hi[:HORIZON_SLOTS]], actual=actual, cheap_window=win,
                     learned=learned, raw_fc=raw_fc, night=night, soc_hist=soc_hist, inv_changes=inv_changes,
                     risk_used=risk, solar_err=float(solar_err), pv_band=band,
                     pv_sources=_sources_info(sources, pv_used, learned), today_cost=today_cost, meter=meter or {},
                     oil_now=oil_now, oil_days_n=len(oil_days),
                     capacity_found=capacity, own_w=own_w, options_how=options_how, podejscia=podejscia, charge_report=report, min_inverter=min_inv,
                     inverter_view=inverter_view(cfg, E.inverter or {}, states, site, min_inv, bms, m_bat),
                     days_stats=_days_stats(cfg, site, actual, soc_hist, soc_pct, slot_now,
                                            sky=lambda t: D.clear_sky_kwh(t, tz, lat, lon, cfg.pv_kwp), meter=meter),
                     inverter_status=(states.get((E.inverter or {}).get("status_falownika") or "") or {}).get("state"),
                     dom_szczyt_w=szczyt_w, water_control=water_ctrl, heat_states=states, sale=sale, auto_plan=auto_plan, auto_plany=auto_plany, pump_plan=pump_plan, okna_toczone=toczone, za_planem=za_planem, czesto=czesto, stanie=brain.stanie, kilka_por=kilka and not (octo and octo.get("tanie")), okna_zyczenie=zyczy, taper=taper, moc_w=moc_w, octopus=octo, axle=WZ.z_planu(axle, played, cfg, wymogi), storm=storm, tariff=znana, price_fc=ceny_pr, intents=zam_view, intents_state=zam, obwody=obw, tz=tz, nadmiar=nadmiar,
                     osobno=osobno, polozenie=(lat, lon, str(tz)))
    if publish:
        _publish(client, cfg, res, mode)
    return res


def _intents_view(ZM, zam, brain, d, slots, soc_kwh, state, played, cap, now, measured) -> tuple[dict, dict]:
    """Zamiary do ekranu: czy bateria zdąży na godzinę i ile to kosztuje, najlepsze godziny dla zmywarki i pralki."""
    from ..brain import Candidate
    from ..planner import plan
    copy = lambda xs: [replace(p) for p in xs]                  # noqa: E731 – cost() dopisuje do planu ciepłą wodę
    ile = lambda x: brain.cost(copy(x), brain.hw)               # noqa: E731
    out = {"wyjazd": zam["wyjazd"], "pelna": None}
    if zam["pelna"]:
        t = ZM.pelna_na(zam, now)
        out["pelna"] = {**zam["pelna"], "na": t.strftime("%Y-%m-%dT%H:%M")}
        at = next((p for p in played if p.slot.start == ZM._half(t)), None)
        if at is not None and brain.cfg.requirements:
            keep, brain.cfg = brain.cfg, replace(brain.cfg, requirements=())
            try:
                bez, _ = brain.follow(Candidate("bez", plan(brain.site, slots, soc_kwh, brain.cfg, state)), slots, soc_kwh, state)
            finally:
                brain.cfg = keep
            out["pelna"].update(bedzie_proc=round(100 * at.soc_start_kwh / cap), koszt_p=round(max(0.0, ile(played) - ile(bez)), 1))

    # Plan stoi, zmienia się tylko dodatkowy prąd. Czego przez niego zabraknie w baterii na końcu, trzeba będzie włożyć z powrotem w taniej porze
    # (sam plan dołożyłby to najbliższej nocy) – tak samo liczy się powtórka minionych dni.
    refill = min(s.import_p for s in slots) / brain.site.battery.charge_eff

    def koszt(dodatek):
        x = [replace(s, load_kwh=s.load_kwh + float(v)) if v else s for s, v in zip(slots, dodatek)]
        q = brain.follow(d.chosen, x, soc_kwh, state)[0]
        return sum(p.cost_p + p.slot.bonus_p * p.import_kwh for p in q) - sum(p.slot.bonus_eks_p * p.export_kwh for p in q) - q[-1].soc_end_kwh * refill
    out["sprzety"], zam = ZM.podpowiedzi(zam, slots, koszt, [p.state.value for p in played], now, measured)
    return out, zam


SALE_MIN_P = 10.0        # sprzedaż z baterii musi dać co najmniej tyle na 48 h (jak apply.FLAP_MIN_P)


def _sale_plan(brain, slots, soc_kwh, state, cfg, adapter, sell: dict | None, toczone: bool = False):
    """Ile dałaby sprzedaż z baterii na typowy dzień → (podsumowanie do interfejsu, PlannerConfig ze sprzedażą)."""
    if not sell:
        return None, None
    from ..brain import Candidate
    from ..planner import plan
    from .sprzedaz import blocks
    floor = max(sell["min_soc"], getattr(cfg, "battery_min_pct", 0) or 0)
    win = cfg.cheap_window
    cheap = lambda s: win[0] != win[1] and in_window(s.start.time(), *win)      # noqa: E731 – jedna cena całą dobę = bez taniego okna
    if toczone:                                            # kilka tanich pór: tania jest cena, nie godzina z taryfy
        lo_p, hi_p = min(s.import_p for s in slots), max(s.import_p for s in slots)
        cheap = lambda s: s.import_p <= lo_p + 0.25 * (hi_p - lo_p)      # noqa: E731
    # w tanim oknie bateria się ładuje: sprzedaż w jego środku dzieliłaby ładowanie na dwie części (jedno okno w falowniku, więcej zapisów)
    wezwanie = brain.cfg.export_allowed                    # poza sprzedażą plan oddaje prąd tylko na wezwanie sieci
    on = replace(brain.cfg, export_allowed=lambda s: bool(wezwanie and wezwanie(s)) or (toczone or adapter.export_allowed(s)) and not cheap(s), export_floor_kwh=cfg.battery_kwh * floor / 100)
    plans, cost, keep = {}, {}, brain.cfg
    for key in ("nie", "tak"):
        c = on if key == "tak" else keep
        brain.cfg = c
        plans[key] = plan(brain.site, slots, soc_kwh, c, state)
        played, _ = brain.follow(Candidate(key, plans[key]), slots, soc_kwh, state)
        cost[key] = brain.cost(played, brain.hw) + brain.wear(played) + brain.short(played)
        if key == "nie":       # ładowanie: w tanim oknie albo tam, gdzie i tak jest w planie bez sprzedaży – nigdy drożej tylko po to, żeby sprzedać
            base = {p.slot.start for p in plans[key] if p.state is BatteryState.CHARGE}
            on = replace(on, charge_allowed=lambda s, base=base: s.start in base or cheap(s))
    brain.cfg = keep
    gain = round(cost["nie"] - cost["tak"], 1)
    found = blocks(plans["tak"], brain.site, floor)
    return {"tryb": sell["tryb"], "aktywna": sell["aktywna"], "min_soc": floor, "zysk_p": gain,
            "cena_max_p": round(max(s.export_p for s in slots), 2), "bloki": found if gain >= SALE_MIN_P else []}, on


def _night_target(plan, cap, window_open) -> int | None:
    """% baterii na koniec najbliższego taniego okna w danym planie (np. „do 45 %”)."""
    i = next((k for k, p in enumerate(plan) if window_open(p.slot)), None)
    if i is None:
        return None
    while i + 1 < len(plan) and window_open(plan[i + 1].slot):
        i += 1
    return round(100 * plan[i].soc_end_kwh / cap)


def _morning_pct(brain, cand, slots, soc_kwh, state_now, cap, window_open) -> int | None:
    """% baterii rano w porównanej opcji – z odegranego planu, bo „obecne ustawienia” i „bez ładowania z sieci”
    mają w planie poziomy skopiowane z innej opcji."""
    return _night_target(brain.follow(cand, slots, soc_kwh, state_now)[0], cap, window_open)


def _before(snap, cfg, now: datetime) -> tuple[str | None, float | None]:
    """Poprzedni plan i jego poziom baterii rano. Po zmianie podejścia do ryzyka nic: wybór liczy się od nowa, bez pierwszeństwa starego planu."""
    was = ((snap or {}).get("ryzyko") or {}).get("ustawienie")
    if was is not None and was != cfg.risk:
        return None, None
    return ((snap or {}).get("decyzja") or {}).get("klucz"), _planned_morning(snap, now)


def _planned_morning(snap, now: datetime) -> float | None:
    """Trwa tanie okno: do ilu (0..1) bateria miała dojść na jego koniec według poprzedniego planu. Poza oknem, bez planu albo ze starym planem None."""
    rows = [(datetime.fromisoformat(p["t"]).replace(tzinfo=None), p) for p in (snap or {}).get("plan") or []]
    i = next((k for k, (t, _) in enumerate(rows) if t <= now.replace(tzinfo=None) < t + timedelta(minutes=30)), None)
    if i is None or not rows[i][1].get("tanie"):
        return None
    while i + 1 < len(rows) and rows[i + 1][1].get("tanie"):
        i += 1
    v = rows[i][1].get("bateria")
    return None if v is None else v / 100


MIN_WORTH_P = 5.0        # poniżej tej korzyści (48 h, w pensach) nie proponujemy żadnej zmiany w falowniku
AHEAD_SHOW_H = 14        # zmianę „zawczasu” pokazujemy najwcześniej tyle godzin przed terminem
ZERO_LEAD_H = 20 / 60    # a 0 A w trybie Sterowanie zapisujemy najwcześniej tyle przed tanim prądem; spóźnione zapisze describe() już w oknie
FROZEN_S = 360                                         # tyle bez najmniejszej zmiany odczytów znaczy, że stoją
FROZEN_ZGRUBNY_S = 1800
FROZEN_MIN_S = 150                                     # a tyle, gdy licznik zwykle odświeża się co minutę


def _after_window(adapter, brain, cfg, fc, lo, hi, solar_err, soc_kwh, soc_pct, state_now, oil_left, now, ahead):
    """Po zmianie okna TOU plan może się zmienić (w oknie falownik nie rozładowuje baterii, więc rano jest
    pełniejsza). Przelicz plan TAK, JAKBY nowe okno już było ustawione, i dołóż od razu potrzebną zmianę prądu –
    żeby użytkownik dostał całą radę za jednym razem, a nie drugą niespodziankę po „Zastosuj”."""
    w = next((c for c in ahead if c.what == "chg.window"), None)
    if w is None or not w.wanted:
        return [], None
    try:
        a, b = str(w.wanted).split("–")
        start = datetime.strptime(a, "%H:%M").time()
        end = datetime.strptime(b, "%H:%M").time()
    except ValueError:
        return [], None
    v0, key0 = adapter.view, brain.last_key
    try:
        adapter.view = replace(v0, charge_start=start, charge_end=end)
        charges = v0.charge_a is None or v0.charge_a > 0
        d2 = brain.decide(fc[:HORIZON_SLOTS], lo[:HORIZON_SLOTS], hi[:HORIZON_SLOTS], solar_err, soc_kwh, state_now,
                          lambda s: charges and in_window(s.start.time(), start, end), oil_left)
        by = {e.key: e for e in d2.evaluations}
        gain = by["current_settings"].expected - by[d2.chosen.key].expected if "current_settings" in by else 0.0
        if d2.chosen.key == "current_settings" or gain < MIN_WORTH_P and not d2.must:
            return [], None
        have, cur = {c.what for c in ahead}, ("chg.tou_zero", "chg.tou_current")
        # co z nowym oknem trzeba zmienić JUŻ TERAZ (gdy teraz jest w nowym oknie, np. 01:10) …
        now_more = [c for c in adapter.describe(now, intent_from_plan(d2.chosen.plan, cfg.battery_kwh), soc_pct)
                    if c.needed and c.what in cur and c.what not in have]
        if now_more and in_window(now.time(), start, end):
            return now_more[:1], now.replace(minute=0 if now.minute < 30 else 30, second=0, microsecond=0)
        # … albo przed startem nowego okna (np. przed 01:00)
        _, more = adapter.ahead(now, d2.chosen.plan, cfg.battery_kwh)
        more = [c for c in more if c.needed and c.what in cur and c.what not in have]
        nxt = next((p.slot.start for p in d2.chosen.plan if p.slot.start > now and p.slot.start.time() == start), None)
        return more, (nxt if more else None)
    finally:
        adapter.view, brain.last_key = v0, key0


HISTORY_SENSOR = "sensor.emanager_historia"
HISTORY_H = 2            # ile godzin wstecz
HISTORY_MAX = 30         # i najwyżej tyle przebiegów
HISTORY_BYTES = 12000    # HA nie zapisuje w bazie atrybutów > 16 KB – zostawiamy zapas


def _history_row(r, snap: dict, wrote, cfg) -> dict:
    """Jeden przebieg w skrócie: stan baterii i falownika, wybrany plan, koszty opcji, zmiany i zapis."""
    L, d = cfg.lang, r.decision
    inv = snap.get("ustawienia_falownika") or {}
    chg = lambda xs: [f"{tx(c.get('klucz'), L)}: {c.get('teraz')} → {c.get('powinno')}" for c in xs or []]   # noqa: E731
    przed = snap.get("zmiany_przed") or {}
    row = {"czas": r.now.strftime("%H:%M"), "bateria_proc": (snap.get("teraz") or {}).get("bateria"),
           "okno": inv.get("okno"), "prad_tou": inv.get("prad_tou"),
           "wybrano": name(d.chosen.key, L), "koszty_p": {name(e.key, L): round(e.expected) for e in d.evaluations},
           "slonce_24h_kwh": round(sum(p.slot.pv_kwh for p in d.chosen.plan[:48]), 1),
           "zmiany_teraz": chg(snap.get("zmiany")), "zmiany_przed": chg(przed.get("zmiany")),
           "zapis": ((wrote or {}).get("opis") or {}).get(L) if isinstance(wrote, dict) else None}
    return {k: v for k, v in row.items() if v not in (None, [], {})}


def _resumes_in_window(plans, now: datetime, win) -> bool:
    """Czy plan jeszcze ŁADUJE w tym samym, trwającym teraz oknie TOU (po bieżącej półgodzinie)."""
    if not in_window(now.time(), *win):
        return False
    end = datetime.combine(now.date(), win[1], tzinfo=now.tzinfo)
    if end <= now:
        end += timedelta(days=1)
    return any(p.state is BatteryState.CHARGE and now < p.slot.start < end for p in plans)


def _charge_report(cfg, soc_hist, soc_pct, slot_now, actual, win, cap_kw=None) -> dict:
    """Ładowanie baterii z ostatnich nocy: typowa moc (z przyrostu % w tanim oknie), ostatnia noc (kiedy pełna,
    ile % na koniec okna) i ładowania WYMUSZONE poza tanim oknem bez słońca (np. falownik ratuje baterię przy 15%)."""
    import statistics
    cap, since = cfg.battery_kwh, getattr(cfg, "battery_since", None) or ""
    soc = {t: v for t, v in soc_hist if v is not None}
    soc[slot_now] = soc_pct
    pv = {t: p for t, _, p in actual}
    rises, forced = [], []
    for t in sorted(soc):
        t1 = t + D.SLOT
        if t1 not in soc or t.strftime("%Y-%m-%d") < since:
            continue
        d = soc[t1] - soc[t]
        if d < 1:                                        # % w pełnych procentach – mniej to szum
            continue
        kwh = d / 100 * cap
        if in_window(t.time(), *win):
            rises.append(kwh * 2)                       # kWh w pół godziny → kW
        elif (pv.get(t) or 0.0) < 0.05 and d >= 2 and slot_now - t <= timedelta(hours=24):
            forced.append({"czas": t.strftime("%Y-%m-%dT%H:%M"), "kwh": round(kwh, 2),
                           "koszt_p": round(kwh * cfg.tariff.import_at(t), 1)})
    # Typowa moc ładowania = efektywny sufit falownika (to on ogranicza ładowanie z sieci, nie bateria):
    # najpierw z USTAWIEŃ, a gdy puste – z realnego limitu, który apka i tak zna (prąd ładowania TOU / domyślny model).
    # Historyczny szacunek z przyrostów % jest tylko ostatecznym zapasem (bywa zawyżony: słońce DC, stare dane).
    conf = min([w for w in (getattr(cfg, "charge_w", None), getattr(cfg, "inverter_ac_w", None)) if w], default=None)
    best = min(conf / 1000, cap_kw) if conf and cap_kw else (conf / 1000) if conf else cap_kw
    rate = round(best, 2) if best else (round(statistics.median(sorted(rises)[-6:]), 2) if len(rises) >= 3 else None)
    out = {"typowa_moc_kw": rate, "wymuszone": forced}
    # ostatnia noc – gdy tanie okno już się dziś skończyło
    end = slot_now.replace(hour=win[1].hour, minute=win[1].minute)
    start = end.replace(hour=win[0].hour, minute=win[0].minute)
    if start >= end:
        start -= timedelta(days=1)
    if slot_now >= end and win[0] != win[1]:
        t, full_at, top, peak = start, None, 0.0, None
        while t < end:
            t1 = t + D.SLOT
            if t1 in soc and (peak is None or soc[t1] > peak[0]):
                peak = (soc[t1], t1)                    # najwyższy poziom tej nocy (okno mogło skończyć się wcześniej)
            if t1 in soc and t in soc:
                top = max(top, (soc[t1] - soc[t]) / 100 * cap * 2)
                if soc[t1] >= 98 and full_at is None:
                    full_at = t1 if soc[t] < 98 else t
            t += D.SLOT
        if end in soc:
            out["noc"] = {"data": end.strftime("%Y-%m-%d"), "koniec_o": end.strftime("%H:%M"), "start_proc": soc.get(start), "koniec_proc": soc[end],
                          "pelna_o": full_at.strftime("%H:%M") if full_at else None, "moc_kw": round(top, 2) if top else None,
                          "szczyt_proc": peak[0] if peak else None, "szczyt_o": peak[1].strftime("%H:%M") if peak else None}
    return out


def _fill_check(night: dict, cap: float, rate_kw: float | None, default_kw: float, taper: tuple = ()) -> dict:
    """Czy plan ładowania zmieści się w tanim oknie przy rzeczywistej mocy ładowania (przy pełnej bateria zwalnia)."""
    kw = rate_kw or default_kw
    start, end = datetime.fromisoformat(night["od"]), datetime.fromisoformat(night["do"])
    need = max(0.0, (night["cel_proc"] - night["start_proc"]) / 100 * cap)
    base = {"moc_kw": round(kw, 1), "moc_zmierzona": rate_kw is not None}
    if need < 0.2 or kw <= 0:
        return base
    b = BatterySpec(capacity_kwh=cap, reserve_pct=0, charge_eff=1.0, taper=taper)
    a = night["start_proc"] / 100 * cap
    hours = b.charge_hours(a, a + need, kw * 1000) + (0.25 if night["cel_proc"] >= 95 and not taper else 0.0)
    full_at = start + timedelta(hours=hours)
    ok = full_at <= end
    reach = night["cel_proc"] if ok else min(night["cel_proc"], round(100 * (a + b.charge_gain(a, kw * 1000, (end - start).total_seconds() / 3600)) / cap))
    return {**base, "pelna_o": full_at.strftime("%H:%M"), "zdazy": ok, "koniec_proc": reach}


def _full_at(played, night: dict, cap: float) -> str | None:
    """O której plan kończy ładować baterię w najbliższym tanim oknie (koniec ostatniej półgodziny ładowania)."""
    a, b = datetime.fromisoformat(night["od"]), datetime.fromisoformat(night["do"])
    full = None
    for p in (p for p in played if a <= p.slot.start < b):
        if full is None:
            if 100 * p.soc_end_kwh / cap >= night["cel_proc"] - 0.5:
                full = p.slot.end
        elif shown_state(p) == BatteryState.CHARGE.value:      # ostatni ułamek procenta: Plan pokazuje to jeszcze jako ładowanie
            full = p.slot.end
        else:
            break
    return full.strftime("%H:%M") if full else None


def shown_state(p) -> str:
    """Stan w Planie i w encjach. Cel osiągnięty wcześniej niż w planie wariantu → bateria już czeka, choć ładowanie jest
    jeszcze „włączone”. Bez tego Plan kończył ładowanie pół godziny później niż „Pełna około” w zakładce Teraz."""
    if p.state is BatteryState.CHARGE and p.soc_end_kwh - p.soc_start_kwh < 0.01 and not p.reserve:      # zapas: okno ładowania ma trwać
        return BatteryState.NORMAL.value
    return p.state.value


def self_sufficiency(pv: float, imp: float, exp: float, use: float, sold: float = 0.0) -> int | None:
    """Ile % prądu domu to własne słońce. Sam wzór „1 − pobór ÷ zużycie” dawał 0% w każdy dzień, w którym bateria
    ładuje się nocą z sieci: pobór (z ładowaniem i stratami) jest wtedy większy niż zużycie. Dlatego liczymy udział
    słońca w całej energii, którą dom dostał (słońce + sieć). Drugi wzór zostaje dla dni na baterii naładowanej
    słońcem dzień wcześniej. sold: prąd sprzedany z baterii – dom go nie zużył, więc nie zmniejsza udziału słońca
    ani nie liczy się jako kupiony dla domu."""
    if use <= 0.1:
        return None
    sold = min(max(sold, 0.0), exp)
    imp, exp = max(0.0, imp - sold), exp - sold
    own = max(0.0, pv - exp)
    share = own / (own + imp) if own + imp > 0.05 else 0.0
    return round(100 * min(1.0, max(share, 1 - imp / use)))


def _meter_at(meter: dict | None, t) -> tuple[float, float] | None:
    """Pobór i oddawanie w półgodzinie z liczników falownika (kWh) – None, gdy brak pomiaru."""
    m = (meter or {}).get(t)
    if not m or m[0] is None or m[1] is None or np.isnan(m[0]) or np.isnan(m[1]):
        return None
    return m


def _slot_money(cfg, site, t, a, s0, s1, cap, meter):
    """(pobór, oddanie, koszt) półgodziny. Najpierw liczniki falownika (dokładne – jak na rachunku),
    a gdy ich brak – model energii z zużycia, słońca i zmiany % baterii (bez strat falownika, więc ~5–10% za mało)."""
    m = _meter_at(meter, t)
    rate = cfg.tariff.import_at(t)
    if m is not None:
        return m[0], m[1], m[0] * rate - m[1] * cfg.tariff.export_at(t)
    if a and a[0] is not None and a[1] is not None and s0 is not None and s1 is not None:
        s = Slot(t, a[1], a[0], rate, cfg.tariff.export_at(t))
        f = slot_flows(site, s, (s1 - s0) * cap / 100)
        return f.import_kwh, f.export_kwh, f.cost(s)
    return None


def _today_cost(cfg, site, actual, soc_hist, soc_pct, slot_now, played, meter=None) -> dict | None:
    """Koszt prądu dziś (od północy): z pomiarów – zużycie, słońce i % baterii co pół godziny dają
    import i eksport (ten sam model energii co plan) × ceny taryfy. Do tego plan na resztę dnia."""
    cap = cfg.battery_kwh
    soc = {t: v for t, v in soc_hist if v is not None}
    soc[slot_now] = soc_pct                                   # koniec ostatniej pełnej półgodziny = teraz
    act = {t: (zu, pv) for t, zu, pv in actual}
    t = slot_now.replace(hour=0, minute=0)
    paid = imp = exp = 0.0
    done = total = 0
    while t < slot_now:
        total += 1
        a, s0, s1 = act.get(t), soc.get(t), soc.get(t + D.SLOT)
        r = _slot_money(cfg, site, t, a, s0, s1, cap, meter)
        if r is not None:
            imp += r[0]; exp += r[1]; paid += r[2]
            done += 1
        t += D.SLOT
    if total and done < 0.8 * total:                          # za mało pomiarów – nie zgadujemy
        return None
    rest = [p for p in played if p.slot.start.date() == slot_now.date()]
    st = cfg.standing_pence or 0.0                            # opłata stała – raz na dobę, w prognozie na koniec dnia
    return {"do_teraz_p": round(paid, 1), "import_kwh": round(imp, 2), "eksport_kwh": round(exp, 2),
            "z_licznika": bool(meter),
            "reszta_p": round(sum(p.cost_p for p in rest), 1), "oplata_stala_p": round(st, 1),
            "koniec_dnia_p": round(paid + sum(p.cost_p for p in rest) + st, 1),
            "do_godz": slot_now.strftime("%H:%M"),
            "jutro_p": _tomorrow_cost(played, slot_now, st)}


def _days_stats(cfg, site, actual, soc_hist, soc_pct, slot_now, days: int = 7, sky=None, meter=None) -> list:
    """Ostatnie dni (z dzisiaj do teraz) z pomiarów: słońce, zużycie domu, pobór/oddawanie, koszt,
    samowystarczalność (ile zużycia pokryło własne słońce i bateria) i średnia cena kupionego prądu."""
    cap = cfg.battery_kwh
    soc = {t: v for t, v in soc_hist if v is not None}
    soc[slot_now] = soc_pct
    act = {t: (zu, pv) for t, zu, pv in actual}
    out = []
    for back in range(days - 1, -1, -1):
        d0 = slot_now.replace(hour=0, minute=0) - timedelta(days=back)
        end = min(d0 + timedelta(days=1), slot_now)
        t, pv_s = d0, 0.0
        zu_s = imp = exp = cost = b_in = b_out = pot = earned = sold = 0.0
        done = total = 0
        while t < end:
            total += 1
            a, s0, s1 = act.get(t), soc.get(t), soc.get(t + D.SLOT)
            r = _slot_money(cfg, site, t, a, s0, s1, cap, meter)
            if r is not None and a and a[0] is not None and a[1] is not None:
                pv_s += a[1]; zu_s += a[0]; imp += r[0]; exp += r[1]; cost += r[2]
                earned += r[1] * cfg.tariff.export_at(t)
                if s0 is not None and s1 is not None:
                    dk = (s1 - s0) * cap / 100                            # energia zmagazynowana (+) / oddana (−)
                    b_in += max(0.0, dk); b_out += max(0.0, -dk)
                    # sprzedane z baterii: oddane ponad nadwyżkę słońca, ale nie więcej, niż bateria wtedy oddała
                    # (przy zmiennych chmurach sama średnia z pół godziny pokazuje oddawanie bez udziału baterii)
                    sold += min(max(0.0, r[1] - max(0.0, a[1] - a[0])), max(0.0, -dk))
                if sky:
                    pot += sky(t)
                done += 1
            t += D.SLOT
        if not total or done < 0.8 * total:
            continue
        out.append({"data": d0.strftime("%Y-%m-%d"), "dzis": back == 0, "pv_kwh": round(pv_s, 1), "zu_kwh": round(zu_s, 1),
                    "import_kwh": round(imp, 1), "eksport_kwh": round(exp, 1), "koszt_p": round(cost, 1),
                    "samowystarczalnosc": self_sufficiency(pv_s, imp, exp, zu_s, sold),
                    "eksport_bat_kwh": round(sold, 1),
                    "srednia_cena_p": round((cost + earned) / imp, 1) if imp > 0.1 else None,
                    "bateria_in_kwh": round(b_in, 1), "bateria_out_kwh": round(b_out, 1),
                    "cykle": round(b_in / cap, 2) if cap else None,
                    # sprawność paneli: produkcja ÷ produkcja przy czystym niebie (pogoda + stan paneli)
                    "pv_proc_mozliwej": round(100 * pv_s / pot) if pot > 0.3 else None,
                    "z_licznika": bool(meter) and all(_meter_at(meter, d0 + D.SLOT * i) is not None
                                                      for i in range(int((end - d0) / D.SLOT)))})
    return out


def _tomorrow_cost(played, slot_now, standing) -> float | None:
    """Koszt jutra z planu (tylko gdy plan obejmuje całą jutrzejszą dobę) + opłata stała."""
    day = slot_now.date() + timedelta(days=1)
    tm = [p for p in played if p.slot.start.date() == day]
    return round(sum(p.cost_p for p in tm) + standing, 1) if len(tm) >= D.SLOTS_PER_DAY else None


def _sources_label(sources, used) -> dict:
    """Nazwa metody prognozy słońca, np. „Solcast” albo „Mieszanka: Solcast 70 % · Open-Meteo 30 %”."""
    names = {s.id: s.label() for s in sources}
    act = sorted(((i, w) for i, w in used.items() if w >= 0.05), key=lambda x: -x[1])
    if not act:                                  # dodane źródła chwilowo bez danych
        return "m.solar_none"
    if len(act) == 1:
        return names[act[0][0]]
    return {lg: ("Mieszanka: " if lg == "pl" else "Blend: ") + " · ".join(f"{names[i][lg]} {round(100 * w)}%" for i, w in act)
            for lg in ("pl", "en")}


def _sources_info(sources, used, learned) -> list:
    sc = learned.sources or {}
    return [{"id": s.id, "nazwa": s.label(), "rodzaj": s.kind, "api": PV.KINDS[s.kind][1],
             "udzial": used.get(s.id, 0.0), "dni": (sc.get(s.id) or {}).get("dni", 0),
             "blad": (sc.get(s.id) or {}).get("blad"), "skala": (sc.get(s.id) or {}).get("skala"),
             "pasmo": any(v[1] is not None for v in s.slots.values())} for s in sources]


def _night_decision(played, d, cap, window_open, band=None) -> dict | None:
    """Najbliższe tanie okno: ile eManager ładuje z sieci i dlaczego (np. „jutro słonecznie – tylko do 45 %”)."""
    i = next((k for k, p in enumerate(played) if window_open(p.slot)), None)
    if i is None:
        return None
    j = i
    while j + 1 < len(played) and window_open(played[j + 1].slot):
        j += 1
    start_soc = played[i].soc_start_kwh
    grid = sum(max(0.0, p.soc_end_kwh - p.soc_start_kwh) for p in played[i:j + 1] if p.state is BatteryState.CHARGE)
    target = played[j].soc_end_kwh
    day = played[j + 1:j + 1 + 48]
    pv_next = sum(p.slot.pv_kwh for p in day)
    use_next = sum(p.slot.load_kwh for p in day)
    rng = None
    if band:                                         # pasmo z własnych pomiarów albo ze źródła (P10–P90)
        idx = [x for x in range(j + 1, min(j + 49, len(band[0])))]
        covered = sum(played[x].slot.pv_kwh for x in idx if band[0][x] is not None)
        if pv_next > 0 and covered >= 0.8 * pv_next:   # pasmo pokrywa (prawie) całe słońce dnia; resztę bierzemy z P50
            lo = sum(band[0][x] if band[0][x] is not None else played[x].slot.pv_kwh for x in idx)
            hi = sum(band[1][x] if band[1][x] is not None else played[x].slot.pv_kwh for x in idx)
            rng = [round(lo, 1), round(hi, 1)]
    # Ile % baterii jutro naładuje SAMO słońce: nadwyżka słońca ponad zużycie domu w każdej półgodzinie
    # (to, co dom zużyje na bieżąco, nie trafia do baterii), w % pojemności, maks. 100 %.
    def sun_pct(f: float = 1.0) -> int:
        return min(100, round(100 * sum(max(0.0, p.slot.pv_kwh * f - p.slot.load_kwh) for p in day) / cap))
    sun_rng = [sun_pct(rng[0] / pv_next), sun_pct(rng[1] / pv_next)] if rng and pv_next > 0.1 else None
    by = {e.key: e for e in d.evaluations}
    ch, cur = by.get(d.chosen.key), by.get("current_settings")
    kind = "full" if target >= 0.97 * cap or grid >= 0.9 * (cap - start_soc) and grid > 0.2 else ("none" if grid < 0.2 else "partial")
    return {
        "od": played[i].slot.start.strftime("%Y-%m-%dT%H:%M"), "do": (played[j].slot.start + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M"),
        "rodzaj": kind, "z_sieci_kwh": round(grid, 2), "cel_proc": round(100 * target / cap),
        "start_proc": round(100 * start_soc / cap),
        "pv_jutro_kwh": round(pv_next, 1), "zuzycie_jutro_kwh": round(use_next, 1),
        "pv_zakres": rng,
        "slonce_proc": sun_pct(), "slonce_zakres_proc": sun_rng,
        "oszczednosc_p": round(cur.expected - ch.expected, 1) if ch and cur else None,
        "pochmurno_roznica_p": round(ch.costs.get("dull", 0) - cur.costs.get("dull", 0), 1) if ch and cur else None,
    }


def _units(client) -> dict[str, str]:
    """Jednostki encji teraz (historia z HA podaje same liczby) – żeby czujnik w kW liczył się jak w W."""
    try:
        return {e: (s.get("attributes") or {}).get("unit_of_measurement") for e, s in client.states().items()}
    except Exception:  # noqa: BLE001 – bez jednostek zakładamy W (jak dotąd)
        return {}


MAX_W = 50_000.0         # więcej w domu z jednym falownikiem to błąd czujnika: jeden taki odczyt psułby średnie zużycie przez tydzień


def _as_watts(series: list, unit: str | None) -> list:
    k = 1000 if unit == "kW" else 1
    return [(t, None if v is None or abs(v * k) > MAX_W else v * k) for t, v in series]


def _dodatnie(series: list) -> list:
    """Zużycie domu nie bywa ujemne: taki odczyt to błąd czujnika, czyli brak danych, a nie dom bez prądu. Kilka watów pod zerem to szum.
    Gdy ujemna jest większość, czujnik ma po prostu odwrotny znak i nie ma czego tu odrzucać."""
    zle = sum(1 for _, v in series if v is not None and v < -50)
    return [(t, None if v is not None and v < -50 else v) for t, v in series] if zle and 2 * zle < len(series) else series


def _debug_lines(snap: dict) -> dict:
    """Szczegółowy dziennik (przełącznik „Szczegółowy dziennik” w Ustawieniach): co eManager widział i dlaczego."""
    t, d = snap.get("teraz") or {}, snap.get("decyzja") or {}
    k, z = snap.get("koszt_dzis") or {}, snap.get("zapisy") or {}
    out = {}
    for lg in ("pl", "en"):
        nm = (d.get("nazwa") or {}).get(lg) if isinstance(d.get("nazwa"), dict) else d.get("nazwa")
        ch = "; ".join(f"{(c.get('co') or {}).get(lg, '')}: {c.get('teraz')} → {c.get('powinno')}" for c in snap.get("zmiany") or []) or "—"
        sk = "; ".join(x.get(lg, "") if isinstance(x, dict) else str(x) for x in z.get("pominiete") or []) or "—"
        src = ", ".join(f"{s.get('id')}" for s in snap.get("zrodla_pv") or []) or "—"
        if lg == "pl":
            out[lg] = (f"[debug] bateria {t.get('bateria')}% · falownik: {t.get('falownik')} · status: {t.get('status_falownika') or '—'}\n"
                       f"[debug] decyzja: {nm} · oszczędność {snap.get('oszczednosc_p')} p · koszt dziś {k.get('do_teraz_p')} p"
                       f" ({'licznik' if k.get('z_licznika') else 'model'})\n"
                       f"[debug] zmieniłby: {ch}\n[debug] pominięte zapisy: {sk}\n[debug] źródła prognozy słońca: {src}")
        else:
            out[lg] = (f"[debug] battery {t.get('bateria')}% · inverter: {t.get('falownik')} · status: {t.get('status_falownika') or '—'}\n"
                       f"[debug] decision: {nm} · saving {snap.get('oszczednosc_p')} p · cost today {k.get('do_teraz_p')} p"
                       f" ({'meter' if k.get('z_licznika') else 'model'})\n"
                       f"[debug] would change: {ch}\n[debug] skipped writes: {sk}\n[debug] solar forecast sources: {src}")
    return out


def _history_extras(client, cfg, tz, starts, now, cache_path, pv=None, load=None):
    """% baterii na początku każdego slotu (8 dni) i liczba zmian ustawień falownika dzień po dniu –
    potrzebne do uczciwego porównania z tym, co naprawdę działo się w falowniku (np. pod innym programem)."""
    E = cfg.entities
    from .capacity import BATTERY_DAYS
    long = starts[-BATTERY_DAYS * D.SLOTS_PER_DAY:]        # tempo ładowania, sprawność i zużycie falownika: kilka tygodni
    tail = starts[-8 * D.SLOTS_PER_DAY:]                   # porównania: ostatnie dni
    soc_hist, changes, capacity, meter, meter_long, taper, moc_w, own_w = [], {}, None, {}, {}, (), None, None
    try:
        cache = SlotCache(cache_path)
        key = E.soc + "@start"
        cache.follow("bateria_procent@start", key)
        from . import capacity as CP
        bands = {b: f"{E.soc}@tempo{b}" for b in CP.TAPER_BANDS}       # jak szybko przybywało % na każdym poziomie baterii
        for b, k in bands.items():
            cache.follow(f"bateria_tempo{b}", k)
        todo = sorted({s for k in (key, *bands.values()) for s in cache.missing(k, long)})
        if todo:
            rows = []
            for c0, c1 in chunks(todo[0] - timedelta(hours=2), now):
                rows.extend(client.history([E.soc], c0.replace(tzinfo=tz), c1.replace(tzinfo=tz)).get(E.soc, []))
            rows.sort(key=lambda x: x[0])
            sub = [s for s in long if s >= todo[0]]
            pts = [(t, D.pct(v)) for t, v in D.to_local(rows, tz)]
            cache.put(key, sub, D.slot_value_at(pts, sub), set(cache.missing(key, long)))
            for b, tempo in CP.charge_speed(pts, sub).items():
                cache.put(bands[b], sub, np.array(tempo, dtype=float), set(cache.missing(bands[b], long)))
            cache.save()
        vals = cache.get(key, tail)
        soc_hist = [(t, None if np.isnan(v) else float(v)) for t, v in zip(tail, vals)]
        dark = {t: p < 0.05 for t, p in zip(starts, pv)} if pv is not None else {}
        since = since0 = getattr(cfg, "battery_since", None) or ""
        nights = [i for i, t in enumerate(long) if dark.get(t, True) and t.date() < now.date() and t.strftime("%Y-%m-%d") >= since
                  and in_window(t.time(), *cfg.cheap_window)]
        tempo = {b: [(long[i].date(), v[i]) for i in nights if not np.isnan(v[i])] for b, k in bands.items() for v in [cache.get(k, long)]}
        eff = _eff(cfg).get("charge_eff") or BatterySpec.charge_eff
        taper, moc_w = CP.taper(tempo, cfg.battery_kwh, eff), CP.moc_ladowania(tempo, cfg.battery_kwh, eff)
        # energia baterii w każdej półgodzinie (wartość bezwzględna) – do wykrycia pojemności baterii
        bp = (E.inverter or {}).get("moc_baterii")
        if bp:
            bkey = bp + "@abs_kwh"
            cache.follow("moc_baterii@abs_kwh", bkey)
            scale = 1000.0 if _units(client).get(bp) == "kW" else 1.0
            todo = cache.missing(bkey, long)
            if todo:
                rows = []
                for c0, c1 in chunks(todo[0] - timedelta(hours=1), now):
                    rows.extend(client.history([bp], c0.replace(tzinfo=tz), c1.replace(tzinfo=tz)).get(bp, []))
                rows.sort(key=lambda x: x[0])
                pts = []
                for t, v in D.to_local(rows, tz):
                    try:
                        pts.append((t, abs(float(v)) * scale))
                    except (TypeError, ValueError):
                        pts.append((t, None))
                sub = [s for s in long if s >= todo[0]]
                cache.put(bkey, sub, D.slot_energy_kwh(pts, sub), set(todo))
                cache.save()
            ev_long, soc_long = cache.get(bkey, long), cache.get(key, long)
            from .capacity import from_history
            since = getattr(cfg, "battery_since", None)          # nowa bateria → tylko pomiary od dnia wymiany
            keep = [not since or t.strftime("%Y-%m-%d") >= since for t in long]
            capacity = from_history([None if np.isnan(x) or not k else float(x) for x, k in zip(ev_long[:-1], keep)],
                                    [None if np.isnan(v) or not k else float(v) for v, k in zip(soc_long, keep)])
        # liczniki falownika „pobór / oddanie dzisiaj” → kWh w każdej półgodzinie (dokładny koszt, jak na rachunku)
        mi, me = (E.inverter or {}).get("energia_import_dzis"), (E.inverter or {}).get("energia_eksport_dzis")
        if mi and me:
            units = _units(client)
            vi = _counter_slots(client, cache, mi, "energia_import_dzis", long, now, tz, units.get(mi))
            ve = _counter_slots(client, cache, me, "energia_eksport_dzis", long, now, tz, units.get(me))
            meter_long = {t: (float(a), float(b)) for t, a, b in zip(long, vi, ve) if not (np.isnan(a) or np.isnan(b))}
            meter = {t: v for t, v in meter_long.items() if t >= tail[0]}
        if bp and load is not None:                           # ile zużywa sam falownik: ciemne, drogie godziny z pełnych dni
            dom = load[-len(long):]
            own_w = CP.own_use([(t.date(), ev_long[i], dom[i], soc_long[i], soc_long[i + 1], meter_long.get(t)) for i, t in enumerate(long[:-1])
                                if dark.get(t) and t.date() < now.date() and t.strftime("%Y-%m-%d") >= since0
                                and not in_window(t.time(), *cfg.cheap_window)],
                               getattr(cfg, "battery_min_pct", 20.0), getattr(cfg, "inverter_ac_w", None))
        inv_ids = [e for e in (E.inverter or {}).values() if e and e.split(".")[0] in ("number", "select", "time")]
        if inv_ids:
            h = client.history(inv_ids, tail[0].replace(tzinfo=tz), now.replace(tzinfo=tz))
            for eid in inv_ids:
                prev = None
                # wartości jako tekst (ustawienia bywają godzinami lub trybami, nie tylko liczbami)
                for t, v in ((t.astimezone(tz).replace(tzinfo=None), v) for t, v in h.get(eid, [])):
                    if v in (None, "unavailable", "unknown"):
                        continue
                    if prev is not None and v != prev:
                        k = t.strftime("%Y-%m-%d")
                        changes[k] = changes.get(k, 0) + 1
                    prev = v
    except Exception:  # noqa: BLE001 – dodatki do porównań nie mogą zatrzymać planu
        pass
    return soc_hist, changes, capacity, meter, taper, moc_w, own_w


MAX_SLOT_KWH = 15.0      # więcej w pół godziny to błąd odczytu licznika (np. chwilowe zero), nie zużycie


def _counter_slots(client, cache, ent, role, tail, now, tz, unit=None):
    """Licznik energii (zerowany o północy albo rosnący stale) → kWh w każdej półgodzinie.
    Spadek wartości w półgodzinie = wyzerowanie licznika: liczymy to, co naliczył od zera."""
    key = ent + "@slot_kwh"
    cache.follow(role + "@slot_kwh", key)
    todo = cache.missing(key, tail)
    if todo:
        rows = []
        for c0, c1 in chunks(todo[0] - timedelta(hours=1), now):
            rows.extend(client.history([ent], c0.replace(tzinfo=tz), c1.replace(tzinfo=tz)).get(ent, []))
        rows.sort(key=lambda x: x[0])
        sub = [s for s in tail if s >= todo[0]]
        bounds = sub + [sub[-1] + D.SLOT]
        scale = 0.001 if unit == "Wh" else 1.0
        vals = D.slot_value_at(D.to_local(rows, tz), bounds) * scale
        per = []
        for a, b in zip(vals[:-1], vals[1:]):
            if np.isnan(a) or np.isnan(b):
                per.append(np.nan)
                continue
            e = b - a if b >= a - 0.001 else b
            per.append(max(0.0, e) if e <= MAX_SLOT_KWH else np.nan)
        cache.put(key, sub, np.array(per), set(todo))
        cache.save()
    return cache.get(key, tail)


def _first_difference(brain, d, soc_kwh, state_now, window_open, now, cap, lang=None):
    """Kiedy plan eManager PO RAZ PIERWSZY robi coś innego niż falownik z obecnymi ustawieniami.

    Oba plany są „odgrywane” na tej samej prognozie i porównywane po faktycznym imporcie/eksporcie
    z sieci – tylko to kosztuje pieniądze. (Np. pełna bateria o 04:00 w obu planach to NIE różnica.)
    Zwraca dane (czas, stany, % baterii) – tekst w wybranym języku robi next_change_text()."""
    if d.chosen.key == "current_settings":
        return None
    cands = {c.key: c for c in d.candidates}               # te same opcje, które przed chwilą policzyło decide()
    if "current_settings" not in cands:
        return None
    exp = next(s for s in d.scenarios if s.key == "expected")
    a, _ = brain.follow(d.chosen, exp.slots, soc_kwh, state_now)
    b, _ = brain.follow(cands["current_settings"], exp.slots, soc_kwh, state_now)
    for i, (x, y) in enumerate(zip(a, b)):
        if abs(x.import_kwh - y.import_kwh) > 0.05 or abs(x.export_kwh - y.export_kwh) > 0.05:
            t = x.slot.start
            # poziom na koniec tego ładowania, a nie po jego pierwszej półgodzinie: 70 % zamiast 100 %, nie „zamiast 73 %”
            while i + 1 < min(len(a), len(b)) and BatteryState.CHARGE in (a[i].state, b[i].state) and BatteryState.CHARGE in (a[i + 1].state, b[i + 1].state):
                i += 1
            return {"dni": (t.date() - now.date()).days, "godz": t.strftime("%H:%M"),
                    "plan": x.state.value, "obecne": y.state.value,
                    "px": round(100 * a[i].soc_end_kwh / cap), "py": round(100 * b[i].soc_end_kwh / cap)}
    return None


def next_change_text(nc: dict | None, lang: str) -> str | None:
    if not nc:
        return None
    when = tx("nc." + ("today" if nc["dni"] == 0 else "tomorrow" if nc["dni"] == 1 else "after"), lang, t=nc["godz"])
    key = "nc.state" if nc["plan"] != nc["obecne"] else "nc.soc"
    return tx(key, lang, when=when, plan=name(nc["plan"], lang), cur=name(nc["obecne"], lang), px=nc["px"], py=nc["py"])


def _ffill(x: np.ndarray, default: float) -> np.ndarray:
    """Braki (NaN) → poprzednia znana wartość (na początku: wartość domyślna)."""
    out, last = x.copy(), default
    for i, v in enumerate(out):
        if np.isnan(v):
            out[i] = last
        else:
            last = v
    return out


def _neutral_oil(recs):
    """Gdy brak historii oleju: neutralne dane, żeby nauka reszty prognoz działała (olej pomijany)."""
    from ..history import DayOil
    days = sorted({r.start.date() for r in recs})
    return [DayOil(datetime.combine(d, datetime.min.time()), 0.0, 8.0) for d in days]


# etykieta trybu w atrybutach sensor.emanager_* – PRAWDZIWY tryb z ustawień (wcześniej na sztywno „doradca”)
MODE_LABEL = {"doradca": "monitor (zmiany tylko po potwierdzeniu)", "proba": "próba (tylko dziennik, bez zapisu)",
              "sterowanie": "sterowanie (eManager sam zmienia ustawienia)"}


def _mode_label(mode: str | None) -> str:
    return MODE_LABEL.get(mode or "doradca", MODE_LABEL["doradca"])


def _publish(client: HAClient, cfg: LiveConfig, r: LiveResult, mode: str | None = None) -> None:
    L = cfg.lang
    d = r.decision
    plan24 = [{"czas": p.slot.start.strftime("%H:%M"), "stan": name(shown_state(p), L),
               "bateria_proc": round(100 * p.soc_end_kwh / cfg.battery_kwh)} for p in (r.played or d.chosen.plan)[:48]]
    common = {"zaktualizowano": r.now.strftime("%Y-%m-%d %H:%M"), "tryb": _mode_label(mode)}
    client.publish("sensor.emanager_decyzja", name(d.chosen.key, L)[:250], {
        **common, "friendly_name": "eManager – decyzja", "icon": "mdi:brain",
        "powody": [reason_text(k, v, L) for k, v in d.reasons],
        "porownanie_p": {name(e.key, L): round(e.expected) for e in d.evaluations},
        "plan_24h": plan24,
        "zmiany_do_wykonania": [{"co": tx(c.what, L), "teraz": c.current, "powinno": c.wanted}
                                for c in r.changes if c.needed],
        "zapisy_zbedne": sum(1 for c in r.changes if not c.needed),
        "nastepna_zmiana": r.next_change,
        "prognoza_pv_24h_kwh": round(r.pv_today_kwh, 1),
        "prognoza_zuzycia_24h_kwh": round(r.load_today_kwh, 1),
        "metody_prognoz": {name(k, L): _method_text(n, m, u, L) for k, (n, m, u) in r.forecast_methods.items()},
        "ciepla_woda_kwh": {name(k, L): round(v, 1) for k, v in r.heat_plan.items()},
        "olej_dni": None if r.oil_days_left is None else round(r.oil_days_left, 1),
        "ostrzezenia": r.warnings,
    })
    it = r.intent
    client.publish("sensor.emanager_teraz", it.state.value, {
        **common, "friendly_name": "eManager – bateria teraz", "icon": "mdi:battery-sync",
        "opis": name(it.state.value, L), "cel_proc": it.target_pct,
        "do_godziny": it.until.strftime("%H:%M") if it.until else None,
        "falownik_teraz": name(r.state_now.value, L), "bateria_proc": r.soc_pct,
    })
    n = r.night
    if n:   # decyzja na noc – do podglądu albo do własnej automatyzacji w HA
        client.publish("sensor.emanager_noc", n["cel_proc"], {
            **common, "friendly_name": "eManager – ładowanie w nocy (cel %)", "icon": "mdi:weather-night",
            "unit_of_measurement": "%", "rodzaj": {"full": "do pełna", "partial": "częściowo", "none": "bez ładowania"}[n["rodzaj"]],
            "od": n["od"][11:], "do": n["do"][11:], "z_sieci_kwh": n["z_sieci_kwh"],
            "slonce_jutro_kwh": n["pv_jutro_kwh"], "zuzycie_jutro_kwh": n["zuzycie_jutro_kwh"],
            "slonce_doladuje_proc": n["slonce_proc"],
        })
    client.publish("sensor.emanager_oszczednosc", None if r.savings_p is None else round(r.savings_p, 1), {
        **common, "friendly_name": "eManager – oszczędność 48 h", "icon": "mdi:piggy-bank-outline",
        "unit_of_measurement": "p", "opis": "Różnica oczekiwanego kosztu: obecne ustawienia − plan eManager",
    })
    _publish_en(client, cfg, r, mode)


# ---- encje z angielskimi identyfikatorami i atrybutami (0.37) – takie same u każdego, niezależnie od języka ----
# Nazwy wyświetlane (friendly_name) idą za językiem aplikacji. Stare encje po polsku działają jeszcze przez okres
# przejściowy (patrz CHANGELOG) i potem znikną.
MODE_EN = {"doradca": "monitor", "proba": "trial", "sterowanie": "control"}
NAMES = {"decision": ("eManager – decyzja", "eManager – decision"), "battery_now": ("eManager – bateria teraz", "eManager – battery now"),
         "night_charge": ("eManager – ładowanie w nocy (cel %)", "eManager – night charge (target %)"),
         "savings_48h": ("eManager – oszczędność 48 h", "eManager – savings 48 h"),
         "decision_history": ("eManager – historia decyzji", "eManager – decision history"),
         "last_inverter_change": ("eManager – ostatnia zmiana w falowniku", "eManager – last inverter change"),
         "inverter_writes_today": ("eManager – zapisy do falownika dziś", "eManager – inverter writes today"),
         "inverter_writes_total": ("eManager – zapisy do falownika łącznie", "eManager – inverter writes total")}


def fname(key: str, lang: str) -> str:
    pl, en = NAMES[key]
    return pl if lang == "pl" else en


def _publish_en(client: HAClient, cfg: LiveConfig, r: LiveResult, mode: str | None = None) -> None:
    L, d = cfg.lang, r.decision
    common = {"updated": r.now.strftime("%Y-%m-%d %H:%M"), "mode": MODE_EN.get(mode or "doradca", "monitor")}
    client.publish("sensor.emanager_decision", d.chosen.key, {
        **common, "friendly_name": fname("decision", L), "icon": "mdi:brain", "label": name(d.chosen.key, L)[:250],
        "reasons": [reason_text(k, v, L) for k, v in d.reasons],
        "expected_cost_p": {e.key: round(e.expected) for e in d.evaluations},
        "plan_24h": [{"time": p.slot.start.strftime("%H:%M"), "state": shown_state(p),
                      "battery_pct": round(100 * p.soc_end_kwh / cfg.battery_kwh)} for p in (r.played or d.chosen.plan)[:48]],
        "pending_changes": [{"what": tx(c.what, "en"), "now": c.current, "wanted": c.wanted} for c in r.changes if c.needed],
        "unneeded_writes": sum(1 for c in r.changes if not c.needed),
        "next_change": r.next_change,
        "solar_forecast_24h_kwh": round(r.pv_today_kwh, 1), "use_forecast_24h_kwh": round(r.load_today_kwh, 1),
        "hot_water_kwh": {k: round(v, 1) for k, v in r.heat_plan.items()},
        "oil_days_left": None if r.oil_days_left is None else round(r.oil_days_left, 1),
        "warnings": r.warnings,
    })
    it = r.intent
    client.publish("sensor.emanager_battery_now", it.state.value, {
        **common, "friendly_name": fname("battery_now", L), "icon": "mdi:battery-sync", "label": name(it.state.value, L),
        "target_pct": it.target_pct, "until": it.until.strftime("%H:%M") if it.until else None,
        "inverter_now": r.state_now.value, "battery_pct": r.soc_pct,
    })
    n = r.night
    if n:
        client.publish("sensor.emanager_night_charge", n["cel_proc"], {
            **common, "friendly_name": fname("night_charge", L), "icon": "mdi:weather-night", "unit_of_measurement": "%",
            "type": n["rodzaj"], "start": n["od"][11:], "end": n["do"][11:], "from_grid_kwh": n["z_sieci_kwh"],
            "solar_tomorrow_kwh": n["pv_jutro_kwh"], "use_tomorrow_kwh": n["zuzycie_jutro_kwh"], "solar_top_up_pct": n["slonce_proc"],
        })
    client.publish("sensor.emanager_savings_48h", None if r.savings_p is None else round(r.savings_p, 1), {
        **common, "friendly_name": fname("savings_48h", L), "icon": "mdi:piggy-bank-outline", "unit_of_measurement": "p",
        "description": "Expected cost with the current settings minus the eManager plan",
    })


def _method_text(n, m, u, L) -> str:
    """Metoda prognozy + średni błąd jako tekst. n: klucz i18n albo gotowa nazwa {pl, en}."""
    label = n.get(L) or n.get("pl") if isinstance(n, dict) else tx(n, L)
    if m is None:
        return label
    if u == "kWh":
        return f"{label} (średni błąd {m:.2f} {u}/slot)"
    return f"{label} (średni błąd {m:.1f} {'L/dzień' if L == 'pl' and u == 'L/day' else u})" if u else label


def publish_error(client: HAClient, msg: str, mode: str | None = None) -> None:
    """Błąd też trafia do HA – karta na dashboardzie pokaże go zamiast starej decyzji."""
    try:
        client.publish("sensor.emanager_decyzja", "błąd", {
            "friendly_name": "eManager – decyzja", "icon": "mdi:alert-circle-outline",
            "zaktualizowano": datetime.now().strftime("%Y-%m-%d %H:%M"), "tryb": _mode_label(mode),
            "powody": [], "ostrzezenia": [msg[:500]]})
        client.publish("sensor.emanager_decision", "error", {
            "friendly_name": "eManager – decision", "icon": "mdi:alert-circle-outline",
            "updated": datetime.now().strftime("%Y-%m-%d %H:%M"), "mode": MODE_EN.get(mode or "doradca", "monitor"),
            "reasons": [], "warnings": [msg[:500]]})
    except Exception:  # noqa: BLE001 – HA może być chwilowo niedostępny
        pass


def seconds_to_next_run(now: datetime, every_min: int, offset_s: int = 60) -> float:
    """Czekaj do najbliższej pełnej wielokrotności `every_min` (od północy) + `offset_s`.
    Np. co 30 min → przebiegi o :01 i :31, tuż po zakończeniu półgodzinnego slotu taryfy."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    step = timedelta(minutes=every_min)
    n = (now - midnight - timedelta(seconds=offset_s)) // step + 1
    nxt = midnight + n * step + timedelta(seconds=offset_s)
    return max(5.0, (nxt - now).total_seconds())


class Runner:
    """Pętla doradcy + stan dla interfejsu. Jeden przebieg naraz; „Przelicz teraz” z GUI
    budzi pętlę wcześniej (store.wake). Błąd przebiegu nie zatrzymuje pętli."""

    def __init__(self, cfg: LiveConfig, client: HAClient, every_min: int, publish: bool = True,
                 cache_path: str | None = None, store=None, log=print, cfg_factory=None):
        from .store import Store
        self.cfg, self.every, self.publish, self.cache = cfg, every_min, publish, cache_path
        self.client = FA.Klient(client, lambda: self.cfg)      # sumy z kilku falowników; przy jednym nic nie zmienia
        # cfg_factory(): konfiguracja dodatku + zmiany urządzeń z interfejsu (wołane po każdej zmianie)
        self.cfg_factory = cfg_factory or (lambda: cfg)
        self.store = store or Store()
        self._log = log
        self._busy = threading.Lock()
        self._stop, self._step = threading.Event(), threading.Lock()     # zatrzymanie dodatku; krok strażnika w toku
        # Chwilowy brak połączenia z HA: pierwszy nieudany przebieg to jeszcze nie błąd (spokojny wpis +
        # ponowienie za 2 min); czerwony błąd i powiadomienie dopiero, gdy nie uda się drugi raz z rzędu.
        self._transient_fails = 0
        self._retry_soon = False
        self._hist: list[dict] = []             # przebiegi z ostatnich HISTORY_H godzin → sensor.emanager_historia
        if hasattr(client, "on_retry"):
            client.on_retry = self.log

    def log(self, msg) -> None:
        """msg: tekst albo {"pl", "en"} – w dzienniku dodatku po polsku/angielsku wg konfiguracji,
        w interfejsie w języku wybranym przełącznikiem PL/EN."""
        self._log(msg.get(self.cfg.lang) or msg.get("pl") if isinstance(msg, dict) else msg)
        self.store.log(msg)

    def stop(self) -> None:
        """Home Assistant zatrzymuje dodatek (aktualizacja, restart): dokończ to, co trwa, i wyjdź z run_forever()."""
        self._stop.set()
        self.store.wake.set()

    def wait_for_ha(self, tries: int = 60) -> None:
        # Po restarcie HA API wstaje chwilę później – czekamy spokojnie zamiast kończyć z błędem.
        for i in range(tries):
            try:
                self.client.ping()
                return
            except Exception as e:  # noqa: BLE001
                if i == 0:
                    self.log({"pl": f"[eManager] czekam na Home Assistant… ({e})",
                              "en": f"[eManager] waiting for Home Assistant… ({e})"})
                if self._stop.wait(10):
                    return

    def _remember(self, r, snap: dict, wrote) -> None:
        """Historia decyzji z ostatnich HISTORY_H godzin w sensor.emanager_historia – żeby po fakcie było widać,
        co eManager policzył w każdym przebiegu i co zapisał (sensory pokazują tylko ostatni przebieg).
        Błąd tutaj nigdy nie psuje przebiegu."""
        try:
            row = _history_row(r, snap, wrote, self.cfg)
            cut = r.now - timedelta(hours=HISTORY_H)
            self._hist = [h for h in self._hist if h["_t"] > cut][-(HISTORY_MAX - 1):] + [{**row, "_t": r.now}]
            if self.publish:
                rows = [{k: v for k, v in h.items() if k != "_t"} for h in reversed(self._hist)]   # najnowszy pierwszy
                import json as _json
                while len(rows) > 1 and len(_json.dumps(rows, ensure_ascii=False).encode()) > HISTORY_BYTES:
                    rows.pop()                                   # za duże – wypadają najstarsze
                self.client.publish(HISTORY_SENSOR, len(rows), {
                    "friendly_name": "eManager – historia decyzji", "icon": "mdi:history",
                    "godzin": HISTORY_H, "przebiegi": rows, "zaktualizowano": r.now.strftime("%Y-%m-%d %H:%M")})
                en = {"czas": "time", "bateria_proc": "battery_pct", "okno": "window", "prad_tou": "tou_current_a", "wybrano": "chosen",
                      "koszty_p": "costs_p", "slonce_24h_kwh": "solar_24h_kwh", "zmiany_teraz": "changes_now",
                      "zmiany_przed": "changes_before", "zapis": "written"}
                self.client.publish("sensor.emanager_decision_history", len(rows), {
                    "friendly_name": fname("decision_history", self.cfg.lang), "icon": "mdi:history", "hours": HISTORY_H,
                    "runs": [{en.get(k, k): v for k, v in row.items()} for row in rows], "updated": r.now.strftime("%Y-%m-%d %H:%M")})
        except Exception as e:  # noqa: BLE001
            self.log({"pl": f"[eManager] historia decyzji: {e}", "en": f"[eManager] decision history: {e}"})

    _stop_ladowania = None           # czy alarm ma poczekać, aż eManager skończy ładowanie (zatrzymanie.Zatrzymanie)
    _clock = None                    # stan zegara falownika (clock.Clock)
    _collector = None

    @property
    def collector(self):
        """Dowody na poprawność czujników (wspólne dla pętli i interfejsu)."""
        if self._collector is None:
            from .verify import Collector
            self._collector = Collector()
        return self._collector

    def run_now(self) -> bool:
        """Jeden przebieg. Zwraca False, gdy inny przebieg właśnie trwa."""
        from .snapshot import build, error_entry, history_entry
        if not self._busy.acquire(blocking=False):
            return False
        self.store.running = True
        t0 = _time.monotonic()
        try:
            if self.store.cfg_dirty:                      # zmiany urządzeń z interfejsu
                self.store.cfg_dirty = False
                self.cfg = self.cfg_factory()
                self.log({"pl": "[eManager] konfiguracja urządzeń zmieniona – przeliczam z nowymi ustawieniami",
                          "en": "[eManager] device setup changed – recalculating with the new settings"})
            self._keep_solar()
            rep = self.store.replay_copy() or {}
            tuned = (rep.get("autostrojenie") or {}).get("ryzyko")
            self.cfg = _with_measured_rt(self.cfg, self.store)    # zmierzona sprawność baterii → plan
            from . import pamiec as PA
            from .adapter import user_amps
            self.store.lang = getattr(self.cfg, "lang", "pl")          # nazwy encji w HA w języku aplikacji
            r = run_once(self.cfg, self.client, publish=self.publish, cache_path=self.cache, every_min=self.store.control_copy().get("interwal_min") or self.every, user_amps=user_amps(self.store.writes_copy()), moc=self._moc(),
                         archive=self.store.forecasts_copy(), past=self.store.learn_days, past_lost=self.store.learn_lost, risk_auto=tuned,
                         mode=self.store.control_copy().get("tryb"), outside=self._outside(),
                         previous=(was := _before(self.store.latest, self.cfg, self.local_now()))[0], previous_level=was[1], sell=self._sell(), axle=self._axle(),
                         devices=self._devices(), car={"ev": self.store.ev_copy(), "control": self.store.control_copy(), "eddi": self.store.eddi_copy(), "zapisy_dzis": PA.zapisane(self.store, self.local_now())},
                         intents=(zam := self.store.intents_copy()), prices=self.store.prices_copy(), measured=lambda rodzaj: OBW.typowy(self.store.obwody_copy(), rodzaj))
            if r.intents_state is not None:
                self.store.set_intents(r.intents_state, was=zam)
            try:                                                  # koszty obwodów, przebiegi, ostrzeżenia – nie mogą zatrzymać planu
                from . import obwody as OB
                r.obwody = OB.after_run(self.client, self.store, r.obwody, self.cfg, r.meter, r.now, r.tz, failed=any(k == "w.obwody" for k, _ in r.warning_keys))
            except Exception as e:  # noqa: BLE001
                r.obwody = None
                self.log({"pl": f"[eManager] obwody domu – błąd: {e}", "en": f"[eManager] home circuits – error: {e}"})
            dt = _time.monotonic() - t0
            snap = build(r, self.cfg, self.store, dt)
            self.store.set_result(snap, history_entry(r, snap, dt))
            _print(r, self.cfg, self.log, both=True)
            self._guard_plan(r, snap)
            wrote = self.auto_control(snap)
            self._transient_fails = 0
            self._remember(r, snap, wrote)
            if self.publish:
                from .apply import publish_writes
                publish_writes(self.client, self.store, r.now, self.cfg.lang)
            self.log({"pl": f"[eManager] przebieg trwał {dt:.0f} s", "en": f"[eManager] run took {dt:.0f} s"})
            if self.store.control.get("debug"):
                self.log(_debug_lines(snap))
            self.maybe_replay(r)
            self.maybe_tariffs(r)
            self._ceny_brak(snap, r.now)
            self._nauka_plik()
        except Exception as e:  # noqa: BLE001 – pętla ma działać dalej
            dt = _time.monotonic() - t0
            transient = getattr(e, "transient", False)
            self._transient_fails = self._transient_fails + 1 if transient else 0
            if transient and self._transient_fails == 1:
                # pierwszy raz z rzędu: HA chwilowo niedostępny (np. aktualizacja Supervisora) – bez błędu
                # i powiadomienia, zostaje ostatni dobry plan; ponowienie za 2 min. Drugi raz z rzędu → błąd.
                self._retry_soon = True
                self.log({"pl": f"[eManager] Home Assistant chwilowo niedostępny ({e}) – ponowię za 2 min; "
                                f"to jeszcze nie błąd, zostaje ostatni plan",
                          "en": f"[eManager] Home Assistant is briefly unavailable ({e}) – retrying in 2 min; "
                                f"not an error yet, the last plan stays"})
                return True
            text = {"pl": e.text("pl"), "en": e.text("en")} if isinstance(e, LiveError) else str(e)
            self.log({"pl": f"[eManager] BŁĄD: {text['pl'] if isinstance(text, dict) else text}",
                      "en": f"[eManager] ERROR: {text['en'] if isinstance(text, dict) else text}"})
            self.store.set_error(text, error_entry(text, dt),
                                 key=e.key if isinstance(e, LiveError) else None,
                                 items=e.items if isinstance(e, LiveError) else None)
            if self.publish:
                publish_error(self.client, str(e), self.store.control_copy().get("tryb"))
        finally:
            self.store.running = False
            self._busy.release()
        return True

    def _devices(self) -> list[dict]:
        from . import devices as DV
        return DV.all_devices(self.cfg, self.store.devices_copy())

    def _sell(self) -> dict | None:
        """Czy plan może liczyć na sprzedaż z baterii (sprzedaz.py). Błąd = nie może."""
        from . import devices as DV
        from . import sprzedaz as SP
        try:
            if SP.mode(self.store.control_copy()) == "wyl":
                return None
            SP.check(self.client, self.store, self.cfg, DV.all_devices(self.cfg, self.store.devices_copy()), self.client.states(), self.local_now())
            return SP.for_plan(self.store, self.local_now())
        except Exception as e:  # noqa: BLE001 – plan ma powstać także bez sprzedaży
            self.log({"pl": f"[eManager] sprzedaż z baterii – błąd: {e}", "en": f"[eManager] battery export – error: {e}"})
            return None

    def _axle(self) -> dict | None:
        """Płatne wezwanie sieci dla planu (wezwania.py). Błąd = plan bez niego."""
        from . import sprzedaz as SP
        from . import wezwania as WZ
        try:
            devs = self._devices()
            if WZ.ustawienia(WZ.urzadzenie(devs))["kto"] == "emanager":
                SP.check(self.client, self.store, self.cfg, devs, self.client.states(), self.local_now())
            return WZ.dla_planu(self.store, devs, self.cfg)
        except Exception as e:  # noqa: BLE001
            self.log({"pl": f"[eManager] wezwania Axle – błąd: {e}", "en": f"[eManager] Axle events – error: {e}"})
            return None

    def _keep_solar(self) -> None:
        """Aktualizacja z wersji, która sama znajdowała Solcast: wpisz go raz do Urządzeń, żeby plan go nie stracił."""
        from . import devices as DV
        ov, added = DV.keep_solar(self.cfg, self.store.devices_copy(), self.client, self.store.forecasts_copy(), self.local_now().date())
        if ov is None:
            return
        self.store.set_devices(ov, bool(added))
        if added:
            self.cfg = self.cfg_factory()
            names = ", ".join(added)
            self.log({"pl": f"[eManager] Solcast, z którego plan dotąd korzystał, jest teraz wpisany w Urządzenia → Pogoda i prognoza słońca: {names}",
                      "en": f"[eManager] Solcast, which the plan has been using, is now set in Devices → Weather and solar forecast: {names}"})

    def _chroni(self, r) -> bool:
        """Czy plan trzyma teraz ładowanie w taniej porze, żeby chronić pamięć falownika (pamiec.py)."""
        from . import pamiec as PA
        c = self.store.control_copy()
        return bool(getattr(r, "kilka_por", False) and c.get("tryb") in ("sterowanie", "proba") and not PA.wiecej(self.cfg, c, now=r.now))

    def maybe_replay(self, r, force: bool = False) -> None:
        """Raz na dobę (i po zmianie urządzeń): powtórka minionych dni na prawdziwych danych
        + autostrojenie. W tle – plan i interfejs działają w tym czasie normalnie."""
        rep = self.store.replay or {}
        if self.store.replay_running or (not force and rep.get("policzono", "")[:10] == r.now.strftime("%Y-%m-%d")):
            return
        from . import pamiec as PA
        from .drivers import controller
        from .replay import Replayer, pamiec
        cfg = replace(self.cfg, battery_min_pct=r.min_inverter) if getattr(r, "min_inverter", None) is not None else self.cfg
        cfg = replace(cfg, battery_taper=getattr(r, "taper", ()), battery_moc_w=getattr(r, "moc_w", None))
        args = (cfg, self.store.forecasts_copy(), list(r.actual), list(r.soc_hist), dict(r.inv_changes),
                r.solar_err, sp[:2] if r.learned and (sp := r.learned.pv_spread()) else None)
        toczone, chron, czesto = bool(r.za_planem), self._chroni(r), bool(r.czesto)
        now = r.now

        def work():
            self.store.replay_running = True
            t0 = _time.monotonic()
            try:
                out = Replayer(*args, toczone=toczone, chron=chron, czesto=czesto, stanie=bool(r.stanie)).run(now)
                if getattr(r, "kilka_por", False) and controller(getattr(cfg, "inverter_brand", None)) is None:
                    out["pamiec"] = pamiec(args, toczone, out, now, PA.czesto(self.store.control_copy()))      # ile dałoby więcej zapisów, na danych tego domu
                self.store.set_replay(out)
                sec = _time.monotonic() - t0
                self.log({"pl": f"[eManager] powtórka {len(out['dni'])} dni i autostrojenie: {sec:.0f} s",
                          "en": f"[eManager] replay of {len(out['dni'])} days and self-tuning: {sec:.0f} s"})
            except Exception as e:  # noqa: BLE001
                self.log({"pl": f"[eManager] powtórka nieudana: {e}", "en": f"[eManager] replay failed: {e}"})
            finally:
                self.store.replay_running = False
        threading.Thread(target=work, daemon=True, name="emanager-powtorka").start()

    # ---- porównanie taryf i kalkulator roku: w tle, jedno naraz; nowe liczenie przerywa poprzednie
    _sim_cfg = _sim_miejsce = _sim_stop = None

    def maybe_tariffs(self, r) -> None:
        self._sim_cfg = replace(self.cfg, battery_min_pct=r.min_inverter) if getattr(r, "min_inverter", None) is not None else self.cfg
        self._sim_cfg = replace(self._sim_cfg, battery_taper=getattr(r, "taper", ()), battery_moc_w=getattr(r, "moc_w", None))
        self._sim_miejsce = r.polozenie
        t = getattr(r, "tariff", None) or self.cfg.tariff       # ceny z integracji zna tylko przeliczenie, nie ustawienia
        self._sim_cfg = replace(self._sim_cfg, tariff=t)
        self.store.record_prices(t.half_hourly, t.half_hourly_export)
        T = self.store.tariffs_copy()
        # raz na dobę (doszedł nowy dzień), dopiero po powtórce minionych dni
        if T.get("lista") and self.store.sim is None and not self.store.replay_running and str(T.get("policzono", ""))[:10] != r.now.strftime("%Y-%m-%d"):
            self.compare_tariffs()

    def _sim(self, co: str, work) -> None:
        if self._sim_stop is not None:
            self._sim_stop.set()
        self._sim_stop = stop = threading.Event()
        self.store.sim = {"co": co, "proc": 0}

        def go():
            blad = None
            try:
                work(lambda p: None if stop.is_set() else setattr(self.store, "sim", {"co": co, "proc": p}), stop.is_set)
            except Exception as e:  # noqa: BLE001 – porównanie nie może zatrzymać planu
                blad = getattr(e, "msg", None) or {"pl": f"Nie udało się policzyć: {e}", "en": f"Couldn't calculate: {e}"}
                self.log({"pl": f"[eManager] porównanie taryf: {blad['pl']}", "en": f"[eManager] tariff comparison: {blad['en']}"})
            if not stop.is_set():
                if blad:
                    self.store.set_tariffs(**({"rok": {"blad": blad}} if co == "rok" else {"wynik": {"blad": blad}}))
                self.store.sim = None
        threading.Thread(target=go, daemon=True, name="emanager-taryfy").start()

    def _sale_floor(self) -> float | None:
        s = (self.store.snapshot() or {}).get("sprzedaz") or {}
        return s.get("min_soc") if s.get("aktywna") else None

    def compare_tariffs(self) -> bool:
        from . import taryfy as TA
        if self._sim_cfg is None:
            return False
        now, args = self.local_now(), (self._sim_cfg, self.store.tariffs_copy().get("lista") or [], self.store.halves_copy(), self.store.prices_copy())

        def work(postep, stop):
            w = TA.porownaj(*args, now.date(), self._sale_floor(), postep, stop)
            if w is not None and not stop():
                self.store.set_tariffs(wynik=w, policzono=now.strftime("%Y-%m-%dT%H:%M"))
        self._sim("taryfy", work)
        return True

    def calc_year(self, body: dict) -> bool:
        from . import data as D
        from . import taryfy as TA
        z = TA.zmiana(body)                                 # zły wpis: błąd od razu, zanim cokolwiek się liczy
        if self._sim_cfg is None:
            return False
        cfg, now, (lat, lon, tz) = self._sim_cfg, self.local_now(), self._sim_miejsce
        niebo = lambda t: D.clear_sky_kwh(t, ZoneInfo(tz), lat, lon, float(cfg.pv_kwp or 0))      # noqa: E731

        def work(postep, stop):
            baza = TA.rok_domu(cfg, self.store.days_copy(), self.store.halves_copy(), niebo, now.date(), z["zuzycie_rok"])
            if baza is None:
                raise TA.TariffError("Potrzebne są co najmniej 3 pełne dni pomiarów.", "At least 3 full days of readings are needed.")
            w = TA.policz_rok(cfg, self.store.tariffs_copy().get("lista") or [], baza, z, self.store.prices_copy(), self._sale_floor(), postep, stop)
            if w is not None and not stop():
                self.store.set_tariffs(rok={**w, "policzono": now.strftime("%Y-%m-%dT%H:%M")})
        self._sim("rok", work)
        return True

    def _moc(self) -> list:
        """Moc ładowania i rozładowania ustawiona w falowniku z własnym sterownikiem (GivEnergy, Deye, Huawei…) – dla planu."""
        try:
            from . import devices as DV
            from . import moc as MC
            br = getattr(self.cfg, "inverter_brand", None)
            return MC.read(self.client, br, DV.all_devices(self.cfg, self.store.devices_copy()), self.client.states()) if br in MC.POLA else []
        except Exception as e:  # noqa: BLE001 – bez tego plan liczy z mocy z ustawień
            self.log({"pl": f"[eManager] moc falownika – błąd: {e}", "en": f"[eManager] inverter power – error: {e}"})
            return []

    def local_now(self) -> datetime:
        """Czas lokalny domu (strefa z HA) – kontener dodatku pracuje w UTC, a plan i taryfa w czasie lokalnym."""
        if getattr(self, "_tz", None) is None:
            try:
                self._tz = ZoneInfo((self.client._req("GET", "/api/config") or {}).get("time_zone", "Europe/London"))
            except Exception:  # noqa: BLE001
                return datetime.now()
        return datetime.now(self._tz).replace(tzinfo=None)

    _selling = False
    _duzo = None             # dzień, w którym ostrzeżenie o liczbie zapisów trafiło już do logu

    def watch_once(self, wd, now=None) -> dict | None:
        """Jeden krok strażnika: odczyt na żywo → porównanie z planem → alarm (z opóźnieniem 3 min)."""
        from . import flow as FL
        from . import devices as DV
        now = now or self.local_now()
        cfg = self.cfg
        states = self.client.states()
        trend = 0
        try:                                                  # kierunek % baterii z ostatnich 20 min
            rows = [float(v) for _, v in self.client.history([cfg.entities.soc], datetime.now(ZoneInfo("UTC")) - timedelta(minutes=20),
                                                             datetime.now(ZoneInfo("UTC"))).get(cfg.entities.soc, [])
                    if v not in (None, "unknown", "unavailable")]
            trend = 0 if len(rows) < 2 or abs(rows[-1] - rows[0]) < 0.5 else (1 if rows[-1] > rows[0] else -1)
        except Exception:  # noqa: BLE001
            pass
        try:                                                  # numery ładowarek OCPP: po nich poznajemy, że ta sama jest dodana też przez chmurę
            from . import ladowarki as LA
            from . import sterowniki as SW
            if any(d.get("kategoria") == "ev" for d in (self.store.devices_copy() or {}).get("dodatkowe", [])):
                SW.registry(self.client)
                LA.numery(states)
        except Exception as e:  # noqa: BLE001
            self.log({"pl": f"[eManager] numer ładowarki – błąd: {e}", "en": f"[eManager] charger serial – error: {e}"})
        f = FL.compute(states, cfg, DV.all_devices(cfg, self.store.devices_copy()), trend, now=now)
        plan_state = FL.plan_state_now(self.store.snapshot(), now)
        # cztery odczyty co do wata takie same przez kilka minut: licznik się zaciął (chmura odświeża co 5 minut, więc krócej to nic złego)
        sig = tuple(f.get(k) for k in ("siec", "dom", "pv", "bateria"))
        if sig != getattr(self, "_odczyt", (None, None))[0]:
            stal = (now - self._odczyt[1]).total_seconds() if hasattr(self, "_odczyt") else 0
            if 0 < stal < FROZEN_S:                            # jak często ten licznik zwykle się odświeża
                self._rytm = [*getattr(self, "_rytm", []), stal][-20:]
            self._odczyt = (sig, now)
        rytm = getattr(self, "_rytm", [])
        prog = min(FROZEN_S, max(FROZEN_MIN_S, 2 * max(rytm))) if len(rytm) >= 10 else FROZEN_S      # szybki licznik: stoi już po 2,5 minuty
        if all(not v or v % 100 == 0 for v in sig):            # odczyt zaokrąglony do 0,1 kW: spokojny dom naprawdę potrafi stać na tych samych liczbach
            prog = FROZEN_ZGRUBNY_S
        f["zaciety"] = any(sig) and (now - self._odczyt[1]).total_seconds() >= prog
        f["zaciety_od"] = self._odczyt[1]
        f["dom_szczyt_w"] = (self.store.snapshot() or {}).get("dom_szczyt_w")
        from . import okna as OK
        f["ladowanie_w"] = 1000 * (((self.store.snapshot() or {}).get("ladowanie") or {}).get("typowa_moc_kw") or 0)
        f["laduje_plan"] = plan_state == "charge" or OK.bateria_stoi(cfg, self.store.snapshot(), states, now)      # albo falownik jest w swoim oknie ładowania
        from . import wezwania as WZ
        try:                                                  # płatne wezwanie sieci: przed wszystkim, bo zmienia, co wolno innym
            devs = DV.all_devices(cfg, self.store.devices_copy())
            self.store.axle_ust = WZ.ustawienia(WZ.urzadzenie(devs))
            WZ.krok(self.store, devs, states, f, getattr(self, "_tz", None) or now.tzinfo or ZoneInfo("Europe/London"), now, self.notice)
        except Exception as e:  # noqa: BLE001 – wezwanie nie może zatrzymać strażnika
            self.log({"pl": f"[eManager] wezwania Axle – błąd: {e}", "en": f"[eManager] Axle events – error: {e}"})
        obcy = WZ.zajety(self.store, now)                     # falownikiem steruje teraz Axle
        try:                                                  # ustawienia falownika zmienione poza eManager (wszystkie marki)
            if not obcy:                                      # zmiany Axle nie są cudze; co po nim zostanie, wyjdzie zaraz potem
                self.guard_step(states, now)
        except Exception as e:  # noqa: BLE001 – pilnowanie ustawień nie może zatrzymać strażnika
            self.log({"pl": f"[eManager] zmiany poza eManager – błąd: {e}", "en": f"[eManager] outside changes – error: {e}"})
        try:                                                  # nowe godziny albo sesja Octopus, ostrzeżenie pogodowe: plan od razu
            from . import burza as BZ
            from . import octopus_dod as OD
            devs, tz = DV.all_devices(cfg, self.store.devices_copy()), getattr(self, "_tz", None) or now.tzinfo or ZoneInfo("Europe/London")
            sig = (OD.podpis(devs, states, tz, now), BZ.ostrzezenie(devs, states, tz, now), WZ.podpis(self.store))
            if sig != getattr(self, "_dodatki", (None, None, None)) and self.event_wake({"pl": "zmiana u Octopusa, Axle albo w ostrzeżeniach pogodowych", "en": "a change at Octopus, Axle or in weather warnings"}):
                self._dodatki = sig
            z = OD.zapisz_sie(self.client, self.store, devs, states, tz, now, self.notice)      # tylko z włączonym „dolacz”
            if z:
                self.log({"pl": f"[eManager] Octopus: {z['pl']}", "en": f"[eManager] Octopus: {z['en']}"})
        except Exception as e:  # noqa: BLE001
            self.log({"pl": f"[eManager] Octopus i pogoda – błąd: {e}", "en": f"[eManager] Octopus and weather – error: {e}"})
        from . import sprzedaz as SALE
        ct = {}
        try:                                                  # główny CT bez odczytów: auto, bateria, woda i pompa zostają w granicach bezpiecznika
            from . import bezpiecznik as BC
            ct = BC.krok(self.client, self.store, cfg, DV.all_devices(cfg, self.store.devices_copy()), states, f, now, self.notice)
        except Exception as e:  # noqa: BLE001 – nie może zatrzymać strażnika
            self.log({"pl": f"[eManager] odczyty głównego CT – błąd: {e}", "en": f"[eManager] main CT readings – error: {e}"})
        try:                                                  # brak odczytu z paneli w dzień: powiedz o tym
            from . import panele as PN
            PN.krok(self.store, cfg, f, now, self.notice)
        except Exception as e:  # noqa: BLE001 – nie może zatrzymać strażnika
            self.log({"pl": f"[eManager] odczyt paneli – błąd: {e}", "en": f"[eManager] panel reading – error: {e}"})
        sale = SALE.holding(self.store, now)                  # sprzedaż trwa albo zaraz ruszy: nic innego samo się nie włącza
        share = None                                          # rozdzielacz nadwyżki: jedna decyzja dla auta i grzałki
        try:
            from . import rozdzielacz as RZ
            z = RZ.krok(self.store, cfg, DV.all_devices(cfg, self.store.devices_copy()), states, f, self.store.snapshot(), now, sale)
            share = z["przydzial"] if z["steruje"] else None
        except Exception as e:  # noqa: BLE001 – bez rozdzielacza auto i grzałka działają po staremu
            self.log({"pl": f"[eManager] rozdzielacz nadwyżki – błąd: {e}", "en": f"[eManager] surplus sharing – error: {e}"})
        try:                                                  # ładowarka auta (tryb Sterowanie / Próba)
            from . import ev as EV
            EV.step(self.client, self.store, cfg, DV.all_devices(cfg, self.store.devices_copy()), states, f, now, self.notice, selling=sale, przydzial=share)
        except Exception as e:  # noqa: BLE001 – ładowarka nie może zatrzymać strażnika
            self.log({"pl": f"[eManager] ładowarka – błąd: {e}", "en": f"[eManager] charger – error: {e}"})
        try:                                                  # grzałka ciepłej wody / Eddi (tryb Sterowanie / Próba)
            from . import eddi as ED
            ED.step(self.client, self.store, cfg, DV.all_devices(cfg, self.store.devices_copy()), states,
                    self.store.snapshot(), now, self.notice, flow=f, selling=sale, przydzial=share)
        except Exception as e:  # noqa: BLE001 – grzałka nie może zatrzymać strażnika
            self.log({"pl": f"[eManager] grzałka – błąd: {e}", "en": f"[eManager] immersion – error: {e}"})
        try:                                                  # słońce idzie do sieci przy pełnej baterii: podpowiedź, co włączyć
            from . import nadmiar as ND
            self.store.nadmiar = ND.na_zywo(self.store, f, D.pct((states.get(cfg.entities.soc) or {}).get("state")), sale, now)
        except Exception as e:  # noqa: BLE001 – podpowiedź nie może zatrzymać strażnika
            self.log({"pl": f"[eManager] nadmiar słońca – błąd: {e}", "en": f"[eManager] spare sun – error: {e}"})
        try:                                                  # pompa ciepła: przed sprzedażą, żeby zdążyła zwolnić prąd
            from . import pompa_ster as PS
            PS.step(self.client, self.store, cfg, DV.all_devices(cfg, self.store.devices_copy()), states, now, BC.pompa_zamiar(ct, PS.zamiar(self.store, now)), self.notice)
        except Exception as e:  # noqa: BLE001 – pompa nie może zatrzymać strażnika
            self.log({"pl": f"[eManager] pompa ciepła – błąd: {e}", "en": f"[eManager] heat pump – error: {e}"})
        selling = True                                        # błąd sprzedaży: ładowanie też czeka minutę
        try:                                                  # sprzedaż z baterii; dopóki trwa, sterownik ładowania czeka
            from . import eddi as ED
            from . import sprzedaz as SP
            r = SP.step(self.client, self.store, cfg, DV.all_devices(cfg, self.store.devices_copy()), states,
                        self.store.snapshot(), now, self.notice, f,
                        ready=lambda: ED.ready_for_sale(self.client, self.store, cfg, DV.all_devices(cfg, self.store.devices_copy()), states,
                                                        self.store.snapshot(), now, self.notice, f))
            was, selling = self._selling, bool(r) and r["stan"] in ("sprzedaje", "konczy")
            self._selling, zmiana = selling, was != selling
            selling = selling or obcy                         # Axle steruje falownikiem: sterowniki ładowania też czekają
            if zmiana:
                self.log({"pl": "[eManager] sprzedaż z baterii: " + ("start" if self._selling else "koniec"), "en": "[eManager] battery export: " + ("started" if self._selling else "finished")})
                self.store.wake.set()
        except Exception as e:  # noqa: BLE001 – sprzedaż nie może zatrzymać strażnika
            selling = obcy or bool(self.store.sale_copy().get("trwa"))
            self.log({"pl": f"[eManager] sprzedaż z baterii – błąd: {e}", "en": f"[eManager] battery export – error: {e}"})
        try:                                                  # falownik GivEnergy / GivTCP (sloty + docelowy SOC)
            from .drivers import controller as _ctrl
            if _ctrl(getattr(cfg, "inverter_brand", None)) == "givtcp" and not selling:
                from . import givtcp as GT
                GT.step(self.client, self.store, cfg, DV.all_devices(cfg, self.store.devices_copy()), states,
                        self.store.snapshot(), now, self.notice)
        except Exception as e:  # noqa: BLE001 – GivTCP nie może zatrzymać strażnika
            self.log({"pl": f"[eManager] GivTCP – błąd: {e}", "en": f"[eManager] GivTCP – error: {e}"})
        try:                                                  # inne falowniki (Deye, Huawei, Fox, Sunsynk, Sigenergy, SolarEdge…)
            from . import sterowniki as SW
            r = None if selling else SW.step(self.client, self.store, cfg, DV.all_devices(cfg, self.store.devices_copy()), states,
                                             self.store.snapshot(), now, self.notice)
            if r and r.get("stan") == "zapis":
                self.log({"pl": f"[eManager] falownik: zapisano {r['zmiany']} ustawień", "en": f"[eManager] inverter: wrote {r['zmiany']} settings"})
        except Exception as e:  # noqa: BLE001 – sterownik falownika nie może zatrzymać strażnika
            self.log({"pl": f"[eManager] sterowanie falownikiem – błąd: {e}", "en": f"[eManager] inverter control – error: {e}"})
        try:                                                  # drugi falownik tej samej marki: ustawienia takie jak w głównym
            for w in ([] if selling else FA.krok(self.client, self.store, cfg, now, self.notice, DV.all_devices(cfg, self.store.devices_copy()))):
                self.log({"pl": f"[eManager] {w['opis']['pl']} ({w['wynik']})", "en": f"[eManager] {w['opis']['en']} ({w['wynik']})"})
        except Exception as e:  # noqa: BLE001 – drugi falownik nie może zatrzymać strażnika
            self.log({"pl": f"[eManager] drugi falownik – błąd: {e}", "en": f"[eManager] second inverter – error: {e}"})
        try:                                                  # licznik zapisów do pamięci falownika – tylko ostrzeżenie
            from . import zapisy as ZP
            if ZP.warn(self.store, now, getattr(cfg, "inverter_brand", None), self.notice) and self._duzo != now.date():
                self._duzo = now.date()
                z = ZP.stats(self.store, now, getattr(cfg, "inverter_brand", None))
                self.log({"pl": f"[eManager] dużo zapisów do falownika dziś: {z['dzis']} (średnio {z['srednio']} na dobę)",
                          "en": f"[eManager] many inverter writes today: {z['dzis']} (average {z['srednio']} a day)"})
        except Exception as e:  # noqa: BLE001 – licznik nie może zatrzymać strażnika
            self.log({"pl": f"[eManager] licznik zapisów – błąd: {e}", "en": f"[eManager] write counter – error: {e}"})
        problem = FL.check(plan_state, f, trend)
        try:                                                  # zegar falownika: ładowanie tuż przed oknem to nie awaria
            from . import clock as CK
            if self._clock is None:
                self._clock = CK.Clock()
            aware = now if now.tzinfo else now.replace(tzinfo=getattr(self, "_tz", None) or ZoneInfo("Europe/London"))
            mine, ck = self._clock.step(self.store, states, dict(cfg.entities.inverter or {}), aware, problem, cfg.cheap_window)
            if mine:
                problem = None
            if CK.notify_due(self.store, ck, aware):
                m = CK.message(ck, states)
                self.log({"pl": f"[eManager] ZEGAR: {m['pl']}", "en": f"[eManager] CLOCK: {m['en']}"})
                self.notice(f"zegar:{now:%Y-%m-%d}", m["pl"], m["en"])
        except Exception as e:  # noqa: BLE001 – kontrola zegara nie może zatrzymać strażnika
            self.log({"pl": f"[eManager] zegar falownika – błąd: {e}", "en": f"[eManager] inverter clock – error: {e}"})
        try:                                                  # dowody, że wybrane czujniki są właściwe
            new = self.collector.tick(self.store, DV.all_devices(cfg, self.store.devices_copy()), states, f, now)
            if new:
                self.log({"pl": f"[eManager] potwierdzone czujniki: {', '.join(new)}", "en": f"[eManager] sensors confirmed: {', '.join(new)}"})
        except Exception as e:  # noqa: BLE001
            self.log({"pl": f"[eManager] sprawdzanie czujników – błąd: {e}", "en": f"[eManager] sensor check – error: {e}"})
        try:                                                  # po taniej taryfie zwykły prąd ładowania wraca do falownika od razu
            from .zatrzymanie import oddaj_prad
            if not selling and not self.store.ev_copy().get("ogranicz") and not (self.store.snapshot() or {}).get("okna_toczone"):
                w = oddaj_prad(self.client, self.store, cfg, states, now, self.notice)
                if w:
                    self.log({"pl": f"[eManager] STEROWANIE: po taniej taryfie – {w['opis']['pl']} ({w['wynik']})",
                              "en": f"[eManager] CONTROL: after the cheap hours – {w['opis']['en']} ({w['wynik']})"})
        except Exception as e:  # noqa: BLE001 – nie może zatrzymać strażnika
            self.log({"pl": f"[eManager] powrót prądu ładowania – błąd: {e}", "en": f"[eManager] restoring the charge current – error: {e}"})
        start = None
        try:                                                  # eManager sam dopiero kończy ładowanie: alarm czeka na potwierdzenie
            from .zatrzymanie import Zatrzymanie
            if self._stop_ladowania is None:
                self._stop_ladowania = Zatrzymanie()
            z = self._stop_ladowania
            problem, budz = z.step(self.store, self.store.snapshot(), f, now, problem)
            start = z.od
            if budz and self.event_wake({"pl": "kończę ładowanie baterii", "en": "ending the battery charge"}):
                z.obudzone = budz
        except Exception as e:  # noqa: BLE001 – bez tego alarm działa po staremu
            self.log({"pl": f"[eManager] koniec ładowania – błąd: {e}", "en": f"[eManager] end of charging – error: {e}"})
        alarm = wd.step(problem, now, f, plan_state)
        if alarm and start and problem:
            alarm["od"] = start.strftime("%H:%M")             # prawdziwy początek, także gdy alarm czekał
        prev = getattr(self.store, "alarm", None)
        self.store.alarm = alarm
        if alarm and not prev:
            self.event_wake({"pl": "bateria nie trzyma się planu", "en": "the battery isn't following the plan"})
        # samochód podłączony / odłączony albo zmiana stanu ładowarki → przelicz od razu
        sig = []
        for d in DV.all_devices(cfg, self.store.devices_copy()):
            if d.get("kategoria") == "ev":
                for r in ("podlaczony", "stan"):
                    e = (d.get("encje") or {}).get(r)
                    if e:
                        sig.append((e, (states.get(e) or {}).get("state")))
        old = getattr(self, "_ev_sig", None)
        self._ev_sig = sig
        if old is not None and sig and sig != old:
            self.event_wake({"pl": "zmiana stanu ładowarki samochodu", "en": "the EV charger changed state"})
        if alarm and not prev:
            self.log({"pl": f"[eManager] ALARM: {tx(alarm['klucz'], 'pl')} (od {alarm['od']})",
                      "en": f"[eManager] ALARM: {tx(alarm['klucz'], 'en')} (since {alarm['od']})"})
        elif prev and not alarm:
            self.log({"pl": "[eManager] alarm minął – bateria znowu zgodnie z planem",
                      "en": "[eManager] alarm cleared – the battery is following the plan again"})
        if self.publish and (bool(alarm) != bool(prev) or alarm):
            try:
                self.client.publish("sensor.emanager_alarm", "problem" if alarm else "ok", {
                    "friendly_name": "eManager – alarm baterii", "icon": "mdi:battery-alert" if alarm else "mdi:battery-check",
                    "opis": tx(alarm["klucz"], cfg.lang) if alarm else None, "od": alarm["od"] if alarm else None,
                    "bateria_w": alarm["bateria_w"] if alarm else None, "plan": alarm["plan"] if alarm else None,
                    "description": tx(alarm["klucz"], cfg.lang) if alarm else None, "since": alarm["od"] if alarm else None,
                    "battery_w": alarm["bateria_w"] if alarm else None})
            except Exception:  # noqa: BLE001
                pass
        return alarm

    def event_wake(self, why: dict, min_gap_s: float = 120.0) -> bool:
        """Przelicz od razu, bo coś się stało (nie częściej niż co 2 min – bez lawiny przeliczeń)."""
        t = _time.monotonic()
        if t - getattr(self, "_last_event", -1e9) < min_gap_s:
            return False
        self._last_event = t
        self.log({"pl": f"[eManager] przeliczam od razu: {why['pl']}", "en": f"[eManager] recalculating now: {why['en']}"})
        self.store.wake.set()
        return True

    def _outside(self) -> frozenset:
        from .pilnuj import outside
        try:
            return outside(self.store)
        except Exception:  # noqa: BLE001 – bez tego plan liczy jak dotąd
            return frozenset()

    def _guard_plan(self, r, snap: dict) -> None:
        """Po przeliczeniu: czego plan chce w ustawieniach zmienionych poza eManager. Marki z własnym sterownikiem robią to same."""
        from . import apply as AP
        from .adapter import _w as win_txt
        from .drivers import can_write, controller
        try:
            brand, cw = getattr(self.cfg, "inverter_brand", None), self.cfg.cheap_window
            if controller(brand) is None:
                AP.guard_plan(self.store, snap, win_txt(*cw), r.now, self.local_now(), flat=cw[0] == cw[1] or not can_write(brand),
                              only={"max_rozl"} if snap.get("okna_toczone") else None)
            self.guard_notices(self.local_now())
        except Exception as e:  # noqa: BLE001 – nie może zatrzymać planu
            self.log({"pl": f"[eManager] zmiany poza eManager – błąd: {e}", "en": f"[eManager] outside changes – error: {e}"})

    def guard_notices(self, now) -> None:
        from . import pilnuj as PI
        for key, pl, en in PI.messages(self.store, now):
            self.notice(key, pl, en)

    def guard_step(self, states: dict, now: datetime) -> None:
        """Co minutę: czy ktoś zmienił ustawienia falownika poza eManager (pilnuj.py)."""
        from . import devices as DV
        from . import pilnuj as PI
        from . import sterowniki as SW
        from .drivers import can_write, controller
        brand, own = getattr(self.cfg, "inverter_brand", None), controller(getattr(self.cfg, "inverter_brand", None))
        devs = DV.all_devices(self.cfg, self.store.devices_copy())
        es = SW.inverter_entities(brand, devs, states, SW.registry(self.client)) if own else None
        rows = PI.readings(brand, dict(self.cfg.entities.inverter or {}), states, devs, es)
        c = self.store.control_copy()
        ctl = c.get("tryb") in ("sterowanie", "proba") and (c.get("urzadzenia") or {}).get("falownik")
        if own and not (ctl and can_write(brand)):             # sterownik tej marki teraz nie pracuje: tylko informacja o zmianie
            rows = {k: {**r, "auto": False} for k, r in rows.items()}
        new = PI.tick(self.store, rows, now, brand)
        for x in new:
            self.log({"pl": f"[eManager] zmiana poza eManager: {x['co']['pl']}: {x['bylo']} → {x['ustaw']}",
                      "en": f"[eManager] changed outside eManager: {x['co']['en']}: {x['bylo']} → {x['ustaw']}"})
        if PI.wants_run(self.store, now, bool(new), own is None) and self.event_wake(
                {"pl": "ustawienia falownika zmienione poza eManager", "en": "inverter settings changed outside eManager"}):
            PI.woke(self.store, now)
        self.guard_notices(now)

    def auto_control(self, snap: dict) -> dict | None:
        """Tryb Sterowanie: po przeliczeniu zapisz potrzebny powrót okna TOU do taniego okna (apply.auto)."""
        from . import apply as AP
        from .adapter import _w as win_txt
        try:
            from .drivers import can_write, controller
            brand = getattr(self.cfg, "inverter_brand", None)
            if not can_write(brand):                                       # Deye / Huawei: tylko odczyt i rady
                return None
            if self.store.ev_copy().get("ogranicz"):                       # bez odczytu z CT ładowanie jest zmniejszone: plan go nie cofa
                return None
            if self.store.sale_copy().get("trwa"):                         # sprzedaż z baterii: ustawienia ładowania poczekają (jej koniec budzi przeliczenie)
                return None
            from . import wezwania as WZ
            if WZ.zajety(self.store, self.local_now()):                    # płatne wezwanie w trybie, w którym falownikiem steruje Axle
                return None
            if controller(brand) in ("givtcp", "profil"):                  # własny sterownik w pętli strażnika (givtcp / sterowniki)
                return None
            if self.cfg.cheap_window[0] == self.cfg.cheap_window[1]:       # jedna cena całą dobę: nie ma taniego okna do ustawienia
                return None
            cap = None                                               # bez limitu zapisów (18 gru) – chroni wykrywanie pętli
            if self.store.control_copy().get("tryb") == "proba":     # Próba: ta sama decyzja, tylko wpis do dziennika
                d = AP.dry_run(self.client, self.store, dict(self.cfg.entities.inverter or {}), snap,
                               win_txt(*self.cfg.cheap_window), self.local_now(), cap=cap)
                if d:
                    self.log({"pl": f"[eManager] PRÓBA: Sterowanie by teraz zapisało {d['ile']} wartości ({d['stan']})",
                              "en": f"[eManager] TRIAL: Control would now write {d['ile']} values ({d['stan']})"})
                return None
            e = AP.auto(self.client, self.store, dict(self.cfg.entities.inverter or {}), snap,
                        win_txt(*self.cfg.cheap_window), self.local_now(), self.notice, cap=cap)
            lp = self.store.control_copy().get("petla")
            if lp and self.store.control_copy().get("tryb") != "sterowanie" and lp.get("zalogowano") is not True:
                self.store.control["petla"] = {**lp, "zalogowano": True}
                self.log({"pl": f"[eManager] PĘTLA: {lp.get('rola')} przestawiane tam i z powrotem ({lp.get('zapisy')} zapisów w "
                                f"{AP.LOOP_H} h) – Sterowanie wyłączone, tryb Doradca. Włącz je ponownie w Ustawieniach.",
                          "en": f"[eManager] LOOP: {lp.get('rola')} flipped back and forth ({lp.get('zapisy')} writes in "
                                f"{AP.LOOP_H} h) – Control switched off, Advisor mode. Switch it back on in Settings."})
        except AP.ApplyError as ex:
            self.log({"pl": f"[eManager] sterowanie: {ex.msg['pl']}", "en": f"[eManager] control: {ex.msg['en']}"})
            return None
        except Exception as ex:  # noqa: BLE001 – automatyka nie może zatrzymać pętli
            self.log({"pl": f"[eManager] sterowanie – błąd: {ex}", "en": f"[eManager] control – error: {ex}"})
            return None
        if e:
            self.log({"pl": f"[eManager] STEROWANIE: zapis do falownika – {e['opis']['pl']} ({e['wynik']})",
                      "en": f"[eManager] CONTROL: write to the inverter – {e['opis']['en']} ({e['wynik']})"})
        return e

    def _ceny_brak(self, snap: dict, now) -> None:
        """Ceny z integracji nie przychodzą drugi przebieg z rzędu: jedno powiadomienie na dobę (na ekranie widać to od razu)."""
        k = next((i for i, x in enumerate(snap.get("ostrzezenia_klucze") or []) if x in ("w.no_prices", "w.no_prices_avg")), None)
        self._bez_cen = 0 if k is None else getattr(self, "_bez_cen", 0) + 1
        if self._bez_cen >= 2:
            t = snap["ostrzezenia"]
            self.notice(f"ceny_brak:{now:%Y-%m-%d}", t["pl"][k], t["en"][k])

    def _nauka_plik(self) -> None:
        """Uszkodzony plik z nauką to awaria: jedno powiadomienie, ponawiane przy każdym przeliczeniu, dopóki gdzieś nie dojdzie."""
        if self.store.learn_lost and not self.store.learn_told and self.notice("nauka_plik:1", tx("w.learn_lost", "pl"), tx("w.learn_lost", "en")):
            self.store.learn_reported()

    def _wyslij(self, title: str, msg: str, awaria: bool) -> int:
        """Na każdy wybrany telefon; błąd jednego nie blokuje reszty. Awaria, która nie doszła nigdzie, trafia do powiadomień Home Assistant."""
        from . import notify as NT
        sent, cele = 0, NT.targets(self.store.notify)
        for svc in cele:
            try:
                self.client.notify(svc, title, msg, **({"data": d} if awaria and (d := NT.dane(svc)) else {}))
                sent += 1
            except Exception as e:  # noqa: BLE001
                self.log({"pl": f"[eManager] nie wysłano na {svc}: {e}", "en": f"[eManager] could not send to {svc}: {e}"})
        if awaria and not sent:
            try:
                self.client.notify(NT.DZWONEK, title, msg)
                sent = 1
            except Exception as e:  # noqa: BLE001
                self.log({"pl": f"[eManager] awarii nie udało się nigdzie wysłać: {e}", "en": f"[eManager] the failure could not be sent anywhere: {e}"})
        return sent

    def notice(self, key: str, pl_txt: str, en_txt: str) -> int:
        """Powiadomienie ze strażnika. Zwykłe zmiany podlegają wyłącznikowi „zmiany” i częstotliwości, awarie (notify.awaria) nigdy.
        Klucze z RAZ_DZIENNIE: ta sama treść najwyżej raz dziennie. Zwraca, na ile urządzeń poszło."""
        from . import notify as NT
        s = {**NT.DEFAULTS, **(self.store.notify or {})}
        name, _, val = key.partition(":")
        awaria, once, tresc = NT.awaria(key), name in NT.RAZ_DZIENNIE, NT.ten_sam(pl_txt)
        if not awaria and not s.get("zmiany", True):
            return 0
        byly = self.store.notify_sent.get(name) if once else None
        byly = byly.get("co", []) if isinstance(byly, dict) and byly.get("dzien") == val else [tresc] if byly == val else []      # napis: zapis sprzed 0.39.1
        if once and tresc in byly:
            return 0
        msg = pl_txt if (s.get("jezyk") or self.cfg.lang) == "pl" else en_txt
        f = NT.freq(s)
        if name in NT.ZWYKLE_KEYS and f != "kazda":
            # częstotliwość wybrana w Powiadomieniach: zbiorczo (co godzinę / raz dziennie) albo tylko ważniejsze
            if f in ("godzina", "dzien"):
                self.store.push_change({"czas": self.local_now().strftime("%Y-%m-%dT%H:%M"), "pl": pl_txt, "en": en_txt})
            self.log({"pl": f"[eManager] zmiana ({'do podsumowania' if f != 'problemy' else 'bez powiadomienia'}): {msg}",
                      "en": f"[eManager] change ({'for the summary' if f != 'problemy' else 'no notification'}): {msg}"})
            return 0
        sent = self._wyslij("⚠ eManager" if awaria else "⚙ eManager", msg, awaria)
        if once and sent:
            self.store.mark_sent(name, {"dzien": val, "co": byly + [tresc]})
        self.log({"pl": f"[eManager] powiadomienie ({'awaria' if awaria else 'zmiany'}): {msg}", "en": f"[eManager] notification ({'failure' if awaria else 'changes'}): {msg}"})
        return sent

    def notify_tick(self, now: datetime | None = None) -> list:
        """Wyślij powiadomienia, na które przyszła pora (wołane co minutę)."""
        from . import notify as NT
        from .tresc import plan_nocy
        now = now or self.local_now()
        st = self.store.status()
        if plan := plan_nocy(self.store.snapshot(), self.store.notify_sent.get("noc_plan"), now):      # rano porównamy z nim baterię
            self.store.mark_sent("noc_plan", plan)
        todo = NT.due(self.store.notify, self.store.notify_sent, now, self.store.snapshot(), st.get("alarm"),
                      st.get("blad"), self.cfg.lang, st.get("nadmiar"))
        for key, title, msg, mark in todo:
            if not msg:                                   # sam znacznik (treść poszła w innym powiadomieniu)
                if key == "zmiany_kolejka":
                    self.store.drop_changes(mark)         # wysłane w podsumowaniu – usuń z kolejki
                else:
                    self.store.mark_sent(key, mark)
                continue
            sent = self._wyslij(title, msg, key in ("alarm", "bledy"))
            if sent:
                self.store.mark_sent(key, mark)
            self.log({"pl": f"[eManager] powiadomienie ({key}): {msg}", "en": f"[eManager] notification ({key}): {msg}"})
        return todo

    def start_watchdog(self, every_s: int = 60) -> None:
        """Strażnik w tle – działa także wtedy, gdy nikt nie ma otwartego interfejsu."""
        from .flow import Watchdog
        wd = Watchdog()

        def work():
            while not self._stop.wait(every_s):
                with self._step:
                    try:
                        if self.store.snapshot():
                            self.watch_once(wd)
                    except Exception:  # noqa: BLE001 – strażnik nie może zatrzymać doradcy
                        pass
                    try:
                        self.notify_tick()
                    except Exception:  # noqa: BLE001
                        pass
        threading.Thread(target=work, daemon=True, name="emanager-straznik").start()

    def run_forever(self) -> None:
        self.wait_for_ha()
        if self.every:
            self.start_watchdog()
        while not self._stop.is_set():
            self.run_now()
            if not self.every:
                return
            every = self.store.control.get("interwal_min") or self.every     # odstęp wybrany w aplikacji
            wait = seconds_to_next_run(datetime.now(), every)
            if self._retry_soon:                      # chwilowy brak HA → szybsze ponowienie
                self._retry_soon = False
                wait = min(wait, 120)
            self.store.next_run = datetime.now() + timedelta(seconds=wait)
            if self.store.wake.wait(wait):            # obudzony przyciskiem „Przelicz teraz”
                self.store.wake.clear()
        self._step.acquire(timeout=6)                 # strażnik kończy swój krok (np. zapis godzin i minut), zanim wyjdziemy
        try:                                          # nie zostawiamy falownika w trakcie sprzedaży bez nadzoru
            from . import sprzedaz as SP
            if self.store.sale_copy().get("trwa"):
                SP.stop(self.client, self.store, self.cfg, self.client.states(), self.local_now(), None, "stop")
        except Exception as e:  # noqa: BLE001
            self.log({"pl": f"[eManager] sprzedaż z baterii – błąd: {e}", "en": f"[eManager] battery export – error: {e}"})
        try:                                          # ładowanie „na żądanie” (marki.py): falownik wraca do ustawień sprzed ładowania
            from . import devices as DV
            from . import marki as MK
            MK.oddaj(self.client, self.store, self.cfg, DV.all_devices(self.cfg, self.store.devices_copy()), self.client.states(), self.local_now())
        except Exception as e:  # noqa: BLE001
            self.log({"pl": f"[eManager] oddanie ustawień falownika – błąd: {e}", "en": f"[eManager] giving the inverter settings back – error: {e}"})


def loop(cfg: LiveConfig, client: HAClient, every_min: int, publish: bool = True,
         cache_path: str | None = None, log=print, store=None) -> None:
    """Pętla doradcy (zgodność wsteczna) – patrz Runner."""
    Runner(cfg, client, every_min, publish, cache_path, store, log).run_forever()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="eManager – doradca na żywo dla Home Assistant (bez zapisu)")
    ap.add_argument("--config", default="emanager.yaml")
    ap.add_argument("--co", type=int, default=0, help="powtarzaj co N minut (0 = jeden przebieg)")
    ap.add_argument("--bez-publikacji", action="store_true", help="tylko wypisz, nie publikuj czujników")
    ap.add_argument("--cache", default=None, help="plik pamięci podręcznej historii (przyspiesza kolejne przebiegi)")
    ap.add_argument("--gui", type=int, default=0, help="pokaż interfejs WWW na http://127.0.0.1:PORT (np. 8099)")
    ap.add_argument("--dane", default=None, help="folder na historię i prognozy interfejsu")
    a = ap.parse_args(argv)
    cfg = LiveConfig.load(a.config)
    client = HAClient(cfg.url, cfg.token, timeout=120)
    if a.gui:
        from .store import Store
        from .web import serve
        from .devices import apply_overrides
        store = Store(a.dane)
        factory = lambda: apply_overrides(LiveConfig.load(a.config), store.devices_copy())  # noqa: E731
        runner = Runner(factory(), client, a.co or 30, not a.bez_publikacji, a.cache, store, cfg_factory=factory)
        serve(store, runner, host="127.0.0.1", port=a.gui, allow=("127.0.0.1", "::1"))
        print(f"[eManager] interfejs: http://127.0.0.1:{a.gui}/")
        runner.run_forever()
        return
    if not a.co:
        r = run_once(cfg, client, publish=not a.bez_publikacji, cache_path=a.cache)
        _print(r, cfg)
        return
    loop(cfg, client, a.co, publish=not a.bez_publikacji, cache_path=a.cache)


def _print(r: LiveResult, cfg: LiveConfig, log=print, both: bool = False) -> None:
    """Raport przebiegu. both=True → każdy wiersz w obu językach ({"pl", "en"}) dla interfejsu."""
    d = r.decision
    pl = lambda lg: lg == "pl"  # noqa: E731

    def emit(fn):
        log({lg: fn(lg) for lg in ("pl", "en")} if both else fn(cfg.lang))

    def intent(lg):
        it = r.intent
        return (name(it.state.value, lg) + (f" {'do' if pl(lg) else 'to'} {it.target_pct}%" if it.target_pct else "")
                + (f" ({'do' if pl(lg) else 'until'} {it.until:%H:%M})" if it.until else ""))
    emit(lambda lg: f"\n[eManager] {r.now:%Y-%m-%d %H:%M}  {'bateria' if pl(lg) else 'battery'} {r.soc_pct:.0f}%  "
                    f"{'falownik' if pl(lg) else 'inverter'}: {name(r.state_now.value, lg)}")
    emit(lambda lg: f"  {'Decyzja' if pl(lg) else 'Decision'}: {name(d.chosen.key, lg)}  → {'teraz' if pl(lg) else 'now'}: {intent(lg)}")
    for k, v in d.reasons:
        emit(lambda lg, k=k, v=v: "   • " + reason_text(k, v, lg))
    if r.savings_p is not None:
        emit(lambda lg: (f"  Oszczędność względem obecnych ustawień (48 h): {money(r.savings_p, lg)}" if pl(lg)
                         else f"  Saving vs current settings (48 h): {money(r.savings_p, lg)}"))
    need = [c for c in r.changes if c.needed]
    if need:
        emit(lambda lg: "  Zmiany, które BYŁYBY wykonane (tryb doradcy – nic nie zapisano):" if pl(lg)
             else "  Changes that WOULD be made (advisor mode – nothing written):")
    elif r.next_change_data:
        emit(lambda lg: (f"  Teraz nic do zmiany. Plan różni się później – {next_change_text(r.next_change_data, lg)} "
                         "(przeliczane przy każdym przebiegu, więc może się jeszcze zmienić)") if pl(lg)
             else (f"  Nothing to change now. The plan differs later – {next_change_text(r.next_change_data, lg)} "
                   "(recalculated every run, so it may still change)"))
    else:
        emit(lambda lg: "  Żadne zmiany nie są potrzebne." if pl(lg) else "  No changes needed.")
    for c in need:
        emit(lambda lg, c=c: f"   – {tx(c.what, lg)}: {c.current} → {c.wanted}")
    if getattr(r, "ahead_changes", None):
        emit(lambda lg: (f"  Do zmiany przed {r.ahead_at:%H:%M}:" if pl(lg)
                         else f"  To change before {r.ahead_at:%H:%M}:"))
        for c in r.ahead_changes:
            emit(lambda lg, c=c: f"   – {tx(c.what, lg)}: {c.current} → {c.wanted}")
    for k, v in r.warning_keys:
        emit(lambda lg, k=k, v=v: "  ! " + tx(k, lg, **v))


if __name__ == "__main__":
    main()


def _eff(cfg) -> dict:
    """Sprawność baterii w planie: zmierzona (Raporty → Bateria), a do czasu pomiarów – domyślna 95% × 95%."""
    from .capacity import plan_efficiency
    e, w, o = plan_efficiency(getattr(cfg, "battery_rt", None)), getattr(cfg, "battery_taper", None), getattr(cfg, "battery_own_w", None)
    return ({"charge_eff": e, "discharge_eff": e} if e else {}) | ({"taper": tuple(w)} if w else {}) | ({"own_w": o} if o else {})


# Widok „Falownik teraz” (Ustawienia): co jest ustawione w falowniku i z czym liczy plan eManager.
INV_VIEW = [("okno", ["ladowanie_start_godzina", "ladowanie_start_minuta", "ladowanie_stop_godzina", "ladowanie_stop_minuta"]),
            ("prad_ladowania_tou", None), ("prad_rozladowania_tou", None), ("max_prad_rozladowania", None), ("tryby", None),
            ("min_soc_falownika", None), ("wymuszenie_soc_falownika", None), ("bms_limit_ladowania", None),
            ("bms_limit_rozladowania", None), ("zdrowie_baterii", None), ("temperatura_baterii", None),
            ("temperatura_baterii_2", None)]
WRITABLE = ("ladowanie_start_godzina", "ladowanie_start_minuta", "ladowanie_stop_godzina", "ladowanie_stop_minuta",
            "prad_ladowania_tou", "prad_rozladowania_tou", "max_prad_rozladowania")


def inverter_view(cfg, inv: dict, states: dict, site, min_inv, bms, from_inv=()) -> dict:
    """Odczyty ustawień falownika (wartość + encja) i parametry, z którymi liczy plan – wraz ze źródłem każdej liczby."""
    def val(role):
        eid = inv.get(role)
        st = (states.get(eid) or {}) if eid else {}
        return {"rola": role, "encja": eid, "stan": st.get("state"),
                "jednostka": (st.get("attributes") or {}).get("unit_of_measurement")}
    rows = []
    for role, parts in INV_VIEW:
        if parts:
            v = [D._num((states.get(inv.get(p)) or {}).get("state")) if inv.get(p) else None for p in parts]
            ok = all(x is not None for x in v)
            rows.append({"rola": "okno_ladowania", "encja": None, "jednostka": None,
                         "stan": f"{int(v[0]):02d}:{int(v[1]):02d}–{int(v[2]):02d}:{int(v[3]):02d}" if ok else None})
        else:
            rows.append(val(role))
    b = site.battery
    src_ch = "bms" if "max_charge_w" in bms else "falownik" if "max_charge_w" in from_inv else ("ustawienie" if getattr(cfg, "charge_w", None) else "zmierzone" if getattr(cfg, "battery_moc_w", None) else "domyslne")
    src_dis = "bms" if "max_discharge_w" in bms else "falownik" if "max_discharge_w" in from_inv else ("ustawienie" if getattr(cfg, "discharge_w", None) else "domyslne")
    plan = {"pojemnosc_kwh": b.capacity_kwh, "min_proc": b.reserve_pct,
            "min_zrodlo": "falownik" if min_inv is not None else "ustawienie",
            "uzytkowa_kwh": round(b.capacity_kwh * (1 - b.reserve_pct / 100), 1),
            "ladowanie_w": round(b.max_charge_w), "ladowanie_zrodlo": src_ch,
            "z_sieci_w": round(site.planned_charge_w), "z_sieci_zrodlo": src_ch if site.planned_charge_w >= b.max_charge_w else
            "ac" if site.planned_charge_w >= (getattr(cfg, "grid_charge_max_w", None) or getattr(cfg, "inverter_ac_w", None) or 1e9) else "prad",
            "rozladowanie_w": round(b.max_discharge_w), "rozladowanie_zrodlo": src_dis,
            "wyjscie_ac_w": round(site.inverter_ac_w), "wyjscie_zrodlo": "ustawienie" if getattr(cfg, "inverter_ac_w", None) else "domyslne",
            "eksport_w": round(site.export_limit_w), "eksport_zrodlo": "ustawienie" if getattr(cfg, "export_limit_w", None) else "domyslne",
            "wolniej": [[round(p), round(w)] for p, w in b.taper if w < b.max_charge_w],
            "sprawnosc_proc": round(100 * b.charge_eff * b.discharge_eff), "wlasne_w": round(b.own_w) if getattr(cfg, "battery_own_w", None) is not None else None, "zuzycie_p_kwh": b.wear_p_per_kwh, "zuzycie_szacunek": zuzycie_szacowane(cfg)}
    return {"odczyty": rows, "plan": plan, "zapis": [{"rola": r, "encja": inv.get(r)} for r in WRITABLE if inv.get(r)]}


BMS_NEAR_FULL = 80.0     # od tylu % limit ładowania BMS wynika z pełnej baterii, nie z zimna


def bms_limits_w(inv: dict, states: dict, soc: float | None, base: BatterySpec | None = None) -> dict:
    """Limity mocy z BMS (A × V baterii) – tylko gdy są NIŻSZE niż limit falownika i mają sens.
    Pomijamy: brak napięcia baterii, prąd < 5 A (chwilowe 0 A np. przy grzaniu ogniw) oraz ładowanie od 80 %
    (przy prawie pełnej baterii BMS zawsze ścina prąd i oddaje go dopiero, gdy bateria spadnie – to nie mówi nic
    o najbliższej nocy)."""
    out = {}
    v = D._num((states.get(inv.get("napiecie_baterii")) or {}).get("state")) if inv.get("napiecie_baterii") else None
    if v is None or not 20 <= v <= 1000:
        return out
    base = base or BatterySpec()                      # limity z ustawień (albo domyślne)
    for role, key, ok in (("bms_limit_ladowania", "max_charge_w", soc is None or soc < BMS_NEAR_FULL),
                          ("bms_limit_rozladowania", "max_discharge_w", True)):
        a = D._num((states.get(inv.get(role)) or {}).get("state")) if inv.get(role) else None
        if ok and a is not None and a >= 5 and a * v < getattr(base, key):
            out[key] = round(a * v)
    return out


def inverter_min_pct(inv: dict, states: dict) -> float | None:
    """Minimalny poziom baterii ustawiony w falowniku (rola „min_soc_falownika”) – None, gdy brak lub bez sensu."""
    eid = inv.get("min_soc_falownika")
    if not eid:
        return None
    v = D._num((states.get(eid) or {}).get("state"))
    return float(v) if v is not None and 0 <= v <= 60 else None


def _with_measured_rt(cfg, store):
    """Ostatnia zmierzona sprawność baterii (Raporty) – tylko pomiary od wymiany baterii."""
    from dataclasses import replace
    since = getattr(cfg, "battery_since", None) or ""
    try:
        days = store.days_copy()
    except Exception:  # noqa: BLE001
        return cfg
    # sprawność z dawnych wersji bywała liczona z 2 ładowań (bez „sprawnosc_n”) – za mało, żeby zmieniała plan
    rt = next((r["sprawnosc"] for d, r in sorted(days.items(), reverse=True) if d >= since and r.get("sprawnosc") and r.get("sprawnosc_n")), None)
    # ostatni dobry pomiar zostaje, gdy czujnik zamilknie: falownik zużywa wtedy tyle samo co przedtem
    own = next((r["wlasne_w"] for d, r in sorted(days.items(), reverse=True) if d >= since and r.get("wlasne_w") is not None and r.get("wlasne_n")), None)      # bez „wlasne_n”: 0.39.3, tylko 3 wieczory
    same = rt == getattr(cfg, "battery_rt", None) and own == getattr(cfg, "battery_own_w", None)
    return cfg if same else replace(cfg, battery_rt=rt, battery_own_w=own)
