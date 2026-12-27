#!/usr/bin/env python3
"""Caller adapter wiring the breaker gate before a signal send (#259).

The adapter is the canonical caller-side seam between a Lead caller
and ``lead_decision_gate.decide``:

- It receives a fresh observer report plus the real worker/request
  (including ``signal_kind`` and any Lead ``override``).
- It calls the gate *before* any controlled/experimental signal.
- It invokes the sender callback only when the gate decision is
  ``allow``. Deny, escalate, fail-closed, malformed/stale observer
  state, a gate exception and a sender exception never trigger an
  additional send, and every outcome returns one machine-readable
  evidence dict (JSON-serializable).
- ``report_to_hao``/``actionable`` are surfaced when the queue age
  exceeds 60s or the gate report requires it.
- A Lead override is honored only through the existing gate
  contract; the evidence records the actual ``breaker_before`` /
  ``breaker_after`` and ``attempt_budget`` for the send.
- Duplicate invocation with the same idempotency key never sends
  twice, including after a sender exception (outcome unknown).

The adapter itself sends no real signal, rearms nothing and deploys
nothing: the sender callback is supplied by the caller. The CLI is a
canary only -- its sender records the payload and reports
``real_signal_sent: false``.

Exit codes (CLI): 0 sent/allow (or duplicate of a sent key),
1 deny, 2 fail_closed, 3 escalate.
"""

import argparse
import copy
import math
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lead_decision_gate as gate  # noqa: E402

QUEUE_ALERT_ABOVE_SECONDS = 60
_DECISIONS = ("allow", "deny", "escalate")

# Deterministic range contract for numeric gate-report seam fields.
# The real gate already bounds observer remaining to its limit and an
# override budget to the remaining breaker count; the adapter repeats
# those bounds (plus generous count/age caps) so a malformed seam
# report -- huge-int, negative or over-cap -- fails closed instead of
# reaching the sender. Caps are far above every legitimate gate state
# (remaining limit 200, GitHub limit 100, deny above 80 attempts).
REMAINING_MAX = gate.REMAINING_LIMIT
ATTEMPT_BUDGET_MAX = gate.REMAINING_LIMIT
GITHUB_ATTEMPTS_MAX = 100_000
QUEUE_DEPTH_MAX = 100_000
QUEUE_AGE_MAX_SECONDS = 365 * 24 * 60 * 60


def _jsonable(value):
    """Return a strict-JSON-safe copy of an evidence echo.

    Non-finite floats (NaN, Infinity, -Infinity) anywhere in the
    echoed gate report / sender result are replaced by their string
    names, so ``json.dumps(evidence, allow_nan=False)`` never raises
    on a malformed seam value that was echoed for diagnosis. Values
    that are not JSON-serializable at all collapse to a type marker.
    """
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return value
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    try:
        json.dumps(value, allow_nan=False)
        return value
    except (TypeError, ValueError):
        return {"repr_type": type(value).__name__}


def _is_strict_int(value):
    return type(value) is int


def _is_reason_list(value):
    return isinstance(value, list) and \
        all(isinstance(item, str) for item in value)


def _int_range_error(field, value, minimum, maximum):
    """Detail string if value is not a strict int in [minimum, maximum]."""
    if not _is_strict_int(value):
        return "report.%s must be an integer, got %s" % (
            field, type(value).__name__)
    if value < minimum or value > maximum:
        return "report.%s out of range [%d, %d]" % (
            field, minimum, maximum)
    return None


# Canonical gate-report shape (lead_decision_gate.decide). Strict
# presence at every level (Lead adjudication, Issue #259 ASSIGN
# 8117828011): a seam report must carry every canonical field,
# numeric and non-numeric alike, with no defaulting or coercion,
# and must not invent unknown fields at any level. Missing/extra
# is malformed, never a silent allow.
_REPORT_KEYS = frozenset((
    "decision", "reasons", "deny_reasons", "escalate_reasons",
    "breaker_breach_reasons", "overridden_reasons", "signal_kind",
    "thresholds", "observer", "worker", "override",
    "override_applied", "override_ignored", "alert",
    "report_to_hao", "actionable", "read_only", "signal_sent",
    "breaker_overridden"))
