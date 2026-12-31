"""Ekran nie może przeskakiwać przy odświeżaniu: telefon i tablet, wszystkie zakładki, dodawanie urządzeń i kreator.

Potrzebny node z Playwright i Chromium; ścieżkę do modułu można podać w PLAYWRIGHT. Bez nich test jest POMIJANY,
więc przed wydaniem trzeba sprawdzić, że naprawdę się wykonał: python -m pytest tests/test_screen_jumps.py -rs"""
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent / "screen_jumps"
MODULE = os.environ.get("PLAYWRIGHT", "playwright")
NODE = shutil.which("node")
READY = bool(NODE) and subprocess.run([NODE, "-e", "require(process.argv[1])", MODULE], capture_output=True, cwd=HERE).returncode == 0


@pytest.fixture(scope="module")
def server():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    p = subprocess.Popen([sys.executable, str(HERE / "serve.py"), str(port)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    assert p.stdout.readline().strip() == "ready"
    yield f"http://127.0.0.1:{port}"
    p.kill()


@pytest.mark.skipif(not READY, reason="brak node z Playwright (ustaw PLAYWRIGHT) – skoki ekranu NIE zostały sprawdzone")
@pytest.mark.parametrize("size", ["telefon_maly", "telefon", "telefon_duzy", "tablet_waski", "tablet", "tablet_duzy", "tablet_poziomo"])
def test_screen_does_not_jump(server, size):
    r = subprocess.run([NODE, str(HERE / "check.js"), server, size], capture_output=True, text=True, timeout=280,
                       env={**os.environ, "PLAYWRIGHT": MODULE})
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(not READY, reason="brak node z Playwright (ustaw PLAYWRIGHT) – pola „Dziś w nocy” NIE zostały sprawdzone")
def test_night_hours_are_not_repeated(server):
    r = subprocess.run([NODE, str(HERE / "night_hours.js"), server], capture_output=True, text=True, timeout=280,
                       env={**os.environ, "PLAYWRIGHT": MODULE})
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(not READY, reason="brak node z Playwright (ustaw PLAYWRIGHT) – powtórzone informacje NIE zostały sprawdzone")
def test_each_fact_is_on_one_tab_only(server):
    r = subprocess.run([NODE, str(HERE / "no_repeats.js"), server], capture_output=True, text=True, timeout=280,
                       env={**os.environ, "PLAYWRIGHT": MODULE})
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(not READY, reason="brak node z Playwright (ustaw PLAYWRIGHT) – wykres 24 h NIE został sprawdzony")
def test_next_24_hours_match_the_plan_tab(server):
    r = subprocess.run([NODE, str(HERE / "next24.js"), server], capture_output=True, text=True, timeout=280,
                       env={**os.environ, "PLAYWRIGHT": MODULE})
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(not READY, reason="brak node z Playwright (ustaw PLAYWRIGHT) – karta „Dziś w nocy” NIE została sprawdzona")
def test_tonight_card_in_real_situations(server):
    r = subprocess.run([NODE, str(HERE / "tonight_card.js"), server], capture_output=True, text=True, timeout=280,
                       env={**os.environ, "PLAYWRIGHT": MODULE})
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(not READY, reason="brak node z Playwright (ustaw PLAYWRIGHT) – karty słońca i wody w nocy NIE zostały sprawdzone")
def test_sun_and_water_cards_at_night(server):
    r = subprocess.run([NODE, str(HERE / "night_cards.js"), server], capture_output=True, text=True, timeout=280,
                       env={**os.environ, "PLAYWRIGHT": MODULE})
    assert r.returncode == 0, r.stdout + r.stderr
