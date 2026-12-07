"""The phone door: answer a waiting card from the phone.

The one exception to localhost-only: a second server on 127.0.0.1:8791 (what
`tailscale serve` points at), never routes on :8788. Its whole route list is
`DOOR_ROUTES` (held by test_phone.py). Two keys: the owner's tailnet login and a
paired device token. Off until switched on. Design: DESIGN.md → The phone door.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import os
import secrets
import shutil
import socket
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import console_explain, console_link, console_queue, db, notify, phone_passkey, sessions, webpush

HOST = "127.0.0.1"          # never anything else: Tailscale Serve reaches loopback
PORT = int(os.environ.get("PHONE_DOOR_PORT", "8791"))
SERVE_HTTPS_PORT = 8443     # the tailnet side: https://<machine>.<tailnet>.ts.net:8443
PAGE = Path(__file__).parent / "phone_page"

SCOPES = ("status", "approve", "reply")
PAIRED_SCOPES = ("status", "approve")
PLAN_CHARS = 8000
SHOWN_CALLS = 5
ASKS_NEVER = ("bypassPermissions", "acceptEdits")
PHONE_MARK = "(sent from the phone) "
LAST_TEXT_CHARS = 600
REPLY_MAX = 4000
PAIR_SECONDS = 600
PAIR_TRIES = 5
PUSH_AFTER_S = 20.0         # a card answered at the desk within this never pushes
WATCH_EVERY_S = 4.0
PUSH_RETRY_S = 60.0
SETTLE_S = 10.0
TOKEN_DAYS = 14
TOKEN_REFRESH_HOURS = 24
ANSWER_MINUTES = 30
VIEW_S = 120
TOKEN_HEADER = "X-Kestrel-Token"
REPLY_HOURS = 12
DETAIL_CHARS = 300
EVIDENCE_CHARS = 1500
COMMAND_CHARS = 2000
EVENTS_KEPT = 500
VAPID_SUBJECT = os.environ.get("PHONE_VAPID_SUBJECT", "mailto:kestrel@example.com")

_TAILSCALE_APP = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


# ---------- what's stored (app.db: phone_state, phone_devices, phone_events) ----------

def _get(key: str, con=None) -> str | None:
    with db.borrow(con) as con:
        r = con.execute("SELECT value FROM phone_state WHERE key = ?", (key,)).fetchone()
    return r["value"] if r else None


def _set(key: str, value: str | None) -> None:
    with db.session() as con, con:
        if value is None:
            con.execute("DELETE FROM phone_state WHERE key = ?", (key,))
        else:
            con.execute("INSERT INTO phone_state (key, value) VALUES (?, ?)"
                        " ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def log(kind: str, detail: str = "", device: int | None = None) -> None:
    """The door's record; without it a phone that went quiet looks like a day with no cards."""
    with db.session() as con, con:
        con.execute("INSERT INTO phone_events (at, kind, detail, device_id) VALUES (?,?,?,?)",
                    (_now(), kind, detail[:300], device))
        con.execute("DELETE FROM phone_events WHERE id <= (SELECT MAX(id) FROM phone_events) - ?",
                    (EVENTS_KEPT,))


def enabled() -> bool:
    return _get("enabled") == "1"


def owner() -> str:
    return (_get("owner_login") or "").strip().lower()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def vapid_keys() -> tuple[str, str]:
    """The server's push key pair, made on first use. The private half stays
    in app.db and is never in a response."""
    private, public = _get("vapid_private"), _get("vapid_public")
    if not (private and public):
        private, public = webpush.new_keypair()
        _set("vapid_private", private)
        _set("vapid_public", public)
    return private, public


def _ago(days: float = 0.0, hours: float = 0.0, seconds: float = 0.0) -> str:
    return (datetime.now() - timedelta(days=days, hours=hours, seconds=seconds)).isoformat(timespec="seconds")


def _reply_until(device_id: int) -> str | None:
    on = _get(f"reply_on:{device_id}")
    return (datetime.fromisoformat(on) + timedelta(hours=REPLY_HOURS)).isoformat(timespec="seconds") if on else None


def expire() -> None:
    """Review F4: a token TOKEN_DAYS old unpairs its phone; typed replies lapse REPLY_HOURS after switch-on."""
    idle, now = _ago(days=TOKEN_DAYS), _now()
    with db.session() as con:
        rows = con.execute("SELECT id, scopes, COALESCE(token_at, last_seen_at, created_at) AS issued"
                           " FROM phone_devices WHERE revoked_at IS NULL").fetchall()
    for r in rows:
        if r["issued"] < idle:
            revoke(r["id"], kind="expired")
        elif "reply" in r["scopes"].split(",") and (_reply_until(r["id"]) or "") <= now:
            set_reply(r["id"], False, kind="reply-lapsed")


