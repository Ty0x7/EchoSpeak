"""An edit changes the text it was asked to change, and nothing else about the file.

Found on 22 December 2026 with the real tools: editing a script took away its execute permission, editing a private
(600) file made it readable by everyone on the computer, and file_edit rewrote UTF-16, cp1252 and Shift-JIS files as
UTF-8 and dropped the byte order mark.
"""
from __future__ import annotations

import errno
import os
import random
import re
import stat

import pytest

from agent import checkpoints
from agent.lean import coding, file_changes
from agent.lean.coding import file_edit
from agent.tools import _tool_execution_context, file_write
from config import config


@pytest.fixture
def root(tmp_path, monkeypatch):
    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.setattr(config, "enable_system_actions", True, raising=False)
    monkeypatch.setattr(config, "allow_file_write", True, raising=False)
    monkeypatch.setattr(checkpoints, "CHECKPOINTS_DIR", tmp_path / "checkpoints")
    coding._MISSES.clear()
    token = _tool_execution_context.set({"strict_scope": True, "project_root": str(project), "lean_runtime": True,
                                         "enforce_tools": True, "allowed_tool_names": ["file_write", "file_edit"]})
    umask = os.umask(0o022)
    yield project
    os.umask(umask)
    _tool_execution_context.reset(token)


def _mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _edit(path, old, new, **more) -> str:
    return file_edit({"path": path.name, "old_text": old, "new_text": new, **more})


CHANGES = {
    "edit": lambda path: _edit(path, "one", "two"),
    "loose edit": lambda path: _edit(path, "  one  \nend", "  two\nend"),
    "write": lambda path: file_write.func(path.name, "two\nend\n"),
    "append": lambda path: file_write.func(path.name, "two\n", append=True),
}


# ── permissions ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.skipif(os.name == "nt", reason="Windows has no such permission bits")
@pytest.mark.parametrize("mode", [0o755, 0o600, 0o664, 0o400])
@pytest.mark.parametrize("how", CHANGES)
def test_a_change_keeps_the_files_permissions(root, how, mode):
    path = root / "run.sh"
    path.write_text("one\nend\n")
    path.chmod(mode)
    out = CHANGES[how](path)
    assert "two" in path.read_text(), out
    assert oct(_mode(path)) == oct(mode)


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such permission bits")
@pytest.mark.parametrize("how", ["edit", "write"])
def test_a_private_files_new_text_is_never_readable_by_others(root, how, monkeypatch):
    """Not even in the temporary file, before it takes the old one's place."""
    path = root / "private.cfg"
    path.write_text("one\n")
    path.chmod(0o600)
    seen = []
    real = os.replace

    def replace(source, target):
        seen.append(_mode(type(path)(source)))
        real(source, target)

    opened = []
    real_open = os.open

    def watch(name, flags, mode=0o777, **more):
        handle = real_open(name, flags, mode, **more)
        if ".private.cfg." in str(name):
            opened.append(stat.S_IMODE(os.fstat(handle).st_mode))
        return handle

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(os, "open", watch)
    CHANGES[how](path)
    assert "two" in path.read_text()
    assert set(seen) == {0o600} and set(opened) == {0o600}  # the undo index is written this way too


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such permission bits")
def test_a_new_file_gets_the_usual_permissions(root):
    file_write.func("new.txt", "hello\n")
    assert oct(_mode(root / "new.txt")) == oct(0o644)
    os.umask(0o077)
    file_write.func("new2.txt", "hello\n")
    assert oct(_mode(root / "new2.txt")) == oct(0o600)


def test_a_drive_without_permissions_still_takes_the_edit(root, monkeypatch):
    path = root / "a.txt"
    path.write_text("one\n")

    def no_chmod(*_args, **_more):
        raise PermissionError("not supported here")

    monkeypatch.setattr(os, "chmod", no_chmod)
    for how in ("edit", "write"):
        CHANGES[how](path)
        assert "two" in path.read_text()
        path.write_text("one\n")


