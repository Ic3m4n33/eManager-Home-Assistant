"""Bilans energii TERAZ: skąd pochodzi każdy wat i dokąd płynie. Jedno źródło prawdy dla wszystkich decyzji co minutę.

Eddi, auto i sprzedaż patrzyły dotąd każde na swoją liczbę (zwykle na licznik sieci), więc prąd z baterii bywał brany
za słońce. Tutaj każdy odbiornik ma rozpisane, ile bierze ze słońca, z baterii i z sieci.

Prądu w przewodach nie da się podpisać, więc obowiązuje jedna, stała umowa:
  • słońce: dom → pompa ciepła → bateria → woda → auto → sieć (oddawanie),
  • bateria: dom → pompa ciepła → woda → auto → sieć,
  • sieć: to, czego nadal brakuje.
Dom jest pierwszy, bo działa niezależnie od eManagera: „ze słońca” dla auta i wody znaczy naprawdę ponad potrzeby domu.
Czysta funkcja: bez zapisów, bez pamięci, bez Home Assistant.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .data import _num

SINKS = ("dom", "pompa", "bateria", "woda", "auto", "eksport")
KIND = {"ev": "auto", "ciepla_woda": "woda", "pompa_ciepla": "pompa"}


@dataclass(frozen=True)
class Bilans:
    pewny: bool                                   # sieć, bateria i dom z prawdziwych czujników (nie szacunek)
    pv: float = 0.0
    siec: float = 0.0                             # + pobór, − oddawanie
    bateria: float = 0.0                          # + ładowanie, − rozładowanie
    moc: dict = field(default_factory=dict)       # odbiornik → W
    skad: dict = field(default_factory=dict)      # odbiornik → {"slonce", "bateria", "siec"} W
    straty: float = 0.0                           # wpłynęło, a żaden odbiornik tego nie pokazuje

    def z(self, odbiornik: str, zrodlo: str) -> float:
        return self.skad.get(odbiornik, {}).get(zrodlo, 0.0)

    def nadwyzka(self, sterowane=("woda", "auto")) -> float:
        """Słońce, które można rozdzielić: to, co idzie do sieci, i to, co już biorą sterowane odbiorniki."""
        return sum(self.z(s, "slonce") for s in ("eksport", *sterowane))

    def widok(self) -> dict:
        return {"pewny": self.pewny, "pv": round(self.pv), "straty": round(self.straty),
                "odbiorniki": {k: {"w": round(self.moc[k]), **{z: round(w) for z, w in self.skad[k].items() if w >= 1}}
                               for k in SINKS if self.moc.get(k, 0) >= 1}}


def licz(flow: dict | None) -> Bilans:
    """Bilans z bieżącego przepływu (flow.compute)."""
    f = flow or {}
    pv, dom, siec, bat = (_num(f.get(k)) for k in ("pv", "dom", "siec", "bateria"))
    ok = None not in (pv, dom, siec, bat) and f.get("siec_znana", True) and f.get("bateria_znana", True) \
        and f.get("dom_znany", True) and not f.get("przyblizone")
    pv, dom, siec, bat = (x or 0.0 for x in (pv, dom, siec, bat))
    dev = {"auto": 0.0, "woda": 0.0, "pompa": 0.0}
    for x in f.get("urzadzenia") or []:
        if (k := KIND.get(x.get("kategoria"))):
            dev[k] += max(0.0, _num(x.get("w")) or 0.0)
    known = sum(dev.values())
    # czujnik zużycia zwykle obejmuje urządzenia; gdy pokazuje mniej niż one same, są podłączone przed nim
    house = dom - known if dom >= known else dom
    need = {"dom": house, "pompa": dev["pompa"], "bateria": max(0.0, bat), "woda": dev["woda"], "auto": dev["auto"], "eksport": max(0.0, -siec)}
    left, skad = dict(need), {k: {"slonce": 0.0, "bateria": 0.0, "siec": 0.0} for k in SINKS}
    rest = 0.0
    for src, w, skip in (("slonce", max(0.0, pv), ()), ("bateria", max(0.0, -bat), ("bateria",)), ("siec", max(0.0, siec), ("eksport",))):
        for k in SINKS:
            if k in skip:
                continue
            take = min(w, left[k])
            skad[k][src] += take
            left[k] -= take
            w -= take
        rest += w
    return Bilans(bool(ok), pv, siec, bat, need, skad, rest)