def devices() -> list[dict]:
    expire()
    with db.session() as con:
        rows = con.execute(
            "SELECT id, name, scopes, created_at, last_seen_at, push IS NOT NULL AS push,"
            " COALESCE(token_at, created_at) AS token_at"
            " FROM phone_devices WHERE revoked_at IS NULL ORDER BY id").fetchall()
    return [{**{k: r[k] for k in ("id", "name", "created_at", "last_seen_at")}, "push": bool(r["push"]),
             "scopes": r["scopes"].split(","),
             "pair_again_after": (datetime.fromisoformat(r["token_at"])
                                  + timedelta(days=TOKEN_DAYS)).isoformat(timespec="seconds"),
             "reply_until": _reply_until(r["id"]) if "reply" in r["scopes"].split(",") else None,
             "faceid": phone_passkey.status(r["id"])}
            for r in rows]


def revoke(device_id: int, kind: str = "revoked") -> None:
    with db.session() as con, con:
        con.execute("UPDATE phone_devices SET revoked_at = ?, push = NULL, next_hash = NULL"
                    " WHERE id = ? AND revoked_at IS NULL", (_now(), device_id))
    _set(f"reply_on:{device_id}", None)
    phone_passkey.forget(device_id)
    log(kind, device=device_id)


# ---------- pairing ----------

# One code at a time, in memory: a restart voids it, which is the safe way round.
_pair: dict[str, Any] = {}


def new_pair_code() -> str:
    code = f"{secrets.randbelow(10 ** 8):08d}"
    _pair.clear()
    _pair.update(hash=_hash(code), expires=time.monotonic() + PAIR_SECONDS, tries=0)
    return code


def redeem(code: str, name: str) -> str:
    """Trade a live pairing code for a device token. The code is spent either
    way: by use, by time, or by too many wrong guesses."""
    digits = "".join(c for c in str(code) if c.isdigit())
    if not _pair or time.monotonic() > _pair["expires"]:
        _pair.clear()
        raise HTTPException(403, "no pairing code is live; make one in Kestrel's Settings")
    if not hmac.compare_digest(_hash(digits), _pair["hash"]):
        _pair["tries"] += 1
        if _pair["tries"] >= PAIR_TRIES:
            _pair.clear()
            log("pair-voided", "too many wrong codes")
        raise HTTPException(403, "that code isn't right")
    _pair.clear()
    token = secrets.token_urlsafe(32)
    with db.session() as con, con:
        cur = con.execute(
            "INSERT INTO phone_devices (name, token_hash, scopes, created_at, token_at) VALUES (?,?,?,?,?)",
            (" ".join(str(name or "").split())[:40] or "Phone", _hash(token),
             ",".join(PAIRED_SCOPES), _now(), _now()))
    log("paired", device=cur.lastrowid)
    return token


# ---------- the cards ----------

def _tab_label(tab: str) -> str:
    with db.session() as con:
        r = con.execute("SELECT label, profile FROM console_sessions WHERE tab = ?"
                        " ORDER BY last_at DESC LIMIT 1", (tab,)).fetchone()
    if r and r["label"]:
        return " ".join(r["label"].split())[:60]
    return f"{(r['profile'] if r and r['profile'] else 'A')} tab".capitalize()


def _short(text: Any, n: int = DETAIL_CHARS) -> str:
    return " ".join(str(text or "").split())[:n]


def _question_cards(m: dict) -> list[dict]:
    return [{"question": str(q.get("question") or ""), "header": str(q.get("header") or ""),
             "multiSelect": bool(q.get("multiSelect")),
             "options": [{"label": str(o.get("label") or ""), "description": str(o.get("description") or "")}
                         for o in q.get("options") or [] if isinstance(o, dict)]}
            for q in m.get("questions") or [] if isinstance(q, dict)]


