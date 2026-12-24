#!/usr/bin/env python3
"""Lead-local assignment watchdog (Issue #141 P1 ack_rearmed/trace-ingest).

The 60-second Lead hook calls this module after observing the agent-status and
agent-events Atom feeds.  Expectations are explicit machine state written by
Lead when an assignment/decision is issued.  A worker bell change is a trace;
GitHub STATUS/Issue/PR remains the source of truth and the woken Lead verifies
there before acting.

Alert rule: an expectation is overdue when now > last_trace_epoch +
threshold_s.  The first overdue poll only records a candidate; the next
consecutive overdue poll emits one alert for that exact deadline.  This gives
1-2 minute detection for ACK/heartbeat expectations without waking on a single
possibly stale observation.  Alerts are deduplicated by
event_id+kind+deadline, not forever by event_id.

P1 contract (ack_rearmed idempotent + trace-ingest before alert):

* ``apply_amendment`` -- an amendment/reconcile for an event that already has
  progress (CLAIM/checkpoint/heartbeat-with-progress/DONE, or any state past
  ``assigned``) never resets ``assigned_at_epoch``/``last_trace_epoch`` and
  never re-arms the ACK deadline (``ack_rearmed: false``,
  ``ack_rearm_suppressed_already_progress``).  Replaying the same
  ``amendment_id`` is a duplicate no-op.  Only an ``assigned`` expectation
  with no progress may be re-armed; a stale-STATUS signal never creates an
  expectation.
* ``ingest_traces`` / ``evaluate_with_expectations(..., traces=...)`` -- the caller passes the
  newest traces it already fetched (comment/bell pointer or last comment
  page; this module makes no GitHub request).  Traces are ingested *before*
  the overdue decision, sorted by trace timestamp: a CLAIM/heartbeat/DONE
  trace whose timestamp is within the deadline suppresses the false
  pickup-late alert even when it is only observed after the deadline.  A
  progress trace timestamped after the deadline is recorded but does not
  swallow the missed-deadline alert: it still alerts deterministically on
  the second consecutive overdue poll.  Missing traces keep the original
  two-poll alert.
* Ingesting the same trace id (comment/bell id) twice is idempotent: the
  second ingest is ``trace_duplicate`` and never extends the deadline
  again.  An empty heartbeat (no body/content/progress text) is recorded
  but never extends (``empty_heartbeat_no_extend``).
* CG-2 heartbeat schema + continuation gate (P1 2026-12-24): a heartbeat
  extends an expectation only when it carries the machine-checkable schema
  (event_id, progress, target_files/current_step, next_step,
  next_checkpoint_at/ETA, blocker; evidence/head/test optional) as
  structured trace fields or ``- field: value`` body lines, and its
  progress fingerprint differs from the last accepted heartbeat.  A
  one-line/empty/missing-field heartbeat is rejected
  (``heartbeat_schema_rejected_no_extend`` /
  ``empty_heartbeat_no_extend``), an unchanged-progress heartbeat is
  rejected (``heartbeat_progress_unchanged_no_extend``); neither extends
  the lease, both record a deterministic incident + ping recommendation
  in state.  ``validate_end_of_run`` is the continuation gate: a run that
  ends after only ACK/CLAIM/empty-or-rejected heartbeat, with no valid
  heartbeat/checkpoint/PR/DONE/BLOCKED/HANDOFF trace, does not close the
  expectation (``end_of_run_no_progress``).
* Wrong role/event, unknown kind, malformed or implausibly-future
  timestamps are classified explicitly (``trace_wrong_role``,
  ``trace_wrong_event``, ``trace_unknown_kind``,
  ``trace_malformed_timestamp``, ``trace_future_timestamp``), never crash
  the watchdog loop, never extend a deadline, and never swallow a real
  overdue alert.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
EXPECTATIONS = BASE / "expectations.json"
STATE = BASE / "state.json"
TZ = dt.timezone(dt.timedelta(hours=7))
ACTIVE_STATES = {"assigned", "claimed", "working", "blocked", "needs-help"}
TERMINAL_STATES = {"done", "completed", "closed"}
# Progress rank: a trace/amendment may only move an expectation forward.
PROGRESS_RANK = {"assigned": 0, "ack": 1, "claim": 1, "blocked": 1,
                 "checkpoint": 2, "heartbeat": 2, "working": 2, "done": 3}
TRACE_KINDS = {"ack", "claim", "checkpoint", "heartbeat", "blocked", "done"}
TRACE_STATE = {"ack": "claimed", "claim": "claimed", "blocked": "blocked",
               "checkpoint": "working", "heartbeat": "working",
               "done": "done"}
MAX_FUTURE_SKEW_S = 120
MAX_INGESTED_TRACES = 500
# CG-2: fields a heartbeat must carry to extend an expectation.
HEARTBEAT_REQUIRED_FIELDS = ("event_id", "progress", "next_step",
                             "next_checkpoint_at", "blocker")
HEARTBEAT_FIELD_ALIASES = {"eta": "next_checkpoint_at",
                           "checkpoint_at": "next_checkpoint_at",
                           "next": "next_step"}
# Traces that prove a run continued past ACK/CLAIM (end-of-run gate).
CONTINUATION_TRACE_KINDS = {"checkpoint", "pr", "done", "blocked",
                            "needs-help", "handoff"}
MAX_INCIDENTS = 200


def now_epoch() -> int:
    return int(dt.datetime.now(TZ).timestamp())


def iso(epoch: int) -> str:
    return dt.datetime.fromtimestamp(epoch, TZ).isoformat(timespec="seconds")


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def parse_bells(raw: str) -> dict[str, str]:
    bells = {}
    for part in (raw or "").split(";"):
        if ":" in part:
            role, bell_id = part.split(":", 1)
            if role and bell_id:
                bells[role] = bell_id
    return bells


def _parse_epoch(value):
    """Epoch seconds from int/float/numeric-string/ISO-8601, else None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(float(text))
        except ValueError:
            pass
        try:
            parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=TZ)
        return int(parsed.timestamp())
    return None


