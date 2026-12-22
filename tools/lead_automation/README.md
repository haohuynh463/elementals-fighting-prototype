# Lead automation — chống nghẽn im lặng

Canonical source in repo. The Lead account runs a deployed copy; any change
lands here first (PR + QA verdict exact-head + merge), then the deployed
copy is synced and checksum-verified. No Lead-local-only process changes.

## Why

22/12/2026: Dev-Platform stalled ~20 min (slice A) and ~45+14 min
(slice B) with no heartbeat/PR/DONE/BLOCKED. The watchdog logic existed,
but expectations were created by a manual step the Lead AI had to
remember, so none existed for those assignments and silence never became
an alert. The hidden-failure audit (HFA-1..HFA-8) reviewed design/code in
this repo, not the Lead-local runtime wiring, so it missed this gap.

## Mechanism

1. `lead_automation.py assign` is the only sanctioned assignment/ping
   path: singleton lock, watchdog expectations (ACK 60s, heartbeat 300s,
   DONE/verdict) written **before** comment/STATUS/signal, fresh
   distinguishing token, audit log. Failure keeps expectations armed.
2. The 60s Lead hook (`elementals-status-hook-pilot.sh`, canonical copy
   here) reconciles STATUS #15 every poll (ETag/304): any active
   `event_id` without an expectation gets a heartbeat expectation
   automatically; finished events are cleared. Watchdog alerts after two
   consecutive overdue polls; Lead then pings via `assign` and reports
   Hào in the same turn.
3. `lead_automation.py complete --event-id ...` clears expectations after
   a verified DONE/verdict.

## Verification

`python3 -m unittest tools.lead_automation.test_lead_automation` — fault
injection includes replaying the slice B stall (alert before 14:34
instead of discovery at 15:12), assign-before-signal ordering, failure
keeping expectations armed, terminal-state parsing.

Not yet claimed: production gate. Requires pilot >= 20 assignments
measuring ACK/heartbeat/DONE latency, duplicates, false alerts, and
Hào-detected stalls (target 0).
