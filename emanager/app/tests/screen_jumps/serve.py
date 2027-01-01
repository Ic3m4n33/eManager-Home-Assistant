"""Prawdziwy serwer eManager na danych udawanego domu (house.py) – tylko do sprawdzania ekranu. Użycie: python serve.py PORT"""
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parents[2])]
from house import House, config, typical_days  # noqa: E402

from domplan.ha import web  # noqa: E402
from domplan.ha import obwody as OB  # noqa: E402
from domplan.ha.store import Store  # noqa: E402


class Collector:
    samples = []

    def __getattr__(self, _n):
        return lambda *a, **k: None


# mierniki obwodów: Emporia przez ESPHome (nazwy użytkownika), gniazdko i czujnik nieznanej integracji
METERS = {"sensor.vue_total": ("Emporia Total Power", "esphome", 1200), "sensor.vue_kuchnia": ("Emporia Kuchnia", "esphome", 310), "sensor.vue_piekarnik": ("Emporia Piekarnik", "esphome", 0),
          "sensor.vue_lodowka": ("Emporia Lodówka", "esphome", 62), "sensor.vue_7": ("Emporia Circuit 7", "esphome", 14), "sensor.zmywarka": ("Zmywarka", "shelly", 1830), "sensor.obcy_miernik": ("Garaż gniazdka", "inny", 5)}
LISTA = [{"encja": "sensor.vue_kuchnia", "nazwa": "Kitchen", "rodzaj": "kuchnia", "nad": None}, {"encja": "sensor.vue_piekarnik", "nazwa": "Oven", "rodzaj": "piekarnik", "nad": "sensor.vue_kuchnia"},
         {"encja": "sensor.vue_lodowka", "nazwa": "Fridge", "rodzaj": "lodowka", "nad": None}, {"encja": "sensor.zmywarka", "nazwa": "Dishwasher", "rodzaj": "zmywarka", "nad": None}]
# --dwa-liczniki: jak u użytkownika 0.38.1, który zaznaczył moc i dzienne zużycie tych samych obwodów (removed.js)
DZIENNE = {f"{e}_dzienne_zuzycie": e for e in ("sensor.vue_kuchnia", "sensor.vue_lodowka")}
if "--dwa-liczniki" in sys.argv:
    LISTA = [{**r, "nad": None} for r in LISTA if r["rodzaj"] != "piekarnik"]
    LISTA += [{"encja": d, "nazwa": METERS[e][0] + " Dzienne zużycie", "rodzaj": "inne", "nad": None} for d, e in DZIENNE.items()]


def doubled_days(house_days):
    """Kilka dni zapisanych przez 0.38.1: ten sam prąd raz z mocy, raz z licznika dziennego, a na resztę domu zostaje za mało."""
    out = {}
    for d, x in sorted(house_days.items())[-5:-1]:                          # tylko pełne dni: rano dzisiejszy dom zużył mniej niż te stałe liczby
        k = {"sensor.vue_kuchnia": 3.1, "sensor.vue_lodowka": .8, "sensor.zmywarka": 1.1}
        k |= {n: k[e] for n, e in DZIENNE.items()}
        k["@reszta"] = max(0.0, (x.get("zu_kwh") or 12) - sum(k.values()))
        out[d] = {i: [round(v, 3), round(v * 21, 1)] for i, v in k.items()}
    return out


class MeteredHouse(House):
    def states(self):
        out = super().states()
        out.update({e: {"entity_id": e, "state": str(w), "attributes": {"unit_of_measurement": "W", "device_class": "power", "friendly_name": n}} for e, (n, _, w) in METERS.items()})
        if "--dwa-liczniki" in sys.argv:
            out.update({d: {"entity_id": d, "state": "1.2", "attributes": {"unit_of_measurement": "kWh", "device_class": "energy", "friendly_name": METERS[e][0] + " Dzienne zużycie"}} for d, e in DZIENNE.items()})
        return out

    def registry(self):
        return {e: {"platforma": p, "urzadzenie": "vue" if "vue" in e else e, "nazwa_urz": "Emporia" if "vue" in e else n, "uid": e} for e, (n, p, _) in METERS.items()} | {
            d: {"platforma": "esphome", "urzadzenie": "vue", "nazwa_urz": "Emporia", "uid": d} for d in (DZIENNE if "--dwa-liczniki" in sys.argv else ())}


