# Watchdog alert freshness validator

Fail-closed snapshot validator (Issue #259) that classifies a
watchdog alert as `actionable`, `stale_replay`, `superseded` or
`inconsistent` before Lead pings anyone, so a replayed old alert
cannot trigger a duplicate ping/report.

- `validate_watchdog_alert_freshness.py` — reads one JSON snapshot
  (`--file <path>` or stdin), prints exactly one JSON line, exits 0
  for a well-formed snapshot (any classification) and 2 for invalid
  or inconsistent input. Never calls GitHub, never writes
  (`writes: 0`), never prints a traceback.
- `test_validate_watchdog_alert_freshness.py` — unittest suite:
  classification (including the anonymised real stale-replay case
  seq1131/07:18 vs seq1281/13:56), fault injection
  (duplicate-key/NaN/Infinity/deep/non-UTF8/huge-int/bool-as-int,
  naive or future timestamps, duplicate `alert_key`, duplicate,
  empty or mistyped `active_event_ids`) and deterministic mutation
  fuzz.

```bash
python3 tools/agents/watchdog_alert_freshness/validate_watchdog_alert_freshness.py --file snapshot.json
python3 tools/agents/watchdog_alert_freshness/test_validate_watchdog_alert_freshness.py
```

Schema, classification order, error codes and limits are documented
in `docs/agents/watchdog-alert-freshness.md`. This is a snapshot
classification gate only: it is not wired into the production
hook/watchdog yet, and the stale-hook incident stays open until that
wiring lands as its own event.

## Wiring canary (Issue #259, base main c2c7344)

- `build_canary.py` — builds a validator snapshot from a real
  `pending-hao-alerts` JSON payload plus a fresh STATUS body
  (`agent-status: seq=<n>`, `updated:`, `event_id:<token>` lines),
  runs the real validator on it, prints exactly one JSON line with
  `canary: true`, `production_closed: false`, `writes: 0`. Extra
  pending fields are ignored; duplicate `alert_key`, future
  `checked_at`, stale age > 900s, superseded events and malformed
  STATUS/pending input all fail closed through the validator.
- `test_build_canary.py` — fault injection: actionable,
  `stale_replay` (age/seq), `superseded`, duplicate `alert_key`,
  future `checked_at`, seq-ahead, missing STATUS seq/active events,
  empty alerts, corrupt/duplicate-key pending JSON via CLI.

```bash
python3 tools/agents/watchdog_alert_freshness/build_canary.py \
  --pending-file pending-hao-alerts.json --status-file status.txt
python3 tools/agents/watchdog_alert_freshness/test_build_canary.py
```

The canary proves the input path end to end; it is **not**
production-closed until a real hook/watchdog calls it before
pinging and records `classification`/`reasons`.

## Production caller adapter (Issue #259)

- `caller_adapter.py` — canonical decision point a production
  hook/watchdog calls **before** any ping/escalate/report. Input:
  pending `alert` payload + freshly fetched `current`
  (`checked_at`/`status_seq`/`active_event_ids`), optional
  `expectation`, `trace` (`ingest_status`, latest trace kind/time),
  `checked_at`, `max_alert_age_s`, `max_clock_skew_s`. It runs the
  freshness classifier first and returns machine-readable
  `classification` (`fresh|stale_replay|superseded|malformed|unknown`),
  `reasons`, `report_to_hao`, `ping_required`, `dedupe_key`,
  `event_id`, `checked_at`, `status_seq` and per-alert `decisions`.
- Fail-closed: malformed/wrong-type payload, trace ingest
  error/missing, `status_seq` regression versus the ledger
  high-water mark, future timestamps beyond clock skew and
  classifier exceptions never ping blind and never swallow the
  alert (`blocked: true`, `alert_preserved: true`, ledger does not
  mark it pinged, so a healthy retry can still ping exactly once).
- Idempotent dedupe ledger (`--ledger <path>`, flock + atomic
  replace + fsync): same `event_id+alert_key+status_seq+
  alert_checked_at` never pings twice, including concurrent
  callers; an alert first recorded `stale_replay`/`superseded`/
  heartbeat-suppressed reopens exactly once when a later call
  classifies it `fresh`; a real heartbeat/claim/done trace after
  the alert suppresses the ping and is recorded as evidence.
  Reservation is persisted before the caller pings;
  `confirm_ping`/`release_ping` settle it afterwards.
- `test_caller_adapter.py` — 17 fault-injection tests: fresh ping
  once + duplicate suppression, stale/superseded no ping, reopen
  once, malformed/unknown-field, trace ingest error/missing,
  ingest-lag then heartbeat, classifier crash, clock skew,
  status_seq regression, expectation mismatch, concurrent callers
  single ping, corrupt ledger, CLI exit codes, overhead shape.

```bash
python3 tools/agents/watchdog_alert_freshness/caller_adapter.py \
  --file payload.json --ledger ~/.elementals/watchdog-alert-ledger.json
python3 tools/agents/watchdog_alert_freshness/caller_adapter.py --benchmark
python3 tools/agents/watchdog_alert_freshness/test_caller_adapter.py
```

Order for the production caller: fetch fresh STATUS/trace ->
classify via this adapter -> reserve dedupe -> ping/escalate only
if `ping_required` -> confirm/release persist. Landing this adapter
is **not** production-closed: that still needs QA PASS exact-head,
merge to main, exact-bytes/checksum sync to each role's deployed
copy and a real canary run per role (see
`docs/agents/watchdog-alert-freshness.md`).
