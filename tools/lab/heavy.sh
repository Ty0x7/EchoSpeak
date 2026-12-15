#!/usr/bin/env bash
# heavy.sh — machine-wide heavy-job rule (campaign c1 PROMPT.md 4.2, 4.3; tools/lab/README.md).
# One heavy job at a time on the whole machine: flock on ~/.cache/echo/heavy-job.lock.
# Per-job memory bars (owner-agreed, 4.2):
#   big     local-model run with Qwen4 or Bonsai        available >= 6000 MiB, swap used <= 12000
#   small   local-model run with Qwen 3.5 or Nanbeige   available >= 4500 MiB
#   suite   full test suite or app build                available >= 4000 MiB
#   browser browser job / screenshot (inside 2 GB cap)  available >= 3000 MiB
# GPU jobs (big, small) also wait while the owner is using his models (4.3): a model of his resident on the GPU,
# or a new "POST /query" line in his backend logs within the last 10 minutes. Nothing is sent to his ports.
#
# Usage (sourced):  . heavy.sh; heavy_run <kind> <label> <logfile> -- cmd args...
# Usage (CLI):      heavy.sh run <kind> <label> <logfile> -- cmd args...
#                   heavy.sh check <kind>        # prints the bar check, exit 0 if a job could start now
#                   heavy.sh owner               # prints owner activity, exit 0 if idle for 10 min
#                   heavy.sh status              # who holds the lock
# Environment (defaults are the campaign c1 values):
#   HJ_DIR      lock folder (~/.cache/echo, shared by every session: one lock per machine)
#   CAMPAIGN    evidence folder; HJ_EVENTS defaults to $CAMPAIGN/queue/heavy-events.log
#   HJ_MAX_WAIT_MIN (60), HJ_LOCK_POLL_S (60), HJ_BAR_POLL_S (600), HJ_APP_NAME (notification sender)
set -u
HJ_DIR=${HJ_DIR:-$HOME/.cache/echo}
HJ_LOCK=$HJ_DIR/heavy-job.lock
HJ_CUR=$HJ_DIR/heavy-job.current
HJ_OWNER_STATE=$HJ_DIR/owner-activity.state
HJ_EVENTS=${HJ_EVENTS:-${CAMPAIGN:-$HOME/Work/echo-labs/evidence/campaign-2026-12-c1}/queue/heavy-events.log}
mkdir -p "$HJ_DIR" "$(dirname "$HJ_EVENTS")"; touch "$HJ_LOCK"

hj_bar() { case "$1" in big) echo 6000;; small) echo 4500;; suite) echo 4000;; browser) echo 3000;; *) echo 6000;; esac; }
hj_is_gpu() { [ "$1" = big ] || [ "$1" = small ]; }
hj_mem() { free -m | awk '/^Mem:/{a=$7} /^Swap:/{s=$3} END{print a" "s}'; }
hj_log() { echo "$(date '+%F %T') $*" >> "$HJ_EVENTS"; }

