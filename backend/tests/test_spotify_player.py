"""app/spotify_player.py: playback against a stand-in Web API, the no-device and refusal paths, Lock In, and the tool."""

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from app import console_tools, db, spotify_player
from app.config import SPOTIFY_SCOPES
from app.providers import spotify

OLD_SCOPES = "user-read-recently-played user-top-read user-library-read"


def _connect(con, scopes=SPOTIFY_SCOPES):
    with con:
        con.execute("INSERT INTO tokens (provider, account, client_id, client_secret, access_token,"
                    " refresh_token, token_uri, scopes, expires_at, updated_at)"
                    " VALUES ('spotify', 'personal', 'cid', '', 'at', 'rt', 'uri', ?, ?, ?)",
                    (scopes, (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(), "x"))


class FakeSpotify:
    """The Web API as the player sees it: routes answer, `fail` makes one path raise like http.json_request."""

    def __init__(self, devices=(), playing=None):
        self.calls = []
        self.devices = list(devices)
        self.playing = playing
        self.fail = {}

    def __call__(self, url, *, label, token, method="GET", body=None, **_):
        path, _, query = url.removeprefix(spotify.API_BASE).partition("?")
        self.calls.append((method, path, query, body))
        if (method, path) in self.fail:
            code, reason = self.fail.pop((method, path))
            raise RuntimeError(f"{label} {code}: " + json.dumps({"error": {"status": code, "message": reason,
                                                                         "reason": reason}}))
        if path == "/me/player/devices":
            return {"devices": self.devices}
        if path == "/me/player" and method == "GET":
            return self.playing or {}
        if path == "/search":
            kind = dict(p.split("=") for p in query.split("&"))["type"]
            who = {"owner": {"display_name": "Spotify"}} if kind == "playlist" else {"artists": [{"name": "Band"}]}
            return {f"{kind}s": {"items": [None, {"uri": f"spotify:{kind}:abc", "name": "Deep Focus", **who}]}}
        return {}


MAC = {"id": "mac", "name": "MacBook Pro", "type": "Computer", "is_active": False}
PHONE = {"id": "ph", "name": "iPhone", "type": "Smartphone", "is_active": False}


@pytest.fixture
def api(dbfile, con, monkeypatch):
    _connect(con)
    fake = FakeSpotify(devices=[PHONE, MAC])
    monkeypatch.setattr(spotify_player.http, "json_request", fake)
    monkeypatch.setattr(spotify_player, "_wake_mac", lambda: None)
    return fake


def _writes(fake):
    return [(m, p, q, b) for m, p, q, b in fake.calls if m != "GET"]


def test_a_read_only_sign_in_asks_for_reconnect_and_calls_nothing(dbfile, con, monkeypatch):
    _connect(con, OLD_SCOPES)
    fake = FakeSpotify()
    monkeypatch.setattr(spotify_player.http, "json_request", fake)
    assert spotify_player.missing_scopes() == list(spotify_player.PLAYER_SCOPES)
    with pytest.raises(spotify_player.PlayerError) as e:
        spotify_player.run("pause")
    assert e.value.kind == "reauth" and "Reconnect Spotify" in str(e.value)
    assert fake.calls == []


def test_a_write_answered_with_a_non_json_body_still_counts(api, monkeypatch):
    def not_json(url, **kw):
        api(url, **kw)
        if kw.get("method", "GET") != "GET":
            raise json.JSONDecodeError("Expecting value", "ok", 0)
        return api(url, **kw)
    monkeypatch.setattr(spotify_player.http, "json_request", not_json)
    assert spotify_player.skip() == "Skipped."
    assert ("POST", "/me/player/next") in [(m, p) for m, p, _, _ in api.calls]
    monkeypatch.setattr(spotify_player.http, "json_request",
                        lambda url, **kw: (_ for _ in ()).throw(json.JSONDecodeError("x", "", 0)))
    with pytest.raises(ValueError):
        spotify_player.devices()


def test_play_a_mood_searches_playlists_and_plays_the_first_real_hit(api):
    said = spotify_player.run("play", "study focus")
    assert said == "Playing playlist 'Deep Focus' by Spotify."
    search = next(c for c in api.calls if c[1] == "/search")
    assert "type=playlist" in search[2] and "limit=10" in search[2]
    assert _writes(api) == [("PUT", "/me/player/play", "", {"context_uri": "spotify:playlist:abc"})]


def test_a_song_plays_as_a_track_and_a_link_skips_the_search(api):
    spotify_player.run("play", "blinding lights", kind="track")
    assert _writes(api)[-1][3] == {"uris": ["spotify:track:abc"]}
    api.calls.clear()
    spotify_player.run("play", "https://open.spotify.com/playlist/37i9dQZF1DX8Uebhn9wzrS?si=x")
    assert not any(c[1] == "/search" for c in api.calls)
    assert _writes(api) == [("PUT", "/me/player/play", "", {"context_uri": "spotify:playlist:37i9dQZF1DX8Uebhn9wzrS"})]


def test_no_active_device_falls_back_to_one_that_is_open_preferring_the_mac(api):
    api.fail[("PUT", "/me/player/play")] = (404, "NO_ACTIVE_DEVICE")
    said = spotify_player.run("play")
    assert said == "Resumed on MacBook Pro."
    assert _writes(api)[-1][:3] == ("PUT", "/me/player/play", "device_id=mac")


def test_no_device_anywhere_says_what_to_open(api):
    api.devices = []
    api.fail[("PUT", "/me/player/play")] = (404, "NO_ACTIVE_DEVICE")
    with pytest.raises(spotify_player.PlayerError) as e:
        spotify_player.run("play", "lofi")
    assert e.value.kind == "no_device" and "Open Spotify" in str(e.value)


def test_pause_with_nothing_playing_and_a_free_account_are_named(api):
    api.fail[("PUT", "/me/player/pause")] = (404, "NO_ACTIVE_DEVICE")
    with pytest.raises(spotify_player.PlayerError, match="Nothing is playing"):
        spotify_player.run("pause")
    api.fail[("POST", "/me/player/next")] = (403, "PREMIUM_REQUIRED")
    with pytest.raises(spotify_player.PlayerError) as e:
        spotify_player.run("next")
    assert e.value.kind == "premium" and "Premium" in str(e.value)


def test_queue_finds_a_track_and_transfer_moves_to_a_named_device(api):
    assert spotify_player.run("queue", "loop") == "Queued 'Deep Focus' by Band."
    assert _writes(api)[-1][:3] == ("POST", "/me/player/queue", "uri=spotify%3Atrack%3Aabc")
    assert spotify_player.run("transfer", device="iphone") == "Moved playback to iPhone."
    assert _writes(api)[-1] == ("PUT", "/me/player", "", {"device_ids": ["ph"], "play": True})
    with pytest.raises(spotify_player.PlayerError, match="No Spotify device called 'kitchen'"):
        spotify_player.run("transfer", device="kitchen")


def test_status_reads_the_player(api):
    assert spotify_player.run("status") == "Nothing is playing."
    api.playing = {"is_playing": True, "device": MAC, "progress_ms": 1000,
                   "item": {"name": "Loop", "uri": "spotify:track:1", "duration_ms": 9000,
                            "artists": [{"name": "A"}], "album": {"name": "X", "images": [
                                {"url": "big", "width": 640}, {"url": "small", "width": 64}]}}}
    assert spotify_player.run("status") == "Playing: 'Loop' by A on MacBook Pro."
    assert spotify_player.now_playing()["track"]["image"] == "small"


# ---------- Lock In ----------

def _lockin_event(con, minutes_ago, calendar="Lock In", event_id="e1"):
    start = datetime.now().astimezone() - timedelta(minutes=minutes_ago)
    with con:
        con.execute("INSERT INTO events (day, event_id, calendar_id, summary, start_at, end_at, all_day,"
                    " calendar_name) VALUES (?, ?, 'c', 'CS 201 study', ?, ?, 0, ?)",
                    (start.date().isoformat(), event_id, start.isoformat(timespec="seconds"),
                     (start + timedelta(hours=1)).isoformat(timespec="seconds"), calendar))


def test_lock_in_is_off_by_default(api, con):
    _lockin_event(con, 2)
    assert spotify_player.lockin_tick() is None
    assert _writes(api) == []


def test_lock_in_starts_the_focus_playlist_once_at_the_start_of_the_event(api, con):
    db.set_pref(spotify_player.LOCKIN_PREF, "1")
    _lockin_event(con, 2)
    assert spotify_player.lockin_tick() == "Playing playlist 'Deep Focus' by Spotify."
    assert "q=deep+focus" in next(c for c in api.calls if c[1] == "/search")[2]
    assert spotify_player.lockin_tick() is None
    assert len(_writes(api)) == 1
    last = spotify_player.lockin_settings()["last"]
    assert last["event"] == "CS 201 study" and last["result"].startswith("Playing")


def test_lock_in_leaves_music_already_playing_and_ignores_late_or_other_events(api, con):
    db.set_pref(spotify_player.LOCKIN_PREF, "1")
    db.set_pref(spotify_player.FOCUS_PREF, "spotify:playlist:mine")
    _lockin_event(con, spotify_player.LOCKIN_GRACE_MIN + 5, event_id="late")
    _lockin_event(con, 1, calendar="Fun", event_id="fun")
    assert spotify_player.lockin_tick() is None
    _lockin_event(con, 1, event_id="now")
    api.playing = {"is_playing": True, "item": None}
    assert spotify_player.lockin_tick() == "Left alone: something was already playing."
    assert _writes(api) == []


# ---------- the console tool and the token's scopes ----------

def test_the_tool_runs_without_a_card_and_says_a_refusal_plainly(api):
    name = f"mcp__{console_tools.SERVER_NAME}__music"
    assert name in console_tools.READ_TOOL_NAMES and console_tools.music not in console_tools.WRITE_TOOLS
    got = asyncio.run(console_tools.music.handler({"action": "play", "query": "focus"}))
    assert "Deep Focus" in got["content"][0]["text"] and not got.get("is_error")
    api.fail[("POST", "/me/player/next")] = (403, "PREMIUM_REQUIRED")
    got = asyncio.run(console_tools.music.handler({"action": "next"}))
    assert got.get("is_error") and "Premium" in got["content"][0]["text"]


def test_stored_scopes_are_what_spotify_granted(dbfile, con, monkeypatch):
    _connect(con, OLD_SCOPES)
    with con:
        con.execute("UPDATE tokens SET expires_at = ? WHERE provider = 'spotify'",
                    (datetime.now(timezone.utc).isoformat(),))
    monkeypatch.setattr(spotify, "_post_form", lambda data: {"access_token": "new", "expires_in": 3600})
    spotify.get_access_token()
    assert spotify.status()["scopes"] == OLD_SCOPES, "a refresh without `scope` must not claim the new ones"
    monkeypatch.setattr(spotify, "_post_form", lambda data: {"access_token": "n2", "refresh_token": "r2",
                                                             "expires_in": 3600, "scope": SPOTIFY_SCOPES})
    spotify.exchange_code("code", "verifier", "cid")
    assert spotify_player.missing_scopes() == []


def test_the_card_and_settings_routes(api, router_client):
    from app.routes.spotify import data_router
    c = router_client(data_router)
    got = c.get("/api/spotify/player").json()
    assert got["state"] == {"active": False, "playing": False}
    assert [d["name"] for d in got["devices"]] == ["iPhone", "MacBook Pro"]
    api.fail[("PUT", "/me/player/pause")] = (404, "NO_ACTIVE_DEVICE")
    assert c.post("/api/spotify/player", json={"action": "pause"}).json()["error"]["kind"] == "no_device"
    assert c.post("/api/spotify/player", json={"action": "status"}).status_code == 422
    assert c.get("/api/spotify/lockin").json()["on"] is False
    got = c.put("/api/spotify/lockin", json={"on": True, "focus": " https://open.spotify.com/playlist/abc "}).json()
    assert got["on"] is True and got["focus"] == "https://open.spotify.com/playlist/abc"