def open_cards() -> list[dict]:
    """Every card still waiting across the live tabs: a permission, a plan or a question."""
    out = []
    for tab, link in list(console_link.links.items()):
        for m in link.turn or []:
            rid, kind = m.get("request_id"), m.get("type")
            if not rid or kind not in ("permission_request", "question_request") or not link.open_request(rid):
                continue
            asked = link.asked_at.get(rid, time.time())
            base = {"id": rid, "tab": tab, "title": _tab_label(tab), "count": 1, "why": "", "warning": "",
                    "answer_by": datetime.fromtimestamp(asked + ANSWER_MINUTES * 60).isoformat(timespec="seconds")}
            if kind == "question_request":
                qs = _question_cards(m)
                out.append({**base, "kind": "question", "tool": "AskUserQuestion", "questions": qs,
                            "detail": _short(qs[0]["question"] if qs else "")})
                continue
            if m.get("plan"):
                plan = str(m["plan"])
                out.append({**base, "kind": "plan", "tool": "ExitPlanMode", "detail": "Plan ready: start executing?",
                            "plan": plan[:PLAN_CHARS], "clipped": len(plan) > PLAN_CHARS})
                continue
            seen = [_evidence(p, m.get("input")) for p in (m.get("preview") or [{}])[:SHOWN_CALLS]]
            first = (m.get("preview") or [{}])[0] or {}
            whole = bool(first.get("shape")) and len(str(first.get("title") or "")) <= COMMAND_CHARS
            if whole:
                seen[0] = (*seen[0][:2], False)
            count = len(m.get("inputs") or []) or 1
            out.append({**base, "kind": "permission",
                        "tool": str(m.get("tool") or "").removeprefix("mcp__vault__"),
                        "detail": seen[0][0], "said": seen[0][1], "items": [s[0] for s in seen[1:]],
                        "count": count, "clipped": any(s[2] for s in seen) or count > len(seen),
                        "why": _short(m.get("why")),
                        "warning": _short(m.get("guard") or m.get("danger"), 200),
                        "shape": first.get("shape") if whole else None,
                        "explain": console_explain.cached(rid)})
    return out


def _evidence(preview: dict | None, raw: Any) -> tuple[str, str, bool]:
    """(what the call does, Claude's words for it, whether it was cut): the evidence leads, not Claude's account."""
    p = preview or {}
    if p.get("evidence"):
        full = str(p["evidence"])
        return _short(full, EVIDENCE_CHARS), "", len(full) > EVIDENCE_CHARS
    full = str(p.get("title") or p.get("lead") or sessions.tool_detail(raw or {}) or "")
    lead = str(p.get("lead") or "") if p.get("title") else ""
    return _short(full), _short(lead), len(" ".join(full.split())) > DETAIL_CHARS


def _checked_answers(card: dict, answers: dict, can_type: bool, device_id: int | None = None) -> dict:
    """Answers keyed by question text: an option's label, or typed text only with `reply`."""
    by_text = {q["question"]: q for q in card["questions"]}
    out: dict[str, Any] = {}
    for text, picked in answers.items():
        q = by_text.get(text)
        if q is None:
            raise HTTPException(422, "that question isn't on this card")
        vals = [v for v in (str(p).strip()[:REPLY_MAX] for p in (picked if isinstance(picked, list) else [picked])) if v]
        if not vals:
            continue
        if len(vals) > 1 and not q["multiSelect"]:
            raise HTTPException(422, "that question takes one answer")
        if any(v not in {o["label"] for o in q["options"]} for v in vals):
            if not can_type:
                raise HTTPException(403, "this phone can't send typed answers (Settings → Phone → Messages)")
            phone_passkey.require(device_id)
        out[text] = vals if q["multiSelect"] else vals[0]
    if not out:
        raise HTTPException(422, "pick an answer first")
    return out


def _fresh_view(seen: str | None) -> None:
    if not seen or seen < _ago(seconds=VIEW_S):
        raise HTTPException(412, "this page was out of date, so nothing was sent; look again and retry")


async def answer(card_id: str, allow: bool | None, device: dict, reason: str = "",
                 answers: dict | None = None, seen: str | None = None) -> None:
    """Put the phone's answer where the desk's would go (the tab's inbox); a card no longer open is a 409."""
    card = next((c for c in open_cards() if c["id"] == card_id), None)
    link = console_link.links.get(card["tab"]) if card else None
    if card is None or link is None:
        raise HTTPException(409, "that card isn't waiting any more")
    if card["answer_by"] < _now():
        raise HTTPException(410, f"this card has waited over {ANSWER_MINUTES} minutes: answer it at the desk")
    _fresh_view(seen)
    can_type = "reply" in device["scopes"]
    if card["kind"] == "question":
        picked = _checked_answers(card, answers or {}, can_type, device["id"])
        await _settle(link, {"type": "question", "request_id": card_id, "answers": picked, "by": "phone"})
        return log("answered", f"a question in {card['title']}", device["id"])
    if allow is None:
        raise HTTPException(422, "allow or deny")
    if allow and card.get("clipped"):
        raise HTTPException(409, "part of this isn't shown on the phone: allow it at the desk")
    reason = " ".join(str(reason or "").split())[:REPLY_MAX]
    if reason and not allow and not can_type:
        raise HTTPException(403, "this phone can't send typed text (Settings → Phone → Messages)")
    if reason and not allow:
        phone_passkey.require(device["id"])
    default = "Keep planning; answered from the phone." if card["kind"] == "plan" else "Denied from the phone."
    await _settle(link, {
        "type": "permission", "request_id": card_id, "allow": bool(allow), "always": False,
        "reason": None if allow else (reason or default), "by": "phone"})
    log("allowed" if allow else "denied", f"{card['tool']} in {card['title']}", device["id"])


