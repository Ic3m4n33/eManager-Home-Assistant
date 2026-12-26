"""Prawdziwy serwer eManager na danych udawanego domu (house.py) – tylko do sprawdzania ekranu. Użycie: python serve.py PORT"""
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parents[2])]
from house import House, config, typical_days  # noqa: E402

from domplan.ha import web  # noqa: E402
from domplan.ha.store import Store  # noqa: E402


class Collector:
    samples = []

    def __getattr__(self, _n):
        return lambda *a, **k: None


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
    house = House(typical_days(now + timedelta(days=1)), lambda n, d: [2 / 9 if 20 <= i < 29 else 0.0 for i in range(48)])
    house.notify_services = lambda: ["notify.mobile_app_tablet", "notify.mobile_app_phone"]
    cfg, store = config("pl"), Store(None)
    _, snap, _ = house.run(now, cfg, store)
    store.snapshot = lambda: snap
    web.serve(store, Runner(house, cfg), "127.0.0.1", int(sys.argv[1]), allow=("127.0.0.1",))
    print("ready", flush=True)
    threading.Event().wait()
