"""Claude in Chrome's failures: one retry for a stale target, one status and no cards for a dead extension."""

import asyncio

import pytest

from app import console, console_chrome as cc

P = cc.BROWSER_TOOL_PREFIX
NOT_CONNECTED = ("Browser extension is not connected. Please ensure the Claude browser extension "
                 "is installed and running (https://claude.ai/chrome)")


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


@pytest.mark.parametrize("error", [
    "Couldn't determine which page this action targets. Re-read tabs_context_mcp and try again.",
    "Tab 2059855307 is not in Claude's tab group for this session.",
    "This session's tab group no longer exists. Its tabs were closed or moved out of the group",
    "Error capturing screenshot: Detached while handling command.",
])
def test_a_stale_target_gets_one_retry_then_a_stop(error):
    w = cc.ChromeWatch()
    assert w.after(P + "computer", error, failed=True) == cc.RETRY
    assert w.after(P + "computer", error, failed=True) == cc.STOP
    w.after(P + "computer", "ok", failed=False)
    assert w.after(P + "computer", error, failed=True) == cc.RETRY, "a success starts the count over"


def test_page_text_saying_the_words_is_not_an_error():
    w = cc.ChromeWatch()
    assert w.after(P + "get_page_text", "Browser extension is not connected", failed=False) is None
    assert w.down_at is None


def test_a_dead_extension_is_said_once_and_refuses_calls_until_it_reconnects():
    clock = Clock()
    w = cc.ChromeWatch(clock)
    assert w.after(P + "tabs_context_mcp", NOT_CONNECTED, failed=True) == cc.DOWN_FIRST
    assert w.after(P + "navigate", NOT_CONNECTED, failed=True) is None, "said once a turn"
    assert "Not sent" in w.refusal(P + "computer")
    assert w.refusal(P + "tabs_context_mcp") is None, "the probe still goes through"
    assert w.refusal("Bash") is None
    w.after(P + "tabs_context_mcp", "tabs: [...]", failed=False)
    assert w.refusal(P + "computer") is None, "a working call clears it"


def test_the_hold_lapses_and_a_new_turn_clears_it():
    clock = Clock()
    w = cc.ChromeWatch(clock)
    w.after(P + "navigate", NOT_CONNECTED, failed=True)
    clock.t += cc.DOWN_HOLD_S + 1
    assert w.refusal(P + "navigate") is None
    w.after(P + "navigate", NOT_CONNECTED, failed=True)
    asyncio.run(w.on_prompt({}, None, None))
    assert w.refusal(P + "navigate") is None and not w.told_down


@pytest.fixture
def chrome(monkeypatch):
    state = {"running": False, "opened": 0, "polls": 0, "connects_after": 2}

    def connected():
        state["polls"] += 1
        return state["opened"] > 0 and state["polls"] >= state["connects_after"]
    monkeypatch.setattr(cc, "chrome_running", lambda: state["running"])
    monkeypatch.setattr(cc, "open_chrome", lambda: state.__setitem__("opened", state["opened"] + 1))
    monkeypatch.setattr(cc, "extension_connected", connected)
    monkeypatch.setattr(cc, "REVIVE_POLL_S", 0.001)
    monkeypatch.setattr(cc, "REVIVE_WAIT_S", 0.01)
    return state


def _down(w):
    return asyncio.run(w.on_result({"hook_event_name": "PostToolUseFailure", "tool_name": P + "navigate",
                                    "error": NOT_CONNECTED}, None, None))


def test_a_closed_chrome_is_opened_and_the_call_retried(chrome):
    w = cc.ChromeWatch()
    out = _down(w)
    assert out["hookSpecificOutput"]["additionalContext"] == cc.REVIVED
    assert chrome["opened"] == 1
    assert w.refusal(P + "navigate") is None, "no hold: the retry has to go through"


def test_no_connect_in_time_falls_back_to_the_status_line(chrome):
    chrome["connects_after"] = 10 ** 6
    w = cc.ChromeWatch()
    assert _down(w)["hookSpecificOutput"]["additionalContext"] == cc.DOWN_FIRST
    assert "Not sent" in w.refusal(P + "navigate")


def test_a_running_chrome_is_left_alone(chrome):
    chrome["running"] = True
    assert _down(cc.ChromeWatch())["hookSpecificOutput"]["additionalContext"] == cc.DOWN_FIRST
    assert chrome["opened"] == 0


def test_chrome_is_opened_once_a_turn(chrome):
    w = cc.ChromeWatch()
    _down(w)
    _down(w)
    assert chrome["opened"] == 1
    asyncio.run(w.on_prompt({}, None, None))
    _down(w)
    assert chrome["opened"] == 2


def test_the_hook_answers_in_its_own_event():
    w = cc.ChromeWatch()
    out = asyncio.run(w.on_result({"hook_event_name": "PostToolUseFailure", "tool_name": P + "find",
                                   "error": "Couldn't determine which page this action targets."},
                                  None, None))
    assert out == {"hookSpecificOutput": {"hookEventName": "PostToolUseFailure",
                                          "additionalContext": cc.RETRY}}
    assert asyncio.run(w.on_result({"hook_event_name": "PostToolUse", "tool_name": P + "find",
                                    "tool_response": "found"}, None, None)) == {}


def test_chrome_sessions_carry_the_watch_hooks(monkeypatch):
    monkeypatch.setattr(console, "CONSOLE_CHROME", True)
    w = cc.ChromeWatch()

    async def gate(*_):
        return {}
    o = console.build_options(None, None, "default", None, None, gate_browser=gate, chrome=w)
    for event in ("PostToolUse", "PostToolUseFailure"):
        assert any(m.matcher == f"{P}.*" and w.on_result in m.hooks for m in o.hooks[event])
    assert any(w.on_prompt in m.hooks for m in o.hooks["UserPromptSubmit"])
    plain = console.build_options(None, None, "default", None, None, profile="study", gate_browser=gate)
    assert "PostToolUseFailure" not in plain.hooks


def test_the_gate_refuses_without_a_card_while_the_extension_is_down(monkeypatch):
    caught = {}
    real = console.build_options

    def spy(*a, **k):
        caught["gate"], caught["chrome"] = k.get("gate_browser"), k.get("chrome")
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
        ws.inbox.put_nowait({"type": "start", "permission_mode": "default"})
        for _ in range(200):
            await asyncio.sleep(0)
            if "gate" in caught:
                break
        gate, watch = caught["gate"], caught["chrome"]
        watch.after(P + "tabs_context_mcp", NOT_CONNECTED, failed=True)
        out = (await gate({"tool_name": P + "navigate", "tool_input": {"url": "https://x.com"}},
                          None, None))["hookSpecificOutput"]
        assert out["permissionDecision"] == "deny" and "Not sent" in out["permissionDecisionReason"]
        assert not [m for m in ws.sent if m.get("type") == "permission_request"], "no card for a dead call"
        task.cancel()
    asyncio.run(go())
