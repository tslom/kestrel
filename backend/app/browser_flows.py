"""Learn once, replay: a browser chore Claude did in Chrome, kept as Playwright steps and replayed without a model.

A flow is JSON steps with role/label locators and checks before and after, filled from named params.
Replay runs in Kestrel's own Chrome profile; a step that fails stops the run and comes back with a
compact page snapshot, so Claude repairs that step alone. Design: DESIGN.md → `app/browser_flows.py`.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime
from typing import Any
from urllib.parse import quote, quote_plus

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import db
from .config import DATA_DIR

PROFILE_DIR = DATA_DIR / "browser-profile"
ACTIONS = ("goto", "click", "fill", "press", "select", "check", "wait")
LOCATOR_KEYS = ("role", "label", "placeholder", "text", "testid")
CHECK_KEYS = ("url", "title", "visible", "text")
STEP_TIMEOUT_MS = 10_000
SNAPSHOT_CHARS = 4_000
# Misses in a row before a flow stops being offered (NŪS walkthroughs retire the same way).
RETIRE_AFTER = 3
IDLE_CLOSE_S = 600
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")
PARAM_RE = re.compile(r"\{([a-z_][a-z0-9_]*)\}")


class FlowError(ValueError):
    """A flow that can't be saved or run as given; the message says what to fix."""


# ---------- shape

def _locator_ok(loc: Any, where: str) -> dict:
    if not isinstance(loc, dict) or not any(loc.get(k) for k in LOCATOR_KEYS):
        raise FlowError(f"{where}: needs a locator ({', '.join(LOCATOR_KEYS)})")
    if loc.get("role") and not loc.get("name"):
        raise FlowError(f"{where}: a role locator needs its accessible name")
    out = {k: str(loc[k]) for k in (*LOCATOR_KEYS, "name") if loc.get(k)}
    if "exact" in loc:
        out["exact"] = bool(loc["exact"])
    if isinstance(loc.get("nth"), int):
        out["nth"] = loc["nth"]
    return out


def _check_ok(check: Any, where: str) -> dict:
    if not isinstance(check, dict) or not any(check.get(k) for k in CHECK_KEYS):
        raise FlowError(f"{where}: a check needs one of {', '.join(CHECK_KEYS)}")
    out: dict[str, Any] = {k: str(check[k]) for k in ("url", "title", "text") if check.get(k)}
    if check.get("visible"):
        out["visible"] = _locator_ok(check["visible"], f"{where}.visible")
    return out


def normalize(steps: Any, params: list[str]) -> list[dict]:
    """Checked, trimmed steps; raises FlowError naming the first bad one."""
    if not isinstance(steps, list) or not steps:
        raise FlowError("steps must be a non-empty list")
    out = []
    for i, raw in enumerate(steps):
        where = f"step {i}"
        if not isinstance(raw, dict) or raw.get("do") not in ACTIONS:
            raise FlowError(f"{where}: `do` must be one of {', '.join(ACTIONS)}")
        step: dict[str, Any] = {"do": raw["do"]}
        if raw["do"] == "goto":
            url = str(raw.get("url") or "")
            if not url.startswith(("http://", "https://")):
                raise FlowError(f"{where}: goto needs an http(s) url")
            step["url"] = url
        elif raw["do"] == "press":
            step["key"] = str(raw.get("key") or "Enter")
            if raw.get("target"):
                step["target"] = _locator_ok(raw["target"], where)
        else:
            step["target"] = _locator_ok(raw.get("target"), where)
        if raw["do"] in ("fill", "select"):
            if raw.get("value") is None:
                raise FlowError(f"{where}: {raw['do']} needs a value")
            step["value"] = str(raw["value"])
        for key in ("before", "expect"):
            if raw.get(key):
                step[key] = _check_ok(raw[key], f"{where}.{key}")
        if raw.get("note"):
            step["note"] = str(raw["note"])[:120]
        if raw.get("confirm"):
            said = raw["confirm"] if isinstance(raw["confirm"], str) else step.get("note")
            step["confirm"] = said or "this step commits (sends, submits or buys)"
        out.append(step)
    used = set(PARAM_RE.findall(json.dumps(out)))
    if missing := used - set(params):
        raise FlowError(f"steps use undeclared param(s): {', '.join(sorted(missing))}")
    return out


