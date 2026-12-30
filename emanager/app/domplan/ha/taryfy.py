"""Porównanie taryf na prawdziwych dniach domu i kalkulator na cały rok (dni.py to wspólny silnik).

Taryfy do porównania wpisuje użytkownik (nazwa, stawki, cena eksportu, opłata stała) – niczego nie pobieramy z internetu.
Obecna taryfa jest liczona tym samym sposobem co inne, więc różnica między nimi to różnica taryf, a nie dokładności pomiarów.
Dane: taryfy.json (lista, wynik, rok) i ceny.json (prawdziwe ceny półgodzinne obecnej taryfy, zapisywane co dzień).
"""
from __future__ import annotations

import statistics
import uuid
from dataclasses import replace
from datetime import date, datetime, time, timedelta

from ..inputs import Rate, Tariff, rate_from_row
from . import dni as DN
from .data import _num

ILE = 6                        # tyle taryf można porównać naraz
DNI_MAX, DNI_MIN = 28, 3       # ostatnie pełne dni, na których liczymy
POBYT = 14                     # od tylu dni wynik jest pewniejszy
HALF = timedelta(minutes=30)


class TariffError(ValueError):
    def __init__(self, pl: str, en: str):
        super().__init__(pl)
        self.msg = {"pl": pl, "en": en}


def _hm(x) -> time:
    h, m = (int(v) for v in str(x).split(":")[:2])
    return time(h, m)


def _w(x, lo, hi, pl, en) -> float:
    v = _num(x)
    if v is None or not lo <= v <= hi:
        raise TariffError(pl, en)
    return round(v, 3)


