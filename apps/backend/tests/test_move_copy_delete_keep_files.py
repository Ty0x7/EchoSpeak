"""file_move, file_copy and file_delete touch only what they were asked to.

Found on 22 December 2026 with the real tools: moving a file onto a folder with overwrite=true deleted the folder and
everything in it, although the overwrite guard had checked (and let through) a move INTO the folder, as mv does;
moving a file onto itself deleted it; and deleting a symlink deleted the file it led to and left the link behind.
"""
from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from agent import checkpoints
from agent.lean import evidence, file_changes, overwrite_scope, removal_scope
from agent.lean.toolbox import looks_failed
from agent.tools import _tool_execution_context, file_copy, file_delete, file_move
from config import config

MOVERS = [file_move, file_copy]
IDS = ["move", "copy"]


@pytest.fixture
def root(tmp_path, monkeypatch):
    project = tmp_path / "home" / "proj"
    (project / "Photos").mkdir(parents=True)
    (project / "Photos" / "one.jpg").write_text("1")
    (project / "new.jpg").write_text("new")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setattr(config, "file_tool_root", str(project), raising=False)
    monkeypatch.setattr(config, "file_tool_extra_roots", [], raising=False)
    monkeypatch.setattr(config, "enable_system_actions", True, raising=False)
    monkeypatch.setattr(config, "allow_file_write", True, raising=False)
    monkeypatch.setattr(checkpoints, "CHECKPOINTS_DIR", tmp_path / "checkpoints")
    token = _tool_execution_context.set({"strict_scope": True, "project_root": str(project), "lean_runtime": True,
                                         "enforce_tools": True,
                                         "allowed_tool_names": ["file_delete", "file_move", "file_copy"]})
    yield project
    _tool_execution_context.reset(token)


def _tree(folder: Path) -> dict[str, str]:
    """Every file, folder and link below ``folder``, so "nothing changed" can be asserted whole."""
    out = {}
    for path in sorted(folder.rglob("*")):
        name = path.relative_to(folder).as_posix()
        out[name] = f"-> {os.readlink(path)}" if path.is_symlink() else "folder" if path.is_dir() else path.read_text()
    return out


def _refused(root: Path, tool, *args, **kwargs) -> str:
    before = _tree(root)
    out = tool.func(*args, **kwargs)
    assert _tree(root) == before, out
    assert looks_failed(out), out
    return out


# ── onto a folder ───────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("overwrite", [True, False])
@pytest.mark.parametrize("tool", MOVERS, ids=IDS)
def test_a_file_onto_a_folder_goes_inside_it(root, tool, overwrite):
    out = tool.func("new.jpg", "Photos", overwrite=overwrite)
    assert _tree(root / "Photos") == {"new.jpg": "new", "one.jpg": "1"}
    assert str(root / "Photos" / "new.jpg") in out and not looks_failed(out)
    assert (root / "new.jpg").exists() == (tool is file_copy)


@pytest.mark.parametrize("tool", MOVERS, ids=IDS)
def test_a_name_taken_inside_the_folder_follows_the_overwrite_rule(root, tool):
    (root / "Photos" / "new.jpg").write_text("old")
    assert "overwrite=true" in _refused(root, tool, "new.jpg", "Photos")
    tool.func("new.jpg", "Photos", overwrite=True)
    assert _tree(root / "Photos") == {"new.jpg": "new", "one.jpg": "1"}


@pytest.mark.parametrize("tool", MOVERS, ids=IDS)
def test_a_folder_onto_a_folder_goes_inside_and_never_replaces_one(root, tool):
    (root / "build").mkdir()
    (root / "build" / "app.js").write_text("v2")
    tool.func("build", "Photos", overwrite=True)
    assert _tree(root / "Photos") == {"build": "folder", "build/app.js": "v2", "one.jpg": "1"}
    # A second one finds Photos/build taken by a folder: neither replaced nor merged, whatever overwrite says.
    (root / "build").mkdir(exist_ok=True)
    (root / "build" / "app.js").write_text("v3")
    _refused(root, tool, "build", "Photos", overwrite=True)


