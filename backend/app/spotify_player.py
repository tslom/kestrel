"""Spotify playback: play, pause, skip, queue, devices, and the Lock In autoplay.

Writes to the user's own player, so local and undone by the next call: no card. Rides
providers/spotify.py's token. Design: DESIGN.md → §8 Spotify → Playback.
"""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import db
from .providers import http, spotify

PLAYER_SCOPES = ("user-read-playback-state", "user-modify-playback-state")
SEARCH_LIMIT = 10
KINDS = ("playlist", "track", "album", "artist")
FOCUS_PREF = "music.focus"
FOCUS_DEFAULT = "deep focus"
LOCKIN_PREF = "music.lockin"
LOCKIN_LAST = "music.lockin_last"
LOCKIN_CALENDAR = "Lock In"
LOCKIN_GRACE_MIN = 10
TICK_S = 30
DEVICE_WAIT_S = 10.0
SPOTIFY_APP = Path("/Applications/Spotify.app")
_DEVICE_ORDER = ("Computer", "Smartphone", "Tablet", "Speaker")
_LINK = re.compile(r"open\.spotify\.com/(?:intl-[\w-]+/)?(playlist|track|album|artist)/([A-Za-z0-9]+)")


class PlayerError(Exception):
    """kind: not_connected | reauth | no_device | premium | restricted | rate_limited | not_found | failed."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def missing_scopes() -> list[str]:
    st = spotify.status()
    have = set(str(st.get("scopes") or "").split())
    return [s for s in PLAYER_SCOPES if s not in have]


def _error(text: str) -> PlayerError:
    m = re.match(r"spotify player (\d+): (.*)", text, re.S)
    code, body = (int(m.group(1)), m.group(2)) if m else (0, text)
    if "NO_ACTIVE_DEVICE" in body or "No active device" in body:
        return PlayerError("no_device", "Nothing is playing on any device.")
    if "PREMIUM_REQUIRED" in body:
        return PlayerError("premium", "Spotify says this account can't control playback (it needs Premium).")
    if code == 401 or "Insufficient client scope" in body:
        return PlayerError("reauth", "Spotify needs a new sign-in that allows playback (Reconnect Spotify).")
    if code == 403:
        return PlayerError("restricted", "Spotify refused that on this device right now.")
    if code == 429:
        return PlayerError("rate_limited", "Spotify is rate-limiting; try again in a minute.")
    if code == 404:
        return PlayerError("not_found", "Spotify couldn't find that.")
    return PlayerError("failed", f"Spotify: {text[:200]}")


def _call(method: str, path: str, params: dict | None = None, body: dict | None = None) -> dict:
    if not spotify.status().get("connected"):
        raise PlayerError("not_connected", "Spotify isn't connected.")
    if missing_scopes():
        raise PlayerError("reauth", "Playback needs a new Spotify sign-in (Reconnect Spotify): "
                                    "the current one only allows reading.")
    url = spotify.API_BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    try:
        token = spotify.get_access_token()
        # A body on every write (bodyless is a 411); a write's 2xx may answer non-JSON, which still landed.
        return http.json_request(url, label="spotify player", token=token, method=method,
                                 body=body if body is not None or method == "GET" else {})
    except spotify.NotAuthorized as e:
        raise PlayerError("not_connected", str(e)) from None
    except ValueError:
        if method == "GET":
            raise
        return {}
    except RuntimeError as e:
        raise _error(str(e)) from None


# ---------- reads ----------

def _device(d: dict) -> dict:
    return {"id": d.get("id"), "name": d.get("name") or "?", "type": d.get("type") or "",
            "active": bool(d.get("is_active")), "restricted": bool(d.get("is_restricted")),
            "volume": d.get("volume_percent")}


def devices() -> list[dict]:
    return [_device(d) for d in _call("GET", "/me/player/devices").get("devices") or [] if d.get("id")]


def now_playing() -> dict:
    s = _call("GET", "/me/player", {"additional_types": "episode"})
    if not s:
        return {"active": False, "playing": False}
    item = s.get("item") or {}
    images = (item.get("album") or item.get("show") or {}).get("images") or []
    return {
        "active": True, "playing": bool(s.get("is_playing")),
        "device": _device(s["device"]) if s.get("device") else None,
        "track": {"name": item.get("name") or "",
                  "artists": ", ".join(a.get("name", "") for a in item.get("artists") or [])
                  or (item.get("show") or {}).get("name", ""),
                  "album": (item.get("album") or {}).get("name", ""),
                  "image": min(images, key=lambda i: i.get("width") or 0)["url"] if images else None,
                  "uri": item.get("uri"), "duration_ms": item.get("duration_ms"),
                  "progress_ms": s.get("progress_ms")} if item else None,
        "shuffle": bool(s.get("shuffle_state")),
    }


def search(query: str, kind: str = "playlist") -> dict | None:
    """The first hit of `kind` for `query`; Dev Mode caps a page at SEARCH_LIMIT, and playlist pages can hold nulls."""
    kind = kind if kind in KINDS else "playlist"
    got = _call("GET", "/search", {"q": query, "type": kind, "limit": SEARCH_LIMIT})
    for it in (got.get(f"{kind}s") or {}).get("items") or []:
        if it and it.get("uri"):
            by = ", ".join(a.get("name", "") for a in it.get("artists") or []) or (
                it.get("owner") or {}).get("display_name") or ""
            return {"uri": it["uri"], "name": it.get("name") or "", "by": by, "kind": kind}
    return None


def as_uri(text: str) -> str | None:
    """A spotify: URI or an open.spotify.com link, as a URI; anything else is a search phrase."""
    text = (text or "").strip()
    if re.fullmatch(r"spotify:(playlist|track|album|artist|episode|show):[A-Za-z0-9]+", text):
        return text
    m = _LINK.search(text)
    return f"spotify:{m.group(1)}:{m.group(2)}" if m else None


# ---------- picking a device ----------

def resolve_device(name_or_id: str) -> dict:
    devs = devices()
    want = name_or_id.strip().lower()
    hit = next((d for d in devs if d["id"] == name_or_id), None) or next(
        (d for d in devs if want and want in d["name"].lower()), None)
    if hit is None:
        names = ", ".join(d["name"] for d in devs) or "none are open"
        raise PlayerError("no_device", f"No Spotify device called '{name_or_id}' ({names}).")
    return hit


def _pick(devs: list[dict]) -> dict | None:
    usable = [d for d in devs if not d["restricted"]]
    rank = {t: i for i, t in enumerate(_DEVICE_ORDER)}
    return min(usable, key=lambda d: (not d["active"], rank.get(d["type"], len(rank))), default=None)


def _wake_mac() -> dict | None:
    """Open Spotify on this Mac, hidden, and wait for it to show up as a device."""
    if not SPOTIFY_APP.exists():
        return None
    subprocess.run(["open", "-g", "-a", str(SPOTIFY_APP)], capture_output=True, timeout=10)
    deadline = time.monotonic() + DEVICE_WAIT_S
    while time.monotonic() < deadline:
        time.sleep(1.0)
        dev = _pick(devices())
        if dev:
            return dev
    return None


def _somewhere(act, device: str | None):
    """act(device_id) on the named device, else the active one, else one that's open, else the Mac's app."""
    if device:
        dev = resolve_device(device)
        return act(dev["id"]), dev
    try:
        return act(None), None
    except PlayerError as e:
        if e.kind != "no_device":
            raise
    dev = _pick(devices()) or _wake_mac()
    if dev is None:
        raise PlayerError("no_device", "No Spotify app is open on any device. Open Spotify on the Mac or "
                                       "the phone, then try again.")
    return act(dev["id"]), dev


# ---------- writes ----------

def _where(dev: dict | None) -> str:
    return f" on {dev['name']}" if dev else ""


def play(query: str = "", kind: str = "playlist", device: str | None = None) -> str:
    """Resume with no query; else play a URI/link, or the first search hit of `kind`."""
    body, said = {}, "Resumed"
    if query.strip():
        uri = as_uri(query)
        hit = {"uri": uri, "name": uri, "by": "", "kind": uri.split(":")[1]} if uri else search(query, kind)
        if hit is None:
            raise PlayerError("not_found", f"Spotify found no {kind} for '{query}'.")
        body = {"uris": [hit["uri"]]} if hit["kind"] in ("track", "episode") else {"context_uri": hit["uri"]}
        said = f"Playing {hit['kind']} '{hit['name']}'" + (f" by {hit['by']}" if hit["by"] else "")

    def act(dev_id):
        return _call("PUT", "/me/player/play", {"device_id": dev_id} if dev_id else None, body)
    _, dev = _somewhere(act, device)
    return said + _where(dev) + "."


def pause() -> str:
    _call("PUT", "/me/player/pause")
    return "Paused."


def skip(back: bool = False) -> str:
    _call("POST", f"/me/player/{'previous' if back else 'next'}")
    return "Back a track." if back else "Skipped."


def queue(query: str, device: str | None = None) -> str:
    uri = as_uri(query)
    hit = {"uri": uri, "name": uri, "by": ""} if uri else search(query, "track")
    if hit is None:
        raise PlayerError("not_found", f"Spotify found no song for '{query}'.")

    def act(dev_id):
        return _call("POST", "/me/player/queue", {"uri": hit["uri"], **({"device_id": dev_id} if dev_id else {})})
    _, dev = _somewhere(act, device)
    return f"Queued '{hit['name']}'" + (f" by {hit['by']}" if hit["by"] else "") + _where(dev) + "."


def transfer(device: str) -> str:
    dev = resolve_device(device)
    _call("PUT", "/me/player", body={"device_ids": [dev["id"]], "play": True})
    return f"Moved playback to {dev['name']}."


ACTIONS = ("status", "play", "pause", "next", "previous", "queue", "devices", "transfer")


def run(action: str, query: str = "", kind: str = "playlist", device: str | None = None) -> str:
    """One action as a sentence: the console tool and the card's buttons both come here."""
    if action == "play":
        return play(query, kind, device)
    if action == "pause":
        return pause()
    if action in ("next", "previous"):
        return skip(back=action == "previous")
    if action == "queue":
        if not query.strip():
            raise PlayerError("not_found", "Queue what? Give a song.")
        return queue(query, device)
    if action == "transfer":
        if not device:
            raise PlayerError("no_device", "Move playback where? Give a device name.")
        return transfer(device)
    if action == "devices":
        devs = devices()
        return "\n".join(f"- {d['name']} ({d['type']}){' — playing here' if d['active'] else ''}"
                         for d in devs) or "No Spotify app is open on any device."
    if action == "status":
        st = now_playing()
        t = st.get("track")
        if not st["active"] or not t:
            return "Nothing is playing."
        return (f"{'Playing' if st['playing'] else 'Paused'}: '{t['name']}' by {t['artists']}"
                f"{_where(st.get('device'))}.")
    raise PlayerError("failed", f"unknown action '{action}' (one of {', '.join(ACTIONS)})")


