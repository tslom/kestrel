"""Setup (app/permissions.py): each Mac permission's state, button and fix."""

import json
import os
import sqlite3
import time
from pathlib import Path

import pytest

from app import permissions as p


def _need(state, **kw):
    return p.Need("x", "X", "why", lambda: (state, ""), "pane:x", **kw)


def test_the_button_asks_only_while_unasked_and_opens_settings_otherwise():
    asks = _need(p.UNASKED, ask=lambda: None)
    assert p.action(asks, p.UNASKED) == {"kind": "ask", "label": "Allow"}
    assert p.action(asks, p.MISSING)["kind"] == "open"
    assert p.action(asks, p.GRANTED) is None
    assert p.action(_need(p.UNASKED, page_asks=True), p.UNASKED)["kind"] == "page"
    assert p.action(_need(p.UNASKED), p.UNASKED)["kind"] == "open"   # nothing can ask
    assert p.action(_need(p.UNKNOWN), p.UNKNOWN)["kind"] == "open"


@pytest.fixture
def opened(monkeypatch):
    urls = []
    monkeypatch.setattr(p.macos, "open_url", lambda url, **k: urls.append(url))
    return urls


def test_fix_asks_when_unasked_and_opens_the_pane_when_refused(monkeypatch, opened):
    calls = []
    need = _need(p.UNASKED, ask=lambda: calls.append("ask"))
    monkeypatch.setitem(p.NEEDS, "x", need)
    assert p.fix("x")["state"] == p.UNASKED and calls == ["ask"] and opened == []
    monkeypatch.setitem(p.NEEDS, "x", _need(p.MISSING, ask=lambda: calls.append("ask")))
    p.fix("x")
    assert calls == ["ask"] and opened == ["pane:x"]   # a refused prompt never comes back


def test_fix_enlists_kestrel_before_opening_and_survives_a_failed_enlist(monkeypatch, opened):
    def boom():
        raise RuntimeError("no Quartz")
    monkeypatch.setitem(p.NEEDS, "x", _need(p.MISSING, enlist=boom))
    p.fix("x")
    assert opened == ["pane:x"]


def test_fix_of_something_granted_does_nothing(monkeypatch, opened):
    monkeypatch.setitem(p.NEEDS, "x", _need(p.GRANTED, ask=lambda: 1 / 0))
    assert p.fix("x")["action"] is None and opened == []


def test_an_unknown_item_is_a_404():
    with pytest.raises(p.HTTPException) as e:
        p.fix("nope")
    assert e.value.status_code == 404


def test_every_need_has_a_reason_a_pane_and_a_unique_id():
    ids = [n.id for _, _, needs in p.SECTIONS for n in needs]
    assert len(ids) == len(set(ids)) == len(p.NEEDS)
    for n in p.NEEDS.values():
        assert n.reason.endswith(".") and n.pane.startswith("x-apple.systempreferences:")


def test_setup_counts_what_still_needs_doing(monkeypatch):
    needs = (_need(p.GRANTED), _need(p.MISSING), _need(p.UNASKED), _need(p.UNKNOWN))
    monkeypatch.setattr(p, "SECTIONS", (("mac", "Mac", needs),))
    out = p.setup()
    assert out["missing"] == 2
    assert [i["state"] for i in out["sections"][0]["items"]] == ["granted", "missing", "unasked", "unknown"]


def _tcc(tmp_path, rows):
    db = tmp_path / "TCC.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE access (service TEXT, client TEXT, auth_value INT,"
                " indirect_object_identifier TEXT)")
    con.executemany("INSERT INTO access VALUES (?,?,?,?)", rows)
    con.commit()
    con.close()
    return db


def _grants(tmp_path, rows):
    d = tmp_path / "Application Support"
    d.mkdir()
    db = d / "TCC.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE access (service TEXT, client TEXT, auth_value INT, csreq BLOB)")
    con.executemany("INSERT INTO access VALUES (?,?,?,?)", rows)
    con.commit()
    con.close()
    return db


def test_a_grant_row_is_read_from_a_path_with_a_space(tmp_path):
    db = _grants(tmp_path, [("kTCCServiceAccessibility", p.BUNDLE_ID, 2, b"req"),
                            ("kTCCServiceAccessibility", "com.other", 0, b"x")])
    assert p.stored_grant("kTCCServiceAccessibility", db) == (2, b"req")
    assert p.stored_grant("kTCCServiceScreenCapture", db) is None
    assert p.stored_grant("kTCCServiceScreenCapture", tmp_path / "missing.db") == p.UNREADABLE


@pytest.mark.parametrize("row,applies,want", [
    (None, None, p.NOT_LISTED),
    (p.UNREADABLE, None, "fallback"),
    ((0, b"r"), None, p.OFF),
    ((2, b"r"), False, p.STALE),
    ((2, b"r"), True, "fallback"),
    ((2, b"r"), None, "fallback"),
])
def test_why_a_permission_reads_off(monkeypatch, tmp_path, row, applies, want):
    db = tmp_path / "TCC.db"
    db.touch()
    monkeypatch.setitem(p.TCC_ROWS, "accessibility", ("kTCCServiceAccessibility", db))
    monkeypatch.setattr(p, "stored_grant", lambda s, d: row)
    monkeypatch.setattr(p, "grant_applies", lambda req: applies)
    assert p.why_missing("accessibility", "fallback") == want


