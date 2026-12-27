# Alert enforcement (Issue #259)

Production wiring for Lead watchdog alerts: `tools/lead_automation/alert_enforcement.py`
(shared gate/classifier/pending queue) called from
`tools/lead_automation/watchdog.py:evaluate_with_expectations`, plus
event-reuse protection in `lead_automation.upsert_expectation`.
Lead ASSIGN 8088674936 (A1-A5) and fencing AMENDMENT 8089359128;
QA FAIL 8089298638 on the earlier pure-gate stub is the regression
contract. QA PASS on the exact head is required before merge,
deployed sync (exact bytes/checksum) and the production canary;
until then this is advisory and the incident stays open.

## Contract

- A1: an overdue expectation alerts actionable with
  `report_to_hao: true` by deadline + 2 watchdog polls (60s each,
  two-confirmation), then re-escalates every 900s
  (`alert_escalation`, new bucket) until a real trace resolves it.
  Emitted alerts enter `state["pending_alerts"]`, deduplicated by
  `alert_key`, with `next_escalation_at`.
- A2: duplicate Lead runs sharing persisted state emit exactly one
  alert per `event_id+kind+deadline+generation+bucket`.
  `ack_rearmed` is always `false`; ping/decision/amendment reuse of
  an event in `upsert_expectation` never resets `last_trace_epoch`,
  fence/generation, progress rank or claimed/blocked/done state.
- A3: `classify_stale` is the shared stale classifier. Callers pass
  `checked_at_epoch`/`seq`/`current_seq` (watchdog `check
  --checked-at-epoch --seq --current-seq`); a snapshot checked
  >180s ago, from the future beyond 60s skew, or with a superseded
  seq is `stale_replay_rejected` — no trace ingest, no ping, no
  report from the old payload. A fresh snapshot still alerts.
  `seq` and `current_seq` must be independent: the hook passes the
  observed agent-status seq against the persisted seq-max state
  from earlier polls (never the same parse twice, which would
  self-certify a replayed payload fresh), and `checked_at` is the
  moment the status fetch completed (200 or 304 revalidation), not
  script start. Missing-seq policy: both `seq` and `current_seq`
  absent judges freshness by `checked_at` alone (`fresh_no_seq`),
  so a fresh alert is never suppressed indefinitely for lack of
  seq; exactly one of the pair present is malformed (`invalid`).
- A4: traces are ingested before the alert decision
  (`watchdog.ingest_traces`). Valid CLAIM/heartbeat/DONE traces
  satisfy/suppress exactly their event; empty, schema-invalid,
  wrong role/event/fence traces never extend the lease.
- A5/fencing: `fence`/`generation` is parsed from
  CLAIM/HEARTBEAT/DONE/verdict comments and is part of every alert
  dedupe/pending key. Stale generation is `stale_replay`, missing
  fence after takeover and future/unissued/malformed generation
  never extend, suppress or complete the current generation.
  Pending-alert clears (including the ack-satisfied path) are
  generation-scoped, and confirmed-before matching is exact with a
  trailing delimiter, so fence 1 never matches an `f10`/`f11` key.
  Fault-injection coverage: `test_alert_enforcement.py` (boundary
  NaN/Inf/huge-int/bool/wrong-type, lone-surrogate/control/non-ASCII
  event ids, duplicate JSON keys/unknown fields/deep nesting and
  nested/wrong-type `seen` elements in the CLI with exit 2 and one
  ASCII JSON line, stale/superseded/future/missing-seq snapshots,
  hook wiring fixture, duplicate Lead runs, 900s escalation,
  wrong-fence DONE, ack old-generation clear, f1-vs-f10).
- G1 candidate scope (QA FAIL 8091414494): the two-confirmation
  candidate key/record is generation-scoped
  (`event_id:kind:f<generation>` plus `generation`/`event_id`/
  `kind`/`deadline`/`first_seen_epoch` in the record). The first
  overdue poll of a new generation is always its own
  `candidate_first_confirmation`; it never borrows the previous
  generation's confirmation (gen1/gen2/gen10 are separated, as
  are event/kind/deadline). A legacy candidate without generation
  is discarded (`candidate_legacy_discarded`) and confirmation
  restarts. A malformed fence never defaults to generation 1: no
  candidate is created or used and nothing is suppressed.
- G2 corrupt persisted state (QA FAIL 8091414494): persisted
  watchdog state is validated before trace ingest or any alert
  decision. `alerted` must be `list[str]`, `candidates`
  `dict[str, dict]` with generation-scoped records, and the other
  dereferenced containers (`pending_alerts`, `traces`,
  `late_trace_alerts`, `ingested_traces`, `heartbeat_incidents`)
  are shape-checked on top of a whole-state boundary scan
  (wrong-type/nested values, unknown candidate fields, duplicate
  JSON keys, NaN/Inf, huge ints, lone surrogates, control
  characters, deep nesting). Corrupt state fails closed: one
  machine-readable `persisted_state_malformed` alert with
  `report_to_hao: true`, `cmd_check` exit 10, the state file is
  never overwritten, and the hook never resets `watchdog_rc` to 0
  on invalid watchdog output (any non-zero exit wakes Lead).
  Valid state keeps the prior behaviour exactly.
- CI: `.github/workflows/lead-automation.yml` runs
  `test_alert_enforcement` and `alert_enforcement.py --dry-run`
  alongside the watchdog suite on the exact head.

## Caller duties

Persist watchdog state (including `alerted` and `pending_alerts`)
under the existing lock before acting on an alert, pass fresh
snapshot metadata on every poll, and send/report only alerts with
`report_to_hao: true`. `candidate_first_confirmation` and
`stale_replay_rejected` observations are never reported to Hao.
