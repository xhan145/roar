import os
import subprocess
from tests.smoke_process import command

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_settings_smoke(tmp_path):
    proc = subprocess.Popen(
        command(tmp_path, "--settings"),
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out, _ = proc.communicate(timeout=120)
    assert "ROAR: settings window ready" in out
    assert "navs=9" in out and "home=1" in out
    assert "ttsnav=1" in out  # Read Aloud adds the 9th nav item
    assert "prof=1" in out and "dict=1" in out and "setnav=1" in out
    assert "priv=1" in out and "privnav=1" in out
    assert "insnav=1" in out
    assert "vocab=1" in out
    assert "ovl=1" in out
    assert "lang=1" in out
    assert "snip=1" in out and "snipnav=1" in out
    assert "cleanup=1" in out and "discourse=1" in out
    assert "profiles=1" in out
    assert "updates=1" in out and "credits=1" in out
    assert "ms=1" in out and "logo=1" in out
    assert "diag=1" in out
    assert "ROAR: settings closed" in out
    assert proc.returncode == 0
    assert "diag=1" in out
    assert "themeok=1" in out
    assert "fmt=1" in out
    assert "accel=1" in out
    assert "corr=1" in out  # personal corrections UI
    assert "ptr=1" in out   # Point & Speak toggle
    assert "flow=1" in out and "flownav=1" in out  # Flow rules + routing UI
    assert "rp=1" in out  # per-app routing table
    assert "fob=1" in out   # movable mic fob toggle
