"""Tryby pracy urządzeń: Komfort / Inteligentny / Ręczny – te same trzy nazwy dla auta i ciepłej wody (i pompy ciepła).

  • komfort       – wygoda najpierw: urządzenie dostaje swoje od razu, także drożej,
  • inteligentny  – eManager wybiera słońce i najtańsze godziny,
  • reczny        – eManager niczego w urządzeniu nie zmienia (to samo co wyłączone „Czym steruje eManager”).
Zasady wspólne dla obu automatycznych trybów: nigdy z baterii domu, nigdy w czasie sprzedaży z baterii, zawsze w granicy bezpiecznika.
"""
TRYBY = ("komfort", "inteligentny", "reczny")
MAJA = ("ev", "ciepla_woda")


def tryb(control: dict | None, co: str) -> str:
    c = control or {}
    if not (c.get("urzadzenia") or {}).get(co):
        return "reczny"
    t = (c.get("tryby") or {}).get(co)
    return t if t in TRYBY[:2] else "inteligentny"


def normal(x) -> dict:
    """Zapamiętany tryb automatyczny (ręczny = wyłączone w „urzadzenia”)."""
    x = x if isinstance(x, dict) else {}
    return {k: x.get(k) if x.get(k) in TRYBY[:2] else "inteligentny" for k in MAJA}
