"""Słońce liczą tylko prognozy dodane w Urządzeniach – cały przebieg run_once na udawanym Home Assistant."""
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import pytest

from domplan.ha import devices as DV
from domplan.ha.config import Entities, LiveConfig
from domplan.ha.live import run_once
from domplan.ha.pvsources import PVSource, Reader, gather
from domplan.inputs import Rate, Tariff

TARIFF = Tariff((Rate(time(1), time(8), 17.82), Rate(time(8), time(1), 37.27)), 10.32)
NOW = datetime(2026, 12, 26, 1, 0, tzinfo=timezone.utc)
HALF = timedelta(minutes=30)
SUN = range(20, 28)                                    # 10:00–14:00
TODAY, TOMORROW = "sensor.solcast_today", "sensor.solcast_tomorrow"


def _solcast(day, kwh):
    d0 = NOW.replace(hour=0) + timedelta(days=day)
    rows = [{"period_start": (d0 + i * HALF).isoformat(), "pv_estimate": 2 * kwh / 8 if i in SUN else 0.0,
             "pv_estimate10": 0.0, "pv_estimate90": 2 * kwh / 4 if i in SUN else 0.0} for i in range(48)]
    return {"state": str(kwh), "attributes": {"detailedForecast": rows, "unit_of_measurement": "kWh"}}


class HA:
    """Home Assistant tylko do odczytu: stałe zużycie, panele 10–14, pogoda z podanym zachmurzeniem."""

    def __init__(self, states, cloud):
        self.st, self.cloud = {"sensor.soc": {"state": "50", "attributes": {}}, **states}, cloud

    def _req(self, *_a, **_k):
        return {"time_zone": "Europe/London", "latitude": 54.5, "longitude": -6.5, "country": "GB"}

    def history(self, ids, a, b):
        out, t = {e: [] for e in ids}, a
        while t < b:
            sun = 10 <= t.hour < 14
            for e in ids:
                out[e].append((t, {"sensor.load": 600.0, "sensor.pv": 1000.0 if sun else 0.0}.get(e, 5.0)))
            t += timedelta(minutes=15)
        return out

    def attribute_history(self, _e, _a, a, _b):
        return [(a, self.cloud)]

    def forecasts(self, _e, kind):
        if kind != "hourly":
            return []
        return [{"datetime": (NOW + timedelta(hours=h)).isoformat(), "temperature": 5, "cloud_coverage": self.cloud} for h in range(72)]

    def states(self):
        return self.st

    def config_entries(self, *_a):
        return []

    def __getattr__(self, name):                        # reszta odczytów jest dla tego testu nieistotna
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: {}


def _run(states=None, cloud=20, archive=None, **ent):
    e = Entities(load_power="sensor.load", pv_power="sensor.pv", soc="sensor.soc", weather="weather.home", **ent)
    r = run_once(LiveConfig(url="http://ha", token="x", entities=e, tariff=TARIFF), HA(states or {}, cloud), NOW, publish=False, archive=archive)
    day = lambda n: sum(x[1] for x in r.raw_fc if x[0].date() == NOW.date() + timedelta(days=n))
    return NS(r=r, today=day(0), ids=[s["id"] for s in r.pv_sources], warn=[k for k, _ in r.warning_keys])


BOTH = dict(solcast_today=TODAY, solcast_tomorrow=TOMORROW)


def test_only_the_added_source_counts_whatever_the_clouds():
    st = {TODAY: _solcast(0, 5), TOMORROW: _solcast(1, 3)}
    # dawny zapis: zachmurzenie trafiało idealnie, Solcast nie – i tak liczy się tylko Solcast
    arch = {}
    for n in range(8 * 48):
        t = datetime(2026, 12, 18) + n * HALF
        k = 1 / 8 if t.hour * 2 + t.minute // 30 in SUN else 0
        arch[t.strftime("%Y-%m-%dT%H:%M")] = {"pv": 4 * k, "zu": .3, "zrodla": {"glowna": (2 if t.day % 2 else 7) * k, "chmury": 4 * k}}
    for cloud in (0, 100):
        x = _run(st, cloud, arch, **BOTH)
        assert x.today == pytest.approx(5, abs=0.05) and x.ids == ["glowna"]
        assert x.r.learned.pv_mode is None and list(x.r.learned.sources) == ["glowna"]


