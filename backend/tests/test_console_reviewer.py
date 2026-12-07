"""The branch view's Review (console_reviewer): the diff as the reviewer reads it, its
answer anchored to the pane's rows, a run's lifecycle with the model faked, the routes,
and the usage ledger filing it under mode "review"."""

import asyncio
import subprocess
from pathlib import Path

import pytest

from app import agent, console, console_profiles, console_reviewer as cr, token_usage
from app import console_worktree as cw


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(cw, "CLAUDE_PROJECTS", tmp_path / "claude-projects")
    monkeypatch.setattr(cw, "ENABLED", True)
    monkeypatch.setattr(cw, "_live", cw.Counter())
    monkeypatch.setattr(cr, "_runs", {})
    monkeypatch.setattr(cr, "_tasks", {})
    monkeypatch.setattr(agent, "blocked", lambda: None)
    r = tmp_path / "Projects" / "demo"
    r.mkdir(parents=True)
    git(r, "init", "-q", "-b", "main")
    git(r, "config", "user.email", "t@example.com")
    git(r, "config", "user.name", "t")
    (r / "a.py").write_text("one\ntwo\nthree\nfour\nfive\n")
    (r / "CLAUDE.md").write_text("Rule: no globals.\n")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "init")
    return r


@pytest.fixture
def tree(repo):
    t = Path(cw.create(repo)["path"])
    (t / "a.py").write_text("one\nTWO\nthree\nfour\nfive\nsix\n")
    git(t, "add", "-A")
    git(t, "commit", "-qm", "edit a")
    return t


FILES = [{"path": "a.py", "status": "M",
          "lines": ["@@ -1,3 +1,4 @@", " one", "-two", "+TWO", "+extra", " three"]}]


def test_rows_number_like_the_pane():
    rs = cr.rows(FILES[0]["lines"])
    assert [(r["kind"], r.get("o"), r.get("n")) for r in rs] == [
        ("hunk", None, None), ("ctx", 1, 1), ("del", 2, None), ("add", None, 2),
        ("add", None, 3), ("ctx", 3, 4)]


def test_rendered_diff_carries_the_numbers_a_comment_uses():
    text = cr.render_diff(FILES)
    assert "=== a.py (M)" in text
    assert "     2 |+TWO" in text and "-    2 | two" in text and "     4 | three" in text


def test_a_comment_anchors_to_its_rows_and_quotes_them():
    c = cr.anchor(FILES, {"path": "a.py", "side": "new", "start": 2, "line": 3, "body": " why caps? "})
    assert c == {"path": "a.py", "side": "new", "start": 2, "line": 3, "body": "why caps?",
                 "quote": [{"kind": "add", "text": "TWO"}, {"kind": "add", "text": "extra"}]}
    old = cr.anchor(FILES, {"path": "a.py", "side": "old", "line": 2, "body": "kept?"})
    assert old["quote"] == [{"kind": "del", "text": "two"}]


@pytest.mark.parametrize("raw", [
    {"path": "b.py", "line": 2, "body": "x"},                  # not in the diff
    {"path": "a.py", "line": 40, "body": "x"},                 # not a row
    {"path": "a.py", "side": "old", "line": 3, "body": "x"},  # old 3 is context, not removed
    {"path": "a.py", "line": "two", "body": "x"},
    {"path": "a.py", "line": 2, "body": "  "},
])
def test_a_comment_off_the_diff_does_not_anchor(raw):
    assert cr.anchor(FILES, raw) is None


def test_parse_takes_the_last_json_and_keeps_strays_in_the_summary():
    text = ('Looking around first {"not": "it"}.\n```json\n{"summary": "Fine.", "comments": ['
            '{"path": "a.py", "line": 2, "body": "caps"},'
            '{"path": "gone.py", "line": 9, "body": "stray"}]}\n```')
    comments, summary = cr.parse(text, FILES)
    assert [c["body"] for c in comments] == ["caps"]
    assert summary.startswith("Fine.") and "gone.py:9: stray" in summary
    assert cr.parse("no json here", FILES) == ([], "no json here")
    bare = cr.parse('ok {"summary": "s", "comments": []} ', FILES)
    assert bare == ([], "s")


