"""The Dock badge and meeting mode: what reaches you while you're elsewhere (DESIGN.md → Tab attention)."""

import subprocess
import time

from fastapi import APIRouter
from pydantic import BaseModel, Field

from . import notify

router = APIRouter()

CALL_PROCESSES = {"CptHost": "a Zoom meeting", "screencapture": "a screen recording"}
_manual: bool | None = None
_seen: tuple[float, str | None] = (0.0, None)
SEEN_TTL = 20


class BadgeIn(BaseModel):
    count: int = Field(ge=0, le=999)


class MeetingIn(BaseModel):
    on: bool | None = None


@router.post("/api/attention/badge")
def set_badge(body: BadgeIn) -> dict:
    """False when no Kestrel window is listening (a terminal uvicorn): the title still says it."""
    return {"ok": notify.ask_window({"op": "badge", "count": body.count})}


def _detected() -> str | None:
    global _seen
    if time.monotonic() - _seen[0] < SEEN_TTL:
        return _seen[1]
    found = None
    for name, what in CALL_PROCESSES.items():
        try:
            if subprocess.run(["pgrep", "-x", name], capture_output=True, timeout=3).returncode == 0:
                found = what
                break
        except (OSError, subprocess.TimeoutExpired):
            continue
    _seen = (time.monotonic(), found)
    return found


def meeting() -> dict:
    if _manual is not None:
        return {"on": _manual, "why": "set by hand", "mode": "on" if _manual else "off"}
    why = _detected()
    return {"on": why is not None, "why": why, "mode": "auto"}


def in_meeting() -> bool:
    return meeting()["on"]


@router.get("/api/attention/meeting")
def get_meeting() -> dict:
    return meeting()


@router.post("/api/attention/meeting")
def set_meeting(body: MeetingIn) -> dict:
    global _manual
    _manual = body.on
    return meeting()
