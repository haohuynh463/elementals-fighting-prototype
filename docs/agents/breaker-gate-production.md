# Breaker gate production decision

Issue #259, event `presentation-breaker-gate-production-20261227-0027`.
Gate: `tools/agents/lead_decision_gate/lead_decision_gate.py`.
Tests: `tools/agents/lead_decision_gate/test_lead_decision_gate.py`.

The gate is read-only: it never sends a signal, never assigns work and
never deploys or rearms MuseKnock. Lead (the caller) calls it before
issuing a controlled/experimental signal and acts on the machine
decision. `official_percent` is untouched by this gate.

## Inputs

1. Breaker/queue observer report JSON (status, alerts, breaker
   remaining/limit, github_attempts/github_limit, queue depth and
   oldest age, observed ages, `read_only: true`,
   `signal_sent: false`, `breaker_overridden: false`).
2. Worker/request JSON (`schema_version: 1`, fresh `observed_at` with
   timezone, `idle_seconds`, `backlog_ready`, optional
   `signal_kind`, optional Lead `override`).

`signal_kind` is `controlled` (default, backward compatible),
`experimental` or `essential`. Any other value fails closed.

## Production rules

Boundary values themselves do not trigger.

| Condition | Decision | Exit |
|---|---|---|
| `remaining < 20` of 200, controlled/experimental | `deny` | 1 |
| `github_attempts > 80` of 100, controlled/experimental | `deny` | 1 |
| Breaker breach, `essential` signal | `allow` + alert | 0 |
| Valid explicit Lead override (below) | `allow`, `override_applied: true` | 0 |
| Invalid override (below) | `fail_closed`, `override_rejected` | 2 |
| Oldest queue age `> 60s` | `escalate` + alert | 3 |
| Worker idle `> 900s` with ready backlog | `escalate` | 3 |
| Stale/malformed/inconsistent observer or worker state | `fail_closed` | 2 |
| None of the above | `allow` | 0 |

The observer limits must be exactly remaining limit 200 and GitHub
limit 100; a report with other limits is inconsistent with the
production thresholds and fails closed instead of silently rescaling
the 20/200 and 80/100 rules. Deny takes precedence over escalate.

Queue age over 60s sets the machine alert fields
`report_to_hao: true` and `actionable: true`, both at the top level
and under `alert` (with `alert.reasons`). At exactly 60s both are
`false`. A breaker override applied and an essential signal crossing
a breaker threshold also set the same alert fields, so Hào sees every
production exception in one shape. Fail-closed output also carries
`report_to_hao: true` / `actionable: true`.

## Lead override contract

An override only exists in the worker/request input. An `override`
field in the read-only observer report never authorizes anything
(reported as `override_ignored: true`).

A valid override must carry all of:

```json
{
  "approved_by": "Lead",
  "explicit": true,
  "attempt_budget": 1,
  "breaker_before": {"remaining": 19, "github_attempts": 12},
  "breaker_after": {"remaining": 18, "github_attempts": 13},
  "reason": "optional non-empty string"
}
```

- `attempt_budget` is a positive strict int (bool/float/string are
  rejected) and must not exceed breaker `remaining`.
- `breaker_before` must match the observer's current `remaining` and
  `github_attempts` exactly, so a stale override cannot be replayed
  against a newer breaker state.
- `breaker_after` is the projection for exactly that budget:
  `remaining` decreases by the budget and `github_attempts`
  increases by the budget.
- Missing budget/before/after, a non-Lead approver, a non-explicit
  approval, or any inconsistency is rejected fail-closed with
  `reason: override_rejected` (exit 2). It is never silently ignored
  and never degrades into an allow.
- A valid override waives only the breaker deny. It does not waive a
  queue-age or idle escalate; in that case `override_applied` stays
  `false` so the caller cannot misread the report as permission to
  send.
- When the decision is `allow` with `override_applied: true`, the
  report echoes the validated override and sets
  `breaker_overridden: true` and `overridden_reasons`. The caller
  must record the actual breaker before/after when it sends; the
  gate itself sends nothing (`signal_sent: false`).

## CLI

```bash
python3 tools/agents/lead_decision_gate/lead_decision_gate.py \
  --observer observer.json --worker worker.json
```

Exit codes: `0` allow (including a valid Lead override), `1` deny,
`2` fail_closed, `3` escalate. Output is always one JSON object on
stdout, including for corrupt JSON, invalid UTF-8, duplicate keys,
stale/malformed observer state and invalid overrides; no traceback is
printed for those cases.

## Fault-injection coverage

`test_lead_decision_gate.py` covers remaining 20/19, GitHub attempts
80/81, queue age 60/61 with the alert fields, experimental vs
essential signals, valid Lead override, override missing
budget/before/after/approver/explicit, non-Lead override, invalid or
over-remaining budget, stale `breaker_before`, inconsistent
`breaker_after`, override not waiving queue escalate, production
limits 200/100, stale/malformed observer and worker state, and the
CLI exit codes above.

## Residual caller wiring

This slice makes the gate production-decision-ready; it does not wire
a live caller. Remaining caller work for Lead/Platform: capture a
fresh observer report, build the worker/request JSON with the real
`signal_kind`, call the gate before every controlled/experimental
signal, honor deny/escalate/fail-closed without sending, surface
`report_to_hao`/`actionable` alerts, and record actual breaker
before/after for any override actually used. No watchdog/takeover
code, snapshot data, deploy or MuseKnock rearm is changed here.

