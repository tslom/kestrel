"""Every deploy cards through the gate texts use, in every mode; ordinary npm/wrangler work doesn't."""

import asyncio

import pytest

from app import console, console_policy, console_prompt

DEPLOYS = [
    "npm run deploy", "cd ~/Projects/example-site && npm run deploy:prod", "npx wrangler deploy",
    "wrangler pages deploy out", "npx opennextjs-cloudflare deploy",
    "npx wrangler d1 migrations apply DB --remote", "wrangler secret put STRIPE_KEY",
    "echo x | npx wrangler secret delete OLD", 'bash -c "npm run deploy"', "yarn deploy",
    "bunx wrangler deploy --env production", "wrangler versions deploy",
]
READS = [
    "npm run build", "npm test", "npm install", "npm run dev", "npx wrangler whoami",
    "wrangler secret list", "wrangler d1 migrations list DB --remote",
    "wrangler d1 migrations apply DB --local", "wrangler tail", "git log --grep deploy",
    "cat deploy.md",
]


@pytest.mark.parametrize("command", DEPLOYS)
def test_these_are_deploys(command):
    assert console_policy.is_deploy(command)


@pytest.mark.parametrize("command", READS)
def test_these_are_not(command):
    assert not console_policy.is_deploy(command)


@pytest.mark.parametrize("profile", ["general", "dev"])
@pytest.mark.parametrize("mode", ["default", "auto", console.BYPASS_MODE])
def test_bash_goes_through_the_gate_in_every_mode_and_profile(profile, mode, tmp_path):
    async def gate(*_):
        return {}
    o = console.build_options(None, None, mode, None, None, profile=profile,
                              cwd=tmp_path if profile == "dev" else None, gate_browser=gate)
    assert any("Bash" in (m.matcher or "").split("|") and gate in m.hooks for m in o.hooks["PreToolUse"])


def test_a_deploy_raises_the_card_in_bypass_and_a_read_does_not(monkeypatch):
    caught = {}
    real = console.build_options

    def spy(*a, **k):
        caught["gate"] = k.get("gate_browser")
        caught["can_use_tool"] = a[3]
        return real(*a, **k)

    class FakeClient:
        def __init__(self, options=None):
            pass

        async def connect(self):
            pass

        async def disconnect(self):
            pass

        async def receive_messages(self):
            await asyncio.Event().wait()
            yield

    class WS:
        def __init__(self):
            self.inbox, self.sent, self.headers, self.query_params = asyncio.Queue(), [], {}, {}

        async def accept(self):
            pass

        async def send_json(self, p):
            self.sent.append(p)

        async def receive_text(self):
            import json
            return json.dumps(await self.inbox.get())

    monkeypatch.setattr(console, "build_options", spy)
    monkeypatch.setattr(console, "ClaudeSDKClient", FakeClient)
    monkeypatch.setattr(console, "origin_ok", lambda ws: True)

    async def go():
        ws = WS()
        task = asyncio.create_task(console.console_ws(ws))
        ws.inbox.put_nowait({"type": "start", "permission_mode": console.BYPASS_MODE})
        for _ in range(200):
            await asyncio.sleep(0)
            if "gate" in caught:
                break
        gate = caught["gate"]
        assert await gate({"tool_name": "Bash", "tool_input": {"command": "npx wrangler whoami"}},
                          None, None) == {}, "a read passes the gate untouched"
        hook = asyncio.ensure_future(gate(
            {"tool_name": "Bash", "tool_input": {"command": "npm run deploy"}}, None, None))
        for _ in range(200):
            await asyncio.sleep(0.01)
            cards = [m for m in ws.sent if m.get("type") == "permission_request"]
            if cards:
                break
        assert cards and cards[0].get("always_label") is None, "a deploy cards, and never for good"
        assert console_policy.DEPLOY_GUARD in str(cards[0])
        ws.inbox.put_nowait({"type": "permission", "request_id": cards[0]["request_id"], "allow": False})
        out = (await asyncio.wait_for(hook, 2))["hookSpecificOutput"]
        assert out["permissionDecision"] == "deny"
        task.cancel()
    asyncio.run(go())


def test_spawned_tabs_deploy_only_when_asked():
    text = console_prompt.SPAWNED_APPEND
    assert "never deploy" not in text and "deploy only when the user asked" in text
