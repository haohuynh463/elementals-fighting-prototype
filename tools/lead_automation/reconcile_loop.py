#!/usr/bin/env python3
"""Reconcile loop: events are bells, GitHub state is the truth.

Issue #259, event platform-reconcile-loop-event-bell-20261227-0218.

A webhook / Sentinel / hook / cron delivery only wakes one reconcile
pass.  It never carries a decision.  Each pass re-reads the desired
state (STATUS #15 + expectation registry) and the actual state
(Issue traces + PR/CI) and computes the difference.  Actions are
idempotent: every action has a stable key
``work_key|event_id|kind|fence=<n>|bucket=<deadline-bucket>`` and a
caller-owned ledger of already-emitted keys suppresses duplicates,
so lost, duplicated, reordered or stale-replayed bells cannot cause
a duplicate assign/ping, a wrong complete, a wrong takeover, or a
silent stall.  Every non-terminal assignment has a deadline and a
deterministic next action; a pass with nothing to do is a no-op that
does not need to wake an AI.

This module is a pure controller: no I/O, no network, no clock of
its own.  The caller (lead_automation.py / watchdog) fetches fresh
GitHub state, calls :func:`reconcile`, executes the returned actions
through the canonical comment/bell path, and persists the ledger.
Production wiring of that caller is a separate, QA-gated step; this
module plus its fault-injection tests are the canonical contract.

Fail-closed rules:
- A failed or partial GitHub fetch, or any malformed assignment /
  trace record, yields exactly one ``fetch_blocked`` action and no
  assign/ping/complete/takeover decision.
- A trace timestamped before its assignment (stale replay / trace
  arriving before ASSIGN in the feed) is ignored, never completes.
- A trace from a stale fence is ignored.
- STATUS older than the assignment blocks destructive decisions
  (complete/takeover) and asks for a STATUS refresh instead.
- A DONE whose PR CI is not green is held, not completed.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

ACK_DEADLINE_S = 60
HEARTBEAT_DEADLINE_S = 300
# A trace timestamped far in the future is clock skew / corrupt feed,
# never a fresh heartbeat (QA residual, PR #277 PASS 8107985062).
# Small skew between GitHub and the caller clock is tolerated.
MAX_CLOCK_SKEW_S = 120

TRACE_KINDS = ("claim", "heartbeat", "done", "blocked")
# Actions that need an AI/human on the other side.  Everything else
# (no-op, refresh_status, fetch_blocked bookkeeping) is decided by
# the plain program and must not wake an AI.
WAKE_AI_KINDS = frozenset(
    {"assign", "ping_ack", "ping_heartbeat", "ping_overdue",
     "escalate_blocked", "hold_complete", "takeover_candidate"}
)


def parse_time(value):
    """Parse an ISO-8601 timestamp; return aware datetime or None."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _iso(moment):
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def action_key(work_key, event_id, kind, fence, bucket):
    return "%s|%s|%s|fence=%s|bucket=%s" % (work_key, event_id, kind, fence, bucket)


class ReconcileError(ValueError):
    """Malformed snapshot record; reconcile fails closed."""


def _require(record, fields, what):
    if not isinstance(record, dict):
        raise ReconcileError("%s record is not an object: %r" % (what, record))
    for field in fields:
        if field not in record or record[field] is None or record[field] == "":
            raise ReconcileError("%s record missing %s: %r" % (what, field, record))


def _require_str(record, fields, what):
    """Identity fields must be real non-empty strings.

    A list/dict event_id is unhashable and used to crash the pass
    with TypeError instead of failing closed (QA FAIL PR #277);
    a non-string role/work_key/kind/ci is corrupt state, never
    coerced.
    """
    for field in fields:
        value = record.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ReconcileError(
                "%s %s must be a non-empty string: %r" % (what, field, record))


def _validate_fence(value, what, record):
    # bool is a subclass of int: fence=True is malformed, not fence 1.
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ReconcileError("%s fence invalid: %r" % (what, record))
    return value


