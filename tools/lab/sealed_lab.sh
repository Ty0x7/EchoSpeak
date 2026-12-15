#!/usr/bin/env bash
# sealed_lab.sh OUTDIR -- cmd...   (campaign c1 PROMPT.md 4.9; session rule 14: lab isolation is a hard gate)
# No settings: the covered-folder list below is a privacy boundary and is never narrowed (tools/lab/README.md).
# Runs cmd in a private user + network + mount namespace:
#  - 127.0.0.1 is the namespace's own loopback: the owner's servers (8080, 8081, 11434) cannot be reached. Stand-ins
#    on those three ports log anything that tries (OUTDIR/standin-<port>.jsonl).
#  - The owner's data and config folders are covered by empty tmpfs mounts, so nothing in the lab can open them.
#  - GATE: before cmd starts, the script checks both (folders empty, port 8081 answers as the stand-in); if either
#    check fails it refuses to start (exit 3).
# The lab's own model server must be started INSIDE cmd (it lives and dies with the namespace).
set -u
out=$1; shift; [ "${1:-}" = -- ] && shift
mkdir -p "$out"; T=$(cd "$(dirname "$0")" && pwd)
exec unshare -r -n -m --kill-child -- bash -c '
  out=$1; T=$2; shift 2
  ip link set lo up || { echo "REFUSE: no loopback"; exit 3; }
  # Session logs of Claude Code and Codex are covered too (15 Dec: the agent_sessions tool in a lab read them).
  for d in "$HOME/.local/share/echospeak" "$HOME/.local/share/ai.echospeak.desktop" "$HOME/.config/echospeak" \
           "$HOME/.local/share/EchoSpeak" "$HOME/.echospeak" \
           "$HOME/.claude/projects" "$HOME/.claude/todos" "$HOME/.claude/shell-snapshots" \
           "$HOME/.codex/sessions" "$HOME/.codex/archived_sessions" \
           "$HOME/Desktop" "$HOME/.claude/skills" "$HOME/.codex/skills" "$HOME/.agents"; do
    [ -e "$d" ] && { mount -t tmpfs -o size=1m,mode=700 none "$d" || { echo "REFUSE: cannot cover $d"; exit 3; }; }
  done
  # Stand-ins (and anything else this shell starts) are stopped when it ends: --kill-child kills only this shell,
  # and background children outlived the lab (found 14 Dec 14:37, six left over from two runs).
  trap "kill \$(jobs -p) 2>/dev/null" EXIT
  for p in 8080 8081 11434; do : > "$out/standin-$p.jsonl"; python3 "$T/fake_router.py" $p "$out/standin-$p.jsonl" & done
  sleep 1
  for d in "$HOME/.local/share/echospeak" "$HOME/.local/share/ai.echospeak.desktop" "$HOME/.config/echospeak"; do
    [ -e "$d" ] && [ -n "$(ls -A "$d" 2>/dev/null)" ] && { echo "REFUSE: $d is visible"; exit 3; }
  done
  curl -s -m 2 http://127.0.0.1:8081/models | grep -q FAKE-LOADED-MODEL || { echo "REFUSE: 8081 is not the stand-in"; exit 3; }
  : > "$out/standin-8081.jsonl"   # the gate probe itself is not counted
  echo "sealed: loopback private, owner folders covered, stand-ins on 8080/8081/11434 ($(date +%T))"
  "$@"; rc=$?
  for p in 8080 8081 11434; do echo "stand-in $p: $(wc -l < "$out/standin-$p.jsonl") requests"; done | tee "$out/standin-summary.txt"
  exit $rc
' sealed "$out" "$T" "$@"
