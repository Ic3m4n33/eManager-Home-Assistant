"""Prognoza cen półgodzinnych do czasu, aż dostawca ogłosi prawdziwe (Agile zwykle około 16:00). Własne obliczenia, bez nowego źródła danych.

Skąd: z cen tej samej taryfy, które eManager zapisał wcześniej (ceny.json). Dla każdej półgodziny bierzemy średnią z tej samej pory w minionych
tygodniach (nowsze dni ważą więcej, dni robocze i wolne osobno) i przesuwamy ją o to, o ile ostatnie dwa dni były droższe albo tańsze niż zwykle.
Uczciwość: co dzień sprawdzamy na minionych dniach, o ile taka prognoza by się pomyliła. Gdy nie jest lepsza od zwykłej średniej, nie używamy jej.
Prawdziwa cena zawsze wygrywa, a prognozowane godziny są na ekranie oznaczone. Domyślnie wyłączone (przełącznik przy taryfie).
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta

import numpy as np

DNI_MIN = 14                  # tyle pełnych dni cen potrzebujemy
DNI_TEST = 21
PAMIEC_DNI = 14.0             # waga dnia maleje e-krotnie co tyle dni
INNY_DZIEN = 0.35             # waga dnia wolnego przy prognozie roboczego (i odwrotnie)
POZIOM = 0.5                  # jaką część odchylenia ostatnich dni przenosimy na jutro
HORYZONT = 144                # do trzech dób naprzód
LEPSZA = 0.95                 # musi się mylić co najmniej o 5% mniej niż średnia
HALF = timedelta(minutes=30)
FMT = "%Y-%m-%dT%H:%M"


def dni(ceny: dict, co: int = 0) -> dict[date, np.ndarray]:
    """Tylko dni z kompletem 48 cen (co: 0 = zakup, 1 = sprzedaż)."""
    out: dict[date, np.ndarray] = {}
    for k, v in ceny.items():
        try:
            t = datetime.fromisoformat(k[:16])
            x = float(v[co])
        except (TypeError, ValueError, IndexError):
            continue
        out.setdefault(t.date(), np.full(48, np.nan))[t.hour * 2 + t.minute // 30] = x
    return {d: x for d, x in sorted(out.items()) if not np.isnan(x).any()}


def na_dzien(D: dict[date, np.ndarray], cel: date, wolny) -> np.ndarray | None:
    """Prognoza 48 cen na dzień „cel” z wcześniejszych dni."""
    ks = [d for d in D if d < cel]
    if len(ks) < DNI_MIN // 2:
        return None
    w = np.array([np.exp(-(cel - d).days / PAMIEC_DNI) * (1.0 if wolny(d) == wolny(cel) else INNY_DZIEN) for d in ks])
    X = np.stack([D[d] for d in ks])
    ksztalt = (X * w[:, None]).sum(0) / w.sum()
    ost = X[-2:].mean(1) - np.array([float((X.mean(1) * w).sum() / w.sum())] * len(X[-2:]))
    return ksztalt + POZIOM * float(ost.mean())


def sprawdz(D: dict[date, np.ndarray], wolny) -> dict | None:
    """Jak ta metoda wypadłaby w minionych dniach (znając ceny tylko do przedwczoraj): średni błąd w pensach i błąd zwykłej średniej."""
    ks, a, b = list(D), [], []
    for d in ks[-DNI_TEST:]:
        znane = {k: v for k, v in D.items() if k <= d - timedelta(days=2)}
        p = na_dzien(znane, d, wolny)
        if p is None:
            continue
        a.append(np.abs(p - D[d]).mean())
        b.append(np.abs(znane[max(znane)].mean() - D[d]).mean())
    return {"blad_p": round(float(np.mean(a)), 1), "srednia_p": round(float(np.mean(b)), 1), "dni": len(a)} if len(a) >= 5 else None


def uzupelnij(tar, ceny: dict, now: datetime, wolny):
    """→ (taryfa z prognozą w brakujących półgodzinach, opis). Taryfa bez cen półgodzinnych zostaje bez zmian."""
    if not tar.is_half_hourly:
        return tar, {"stan": "bez_polgodzin"}
    razem = {**ceny, **{k: [v, dict(tar.half_hourly_export).get(k)] for k, v in tar.half_hourly}}
    D = dni(razem)
    if len(D) < DNI_MIN:
        return tar, {"stan": "za_malo", "dni": len(D), "potrzeba": DNI_MIN}
    t = sprawdz(D, wolny)
    if not t or t["blad_p"] > LEPSZA * t["srednia_p"]:
        return tar, {"stan": "slaba", **(t or {})}
    E = dni(razem, 1) if tar.half_hourly_export else {}
    imp, eks, memo = dict(tar.half_hourly), dict(tar.half_hourly_export), {}
    s, od, do = now.replace(minute=now.minute // 30 * 30, second=0, microsecond=0, tzinfo=None), None, None
    for i in range(HORYZONT):
        x = s + i * HALF
        k, h = x.strftime(FMT), x.hour * 2 + x.minute // 30
        if k in imp:
            continue
        d = x.date()
        if d not in memo:
            memo[d] = (na_dzien(D, d, wolny), na_dzien(E, d, wolny) if len(E) >= DNI_MIN else None)
        p, e = memo[d]
        imp[k] = round(float(p[h]), 2)
        if e is not None and k not in eks:
            eks[k] = round(float(e[h]), 2)
        od, do = od or k, (x + HALF).strftime(FMT)
    if od is None:
        return tar, {"stan": "znane", **t}
    return replace(tar, half_hourly=tuple(sorted(imp.items())), half_hourly_export=tuple(sorted(eks.items()))), {"stan": "prognoza", "od": od, "do": do, **t}
