"""Hybrid search over past sessions and vault notes: FTS5/bm25 keywords plus local embeddings, merged by rank.

search.db is derived (transcripts and index.db are the sources), droppable and rebuilt on the next search.
Embeddings are bge-small-en-v1.5 in ONNX, downloaded on first use; nothing leaves the machine.
Design: DESIGN.md → `app/search_index.py`.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterable

from . import indexer, sessions
from .config import DATA_DIR

SEARCH_DB = DATA_DIR / "search.db"
MODEL_DIR = DATA_DIR / "models" / "bge-small-en-v1.5"
MODEL_REPO = "https://huggingface.co/Xenova/bge-small-en-v1.5/resolve/main/"
# fp32: the int8 build is slower on Apple CPUs (26/s vs 45/s measured), and CoreML can't take its dynamic shapes.
MODEL_FILES = {"model.onnx": "onnx/model.onnx", "tokenizer.json": "tokenizer.json"}
DIM = 384
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
CHUNK_CHARS = 1200
CHUNK_OVERLAP = 200
CANDIDATES = 60
RRF_K = 60
MIN_COSINE = 0.63
# More than this many unembedded chunks go to a background thread; fewer are embedded inline.
INLINE_EMBED = 80
BATCH = 16

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS sources (key TEXT PRIMARY KEY, stamp TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    kind TEXT NOT NULL,
    ref TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    speaker TEXT NOT NULL DEFAULT '',
    at REAL NOT NULL DEFAULT 0,
    text TEXT NOT NULL,
    embed INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS chunks_source ON chunks (source);
CREATE INDEX IF NOT EXISTS chunks_pending ON chunks (embed) WHERE embed = 1;
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(title, text, tokenize='porter unicode61');
CREATE VIRTUAL TABLE IF NOT EXISTS chunk_vecs USING vec0(kind text partition key, embedding float[{DIM}]);
"""


