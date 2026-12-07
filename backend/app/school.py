"""School next moves and the GPA projection: arithmetic over due dates, syllabus weights and recorded scores.

Weights are each course note's `grading:` frontmatter; scores are `course_grades` rows (read off Gradescope
or Brightspace in Chrome, or said by the user); due dates are the coursework provider's; exams are the
syllabus's (study.exams). No model call anywhere. Design: DESIGN.md → `app/school.py`.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import courses, db, indexer

router = APIRouter(prefix="/api/school")

HORIZON_DAYS = 21
DEFAULT_ASSUME = 85.0
# USC's letter scale; a note's `cutoffs:` (letter: lowest percent) replaces it for that course.
SCALE = [("A", 93, 4.0), ("A-", 90, 3.7), ("B+", 87, 3.3), ("B", 83, 3.0), ("B-", 80, 2.7),
         ("C+", 77, 2.3), ("C", 73, 2.0), ("C-", 70, 1.7), ("D+", 67, 1.3), ("D", 63, 1.0),
         ("D-", 60, 0.7), ("F", 0, 0.0)]
POINTS = {letter: pts for letter, _, pts in SCALE}
# Words that put a due item or a grade in a category when the note gives no `match:` list.
_ALIASES = {"homework": ("homework", "hw", "problem set", "pset"), "lab": ("lab",),
            "quiz": ("quiz",), "project": ("project",), "participation": ("participation", "attendance"),
            "final": ("final",), "midterm": ("midterm", "exam")}


_MAJOR = re.compile(r"\b(final|portfolio|project|exam|midterm)\b", re.I)


class SchoolError(ValueError):
    """Bad input a caller can fix; the message says how."""


# ---------- weights

def parse_grading(text: str) -> list[dict]:
    """'Homework 27%; Midterm 1 20%; Final 28%' -> [{category, weight}]; weights must total 100."""
    parts = [p.strip() for p in re.split(r"[;\n]|,(?=\s*[A-Za-z])", text or "") if p.strip()]
    out = []
    for p in parts:
        m = re.fullmatch(r"(.+?)[\s:=]+(\d+(?:\.\d+)?)\s*%?", p)
        if not m:
            raise SchoolError(f"can't read {p!r}: write each as 'Category 25%'")
        out.append({"category": m.group(1).strip(" :-"), "weight": float(m.group(2))})
    total = sum(c["weight"] for c in out)
    if out and abs(total - 100) > 0.5:
        raise SchoolError(f"weights add up to {total:g}%, not 100%")
    return out


def _grading(meta: dict) -> list[dict]:
    raw = meta.get("grading") or []
    out = []
    for c in raw if isinstance(raw, list) else []:
        if isinstance(c, dict) and c.get("category") and c.get("weight") is not None:
            match = c.get("match") or []
            match = [m.strip().lower() for m in (match.split(",") if isinstance(match, str) else match) if m]
            # `count`: how many items share the weight, when the syllabus says (4 project+exam pairs).
            count = int(c["count"]) if str(c.get("count") or "").isdigit() and int(c["count"]) > 0 else None
            out.append({"category": str(c["category"]), "weight": float(c["weight"]), "match": match,
                        "count": count})
    return out


def _words(category: str, match: list[str]) -> tuple[str, ...]:
    if match:
        return tuple(match)
    low = category.lower()
    base = next((v for k, v in _ALIASES.items() if k in low), ())
    return (low, *base)


def category_of(title: str, grading: list[dict]) -> dict | None:
    """The grading category a due item or score belongs to: the most specific name it contains."""
    low = (title or "").lower()
    best, best_len = None, 0
    for c in grading:
        for w in _words(c["category"], c["match"]):
            if re.search(rf"\b{re.escape(w)}", low) and len(w) > best_len:
                best, best_len = c, len(w)
    return best


def _course_notes(term: str | None = None) -> list[dict]:
    want = term or courses.current_term()
    rows = []
    with indexer.session() as con:
        for r in con.execute("SELECT path, frontmatter FROM notes ORDER BY path"):
            meta = json.loads(r["frontmatter"] or "{}")
            if meta.get("type") == "course" and (meta.get("term") in (None, want)):
                rows.append({"path": r["path"], **meta})
    return rows


def set_grading(code: str, text: str) -> str:
    """Write a course's weights to its note (the note is their one home)."""
    weights = parse_grading(text)
    path, post = courses.find_course(code)
    post.metadata["grading"] = [{"category": c["category"], "weight": c["weight"]} for c in weights]
    courses.save(path, post)
    return f"{post.metadata.get('code', code)} grading: " + "; ".join(
        f"{c['category']} {c['weight']:g}%" for c in weights)


# ---------- scores

