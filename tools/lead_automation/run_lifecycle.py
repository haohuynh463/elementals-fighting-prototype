#!/usr/bin/env python3
"""Pure run-lifecycle trace validator + classifier (Issue #141).

A worker run can end in ways that look identical from the outside --
silence.  This module is the deterministic, read-only contract that
tells them apart from an explicit trace of lifecycle records, so a
continuation / end-of-run gate can be built on evidence instead of
guessing:

* ``completed`` -- a valid ``done`` terminal record exists.
* ``blocked`` -- the latest terminal record is ``blocked`` with no
  resume after it.
* ``claim_only_silence`` -- the run claimed, then went silent past its
  lease with no heartbeat/checkpoint progress.
* ``heartbeat_then_silence`` -- real progress was reported, then the
  lease expired with no terminal record.
* ``run_ended_without_terminal`` -- ``run_end`` after a claim with no
  ``done``/``blocked``/handoff before it: the run process ended while
  the work was still owned.
* ``interrupted_unknown`` -- interrupted, never claimed, malformed, or
  otherwise not classifiable as healthy/terminal.
* ``healthy_working`` -- claimed/progressing and still inside lease.

The module performs no I/O in its core API (``validate_trace`` /
``classify_trace``): callers supply the trace (a list of record dicts)
and optionally ``now``.  It never writes to GitHub, never assigns
work, and never extends a lease -- it only judges a trace.  Wiring it
into watchdog/continuation production paths is a separate slice.

Trace record schema (all fields required):

``event_id``, ``work_key``, ``role``, ``run_id``, ``fence``,
``phase``, ``timestamp``, ``wake_source``, ``evidence``,
``next_deadline``.

Phases: ``assigned``, ``wake``, ``claim``, ``heartbeat_progress``,
``checkpoint``, ``blocked``, ``done``, ``run_end``, ``interrupted``,
``unknown_silence``.

Fail-closed rules enforced by the validator include: missing/empty
fields, malformed timestamps, identity drift (event/work/role change
mid-trace), timestamp regression without a recorded reason, invalid
phase transitions, ``run_end`` after claim without a terminal/handoff,
empty heartbeats/checkpoints (progress evidence must be real:
false/0/empty/unrelated evidence is not progress; a heartbeat may
not lease more than 300 seconds), a supplied malformed/naive ``now``, stale (regressing) fence, a fence
change without a preceding handoff/end, and two runs live under the
same fence at once.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

REQUIRED_FIELDS = (
    "event_id", "work_key", "role", "run_id", "fence", "phase",
    "timestamp", "wake_source", "evidence", "next_deadline",
)
PHASES = {
    "assigned", "wake", "claim", "heartbeat_progress", "checkpoint",
    "blocked", "done", "run_end", "interrupted", "unknown_silence",
}
TERMINAL_PHASES = {"done", "blocked"}
PROGRESS_PHASES = {"heartbeat_progress", "checkpoint"}
# A heartbeat-progress lease may cover at most 300 seconds (ASSIGN
# contract: heartbeat-progress tối đa 300 giây/lần).
MAX_HEARTBEAT_LEASE_SECONDS = 300

# Allowed next phases per phase.  Anything not listed is an invalid
# transition (e.g. heartbeat before claim, claim after done, a second
# claim from the same run, done after blocked without a resume).
TRANSITIONS = {
    "assigned": {"wake", "claim", "blocked", "unknown_silence"},
    "wake": {"claim", "blocked", "run_end", "interrupted",
             "unknown_silence"},
    "claim": {"heartbeat_progress", "checkpoint", "blocked", "done",
              "run_end", "interrupted", "unknown_silence"},
    "heartbeat_progress": {"heartbeat_progress", "checkpoint",
                           "blocked", "done", "run_end", "interrupted",
                           "unknown_silence"},
    "checkpoint": {"heartbeat_progress", "checkpoint", "blocked",
                   "done", "run_end", "interrupted", "unknown_silence",
                   # continuation / takeover after a handoff checkpoint
                   "wake", "claim"},
    "blocked": {"wake", "run_end", "unknown_silence"},
    "done": {"run_end"},
    "run_end": {"wake"},
    "interrupted": {"wake", "blocked", "unknown_silence"},
    "unknown_silence": {"wake", "claim", "blocked", "interrupted"},
}
START_PHASES = {"assigned", "wake", "claim"}
# Phases after which a *different* run may legitimately appear (with a
# higher fence): the previous run ended, was interrupted, handed off,
# or reached a terminal record.
RUN_RELEASE_PHASES = {"run_end", "interrupted", "done", "blocked",
                      "unknown_silence"}
HEARTBEAT_EVIDENCE_KEYS = (
    "progress", "files_changed", "target_files", "tests", "test",
    "next_step", "checkpoint",
)


def _parse_timestamp(value):
    """Return an aware datetime or None.  Naive timestamps are invalid:
    a trace that cannot be ordered across machines is malformed."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _non_empty(value) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict)):
        return bool(value)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return value is not None