# ── encodings ───────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("before, old, new, after", [
    ("price=1\r\nname=é\r\n".encode("utf-16"), "price=1", "price=2 €", "price=2 €\r\nname=é\r\n".encode("utf-16")),
    (b"\xfe\xff" + "a=1\nñ\n".encode("utf-16-be"), "a=1", "a=2", b"\xfe\xff" + "a=2\nñ\n".encode("utf-16-be")),
    ("\ufeffa,b\n1,2\n".encode(), "1,2", "1,é", "\ufeffa,b\n1,é\n".encode()),
    ("\ufeffa,b\n1,2\n".encode(), "a,b", "c,d", "\ufeffc,d\n1,2\n".encode()),
    ("plain é\nx=1\n".encode(), "plain é", "plain ü", "plain ü\nx=1\n".encode()),
    ("name=Zoë\nx=1\n".encode("cp1252"), "x=1", "x=2", "name=Zoë\nx=2\n".encode("cp1252")),
    ("name=Zoë\nx=1\n".encode("cp1252"), "name=Zoë\nx=1", "name=Zoë\nx=2", "name=Zoë\nx=2\n".encode("cp1252")),
    ("日本語テスト\nx=1\n".encode("shift_jis"), "x=1", "x=2", "日本語テスト\nx=2\n".encode("shift_jis")),
    ("Привет\nx=1\n".encode("cp1251"), "x=1", "y=22", "Привет\ny=22\n".encode("cp1251")),
], ids=["utf-16", "utf-16-be", "utf-8-bom", "utf-8-bom-first-line", "utf-8", "cp1252", "cp1252-kept-word", "shift-jis", "cp1251"])
def test_an_edit_keeps_the_encoding_and_every_other_byte(root, before, old, new, after):
    path = root / "file.txt"
    path.write_bytes(before)
    out = _edit(path, old, new)
    assert path.read_bytes() == after, out


def test_every_place_of_a_repeated_edit_keeps_its_encoding(root):
    path = root / "file.txt"
    path.write_bytes("x=1 é\nx=1 ü\n".encode("cp1252"))
    _edit(path, "x=1", "x=2", replace_all=True)
    assert path.read_bytes() == "x=2 é\nx=2 ü\n".encode("cp1252")


@pytest.mark.parametrize("before, old, new", [
    ("name=Zoë\nx=1\n".encode("cp1252"), "x=1", "x=é"),            # é in which encoding?
    ("Привет\nx=1\n".encode("cp1251"), "x=1", "x=Привет"),
    ("name=Zoë\nx=1\n".encode("cp1252"), "Zoë", "Zoe"),            # half of a two-byte character, for all it can tell
    ("テ=1\n".encode("shift_jis"), "e", "o"),                       # the second byte of テ is the letter e
    ("テ=1 x\nab x\n".encode("shift_jis"), "x\nab x\n", "x\nab é\n"),
], ids=["new-accent", "new-cyrillic", "changed-accent", "inside-a-character", "later-accent"])
def test_when_the_encoding_is_not_certain_the_edit_is_refused_and_the_file_untouched(root, before, old, new):
    path = root / "file.txt"
    path.write_bytes(before)
    out = _edit(path, old, new)
    assert path.read_bytes() == before
    assert out.startswith("Error:") and "encoding" in out and "Nothing was changed" in out
    assert list(root.iterdir()) == [path] and not checkpoints._load_index()


def test_a_four_byte_wide_file_is_not_edited_as_utf16(root):
    path = root / "wide.txt"
    before = b"\xff\xfe\x00\x00" + "x=1\n".encode("utf-32-le")
    path.write_bytes(before)
    assert _edit(path, "1", "2").startswith("Error:")
    assert path.read_bytes() == before


@pytest.mark.parametrize("before", [
    "日本語。テスト、\nx=1\n".encode("shift_jis"),      # 。 and 、 are bytes cp1252 has no character for
    "Ђорђе\nx=1\n".encode("cp1251"),
], ids=["shift-jis", "cp1251"])
def test_older_text_that_cannot_be_read_at_all_is_refused_and_untouched(root, before):
    path = root / "file.txt"
    path.write_bytes(before)
    assert "not valid text" in _edit(path, "x=1", "x=2")
    assert path.read_bytes() == before


def _preview(path, old, new, **more) -> dict:
    return file_changes.proposed("file_edit", {"path": path.name, "old_text": old, "new_text": new, **more}, str(path.parent))


@pytest.mark.parametrize("before, old, new, more", [
    ("name=Zoë\nx=1\n".encode("cp1252"), "x=1", "x=é", {}),
    ("name=Zoë\n  x=1\nend\n".encode("cp1252"), "x=1  \nend", "x=é\nend", {}),
    ("x=1 é\nx=1 ü\n".encode("cp1252"), "x=1", "x=ß", {"replace_all": True}),
    (b"\xff\xfe\x00\x00" + "x=1\n".encode("utf-32-le"), "1", "2", {}),
], ids=["exact", "loose", "every-place", "utf-32"])
def test_the_card_says_when_the_edit_will_be_refused(root, before, old, new, more):
    path = root / "file.txt"
    path.write_bytes(before)
    card = _preview(path, old, new, **more)
    assert card["hunks"] == [] and "will fail without changing" in card["withheld_reason"]
    assert _edit(path, old, new, **more).startswith("Error:") and path.read_bytes() == before


