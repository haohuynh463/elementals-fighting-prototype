#!/usr/bin/env python3
"""Machine-generated Sentinel trace schema + acceptance fixtures gate.

Slice owned by Character/Content (Issue #259,
content-sentinel-trace-schema-fixtures-20261227-0215): the conditional
START/EXIT record schema, chain validation, the strict fallback-reduction
gate and pickup-latency statistics. The canonical Sentinel helper and the
watchdog that emits/consumes these records stay with Dev-Platform; this
module is the fail-closed contract their output must satisfy.

Rules that matter (Lead packet, amended):
- START never carries ended_at/poll_count/exit_reason/event_id/
  wake_source/error_code; EXIT always carries the ending fields.
- gap_seconds belongs to the *next* START, never to EXIT.
- previous_run_id=null requires chain_start_reason.
- No secret/credential fields; last_seen_token is only a distinguishing
  token (digits) or a sha256: hash.
- Fallback reduction gate is strict: 100% START/EXIT accounted, zero
  unexplained missing records, p95 gap <= 60s, no unexplained gap > 180s.
  A 95%-valid trace rate is explicitly too loose.
"""

from __future__ import annotations

import json
import math
import re
import sys
from datetime import datetime, timezone

SCHEMA_VERSION = "sentinel-trace/1"
ROLES = {"content", "gameplay", "presentation", "platform", "qa", "lead"}
RECORD_TYPES = {"START", "EXIT"}
EXIT_REASONS = {"event", "timeout", "error", "duplicate"}
WAKE_SOURCES = {"sentinel", "hook", "cron", "manual", "duplicate_no_claim"}
CHAIN_START_REASONS = {"first_run", "reinstall", "chain_reset", "recovery"}

START_REQUIRED = {
    "schema_version", "record_type", "chain_id", "run_id",
    "previous_run_id", "role", "sentinel_version", "sentinel_hash",
    "started_at", "poll_interval_seconds", "max_runtime_seconds",
    "gap_seconds",
}
START_OPTIONAL = {"chain_start_reason", "gap_explanation",
                  "last_seen_token", "last_seen_seq"}
EXIT_REQUIRED = {
    "schema_version", "record_type", "chain_id", "run_id",
    "previous_run_id", "role", "sentinel_version", "sentinel_hash",
    "started_at", "ended_at", "poll_interval_seconds",
    "max_runtime_seconds", "poll_count", "last_seen_token",
    "last_seen_seq", "exit_reason", "event_id", "wake_source",
    "error_code",
}
EXIT_OPTIONAL = set()
FORBIDDEN_ANY = {"secret", "credential", "token_value", "api_key",
                 "password", "cookie", "authorization"}

GAP_ALARM_SECONDS = 180
GAP_P95_LIMIT_SECONDS = 60

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,127}$")
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_TOKEN_RE = re.compile(r"^([0-9]{1,10}|sha256:[0-9a-f]{64})$")
_EVENT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,127}$")


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value):
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return abs(value) <= sys.float_info.max
    return isinstance(value, float) and math.isfinite(value)


def _parse_ts(value):
    """Strict UTC ISO-8601 with Z suffix; returns aware datetime or None."""
    if not isinstance(value, str) or not value.endswith("Z"):
        return None
    try:
        dt = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError:
        try:
            dt = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            return None
    return dt.replace(tzinfo=timezone.utc)


