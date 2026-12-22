"""Execution lease / resume coordinator (Issue #141).

Incident pattern this closes (22/12/2026, slice A/B and 22:24-22:45):
a worker CLAIMs / heartbeats, its run then ends, Lead pings do not resume
the same event, and pickup waits for the 15-minute cron fallback.  Two
Lead pings for the same deadline also fired at 22:35 (duplicate ping).

This module is the deterministic policy core, deliberately free of any
GitHub/Cloudflare I/O so it can be fault-injected in CI:

* State machine ``assigned -> claimed -> working(checkpoint) ->
  done/blocked/yield``; every non-terminal state carries a deadline and
  a deterministic overdue action (``STATE_POLICY``).
* Overdue heartbeat: the coordinator resumes the *same* event at most
  ``MAX_RESUME_ATTEMPTS`` (2) times, fencing the old generation each
  time; after that it escalates to Lead exactly once and stops (no
  ping spam).  Pings are deduped by ``(event_id, kind, deadline)``.
* Atomic claim/checkpoint: one winner per event; a checkpoint only
  extends the lease when it carries *new* progress evidence.  An empty
  heartbeat never extends the lease, so heartbeat-without-progress
  cannot renew forever.  Writes from a fenced (stale) generation are
  rejected.
* Penalty gate (Hao, 23:10 22/12/2026): the severe process-failure
  categories in ``PENALTY_WEIGHTS`` are machine-scored; a single severe
  occurrence fails the pilot, freezes rollout/game/AI-free work, and
  requires root-cause + fault-injection replay + policy rollback
  before continuing.  This is policy/telemetry code, not just docs.

The deployed Lead copy syncs from this canonical file; ``checksum``
prints the sha256 + policy version for that verification, and
``simulate`` replays the named fault-injection scenarios with a
deterministic clock (dry-run: no writes anywhere).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

POLICY_VERSION = "execution-lease-v1"
MAX_RESUME_ATTEMPTS = 2

# Every state: deadline (seconds in-state before overdue) + the one
# deterministic action taken when that deadline passes.
STATE_POLICY = {
    "assigned": {"deadline_s": 60, "overdue_action": "resume"},
    "claimed": {"deadline_s": 300, "overdue_action": "resume"},
    "working": {"deadline_s": 300, "overdue_action": "resume"},
    "blocked": {"deadline_s": 900, "overdue_action": "escalate_lead"},
    "yield": {"deadline_s": 60, "overdue_action": "reassign"},
    "done": {"deadline_s": None, "overdue_action": "none"},
}

TERMINAL_STATES = frozenset({"done"})
# Legal transitions; anything else is rejected, never silently applied.
TRANSITIONS = {
    "assigned": {"claimed", "blocked", "yield"},
    "claimed": {"working", "blocked", "yield", "done"},
    "working": {"working", "blocked", "yield", "done"},
    "blocked": {"working", "yield", "done"},
    "yield": {"assigned"},
    "done": set(),
}

# Penalty weights (Hao 23:10 22/12/2026).  Severe categories fail the
# pilot on a single occurrence; the gate result, not a human memory,
# decides freeze + required recovery steps.
PENALTY_WEIGHTS = {
    "hao_detected_before_system": 100,
    "claim_heartbeat_then_silent": 100,
    "duplicate_ping_claim_pr": 80,
    "stale_status_reconcile_deleted_expectation": 100,
    "routine_operation_card": 60,
    "breaker_suppress_without_warning": 80,
}
SEVERE_PENALTY_CATEGORIES = frozenset(
    {
        "hao_detected_before_system",
        "claim_heartbeat_then_silent",
        "duplicate_ping_claim_pr",
        "stale_status_reconcile_deleted_expectation",
        "routine_operation_card",
        "breaker_suppress_without_warning",
    }
)
PILOT_FAIL_REQUIRED_ACTIONS = [
    "root_cause",
    "fault_injection_replay",
    "rollback_faulty_policy",
]


def evaluate_penalty_gate(incidents):
    """Score process incidents; one severe incident fails the pilot.

    ``incidents`` is an iterable of category strings (unknown categories
    are rejected loudly so telemetry typos cannot hide a failure).
    """
    counts = {}
    for category in incidents:
        if category not in PENALTY_WEIGHTS:
            raise ValueError(f"unknown penalty category: {category!r}")
        counts[category] = counts.get(category, 0) + 1
    score = sum(PENALTY_WEIGHTS[c] * n for c, n in counts.items())
    severe = sorted(c for c in counts if c in SEVERE_PENALTY_CATEGORIES)
    failed = bool(severe)
    return {
        "policy_version": POLICY_VERSION,
        "counts": counts,
        "penalty_score": score,
        "severe_categories": severe,
        "pilot": "FAIL" if failed else "PASS",
        "freeze": ["rollout", "game", "ai_free"] if failed else [],
        "required_actions": list(PILOT_FAIL_REQUIRED_ACTIONS) if failed else [],
    }


@dataclass
class Lease:
    event_id: str
    role: str
    issue: int
    state: str = "assigned"
    generation: int = 1  # fence; bumped on every resume/reassign
    owner: str | None = None
    assigned_at: float = 0.0
    state_since: float = 0.0
    deadline: float = 0.0
    checkpoint_seq: int = 0
    progress_hash: str | None = None
    resume_attempts: int = 0
    escalated: bool = False
    ping_keys: set = field(default_factory=set)
    telemetry: list = field(default_factory=list)

    def _set_state(self, state, now):
        if state not in TRANSITIONS[self.state]:
            raise ValueError(f"illegal transition {self.state} -> {state}")
        self.state = state
        self.state_since = now
        limit = STATE_POLICY[state]["deadline_s"]
        self.deadline = now + limit if limit is not None else float("inf")

    def record(self, kind, now, **extra):
        entry = {"kind": kind, "at": now, "event_id": self.event_id,
                 "generation": self.generation, **extra}
        self.telemetry.append(entry)
        return entry


class LeaseStore:
    """Thread-safe atomic claim/checkpoint store (one winner per event)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._leases = {}
        self.max_status_seq = 0  # stale-STATUS guard checkpoint

    def assign(self, event_id, role, issue, now, status_seq=None):
        with self._lock:
            if status_seq is not None:
                if status_seq < self.max_status_seq:
                    return {"result": "stale_status_ignored",
                            "max_status_seq": self.max_status_seq}
                self.max_status_seq = max(self.max_status_seq, status_seq)
            if event_id in self._leases:
                return {"result": "duplicate_existing", "event_id": event_id}
            lease = Lease(event_id=event_id, role=role, issue=issue,
                          assigned_at=now, state_since=now,
                          deadline=now + STATE_POLICY["assigned"]["deadline_s"])
            lease.record("assigned", now)
            self._leases[event_id] = lease
            return {"result": "assigned", "event_id": event_id,
                    "deadline": lease.deadline}

    def get(self, event_id):
        return self._leases.get(event_id)

    def claim(self, event_id, worker, now, generation=None):
        """Atomic claim: exactly one winner; duplicates change nothing."""
        with self._lock:
            lease = self._leases[event_id]
            if generation is not None and generation != lease.generation:
                return {"result": "fenced", "generation": lease.generation}
            if lease.state != "assigned" or lease.owner is not None:
                return {"result": "duplicate_claim", "owner": lease.owner,
                        "state": lease.state}
            lease.owner = worker
            lease._set_state("claimed", now)
            lease.record("claimed", now, worker=worker)
            return {"result": "claimed", "generation": lease.generation,
                    "deadline": lease.deadline}

    def checkpoint(self, event_id, worker, now, progress, generation):
        """Extend only on real, new progress from the current generation.

        Empty or unchanged progress is a heartbeat-without-progress: it
        is recorded but does NOT move the deadline.
        """
        with self._lock:
            lease = self._leases[event_id]
            if generation != lease.generation:
                return {"result": "fenced", "generation": lease.generation}
            if lease.owner != worker:
                return {"result": "not_owner", "owner": lease.owner}
            digest = hashlib.sha256(progress.encode()).hexdigest() if progress else None
            if not progress or digest == lease.progress_hash:
                lease.record("empty_heartbeat", now, worker=worker)
                return {"result": "empty_heartbeat_no_extension",
                        "deadline": lease.deadline}
            lease.progress_hash = digest
            lease.checkpoint_seq += 1
            if lease.state == "claimed":
                lease._set_state("working", now)
            else:
                lease._set_state("working", now)
            lease.record("checkpoint", now, worker=worker,
                         checkpoint_seq=lease.checkpoint_seq)
            return {"result": "checkpoint", "checkpoint_seq": lease.checkpoint_seq,
                    "deadline": lease.deadline}

    def transition(self, event_id, worker, now, state, generation, reason=""):
        with self._lock:
            lease = self._leases[event_id]
            if generation != lease.generation:
                return {"result": "fenced", "generation": lease.generation}
            if lease.owner not in (None, worker):
                return {"result": "not_owner", "owner": lease.owner}
            lease._set_state(state, now)
            if state == "yield":
                lease.owner = None
                lease.generation += 1  # fence the yielding generation
            lease.record(state, now, worker=worker, reason=reason)
            return {"result": state, "generation": lease.generation,
                    "deadline": lease.deadline}

    def ping(self, event_id, kind, now):
        """Dedupe pings by (event_id, kind, deadline): one per deadline."""
        with self._lock:
            lease = self._leases[event_id]
            key = (event_id, kind, lease.deadline)
            if key in lease.ping_keys:
                lease.record("ping_suppressed_duplicate", now, ping_kind=kind)
                return {"result": "ping_suppressed_duplicate", "key": list(key)}
            lease.ping_keys.add(key)
            lease.record("ping", now, ping_kind=kind)
            return {"result": "ping_sent", "key": list(key)}

    def tick(self, now):
        """Coordinator step: deterministic overdue actions, no spam.

        Overdue assigned/claimed/working -> resume same event (max 2,
        fencing the old generation); the next overdue escalates to Lead
        once.  Blocked overdue escalates; yield overdue reassigns.
        """
        actions = []
        with self._lock:
            for lease in self._leases.values():
                if lease.state in TERMINAL_STATES or now < lease.deadline:
                    continue
                action = STATE_POLICY[lease.state]["overdue_action"]
                if action == "resume":
                    if lease.resume_attempts < MAX_RESUME_ATTEMPTS:
                        lease.resume_attempts += 1
                        lease.generation += 1  # fence dead generation
                        lease.owner = None
                        lease.state = "assigned"
                        lease.state_since = now
                        lease.deadline = now + STATE_POLICY["assigned"]["deadline_s"]
                        lease.record("resume", now,
                                     attempt=lease.resume_attempts)
                        actions.append({"action": "resume",
                                        "event_id": lease.event_id,
                                        "attempt": lease.resume_attempts,
                                        "generation": lease.generation,
                                        "wake_requests": 1})
                    elif not lease.escalated:
                        lease.escalated = True
                        lease.record("escalate_lead", now,
                                     reason="resume_attempts_exhausted")
                        actions.append({"action": "escalate_lead",
                                        "event_id": lease.event_id,
                                        "reason": "resume_attempts_exhausted"})
                    # already escalated: silence, never spam
                elif action == "escalate_lead" and not lease.escalated:
                    lease.escalated = True
                    lease.record("escalate_lead", now, reason="blocked_overdue")
                    actions.append({"action": "escalate_lead",
                                    "event_id": lease.event_id,
                                    "reason": "blocked_overdue"})
                elif action == "reassign":
                    lease.state = "assigned"
                    lease.state_since = now
                    lease.deadline = now + STATE_POLICY["assigned"]["deadline_s"]
                    lease.record("reassign", now)
                    actions.append({"action": "reassign",
                                    "event_id": lease.event_id,
                                    "generation": lease.generation})
        return actions


