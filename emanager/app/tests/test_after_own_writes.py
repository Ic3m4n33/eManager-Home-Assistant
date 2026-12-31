"""Plan po własnych zapisach: eManager zostawia falownik w różnych stanach (zmniejszony prąd, bateria trzymana dla auta, poziom
podniesiony na czas sprzedaży). Żaden z nich nie jest ustawieniem użytkownika: obie następne noce mają się ładować tak samo, jak
z czystego falownika, i nie może pojawić się „oszczędność” wynikająca tylko z tego, co eManager sam zmienił."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from house import INV, House, config, typical_days

from domplan.ha import chwilowe as CW
from domplan.ha import snapshot as SN
from domplan.ha.adapter import user_amps
from domplan.ha.live import run_once
from domplan.ha.store import WRITES_KEEP, Store

D0 = datetime(2026, 12, 26, tzinfo=timezone.utc)
SLONCE = [2.0 / 9 if 20 <= i < 29 else 0.0 for i in range(48)]


class Po(House):
    """Dom, w którym falownik ma teraz podane wartości."""
    teraz: dict = {}

    def states(self):
        st = super().states()
        for k, v in self.teraz.items():
            st[k] = {"attributes": {}, **st.get(k, {}), "entity_id": k, "state": str(v)}
        return st


def plan(godzina, soc, teraz=None, store=None, min_ent=False, brand=None):
    h = Po(typical_days(D0 + timedelta(days=1), use=16.0), lambda n, d: SLONCE)
    h.now, h.teraz = D0 + timedelta(hours=godzina, minutes=1), {**({"number.min": 10} if min_ent else {}), **(teraz or {})}
    for t, v in h.rows:
        if t > h.now - timedelta(hours=1):
            v["sensor.soc"] = soc
    cfg = config("pl", **({"inverter_brand": brand} if brand else {}))
    cfg.entities.inverter = {**INV, **({"min_soc_falownika": "number.min"} if min_ent else {})}
    store = store or Store(None)
    teraz_dom = h.now.replace(tzinfo=None)
    r = run_once(cfg, h, h.now, publish=True, user_amps=user_amps(store.writes_copy(), store.prady), chwilowe=CW.zmiany(store, cfg, teraz_dom), nasze=CW.nasze(store, cfg, h.states(), teraz_dom),
                 car={"ev": store.ev_copy(), "control": store.control_copy()})
    return SN.build(r, cfg, store, 1.0)


def szczyty(s):
    """Najwyższy poziom baterii w każdej z następnych tanich pór (01:00–08:00)."""
    out = {}
    for p in s["plan"]:
        if "01" <= p["t"][11:13] < "08":
            out[p["t"][:10]] = max(out.get(p["t"][:10], 0), p["bateria"])
    return [v for _, v in sorted(out.items())]


def koszt(s):
    return next(o["oczekiwany_p"] for o in s["decyzja"]["opcje"] if o["wybrana"])


def bez_licznika(ustaw, bylo=62.5):
    s = Store(None)
    s.ev_update(ogranicz={"rola": "siec", "encja": "number.a", "jedn": "A", "tol": .5, "bylo": bylo, "ustaw": ustaw, "od": "2026-12-26T02:00:00", "czas": "2026-12-26T02:00:00", "proby": 1})
    return s


def sprzedaz(ustaw=50, bylo=10):
    s = Store(None)
    s.sale_update(trwa={"id": "x", "nast": [{"encja": "number.min", "rola": "dol", "co": {"pl": "", "en": ""}, "bylo": bylo, "ustaw": ustaw, "jak": "num", "pewne": True}]})
    return s


def tesla(ustaw=60, bylo=10):
    s = Store(None)
    s.add_write({"id": "t", "zrodlo": "auto", "wynik": "ok", "czas": "2026-12-26T19:00:00", "zmiany": [
        {"rola": "rezerwa", "encja": "number.min", "bylo": bylo, "ustaw": ustaw, "jak": "num", "etap": "laduj", "kotwica": True, "stan": "potwierdzone"}]})
    return s


@pytest.mark.parametrize("ustaw", [10, 0])
def test_reduced_charging_ends_with_this_night(ustaw):
    czysty, s = plan(20, 35), plan(20, 35, {"number.a": ustaw}, bez_licznika(ustaw))
    assert szczyty(czysty)[1] == 100 and szczyty(s)[1] >= (98 if ustaw else 85), "druga noc pełną mocą (po nocy bez ładowania 7 godzin daje 88%)"
    top = 35 + 10 * 51.2 * 7 / 1000 / 20.2 * 100
    assert szczyty(s)[0] <= (top if ustaw else 35), "tej nocy plan nie obiecuje więcej, niż da zmniejszony prąd"
    assert abs(s["oszczednosc_p"]) < 5


def test_the_night_card_tells_the_truth_about_reduced_charging():
    noc = plan(20, 35, {"number.a": 10}, bez_licznika(10))["noc"]
    assert noc["moc_kw"] <= 0.6 and noc["koniec_proc"] <= 55


def test_reduced_charging_someone_changed_is_theirs():
    s = plan(20, 35, {"number.a": 30}, bez_licznika(10))
    assert szczyty(s) == szczyty(plan(20, 35, {"number.a": 30}))


@pytest.mark.parametrize("store", [sprzedaz, tesla])
def test_level_raised_for_a_while_is_not_the_users_minimum(store):
    czysty, s = plan(20, 45, min_ent=True), store()
    ustaw = CW.zmiany(s, config(), datetime(2026, 12, 26, 20))["number.min"]["ustaw"]
    x = plan(20, 45, {"number.min": ustaw}, s, min_ent=True)
    assert koszt(x) == pytest.approx(koszt(czysty), abs=1) and szczyty(x) == szczyty(czysty)
    assert min(p["bateria"] for p in x["plan"]) == min(p["bateria"] for p in czysty["plan"]) < 40


def test_a_minimum_the_user_raised_still_counts():
    assert min(p["bateria"] for p in plan(20, 45, {"number.min": 30}, min_ent=True)["plan"]) >= 29.5
    assert min(p["bateria"] for p in plan(20, 60, {"number.min": 30}, sprzedaz(), min_ent=True)["plan"]) >= 29.5      # zmieniony w trakcie sprzedaży


def test_battery_held_for_the_car_keeps_the_users_discharge_limit():
    s = Store(None)
    s.ev_update(trzyma=True, trzyma_bylo=20.0)
    zwykly, x = plan(20, 80, {"number.d": 20}), plan(20, 80, {"number.d": 0}, s)
    assert x["falownik_teraz"]["plan"]["rozladowanie_w"] == zwykly["falownik_teraz"]["plan"]["rozladowanie_w"] == 1024
    assert szczyty(x) == szczyty(zwykly)


def test_a_sale_that_took_over_a_held_battery_gives_back_the_first_value():
    s, cfg = sprzedaz(), config()
    s.ev_update(trzyma=True, trzyma_bylo=40.0)
    s.sale_copy()
    T = s.sale_copy()["trwa"]
    T["nast"].append({"encja": "number.d", "bylo": 0, "ustaw": 62.5, "jak": "num"})
    s.sale_update(trwa=T)
    assert float(CW.zmiany(s, cfg, datetime(2026, 12, 26, 20))["number.d"]["bylo"]) == 40


def nasz_zapis(**zm):
    s = Store(None)
    s.add_write({"id": "n", "zrodlo": "auto", "wynik": "ok", "czas": "2026-12-26T04:06:00", "zmiany": [
        {"rola": INVR[e], "encja": e, "bylo": {"number.a": 62.5, "number.sh": 1, "number.eh": 8}.get(e, 0), "ustaw": v, "stan": "potwierdzone"} for e, v in zm.items()]})
    return s


INVR = {v: k for k, v in INV.items()}
ZOSTAWIONE = {"0 A": {"number.a": 0}, "krótsze okno": {"number.eh": 5, "number.em": 0}, "puste okno": {"number.sh": 0, "number.eh": 0}}


@pytest.mark.parametrize("co", list(ZOSTAWIONE))
def test_no_saving_from_undoing_our_own_change(co):
    zm = ZOSTAWIONE[co]
    czysty, s = plan(20, 35), plan(20, 35, zm, nasz_zapis(**zm))
    assert abs(s["oszczednosc_p"] - czysty["oszczednosc_p"]) < 5 and koszt(s) == pytest.approx(koszt(czysty), abs=3)
    assert s["decyzja"]["obecne_p"] - koszt(s) == pytest.approx(s["oszczednosc_p"], abs=0.15)
    assert min(szczyty(s)) >= 75 and s["zysk_zmiany_p"] > 40, "powrót do ładowania nadal jest wart zapisu"
    assert s["zmiany"] or s["zmiany_przed"] or s["pozniej"], "ktoś musi przywrócić zwykłe ustawienia"


def test_a_saving_on_the_users_own_bad_setting_is_real():
    s = plan(20, 35, {"number.a": 0})                          # użytkownik sam wpisał 0 A: eManager naprawdę oszczędza
    assert s["oszczednosc_p"] > 100


# ---- prąd użytkownika -------------------------------------------------------------------------------------------
def zapis(bylo, ustaw, n=0, **kw):
    return {"id": f"z{n}", "zrodlo": "auto", "czas": "2026-12-20T04:00:00", "zmiany": [{"rola": "prad_ladowania_tou", "encja": "number.a", "bylo": bylo, "ustaw": ustaw, "stan": "potwierdzone"}], **kw}


def test_users_current_survives_a_lost_meter():
    w = [zapis(50, 10, dla_auta=True), zapis(10, 50, dla_auta=True), zapis(50, 0)]
    assert user_amps(w) == {"prad_ladowania_tou": 50}


@pytest.mark.parametrize("stary", [False, True])
def test_users_current_survives_a_full_log_and_a_restart(tmp_path, stary):
    s = Store(tmp_path)
    s.add_write(zapis(50, 0))
    for i in range(WRITES_KEEP + 5):
        s.add_write(zapis(0, 50, i) if i % 2 == 0 else zapis(50, 0, i))
    assert not any(w.get("id") == "z" for w in s.writes)
    if stary:                                                 # aktualizacja: poprzednia wersja miała tylko archiwum
        (tmp_path / "prady.json").unlink()
        with open(tmp_path / "zapisy_archiwum.jsonl", "a", encoding="utf-8") as f:
            f.write('{"urwana')
    for x in (s, Store(tmp_path)):
        assert user_amps(x.writes_copy(), x.prady) == {"prad_ladowania_tou": 50}
    assert json.loads((tmp_path / "prady.json").read_text())["user"] == {"prad_ladowania_tou": 50}
