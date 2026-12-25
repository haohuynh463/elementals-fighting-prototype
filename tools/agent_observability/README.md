# Agent observability — lifecycle trace (Issue #141)

Pure core for the production enforcement point in Lead ASSIGN 8061818328:
every assignment leaves a reconstructable lifecycle trace
(assign/signal/hook-poll/run-start/CLAIM/heartbeat/checkpoint/tool-block/
end-reason/DONE-BLOCKED, timestamp per segment), and the watchdog
classifies the exact stuck segment instead of reporting generic silence.

- `lifecycle.validate_event` — required lifecycle fields per stage;
  one-line CLAIM/heartbeat/DONE missing fields is rejected (regression:
  CLAIM 8061958704, 25/12/2026). `target_files: []` present as an empty
  list is valid (QA verdict / read-only work edits no files, precedent
  PR #108); only absent/`None`/blank `target_files` is missing
  (OBS-TARGET-FILES-EMPTY, QA FAIL 8062698760).
- `lifecycle.classify(events, now, status_updated_at)` — one of
  `no_wake`, `ping_no_wake`, `stalled_after_claim`, `empty_heartbeat`,
  `late_trace`, `duplicate`, `status_stale`, `ended_without_terminal`,
  `missing_lifecycle_fields`, `incomplete_trace` (no `assign` segment —
  never blind `working`/`none`, escalates by last-progress age),
  `unknown_stage` (stage outside the schema is classified, not ignored),
  `working`, `completed`, with overdue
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
healthy working/completed, empty `target_files` CLAIM/heartbeat,
missing-assign, unknown stage, repeated segment latencies — repeated
pairs keep every latency as `a->b`, `a->b#2`, ...).

Advisory until QA PASS + merge + sync of the deployed helper/watchdog:
classifications are evidence, not a claim that the process is fixed, and
no pilot/trial runs before the existing gate.

## Wiring gate (Issue #141, ASSIGN 8063428496)

`trace_gate.py` wires this core into the run path; it is no longer
advisory-only logic:

- `trace_gate.py emit --file trace.jsonl --stage claim --at <ISO>
  --event-id <id> --fields-json '{...}'` — helper/watchdog/coordinator
  record each segment (assign/signal/hook_poll/run_start/claim/
  heartbeat/checkpoint/tool_block/end/done/blocked/handoff) with its
  timestamp. Missing lifecycle fields or a duplicate claim/done for the
  same `event_id` are refused before writing (exit 2). `end` without a
  terminal done/blocked/handoff writes an incident naming the faulty
  segment (exit 1).
- `trace_gate.py check-comment --file <comment.md>` — rejects a
  one-line CLAIM/HEARTBEAT/DONE missing structured fields at the
  source (regression CLAIM 8063497569, 25/12/2026), exit 2 with the
  exact missing fields.
- `trace_gate.py check-events --file <trace.json|jsonl> --now <ISO>
  [--incident-file incident.json]` — classifies the trace; dead CLAIM,
  empty heartbeat, late trace, duplicate, ping-no-wake, STATUS stale
  and ended-without-terminal exit 1 with an incident record and
  per-segment latencies.
- `trace_gate.py sync-check --canonical-dir tools/agent_observability
  --deployed-dir <deployed>` — exact-bytes sha256 deployed sync,
  dry-run by default (drift exits 1, nothing written); `--apply`
  copies exact bytes and re-verifies checksums.
- `tools/agent_helper/lifecycle_gate.py` exposes the same schema to
  the helper payload path (`validate_payload_fields`) without
  duplicating it; `agent_helper.py` itself is checksum-pinned, so
  calling the adapter from the payload path is a contract rollout
  step, stated honestly rather than claimed done here.
- CI (`.github/workflows/agent-observability.yml`) runs the
  fault-injection tests plus an enforcement smoke: one-line CLAIM must
  exit 2, dead-CLAIM trace must exit 1 with `stalled_after_claim`
  incident, in-sync sync-check must exit 0.

Not claimed: production atomicity, pilot readiness, sub-minute wake,
or that every deployed worker already routes through this gate; that
needs QA PASS exact-head + merge + deployed sync + production
evidence.
- CI evidence head `a29d4ca`: lifecycle-tests success (run
  51774171498); agent-helper fence gate failed on the pre-update PR
  body, re-triggered after adding the fence trailer.

## Continuation fault-injection (Issue #141, ASSIGN 8070713477)

`continuation_fault.py` is the pure CLAIM -> heartbeat -> checkpoint ->
DONE/BLOCKED continuation evaluator: silence is measured from real
progress (a new `progress_fingerprint`), so empty, fingerprint-identical
or dedupe-suppressed heartbeats never mask a stall; a same-fingerprint
`waiting_dependency` renew neither resets the ping budget/clock nor
extends the dependency deadline (which must be future vs the event),
future-dated events fail closed as `invalid_trace`, and DONE
`acceptance_map` values are checked recursively so nested-empty
evidence never reads as completed (QA FAIL PR #230 exact-head
`50395be`). It names the stuck
segment (`stalled_after_claim`, `stalled_after_heartbeat`,
`dedupe_blocked_heartbeat`, `waiting_dependency`/`dependency_overdue`)
and enforces the watchdog ladder: at most 2 pings per silence episode,
then takeover only with `fence + 1`; early takeover is refused, the old
owner is fenced (`stale_fence`), and a second takeover in the same
episode is refused, so ownership is never duplicated. Design and limits:
`docs/agents/lifecycle-continuation-fault.md`. Tests:
`python3 -m unittest tools/agent_observability/test_continuation_fault.py`
(30 tests) and `python3 tools/agent_observability/continuation_fault.py
--self-test` (11 named fault-injection scenarios). Not wired into the
production watchdog/helper until QA PASS exact-head + merge + deployed
sync + production fault-injection evidence.

## Stale-CLAIM / end-of-run gate (Issue #141, 2026-12-26)

`stale_gate.py` is the deterministic gate for a CLAIM/heartbeat
whose run stops without PR/DONE/BLOCKED (Lead ASSIGN 8078987362,
QA matrix SG-1..SG-13 DONE 8079282446): no accepted progress
>300s or checkpoint missed -> `stale_suspect` + ping1 (due
<=60s after threshold) -> +300s ping2 -> +300s/checkpoint
missed `escalate_lead` + exactly-one takeover under a new
fence. Max 2 pings per fence; empty/unchanged heartbeat or
heartbeat without evidence/next_step never renews the lease;
`fallback_dedupe_decision` triggers ping/escalate on a stale
CLAIM instead of exiting silently or waiting for the DONE
deadline; old-fence writes are rejected; accepted
PR/DONE/BLOCKED closes the timer; future/naive/mixed-offset
timestamps are `invalid_trace` fail-closed; alerts carry the
run-lifecycle trace (final step + timestamp + next_step),
missing trace = `unknown`. Tests: `test_stale_gate.py` (14
tests, SG-1..SG-13, replaying the 02:00:41 heartbeat-then-
vanish and 02:57:52 CLAIM-then-silence incidents);
`python3 tools/agent_observability/stale_gate.py --dry-run`
prints both replay timelines + measured overhead. Advisory
until QA PASS exact-head + Lead merge + deployed sync
checksum/dry-run + real-path evidence; process/pilot/breaker
gates remain open. Design: `docs/agents/run-lifecycle-trace.md`.
