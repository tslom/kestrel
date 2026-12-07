"""A shell command laid out for reading on an approval card: one line per `&&`, `||`, `;` or `|`,
tokens coloured, and the absolute paths and hosts it names pulled out.

A tokenizer, not a parser (the same rules as frontend/src/lib/shell.jsx): it only has to know where
words start and stop, so an odd quote degrades to plain text. Design: DESIGN.md → Approval cards.
"""
from __future__ import annotations

import os
import re

OPS = ("&&", "||", ";;", ">>", "<<-", "<<", "2>&1", "2>", "&>", "|&", "|", ";", "&", ">", "<", "(", ")", "$(", "`")
STARTS = {"&&", "||", "|", "|&", ";", "&", "(", "$(", "`"}
BREAKS = {"&&", "||", "|", "|&", ";"}
PREFIX = {"sudo", "env", "exec", "time", "nohup", "command", "builtin", "xargs",
          "do", "then", "else", "if", "while", "until", "!"}
REMOTE = {"ssh", "scp", "rsync", "sftp", "mosh"}
QUIET_PATHS = {"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/stdin"}
MAX_LISTED = 12

_WORD_END = re.compile(r"[\s|;&<>()`]")
_BARE_END = re.compile(r"[\s|;&<>()`'\"$]")
_VAR = re.compile(r"\$(\{[^}]*\}?|[A-Za-z_][A-Za-z0-9_]*|[0-9@#?$!*-])")
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_URL = re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://(?:[^\s/@'\"]*@)?([A-Za-z0-9.-]+\.[A-Za-z]{2,}|localhost|\d+\.\d+\.\d+\.\d+|\[[0-9a-fA-F:]+\])")
_SCP = re.compile(r"^(?:[\w.-]+@)?([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+):")
_AT_HOST = re.compile(r"^[\w.-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)$")


def tokens(src: str) -> list[tuple[str, str]]:
    """[(kind, text)]: kind is cmd, flag, str, var, op, com, nl or "" (plain)."""
    out: list[tuple[str, str]] = []

    def push(kind: str, text: str) -> None:
        if out and kind == "" and out[-1][0] == "":
            out[-1] = ("", out[-1][1] + text)
        else:
            out.append((kind, text))

    i, cmd_next, heredoc, want_delim = 0, True, None, False
    while i < len(src):
        c = src[i]
        if c == "\n" and heredoc:
            m = re.compile(r"\n[\t ]*" + re.escape(heredoc) + r"(?=\n|$)").search(src, i)
            stop = m.start() if m else len(src)
            push("nl", "\n")
            if stop > i + 1:
                push("str", src[i + 1:stop])
            if m:
                if stop > i:
                    push("nl", "\n")
                push("op", m.group(0)[1:])
            i, heredoc, cmd_next = (m.end() if m else len(src)), None, True
            continue
        if c == "\n":
            push("nl", c)
            i, cmd_next = i + 1, True
            continue
        if c in " \t":
            push("", c)
            i += 1
            continue
        if c == "\\" and src[i + 1:i + 2] == "\n":
            push("", "\\")
            push("nl", "\n")
            i += 2
            continue
        if c == "#" and (i == 0 or src[i - 1].isspace()):
            end = src.find("\n", i)
            stop = len(src) if end < 0 else end
            push("com", src[i:stop])
            i = stop
            continue
        op = next((o for o in OPS if src.startswith(o, i)), None)
        if op:
            push("op", op)
            i += len(op)
            if op in STARTS:
                cmd_next = True
            want_delim = want_delim or op.startswith("<<")
            continue
        j, word = i, []
        while j < len(src) and not _WORD_END.match(src[j]):
            ch = src[j]
            if ch in "'\"":
                k = j + 1
                while k < len(src) and src[k] != ch:
                    k += 2 if (ch == '"' and src[k] == "\\") else 1
                word.append(("str", src[j:min(k + 1, len(src))]))
                j = k + 1
            elif ch == "$" and src[j + 1:j + 2] != "(":
                m = _VAR.match(src, j)
                word.append(("var", m.group(0)) if m else ("", "$"))
                j += len(m.group(0)) if m else 1
            elif ch == "$":
                break
            else:
                k = j
                while k < len(src) and not _BARE_END.match(src[k]):
                    k += 1
                word.append(("", src[j:k]))
                j = k
        if j == i:
            push("", c)
            i += 1
            continue
        i = j
        text = "".join(w[1] for w in word)
        plain = len(word) == 1 and word[0][0] == ""
        if want_delim:
            want_delim, heredoc = False, re.sub(r"['\"]", "", text)
            push("op", text)
        elif cmd_next and plain and _ASSIGN.match(text):
            push("var", text)
        elif cmd_next and plain:
            push("cmd", text)
            cmd_next = text in PREFIX
        elif plain and re.match(r"^--?[A-Za-z0-9]", text):
            eq = text.find("=")
            if eq > 0:
                push("flag", text[:eq])
                push("", text[eq:])
            else:
                push("flag", text)
        else:
            for kind, part in word:
                push(kind, part)
            cmd_next = False
    return out