# ---------- Lock In ----------

def lockin_settings() -> dict:
    last = db.get_pref(LOCKIN_LAST)
    return {"on": db.get_pref(LOCKIN_PREF, "0") == "1", "focus": db.get_pref(FOCUS_PREF, "") or "",
            "focus_default": FOCUS_DEFAULT, "calendar": LOCKIN_CALENDAR,
            "last": json.loads(last) if last else None}


def _lockin_starting(now: datetime) -> dict | None:
    local = now.astimezone()
    days = (local.date().isoformat(), (local.date() - timedelta(days=1)).isoformat())
    with db.session() as con:
        rows = con.execute("SELECT event_id, summary, start_at FROM events WHERE calendar_name = ?"
                           " AND all_day = 0 AND day IN (?, ?) ORDER BY start_at", (LOCKIN_CALENDAR, *days)).fetchall()
    for r in rows:
        try:
            start = datetime.fromisoformat(r["start_at"])
        except ValueError:
            continue
        if start.tzinfo is None:
            start = start.astimezone()
        if start <= now < start + timedelta(minutes=LOCKIN_GRACE_MIN):
            return dict(r)
    return None


def lockin_tick(now: datetime | None = None) -> str | None:
    """Start the focus playlist once per Lock In event, inside its first minutes, unless something is playing."""
    if db.get_pref(LOCKIN_PREF, "0") != "1":
        return None
    now = now or datetime.now(timezone.utc)
    ev = _lockin_starting(now)
    if ev is None:
        return None
    key = f"{ev['event_id']}@{ev['start_at']}"
    last = lockin_settings()["last"] or {}
    if last.get("key") == key:
        return None
    try:
        if now_playing().get("playing"):
            result = "Left alone: something was already playing."
        else:
            result = play(db.get_pref(FOCUS_PREF, "") or FOCUS_DEFAULT, "playlist")
    except PlayerError as e:
        result = f"Didn't start: {e}"
    db.set_pref(LOCKIN_LAST, json.dumps({"key": key, "event": ev["summary"] or "",
                                         "at": now.astimezone().isoformat(timespec="seconds"), "result": result}))
    return result


async def lockin_loop() -> None:
    """Its own loop: the provider cycle is five minutes or more, and a focus playlist is wanted at the start."""
    while True:
        try:
            await asyncio.to_thread(lockin_tick)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # the loop outlives one bad tick
            print(f"[spotify_player] lockin tick FAILED: {e!r}")
        await asyncio.sleep(TICK_S)