# ---------------------------------------------------------------- simulator
def _scenario(name, steps):
    store = LeaseStore()
    trace = []
    for step in steps:
        trace.append({"step": step[0], "result": step[1](store)})
    return {"scenario": name, "trace": trace}


def simulate():
    """Deterministic fault-injection replay of the named incidents."""
    out = []

    def stall(event, claim_at, heartbeat_at, tick_times):
        def run(store):
            store.assign(event, "platform", 141, 0)
            store.claim(event, "worker-a", claim_at)
            if heartbeat_at is not None:
                store.checkpoint(event, "worker-a", heartbeat_at,
                                 "progress-1", generation=1)
            actions = []
            for t in tick_times:
                actions.extend(store.tick(t))
                # resumed generation claims again, then dies silently too
                lease = store.get(event)
                if lease.state == "assigned":
                    store.claim(event, "worker-b", t, generation=lease.generation)
            return {"actions": actions,
                    "resume_attempts": store.get(event).resume_attempts,
                    "escalated": store.get(event).escalated,
                    "generation": store.get(event).generation}
        return run

    # Slice A/B: CLAIM (+heartbeat) then silence; resume <=2 then escalate.
    out.append(_scenario("slice_a_claim_then_silent",
                         [("stall", stall("slice-a", 10, None,
                                          [400, 800, 1200, 1600]))]))
    out.append(_scenario("slice_b_heartbeat_then_silent",
                         [("stall", stall("slice-b", 10, 60,
                                          [400, 800, 1200, 1600]))]))
    # 22:24 heartbeat, 22:35 duplicate pings, silence until 22:45 cron:
    # one ping per deadline, resume instead of waiting for cron.
    def incident_2224(store):
        store.assign("evt-2224", "platform", 141, 0)
        store.claim("evt-2224", "worker-a", 30)
        store.checkpoint("evt-2224", "worker-a", 60, "heartbeat-2224", 1)
        pings = [store.ping("evt-2224", "heartbeat_overdue", 660),
                 store.ping("evt-2224", "heartbeat_overdue", 665)]
        actions = store.tick(661)  # resume, do not wait for 22:45 cron
        return {"pings": [p["result"] for p in pings], "actions": actions}
    out.append(_scenario("incident_2224_2245_duplicate_ping",
                         [("run", incident_2224)]))

    def stale_status(store):
        store.assign("evt-new", "platform", 141, 0, status_seq=314)
        return store.assign("evt-old", "platform", 141, 10, status_seq=313)
    out.append(_scenario("stale_status", [("run", stale_status)]))

    def duplicate_wake(store):
        store.assign("evt-dup", "platform", 141, 0)
        return {"first": store.claim("evt-dup", "hook", 5),
                "second": store.claim("evt-dup", "cron", 6)}
    out.append(_scenario("duplicate_wake", [("run", duplicate_wake)]))

    def card_blocked(store):
        store.assign("evt-card", "platform", 141, 0)
        store.claim("evt-card", "worker-a", 5)
        store.transition("evt-card", "worker-a", 30, "blocked", 1,
                         reason="approval_card")
        return {"actions_at_deadline": store.tick(30 + 900),
                "actions_later": store.tick(30 + 1800)}
    out.append(_scenario("card_blocked", [("run", card_blocked)]))

    def breaker_cap(store):
        # Breaker suppressing wakes must surface as escalation, never
        # silent suppression (penalty category), after resume budget.
        store.assign("evt-breaker", "platform", 141, 0)
        actions = []
        for t in (61, 200, 400, 800):
            actions.extend(store.tick(t))
        return {"actions": actions,
                "penalty_if_suppressed_silently":
                    evaluate_penalty_gate(["breaker_suppress_without_warning"])}
    out.append(_scenario("breaker_cap", [("run", breaker_cap)]))
    return {"policy_version": POLICY_VERSION, "scenarios": out}