def _lines(toks: list[tuple[str, str]]) -> list[list[list[str]]]:
    """Break at a top-level `&&`/`||`/`|`/`;` and at newlines; the operator leads its line (`;` ends one)."""
    lines: list[list[list[str]]] = [[]]
    depth = 0

    def new_line() -> None:
        while lines[-1] and lines[-1][-1][0] == "" and not lines[-1][-1][1].rstrip():
            lines[-1].pop()
        if lines[-1] and lines[-1][-1][0] == "":
            lines[-1][-1] = ["", lines[-1][-1][1].rstrip()]
        if lines[-1]:
            lines.append([])

    for kind, text in toks:
        if kind == "op" and text in ("(", "$("):
            depth += 1
        elif kind == "op" and text == ")":
            depth = max(0, depth - 1)
        if depth == 0 and kind == "nl":
            new_line()
            continue
        if depth == 0 and kind == "op" and text in BREAKS:
            if text == ";":
                lines[-1].append([kind, text])
                new_line()
            else:
                new_line()
                lines[-1].append([kind, text])
                lines[-1].append(["", " "])
            continue
        if kind == "nl":
            kind = ""
        if kind == "" and (not lines[-1] or lines[-1][-1] == ["", " "]):
            text = text.lstrip()
            if not text:
                continue
        lines[-1].append([kind, text])
    return [ln for ln in lines if ln]


def _unquote(text: str) -> str:
    return re.sub(r"""^['"]|['"]$""", "", text)


def _touches(toks: list[tuple[str, str]]) -> tuple[list[str], list[str]]:
    paths: list[str] = []
    hosts: list[str] = []
    home = os.path.expanduser("~")
    cmd = ""

    def add(seen: list[str], item: str) -> None:
        if item and item not in seen and len(seen) < MAX_LISTED:
            seen.append(item)

    words, cur = [], ""
    for kind, text in toks:
        if kind == "cmd":
            cmd = text
        if kind in ("op", "nl", "com"):
            words.append((cmd, cur))
            cur = ""
            continue
        parts = re.split(r"(\s+)", text) if kind == "" else [text]
        for part in parts:
            if part and part.isspace():
                words.append((cmd, cur))
                cur = ""
            else:
                cur += part
    words.append((cmd, cur))
    words = [(p, w) for p, w in words if w]
    for prog, word in words:
        for m in _URL.finditer(word):
            add(hosts, m.group(1).lower())
        for piece in [word, *word.split("=", 1)[1:]]:
            bare = _unquote(piece.strip())
            if m := _SCP.match(bare):
                if "://" not in bare:
                    add(hosts, m.group(1).lower())
                    continue
            if prog in REMOTE and (m := _AT_HOST.match(bare)):
                add(hosts, m.group(1).lower())
            if bare.startswith(("/", "~/")) or bare == "~":
                full = home + bare[1:] if bare.startswith("~") else bare
                if full not in QUIET_PATHS and "://" not in bare:
                    add(paths, full)
    return paths, hosts


def shape(command: str) -> dict:
    """{lines: [[[kind, text], …], …], paths: [...], hosts: [...]} for a card; never raises."""
    try:
        toks = tokens(command or "")
        paths, hosts = _touches(toks)
        return {"lines": _lines(toks), "paths": paths, "hosts": hosts}
    except Exception:   # a card must never fail on a command it can't lay out
        return {"lines": [[["", command or ""]]], "paths": [], "hosts": []}
