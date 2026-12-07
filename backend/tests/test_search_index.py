"""Hybrid search (app/search_index.py): bm25 and meaning, fused by rank, kept current with its sources.

conftest's fake embedder folds a few synonyms (automobile → car, lease → housing), so a hit that only
the meaning half can make is testable without the model.
"""

import asyncio
import json
import os
from contextlib import contextmanager

import pytest

from app import console_tools as ct, indexer, search_index as si, sessions


def _rec(role, content):
    return json.dumps({"type": role, "message": {"role": role, "content": content}})


@pytest.fixture
def store(tmp_path, monkeypatch):
    sdir = tmp_path / "sessions"
    sdir.mkdir()
    monkeypatch.setattr(sessions, "project_dir", lambda: sdir)
    monkeypatch.setattr(indexer, "INDEX_DB", tmp_path / "index.db")

    @contextmanager
    def real_session():
        con = indexer.connect()
        try:
            yield con
        finally:
            con.close()
    monkeypatch.setattr(indexer, "session", real_session)

    def session(name, lines, mtime):
        p = sdir / f"{name}.jsonl"
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.utime(p, (mtime, mtime))
        return p

    def note(path, body, mtime=1000.0):
        with indexer.session() as con, con:
            con.execute("INSERT OR REPLACE INTO notes (path, title, mtime, frontmatter) VALUES (?,?,?,'{}')",
                        (path, os.path.basename(path).removesuffix(".md"), mtime))
            con.execute("INSERT OR REPLACE INTO note_text (path, body) VALUES (?,?)", (path, body))

    session("aaaaaaaa-1111", [_rec("user", "should I sign the lease on the place near campus?"),
                              _rec("assistant", [{"type": "text", "text": "Sign it if the deposit is back by May."}])],
            1000)
    session("bbbbbbbb-2222", [_rec("user", "my car needs an oil change"),
                              _rec("assistant", [{"type": "tool_use", "name": "task_create",
                                                  "input": {"title": "oil change"}}])], 2000)
    session("cccccccc-3333", [_rec("user", "unrelated question"),
                              _rec("assistant", [{"type": "text", "text": "unrelated answer"}])], 3000)
    note("Projects/Kestrel.md", "The dashboard over the vault.")
    note("Life/Moving.md", "Notes on the apartment hunt and what rent we can do.")
    return {"session": session, "note": note, "dir": sdir}


def _refs(q, kind="session"):
    return [h["ref"][:8] if kind == "session" else h["ref"] for h in si.search(q, kind)["hits"]]


def test_keywords_rank_and_a_paraphrase_finds_it_too(store):
    assert _refs("oil change") == ["bbbbbbbb"]
    # No shared word: "housing" reaches the lease session only through meaning.
    assert _refs("housing") == ["aaaaaaaa"]
    assert _refs("automobile maintenance") == ["bbbbbbbb"]


def test_tool_calls_match_by_name_and_argument(store):
    assert _refs("task_create") == ["bbbbbbbb"]


def test_notes_are_their_own_scope(store):
    assert _refs("flat to rent", "note") == ["Life/Moving.md"]
    assert _refs("dashboard", "note") == ["Projects/Kestrel.md"]
    assert "Life/Moving.md" not in _refs("oil change", "note")


def test_the_index_follows_its_sources(store):
    assert _refs("transmission") == []
    store["session"]("bbbbbbbb-2222", [_rec("user", "the transmission is slipping")], 4000)
    assert _refs("transmission") == ["bbbbbbbb"]
    assert _refs("oil change") == [], "a rewritten session's old passages go"
    (store["dir"] / "bbbbbbbb-2222.jsonl").unlink()
    assert _refs("transmission") == []
    store["note"]("Life/Moving.md", "We signed for the studio.", mtime=2000.0)
    assert _refs("studio", "note") == ["Life/Moving.md"]


def test_each_match_says_which_half_found_it(store):
    hit = si.search("lease", "session")["hits"][0]
    assert hit["matches"][0]["keyword"] and hit["matches"][0]["meaning"]
    hit = si.search("housing", "session")["hits"][0]
    assert not hit["matches"][0]["keyword"] and hit["matches"][0]["meaning"]


def test_rank_fusion_rewards_agreement():
    scores = si.fuse([1, 2, 3], [3, 4])
    assert max(scores, key=scores.get) == 3
    assert scores[1] > scores[4]


def test_fts_query_quotes_content_words_only():
    assert si.fts_query('c++ AND "x" near-by') == '"near"'
    assert si.fts_query("where should I live next year") == '"live" OR "next" OR "year"'
    assert si.fts_query("what is it") == ""


def test_one_generic_word_in_common_is_not_a_keyword_hit(store):
    store["session"]("dddddddd-4444", [_rec("user", "read the next page of the report")], 5000)
    assert "dddddddd" not in _refs("next semester housing")
    assert "dddddddd" in _refs("next page")


def test_chunks_cut_near_a_sentence_end():
    text = ("One sentence here. " * 100).strip()
    parts = si.chunks_of(text, size=300, overlap=50)
    assert all(len(p) <= 300 for p in parts) and len(parts) > 5
    assert all(p.endswith(".") for p in parts[:-1])
    assert si.chunks_of("  ") == []


def test_without_the_model_keywords_still_answer(store, monkeypatch):
    class Missing(si.Embedder):
        def ready(self):
            return False
    monkeypatch.setattr(si, "EMBED", Missing())
    monkeypatch.setattr(si, "_kick", lambda: None)
    out = si.search("oil change", "session")
    assert [h["ref"][:8] for h in out["hits"]] == ["bbbbbbbb"]
    assert "downloading" in out["note"]


def test_the_tool_reads_both_scopes(store):
    text = asyncio.run(ct.chat_search.handler({"query": "housing", "scope": "notes"}))["content"][0]["text"]
    assert "Life/Moving.md" in text and "notes for" in text
    text = asyncio.run(ct.chat_search.handler({"query": "lease"}))["content"][0]["text"]
    assert "aaaaaaaa" in text and "user:" in text
    bad = asyncio.run(ct.chat_search.handler({"query": "x", "scope": "email"}))
    assert bad.get("is_error")