def fill(text: str, values: dict[str, str], url: bool = False) -> str:
    """`{param}` replaced; in a URL, the query part is form-encoded and the path percent-encoded."""
    def one(m: re.Match) -> str:
        value = values[m.group(1)]
        if not url:
            return value
        return quote_plus(value) if "?" in text[:m.start()] else quote(value, safe="")
    return PARAM_RE.sub(one, text)


# ---------- Playwright code (what a flow reads as)

def _loc_code(loc: dict) -> str:
    exact = ", exact=True" if loc.get("exact", True) else ""
    if loc.get("role"):
        code = f'page.get_by_role({loc["role"]!r}, name={loc["name"]!r}{exact})'
    elif loc.get("label"):
        code = f'page.get_by_label({loc["label"]!r}{exact})'
    elif loc.get("placeholder"):
        code = f'page.get_by_placeholder({loc["placeholder"]!r}{exact})'
    elif loc.get("testid"):
        code = f'page.get_by_test_id({loc["testid"]!r})'
    else:
        code = f'page.get_by_text({loc["text"]!r}{exact})'
    return code + (f'.nth({loc["nth"]})' if "nth" in loc else "")


def _param_code(text: str) -> str:
    if PARAM_RE.fullmatch(text):
        return text[1:-1]
    return f"f{text!r}" if PARAM_RE.search(text) else repr(text)


def _checks_code(check: dict) -> list[str]:
    lines = []
    if check.get("url"):
        lines.append(f'expect(page).to_have_url(re.compile(re.escape({check["url"]!r})))')
    if check.get("title"):
        lines.append(f'expect(page).to_have_title(re.compile(re.escape({check["title"]!r})))')
    if check.get("visible"):
        lines.append(f'expect({_loc_code(check["visible"])}).to_be_visible()')
    if check.get("text"):
        lines.append(f'expect(page.get_by_text({check["text"]!r}).first).to_be_visible()')
    return lines


def to_code(name: str, params: list[str], steps: list[dict]) -> str:
    """The flow as Playwright for Python, for reading; the executor runs the same calls."""
    sig = ", ".join(["page", *params])
    body = []
    for i, s in enumerate(steps):
        body.append(f"# step {i}" + (f": {s['note']}" if s.get("note") else "")
                    + (f" (asks first: {s['confirm']})" if s.get("confirm") else ""))
        body += _checks_code(s.get("before") or {})
        if s["do"] == "goto":
            body.append(f"page.goto({_param_code(s['url'])})")
        elif s["do"] == "press":
            target = _loc_code(s["target"]) if s.get("target") else "page.keyboard"
            body.append(f"{target}.press({s['key']!r})")
        elif s["do"] in ("fill", "select"):
            call = "fill" if s["do"] == "fill" else "select_option"
            body.append(f"{_loc_code(s['target'])}.{call}({_param_code(s['value'])})")
        elif s["do"] == "check":
            body.append(f"{_loc_code(s['target'])}.check()")
        elif s["do"] == "wait":
            body.append(f"{_loc_code(s['target'])}.wait_for()")
        else:
            body.append(f"{_loc_code(s['target'])}.click()")
        body += _checks_code(s.get("expect") or {})
    return (f"def {name.replace('-', '_')}({sig}):\n"
            + "\n".join(f"    {line}" for line in body) + "\n")


# ---------- storage

def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _row(r: Any) -> dict:
    d = dict(r)
    d["params"] = json.loads(d["params"] or "[]")
    d["steps"] = json.loads(d["steps"] or "[]")
    return d


def save(name: str, description: str, params: list[str], steps: Any,
         learned_ms: int | None = None, learned_calls: int | None = None) -> dict:
    """Create or replace a flow; a replaced flow keeps its run counts and comes back from retirement."""
    if not NAME_RE.fullmatch(name or ""):
        raise FlowError("name: 2-48 chars, lowercase letters, digits and dashes")
    params = [p for p in (params or []) if isinstance(p, str)]
    if bad := [p for p in params if not re.fullmatch(r"[a-z_][a-z0-9_]*", p)]:
        raise FlowError(f"param names are snake_case: {', '.join(bad)}")
    clean = normalize(steps, params)
    now = _now()
    with db.connect() as con:
        con.execute(
            "INSERT INTO browser_flows (name, description, params, steps, learned_ms, learned_calls,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)"
            " ON CONFLICT(name) DO UPDATE SET description=excluded.description,"
            " params=excluded.params, steps=excluded.steps, updated_at=excluded.updated_at,"
            " learned_ms=COALESCE(excluded.learned_ms, learned_ms),"
            " learned_calls=COALESCE(excluded.learned_calls, learned_calls),"
            " misses=0, retired_at=NULL",
            (name, (description or "").strip()[:300], json.dumps(params), json.dumps(clean),
             learned_ms, learned_calls, now, now))
    return get(name)


