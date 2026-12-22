# Execution lease / resume — Issue #141

Canonical policy: `tools/lead_automation/execution_lease.py`
(`execution-lease-v1`), tests `tools/lead_automation/test_execution_lease.py`
(LEASE-1..7), detail in `tools/lead_automation/README.md`.

- States `assigned -> claimed -> working(checkpoint) -> done/blocked/yield`,
  each non-terminal state with deadline + deterministic overdue action.
- Overdue: resume same event ≤2 times with generation fencing, ping
  dedupe `(event_id, kind, deadline)`, then escalate Lead once.
- Checkpoint extends only on new progress; empty heartbeat never extends.
- Penalty gate: one severe process failure (Hào-detected-before-system,
  CLAIM/heartbeat-then-silent, duplicate ping/CLAIM/PR, stale-STATUS
  reconcile deleting expectations, routine-operation card, breaker
  suppress without warning) fails the pilot, freezes rollout/game/AI-free,
  and requires root-cause + fault-injection replay + policy rollback.
- Dry-run replay: `python3 -m tools.lead_automation.execution_lease simulate`;
  deployed sync check: `... execution_lease checksum`.
