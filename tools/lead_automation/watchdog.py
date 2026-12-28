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
  pickup-late alert even when it is only observed after the deadline.  One
  trace is applied to *every* expectation of the event (an assign arms ack
  + heartbeat expectations under one event_id): a valid CLAIM satisfies
  the ack expectation and renews the heartbeat lease from the CLAIM
  timestamp, and a DONE/verdict trace closes every expectation of the
  event exactly once, so neither manufactures a false ack/heartbeat alert
  when it is ingested before the alert decision (replay 24/12/2026
  17:06 assign, 17:09 CLAIM, 17:12 false alert, 17:14 verdict).  A
  non-terminal progress trace timestamped after a heartbeat deadline is
  recorded but does not swallow that missed-deadline alert: it still
  alerts deterministically on the second consecutive overdue poll.
  Missing traces keep the original two-poll alert.
* Ingesting the same trace id (comment/bell id) twice is idempotent: the
  second ingest is ``trace_duplicate`` and never extends the deadline
  again.  An empty heartbeat (no body/content/progress text) is recorded
  but never extends (``empty_heartbeat_no_extend``).
* Wrong role/event, unknown kind, malformed or implausibly-future
  timestamps are classified explicitly (``trace_wrong_role``,
  ``trace_wrong_event``, ``trace_unknown_kind``,
  ``trace_malformed_timestamp``, ``trace_future_timestamp``), never crash
  the watchdog loop, never extend a deadline, and never swallow a real
  overdue alert.

CG-1/CG-2 contract (heartbeat schema + continuation gate, Issue #141
``platform-p1-heartbeat-schema-continuation-20261224-1152``):

* A heartbeat extends an expectation only when it carries the full
  machine-checkable schema (``event_id``, ``progress``,
  ``target_files``, ``current_step``, ``evidence``, ``next_step``,
  ``next_checkpoint_at``, ``blocker``) as structured trace fields or
  ``field: value`` body lines, and its progress fingerprint differs
  from the last accepted heartbeat.  A one-line heartbeat, a heartbeat
  missing any required field, or one repeating unchanged progress is
  rejected (``heartbeat_schema_rejected_no_extend`` /
  ``heartbeat_progress_unchanged_no_extend``), never extends the lease,
  records an incident in ``state["heartbeat_incidents"]`` and carries
  ``ping_required: true`` so Lead pings deterministically instead of
  treating the trace as progress.  Heartbeat-bypass enforcement
  (25/12/2026): a ``next_checkpoint_at`` at/before the heartbeat trace
  timestamp is ``stale_field:next_checkpoint_at`` (wrong-time heartbeat
  rejected, lease unchanged), and every invalid-heartbeat observation
  + incident carries ``ping_within_s: 120`` and
  ``ping_deadline_epoch: trace_epoch + 120`` so the supplementary ping
  deadline is machine-checkable, not prose.
* ``continuation_gate`` is the end-of-run check: a claimed/working
  expectation whose only progress is ACK/CLAIM (rank <= 1) past its
  threshold, or whose heartbeat lease expired with no accepted
  schema-valid heartbeat, is an open incident.  ACK/CLAIM/an empty or
  rejected heartbeat never closes an expectation; only real progress
  (accepted heartbeat/checkpoint), PR/DONE, BLOCKED or HANDOFF does.

CG-5 contract (coordinator auto-ping/resume/fence, Issue #141
``platform-p1-coordinator-cg5-20261224-1345``):

* ``coordinator_step`` ingests traces first (CG-1..CG-4 unchanged),
  then, for an expectation past its deadline with no real progress,
  emits at most ``MAX_AUTO_PINGS`` (2) direct worker pings spaced
  ``ping_interval_s`` apart (default 180s), deduplicated by
  ``event_id+work_key+fence+deadline+ping_number`` in persisted
  state, so replaying the same step or racing a second coordinator
  that already recorded the ping never sends a duplicate.
* After 2 pings with still no real progress (an empty/whitespace/
  schema-rejected heartbeat is not progress and never resets the
  ping count), the next interval boundary escalates to Lead once
  per fence with incident fields and issues a new fence
  (generation+1) for takeover; the old fence is fenced off.  The
  expectation then waits in ``coordinator_awaiting_takeover``: no
  further auto-ping/escalation and no fence churn, however long it
  is polled, until a valid trace carrying the new fence renews the
  lease or Lead re-arms it with a new deadline (or explicitly
  clears ``coordinator_awaiting_takeover``).  If the escalate
  dedupe key was persisted but the expectation was not yet fenced
  (racing coordinators / crash between the two files), the next
  step completes the transition -- fence bumped,
  ``takeover_eligible`` set -- without re-emitting the escalation.
  Malformed persisted coordinator state (``coordinator``/``sent``/
  ``pings``/record fields) never crashes the step and never
  manufactures a ping: it yields a deterministic
  ``coordinator_state_malformed`` observation and the returned
  state is normalized so the next poll can resume.
* A trace carrying a fence older than the expectation fence is
  rejected (``trace_stale_fence_no_extend``), a trace carrying an
  unissued newer fence is rejected
  (``trace_unissued_fence_no_extend``), and once an expectation
  has been fenced (fence > 1) a trace without a fence is rejected
  (``trace_missing_fence_no_extend``); none of them extends the
  lease or swallows a ping/escalation.  Legacy traces without a
  fence on an unfenced expectation keep CG-1..CG-4 behaviour.
* Every coordinator state carries a deterministic next action and
  ``next_action_at``; there is no wait-without-deadline state.
  Pure logic: ``network_requests`` is 0, sending a ping/escalation
  stays with the caller (Lead hook), exactly like alerts.

Lead-ping idempotency contract (Issue #141
``platform-p1-lead-ping-idempotency-20261224-1812``):

* ``reserve_lead_ping`` / ``lead_ping_decision`` -- two parallel Lead
  runs pinging the same ``event_id+work_key+fence+deadline+ping``
  produce exactly one reservation (``send: true``); the other gets a
  deterministic ``duplicate_existing`` naming the winning
  event/work_key/fence/deadline/ping_number and must not create a
  second comment/STATUS/signal/token or churn the fence.  The
  reservation records the side-effect steps
  (expectation/comment/status/signal) with deterministic step keys;
  ``complete_lead_ping_step`` marks each step exactly once, and a
  same-attempt retry after a crash resumes with only the remaining
  steps (``verify_before_resend`` on the first remaining step, so a
  step whose side effect landed but whose completion record did not
  is verified by step key instead of blindly re-sent).
* ``lead_ping_decision`` validates against the live expectation
  first: wrong event/role/work_key, stale or unissued fence, a
  closed (DONE/BLOCKED/handoff) expectation, an ack ping after
  CLAIM/checkpoint/DONE progress, and a ping for a deadline the
  lease has already renewed past are all deterministic
  suppressions/rejections with ``ack_rearmed: false`` -- a repeat
  ping never re-arms ACK and never duplicates ping/escalate.  A
  heartbeat ping after CLAIM-then-silence (deadline unchanged) and
  a ping under a genuinely new fence/deadline after lease expiry
  still go through exactly once, capped at ``MAX_AUTO_PINGS``.
* ``coordinator_step`` reserves every emitted auto_ping/escalate in
  the same ledger, so a racing coordinator that loads the persisted
  state gets ``duplicate_existing`` instead of a second action even
  if the legacy ``sent`` key was lost between files.
* ``trace_from_comment`` turns a worker comment (including the
  short ``[Dev-Platform] ACK + CLAIM ... event_id ...`` form that
  manufactured a false watchdog ACK alert on 24/12/2026 18:14+07
  because it was never converted to a trace) into a structured
  trace for ``ingest_traces`` before the alert/ping decision.  Lead
  comments are never worker traces.  A short heartbeat parsed this
  way still fails the CG-1 schema and extends nothing.

Alert-enforcement production wiring (Issue #259, Lead ASSIGN
8088674936 A1-A5 + fencing AMENDMENT 8089359128):

* ``evaluate_with_expectations(..., checked_at_epoch=, seq=,
  current_seq=)`` runs the shared stale classifier
  (``alert_enforcement.classify_stale``) before trace ingest/alert:
  a snapshot checked >180s ago, from the future, or with a
  superseded seq is ``stale_replay_rejected`` -- no ingest, no
  ping, no report from the old payload; a fresh snapshot alerts.
  ``seq`` (observed) and ``current_seq`` (independent persisted
  seq-max state) must never be the same parse passed twice.
  Missing-seq policy: both absent judges freshness by
  ``checked_at_epoch`` alone (``fresh_no_seq``), so a fresh alert
  is never suppressed indefinitely for lack of seq; exactly one
  of the pair present is malformed and fails closed.
* Every emitted alert is actionable with ``report_to_hao: true``,
  ``ack_rearmed: false``, its ``generation`` (fence) in the dedupe
  key, and a ``next_escalation_at``; silence re-escalates every
  900s (new bucket key) until a real trace resolves the event.
  Duplicate Lead runs sharing persisted state emit exactly one
  alert per event+kind+deadline+generation+bucket.
* Emitted alerts enter ``state["pending_alerts"]`` (deduplicated
  by alert_key); a resolved/within-threshold expectation clears
  its pending entries generation-scoped, so an old generation
  never clears or suppresses the current generation's alert.

