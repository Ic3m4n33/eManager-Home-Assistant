"""Cały dom z dodatkami naraz: Octopus ładuje auto kiedy chce, przychodzi burza, a obok stoi drugi falownik. Te same zasady co w test_whole_house.py."""
import random
from datetime import timedelta

import pytest
from test_octopus_storm import disp, meteo, octo, warn
from test_whole_house import DAY, FUSE, M, SEL, Dom, check, streak

from domplan.ha import burza as BZ
from domplan.ha import devices as DV
from domplan.ha import falowniki as FA

DRUGI = {"id": "f2", "kategoria": "falownik2", "marka": "solis", "nazwa": "Garaż", "parametry": {"pojemnosc_baterii_kwh": 20.2, "moc_paneli_kwp": 3},
         "encje": {"bateria_procent": "sensor.soc2", "moc_pv": "sensor.pv2", "moc_baterii": "sensor.bat2", "prad_ladowania_tou": "number.xa", "max_prad_rozladowania": "number.xd",
                   "ladowanie_start_godzina": "number.xsh", "ladowanie_start_minuta": "number.xsm", "ladowanie_stop_godzina": "number.xeh", "ladowanie_stop_minuta": "number.xem"}}
X0 = {"number.xa": "45", "number.xd": "30", "number.xsh": "1", "number.xsm": "0", "number.xeh": "8", "number.xem": "0"}
h = lambda x: DAY + timedelta(hours=x)      # noqa: E731


class Duzy(Dom):
    """octopus: Octopus sam ładuje auto w losowych godzinach (ładowarka nie słucha limitu 0 A od nikogo innego); burza: (od, do); fal2: druga taka sama bateria."""
    octopus, burza, fal2, godziny = False, None, False, ()

    def __init__(self, monkeypatch, seed, octopus=False, burza=False, fal2=False, **k):
        super().__init__(monkeypatch, seed, **k)
        R = random.Random(seed + 7000)
        self.cfg.main_fuse_a = 80 if octopus else FUSE
        dod = []
        if octopus:
            self.octopus, a = True, R.randrange(18, 34) / 2
            self.godziny = [(a, a + R.choice([.5, 1, 2])), (a + 4, a + 4 + R.choice([.5, 1.5]))]
            self.klamie = R.random() < .3                           # Octopus zapowiada ładowanie, a auto nie rusza
            dod.append(octo())
        if burza:
            a = R.uniform(12, 20)
            self.burza, self.znana = (a, a + R.uniform(2, 8)), a - R.uniform(0, 4)
            dod.append(meteo())
        if fal2:
            self.fal2 = True
            dod.append(DRUGI)
            self.v |= X0
            self.cfg.inverter_brand = "solis"
            self.cfg = FA.razem(self.cfg, [DRUGI])
        dom = DV.all_devices()
        monkeypatch.setattr("domplan.ha.devices.all_devices", lambda *a: [*dom, *dod])
        self.boot()

    def auto_octopus(self):
        t = self.hour()
        return self.octopus and self.car and not self.klamie and (self.cheap(t) or any(a <= t < b for a, b in self.godziny))

    def full(self):
        """Dwie baterie dzielą się pracą po równo; każda najwyżej tyle, na ile pozwala JEJ prąd."""
        jego, moj = self.v["number.car"], self.v[self.held]
        if self.octopus:
            self.v["number.car"] = "32" if self.auto_octopus() else "0"
        if self.fal2:
            self.v[self.held] = str((float(moj) + float(self.v["number.xd"])) / 2)
        try:
            return super().full()
        finally:
            self.v["number.car"], self.v[self.held] = jego, moj

    def states(self):
        out = super().states()
        if self.octopus:
            zostalo = [(h(a), h(b)) for a, b in self.godziny if b > self.hour()]
            out |= {e: {"entity_id": e, **s} for e, s in disp(*zostalo, on="on" if any(a <= self.hour() < b for a, b in self.godziny) else "off").items()}
        if self.burza and self.znana <= self.hour() < self.burza[1]:
            out |= {e: {"entity_id": e, **s} for e, s in warn(h(self.burza[0]), h(self.burza[1])).items()}
        if self.fal2 and not self.dead:
            _, _, bat, _, pv, _ = self.full()
            for e, x, u in (("sensor.bat", bat / 2, "W"), ("sensor.bat2", bat / 2, "W"), ("sensor.pv", pv * .6, "W"), ("sensor.pv2", pv * .4, "W"), ("sensor.soc2", self.soc, "%")):
                out[e] = {"entity_id": e, "state": str(round(x, 1)), "attributes": {"unit_of_measurement": u}}
        elif self.fal2:
            out |= {e: {"entity_id": e, "state": "unavailable", "attributes": {}} for e in (*X0, "sensor.bat2", "sensor.pv2", "sensor.soc2")}
        return out

    def alert(self):
        return bool(self.burza and BZ.ostrzezenie(DV.all_devices(), self.states(), self.r._tz if getattr(self.r, "_tz", None) else __import__("zoneinfo").ZoneInfo("Europe/London"), self.now))

    def snapshot(self):
        """Plan z ostrzeżeniem o burzy nie przewiduje sprzedaży: bateria ma czekać z zapasem (tak liczy prawdziwy plan, patrz test_octopus_storm)."""
        super().snapshot()
        if self.alert():
            self.store.latest["sprzedaz"]["bloki"] = []
            for p in self.store.latest["plan"]:
                if p["stan"] == "export":
                    p["stan"] = "normal"

    def day(self):
        krok = self.r.__class__.watch_once

        def watch(r, *a, **k):
            if self.store.wake.is_set():                            # „przeliczam od razu” = nowy plan jeszcze w tej minucie
                self.store.wake.clear()
                self.snapshot()
            return krok(r, *a, **k)
        self.mp.setattr(self.r.__class__, "watch_once", watch)
        return super().day()