def record(code: str, item: str, score: float, out_of: float, *, category: str | None = None,
           source: str = "user", source_ref: str | None = None, term: str | None = None) -> dict:
    """One score, replacing an earlier one for the same item (a regrade, a re-read)."""
    item = (item or "").strip()
    if not item:
        raise SchoolError("which assignment? pass its name as the course shows it")
    if out_of is None or float(out_of) <= 0 or score is None or float(score) < 0:
        raise SchoolError("score needs a number of points and a positive out_of")
    path, post = courses.find_course(code)
    meta = post.metadata
    grading = _grading(meta)
    cat = category or (c["category"] if (c := category_of(item, grading)) else None)
    now = datetime.now().isoformat(timespec="seconds")
    with db.session() as con, con:
        con.execute(
            "INSERT INTO course_grades (term, course, item, category, score, out_of, source, source_ref,"
            " recorded_at) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(term, course, item) DO UPDATE SET"
            " category=excluded.category, score=excluded.score, out_of=excluded.out_of,"
            " source=excluded.source, source_ref=excluded.source_ref, recorded_at=excluded.recorded_at",
            (term or meta.get("term") or courses.current_term(), courses.course_key(meta.get("code") or code),
             item, cat, float(score), float(out_of), source, source_ref, now))
    return {"course": meta.get("code") or code, "item": item, "category": cat,
            "percent": round(100 * float(score) / float(out_of), 1)}


def grades(term: str | None = None) -> list[dict]:
    with db.session() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM course_grades WHERE term=? ORDER BY course, recorded_at",
            (term or courses.current_term(),))]


# ---------- projection

def letter(percent: float, cutoffs: dict | None = None) -> tuple[str, float]:
    scale = SCALE
    if isinstance(cutoffs, dict) and cutoffs:
        scale = sorted(((k, float(v), POINTS.get(k, 0.0)) for k, v in cutoffs.items()),
                       key=lambda s: -s[1]) + [("F", 0, 0.0)]
    for name, low, pts in scale:
        if percent >= low:
            return name, pts
    return "F", 0.0


def project_course(meta: dict, rows: list[dict], assume: float) -> dict:
    """Category averages from recorded scores, `assume` for a category with none, weighted to a percent."""
    grading = _grading(meta)
    cats = []
    for c in grading:
        mine = [r for r in rows if (r["category"] or "").lower() == c["category"].lower()]
        got = sum(r["score"] for r in mine)
        out = sum(r["out_of"] for r in mine)
        avg = 100 * got / out if out else None
        cats.append({"category": c["category"], "weight": c["weight"], "graded": len(mine),
                     "average": round(avg, 1) if avg is not None else None,
                     "used": round(avg if avg is not None else assume, 1)})
    unplaced = [r["item"] for r in rows if not r["category"]
                or all(r["category"].lower() != c["category"].lower() for c in grading)]
    weight = sum(c["weight"] for c in cats)
    percent = sum(c["weight"] * c["used"] for c in cats) / weight if weight else None
    graded_weight = sum(c["weight"] for c in cats if c["graded"])
    name, pts = letter(percent, meta.get("cutoffs")) if percent is not None else (None, None)
    # A contract-graded course has no weights; its note's expected letter stands in.
    if name is None and str(meta.get("expected_letter") or "").upper() in POINTS:
        name = str(meta["expected_letter"]).upper()
        pts = POINTS[name]
    return {"code": meta.get("code"), "title": meta.get("title"), "units": float(meta.get("units") or 0),
            "categories": cats, "percent": round(percent, 1) if percent is not None else None,
            "letter": name, "points": pts, "graded_share": round(graded_weight, 1),
            "unplaced": unplaced, "has_weights": bool(cats)}


def projection(assume: float = DEFAULT_ASSUME, term: str | None = None) -> dict:
    """Every course projected, and the units-weighted GPA over those with weights."""
    if not 0 <= assume <= 100:
        raise SchoolError("assume is a percent, 0 to 100")
    by_course: dict[str, list[dict]] = {}
    for r in grades(term):
        by_course.setdefault(r["course"], []).append(r)
    out = [project_course(m, by_course.get(courses.course_key(m.get("code")), []), assume)
           for m in _course_notes(term)]
    counted = [c for c in out if c["points"] is not None and c["units"] > 0]
    units = sum(c["units"] for c in counted)
    gpa = round(sum(c["points"] * c["units"] for c in counted) / units, 2) if units else None
    return {"assume": assume, "courses": out, "gpa": gpa, "units": units}


# ---------- next moves