def _expectation_deadline(exp):
    last_trace = _parse_epoch(exp.get("last_trace_epoch",
                                      exp.get("assigned_at_epoch")))
    threshold = _parse_epoch(exp.get("threshold_s", 120))
    if last_trace is None or threshold is None:
        return None, None
    return last_trace, last_trace + threshold


def _has_progress(exp) -> bool:
    """True only on evidence the worker actually progressed.

    Bare ``state: "working"`` is NOT progress: lead_automation.assign
    stamps every fresh expectation ``working`` with
    ``last_trace_epoch == assigned_at_epoch`` and no progress_rank, so
    treating it as CLAIM would satisfy every ACK expectation at birth
    and silence the pickup-late alert (PR #183 CI regression).  Real
    progress carries progress_rank >= 1 (trace ingest), a trace newer
    than the assignment, a claimed/blocked/needs-help state, or a
    terminal state.
    """
    state = str(exp.get("state", "assigned")).lower()
    if state in TERMINAL_STATES or state in {"claimed", "blocked",
                                              "needs-help"}:
        return True
    try:
        if int(exp.get("progress_rank") or 0) >= 1:
            return True
    except (TypeError, ValueError):
        pass
    assigned = _parse_epoch(exp.get("assigned_at_epoch"))
    last_trace = _parse_epoch(exp.get("last_trace_epoch"))
    return (assigned is not None and last_trace is not None
            and last_trace > assigned)


def apply_amendment(expectations, amendment, now):
    """Apply one assign/amendment/reconcile signal idempotently.

    Returns (new_expectations, observation).  Pure: inputs are not mutated.
    ``observation["ack_rearmed"]`` is True only when an ACK deadline was
    (re-)armed for an expectation with no progress yet.
    """
    expectations = json.loads(json.dumps(expectations or []))
    if not isinstance(amendment, dict):
        return expectations, {"result": "ack_rearm_malformed",
                              "ack_rearmed": False,
                              "reason": "amendment is not an object"}
    event_id = amendment.get("event_id")
    role = amendment.get("role")
    if not isinstance(event_id, str) or not event_id \
            or not isinstance(role, str) or not role:
        return expectations, {"result": "ack_rearm_malformed",
                              "ack_rearmed": False,
                              "reason": "event_id/role must be non-empty strings"}
    raw_ts = amendment.get("amended_at_epoch",
                           amendment.get("assigned_at_epoch",
                                         amendment.get("timestamp")))
    ts = now if raw_ts is None else _parse_epoch(raw_ts)
    if ts is None:
        return expectations, {"event_id": event_id, "role": role,
                              "result": "ack_rearm_malformed",
                              "ack_rearmed": False,
                              "reason": "amendment timestamp malformed"}
    amendment_id = amendment.get("amendment_id") or ""
    existing = next((e for e in expectations
                     if isinstance(e, dict) and e.get("event_id") == event_id),
                    None)
    if existing is None:
        if amendment.get("source") == "stale-status":
            return expectations, {"event_id": event_id, "role": role,
                                  "result": "ack_rearm_stale_ignored",
                                  "ack_rearmed": False,
                                  "reason": "stale STATUS never creates "
                                            "an expectation"}
        threshold = _parse_epoch(amendment.get("threshold_s", 120))
        exp = {
            "event_id": event_id, "role": role,
            "issue": amendment.get("issue"),
            "kind": str(amendment.get("kind", "ack")),
            "state": "assigned",
            "assigned_at_epoch": ts, "last_trace_epoch": ts,
            "last_trace_at": iso(ts),
            "threshold_s": 120 if threshold is None else threshold,
            "lease_until_epoch": _parse_epoch(
                amendment.get("lease_until_epoch")) or ts + (
                    120 if threshold is None else threshold),
            "grace_s": _parse_epoch(amendment.get("grace_s", 60)) or 60,
            "fence": _parse_epoch(amendment.get("fence", 1)) or 1,
            "baseline_bell_id": amendment.get("baseline_bell_id") or "",
            "next": amendment.get("next") or "",
            "work_key": amendment.get("work_key") or "",
            "progress_rank": 0,
            "last_amendment_id": amendment_id,
            "updated_at": iso(now),
        }
        expectations.append(exp)
        return expectations, {"event_id": event_id, "role": role,
                              "result": "ack_armed_new", "ack_rearmed": True,
                              "deadline_at": iso(ts + exp["threshold_s"])}
    if existing.get("role") != role:
        return expectations, {"event_id": event_id, "role": role,
                              "result": "ack_rearm_wrong_role",
                              "ack_rearmed": False,
                              "reason": "amendment role does not match "
                                        "expectation role; unchanged"}
    if amendment_id and amendment_id == existing.get("last_amendment_id"):
        return expectations, {"event_id": event_id, "role": role,
                              "result": "ack_rearm_duplicate",
                              "ack_rearmed": False,
                              "reason": "amendment_id already applied"}
    if _has_progress(existing):
        # CLAIM/checkpoint/DONE already happened: an amendment/reconcile
        # must not reset the ACK clock or manufacture a pickup-late alert.
        if amendment.get("next"):
            existing["next"] = amendment["next"]
        if amendment_id:
            existing["last_amendment_id"] = amendment_id
        existing["updated_at"] = iso(now)
        _, deadline = _expectation_deadline(existing)
        return expectations, {
            "event_id": event_id, "role": role,
            "result": "ack_rearm_suppressed_already_progress",
            "ack_rearmed": False, "state": existing.get("state"),
            "deadline_at": iso(deadline) if deadline is not None else None,
            "reason": "event already CLAIM/checkpoint/DONE; ACK not re-armed"}
    threshold = _parse_epoch(amendment.get("threshold_s",
                                           existing.get("threshold_s", 120)))
    existing.update({
        "kind": str(amendment.get("kind", existing.get("kind", "ack"))),
        "state": "assigned", "assigned_at_epoch": ts,
        "last_trace_epoch": ts, "last_trace_at": iso(ts),
        "threshold_s": 120 if threshold is None else threshold,
        "last_amendment_id": amendment_id, "updated_at": iso(now),
    })
    if amendment.get("next"):
        existing["next"] = amendment["next"]
    return expectations, {"event_id": event_id, "role": role,
                          "result": "ack_rearmed", "ack_rearmed": True,
                          "deadline_at": iso(ts + existing["threshold_s"])}