def validate_record(record):
    """Return a list of error codes; empty means the record is valid."""
    errors = []
    if not isinstance(record, dict):
        return ["record_not_object"]
    keys = set(record)
    if keys & FORBIDDEN_ANY:
        errors.append("forbidden_secret_field")
    rtype = record.get("record_type")
    if rtype not in RECORD_TYPES:
        return errors + ["bad_record_type"]
    required = START_REQUIRED if rtype == "START" else EXIT_REQUIRED
    optional = START_OPTIONAL if rtype == "START" else EXIT_OPTIONAL
    if required - keys:
        errors.append("missing_field:" + ",".join(sorted(required - keys)))
    if keys - required - optional:
        errors.append("extra_field:" + ",".join(sorted(keys - required - optional)))
    if errors:
        return errors

    if record["schema_version"] != SCHEMA_VERSION:
        errors.append("bad_schema_version")
    for field in ("chain_id", "run_id"):
        if not isinstance(record[field], str) or not _ID_RE.match(record[field]):
            errors.append(f"bad_{field}")
    prev = record["previous_run_id"]
    if prev is not None and (not isinstance(prev, str) or not _ID_RE.match(prev)):
        errors.append("bad_previous_run_id")
    if record["role"] not in ROLES:
        errors.append("bad_role")
    if not isinstance(record["sentinel_version"], str) or \
            not _VERSION_RE.match(record["sentinel_version"]):
        errors.append("bad_sentinel_version")
    if not isinstance(record["sentinel_hash"], str) or \
            not _HASH_RE.match(record["sentinel_hash"]):
        errors.append("bad_sentinel_hash")
    started = _parse_ts(record["started_at"])
    if started is None:
        errors.append("bad_started_at")
    interval = record["poll_interval_seconds"]
    if not _is_int(interval) or not 15 <= interval <= 30:
        errors.append("bad_poll_interval_seconds")
    max_runtime = record["max_runtime_seconds"]
    if not _is_int(max_runtime) or not 60 <= max_runtime <= 3600:
        errors.append("bad_max_runtime_seconds")

    if rtype == "START":
        gap = record["gap_seconds"]
        if prev is None:
            if record.get("chain_start_reason") not in CHAIN_START_REASONS:
                errors.append("missing_chain_start_reason")
            if gap is not None:
                errors.append("gap_seconds_must_be_null_on_chain_start")
        else:
            if "chain_start_reason" in record:
                errors.append("chain_start_reason_only_on_chain_start")
            if not _is_number(gap) or gap < 0:
                errors.append("bad_gap_seconds")
            elif gap > GAP_ALARM_SECONDS and not (
                    isinstance(record.get("gap_explanation"), str)
                    and record["gap_explanation"].strip()):
                errors.append("gap_unexplained_over_threshold")
        for field in ("last_seen_token",):
            if field in record and record[field] is not None and (
                    not isinstance(record[field], str)
                    or not _TOKEN_RE.match(record[field])):
                errors.append("bad_last_seen_token")
        if "last_seen_seq" in record and record["last_seen_seq"] is not None and (
                not _is_int(record["last_seen_seq"]) or record["last_seen_seq"] < 0):
            errors.append("bad_last_seen_seq")
        return errors

    # EXIT
    ended = _parse_ts(record["ended_at"])
    if ended is None:
        errors.append("bad_ended_at")
    if started is not None and ended is not None:
        duration = (ended - started).total_seconds()
        if duration < 0:
            errors.append("timestamp_not_monotonic")
        elif _is_int(interval) and _is_int(max_runtime):
            polls = record["poll_count"]
            if _is_int(polls):
                feasible_max = int(duration // interval) + 2
                if polls < 1 or polls > feasible_max:
                    errors.append("poll_count_infeasible")
            if duration > max_runtime + interval + 30:
                errors.append("duration_exceeds_max_runtime")
            if record["exit_reason"] == "timeout" and \
                    duration < max_runtime - interval:
                errors.append("timeout_before_max_runtime")
    if not _is_int(record["poll_count"]):
        errors.append("bad_poll_count")
    token = record["last_seen_token"]
    if token is not None and (not isinstance(token, str)
                              or not _TOKEN_RE.match(token)):
        errors.append("bad_last_seen_token")
    seq = record["last_seen_seq"]
    if seq is not None and (not _is_int(seq) or seq < 0):
        errors.append("bad_last_seen_seq")
    reason = record["exit_reason"]
    if reason not in EXIT_REASONS:
        errors.append("bad_exit_reason")
    event_id = record["event_id"]
    wake = record["wake_source"]
    error_code = record["error_code"]
    if reason == "event":
        if not isinstance(event_id, str) or not _EVENT_RE.match(event_id):
            errors.append("event_exit_requires_event_id")
        if wake != "sentinel":
            errors.append("event_exit_wake_source_must_be_sentinel")
        if token is None or seq is None:
            errors.append("event_exit_requires_last_seen")
    else:
        if event_id is not None:
            errors.append("non_event_exit_event_id_must_be_null")
        if wake is not None:
            errors.append("non_event_exit_wake_source_must_be_null")
    if reason in ("error", "duplicate"):
        if not isinstance(error_code, str) or not _ID_RE.match(error_code):
            errors.append("error_exit_requires_error_code")
    elif error_code is not None:
        errors.append("error_code_only_on_error_exit")
    return errors


def validate_chain(records, *, now=None, expected_hash=None,
                   grace_seconds=GAP_ALARM_SECONDS):
    """Validate an ordered START/EXIT chain for one role.

    Returns error codes. ``now`` (UTC ISO string) enables the
    exit-without-re-arm check against the final EXIT.
    """
    errors = []
    if not isinstance(records, list) or not records:
        return ["chain_empty"]
    for record in records:
        errors.extend(validate_record(record))
    if errors:
        return errors
    chain_ids = {r["chain_id"] for r in records}
    roles = {r["role"] for r in records}
    if len(chain_ids) != 1:
        errors.append("chain_id_mismatch")
    if len(roles) != 1:
        errors.append("role_mismatch")
    hashes = {r["sentinel_hash"] for r in records}
    if len(hashes) != 1:
        errors.append("sentinel_hash_mismatch_in_chain")
    if expected_hash is not None and hashes != {expected_hash}:
        errors.append("sentinel_hash_mismatch_expected")

    starts = {}
    exits = {}
    for record in records:
        bucket = starts if record["record_type"] == "START" else exits
        if record["run_id"] in bucket:
            errors.append("duplicate_run_id_record")
        bucket[record["run_id"]] = record

    ordered_starts = sorted(starts.values(),
                            key=lambda r: _parse_ts(r["started_at"]))
    prev_exit = None
    for index, start in enumerate(ordered_starts):
        if index == 0:
            if start["previous_run_id"] is not None:
                errors.append("first_start_previous_must_be_null")
        else:
            prev_start = ordered_starts[index - 1]
            if start["previous_run_id"] != prev_start["run_id"]:
                errors.append("previous_run_id_mismatch")
            prev_exit = exits.get(prev_start["run_id"])
            if prev_exit is None:
                errors.append("missing_exit_for_previous_run")
            else:
                actual_gap = (_parse_ts(start["started_at"])
                              - _parse_ts(prev_exit["ended_at"])).total_seconds()
                if actual_gap < 0:
                    errors.append("timestamp_not_monotonic")
                elif abs(actual_gap - float(start["gap_seconds"])) > 1.0:
                    errors.append("gap_seconds_mismatch")
        exit_rec = exits.get(start["run_id"])
        if exit_rec is not None:
            if exit_rec["previous_run_id"] != start["previous_run_id"]:
                errors.append("exit_previous_run_id_mismatch")
            if exit_rec["started_at"] != start["started_at"]:
                errors.append("exit_started_at_mismatch")
    for run_id in exits:
        if run_id not in starts:
            errors.append("exit_without_start")
    if now is not None and ordered_starts:
        last = ordered_starts[-1]
        last_exit = exits.get(last["run_id"])
        now_dt = _parse_ts(now)
        if now_dt is None:
            errors.append("bad_now")
        elif last_exit is not None:
            idle = (now_dt - _parse_ts(last_exit["ended_at"])).total_seconds()
            if idle > grace_seconds:
                errors.append("exit_without_rearm")
        else:
            running = (now_dt - _parse_ts(last["started_at"])).total_seconds()
            if running > last["max_runtime_seconds"] + grace_seconds:
                errors.append("start_without_exit_overdue")
    return errors


def _percentile(values, pct):
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return ordered[rank - 1]


def fallback_reduction_gate(records, *, now=None):
    """Strict gate before cron/hook fallback may be reduced for a role."""
    errors = validate_chain(records, now=now)
    starts = [r for r in records if isinstance(r, dict)
              and r.get("record_type") == "START"]
    exits = [r for r in records if isinstance(r, dict)
             and r.get("record_type") == "EXIT"]
    accounted = 0
    exit_ids = {r.get("run_id") for r in exits}
    for start in starts:
        if start.get("run_id") in exit_ids:
            accounted += 1
    gaps = [float(r["gap_seconds"]) for r in starts
            if _is_number(r.get("gap_seconds"))]
    unexplained = [g for g in gaps if g > GAP_ALARM_SECONDS]
    # A gap > threshold with a recorded explanation was already accepted
    # by validate_record; count only truly unexplained ones here.
    unexplained = [float(r["gap_seconds"]) for r in starts
                   if _is_number(r.get("gap_seconds"))
                   and r["gap_seconds"] > GAP_ALARM_SECONDS
                   and not (isinstance(r.get("gap_explanation"), str)
                            and r["gap_explanation"].strip())]
    result = {
        "runs": len(starts),
        "accounted_runs": accounted,
        "accounted_percent": (100.0 * accounted / len(starts)) if starts else 0.0,
        "missing_exit": len(starts) - accounted,
        "gap_p95_seconds": _percentile(gaps, 95),
        "unexplained_gap_over_180": len(unexplained),
        "errors": errors,
    }
    result["pass"] = (
        not errors
        and result["accounted_percent"] == 100.0
        and result["missing_exit"] == 0
        and (result["gap_p95_seconds"] is None
             or result["gap_p95_seconds"] <= GAP_P95_LIMIT_SECONDS)
        and result["unexplained_gap_over_180"] == 0
    )
    return result


def pickup_latency(samples):
    """Pickup stats per wake_source; wrong-source samples are faults.

    Each sample: event_id, wake_source, assign_created_at,
    sentinel_exit_at (required iff wake_source == sentinel), ack_at,
    claim_at. duplicate_no_claim samples are counted, never averaged.
    """
    faults = []
    by_source = {}
    duplicates = 0
    for sample in samples:
        if not isinstance(sample, dict):
            faults.append("sample_not_object")
            continue
        wake = sample.get("wake_source")
        if wake == "duplicate_no_claim":
            duplicates += 1
            continue
        if wake not in WAKE_SOURCES:
            faults.append("bad_wake_source")
            continue
        assign = _parse_ts(sample.get("assign_created_at"))
        ack = _parse_ts(sample.get("ack_at"))
        claim = _parse_ts(sample.get("claim_at"))
        sentinel_exit = _parse_ts(sample.get("sentinel_exit_at"))
        if assign is None or ack is None or claim is None:
            faults.append("bad_sample_timestamp")
            continue
        if wake == "sentinel" and sentinel_exit is None:
            faults.append("sentinel_sample_missing_exit_at")
            continue
        if wake != "sentinel" and sample.get("sentinel_exit_at") is not None:
            faults.append("wrong_wake_source")
            continue
        if not (assign <= ack <= claim):
            faults.append("sample_not_monotonic")
            continue
        if sentinel_exit is not None and not (assign <= sentinel_exit <= claim):
            faults.append("sentinel_exit_out_of_window")
            continue
        by_source.setdefault(wake, []).append(
            (claim - assign).total_seconds())
    stats = {}
    for wake, values in by_source.items():
        stats[wake] = {
            "n": len(values),
            "median_seconds": _percentile(values, 50),
            "p95_seconds": _percentile(values, 95),
        }
    return {"stats": stats, "faults": faults,
            "duplicate_no_claim": duplicates}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        print(json.dumps({"ok": False, "errors": ["usage: sentinel_trace_schema.py <records.json>"]}))
        return 2
    try:
        with open(argv[0], "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        print(json.dumps({"ok": False, "errors": ["invalid_json"]}))
        return 2
    records = payload.get("records") if isinstance(payload, dict) else payload
    now = payload.get("now") if isinstance(payload, dict) else None
    if not isinstance(records, list):
        print(json.dumps({"ok": False, "errors": ["records_not_list"]}))
        return 2
    gate = fallback_reduction_gate(records, now=now)
    print(json.dumps({"ok": not gate["errors"], "gate": gate},
                     ensure_ascii=True, sort_keys=True))
    return 0 if not gate["errors"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
