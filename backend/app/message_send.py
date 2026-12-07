"""Send a text through Messages.app: resolve `to`, hand it to AppleScript, confirm in chat.db.

Recipient and body reach AppleScript as argv (`macos.osascript`), never as source.
Design: DESIGN.md → `app/message_send.py`.
"""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass

from . import db, macos
from .config import CHAT_DB_PATH
from .providers import messages as messages_provider
from .providers.messages import APPLE_EPOCH, normalize_handle

TEXT_LIMIT = 4000
SEND_TIMEOUT_S = 30
CONFIRM_CHAT_S = 12
DELIVERY_WAIT_S = 6
CONFIRM_HANDLE_S = 20
AMBIGUOUS_SHOWN = 8

SEND_TO_CHAT = """
on run argv
    set theGuid to item 1 of argv
    set theText to item 2 of argv
    tell application "Messages"
        send theText to chat id theGuid
    end tell
end run
"""

SEND_TO_HANDLE = """
on run argv
    set theHandle to item 1 of argv
    set theText to item 2 of argv
    set theService to item 3 of argv
    tell application "Messages"
        if theService is "SMS" then
            set svc to 1st account whose service type = SMS
        else
            set svc to 1st account whose service type = iMessage
        end if
        send theText to participant theHandle of svc
    end tell
end run
"""

_PERMISSION = re.compile(r"-1743|-10004|not authori[sz]ed|not allowed to send apple events",
                         re.IGNORECASE)
_NO_SUCH_CHAT = re.compile(r"get chat id|-1728", re.IGNORECASE)
_PHONE_SHAPED = re.compile(r"^\+?[\d\s().-]{7,}$")


