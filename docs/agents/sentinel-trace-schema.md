# Sentinel trace schema + acceptance fixtures (Issue #259)

Event: `content-sentinel-trace-schema-fixtures-20261227-0215`;
QA FAIL fix `content-fix-pr276-qa-fail-20261227-0305` (8101963643).
Owner of this slice: Character/Content (schema, fixtures, sink proposal).
Owner of the canonical Sentinel helper + watchdog: Dev-Platform, after
PR #271. Independent QA verdict on the exact head before Lead merge.
`official_percent` stays null / NOT_PUBLISHABLE; PR #200 is not merged
by this work.

Code: `tools/lead_automation/sentinel_trace_schema.py`
(`validate_record`, `validate_chain`, `fallback_reduction_gate`,
`pickup_latency`, CLI exit 0/2 with one-line ASCII JSON).
Fixtures: `tools/lead_automation/test_sentinel_trace_schema.py`.

## Conditional START/EXIT schema (`sentinel-trace/1`)

| Field | START | EXIT |
|---|---|---|
| `schema_version`, `record_type`, `chain_id`, `run_id`, `previous_run_id`, `role`, `sentinel_version`, `sentinel_hash`, `started_at`, `poll_interval_seconds` (15–30), `max_runtime_seconds` (60–3600) | required | required, must match its START |
| `gap_seconds` | required; `null` only on chain start, else seconds since previous EXIT (tolerance 1s) | forbidden — gap belongs to the next START |
| `chain_start_reason` | required iff `previous_run_id=null` (`first_run`/`reinstall`/`chain_reset`/`recovery`), forbidden otherwise | forbidden |
| `gap_explanation` | required when `gap_seconds > 180` | forbidden |
| `ended_at`, `poll_count`, `exit_reason`, `event_id`, `wake_source`, `error_code` | forbidden | required (conditional nulls below) |
| `last_seen_token`, `last_seen_seq` | optional | required; non-null on event exit |

Conditional nulls on EXIT: `event_id` + `wake_source="sentinel"` only when
`exit_reason="event"` (any other wake_source on a real event is a trace
fault); `error_code` only when `exit_reason` is `error`/`duplicate`.
Timestamps are strict UTC ISO-8601 with `Z`; naive/offset forms reject.
Every shared field on EXIT must match its START exactly
(`exit_start_field_mismatch:<field>`, checked even when the record has
other errors), and one `sentinel_version` holds for the whole chain.
`poll_count` must be feasible on both sides for the elapsed duration
and poll interval (floor(duration/interval) - 1 .. + 2, one poll of
phase tolerance); a `timeout` exit before `max_runtime - interval`
rejects. `last_seen_seq` is bounded (<= 2^53-1) and never regresses
across START/EXIT or between runs; `gap_explanation`, when present,
must be a non-empty string at any gap size. No secret/credential
fields anywhere; `last_seen_token` is only a distinguishing token
(digits) or `sha256:<hex>`. Unknown or extra fields reject
(fail-closed), booleans are not ints, huge ints and wrong-typed
inputs reject as faults, never as exceptions. In particular an
out-of-range `poll_interval_seconds` (0, negative, huge, wrong type)
is `bad_poll_interval_seconds` and the poll-count/duration math is
skipped for it, so `validate_chain`, the gate and the CLI return a
fault / `pass=false` / exit 2 with one-line JSON instead of raising
`ZeroDivisionError`/`OverflowError` (QA FAIL 8102469551).

Chain rules: one `chain_id`/`role`/`sentinel_hash` per chain (optional
`expected_hash` pin), unique `(run_id, record_type)`, `previous_run_id`
links each START to the prior run, monotonic timestamps, and with a
`now` supplied: final EXIT older than the 180s grace without a next
START is `exit_without_rearm`; a START running past
`max_runtime + grace` without EXIT is `start_without_exit_overdue`.

## Shared trace sink — decision proposed at first checkpoint

Blocker to close at checkpoint: the sink must be readable by a watchdog
outside the role's own machine. Proposal (Lead/Dev-Platform to confirm
or replace in the canonical-helper assignment):

- **Sink**: a dedicated append-only GitHub branch `sentinel-trace`,
  one immutable file per record:
  `traces/<role>/<chain_id>/<run_id>.<START|EXIT>.json`. The file path
  is the idempotency key `run_id+record_type`; a second write to the
  same path with different bytes is a fault, identical bytes are a
  no-op retry. Local JSONL on the role machine is only a raw copy.
- **Retention**: 90 days on the branch, then Lead archives by chain;
  records are small JSON, no secrets, token only distinguishing/hash.
- **Clock**: all timestamps UTC `Z` from the emitting machine; watchdog
  also records its own `observed_at` and flags skew > 30s as degraded,
  never silently rewrites a record.
- **Watchdog location**: Lead's host (outside every worker machine),
  with a GitHub Actions scheduled job as second reader so a dead Lead
  host is itself visible. It validates each new record with this
  schema, tracks per-role chain state, and alarms on: missing EXIT
  past `max_runtime + 180s`, EXIT without re-arm past 180s,
  unexplained gap > 180s, invalid/duplicate record, hash drift.
- **Alarm destination**: one pointer comment on the coordination
  Issue (#259) plus the Muse connection channel to the role; alarm
  dedupe key `chain_id+run_id+alarm_kind`, re-alarm only on state
  change or after 15 minutes still-degraded.
- **Clear degraded**: only when a valid START+EXIT pair closes the
  gap (or a `gap_explanation` record is accepted by Lead) and the
  chain validates end-to-end again; clearing is itself recorded.

Until Dev-Platform ships the canonical emitter/watchdog, this schema is
advisory for live traces and enforced only on fixtures — do not claim
machine enforcement from this PR alone.

## Fallback-reduction gate (strict)

Cron/hook fallback for a role may be reduced only when, over the pilot
window: at least 4 consecutive accounted real runs, 100% of START
records have their EXIT accounted, zero unexplained missing records,
p95 `gap_seconds` <= 60s, and no unexplained gap > 180s. `now` is a
mandatory gate input (`gate_requires_now`): freshness is part of the
gate, a stale chain or a caller forgetting `now` fails closed, and
`now` before the last record rejects. A 95%-valid trace rate is too
loose and fails `fallback_reduction_gate`. The CLI mirrors the gate
verdict exactly: `ok` is `gate.pass` and the exit code is 0 only when
the gate passes (2 otherwise), so a watchdog reading only the exit
code never sees an unaccounted trace as success. The 180s figure is
the alarm grace, not the gate.

## Pilot + pickup latency

Pilot: at least 4 consecutive real runs including timeout/re-arm;
real event/error exits are recorded when they happen, the rest is
proven by fixtures — never force an incident. First real samples from
Character/Content: run 01:35–02:00+07 timeout (74 polls), re-arm,
event exit 02:13:07+07 (seq 1646, token 27546, 39 polls).

Pickup latency is measured per `wake_source` from
`assign_created_at`/`sentinel_exit_at`/`ack_at`/`claim_at`, reported as
n/median/p95. A sample whose wake_source contradicts its evidence
(e.g. cron with a sentinel exit, or an `ack_at` before
`sentinel_exit_at`) is excluded from statistics and recorded as a
trace fault; a duplicate wake after the first CLAIM is
`duplicate_no_claim`, counted but never averaged, and only counted
when it carries a valid `event_id` and monotonic timestamps.
Wrong-typed sample containers/fields are faults, never exceptions. Reference sample:
ASSIGN 02:10:59+07 → Sentinel exit 02:13:07+07 → CLAIM 02:14:29+07
(210s, wake_source=sentinel).
