"""Pola godziny i daty nie nachodzą na sąsiednie (zgłoszenie z iPada, 0.39.0). Bez Playwrighta test jest pomijany."""
import os
import re
import socket
import subprocess
import sys
from pathlib import Path

import pytest

DIR = Path(__file__).parent / "screen_jumps"
CSS = (Path(__file__).parents[1] / "domplan/ha/web/index.html").read_text(encoding="utf-8")


def test_ios_look_is_switched_off_for_every_time_and_date_field():
    kinds = set(re.findall(r'type="(time|date|datetime-local|month|week)"', CSS))
    rule = re.search(r"input:is\(([^)]*)\)\{-webkit-appearance:none;appearance:none", CSS).group(1)
    assert kinds and kinds <= set(re.findall(r"\[type=([a-z-]+)\]", rule))


@pytest.mark.skipif(not os.environ.get("PLAYWRIGHT"), reason="brak PLAYWRIGHT")
def test_time_fields_fit_next_to_their_neighbours():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = str(s.getsockname()[1])
    srv = subprocess.Popen([sys.executable, str(DIR / "serve.py"), port], stdout=subprocess.PIPE, text=True)
    try:
        assert "ready" in srv.stdout.readline()
        r = subprocess.run(["node", str(DIR / "time_fields.js"), port], capture_output=True, text=True, timeout=180)
        assert r.returncode == 0, r.stdout + r.stderr
    finally:
        srv.kill()