def test_source_without_data_uses_its_own_saved_forecast():
    arch = {(datetime(2026, 12, 26) + i * HALF).strftime("%Y-%m-%dT%H:%M"):
            {"pv": 9, "zu": .3, "zrodla": {"glowna": 5 / 8 if i in SUN else 0, "chmury": 9}} for i in range(48)}
    x = _run({TODAY: {"state": "unavailable", "attributes": {}}}, 0, arch, **BOTH)
    assert x.today == pytest.approx(5, abs=0.05) and x.ids == ["glowna"]


def test_source_without_any_data_means_no_sun_and_a_warning_not_clouds():
    x = _run({TODAY: {"state": "unavailable", "attributes": {}}}, 0, **BOTH)
    assert x.today == 0 and "w.no_solar_data" in x.warn and "chmury" not in x.ids
    assert x.r.forecast_methods["solar"][0] == "m.solar_none"


def test_home_without_any_solar_forecast_still_gets_one_from_clouds():
    clear, dull = _run(cloud=0), _run(cloud=100)
    assert clear.ids == ["chmury"] and "w.no_solcast" in clear.warn
    assert clear.today > 0 and dull.today > 0


def test_days_beyond_the_integration_repeat_its_last_day():
    t0 = datetime(2026, 12, 26)
    read = NS(read=lambda i, n, m: PVSource(i, "solcast", {t0 + n * HALF: (n // 48 + 1.0, None, None) for n in range(96)}))
    s, = gather(read, {0: TODAY}, (), {}, [t0 + n * HALF for n in range(144)])
    assert {d: s.slots[datetime.combine(d, time(12))][0] for d in (date(2026, 12, 26), date(2026, 12, 27), date(2026, 12, 28))} \
        == {date(2026, 12, 26): 1.0, date(2026, 12, 27): 2.0, date(2026, 12, 28): 2.0}


def test_solcast_that_is_not_in_devices_is_not_picked_up():
    x = _run({TODAY: _solcast(0, 5), TOMORROW: _solcast(1, 3)}, 100)
    assert x.ids == ["chmury"] and "w.no_solcast" in x.warn


def _cfg(**ent):
    return LiveConfig(url="http://ha", token="x", tariff=TARIFF, entities=Entities(load_power="l", pv_power="p", soc="s", weather="weather.home", **ent))


USED = {"2026-12-25T12:00": {"pv": 1, "zu": .3, "zrodla": {"glowna": 1.0}}}
FOUND = {TODAY: _solcast(0, 5), TOMORROW: _solcast(1, 3)}


def test_update_writes_the_solcast_in_use_into_devices_once():
    ov, added = DV.keep_solar(_cfg(), {}, HA(FOUND, 0), USED, NOW.date())
    cfg = DV.apply_overrides(_cfg(), ov)
    assert added == [TODAY, TOMORROW] and cfg.entities.solcast_today == TODAY and cfg.entities.weather == "weather.home"
    ov["rdzen"]["pogoda"]["encje"].update(solcast_dzis=None, solcast_jutro=None)      # użytkownik go usunął – nie wraca
    assert DV.keep_solar(_cfg(), ov, HA(FOUND, 0), USED, NOW.date()) == (None, [])


def test_update_leaves_new_and_configured_homes_alone_and_waits_for_ha():
    assert DV.keep_solar(_cfg(), {}, HA(FOUND, 0), {}, NOW.date())[1] == []                       # nigdy nie korzystał z Solcast
    ov, added = DV.keep_solar(_cfg(**BOTH), {}, HA(FOUND, 0), USED, NOW.date())                    # już ustawiony
    assert added == [] and ov["rdzen"] == {}
    assert DV.keep_solar(_cfg(), {}, HA({}, 0), USED, NOW.date()) == (None, [])                   # HA startuje: spróbuj później


@pytest.mark.parametrize("plat, kwh", [("forecast_solar", 9.0), ("template", 4.0)])
def test_forecast_solar_only_for_its_own_sensor(plat, kwh):
    t0 = datetime(2026, 12, 26)
    raw = {"wh_period": {(t0 + timedelta(hours=h)).isoformat(): 3000 if 10 <= h < 13 else 0 for h in range(24)}}
    ha = NS(config_entries=lambda d: ["a"], read_service=lambda *a: raw)
    st = {"sensor.x": {"state": "4", "attributes": {"unit_of_measurement": "kWh"}}}
    shape = lambda d: {t0 + i * HALF: float(i in SUN) for i in range(48)}
    r = Reader(ha, st, ZoneInfo("Europe/London"), shape, t0.date(), {"sensor.x": {"platforma": plat}})
    assert sum(v[0] for v in r.read("x", None, {0: "sensor.x"}).slots.values()) == pytest.approx(kwh, rel=0.01)
