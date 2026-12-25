"""Lifecycle continuation state machine + fault injection (Issue #141).

Pure, deterministic core for the segment where a worker run stops after
CLAIM/heartbeat and nobody can tell whether it is working, waiting on a
dependency, suppressed by dedupe, or dead.  It models exactly one
assignment lifecycle

    assigned -> claimed -> working -> checkpoint -> done | blocked

plus the watchdog contract around it:

- silence is measured from the last *progress-bearing* event (a CLAIM,
  or a heartbeat/checkpoint whose ``progress_fingerprint`` changed);
  an empty or fingerprint-identical heartbeat never resets the clock,
  so dedupe-suppressed heartbeats cannot mask a stall;
- a heartbeat that declares ``waiting_dependency`` with a future
  ``dependency_deadline`` is healthy waiting, not a stall, until that
  deadline passes; renewing that wait with the same fingerprint is
  not new progress: it neither resets the ping budget/clock nor
  extends the dependency deadline, so repeated renewals cannot park
  the assignment indefinitely;
- an event dated after ``now`` is ``invalid_trace``: a future-dated
  claim/heartbeat must never read as healthy with negative silence;
- the watchdog may ping at most ``MAX_PINGS`` (2) times per silence
  episode; only after both pings went unanswered by progress may it
  take over, and takeover always mints ``fence + 1`` so the previous
  owner is fenced: later events from the old run/fence are rejected as
  ``stale_fence`` and a second takeover for the same episode is refused
  (no duplicate ownership).

No network, no secrets, no I/O: callers feed events parsed from GitHub
comments / bell EVENT.txt / STATUS.  Malformed input fails closed as
``invalid_trace`` instead of being read as healthy.  Until QA PASS +
merge + deployed sync this is evidence/design, not a claim that the
production watchdog already behaves this way; production causes that
are not in the trace stay ``unknown``.
"""
from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta

STATES = (
    "assigned", "claimed", "working", "checkpoint", "waiting_dependency",
    "done", "blocked",
)
TERMINAL = ("done", "blocked")

# Event kinds a trace may contain.  ``ping``/``takeover`` are watchdog
# actions recorded in the same trace so the ping budget and the fence
# history are auditable; ``heartbeat_suppressed`` records a heartbeat
# that dedupe refused to post (evidence, never progress).
KINDS = (
    "assigned", "claim", "heartbeat", "checkpoint", "done", "blocked",
    "ping", "takeover", "heartbeat_suppressed",
)

HEARTBEAT_DEADLINE_S = 300   # last progress -> next progress
PING_INTERVAL_S = 180        # minimum spacing between watchdog pings
MAX_PINGS = 2                # per silence episode, then takeover only

# Legal worker transitions: kind -> states it may be recorded from.
_TRANSITIONS = {
    "claim": ("assigned",),
    "heartbeat": ("claimed", "working", "checkpoint", "waiting_dependency"),
    "checkpoint": ("claimed", "working", "checkpoint", "waiting_dependency"),
    "done": ("claimed", "working", "checkpoint", "waiting_dependency"),
    "blocked": ("claimed", "working", "checkpoint", "waiting_dependency"),
}


def _parse(ts):
    """Parse an ISO-8601 timestamp; return None when malformed/naive."""
    if isinstance(ts, datetime):
        return ts if ts.tzinfo is not None else None
    if not isinstance(ts, str) or not ts.strip():
        return None
    try:
        parsed = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _is_positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


@dataclass
class ContinuationEvent:
    kind: str
    at: object                       # ISO-8601 str (with timezone)
    run_id: str = ""
    fence: int = 1
    fields: dict = field(default_factory=dict)


def _progress_fingerprint(event):
    """Fingerprint proving new progress, or None for an empty heartbeat."""
    fields = event.fields if isinstance(event.fields, dict) else {}
    fingerprint = fields.get("progress_fingerprint")
    if isinstance(fingerprint, str) and fingerprint.strip():
        return fingerprint.strip()
    progress = fields.get("progress")
    if isinstance(progress, str) and progress.strip():
        return "progress:" + progress.strip()
    if isinstance(progress, (int, float)) and not isinstance(progress, bool) \
            and math.isfinite(progress) and progress > 0:
        return f"progress:{progress}"
    return None