async def _settle(link, frame: dict) -> None:
    outcome = link.expect(frame["request_id"])
    link.inbox.put_nowait(json.dumps(frame))
    try:
        won, winner = await asyncio.wait_for(outcome, SETTLE_S)
    except TimeoutError:
        link.outcomes.pop(frame["request_id"], None)
        raise HTTPException(504, "the tab didn't confirm it took the answer; check the desk")
    if not won:
        raise HTTPException(409, _lost_to(winner))


def _lost_to(winner: Any) -> str:
    if isinstance(winner, dict) and "allow" in winner:
        return f"the desk {'allowed' if winner['allow'] else 'denied'} it first"
    if winner is None:
        return "that card closed before your answer landed"
    return "the desk answered it first"


def _asks(link) -> bool:
    mode = ((getattr(link, "sticky", None) or {}).get("mode") or {}).get("mode")
    return bool(mode) and mode not in ASKS_NEVER


def live_tabs() -> list[dict]:
    """The tabs open on the Mac a phone with `reply` can write to, with the end of what each last said."""
    out = []
    for tab, link in list(console_link.links.items()):
        if not link.key or link.closed:
            continue
        said = (link.last_text or "").strip()
        out.append({"tab": tab, "title": _tab_label(tab), "working": link.turn is not None, "asks": _asks(link),
                    "held": console_queue.count(tab),
                    "said": ("…" + said[-LAST_TEXT_CHARS:]) if len(said) > LAST_TEXT_CHARS else said})
    return out


async def reply(tab: str, text: str, device: int, seen: str | None = None) -> dict:
    """A follow-up via the held queue, never `typed` (no hand-off unlock), only to a tab that still cards writes."""
    link = console_link.links.get(tab)
    text = str(text or "").strip()[:REPLY_MAX]
    if link is None or link.closed or not link.key:
        raise HTTPException(409, "that tab isn't open on the Mac any more")
    _fresh_view(seen)
    if not text:
        raise HTTPException(422, "write something first")
    if text[0] in "/!":
        raise HTTPException(422, "a command or a shell line can only be typed at the desk")
    if not _asks(link):
        raise HTTPException(409, "this tab acts without asking, so it only takes messages at the desk")
    phone_passkey.require(device)
    if await asyncio.to_thread(console_queue.add, link.key, {"text": PHONE_MARK + text, "phone": True}) is None:
        raise HTTPException(409, f"that tab already holds {console_queue.MAX_HELD} messages")
    await link.send_json({"type": "held", "items": await asyncio.to_thread(console_queue.items, link.key)})
    busy = link.turn is not None
    link.inbox.put_nowait(json.dumps({"type": "held_next"}))
    log("replied", _tab_label(tab), device)
    return {"ok": True, "held": busy}


def health() -> dict:
    """The Sources row: each hop the phone needs, worst first, so a missing one isn't a quiet day."""
    row = {"name": "phone"}
    if not enabled():
        return {**row, "state": "off", "detail": "phone access is off (Settings → Phone)"}
    if not listening():
        return {**row, "state": "broken", "detail": f"the door isn't open: {_bind_error or 'starting'}"}
    ts, devs = tailscale(), devices()
    with db.session() as con:
        last = con.execute("SELECT kind, detail FROM phone_events WHERE kind IN ('pushed', 'push-failed')"
                           " ORDER BY id DESC LIMIT 1").fetchone()
        seen = con.execute("SELECT MAX(last_seen_at) FROM phone_devices WHERE revoked_at IS NULL").fetchone()[0]
    why = ("Tailscale isn't connected on this Mac" if not ts.get("online")
           else "Tailscale Serve doesn't point at the door" if not ts.get("served")
           else "no phone is paired" if not devs
           else f"the last notification failed: {last['detail']}" if last and last["kind"] == "push-failed"
           else None)
    if why:
        return {**row, "state": "stale", "detail": why}
    from .providers.heartbeat import since
    return {**row, "state": "ok", "detail": f"{len(devs)} paired, last contact {since(seen) or 'never'}, "
                                            f"notifications {'on' if any(d['push'] for d in devs) else 'off'}"}


# ---------- the push ----------

