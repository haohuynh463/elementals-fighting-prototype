# Lead automation — chống nghẽn im lặng

Canonical source in repo. The Lead account runs a deployed copy; any change
lands here first (PR + QA verdict exact-head + merge), then the deployed
copy is synced and checksum-verified. No Lead-local-only process changes.

## Agent-status token header (Flex `f=`)

The canonical STATUS header and signal-title templates live in
`lead_automation.py`: `format_agent_status_line`,
`format_signal_title`, and `rewrite_agent_status_line`. Every STATUS
writer — including the deployed stage2 coordinator's
`update_status`/`signal`, which lives on the Lead machine — must format
through them, never a local template. The header always carries every
role token in order `g p t q c f l`: `f=<nonzero>` while Flex is
assigned, `f=0` while Flex is idle (28–29/12/2026 incident: the
deployed template omitted `f=` entirely, so the Flex hook never woke
on `f`; `ROLE_KEY` already mapped `flex -> f` and `parse_status`
already read `f=`). `rewrite_agent_status_line` also matches a legacy
header without `f=`, so the first write after syncing repairs it.
Malformed token maps fail closed. After this lands, Lead syncs the
deployed coordinator to the formatter and runs the Flex canary
(`f` nonzero + pickup) before claiming the token live.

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
  different explicit work-key for genuinely different work (see the
  semantic guard below: a different work-key alone no longer
  supersedes the same semantic target), and reusing a work-key after
  a STATUS body fresher than the earlier assign's STATUS seq proves
  the role terminal/idle (stale expectations for that key are then
  dropped). A stale idle-looking STATUS fetched before the first
  assign proves nothing and never unblocks a duplicate.

### Semantic duplicate guard (SEM-1..SEM-4, PR #232 incident)

Incident 01:20+07 26/12/2026 (Issue #141): two parallel Lead runs
assigned Dev-Presentation the same PR #232 branch update under
different `event_id` **and** different `work_key`
(8073286498 seq1089, 8073292006 seq1090), so the work-key guard saw
two different works. `assign` therefore also normalizes a
**semantic identity** — `role + issue + action + target` — from
`--action`/`--target` (or `--head` as the target; `--action`
defaults to `--kind` when a target/head is given):

- Normalization (`semantic_key` = `role:issue:action:target`): PR
  spellings (`pr232`, `pr:232`, `PR #232`, `pull/232`) collapse to
  `pr232`; `head:<sha>` validates like `--head` and matches by
  prefix (abbreviated vs full); file paths lose `./`, duplicate
  slashes and trailing slash; action separators/aliases collapse
  (`branch_update`/`branch-update` → `update-branch`). The identity
  is stored on the expectations (`semantic_key`/`action`/`target`)
  and appended to the STATUS role line as `sem:...`, so dedupe works
  from STATUS alone if the registry is lost. Target-less legacy
  assigns keep the exact IDEM-1..3 behavior.
- SEM-1/SEM-2: an active assignment with the same semantic identity
  under a different `event_id` returns `duplicate_existing`
  (`duplicate_source: registry-semantic|status-semantic`,
  `reason: same_semantic_target`) however fresh its
  event_id/work_key look — no comment, STATUS, signal/token or
  expectation is written, and the attempt is audit-logged as
  `assign_duplicate_existing` with `semantic_key` + `reason`.
  Legacy expectations/STATUS lines without `sem:` still match on
  role+issue+head (fail-closed; `--supersede` is the escape).
- Not blocked: ping/retry under the same `event_id`, an explicit
  `--supersede` (deliberate Lead replacement; the superseded
  expectations are dropped and the audit records `supersede: true`),
  a genuinely different target or action, and reuse after a fresher
  terminal STATUS proves the earlier work finished.
- Guard overhead (semantic normalize + duplicate check, fixture
  median 0.0122 ms/call, p95 0.0143 ms, n=2000) is reported as
  `timings_ms.guard_ms` in every assign result/audit, same as the
  work-key guard.
- SEM-3 fail-closed: a corrupt expectation registry (unreadable,
  non-JSON, bad shape, malformed expectation) aborts the assign
  before any write with an `assign_failed_before_expectations`
  audit (`reason: registry_*`), registry file untouched — the guard
  never assigns blind. Invalid `--action`/`--target` (injection
  shapes) raise before any write, like an invalid head/work-key.
- Deployed-copy sync (after QA PASS exact-head + Lead merge only):
  the Lead account's deployed `lead_automation.py` is **not** updated
  by merging this repo change. Sync procedure: copy
  `tools/lead_automation/lead_automation.py` from merged `main` to
  the deployed Lead copy, compare `sha256sum` of canonical vs
  deployed (must match), confirm `assign --help` shows
  `--action/--target/--supersede`, run one dry-run duplicate fixture
  (same semantic target, different event/work-key →
  `duplicate_existing`, zero writes), and record both checksums +
  fixture result on Issue #141. Until that evidence exists the
  semantic guard is repo-only (`blocked_by:
  lead-deployed-copy-sync-checksum`) and no production claim is made.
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
plus the semantic-guard matrix SEM-1..SEM-4: a fixture replaying
the PR #232 duplicate assignment (different event_id AND work_key,
same role+issue+action+target) yields `duplicate_existing` with
zero second writes, STATUS-only `sem:` dedupe without a registry,
negative cases (same-event ping, explicit `--supersede`, different
target/action, terminal-fresh reuse) are not blocked, corrupt
registry and injection-shaped action/target fail closed with audit
reasons, and PR/file/head normalization collapses spelling
variants,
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

