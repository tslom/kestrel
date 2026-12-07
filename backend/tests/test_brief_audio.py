"""The brief read aloud (`/api/brief/{day}/audio`), past briefs, and the text Kokoro is given."""

import pytest

from app import brief

BODY = ("**Busy Monday: rain at 2pm.**\n\n## Calendar\n- 9am lab\n- Gym at 6pm!\n\n"
        "## Tasks\n- Call the dentist")


@pytest.fixture
def briefs(con):
    con.executemany("INSERT INTO daily_brief (day, status, body, generated_at, started_at)"
                    " VALUES (?,?,?,?,'2026-01-01T08:00:00')", [
                        ("2026-11-30", "ready", BODY, "2026-11-30T08:00:00"),
                        ("2026-11-29", "error", None, None),
                        ("2026-10-27", "ready", "**Packed day.**", "2026-10-27T08:00:00"),
                    ])
    con.commit()


@pytest.fixture
def speech(monkeypatch, tmp_path):
    said = []

    async def fake(text):
        said.append(text)
        return b"RIFF-fake-wav"
    monkeypatch.setattr(brief.voice, "synthesize_long", fake)
    monkeypatch.setattr(brief, "AUDIO_DIR", tmp_path / "brief_audio")
    return said


def test_every_heading_and_bullet_is_its_own_sentence():
    text = brief.spoken(BODY)
    assert "Calendar." in text and "Tasks." in text
    assert "Gym at six o'clock in the evening!" in text or "Gym at 6pm!" in text
    assert "Call the dentist." in text
    assert "*" not in text and "#" not in text


def test_history_lists_written_briefs_newest_first(briefs, router_client):
    client = router_client(brief.router)
    days = client.get("/api/brief/history").json()
    assert [d["day"] for d in days] == ["2026-11-30", "2026-10-27"]
    assert days[0]["lede"] == "Busy Monday: rain at 2pm."


def test_a_past_day_is_read_never_generated(briefs, router_client):
    client = router_client(brief.router)
    assert client.get("/api/brief/day/2026-10-27").json()["body"] == "**Packed day.**"
    assert client.get("/api/brief/day/2026-01-01").status_code == 404
    assert client.get("/api/brief/day/..%2F..%2Fetc").status_code in (400, 404)


def test_audio_is_rendered_once_and_cached(briefs, speech, router_client):
    client = router_client(brief.router)
    r = client.get("/api/brief/2026-11-30/audio")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert r.content == b"RIFF-fake-wav"
    client.get("/api/brief/2026-11-30/audio")
    assert len(speech) == 1, "the second play reads the file"
    assert client.get("/api/brief/2026-11-30/audio", headers={"Range": "bytes=0-3"}).status_code == 206


def test_a_regenerated_brief_replaces_its_audio(briefs, speech, router_client, con):
    client = router_client(brief.router)
    client.get("/api/brief/2026-11-30/audio")
    con.execute("UPDATE daily_brief SET body='**New.**' WHERE day='2026-11-30'")
    con.commit()
    client.get("/api/brief/2026-11-30/audio")
    assert len(speech) == 2
    assert len(list(brief.AUDIO_DIR.glob("2026-11-30-*.wav"))) == 1


def test_audio_for_an_unwritten_brief_or_no_voice_fails_plainly(briefs, monkeypatch, tmp_path, router_client):
    client = router_client(brief.router)
    assert client.get("/api/brief/2026-11-29/audio").status_code == 409

    async def silent(text):
        return None
    monkeypatch.setattr(brief.voice, "synthesize_long", silent)
    monkeypatch.setattr(brief, "AUDIO_DIR", tmp_path / "a")
    assert client.get("/api/brief/2026-10-27/audio").status_code == 503
