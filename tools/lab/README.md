# Lab tooling

The scripts that keep heavy jobs, labs and evidence safe on the 16 GB workstation. Until now each campaign kept its
own copy in its evidence folder (campaign c1: `echo-labs/evidence/campaign-2026-12-c1/tools/`). This folder is the
one copy every session uses. `apps/backend/tests/test_lab_tools.py` tests it (sweep item S-INF-09).

| File | What it does |
|---|---|
| `heavy.sh` | One heavy job at a time on the whole machine (a `flock` on `~/.cache/echo/heavy-job.lock`), a memory bar per kind of job, and for GPU jobs a wait while the owner is using his models. `heavy.sh run <kind> <label> <log> -- cmd…`, `check`, `owner`, `status`. |
| `sealed_lab.sh` | `sealed_lab.sh OUTDIR -- cmd…` runs `cmd` in a private user, network and mount namespace. The owner's ports 8080, 8081 and 11434 answer only as stand-ins that log every request, and his private folders are covered by empty tmpfs mounts. It refuses to start (exit 3) if a check fails. |
| `fake_router.py` | The stand-in on those three ports, started by `sealed_lab.sh`. |
| `run-sealed-suite.sh` | `run-sealed-suite.sh WORKTREE OUTDIR` runs the full backend and terminal suites of a checkout, each in a sealed lab (session rule 13). |
| `qrun.sh` | The GPU and heavy-job queue runner (a systemd user unit), built on `heavy.sh`. |
| `lab_model.sh` | Sourced inside a sealed lab. It starts and stops one lab model server on a lab port. It never uses 8080, 8081 or 11434. |
| `evidence-sync.sh` | Copies the evidence folder to the second disk with `rsync --checksum`, never `--delete`, then compares both copies by sha256 and writes `EVIDENCE-CHECK.txt`. It exits 0 only if they match. |

## Settings

Every default is the value campaign c1 used, so running the scripts with no settings behaves as before.

| Variable | Default | Used by |
|---|---|---|
| `CAMPAIGN` | `~/Work/echo-labs/evidence/campaign-2026-12-c1` | `heavy.sh` (event log), `qrun.sh`, `evidence-sync.sh` (folder A) |
| `HJ_DIR` | `~/.cache/echo` | `heavy.sh` lock folder. Keep the default: the lock only works if every session shares it. |
| `HJ_EVENTS` | `$CAMPAIGN/queue/heavy-events.log` | `heavy.sh` |
| `HJ_MAX_WAIT_MIN`, `HJ_LOCK_POLL_S`, `HJ_BAR_POLL_S` | 60, 60, 600 | `heavy.sh` wait limits. The tests shorten the poll. |
| `HJ_APP_NAME`, `QRUN_UNIT_PREFIX`, `QUEUE` | `Echo campaign c1`, `echolab-c1`, `$CAMPAIGN/queue` | `heavy.sh`, `qrun.sh` |
| `EVIDENCE_B`, `EVIDENCE_B_MOUNT` | `/mnt/storage/echo-evidence/<name of A>`, `/mnt/storage` | `evidence-sync.sh` |
| `EVIDENCE_VERIFY_ONLY=1` | off | `evidence-sync.sh` compares without copying, so a difference is reported rather than repaired. |
| `EVIDENCE_SKIP_MOUNT_CHECK=1` | off | `evidence-sync.sh`, for tests only. |
| `ECHO_BACKEND_PY`, `ECHO_TERMINAL_PY` | `~/.cache/echo/c1-venv/bin/python`, `~/.cache/echo/c1-term-venv/bin/python` | `run-sealed-suite.sh` |
| `LAB_LLAMA_BIN`, `LAB_BONSAI_RUNTIME`, `LAB_OLLAMA_BIN` | `~/.llama-app/llama`, `~/models/bonsai/runtime`, `~/.local/bin/ollama` | `lab_model.sh` |

`run-sealed-suite.sh` takes Python from those variables, never from the worktree's `.venv`. The worktree venvs link
into `~/.local/share/echospeak/installs/`, which the sealed lab covers, so inside the lab they point at nothing and
the suite exits 127 (campaign c1 decisions 24 and 27).

## The privacy boundary

`sealed_lab.sh` has no settings on purpose. It covers the EchoSpeak data folders (`~/.local/share/echospeak`,
`~/.local/share/ai.echospeak.desktop`, `~/.config/echospeak`, `~/.local/share/EchoSpeak`, `~/.echospeak`) and the
agents' private folders (`~/.claude/projects`, `~/.claude/todos`, `~/.claude/shell-snapshots`, `~/.claude/skills`,
`~/.codex/sessions`, `~/.codex/archived_sessions`, `~/.codex/skills`, `~/.agents`, `~/Desktop`). The list may grow
but must never shrink. The test plants a file in each folder under a temporary HOME and fails if a single one is
visible inside the lab. With two folders removed from the list, the test fails.

## For the owner: two memory bars that disagree

`heavy.sh` uses the per-job table from campaign c1's PROMPT 4.2. `docs/engineering-prompt.md` ("Check memory before
each one starts") asks for 6,000 MiB for every heavy job.

| Kind | `heavy.sh` (available MiB) | engineering-prompt.md |
|---|---|---|
| big: a Qwen4 or Bonsai model run | 6,000 | 6,000 |
| small: a Qwen 3.5 or Nanbeige model run | 4,500 | 6,000 |
| suite: a full test suite or app build | **4,000** | **6,000** |
| browser: a browser job or screenshot | 3,000 | 6,000 |

Both use a swap limit of 12,000 MiB. This change keeps both numbers as they are. You decide which one stands:
either the doc adopts the per-job table, as S-INF-09 recommends, or `hj_bar` goes back to 6,000.

## Changes from the campaign copies

The six campaign files were committed unchanged first. The diff in the next commit holds every change:

- Campaign paths and this workstation's paths became the variables above, with the old values as defaults.
- `qrun.sh` sources the `heavy.sh` next to it instead of `$CAMPAIGN/tools/heavy.sh`.
- `heavy.sh`, a fix: the command-line block now comes last. In the campaign copy, a function defined after that block
  made the script exit 0 every time, so `heavy.sh run` hid a refusal (76) and `heavy.sh check` hid a missed bar.
  This affected only the command-line use. `qrun.sh` sources the script, so it always got the right codes.
- `evidence-sync.sh` has the verify-only and skip-mount switches. Without them, its behaviour is unchanged.

Not moved yet: `install-accepted-linux.sh` and `build-release.sh`, which S-INF-09 also lists. The campaign is still
running from its own copies. Switching it to this folder is a separate step.

## Known limits (review, 15 December)

- `sealed_lab.sh` covers folders under `$HOME`. Run with a different `HOME`, it covers that folder instead of the real
  one (the tests rely on this). Run it with your normal environment.
- Give `run-sealed-suite.sh` an output folder outside the covered folders (not under `~/Desktop` or `~/.claude/...`):
  inside the lab those are empty in-memory folders, so the logs would be lost.
- `run-sealed-suite.sh` fails the run when the model-port stand-ins got any request (`standins.txt`), even if every
  test passed. `evidence-sync.sh` refuses a copy B that is copy A, a link to it, or a folder inside it, and records in
  `EVIDENCE-CHECK.txt` when the mount check was skipped.
