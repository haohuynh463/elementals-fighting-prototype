#!/usr/bin/env python3
"""Fail-closed watchdog-alert freshness validator (Issue #259).

Classifies a watchdog alert snapshot as ``actionable``,
``stale_replay``, ``superseded`` or ``inconsistent`` before Lead pings
anyone, so a replayed old alert (incident 2026-12-26: alert payload
``checked_at`` 07:18 / ``status_seq`` 1131 delivered at 13:56 while
STATUS was already at seq 1281) cannot trigger a duplicate ping or
report.

Input schema (one JSON object, no extra keys anywhere)::

    {
      "alert": {
        "checked_at": "<ISO-8601 with timezone>",
        "status_seq": <int >= 0>,
        "reason": "<token>",
        "alerts": [{"alert_key": "<token>", "event_id": "<token>"}, ...]
      },
      "current": {
        "checked_at": "<ISO-8601 with timezone>",
        "status_seq": <int >= 0>,
        "active_event_ids": ["<token>", ...]   # non-empty, unique
      },
      "max_alert_age_s": <int, optional, default 900>
    }

Classification (deterministic, in this order):

1. ``inconsistent`` (fail-closed, exit 2): ``alert.status_seq`` is
   ahead of ``current.status_seq``, or ``alert.checked_at`` is after
   ``current.checked_at`` (a future-dated alert).  Never actionable.
2. ``stale_replay``: ``alert.status_seq < current.status_seq`` or the
   alert age (``current.checked_at - alert.checked_at``) exceeds
   ``max_alert_age_s``.
3. Otherwise each alert item is ``superseded`` when its ``event_id``
   is no longer in ``current.active_event_ids`` and ``actionable``
   when it still is.  The overall classification is ``actionable``
   when at least one item is actionable, else ``superseded``.

A well-formed snapshot exits 0 with a one-line JSON report naming the
classification (including ``stale_replay``/``superseded``: the
validator succeeded, the alert is simply not actionable).  Any
invalid or inconsistent input exits 2 with ``status: fail_closed``,
stable error ``code`` values, ``writes: 0`` and never a traceback.
The validator only reads the snapshot it is given: it never calls
GitHub and never writes anything.
"""

import argparse
import json
import re
import sys
import unicodedata
from datetime import datetime

DEFAULT_MAX_ALERT_AGE_S = 900
MAX_ALERT_AGE_S_LIMIT = 30 * 86400
MAX_INPUT_BYTES = 1_000_000
MAX_DEPTH = 32
MAX_INT = 10**18
MAX_ITEMS = 10_000
TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$")
BAD_CATEGORIES = {"Cc", "Cf", "Cs", "Zl", "Zp"}


class _Reject(Exception):
    """Input rejected while parsing, carrying a stable error code."""

    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _safe_detail(value):
    text = str(value)
    text = "".join(
        ch if unicodedata.category(ch) not in BAD_CATEGORIES else "?"
        for ch in text
    )
    return text[:200]


def _check_depth(text):
    depth = 0
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                raise _Reject(
                    "nesting_too_deep", "nesting deeper than %d" % MAX_DEPTH
                )
        elif ch in "]}":
            depth -= 1


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise _Reject("duplicate_key", _safe_detail(key))
        obj[key] = value
    return obj


def _reject_constant(name):
    raise _Reject("invalid_number", name)


def _bounded_int(text):
    digits = text.lstrip("-")
    if len(digits) > 19:
        raise _Reject("invalid_number", "integer literal too large")
    return int(text)


def _reject_float(text):
    raise _Reject("invalid_number", "non-integer number: %s" % text[:40])


def parse_input(raw):
    """Parse raw bytes into a Python object or raise _Reject."""
    if len(raw) > MAX_INPUT_BYTES:
        raise _Reject("input_too_large", "%d bytes" % len(raw))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise _Reject("invalid_encoding", "input is not valid UTF-8")
    if not text.strip():
        raise _Reject("empty_input", "input is empty")
    _check_depth(text)
    try:
        return json.loads(
            text,
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_reject_constant,
            parse_int=_bounded_int,
            parse_float=_reject_float,
        )
    except _Reject:
        raise
    except (ValueError, RecursionError) as exc:
        raise _Reject("invalid_json", _safe_detail(exc))


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _has_bad_chars(text):
    return any(unicodedata.category(ch) in BAD_CATEGORIES for ch in text)


def parse_timestamp(value):
    """Return an aware datetime or raise ValueError (naive is invalid)."""
    text = value
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError("naive timestamp")
    return parsed


