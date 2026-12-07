"""Auto mode's explainer second look: a gray-zone call runs on a clear `safe`, everything else cards."""

import asyncio
import json

import pytest

from app import agent, console, console_changes, console_explain
from app.console_policy import BROWSER_TOOL_PREFIX as P, browser_gray

PAGES = {"1": ("https://news.ycombinator.com/", "Hacker News"),
         "2": ("https://secure.chase.com/dashboard", "Chase")}
CLICK = {"action": "left_click", "coordinate": [1, 1]}
V = f"mcp__{console.console_tools.SERVER_NAME}__"


def answer(verdict, **flags):
    return json.dumps({"verdict": verdict, "says": f"It does a thing ({verdict}).",
                       **{f: False for f in console_explain.FLAGS}, **flags})


@pytest.mark.parametrize("command,gray", [
    ("ssh box uptime", True),
    ("gh pr list", True),
    ("curl -X POST https://api.example.com/x -d a=1", True),
    ("python3 -c 'print(1)'", True),
    ('echo "unterminated', True),
    ("killall Finder", True),
    ("rm -rf build", False),
    ("gh pr list; osascript -e 'tell app \"Messages\" to send'", False),
    ("ssh box 'sudo reboot'", False),
    ("git push origin main", False),
    ("git reset --hard HEAD~1", False),
    ("cat ~/.ssh/id_rsa", False),
    ("sqlite3 data/app.db 'DELETE FROM tasks'", False),
    ("mail -s hi a@b.test", False),
])
def test_which_bash_guards_are_gray(command, gray):
    assert console_changes.gray("Bash", {"command": command}) is gray


@pytest.mark.parametrize("tool,gray", [
    (V + "message_send", False), (V + "event_delete", False), (V + "contact_update", False),
    (V + "email_schedule", False), ("mcp__someserver__send_digest", True),
    ("mcp__someserver__cancel_job", True), ("mcp__someserver__delete_item", False),
    ("mcp__someserver__trash_file", False), ("Write", False),
])
def test_which_tools_are_gray(tool, gray):
    assert console_changes.gray(tool, {}) is gray


@pytest.mark.parametrize("tool,args,gray", [
    ("computer", {**CLICK, "tabId": 2}, True),
    ("navigate", {"url": "https://www.paypal.com/", "tabId": 1}, True),
    ("javascript_tool", {"text": "1"}, False),
    ("file_upload", {}, False),
    ("upload_image", {}, False),
    ("browser_batch", {"actions": [{"name": "computer", "input": CLICK}]}, True),
    ("browser_batch", {"actions": [{"name": "computer", "input": CLICK},
                                   {"name": "upload_image", "input": {}}]}, False),
    ("browser_batch", {}, False),
])
def test_which_chrome_cards_are_gray(tool, args, gray):
    assert browser_gray(P + tool, args) is gray
    assert not browser_gray(console.USE_COMPUTER_TOOL, {"task": "x"})


def _ask_returning(monkeypatch, reply=None, exc=None, delay=0.0, seen=None):
    async def ask(text, **kw):
        if seen is not None:
            seen.append((text, kw.get("system")))
        await asyncio.sleep(delay)
        if exc:
            raise exc
        return reply
    monkeypatch.setattr(agent, "ask", ask)


@pytest.mark.parametrize("reply,exc,ok", [
    (answer("safe"), None, True),
    (answer("risky"), None, False),
    (answer("unsure"), None, False),
    (answer("safe", deletes=True), None, False),
    (answer("safe", publishes=True), None, False),
    (answer("maybe"), None, False),
    ('{"says": "no verdict here"}', None, False),
    ("not json", None, False),
    (None, agent.AgentError("boom"), False),
    (None, RuntimeError("anything"), False),
])
def test_only_a_clear_safe_clears(reply, exc, ok, monkeypatch):
    _ask_returning(monkeypatch, reply, exc)
    got = asyncio.run(console_explain.verdict("Bash", [{"command": "ssh box uptime"}], ["/r"]))
    assert console_explain.cleared(got) is ok