def push_all(payload: dict) -> dict:
    """Send one notification to every paired device that subscribed; a subscription that can't be encrypted to is dropped."""
    private, public = vapid_keys()
    with db.session() as con:
        rows = con.execute("SELECT id, push FROM phone_devices"
                           " WHERE revoked_at IS NULL AND push IS NOT NULL").fetchall()
    out = {"sent": 0, "failed": 0, "errors": []}
    for r in rows:
        try:
            webpush.send(json.loads(r["push"]), payload, private_b64=private,
                         public_b64=public, subject=VAPID_SUBJECT)
            out["sent"] += 1
        except (webpush.PushError, ValueError, TypeError, KeyError) as e:
            out["failed"] += 1
            out["errors"].append(str(e))
            if not isinstance(e, webpush.PushError) or e.gone:
                with db.session() as con, con:
                    con.execute("UPDATE phone_devices SET push = NULL WHERE id = ?", (r["id"],))
            log("push-failed", str(e), r["id"])
    return out


_first_seen: dict[str, float] = {}
_pushed: set[str] = set()
_retry_at: dict[str, float] = {}


async def watch_once(now: float | None = None) -> int:
    """Push once per card that waited PUSH_AFTER_S with nobody at the desk; it names the tab, never the card."""
    now = time.monotonic() if now is None else now
    cards = open_cards()
    live = {c["id"] for c in cards}
    for gone in set(_first_seen) - live:
        _first_seen.pop(gone, None)
        _pushed.discard(gone)
        _retry_at.pop(gone, None)
    due = [c for c in cards
           if c["id"] not in _pushed and now >= _retry_at.get(c["id"], 0.0)
           and now - _first_seen.setdefault(c["id"], now) >= PUSH_AFTER_S]
    if not due or await asyncio.to_thread(notify.at_desk):
        return 0
    sent = 0
    for c in due:
        got = await asyncio.to_thread(push_all, {
            "title": "Kestrel", "body": f"{c['title']} needs an answer",
            "url": f"/#card={c['id']}", "tag": c["id"]})
        if got["sent"]:
            _pushed.add(c["id"])
            sent += 1
            log("pushed", c["title"])
        else:
            _retry_at[c["id"]] = now + PUSH_RETRY_S
    return sent


# ---------- the door ----------

door = FastAPI(title="Kestrel phone door", docs_url=None, redoc_url=None, openapi_url=None)

# Everything a phone can ask for. test_phone.py holds the app to this list,
# so a route added here by habit fails a test instead of opening something.
DOOR_ROUTES = {
    ("GET", "/"), ("GET", "/app.js"), ("GET", "/app.css"), ("GET", "/sw.js"),
    ("GET", "/manifest.webmanifest"), ("GET", "/icon.png"),
    ("POST", "/api/pair"), ("GET", "/api/status"), ("POST", "/api/cards/{card_id}"),
    ("POST", "/api/tabs/{tab}/reply"),
    ("GET", "/api/push/key"), ("POST", "/api/push/subscribe"),
    ("POST", "/api/passkey/options"), ("POST", "/api/passkey/register"), ("POST", "/api/passkey/verify"),
}
_STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
           "/app.js": ("app.js", "text/javascript; charset=utf-8"),
           "/app.css": ("app.css", "text/css; charset=utf-8"),
           "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
           "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
           "/icon.png": ("icon.png", "image/png")}
