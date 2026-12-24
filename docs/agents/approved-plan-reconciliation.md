# Approved-plan reconciliation gate

Issue #141. An approved decision must not fall out of the queue (the
PoC3 Durable Object coordinator incident), a ready item must not be
alerted while its `blocked_by` is unsatisfied, and an approved item
past its deadline/review point without an assignment must surface as
a stale alert instead of silence.

The gate lives in `tools/lead_automation/idle_guard.py`
(`validate_queue_item`, `reconcile_approved_plan`) next to the
idle-guard, because both answer the same question from opposite
sides: the idle-guard alerts when a role is idle beside ready work;
the reconciliation gate proves the approved work is still in the
queue, really ready, and not stale. It is pure and deterministic: it
never assigns work and never writes to GitHub. Lead still assigns.

## Queue item schema

Every approved-plan queue item must carry:

| Field | Rule |
| --- | --- |
| `work_key` | Non-empty string, unique in the queue/plan. |
| `owner` | Non-empty string (`role`/`assignee` accepted as aliases); a present non-string owner/role/assignee is `invalid_owner`. |
| `status` | One of `approved`, `pending`, `queued`, `ready`, `assigned`, `claimed`, `working`, `blocked`, `needs-help`, `done`, `completed`, `complete`, `closed`, `cancelled`, `canceled`. |
| `blocked_by` | List of work-keys, or objects with `work_key`. |
| `deadline` and/or `review_at` | At least one, parseable ISO-8601 (or epoch seconds). |
| `evidence_gate` | Non-empty string, or object whose present `name`/`id`/`kind` are non-empty strings (a non-string value is `invalid_evidence_gate`). |

A missing or invalid field fails safe with a deterministic error code
(`missing_work_key`, `missing_owner`, `missing_status`,
`unknown_status`, `missing_blocked_by`, `blocked_by_not_list`,
`blocked_by_entry_invalid`, `self_blocked`,
`missing_deadline_or_review_at`, `invalid_deadline`,
`invalid_review_at`, `missing_evidence_gate`,
`duplicate_work_key`, `invalid_owner`,
`invalid_evidence_gate`, `invalid_now`, `malformed_queue`,
`malformed_approved_plan`, `queue_item_not_object`). Nothing is
inferred or guessed, and an invalid item is never ready or stale.

## Rules

- **Ready means unblocked.** An item is in `ready_items` only when it
  is schema-valid, `status` is `ready`, and every `blocked_by` entry
  is satisfied on positive evidence: the referenced queue record is
  unique, schema-valid and in a terminal status (`done`/
  `completed`/`complete`/`closed`/`cancelled`/`canceled`), or — only
  when no queue record carries that `work_key` — a valid explicit
  entry (`satisfied: true` or a terminal entry status). A duplicate
  or schema-invalid referenced record is always unsatisfied, in
  either order, and an explicit entry cannot override it; an unknown
  blocker is unsatisfied. The deployed adapter queue
  (`normalize_queue`) applies the same rule, so a ready-on-paper but
  blocked item never produces an idle alert.
- **Stale approved work alerts.** An item in `approved`, `pending`,
  `queued`, `ready` or `blocked` whose earliest `deadline`/
  `review_at` has passed, and which the live queue has not already
  assigned or finished, produces one `approved_plan_stale` alert,
  deduped by `approved-plan-stale:<work_key>:<due_at>` across polls
  through the returned `state.stale_alerted`.
- **Dropped approved work alerts.** When the approved plan is given
  separately from the live queue, a non-terminal approved item whose
  `work_key` is missing from the queue produces one
  `approved_item_missing_from_queue` alert, deduped by
  `approved-plan-dropped:<work_key>:<due_at>` through
  `state.dropped_alerted`. This is the PoC3 case. Only a unique,
  schema-valid queue copy counts as in-queue/assigned: an invalid or
  duplicate queue copy suppresses neither the stale nor the dropped
  alert (the schema/duplicate errors are reported alongside).
- **Duplicates are rejected.** Both copies of a duplicated
  `work_key` are invalid; neither may alert as ready or stale,
  satisfy a `blocked_by`, or suppress a stale/dropped alert.