def dom(monkeypatch, seed, **k):
    w = Duzy(monkeypatch, seed, share=("proba", "sterowanie")[seed % 2], order=("oplacalnosc", "auto", "woda")[seed % 3], exp=(5.0, 14.5, 20.0)[seed // 3 % 3], **k)
    w.mp = monkeypatch
    w.day()
    check(w, 24)
    if w.octopus:
        assert not [x for x in w.log if x[1] == "number.car"], "ładowarką steruje Octopus, eManager ma jej nie ruszać"
    if w.burza:
        sprzedaz_w_burzy = [r for r in w.rows if r[7] and max(w.burza[0], w.znana) + .1 <= (r[0] - DAY).total_seconds() / 3600 < w.burza[1]]
        assert not sprzedaz_w_burzy, f"sprzedaż w czasie ostrzeżenia: {len(sprzedaz_w_burzy)} min"
    if w.fal2:
        assert {k: float(w.v[k]) for k in X0} == {k: float(v) for k, v in X0.items()}, "ustawienia drugiego falownika nie wróciły"
        assert not [r for r in w.rows if r[7]], "przy dwóch bateriach nie ma sprzedaży"
        ile = [t for t, e, _ in w.log if e in X0]
        assert len(ile) <= 40 and all(sum(t <= x < t + 60 * M for x in ile) <= 12 for t in ile), f"za dużo zapisów w drugim falowniku: {len(ile)}"
    return w


@pytest.mark.parametrize("seed", range(12))
def test_octopus_charges_the_car(monkeypatch, seed):
    dom(monkeypatch, 400 + seed, octopus=True)


@pytest.mark.parametrize("seed", range(12))
def test_a_storm_is_coming(monkeypatch, seed):
    dom(monkeypatch, 500 + seed, burza=True)


@pytest.mark.parametrize("seed", range(12))
def test_two_inverters(monkeypatch, seed):
    dom(monkeypatch, 600 + seed, fal2=True)


@pytest.mark.parametrize("seed", range(16))
def test_everything_at_once(monkeypatch, seed):
    """Octopus, burza, drugi falownik (co drugi dom) i dwa auta (gdy autem nie steruje Octopus)."""
    dom(monkeypatch, 700 + seed, octopus=seed % 4 < 2, burza=True, fal2=seed % 2 == 0, dwa=seed % 4 >= 2)


def test_these_days_really_check_the_extras(monkeypatch):
    """Zabezpieczenie testu: w tych dniach Octopus naprawdę ładuje, bateria naprawdę jest wstrzymywana w obu falownikach, a burza przerywa sprzedaż."""
    a = Duzy(monkeypatch, 401, octopus=True, fal2=True, faults=False)
    a.mp, a.plug, a.klamie, a.soc, a.godziny = monkeypatch, (6, 24), False, 90, [(17, 18.5)]
    a.day()
    check(a, 24)
    assert max(r[3] for r in a.rows) > 7000 and {x for _, e, x in a.log if e == a.held} >= {0.0} and {x for _, e, x in a.log if e == "number.xd"} == {0.0, 30.0}
    b = Duzy(monkeypatch, 501, burza=True, faults=False)
    b.mp, b.block, b.soc, b.burza, b.znana = monkeypatch, ("17:00", "19:00", 50), 95, (17.9, 23), 17.9
    b.day()
    sprzedane = [(r[0] - DAY).total_seconds() / 3600 for r in b.rows if r[7]]
    assert sprzedane and max(sprzedane) < 18.1
    assert SEL in b.v
    assert streak(b.rows, lambda r: r[6] > FUSE * 230) <= 1
