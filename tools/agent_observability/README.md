# Agent observability — lifecycle trace (Issue #141)

Pure core for the production enforcement point in Lead ASSIGN 8061818328:
every assignment leaves a reconstructable lifecycle trace
(assign/signal/hook-poll/run-start/CLAIM/heartbeat/checkpoint/tool-block/
end-reason/DONE-BLOCKED, timestamp per segment), and the watchdog
classifies the exact stuck segment instead of reporting generic silence.

- `lifecycle.validate_event` — required lifecycle fields per stage;
  one-line CLAIM/heartbeat/DONE missing fields is rejected (regression:
  CLAIM 8061958704, 25/12/2026).
- `lifecycle.classify(events, now, status_updated_at)` — one of
  `no_wake`, `ping_no_wake`, `stalled_after_claim`, `empty_heartbeat`,
  `late_trace`, `duplicate`, `status_stale`, `ended_without_terminal`,
  `missing_lifecycle_fields`, `working`, `completed`, with overdue
  seconds, watchdog action (`ping` -> `resume` -> `escalate`), evidence
  timestamps and per-segment latencies.
- `lifecycle.incident_for` — incident record naming the faulty segment
  for any non-healthy classification; a run that ends without
  DONE/BLOCKED/HANDOFF always generates one.

Deadlines: ACK 60s, heartbeat/progress 300s, STATUS stale 3600s,
trace ingestion lag 120s.

Fault-injection tests: `python3 -m unittest tools/agent_observability/test_lifecycle.py`
(covers worker-stops-after-CLAIM, ping-no-wake, empty heartbeat, late
trace, duplicate, STATUS stale, ended-without-terminal, missing fields,
healthy working/completed).

Advisory until QA PASS + merge + sync of the deployed helper/watchdog:
classifications are evidence, not a claim that the process is fixed, and
no pilot/trial runs before the existing gate.