@pytest.mark.parametrize("tool", MOVERS, ids=IDS)
def test_a_file_never_replaces_a_folder_nor_a_folder_a_file(root, tool):
    (root / "Photos" / "new.jpg").mkdir()
    _refused(root, tool, "new.jpg", "Photos", overwrite=True)
    (root / "notes").write_text("mine")
    _refused(root, tool, "Photos", "notes", overwrite=True)


@pytest.mark.parametrize("tool", MOVERS, ids=IDS)
def test_the_place_inside_the_folder_must_be_allowed_too(root, tool, tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(config, "file_tool_root", str(home), raising=False)
    _tool_execution_context.get()["project_root"] = str(home)
    (home / "proj" / ".ssh").write_text("planted")
    out = _refused(home, tool, "proj/.ssh", str(home), overwrite=True)
    assert "never lets agents change it" in out


# ── onto itself ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("tool", MOVERS, ids=IDS)
@pytest.mark.parametrize("dst", ["new.jpg", "Photos/../new.jpg", "alias.jpg", "hard.jpg", "."])
def test_a_file_onto_itself_is_refused(root, tool, dst):
    (root / "alias.jpg").symlink_to("new.jpg")
    os.link(root / "new.jpg", root / "hard.jpg")
    _refused(root, tool, "new.jpg", dst, overwrite=True)


@pytest.mark.parametrize("tool", MOVERS, ids=IDS)
@pytest.mark.parametrize("src, dst", [("outer/app", "outer"), ("outer", "outer"), ("outer", "outer/app"),
                                      ("outer", "outer/new/deeper"), ("outer", "way/in")])
def test_a_folder_onto_its_parent_or_into_itself_is_refused(root, tool, src, dst):
    (root / "outer" / "app").mkdir(parents=True)
    (root / "outer" / "app" / "main.py").write_text("x")
    (root / "way").symlink_to("outer")
    _refused(root, tool, src, dst, overwrite=True)


# ── a failure loses nothing ─────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("across_drives", [False, True])
@pytest.mark.parametrize("tool", MOVERS, ids=IDS)
def test_a_failed_move_or_copy_leaves_both_files_as_they_were(root, tool, across_drives, monkeypatch):
    (root / "old.jpg").write_text("old")

    def fail(source, target):
        other_drive = across_drives and Path(source).name == "new.jpg"
        raise OSError(errno.EXDEV if other_drive else errno.EIO, "disk trouble")

    monkeypatch.setattr("agent.tools.atomic_replace", fail)
    monkeypatch.setattr("shutil.move", lambda source, target: fail(source, target))
    _refused(root, tool, "new.jpg", "old.jpg", overwrite=True)


@pytest.mark.parametrize("what", ["file", "folder", "link"])
def test_a_move_to_another_drive_arrives_whole(root, what, monkeypatch):
    import agent.tools as tools

    (root / "album").mkdir()
    (root / "album" / "a.txt").write_text("a")
    (root / "album" / "l").symlink_to("a.txt")
    (root / "link").symlink_to("Photos")
    real = tools.atomic_replace
    src = {"file": "new.jpg", "folder": "album", "link": "link"}[what]

    def replace(source, target):
        if Path(source) == root / src:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        real(source, target)

    monkeypatch.setattr(tools, "atomic_replace", replace)
    before = _tree(root)
    out = file_move.func(src, "there")
    assert not looks_failed(out), out
    assert _tree(root) == {("there" + k[len(src):] if k == src or k.startswith(src + "/") else k): v
                           for k, v in before.items()}


@pytest.mark.parametrize("tool", MOVERS, ids=IDS)
def test_undo_brings_an_overwritten_file_back_without_losing_the_new_one(root, tool):
    (root / "old.jpg").write_text("old")
    tool.func("new.jpg", "old.jpg", overwrite=True)
    assert (root / "old.jpg").read_text() == "new"
    if tool is file_move:  # the moved file goes back to its own place first
        checkpoints.undo_last_change("legacy", str(root))
        assert _tree(root)["new.jpg"] == "new" and _tree(root)["old.jpg"] == "new"
    checkpoints.undo_last_change("legacy", str(root))
    assert _tree(root)["new.jpg"] == "new" and _tree(root)["old.jpg"] == "old"


@pytest.mark.parametrize("tool", MOVERS, ids=IDS)
def test_undo_after_replacing_a_binary_file_gives_both_back_byte_for_byte(root, tool):
    new, old = b"\xff\xd8\xff\xe0NEW\x00\x81\x82\r\n", b"\x89PNG\r\n\x1a\nOLD\x00\x90"
    (root / "a.bin").write_bytes(new)
    (root / "b.bin").write_bytes(old)
    tool.func("a.bin", "b.bin", overwrite=True)
    assert (root / "b.bin").read_bytes() == new
    for _ in range(2 if tool is file_move else 1):  # a copy's source never changed
        assert "Successfully" in checkpoints.undo_last_change("legacy", str(root))
    assert (root / "a.bin").read_bytes() == new and (root / "b.bin").read_bytes() == old


# ── the folders everything else is in ───────────────────────────────────────────────────────────────────────────────
def _spellings(folder: Path, root: Path) -> list[str]:
    """Ways to write ``folder`` from the project ``root``, through a link, "..", and a closing slash or dot."""
    up = os.path.relpath(folder, root / "Photos")
    return [str(folder), f"{folder}/", f"way/{up}", f"way/{up}/.", f"Photos/{up}", f"{root}/way/{up}/", f"way/../way/{up}"]


@pytest.mark.parametrize("which", ["project", "home", "above home", "above project", "extra root"])
def test_no_tool_removes_the_project_an_allowed_folder_or_the_home_folder(root, tmp_path, monkeypatch, which):
    home, extra = tmp_path / "home", tmp_path / "home" / "extra" / "allowed"
    extra.mkdir(parents=True)
    (extra / "f.txt").write_text("f")
    (root / "way").symlink_to("Photos")
    monkeypatch.setattr(config, "file_tool_root", str(tmp_path), raising=False)
    monkeypatch.setattr(config, "file_tool_extra_roots", [str(extra)], raising=False)
    monkeypatch.setitem(_tool_execution_context.get(), "strict_scope", which == "project")
    folder = {"project": root, "home": home, "above home": tmp_path, "above project": home,
              "extra root": extra.parent}[which]
    for path in _spellings(folder, root) + ([str(extra)] if which == "extra root" else []):
        _refused(tmp_path, file_delete, path, recursive=True)
        for dst in (str(tmp_path / "gone"), "Photos", "new.jpg", "way/deeper"):
            _refused(tmp_path, file_move, path, dst, overwrite=True)
        for dst in ("Photos", "new.jpg", "way/deeper"):  # into itself, or in place of a file
            _refused(tmp_path, file_copy, str(root) if which == "extra root" else path, dst, overwrite=True)


@pytest.mark.parametrize("tool", MOVERS, ids=IDS)
def test_nothing_is_put_in_place_of_the_project(root, tool, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "file_tool_root", str(tmp_path), raising=False)
    monkeypatch.setitem(_tool_execution_context.get(), "strict_scope", False)
    (root / "way").symlink_to("Photos")
    (tmp_path / "proj").write_text("a file called like the project")
    _refused(tmp_path, tool, str(tmp_path / "proj"), str(tmp_path / "home"), overwrite=True)
    tool.func(str(tmp_path / "proj"), "way/..", overwrite=True)  # onto the project: inside it
    assert (root / "proj").read_text() == "a file called like the project" and (root / "Photos" / "one.jpg").exists()


def test_a_link_to_the_project_can_be_deleted_and_the_project_stays(root):
    before = _tree(root)
    (root / "self").symlink_to(root)
    file_delete.func("self", recursive=True)
    assert _tree(root) == before


def test_a_home_folder_that_is_itself_a_link_is_kept(root, tmp_path, monkeypatch):
    (tmp_path / "me").symlink_to(tmp_path / "home")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "me"))
    monkeypatch.setattr(config, "file_tool_root", str(tmp_path), raising=False)
    monkeypatch.setitem(_tool_execution_context.get(), "strict_scope", False)
    _refused(tmp_path, file_delete, str(tmp_path / "me"), recursive=True)
    _refused(tmp_path, file_move, str(tmp_path / "me"), str(tmp_path / "you"))


