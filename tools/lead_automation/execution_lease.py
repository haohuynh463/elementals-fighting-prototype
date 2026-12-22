#!/usr/bin/env python3
"""Execution lease / resume / penalty gate (Issue #141, 22/12/2026).

Incident pattern this closes: a worker CLAIMs (or heartbeats) and then its
run ends; Lead pings do not resume it, duplicate pings appear, and work
waits for the 15-minute cron (slice A/B; 22:24-22:45 on 22/12/2026).
The watchdog could *alert* on silence but had no lease state machine, no
bounded resume, no ping dedupe across runs, and no machine penalty gate.

This module is the deterministic core, pure and clock-injected so every
rule is fault-injection testable:

1. State machine ``assigned -> claimed -> working(checkpoint) ->
   done|blocked|yield``. Every non-terminal state carries a deadline and
   a deterministic overdue action; there is no wait-without-deadline.
2. Atomic claim/checkpoint with a fencing generation. A checkpoint must
   carry a *changed* progress hash plus evidence; an empty heartbeat is
   rejected and never extends the deadline.
3. Overdue lease: the coordinator resumes the exact event at most twice
   (fencing the old generation each time), dedupes pings by
   ``event+kind+deadline``, then escalates to Lead instead of spamming.
4. Penalty gate (Hao, 22/12/2026 23:10-23:12+07): ANY stall not related
   to wake is a heavy-penalty incident -- claim/heartbeat silence,
   duplicate ping/CLAIM/PR, stale reconcile clearing expectations,
   routine or unplanned approval cards, breaker suppression without
   warning, redundant review/CI, waiting without a deadline, Hao having
   to discover/relay/test, and any other non-wake process stall. One
   such incident makes the pilot FAIL, freezes rollout/game/AI-free,
   and requires root-cause + fault-injection replay + rollback of the
   policy that caused it. Wake latency/missed wake alone is measured
   (weight 0) and does not trip the gate.
5. Card-plan guard: an operation that may raise an approval card is
   allowed only under a Lead-approved plan declared in advance
   (purpose, account, expected card count, exact operation, batch
   window). Anything else is blocked *before* the operation with
   ``BLOCKED_SYSTEM`` and recorded as an unplanned-card incident; a
   worker/helper must never create a surprise card and wait for Hao.
6. Overhead accounting: every decision records request/token-proxy/
   latency counters so the mechanism's cost is a number, not a guess.

Canonical source lives in the repo; the deployed Lead/worker copies sync
from here after QA verdict + merge and verify with ``--checksum``.
``--dry-run`` replays the built-in fault scenarios and prints the trace
without touching GitHub, STATUS, or any registry file.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

STATES = ("assigned", "claimed", "working", "done", "blocked", "yield")
TERMINAL = {"done", "blocked", "yield"}
# Deterministic overdue action per non-terminal state.
OVERDUE_ACTION = {
    "assigned": "resume",
    "claimed": "resume",
    "working": "resume",
}
MAX_RESUMES = 2
DEFAULT_ACK_S = 60
DEFAULT_HEARTBEAT_S = 180

# Heavy-penalty weights for non-wake stalls. Highest: Hao discovering the
# failure instead of the system, and surprise approval cards.
PENALTY_WEIGHTS = {
    "hao_discovered_failure": 100,
    "unplanned_card": 100,
    "routine_card": 95,
    "claim_heartbeat_silence": 90,
    "hao_relay_or_test": 90,
    "stale_reconcile_clears_expectation": 85,
    "duplicate_ping_claim_pr": 80,
    "breaker_suppress_no_warning": 80,
    "other_non_wake_stall": 75,
    "wait_no_deadline": 70,
    "empty_heartbeat_stall": 70,
    "redundant_review_ci": 60,
}
# Wake-only problems are measured, never penalised by this gate.
WAKE_KINDS = {"wake_latency", "wake_missed", "wake_duplicate_delivery"}
FREEZE_ON_PENALTY = ["rollout", "game", "ai_free"]
REQUIRED_AFTER_PENALTY = ["root_cause", "fault_injection_replay",
                          "rollback_causing_policy"]


def new_registry() -> dict:
    return {"leases": {}, "pings": {}, "incidents": [],
            "pilot": {"status": "running", "frozen": [], "required": []},
            "metrics": {"decisions": 0, "requests": 0,
                        "token_proxy": 0, "latency_ms": 0.0}}


def _metric(reg: dict, *, requests: int = 0, token_proxy: int = 0,
            started: float | None = None) -> None:
    m = reg.setdefault("metrics", {"decisions": 0, "requests": 0,
                                   "token_proxy": 0, "latency_ms": 0.0})
    m["decisions"] += 1
    m["requests"] += requests
    m["token_proxy"] += token_proxy
    if started is not None:
        m["latency_ms"] = round(m["latency_ms"]
                                + (time.perf_counter() - started) * 1000, 3)


def create_lease(reg: dict, *, event_id: str, role: str, issue: int,
                 now: int, ack_s: int = DEFAULT_ACK_S,
                 heartbeat_s: int = DEFAULT_HEARTBEAT_S) -> dict:
    """Register an assignment. Re-creating the same event is a duplicate."""
    started = time.perf_counter()
    leases = reg.setdefault("leases", {})
    if event_id in leases:
        _metric(reg, started=started)
        return {"result": "duplicate_existing", "event_id": event_id,
                "state": leases[event_id]["state"]}
    lease = {
        "event_id": event_id, "role": role, "issue": issue,
        "state": "assigned", "generation": 1, "worker": None,
        "created_at": now, "deadline": now + ack_s,
        "ack_s": ack_s, "heartbeat_s": heartbeat_s,
        "progress_hash": None, "checkpoints": 0, "empty_heartbeats": 0,
        "resume_attempts": 0, "history": [
            {"at": now, "state": "assigned", "deadline": now + ack_s}],
    }
    leases[event_id] = lease
    _metric(reg, started=started)
    return {"result": "created", "event_id": event_id,
            "deadline": lease["deadline"], "generation": 1}


def claim(reg: dict, *, event_id: str, worker: str, now: int,
          expected_generation: int | None = None) -> dict:
    """Atomic claim: exactly one worker wins per generation (CAS)."""
    started = time.perf_counter()
    lease = reg.get("leases", {}).get(event_id)
    if lease is None:
        _metric(reg, started=started)
        return {"result": "unknown_event", "event_id": event_id}
    if lease["state"] in TERMINAL:
        _metric(reg, started=started)
        return {"result": "terminal", "state": lease["state"]}
    if (expected_generation is not None
            and expected_generation != lease["generation"]):
        _metric(reg, started=started)
        return {"result": "fenced", "generation": lease["generation"]}
    if lease["state"] in ("claimed", "working"):
        if lease["worker"] == worker:
            # F1 (QA FAIL PR #161): re-CLAIM by the same worker/generation
            # is idempotent. It must never reset the deadline or downgrade
            # working -> claimed; only a checkpoint with changed progress
            # plus evidence extends the lease. Otherwise a worker could
            # re-CLAIM forever and the coordinator would never resume or
            # escalate.
            _metric(reg, started=started)
            return {"result": "already_claimed_idempotent",
                    "state": lease["state"], "worker": lease["worker"],
                    "generation": lease["generation"],
                    "deadline": lease["deadline"]}
        # A second claim on a live lease is a duplicate, never a takeover.
        # Takeover happens only via coordinator resume (generation++).
        record_incident(reg, kind="duplicate_ping_claim_pr",
                        event_id=event_id, now=now,
                        detail=f"duplicate claim by {worker}")
        _metric(reg, started=started)
        return {"result": "duplicate_existing", "worker": lease["worker"],
                "generation": lease["generation"]}
    lease["state"] = "claimed"
    lease["worker"] = worker
    lease["deadline"] = now + lease["heartbeat_s"]
    lease["history"].append({"at": now, "state": "claimed",
                             "deadline": lease["deadline"],
                             "generation": lease["generation"]})
    _metric(reg, started=started)
    return {"result": "claimed", "generation": lease["generation"],
            "deadline": lease["deadline"]}


def checkpoint(reg: dict, *, event_id: str, generation: int,
               progress_hash: str, evidence: str, now: int,
               worker: str | None = None) -> dict:
    """Real-progress checkpoint. Empty/unchanged progress never extends.

    F2 (QA FAIL PR #161): only claimed/working leases may checkpoint, and
    only by the claiming worker at the current generation. A checkpoint
    from ``assigned`` (never CLAIMed) is rejected, never promoted.
    """
    started = time.perf_counter()
    lease = reg.get("leases", {}).get(event_id)
    if lease is None or lease["state"] in TERMINAL:
        _metric(reg, started=started)
        return {"result": "not_active", "event_id": event_id}
    if generation != lease["generation"]:
        _metric(reg, started=started)
        return {"result": "fenced", "generation": lease["generation"]}
    if lease["state"] not in ("claimed", "working"):
        _metric(reg, started=started)
        return {"result": "rejected_invalid_state",
                "state": lease["state"], "deadline": lease["deadline"]}
    if worker is not None and worker != lease["worker"]:
        _metric(reg, started=started)
        return {"result": "rejected_wrong_worker",
                "worker": lease["worker"], "deadline": lease["deadline"]}
    if not progress_hash or not evidence \
            or progress_hash == lease["progress_hash"]:
        lease["empty_heartbeats"] += 1
        if lease["empty_heartbeats"] >= 2:
            record_incident(reg, kind="empty_heartbeat_stall",
                            event_id=event_id, now=now,
                            detail="repeated heartbeat without progress")
        _metric(reg, started=started)
        return {"result": "rejected_no_progress",
                "deadline": lease["deadline"],
                "empty_heartbeats": lease["empty_heartbeats"]}
    lease["state"] = "working"
    lease["progress_hash"] = progress_hash
    lease["checkpoints"] += 1
    lease["empty_heartbeats"] = 0
    lease["resume_attempts"] = 0
    lease["deadline"] = now + lease["heartbeat_s"]
    lease["history"].append({"at": now, "state": "working",
                             "deadline": lease["deadline"],
                             "progress_hash": progress_hash})
    _metric(reg, started=started)
    return {"result": "checkpoint", "deadline": lease["deadline"],
            "checkpoints": lease["checkpoints"]}


def heartbeat(reg: dict, *, event_id: str, generation: int, now: int,
              worker: str | None = None) -> dict:
    """A bare heartbeat is not progress: it never extends the deadline."""
    return checkpoint(reg, event_id=event_id, generation=generation,
                      progress_hash="", evidence="", now=now, worker=worker)


def transition(reg: dict, *, event_id: str, generation: int, to: str,
               now: int, reason: str = "",
               worker: str | None = None) -> dict:
    """Terminal transition, only from claimed/working (F2, QA FAIL #161).

    ``assigned -> done|blocked|yield`` without a CLAIM is rejected; a
    terminal lease cannot transition again. No deliberate exception.
    """
    started = time.perf_counter()
    if to not in TERMINAL:
        raise ValueError(f"transition target must be terminal: {to}")
    lease = reg.get("leases", {}).get(event_id)
    if lease is None:
        _metric(reg, started=started)
        return {"result": "unknown_event", "event_id": event_id}
    if generation != lease["generation"]:
        _metric(reg, started=started)
        return {"result": "fenced", "generation": lease["generation"]}
    if lease["state"] not in ("claimed", "working"):
        _metric(reg, started=started)
        return {"result": "rejected_invalid_state",
                "state": lease["state"], "event_id": event_id}
    if worker is not None and worker != lease["worker"]:
        _metric(reg, started=started)
        return {"result": "rejected_wrong_worker",
                "worker": lease["worker"], "event_id": event_id}
    lease["state"] = to
    lease["history"].append({"at": now, "state": to, "reason": reason})
    _metric(reg, started=started)
    return {"result": to, "event_id": event_id}


def ping_key(event_id: str, kind: str, deadline: int) -> str:
    return f"{event_id}:{kind}:{deadline}"


def evaluate(reg: dict, *, now: int) -> list[dict]:
    """Coordinator pass: deterministic action for every overdue lease.

    Resume at most MAX_RESUMES times (fencing the old generation and
    deduping the ping), then escalate to Lead once per deadline. A lease
    with no deadline is itself a penalty incident, never a silent wait.
    """
    started = time.perf_counter()
    actions = []
    pings = reg.setdefault("pings", {})
    for event_id, lease in sorted(reg.get("leases", {}).items()):
        if lease["state"] in TERMINAL:
            continue
        deadline = lease.get("deadline")
        if not deadline:
            record_incident(reg, kind="wait_no_deadline",
                            event_id=event_id, now=now,
                            detail=f"state {lease['state']} has no deadline")
            lease["deadline"] = now + lease["heartbeat_s"]
            actions.append({"event_id": event_id,
                            "action": "deadline_assigned",
                            "deadline": lease["deadline"]})
            continue
        if now <= deadline:
            continue
        kind = "heartbeat" if lease["state"] != "assigned" else "ack"
        key = ping_key(event_id, kind, deadline)
        if lease["resume_attempts"] >= MAX_RESUMES:
            esc_key = ping_key(event_id, "escalate", deadline)
            if esc_key in pings:
                actions.append({"event_id": event_id,
                                "action": "deduped_no_ping",
                                "ping_key": esc_key})
                continue
            pings[esc_key] = now
            record_incident(reg, kind="claim_heartbeat_silence",
                            event_id=event_id, now=now,
                            detail=f"no progress after {MAX_RESUMES} resumes")
            actions.append({"event_id": event_id,
                            "action": "escalate_lead", "ping_key": esc_key,
                            "resume_attempts": lease["resume_attempts"]})
            continue
        if key in pings:
            actions.append({"event_id": event_id,
                            "action": "deduped_no_ping", "ping_key": key})
            continue
        pings[key] = now
        lease["resume_attempts"] += 1
        lease["generation"] += 1  # fence the stalled generation
        lease["worker"] = None
        lease["state"] = "assigned"
        lease["deadline"] = now + lease["ack_s"]
        lease["history"].append(
            {"at": now, "state": "assigned", "resume": lease["resume_attempts"],
             "generation": lease["generation"], "deadline": lease["deadline"]})
        actions.append({"event_id": event_id, "action": "resume",
                        "attempt": lease["resume_attempts"],
                        "generation": lease["generation"],
                        "ping_key": key, "deadline": lease["deadline"]})
    _metric(reg, requests=len(actions), started=started)
    return actions


def record_incident(reg: dict, *, kind: str, event_id: str, now: int,
                    detail: str = "") -> dict:
    """Penalty gate: one non-wake stall fails the pilot and freezes scope."""
    if kind in WAKE_KINDS:
        incident = {"kind": kind, "event_id": event_id, "at": now,
                    "weight": 0, "penalty": False, "detail": detail}
        reg.setdefault("incidents", []).append(incident)
        return incident
    weight = PENALTY_WEIGHTS.get(kind, PENALTY_WEIGHTS["other_non_wake_stall"])
    incident = {"kind": kind, "event_id": event_id, "at": now,
                "weight": weight, "penalty": True, "detail": detail}
    reg.setdefault("incidents", []).append(incident)
    pilot = reg.setdefault("pilot", {"status": "running",
                                     "frozen": [], "required": []})
    pilot["status"] = "FAIL"
    pilot["frozen"] = list(FREEZE_ON_PENALTY)
    pilot["required"] = list(REQUIRED_AFTER_PENALTY)
    return incident


def guard_card_operation(reg: dict, *, operation: str, account: str,
                         event_id: str, now: int,
                         plan: dict | None) -> dict:
    """Block card-risk operations that Lead did not plan in advance.

    A valid plan names purpose, account, expected card count, the exact
    operation, and the batch window, and is Lead-approved. Anything else
    returns BLOCKED_SYSTEM *before* the operation runs and records an
    unplanned-card penalty incident.
    """
    started = time.perf_counter()
    # Minor (QA FAIL PR #161): a malformed plan (e.g. window_start="bad")
    # must fail closed as BLOCKED_SYSTEM, never raise. Window bounds and
    # expected_cards must be real ints (bool is not accepted as int).
    def _is_int(value) -> bool:
        return isinstance(value, int) and not isinstance(value, bool)

    ok = isinstance(plan, dict) and bool(plan) \
        and plan.get("lead_approved") is True \
        and plan.get("operation") == operation \
        and plan.get("account") == account \
        and bool(plan.get("purpose")) \
        and _is_int(plan.get("expected_cards")) \
        and plan["expected_cards"] >= 1 \
        and _is_int(plan.get("window_start")) \
        and _is_int(plan.get("window_end")) \
        and plan["window_start"] <= now <= plan["window_end"]
    _metric(reg, started=started)
    if ok:
        return {"result": "allowed_planned_card", "operation": operation,
                "expected_cards": plan["expected_cards"]}
    record_incident(reg, kind="unplanned_card", event_id=event_id, now=now,
                    detail=f"card-risk operation {operation} on {account} "
                           "without a Lead-approved plan")
    return {"result": "BLOCKED_SYSTEM", "operation": operation,
            "next": "Lead must declare a card plan (purpose, account, "
                    "expected_cards, exact operation, batch window) and "
                    "proactively ask Hao to confirm; do not retry the "
                    "operation and do not create a surprise card"}


def overhead(reg: dict) -> dict:
    m = reg.get("metrics", {})
    decisions = max(int(m.get("decisions", 0)), 1)
    return {"decisions": m.get("decisions", 0),
            "requests": m.get("requests", 0),
            "token_proxy": m.get("token_proxy", 0),
            "latency_ms_total": m.get("latency_ms", 0.0),
            "latency_ms_per_decision":
                round(m.get("latency_ms", 0.0) / decisions, 3)}


def simulate(events: list[dict]) -> dict:
    """Replay a fault-injection timeline; returns trace + final registry."""
    reg = new_registry()
    trace = []
    for ev in events:
        op, now = ev["op"], int(ev["now"])
        if op == "assign":
            out = create_lease(reg, event_id=ev["event_id"],
                               role=ev.get("role", "platform"),
                               issue=ev.get("issue", 141), now=now)
        elif op == "claim":
            out = claim(reg, event_id=ev["event_id"],
                        worker=ev.get("worker", "w1"), now=now,
                        expected_generation=ev.get("generation"))
        elif op == "checkpoint":
            out = checkpoint(reg, event_id=ev["event_id"],
                             generation=ev["generation"],
                             progress_hash=ev.get("progress_hash", ""),
                             evidence=ev.get("evidence", ""), now=now,
                             worker=ev.get("worker"))
        elif op == "heartbeat":
            out = heartbeat(reg, event_id=ev["event_id"],
                            generation=ev["generation"], now=now,
                            worker=ev.get("worker"))
        elif op == "evaluate":
            out = {"actions": evaluate(reg, now=now)}
        elif op == "incident":
            out = record_incident(reg, kind=ev["kind"],
                                  event_id=ev["event_id"], now=now,
                                  detail=ev.get("detail", ""))
        elif op == "card_op":
            out = guard_card_operation(
                reg, operation=ev["operation"], account=ev["account"],
                event_id=ev["event_id"], now=now, plan=ev.get("plan"))
        elif op in TERMINAL:
            out = transition(reg, event_id=ev["event_id"],
                             generation=ev["generation"], to=op, now=now,
                             reason=ev.get("reason", ""),
                             worker=ev.get("worker"))
        else:
            raise ValueError(f"unknown simulate op: {op}")
        trace.append({"now": now, "op": op, "out": out})
    return {"trace": trace, "registry": reg, "overhead": overhead(reg)}


def fault_scenarios() -> dict[str, list[dict]]:
    """Built-in replays of the real stall patterns (times are offsets)."""
    return {
        # Slice A/B + 22:24-22:45: claim, one heartbeat, then silence;
        # duplicate ping for the same deadline must dedupe, resume is
        # bounded, then escalation + penalty instead of cron-waiting.
        "claim_heartbeat_silence": [
            {"op": "assign", "event_id": "e1", "now": 0},
            {"op": "claim", "event_id": "e1", "now": 30},
            {"op": "checkpoint", "event_id": "e1", "generation": 1,
             "progress_hash": "h1", "evidence": "branch pushed", "now": 60},
            {"op": "evaluate", "now": 300},
            {"op": "evaluate", "now": 301},
            {"op": "evaluate", "now": 400},
            {"op": "evaluate", "now": 500},
            {"op": "evaluate", "now": 501},
        ],
        "duplicate_wake_and_ping": [
            {"op": "assign", "event_id": "e2", "now": 0},
            {"op": "assign", "event_id": "e2", "now": 5},
            {"op": "claim", "event_id": "e2", "worker": "w1", "now": 10},
            {"op": "claim", "event_id": "e2", "worker": "w2", "now": 11},
        ],
        "unplanned_card_blocked": [
            {"op": "assign", "event_id": "e3", "now": 0},
            {"op": "card_op", "event_id": "e3", "now": 10,
             "operation": "cloudflare:deploy", "account": "platform",
             "plan": None},
        ],
    }


def checksum_files(paths: list[Path]) -> dict[str, str]:
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in paths}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dry-run", action="store_true",
                   help="replay built-in fault scenarios, print JSON trace")
    p.add_argument("--checksum", action="store_true",
                   help="sha256 of canonical lead_automation files "
                        "(deployed-copy sync verification)")
    args = p.parse_args()
    here = Path(__file__).resolve().parent
    if args.checksum:
        files = [here / n for n in ("lead_automation.py", "watchdog.py",
                                    "execution_lease.py")]
        print(json.dumps(checksum_files(files), indent=2))
        return 0
    if args.dry_run:
        out = {name: simulate(events)
               for name, events in fault_scenarios().items()}
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    p.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())


# --- Atomic PR creation dedupe + reward/penalty window (23:19-23:24) ---
# Incident 22/12/2026 23:24+07: two parallel runs opened PR #160 and
# #161 for the same event_id. Lead kept #161 canonical and closed #160.
# Machine enforcement: the first PR registered for an event wins; a
# second PR creation attempt for the same event is blocked and recorded
# as a duplicate penalty incident instead of opening another PR.
REWARD_WINDOW = {"start": "2026-12-22T23:19:00+07:00",
                 "end": "2026-12-23T17:00:00+07:00",
                 "clean": True, "incidents": []}


def guard_pr_creation(reg: dict, *, event_id: str, pr_number: int,
                      head: str, now: int) -> dict:
    """Exactly one canonical PR per event_id; second attempt is blocked."""
    started = time.perf_counter()
    prs = reg.setdefault("prs", {})
    existing = prs.get(event_id)
    if existing and existing["pr_number"] != pr_number:
        record_incident(reg, kind="duplicate_ping_claim_pr",
                        event_id=event_id, now=now,
                        detail=f"second PR #{pr_number} blocked; canonical "
                               f"PR #{existing['pr_number']} head "
                               f"{existing['head']}")
        _metric(reg, started=started)
        return {"result": "blocked_duplicate_pr",
                "canonical_pr": existing["pr_number"],
                "canonical_head": existing["head"]}
    prs[event_id] = {"pr_number": pr_number, "head": head, "at": now}
    _metric(reg, started=started)
    return {"result": "canonical_pr", "pr_number": pr_number, "head": head}


def reward_window_status(reg: dict, *, now=None) -> dict:
    """Reward window telemetry: claimable only after end AND clean.

    Minor (QA FAIL PR #161): a clean registry before the window ends
    (17:00+07 23/12/2026) must not read as an early reward claim.
    ``now`` may be epoch seconds (int/float) or an ISO-8601 string;
    omitted/unparseable ``now`` fails closed (not claimable).
    """
    from datetime import datetime

    window = dict(REWARD_WINDOW)
    incidents = [i for i in reg.get("incidents", []) if i.get("penalty")]
    window["incidents"] = incidents
    window["clean"] = not incidents
    ended = False
    try:
        end = datetime.fromisoformat(window["end"])
        if isinstance(now, (int, float)) and not isinstance(now, bool):
            ended = now >= end.timestamp()
        elif isinstance(now, str):
            ended = datetime.fromisoformat(now) >= end
    except (ValueError, OverflowError, OSError):
        ended = False
    window["window_ended"] = ended
    window["reward_claimable"] = bool(window["clean"] and ended)
    return window
