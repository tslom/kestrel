"""Claude in Chrome follows the tab's permission mode; message_send and use_computer card in every mode."""

import asyncio
import json

import pytest

from app import console, console_chrome
from app.console_policy import BROWSER_TOOL_PREFIX as P, browser_card, browser_sensitive

BANK = ("https://secure.chase.com/web/auth/dashboard", "Chase Online")
NEWS = ("https://news.ycombinator.com/", "Hacker News")
PAGES = {"1": NEWS, "2": BANK, "3": ("https://shop.test/checkout", "Checkout"),
         "4": ("https://github.com/settings/security", "Security · GitHub")}


def page(tab):
    return PAGES.get(str(tab))


CLICK = {"action": "left_click", "coordinate": [1, 1]}
CASES = [
    # tool, input, ask, auto, never ask
    ("read_page", {"tabId": 2}, False, False, False),
    ("computer", {"action": "screenshot", "tabId": 2}, False, False, False),
    ("computer", {**CLICK, "tabId": 1}, True, False, False),
    ("form_input", {"ref": "r", "value": "x", "tabId": 1}, True, False, False),
    ("navigate", {"url": "https://example.com/docs", "tabId": 1}, True, False, False),
    ("navigate", {"url": "http://localhost:5173/", "tabId": 1}, False, False, False),
    ("computer", {**CLICK, "tabId": 2}, True, True, False),
    ("computer", {**CLICK, "tabId": 3}, True, True, False),
    ("computer", {**CLICK, "tabId": 4}, True, True, False),
    ("computer", {**CLICK, "tabId": 99}, True, True, False),
    ("navigate", {"url": "https://www.paypal.com/myaccount", "tabId": 1}, True, True, False),
    ("navigate", {"url": "https://store.test/cart/payment", "tabId": 1}, True, True, False),
    ("javascript_tool", {"text": "1", "tabId": 1}, True, True, False),
    ("file_upload", {"tabId": 1}, True, True, False),
    ("upload_image", {"tabId": 1}, True, True, False),
    ("browser_batch", {"actions": [{"name": "computer", "input": {**CLICK, "tabId": 1}},
                                   {"name": "navigate", "input": {"url": "https://a.test", "tabId": 1}}]},
     True, False, False),
    ("browser_batch", {"actions": [{"name": "computer", "input": {**CLICK, "tabId": 1}},
                                   {"name": "javascript_tool", "input": {"text": "1"}}]}, True, True, False),
    ("browser_batch", {}, True, True, False),
]


@pytest.mark.parametrize("tool,args,ask,auto,never", CASES)
def test_each_mode_cards_what_it_should(tool, args, ask, auto, never):
    assert browser_card(P + tool, args, "default", page) is ask
    assert browser_card(P + tool, args, "auto", page) is auto
    assert browser_card(P + tool, args, console.BYPASS_MODE, page) is never
    assert browser_card(P + tool, args, "plan", page) is ask, "plan and acceptEdits ask like ask"
    assert browser_card(P + tool, args, "acceptEdits", page) is ask


@pytest.mark.parametrize("url,title,hit", [
    ("https://www.bankofamerica.com/", "", True),
    ("https://onlinebanking.usbank.com/x", "", True),
    ("https://my.navyfederalcreditunion.org", "", True),
    ("https://golden1fcu.org/login", "", True),
    ("https://amazon.com/gp/buy/spc/handlers/display.html", "Checkout", True),
    ("https://accounts.google.com/signin/v2/challenge/pwd", "", True),
    ("https://example.com/billing", "", True),
    ("https://docs.python.org/3/library/re.html", "re — Regular expressions", False),
    ("https://github.com/anthropics/claude-code/issues", "Issues", False),
    ("https://bankrate.example.org/x", "", True),
    ("https://www.instagram.com/", "Instagram", False),
    ("https://careers-sas.icims.com/jobs/42781/candidate", "Candidate Profile", False),
])
def test_sensitive_pages(url, title, hit):
    assert browser_sensitive(url, title) is hit


