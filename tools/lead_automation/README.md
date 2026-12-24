# Lead automation — chống nghẽn im lặng

Canonical source in repo. The Lead account runs a deployed copy; any change
lands here first (PR + QA verdict exact-head + merge), then the deployed
copy is synced and checksum-verified. No Lead-local-only process changes.

## Why

22/12/2026: Dev-Platform stalled ~20 min (slice A) and ~45+14 min
(slice B) with no heartbeat/PR/DONE/BLOCKED. The watchdog logic existed,
but expectations were created by a manual step the Lead AI had to
remember, so none existed for those assignments and silence never became
an alert. The hidden-failure audit (HFA-1..HFA-8) reviewed design/code in
this repo, not the Lead-local runtime wiring, so it missed this gap.

## Mechanism

1. `lead_automation.py assign` is the only sanctioned assignment/ping
   path: singleton lock, watchdog expectations (ACK 60s, heartbeat 300s,
   DONE/verdict) written **before** comment/STATUS/signal, fresh
   distinguishing token, audit log. Failure keeps expectations armed.
   Each step persists its phase on the expectations
   (`expectations_written` → `comment_posted` → `status_updated` →
   `signal_emitted`) plus the STATUS seq being written and the
   `comment_id`, and the result/audit carry measured `timings_ms`
   (expectations/comment/status/signal/total) so machine overhead per
   assignment is a number, not a guess. A failure before expectations
   exist (e.g. STATUS read) is fail-loud and audited as
   `assign_failed_before_expectations`; a failure after the comment
   step leaves `comment_id` in the audit so a retry does not post a
   duplicate comment blind.
2. The 60s Lead hook (`elementals-status-hook-pilot.sh`, canonical copy
   here) calls `lead_automation.py fetch-status-reconcile` every poll
   (ETag/304): any active `event_id` without an expectation gets a
   heartbeat expectation automatically. Watchdog alerts after two
   consecutive overdue polls; Lead then pings via `assign` and reports
   Hào in the same turn.
3. `lead_automation.py complete --event-id ...` clears expectations after
   a verified DONE/verdict.

## Idempotent assign (no duplicate assignment)

Incident 22/12/2026 17:17–17:20+07 (Issue #141): two sequential Lead
runs assigned QA the same PR #153 re-verdict under two different
`event_id`s (17:17:19 and 17:18:07), with two conflicting dedupe
decisions 17 seconds apart and a duplicate CLAIM that had to be
withdrawn. The singleton lock only stops *concurrent* runs; it cannot
stop the same work being assigned twice in sequence.

`assign` therefore carries a machine-readable **work-key** identifying
the work, not the attempt:

- Pass `--work-key` encoding the work, e.g.
  `qa-reverdict:pr153:c49c8e3`, plus `--head <exact-head>` when the
  work targets a commit. Legacy callers that pass neither still work:
  the key is derived as `role:issue:kind[:head]`.
- The work-key/head are stored on the watchdog expectations and
  appended to the role's STATUS #15 line (`work_key:...; head:...`),
  so dedupe works from STATUS alone even if the registry is lost.
- Before any write (under the same lock), the guard checks the
  expectation registry and the current STATUS body. An active
  assignment with the same work-key — or, for a legacy caller with no
  explicit key, the same role+issue+head — under a **different**
  `event_id` returns `duplicate_existing` with the existing
  `event_id`: no comment, no STATUS write, no signal/token, and no
  expectation is overwritten. The attempt is audit-logged as
  `assign_duplicate_existing`.
- Not blocked (IDEM-3): a ping/retry under the **same** `event_id`
  (retrying a failed assign must reuse its event_id), a genuinely
  different explicit work-key (deliberate supersede/new work), and
  reusing a work-key after a STATUS body fresher than the earlier
  assign's STATUS seq proves the role terminal/idle (stale
  expectations for that key are then dropped). A stale idle-looking
  STATUS fetched before the first assign proves nothing and never
  unblocks a duplicate.
- Guard overhead is measured as `timings_ms.guard_ms` in every assign
  result/audit (fixture median ~0.004 ms/call, n=2000).