# Owner's model processes on the GPU (by systemd unit of the process; his units: echospeak-qwen4, echospeak-bonsai, ollama)
hj_owner_gpu() {
  local pid
  for pid in $(nvidia-smi --query-compute-apps=pid --format=csv,noheader 2>/dev/null); do
    grep -qE 'echospeak-(qwen4|bonsai)\.service|ollama\.service' /proc/$pid/cgroup 2>/dev/null || continue
    # His model counts as in use only when its weights are on the GPU. A server asleep after his idle timeout keeps a
    # ~170 MiB CUDA context (seen 16:2x 14 Dec), which is not use (rule 4.3: "used his models in the last 10 minutes").
    mib=$(nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader,nounits 2>/dev/null | awk -F', *' -v p="$pid" '$1==p{print $2}')
    [ "${mib:-0}" -ge "${HJ_OWNER_GPU_MIB:-1024}" ] && { echo "$pid"; return 0; }
  done; return 1
}
# Count of owner chat requests in his backend logs; remember when it last changed.
hj_owner_requests() {
  local n=0 f
  for f in "$HOME/.local/share/ai.echospeak.desktop/runtime/logs/terminal-backend.log" \
           "$HOME/.local/share/ai.echospeak.desktop/runtime/logs/echospeak.log"; do
    [ -r "$f" ] && n=$(( n + $(grep -c 'POST /query' "$f" 2>/dev/null; true) ))
  done; echo $n
}
hj_owner_idle_min() {  # prints minutes since the owner's last observed activity
  local now n prev_n prev_t
  now=$(date +%s); n=$(hj_owner_requests)
  if [ -f "$HJ_OWNER_STATE" ]; then read -r prev_n prev_t < "$HJ_OWNER_STATE"; else prev_n=$n; prev_t=$now; fi  # first look: unknown history, so count from now (safe side)
  if [ "$n" != "$prev_n" ]; then prev_t=$now; fi
  if hj_owner_gpu >/dev/null; then prev_t=$now; fi
  echo "$n $prev_t" > "$HJ_OWNER_STATE"
  echo $(( (now - prev_t) / 60 ))
}
hj_check() {  # kind -> exit 0 if the bar is met (and, for GPU jobs, owner idle >= 10 min)
  local kind=$1 avail swap bar idle
  read -r avail swap < <(hj_mem); bar=$(hj_bar "$kind")
  echo "free -m: available $avail MiB, swap used $swap MiB; bar for $kind: $bar / 12000"
  [ "$avail" -ge "$bar" ] && [ "$swap" -le 12000 ] || { echo "MEMORY SHORT"; return 1; }
  if hj_is_gpu "$kind"; then
    idle=$(hj_owner_idle_min); echo "owner idle for $idle min (gpu model of his: $(hj_owner_gpu || echo none))"
    [ "$idle" -ge 10 ] || { echo "OWNER ACTIVE"; return 2; }
  fi; return 0
}
# heavy_run kind label logfile -- cmd...   Blocks: retries every 10 min while the bar is missed, gives up after
# HJ_MAX_WAIT_MIN (default 60) with exit 75. Holds the lock for the whole command.
heavy_run() {
  local kind=$1 label=$2 logf=$3; shift 3; [ "${1:-}" = -- ] && shift
  local waited=0 max=${HJ_MAX_WAIT_MIN:-60} rc notified=0
  mkdir -p "$(dirname "$logf")"
  while :; do
    exec {HJ_FD}>"$HJ_LOCK"
    if flock -n "$HJ_FD"; then
      { echo "=== $(date '+%F %T') heavy job $label ($kind)"; free -m; } >> "$logf"
      if hj_check "$kind" >> "$logf" 2>&1; then
        printf '{"label":"%s","kind":"%s","start":"%s","pid":%s,"log":"%s"}\n' "$label" "$kind" "$(date -Iseconds)" $$ "$logf" > "$HJ_CUR"
        hj_log "START $label ($kind) $(hj_mem)"
        "$@" >> "$logf" 2>&1; rc=$?
        hj_log "END $label rc=$rc $(hj_mem)"; : > "$HJ_CUR"
        exec {HJ_FD}>&-; return $rc
      fi
      exec {HJ_FD}>&-
      if [ "$kind" = big ] && [ $waited -ge 30 ] && [ $notified = 0 ] && command -v notify-send >/dev/null; then
        notify-send -a "${HJ_APP_NAME:-Echo campaign c1}" "Echo: a Qwen4/Bonsai test is waiting for memory" \
          "Closing the browser or EchoSpeak for a while would let it run. Nothing is stopped for you." ; notified=1
        hj_log "NOTIFY owner: $label waited $waited min for memory"
      fi
      [ $waited -ge "$max" ] && { hj_log "GAVE-UP $label after $waited min (bar)"; echo "gave up after $waited min" >> "$logf"; return 75; }
      hj_log "WAIT-BAR $label ($kind) $(hj_mem) waited=$waited"; sleep "${HJ_BAR_POLL_S:-600}"; waited=$((waited+10))
    else
      exec {HJ_FD}>&-; sleep "${HJ_LOCK_POLL_S:-60}"; waited=$((waited+1))
      [ $((waited % 10)) = 0 ] && hj_log "WAIT-LOCK $label held by: $(cat "$HJ_CUR" 2>/dev/null)"
      [ $waited -ge $((max*3)) ] && { hj_log "GAVE-UP $label after $waited min (lock)"; return 76; }
    fi
  done
}

# hj_yield_watch UNIT FLAGFILE — while UNIT (a GPU job's own systemd unit) runs, stop it at once if the owner sends a
# chat or his model's weights load on the GPU (rule 4.3: he comes first). Writes FLAGFILE when it yields. Returns
# when it yields or when the unit has run and ended; the caller kills it otherwise.
hj_yield_watch() {
  local unit=$1 flag=$2 r0 seen=0; r0=$(hj_owner_requests)
  while :; do sleep "${HJ_YIELD_POLL:-5}"
    if systemctl --user is-active -q "$unit"; then seen=1; else [ $seen = 1 ] && return 0; continue; fi
    if [ "$(hj_owner_requests)" != "$r0" ] || hj_owner_gpu >/dev/null; then
      touch "$flag"; systemctl --user stop "$unit"; return 0
    fi
  done
}

# CLI last: a function defined after this block made the script exit 0 whatever heavy_run or hj_check returned.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  case "${1:-}" in
    run) shift; heavy_run "$@";;
    check) hj_check "${2:-big}";;
    owner) i=$(hj_owner_idle_min); echo "owner idle $i min; requests counted $(hj_owner_requests); gpu: $(hj_owner_gpu || echo none)"; [ "$i" -ge 10 ];;
    status) cat "$HJ_CUR" 2>/dev/null; flock -n "$HJ_LOCK" true && echo "lock free" || echo "lock HELD";;
    *) sed -n 2,24p "$0";;
  esac
fi
