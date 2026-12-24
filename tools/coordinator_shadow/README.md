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
- **Alarm cap** — a missed heartbeat deadline produces at most 2 ping
  decisions (alarm interval clamped to 60–120s), then escalates; alarm
  replay for the same deadline epoch is idempotent.
- **Partial failure / fallback** — storage write failures grant no
  lease and report `fallback: "github-status"`; a crash between
  reserve and complete is rolled back by `recover()`; malformed
  persisted state fails closed.
- **Honest timestamps** — pickup segments with an unreported endpoint
  are `"unknown"`, never fabricated.

## Layout

- `coordinator.mjs` — `CoordinatorCore` (storage-injected, synchronous
  critical sections modelling Durable Object serialization),
  `MemoryStorage` with fault-injection hooks, and the inert
  `CoordinatorShadow` DO adapter sketch.
- `test_coordinator.mjs` — fault-injection suite: parallel claim,
  duplicate ACK, stale fence, crash between reserve/complete, alarm
  replay/cap, malformed state, partial failure, segments, terminal
  states.

## Run

```sh
node tools/coordinator_shadow/test_coordinator.mjs
```

Design notes and the rollback/cutover boundary live in
`docs/agents/poc3-durable-object-coordinator.md`.
