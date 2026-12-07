"""The verify rig can't write real data: runs frontend/tests/rigGuard.test.mjs under pytest."""

import shutil
import subprocess
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


def test_rig_refuses_real_writes():
    node = shutil.which("node")
    assert node, "node isn't on PATH; the rig-guard tests can't run"
    r = subprocess.run([node, "--test", "tests/rigGuard.test.mjs"], cwd=FRONTEND,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]


def test_vite_config_installs_the_guard():
    assert "rigGuard(" in (FRONTEND / "vite.config.js").read_text()
