"""PreToolUse hook on Bash: refuse a command that can't work here, and say what does.

Exit 2 blocks the call and hands stderr back to the model. Each rule is a
failure class mined from 30 days of transcripts, and
backend/tests/test_bash_check.py replays the real commands:

- `timeout` / `gtimeout`: macOS has neither (no coreutils). 46 calls in 37
  sessions used one, and every one failed with "command not found". In 23 a
  pipe or a later command returned 0, so the call didn't even show as
  failed, and a bounded pytest run looked as if it had run. The rule checks
  PATH, so it goes quiet if coreutils is ever installed.
- A sqlite3 dot-command inside a SQL argument: sqlite3 reads each argument as
  SQL or as one dot-command, never both, so "PRAGMA busy_timeout=5000;
  .schema list_items" (CLAUDE.md's PRAGMA rule, applied to a dot-command) is a
  syntax error. 15 calls in 13 sessions, 12 of them masked the same way.

- A project source file written by sed -i, perl -i, tee, a redirect or a python heredoc skips lint_on_edit.

Parsing is best effort (shlex, no expansion; heredoc bodies are skipped). A
command it can't parse passes: this guards, it never gets in the way.
"""

from __future__ import annotations   # hooks run on PATH's python3, maybe macOS's 3.9

import json
import os
import re
import shlex
import shutil
import sys

