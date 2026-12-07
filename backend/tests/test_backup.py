"""app/backup.py, the daily snapshot: when it runs, the two ways a due-check lies (wall-clock day;
a half-written file named for the day), what rotation keeps, and the staleness row."""

import os
import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path

import pytest

from app import backup, db


@pytest.fixture(autouse=True)
def no_mirror(monkeypatch):
    monkeypatch.setenv(backup.OFFSITE_ENV, "")


def _seed(path):
    con = db.connect()
    with con:
        con.execute("INSERT INTO stub_days (day, metric, value, refreshed_at)"
                    " VALUES ('2026-08-01', 'a', 1.0, '2026-08-01T00:00:00')")
    con.close()


def _files(dbfile, pattern="app-*.db"):
    return sorted(p.name for p in (dbfile.parent / "backups").glob(pattern))


def test_takes_one_then_skips_the_rest_of_the_day(dbfile, frozen_day):
    _seed(dbfile)
    first = backup.run()
    assert first["day"] == "2026-08-01" and first["bytes"] > 0
    again = backup.run()
    assert again["skipped"] == "already backed up"
    assert again["file"] == first["file"]
    for _ in range(5):
        backup.run()
    assert len(_files(dbfile)) == 1


def test_force_takes_another(dbfile, frozen_day):
    _seed(dbfile)
    backup.run()
    assert "skipped" not in backup.run(force=True)
    assert len(_files(dbfile)) == 2


def test_next_day_is_due_again(dbfile, freeze_day):
    _seed(dbfile)
    freeze_day("2026-08-01")
    backup.run()
    freeze_day("2026-08-02")
    assert backup.run()["day"] == "2026-08-02"
    assert len(_files(dbfile)) == 2


def test_filename_follows_day_key_not_the_wall_clock(dbfile, freeze_day):
    _seed(dbfile)
    freeze_day("2026-08-31")
    assert backup.run()["file"].startswith("app-20260831-")
    assert backup.run()["skipped"]


def test_a_failed_copy_does_not_claim_the_day(dbfile, frozen_day, monkeypatch):
    _seed(dbfile)
    real_connect = sqlite3.connect
    disk = {"broken": True}

    def dies_on_the_copy(path, *a, **kw):
        if disk["broken"] and str(path).endswith(".part"):
            Path(path).write_bytes(b"half a database")
            raise sqlite3.OperationalError("disk I/O error")
        return real_connect(path, *a, **kw)

    # Not monkeypatch.undo(): it also reverts dbfile's db.APP_DB and would back up the real database.
    monkeypatch.setattr(backup.sqlite3, "connect", dies_on_the_copy)
    with pytest.raises(sqlite3.OperationalError):
        backup.run()
    assert _files(dbfile) == [] and _files(dbfile, "*.part") == []
    assert backup.existing() is None
    disk["broken"] = False
    assert "skipped" not in backup.run()


def test_a_copy_that_fails_its_integrity_check_is_not_kept(dbfile, frozen_day, monkeypatch):
    _seed(dbfile)

    def corrupt(path):
        raise sqlite3.DatabaseError("integrity_check: page 7 is never used")
    monkeypatch.setattr(backup, "verify", corrupt)
    with pytest.raises(sqlite3.DatabaseError):
        backup.run()
    assert _files(dbfile) == [] and _files(dbfile, "*.part") == []


def test_verify_rejects_a_damaged_file(tmp_path):
    bad = tmp_path / "x.db"
    bad.write_bytes(b"SQLite format 3\x00" + b"\xff" * 4000)
    with pytest.raises(sqlite3.DatabaseError):
        backup.verify(bad)


def test_rotation_keeps_seven_daily_four_weekly_six_monthly(dbfile, freeze_day):
    _seed(dbfile)
    start = date(2026, 1, 1)
    for i in range(240):
        freeze_day((start + timedelta(days=i)).isoformat())
        backup.run()
    days = [n.split("-")[1] for n in _files(dbfile)]
    last = start + timedelta(days=239)
    daily = {(last - timedelta(days=i)).strftime("%Y%m%d") for i in range(7)}
    assert daily <= set(days)
    assert len({date(int(d[:4]), int(d[4:6]), int(d[6:])).isocalendar()[:2] for d in days}) >= 4
    assert len({d[:6] for d in days}) == 6
    assert len(days) <= 7 + 4 + 6


def test_mirror_outside_the_repo_keeps_two(dbfile, freeze_day, tmp_path, monkeypatch):
    _seed(dbfile)
    out = tmp_path / "offsite"
    monkeypatch.setenv(backup.OFFSITE_ENV, str(out))
    for d in ("2026-08-01", "2026-08-02", "2026-08-03"):
        freeze_day(d)
        assert backup.run()["offsite"] == str(out)
    names = sorted(p.name for p in out.glob("app-*.db"))
    assert len(names) == 2 and names[-1].startswith("app-20260803")
    backup.verify(out / names[-1])


def test_a_failed_mirror_is_retried_and_shows_until_it_lands(dbfile, frozen_day, tmp_path, monkeypatch):
    _seed(dbfile)
    out = tmp_path / "offsite"
    out.write_text("a file where the mirror folder goes")
    monkeypatch.setenv(backup.OFFSITE_ENV, str(out))
    with pytest.raises(OSError):
        backup.run()
    row = backup.health()
    assert row["state"] == "stale" and "mirror" in row["detail"]
    out.unlink()
    again = backup.run()
    assert again["skipped"] == "already backed up" and again["offsite"] == str(out)
    assert [p.name for p in out.glob("app-*.db")] == [again["file"]]
    assert backup.health()["state"] == "ok"


def test_a_test_db_never_mirrors_by_default(dbfile, monkeypatch):
    monkeypatch.delenv(backup.OFFSITE_ENV)
    assert backup.offsite_dir() is None


def test_health_goes_stale_past_two_days(dbfile, frozen_day):
    _seed(dbfile)
    assert backup.health()["state"] == "stale"
    info = backup.run()
    assert backup.health()["state"] == "ok"
    old = time.time() - 3 * 86400
    os.utime(dbfile.parent / "backups" / info["file"], (old, old))
    row = backup.health()
    assert row["state"] == "stale" and "3 days old" in row["detail"]


def test_status_infra_carries_the_backups_row(dbfile, frozen_day):
    from app.routes import status
    rows = {r["name"]: r for r in status._infra()}
    assert rows["backups"]["state"] == "stale"


def test_a_pending_migration_snapshots_first(dbfile, monkeypatch):
    _seed(dbfile)
    db._ready.clear()
    monkeypatch.setattr(db, "MIGRATIONS",
                        [*db.MIGRATIONS, "CREATE TABLE zz_probe (x INTEGER)"])
    db.connect().close()
    snaps = _files(dbfile, "premigrate-*.db")
    assert len(snaps) == 1
    con = sqlite3.connect(dbfile.parent / "backups" / snaps[0])
    assert con.execute("SELECT count(*) FROM sqlite_master WHERE name='zz_probe'").fetchone()[0] == 0
    con.close()
    db._ready.clear()
    db.connect().close()
    assert len(_files(dbfile, "premigrate-*.db")) == 1


def test_a_fresh_db_takes_no_premigrate_snapshot(fresh_dbfile):
    db.connect().close()
    assert _files(fresh_dbfile, "premigrate-*.db") == []