def sprawdz(b: dict) -> dict:
    """Taryfa z formularza → poprawny zapis albo TariffError z tekstem dla użytkownika."""
    nazwa = " ".join(str(b.get("nazwa") or "").split())[:40]
    if not nazwa:
        raise TariffError("Wpisz nazwę taryfy.", "Enter the tariff's name.")
    rows = []
    for r in b.get("stawki") or []:
        try:
            od, do = _hm(r["od"]), _hm(r["do"])
        except (KeyError, TypeError, ValueError):
            raise TariffError("Popraw godziny stawek.", "Check the rate times.") from None
        row = {"od": od.strftime("%H:%M"), "do": do.strftime("%H:%M"),
               "pensy": _w(r.get("pensy"), 0, 1000, f"Wpisz cenę dla {od:%H:%M}–{do:%H:%M}.", f"Enter the price for {od:%H:%M}–{do:%H:%M}.")}
        if r.get("eks") not in (None, ""):
            row["eks"] = _w(r["eks"], 0, 1000, "Popraw cenę eksportu w stawce.", "Check the rate's export price.")
        if r.get("dni") in ("work", "off"):
            row["dni"] = r["dni"]
        mon = sorted({int(m) for m in r.get("miesiace") or [] if str(m).isdigit() and 1 <= int(m) <= 12})
        if mon and len(mon) < 12:
            row["miesiace"] = mon
        rows.append(row)
    if not rows:
        raise TariffError("Dodaj co najmniej jedną stawkę.", "Add at least one rate.")
    rates = tuple(rate_from_row(r, _hm) for r in rows)
    for mo in range(1, 13):
        for off in (False, True):
            for h in range(48):
                t = datetime(2026, mo, 1, h // 2, 30 * (h % 2))
                if not any(r.applies(t, off) for r in rates):
                    raise TariffError(f"Brakuje ceny o {t:%H:%M}. Stawki muszą pokryć całą dobę, także w weekend.", f"No price at {t:%H:%M}. Rates must cover the whole day, weekends too.")
    return {"id": str(b.get("id") or uuid.uuid4().hex[:8])[:12], "nazwa": nazwa, "stawki": rows,
            "eksport": _w(b.get("eksport") or 0, 0, 1000, "Popraw cenę eksportu.", "Check the export price."),
            "stala": _w(b.get("stala") or 0, 0, 1000, "Popraw opłatę stałą.", "Check the standing charge.")}


def zbuduj(t: dict, dni: list[date], swieta: str | None) -> Tariff:
    """Zapisana taryfa → ceny dla planera. Różna cena eksportu w stawkach trafia do mapy półgodzin."""
    tar = Tariff(tuple(rate_from_row(r, _hm) for r in t["stawki"]), t["eksport"], holidays=swieta)
    if not any("eks" in r for r in t["stawki"]):
        return tar
    eks = Tariff(tuple(Rate(_hm(r["od"]), _hm(r["do"]), r.get("eks", t["eksport"]), r.get("dni", "all"), tuple(r.get("miesiace") or ())) for r in t["stawki"]), 0, holidays=swieta)
    keys = sorted({d + timedelta(days=k) for d in dni for k in (0, 1, 2)})
    m = tuple(((x := datetime.combine(d, time(0)) + i * HALF).strftime("%Y-%m-%dT%H:%M"), eks.import_at(x)) for d in keys for i in range(48))
    return replace(tar, half_hourly_export=m)


def obecna(cfg, ceny: dict, dni: list[date]) -> tuple[Tariff, list[date]]:
    """Taryfa z Urządzeń i dni, w których znamy jej prawdziwe ceny. Półgodzinna (np. Agile): z zapisanych cen, a dzień dalej – cena sprzed doby."""
    tar = cfg.tariff
    if not tar.is_half_hourly:
        return replace(tar, half_hourly=(), half_hourly_export=()), dni
    klucz = lambda d, i: (datetime.combine(d, time(0)) + i * HALF).strftime("%Y-%m-%dT%H:%M")      # noqa: E731
    znane = [d for d in dni if all(klucz(d, i) in ceny for i in range(48))]
    imp, eks = {}, {}
    for d in sorted({d + timedelta(days=k) for d in znane for k in (0, 1, 2)}):
        for i in range(48):
            v = next((ceny[k] for b in range(4) if (k := klucz(d - timedelta(days=b), i)) in ceny), None)
            if v is not None:
                imp[klucz(d, i)] = v[0]
                if v[1] is not None:
                    eks[klucz(d, i)] = v[1]
    return replace(tar, half_hourly=tuple(imp.items()), half_hourly_export=tuple(eks.items())), znane


def dni_domu(halves: dict, dzis: date, ile: int = DNI_MAX) -> list[DN.Dzien]:
    """Ostatnie pełne dni z pomiarów. Do 3 brakujących półgodzin w dniu uzupełnia sąsiednia; dzień z większą dziurą odpada."""
    def pelne(v):
        v = [None if x is None else max(0.0, float(x)) for x in v or [None] * 48]
        if len(v) != 48 or sum(x is None for x in v) > 3:
            return None
        for i, x in enumerate(v):
            if x is None:
                v[i] = next((v[j] for k in range(1, 48) for j in (i - k, i + k) if 0 <= j < 48 and v[j] is not None), 0.0)
        return v
    out = []
    for k in sorted(halves):
        try:
            d = date.fromisoformat(k)
        except ValueError:
            continue
        h = halves[k]
        dom, pv = pelne(h.get("dom") or h.get("zu")), pelne(h.get("pv"))
        if d < dzis and dom and pv:
            out.append(DN.Dzien(d, dom, pv, {co: [max(0.0, x or 0.0) for x in h[c]] for c, co in (("ev", "auto"), ("dhw", "woda")) if h.get(c)}))
    return out[-ile:]


def porownaj(cfg, lista: list[dict], halves: dict, ceny: dict, dzis: date, sprzedaz_proc: float | None = None, postep=lambda x: None, stop=lambda: False) -> dict | None:
    dni = dni_domu(halves, dzis)
    ob, znane = obecna(cfg, ceny, [d.data for d in dni])
    dni = [d for d in dni if d.data in set(znane)]
    if len(dni) < DNI_MIN:
        return {"za_malo": len(dni), "potrzeba": DNI_MIN, "polgodzinna": cfg.tariff.is_half_hourly}
    site, daty = DN.miejsce(cfg), [d.data for d in dni]
    dol = None if sprzedaz_proc is None else cfg.battery_kwh * sprzedaz_proc / 100
    rows, n = [], len(lista) + 1
    for i, (ident, nazwa, tar, stala) in enumerate([("obecna", None, ob, float(cfg.standing_pence or 0))] +
                                                    [(t["id"], t["nazwa"], zbuduj(t, daty, cfg.tariff.holidays), t["stala"]) for t in lista]):
        postep(round(100 * i / n))
        w = DN.odegraj(site, dni, tar, dol, stop=stop)
        if w is None:
            return None
        rows.append({"id": ident, "nazwa": nazwa, **DN.razem(w, stala), "dni": [round(x["dom"] + x.get("auto", 0) + x.get("woda", 0) - x["eksport"] + stala, 1) for x in w]})
    baza = rows[0]["razem"]
    # pewność: jak bardzo różnica z obecną taryfą zmienia się z dnia na dzień (dwa odchylenia średniej)
    for r in rows[1:]:
        d = [a - b for a, b in zip(rows[0]["dni"], r["dni"])]
        r["taniej_p"] = round(baza - r["razem"], 1)
        r["niepewnosc_p"] = round(2 * statistics.pstdev(d) / len(d) ** 0.5, 1) if len(d) > 1 else None
    return {"od": daty[0].isoformat(), "do": daty[-1].isoformat(), "ile": len(dni), "daty": [d.isoformat() for d in daty], "malo": len(dni) < POBYT,
            "auto": any(sum(d.luzne.get("auto", [])) > 0.5 for d in dni), "woda": any(sum(d.luzne.get("woda", [])) > 0.5 for d in dni), "taryfy": rows}


# ---- cały rok -----------------------------------------------------------------------------------------------------
SEZON = (1.16, 1.12, 1.05, 0.97, 0.92, 0.88, 0.87, 0.88, 0.93, 1.0, 1.07, 1.15)      # zużycie domu bez ogrzewania prądem, średnio 1
SLONCE = (0.36, 0.41, 0.46, 0.50, 0.52, 0.51, 0.51, 0.51, 0.48, 0.43, 0.38, 0.34)     # jaka część bezchmurnego nieba zwykle dociera
CIEPLO = (0.17, 0.15, 0.13, 0.09, 0.05, 0.02, 0.01, 0.01, 0.04, 0.08, 0.11, 0.14)     # ogrzewanie i woda w ciągu roku
POGODA = (0.45, 1.35, 0.8, 1.4)                     # cztery dni miesiąca: pochmurny, słoneczny, przeciętny, słoneczny
WAGI = (5 / 21, 5 / 21, 5 / 21, 2 / 7)              # środa, czwartek, piątek i sobota za cały tydzień
MIES_DNI = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
MIN_DNI_MIESIACA = 12


def _miesiace(days: dict, dzis: date) -> dict[int, dict]:
    m: dict[int, dict] = {}
    for k, v in days.items():
        if k < dzis.isoformat() and v.get("zu_kwh") is not None and v.get("pv_kwh") is not None:
            x = m.setdefault(int(k[5:7]), {"zu": [], "pv": []})
            x["zu"].append(v["zu_kwh"])
            x["pv"].append(v["pv_kwh"])
    return {k: {"zu": statistics.fmean(v["zu"]), "pv": statistics.fmean(v["pv"])} for k, v in m.items() if len(v["zu"]) >= MIN_DNI_MIESIACA}


def rok_domu(cfg, days: dict, halves: dict, niebo, dzis: date, zuzycie_rok: float | None = None) -> dict | None:
    """Dwanaście miesięcy tego domu po cztery dni. niebo(datetime) → kWh bezchmurnej półgodziny z jego paneli.
    Miesiące ze zmierzonymi dniami są prawdziwe, brakujące – z położenia domu i typowego roku, przeskalowane zmierzonymi."""
    wzor = dni_domu(halves, dzis, 62)
    if len(wzor) < DNI_MIN:
        return None
    sr = lambda f: [sum(f(d)[i] for d in wzor) / len(wzor) for i in range(48)]         # noqa: E731
    dom, luz = sr(lambda d: d.dom), {co: sr(lambda d, co=co: d.luzne.get(co) or [0.0] * 48) for co in ("auto", "woda")}
    dzien = sum(dom) or 1.0
    mies, bezchm = _miesiace(days, dzis), {}
    poza = sum(sum(v) for v in luz.values())                                          # zapisane dni obejmują auto i grzałkę, gdy czujnik je widzi
    razem_zu = statistics.fmean([sum(d.dom) for d in wzor])
    widzi = statistics.fmean([sum(x for x in (halves[d.data.isoformat()].get("zu") or []) if x) for d in wzor]) > razem_zu + 0.5 * poza if poza > 0.1 else False
    mz = {m: max(0.2 * v["zu"], v["zu"] - (poza if widzi else 0.0)) for m, v in mies.items()}
    baza = statistics.fmean([mz[m] / SEZON[m - 1] for m in mz]) if mz else razem_zu / statistics.fmean([SEZON[d.data.month - 1] for d in wzor])
    rok = dzis.year
    for m in range(1, 13):
        d0 = datetime(rok, m, 15)
        bezchm[m] = [max(0.0, niebo(d0 + i * HALF)) for i in range(48)]
    typ = {m: sum(bezchm[m]) * SLONCE[m - 1] for m in range(1, 13)}
    zm = [m for m in mies if typ[m] > 0.3]
    skala = min(1.8, max(0.4, sum(mies[m]["pv"] for m in zm) / sum(typ[m] for m in zm))) if zm else \
        min(1.8, max(0.4, sum(sum(d.pv) for d in wzor) / max(0.1, sum(typ[d.data.month] for d in wzor)))) if sum(typ.values()) > 1 else 0.0
    zu_m = {m: mz.get(m, baza * SEZON[m - 1]) for m in range(1, 13)}
    pv_m = {m: mies[m]["pv"] if m in mies else typ[m] * skala for m in range(1, 13)}
    suma = sum(zu_m[m] * MIES_DNI[m - 1] for m in zu_m)
    if zuzycie_rok:                                                                   # rachunek wie lepiej niż kilka tygodni pomiarów
        f = max(0.1, zuzycie_rok - 365 * poza) / suma
        zu_m = {m: v * f for m, v in zu_m.items()}
    sw = sum(w * p for w, p in zip(WAGI, POGODA))
    out = []
    for m in range(1, 13):
        d = date(rok, m, 9)
        d += timedelta(days=(2 - d.weekday()) % 7)                                       # środa w połowie miesiąca
        for k in range(4):
            cel, b = pv_m[m] * POGODA[k] / sw, sum(bezchm[m])
            out.append(DN.Dzien(d + timedelta(days=k), [x / dzien * zu_m[m] for x in dom], [x * cel / b if b > 0.05 else 0.0 for x in bezchm[m]],
                                {co: list(v) for co, v in luz.items() if sum(v) > 0.05}))
    return {"dni": out, "zmierzone": sorted(mies), "zu_rok": round(sum(zu_m[m] * MIES_DNI[m - 1] for m in zu_m)), "pv_rok": round(sum(pv_m[m] * MIES_DNI[m - 1] for m in pv_m)),
            "auto_rok": round(365 * sum(luz["auto"])), "woda_rok": round(365 * sum(luz["woda"]))}


def zmiana(b: dict) -> dict:
    """Co użytkownik chce sprawdzić. Puste pole = bez zmian."""
    def w(k, lo, hi, pl, en):
        return None if b.get(k) in (None, "") else _w(b[k], lo, hi, pl, en)
    return {"taryfa": str(b.get("taryfa") or "obecna")[:12],
            "bateria_kwh": w("bateria_kwh", 0, 200, "Bateria: od 0 do 200 kWh.", "Battery: 0 to 200 kWh."),
            "bateria_kw": w("bateria_kw", 0.5, 50, "Moc baterii: od 0,5 do 50 kW.", "Battery power: 0.5 to 50 kW."),
            "pv_kwp": w("pv_kwp", 0, 100, "Panele: od 0 do 100 kWp.", "Panels: 0 to 100 kWp."),
            "auto_kwh": w("auto_kwh", 0, 30000, "Auto: od 0 do 30 000 kWh rocznie.", "Car: 0 to 30,000 kWh a year."),
            "cieplo_kwh": w("cieplo_kwh", 0, 100000, "Ciepło: od 0 do 100 000 kWh rocznie.", "Heat: 0 to 100,000 kWh a year."),
            "scop": w("scop", 1, 7, "SCOP: od 1 do 7.", "SCOP: 1 to 7."),
            "stare_ogrzewanie": w("stare_ogrzewanie", 0, 100000, "Popraw koszt obecnego ogrzewania.", "Check the current heating cost."),
            "zuzycie_rok": w("zuzycie_rok", 100, 100000, "Zużycie: od 100 do 100 000 kWh rocznie.", "Usage: 100 to 100,000 kWh a year."),
            "cena": w("cena", 0, 1000000, "Popraw cenę inwestycji.", "Check the price of the investment.")}


def _wariant(cfg, baza: list[DN.Dzien], z: dict | None):
    site, dni = DN.miejsce(cfg), baza
    if z is None:
        return site, dni
    bat = site.battery
    if z["bateria_kwh"] is not None:
        kwh = z["bateria_kwh"]
        # bez podanej mocy: tyle co dziś, a mała bateria najwyżej pół swojej pojemności na godzinę
        moc = 1000 * z["bateria_kw"] if z["bateria_kw"] else min(bat.max_charge_w if bat.capacity_kwh > 0.1 else 5000.0, 500 * kwh) if kwh else bat.max_charge_w
        site = replace(site, battery=replace(bat, capacity_kwh=kwh, max_charge_w=moc, max_discharge_w=moc, taper=()),
                       grid_charge_w=moc if kwh else site.grid_charge_w, inverter_ac_w=max(site.inverter_ac_w or 0, moc) or None)
    elif z["bateria_kw"]:
        moc = 1000 * z["bateria_kw"]
        site = replace(site, battery=replace(bat, max_charge_w=moc, max_discharge_w=moc, taper=()), grid_charge_w=moc, inverter_ac_w=max(site.inverter_ac_w or 0, moc) or None)
    kwp, dni = float(getattr(cfg, "pv_kwp", 0) or 0), [replace(d, luzne=dict(d.luzne)) for d in dni]
    if z["pv_kwp"] is not None and kwp > 0:
        dni = [replace(d, pv=[x * z["pv_kwp"] / kwp for x in d.pv]) for d in dni]
    if z["auto_kwh"] is not None:
        for d in dni:
            stare = d.luzne.get("auto")
            wz = stare if stare and sum(stare) > 0.2 else [3.5 if 36 <= i < 48 else 0.0 for i in range(48)]
            d.luzne["auto"] = [x * z["auto_kwh"] / 365 / sum(wz) for x in wz]
    if z["cieplo_kwh"]:
        for d in dni:
            kwh = z["cieplo_kwh"] * CIEPLO[d.data.month - 1] / MIES_DNI[d.data.month - 1] / (z["scop"] or 3.0)
            d.dom = [x + kwh / 48 for x in d.dom]
    return site, dni


def policz_rok(cfg, lista: list[dict], baza: dict, z: dict, ceny: dict, sprzedaz_proc: float | None = None, postep=lambda x: None, stop=lambda: False) -> dict | None:
    """Rok tak jak dziś i rok po zmianie, w pensach. Taryfa półgodzinna: średnia zapisana cena każdej półgodziny doby."""
    daty = [d.data for d in baza["dni"]]
    ob = replace(cfg.tariff, half_hourly=(), half_hourly_export=())
    if cfg.tariff.is_half_hourly:
        wg: dict[str, list] = {}
        for k, v in ceny.items():
            wg.setdefault(k[11:], []).append(v)
        if len(wg) < 48:
            raise TariffError("Za mało zapisanych cen obecnej taryfy. Spróbuj jutro.", "Not enough saved prices of the current tariff. Try tomorrow.")
        eks = lambda v: [x[1] for x in v if x[1] is not None]                          # noqa: E731
        ob = Tariff(tuple(Rate(_hm(k), (datetime.combine(date(2026, 1, 1), _hm(k)) + HALF).time(), statistics.fmean([x[0] for x in v])) for k, v in sorted(wg.items())), cfg.tariff.export_pence,
                    half_hourly_export=tuple(((x := datetime.combine(d + timedelta(days=j), time(0)) + i * HALF).strftime("%Y-%m-%dT%H:%M"), statistics.fmean(e))
                                             for d in daty for j in (0, 1, 2) for i in range(48) if (e := eks(wg[f"{i // 2:02d}:{30 * (i % 2):02d}"]))))
    t = next((x for x in lista if x["id"] == z["taryfa"]), None)
    nowa, stala_n = (zbuduj(t, daty, cfg.tariff.holidays), t["stala"]) if t else (ob, float(cfg.standing_pence or 0))
    out = {}
    for i, (co, zz, tar, stala) in enumerate((("dzis", None, ob, float(cfg.standing_pence or 0)), ("po", z, nowa, stala_n))):
        postep(50 * i)
        site, dni = _wariant(cfg, baza["dni"], zz)
        dol = None if sprzedaz_proc is None else site.battery.capacity_kwh * sprzedaz_proc / 100
        w = DN.odegraj(site, dni, tar, dol, stop=stop)
        if w is None:
            return None
        mies = [round(MIES_DNI[m] * (sum(WAGI[k] * (w[4 * m + k]["dom"] + w[4 * m + k].get("auto", 0) + w[4 * m + k].get("woda", 0) - w[4 * m + k]["eksport"]) for k in range(4)) + stala)) for m in range(12)]
        kwh = lambda k: round(sum(MIES_DNI[m] * WAGI[j] * w[4 * m + j].get(k, 0) for m in range(12) for j in range(4)))      # noqa: E731, B023
        out[co] = {"rok_p": sum(mies), "miesiace": mies, "import_kwh": kwh("import_kwh"), "eksport_kwh": kwh("eksport_kwh")}
    stare = 100 * (z["stare_ogrzewanie"] or 0) if z["cieplo_kwh"] else 0
    zysk = out["dzis"]["rok_p"] + stare - out["po"]["rok_p"]
    return {**out, "stare_p": stare, "taniej_p": round(zysk), "zwrot_lat": round(100 * z["cena"] / zysk, 1) if z["cena"] and zysk > 100 else None, "zmiana": z,
            **{k: baza[k] for k in ("zmierzone", "zu_rok", "pv_rok", "auto_rok", "woda_rok")}}