def test_a_grant_pinned_to_another_build_does_not_apply(tmp_path):
    import subprocess
    app = Path("/System/Applications/Calculator.app")
    if not app.exists():
        pytest.skip("no Calculator.app to check a signature against")

    def blob(text):
        out = tmp_path / "r.bin"
        subprocess.run(["csreq", f"-r={text}", "-b", str(out)], check=True, capture_output=True)
        return out.read_bytes()
    assert p.grant_applies(blob("anchor apple"), app) is True
    assert p.grant_applies(blob('cdhash H"' + "00" * 20 + '"'), app) is False
    assert p.grant_applies(b"", app) is None
    assert p.grant_applies(blob("anchor apple"), tmp_path / "Gone.app") is None


def test_allow_sends_a_real_harmless_apple_event_through_osascript(monkeypatch):
    calls = []
    monkeypatch.setattr(p.subprocess, "run", lambda argv, **k: calls.append(("run", argv)))
    monkeypatch.setattr(p.macos, "osascript", lambda script, **k: calls.append(("osa", script, k["timeout"])))

    class Now:
        def __init__(self, target, name, daemon):
            self.target = target

        def start(self):
            self.target()
    monkeypatch.setattr(p.threading, "Thread", Now)
    p._ask_automation("com.apple.AddressBook")()
    assert calls == [("run", ["open", "-g", "-b", "com.apple.AddressBook"]),
                     ("osa", 'tell application "Contacts" to count people', p.PROMPT_WAIT_S)]


def test_every_automation_row_has_a_read_only_probe():
    automation = [n for n in p.NEEDS.values() if n.id in ("messages", "contacts", "reminders")]
    assert len(automation) == 3 and set(p.PROBES) == {
        "com.apple.MobileSMS", "com.apple.AddressBook", "com.apple.reminders"}
    for script in p.PROBES.values():
        assert script.split(" to ", 1)[1].startswith("count "), "a probe reads, never writes"


def test_tcc_fallback_reads_kestrels_own_apple_events_rows(tmp_path):
    db = _tcc(tmp_path, [
        ("kTCCServiceAppleEvents", p.BUNDLE_ID, 2, "com.apple.MobileSMS"),
        ("kTCCServiceAppleEvents", p.BUNDLE_ID, 0, "com.apple.AddressBook"),
        ("kTCCServiceAppleEvents", "com.other.app", 2, "com.apple.reminders"),
    ])
    assert p.tcc_apple_events("com.apple.MobileSMS", db) == p.GRANTED
    assert p.tcc_apple_events("com.apple.AddressBook", db) == p.MISSING
    assert p.tcc_apple_events("com.apple.reminders", db) == p.UNASKED   # someone else's row
    assert p.tcc_apple_events("x", tmp_path / "absent.db") == p.UNKNOWN


@pytest.mark.parametrize("code,state", [(0, "granted"), (-1743, "missing"), (-1744, "unasked")])
def test_automation_maps_apple_events_answers(monkeypatch, code, state):
    monkeypatch.setattr(p, "_ae_permission", lambda b, ask: code)
    assert p.automation("com.apple.MobileSMS", "Messages")()[0] == state


def test_automation_falls_back_to_tcc_when_the_app_isnt_running(monkeypatch):
    monkeypatch.setattr(p, "_ae_permission", lambda b, ask: p.NOT_RUNNING)
    monkeypatch.setattr(p, "tcc_apple_events", lambda b: p.GRANTED)
    assert p.automation("com.apple.MobileSMS", "Messages")() == (p.GRANTED, "")


def test_full_disk_access_follows_the_messages_probe(monkeypatch):
    for health, state in [("ok", p.GRANTED), ("broken", p.MISSING), ("off", p.UNKNOWN)]:
        monkeypatch.setattr(p.messages, "health", lambda h=health: {"state": h})
        assert p.full_disk_access()[0] == state


def test_notifications_without_the_window_are_unknown(monkeypatch):
    monkeypatch.setattr(p.notify, "ask_window", lambda msg: False)
    assert p.notifications()[0] == p.UNKNOWN


def test_notifications_read_the_windows_fresh_answer(monkeypatch, tmp_path):
    status = tmp_path / "notify_status.json"
    monkeypatch.setattr(p, "NOTIFY_STATUS", status)

    def answer(msg, value):
        assert msg == {"op": "notify-status"}
        status.write_text(json.dumps({"status": value}))
        return True
    for value, state in [(2, p.GRANTED), (1, p.MISSING), (0, p.UNASKED)]:
        monkeypatch.setattr(p.notify, "ask_window", lambda m, v=value: answer(m, v))
        assert p.notifications()[0] == state


def test_notifications_ignore_a_stale_answer(monkeypatch, tmp_path):
    status = tmp_path / "notify_status.json"
    status.write_text(json.dumps({"status": 2}))
    old = time.time() - 60
    os.utime(status, (old, old))
    monkeypatch.setattr(p, "NOTIFY_STATUS", status)
    monkeypatch.setattr(p.notify, "ask_window", lambda m: True)
    assert p.notifications(wait=0.1)[0] == p.UNKNOWN


def test_the_route_is_mounted(router_client):
    client = router_client(p.router)
    assert client.post("/api/setup/nope/fix").status_code == 404
