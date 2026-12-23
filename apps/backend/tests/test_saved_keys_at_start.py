"""A backend that starts fresh has its saved keys, whichever module is loaded first."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]


def _fresh(code: str, data: Path) -> str:
    env = {**os.environ, "ECHOSPEAK_DATA_DIR": str(data), "HOME": str(data / "home"), "ECHOSPEAK_CREDENTIAL_KEYFILE": "1",
           "ECHOSPEAK_TESTING": "1", "PYTHONPATH": str(BACKEND)}
    env.pop("DBUS_SESSION_BUS_ADDRESS", None)
    env.pop("GITHUB_TOKEN", None)
    done = subprocess.run([sys.executable, "-c", code], env=env, cwd=BACKEND, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    return done.stdout


# The desktop app and uvicorn load api.server first; connections load the key store first.
@pytest.mark.parametrize("first", ["api.server", "agent.credential_broker", "agent.connection_lifecycle", "config"])
def test_saved_keys_are_in_use_right_after_start(tmp_path, first):
    (tmp_path / "home").mkdir()
    _fresh("from config import write_runtime_override_payload as save\n"
           "save({'github_token': 'ghp_saved', 'privacy_mode': 'offline'})", tmp_path)
    assert "ghp_saved" not in (tmp_path / "settings.json").read_text()   # it really comes from the key store
    out = _fresh(f"import {first}\nfrom config import config\n"
                 "print('KEY', getattr(config, 'github_token', None), 'PRIVACY', config.privacy_mode)", tmp_path)
    assert "KEY ghp_saved PRIVACY offline" in out
