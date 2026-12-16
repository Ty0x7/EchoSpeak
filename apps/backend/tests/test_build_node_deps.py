"""build-linux.sh must reinstall node_modules when package-lock.json (or node/npm) changed."""
import os
import subprocess
import textwrap
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "desktop" / "scripts"


def _setup(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    npm = bin_dir / "npm"
    npm.write_text(textwrap.dedent(f"""\
        #!/bin/sh
        if [ "$1" = "--version" ]; then echo "${{FAKE_NPM_VERSION:-10.0.0}}"; exit 0; fi
        echo "npm $*" >> {log}
        mkdir -p "$2/node_modules"
        """))
    node = bin_dir / "node"
    node.write_text('#!/bin/sh\necho v22.0.0\n')
    for f in (npm, node):
        f.chmod(0o755)
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "package-lock.json").write_text('{"v":1}')
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    return proj, log, env


def _ensure(proj, env):
    cmd = f'source "{SCRIPTS}/node-deps.sh"; ensure_node_modules "{proj}"'
    subprocess.run(["bash", "-c", cmd], env=env, check=True, capture_output=True)


def _installs(log):
    return log.read_text().count("npm --prefix") if log.exists() else 0


def test_reuses_when_lock_unchanged(tmp_path):
    proj, log, env = _setup(tmp_path)
    _ensure(proj, env)
    _ensure(proj, env)
    assert _installs(log) == 1


def test_reinstalls_when_lock_changed(tmp_path):
    proj, log, env = _setup(tmp_path)
    _ensure(proj, env)
    (proj / "package-lock.json").write_text('{"v":2}')
    _ensure(proj, env)
    assert _installs(log) == 2


def test_reinstalls_when_stamp_missing(tmp_path):
    proj, log, env = _setup(tmp_path)
    (proj / "node_modules").mkdir()  # warm tree from before the stamp existed
    _ensure(proj, env)
    assert _installs(log) == 1


def test_reinstalls_when_npm_version_changed(tmp_path):
    proj, log, env = _setup(tmp_path)
    _ensure(proj, env)
    _ensure(proj, {**env, "FAKE_NPM_VERSION": "11.0.0"})
    assert _installs(log) == 2


def test_build_script_uses_helper_not_bare_dir_check():
    text = (SCRIPTS / "build-linux.sh").read_text()
    assert "|| npm --prefix" not in text
    assert text.count("ensure_node_modules") == 2