def _has_progress_evidence(record) -> bool:
    """True only for real progress/handoff evidence.

    ``{"progress": false}`` / ``{"progress": 0}`` / ``{}`` /
    ``{"foo": "bar"}`` are not progress: an empty heartbeat or
    checkpoint must never extend a lease or count as progress_ever.
    """
    evidence = record.get("evidence")
    if not isinstance(evidence, dict):
        return False
    if evidence.get("handoff") is True:
        return True
    return any(_non_empty(evidence.get(key))
               for key in HEARTBEAT_EVIDENCE_KEYS)


def _resolve_now(now):
    """Return (aware datetime or None, malformed flag).

    ``now=None`` means "not supplied" (fall back to last record).
    A supplied but malformed/naive ``now`` is a fault: silently
    falling back would mask an expired lease as healthy_working.
    """
    if now is None:
        return None, False
    if isinstance(now, datetime):
        if now.tzinfo is None or now.utcoffset() is None:
            return None, True
        return now, False
    parsed = _parse_timestamp(now)
    return parsed, parsed is None


def _is_handoff(record) -> bool:
    evidence = record.get("evidence")
    return (record.get("phase") == "checkpoint"
            and isinstance(evidence, dict)
            and evidence.get("handoff") is True)


def _error(errors, index, code, message):
    errors.append({"index": index, "code": code, "message": message})


