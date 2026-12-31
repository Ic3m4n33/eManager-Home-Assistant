"""Ochrona pamięci falownika (EEPROM): wspólne zasady zapisu dla falowników z własnym sterownikiem (GivEnergy przez
GivTCP i profile ze sterowniki.py) oraz licznik zapisów dla wszystkich marek.

Strażnik działa co minutę, a plan przelicza się co kilka–kilkadziesiąt minut i za każdym razem trochę się różni
(cel ±1%, początek trwającego bloku). Bez tych zasad każda drobna różnica byłaby zapisem:
  • ładowanie, które ma ruszyć w ciągu godziny (albo już trwa), a falownik go nie ma – zapis OD RAZU,
  • sama zmiana celu o mniej niż SOC_STEP % – bez zapisu,
  • inne zmiany: tego samego chcą dwa przeliczenia planu z rzędu (albo czekamy już godzinę) i od poprzedniej zmiany
    minęła co najmniej godzina,
  • początek okna, które już trwa, zostaje taki, jaki jest w falowniku.
To nie jest limit liczby zapisów. Licznik (warn) tylko ostrzega, że zapisów jest dużo – niczego nie blokuje.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .data import _num

SOC_STEP = 3             # zmianę celu mniejszą niż tyle % pomijamy
GAP_MIN = 60             # odstęp między niepilnymi zmianami (jak w apply.anti_flap)
SOON_MIN = 60            # ładowanie zaczynające się w ciągu tylu minut jest pilne
RUN_GAP_MIN = 4          # dwa przeliczenia bliżej siebie niż tyle minut liczymy jako jedno
WAIT_MAX_MIN = 60        # plan ciągle się waha: po tylu minutach zapisujemy to, czego chce teraz

WARN_DAY = 10            # ostrzeżenie, gdy zapisów dziś jest więcej (EEPROM ok. 100 000 zapisów, starsze mniej)
WARN_DAY_BRAND = {"givenergy_givtcp": 100}      # GivEnergy: szacunek społeczności ok. 1 mln zapisów
OK_STATES = ("wyslane", "potwierdzone", "niepotwierdzone")


def _time(s) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s)[:19])
    except ValueError:
        return None


def unread(writes: list[dict], states: dict) -> bool:
    """Falownik (integracja) nie podaje teraz obecnej wartości któregoś z ustawień – nie zapisujemy w ciemno.
    „unavailable” różni się od każdej wartości planu, więc bez tego krótka przerwa w łączności dawałaby zapis."""
    return any(w.get("jak") != "brak" and str((states.get(w.get("czytaj") or w["encja"]) or {}).get("state")).lower() in ("none", "", "unknown", "unavailable")
               for w in writes)


def keep_start(want: dict | None, now: datetime, covered) -> dict | None:
    """Blok już trwa i falownik już ładuje: początek zostaje taki, jaki jest w falowniku. Plan zaczyna się zawsze od
    „teraz”, więc bez tego godzina startu byłaby przepisywana przy każdym przeliczeniu przez całą noc."""
    if not want or covered is None or not want["od"] <= now < want["do"]:
        return want
    m = now.hour * 60 + now.minute
    if not covered(m):
        return want
    back = 0
    while back < 1440 and covered((m - back - 1) % 1440):
        back += 1
    if back >= 1440:                                    # ładuje całą dobę – nie ma początku do zachowania
        return want
    return {**want, "od": now.replace(second=0, microsecond=0) - timedelta(minutes=back)}


def _last(store, tag: str, dry: bool) -> datetime | None:
    if dry:
        t = [_time(x.get("czas")) for x in store.trial_copy() if x.get("dry") and str(x.get("sig", "")).startswith(tag + "|")]
    else:
        t = [_time(w.get("czas")) for w in store.writes_copy() if w.get("zrodlo") == "auto" and w.get("sterownik") and w.get("urzadzenie") != "sprzedaz"
             and any(r.get("stan") in OK_STATES for r in w.get("zmiany") or [])]
    t = [x for x in t if x]
    return max(t) if t else None


def _only_target(writes: list[dict], cel) -> bool:
    return all(str(w["rola"]).endswith("soc") and _num(w["ustaw"]) == _num(cel) and _num(w["bylo"]) is not None for w in writes)


def settle(store, writes: list[dict], want: dict | None, snap: dict | None, now: datetime, covered, tag: str,
           dry: bool = False) -> list[dict]:
    """Które z potrzebnych zapisów zrobić teraz: wszystkie albo żadnego (ustawienia jednego okna idą razem).
    covered(minuta doby) – czy falownik już teraz ładowałby wtedy z sieci; None = marka sterowana „na żądanie”
    (start i stop muszą być na czas, więc są pilne; czekają tylko zmiany oznaczone „cel”)."""
    key = "_czeka_dry" if dry else "_czeka"
    if not writes or (want and _only_target(writes, want["cel"])
                      and all(abs(_num(w["bylo"]) - _num(w["ustaw"])) < SOC_STEP for w in writes)):
        setattr(store, key, None)
        return []
    if covered is None:
        if not all(w.get("cel") for w in writes):
            return writes
    elif want:
        t = max(now, want["od"])
        while t < want["do"] and t <= now + timedelta(minutes=SOON_MIN):
            if not covered(t.hour * 60 + t.minute):
                setattr(store, key, None)
                return writes
            t += timedelta(minutes=5)
    last = _last(store, tag, dry)
    gap_ok = not (last and timedelta(0) <= now - last < timedelta(minutes=GAP_MIN))
    if covered is not None:
        run = (snap or {}).get("czas")
        sig = "brak" if not want else f"{want['od']:%H:%M}-{want['do']:%H:%M}"
        prev = getattr(store, key, None)
        if prev is None or prev["sig"] != sig:
            setattr(store, key, {"sig": sig, "run": run, "czas": now, "od": prev["od"] if prev else now})
            prev = None if prev is None else {**prev, "run": run}
        same_twice = prev is not None and prev["sig"] == sig and prev["run"] != run \
            and now - prev["czas"] >= timedelta(minutes=RUN_GAP_MIN)
        waited = prev is not None and now - prev["od"] >= timedelta(minutes=WAIT_MAX_MIN)
        if not (same_twice or waited):
            return []
    if not gap_ok:
        return []
    setattr(store, key, None)
    return writes


# ---- licznik ------------------------------------------------------------------------------------------------
def stats(store, now: datetime, brand: str | None = None) -> dict:
    """Zapisy do falownika: dziś, średnio na dobę z ostatnich 30 dni i próg ostrzeżenia. Ładowarka, grzałka i pompa ciepła się nie liczą.
    Dziennik ma 500 wpisów, więc przy wielu zapisach średnia obejmuje mniej dni („dni”)."""
    from .pamiec import prog
    days: dict[str, int] = {}
    first = None
    for w in store.writes_copy():
        t = _time(w.get("czas"))
        if not t or t < now - timedelta(days=30):
            continue
        first = min(first or t, t)
        if w.get("urzadzenie") in ("ev", "eddi", "pompa", "falownik2") or w.get("zrodlo") not in ("auto", "przycisk"):
            continue
        n = sum(1 for r in w.get("zmiany") or [] if r.get("stan") in OK_STATES)
        days[t.date().isoformat()] = days.get(t.date().isoformat(), 0) + n
    span = 1 if first is None else (now.date() - first.date()).days + 1
    return {"dzis": days.get(now.date().isoformat(), 0), "srednio": round(sum(days.values()) / span, 1), "dni": span,
            "prog": prog(store.control_copy(), bool((getattr(store, "latest", None) or {}).get("kilka_por")), WARN_DAY_BRAND.get(brand, WARN_DAY))}


def warn(store, now: datetime, brand: str | None, notice) -> bool:
    """Dużo zapisów dziś → jedno powiadomienie na dobę. Sterowanie działa dalej."""
    s = stats(store, now, brand)
    if s["prog"] is None or s["dzis"] <= s["prog"]:
        return False
    notice("auto_duzo:" + now.strftime("%Y-%m-%d"),
           f"Dużo zapisów do falownika dziś: {s['dzis']} (średnio {s['srednio']} na dobę). Pamięć falownika ma ograniczoną "
           "liczbę zapisów – sprawdź zakładkę Zmiany. Sterowanie działa dalej.",
           f"Many inverter writes today: {s['dzis']} (average {s['srednio']} a day). Inverter memory takes a limited number of "
           "writes – check the Changes tab. Control keeps running.")
    return True
