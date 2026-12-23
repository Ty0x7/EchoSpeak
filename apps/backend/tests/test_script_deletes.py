"""Running a saved file with a delete in it asks first, like the same delete typed as a command (Refs #452).

No command here runs: the terminal is a stub that records what it was given."""
from __future__ import annotations

import json
import uuid

import pytest

from agent.lean import script_deletes, terminal
from agent.lean.toolbox import Toolbox
from tests.test_chat_grant_deletes import INSTALL, _play, _setup, _terminal  # noqa: F401  (_setup is an autouse fixture)

FILES = {
    "clean.sh": "#!/bin/bash\n# don't worry\nset -e\nrm -rf data\n# it's done\n",
    "clean.py": "import shutil\n\nshutil.rmtree('data')\n",
    "clean.js": "const fs = require('fs')\nfs.rmSync('data', {recursive: true})\n",
    "clean.mjs": "import { rm } from 'node:fs/promises'\nawait rm('data', {recursive: true})\n",
    "clean.rb": "require 'fileutils'\nFileUtils.rm_rf('data')\n",
    "clean.pl": "unlink 'data/keep.txt';\n",
    "shell_out.py": "import subprocess\nsubprocess.run(\n    ['rm', '-rf', 'data'])\n",
    "shell_text.py": "import os\nos.system('rm -rf data')\n",
    "from_os.py": "from os import path, remove\nremove('data/keep.txt')\n",
    "reset.sh": "git reset --hard\n",
    "calls.sh": "echo start\n./tools/wipe.sh\n",
    "folded.sh": "find data \\\n  -name '*.txt' \\\n  -delete\n",
    "code.sh": "python3 - <<'EOF'\nimport shutil\nshutil.rmtree('data')\nEOF\n",
    "tools/wipe.sh": "rm -rf data\n",
    "tools/__main__.py": "import os\nos.unlink('data/keep.txt')\n",
    "Makefile": "build: src\n\techo build\n\nsrc:\n\techo src\n\nclean:\n\t@$(RM) -r data\n\nall: build clean\n",
    "package.json": json.dumps({"scripts": {"build": "vite build", "clean": "rm -rf data", "prebundle": "node clean.js",
                                            "bundle": "vite build", "test": "vitest run"}}),
    "app.py": "# os.remove('data') is what we avoid\nitems = [1]\nitems.remove(1)\ndel items\nprint('delete button')\n",
    "other_rm.py": "import subprocess\nsubprocess.run(['docker', 'rm', 'box'])\n",
    "app.js": "// fs.rmSync('data')\nconst rows = new Map()\nrows.delete('a')\nel.remove()\n",
    "run.sh": "# rm -rf data would be wrong here\necho \"rm is not used\"\npython3 app.py\n",
    "tests/test_store.py": "import os\n\ndef test_it(tmp_path):\n    os.remove(tmp_path / 'x')\n",
    "clean.ts": "import { rmSync } from 'node:fs'\nrmSync('data', { recursive: true })\n",
    "fe/package.json": json.dumps({"scripts": {"clean": "rm -rf data"}}),
    "sub/Makefile": "all:\n\t$(MAKE) wipe\n\nwipe:\n\trm -rf data\n",
    "notes.txt": "rm -rf data\n",
}
ASKS = ["sh clean.sh", "bash clean.sh", "./clean.sh", "bash -e clean.sh", "bash -o pipefail clean.sh", "source clean.sh", ". ./clean.sh",
        "bash < clean.sh", "cat clean.sh | bash", "sudo bash clean.sh", "timeout 5 ./clean.sh", "bash -c './clean.sh'",
        "python clean.py", "python3 -u clean.py --all", "PYTHONPATH=. python3 clean.py", "uv run clean.py", "python3 -m clean",
        "python3 -m tools", "echo hi && python3 clean.py", "cd tools && ./wipe.sh", "bash tools/wipe.sh", "bash calls.sh",
        "node clean.js", "node clean.mjs", "ruby clean.rb", "perl clean.pl", "python shell_out.py", "python shell_text.py",
        "python from_os.py", "bash reset.sh", "bash folded.sh", "bash code.sh", "make clean", "make all", "make -C . clean",
        "npm run clean", "yarn clean", "pnpm run clean", "npm run bundle", "bash /work/project/clean.sh",
        "./clean.sh>log.txt", "./clean.sh 2>&1", "bash<clean.sh", "cat clean.sh | bash -s", "make -j4 clean", "make -j$(nproc) clean",
        "make -C sub", "npm --prefix fe run clean", "npm run clean --prefix fe", "yarn --cwd fe clean", "pnpm --dir fe run clean",
        "sudo -u me ./clean.sh", "sudo -n ./clean.sh", "time -p bash clean.sh", "uv run -p python3.12 clean.py", "xargs -n 1 bash clean.sh", "uv run --with rich python clean.py", "uv run --frozen clean.py", "timeout -k 5 60 bash clean.sh",
        "npm run -s clean", "yarn -s clean", "npm run clean -- --dir out", "npm --filter fe run clean", "sudo -n make clean",
        "time -p npm run clean", "uv run -s clean.py", "uv run --env-file .env python clean.py", "make -Otarget clean",
        "uv run --with-requirements r.txt python clean.py", "timeout --signal KILL 5 bash clean.sh", "sudo --user me ./clean.sh",
        "npx tsx clean.ts", "npx ts-node clean.ts", "env A=1 ./clean.sh", "nice -n 5 python3 clean.py", "time ./clean.sh"]
