#!/usr/bin/env python3
"""Coordinator takeover wiring for the fault-injection state machine.

Issue #141, event gameplay-coordinator-takeover-wiring-20261225-1725.

PR #211 merged ``fault_injection.py`` as a pure simulator/spec: it decides
what a coordinator *should* do when a worker goes silent, but nothing in
the running path enforced it. This module is that enforcement point for
the coordinator side:

* The coordinator keeps a registry of live assignments keyed by
  ``event_id``, each with a monotonically increasing ``fence`` token.
  Every worker trace (ACK/CLAIM/heartbeat/checkpoint/DONE/BLOCKED/
  HANDOFF) must present the current fence to be accepted.
* Each tick runs the PR #211 decision ladder per assignment: overdue
  ACK/CLAIM/heartbeat (and a missed checkpoint, even while heartbeats
  stay fresh) pings the worker at most ``MAX_PINGS`` (2) times, spaced
  by ``ping_interval_s``. Pings exhausted -> escalate to Lead *and*
  take over: ``fence += 1``, the assignment resets to ``assigned`` for
  the replacement run, and the dead run's fence is revoked.
* A revived old run presenting a stale fence is rejected at the source
  (``stale_fence``), counted, and never mutates state -- including after
  a coordinator restart, because the registry (fences included)
  serializes to/from a plain JSON-safe dict for persistence.
* Duplicate traces and duplicate registrations are suppressed and
  counted, never re-acted on. A stale STATUS forces a reconcile action
  and blocks ping/takeover that tick, so stage ages are never trusted
  from an old snapshot. A run that ends without a terminal report
  produces one incident, then the same fence+1 takeover.

Scope limit: this is the coordinator core the watchdog/Lead loop calls;
it does not post comments, ring bells, or wake workers itself, and it
does not touch ``tools/agent_observability`` or the incident gate
(separate slices). Until QA PASS + merge + sync + production evidence,
nothing here claims the silent-hang class is closed in production.
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass, field

try:  # package import (repo root on sys.path) or same-directory import
    from tools.lead_automation.fault_injection import (
        ACT_ESCALATE, ACT_INCIDENT, ACT_NONE, ACT_PING, ACT_RECONCILE,
        ACT_SUPPRESS, ACTIVE_STATES, ASSIGNED, CLAIMED, MAX_PINGS,
        TERMINAL_STATES, WORKING, Assignment, Deadlines,
        apply_trace, tick as fault_tick,
    )
except ImportError:  # pragma: no cover - exercised by same-dir test runs
    from fault_injection import (  # type: ignore[no-redef]
        ACT_ESCALATE, ACT_INCIDENT, ACT_NONE, ACT_PING, ACT_RECONCILE,
        ACT_SUPPRESS, ACTIVE_STATES, ASSIGNED, CLAIMED, MAX_PINGS,
        TERMINAL_STATES, WORKING, Assignment, Deadlines,
        apply_trace, tick as fault_tick,
    )

# Coordinator-level actions emitted by tick()/accept_trace().
ACT_TAKEOVER = "takeover_fence_incremented"
ACT_ESCALATE_LEAD = "escalate_lead"
ACT_REJECT_STALE_FENCE = "reject_stale_fence"

TRACE_KINDS = ("ack", "claim", "heartbeat", "checkpoint",
               "done", "blocked", "handoff")


@dataclass(frozen=True)
class CoordinatorAction:
    action: str
    event_id: str
    owner: str
    fence: int
    at: float
    reason: str
    ping_count: int = 0
    new_fence: int | None = None


@dataclass(frozen=True)
class TraceResult:
    accepted: bool
    action: str            # "accepted" | ACT_SUPPRESS | reject reason
    event_id: str
    kind: str
    fence: int             # fence the trace presented
    current_fence: int     # fence the coordinator currently holds
    state: str             # assignment state after the attempt
    reason: str


@dataclass
class TrackedAssignment:
    event_id: str
    owner: str
    fence: int = 1
    assignment: Assignment = field(default=None)  # type: ignore[assignment]
    checkpoint_at: float | None = None
    checkpoint_ping_count: int = 0
    last_checkpoint_ping_at: float | None = None
    takeover_count: int = 0
    stale_fence_rejections: int = 0
    duplicate_registrations: int = 0
    escalations: list = field(default_factory=list)

    def __post_init__(self):
        if self.assignment is None:
            self.assignment = Assignment(event_id=self.event_id)


class Coordinator:
    """Stateful coordinator: registry + fence + ping/takeover ladder."""

    def __init__(self, deadlines: Deadlines = Deadlines()):
        self.deadlines = deadlines
        self.tracked: dict[str, TrackedAssignment] = {}

    # -- registration ---------------------------------------------------
    def register(self, event_id: str, owner: str, at: float,
                 fence: int = 1) -> TraceResult:
        """Register an ASSIGN. Re-registering a live event is suppressed."""
        existing = self.tracked.get(event_id)
        if existing is not None:
            existing.duplicate_registrations += 1
            return TraceResult(
                False, ACT_SUPPRESS, event_id, "assign", fence,
                existing.fence, existing.assignment.state,
                "duplicate_registration_suppressed")
        if fence < 1:
            raise ValueError(f"fence must be >= 1, got {fence}")
        tracked = TrackedAssignment(
            event_id=event_id, owner=owner, fence=fence,
            assignment=Assignment(event_id=event_id, assigned_at=at,
                                  last_trace_at=at))
        self.tracked[event_id] = tracked
        return TraceResult(True, "accepted", event_id, "assign", fence,
                           fence, ASSIGNED, "registered")

    # -- worker traces --------------------------------------------------
    def accept_trace(self, event_id: str, kind: str, at: float, *,
                     fence: int, owner: str | None = None) -> TraceResult:
        """Accept one worker trace iff it carries the current fence.

        Rejection is fail-closed and never mutates assignment state:
        unknown event, stale/future fence, owner mismatch, invalid kind,
        and traces for terminal assignments are all refused at the
        source. Duplicate claim/done/blocked traces are suppressed.
        """
        tracked = self.tracked.get(event_id)
        if tracked is None:
            return TraceResult(False, "reject_unknown_event", event_id,
                               kind, fence, 0, "unknown",
                               "no_such_assignment")
        current = tracked.fence
        state = tracked.assignment.state
        if kind not in TRACE_KINDS:
            return TraceResult(False, "reject_invalid_trace_kind", event_id,
                               kind, fence, current, state,
                               f"unknown trace kind {kind!r}")
        if fence < current:
            tracked.stale_fence_rejections += 1
            return TraceResult(False, ACT_REJECT_STALE_FENCE, event_id,
                               kind, fence, current, state,
                               "stale_fence_run_already_taken_over")
        if fence > current:
            return TraceResult(False, "reject_unknown_fence", event_id,
                               kind, fence, current, state,
                               "fence_ahead_of_coordinator")
        if owner is not None and owner != tracked.owner:
            return TraceResult(False, "reject_owner_mismatch", event_id,
                               kind, fence, current, state,
                               f"owner {owner!r} != {tracked.owner!r}")
        is_duplicate = (
            (event_id, kind) in tracked.assignment.seen_traces
            and kind in ("claim", "done", "blocked"))
        if state in TERMINAL_STATES and not is_duplicate:
            return TraceResult(False, "reject_terminal_state", event_id,
                               kind, fence, current, state,
                               "assignment_already_terminal")
        decision = apply_trace(tracked.assignment, kind, at)
        if decision.action == ACT_SUPPRESS:
            return TraceResult(False, ACT_SUPPRESS, event_id, kind, fence,
                               current, tracked.assignment.state,
                               decision.reason)
        if kind == "checkpoint":
            tracked.checkpoint_at = at
            tracked.checkpoint_ping_count = 0
            tracked.last_checkpoint_ping_at = None
        return TraceResult(True, "accepted", event_id, kind, fence,
                           current, tracked.assignment.state,
                           decision.reason)

    def report_run_ended(self, event_id: str, *, fence: int,
                         blocked_internally: bool = False) -> TraceResult:
        """Mark the current run ended with no terminal report (incident
        is emitted on the next tick). Stale-fence reports are rejected."""
        tracked = self.tracked.get(event_id)
        if tracked is None:
            return TraceResult(False, "reject_unknown_event", event_id,
                               "run_ended", fence, 0, "unknown",
                               "no_such_assignment")
        if fence != tracked.fence:
            if fence < tracked.fence:
                tracked.stale_fence_rejections += 1
            return TraceResult(False, ACT_REJECT_STALE_FENCE, event_id,
                               "run_ended", fence, tracked.fence,
                               tracked.assignment.state,
                               "stale_fence_run_already_taken_over")
        tracked.assignment.run_ended = True
        tracked.assignment.blocked_internally = blocked_internally
        return TraceResult(True, "accepted", event_id, "run_ended", fence,
                           fence, tracked.assignment.state,
                           "run_ended_recorded_incident_on_next_tick")

    # -- coordinator tick -------------------------------------------------
    def tick(self, now: float, *, status_age_s: float = 0.0,
             trace_lag_s: float = 0.0) -> list[CoordinatorAction]:
        """One coordinator evaluation over every tracked assignment.

        Stale STATUS reconciles first and blocks ping/takeover. Otherwise
        the PR #211 ladder runs; escalation/incident becomes escalate +
        fence+1 takeover in the same tick, never a silent wait.
        """
        actions: list[CoordinatorAction] = []
        stale = status_age_s > self.deadlines.status_stale_s
        for tracked in list(self.tracked.values()):
            a = tracked.assignment
            if a.state in TERMINAL_STATES:
                continue
            if stale:
                actions.append(CoordinatorAction(
                    ACT_RECONCILE, tracked.event_id, tracked.owner,
                    tracked.fence, now,
                    "status_stale_reconcile_before_trusting_ages",
                    a.ping_count))
                continue
            decision = fault_tick(a, now, status_age_s=status_age_s,
                                  trace_lag_s=trace_lag_s,
                                  deadlines=self.deadlines)
            if decision.action == ACT_PING:
                actions.append(CoordinatorAction(
                    ACT_PING, tracked.event_id, tracked.owner,
                    tracked.fence, now, decision.reason, a.ping_count))
            elif decision.action in (ACT_ESCALATE, ACT_INCIDENT):
                actions.extend(self._escalate_and_take_over(
                    tracked, now, decision.action, decision.reason))
            elif decision.action == ACT_RECONCILE:
                actions.append(CoordinatorAction(
                    ACT_RECONCILE, tracked.event_id, tracked.owner,
                    tracked.fence, now, decision.reason, a.ping_count))
            else:
                # Stage ladder quiet: a missed checkpoint still pings on
                # its own ladder, even if heartbeats keep arriving (a
                # heartbeat must not reset the checkpoint ladder).
                actions.extend(self._checkpoint_ladder(tracked, now))
        return actions

    def _checkpoint_ladder(self, tracked: TrackedAssignment,
                           now: float) -> list[CoordinatorAction]:
        a = tracked.assignment
        if a.state not in (CLAIMED, WORKING):
            return []
        if tracked.checkpoint_at is not None:
            return []
        deadline_at = a.assigned_at + self.deadlines.checkpoint_s
        if now <= deadline_at:
            return []
        if tracked.checkpoint_ping_count < MAX_PINGS:
            if (tracked.last_checkpoint_ping_at is not None
                    and now - tracked.last_checkpoint_ping_at
                    < self.deadlines.ping_interval_s):
                return []
            tracked.checkpoint_ping_count += 1
            tracked.last_checkpoint_ping_at = now
            return [CoordinatorAction(
                ACT_PING, tracked.event_id, tracked.owner, tracked.fence,
                now,
                f"checkpoint_overdue_ping_"
                f"{tracked.checkpoint_ping_count}_of_{MAX_PINGS}",
                tracked.checkpoint_ping_count)]
        return self._escalate_and_take_over(
            tracked, now, ACT_ESCALATE,
            "checkpoint_pings_exhausted_escalate_lead_hao")

    def _escalate_and_take_over(self, tracked: TrackedAssignment,
                                now: float, cause: str,
                                reason: str) -> list[CoordinatorAction]:
        """Escalate to Lead and revoke the dead run's fence (fence+1).

        The assignment resets to ``assigned`` at ``now`` so the
        replacement run gets a fresh ACK/CLAIM deadline; if it also goes
        silent, the ladder repeats and fences keep increasing -- bounded
        pings per cycle, an escalation every cycle, never silence.
        """
        old_fence = tracked.fence
        tracked.fence += 1
        tracked.takeover_count += 1
        tracked.escalations.append(
            {"at": now, "cause": cause, "reason": reason,
             "old_fence": old_fence, "new_fence": tracked.fence})
        duplicates = tracked.assignment.duplicates_suppressed
        tracked.assignment = Assignment(
            event_id=tracked.event_id, assigned_at=now, last_trace_at=now,
            duplicates_suppressed=duplicates)
        tracked.checkpoint_at = None
        tracked.checkpoint_ping_count = 0
        tracked.last_checkpoint_ping_at = None
        actions = []
        if cause == ACT_INCIDENT:
            actions.append(CoordinatorAction(
                ACT_INCIDENT, tracked.event_id, tracked.owner, old_fence,
                now, reason, 0, new_fence=tracked.fence))
        actions.append(CoordinatorAction(
            ACT_ESCALATE_LEAD, tracked.event_id, tracked.owner, old_fence,
            now, reason, 0, new_fence=tracked.fence))
        actions.append(CoordinatorAction(
            ACT_TAKEOVER, tracked.event_id, tracked.owner, old_fence, now,
            "fence_incremented_replacement_run_may_claim",
            0, new_fence=tracked.fence))
        return actions

    # -- persistence ------------------------------------------------------
    def to_dict(self) -> dict:
        """JSON-safe snapshot; fences/counters survive a restart, so a
        pre-restart run stays fenced out after the coordinator reloads."""
        return {
            "version": 1,
            "tracked": [
                {
                    "event_id": t.event_id, "owner": t.owner,
                    "fence": t.fence,
                    "state": t.assignment.state,
                    "assigned_at": t.assignment.assigned_at,
                    "last_trace_at": t.assignment.last_trace_at,
                    "ping_count": t.assignment.ping_count,
                    "last_ping_at": t.assignment.last_ping_at,
                    "run_ended": t.assignment.run_ended,
                    "blocked_internally": t.assignment.blocked_internally,
                    "seen_traces": sorted(
                        kind for _, kind in t.assignment.seen_traces),
                    "duplicates_suppressed":
                        t.assignment.duplicates_suppressed,
                    "trace_grace_used": t.assignment.trace_grace_used,
                    "checkpoint_at": t.checkpoint_at,
                    "checkpoint_ping_count": t.checkpoint_ping_count,
                    "last_checkpoint_ping_at": t.last_checkpoint_ping_at,
                    "takeover_count": t.takeover_count,
                    "stale_fence_rejections": t.stale_fence_rejections,
                    "duplicate_registrations": t.duplicate_registrations,
                    "escalations": t.escalations,
                }
                for t in self.tracked.values()
            ],
        }

    @classmethod
    def from_dict(cls, data: dict,
                  deadlines: Deadlines = Deadlines()) -> "Coordinator":
        if data.get("version") != 1:
            raise ValueError(f"unsupported snapshot version: "
                             f"{data.get('version')!r}")
        coord = cls(deadlines=deadlines)
        for row in data.get("tracked", []):
            assignment = Assignment(
                event_id=row["event_id"], state=row["state"],
                assigned_at=row["assigned_at"],
                last_trace_at=row["last_trace_at"],
                ping_count=row["ping_count"],
                last_ping_at=row["last_ping_at"],
                run_ended=row["run_ended"],
                blocked_internally=row["blocked_internally"],
                seen_traces={(row["event_id"], kind)
                             for kind in row["seen_traces"]},
                duplicates_suppressed=row["duplicates_suppressed"],
                trace_grace_used=row["trace_grace_used"])
            coord.tracked[row["event_id"]] = TrackedAssignment(
                event_id=row["event_id"], owner=row["owner"],
                fence=row["fence"], assignment=assignment,
                checkpoint_at=row["checkpoint_at"],
                checkpoint_ping_count=row["checkpoint_ping_count"],
                last_checkpoint_ping_at=row["last_checkpoint_ping_at"],
                takeover_count=row["takeover_count"],
                stale_fence_rejections=row["stale_fence_rejections"],
                duplicate_registrations=row["duplicate_registrations"],
                escalations=list(row["escalations"]))
        return coord


# -- fault-injection scenarios -------------------------------------------
SCENARIOS = ("healthy", "claim_dies", "ping_does_not_wake",
             "stale_fence_returns", "duplicate_trace", "stale_status",
             "checkpoint_missed", "run_ends_midway")


def simulate(scenario: str,
             deadlines: Deadlines = Deadlines()) -> list[dict]:
    """Replay one scenario on a virtual clock; return the action timeline.

    Every fault scenario must end in takeover/escalation or a rejected
    stale trace -- never in silence. ``healthy`` ends in done.
    """
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario: {scenario!r}")
    coord = Coordinator(deadlines=deadlines)
    timeline: list[dict] = []

    def record(at, action, reason, fence=None, new_fence=None):
        timeline.append({"at_s": at, "action": action, "reason": reason,
                         "fence": fence, "new_fence": new_fence})

    def do_tick(now, **kw):
        for act in coord.tick(now, **kw):
            record(now, act.action, act.reason, act.fence, act.new_fence)

    def do_trace(kind, at, fence=1):
        result = coord.accept_trace("sim", kind, at, fence=fence,
                                    owner="Dev-Gameplay")
        record(at, result.action, result.reason, fence,
               result.current_fence)
        return result

    coord.register("sim", "Dev-Gameplay", at=0.0)
    record(0.0, "registered", "assign", 1, 1)
    step = 60.0
    horizon = deadlines.done_s + 4 * deadlines.ping_interval_s
    now = 0.0
    scripted = {
        "healthy": [(30, "claim"), (600, "heartbeat"),
                    (1200, "checkpoint"), (1800, "done")],
        "claim_dies": [],
        "ping_does_not_wake": [(30, "claim")],
        "duplicate_trace": [(30, "claim"), (40, "claim"),
                            (600, "done"), (610, "done")],
        "stale_status": [(30, "claim")],
        "checkpoint_missed": [(30, "claim")],
        "run_ends_midway": [(30, "claim"), (600, "heartbeat")],
        "stale_fence_returns": [(30, "claim")],
    }[scenario]
    events = list(scripted)
    stale_done = False
    revived = False
    while now <= horizon:
        while events and events[0][0] <= now:
            at, kind = events.pop(0)
            do_trace(kind, at)
        if scenario == "checkpoint_missed" and now >= 60:
            # Heartbeats keep flowing; only the checkpoint is missed.
            if int(now) % 600 == 0:
                do_trace("heartbeat", now)
        if scenario == "run_ends_midway" and now >= 900:
            coord.report_run_ended("sim", fence=1)
            scenario = "run_ends_midway_reported"
        if scenario == "stale_status" and not stale_done and now >= 1200:
            do_tick(now, status_age_s=deadlines.status_stale_s + 1)
            stale_done = True
            record(now, "reconciled", "status_refreshed", 1, 1)
        do_tick(now)
        tracked = coord.tracked["sim"]
        if scenario == "stale_fence_returns" and tracked.fence > 1 \
                and not revived:
            # The dead run revives and tries to report DONE on fence 1;
            # the replacement run then claims and finishes on fence 2.
            do_trace("done", now + 10, fence=1)
            do_trace("claim", now + 20, fence=tracked.fence)
            do_trace("done", now + 30, fence=tracked.fence)
            revived = True
        if tracked.assignment.state in TERMINAL_STATES:
            record(now, "terminal", tracked.assignment.state,
                   tracked.fence, tracked.fence)
            break
        if scenario in ("claim_dies", "ping_does_not_wake",
                        "checkpoint_missed", "stale_status",
                        "run_ends_midway_reported") \
                and tracked.takeover_count >= 1:
            record(now, "takeover_complete",
                   "replacement_run_may_claim", tracked.fence,
                   tracked.fence)
            break
        now += step
    else:
        record(now, "horizon_exhausted", "no_terminal_or_takeover",
               coord.tracked["sim"].fence, coord.tracked["sim"].fence)
    return timeline


def measure_overhead(n_assignments: int = 200,
                     rounds: int = 50) -> dict:
    """Median/max wall time of one coordinator tick over n assignments."""
    samples = []
    for _ in range(rounds):
        coord = Coordinator()
        for i in range(n_assignments):
            coord.register(f"bench-{i}", "Dev-Gameplay", at=0.0)
            coord.accept_trace(f"bench-{i}", "claim", 10.0, fence=1)
        start = time.perf_counter()
        coord.tick(now=1000.0)
        samples.append((time.perf_counter() - start) * 1000.0)
    samples.sort()
    return {"assignments": n_assignments, "rounds": rounds,
            "median_ms": round(samples[len(samples) // 2], 3),
            "max_ms": round(samples[-1], 3)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--simulate", choices=SCENARIOS,
                        help="replay one scenario and print its timeline")
    parser.add_argument("--benchmark", action="store_true",
                        help="print coordinator tick overhead as JSON")
    args = parser.parse_args(argv)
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
