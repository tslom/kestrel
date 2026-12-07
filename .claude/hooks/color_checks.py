"""Colour literals in frontend/src outside the tokens, shared by lint_on_edit.py (one file) and
test_colors.py (the tree). Themes recolour only what reads the role tokens (DESIGN.md → "Themes Kestrel
makes"), so a literal is allowed only in a `:root` block, in looks/, or on a line saying `color-ok: <why>`.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "frontend" / "src"
EXEMPT_DIRS = ("looks/",)                    # look lab rounds: CSS that *is* a palette
SKIP_FILES = ("widgets/PhoneAccess.jsx",)    # another tab owns it right now; listed in DESIGN.md
SUFFIXES = (".css", ".js", ".jsx")
OK = re.compile(r"color-ok:\s*\S")

NAMED = ("white|black|red|green|blue|yellow|orange|purple|pink|gray|grey|silver|maroon|navy|teal|olive|"
         "lime|aqua|fuchsia|cyan|magenta|gold|indigo|violet|brown|beige|ivory|coral|salmon|crimson|"
         "tomato|khaki|lavender|plum|orchid|tan|wheat|azure|snow|linen|darkgray|darkgrey|lightgray|"
         "lightgrey|dimgray|dimgrey|whitesmoke|gainsboro|slategray|slategrey|steelblue|skyblue|"
         "dodgerblue|royalblue|midnightblue|firebrick|darkred|darkgreen|forestgreen|seagreen|"
         "goldenrod|chocolate|sienna|peru|rebeccapurple")
HEX = r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b"
FUNC = r"\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(\s*[-\d.]"   # literal args, not `rgba(${tok}, a)`
CSS_LIT = re.compile(rf"{HEX}|{FUNC}|(?<![\w-])(?:{NAMED})(?![\w-])", re.I)
JS_LIT = re.compile(
    rf"[\"'`][^\"'`\n]*?(?:{HEX}|{FUNC})"   # inside a string
    rf"|(?:[cC]olor|background|fill|stroke|stopColor|outline|border\w*)\s*[:=]\s*\{{?\s*[\"'](?:{NAMED})[\"']",
    re.I)
CSS_COMMENT = re.compile(r"/\*.*?\*/", re.S)
TOKEN_BLOCK = re.compile(r"^(?::root(?:\[[^\]]*\]|:not\([^)]*\))*\s*,?\s*)+$")   # `:root`, `:root[data-theme="dark"]`, not `:root … .plan`
JS_COMMENT = re.compile(r"(?<![:\"'`\\])//[^\n]*|/\*.*?\*/", re.S)


def in_scope(rel: str) -> bool:
    if not rel.startswith("frontend/src/") or not rel.endswith(SUFFIXES):
        return False
    sub = rel[len("frontend/src/"):]
    return not sub.startswith(EXEMPT_DIRS) and sub not in SKIP_FILES


def _blank(m: re.Match) -> str:
    """A comment as spaces and its newlines, so offsets and line numbers hold."""
    return re.sub(r"[^\n]", " ", m.group(0))


def _css_hits(text: str) -> list[tuple[int, str]]:
    raw = text.splitlines()
    clean = CSS_COMMENT.sub(_blank, text)
    out, stack = [], []
    i = 0
    for m in re.finditer(r"[{};]", clean):
        chunk = clean[i:m.start()]
        if m.group() == "{":
            stack.append(chunk.strip())
        else:
            in_root = any(TOKEN_BLOCK.match(s) for s in stack)
            colon = chunk.find(":")
            # A declaration's value only: `white-space`, selectors and property names aren't colours.
            if colon >= 0 and stack and not in_root:
                value = chunk[colon + 1:]
                for lit in CSS_LIT.finditer(value):
                    ln = clean.count("\n", 0, i + colon + 1 + lit.start()) + 1
                    if not OK.search(raw[ln - 1]):
                        out.append((ln, raw[ln - 1].strip()))
            if m.group() == "}" and stack:
                stack.pop()
        i = m.end()
    return out


def _js_hits(text: str) -> list[tuple[int, str]]:
    raw = text.splitlines()
    clean = JS_COMMENT.sub(_blank, text)
    out = []
    for n, line in enumerate(clean.splitlines(), 1):
        if JS_LIT.search(line) and not OK.search(raw[n - 1]):
            out.append((n, raw[n - 1].strip()))
    return out


def hits(rel: str, text: str) -> list[tuple[int, str]]:
    """(line, source line) for each hard-coded colour in a file in scope."""
    if not in_scope(rel):
        return []
    return _css_hits(text) if rel.endswith(".css") else _js_hits(text)


FIX = ("a colour here is a role token: var(--paper-ink), var(--accent), var(--bad)… (styles.css :root; "
       "color-mix(in srgb, var(--x) N%, transparent) for a tint; lib/tokens.js palette() on a canvas). "
       "A colour no role fits gets a token in :root; a real exception says `color-ok: <why>` on its line.")


def tree() -> dict[str, list[tuple[int, str]]]:
    out = {}
    for p in sorted(SRC.rglob("*")):
        rel = p.relative_to(ROOT).as_posix()
        if p.is_file() and in_scope(rel) and "node_modules" not in rel:
            if found := hits(rel, p.read_text(errors="replace")):
                out[rel] = found
    return out


if __name__ == "__main__":
    found = tree()
    for rel, hs in found.items():
        for ln, src in hs:
            print(f"{rel}:{ln}: {src[:140]}")
    print(f"{sum(map(len, found.values()))} colour literals in {len(found)} files", file=sys.stderr)
    sys.exit(1 if found else 0)
