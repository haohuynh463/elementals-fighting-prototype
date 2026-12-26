#!/usr/bin/env python3
"""Exhaustive fault-injection / state-machine simulator for assignments.

Issue #141, event gameplay-fault-injection-state-machine-20261225-1606.

Problem this guards against: a worker goes silent after ASSIGN/CLAIM (the
real QA-after-CLAIM silence of 2026-12-25) and nobody can tell which stage
broke, because several assignment states had no deadline and no defined
coordinator action -- they could hang silently until a human noticed.

Contract enforced here (pure functions, no I/O, deterministic):

* Every non-terminal assignment state has a deadline and a deterministic
  coordinator action when that deadline passes. There is no state whose
  overdue action is "wait silently".
* The coordinator pings at most ``MAX_PINGS`` (2) times per overdue stage,
  then escalates to Lead/Hao. It never waits for a human/AI Lead to notice.
* A run that ends without DONE/BLOCKED/HANDOFF produces an incident
  immediately, classified by the stage it died in.
* Duplicate traces are suppressed (counted, never re-acted on), stale
  STATUS forces a reconcile action, and trace-ingest lag gets one bounded
  grace window before the stage is treated as truly overdue.
* ``verify_matrix()`` enumerates every (state x fault x ping_count)
  combination and proves each one resolves to a defined action within its
  deadline; ``simulate(fault)`` replays each named fault on a virtual clock
  and returns the exact action timeline.

This module is a simulator/specification: it does not post comments, ring
bells, or wake workers. Wiring it into the production watchdog/coordinator
is a separate slice (Dev-Platform observability); until QA PASS + merge +
sync, nothing here claims the silent-hang incident class is closed.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from dataclasses import dataclass, field

MAX_PINGS = 2

# Assignment lifecycle states. Terminal states need no coordinator action.
ASSIGNED = "assigned"      # ASSIGN posted, no ACK/CLAIM trace yet
CLAIMED = "claimed"        # CLAIM trace seen, no heartbeat/checkpoint yet
WORKING = "working"        # heartbeat/checkpoint traces flowing
DONE = "done"
BLOCKED = "blocked"
HANDOFF = "handoff"
ESCALATED = "escalated"    # coordinator escalated to Lead/Hao (terminal here)

STATES = (ASSIGNED, CLAIMED, WORKING, DONE, BLOCKED, HANDOFF, ESCALATED)
TERMINAL_STATES = frozenset({DONE, BLOCKED, HANDOFF, ESCALATED})
ACTIVE_STATES = tuple(s for s in STATES if s not in TERMINAL_STATES)

# Coordinator actions. Every overdue decision returns exactly one of these.
ACT_NONE = "none"                        # not overdue yet
ACT_PING = "ping"                        # ping worker (ping_count < MAX_PINGS)
ACT_ESCALATE = "escalate_lead_hao"       # pings exhausted -> Lead/Hao
ACT_INCIDENT = "incident_run_ended"      # run ended with no terminal report
ACT_RECONCILE = "reconcile_stale_status"  # STATUS too old to trust
ACT_WAIT_TRACE = "wait_trace_window"     # one bounded trace-lag grace window
ACT_SUPPRESS = "suppress_duplicate"      # duplicate trace, counted only

ACTIONS = (
    ACT_NONE, ACT_PING, ACT_ESCALATE, ACT_INCIDENT,
    ACT_RECONCILE, ACT_WAIT_TRACE, ACT_SUPPRESS,
)

# Named faults injected by simulate()/verify_matrix().
FAULT_NONE = "none"
FAULT_NO_ACK = "worker_forgets_ack_claim"
FAULT_NO_HEARTBEAT = "worker_forgets_heartbeat"
FAULT_NO_DONE = "worker_forgets_done"
FAULT_DUPLICATE = "duplicate_trace"
FAULT_STALE_STATUS = "stale_status"
FAULT_TRACE_LAG = "trace_ingest_lag"
FAULT_PING_NO_WAKE = "ping_does_not_wake"
FAULT_RUN_ENDED = "run_ends_midway"
FAULT_BLOCKED_UNREPORTED = "blocked_not_reported"

FAULTS = (
    FAULT_NONE, FAULT_NO_ACK, FAULT_NO_HEARTBEAT, FAULT_NO_DONE,
    FAULT_DUPLICATE, FAULT_STALE_STATUS, FAULT_TRACE_LAG,
    FAULT_PING_NO_WAKE, FAULT_RUN_ENDED, FAULT_BLOCKED_UNREPORTED,
)


@dataclass(frozen=True)
class Deadlines:
    """Per-stage deadlines in seconds from assignment start / last trace."""

    ack_s: int = 60            # ASSIGN -> ACK/CLAIM trace
    heartbeat_s: int = 900     # CLAIM/last heartbeat -> next heartbeat
    checkpoint_s: int = 4500   # ASSIGN -> checkpoint trace
    done_s: int = 14400        # ASSIGN -> DONE/BLOCKED/HANDOFF
    ping_interval_s: int = 600  # spacing between coordinator pings
    status_stale_s: int = 3600  # STATUS older than this is not trusted
    trace_lag_grace_s: int = 300  # one bounded grace window for late traces

    def stage_deadline(self, state: str) -> int | None:
        """Seconds a state may sit without a new trace before it is overdue.

        Terminal states return None (no deadline, no action). Every active
        state returns a finite deadline -- that is the no-silent-hang rule.
        """
        return {
            ASSIGNED: self.ack_s,
            CLAIMED: self.heartbeat_s,
            WORKING: self.heartbeat_s,
        }.get(state)


@dataclass
class Assignment:
    event_id: str
    state: str = ASSIGNED
    assigned_at: float = 0.0
    last_trace_at: float = 0.0
    ping_count: int = 0
    last_ping_at: float | None = None
    run_ended: bool = False
    blocked_internally: bool = False  # worker hit a blocker, never reported
    seen_traces: set = field(default_factory=set)
    duplicates_suppressed: int = 0
    trace_grace_used: bool = False


@dataclass(frozen=True)
class Decision:
    action: str
    state: str
    fault: str
    ping_count: int
    overdue_by_s: float
    reason: str


def decide(
    state: str,
    *,
    overdue_by_s: float,
    ping_count: int,
    fault: str = FAULT_NONE,
    run_ended: bool = False,
    status_age_s: float = 0.0,
    trace_lag_s: float = 0.0,
    trace_grace_used: bool = False,
    deadlines: Deadlines = Deadlines(),
) -> Decision:
    """Total decision function: every input combination yields one action.

    Order matters and is deliberate: terminal states never act; a run that
    ended without a terminal report is an incident immediately (no pinging
    a dead run); duplicates are suppressed; stale STATUS reconciles before
    trusting stage ages; trace lag gets exactly one bounded grace window;
    only then does the ping -> ping -> escalate ladder run.
    """
    if state in TERMINAL_STATES:
        return Decision(ACT_NONE, state, fault, ping_count, overdue_by_s,
                        "terminal_state")
    if state not in ACTIVE_STATES:
        raise ValueError(f"unknown state: {state!r}")
    if fault == FAULT_DUPLICATE:
        return Decision(ACT_SUPPRESS, state, fault, ping_count, overdue_by_s,
                        "duplicate_trace_suppressed")
    if run_ended or fault in (FAULT_RUN_ENDED, FAULT_BLOCKED_UNREPORTED):
        reason = ("blocked_not_reported" if fault == FAULT_BLOCKED_UNREPORTED
                  else "run_ended_without_terminal_report")
        return Decision(ACT_INCIDENT, state, fault, ping_count, overdue_by_s,
                        reason)
    if status_age_s > deadlines.status_stale_s or fault == FAULT_STALE_STATUS:
        return Decision(ACT_RECONCILE, state, fault, ping_count, overdue_by_s,
                        "status_stale_reconcile_before_trusting_ages")
    if overdue_by_s <= 0:
        return Decision(ACT_NONE, state, fault, ping_count, overdue_by_s,
                        "within_deadline")
    if (fault == FAULT_TRACE_LAG and not trace_grace_used
            and trace_lag_s <= deadlines.trace_lag_grace_s):
        return Decision(ACT_WAIT_TRACE, state, fault, ping_count, overdue_by_s,
                        "trace_may_still_be_in_flight_one_grace_window")
    if ping_count < MAX_PINGS:
        return Decision(ACT_PING, state, fault, ping_count, overdue_by_s,
                        f"overdue_ping_{ping_count + 1}_of_{MAX_PINGS}")
    return Decision(ACT_ESCALATE, state, fault, ping_count, overdue_by_s,
                    "pings_exhausted_escalate_lead_hao")


def apply_trace(assignment: Assignment, kind: str, at: float) -> Decision:
    """Apply one worker trace; duplicates are suppressed, never re-acted on."""
    key = (assignment.event_id, kind)
    if key in assignment.seen_traces and kind in ("claim", "done", "blocked"):
        assignment.duplicates_suppressed += 1
        return Decision(ACT_SUPPRESS, assignment.state, FAULT_DUPLICATE,
                        assignment.ping_count, 0.0, "duplicate_trace_suppressed")
    assignment.seen_traces.add(key)
    assignment.last_trace_at = at
    assignment.ping_count = 0
    assignment.last_ping_at = None
    assignment.trace_grace_used = False
    assignment.state = {
        "ack": CLAIMED, "claim": CLAIMED,
        "heartbeat": WORKING, "checkpoint": WORKING,
        "done": DONE, "blocked": BLOCKED, "handoff": HANDOFF,
    }[kind]
    return Decision(ACT_NONE, assignment.state, FAULT_NONE, 0, 0.0,
                    f"trace_{kind}_accepted")


def tick(assignment: Assignment, now: float, *,
         status_age_s: float = 0.0, trace_lag_s: float = 0.0,
         deadlines: Deadlines = Deadlines()) -> Decision:
    """One coordinator evaluation of one assignment at virtual time ``now``."""
    stage = deadlines.stage_deadline(assignment.state)
    overdue = 0.0
    if stage is not None:
        overdue = now - assignment.last_trace_at - stage
    # Absolute DONE deadline caps every active state, even a heartbeating one.
    done_overdue = now - assignment.assigned_at - deadlines.done_s
    if assignment.state in ACTIVE_STATES and done_overdue > overdue:
        overdue = done_overdue
    fault = FAULT_NONE
    if assignment.blocked_internally and assignment.run_ended:
        fault = FAULT_BLOCKED_UNREPORTED
    elif assignment.run_ended:
        fault = FAULT_RUN_ENDED
    elif trace_lag_s > 0:
        fault = FAULT_TRACE_LAG
    decision = decide(
        assignment.state, overdue_by_s=overdue,
        ping_count=assignment.ping_count, fault=fault,
        run_ended=assignment.run_ended, status_age_s=status_age_s,
        trace_lag_s=trace_lag_s, trace_grace_used=assignment.trace_grace_used,
        deadlines=deadlines)
    if decision.action == ACT_PING:
        if (assignment.last_ping_at is not None
                and now - assignment.last_ping_at < deadlines.ping_interval_s):
            return Decision(ACT_NONE, assignment.state, fault,
                            assignment.ping_count, overdue,
                            "ping_interval_not_elapsed")
        assignment.ping_count += 1
        assignment.last_ping_at = now
    elif decision.action == ACT_WAIT_TRACE:
        assignment.trace_grace_used = True
    elif decision.action in (ACT_ESCALATE, ACT_INCIDENT):
        # Incident is a terminal coordinator outcome: record once, never
        # re-emit every tick for the same dead run.
        assignment.state = ESCALATED
    return decision


def verify_matrix(deadlines: Deadlines = Deadlines()) -> dict:
    """Exhaustively prove: no (state x fault x ping_count) hangs silently.

    For every combination with the stage overdue, decide() must return a
    defined non-silent action; ping ladders must reach escalation in at
    most MAX_PINGS pings; terminal states must never act.
    """
    rows = []
    failures = []
    for state in STATES:
        for fault in FAULTS:
            for ping_count in range(MAX_PINGS + 2):
                d = decide(state, overdue_by_s=1.0, ping_count=ping_count,
                           fault=fault, run_ended=fault == FAULT_RUN_ENDED,
                           status_age_s=(deadlines.status_stale_s + 1
                                         if fault == FAULT_STALE_STATUS else 0),
                           trace_lag_s=60, deadlines=deadlines)
                rows.append({"state": state, "fault": fault,
                             "ping_count": ping_count, "action": d.action,
                             "reason": d.reason})
                if d.action not in ACTIONS:
                    failures.append(f"undefined action {d.action!r} for {rows[-1]}")
                if state in TERMINAL_STATES and d.action != ACT_NONE:
                    failures.append(f"terminal state acted: {rows[-1]}")
                if state in ACTIVE_STATES and d.action == ACT_NONE:
                    failures.append(f"silent hang (overdue, no action): {rows[-1]}")
                if (state in ACTIVE_STATES and fault in
                        (FAULT_NO_ACK, FAULT_NO_HEARTBEAT, FAULT_NO_DONE,
                         FAULT_PING_NO_WAKE)
                        and ping_count >= MAX_PINGS
                        and d.action != ACT_ESCALATE):
                    failures.append(f"pings exhausted but no escalation: {rows[-1]}")
    for state in ACTIVE_STATES:
        if deadlines.stage_deadline(state) is None:
            failures.append(f"active state {state} has no deadline")
    return {"combinations": len(rows), "failures": failures, "rows": rows}


def simulate(fault: str, deadlines: Deadlines = Deadlines(),
             step_s: int = 60) -> list[dict]:
    """Replay one fault on a virtual clock; return the action timeline.

    The simulated worker behaves per fault; the coordinator ticks every
    ``step_s``. The run ends when the assignment reaches a terminal state
    or the DONE deadline plus escalation window passes -- whichever first.
    A correct coordinator always terminates the timeline with done/blocked/
    handoff/escalated/incident, never with silence.
    """
    if fault not in FAULTS:
        raise ValueError(f"unknown fault: {fault!r}")
    a = Assignment(event_id=f"sim-{fault}", assigned_at=0.0, last_trace_at=0.0)
    timeline: list[dict] = []

    def record(at: float, action: str, reason: str) -> None:
        timeline.append({"at_s": at, "state": a.state, "action": action,
                         "reason": reason, "ping_count": a.ping_count})

    # Worker script per fault: (time, trace_kind) the worker actually emits.
    script: dict[str, list[tuple[float, str]]] = {
        FAULT_NONE: [(30, "claim"), (600, "heartbeat"), (1200, "done")],
        FAULT_NO_ACK: [],
        FAULT_NO_HEARTBEAT: [(30, "claim")],
        FAULT_NO_DONE: [(30, "claim"), (600, "heartbeat"),
                        (1500, "heartbeat"), (2400, "checkpoint")],
        FAULT_DUPLICATE: [(30, "claim"), (40, "claim"), (600, "done"),
                          (610, "done")],
        FAULT_STALE_STATUS: [(30, "claim")],
        FAULT_TRACE_LAG: [(30, "claim")],  # heartbeat trace arrives late
        FAULT_PING_NO_WAKE: [(30, "claim")],
        FAULT_RUN_ENDED: [(30, "claim"), (600, "heartbeat")],
        FAULT_BLOCKED_UNREPORTED: [(30, "claim"), (600, "heartbeat")],
    }
    events = list(script[fault])
    horizon = deadlines.done_s + (MAX_PINGS + 2) * deadlines.ping_interval_s
    now = 0.0
    while now <= horizon:
        while events and events[0][0] <= now:
            at, kind = events.pop(0)
            d = apply_trace(a, kind, at)
            if d.action != ACT_NONE:
                record(at, d.action, d.reason)
        if fault == FAULT_RUN_ENDED and now >= 900:
            a.run_ended = True
        if fault == FAULT_BLOCKED_UNREPORTED and now >= 900:
            a.blocked_internally = True
            a.run_ended = True
        status_age = deadlines.status_stale_s + 1 if fault == FAULT_STALE_STATUS else 0
        trace_lag = 120 if fault == FAULT_TRACE_LAG else 0
        before = a.state
        d = tick(a, now, status_age_s=status_age, trace_lag_s=trace_lag,
                 deadlines=deadlines)
        if d.action != ACT_NONE:
            record(now, d.action, d.reason)
        if a.state in TERMINAL_STATES:
            record(now, ACT_NONE, f"terminal_{a.state}")
            break
        if fault == FAULT_STALE_STATUS and d.action == ACT_RECONCILE:
            # Reconcile refreshes STATUS; the stage ladder then proceeds.
            fault = FAULT_NO_HEARTBEAT
        if before != a.state and a.state == ESCALATED:
            break
        now += step_s
    else:
        record(now, ACT_NONE, "horizon_exhausted_without_terminal_state")
    return timeline


# ---------------------------------------------------------------------------
# Dead CLAIM -> ping (<= MAX_PINGS) -> fence takeover -> replacement
# CLAIM/PR/DONE end-to-end matrix (Issue #259, event
# gameplay-dead-claim-takeover-fi-20261227-0027).
#
# The simulator above proves no state hangs silently, but it has no fence,
# no lease and no trace validation, so it cannot prove the production
# takeover chain: a CLAIM whose owner dies must be pinged at most twice,
# then taken over exactly once with fence+1 after the lease expires; the
# replacement worker CLAIMs/PRs/DONEs under the new fence; every trace
# from the old fence (including a late DONE) is rejected; duplicate
# terminal/PR traces are suppressed and counted, never acted on twice;
# empty or one-line heartbeats and malformed traces are rejected
# fail-closed without resetting the ping ladder or touching state.
#
# This is still a pure simulator/spec: it posts nothing and wakes nobody.
# The production caller is watchdog_takeover/coordinator_takeover
# (Dev-Platform wiring); until that caller runs this exact matrix against
# live traces with QA PASS + merge + deployed sync, the residual is
# "simulator-proven, production caller not closed by this slice".
# ---------------------------------------------------------------------------

ACT_TAKEOVER = "takeover_fence_plus_one"
ACT_WAIT_LEASE = "wait_lease_expiry"
ACT_REJECT = "reject_trace"

TAKEOVER_ACTIONS = (ACT_NONE, ACT_PING, ACT_TAKEOVER, ACT_WAIT_LEASE,
                    ACT_SUPPRESS, ACT_REJECT)

TRACE_KINDS = ("claim", "heartbeat", "checkpoint", "pr", "done",
               "blocked", "handoff")
TERMINAL_TRACE_KINDS = ("done", "blocked", "handoff")


@dataclass(frozen=True)
class TakeoverPolicy:
    """Dead-CLAIM takeover timing, seconds on the virtual clock."""

    ack_s: int = 60            # ASSIGN/takeover -> replacement CLAIM
    heartbeat_s: int = 300     # CLAIM/last valid heartbeat -> overdue
    ping_interval_s: int = 180  # spacing between the <=2 pings
    lease_s: int = 900         # CLAIM -> lease expiry (takeover gate)
    future_skew_s: int = 120   # allowed clock skew for future traces


def _is_finite_number(value: object) -> bool:
    """True for a real finite int/float; bool/NaN/Inf/huge-int safe."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, int):
        # Exact compare, never float(value): +-10**400 must not crash.
        return abs(value) <= sys.float_info.max
    return math.isfinite(value)