_HEADERS = [
    (b"content-security-policy",
     b"default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"cache-control", b"no-store"),
]


def host_ok(host: str | None) -> bool:
    """Addressed to this machine's tailnet name, or to loopback (Serve's own
    hop, and tests). Anything else is a rebinding page."""
    name = (host or "").rsplit(":", 1)[0].lower()
    return name in ("127.0.0.1", "localhost", "testserver") or name.endswith(".ts.net")


class DoorGuard:
    """Outermost, pure ASGI. Before any route runs: the request is addressed
    to us, carries the owner's tailnet login, and (if it changes anything)
    comes from our own page as JSON. Sockets are refused outright."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return await send({"type": "websocket.close", "code": 1008})
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        host, who = headers.get("host"), owner()
        bad = None
        if not host_ok(host):
            bad = "host not allowed"
        elif not who:
            bad = "no owner set: finish Settings > Phone on the Mac"
        elif headers.get("tailscale-user-login", "").strip().lower() != who:
            bad = "not the owner's tailnet login"
        elif scope["method"] not in ("GET", "HEAD"):
            origin = headers.get("origin")
            if origin is not None and origin not in (f"https://{host}", f"http://{host}"):
                bad = "origin not allowed"
            elif not headers.get("content-type", "").startswith("application/json"):
                bad = "json only"
        if bad:
            await send({"type": "http.response.start", "status": 403,
                        "headers": [(b"content-type", b"text/plain"), *_HEADERS]})
            return await send({"type": "http.response.body", "body": bad.encode()})

        async def with_headers(message):
            if message["type"] == "http.response.start":
                have = {k for k, _ in message.get("headers", [])}
                message["headers"] = [*message.get("headers", []),
                                      *(h for h in _HEADERS if h[0] not in have)]
            await send(message)
        await self.app(scope, receive, with_headers)


door.add_middleware(DoorGuard)


def _token_key() -> bytes:
    key = _get("token_key")
    if not key:
        key = secrets.token_hex(32)
        _set("token_key", key)
    return bytes.fromhex(key)


def device(request: Request, response: Response) -> dict:
    """The paired device a request's bearer token belongs to; an old token gets its successor in TOKEN_HEADER."""
    kind, _, token = request.headers.get("authorization", "").partition(" ")
    if kind.lower() != "bearer" or not token:
        raise HTTPException(401, "pair this phone first")
    expire()
    h, now, key = _hash(token), _now(), _token_key()
    with db.session() as con, con:
        r = con.execute("SELECT id, scopes, token_hash = ? AS current, token_at FROM phone_devices"
                        " WHERE (token_hash = ? OR next_hash = ?) AND revoked_at IS NULL", (h, h, h)).fetchone()
        if r is None:
            raise HTTPException(401, "this phone isn't paired any more")
        if not r["current"]:
            con.execute("UPDATE phone_devices SET token_hash = next_hash, next_hash = NULL, token_at = ?"
                        " WHERE id = ?", (now, r["id"]))
        elif (r["token_at"] or "") < _ago(hours=TOKEN_REFRESH_HOURS):
            fresh = hmac.new(key, token.encode(), hashlib.sha256).hexdigest()
            con.execute("UPDATE phone_devices SET next_hash = ? WHERE id = ?", (_hash(fresh), r["id"]))
            response.headers[TOKEN_HEADER] = fresh
        con.execute("UPDATE phone_devices SET last_seen_at = ? WHERE id = ?", (now, r["id"]))
    return {"id": r["id"], "scopes": set(r["scopes"].split(","))}


def scoped(scope: str):
    def check(dev: dict = Depends(device)) -> dict:
        if scope not in dev["scopes"]:
            raise HTTPException(403, f"this phone can't {scope}")
        return dev
    return check


def _static(path: str):
    name, media = _STATIC[path]

    def serve() -> FileResponse:
        # The service worker and its shell must revalidate, or a fixed page
        # never reaches a phone that cached the broken one.
        return FileResponse(PAGE / name, media_type=media, headers={"cache-control": "no-cache"})
    return serve


for _path in _STATIC:
    door.get(_path)(_static(_path))


class PairIn(BaseModel):
    code: str = Field(min_length=8, max_length=12)
    name: str = Field(default="", max_length=60)


class AnswerIn(BaseModel):
    allow: bool | None = None
    reason: str = Field(default="", max_length=REPLY_MAX)
    answers: dict[str, str | list[str]] | None = None
    seen: str | None = Field(default=None, max_length=40)


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=REPLY_MAX)
    seen: str | None = Field(default=None, max_length=40)


class SubscribeIn(BaseModel):
    subscription: dict


class PasskeyOptionsIn(BaseModel):
    purpose: str = Field(pattern="^(register|verify)$")


class PasskeyIn(BaseModel):
    credential: dict


@door.post("/api/pair")
def pair(body: PairIn):
    return {"token": redeem(body.code, body.name), "scopes": list(PAIRED_SCOPES)}


@door.get("/api/status")
def status(dev: dict = Depends(scoped("status"))):
    can_answer, can_reply = "approve" in dev["scopes"], "reply" in dev["scopes"]
    # Looking alone gets each card's one line, not a plan's body or a question's options.
    cards = [c if can_answer else {k: v for k, v in c.items() if k not in ("plan", "questions")}
             for c in open_cards()]
    working = sum(1 for link in console_link.links.values() if link.turn is not None)
    return {"at": _now(), "cards": cards, "working": working, "can_answer": can_answer,
            "can_reply": can_reply, "tabs": live_tabs() if can_reply else [],
            "faceid": phone_passkey.status(dev["id"])}


@door.post("/api/cards/{card_id}")
async def answer_card(card_id: str, body: AnswerIn, dev: dict = Depends(scoped("approve"))):
    await answer(card_id, body.allow, dev, body.reason, body.answers, body.seen)
    return {"ok": True}


@door.post("/api/tabs/{tab}/reply")
async def reply_to_tab(tab: str, body: ReplyIn, dev: dict = Depends(scoped("reply"))):
    return await reply(tab, body.text, dev["id"], body.seen)


@door.get("/api/push/key")
def push_key(_dev: dict = Depends(scoped("status"))):
    return {"key": vapid_keys()[1]}


