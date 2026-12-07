"""Setup: what Kestrel needs from this Mac, each with a live status and a fix.

A `Need` is one row: a reason, a check, and a fix (ask, or open the right
System Settings pane). Sections group them, so provider installs can join as
their own section later. Design: DESIGN.md → Setup (`app/permissions.py`).
"""

from __future__ import annotations

import ctypes
import json
import os
import sqlite3
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, HTTPException

from . import macos, notify
from .config import DATA_DIR
from .providers import messages

router = APIRouter(prefix="/api/setup")

BUNDLE_ID = "local.vault-dashboard"   # scripts/make-app.sh: what TCC knows Kestrel by
PRIVACY = "x-apple.systempreferences:com.apple.preference.security?Privacy_"
NOTIFY_PANE = f"x-apple.systempreferences:com.apple.Notifications-Settings.extension?id={BUNDLE_ID}"
USER_TCC = Path.home() / "Library/Application Support/com.apple.TCC/TCC.db"
SYSTEM_TCC = Path("/Library/Application Support/com.apple.TCC/TCC.db")
APP_BUNDLE = Path(__file__).resolve().parents[2] / "Kestrel.app"
NOTIFY_STATUS = DATA_DIR / "notify_status.json"   # written by the launcher (desktop_shell.Notifier)

GRANTED, MISSING, UNASKED, UNKNOWN = "granted", "missing", "unasked", "unknown"
NOT_NEEDED = "not_needed"
TCC_ROWS = {"accessibility": ("kTCCServiceAccessibility", SYSTEM_TCC),
            "screen": ("kTCCServiceScreenCapture", SYSTEM_TCC),
            "microphone": ("kTCCServiceMicrophone", USER_TCC),
            "disk": ("kTCCServiceSystemPolicyAllFiles", SYSTEM_TCC)}
STALE = ("On in System Settings, but for an older build of Kestrel, so macOS ignores it. "
         "Remove Kestrel with − and add it again (Kestrel.app in the vault-dashboard folder).")
OFF = "Turned off for Kestrel in System Settings."
NOT_LISTED = "Kestrel isn't in the list yet: Open Settings, then add it with + and turn it on."

Check = Callable[[], "tuple[str, str]"]   # (state, detail)


@dataclass(frozen=True)
class Need:
    id: str
    title: str
    reason: str
    check: Check
    pane: str
    ask: Callable[[], None] | None = None   # shows the system prompt; only while UNASKED
    enlist: Callable[[], None] | None = None  # puts Kestrel in the pane's list before it opens
    page_asks: bool = False                  # the page asks (getUserMedia), not the server



def _lib(path: str):
    return ctypes.cdll.LoadLibrary(path)


