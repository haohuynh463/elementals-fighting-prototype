#!/usr/bin/env python3
"""Canonical idle-guard for Lead automation (Issue #141).

Blocker from QA NOT_READY 8009254721: the idle-guard lived only in the
Lead-local copy, so an idle worker beside a ready queue could go unnoticed
(or wake/comment redundantly) with no canonical, testable contract.  This
module is that contract.  It is deterministic and read-only:

* It never assigns work and never writes to GitHub.  It only evaluates a
  snapshot (STATUS seq, per-role state, ready queue, active expectations)
  plus its own dedupe state, and returns alert *decisions*.  Acting on an
  alert (ping/assign via ``lead_automation.py assign``) stays Lead's job.
* Alert rule: a queue item is ``ready``, its role is ``idle``/``done`` and
  the role has no active expectation -> exactly one alert per dedupe key
  (``idle-guard:<role>:<work_key|event_id|issue>``).  The dedupe key does
  not contain the STATUS seq, so re-polling a fresher STATUS for the same
  ready work never re-alerts.
* Silence rules: role active (assigned/claimed/working/blocked/
  needs-help), queue empty or not ready, an active expectation exists for
  the role, the alert was already emitted, or the role state is unknown
  (fail-safe: never alert on a state we do not understand).
* Stale STATUS: a snapshot whose ``status_seq`` is below the watermark in
  state is ignored entirely (no alert, watermark never regresses), so a
  lagging fetch cannot manufacture an idle alert for work that a fresher
  STATUS already assigned.

The caller persists the returned state (alerted keys + watermark); the CLI
does that only when ``--state`` is given and ``--dry-run`` is not.  Every
evaluation reports its own ``overhead_ms`` so the guard's cost is a number,
not a guess (see ``benchmark``).
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import sys
import time
from pathlib import Path

IDLE_STATES = {"idle", "done"}
ACTIVE_STATES = {"assigned", "claimed", "working", "blocked", "needs-help"}
EXPECTATION_ACTIVE_STATES = {"assigned", "claimed", "working", "blocked",
                             "needs-help"}


def normalize_state(raw) -> str:
    """First token of a STATUS state, e.g. working-idle-guard -> working.

    STATUS role lines carry compound states such as
    ``working-idle-guard-canonicalize``; matching on substrings would read
    that as idle.  Only the leading token is the state.
    """
    text = str(raw or "").strip().lower()
    if text in IDLE_STATES or text in ACTIVE_STATES:
        return text
    # Longest prefix first so needs-help-... stays needs-help and
    # working-idle-guard stays working (never idle).
    for known in sorted(IDLE_STATES | ACTIVE_STATES, key=len, reverse=True):
        if text.startswith(known + "-") or text.startswith(known + "_"):
            return known
    for sep in ("-", "_", ":", ";", " "):
        if sep in text:
            text = text.split(sep, 1)[0]
    return text


def dedupe_key(item: dict) -> str:
    role = str(item.get("role", ""))
    ident = (item.get("work_key") or item.get("event_id")
             or item.get("issue") or item.get("id"))
    if ident is None:
        canonical = json.dumps(item, sort_keys=True, ensure_ascii=False)
        ident = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return f"idle-guard:{role}:{ident}"


def _is_ready(item: dict) -> bool:
    if "ready" in item:
        return bool(item["ready"])
    return normalize_state(item.get("state")) == "ready"


def evaluate(snapshot: dict, state: dict | None = None) -> dict:
    """Evaluate one snapshot. Pure: inputs are not mutated.

    snapshot: {status_seq, roles: {role: state}, queue: [item, ...],
               expectations: [{role, state, ...}, ...]}
    state:    {alerted: [dedupe_key, ...], status_seq_watermark: int}
    Returns {alerts, observations, state, overhead_ms, stale}.
    """
    started = time.perf_counter()
    state = json.loads(json.dumps(state or {}))
    alerted = set(state.get("alerted", []))
    watermark = int(state.get("status_seq_watermark", 0))
    status_seq = int(snapshot.get("status_seq", 0))
    roles = snapshot.get("roles") or {}
    queue = snapshot.get("queue") or []
    expectations = snapshot.get("expectations") or []

    alerts: list[dict] = []
    observations: list[dict] = []

    if status_seq < watermark:
        observations.append({
            "result": "stale_status_seq",
            "status_seq": status_seq,
            "status_seq_watermark": watermark,
        })
        return _result(alerts, observations, alerted, watermark,
                       started, stale=True)

    active_expectation_roles = {
        str(exp.get("role", ""))
        for exp in expectations
        if normalize_state(exp.get("state", "working"))
        in EXPECTATION_ACTIVE_STATES
    }

    # Deterministic order regardless of caller/queue ordering.
    items = sorted(queue, key=lambda it: (str(it.get("role", "")),
                                          dedupe_key(it)))
    for item in items:
        role = str(item.get("role", ""))
        key = dedupe_key(item)
        obs = {"role": role, "dedupe_key": key, "status_seq": status_seq}
        if not _is_ready(item):
            obs["result"] = "queue_not_ready"
            observations.append(obs)
            continue
        role_state = normalize_state(roles.get(role))
        obs["role_state"] = role_state or None
        if role_state in ACTIVE_STATES:
            obs["result"] = "role_active"
        elif role_state not in IDLE_STATES:
            obs["result"] = "unknown_role_state"
        elif role in active_expectation_roles:
            obs["result"] = "expectation_active"
        elif key in alerted:
            obs["result"] = "already_alerted"
        else:
            alerted.add(key)
            alert = {
                "kind": "idle_guard_alert",
                "role": role,
                "role_state": role_state,
                "dedupe_key": key,
                "status_seq": status_seq,
                "work_key": item.get("work_key"),
                "event_id": item.get("event_id"),
                "issue": item.get("issue"),
                "recommended_action":
                    "lead_verify_github_then_assign_or_ping_via_lead_automation",
            }
            alerts.append(alert)
            obs["result"] = "alert"
        observations.append(obs)

    if not items:
        observations.append({"result": "queue_empty",
                             "status_seq": status_seq})

    return _result(alerts, observations, alerted,
                   max(watermark, status_seq), started, stale=False)


def _result(alerts, observations, alerted, watermark, started, stale):
    return {
        "alerts": alerts,
        "observations": observations,
        "state": {
            "alerted": sorted(alerted),
            "status_seq_watermark": watermark,
        },
        "stale": stale,
        "overhead_ms": round((time.perf_counter() - started) * 1000, 3),
    }


def benchmark(items: int = 100, rounds: int = 200) -> dict:
    """Median evaluate() overhead on a synthetic ready+idle snapshot."""
    snapshot = {
        "status_seq": 1,
        "roles": {f"role-{i}": "idle" for i in range(items)},
        "queue": [{"role": f"role-{i}", "work_key": f"work:{i}",
                   "ready": True} for i in range(items)],
        "expectations": [],
    }
    samples = []
    for _ in range(rounds):
        samples.append(evaluate(snapshot, {})["overhead_ms"])
    samples.sort()
    return {"items": items, "rounds": rounds,
            "median_overhead_ms": samples[len(samples) // 2],
            "max_overhead_ms": samples[-1]}


# --- Approved-plan reconciliation gate (Issue #141) -------------------
# An approved decision must not fall out of the queue (the PoC3 Durable
# Object coordinator incident), a ready item must not be alerted while
# its blocked_by is unsatisfied, and an approved item past its
# deadline/review_at without an assignment must surface as a stale
# alert instead of silence.  This gate is pure and deterministic: it
# validates queue items against the canonical schema, never guesses a
# missing field, and returns decisions only -- Lead still assigns.

QUEUE_ITEM_STATUSES = {
    "approved", "pending", "queued", "ready", "assigned", "claimed",
    "working", "blocked", "needs-help", "done", "completed",
    "complete", "closed", "cancelled", "canceled",
}
TERMINAL_QUEUE_STATUSES = {
    "done", "completed", "complete", "closed", "cancelled", "canceled",
}
# Approved/ready work in one of these states past its deadline or
# review_at is stale: it was approved but never assigned (or finished).
STALE_CANDIDATE_STATUSES = {"approved", "pending", "queued", "ready",
                            "blocked"}


def _parse_timestamp(raw):
    """ISO-8601 string / date / epoch seconds -> aware UTC datetime.

    Returns None for anything unparseable; callers fail safe with a
    deterministic error code instead of guessing.
    """
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        try:
            return datetime.datetime.fromtimestamp(
                float(raw), tz=datetime.timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(raw, datetime.datetime):
        parsed = raw
    elif isinstance(raw, str) and raw.strip():
        text = raw.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed.astimezone(datetime.timezone.utc)


def _item_status(item: dict) -> str:
    status = item.get("status", item.get("state"))
    return status.strip().lower() if isinstance(status, str) else ""


def _item_owner(item: dict) -> str:
    for field in ("owner", "role", "assignee"):
        value = item.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _blocker_key(entry):
    if isinstance(entry, str) and entry.strip():
        return entry.strip()
    if isinstance(entry, dict):
        key = entry.get("work_key") or entry.get("id")
        if isinstance(key, str) and key.strip():
            return key.strip()
    return None


def _blocker_satisfied(entry, by_key: dict, known_keys=None) -> bool:
    """A blocker is satisfied only on positive evidence.

    ``by_key`` holds only canonical records: a unique, schema-valid
    queue item per work_key.  A referenced record that is duplicated
    or schema-invalid is in ``known_keys`` but not ``by_key`` and is
    always unsatisfied, whatever the entry claims, in either order.
    A canonical referenced record decides by its own status.  Only a
    blocker with no queue record at all may be satisfied by a valid
    explicit entry (``satisfied: true`` or a terminal entry status).
    Unknown blockers fail safe as unsatisfied, so ready work is never
    alerted past its gate."""
    key = _blocker_key(entry)
    if key is None:
        return False
    if known_keys is not None and key in known_keys \
            and key not in by_key:
        return False
    referenced = by_key.get(key)
    if referenced is not None:
        return _item_status(referenced) in TERMINAL_QUEUE_STATUSES
    if isinstance(entry, dict):
        if entry.get("satisfied") is True:
            return True
        status = entry.get("status")
        if isinstance(status, str) and status.strip().lower() \
                in TERMINAL_QUEUE_STATUSES:
            return True
    return False


def _canonical_by_key(items) -> tuple:
    """work_key -> item for unique, schema-valid records only, plus
    the set of every work_key seen.  Duplicate or schema-invalid
    copies are known but never canonical, so they cannot satisfy a
    blocker or suppress a stale/dropped alert (order-independent)."""
    counts: dict = {}
    for item in items:
        if isinstance(item, dict):
            key = item.get("work_key")
            if isinstance(key, str) and key.strip():
                counts[key.strip()] = counts.get(key.strip(), 0) + 1
    by_key = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        key = item.get("work_key")
        if not isinstance(key, str) or not key.strip():
            continue
        key = key.strip()
        if counts.get(key) == 1 and not validate_queue_item(item):
            by_key[key] = item
    return by_key, set(counts)


def validate_queue_item(item, index=None) -> list:
    """Canonical approved-plan queue schema -> deterministic errors.

    Required: work_key, owner (or role/assignee), status, blocked_by
    list, deadline or review_at (parseable), evidence_gate.  Every
    missing/invalid field yields one error with a stable code; nothing
    is inferred.
    """
    if not isinstance(item, dict):
        return [{"code": "queue_item_not_object", "index": index,
                 "work_key": None, "field": None}]
    work_key = item.get("work_key")
    work_key = work_key.strip() if isinstance(work_key, str) \
        and work_key.strip() else None
    errors = []

    def err(code, field):
        errors.append({"code": code, "index": index,
                       "work_key": work_key, "field": field})

    if work_key is None:
        err("missing_work_key", "work_key")
    owner_fields = [f for f in ("owner", "role", "assignee")
                    if f in item and item[f] is not None]
    if any(not isinstance(item[f], str) or not item[f].strip()
           for f in owner_fields):
        err("invalid_owner", "owner")
    elif not _item_owner(item):
        err("missing_owner", "owner")
    status = _item_status(item)
    if not status:
        err("missing_status", "status")
    elif status not in QUEUE_ITEM_STATUSES:
        err("unknown_status", "status")
    blocked_by = item.get("blocked_by")
    if blocked_by is None:
        err("missing_blocked_by", "blocked_by")
    elif not isinstance(blocked_by, list):
        err("blocked_by_not_list", "blocked_by")
    else:
        for entry in blocked_by:
            if _blocker_key(entry) is None:
                err("blocked_by_entry_invalid", "blocked_by")
            elif _blocker_key(entry) == work_key and work_key:
                err("self_blocked", "blocked_by")
    deadline = item.get("deadline")
    review_at = item.get("review_at")
    if deadline is None and review_at is None:
        err("missing_deadline_or_review_at", "deadline")
    if deadline is not None and _parse_timestamp(deadline) is None:
        err("invalid_deadline", "deadline")
    if review_at is not None and _parse_timestamp(review_at) is None:
        err("invalid_review_at", "review_at")
    gate = item.get("evidence_gate")
    if isinstance(gate, str):
        if not gate.strip():
            err("missing_evidence_gate", "evidence_gate")
    elif isinstance(gate, dict):
        gate_fields = [f for f in ("name", "id", "kind")
                       if f in gate and gate[f] is not None]
        if any(not isinstance(gate[f], str) or not gate[f].strip()
               for f in gate_fields):
            err("invalid_evidence_gate", "evidence_gate")
        elif not gate_fields:
            err("missing_evidence_gate", "evidence_gate")
    else:
        err("missing_evidence_gate", "evidence_gate")
    return errors


def _due_at(item: dict):
    """Earliest of deadline/review_at as (datetime, field), or None."""
    candidates = []
    for field in ("deadline", "review_at"):
        parsed = _parse_timestamp(item.get(field))
        if parsed is not None:
            candidates.append((parsed, field))
    return min(candidates) if candidates else None


def reconcile_approved_plan(queue, approved=None, now=None,
                            state: dict | None = None) -> dict:
    """Reconcile the approved plan against the live queue. Pure.

    queue:    live queue items (list, or wrapper dict).
    approved: approved-plan items expected in the queue; when given,
              an approved non-terminal item missing from the queue is
              a dropped alert (PoC3 case).  When omitted, the queue
              itself is the approved plan.
    now:      epoch seconds or ISO-8601; defaults to current UTC.
    state:    {stale_alerted: [dedupe_key], dropped_alerted: [...]}
              for alert dedupe across polls; the returned state is
              the caller's to persist.

    Returns {valid, errors, ready_items, blocked_items, stale_alerts,
    dropped_alerts, observations, state, overhead_ms}.  An item is in
    ready_items only when it is schema-valid, status=ready and every
    blocked_by entry is satisfied on positive evidence.
    """
    started = time.perf_counter()
    state = json.loads(json.dumps(state or {}))
    stale_alerted = set(state.get("stale_alerted", []))
    dropped_alerted = set(state.get("dropped_alerted", []))
    errors: list[dict] = []
    observations: list[dict] = []

    now_dt = (datetime.datetime.now(datetime.timezone.utc)
              if now is None else _parse_timestamp(now))
    invalid_now = now_dt is None
    if invalid_now:
        # Fail closed: no stale/dropped alert is computed against a
        # guessed system clock.
        errors.append({"code": "invalid_now", "index": None,
                       "work_key": None, "field": "now"})

    try:
        queue_items = _unwrap_list(
            queue, ("queue", "items", "next_queue", "next-queue",
                    "data"), "queue")
    except ValueError:
        queue_items = []
        errors.append({"code": "malformed_queue", "index": None,
                       "work_key": None, "field": "queue"})
    if approved is None:
        approved_items = queue_items
    else:
        try:
            approved_items = _unwrap_list(
                approved, ("approved", "items", "queue", "data"),
                "approved")
        except ValueError:
            approved_items = []
            errors.append({"code": "malformed_approved_plan",
                           "index": None, "work_key": None,
                           "field": "approved"})

    def index_items(items, source):
        seen, invalid = {}, set()
        for idx, item in enumerate(items):
            item_errors = validate_queue_item(item, index=idx)
            for error in item_errors:
                errors.append({**error, "source": source})
            if item_errors:
                invalid.add(idx)
            if not isinstance(item, dict):
                continue
            work_key = item.get("work_key")
            if not isinstance(work_key, str) or not work_key.strip():
                continue
            work_key = work_key.strip()
            if work_key in seen:
                errors.append({"code": "duplicate_work_key",
                               "index": idx, "work_key": work_key,
                               "field": "work_key", "source": source})
                # Reject both copies: which one is canonical is
                # ambiguous, so neither may alert as ready/stale,
                # satisfy a blocker, or suppress an alert.
                invalid.add(idx)
                invalid.add(seen[work_key])
            else:
                seen[work_key] = idx
        # Canonical records only: unique and schema-valid.  A
        # duplicate/invalid copy stays known-but-not-canonical.
        by_key, known_keys = _canonical_by_key(items)
        return by_key, invalid, known_keys

    queue_by_key, queue_invalid, queue_known = index_items(
        queue_items, "queue")
    if approved is None:
        approved_by_key = queue_by_key
        approved_invalid = queue_invalid
    else:
        approved_by_key, approved_invalid, _ = index_items(
            approved_items, "approved")

    ready_items, blocked_items = [], []
    for idx, item in enumerate(queue_items):
        if not isinstance(item, dict):
            continue
        work_key = item.get("work_key")
        work_key = work_key.strip() if isinstance(work_key, str) \
            else None
        status = _item_status(item)
        obs = {"work_key": work_key, "status": status or None,
               "source": "queue"}
        if idx in queue_invalid:
            obs["result"] = "invalid_item"
        elif status != "ready":
            obs["result"] = "not_ready"
        else:
            unsatisfied = [
                _blocker_key(entry) for entry in item["blocked_by"]
                if not _blocker_satisfied(entry, queue_by_key,
                                          queue_known)]
            if unsatisfied:
                obs["result"] = "blocked_by_unsatisfied"
                obs["unsatisfied_blocked_by"] = unsatisfied
                blocked_items.append({
                    "work_key": work_key, "owner": _item_owner(item),
                    "status": status,
                    "unsatisfied_blocked_by": unsatisfied})
            else:
                obs["result"] = "ready"
                ready_items.append({
                    "work_key": work_key, "owner": _item_owner(item),
                    "role": _item_owner(item), "status": status,
                    "blocked_by": [_blocker_key(e)
                                   for e in item["blocked_by"]],
                    "deadline": item.get("deadline"),
                    "review_at": item.get("review_at"),
                    "evidence_gate": item.get("evidence_gate"),
                    "event_id": item.get("event_id"),
                    "issue": item.get("issue")})
        observations.append(obs)

    stale_alerts = []
    for idx, item in enumerate(approved_items):
        if invalid_now:
            break
        if idx in approved_invalid or not isinstance(item, dict):
            continue
        if _item_status(item) not in STALE_CANDIDATE_STATUSES:
            continue
        # Only a canonical (unique, schema-valid) queue copy counts
        # as assigned/in-queue; an invalid or duplicate copy does
        # not suppress the stale alert.
        queued = queue_by_key.get(item["work_key"].strip())
        if queued is not None and _item_status(queued) not in \
                STALE_CANDIDATE_STATUSES:
            continue  # live queue already assigned/finished it
        due = _due_at(item)
        if due is None or due[0] > now_dt:
            continue
        work_key = item["work_key"].strip()
        dedupe = (f"approved-plan-stale:{work_key}:"
                  f"{due[0].isoformat()}")
        if dedupe in stale_alerted:
            continue
        stale_alerted.add(dedupe)
        stale_alerts.append({
            "kind": "approved_plan_stale", "work_key": work_key,
            "owner": _item_owner(item), "status": _item_status(item),
            "due_field": due[1], "due_at": due[0].isoformat(),
            "evidence_gate": item.get("evidence_gate"),
            "dedupe_key": dedupe,
            "recommended_action":
                "lead_assign_review_or_close_approved_item"})

    dropped_alerts = []
    if approved is not None and not invalid_now:
        for idx, item in enumerate(approved_items):
            if idx in approved_invalid or not isinstance(item, dict):
                continue
            if _item_status(item) in TERMINAL_QUEUE_STATUSES:
                continue
            work_key = item["work_key"].strip()
            if work_key in queue_by_key:
                # Canonical queue copy present; an invalid/duplicate
                # copy is not in queue_by_key and still alerts.
                continue
            due = _due_at(item)
            dedupe = (f"approved-plan-dropped:{work_key}:"
                      f"{due[0].isoformat() if due else 'no-due'}")
            if dedupe in dropped_alerted:
                continue
            dropped_alerted.add(dedupe)
            dropped_alerts.append({
                "kind": "approved_item_missing_from_queue",
                "work_key": work_key, "owner": _item_owner(item),
                "status": _item_status(item),
                "due_at": due[0].isoformat() if due else None,
                "evidence_gate": item.get("evidence_gate"),
                "dedupe_key": dedupe,
                "recommended_action":
                    "lead_restore_approved_item_to_queue_or_close"})

    sort_key = lambda a: a["dedupe_key"]  # noqa: E731 - deterministic
    return {
        "valid": not errors,
        "errors": errors,
        "ready_items": sorted(ready_items,
                              key=lambda i: i["work_key"]),
        "blocked_items": sorted(blocked_items,
                                key=lambda i: i["work_key"]),
        "stale_alerts": sorted(stale_alerts, key=sort_key),
        "dropped_alerts": sorted(dropped_alerts, key=sort_key),
        "observations": observations,
        "state": {
            "stale_alerted": sorted(stale_alerted),
            "dropped_alerted": sorted(dropped_alerted),
        },
        "overhead_ms": round((time.perf_counter() - started) * 1000, 3),
    }


def dry_run_replay() -> dict:
    """Replay the contract cases; writes nothing, alerts are decisions."""
    ready_idle = {
        "status_seq": 626,
        "roles": {"platform": "idle", "qa": "working-verdict"},
        "queue": [
            {"role": "platform", "work_key": "platform:idle-guard:v1",
             "issue": 141, "ready": True},
            {"role": "qa", "work_key": "qa:verdict:v1", "ready": True},
        ],
        "expectations": [],
    }
    first = evaluate(ready_idle, {})
    second = evaluate({**ready_idle, "status_seq": 627}, first["state"])
    stale = evaluate({**ready_idle, "status_seq": 620}, second["state"])
    poc3 = {
        "work_key": "platform:poc3-do-coordinator:v1",
        "owner": "platform", "status": "approved", "blocked_by": [],
        "review_at": "2026-12-24T00:00:00+07:00",
        "evidence_gate": "qa-verdict-exact-head",
    }
    reconciliation = reconcile_approved_plan(
        [], approved=[poc3], now="2026-12-24T12:00:00+07:00")
    return {
        "first_alerts": first["alerts"],
        "second_alerts": second["alerts"],
        "stale_alerts": stale["alerts"],
        "stale": stale["stale"],
        "reconciliation": {
            "valid": reconciliation["valid"],
            "ready_items": reconciliation["ready_items"],
            "stale_alerts": reconciliation["stale_alerts"],
            "dropped_alerts": reconciliation["dropped_alerts"],
        },
        "benchmark": benchmark(),
    }


# --- Idle-with-backlog gate (Issue #141, 2026-12-26) -------------------
# Incident: the whole team sat idle 03:40-06:26+07 on 2026-12-26 after
# the helper v1.4.4 sync while infrastructure backlog remained; the
# ready queue was empty, Lead checks recorded "no change", and the
# watchdog had no armed expectation to warn on.  evaluate() above only
# alerts on an explicitly ready queue item, so "everyone idle + backlog
# exists but nothing surfaced ready" read as healthy silence.
#
# This gate is the coordinator state machine for that case.  It is pure
# and deterministic like the rest of the module: it never assigns work
# and never writes to GitHub.  For each role it tracks idle_since
# (caller-persisted state), classifies backlog items as ready /
# blocked_by-unsatisfied / awaiting-human / duplicate-active, and once
# a role has been idle at least IDLE_WITH_BACKLOG_THRESHOLD_SECONDS
# with ready backlog it emits exactly one action per idle episode
# (auto-assign candidate via the canonical path, or alert Lead with
# evidence) whose deadline is one poll cycle out.  Idle with no ready
# backlog is legitimate silence only with a recorded reason and a
# next_review_at -- never open-ended silence.
#
# Threshold choice: 900s.  The worker cron fallback polls every 15
# minutes (900s) and the hook every 60s, so 900s is one full cron
# cycle: a role idle that long has already missed a whole pickup
# window, and the gate still fires at most one poll cycle later
# (<=60s on the hook, <=900s on cron-only), i.e. by 03:55+hook in the
# 03:40 incident instead of 06:26.  A larger threshold is refused
# (fail closed) so the gate cannot be quietly configured back into
# the incident; a smaller one is allowed for tests/replay.

IDLE_WITH_BACKLOG_THRESHOLD_SECONDS = 900
IDLE_WITH_BACKLOG_MAX_THRESHOLD_SECONDS = 900
_BACKLOG_READY_STATUSES = {"approved", "pending", "queued", "ready"}
_HUMAN_WAIT_VALUES = {"hao", "human", "user", "owner", "lead-owner",
                      "awaiting-human", "awaiting_hao", "cho-hao"}


def _awaiting_human(item: dict) -> bool:
    """True only on explicit evidence the item waits on a human
    decision (e.g. PR #200 awaiting Hao); never inferred from prose."""
    for field in ("awaiting_human", "awaiting_hao", "waiting_human"):
        if item.get(field) is True:
            return True
    for field in ("waiting_for", "awaiting", "decision_needed_from"):
        value = item.get(field)
        if isinstance(value, str) and \
                value.strip().lower() in _HUMAN_WAIT_VALUES:
            return True
    return False


def _target_files_of(item: dict) -> list:
    files = item.get("target_files")
    if isinstance(files, (list, tuple)):
        return sorted({str(f).strip() for f in files
                       if isinstance(f, str) and f.strip()})
    return []


def classify_backlog_item(item, by_key, known_keys, active) -> dict:
    """One backlog item -> {classification, reason, ...}.  Pure.

    active: {event_ids, work_keys, target_files} already claimed by
    live assignments.  Duplicate-active wins over ready: work whose
    event_id/work_key/target_files is already active is never
    re-surfaced for assignment."""
    if not isinstance(item, dict):
        return {"classification": "invalid", "reason": "item_not_object",
                "work_key": None, "role": None}
    work_key = item.get("work_key")
    work_key = work_key.strip() if isinstance(work_key, str) \
        and work_key.strip() else None
    role = normalize_role(_item_owner(item)) or None
    base = {"work_key": work_key, "event_id": item.get("event_id"),
            "role": role, "status": _item_status(item) or None,
            "target_files": _target_files_of(item)}
    if item.get("target_files") is not None and not isinstance(
            item.get("target_files"), (list, tuple)):
        return {**base, "classification": "invalid",
                "reason": "target_files_not_list"}
    event_id = item.get("event_id")
    if (isinstance(event_id, str) and event_id.strip()
            and event_id.strip() in active["event_ids"]):
        return {**base, "classification": "duplicate_active",
                "reason": "event_id_already_active"}
    if work_key and work_key in active["work_keys"]:
        return {**base, "classification": "duplicate_active",
                "reason": "work_key_already_active"}
    overlap = sorted(set(base["target_files"])
                     & active["target_files"])
    if overlap:
        return {**base, "classification": "duplicate_active",
                "reason": "target_files_already_active",
                "overlap_files": overlap}
    if _awaiting_human(item):
        return {**base, "classification": "awaiting_human",
                "reason": "waiting_for_human_decision"}
    status = _item_status(item)
    if status in TERMINAL_QUEUE_STATUSES:
        return {**base, "classification": "terminal",
                "reason": "status_terminal"}
    if status in ACTIVE_STATES:
        return {**base, "classification": "duplicate_active",
                "reason": "status_active:%s" % status}
    blocked_by = item.get("blocked_by")
    if blocked_by is not None and not isinstance(blocked_by, list):
        return {**base, "classification": "invalid",
                "reason": "blocked_by_not_list"}
    unsatisfied = [
        _blocker_key(entry) for entry in (blocked_by or [])
        if not _blocker_satisfied(entry, by_key, known_keys)]
    if unsatisfied:
        return {**base, "classification": "blocked",
                "reason": "blocked_by_unsatisfied",
                "unsatisfied_blocked_by": unsatisfied}
    if status in _BACKLOG_READY_STATUSES or (
            not status and item.get("ready") is True):
        if role not in ("lead", "gameplay", "presentation",
                        "platform", "qa", "content"):
            return {**base, "classification": "invalid",
                    "reason": "ready_role_unassigned_or_unknown"}
        return {**base, "classification": "ready",
                "reason": "backlog_ready_blocked_by_satisfied"}
    return {**base, "classification": "not_ready",
            "reason": "status_not_ready:%s" % (status or "missing")}


def _active_assignment_index(snapshot: dict) -> dict:
    index = {"event_ids": set(), "work_keys": set(),
             "target_files": set()}
    entries = []
    for key in ("active_assignments", "expectations"):
        raw = snapshot.get(key)
        if isinstance(raw, list):
            entries.extend(e for e in raw if isinstance(e, dict))
    for entry in entries:
        state = normalize_state(entry.get("state")
                                or entry.get("status") or "working")
        if state not in EXPECTATION_ACTIVE_STATES:
            continue
        for field, bucket in (("event_id", "event_ids"),
                              ("work_key", "work_keys")):
            value = entry.get(field)
            if isinstance(value, str) and value.strip():
                index[bucket].add(value.strip())
        index["target_files"].update(_target_files_of(entry))
    return index


def evaluate_idle_with_backlog(snapshot: dict,
                               state: dict | None = None,
                               now=None,
                               threshold_seconds=
                               IDLE_WITH_BACKLOG_THRESHOLD_SECONDS,
                               poll_interval_seconds: int = 60) -> dict:
    """One coordinator poll of the idle-with-backlog gate.  Pure.

    snapshot: {status_seq, roles: {role: state | {state, idle_since}},
               queue/backlog: [item, ...],
               active_assignments/expectations: [...]}
    state:    {idle_since: {role: iso}, alerted: [dedupe_key, ...],
               status_seq_watermark: int} -- caller persists the
               returned state; idle_since is seeded on first sight of
               an idle role and cleared when the role is active or
               unknown, so an idle episode is measured, not guessed.
    Returns {valid, errors, actions, observations, audit,
             classifications, state, stale, overhead_ms}.  An action
    is a decision for Lead/the canonical assign path, never an
    assignment itself, and carries deadline = now + one poll cycle.
    Malformed now/threshold/poll interval fails closed: no action is
    computed against a guessed clock or an over-large threshold."""
    started = time.perf_counter()
    errors: list[dict] = []
    now_dt = (datetime.datetime.now(datetime.timezone.utc)
              if now is None else _parse_timestamp(now))
    if now_dt is None:
        errors.append({"code": "invalid_now", "field": "now"})
    for name, value, maximum in (
            ("threshold_seconds", threshold_seconds,
             IDLE_WITH_BACKLOG_MAX_THRESHOLD_SECONDS),
            ("poll_interval_seconds", poll_interval_seconds, 900)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or value != value or value in (float("inf"),
                                               float("-inf")) \
                or value <= 0 or (maximum is not None
                                  and value > maximum):
            errors.append({"code": "invalid_%s" % name, "field": name})
    state = json.loads(json.dumps(state or {}))
    if not isinstance(state, dict):
        state = {}
        errors.append({"code": "invalid_state", "field": "state"})
    _is = state.get("idle_since")
    if _is is not None and not isinstance(_is, dict):
        errors.append({"code": "invalid_state_idle_since",
                       "field": "state.idle_since"}); _is = {}
    idle_since_state = dict(_is or {})
    for _k, _v in list(idle_since_state.items()):
        if _parse_timestamp(_v) is None:
            errors.append({"code": "invalid_state_idle_since_value",
                           "field": "state.idle_since"})
    _al = state.get("alerted")
    if _al is not None and not isinstance(_al, (list, tuple, set)):
        errors.append({"code": "invalid_state_alerted",
                       "field": "state.alerted"}); _al = []
    alerted = {str(x) for x in (_al or [])}
    _wm = state.get("status_seq_watermark", 0)
    if isinstance(_wm, bool) or not isinstance(_wm, (int, float)):
        errors.append({"code": "invalid_state_watermark",
                       "field": "state.status_seq_watermark"}); _wm = 0
    watermark = int(_wm)
    if not isinstance(snapshot, dict):
        snapshot = {}; errors.append(
            {"code": "invalid_snapshot", "field": "snapshot"})
    status_seq = snapshot.get("status_seq", 0)
    status_seq = int(status_seq) if isinstance(
        status_seq, (int, float)) and not isinstance(
        status_seq, bool) else 0

    def finish(actions, observations, classifications, stale=False):
        return {
            "valid": not errors, "errors": errors,
            "actions": actions, "observations": observations,
            "audit": actions + observations,
            "classifications": classifications,
            "state": {
                "idle_since": dict(sorted(idle_since_state.items())),
                "alerted": sorted(alerted),
                "status_seq_watermark": max(watermark, status_seq),
            },
            "stale": stale,
            "threshold_seconds": threshold_seconds,
            "overhead_ms": round(
                (time.perf_counter() - started) * 1000, 3),
        }

    if errors:
        return finish([], [{"result": "invalid_input_fail_closed",
                            "errors": [e["code"] for e in errors]}], [])
    if status_seq < watermark:
        return finish([], [{"result": "stale_status_seq",
                            "status_seq": status_seq,
                            "status_seq_watermark": watermark}],
                      [], stale=True)

    roles_raw = snapshot.get("roles") or {}
    if not isinstance(roles_raw, dict):
        errors.append({"code": "malformed_roles", "field": "roles"})
        return finish([], [{"result": "invalid_input_fail_closed",
                            "errors": ["malformed_roles"]}], [])
    roles = {}
    for raw_role, raw_state in roles_raw.items():
        role = normalize_role(raw_role)
        if not role:
            continue
        if isinstance(raw_state, dict):
            roles[role] = (normalize_state(raw_state.get("state")),
                           _parse_timestamp(raw_state.get("idle_since")))
        else:
            roles[role] = (normalize_state(raw_state), None)

    backlog = snapshot.get("backlog")
    if backlog is None:
        backlog = snapshot.get("queue") or []
    if not isinstance(backlog, list):
        errors.append({"code": "malformed_backlog", "field": "backlog"})
        return finish([], [{"result": "invalid_input_fail_closed",
                            "errors": ["malformed_backlog"]}], [])
    by_key, known_keys = _canonical_by_key(backlog)
    active = _active_assignment_index(snapshot)
    classifications = []
    ready_by_role: dict[str, list] = {}
    seen_ready_keys = set()
    for item in sorted(
            (i for i in backlog if isinstance(i, dict)),
            key=lambda i: (normalize_role(_item_owner(i)),
                           str(i.get("work_key") or ""))):
        entry = classify_backlog_item(item, by_key, known_keys, active)
        if entry["classification"] == "ready":
            ident = entry["work_key"] or entry["event_id"]
            if ident is not None and ident in seen_ready_keys:
                entry = {**entry, "classification": "duplicate_active",
                         "reason": "duplicate_ready_backlog_item"}
            else:
                if ident is not None:
                    seen_ready_keys.add(ident)
                ready_by_role.setdefault(entry["role"], []).append(entry)
        classifications.append(entry)
    for item in backlog:
        if not isinstance(item, dict):
            classifications.append(classify_backlog_item(
                item, by_key, known_keys, active))

    actions, observations = [], []
    for role in sorted(roles):
        role_state, reported_idle_since = roles[role]
        if role_state not in IDLE_STATES:
            idle_since_state.pop(role, None)
            observations.append({
                "role": role, "role_state": role_state or None,
                "result": "role_active" if role_state in ACTIVE_STATES
                else "unknown_role_state"})
            continue
        tracked = _parse_timestamp(idle_since_state.get(role))
        candidates = [t for t in (reported_idle_since, tracked)
                      if t is not None and t <= now_dt]
        idle_since = min(candidates) if candidates else now_dt
        idle_since_state[role] = idle_since.isoformat()
        idle_seconds = int((now_dt - idle_since).total_seconds())
        ready_items = ready_by_role.get(role) or []
        role_classifications = [c for c in classifications
                                if c["role"] == role]
        base = {"role": role, "role_state": role_state,
                "idle_since": idle_since.isoformat(),
                "idle_seconds": idle_seconds,
                "threshold_seconds": threshold_seconds,
                "status_seq": status_seq}
        if ready_items and idle_seconds >= threshold_seconds:
            item = ready_items[0]
            dedupe = ("idle-with-backlog:%s:%s:%s"
                      % (role, item["work_key"] or item["event_id"],
                         idle_since.isoformat()))
            if dedupe in alerted:
                observations.append({**base, "result": "already_alerted",
                                     "dedupe_key": dedupe,
                                     "work_key": item["work_key"]})
                continue
            alerted.add(dedupe)
            deadline = now_dt + datetime.timedelta(
                seconds=poll_interval_seconds)
            actions.append({
                "kind": "idle_with_backlog_alert",
                **base,
                "work_key": item["work_key"],
                "event_id": item["event_id"],
                "target_files": item["target_files"],
                "ready_backlog_count": len(ready_items),
                "dedupe_key": dedupe,
                "deadline": deadline.isoformat(),
                "next_review_at": deadline.isoformat(),
                "recommended_action":
                    "lead_auto_assign_via_canonical_path_or_alert_lead",
                "evidence": {
                    "idle_since": idle_since.isoformat(),
                    "idle_seconds": idle_seconds,
                    "backlog_classification": item["classification"],
                    "blocked_by_satisfied": True,
                },
            })
            observations.append({**base, "result": "action",
                                 "dedupe_key": dedupe,
                                 "work_key": item["work_key"]})
        elif ready_items:
            review = idle_since + datetime.timedelta(
                seconds=threshold_seconds)
            observations.append({
                **base, "result": "idle_below_threshold",
                "work_key": ready_items[0]["work_key"],
                "next_review_at": review.isoformat()})
        else:
            reasons = sorted({c["classification"]
                              for c in role_classifications})
            review = now_dt + datetime.timedelta(
                seconds=poll_interval_seconds)
            threshold_at = idle_since + datetime.timedelta(
                seconds=threshold_seconds)
            if threshold_at > now_dt:
                review = min(review, threshold_at)
            observations.append({
                **base, "result": "legitimate_silence_no_ready_backlog",
                "backlog_reasons": reasons or ["no_backlog"],
                "next_review_at": review.isoformat()})
    return finish(actions, observations, classifications)


def replay_idle_with_backlog_incident() -> dict:
    """Fault-injection replay of 2026-12-26 03:40-06:26+07.

    Five roles idle from 03:40 with ready backlog must produce an
    action at the 900s threshold (03:55), not at 06:26; backlog that
    is entirely blocked/awaiting-human and duplicate-active work must
    produce none.  Writes nothing; actions are decisions."""
    roles = {role: {"state": "idle",
                    "idle_since": "2026-12-26T03:40:00+07:00"}
             for role in ("gameplay", "presentation", "platform",
                          "qa", "content")}
    backlog = [{
        "role": role, "status": "approved",
        "work_key": "%s:backlog-next:v1" % role,
        "event_id": "%s-backlog-next-20261226" % role,
        "blocked_by": [], "target_files": ["tools/%s_next.py" % role],
        "deadline": "2026-12-26T12:00:00+07:00",
        "evidence_gate": "qa-verdict-exact-head",
    } for role in roles]
    snapshot = {"status_seq": 1115, "roles": roles, "backlog": backlog,
                "active_assignments": []}
    before = evaluate_idle_with_backlog(
        snapshot, {}, now="2026-12-26T03:54:59+07:00")
    at_threshold = evaluate_idle_with_backlog(
        snapshot, before["state"], now="2026-12-26T03:55:00+07:00")
    repeat = evaluate_idle_with_backlog(
        snapshot, at_threshold["state"],
        now="2026-12-26T06:26:00+07:00")
    negative = evaluate_idle_with_backlog(
        {"status_seq": 1116, "roles": roles,
         "backlog": [
             {"role": "content", "status": "approved",
              "work_key": "content:blocked-next:v1", "blocked_by":
              ["content:missing-prereq:v1"]},
             {"role": "platform", "status": "approved",
              "work_key": "platform:pr200-merge:v1", "blocked_by": [],
              "awaiting_human": True}],
         "active_assignments": []},
        {}, now="2026-12-26T06:26:00+07:00")
    duplicate = evaluate_idle_with_backlog(
        {"status_seq": 1117, "roles": roles, "backlog": backlog,
         "active_assignments": [{
             "role": "content", "state": "working",
             "event_id": "content-backlog-next-20261226",
             "work_key": "content:backlog-next:v1",
             "target_files": ["tools/content_next.py"]}]},
        {}, now="2026-12-26T06:26:00+07:00")
    return {
        "threshold_seconds": IDLE_WITH_BACKLOG_THRESHOLD_SECONDS,
        "before_threshold_actions": before["actions"],
        "at_threshold_actions": at_threshold["actions"],
        "repeat_actions": repeat["actions"],
        "negative_actions": negative["actions"],
        "negative_observations": negative["observations"],
        "duplicate_classifications": [
            c for c in duplicate["classifications"]
            if c["classification"] == "duplicate_active"],
    }


# --- Deployed-hook adapter (Issue #141, Lead work order 8014165873) ---
# The Lead hook deployed copy calls:
#   idle_guard.py --status-file F --queue F --expectations F --state F
#                 [--dry-run]
# and expects stdout to be one JSON object {source, alerts, status_seq},
# exit 10 iff there is an alert, exit 0 otherwise.  This adapter keeps
# that contract while delegating the ready+idle decision to evaluate()
# above, and adds the deployed safety rules canonical dedupe alone did
# not have: alert only after two consecutive polls with the same
# ready-set, re-alert after 15 minutes if still ready+idle (a missed
# wake must not lose the alert forever), and fail-safe silence (exit 0,
# no alert, no state write) on unknown/malformed STATUS/queue/
# expectations/state or a stale STATUS seq.

ROLE_LABELS = {
    "Dev-Gameplay": "gameplay",
    "Dev-Presentation": "presentation",
    "Dev-Platform": "platform",
    "QA": "qa",
    "Character/Content": "content",
}
_ROLE_ALIASES = {
    "gameplay": "gameplay", "dev-gameplay": "gameplay",
    "presentation": "presentation", "dev-presentation": "presentation",
    "platform": "platform", "dev-platform": "platform",
    "qa": "qa",
    "content": "content", "character/content": "content",
    "character-content": "content", "dev-content": "content",
}
REALERT_SECONDS = 15 * 60
_TERMINAL_EXPECTATION_STATES = {
    "done", "completed", "complete", "cleared", "closed", "cancelled",
    "canceled", "terminal", "idle",
}


def normalize_role(raw) -> str:
    text = str(raw or "").strip().lower()
    return _ROLE_ALIASES.get(text, text)


def parse_status_body(body) -> dict:
    """STATUS #15 body -> {status_seq, roles}. Raises ValueError if the
    body does not parse as STATUS (no agent-status seq, or no role line
    carrying a state). Missing individual roles stay absent, which
    evaluate() reads as unknown state -> silence for that role."""
    if not isinstance(body, str) or not body.strip():
        raise ValueError("empty STATUS body")
    match = re.search(r"agent-status:\s*seq=(\d+)", body)
    if not match:
        raise ValueError("STATUS body has no agent-status seq")
    roles = {}
    for label, role in ROLE_LABELS.items():
        line = re.search(r"^" + re.escape(label) + r":\s*(.*)$",
                         body, flags=re.MULTILINE)
        if not line:
            continue
        state = re.search(r"state:([^\s;]+)", line.group(1))
        if state:
            roles[role] = state.group(1)
    if not roles:
        raise ValueError("STATUS body has no role state lines")
    return {"status_seq": int(match.group(1)), "roles": roles}


def _unwrap_list(raw, keys, what):
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        for key in keys:
            if key in raw:
                if not isinstance(raw[key], list):
                    raise ValueError(f"{what}.{key} is not a list")
                return raw[key]
        # Mapping form: {event_id|role: item, ...}
        values = list(raw.values())
        if values and all(isinstance(v, dict) for v in values):
            return values
        if not raw:
            return []
    raise ValueError(f"malformed {what}")


def normalize_queue(raw) -> list:
    """Next-queue JSON -> canonical queue items. An item is ready only
    when its status is exactly "ready" (a present non-ready status wins
    over a stray ready flag); without a status, a truthy ready flag is
    honoured. Malformed items raise: the adapter fails safe silent."""
    raw_items = _unwrap_list(raw, ("queue", "items", "next_queue",
                                   "next-queue", "data"), "queue")
    # Same fail-closed rule as the gate: only a unique, schema-valid
    # referenced record can satisfy blocked_by; a duplicate or
    # schema-invalid blocker record is unsatisfied in either order.
    by_key, known_keys = _canonical_by_key(raw_items)
    items = []
    for item in raw_items:
        if not isinstance(item, dict):
            raise ValueError("queue item is not an object")
        role = normalize_role(item.get("role") or item.get("owner")
                              or item.get("assignee") or item.get("label"))
        if not role:
            raise ValueError("queue item has no role")
        status = item.get("status", item.get("state"))
        if status is not None:
            ready = str(status).strip().lower() == "ready"
        else:
            ready = bool(item.get("ready"))
        blocked_by = item.get("blocked_by")
        if blocked_by is not None:
            if not isinstance(blocked_by, list):
                raise ValueError("queue item blocked_by is not a list")
            # Approved-plan gate: ready on paper but blocked_by not
            # satisfied on positive evidence is not ready to alert.
            if ready and not all(
                    _blocker_satisfied(entry, by_key, known_keys)
                    for entry in blocked_by):
                ready = False
        items.append({
            "role": role, "ready": ready,
            "work_key": item.get("work_key"),
            "event_id": item.get("event_id"),
            "issue": item.get("issue"),
            "id": item.get("id"),
            "status": (str(status).strip().lower()
                       if status is not None else None),
            "owner": _item_owner(item) or None,
            "blocked_by": ([_blocker_key(e) for e in blocked_by]
                           if isinstance(blocked_by, list) else None),
            "deadline": item.get("deadline"),
            "review_at": item.get("review_at"),
            "evidence_gate": item.get("evidence_gate"),
        })
    return items


def normalize_expectations(raw) -> list:
    """Expectations registry JSON -> canonical expectations. Presence in
    the registry means armed: an expectation without a state, or with
    an unrecognised state, is treated as active (blocks the alert,
    fail-safe); only an explicitly terminal state stops blocking."""
    expectations = []
    for exp in _unwrap_list(raw, ("expectations", "items", "data"),
                            "expectations"):
        if not isinstance(exp, dict):
            raise ValueError("expectation is not an object")
        role = normalize_role(exp.get("role") or exp.get("owner")
                              or exp.get("label"))
        if not role:
            raise ValueError("expectation has no role")
        raw_state = exp.get("state", exp.get("status"))
        state = normalize_state(raw_state) if raw_state else ""
        if state in _TERMINAL_EXPECTATION_STATES:
            state = "done"
        elif state not in EXPECTATION_ACTIVE_STATES:
            state = "working"
        expectations.append({"role": role, "state": state,
                             "event_id": exp.get("event_id")})
    return expectations


def build_snapshot(status_body, queue_raw, expectations_raw) -> dict:
    parsed = parse_status_body(status_body)
    return {
        "status_seq": parsed["status_seq"],
        "roles": parsed["roles"],
        "queue": normalize_queue(queue_raw),
        "expectations": normalize_expectations(expectations_raw),
    }


def evaluate_adapter(snapshot: dict, state: dict | None = None,
                     now: float | None = None) -> dict:
    """One deployed-hook poll. Pure: inputs are not mutated.

    Returns {source, alerts, status_seq, state, observations, stale}.
    The caller persists state (unless --dry-run). Canonical permanent
    dedupe is bypassed for candidate detection (alerted=[]) because
    the adapter owns throttling: two consecutive polls with the same
    ready-set before the first alert, then re-alert every 15 minutes
    while the same work stays ready+idle."""
    now = time.time() if now is None else float(now)
    state = json.loads(json.dumps(state or {}))
    if not isinstance(state, dict):
        raise ValueError("adapter state is not an object")
    adapter = state.get("adapter") or {}
    if not isinstance(adapter, dict):
        raise ValueError("adapter state.adapter is not an object")
    watermark = int(state.get("status_seq_watermark", 0))
    status_seq = int(snapshot.get("status_seq", 0))

    result = evaluate(snapshot, {"alerted": [],
                                 "status_seq_watermark": watermark})
    if result["stale"]:
        # Stale STATUS proves nothing: silence, state untouched.
        return {"source": "idle_guard", "alerts": [],
                "status_seq": status_seq, "state": state,
                "observations": result["observations"], "stale": True}

    candidates = result["alerts"]
    ready_set = sorted(a["dedupe_key"] for a in candidates)
    pending_set = adapter.get("pending_ready_set") or []
    pending_count = int(adapter.get("pending_count", 0))
    if ready_set and ready_set == pending_set:
        pending_count += 1
    elif ready_set:
        pending_count = 1
    else:
        pending_count = 0
    last_alert_at = dict(adapter.get("last_alert_at") or {})

    alerts = []
    if pending_count >= 2:
        for alert in candidates:
            last = last_alert_at.get(alert["dedupe_key"])
            if last is None or now - float(last) >= REALERT_SECONDS:
                alerts.append(alert)
                last_alert_at[alert["dedupe_key"]] = now

    new_state = {
        **state,
        "alerted": sorted(set(state.get("alerted", []))
                          | {a["dedupe_key"] for a in alerts}),
        "status_seq_watermark": max(watermark, status_seq),
        "adapter": {
            "pending_ready_set": ready_set,
            "pending_count": pending_count,
            "last_alert_at": last_alert_at,
            "last_poll_at": now,
        },
    }
    return {"source": "idle_guard", "alerts": alerts,
            "status_seq": status_seq, "state": new_state,
            "observations": result["observations"], "stale": False}


def _read_json_file(path, what):
    if path is None:
        return []
    return json.loads(Path(path).read_text(encoding="utf-8"))


def run_adapter(status_file, queue_file=None, expectations_file=None,
                state_file=None, dry_run=False, now=None):
    """Deployed-hook entry point. Returns (payload, exit_code) where
    payload is exactly {source, alerts, status_seq}. Any malformed
    input fails safe: silence, exit 0, state file untouched."""
    status_seq = 0
    try:
        body = Path(status_file).read_text(encoding="utf-8")
        seq_match = re.search(r"agent-status:\s*seq=(\d+)", body)
        if seq_match:
            status_seq = int(seq_match.group(1))
        snapshot = build_snapshot(
            body,
            _read_json_file(queue_file, "queue"),
            _read_json_file(expectations_file, "expectations"))
        status_seq = snapshot["status_seq"]
        state = {}
        if state_file and Path(state_file).exists():
            state = json.loads(Path(state_file).read_text(encoding="utf-8"))
            if not isinstance(state, dict):
                raise ValueError("state file is not a JSON object")
        result = evaluate_adapter(snapshot, state, now=now)
    except Exception:
        return ({"source": "idle_guard", "alerts": [],
                 "status_seq": status_seq}, 0)
    if state_file and not dry_run and not result["stale"]:
        Path(state_file).write_text(
            json.dumps(result["state"], ensure_ascii=False, indent=2,
                       sort_keys=True) + "\n", encoding="utf-8")
    payload = {"source": "idle_guard", "alerts": result["alerts"],
               "status_seq": result["status_seq"]}
    return payload, (10 if result["alerts"] else 0)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--snapshot", help="JSON snapshot file (default: stdin)")
    p.add_argument("--state", help="JSON state file to read/persist")
    p.add_argument("--dry-run", action="store_true",
                   help="replay contract fixture, or evaluate without "
                        "persisting state")
    p.add_argument("--benchmark", action="store_true",
                   help="print median evaluate() overhead and exit")
    p.add_argument("--status-file",
                   help="deployed-hook adapter: STATUS #15 body file; "
                        "with --queue/--expectations/--state, prints "
                        "{source,alerts,status_seq}, exit 10 on alert")
    p.add_argument("--queue", help="adapter: next-queue JSON file")
    p.add_argument("--expectations",
                   help="adapter: expectations registry JSON file")
    p.add_argument("--now", type=float,
                   help="adapter: epoch seconds override (replay/tests)")
    p.add_argument("--idle-backlog",
                   help="idle-with-backlog gate: JSON file "
                        "{snapshot, state, now, threshold_seconds, "
                        "poll_interval_seconds}; exit 2 invalid, "
                        "10 action, 0 otherwise")
    p.add_argument("--reconcile",
                   help="approved-plan reconciliation: JSON file "
                        "{queue, approved, now, state} or a queue "
                        "list; exit 2 invalid, 10 stale/dropped "
                        "alert, 0 otherwise")
    args = p.parse_args()

    if args.status_file:
        payload, code = run_adapter(
            args.status_file, queue_file=args.queue,
            expectations_file=args.expectations, state_file=args.state,
            dry_run=args.dry_run, now=args.now)
        print(json.dumps(payload, ensure_ascii=False))
        return code

    if args.idle_backlog:
        try:
            payload = json.loads(
                Path(args.idle_backlog).read_text(encoding="utf-8"))
            result = evaluate_idle_with_backlog(
                payload.get("snapshot") or {},
                state=payload.get("state"),
                now=payload.get("now"),
                threshold_seconds=payload.get(
                    "threshold_seconds",
                    IDLE_WITH_BACKLOG_THRESHOLD_SECONDS),
                poll_interval_seconds=payload.get(
                    "poll_interval_seconds", 60))
        except Exception:
            result = {"valid": False,
                      "errors": [{"code": "malformed_input",
                                  "field": "idle_backlog"}],
                      "actions": [], "observations": []}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if not result["valid"]:
            return 2
        return 10 if result["actions"] else 0

    if args.reconcile:
        try:
            payload = json.loads(
                Path(args.reconcile).read_text(encoding="utf-8"))
            if isinstance(payload, dict) and (
                    "queue" in payload or "approved" in payload):
                result = reconcile_approved_plan(
                    payload.get("queue") or [],
                    approved=payload.get("approved"),
                    now=payload.get("now"),
                    state=payload.get("state"))
            else:
                result = reconcile_approved_plan(payload)
        except Exception:
            result = {"valid": False,
                      "errors": [{"code": "malformed_input",
                                  "index": None, "work_key": None,
                                  "field": "reconcile"}],
                      "ready_items": [], "blocked_items": [],
                      "stale_alerts": [], "dropped_alerts": []}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if not result["valid"]:
            return 2
        return 10 if (result["stale_alerts"]
                      or result["dropped_alerts"]) else 0

    if args.benchmark:
        print(json.dumps(benchmark(), ensure_ascii=False, indent=2))
        return 0
    if args.dry_run and not args.snapshot:
        print(json.dumps(dry_run_replay(), ensure_ascii=False, indent=2))
        return 0

    raw = (Path(args.snapshot).read_text(encoding="utf-8")
           if args.snapshot else sys.stdin.read())
    snapshot = json.loads(raw)
    state = {}
    if args.state and Path(args.state).exists():
        state = json.loads(Path(args.state).read_text(encoding="utf-8"))
    result = evaluate(snapshot, state)
    if args.state and not args.dry_run:
        Path(args.state).write_text(
            json.dumps(result["state"], ensure_ascii=False, indent=2,
                       sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
