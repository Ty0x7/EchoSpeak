"""Ordinary ways to delete that ran with no card, and two shapes that skipped the check of what the user asked for."""

from __future__ import annotations

import pytest

from agent.lean import approvals, delete_check, removal_scope
from agent.lean import terminal as term

DELETES = [
    "python3 -c \"from os import remove; remove('notes.md')\"",
    "python3 -c \"from os import path, unlink as u; u('notes.md')\"",
    "python3 - <<'EOF'\nfrom os import remove\nremove('notes.md')\nEOF",
    "node -e \"const {rm} = require('fs/promises'); rm('src', {recursive: true})\"",
    "node --input-type=module -e \"import {rm} from 'node:fs/promises'; await rm('src', {recursive: true})\"",
    "node -e \"import('fs').then(f => f.promises.rm('src', {recursive: true}))\"",
    "bun -e \"require('fs').rmSync('src', {recursive: true})\"",
    "deno eval 'Deno.removeSync(\"src\", {recursive: true})'",
    "php -r 'unlink(\"a.txt\");'",
    "php -r 'system(\"rm -rf src\");'",
    "npm exec rimraf src",
    "npm exec -- rimraf src",
    "npm x del-cli src",
    "npx del-cli src",
    "npx shx rm -rf src",
    "shx rm -rf src",
    "fd -e py -x rm",
    "fd -e py -X /bin/rm -f",
    "fdfind -e py --exec rm {}",
    "fd -e py -x sh -c '/bin/rm {}'",
    "find . -name '*.py' -exec sh -c 'rm \"$1\"' _ {} \\;",
    "gio trash src",
    "gio remove notes.md",
    "awk 'BEGIN{system(\"rm -rf src\")}'",
    "awk '{system(\"/bin/rm \" $1)}' list.txt",
    "tar --remove-files -cf a.tar src",
    "tar -czf a.tgz src --remove-files",
    "zip -rm a.zip src",
    "zip -r --move a.zip src",
    "find . -name '*.py' -fprint notes.md",
]

UNASKED = [
    "python3 -c \"from os import path; print(path.exists('a'))\"",
    "python3 -c \"l = [1, 2]; l.remove(1); print(l)\"",
    "node -e \"console.log(require('fs').readFileSync('a.txt', 'utf8'))\"",
    "node -e \"const form = (x) => x; console.log(form(1))\"",
    "bun -e \"console.log(1)\"",
    "bun run build",
    "deno eval 'console.log(1)'",
    "php -r 'echo strlen(\"unlinked\");'",
    "npm exec tsc -- --noEmit",
    "npm run build",
    "fd -e py",
    "fd -e py -x wc -l",
    "find . -name '*.py' -print",
    "find . -name '*.py' -fprint /dev/stderr",
    "find . -name '*.sh' -exec sh -c 'wc -l \"$1\"' _ {} \\;",
    "gio open notes.md",
    "gio trash --list",
    "awk '{print $1}' list.txt",
    "awk 'BEGIN{system(\"date\")}'",
    "tar -czf a.tgz src",
    "tar -tzf a.tgz",
    "zip -r a.zip src",
    "zip -rq a.zip src",
]


@pytest.fixture()
def sandbox(monkeypatch):
    monkeypatch.setattr(term, "resolved_mode", lambda: "bwrap")
    monkeypatch.setattr(term, "network_policy", lambda: "ask")


@pytest.mark.parametrize("command", DELETES)
def test_an_ordinary_delete_asks(sandbox, command):
    needed, reason = term.approval_for({"command": command})
    assert needed and "delete or overwrite" in reason


@pytest.mark.parametrize("command", DELETES)
def test_an_ordinary_delete_is_never_always_allowed(command):
    assert approvals.scope_for("terminal", {"command": command}, "outside the sandbox") is None


@pytest.mark.parametrize("command", UNASKED)
def test_the_same_tools_doing_other_work_do_not_ask(sandbox, command):
    assert term.approval_for({"command": command}) == (False, "")


