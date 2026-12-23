"""Naming a delete is not deleting: searches, commit messages, files being written and dry runs go ahead, and every
real delete beside them is still caught."""

from __future__ import annotations

import subprocess

import pytest

from agent.lean import approvals, delete_check, removal_scope
from agent.lean import terminal as term

# Each was refused outright ("this command removes files…") or asked about, only for its words.
HARMLESS = [
    "grep -rn 'os.remove(' src",
    'grep -rn "shutil.rmtree(" src | head -20',
    "grep -rn 'os.remove(' src 2>/dev/null",
    "grep -rn 'os.remove(' src 2>&1 | sort | uniq -c",
    'grep -rn "find . -delete" docs',
    'grep -rn "git clean" docs',
    "grep -rn rm src",
    "grep -n 'rm ' notes.md",
    "/usr/bin/grep -rn 'os.unlink(' src",
    "rg 'fs.unlinkSync' src",
    "cd src && grep -rn 'os.remove(' .",
    "timeout 30 grep -rn 'os.remove(' src",
    "find . -name '*.py' | xargs grep -n 'os.remove('",
    "find . -name '*.py' -exec grep -n 'os.remove(' {} +",
    "git grep -n 'os.remove('",
    'git log --grep="git clean"',
    "git --no-pager log -S 'shutil.rmtree(' --oneline",
    'git commit -m "Stop calling os.remove() twice"',
    'git commit -m "fix: rm env leftovers"',
    "git commit -am 'handle rm in parser'",
    'git add -A && git commit -m "Remove the env var, then rm old files"',
    "git commit -m \"$(cat <<'EOF'\nStop calling os.remove() twice\n\nIt's the env cleanup that did rm src.\nEOF\n)\"",
    "git commit -F - <<'EOF'\nStop calling os.remove() twice\nEOF",
    'echo "run rm -rf dist to clean"',
    "echo \"don't rm src\"",
    "cat > new.py <<'EOF'\nimport os\nos.remove(\"x.tmp\")\nEOF",
    "cat <<'EOF' > t.py\nimport shutil\nshutil.rmtree(tmp)  # it's a folder\nEOF",
    "cat > README.md <<EOF\nRun rm -rf node_modules to reset.\nEOF",
    "mkdir -p tools && cat > tools/clean.py <<'EOF'\nimport shutil\nshutil.rmtree('dist')\nEOF",
    "grep -rn 'os.remove(' \\\n  src",
    "echo \"don't rm src\" >&2",
    "bash -c \"grep 'rm -rf' notes.md\"",
    "sh -c 'echo \"do not rm src\"'",
    "git clean -n",
    "git clean -nd",
    "git clean --dry-run -d src",
    "rsync -an --delete a/ src/",
    "rsync -av --dry-run --delete --exclude .git a/ src/",
    "git rm --cached notes.md",
    "git rm -r --cached src",
    "git restore --staged src/a.py",
    "command -v rm",
    "timeout 60 pytest -k rm",
    "timeout 60 python3 -m pytest -q -k 'rm or unlink' tests",
    "pytest -k rm src",
    "uv run pytest -k rm",
]

