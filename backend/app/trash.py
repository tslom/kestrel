"""The trash: rows deleted from lists, list_items, debts, beers and watchlist, kept 30 days.

Triggers in db.MIGRATIONS fill it on every DELETE, whoever runs it; this module reads it
and puts rows back. Design: DESIGN.md → Trash.
"""

import json
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException

from . import db

router = APIRouter(prefix="/api/trash")

KEEP_DAYS = 30
TABLES = ("lists", "list_items", "debts", "beers", "watchlist")
TOPIC = {"lists": "lists", "list_items": "lists", "debts": "debts", "beers": "debts",
         "watchlist": "watchlist"}


def _purge(con) -> None:
    cutoff = (datetime.now() - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
    con.execute("DELETE FROM trash WHERE deleted_at < ?", (cutoff,))


def entries() -> list[dict]:
    """Newest first, each with when it goes for good and what restoring it brings back."""
    with db.session() as con:
        with con:
            _purge(con)
        rows = [dict(r) for r in con.execute(
            "SELECT t.*, l.name AS list_name FROM trash t"
            " LEFT JOIN lists l ON t.tbl = 'list_items' AND l.id = t.parent_id"
            " ORDER BY t.deleted_at DESC, t.id DESC")]
    out = []
    for r in rows:
        payload = json.loads(r.pop("payload"))
        r["expires_at"] = (datetime.fromisoformat(r["deleted_at"])
                           + timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
        r["topic"] = TOPIC.get(r["tbl"])
        if r["tbl"] == "lists":
            r["items"] = len(payload.get("items") or [])
        out.append(r)
    return out


def _columns(con, table: str) -> set[str]:
    return {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}


def _insert(con, table: str, row: dict) -> int:
    """Put `row` back, keeping its id unless something else has taken it since."""
    data = {k: v for k, v in row.items() if k in _columns(con, table)}
    if con.execute(f"SELECT 1 FROM {table} WHERE id=?", (data.get("id"),)).fetchone():
        data.pop("id")
    cols = ", ".join(data)
    cur = con.execute(f"INSERT INTO {table} ({cols}) VALUES ({', '.join('?' * len(data))})",
                      tuple(data.values()))
    return cur.lastrowid


def _free_name(con, name: str) -> str:
    taken = {r[0].lower() for r in con.execute("SELECT name FROM lists")}
    out, n = name, 1
    while out.lower() in taken:
        out = f"{name} (restored{'' if n == 1 else f' {n}'})"
        n += 1
    return out


def restore(trash_id: int) -> dict:
    """Put one trashed row back (a list with its items). LookupError if gone; ValueError if it can't go back."""
    with db.session() as con, con:
        _purge(con)
        row = con.execute("SELECT * FROM trash WHERE id=?", (trash_id,)).fetchone()
        if row is None:
            raise LookupError("not in the trash (restored already, or past 30 days)")
        tbl, payload = row["tbl"], json.loads(row["payload"])
        if tbl not in TABLES:
            raise ValueError(f"can't restore a {tbl} row")
        out = {"tbl": tbl, "label": row["label"], "topic": TOPIC[tbl]}
        if tbl == "lists":
            items = payload.pop("items") or []
            payload["name"] = _free_name(con, payload["name"])
            new_id = _insert(con, "lists", payload)
            for it in items:
                left = con.execute("SELECT list_id FROM list_items WHERE id=?", (it["id"],)).fetchone()
                if left and left["list_id"] == payload["id"]:
                    # A delete with foreign_keys off (the sqlite3 CLI) left the item in place.
                    con.execute("UPDATE list_items SET list_id=? WHERE id=?", (new_id, it["id"]))
                else:
                    _insert(con, "list_items", {**it, "list_id": new_id})
            out |= {"id": new_id, "name": payload["name"], "items": len(items)}
        elif tbl == "list_items":
            if not con.execute("SELECT 1 FROM lists WHERE id=?", (payload["list_id"],)).fetchone():
                raise ValueError("its list is gone: restore the list first")
            out["id"] = _insert(con, tbl, payload)
        else:
            out["id"] = _insert(con, tbl, payload)
        con.execute("DELETE FROM trash WHERE id=?", (trash_id,))
    return out


@router.get("")
def get_trash():
    return {"entries": entries(), "keep_days": KEEP_DAYS}


@router.post("/{trash_id}/restore")
def post_restore(trash_id: int):
    try:
        return restore(trash_id)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(409, str(e))
