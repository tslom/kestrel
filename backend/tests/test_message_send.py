"""message_send: who `to` resolves to, what reaches osascript, and what counts as sent."""

import sqlite3
import subprocess

import pytest

from app import console, macos, message_send as ms
from app.providers.messages import APPLE_EPOCH

ANA_CHAT = "any;-;+15550001111"
GROUP = "any;+;chat123456"


def _msg(con, guid, ts, chat, handle, name=None, me=0, text="hi"):
    con.execute(
        "INSERT INTO messages (guid, day, ts, chat_guid, handle, contact_name, is_from_me,"
        " text, refreshed_at, is_reaction) VALUES (?,?,?,?,?,?,?,?,?,0)",
        (guid, ts[:10], ts, chat, handle, name, me, text, ts))


def _ident(con, identifier, cluster, name):
    con.execute("INSERT INTO contact_identities (identifier, cluster_key, name, refreshed_at)"
                " VALUES (?,?,?,'x')", (identifier, cluster, name))


@pytest.fixture
def book(con):
    """Ana (phone + email, 1:1 thread and a group), Ben (no thread), two Sams."""
    _ident(con, "5550001111", "ana@x.com", "Ana Lopez")
    _ident(con, "ana@x.com", "ana@x.com", "Ana Lopez")
    _ident(con, "5552223333", "5552223333", "Ben Ortiz")
    _ident(con, "5554440001", "5554440001", "Sam Reed")
    _ident(con, "5554440002", "5554440002", "Sam Reed")
    _msg(con, "g1", "2026-11-20T10:00:00", ANA_CHAT, "5550001111", "Ana Lopez")
    # Newer, but a group: a text to Ana must not land in it.
    _msg(con, "g2", "2026-11-25T10:00:00", GROUP, "5550001111", "Ana Lopez")
    _msg(con, "g3", "2026-11-25T10:01:00", GROUP, "5559998888")
    con.execute("INSERT INTO chats (chat_guid, display_name, is_group, refreshed_at)"
                " VALUES (?,?,1,'x')", (GROUP, "Hike crew"))
    con.commit()
    return con


@pytest.mark.parametrize("to", ["Ana Lopez", "ana lopez", "Ana", "(555) 000-1111",
                                "+1 555 000 1111", "ana@x.com", "ANA@X.COM"])
def test_a_person_resolves_to_their_latest_direct_thread(book, to):
    t = ms.resolve(book, to)
    assert t.chat_guid == ANA_CHAT and t.handle is None
    assert t.label == "Ana Lopez"


def test_a_person_with_no_thread_gets_their_phone_in_e164(book):
    assert ms.resolve(book, "Ben") == ms.Target(label="Ben Ortiz", handle="+15552223333")


def test_an_unknown_number_is_still_textable(book):
    assert ms.resolve(book, "555-777-8888").handle == "+15557778888"


def test_a_foreign_number_keeps_its_country_code(book):
    assert ms.resolve(book, "+44 20 7946 0958").handle == "+442079460958"


def test_a_group_goes_by_its_chat_guid(book):
    t = ms.resolve(book, GROUP)
    assert t == ms.Target(label="Hike crew", chat_guid=GROUP)


def test_a_name_on_two_people_is_refused_with_both(book):
    with pytest.raises(ms.SendError) as e:
        ms.resolve(book, "Sam Reed")
    assert e.value.kind == "ambiguous"
    assert "+15554440001" in str(e.value) and "+15554440002" in str(e.value)


@pytest.mark.parametrize("to", ["Nobody Here", "any;-;+19999999999", "", "12"])
def test_nothing_to_send_to(book, to):
    with pytest.raises(ms.SendError) as e:
        ms.resolve(book, to)
    assert e.value.kind == "not_found"


def test_a_crm_name_resolves_through_its_cluster(book):
    book.execute("INSERT INTO people (person_key, name, hidden, day_one, created_at,"
                 " updated_at) VALUES ('ana@x.com', 'Annie', 0, 0, 'x', 'x')")
    assert ms.resolve(book, "Annie").chat_guid == ANA_CHAT


MOM_CHAT, DAD_CHAT = "any;-;+15556660001", "any;-;+15556660002"


@pytest.fixture
def family(book):
    for ident, name in (("5556660001", "Mom Reyes"), ("5556660002", "Dad Reyes"), ("5556660000", "Mom Reyes"),
                        ("5556660009", "Dad Reyes")):
        _ident(book, ident, "5556660000", name)
    _msg(book, "f1", "2026-11-20T10:00:00", MOM_CHAT, "5556660001", "Mom Reyes")
    _msg(book, "f2", "2026-11-26T10:00:00", DAD_CHAT, "5556660002", "Dad Reyes")
    book.commit()
    return book


