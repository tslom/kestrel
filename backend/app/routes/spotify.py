"""Spotify OAuth callback: the browser face of providers/spotify.py.

The redirect_uri must be registered exactly (SPOTIFY_REDIRECT_URI), so it always lands on
this route in the running backend; the `authorize` CLI is a thin client of /start and /status.
Design: DESIGN.md → §8 Spotify.
"""

import time
from html import escape

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .. import db, spotify_player
from ..browser import open_in_browser
from ..providers import spotify

router = APIRouter(prefix="/api/oauth/spotify")

# Listening data: the range/metric slice is registry-generated; this is the MusicWidget's summary.
data_router = APIRouter(prefix="/api/spotify")


@data_router.get("/summary")
def spotify_summary():
    return spotify.summary()


def _player_error(e: spotify_player.PlayerError) -> dict:
    return {"error": {"kind": e.kind, "message": str(e)}}


@data_router.get("/player")
def player_state():
    try:
        return {"state": spotify_player.now_playing(), "devices": spotify_player.devices()}
    except spotify_player.PlayerError as e:
        return _player_error(e)


class PlayerIn(BaseModel):
    action: str = Field(pattern="^(play|pause|next|previous|queue|transfer)$")
    query: str = Field(default="", max_length=300)
    kind: str = Field(default="playlist", pattern="^(playlist|track|album|artist)$")
    device: str | None = Field(default=None, max_length=200)


@data_router.post("/player")
def player_act(body: PlayerIn):
    try:
        said = spotify_player.run(body.action, body.query, body.kind, body.device)
    except spotify_player.PlayerError as e:
        return _player_error(e)
    return {"said": said}


class LockInIn(BaseModel):
    on: bool | None = None
    focus: str | None = Field(default=None, max_length=300)


@data_router.get("/lockin")
def lockin_get():
    return spotify_player.lockin_settings()


@data_router.put("/lockin")
def lockin_put(body: LockInIn):
    if body.on is not None:
        db.set_pref(spotify_player.LOCKIN_PREF, "1" if body.on else "0")
    if body.focus is not None:
        db.set_pref(spotify_player.FOCUS_PREF, body.focus.strip())
    return spotify_player.lockin_settings()


# state -> in-flight attempt; in-memory is fine (a dead entry means run `authorize` again).
_pending: dict[str, dict] = {}
PENDING_TTL = 600  # seconds


@router.get("/status")
def spotify_status():
    return spotify.status()


class StartIn(BaseModel):
    client_id: str | None = None
    # See routes/oauth.StartIn.
    open_browser: bool = False


@router.post("/start")
def spotify_start(body: StartIn):
    client_id = body.client_id or spotify.stored_client_id()
    if not client_id:
        raise HTTPException(
            409, "no Spotify client_id stored yet — pass --client-id the"
                 " first time (developer.spotify.com app's Client ID)")
    url, state, verifier = spotify.build_auth_url(client_id)
    now = time.monotonic()
    for k in [k for k, v in _pending.items() if now - v["at"] > PENDING_TTL]:
        del _pending[k]
    _pending[state] = {"client_id": client_id, "verifier": verifier, "at": now}
    if body.open_browser:  # after the pending row exists (see routes/oauth.py)
        open_in_browser(url)
    return {"url": url}


def _page(title: str, detail: str = "", status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(
        f"<body style='font-family:system-ui;margin:3em'><h3>{escape(title)}</h3>"
        f"<p>{escape(detail)}</p></body>", status_code=status_code)


@router.get("")
def spotify_callback(state: str = "", code: str = "", error: str = ""):
    ctx = _pending.pop(state, None) if state else None
    if ctx is None:
        return _page("Unknown or expired sign-in attempt",
                     "Run the authorize CLI again.", 400)
    if error or not code:
        return _page("Authorization failed", error or "no code returned", 400)
    try:
        spotify.exchange_code(code, ctx["verifier"], ctx["client_id"])
    except RuntimeError as e:
        return _page("Token exchange failed", str(e), 502)
    return _page("Spotify connected ✓",
                 "You can close this tab and return to the terminal.")