def get(name: str) -> dict:
    with db.connect() as con:
        r = con.execute("SELECT * FROM browser_flows WHERE name=?", (name,)).fetchone()
    if r is None:
        raise FlowError(f"no flow named {name!r}; browser_flow list shows the saved ones")
    return _row(r)


def urls(name: str) -> list[str]:
    """Every page a flow goes to; an unknown name gives [] (the tool says why)."""
    try:
        return [s["url"] for s in get(name)["steps"] if s["do"] == "goto"]
    except FlowError:
        return []


def listing(include_retired: bool = False) -> list[dict]:
    with db.connect() as con:
        rows = con.execute("SELECT * FROM browser_flows"
                           + ("" if include_retired else " WHERE retired_at IS NULL")
                           + " ORDER BY last_run_at IS NULL, last_run_at DESC, name").fetchall()
    return [_row(r) for r in rows]


def repair(name: str, index: int, step: Any) -> dict:
    """Replace one step (or append when index == len); the rest stand."""
    flow = get(name)
    steps = flow["steps"]
    if not 0 <= index <= len(steps):
        raise FlowError(f"step index {index} is outside 0..{len(steps)}")
    fixed = normalize([step], flow["params"])[0]
    steps = steps[:index] + [fixed] + steps[index + 1:]
    with db.connect() as con:
        con.execute("UPDATE browser_flows SET steps=?, repairs=repairs+1, updated_at=?, misses=0,"
                    " retired_at=NULL WHERE name=?", (json.dumps(steps), _now(), name))
    return get(name)


def retire(name: str) -> None:
    get(name)
    with db.connect() as con:
        con.execute("UPDATE browser_flows SET retired_at=? WHERE name=?", (_now(), name))


