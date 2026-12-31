"""Pamięć ustawień falownika: czy się zużywa, co wolno zapisywać i ile to daje.

Część falowników trzyma ustawienia w pamięci, która wytrzymuje ograniczoną liczbę zapisów (EEPROM, flash). Tylko przy nich
użytkownik wybiera, co jest ważniejsze:
  • „chron”  – okno ładowania stoi w taniej porze taryfy, zapisów prawie nie ma,
  • „wiecej” – ładowanie we wszystkich tanich porach doby: taniej, ale kilka–kilkanaście zapisów dziennie, najwyżej tyle, ile
    wynosi dzienny limit. Po jego wyczerpaniu eManager oddaje falownikowi zwykłe okno i do północy działa jak przy „chron”.
Falowniki, których pamięć wytrzymuje bardzo dużo zapisów, nie mają tego wyboru: nic ich nie wstrzymuje.
Falownik nieznany = ograniczony, i ekran mówi to wprost. Domyślnie działa „wiecej” z największym limitem.

Wybór ma znaczenie tylko przy taryfie z kilkoma tanimi porami. Przy jednej taniej porze zmierzyliśmy na danych prawdziwego domu,
że częstsze zapisy niczego nie dają, więc nic się wtedy nie zmienia.
Życzenia użytkownika (bateria pełna na godzinę) i zapas na burzę są ważniejsze niż oszczędzanie pamięci.
Skąd te dane: dokumenty producentów, dokumentacja integracji, relacje użytkowników (grudzień 2026).
"""
from __future__ import annotations

from datetime import datetime

WYBORY = ("chron", "wiecej")
LIMITY = (8, 12, 20)
DOMYSLNY = "wiecej"           # Paweł, 31.12.2026: oszczędność prądu ważniejsza niż oszczędzanie pamięci falownika
LIMIT = 20
RAZ = 4                       # przestawienie okna to najwyżej tyle wartości
KARA_CHRON_P = 30.0           # falowniki z własnym sterownikiem: ładowanie poza tanią porą tylko, gdy da wyraźnie więcej

# marka → (rodzaj pamięci, skąd to wiemy, najmniejszy i największy podawany limit zapisów)
_SOLIS = ("mala", "zgloszone", 10_000, 100_000)
WIEDZA = {
    "solis_modbus": _SOLIS, "solis_solax_modbus": _SOLIS, "solis_esphome": _SOLIS, "solis_cloud": _SOLIS,
    "solax_modbus": ("mala", "producent", 100_000, 1_000_000),
    "solaredge_modbus": ("mala", "zgloszone", None, None),
    "givenergy_givtcp": ("duza", "zgloszone", 1_000_000, None),
    "deye_solarman": ("duza", "zgloszone", 1_000_000, None), "sunsynk_kellerza": ("duza", "zgloszone", 1_000_000, None),
}
NIEZNANA = ("nieznana", "nieznane", None, None)


def rodzaj(brand: str | None) -> tuple:
    return WIEDZA.get(brand or "", NIEZNANA)


def ograniczona(brand: str | None) -> bool:
    return rodzaj(brand)[0] != "duza"


def normal(x) -> dict:
    x = x if isinstance(x, dict) else {}
    return {"wybor": x.get("wybor") if x.get("wybor") in WYBORY else DOMYSLNY, "limit": x.get("limit") if x.get("limit") in LIMITY else LIMIT}


def wiecej(cfg, control: dict | None, uzyte: int | None = None) -> bool:
    """Czy wolno TERAZ przestawiać falownik za planem kilka razy na dobę?
    uzyte: ile wartości zapisano dziś; None = liczy się sam wybór, bez limitu."""
    if not ograniczona(getattr(cfg, "inverter_brand", None)) or cfg.cheap_window[0] == cfg.cheap_window[1]:
        return True                                    # bez taniej pory w ustawieniach „zwykłego okna” nie ma: chronienie zatrzymałoby ładowanie
    p = normal((control or {}).get("pamiec"))
    return p["wybor"] == "wiecej" and (uzyte is None or miesci(uzyte, p["limit"]))


def czesto(cfg, control: dict | None) -> bool:
    """Czy zapisów nie trzeba oszczędzać: trwała pamięć albo największy dzienny limit (tak jest domyślnie)."""
    p = normal((control or {}).get("pamiec"))
    return not ograniczona(getattr(cfg, "inverter_brand", None)) or p["wybor"] == "wiecej" and p["limit"] == max(LIMITY)


def miesci(uzyte: int, limit: int) -> bool:
    """Czy w limicie zmieści się jeszcze jedno przestawienie okna i powrót do zwykłego?"""
    return uzyte + 2 * RAZ <= limit


def zapisane(store, now: datetime) -> int:
    from .apply import writes_today
    return writes_today(store, now.strftime("%Y-%m-%d"))


def lata(zapisow_dziennie: float, limit: int | None) -> float | None:
    return round(limit / zapisow_dziennie / 365, 1) if limit and zapisow_dziennie and zapisow_dziennie > 0 else None


def widok(cfg, control: dict | None, uzyte: int, dotyczy: bool, pomiar: dict | None) -> dict | None:
    """Dane dla karty falownika. dotyczy: taryfa ma kilka tanich pór; pomiar: replay.pamiec (zysk na danych tego domu)."""
    from .drivers import can_write
    brand = getattr(cfg, "inverter_brand", None)
    if not can_write(brand):
        return None
    r, skad, lo, hi = rodzaj(brand)
    p = normal((control or {}).get("pamiec"))
    okna = bool(dotyczy and cfg.cheap_window[0] != cfg.cheap_window[1])
    out = {"rodzaj": r, "skad": skad, "limit_od": lo, "limit_do": hi, **p, "limity": list(LIMITY), "wybierz": bool(okna and r != "duza"),
           "wyczerpany": bool(okna and r != "duza" and p["wybor"] == "wiecej" and not miesci(uzyte, p["limit"])), "pomiar": None,
           "limit_lata_od": lata(p["limit"], lo), "limit_lata_do": lata(p["limit"], hi)}      # gdyby cały limit schodził codziennie
    if out["wybierz"] and pomiar and pomiar.get("dni"):
        out["pomiar"] = {**pomiar, "lata_od": lata(pomiar["zapisy"], lo), "lata_do": lata(pomiar["zapisy"], hi)}
    return out