def _trace_id(trace):
    for field in ("id", "comment_id", "bell_id", "trace_id"):
        value = trace.get(field)
        if value is not None and str(value) != "":
            return str(value)
    return ""


def _is_empty_heartbeat(trace) -> bool:
    if str(trace.get("kind", "")).lower() != "heartbeat":
        return False
    # Structured heartbeat fields present => schema validation decides,
    # not the empty-heartbeat shortcut (missing progress must surface
    # as heartbeat_schema_rejected_no_extend with invalid_fields).
    if any(trace.get(f) not in (None, "", [], {})
           for f in ("progress", "current_step", "next_step",
                     "target_files", "next_checkpoint_at", "blocker")):
        return False
    for field in ("body", "content", "text", "progress", "checkpoint"):
        value = trace.get(field)
        if isinstance(value, str):
            if value.strip():
                return False
        elif value not in (None, False):
            return False
    return True


def _heartbeat_fields(trace) -> dict:
    """Structured heartbeat fields from trace keys and/or body lines.

    Accepts trace-level fields and ``- field: value`` / ``field: value``
    lines in body/content/text, so a helper-generated comment and a
    structured trace validate identically.  No network request.
    """
    fields = {}
    body = ""
    for key in ("body", "content", "text"):
        if isinstance(trace.get(key), str) and trace[key].strip():
            body = trace[key]
            break
    for line in body.splitlines():
        match = re.match(r"^\s*[-*]?\s*([a-z_]+)\s*:\s*(.+?)\s*$",
                         line)
        if match:
            name = HEARTBEAT_FIELD_ALIASES.get(match.group(1),
                                               match.group(1))
            fields.setdefault(name, match.group(2).strip())
    for key, value in trace.items():
        name = HEARTBEAT_FIELD_ALIASES.get(key, key)
        if value not in (None, "", [], {}):
            fields[name] = value
    return fields


def validate_heartbeat(trace, exp=None):
    """CG-2 schema check. Returns (ok, missing_or_invalid, fingerprint).

    Required: event_id (matching the expectation when given), non-empty
    progress, target_files (non-empty) or current_step, next_step,
    parseable next_checkpoint_at/ETA, and blocker present (``none`` is a
    valid explicit value).  evidence/head/test are optional.
    """
    fields = _heartbeat_fields(trace)
    invalid = []
    event_id = fields.get("event_id")
    if not isinstance(event_id, str) or not event_id.strip():
        invalid.append("event_id")
    elif exp is not None and event_id != exp.get("event_id"):
        invalid.append("event_id_mismatch")
    progress = fields.get("progress")
    if not isinstance(progress, str) or len(progress.strip()) < 3:
        invalid.append("progress")
    target_files = fields.get("target_files")
    current_step = fields.get("current_step")
    has_target = (isinstance(target_files, (list, tuple))
                  and any(str(t).strip() for t in target_files)) or \
        (isinstance(target_files, str)
         and target_files.strip() not in ("", "[]", "none"))
    if not has_target and not (isinstance(current_step, str)
                               and current_step.strip()):
        invalid.append("target_files/current_step")
    next_step = fields.get("next_step")
    if not isinstance(next_step, str) or not next_step.strip():
        invalid.append("next_step")
    if _parse_epoch(fields.get("next_checkpoint_at")) is None:
        invalid.append("next_checkpoint_at")
    blocker = fields.get("blocker")
    if blocker is None or (isinstance(blocker, str)
                           and not blocker.strip()):
        invalid.append("blocker")
    fingerprint_src = "|".join(str(fields.get(k, "")).strip()
                               for k in ("progress", "current_step",
                                         "next_step"))
    fingerprint = hashlib.sha256(
        fingerprint_src.encode("utf-8")).hexdigest()[:16]
    return (not invalid), invalid, fingerprint