_REPORT_REQUIRED = (
    "decision", "reasons", "deny_reasons", "escalate_reasons",
    "breaker_breach_reasons", "overridden_reasons", "signal_kind",
    "thresholds", "observer", "worker", "override",
    "override_applied", "override_ignored", "alert",
    "report_to_hao", "actionable", "read_only", "signal_sent",
    "breaker_overridden")
_OBSERVER_KEYS = frozenset((
    "remaining", "limit", "github_attempts", "github_limit",
    "breaker_observed_age_seconds", "queue_depth",
    "queue_oldest_age_seconds", "queue_observed_age_seconds",
    "alerts"))
_OBSERVER_REQUIRED = (
    "remaining", "limit", "github_attempts", "github_limit",
    "breaker_observed_age_seconds", "queue_depth",
    "queue_oldest_age_seconds", "queue_observed_age_seconds",
    "alerts")
_ALERT_KEYS = frozenset(("report_to_hao", "actionable", "reasons"))
_OVERRIDE_KEYS = frozenset((
    "approved_by", "explicit", "attempt_budget", "breaker_before",
    "breaker_after", "reason"))
_BREAKER_VIEW_KEYS = frozenset(("remaining", "github_attempts"))
_THRESHOLDS = {
    "remaining_deny_below": gate.REMAINING_DENY_BELOW,
    "remaining_limit": gate.REMAINING_LIMIT,
    "github_attempts_deny_above": gate.GITHUB_DENY_ABOVE,
    "github_limit": gate.GITHUB_LIMIT,
    "queue_age_escalate_above_seconds":
        gate.QUEUE_AGE_ESCALATE_ABOVE_SECONDS,
    "idle_escalate_above_seconds": gate.IDLE_ESCALATE_ABOVE_SECONDS,
}
_WORKER_KEYS = frozenset((
    "worker_id", "idle_seconds", "backlog_ready",
    "backlog_ready_count", "observed_age_seconds", "signal_kind"))


def _unknown_keys(obj, allowed, path):
    unknown = sorted(set(obj) - allowed, key=repr)
    if unknown:
        return "report.%s has unknown field(s): %s" % (
            path, ", ".join(repr(k) for k in unknown))
    return None


def _missing_keys(obj, required, path):
    missing = [k for k in required if k not in obj]
    if missing:
        return "report.%s missing field(s): %s" % (
            path, ", ".join(missing))
    return None


def _age_error(field, value):
    if type(value) not in (int, float) or isinstance(value, bool) or \
            value < 0 or value > QUEUE_AGE_MAX_SECONDS or \
            (type(value) is float and not math.isfinite(value)):
        return ("report.%s must be a finite number in [0, %d]"
                % (field, QUEUE_AGE_MAX_SECONDS))
    return None


def _validate_breaker_view(view, path):
    """Detail string if a breaker view is not exactly the canonical
    {remaining, github_attempts} strict-int range shape."""
    if not isinstance(view, dict):
        return "report.%s must be an object, got %s" % (
            path, type(view).__name__)
    error = _unknown_keys(view, _BREAKER_VIEW_KEYS, path)
    if error is not None:
        return error
    error = _missing_keys(view, ("remaining", "github_attempts"), path)
    if error is not None:
        return error
    for sub, maximum in (("remaining", REMAINING_MAX),
                         ("github_attempts", GITHUB_ATTEMPTS_MAX)):
        error = _int_range_error("%s.%s" % (path, sub), view[sub],
                                 0, maximum)
        if error is not None:
            return error
    return None