@door.post("/api/push/subscribe")
def push_subscribe(body: SubscribeIn, dev: dict = Depends(scoped("status"))):
    if not webpush.subscription_ok(body.subscription):
        raise HTTPException(422, "not a push subscription from a known push service")
    keep = {"endpoint": body.subscription["endpoint"],
            "keys": {k: body.subscription["keys"][k] for k in ("p256dh", "auth")}}
    with db.session() as con, con:
        con.execute("UPDATE phone_devices SET push = ? WHERE id = ?", (json.dumps(keep), dev["id"]))
    log("subscribed", device=dev["id"])
    return {"ok": True}


@door.post("/api/passkey/options")
def passkey_options(body: PasskeyOptionsIn, dev: dict = Depends(scoped("status"))):
    return phone_passkey.options(dev, body.purpose, phone_url())


@door.post("/api/passkey/register")
def passkey_register(body: PasskeyIn, dev: dict = Depends(scoped("status"))):
    try:
        got = phone_passkey.register(dev, body.credential, phone_url())
    except HTTPException as e:
        log("faceid-failed", f"setup: {e.detail}", dev["id"])
        raise
    log("faceid-on", device=dev["id"])
    return got


@door.post("/api/passkey/verify")
def passkey_verify(body: PasskeyIn, dev: dict = Depends(scoped("status"))):
    try:
        return phone_passkey.verify(dev, body.credential, phone_url())
    except HTTPException as e:
        log("faceid-failed", str(e.detail), dev["id"])
        raise


# ---------- the listener ----------