def validate_end_of_run(exp, traces) -> dict:
    """Continuation/end-of-run gate (CG-2).

    A claimed run may only end with real progress: a schema-valid
    heartbeat, checkpoint, PR, DONE, BLOCKED, NEEDS_HELP or HANDOFF
    trace.  Ending after only ACK/CLAIM or an empty/rejected heartbeat
    leaves the expectation open and is an incident, never a close.
    """
    kinds = []
    for trace in traces or []:
        if not isinstance(trace, dict):
            continue
        if exp is not None and trace.get("event_id") not in (
                None, exp.get("event_id")):
            continue
        kind = str(trace.get("kind", "")).lower()
        if kind == "heartbeat":
            ok, _, _ = validate_heartbeat(trace, exp)
            kinds.append("heartbeat" if ok else "heartbeat_rejected")
        elif kind:
            kinds.append(kind)
    state = str((exp or {}).get("state", "")).lower()
    if state in TERMINAL_STATES or "done" in kinds:
        return {"result": "end_of_run_ok", "closes_expectation": True,
                "trace_kinds": kinds, "reason": "DONE/terminal trace"}
    if any(k in CONTINUATION_TRACE_KINDS or k == "heartbeat"
           for k in kinds):
        return {"result": "end_of_run_ok", "closes_expectation": False,
                "trace_kinds": kinds,
                "reason": "real progress trace; expectation stays open "
                          "until DONE/BLOCKED/HANDOFF"}
    return {"result": "end_of_run_no_progress",
            "closes_expectation": False, "trace_kinds": kinds,
            "incident": True,
            "recommended_action": "lead_ping_worker_heartbeat_or_blocked",
            "reason": "run ended after ACK/CLAIM/empty heartbeat with no "
                      "valid heartbeat/checkpoint/PR/DONE/BLOCKED/HANDOFF; "
                      "expectation not closed"}


def _record_incident(state, incident):
    incidents = state.setdefault("incidents", [])
    incidents.append(incident)
    state["incidents"] = incidents[-MAX_INCIDENTS:]


