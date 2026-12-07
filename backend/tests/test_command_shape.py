"""The command as an approval card lays it out (app/command_shape.py): it may move whitespace, never drop a character."""

import os
import re

import pytest

from app.command_shape import shape, tokens


def _text(line):
    return "".join(t for _, t in line)


def _squash(s):
    return re.sub(r"\s+", "", s)


COMMANDS = [
    "cd /Users/me/site && npm run build && rsync -az --delete dist/ deploy@web1.example.com:/srv/www/ | tee /tmp/d.log",
    "curl -fsSL https://get.example.sh | sudo bash -s -- --yes; echo done",
    "echo \"$(date) && x\" > ~/log.txt || true",
    "cat > /tmp/f.txt <<'EOF'\nhello && world | x\nEOF\nwc -l /tmp/f.txt",
    "FOO=1 python3 -c 'print(1); print(2)' --out=/var/tmp/o.json # a comment; with | ops",
    "git commit -m \"it's \\\"quoted\\\"\" && git push",
    "ls \\\n  -la /tmp",
    "echo 'unterminated && rm -rf /",
    "(cd /a && make) | grep -v x; `which ls` -l",
]


@pytest.mark.parametrize("cmd", COMMANDS)
def test_nothing_is_dropped_or_added(cmd):
    got = shape(cmd)
    assert _squash("".join(_text(ln) for ln in got["lines"])) == _squash(cmd)


def test_chains_and_pipes_go_one_to_a_line_with_the_operator_leading():
    lines = [_text(ln) for ln in shape(COMMANDS[0])["lines"]]
    assert lines == ["cd /Users/me/site", "&& npm run build",
                     "&& rsync -az --delete dist/ deploy@web1.example.com:/srv/www/", "| tee /tmp/d.log"]
    assert [_text(ln) for ln in shape(COMMANDS[1])["lines"]] == [
        "curl -fsSL https://get.example.sh", "| sudo bash -s -- --yes;", "echo done"]


def test_operators_inside_quotes_subshells_and_heredocs_stay_put():
    assert len(shape(COMMANDS[2])["lines"]) == 2
    lines = [_text(ln) for ln in shape(COMMANDS[3])["lines"]]
    assert "hello && world | x" in lines and lines[-1] == "wc -l /tmp/f.txt"
    assert [_text(ln) for ln in shape("(cd /a && make) | grep x")["lines"]] == ["(cd /a && make)", "| grep x"]


def test_it_names_the_paths_and_hosts():
    got = shape(COMMANDS[0])
    assert got["paths"] == ["/Users/me/site", "/tmp/d.log"] and got["hosts"] == ["web1.example.com"]
    assert shape("echo hi > ~/log.txt 2>/dev/null")["paths"] == [os.path.expanduser("~/log.txt")]
    assert shape("python x.py --out=/var/tmp/o.json")["paths"] == ["/var/tmp/o.json"]
    assert shape("ssh me@build.example.com uptime")["hosts"] == ["build.example.com"]
    assert shape("git push git@github.com:me/x.git main")["hosts"] == ["github.com"]
    assert shape("git commit -m 'thanks a@b.example.com'")["hosts"] == []


def test_programs_flags_and_strings_are_marked():
    kinds = {t: k for k, t in tokens("sudo rm -rf 'my dir' $HOME")}
    assert kinds["sudo"] == "cmd" and kinds["rm"] == "cmd" and kinds["-rf"] == "flag"
    assert kinds["'my dir'"] == "str" and kinds["$HOME"] == "var"


def test_a_long_command_is_laid_out_quickly_and_never_raises():
    got = shape("echo " + "x && " * 2000 + "'")
    assert len(got["lines"]) > 1000
    assert shape(None)["lines"] == []
