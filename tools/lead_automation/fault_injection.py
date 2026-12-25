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
    if args.benchmark:
        print(json.dumps(measure_overhead(), indent=2))
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