Trace-ingest inbox #315 + hook subcommands (Issue #315, event
``platform-watchdog-trace315-subcommands-20261228-1727``): the
deployed Lead hook trace-fetches the active coordination inbox
(#315; legacy #259 only while old expectations remain) and calls
``comments-to-traces --comments-file --out`` then
``prune-pending --pending --expectations [--traces-file]
--fresh-alerts-file``.  Both subcommands are canonical here so the
hook never calls a subcommand the deployed watchdog lacks (the
rc=2 ``invalid choice`` blind spot that left #315 CLAIM/HEARTBEAT/
DONE traces out of the watchdog).  Malformed comments/pending/
expectations/traces/fresh-alerts input fails closed (rc=2, JSON
error, previous output/pending file untouched): a corrupt pending
file is never rewritten empty and an actionable alert is never
deleted by unreadable input.  ``prune-pending`` drops only alerts
whose event is DONE/terminal or superseded by a newer progress
trace, keeps every still-actionable alert, and merges fresh alerts
deduplicated by ``alert_key``.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import time
from pathlib import Path

try:  # package import (tools.lead_automation.watchdog)
    from .alert_enforcement import (
        ESCALATE_EVERY_S, alert_key as _alert_key, classify_stale,
        clear_pending_alerts, enqueue_pending_alert)
except ImportError:  # script import (watchdog.py --dry-run / check)
    from alert_enforcement import (  # noqa: E402
        ESCALATE_EVERY_S, alert_key as _alert_key, classify_stale,
        clear_pending_alerts, enqueue_pending_alert)

BASE = Path(__file__).resolve().parent
EXPECTATIONS = BASE / "expectations.json"
STATE = BASE / "state.json"
TZ = dt.timezone(dt.timedelta(hours=7))
ACTIVE_STATES = {"assigned", "claimed", "working", "blocked", "needs-help"}
TERMINAL_STATES = {"done", "completed", "closed"}
# Progress rank: a trace/amendment may only move an expectation forward.
PROGRESS_RANK = {"assigned": 0, "ack": 1, "claim": 1, "blocked": 1,
                 "checkpoint": 2, "heartbeat": 2, "working": 2, "pr": 2,
                 "done": 3, "verdict": 3}
TRACE_KINDS = {"ack", "claim", "checkpoint", "heartbeat", "blocked",
               "pr", "done", "verdict"}
TRACE_STATE = {"ack": "claimed", "claim": "claimed", "blocked": "blocked",
               "checkpoint": "working", "heartbeat": "working",
               "pr": "working", "done": "done", "verdict": "done"}
MAX_FUTURE_SKEW_S = 120
MAX_INGESTED_TRACES = 500
MAX_AUTO_PINGS = 2
DEFAULT_PING_INTERVAL_S = 180


def now_epoch() -> int:
    return int(dt.datetime.now(TZ).timestamp())


def iso(epoch: int) -> str:
    return dt.datetime.fromtimestamp(epoch, TZ).isoformat(timespec="seconds")


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


_MAX_STATE_DEPTH = 20
_MAX_STATE_INT = 10 ** 15
_CANDIDATE_FIELDS = {"deadline", "first_seen_epoch", "generation",
                     "fence", "event_id", "kind"}


def _strict_int(value, minimum=None):
    """Strict bounded int (never bool/float/str), else None."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if abs(value) > _MAX_STATE_INT:
        return None
    if minimum is not None and value < minimum:
        return None
    return value


def _valid_key_string(value, max_len=500):
    """Printable ASCII without whitespace/control/surrogate."""
    return isinstance(value, str) and 1 <= len(value) <= max_len \
        and all(33 <= ord(ch) <= 126 for ch in value)


def _scan_state_value(value, depth=0):
    """Persisted-state boundary scan: JSON-shaped, finite, bounded.

    Rejects NaN/Inf, huge ints, lone surrogates, control characters,
    non-string dict keys, non-JSON types (set/tuple/...) and nesting
    deeper than _MAX_STATE_DEPTH, so corrupt state can never reach
    hashing/startswith/get calls that traceback or false-pass.
    """
    if depth > _MAX_STATE_DEPTH:
        return False
    if value is None or isinstance(value, bool):
        return True
    if isinstance(value, int):
        return abs(value) <= _MAX_STATE_INT
    if isinstance(value, float):
        return math.isfinite(value) and abs(value) <= _MAX_STATE_INT
    if isinstance(value, str):
        if len(value) > 10000:
            return False
        try:
            value.encode("utf-8")
        except (UnicodeEncodeError, ValueError):
            return False
        return all(ord(ch) >= 32 and ord(ch) != 127
                   or ch in "\n\t" for ch in value)
    if isinstance(value, list):
        return len(value) <= 10000 and all(
            _scan_state_value(item, depth + 1) for item in value)
    if isinstance(value, dict):
        return len(value) <= 10000 and all(
            isinstance(key, str) and _valid_key_string(key, 500)
            and _scan_state_value(item, depth + 1)
            for key, item in value.items())
    return False


def _candidate_key(event_id, kind, generation):
    """Two-confirmation candidate key, generation-scoped (G1)."""
    return f"{event_id}:{kind}:f{int(generation)}"


def _pop_candidates(candidates, event_id, kind, generation=None):
    """Drop candidates for one event/kind (one generation if given).

    Matches on the record's event_id/kind/generation fields as well
    as the key, so a legacy ``event:kind`` key or another
    generation's candidate is never borrowed or left to confirm a
    later generation.
    """
    if not isinstance(candidates, dict):
        return
    for key in list(candidates):
        record = candidates.get(key)
        if not isinstance(record, dict):
            continue
        rec_gen = record.get("generation", record.get("fence"))
        same_event_kind = (
            record.get("event_id") == event_id
            and record.get("kind") == kind) or key in (
                f"{event_id}:{kind}",
                _candidate_key(event_id, kind, rec_gen)
                if _strict_int(rec_gen, 1) is not None else None)
        if same_event_kind and (generation is None
                                or rec_gen == generation):
            candidates.pop(key, None)


def _validate_persisted_state(state):
    """(errors, legacy_candidate_keys) for persisted watchdog state.

    Fail-closed (G2): ``alerted`` must be ``list[str]`` and
    ``candidates`` ``dict[str, dict]`` with generation-scoped
    records; the other containers evaluate/ingest dereference
    (``pending_alerts``, ``traces``, ``late_trace_alerts``,
    ``ingested_traces``, ``heartbeat_incidents``) are shape-checked
    too, on top of the whole-state boundary scan.  A legacy
    candidate without generation (pre-G1 key/record) is not an
    error: it is reported separately so the caller discards it and
    restarts two-confirmation for the current generation instead
    of borrowing the old confirmation.
    """
    errors = []
    legacy = []
    if state is None:
        return errors, legacy
    if not isinstance(state, dict):
        return ["state:not_object"], legacy
    if not _scan_state_value(state):
        errors.append("state:boundary_value")
    alerted = state.get("alerted", [])
    if not isinstance(alerted, list) or any(
            not _valid_key_string(item) for item in alerted):
        errors.append("alerted:not_list_of_strings")
    elif len(set(alerted)) != len(alerted):
        errors.append("alerted:duplicate_keys")
    candidates = state.get("candidates", {})
    if not isinstance(candidates, dict):
        errors.append("candidates:not_object")
    else:
        for key, record in candidates.items():
            if not _valid_key_string(key) \
                    or not isinstance(record, dict):
                errors.append("candidates:record_not_object")
                continue
            if set(record) - _CANDIDATE_FIELDS:
                errors.append("candidates:unknown_field")
            if _strict_int(record.get("deadline"), 0) is None \
                    or _strict_int(
                        record.get("first_seen_epoch"), 0) is None:
                errors.append("candidates:deadline_or_first_seen")
            gen = record.get("generation", record.get("fence"))
            if gen is None:
                legacy.append(key)
                continue
            if _strict_int(gen, 1) is None:
                errors.append("candidates:generation_malformed")
                continue
            if not key.endswith(f":f{gen}"):
                errors.append("candidates:key_generation_mismatch")
            event_id = record.get("event_id")
            kind = record.get("kind")
            if (event_id is None) != (kind is None) or (
                    event_id is not None and (
                        not _valid_key_string(event_id)
                        or not _valid_key_string(kind)
                        or key != _candidate_key(event_id, kind, gen))):
                errors.append("candidates:event_kind_mismatch")
    pending = state.get("pending_alerts", [])
    if not isinstance(pending, list) or any(
            not isinstance(entry, dict)
            or not _valid_key_string(entry.get("alert_key"))
            or (entry.get("generation") is not None
                and _strict_int(entry.get("generation"), 1)
                is None)
            for entry in pending):
        errors.append("pending_alerts:malformed")
    traces = state.get("traces", {})
    if not isinstance(traces, dict) or any(
            not _valid_key_string(key)
            or not _valid_key_string(value)
            for key, value in traces.items()):
        errors.append("traces:malformed")
    late = state.get("late_trace_alerts", {})
    if not isinstance(late, dict) or any(
            not _valid_key_string(key)
            or not isinstance(record, dict)
            or set(record) - {"deadline", "trace_id", "trace_epoch"}
            or _strict_int(record.get("deadline"), 0) is None
            for key, record in late.items()):
        errors.append("late_trace_alerts:malformed")
    ingested = state.get("ingested_traces", [])
    if not isinstance(ingested, list) or any(
            not _valid_key_string(item) for item in ingested):
        errors.append("ingested_traces:malformed")
    incidents = state.get("heartbeat_incidents", [])
    if not isinstance(incidents, list) or any(
            not isinstance(item, dict) for item in incidents):
        errors.append("heartbeat_incidents:malformed")
    return sorted(set(errors)), legacy


def _persisted_state_malformed(errors):
    """Machine-readable fail-closed alert for corrupt state (G2)."""
    return {
        "result": "persisted_state_malformed",
        "errors": list(errors),
        "report_to_hao": True,
        "actionable": True,
        "ack_rearmed": False,
        "reason": "persisted watchdog state failed validation; "
                  "no candidate/alert decision was made from it "
                  "and the state file was not overwritten",
        "next_action": "lead_repair_or_quarantine_watchdog_state",
    }


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate key: {key}")
        obj[key] = value
    return obj


def load_json_strict(path: Path, default):
    """(data, error) strict JSON load for cmd_check state files.

    Missing file -> (default, None).  Duplicate keys, NaN/Inf
    constants, deep nesting and any parse error -> (default, name)
    so cmd_check reports malformed instead of silently resetting
    state to the default and swallowing the alert (G2).
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default, None
    except Exception as exc:
        return default, type(exc).__name__
    try:
        data = json.loads(
            text, object_pairs_hook=_no_duplicate_keys,
            parse_constant=lambda name: (_ for _ in ()).throw(
                ValueError(f"invalid constant: {name}")))
    except Exception as exc:
        return default, type(exc).__name__
    if not _scan_state_value(data):
        return default, "boundary_value"
    return data, None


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
    siblings = [e for e in expectations
                if isinstance(e, dict) and e.get("event_id") == event_id]
    existing = siblings[0] if siblings else None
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
    if amendment_id and any(
            amendment_id == e.get("last_amendment_id") for e in siblings):
        return expectations, {"event_id": event_id, "role": role,
                              "result": "ack_rearm_duplicate",
                              "ack_rearmed": False,
                              "reason": "amendment_id already applied"}
    if any(_has_progress(e) for e in siblings):
        # CLAIM/checkpoint/DONE already happened on any expectation of
        # this event (ack + heartbeat share one event_id): an amendment/
        # reconcile must not reset the ACK clock or manufacture a
        # pickup-late alert.
        for sibling in siblings:
            if amendment.get("next"):
                sibling["next"] = amendment["next"]
            if amendment_id:
                sibling["last_amendment_id"] = amendment_id
            sibling["updated_at"] = iso(now)
        existing = next(e for e in siblings if _has_progress(e))
        _, deadline = _expectation_deadline(existing)
        return expectations, {
            "event_id": event_id, "role": role,
            "result": "ack_rearm_suppressed_already_progress",
            "ack_rearmed": False, "state": existing.get("state"),
            "deadline_at": iso(deadline) if deadline is not None else None,
            "reason": "event already CLAIM/checkpoint/DONE; ACK not re-armed"}
    existing = next((e for e in siblings
                     if str(e.get("kind", "ack")).lower() == "ack"),
                    existing)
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


def _field_present(value) -> bool:
    """Real content only: whitespace-only is missing (QA FAIL PR #185
    71188e0), for structured fields and body lines alike."""
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple)):
        return any(_field_present(v) for v in value)
    if isinstance(value, dict):
        return any(_field_present(k) and _field_present(v)
                   for k, v in value.items())
    return True


def _is_empty_heartbeat(trace) -> bool:
    if str(trace.get("kind", "")).lower() != "heartbeat":
        return False
    if isinstance(trace.get("fields"), dict) and any(
            _field_present(v) for v in trace["fields"].values()):
        return False
    for field in ("body", "content", "text", "progress", "checkpoint"):
        value = trace.get(field)
        if isinstance(value, str):
            if value.strip():
                return False
        elif value not in (None, False):
            return False
    return True


HEARTBEAT_REQUIRED_FIELDS = ("event_id", "progress", "target_files",
                             "current_step", "evidence", "next_step",
                             "next_checkpoint_at", "blocker")
# Fields that must change for a heartbeat to count as new progress.
_PROGRESS_FIELDS = ("progress", "current_step", "evidence", "next_step")


def _heartbeat_fields(trace) -> dict:
    """Structured heartbeat fields from trace dict and/or body lines.

    Accepts a ``fields`` dict, top-level trace keys, and
    ``field: value`` lines in body/content/text (the format the
    canonical helper renders).  Structured values win over body lines.
    """
    fields = {}
    body = ""
    for key in ("body", "content", "text"):
        if isinstance(trace.get(key), str) and trace[key].strip():
            body = trace[key]
            break
    for line in body.splitlines():
        if ":" not in line:
            continue
        name, _, value = line.partition(":")
        name = name.strip().strip("-*` ").lower()
        if name in HEARTBEAT_REQUIRED_FIELDS and value.strip():
            fields.setdefault(name, value.strip())
    for source in (trace.get("fields"), trace):
        if isinstance(source, dict):
            for name in HEARTBEAT_REQUIRED_FIELDS:
                value = source.get(name)
                if _field_present(value):
                    fields[name] = value.strip() \
                        if isinstance(value, str) else value
    return fields


def progress_fingerprint(fields) -> str:
    """Stable fingerprint of the progress-bearing heartbeat fields."""
    parts = []
    for name in _PROGRESS_FIELDS:
        value = fields.get(name)
        if isinstance(value, (list, tuple)):
            value = ",".join(str(v) for v in value)
        parts.append(f"{name}={str(value or '').strip()}")
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def validate_heartbeat(trace, exp=None, trace_epoch=None):
    """CG-1: (ok, errors, fields, fingerprint) for one heartbeat trace.

    ``blocker`` must be present but may be ``none``; every other field
    must be non-empty.  ``target_files`` must name at least one file
    (list or bracketed/comma text).  ``next_checkpoint_at`` must parse
    as a timestamp.  When ``exp`` is given the heartbeat event_id must
    match the expectation.
    """
    fields = _heartbeat_fields(trace)
    errors = []
    for name in HEARTBEAT_REQUIRED_FIELDS:
        if not _field_present(fields.get(name)):
            errors.append(f"missing_field:{name}")
    target = fields.get("target_files")
    if _field_present(target):
        if isinstance(target, (list, tuple)):
            if not [t for t in target if str(t).strip()]:
                errors.append("empty_field:target_files")
        elif not str(target).strip("[] ,"):
            errors.append("empty_field:target_files")
    checkpoint = fields.get("next_checkpoint_at")
    if _field_present(checkpoint):
        checkpoint_epoch = _parse_epoch(checkpoint)
        if checkpoint_epoch is None:
            errors.append("malformed_field:next_checkpoint_at")
        else:
            ref_epoch = trace_epoch
            if ref_epoch is None:
                ref_epoch = _parse_epoch(trace.get(
                    "timestamp_epoch",
                    trace.get("timestamp", trace.get("created_at"))))
            if ref_epoch is not None and checkpoint_epoch <= ref_epoch:
                errors.append("stale_field:next_checkpoint_at")
    if exp is not None and fields.get("event_id") \
            and str(fields["event_id"]) != str(exp.get("event_id")):
        errors.append("event_id_mismatch")
    # A body declaring a different event_id than the trace/expectation
    # is a mismatch even though structured trace fields win above.
    body = ""
    for key in ("body", "content", "text"):
        if isinstance(trace.get(key), str) and trace[key].strip():
            body = trace[key]
            break
    for line in body.splitlines():
        name, sep, value = line.partition(":")
        if sep and name.strip().strip("-*` ").lower() == "event_id" \
                and value.strip():
            declared = value.strip()
            expected = str((exp or {}).get("event_id")
                           or trace.get("event_id") or "")
            if expected and declared != expected \
                    and "event_id_mismatch" not in errors:
                errors.append("event_id_mismatch")
            break
    return (not errors, errors, fields, progress_fingerprint(fields))


def continuation_gate(expectations, now):
    """CG-2 end-of-run gate: open incidents for claim-only silence.

    Returns one incident per active expectation that is past its
    threshold with no progress beyond ACK/CLAIM (rank <= 1), or past
    its heartbeat deadline with no accepted schema-valid heartbeat.
    An expectation closed by DONE/BLOCKED/HANDOFF (terminal/blocked
    state) or carrying accepted progress within threshold is clean.
    ACK/CLAIM/an empty or rejected heartbeat never closes it: those
    traces leave rank <= 1 and no ``last_progress_fingerprint``.
    """
    incidents = []
    for exp in expectations or []:
        if not isinstance(exp, dict) or not exp.get("event_id"):
            continue
        state_name = str(exp.get("state", "assigned")).lower()
        if state_name in TERMINAL_STATES or state_name in {
                "blocked", "needs-help", "handoff"}:
            continue
        last_trace, deadline = _expectation_deadline(exp)
        if last_trace is None or deadline is None or now <= deadline:
            continue
        try:
            rank = int(exp.get("progress_rank") or 0)
        except (TypeError, ValueError):
            rank = 0
        if rank <= 1:
            kind = "continuation_claim_only_silence"
            reason = ("only ACK/CLAIM progress past threshold; run did "
                      "not reach progress/PR/DONE/BLOCKED/HANDOFF")
        elif not exp.get("last_progress_fingerprint"):
            kind = "continuation_no_valid_heartbeat"
            reason = ("heartbeat lease expired with no accepted "
                      "schema-valid heartbeat")
        else:
            kind = "continuation_heartbeat_overdue"
            reason = "accepted heartbeat lease expired without renewal"
        incidents.append({
            "event_id": exp.get("event_id"), "role": exp.get("role"),
            "issue": exp.get("issue"), "kind": kind, "state": state_name,
            "progress_rank": rank, "last_trace_at": iso(last_trace),
            "deadline_at": iso(deadline), "age_s": now - last_trace,
            "ping_required": True, "reason": reason})
    return incidents


