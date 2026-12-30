"""Zamiary domowników, których żadna prognoza nie zgadnie: wyjazd, bateria naładowana na godzinę i zmywarka albo pralka.

Każdy zamiar zmienia plan, a nie urządzenie:
  • wyjazd – w tym czasie dom zużywa tyle, co w nocy (albo tyle, co podczas poprzedniego wyjazdu); woda nie jest grzana z sieci,
    a dni wyjazdu nie uczą prognozy, więc po powrocie plan nie myśli, że dom zużywa tak mało,
  • bateria na godzinę – plan szuka najtańszych godzin, w których zdąży ją naładować (model.Requirement),
  • zmywarka, pralka, suszarka – dla każdej możliwej godziny odgrywamy cały plan z tym praniem i bierzemy najtańszą. eManager
    niczego nie włącza: mówi, kiedy włączyć. Zwykłe zmywanie jest już w prognozie zużycia, więc przebieg jest w niej PRZESUWANY,
    a nie doliczany drugi raz.
Dane: zamiary.json (store.intents).
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, time, timedelta

import numpy as np

from ..model import Requirement
from .data import _num

HALF = timedelta(minutes=30)
FMT = "%Y-%m-%dT%H:%M"
MAX_DAYS = 60                 # najdłuższy wyjazd
KEEP_DAYS = 45                # tak długo pamiętamy skończone wyjazdy (dłużej niż historia, z której uczy się prognoza)
SPRZETY = {"zmywarka": (1.0, 2.0), "pralka": (0.8, 2.0), "suszarka": (1.8, 2.0)}      # kWh i godziny, gdy nikt nie podał ani nie zmierzył
ZMIANA_P = 5.0                # zaplanowaną godzinę przesuwamy tylko wtedy, gdy nowa jest o tyle tańsza
ZMIANA_H = 1.0                # i nie w ostatniej godzinie
NIE_WIECEJ = 0.35             # przebieg zabiera innym półgodzinom najwyżej taką część ich zużycia


class IntentError(ValueError):
    def __init__(self, pl: str, en: str):
        super().__init__(pl)
        self.msg = {"pl": pl, "en": en}


def _t(s) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s)[:16]).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def _hm(s) -> time | None:
    try:
        h, m = (int(x) for x in str(s).split(":")[:2])
        return time(h, m)
    except (TypeError, ValueError):
        return None


def _z(s: datetime) -> str:
    return s.strftime(FMT)


def _half(t: datetime) -> datetime:
    return t.replace(minute=t.minute // 30 * 30, second=0, microsecond=0)


def normal(x) -> dict:
    """Zawsze pełny i poprawny słownik, także z uszkodzonego pliku."""
    x = x if isinstance(x, dict) else {}
    ok = lambda w: isinstance(w, dict) and _t(w.get("od")) and _t(w.get("do")) and _t(w["od"]) < _t(w["do"])      # noqa: E731
    p = x.get("pelna") if isinstance(x.get("pelna"), dict) and _hm(x["pelna"].get("o")) else None
    sp = {k: v for k, v in (x.get("sprzety") or {}).items() if k in SPRZETY and isinstance(v, dict)} if isinstance(x.get("sprzety"), dict) else {}
    return {"wyjazd": x.get("wyjazd") if ok(x.get("wyjazd")) else None, "byly": [w for w in x.get("byly") or [] if ok(w)],
            "pelna": p, "sprzety": sp, "zlecenia": [z for z in x.get("zlecenia") or [] if isinstance(z, dict) and z.get("rodzaj") in SPRZETY and _t(z.get("start"))]}


# ---- zmiany z interfejsu -------------------------------------------------------------------------------------------
def zmien(stan: dict, body: dict, now: datetime) -> dict:
    """Jedna zmiana z ekranu → nowy stan. Błąd = IntentError z tekstem dla użytkownika."""
    s, now, co = normal(stan), now.replace(tzinfo=None), body.get("co")
    if co == "wyjazd":
        od, do = _t(body.get("od")), _t(body.get("do"))
        if not od or not do:
            raise IntentError("Podaj, od kiedy i do kiedy nikogo nie będzie.", "Enter when you leave and when you return.")
        if do <= max(od, now):
            raise IntentError("Powrót musi być po wyjeździe i w przyszłości.", "The return must be after you leave and in the future.")
        if do - od > timedelta(days=MAX_DAYS):
            raise IntentError(f"Wyjazd może trwać najwyżej {MAX_DAYS} dni.", f"A trip can be {MAX_DAYS} days at most.")
        s["wyjazd"] = {"od": _z(od), "do": _z(do)}
    elif co == "powrot":                                       # wcześniejszy powrót albo odwołany wyjazd
        w = s["wyjazd"]
        if w and _t(w["od"]) < now - HALF:
            s["byly"].append({"od": w["od"], "do": _z(min(now, _t(w["do"])))})
        s["wyjazd"] = None
    elif co == "pelna":
        if body.get("usun"):
            s["pelna"] = None
        else:
            o, pr = _hm(body.get("o")), _num(body.get("proc"))
            if o is None or pr is None or not 20 <= pr <= 100:
                raise IntentError("Podaj godzinę i poziom baterii od 20 do 100%.", "Enter a time and a battery level from 20 to 100%.")
            kiedy = datetime.combine(now.date(), o)
            kiedy += timedelta(days=kiedy <= now)
            s["pelna"] = {"o": o.strftime("%H:%M"), "proc": round(pr), "codziennie": bool(body.get("codziennie")), "raz": _z(kiedy)}
    elif co == "sprzet":                                       # ile zużywa, jak długo pracuje, czy może ruszyć w nocy
        r, kwh, h = body.get("rodzaj"), _num(body.get("kwh")), _num(body.get("h"))
        if r not in SPRZETY or kwh is None or not 0.1 <= kwh <= 6 or h is None or not 0.5 <= h <= 6:
            raise IntentError("Podaj zużycie od 0,1 do 6 kWh i czas pracy od pół godziny do 6 godzin.", "Enter 0.1 to 6 kWh and half an hour to 6 hours.")
        s["sprzety"][r] = {"kwh": round(kwh, 2), "h": round(h * 2) / 2, "noc": bool(body.get("noc"))}
    elif co == "zaplanuj":
        r, start = body.get("rodzaj"), _t(body.get("start"))
        if r not in SPRZETY or not start or not now - HALF <= start <= now + timedelta(hours=36):
            raise IntentError("Tej godziny nie da się już zaplanować.", "That time can no longer be planned.")
        s["zlecenia"] = [z for z in s["zlecenia"] if z["rodzaj"] != r] + [{"rodzaj": r, "start": _z(_half(start))}]
    elif co == "odwolaj":
        s["zlecenia"] = [z for z in s["zlecenia"] if z["rodzaj"] != body.get("rodzaj")]
    else:
        raise IntentError("Nieznana zmiana.", "Unknown change.")
    return s


def sprzatnij(stan: dict, now: datetime, actual: list | None = None, zmierzone=None) -> dict:
    """Po czasie: skończony wyjazd przechodzi do „byłych” (z prawdziwym zużyciem), jednorazowe życzenie i skończone pranie znikają."""
    s, now = normal(stan), now.replace(tzinfo=None)
    if s["wyjazd"] and _t(s["wyjazd"]["do"]) <= now:
        s["byly"].append(dict(s["wyjazd"]))
        s["wyjazd"] = None
    s["byly"] = [w for w in s["byly"] if _t(w["do"]) > now - timedelta(days=KEEP_DAYS)]
    for w in s["byly"]:                                        # ile dom naprawdę zużywał, gdy nikogo nie było (pierwsze i ostatnie 3 h pomijamy)
        if w.get("kwh") is None and actual:
            a, z = _t(w["od"]) + 6 * HALF, _t(w["do"]) - 6 * HALF
            v = [zu for t, zu, _ in actual if zu is not None and a <= t < z]
            if len(v) >= 24:
                w["kwh"] = round(sum(v) / len(v), 4)
    p = s["pelna"]
    if p and not p.get("codziennie") and (_t(p.get("raz")) or now) <= now:
        s["pelna"] = None
    s["zlecenia"] = [z for z in s["zlecenia"] if _t(z["start"]) + HALF * len(profil(s, z["rodzaj"], zmierzone)[0]) > now]
    return s


# ---- wyjazd ------------------------------------------------------------------------------------------------------
def _okresy(s: dict) -> list[tuple[datetime, datetime]]:
    return [(_t(w["od"]), _t(w["do"])) for w in s["byly"] + ([s["wyjazd"]] if s["wyjazd"] else [])]


def nieobecny(s: dict, t: datetime) -> bool:
    return any(a <= t < z for a, z in _okresy(s))


def bez_wyjazdow(s: dict, starts: list, wartosci: np.ndarray) -> np.ndarray:
    """Zużycie bez dni wyjazdu (braki uzupełnia potem typowy dzień), żeby prognoza nie nauczyła się pustego domu."""
    out = wartosci.copy()
    for a, z in _okresy(s):
        out[[a <= t < z for t in starts]] = np.nan
    return out


def pusty_dom(s: dict, starts: list, wartosci: np.ndarray) -> float | None:
    """Ile kWh na pół godziny zużywa dom, gdy nikogo nie ma: z poprzednich wyjazdów, a bez nich – jak w środku nocy."""
    if s["byly"] and (z := [w["kwh"] for w in s["byly"] if w.get("kwh") is not None]):
        return z[-1]
    noc = [float(v) for t, v in zip(starts, wartosci) if 2 <= t.hour < 5 and not np.isnan(v)]
    return float(np.median(noc)) if len(noc) >= 12 else None


def prognoza_wyjazdu(s: dict, slots: list, pusty: float | None) -> np.ndarray:
    """O ile zmienić prognozę zużycia w każdej półgodzinie (≤ 0)."""
    if not s["wyjazd"] or pusty is None:
        return np.zeros(len(slots))
    a, z = _t(s["wyjazd"]["od"]), _t(s["wyjazd"]["do"])
    return np.array([min(0.0, pusty - x.load_kwh) if a <= x.start < z else 0.0 for x in slots])


def dni_bez_wody(s: dict) -> frozenset:
    """Dni, w których wieczorem nikogo nie ma: ciepła woda nie musi być gotowa."""
    if not s["wyjazd"]:
        return frozenset()
    a, z = _t(s["wyjazd"]["od"]), _t(s["wyjazd"]["do"])
    n = (z.date() - a.date()).days
    return frozenset(d for d in (a.date() + timedelta(days=i) for i in range(n + 1))
                     if a <= datetime.combine(d, time(18)) and z >= datetime.combine(d, time(23, 30)))


# ---- bateria na godzinę --------------------------------------------------------------------------------------------
def pelna_na(s: dict, now: datetime) -> datetime | None:
    p, now = s["pelna"], now.replace(tzinfo=None)
    if not p:
        return None
    if not p.get("codziennie"):
        return _t(p.get("raz"))
    t = datetime.combine(now.date(), _hm(p["o"]))
    return t if t > now else t + timedelta(days=1)


def zyczenia(s: dict, slots: list, cap: float) -> tuple:
    """Życzenia dla planu. Kara za brakującą kWh to trzykrotność najdroższego prądu: plan naładuje nawet drogo, bo o to prosi użytkownik."""
    if not s["pelna"] or not slots:
        return ()
    kara = 3 * max(max(x.import_p for x in slots), 10.0)
    t0, out = pelna_na(s, slots[0].start), []
    for d in range(3 if s["pelna"].get("codziennie") else 1):
        t = _half(t0) + timedelta(days=d)
        if slots[0].start < t <= slots[-1].start:
            out.append(Requirement(t, t, cap * s["pelna"]["proc"] / 100, kara))
    return tuple(out)


def poza_oknem(wymogi: tuple, okno: tuple) -> bool:
    """Czy życzenie wymaga ładowania poza tanim oknem? Tuż po jego końcu bateria jest jeszcze naładowana."""
    from .adapter import in_window
    k = lambda t: (t - HALF).time()                             # noqa: E731
    return any(r.od < r.do or not in_window(k(r.od), *okno) for r in wymogi)


# ---- zmywarka, pralka, suszarka --------------------------------------------------------------------------------------
def profil(s: dict, rodzaj: str, zmierzone=None) -> tuple[list[float], str]:
    """kWh w kolejnych półgodzinach pracy i skąd to wiemy. Pomiar obwodu wygrywa z liczbą wpisaną, a wpisana z domyślną.
    zmierzone(rodzaj) → {"profil": [...], "pewny": bool} albo None (obwody domu)."""
    try:
        m = zmierzone(rodzaj) if zmierzone else None
    except Exception:  # noqa: BLE001 – bez pomiaru liczymy z ustawień
        m = None
    if m and m.get("pewny") and sum(m.get("profil") or []) > 0.05:
        return [max(0.0, float(v)) for v in m["profil"]][:12], "pomiar"
    u = s["sprzety"].get(rodzaj) or {}
    kwh, h = float(u.get("kwh") or SPRZETY[rodzaj][0]), float(u.get("h") or SPRZETY[rodzaj][1])
    n = max(1, round(h * 2))
    return [kwh / n] * n, "wpisane" if u.get("kwh") else "domyslne"


def przesun(zuzycie: list[float], starts: list, od: datetime, prof: list[float]) -> np.ndarray:
    """O ile zmienić prognozę, gdy sprzęt ruszy o `od`: jego prąd dochodzi w tych godzinach, a ubywa z reszty tego samego dnia."""
    out = np.zeros(len(starts))
    praca = {od + i * HALF: v for i, v in enumerate(prof)}
    for i, t in enumerate(starts):
        out[i] = praca.get(t, 0.0)
    reszta = [i for i, t in enumerate(starts) if t.date() == od.date() and t not in praca]
    if reszta and out.sum() > 0:
        dno = min(zuzycie[i] for i in reszta)
        wolne = np.array([max(0.0, min(zuzycie[i] - dno, zuzycie[i] * NIE_WIECEJ)) for i in reszta])
        if wolne.sum() > 0:
            out[reszta] -= wolne * min(1.0, out.sum() / wolne.sum())
    return out


def dolicz_zlecenia(s: dict, slots: list, zmierzone=None) -> np.ndarray:
    out, starts = np.zeros(len(slots)), [x.start for x in slots]
    for z in s["zlecenia"]:
        out += przesun([x.load_kwh + d for x, d in zip(slots, out)], starts, _t(z["start"]), profil(s, z["rodzaj"], zmierzone)[0])
    return out


def godziny(slots: list, koszt, prof: list[float], noc: bool, stany: list[str]) -> list[tuple[datetime, float]]:
    """Każda możliwa godzina startu w ciągu doby i ile wtedy kosztuje przebieg. koszt(dodatek na półgodziny) → pensy całego planu.
    Bez opóźnionego startu tylko 7:00–22:00 (ktoś musi nacisnąć przycisk); nigdy w czasie sprzedaży z baterii."""
    baza, out = koszt(np.zeros(len(slots))), []
    for i in range(min(48, len(slots) - len(prof) + 1)):
        if (not noc and i and not 7 <= slots[i].start.hour < 22) or "export" in stany[i:i + len(prof)]:
            continue
        dod = np.zeros(len(slots))
        dod[i:i + len(prof)] = prof
        out.append((slots[i].start, koszt(dod) - baza))
    return out


def najlepsza(kand: list[tuple[datetime, float]]) -> tuple[datetime, float] | None:
    """Najtańsza godzina; z prawie równych (do 1 p) najwcześniejsza."""
    if not kand:
        return None
    dno = min(p for _, p in kand)
    return next((t, p) for t, p in kand if p <= dno + 1.0)


def podpowiedzi(s: dict, slots: list, koszt, stany: list[str], now: datetime, zmierzone=None) -> tuple[list[dict], dict]:
    """→ (wiersze dla ekranu, nowy stan). Zaplanowana godzina stoi, chyba że nowa jest wyraźnie tańsza i zostało jeszcze dość czasu."""
    now, out, zl = now.replace(tzinfo=None), [], {z["rodzaj"]: dict(z) for z in s["zlecenia"]}
    for r in SPRZETY:
        prof, skad = profil(s, r, zmierzone)
        noc = bool((s["sprzety"].get(r) or {}).get("noc"))
        kand = godziny(slots, koszt, prof, noc, stany)
        best = najlepsza(kand)
        if best is None:
            continue
        cena = dict(kand)
        w = {"rodzaj": r, "kwh": round(sum(prof), 2), "h": len(prof) / 2, "skad": skad, "noc": noc, "start": _z(best[0]), "koszt_p": round(best[1], 1),
             "teraz_p": round(cena[slots[0].start], 1) if slots[0].start in cena else None,
             "godziny": [[_z(t), round(p, 1)] for t, p in kand]}
        z = zl.get(r)
        if z:
            t = _t(z["start"])
            if t - now > timedelta(hours=ZMIANA_H) and t in cena and cena[t] - best[1] >= ZMIANA_P:
                z.update(start=_z(best[0]), bylo=_z(t))
                t = best[0]
            w.update(plan=_z(t), plan_p=round(cena[t], 1) if t in cena else None, trwa=t <= now, bylo=z.get("bylo"))
        out.append(w)
    return out, {**s, "zlecenia": list(zl.values())}


def powiadom(snap: dict | None, now: datetime) -> list[dict]:
    """Zaplanowane sprzęty, które trzeba teraz włączyć ręcznie (mają pół godziny na to, żeby ktoś zobaczył wiadomość)."""
    now, out = now.replace(tzinfo=None), []
    for w in ((snap or {}).get("zamiary") or {}).get("sprzety") or []:
        t = _t(w.get("plan"))
        if t and not w["noc"] and t <= now < t + HALF:
            out.append(w)
    return out


