"""A console session's line to the page, outliving any one socket.

The session talks to a `Link` registered by tab id; the socket of the moment attaches to it, so a reload
never ends a turn. A fresh page is caught up from `sticky`, `turn` (events since `cut`) and the open
requests. A detached session is reaped after IDLE_GRACE_S (DETACHED_MAX_S if busy). Design: DESIGN.md → `app/console_link.py`.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Callable

from fastapi import WebSocket, WebSocketDisconnect

IDLE_GRACE_S = 20.0
DETACHED_MAX_S = 3 * 3600.0
REAP_EVERY_S = 2.0

# The last of each of these is what a fresh page is told on attach.
STICKY = frozenset({"session", "session_info", "mode", "model", "worktree", "commands", "held",
                    "tasks", "agents", "context", "mcp", "shells"})
# Never replayed: audio for words already logged, and momentary nudges.
UNRECORDED = frozenset({"speech", "phase", "refresh"})

# What changes whether a tab has work in flight (console_work).
WORK_EVENTS = frozenset({"turn_start", "result", "idle", "agents", "session"})

_CLOSED = object()


class Link:
    def __init__(self, key: str | None):
        self.key = key
        self.ws: WebSocket | None = None
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.sticky: dict[str, dict] = {}
        self.turn: list[dict] | None = None   # None between turns
        self.cut: int | None = None           # transcript bytes when it began
        self.cut_session: str | None = None
        self.detached_at: float | None = time.monotonic()
        self.closed = False
        # Set by the session once it has them.
        self.busy: Callable[[], bool] = lambda: False
        self.open_request: Callable[[str], bool] = lambda _id: False
        self.transcript_at: Callable[[], tuple[str | None, int | None]] = lambda: (None, None)
        self.queued_text: dict[str, str] = {}
        self.last_text = ""
        self.matches: dict[str, Any] = {}     # profile / project it was started with
        # Called when in-flight work may have changed (console_work.mark).
        self.on_work: Callable[[], None] = lambda: None
        self.outcomes: dict[str, asyncio.Future] = {}
        self.asked_at: dict[str, float] = {}

    def expect(self, request_id: str) -> asyncio.Future:
        fut = asyncio.get_running_loop().create_future()
        self.outcomes[request_id] = fut
        return fut

    def settled(self, request_id: str, won: bool, winner: Any = None) -> None:
        fut = self.outcomes.pop(request_id, None)
        if fut is not None and not fut.done():
            fut.set_result((won, winner))

    # ------------------------------------------------------------ the session's side

    async def send_json(self, msg: dict) -> None:
        self._record(msg)
        ws = self.ws
        if ws is None:
            return
        try:
            await ws.send_json(msg)
        except Exception:   # a socket mid-close; the pump notices
            pass

    async def receive_text(self) -> str:
        item = await self.inbox.get()
        if item is _CLOSED:
            raise WebSocketDisconnect(1000)
        return item

    def begin_turn(self, user: dict | None) -> None:
        """A turn starts: note where the transcript ends, start its log. `user` is the
        message if the user sent it (the stream doesn't echo it)."""
        self.cut_session, self.cut = self.transcript_at()
        self.turn = [user] if user else []
        self._work()

    def _work(self) -> None:
        try:
            self.on_work()
        except Exception as e:   # bookkeeping never breaks a turn
            print(f"[console] couldn't record the tab's work: {e!r}")

    def queue_text(self, qid: str, text: str) -> None:
        self.queued_text[qid] = text

    def _record(self, msg: dict) -> None:
        self._record_only(msg)
        if msg.get("type") in WORK_EVENTS:
            self._work()

    def _record_only(self, msg: dict) -> None:
        mtype = msg.get("type")
        if mtype in STICKY:
            self.sticky[mtype] = msg
            # A new session is named mid-first-turn; with no transcript yet, all of it is replay.
            if (mtype == "session" and self.turn is not None
                    and self.cut_session is None and msg.get("id")):
                self.cut_session, self.cut = msg["id"], 0
            return
        if mtype in UNRECORDED:
            return
        if mtype == "turn_start" and self.turn is None:
            self.begin_turn(None)
        if self.turn is None:
            return
        last = self.turn[-1] if self.turn else None
        if (mtype == "text_delta" and last is not None
                and last.get("type") == "text_delta"):
            self.turn[-1] = {**last, "text": last["text"] + msg.get("text", "")}
        else:
            self.turn.append(dict(msg))
        if mtype in ("permission_request", "question_request") and msg.get("request_id"):
            self.asked_at.setdefault(msg["request_id"], time.time())
        if mtype in ("result", "idle"):
            self.asked_at.clear()
            said = [m.get("text") for m in self.turn if m.get("type") == "text_delta"]
            if said and said[-1]:
                self.last_text = said[-1]
            # Over and on disk: a page arriving now reads it from there.
            self.turn, self.cut, self.cut_session = None, None, None

    # ------------------------------------------------------------- the sockets' side

    def replay(self) -> list[dict]:
        out = [m for t, m in self.sticky.items()]
        for m in self.turn or []:
            rid = m.get("request_id")
            if rid and not self.open_request(rid):
                continue
            if m.get("type") == "queued_in":
                # The queuing page is gone, and the text with it.
                text = self.queued_text.get(m.get("id") or "")
                if text:
                    out.append({"type": "replay_user", "text": text, "queued": True})
                continue
            out.append(m)
        return out

    async def attach(self, ws: WebSocket, *, resumed: bool) -> None:
        """Make `ws` the session's socket. `resumed`: a page returning to a live session, caught up."""
        old, self.ws, self.detached_at = self.ws, ws, None
        if old is not None and old is not ws:
            # Taken over by another page; 4001 = don't retry.
            try:
                await old.close(code=4001)
            except Exception:   # already gone
                pass
        if resumed:
            await ws.send_json({"type": "attached", "cut": self.cut,
                                "cut_session": self.cut_session,
                                "turn": self.turn is not None,
                                "replay": self.replay()})

    def detach(self, ws: WebSocket) -> None:
        if self.ws is ws:
            self.ws = None
            self.detached_at = time.monotonic()

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.inbox.put_nowait(_CLOSED)

    def expired(self, now: float) -> bool:
        """Detached long enough to end: idle past the grace, or past the cap.
        A session nobody can come back to (no key) ends as soon as it's alone."""
        if self.ws is not None or self.detached_at is None:
            return False
        alone = now - self.detached_at
        if self.key is None:
            return True
        if alone >= DETACHED_MAX_S:
            return True
        return alone >= IDLE_GRACE_S and not self.busy()


links: dict[str, Link] = {}
_reaper: asyncio.Task | None = None


def ensure_reaper() -> None:
    global _reaper
    if _reaper is None or _reaper.done():
        _reaper = asyncio.get_running_loop().create_task(_reap())


async def _reap() -> None:
    while links:
        await asyncio.sleep(REAP_EVERY_S)
        reap_once(time.monotonic())


def reap_once(now: float) -> None:
    for key, link in list(links.items()):
        if link.closed:
            links.pop(key, None)
        elif link.expired(now):
            links.pop(key, None)
            if link.busy():
                from . import console_work
                console_work.cut_off(key)
            link.close()


def register(link: Link) -> None:
    """A new session for its tab; one already registered there is ended (a start that
    didn't ask to attach is deliberate: New chat, another session, a model change)."""
    if link.key is None:
        return
    old = links.get(link.key)
    if old is not None and old is not link:
        old.close()
    links[link.key] = link
    ensure_reaper()


def unregister(link: Link) -> None:
    if link.key is not None and links.get(link.key) is link:
        links.pop(link.key, None)


ANSWER_TICK_S = 1.0


async def await_answer(link: Link, fut: asyncio.Future, attached_s: float,
                       max_s: float = DETACHED_MAX_S) -> tuple[bool, Any]:
    """(True, answer), or (False, None) after attached_s with a page attached or max_s in all (DESIGN.md "A card outlives a missing page")."""
    loop = asyncio.get_running_loop()
    start = last = loop.time()
    used = 0.0
    while True:
        try:
            return True, await asyncio.wait_for(asyncio.shield(fut), timeout=ANSWER_TICK_S)
        except asyncio.TimeoutError:
            now = loop.time()
            if link.ws is not None:
                used += now - last
            last = now
            if used >= attached_s or now - start >= max_s:
                return False, None


async def settle_answer(link: Link, pending: dict, frame: dict, result: Any, answered: dict) -> bool:
    """The first answer frame settles its request and only the winner is echoed (security review F3)."""
    rid = str(frame.get("request_id") or "")
    fut = pending.get(rid)
    won = fut is not None and not fut.done()
    if won:
        fut.set_result(result)
        await link.send_json({**answered, "request_id": rid, "by": "phone" if frame.get("by") == "phone" else "desk"})
    if frame.get("by") == "phone":
        winner = None
        if not won and fut is not None and not fut.cancelled():
            winner = fut.result()
        link.settled(rid, won, winner)
    return won
