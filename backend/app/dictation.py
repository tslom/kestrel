"""A dictionary for speech-to-text: names parakeet doesn't know, fixed only where it wasn't sure.

Terms come from the Brain's people and the project folders. A word is replaced only when its
confidence is under CONF_GATE and it closely matches a term. Design: DESIGN.md → Voice.
"""

from __future__ import annotations

import json
import re
import time
from difflib import SequenceMatcher

from . import db

CONF_GATE = 0.9         # misheard names measured 0.78-0.89; words heard right sat above 0.9
MATCH_MIN = 0.75
LONG_MATCH_MIN = 0.6    # a long name mangled mid-word, when the first three letters agree
TTL_S = 300
GENERIC = {"project", "public", "raw", "demo", "review", "stock", "try", "after", "colorways",
           "sender", "dashboard", "vault", "contract", "decor"}
_cache: tuple[float, list[str]] | None = None
_WORD = re.compile(r"^(\W*)([\w'’-]+?)(\W*)$")
WORDLIST = "/usr/share/dict/words"
_common: set[str] | None = None


def common_words() -> set[str]:
    """Lowercase entries of the system word list: a real word is never "corrected" into a name."""
    global _common
    if _common is None:
        try:
            with open(WORDLIST, encoding="utf-8", errors="ignore") as f:
                _common = {w.strip() for w in f if w[:1].islower()}
        except OSError:
            _common = set()
    return _common


def terms() -> list[str]:
    """Names worth knowing, cached for TTL_S: Brain people (titles and aliases) and project words."""
    global _cache
    if _cache and time.monotonic() - _cache[0] < TTL_S:
        return _cache[1]
    found: set[str] = {"Kestrel"}
    try:
        with db.session() as con:
            for title, aliases in con.execute(
                    "SELECT title, aliases FROM brain_pages WHERE kind='person'"):
                for name in [title, *json.loads(aliases or "[]")]:
                    found.update(w for w in re.findall(r"[A-Za-z][\w'’-]+", str(name)) if len(w) >= 3)
    except Exception:
        pass
    try:
        from .console_profiles import list_projects
        for p in list_projects():
            found.update(w.capitalize() for w in re.split(r"[-_ ]", p["name"])
                         if len(w) >= 5 and w.lower() not in GENERIC)
    except Exception:
        pass
    out = sorted(t for t in found if t[:1].isupper())
    _cache = (time.monotonic(), out)
    return out


def _best(word: str, vocab: list[str]) -> str | None:
    low = word.lower()
    if len(low) < 4 or low in common_words():
        return None
    best, score = None, 0.0
    for t in vocab:
        tl = t.lower()
        if tl == low:
            return None
        if tl[0] != low[0] or len(tl) < 4:
            continue
        r = SequenceMatcher(None, low, tl).ratio()
        need = LONG_MATCH_MIN if len(tl) >= 7 and tl[:3] == low[:3] else MATCH_MIN
        if r >= need and r > score:
            best, score = t, r
    return best


def words(result) -> list[tuple[str, float]]:
    """(word, its lowest token confidence) from a parakeet AlignedResult."""
    out: list[tuple[str, float]] = []
    for sentence in getattr(result, "sentences", []) or []:
        for tok in sentence.tokens:
            if tok.text.startswith(" ") or not out:
                out.append((tok.text.strip(), tok.confidence))
            else:
                w, c = out[-1]
                out[-1] = (w + tok.text, min(c, tok.confidence))
    return [(w, c) for w, c in out if w]


def correct(pairs: list[tuple[str, float]], vocab: list[str] | None = None) -> tuple[str, list[dict]]:
    """Rebuild the text, swapping unsure words that match a term. Returns (text, [{from, to, conf}])."""
    vocab = terms() if vocab is None else vocab
    out, fixes = [], []
    for w, conf in pairs:
        m = _WORD.match(w)
        if conf < CONF_GATE and m and len(m.group(2)) >= 3 and vocab:
            core = m.group(2)
            base, owns = (core[:-2], core[-2:]) if core[-2:] in ("'s", "’s") else (core, "")
            hit = _best(base, vocab)
            if hit:
                fixes.append({"from": core, "to": hit + owns, "conf": round(conf, 3)})
                w = m.group(1) + hit + owns + m.group(3)
        out.append(w)
    return " ".join(out), fixes
