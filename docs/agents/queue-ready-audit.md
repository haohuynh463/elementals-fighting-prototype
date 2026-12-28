# Queue-ready audit validator (Issue #141)

Owner: Dev-Presentation. Code:
`tools/agents/queue_ready_audit/queue_ready_audit.py`; tests:
`tools/agents/queue_ready_audit/test_queue_ready_audit.py`; usage:
`tools/agents/queue_ready_audit/README.md`.

## Why

On 2026-12-26 11:19–11:22+07, Dev-Presentation was `state:idle`
after the DONE for fix PR #251 while the next-queue was `queue=[]`
and the Presentation backlog held only `not_ready`/`blocked_by`
items. Idle plus an empty ready queue is a stall that a machine gate
must surface deterministically instead of waiting for Lead/Hào to
notice. This validator is that detection slice: an independent,
read-only audit that does not touch PR #240 (idle guard), PR #255
(lead automation), PR #246 (progress snapshot), or PR #251 (STATUS
snapshot validator).

## Enforcement point

The validator reads a snapshot JSON (STATUS roles + approved/next
queue) from a file argument or stdin and prints exactly one line of
JSON. It never writes GitHub, STATUS, or any queue. Exit codes:
`0` = `pass`, `1` = `alert` (an idle role has no ready work),
`2` = `fail_closed` (malformed input; one JSON line, no traceback).

It is **not production wiring**: nothing calls it automatically yet.
It is the enforcement point candidate for Lead/idle-guard wiring in a
later, separately assigned event; until that wiring lands and passes
its own QA exact-head gate, no claim is made that idle stalls are
machine-enforced, and nothing here claims the process/pilot/breaker
gate has passed. `official_percent` stays `null`.

## Schema (schema_version 1)

```json
{
  "schema_version": 1,
  "roles": [
    {"role": "Dev-Gameplay", "state": "assigned"},
    {"role": "Dev-Presentation", "state": "idle"},
    {"role": "Dev-Platform", "state": "assigned"},
    {"role": "Character/Content", "state": "assigned"},
    {"role": "QA", "state": "assigned"}
  ],
  "queue": [],
  "backlog": [
    {"work_key": "presentation:docs:refresh:v1",
     "role": "Dev-Presentation", "status": "not_ready",
     "blocked_by": ["qa:verdict:pr251"]}
  ]
}
```

The example above is the real incident shape and must produce
`status: "alert"` with code `idle_backlog_not_ready` for
Dev-Presentation, listing the work key and its `blocked_by`.

Strict, fail-closed rules:

- Top level must be an object with exactly `schema_version` (the
  integer `1`, bool rejected), `roles`, `queue`, and optional
  `backlog`. Unknown or missing keys fail closed.
- `roles` lists each worker role (`Dev-Gameplay`, `Dev-Presentation`,
  `Dev-Platform`, `Character/Content`, `QA`) exactly once; `Lead`
  may also appear (state `production` is Lead-only). Unknown roles,
  case-mismatched roles, duplicate roles, missing roles, and unknown
  states fail closed.
- Queue/backlog items require `work_key` (non-empty string), `role`
  (canonical), and `status` (non-empty string). `blocked_by`, when
  present, must be a list of distinct non-empty strings. `title` and
  `priority` are accepted and ignored; readiness is never inferred
  from them. Duplicate `work_key` across queue and backlog fails
  closed.
- Duplicate JSON keys, corrupt JSON, non-UTF8 bytes, `NaN`/`Inf`,
  huge integers, lone surrogates, and C0/DEL/C1 control characters in
  any key or string (`work_key`/`status`/`blocked_by`/`title`/`role`/
  `state`/top-level or duplicate keys) fail closed with error
  `invalid_string`, one ASCII-safe JSON line, and no traceback or
  false pass (QA FAIL G1/G2, PR #257). Valid Unicode still passes;
  output rendering is ASCII-safe and byte-stable.

## Classification

Per role, deterministically:

- Active states (`assigned`, `claimed`, `working`, `blocked`,
  `needs-help`, `pickup-late`, `long-running`, terminal `done`, Lead
  `production`) classify as `active` and never raise an idle alert.
- Idle with at least one `ready` item for exactly that role and an
  empty `blocked_by`: `ready_available` (no alert).
- Idle with no queue/backlog items for that role:
  `idle_no_ready_queue` (alert).
- Idle whose items are all not ready (`not_ready`, `blocked`,
  `blocked_by_unresolved`, an unknown status, or `ready` with a
  non-empty `blocked_by`): `idle_backlog_not_ready` (alert listing
  `work_keys` and the sorted `blocked_by` union).

A ready item for another role, with unresolved `blocked_by`, with an
unknown status, or with a duplicated `work_key` never counts as
ready. Output keys, alerts (by role), work keys, and `blocked_by` are
sorted and there is no self-generated timestamp, so the same input
produces byte-for-byte the same output line. `counts` reports
`items`/`ready`/`not_ready` per role.

## QA gate and expiry/review

- QA verdict is exact-head: it is valid only for the full 40-character
  head SHA that was tested, with CI success on that same head. The
  author does not self-merge and does not verdict their own PR; Lead
  merges after the independent QA verdict.
- Expiry/review: re-audit this document and schema whenever the queue
  schema changes, when idle-guard/Lead wiring starts consuming this
  validator, or when STATUS role/state vocabulary changes. Until
  then the schema stays at `schema_version: 1` and any change goes
  through a new assigned event with its own PR and QA exact-head
  verdict.