def test_dot_dot_after_a_link_is_judged_where_it_really_leads(root):
    """way -> deep/inner, so way/../x is deep/x. The guards read it as x in the project, which isn't there."""
    (root / "deep" / "inner").mkdir(parents=True)
    (root / "deep" / "x.txt").write_text("the user's own")
    (root / "way").symlink_to("deep/inner")
    removing = removal_scope.removal("file_delete", {"path": "way/../x.txt"}, root)
    assert removing.targets == [root / "deep" / "x.txt"]
    for command in ("rm way/../x.txt", "rm way/../x.*"):
        assert removal_scope.removal("terminal", {"command": command}, root).targets == [root / "deep" / "x.txt"]
    args = {"src": "new.jpg", "dst": "way/../x.txt", "overwrite": True}
    assert overwrite_scope.overwrite("file_move", args, root).replaced == [root / "deep" / "x.txt"]
    # The shell's own cd drops the link's name instead: `cd way/..` stays in the project.
    (root / "x.txt").write_text("another")
    assert overwrite_scope.overwrite("terminal", {"command": "cd way/.. && echo hi > x.txt"}, root).replaced == [root / "x.txt"]


# ── links ───────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("leads_to", ["new.jpg", "Photos", "gone"])
def test_deleting_a_link_removes_the_link_only(root, leads_to):
    before = _tree(root)
    (root / "current").symlink_to(leads_to)
    out = file_delete.func("current", recursive=True)
    assert _tree(root) == before
    assert not looks_failed(out) and "link" in out