def _submitted(con, since: str) -> list[str]:
    """Submission receipts in mail (Brightspace folders, Gradescope): what's already handed in."""
    rows = con.execute("SELECT subject, snippet FROM emails WHERE day >= ? AND ("
                       "subject LIKE '%Successfully submitted%' OR subject = 'Submission receipt')",
                       (since,)).fetchall()
    out = []
    for r in rows:
        text = f"{r['subject']} {r['snippet'] or ''}"
        if m := re.search(r"submitted to (.+?)(?:,|$)", r["subject"]):
            out.append(m.group(1).strip().lower())
        elif m := re.search(r"assignment folder (.+?) was success", text):
            out.append(m.group(1).strip().lower())
    return out


def _done(title: str, submitted: list[str]) -> bool:
    low = title.lower()
    return any(s and (s in low or low in s) for s in submitted)


def next_moves(today: date | None = None, limit: int = 3, horizon: int = HORIZON_DAYS) -> list[dict]:
    """The next `limit` school moves, ranked by grade weight over days left.

    A due item's weight is its category's share split across that category's items in the feed;
    an exam is its category's weight whole, so a 28% final two weeks out outranks a 1% worksheet."""
    from . import study
    today = today or date.fromisoformat(db.day_key())
    end = today + timedelta(days=horizon)
    notes = {courses.course_key(m.get("code")): m for m in _course_notes()}
    with db.session() as con:
        items = [dict(r) for r in con.execute(
            "SELECT * FROM coursework_items WHERE kind='due' ORDER BY day")]
        submitted = _submitted(con, (today - timedelta(days=60)).isoformat())
    moves = []
    per_cat: dict[tuple[str, str], int] = {}
    for it in items:
        meta = notes.get(courses.course_key(it["course_code"]))
        if meta and (c := category_of(it["title"], _grading(meta))):
            per_cat[(it["course_code"], c["category"])] = per_cat.get((it["course_code"], c["category"]), 0) + 1
    for it in items:
        day = date.fromisoformat(it["day"])
        if not today <= day <= end or _done(it["title"], submitted) or it["title"].upper().startswith("OPTIONAL"):
            continue
        meta = notes.get(courses.course_key(it["course_code"])) or {}
        c = category_of(it["title"], _grading(meta))
        if c:
            weight = c["weight"] / (c["count"] or per_cat[(it["course_code"], c["category"])])
        else:
            # No weights (a contract-graded course): an even share of its due items, a capstone five shares.
            share = 100 / max(1, sum(1 for x in items if x["course_code"] == it["course_code"]))
            weight = share * (5 if _MAJOR.search(it["title"]) else 1)
        moves.append(_move("due", it["course_code"], it["title"], day, it.get("start"), weight,
                           c["category"] if c else None, meta, today, it.get("url")))
    for key, meta in notes.items():
        try:
            exams = study.exams(study.schedule(meta.get("code")))
        except Exception as e:  # a course with no readable syllabus has no dated exams
            print(f"[school] exams for {meta.get('code')}: {e}")
            continue
        for ex in exams:
            day = ex["date"] if isinstance(ex["date"], date) else date.fromisoformat(str(ex["date"]))
            if not today <= day <= end:
                continue
            c = category_of(ex["label"], _grading(meta))
            moves.append(_move("exam", meta.get("code"), ex["label"], day, None,
                               c["weight"] / (c["count"] or 1) if c else 10.0, c["category"] if c else None,
                               meta, today, None))
    moves.sort(key=lambda m: -m["score"])
    return moves[:limit]


def _move(kind: str, code: str, title: str, day: date, start: str | None, weight: float,
          category: str | None, meta: dict, today: date, url: str | None) -> dict:
    days = (day - today).days
    units = float(meta.get("units") or 4) / 4
    score = weight * units / max(days, 0.5)
    return {"kind": kind, "course": code, "title": title, "day": day.isoformat(), "start": start,
            "days": days, "weight": round(weight, 2), "category": category, "url": url,
            "score": round(score, 4),
            "why": (f"{weight:.1f}% of the grade" if category else f"about {weight:.0f}% (no syllabus weights)") + ", "
                   + ("today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days")}


# ---------- routes

@router.get("/next")
def get_next(limit: int = 3):
    return {"moves": next_moves(limit=max(1, min(limit, 10)))}


@router.get("/projection")
def get_projection(assume: float = DEFAULT_ASSUME):
    try:
        return projection(assume)
    except SchoolError as e:
        raise HTTPException(400, str(e))


class Grading(BaseModel):
    text: str


@router.post("/grading/{code}")
def post_grading(code: str, body: Grading):
    try:
        return {"said": set_grading(code, body.text)}
    except (SchoolError, courses.CourseError) as e:
        raise HTTPException(400, str(e))


def as_of() -> dict[str, Any]:
    """For the brief or a tool: the moves and the GPA in one read."""
    return {"moves": next_moves(), "projection": projection()}
