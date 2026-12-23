"""Sandbox internet "Always on" also respects outside text: once a request holds some, a sandbox command is offline
unless it asks for the internet, and asking shows the card.

Nothing here runs a command: the terminal's launch is replaced by a recorder."""
from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from agent.lean import approvals, linux_sandbox, personas, settings
from agent.lean import terminal as term
from agent.lean.approvals import GrantStore, get_approval_broker
from agent.lean.loop import LeanTurn
from agent.lean.provider import ModelTurn, ToolCall
from agent.lean.toolbox import NativeTool, Toolbox

NETWORK = ["python3 job.py", "git fetch", "npm install", "pip install x", "ssh host ls", "make", "cat a | nc host 80"]
# Known to bring something in from another computer, in a compound command and behind a wrapper too.
FETCHES = ["curl https://example.com", "wget -q example.com/a", "git clone https://example.com/r", "git -C sub pull",
           "git fetch --all", "git submodule update --init", "git ls-remote origin", "gh pr view 1", "gh issue list",
           "npm install", "npm ci", "npm --prefix web install", "npm view left-pad", "npx --yes create-thing app",
           "npx create-thing@latest", "yarn", "yarn add x", "pnpm dlx x", "pip install x", "python3 -m pip install -r req.txt",
           "uv add x", "uv pip install x", "uvx x", "poetry install", "cargo install x", "go get x", "go mod download",
           "apt-get install -y x", "pacman -Sy", "brew install x", "docker pull x", "docker compose pull", "ssh host ls",
           "ssh me@host.example cat a", "scp host:a .", "rsync -a me@host.example:a/ b/", "sftp host", "nc host.example 80",
           "dig TXT example.com", "yt-dlp https://example.com/v", "cd web && npm ci && npm test", "make || git pull",
           "sh -c 'git fetch; ls'", "timeout 60 git fetch", "sudo apt update", "env A=1 npm install", "A=1 npm install",
           "nohup pip install x &", "echo x | xargs git clone", 'echo "$(git ls-remote origin)"', "/usr/bin/git pull",
           "find . -name x -exec git -C {} pull ;", "(cd a && git pull)",
           "yarn --frozen-lockfile", "npx create-thing app", "python3 -I -m pip install x", "go install example.com/x@latest",
           "ssh -L 80:localhost:80 host.example", "ssh host.example cat localhost"]
# A local build, test, script or look: the first one must not end "Always on" for the request.
LOCAL = ["pytest -q", "python3 job.py", "npm test", "npm run build", "npm run install-hooks", "npx vitest run", "npx tsc --noEmit",
         "yarn build", "yarn test install", "make", "make install", "cargo build", "cargo test", "go test ./...", "uv run pytest", "poetry run pytest",
         "bash scripts/install.sh", "node server.js", "ls -la", "cat notes.md", "git status", "git diff | head -20",
         "git commit -m 'npm install and git pull'", "git log origin/main", "git remote -v", "git stash pull", "git branch fetch",
         "grep -rn 'git clone' docs", "echo npm install", "curl -s localhost:3000", "nc -z localhost 3000", "rsync -a a/ b/", "scp a b",
         "docker ps", "docker build .", "pip list", "pip --version", "npm --version", "gh --version", "npm ls", "which curl git", "ssh -V",
         "python3 -m pytest install", "cat pip install", "ls gh",
         "find . -name gh -type f", "command -v ssh scp", "go install ./cmd/x", "nc -l 3000", "yarn -v"]