SEPARATOR = re.compile(r"[;&|()\n]+")            # a token made only of these ends a command
REDIRECT = re.compile(r"&?[<>][<>&]*")           # <, >, >>, <<, <<<, >&, &> (an fd digit stays a word)
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
HEREDOC = re.compile(r"(?<!<)<<-?(?!<)[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
# Words that leave the next word in command position.
PREFIXES = {"if", "then", "else", "elif", "do", "while", "until", "!", "{", "time",
            "exec", "command", "nohup", "nice", "caffeinate", "sudo", "xargs"}
ENV_WITH_ARG = {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"}
SQLITE_WITH_ARG = {"-cmd", "-init", "-separator", "-newline", "-nullvalue", "-vfs",
                   "-mmap", "-maxsize", "-escape"}
DOT_AFTER_SQL = re.compile(r"[;\n]\s*\.[A-Za-z]")
FIX_DB = "sqlite3 -cmd '.timeout 5000' backend/data/app.db '.schema list_items' 'SELECT …'"

TIMEOUT_MSG = (
    "Blocked: macOS has no `{word}` (coreutils isn't installed), so this would fail "
    "with \"command not found\", and after a `;` the failure is easy to miss. "
    "A scratch node script should end with process.exit(0) instead (CLAUDE.md, "
    "Tool use). To bound any command: perl -e 'alarm shift; exec @ARGV' 30 node x.mjs "
    "(it is killed by SIGALRM, exit 142).")
DOT_MSG = (
    "Blocked: sqlite3 reads each argument as SQL or as one dot-command, never both, "
    "so {arg!r} is a syntax error. Set the busy timeout with -cmd and give each "
    f"dot-command its own argument: {FIX_DB}")


def strip_heredocs(command: str) -> str:
    """The command without heredoc bodies: what's in one is data (a script
    being written, SQL on stdin), not commands this shell runs."""
    out, pos = [], 0
    for m in HEREDOC.finditer(command):
        if m.start() < pos:
            continue
        body = command.find("\n", m.end())
        if body < 0:
            break
        end = re.compile(rf"^\t*{m.group(2)}[ \t]*$", re.M).search(command, body + 1)
        out.append(command[pos:body + 1])
        pos = end.end() if end else len(command)
    out.append(command[pos:])
    return "".join(out)


def tokens(command: str) -> list[str] | None:
    lex = shlex.shlex(strip_heredocs(command), posix=True, punctuation_chars=";&|()<>\n")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        return list(lex)
    except ValueError:
        return None


def commands(toks: list[str]):
    """(word, args) for each simple command: leading assignments, prefix
    words and `env` options skipped, redirections and their targets dropped."""
    i, n = 0, len(toks)
    while i < n:
        while i < n and SEPARATOR.fullmatch(toks[i]):
            i += 1
        while i < n and (ASSIGNMENT.match(toks[i]) or toks[i] in PREFIXES):
            i += 1
        if i < n and toks[i] == "env":
            i += 1
            while i < n and (toks[i].startswith("-") or ASSIGNMENT.match(toks[i])):
                i += 2 if toks[i] in ENV_WITH_ARG else 1
        if i >= n:
            return
        word, args = toks[i], []
        i += 1
        while i < n and not SEPARATOR.fullmatch(toks[i]):
            if REDIRECT.fullmatch(toks[i]):
                i += 2
                continue
            args.append(toks[i])
            i += 1
        yield word, args


def check_sqlite(args: list[str]) -> str | None:
    """A SQL argument (or -cmd value) that goes on into a dot-command."""
    sql, i, seen_db = [], 0, False
    while i < len(args):
        a = args[i]
        if a in SQLITE_WITH_ARG:
            sql.append(args[i + 1] if i + 1 < len(args) else "")
            i += 2
            continue
        if not a.startswith("-"):
            if seen_db:
                sql.append(a)
            seen_db = True
        i += 1
    for arg in sql:
        if not arg.lstrip().startswith(".") and DOT_AFTER_SQL.search(arg):
            return DOT_MSG.format(arg=arg[:80])
    return None


PATCH_MSG = (
    "Blocked: {what} writes {target} through Bash, so lint_on_edit (ruff, ESLint, the colour and "
    "comment checks) never sees it, and a Bash patch costs about twice the context. Use the "
    "Edit or Write tool for project files (to plant a mistake for a check's proof, Edit it in "
    "and back out). Writing under /tmp is fine, and so is `git show REV:f > f`.")
SOURCE = re.compile(r"\.(?:py|jsx?|mjs|css|md|json|toml|sh|html|txt|ya?ml)$")
SELF_WRITTEN = ("comments_baseline.json", "lint-baseline.json")
PY_WRITES = re.compile(r"\.write\(|write_text\(|open\([^)]*['\"][wa]\+?['\"]")
PY_PATH = re.compile(r"['\"]([^'\"\s]+" + SOURCE.pattern[:-1] + r")['\"]")


def _project_file(target: str, cwd: str, root: str) -> bool:
    if any(c in target for c in "$`*?"):
        return False
    full = os.path.normpath(os.path.join(cwd, os.path.expanduser(target)))
    inside = full == root or full.startswith(root.rstrip("/") + "/")
    return (inside and bool(SOURCE.search(full)) and not full.endswith(SELF_WRITTEN)
            and "/node_modules/" not in full)


def _segment_word(toks: list[str], i: int) -> str:
    while i > 0 and not SEPARATOR.fullmatch(toks[i - 1]):
        i -= 1
    return toks[i] if i < len(toks) else ""


def check_patch(command: str, toks: list[str], cwd: str, root: str) -> str | None:
    cds = [toks[i + 1] if i + 1 < len(toks) and not SEPARATOR.fullmatch(toks[i + 1]) else "~"
           for i, t in enumerate(toks) if t == "cd"]
    if len(cds) > 1 or any("$" in c or "`" in c for c in cds):
        return None   # where it writes can't be told without running it
    cwd = os.path.join(cwd, os.path.expanduser(cds[0])) if cds else cwd
    for i, t in enumerate(toks[:-1]):
        if (REDIRECT.fullmatch(t) and ">" in t and "&" not in t and _segment_word(toks, i) != "git"
                and _project_file(toks[i + 1], cwd, root)):
            return PATCH_MSG.format(what="a redirect", target=toks[i + 1])
    for word, args in commands(toks):
        base = word.rsplit("/", 1)[-1]
        inplace = (base in ("sed", "gsed") and any(a.startswith(("-i", "--in-place")) for a in args)
                   or base == "perl" and any(re.fullmatch(r"-[a-zA-Z]*i\S*", a) for a in args))
        if inplace or base == "tee":
            hit = next((a for a in args if not a.startswith("-") and _project_file(a, cwd, root)), None)
            if hit:
                return PATCH_MSG.format(what=f"`{base}`", target=hit)
        stdin_script = not args or args[0] == "-"
        if (re.fullmatch(r"python[0-9.]*", base) and stdin_script and "<<" in command
                and PY_WRITES.search(command)):
            hit = next((p for p in PY_PATH.findall(command) if _project_file(p, cwd, root)), None)
            if hit:
                return PATCH_MSG.format(what="a python heredoc", target=hit)
    return None


def check(command: str, cwd: str | None = None, root: str | None = None) -> str | None:
    toks = tokens(command)
    if toks is None:
        return None
    cwd = cwd or os.getcwd()
    root = os.path.normpath(root or os.environ.get("CLAUDE_PROJECT_DIR") or cwd)
    patch = check_patch(command, toks, cwd, root)
    if patch:
        return patch
    for word, args in commands(toks):
        base = word.rsplit("/", 1)[-1]
        if base in ("timeout", "gtimeout") and shutil.which(base) is None:
            return TIMEOUT_MSG.format(word=base)
        if base == "sqlite3":
            msg = check_sqlite(args)
            if msg:
                return msg
    return None


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if event.get("tool_name") != "Bash":
        return 0
    msg = check((event.get("tool_input") or {}).get("command") or "", event.get("cwd"))
    if msg:
        print(msg, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