def _validate_ledger(ledger):
    """Ledger must be an iterable of string action keys.

    A bare string used to be swallowed as a set of characters, a
    mixed-type set crashed sorted(), and a non-iterable crashed
    set(): all corrupt caller state -> fetch_blocked, no decision.
    """
    if ledger is None:
        return set()
    if isinstance(ledger, (str, bytes, dict)):
        raise ReconcileError("ledger must be an iterable of string keys: %r"
                             % (ledger,))
    try:
        keys = list(ledger)
    except TypeError:
        raise ReconcileError("ledger is not iterable: %r" % (ledger,))
    for key in keys:
        if not isinstance(key, str):
            raise ReconcileError("ledger key must be a string: %r" % (key,))
    return set(keys)


def _validate_assignment(record):
    _require(record, ("event_id", "role", "work_key", "assigned_at",
                      "checkpoint", "deadline"), "assignment")
    _require_str(record, ("event_id", "role", "work_key"), "assignment")
    for field in ("assigned_at", "checkpoint", "deadline"):
        if parse_time(record[field]) is None:
            raise ReconcileError("assignment %s unparseable: %r" % (field, record))
    return _validate_fence(record.get("fence", 1), "assignment", record)


def _validate_trace(record):
    _require(record, ("event_id", "role", "kind", "at"), "trace")
    _require_str(record, ("event_id", "role", "kind"), "trace")
    if record["kind"] not in TRACE_KINDS:
        raise ReconcileError("trace kind invalid: %r" % (record,))
    if parse_time(record["at"]) is None:
        raise ReconcileError("trace at unparseable: %r" % (record,))
    if "fence" in record:
        _validate_fence(record["fence"], "trace", record)
    comment_id = record.get("comment_id")
    if comment_id is not None and (isinstance(comment_id, bool)
                                   or not isinstance(comment_id, (int, str))):
        raise ReconcileError("trace comment_id invalid: %r" % (record,))


def _validate_pr(record):
    _require(record, ("event_id", "ci"), "pr")
    _require_str(record, ("event_id", "ci"), "pr")
    number = record.get("number")
    if number is not None and (isinstance(number, bool)
                               or not isinstance(number, int)):
        raise ReconcileError("pr number invalid: %r" % (record,))


