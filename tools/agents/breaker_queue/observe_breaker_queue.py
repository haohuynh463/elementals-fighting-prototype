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
(including non-UTF-8 bytes and pathologically nested JSON), duplicate
JSON keys at any level (never last-wins), lone-surrogate / control /
format / line-or-paragraph-separator characters in any key or string,
integers beyond the accepted range (including thousand-digit literals,
never a traceback), missing or mistyped fields, a ``schema_version``
that is not the strict int ``1`` (JSON ``true``/``1.0`` are rejected,
not silently equal to 1), duplicate queue ids, timestamps without
timezone, timestamps in the future beyond the allowed clock skew,
state older than ``--max-age-seconds``, and tuning outside its bounds
(``--max-age-seconds`` 0..86400, ``--future-skew-seconds`` 0..3600;
NaN/Inf/huge values such as 1e308 must never disable the stale/future
checks). Every report is one ASCII-safe JSON line.

Exit codes: 0 = ok, 1 = alert, 2 = fail_closed.
"""

import argparse
import json
import math
import sys
import unicodedata
from datetime import datetime, timezone

SCHEMA_VERSION = 1
REMAINING_ALERT_BELOW = 20
GITHUB_ALERT_ABOVE = 80
QUEUE_AGE_ALERT_ABOVE_SECONDS = 60
DEFAULT_LIMIT = 200
DEFAULT_GITHUB_LIMIT = 100
DEFAULT_MAX_AGE_SECONDS = 300
DEFAULT_FUTURE_SKEW_SECONDS = 30
# Tuning upper bounds: freshness checks must not be tunable away.
MAX_MAX_AGE_SECONDS = 86400          # 1 day
MAX_FUTURE_SKEW_SECONDS = 3600       # 1 hour
# Integer fields are counters, not bignums; anything past this is corrupt
# input, rejected before it can reach formatting/printing.
MAX_INT_FIELD = 1000000000
MAX_INT_DIGITS = 18
_FORBIDDEN_STRING_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


class FailClosed(Exception):
    """Raised with a machine-readable reason code."""

    def __init__(self, reason, detail=""):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _check_string(value, label):
    for char in value:
        if unicodedata.category(char) in _FORBIDDEN_STRING_CATEGORIES:
            raise FailClosed(
                "invalid_string",
                "%s: forbidden character U+%04X" % (label, ord(char)))


def _validate_strings(data, label):
    """Reject surrogate/control/format/separator chars in every key/string.

    Iterative so deeply nested input cannot exhaust the call stack here.
    """
    stack = [data]
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            _check_string(node, label)
        elif isinstance(node, dict):
            for key, value in node.items():
                if isinstance(key, str):
                    _check_string(key, label)
                stack.append(value)
        elif isinstance(node, (list, tuple)):
            stack.extend(node)


def _object_no_duplicates(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise FailClosed("duplicate_key", "duplicate JSON key")
        obj[key] = value
    return obj


def _reject_constant(name):
    raise FailClosed("corrupt_json", "non-JSON constant %s" % name)


def _parse_int_bounded(text):
    digits = text[1:] if text[:1] in "+-" else text
    if len(digits) > MAX_INT_DIGITS:
        raise FailClosed("value_out_of_range", "integer literal too large")
    return int(text)


def _bounded_int(value, field, minimum=0):
    if not _is_int(value) or value < minimum or value > MAX_INT_FIELD:
        raise FailClosed("missing_or_invalid_field", field)
    return value


def parse_timestamp(value, field):
    if not isinstance(value, str) or not value.strip():
        raise FailClosed("missing_or_invalid_field", field)
    _check_string(value, field)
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
        data = json.loads(raw, object_pairs_hook=_object_no_duplicates,
                          parse_int=_parse_int_bounded,
                          parse_constant=_reject_constant)
    except FailClosed:
        raise
    except (json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise FailClosed("corrupt_json", "%s: %s" % (label, exc))
    _validate_strings(data, label)
    if not isinstance(data, dict):
        raise FailClosed("invalid_schema", "%s: top level must be an object" % label)
    # Strict int: JSON true and 1.0 both == 1 in Python but are not
    # schema_version 1; reject them instead of silently accepting.
    if not _is_int(data.get("schema_version")) or \
            data.get("schema_version") != SCHEMA_VERSION:
        raise FailClosed(
            "unsupported_schema_version",
            "%s: schema_version is not strict int 1" % label,
        )
    return data


def validate_tuning(max_age_seconds, skew_seconds):
    for name, value, upper in (
            ("--max-age-seconds", max_age_seconds, MAX_MAX_AGE_SECONDS),
            ("--future-skew-seconds", skew_seconds,
             MAX_FUTURE_SKEW_SECONDS)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not math.isfinite(value) or value < 0 or value > upper:
            raise FailClosed(
                "invalid_tuning",
                "%s must be a finite number in [0, %s]" % (name, upper))


def check_freshness(observed_at, now, max_age_seconds, skew_seconds, label):
    age = (now - observed_at).total_seconds()
    if age < -skew_seconds:
        raise FailClosed("timestamp_in_future", label)
    if age > max_age_seconds:
        raise FailClosed("stale_state", "%s age=%.0fs" % (label, age))
    return max(age, 0.0)


def observe_breaker(data, now, max_age_seconds, skew_seconds):
    if not isinstance(data, dict):
        raise FailClosed("invalid_schema", "breaker: top level must be an object")
    _validate_strings(data, "breaker")
    observed_at = parse_timestamp(data.get("observed_at"), "breaker.observed_at")
    age = check_freshness(observed_at, now, max_age_seconds, skew_seconds, "breaker")
    remaining = _bounded_int(data.get("remaining"), "breaker.remaining")
    limit = _bounded_int(data.get("limit", DEFAULT_LIMIT),
                         "breaker.limit", minimum=1)
    if remaining < 0 or remaining > limit:
        raise FailClosed("value_out_of_range", "breaker.remaining")
    github_attempts = _bounded_int(data.get("github_attempts"),
                                   "breaker.github_attempts")
    github_limit = _bounded_int(data.get("github_limit", DEFAULT_GITHUB_LIMIT),
                                "breaker.github_limit", minimum=1)
    return {
        "remaining": remaining,
        "limit": limit,
        "github_attempts": github_attempts,
        "github_limit": github_limit,
        "observed_age_seconds": age,
    }


def observe_queue(data, now, max_age_seconds, skew_seconds):
    if not isinstance(data, dict):
        raise FailClosed("invalid_schema", "queue: top level must be an object")
    _validate_strings(data, "queue")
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


def _normalize_argv(argv):
    """Rewrite ``--flag -inf`` to ``--flag=-inf`` for numeric flags.

    argparse otherwise treats a detached negative/inf/nan value as a new
    option and exits with a usage error instead of the fail-closed JSON
    report; the value must reach validate_tuning either way.
    """
    if argv is None:
        argv = sys.argv[1:]
    out = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in ("--max-age-seconds", "--future-skew-seconds") \
                and index + 1 < len(argv) \
                and argv[index + 1].startswith("-"):
            out.append("%s=%s" % (token, argv[index + 1]))
            index += 2
        else:
            out.append(token)
            index += 1
    return out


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
    args = parser.parse_args(_normalize_argv(argv))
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
        }, ensure_ascii=True, sort_keys=True))
        return 2
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
