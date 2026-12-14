"""Gate for the Rule of Two proof (A1 item 8, campaign c1): after outside content, an outward action always asks.

Builds RuleOfTwo.lean with the pinned toolchain, checks both theorems and the negative control and their axioms,
replays the module through the kernel, then compares all 1,344 Lean decisions with production
`agent.lean.policy.evaluate`. The helper predicates evaluate calls are set from each vector (the model abstracts
them): contains_secret by a stored value in the arguments, blocked_in_command, secret_paths_in_command,
_plain_read and the terminal's resolved mode by stubs.
    ECHOSPEAK_LEAN4_ROOT=/path/to/lean-4.36.0-linux python3 tools/formal/check_rule_of_two.py
"""
from __future__ import annotations

import itertools
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ALLOWED_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
OBLIGATIONS = {"taintedOutwardNeverAllowed", "taintedOutwardUnattendedDenied", "brokenFails"}
KINDS = ("reminderTask", "command", "mediaCloud", "screen", "mcpAction", "external", "internal")
TAINTS = ("none", "screenOnly", "outside")
SECRET = "S3CR3T-VALUE-FOR-THE-CHECK"


def vectors():
    b = (False, True)
    return itertools.product(b, KINDS, b, b, b, b, TAINTS, b)


def production(policy):
    """evaluate(vector) -> action name, with the helper predicates set from the vector."""
    import agent.app_launcher as launcher
    import agent.lean.secret_files as secret_files
    import agent.lean.terminal as terminal

    state = {}
    launcher.blocked_in_command = lambda command: ("app", "Blocked app") if state["blocked"] else ("", None)
    secret_files.secret_paths_in_command = lambda command, **_: [".env"] if state["secretPath"] else []
    policy._plain_read = lambda command: state["plainRead"]
    terminal.resolved_mode = lambda: "sandbox"
    screen_source = sorted(policy.SCREEN_SOURCES)[0]
    external = sorted(n for n in policy.EXTERNAL_ACTIONS if n not in policy.SCREEN_CONTROL)[0]

    def run(secret, kind, blocked, secret_path, plain_read, network, taint, interactive):
        state.update(blocked=blocked, secretPath=secret_path, plainRead=plain_read)
        entry = None
        name, args = {
            "reminderTask": ("set_reminder", {"task": "run the report", "when": "tomorrow 9:00"}),
            "command": ("terminal", {"command": "echo hello", "network": network}),
            "mediaCloud": ("create_media", {"provider": "cloud-provider", "prompt": "a cat"}),
            "screen": ("computer_action", {"action": "click", "x": 1, "y": 1}),
            "mcpAction": ("mcp_example_create_ticket", {"title": "x"}),
            "external": (external, {"to": "someone@example.com", "text": "hi"}),
            "internal": ("file_read", {"path": "notes.md"}),
        }[kind]
        if kind == "mcpAction":
            entry = SimpleNamespace(origin="mcp", is_action=True)
        if secret:
            args = {**args, "extra": SECRET}
        tainted = {"none": None, "screenOnly": [screen_source], "outside": ["web_fetch"]}[taint]
        return policy.evaluate(name, args, entry=entry, tainted_by=tainted, interactive=interactive,
                               secrets=[SECRET]).action

    return run, external


def compare(expected, actual):
    count = 0
    for vector, verdict in zip(vectors(), expected, strict=True):
        got = actual(*vector)
        if got != verdict:
            raise ValueError(f"production policy.evaluate differs from the Lean model on {vector!r}: {got} vs {verdict}")
        count += 1
    return count


def execute(argv, env, cwd=HERE):
    return subprocess.run(argv, cwd=cwd, env=env, check=True, capture_output=True, text=True, timeout=180).stdout


def main():
    toolchain = Path(os.environ.get("ECHOSPEAK_LEAN4_ROOT", ""))
    if not toolchain.is_absolute() or not (toolchain / "bin/lake").is_file():
        raise ValueError("Set ECHOSPEAK_LEAN4_ROOT to the pinned Lean 4 distribution.")
    pin = (HERE / "lean-toolchain").read_text().strip().split(":v")[1]
    binary = toolchain / "bin"
    env = {"PATH": f"{binary}:/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp")}
    version = execute([str(binary / "lean"), "--version"], env)
    if f"version {pin}," not in version:
        raise ValueError(f"Expected Lean {pin}.")
    execute([str(binary / "lake"), "build", "RuleOfTwo"], env)
    env["LEAN_PATH"] = str(HERE / ".lake" / "build" / "lib" / "lean")
    probe = HERE / ".lake" / "RuleOfTwoAxioms.lean"
    probe.write_text("import RuleOfTwo\n" + "".join(f"#print axioms EchoSpeak.RuleOfTwo.{n}\n" for n in sorted(OBLIGATIONS)))
    output = execute([str(binary / "lean"), "-DwarningAsError=true", str(probe)], env)
    checked = dict(re.findall(r"'EchoSpeak\.RuleOfTwo\.(\w+)' depends on axioms: \[([^\]]*)\]", output))
    for name in re.findall(r"'EchoSpeak\.RuleOfTwo\.(\w+)' does not depend on any axioms", output):
        checked[name] = ""
    if set(checked) != OBLIGATIONS or any(set(filter(None, (a.strip() for a in row.split(",")))) - ALLOWED_AXIOMS
                                          for row in checked.values()):
        raise ValueError("Missing proof obligation or unapproved axioms")
    execute([str(binary / "lake"), "env", "leanchecker", "--fresh", "RuleOfTwo"], env)
    expected = json.loads(execute([str(binary / "lake"), "env", "lean", "--run", "RuleOfTwoVectors.lean"], env))
    sys.path.insert(0, str(HERE.parents[1] / "apps" / "backend"))
    from agent.lean import policy

    run, external = production(policy)
    count = compare(expected, run)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=HERE, capture_output=True, text=True).stdout.strip()
    print(version.strip())
    print(output.strip())
    print(f"Kernel replay passed. {count} Python/Lean decisions matched on {commit} (external action: {external}).")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        print((exc.stdout or "") + (exc.stderr or ""), file=sys.stderr)
        raise SystemExit(1) from None
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(str(exc)) from None