def _validate_gate_report(report, decision=None):
    """Return a detail string if a gate report is malformed.

    The gate is a seam: strict presence of every canonical field at
    every level (report, thresholds, observer, worker, alert,
    override incl. approved_by/explicit/reason, breaker views),
    numeric and non-numeric alike, no unknown/extra field, and the
    type/range contract for every field. Any violation fails
    closed as evidence, never raises out of ``send_signal`` and never
    reaches the sender. ``override`` may be ``None`` only when no
    override was applied (the real gate shape).
    """
    error = _unknown_keys(report, _REPORT_KEYS, "")
    if error is not None:
        return error.replace("report. has", "report has")
    error = _missing_keys(report, _REPORT_REQUIRED, "")
    if error is not None:
        return error.replace("report. missing", "report missing")
    if report["decision"] not in ("allow", "deny", "escalate"):
        return "report.decision must be allow/deny/escalate"
    if decision is not None and report["decision"] != decision:
        return "report.decision %r does not match gate decision %r" % (
            report["decision"], decision)
    for field in ("reasons", "deny_reasons", "escalate_reasons",
                  "breaker_breach_reasons", "overridden_reasons"):
        if not _is_reason_list(report[field]):
            return "report.%s must be a list of strings" % field
    for field in ("override_applied", "override_ignored",
                  "report_to_hao", "actionable", "read_only",
                  "signal_sent", "breaker_overridden"):
        if type(report[field]) is not bool:
            return "report.%s must be a boolean" % field
    if report["signal_kind"] not in gate.SIGNAL_KINDS:
        return "report.signal_kind must be one of %r" % (
            gate.SIGNAL_KINDS,)
    thresholds = report["thresholds"]
    if not isinstance(thresholds, dict):
        return "report.thresholds must be an object"
    error = _unknown_keys(thresholds, frozenset(_THRESHOLDS),
                          "thresholds")
    if error is not None:
        return error
    error = _missing_keys(thresholds, tuple(_THRESHOLDS), "thresholds")
    if error is not None:
        return error
    for field, expected in _THRESHOLDS.items():
        if type(thresholds[field]) is not int or \
                thresholds[field] != expected:
            return "report.thresholds.%s must be %d" % (
                field, expected)
    worker = report["worker"]
    if not isinstance(worker, dict):
        return "report.worker must be an object"
    error = _unknown_keys(worker, _WORKER_KEYS, "worker")
    if error is not None:
        return error
    error = _missing_keys(
        worker,
        ("worker_id", "idle_seconds", "backlog_ready",
         "backlog_ready_count", "observed_age_seconds",
         "signal_kind"),
        "worker")
    if error is not None:
        return error
    if worker["worker_id"] is not None and \
            not isinstance(worker["worker_id"], str):
        return "report.worker.worker_id must be a string or null"
    if worker["idle_seconds"] is None:
        return "report.worker.idle_seconds must be an integer"
    error = _int_range_error("worker.idle_seconds",
                             worker["idle_seconds"], 0,
                             QUEUE_AGE_MAX_SECONDS)
    if error is not None:
        return error
    if worker["backlog_ready_count"] is not None:
        error = _int_range_error("worker.backlog_ready_count",
                                 worker["backlog_ready_count"], 0,
                                 QUEUE_AGE_MAX_SECONDS)
        if error is not None:
            return error
    if type(worker["backlog_ready"]) is not bool:
        return "report.worker.backlog_ready must be a boolean"
    error = _age_error("worker.observed_age_seconds",
                       worker["observed_age_seconds"])
    if error is not None:
        return error
    if worker["signal_kind"] not in gate.SIGNAL_KINDS:
        return "report.worker.signal_kind must be one of %r" % (
            gate.SIGNAL_KINDS,)
    observer = report["observer"]
    if not isinstance(observer, dict):
        return "report.observer must be an object, got %s" % (
            type(observer).__name__,)
    error = _unknown_keys(observer, _OBSERVER_KEYS, "observer")
    if error is not None:
        return error
    error = _missing_keys(observer, _OBSERVER_REQUIRED, "observer")
    if error is not None:
        return error
    for field, maximum in (("remaining", REMAINING_MAX),
                           ("github_attempts", GITHUB_ATTEMPTS_MAX),
                           ("queue_depth", QUEUE_DEPTH_MAX)):
        error = _int_range_error("observer." + field, observer[field],
                                 0, maximum)
        if error is not None:
            return error
    for field, expected in (("limit", gate.REMAINING_LIMIT),
                            ("github_limit", gate.GITHUB_LIMIT)):
        if type(observer[field]) is not int or \
                observer[field] != expected:
            return "report.observer.%s must be %d" % (field, expected)
    for field in ("queue_oldest_age_seconds",
                  "breaker_observed_age_seconds",
                  "queue_observed_age_seconds"):
        error = _age_error("observer." + field, observer[field])
        if error is not None:
            return error
    alerts = observer["alerts"]
    if not _is_reason_list(alerts) or \
            len(set(alerts)) != len(alerts) or \
            not set(alerts) <= gate.KNOWN_ALERTS:
        return "report.observer.alerts must be known alert names"
    alert = report["alert"]
    if not isinstance(alert, dict):
        return "report.alert must be an object, got %s" % (
            type(alert).__name__,)
    error = _unknown_keys(alert, _ALERT_KEYS, "alert")
    if error is not None:
        return error
    error = _missing_keys(alert, ("report_to_hao", "actionable",
                                  "reasons"), "alert")
    if error is not None:
        return error
    if not _is_reason_list(alert["reasons"]):
        return "report.alert.reasons must be a list of strings"
    for field in ("report_to_hao", "actionable"):
        if type(alert[field]) is not bool:
            return "report.alert.%s must be a boolean" % field
    override = report["override"]
    if report["override_applied"] and not override:
        return "report.override_applied without override object"
    if override is not None:
        if not isinstance(override, dict):
            return "report.override must be an object or null, got %s" % (
                type(override).__name__,)
        error = _unknown_keys(override, _OVERRIDE_KEYS, "override")
        if error is not None:
            return error
        error = _missing_keys(
            override,
            ("approved_by", "explicit", "attempt_budget",
             "breaker_before", "breaker_after", "reason"),
            "override")
        if error is not None:
            return error
        if override["approved_by"] != "Lead":
            return "report.override.approved_by must be 'Lead'"
        if override["explicit"] is not True:
            return "report.override.explicit must be true"
        if override["reason"] is not None \
                and (not isinstance(override["reason"], str)
                     or not override["reason"].strip()):
            return "report.override.reason must be a string or null"
        error = _int_range_error("override.attempt_budget",
                                 override["attempt_budget"],
                                 1, ATTEMPT_BUDGET_MAX)
        if error is not None:
            return error
        for field in ("breaker_before", "breaker_after"):
            error = _validate_breaker_view(
                override[field], "override." + field)
            if error is not None:
                return error
    return None


