# Coordinator shadow (PoC3)

Shadow-only prototype of a Durable Object coordinator for worker
assignment leases (Issue #141, PoC3). **Not deployed, not wired to any
signal path, no cutover.** GitHub STATUS #15 + Issue work orders remain
the source of truth; this code only proves the coordination semantics
and records what a coordinator *would* decide.

## What it proves

- **Atomic lease/fence** — one `event_id` + `work_key` yields exactly
  one lease; the fence token is monotonic and never reused, even across
  a rolled-back reserve.
- **Idempotent ACK** — the lease holder re-ACKing gets the same lease
  and fence back, with no state change.
- **Stale-fence rejection** — heartbeat/done/blocked from a previous
  lease generation (or a duplicate run that lost the claim) mutate
  nothing.
- **Auto-ping + escalate wiring (shadow/local)** — a missed deadline
  produces at most 2 direct ping *intent records* per `event_id`
  (dedupe key `event_id:ping:<attempt>`, `shadow:true, sent:false`;
  alarm interval clamped to 60–120s); a third evaluation never pings.
  After >300s without *real* progress, exactly one Muse Connection
  escalate intent (dedupe key `event_id:escalate`, also unsent) is
  recorded — never earlier, even if the ping cap was already reached.
  Real progress (fenced heartbeat with `progress:true` or a changed
  `progress_hash`) resets the silence clock; an empty heartbeat
  (`progress:false` / unchanged hash) does not. `resume()` is
  fence-checked: a losing/stale run cannot ping, escalate, or commit.
  Replay/restart returns the stored intent, partial storage failure
  persists no intent, and clock skew / NaN / negative time fails
  closed. Each decision returns measured overhead
  (`latency_ms`, `requests:0`, `token_proxy`). This covers an
  `assigned` assignment nobody claims: `assign()` arms a pickup
  deadline (60s from the reported `assigned_at`, else from assign
  time), so an unclaimed assignment pings/escalates instead of
  silently returning `none`. The Python mirror is
  `coordinator_decision()` / `resume_worker()` in
  `tools/lead_automation/wiring.py`. **No deploy, no real signal, no
  Muse Connection send, no cutover in this slice.**
- **Partial failure / fallback** — storage write failures grant no
  lease and report `fallback: "github-status"`; a crash between
  reserve and complete is rolled back by `recover()`.
- **Fail-closed validation** — `actor`/`event_id`/`work_key`/`role`
  must be non-empty strings and timestamps finite non-negative
  numbers (or `null` when unreported), validated before any critical
  section; invalid arguments return `invalid-argument` +
  `fallback: "github-status"` and grant/persist nothing, so a
  null/empty/wrong-type actor can never hold (or enable) a lease.
  Persisted records are schema-validated in full on load (every
  field, ids matching the storage key, state/field consistency);
  any malformed record returns `malformed-state` + the same
  fallback on every path — no throw, no NaN fence, no mutation, no
  write to another key.
- **Honest timestamps** — pickup segments with an unreported endpoint
  are `"unknown"`, never fabricated; a segment is never `NaN` or
  negative (wrong-type/reversed assign timestamps are rejected at
  `assign()`, clock-skewed segments report `"unknown"`).

## Layout

- `coordinator.mjs` — `CoordinatorCore` (storage-injected, synchronous
  critical sections modelling Durable Object serialization),
  `MemoryStorage` with fault-injection hooks, and the inert
  `CoordinatorShadow` DO adapter sketch.
- `test_coordinator.mjs` — fault-injection suite (21 tests): parallel
  claim, duplicate ACK, stale fence, crash between reserve/complete,
  alarm replay/cap, assigned-stall alarm, ping/escalate intent
  dedupe, real-vs-empty progress, stale-fence resume, partial
  failure between ping/escalate, restart replay, clock skew,
  invalid-actor/argument
  rejection, per-field malformed-state injection, partial failure,
  segments, terminal states.

## Run

```sh
node tools/coordinator_shadow/test_coordinator.mjs
```

Design notes and the rollback/cutover boundary live in
`docs/agents/poc3-durable-object-coordinator.md`.