def ingest_traces(expectations, state, traces, now,
                  max_future_skew_s=MAX_FUTURE_SKEW_S):
    """Ingest newest traces before any overdue decision.

    Returns (new_expectations, observations, new_state).  Pure except the
    caller persists expectations/state.  No network/GitHub request: the
    caller supplies traces from the pointer/last comment page it already
    fetched.
    """
    errors, legacy = _validate_persisted_state(state)
    if errors:
        return (expectations if isinstance(expectations, list)
                else []), [_persisted_state_malformed(errors)], state
    expectations = json.loads(json.dumps(expectations or []))
    state = json.loads(json.dumps(state or {}))
    for legacy_key in legacy:
        state.get("candidates", {}).pop(legacy_key, None)
    ingested = list(state.setdefault("ingested_traces", []))
    ingested_set = set(ingested)
    late_alerts = state.setdefault("late_trace_alerts", {})
    candidates = state.setdefault("candidates", {})
    observations = []
    by_event = {}
    for e in expectations:
        if isinstance(e, dict):
            by_event.setdefault(e.get("event_id"), []).append(e)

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
        siblings = by_event.get(event_id) or []
        if not siblings:
            observations.append({**base, "result": "trace_wrong_event",
                                 "reason": "no expectation for event_id"})
            continue
        # One assign arms several expectations (ack + heartbeat) under a
        # single event_id; the trace must reach all of them or the one
        # left behind manufactures the false ack/heartbeat alert.
        targets = [e for e in siblings if e.get("role") == role]
        if not targets:
            observations.append({**base, "result": "trace_wrong_role",
                                 "reason": "trace role does not match "
                                           "expectation role"})
            continue
        exp = targets[0]
        if kind not in TRACE_KINDS:
            observations.append({**base, "result": "trace_unknown_kind",
                                 "reason": "unknown trace kind"})
            continue
        # CG-5 fence: a fenced-off generation can never extend the
        # lease, and an unissued fence is never trusted.  Legacy
        # traces without a fence keep CG-1..CG-4 behaviour only
        # while the expectation itself is still unfenced (fence 1).
        exp_fence = max(_parse_epoch(e.get("fence", 1)) or 1
                        for e in targets)
        raw_fence = trace.get("fence", trace.get("generation"))
        if raw_fence is None:
            if exp_fence > 1:
                observations.append({
                    **base, "result": "trace_missing_fence_no_extend",
                    "fence": exp_fence, "ping_required": True,
                    "reason": "expectation is fenced; trace without "
                              "fence never extends the lease"})
                continue
        else:
            trace_fence = _parse_epoch(raw_fence)
            if trace_fence is None or trace_fence < exp_fence:
                observations.append({
                    **base, "result": "trace_stale_fence_no_extend",
                    "fence": exp_fence, "trace_fence": trace_fence,
                    "ping_required": True,
                    "reason": "trace fence is stale/malformed; lease "
                              "not extended"})
                continue
            if trace_fence > exp_fence:
                observations.append({
                    **base, "result": "trace_unissued_fence_no_extend",
                    "fence": exp_fence, "trace_fence": trace_fence,
                    "ping_required": True,
                    "reason": "trace fence was never issued by the "
                              "coordinator; lease not extended"})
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
            observations.append({**base,
                                 "result": "empty_heartbeat_no_extend",
                                 "trace_at": iso(ts),
                                 "ping_required": True,
                                 "ping_within_s": 120,
                                 "ping_deadline_epoch": ts + 120,
                                 "reason": "empty heartbeat never extends"})
            state.setdefault("heartbeat_incidents", []).append({
                **base, "trace_at": iso(ts),
                "result": "empty_heartbeat_no_extend",
                "ping_within_s": 120, "ping_deadline_epoch": ts + 120,
                "errors": ["empty_heartbeat"]})
            continue
        heartbeat_fingerprint = None
        if kind == "heartbeat":
            ok, errors, _fields, heartbeat_fingerprint = \
                validate_heartbeat(trace, exp, trace_epoch=ts)
            if not ok:
                observations.append({
                    **base,
                    "result": "heartbeat_schema_rejected_no_extend",
                    "trace_at": iso(ts), "errors": errors,
                    "ping_required": True, "ping_within_s": 120,
                    "ping_deadline_epoch": ts + 120,
                    "reason": "heartbeat missing/invalid schema fields; "
                              "lease not extended"})
                state.setdefault("heartbeat_incidents", []).append({
                    **base, "trace_at": iso(ts),
                    "result": "heartbeat_schema_rejected_no_extend",
                    "ping_within_s": 120,
                    "ping_deadline_epoch": ts + 120,
                    "errors": errors})
                continue
            if heartbeat_fingerprint and any(
                    heartbeat_fingerprint == e.get(
                        "last_progress_fingerprint") for e in targets):
                observations.append({
                    **base,
                    "result": "heartbeat_progress_unchanged_no_extend",
                    "trace_at": iso(ts), "ping_required": True,
                    "ping_within_s": 120,
                    "ping_deadline_epoch": ts + 120,
                    "reason": "progress fingerprint unchanged; "
                              "lease not extended"})
                state.setdefault("heartbeat_incidents", []).append({
                    **base, "trace_at": iso(ts),
                    "result": "heartbeat_progress_unchanged_no_extend",
                    "ping_within_s": 120,
                    "ping_deadline_epoch": ts + 120,
                    "errors": ["progress_unchanged"]})
                continue
        for exp in targets:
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
            # A valid CLAIM (or any real progress) satisfies the ack
            # expectation, and DONE/verdict/BLOCKED resolves the event:
            # ingested before the alert decision they never manufacture
            # a false ack/heartbeat alert, even when the trace
            # timestamp is past the ack/heartbeat deadline (pickup
            # lateness is reported via LATE_PICKUP_REPORT, not by
            # alerting on work that already traced).  A late heartbeat/
            # checkpoint/pr on a heartbeat expectation still records
            # the missed deadline below.
            resolved = exp_kind == "ack" or kind in (
                "done", "verdict", "blocked")
            late = ts > deadline and not resolved
            exp["last_trace_epoch"] = max(last_trace, ts)
            exp["last_trace_at"] = iso(exp["last_trace_epoch"])
            exp["progress_rank"] = max(current_rank, PROGRESS_RANK[kind])
            exp["last_trace_id"] = trace_id
            if heartbeat_fingerprint:
                exp["last_progress_fingerprint"] = heartbeat_fingerprint
                exp["last_heartbeat_trace_id"] = trace_id
            exp["state"] = TRACE_STATE[kind]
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
                _pop_candidates(candidates, event_id, exp_kind)
                candidates.pop(trace_key, None)
                late_alerts.pop(trace_key, None)
                observations.append({
                    **base, "result": "trace_ingested",
                    "expectation_kind": exp_kind,
                    "trace_at": iso(ts),
                    "deadline_at": iso(deadline),
                    "reason": "trace ingested before alert decision; "
                              "ack satisfied / lease renewed from "
                              "trace timestamp"})
    state["ingested_traces"] = ingested[-MAX_INGESTED_TRACES:]
    if state.get("heartbeat_incidents"):
        state["heartbeat_incidents"] = \
            state["heartbeat_incidents"][-MAX_INGESTED_TRACES:]
    return expectations, observations, state


