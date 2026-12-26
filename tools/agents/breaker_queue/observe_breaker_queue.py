#!/usr/bin/env python3
"""Read-only breaker/queue observer (Issue #141).

Reads two JSON state files and reports whether the breaker/queue gate
should alert. It never sends a signal and never overrides the breaker;
it only observes and prints one machine-readable JSON object.

Breaker state schema (all timestamps ISO 8601 with timezone)::

    {
      "schema_version": 1,
      "observed_at": "2026-12-26T08:35:00+07:00",
      "remaining": 42,          // required int, 0..limit
      "limit": 200,             // optional int > 0, default 200
      "github_attempts": 12,    // required int >= 0
      "github_limit": 100       // optional int > 0, default 100
    }

Queue state schema::

    {
      "schema_version": 1,
      "observed_at": "2026-12-26T08:35:00+07:00",
      "entries": [              // required list, may be empty
        {"id": "evt-1", "enqueued_at": "2026-12-26T08:34:30+07:00"}
      ]
    }

Alert thresholds (boundary values themselves are OK):
  * remaining < 20            -> alert ``remaining_below_threshold``
  * github_attempts > 80      -> alert ``github_attempts_above_threshold``
  * oldest queue age > 60s    -> alert ``queue_age_above_threshold``

Fail-closed (exit 2, status ``fail_closed``): unreadable/corrupt JSON
(including non-UTF-8 bytes and pathologically nested JSON), missing or
mistyped fields, a ``schema_version`` that is not the strict int ``1``
(JSON ``true``/``1.0`` are rejected, not silently equal to 1), duplicate
queue ids, timestamps without timezone, timestamps in the future beyond
the allowed clock skew, state older than ``--max-age-seconds``, and
non-finite or negative ``--max-age-seconds``/``--future-skew-seconds``
tuning (NaN/Inf must never disable the freshness checks).

Exit codes: 0 = ok, 1 = alert, 2 = fail_closed.
"""

import argparse
import json
import math
import sys
from datetime import datetime, timezone

SCHEMA_VERSION = 1
REMAINING_ALERT_BELOW = 20
GITHUB_ALERT_ABOVE = 80
QUEUE_AGE_ALERT_ABOVE_SECONDS = 60
DEFAULT_LIMIT = 200
DEFAULT_GITHUB_LIMIT = 100
DEFAULT_MAX_AGE_SECONDS = 300
DEFAULT_FUTURE_SKEW_SECONDS = 30


class FailClosed(Exception):
    """Raised with a machine-readable reason code."""

    def __init__(self, reason, detail=""):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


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


def load_json_file(path, label):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = handle.read()
    except UnicodeDecodeError as exc:
        raise FailClosed("corrupt_json", "%s: not valid UTF-8: %s" % (label, exc))
    except OSError as exc:
        raise FailClosed("unreadable_input", "%s: %s" % (label, exc))
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise FailClosed("corrupt_json", "%s: %s" % (label, exc))
    if not isinstance(data, dict):
        raise FailClosed("invalid_schema", "%s: top level must be an object" % label)
    # Strict int: JSON true and 1.0 both == 1 in Python but are not
    # schema_version 1; reject them instead of silently accepting.
    if not _is_int(data.get("schema_version")) or \
            data.get("schema_version") != SCHEMA_VERSION:
        raise FailClosed(
            "unsupported_schema_version",
            "%s: schema_version=%r" % (label, data.get("schema_version")),
        )
    return data