def test_the_card_shows_an_edit_the_tool_will_make(root):
    path = root / "file.txt"
    path.write_bytes("x=1 é\nx=1 ü\n".encode("cp1252"))
    card = _preview(path, "x=1", "x=2", replace_all=True)
    assert (card["added"], card["removed"]) == (2, 2) and "withheld_reason" not in card


def test_a_full_disk_leaves_the_file_and_no_temporary_one(root, monkeypatch):
    path = root / "a.txt"
    path.write_text("one\n")

    class Full:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.handle.close()

        def write(self, data):
            self.handle.write(data[:1])
            raise OSError(errno.ENOSPC, "No space left on device")

    real = coding.create_beside
    monkeypatch.setattr(coding, "create_beside", lambda temp, target: Full(real(temp, target)))
    with pytest.raises(OSError):
        _edit(path, "one", "two")
    assert path.read_text() == "one\n" and list(root.iterdir()) == [path]


@pytest.mark.parametrize("how", ["edit", "write"])
def test_a_file_that_already_has_the_temporary_name_is_left_alone(root, monkeypatch, how):
    class Same:
        hex = "deadbeef" * 4

    path = root / "a.txt"
    path.write_text("one\n")
    others = [root / ".a.txt.deadbeef.tmp", root / f".a.txt.echospeak-{Same.hex}.tmp"]
    for other in others:
        other.write_text("someone else's")
    monkeypatch.setattr("uuid.uuid4", lambda: Same)
    try:
        CHANGES[how](path)
    except FileExistsError:
        pass
    assert path.read_text() == "one\n" and [other.read_text() for other in others] == ["someone else's"] * 2


# ── line endings ────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("old, new, after", [
    ("b", "b\nb2", b"a\r\nb\r\nb2\r\nc\r\n"),
    ("a\nb", "a\nB", b"a\r\nB\r\nc\r\n"),
    ("  b  ", "x\ny", b"a\r\nx\r\ny\r\nc\r\n"),
    ("  end  ", "x\ny", None),
])
def test_an_edit_keeps_windows_line_endings(root, old, new, after):
    path = root / "win.txt"
    path.write_bytes(b"a\r\nb\r\nc\r\n" if after else b"a\r\nend")
    _edit(path, old, new)
    assert path.read_bytes() == (after or b"a\r\nx\r\ny")


def test_an_edit_that_is_about_line_endings_still_changes_them(root):
    path = root / "win.txt"
    path.write_bytes(b"a\r\nb\r\n")
    _edit(path, "\r\n", "\n", replace_all=True)
    assert path.read_bytes() == b"a\nb\n"


@pytest.mark.parametrize("before, body, after", [
    (b"a\r\nb\r\n", "c\nd\n", b"a\r\nb\r\nc\r\nd\r\n"),
    (b"a\r\nb", "c\n", b"a\r\nb\r\nc\r\n"),
    (b"a\nb", "c\n", b"a\nb\nc\n"),
    (b"\xef\xbb\xbfa\n", "c\n", b"\xef\xbb\xbfa\nc\n"),
])
def test_an_append_leaves_the_earlier_lines_alone(root, before, body, after):
    path = root / "log.txt"
    path.write_bytes(before)
    file_write.func("log.txt", body, append=True)
    assert path.read_bytes() == after


def test_an_append_to_another_encoding_is_still_refused(root):
    path = root / "utf16.txt"
    before = "é\n".encode("utf-16")
    path.write_bytes(before)
    assert file_write.func("utf16.txt", "x\n", append=True).startswith("Unsupported text encoding")
    assert path.read_bytes() == before


