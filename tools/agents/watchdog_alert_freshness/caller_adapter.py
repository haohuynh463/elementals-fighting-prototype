#!/usr/bin/env python3
"""Production caller adapter for watchdog-alert freshness (Issue #259).

Canonical decision point a production hook/watchdog MUST call before
any ping/escalate/report. It wraps the merged freshness canary
validator (``validate_watchdog_alert_freshness.validate``, PR #284)
and adds the production-caller contract the canary deliberately did
not have: a clear input schema, fail-closed handling of trace-ingest
and clock/sequence anomalies, and an idempotent dedupe ledger so the
same alert can never ping twice.

Input schema (one JSON object)::

    {
      "alert": {                       # pending-hao-alerts payload
        "checked_at": "<ISO-8601 tz>", "status_seq": <int >= 0>,
        "reason": "<token>",
        "alerts": [{"alert_key": "<token>", "event_id": "<token>"}]
      },
      "current": {                     # fetched fresh by the caller
        "checked_at": "<ISO-8601 tz>", "status_seq": <int >= 0>,
        "active_event_ids": ["<token>", ...]
      },
      "expectation": {"event_id": "<token>"},          # optional
      "trace": {                                       # optional
        "ingest_status": "ok|error|missing",
        "event_id": "<token>",
        "latest_trace_at": "<ISO-8601 tz>",
        "latest_trace_kind": "heartbeat|claim|done|none"
      },
      "checked_at": "<ISO-8601 tz>",   # optional, default current
      "max_alert_age_s": 900,          # optional
      "max_clock_skew_s": 120          # optional
    }

Output (machine-readable, one JSON object): ``classification`` is one
of ``fresh|stale_replay|superseded|malformed|unknown`` plus
``reasons``, ``report_to_hao``, ``ping_required``, ``dedupe_key``,
``event_id``, ``checked_at``, ``status_seq``, per-alert ``decisions``
and ``production_closed: false`` (this adapter landing is not, by
itself, a production-closed claim; see docs).

Fail-closed rules (never ping blind, never swallow a real alert):
malformed/wrong-type payload, trace ingest error/missing, status_seq
regression versus the ledger high-water mark, timestamps in the
future beyond ``max_clock_skew_s`` and classifier exceptions all
return ``ping_required: false`` with ``blocked: true``,
``alert_preserved: true`` and a stable reason; the ledger does not
mark such an alert pinged, so a later healthy call can still ping
exactly once.

Dedupe/idempotency: the dedupe key is
``event_id:alert_key:status_seq:alert_checked_at``. A repeat call
with the same key after a ping reservation returns
``duplicate_suppressed`` and no second ping. An alert first seen as
``stale_replay`` (or suppressed by a real heartbeat trace) is
recorded without pinging; when a later call classifies it ``fresh``
(fresher trace/current state), it reopens and pings exactly once.
The reservation is persisted atomically (flock + tmp file + rename +
fsync) BEFORE the caller pings, and ``confirm_ping`` /
``release_ping`` settle it afterwards, so concurrent callers cannot
double-ping and a failed ping can be released for one retry.
"""

import argparse
import fcntl
import hashlib
import json
import os
import statistics
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from validate_watchdog_alert_freshness import (  # noqa: E402
    DEFAULT_MAX_ALERT_AGE_S,
    MAX_INPUT_BYTES,
    parse_input,
    parse_timestamp,
    validate,
)

DEFAULT_MAX_CLOCK_SKEW_S = 120
CLASSIFICATIONS = ("fresh", "stale_replay", "superseded",
                   "malformed", "unknown")
_TRACE_KINDS = ("heartbeat", "claim", "done", "none")
_INGEST_STATES = ("ok", "error", "missing")


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_ts(value):
    if not isinstance(value, str) or not value or value != value.strip():
        return None
    try:
        return parse_timestamp(value)
    except ValueError:
        return None


def dedupe_key(event_id, alert_key, status_seq, alert_checked_at):
    raw = "%s:%s:%s:%s" % (event_id, alert_key, status_seq,
                           alert_checked_at)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return "%s:%s" % (raw, digest)


