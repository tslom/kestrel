"""Daily app.db snapshot, taken lazily by the poller; verified, rotated, mirrored off the repo.

Snapshots hold OAuth tokens: this machine only. Design: DESIGN.md → Backups.
"""

import os
import shutil
import sqlite3
import time
from datetime import date, datetime
from pathlib import Path

from . import db

KEEP_DAILY, KEEP_WEEKLY, KEEP_MONTHLY = 7, 4, 6
KEEP_PREMIGRATE = 3
KEEP_OFFSITE = 2
STALE_DAYS = 2
OFFSITE_ENV = "KESTREL_OFFSITE_BACKUPS"
REPO_APP_DB = Path(__file__).resolve().parents[1] / "data" / "app.db"
OFFSITE_DEFAULT = Path.home() / "Library" / "Application Support" / "Kestrel" / "app-db-backups"


def backups_dir():
    """Beside `db.APP_DB`, so a test that redirects the db redirects this too."""
    return db.APP_DB.parent / "backups"


def offsite_dir() -> Path | None:
    """The mirror outside the repo; only for the real app.db (a test db never mirrors)."""
    if (env := os.environ.get(OFFSITE_ENV)) is not None:
        return Path(env) if env else None
    return OFFSITE_DEFAULT if Path(db.APP_DB).resolve() == REPO_APP_DB.resolve() else None


def _day_of(p: Path) -> str:
    """"app-YYYYMMDD-…" → "YYYY-MM-DD"."""
    d = p.name.split("-")[1]
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}"


def snapshots() -> list[Path]:
    return sorted(backups_dir().glob("app-*.db"))


def existing(day: str | None = None):
    """The newest snapshot filed under `day` (default today), or None."""
    hits = [p for p in snapshots() if _day_of(p) == (day or db.day_key())]
    return hits[-1] if hits else None


def verify(path) -> None:
    """Raise unless `path` opens and passes `PRAGMA integrity_check`."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        res = [r[0] for r in con.execute("PRAGMA integrity_check")]
    finally:
        con.close()
    if res != ["ok"]:
        raise sqlite3.DatabaseError(f"integrity_check on {Path(path).name}: {'; '.join(res[:3])}")


def copy_to(dest, src_path=None) -> None:
    """A consistent, verified copy of app.db (or `src_path`) at `dest`, written to `.part` then renamed."""
    part = dest.parent / (dest.name + ".part")
    src = sqlite3.connect(src_path or db.APP_DB)
    try:
        src.execute("PRAGMA busy_timeout=5000")
        dst = sqlite3.connect(part)
        try:
            with dst:
                src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")  # one self-contained file, no -wal/-shm beside it
        finally:
            dst.close()
        verify(part)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    finally:
        src.close()
    part.rename(dest)


def _fresh_name(prefix: str) -> Path:
    stem = f"{prefix}-{db.day_key().replace('-', '')}-{datetime.now():%H%M%S}"
    dest, n = backups_dir() / f"{stem}.db", 1
    while dest.exists():
        dest = backups_dir() / f"{stem}-{n}.db"
        n += 1
    return dest


def keep_set(files: list[Path]) -> set[Path]:
    """Every file of the newest KEEP_DAILY days, plus the newest per ISO week and per month."""
    by_day: dict[str, list[Path]] = {}
    for f in sorted(files):
        by_day.setdefault(_day_of(f), []).append(f)
    days = sorted(by_day, reverse=True)
    keep = {f for d in days[:KEEP_DAILY] for f in by_day[d]}
    for bucket, n in ((lambda d: date.fromisoformat(d).isocalendar()[:2], KEEP_WEEKLY),
                      (lambda d: d[:7], KEEP_MONTHLY)):
        seen: list = []
        for d in days:
            if (b := bucket(d)) not in seen and len(seen) < n:
                seen.append(b)
                keep.add(by_day[d][-1])
    return keep


def _mirror(src: Path) -> str | None:
    """Copy the snapshot outside the repo; keep the newest KEEP_OFFSITE there."""
    if (out := offsite_dir()) is None:
        return None
    out.mkdir(parents=True, exist_ok=True)
    part = out / (src.name + ".part")
    shutil.copy2(src, part)
    part.rename(out / src.name)
    for f in sorted(out.glob("app-*.db"))[:-KEEP_OFFSITE]:
        f.unlink()
    return str(out)


def run(force: bool = False) -> dict:
    """Take today's snapshot unless it exists. Raises on a failed copy or check (the poller logs it)."""
    day = db.day_key()
    if not force and (have := existing(day)) is not None:
        out = offsite_dir()
        mirrored = _mirror(have) if out is not None and not (out / have.name).exists() else None
        return {"skipped": "already backed up", "day": day, "file": have.name,
                "offsite": mirrored or (str(out) if out is not None else None)}
    backups_dir().mkdir(parents=True, exist_ok=True)
    dest = _fresh_name("app")
    copy_to(dest)
    files = snapshots()
    keep = keep_set(files)
    pruned = [f for f in files if f not in keep]
    for f in pruned:
        f.unlink()
    return {"day": day, "file": dest.name, "bytes": dest.stat().st_size,
            "pruned": len(pruned), "keeping": len(keep), "offsite": _mirror(dest)}


def before_migration() -> Path:
    """A verified premigrate-*.db snapshot; the newest KEEP_PREMIGRATE are kept."""
    backups_dir().mkdir(parents=True, exist_ok=True)
    dest = _fresh_name("premigrate")
    copy_to(dest)
    for f in sorted(backups_dir().glob("premigrate-*.db"))[:-KEEP_PREMIGRATE]:
        f.unlink()
    return dest


def health() -> dict:
    """The status panel's `backups` row: stale when the newest snapshot is over STALE_DAYS old."""
    files = snapshots()
    if not files:
        return {"name": "backups", "state": "stale", "detail": f"no snapshot in {backups_dir()}"}
    newest = max(files, key=lambda p: p.stat().st_mtime)
    age = (time.time() - newest.stat().st_mtime) / 86400
    out = offsite_dir()
    where = "" if out is None else ", mirrored outside the repo"
    if age > STALE_DAYS:
        return {"name": "backups", "state": "stale",
                "detail": f"newest snapshot is {age:.0f} days old ({newest.name})"}
    if out is not None and not (out / newest.name).exists():
        return {"name": "backups", "state": "stale",
                "detail": f"{newest.name} isn't in the mirror at {out} yet (retried each poll)"}
    return {"name": "backups", "state": "ok",
            "detail": f"{len(files)} kept, newest {newest.name}{where}"}