def test_moving_a_link_moves_the_link_only(root):
    (root / "current").symlink_to(root / "Photos")
    file_move.func("current", "latest")
    assert _tree(root) == {"Photos": "folder", "Photos/one.jpg": "1", "new.jpg": "new",
                           "latest": f"-> {root / 'Photos'}"}


def test_moving_a_relative_link_says_when_it_no_longer_leads_there(root):
    (root / "current").symlink_to("new.jpg")
    assert "no longer leads" in file_move.func("current", "Photos")
    (root / "whole").symlink_to(root / "new.jpg")
    assert "no longer leads" not in file_move.func("whole", "Photos")


def test_copying_a_link_copies_what_it_leads_to_under_the_links_name(root):
    (root / "cover.jpg").symlink_to("new.jpg")
    file_copy.func("cover.jpg", "Photos")
    assert _tree(root / "Photos") == {"cover.jpg": "new", "one.jpg": "1"}


def test_a_link_from_elsewhere_is_copied_under_the_name_the_guard_checks(root):
    (root.parent / "shortcut.jpg").symlink_to(root / "new.jpg")
    (root / "Photos" / "new.jpg").write_text("the user's own")
    args = {"src": str(root.parent / "shortcut.jpg"), "dst": "Photos", "overwrite": True}
    assert overwrite_scope.overwrite("file_copy", args, root).fresh == {root / "Photos" / "shortcut.jpg"}
    file_copy.func(**args)
    assert _tree(root / "Photos") == {"new.jpg": "the user's own", "one.jpg": "1", "shortcut.jpg": "new"}


def test_copying_a_folder_keeps_the_links_in_it_as_links(root):
    secret = root.parent / "outside.txt"
    secret.write_text("not in the project")
    (root / "Photos" / "way-out").symlink_to(secret)
    file_copy.func("Photos", "Copy")
    assert _tree(root / "Copy") == {"one.jpg": "1", "way-out": f"-> {secret}"}


@pytest.mark.parametrize("tool, args", [(file_delete, ("link",)), (file_move, ("link", "x.txt"))], ids=["delete", "move"])
def test_a_link_must_be_in_an_allowed_folder_and_lead_to_one(root, tool, args):
    outside = root.parent / "outside"
    outside.mkdir()
    (outside / "private.txt").write_text("p")
    (root / "link").symlink_to(outside / "private.txt")      # in the project, leads out: refused as before
    (outside / "link").symlink_to(root / "new.jpg")          # leads in, but the link itself is outside
    (root / "door").symlink_to(root / "Photos")
    for path in ("link", str(outside / "link"), str(root / "Photos" / ".." / ".." / "outside" / "link")):
        out = _refused(root.parent, tool, path, *args[1:])
        assert out.startswith("Path not allowed."), out
        assert "outside the folders" in out