class _Ledger:
    """JSON dedupe ledger guarded by flock, written atomically."""

    def __init__(self, path):
        self.path = path
        self._lock_handle = None
        self.data = {"max_status_seq": None, "entries": {}}

    def __enter__(self):
        if self.path:
            directory = os.path.dirname(os.path.abspath(self.path))
            os.makedirs(directory, exist_ok=True)
            self._lock_handle = open(self.path + ".lock", "a+")
            fcntl.flock(self._lock_handle, fcntl.LOCK_EX)
            try:
                with open(self.path, "rb") as handle:
                    loaded = json.loads(handle.read().decode("utf-8"))
                if (isinstance(loaded, dict)
                        and isinstance(loaded.get("entries"), dict)):
                    self.data = loaded
            except FileNotFoundError:
                pass
            except (ValueError, UnicodeDecodeError, OSError):
                # Corrupt ledger: fail closed via a marker the caller
                # checks; never silently reset dedupe history.
                self.data = {"max_status_seq": None, "entries": {},
                             "corrupt": True}
        return self

    def save(self):
        if not self.path:
            return
        directory = os.path.dirname(os.path.abspath(self.path))
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".ledger-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self.data, handle, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
            dir_fd = os.open(directory, os.O_DIRECTORY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def __exit__(self, *exc):
        if self._lock_handle is not None:
            fcntl.flock(self._lock_handle, fcntl.LOCK_UN)
            self._lock_handle.close()
        return False


def _output(classification, reasons, checked_at=None, status_seq=None,
            decisions=None, blocked=False, errors=None):
    decisions = decisions or []
    ping = any(d.get("ping_required") for d in decisions)
    first = decisions[0] if decisions else {}
    return {
        "classification": classification,
        "reasons": reasons,
        "report_to_hao": bool(ping),
        "ping_required": bool(ping),
        "dedupe_key": first.get("dedupe_key"),
        "event_id": first.get("event_id"),
        "checked_at": checked_at,
        "status_seq": status_seq,
        "decisions": decisions,
        "blocked": blocked,
        "alert_preserved": True,
        "errors": errors or [],
        "production_closed": False,
        "writes": 0,
    }


def evaluate(payload, ledger_path=None, classifier=None):
    """Classify one alert payload; reserve dedupe before any ping.

    Returns the machine-readable decision dict. The caller pings only
    when ``ping_required`` is true, then calls ``confirm_ping`` (or
    ``release_ping`` if the ping itself failed).
    """
    classifier = classifier or validate
    if not isinstance(payload, dict):
        return _output("malformed", ["payload_not_object"], blocked=True)
    allowed = {"alert", "current", "expectation", "trace",
               "checked_at", "max_alert_age_s", "max_clock_skew_s"}
    unknown_keys = sorted(set(payload) - allowed, key=str)
    if unknown_keys:
        return _output("malformed",
                       ["unknown_field:%s" % k for k in unknown_keys],
                       blocked=True)
    alert = payload.get("alert")
    current = payload.get("current")
    if not isinstance(alert, dict) or not isinstance(current, dict):
        return _output("malformed", ["missing_alert_or_current"],
                       blocked=True)

    max_skew = payload.get("max_clock_skew_s",
                           DEFAULT_MAX_CLOCK_SKEW_S)
    if not _is_int(max_skew) or max_skew < 0 or max_skew > 86400:
        return _output("malformed", ["invalid_max_clock_skew_s"],
                       blocked=True)
    checked_at_raw = payload.get("checked_at",
                                 current.get("checked_at"))
    checked_at = _parse_ts(checked_at_raw)
    if checked_at is None:
        return _output("malformed", ["invalid_checked_at"],
                       blocked=True)
    status_seq = current.get("status_seq")
    if not _is_int(status_seq) or status_seq < 0:
        return _output("malformed", ["invalid_status_seq"],
                       checked_at=checked_at_raw, blocked=True)

    # Clock skew: any input timestamp too far in the future.
    for label, raw in (("alert", alert.get("checked_at")),
                       ("current", current.get("checked_at"))):
        parsed = _parse_ts(raw)
        if parsed is not None and \
                (parsed - checked_at).total_seconds() > max_skew:
            return _output(
                "malformed", ["clock_skew_future:%s" % label],
                checked_at=checked_at_raw, status_seq=status_seq,
                blocked=True)

    # Expectation / trace schema (strict, fail-closed).
    expectation = payload.get("expectation")
    if expectation is not None:
        if not isinstance(expectation, dict) or \
                set(expectation) - {"event_id", "role"} or \
                not isinstance(expectation.get("event_id"), str) or \
                not expectation.get("event_id"):
            return _output("malformed", ["invalid_expectation"],
                           checked_at=checked_at_raw,
                           status_seq=status_seq, blocked=True)
    trace = payload.get("trace")
    trace_at = None
    if trace is not None:
        if not isinstance(trace, dict) or \
                trace.get("ingest_status") not in _INGEST_STATES:
            return _output("malformed", ["invalid_trace"],
                           checked_at=checked_at_raw,
                           status_seq=status_seq, blocked=True)
        if trace["ingest_status"] != "ok":
            return _output(
                "unknown",
                ["trace_ingest_%s" % trace["ingest_status"]],
                checked_at=checked_at_raw, status_seq=status_seq,
                blocked=True)
        if trace.get("latest_trace_kind") not in _TRACE_KINDS or \
                not isinstance(trace.get("event_id"), str) or \
                not trace.get("event_id"):
            return _output("malformed", ["invalid_trace"],
                           checked_at=checked_at_raw,
                           status_seq=status_seq, blocked=True)
        if trace["latest_trace_kind"] != "none":
            trace_at = _parse_ts(trace.get("latest_trace_at"))
            if trace_at is None:
                return _output("malformed", ["invalid_trace_at"],
                               checked_at=checked_at_raw,
                               status_seq=status_seq, blocked=True)
            if (trace_at - checked_at).total_seconds() > max_skew:
                return _output("malformed",
                               ["clock_skew_future:trace"],
                               checked_at=checked_at_raw,
                               status_seq=status_seq, blocked=True)

    snapshot = {
        "alert": alert,
        "current": current,
        "max_alert_age_s": payload.get(
            "max_alert_age_s", DEFAULT_MAX_ALERT_AGE_S),
    }
    try:
        errors, summary = classifier(snapshot)
    except Exception as exc:  # classifier crash: never lose alert
        return _output(
            "unknown", ["classifier_exception:%s" % type(exc).__name__],
            checked_at=checked_at_raw, status_seq=status_seq,
            blocked=True)

    alert_checked_at = alert.get("checked_at")
    items = summary.get("alerts") or [
        {"alert_key": i.get("alert_key"), "event_id": i.get("event_id"),
         "classification": None}
        for i in (alert.get("alerts") or []) if isinstance(i, dict)
    ]

    if errors or summary.get("classification") == "inconsistent":
        reasons = ["validator:%s" % e.get("code") for e in errors] or \
            list(summary.get("reasons") or ["inconsistent"])
        decisions = [{
            "event_id": i.get("event_id"),
            "alert_key": i.get("alert_key"),
            "dedupe_key": dedupe_key(i.get("event_id"),
                                     i.get("alert_key"),
                                     status_seq, alert_checked_at),
            "classification": "malformed",
            "ping_required": False, "report_to_hao": False,
            "reasons": reasons,
        } for i in items]
        return _output("malformed", reasons,
                       checked_at=checked_at_raw,
                       status_seq=status_seq, decisions=decisions,
                       blocked=True, errors=errors)

    base_class = summary["classification"]  # actionable|stale|superseded
    mapped = {"actionable": "fresh"}.get(base_class, base_class)

    with _Ledger(ledger_path) as ledger:
        if ledger.data.get("corrupt"):
            return _output("unknown", ["dedupe_ledger_corrupt"],
                           checked_at=checked_at_raw,
                           status_seq=status_seq, blocked=True)
        high = ledger.data.get("max_status_seq")
        if _is_int(high) and status_seq < high:
            return _output(
                "unknown",
                ["status_seq_regression:%s<%s" % (status_seq, high)],
                checked_at=checked_at_raw, status_seq=status_seq,
                blocked=True)
        decisions = []
        overall_reasons = list(summary.get("reasons") or [])
        for item in items:
            event_id = item.get("event_id")
            alert_key = item.get("alert_key")
            key = dedupe_key(event_id, alert_key, status_seq,
                             alert_checked_at)
            item_class = {"actionable": "fresh"}.get(
                item.get("classification"), item.get("classification"))
            reasons = list(overall_reasons)
            ping = item_class == "fresh"

            if expectation is not None and \
                    expectation["event_id"] != event_id:
                item_class, ping = "superseded", False
                reasons = ["expectation_event_mismatch"]
            # Real trace after the alert suppresses the ping but the
            # evidence is recorded in the ledger entry below.
            if ping and trace is not None and \
                    trace.get("event_id") == event_id and \
                    trace_at is not None and \
                    _parse_ts(alert_checked_at) is not None and \
                    trace_at >= _parse_ts(alert_checked_at):
                ping = False
                reasons = ["trace_after_alert:%s"
                           % trace["latest_trace_kind"]]

            entry = ledger.data["entries"].get(key)
            reopened = False
            if ping and entry and entry.get("state") in (
                    "ping_reserved", "pinged"):
                ping = False
                reasons = ["duplicate_suppressed"]
            elif ping and entry and entry.get("state") in (
                    "stale_replay", "superseded", "suppressed",
                    "released"):
                reopened = True
                reasons = reasons + ["reopened_after_%s"
                                     % entry["state"]]

            if ping:
                state = "ping_reserved"
            elif "duplicate_suppressed" in reasons:
                state = entry.get("state") if entry else "pinged"
            elif reasons and reasons[0].startswith(
                    "trace_after_alert"):
                state = "suppressed"
            else:
                state = item_class
            ledger.data["entries"][key] = {
                "event_id": event_id, "alert_key": alert_key,
                "status_seq": status_seq,
                "alert_checked_at": alert_checked_at,
                "classification": item_class, "state": state,
                "reasons": reasons,
                "trace_at": trace.get("latest_trace_at")
                if trace else None,
                "checked_at": checked_at_raw,
                "reopened": reopened,
            }
            decisions.append({
                "event_id": event_id, "alert_key": alert_key,
                "dedupe_key": key, "classification": item_class,
                "ping_required": ping, "report_to_hao": ping,
                "reasons": reasons, "reopened": reopened,
            })
        if not _is_int(high) or status_seq > high:
            ledger.data["max_status_seq"] = status_seq
        ledger.save()

    overall = mapped
    if decisions and all(d["classification"] == "superseded"
                         for d in decisions):
        overall = "superseded"
    reasons = []
    for decision in decisions:
        for reason in decision["reasons"]:
            if reason not in reasons:
                reasons.append(reason)
    return _output(overall, reasons, checked_at=checked_at_raw,
                   status_seq=status_seq, decisions=decisions)


def _settle(ledger_path, key, state):
    with _Ledger(ledger_path) as ledger:
        if ledger.data.get("corrupt"):
            return {"ok": False, "reason": "dedupe_ledger_corrupt"}
        entry = ledger.data["entries"].get(key)
        if entry is None:
            return {"ok": False, "reason": "unknown_dedupe_key"}
        entry["state"] = state
        ledger.save()
        return {"ok": True, "dedupe_key": key, "state": state}


def confirm_ping(ledger_path, key):
    """Mark a reserved ping as actually delivered."""
    return _settle(ledger_path, key, "pinged")


def release_ping(ledger_path, key):
    """Release a reservation whose ping failed; next call may retry."""
    return _settle(ledger_path, key, "released")


def measure_overhead(samples=200):
    """Median/p95 evaluate() overhead on a fresh-alert payload."""
    payload = {
        "alert": {"checked_at": "2026-12-27T11:50:00+07:00",
                  "status_seq": 1794, "reason": "watchdog_silent",
                  "alerts": [{"alert_key": "qa-ack-overdue",
                              "event_id": "example-event-1"}]},
        "current": {"checked_at": "2026-12-27T11:51:00+07:00",
                    "status_seq": 1794,
                    "active_event_ids": ["example-event-1"]},
    }
    durations_ms = []
    for _ in range(samples):
        start = time.perf_counter()
        evaluate(payload)  # no ledger: pure classify overhead
        durations_ms.append((time.perf_counter() - start) * 1000)
    durations_ms.sort()
    return {
        "samples": samples,
        "median_ms": round(statistics.median(durations_ms), 4),
        "p95_ms": round(durations_ms[int(0.95 * samples) - 1], 4),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", help="payload JSON (default stdin)")
    parser.add_argument("--ledger", help="dedupe ledger JSON path")
    parser.add_argument("--benchmark", action="store_true")
    parser.add_argument("--samples", type=int, default=200)
    args = parser.parse_args(argv)
    if args.benchmark:
        print(json.dumps(measure_overhead(args.samples),
                         sort_keys=True))
        return 0
    try:
        if args.file:
            with open(args.file, "rb") as handle:
                raw = handle.read(MAX_INPUT_BYTES + 1)
        else:
            raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        payload = parse_input(raw)
    except Exception as exc:
        print(json.dumps(_output(
            "malformed",
            ["unreadable_input:%s" % getattr(exc, "code",
                                             type(exc).__name__)],
            blocked=True), sort_keys=True))
        return 2
    result = evaluate(payload, ledger_path=args.ledger)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["classification"] in (
        "fresh", "stale_replay", "superseded") else 2


if __name__ == "__main__":
    sys.exit(main())
