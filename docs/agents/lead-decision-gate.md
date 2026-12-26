# Lead decision gate (breaker + idle)

Read-only decision gate Lead calls **before** issuing a signal or
assigning work (Issue #141, event
`gameplay-lead-decision-gate-20261226-0900`). It consumes the
breaker/queue observer report (PR #247,
`tools/agents/breaker_queue/observe_breaker_queue.py`) plus a supplied
worker idle/backlog state, and prints one machine-readable JSON
decision: `allow`, `deny`, `escalate` or `fail_closed`. It never sends
a signal, never assigns work and never overrides the breaker.

## Enforcement point

- **Where:** Lead (or its automation) runs the gate immediately before
  `assign`/`signal`. `allow` (exit 0) is the only outcome that may
  proceed; `deny` (exit 1) must not be overridden by any caller flag;
  `escalate` (exit 3) routes to Lead/Hào attention instead of a new
  signal; `fail_closed` (exit 2) means the inputs cannot be trusted
  and no signal may be issued from them.
- **Owner:** Dev-Gameplay owns this slice's code/tests; Lead owns the
  threshold policy and the wiring into its assign/signal path.
- **Expiry:** review thresholds and this enforcement point when the
  breaker limits change, when the observer report schema changes, or
  by 2027-01-26, whichever comes first.
- **Status:** not production until QA PASS on the exact head, Lead
  merge, and deployed sync of the merged bytes. This slice does not
  modify `lead_automation`, the watchdog, or any deployed MuseKnock
  component.

## Usage

```bash
python3 tools/agents/lead_decision_gate/lead_decision_gate.py \
  --observer observer-report.json \
  --worker worker-state.json
# optional: --now <ISO8601 with timezone> --max-age-seconds 300 \
#           --future-skew-seconds 30
```

Exit codes: `0` allow, `1` deny, `2` fail_closed, `3` escalate.

## Inputs

### Observer report (`--observer`)

Exactly the JSON printed by the breaker/queue observer: `status`
(`ok`/`alert`), `alerts`, `breaker.remaining` / `limit` /
`github_attempts` / `github_limit` / `observed_age_seconds`,
`queue.depth` / `oldest_age_seconds` / `observed_age_seconds`, and
`read_only: true`, `signal_sent: false`, `breaker_overridden: false`.
The caller may add a top-level `observed_at` (ISO 8601 with timezone)
when capturing the report; when present it is freshness-checked.
Freshness is otherwise enforced through the report's own
`observed_age_seconds` values (stale above `--max-age-seconds`,
default 300s). An observer report with `status: fail_closed`, or whose
`alerts`/`status` disagree with its own metrics, is rejected
fail-closed — the gate never decides from an inconsistent report.

### Worker state (`--worker`)

```json
{
  "schema_version": 1,
  "observed_at": "2026-12-26T09:00:00+07:00",
  "worker_id": "Dev-Gameplay",
  "idle_seconds": 120,
  "backlog_ready": true,
  "backlog_ready_count": 2
}
```

`schema_version` must be the strict int `1` — `1.0`, `true` and `"1"`
are rejected fail-closed. `observed_at` (timezone required),
`idle_seconds` (int ≥ 0) and
`backlog_ready` (bool) are required; `worker_id` is optional;
`backlog_ready_count` is optional but must agree with `backlog_ready`
when present.

## Decision rules

Boundary values themselves do not trigger.

| Decision | Condition | Reasons |
| --- | --- | --- |
| `deny` (exit 1) | `remaining < 20` or `github_attempts > 80` | `remaining_below_threshold`, `github_attempts_above_threshold` |
| `escalate` (exit 3) | oldest queue age `> 60s`, or worker idle `> 900s` while backlog ready | `queue_age_above_threshold`, `worker_idle_with_ready_backlog` |
| `allow` (exit 0) | none of the above | — |
| `fail_closed` (exit 2) | corrupt/unreadable JSON, invalid UTF-8, duplicate JSON keys, excessively nested JSON, missing or mistyped field (incl. bool-as-int), non-strict/unknown `schema_version`, non-finite (NaN/Inf), negative or bool age/CLI tuning (`--max-age-seconds`/`--future-skew-seconds`, in every spelling: separated `-inf`/`-nan`, `+inf`, `--flag=-inf`, overflow `1e999`; always one-line JSON `invalid_tuning`, empty stderr, never argparse usage text), inconsistent observer/worker state, naive/future/stale timestamp | machine-readable `reason` + `detail` |

- **No override:** an `override` field in either input is ignored
  (reported as `override_ignored: true`) and never changes a `deny`.
- **Precedence:** `deny` beats `escalate`; when both apply, the report
  lists `deny_reasons` and `escalate_reasons` separately and
  `reasons` contains both.
- Idle over 900s with no ready backlog is `allow` (nothing is waiting
  on that worker).

## Output

One JSON object: `decision`, `reasons`, `deny_reasons`,
`escalate_reasons`, `thresholds`, the validated `observer` and
`worker` metrics, `override_ignored`, and `read_only: true`,
`signal_sent: false`, `breaker_overridden: false` on every outcome,
including `fail_closed` (which carries `reason` + `detail` instead).

## Overhead

Measured locally on the implementing run: `decide()` median
0.027 ms, p95 0.036 ms (n=2000, in-process, no I/O, 0 requests). The
gate is pure validation over two small JSON objects; CLI startup
dominates.

## Tests

```bash
python3 tools/agents/lead_decision_gate/test_lead_decision_gate.py
```

46 fault-injection tests: boundaries 19/20, 80/81, 60/61 and 900/901,
idle-without-backlog allow, deny-over-escalate precedence, override
ignored, corrupt JSON, missing/wrong fields, bool-as-int,
out-of-range values, inconsistent observer alerts and worker backlog
count, unknown schema version, and naive/future/stale/invalid
timestamps, plus CLI exit codes 0/1/2/3. QA FAIL `8083080891`
regression coverage: strict-int `schema_version` (`1.0`/`true`/`"1"`),
NaN/Inf/negative/bool ages and CLI tuning, invalid UTF-8,
duplicate keys and deep nesting — all fail-closed exit 2 JSON with
no traceback (unit + CLI).