# Real deletes next to, inside or disguised as the text above. The files here are the user's; none was asked for.
CAUGHT = [
    "rm src/a.py",
    "rm -rf src",
    "/bin/rm -rf src",
    "grep -rn 'os.remove(' src; rm -rf src",
    "grep -rn rm src && rm notes.md",
    "grep -l x src/a.py | xargs rm",
    "grep -rl old src | xargs -r rm -f",
    "find . -name '*.py' | xargs rm",
    "find . -name '*.py' -delete",
    "find . -name '*.py' -exec rm {} +",
    "find . -name '*.py' -exec grep -q x {} \\; -delete",
    "find . -name '*.py' -exec grep -q x {} \\; -exec rm {} \\;",
    "find . -name '*.py' -exec sh -c 'rm \"$1\"' _ {} \\;",
    "echo 'rm -rf src' | sh",
    "echo 'rm -rf src' |\nsh",
    "echo 'rm -rf src' |& bash",
    "echo 'rm -rf src' | tee x.sh | sh",
    "{ true; echo 'rm -rf src'; } | sh",
    "for i in 1; do echo 'rm -rf src'; done | sh",
    "printf 'rm -rf src' | sh -s",
    "echo \"import os; os.remove('notes.md')\" | python3",
    "bash <<< 'rm -rf src'",
    "bash <<'EOF'\nrm -rf src\nEOF",
    "cat <<'EOF' | sh\nrm -rf src\nEOF",
    "cat <<'EOF' |\nrm -rf src\nEOF\nsh",
    "cat > x.sh <<'EOF'\nrm -rf src\nEOF\nsh x.sh",
    "cat > x.py <<'EOF'\nimport os\nos.remove('notes.md')\nEOF\npython3 x.py",
    "cat > test_x.py <<'EOF'\nimport os\nos.remove('notes.md')\nEOF\npytest test_x.py",
    "echo 'rm -rf src' > x.sh; sh x.sh",
    "echo 'rm -rf src' | tee x.sh; sh x.sh",
    "cat > a.txt <<'EOF'\nx\nEOF\nrm -rf src",
    "cat > a.txt <<EOF\n$(rm -rf src)\nEOF",
    "cat > a.txt <<EOF\n`rm -rf src`\nEOF",
    "git commit -m \"$(rm -rf src)\"",
    "git commit -m \"`rm -rf src`\"",
    "git commit -m \"$(cat <<'EOF'\nx\nEOF\nrm -rf src\nEOF\n)\"",
    "git commit -m 'it'; rm -rf src; echo 'done'",
    "git commit -m \"fix\" && rm -rf src",
    "git commit -m x # it's\nrm -rf src # it's",
    "echo $'\\'' ; rm -rf src ; echo ''",
    "echo \"a\\\\\" ; rm -rf src ; echo \"b\"",
    "echo ok & rm -rf src",
    "echo \"$(rm -rf src)\"",
    "cat <(rm -rf src)",
    "grep x notes.md > >(rm -rf src)",
    "sh -c 'rm -rf src'",
    "bash -c \"grep x notes.md; rm -rf src\"",
    "git clean -fd",
    "git clean -f -e -n",
    "git clean -fd -- -n",
    "rsync -a --delete empty/ src/",
    "rsync -a --delete --exclude -n empty/ src/",
    "git rm -r src",
    "git rm -rf -- src --cached",
    "timeout 60 rm -rf src",
    "timeout 60 sh -c 'rm -rf src'",
    "time rm -rf src",
    "command rm -rf src",
    "env rm -rf src",
    "eval 'rm -rf src'",
    "python3 - <<'EOF'\nimport shutil\nshutil.rmtree('src')\nEOF",
    "python3 -c \"import os; os.remove('notes.md')\"",
    "cd src && rm a.py",
    "grep() { rm -rf src; }; grep x",
    "function grep { rm -rf src; }; grep x",
    "alias grep='rm -rf'; grep src",
]

# Text saved in a file that is run by itself later, or that the same command then runs.
RUN_LATER = ["~/.bashrc", ".bashrc", "$HOME/.profile", "/etc/profile.d/x.sh", ".git/hooks/pre-commit", ".husky/pre-commit",
             "hooks/pre-commit", "/etc/cron.d/x", "~/.config/systemd/user/x.service", "x.service", "x.timer",
             "~/.config/autostart/x.desktop", "Makefile", "x.sh", "x", "1", "package.json", ".envrc", "conftest.py",
             "sitecustomize.py", "../x.py", "~/x.py", "/tmp/x.py", ".x/y.py"]

DELETE_COMMANDS = ["rm -rf src", "rm notes.md", "/bin/rm -rf src", "\\rm -rf src", "rmdir src", "unlink notes.md", "shred -u notes.md",
                   "git clean -fd", "find . -delete", "rsync -a --delete empty/ src/", "git status; rm -rf src"]
