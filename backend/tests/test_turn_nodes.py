"""Every console tool lights a map node in lib/turn.js or is named there as touching none (else it lights app.db)."""

import re
from pathlib import Path

from app import console_tools

TURN = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "turn.js").read_text()


def _block(start: str, end: str) -> str:
    i = TURN.index(start)
    return TURN[i:TURN.index(end, i)]


def test_every_vault_tool_has_a_node_or_says_it_has_none():
    rows = [re.compile(r) for r in re.findall(r"\[/(.+?)/, \"", _block("const TOOL_CARD", "];"))]
    none = set(re.findall(r"\"(\w+)\"", _block("const NO_CARD", ");")))
    names = {t.name for t in console_tools.READ_TOOLS + console_tools.WRITE_TOOLS} - {"provider"}
    missing = sorted(n for n in names if n not in none and not any(r.search(n) for r in rows))
    assert not missing, f"add these to TOOL_CARD (their card) or NO_CARD in frontend/src/lib/turn.js: {missing}"
    stale = sorted(none - names)
    assert not stale, f"NO_CARD names tools that no longer exist: {stale}"