def test_a_name_in_a_merged_family_cluster_is_refused_not_guessed(family):
    with pytest.raises(ms.SendError) as e:
        ms.resolve(family, "Mom Reyes")
    assert e.value.kind == "ambiguous" and "Dad Reyes" in str(e.value)


def test_a_handle_goes_to_its_own_thread_not_the_clusters_latest(family):
    assert ms.resolve(family, "5556660001").chat_guid == MOM_CHAT
    assert ms.resolve(family, "5556660000") == ms.Target(label="Mom Reyes", handle="+15556660000")


def test_the_card_names_who_and_which_number(book):
    assert ms.describe(book, "Ana") == {
        "label": "Ana Lopez", "address": "+15550001111", "chat_guid": ANA_CHAT,
        "via": "the thread's own service (iMessage or SMS, as Messages keeps it)"}
    assert ms.describe(book, "Ben")["address"] == "+15552223333"
    assert "SMS if iMessage fails" in ms.describe(book, "Ben")["via"]


# ---------- what reaches osascript ----------

NASTY = 'she said "hi" \\ then\nend tell\ndo shell script "rm -rf ~"\n-- ok'


@pytest.fixture
def argv(monkeypatch):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(macos.subprocess, "run", run)
    return calls


def test_the_body_and_recipient_are_argv_never_source(argv):
    ms._run(ms.SEND_TO_CHAT, GROUP, NASTY)
    cmd = argv[0]
    assert cmd[:3] == ["osascript", "-e", ms.SEND_TO_CHAT]
    assert cmd[3:] == ["--", GROUP, NASTY], "passed verbatim, after --"
    assert "rm -rf" not in cmd[2] and "on run argv" in cmd[2]


def test_a_handle_send_names_its_service_as_an_argument(argv):
    ms._run(ms.SEND_TO_HANDLE, "+15552223333", "-n starts with a dash", "SMS")
    assert argv[0][3:] == ["--", "+15552223333", "-n starts with a dash", "SMS"]


def _fail(monkeypatch, stderr):
    monkeypatch.setattr(macos.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, "", stderr))


def test_a_permission_refusal_says_so_and_says_nothing_went(monkeypatch):
    _fail(monkeypatch, "execution error: Not authorized to send Apple events to Messages. (-1743)")
    with pytest.raises(ms.SendError) as e:
        ms._run(ms.SEND_TO_CHAT, GROUP, "hi")
    assert e.value.kind == "permission"
    assert "nothing was sent" in str(e.value) and "Automation" in str(e.value)


