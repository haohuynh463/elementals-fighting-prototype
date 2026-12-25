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

## CLI

```bash
python3 tools/lead_automation/approved_queue.py \
  --queue queue.json --evidence evidence.json --status status.json \
  --role-states role-states.json \
  --active-target-files scripts/main.gd,docs/HUD.md
```

With `--role-states` the JSON output gains a `surface` object.
Tests: `python3 tools/lead_automation/test_approved_queue.py`.

Note: this file is the module documentation for docs-sync purposes;
the lead_automation README stays the team-level overview.
