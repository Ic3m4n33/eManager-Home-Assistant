"""Pamięć ustawień falownika: czy się zużywa, co wolno zapisywać i ile to daje.

Falowniki trzymają ustawienia w pamięci, która wytrzymuje ograniczoną liczbę zapisów (EEPROM, flash). Użytkownik wybiera
(Paweł, 31.12.2026):
  • „automat” – najtańsze ustawienie bez względu na liczbę zapisów (domyślnie). Zamiast limitu pilnuje go zabezpieczenie przed
    pętlami (apply.petla): na dobę wracają zwykłe tanie godziny i idzie powiadomienie,
  • „chron”   – użytkownik wybiera, ile zapisów dziennie wolno zrobić; po wyczerpaniu eManager oddaje falownikowi zwykłe okno
    i do północy go nie rusza. 0 = jak najmniej: okno cały czas stoi w głównej taniej porze.
Wybór jest przy każdej marce, także z pamięcią na bardzo dużo zapisów: podawane limity są niepewne, a czasem sprzeczne.
Falownik nieznany = ograniczony, i ekran mówi to wprost.

Wybór ma znaczenie tylko przy taryfie z kilkoma tanimi porami. Przy jednej taniej porze zmierzyliśmy na danych prawdziwego domu,
że częstsze zapisy niczego nie dają, więc nic się wtedy nie zmienia.
Życzenia użytkownika (bateria pełna na godzinę) i zapas na burzę są ważniejsze niż oszczędzanie pamięci.
Skąd te dane: dokumenty producentów, dokumentacja integracji, relacje użytkowników (grudzień 2026).
"""
from __future__ import annotations

from datetime import datetime

WYBORY = ("automat", "chron")
LIMITY = (0, 8, 12, 20)       # zapisy na dobę przy ochronie; 0 = okno stoi w taniej porze
LIMIT = 8
RAZ = 4                       # przestawienie okna to najwyżej tyle wartości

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


def normal(x) -> dict:
    x = x if isinstance(x, dict) else {}
    return {"wybor": x.get("wybor") if x.get("wybor") in WYBORY else WYBORY[0], "limit": x.get("limit") if type(x.get("limit")) is int and x["limit"] in LIMITY else LIMIT}


def pauza(control: dict | None, now: datetime | None) -> dict | None:
    """Trwająca przerwa po wykrytej pętli (apply.petla) albo None."""
    p = (control or {}).get("pauza_petli")
    if not isinstance(p, dict) or now is None:
        return None
    t = now.strftime("%Y-%m-%dT%H:%M")
    return p if str(p.get("od", "~")) <= t < str(p.get("do", "")) else None


def wiecej(cfg, control: dict | None, uzyte: int | None = None, now: datetime | None = None) -> bool:
    """Czy wolno TERAZ przestawiać falownik za planem kilka razy na dobę?
    uzyte: ile wartości zapisano dziś; None = liczy się sam wybór, bez limitu. now: uwzględnij przerwę po pętli."""
    if pauza(control, now):
        return False
    if cfg.cheap_window[0] == cfg.cheap_window[1]:
        return True                                    # bez taniej pory w ustawieniach „zwykłego okna” nie ma: chronienie zatrzymałoby ładowanie
    p = normal((control or {}).get("pamiec"))
    return p["wybor"] == "automat" or p["limit"] > 0 and (uzyte is None or miesci(uzyte, p["limit"]))


def czesto(control: dict | None) -> bool:
    """Czy zapisów nie trzeba oszczędzać („automat”)?"""
    return normal((control or {}).get("pamiec"))["wybor"] == "automat"


def dodatkowe(control: dict | None, uzyte: int) -> bool:
    """Czy wolno użyć dodatkowych tanich godzin od dostawcy? Są rzadkie, więc także przy „jak najmniej” (do zwykłego limitu)."""
    return czesto(control) or miesci(uzyte, normal((control or {}).get("pamiec"))["limit"] or LIMIT)


def prog(control: dict | None, kilka: bool, zwykly: int) -> int | None:
    """Od ilu zapisów dziennie ostrzegać? Przy kilku tanich porach liczy się wybór użytkownika: „automat” nie ostrzega
    (pilnuje go zabezpieczenie przed pętlą), a przy ochronie nie ostrzegamy przed liczbą, na którą się zgodził."""
    p = normal((control or {}).get("pamiec"))
    return zwykly if not kilka else None if p["wybor"] == "automat" else max(zwykly, p["limit"])


def miesci(uzyte: int, limit: int) -> bool:
    """Czy w limicie zmieści się jeszcze jedno przestawienie okna i powrót do zwykłego?"""
    return uzyte + 2 * RAZ <= limit


def zapisane(store, now: datetime) -> int:
    from .apply import writes_today
    return writes_today(store, now.strftime("%Y-%m-%d"))


def lata(zapisow_dziennie: float, limit: int | None) -> float | None:
    return round(limit / zapisow_dziennie / 365, 1) if limit and zapisow_dziennie and zapisow_dziennie > 0 else None


def widok(cfg, control: dict | None, uzyte: int, dotyczy: bool, pomiar: dict | None, now: datetime | None = None) -> dict | None:
    """Dane dla karty falownika. dotyczy: taryfa ma kilka tanich pór; pomiar: replay.pamiec (zysk na danych tego domu)."""
    from .drivers import can_write, controller
    brand = getattr(cfg, "inverter_brand", None)
    if not can_write(brand):
        return None
    r, skad, lo, hi = rodzaj(brand)
    p = normal((control or {}).get("pamiec"))
    okna = bool(dotyczy and cfg.cheap_window[0] != cfg.cheap_window[1])
    out = {"rodzaj": r, "skad": skad, "limit_od": lo, "limit_do": hi, **p, "limity": list(LIMITY), "wybierz": okna,
           "wyczerpany": bool(okna and p["wybor"] == "chron" and p["limit"] and not miesci(uzyte, p["limit"])), "pomiar": None,
           "limit_lata_od": lata(p["limit"], lo), "limit_lata_do": lata(p["limit"], hi)}      # gdyby cały limit schodził codziennie
    out["wlasny"] = controller(brand) is not None      # własny sterownik: start i koniec ładowania muszą być na czas, więc limit nie jest co do sztuki
    out["sprzeczne"] = brand in ("deye_solarman", "sunsynk_kellerza")
    out["petla_do"] = (pauza(control, now) or {}).get("do")
    if out["wybierz"] and pomiar and pomiar.get("dni"):
        out["pomiar"] = {**pomiar, "lata_od": lata(pomiar["zapisy"], lo), "lata_do": lata(pomiar["zapisy"], hi)}
    return out
