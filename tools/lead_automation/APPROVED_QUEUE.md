# Approved queue — validator + idle ready surface (Issue #141)

`tools/lead_automation/approved_queue.py` is pure and deterministic:
it never mutates the queue, never calls GitHub and holds no secret.

## Validator

`validate_approved_queue(queue, evidence, status, known_gates)`
fails closed on a stale queue: merged/QA-passed items still
assigned/ready, `blocked_by` cycles or unknown tokens, blockers
already satisfied but never reconciled, gated work ready/active
without clearance, done items without explicit evidence
`merged: true`, and queue stamps that disagree with STATUS
(seq/main/age). See the module docstring for the input shapes.

## Idle ready surface

`surface_ready_work(queue, evidence, role_states, known_gates,
active_target_files)` is the producer-side companion added after
the 2026-12-25 idle-queue incident (done/idle roles forgotten while
independent approved work existed, queue reporting empty). Every
item lands in exactly one bucket, so an empty `ready` list always
carries its reasons instead of failing silently:

- `ready` — independent work for an idle/done role, with
  `role`/`work_key`/`target_files`. `approved`/`queued`/`pending`
  items surface too, and a `blocked` item whose blockers are all
  satisfied by machine-readable evidence (terminal queue item or
  evidence `merged: true` + SHA) is promoted with
  `stale_blockers_cleared` naming the stale tokens.
- `stale` — terminal, merged or QA-passed work; never re-surfaced
  as assigned/ready.
- `gated` — unsatisfied/unknown `blocked_by` or gated work without
  clearance; `blocked_by`, owner, review, review deadline and
  reason are preserved for Lead.
- `held` — role still active, or `target_files` overlapping an
  already-surfaced item / `active_target_files` (open PRs, another
  role's slice). Overlapping work is never assigned in parallel.
- `unclassified` — missing role/work_key, duplicate work_key,
  unknown role state, unclassified status, malformed
  `blocked_by`/`target_files`. Approved-but-unclassified items are
  named here rather than dropped.

`idle_roles_without_ready` lists idle/done roles that got no ready
item, so Lead can see at a glance whether a role is truly gated or
the queue needs reconciling.

## Producer wiring

`tools/lead_automation/queue_producer.py` now runs
`surface_ready_work` on the production path instead of its own
ready filter. It supplies STATUS role states (a `state:ready` line
counts as idle for its own item), evidence (explicit `--evidence`
JSON file, or an item's own merged/QA-verdict/SHA fields passed
through — never invented), known gates (`--known-gates`), and
claimed `target_files` (`--active-target-files` plus active
approved items' files). Two suppressions the surface cannot see
stay in the producer wrapper: terminal same-work replay against the
role's own STATUS line (`already_terminal_same_work`, stale bucket)
and work already owned by an armed expectation
(`expectation_active`, held bucket); active approved items are held
as `status_active:<status>`. Dict `blocked_by` entries
(`{"kind": "decision", "ref": "lead"}`) are normalized to surface
tokens (`decision:lead`).

The next-queue contract is unchanged — `version`, `status_seq`,
`queue` (same item shape) and `observations` (same legacy results:
`ready`, `gated_work_not_cleared`, `not_ready`,
`blocked_by_unresolved`, `role_active`, `expectation_active`,
`already_terminal_same_work`, `duplicate_work_key`,
`missing_role_or_work_key`, `malformed_input`) — with one additive
key: `surface` carries the five buckets, `counts` and
`idle_roles_without_ready`, so an empty queue explains itself. The
surface `overhead_ms` is dropped from the payload to keep output
deterministic; measure it with `queue_producer.py --benchmark`
(median/max overhead plus surface counts). Malformed input —
including a malformed evidence file — still fails safe: empty
queue, exit 0, previous queue file untouched. Approved/queued/
pending items for idle/done roles now surface as ready (previously
only explicit `ready` items were emitted), and an item whose role
has no STATUS state is `unclassified` (`role_state_unknown`)
instead of being guessed ready.

Tests: `python3 tools/lead_automation/test_queue_producer.py`
(fault injection on the producer path) alongside
`test_approved_queue.py` and the producer cases in
`test_idle_guard.py`.

```bash
python3 tools/lead_automation/queue_producer.py \
  --status-file status.txt --expectations expectations.json \
  --approved-queue docs/ROADMAP.md --evidence evidence.json \
  --known-gates pilot:breaker-gate \
  --active-target-files tools/lead_automation/watchdog.py \
  --out next-queue.json
```

## CLI

```bash
python3 tools/lead_automation/approved_queue.py \
  --queue queue.json --evidence evidence.json --status status.json \
  --role-states role-states.json \
  --active-target-files scripts/main.gd,docs/HUD.md
```

With `--role-states` the JSON output gains a `surface` object.
Tests: `python3 tools/lead_automation/test_approved_queue.py`.

Note: this file is the module documentation for docs-sync purposes
(`docs_sync: not_required` with reason on the PR, since the
lead_automation README is held by another slice); the
lead_automation README stays the team-level overview.