def _unsafe_string(value: object) -> bool:
    """True for lone surrogates/control chars in a string field."""
    if not isinstance(value, str):
        return False
    return any(0xD800 <= ord(ch) <= 0xDFFF or ord(ch) < 0x20
               or 0x7F <= ord(ch) < 0xA0 for ch in value)


def validate_trace(trace: object) -> str | None:
    """Return a rejection reason for a malformed trace, else None.

    Fail-closed: anything that is not a well-formed trace dict is
    rejected before it can touch state or occupy a winner slot, and it
    is not marked processed, so a corrected resend can still land.
    """
    if not isinstance(trace, dict):
        return "trace_not_a_dict"
    kind = trace.get("kind")
    if kind not in TRACE_KINDS:
        return "unknown_trace_kind"
    fence = trace.get("fence")
    if isinstance(fence, bool) or not isinstance(fence, int) or fence < 1:
        return "fence_not_positive_int"
    owner = trace.get("owner")
    if not isinstance(owner, str) or not owner.strip():
        return "owner_missing"
    if _unsafe_string(owner):
        return "unsafe_string:owner"
    if not _is_finite_number(trace.get("at")):
        return "at_not_finite_number"
    trace_id = trace.get("trace_id")
    if trace_id is not None and not isinstance(trace_id, (str, int)):
        return "trace_id_not_scalar"
    if isinstance(trace_id, bool):
        return "trace_id_not_scalar"
    if _unsafe_string(trace_id):
        return "unsafe_string:trace_id"
    for field in ("progress", "next_step"):
        if field in trace and trace[field] is not None:
            if not isinstance(trace[field], str):
                return f"{field}_not_string"
            if _unsafe_string(trace[field]):
                return f"unsafe_string:{field}"
    if kind in ("heartbeat", "checkpoint"):
        progress = trace.get("progress")
        next_step = trace.get("next_step")
        if not isinstance(progress, str) or not progress.strip():
            return f"empty_{kind}"
        if not isinstance(next_step, str) or not next_step.strip():
            # Progress with no next_step is the one-line heartbeat/
            # checkpoint that must not renew the lease or reset the
            # ping ladder.
            return f"one_line_{kind}"
    return None


