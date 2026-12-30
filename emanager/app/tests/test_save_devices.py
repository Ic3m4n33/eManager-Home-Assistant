"""Zapis urządzeń, wykrywanie i prąd baterii muszą zawsze dostać odpowiedź (0.37.10: serwer się wywracał); przeciążony bezpiecznik = 0 A."""
import json
import socket
import urllib.error
import urllib.request
from datetime import datetime, time
from types import SimpleNamespace as NS

import pytest
from house import config

from domplan.ha import ev as EV
from domplan.ha import web
from domplan.ha.store import Store


@pytest.fixture(scope="module")
def url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    cfg = config("pl")
    run = NS(cfg=cfg, cfg_factory=lambda: cfg, client=NS(states=lambda: {}, registry=lambda: {}), local_now=datetime.now)
    web.serve(Store(None), run, "127.0.0.1", port, allow=("127.0.0.1",))
    return f"http://127.0.0.1:{port}"


@pytest.mark.parametrize("path", ["wykryj", "urzadzenia", "zmiana", "ev", "zastosuj", "prad", "sterowanie", "sprzedaz_test"])
def test_every_write_gets_an_answer(url, path):
    q = urllib.request.Request(f"{url}/api/{path}", json.dumps({}).encode(), {"Content-Type": "application/json"})
    try:
        body = urllib.request.urlopen(q, timeout=10).read()
    except urllib.error.HTTPError as e:                   # odmowa z powodem też jest odpowiedzią
        body = e.read()
    assert isinstance(json.loads(body), dict)


def test_overloaded_fuse_pauses_the_car():
    out, s = {}, Store(None)
    s.control_copy = lambda: {"tryb": "sterowanie", "urzadzenia": {"ev": True}}
    cfg = NS(entities=NS(soc="s", inverter={}), cheap_window=(time(1), time(8)), main_fuse_a=60)
    dev = [{"id": "ev", "kategoria": "ev", "encje": {"limit_pradu": "number.l", "stan": "sensor.e"}, "parametry": {}}]
    fl = {"pv": 0, "dom": 16000, "siec": 16000, "bateria": 0, "siec_znana": True, "bateria_znana": True, "urzadzenia": [{"id": "ev", "w": 0}]}
    EV.step(NS(set_number=lambda e, v, confirmed=False: out.update(v=v)), s, cfg, dev, {"number.l": {"state": "16", "attributes": {"max": 32}}, "sensor.e": {"state": "charging"}}, fl, datetime(2026, 6, 10, 3))
    assert out == {"v": 0.0}