class CallerAdapter:
    """Gate-then-send adapter with idempotency-key deduplication."""

    def __init__(self, sender, decide=None):
        self._sender = sender
        self._decide = decide if decide is not None else gate.decide
        self._seen = {}
        self._lock = threading.Lock()

    def send_signal(self, observer, request, idempotency_key, now=None):
        """Return one evidence dict; invoke sender at most once per key."""
        started = time.perf_counter()
        with self._lock:
            if isinstance(idempotency_key, str) and \
                    idempotency_key.strip() and \
                    idempotency_key in self._seen:
                evidence = copy.deepcopy(self._seen[idempotency_key])
                evidence["duplicate_invocation"] = True
                evidence["original_signal_sent"] = evidence["signal_sent"]
                evidence["signal_sent"] = False
                evidence["sender_attempted"] = False
                evidence["overhead_ms"] = round(
                    (time.perf_counter() - started) * 1000, 3)
                return evidence
            evidence = self._send_once(observer, request,
                                       idempotency_key, now)
            if isinstance(idempotency_key, str) and \
                    idempotency_key.strip():
                self._seen[idempotency_key] = copy.deepcopy(evidence)
            evidence["overhead_ms"] = round(
                (time.perf_counter() - started) * 1000, 3)
            return evidence

    def _base(self, idempotency_key, request):
        signal_kind = request.get("signal_kind", "controlled") \
            if isinstance(request, dict) else None
        return {
            "decision": "fail_closed",
            "reason": None,
            "detail": None,
            "signal_kind": signal_kind,
            "idempotency_key": idempotency_key
            if isinstance(idempotency_key, str) else None,
            "duplicate_invocation": False,
            "sender_attempted": False,
            "signal_sent": False,
            "sender_outcome": "not_attempted",
            "sender_result": None,
            "gate_report": None,
            "override_applied": False,
            "attempt_budget": None,
            "breaker_before": None,
            "breaker_after": None,
            "breaker_after_source": None,
            "report_to_hao": True,
            "actionable": True,
            "alert_reasons": [],
            "overhead_ms": 0.0,
        }

    def _fail(self, evidence, reason, detail):
        evidence.update(decision="fail_closed", reason=reason,
                        detail=str(detail), signal_sent=False,
                        sender_attempted=False,
                        sender_outcome="not_attempted",
                        report_to_hao=True, actionable=True)
        if reason not in evidence["alert_reasons"]:
            evidence["alert_reasons"].append(reason)
        return evidence

    def _send_once(self, observer, request, idempotency_key, now):
        evidence = self._base(idempotency_key, request)
        if not callable(self._sender):
            return self._fail(evidence, "sender_not_callable",
                              "sender callback is not callable")
        if not isinstance(idempotency_key, str) or \
                not idempotency_key.strip():
            return self._fail(evidence, "missing_idempotency_key",
                              "idempotency_key must be a non-empty string")
        if not isinstance(observer, dict):
            return self._fail(evidence, "malformed_observer",
                              "observer report must be an object")
        if not isinstance(request, dict):
            return self._fail(evidence, "malformed_request",
                              "worker/request must be an object")
        if now is None:
            now = datetime.now(timezone.utc)
        try:
            result = self._decide(copy.deepcopy(observer),
                                  copy.deepcopy(request), now)
        except gate.FailClosed as exc:
            return self._fail(evidence, exc.reason, exc.detail)
        except Exception as exc:  # gate blew up: never send
            return self._fail(evidence, "gate_exception",
                              "%s: %s" % (type(exc).__name__, exc))
        if not (isinstance(result, tuple) and len(result) == 3):
            return self._fail(evidence, "malformed_gate_report",
                              "gate must return (decision, exit, report)")
        decision, _exit_code, report = result
        if decision not in _DECISIONS or not isinstance(report, dict):
            return self._fail(evidence, "malformed_gate_report",
                              "decision=%r report type=%s"
                              % (decision, type(report).__name__))
        malformed = _validate_gate_report(report, decision)
        if malformed is not None:
            evidence["gate_report"] = _jsonable(report)
            return self._fail(evidence, "malformed_gate_report",
                              malformed)

        evidence["decision"] = decision
        evidence["gate_report"] = _jsonable(report)
        evidence["signal_kind"] = report.get(
            "signal_kind", evidence["signal_kind"])
        evidence["override_applied"] = bool(
            report.get("override_applied"))
        observer_view = report.get("observer") or {}
        queue_age = observer_view.get("queue_oldest_age_seconds")
        alert_reasons = list(
            (report.get("alert") or {}).get("reasons") or [])
        if isinstance(queue_age, (int, float)) and \
                queue_age > QUEUE_ALERT_ABOVE_SECONDS and \
                "queue_age_above_threshold" not in alert_reasons:
            alert_reasons.append("queue_age_above_threshold")
        evidence["alert_reasons"] = alert_reasons
        surface = bool(report.get("report_to_hao")) or \
            bool(report.get("actionable")) or bool(alert_reasons)
        evidence["report_to_hao"] = surface
        evidence["actionable"] = surface

        override = report.get("override") or {}
        if _is_strict_int(observer_view.get("remaining")) and \
                _is_strict_int(observer_view.get("github_attempts")):
            evidence["breaker_before"] = {
                "remaining": observer_view["remaining"],
                "github_attempts": observer_view["github_attempts"],
            }
        if evidence["override_applied"] and override:
            evidence["attempt_budget"] = _jsonable(
                override.get("attempt_budget"))
            evidence["breaker_before"] = _jsonable(
                override.get("breaker_before"))
            evidence["breaker_after"] = _jsonable(
                override.get("breaker_after"))
            evidence["breaker_after_source"] = "override_projection"
        elif evidence["breaker_before"] is not None:
            evidence["attempt_budget"] = 1
            evidence["breaker_after"] = {
                "remaining": evidence["breaker_before"]["remaining"] - 1,
                "github_attempts":
                    evidence["breaker_before"]["github_attempts"] + 1,
            }
            evidence["breaker_after_source"] = "projection"

        if decision != "allow":
            evidence["reason"] = (report.get("reasons") or [decision])[0] \
                if report.get("reasons") else decision
            return evidence

        evidence["sender_attempted"] = True
        try:
            sender_result = self._sender(copy.deepcopy(request))
        except Exception as exc:  # outcome unknown: never resend
            evidence.update(
                reason="sender_exception",
                detail="%s: %s" % (type(exc).__name__, exc),
                signal_sent=False,
                sender_outcome="exception_unknown",
                report_to_hao=True, actionable=True)
            if "sender_exception" not in evidence["alert_reasons"]:
                evidence["alert_reasons"].append("sender_exception")
            return evidence
        evidence["signal_sent"] = True
        evidence["sender_outcome"] = "sent"
        evidence["sender_result"] = _jsonable(sender_result)
        if isinstance(sender_result, dict) and \
                "breaker_after" in sender_result:
            # Caller observed the real post-send breaker state, but
            # only promote it after the same strict shape/range
            # contract as a gate breaker view. A malformed observed
            # view (missing/extra, huge-int, NaN/Infinity, string,
            # bool/float, {}) keeps the projected evidence and is
            # surfaced, never recorded as sender_observed.
            observed = sender_result["breaker_after"]
            if _validate_breaker_view(observed,
                                      "sender.breaker_after") is None:
                evidence["breaker_after"] = _jsonable(observed)
                evidence["breaker_after_source"] = "sender_observed"
            else:
                evidence["report_to_hao"] = True
                evidence["actionable"] = True
                if "sender_breaker_after_malformed" not in \
                        evidence["alert_reasons"]:
                    evidence["alert_reasons"].append(
                        "sender_breaker_after_malformed")
        return evidence