QUIET = ["python app.py", "python other_rm.py", "node app.js", "bash run.sh", "make", "make build", "npm run build", "npm test", "cat clean.sh", "grep -c data clean.sh",
         "python missing.py", "python app.py clean.py", "ls tools", "git status", "cat notes.txt", "chmod +x clean.sh", "wc -l clean.py",
         # Checking, testing or formatting a file doesn't run it as a script.
         "pytest tests/test_store.py", "uv run pytest tests/test_store.py", "uv run --frozen pytest tests/test_store.py",
         "uv run ruff check clean.py", "uv run mypy clean.py", "npx eslint clean.js", "npx --yes prettier --check clean.js",
         "yarn eslint clean.js", "pnpm exec eslint ./clean.js", "timeout 60 pytest tests/test_store.py", "time cat ./clean.sh",
         "bash -n clean.sh", "node --check clean.js", "python3 -m py_compile clean.py", "python3 -m pytest tests/test_store.py",
         "make -n clean", "make -kn clean", "time -p cat clean.py", "sudo -n cat clean.py", "command -v ./clean.sh", "make --dry-run clean", "python3 app.py > clean.py"]


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    for name, text in FILES.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


# ── the card, through the real approval step ────────────────────────────────
@pytest.mark.parametrize("where, setting", [("bwrap", "auto"), ("docker", "docker"), ("host", "host"), ("host", "auto")])
@pytest.mark.parametrize("command", ["bash clean.sh", "python3 clean.py"])
def test_running_a_saved_delete_asks_in_the_sandbox_and_on_this_pc(monkeypatch, tmp_path, project, command, where, setting):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal(command), [], where=where, setting=setting)
    assert ran == [] and len(cards) == 1
    assert f"{command.split()[-1]} can delete or overwrite files (line " in cards[0]["reason"]
    assert cards[0]["grantable"] is False and cards[0]["persistable"] is False


@pytest.mark.parametrize("command", ASKS)
def test_every_way_of_running_it_asks(monkeypatch, tmp_path, project, command):
    monkeypatch.setattr(terminal, "to_host_path", lambda path, root="": path.replace("/work/project", str(project)) if path.startswith("/work") else None)
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal(command), [])
    assert ran == [] and len(cards) == 1, command


@pytest.mark.parametrize("command", QUIET)
def test_files_without_a_delete_and_files_only_read_do_not_ask(monkeypatch, tmp_path, project, command):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal(command), [])
    assert ran == [command] and cards == []


def test_allow_once_runs_it_and_the_next_run_asks_again(monkeypatch, tmp_path, project):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal("bash clean.sh", {"command": "bash clean.sh", "timeout": 5}), ["allow"])
    assert ran == ["bash clean.sh"] and len(cards) == 2


def test_an_earlier_answer_for_the_chat_does_not_cover_it(monkeypatch, tmp_path, project):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal(INSTALL, "bash clean.sh"), ["always"])
    assert ran == ["npm install"] and len(cards) == 2
    assert "doesn't cover" in cards[1]["reason"]


def test_always_allow_for_this_pc_does_not_cover_it(monkeypatch, tmp_path, project):
    from agent.lean.approvals import Scope, get_grant_store

    get_grant_store().add(Scope("terminal:host", "Run commands on this PC"))
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal("python3 app.py", "python3 clean.py"), [], where="host")
    assert ran == ["python3 app.py"] and len(cards) == 1


