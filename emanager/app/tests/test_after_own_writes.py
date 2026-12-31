"""Plan po własnych zapisach: eManager zostawia falownik w różnych stanach (zmniejszony prąd, bateria trzymana dla auta, poziom
podniesiony na czas sprzedaży). Żaden z nich nie jest ustawieniem użytkownika: obie następne noce mają się ładować tak samo, jak
z czystego falownika, i nie może pojawić się „oszczędność” wynikająca tylko z tego, co eManager sam zmienił."""
import json
from datetime import datetime, time, timedelta, timezone

import pytest
from house import INV, House, config, typical_days
from test_charge_windows import COSY, T0, agile

from domplan.ha import chwilowe as CW
from domplan.ha import okna as OK
from domplan.ha import snapshot as SN
from domplan.ha.adapter import in_window, user_amps
from domplan.ha.live import run_once
from domplan.ha.store import WRITES_KEEP, Store
from domplan.inputs import Rate, Tariff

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


# ---- taryfy: Go, Intelligent Go (także z dodatkowymi godzinami), Cosy, Agile; Automat i Chroń -------------------
def jedna(a, b, tanio, drogo):
    return Tariff((Rate(a, b, tanio), Rate(b, a, drogo)), 12.0)


TARYFY = {"go": (jedna(time(0, 30), time(5, 30), 8.5, 29), (time(0, 30), time(5, 30))),
          "igo": (jedna(time(23, 30), time(5, 30), 7, 29), (time(23, 30), time(5, 30))),
          "cosy": (COSY, (time(4), time(7))), "agile": (agile(), (time(1), time(5)))}


def godziny(a, b):
    return dict(zip((INV[r] for r in OK.ROLE), (a.hour, a.minute, b.hour, b.minute)))


def na_taryfie(nazwa, wybor, zostawione, dodatkowe=False, zapisy=0):
    """Solis w trybie Sterowanie, 15 grudnia 20:00, bateria 35%; w falowniku stoi to, co eManager wpisał dwie godziny temu."""
    taryfa, cw = TARYFY[nazwa]
    now = T0.replace(hour=20, tzinfo=timezone.utc)
    h = Po(typical_days(now + timedelta(days=1), days=14, use=18.0), lambda n, d: SLONCE)
    for t, v in h.rows:
        if t > now - timedelta(hours=1):
            v["sensor.soc"] = 35
    zm = {"czysty": {}, "0 A": {"number.a": 0}, "puste": godziny(time(0), time(0)), "13-16": godziny(time(13), time(16)),
          "krótsze": godziny(cw[0], time((cw[0].hour + 2) % 24, cw[0].minute))}[zostawione]
    h.now, h.teraz, dev, store = now, {**godziny(*cw), **zm}, [], Store(None)
    n = now.replace(tzinfo=None)
    if dodatkowe:
        dysp = {"start": (now + timedelta(hours=2)).isoformat(), "end": (now + timedelta(hours=3)).isoformat(), "source": "SMART"}
        st0 = h.states
        h.states = lambda: {**st0(), "binary_sensor.d": {"entity_id": "binary_sensor.d", "state": "off", "attributes": {"planned_dispatches": [dysp], "completed_dispatches": [], "started_dispatches": []}}}
        dev = [{"id": "o", "kategoria": "dostawca", "marka": "octopus", "encje": {"dyspozycje": "binary_sensor.d"}, "parametry": {"okna": True, "sesje": True}}]
    store.set_control({**store.control_copy(), "tryb": "sterowanie", "urzadzenia": {"falownik": True}, "pamiec": {"wybor": wybor, "limit": 12 if dodatkowe or zapisy else 0}})
    if zm:
        store.add_write({"id": "n", "zrodlo": "auto", "wynik": "ok", "czas": (n - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S"), **({"sterownik": OK.NAZWA, "okno": "x"} if zostawione in ("puste", "13-16") else {}),
                         "zmiany": [{"rola": INVR[e], "encja": e, "bylo": 62.5 if e == "number.a" else 1, "ustaw": x, "stan": "potwierdzone"} for e, x in zm.items()]})
    cfg = config("pl", tariff=taryfa, cheap_window=cw, inverter_brand="solis_modbus")
    r = run_once(cfg, h, now, publish=True, archive={}, devices=dev, car={"ev": {}, "control": store.control_copy(), "zapisy_dzis": zapisy},
                 chwilowe=CW.zmiany(store, cfg, n), nasze=CW.nasze(store, cfg, h.states(), n))
    return r, SN.build(r, cfg, store, 1.0)


@pytest.mark.parametrize("wybor", ["automat", "chron"])
@pytest.mark.parametrize("nazwa", ["go", "igo", "igo+", "cosy", "agile"])
def test_every_tariff_plans_the_same_whatever_was_left_in_the_inverter(nazwa, wybor):
    plus, nazwa = nazwa.endswith("+"), nazwa.rstrip("+")
    r0, s0 = na_taryfie(nazwa, wybor, "czysty", plus)
    kilka = nazwa in ("cosy", "agile")
    assert r0.okna_toczone == (plus or kilka and wybor == "automat")
    if not plus and not kilka:
        assert abs(s0["oszczednosc_p"]) < 3, "przy jednej taniej porze zwykłe okno jest już najlepsze"
    if kilka and wybor == "automat":
        assert s0["oszczednosc_p"] > 20
    cw = TARYFY[nazwa][1]
    for co in ("0 A", "puste", "13-16", "krótsze"):
        r, s = na_taryfie(nazwa, wybor, co, plus)
        assert koszt(s) == pytest.approx(koszt(s0), abs=3), co
        assert s["oszczednosc_p"] == pytest.approx(s0["oszczednosc_p"], abs=3), co
        assert any(p["stan"] == "charge" for p in s["plan"]), co
        if s["ustawienia_falownika"]["okno"] is not None and co == "13-16":
            assert s["ustawienia_falownika"]["okno"] == "13:00–16:00", "ekran pokazuje to, co naprawdę stoi w falowniku"
        if kilka and wybor == "chron":                        # okno stoi w miejscu: plan nie może liczyć na ładowanie poza nim
            assert all(in_window(datetime.fromisoformat(p["t"]).time(), *cw) for p in s["plan"] if p["stan"] == "charge"), co


def test_reaching_the_daily_limit_goes_back_to_the_usual_hours():
    """Automat z limitem: limit zapisów na dziś wyczerpany, w falowniku zostało okno 13–16."""
    r, s = na_taryfie("cosy", "chron", "13-16", zapisy=12)
    r0, s0 = na_taryfie("cosy", "chron", "czysty", zapisy=12)
    assert not r.okna_toczone and koszt(s) == pytest.approx(koszt(s0), abs=1) and szczyty(s) == szczyty(s0)
