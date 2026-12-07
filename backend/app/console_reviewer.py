"""The branch view's Review: a read-only model pass over what a dev tab's merge would land.

Runs in the tab's worktree (its transcript is the token-usage ledger's), Read/Grep/Glob only;
comments are anchored to rows of the pane's own diff. Runs live in memory.
Design: DESIGN.md → Console, "Reviewing a tab's branch".
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from pathlib import Path

from . import agent, console_worktree, model_catalog
from .token_usage import REVIEW_HEAD as PROMPT_HEAD

log = logging.getLogger(__name__)

DEFAULT_MODEL = "decide"


def models() -> list[str]:
    return [*model_catalog.TIERS, *(model_catalog.families() or model_catalog.LADDER)]
TOOLS = ["Read", "Grep", "Glob"]
MAX_TURNS = 40
MAX_COMMENTS = 15
DIFF_CHARS = 160_000
RULES_CHARS = 20_000

_runs: dict[str, dict] = {}
_tasks: dict[str, asyncio.Task] = {}

SYSTEM = """You review a branch before it is merged into main of a solo developer's repo.
Another Claude session wrote it; your comments go back to that session to act on.
Comment only where acting would make the change better: bugs, broken project rules,
missed cases (backfills, counts that disagree, a helper that already existed, a registry
loop not updated), misleading names or comments. Skip style a linter owns, and praise.
Read the surrounding code with Read/Grep/Glob before claiming something is wrong; the
working tree may hold uncommitted edits, so the diff below is the truth for HEAD.
At most {max} comments, the most important first. Each says what is wrong and what to do,
in two or three plain sentences.

Answer with one JSON object and nothing after it:
{{"summary": "<two sentences on the branch as a whole>",
  "comments": [{{"path": "<file as in the diff>", "side": "new" | "old",
                "start": <first line>, "line": <last line>, "body": "<the comment>"}}]}}
"new" lines are numbered as the file is now (added or unchanged rows, the N column);
"old" is for a removed row (its -N). Comment only on rows shown in the diff."""


def rows(lines: list[str]) -> list[dict]:
    """A file's diff lines as numbered rows (lib/review.js `numbered`, same rules)."""
    out, o, n = [], 0, 0
    for ln in lines:
        h = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)", ln)
        if h:
            o, n = int(h[1]), int(h[2])
            out.append({"kind": "hunk", "text": ln})
        elif ln.startswith("\\"):
            out.append({"kind": "meta", "text": ln})
        elif ln[:1] == "+":
            out.append({"kind": "add", "text": ln[1:], "n": n})
            n += 1
        elif ln[:1] == "-":
            out.append({"kind": "del", "text": ln[1:], "o": o})
            o += 1
        else:
            out.append({"kind": "ctx", "text": ln[1:], "o": o, "n": n})
            o, n = o + 1, n + 1
    return out


def render_diff(files: list[dict]) -> str:
    """The diff as the reviewer reads it: each row with the number a comment must use."""
    parts = []
    for f in files:
        head = f"=== {f['path']} ({f.get('status') or 'M'})"
        if f.get("old_path"):
            head += f", renamed from {f['old_path']}"
        if f.get("binary"):
            parts.append(head + ": binary or too big, lines not shown")
            continue
        body = [head + (", cut: longer than the pane keeps" if f.get("truncated") else "")]
        for r in rows(f.get("lines") or []):
            if r["kind"] in ("hunk", "meta"):
                body.append(r["text"])
            elif r["kind"] == "del":
                body.append(f"-{r['o']:>5} | {r['text']}")
            else:
                body.append(f"{r['n']:>6} |{'+' if r['kind'] == 'add' else ' '}{r['text']}")
        parts.append("\n".join(body))
    text = "\n\n".join(parts)
    if len(text) > DIFF_CHARS:
        text = text[:DIFF_CHARS] + "\n\n[diff cut here: read the remaining files yourself]"
    return text


def prompt(review: dict, rules: str) -> str:
    commits = "\n".join(f"- {c['short']} {c['subject']}" for c in review["commits"])
    return (f"{PROMPT_HEAD}{review['branch']} against {review['base']} "
            f"({review['ahead']} commit{'s' if review['ahead'] != 1 else ''}):\n{commits}\n\n"
            + (f"The repo's CLAUDE.md (its rules):\n<claude_md>\n{rules}\n</claude_md>\n\n" if rules else "")
            + f"The diff from the merge-base:\n<diff>\n{render_diff(review['files'])}\n</diff>")


def _json_tail(text: str) -> dict | None:
    """The last JSON object in the answer (fenced or bare)."""
    for m in reversed(list(re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S))):
        try:
            return json.loads(m[1])
        except ValueError:
            continue
    start = text.find("{")
    while start >= 0:
        try:
            got, _ = json.JSONDecoder().raw_decode(text[start:])
            if isinstance(got, dict) and "comments" in got:
                return got
        except ValueError:
            pass
        start = text.find("{", start + 1)
    return None