@pytest.fixture()
def project(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x", encoding="utf-8")
    (tmp_path / "notes.md").write_text("keep\n", encoding="utf-8")
    return tmp_path


def _refused(command, root, request="Delete the src folder"):
    found = removal_scope.removal("terminal", {"command": command}, root)
    if found is None:
        return ""
    return removal_scope.problem(found, removal_scope.intent(request), removal_scope.Provenance.snapshot(root),
                                 set(), root)[0]


@pytest.mark.parametrize("command", [
    "rm -rf src notes.md",  # the plain form, refused before too
    "(rm -rf src notes.md)",
    "(cd . && rm -rf src notes.md)",
    "ls; (rm notes.md); ls",
    "echo $(rm -rf src notes.md)",
    "echo \"$(rm -rf src notes.md)\"",
    "x=rm; $x -rf src notes.md",
    "x=/bin/rm; ${x} -rf src notes.md",
    "$(which rm) -rf src notes.md",
])
def test_a_group_or_a_variable_is_held_to_what_was_asked(project, command):
    assert _refused(command, project)


@pytest.mark.parametrize("command", [
    "(rm -rf src)", "(rm -rf src); ls", "(rm -rf src) && cat notes.md",
    "grep -n 'rm x' notes.md", "x=1; echo $x",
])
def test_what_was_asked_for_still_runs(project, command):
    assert _refused(command, project) == ""


@pytest.mark.parametrize("command", [
    "which rm; echo \"$(date)\"", "command -v rm && x=$(pwd)", "git commit -m 'stop calling rm on exit' && git stash",
    "echo 'about to rm the cache' && git checkout .",
])
def test_naming_a_remover_beside_other_work_is_not_refused(project, command):
    assert _refused(command, project) == ""


def test_a_name_with_brackets_is_still_one_file(project):
    (project / "notes (1).md").write_text("x", encoding="utf-8")
    for command in ("rm 'notes (1).md'", "rm notes\\ \\(1\\).md"):
        found = removal_scope.removal("terminal", {"command": command}, project)
        assert [p.name for p in found.targets] == ["notes (1).md"]


def test_the_floor_reads_what_awk_runs():
    assert delete_check.deletes("awk 'BEGIN{system(\"/bin/rm -rf /home\")}'")
    assert approvals.catastrophic_command("awk 'BEGIN{system(\"/bin/rm -rf /home\")}'")


# ── deleting a folder with the file tool follows the rule for `rm -r` ──

def _tool_refused(path, root, request, **args):
    found = removal_scope.removal("file_delete", {"path": path, **args}, root)
    return removal_scope.problem(found, removal_scope.intent(request), removal_scope.Provenance.snapshot(root),
                                 set(), root)[0]


@pytest.fixture()
def build(project):
    (project / "build" / "docs").mkdir(parents=True)
    for name in ("build/notes.md", "build/out.js", "build/docs/guide.md"):
        (project / name).write_text("x", encoding="utf-8")
    return project


@pytest.mark.parametrize("request_text", ["Delete build but keep notes.md", "Delete build but keep guide.md",
                                          "Remove the build folder. Don't delete notes.md."])
@pytest.mark.parametrize("recursive", [True, "true", 1])
def test_a_file_to_keep_inside_the_folder_stops_both(build, request_text, recursive):
    assert "asked to keep" in _refused("rm -r build", build, request_text)
    assert "asked to keep" in _tool_refused("build", build, request_text, recursive=recursive)


def test_a_folder_nobody_named_is_checked_file_by_file_by_both(build):
    for request in ("Delete all the log files", "Fix the test"):
        assert _refused("rm -r build", build, request) and _tool_refused("build", build, request, recursive=True)


def test_a_named_folder_or_a_link_to_one_is_still_deleted_by_both(build):
    assert not _refused("rm -r build", build, "Delete the build folder")
    assert not _tool_refused("build", build, "Delete the build folder", recursive=True)
    (build / "latest").symlink_to("build")  # only the link goes, not what is inside the folder
    assert not _tool_refused("latest", build, "Delete latest but keep out.js")


# ── folders with more in them than is checked one by one ──

@pytest.fixture()
def large(project, monkeypatch):
    monkeypatch.setattr(removal_scope, "_EXPAND_LIMIT", 5)
    for number in range(8):
        path = project / "node_modules" / "pkg" / f"f{number}.js"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
    return project


def _both(root, *asked):
    record = removal_scope.Provenance.snapshot(root)
    calls = [("file_delete", {"path": "node_modules", "recursive": True}), ("terminal", {"command": "rm -rf node_modules"})]
    return [removal_scope.problem(removal_scope.removal(name, args, root), removal_scope.intent(*asked), record, set(), root)[0]
            for name, args in calls]


@pytest.mark.parametrize("asked", [
    ("delete node_modules",), ("Please remove the node_modules folder and reinstall",), ("run `rm -rf node_modules`",),
    ("clean this up", [("Which folder should I delete?", ["node_modules", "dist"], "node_modules")]),
    ("node_modules", [], "delete the big folder"),
])
def test_a_large_folder_the_user_named_or_chose_is_deleted_by_both(large, asked):
    assert _both(large, *asked) == ["", ""]


def test_a_large_folder_nobody_named_says_what_would_allow_it(large):
    for why in _both(large, "delete the big folder"):
        assert "didn't name this folder" in why and "their answer has the folder's name" in why
    # And that is true.
    assert _both(large, "delete the big folder", [("Delete it?", ["node_modules", "Cancel"], "node_modules")]) == ["", ""]


def test_a_large_folder_with_something_to_keep_says_what_would_allow_it(large):
    for why in _both(large, "delete node_modules but keep f3.js"):
        assert "asked to keep" in why and "names nothing to keep" in why
    assert _both(large, "delete node_modules", [], "delete node_modules but keep f3.js") == ["", ""]


@pytest.mark.parametrize("command", ["rm <(true) keep.py", "rm notes.md <(true) keep.py", "(rm <(true) keep.py)", "rm ')' keep.py",
                                     "(cd . && rm ')' keep.py)", "rm \\) keep.py"])
def test_brackets_inside_a_delete_do_not_end_it(project, command):
    (project / "keep.py").write_text("x", encoding="utf-8")
    assert _refused(command, project, "Fix the failing test")
