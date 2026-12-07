"""Settings → Voice → Microphone off: no mic anywhere, read-aloud untouched, kept across restarts."""

import pytest

from app import db, permissions, voice


@pytest.fixture
def client(router_client):
    return router_client(voice.router)


def test_on_by_default_and_the_choice_lives_in_app_db(dbfile):
    assert voice.mic_enabled() is True
    db.set_pref(voice.MIC_PREF, "0")
    assert voice.mic_enabled() is False
    with db.session() as con:
        assert con.execute("SELECT value FROM prefs WHERE key=?", (voice.MIC_PREF,)).fetchone()[0] == "0"


def test_off_hides_every_mic_capability_but_not_read_aloud(client, monkeypatch):
    monkeypatch.setattr(voice, "wake_ready", lambda spec=None: True)
    monkeypatch.setattr(voice, "kokoro_ready", lambda: True)
    on = client.get("/api/voice/status").json()
    assert on["mic"] is True and on["wake"] is True
    assert client.post("/api/voice/mic", json={"on": False}).json() == {"mic": False}
    off = client.get("/api/voice/status").json()
    assert off["mic"] is False and off["stt"] is False and off["wake"] is False
    assert off["tts"] is True, "speech out doesn't depend on the microphone"
    assert client.post("/api/voice/mic", json={"on": True}).json() == {"mic": True}


def test_the_voice_socket_refuses_while_off(client):
    db.set_pref(voice.MIC_PREF, "0")
    with client.websocket_connect("/ws/voice") as ws:
        msg = ws.receive_json()
    assert msg["type"] == "status" and "off in Settings" in msg["text"]


def test_setup_says_not_needed_and_offers_nothing(dbfile):
    db.set_pref(voice.MIC_PREF, "0")
    state, detail = permissions.microphone()
    assert state == permissions.NOT_NEEDED and "Voice is off" in detail
    need = permissions.NEEDS["microphone"]
    assert permissions.action(need, state) is None
    assert permissions.row(need)["state"] == "not_needed"