- **Malformed `now` fails closed.** An unparseable `now` yields
  `invalid_now` and no stale/dropped alert is computed against a
  guessed system clock.
- Every result reports `overhead_ms`; the gate makes no network
  request.

## CLI

```sh
python3 tools/lead_automation/idle_guard.py --reconcile plan.json
```

`plan.json` is `{"queue": [...], "approved": [...], "now": "...",
"state": {...}}` (`approved`, `now`, `state` optional), or a bare
queue list. Exit codes: `2` when the input is invalid, `10` when a
stale or dropped alert fires, `0` otherwise. The caller persists the
returned `state` for dedupe. `idle_guard.py --dry-run` replays a
deterministic PoC3 dropped+stale case.

## Fault injection

`tools/lead_automation/test_idle_guard.py`
(`ApprovedPlanReconciliationTest`) covers: PoC3 item dropped from the
queue, blocked item marked ready (gate and adapter), blocker
terminal/explicitly satisfied, unknown blocker, missing owner,
missing/invalid deadline or review, stale approved item with dedupe,
assigned/done/future items not stale, duplicate `work_key`,
duplicate/invalid blocker in both orders (gate and adapter, explicit
entry included), invalid/duplicate queue copy not suppressing
stale/dropped, malformed `now` with no stale/dropped alert,
non-string owner/evidence_gate, malformed queue/plan/items, CLI exit
codes, and measured overhead with no network client in the module.

docs_sync: updated

## Approved-queue reconcile validator

`tools/lead_automation/approved_queue.py`
(`validate_approved_queue`) is the machine enforcement for the
stale-queue incident of 2026-12-24: PRs #189–#194 had merged, yet the
approved queue still showed them assigned/ready and their
`blocked_by` tokens were never reconciled, so coordinator wiring was
blocked as `blocked_by_unresolved` by mistake. It is pure and
deterministic, never rewrites the queue, never calls GitHub and holds
no secret; Lead still reconciles and assigns.

Inputs are plain JSON values: the queue (a list, or an object with
`queue`/`items` plus optional `status_seq`, `main`, `generated_at`
stamps), an evidence map `work_key -> {merged, merge_sha/main_sha,
qa_verdict, pr}`, a STATUS stamp `{seq, main, updated_at}`, and
optional `known_gates` tokens that resolve a `blocked_by` entry even
when no queue item carries that work_key.

Rules, each with a deterministic per-item error code:

- **Merged/QA-pass work must not stay active.** Evidence `merged:
  true` beside status `assigned`/`claimed`/`working` is
  `merged_item_still_active`; beside `ready` it is
  `merged_item_still_ready`; QA `PASS` without merge evidence beside
  an active/ready status is `qa_pass_item_still_active`. All three
  list the item in `reconcile_needed`.
- **`blocked_by` must resolve.** A token that matches no queue
  work_key, no evidence entry and no known gate is
  `unknown_blocked_by`; `self_blocked`, `blocked_by_not_list` and
  `blocked_by_entry_invalid` fail closed. A `blocked_by` cycle
  (A->B->A, any length, whatever the member statuses) is
  `blocked_by_cycle` on every cycle member; no member of a cycle is
  ever ready.
- **Satisfied blockers must be reconciled.** A non-terminal item
  whose every blocker is satisfied on positive evidence (terminal
  queue record, or merged evidence with a SHA) but which still
  carries the token is `blocker_satisfied_reconcile_needed` — stale
  metadata on a `ready` item, or a `blocked`/`queued` item the queue
  never promoted. A `ready` item with an unsatisfied blocker is
  `ready_with_unsatisfied_blocker`; an `assigned`/`claimed`/`working`
  one is `active_with_unsatisfied_blocker`.
- **Done needs a SHA — and a real merge.** `done`/`completed`/
  `complete` without a merge/main SHA on the item or its evidence is
  `done_missing_merge_sha`; merged evidence without a SHA is
  `evidence_missing_main`. QA `PASS` is not a merge: a done item
  whose evidence says `merged: false` is
  `done_but_evidence_not_merged` even with a `merge_sha` on the item,
  a done item with QA `FAIL` evidence is `done_but_qa_fail`, and an
  item/evidence SHA disagreement is `done_merge_sha_mismatch`. A done
  item must also carry explicit evidence `merged: true`: an evidence
  entry without the `merged` field (`merge_sha` + QA `PASS` only), or
  no evidence entry at all, is `done_evidence_merged_missing` and
  never passes by implication.
