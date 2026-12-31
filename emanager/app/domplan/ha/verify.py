"""Sprawdzanie, czy eManager wybrał właściwe czujniki – bez wiedzy technicznej po stronie użytkownika.

Zamiast pytać „która encja to moc sieci?”, eManager sam szuka dowodów:
  • odczyt      – encja istnieje, ma wartość, właściwą jednostkę i możliwy zakres,
  • bilans      – słońce + sieć = dom + bateria w kilku RÓŻNYCH odczytach (czujnik jest potwierdzony tylko wtedy,
                  gdy bez niego bilans by się nie zamknął – 0 W niczego nie dowodzi),
  • czajnik     – włączony czajnik musi być widoczny w zużyciu domu i w tym, skąd dom bierze prąd,
  • % baterii   – rośnie, gdy bateria się ładuje, maleje, gdy oddaje,
  • skok mocy   – urządzenie dodatkowe włącza się i o tyle samo rośnie zużycie domu (albo pobór z sieci),
  • użytkownik  – jedno proste pytanie: „czy tak pokazuje aplikacja falownika?”.
Gdy bilans się nie zgadza, sprawdzamy inne pasujące czujniki i proponujemy zestaw, który go zamyka.

Stany: „potwierdzone” (jest dowód), „dziala” (odczyt poprawny, dowód przyjdzie), „zle” (coś trzeba poprawić).
Ten moduł NICZEGO nie zapisuje w Home Assistant – tylko czyta.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime
from itertools import product

from .devices import ROLES
from .flow import noise_w, watts

CORE = ("moc_pv", "zuzycie_domu", "moc_baterii", "moc_sieci_falownik")
MISSING = (None, "", "unavailable", "unknown")
MIN_TOTAL_W = 500.0        # poniżej tej sumy mocy bilans niczego nie dowodzi
NEED_GOOD = 4              # tyle różnych, zgodnych odczytów potwierdza czujnik
NEED_FIX = 6               # poprawka (zamiana czujnika) wymaga więcej dowodów niż potwierdzenie
WINDOW = 8                 # tyle ostatnich różnych odczytów bierzemy pod uwagę
KETTLE_W = 900.0           # tyle musi przybyć w domu po włączeniu czajnika
KETTLE_S = 120             # tyle sekund czekamy na czajnik
STEP_W = 800.0             # skok mocy urządzenia, który da się rozpoznać w zużyciu domu


def _b(pl: str, en: str) -> dict:
    return {"pl": pl, "en": en}


def key(role: str, eid: str) -> str:
    return f"{role}|{eid}"


# ----------------------------------------------------------------------------------------------
# 1. Sam odczyt
# ----------------------------------------------------------------------------------------------
def reading(role: str, eid: str, states: dict, sun_down: bool = False) -> dict | None:
    """Co jest nie tak z samym odczytem (tekst w obu językach) albo None, gdy wygląda dobrze."""
    st = states.get(eid)
    if st is None:
        return _b("Tego czujnika nie ma już w Home Assistant.", "This sensor no longer exists in Home Assistant.")
    v = st.get("state")
    if v in MISSING:
        if (ROLES.get(role) or {}).get("domains", [""])[0] == "button":
            return None
        if role.startswith("osoba"):
            return (_b("Telefon nie podaje lokalizacji. Włącz „Lokalizację w tle” w aplikacji Home Assistant albo wybierz osobę („person…”).",
                       "The phone isn't sharing its location. Turn on “Background location” in the Home Assistant app, or pick a person (“person…”).")
                    if eid.startswith("device_tracker.") else
                    _b("Żadne urządzenie tej osoby nie podaje lokalizacji.", "None of this person's devices share a location."))
        return _b("Czujnik nie podaje teraz żadnej wartości.", "The sensor has no value right now.")
    unit = (st.get("attributes") or {}).get("unit_of_measurement") or ""
    want = (ROLES.get(role) or {}).get("units") or ()
    if want and unit and unit not in want:
        return _b(f"Ma jednostkę {unit}, a powinien {' lub '.join(want)}.", f"Its unit is {unit}; it should be {' or '.join(want)}.")
    try:
        x = float(v)
    except (TypeError, ValueError):
        return _b("To nie jest liczba.", "This isn't a number.") if want else None
    if role == "bateria_procent" and not 0 <= x <= 100:
        return _b(f"Poziom baterii {x:g}% jest niemożliwy.", f"A battery level of {x:g}% isn't possible.")
    if role.startswith("temp") and not -40 < x < 120:
        return _b("Brak podłączonej sondy temperatury.", "No temperature probe is connected.")
    w = watts(states, eid) if want and "W" in want else None
    if w is not None and abs(w) > 100_000:
        return _b("Wartość jest niemożliwie duża jak na dom.", "The value is impossibly large for a home.")
    if role == "moc_pv" and w is not None and sun_down and w > 100:
        return _b(f"Pokazuje {w:.0f} W, a słońce jest pod horyzontem – to nie są panele.",
                  f"Shows {w:.0f} W while the sun is below the horizon – that isn't the solar.")
    return None


def slonce_nisko(states: dict) -> bool | None:
    """Noc albo słońce tuż nad horyzontem (poniżej 3°): falownik może wtedy spać i nie podawać odczytu. None = nie wiadomo."""
    try:
        return float((states["sun.sun"].get("attributes") or {})["elevation"]) < 3
    except (KeyError, TypeError, ValueError):
        return None


def sun_down(states: dict) -> bool:
    """Słońce wyraźnie pod horyzontem (encja sun.sun jest w każdym HA)."""
    s = states.get("sun.sun") or {}
    try:
        return s.get("state") == "below_horizon" and float((s.get("attributes") or {}).get("elevation")) < -6
    except (TypeError, ValueError):
        return False


# ----------------------------------------------------------------------------------------------
# 2. Bilans energii
# ----------------------------------------------------------------------------------------------
def powers(states: dict) -> dict[str, float]:
    """Wszystkie czujniki mocy w HA (W) – jedna „fotografia” domu."""
    out = {}
    for eid, st in states.items():
        if eid.startswith("sensor.") and (st.get("attributes") or {}).get("unit_of_measurement") in ("W", "kW"):
            w = watts(states, eid)
            if w is not None and abs(w) <= 100_000:
                out[eid] = w
    return out


def _allow(pv, load, b, g) -> tuple[float, float]:
    """(ile może brakować, ile może ubyć na straty falownika)."""
    return noise_w(pv, load, b, g), max(150.0, 0.12 * (pv + load + abs(b) + abs(g)))


def _fits(pv, load, b, g, signs=None) -> tuple[bool, float, tuple]:
    """Czy bilans się zamyka (przy najlepszych – albo podanych – znakach baterii i sieci)."""
    lo, hi = _allow(pv, load, b, g)
    best = None
    for sb, sg in ([signs] if signs else product((1, -1), (1, -1))):
        r = pv + sg * g - load - sb * b
        cost = abs(r) * (2 if r < 0 else 1)
        if best is None or cost < best[1]:
            best = (-lo <= r <= hi, cost, (sb, sg))
    return best


def _four(sample: dict, encje: dict):
    v = [sample.get(encje.get(r) or "") for r in CORE]
    return None if any(x is None for x in v) else (max(0.0, v[0]), max(0.0, v[1]), v[2], v[3])


def balance(samples: list[dict], encje: dict) -> dict:
    """Wynik bilansu dla wybranych czterech czujników: ile odczytów się zgadza i które czujniki to potwierdza."""
    qs = [q for s in samples if (q := _four(s, encje)) is not None and sum(abs(x) for x in q) >= MIN_TOTAL_W]
    n = len(qs)
    # znak czujnika się nie zmienia, więc liczy się JEDNA para znaków dla wszystkich odczytów –
    # dobierana osobno do każdego odczytu pozwalałaby „zgadzać się” przypadkowym czujnikom
    good, strong = 0, dict.fromkeys(CORE, 0)
    for signs in product((1, -1), (1, -1)):
        hits = [q for q in qs if _fits(*q, signs=signs)[0]]
        if len(hits) > good:
            good = len(hits)
            strong = {r: sum(abs(q[k]) > 1.5 * _allow(*q)[1] for q in hits) for k, r in enumerate(CORE)}
    full = all(encje.get(r) for r in CORE)
    state = ("brak" if not full else "za_malo" if n < NEED_GOOD else
             "ok" if good >= NEED_GOOD and n - good <= 1 else "zle" if good <= 0.25 * n else "za_malo")
    return {"stan": state, "zgodne": good, "odczyty": n, "potrzeba": NEED_GOOD,
            "potwierdza": [r for r in CORE if state == "ok" and strong[r] >= NEED_GOOD - 1]}


def better_set(samples: list[dict], encje: dict, cands: dict, per_role: int = 6) -> dict | None:
    """Gdy bilans się nie zamyka (albo brakuje czujnika): inny zestaw kandydatów, który zamyka go we WSZYSTKICH odczytach.
    Zwraca tylko wynik jednoznaczny – najmniej zmian, a drugi taki sam zestaw nie istnieje. Nie zgadujemy."""
    use = [s for s in samples][-WINDOW:]
    if len(use) < NEED_FIX:
        return None
    # czujnik, który z nazwy najlepiej pasuje do INNEJ roli (np. moc baterii jako panele), nie jest poprawką
    own = {lst[0]: r for r in CORE if (lst := cands.get(r) or [])}
    opts = []
    for r in CORE:
        cur = encje.get(r)
        lst = ([cur] if cur else []) + [c for c in (cands.get(r) or []) if c != cur and own.get(c, r) == r]
        lst = [c for c in lst if sum(c in s for s in use) >= len(use) - 1]
        if r in ("moc_pv", "zuzycie_domu"):                  # panele i dom nie mają mocy ujemnej
            lst = [c for c in lst if all(s.get(c, 0) >= -20 for s in use)]
        lst = lst[:per_role]
        if not lst:
            return None
        opts.append(lst)
    # jedna pomyłka to jedna zamiana (plus czujniki, których w ogóle nie było); więcej zmian = zgadywanie
    limit = 1 + sum(1 for r in CORE if not encje.get(r))
    found = []
    for combo in product(*opts):
        if len(set(combo)) < 4 or sum(1 for r, c in zip(CORE, combo) if c != encje.get(r)) > limit:
            continue
        e = dict(zip(CORE, combo))
        changed = sum(1 for r in CORE if e[r] != encje.get(r))
        for signs in product((1, -1), (1, -1)):
            total = n = 0
            strong = dict.fromkeys(CORE, 0)
            for s in use:
                q = _four(s, e)
                if q is None or sum(abs(x) for x in q) < MIN_TOTAL_W:
                    continue
                ok, cost, _ = _fits(*q, signs=signs)
                if not ok:
                    break
                n, total = n + 1, total + cost
                _, hi = _allow(*q)
                for r, x in zip(CORE, q):
                    strong[r] += abs(x) > 1.5 * hi
            else:
                # każda ZMIENIONA rola musi mieć dowód – czujnik, który ma stale 0 W, pasowałby zawsze
                if n >= NEED_FIX and all(strong[r] >= NEED_GOOD - 1 for r in CORE
                                              if e[r] != encje.get(r) or r == "zuzycie_domu"):   # dom zawsze coś zużywa
                    found.append((changed, total / n, combo))
    found.sort()
    if not found or found[0][0] == 0:
        return None
    first = found[0]
    rivals = [f for f in found[1:] if f[0] == first[0] and f[2] != first[2]]
    if rivals:
        return None                                          # dwa równie dobre zestawy – niech zdecyduje użytkownik
    return {r: c for r, c in zip(CORE, first[2]) if c != encje.get(r)}


# ----------------------------------------------------------------------------------------------
# 3. Zbieranie dowodów (kreator co kilka sekund, potem pętla co minutę)
# ----------------------------------------------------------------------------------------------
class Collector:
    """Ostatnie RÓŻNE odczyty domu i trwające próby. Potwierdzenia zapisuje store.verify (przetrwają restart)."""

    def __init__(self):
        self.samples: deque[dict] = deque(maxlen=WINDOW)
        self.kettle: dict | None = None
        self.prev: dict | None = None
        self.soc: dict | None = None

    def add(self, states: dict, ids) -> None:
        """Dodaj odczyt, o ile czujniki naprawdę się zmieniły (ten sam odczyt dwa razy to nie drugi dowód)."""
        p = powers(states)
        ids = [i for i in ids if i]
        last = self.samples[-1] if self.samples else None
        if last is not None and all(last.get(i) == p.get(i) for i in ids):
            return
        self.samples.append(p)

    # ---- czajnik -------------------------------------------------------------------------------
    def kettle_start(self, states: dict, now: datetime) -> None:
        self.kettle = {"od": now, "baza": powers(states), "wynik": None}

    def kettle_check(self, states: dict, encje: dict, now: datetime) -> dict | None:
        """Wynik testu czajnika: czeka / ok / inny (skoczył INNY czujnik) / brak."""
        k = self.kettle
        if not k:
            return None
        if k["wynik"]:
            return k["wynik"]
        base, p = k["baza"], powers(states)
        left = max(0, KETTLE_S - int((now - k["od"]).total_seconds()))
        d = {e: p[e] - base[e] for e in p if e in base}
        up = d.get(encje.get("zuzycie_domu") or "", 0.0)
        if up >= KETTLE_W:
            dpv, db, dg = (d.get(encje.get(r) or "", 0.0) for r in ("moc_pv", "moc_baterii", "moc_sieci_falownik"))
            proof = ["zuzycie_domu"]
            gap = min(((abs(dpv + sg * dg - sb * db - up)), sb, sg) for sb in (1, -1) for sg in (1, -1))[0]
            if gap <= 0.35 * up:
                proof += [r for r, x in (("moc_baterii", db), ("moc_sieci_falownik", dg)) if abs(x) >= 0.5 * up]
            elif left:                                          # dom już skoczył, bateria / sieć jeszcze nie odświeżone
                return {"stan": "czeka", "zostalo": left, "skok_w": round(up)}
            k["wynik"] = {"stan": "ok", "skok_w": round(up), "potwierdza": proof}
        elif left == 0:
            mine = {encje.get(r) for r in CORE}
            other = sorted(((x, e) for e, x in d.items() if e not in mine and KETTLE_W <= x <= 4000), reverse=True)
            k["wynik"] = {"stan": "inny" if other else "brak", "czujniki": [e for _, e in other[:3]]}
        return k["wynik"] or {"stan": "czeka", "zostalo": left}

    # ---- co minutę -----------------------------------------------------------------------------
    def tick(self, store, devices: list[dict], states: dict, flow: dict, now: datetime) -> list[str]:
        """Jeden krok pętli: dopisz odczyt i zapisz nowe potwierdzenia. → lista nowych (rola|encja)."""
        inv = next((d for d in devices if d.get("kategoria") == "falownik"), None)
        new: dict[str, str] = {}
        if inv:
            e, suma = inv["encje"], inv.get("razem") or inv["encje"]      # dwa falowniki: bilans zgadza się tylko dla sumy
            self.add(states, [suma.get(r) for r in CORE])
            for r in balance(list(self.samples), suma)["potwierdza"]:
                new[key(r, e[r])] = "bilans"
            if (s := self._soc_step(flow)) and e.get("bateria_procent"):
                new[key("bateria_procent", e["bateria_procent"])] = s
        p = powers(states)
        if self.prev is not None:
            dl = (flow.get("dom") or 0) - self.prev["dom"]
            dg = (flow.get("siec") or 0) - self.prev["siec"]
            for d in devices:
                eid = (d.get("encje") or {}).get("moc") if not d.get("rdzen") else None
                if not eid or eid not in p or eid not in self.prev["moce"]:
                    continue
                x = p[eid] - self.prev["moce"][eid]
                if abs(x) >= STEP_W and any(abs(y - x) <= 0.35 * abs(x) for y in (dl, dg)):
                    new[key("moc", eid)] = "skok"
        self.prev = {"moce": p, "dom": flow.get("dom") or 0, "siec": flow.get("siec") or 0}
        return store.verify_add(new, now)

    def _soc_step(self, flow: dict) -> str | None:
        """% baterii zmienia się w tę stronę, w którą płynie prąd (zmiana o co najmniej 2 punkty)."""
        soc, b = flow.get("soc"), flow.get("bateria")
        if soc is None or b is None or flow.get("przyblizone"):
            self.soc = None
            return None
        a = self.soc
        if a is None or (abs(b) >= 200 and a["znak"] * b < 0):            # nowy kierunek → licz od nowa
            self.soc = {"od": soc, "znak": (1 if b > 0 else -1) if abs(b) >= 200 else 0}
            return None
        if a["znak"] == 0:
            if abs(b) >= 200:
                self.soc = {"od": soc, "znak": 1 if b > 0 else -1}
            return None
        if (soc - a["od"]) * a["znak"] >= 2:
            self.soc = {"od": soc, "znak": a["znak"]}
            return "kierunek"
        return None


# ----------------------------------------------------------------------------------------------
# 4. Werdykt dla ludzi
# ----------------------------------------------------------------------------------------------
PROOF = {
    "bilans": _b("Zgadza się z innymi odczytami.", "Matches the other readings."),
    "czajnik": _b("Czajnik było widać.", "The kettle showed up."),
    "kierunek": _b("Zmienia się tak, jak płynie prąd.", "Moves the way the power flows."),
    "skok": _b("Włączenie było widać w zużyciu domu.", "Switching on showed up in the house load."),
    "uzytkownik": _b("Potwierdzone przez Ciebie.", "Confirmed by you."),
}
WAIT = {
    "moc_pv": _b("Odczyt działa. Potwierdzę go, gdy zaświeci słońce.", "Reading works. I'll confirm it when the sun is out."),
    "zuzycie_domu": _b("Odczyt działa. Zbieram dowody…", "Reading works. Gathering evidence…"),
    "moc_baterii": _b("Odczyt działa. Potwierdzę go, gdy bateria popracuje.", "Reading works. I'll confirm it when the battery is working."),
    "moc_sieci_falownik": _b("Odczyt działa. Potwierdzę go przy większym poborze lub oddawaniu.",
                             "Reading works. I'll confirm it with more import or export."),
    "bateria_procent": _b("Odczyt działa. Potwierdzę go, gdy poziom się zmieni.", "Reading works. I'll confirm it when the level changes."),
    "moc": _b("Odczyt działa. Potwierdzę go, gdy urządzenie się włączy.", "Reading works. I'll confirm it when the device switches on."),
}
BEZ_WEZWANIA = ("wezwanie_od", "wezwanie_do", "wezwanie_rodzaj", "udzial")
FINE = _b("Odczyt działa.", "Reading works.")


def verdict(dev: dict, states: dict, proofs: dict, bal: dict | None = None) -> dict:
    """Wynik dla jednego urządzenia: każdy podłączony odczyt + stan całości."""
    down, rows = sun_down(states), []
    for role, eid in (dev.get("encje") or {}).items():
        if not eid or role not in ROLES:
            continue
        bad = reading(role, eid, states, down)
        if bad and role in BEZ_WEZWANIA and str((states.get(eid) or {}).get("state")).lower() == "unknown":
            bad = None                                       # Axle nic teraz nie ogłosiło – to nie awaria
        pr = (proofs or {}).get(key(role, eid))
        if bad:
            stan, opis = "zle", bad
        elif pr:                                             # raz zdobyty dowód jest mocniejszy niż chwilowy rozjazd odczytów
            stan, opis = "potwierdzone", PROOF.get(pr.get("dowod"), FINE)
        elif bal and bal.get("stan") == "zle" and role in CORE:
            stan, opis = "zle", _b("Nie zgadza się z pozostałymi odczytami.", "Doesn't match the other readings.")
        elif role in WAIT:
            stan, opis = "dziala", WAIT[role]
        else:
            stan, opis = "potwierdzone", FINE
        rows.append({"rola": role, "encja": eid, "stan": stan, "opis": opis})
    if dev.get("kategoria") == "pogoda" and (w := (dev.get("encje") or {}).get("pogoda")) in states:
        feat = (states[w].get("attributes") or {}).get("supported_features")
        if isinstance(feat, int) and not feat & 2:                       # 2 = prognoza godzinowa
            for r in rows:
                if r["rola"] == "pogoda":
                    r.update(stan="zle", opis=_b("Ta pogoda nie ma prognozy godzinowej – wybierz inną.",
                                                 "This weather source has no hourly forecast – pick another."))
    # brak wartości w odczycie POBOCZNYM nie psuje całego urządzenia
    must = {r for r in (dev.get("encje") or {}) if ROLES.get(r, {}).get("required") or r in CORE or r in ("moc", "pogoda")}
    lead = [r for r in rows if r["rola"] in must] or rows
    tot = ("brak" if not rows else "zle" if any(r["stan"] == "zle" for r in lead) else
           "potwierdzone" if all(r["stan"] == "potwierdzone" for r in lead) else "dziala")
    return {"id": dev.get("id"), "kategoria": dev.get("kategoria"), "stan": tot, "odczyty": rows}
