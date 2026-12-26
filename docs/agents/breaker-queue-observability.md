# Breaker/Queue Observability (read-only observer)

Issue #141, event `gameplay-breaker-queue-observability-20261226-0835`,
work_key `gameplay:infra:breaker-queue-observability:v1`.

`tools/agents/breaker_queue/observe_breaker_queue.py` is a read-only
observer for the breaker/queue gate. It reads breaker state and queue
state from two JSON files, computes remaining budget, GitHub attempts
and oldest queue age, and prints one machine-readable JSON object. It
never sends a signal and never overrides the breaker
(`signal_sent: false`, `breaker_overridden: false` in every report).

This is not a production claim: the observer only counts as deployed
after QA PASS on the exact PR head, Lead merge, and a deployed-sync
check of the files the coordinator/watchdog actually runs.

## Enforcement point, owner, expiry

- Enforcement point: the coordinator/watchdog that already owns the
  breaker gate calls this observer before any controlled/experimental
  signal decision and treats its exit code as an input to that
  decision. The observer itself enforces nothing and changes no state.
- Owner: Dev-Gameplay owns this observer slice; Lead owns the breaker
  gate policy (thresholds below) and the decision to wire the observer
  into the coordinator/watchdog.
- Expiry: this slice expires when Lead replaces it with a wired-in
  enforcement point or closes the breaker gate; until then the
  thresholds and schema below are the contract, and any change needs a
  new Issue #141 slice with QA verdict on the exact head.

## Input schema

Breaker state (`--breaker` file), timestamps ISO 8601 with timezone:

```json
{
  "schema_version": 1,
  "observed_at": "2026-12-26T08:35:00+07:00",
  "remaining": 42,
  "limit": 200,
  "github_attempts": 12,
  "github_limit": 100
}
```

`remaining` (int, 0..limit) and `github_attempts` (int >= 0) are
required; `limit` defaults to 200 and `github_limit` to 100.

Queue state (`--queue` file); `entries` is required and may be empty:

```json
{
  "schema_version": 1,
  "observed_at": "2026-12-26T08:35:00+07:00",
  "entries": [
    {"id": "evt-1", "enqueued_at": "2026-12-26T08:34:30+07:00"}
  ]
}
```

## Alert thresholds and exit codes

Boundary values themselves are OK; alerts fire strictly past them:

| Condition | Alert code |
| --- | --- |
| `remaining < 20` (of 200) | `remaining_below_threshold` |
| `github_attempts > 80` (of 100) | `github_attempts_above_threshold` |
| oldest queue age `> 60s` | `queue_age_above_threshold` |

- Exit `0`, `status: "ok"` — no alert.
- Exit `1`, `status: "alert"` — one or more alerts; the report lists
  every alert plus the computed `breaker` and `queue` metrics.
- Exit `2`, `status: "fail_closed"` — the observer could not trust the
  input, with a machine-readable `reason`: `unreadable_input`,
  `corrupt_json` (including non-UTF-8 bytes and pathologically nested
  JSON — never a traceback), `unsupported_schema_version`,
  `invalid_schema`, `missing_or_invalid_field`, `value_out_of_range`,
  `invalid_timestamp`, `timestamp_without_timezone`,
  `timestamp_in_future` (beyond `--future-skew-seconds`, default 30),
  `stale_state` (older than `--max-age-seconds`, default 300),
  `duplicate_queue_id`, or `invalid_tuning`. Callers must treat exit 2
  as "do not proceed", never as "all clear".

Fail-closed strictness (QA FAIL PR #247, F1–F3): `schema_version` must
be the strict JSON int `1` — `true` and `1.0` are rejected as
`unsupported_schema_version` even though they equal 1 in Python.
`--max-age-seconds` and `--future-skew-seconds` must be finite numbers
`>= 0`; `nan`/`inf`/negative tuning is rejected as `invalid_tuning`
(exit 2) so it can never silently disable the stale/future checks.

## How the coordinator/watchdog calls it

```bash
python3 tools/agents/breaker_queue/observe_breaker_queue.py \
  --breaker <breaker-state.json> \
  --queue <queue-state.json>
# optional, for tests/replay: --now 2026-12-26T08:35:00+07:00
# optional tuning: --max-age-seconds 300 --future-skew-seconds 30
```

The caller writes the two state files from its own breaker/queue
sources, runs the observer, parses the single JSON line on stdout, and
applies the existing gate policy: stop controlled/experimental signals
when `remaining < 20/200` or `github_attempts > 80/100`, and alert a
human/coordinator when the queue age exceeds 60s or the observer
fail-closes. Writing the state files and acting on the report stay
with the caller; this slice does not modify `lead_automation`,
watchdog, or any deployed MuseKnock component.

## Tests

```bash
python3 tools/agents/breaker_queue/test_observe_breaker_queue.py
```

Fault-injection coverage: boundary values 20/80/60 (OK) vs 19/81/61
(alert), corrupt JSON, non-UTF-8 and deeply nested JSON files,
missing/mistyped fields, unknown/bool/float schema version, NaN/Inf/
negative CLI tuning, future and stale timestamps, duplicate queue ids,
empty queue (valid), and CLI exit codes 0/1/2.
