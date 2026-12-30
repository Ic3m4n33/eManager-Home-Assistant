"""Pamięć podręczna historii – żeby co 30 minut nie pobierać z HA całego miesiąca.

Czujniki mocy w HA zapisują stan co kilka sekund: 30 dni to setki tysięcy wierszy.
Raz policzone półgodzinne wartości (kWh, średnia temperatura) trzymamy w pliku JSON,
a przy kolejnym przebiegu pobieramy tylko nowe sloty (+2 ostatnie dla pewności).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

VERSION = 1
ROLES = "_role"      # specjalny klucz: rola historii → encja, z której ją ostatnio liczono


class SlotCache:
    def __init__(self, path: str | Path | None):
        self.path = Path(path) if path else None
        self.data: dict[str, dict[str, float | None]] = {}
        if self.path and self.path.exists():
            try:
                raw = json.loads(self.path.read_text())
                if raw.get("v") == VERSION:
                    self.data = raw["slots"]
            except (ValueError, KeyError):
                self.data = {}          # uszkodzony plik → zaczynamy od nowa

    @staticmethod
    def _k(t: datetime) -> str:
        return t.strftime("%Y-%m-%dT%H:%M")

    def missing(self, entity: str, starts: list[datetime], recheck_last: int = 2) -> list[datetime]:
        """Sloty, których nie ma w pamięci (ostatnie `recheck_last` liczone zawsze od nowa)."""
        d = self.data.get(entity, {})
        out = [s for s in starts[:-recheck_last or None] if self._k(s) not in d]
        return out + list(starts[-recheck_last:]) if recheck_last else out

    def get(self, entity: str, starts: list[datetime]) -> np.ndarray:
        d = self.data.get(entity, {})
        return np.array([np.nan if d.get(self._k(s)) is None else d[self._k(s)] for s in starts], dtype=float)

    def put(self, entity: str, starts: list[datetime], values: np.ndarray, only: set | None = None) -> None:
        """only: zapisz tylko te sloty (brakujące dla tej encji) – nie nadpisuj historii przeniesionej z innej encji."""
        d = self.data.setdefault(entity, {})
        for s, v in zip(starts, values):
            if only is not None and s not in only:
                continue
            d[self._k(s)] = None if np.isnan(v) else round(float(v), 5)

    def follow(self, role: str, key: str | None) -> bool:
        """Ta sama wielkość (np. zużycie domu) liczona teraz z innej encji – np. po przejściu z ESPHome
        na Solax Modbus. Przenosimy już policzone półgodziny pod nowy klucz, żeby historia się nie urwała
        (nowa encja ma w HA historię dopiero od dnia dodania). Sloty bez danych zostają puste → zostaną
        pobrane z nowej encji. Wartości w pamięci są już w kWh / %, więc inna jednostka nie przeszkadza.
        Zwraca True, gdy coś przeniesiono."""
        if not key:
            return False
        roles = self.data.setdefault(ROLES, {})
        old = roles.get(role)
        roles[role] = key
        if not old or old == key or old not in self.data or "emanager_suma_" in key + old:      # suma z dwóch falowników to nie ta sama wielkość
            return False
        new = self.data.setdefault(key, {})
        moved = 0
        for k, v in self.data[old].items():
            if v is not None and new.get(k) is None:
                new[k] = v
                moved += 1
        return moved > 0

    def prune(self, oldest: datetime, keep: set[str]) -> None:
        """Usuń stare sloty i encje, których nie ma już w konfiguracji (mapa ról zostaje)."""
        k0 = self._k(oldest)
        roles = self.data.get(ROLES, {})
        keep = set(keep) | set(roles.values())
        self.data = {e: {k: v for k, v in d.items() if k >= k0} for e, d in self.data.items() if e in keep and e != ROLES}
        if roles:
            self.data[ROLES] = roles

    def save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"v": VERSION, "slots": self.data}, separators=(",", ":")))
        os.replace(tmp, self.path)       # zapis atomowy – przerwa w zasilaniu nie psuje pliku


def chunks(start: datetime, end: datetime, days: int = 2):
    """Dzieli długi okres na kawałki po `days` dni (mniejsze zapytania do recordera)."""
    t = start
    while t < end:
        yield t, min(end, t + timedelta(days=days))
        t += timedelta(days=days)
