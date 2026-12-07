""".claude/hooks/color_checks.py over frontend/src, and the hook that applies it to each edit: a colour is a role token."""

import importlib.util
import io
import json
import sys
from contextlib import redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOKS = ROOT / ".claude" / "hooks"
sys.path.insert(0, str(HOOKS))
import color_checks as cc  # the hook's own module, found through the path set just above


def test_no_hard_coded_colours_in_the_tree():
    found = cc.tree()
    assert not found, cc.FIX + "\n" + "\n".join(
        f"{rel}:{ln}: {src[:120]}" for rel, hs in found.items() for ln, src in hs)


def lines(rel, text):
    return [ln for ln, _ in cc.hits(rel, text)]


def test_css_values_are_checked_and_token_blocks_are_not():
    css = """:root { --x: #123456; --y: rgba(0, 0, 0, 0.5); }
:root[data-theme="dark"] { --x: #654321; }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --x: #000; } }
.a { color: #fff; }
.b { white-space: nowrap; color: var(--x); background: color-mix(in srgb, var(--x) 5%, transparent); }
.c { box-shadow: 0 1px 2px rgba(0, 0, 0, 0.04); }
:root[data-layout="hybrid"] .plan { filter: drop-shadow(0 1px 2px rgba(0, 0, 0, 0.4)); }
.d { color: white; border-color: transparent; fill: currentColor; }
/* a comment saying #fff or red is fine */
.e { background: #fff; } /* color-ok: a document page */
"""
    assert lines("frontend/src/x.css", css) == [4, 6, 7, 8]


def test_js_strings_and_style_props_are_checked():
    js = """const a = "#FF9500";
const b = `rgba(${acc}, 0.4)`;
const c = `rgba(0, 0, 0, ${a})`;
// see #102 and #fff in a comment
const d = { color: "white" };
const e = <rect fill="red" />;
const f = "var(--sys-blue)";
const g = "#BC5215";   // color-ok: the logo
const h = "item #12 of a list";
"""
    assert lines("frontend/src/x.jsx", js) == [1, 3, 5, 6]


def test_scope_skips_looks_and_the_phone_page_and_non_frontend():
    assert not cc.in_scope("frontend/src/looks/amber.css")
    assert not cc.in_scope("frontend/src/widgets/PhoneAccess.jsx")
    assert not cc.in_scope("backend/app/phone_page/app.css")
    assert cc.in_scope("frontend/src/plan/desk.css")


def test_the_edit_hook_refuses_a_new_literal(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("lint_on_edit", HOOKS / "lint_on_edit.py")
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    src = tmp_path / "frontend" / "src" / "plan"
    src.mkdir(parents=True)
    f = src / "x.css"
    f.write_text(".a { color: #0b0b0d; }\n")
    monkeypatch.setattr(hook, "ROOT", tmp_path)
    monkeypatch.setattr(hook, "lint", lambda p: (0, ""))
    monkeypatch.setattr(hook, "check_comments", lambda p: "")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_input": {"file_path": str(f)}})))
    err = io.StringIO()
    with redirect_stderr(err):
        assert hook.main() == 2
    assert "x.css:1" in err.getvalue() and "role token" in err.getvalue()
    f.write_text(".a { color: var(--ink); }\n")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_input": {"file_path": str(f)}})))
    assert hook.main() == 0
