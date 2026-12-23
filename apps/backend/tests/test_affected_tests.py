"""Unit proofs for tools/testsel (affected-test selection, item A of the 16 Dec 2026 speed design).

A tiny fixture git repo is built in a temp dir, a map is traced on it with the real pytest plugin, and the selector
is asked what to run after small changes. Unknown always means ALL; the sealed full suite is never replaced.
"""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TESTSEL = Path(__file__).resolve().parents[3] / "tools" / "testsel"
sys.path.insert(0, str(TESTSEL))
import affected  # noqa: E402
import trace_plugin  # noqa: E402

FILES = {
    "pytest.ini": "[pytest]\ntestpaths = tests\npythonpath = .\naddopts = -p no:cacheprovider\n",
    "app/__init__.py": "",
    "app/mod.py": "def f():\n    return 1\n",
    "app/other.py": "def g():\n    return 2\n",
    "data/config.txt": "alpha\n",
    "docs/notes.md": "not read by any test\n",
    "tests/test_exec.py": "from app.mod import f\n\n\ndef test_f():\n    assert f() == 1\n",
    "tests/test_other.py": "from app.other import g\n\n\ndef test_g():\n    assert g() == 2\n",
    "tests/test_data.py": ("from pathlib import Path\n\n\ndef test_data():\n"
                           "    assert Path('data/config.txt').read_text().strip()\n"),
    "tests/test_sub.py": ("import subprocess\nimport sys\n\n\ndef test_sub():\n"
                          "    subprocess.run([sys.executable, '-c', 'pass'], check=True)\n"),
}


def run(repo, *cmd, env=None):
    return subprocess.run(cmd, cwd=repo, capture_output=True, text=True, check=True, env=env).stdout


def commit(repo, msg):
    run(repo, "git", "add", "-A")
    run(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", msg)
    return run(repo, "git", "rev-parse", "HEAD").strip()


def write(repo, rel, text):
    p = Path(repo) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


@pytest.fixture(scope="module")
def traced_repo(tmp_path_factory):
    repo = tmp_path_factory.mktemp("fx") / "repo"
    repo.mkdir()
    run(repo, "git", "init", "-q")
    for rel, text in FILES.items():
        write(repo, rel, text)
    (repo / ".gitignore").write_text(".test-state/\n__pycache__/\n")
    commit(repo, "base")
    import os
    env = {**os.environ, "PYTHONPATH": str(TESTSEL), "ECHOSPEAK_TESTING": "1"}
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "trace_plugin"], cwd=repo, env=env,
                   capture_output=True, text=True, check=True)
    return repo


@pytest.fixture
def repo(traced_repo, tmp_path):
    dst = tmp_path / "repo"
    shutil.copytree(traced_repo, dst)
    return dst


def pick(repo, mutate, msg="change"):
    base = run(repo, "git", "rev-parse", "HEAD").strip()
    mutate(repo)
    head = commit(repo, msg)
    return affected.select(repo, base, head, suites=(".",), env_hash_fn=lambda s: trace_plugin.env_hash())


def test_map_records_what_each_test_file_touched(traced_repo):
    import json
    m = json.loads(next((traced_repo / ".test-state" / "testmap").glob("*.json")).read_text())
    t = m["tests"]
    assert "app/mod.py" in t["tests/test_exec.py"]["executed"]
    assert "app/mod.py" not in t["tests/test_other.py"]["executed"]
    assert t["tests/test_sub.py"]["subprocess"] is True and t["tests/test_exec.py"]["subprocess"] is False


# Proof 1: a test that only open()s a data file is selected when that file changes.
def test_proof1_a_file_the_test_only_opens_selects_that_test(repo):
    why_all, picks = pick(repo, lambda r: write(r, "data/config.txt", "beta\n"))
    assert why_all is None
    assert "tests/test_data.py" in picks and picks["tests/test_data.py"][0].startswith("opened: data/config.txt")
    assert "tests/test_other.py" not in picks and "tests/test_exec.py" not in picks


# Proof 2: a test that starts a subprocess is always selected.
def test_proof2_a_subprocess_test_is_always_selected(repo):
    why_all, picks = pick(repo, lambda r: write(r, "app/mod.py", "def f():\n    return 1  # edit\n"))
    assert why_all is None
    assert "tests/test_sub.py" in picks and "subprocess" in picks["tests/test_sub.py"][0]
    assert "tests/test_exec.py" in picks and "tests/test_other.py" not in picks


# Proof 3: a changed file absent from the map gives ALL.
def test_proof3_a_changed_file_in_no_trace_gives_all(repo):
    why_all, picks = pick(repo, lambda r: write(r, "docs/notes.md", "edited\n"))
    assert why_all and "no test's trace" in why_all and picks == {}
    why_all, _ = pick(repo, lambda r: write(r, "app/brand_new.py", "x = 1\n"))
    assert why_all and "no test's trace" in why_all


# Proof 4: a missing or stale map gives ALL.
def test_proof4_missing_or_stale_map_gives_all(repo):
    shutil.rmtree(repo / ".test-state")
    why_all, _ = pick(repo, lambda r: write(r, "app/mod.py", "def f():\n    return 1  # a\n"))
    assert why_all and "no trace map" in why_all


def test_proof4b_stale_map_and_changed_venv_give_all(traced_repo, tmp_path):
    repo = tmp_path / "repo"
    shutil.copytree(traced_repo, repo)
    for i in range(affected.MAX_STALE + 1):
        write(repo, "docs/log.md", f"{i}\n")
        commit(repo, f"c{i}")
    base = run(repo, "git", "rev-parse", "HEAD").strip()
    write(repo, "app/mod.py", "def f():\n    return 1  # b\n")
    head = commit(repo, "x")
    why_all, _ = affected.select(repo, base, head, suites=(".",), env_hash_fn=lambda s: trace_plugin.env_hash())
    assert why_all and "commits behind" in why_all
    mapped = run(repo, "git", "rev-list", "--max-parents=0", "HEAD").strip()
    why_all, _ = affected.select(repo, mapped, head, suites=(".",), env_hash_fn=lambda s: "other-venv")
    assert why_all and "venv hash" in why_all


# Proof 5: a conftest.py change (or any test-runner config / test helper) gives ALL.
def test_proof5_conftest_change_gives_all(repo):
    why_all, _ = pick(repo, lambda r: write(r, "tests/conftest.py", "import pytest\n"))
    assert why_all and "conftest.py" in why_all


def test_a_helper_py_under_tests_gives_all(repo):
    why_all, _ = pick(repo, lambda r: write(r, "tests/helpers.py", "X = 1\n"))
    assert why_all and "test helper" in why_all


def test_cli_prints_every_test_with_a_reason_and_all_when_unknown(repo, capsys):
    base = run(repo, "git", "rev-parse", "HEAD").strip()
    write(repo, "docs/notes.md", "edited\n")
    commit(repo, "doc")
    assert affected.main([f"{base}..HEAD", "--repo", str(repo), "--suites", "."]) == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 4 and all("\tALL: " in line for line in out)