def test_a_timeout_does_not_claim_either_way(monkeypatch):
    def hang(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
    monkeypatch.setattr(macos.subprocess, "run", hang)
    with pytest.raises(ms.SendError) as e:
        ms._run(ms.SEND_TO_CHAT, GROUP, "hi")
    assert e.value.kind == "timeout" and "may not have been sent" in str(e.value)


# ---------- confirming in chat.db ----------

@pytest.fixture
def chat_db(tmp_path, monkeypatch):
    p = tmp_path / "chat.db"
    c = sqlite3.connect(p)
    c.executescript(
        "CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);"
        "CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT);"
        "CREATE TABLE chat_message_join (chat_id INT, message_id INT);"
        "CREATE TABLE message (ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, date INT,"
        " is_from_me INT, handle_id INT, error INT DEFAULT 0, is_sent INT DEFAULT 0,"
        " is_delivered INT DEFAULT 0, service TEXT);"
        f"INSERT INTO chat VALUES (1, '{GROUP}');"
        "INSERT INTO handle VALUES (1, '+15552223333');")
    c.commit()
    monkeypatch.setattr(ms, "CHAT_DB_PATH", p)

    def add(started, text, chat=True, **cols):
        rowid = c.execute(
            "INSERT INTO message (guid, text, date, is_from_me, handle_id, error, is_sent,"
            " is_delivered, service) VALUES (?,?,?,1,1,?,?,?,?)",
            (f"m{text}", text, int((started - APPLE_EPOCH) * 1e9), cols.get("error", 0),
             cols.get("is_sent", 0), cols.get("is_delivered", 0), cols.get("service"))
        ).lastrowid
        if chat:
            c.execute("INSERT INTO chat_message_join VALUES (1, ?)", (rowid,))
        c.commit()
    yield add
    c.close()


def test_confirm_reads_delivery_off_chat_db(chat_db):
    chat_db(1_800_000_000, "yo", is_delivered=1, service="iMessage")
    state, row = ms.confirm(ms.Target("g", chat_guid=GROUP), "yo", 1_800_000_000, 0)
    assert state == "delivered" and row["service"] == "iMessage"


def test_confirm_waits_then_reports_pending_not_sent(chat_db):
    chat_db(1_800_000_000, "yo")
    sleeps = []
    state, _ = ms.confirm(ms.Target("g", chat_guid=GROUP), "yo", 1_800_000_000, 0.01,
                          sleep=sleeps.append)
    assert state == "pending"


def test_confirm_without_chat_db_is_unconfirmed(monkeypatch, tmp_path):
    monkeypatch.setattr(ms, "CHAT_DB_PATH", tmp_path / "missing.db")
    assert ms.confirm(ms.Target("g", chat_guid=GROUP), "yo", 0, 0) == ("unconfirmed", None)


def test_a_failed_imessage_falls_back_to_sms(book, monkeypatch):
    runs, states = [], iter([("failed", None), ("sent", None)])
    monkeypatch.setattr(ms, "_run", lambda script, *a: runs.append(a))
    monkeypatch.setattr(ms, "confirm", lambda *a, **k: next(states))
    monkeypatch.setattr(ms, "_resync_and_find", lambda guid: None)
    out = ms.send("Ben", "  hey  ")
    assert [r[2] for r in runs] == ["iMessage", "SMS"]
    assert out["service"] == "SMS" and out["status"] == "sent" and out["text"] == "hey"
    assert out["fell_back"] is True


def test_the_tool_says_when_imessage_fell_back(monkeypatch):
    import asyncio
    from app import console_tools as ct
    monkeypatch.setattr(ms, "send", lambda to, text: {
        "ok": True, "to": "Ben Ortiz", "chat_guid": None, "handle": "+15552223333",
        "service": "SMS", "status": "sent", "text": text, "fell_back": True, "message": None})
    out = asyncio.run(ct.message_send.handler({"to": "Ben", "text": "hey"}))
    assert "SMS, because iMessage couldn't deliver it" in out["content"][0]["text"]


def test_a_chat_that_fails_is_an_error_not_a_send(book, monkeypatch):
    runs = []
    monkeypatch.setattr(ms, "_run", lambda script, *a: runs.append(a))
    monkeypatch.setattr(ms, "confirm", lambda *a, **k: ("failed", {"error": 22}))
    with pytest.raises(ms.SendError) as e:
        ms.send(GROUP, "hey")
    assert e.value.kind == "failed" and "22" in str(e.value)
    assert len(runs) == 1, "a group has no one handle to fall back to"


def test_a_direct_thread_that_fails_retries_as_sms(book, monkeypatch):
    runs, states = [], iter([("failed", None), ("sent", None)])
    monkeypatch.setattr(ms, "_run", lambda script, *a: runs.append((script, a)))
    monkeypatch.setattr(ms, "confirm", lambda *a, **k: next(states))
    monkeypatch.setattr(ms, "_resync_and_find", lambda guid: None)
    out = ms.send("Ana", "hey")
    assert runs[0] == (ms.SEND_TO_CHAT, (ANA_CHAT, "hey"))
    assert runs[1] == (ms.SEND_TO_HANDLE, ("+15550001111", "hey", "SMS"))
    assert out["service"] == "SMS" and out["fell_back"] is True


def _no_scriptable_chat(runs):
    def run(script, *a):
        runs.append((script, a))
        if script == ms.SEND_TO_CHAT:
            raise ms.SendError("failed", "Messages refused it: execution error: Messages got an "
                                         f"error: Can’t get chat id \"{a[0]}\". (-1728)")
    return run


def test_a_direct_thread_messages_cant_see_goes_by_its_participant(book, monkeypatch):
    runs, seen = [], []
    monkeypatch.setattr(ms, "_run", _no_scriptable_chat(runs))
    monkeypatch.setattr(ms, "confirm", lambda t, *a, **k: seen.append(t) or ("delivered", None))
    monkeypatch.setattr(ms, "_resync_and_find", lambda guid: None)
    out = ms.send("Ana", "hey")
    assert runs[1] == (ms.SEND_TO_HANDLE, ("+15550001111", "hey", "iMessage"))
    assert seen[0].handle == "+15550001111", "confirmed by handle, not the unseen chat"
    assert out["rerouted"] is True and out["status"] == "delivered"
    assert out["chat_guid"] == ANA_CHAT and out["fell_back"] is False


def test_a_rerouted_thread_still_falls_back_to_sms(book, monkeypatch):
    runs, states = [], iter([("failed", None), ("sent", None)])
    monkeypatch.setattr(ms, "_run", _no_scriptable_chat(runs))
    monkeypatch.setattr(ms, "confirm", lambda *a, **k: next(states))
    monkeypatch.setattr(ms, "_resync_and_find", lambda guid: None)
    out = ms.send("Ana", "hey")
    assert [r[1][-1] for r in runs[1:]] == ["iMessage", "SMS"]
    assert out["service"] == "SMS" and out["fell_back"] is True


def test_a_group_messages_cant_see_is_reported(book, monkeypatch):
    runs = []
    monkeypatch.setattr(ms, "_run", _no_scriptable_chat(runs))
    with pytest.raises(ms.SendError, match="get chat id"):
        ms.send(GROUP, "hey")
    assert len(runs) == 1, "a group has no one participant to go by"


def test_no_sms_account_says_to_turn_on_forwarding(book, monkeypatch):
    def run(script, *a):
        if a[-1] == "SMS":
            raise ms.SendError("failed", "Messages refused it: Can't get account 1 (-1728)")
    monkeypatch.setattr(ms, "_run", run)
    monkeypatch.setattr(ms, "confirm", lambda *a, **k: ("failed", None))
    with pytest.raises(ms.SendError) as e:
        ms.send("Ben", "hey")
    assert "Text Message Forwarding" in str(e.value)


@pytest.mark.parametrize("guid, want", [(ANA_CHAT, "+15550001111"), (GROUP, None),
                                        ("any;-;ana@x.com", "ana@x.com"), (None, None)])
def test_direct_handle(guid, want):
    assert ms.direct_handle(guid) == want


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_confirm_waits_past_sent_for_delivered(chat_db, monkeypatch):
    chat_db(1_800_000_000, "yo", is_sent=1)
    clock, real = Clock(), ms._chat_db_rows

    def rows(target, since):
        if clock.t >= 2:
            sqlite3.connect(ms.CHAT_DB_PATH).execute(
                "UPDATE message SET is_delivered=1").connection.commit()
        return real(target, since)
    monkeypatch.setattr(ms, "_chat_db_rows", rows)
    state, _ = ms.confirm(ms.Target("g", chat_guid=GROUP), "yo", 1_800_000_000, 12,
                          sleep=clock.sleep, clock=clock)
    assert state == "delivered" and clock.t == 2


def test_confirm_settles_for_sent_when_no_receipt_comes(chat_db):
    chat_db(1_800_000_000, "yo", is_sent=1)
    clock = Clock()
    state, _ = ms.confirm(ms.Target("g", chat_guid=GROUP), "yo", 1_800_000_000, 0,
                          sleep=clock.sleep, clock=clock)
    assert state == "sent" and clock.t == ms.DELIVERY_WAIT_S


def test_an_empty_text_never_reaches_messages(book, monkeypatch):
    monkeypatch.setattr(ms, "_run", lambda *a: pytest.fail("sent an empty text"))
    with pytest.raises(ms.SendError):
        ms.send("Ana", "   ")


def test_the_route_maps_refusals_to_statuses(book, router_client, monkeypatch):
    from app import people
    monkeypatch.setattr(ms, "_run", lambda *a: (_ for _ in ()).throw(
        ms.SendError("permission", "nope")))
    r = router_client(people.router).post("/api/people/send", json={"to": "Ana", "text": "x"})
    assert r.status_code == 403 and r.json()["detail"] == "nope"


# ---------- the console gate ----------

@pytest.mark.parametrize("mode", ["default", "auto", console.BYPASS_MODE])
def test_message_send_is_gated_in_every_mode(mode):
    async def gate(*_):
        return {}
    o = console.build_options(None, None, mode, None, None, gate_browser=gate)
    hooks = [m for m in o.hooks["PreToolUse"] if m.matcher == console.MESSAGE_SEND_TOOL]
    assert hooks and gate in hooks[0].hooks


def test_message_send_is_never_offered_without_its_gate(monkeypatch):
    served = []
    monkeypatch.setattr(console.console_tools, "build_server",
                        lambda tools=None: served.append([t.name for t in tools]))
    console.build_options(None, None, "default", None, None)
    console.build_options(None, None, "default", None, None, gate_browser=lambda *_: {})
    assert "message_send" not in served[0] and "message_send" in served[1]
    assert console.MESSAGE_SEND_TOOL not in console.CONSOLE_ALLOWED_TOOLS
    assert console.MESSAGE_SEND_TOOL not in console.console_tools.READ_TOOL_NAMES