class DeadClaimTakeover:
    """One assignment: ping <=2, lease-gated fence takeover, fence fence.

    ``ingest(trace)`` and ``tick(now)`` return outcome dicts with an
    ``action`` in TAKEOVER_ACTIONS plus a machine-readable ``reason``.
    """

    def __init__(self, event_id: str,
                 policy: TakeoverPolicy = TakeoverPolicy()) -> None:
        self.event_id = event_id
        self.policy = policy
        self.state = ASSIGNED
        self.fence = 1
        self.owner: str | None = None
        self.assigned_at = 0.0
        self.last_trace_at = 0.0
        self.lease_deadline: float | None = None
        self.ping_count = 0
        self.last_ping_at: float | None = None
        self.total_pings = 0
        self.takeovers = 0
        self.pr_count = 0
        self.done_count = 0
        self.duplicates_suppressed = 0
        self.rejects: list[str] = []
        self._seen_trace_ids: set = set()
        self._terminal_kind: str | None = None
        self._observed_now = 0.0

    # -- helpers ---------------------------------------------------------
    def _outcome(self, action: str, reason: str, at: float) -> dict:
        return {"at_s": at, "action": action, "reason": reason,
                "state": self.state, "fence": self.fence,
                "owner": self.owner, "ping_count": self.ping_count}

    def _reject(self, reason: str, at: float) -> dict:
        self.rejects.append(reason)
        return self._outcome(ACT_REJECT, reason, at)

    def _suppress(self, reason: str, at: float) -> dict:
        self.duplicates_suppressed += 1
        return self._outcome(ACT_SUPPRESS, reason, at)

    # -- trace ingest ----------------------------------------------------
    def ingest(self, trace: object, now: object = None) -> dict:
        at = trace.get("at") if isinstance(trace, dict) else 0.0
        at = float(at) if _is_finite_number(at) else 0.0
        malformed = validate_trace(trace)
        if malformed is not None:
            return self._reject(f"reject_malformed_trace:{malformed}", at)
        if now is not None and not _is_finite_number(now):
            return self._reject("reject_malformed_trace:now_not_finite_number",
                                at)
        kind, fence, owner = trace["kind"], trace["fence"], trace["owner"]
        # Time guard before duplicate/fence/state handling: a trace far
        # in the future must not move last_trace_at ahead and silence
        # the watchdog, and a regressed trace must not reset the ladder.
        # Reference is the latest observed coordinator time when known;
        # otherwise the lease horizon from the last accepted trace (or
        # assignment for CLAIM) plus the explicit future-skew tolerance.
        reference = self._observed_now
        if now is not None:
            reference = max(reference, float(now))
        horizon = max(reference, self.last_trace_at) + self.policy.future_skew_s
        if now is None and reference <= self.last_trace_at:
            horizon = (self.last_trace_at + self.policy.lease_s
                       + self.policy.future_skew_s)
        if at > horizon:
            return self._reject("reject_future_trace", at)
        if at < self.last_trace_at - self.policy.future_skew_s:
            return self._reject("reject_time_regression", at)
        trace_id = trace.get("trace_id")
        if trace_id is not None and trace_id in self._seen_trace_ids:
            return self._suppress("suppress_duplicate_trace_id", at)
        if fence < self.fence:
            return self._reject("reject_stale_fence", at)
        if fence > self.fence:
            return self._reject("reject_unknown_fence", at)
        if self.state in TERMINAL_STATES:
            if kind in TERMINAL_TRACE_KINDS:
                return self._suppress("suppress_duplicate_terminal", at)
            return self._reject("reject_trace_after_terminal", at)
        if kind == "claim":
            if self.state != ASSIGNED:
                if owner == self.owner:
                    return self._suppress("suppress_duplicate_claim", at)
                return self._reject("reject_owner_mismatch", at)
            self.owner = owner
            self.state = CLAIMED
            self.lease_deadline = at + self.policy.lease_s
        else:
            if self.owner is None:
                return self._reject("reject_trace_before_claim", at)
            if owner != self.owner:
                return self._reject("reject_owner_mismatch", at)
            if kind in ("heartbeat", "checkpoint"):
                self.state = WORKING
            elif kind == "pr":
                if self.pr_count >= 1:
                    return self._suppress("suppress_duplicate_pr", at)
                self.pr_count += 1
                self.state = WORKING
            elif kind in TERMINAL_TRACE_KINDS:
                self._terminal_kind = kind
                if kind == "done":
                    self.done_count += 1
                self.state = {"done": DONE, "blocked": BLOCKED,
                              "handoff": HANDOFF}[kind]
        if trace_id is not None:
            self._seen_trace_ids.add(trace_id)
        self.last_trace_at = max(self.last_trace_at, at)
        self._observed_now = max(self._observed_now, at)
        self.ping_count = 0
        self.last_ping_at = None
        return self._outcome(ACT_NONE, f"trace_{kind}_accepted", at)

    # -- coordinator tick --------------------------------------------------
    def tick(self, now: object) -> dict:
        if not _is_finite_number(now):
            # Fail-closed: malformed clock must not ping, take over,
            # crash, or touch the ladder/state.
            return self._reject("reject_malformed_tick:not_finite_number",
                                self.last_trace_at)
        now = float(now)
        if now < self._observed_now - self.policy.future_skew_s:
            return self._reject("reject_malformed_tick:time_regression",
                                self.last_trace_at)
        self._observed_now = max(self._observed_now, now)
        if self.state in TERMINAL_STATES:
            return self._outcome(ACT_NONE, "terminal_state", now)
        stage_s = (self.policy.ack_s if self.state == ASSIGNED
                   else self.policy.heartbeat_s)
        if now - self.last_trace_at <= stage_s:
            return self._outcome(ACT_NONE, "within_deadline", now)
        if self.ping_count < MAX_PINGS:
            if (self.last_ping_at is not None
                    and now - self.last_ping_at
                    < self.policy.ping_interval_s):
                return self._outcome(ACT_NONE, "ping_interval_not_elapsed",
                                     now)
            self.ping_count += 1
            self.total_pings += 1
            self.last_ping_at = now
            return self._outcome(
                ACT_PING, f"overdue_ping_{self.ping_count}_of_{MAX_PINGS}",
                now)
        # Pings exhausted: takeover only once the lease has expired, so a
        # slow-but-alive owner is never fenced out early. Before expiry
        # the action is explicit wait, never silence.
        lease_deadline = self.lease_deadline
        if lease_deadline is None:
            # Never claimed: the ack lease runs from assignment/takeover.
            lease_deadline = self.assigned_at + self.policy.lease_s
        if now < lease_deadline:
            return self._outcome(ACT_WAIT_LEASE,
                                 "pings_exhausted_wait_lease_expiry", now)
        old_fence = self.fence
        self.fence += 1
        self.takeovers += 1
        self.state = ASSIGNED
        self.owner = None
        self.assigned_at = now
        self.last_trace_at = now
        self._observed_now = max(self._observed_now, now)
        self.lease_deadline = None
        self.ping_count = 0
        self.last_ping_at = None
        outcome = self._outcome(ACT_TAKEOVER,
                                f"dead_claim_takeover_fence_{old_fence}"
                                f"_to_{self.fence}", now)
        outcome["old_fence"] = old_fence
        return outcome

    def summary(self) -> dict:
        return {"event_id": self.event_id, "state": self.state,
                "fence": self.fence, "owner": self.owner,
                "total_pings": self.total_pings,
                "takeovers": self.takeovers, "pr_count": self.pr_count,
                "done_count": self.done_count,
                "duplicates_suppressed": self.duplicates_suppressed,
                "rejects": list(self.rejects)}


