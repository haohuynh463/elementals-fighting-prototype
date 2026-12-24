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
| `owner` | Non-empty (`role`/`assignee` accepted as aliases). |
| `status` | One of `approved`, `pending`, `queued`, `ready`, `assigned`, `claimed`, `working`, `blocked`, `needs-help`, `done`, `completed`, `complete`, `closed`, `cancelled`, `canceled`. |
| `blocked_by` | List of work-keys, or objects with `work_key`. |
| `deadline` and/or `review_at` | At least one, parseable ISO-8601 (or epoch seconds). |
| `evidence_gate` | Non-empty string, or object with `name`/`id`/`kind`. |

A missing or invalid field fails safe with a deterministic error code
(`missing_work_key`, `missing_owner`, `missing_status`,
`unknown_status`, `missing_blocked_by`, `blocked_by_not_list`,
`blocked_by_entry_invalid`, `self_blocked`,
`missing_deadline_or_review_at`, `invalid_deadline`,
`invalid_review_at`, `missing_evidence_gate`,
`duplicate_work_key`, `malformed_queue`,
`malformed_approved_plan`, `queue_item_not_object`). Nothing is
inferred or guessed, and an invalid item is never ready or stale.

## Rules

- **Ready means unblocked.** An item is in `ready_items` only when it
  is schema-valid, `status` is `ready`, and every `blocked_by` entry
  is satisfied on positive evidence: an explicit `satisfied: true`,
  a terminal status on the entry, or the referenced queue item in a
  terminal status (`done`/`completed`/`complete`/`closed`/
  `cancelled`/`canceled`). An unknown blocker is unsatisfied. The
  deployed adapter queue (`normalize_queue`) applies the same rule,
  so a ready-on-paper but blocked item never produces an idle alert.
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
  `state.dropped_alerted`. This is the PoC3 case.
- **Duplicates are rejected.** Both copies of a duplicated
  `work_key` are invalid; neither may alert as ready or stale.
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
malformed queue/plan/items, CLI exit codes, and measured overhead
with no network client in the module.

docs_sync: updated