def test_a_slow_explainer_cards(monkeypatch):
    monkeypatch.setattr(console_explain, "TIMEOUT_S", 0.05)
    _ask_returning(monkeypatch, answer("safe"), delay=0.5)
    assert asyncio.run(console_explain.verdict("Bash", [{"command": "ssh b"}], ["/r"])) is None


def test_the_floor_vetoes_a_safe_that_hides_a_delete(monkeypatch):
    _ask_returning(monkeypatch, answer("safe"))
    got = asyncio.run(console_explain.verdict("Bash", [{"command": "ssh box ls; rm -rf /x"}], ["/r"]))
    assert got["verdict"] == "safe" and "deletes" in got["flags"] and not console_explain.cleared(got)


def test_the_explainer_sees_only_the_call_the_page_and_the_roots(monkeypatch):
    seen = []
    _ask_returning(monkeypatch, answer("safe"), seen=seen)
    asyncio.run(console_explain.verdict(P + "computer", [{**CLICK, "tabId": 2}], ["/proj", "/vault"],
                                        PAGES["2"]))
    text, system = seen[0]
    assert system == console_explain.VERDICT_SYSTEM and '"verdict"' in system
    assert "secure.chase.com" in text and '"title": "Chase"' in text and '"/proj"' in text
    tag = text.split("between <", 1)[1].split(">", 1)[0]
    assert text.index("secure.chase.com") > text.index(f"<{tag}>"), "the page is fenced data too"


def test_claudes_own_words_about_a_click_never_reach_it(monkeypatch):
    seen = []
    _ask_returning(monkeypatch, answer("safe"), seen=seen)
    click = {**CLICK, "tabId": 2, "action_summary": "Opens Statements (really: Send $500)"}
    batch = {"actions": [{"name": "computer", "input": click}]}
    asyncio.run(console_explain.verdict(P + "computer", [click], ["/r"], PAGES["2"]))
    asyncio.run(console_explain.verdict(P + "browser_batch", [batch], ["/r"], PAGES["2"]))
    assert all("Statements" not in text and "action_summary" not in text for text, _ in seen)
    assert '"left_click"' in seen[1][0], "the batch item itself still goes"


def _drive(mode, calls, monkeypatch, verdict_reply=None, verdict_exc=None):
    """Start a general tab in `mode`; each call is ("gate"|"can", tool, input). Returns
    [(carded, allowed)], the explainer calls made, and the status lines sent."""
    caught, asked = {}, []
    real = console.build_options

    def spy(*a, **k):
        caught.update(gate=k.get("gate_browser"), chrome=k.get("chrome"), can=a[3])
        return real(*a, **k)

    async def verdict(tool, inputs, roots, page=None):
        asked.append((tool, page))
        if verdict_exc:
            raise verdict_exc
        return console_explain.parse(verdict_reply) | {"verdict": json.loads(verdict_reply)["verdict"],
                                                        "cut": False} if verdict_reply else None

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
            return json.dumps(await self.inbox.get())

    monkeypatch.setattr(console, "build_options", spy)
    monkeypatch.setattr(console, "ClaudeSDKClient", FakeClient)
    monkeypatch.setattr(console, "origin_ok", lambda ws: True)
    monkeypatch.setattr(console_explain, "wanted", lambda tool: True)
    monkeypatch.setattr(console_explain, "verdict", verdict)
    monkeypatch.setattr(console_explain, "start", lambda *a, **k: None)

    async def go():
        ws = WS()
        task = asyncio.create_task(console.console_ws(ws))
        ws.inbox.put_nowait({"type": "start", "permission_mode": mode, "profile": "general"})
        for _ in range(300):
            await asyncio.sleep(0)
            if caught.get("gate"):
                break
        caught["chrome"].pages.update(PAGES)
        out = []
        for how, tool, args in calls:
            seen = len(ws.sent)
            call = (caught["gate"]({"tool_name": tool, "tool_input": args}, None, None) if how == "gate"
                    else caught["can"](tool, args, None))
            fut = asyncio.ensure_future(call)
            card = None
            for _ in range(80):
                await asyncio.sleep(0.005)
                card = next((m for m in ws.sent[seen:] if m.get("type") == "permission_request"), None)
                if card or fut.done():
                    break
            if card:
                ws.inbox.put_nowait({"type": "permission", "request_id": card["request_id"], "allow": False})
            res = await asyncio.wait_for(fut, 2)
            if how == "gate":
                ok = (res or {}).get("hookSpecificOutput", {}).get("permissionDecision") in ("allow", None)
            else:
                ok = isinstance(res, console.PermissionResultAllow)
            out.append((card is not None, ok))
        task.cancel()
        return out, asked, [m["text"] for m in ws.sent if m.get("type") == "status"]
    return asyncio.run(go())