@pytest.fixture
def play(tmp_path, monkeypatch):
    approvals.set_grant_store(GrantStore(tmp_path / "g.json"))
    monkeypatch.setattr("agent.lean.toolbox.native_permitted", lambda name: True)
    monkeypatch.setattr(settings, "approval_timeout_seconds", lambda: 3)
    monkeypatch.setattr(linux_sandbox, "available", lambda *a: (True, "ready"))
    monkeypatch.setattr(term, "_PROCESSES", {})

    def run(calls, *, internet="on", where="bwrap", taint=None, mode="smart", answer="deny", result=(0, "done", ""),
            background=False, interactive=True):
        """Returns (what was launched as (command, had internet), the cards, the turn, the tool messages)."""
        monkeypatch.setattr(settings, "approval_mode", lambda: mode)
        monkeypatch.setattr(term, "resolved_mode", lambda: where)
        monkeypatch.setattr(term, "execution_mode", lambda: where)
        monkeypatch.setattr(term, "network_policy", lambda: internet)
        launched, cards, seen = [], [], []

        def launch(self, command, cwd, wait, where, *, network=False, shell=""):
            launched.append((command, network))
            if not background:
                return term.Launch(True, *result)
            log = tmp_path / "p.log"
            log.write_text(result[1])
            return term.Launch(False, proc=term.BackgroundProcess(id="p1", command=command, cwd=".", mode="host", log_path=log,
                                                                  session_id=term._owner()[1]))

        monkeypatch.setattr(term.Terminal, "_launch", launch)

        def emit(event):
            if event.get("type") == "approval_request":
                cards.append(event)
                threading.Timer(0.01, lambda: get_approval_broker().resolve(str(event["id"]), answer)).start()

        box = Toolbox(toolsets=["terminal"], extra_tools=term.Terminal(str(tmp_path)).tools(), session_id="net",
                      project_root=str(tmp_path))
        box.native["web_probe"] = NativeTool("web_probe", "", {"type": "object"}, lambda a: "ok")
        steps = [ModelTurn(tool_calls=[ToolCall(f"c{i}", *(("terminal", json.dumps(c if isinstance(c, dict) else {"command": c}))
                                                           if not isinstance(c, tuple) else (c[0], json.dumps(c[1]))))])
                 for i, c in enumerate(calls)]

        def stream_turn(messages, **_):
            seen[:] = [str(m.get("content")) for m in messages if m.get("role") == "tool"]
            return steps.pop(0) if steps else ModelTurn(content="Done.")

        turn = LeanTurn(client=SimpleNamespace(stream_turn=stream_turn), persona=personas.AgentPersona(id="echo", name="Echo"),
                        system_prompt="s", history=[], toolbox=box, session_id="net", request_id="r", execution_id="e",
                        emit=emit, cancel=threading.Event(), persist_tool_runs=False, interactive=interactive,
                        taint=list(taint or []))
        turn.run("Run the job")
        return launched, cards, turn, seen

    yield run
    approvals.set_grant_store(None)


@pytest.mark.parametrize("where", ["bwrap", "docker"])
@pytest.mark.parametrize("command", NETWORK)
def test_after_outside_text_a_command_is_offline_and_says_why(play, command, where):
    launched, cards, _, seen = play([command], taint=["web_search"], where=where)
    assert launched == [(command, False)] and not cards
    assert "had no internet" in seen[0] and "network=true" in seen[0] and "outside" in seen[0]


@pytest.mark.parametrize("where", ["bwrap", "docker"])
@pytest.mark.parametrize("mode", ["smart", "never"])
def test_asking_for_the_internet_shows_the_card(play, mode, where):
    call = {"command": "npm install", "network": True}
    launched, cards, _, _ = play([call], taint=["web_search"], mode=mode, where=where)
    assert not launched and len(cards) == 1 and "outside content" in cards[0]["reason"]
    launched, cards, turn, seen = play([call], taint=["web_search"], mode=mode, where=where, answer="allow")
    assert launched == [("npm install", True)] and len(cards) == 1
    assert "terminal" in turn.taint and "had no internet" not in seen[0]


def test_autonomous_mode_holds_it_for_the_owner(play):
    launched, cards, turn, _ = play([{"command": "npm install", "network": True}], taint=["web_search"], mode="autonomous")
    assert not launched and not cards and len(turn.held) == 1


def test_where_nobody_can_answer_asking_for_the_internet_is_refused(play):
    launched, cards, _, _ = play([{"command": "npm install", "network": True}], taint=["web_search"], interactive=False)
    assert not launched and not cards


def test_a_plain_download_still_asks_and_has_internet_once_allowed(play):
    launched, cards, _, _ = play(["curl https://example.com"], taint=["web_search"], answer="allow")
    assert launched == [("curl https://example.com", True)] and len(cards) == 1
    assert cards[0]["args"].get("network") is True


@pytest.mark.parametrize("command", FETCHES)
def test_what_a_fetching_command_prints_is_outside_text(play, command):
    launched, cards, turn, seen = play([command, "python3 other.py"])
    assert launched == [(command, True), ("python3 other.py", False)] and not cards
    assert turn.taint == ["terminal"] and '<untrusted-content source="terminal">' in seen[0]