class _Checker:
    def __init__(self):
        self.errors = []

    def fail(self, code, detail):
        entry = {"code": code, "detail": _safe_detail(detail)}
        if entry not in self.errors:
            self.errors.append(entry)

    def exact_keys(self, obj, required, optional, where):
        if not isinstance(obj, dict):
            self.fail("invalid_type", "%s must be an object" % where)
            return False
        keys = set(obj)
        for key in sorted(required - keys):
            self.fail("missing_field", "%s.%s" % (where, key))
        for key in sorted(keys - required - optional, key=str):
            self.fail("unknown_field", "%s.%s" % (where, key))
        return True

    def int_field(self, obj, key, where, minimum, maximum=MAX_INT):
        value = obj.get(key)
        if not _is_int(value) or value < minimum or value > maximum:
            self.fail(
                "invalid_%s" % key,
                "%s.%s must be an integer in [%d, %d]"
                % (where, key, minimum, maximum),
            )
            return None
        return value

    def token_value(self, value, code, where):
        if (
            not isinstance(value, str)
            or not value
            or value != value.strip()
            or _has_bad_chars(value)
            or TOKEN_RE.fullmatch(value) is None
        ):
            self.fail(
                code,
                "%s must be a non-empty token without "
                "control/format characters" % where,
            )
            return None
        return value

    def timestamp_field(self, obj, key, where):
        value = obj.get(key)
        if (
            not isinstance(value, str)
            or not value
            or value != value.strip()
            or _has_bad_chars(value)
        ):
            self.fail(
                "invalid_%s" % key,
                "%s.%s must be an ISO-8601 timestamp with timezone"
                % (where, key),
            )
            return None
        try:
            return parse_timestamp(value)
        except ValueError:
            self.fail("invalid_%s" % key, "%s.%s=%s" % (where, key, value))
            return None


def _empty_summary():
    return {
        "classification": None,
        "actionable": False,
        "alert_status_seq": None,
        "current_status_seq": None,
        "alert_age_s": None,
        "max_alert_age_s": DEFAULT_MAX_ALERT_AGE_S,
        "alerts": [],
        "actionable_alert_keys": [],
        "reasons": [],
    }


