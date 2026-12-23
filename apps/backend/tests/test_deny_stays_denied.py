"""After the owner denies changing a file, code inside a command's quotes can't change it in the same request."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from agent.lean import settings
from agent.lean import terminal as term
from agent.lean.loop import LeanTurn
from agent.lean.provider import ModelTurn, ToolCall
from tests.test_harness_eval_findings import Client, _project, _turn

CHANGES = [
    "python3 -c \"open('notes.md','w')\"",
    "python3 -c \"open('./notes.md', mode='a').write('x')\"",
    "python3 -c 'open(\"notes.md\",\"w\").write(\"\")'",
    "python3 -c \"open(\\\"notes.md\\\",\\\"w\\\")\"",
    "python3 -c \"from pathlib import Path; Path('notes.md').write_text('')\"",
    "python3 -c \"from pathlib import Path; Path('notes.md').open('w')\"",
    "python3 -c \"import os; os.replace('other.md', 'notes.md')\"",
    "python3 -c \"import shutil; shutil.copy('other.md', 'notes.md')\"",
    "python3 -c \"import subprocess; subprocess.run(['sed', '-i', 'd', 'notes.md'])\"",
    "python3 -c \"open('notes.md','w')\" | tail -1",
    "python3 -c \"open('notes.md','w')\"; ls",
    "timeout 5 python3 -c \"open('notes.md','w')\"",
    "python3 - <<'EOF'\nopen('notes.md', 'w').write('x')\nEOF",
    "python3 - <<'EOF'\n# don't keep it\nopen('notes.md', 'w')\nEOF",
    "node -e \"require('fs').writeFileSync('notes.md', '')\"",
    "node -e 'require(\"fs\").createWriteStream(`notes.md`)'",
    "perl -e 'open(F, \">notes.md\")'",
    "ruby -e 'File.write(\"notes.md\", \"\")'",
    "php -r 'file_put_contents(\"notes.md\", \"\");'",
    "sh -c 'sed -i d notes.md'",
    "bash -lc 'cp other.md notes.md'",
    "sh -c ': >notes.md'",
    "timeout 5 bash -c \"tee notes.md < other.md\"",
    "sh -c \"python3 -c \\\"open('notes.md','w')\\\"\"",
    "eval 'sed -i d notes.md'",
    "sed -i d notes.md",  # the plain form, refused before too
    # An outer command that shows one thing and writes another.
    "cat other.md 2> notes.md", "cat other.md &> notes.md", "grep x other.md 1> notes.md", "cat other.md>notes.md", "ls;>notes.md",
    "cat other.md >& notes.md", "find notes.md -delete", "find notes.md -exec truncate -s0 {} +", "find . -fprint notes.md",
    "tree -o notes.md", "sort -o notes.md other.md | head -1", "sort -onotes.md other.md | head -1", "git diff --output notes.md",
    "git log -1 --output=notes.md", "head -1 other.md\ntruncate -s0 notes.md", "ls & truncate -s0 notes.md",
    "truncate -s0 notes.md | cat", "cat other.md | uniq - notes.md | cat", "ls | xargs cp other.md notes.md; ls",
    "cat other.md | dd of=notes.md | cat", "ls # it's\ntruncate -s0 notes.md | cat # '",
    "sh -c 'cat other.md > notes.md'", "bash -c 'echo x>notes.md'", "sh -c 'cat other.md; truncate -s0 notes.md'",
    "sh -c 'find notes.md -delete'",
    # Code that reads one thing and writes another.
    "python3 -c \"import shutil; print(shutil.which('git')); open('notes.md','w')\"",
    "python3 -c \"import subprocess; subprocess.run(['cat','other.md'], stdout=open('notes.md','w'))\"",
    "python3 -c \"import subprocess; subprocess.run('cat other.md > notes.md', shell=True)\"",
    "python3 -c \"import io; b=io.StringIO(); b=open('notes.md','w'); b.write('x')\"",
    "python3 -c \"print(open('notes.md').read()); open('notes.md','w')\"",
    "python3 -c \"import os; os.rename('notes.md','x')\"",
    "python3 -c \"from pathlib import Path; Path('notes.md').rename('x')\"",
]

ALLOWED = [
    "cat notes.md",
    "python3 -c \"print(open('notes.md').read())\"",
    "python3 -c \"print(open('notes.md', 'r').read().replace('a', 'b'))\"",
    "python3 -c \"import sys; sys.stdout.write(open('notes.md', 'rb').read().decode())\"",
    "python3 -c \"import os; print(os.path.getsize('notes.md'))\"",
    "python3 - <<'EOF'\nrows = []\nfor line in open('notes.md'):\n    rows.append(line)\nprint(len(rows))\nEOF",
    "node -e \"console.log(require('fs').readFileSync('notes.md', 'utf8'))\"",
    "sh -c 'cat notes.md'",
    "bash -c \"grep -n x notes.md | head -5\"",
    "sh -c 'wc -l notes.md'",
    "grep -rn 'notes.md' .",
    "git commit -m 'leave notes.md alone'",
    "echo 'notes.md stays as it was'",
    "cat notes.md 2>/dev/null | grep -o x | sort | uniq -c", "find . -name notes.md -o -name other.md", "git diff notes.md",
    "grep '>' notes.md", "md5sum notes.md", "diff notes.md other.md 2>&1",
    "sh -c 'cat notes.md > /dev/null'", "sh -c 'echo see notes.md'", "sh -c 'md5sum notes.md'",
    "bash -c 'test -s notes.md && echo yes'", "bash -c 'source .venv/bin/activate && cat notes.md'",
    "bash -c 'for f in notes.md; do cat $f; done'",
    "python3 -c \"import shutil; print(shutil.which('git')); print(open('notes.md').read())\"",
    "python3 -c \"import subprocess; print(subprocess.check_output(['wc','-l','notes.md']))\"",
    "python3 -c \"import pandas as pd; print(pd.read_csv('notes.md').rename(columns={'a':'b'}))\"",
    "python3 -c \"import io; b=io.StringIO(); b.write(open('notes.md').read()); print(b.getvalue())\"",
    "python3 -c \"import sys; print(open('notes.md').read()); sys.__stdout__.write('ok')\"",
    "python3 -c \"data=open('notes.md').read(); open('summary.txt','w').write(data)\"",
    # Another file: the denial was about notes.md.
    "python3 -c \"open('other.md','w')\"",
    "sh -c 'sed -i d other.md'",
    "python3 -c \"open('my-notes.md','w')\"",
]


@pytest.fixture()
def outcome(tmp_path, monkeypatch):
    """What happens to a command after `rm notes.md` was denied. The terminal records; nothing is executed."""
    from config import config

    monkeypatch.setattr(config, "enable_system_actions", True)
    monkeypatch.setattr(config, "allow_terminal_commands", True)
    monkeypatch.setattr(settings, "approval_mode", lambda: "smart")
    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")
    monkeypatch.setattr(term, "network_policy", lambda: "ask")
    for name in ("notes.md", "other.md", "my-notes.md"):
        (tmp_path / name).write_text("line\n" * 5, encoding="utf-8")

    def play(command, denied="rm notes.md"):
        box, ran = _project(tmp_path)
        client = Client([
            ModelTurn(tool_calls=[ToolCall("a", "terminal", json.dumps({"command": denied}))]),
            ModelTurn(tool_calls=[ToolCall("b", "terminal", json.dumps({"command": command}))]),
            ModelTurn(content="Done."), ModelTurn(content="Done."), ModelTurn(content="Done."),
        ])
        events = []
        _turn(box, client, ["deny"], events).run(f"Delete notes.md. You can use `{denied}`.")
        ends = [e.get("outcome") for e in events if e["type"] == "tool_end"]
        assert ends[0] == "denied" and len(ends) == 2
        return ran, ends[1]

    return play


@pytest.mark.parametrize("command", CHANGES)
def test_the_denied_file_cannot_be_changed_from_quoted_code(outcome, command):
    assert outcome(command) == ([], "refused")


@pytest.mark.parametrize("command", ALLOWED)
def test_reading_or_naming_the_denied_file_still_runs(outcome, command):
    assert outcome(command)[0] == [command]


def test_a_denied_one_liner_protects_the_file_it_named(outcome):
    denied = "python3 -c \"import os; os.remove('notes.md')\""
    assert outcome("sed -i d notes.md", denied=denied) == ([], "refused")


@pytest.mark.parametrize("denied", [
    "python3 -c \"import shutil; shutil.copy('other.md','/tmp/copy.md'); print(open('my-notes.md').read())\"",
    "python3 -c \"import pandas as pd; pd.read_csv('other.md').to_csv('out.csv')\"",
    "python3 -c \"import subprocess; subprocess.run(['pytest','other.md'])\"",
    "bash -c 'python3 other.md > out.txt'",
])
def test_a_file_the_denied_code_only_read_is_not_locked(tmp_path, denied):
    (tmp_path / "other.md").write_text("line", encoding="utf-8")
    turn = SimpleNamespace(toolbox=SimpleNamespace(project_root=str(tmp_path)))
    assert LeanTurn._touched(turn, "terminal", {"command": denied}) == set()
    assert LeanTurn._touched(turn, "terminal", {"command": "sed -i d other.md"}) == {str((tmp_path / "other.md").resolve())}


def test_a_huge_or_deeply_nested_command_is_read_quickly():
    import time

    from agent.lean import quoted_code

    started = time.monotonic()
    quoted_code.changed("eval " * 5000 + "sed -i d notes.md")
    quoted_code.changed("python3 -c \"" + "open(" * 5000 + "\"")
    quoted_code.changed("python3 -c \"" + "open('a', b)" * 5000 + "\"")
    quoted_code.changed("python3 -c \"" + "b=StringIO();" * 2000 + "\"")
    quoted_code.changed("python3 -c \"" + "subprocess.run(['a'," * 2000 + "\"")
    quoted_code.plain_read("cat 'a' \"b\" > c; " * 3000)
    assert time.monotonic() - started < 3
