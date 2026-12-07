"""One backend per data dir (app/instance.py): a second waits for the first to exit, then refuses."""

import subprocess
import sys
import time

from app import instance

HOLD = """
import sys, time
sys.path.insert(0, ".")
from app import instance
from pathlib import Path
assert instance.acquire(Path(sys.argv[1]), wait=0)
print("held", flush=True)
time.sleep(float(sys.argv[2]))
"""


def _holder(path, seconds):
    p = subprocess.Popen([sys.executable, "-c", HOLD, str(path), str(seconds)],
                         stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "held"
    return p


def test_a_second_backend_refuses_while_the_first_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(instance, "_held", None)
    lock = tmp_path / "backend.lock"
    p = _holder(lock, 5)
    try:
        assert not instance.acquire(lock, wait=0.3, poll=0.05)
        assert instance.holder(lock) == str(p.pid)
    finally:
        p.kill()
        p.wait()


def test_it_waits_out_a_backend_on_its_way_out(tmp_path, monkeypatch):
    monkeypatch.setattr(instance, "_held", None)
    lock = tmp_path / "backend.lock"
    p = _holder(lock, 0.6)
    t = time.monotonic()
    try:
        assert instance.acquire(lock, wait=10, poll=0.05)
        assert 0.3 < time.monotonic() - t < 9, "it waited for the old one, not forever"
    finally:
        instance.release()
        p.wait()


def test_a_crashed_holder_leaves_no_stale_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(instance, "_held", None)
    lock = tmp_path / "backend.lock"
    p = _holder(lock, 30)
    p.kill()
    p.wait()
    assert instance.acquire(lock, wait=1, poll=0.05)
    instance.release()


def test_the_lock_is_taken_before_any_background_writer():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app" / "main.py").read_text()
    body = src.split("async def lifespan", 1)[1]
    assert body.index("instance.acquire") < body.index("indexer.rebuild") < body.index("refresh_loop")
