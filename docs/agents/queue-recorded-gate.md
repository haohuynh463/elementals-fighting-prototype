# Queue-recorded / alert gate — canonical module

Issue #259, Lead ASSIGN 8098965865. Module:
`tools/lead_automation/queue_recorded_gate.py`; tests:
`tools/lead_automation/test_queue_recorded_gate.py`
(`python3 -m unittest tools.lead_automation.test_queue_recorded_gate`).

## Why

Queue-recorded semantics ran only in the Lead-local runtime: a worker
ACKs future work with `ACK QUEUE-RECORDED` (parked behind a blocker —
e.g. the Rion canonical-docs queue, ACK 8097915987, activation
2026-12-28T09:00+07:00, deadline 2026-12-29T17:00+07:00), and until
Lead activates it nobody may alert, ping the worker, take the work
over, or raise a continuation incident for its silence. This module is
that contract as a standalone, deterministic, read-only unit so
Platform/QA can wire it into the watchdog. It never assigns work and
never writes to GitHub; acting on an alert stays Lead's job. It does
not modify `watchdog.py`.

## Contract

- `parse_ack(body)` strictly parses one `ACK QUEUE-RECORDED` comment:
  header marker, structured `event_id` / `work_key` / `target_files` /
  `blocked_by`, `checkpoint` (the activation instant, or an explicit
  `activation_at`), and `ttl_deadline`. The record's `state` is always
  `blocked`; `blocked_by` is a list; `activation_at` and `deadline`
  are timezone-aware ISO timestamps with `deadline > activation_at`.
  Fields quoted in fenced code blocks or blockquotes are ignored.
  Anything malformed — missing/conflicting fields, naive timestamps,
  empty `blocked_by`/`target_files`, unsafe target paths, a non-parked
  `state` — raises `QueueRecordedError` (fail-closed, no guessed
  record). Alias pairs (`ttl_deadline`/`deadline`,
  `activation_at`/`activate_at`) may both appear only when they name
  the same instant; differing values are a conflicting field, never
  silently dropped. A persisted record dict passed to
  `evaluate`/`record_ack` is re-validated with the same contract:
  bare strings where lists belong (`blocked_by: "gate-a"`,
  `target_files: "../outside.md"`), empty/non-string list items,
  unsafe target paths, a zero/non-integer `fence`, conflicting alias
  spellings and a tampered `dedupe_key`/`fingerprint` are malformed
  and never produce an alert (QA FAIL 8099585665).
- `evaluate(record, now, state=None, status_seq=None)`:
  - Before activation: `action: "none"`, `reason: "before_activation"`,
    `ping_worker` / `takeover_allowed` / `continuation_incident` all
    `false`.
  - At/after activation: exactly one `action: "alert_lead"` with
    `alert: "lead_activate_queue_recorded_work"`, `alert_to: "lead"`,
    still `ping_worker: false`. Past the deadline the reason becomes
    `activation_and_deadline_passed` — the alert still fires rather
    than dropping the queued work silently.
  - Stale snapshots are rejected fail-closed with no alert:
    `stale_status_seq` (STATUS seq below the caller-persisted
    watermark) and `stale_evaluation_time` (evaluation instant before
    the ACK's `recorded_at`).
  - The caller persists `decision["state"]` (recorded ACKs, alerted
    dedupe keys, STATUS watermark); re-polling never re-alerts.
    Every decision carries `overhead_ms`.
- `record_ack(state, ack, supersede=False)` is idempotent: replaying
  an ACK with identical structured fields under the same `work_key`
  returns `duplicate: true` and changes nothing, even if the
  descriptive text was amended. A conflicting re-ACK (different
  event/activation/deadline/blocker) raises unless `supersede=True`
  for a deliberate Lead amendment, which replaces the record and
  re-arms its activation alert.
- CLI: `python3 -m tools.lead_automation.queue_recorded_gate
  --ack-file ACK.md --now <ISO with offset> [--status-seq N]
  [--state-file state.json] [--dry-run]` prints the decision as JSON;
  exit 0 for silence/alert, exit 2 for a rejected (malformed/stale)
  input. State is written only with `--state-file` and without
  `--dry-run`.

## Wiring still missing (not in this PR)

- Platform: call `record_ack`/`evaluate` from the watchdog/Lead
  automation poll loop (feeding STATUS seq + recorded ACKs), persist
  the gate state with the other Lead automation state, and route the
  `lead_activate_queue_recorded_work` alert to Lead — never as a
  worker ping/takeover/continuation incident.
- QA: verdict this module exact-head, then a wiring verdict once
  Platform connects it; sync the deployed Lead copy exact-bytes with
  checksum verification after merge, per `tools/lead_automation`
  convention.
- Until that wiring lands, the live Lead runtime remains the source
  of queue-recorded behavior; this module changes no live behavior by
  itself.
