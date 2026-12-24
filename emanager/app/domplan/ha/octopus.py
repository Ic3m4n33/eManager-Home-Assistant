"""Taryfa Octopus Energy – ceny półgodzinne prosto z integracji Home Assistant (BottlecapDave).

Agile ma inną cenę co 30 minut; integracja publikuje je w encjach zdarzeń:
  event.octopus_energy_electricity_<seria>_<mpan>_current_day_rates   – atrybut „rates”: lista {start, end, value_inc_vat}
  …_next_day_rates                                                    – jutro (gdy już znane, po ~16:00)
  …_export_current_day_rates / …_export_next_day_rates               – ceny eksportu (Agile Export / Flux)
„value_inc_vat” jest w FUNTACH (np. 0.1482) – mnożymy ×100 na pensy. Czas jest lokalny (od wersji 11 integracji).

eManager buduje z tego mapę półgodzinną na dziś + jutro i podaje ją taryfie (Tariff.half_hourly). Sloty poza mapą
(dalej niż jutro) wycenia wzorcem zapasowym – u Agile to średnia ze znanych cen, u taryf pasmowych wpisane stawki.
Nic nie zapisuje; to tylko odczyt cen.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, time

from ..inputs import Rate, Tariff, _slot_key


def _rate_value_p(r: dict) -> float | None:
    """Cena slotu w pensach z pozycji „rates”. value_inc_vat jest w funtach → ×100."""
    for k in ("value_inc_vat", "value", "rate"):
        if k in r and r[k] is not None:
            try:
                v = float(r[k]) * 100.0
            except (TypeError, ValueError):
                return None
            # rozsądny zakres (Agile bywa ujemny przy nadpodaży, ale nie absurdalny)
            return round(v, 2) if -100.0 <= v <= 300.0 else None
    return None


def _pairs_from_state(state: dict | None) -> list[tuple[str, float]]:
    """Encja zdarzeń Octopus → [(klucz slotu, pensy)] z atrybutu „rates”."""
    if not state:
        return []
    rates = (state.get("attributes") or {}).get("rates") or []
    out: list[tuple[str, float]] = []
    for r in rates:
        start = r.get("start") or r.get("from") or r.get("valid_from")
        p = _rate_value_p(r)
        if not start or p is None:
            continue
        try:
            dt = datetime.fromisoformat(str(start))
        except ValueError:
            continue
        out.append((_slot_key(dt), p))
    return out


def _next_day_id(entity_id: str) -> str:
    return entity_id.replace("current_day_rates", "next_day_rates")


def build_map(states: dict, import_entity: str | None, export_entity: str | None, reg: dict | None = None) -> tuple[list, list]:
    """Mapa półgodzinna (import, eksport) na dziś + jutro z encji zdarzeń Octopus. Encję „na jutro” bierzemy z rejestru
    HA (ten sam unique_id integracji z „next_day”); bez rejestru – z nazwy encji (stare instalacje)."""
    from .ceny import next_day_entity
    imp: dict[str, float] = {}
    exp: dict[str, float] = {}
    for ent, bucket in ((import_entity, imp), (export_entity, exp)):
        if not ent:
            continue
        nxt = next_day_entity(reg, ent) if reg else _next_day_id(ent)
        for eid in (ent, nxt):
            if not eid:
                continue          # dziś, potem jutro (nadpisuje tylko swoje sloty)
            for k, v in _pairs_from_state(states.get(eid)):
                bucket[k] = v
    return sorted(imp.items()), sorted(exp.items())


def apply(cfg, states: dict, reg: dict | None = None):
    """Zwróć kopię cfg z taryfą Octopus (ceny półgodzinne), jeśli źródło = octopus i encja wskazana.
    Gdy brak danych (encje puste / wyłączone), zostaw taryfę bez zmian – plan użyje wpisanych stawek."""
    if getattr(cfg, "tariff_source", "custom") != "octopus":
        return cfg
    imp_ent = getattr(cfg, "octopus_import_entity", None)
    exp_ent = getattr(cfg, "octopus_export_entity", None)
    imp, exp = build_map(states, imp_ent, exp_ent, reg)
    if not imp:
        return cfg                                     # nic do podstawienia – nie psujemy istniejącej taryfy
    # wzorzec zapasowy dla slotów poza mapą (dalej niż jutro): wpisane stawki, a jeśli brak – średnia z Agile
    # Rate 00:00–00:00 pokrywa całą dobę (patrz Rate.covers), więc plan ma cenę nawet poza znanym horyzontem.
    rates = cfg.tariff.import_rates or (Rate(time(0, 0), time(0, 0), round(sum(p for _, p in imp) / len(imp), 2)),)
    export_flat = cfg.tariff.export_pence
    if not export_flat and exp:
        export_flat = round(sum(p for _, p in exp) / len(exp), 2)
    tar = Tariff(import_rates=rates, export_pence=export_flat,
                 half_hourly=tuple(imp), half_hourly_export=tuple(exp))
    return replace(cfg, tariff=tar)
