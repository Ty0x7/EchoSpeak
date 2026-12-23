#!/usr/bin/env bash
# run-sealed-suite.sh WORKTREE OUTDIR — the full backend and terminal suites of one checkout, each in its own sealed
# lab (sealed_lab.sh), as session rule 13 asks before any install. General form of the campaign c1 suite runners
# (suites/release-11.18.7-076c8af/run.sh).
#   OUTDIR/backend-pytest.txt, OUTDIR/terminal-pytest.txt   pytest output
#   OUTDIR/backend-junit.xml, OUTDIR/terminal-junit.xml   per-test results and times (a report only; pass/fail unchanged)
#   OUTDIR/backend/, OUTDIR/terminal/                       stand-in logs and standin-summary.txt of each lab
#   OUTDIR/result.txt                                       "backend=<rc> terminal=<rc>"
#   OUTDIR/standins.txt                                     requests to 8080/8081/11434 in both labs
#   Exit 0 only if both suites pass AND the stand-ins got 0 requests.
# Python comes from ECHO_BACKEND_PY and ECHO_TERMINAL_PY (defaults: the c1 venvs under ~/.cache/echo), never from the
# worktree's .venv: that links into ~/.local/share/echospeak/installs/, which the sealed lab covers (owner data), so
# inside the lab it points at nothing and the suite exits 127 (campaign c1 DECISIONS rows 24 and 27).
# A full suite is a heavy job: run this through the lock, e.g.
#   tools/lab/heavy.sh run suite <label> <logfile> -- tools/lab/run-sealed-suite.sh <worktree> <outdir>
set -u
# Rule 4.6: a suite passes only with 0 requests to the model-server ports. Each lab's summary must hold exactly three
# well-formed lines "stand-in <port>: <n> requests"; a missing file or a line without a number (a missing log) fails.
check_standins() {
  local out=$1 reqs=0 bad="" f n lines
  for lab in backend terminal; do
    f="$out/$lab/standin-summary.txt"
    lines=$(grep -cE '^stand-in [0-9]+: [0-9]+ requests$' "$f" 2>/dev/null || true)
    if [ "${lines:-0}" -ne 3 ]; then bad="$bad $lab"; continue; fi
    n=$(awk '/^stand-in [0-9]+: [0-9]+ requests$/ {s += $3} END {print s + 0}' "$f"); reqs=$((reqs + n))
  done
  { echo "model-port requests: $reqs"; [ -z "$bad" ] || echo "stand-in summary incomplete:$bad"; } | tee "$out/standins.txt"
  [ -z "$bad" ] && [ "$reqs" -eq 0 ]
}
if [ "${1:-}" = --check-standins ]; then [ $# -eq 2 ] || exit 2; check_standins "$2"; exit $?; fi
[ $# -eq 2 ] || { echo "usage: $0 WORKTREE OUTDIR   |   $0 --check-standins OUTDIR"; exit 2; }
T=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
WT=$(cd "$1" 2>/dev/null && pwd) || { echo "no worktree $1"; exit 2; }
mkdir -p "$2" && OUT=$(cd "$2" && pwd) || { echo "cannot create $2"; exit 2; }
BPY=${ECHO_BACKEND_PY:-$HOME/.cache/echo/c1-venv/bin/python}
TPY=${ECHO_TERMINAL_PY:-$HOME/.cache/echo/c1-term-venv/bin/python}
for py in "$BPY" "$TPY"; do [ -x "$py" ] || { echo "no python at $py (set ECHO_BACKEND_PY / ECHO_TERMINAL_PY)"; exit 2; }; done

"$T/sealed_lab.sh" "$OUT/backend" -- bash -c 'cd "$1/apps/backend" && "$2" -m pytest -q -p no:cacheprovider --junitxml="$3/backend-junit.xml" > "$3/backend-pytest.txt" 2>&1; rc=$?; echo backend-exit=$rc; exit $rc' \
  suite "$WT" "$BPY" "$OUT"
b=$?
"$T/sealed_lab.sh" "$OUT/terminal" -- bash -c 'cd "$1/apps/terminal" && "$2" -m pytest -q -p no:cacheprovider --junitxml="$3/terminal-junit.xml" tests > "$3/terminal-pytest.txt" 2>&1; rc=$?; echo terminal-exit=$rc; exit $rc' \
  suite "$WT" "$TPY" "$OUT"
t=$?
echo "backend=$b terminal=$t" | tee "$OUT/result.txt"
check_standins "$OUT"; sc=$?
[ $b -eq 0 ] && [ $t -eq 0 ] && [ $sc -eq 0 ]