def test_the_watch_learns_pages_from_results_and_navigate():
    w = console_chrome.ChromeWatch()
    w.after(P + "tabs_context_mcp", 'Tab Context:\n  • tabId 7: "Dashboard | Quinncia" ("https://app.quinncia.io/")',
            False)
    assert w.page(7) == ("https://app.quinncia.io/", "Dashboard | Quinncia")
    w.after(P + "navigate", "Navigated", False, {"tabId": 7, "url": "https://chase.com/"})
    assert w.page(7) == ("https://chase.com/", "")
    w.after(P + "navigate", "boom", True, {"tabId": 8, "url": "https://x.test/"})
    assert w.page(8) is None, "a failed navigate didn't move the tab"


def _drive(mode, profile, calls, monkeypatch, tmp_path, pages=PAGES):
    """Start a tab in `mode`, run each (tool, input) through the real gate; True where a card came up."""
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
            return json.dumps(await self.inbox.get())

    monkeypatch.setattr(console, "build_options", spy)
    monkeypatch.setattr(console, "ClaudeSDKClient", FakeClient)
    monkeypatch.setattr(console, "origin_ok", lambda ws: True)

    async def go():
        ws = WS()
        task = asyncio.create_task(console.console_ws(ws))
        start = {"type": "start", "permission_mode": mode, "profile": profile}
        if profile == "dev":
            start["project"] = str(tmp_path)
        ws.inbox.put_nowait(start)
        for _ in range(300):
            await asyncio.sleep(0)
            if caught.get("gate"):
                break
        caught["chrome"].pages.update(pages)
        out = []
        for tool, args in calls:
            seen = len(ws.sent)
            hook = asyncio.ensure_future(caught["gate"]({"tool_name": tool, "tool_input": args}, None, None))
            card = None
            for _ in range(60):
                await asyncio.sleep(0.005)
                card = next((m for m in ws.sent[seen:] if m.get("type") == "permission_request"), None)
                if card or hook.done():
                    break
            if card:
                ws.inbox.put_nowait({"type": "permission", "request_id": card["request_id"], "allow": True})
            res = await asyncio.wait_for(hook, 2)
            decision = res.get("hookSpecificOutput", {}).get("permissionDecision") if res else None
            out.append((card is not None, decision))
        task.cancel()
        return out
    return asyncio.run(go())


GATE_CALLS = [
    (P + "computer", {**CLICK, "tabId": 1}),
    (P + "computer", {**CLICK, "tabId": 2}),
    (P + "javascript_tool", {"text": "1", "tabId": 1}),
    (console.MESSAGE_SEND_TOOL, {"to": "+15555550100", "text": "hi"}),
    (console.USE_COMPUTER_TOOL, {"task": "open Settings"}),
]


@pytest.mark.parametrize("mode,cards", [
    ("default", [True, True, True, True, True]),
    ("auto", [False, True, True, True, True]),
    (console.BYPASS_MODE, [False, False, False, True, True]),
])
def test_the_real_gate_in_a_general_tab(mode, cards, monkeypatch, tmp_path):
    got = _drive(mode, "general", GATE_CALLS, monkeypatch, tmp_path)
    assert [c for c, _ in got] == cards
    assert all(d == "allow" for _, d in got), "an allowed card, or no card, lets the call run"


def test_a_dev_tab_defaults_to_never_ask_and_keeps_its_hooks(monkeypatch, tmp_path):
    from app import console_profiles
    assert console_profiles.start_mode("dev", None) == console.BYPASS_MODE
    assert console_profiles.start_mode("general", None) == console_profiles.start_mode("study", None) == "auto"
    monkeypatch.setattr(console, "CONSOLE_CHROME", True)

    async def gate(*_):
        return {}
    o = console.build_options(None, None, console.BYPASS_MODE, None, None, profile="dev", cwd=tmp_path,
                              gate_browser=gate)
    chrome = [m for m in o.hooks["PreToolUse"] if (m.matcher or "").startswith(P)]
    assert chrome and gate in chrome[0].hooks, "never ask still runs the gate (the down-extension hold)"
    assert "user" in o.setting_sources, "~/.claude hooks (git_guard) load in every mode"
    assert "git-safe" in {p.name for p in console.console_worktree.SHIMS.iterdir()}
    assert "no card will stop it" in o.system_prompt["append"]


def test_ask_mode_still_offers_yes_for_the_rest_of_the_turn(monkeypatch, tmp_path):
    got = _drive("default", "general", [(P + "computer", {**CLICK, "tabId": 1})], monkeypatch, tmp_path)
    assert got == [(True, "allow")]
