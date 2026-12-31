"""Usunięte, przemianowane albo wymienione urządzenie nie zostaje nigdzie: Teraz, Plan, Raporty, Nauka, Diagnostyka, powiadomienia, zapisany stan.
Przez prawdziwy serwer i prawdziwe przeliczenie, tak jak robi to użytkownik w Urządzeniach (0.38.1: odznaczony obwód zostawał w Raportach)."""
import json
import socket
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest
from house import House, config, typical_days
from test_chargers import DZIEN, Dom

from domplan.ha import devices as DV
from domplan.ha import eddi as ED
from domplan.ha import ev as EV
from domplan.ha import notify as NT
from domplan.ha import web
from domplan.ha.live import Runner
from domplan.ha.store import Store

KAT = [k for k, c in DV.CATALOG.items() if not c["core"]]
NOW = datetime.now(timezone.utc).replace(microsecond=0)
eid = lambda k, r: f"{sorted(DV.ROLES[r]['domains'], key=lambda d: d != 'sensor')[0]}.zz_{k}_{r}"      # noqa: E731


def device(k, nazwa=None):
    if k == "obwody":
        return {"id": "zzid_obwody", "kategoria": k, "marka": "auto", "nazwa": None, "encje": {}, "parametry": {"lista": [
            {"encja": "sensor.zz_obwod_a", "nazwa": nazwa or "ZZobwody", "rodzaj": "lodowka", "nad": None}, {"encja": "sensor.zz_obwod_b", "nazwa": "ZZobwody2", "rodzaj": "kuchnia", "nad": None}]}}
    return {"id": f"zzid_{k}", "kategoria": k, "marka": next(iter(DV.CATALOG[k]["brands"]), None), "nazwa": nazwa or f"ZZ{k}", "parametry": {"pojemnosc_baterii_kwh": 10} if k == "falownik2" else {},
            "encje": {r: eid(k, r) for r in DV.CATALOG[k]["roles"]}}


class Full(House):
    def __init__(self):
        super().__init__(typical_days(NOW + timedelta(days=1)), lambda n, d: [.1 if 20 <= i < 29 else 0.0 for i in range(48)])
        self.now, self.extra = NOW, {eid(k, r): ("30", "") for k in KAT if k != "obwody" for r in DV.CATALOG[k]["roles"]} | {"sensor.zz_obwod_a": ("200", "W"), "sensor.zz_obwod_b": ("300", "W")}

    def states(self):
        return super().states() | {e: {"entity_id": e, "state": v, "attributes": {"unit_of_measurement": u}} for e, (v, u) in self.extra.items()}

    def notify_services(self):
        return []

    def registry(self):
        return {}


class App:
    def __init__(self, dod):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.h, self.s = Full(), Store(None)
        self.s.devices["dodatkowe"] = dod
        cfg = config("pl")
        self.r = Runner(cfg, self.h, 30, publish=False, store=self.s, log=lambda *_: None, cfg_factory=lambda: DV.apply_overrides(cfg, self.s.devices_copy()))
        self.r.maybe_replay = self.r.maybe_tariffs = lambda *_a, **_k: None
        web.serve(self.s, self.r, "127.0.0.1", self.port, allow=("127.0.0.1",))
        self.count()

    def count(self):
        self.s.wake.clear()
        assert self.r.run_now() and not self.s.last_error, self.s.last_error

    def api(self, path, body=None):
        q = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/{path}", None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            return json.loads(urllib.request.urlopen(q, timeout=60).read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read())

    def screens(self):
        """Wszystko, z czego powstają ekrany i powiadomienia (bez wykrytych propozycji i dziennika, bo ten opisuje przeszłość)."""
        out = {p: self.api(p) for p in ("stan", "wykres", "diagnostyka", "sterowanie", "taryfy")}
        out["urzadzenia"] = {k: v for k, v in self.api("urzadzenia").items() if k == "urzadzenia"}
        out["powiadomienia"] = NT.due({**NT.DEFAULTS, "obwody": True}, {}, datetime.now(), self.s.snapshot(), None, None, "pl")
        return {k: json.dumps(v, ensure_ascii=False) for k, v in out.items()}


def left(app, *marks):
    return [(where, m) for where, txt in app.screens().items() for m in marks if m in txt]


def test_a_removed_or_renamed_device_is_gone_from_every_screen():
    app = App([device(k) for k in KAT])
    assert {m for _, m in left(app, *(f"zzid_{k}" for k in KAT))} == {f"zzid_{k}" for k in KAT}             # wszystkie naprawdę tam były
    for k in KAT:                                                                                         # nowa nazwa: stara znika
        r = app.api("urzadzenia", device(k, f"NOWA-{k}-"))
        assert r["ok"] and app.s.wake.is_set(), (k, r)
    app.count()
    assert not left(app, *(f'"ZZ{k}"' for k in KAT)) and len({m for _, m in left(app, *(f"NOWA-{k}-" for k in KAT))}) == len(KAT)
    for k in KAT:
        assert app.api("urzadzenia/usun", {"id": f"zzid_{k}"})["ok"] and app.s.wake.is_set()             # plan liczy się od razu, nie za pół godziny
        app.s.wake.clear()
    app.count()
    assert not left(app, *(m for k in KAT for m in (f"zzid_{k}", f"NOWA-{k}-", f".zz_{k}")), "sensor.zz_obwod")


@pytest.mark.parametrize("brand", ["zappi", "ohme", "wallbox"])
@pytest.mark.parametrize("how", ["usunieta", "wymieniona"])
def test_a_removed_or_replaced_charger_gets_its_settings_back(brand, how):
    h = Dom(brand)
    if brand == "wallbox":
        h.st[h.E["sterowanie"]]["state"] = "on"
    was = {e: h.st[e]["state"] for e in h.E.values() if e}
    h.krok(DZIEN)
    assert h.s.ev_copy()["marka"]
    if how == "usunieta":
        h.s.ev_update(teraz_do=(DZIEN + timedelta(hours=5)).isoformat())
        h.dev = []
    else:
        h.dev = [{**h.dev[0], "encje": {r: e and e + "_nowa" for r, e in h.E.items()}}]                 # nowe czujniki pod tą samą nazwą
    h.krok(DZIEN + timedelta(minutes=1))
    assert {e: h.st[e]["state"] for e in was} == was and not h.s.ev_copy().get("marka") and not h.s.ev_copy().get("teraz_do")


def test_two_chargers_removed_together_and_a_removed_heater_leave_nothing():
    s = Store(None)
    s.ev_update(dev="a", teraz_do="2026-12-30T20:00:00", auta={"b": {"teraz_do": "2026-12-30T20:00:00"}})
    s.eddi_update(stan="slonce", tryb="Normal", kwh_c=.3, limit_c=71)
    EV.step(None, s, config(), [], {}, {}, NOW)
    ED.step(None, s, config(), [], {}, None, NOW)
    assert not any(s.ev_copy().values()) and s.eddi_copy() == {}
