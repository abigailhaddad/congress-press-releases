import subprocess, sys
from pathlib import Path


def test_unit_checks_pass():
    r = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "checks" / "run_checks.py")], capture_output=True, text=True)
    assert "FAIL text" not in r.stdout and "FAIL date" not in r.stdout and "FAIL url" not in r.stdout, r.stdout