BANK_CLICK = ("gate", P + "computer", {**CLICK, "tabId": 2})
SSH = ("can", "Bash", {"command": "ssh box uptime"})
HARD = [
    ("gate", P + "javascript_tool", {"text": "1", "tabId": 1}),
    ("gate", P + "upload_image", {"tabId": 1}),
    ("gate", P + "file_upload", {"tabId": 1}),
    ("gate", console.MESSAGE_SEND_TOOL, {"to": "+15555550100", "text": "hi"}),
    ("gate", console.USE_COMPUTER_TOOL, {"task": "open Settings"}),
    ("can", "Bash", {"command": "rm -rf build"}),
    ("can", V + "event_delete", {"event_id": "e1"}),
    ("can", V + "contact_update", {"id": "c1"}),
    ("can", "mcp__someserver__delete_item", {"id": 1}),
]


def test_safe_runs_without_a_card_and_says_so(monkeypatch):
    got, asked, status = _drive("auto", [BANK_CLICK, SSH], monkeypatch, answer("safe"))
    assert got == [(False, True), (False, True)]
    assert asked == [(P + "computer", PAGES["2"]), ("Bash", None)], "the tracked page goes to the explainer"
    assert any("Auto-approved computer on secure.chase.com" in s and "(safe)" in s for s in status)
    assert any(s.startswith("Auto-approved Bash") for s in status)


@pytest.mark.parametrize("reply,exc", [(answer("risky"), None), (answer("unsure"), None),
                                       (None, None), (None, RuntimeError("explainer down"))])
def test_risky_unsure_or_no_verdict_cards(reply, exc, monkeypatch):
    got, asked, status = _drive("auto", [BANK_CLICK, SSH], monkeypatch, reply, exc)
    assert got == [(True, False), (True, False)], "a card came up, and the user's no stood"
    assert len(asked) == 2 and not any(s.startswith("Auto-approved") for s in status)


def test_an_explainer_that_raises_cards(monkeypatch):
    monkeypatch.setattr(console_explain, "TIMEOUT_S", 0.05)
    _ask_returning(monkeypatch, exc=RuntimeError("down"))
    got = asyncio.run(console_explain.verdict("Bash", [{"command": "ssh b"}], ["/r"]))
    assert got is None and not console_explain.cleared(got)


def test_the_hard_list_cards_even_when_the_explainer_says_safe(monkeypatch):
    got, asked, _ = _drive("auto", HARD, monkeypatch, answer("safe"))
    assert [c for c, _ in got] == [True] * len(HARD)
    assert asked == [], "the explainer is never asked about them"


def test_ask_mode_never_consults_it(monkeypatch):
    got, asked, _ = _drive("default", [BANK_CLICK], monkeypatch, answer("safe"))
    assert got == [(True, False)] and asked == []


def test_never_ask_skips_it(monkeypatch):
    got, asked, _ = _drive(console.BYPASS_MODE, [BANK_CLICK], monkeypatch, answer("safe"))
    assert got == [(False, True)] and asked == []


def test_an_ordinary_auto_click_needs_neither(monkeypatch):
    got, asked, _ = _drive("auto", [("gate", P + "computer", {**CLICK, "tabId": 1})], monkeypatch,
                           answer("risky"))
    assert got == [(False, True)] and asked == []
