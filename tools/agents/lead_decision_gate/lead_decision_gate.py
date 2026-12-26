#!/usr/bin/env python3
"""Read-only Lead decision gate (Issue #141, production slice #259).

Lead calls this gate before issuing a signal or assigning work. It
consumes two supplied JSON inputs and prints one machine-readable
decision object. It never sends a signal and never assigns work; it
only decides, including whether an explicit Lead breaker override is
valid enough for the caller to use.

Inputs:

1. Breaker/queue observer report, exactly as printed by
   ``tools/agents/breaker_queue/observe_breaker_queue.py`` (PR #247)::

       {
         "status": "ok" | "alert",
         "alerts": [...],
         "thresholds": {...},
         "breaker": {"remaining": 42, "limit": 200,
                     "github_attempts": 12, "github_limit": 100,
                     "observed_age_seconds": 3.0},
         "queue": {"depth": 1, "oldest_age_seconds": 30.0,
                   "observed_age_seconds": 3.0},
         "read_only": true, "signal_sent": false,
         "breaker_overridden": false
       }

   An optional top-level ``observed_at`` (ISO 8601 with timezone) may be
   added by the caller when capturing the report; when present it is
   freshness-checked. Freshness is otherwise enforced through the
   report's own ``observed_age_seconds`` values.

2. Worker idle/backlog state supplied by Lead::

       {
         "schema_version": 1,
         "observed_at": "2026-12-26T09:00:00+07:00",
         "worker_id": "Dev-Gameplay",          // optional string
         "idle_seconds": 120,                  // required int >= 0
         "backlog_ready": true,                // required bool
         "backlog_ready_count": 2,             // optional int >= 0,
                                               // must agree with
                                               // backlog_ready
         "signal_kind": "controlled",          // optional; controlled
                                               // (default) |
                                               // experimental |
                                               // essential
         "override": {                         // optional, see below
           "approved_by": "Lead",
           "explicit": true,
           "attempt_budget": 1,
           "breaker_before": {"remaining": 19,
                              "github_attempts": 12},
           "breaker_after": {"remaining": 18,
                             "github_attempts": 13}
         }
       }

Decision rules (boundary values themselves do not trigger):

  * ``deny``     -- for ``controlled``/``experimental`` signals,
    breaker ``remaining`` < 20 of 200 or ``github_attempts`` > 80 of
    100. Deny takes precedence over escalate. An ``essential`` signal
    is not denied by the breaker thresholds alone, but the breach is
    still reported and alerted (``report_to_hao``/``actionable``).
  * Override     -- a breaker deny may only be overridden by an
    explicit Lead override in the worker/request input carrying a
    positive ``attempt_budget`` plus ``breaker_before`` matching the
    observer exactly and projected ``breaker_after``
    (remaining decreases and github_attempts increases by exactly the
    budget). A valid override yields ``allow`` with
    ``override_applied``/``breaker_overridden`` true; the caller must
    still record the actual before/after when it sends. Any other
    override (bare ``true``, non-Lead, missing budget/before/after,
    stale before, inconsistent after, budget above remaining) is
    rejected fail-closed (``override_rejected``, exit 2), never
    silently ignored. An ``override`` field in the observer report
    alone never authorizes anything (``override_ignored``).
  * ``escalate`` -- oldest queue age > 60s, or worker idle > 900s while
    backlog is ready. Queue age > 60s also sets the machine alert
    ``report_to_hao``/``actionable`` (top level and under ``alert``).
    A valid breaker override does not waive a queue escalate.
  * ``allow``    -- none of the above.

Fail-closed (exit 2, decision ``fail_closed``): unreadable/corrupt
JSON, missing or mistyped fields (including bool-as-int), unknown
schema_version, observer status ``fail_closed`` or alerts inconsistent
with the metrics, timestamps without timezone, timestamps in the
future beyond the allowed clock skew, stale state older than
``--max-age-seconds``, non-finite/negative age or CLI tuning values,
invalid UTF-8, duplicate JSON keys and excessively nested JSON.
``schema_version`` must be the strict int ``1`` (``1.0``/``true``/
``"1"`` are rejected).

Exit codes: 0 = allow, 1 = deny, 2 = fail_closed, 3 = escalate.
"""