def validate_trace(trace) -> dict:
    """Validate a lifecycle trace.  Pure; collects every error found
    (never raises on malformed input) so callers see all faults at
    once instead of fixing them one round-trip at a time."""
    errors = []
    if not isinstance(trace, list) or not trace:
        _error(errors, None, "empty_or_malformed_trace",
               "trace must be a non-empty list of record dicts")
        return {"valid": False, "errors": errors, "records": 0}

    identity = None          # (event_id, work_key, role) of record 0
    prev = None              # previous record dict
    prev_ts = None
    max_fence = None
    live_run = None          # run_id currently owning the work
    live_fence = None
    claimed = False          # a claim has been seen for the live run
    terminal_since_claim = False
    handoff_since_claim = False

    for index, record in enumerate(trace):
        if not isinstance(record, dict):
            _error(errors, index, "malformed_record",
                   "record must be a dict")
            prev = None
            continue

        for field in REQUIRED_FIELDS:
            if field not in record:
                _error(errors, index, "missing_field",
                       f"missing required field: {field}")
        for field in ("event_id", "work_key", "role", "run_id",
                      "wake_source"):
            if field in record and not _non_empty(record[field]):
                _error(errors, index, "empty_field",
                       f"field must be a non-empty string: {field}")
            elif field in record and not isinstance(record[field], str):
                _error(errors, index, "malformed_field",
                       f"field must be a string: {field}")

        phase = record.get("phase")
        if phase not in PHASES:
            _error(errors, index, "unknown_phase",
                   f"unknown phase: {phase!r}")
            phase = None
        evidence = record.get("evidence")
        if "evidence" in record and not isinstance(evidence, dict):
            _error(errors, index, "malformed_evidence",
                   "evidence must be a dict")

        fence = record.get("fence")
        fence_ok = isinstance(fence, int) and not isinstance(fence, bool)
        if "fence" in record and (not fence_ok or fence < 1):
            _error(errors, index, "malformed_fence",
                   "fence must be a positive integer")
            fence_ok = False

        ts = _parse_timestamp(record.get("timestamp"))
        if "timestamp" in record and ts is None:
            _error(errors, index, "malformed_timestamp",
                   "timestamp must be ISO-8601 with timezone")
        deadline_raw = record.get("next_deadline")
        deadline = _parse_timestamp(deadline_raw)
        if deadline_raw is not None and deadline is None:
            _error(errors, index, "malformed_next_deadline",
                   "next_deadline must be ISO-8601 with timezone or null")
        if (deadline_raw is None and phase is not None
                and phase not in TERMINAL_PHASES and phase != "run_end"):
            _error(errors, index, "missing_next_deadline",
                   "non-terminal record must carry next_deadline")
        if ts is not None and deadline is not None and deadline < ts:
            _error(errors, index, "deadline_before_timestamp",
                   "next_deadline is before timestamp")

        # Identity must not drift mid-trace: a record for another
        # event/work/role spliced into this trace is malformed.
        record_identity = (record.get("event_id"), record.get("work_key"),
                           record.get("role"))
        if identity is None:
            identity = record_identity
        elif record_identity != identity:
            _error(errors, index, "identity_mismatch",
                   "event_id/work_key/role changed mid-trace")

        # Timestamp regression needs a recorded reason (clock skew,
        # replay ingest, ...); silent reordering hides real faults.
        if ts is not None and prev_ts is not None and ts < prev_ts:
            reason = record.get("timestamp_regression_reason")
            if not _non_empty(reason) and isinstance(evidence, dict):
                reason = (evidence.get("timestamp_regression_reason")
                          or evidence.get("clock_skew_reason"))
            if not _non_empty(reason):
                _error(errors, index, "timestamp_regression",
                       "timestamp moved backwards without a reason")
        if ts is not None:
            prev_ts = ts

        # Phase transitions.
        if index == 0 and phase is not None and phase not in START_PHASES:
            _error(errors, index, "invalid_start_phase",
                   f"trace must start with assigned/wake/claim, not {phase}")
        if prev is not None and phase is not None:
            prev_phase = prev.get("phase")
            if prev_phase in TRANSITIONS and phase not in TRANSITIONS[prev_phase]:
                _error(errors, index, "invalid_transition",
                       f"{prev_phase} -> {phase} is not allowed")

        # Fence monotonicity + duplicate live runs.
        if fence_ok:
            if max_fence is not None and fence < max_fence:
                _error(errors, index, "stale_fence",
                       f"fence {fence} is below max fence seen {max_fence}")
            run_id = record.get("run_id")
            prev_phase = prev.get("phase") if prev else None
            released = (prev_phase in RUN_RELEASE_PHASES
                        or (prev is not None and _is_handoff(prev)))
            if live_run is not None and run_id != live_run and not released:
                code = ("duplicate_run_same_fence" if fence == live_fence
                        else "duplicate_live_run")
                _error(errors, index, code,
                       f"run {run_id!r} appeared while run {live_run!r} "
                       "still owns the work")
            if (max_fence is not None and fence > max_fence
                    and not released and index > 0):
                _error(errors, index, "fence_change_without_release",
                       "fence increased without handoff/end/interruption")
            max_fence = fence if max_fence is None else max(max_fence, fence)
            if phase in ("wake", "claim") or live_run is None or released:
                live_run, live_fence = run_id, fence

        # Claim / terminal bookkeeping for the run_end rule.
        if phase == "claim":
            claimed = True
            terminal_since_claim = False
            handoff_since_claim = False
        elif phase in TERMINAL_PHASES:
            terminal_since_claim = True
        elif _is_handoff(record):
            handoff_since_claim = True
        elif phase == "run_end":
            if claimed and not terminal_since_claim and not handoff_since_claim:
                _error(errors, index, "run_end_without_terminal",
                       "run_end after claim without done/blocked/handoff")
            claimed = False
            terminal_since_claim = False
            handoff_since_claim = False
            live_run, live_fence = None, None

        # Heartbeat must carry real progress and lease <= 300s; an
        # empty heartbeat must never extend a lease.
        if phase == "checkpoint" and not _has_progress_evidence(record):
            _error(errors, index, "empty_checkpoint",
                   "checkpoint evidence has no progress/handoff")
        if phase == "heartbeat_progress":
            if not _has_progress_evidence(record):
                _error(errors, index, "empty_heartbeat",
                       "heartbeat_progress evidence has no progress/"
                       "files/tests/next_step")
            if ts is not None and deadline is not None:
                lease = (deadline - ts).total_seconds()
                if lease > MAX_HEARTBEAT_LEASE_SECONDS:
                    _error(errors, index, "heartbeat_lease_too_long",
                           f"heartbeat lease {lease:.0f}s exceeds "
                           f"{MAX_HEARTBEAT_LEASE_SECONDS}s")

        prev = record

    return {"valid": not errors, "errors": errors, "records": len(trace)}