def anchor(files: list[dict], raw: dict) -> dict | None:
    """A model comment as a tray comment ({path, side, start, line, quote, body}), or None
    when its path or lines aren't rows of the diff."""
    path, body = str(raw.get("path") or "").strip(), str(raw.get("body") or "").strip()
    side = "old" if raw.get("side") == "old" else "new"
    try:
        line = int(raw.get("line"))
        start = int(raw.get("start") if raw.get("start") is not None else line)
    except (TypeError, ValueError):
        return None
    f = next((f for f in files if f["path"] == path), None)
    if not f or not body:
        return None
    start, line = min(start, line), max(start, line)
    key = "o" if side == "old" else "n"
    want = ("del",) if side == "old" else ("add", "ctx")
    picked = [r for r in rows(f.get("lines") or [])
              if r["kind"] in want and start <= r[key] <= line]
    if not picked:
        return None
    return {"path": path, "side": side, "start": picked[0][key], "line": picked[-1][key],
            "quote": [{"kind": r["kind"], "text": r["text"]} for r in picked[:40]], "body": body}


def parse(text: str, files: list[dict]) -> tuple[list[dict], str]:
    """(anchored comments, summary); an unanchored comment is appended to the summary."""
    got = _json_tail(text or "")
    if got is None:
        return [], (text or "").strip()[-2000:]
    summary = str(got.get("summary") or "").strip()
    comments, loose = [], []
    for raw in (got.get("comments") or [])[:MAX_COMMENTS]:
        if not isinstance(raw, dict):
            continue
        c = anchor(files, raw)
        if c:
            comments.append(c)
        elif raw.get("body"):
            loose.append(f"{raw.get('path') or '?'}:{raw.get('line') or '?'}: {str(raw['body']).strip()}")
    if loose:
        summary += "\n\nNot on a line of the diff:\n" + "\n".join(f"- {s}" for s in loose)
    return comments, summary


def get(tree: Path) -> dict | None:
    """The tree's last run (running, done, failed or cancelled), or None."""
    run = _runs.get(str(Path(tree).resolve()))
    return dict(run) if run else None


def cancel(tree: Path) -> dict | None:
    key = str(Path(tree).resolve())
    task = _tasks.get(key)
    if task and not task.done():
        task.cancel()
        _settle(_runs[key])
    return get(tree)


def _rules(tree: Path) -> str:
    try:
        return (tree / "CLAUDE.md").read_text(errors="replace")[:RULES_CHARS]
    except OSError:
        return ""


async def start(tree: Path, model: str | None = None) -> dict:
    """Start a review of the tree's branch (or return the one already running)."""
    tree = Path(tree).resolve()
    key = str(tree)
    if (run := _runs.get(key)) and run["status"] == "running":
        return dict(run)
    model = model if model in models() else DEFAULT_MODEL
    with agent.interactive():
        agent.raise_if_blocked()
    review = await asyncio.to_thread(console_worktree.review, tree)
    if not review.get("ahead") or not review.get("files"):
        raise ValueError(f"nothing to review: no commits beyond {review.get('base')}")
    run = {"id": uuid.uuid4().hex[:12], "status": "running", "model": model,
           "head": review["commits"][0]["sha"], "branch": review["branch"],
           "files": len(review["files"]), "started": time.time(),
           "comments": [], "summary": "", "error": None}
    _runs[key] = run
    _tasks[key] = task = asyncio.create_task(_run(tree, run, review))
    # A task cancelled before its first step never enters _run's try, so its finally can't settle the run.
    task.add_done_callback(lambda _t: _settle(run))
    return dict(run)


def _settle(run: dict) -> None:
    if run["status"] == "running":
        run["status"], run["ended"] = "cancelled", time.time()


async def _run(tree: Path, run: dict, review: dict) -> None:
    try:
        text, result = await _query(tree, run["model"], prompt(review, _rules(tree)))
        run["comments"], run["summary"] = parse(text, review["files"])
        if result is not None:
            run["cost_usd"] = getattr(result, "total_cost_usd", None)
            run["turns"] = getattr(result, "num_turns", None)
            if result.is_error and not text:
                raise agent.AgentError(str(result.result or result.subtype))
        run["status"] = "done"
    except asyncio.CancelledError:
        run["status"] = "cancelled"
    except Exception as e:  # the pane shows it; the tab is never touched
        log.warning("branch review failed in %s: %r", tree, e)
        run["status"], run["error"] = "failed", str(e) or type(e).__name__
    finally:
        run["ended"] = time.time()


async def _query(tree: Path, model: str, text: str) -> tuple[str, object]:
    """One read-only agent run in `tree`: (its last reply, the ResultMessage)."""
    from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, ResultMessage,
                                  TextBlock, query)
    options = ClaudeAgentOptions(
        cwd=str(tree), model=model_catalog.pick(model).model or model,
        system_prompt=SYSTEM.format(max=MAX_COMMENTS),
        tools=TOOLS, allowed_tools=TOOLS, max_turns=MAX_TURNS,
        # No settings: the repo's hooks and the user's plugins have no business in a read-only pass.
        setting_sources=[], env={"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"})
    last, result = "", None
    async for msg in query(prompt=text, options=options):
        if isinstance(msg, AssistantMessage):
            said = "".join(b.text for b in msg.content if isinstance(b, TextBlock))
            if said.strip():
                last = said
        elif isinstance(msg, ResultMessage):
            result = msg
    return last, result