def ingest_traces(expectations, state, traces, now,
                  max_future_skew_s=MAX_FUTURE_SKEW_S):
    """Ingest newest traces before any overdue decision.

    Returns (new_expectations, observations, new_state).  Pure except the
    caller persists expectations/state.  No network/GitHub request: the
    caller supplies traces from the pointer/last comment page it already
    fetched.
    """
    expectations = json.loads(json.dumps(expectations or []))
    state = json.loads(json.dumps(state or {}))
    ingested = list(state.setdefault("ingested_traces", []))
    ingested_set = set(ingested)
    late_alerts = state.setdefault("late_trace_alerts", {})
    candidates = state.setdefault("candidates", {})
    state.setdefault("incidents", [])
    observations = []
    by_event = {e.get("event_id"): e for e in expectations
                if isinstance(e, dict)}

    def sort_key(trace):
        if isinstance(trace, dict):
            ts = _parse_epoch(trace.get("timestamp_epoch",
                                        trace.get("timestamp",
                                                  trace.get("created_at"))))
            return (ts is None, ts or 0)
        return (True, 0)

    for trace in sorted(traces or [], key=sort_key):
        if not isinstance(trace, dict):
            observations.append({"result": "trace_malformed",
                                 "reason": "trace is not an object"})
            continue
        event_id = trace.get("event_id")
        role = trace.get("role")
        kind = str(trace.get("kind", "")).lower()
        trace_id = _trace_id(trace)
        base = {"event_id": event_id, "role": role, "kind": kind,
                "trace_id": trace_id or None}
        exp = by_event.get(event_id)
        if exp is None:
            observations.append({**base, "result": "trace_wrong_event",
                                 "reason": "no expectation for event_id"})
            continue
        if role != exp.get("role"):
            observations.append({**base, "result": "trace_wrong_role",
                                 "reason": "trace role does not match "
                                           "expectation role"})
            continue
        if kind not in TRACE_KINDS:
            observations.append({**base, "result": "trace_unknown_kind",
                                 "reason": "unknown trace kind"})
            continue
        if not trace_id:
            observations.append({**base, "result": "trace_malformed",
                                 "reason": "trace has no id/comment_id/"
                                           "bell_id; cannot dedupe"})
            continue
        ts = _parse_epoch(trace.get("timestamp_epoch",
                                    trace.get("timestamp",
                                              trace.get("created_at"))))
        if ts is None:
            observations.append({**base,
                                 "result": "trace_malformed_timestamp",
                                 "reason": "timestamp unparseable; "
                                           "deadline unchanged"})
            continue
        if ts > now + max_future_skew_s:
            observations.append({**base, "result": "trace_future_timestamp",
                                 "trace_at": iso(ts),
                                 "reason": "timestamp beyond future skew; "
                                           "deadline unchanged"})
            continue
        dedupe_key = f"{event_id}:{trace_id}"
        if dedupe_key in ingested_set:
            observations.append({**base, "result": "trace_duplicate",
                                 "trace_at": iso(ts),
                                 "reason": "trace id already ingested; "
                                           "no second extension"})
            continue
        ingested.append(dedupe_key)
        ingested_set.add(dedupe_key)
        if _is_empty_heartbeat(trace):
            _record_incident(state, {
                "event_id": event_id, "role": role, "trace_id": trace_id,
                "incident": "empty_heartbeat_no_extend",
                "at": iso(now), "trace_at": iso(ts)})
            observations.append({**base,
                                 "result": "empty_heartbeat_no_extend",
                                 "trace_at": iso(ts), "incident": True,
                                 "recommended_action":
                                     "lead_ping_worker_heartbeat_or_blocked",
                                 "reason": "empty heartbeat never extends"})
            continue
        heartbeat_fingerprint = None
        if kind == "heartbeat":
            ok, invalid, heartbeat_fingerprint = validate_heartbeat(
                trace, exp)
            if not ok:
                _record_incident(state, {
                    "event_id": event_id, "role": role,
                    "trace_id": trace_id,
                    "incident": "heartbeat_schema_rejected_no_extend",
                    "invalid_fields": invalid,
                    "at": iso(now), "trace_at": iso(ts)})
                observations.append({
                    **base,
                    "result": "heartbeat_schema_rejected_no_extend",
                    "trace_at": iso(ts), "invalid_fields": invalid,
                    "incident": True,
                    "recommended_action":
                        "lead_ping_worker_heartbeat_or_blocked",
                    "reason": "heartbeat missing/invalid schema fields; "
                              "lease not extended"})
                continue
            if heartbeat_fingerprint == exp.get(
                    "last_heartbeat_fingerprint"):
                _record_incident(state, {
                    "event_id": event_id, "role": role,
                    "trace_id": trace_id,
                    "incident": "heartbeat_progress_unchanged_no_extend",
                    "at": iso(now), "trace_at": iso(ts)})
                observations.append({
                    **base,
                    "result": "heartbeat_progress_unchanged_no_extend",
                    "trace_at": iso(ts), "incident": True,
                    "recommended_action":
                        "lead_ping_worker_heartbeat_or_blocked",
                    "reason": "progress/current_step/next_step unchanged "
                              "since last accepted heartbeat; lease not "
                              "extended"})
                continue
        # Bare "working" (lead_automation.assign stamp, no progress
        # evidence yet) must not imply rank 2 here either: a rank-1
        # ack/claim/blocked trace within deadline is the first real
        # progress, not a regression (QA FAIL PR #183 8aba350, same
        # principle as _has_progress).  Only a state backed by real
        # progress contributes its rank.
        state_name = str(exp.get("state", "assigned")).lower()
        state_rank = (PROGRESS_RANK.get(state_name, 0)
                      if _has_progress(exp) else 0)
        try:
            stored_rank = int(exp.get("progress_rank") or 0)
        except (TypeError, ValueError):
            stored_rank = 0
        current_rank = max(stored_rank, state_rank)
        if str(exp.get("state", "")).lower() in TERMINAL_STATES \
                or PROGRESS_RANK[kind] < current_rank:
            observations.append({**base,
                                 "result": "trace_regression_no_extend",
                                 "trace_at": iso(ts),
                                 "reason": "trace does not move progress "
                                           "forward; state unchanged"})
            continue
        last_trace, deadline = _expectation_deadline(exp)
        if last_trace is None:
            observations.append({**base, "result": "trace_malformed",
                                 "reason": "expectation deadline malformed"})
            continue
        exp_kind = str(exp.get("kind", "heartbeat"))
        trace_key = f"{event_id}:{exp_kind}"
        late = ts > deadline
        exp["last_trace_epoch"] = max(last_trace, ts)
        exp["last_trace_at"] = iso(exp["last_trace_epoch"])
        exp["progress_rank"] = max(current_rank, PROGRESS_RANK[kind])
        exp["last_trace_id"] = trace_id
        exp["state"] = TRACE_STATE[kind]
        if kind == "heartbeat" and heartbeat_fingerprint:
            exp["last_heartbeat_fingerprint"] = heartbeat_fingerprint
            exp["last_heartbeat_at"] = iso(ts)
        exp["updated_at"] = iso(now)
        if late:
            # Real progress, but after the deadline: record it without
            # swallowing the missed-deadline alert (two-poll rule in
            # evaluate_with_expectations() still fires for this exact deadline).
            late_alerts.setdefault(trace_key, {
                "deadline": deadline, "trace_id": trace_id,
                "trace_epoch": ts})
            observations.append({**base,
                                 "result": "trace_late_after_deadline",
                                 "trace_at": iso(ts),
                                 "deadline_at": iso(deadline),
                                 "reason": "progress recorded; missed-"
                                           "deadline alert not swallowed"})
        else:
            candidates.pop(trace_key, None)
            observations.append({**base, "result": "trace_ingested",
                                 "trace_at": iso(ts),
                                 "deadline_at": iso(deadline),
                                 "reason": "trace within deadline ingested "
                                           "before alert decision"})
    state["ingested_traces"] = ingested[-MAX_INGESTED_TRACES:]
    return expectations, observations, state