def classify_trace(trace, now=None) -> dict:
    """Classify a trace into one lifecycle outcome.  Pure.

    ``now`` may be an aware datetime or ISO-8601 string; when omitted,
    the last record's timestamp is used (so silence is only inferred
    from explicit ``unknown_silence``/``interrupted``/``run_end``
    records, never invented).  A malformed trace classifies as
    ``interrupted_unknown`` with the validation errors attached --
    never as healthy, completed, or blocked.
    """
    validation = validate_trace(trace)
    result = {
        "classification": "interrupted_unknown",
        "valid": validation["valid"],
        "errors": validation["errors"],
        "reasons": [],
        "last_phase": None,
        "lease_expired": False,
        "records": validation["records"],
    }
    if not isinstance(trace, list) or not trace:
        result["reasons"].append("empty_or_malformed_trace")
        return result
    records = [r for r in trace if isinstance(r, dict)]
    if not records:
        result["reasons"].append("no_dict_records")
        return result
    last = records[-1]
    result["last_phase"] = last.get("phase")

    now_dt, now_malformed = _resolve_now(now)
    if now_malformed:
        result["valid"] = False
        result["errors"] = result["errors"] + [{
            "index": None, "code": "malformed_now",
            "message": "now must be ISO-8601 with timezone or an "
                       "aware datetime"}]
        result["reasons"].append("malformed_now")
        return result

    # Structural faults that make any healthy/terminal reading unsafe.
    fatal = {"empty_or_malformed_trace", "malformed_record",
             "missing_field", "unknown_phase", "malformed_timestamp",
             "identity_mismatch", "stale_fence",
             "duplicate_run_same_fence", "duplicate_live_run"}
    fatal_codes = [e["code"] for e in validation["errors"]
                   if e["code"] in fatal]
    phases = [r.get("phase") for r in records]
    claimed_ever = "claim" in phases
    # Only evidence-bearing progress counts: an empty heartbeat is a
    # validator fault, not progress, so claim+empty-heartbeat silence
    # stays claim_only_silence.
    progress_ever = any(
        r.get("phase") in PROGRESS_PHASES and _has_progress_evidence(r)
        for r in records)

    # run_end after claim without terminal/handoff is its own class,
    # even though the validator also flags it.
    if any(e["code"] == "run_end_without_terminal"
           for e in validation["errors"]):
        result["classification"] = "run_ended_without_terminal"
        result["reasons"].append("run_end_after_claim_without_terminal")
        return result
    if fatal_codes:
        result["reasons"].append("malformed_trace:" + ",".join(fatal_codes))
        return result

    # Terminal readings require a clean-enough trace: a done/blocked
    # reached through an invalid transition is not a false PASS.
    last_terminal_index = max(
        (i for i, p in enumerate(phases) if p in TERMINAL_PHASES),
        default=None)
    if last_terminal_index is not None and validation["valid"]:
        resumed = any(p in ("wake", "claim", "heartbeat_progress",
                            "checkpoint")
                      for p in phases[last_terminal_index + 1:])
        if not resumed:
            terminal = phases[last_terminal_index]
            result["classification"] = ("completed" if terminal == "done"
                                        else "blocked")
            result["reasons"].append(f"terminal_{terminal}")
            return result

    if last.get("phase") == "interrupted":
        result["reasons"].append("interrupted_record")
        return result
    if last.get("phase") == "run_end":
        # run_end without a prior claim (claimed case handled above),
        # or after a resume that never re-claimed.
        result["reasons"].append("run_end_without_claim")
        return result

    # Silence: explicit unknown_silence, or lease expiry at `now`.
    last_ts = _parse_timestamp(last.get("timestamp"))
    deadline = _parse_timestamp(last.get("next_deadline"))
    if now_dt is None:
        now_dt = last_ts
    lease_expired = bool(now_dt is not None and deadline is not None
                         and now_dt > deadline)
    result["lease_expired"] = lease_expired
    silent = lease_expired or last.get("phase") == "unknown_silence"
    if silent:
        if progress_ever:
            result["classification"] = "heartbeat_then_silence"
            result["reasons"].append(
                "progress_then_lease_expired" if lease_expired
                else "progress_then_unknown_silence")
        elif claimed_ever:
            result["classification"] = "claim_only_silence"
            result["reasons"].append(
                "claim_then_lease_expired" if lease_expired
                else "claim_then_unknown_silence")
        else:
            result["reasons"].append("silence_without_claim")
        return result

    if not validation["valid"]:
        result["reasons"].append("invalid_trace_not_healthy")
        return result
    if claimed_ever or last.get("phase") in ("assigned", "wake"):
        result["classification"] = "healthy_working"
        result["reasons"].append("inside_lease")
        return result
    result["reasons"].append("no_claim_no_terminal")
    return result


