# Idle-with-backlog gate — Issue #141

- event_id: `content-idle-with-backlog-gate-20261226-0655`
- work_key: `content:p1:idle-with-backlog-gate:v1`
- owner: Character/Content (gate code); Lead/coordinator owns acting on
  an action (auto-assign via the canonical path or alert), QA owns the
  exact-head verdict, Lead owns merge and deployed sync.

## Incident

2026-12-26 03:40–06:26+07: after the helper v1.4.4 sync the whole team
was idle, the ready queue was empty, Lead checks recorded "no change",
and the watchdog had no armed expectation to warn on, while
infrastructure backlog remained. Hào had to ask at 06:22–06:24 before
work resumed. Root cause class: "everyone idle + backlog exists but
nothing surfaced ready" read as healthy silence. This gate makes that
state machine-checkable; it does not by itself prove production is
fixed (see Enforcement and expiry).

## Enforcement point

- `tools/lead_automation/idle_guard.py::evaluate_idle_with_backlog`
  (pure, deterministic, no GitHub write, no assignment) plus CLI
  `--idle-backlog <json>` (exit 10 = action, 2 = invalid input,
  0 = no action). Input: `{snapshot, state, now, threshold_seconds,
  poll_interval_seconds}` where snapshot carries `status_seq`, per-role
  state (optionally `idle_since`), `backlog`/`queue` items and
  `active_assignments`/`expectations`.
- `tools/lead_automation/queue_producer.py` surfaces the gate input:
  queue items gain `blocked_by`/`awaiting_human` passthrough and
  `surface.idle_backlog` reports idle roles, ready count per idle role
  and non-ready reasons, so an empty ready queue beside idle roles
  always carries why.
- The caller (Lead hook/coordinator poll) persists the returned state
  (`idle_since` per role, alerted dedupe keys, STATUS seq watermark)
  and acts on `actions` within the action `deadline` (one poll cycle).
  Existing `evaluate`/adapter/producer contracts are unchanged.

## State machine

Per role, per poll:

- Role active/unknown → `idle_since` cleared, no action (unknown fails
  safe silent, as before).
- Role idle, ready backlog (status approved/pending/queued/ready, every
  `blocked_by` satisfied on positive evidence, not awaiting a human,
  no duplicate active event/work_key/target_files), idle for at least
  the threshold → exactly one `idle_with_backlog_alert` action per idle
  episode, `recommended_action:
  lead_auto_assign_via_canonical_path_or_alert_lead`, deadline and
  `next_review_at` one poll cycle out, with audit/evidence
  (`idle_since`, `idle_seconds`, classification).
- Role idle, ready backlog, below threshold → `idle_below_threshold`
  with `next_review_at = idle_since + threshold`.
- Role idle, no ready backlog → `legitimate_silence_no_ready_backlog`
  only with recorded `backlog_reasons` (`blocked`, `awaiting_human`,
  `duplicate_active`, `not_ready`, `terminal`, `no_backlog`) and a
  `next_review_at` at most one poll cycle out. Open-ended silence is
  not a valid output.
- Backlog classification (`classify_backlog_item`): `ready`,
  `blocked` (unsatisfied `blocked_by`), `awaiting_human` (explicit
  `awaiting_human`/`awaiting_hao`/`waiting_for` evidence only, e.g.
  PR #200 awaiting Hào — never auto-assigned or merged),
  `duplicate_active` (event_id/work_key/target_files already active,
  active status, or a second ready copy), `terminal`, `not_ready`,
  `invalid`. Duplicate-active wins over ready.
- Stale STATUS seq → no action, watermark never regresses. Malformed
  `now`/threshold/poll interval (including bool/NaN/inf) fails closed
  with no action computed against a guessed clock.

## Threshold

900 seconds (`IDLE_WITH_BACKLOG_THRESHOLD_SECONDS`), and a larger
configured threshold is refused. Rationale: the worker cron fallback
polls every 15 minutes (900s) and the hook every 60s, so 900s is one
full cron cycle — a role idle that long has missed a whole pickup
window — while the action still lands at most one poll cycle later
(≤60s on the hook, ≤900s cron-only). In the incident replay
(`replay_idle_with_backlog_incident`, five roles idle from 03:40+07
with ready backlog) the gate fires at 03:55+07, not 06:26+07; backlog
that is entirely blocked/awaiting-human and duplicate-active work
produce no action.

Docs-sync note: the mapped `tools/lead_automation/README.md` is held by
PR #235 and outside this event's target_files, so this PR declares
`docs_sync: not_required` with that specific reason while the gate
documentation itself lives in this file.

## Overhead

Each evaluation reports `overhead_ms` (local CPU only; no network or
GitHub request in the module). Measured values are recorded in the
DONE comment for this event; the test suite asserts < 50 ms per CLI
evaluation on the replay fixture.

## Expiry / review

Incident stays open until all of: QA PASS on the exact PR head, Lead
merge to main, deployed sync with checksum verification, and a
production poll showing the gate armed (state persisted, next review
recorded). Until then this document is advisory: do not claim the
production idle-with-backlog path is fixed. Review the threshold and
this gate after the first production firing or by the next
process-gate review, whichever is earlier; if the coordinator poll
stops persisting gate state, `idle_since` resets to first sight and
the gate degrades to threshold-from-first-poll, which must be treated
as a new incident, not silence.