import argparse
import json
import math
import sys
from datetime import datetime, timezone

SCHEMA_VERSION = 1
REMAINING_DENY_BELOW = 20
REMAINING_LIMIT = 200
GITHUB_DENY_ABOVE = 80
GITHUB_LIMIT = 100
SIGNAL_KINDS = ("controlled", "experimental", "essential")
BREAKER_DENIED_SIGNAL_KINDS = ("controlled", "experimental")
QUEUE_AGE_ESCALATE_ABOVE_SECONDS = 60
IDLE_ESCALATE_ABOVE_SECONDS = 900
DEFAULT_MAX_AGE_SECONDS = 300
DEFAULT_FUTURE_SKEW_SECONDS = 30

KNOWN_ALERTS = {
    "remaining_below_threshold",
    "github_attempts_above_threshold",
    "queue_age_above_threshold",
}


class FailClosed(Exception):
    """Raised with a machine-readable reason code."""

    def __init__(self, reason, detail=""):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value):
    return (isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value))


def _validate_tuning(max_age_seconds, skew_seconds):
    for name, value in (("--max-age-seconds", max_age_seconds),
                        ("--future-skew-seconds", skew_seconds)):
        if not _is_number(value) or value < 0:
            raise FailClosed("invalid_tuning",
                             "%s=%r" % (name, value))


def parse_timestamp(value, field):
    if not isinstance(value, str) or not value.strip():
        raise FailClosed("missing_or_invalid_field", field)
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise FailClosed("invalid_timestamp", field)
    if parsed.tzinfo is None:
        raise FailClosed("timestamp_without_timezone", field)
    return parsed


