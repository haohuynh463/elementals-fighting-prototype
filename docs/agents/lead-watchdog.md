# Lead watchdog — expectation registry + trace-ingest watermark

Issue #259, event `platform-watchdog-expectation-trace-20261228-1104`.
Code: `tools/agents/lead_watchdog/watchdog.py`,
tests: `tools/agents/lead_watchdog/test_watchdog.py`.

## Why

Pickup sync on main `cf576d4` measured Platform pickup at 262s
(target ≤60s; Presentation 75s, QA 88s, Gameplay 148s, Content 234s).
Two watchdog failure modes make that worse and unfair:

1. **Expectation loss** — an assignment is still active but the
   watchdog no longer holds an expectation for it, so an overdue
   worker is never pinged (silent stall).
2. **Trace-lag ping oan** — the worker already posted CLAIM /
   HEARTBEAT, but trace ingest is lagging, so the watchdog pings a
   worker who is not actually late.

## Contract

`ExpectationRegistry` is pure and deterministic: no I/O, no network.
The caller feeds ASSIGN records and worker trace events
(`claim` / `heartbeat` / `pr` / `blocked` / `done` / `accept`, each
with `event_id`, `fence`, monotonic `seq`, timestamp), proves ingest
freshness with `note_trace_ingest` on empty polls, and asks
`evaluate(now, active_assignments)` for decisions.

Invariants (all fail-closed):

- **Active assignment keeps its expectation.** Duplicate
  registration at the same `(event_id, fence)` returns the existing
  expectation untouched — `assigned_at`, ack and trace progress are
  never reset. A stale lower-fence replay raises. Snapshot/restore
  round-trips active expectations; a corrupt snapshot raises instead
  of silently returning an empty registry.
- **Expectation missing is explicit.** If `evaluate` is told an
  assignment is active but no expectation exists, the decision is
  `rebuild_expectation` — never a worker ping, never silence. A
  trace for an unknown `event_id` returns `missing_expectation` and
  does not advance the watermark.
- **DONE/ACCEPT close only at the matching fence.** A stale-fence
  DONE/ACCEPT from a superseded round does not close the active
  expectation. Duplicate DONE/ACCEPT is idempotent, and a closed
  expectation is a tombstone: same/lower-fence assignment replay
  does not resurrect it; only a strictly higher fence reopens.
- **Trace lag defers pings.** `evaluate` suppresses overdue pings
  (`defer_trace_lag`) while the trace-ingest watermark is older
  than `max_trace_lag_s` (default 120s) or unknown, because the
  missing CLAIM/HEARTBEAT may already exist upstream. With a fresh
  watermark, ACK overdue (>60s) and heartbeat overdue (>300s)
  produce `ping` as before.
- **No regression.** Duplicate and out-of-order (`stale_seq`) trace
  events never move `last_trace_at`, `last_trace_seq` or the ingest
  watermark backwards.
- **Malformed input fails closed at the boundary.** Every timestamp
  must be finite and non-negative (`NaN`/`Inf` rejected: NaN
  comparisons are always false and an infinite deadline never
  becomes overdue, so either would silently disable pinging).
  `restore()` type-checks the whole snapshot — watermark
  finite/int-or-null, `acked` a real bool, `last_trace_at` /
  `closed_at` finite-or-null, `last_trace_seq` int-or-null,
  `last_trace_kind` / `closed_by` enum-or-null, `seen_trace_keys`
  a list of strings, no unknown or duplicate keys — and raises
  `WatchdogError` instead of accepting corrupt state that would
  crash `evaluate()` later (QA FAIL PR #314, comment `8139303690`).

## Fault injection (tests)

`test_watchdog.py` injects: duplicate assignment after CLAIM,
stale-fence assignment replay, corrupt snapshot, expectation
missing (active assignment + ghost trace), stale-fence DONE,
duplicate DONE/ACCEPT, assignment replay after close, trace lag
with/without watermark, heartbeat overdue under fresh vs lagging
ingest, duplicate/stale-seq trace, watermark regression, and
duplicate snapshot records (closed wins at the same fence),
malformed snapshot fields of every type (string/bool/float/negative
watermark, trace and closed fields, inconsistent closed/active
records, unknown/duplicate keys, non-finite JSON literals), and
non-finite (`NaN`/`Inf`) times at every entry point.

Run: `python3 -m unittest tools/agents/lead_watchdog/test_watchdog.py`
or `python3 tools/agents/lead_watchdog/test_watchdog.py`.

## Non-goals

No live wiring, no GitHub calls, no merge of PR #200.
`official_percent` stays null / NOT_PUBLISHABLE. Wiring this
registry into the Lead watchdog loop is a separate Lead assignment.

## STATUS seq regression + canonical inbox (28/12/2026)

Companion contract in `tools/lead_automation/lead_automation.py`:
canonical coordination inbox is Issue #315; legacy locked inboxes
#141/#259 are refused before any expectation/seq reservation. A
checkpoint gap with registry proof every seq in it was
reserved-but-unpublished (STATUS 2247 vs checkpoint 2248, and
bounded multi-seq gaps from successive failures/retries) recovers
at `known_max + 1` with the failed events' expectations still
armed; a completed-event tombstone in the gap is not publication
proof. Phase proof is recorded per seq
(`reserved_status_seq_phases`): a published seq is never laundered
into unpublished proof by a later pre-STATUS retry, and corrupt
registry/upsert shapes fail closed with structured blockers /
`ValueError`, never a crash. All other regressions fail closed
with a structured
`seq_regression_diagnostic` (blockers, proven/unproven seqs,
next_step) in audit/alert/error, plus a read-only
`seq-regression-diagnostic` CLI for the deployed registry.
Dry-run assigns reserve nothing. Stale-STATUS reconcile/fetch
skips carry a deduped `alert` payload so the watchdog path is not
silent about a regressed STATUS.

## Inbox rotation headroom (Issue #315)

Warn at 2,000 comments, rotate at 2,300, ceiling 2,500, with
measured comment rate and ETA to the ceiling. Rotation alerts name
owner, recipient and deadline and dedupe per inbox+generation+
level; exactly one successor wins a generation; the canonical
pointer carries generation+version and stale pointers fail closed.
Assign preflight refuses rotate/locked/legacy/stale-pointer inboxes
before any expectation/seq reservation. Corrupt rotation/headroom/
pointer records (missing or unknown fields, bool/float/string/NaN
ints, inconsistent level/remaining/ETA, pointer mismatch) raise
`ValueError` zero-write instead of `KeyError` or a silent stall. See
`tools/lead_automation/README.md`.

## Trace-ingest inbox #315 + subcommands (Issue #315)

Event `platform-watchdog-trace315-subcommands-20261228-1727`: the
canonical hook trace-fetches the active inbox #315 (legacy #259
only while an expectation still references it) with ETag/304 +
throttle, converts comments via the canonical
`watchdog.py comments-to-traces --comments-file --out`, passes the
traces into `watchdog check` before any alert/ping decision, and
runs `watchdog.py prune-pending --pending --expectations
[--traces-file] --fresh-alerts-file` to prune DONE/newer-trace
alerts and merge fresh alerts by `alert_key`. Malformed input
fails closed (`rc=2`, previous traces/pending untouched, no
actionable alert deleted); the hook never calls a subcommand the
deployed watchdog does not list. After QA PASS + Lead merge, a
separate assign syncs watchdog+hook exact bytes/checksum to the
deployed Lead paths and canaries `comments-to-traces` +
`prune-pending` + `check` with #315 traces,
`card_count_routine=0`; this PR does not sync deployed Lead.