### Queue producer + deployed wiring (Issue #141, ASSIGN 8015789036)

`queue_producer.py` builds the adapter's `next-queue.json`
mechanically; the guard stays inert without it. Sources, and only
these: the STATUS #15 body (role states, `status_seq`, explicit
`state:ready` + `work_key` role lines), the expectations registry
(an armed expectation suppresses its role/event), and an approved
queue — JSON, or a Markdown document (`docs/ROADMAP.md`) carrying one
machine-readable block:

    <!-- idle-guard-queue:start -->
    ```json
    [{"role": "platform", "status": "ready", "issue": 141,
      "work_key": "platform:next:v1", "priority": 10,
      "target_files": ["tools/lead_automation/idle_guard.py"]}]
    ```
    <!-- idle-guard-queue:end -->

Prose is never parsed into ready work. An item is emitted only when
explicitly `status: "ready"` with role + `work_key`, no unresolved
`blocked_by`/gate, and not gated work (trial-unknown / pilot /
breaker) without `gate_cleared: true`; active roles and armed
expectations suppress it. Ordering is deterministic
(priority, role, work-key). Malformed input fails safe: empty queue,
exit 0, previous queue file untouched.

Deployed wiring, exactly four steps per poll after QA PASS + merge
(sync exact-bytes first, verify hashes, never sync from this PR
alone):

1. Sync `idle_guard.py` + `queue_producer.py` exact-bytes from the
   merged head; record SHA-256 of both deployed files.
2. Produce the queue:
   `python3 queue_producer.py --status-file STATUS.txt
   --expectations expectations.json --approved-queue ROADMAP.md
   --out next-queue.json`
3. Run the guard on the real branch (no `--dry-run`), with its own
   state file:
   `python3 idle_guard.py --status-file STATUS.txt
   --queue next-queue.json --expectations expectations.json
   --state idle-guard-state.json`
   Exit 10 = alert: Lead verifies GitHub, then assigns/pings via
   `lead_automation.py`. Exit 0 = silence. `--dry-run` is only for
   replay/verification and never persists state.
4. Rollback: stop calling producer+guard (or call the guard with
   `--dry-run`), keep `next-queue.json`, `idle-guard-state.json` and
   expectations untouched, and fall back to STATUS gate + cron
   fallback. Do not delete state or re-arm a done event.

Verify: `python3 -m unittest tools.lead_automation.test_idle_guard`
(producer fault-injection: ready-only deterministic queue, gated
trial/pilot/breaker never false-ready, active role/expectation
suppression, STATUS ready line, malformed input keeping the last
queue, producer → adapter alert on the second poll with exit 10).
## Role-key fail-closed + receipt verification + instrumentation (Issue #141 P0)

`role_key_instrumentation.py` is the canonical, deploy-free guard for the
signal path; contract details live in `ROLE_KEY_INSTRUMENTATION.md`.
Missing/empty/malformed/mismatched/unknown-role `role_key` fails closed
before any send with a classified code and no fabricated receipt;
post-deploy receipts must match role/event_id/seq exactly or raise a
deterministic alert/BLOCKED; the assign→webhook→queue→send→destination→
CLAIM timeline records timestamp + clock source per segment, with
missing/malformed segments as explicit `unknown` (never inferred) and
measurable overhead. Verify:
`python3 -m unittest tools.lead_automation.test_role_key_instrumentation`
(14 fault-injection tests, also in Lead Automation CI with a dry-run
step). No deploy/signal/wiring is performed by this module; those stay
Lead-gated under the breaker gate.

## Coordinator auto-ping/resume/fence CG-5 (Issue #141, 24/12/2026)

`watchdog.coordinator_step` is the CG-5 slice of the P0-P2 plan
(event `platform-p1-coordinator-cg5-20261224-1345`), pure logic over
the same expectations/state as CG-1..CG-4, `network_requests: 0`;
sending a ping/escalation stays with the Lead hook caller, exactly
like watchdog alerts. No deploy/signal/sync is performed or claimed
by this code; Lead syncs the deployed copy only after QA PASS
exact-head + merge, as a separate event.

- Traces ingest first (CG-1 heartbeat schema, CG-2 continuation,
  trace-ingest and `ack_rearmed` unchanged): real progress - an
  accepted schema-valid heartbeat with changed progress, checkpoint,
  PR/DONE/BLOCKED - renews the lease and resets the ping count.
  CLAIM-then-silence, a run that vanished after RECEIPT (assigned,
  no trace), and empty/whitespace/schema-rejected heartbeats are not
  progress and never reset or swallow a ping.
