"""General/study Bash runs in Claude Code's sandbox; scripts/sandbox_probe.py runs the real attacks under it."""

from pathlib import Path

import pytest

from app import console, console_policy
from app.config import DATA_DIR


def _opts(profile, cwd=None):
    return console.build_options(None, None, "default", None, None, profile=profile, cwd=cwd)


@pytest.mark.parametrize("profile", ["general", "study"])
def test_vault_tabs_run_bash_sandboxed_with_the_guard_still_asking(profile):
    box = _opts(profile).sandbox
    assert box["enabled"] and box["allowUnsandboxedCommands"] is False
    assert box["autoAllowBashIfSandboxed"] is False, "can_use_tool's denylist must still see every call"


def test_dev_tabs_are_not_sandboxed(tmp_path):
    assert _opts("dev", cwd=tmp_path).sandbox is None


def test_the_local_api_and_phone_door_are_unreachable_but_the_web_is_not():
    net = console_policy.bash_sandbox()["network"]
    assert {"localhost", "127.0.0.1", "::1", "0.0.0.0"} <= set(net["deniedDomains"])
    assert net["allowedDomains"] == ["*"] and net["allowLocalBinding"] is False


def test_credentials_and_the_apps_secrets_cant_be_read():
    deny = console_policy.bash_sandbox()["filesystem"]["denyRead"]
    for p in ("~/.ssh", "~/Library/Keychains", str(DATA_DIR.resolve()),
              str(console_policy.REPO / "backend" / ".env")):
        assert p in deny, p


def test_nothing_that_runs_later_unsandboxed_can_be_written():
    deny = console_policy.bash_sandbox()["filesystem"]["denyWrite"]
    for p in (str(console_policy.REPO), str(DATA_DIR.resolve()), "~/.claude", "~/Library/LaunchAgents",
              "~/.zshrc", "~/.ssh"):
        assert p in deny, p
    assert Path(console_policy.REPO, "backend", "app", "console.py").exists(), "REPO is the repo root"
