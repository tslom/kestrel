"""Take an app.db snapshot by hand (same code as the poller's daily one: app/backup.py).

Usage (from backend/):
    .venv/bin/python scripts/backup_app_db.py          # only if today has none
    .venv/bin/python scripts/backup_app_db.py --force  # always
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import backup, db


def main() -> None:
    force = "--force" in sys.argv[1:]
    info = backup.run(force=force)
    if "skipped" in info:
        print(f"{info['day']} already backed up ({info['file']}) —"
              f" pass --force to take another")
        return
    print(f"backed up {db.APP_DB} -> {info['file']} ({info['bytes']} bytes, integrity ok);"
          f" pruned {info['pruned']}, keeping {info['keeping']}; mirror: {info['offsite']}")


if __name__ == "__main__":
    main()
