"""`git safe` (backend/scripts/shims/git-safe): the lossless cleanups, against scratch repos."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "shims" / "git-safe"


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def safe(cwd, *args):
    # TMPDIR off pytest's tmp root, so the test's "by hand" sibling isn't a temp dir.
    env = {**os.environ, "PATH": f"{SCRIPT.parent}:{os.environ['PATH']}", "TMPDIR": "/nonexistent-tmp"}
    return subprocess.run(["git", "safe", *args], cwd=cwd, capture_output=True, text=True, env=env)


def commit(tree, name, text):
    (Path(tree) / name).write_text(text)
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", f"add {name}")


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "proj"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    git(r, "config", "user.email", "t@example.com")
    git(r, "config", "user.name", "t")
    commit(r, "a.txt", "one\n")
    return r


def test_cleanup_takes_only_what_is_safe_and_lists_the_rest(repo, tmp_path):
    wts = repo / ".claude" / "worktrees"
    git(repo, "branch", "merged")
    git(repo, "worktree", "add", "-q", "-b", "wip", str(wts / "wip"))
    commit(wts / "wip", "b.txt", "work\n")
    git(repo, "worktree", "add", "-q", "-b", "clean", str(wts / "clean"))
    git(repo, "worktree", "add", "-q", "-b", "dirty", str(wts / "dirty"))
    (wts / "dirty" / "a.txt").write_text("edited\n")
    tab = wts / "tab-0123abcd"
    git(repo, "worktree", "add", "-q", "-b", "kestrel/tab-0123abcd", str(tab))
    git(repo, "worktree", "add", "-q", "-b", "held", str(wts / "held"))
    git(repo, "worktree", "lock", "--reason", f"claude agent x (pid {os.getpid()})", str(wts / "held"))
    sibling = tmp_path.parent / f"{tmp_path.name}-sibling"
    git(repo, "worktree", "add", "-q", "-b", "sib", str(sibling))

    dry = safe(repo, "cleanup", "--dry-run")
    assert "would delete branch merged" in dry.stdout and git(repo, "branch", "--list", "merged")

    r = safe(repo, "cleanup")
    assert r.returncode == 0, r.stderr
    branches = git(repo, "branch", "--format=%(refname:short)").split()
    assert "merged" not in branches and "clean" not in branches, "merged and clean: gone"
    assert not (wts / "clean").exists() and not (wts / "wip").exists()
    assert "wip" in branches and "1 commit(s) not in main" in r.stdout, "work survives on its branch"
    assert (wts / "dirty").exists() and "uncommitted" in r.stdout
    assert tab.exists(), "Kestrel's own tab trees are its sweep's"
    assert (wts / "held").exists() and "live session" in r.stdout
    assert sibling.exists() and "made by hand" in r.stdout


def test_a_pushed_or_patch_equivalent_branch_deletes_and_new_work_doesnt(repo, tmp_path):
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "switch", "-q", "-c", "pushed")
    commit(repo, "p.txt", "p\n")
    git(repo, "push", "-q", "origin", "pushed")
    git(repo, "switch", "-q", "-c", "picked", "main")
    commit(repo, "c.txt", "c\n")
    picked = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "-c", "fresh", "main")
    commit(repo, "f.txt", "f\n")
    git(repo, "switch", "-q", "main")
    git(repo, "cherry-pick", picked)

    r = safe(repo, "delete-branch", "pushed", "picked", "fresh")
    assert r.returncode == 1 and "fresh: 1 commit(s) not in main and not pushed" in r.stderr
    assert git(repo, "branch", "--format=%(refname:short)").split() == ["fresh", "main"]


def test_drop_stash_only_once_its_files_are_back(repo):
    (repo / "a.txt").write_text("stashed\n")
    git(repo, "stash", "push", "-q", "-m", "my-tag")
    sha = git(repo, "stash", "list", "--format=%H")
    r = safe(repo, "drop-stash", "my-tag")
    assert r.returncode == 1 and "differ" in r.stderr and git(repo, "stash", "list")
    git(repo, "stash", "apply", "-q", sha)
    r = safe(repo, "drop-stash", sha[:10])
    assert r.returncode == 0, r.stderr
    assert git(repo, "stash", "list") == "" and (repo / "a.txt").read_text() == "stashed\n"


def test_runs_under_the_system_python():
    r = subprocess.run(["/usr/bin/python3", str(SCRIPT), "--help"], capture_output=True, text=True)
    assert r.returncode == 0 and "git safe cleanup" in r.stdout