def test_a_run_reviews_the_branch_in_its_tree_and_lands_anchored(repo, tree, monkeypatch):
    seen = {}

    async def fake(cwd, model, text):
        seen.update(cwd=cwd, model=model, text=text)
        return ('{"summary": "One edit.", "comments": [{"path": "a.py", "line": 6, '
                '"body": "six is new"}]}', None)

    monkeypatch.setattr(cr, "_query", fake)

    async def go():
        run = await cr.start(tree, "haiku")
        again = await cr.start(tree, "opus")   # one at a time per tree
        await cr._tasks[str(tree.resolve())]
        return run, again

    run, again = asyncio.run(go())
    assert run["status"] == "running" and again["id"] == run["id"]
    assert run["head"] == git(tree, "rev-parse", "HEAD") and run["model"] == "haiku"
    assert seen["cwd"] == tree.resolve() and seen["model"] == "haiku"
    assert seen["text"].startswith(cr.PROMPT_HEAD + f"kestrel/{tree.name}")
    assert "Rule: no globals." in seen["text"] and "     6 |+six" in seen["text"]
    done = cr.get(tree)
    assert done["status"] == "done" and done["summary"] == "One edit."
    assert [(c["path"], c["line"], c["quote"]) for c in done["comments"]] == [
        ("a.py", 6, [{"kind": "add", "text": "six"}])]


def test_a_failed_or_cancelled_run_says_so(repo, tree, monkeypatch):
    async def boom(cwd, model, text):
        raise agent.AgentError("usage limit reached")

    async def slow(cwd, model, text):
        await asyncio.sleep(30)

    monkeypatch.setattr(cr, "_query", boom)

    async def fail():
        await cr.start(tree)
        await asyncio.gather(cr._tasks[str(tree.resolve())], return_exceptions=True)

    asyncio.run(fail())
    assert cr.get(tree)["status"] == "failed" and cr.get(tree)["error"] == "usage limit reached"
    monkeypatch.setattr(cr, "_query", slow)

    async def stop():
        run = await cr.start(tree, "nonsense")
        assert run["model"] == cr.DEFAULT_MODEL
        await asyncio.sleep(0)
        cr.cancel(tree)
        await asyncio.gather(cr._tasks[str(tree.resolve())], return_exceptions=True)

    asyncio.run(stop())
    assert cr.get(tree)["status"] == "cancelled"

    async def at_once():   # cancelled before its first step: _run never starts
        first = await cr.start(tree)
        assert cr.cancel(tree)["status"] == "cancelled"   # said at once, not on the next poll
        await asyncio.gather(cr._tasks[str(tree.resolve())], return_exceptions=True)
        settled = cr.get(tree)["status"]
        return first, settled, await cr.start(tree)

    first, settled, again = asyncio.run(at_once())
    assert settled == "cancelled"
    assert again["id"] != first["id"]   # not stuck: a new run started


def test_nothing_to_review_is_refused(repo):
    bare = Path(cw.create(repo)["path"])
    with pytest.raises(ValueError, match="nothing to review"):
        asyncio.run(cr.start(bare))


@pytest.fixture
def client(router_client, repo, monkeypatch):
    monkeypatch.setattr(console_profiles, "DEV_PROJECT_ROOTS", [repo.parent])
    return router_client(console.router)


def test_routes_start_poll_and_refuse(client, repo, tree, monkeypatch):
    async def fake(cwd, model, text):
        return '{"summary": "ok", "comments": []}', None

    monkeypatch.setattr(cr, "_query", fake)
    q = {"project": "demo", "worktree": str(tree)}
    assert client.get("/api/console/review", params=q).json()["reviewer"] is None
    r = client.post("/api/console/review/run", json={**q, "model": "sonnet"})
    assert r.status_code == 200 and r.json()["reviewer"]["model"] == "sonnet"
    assert client.get("/api/console/review/run", params=q).json()["reviewer"]["id"]
    assert client.post("/api/console/review/run",
                       json={"project": "demo", "worktree": str(repo)}).status_code == 404
    assert client.post("/api/console/review/run", json={"project": "demo"}).status_code == 400


def test_the_ledger_files_a_review_under_its_own_mode(tmp_path):
    info = token_usage.FileInfo(session="s", cwd=str(tmp_path / "demo/.claude/worktrees/tab-1"),
                                entrypoint="sdk-py", subagent=False,
                                first_prompt=cr.PROMPT_HEAD + "kestrel/tab-1 against main")
    assert token_usage.classify(info, None) == {"mode": "review", "project": "demo", "worktree": "tab-1"}
    info.first_prompt = "fix the bug"
    assert token_usage.classify(info, None)["mode"] == "dev"
