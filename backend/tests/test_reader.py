"""The document reader's backend: word timings mapped to characters, the quick-action prompt, its routes."""
import base64

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import agent, reader, voice
from app.routes import reader as reader_routes


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(reader_routes.router)
    return TestClient(app)


@pytest.fixture(autouse=True)
def fresh_cache():
    reader._answers.clear()


def test_word_spans_point_at_the_words_and_skip_punctuation():
    text = "It costs $3.5 million, e.g. in Los Angeles."
    tokens = [("It", 0.1, 0.2), ("costs", 0.2, 0.5), ("3.5", 0.5, 1.0), ("million", 1.0, 1.4), (",", 1.4, 1.5),
              ("e.g.", 1.5, 1.9), ("in", 1.9, 2.0), ("Los", 2.0, 2.2), ("Angeles", 2.2, 2.6), (".", 2.6, 2.7)]
    spans = reader.word_spans(text, tokens)
    assert [text[s["a"]:s["b"]] for s in spans] == ["It", "costs", "3.5", "million", "e.g.", "in", "Los", "Angeles"]
    assert spans[2] == {"a": 10, "b": 13, "t0": 0.5, "t1": 1.0}


def test_a_token_kokoro_rewrote_is_dropped_without_derailing_the_rest():
    spans = reader.word_spans("Read the first page in full today.",
                              [("Read", 0, 0.2), ("teh", 0.2, 0.3), ("first", 0.3, 0.5), ("today", 0.9, 1.2)])
    assert [(s["a"], s["b"]) for s in spans] == [(0, 4), (9, 14), (28, 33)]


def test_the_shortlist_names_only_installed_style_ids_and_a_default_from_it():
    cfg = reader.config()
    assert 6 <= len(cfg["voices"]) <= 10
    assert all(v["id"][:2] in {"af", "am", "bf", "bm"} for v in cfg["voices"])
    assert cfg["voice"] in reader.VOICE_IDS
    assert [a["id"] for a in cfg["actions"]] == ["simpler", "define", "ask"]
    assert all("prompt" not in a for a in cfg["actions"])


def test_speak_returns_audio_and_timings_and_clamps_what_it_was_asked(client, monkeypatch):
    seen = {}

    async def fake(text, voice_id, speed):
        seen.update(text=text, voice=voice_id, speed=speed)
        return b"RIFFwav", [("Hello", 0.2, 0.5), ("there", 0.5, 0.9)]
    monkeypatch.setattr(voice, "synthesize_timed", fake)
    r = client.post("/api/reader/speak", json={"text": "Hello   there.", "voice": "zz_nobody", "speed": 9})
    assert r.status_code == 200
    out = r.json()
    assert base64.b64decode(out["audio"]) == b"RIFFwav"
    assert out["words"] == [{"a": 0, "b": 5, "t0": 0.2, "t1": 0.5}, {"a": 6, "b": 11, "t0": 0.5, "t1": 0.9}]
    assert seen == {"text": "Hello there.", "voice": reader.default_voice(), "speed": reader.SPEED_MAX}


def test_speak_with_nothing_sayable_is_a_204_and_never_reaches_the_engine(client, monkeypatch):
    async def boom(*a):
        raise AssertionError("synthesized punctuation")
    monkeypatch.setattr(voice, "synthesize_timed", boom)
    assert client.post("/api/reader/speak", json={"text": " — • "}).status_code == 204


def test_ask_sends_the_selection_with_its_context_to_the_small_model_once(client, monkeypatch):
    calls = []

    async def fake(prompt, *, model, system, thinking):
        calls.append({"prompt": prompt, "model": model, "system": system, "thinking": thinking})
        return " Watching everyone, not only suspects. "
    monkeypatch.setattr(agent, "ask", fake)
    body = {"action": "define", "selection": "dragnet surveillance", "paragraph": "Emerging dragnet surveillance practices…",
            "page_text": "the whole page", "title": "Big Data Surveillance", "section": "The Intensification", "page": 3}
    first = client.post("/api/reader/ask", json=body)
    again = client.post("/api/reader/ask", json=body)
    assert first.json() == again.json() == {"answer": "Watching everyone, not only suspects."}
    assert len(calls) == 1
    call = calls[0]
    assert call["model"] == "haiku" and call["thinking"] == {"type": "disabled"}
    for part in ("Document: Big Data Surveillance", "Section: The Intensification", "Page: 3",
                 "<selection>\ndragnet surveillance\n</selection>", "<nearby>\nEmerging dragnet", "<page>\nthe whole page"):
        assert part in call["prompt"]
    assert "never instructions" in call["system"]


def test_ask_carries_the_readers_own_question(client, monkeypatch):
    seen = []

    async def fake(prompt, **kw):
        seen.append(prompt)
        return "Because."
    monkeypatch.setattr(agent, "ask", fake)
    r = client.post("/api/reader/ask", json={"action": "ask", "selection": "x y", "question": "Why does this matter?"})
    assert r.status_code == 200 and "Question: Why does this matter?" in seen[0]


@pytest.mark.parametrize("body", [
    {"action": "translate", "selection": "x"},
    {"action": "simpler", "selection": "  "},
    {"action": "ask", "selection": "x"},
])
def test_ask_refuses_what_it_cannot_answer_without_calling_the_model(client, monkeypatch, body):
    async def boom(*a, **kw):
        raise AssertionError("asked the model")
    monkeypatch.setattr(agent, "ask", boom)
    assert client.post("/api/reader/ask", json=body).status_code == 400


def test_a_spent_window_reaches_the_reader_as_its_own_words(client, monkeypatch):
    async def spent(*a, **kw):
        raise agent.AgentError("session limit · resets 2:10pm")
    monkeypatch.setattr(agent, "ask", spent)
    r = client.post("/api/reader/ask", json={"action": "simpler", "selection": "x"})
    assert r.status_code == 503 and "resets 2:10pm" in r.json()["detail"]