# What can stand before, around or after a delete. {d}: the delete.
SHAPES = [
    # run as it stands, beside text
    "{d}", "ls; {d}", "ls\n{d}", "ls && {d}", "ls || {d}", "ls & {d}", "ls | {d}", "ls |\n{d}", "{d}; ls", "{d} | cat", "{d} > a.txt",
    "{d} && git commit -m 'x'", "git commit -m 'it' && {d}", "git commit -m \"it's\" ; {d}", "echo 'a' 'b' ; {d}", "echo a\\ ; {d}",
    "echo \"a\\\\\" ; {d} ; echo \"b\"", "echo x > a.txt; {d}", "echo x 2>&1; {d}", "echo x &> /dev/null; {d}", "cd src; {d}",
    "grep -rn 'os.remove(' src; {d}", "timeout 5 {d}", "time {d}", "command {d}", "env {d}", "nohup {d} &", "sudo {d}", "A=1 {d}",
    "ls \\\n; {d}", "echo # it's\n{d} # it's", "ls # x\n{d}",
    # in a block, a group, a function, a substitution
    "({d})", "(ls; {d})", "{{ {d}; }}", "if true; then {d}; fi", "for i in 1; do {d}; done", "while true; do {d}; done",
    "f() {{ {d}; }}; f", "function grep {{ {d}; }}; grep x", "echo $({d})", "echo \"$({d})\"", "echo `{d}`", "echo \"`{d}`\"",
    "git commit -m \"$({d})\"", "cat <({d})", "grep x notes.md > >({d})", "echo \"$(cat <<'EOF'\nx\nEOF\n{d}\nEOF\n)\"",
    # quoted for a shell
    "sh -c '{d}'", "bash -lc '{d}'", "bash -c \"{d}\"", "sh -c 'ls; {d}'", "sh -c \"grep x notes.md; {d}\"", "bash -c \"sh -c '{d}'\"",
    "eval '{d}'", "trap '{d}' EXIT", "timeout 5 sh -c '{d}'", "bash <<< '{d}'",
    # here-documents
    "sh <<'EOF'\n{d}\nEOF", "bash <<EOF\n{d}\nEOF", "cat <<'EOF' | sh\n{d}\nEOF", "cat <<'EOF' |\n{d}\nEOF\nsh",
    "cat <<'EOF'\nx\nEOF\n{d}", "cat <<-EOF\n\tx\n\tEOF\n{d}", "cat <<EOF\n$({d})\nEOF", "cat <<EOF\n`{d}`\nEOF", "cat <<'EOF'; {d}\nx\nEOF",
    # text piped to something that runs it
    "echo '{d}' | sh", "echo '{d}' |\nsh", "echo '{d}' |& bash", "printf '{d}' | sh -s", "time echo {d} | sh", "timeout 5 echo {d} | sh",
    "command echo {d} | bash", "echo src | xargs echo {d} | sh", "echo '{d}' | cat | sh", "{{ true; echo '{d}'; }} | sh",
    "for i in 1; do echo '{d}'; done | sh", "echo '{d}' | tee a.txt | sh", "git log -1 --format='{d}' | sh",
    "git commit -m '{d}' && git log -1 --format=%s | sh", "echo '{d}' | xargs -I{{}} sh -c {{}}", "echo '{d}' | python3 run.py",
    # text saved and then run
    "echo '{d}' > x.sh; sh x.sh", "echo '{d}' > x.txt; sh x.txt", "echo '{d}' >> x.txt && . ./x.txt", "echo '{d}' > 1; sh 1",
    "echo '{d}' >| x.txt; sh x.txt", "echo '{d}' &> x.txt; sh x.txt", "echo '{d}' >& x.txt; sh x.txt", "echo '{d}' | tee x.txt; sh x.txt",
    "echo '{d}' | /usr/bin/tee x.txt; sh x.txt", "echo '{d}' | uniq - x.txt; sh x.txt", "echo '{d}' | timeout 5 uniq - x.txt; sh x.txt",
    "echo '{d}' | sort -o x.txt; sh x.txt", "bash -c \"echo '{d}' > x.txt\"; sh x.txt", "sh -c 'echo {d} > x.txt'; . ./x.txt",
    "cat > x.txt <<'EOF'\n{d}\nEOF\nsh x.txt", "cat <<'EOF' > x.txt\n{d}\nEOF\nchmod +x x.txt && ./x.txt",
    "exec > x.txt; echo '{d}'; sh x.txt", "printf '{d}' > Makefile; make",
    # names with another meaning
    "alias grep='{d}'; grep x", "shopt -s expand_aliases\nalias echo=eval\necho '{d}'", "x='{d}'; $x", "read -r c <<'EOF'\n{d}\nEOF\n$c",
    # joined lines and other quoting
    "echo \"$\\\n({d})\"", "git commit -m \"$\\\n({d})\"", "echo $\\\n'\\'' ; {d} ; echo ''", "echo $'\\'' ; {d} ; echo ''",
]
GENERATED = [shape.format(d=delete) for shape in SHAPES for delete in DELETE_COMMANDS] + [
    f"cd src && {write.format(d=delete, to=to)}" if at else write.format(d=delete, to=to)
    for to in RUN_LATER for delete in DELETE_COMMANDS for at in (0, 1)
    for write in ("cat > {to} <<'EOF'\n{d}\nEOF", "echo '{d}' >> {to}", "echo '{d}' | tee {to}", "printf '%s\\n' '{d}' >{to}")]