def record_run(kind: str, name: str, ms: int, ok: bool, failed_step: int | None = None,
               error: str = "") -> None:
    """One timed run, flow or shortcut: the before/after numbers come from here."""
    with db.connect() as con:
        con.execute("INSERT INTO browser_runs (kind, name, at, ms, ok, failed_step, error)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (kind, name, _now(), ms, int(ok), failed_step, error[:300]))
        if kind != "flow":
            return
        if ok:
            con.execute("UPDATE browser_flows SET runs=runs+1, misses=0, last_run_at=? WHERE name=?",
                        (_now(), name))
        else:
            con.execute("UPDATE browser_flows SET runs=runs+1, fails=fails+1, misses=misses+1,"
                        " last_run_at=?, retired_at=CASE WHEN misses+1>=? THEN ? ELSE retired_at END"
                        " WHERE name=?", (_now(), RETIRE_AFTER, _now(), name))


def speed() -> dict:
    """Median ms per kind and name, with the learned (Claude in Chrome) time beside each flow."""
    with db.connect() as con:
        runs = con.execute("SELECT kind, name, ms FROM browser_runs WHERE ok=1").fetchall()
        flows = {r["name"]: r["learned_ms"] for r in
                 con.execute("SELECT name, learned_ms FROM browser_flows")}
    by: dict[tuple[str, str], list[int]] = {}
    for r in runs:
        by.setdefault((r["kind"], r["name"]), []).append(r["ms"])
    out: dict[str, Any] = {"flows": [], "shortcuts": []}
    for (kind, name), ms in sorted(by.items()):
        ms.sort()
        entry = {"name": name, "runs": len(ms), "median_ms": ms[len(ms) // 2]}
        if kind == "flow":
            out["flows"].append({**entry, "learned_ms": flows.get(name)})
        else:
            out["shortcuts"].append(entry)
    return out


# ---------- replay

class StepFailed(Exception):
    def __init__(self, index: int, why: str):
        super().__init__(why)
        self.index, self.why = index, why


def _locator(page: Any, loc: dict, values: dict[str, str]) -> Any:
    exact = loc.get("exact", True)
    if loc.get("role"):
        found = page.get_by_role(loc["role"], name=fill(loc["name"], values), exact=exact)
    elif loc.get("label"):
        found = page.get_by_label(fill(loc["label"], values), exact=exact)
    elif loc.get("placeholder"):
        found = page.get_by_placeholder(fill(loc["placeholder"], values), exact=exact)
    elif loc.get("testid"):
        found = page.get_by_test_id(loc["testid"])
    else:
        found = page.get_by_text(fill(loc["text"], values), exact=exact)
    return found.nth(loc["nth"]) if "nth" in loc else found


def _describe(loc: dict) -> str:
    for k in LOCATOR_KEYS:
        if loc.get(k):
            return f'{k}={loc[k]!r}' + (f' name={loc["name"]!r}' if k == "role" else "")
    return "?"


async def _one(page: Any, loc: dict, values: dict[str, str], timeout: int) -> Any:
    """The element `loc` names, waited for and required to be the only match."""
    target = _locator(page, loc, values)
    try:
        await target.first.wait_for(state="visible", timeout=timeout)
    except Exception:
        raise LookupError(f"nothing matches {_describe(loc)}") from None
    n = await target.count()
    if n > 1 and "nth" not in loc:
        raise LookupError(f"{n} elements match {_describe(loc)}; name it more exactly or add nth")
    return target


async def _check(page: Any, check: dict, values: dict[str, str], timeout: int) -> None:
    deadline = time.monotonic() + timeout / 1000
    while True:
        problems = []
        if check.get("url") and fill(check["url"], values) not in page.url:
            problems.append(f"url is {page.url}, expected it to contain {check['url']!r}")
        if check.get("title") and fill(check["title"], values) not in await page.title():
            problems.append(f"title doesn't contain {check['title']!r}")
        if not problems or time.monotonic() >= deadline:
            break
        await asyncio.sleep(0.2)
    if problems:
        raise LookupError("; ".join(problems))
    remaining = max(500, int((deadline - time.monotonic()) * 1000))
    if check.get("visible"):
        await _one(page, check["visible"], values, remaining)
    if check.get("text"):
        await _one(page, {"text": check["text"], "exact": False, "nth": 0}, values, remaining)


async def run_steps(page: Any, steps: list[dict], values: dict[str, str], start: int = 0,
                    confirmed: bool = False, timeout: int = STEP_TIMEOUT_MS) -> int | None:
    """Run steps[start:]; returns the index of a confirm step it stopped before, or None when done.
    Raises StepFailed with the step that broke."""
    for i in range(start, len(steps)):
        s = steps[i]
        if s.get("confirm") and not (confirmed and i == start):
            return i
        try:
            if s.get("before"):
                await _check(page, s["before"], values, timeout)
            if s["do"] == "goto":
                await page.goto(fill(s["url"], values, url=True), timeout=timeout * 3)
            elif s["do"] == "press":
                if s.get("target"):
                    await (await _one(page, s["target"], values, timeout)).press(s["key"])
                else:
                    await page.keyboard.press(s["key"])
            else:
                el = await _one(page, s["target"], values, timeout)
                if s["do"] == "fill":
                    await el.fill(fill(s["value"], values), timeout=timeout)
                elif s["do"] == "select":
                    await el.select_option(fill(s["value"], values), timeout=timeout)
                elif s["do"] == "check":
                    await el.check(timeout=timeout)
                elif s["do"] == "click":
                    await el.click(timeout=timeout)
            if s.get("expect"):
                await _check(page, s["expect"], values, timeout)
        except StepFailed:
            raise
        except Exception as e:
            raise StepFailed(i, str(e).splitlines()[0][:300] or type(e).__name__) from None
    return None


class Browser:
    """Kestrel's own Chrome (a persistent profile, so a site signed into once stays signed in).
    One page, kept open between calls so a repaired step resumes where the run stopped."""

    def __init__(self):
        self._pw = self._ctx = self._page = None
        self.lock = asyncio.Lock()
        self.carried: dict[str, int] = {}
        self._used = 0.0
        self._closer: asyncio.Task | None = None
        self.by_hand = False

    @property
    def is_open(self) -> bool:
        return self._ctx is not None and self._page is not None and not self._page.is_closed()

    def url(self) -> str | None:
        return self._page.url if self.is_open else None

    async def page(self) -> Any:
        if self._page is not None and not self._page.is_closed():
            self._used = time.monotonic()
            return self._page
        from playwright.async_api import async_playwright
        if self._pw is None:
            self._pw = await async_playwright().start()
        if self._ctx is None:
            PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            self._ctx = await self._pw.chromium.launch_persistent_context(
                str(PROFILE_DIR), channel="chrome", headless=False,
                no_viewport=True, args=["--no-first-run", "--no-default-browser-check"])
            self._ctx.on("close", lambda *_: self._forget())
        pages = [p for p in self._ctx.pages if not p.is_closed()]
        self._page = pages[0] if pages else await self._ctx.new_page()
        self._used = time.monotonic()
        if self._closer is None or self._closer.done():
            self._closer = asyncio.create_task(self._close_when_idle())
        return self._page

    def _forget(self) -> None:
        self._ctx = self._page = None
        self.by_hand = False

    async def _close_when_idle(self) -> None:
        while self._ctx is not None:
            await asyncio.sleep(30)
            if not self.by_hand and time.monotonic() - self._used > IDLE_CLOSE_S:
                await self.close()

    async def close(self) -> None:
        self.by_hand = False
        ctx, self._ctx, self._page = self._ctx, None, None
        if ctx is not None:
            try:
                await ctx.close()
            except Exception as e:  # already gone with its window
                print(f"[browser_flows] close: {e!r}")

    async def snapshot(self) -> str:
        """The page as an accessibility tree, trimmed: what a repair reads instead of a screenshot."""
        page = self._page
        if page is None:
            return ""
        try:
            tree = await page.locator("body").aria_snapshot(timeout=5000)
        except Exception as e:
            return f"(no snapshot: {e})"
        return tree if len(tree) <= SNAPSHOT_CHARS else tree[:SNAPSHOT_CHARS] + "\n… (trimmed)"


BROWSER = Browser()

router = APIRouter(prefix="/api/browser")
_OPENABLE = re.compile(r"^(https?://\S+|about:blank)$", re.I)


def _state(browser: Browser) -> dict:
    return {"open": browser.is_open, "url": browser.url(), "profile": str(PROFILE_DIR)}


@router.get("")
def browser_state() -> dict:
    return _state(BROWSER)


class OpenIn(BaseModel):
    url: str | None = None


def openable(url: str | None) -> str:
    url = (url or "").strip()
    if url and not _OPENABLE.match(url):
        url = "https://" + url if "." in url and " " not in url else ""
        if not url:
            raise HTTPException(400, "give a web address (https://…) or leave it blank")
    return url


async def open_by_hand(browser: Browser, url: str) -> dict:
    async with browser.lock:
        page = await browser.page()
        browser.by_hand = True
        if url:
            await page.goto(url)
        await page.bring_to_front()
    return _state(browser)


@router.post("/open")
async def browser_open(body: OpenIn) -> dict:
    return await open_by_hand(BROWSER, openable(body.url))


@router.post("/close")
async def browser_close() -> dict:
    async with BROWSER.lock:
        await BROWSER.close()
    return _state(BROWSER)


async def replay(name: str, values: dict[str, Any], start: int = 0, confirmed: bool = False,
                 browser: Browser = BROWSER) -> dict:
    """Run a saved flow. Returns {status: done|paused|failed, ms, step?, why?, snapshot?, url?}."""
    flow = get(name)
    values = {k: str(v) for k, v in (values or {}).items()}
    if missing := [p for p in flow["params"] if not values.get(p)]:
        raise FlowError(f"{name} needs: {', '.join(missing)}")
    if not 0 <= start < len(flow["steps"]):
        raise FlowError(f"from_step must be within 0..{len(flow['steps']) - 1}")
    began = time.monotonic()
    # A run resumed from a step adds the time its earlier part took (model time between them isn't counted).
    carried = browser.carried.pop(name, 0) if start else 0
    async with browser.lock:
        page = await browser.page()
        try:
            paused = await run_steps(page, flow["steps"], values, start, confirmed)
        except StepFailed as f:
            ms = int((time.monotonic() - began) * 1000)
            browser.carried[name] = carried + ms
            record_run("flow", name, ms, False, f.index, f.why)
            return {"status": "failed", "ms": ms, "step": f.index, "why": f.why,
                    "url": page.url, "snapshot": await browser.snapshot()}
    ms = int((time.monotonic() - began) * 1000) + carried
    if paused is not None:
        browser.carried[name] = ms
        return {"status": "paused", "ms": ms, "step": paused,
                "why": flow["steps"][paused]["confirm"], "url": page.url}
    record_run("flow", name, ms, True)
    return {"status": "done", "ms": ms, "url": page.url}