class SendError(Exception):
    """A send that didn't happen (or can't be confirmed); `kind` lets a route pick its status."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind   # empty | not_found | ambiguous | permission | timeout | failed


@dataclass(frozen=True)
class Target:
    label: str
    chat_guid: str | None = None   # an existing thread: Messages keeps its service
    handle: str | None = None      # no thread yet: iMessage, then SMS


# ---------- who ----------

def _cluster_ids(con, identifier: str) -> list[str]:
    rows = con.execute(
        "SELECT identifier FROM contact_identities WHERE cluster_key IN"
        " (SELECT cluster_key FROM contact_identities WHERE identifier=?)",
        (identifier,)).fetchall()
    return sorted({r["identifier"] for r in rows} | {identifier})


def _latest_direct_chat(con, ids: list[str]) -> str | None:
    marks = ",".join("?" * len(ids))
    row = con.execute(
        f"SELECT m.chat_guid FROM messages m LEFT JOIN chats c ON c.chat_guid=m.chat_guid"
        f" WHERE m.handle IN ({marks}) AND m.chat_guid IS NOT NULL"
        f" AND m.chat_guid NOT LIKE '%;+;%' AND COALESCE(c.is_group, 0)=0"
        f" ORDER BY m.ts DESC LIMIT 1", ids).fetchone()
    return row["chat_guid"] if row else None


def addressable(identifier: str) -> str:
    """A stored identifier as Messages wants it: 10-digit phones as +1 E.164."""
    if identifier.isdigit() and len(identifier) == 10:
        return f"+1{identifier}"
    return identifier


def _best_handle(ids: list[str]) -> str | None:
    phones = [i for i in ids if i.isdigit() and len(i) >= 10]
    emails = [i for i in ids if "@" in i]
    pick = (phones or emails or [None])[0]
    return addressable(pick) if pick else None


def _people_in(con, ids: list[str]) -> dict[str, list[str]]:
    marks = ",".join("?" * len(ids))
    out: dict[str, list[str]] = {}
    seen: dict[str, str] = {}
    for r in con.execute(f"SELECT identifier, name FROM contact_identities WHERE identifier IN ({marks})"
                         f" AND COALESCE(name, '')<>'' ORDER BY name, identifier", ids):
        key = " ".join(r["name"].split()).casefold()
        out.setdefault(seen.setdefault(key, r["name"]), []).append(r["identifier"])
    return out


def _one_person(con, ids: list[str]) -> None:
    people = _people_in(con, ids)
    if len(people) > 1:
        names = "; ".join(f"{n} ({', '.join(addressable(i) for i in h[:2])})"
                          for n, h in list(people.items())[:AMBIGUOUS_SHOWN])
        raise SendError("ambiguous", f"that contact shares a number or email with someone else: {names}."
                                     " Pass the exact number or email instead")


def _person_target(con, ids: list[str], label: str) -> Target:
    _one_person(con, ids)
    chat = _latest_direct_chat(con, ids)
    if chat:
        return Target(label=label, chat_guid=chat)
    handle = _best_handle(ids)
    if not handle:
        raise SendError("not_found", f"{label} has no phone number or email to text")
    return Target(label=label, handle=handle)


def _name_clusters(con, name: str, exact: bool) -> dict[str, str]:
    """{cluster_key: name} for contact cards (and CRM people) called `name`."""
    if exact:
        where, arg = "LOWER(name)=LOWER(?)", name
    else:
        where, arg = "name LIKE ? ESCAPE '\\'", db.like_contains(name)
    out = {r["cluster_key"]: r["name"] for r in con.execute(
        f"SELECT DISTINCT cluster_key, name FROM contact_identities WHERE {where}", (arg,))}
    for r in con.execute(f"SELECT person_key, name FROM people WHERE {where}", (arg,)):
        hit = con.execute("SELECT cluster_key FROM contact_identities WHERE identifier=?",
                          (r["person_key"],)).fetchone()
        out.setdefault(hit["cluster_key"] if hit else r["person_key"], r["name"])
    return out


def resolve(con, to: str) -> Target:
    """`to` (a chat guid, a phone or email, or a contact's name) -> where the text goes."""
    to = (to or "").strip()
    if not to:
        raise SendError("not_found", "say who it goes to")
    if ";" in to:
        from .people import conversations
        rows = conversations(con, {to})
        if not rows:
            raise SendError("not_found", f"no chat {to} in the messages cache")
        return Target(label=rows[0]["label"], chat_guid=to)
    if ("@" in to and " " not in to) or _PHONE_SHAPED.match(to):
        key = normalize_handle(to)
        if not key or ("@" not in key and len(key) < 10):
            raise SendError("not_found", f"{to!r} isn't a phone number or email")
        ids = _cluster_ids(con, key)
        name = con.execute("SELECT name FROM contact_identities WHERE identifier=?",
                           (key,)).fetchone()
        label = (name and name["name"]) or to
        own = _latest_direct_chat(con, [key])
        if own:
            return Target(label=label, chat_guid=own)
        if len(_people_in(con, ids)) > 1:
            ids = [key]
        target = _person_target(con, ids, label)
        # A foreign number keeps its own country code; only a bare 10 digits gets +1.
        if target.handle and "@" not in to and to.startswith("+") and not to.startswith("+1"):
            return Target(label=target.label, handle="+" + re.sub(r"\D", "", to))
        return target
    clusters = _name_clusters(con, to, exact=True) or _name_clusters(con, to, exact=False)
    if not clusters:
        raise SendError("not_found", f"no contact named {to!r}")
    if len(clusters) > 1:
        shown = sorted(clusters.items(), key=lambda kv: kv[1] or "")[:AMBIGUOUS_SHOWN]
        names = "; ".join(f"{n} ({_best_handle(_cluster_ids(con, k)) or k})" for k, n in shown)
        raise SendError("ambiguous", f"{len(clusters)} contacts match {to!r}: {names}."
                                     " Pass the number or email instead")
    key, name = next(iter(clusters.items()))
    return _person_target(con, _cluster_ids(con, key), name or to)


def describe(con, to: str) -> dict:
    target = resolve(con, to)
    if target.handle:
        return {"label": target.label, "address": target.handle,
                "via": "iMessage, or SMS if iMessage fails"}
    rows = con.execute("SELECT DISTINCT handle FROM messages WHERE chat_guid=? AND is_from_me=0"
                       " AND COALESCE(handle, '')<>'' ORDER BY handle LIMIT 6",
                       (target.chat_guid,)).fetchall()
    who = [addressable(r["handle"]) for r in rows] or [target.chat_guid]
    return {"label": target.label, "address": ", ".join(who), "chat_guid": target.chat_guid,
            "via": "the thread's own service (iMessage or SMS, as Messages keeps it)"}


# ---------- send ----------

def _run(script: str, *args: str) -> None:
    try:
        macos.osascript(script, *args, timeout=SEND_TIMEOUT_S, error=RuntimeError)
    except RuntimeError as e:
        msg = str(e)
        if _PERMISSION.search(msg):
            raise SendError("permission", (
                "macOS hasn't let Kestrel control Messages, so nothing was sent. Allow it in "
                "System Settings → Privacy & Security → Automation (Messages under the app "
                f"running the backend), then try again. [{msg}]")) from e
        if "TimeoutExpired" in msg or "timed out" in msg:
            raise SendError("timeout", (
                "Messages didn't answer in time; macOS may be showing a permission prompt. "
                "It may not have been sent, so check Messages before retrying.")) from e
        raise SendError("failed", f"Messages refused it: {msg}") from e


def _chat_db_rows(target: Target, since_ns: int) -> list[sqlite3.Row] | None:
    """Our outgoing rows since `since_ns`, newest first; None when chat.db is unreadable."""
    if target.chat_guid:
        join = ("JOIN chat_message_join cmj ON cmj.message_id=m.ROWID"
                " JOIN chat c ON c.ROWID=cmj.chat_id WHERE c.guid=?")
        key = target.chat_guid
    else:
        join, key = "JOIN handle h ON h.ROWID=m.handle_id WHERE h.id=?", target.handle
    try:
        con = sqlite3.connect(f"file:{CHAT_DB_PATH}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            return con.execute(
                f"SELECT m.* FROM message m {join} AND m.is_from_me=1 AND m.date>=?"
                f" ORDER BY m.date DESC LIMIT 5", (key, since_ns)).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return None


def _state(row: sqlite3.Row) -> str:
    keys = row.keys()
    if "error" in keys and row["error"]:
        return "failed"
    if "is_delivered" in keys and row["is_delivered"]:
        return "delivered"
    if "is_sent" in keys and row["is_sent"]:
        return "sent"
    return "pending"


def confirm(target: Target, text: str, started: float, wait: float,
            sleep=time.sleep, clock=time.monotonic) -> tuple[str, sqlite3.Row | None]:
    """Poll chat.db for the row just sent: (delivered|sent|failed|pending|unconfirmed, row)."""
    since_ns = int((started - 2 - APPLE_EPOCH) * 1e9)
    deadline = clock() + wait
    sent_at = None
    while True:
        rows = _chat_db_rows(target, since_ns)
        if rows is None:
            return "unconfirmed", None
        row = next((r for r in rows if (r["text"] or "") == text), rows[0] if rows else None)
        state = _state(row) if row is not None else None
        if state in ("delivered", "failed"):
            return state, row
        now = clock()
        if state == "sent":
            sent_at = sent_at if sent_at is not None else now
            if now - sent_at >= DELIVERY_WAIT_S:
                return "sent", row
        elif now >= deadline:
            return state or "unconfirmed", row
        sleep(1)


def _resync_and_find(guid: str | None) -> dict | None:
    """Pull the new row into app.db now rather than at the next poll, and return it."""
    try:
        messages_provider.refresh()
    except Exception as e:  # the send already happened; a stale thread must not fail it
        print(f"[message_send] re-sync after send failed: {e!r}")
    if not guid:
        return None
    with db.session() as con:
        r = con.execute("SELECT guid, ts, chat_guid, handle, is_from_me, text FROM messages"
                        " WHERE guid=?", (guid,)).fetchone()
    return dict(r) if r else None


def direct_handle(chat_guid: str | None) -> str | None:
    """The other person's handle in a 1:1 chat guid (`any;-;+1555…`); None for a group."""
    if not chat_guid or ";-;" not in chat_guid:
        return None
    return chat_guid.split(";-;", 1)[1] or None


def _send_sms(handle: str, text: str) -> tuple[str, sqlite3.Row | None]:
    try:
        _run(SEND_TO_HANDLE, handle, text, "SMS")
    except SendError as e:
        if e.kind == "failed" and "account" in str(e).lower():
            raise SendError("failed", (
                "iMessage failed and this Mac has no SMS account to fall back on. Turn on "
                "iPhone Settings > Messages > Text Message Forwarding for this Mac.")) from e
        raise
    return confirm(Target(label=handle, handle=handle), text, time.time(), CONFIRM_HANDLE_S)


def send(to: str, text: str) -> dict:
    """Send `text` to `to` (see resolve). Raises SendError unless Messages took it."""
    text = (text or "").strip()
    if not text:
        raise SendError("empty", "the text is empty")
    if len(text) > TEXT_LIMIT:
        raise SendError("empty", f"that's {len(text)} characters; the limit is {TEXT_LIMIT}")
    with db.session() as con:
        target = resolve(con, to)
    started = time.time()
    service, fell_back, rerouted = None, False, False
    sent_to = target
    if target.chat_guid:
        try:
            _run(SEND_TO_CHAT, target.chat_guid, text)
        except SendError as e:
            handle = direct_handle(target.chat_guid)
            if not (handle and _NO_SUCH_CHAT.search(str(e))):
                raise
            rerouted, service = True, "iMessage"
            sent_to = Target(label=target.label, handle=handle)
            _run(SEND_TO_HANDLE, handle, text, service)
        state, row = confirm(sent_to, text, started,
                             CONFIRM_HANDLE_S if rerouted else CONFIRM_CHAT_S)
    else:
        service = "iMessage"
        _run(SEND_TO_HANDLE, target.handle, text, service)
        state, row = confirm(target, text, started, CONFIRM_HANDLE_S)
    sms_to = target.handle or direct_handle(target.chat_guid)
    if state == "failed" and sms_to:
        service, fell_back = "SMS", True
        state, row = _send_sms(sms_to, text)
    if state == "failed":
        code = row["error"] if row is not None else "?"
        raise SendError("failed", f"Messages couldn't deliver it to {target.label}"
                                  f" (error {code}); it shows as failed in Messages")
    if row is not None and "service" in row.keys() and row["service"]:
        service = row["service"]
    return {"ok": True, "to": target.label, "chat_guid": target.chat_guid,
            "handle": target.handle, "service": service, "status": state, "text": text,
            "fell_back": fell_back, "rerouted": rerouted,
            "message": _resync_and_find(row["guid"] if row is not None else None)}
