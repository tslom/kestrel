"""app/trash.py and the delete triggers: every delete path lands in the trash, and restore puts it back."""

import json
import sqlite3
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import db, trash
from app.main import app


def _list_with_items(name="Ordering", n=3):
    lst = db.create_list(name)
    for i in range(n):
        db.create_list_item(lst["id"], f"item {i}")
    return lst


def _items(list_id):
    return db.list_items_for(list_id)


def _trash_rows():
    with db.session() as con:
        return [dict(r) for r in con.execute("SELECT * FROM trash ORDER BY id")]


def test_deleting_a_list_trashes_it_once_with_its_items(dbfile):
    lst = _list_with_items()
    assert db.delete_list(lst["id"])
    rows = _trash_rows()
    assert [r["tbl"] for r in rows] == ["lists"]
    assert len(json.loads(rows[0]["payload"])["items"]) == 3


def test_restore_brings_the_list_and_items_back(dbfile):
    lst = _list_with_items()
    db.delete_list(lst["id"])
    out = trash.restore(_trash_rows()[0]["id"])
    assert out["items"] == 3 and out["id"] == lst["id"]
    back = [x for x in db.all_lists() if x["id"] == lst["id"]][0]
    assert back["name"] == "Ordering" and len(back["items"]) == 3
    assert _trash_rows() == []


def test_restore_renames_when_the_name_was_taken_since(dbfile):
    lst = _list_with_items()
    db.delete_list(lst["id"])
    db.create_list("ordering")
    out = trash.restore(_trash_rows()[0]["id"])
    assert out["name"] == "Ordering (restored)"


def test_a_delete_from_the_sqlite3_cli_is_caught_too(dbfile):
    """The CLI runs with foreign_keys off: no cascade, so the items stay as orphans and restore re-adopts them."""
    lst = _list_with_items(n=2)
    raw = sqlite3.connect(dbfile)
    with raw:
        raw.execute("DELETE FROM lists WHERE id=?", (lst["id"],))
    raw.close()
    out = trash.restore(_trash_rows()[0]["id"])
    with db.session() as con:
        n = con.execute("SELECT count(*) FROM list_items WHERE list_id=?", (out["id"],)).fetchone()[0]
    assert n == 2


def test_items_and_other_tables_trash_and_restore(dbfile):
    lst = _list_with_items(n=1)
    item = _items(lst["id"])[0]
    debt = db.create_debt("Sam", 12.5, reason="pizza")
    watch = db.create_watch_item("Heat", year=1995)
    db.add_beers("Jo")
    beer = db.list_rows("beers")[0]
    for table, row_id in (("list_items", item["id"]), ("debts", debt["id"]),
                          ("watchlist", watch["id"]), ("beers", beer["id"])):
        assert db.delete_row(table, row_id)
    rows = _trash_rows()
    assert [r["tbl"] for r in rows] == ["list_items", "debts", "watchlist", "beers"]
    assert rows[0]["parent_id"] == lst["id"]
    for r in rows:
        trash.restore(r["id"])
    assert db.list_rows("debts")[0]["reason"] == "pizza"
    assert db.list_rows("watchlist")[0]["year"] == 1995
    assert len(db.list_rows("beers")) == 1
    assert _items(lst["id"])[0]["name"] == "item 0"


def test_an_item_whose_list_is_gone_says_so(dbfile):
    lst = _list_with_items(n=1)
    db.delete_row("list_items", _items(lst["id"])[0]["id"])
    db.delete_list(lst["id"])
    item_row = [r for r in _trash_rows() if r["tbl"] == "list_items"][0]
    with pytest.raises(ValueError, match="restore the list first"):
        trash.restore(item_row["id"])


def test_past_thirty_days_is_purged(dbfile):
    lst = _list_with_items(n=0)
    db.delete_list(lst["id"])
    old = (datetime.now() - timedelta(days=31)).isoformat(timespec="seconds")
    with db.session() as con, con:
        con.execute("UPDATE trash SET deleted_at=?", (old,))
    assert trash.entries() == []


def test_past_thirty_days_cant_be_restored_from_a_sheet_left_open(dbfile):
    lst = _list_with_items(n=0)
    db.delete_list(lst["id"])
    [entry] = trash.entries()
    old = (datetime.now() - timedelta(days=31)).isoformat(timespec="seconds")
    with db.session() as con, con:
        con.execute("UPDATE trash SET deleted_at=?", (old,))
    with pytest.raises(LookupError):
        trash.restore(entry["id"])
    assert "Ordering" not in [x["name"] for x in db.all_lists()]


def test_every_column_is_kept(dbfile):
    """A column added later must be added to its trigger's json_object, or restore drops it."""
    lst = _list_with_items(n=1)
    debt = db.create_debt("Sam", 1)
    watch = db.create_watch_item("Heat")
    db.add_beers("Jo")
    db.delete_row("list_items", _items(lst["id"])[0]["id"])
    db.delete_row("debts", debt["id"])
    db.delete_row("watchlist", watch["id"])
    db.delete_row("beers", db.list_rows("beers")[0]["id"])
    db.create_list_item(lst["id"], "again")
    db.delete_list(lst["id"])
    with db.session() as con:
        for r in _trash_rows():
            payload = json.loads(r["payload"])
            cols = trash._columns(con, r["tbl"])
            assert set(payload) - {"items"} == cols, r["tbl"]
            if r["tbl"] == "lists":
                assert set(payload["items"][0]) == trash._columns(con, "list_items")


def test_every_trashed_table_has_its_trigger(dbfile):
    with db.session() as con:
        triggers = {r[0] for r in con.execute("SELECT tbl_name FROM sqlite_master WHERE type='trigger'"
                                              " AND name LIKE 'trash_%'")}
    assert triggers == set(trash.TABLES)


def test_api_lists_and_restores(dbfile):
    lst = _list_with_items(n=2)
    c = TestClient(app, base_url="http://127.0.0.1:8788")
    assert c.delete(f"/api/lists/{lst['id']}").status_code == 200
    got = c.get("/api/trash").json()
    entry = got["entries"][0]
    assert entry["tbl"] == "lists" and entry["items"] == 2 and entry["label"] == "Ordering"
    assert c.post(f"/api/trash/{entry['id']}/restore").json()["items"] == 2
    assert c.post(f"/api/trash/{entry['id']}/restore").status_code == 404