- Fail-loud inputs (QA FAIL round 1 PR #156), all validated before any
  expectation/GitHub write: a STATUS body that does not parse as
  STATUS (`valid_status_body`: seq + a role line) aborts the assign
  with an `assign_failed_before_expectations` audit
  (`reason: body_not_valid_status`) instead of assigning blind when
  the registry is also lost/corrupt; `--head` must match
  `^[0-9a-fA-F]{7,40}$` (anything else raises like an invalid
  work-key, so a head can never inject a fake STATUS role line or
  false-block via a 1-char prefix match); and `status_lines` must
  contain the assigned role's own line (`<Label>: ...`) so
  work_key/head are always appended for the STATUS-only dedupe.

## Retention rule (PR #153 QA matrix)

Reconcile must never delete the very expectation that would alert on a
failed assign:

- Expectations with `source="assign"` or `source="manual-expect"` are
  protected: reconcile will **never auto-clear** them merely because
  their event is absent from STATUS. That absence is exactly what an
  assign that failed at the comment/STATUS step — or a stale STATUS
  body fetched before the assign — looks like. There is no TTL/grace
  auto-clear (a short TTL would recreate the silent-stall bug).
- An `assign` expectation auto-clears only when a STATUS body with
  `seq` strictly newer than the assign's STATUS seq proves the event
  reached STATUS (phase `status_updated`/`signal_emitted`, or a prior
  reconcile saw it active) and the role is now terminal/idle or active
  on another event. An unknown/missing state is malformed STATUS, not
  proof of finishing: the expectation is retained and alerts. Legacy
  assign expectations without phase/seq are never auto-cleared; Lead
  clears them with `complete`.
- `manual-expect` expectations clear only via `complete`.
- Only `source="reconcile-status"` expectations auto-clear when their
  event is no longer active; `cleared` lists each event once.

## Reconcile stale-STATUS guard (REC-1..REC-4)

Incident 22/12/2026 18:22:55+07 (Issue #141): a hook reconcile with a
stale STATUS body (`seq=270`) deleted all 3 expectations
(ack/heartbeat/done) of the assignment written at `seq=271`
(`presentation-fix-pr157-af3-20261222-1823`) and recreated an
already-completed QA expectation. Retention alone did not stop it:
reconcile had no monotonic-seq guard.

- The registry carries a durable checkpoint,
  `reconcile_checkpoint: {max_status_seq, completed_events}`, written
  by `assign` (seq being written), by every non-stale `reconcile`,
  and by `complete` (tombstone). It survives restart because it lives
  in the same registry file the hook already reads; a legacy registry
  without it (or with a corrupt checkpoint shape) derives the max seq
  from its expectations' `assign_status_seq`/`status_seen_seq` until
  the checkpoint is first persisted (REC-4, backward compatible).
- REC-1: `reconcile` with a body whose `seq` is older than the newest
  known seq (checkpoint/assignment/expectation) is a safe no-op:
  `skipped: stale_status_seq`, audit `reconcile_stale_status_skipped`,
  registry byte-for-byte untouched — it deletes no newer expectation
  and creates none. A body without a seq proves nothing and is
  skipped the same way. Equal seq is the same STATUS re-checked
  (304 cache) and reconciles normally. A stale HTTP 200 body also
  never overwrites a fresher STATUS cache/ETag in
  `fetch-status-reconcile`, and `assign` never writes a seq at or
  below the checkpoint (monotonic seq even from a stale body).
- Completed events are tombstoned in `completed_events` (bounded to
  the most recent 200) when reconcile clears them, when `complete`
  clears all kinds, or when a fresh-terminal assign drops stale
  same-work-key expectations. Reconcile never recreates a tombstoned
  event, however active a stale (or even fresher) body shows it;
  `event_id`s are unique per assignment, so only an explicit
  `assign`/`expect` under the same `event_id` re-arms it.
- REC-3: a genuinely fresher STATUS still reconciles exactly as
  before — creates the heartbeat expectation for an active assignment
  that lacks one, clears reconcile-status and proven-finished assign
  expectations of terminal/idle events (PR #153/#156 behavior
  unchanged).
- Overhead (REC-4): the guard is O(1)/pointer-only — one integer
  compare against the checkpoint plus dict lookups for tombstones; no
  extra scan on the hot path once the checkpoint exists (fixture
  `_checkpoint` median 0.0064 ms/call, p95 0.0067 ms, n=2000).

## Hook fetch rule (no stale cache reconcile)

`fetch-status-reconcile` reconciles only on a fresh STATUS body:

- Fetch error (403/429/5xx/000/timeout) or HTTP 200 with an
  empty/invalid body: skip reconcile entirely, cache+ETag stay
  byte-for-byte unchanged, payload logs `skipped` + `http_code`.
  Reconciling the stale cache in these cases is what deleted armed
  expectations in the PR #153 QA FAIL. "Invalid" includes a non-empty
  `.body` that does not parse as STATUS (minimum: `seq` plus a role
  line) — garbage or a truncated STATUS never overwrites the cache.
- HTTP 304 with a valid STATUS cache: the server confirmed the cache
  fresh, so reconcile the cache exactly once. HTTP 304 without a
  cache: skip (`status_body_unavailable`), no crash. A garbage cache
  is skipped (`invalid_cached_status`), never reconciled on repeat
  304s.
- HTTP 200 with a valid STATUS body: update cache+ETag, then
  reconcile the new body exactly once.
- Fail-open: the hook always proceeds to the watchdog check, which
  still evaluates existing expectations on every poll.

## Verification

`python3 -m unittest tools.lead_automation.test_lead_automation` — fault
injection includes replaying the slice B stall (alert before 14:34
instead of discovery at 15:12), assign-before-signal ordering, failure
keeping expectations armed, terminal-state parsing, and the PR #153
pre-review matrix: assign failing at comment/STATUS/signal and
stale-body races retain expectations and alert on the second overdue
poll (F1a–F1e), hook fetch errors/invalid 200/304 cases skip or
reconcile exactly as above with cache+ETag assertions and a whole-hook
shell fixture (F2a–F2e), proven-finished/reconcile-created/complete
clearing (F3a–F3c), autocreate + assign-lock skip (F4a–F4b),
docs/CI coverage (F5), and the idempotent-assign matrix IDEM-1..IDEM-4:
same work-key/derived-key/stale-STATUS duplicates write nothing,
STATUS-active work-key/head duplicates return `duplicate_existing`
without touching expectations, terminal-fresh reuse + different
work-key + same-event ping are not blocked, and a fixture replaying
the 17:17–17:20 duplicate-assignment incident yields exactly one
assignment with no second comment/STATUS/signal, plus the QA FAIL
round 1 PR #156 cases: garbage/truncated STATUS (empty or corrupt
registry) fails loud with zero writes and the registry untouched,
injection/short/non-hex heads are rejected before any write, and a
missing role line in `status_lines` is rejected, and the
reconcile stale-STATUS guard matrix REC-1..REC-4: a fixture replaying
the 18:22:55 incident (stale `seq=270` vs assignment `seq=271`, with
checkpoint and legacy-derived variants) proves all 3 expectations
survive and the completed QA event is not recreated, stale HTTP 200
keeps cache/ETag/expectations, a fresher STATUS still creates/clears
and then tombstones, and the checkpoint persists across restart with
legacy/corrupt registries still guarded. Test names carry their
matrix ID.

Not yet claimed: production gate. Requires pilot >= 20 assignments
measuring ACK/heartbeat/DONE latency, duplicates, false alerts, and
Hào-detected stalls (target 0). This code is not production/pilot
evidence until QA verdict exact-head, merge, deployed-copy sync with
checksum, and that pilot.

## Execution lease / resume / penalty gate (Issue #141, 22/12/2026)

`execution_lease.py` closes the claim/heartbeat-then-silence pattern
(slice A/B; 22:24–22:45): state machine
`assigned -> claimed -> working(checkpoint) -> done|blocked|yield`, every
active state with a deadline and a deterministic overdue action. Claim
and checkpoint are atomic per fencing generation; a checkpoint needs a
changed progress hash plus evidence, and an empty heartbeat never
extends the deadline. Re-claim by the same worker/generation is
idempotent (`already_claimed`, deadline/state unchanged), checkpoint is
only valid from claimed/working by the owning worker, and terminal
transition is only valid from claimed/working — out-of-order transitions
return `invalid_transition` (QA FAIL F1/F2 fix, PR #161). An overdue lease is resumed by the coordinator at
most twice (old generation fenced, pings deduped by
`event+kind+deadline`), then escalated to Lead instead of spamming.

Penalty gate (Hào 23:10–23:12+07): **any** stall not related to wake —
claim/heartbeat silence, duplicate ping/CLAIM/PR, stale reconcile
clearing expectations, routine or unplanned approval cards, breaker
suppression without warning, redundant review/CI, waiting without a
deadline, Hào having to discover/relay/test, or any other non-wake
process stall — is a heavy-penalty incident in telemetry/policy (not
docs only): one incident makes the pilot FAIL, freezes
rollout/game/AI-free, and requires root-cause + fault-injection replay +
rollback of the causing policy. Wake latency/missed wake alone is
measured at weight 0. Card-risk operations run only under a
Lead-approved plan declared in advance (purpose, account, expected card
count, exact operation, batch window); otherwise the guard returns
`BLOCKED_SYSTEM` before the operation and records an unplanned-card
incident — no surprise cards.

Verify: `python3 -m unittest tools.lead_automation.test_execution_lease`
(fault-injection replays), `execution_lease.py --dry-run` (scenario
traces), `execution_lease.py --checksum` (deployed-copy sync check for
`lead_automation.py`/`watchdog.py`/`execution_lease.py`). Overhead
(decisions/requests/token-proxy/latency per decision) is reported by
`overhead()`. Not yet claimed: coordinator wiring into the deployed
Lead hook and pilot >= 20 — that follows QA verdict exact-head, merge,
and deployed-copy sync with checksum.

Atomic PR dedupe + reward window: `guard_pr_creation` registers exactly
one canonical PR per `event_id`; a second PR attempt for the same event
is blocked and recorded as a duplicate penalty incident (replay:
PR #160/#161, 22/12/2026 23:24+07 — Lead kept #161, closed #160).
`reward_window_status` records the 23:19+07 22/12 → 17:00+07 23/12
reward/penalty window; reward is claimable only after the window end
and only while clean — never early and never with a penalty incident
open — and that window is no longer clean after #160/#161.

## Production wiring + process report gate (Issue #141, 23/12/2026)

`wiring.py` is the production wiring layer over `execution_lease.py`
(event `platform-wire-execution-lease-20261223-0023`, amendment
`platform-process-report-gate-20261223-0024` — one canonical PR, no
separate CLAIM/DONE/PR for the amendment):

- W1: `assign_with_lease` creates the lease + ack/heartbeat watchdog
  expectations atomically before any comment/STATUS/signal writer
  runs; a writer failure leaves them armed. `ingest_trace` feeds
  CLAIM/checkpoint/PR-push (`kind="pr"`/`"pr_push"` = fenced
  checkpoint with head as progress_hash)/DONE/verdict back so the
  watchdog never
  false-alerts on traced work (replay: false QA-heartbeat alert
  23:45:32 22/12 because the verdict was never ingested; QA CLAIM
  00:15:41 23/12, 8s after a Lead ping, suppresses further pings).
- W2: `reconcile_wiring` stale guard — a STATUS body older than the
  newest known seq deletes/recreates nothing, and a DONE/tombstoned
  event is never recreated (replay: stale seq=325 deleting the
  seq=326 QA expectation at 00:12:34/00:13:31 23/12). Assign-source
  expectations are never cleared on mere STATUS absence.
- W3: wired checkpoints require the owning worker and the fencing
  generation; missing/wrong fence is rejected and an empty heartbeat
  never extends the deadline.
- W4: deterministic deadline + action for idle/assigned/pickup-late/
  claimed/working/long-running/blocked/needs-help/done; overdue
  resume at most twice with ping dedupe by `event+kind+deadline`,
  then escalate to Lead. No wait-without-deadline state exists.
- W5: card-plan guard + penalty gate on the wired path — unplanned
  card-risk work is `BLOCKED_SYSTEM` before it runs; the incident
  keeps pilot FAIL and reward not claimable.
- W6/P4: per-assignment overhead (latency/request/token-proxy) via
  `overhead_for_event`, plus `checksum_manifest()` /
  `verify_manifest()` dry-run sync contract. Lead syncs the deployed
  copy only after QA PASS exact-head + merge, copies exactly the
  canonical files (`lead_automation.py`, `watchdog.py`,
  `execution_lease.py`, `wiring.py`, `report_validator.py`), and
  verifies every sha256; mismatch/missing blocks declaring wiring
  deployed. The manifest check itself writes nothing.

`report_validator.py` is the DONE/process gate (P1–P3, P6):
`validate_done` recomputes `duplicate_attempts`/`duplicate_sources`
from ASSIGN/CLAIM/DUPLICATE_NOTE/PR/DONE/CORRECTION evidence and
rejects a DONE with wrong/missing duplicate numbers or
`duplicate_sources` not set-equal to the computed sources, a missing
LATE_PICKUP_REPORT when CLAIM was >60s after ASSIGN, a missing
acceptance map, or missing/unmeasured overhead (None/non-numeric
latency/requests/token-proxy) — workers never declare duplicate
counts from memory. **Correction is not sufficient** (Hào, 23/12/2026
00:23+07): a correction fixes the numbers only; it does not close
the incident, clean the reward window, reverse pilot FAIL/heavy
penalty, or prove non-recurrence. `process_verdict` therefore keeps
incidents open after a correction, and QA verdicts must carry both
`code_verdict` and `process_verdict` — code PASS never implies
process PASS.

Verify: `python3 -m unittest tools.lead_automation.test_wiring
tools.lead_automation.test_report_validator` (fault-injection
replays of the incidents above), `wiring.py --dry-run`,
`wiring.py --checksum`, `report_validator.py --dry-run`. Not yet
claimed: deployed-copy sync, pilot >= 20, rollout/game/AI-free —
those follow QA verdict exact-head, Lead merge, checksum-verified
sync, and measured pilot. The 22/12 23:19 → 23/12 17:00+07 reward
window is not clean (duplicate PR #160/#161) and reward is not
claimable.

Stale-reconcile fix SR-1..SR-4 (event
`platform-fix-stale-reconcile-20261223-0210`, replay 02:02–02:12+07
23/12/2026: stale seq=352/353 reconcile deleted expectations of the
seq=353/354 assignments and recreated a DONE event):

- SR-1: known-max seq is a floor derived from every durable source —
  checkpoint, each expectation's `assign_status_seq`/
  `status_seen_seq` (wiring: `status_seq`), and tombstone seqs —
  never only the cached checkpoint/counter, so a lagging checkpoint
  beside newer expectations still fences stale bodies. The guard is
  persisted in the registry (`reconcile_checkpoint`, survives
  restart). Reconcile-created expectations record `status_seen_seq`;
  a reconcile-source expectation clears only on a strictly fresher
  seq or positive terminal/different-event proof, never on mere
  absence at/below the seq that last saw it active.
- SR-2: amendment never re-arms ACK after CLAIM/checkpoint/DONE.
  Wiring: `amend_with_lease` runs writers but leaves ack
  deadline/satisfied untouched and resurrects nothing after DONE.
  Lead automation: `assign` reusing an event_id whose STATUS line
  proves claimed/working/done skips the ack upsert
  (`ack_rearmed: false`); after DONE it re-arms no expectation and
  keeps the tombstone. A merely-assigned event still re-arms (REC-3).
- SR-3: fault-injection replays seq=352→353→354/355 in
  `test_lead_automation.py` / `test_wiring.py` and
  `wiring.py --dry-run` (`stale_reconcile_seq352_353_vs_354`); a
  fresh valid seq still creates/clears correctly.
- SR-4: deployed-copy sync stays Lead-side after QA PASS exact-head
  + merge: copy exactly the canonical files, verify with
  `wiring.py --checksum` / `verify_manifest()` dry-run (writes
  nothing, no wake), and only then declare deployed. Dev-Platform
  cannot read the Lead deployed copy, so no sync is claimed here
  without Lead's hash evidence.

Docs-sync note (PR #164): the PR body must carry the exact
one-line field `docs_sync: updated` on its own line; the same
text inside backticks or a bullet is not parsed and fails
`docs-sync` even when this README is updated in the same PR.

## Idle-guard canonical (Issue #141, 24/12/2026)

QA NOT_READY `8009254721` flagged the idle-guard as Lead-local only:
an idle worker beside a ready queue could go unnoticed, or wake/comment
redundantly, with no canonical contract or test. `idle_guard.py` is that
contract, beside `lead_automation.py`/`watchdog.py`:

- Deterministic and read-only: it evaluates a snapshot (`status_seq`,
  per-role state, ready queue, active expectations) plus its own dedupe
  state and returns alert *decisions*. It never assigns work and never
  writes to GitHub; acting on an alert stays with Lead via
  `lead_automation.py assign`.
- Alert exactly once per dedupe key
  `idle-guard:<role>:<work_key|event_id|issue>` when a queue item is
  ready, its role is `idle`/`done`, and the role has no active
  expectation. The key carries no STATUS seq, so re-polling a fresher
  STATUS for the same ready work never re-alerts; a new work-key alerts
  again.
- Silence when the role is active (`assigned`/`claimed`/`working`/
  `blocked`/`needs-help`, compound states read by leading token so
  `working-idle-guard-...` is working, not idle), the queue is empty or
  not ready, an active expectation exists, the alert already fired, or
  the role state is unknown (fail-safe, no alert on ununderstood state).
- Stale STATUS: `status_seq` below the persisted watermark is ignored
  entirely — no alert, watermark never regresses — so a lagging fetch
  cannot manufacture an idle alert for work a fresher STATUS assigned.
- Overhead is measured, not guessed: every evaluation reports
  `overhead_ms`; `idle_guard.py --benchmark` (100 ready+idle items,
  200 rounds) measured median ~0.2–0.3 ms locally at introduction.
- Wiring contract: the Lead hook feeds one snapshot per poll and
  persists the returned state (`alerted`, `status_seq_watermark`);
  `--dry-run` replays the contract fixture and writes nothing. The
  deployed Lead copy syncs only after QA PASS exact-head + merge, like
  the rest of this directory; no sync is claimed from this PR alone.

Verify: `python3 -m unittest tools.lead_automation.test_idle_guard`
(fault-injection: ready+idle alert once, active/empty/not-ready/
expectation-active silence, dedupe across fresher seq, stale seq) and
`python3 tools/lead_automation/idle_guard.py --dry-run`, both wired into
`.github/workflows/lead-automation.yml`.

### Deployed-hook adapter (Issue #141, Lead work order 8014165873)

The deployed Lead hook does not feed a snapshot; it calls the guard
with files. The adapter therefore lives in the same `idle_guard.py`
(one file for Lead to sync exact-bytes after QA PASS + merge, no
duplicated decision logic — it delegates to `evaluate()`):

```text
python3 tools/lead_automation/idle_guard.py \
  --status-file STATUS.txt --queue next-queue.json \
  --expectations expectations.json --state idle-guard-state.json \
  [--dry-run]
```

Contract, unchanged from the deployed copy:

- Stdout is exactly one JSON object `{source: "idle_guard", alerts,
  status_seq}`; exit 10 if and only if `alerts` is non-empty, exit 0
  otherwise. `--dry-run` never writes the state file.
- Parsing: `status_seq` from `agent-status: seq=N`; per-role state
  from the `Dev-Gameplay` / `Dev-Presentation` / `Dev-Platform` /
  `QA` / `Character/Content` STATUS lines, compound states read by
  leading token (`working-idle-guard-...` is working, never idle;
  `done-...` is idle-like). A queue item is ready only when its
  `status` is exactly `"ready"`; an expectation present in the
  registry blocks its role unless explicitly terminal. Queue and
  expectations accept a bare list or a `{queue|expectations: [...]}`
  wrapper (the registry shape).
- Safety, no regression vs the deployed copy: an alert fires only
  after two consecutive polls with the same ready-set (one noisy or
  stale poll cannot wake Lead), then re-alerts every 15 minutes
  while the same work stays ready+idle, so a missed wake does not
  lose the alert forever — canonical permanent dedupe alone was not
  enough. Unknown role state, malformed STATUS/queue/expectations/
  state, and a STATUS seq older than the persisted watermark all
  fail safe: silence, exit 0, no crash, no false alert, state file
  untouched. `--state` is required for the two-poll rule to persist
  across hook invocations; `--now <epoch>` exists for replay/tests.

Verify: `python3 -m unittest tools.lead_automation.test_idle_guard`
(adapter fault-injection: real STATUS shape, compound-state parsing,
status-ready-only queue, alert on the second poll with exit 10,
re-alert at 15 minutes with a fake clock, ready-set change resetting
the count, active/unknown/not-ready/expectation-active silence,
stale seq, malformed inputs, corrupt state, dry-run not persisting,
CLI exit codes) — wired into `.github/workflows/lead-automation.yml`
via the existing `test_idle_guard` module, no workflow change needed.

### Queue producer + deployed wiring (Issue #141, Lead work order 8015789036)

PR #177 merged the adapter, but the deployed hook still had no queue
file/shape to feed it (`--status-file` only, `--dry-run` on the real
branch), so the guard stayed inert. `queue_producer.py` is the missing
half: it derives `next-queue.json` mechanically — never from prose —
from STATUS #15 role lines Lead marked `ready`, the Lead-owned
approved queue JSON (`--approved-queue`, canonical next-queue schema:
`work_key` primary key, `role`, `state`, `blocked_by[]`), and machine
`queue-item: role=...; state=ready; work_key=...; event_id=...;
issue=...` lines in STATUS/`docs/ROADMAP.md`. Roadmap/STATUS prose is
never parsed. An item is emitted `status: "ready"` only when its
declared state is exactly `ready`, `blocked_by` is empty, no
gate is set, gated trial/pilot/breaker work is not still under the
STATUS `process-fail`/`pilot-fail`/`breaker-gate` exception (unless
`gate_cleared: true`), and no active expectation / active STATUS line
already owns the same `work_key`/`event_id`; otherwise it is emitted
with the blocking status (`blocked`/`gated`/`assigned`) and a
`reason`, so the guard stays silent but the block is visible.
Malformed STATUS/expectations/approved queue fails safe: exit 0,
`error` in the stdout payload, previous `--out` file untouched.
Writes are atomic (tmp + rename); output is deterministic (sorted by
role/priority/work_key, deduped by `work_key`).

Deployed wiring — Lead syncs after QA PASS exact-head + merge, in
exactly these 4 steps (Dev-Platform does not sync the deployed copy):

1. Sync `tools/lead_automation/idle_guard.py` and
   `tools/lead_automation/queue_producer.py` exact-bytes from the
   merged head; verify SHA-256 of both deployed files against the
   repo blobs before enabling.
2. Each poll, fetch STATUS #15 body to `STATUS.txt`, then produce
   the queue (separate state file for the guard, never shared):
   `python3 queue_producer.py --status-file STATUS.txt
   --expectations expectations.json --approved-queue approved-queue.json
   --roadmap docs/ROADMAP.md --out next-queue.json`
3. Call the adapter with all four files and **no** `--dry-run` on the
   real branch:
   `python3 idle_guard.py --status-file STATUS.txt
   --queue next-queue.json --expectations expectations.json
   --state idle-guard-state.json`
4. Treat exit 10 as the alert (stdout `{source, alerts, status_seq}`):
   Lead verifies GitHub, then assigns/pings via
   `lead_automation.py assign`. Exit 0 is silence — including
   malformed inputs, stale seq, active role/expectation, and gated
   queue items. `--dry-run` is only for replay/manual checks and
   never persists guard state.

Rollback: remove steps 2–3 from the deployed hook (back to
STATUS-only polling) and delete `next-queue.json` /
`idle-guard-state.json`; expectations, STATUS, bells and the approved
queue are untouched, no assignment is re-armed, and cron fallback
keeps running. Re-enabling repeats steps 1–4 from the then-current
merged head.

Verify: `python3 -m unittest tools.lead_automation.test_idle_guard`
(queue-producer fault-injection: approved-ready determinism/dedupe,
gated trial/pilot/breaker never false-ready, `blocked_by`,
active-expectation/STATUS ownership, roadmap prose vs machine
`queue-item:` lines, STATUS `ready` derivation, malformed inputs
preserving the previous queue, dry-run/atomic write, and producer →
adapter wiring: two polls alert exit 10, working role / active
expectation silence) — wired into
`.github/workflows/lead-automation.yml` via the existing
`test_idle_guard` module, no workflow change needed.
