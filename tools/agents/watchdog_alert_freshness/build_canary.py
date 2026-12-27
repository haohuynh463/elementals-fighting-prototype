#!/usr/bin/env python3
"""Wiring canary for the watchdog alert freshness validator (Issue #259).

Builds a validator snapshot from two real inputs -- a
``pending-hao-alerts`` JSON payload and a fresh STATUS body -- then
runs the real validator (``validate_watchdog_alert_freshness.validate``)
on it and prints exactly one JSON line.

This is a canary, not production wiring: it never calls GitHub, never
writes (``writes: 0``), never pings anyone, and its output always
carries ``production_closed: false`` until a real hook/watchdog calls
this path before pinging. Exit 0 mirrors a well-formed snapshot (any
classification); exit 2 is fail-closed for malformed input or an
inconsistent snapshot. No traceback is ever printed.

Pending payload shape (extra fields are ignored, so the real Lead
payload with report/actionable fields can be fed as-is)::

    {
      "checked_at": "2026-12-27T10:32:22+07:00",
      "status_seq": 1765,
      "reason": "watchdog_silent",
      "alerts": [
        {"alert_key": "qa-ack-overdue", "event_id": "qa-verdict-..."}
      ]
    }

``reason`` defaults to ``watchdog_alert`` when absent. Duplicate
``alert_key`` values are passed through untouched so the validator
rejects them fail-closed instead of the canary silently deduping.

STATUS body parsing: ``agent-status: seq=<n>`` (or a bare ``seq=<n>``)
for the fresh sequence, ``updated: <iso>`` for the current timestamp,
and every ``event_id:<token>`` occurrence as an active event id. A
STATUS body without a sequence or without any active event id is
fail-closed, never guessed.
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from validate_watchdog_alert_freshness import (  # noqa: E402
    DEFAULT_MAX_ALERT_AGE_S,
    MAX_INPUT_BYTES,
    parse_input,
    validate,
)

_SEQ_RE = re.compile(r"agent-status:\s*seq=(\d+)")
_SEQ_FALLBACK_RE = re.compile(r"\bseq=(\d+)")
_UPDATED_RE = re.compile(r"^updated:\s*(\S+)\s*$", re.MULTILINE)
_EVENT_ID_RE = re.compile(r"event_id:([A-Za-z0-9][A-Za-z0-9._:-]*)")


class _Reject(Exception):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def parse_status_body(text):
    """Extract (status_seq, updated_at, active_event_ids) from STATUS."""
    if not isinstance(text, str) or not text.strip():
        raise _Reject("invalid_status_body", "STATUS body is empty")
    match = _SEQ_RE.search(text) or _SEQ_FALLBACK_RE.search(text)
    if match is None:
        raise _Reject("missing_status_seq", "no seq=<n> in STATUS body")
    status_seq = int(match.group(1))
    updated_match = _UPDATED_RE.search(text)
    updated_at = updated_match.group(1) if updated_match else None
    active_event_ids = []
    for event_id in _EVENT_ID_RE.findall(text):
        if event_id not in active_event_ids:
            active_event_ids.append(event_id)
    if not active_event_ids:
        raise _Reject(
            "missing_active_event_ids",
            "no event_id:<token> in STATUS body",
        )
    return status_seq, updated_at, active_event_ids


def build_snapshot(pending, status_text, now=None,
                   max_alert_age_s=DEFAULT_MAX_ALERT_AGE_S):
    """Build a validator snapshot from pending alerts + fresh STATUS."""
    if not isinstance(pending, dict):
        raise _Reject("invalid_pending", "pending payload must be an object")
    alerts = pending.get("alerts")
    if not isinstance(alerts, list) or not alerts:
        raise _Reject("invalid_pending_alerts", "alerts must be non-empty")
    items = []
    for index, item in enumerate(alerts):
        if not isinstance(item, dict):
            raise _Reject(
                "invalid_pending_alerts",
                "alerts[%d] must be an object" % index,
            )
        items.append({
            "alert_key": item.get("alert_key"),
            "event_id": item.get("event_id"),
        })
    status_seq, updated_at, active_event_ids = parse_status_body(status_text)
    current_checked_at = now or updated_at
    if not current_checked_at:
        raise _Reject(
            "missing_current_checked_at",
            "STATUS has no updated: line and --now was not given",
        )
    return {
        "alert": {
            "checked_at": pending.get("checked_at"),
            "status_seq": pending.get("status_seq"),
            "reason": pending.get("reason") or "watchdog_alert",
            "alerts": items,
        },
        "current": {
            "checked_at": current_checked_at,
            "status_seq": status_seq,
            "active_event_ids": active_event_ids,
        },
        "max_alert_age_s": max_alert_age_s,
    }


def run_canary(pending, status_text, now=None,
               max_alert_age_s=DEFAULT_MAX_ALERT_AGE_S):
    """Return (exit_code, output_dict) for one canary run."""
    base = {
        "canary": True,
        "production_closed": False,
        "writes": 0,
    }
    try:
        snapshot = build_snapshot(
            pending, status_text, now=now, max_alert_age_s=max_alert_age_s
        )
    except _Reject as exc:
        return 2, {
            **base,
            "status": "fail_closed",
            "classification": None,
            "actionable": False,
            "errors": [{"code": exc.code, "detail": exc.detail}],
        }
    errors, summary = validate(snapshot)
    output = {
        **base,
        "status": "pass" if not errors else "fail_closed",
        "snapshot": snapshot,
        "errors": errors,
        **summary,
    }
    return (0 if not errors else 2), output


def _read_bounded(path):
    with open(path, "rb") as handle:
        raw = handle.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise _Reject("input_too_large", path)
    return raw


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _Reject("invalid_arguments", message)


def main(argv=None):
    parser = _Parser(description=__doc__)
    parser.add_argument("--pending-file", required=True)
    parser.add_argument("--status-file", required=True)
    parser.add_argument("--now", default=None,
                        help="ISO-8601 with timezone; overrides STATUS updated:")
    parser.add_argument("--max-alert-age-s", type=int,
                        default=DEFAULT_MAX_ALERT_AGE_S)
    try:
        args = parser.parse_args(argv)
        pending = parse_input(_read_bounded(args.pending_file))
        status_text = _read_bounded(args.status_file).decode("utf-8")
    except _Reject as exc:
        print(json.dumps({
            "canary": True, "production_closed": False, "writes": 0,
            "status": "fail_closed", "classification": None,
            "actionable": False,
            "errors": [{"code": exc.code, "detail": exc.detail}],
        }, sort_keys=True))
        return 2
    except Exception as exc:  # unreadable file, bad UTF-8, validator reject
        code = getattr(exc, "code", "invalid_input")
        detail = getattr(exc, "detail", type(exc).__name__)
        print(json.dumps({
            "canary": True, "production_closed": False, "writes": 0,
            "status": "fail_closed", "classification": None,
            "actionable": False,
            "errors": [{"code": code, "detail": detail}],
        }, sort_keys=True))
        return 2
    exit_code, output = run_canary(
        pending, status_text, now=args.now,
        max_alert_age_s=args.max_alert_age_s,
    )
    print(json.dumps(output, sort_keys=True))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
