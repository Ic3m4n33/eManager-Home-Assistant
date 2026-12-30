"""Pompa ciepła w planie domu: kiedy opłaca się jej brać mniej prądu, a kiedy zrobić zapas ciepła.

Przyciszenie pompy prawie niczego nie oszczędza samo z siebie: ciepło trzeba potem nadrobić. Zysk bierze się tylko z tego, że
kWh ma w różnych godzinach różną cenę. Dlatego dla każdej półgodziny liczymy, ile NAPRAWDĘ kosztuje dodatkowa kWh w tym domu:
  • dom kupuje z sieci – cenę zakupu,
  • dom oddaje do sieci – tyle, ile sieć by za nią zapłaciła,
  • prąd idzie z baterii (albo słońce ją ładuje) – tyle, ile będzie kosztować uzupełnienie tej kWh: przy najbliższym zakupie
    albo oddawaniu w planie.
Oszczędzanie: teraz drogo, a przez następne godziny taniej. Zapas ciepła: teraz tanio, a przez następne godziny drożej – z zapasem
na straty (cieplejszy dom i woda szybciej stygną, a pompa pracuje na wyższej temperaturze mniej wydajnie).
Gdy bateria i tak przetrwa do tanich godzin, każda kWh kosztuje tyle samo i pompy nie ruszamy.
Wybrane godziny wykonuje pompa_ster.step ze swoimi bezpiecznikami; to, co widać w Planie, jest tym, o co prosimy pompę.
"""
from __future__ import annotations

from datetime import datetime, timedelta

HALF = timedelta(minutes=30)
STALE = timedelta(hours=2)     # starszego planu pompa nie słucha
MIN_P = 5.0                    # tyle pensów na kWh musi dać przesunięcie, żeby w ogóle ruszać pompę
MAX_SLOTS = 6                  # najdłużej 3 h (jak w pompa_ster)
AFTER = 6                      # nadrabianie ciepła rozkłada się na następne 3 h
REST = 2                       # przerwa między zmianami: godzina
PER_DAY = 2                    # tyle zmian dziennie z planu; pozostałe z limitu pompy zostają na sprzedaż z baterii
LOSS_STORE = 1.25              # kWh zapasu ciepła oddaje domowi tyle mniej
BATT_EFF = 0.9
PUMP_KW = 2.5                  # tyle miejsca na bezpieczniku musi zostać na mocniej pracującą pompę


def wartosci(rows: list[dict]) -> list[float]:
    """Ile pensów kosztuje dodatkowa kWh w każdej półgodzinie planu."""
    out, dalej = [0.0] * len(rows), min((r["cena"] for r in rows), default=0.0) / BATT_EFF
    for i in range(len(rows) - 1, -1, -1):
        r = rows[i]
        if (r.get("eksport") or 0) > 0.02 or r.get("stan") == "export":
            v = dalej = r.get("cena_eks") or 0.0
        elif (r.get("import") or 0) > 0.02:
            v, dalej = r["cena"], r["cena"] / BATT_EFF if r.get("tanie") or r.get("stan") == "charge" else r["cena"]
        else:
            v = dalej
        out[i] = v
    return out


def policz(rows: list[dict], control: dict, jest: bool, now: datetime, fuse_a: float = 0) -> dict | None:
    """rows: t, cena, cena_eks, tanie, import, eksport, stan. None = nie ma pompy, którą umiemy ustawiać, albo nie jest w trybie Inteligentnym."""
    from .pompa_ster import normal
    glob = (control or {}).get("tryb")
    if not jest or glob not in ("proba", "sterowanie") or normal((control or {}).get("pompa"))["tryb"] != "inteligentny" or not rows:
        return None
    now, v = now.replace(tzinfo=None), wartosci(rows)
    t = [datetime.fromisoformat(r["t"]) for r in rows]
    miejsce = lambda r: not fuse_a or (r.get("import") or 0) * 2 + PUMP_KW <= fuse_a * 0.9 * 0.23           # noqa: E731
    kand = []
    for i in range(len(rows)):
        if t[i] + HALF <= now:
            continue
        for n in range(2, MAX_SLOTS + 1):
            po = v[i + n:i + n + AFTER]
            if len(po) < AFTER:
                break
            w, potem = v[i:i + n], sum(po) / len(po)
            if any(r.get("stan") == "export" for r in rows[max(0, i - REST):i + n + REST]):
                continue                                       # sprzedaż ma własny zamiar (pompa_ster.zamiar); zostaw jej przerwę
            if min(w) - potem >= MIN_P:
                kand.append((sum(x - potem for x in w), i, n, "oszczedzaj"))
            if all(miejsce(r) for r in rows[i:i + n]):
                zysk = [potem / LOSS_STORE - x for x in w]
                if min(zysk) >= MIN_P:
                    kand.append((sum(zysk), i, n, "magazynuj"))
    wziete, ile, out = set(), {}, []
    for zysk, i, n, z in sorted(kand, key=lambda k: (-round(k[0], 3), k[1])):
        d = t[i].date()
        if ile.get(d, 0) >= PER_DAY or wziete & set(range(i - REST, i + n + REST)):
            continue
        ile[d] = ile.get(d, 0) + 1
        wziete |= set(range(i, i + n))
        out.append({"od": t[i].strftime("%Y-%m-%dT%H:%M"), "do": (t[i + n - 1] + HALF).strftime("%Y-%m-%dT%H:%M"), "zamiar": z, "zysk_p_kwh": round(zysk / n, 1)})
    sp = [i for i, r in enumerate(rows) if r.get("stan") == "export"]
    oplaca = None
    if sp:                                                     # najbliższa sprzedaż: czy kWh oddana teraz jest warta więcej niż nadrobiona potem
        k = next((j for a, j in enumerate(sp) if a + 1 == len(sp) or sp[a + 1] != j + 1), sp[-1])
        po, blok = v[k + 1:k + 1 + AFTER], [v[j] for j in sp if j <= k]
        oplaca = not po or sum(blok) / len(blok) > sum(po) / len(po)
    return {"godziny": sorted(out, key=lambda b: b["od"]), "sprzedaz_oplaca": oplaca, "wykonuje": glob == "sterowanie"}


def teraz(snap: dict | None, now: datetime) -> dict | None:
    """Blok planu, który trwa w tej minucie, albo None (nic, albo plan nieaktualny)."""
    p, now = (snap or {}).get("pompa_plan"), now.replace(tzinfo=None)
    if not p or not snap.get("czas") or now - datetime.fromisoformat(snap["czas"]) > STALE:
        return None
    return next((b for b in p["godziny"] if datetime.fromisoformat(b["od"]) <= now < datetime.fromisoformat(b["do"])), None)
