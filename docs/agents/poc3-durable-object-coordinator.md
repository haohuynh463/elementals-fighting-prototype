# PoC3 — Durable Object coordinator (shadow)

Issue #141, event `platform-poc3-do-coordinator-shadow-20261224-2015`.
Shadow only: no Cloudflare deploy, no experimental/controlled signal,
no secret, no production cutover. GitHub STATUS #15 + Issue work
orders stay the source of truth; the coordinator shadows the lifecycle
and reports what it would decide.

## Problem

Duplicate parallel runs and silent stalls after CLAIM are the fleet's
recurring failure (process FAIL / pilot FAIL still open on #141).
GitHub comments are an eventually-consistent, append-only log: two runs
can both read "no CLAIM yet" and both claim, and nothing fires when a
claimed run goes silent. A coordinator needs (a) an atomic
compare-and-set per assignment and (b) a timer that fires without a
human or another worker polling.

## Why a Durable Object

One DO instance per role (or per assignment) is single-threaded with
serialized storage access, so a synchronous check-and-set inside one
request is atomic against other requests for the same object — exactly
the lease primitive GitHub comments cannot provide. DO alarms give the
60–120s heartbeat-deadline timer without cron polling. This PoC models
those semantics in `tools/coordinator_shadow/coordinator.mjs`
(`CoordinatorCore` with injected storage/clock) so they can be tested
deterministically before any deploy decision.

## State machine

`assigned → claimed → heartbeat → done | blocked`, plus `escalated`
from the alarm path. Terminal states (`done`, `blocked`, `escalated`)
reject further claims and transitions.

- **Lease/fence.** `claim()` reserves and completes in one synchronous
  critical section. First claim wins; the fence increments
  monotonically and is never reused, including across a rolled-back
  reserve. Every later mutation must present the current fence and the
  lease owner; anything else is `stale-fence` and mutates nothing.
- **Idempotent ACK.** The lease holder re-ACKing the same
  `event_id`+`work_key` receives the same lease/fence with
  `duplicate: true` — safe under webhook/hook/cron triple delivery.
- **Alarm.** Claim and each heartbeat arm a deadline 60s out (clamped
  to the 60–120s band). A due alarm emits one ping decision per
  deadline epoch, at most 2 total, then transitions to `escalated`.
  Replaying an alarm for an already-decided epoch is a no-op.
- **Timestamps.** `assigned_at` / `wake_at` / `ack_at` / `claimed_at`
  are recorded when reported; pickup segments with a missing endpoint
  report `"unknown"` instead of an invented number (the assign→wake
  segment is the known unknown in current pickup latency).

## Fault injection (test_coordinator.mjs, 11 tests)

Parallel claim (exactly one lease), duplicate ACK, stale fence,
crash between reserve and complete (recovery rolls back, fence not
reused), alarm replay + cap + escalate, heartbeat re-arm, malformed
persisted state (fail closed), storage put failure (no lease granted),
unknown-segment honesty, terminal-state rejection, idempotent assign.

## Partial failure, fallback, rollback

- Storage write failure during assign/claim/transition/alarm: no
  partial lease is granted; the result carries
  `fallback: "github-status"` and the caller proceeds on the current
  GitHub contract unchanged.
- Crash between reserve and complete: the durable reserve is rolled
  back by `recover()`; the reserved fence is burned (never reused) so
  the crashed run cannot later act on it.
- Malformed state: fail closed with the same GitHub fallback; never
  guess.
- Rollback of the PoC itself: delete `tools/coordinator_shadow/` and
  this doc. Nothing in production references it; no signal path, bell,
  hook, or cron changes. Cutover (deploying a real DO, sending real
  pings, letting the coordinator gate CLAIMs) is explicitly out of
  scope and needs a separate Lead decision plus the breaker gate
  (no experimental signals while breaker remaining <20/200 or
  github >80/100).

## Not proven by this shadow

Real DO storage latency/consistency under Cloudflare, alarm delivery
timing in production, wake-path integration, and end-to-end pickup
≤60s. Those need a deployed PoC under a separate work order; this
shadow only proves the decision semantics are sound and testable.

docs_sync: updated

CI verification (exact-head): `node tools/coordinator_shadow/test_coordinator.mjs` — 11/11 passed; Docs Sync gate requires the PR body field as one exact line.