- **Gated work is never auto-opened.** Gated names are recognised by
  segment — `trial:x`, `trial/x`, `x:trial`, and the same shapes for
  pilot/prompt-reset/breaker/gated, plus the legacy
  trial-unknown/prompt-reset/pilot/breaker markers and an uncleared
  `gate`/`gated_by` — and are listed in `gated_items`. A gated item
  marked `ready` without clearance is
  `gated_item_ready_without_clearance`; one `assigned`/`claimed`/
  `working` without clearance is
  `gated_item_active_without_clearance`. Clearance evidence is
  `gate_cleared: true` or a `clearance` record
  `{decision: approved|cleared|open|granted, by: lead|hao}` (a Lead/
  Hào gate decision); a satisfied `blocked_by` alone never opens a
  gated item.
- **Unknown fields are rejected, never silently ignored.** A field
  outside the item/queue/evidence/STATUS schemas is `unknown_field`
  (fail closed, so a typo such as `blockedby` cannot drop a
  blocker). Duplicate item `id` is `duplicate_item_id`.
- **Queue freshness fails closed.** A queue carrying STATUS stamps
  (`status_seq`/`main`/`generated_at`) with no STATUS evidence — or
  STATUS evidence without a valid seq/main — is
  `missing_status_evidence`, never a default pass. A `status_seq`
  that is NaN, a string, a bool or a float is `invalid_status_seq`
  on the queue and `malformed_status` on STATUS evidence. A queue
  `status_seq` behind STATUS is `queue_status_seq_stale`, ahead of
  it is `status_evidence_stale`, a differing `main` is
  `queue_main_mismatch`, and a `generated_at` older than
  `max_queue_age_seconds` (default 3600) against STATUS/`now` is
  `queue_too_old`.
- **Malformed input fails closed**: `malformed_queue`,
  `queue_item_not_object`, `missing_work_key`, `duplicate_work_key`,
  `missing_status`, `invalid_status_type`, `unknown_status`,
  `malformed_evidence`, `evidence_entry_invalid`,
  `evidence_merged_invalid`, `evidence_qa_verdict_invalid`,
  `malformed_status`, `malformed_known_gates`, `invalid_now`,
  `unknown_field`, `duplicate_item_id`, `invalid_item_id`,
  `evidence_pr_invalid`, `evidence_timestamp_invalid`,
  `evidence_work_key_mismatch`, `invalid_main_stamp`,
  `invalid_generated_at`. Every result reports `overhead_ms`; no
  network request is made, and the input queue is never mutated.

CLI:

```sh
python3 tools/lead_automation/approved_queue.py \
  --queue queue.json --evidence evidence.json --status status.json
```

Exit codes: `2` when an input file is unreadable/malformed JSON, `1`
when validation errors fire, `0` when the queue is reconciled.

`tools/lead_automation/test_approved_queue.py` replays the incident:
the stale 22:00+07 24/12/2026 queue fails with a code per stale item,
the reconciled 22:10+07 queue (done items with SHAs, five ready,
trial/pilot still gated) passes, plus adversarial cases for unknown
`blocked_by` tokens, wrong-type/unknown status, evidence missing
main, done-merged without SHA, ready with satisfied/unsatisfied
blockers, duplicate `work_key`, gated items, malformed inputs, queue
age and CLI exit codes. The QA FAIL F1–F4 fixes add adversarial tests
for blocked/ready `blocked_by` cycles, missing STATUS evidence,
NaN/string/bool/float `status_seq`, done with `merged: false` + QA
`PASS`, unknown fields, `trial:x`-style gated names, assigned with an
unsatisfied blocker, duplicate item id, determinism/purity/order,
malformed evidence and boundary/scale queues (acceptance B1–B12).
The evidence-schema slice adds done-item cases for a missing
`merged` field / missing evidence entry
(`done_evidence_merged_missing`), `merged: false`, explicit
`merged: true` + QA `PASS` + matching SHA passing, and a SHA
mismatch failing.

docs_sync: updated