def reconcile(snapshot, ledger=None):
    """Compute idempotent actions from one fresh snapshot.

    ``snapshot`` keys: ``now``, ``fetch`` ({ok, partial, errors}),
    ``status_updated_at``, ``assignments`` (desired, from STATUS +
    expectation registry), ``traces`` (actual, any feed order),
    ``prs`` (optional, keyed by event_id via each record's field).
    ``ledger`` is a set of already-emitted action keys; it is not
    mutated -- the caller persists ``result["ledger"]``.
    """
    ledger_error = None
    try:
        ledger = _validate_ledger(ledger)
    except ReconcileError as exc:
        # Corrupt ledger: emit fetch_blocked on a fresh ledger below;
        # never decide assign/ping/complete/takeover from it.
        ledger = set()
        ledger_error = exc
    metrics = {
        "wakes": 1,
        "reconcile_noop": 0,
        "duplicate_suppressed": 0,
        "duplicate_traces_suppressed": 0,
        "stale_traces_ignored": 0,
        "future_traces_ignored": 0,
        "missed_action": 0,
        "wake_ai": 0,
        "actions": 0,
        "elapsed_ms": snapshot.get("elapsed_ms") if isinstance(snapshot, dict) else None,
        "token_proxy": 0,
    }
    actions = []

    def emit(kind, assignment, bucket, reason, **extra):
        key = action_key(assignment["work_key"], assignment["event_id"],
                         kind, assignment.get("fence", 1), bucket)
        if key in ledger:
            metrics["duplicate_suppressed"] += 1
            return
        ledger.add(key)
        action = {
            "kind": kind,
            "key": key,
            "event_id": assignment["event_id"],
            "role": assignment["role"],
            "work_key": assignment["work_key"],
            "fence": assignment.get("fence", 1),
            "bucket": bucket,
            "reason": reason,
            "wake_ai": kind in WAKE_AI_KINDS,
            "deadline": assignment["deadline"],
            "checkpoint": assignment["checkpoint"],
        }
        action.update(extra)
        actions.append(action)

    def finish():
        metrics["actions"] = len(actions)
        metrics["wake_ai"] = sum(1 for a in actions if a["wake_ai"])
        # Token proxy: only AI-waking actions cost model tokens; a
        # no-op pass decided by this program costs none.
        metrics["token_proxy"] = metrics["wake_ai"]
        metrics["reconcile_noop"] = 0 if actions else 1
        return {"actions": actions, "metrics": metrics, "ledger": sorted(ledger)}

    # --- fail closed on fetch / malformed input -------------------
    try:
        if ledger_error is not None:
            raise ledger_error
        if not isinstance(snapshot, dict):
            raise ReconcileError("snapshot is not an object")
        now = parse_time(snapshot.get("now"))
        if now is None:
            raise ReconcileError("snapshot now unparseable")
        fetch = snapshot.get("fetch", {})
        if not isinstance(fetch, dict):
            raise ReconcileError("fetch record is not an object")
        # fetch ok/partial must be real bools: the string "false"
        # is truthy and used to fail open into ping_ack.
        for field in ("ok", "partial"):
            if field in fetch and not isinstance(fetch[field], bool):
                raise ReconcileError("fetch %s must be a bool: %r"
                                     % (field, fetch))
        errors = fetch.get("errors", [])
        if not isinstance(errors, (list, tuple)) or not all(
                isinstance(e, str) for e in errors):
            raise ReconcileError("fetch errors must be a list of strings: %r"
                                 % (fetch,))
        assignments = snapshot.get("assignments", [])
        traces = snapshot.get("traces", [])
        prs = snapshot.get("prs", [])
        if not all(isinstance(x, list) for x in (assignments, traces, prs)):
            raise ReconcileError("assignments/traces/prs must be lists")
        for record in assignments:
            _validate_assignment(record)
        for record in traces:
            _validate_trace(record)
        for record in prs:
            _validate_pr(record)
    except ReconcileError as exc:
        pseudo = {"work_key": "reconcile:fetch", "event_id": "fetch",
                  "role": "lead", "fence": 1,
                  "deadline": snapshot.get("now") if isinstance(snapshot, dict) else None,
                  "checkpoint": snapshot.get("now") if isinstance(snapshot, dict) else None}
        emit("fetch_blocked", pseudo, "malformed", str(exc))
        return finish()

    if not fetch.get("ok", False) or fetch.get("partial", False):
        pseudo = {"work_key": "reconcile:fetch", "event_id": "fetch",
                  "role": "lead", "fence": 1,
                  "deadline": _iso(now), "checkpoint": _iso(now)}
        # Bucket by fetch-error fingerprint so a repeated failed pass
        # is suppressed but a *new* failure mode is reported once.
        errors = fetch.get("errors") or ["fetch-not-ok"]
        bucket = ",".join(sorted(str(e) for e in errors))[:120]
        emit("fetch_blocked", pseudo, bucket,
             "github fetch failed/partial; no decision taken: %s" % (errors,))
        return finish()

    status_updated = parse_time(snapshot.get("status_updated_at"))
    pr_by_event = {p["event_id"]: p for p in prs}

    # --- normalise actual state: dedupe + sort by time ------------
    # Feed order is meaningless (reordered bells/traces); only the
    # trace timestamps decide.  Exact duplicate deliveries collapse.
    seen = set()
    unique_traces = []
    for trace in traces:
        ident = (trace["event_id"], trace["role"], trace["kind"],
                 trace.get("comment_id") or _iso(parse_time(trace["at"])))
        if ident in seen:
            metrics["duplicate_traces_suppressed"] += 1
            continue
        seen.add(ident)
        unique_traces.append(trace)
    unique_traces.sort(key=lambda t: parse_time(t["at"]))

    for assignment in sorted(assignments, key=lambda a: a["work_key"]):
        assigned_at = parse_time(assignment["assigned_at"])
        deadline = parse_time(assignment["deadline"])
        fence = assignment.get("fence", 1)
        stale_status = (status_updated is None
                        or status_updated < assigned_at
                        or status_updated > now + timedelta(
                            seconds=MAX_CLOCK_SKEW_S))

        mine = []
        for trace in unique_traces:
            if trace["event_id"] != assignment["event_id"]:
                continue
            if trace["role"] != assignment["role"]:
                continue
            if trace.get("fence", fence) != fence:
                metrics["stale_traces_ignored"] += 1
                continue
            if parse_time(trace["at"]) > now + timedelta(
                    seconds=MAX_CLOCK_SKEW_S):
                # Future trace: clock skew, not freshness.  Ignoring
                # it keeps heartbeat/deadline discipline honest; a
                # future DONE must not complete the assignment.
                metrics["future_traces_ignored"] += 1
                continue
            if parse_time(trace["at"]) < assigned_at:
                # Stale replay, or a trace that reached the feed
                # before its ASSIGN: it belongs to an older round.
                metrics["stale_traces_ignored"] += 1
                continue
            mine.append(trace)

        kinds = [t["kind"] for t in mine]
        last_trace_at = parse_time(mine[-1]["at"]) if mine else None

        if "done" in kinds:
            pr = pr_by_event.get(assignment["event_id"])
            if pr is not None and pr["ci"] != "success":
                emit("hold_complete", assignment, "ci-%s" % pr["ci"],
                     "DONE trace present but PR CI is %s; not completing"
                     % pr["ci"], pr=pr.get("number"))
            elif stale_status:
                emit("refresh_status", assignment, _iso(assigned_at),
                     "STATUS older than assignment; complete held until "
                     "STATUS is refreshed")
            else:
                emit("complete", assignment, "done",
                     "DONE trace at/after assignment, fence matches")
            continue

        if "blocked" in kinds:
            blocked = [t for t in mine if t["kind"] == "blocked"][-1]
            emit("escalate_blocked", assignment,
                 str(blocked.get("comment_id") or _iso(parse_time(blocked["at"]))),
                 "worker BLOCKED; Lead decision needed, no silent wait")
            continue

        if "claim" not in kinds:
            ack_deadline = assigned_at + timedelta(seconds=ACK_DEADLINE_S)
            if now > deadline:
                if stale_status:
                    emit("refresh_status", assignment, _iso(assigned_at),
                         "STATUS older than assignment; takeover held")
                else:
                    emit("takeover_candidate", assignment, _iso(deadline),
                         "no CLAIM by deadline; fence+1 takeover candidate",
                         next_fence=fence + 1)
            elif now > ack_deadline:
                emit("ping_ack", assignment, _iso(ack_deadline),
                     "no CLAIM within %ds of assignment" % ACK_DEADLINE_S)
            else:
                emit("assign", assignment, _iso(assigned_at),
                     "desired assignment not yet claimed; wake worker")
            continue

        # Claimed, not done/blocked: heartbeat + deadline discipline.
        heartbeat_deadline = last_trace_at + timedelta(seconds=HEARTBEAT_DEADLINE_S)
        heartbeat_stale = now > heartbeat_deadline
        if now > deadline and heartbeat_stale:
            if stale_status:
                emit("refresh_status", assignment, _iso(assigned_at),
                     "STATUS older than assignment; takeover held")
            else:
                emit("takeover_candidate", assignment, _iso(deadline),
                     "deadline passed and heartbeat stale since %s; "
                     "fence+1 takeover candidate" % _iso(last_trace_at),
                     next_fence=fence + 1)
        elif now > deadline:
            emit("ping_overdue", assignment, _iso(deadline),
                 "deadline passed but heartbeat fresh; ping, no takeover")
        elif heartbeat_stale:
            emit("ping_heartbeat", assignment, _iso(heartbeat_deadline),
                 "no trace for >%ds (last %s)"
                 % (HEARTBEAT_DEADLINE_S, _iso(last_trace_at)))
        # else: claimed and fresh -> no-op, program decides alone.

    return finish()


