"""The lab tooling in tools/lab/ (sweep item S-INF-09): sealed lab, evidence copy check, heavy-job lock, sealed suite.

Every test works in temporary folders: a temporary HOME with planted files, temporary evidence copies, a temporary
lock folder. Nothing here reads or writes the real home, the real lock or the second disk.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

LAB = Path(__file__).resolve().parents[3] / "tools" / "lab"

# The privacy boundary of sealed_lab.sh, relative to HOME. The script may cover more, never fewer.
COVERED = [
    ".local/share/echospeak",
    ".local/share/ai.echospeak.desktop",
    ".config/echospeak",
    ".local/share/EchoSpeak",
    ".echospeak",
    ".claude/projects",
    ".claude/todos",
    ".claude/shell-snapshots",
    ".codex/sessions",
    ".codex/archived_sessions",
    "Desktop",
    ".claude/skills",
    ".codex/skills",
    ".agents",
]


def _can_seal() -> bool:
    if not sys.platform.startswith("linux"):
        return False
    if not all(shutil.which(b) for b in ("unshare", "ip", "curl", "python3")):
        return False
    try:
        probe = subprocess.run(["unshare", "-r", "-n", "-m", "true"], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0


needs_namespaces = pytest.mark.skipif(not _can_seal(), reason="needs Linux user, network and mount namespaces")


def _env(home: Path, **extra: str) -> dict[str, str]:
    # The scripts call `python3` (the stand-ins). With a temporary HOME, a version-manager shim first on PATH (e.g.
    # mise) can't find its installs and tries to download Python, which the sealed lab can't reach. Put this
    # interpreter first on PATH so the tests don't depend on which python3 the caller's PATH finds.
    pybin = home.parent / f".{home.name}-python3"
    pybin.mkdir(parents=True, exist_ok=True)
    link = pybin / "python3"
    if not link.exists():
        link.symlink_to(os.path.realpath(sys.executable))
    env = {"PATH": f"{pybin}:{os.environ.get('PATH', '/usr/bin:/bin')}", "HOME": str(home), "LC_ALL": "C"}
    env.update(extra)
    return env


# (a) sealed_lab.sh covers every private folder ----------------------------------------------------------------------


@needs_namespaces
def test_sealed_lab_covers_every_private_folder(tmp_path: Path) -> None:
    home = tmp_path / "home"
    for rel in COVERED + ["notes"]:  # notes/ is not private: it shows that the listing inside the lab sees files
        (home / rel).mkdir(parents=True)
        (home / rel / "planted.txt").write_text("private\n")
    out = tmp_path / "out"
    lister = 'for d in "$@"; do printf "%s %s\\n" "$(ls -A "$HOME/$d" | wc -l)" "$d"; done'
    proc = subprocess.run(
        ["bash", str(LAB / "sealed_lab.sh"), str(out), "--", "bash", "-c", lister, "lister", *COVERED, "notes"],
        env=_env(home), capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "sealed: loopback private" in proc.stdout
    counts = {}
    for line in proc.stdout.splitlines():
        parts = line.split(" ", 1)
        if len(parts) == 2 and parts[0].isdigit():
            counts[parts[1]] = int(parts[0])
    for rel in COVERED:
        assert counts.get(rel) == 0, f"{rel} is visible inside the sealed lab: {proc.stdout}"
    assert counts.get("notes") == 1
    # Covering is a mount inside the lab only: the planted files are still there outside it.
    for rel in COVERED:
        assert (home / rel / "planted.txt").read_text() == "private\n"
    assert "stand-in 8081: 0 requests" in (out / "standin-summary.txt").read_text()


# (b) evidence-sync.sh reports a differing file -----------------------------------------------------------------------


def _evidence(tmp_path: Path) -> tuple[Path, Path]:
    a, b = tmp_path / "campaign-x", tmp_path / "copy-b"
    for root in (a, b):
        (root / "sub").mkdir(parents=True)
        (root / "one.txt").write_text("one\n")
        (root / "sub" / "two.txt").write_text("two\n")
    return a, b


def _sync(a: Path, b: Path, home: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    env = _env(home, EVIDENCE_B=str(b), EVIDENCE_SKIP_MOUNT_CHECK="1", **extra)
    return subprocess.run(["bash", str(LAB / "evidence-sync.sh"), str(a)], env=env,
                          capture_output=True, text=True, timeout=60)


def test_evidence_sync_reports_a_differing_file_and_exits_1(tmp_path: Path) -> None:
    a, b = _evidence(tmp_path)
    (b / "sub" / "two.txt").write_text("changed on the second disk\n")
    proc = _sync(a, b, tmp_path, EVIDENCE_VERIFY_ONLY="1")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "content differs: 1" in proc.stdout
    report = (a / "EVIDENCE-CHECK.txt").read_text()
    assert "RESULT: MISMATCH" in report
    assert "Different content:\n./sub/two.txt" in report
    assert (b / "sub" / "two.txt").read_text() == "changed on the second disk\n"  # verify-only copies nothing


def test_evidence_sync_exits_0_when_the_copies_match(tmp_path: Path) -> None:
    a, b = _evidence(tmp_path)
    proc = _sync(a, b, tmp_path, EVIDENCE_VERIFY_ONLY="1")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "RESULT: every file in A exists in B with the same sha256." in proc.stdout


def test_evidence_sync_repairs_b_and_never_deletes(tmp_path: Path) -> None:
    a, b = _evidence(tmp_path)
    (b / "sub" / "two.txt").write_text("stale\n")
    (b / "only-in-b.txt").write_text("kept\n")
    proc = _sync(a, b, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (b / "sub" / "two.txt").read_text() == "two\n"
    assert (b / "only-in-b.txt").read_text() == "kept\n"
    assert "extra in B (kept, never deleted): 1" in proc.stdout


def test_evidence_sync_still_requires_the_mount_by_default(tmp_path: Path) -> None:
    a, b = _evidence(tmp_path)
    not_a_mount = tmp_path / "storage"
    not_a_mount.mkdir()
    env = _env(tmp_path, EVIDENCE_B=str(b), EVIDENCE_B_MOUNT=str(not_a_mount))
    proc = subprocess.run(["bash", str(LAB / "evidence-sync.sh"), str(a)], env=env,
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 2
    assert "is not mounted" in proc.stdout


# (c) heavy.sh: one heavy job at a time --------------------------------------------------------------------------------


def test_heavy_refuses_a_second_job_while_the_lock_is_held(tmp_path: Path) -> None:
    hj = tmp_path / "hj"
    hj.mkdir()
    lock = hj / "heavy-job.lock"
    holder = subprocess.Popen(["flock", str(lock), "sleep", "60"])
    try:
        for _ in range(100):
            if subprocess.run(["flock", "-n", str(lock), "true"]).returncode != 0:
                break
            time.sleep(0.05)
        else:
            pytest.fail("the holder never took the lock")
        env = _env(tmp_path, HJ_DIR=str(hj), HJ_EVENTS=str(tmp_path / "events.log"),
                   HJ_MAX_WAIT_MIN="0", HJ_LOCK_POLL_S="0")
        marker = tmp_path / "second-job-ran"
        proc = subprocess.run(
            ["bash", str(LAB / "heavy.sh"), "run", "suite", "second", str(tmp_path / "second.log"),
             "--", "touch", str(marker)],
            env=env, capture_output=True, text=True, timeout=60,
        )
        assert proc.returncode == 76, proc.stdout + proc.stderr
        assert not marker.exists()
        assert "GAVE-UP second" in (tmp_path / "events.log").read_text()
        status = subprocess.run(["bash", str(LAB / "heavy.sh"), "status"], env=env,
                                capture_output=True, text=True, timeout=30)
        assert "lock HELD" in status.stdout
    finally:
        holder.kill()
        holder.wait()


# run-sealed-suite.sh: a suite in general form ------------------------------------------------------------------------


@needs_namespaces
def test_run_sealed_suite_reports_each_suite(tmp_path: Path) -> None:
    wt = tmp_path / "worktree"
    (wt / "apps" / "backend" / "tests").mkdir(parents=True)
    (wt / "apps" / "terminal" / "tests").mkdir(parents=True)
    (wt / "apps" / "backend" / "tests" / "test_ok.py").write_text("def test_ok():\n    assert True\n")
    (wt / "apps" / "terminal" / "tests" / "test_bad.py").write_text("def test_bad():\n    assert False\n")
    out = tmp_path / "suite-out"
    env = _env(tmp_path / "home", ECHO_BACKEND_PY=sys.executable, ECHO_TERMINAL_PY=sys.executable)
    (tmp_path / "home").mkdir()
    proc = subprocess.run(["bash", str(LAB / "run-sealed-suite.sh"), str(wt), str(out)], env=env,
                          capture_output=True, text=True, timeout=180)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert (out / "result.txt").read_text().strip() == "backend=0 terminal=1"
    assert "1 passed" in (out / "backend-pytest.txt").read_text()
    assert "1 failed" in (out / "terminal-pytest.txt").read_text()
    assert "stand-in 8081: 0 requests" in (out / "backend" / "standin-summary.txt").read_text()


# Review round 1 (15 Dec) -------------------------------------------------------------------------------------------


def test_evidence_sync_refuses_a_second_copy_that_is_the_first(tmp_path: Path) -> None:
    a, _ = _evidence(tmp_path)
    proc = _sync(a, a, tmp_path)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "copy B is the same folder as A" in proc.stdout
    link = tmp_path / "alias"
    link.symlink_to(a)
    proc = _sync(a, link, tmp_path)
    assert proc.returncode == 2, proc.stdout + proc.stderr


def test_evidence_sync_says_when_the_mount_check_was_skipped(tmp_path: Path) -> None:
    a, b = _evidence(tmp_path)
    proc = _sync(a, b, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "mount check SKIPPED" in (a / "EVIDENCE-CHECK.txt").read_text()


@needs_namespaces
def test_run_sealed_suite_fails_when_a_test_reaches_a_model_port(tmp_path: Path) -> None:
    wt = tmp_path / "worktree"
    (wt / "apps" / "backend" / "tests").mkdir(parents=True)
    (wt / "apps" / "terminal" / "tests").mkdir(parents=True)
    (wt / "apps" / "backend" / "tests" / "test_reach.py").write_text(
        "import urllib.request\n"
        "def test_reach():\n"
        "    try:\n"
        "        urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=5).read()\n"
        "    except Exception:\n"
        "        pass\n")
    (wt / "apps" / "terminal" / "tests" / "test_ok.py").write_text("def test_ok():\n    assert True\n")
    out = tmp_path / "suite-out"
    (tmp_path / "home").mkdir()
    env = _env(tmp_path / "home", ECHO_BACKEND_PY=sys.executable, ECHO_TERMINAL_PY=sys.executable)
    proc = subprocess.run(["bash", str(LAB / "run-sealed-suite.sh"), str(wt), str(out)], env=env,
                          capture_output=True, text=True, timeout=180)
    assert "1 passed" in (out / "backend-pytest.txt").read_text()
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert "model-port requests: 1" in (out / "standins.txt").read_text()


def test_a_malformed_stand_in_summary_fails_the_suite(tmp_path: Path) -> None:
    # Review round 2: a summary line without a number ("stand-in 9999:  requests", from a missing log) counted as 0.
    out = tmp_path / "out"
    for lab in ("backend", "terminal"):
        (out / lab).mkdir(parents=True)
        (out / lab / "standin-summary.txt").write_text(
            "stand-in 8080: 0 requests\nstand-in 8081: 0 requests\nstand-in 11434: 0 requests\n")
    ok = subprocess.run(["bash", str(LAB / "run-sealed-suite.sh"), "--check-standins", str(out)],
                        capture_output=True, text=True, timeout=30)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    (out / "terminal" / "standin-summary.txt").write_text(
        "stand-in 8080: 0 requests\nstand-in 8081:  requests\nstand-in 11434: 0 requests\n")
    bad = subprocess.run(["bash", str(LAB / "run-sealed-suite.sh"), "--check-standins", str(out)],
                         capture_output=True, text=True, timeout=30)
    assert bad.returncode != 0, bad.stdout + bad.stderr
    assert "stand-in summary incomplete: terminal" in (out / "standins.txt").read_text()