def circuit_days(today):
    """Rok kosztów obwodów (kWh, p) – stałe liczby, żeby ekran dało się sprawdzić."""
    out = {}
    for k in range(400):
        w = 1 + (k % 7) / 10
        out[(today - timedelta(days=k)).isoformat()] = {"sensor.vue_kuchnia": [2.1 * w, 31 * w], "sensor.vue_piekarnik": [0.9 * w, 14 * w], "sensor.vue_lodowka": [0.8, 9.6], "sensor.zmywarka": [1.1 if k % 2 else 0, 8.2 if k % 2 else 0],
                                                       "@auto": [8.0 if k % 4 == 0 else 0, 62 if k % 4 == 0 else 0], "@reszta": [5.5 * w, 88 * w]}
    return out


class Runner:
    collector = Collector()

    def __init__(self, client, cfg):
        self.client, self.cfg = client, cfg

    def cfg_factory(self):
        return self.cfg

    def local_now(self):
        return datetime.now()

    def __getattr__(self, _n):
        return lambda *a, **k: None


if __name__ == "__main__":
    now = datetime.now(timezone.utc).replace(microsecond=0)
    house = MeteredHouse(typical_days(now + timedelta(days=1)), lambda n, d: [2 / 9 if 20 <= i < 29 else 0.0 for i in range(48)])
    house.notify_services = lambda: ["notify.mobile_app_tablet", "notify.mobile_app_phone"]
    cfg, store = config("pl"), Store(None)
    _, snap, _ = house.run(now, cfg, store)
    if "--bez-obwodow" not in sys.argv:                          # bez nich: propozycja „Mierniki obwodów” w Urządzeniach
        store.devices["dodatkowe"].append({"id": "obwody1", "kategoria": "obwody", "marka": "auto", "nazwa": None, "encje": {}, "parametry": {"lista": LISTA}})
        store.obwody_days(doubled_days(store.days_copy()) if "--dwa-liczniki" in sys.argv else circuit_days(now.date()), now.date().isoformat(), LISTA)
        snap["obwody"] = {"ostrzezenia": [{"encja": "sensor.vue_lodowka", "co": "stoi", "tekst": {lg: OB.alert_text({"nazwa": "Fridge", "co": "stoi", "od": now.isoformat()}, lg) for lg in ("pl", "en")}}],
                          "podwojne": {"obwody_kwh": 90, "dom_kwh": 70, "co": "Oven", "w_czym": "Kitchen"}}
    # Axle Energy: wezwanie dziś wieczorem i jedno minione
    ax = {"sensor.axle_energy_event_start": "unknown", "sensor.axle_energy_event_end": "unknown", "sensor.axle_energy_event_type": "unknown", "binary_sensor.axle_energy_participation": "on"}
    stany = house.states
    house.states = lambda: {**stany(), **{e: {"entity_id": e, "state": v, "attributes": {"friendly_name": e.split("axle_energy_")[1].replace("_", " ").capitalize()}} for e, v in ax.items()}}
    if "--bez-axle" not in sys.argv:
        store.devices["dodatkowe"].append({"id": "axle1", "kategoria": "wezwania", "marka": "axle", "nazwa": None, "parametry": {"kto": "emanager", "wezwanie_min": 30, "wezwanie_stawka": 100},
                                           "encje": dict(zip(("wezwanie_od", "wezwanie_do", "wezwanie_rodzaj", "udzial"), ax))})
        a = (now + timedelta(hours=3)).replace(minute=0, second=0, tzinfo=None)
        snap["axle"] = {"kto": "emanager", "min_proc": 30, "stawka_p": 100.0, "tryb": "sterowanie", "moze": True, "nie_da_sie": None, "stan": "ok", "od": a.isoformat()[:16], "do": (a + timedelta(hours=1)).isoformat()[:16], "kier": "export",
                        "liczy": True, "dno": 30, "cel": 30, "kwh": 2.4, "start_proc": 88, "oplaca": True,
                        "historia": {"od": (a - timedelta(days=4)).isoformat()[:19], "do": (a - timedelta(days=4)).isoformat()[:19], "kto": "emanager", "kwh": 2.2, "p": 220.0, "koniec": None, "powod": None, "miesiac_p": 410.0, "ile": 2}}
    store.snapshot = lambda: snap
    if "--jezyk" not in sys.argv:                                # pozostałe sprawdzenia otwierają naraz strony po polsku i angielsku
        store.app_lang = lambda _d: None
    web.serve(store, Runner(house, cfg), "127.0.0.1", int(sys.argv[1]), allow=("127.0.0.1",))
    print("ready", flush=True)
    threading.Event().wait()