def _acceptance_value_ok(value):
    """True only for a non-empty acceptance value, recursively.

    Nested empty containers and whitespace-only strings are missing
    evidence, not a completed acceptance item: ``{"a": {"b": []}}``,
    ``{"a": "  "}`` and ``{"a": [None]}`` all fail closed.
    """
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        return bool(value) and all(
            _acceptance_value_ok(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return bool(value) and all(
            _acceptance_value_ok(item) for item in value)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return math.isfinite(value) and value != 0
    return value is not None


def evaluate(events, now):
    """Evaluate one assignment trace at ``now``.

    Returns a dict with ``classification``, ``state``, ``segment`` (the
    exact lifecycle segment that is stuck, when any), ``watchdog_action``
    (``none``/``ping``/``takeover``/``escalate``/``fence_stale_owner``),
    ``pings_used``/``pings_remaining`` for the current silence episode,
    ``owner_run_id``, ``fence``, ``next_deadline``, ``silence_seconds``,
    ``errors`` and ``evidence``.  Every non-terminal classification has
    a concrete next action and deadline: nothing waits forever.
    """
    errors = []
    now_ts = _parse(now)
    if now_ts is None:
        errors.append("malformed_now")
    if not isinstance(events, (list, tuple)) or not events:
        errors.append("empty_trace")
        events = []

    state = "assigned"
    owner = None            # run_id that owns the current fence
    fence = None
    last_progress_at = None
    last_progress_kind = None
    last_fingerprint = None
    dependency_deadline = None
    pings = []              # ping timestamps in the current episode
    suppressed = 0          # dedupe-suppressed heartbeats this episode
    prev_ts = None
    seen_assigned = False

    for index, event in enumerate(events):
        if not isinstance(event, ContinuationEvent):
            errors.append(f"malformed_event:{index}")
            continue
        ts = _parse(event.at)
        if ts is None:
            errors.append(f"malformed_timestamp:{index}")
            continue
        if prev_ts is not None and ts < prev_ts:
            errors.append(f"timestamp_regression:{index}")
        prev_ts = ts
        if now_ts is not None and ts > now_ts:
            # Future-dated event: never healthy, never negative
            # silence masking a stall.  Fail closed and skip it so it
            # cannot move state, the silence clock or the ping budget.
            errors.append(f"future_timestamp:{index}")
            continue
        if event.kind not in KINDS:
            errors.append(f"unknown_kind:{event.kind}")
            continue
        if not _is_positive_int(event.fence):
            errors.append(f"malformed_fence:{index}")
            continue
        fields = event.fields if isinstance(event.fields, dict) else {}

        if event.kind == "assigned":
            if seen_assigned or index != 0:
                errors.append("duplicate_assigned")
            seen_assigned = True
            continue
        if not seen_assigned:
            errors.append("missing_assigned")
            seen_assigned = True  # report once, keep classifying

        if event.kind == "ping":
            if state in TERMINAL:
                errors.append("ping_after_terminal")
            elif last_progress_at is None:
                errors.append("ping_before_claim")
            elif pings and (ts - pings[-1]).total_seconds() < PING_INTERVAL_S:
                errors.append("ping_too_soon")
            else:
                pings.append(ts)
                if len(pings) > MAX_PINGS:
                    errors.append("ping_budget_exceeded")
            continue

        if event.kind == "takeover":
            new_owner = event.run_id
            if state in TERMINAL:
                errors.append("takeover_after_terminal")
            elif owner is None:
                errors.append("takeover_without_claim")
            elif len(pings) < MAX_PINGS:
                # Takeover before the ping budget is spent would race a
                # possibly-alive owner: refused, ownership unchanged.
                errors.append("takeover_before_ping_budget")
            elif event.fence != fence + 1:
                errors.append("takeover_fence_not_incremented")
            elif not new_owner or new_owner == owner:
                errors.append("takeover_same_owner")
            else:
                owner, fence = new_owner, event.fence
                state = "claimed"
                # The new owner starts a fresh silence episode; its
                # CLAIM-equivalent progress clock starts at takeover.
                last_progress_at, last_progress_kind = ts, "takeover"
                last_fingerprint = None
                dependency_deadline = None
                pings, suppressed = [], 0
            continue

        if event.kind == "heartbeat_suppressed":
            # Dedupe refused this heartbeat.  It is evidence about the
            # dedupe segment only: never progress, never resets silence.
            suppressed += 1
            continue

        # Worker lifecycle events from here on.
        if state in TERMINAL:
            errors.append(f"event_after_terminal:{event.kind}")
            continue
        if event.kind == "claim":
            if state != "assigned":
                errors.append("duplicate_claim")
                continue
            if not event.run_id:
                errors.append("claim_missing_run_id")
                continue
            owner, fence = event.run_id, event.fence
            state = "claimed"
            last_progress_at, last_progress_kind = ts, "claim"
            continue

        # heartbeat / checkpoint / done / blocked must come from the
        # current owner at the current fence; anything else is a fenced
        # duplicate loser trying to keep writing.
        if owner is None:
            errors.append(f"{event.kind}_before_claim")
            continue
        if event.fence != fence or event.run_id != owner:
            errors.append(f"stale_fence:{event.kind}")
            continue
        if state not in _TRANSITIONS[event.kind]:
            errors.append(f"invalid_transition:{state}->{event.kind}")
            continue

        if event.kind in ("heartbeat", "checkpoint"):
            fingerprint = _progress_fingerprint(event)
            waiting = fields.get("waiting_dependency")
            dep_deadline = _parse(fields.get("dependency_deadline"))
            if waiting:
                if dep_deadline is None:
                    errors.append("waiting_dependency_without_deadline")
                    continue
                if dep_deadline <= ts:
                    # The deadline must be in the future relative to
                    # the event declaring the wait; an already-past
                    # deadline is not a bounded wait.
                    errors.append("dependency_deadline_not_future")
                    continue
                blocker = fields.get("blocker")
                if not fingerprint and not (isinstance(blocker, str)
                                            and blocker.strip()):
                    # A bare "waiting" claim with no evidence must not
                    # park the assignment until an arbitrary deadline.
                    errors.append("waiting_dependency_without_evidence")
                    continue
                wait_fingerprint = fingerprint or (
                    "blocker:" + blocker.strip())
                if state == "waiting_dependency" \
                        and wait_fingerprint == last_fingerprint:
                    # Same-fingerprint renew: not new progress.  It
                    # must not reset the ping budget or the silence
                    # clock, and must not extend the dependency
                    # deadline, or repeated renewals park the
                    # assignment indefinitely past both pings.
                    suppressed += 1
                    continue
                state = "waiting_dependency"
                dependency_deadline = dep_deadline
                # Declaring a bounded, evidenced wait moves the silence
                # clock to the dependency deadline.
                last_progress_at, last_progress_kind = ts, event.kind
                last_fingerprint = wait_fingerprint
                pings, suppressed = [], 0
                continue
            if fingerprint is None:
                errors.append(f"empty_{event.kind}")
                continue
            if fingerprint == last_fingerprint:
                # Same fingerprint re-posted (or dedupe replay): not new
                # progress, silence keeps running from real progress.
                suppressed += 1
                continue
            state = "working" if event.kind == "heartbeat" else "checkpoint"
            dependency_deadline = None
            last_progress_at, last_progress_kind = ts, event.kind
            last_fingerprint = fingerprint
            pings, suppressed = [], 0
        elif event.kind == "done":
            acceptance = fields.get("acceptance_map")
            if not isinstance(acceptance, dict) or not acceptance or any(
                    not _acceptance_value_ok(v)
                    for v in acceptance.values()):
                errors.append("done_missing_acceptance_map")
                continue
            state = "done"
            last_progress_at, last_progress_kind = ts, "done"
        elif event.kind == "blocked":
            blocker = fields.get("blocker")
            if not isinstance(blocker, str) or not blocker.strip():
                errors.append("blocked_missing_blocker")
                continue
            state = "blocked"
            last_progress_at, last_progress_kind = ts, "blocked"

    result = {
        "state": state,
        "owner_run_id": owner,
        "fence": fence,
        "pings_used": len(pings),
        "pings_remaining": max(0, MAX_PINGS - len(pings)),
        "suppressed_heartbeats": suppressed,
        "errors": errors,
        "evidence": {
            "last_progress_kind": last_progress_kind,
            "last_progress_at": last_progress_at.isoformat()
            if last_progress_at else None,
            "dependency_deadline": dependency_deadline.isoformat()
            if dependency_deadline else None,
        },
    }

    fatal = [e for e in errors if not e.startswith("stale_fence:")]
    if errors and (fatal or now_ts is None):
        # A stale-fence write alone does not invalidate the owner's
        # trace; it is fenced and reported.  Everything else fails
        # closed: never read a malformed trace as healthy.
        if fatal:
            result.update(classification="invalid_trace", segment=state,
                          watchdog_action="escalate",
                          next_deadline=now_ts.isoformat() if now_ts else None,
                          silence_seconds=None)
            return result
    if now_ts is None:
        result.update(classification="invalid_trace", segment=state,
                      watchdog_action="escalate", next_deadline=None,
                      silence_seconds=None)
        return result
    if any(e.startswith("stale_fence:") for e in errors) and state not in TERMINAL:
        result["fenced_stale_owner"] = True

    if state == "done":
        result.update(classification="completed", segment="done",
                      watchdog_action="none", next_deadline=None,
                      silence_seconds=0)
        return result
    if state == "blocked":
        result.update(classification="blocked", segment="blocked",
                      watchdog_action="escalate",
                      next_deadline=(last_progress_at + timedelta(seconds=900)
                                     ).isoformat(),
                      silence_seconds=0)
        return result
    if owner is None:
        result.update(classification="no_claim", segment="assigned",
                      watchdog_action="ping",
                      next_deadline=now_ts.isoformat(), silence_seconds=None)
        return result

    silence = (now_ts - last_progress_at).total_seconds()
    result["silence_seconds"] = silence

    if state == "waiting_dependency" and dependency_deadline is not None \
            and now_ts <= dependency_deadline:
        result.update(classification="waiting_dependency",
                      segment="waiting_dependency", watchdog_action="none",
                      next_deadline=dependency_deadline.isoformat())
        return result

    overdue = silence > HEARTBEAT_DEADLINE_S or (
        state == "waiting_dependency" and dependency_deadline is not None
        and now_ts > dependency_deadline)
    if not overdue:
        result.update(
            classification="healthy_working", segment=state,
            watchdog_action="none",
            next_deadline=(last_progress_at
                           + timedelta(seconds=HEARTBEAT_DEADLINE_S)
                           ).isoformat())
        return result

    # Stalled: name the exact segment instead of generic silence.
    if state == "waiting_dependency":
        classification, segment = "dependency_overdue", "waiting_dependency"
    elif suppressed and last_progress_kind in ("claim", "heartbeat",
                                               "checkpoint", "takeover"):
        classification = "dedupe_blocked_heartbeat"
        segment = "heartbeat"
    elif last_progress_kind == "claim":
        classification, segment = "stalled_after_claim", "claim"
    elif last_progress_kind == "takeover":
        classification, segment = "stalled_after_takeover", "claim"
    else:
        classification, segment = "stalled_after_heartbeat", "heartbeat"

    if len(pings) >= MAX_PINGS:
        # Both pings unanswered by progress: takeover is the only
        # remaining watchdog move, with a fresh fence.
        action = "takeover"
        deadline = now_ts
        result["takeover_fence"] = fence + 1
    elif pings and (now_ts - pings[-1]).total_seconds() < PING_INTERVAL_S:
        action = "none"
        deadline = pings[-1] + timedelta(seconds=PING_INTERVAL_S)
    else:
        action = "ping"
        deadline = now_ts
    result.update(classification=classification, segment=segment,
                  watchdog_action=action, next_deadline=deadline.isoformat())
    return result


def takeover_event(events, now, new_run_id):
    """Return the takeover event the watchdog may record, or None.

    Refuses (None) unless ``evaluate`` says the ping budget is spent
    with no progress: this is the no-duplicate-ownership gate.
    """
    verdict = evaluate(events, now)
    if verdict["watchdog_action"] != "takeover":
        return None
    return ContinuationEvent(
        kind="takeover", at=now, run_id=new_run_id,
        fence=verdict["takeover_fence"],
        fields={"previous_owner": verdict["owner_run_id"],
                "previous_fence": verdict["fence"],
                "pings_used": verdict["pings_used"]})


def _ev(kind, minute, run="run-a", fence=1, **fields):
    return ContinuationEvent(
        kind=kind, at=f"2026-12-25T23:{minute:02d}:00+07:00",
        run_id=run, fence=fence, fields=fields)


def fault_injection_scenarios():
    """Named fault traces with the classification/action each must yield.

    Times are minutes after 23:00+07; ``now`` is the evaluation instant.
    These are the ASSIGN cases: stop after CLAIM, stop after heartbeat,
    waiting dependency, dedupe-blocked heartbeat, ping budget then
    fenced takeover, plus the healthy/terminal controls.
    """
    base = [_ev("assigned", 0, run=""), _ev("claim", 1)]
    beat = _ev("heartbeat", 3, progress_fingerprint="fp-1")
    return [
        {"name": "healthy_claim_heartbeat_checkpoint_done",
         "events": base + [beat,
                           _ev("checkpoint", 5, progress_fingerprint="fp-2"),
                           _ev("done", 7, acceptance_map={"pr": "#1"})],
         "now": "2026-12-25T23:08:00+07:00",
         "classification": "completed", "watchdog_action": "none"},
        {"name": "stop_after_claim_ping",
         "events": list(base), "now": "2026-12-25T23:07:00+07:00",
         "classification": "stalled_after_claim", "watchdog_action": "ping"},
        {"name": "stop_after_heartbeat_ping",
         "events": base + [beat], "now": "2026-12-25T23:09:00+07:00",
         "classification": "stalled_after_heartbeat",
         "watchdog_action": "ping"},
        {"name": "waiting_dependency_within_deadline",
         "events": base + [beat, _ev(
             "heartbeat", 4, progress_fingerprint="fp-wait",
             waiting_dependency=True, blocker="QA verdict PR #228",
             dependency_deadline="2026-12-26T00:30:00+07:00")],
         "now": "2026-12-25T23:40:00+07:00",
         "classification": "waiting_dependency", "watchdog_action": "none"},
        {"name": "waiting_dependency_overdue",
         "events": base + [beat, _ev(
             "heartbeat", 4, progress_fingerprint="fp-wait",
             waiting_dependency=True, blocker="QA verdict PR #228",
             dependency_deadline="2026-12-25T23:20:00+07:00")],
         "now": "2026-12-25T23:40:00+07:00",
         "classification": "dependency_overdue", "watchdog_action": "ping"},
        {"name": "dedupe_blocked_heartbeat",
         "events": base + [beat,
                           _ev("heartbeat_suppressed", 5),
                           _ev("heartbeat", 6, progress_fingerprint="fp-1")],
         "now": "2026-12-25T23:10:00+07:00",
         "classification": "dedupe_blocked_heartbeat",
         "watchdog_action": "ping"},
        {"name": "two_pings_then_takeover_fence",
         "events": base + [_ev("ping", 7, run="watchdog"),
                           _ev("ping", 10, run="watchdog")],
         "now": "2026-12-25T23:13:00+07:00",
         "classification": "stalled_after_claim",
         "watchdog_action": "takeover"},
        {"name": "blocked_terminal_escalates",
         "events": base + [beat, _ev("blocked", 5, blocker="no SDK")],
         "now": "2026-12-25T23:06:00+07:00",
         "classification": "blocked", "watchdog_action": "escalate"},
        {"name": "waiting_renew_same_fingerprint_keeps_takeover",
         "events": base + [
             _ev("heartbeat", 3, progress_fingerprint="w",
                 waiting_dependency=True, blocker="QA verdict",
                 dependency_deadline="2026-12-25T23:10:00+07:00"),
             _ev("ping", 11, run="watchdog"),
             _ev("ping", 14, run="watchdog"),
             _ev("heartbeat", 15, progress_fingerprint="w",
                 waiting_dependency=True, blocker="QA verdict",
                 dependency_deadline="2026-12-25T23:40:00+07:00")],
         "now": "2026-12-25T23:16:00+07:00",
         "classification": "dependency_overdue",
         "watchdog_action": "takeover"},
        {"name": "future_dated_heartbeat_invalid",
         "events": base + [_ev("heartbeat", 30,
                               progress_fingerprint="fp-future")],
         "now": "2026-12-25T23:02:00+07:00",
         "classification": "invalid_trace", "watchdog_action": "escalate"},
        {"name": "done_nested_empty_acceptance_invalid",
         "events": base + [beat, _ev(
             "done", 5, acceptance_map={"a": {"b": []}})],
         "now": "2026-12-25T23:06:00+07:00",
         "classification": "invalid_trace", "watchdog_action": "escalate"},
    ]


def run_fault_injection():
    """Run every scenario; return per-scenario pass/fail evidence."""
    results = []
    for scenario in fault_injection_scenarios():
        verdict = evaluate(scenario["events"], scenario["now"])
        ok = verdict["classification"] == scenario["classification"] \
            and verdict["watchdog_action"] == scenario["watchdog_action"]
        results.append({"name": scenario["name"], "ok": ok,
                        "classification": verdict["classification"],
                        "watchdog_action": verdict["watchdog_action"]})
    return results


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        outcomes = run_fault_injection()
        print(json.dumps(outcomes, indent=2))
        sys.exit(0 if all(o["ok"] for o in outcomes) else 1)
    print(__doc__)