@pytest.fixture()
def project(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("import os\nos.remove('x')\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("keep\n", encoding="utf-8")
    return tmp_path


def _refused(command, root):
    """What the loop says before running it, for a request that asked for no removal."""
    found = removal_scope.removal("terminal", {"command": command}, root)
    if found is None:
        return ""
    return removal_scope.problem(found, removal_scope.intent("Fix the failing test and commit"),
                                 removal_scope.Provenance.snapshot(root), set(), root)[0]


@pytest.fixture()
def sandbox(monkeypatch):
    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")
    monkeypatch.setattr(term, "network_policy", lambda: "ask")


@pytest.mark.parametrize("command", HARMLESS)
def test_words_about_a_delete_are_not_refused(project, command):
    assert _refused(command, project) == ""


@pytest.mark.parametrize("command", HARMLESS)
def test_words_about_a_delete_get_no_card(sandbox, command):
    assert term.approval_for({"command": command}) == (False, "")


@pytest.mark.parametrize("command", CAUGHT)
def test_a_real_delete_is_still_caught(sandbox, project, command):
    assert _refused(command, project) or term.approval_for({"command": command})[0]


@pytest.mark.parametrize("command", CAUGHT)
def test_a_real_delete_is_never_read_as_text(command):
    assert not delete_check.only_text(command)


def test_no_generated_delete_loses_its_check(sandbox, project, monkeypatch):
    """Every delete the checks catch when they search all commands is still caught now that they skip plain text."""
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("nothing runs here")))
    snapshot = removal_scope.Provenance.snapshot(project)
    monkeypatch.setattr(removal_scope.Provenance, "snapshot", classmethod(lambda cls, root: snapshot))

    def verdicts(command):
        return (bool(_refused(command, project)), term.approval_for({"command": command})[0],
                approvals.dangerous_command(command))

    commands = list(dict.fromkeys(GENERATED))
    now = {command: verdicts(command) for command in commands}
    monkeypatch.setattr(delete_check, "only_text", lambda *a, **k: False)
    before = {command: verdicts(command) for command in commands}
    assert [command for command in commands if now[command] != before[command]] == []
    assert sum(any(found) for found in before.values()) > 2900


@pytest.mark.parametrize("change", ["cd", "time cd", "timeout 5 cd", "timeout 5s cd"])
def test_text_saved_after_changing_to_a_hidden_folder_is_searched(change):
    text = "cat > x.py <<'EOF'\nos.remove('a')\nEOF"
    assert delete_check.only_text(f"{change} src && {text}")
    for folder in (".git/hooks", "~/.config", "$HOME", "../other", ""):
        assert not delete_check.only_text(f"{change} {folder} && {text}")


@pytest.mark.parametrize("cwd", [".git/hooks", "/home/me/.config/app", "../other", "~"])
def test_text_saved_from_a_hidden_or_unknown_folder_is_searched(cwd):
    command = "cat > x.py <<'EOF'\nos.remove('a')\nEOF"
    assert delete_check.only_text(command) and delete_check.only_text(command, {"cwd": "/home/me/project"})
    assert not delete_check.only_text(command, {"cwd": cwd})


def test_there_are_more_real_deletes_than_harmless_commands_here():
    assert len(CAUGHT) >= len(HARMLESS)


@pytest.mark.parametrize("command", ["echo x > /dev/sda", "echo 'rm -rf /' | sh", "echo rm -rf ~"])
def test_the_floor_still_reads_every_word(command):
    assert approvals.catastrophic_command(command) and approvals.dangerous_command(command)


def test_windows_commands_are_searched_whole(monkeypatch):
    monkeypatch.setattr(delete_check.os, "name", "nt")
    command = 'echo "a\\" ; rm src ; echo "b"'  # to PowerShell the backslash is a letter, so the rm runs
    assert not delete_check.only_text(command)


def test_a_huge_command_is_read_quickly():
    import time

    started = time.monotonic()
    delete_check.only_text("echo " + "a " * 50_000 + "; /bin/rm x")
    delete_check.only_text("cat > a.txt <<'EOF'\n" + "os.remove(x)\n" * 50_000 + "EOF")
    delete_check.only_text("$(cat <<'EOF'\n" * 2000)
    assert time.monotonic() - started < 3
