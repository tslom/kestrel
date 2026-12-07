"""console_work: what a tab had in flight, so a quit's damage can be resumed.

A row exists only while a tab has work in flight, under this server's BOOT;
one left by another boot is work a quit cut off. The page's resume text is
lib/interrupted.js, run here under node so pytest holds it too.
"""

import shutil
import subprocess
from pathlib import Path

from app import console_link, console_work, db

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
AGENT = {"id": "a1", "description": "Analyze reference sites", "kind": "local_agent",
         "status": "running"}


def _mark(tab, work, con):
    console_work.mark(tab, session_id="s1", profile="dev", project="/p", label=None,
                      work=work, con=con)


def test_work_in_flight_is_recorded_and_cleared_when_it_ends(dbfile):
    con = db.connect()
    _mark("t1", console_work.snapshot(True, [AGENT]), con)
    row = con.execute("SELECT * FROM console_work").fetchone()
    assert row["tab"] == "t1" and row["turn"] == 1 and row["boot"] == console_work.BOOT
    assert console_work.interrupted(con) == []          # this boot's: not cut off
    _mark("t1", console_work.snapshot(False, [{**AGENT, "status": "completed"}]), con)
    assert con.execute("SELECT COUNT(*) FROM console_work").fetchone()[0] == 0
    con.close()


def test_a_previous_boots_rows_are_the_interrupted_tabs(dbfile, monkeypatch):
    con = db.connect()
    _mark("t1", console_work.snapshot(True, [AGENT]), con)
    _mark("t2", console_work.snapshot(False, [AGENT]), con)
    monkeypatch.setattr(console_work, "BOOT", "next-launch")     # Kestrel relaunched
    rows = {r["tab"]: r for r in console_work.interrupted(con)}
    assert set(rows) == {"t1", "t2"}
    assert rows["t1"]["turn"] is True and rows["t1"]["agents"][0]["description"] == AGENT["description"]
    assert rows["t2"]["turn"] is False
    # This launch's work (the CLI wakes a turn on resume) is kept apart from what was cut off.
    _mark("t1", console_work.snapshot(True, []), con)
    _mark("t1", None, con)
    assert {r["tab"] for r in console_work.interrupted(con)} == {"t1", "t2"}
    # Resumed or dismissed: gone.
    assert console_work.dismiss("t1", con) is True
    assert console_work.dismiss("t2", con) is True
    assert console_work.interrupted(con) == []
    con.close()


def test_a_reload_right_after_a_turn_ends_is_not_a_quit(dbfile, monkeypatch):
    import asyncio
    from app import console
    monkeypatch.setattr(console_work, "DELETE_DELAY_S", 0.2)

    async def turn_ends_then_reloader_polls():
        console_work.mark("t1", session_id="s1", profile="general", project=None, label=None,
                          work=console_work.snapshot(True, []))
        console_work.mark("t1", session_id="s1", profile="general", project=None, label=None, work=None)
        settling = console.get_busy()["turns"]
        await asyncio.sleep(0.4)
        return settling, console.get_busy()["turns"]
    settling, settled = asyncio.run(turn_ends_then_reloader_polls())
    assert settling > 0, "busy said 0 while the ended turn's row was still waiting to go"
    assert settled == 0
    monkeypatch.setattr(console_work, "BOOT", "after-reload")
    assert console_work.interrupted() == [], "a turn that finished must not read as cut off"


def test_background_agents_hold_a_reload_and_shells_dont():
    from app import console
    state = console.SessionState()
    state.agents = {"a1": {**AGENT}, "b1": {"id": "b1", "kind": "local_bash", "status": "running"}}
    console._live.add(state)
    try:
        assert console.get_busy()["turns"] == 1
        state.agents["a1"]["status"] = "completed"
        assert console.get_busy()["turns"] == 0, "a dev server in the background would hold every reload"
    finally:
        console._live.discard(state)


def test_work_a_reload_did_cut_off_says_restarted_not_quit(dbfile, monkeypatch, tmp_path):
    monkeypatch.setattr(console_work, "RELOAD_MARK", tmp_path / "reload.json")
    con = db.connect()
    _mark("t1", console_work.snapshot(True, []), con)
    console_work.note_reload(console_work.BOOT)
    monkeypatch.setattr(console_work, "BOOT", "after-reload")
    (row,) = console_work.interrupted(con)
    assert row["boot"] == console_work.RESTARTED
    assert not (tmp_path / "reload.json").exists(), "read once"
    con.close()


def test_a_turn_the_reaper_cuts_off_offers_resume_like_a_quit(dbfile, monkeypatch):
    con = db.connect()
    _mark("t1", console_work.snapshot(True, [AGENT]), con)
    link = console_link.Link("t1")
    link.busy = lambda: True
    link.detached_at = 0.0
    monkeypatch.setattr(console_link, "links", {"t1": link})
    console_link.reap_once(console_link.DETACHED_MAX_S + 1)
    assert link.closed
    _mark("t1", None, con)
    rows = console_work.interrupted(con)
    assert [r["tab"] for r in rows] == ["t1"] and rows[0]["turn"] is True
    assert rows[0]["boot"] == console_work.REAPED == "reaped", "lib/interrupted.js cutWhy reads it"
    _mark("t1", console_work.snapshot(True, []), con)
    console_work.cut_off("t1", con)
    assert len(console_work.interrupted(con)) == 1
    assert console_work.dismiss("t1", con) is True
    con.close()


def test_a_working_tab_is_never_reaped_while_a_window_holds_it_or_inside_the_cap(dbfile, monkeypatch):
    con = db.connect()
    _mark("t3", console_work.snapshot(True, []), con)
    held, alone = console_link.Link("t3"), console_link.Link("t4")
    held.ws, held.detached_at = object(), None
    alone.detached_at = 0.0
    for link in (held, alone):
        link.busy = lambda: True
    monkeypatch.setattr(console_link, "links", {"t3": held, "t4": alone})
    console_link.reap_once(console_link.DETACHED_MAX_S - 1)
    assert not held.closed and not alone.closed
    console_link.reap_once(console_link.DETACHED_MAX_S * 10)
    assert not held.closed, "a tab with a window on it is never reaped, however long it works"
    assert alone.closed
    assert console_work.interrupted(con) == [], "t3's row is this boot's live work, not a cut-off"
    con.close()


def test_an_idle_tab_the_reaper_ends_leaves_no_resume(dbfile, monkeypatch):
    con = db.connect()
    link = console_link.Link("t2")
    link.detached_at = 0.0
    monkeypatch.setattr(console_link, "links", {"t2": link})
    console_link.reap_once(console_link.IDLE_GRACE_S + 1)
    assert link.closed and console_work.interrupted(con) == []
    con.close()


def test_the_link_records_turns_and_agents_as_they_happen():
    calls = []
    link = console_link.Link("t1")
    link.on_work = lambda: calls.append(link.turn is not None)
    link.begin_turn({"type": "replay_user", "text": "go"})
    link._record({"type": "text_delta", "text": "x"})           # not a work event
    link._record({"type": "agents", "items": []})
    link._record({"type": "result"})
    assert calls == [True, True, False]


def test_resume_text_and_console_frames():
    node = shutil.which("node")
    assert node, "node isn't on PATH; the resume-text and frame tests can't run"
    r = subprocess.run([node, "--test", "tests/interrupted.test.mjs", "tests/consoleFrames.test.mjs"], cwd=FRONTEND,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