- Trace-ingest before alert (event
  `platform-trace-ingest-before-alert-20261224-1720`, replay 24/12/2026
  17:06 assign / 17:09 CLAIM / 17:12 false ack-heartbeat alert / 17:14
  verdict): one assign arms ack + heartbeat expectations under a single
  `event_id`, and `ingest_traces` applies one trace to *every*
  expectation of the event before the alert/ping decision. A valid
  CLAIM satisfies the ack expectation (`ack_satisfied_no_alert` /
  `coordinator_ack_satisfied`, never an ack ping) and renews the
  heartbeat lease from the CLAIM timestamp; checkpoint/heartbeat
  (schema-valid, changed progress)/`pr` renew both; DONE/`verdict`/
  BLOCKED closes every expectation exactly once (duplicate trace id is
  `trace_duplicate`, no second extension, no fence churn). Amendment/
  ping after CLAIM/checkpoint/DONE on any sibling expectation keeps
  `ack_rearmed: false`; an amendment with no progress re-arms only the
  ack expectation. Wrong role/event, stale/missing/unissued fence,
  malformed/future timestamps and empty/whitespace/schema-rejected
  heartbeats extend nothing and never swallow a real overdue alert;
  real silence still alerts/pings deterministically.
- Overdue with no real progress: ping 1 directly to the worker at
  the deadline, ping 2 one `ping_interval_s` later (default 180s),
  never more than 2 auto-pings (`max_auto_pings` is capped at 2).
  Ping dedupe keys are `event_id:work_key:fence:deadline:ping:N`
  in persisted coordinator state, so replaying a step or racing a
  second coordinator that already recorded the key sends nothing
  twice (`auto_ping_deduplicated`).
- One interval after ping 2 with still no real progress, the
  coordinator escalates to Lead exactly once per fence
  (`escalate_lead`, incident fields: event/role/issue/work_key,
  ping_count, last_trace, deadline, age) and issues a new fence
  (generation+1) for takeover; the old generation is fenced off.
  The expectation then waits in `coordinator_awaiting_takeover`
  (`coordinator_awaiting_takeover` observation, next action
  `lead_takeover_with_new_fence`): however long it is polled --
  including with a rejected old-fence trace -- it emits no
  further auto-ping/escalation and the fence never churns, so the
  2-ping cap holds across the whole incident. It resumes the
  normal ping cycle only when a valid trace carrying the new
  fence renews the lease, or Lead re-arms it with a new deadline
  (or explicitly clears `coordinator_awaiting_takeover`). Resume
  clears `coordinator_escalated_at`/
  `coordinator_escalated_deadline_epoch` and every escalation
  stamps its own `coordinator_escalated_at`, so the no-further-
  auto-ping/escalation, fence-never-churns guarantee holds for
  cycle >= 2 as well: after a takeover/re-arm resume and a second
  ping/ping/escalate round, a long poll again emits zero actions
  and an old-fence trace never triggers an auto-ping. If the
  escalate dedupe key was persisted but the expectation was not
  yet fenced (racing coordinators, crash between persisting
  state and expectations), the next step completes the transition
  (`escalation_deduplicated` with `recovered_transition: true`,
  fence bumped, `takeover_eligible` set) without re-emitting
  `escalate_lead`.
- Malformed persisted coordinator state fails safe, never
  crashes and never manufactures a ping: a non-object
  `coordinator`, non-list/non-string `sent`, non-object `pings`,
  or a ping record with unparseable `deadline_epoch`/
  `ping_count`/`last_ping_epoch` yields a deterministic
  `coordinator_state_malformed` observation (next action
  `repair_coordinator_state`), no action that step, and
  normalized state in the return value so the next poll resumes
  (dedupe keys still protect against a duplicate ping).
- Fence enforcement in `ingest_traces`: a trace with an older or
  malformed fence is `trace_stale_fence_no_extend`, an unissued
  newer fence is `trace_unissued_fence_no_extend`, and once an
  expectation is fenced (fence > 1) a trace without a fence is
  `trace_missing_fence_no_extend`; none extends the lease. Legacy
  unfenced traces on an unfenced expectation keep CG-1..CG-4
  behaviour, so existing callers do not regress.
- Every coordinator observation/action carries a deterministic
  `next_action` + `next_action_at`; there is no
  wait-without-deadline state. Overhead is measured by
  `watchdog.benchmark()` (coordinator step included,
  `network_requests: 0`).

- Lead-ping idempotency (event
  `platform-p1-lead-ping-idempotency-20261224-1812`):
  `watchdog.lead_ping_decision` / `reserve_lead_ping` make two
  parallel Lead runs pinging the same
  `event_id+work_key+fence+deadline+ping_number` produce exactly one
  reservation (`send: true`); the other returns deterministic
  `duplicate_existing` naming the winning
  event/work_key/fence/deadline/ping_number and creates no second
  comment/STATUS/signal/token and no fence churn. The reservation
  records the side-effect steps
  (expectation/comment/status/signal) with deterministic step keys;
  the caller persists state before executing steps and marks each
  with `complete_lead_ping_step` exactly once. A same-attempt retry
  after a crash between steps resumes with only the remaining steps
  and `verify_before_resend` on the first remaining step (verify the
  existing comment/STATUS/signal by step key instead of blindly
  re-sending); a different attempt can neither execute nor complete
  the winner's steps. Validation against the live expectation comes
  first: wrong event/role/work_key, stale/unissued fence,
  DONE/BLOCKED/handoff, an ack ping after CLAIM/checkpoint/DONE
  progress, and a ping for a deadline the lease already renewed
  past are deterministic suppressions with `ack_rearmed: false` -- a
  repeat ping never re-arms ACK and never duplicates ping/escalate.
  A heartbeat ping after CLAIM-then-silence (deadline unchanged) and
  a ping under a genuinely new fence/deadline after lease expiry
  still send exactly once, capped at 2 auto-pings (a third returns
  `lead_ping_budget_exhausted`, escalate instead).
  `coordinator_step` reserves every emitted auto_ping/escalate in
  the same ledger (`coordinator.lead_pings`), so a racing
  coordinator loading persisted state gets `duplicate_existing`
  even if the legacy `sent` key was lost between files; malformed
  ledger state fails safe with no manufactured ping.