def _object_no_duplicates(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise FailClosed("corrupt_json",
                             "duplicate key %r" % (key,))
        obj[key] = value
    return obj


def load_json_file(path, label):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = handle.read()
    except UnicodeDecodeError as exc:
        raise FailClosed("corrupt_json", "%s: %s" % (label, exc))
    except OSError as exc:
        raise FailClosed("unreadable_input", "%s: %s" % (label, exc))
    try:
        data = json.loads(raw, object_pairs_hook=_object_no_duplicates)
    except FailClosed as exc:
        raise FailClosed(exc.reason, "%s: %s" % (label, exc.detail))
    except (json.JSONDecodeError, RecursionError) as exc:
        raise FailClosed("corrupt_json", "%s: %s" % (label, exc))
    if not isinstance(data, dict):
        raise FailClosed("invalid_schema",
                         "%s: top level must be an object" % label)
    return data


def check_freshness(observed_at, now, max_age_seconds, skew_seconds, label):
    age = (now - observed_at).total_seconds()
    if age < -skew_seconds:
        raise FailClosed("timestamp_in_future", label)
    if age > max_age_seconds:
        raise FailClosed("stale_state", "%s age=%.0fs" % (label, age))
    return max(age, 0.0)


def _require_int(data, field, label, minimum=None, maximum=None):
    value = data.get(field)
    if not _is_int(value):
        raise FailClosed("missing_or_invalid_field", "%s.%s" % (label, field))
    if minimum is not None and value < minimum:
        raise FailClosed("value_out_of_range", "%s.%s" % (label, field))
    if maximum is not None and value > maximum:
        raise FailClosed("value_out_of_range", "%s.%s" % (label, field))
    return value


def _require_age(data, field, label, max_age_seconds):
    value = data.get(field)
    if not _is_number(value) or value < 0:
        raise FailClosed("missing_or_invalid_field", "%s.%s" % (label, field))
    if value > max_age_seconds:
        raise FailClosed("stale_state",
                         "%s.%s=%.0fs" % (label, field, value))
    return float(value)


def validate_observer(data, now, max_age_seconds, skew_seconds):
    status = data.get("status")
    if status == "fail_closed":
        raise FailClosed("observer_fail_closed",
                         str(data.get("reason", "")))
    if status not in ("ok", "alert"):
        raise FailClosed("missing_or_invalid_field", "observer.status")
    alerts = data.get("alerts")
    if (not isinstance(alerts, list)
            or any(not isinstance(a, str) for a in alerts)
            or len(set(alerts)) != len(alerts)
            or not set(alerts) <= KNOWN_ALERTS):
        raise FailClosed("missing_or_invalid_field", "observer.alerts")
    if data.get("read_only") is not True:
        raise FailClosed("missing_or_invalid_field", "observer.read_only")
    if data.get("signal_sent") is not False:
        raise FailClosed("missing_or_invalid_field", "observer.signal_sent")
    if data.get("breaker_overridden") is not False:
        raise FailClosed("missing_or_invalid_field",
                         "observer.breaker_overridden")
    if "observed_at" in data:
        observed_at = parse_timestamp(data.get("observed_at"),
                                      "observer.observed_at")
        check_freshness(observed_at, now, max_age_seconds, skew_seconds,
                        "observer")

    breaker = data.get("breaker")
    if not isinstance(breaker, dict):
        raise FailClosed("missing_or_invalid_field", "observer.breaker")
    limit = _require_int(breaker, "limit", "observer.breaker", minimum=1)
    remaining = _require_int(breaker, "remaining", "observer.breaker",
                             minimum=0, maximum=limit)
    github_limit = _require_int(breaker, "github_limit", "observer.breaker",
                                minimum=1)
    github_attempts = _require_int(breaker, "github_attempts",
                                   "observer.breaker", minimum=0)
    if limit != REMAINING_LIMIT or github_limit != GITHUB_LIMIT:
        raise FailClosed(
            "inconsistent_observer_report",
            "observer.breaker limits remaining=%s/%s github=%s/%s, "
            "production gate requires 20/200 and 80/100"
            % (remaining, limit, github_attempts, github_limit))
    breaker_age = _require_age(breaker, "observed_age_seconds",
                               "observer.breaker", max_age_seconds)

    queue = data.get("queue")
    if not isinstance(queue, dict):
        raise FailClosed("missing_or_invalid_field", "observer.queue")
    depth = _require_int(queue, "depth", "observer.queue", minimum=0)
    oldest_age = queue.get("oldest_age_seconds")
    if not _is_number(oldest_age) or oldest_age < 0:
        raise FailClosed("missing_or_invalid_field",
                         "observer.queue.oldest_age_seconds")
    if depth == 0 and oldest_age != 0:
        raise FailClosed("inconsistent_observer_report",
                         "observer.queue depth=0 but oldest_age_seconds!=0")
    queue_age = _require_age(queue, "observed_age_seconds",
                             "observer.queue", max_age_seconds)

    expected_alerts = []
    if remaining < REMAINING_DENY_BELOW:
        expected_alerts.append("remaining_below_threshold")
    if github_attempts > GITHUB_DENY_ABOVE:
        expected_alerts.append("github_attempts_above_threshold")
    if oldest_age > QUEUE_AGE_ESCALATE_ABOVE_SECONDS:
        expected_alerts.append("queue_age_above_threshold")
    if sorted(alerts) != sorted(expected_alerts):
        raise FailClosed("inconsistent_observer_report",
                         "observer.alerts=%r metrics imply %r"
                         % (alerts, expected_alerts))
    if status != ("alert" if expected_alerts else "ok"):
        raise FailClosed("inconsistent_observer_report",
                         "observer.status=%r" % status)

    return {
        "remaining": remaining,
        "limit": limit,
        "github_attempts": github_attempts,
        "github_limit": github_limit,
        "breaker_observed_age_seconds": breaker_age,
        "queue_depth": depth,
        "queue_oldest_age_seconds": float(oldest_age),
        "queue_observed_age_seconds": queue_age,
        "alerts": list(alerts),
    }


def validate_worker(data, now, max_age_seconds, skew_seconds):
    if not _is_int(data.get("schema_version")) or \
            data.get("schema_version") != SCHEMA_VERSION:
        raise FailClosed("unsupported_schema_version",
                         "worker: schema_version=%r"
                         % (data.get("schema_version"),))
    observed_at = parse_timestamp(data.get("observed_at"),
                                  "worker.observed_at")
    age = check_freshness(observed_at, now, max_age_seconds, skew_seconds,
                          "worker")
    worker_id = data.get("worker_id")
    if worker_id is not None and (not isinstance(worker_id, str)
                                  or not worker_id.strip()):
        raise FailClosed("missing_or_invalid_field", "worker.worker_id")
    idle_seconds = _require_int(data, "idle_seconds", "worker", minimum=0)
    backlog_ready = data.get("backlog_ready")
    if not isinstance(backlog_ready, bool):
        raise FailClosed("missing_or_invalid_field", "worker.backlog_ready")
    signal_kind = data.get("signal_kind", "controlled")
    if signal_kind not in SIGNAL_KINDS:
        raise FailClosed("missing_or_invalid_field",
                         "worker.signal_kind=%r" % (signal_kind,))
    backlog_ready_count = None
    if "backlog_ready_count" in data:
        backlog_ready_count = _require_int(
            data, "backlog_ready_count", "worker", minimum=0)
        if backlog_ready != (backlog_ready_count > 0):
            raise FailClosed(
                "inconsistent_worker_state",
                "worker.backlog_ready=%r backlog_ready_count=%r"
                % (backlog_ready, backlog_ready_count))
    return {
        "worker_id": worker_id,
        "idle_seconds": idle_seconds,
        "backlog_ready": backlog_ready,
        "backlog_ready_count": backlog_ready_count,
        "observed_age_seconds": age,
        "signal_kind": signal_kind,
        "override": data.get("override"),
    }


def _override_snapshot(value, field):
    if not isinstance(value, dict):
        raise FailClosed("override_rejected",
                         "worker.override.%s missing or not an object"
                         % field)
    remaining = value.get("remaining")
    github_attempts = value.get("github_attempts")
    if not _is_int(remaining) or not 0 <= remaining <= REMAINING_LIMIT:
        raise FailClosed("override_rejected",
                         "worker.override.%s.remaining" % field)
    if not _is_int(github_attempts) or github_attempts < 0:
        raise FailClosed("override_rejected",
                         "worker.override.%s.github_attempts" % field)
    return {"remaining": remaining, "github_attempts": github_attempts}


def validate_override(raw, observer):
    """Return the validated override dict, or None if absent.

    Any present-but-invalid override is rejected fail-closed: an
    override that cannot prove explicit Lead approval, an attempt
    budget and breaker before/after must never degrade into a silent
    ignore that a caller could misread as approval.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise FailClosed("override_rejected",
                         "worker.override must be an object with "
                         "approved_by/explicit/attempt_budget/"
                         "breaker_before/breaker_after")
    if raw.get("approved_by") != "Lead" or raw.get("explicit") is not True:
        raise FailClosed("override_rejected",
                         "worker.override requires approved_by='Lead' "
                         "and explicit=true")
    budget = raw.get("attempt_budget")
    if not _is_int(budget) or budget < 1:
        raise FailClosed("override_rejected",
                         "worker.override.attempt_budget must be a "
                         "positive int")
    before = _override_snapshot(raw.get("breaker_before"),
                                "breaker_before")
    after = _override_snapshot(raw.get("breaker_after"),
                               "breaker_after")
    if (before["remaining"] != observer["remaining"]
            or before["github_attempts"] != observer["github_attempts"]):
        raise FailClosed("override_rejected",
                         "worker.override.breaker_before=%r does not "
                         "match observer remaining=%s "
                         "github_attempts=%s (stale override)"
                         % (before, observer["remaining"],
                            observer["github_attempts"]))
    if budget > before["remaining"]:
        raise FailClosed("override_rejected",
                         "worker.override.attempt_budget=%s exceeds "
                         "breaker remaining=%s"
                         % (budget, before["remaining"]))
    expected_after = {
        "remaining": before["remaining"] - budget,
        "github_attempts": before["github_attempts"] + budget,
    }
    if after != expected_after:
        raise FailClosed("override_rejected",
                         "worker.override.breaker_after=%r must equal "
                         "projected %r for attempt_budget=%s"
                         % (after, expected_after, budget))
    reason = raw.get("reason")
    if reason is not None and (not isinstance(reason, str)
                               or not reason.strip()):
        raise FailClosed("override_rejected",
                         "worker.override.reason")
    return {
        "approved_by": "Lead",
        "explicit": True,
        "attempt_budget": budget,
        "breaker_before": before,
        "breaker_after": after,
        "reason": reason,
    }


def decide(observer_data, worker_data, now,
           max_age_seconds=DEFAULT_MAX_AGE_SECONDS,
           skew_seconds=DEFAULT_FUTURE_SKEW_SECONDS):
    """Return (decision, exit_code, report_dict). Pure; no I/O."""
    _validate_tuning(max_age_seconds, skew_seconds)
    observer = validate_observer(observer_data, now, max_age_seconds,
                                 skew_seconds)
    worker = validate_worker(worker_data, now, max_age_seconds,
                             skew_seconds)
    # An override in the read-only observer report never authorizes
    # anything; only a validated Lead override in the request does.
    override_ignored = bool(observer_data.get("override"))
    override = validate_override(worker.pop("override"), observer)
    signal_kind = worker["signal_kind"]

    breaker_breach_reasons = []
    if observer["remaining"] < REMAINING_DENY_BELOW:
        breaker_breach_reasons.append("remaining_below_threshold")
    if observer["github_attempts"] > GITHUB_DENY_ABOVE:
        breaker_breach_reasons.append("github_attempts_above_threshold")

    deny_reasons = []
    overridden_reasons = []
    override_applied = False
    if breaker_breach_reasons and \
            signal_kind in BREAKER_DENIED_SIGNAL_KINDS:
        if override is not None:
            override_applied = True
            overridden_reasons = list(breaker_breach_reasons)
        else:
            deny_reasons = list(breaker_breach_reasons)

    escalate_reasons = []
    if observer["queue_oldest_age_seconds"] > \
            QUEUE_AGE_ESCALATE_ABOVE_SECONDS:
        escalate_reasons.append("queue_age_above_threshold")
    if worker["idle_seconds"] > IDLE_ESCALATE_ABOVE_SECONDS \
            and worker["backlog_ready"]:
        escalate_reasons.append("worker_idle_with_ready_backlog")

    if deny_reasons:
        decision, exit_code = "deny", 1
        reasons = deny_reasons + escalate_reasons
    elif escalate_reasons:
        decision, exit_code = "escalate", 3
        reasons = escalate_reasons
    else:
        decision, exit_code = "allow", 0
        reasons = []

    if decision != "allow":
        # A queue/idle escalate is not waived by a breaker override;
        # do not report the override as applied to a signal the
        # caller must not send yet.
        override_applied = False

    alert_reasons = []
    if "queue_age_above_threshold" in escalate_reasons:
        alert_reasons.append("queue_age_above_threshold")
    if override_applied:
        alert_reasons.append("breaker_override_applied")
    if breaker_breach_reasons and signal_kind == "essential":
        alert_reasons.append("essential_signal_breaker_breach")
    report_to_hao = bool(alert_reasons)

    report = {
        "decision": decision,
        "reasons": reasons,
        "deny_reasons": deny_reasons,
        "escalate_reasons": escalate_reasons,
        "breaker_breach_reasons": breaker_breach_reasons,
        "overridden_reasons": overridden_reasons,
        "signal_kind": signal_kind,
        "thresholds": {
            "remaining_deny_below": REMAINING_DENY_BELOW,
            "remaining_limit": REMAINING_LIMIT,
            "github_attempts_deny_above": GITHUB_DENY_ABOVE,
            "github_limit": GITHUB_LIMIT,
            "queue_age_escalate_above_seconds":
                QUEUE_AGE_ESCALATE_ABOVE_SECONDS,
            "idle_escalate_above_seconds": IDLE_ESCALATE_ABOVE_SECONDS,
        },
        "observer": observer,
        "worker": worker,
        "override": override,
        "override_applied": override_applied,
        "override_ignored": override_ignored,
        "alert": {
            "report_to_hao": report_to_hao,
            "actionable": report_to_hao,
            "reasons": alert_reasons,
        },
        "report_to_hao": report_to_hao,
        "actionable": report_to_hao,
        "read_only": True,
        "signal_sent": False,
        "breaker_overridden": override_applied,
    }
    return decision, exit_code, report


_TUNING_FLAGS = ("--max-age-seconds", "--future-skew-seconds")


class _FailClosedArgumentParser(argparse.ArgumentParser):
    """Render CLI parse errors as one-line JSON, never usage text.

    Argparse would otherwise treat a separated ``-inf``/``-nan`` tuning
    value as an option and print usage to stderr with empty stdout,
    breaking the fail-closed JSON contract (QA F2, PR #249).
    """

    def error(self, message):
        reason = ("invalid_tuning"
                  if any(flag in message for flag in _TUNING_FLAGS)
                  else "invalid_arguments")
        print(json.dumps({
            "decision": "fail_closed",
            "reason": reason,
            "detail": message,
            "report_to_hao": True,
            "actionable": True,
            "read_only": True,
            "signal_sent": False,
            "breaker_overridden": False,
        }, ensure_ascii=False, sort_keys=True))
        raise SystemExit(2)


def _normalize_tuning_argv(argv):
    """Rewrite ``--flag -inf``/``--flag -nan`` to ``--flag=-inf`` form.

    Only a following token that looks like a negative number or a
    negative non-finite literal is joined, so a genuinely missing
    value (next token is another option) still errors via the parser.
    The joined value is then rejected by ``_validate_tuning``.
    """
    if argv is None:
        argv = sys.argv[1:]
    normalized = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if (token in _TUNING_FLAGS and index + 1 < len(argv)
                and _looks_like_negative_number(argv[index + 1])):
            normalized.append("%s=%s" % (token, argv[index + 1]))
            index += 2
        else:
            normalized.append(token)
            index += 1
    return normalized


def _looks_like_negative_number(token):
    if not isinstance(token, str) or len(token) < 2 or token[0] != "-":
        return False
    rest = token[1:].strip().lower()
    if rest in ("inf", "infinity", "nan"):
        return True
    try:
        float(token)
    except ValueError:
        return False
    return True


def main(argv=None):
    parser = _FailClosedArgumentParser(
        description=__doc__.splitlines()[0])
    parser.add_argument("--observer", required=True,
                        help="breaker/queue observer report JSON file")
    parser.add_argument("--worker", required=True,
                        help="worker idle/backlog state JSON file")
    parser.add_argument("--now", default=None,
                        help="ISO 8601 timestamp with timezone "
                             "(default: current UTC)")
    parser.add_argument("--max-age-seconds", type=float,
                        default=DEFAULT_MAX_AGE_SECONDS,
                        help="state older than this is stale/fail-closed")
    parser.add_argument("--future-skew-seconds", type=float,
                        default=DEFAULT_FUTURE_SKEW_SECONDS,
                        help="allowed clock skew for future timestamps")
    args = parser.parse_args(_normalize_tuning_argv(argv))
    try:
        _validate_tuning(args.max_age_seconds,
                         args.future_skew_seconds)
        now = (parse_timestamp(args.now, "--now") if args.now
               else datetime.now(timezone.utc))
        observer_data = load_json_file(args.observer, "observer")
        worker_data = load_json_file(args.worker, "worker")
        _decision, exit_code, report = decide(
            observer_data, worker_data, now,
            max_age_seconds=args.max_age_seconds,
            skew_seconds=args.future_skew_seconds,
        )
    except FailClosed as exc:
        print(json.dumps({
            "decision": "fail_closed",
            "reason": exc.reason,
            "detail": exc.detail,
            "report_to_hao": True,
            "actionable": True,
            "read_only": True,
            "signal_sent": False,
            "breaker_overridden": False,
        }, ensure_ascii=False, sort_keys=True))
        return 2
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