def _trace(kind: str, owner: str, fence: int, at: float,
           trace_id: str, **extra: object) -> dict:
    return {"kind": kind, "owner": owner, "fence": fence, "at": at,
            "trace_id": trace_id, **extra}


def _drive_to_takeover(engine: DeadClaimTakeover,
                       timeline: list[dict]) -> None:
    """Tick the virtual clock until takeover (bounded, deterministic)."""
    now = engine.last_trace_at
    wait_recorded = False
    for _ in range(200):
        now += 30
        outcome = engine.tick(now)
        # wait_lease repeats every tick by design (explicit, not silent);
        # the timeline records it once, callers dedupe by fence/ping_count.
        if outcome["action"] == ACT_WAIT_LEASE and wait_recorded:
            continue
        if outcome["action"] != ACT_NONE:
            timeline.append(outcome)
            wait_recorded = wait_recorded or (
                outcome["action"] == ACT_WAIT_LEASE)
        if outcome["action"] == ACT_TAKEOVER:
            return
    raise AssertionError("takeover never fired within bounded ticks")


TAKEOVER_SCENARIOS = (
    "dead_claim_takeover_e2e",
    "empty_heartbeat",
    "one_line_heartbeat",
    "stale_fence_done",
    "duplicate_terminal",
    "malformed_trace",
    "takeover_after_lease",
    "healthy_no_takeover",
)


