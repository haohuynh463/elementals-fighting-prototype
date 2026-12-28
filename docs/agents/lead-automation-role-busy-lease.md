# Lead automation role-busy lease

`role_busy_gate` rejects another active event for the role with zero
writes unless explicit supersede; `ping_gate` enforces a >=180s
duplicate-ping cooldown with zero writes. Since PR #255 G1-G3/F1-F8
(Issue #259) the gates are wired into production `assign` /
`complete_event`, not pure functions only. Chưa production canary:
sync deployed/checksum/canary only after QA PASS exact-head + merge.

## Fail-closed strictness

- G1: `event_id` is a strict ASCII slug
  (`[A-Za-z0-9][A-Za-z0-9._:-]{0,127}`) on argument and expectation
  paths. Lone surrogate, control, non-ASCII, whitespace, empty and
  overlong values reject `invalid_input`/`corrupt_expectation` with
  `writes: 0`, never `role_free`. Every expectation must be a dict
  with role in the `ROLE_LABEL` enum (type-checked before lookup, so
  unhashable list/dict roles cannot raise), strict `event_id`, state
  in {assigned, claimed, working, blocked, needs-help, ready, done}
  and, when present, a strict fence. The same validation runs in
  `claim_role_lease` / `atomic_claim_role_lease` BEFORE any
  mutation or persist (QA FAIL exact-head `13f952a` residual):
  role must be a str in the enum, `event_id` strict ASCII, `head`
  None or exact/prefix hex (7-40 hex chars); any invalid argument
  (unhashable role included, with or without an existing lease)
  returns deterministic `invalid_input`, `writes: 0`, registry
  byte-for-byte unchanged, never `TypeError`. Missing/unknown
  atomic-wrapper arguments reject the same way before the lock,
  for `atomic_ping_role_lease` as well as
  `atomic_claim_role_lease` (QA FAIL exact-head `60c7b8e` F2):
  missing `role`/`event_id` or an unknown kwarg returns
  `{ok: false, reason: invalid_input, writes: 0}`.
- A present fencing record is validated at record level before
  any claim mutation/persist (QA FAIL exact-head `60c7b8e` F1):
  junk/string record, string/bool/huge/malformed `generation`,
  corrupt/control/surrogate `event_id`, corrupt/wrong-typed
  `head`, unknown field, malformed `updated_at_epoch` or a
  `state` other than `completed` rejects `corrupt_fencing`
  `writes: 0` with the registry byte-for-byte unchanged; the
  generation is never reset to 1 and the corrupt record is never
  bumped or overwritten. Container-level corruption keeps
  rejecting the same way, and valid records (same-event no churn,
  new-event bump, `completed` re-claim bump) are unchanged.
  Absence is the only legacy path (residual exact-head `58d35ab`):
  a present null/wrong-typed `fencing` container, missing/null/
  wrong-typed `assignments`, unknown container field, or a
  present null/wrong-typed record rejects `corrupt_fencing`
  `writes: 0` at every entrypoint (`claim_role_lease`,
  `atomic_claim_role_lease`, `assign`, `fence_check`,
  `merge_fence_gate`/CLI `fence-check`, `complete_event` clears
  nothing, reconcile recreates no expectation at generation 1);
  present null/wrong-typed `role_leases`/lease likewise rejects
  `corrupt_lease`. Preflight boundary: C1 controls
  (`U+0080`-`U+009F`) and `.`/`..` path segments anywhere reject,
  exact `max_bytes`/depth/int64 boundaries pass and one past
  rejects, wrong-typed preflight parameters reject
  `invalid_input` without raising.
- G2: `ping_gate` range-checks `last_ping_at`/`now`/`cooldown_s`
  before any float conversion. Bool/NaN/inf/negative/future and
  huge-int (e.g. `10**400`) values reject zero-write, never raise
  `OverflowError`, and `retry_after_s` stays in `[0, cooldown_s]`.
- Only `supersede is True` supersedes; `"false"`, `1` or any
  non-bool rejects `invalid_input` zero-write. A valid supersede
  covers every active lease of the role deterministically
  (`superseded: [event_id, ...]`); without it all busy leases are
  reported as `existing_events`. `done` is terminal/free.

## Atomic wiring (G3)

- `assign` runs `claim_role_lease` + `ping_role_lease` under the
  same `Locked()` flock as the duplicate guard and persists
  `role_leases[role] = {event_id, assignment_key, fence, head,
  last_ping_at}` plus the fencing record in the registry with the
  expectations, before any comment/STATUS/signal write. Two
  concurrent processes therefore cannot both observe `role_free` or
  `ping_allowed` (`atomic_claim_role_lease` /
  `atomic_ping_role_lease` expose lock+load+check+save; fault
  injection spawns two real processes for both races).
- Busy role (other active event, no supersede, no fresher terminal
  STATUS proof) returns `role_busy` zero-GitHub-write. Duplicate
  ping (same event, previous assign reached signal, no trace
  progress, inside 180s) returns `ping_cooldown` zero-GitHub-write.
  Amendment with trace progress and retry after a failed assign
  phase are not duplicate pings.

## Fencing generation (F1-F8)

- F1: `fencing.assignments[assignment_key]` (semantic/work key)
  carries a durable monotonic generation; assign writes the fence
  to expectations, the Lead comment and the STATUS role line.
- F2: ping/amendment of the same event does not churn generation;
  takeover/supersede/new event for the same assignment_key (or a
  superseded role lease) bumps it before the GitHub write.
- F3: `fence_check` rejects stale, missing-after-takeover
  (generation > 1), future/unissued, malformed/bool/huge,
  wrong-event and wrong-head fences fail-closed zero-write.
  Generation-1 legacy completes without a fence are the only
  pre-takeover exception.
- F4: a stale complete clears no expectation and no tombstone;
  duplicate full terminal complete is rejected.
- F5: reconcile upsert preserves the known fence (STATUS/lease/
  fencing record), never resets a bumped fence to 1.
- F6: fault injection covers the old-generation worker waking
  after takeover (stale DONE/complete/merge reject, current
  generation passes) and persistence across registry reload.
- F7: `merge_fence_gate` / CLI `fence-check` require an issued
  record + explicit fence + exact head; a PR-body trailer
  self-declaring a fence is not authoritative. An issued record
  whose `head` is null/missing rejects `missing_record_head`
  `writes: 0` even when fence/event match and the supplied head is
  well-formed; only an issued record head matching exact/prefix
  passes. Stale/missing-after-takeover/future/malformed/
  wrong-event/wrong-head still reject zero-write/zero-clear.
- F8: common input preflight (`preflight_json_bytes` / CLI
  `preflight`) rejects duplicate keys, lone surrogates, control
  chars, huge ints, NaN/Inf, deep nesting, wrong types, path
  alias/traversal and unknown fields with exit 2, one-line
  ASCII-safe JSON, no traceback/false-pass. QA verdict is a
  separate exact-head step before merge.