def evaluate_with_expectations(expectations, state, bells, now,
                               dry_run=False, traces=None):
    """Return (alerts, observations, new_state, new_expectations).

    Traces (if supplied) are ingested before the overdue decision.
    Pure except caller persists state/expectations.
    """
    expectations, trace_observations, state = ingest_traces(
        expectations, state, traces or [], now)
    candidates = state.setdefault("candidates", {})
    alerted = set(state.setdefault("alerted", []))
    bell_traces = state.setdefault("traces", {})
    late_alerts = state.setdefault("late_trace_alerts", {})
    alerts = []
    observations = list(trace_observations)

    for exp in expectations:
        if not isinstance(exp, dict) or not exp.get("event_id") \
                or not exp.get("role"):
            observations.append({"result": "expectation_malformed",
                                 "reason": "expectation missing "
                                           "event_id/role; skipped"})
            continue
        event_id = str(exp["event_id"])
        role = str(exp["role"])
        kind = str(exp.get("kind", "heartbeat"))
        trace_key = f"{event_id}:{kind}"
        exp_state = str(exp.get("state", "working")).lower()
        if exp_state not in ACTIVE_STATES and trace_key not in late_alerts:
            continue
        if kind == "ack" and _has_progress(exp) \
                and trace_key not in late_alerts:
            # ACK expectation satisfied by CLAIM/checkpoint/DONE progress;
            # silence after that is a heartbeat expectation, not pickup-late.
            observations.append({"event_id": event_id, "role": role,
                                 "kind": kind, "state": exp.get("state"),
                                 "result": "ack_satisfied_no_alert"})
            continue
        last_trace, deadline = _expectation_deadline(exp)
        threshold = _parse_epoch(exp.get("threshold_s", 120))
        if last_trace is None or deadline is None or threshold is None:
            observations.append({"event_id": event_id, "role": role,
                                 "kind": kind,
                                 "result": "expectation_malformed",
                                 "reason": "last_trace/threshold malformed; "
                                           "no alert manufactured"})
            continue
        baseline_bell = str(exp.get("baseline_bell_id", ""))
        observed_bell = (bells or {}).get(role, "")

        # A new bell for the role after the expectation baseline is a trace.
        # The hook's normal worker_event_changed path wakes Lead for it; here
        # it only resets silence so watchdog does not also wake.  It never
        # clears a pending late-trace alert for an already-missed deadline.
        if exp_state in ACTIVE_STATES and observed_bell and baseline_bell \
                and observed_bell != baseline_bell \
                and trace_key not in late_alerts:
            if bell_traces.get(trace_key) != observed_bell:
                bell_traces[trace_key] = observed_bell
                exp["last_trace_epoch"] = max(last_trace, now)
                exp["last_trace_at"] = iso(exp["last_trace_epoch"])
                candidates.pop(trace_key, None)
                observations.append({
                    "event_id": event_id, "role": role, "kind": kind,
                    "result": "trace_bell_changed", "bell_id": observed_bell,
                })
                continue

        if exp_state in {"claimed", "working"} and _has_progress(exp) \
                and not exp.get("last_heartbeat_fingerprint"):
            # Continuation gate visibility: CLAIM alone never closes the
            # expectation; a schema-valid heartbeat/PR/DONE/BLOCKED is
            # still owed before the deadline.
            observations.append({
                "event_id": event_id, "role": role, "kind": kind,
                "state": exp.get("state"),
                "result": "continuation_gate_awaiting_progress",
                "closes_expectation": False,
                "reason": "CLAIM/ACK only; valid heartbeat/checkpoint/"
                          "PR/DONE/BLOCKED/HANDOFF still owed"})
        lease_until = _parse_epoch(exp.get("lease_until_epoch")) or deadline
        grace_s = _parse_epoch(exp.get("grace_s", 60)) or 60
        fence = _parse_epoch(exp.get("fence", 1)) or 1
        late = late_alerts.get(trace_key)
        overdue_deadline = None
        if late is not None:
            overdue_deadline = int(late["deadline"])
        elif now > deadline:
            overdue_deadline = deadline
        obs = {
            "event_id": event_id, "role": role, "issue": exp.get("issue"),
            "kind": kind, "state": exp.get("state", "working"),
            "last_trace_at": iso(last_trace), "deadline_at": iso(deadline),
            "age_s": now - last_trace, "threshold_s": threshold,
            "lease_until_at": iso(lease_until), "grace_s": grace_s,
            "fence": fence,
            "lease_expired": now > lease_until + grace_s,
            "takeover_eligible": now > lease_until + grace_s,
            "recommended_action": (
                "lead_verify_github_then_issue_new_fence_token_for_fallback_takeover"
                if now > lease_until + grace_s else "lead_verify_github_then_ping_or_wait"
            ),
        }
        if overdue_deadline is None:
            candidates.pop(trace_key, None)
            obs["result"] = "within_threshold"
            observations.append(obs)
            continue
        if late is not None:
            obs["late_trace"] = True
            obs["missed_deadline_at"] = iso(overdue_deadline)

        alert_key = f"{event_id}:{kind}:{overdue_deadline}"
        if alert_key in alerted:
            late_alerts.pop(trace_key, None)
            obs["result"] = "already_alerted"
            observations.append(obs)
            continue

        first_seen = candidates.get(trace_key)
        if first_seen is None \
                or int(first_seen.get("deadline", 0)) != overdue_deadline:
            candidates[trace_key] = {"deadline": overdue_deadline,
                                     "first_seen_epoch": now}
            obs["result"] = "candidate_first_confirmation"
            observations.append(obs)
            continue

        # Second consecutive overdue observation: alert once for deadline.
        alerted.add(alert_key)
        candidates.pop(trace_key, None)
        late_alerts.pop(trace_key, None)
        obs["result"] = "alert_second_confirmation"
        obs["alert_key"] = alert_key
        obs["first_seen_at"] = iso(int(first_seen["first_seen_epoch"]))
        observations.append(obs)
        alerts.append(obs)

    state["alerted"] = sorted(alerted)[-500:]
    state["updated_at"] = iso(now)
    return alerts, observations, state, expectations