@pytest.mark.parametrize("old, new, after", [
    ("\nc", "\nd", b"a\r\nb\r\n\r\nd\r\n"),
    ("\n\nc", "\n\nC", b"a\r\nb\r\n\r\nC\r\n"),
    ("b\n", "B\nb2\n", b"a\r\nB\r\nb2\r\n\r\nc\r\n"),
    ("\n\n", "\n", b"a\r\nb\r\nc\r\n"),
])
def test_an_edit_that_starts_or_ends_at_a_line_break_keeps_windows_lines(root, old, new, after):
    path = root / "win.txt"
    path.write_bytes(b"a\r\nb\r\n\r\nc\r\n")
    card = _preview(path, old, new)
    _edit(path, old, new)
    assert path.read_bytes() == after
    assert (card["added"], card["removed"]) == file_changes.hunks_of("a\r\nb\r\n\r\nc\r\n", after.decode())[1:3]


def _earlier_edit(text: str, old: str, new: str, every: bool) -> str:
    """What file_edit made of a text before it kept Windows line endings (22 December 2026): the reference below."""
    if old == new:
        return text
    if old not in text and re.search(r"^\s*\d+\| ", old, re.M):
        old, new = (re.sub(r"(?m)^\s*\d+\| ", "", part) for part in (old, new))
    if old not in text and "\r\n" in text:
        crlf_old, crlf_new = (part.replace("\r\n", "\n").replace("\n", "\r\n") for part in (old, new))
        if crlf_old in text:
            old, new = crlf_old, crlf_new
    count = text.count(old)
    if count == 0:
        fitted = coding._loose_match(text, old, new)[0]
        return text if fitted is None else fitted
    return text if count > 1 and not every else text.replace(old, new)


def _windows(text: str) -> str:
    return text.replace("\n", "\r\n")


@pytest.mark.parametrize("lines", ["unix", "windows", "mixed"])
def test_edits_agree_with_the_earlier_ones_apart_from_new_windows_lines(root, monkeypatch, lines):
    """Random edits. Unix and mixed files come out as before; a Windows file comes out as its Unix twin would, with
    Windows lines, and as before wherever the earlier edit left no Unix line in it. The card shows the same change."""
    monkeypatch.setattr(checkpoints, "back_up", lambda *_args, **_more: None)  # hundreds of backups
    rng = random.Random(511)
    path, atoms, changed = root / "f.txt", ["a", "b", " ", "  ", "\n", "\n", "x=1", "é"], 0
    for i in range(300):
        text = "".join(rng.choice(atoms) for _ in range(rng.randint(1, 30)))
        start = rng.randrange(len(text))
        old, every = text[start:start + rng.randint(1, 8)], i % 4 == 0
        new = "".join(rng.choice(atoms) for _ in range(rng.randint(0, 6)))
        if rng.random() < .15:
            old = "  " + old.strip()
        elif rng.random() < .05:
            old = "     3| " + old
        if lines == "windows":
            before, expected = _windows(text), _windows(_earlier_edit(text, old, new, every))
            if "\n" not in before:
                continue
            earlier = _earlier_edit(before, old, new, every)
            if not re.search(r"\r(?!\n)|(?<!\r)\n", earlier):
                assert earlier == expected
        else:
            before = text if lines == "unix" else re.sub("\n", lambda _: rng.choice(["\n", "\r\n"]), text)
            if lines == "mixed" and not re.search(r"(?<!\r)\n", before):
                continue
            expected = _earlier_edit(before, old, new, every)
        path.write_bytes(before.encode())
        card = _preview(path, old, new, replace_all=every)
        out = _edit(path, old, new, replace_all=every)
        assert path.read_bytes().decode() == expected, (before, old, new, every, out)
        assert out.startswith("Edited") == (not card.get("withheld_reason")), (before, old, new, every, out, card)
        assert (card["added"], card["removed"]) == file_changes.hunks_of(before, expected)[1:3]
        changed += expected != before
    assert changed > 60


# ── a card for an edit that will do nothing ─────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("old, new", [("x=1", "x=1"), ("  x=1  ", "x=1"), ("     1| x=1", "x=1")])
def test_the_card_says_when_an_edit_changes_nothing(root, old, new):
    path = root / "file.txt"
    path.write_text("x=1\n")
    card = _preview(path, old, new)
    assert card["hunks"] == [] and "nothing" in card["withheld_reason"]
    assert _edit(path, old, new).startswith("Error:") and path.read_text() == "x=1\n"


def test_the_card_says_when_a_file_is_too_large_to_edit(root):
    path = root / "big.txt"
    path.write_text("x=1\n" + "a\n" * 1_100_000)
    assert "2 MB" in _preview(path, "x=1", "x=2")["withheld_reason"]
    assert _edit(path, "x=1", "x=2").startswith("Error:") and path.read_text().startswith("x=1\n")