def run_bells(bells, snapshots, ledger=None):
    """Fault-injection harness: bells only trigger reconcile passes.

    ``bells`` is the delivered bell list (may lose, duplicate or
    reorder entries -- it is deliberately ignored beyond counting);
    ``snapshots`` are the fresh GitHub states a periodic reconciler
    would read.  Returns (all_actions, aggregate_metrics, ledger).
    A lost bell is recovered by the next periodic snapshot; a
    duplicated bell produces a suppressed/no-op pass.
    """
    try:
        ledger = _validate_ledger(ledger)
    except ReconcileError:
        ledger = set()
    if not isinstance(snapshots, (list, tuple)):
        snapshots = []
    all_actions = []
    aggregate = {"wakes": 0, "reconcile_noop": 0, "duplicate_suppressed": 0,
                 "duplicate_traces_suppressed": 0, "stale_traces_ignored": 0, "future_traces_ignored": 0,
                 "missed_action": 0, "wake_ai": 0, "actions": 0,
                 "token_proxy": 0, "bells_delivered": len(bells) if isinstance(bells, (list, tuple)) else 0}
    for snapshot in snapshots:
        result = reconcile(snapshot, ledger)
        ledger = set(result["ledger"])
        all_actions.extend(result["actions"])
        for key in aggregate:
            if key in result["metrics"] and isinstance(result["metrics"][key], int):
                aggregate[key] += result["metrics"][key]
    return all_actions, aggregate, sorted(ledger)


