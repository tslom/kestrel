"""Connector health: active / expired / revoked per login, and the Reconnect link a lapsed one leaves in chat."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app import console_tools
from app.providers import oauth
from app.routes import status as status_routes

NOW = datetime(2026, 11, 28, 1, 0, tzinfo=timezone.utc)


def _token(con, account, *, live=True, authorized_at=None, lapsed_at=None, lapse=None):
    con.execute(
        "INSERT INTO tokens (provider, account, client_id, client_secret, access_token, refresh_token,"
        " token_uri, scopes, expires_at, updated_at, authorized_at, lapsed_at, lapse)"
        " VALUES ('google', ?, 'cid', 'sec', 'at', ?, 'https://oauth2.example/token', 's', NULL,"
        " '2026-11-20T00:00:00', ?, ?, ?)",
        (account, "rt" if live else None, authorized_at, lapsed_at, lapse))
    con.commit()


def test_an_old_grant_expired_and_a_young_one_was_revoked():
    assert oauth.lapse_kind((NOW - timedelta(days=7)).isoformat(), NOW) == "expired"
    assert oauth.lapse_kind((NOW - timedelta(days=2)).isoformat(), NOW) == "revoked"
    assert oauth.lapse_kind(None, NOW) == "expired", "age unknown: Testing-mode expiry is the usual cause"


def test_connection_states(con):
    _token(con, "school", authorized_at="2026-11-25T00:00:00")
    _token(con, "personal", live=False, lapsed_at="2026-11-28T01:11:43+00:00", lapse="expired")
    assert oauth.connection("google", "school") == {"state": "active", "since": "2026-11-25T00:00:00"}
    assert oauth.connection("google", "personal")["state"] == "expired"
    assert oauth.connection("google", "nobody") == {"state": "never", "since": None}


def test_a_dead_refresh_records_when_and_how_it_lapsed(con, monkeypatch):
    _token(con, "personal", authorized_at="2026-11-26T00:00:00")

    def dead(url, data):
        raise RuntimeError('token endpoint 400: {"error": "invalid_grant"}')
    monkeypatch.setattr(oauth, "_post_form", dead)
    monkeypatch.setattr(oauth, "_utcnow", lambda: NOW)
    with pytest.raises(oauth.NotAuthorized, match="revoked"):
        oauth.refresh("google", "personal")
    conn = oauth.connection("google", "personal")
    assert conn["state"] == "revoked" and conn["since"].startswith("2026-11-28")


def test_a_fresh_consent_clears_the_lapse(con, monkeypatch):
    _token(con, "personal", live=False, lapsed_at="2026-11-28T01:00:00", lapse="expired")
    monkeypatch.setattr(oauth, "_post_form", lambda url, data: {
        "access_token": "new", "refresh_token": "new-rt", "expires_in": 3600})
    oauth.exchange_code("personal", "code", "verifier", "http://localhost/cb",
                        client_id="cid", client_secret="sec", scopes=["s"])
    assert oauth.connection("google", "personal")["state"] == "active"


def test_the_backfill_marks_lapsed_google_rows_expired():
    import sqlite3

    from app import db as app_db
    sql = next(m for m in reversed(app_db.MIGRATIONS) if "lapsed_at" in m)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE tokens (provider TEXT, account TEXT, refresh_token TEXT, updated_at TEXT)")
    db.executemany("INSERT INTO tokens VALUES (?,?,?,?)", [
        ("google", "personal", None, "2026-11-28T01:11:43"), ("google", "school", "rt", "x"),
        ("plaid", "api", None, "y")])
    db.executescript(sql)
    rows = dict(db.execute("SELECT account, lapse FROM tokens").fetchall())
    assert rows == {"personal": "expired", "school": None, "api": None}


def test_status_says_what_lapsed_when_and_links_a_reconnect(con, monkeypatch):
    _token(con, "personal", live=False, lapsed_at="2026-11-28T01:11:43+00:00", lapse="expired")
    monkeypatch.setitem(status_routes.GOOGLE_AUTH, "health", "personal")
    monkeypatch.setattr(oauth, "stored_client", lambda p, a: ("cid", "sec"))
    auth = status_routes.auth_for("health")
    assert auth["connection"] == "expired" and auth["state"] == "broken"
    assert "Google sign-in (personal) expired Nov 2" in auth["detail"] and "watch" not in auth["detail"]
    assert status_routes.reconnect_link(auth) == \
        "[Reconnect Google (personal)](kestrel:connect/google/personal)"
    assert status_routes.connection("health")["connection"] == "expired"


def test_a_healthy_login_leaves_no_note(con, monkeypatch):
    _token(con, "school")
    monkeypatch.setitem(status_routes.GOOGLE_AUTH, "calendar", "school")
    monkeypatch.setattr(oauth, "stored_client", lambda p, a: ("cid", "sec"))
    assert status_routes.lapse_note("calendar") is None
    assert status_routes.lapse_note("weather") is None


def test_a_console_read_of_a_lapsed_source_carries_the_link(monkeypatch):
    note = "Kestrel: lapsed. [Reconnect Google (personal)](kestrel:connect/google/personal)"
    monkeypatch.setattr(status_routes, "lapse_note", lambda s: note if s == "health" else None)
    monkeypatch.setattr(console_tools, "provider_get", lambda *a: {"range": "today", "data": []})
    out = asyncio.run(console_tools.provider.handler({"source": "health"}))
    assert out["content"][0]["text"].startswith(note)

    def boom(*a):
        raise RuntimeError("401")
    monkeypatch.setattr(console_tools, "provider_get", boom)
    out = asyncio.run(console_tools.provider.handler({"source": "health"}))
    assert "kestrel:connect/google/personal" in out["content"][0]["text"]
