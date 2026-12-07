"""Before/after for the fast browser path: what the model took in past console turns, and what Kestrel takes now.

Before: every past turn whose message a shortcut now matches (its time to the turn's last entry), and every
turn that used Claude in Chrome (its time, its Chrome calls). After: browser_runs. Run from backend/:
    .venv/bin/python -m scripts.browser_speed
"""

from __future__ import annotations

import json
import statistics
from datetime import datetime

from app import browser_flows, browser_shortcuts, sessions
from app.console_policy import BROWSER_TOOL_PREFIX


def _at(entry: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(str(entry.get("timestamp")).replace("Z", "+00:00"))
    except ValueError:
        return None


def _turns(path):
    """(user text, seconds to the turn's last entry, Chrome calls) per typed message."""
    turn = None
    for line in path.open(errors="replace"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        msg = e.get("message") or {}
        content = msg.get("content")
        typed = (e.get("type") == "user" and not e.get("isSidechain")
                 and (isinstance(content, str) or (isinstance(content, list) and any(
                     isinstance(b, dict) and b.get("type") == "text" for b in content))))
        if typed:
            if turn:
                yield turn
            turn = {"text": sessions.strip_context(sessions.text_blocks(content)).strip(),
                    "start": _at(e), "end": _at(e), "chrome": 0}
            continue
        if turn is None:
            continue
        turn["end"] = _at(e) or turn["end"]
        if e.get("type") == "assistant" and isinstance(content, list):
            turn["chrome"] += sum(1 for b in content if isinstance(b, dict) and b.get("type") == "tool_use"
                                  and str(b.get("name", "")).startswith(BROWSER_TOOL_PREFIX))
    if turn:
        yield turn


def _med(xs: list[float]) -> str:
    return f"median {statistics.median(xs):.1f}s over {len(xs)}" if xs else "none"


def main() -> None:
    shortcut_s, chrome_s, chrome_calls = [], [], []
    for d in [sessions.project_dir()]:
        for path in d.glob("*.jsonl"):
            for t in _turns(path):
                if not (t["start"] and t["end"]):
                    continue
                secs = (t["end"] - t["start"]).total_seconds()
                if browser_shortcuts.match(t["text"]):
                    shortcut_s.append(secs)
                if t["chrome"]:
                    chrome_s.append(secs)
                    chrome_calls.append(t["chrome"])
    print(f"before, turns a shortcut now answers: {_med(shortcut_s)}")
    print(f"before, turns that used Claude in Chrome: {_med(chrome_s)}"
          + (f", median {statistics.median(chrome_calls):.0f} Chrome calls" if chrome_calls else ""))
    fast = browser_flows.speed()
    for s in fast["shortcuts"]:
        print(f"after, shortcut {s['name']}: median {s['median_ms']}ms over {s['runs']}")
    for s in fast["flows"]:
        learned = f" (learned in {s['learned_ms'] / 1000:.0f}s)" if s["learned_ms"] else ""
        print(f"after, flow {s['name']}: median {s['median_ms'] / 1000:.1f}s over {s['runs']}{learned}")


if __name__ == "__main__":
    main()