def evaluate(expectations, state, bells, now, dry_run=False, traces=None):
    """Backward-compatible (alerts, observations, new_state) wrapper."""
    alerts, observations, state, _ = evaluate_with_expectations(
        expectations, state, bells, now, dry_run=dry_run, traces=traces)
    return alerts, observations, state


def benchmark(items: int = 50, rounds: int = 100) -> dict:
    """Median ingest+evaluate overhead; no network/GitHub request."""
    now = 1_800_000_000
    expectations = [{
        "event_id": f"bench-{i}", "role": "platform", "issue": 141,
        "kind": "ack", "state": "assigned", "assigned_at_epoch": now - 30,
        "last_trace_epoch": now - 30, "threshold_s": 120,
    } for i in range(items)]
    traces = [{
        "id": f"c{i}", "event_id": f"bench-{i}", "role": "platform",
        "kind": "claim", "timestamp_epoch": now - 10,
    } for i in range(items)] + [{
        "id": f"h{i}", "event_id": f"bench-{i}", "role": "platform",
        "kind": "heartbeat", "timestamp_epoch": now - 5,
        "progress": f"step {i} done", "current_step": "tests",
        "next_step": "open PR", "next_checkpoint_at": now + 300,
        "blocker": "none",
    } for i in range(items)]
    samples = []
    for _ in range(rounds):
        started = time.perf_counter()
        evaluate_with_expectations(expectations, {}, {}, now, traces=traces)
        samples.append((time.perf_counter() - started) * 1000)
    samples.sort()
    return {"items": items, "rounds": rounds,
            "median_overhead_ms": round(samples[len(samples) // 2], 3),
            "max_overhead_ms": round(samples[-1], 3),
            "network_requests": 0}


def dry_run_replay() -> dict:
    """Replay the P1 contract cases in-memory; writes nothing."""
    now = 1_800_000_000
    exp = {"event_id": "e1", "role": "platform", "issue": 141, "kind": "ack",
           "state": "assigned", "assigned_at_epoch": now - 300,
           "last_trace_epoch": now - 300, "threshold_s": 120}
    # Trace timestamped within deadline, observed after it: no alert.
    alerts, obs, state, exps = evaluate_with_expectations(
        [exp], {}, {}, now,
        traces=[{"id": "c1", "event_id": "e1", "role": "platform",
                 "kind": "claim", "timestamp_epoch": now - 240}])
    assert not alerts and exps[0]["state"] == "claimed", obs
    # Amendment after CLAIM does not re-arm ACK.
    exps2, amend_obs = apply_amendment(
        exps, {"event_id": "e1", "role": "platform", "kind": "ack",
               "amended_at_epoch": now, "amendment_id": "a1"}, now)
    assert amend_obs["ack_rearmed"] is False, amend_obs
    assert exps2[0]["last_trace_epoch"] == now - 240, exps2
    # Missing trace: candidate, then alert on second overdue poll.
    _, _, state3, _ = evaluate_with_expectations([exp], {}, {}, now)
    alerts3, _, _, _ = evaluate_with_expectations([exp], state3, {}, now + 60)
    assert len(alerts3) == 1, alerts3
    # CG-2: one-line heartbeat rejected, lease unchanged; end-of-run gate.
    hb_exp = dict(exp, kind="heartbeat", state="claimed",
                  progress_rank=1, last_trace_epoch=now - 300)
    exps4, obs4, state4 = ingest_traces(
        [hb_exp], {}, [{"id": "hb1", "event_id": "e1", "role": "platform",
                        "kind": "heartbeat", "timestamp_epoch": now - 10,
                        "body": "still working"}], now)
    assert obs4[0]["result"] == "heartbeat_schema_rejected_no_extend", obs4
    assert exps4[0]["last_trace_epoch"] == now - 300, exps4
    assert state4["incidents"], state4
    gate = validate_end_of_run(
        hb_exp, [{"event_id": "e1", "kind": "claim"}])
    assert gate["result"] == "end_of_run_no_progress", gate
    return {"source": "lead_watchdog_p1_dry_run", "ok": True,
            "cases": ["trace_within_deadline_no_alert",
                      "amendment_after_claim_no_rearm",
                      "missing_trace_alert_second_poll",
                      "heartbeat_schema_rejected_no_extend",
                      "end_of_run_no_progress"],
            "benchmark": benchmark(items=10, rounds=10)}


def cmd_check(args) -> int:
    lock_path = BASE / "watchdog.lock"
    BASE.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = load_json(Path(args.expectations), {"expectations": []})
        expectations = data.get("expectations", []) if isinstance(data, dict) else data
        state = load_json(Path(args.state), {})
        now = int(args.now_epoch or now_epoch())
        traces = []
        trace_load_error = None
        if getattr(args, "traces_file", None):
            try:
                raw = json.loads(Path(args.traces_file).read_text(
                    encoding="utf-8"))
                traces = raw.get("traces", []) if isinstance(raw, dict) else raw
                if not isinstance(traces, list):
                    raise ValueError("traces must be a list")
            except Exception as exc:  # fail-safe: still evaluate, no swallow
                traces = []
                trace_load_error = type(exc).__name__
        started = time.perf_counter()
        alerts, observations, new_state, new_expectations = \
            evaluate_with_expectations(
            expectations, state, parse_bells(args.bells), now,
            dry_run=args.dry_run, traces=traces)
        overhead_ms = round((time.perf_counter() - started) * 1000, 3)
        if trace_load_error:
            observations.insert(0, {"result": "trace_file_malformed",
                                    "error": trace_load_error,
                                    "reason": "evaluated without traces; "
                                              "overdue alert not swallowed"})
        if not args.dry_run:
            save_json(Path(args.state), new_state)
            if traces:
                # Persist ingested progress so a later amendment cannot
                # re-arm ACK for an event that already CLAIMed/DONE.
                out = data if isinstance(data, dict) else {"version": 1}
                out["expectations"] = new_expectations
                save_json(Path(args.expectations), out)
        print(json.dumps({
            "source": "lead_watchdog_v2",
            "checked_at": iso(now),
            "dry_run": bool(args.dry_run),
            "alerts": alerts,
            "observations": observations,
            "overhead_ms": overhead_ms,
            "network_requests": 0,
        }, ensure_ascii=False, separators=(",", ":")))
        return 10 if alerts else 0


def cmd_set(args) -> int:
    data = load_json(EXPECTATIONS, {"version": 1, "expectations": []})
    expectations = data.get("expectations", [])
    now = now_epoch()
    last_trace = int(args.last_trace_epoch or now)
    amendment = {
        "event_id": args.event_id, "role": args.role, "issue": args.issue,
        "kind": args.kind, "threshold_s": int(args.threshold_s),
        "assigned_at_epoch": int(args.assigned_at_epoch or last_trace),
        "amended_at_epoch": last_trace,
        "lease_until_epoch": args.lease_until_epoch,
        "grace_s": int(args.grace_s), "fence": int(args.fence),
        "baseline_bell_id": args.baseline_bell_id or "",
        "next": args.next or "",
        "amendment_id": getattr(args, "amendment_id", "") or "",
        "source": getattr(args, "source", "") or "",
    }
    # A caller explicitly setting state=claimed/done records progress; it
    # must still never reset the ACK clock of an existing expectation.
    new_expectations, obs = apply_amendment(expectations, amendment, now)
    if args.state != "assigned":
        for exp in new_expectations:
            if exp.get("event_id") == args.event_id \
                    and exp.get("role") == args.role:
                if str(exp.get("state", "")).lower() not in TERMINAL_STATES:
                    exp["state"] = args.state
                    exp["progress_rank"] = max(
                        int(exp.get("progress_rank") or 0),
                        PROGRESS_RANK.get(args.state, 1))
    data["expectations"] = new_expectations
    save_json(EXPECTATIONS, data)
    current = next((e for e in new_expectations
                    if e.get("event_id") == args.event_id), None)
    print(json.dumps({"observation": obs, "expectation": current},
                     ensure_ascii=False))
    return 0


def cmd_clear(args) -> int:
    data = load_json(EXPECTATIONS, {"version": 1, "expectations": []})
    before = len(data.get("expectations", []))
    data["expectations"] = [
        e for e in data.get("expectations", []) if e.get("event_id") != args.event_id
    ]
    save_json(EXPECTATIONS, data)
    print(json.dumps({"cleared": before - len(data["expectations"]), "event_id": args.event_id}))
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true",
                   help="replay P1 contract cases in-memory, write nothing")
    p.add_argument("--benchmark", action="store_true",
                   help="print median ingest+evaluate overhead, exit")
    p.add_argument("--checksum", action="store_true",
                   help="print sha256 of this file, exit")
    sub = p.add_subparsers(dest="cmd")
    c = sub.add_parser("check")
    c.add_argument("--bells", default="")
    c.add_argument("--now-epoch", type=int)
    c.add_argument("--expectations", default=str(EXPECTATIONS))
    c.add_argument("--state", default=str(STATE))
    c.add_argument("--traces-file",
                   help="JSON list/{traces:[...]} of newest traces already "
                        "fetched by the caller (pointer/last comment page)")
    c.add_argument("--dry-run", action="store_true")
    c.set_defaults(fn=cmd_check)
    s = sub.add_parser("set")
    s.add_argument("--event-id", required=True)
    s.add_argument("--role", required=True)
    s.add_argument("--issue", type=int, required=True)
    s.add_argument("--kind", default="heartbeat")
    s.add_argument("--state", default="working")
    s.add_argument("--threshold-s", type=int, default=120)
    s.add_argument("--lease-until-epoch", type=int)
    s.add_argument("--grace-s", type=int, default=60)
    s.add_argument("--fence", type=int, default=1)
    s.add_argument("--assigned-at-epoch", type=int)
    s.add_argument("--last-trace-epoch", type=int)
    s.add_argument("--baseline-bell-id", default="")
    s.add_argument("--next", default="")
    s.add_argument("--amendment-id", default="")
    s.add_argument("--source", default="")
    s.set_defaults(fn=cmd_set)
    d = sub.add_parser("clear")
    d.add_argument("--event-id", required=True)
    d.set_defaults(fn=cmd_clear)
    args = p.parse_args()
    if args.checksum:
        print(hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
        return 0
    if args.benchmark:
        print(json.dumps(benchmark(), ensure_ascii=False))
        return 0
    if args.dry_run and not getattr(args, "cmd", None):
        print(json.dumps(dry_run_replay(), ensure_ascii=False))
        return 0
    if not getattr(args, "cmd", None):
        p.error("a subcommand or --dry-run/--benchmark/--checksum is required")
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