# --- parsers for the canonical GitHub surfaces ---------------------

# Canonical STATUS role lines; Character/Content is a real role
# line on STATUS #15 and must not be silently dropped.
_STATUS_LINE = re.compile(
    r"^(Dev-[A-Za-z]+|QA|Lead|Character/Content):\s*(.+)$", re.M)
_FIELD = re.compile(r"^([a-z_]+):\s*(.+)$", re.M)
_TRACE_HEAD = re.compile(
    r"^\[([^\]]+)\]\s+(ACK \+ CLAIM|CLAIM|HEARTBEAT|DONE|BLOCKED\w*)\b", re.M)


def parse_status_lines(body):
    """Extract role lines from a STATUS issue body into dicts."""
    roles = {}
    if not isinstance(body, str):
        return roles
    for role, rest in _STATUS_LINE.findall(body):
        fields = {"role": role}
        for part in rest.split(";"):
            part = part.strip()
            if ":" in part:
                key, value = part.split(":", 1)
                fields[key.strip()] = value.strip()
        roles[role] = fields
    return roles


def parse_traces(comments):
    """Extract worker traces from issue comments (any order).

    Only a structured ``event_id:`` field counts; a free-text mention
    of an event in a Lead ping is not a worker trace.
    """
    traces = []
    if not isinstance(comments, (list, tuple)):
        return traces
    for comment in comments:
        if not isinstance(comment, dict):
            continue
        body = comment.get("body")
        if not isinstance(body, str):
            continue
        head = _TRACE_HEAD.search(body)
        if not head:
            continue
        fields = dict(_FIELD.findall(body))
        if "event_id" not in fields:
            # Short ACK+CLAIM / HEARTBEAT traces carry the event_id
            # inline ("event_id <id>"); the canonical helper dedupes
            # those too, so reconcile must see them or it would
            # ping a worker who already claimed.
            inline = re.search(r"event_id[: ]\s*([A-Za-z0-9._-]+)", body)
            if not inline:
                continue
            fields["event_id"] = inline.group(1)
        kind = head.group(2).lower()
        kind = "claim" if "claim" in kind else kind.split("_")[0]
        trace = {
            "event_id": fields["event_id"].strip(),
            "role": head.group(1).strip(),
            "kind": kind,
            "at": comment.get("created_at"),
            "comment_id": comment.get("id"),
        }
        if fields.get("fence", "").strip().isdigit():
            trace["fence"] = int(fields["fence"].strip())
        traces.append(trace)
    return traces