## Caller adapter (canonical wiring seam)

`tools/agents/lead_decision_gate/caller_adapter.py` (Issue #259,
event `presentation-breaker-caller-wiring-mainff81701-20261227-1107`)
is the caller-side seam: `CallerAdapter(sender).send_signal(observer,
request, idempotency_key, now=...)` calls the gate before any
controlled/experimental signal and invokes the sender callback only
on `allow`. Deny, escalate, fail-closed, malformed/stale observer
state, a gate exception and a sender exception never trigger an
additional send; every outcome is one JSON evidence dict with
`decision`, `signal_sent`, `sender_outcome`, `gate_report`,
`report_to_hao`/`actionable` (surfaced when queue age exceeds 60s or
the gate requires it), `attempt_budget`, `breaker_before`/
`breaker_after` (sender-observed only when the callback returns a
valid canonical breaker view, otherwise the gate/override
projection, named in `breaker_after_source`) and measured `overhead_ms`. A duplicate
idempotency key never sends twice, including after a sender
exception whose outcome is unknown. Lead override is honored only
through the gate contract above; the adapter never rearms, deploys
or sends a real signal itself. Its CLI is a canary: the sender only
records the payload and reports `real_signal_sent: false`, with exit
codes 0 allow / 1 deny / 2 fail_closed / 3 escalate.

Fault-injection coverage in `test_caller_adapter.py`: remaining
20/19, GitHub attempts 80/81, queue age 60/61 with alert surfacing,
essential vs controlled/experimental under breach, stale/malformed
observer and request, gate exception and malformed gate report
(including wrong-typed subfields: `alert`/`observer`/`override`
objects, `reasons`/`alert.reasons` lists of strings, strict-integer
`remaining`/`github_attempts` with booleans rejected, and a finite
numeric queue age -- each returns `fail_closed` /
`malformed_gate_report` evidence with the sender never called and
no exception escaping `send_signal`). Numeric seam fields also have
a deterministic range contract (event
`presentation-fix-breaker-huge-int-seam-20261227-1322`, after a
canary found `observer.remaining=10**30` reaching the sender):
`observer.remaining` and `breaker_before`/`breaker_after.remaining`
must be strict ints in [0, 200], `attempt_budget` a strict int in
[1, 200], `github_attempts` (observer and breaker views) and
`queue_depth` strict ints in [0, 100000], `observer.limit` /
`observer.github_limit` exactly 200 / 100, and
`queue_oldest_age_seconds` a finite number in [0, 31536000].
Huge-int, negative or over-cap values return `fail_closed` /
`malformed_gate_report`, `signal_sent: false`, sender 0 calls;
regression fault-injection covers every numeric field plus the
valid range boundaries. Non-finite values (NaN/Infinity/-Infinity)
in any of the 11 numeric seam fields likewise fail closed, and the
echoed `gate_report` evidence sanitizes them to the string names
`"NaN"` / `"Infinity"` / `"-Infinity"`, so the evidence is strict
JSON (`json.dumps(evidence, allow_nan=False)` never raises);
regression covers all 11 fields x 3 non-finite values. Strict
presence at every level is also required (Lead adjudication, event
`presentation-update-pr295-postmerge-20261227-1718`, after QA found
missing non-numeric seam fields still reaching the sender): the
report must carry every canonical field -- decision, all reason
lists, `signal_kind`, `thresholds` (all six), `observer` (all nine
incl. observed-age values and `alerts`), `worker` (all six),
`override`/`override_applied`/`override_ignored`, `alert`
(`report_to_hao`/`actionable`/`reasons`), `report_to_hao`,
`actionable`, `read_only`, `signal_sent`, `breaker_overridden` --
and an override object (present or applied) all of
`approved_by`/`explicit`/`attempt_budget`/`breaker_before`/
`breaker_after`/`reason` (reason may be null, but must be present),
breaker views each with `remaining`/`github_attempts`. No defaulting
or coercion; unknown/extra fields at report, thresholds, observer,
worker, alert, override or breaker-view level (including an extra
NaN or huge-int) are rejected the same way, sender 0 calls. A
sender-returned `breaker_after` is promoted to
`breaker_after_source: sender_observed` only after the same strict
shape/range validation; a malformed observed view (missing/extra,
huge-int, NaN/Infinity, string, bool/float, `{}`) keeps the
projected evidence, adds `sender_breaker_after_malformed` to
`alert_reasons` with `report_to_hao`/`actionable`, and the evidence
stays strict JSON. Regression covers missing every canonical field (53 paths),
missing numeric 11/11, extra at every level and malformed sender-observed
views.
Sender exception with no
resend, valid Lead override with breaker
before/after evidence, missing/wrong/stale/non-Lead override,
override not waiving queue escalate, duplicate idempotency key,
missing key/sender, sender-observed breaker-after and the canary
CLI. Measured adapter overhead is sub-millisecond per call.

Residual: sender-response id validation has no contract yet -- the
adapter records `sender_result` verbatim and suppresses a duplicate
key in memory even when the sender response carries a wrong/missing
id, so Lead must decide whether id validation is required before
suppression. This lands the canonical adapter/canary, not a deployed
live caller for the whole team. Production closure still needs each
real caller (Lead flow) to capture a fresh observer report, build
the request with the real `signal_kind`, route sends through this
adapter with a stable idempotency key, and sync/canary that caller;
until then do not claim production-closed.
