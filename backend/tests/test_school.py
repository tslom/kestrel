"""School next moves and the GPA projection (app/school.py): arithmetic over weights, scores and due dates."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import date

import frontmatter
import pytest

from app import courses, indexer, school, study

BIO = {"type": "course", "code": "BIO 101", "title": "Cell Biology", "term": "fall-2031", "units": 4,
       "grading": [{"category": "Homework", "weight": 25}, {"category": "Midterm 1", "weight": 20},
                   {"category": "Midterm 2", "weight": 20}, {"category": "Final", "weight": 30},
                   {"category": "Participation", "weight": 5}]}
HIST = {"type": "course", "code": "HIST 210", "title": "Modern History", "term": "fall-2031", "units": 2,
        "grading": [{"category": "Portfolio", "weight": 60, "match": "portfolio, pp"},
                    {"category": "Assignments", "weight": 40, "match": "rsp"}]}


@pytest.fixture
def term(monkeypatch, tmp_path, dbfile):
    monkeypatch.setattr(courses, "current_term", lambda today=None: "fall-2031")
    monkeypatch.setattr(courses, "VAULT_PATH", tmp_path)
    monkeypatch.setattr(indexer, "rebuild", lambda *a, **k: None)
    # Routes run in a worker thread, so this index can't be the shared in-memory one.
    notes = sqlite3.connect(":memory:", check_same_thread=False)
    notes.row_factory = sqlite3.Row
    notes.execute("CREATE TABLE notes (path TEXT, title TEXT, frontmatter TEXT)")

    @contextmanager
    def session():
        yield notes
    monkeypatch.setattr(indexer, "session", session)
    for meta in (BIO, HIST):
        rel = f"usc/{meta['code'].replace(' ', '-')}.md"
        (tmp_path / "usc").mkdir(exist_ok=True)
        (tmp_path / rel).write_text(frontmatter.dumps(frontmatter.Post("notes", **meta)), encoding="utf-8")
        notes.execute("INSERT INTO notes VALUES (?,?,?)", (rel, meta["code"], json.dumps(meta)))
    monkeypatch.setattr(study, "schedule", lambda code: {"code": code})
    monkeypatch.setattr(study, "exams", lambda sched: [{"date": date(2026, 12, 16), "label": "Final Exam"}]
                        if sched["code"] == "BIO 101" else [])
    return tmp_path


def test_weights_parse_and_must_add_up():
    assert school.parse_grading("Homework 25%; Midterm 1 20%; Midterm 2: 20; Final 30%, Participation 5") == [
        {"category": "Homework", "weight": 25.0}, {"category": "Midterm 1", "weight": 20.0},
        {"category": "Midterm 2", "weight": 20.0}, {"category": "Final", "weight": 30.0},
        {"category": "Participation", "weight": 5.0}]
    with pytest.raises(school.SchoolError, match="add up to 90"):
        school.parse_grading("Homework 50%; Final 40%")
    with pytest.raises(school.SchoolError, match="can't read"):
        school.parse_grading("Homework; Final 100")


def test_an_item_lands_in_its_most_specific_category():
    g = school._grading(BIO)
    assert school.category_of("Homework 9", g)["category"] == "Homework"
    assert school.category_of("HW10", g)["category"] == "Homework"
    assert school.category_of("Midterm 2", g)["category"] == "Midterm 2"
    assert school.category_of("Final Exam", g)["category"] == "Final"
    assert school.category_of("RSP-24: PP4 Rough Draft", school._grading(HIST))["category"] == "Assignments"
    assert school.category_of("Trees reading", g) is None


def test_the_projection_is_weights_times_scores_and_assumes_the_rest(term):
    school.record("BIO 101", "Homework 1", 9, 10, source="gradescope")
    school.record("BIO 101", "Homework 2", 10, 10)
    school.record("BIO 101", "Midterm 1", 40, 50)
    school.record("BIO 101", "Midterm 1", 45, 50, source="gradescope")   # a regrade replaces it
    out = school.projection(assume=80)
    bio = next(c for c in out["courses"] if c["code"] == "BIO 101")
    used = {c["category"]: c["used"] for c in bio["categories"]}
    assert used == {"Homework": 95.0, "Midterm 1": 90.0, "Midterm 2": 80.0, "Final": 80.0, "Participation": 80.0}
    # 25*95 + 20*90 + 20*80 + 30*80 + 5*80 = 8575 → 85.75%
    assert bio["percent"] == 85.8 and bio["letter"] == "B" and bio["graded_share"] == 45
    hist = next(c for c in out["courses"] if c["code"] == "HIST 210")
    assert hist["percent"] == 80.0 and hist["letter"] == "B-"
    # (4 * 3.0 + 2 * 2.7) / 6
    assert out["gpa"] == 2.9 and out["units"] == 6


def test_a_contract_graded_course_counts_its_expected_letter():
    out = school.project_course({"code": "HIST 210", "units": 4, "expected_letter": "b"}, [], 85)
    assert (out["letter"], out["points"], out["percent"], out["has_weights"]) == ("B", 3.0, None, False)


def test_a_course_cutoff_table_replaces_the_scale():
    assert school.letter(86, {"A": 90, "A-": 85, "B+": 80}) == ("A-", 3.7)
    assert school.letter(86) == ("B", 3.0)
    assert school.letter(12, {"A": 90}) == ("F", 0.0)


def test_next_moves_rank_weight_over_days_and_skip_what_was_handed_in(term, con):
    rows = [("u1", "2026-12-02", "due", "RSP-25: Reflection", "HIST-210"),
            ("u2", "2026-12-02", "due", "OPTIONAL Make-Up Attendance 1", "HIST-210"),
            ("u3", "2026-12-04", "due", "Homework 10", "BIO-101"),
            ("u4", "2026-12-03", "due", "Homework 9", "BIO-101"),
            ("u5", "2026-11-20", "due", "Homework 8", "BIO-101"),
            ("u6", "2026-12-11", "due", "PP4 and Final Portfolio", "HIST-210")]
    with con:
        con.executemany("INSERT INTO coursework_items (uid, day, kind, title, course_code, fetched_at)"
                        " VALUES (?,?,?,?,?, 'x')", rows)
        con.execute("INSERT INTO emails (msg_id, thread_id, day, received_at, subject, snippet, refreshed_at)"
                    " VALUES ('m1', 't1', '2026-11-30', '2026-11-30T10:00', "
                    "'[BIO 101 on Gradescope] Successfully submitted to Homework 9', '', 'x')")
    moves = school.next_moves(today=date(2026, 12, 1), limit=5)
    titles = [m["title"] for m in moves]
    assert "Homework 9" not in titles, "submitted"
    assert not any(t.startswith("OPTIONAL") for t in titles) and "Homework 8" not in titles
    # Portfolio: 60% over 10 days × 2/4 units = 3.0; the final: 30% / 15 days = 2.0;
    # one homework of 3 in the feed: 8.3% / 3 days = 2.8; one assignment: 40% / 1 day × 0.5 = 20.
    assert titles[0] == "RSP-25: Reflection"
    assert set(titles[1:]) == {"PP4 and Final Portfolio", "Homework 10", "Final Exam"}
    final = next(m for m in moves if m["kind"] == "exam")
    assert final["why"] == "30.0% of the grade, in 15 days"


def test_grading_goes_on_the_note(term):
    said = school.set_grading("bio101", "Homework 30%; Final 70%")
    assert said == "BIO 101 grading: Homework 30%; Final 70%"
    meta = frontmatter.load(term / "usc/BIO-101.md").metadata
    assert meta["grading"] == [{"category": "Homework", "weight": 30.0}, {"category": "Final", "weight": 70.0}]
    assert meta["office_hours"] if "office_hours" in meta else True


def test_the_tool_records_a_batch_and_names_what_failed(term):
    import asyncio

    from app import console_tools as ct
    r = asyncio.run(ct.grade_record.handler({"code": "BIO 101", "source": "gradescope", "items": [
        {"item": "Homework 9", "score": 38, "out_of": 40},
        {"item": "Midterm 2", "score": 41, "out_of": 50},
        {"item": "Homework 10", "score": 5, "out_of": 0}]}))
    text = r["content"][0]["text"]
    assert "Homework 9: 95.0% (Homework)" in text and "Midterm 2: 82.0% (Midterm 2)" in text
    assert "FAILED: Homework 10" in text and not r.get("is_error")
    assert {g["item"] for g in school.grades()} == {"Homework 9", "Midterm 2"}


def test_routes(term, router_client):
    client = router_client(school.router)
    assert client.get("/api/school/projection?assume=101").status_code == 400
    assert client.get("/api/school/projection").json()["assume"] == 85
    assert client.post("/api/school/grading/BIO 101", json={"text": "Final 50%"}).status_code == 400
    assert "moves" in client.get("/api/school/next").json()