def validate_tuning(max_age_seconds, skew_seconds):
    for name, value in (("--max-age-seconds", max_age_seconds),
                        ("--future-skew-seconds", skew_seconds)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not math.isfinite(value) or value < 0:
            raise FailClosed(
                "invalid_tuning",
                "%s must be a finite number >= 0, got %r" % (name, value))


def check_freshness(observed_at, now, max_age_seconds, skew_seconds, label):
    age = (now - observed_at).total_seconds()
    if age < -skew_seconds:
        raise FailClosed("timestamp_in_future", label)
    if age > max_age_seconds:
        raise FailClosed("stale_state", "%s age=%.0fs" % (label, age))
    return max(age, 0.0)


def observe_breaker(data, now, max_age_seconds, skew_seconds):
    observed_at = parse_timestamp(data.get("observed_at"), "breaker.observed_at")
    age = check_freshness(observed_at, now, max_age_seconds, skew_seconds, "breaker")
    remaining = data.get("remaining")
    if not _is_int(remaining):
        raise FailClosed("missing_or_invalid_field", "breaker.remaining")
    limit = data.get("limit", DEFAULT_LIMIT)
    if not _is_int(limit) or limit <= 0:
        raise FailClosed("missing_or_invalid_field", "breaker.limit")
    if remaining < 0 or remaining > limit:
        raise FailClosed("value_out_of_range", "breaker.remaining")
    github_attempts = data.get("github_attempts")
    if not _is_int(github_attempts) or github_attempts < 0:
        raise FailClosed("missing_or_invalid_field", "breaker.github_attempts")
    github_limit = data.get("github_limit", DEFAULT_GITHUB_LIMIT)
    if not _is_int(github_limit) or github_limit <= 0:
        raise FailClosed("missing_or_invalid_field", "breaker.github_limit")
    return {
        "remaining": remaining,
        "limit": limit,
        "github_attempts": github_attempts,
        "github_limit": github_limit,
        "observed_age_seconds": age,
    }


def observe_queue(data, now, max_age_seconds, skew_seconds):
    observed_at = parse_timestamp(data.get("observed_at"), "queue.observed_at")
    age = check_freshness(observed_at, now, max_age_seconds, skew_seconds, "queue")
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise FailClosed("missing_or_invalid_field", "queue.entries")
    seen_ids = set()
    oldest_age = None
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise FailClosed("invalid_schema", "queue.entries[%d]" % index)
        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise FailClosed("missing_or_invalid_field", "queue.entries[%d].id" % index)
        if entry_id in seen_ids:
            raise FailClosed("duplicate_queue_id", entry_id)
        seen_ids.add(entry_id)
        enqueued_at = parse_timestamp(
            entry.get("enqueued_at"), "queue.entries[%d].enqueued_at" % index
        )
        entry_age = (now - enqueued_at).total_seconds()
        if entry_age < -skew_seconds:
            raise FailClosed("timestamp_in_future", "queue.entries[%d]" % index)
        entry_age = max(entry_age, 0.0)
        if oldest_age is None or entry_age > oldest_age:
            oldest_age = entry_age
    return {
        "depth": len(entries),
        "oldest_age_seconds": oldest_age if oldest_age is not None else 0.0,
        "observed_age_seconds": age,
    }


def observe(breaker_data, queue_data, now,
            max_age_seconds=DEFAULT_MAX_AGE_SECONDS,
            skew_seconds=DEFAULT_FUTURE_SKEW_SECONDS):
    """Return (status, exit_code, report_dict). Pure; no I/O, no signals."""
    validate_tuning(max_age_seconds, skew_seconds)
    breaker = observe_breaker(breaker_data, now, max_age_seconds, skew_seconds)
    queue = observe_queue(queue_data, now, max_age_seconds, skew_seconds)
    alerts = []
    if breaker["remaining"] < REMAINING_ALERT_BELOW:
        alerts.append("remaining_below_threshold")
    if breaker["github_attempts"] > GITHUB_ALERT_ABOVE:
        alerts.append("github_attempts_above_threshold")
    if queue["oldest_age_seconds"] > QUEUE_AGE_ALERT_ABOVE_SECONDS:
        alerts.append("queue_age_above_threshold")
    status = "alert" if alerts else "ok"
    report = {
        "status": status,
        "alerts": alerts,
        "thresholds": {
            "remaining_alert_below": REMAINING_ALERT_BELOW,
            "github_attempts_alert_above": GITHUB_ALERT_ABOVE,
            "queue_age_alert_above_seconds": QUEUE_AGE_ALERT_ABOVE_SECONDS,
        },
        "breaker": breaker,
        "queue": queue,
        "read_only": True,
        "signal_sent": False,
        "breaker_overridden": False,
    }
    return status, (1 if alerts else 0), report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--breaker", required=True, help="breaker state JSON file")
    parser.add_argument("--queue", required=True, help="queue state JSON file")
    parser.add_argument("--now", default=None,
                        help="ISO 8601 timestamp with timezone (default: current UTC)")
    parser.add_argument("--max-age-seconds", type=float,
                        default=DEFAULT_MAX_AGE_SECONDS,
                        help="state older than this is stale/fail-closed")
    parser.add_argument("--future-skew-seconds", type=float,
                        default=DEFAULT_FUTURE_SKEW_SECONDS,
                        help="allowed clock skew for future timestamps")
    args = parser.parse_args(argv)
    try:
        now = (parse_timestamp(args.now, "--now") if args.now
               else datetime.now(timezone.utc))
        breaker_data = load_json_file(args.breaker, "breaker")
        queue_data = load_json_file(args.queue, "queue")
        _status, exit_code, report = observe(
            breaker_data, queue_data, now,
            max_age_seconds=args.max_age_seconds,
            skew_seconds=args.future_skew_seconds,
        )
    except FailClosed as exc:
        print(json.dumps({
            "status": "fail_closed",
            "reason": exc.reason,
            "detail": exc.detail,
            "read_only": True,
            "signal_sent": False,
            "breaker_overridden": False,
        }, ensure_ascii=False, sort_keys=True))
        return 2
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