def simulate_takeover(scenario: str,
                      policy: TakeoverPolicy = TakeoverPolicy()) -> dict:
    """Replay one dead-CLAIM takeover scenario; return timeline+summary."""
    if scenario not in TAKEOVER_SCENARIOS:
        raise ValueError(f"unknown takeover scenario: {scenario!r}")
    engine = DeadClaimTakeover(f"sim-{scenario}", policy)
    timeline: list[dict] = []

    def ingest(trace: object) -> dict:
        outcome = engine.ingest(trace)
        timeline.append(outcome)
        return outcome

    if scenario == "healthy_no_takeover":
        ingest(_trace("claim", "worker-a", 1, 30, "c1"))
        ingest(_trace("heartbeat", "worker-a", 1, 200, "h1",
                      progress="half done", next_step="finish"))
        ingest(_trace("pr", "worker-a", 1, 400, "p1"))
        ingest(_trace("done", "worker-a", 1, 500, "d1"))
        timeline.append(engine.tick(5000))
        return {"scenario": scenario, "timeline": timeline,
                "summary": engine.summary()}

    # Every remaining scenario starts with a CLAIM that then goes dead,
    # except malformed/heartbeat cases which attack the live claim first.
    ingest(_trace("claim", "worker-a", 1, 30, "c1"))

    if scenario == "empty_heartbeat":
        ingest(_trace("heartbeat", "worker-a", 1, 200, "h-empty",
                      progress="  ", next_step="finish"))
        ingest(_trace("heartbeat", "worker-a", 1, 210, "h-none"))
    elif scenario == "one_line_heartbeat":
        ingest(_trace("heartbeat", "worker-a", 1, 200, "h-one",
                      progress="still working"))
    elif scenario == "malformed_trace":
        for bad in (
                None, "claim", {"kind": "claim"},
                _trace("claim", "", 1, 40, "m-owner"),
                _trace("done", "worker-a", True, 40, "m-fence-bool"),
                _trace("done", "worker-a", 0, 40, "m-fence-zero"),
                _trace("done", "worker-a", 1, float("nan"), "m-at-nan"),
                _trace("done", "worker-a", 1, 10 ** 400, "m-at-huge"),
                _trace("explode", "worker-a", 1, 40, "m-kind"),
                {"kind": "done", "owner": "worker-a", "fence": 1,
                 "at": 40, "trace_id": ["unhashable"]},
        ):
            ingest(bad)
        # A corrected resend of a rejected trace_id still lands later;
        # here it is a valid heartbeat proving state was untouched.
        ingest(_trace("heartbeat", "worker-a", 1, 200, "m-at-nan",
                      progress="recovered", next_step="continue"))
        ingest(_trace("done", "worker-a", 1, 300, "d1"))
        return {"scenario": scenario, "timeline": timeline,
                "summary": engine.summary()}

    if scenario == "takeover_after_lease":
        # Exhaust both pings, then probe one second before lease expiry:
        # explicit wait, no takeover; at expiry: takeover fence 1 -> 2.
        now = engine.last_trace_at
        while engine.ping_count < MAX_PINGS:
            now += 30
            outcome = engine.tick(now)
            if outcome["action"] != ACT_NONE:
                timeline.append(outcome)
        lease_deadline = engine.lease_deadline
        timeline.append(engine.tick(lease_deadline - 1))
        timeline.append(engine.tick(lease_deadline))
        return {"scenario": scenario, "timeline": timeline,
                "summary": engine.summary(),
                "lease_deadline_s": lease_deadline}

    # dead_claim_takeover_e2e / stale_fence_done / duplicate_terminal /
    # empty+one-line heartbeat: owner dies, ladder runs to takeover.
    _drive_to_takeover(engine, timeline)
    new_fence = engine.fence
    ingest(_trace("claim", "worker-b", new_fence,
                  engine.assigned_at + 30, "c2"))
    if scenario == "stale_fence_done":
        # The dead owner wakes up and tries to DONE/PR/heartbeat with
        # the old fence: all rejected, replacement state untouched.
        at = engine.assigned_at + 40
        ingest(_trace("done", "worker-a", 1, at, "d-stale"))
        ingest(_trace("pr", "worker-a", 1, at + 1, "p-stale"))
        ingest(_trace("heartbeat", "worker-a", 1, at + 2, "h-stale",
                      progress="back", next_step="done"))
    ingest(_trace("heartbeat", "worker-b", new_fence,
                  engine.assigned_at + 100, "h2",
                  progress="replacement working", next_step="open PR"))
    ingest(_trace("pr", "worker-b", new_fence,
                  engine.assigned_at + 200, "p2"))
    if scenario == "duplicate_terminal":
        ingest(_trace("pr", "worker-b", new_fence,
                      engine.assigned_at + 210, "p2-duplicate"))
        ingest(_trace("claim", "worker-b", new_fence,
                      engine.assigned_at + 220, "c2-duplicate"))
    ingest(_trace("done", "worker-b", new_fence,
                  engine.assigned_at + 300, "d2"))
    if scenario == "duplicate_terminal":
        ingest(_trace("done", "worker-b", new_fence,
                      engine.assigned_at + 310, "d2-duplicate"))
        ingest(_trace("blocked", "worker-b", new_fence,
                      engine.assigned_at + 320, "b-after-done"))
        ingest(_trace("done", "worker-a", 1,
                      engine.assigned_at + 330, "d-stale-after-done"))
    timeline.append(engine.tick(engine.assigned_at + 5000))
    return {"scenario": scenario, "timeline": timeline,
            "summary": engine.summary()}