def validate(data):
    """Return (errors, summary) for a parsed snapshot object."""
    chk = _Checker()
    summary = _empty_summary()

    if not isinstance(data, dict):
        chk.fail("invalid_type", "top level must be an object")
        return chk.errors, summary
    chk.exact_keys(data, {"alert", "current"}, {"max_alert_age_s"}, "$")

    max_age = DEFAULT_MAX_ALERT_AGE_S
    if "max_alert_age_s" in data:
        parsed_max_age = chk.int_field(
            data, "max_alert_age_s", "$", 1, MAX_ALERT_AGE_S_LIMIT
        )
        if parsed_max_age is not None:
            max_age = parsed_max_age
    summary["max_alert_age_s"] = max_age

    # --- alert ----------------------------------------------------------
    alert = data.get("alert")
    alert_checked_at = alert_seq = None
    alert_items = []
    if isinstance(alert, dict):
        chk.exact_keys(
            alert, {"checked_at", "status_seq", "reason", "alerts"},
            set(), "alert",
        )
        alert_checked_at = chk.timestamp_field(alert, "checked_at", "alert")
        alert_seq = chk.int_field(alert, "status_seq", "alert", 0)
        chk.token_value(alert.get("reason"), "invalid_reason", "alert.reason")
        raw_alerts = alert.get("alerts")
        if isinstance(raw_alerts, list):
            if not raw_alerts:
                chk.fail("invalid_alerts", "alert.alerts must be non-empty")
            if len(raw_alerts) > MAX_ITEMS:
                chk.fail("too_many_alerts", str(len(raw_alerts)))
            seen_keys = {}
            for index, item in enumerate(raw_alerts):
                where = "alert.alerts[%d]" % index
                if not isinstance(item, dict):
                    chk.fail("invalid_type", "%s must be an object" % where)
                    continue
                chk.exact_keys(item, {"alert_key", "event_id"}, set(), where)
                alert_key = chk.token_value(
                    item.get("alert_key"), "invalid_alert_key",
                    "%s.alert_key" % where,
                )
                event_id = chk.token_value(
                    item.get("event_id"), "invalid_event_id",
                    "%s.event_id" % where,
                )
                if alert_key is not None:
                    if alert_key in seen_keys:
                        chk.fail(
                            "duplicate_alert_key",
                            "alert_key=%s at %s and alert.alerts[%d]"
                            % (alert_key, where, seen_keys[alert_key]),
                        )
                    else:
                        seen_keys[alert_key] = index
                alert_items.append(
                    {"alert_key": alert_key, "event_id": event_id}
                )
        elif "alerts" in alert:
            chk.fail("invalid_type", "alert.alerts must be an array")
    elif "alert" in data:
        chk.fail("invalid_type", "alert must be an object")

    # --- current --------------------------------------------------------
    current = data.get("current")
    current_checked_at = current_seq = None
    active_event_ids = []
    if isinstance(current, dict):
        chk.exact_keys(
            current, {"checked_at", "status_seq", "active_event_ids"},
            set(), "current",
        )
        current_checked_at = chk.timestamp_field(
            current, "checked_at", "current"
        )
        current_seq = chk.int_field(current, "status_seq", "current", 0)
        raw_active = current.get("active_event_ids")
        if isinstance(raw_active, list):
            if not raw_active:
                chk.fail(
                    "invalid_active_event_ids",
                    "current.active_event_ids must be non-empty",
                )
            if len(raw_active) > MAX_ITEMS:
                chk.fail("too_many_active_event_ids", str(len(raw_active)))
            seen_active = set()
            for index, value in enumerate(raw_active):
                where = "current.active_event_ids[%d]" % index
                event_id = chk.token_value(
                    value, "invalid_active_event_id", where
                )
                if event_id is None:
                    continue
                if event_id in seen_active:
                    chk.fail(
                        "duplicate_active_event_id",
                        "event_id=%s at %s" % (event_id, where),
                    )
                else:
                    seen_active.add(event_id)
                    active_event_ids.append(event_id)
        elif "active_event_ids" in current:
            chk.fail(
                "invalid_type", "current.active_event_ids must be an array"
            )
    elif "current" in data:
        chk.fail("invalid_type", "current must be an object")

    summary["alert_status_seq"] = alert_seq
    summary["current_status_seq"] = current_seq
    if chk.errors:
        summary["alerts"] = [
            {**item, "classification": None} for item in alert_items
        ]
        return chk.errors, summary

    # --- classification ---------------------------------------------------
    age_s = (current_checked_at - alert_checked_at).total_seconds()
    summary["alert_age_s"] = int(age_s) if age_s == int(age_s) else age_s

    reasons = []
    if alert_seq > current_seq:
        chk.fail(
            "alert_seq_ahead_of_current",
            "alert.status_seq=%d current.status_seq=%d"
            % (alert_seq, current_seq),
        )
        reasons.append("seq_ahead")
    if age_s < 0:
        chk.fail(
            "alert_checked_at_in_future",
            "alert.checked_at is after current.checked_at",
        )
        reasons.append("checked_at_in_future")
    if reasons:
        summary["classification"] = "inconsistent"
        summary["reasons"] = reasons
        summary["alerts"] = [
            {**item, "classification": "inconsistent"}
            for item in alert_items
        ]
        return chk.errors, summary

    if alert_seq < current_seq:
        reasons.append("seq_behind")
    if age_s > max_age:
        reasons.append("age_exceeded")
    if reasons:
        summary["classification"] = "stale_replay"
        summary["reasons"] = reasons
        summary["alerts"] = [
            {**item, "classification": "stale_replay"}
            for item in alert_items
        ]
        return chk.errors, summary

    active = set(active_event_ids)
    classified = []
    actionable_keys = []
    for item in alert_items:
        if item["event_id"] in active:
            item_classification = "actionable"
            actionable_keys.append(item["alert_key"])
        else:
            item_classification = "superseded"
        classified.append({**item, "classification": item_classification})
    summary["alerts"] = classified
    summary["actionable_alert_keys"] = actionable_keys
    if actionable_keys:
        summary["classification"] = "actionable"
        summary["actionable"] = True
        summary["reasons"] = ["seq_current", "within_max_age", "event_active"]
    else:
        summary["classification"] = "superseded"
        summary["reasons"] = ["event_not_active"]
    return chk.errors, summary


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps(
            {"status": "fail_closed", "classification": None,
             "actionable": False,
             "errors": [{"code": "invalid_arguments",
                         "detail": _safe_detail(message)}],
             "writes": 0},
            ensure_ascii=False, sort_keys=True))
        sys.exit(2)


def main(argv=None):
    parser = _Parser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", help="snapshot JSON file (default: stdin)")
    args = parser.parse_args(argv)

    try:
        if args.file:
            with open(args.file, "rb") as handle:
                raw = handle.read(MAX_INPUT_BYTES + 1)
        else:
            raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    except OSError as exc:
        print(json.dumps(
            {"status": "fail_closed", "classification": None,
             "actionable": False,
             "errors": [{"code": "unreadable_input",
                         "detail": _safe_detail(exc)}],
             "writes": 0},
            ensure_ascii=False, sort_keys=True))
        return 2

    try:
        data = parse_input(raw)
        errors, summary = validate(data)
    except _Reject as exc:
        errors = [{"code": exc.code, "detail": _safe_detail(exc.detail)}]
        summary = _empty_summary()
    except Exception as exc:  # fail closed, never a traceback
        errors = [{"code": "invalid_input",
                   "detail": _safe_detail(type(exc).__name__)}]
        summary = _empty_summary()

    report = {
        "status": "pass" if not errors else "fail_closed",
        "errors": errors,
        "writes": 0,
        **summary,
    }
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if not errors else 2


if __name__ == "__main__":
    sys.exit(main())