def _canary_sender(record):
    def send(request):
        record.append(request)
        return {"canary": True, "real_signal_sent": False}
    return send


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Canary caller adapter: gate, then record only.")
    parser.add_argument("--observer", required=True)
    parser.add_argument("--worker", required=True)
    parser.add_argument("--idempotency-key", required=True)
    parser.add_argument("--now", default=None,
                        help="ISO 8601 timestamp with timezone")
    args = parser.parse_args(argv)
    try:
        now = (gate.parse_timestamp(args.now, "--now") if args.now
               else datetime.now(timezone.utc))
        observer = gate.load_json_file(args.observer, "observer")
        worker = gate.load_json_file(args.worker, "worker")
    except gate.FailClosed as exc:
        print(json.dumps({
            "decision": "fail_closed", "reason": exc.reason,
            "detail": exc.detail, "signal_sent": False,
            "real_signal_sent": False, "canary": True,
            "report_to_hao": True, "actionable": True,
        }, ensure_ascii=False, sort_keys=True))
        return 2
    record = []
    adapter = CallerAdapter(_canary_sender(record))
    evidence = adapter.send_signal(observer, worker,
                                   args.idempotency_key, now=now)
    evidence["canary"] = True
    evidence["real_signal_sent"] = False
    evidence["canary_recorded"] = len(record)
    print(json.dumps(evidence, ensure_ascii=False, sort_keys=True,
                     allow_nan=False))
    return {"allow": 0, "deny": 1, "fail_closed": 2,
            "escalate": 3}[evidence["decision"]]


if __name__ == "__main__":
    raise SystemExit(main())