def verify_takeover_matrix(
        policy: TakeoverPolicy = TakeoverPolicy()) -> dict:
    """Prove the dead-CLAIM takeover chain across every scenario.

    Invariants: at most MAX_PINGS pings before takeover; takeover only
    at/after lease expiry and exactly once per dead cycle; replacement
    CLAIM/PR/DONE under fence+1; old-fence traces rejected; exactly one
    PR and one DONE counted; duplicate terminal/PR suppressed; empty,
    one-line and malformed traces rejected without state change or
    ping-ladder reset.
    """
    failures: list[str] = []
    rows = []
    for scenario in TAKEOVER_SCENARIOS:
        result = simulate_takeover(scenario, policy)
        timeline, summary = result["timeline"], result["summary"]
        actions = [row["action"] for row in timeline]
        rows.append({"scenario": scenario, "actions": actions,
                     "summary": summary})
        pings_before_takeover = 0
        for row in timeline:
            if row["action"] == ACT_TAKEOVER:
                break
            if row["action"] == ACT_PING:
                pings_before_takeover += 1
        if scenario not in ("healthy_no_takeover", "malformed_trace"):
            if pings_before_takeover != MAX_PINGS:
                failures.append(
                    f"{scenario}: {pings_before_takeover} pings before "
                    f"takeover, want exactly {MAX_PINGS}")
            if summary["takeovers"] != 1 or summary["fence"] != 2:
                failures.append(f"{scenario}: takeover/fence wrong "
                                f"{summary}")
        if scenario in ("dead_claim_takeover_e2e", "stale_fence_done",
                        "duplicate_terminal", "empty_heartbeat",
                        "one_line_heartbeat"):
            if summary["state"] != DONE or summary["done_count"] != 1:
                failures.append(f"{scenario}: replacement DONE not "
                                f"exactly once {summary}")
            if summary["pr_count"] != 1:
                failures.append(f"{scenario}: PR count not exactly one "
                                f"{summary}")
            if summary["owner"] != "worker-b":
                failures.append(f"{scenario}: owner not replacement "
                                f"{summary}")
        if scenario == "stale_fence_done":
            if summary["rejects"].count("reject_stale_fence") != 3:
                failures.append(f"stale fence traces not all rejected "
                                f"{summary}")
        if scenario == "duplicate_terminal":
            if summary["duplicates_suppressed"] < 3:
                failures.append(f"duplicates not suppressed {summary}")
            if "reject_stale_fence" not in summary["rejects"]:
                failures.append(f"stale DONE after DONE not rejected "
                                f"{summary}")
        if scenario in ("empty_heartbeat", "one_line_heartbeat"):
            want = ("reject_malformed_trace:empty_heartbeat"
                    if scenario == "empty_heartbeat"
                    else "reject_malformed_trace:one_line_heartbeat")
            if want not in summary["rejects"]:
                failures.append(f"{scenario}: heartbeat not rejected "
                                f"{summary}")
        if scenario == "malformed_trace":
            if len(summary["rejects"]) != 10:
                failures.append(f"malformed matrix rejects wrong "
                                f"{summary}")
            if summary["state"] != DONE or summary["done_count"] != 1:
                failures.append(f"corrected resend did not land "
                                f"{summary}")
        if scenario == "takeover_after_lease":
            waits = [r for r in timeline if r["action"] == ACT_WAIT_LEASE]
            takeovers = [r for r in timeline
                         if r["action"] == ACT_TAKEOVER]
            if len(waits) != 1 or len(takeovers) != 1:
                failures.append(f"lease gate wrong {timeline}")
            elif takeovers[0]["at_s"] < result["lease_deadline_s"]:
                failures.append("takeover before lease expiry")
        if scenario == "healthy_no_takeover":
            if summary["takeovers"] != 0 or summary["total_pings"] != 0:
                failures.append(f"healthy run pinged/taken over "
                                f"{summary}")
    return {"combinations": len(rows), "failures": failures, "rows": rows}