def _sample_trace():
    base = datetime(2026, 12, 24, 19, 0, tzinfo=timezone.utc)
    def rec(phase, offset, deadline_offset, evidence=None):
        return {
            "event_id": "sample-event", "work_key": "sample:work:v1",
            "role": "content", "run_id": "run-1", "fence": 1,
            "phase": phase,
            "timestamp": (base + timedelta(seconds=offset)).isoformat(),
            "wake_source": "hook-60s", "evidence": evidence or {},
            "next_deadline": (base + timedelta(
                seconds=deadline_offset)).isoformat(),
        }
    return [rec("assigned", 0, 300), rec("wake", 5, 300),
            rec("claim", 10, 900),
            rec("heartbeat_progress", 100, 400, {"progress": "coding"}),
            rec("done", 200, 200, {"pr": 1})]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input", help="JSON file: trace list, or "
                        "{trace: [...], now: ISO-8601}; default stdin")
    parser.add_argument("--benchmark", action="store_true",
                        help="classify the sample trace repeatedly")
    parser.add_argument("--checksum", action="store_true",
                        help="sha256 of this module file")
    parser.add_argument("--dry-run", action="store_true",
                        help="classify the built-in sample trace")
    args = parser.parse_args(argv)

    if args.checksum:
        print(hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
        return 0
    if args.benchmark:
        trace = _sample_trace()
        rounds = 1000
        start = time.perf_counter()
        for _ in range(rounds):
            classify_trace(trace)
        elapsed_ms = (time.perf_counter() - start) * 1000
        print(json.dumps({
            "rounds": rounds, "records": len(trace),
            "average_overhead_ms": round(elapsed_ms / rounds, 4),
            "network_requests": 0}))
        return 0
    if args.dry_run:
        print(json.dumps(classify_trace(_sample_trace()),
                         ensure_ascii=False, indent=2))
        return 0
    raw = (Path(args.input).read_text(encoding="utf-8") if args.input
           else sys.stdin.read())
    try:
        payload = json.loads(raw)
    except (ValueError, OSError) as exc:
        print(json.dumps({"classification": "interrupted_unknown",
                          "valid": False,
                          "errors": [{"code": "malformed_json",
                                      "message": str(exc)}]}))
        return 2
    if isinstance(payload, dict):
        trace, now = payload.get("trace"), payload.get("now")
    else:
        trace, now = payload, None
    result = classify_trace(trace, now=now)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