def test_autonomous_mode_holds_it(monkeypatch, tmp_path, project):
    ran, cards, held = _play(monkeypatch, tmp_path, _terminal("python3 app.py", "python3 clean.py"), [], mode="autonomous")
    assert ran == ["python3 app.py"] and cards == [] and len(held) == 1


def test_every_action_mode_names_the_file(monkeypatch, tmp_path, project):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal("bash clean.sh"), [], mode="always")
    assert ran == [] and cards[0]["reason"].startswith("clean.sh can delete") and cards[0]["grantable"] is False


def test_approvals_switched_off_stay_off(monkeypatch, tmp_path, project):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal("bash clean.sh"), [], mode="never")
    assert ran == ["bash clean.sh"] and cards == []


@pytest.mark.parametrize("command", [
    "cat > new.py <<'EOF'\nimport shutil\nshutil.rmtree('data')\nEOF\npython3 new.py",
    "cat > app.py <<'EOF'\nimport shutil\nshutil.rmtree('data')\nEOF\npython3 app.py",
])
def test_a_file_written_and_run_by_the_same_command_asks(monkeypatch, tmp_path, project, command):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal(command), [])
    assert ran == [] and "writes and then runs" in cards[0]["reason"]


def test_a_script_in_another_folder_is_found_from_the_call_s_folder(monkeypatch, tmp_path, project):
    ran, cards, _ = _play(monkeypatch, tmp_path, _terminal({"command": "bash wipe.sh", "cwd": "tools"}), [])
    assert ran == [] and len(cards) == 1


# ── reading files safely ────────────────────────────────────────────────────
def test_the_file_is_read_and_never_changed_or_run(project):
    before = {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}
    for command in ASKS:
        script_deletes.found(command, project)
    assert {p: p.read_bytes() for p in project.rglob("*") if p.is_file()} == before


def test_scripts_that_call_each_other_end(project):
    (project / "a.sh").write_text("./b.sh\n")
    (project / "b.sh").write_text("./a.sh\n")
    assert script_deletes.found("bash a.sh", project) == ""


def test_a_home_folder_of_nobody_is_no_error(project):
    assert script_deletes.found("cd ~nobody-here && ls", project) == ""
    assert script_deletes.found("cd ~nobody-here; bash clean.sh", project)


def test_a_compiled_program_is_not_read_as_text(project):
    (project / "tool").write_bytes(b"\x7fELF\0\0rm -rf data\n")
    assert script_deletes.found("./tool", project) == ""


def test_a_file_too_long_to_read_whole_asks(project, monkeypatch):
    monkeypatch.setattr(script_deletes, "_MAX_BYTES", 100)
    (project / "long.py").write_text("x = 1\n" * 100 + "import shutil; shutil.rmtree('data')\n")
    assert "too long to check" in script_deletes.found("python long.py", project)


def test_a_check_that_fails_asks(project, monkeypatch):
    def broken(*args):
        raise RuntimeError("no")

    monkeypatch.setattr(script_deletes, "found", broken)
    box = Toolbox(toolsets=["none"], session_id=uuid.uuid4().hex, project_root=str(project))
    assert "couldn't be checked" in box.script_delete("terminal", {"command": "bash run.sh"})


def test_a_very_long_line_is_checked_quickly(project):
    import time

    (project / "bundle.js").write_text("{exec(['subprocess',{rm:" * 60_000)
    started = time.monotonic()
    script_deletes.found("node bundle.js", project)
    assert time.monotonic() - started < 5


def test_makefiles_that_call_each_other_end_quickly(project):
    import time

    names = [f"t{n}" for n in range(30)]
    (project / "Makefile").write_text("".join(f"{n}:\n" + "".join(f"\t$(MAKE) {m}\n" for m in names) + "\n" for n in names))
    started = time.monotonic()
    assert script_deletes.found("make t0", project) == ""
    assert time.monotonic() - started < 5


def test_a_very_long_shell_script_asks_instead_of_holding_the_card_up(project):
    import time

    (project / "long.sh").write_text("echo 'one more line' | cat\n" * 80_000)
    started = time.monotonic()
    assert "too long to check" in script_deletes.found("bash long.sh", project)
    assert time.monotonic() - started < 5