def measure_overhead(n_assignments: int = 200, rounds: int = 50) -> dict:
    """Median/max wall time of one coordinator tick over n assignments."""
    deadlines = Deadlines()
    samples = []
    for _ in range(rounds):
        batch = [Assignment(event_id=f"bench-{i}", state=WORKING,
                            assigned_at=0.0, last_trace_at=0.0)
                 for i in range(n_assignments)]
        start = time.perf_counter()
        for a in batch:
            tick(a, now=1000.0, deadlines=deadlines)
        samples.append((time.perf_counter() - start) * 1000.0)
    samples.sort()
    return {"assignments": n_assignments, "rounds": rounds,
            "median_ms": round(samples[len(samples) // 2], 3),
            "max_ms": round(samples[-1], 3)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--matrix", action="store_true",
                        help="print exhaustive matrix summary as JSON")
    parser.add_argument("--simulate", choices=FAULTS,
                        help="replay one fault and print its timeline as JSON")
    parser.add_argument("--takeover-matrix", action="store_true",
                        help="print dead-CLAIM takeover matrix summary")
    parser.add_argument("--simulate-takeover", choices=TAKEOVER_SCENARIOS,
                        help="replay one takeover scenario as JSON")
    parser.add_argument("--benchmark", action="store_true",
                        help="print coordinator tick overhead as JSON")
    args = parser.parse_args(argv)
    if args.matrix:
        result = verify_matrix()
        print(json.dumps({"combinations": result["combinations"],
                          "failures": result["failures"]}, indent=2))
        return 1 if result["failures"] else 0
    if args.simulate:
        print(json.dumps(simulate(args.simulate), indent=2))
        return 0
    if args.takeover_matrix:
        result = verify_takeover_matrix()
        print(json.dumps({"combinations": result["combinations"],
                          "failures": result["failures"]}, indent=2))
        return 1 if result["failures"] else 0
    if args.simulate_takeover:
        print(json.dumps(simulate_takeover(args.simulate_takeover),
                         indent=2))
        return 0
    if args.benchmark:
        print(json.dumps(measure_overhead(), indent=2))
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
