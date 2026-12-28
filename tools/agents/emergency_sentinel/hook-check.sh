#!/usr/bin/env bash
# Canonical 60s-hook watchdog check (Issue #259).
# Call BEFORE the ordinary agent-status signal check, every poll:
#   ROLE=gameplay STATE_DIR=~/.elementals-sentinel \
#     bash hook-check.sh; rc=$?
# Exit: 10 = restarted/unacked wake event -> hook wakes the model once;
#       5  = BLOCKED_SYSTEM (corrupt/dead-again/ledger enforce) -> wake;
#       0  = alive or restart_pending -> continue signal check, 0 tokens;
#       4  = transient lock/duplicate -> continue signal check.
# Heartbeat stale >90s or dead PID is detected here: check restarts
# once (exit 10) or escalates BLOCKED (exit 5); it never stays silent
# on a stale heartbeat. A check timeout/other rc is transient (4):
# the next 60s poll retries, the hook is never blocked indefinitely.
set -u
ROLE="${ROLE:-gameplay}"
STATE_DIR="${STATE_DIR:-$HOME/.elementals-sentinel}"
WATCHDOG="${WATCHDOG:-$STATE_DIR/watchdog.py}"
LEDGER_MODE="${LEDGER_MODE:-enforce}"
out="$(timeout 10 python3 "$WATCHDOG" check --role "$ROLE" \
  --state-dir "$STATE_DIR" --ledger-mode "$LEDGER_MODE" 2>/dev/null)"
rc=$?
printf '%s\n' "$out"
case "$rc" in
  0|4|5|10) exit "$rc" ;;
  *) exit 4 ;;
esac