def evaluate_with_expectations(expectations, state, bells, now,
                               dry_run=False, traces=None,
                               checked_at_epoch=None, seq=None,
                               current_seq=None):
    """Return (alerts, observations, new_state, new_expectations).

    Traces (if supplied) are ingested before the overdue decision.
    When the caller supplies snapshot metadata (``checked_at_epoch``
    / ``seq`` / ``current_seq``) the shared stale classifier runs
    first: a stale/superseded snapshot is rejected whole (no
    ingest, no alert) so an old payload never pings or reports.
    Pure except caller persists state/expectations.
    """
    errors, legacy = _validate_persisted_state(state)
    if errors or (expectations is not None
                  and not isinstance(expectations, list)):
        if not isinstance(expectations, list) \
                and expectations is not None:
            errors = sorted(set(errors + ["expectations:not_list"]))
        malformed = _persisted_state_malformed(errors)
        return [malformed], [malformed], state, \
            expectations if isinstance(expectations, list) else []
    if checked_at_epoch is not None or seq is not None \
            or current_seq is not None:
        stale = classify_stale(now, checked_at_epoch, seq, current_seq)
        if stale["stale"]:
            clean_state = json.loads(json.dumps(state or {})) \
                if isinstance(state, dict) else {}
            clean_exps = json.loads(json.dumps(expectations or []))
            return [], [{
                "result": "stale_replay_rejected",
                "reason": stale["reason"], "report_to_hao": False,
                "actionable": False, "ack_rearmed": False,
                "checked_at_epoch": checked_at_epoch, "seq": seq,
                "current_seq": current_seq,
                "next_action": "await_fresh_snapshot",
                "next_action_at": iso(now)}], clean_state, clean_exps
    state = json.loads(json.dumps(state or {}))
    legacy_observations = []
    for legacy_key in legacy:
        state.get("candidates", {}).pop(legacy_key, None)
        legacy_observations.append({
            "result": "candidate_legacy_discarded",
            "candidate_key": legacy_key,
            "report_to_hao": False,
            "reason": "pre-generation-scoped candidate discarded; "
                      "two-confirmation restarts for the current "
                      "generation"})
    expectations, trace_observations, state = ingest_traces(
        expectations, state, traces or [], now)
    trace_observations = legacy_observations + trace_observations
    candidates = state.setdefault("candidates", {})
    alerted = set(state.setdefault("alerted", []))
    bell_traces = state.setdefault("traces", {})
    late_alerts = state.setdefault("late_trace_alerts", {})
    pending_alerts = state.get("pending_alerts")
    if not isinstance(pending_alerts, list):
        pending_alerts = []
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
        raw_fence = exp.get("fence", exp.get("generation", 1))
        if isinstance(raw_fence, str) \
                and re.fullmatch(r"[0-9]{1,15}", raw_fence.strip()):
            raw_fence = int(raw_fence.strip())
        fence = _strict_int(raw_fence, 1)
        if fence is None:
            # Malformed fence must not default to generation 1: it
            # would borrow/suppress that generation's candidate,
            # pending alert and dedupe keys.
            observations.append({
                "event_id": event_id, "role": role, "kind": kind,
                "result": "expectation_malformed",
                "reason": "fence/generation malformed; no candidate "
                          "created or used, nothing suppressed"})
            continue
        if kind == "ack" and _has_progress(exp) \
                and trace_key not in late_alerts:
            # ACK expectation satisfied by CLAIM/checkpoint/DONE progress;
            # silence after that is a heartbeat expectation, not pickup-late.
            # Generation-scoped clear: an old generation's ack must
            # never clear the current generation's pending alert.
            pending_alerts = clear_pending_alerts(
                pending_alerts, event_id, kind, generation=fence)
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
                _pop_candidates(candidates, event_id, kind)
                candidates.pop(trace_key, None)
                observations.append({
                    "event_id": event_id, "role": role, "kind": kind,
                    "result": "trace_bell_changed", "bell_id": observed_bell,
                })
                continue

        lease_until = _parse_epoch(exp.get("lease_until_epoch")) or deadline
        grace_s = _parse_epoch(exp.get("grace_s", 60)) or 60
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
            "fence": fence, "generation": fence,
            "ack_rearmed": False,
            "escalate_every_s": ESCALATE_EVERY_S,
            "lease_expired": now > lease_until + grace_s,
            "takeover_eligible": now > lease_until + grace_s,
            "recommended_action": (
                "lead_verify_github_then_issue_new_fence_token_for_fallback_takeover"
                if now > lease_until + grace_s else "lead_verify_github_then_ping_or_wait"
            ),
        }
        if overdue_deadline is None:
            _pop_candidates(candidates, event_id, kind,
                            generation=fence)
            candidates.pop(trace_key, None)
            pending_alerts = clear_pending_alerts(
                pending_alerts, event_id, kind, generation=fence)
            obs["result"] = "within_threshold"
            observations.append(obs)
            continue
        if late is not None:
            obs["late_trace"] = True
            obs["missed_deadline_at"] = iso(overdue_deadline)

        # Dedupe key includes generation (fencing AMENDMENT): an old
        # generation's alert never suppresses the current one.  The
        # legacy key without fence is honoured once so upgrading the
        # deployed watchdog cannot re-alert the same deadline.
        bucket = max(0, int((now - overdue_deadline)
                            // ESCALATE_EVERY_S))
        alert_key = _alert_key(event_id, kind, overdue_deadline,
                               fence, bucket)
        legacy_key = f"{event_id}:{kind}:{overdue_deadline}"
        already = alert_key in alerted or (
            bucket == 0 and legacy_key in alerted)
        if already:
            _pop_candidates(candidates, event_id, kind,
                            generation=fence)
            candidates.pop(trace_key, None)
            late_alerts.pop(trace_key, None)
            obs["result"] = "already_alerted"
            obs["alert_key"] = alert_key
            obs["bucket"] = bucket
            obs["next_escalation_at"] = iso(
                overdue_deadline + (bucket + 1) * ESCALATE_EVERY_S)
            observations.append(obs)
            continue

        candidate_key = _candidate_key(event_id, kind, fence)
        first_seen = candidates.get(candidate_key)
        if first_seen is not None and (
                first_seen.get("generation",
                               first_seen.get("fence")) != fence
                or first_seen.get("event_id", event_id) != event_id
                or first_seen.get("kind", kind) != kind):
            first_seen = None
        # Exact generation match with a trailing delimiter: fence 1
        # must not match keys for f10/f11 (nor fence 2 match f20),
        # or another generation's alert would skip this
        # generation's two-confirmation rule.
        fence_prefix = f"{event_id}:{kind}:{overdue_deadline}:f{fence}"
        confirmed_before = any(
            key == fence_prefix
            or key.startswith(fence_prefix + ":")
            or key == legacy_key for key in alerted)
        if not confirmed_before and (
                first_seen is None
                or int(first_seen.get("deadline", 0))
                != overdue_deadline):
            # Drop stale-generation candidates for this event/kind;
            # a future generation's candidate is never used here.
            for other_key in list(candidates):
                other = candidates.get(other_key)
                if isinstance(other, dict) \
                        and other.get("event_id") == event_id \
                        and other.get("kind") == kind \
                        and _strict_int(other.get(
                            "generation", other.get("fence")), 1) \
                        is not None \
                        and other.get("generation",
                                      other.get("fence")) < fence:
                    candidates.pop(other_key, None)
            candidates.pop(trace_key, None)
            candidates[candidate_key] = {
                "deadline": overdue_deadline,
                "first_seen_epoch": now,
                "generation": fence, "fence": fence,
                "event_id": event_id, "kind": kind}
            obs["result"] = "candidate_first_confirmation"
            obs["candidate_key"] = candidate_key
            obs["report_to_hao"] = False
            observations.append(obs)
            continue

        # Second consecutive overdue observation (or a 900s
        # escalation bucket after a confirmed alert): emit exactly
        # one actionable alert for this bucket.
        for incident in continuation_gate([exp], now):
            obs["continuation_incident"] = incident["kind"]
            obs["ping_required"] = True
        alerted.add(alert_key)
        _pop_candidates(candidates, event_id, kind, generation=fence)
        candidates.pop(trace_key, None)
        late_alerts.pop(trace_key, None)
        obs["result"] = ("alert_escalation" if bucket else
                         "alert_second_confirmation")
        obs["alert_key"] = alert_key
        obs["bucket"] = bucket
        obs["escalation"] = bucket > 0
        obs["report_to_hao"] = True
        obs["actionable"] = True
        obs["deadline_epoch"] = overdue_deadline
        obs["next_escalation_at"] = iso(
            overdue_deadline + (bucket + 1) * ESCALATE_EVERY_S)
        if first_seen is not None:
            obs["first_seen_at"] = iso(
                int(first_seen["first_seen_epoch"]))
        pending_alerts, _added = enqueue_pending_alert(
            pending_alerts, obs, now)
        observations.append(obs)
        alerts.append(obs)

    state["alerted"] = sorted(alerted)[-500:]
    state["pending_alerts"] = pending_alerts[-500:]
    state["updated_at"] = iso(now)
    return alerts, observations, state, expectations



LEAD_PING_STEPS = ("expectation", "comment", "status", "signal")
# Sign labels workers actually post under -> canonical role.  Flex
# signs [Worker Đa Nhiệm] (not [Flex]); without that alias its
# CLAIM/HEARTBEAT/DONE traces parse to None, the expectation never
# ingests them, and the watchdog alerts/pings a worker who already
# traced (false alert, Issue #315 2026-12-28, PR #323).  Unknown
# labels stay fail-closed: trace_from_comment returns None for them.
ROLE_MARKERS = {"Dev-Gameplay": "gameplay",
                "Dev-Presentation": "presentation",
                "Dev-Platform": "platform", "QA": "qa",
                "Character/Content": "content", "Flex": "flex",
                "Worker Đa Nhiệm": "flex",
                "Dev-Content": "content"}


def lead_ping_key(event_id, work_key, fence, deadline,
                  ping_number=None, action="ping"):
    """Deterministic dedupe key for one Lead ping/escalation."""
    base = f"{event_id}:{work_key}:{fence}:{deadline}"
    if action == "escalate":
        return f"{base}:escalate"
    return f"{base}:ping:{ping_number}"


def _normalize_lead_ping(ping):
    """(normalized, error_decision) -- exactly one is not None."""
    if not isinstance(ping, dict):
        return None, {"result": "lead_ping_malformed", "send": False,
                      "ack_rearmed": False, "network_requests": 0,
                      "reason": "ping is not an object"}
    event_id = str(ping.get("event_id") or "").strip()
    work_key = str(ping.get("work_key") or "").strip()
    role = str(ping.get("role") or "").strip()
    attempt_id = str(ping.get("attempt_id") or "").strip()
    action = str(ping.get("action") or "ping").lower()
    kind = str(ping.get("kind") or "heartbeat").lower()
    fence = _parse_epoch(ping.get("fence", 1))
    deadline = _parse_epoch(ping.get("deadline_epoch",
                                      ping.get("deadline")))
    ping_number = _parse_epoch(ping.get("ping_number", 1))
    if not event_id or not work_key or not role or not attempt_id \
            or action not in ("ping", "escalate") \
            or kind not in ("ack", "heartbeat") \
            or fence is None or fence < 1 or deadline is None \
            or ping_number is None or ping_number < 1:
        return None, {"result": "lead_ping_malformed", "send": False,
                      "ack_rearmed": False, "network_requests": 0,
                      "event_id": event_id or None, "role": role or None,
                      "work_key": work_key or None,
                      "reason": "ping needs event_id, work_key, role, "
                                "attempt_id, fence>=1, deadline and "
                                "ping_number>=1"}
    if action == "ping" and ping_number > MAX_AUTO_PINGS:
        return None, {"result": "lead_ping_budget_exhausted",
                      "send": False, "ack_rearmed": False,
                      "network_requests": 0, "event_id": event_id,
                      "role": role, "work_key": work_key,
                      "fence": fence, "deadline_epoch": deadline,
                      "ping_number": ping_number,
                      "next_action": "escalate_lead_if_silent",
                      "reason": f"auto-ping budget is {MAX_AUTO_PINGS}; "
                                "escalate instead of pinging again"}
    normalized = {"event_id": event_id, "work_key": work_key,
                  "role": role, "attempt_id": attempt_id,
                  "action": action, "kind": kind, "fence": fence,
                  "deadline_epoch": deadline,
                  "ping_number": ping_number,
                  "issue": ping.get("issue")}
    normalized["lead_ping_key"] = lead_ping_key(
        event_id, work_key, fence, deadline, ping_number, action)
    return normalized, None


def _lead_ping_steps_view(record):
    steps = record.get("steps") if isinstance(record, dict) else None
    if not isinstance(steps, dict):
        steps = {}
    completed = [step for step in LEAD_PING_STEPS
                 if isinstance(steps.get(step), dict)
                 and steps[step].get("status") == "completed"]
    remaining = [step for step in LEAD_PING_STEPS
                 if step not in completed]
    return completed, remaining


def _lead_ping_winner(record):
    return {"event_id": record.get("event_id"),
            "work_key": record.get("work_key"),
            "role": record.get("role"),
            "fence": record.get("fence"),
            "deadline_epoch": record.get("deadline_epoch"),
            "ping_number": record.get("ping_number"),
            "action": record.get("action"),
            "attempt_id": record.get("attempt_id"),
            "lead_ping_key": record.get("lead_ping_key"),
            "reserved_at": record.get("reserved_at"),
            "status": record.get("status")}


def _lead_ping_ledger(state):
    """(ledger, malformed) with state containers normalized in place."""
    coord = state.get("coordinator")
    if coord is None:
        coord = {}
        state["coordinator"] = coord
    if not isinstance(coord, dict):
        coord = {}
        state["coordinator"] = coord
        return {}, True
    ledger = coord.get("lead_pings")
    if ledger is None:
        ledger = {}
        coord["lead_pings"] = ledger
        return ledger, False
    if not isinstance(ledger, dict):
        coord["lead_pings"] = {}
        return coord["lead_pings"], True
    return ledger, False


def reserve_lead_ping(state, ping, now):
    """Reserve one Lead ping idempotently; returns (decision, state).

    Pure: the input state is not mutated and no network request is
    made.  The caller persists the returned state *before* running
    the side-effect steps, under the same lock it already uses for
    watchdog state; that persisted reservation is what makes a
    parallel Lead run return ``duplicate_existing`` instead of a
    second comment/STATUS/signal/token.
    """
    state = json.loads(json.dumps(state or {})) \
        if isinstance(state, dict) else {}
    normalized, error = _normalize_lead_ping(ping)
    if error is not None:
        return error, state
    ledger, malformed = _lead_ping_ledger(state)
    base = {key: normalized[key] for key in
            ("event_id", "work_key", "role", "fence",
             "deadline_epoch", "ping_number", "action", "kind",
             "lead_ping_key")}
    if malformed:
        return ({**base, "result": "coordinator_state_malformed",
                 "field": "lead_pings", "send": False,
                 "ack_rearmed": False, "network_requests": 0,
                 "next_action": "repair_coordinator_state",
                 "next_action_at": iso(now),
                 "reason": "persisted lead_pings ledger malformed; "
                           "normalized, no ping manufactured"}, state)
    key = normalized["lead_ping_key"]
    existing = ledger.get(key)
    if isinstance(existing, dict):
        completed, remaining = _lead_ping_steps_view(existing)
        winner = _lead_ping_winner(existing)
        if not remaining:
            existing["status"] = "completed"
        if existing.get("attempt_id") == normalized["attempt_id"] \
                and remaining:
            first = remaining[0]
            return ({**base, "result": "lead_ping_resume_existing",
                     "send": False, "resume": True,
                     "duplicate_existing": True,
                     "ack_rearmed": False, "network_requests": 0,
                     "winner": winner,
                     "completed_steps": completed,
                     "remaining_steps": remaining,
                     "steps_to_execute": remaining,
                     "step_keys": {step: f"{key}:{step}"
                                   for step in remaining},
                     "verify_before_resend": {
                         "step": first, "step_key": f"{key}:{first}",
                         "reason": "crash may have landed this step "
                                   "before its completion was "
                                   "recorded; verify the existing "
                                   "comment/STATUS/signal by step "
                                   "key before re-sending"},
                     "next_action": "resume_lead_ping_steps",
                     "next_action_at": iso(now),
                     "reason": "same attempt retrying after a crash; "
                               "completed steps are never repeated"},
                    state)
        return ({**base, "result": "duplicate_existing",
                 "send": False, "duplicate_existing": True,
                 "ack_rearmed": False, "network_requests": 0,
                 "winner": winner, "completed_steps": completed,
                 "remaining_steps": remaining,
                 "next_action": "none_duplicate_existing",
                 "next_action_at": iso(now),
                 "reason": "an identical Lead ping is already "
                           "reserved/completed; no second comment, "
                           "STATUS, signal, token or fence churn"},
                state)
    if existing is not None:
        return ({**base, "result": "coordinator_state_malformed",
                 "field": "lead_pings.record", "send": False,
                 "ack_rearmed": False, "network_requests": 0,
                 "next_action": "repair_coordinator_state",
                 "next_action_at": iso(now),
                 "reason": "persisted lead ping record is not an "
                           "object; no ping manufactured"}, state)
    record = {**base, "attempt_id": normalized["attempt_id"],
              "issue": normalized.get("issue"),
              "status": "reserved", "reserved_at": iso(now),
              "reserved_at_epoch": now,
              "steps": {step: {"status": "pending",
                               "step_key": f"{key}:{step}"}
                        for step in LEAD_PING_STEPS}}
    ledger[key] = record
    if len(ledger) > MAX_INGESTED_TRACES:
        for old_key in list(ledger)[:-MAX_INGESTED_TRACES]:
            ledger.pop(old_key, None)
    return ({**base, "result": "lead_ping_reserved", "send": True,
             "duplicate_existing": False, "ack_rearmed": False,
             "network_requests": 0,
             "steps_to_execute": list(LEAD_PING_STEPS),
             "step_keys": {step: f"{key}:{step}"
                           for step in LEAD_PING_STEPS},
             "next_action": "execute_lead_ping_steps",
             "next_action_at": iso(now),
             "reason": "first reservation wins; persist state, then "
                       "run expectation/comment/status/signal steps "
                       "exactly once"}, state)


def complete_lead_ping_step(state, ping, step, now,
                            evidence_id=None, attempt_id=None):
    """Mark one reserved ping step done exactly once.

    ``ping`` is the ping dict or its lead_ping_key.  Re-completing a
    step is a ``duplicate_existing`` no-op preserving the first
    evidence; a different attempt can never complete (or hijack)
    the winner's steps.  Returns (decision, state); pure, no network.
    """
    state = json.loads(json.dumps(state or {})) \
        if isinstance(state, dict) else {}
    if isinstance(ping, str):
        key = ping
        ping_attempt = attempt_id
    else:
        normalized, error = _normalize_lead_ping(ping)
        if error is not None:
            return error, state
        key = normalized["lead_ping_key"]
        ping_attempt = attempt_id or normalized["attempt_id"]
    if step not in LEAD_PING_STEPS:
        return ({"result": "lead_ping_unknown_step", "send": False,
                 "ack_rearmed": False, "network_requests": 0,
                 "lead_ping_key": key, "step": step,
                 "reason": f"step must be one of {LEAD_PING_STEPS}"},
                state)
    ledger, malformed = _lead_ping_ledger(state)
    record = ledger.get(key)
    if malformed or not isinstance(record, dict):
        return ({"result": "lead_ping_unknown_reservation",
                 "send": False, "ack_rearmed": False,
                 "network_requests": 0, "lead_ping_key": key,
                 "step": step,
                 "reason": "no reservation for this ping; reserve "
                           "before executing side-effect steps"},
                state)
    completed, remaining = _lead_ping_steps_view(record)
    base = {"lead_ping_key": key, "step": step,
            "winner": _lead_ping_winner(record),
            "ack_rearmed": False, "network_requests": 0}
    if ping_attempt is not None \
            and record.get("attempt_id") != ping_attempt:
        return ({**base, "result": "duplicate_existing",
                 "send": False, "duplicate_existing": True,
                 "completed_steps": completed,
                 "remaining_steps": remaining,
                 "reason": "a different Lead attempt owns this "
                           "ping; it must not execute or complete "
                           "the winner's steps"}, state)
    steps = record.setdefault("steps", {})
    current = steps.get(step)
    if isinstance(current, dict) \
            and current.get("status") == "completed":
        return ({**base, "result": "duplicate_existing",
                 "send": False, "duplicate_existing": True,
                 "evidence_id": current.get("evidence_id"),
                 "completed_steps": completed,
                 "remaining_steps": remaining,
                 "reason": "step already completed; first evidence "
                           "preserved, side effect not repeated"},
                state)
    steps[step] = {"status": "completed",
                   "step_key": f"{key}:{step}",
                   "completed_at": iso(now),
                   "evidence_id": evidence_id}
    completed, remaining = _lead_ping_steps_view(record)
    record["status"] = "completed" if not remaining else "in_progress"
    return ({**base, "result": "lead_ping_step_completed",
             "send": False, "duplicate_existing": False,
             "evidence_id": evidence_id,
             "completed_steps": completed,
             "remaining_steps": remaining,
             "status": record["status"],
             "next_action": "execute_lead_ping_steps" if remaining
             else "none",
             "next_action_at": iso(now)}, state)


def lead_ping_decision(expectations, state, ping, now):
    """Validate a Lead ping against the expectation, then reserve it.

    Returns (decision, state).  Deterministic suppressions carry
    ``send: false`` and ``ack_rearmed: false``: a repeat ping after
    CLAIM/checkpoint/DONE progress, a stale/unissued fence, wrong
    role/event/work_key, or a deadline already renewed past never
    re-arms ACK and never duplicates ping/escalate.  Pure logic,
    ``network_requests`` is 0.
    """
    normalized, error = _normalize_lead_ping(ping)
    if error is not None:
        return error, (json.loads(json.dumps(state or {}))
                       if isinstance(state, dict) else {})
    base = {key: normalized[key] for key in
            ("event_id", "work_key", "role", "fence",
             "deadline_epoch", "ping_number", "action", "kind",
             "lead_ping_key")}
    base.update({"send": False, "ack_rearmed": False,
                 "network_requests": 0, "next_action_at": iso(now)})

    def suppressed(result, reason, next_action="none"):
        return ({**base, "result": result, "next_action": next_action,
                 "reason": reason},
                json.loads(json.dumps(state or {}))
                if isinstance(state, dict) else {})

    siblings = [e for e in (expectations or [])
                if isinstance(e, dict)
                and e.get("event_id") == normalized["event_id"]]
    if not siblings:
        return suppressed("lead_ping_wrong_event",
                          "no expectation for this event_id; ping "
                          "rejected, nothing re-armed")
    targets = [e for e in siblings
               if e.get("role") == normalized["role"]]
    if not targets:
        return suppressed("lead_ping_wrong_role",
                          "ping role does not match expectation role")
    if any(e.get("work_key") and e.get("work_key")
           != normalized["work_key"] for e in targets):
        return suppressed("lead_ping_wrong_work_key",
                          "ping work_key does not match the active "
                          "assignment work_key")
    exp_fence = max(_parse_epoch(e.get("fence", 1)) or 1
                    for e in targets)
    if normalized["fence"] < exp_fence:
        return suppressed("lead_ping_stale_fence",
                          "ping fence is fenced off; the new "
                          "generation owns the lease",
                          "lead_takeover_with_new_fence")
    if normalized["fence"] > exp_fence:
        return suppressed("lead_ping_unissued_fence",
                          "ping fence was never issued")
    states = {str(e.get("state", "assigned")).lower() for e in targets}
    if states & (TERMINAL_STATES | {"blocked", "needs-help",
                                     "handoff"}):
        return suppressed("lead_ping_suppressed_closed",
                          "DONE/BLOCKED/handoff already closed this "
                          "event; no ping, no ACK re-arm")
    if normalized["kind"] == "ack" \
            and any(_has_progress(e) for e in targets):
        return suppressed("lead_ping_suppressed_progress",
                          "CLAIM/checkpoint/DONE progress already "
                          "satisfied ACK; repeat ping suppressed, "
                          "ACK never re-armed",
                          "await_heartbeat_lease")
    kind_targets = [e for e in targets
                    if str(e.get("kind", "")).lower()
                    == normalized["kind"]] or targets
    deadlines = [_expectation_deadline(e)[1] for e in kind_targets]
    deadlines = [d for d in deadlines if d is not None]
    if deadlines and normalized["deadline_epoch"] < min(deadlines):
        return suppressed("lead_ping_suppressed_stale_deadline",
                          "real progress renewed the lease past this "
                          "ping deadline; ping suppressed, ACK never "
                          "re-armed", "auto_ping_if_silent")
    if deadlines and normalized["deadline_epoch"] not in deadlines:
        return suppressed("lead_ping_deadline_mismatch",
                          "ping deadline matches no live expectation "
                          "deadline; rejected deterministically")
    return reserve_lead_ping(state, ping, now)


def trace_from_comment(comment, comment_id=None, created_at=None):
    """Structured trace from a worker comment, or None.

    Recognizes the canonical role marker plus CLAIM (including the
    short ``ACK + CLAIM`` form), ACK, HEARTBEAT, CHECKPOINT, PR,
    BLOCKED and DONE, with ``event_id`` (and optional ``fence``)
    extracted from the body.  Lead comments and unmarked text are
    never worker traces, so a Lead ping mentioning CLAIM cannot
    satisfy its own expectation.  Feed the result to
    ``ingest_traces`` before any alert/ping decision; a short
    heartbeat still fails the CG-1 schema there and extends
    nothing, while a short CLAIM satisfies ACK and renews the
    heartbeat lease from its timestamp.
    """
    if isinstance(comment, dict):
        body = str(comment.get("body") or "")
        comment_id = comment_id or comment.get("id") \
            or comment.get("comment_id")
        created_at = created_at or comment.get("created_at") \
            or comment.get("timestamp_epoch") \
            or comment.get("timestamp")
    else:
        body = str(comment or "")
    match = re.match(r"\s*\[([^\]]+)\]\s+(.*)", body, re.DOTALL)
    if not match or match.group(1) not in ROLE_MARKERS:
        return None
    head = match.group(2).splitlines()[0] if match.group(2) else ""
    upper = head.upper()
    kind = None
    for token, candidate in (("ACK + CLAIM", "claim"),
                             ("ACK+CLAIM", "claim"),
                             ("CLAIM", "claim"),
                             ("HEARTBEAT", "heartbeat"),
                             ("CHECKPOINT", "checkpoint"),
                             ("BLOCKED", "blocked"),
                             ("DONE", "done"),
                             ("PR", "pr"),
                             ("ACK", "ack")):
        if token in upper:
            kind = candidate
            break
    event = re.search(
        r"event_id\s*[:=]?\s*`?"
        r"([A-Za-z0-9](?:[A-Za-z0-9._:-]*[A-Za-z0-9_-])?)",
                      body)
    if kind is None or event is None:
        return None
    trace = {"id": str(comment_id) if comment_id is not None else None,
             "event_id": event.group(1),
             "role": ROLE_MARKERS[match.group(1)],
             "kind": kind, "body": body, "source": "comment"}
    ts = _parse_epoch(created_at)
    if ts is not None:
        trace["timestamp_epoch"] = ts
    fence = re.search(r"fence\s*[:=]\s*(\d+)", body)
    if fence:
        trace["fence"] = int(fence.group(1))
        trace["generation"] = int(fence.group(1))
    else:
        generation = re.search(r"generation\s*[:=]\s*(\d+)", body)
        if generation:
            trace["fence"] = int(generation.group(1))
            trace["generation"] = int(generation.group(1))
    return trace


def coordinator_step(expectations, state, now, traces=None):
    """CG-5 coordinator: auto-ping at most twice, then escalate+fence.

    Returns (actions, observations, new_state, new_expectations).
    Actions are decisions for the caller to send (``auto_ping`` to the
    worker, ``escalate_lead`` with a new takeover fence); this module
    makes no network/GitHub request.  Traces are ingested first, so
    real progress (accepted schema-valid heartbeat, checkpoint, PR/
    DONE/BLOCKED trace) resets the ping count and no ping fires,
    while CLAIM-then-silence, an empty/whitespace/rejected heartbeat,
    or a run that vanished after RECEIPT (assigned, no trace at all)
    pings deterministically: ping 1 at the deadline, ping 2 one
    ``ping_interval_s`` later, escalation one interval after ping 2.
    Ping/escalation dedupe keys are
    ``event_id:work_key:fence:deadline:ping:N`` / ``...:escalate`` in
    persisted state, so replaying this step, or a second coordinator
    racing with the first one's recorded key, never duplicates.

    After escalation the expectation is ``coordinator_awaiting_
    takeover``: polling it (even with a rejected old-fence trace)
    emits no further ping/escalation and never churns the fence,
    until a valid new-fence trace renews the lease or Lead re-arms
    it with a new deadline.  An escalate dedupe key persisted
    without the fence transition (race/crash) is completed on the
    next step without re-emitting ``escalate_lead``.  Malformed
    persisted coordinator state fails safe: a deterministic
    ``coordinator_state_malformed`` observation, no manufactured
    ping, and normalized state in the return value.
    """
    pre_observations = []
    if expectations is not None and not isinstance(expectations, list):
        pre_observations.append({
            "result": "coordinator_state_malformed",
            "field": "expectations",
            "next_action": "repair_coordinator_state",
            "next_action_at": iso(now),
            "reason": "expectations is not a list; no ping "
                      "manufactured"})
        expectations = []
    if state is not None and not isinstance(state, dict):
        pre_observations.append({
            "result": "coordinator_state_malformed", "field": "state",
            "next_action": "repair_coordinator_state",
            "next_action_at": iso(now),
            "reason": "persisted state is not an object; normalized, "
                      "no ping manufactured"})
        state = {}
    state = json.loads(json.dumps(state or {}))
    # Ingest assumes these containers; a corrupt persisted value
    # must fail safe here instead of crashing ingest_traces.
    for field, kind in (("ingested_traces", list),
                        ("late_trace_alerts", dict),
                        ("candidates", dict),
                        ("heartbeat_incidents", list)):
        if field in state and not isinstance(state[field], kind):
            pre_observations.append({
                "result": "coordinator_state_malformed",
                "field": field,
                "next_action": "repair_coordinator_state",
                "next_action_at": iso(now),
                "reason": f"persisted {field} has the wrong type; "
                          "normalized, no ping manufactured"})
            state[field] = kind()
    if traces is not None and not isinstance(traces, (list, tuple)):
        pre_observations.append({
            "result": "coordinator_state_malformed", "field": "traces",
            "next_action": "repair_coordinator_state",
            "next_action_at": iso(now),
            "reason": "traces is not a list; ignored"})
        traces = []
    expectations, observations, state = ingest_traces(
        expectations, state, traces or [], now)
    observations = pre_observations + observations

    # Validate/normalize persisted coordinator state.  Structural
    # corruption blocks every action this step (fail safe, no
    # manufactured ping); the returned state is normalized so a
    # caller that persists it resumes cleanly on the next poll.
    state_malformed = bool(pre_observations)
    coord = state.get("coordinator")
    if coord is None:
        coord = {}
        state["coordinator"] = coord
    elif not isinstance(coord, dict):
        observations.append({
            "result": "coordinator_state_malformed",
            "field": "coordinator",
            "next_action": "repair_coordinator_state",
            "next_action_at": iso(now),
            "reason": "persisted coordinator is not an object; "
                      "normalized, no ping manufactured"})
        coord = {}
        state["coordinator"] = coord
        state_malformed = True
    sent = coord.get("sent")
    if sent is None:
        sent = []
        coord["sent"] = sent
    elif not isinstance(sent, list) \
            or any(not isinstance(item, str) for item in sent):
        observations.append({
            "result": "coordinator_state_malformed", "field": "sent",
            "next_action": "repair_coordinator_state",
            "next_action_at": iso(now),
            "reason": "persisted coordinator sent is not a list of "
                      "dedupe keys; normalized, no ping manufactured"})
        sent = [item for item in sent if isinstance(item, str)] \
            if isinstance(sent, list) else []
        coord["sent"] = sent
        state_malformed = True
    sent = list(dict.fromkeys(sent))
    coord["sent"] = sent
    sent_set = set(sent)
    ping_records = coord.get("pings")
    if ping_records is None:
        ping_records = {}
        coord["pings"] = ping_records
    elif not isinstance(ping_records, dict):
        observations.append({
            "result": "coordinator_state_malformed", "field": "pings",
            "next_action": "repair_coordinator_state",
            "next_action_at": iso(now),
            "reason": "persisted coordinator pings is not an object; "
                      "normalized, no ping manufactured"})
        ping_records = {}
        coord["pings"] = ping_records
        state_malformed = True
    lead_pings = coord.get("lead_pings")
    if lead_pings is None:
        lead_pings = {}
        coord["lead_pings"] = lead_pings
    elif not isinstance(lead_pings, dict):
        observations.append({
            "result": "coordinator_state_malformed",
            "field": "lead_pings",
            "next_action": "repair_coordinator_state",
            "next_action_at": iso(now),
            "reason": "persisted lead ping ledger is not an "
                      "object; normalized, no ping manufactured"})
        lead_pings = {}
        coord["lead_pings"] = lead_pings
        state_malformed = True
    actions = []

    def complete_escalation(exp, fence, deadline, key):
        """Fence off the old generation; wait for Lead takeover."""
        new_fence = fence + 1
        exp["fence"] = new_fence
        # Always stamp this escalation: a resumed expectation may
        # escalate again (cycle >= 2), and the renewed check below
        # must compare traces/deadlines against the most recent
        # escalation, never a stale first-cycle stamp.
        exp["coordinator_escalated_at"] = iso(now)
        exp["coordinator_escalated_deadline_epoch"] = deadline
        exp["coordinator_awaiting_takeover"] = True
        exp["takeover_eligible"] = True
        ping_records.pop(key, None)
        return new_fence

    for exp in expectations:
        if not isinstance(exp, dict) or not exp.get("event_id") \
                or not exp.get("role"):
            observations.append({"result": "coordinator_malformed",
                                 "reason": "expectation missing "
                                           "event_id/role; skipped"})
            continue
        event_id = str(exp["event_id"])
        role = str(exp["role"])
        work_key = str(exp.get("work_key") or exp.get("kind")
                       or "heartbeat")
        fence = _parse_epoch(exp.get("fence", 1)) or 1
        key = f"{event_id}:{work_key}:{fence}"
        base = {"event_id": event_id, "role": role,
                "issue": exp.get("issue"), "work_key": work_key,
                "fence": fence}
        state_name = str(exp.get("state", "assigned")).lower()
        if state_name in TERMINAL_STATES or state_name in {
                "blocked", "needs-help", "handoff"}:
            ping_records.pop(key, None)
            observations.append({**base, "result": "coordinator_closed",
                                 "state": state_name,
                                 "next_action": "none",
                                 "reason": "terminal/blocked/handoff "
                                           "closes the coordinator"})
            continue
        if str(exp.get("kind", "")).lower() == "ack" \
                and _has_progress(exp) and any(
                    isinstance(other, dict) and other is not exp
                    and other.get("event_id") == event_id
                    and str(other.get("kind", "")).lower() != "ack"
                    for other in expectations):
            # Only when a sibling (heartbeat) expectation carries the
            # lease: a lone ack expectation claimed-then-silent is the
            # CG-5 lease itself and still pings/escalates.
            # CLAIM/checkpoint/DONE already satisfied ACK; silence from
            # here is the heartbeat expectation's lease, not pickup.
            ping_records.pop(key, None)
            observations.append({**base,
                                 "result": "coordinator_ack_satisfied",
                                 "state": state_name,
                                 "next_action": "await_heartbeat_lease",
                                 "reason": "ack satisfied by ingested "
                                           "progress trace; no ping"})
            continue
        last_trace, deadline = _expectation_deadline(exp)
        if last_trace is None or deadline is None:
            observations.append({**base,
                                 "result": "coordinator_malformed",
                                 "reason": "deadline malformed; no ping "
                                           "manufactured"})
            continue
        # Escalated expectations wait for takeover: no ping, no
        # re-escalation, no fence churn while the old (expired)
        # deadline stands.  A valid new-fence trace renews the
        # lease (new last_trace/deadline) and a Lead re-arm sets a
        # new deadline; either resumes the normal ping cycle.
        awaiting = exp.get("coordinator_awaiting_takeover")
        if awaiting is None:
            # Expectations escalated before the awaiting flag
            # existed carry takeover_eligible + escalated_at.
            awaiting = bool(exp.get("takeover_eligible")
                            and exp.get("coordinator_escalated_at"))
        if awaiting:
            escalated_at = _parse_epoch(
                exp.get("coordinator_escalated_at"))
            escalated_deadline = _parse_epoch(
                exp.get("coordinator_escalated_deadline_epoch"))
            renewed = now <= deadline or (
                escalated_deadline is not None
                and deadline != escalated_deadline) or (
                escalated_at is not None
                and last_trace > escalated_at) or (
                escalated_deadline is None
                and escalated_at is not None
                and deadline > escalated_at)
            if not renewed:
                observations.append({
                    **base, "result": "coordinator_awaiting_takeover",
                    "takeover_eligible": True,
                    "escalated_at": exp.get(
                        "coordinator_escalated_at"),
                    "deadline_at": iso(deadline),
                    "next_action": "lead_takeover_with_new_fence",
                    "next_action_at": iso(escalated_at or now),
                    "reason": "already escalated to Lead; no further "
                              "auto-ping/escalation until a valid "
                              "new-fence trace or Lead re-arm with "
                              "a new deadline"})
                continue
            exp["coordinator_awaiting_takeover"] = False
            exp["takeover_eligible"] = False
            exp["coordinator_resumed_at"] = iso(now)
            # Clear the escalation stamps on resume so a later
            # cycle cannot be judged renewed by this cycle's
            # trace/re-arm; the next escalation stamps its own.
            exp.pop("coordinator_escalated_at", None)
            exp.pop("coordinator_escalated_deadline_epoch", None)
        if state_malformed:
            observations.append({
                **base, "result": "coordinator_state_malformed",
                "next_action": "repair_coordinator_state",
                "next_action_at": iso(now),
                "reason": "persisted coordinator state malformed; "
                          "normalized in returned state, no ping "
                          "manufactured this step"})
            continue
        interval = _parse_epoch(exp.get("ping_interval_s",
                                        DEFAULT_PING_INTERVAL_S))
        if not interval or interval <= 0:
            interval = DEFAULT_PING_INTERVAL_S
        max_pings = _parse_epoch(exp.get("max_auto_pings",
                                         MAX_AUTO_PINGS))
        max_pings = max(0, min(MAX_AUTO_PINGS,
                               max_pings if max_pings is not None
                               else MAX_AUTO_PINGS))
        record = ping_records.get(key)
        if record is not None and not isinstance(record, dict):
            observations.append({
                **base, "result": "coordinator_state_malformed",
                "field": "pings.record",
                "next_action": "repair_coordinator_state",
                "next_action_at": iso(now),
                "reason": "persisted ping record is not an object; "
                          "reset in returned state, no ping "
                          "manufactured this step"})
            ping_records[key] = {"deadline_epoch": deadline,
                                 "ping_count": 0,
                                 "last_ping_epoch": None}
            continue
        if isinstance(record, dict):
            record_deadline = _parse_epoch(
                record.get("deadline_epoch"))
            ping_count_raw = record.get("ping_count", 0)
            ping_count = _parse_epoch(ping_count_raw)
            last_ping_raw = record.get("last_ping_epoch")
            last_ping = _parse_epoch(last_ping_raw)
            record_malformed = (
                ("deadline_epoch" in record
                 and record_deadline is None)
                or ping_count is None
                or ping_count < 0 or ping_count > MAX_AUTO_PINGS
                or (last_ping_raw is not None and last_ping is None))
            if record_malformed:
                observations.append({
                    **base, "result": "coordinator_state_malformed",
                    "field": "pings.record",
                    "next_action": "repair_coordinator_state",
                    "next_action_at": iso(now),
                    "reason": "persisted ping record fields "
                              "malformed; reset in returned state, "
                              "no ping manufactured this step"})
                ping_records[key] = {"deadline_epoch": deadline,
                                     "ping_count": 0,
                                     "last_ping_epoch": None}
                continue
            record = {"deadline_epoch": record_deadline,
                      "ping_count": ping_count,
                      "last_ping_epoch": last_ping}
            ping_records[key] = record
        if not isinstance(record, dict) \
                or record.get("deadline_epoch") != deadline:
            record = {"deadline_epoch": deadline, "ping_count": 0,
                      "last_ping_epoch": None}
            ping_records[key] = record
        if now <= deadline:
            if record["ping_count"]:
                # Real progress renewed the lease after a ping.
                record["ping_count"] = 0
                record["last_ping_epoch"] = None
            observations.append({**base,
                                 "result": "coordinator_within_deadline",
                                 "deadline_at": iso(deadline),
                                 "next_action": "auto_ping_if_silent",
                                 "next_action_at": iso(deadline)})
            continue
        ping_count = int(record.get("ping_count") or 0)
        last_ping = record.get("last_ping_epoch")
        if ping_count < max_pings:
            due_at = deadline if ping_count == 0 else \
                int(last_ping or deadline) + interval
            if now < due_at:
                observations.append({
                    **base, "result": "coordinator_waiting_next_ping",
                    "ping_count": ping_count,
                    "next_action": f"auto_ping_{ping_count + 1}",
                    "next_action_at": iso(due_at)})
                continue
            ping_number = ping_count + 1
            dedupe_key = f"{key}:{deadline}:ping:{ping_number}"
            ledger_existing = lead_pings.get(dedupe_key)
            if dedupe_key in sent_set \
                    or isinstance(ledger_existing, dict):
                record["ping_count"] = ping_number
                if last_ping is None:
                    record["last_ping_epoch"] = now
                observations.append({
                    **base, "result": "auto_ping_deduplicated",
                    "duplicate_existing": True,
                    "ack_rearmed": False,
                    "winner": _lead_ping_winner(ledger_existing)
                    if isinstance(ledger_existing, dict) else None,
                    "ping_number": ping_number,
                    "dedupe_key": dedupe_key,
                    "lead_ping_key": dedupe_key,
                    "next_action": "escalate_lead_if_silent"
                    if ping_number >= max_pings else
                    f"auto_ping_{ping_number + 1}",
                    "next_action_at": iso(now + interval),
                    "reason": "ping already recorded by a racing "
                              "coordinator; not sent twice"})
                continue
            sent.append(dedupe_key)
            sent_set.add(dedupe_key)
            record["ping_count"] = ping_number
            record["last_ping_epoch"] = now
            lead_pings[dedupe_key] = {
                **base, "action": "ping",
                "kind": str(exp.get("kind", "heartbeat")).lower(),
                "deadline_epoch": deadline,
                "ping_number": ping_number,
                "lead_ping_key": dedupe_key,
                "attempt_id": f"coordinator:{dedupe_key}",
                "status": "reserved", "reserved_at": iso(now),
                "reserved_at_epoch": now,
                "steps": {step: {"status": "pending",
                                 "step_key": f"{dedupe_key}:{step}"}
                          for step in LEAD_PING_STEPS}}
            action = {**base, "action": "auto_ping",
                      "ping_number": ping_number,
                      "max_auto_pings": max_pings,
                      "dedupe_key": dedupe_key,
                      "lead_ping_key": dedupe_key,
                      "ack_rearmed": False,
                      "steps_to_execute": list(LEAD_PING_STEPS),
                      "step_keys": {step: f"{dedupe_key}:{step}"
                                    for step in LEAD_PING_STEPS},
                      "deadline_at": iso(deadline),
                      "last_trace_at": iso(last_trace),
                      "age_s": now - last_trace,
                      "ping_at": iso(now),
                      "next_action": "escalate_lead_if_silent"
                      if ping_number >= max_pings else
                      f"auto_ping_{ping_number + 1}",
                      "next_action_at": iso(now + interval),
                      "network_requests": 0,
                      "reason": "no real progress past deadline; "
                                "direct worker ping"}
            actions.append(action)
            observations.append({**action, "result": "auto_ping_sent"})
            continue
        # Ping budget exhausted: escalate once per fence after the
        # final interval, issuing a new fence for takeover.
        escalate_due = int(last_ping or deadline) + interval
        if now < escalate_due:
            observations.append({
                **base, "result": "coordinator_waiting_escalation",
                "ping_count": ping_count,
                "next_action": "escalate_lead_if_silent",
                "next_action_at": iso(escalate_due)})
            continue
        dedupe_key = f"{key}:{deadline}:escalate"
        ledger_existing = lead_pings.get(dedupe_key)
        if dedupe_key in sent_set \
                or isinstance(ledger_existing, dict):
            # The escalation was recorded but this expectation was
            # never fenced (racing coordinators, or a crash between
            # persisting state and expectations): complete the
            # transition without re-emitting escalate_lead, so
            # takeover becomes eligible instead of deduplicating
            # forever at the old fence.
            new_fence = complete_escalation(exp, fence, deadline, key)
            observations.append({
                **base, "result": "escalation_deduplicated",
                "duplicate_existing": True, "ack_rearmed": False,
                "winner": _lead_ping_winner(ledger_existing)
                if isinstance(ledger_existing, dict) else None,
                "ping_count": ping_count, "dedupe_key": dedupe_key,
                "lead_ping_key": dedupe_key,
                "new_fence": new_fence, "takeover_eligible": True,
                "recovered_transition": True,
                "next_action": "lead_takeover_with_new_fence",
                "next_action_at": iso(now),
                "reason": "escalation already recorded; fence "
                          "transition completed without re-sending, "
                          "awaiting Lead takeover"})
            continue
        sent.append(dedupe_key)
        sent_set.add(dedupe_key)
        lead_pings[dedupe_key] = {
            **base, "action": "escalate",
            "kind": str(exp.get("kind", "heartbeat")).lower(),
            "deadline_epoch": deadline,
            "ping_number": ping_count,
            "lead_ping_key": dedupe_key,
            "attempt_id": f"coordinator:{dedupe_key}",
            "status": "reserved", "reserved_at": iso(now),
            "reserved_at_epoch": now,
            "steps": {step: {"status": "pending",
                             "step_key": f"{dedupe_key}:{step}"}
                      for step in LEAD_PING_STEPS}}
        new_fence = complete_escalation(exp, fence, deadline, key)
        action = {**base, "action": "escalate_lead",
                  "ping_count": ping_count,
                  "max_auto_pings": max_pings,
                  "dedupe_key": dedupe_key,
                  "lead_ping_key": dedupe_key,
                  "ack_rearmed": False,
                  "steps_to_execute": list(LEAD_PING_STEPS),
                  "step_keys": {step: f"{dedupe_key}:{step}"
                                for step in LEAD_PING_STEPS},
                  "deadline_at": iso(deadline),
                  "last_trace_at": iso(last_trace),
                  "age_s": now - last_trace,
                  "escalated_at": iso(now),
                  "new_fence": new_fence,
                  "takeover_eligible": True,
                  "incident_kind": "coordinator_pings_exhausted",
                  "next_action": "lead_takeover_with_new_fence",
                  "next_action_at": iso(now),
                  "network_requests": 0,
                  "reason": f"{ping_count} auto-pings without real "
                            "progress; old fence fenced off, Lead "
                            "takeover/escalation required"}
        actions.append(action)
        observations.append({**action, "result": "escalated_to_lead"})
    coord["sent"] = sent[-MAX_INGESTED_TRACES:]
    if len(lead_pings) > MAX_INGESTED_TRACES:
        for old_key in list(lead_pings)[:-MAX_INGESTED_TRACES]:
            lead_pings.pop(old_key, None)
    state["updated_at"] = iso(now)
    return actions, observations, state, expectations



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
    } for i in range(items)]
    heartbeat = {"id": "hb", "event_id": "bench-0", "role": "platform",
                 "kind": "heartbeat", "timestamp_epoch": now - 10,
                 "fields": {"event_id": "bench-0", "progress": "tests pass",
                            "target_files": ["tools/lead_automation/watchdog.py"],
                            "current_step": "benchmark",
                            "evidence": "local", "next_step": "done",
                            "next_checkpoint_at": now + 300,
                            "blocker": "none"}}
    samples = []
    for _ in range(max(1, rounds)):
        started = time.perf_counter()
        evaluate_with_expectations(expectations, {}, {}, now, traces=traces)
        validate_heartbeat(heartbeat)
        coordinator_step(expectations, {}, now + 600)
        lead_ping_decision(
            expectations, {},
            {"event_id": "bench-0", "work_key": "bench:v1",
             "role": "platform", "kind": "ack", "fence": 1,
             "deadline_epoch": now + 90, "ping_number": 1,
             "attempt_id": "bench"}, now)
        samples.append((time.perf_counter() - started) * 1000)
    samples.sort()
    return {"items": items, "rounds": rounds,
            "median_overhead_ms": round(samples[len(samples) // 2], 3),
            "max_overhead_ms": round(samples[-1], 3),
            "heartbeat_validation": "included",
            "coordinator": "included",
            "lead_ping_idempotency": "included",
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
    # CG-1: one-line heartbeat rejected, lease unchanged, incident kept.
    hb_exp = {**exp, "kind": "heartbeat", "state": "working",
              "progress_rank": 2}
    exps4, obs4, state4 = ingest_traces(
        [hb_exp], {}, [{"id": "hb1", "event_id": "e1", "role": "platform",
                        "kind": "heartbeat", "timestamp_epoch": now - 10,
                        "body": "still working"}], now)
    assert exps4[0]["last_trace_epoch"] == now - 300, obs4
    assert state4["heartbeat_incidents"], state4
    # CG-2: claim-only silence past threshold is an open incident.
    gate = continuation_gate(
        [{**exp, "state": "claimed", "progress_rank": 1}], now)
    assert gate and gate[0]["kind"] == \
        "continuation_claim_only_silence", gate
    # CG-5: claim-then-silence pings twice, then escalates + fences.
    cg5_exp = {**exp, "state": "claimed", "progress_rank": 1,
               "work_key": "platform:cg5:v1", "fence": 1}
    acts, _, cg5_state, cg5_exps = coordinator_step(
        [cg5_exp], {}, now)
    assert [a["ping_number"] for a in acts] == [1], acts
    acts, _, cg5_state, cg5_exps = coordinator_step(
        cg5_exps, cg5_state, now + DEFAULT_PING_INTERVAL_S)
    assert [a["ping_number"] for a in acts] == [2], acts
    acts, _, cg5_state, cg5_exps = coordinator_step(
        cg5_exps, cg5_state, now + 2 * DEFAULT_PING_INTERVAL_S)
    assert acts and acts[0]["action"] == "escalate_lead", acts
    assert cg5_exps[0]["fence"] == 2, cg5_exps
    # Lead-ping idempotency: parallel runs, one send + duplicate.
    ping = {"event_id": "e1", "work_key": "platform:cg5:v1",
            "role": "platform", "kind": "heartbeat", "fence": 1,
            "deadline_epoch": now - 180, "ping_number": 1,
            "attempt_id": "lead-a"}
    first, ping_state = reserve_lead_ping({}, ping, now)
    second, ping_state = reserve_lead_ping(
        ping_state, {**ping, "attempt_id": "lead-b"}, now)
    assert first["send"] is True, first
    assert second["result"] == "duplicate_existing", second
    assert second["send"] is False and not second["ack_rearmed"]
    # Alert enforcement: stale snapshot rejected whole; fresh
    # overdue alert is report_to_hao with generation in the key and
    # enters the pending queue; +900s silence escalates once.
    stale_alerts, stale_obs, _, _ = evaluate_with_expectations(
        [exp], {}, {}, now, checked_at_epoch=now - 181, seq=5,
        current_seq=5)
    assert not stale_alerts, stale_obs
    assert stale_obs[0]["result"] == "stale_replay_rejected", stale_obs
    _, _, ae_state, _ = evaluate_with_expectations(
        [exp], {}, {}, now, checked_at_epoch=now, seq=5, current_seq=5)
    ae_alerts, _, ae_state, _ = evaluate_with_expectations(
        [exp], ae_state, {}, now + 60, checked_at_epoch=now + 60,
        seq=5, current_seq=5)
    assert len(ae_alerts) == 1, ae_alerts
    assert ae_alerts[0]["report_to_hao"] is True, ae_alerts
    assert ae_alerts[0]["alert_key"].endswith(":f1"), ae_alerts
    assert ae_state["pending_alerts"], ae_state
    esc_alerts, _, ae_state, _ = evaluate_with_expectations(
        [exp], ae_state, {}, now + 60 + ESCALATE_EVERY_S,
        checked_at_epoch=now + 60 + ESCALATE_EVERY_S, seq=5,
        current_seq=5)
    assert len(esc_alerts) == 1, esc_alerts
    assert esc_alerts[0]["result"] == "alert_escalation", esc_alerts
    # G1: candidate two-confirmation is generation-scoped; the
    # first poll of generation 2 never borrows generation 1's
    # confirmation for the same event/kind/deadline.
    gen_exp = {**exp, "fence": 1}
    _, _, gen_state, _ = evaluate_with_expectations(
        [gen_exp], {}, {}, now)
    assert list(gen_state["candidates"]) == [
        f"e1:ack:f1"], gen_state
    gen_alerts, gen_obs, gen_state, _ = evaluate_with_expectations(
        [{**exp, "fence": 2}], gen_state, {}, now + 60)
    assert not gen_alerts, gen_obs
    assert gen_obs[-1]["result"] == \
        "candidate_first_confirmation", gen_obs
    gen_alerts, _, _, _ = evaluate_with_expectations(
        [{**exp, "fence": 2}], gen_state, {}, now + 120)
    assert len(gen_alerts) == 1, gen_alerts
    # G2: corrupt persisted state fails closed with a
    # machine-readable malformed alert, never a traceback or a
    # silent no-alert pass, and the state is returned untouched.
    for corrupt in ({"alerted": [{"x": 1}]}, {"alerted": [123]},
                    {"candidates": {"e1:ack": "junk"}},
                    {"candidates": "junk"}):
        bad_alerts, bad_obs, bad_state, _ = \
            evaluate_with_expectations([exp], corrupt, {}, now)
        assert bad_obs[0]["result"] == \
            "persisted_state_malformed", bad_obs
        assert bad_alerts and bad_alerts[0]["report_to_hao"]
        assert bad_state == corrupt, bad_state
    # Short ACK+CLAIM comment parses to a claim trace.
    short = trace_from_comment(
        "[Dev-Platform] ACK + CLAIM #141 — event_id e1",
        comment_id="c9", created_at=now - 240)
    assert short and short["kind"] == "claim", short
    return {"source": "lead_watchdog_p1_dry_run", "ok": True,
            "cases": ["trace_within_deadline_no_alert",
                      "amendment_after_claim_no_rearm",
                      "missing_trace_alert_second_poll",
                      "heartbeat_schema_rejected_no_extend",
                      "continuation_claim_only_silence",
                      "coordinator_ping_ping_escalate_fence",
                      "lead_ping_parallel_duplicate_existing",
                      "alert_enforcement_stale_replay_rejected",
                      "alert_enforcement_report_to_hao_pending",
                      "alert_enforcement_escalation_900s",
                      "candidate_generation_scoped_g1",
                      "corrupt_persisted_state_fail_closed_g2",
                      "short_ack_claim_trace_parse"],
            "benchmark": benchmark(items=10, rounds=10)}


def _validate_trace_fields(trace):
    """Strict field types for one structured trace element.

    Field-level malformed input (QA FAIL PR #271 exact-head ac3269f)
    must raise ValueError so the caller gates the coordinator
    fail-closed, instead of crashing in ``ingest_traces`` (an
    ``event_id`` list/dict is unhashable in ``by_event.get``) or
    failing open into a manufactured ping.  Only fields that are
    present are checked; a missing field keeps the existing
    ingest-time observation (wrong event/kind, no id, ...).
    """
    for field in ("event_id", "role", "kind"):
        if field in trace:
            value = trace[field]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(
                    f"traces element {field} must be a non-empty string")
    for field in ("id", "comment_id", "bell_id", "trace_id"):
        if field in trace and trace[field] is not None:
            value = trace[field]
            if isinstance(value, bool) or not isinstance(value, (int, str)) \
                    or (isinstance(value, str) and not value.strip()):
                raise ValueError(
                    f"traces element {field} must be an int or "
                    "non-empty string")
    for field in ("timestamp_epoch", "timestamp", "created_at"):
        if field in trace and trace[field] is not None:
            value = trace[field]
            if isinstance(value, bool) \
                    or not isinstance(value, (int, float, str)) \
                    or (isinstance(value, float)
                        and not math.isfinite(value)) \
                    or _parse_epoch(value) is None \
                    or not 0 <= _parse_epoch(value) <= 4102444800:
                raise ValueError(
                    f"traces element {field} must be a finite epoch "
                    "number or parseable timestamp string")
    for field in ("fence", "generation"):
        if field in trace and trace[field] is not None:
            value = trace[field]
            if isinstance(value, bool) or not isinstance(value, int) \
                    or value < 1:
                raise ValueError(
                    f"traces element {field} must be a positive int")
    for field in ("body", "content", "text"):
        if field in trace and trace[field] is not None \
                and not isinstance(trace[field], str):
            raise ValueError(f"traces element {field} must be a string")
    if "fields" in trace and trace["fields"] is not None \
            and not isinstance(trace["fields"], dict):
        raise ValueError("traces element fields must be an object")


def traces_from_payload(raw):
    """Structured traces from a traces-file payload.

    Accepts a bare list, ``{"traces": [...]}``, and/or raw GitHub
    ``issue_comments`` / ``pr_comments`` lists, which are converted
    with ``trace_from_comment`` (Lead/unmarked comments yield no
    trace) and tagged with their source so duplicate CLAIM/DONE
    delivery across Issue+PR dedupes in ``ingest_traces`` by comment
    id. Malformed shapes raise ValueError; the caller fails safe and
    still evaluates without traces.
    """
    if isinstance(raw, list):
        traces = list(raw)
        raw = {}
    elif isinstance(raw, dict):
        traces = raw.get("traces", [])
        if not isinstance(traces, list):
            raise ValueError("traces must be a list")
        traces = list(traces)
    else:
        raise ValueError("traces payload must be a list or object")
    # Element-level strictness (QA FAIL PR #271 re-verdict): a
    # non-object trace/comment element is malformed input, not a
    # silently-skipped trace.  The newest CLAIM/HEARTBEAT may be
    # hiding in the unreadable element, so the caller must gate
    # the coordinator (trace_file_malformed +
    # coordinator_skipped_stale_or_malformed) instead of
    # manufacturing an auto_ping/escalate from that blind spot.
    for trace in traces:
        if not isinstance(trace, dict):
            raise ValueError("traces element must be an object")
        # Field-level strictness (QA FAIL PR #271 exact-head
        # ac3269f): an object element whose event_id/role/kind/id/
        # timestamp/fence fields are the wrong type is the same
        # blind spot -- it crashed ingest_traces with an unhashable
        # event_id instead of gating.  Validate before any ingest.
        _validate_trace_fields(trace)
    for key, source in (("issue_comments", "issue"),
                        ("pr_comments", "pr")):
        comments = raw.get(key, [])
        if not isinstance(comments, list):
            raise ValueError(f"{key} must be a list")
        for comment in comments:
            if not isinstance(comment, dict):
                raise ValueError(f"{key} element must be an object")
            body = comment.get("body")
            if body is not None and not isinstance(body, str):
                raise ValueError(f"{key} element body must be a string")
            # Same field-level strictness for the comment fields
            # trace_from_comment consumes (id / created_at): a
            # list/dict/bool id or unparseable timestamp must gate,
            # not silently dedupe/extend on a stringified value.
            for field in ("id", "comment_id"):
                if field in comment and comment[field] is not None:
                    value = comment[field]
                    if isinstance(value, bool) \
                            or not isinstance(value, (int, str)) \
                            or (isinstance(value, str)
                                and not value.strip()):
                        raise ValueError(
                            f"{key} element {field} must be an int or "
                            "non-empty string")
            for field in ("created_at", "timestamp_epoch", "timestamp"):
                if field in comment and comment[field] is not None:
                    value = comment[field]
                    if isinstance(value, bool) \
                            or not isinstance(value, (int, float, str)) \
                            or (isinstance(value, float)
                                and not math.isfinite(value)) \
                            or _parse_epoch(value) is None \
                            or not 0 <= _parse_epoch(value) <= 4102444800:
                        raise ValueError(
                            f"{key} element {field} must be a finite "
                            "epoch number or parseable timestamp string")
            trace = trace_from_comment(comment)
            if trace is not None:
                trace["source"] = source
                traces.append(trace)
    return traces


# --- Hook trace-ingest subcommands (Issue #315) ---------------------
# The deployed Lead hook fetches inbox comments itself (ETag/304)
# and hands them to these two subcommands; this module still makes
# no GitHub request.  Both fail closed on malformed input: rc=2, a
# JSON error on stdout, and the previous --out / --pending file is
# left byte-identical, so unreadable input can never delete an
# actionable alert or clobber the last good traces file.

def _load_json_file_strict(path):
    """(data, error_name); missing/corrupt file is an error here.

    Unlike load_json_strict (cmd_check state, missing = default),
    the hook subcommands must distinguish "no input" from "empty
    input": a missing comments/pending file is malformed wiring,
    not proof that no worker traced / no alert is pending.
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except Exception as exc:
        return None, type(exc).__name__
    try:
        return json.loads(text, object_pairs_hook=_no_duplicate_keys,
                          parse_constant=_reject_constant), None
    except Exception as exc:
        return None, type(exc).__name__


def _reject_constant(value):
    raise ValueError(f"non-finite constant {value}")


def comments_payload_to_traces(raw):
    """Traces from a hook comments payload; ValueError if malformed.

    Accepts a bare comment list (GitHub comments API page),
    ``{"comments": [...]}``, and/or the ``issue_comments`` /
    ``pr_comments`` / ``traces`` shapes traces_from_payload already
    validates.  A bare list is treated as issue comments so element
    strictness (id/body/created_at types) applies identically.
    """
    if isinstance(raw, list):
        raw = {"issue_comments": raw}
    elif isinstance(raw, dict) and "comments" in raw:
        comments = raw["comments"]
        if not isinstance(comments, list):
            raise ValueError("comments must be a list")
        raw = {**raw, "issue_comments":
               list(raw.get("issue_comments") or []) + comments}
        raw.pop("comments", None)
    return traces_from_payload(raw)


def cmd_comments_to_traces(args) -> int:
    raw, error = _load_json_file_strict(args.comments_file)
    traces = None
    if error is None:
        try:
            traces = comments_payload_to_traces(raw)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
    if error is not None:
        print(json.dumps({
            "source": "lead_watchdog_comments_to_traces",
            "ok": False, "error": "comments_malformed",
            "detail": error,
            "reason": "fail-closed: previous traces file untouched, "
                      "no trace ingest manufactured from unreadable "
                      "comments"},
            ensure_ascii=True, separators=(",", ":")))
        return 2
    save_json(Path(args.out), {"traces": traces})
    print(json.dumps({
        "source": "lead_watchdog_comments_to_traces", "ok": True,
        "traces": len(traces),
        "events": sorted({t["event_id"] for t in traces}),
        "out": str(args.out)},
        ensure_ascii=True, separators=(",", ":")))
    return 0


def _pending_entries(raw):
    """(entries, shape) for a pending-alerts payload, else raise."""
    if isinstance(raw, list):
        entries, shape = raw, "list"
    elif isinstance(raw, dict) and isinstance(
            raw.get("pending_alerts"), list):
        entries, shape = raw["pending_alerts"], "pending_alerts"
    elif isinstance(raw, dict) and isinstance(raw.get("alerts"), list):
        entries, shape = raw["alerts"], "alerts"
    else:
        raise ValueError(
            "pending payload must be a list or {pending_alerts:[...]}")
    for entry in entries:
        if not isinstance(entry, dict) or not _valid_key_string(
                entry.get("alert_key")):
            raise ValueError(
                "pending element must be an object with alert_key")
        if entry.get("event_id") is not None and not _valid_key_string(
                entry.get("event_id")):
            raise ValueError("pending element event_id malformed")
    return entries, shape


def _expectation_entries(raw):
    if isinstance(raw, list):
        entries = raw
    elif isinstance(raw, dict) and isinstance(
            raw.get("expectations"), list):
        entries = raw["expectations"]
    else:
        raise ValueError(
            "expectations payload must be a list or "
            "{expectations:[...]}")
    for entry in entries:
        if not isinstance(entry, dict) or not _valid_key_string(
                entry.get("event_id")):
            raise ValueError(
                "expectation element must be an object with event_id")
    return entries


def _fresh_alert_entries(raw):
    if isinstance(raw, list):
        entries = raw
    elif isinstance(raw, dict) and isinstance(raw.get("alerts"), list):
        entries = raw["alerts"]
    elif isinstance(raw, dict) and isinstance(
            raw.get("pending_alerts"), list):
        entries = raw["pending_alerts"]
    else:
        raise ValueError(
            "fresh alerts payload must be a list or {alerts:[...]}")
    for entry in entries:
        if not isinstance(entry, dict) or not _valid_key_string(
                entry.get("alert_key")):
            raise ValueError(
                "fresh alert element must be an object with alert_key")
    return entries


_PROGRESS_TRACE_KINDS = {"claim", "checkpoint", "heartbeat", "pr",
                         "blocked", "done", "verdict"}


def _alert_deadline_epoch(entry):
    for field in ("deadline_epoch", "deadline_at_epoch", "deadline",
                  "deadline_at", "last_trace_epoch", "last_trace_at"):
        epoch = _parse_epoch(entry.get(field))
        if epoch is not None:
            return epoch
    return None


def _alert_resolved(entry, expectations_by_event, traces_by_event):
    """Why a pending/fresh alert is superseded, or None to keep it.

    Keep is the default: an alert with no event_id, no matching
    expectation/trace, or no newer progress stays pending and
    actionable.  Only a terminal expectation, a DONE/BLOCKED trace,
    or a progress trace strictly newer than the alert deadline
    prunes it.
    """
    event_id = entry.get("event_id")
    if not _valid_key_string(event_id):
        return None
    alert_generation = entry.get("generation", entry.get("fence"))

    def _trace_generation_ok(trace):
        # Generation-scoped like clear_pending_alerts: an old
        # generation trace never prunes the current generation's
        # alert.
        gen = trace.get("generation", trace.get("fence"))
        return (alert_generation is None or gen is None
                or not isinstance(gen, int)
                or gen >= alert_generation)

    for trace in traces_by_event.get(event_id, []):
        if trace.get("kind") in ("done", "blocked") \
                and _trace_generation_ok(trace):
            return f"trace_{trace['kind']}"
    for exp in expectations_by_event.get(event_id, []):
        if str(exp.get("state", "")).lower() in TERMINAL_STATES | {
                "blocked", "needs-help", "handoff"}:
            return "expectation_terminal"
    deadline = _alert_deadline_epoch(entry)
    if deadline is None:
        return None
    for trace in traces_by_event.get(event_id, []):
        ts = _parse_epoch(trace.get("timestamp_epoch")
                          or trace.get("timestamp")
                          or trace.get("created_at"))
        if (ts is not None and ts > deadline
                and trace.get("kind") in _PROGRESS_TRACE_KINDS
                and _trace_generation_ok(trace)):
            # A one-line/schema-invalid heartbeat extends nothing
            # (CG-1); it must not prune the alert it failed to
            # satisfy either.
            if trace.get("kind") == "heartbeat" and not \
                    validate_heartbeat(trace, trace_epoch=ts)[0]:
                continue
            return "newer_progress_trace"
    for exp in expectations_by_event.get(event_id, []):
        last = _parse_epoch(exp.get("last_trace_epoch"))
        if last is not None and last > deadline:
            return "expectation_trace_newer"
    return None


def prune_pending_alerts(pending, expectations, traces, fresh):
    """(kept, pruned, added) -- pure merge/prune, dedupe alert_key."""
    expectations_by_event = {}
    for exp in expectations:
        expectations_by_event.setdefault(exp["event_id"], []).append(exp)
    traces_by_event = {}
    for trace in traces:
        if _valid_key_string(trace.get("event_id")):
            traces_by_event.setdefault(trace["event_id"], []).append(trace)
    kept, pruned, seen = [], [], set()
    for entry in pending:
        if entry["alert_key"] in seen:
            pruned.append({"alert_key": entry["alert_key"],
                           "reason": "duplicate_alert_key"})
            continue
        seen.add(entry["alert_key"])
        reason = _alert_resolved(entry, expectations_by_event,
                                 traces_by_event)
        if reason:
            pruned.append({"alert_key": entry["alert_key"],
                           "event_id": entry.get("event_id"),
                           "reason": reason})
        else:
            kept.append(entry)
    added = []
    for entry in fresh:
        if entry["alert_key"] in seen:
            continue
        seen.add(entry["alert_key"])
        if _alert_resolved(entry, expectations_by_event,
                           traces_by_event):
            continue
        kept.append(entry)
        added.append(entry["alert_key"])
    return kept, pruned, added


def cmd_prune_pending(args) -> int:
    pending_raw, error = _load_json_file_strict(args.pending)
    expectations, traces, fresh = [], [], []
    shape = None
    pending = []
    if error is None:
        try:
            pending, shape = _pending_entries(pending_raw)
            exp_raw, error = _load_json_file_strict(args.expectations)
            if error is None:
                expectations = _expectation_entries(exp_raw)
            if error is None and getattr(args, "traces_file", None):
                traces_raw, error = _load_json_file_strict(
                    args.traces_file)
                if error is None:
                    traces = traces_from_payload(traces_raw)
            if error is None:
                fresh_raw, error = _load_json_file_strict(
                    args.fresh_alerts_file)
                if error is None:
                    fresh = _fresh_alert_entries(fresh_raw)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
    if error is not None:
        print(json.dumps({
            "source": "lead_watchdog_prune_pending", "ok": False,
            "error": "prune_input_malformed", "detail": error,
            "reason": "fail-closed: pending file untouched, no "
                      "actionable alert deleted by unreadable input"},
            ensure_ascii=True, separators=(",", ":")))
        return 2
    kept, pruned, added = prune_pending_alerts(
        pending, expectations, traces, fresh)
    if shape == "list":
        out = kept
    else:
        out = {**pending_raw, shape: kept}
    save_json(Path(args.pending), out)
    print(json.dumps({
        "source": "lead_watchdog_prune_pending", "ok": True,
        "kept": len(kept), "pruned": pruned, "added": added,
        "pending": str(args.pending)},
        ensure_ascii=True, separators=(",", ":")))
    return 0


def cmd_check(args) -> int:
    lock_path = BASE / "watchdog.lock"
    BASE.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data, expectations_error = load_json_strict(
            Path(args.expectations), {"expectations": []})
        expectations = data.get("expectations", []) if isinstance(data, dict) else data
        state, state_error = load_json_strict(Path(args.state), {})
        now = int(args.now_epoch or now_epoch())
        load_errors = [f"expectations:{expectations_error}"
                       for _ in [0] if expectations_error] + \
            [f"state:{state_error}" for _ in [0] if state_error]
        if load_errors:
            malformed = _persisted_state_malformed(load_errors)
            print(json.dumps({
                "source": "lead_watchdog_v2",
                "checked_at": iso(now),
                "dry_run": bool(args.dry_run),
                "alerts": [malformed],
                "observations": [malformed],
                "overhead_ms": 0,
                "network_requests": 0,
            }, ensure_ascii=True, separators=(",", ":")))
            return 10
        traces = []
        trace_load_error = None
        if getattr(args, "traces_file", None):
            try:
                raw = json.loads(Path(args.traces_file).read_text(
                    encoding="utf-8"))
                traces = traces_from_payload(raw)
            except Exception as exc:  # fail-safe: still evaluate, no swallow
                traces = []
                trace_load_error = type(exc).__name__
        started = time.perf_counter()
        alerts, observations, new_state, new_expectations = \
            evaluate_with_expectations(
            expectations, state, parse_bells(args.bells), now,
            dry_run=args.dry_run, traces=traces,
            checked_at_epoch=getattr(args, "checked_at_epoch", None),
            seq=getattr(args, "seq", None),
            current_seq=getattr(args, "current_seq", None))
        overhead_ms = round((time.perf_counter() - started) * 1000, 3)
        if trace_load_error:
            observations.insert(0, {"result": "trace_file_malformed",
                                    "error": trace_load_error,
                                    "reason": "evaluated without traces; "
                                              "overdue alert not swallowed"})
        state_malformed = any(
            obs.get("result") == "persisted_state_malformed"
            for obs in observations if isinstance(obs, dict))
        # Production wiring (Issue #259): the live check must run the
        # CG-5 coordinator, not only evaluate alerts -- otherwise a
        # dead CLAIM is reported but never auto-pinged/escalated with
        # a takeover fence. Traces were already ingested by evaluate,
        # so the coordinator step ingests none again (dedupe state is
        # shared). A stale/superseded snapshot, malformed persisted
        # state, or a malformed traces file gates the coordinator
        # fail-closed (QA FAIL PR #271): when traces could not be
        # read, the newest CLAIM/HEARTBEAT may be invisible, so no
        # ping/escalate/fence is manufactured from that blind spot.
        # Alert evaluation above still runs (not swallowed).
        coordinator_actions = []
        coordinator_observations = []
        stale_snapshot = any(
            obs.get("result") == "stale_replay_rejected"
            for obs in observations if isinstance(obs, dict))
        if stale_snapshot or state_malformed or trace_load_error:
            coordinator_observations.append({
                "result": "coordinator_skipped_stale_or_malformed",
                "reason": "stale snapshot, malformed persisted "
                          "state, or malformed traces file; no "
                          "ping/escalate manufactured",
                "trace_load_error": trace_load_error})
        else:
            (coordinator_actions, coordinator_observations,
             new_state, new_expectations) = coordinator_step(
                new_expectations, new_state, now, traces=[])
        observations = observations + coordinator_observations
        if not args.dry_run and not state_malformed:
            save_json(Path(args.state), new_state)
            if (traces or coordinator_actions
                    or new_expectations != expectations):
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
            "coordinator_actions": coordinator_actions,
            "overhead_ms": overhead_ms,
            "network_requests": 0,
        }, ensure_ascii=True, separators=(",", ":")))
        # rc=10 wakes Lead for alerts and for coordinator
        # auto_ping/escalate_lead actions alike.
        return 10 if alerts or coordinator_actions else 0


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
                   help="JSON list/{traces,issue_comments,pr_comments} of newest traces/comments already "
                        "fetched by the caller (pointer/last comment page)")
    c.add_argument("--dry-run", action="store_true")
    c.add_argument("--checked-at-epoch", type=int,
                   help="snapshot checked_at epoch; with --seq/"
                        "--current-seq enables the stale classifier")
    c.add_argument("--seq", type=int)
    c.add_argument("--current-seq", type=int)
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
    ct = sub.add_parser(
        "comments-to-traces",
        help="convert fetched inbox comments to a traces file "
             "(fail-closed on malformed comments)")
    ct.add_argument("--comments-file", required=True)
    ct.add_argument("--out", required=True)
    ct.set_defaults(fn=cmd_comments_to_traces)
    pp = sub.add_parser(
        "prune-pending",
        help="prune resolved pending alerts and merge fresh alerts "
             "by alert_key (fail-closed on malformed input)")
    pp.add_argument("--pending", required=True)
    pp.add_argument("--expectations", required=True)
    pp.add_argument("--traces-file")
    pp.add_argument("--fresh-alerts-file", required=True)
    pp.set_defaults(fn=cmd_prune_pending)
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