class _DoorServer(uvicorn.Server):
    """A second server in the backend's loop. It must not take the process's
    signals: the main server owns shutdown."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield


_server: _DoorServer | None = None
_serving: asyncio.Task | None = None     # held so the loop doesn't drop it
_watcher: asyncio.Task | None = None
_bind_error: str | None = None


def listening() -> bool:
    return _server is not None and not _server.should_exit


async def _watch() -> None:
    while True:
        await asyncio.sleep(WATCH_EVERY_S)
        try:
            await watch_once()
        except Exception as e:   # a failed push never ends the watch
            print(f"[phone] watch failed: {e!r}")


BIND_RETRIES = 6            # a restart's old process may hold the port a moment longer
BIND_RETRY_S = 5.0


async def sync(retries: int = BIND_RETRIES) -> None:
    """Open the door if Settings says on, close it if off. Called at startup
    and whenever the switch moves."""
    global _server, _serving, _watcher, _bind_error
    if not enabled():
        return await stop()
    if listening():
        return
    # Bound here, not by uvicorn: its answer to a taken port is sys.exit,
    # which would take the whole backend down with it.
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((HOST, PORT))
    except OSError as e:
        sock.close()
        _bind_error = f"port {PORT} is taken ({e.strerror})"
        print(f"[phone] door not opened: {_bind_error}")
        if retries > 0:
            asyncio.get_running_loop().call_later(
                BIND_RETRY_S, lambda: asyncio.ensure_future(sync(retries - 1)))
        return
    _bind_error = None
    _server = _DoorServer(uvicorn.Config(door, log_level="warning", lifespan="off",
                                         access_log=False, server_header=False))
    _serving = asyncio.create_task(_server.serve(sockets=[sock]))
    _watcher = asyncio.create_task(_watch())
    print(f"[phone] door open on {HOST}:{PORT}")


async def stop() -> None:
    global _server, _watcher
    if _server is not None:
        _server.should_exit = True      # its task ends by itself and frees the port
        _server = None
    if _watcher is not None:
        _watcher.cancel()
        _watcher = None


# ---------- Settings (the main app, this machine only) ----------

router = APIRouter(prefix="/api/phone")


def _tailscale_exe() -> str | None:
    return shutil.which("tailscale") or (_TAILSCALE_APP if Path(_TAILSCALE_APP).exists() else None)


def tailscale() -> dict:
    """What the Tailscale CLI says, best effort: is it up, this machine's
    tailnet name, the login, and whether Serve points at the door."""
    exe = _tailscale_exe()
    if not exe:
        return {"installed": False}
    out: dict[str, Any] = {"installed": True, "cli": exe, "online": False, "served": False}
    try:
        st = json.loads(subprocess.run([exe, "status", "--json"], capture_output=True,
                                       text=True, timeout=5).stdout or "{}")
        me = st.get("Self") or {}
        out["online"] = st.get("BackendState") == "Running" and bool(me.get("Online"))
        out["state"] = st.get("BackendState")
        out["name"] = str(me.get("DNSName") or "").rstrip(".") or None
        out["https"] = bool(st.get("CertDomains"))
        user = (st.get("User") or {}).get(str(me.get("UserID"))) or {}
        out["login"] = user.get("LoginName")
        serve = subprocess.run([exe, "serve", "status", "--json"], capture_output=True,
                               text=True, timeout=5).stdout
        out["served"] = f"{HOST}:{PORT}" in serve
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        out["error"] = str(e)[:200]
    return out


def phone_url(ts: dict | None = None) -> str | None:
    """Where the phone goes: what was typed in Settings, else this machine's
    tailnet name on the Serve port."""
    typed = (_get("url") or "").strip().rstrip("/")
    if typed:
        return typed
    name = (ts if ts is not None else tailscale()).get("name")
    return f"https://{name}:{SERVE_HTTPS_PORT}" if name else None


def serve_command(ts: dict) -> str:
    exe = "tailscale" if shutil.which("tailscale") else ts.get("cli") or "tailscale"
    return f"{exe} serve --bg --https={SERVE_HTTPS_PORT} http://{HOST}:{PORT}"


def state() -> dict:
    ts = tailscale()
    with db.session() as con:
        last = con.execute("SELECT MAX(last_seen_at) FROM phone_devices"
                           " WHERE revoked_at IS NULL").fetchone()[0]
        events = [dict(r) for r in con.execute(
            "SELECT at, kind, detail FROM phone_events ORDER BY id DESC LIMIT 8")]
    return {"enabled": enabled(), "listening": listening(), "bind_error": _bind_error,
            "port": PORT, "owner_login": owner() or None, "suggested_login": ts.get("login"),
            "url": phone_url(ts), "url_typed": bool((_get("url") or "").strip()),
            "tailscale": {k: ts.get(k) for k in ("installed", "online", "state", "https",
                                                 "served", "name")},
            "serve_command": serve_command(ts), "devices": devices(),
            "last_seen_at": last, "events": events}


class SettingsIn(BaseModel):
    enabled: bool | None = None
    owner_login: str | None = Field(default=None, max_length=120)
    url: str | None = Field(default=None, max_length=200, pattern=r"^(https://[A-Za-z0-9.\-]+(:\d+)?/?)?$")


@router.get("")
async def get_state():
    return await asyncio.to_thread(state)


@router.put("")
async def put_settings(body: SettingsIn):
    if body.owner_login is not None:
        _set("owner_login", body.owner_login.strip().lower() or None)
    if body.url is not None:
        _set("url", body.url.strip() or None)
    if body.enabled is not None:
        if body.enabled and not owner():
            raise HTTPException(422, "set your Tailscale login first: it is one of the door's two keys")
        _set("enabled", "1" if body.enabled else None)
        log("switched-on" if body.enabled else "switched-off")
    await sync()
    return await asyncio.to_thread(state)


@router.post("/pair")
async def start_pairing():
    """A fresh code, and a QR of the phone's URL with the code in its
    fragment (a fragment never reaches a server or a log)."""
    if not enabled():
        raise HTTPException(409, "turn phone access on first")
    code = new_pair_code()
    url = await asyncio.to_thread(phone_url)
    qr = None
    if url:
        import io

        import segno
        buf = io.BytesIO()
        segno.make(f"{url}/#pair={code}", error="m").save(
            buf, kind="svg", scale=5, border=2, xmldecl=False, svgns=True, nl=False)
        qr = buf.getvalue().decode()
    return {"code": f"{code[:4]}-{code[4:]}", "expires_in": PAIR_SECONDS, "url": url, "qr": qr}


@router.delete("/devices/{device_id}")
async def delete_device(device_id: int):
    await asyncio.to_thread(revoke, device_id)
    return {"ok": True}


@router.delete("/devices/{device_id}/passkey")
async def delete_passkey(device_id: int):
    if not await asyncio.to_thread(phone_passkey.forget, device_id):
        raise HTTPException(404, "that phone has no Face ID set up")
    await asyncio.to_thread(log, "faceid-removed", "", device_id)
    return await asyncio.to_thread(state)


class DeviceIn(BaseModel):
    reply: bool


def set_reply(device_id: int, on: bool, kind: str | None = None) -> None:
    scopes = ",".join(PAIRED_SCOPES + (("reply",) if on else ()))
    with db.session() as con, con:
        if not con.execute("UPDATE phone_devices SET scopes = ? WHERE id = ? AND revoked_at IS NULL",
                           (scopes, device_id)).rowcount:
            raise HTTPException(404, "no such phone")
    _set(f"reply_on:{device_id}", _now() if on else None)
    log(kind or ("reply-on" if on else "reply-off"), device=device_id)


@router.put("/devices/{device_id}")
async def put_device(device_id: int, body: DeviceIn):
    await asyncio.to_thread(set_reply, device_id, body.reply)
    return await asyncio.to_thread(state)


@router.post("/test-push")
async def test_push():
    """Send a notification now, to check the road end to end."""
    return await asyncio.to_thread(push_all, {
        "title": "Kestrel", "body": "Test: notifications reach this phone.", "url": "/", "tag": "test"})
