"""Zatrzymanie dodatku (aktualizacja, restart): proces kończy się sam, bez zabijania po 10 s (kod 137), i nie przerywa kroku w toku."""
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from domplan.ha.live import Runner
from domplan.ha.store import Store

APP = Path(__file__).parents[1]


def runner(run):
    r = Runner.__new__(Runner)
    r.store, r.every, r._retry_soon = Store(None), 30, False
    r._stop, r._step = threading.Event(), threading.Lock()
    r.wait_for_ha, r.start_watchdog, r.run_now = lambda: None, lambda: None, run
    return r


def test_stop_finishes_the_running_calculation_and_the_guard_step():
    done, started = [], threading.Event()

    def run():
        started.set()
        time.sleep(.3)
        done.append("plan")
    r = runner(run)

    def guard():
        with r._step:
            started.wait()
            time.sleep(.8)
            done.append("strażnik")
    threading.Thread(target=guard).start()
    t = threading.Thread(target=r.run_forever)
    t.start()
    started.wait()
    r.stop()
    t.join(5)
    assert not t.is_alive() and done == ["plan", "strażnik"]


def test_sigterm_ends_the_add_on_with_code_0(tmp_path):
    """Prawdziwy run.py z prawdziwym sygnałem; Home Assistant nie odpowiada, więc dodatek akurat na niego czeka."""
    code = (f"import sys; sys.path[:0] = [{str(APP)!r}, {str(APP.parent)!r}]\nimport run\n"
            f"run.OPTIONS, run.CACHE, run.DATA = {str(tmp_path / 'o.json')!r}, {str(tmp_path / 'c.json')!r}, {str(tmp_path)!r}\n"
            "run.serve = lambda *a, **k: None\nrun.main()\n")
    (tmp_path / "o.json").write_text('{"jezyk": "en"}')
    p = subprocess.Popen([sys.executable, "-u", "-c", code], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         env={**os.environ, "SUPERVISOR_TOKEN": "x"})
    out = []
    for line in p.stdout:
        out.append(line)
        if "Tryb / mode" in line:
            break
    time.sleep(.5)
    p.send_signal(signal.SIGTERM)
    assert p.wait(9.5) == 0, out