def measure_overhead(n=2000):
    """Latency + request/token proxy for the coordinator hot path."""
    store = LeaseStore()
    store.assign("evt-overhead", "platform", 141, 0)
    store.claim("evt-overhead", "worker-a", 1)
    samples_ms = []
    for i in range(n):
        start = time.perf_counter()
        store.checkpoint("evt-overhead", "worker-a", 2 + i,
                         f"progress-{i}", generation=1)
        store.tick(2 + i)
        samples_ms.append((time.perf_counter() - start) * 1000)
    samples_ms.sort()
    return {
        "n": n,
        "median_ms": round(statistics.median(samples_ms), 4),
        "p95_ms": round(samples_ms[int(n * 0.95)], 4),
        "wake_requests_per_resume": 1,
        "max_resume_attempts": MAX_RESUME_ATTEMPTS,
        "token_proxy": "one short resume wake per attempt; duplicate "
                       "pings suppressed before any model wake",
    }


def module_checksum():
    data = Path(__file__).read_bytes()
    return {"policy_version": POLICY_VERSION,
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["simulate", "checksum",
                                            "overhead", "penalty"])
    parser.add_argument("categories", nargs="*",
                        help="penalty categories for the penalty command")
    args = parser.parse_args(argv)
    if args.command == "simulate":
        print(json.dumps(simulate(), indent=2, sort_keys=True))
    elif args.command == "checksum":
        print(json.dumps(module_checksum(), indent=2, sort_keys=True))
    elif args.command == "overhead":
        print(json.dumps(measure_overhead(), indent=2, sort_keys=True))
    else:
        print(json.dumps(evaluate_penalty_gate(args.categories),
                         indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
