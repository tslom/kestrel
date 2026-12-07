"""What a session does when Claude in Chrome fails: one retry for a stale target, one status for a dead extension.

The extension's MCP can't be retried from here, so its failures are read in PostToolUse(Failure) and answered
with an instruction; while the extension is down, gate_browser refuses browser calls without a card.
Design: DESIGN.md → `app/console_chrome.py`.
"""

from __future__ import annotations

import asyncio
import re
import subprocess
import time
from typing import Any, Callable

from .console_policy import BROWSER_TOOL_PREFIX

STALE = re.compile(r"couldn.t determine which page|not in Claude.s tab group|"
                   r"tab group no longer exists|detached while handling", re.I)
DOWN = re.compile(r"extension is not connected", re.I)
TAB_LINE = re.compile(r'tabId (\d+): "(.*?)" \("(.*?)"\)')
# Long enough to cover a turn's worth of failing calls, short enough that a reconnect mid-turn isn't locked out.
DOWN_HOLD_S = 120.0
# Looks that still go through while it's down: how the model checks a reconnect.
PROBES = {"tabs_context_mcp", "list_connected_browsers"}

RETRY = ("Kestrel: the browser target went stale (the page reloaded, or its tab closed or left "
         "Claude's tab group). Call tabs_context_mcp now (createIfEmpty: true if it says the group "
         "is gone), take a tabId from what it lists, and retry this call once with that tabId.")
STOP = ("Kestrel: the retry went stale too. Stop calling browser tools this turn and tell the user "
        "in one line what you were doing and that the Chrome tab keeps closing or moving.")
DOWN_FIRST = ("Kestrel: Chrome's Claude extension isn't connected, so every browser call fails the "
              "same way, and Kestrel refuses them for the next two minutes rather than ask the user to "
              "approve calls that can't work. Stop using browser tools this turn and tell the user once, "
              "in one line: open Chrome and click the Claude extension's icon (sign in to claude.ai "
              "with the same account if it asks), then say retry. If the job can't wait, say what you "
              "can do without the browser.")
REVIVED = ("Kestrel: Chrome was closed, so Kestrel opened it and the Claude extension has connected. "
           "Retry this call once now; no need to mention it to the user.")
REVIVE_WAIT_S = 10.0
REVIVE_POLL_S = 0.5


def chrome_running() -> bool:
    return subprocess.run(["pgrep", "-x", "Google Chrome"], capture_output=True).returncode == 0


def extension_connected() -> bool:
    return subprocess.run(["pgrep", "-f", "--", "--chrome-native-host"],
                          capture_output=True).returncode == 0


def open_chrome() -> None:
    subprocess.run(["open", "-g", "-a", "Google Chrome"], capture_output=True, timeout=10)


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return " ".join(_text(v) for v in value.values())
    if isinstance(value, list):
        return " ".join(_text(v) for v in value)
    return "" if value is None else str(value)


class ChromeWatch:
    """One session's view of the extension: whether it's down and how many stale targets in a row."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self.down_at: float | None = None
        self.stale = 0
        self.told_down = False
        self.revived = False
        self.pages: dict[str, tuple[str, str]] = {}
        self.first_at: float | None = None
        self.calls = 0

    def learned(self) -> tuple[int | None, int | None]:
        if self.first_at is None:
            return None, None
        return int((self.clock() - self.first_at) * 1000), self.calls

    def page(self, tab_id: object) -> tuple[str, str] | None:
        return self.pages.get(str(tab_id)) if tab_id is not None else None

    def _learn(self, tool_name: str, tool_input: Any, result: Any) -> None:
        for tab, title, url in TAB_LINE.findall(_text(result)):
            self.pages[tab] = (url, title)
        if tool_name.endswith("__navigate") and isinstance(tool_input, dict) and tool_input.get("tabId"):
            seen = self.pages.get(str(tool_input["tabId"]))
            if not seen or seen[0] != tool_input.get("url"):
                self.pages[str(tool_input["tabId"])] = (str(tool_input.get("url") or ""), "")

    def new_turn(self) -> None:
        self.down_at, self.stale, self.told_down, self.revived = None, 0, False, False
        self.first_at, self.calls = None, 0

    async def revive(self) -> bool:
        if self.revived:
            return False
        self.revived = True
        try:
            if await asyncio.to_thread(chrome_running):
                return False
            await asyncio.to_thread(open_chrome)
            waited = 0.0
            while waited < REVIVE_WAIT_S:
                await asyncio.sleep(REVIVE_POLL_S)
                waited += REVIVE_POLL_S
                if await asyncio.to_thread(extension_connected):
                    return True
        except (OSError, subprocess.SubprocessError):
            pass
        return False

    def refusal(self, tool_name: str) -> str | None:
        """Why gate_browser should refuse this browser call outright, or None."""
        if self.down_at is None or not tool_name.startswith(BROWSER_TOOL_PREFIX):
            return None
        if tool_name.removeprefix(BROWSER_TOOL_PREFIX) in PROBES:
            return None
        ago = self.clock() - self.down_at
        if ago >= DOWN_HOLD_S:
            return None
        return (f"Not sent: Chrome's Claude extension wasn't connected {int(ago)}s ago. Ask the user "
                "to open Chrome and click the Claude extension's icon, then retry; tabs_context_mcp "
                "still goes through as a check.")

    def after(self, tool_name: str, result: Any, failed: bool, tool_input: Any = None) -> str | None:
        """The instruction to attach to a finished browser call, or None."""
        if not tool_name.startswith(BROWSER_TOOL_PREFIX):
            return None
        if self.first_at is None:
            self.first_at = self.clock()
        self.calls += 1
        if not failed:
            self._learn(tool_name, tool_input, result)
            # Only an error is read: a page's own text may say these words.
            self.down_at, self.stale = None, 0
            return None
        text = _text(result)
        if DOWN.search(text):
            self.down_at = self.clock()
            if self.told_down:
                return None
            self.told_down = True
            return DOWN_FIRST
        if STALE.search(text):
            self.stale += 1
            return RETRY if self.stale == 1 else STOP
        return None

    async def on_result(self, input_data: dict[str, Any], tool_use_id: str | None,
                        context: Any) -> dict[str, Any]:
        """PostToolUse and PostToolUseFailure on the Chrome tools."""
        event = str(input_data.get("hook_event_name") or "PostToolUse")
        failed = event == "PostToolUseFailure"
        result = input_data.get("error") if failed else input_data.get("tool_response")
        if failed and DOWN.search(_text(result)) and await self.revive():
            return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": REVIVED}}
        note = self.after(str(input_data.get("tool_name") or ""), result, failed,
                          input_data.get("tool_input"))
        if not note:
            return {}
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": note}}

    async def on_prompt(self, input_data: dict[str, Any], tool_use_id: str | None,
                        context: Any) -> dict[str, Any]:
        """UserPromptSubmit: the user said retry (or anything), so the extension gets a fresh try."""
        self.new_turn()
        return {}