def _ax(prompt: bool) -> bool:
    ax = _lib("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    if not prompt:
        ax.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(ax.AXIsProcessTrusted())
    import objc
    from Foundation import NSDictionary
    opts = NSDictionary.dictionaryWithDictionary_({"AXTrustedCheckOptionPrompt": True})
    ax.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
    ax.AXIsProcessTrustedWithOptions.argtypes = [ctypes.c_void_p]
    return bool(ax.AXIsProcessTrustedWithOptions(objc.pyobjc_id(opts)))


UNREADABLE = (-1, b"")


def stored_grant(service: str, db: Path) -> tuple[int, bytes] | None:
    try:
        con = sqlite3.connect(f"{Path(db).as_uri()}?mode=ro", uri=True, timeout=5)
        try:
            row = con.execute("SELECT auth_value, csreq FROM access WHERE service=? AND client=?",
                              (service, BUNDLE_ID)).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return UNREADABLE
    return (int(row[0]), bytes(row[1] or b"")) if row else None


def grant_applies(csreq: bytes, bundle: Path = APP_BUNDLE) -> bool | None:
    if not csreq or not bundle.exists():
        return None
    try:
        with tempfile.NamedTemporaryFile(suffix=".req") as f:
            f.write(csreq)
            f.flush()
            text = subprocess.run(["csreq", "-r", f.name, "-t"], capture_output=True,
                                  text=True, timeout=10).stdout.strip()
        if not text:
            return None
        return subprocess.run(["codesign", "-v", f"-R={text}", str(bundle)],
                              capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return None


def why_missing(need_id: str, fallback: str) -> str:
    service, db = TCC_ROWS[need_id]
    row = stored_grant(service, db)
    if row is None:
        return NOT_LISTED if db.exists() else fallback
    if row == UNREADABLE:
        return fallback
    auth, csreq = row
    if auth != 2:
        return OFF
    return STALE if grant_applies(csreq) is False else fallback


def accessibility() -> tuple[str, str]:
    try:
        return (GRANTED, "") if _ax(False) else (MISSING, why_missing("accessibility", NOT_LISTED))
    except Exception as e:   # no ApplicationServices: not a Mac
        return UNKNOWN, f"can't check here ({e})"


def screen_recording() -> tuple[str, str]:
    try:
        import Quartz
        if Quartz.CGPreflightScreenCaptureAccess():
            return GRANTED, ""
        return MISSING, why_missing("screen", NOT_LISTED)
    except Exception as e:
        return UNKNOWN, f"can't check here ({e})"


def _ask_screen() -> None:
    import Quartz
    Quartz.CGRequestScreenCaptureAccess()


def microphone() -> tuple[str, str]:
    from . import voice
    if not voice.mic_enabled():
        return NOT_NEEDED, "Voice is off in Settings → Voice, so Kestrel never opens the mic."
    try:
        import objc
        ns: dict = {}
        objc.loadBundle("AVFoundation", ns,
                        bundle_path="/System/Library/Frameworks/AVFoundation.framework")
        status = ns["AVCaptureDevice"].authorizationStatusForMediaType_("soun")
    except Exception as e:
        return UNKNOWN, f"can't check here ({e})"
    if int(status) == 3:
        return GRANTED, ""
    if int(status) == 0 and stored_grant(*TCC_ROWS["microphone"]) is None:
        return UNASKED, ""
    return MISSING, why_missing("microphone", OFF)


def full_disk_access() -> tuple[str, str]:
    h = messages.health()
    if h["state"] == "ok":
        return GRANTED, ""
    if h["state"] == "off":
        return UNKNOWN, "No Messages history on this Mac, so it isn't needed."
    return MISSING, why_missing("disk", "Add Kestrel with + (Kestrel.app in the vault-dashboard folder).")


# Apple Events: AEDeterminePermissionToAutomateTarget answers without prompting,
# but only while the target runs; otherwise TCC.db says (Kestrel has FDA).
class _AEDesc(ctypes.Structure):
    _fields_ = [("descriptorType", ctypes.c_uint32), ("dataHandle", ctypes.c_void_p)]


def _fourcc(s: str) -> int:
    return int.from_bytes(s.encode(), "big")


NO_ERR, NOT_PERMITTED, WOULD_ASK, NOT_RUNNING = 0, -1743, -1744, -600


def _ae_permission(bundle: str, ask: bool) -> int:
    cs = _lib("/System/Library/Frameworks/CoreServices.framework/CoreServices")
    cs.AECreateDesc.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.c_long,
                                ctypes.POINTER(_AEDesc)]
    cs.AECreateDesc.restype = ctypes.c_int16
    cs.AEDisposeDesc.argtypes = [ctypes.POINTER(_AEDesc)]
    cs.AEDeterminePermissionToAutomateTarget.argtypes = [
        ctypes.POINTER(_AEDesc), ctypes.c_uint32, ctypes.c_uint32, ctypes.c_bool]
    cs.AEDeterminePermissionToAutomateTarget.restype = ctypes.c_int32
    desc, raw = _AEDesc(), bundle.encode()
    if cs.AECreateDesc(_fourcc("bund"), raw, len(raw), ctypes.byref(desc)) != 0:
        raise RuntimeError("AECreateDesc failed")
    try:
        return int(cs.AEDeterminePermissionToAutomateTarget(
            ctypes.byref(desc), _fourcc("****"), _fourcc("****"), ask))
    finally:
        cs.AEDisposeDesc(ctypes.byref(desc))


def tcc_apple_events(bundle: str, db: Path = USER_TCC) -> str:
    """Kestrel's stored Apple Events answer for `bundle`, read-only."""
    try:
        con = sqlite3.connect(f"{Path(db).as_uri()}?mode=ro", uri=True, timeout=1)
        try:
            row = con.execute(
                "SELECT auth_value FROM access WHERE service='kTCCServiceAppleEvents'"
                " AND client=? AND indirect_object_identifier=?", (BUNDLE_ID, bundle)).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return UNKNOWN
    if row is None:
        return UNASKED
    return GRANTED if row[0] == 2 else MISSING


def automation(bundle: str, app: str) -> Check:
    def check() -> tuple[str, str]:
        try:
            code = _ae_permission(bundle, ask=False)
        except Exception as e:
            return UNKNOWN, f"can't check here ({e})"
        if code == NO_ERR:
            return GRANTED, ""
        if code == NOT_PERMITTED:
            return MISSING, f"Turn on {app} under Kestrel in Automation."
        if code == WOULD_ASK:
            return UNASKED, ""
        state = tcc_apple_events(bundle)
        return state, ("" if state != UNKNOWN else f"Open {app} once and check again.")
    return check


PROBES = {"com.apple.AddressBook": 'tell application "Contacts" to count people',
          "com.apple.MobileSMS": 'tell application "Messages" to count chats',
          "com.apple.reminders": 'tell application "Reminders" to count lists'}
PROMPT_WAIT_S = 130


def _ask_automation(bundle: str) -> Callable[[], None]:
    def ask() -> None:
        def run() -> None:
            try:
                subprocess.run(["open", "-g", "-b", bundle], capture_output=True,
                               timeout=10, check=False)
                macos.osascript(PROBES[bundle], timeout=PROMPT_WAIT_S)
            except Exception as e:
                print(f"[setup] asking for {bundle}: {e}")
        threading.Thread(target=run, name=f"ask-{bundle}", daemon=True).start()
    return ask


# Notifications: only the window process (the bundle) can ask UNUserNotificationCenter.
NOTIFY_STATES = {0: UNASKED, 1: MISSING, 2: GRANTED, 3: GRANTED, 4: GRANTED}


def notifications(wait: float = 1.5) -> tuple[str, str]:
    asked = time.time()
    if not notify.ask_window({"op": "notify-status"}):
        return UNKNOWN, "Only Kestrel.app posts its own banners; this server wasn't started by it."
    while True:
        try:
            if os.path.getmtime(NOTIFY_STATUS) >= asked:
                status = json.loads(NOTIFY_STATUS.read_text()).get("status")
                state = NOTIFY_STATES.get(status, UNKNOWN)
                return state, ("" if state != MISSING else "Allow notifications for Kestrel.")
        except (OSError, ValueError):
            pass
        if time.time() - asked > wait:
            return UNKNOWN, "The window didn't answer; reopen Kestrel and check again."
        time.sleep(0.05)


# ---------------------------------------------------------------- registry

MAC = (
    Need("microphone", "Microphone",
         "Talk to the console. Audio is transcribed on this Mac and never leaves it.",
         microphone, PRIVACY + "Microphone", page_asks=True),
    Need("notifications", "Notifications",
         "A banner when a tab needs you or finishes while you're elsewhere.",
         notifications, NOTIFY_PANE),
    Need("accessibility", "Accessibility",
         "Computer use: Claude clicks and types for you, only when you ask.",
         accessibility, PRIVACY + "Accessibility", enlist=lambda: _ax(True)),
    Need("screen", "Screen Recording",
         "Computer use: Claude sees the screen while it works for you.",
         screen_recording, PRIVACY + "ScreenCapture", enlist=_ask_screen),
    Need("messages", "Automation: Messages",
         "Send the texts you approve.",
         automation("com.apple.MobileSMS", "Messages"), PRIVACY + "Automation",
         ask=_ask_automation("com.apple.MobileSMS")),
    Need("contacts", "Automation: Contacts",
         "Add and fix contacts when you ask.",
         automation("com.apple.AddressBook", "Contacts"), PRIVACY + "Automation",
         ask=_ask_automation("com.apple.AddressBook")),
    Need("reminders", "Automation: Reminders",
         "Alarms ring on your phone through Reminders.",
         automation("com.apple.reminders", "Reminders"), PRIVACY + "Automation",
         ask=_ask_automation("com.apple.reminders")),
    Need("disk", "Full Disk Access",
         "Read your Messages history for People, replies and the brief.",
         full_disk_access, PRIVACY + "AllFiles"),
)

SECTIONS = (("mac", "Mac permissions", MAC),)
NEEDS = {n.id: n for _, _, needs in SECTIONS for n in needs}


def action(need: Need, state: str) -> dict | None:
    """What the row's button does: ask (the system prompt) or open the pane."""
    if state in (GRANTED, NOT_NEEDED):
        return None
    if state == UNASKED and need.page_asks:
        return {"kind": "page", "label": "Allow"}
    if state == UNASKED and need.ask:
        return {"kind": "ask", "label": "Allow"}
    return {"kind": "open", "label": "Open Settings"}


def row(need: Need) -> dict:
    state, detail = need.check()
    return {"id": need.id, "title": need.title, "reason": need.reason,
            "state": state, "detail": detail, "action": action(need, state)}


@router.get("")
def setup() -> dict:
    sections = [{"id": sid, "title": title, "items": [row(n) for n in needs]}
                for sid, title, needs in SECTIONS]
    items = [i for s in sections for i in s["items"]]
    return {"sections": sections,
            "missing": sum(i["state"] in (MISSING, UNASKED) for i in items),
            "in_app": notify.WINDOW_FD is not None}


@router.post("/{need_id}/fix")
def fix(need_id: str) -> dict:
    need = NEEDS.get(need_id)
    if need is None:
        raise HTTPException(404, f"no setup item {need_id!r}")
    state, _ = need.check()
    act = action(need, state) or {"kind": None}
    if act["kind"] == "ask":
        need.ask()
    elif act["kind"] == "open":
        if need.enlist:
            try:
                need.enlist()
            except Exception as e:   # the pane still opens; adding by hand works
                print(f"[setup] enlisting for {need.id} failed: {e}")
        try:
            macos.open_url(need.pane)
        except RuntimeError as e:
            raise HTTPException(502, str(e)) from e
    return row(need)