@contextmanager
def connect(path: Path | None = None):
    con = sqlite3.connect(path or SEARCH_DB, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        import sqlite_vec
        con.enable_load_extension(True)
        sqlite_vec.load(con)
        con.enable_load_extension(False)
        con.executescript(SCHEMA)
        yield con
        con.commit()
    finally:
        con.close()


# ---------- embedding

class Embedder:
    """bge-small on onnxruntime, CLS-pooled and normalized; files fetched on first use."""

    def __init__(self, model_dir: Path = MODEL_DIR):
        self.dir = model_dir
        self._session = self._tok = None
        self._lock = threading.Lock()

    def ready(self) -> bool:
        return all((self.dir / name).exists() for name in MODEL_FILES)

    def download(self) -> None:
        import httpx
        self.dir.mkdir(parents=True, exist_ok=True)
        for name, remote in MODEL_FILES.items():
            dest = self.dir / name
            if dest.exists():
                continue
            part = dest.with_suffix(dest.suffix + ".part")
            with httpx.stream("GET", MODEL_REPO + remote, follow_redirects=True, timeout=120) as r:
                r.raise_for_status()
                with part.open("wb") as fh:
                    for block in r.iter_bytes():
                        fh.write(block)
            part.rename(dest)

    def _load(self) -> None:
        if self._session is not None:
            return
        import onnxruntime
        from tokenizers import Tokenizer
        tok = Tokenizer.from_file(str(self.dir / "tokenizer.json"))
        tok.enable_truncation(max_length=512)
        tok.enable_padding()
        opts = onnxruntime.SessionOptions()
        opts.intra_op_num_threads = 4
        self._session = onnxruntime.InferenceSession(str(self.dir / "model.onnx"), opts,
                                                     providers=["CPUExecutionProvider"])
        self._tok = tok

    def __call__(self, texts: list[str]) -> list[list[float]]:
        import numpy as np
        with self._lock:
            self._load()
            enc = self._tok.encode_batch(texts)
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            feeds = {"input_ids": ids, "attention_mask": mask}
            if any(i.name == "token_type_ids" for i in self._session.get_inputs()):
                feeds["token_type_ids"] = np.zeros_like(ids)
            hidden = self._session.run(None, feeds)[0]
        cls = hidden[:, 0, :]
        cls = cls / np.maximum(np.linalg.norm(cls, axis=1, keepdims=True), 1e-12)
        return cls.astype("float32").tolist()


EMBED: Callable[[list[str]], list[list[float]]] | Embedder = Embedder()


def _embed_ready() -> bool:
    return not isinstance(EMBED, Embedder) or EMBED.ready()


# ---------- chunking

def chunks_of(text: str, size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Windows of about `size` chars, cut at a paragraph or sentence end when one is near."""
    text = text.strip()
    if len(text) <= size:
        return [text] if text else []
    out, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            cut = max(text.rfind("\n\n", start + size // 2, end), text.rfind(". ", start + size // 2, end))
            end = cut + 1 if cut > 0 else end
        out.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [c for c in out if c]


def _session_rows(sid: str) -> Iterable[tuple]:
    for e in sessions.session_transcript(sid):
        kind = e["kind"]
        if kind == "tool":
            # By name and argument, as chat_search always matched them; not worth a vector.
            yield (f"{e.get('name', '')} {e.get('detail', '')}", "tool", 0)
        elif kind in ("user", "text"):
            for piece in chunks_of(e.get("text") or ""):
                yield (piece, kind, 1)


def _note_chunks(title: str, body: str) -> list[str]:
    parts = chunks_of(body) or [""]
    parts[0] = f"{title}\n{parts[0]}".strip()
    return parts


# ---------- refresh

def _replace(con: sqlite3.Connection, key: str, stamp: str, kind: str, ref: str, title: str,
             at: float, rows: Iterable[tuple]) -> None:
    _drop(con, key)
    for text, speaker, embed in rows:
        cur = con.execute("INSERT INTO chunks (source, kind, ref, title, speaker, at, text, embed)"
                          " VALUES (?,?,?,?,?,?,?,?)", (key, kind, ref, title, speaker, at, text, embed))
        con.execute("INSERT INTO chunks_fts (rowid, title, text) VALUES (?,?,?)",
                    (cur.lastrowid, title, text))
    con.execute("INSERT OR REPLACE INTO sources (key, stamp) VALUES (?,?)", (key, stamp))


def _drop(con: sqlite3.Connection, key: str) -> None:
    ids = [r[0] for r in con.execute("SELECT id FROM chunks WHERE source=?", (key,))]
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        marks = ",".join("?" * len(part))
        con.execute(f"DELETE FROM chunks_fts WHERE rowid IN ({marks})", part)
        con.execute(f"DELETE FROM chunk_vecs WHERE rowid IN ({marks})", part)
    con.execute("DELETE FROM chunks WHERE source=?", (key,))
    con.execute("DELETE FROM sources WHERE key=?", (key,))


def refresh(con: sqlite3.Connection, kinds: tuple[str, ...] = ("session", "note")) -> int:
    """Bring the text index up to date with its sources; returns how many sources changed."""
    have = {r["key"]: r["stamp"] for r in con.execute("SELECT key, stamp FROM sources")}
    changed, seen = 0, set()
    if "session" in kinds:
        for row in sessions.list_sessions():
            key, stamp = f"session:{row['id']}", f"{row['mtime']:.3f}"
            seen.add(key)
            if have.get(key) != stamp:
                _replace(con, key, stamp, "session", row["id"], row["preview"], row["mtime"],
                         _session_rows(row["id"]))
                changed += 1
    if "note" in kinds:
        with indexer.session() as icon:
            notes = icon.execute("SELECT n.path, n.title, n.mtime, COALESCE(t.body, '') AS body"
                                 " FROM notes n LEFT JOIN note_text t USING (path)").fetchall()
        for n in notes:
            key, stamp = f"note:{n['path']}", f"{n['mtime']:.3f}"
            seen.add(key)
            if have.get(key) != stamp:
                _replace(con, key, stamp, "note", n["path"], n["title"] or "", n["mtime"],
                         ((c, "", 1) for c in _note_chunks(n["title"] or "", n["body"])))
                changed += 1
    for key in have:
        if key not in seen and key.split(":", 1)[0] in kinds:
            _drop(con, key)
            changed += 1
    con.commit()
    return changed


def pending(con: sqlite3.Connection) -> int:
    return con.execute("SELECT COUNT(*) FROM chunks WHERE embed=1").fetchone()[0]


def embed_pending(con: sqlite3.Connection, limit: int | None = None) -> int:
    """Embed chunks that have no vector yet (all of them, or `limit`); returns how many."""
    import sqlite_vec
    done = 0
    while limit is None or done < limit:
        # Shortest first: a batch pads to its longest passage, so like lengths together nearly halve the time.
        rows = con.execute("SELECT id, kind, title, text FROM chunks WHERE embed=1"
                           " ORDER BY length(text) LIMIT ?", (BATCH,)).fetchall()
        if not rows:
            break
        vecs = EMBED([r["text"] for r in rows])
        for r, v in zip(rows, vecs):
            con.execute("INSERT OR REPLACE INTO chunk_vecs (rowid, kind, embedding) VALUES (?,?,?)",
                        (r["id"], r["kind"], sqlite_vec.serialize_float32(v)))
            con.execute("UPDATE chunks SET embed=2 WHERE id=?", (r["id"],))
        con.commit()
        done += len(rows)
    return done


_bg: threading.Thread | None = None
_bg_error: str = ""


def _background() -> None:
    global _bg_error
    try:
        if isinstance(EMBED, Embedder) and not EMBED.ready():
            EMBED.download()
        with connect() as con:
            embed_pending(con)
        _bg_error = ""
    except Exception as e:
        _bg_error = f"{type(e).__name__}: {e}"
        print(f"[search_index] embedding stopped: {_bg_error}")


def _kick() -> None:
    global _bg
    if _bg is None or not _bg.is_alive():
        _bg = threading.Thread(target=_background, name="search-embed", daemon=True)
        _bg.start()


def status(con: sqlite3.Connection) -> str:
    """One line for a result whose meaning half is still catching up, else ""."""
    left = pending(con)
    if not left:
        return ""
    if _bg_error:
        return f"keyword ranking only: embedding failed ({_bg_error[:120]})"
    if not _embed_ready():
        return "keyword ranking only for now: the local embedding model is downloading (about 35MB, once)"
    return f"keyword ranking plus meaning for most; {left} passages are still being embedded"


# ---------- search

_WORD = re.compile(r"\w+", re.UNICODE)
# OR'd, these matched every session ("where should I live" ranked a deploy checklist first).
STOPWORDS = frozenset("""a about after again all also am an and any are as at be been before being both but
by can could did do does doing done for from get got had has have having he her here hers him his how i if in
into is it its just like me more most my no not now of off on once only or other our out over own same she
should so some such than that the their them then there these they this those through to too under until up
very was we were what when where which while who whom why will with would you your yours""".split())


def fts_query(q: str) -> str:
    """Content words OR'd and quoted, so bm25 ranks partial matches; the porter stemmer covers inflections."""
    words = [w for w in _WORD.findall(q.lower()) if len(w) > 1 and w not in STOPWORDS]
    return " OR ".join(f'"{w}"' for w in dict.fromkeys(words))


def _keyword(con: sqlite3.Connection, q: str, kind: str) -> list[int]:
    match = fts_query(q)
    if not match:
        return []
    terms = [t.strip('"') for t in match.split(" OR ")]
    # One generic word in common ("next", "live") isn't a keyword hit for a three-word question.
    need = min(2, len(terms))
    rows = con.execute("SELECT f.rowid, f.title, f.text FROM chunks_fts f JOIN chunks c ON c.id = f.rowid"
                       " WHERE chunks_fts MATCH ? AND c.kind = ? ORDER BY bm25(chunks_fts, 4, 1) LIMIT ?",
                       (match, kind, CANDIDATES * 4)).fetchall()
    out = []
    for r in rows:
        hay = f"{r[1]} {r[2]}".lower()
        if sum(t[:5] in hay for t in terms) >= need:
            out.append(r[0])
    return out[:CANDIDATES]


def _semantic(con: sqlite3.Connection, q: str, kind: str) -> list[int]:
    import sqlite_vec
    if not con.execute("SELECT 1 FROM chunks WHERE kind=? AND embed=2 LIMIT 1", (kind,)).fetchone():
        return []
    vec = EMBED([QUERY_PREFIX + q])[0]
    rows = con.execute("SELECT rowid, distance FROM chunk_vecs WHERE embedding MATCH ? AND k = ? AND kind = ?"
                       " ORDER BY distance", (sqlite_vec.serialize_float32(vec), CANDIDATES, kind)).fetchall()
    # Nearest neighbours always exist; past this distance they're unrelated, not "less related".
    return [r[0] for r in rows if 1 - r[1] ** 2 / 2 >= MIN_COSINE]


def fuse(*rankings: list[int], k: int = RRF_K) -> dict[int, float]:
    """Reciprocal rank fusion: each list adds 1/(k + rank) per item; no score scales to reconcile."""
    out: dict[int, float] = {}
    for ranking in rankings:
        for rank, cid in enumerate(ranking):
            out[cid] = out.get(cid, 0.0) + 1.0 / (k + rank + 1)
    return out


def _snippet(text: str, q: str, width: int = 160) -> str:
    flat = " ".join(text.split())
    words = [w for w in _WORD.findall(q.lower()) if len(w) > 2]
    at = min((i for w in words if (i := flat.lower().find(w)) >= 0), default=0)
    start = max(0, at - width // 3)
    return ("…" if start else "") + flat[start:start + width] + ("…" if start + width < len(flat) else "")


def search(q: str, kind: str, limit: int = 10, per_source: int = 3,
           path: Path | None = None) -> dict[str, Any]:
    """Best `kind` ("session" or "note") sources for `q`, best first, each with its best passages.
    Returns {"hits": [...], "note": str}; a hit has ref, title, at, score and matches [{speaker, snippet}]."""
    q = (q or "").strip()
    if not q:
        return {"hits": [], "note": ""}
    with connect(path) as con:
        refresh(con, (kind,))
        left = pending(con)
        if left and _embed_ready() and left <= INLINE_EMBED:
            embed_pending(con)
        elif left:
            _kick()
        keyword = _keyword(con, q, kind)
        try:
            semantic = _semantic(con, q, kind) if _embed_ready() else []
        except Exception as e:    # a broken model file: keywords still answer
            print(f"[search_index] semantic half failed: {e!r}")
            semantic = []
        scores = fuse(keyword, semantic)
        if not scores:
            return {"hits": [], "note": status(con)}
        marks = ",".join("?" * len(scores))
        rows = {r["id"]: r for r in con.execute(
            f"SELECT id, source, ref, title, speaker, at, text FROM chunks WHERE id IN ({marks})",
            list(scores))}
        note = status(con)
    by_source: dict[str, dict] = {}
    for cid, score in sorted(scores.items(), key=lambda kv: -kv[1]):
        r = rows.get(cid)
        if r is None:
            continue
        hit = by_source.setdefault(r["source"], {"ref": r["ref"], "title": r["title"], "at": r["at"],
                                                 "score": 0.0, "matches": []})
        # A source scores its best passage plus a little for each other one that hit.
        hit["score"] += score if not hit["matches"] else score * 0.25
        if len(hit["matches"]) < per_source:
            hit["matches"].append({"speaker": r["speaker"], "snippet": _snippet(r["text"], q),
                                   "keyword": cid in keyword, "meaning": cid in semantic})
    hits = sorted(by_source.values(), key=lambda h: -h["score"])[:limit]
    return {"hits": hits, "note": note}
