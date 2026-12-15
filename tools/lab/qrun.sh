#!/usr/bin/env bash
# qrun.sh — GPU/heavy queue (campaign c1 PROMPT.md 4.2, 4.4, 8). Runs as the systemd user unit echolab-c1-queue.
# Jobs: queue/pending/<order>-<name>.job, bash scripts whose first lines carry
#   # KIND=big|small|suite|browser
#   # BUDGET=<minutes>          (hard stop at BUDGET+2 min by RuntimeMaxSec)
#   # AFTER=<other job name>    (optional: wait until queue/done/<that>.job exists)
# One job at a time, under the machine-wide lock (heavy.sh). Each pass takes the first job (in name order) whose
# memory bar and owner check are met now, so a big job waiting for memory does not hold up a smaller ready one.
# If none can start, retry in 10 minutes. A job that has waited 60 min goes to the end (renamed z…) and is logged;
# a big job that has waited 30 min sends one desktop notification.
# Each job runs as its own unit echolab-c1-<name>, OOMScoreAdjust=900. Results: queue/done, queue/failed; queue/queue.log.
# Environment (defaults are the campaign c1 values): CAMPAIGN (evidence folder), QUEUE ($CAMPAIGN/queue),
#   QRUN_UNIT_PREFIX (echolab-c1), HJ_APP_NAME (notification sender). heavy.sh is the copy next to this script.
set -u
CAMPAIGN=${CAMPAIGN:-$HOME/Work/echo-labs/evidence/campaign-2026-12-c1}; C=$CAMPAIGN; Q=${QUEUE:-$C/queue}
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/heavy.sh"
mkdir -p "$Q/pending" "$Q/done" "$Q/failed" "$Q/logs" "$Q/wait"
log() { echo "$(date '+%F %T') $*" | tee -a "$Q/queue.log"; }
log "queue runner start (pid $$)"
while :; do
  [ -f "$Q/STOP" ] && { log "STOP file present; runner exits"; exit 0; }
  ran=0; any=0; pass=$(date +%s)
  for job in $(ls "$Q/pending"/*.job 2>/dev/null | sort); do
    [ -f "$Q/STOP" ] && break
    any=1; name=$(basename "$job" .job); short=${name#*-}
    after=$(sed -n 's/^# AFTER=\(.*\)$/\1/p' "$job" | head -1)
    if [ -n "$after" ] && ! ls "$Q/done/"*"$after"*.job >/dev/null 2>&1; then continue; fi
    kind=$(sed -n 's/^# KIND=\([a-z]*\).*/\1/p' "$job" | head -1); kind=${kind:-big}
    budget=$(sed -n 's/^# BUDGET=\([0-9]*\).*/\1/p' "$job" | head -1); budget=${budget:-30}
    unit="${QRUN_UNIT_PREFIX:-echolab-c1}-$(echo "$short" | tr -c 'a-zA-Z0-9-\n' '-' | cut -c1-40)"
    jl=$Q/logs/$name.log; wf=$Q/wait/$name
    T0=$(date +%s); rm -f "$Q/yield-$name"; watcher=
    if [ "$kind" = big ] || [ "$kind" = small ]; then
      # Yield to the owner: if he sends a chat or his model wakes while this GPU job runs, stop the job's own unit at
      # once and put the job back (it runs again after he has been idle for 10 minutes).
      ( hj_yield_watch "$unit" "$Q/yield-$name" && [ -f "$Q/yield-$name" ] && log "YIELDED $name to the owner (his chat or model became active)" ) & watcher=$!
    fi
    HJ_MAX_WAIT_MIN=0 heavy_run "$kind" "$name" "$jl" -- systemd-run --user --wait --collect --quiet --unit "$unit" -p OOMPolicy=continue \
        -p OOMScoreAdjust=900 -p RuntimeMaxSec=$(( (budget + 2) * 60 )) \
        --setenv=JOB_BUDGET_MIN="$budget" --setenv=JOB_LOG="$jl" --setenv=CAMPAIGN="$C" \
        /usr/bin/bash "$job"
    rc=$?
    [ -n "$watcher" ] && { kill $watcher 2>/dev/null; wait $watcher 2>/dev/null; }
    if [ -f "$Q/yield-$name" ]; then rm -f "$Q/yield-$name"; log "BACK IN QUEUE $name (yielded after $(( ($(date +%s) - T0) / 60 ))m)"; continue; fi
    if [ $rc = 75 ] || [ $rc = 76 ]; then          # bar missed or lock busy: note the wait, try the next job
      [ -f "$wf" ] || date +%s > "$wf"; w=$(( ($(date +%s) - $(cat "$wf")) / 60 ))
      if [ "$kind" = big ] && [ $w -ge 30 ] && [ ! -f "$wf.notified" ]; then
        touch "$wf.notified"
        if tail -3 "$jl" 2>/dev/null | grep -q "OWNER ACTIVE"; then why=owner; else why=memory; fi
        if [ "${notified_pass:-}" != "$pass" ]; then notified_pass=$pass   # one notification per pass, with the real reason
          if [ $why = owner ]; then
            notify-send -a "${HJ_APP_NAME:-Echo campaign c1}" "Echo: GPU tests are waiting while your model is in use" \
              "They start on their own once your model has been idle for 10 minutes. Nothing is stopped for you." 2>/dev/null
          else
            notify-send -a "${HJ_APP_NAME:-Echo campaign c1}" "Echo: a Qwen4/Bonsai test is waiting for memory" \
              "Closing the browser or EchoSpeak for a while would let it run. Nothing is stopped for you." 2>/dev/null
          fi
          log "NOTIFIED owner: $name waited ${w}m ($why)"; fi; fi
      if [ $w -ge 60 ]; then nn="z$(date +%m%d%H%M)-$short.job"; mv "$job" "$Q/pending/$nn"; rm -f "$wf" "$wf.notified"
        log "MOVED TO END: $name (bar missed for ${w}m) -> $nn"; fi
      continue
    fi
    mins=$(( ($(date +%s) - T0) / 60 )); rm -f "$wf" "$wf.notified"
    if [ $rc = 0 ]; then mv "$job" "$Q/done/"; log "DONE $name in ${mins}m"
    else mv "$job" "$Q/failed/"; log "FAILED $name rc=$rc after ${mins}m (see $jl)"; fi
    ran=1; break
  done
  [ $ran = 1 ] && continue
  hj_owner_idle_min >/dev/null
  if [ $any = 1 ]; then sleep 600; else sleep 60; fi
done
