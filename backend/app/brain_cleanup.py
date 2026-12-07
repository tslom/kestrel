"""The Brain's cleanup pass: duplicates and replaced facts become yes/no proposals; nothing goes silently.

Only an exact duplicate (the same claim, normalized, on two current rows) is merged without asking.
Near duplicates come from local embeddings; replaced facts from lint's model pass. Each proposal is a
pair, decided once: a declined pair is never proposed again. Design: DESIGN.md → The Brain → Cleanup.
"""

from __future__ import annotations

import itertools
from datetime import datetime
from typing import Any, Callable

from . import brain, db

# Cosine at or above which two claims read as the same fact: on the real Brain the one true pair scored 0.99, and two people applying to the same hackathon 0.94.
NEAR = 0.95
KINDS = ("merge", "supersede")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _rank(f: dict) -> tuple:
    """Which of two equal facts to keep: the user's word first, then the profile, then the older row."""
    return (f.get("verdict") != "confirmed", f["status"] != "active", not f["core"], f["id"])


def _current(con) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT * FROM brain_facts WHERE status IN ('active','pending') ORDER BY id")]


def retire(con, keep: int, drop: int) -> bool:
    """`drop` superseded by `keep`, undoable the way any supersession is (✗ on the keeper restores it)."""
    cur = con.execute("UPDATE brain_facts SET status='superseded', prior_status=status, superseded_by=?,"
                      " updated_at=? WHERE id=? AND status IN ('active','pending')",
                      (keep, _now(), drop))
    return cur.rowcount == 1


def _known(con, a: int, b: int) -> bool:
    return con.execute("SELECT 1 FROM brain_proposals WHERE (keep_id=? AND drop_id=?) OR"
                       " (keep_id=? AND drop_id=?)", (a, b, b, a)).fetchone() is not None


def propose(con, kind: str, keep: int, drop: int, reason: str, origin: str) -> int | None:
    """Queue one pair for a yes/no; None when it was already proposed (or declined) once."""
    if kind not in KINDS or keep == drop or _known(con, keep, drop):
        return None
    cur = con.execute("INSERT INTO brain_proposals (kind, keep_id, drop_id, reason, origin, status,"
                      " created_at) VALUES (?,?,?,?,?, 'open', ?)",
                      (kind, keep, drop, reason[:300], origin, _now()))
    return cur.lastrowid


def exact_duplicates(con) -> int:
    """Merge every current fact whose normalized claim another current fact already holds."""
    groups: dict[str, list[dict]] = {}
    for f in _current(con):
        groups.setdefault(brain.norm(f["claim"]), []).append(f)
    merged = 0
    for facts in groups.values():
        if len(facts) < 2:
            continue
        keep, *rest = sorted(facts, key=_rank)
        for f in rest:
            if f.get("verdict") == "confirmed" and keep.get("verdict") != "confirmed":
                continue
            merged += retire(con, keep["id"], f["id"])
    return merged


def near_duplicates(con, embed: Callable[[list[str]], list[list[float]]], near: float = NEAR) -> int:
    """Propose a merge for each pair of current facts whose claims mean the same; returns how many."""
    import numpy as np
    facts = _current(con)
    if len(facts) < 2:
        return 0
    vecs = np.asarray(embed([f["claim"] for f in facts]), dtype="float32")
    sims = vecs @ vecs.T
    proposed = 0
    for i, j in itertools.combinations(range(len(facts)), 2):
        if sims[i, j] < near:
            continue
        keep, drop = sorted((facts[i], facts[j]), key=_rank)
        where = "the same page" if keep["page"] == drop["page"] else f"{keep['page']} and {drop['page']}"
        if propose(con, "merge", keep["id"], drop["id"],
                   f"same fact twice, on {where} ({sims[i, j]:.2f} alike)", "cleanup"):
            proposed += 1
    return proposed


def open_proposals(con) -> list[dict]:
    """Open proposals whose two facts are both still current, each with the facts it names."""
    out = []
    for p in con.execute("SELECT * FROM brain_proposals WHERE status='open' ORDER BY id"):
        p = dict(p)
        rows = {r["id"]: dict(r) for r in con.execute(
            "SELECT f.id, f.claim, f.as_of, f.status, f.page, f.verdict, pg.title AS page_title"
            " FROM brain_facts f JOIN brain_pages pg ON pg.slug=f.page WHERE f.id IN (?,?)",
            (p["keep_id"], p["drop_id"]))}
        keep, drop = rows.get(p["keep_id"]), rows.get(p["drop_id"])
        if not keep or not drop or keep["status"] not in brain.CURRENT or drop["status"] not in brain.CURRENT:
            # One side was ruled on or retired some other way: the question answered itself.
            con.execute("UPDATE brain_proposals SET status='moot', decided_at=? WHERE id=?",
                        (_now(), p["id"]))
            continue
        out.append({**p, "keep": keep, "drop": drop})
    return out


def decide(con, proposal_id: int, accept: bool) -> dict:
    """The user's yes (retire the dropped fact) or no (keep both, never ask about this pair again)."""
    p = con.execute("SELECT * FROM brain_proposals WHERE id=?", (proposal_id,)).fetchone()
    if p is None:
        raise LookupError(f"no proposal {proposal_id}")
    if p["status"] != "open":
        raise ValueError(f"proposal {proposal_id} is already {p['status']}")
    done = retire(con, p["keep_id"], p["drop_id"]) if accept else False
    status = "accepted" if accept and done else "declined" if not accept else "moot"
    con.execute("UPDATE brain_proposals SET status=?, decided_at=? WHERE id=?",
                (status, _now(), proposal_id))
    return {"id": proposal_id, "status": status}


def embedder() -> Callable[[list[str]], list[list[float]]] | None:
    """search_index's model when it's on disk; without it the pass still merges exact duplicates."""
    from . import search_index
    model = search_index.EMBED
    if isinstance(model, search_index.Embedder) and not model.ready():
        return None
    return model


def run(embed: Callable[[list[str]], list[list[float]]] | None = None) -> dict[str, Any]:
    """The pass: merge exact duplicates, propose near ones. Cheap (no model call), so it runs after every ingest."""
    with db.session() as con, con:
        stats = {"merged": exact_duplicates(con), "proposed": 0}
        if embed is not None:
            stats["proposed"] = near_duplicates(con, embed)
        stats["open"] = len(open_proposals(con))
    return stats