def test_a_link_kept_among_credentials_is_not_removed(root, tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(config, "file_tool_root", str(home), raising=False)
    (home / ".ssh").mkdir()
    (home / "dotfiles").write_text("Host x")
    (home / ".ssh" / "config").symlink_to(home / "dotfiles")
    for path in (home / ".ssh" / "config", home / "proj" / ".." / ".ssh" / "config"):
        assert _refused(home, file_delete, str(path)).startswith("Path not allowed.")


# ── what the guard, the card and the evidence say is what happens ───────────────────────────────────────────────────
@pytest.mark.parametrize("name, tool", [("file_move", file_move), ("file_copy", file_copy)])
def test_the_guard_checks_the_file_that_is_replaced(root, name, tool):
    args = {"src": "new.jpg", "dst": "Photos", "overwrite": True}
    fresh = overwrite_scope.overwrite(name, args, root).fresh
    tool.func(**args)
    assert fresh == {root / "Photos" / "new.jpg"} and (root / "Photos" / "new.jpg").read_text() == "new"
    effects, problem = evidence.observe(name, args, f"Done {root / 'new.jpg'} -> {root / 'Photos' / 'new.jpg'}")
    assert problem == "" and evidence.written_files(effects) == {"new.jpg"}


def test_the_card_names_the_place_inside_the_folder(root):
    card = file_changes.proposed("file_move", {"src": "new.jpg", "dst": "Photos"}, str(root))
    assert (card["move_from"], card["display_path"]) == ("new.jpg", "Photos/new.jpg")


def test_the_card_for_a_link_names_the_link_and_not_the_files_text(root):
    (root / "alias.jpg").symlink_to("new.jpg")
    card = file_changes.proposed("file_delete", {"path": "alias.jpg"}, str(root))
    assert card["display_path"] == "alias.jpg" and card["hunks"] == [] and "link" in card["withheld_reason"]
    snap = file_changes.snapshot("file_delete", {"path": "alias.jpg"})
    file_delete.func("alias.jpg")
    done = file_changes.applied(snap, str(root))
    assert done["display_path"] == "alias.jpg" and done["hunks"] == [] and "link" in done["withheld_reason"]


def test_a_link_outside_the_project_is_refused_before_the_card(root):
    from types import SimpleNamespace

    from agent.lean.loop import LeanTurn

    (root.parent / "shortcut").symlink_to(root / "new.jpg")
    (root / "alias").symlink_to("new.jpg")
    box = SimpleNamespace(entries={"file_delete": 1, "file_move": 1, "file_copy": 1},
                          tool_context=lambda: dict(_tool_execution_context.get()))
    ask = lambda name, args: LeanTurn._unreachable_change(  # noqa: E731
        SimpleNamespace(toolbox=box, _CHANGE_PATHS=LeanTurn._CHANGE_PATHS), name, args)
    link = str(root.parent / "shortcut")
    assert "outside the folders" in ask("file_delete", {"path": link})
    assert "outside the folders" in ask("file_move", {"src": link, "dst": "x"})
    assert ask("file_copy", {"src": link, "dst": "x"}) == ask("file_delete", {"path": "alias"}) == ""
    for name, args in (("file_delete", {"path": "Photos/.."}), ("file_move", {"src": ".", "dst": "x"})):
        assert "never" in ask(name, args)


# ── what already worked ─────────────────────────────────────────────────────────────────────────────────────────────
def test_ordinary_moves_copies_and_deletes_still_work(root):
    file_move.func("new.jpg", "sub/renamed.jpg")
    file_copy.func("sub/renamed.jpg", "again.jpg")
    file_copy.func("Photos", "Backup/Photos")
    file_move.func("Photos", "Pictures")
    assert _tree(root) == {"Backup": "folder", "Backup/Photos": "folder", "Backup/Photos/one.jpg": "1",
                           "Pictures": "folder", "Pictures/one.jpg": "1", "again.jpg": "new", "sub": "folder",
                           "sub/renamed.jpg": "new"}
    _refused(root, file_delete, "Backup")
    file_delete.func("Backup", recursive=True)
    file_delete.func("again.jpg")
    assert not (root / "Backup").exists() and not (root / "again.jpg").exists()