- Short-claim trace parse (same event, replay 24/12/2026 18:12:39
  assign / 18:13:07 short `[Dev-Platform] ACK + CLAIM ... event_id
  ...` / 18:14:45 false watchdog ACK alert + takeover_eligible,
  bell still showing the previous event's done, Lead manual clear):
  the residual was caller-side -- the short claim comment was never
  converted to a structured trace, so trace-ingest never saw it.
  `watchdog.trace_from_comment` now parses a worker comment
  (canonical role marker + CLAIM/ACK/HEARTBEAT/CHECKPOINT/PR/
  BLOCKED/DONE + `event_id`, optional `fence`) into a trace for
  `ingest_traces` before the alert/ping decision; ingested first,
  the short CLAIM satisfies ACK and renews the heartbeat lease, so
  no false alert/ping. Lead comments are never worker traces, and a
  short heartbeat still fails the CG-1 schema and extends nothing.
  This code does not itself fetch comments or ring bells; the Lead
  caller feeds newest comments through the parser, exactly like it
  already supplies traces.

Verify: `python3 -m unittest tools.lead_automation.test_watchdog`
(CG-5 fault injection: claim-then-silence ping/ping/escalate+fence,
vanished-after-RECEIPT, empty/whitespace heartbeat never resets
pings, valid heartbeat resets count, two-coordinator ping race
dedupe, stale/missing/unissued fence rejection, escalation once
per fence, post-escalate long poll with zero actions/no fence
churn, old-fence trace after escalate without auto-ping,
takeover/re-arm resume, two full escalate/resume cycles on both
the takeover and Lead re-arm paths (second escalate then long
poll with zero actions/no fence churn/old-fence trace without
auto-ping), escalation-dedupe fence recovery,
malformed coordinator state fail-safe, done/blocked closes,
deterministic next action; lead-ping idempotency: parallel Lead
runs one send + `duplicate_existing`, crash-between-steps resume
remaining only with verify-before-resend, progress/wrong-key/
stale-fence/closed suppressions with `ack_rearmed: false`, ping
budget, coordinator ledger race, malformed ledger fail-safe, and
the short ACK+CLAIM comment replay with no false alert) and
`watchdog.py --dry-run` (CG-5 replay case included).

Role-busy lease + ping idempotency + fencing (PR #255 G1-G3/F1-F8):
`assign` claims the role lease atomically under the same lock and
persists lease + `last_ping_at` + fencing generation in the registry
before any GitHub write; a busy role or duplicate ping (180s
cooldown, no trace progress) returns `role_busy`/`ping_cooldown`
with zero GitHub writes. `event_id` is a strict ASCII slug
(surrogate/control/non-ASCII rejects, never `role_free`);
`claim_role_lease`/`atomic_claim_role_lease` validate role enum
(type-checked, unhashable included), strict `event_id` and
None-or-hex `head` before any mutation/persist, so invalid
arguments return `invalid_input` `writes: 0` with the registry
unchanged (`atomic_ping_role_lease` validates missing/unknown
kwargs the same way, never `TypeError`); a corrupt fencing
record (present null/junk, string/bool/huge generation, corrupt
event_id/head, unknown field) or present null/wrong-typed
`fencing`/`assignments` container rejects `corrupt_fencing`
`writes: 0` registry-unchanged at claim/atomic/assign,
`fence_check`, merge gate, complete (zero clears) and reconcile
(no generation-1 recreation) -- absence is the only legacy path,
never reset/bumped/overwritten; present null lease likewise
rejects `corrupt_lease`;
and `ping_gate` range-checks huge ints before float
conversion (never `OverflowError`). Supersede/takeover bumps
the generation for the assignment_key before the write; ping/amendment of the same event
does not churn it; the fence is written to expectations, the Lead
comment and the STATUS line, and reconcile never resets a bumped
fence. `complete --fence N` rejects stale/missing-after-takeover/
future/malformed/wrong-event/wrong-head and duplicate-terminal
completes with zero clears; `fence-check --assignment-key K
--event-id E --fence N --head H` is the authoritative merge gate
(a PR trailer alone is not; an issued record with head
null/missing rejects `missing_record_head`, never passes on
fence+event alone). `preflight --file F
[--allowed-fields a,b]` strict-JSON-checks input (duplicate key,
surrogate/control, huge int, NaN/Inf, deep nesting, wrong type,
path traversal/alias segment, C1 control, unknown field; exact
byte/depth/int64 boundaries pass, one past rejects; wrong-typed
parameters reject without raising) with exit 2 and one-line ASCII
JSON on reject. Detail: `docs/agents/lead-automation-role-busy-lease.md`.

## Alert enforcement (Issue #259)

`alert_enforcement.py` is wired into `watchdog.py:evaluate_with_expectations`
(shared stale classifier, `report_to_hao` alerts, generation-scoped
dedupe, 900s escalation, `pending_alerts` queue) and
`lead_automation.upsert_expectation` (ping/decision reuse never resets
`last_trace`/fence/progress). The two-confirmation candidate is
generation-scoped (`event_id:kind:f<generation>`; a new generation
never borrows the previous confirmation, legacy candidates are
discarded) and corrupt persisted state (`alerted`/`candidates`/other
containers) fails closed with a `persisted_state_malformed` alert,
`cmd_check` exit 10 and no state-file overwrite. Full contract:
`docs/agents/alert-enforcement.md`.
Tests: `test_alert_enforcement.py`, run by the lead-automation CI workflow
with `alert_enforcement.py --dry-run`.
Adapter payload-path gate: see docs/agents/adapter-payload-path-lifecycle-trace-gate.md

## Takeover/duplicate fence poison (Issue #259)

`watchdog_takeover.py` duplicate-fence winner slots (CLAIM/DONE) are
only claimed by traces carrying the coordinator's current fence and
the assignment owner; stale/future-fence or wrong-owner traces after a
takeover are rejected at the source and never poison the winner slot.
Verdicts are fence-checked against the current fence, and malformed
records (non-integer fence, non-finite/boolean `at`, unhashable ids)
fail closed as `reject_malformed_record`. Huge-int `at` (beyond the
float range) is compared exactly against `sys.float_info.max`
instead of crashing `math.isfinite`, and claim/done/verdict traces
missing an owner (`None`/empty) fail closed before any winner slot
or processed marking. Detail and fault-injection
evidence: `FAULT_INJECTION.md` (takeover/duplicate fence poison
section); regression: `TakeoverDuplicateFencePoisonTest` in
`test_coordinator_takeover.py`.

## Sentinel trace schema/fixtures (Issue #259)

`sentinel_trace_schema.py` is the fail-closed conditional START/EXIT
record contract for machine-generated Sentinel traces (gap_seconds on
the next START, chain_start_reason on chain start, no secret fields,
token only distinguishing/hash), with chain validation, the strict
fallback-reduction gate (min 4 consecutive accounted runs, mandatory
`now` freshness, 100% START/EXIT accounted, p95 gap <= 60s, no
unexplained gap > 180s; CLI exit 0 only when the gate passes) and
per-wake_source pickup-latency stats (ack before Sentinel exit and
malformed duplicate samples are faults, never stats). EXIT shared
fields must match START exactly and `poll_count` is bounded on both
sides (QA FAIL 8101963643 fix); an out-of-range
`poll_interval_seconds` (0/negative/huge/wrong type) is a fault,
never a `ZeroDivisionError`/`OverflowError` in validate/gate/CLI
(QA FAIL 8102469551 fix).
Acceptance fixtures: `test_sentinel_trace_schema.py`. Shared-sink /
watchdog / alarm proposal and pilot rules:
`docs/agents/sentinel-trace-schema.md`. Canonical emitter + watchdog
remain Dev-Platform's slice; this module alone is not machine
enforcement of live traces.

## Queue-recorded / alert gate (Issue #259)

`queue_recorded_gate.py` is the canonical, standalone contract for
`ACK QUEUE-RECORDED` work parked behind a blocker: `parse_ack` strictly
parses the ACK into a `blocked` record (`blocked_by`, `activation_at`
from the checkpoint, `deadline` from `ttl_deadline`); `evaluate` is
silent before activation (no alert, worker ping, takeover or
continuation incident) and emits exactly one
`lead_activate_queue_recorded_work` alert to Lead at/after activation
(still no worker ping); duplicate ACKs are idempotent by `work_key`
and stale/malformed input fails closed. Full contract and the wiring
still missing (watchdog poll loop, state persistence, alert routing):
`docs/agents/queue-recorded-gate.md`. Verify:
`python3 -m unittest tools.lead_automation.test_queue_recorded_gate`.

## Production wiring live path (Issue #259, 2026-12-27)

The 60s Lead hook (`elementals-status-hook-pilot.sh`) now drives the
full live path, not only alert evaluation:

1. `watchdog.py check` receives `--traces-file` when
   `$HATCH_HOOK_STATE_DIR/primary/traces.json` exists (override
   `TRACES_FILE`). The payload may be a bare trace list,
   `{"traces": [...]}`, and/or raw `issue_comments` / `pr_comments`,
   converted via `trace_from_comment` and ingested before any
   alert/ping decision, so a landed CLAIM/HEARTBEAT is never
   false-pinged.
2. After `evaluate_with_expectations`, `cmd_check` runs
   `coordinator_step` (CG-5 auto-ping at most twice, then
   `escalate_lead` with a new fence) and emits `coordinator_actions`
   in the JSON payload; rc=10 wakes Lead for alerts and coordinator
   actions alike. A stale/superseded snapshot
   (`stale_replay_rejected`), malformed persisted state, or a
   malformed traces file (`trace_file_malformed`) gates the
   coordinator fail-closed
   (`coordinator_skipped_stale_or_malformed`): no ping/escalate is
   manufactured from stale, corrupt, or unreadable input, while
   alert evaluation still runs. Element-level malformed traces
   payloads gate the same way: a non-object element in `traces`,
   `issue_comments`, or `pr_comments` (or a non-string comment
   `body`, or a non-list/`null` comments value) is malformed
   input, never a silently skipped trace. Coordinator dedupe
   keys and fence transitions persist in the state/expectations
   files, so a hook retry never double-pings.
3. The hook then runs `watchdog_takeover.py tick` live (deployed
   path override `WATCHDOG_TAKEOVER_SCRIPT`, state override
   `TAKEOVER_STATE`). Events are read from
   `takeover-events.json` in the hook state dir (override
   `TAKEOVER_EVENTS_FILE`): a record list, or
   `{"records": [...], "issue_comments": [...],
   "pr_comments": [...], "sources_read": ["issue", "pr"]}`.
   Raw comments ingest idempotently across Issue+PR; when the PR
   source was not read the tick degrades to `unknown_degraded`
   instead of asserting worker silence. Tick inputs are validated
   strictly before any ingest: `records`/`issue_comments`/
   `pr_comments` must be lists of objects and `sources_read` a
   list of exact `"issue"`/`"pr"` tokens -- a bare string such as
   `"xprx"` is malformed, never substring-matched into "PR read".
   Malformed input (including an unreadable/invalid events file or
   a non-list/non-object payload) is a JSON
   `malformed_tick_input_blocked` tick, exit 2, zero writes, state
   untouched. A stale-hook snapshot at
   `stale-hook-snapshot.json` (override
   `STALE_HOOK_SNAPSHOT_FILE`) gates the tick zero-write when not
   fresh. Dry-run skips the tick (it writes state); a missing
   deployed takeover script is reported as
   `skipped: takeover_missing` in the payload, never silently
   treated as production-closed.
4. The hook wakes Lead on `watchdog_coordinator_action` /
   `watchdog_takeover_action` when either action list is non-empty,
   so ping/escalate/takeover actions are executed instead of
   sitting in the payload.

Residual: the hook consumes traces/events/snapshot files dropped in
its state dir; fetching Issue/PR comments into those files and
deploying exact bytes to the Lead machine (sync manifest/canary)
remain Lead-side steps. Merge/sync/canary alone is not
production-closed without a live tick trace. `official_percent`
stays null.

Field-level trace validation (QA FAIL PR #271 exact-head `ac3269f`,
Issue #259): a structured trace element that is an object but whose
fields are the wrong type is malformed input too, never a crash or
a fail-open ping. `traces_from_payload` validates present fields
strictly before any ingest: `event_id`/`role`/`kind` non-empty
strings; `id`/`comment_id`/`bell_id`/`trace_id` int (not bool) or
non-empty string; `timestamp_epoch`/`timestamp`/`created_at` finite
epoch number or parseable timestamp string within a sane epoch
range; `fence`/`generation` positive int (bool rejected);
`body`/`content`/`text` strings; `fields` an object. Comment
elements get the same strictness for `id`/`comment_id` and
`created_at`/`timestamp_epoch`/`timestamp`. Any violation raises
`ValueError`, so `cmd_check` records `trace_file_malformed` +
`coordinator_skipped_stale_or_malformed` with zero
`coordinator_actions` while alert evaluation still runs; replaying
the same malformed payload manufactures no ping. A valid structured
heartbeat trace still ingests and renews the lease.

## Token preservation (Issue #259, 27/12/2026)

Incident: ASSIGN QA wrote `seq=1754 q=27654`; the next assignment
(Dev-Gameplay, `seq=1755`) rewrote agent-status as `g=27655 q=0`
before QA CLAIMed, and the QA re-arm (`seq=1756 q=27656`) in turn
zeroed `g`. Root cause: `assign()` passed only `{key: token}` for
the target role to `coordinator.update_status`/`signal`, and the
coordinator defaults missing keys to 0.

Invariant: every assign/ping writes the **complete** token map
(`g p t q c l`) read from the current STATUS, with only the target
role's key replaced by its fresh distinguishing token (bumped past
any other role's nonzero token on collision). Enforcement point is
`preserved_token_map()` in `lead_automation.py`, called in `assign()`
before any expectation/GitHub write; the same map goes to both
STATUS and signal, and is returned as `tokens` in the result.
Malformed STATUS/token input (missing field, wrong type, bool,
negative, oversized) and a STATUS seq regressed below the
checkpointed seq fail closed with zero writes (duplicate /
role-busy / ping-cooldown zero-write returns and same-event
pre-STATUS retries excepted). `complete` writes no STATUS/signal,
so it cannot zero another role's token; it clears only the exact
event/fence, and a wrong/stale fence clears nothing.

Owner: Dev-Presentation (fix), Lead (deployed sync). Rollback:
revert this PR; the previous behaviour (single-key map) returns,
with the incident risk. Residual: the deployed Lead copy and the
coordinator outside this repo must be synced/canaried after merge
(exact-bytes checksum + one live two-role assign sequence showing
both tokens preserved) before this is production-closed; merging
alone does not close the incident. Overhead: one dict validation
over six keys per assign, no extra GitHub request; measured
`timings_ms` in the assign result/audit remains the overhead record.

## STATUS seq regression recovery + canonical inbox #315 (28/12/2026)

STATUS #15 stood at `seq=2247` (updated 11:21+07) while the registry
checkpoint was 2248: an assign had reserved/checkpointed seq 2248
before its comment step, then failed there (coordination inbox Issue
#259 had just been locked at 2,500 comments), so STATUS was never
written at 2248. The regression guard then refused every later assign
under a different `event_id`, deadlocking assignment with STATUS
stale. Rules now enforced in `lead_automation.py`:

- Canonical inbox is Issue #315 (`CANONICAL_INBOX_ISSUE`). Assign to
  a legacy locked inbox (#141/#259), or a non-positive/non-int issue,
  is refused before any expectation or seq reservation, audit-logged
  as `legacy_locked_inbox` with the canonical inbox named.
- A checkpoint gap recovers only with registry proof every seq in
  `(status_seq, known_max]` was reserved but never published:
  expectations reserving each seq still in
  `expectations_written`/`comment_posted`, no STATUS-reached phase,
  no `status_seen_seq` inside the gap. The recovering assign writes
  `known_max + 1`, never a seq at or below the checkpoint; the
  failed events' expectations stay armed so the watchdog still
  alerts on them. Audit: `assign_seq_regression_recovered`.
- Follow-up 13:30+07 same day (assign Flex still refused after the
  one-seq fix): successive comment-step failures and same-event
  retries reserve successive seqs, so the gap can exceed one seq --
  bounded multi-seq gaps (<= 16) recover when every seq is proven
  as above, and `upsert_expectation` preserves
  `reserved_status_seqs` history plus phase/seq instead of erasing
  the proof, with the phase recorded per seq
  (`reserved_status_seq_phases`): a seq that reached STATUS
  (`status_updated`/`signal_emitted`/`status_seen_in_reconcile`)
  stays published proof forever and a later pre-STATUS retry at a
  newer seq never launders it into unpublished proof; legacy
  history seqs without a recorded phase are unproven. Corrupt
  registry shapes (non-list/non-record expectations, corrupt
  `reserved_status_seqs`/phase history, wrong-typed upsert args)
  fail closed: the diagnostic returns structured blockers and
  `upsert_expectation` raises `ValueError` before any mutation --
  never `AttributeError`/`TypeError`. A completed-event tombstone
  inside the gap is not
  publication proof (`complete_event` tombstones at the checkpoint
  max whatever STATUS published) and no longer blocks a fully
  proven gap. Dry-run assigns write no registry/checkpoint.
- Every other regression (unproven seq in the gap, published
  proof, corrupt registry) still fails closed with zero writes and
  a structured `seq_regression_diagnostic` (seq, checkpoint, gap,
  blockers, proven/unproven seqs, tombstone seqs, phases at
  checkpoint, next_step) in the audit, the stale-STATUS alert and
  the raised `ValueError`. Lead can run the read-only
  `seq-regression-diagnostic --status-seq <seq>` CLI on the
  deployed registry and report that JSON on Issue #315 instead of
  sharing the registry file. Reconcile/fetch stale-STATUS skips return a deduped
  `alert` payload (`status_seq_regression:<seq>:<known_max>`) so the
  hook/watchdog caller alerts once per regression instead of staying
  silent; equal seq reconciles normally.

Fault injection: `test_seq315_*` in `test_lead_automation.py` replays
2247/2248 recovery, multi-seq reserved gap with Flex token `f`
emit and next assign, same-event retry reservation history,
tombstone-at-checkpoint, diagnostic blockers with zero writes,
dry-run reserving nothing, upsert preserving proof,
corrupt-registry diagnostic/CLI, corrupt upsert history,
published-seq-not-laundered-by-retry,
published/unproven gaps, legacy-inbox refusal, comment-step
failure then recovery, and stale-reconcile alert dedupe.
Residual: deployed Lead copy sync/canary after QA PASS + Lead merge
is a separate step; merging alone does not deploy this.

## Inbox rotation headroom (Issue #315)

Coordination inboxes lock at 2,500 comments (#141, #259). Headroom
helpers in `lead_automation.py`: `inbox_headroom` levels ok < 2,000,
warn >= 2,000, rotate >= 2,300, locked >= 2,500, with measured
comments/hour and ETA to the ceiling from caller-supplied samples
(malformed counts/samples fail closed). `inbox_rotation_alert`
names owner, recipient and deadline and dedupes per
`inbox_headroom:<issue>:<generation>:<level>`.
`claim_inbox_rotation` lets exactly one successor win a generation
(winner replay idempotent, loser learns the winning successor,
stale generation refused). The canonical pointer carries
generation + version; stale-generation or wrong-version pointers
fail closed. `assign(..., inbox_comment_count=...)` runs
`inbox_preflight` before any expectation/seq reservation: rotate,
locked, legacy or stale-pointer inboxes refuse with an audit
record instead of failing at the comment step.

Corrupt state fails closed everywhere: an existing rotation record,
a headroom record passed to the alert, and pointer fields are fully
validated (exact field set, strict int for issue/generation/version/
count — bool, float, string, NaN/Inf and negative values refused,
successor must pass the pointer rules and match the stored pointer,
level/remaining/rate/ETA must be mutually consistent). Corrupt
records raise `ValueError` with zero writes; they never surface as
`KeyError`/`TypeError`, a silent no-winner rotation, or a legacy/
string successor returned as the winner.

Fault injection: `test_headroom_*` covers levels, measured
rate/ETA, alert owner/recipient/deadline/dedupe, stale pointer,
one-successor-wins, preflight refusal with zero writes, and corrupt
successor/alert/pointer records (QA FAIL 8140384974).
Residual: caller must supply the live comment count/samples and the
rotation owner must create the successor; deployed Lead copy
sync/canary after QA PASS + Lead merge is a separate step.

## Chunked exact-bytes sync (Issue #315)

Large blobs fetched through Composio repository-content return only
`data_preview` with truncated content; never assemble a preview.
Use the raw-content path (signed URL, downloaded promptly, never
republished) or chunked transfer, and verify with
`chunked_sync.py`: preview rejection, per-chunk
index/offset/length/sha256, whole-file bytes+sha256, bounded
resume/retry, fail-closed zero writes. The coordinator/registry
recovery contract (published seq 2247, checkpoint 2248, recovery
2249) lives in `docs/agents/coordinator-registry-recovery.md`;
the real coordinator must be published to Git by Lead.
Preview rejection is iterative and bounded (depth/node caps plus
ancestor cycle detection): cyclic, deeply nested or oversized
payloads raise `ChunkedSyncError`, never `RecursionError`
(QA FAIL 8141268462).

## Coordinator + durable registry (Issue #315)

`coordinator.py` is the published coordinator/registry recovery module:
`Coordinator(registry_path)` exposes `assign`, `publish_status`,
`emit_token`, `registry_checkpoint` (the contract checked by
`chunked_sync.validate_coordinator_contract`) plus `rotate_inbox`.
Registry state persists atomically (tmp + fsync + rename + dir fsync)
with a sha256 checksum; corrupt/truncated/duplicate-key state fails
closed with zero writes. `assign` reserves and persists the next seq
before publish, so a crash leaves a proven reserved-but-unpublished
seq; recovery skips only proven gaps and never writes a seq at or
below the checkpoint. Legacy locked inboxes (#141/#259) and stale
inbox pointers are refused before any write; token emission is
idempotent per event. Tests: `test_coordinator.py`.

## Trace-ingest inbox #315 + watchdog subcommands (Issue #315)

Event `platform-watchdog-trace315-subcommands-20261228-1727`. The
production coordination inbox is Issue #315, but the deployed Lead
hook still trace-fetched #259 and called
`watchdog.py comments-to-traces` / `prune-pending` subcommands the
deployed watchdog did not have (`rc=2 invalid choice`), so
CLAIM/HEARTBEAT/DONE traces on #315 never entered the watchdog
unless Lead wrapped comments by hand. Canonical fix:

- `watchdog.py comments-to-traces --comments-file <file> --out <file>`
  accepts a bare GitHub comments page, `{"comments": [...]}` and/or
  `{"issue_comments": [...], "pr_comments": [...]}` and writes
  `{"traces": [...]}` for `check --traces-file`. Malformed input
  fails closed (`rc=2`, JSON error, previous `--out` untouched).
- `watchdog.py prune-pending --pending <file> --expectations <file>
  [--traces-file <file>] --fresh-alerts-file <file>` prunes only
  alerts whose event is DONE/terminal or superseded by a newer
  progress trace (generation-scoped; a schema-invalid heartbeat
  prunes nothing), keeps every still-actionable alert, and merges
  fresh alerts deduplicated by `alert_key`. Malformed
  pending/expectations/traces/fresh input fails closed (`rc=2`,
  pending file byte-identical — never rewritten empty).
- `elementals-status-hook-pilot.sh` trace-fetches the active inbox
  #315 (legacy #259 only while an expectation still references it;
  `INBOX_ISSUES` overrides), conditional GET with ETag/304 cache
  reuse, throttled by `TRACE_FETCH_INTERVAL_S` (default 55s),
  403/429/other errors keep the cache. It converts via
  `comments-to-traces`, passes `--traces-file` into `watchdog check`
  before the alert/coordinator decision, then runs `prune-pending`
  with the check's fresh alerts. The hook only calls a subcommand
  the deployed watchdog lists in `--help`
  (`watchdog_subcommand_missing` is logged otherwise).

Fault injection: `TraceIngest315Subcommands` in `test_watchdog.py`
(CLAIM/HEARTBEAT/DONE #315 ingest before alert, Flex without CLAIM
still actionable/`report_to_hao`, malformed comments/pending
fail-closed untouched, prune DONE/newer-trace, fresh merge dedupe,
hook subcommands exist).

Deployed-sync/canary after QA PASS + Lead merge (separate assign;
this PR does not sync the deployed Lead watchdog/hook): sync
`watchdog.py` + `elementals-status-hook-pilot.sh` exact bytes and
verify sha256 against the merged head, then canary on the Lead
machine: `comments-to-traces` on fetched #315 comments,
`prune-pending` on the real pending file, and `watchdog check`
with the #315 traces file before the alert decision;
`card_count_routine=0`.