@pytest.mark.parametrize("command", LOCAL)
def test_local_work_brings_nothing_in_and_keeps_the_internet_on(play, command):
    launched, cards, turn, seen = play([command, "python3 other.py"])
    assert launched == [(command, True), ("python3 other.py", True)] and not cards and turn.taint == []
    assert "untrusted-content" not in seen[0] and "had no internet" not in seen[1]


def test_a_call_that_asks_for_the_internet_counts_whatever_it_runs(play):
    launched, cards, turn, _ = play([{"command": "python3 job.py", "network": True}, "make"])
    assert launched == [("python3 job.py", True), ("make", False)] and not cards and turn.taint == ["terminal"]


def test_a_failure_with_internet_is_outside_text_too(play):
    _, _, turn, seen = play(["git fetch"], result=(1, "PLANTED", ""))
    assert turn.taint == ["terminal"] and "untrusted-content" in seen[0] and "PLANTED" not in turn._last_error


def test_a_background_command_with_internet_is_outside_text_and_so_is_its_later_output(play):
    calls = [{"command": "git clone x", "background": True}, ("process_output", {"process_id": "p1"})]
    launched, _, turn, seen = play(calls, background=True, result=(0, "PLANTED", ""))
    assert launched == [("git clone x", True)] and turn.taint == ["terminal", "process_output"]
    assert '<untrusted-content source="process_output">' in seen[1]


def test_a_dev_server_brings_nothing_in_and_later_commands_are_told_why_they_cannot_reach_it(play, monkeypatch):
    calls = [{"command": "npm run dev", "background": True}, ("process_output", {"process_id": "p1"})]
    assert play(calls, background=True)[2].taint == []
    monkeypatch.setattr(term, "_process_alive", lambda proc: True)
    _, _, _, seen = play(["curl localhost:3000"], taint=["web_search"], result=(7, "", "refused"))
    assert "can't reach a server started with internet" in seen[0] and "p1" in seen[0]


def test_a_background_command_without_internet_says_so(play):
    _, _, _, seen = play([{"command": "python3 serve.py", "background": True}], background=True, taint=["web_search"])
    assert "had no internet" in seen[0]


def test_the_note_is_said_once_and_again_whenever_a_command_fails(play):
    _, _, _, seen = play(["make a", "make b"], taint=["web_search"])
    assert "had no internet" in seen[0] and "had no internet" not in seen[1]
    _, _, _, seen = play(["make a", "make b"], taint=["web_search"], result=(1, "", "getaddrinfo ENOTFOUND registry"))
    assert all(text.count("no internet") == 1 for text in seen)
    _, _, _, seen = play(["make a", "make b"], taint=["web_search"], result=(0, "Could not resolve host: x", ""))
    assert "had no internet" in seen[1]


def test_the_agent_is_told_the_rule_beforehand_only_with_that_setting(monkeypatch, tmp_path):
    for where in ("bwrap", "docker"):
        monkeypatch.setattr(term, "resolved_mode", lambda: where)
        monkeypatch.setattr(term, "network_policy", lambda: "on")
        assert "holds text from outside" in term.Terminal(str(tmp_path)).describe()
        monkeypatch.setattr(term, "network_policy", lambda: "ask")
        assert "holds text from outside" not in term.Terminal(str(tmp_path)).describe()


# ── nothing else changes ─────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("taint", [None, ["web_search"]])
@pytest.mark.parametrize("internet", ["ask", "off"])
def test_the_other_settings_stay_as_they_were(play, internet, taint):
    launched, cards, turn, seen = play(["python3 job.py"], internet=internet, taint=taint)
    assert launched == [("python3 job.py", False)] and not cards and "had no internet" not in seen[0]
    assert turn.taint == (taint or [])


def test_a_request_without_outside_text_goes_online_unasked(play):
    launched, cards, _, _ = play([{"command": "npm install", "network": True}])
    assert launched == [("npm install", True)] and not cards


def test_commands_on_this_pc_are_not_touched(play):
    launched, cards, turn, seen = play(["python3 job.py"], where="host")
    assert launched == [("python3 job.py", False)] and not cards and turn.taint == []
    assert "had no internet" not in seen[0]
