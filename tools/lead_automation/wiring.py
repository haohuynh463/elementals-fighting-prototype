#!/usr/bin/env python3
"""Production wiring for the execution-lease coordinator (Issue #141).

Event ``platform-wire-execution-lease-20261223-0023`` (+ amendment
``platform-process-report-gate-20261223-0024``). ``execution_lease.py``
is the deterministic core; this module is the wiring layer the deployed
Lead hook / assign path calls so the rules run on the production path,
not only as a library + tests:

- W1: ``assign_with_lease`` creates the lease + watchdog expectations
  atomically *before* any comment/STATUS/signal write. If a writer
  fails, lease + expectation stay armed (fail toward alerting).
  ``ingest_trace`` feeds CLAIM/checkpoint/DONE/verdict traces back so
  the watchdog never false-alerts on work that already traced
  (replay: watchdog false QA-heartbeat alert 23:45:32 22/12/2026
  because the verdict was never ingested; QA CLAIM 00:15:41 23/12
  landing seconds after a Lead ping must suppress further pings).
- W2: ``reconcile_wiring`` stale guard -- a reconcile body whose STATUS
  seq is older than the newest known seq deletes nothing and recreates
  nothing; a DONE/tombstoned event is never recreated (replay:
  stale-reconcile seq=325 deleting the QA expectation created at
  seq=326, 00:12:34 + 00:13:31 23/12/2026).
- W3: wired checkpoints must carry the owning worker *and* the fencing
  generation; missing/wrong fence is rejected, empty heartbeat never
  extends the deadline.
- W4: deterministic deadline + action for every state
  (idle/assigned/pickup-late/claimed/working/long-running/blocked/
  needs-help/done); overdue resume at most twice with ping dedupe by
  ``event+kind+deadline``, then escalate to Lead.
- W5: card-plan guard + penalty gate on the wired path; an unplanned
  card-risk operation is ``BLOCKED_SYSTEM`` before it runs and the
  incident keeps pilot FAIL / reward not claimable.
- W6: per-assignment overhead (latency/request/token-proxy) and a
  checksum manifest + dry-run sync contract for the deployed copy.
  Lead syncs the deployed copy only after QA PASS exact-head + merge
  and verifies with this manifest; this module never writes the
  deployed copy itself.

Pure and clock-injected like the core: writers are callables, so every
rule is fault-injection testable without GitHub.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

try:  # package import (tests / CI)
    from . import execution_lease as el
except ImportError:  # direct script run from this directory
    import execution_lease as el  # type: ignore

CANONICAL_FILES = (
    "lead_automation.py", "watchdog.py", "execution_lease.py",
    "wiring.py", "report_validator.py",
)

# W4: every state has a deterministic action; active states require a
# deadline. There is no wait-without-deadline state.
STATE_ACTIONS = {
    "idle": {"deadline_required": False, "action": "wait_assignment",
             "overdue_action": None},
    "assigned": {"deadline_required": True, "action": "await_ack",
                 "overdue_action": "resume"},
    "pickup-late": {"deadline_required": True,
                    "action": "require_late_pickup_report",
                    "overdue_action": "resume"},
    "claimed": {"deadline_required": True, "action": "await_checkpoint",
                "overdue_action": "resume"},
    "working": {"deadline_required": True, "action": "await_checkpoint",
                "overdue_action": "resume"},
    "long-running": {"deadline_required": True,
                     "action": "await_checkpoint_or_heartbeat_evidence",
                     "overdue_action": "resume"},
    "blocked": {"deadline_required": True,
                "action": "await_lead_decision_with_deadline",
                "overdue_action": "escalate_lead"},
    "needs-help": {"deadline_required": True,
                   "action": "await_lead_decision_with_deadline",
                   "overdue_action": "escalate_lead"},
    "done": {"deadline_required": False, "action": "terminal",
             "overdue_action": None},
}
TERMINAL_TRACE_KINDS = {"done", "verdict", "blocked", "yield"}

# Coordinator auto-ping + Muse Connection escalate wiring
# (event platform-coordinator-auto-escalate-wiring-20261224-2210).
# Shadow/local only: decisions are intent records (sent=False) with
# dedupe keys; this module never sends a ping/signal itself.
MAX_PING_DECISIONS = 2
PING_INTERVAL_S = 60
ESCALATE_AFTER_S = 300


def new_wiring_registry() -> dict:
    reg = el.new_registry()
    reg.update({
        "expectations": [],          # watchdog expectations (W1)
        "tombstones": {},            # event_id -> status seq (W2)
        "known_max_seq": None,       # monotonic STATUS seq fence (W2)
        "traces": [],                # ingested worker traces (W1)
        "overhead_by_event": {},     # W6
        "write_order": [],           # assign write-order audit (W1)
        "coordinator": {},           # auto-ping/escalate intents
    })
    return reg


def _record_overhead(reg: dict, event_id: str, *, latency_ms: float,
                     requests: int = 0, token_proxy: int = 0) -> dict:
    rec = reg.setdefault("overhead_by_event", {}).setdefault(
        event_id, {"latency_ms": 0.0, "requests": 0, "token_proxy": 0,
                   "decisions": 0})
    rec["latency_ms"] = round(rec["latency_ms"] + latency_ms, 3)
    rec["requests"] += requests
    rec["token_proxy"] += token_proxy
    rec["decisions"] += 1
    return rec


def overhead_for_event(reg: dict, event_id: str) -> dict:
    """W6: measured overhead for one assignment (never a guess)."""
    rec = reg.get("overhead_by_event", {}).get(event_id)
    if not rec:
        return {"event_id": event_id, "latency_ms": 0.0, "requests": 0,
                "token_proxy": 0, "decisions": 0, "measured": False}
    return {"event_id": event_id, **rec, "measured": True}


def _coord_state(reg: dict, event_id: str, *, now: int,
                 role: str = "") -> dict:
    coord = reg.setdefault("coordinator", {})
    state = coord.get(event_id)
    if state is None:
        state = {"event_id": event_id, "role": role, "owner": None,
                 "last_progress_at": now, "ping_intents": [],
                 "escalate_intent": None}
        coord[event_id] = state
    return state


def _valid_coord_state(state) -> bool:
    if not isinstance(state, dict):
        return False
    last = state.get("last_progress_at")
    if isinstance(last, bool) or not isinstance(last, (int, float)) \
            or last != last or last in (float("inf"), float("-inf")) \
            or last < 0:
        return False
    intents = state.get("ping_intents")
    if not isinstance(intents, list) \
            or len(intents) > MAX_PING_DECISIONS:
        return False
    for i, intent in enumerate(intents, start=1):
        if not isinstance(intent, dict) \
                or intent.get("dedupe_key") != \
                f"{state.get('event_id')}:ping:{i}" \
                or intent.get("sent") is not False:
            return False
    esc = state.get("escalate_intent")
    if esc is not None and (not isinstance(esc, dict)
                            or esc.get("dedupe_key") !=
                            f"{state.get('event_id')}:escalate"
                            or esc.get("channel") != "muse-connection"
                            or esc.get("sent") is not False):
        return False
    return True


def _make_intent(state: dict, kind: str, attempt: int, now) -> dict:
    return {"kind": kind,
            "channel": "worker-direct" if kind == "ping"
                       else "muse-connection",
            "dedupe_key": f"{state['event_id']}:ping:{attempt}"
                          if kind == "ping"
                          else f"{state['event_id']}:escalate",
            "event_id": state["event_id"], "role": state.get("role", ""),
            "attempt": attempt, "at": now, "shadow": True,
            "sent": False}


def coordinator_decision(reg: dict, *, event_id: str, now,
                         actor: str | None = None,
                         generation: int | None = None) -> dict:
    """Auto-ping (max 2) then one escalate intent after >300s silence.

    Silence runs from the last *real* progress (assign/claim/fenced
    checkpoint with changed progress). Empty heartbeats never reset
    it. Assigned-but-unclaimed events alarm on the same path.
    Replay/restart (same registry) returns the stored intent.
    A stale actor/generation creates no intent. Malformed state,
    NaN/negative time, and clock skew fail closed.
    """
    started = time.perf_counter()
    def done(out, intent=None):
        payload = len(json.dumps(intent, sort_keys=True)) if intent else 0
        overhead = {"latency_ms": round(
                        (time.perf_counter() - started) * 1000, 3),
                    "requests": 0,
                    "token_proxy": (payload + 3) // 4}
        if isinstance(event_id, str) and event_id:
            _record_overhead(reg, event_id,
                             latency_ms=overhead["latency_ms"],
                             requests=0,
                             token_proxy=overhead["token_proxy"])
        return {**out, "overhead": overhead}
    if not isinstance(event_id, str) or not event_id.strip() \
            or isinstance(now, bool) \
            or not isinstance(now, (int, float)) or now != now \
            or now in (float("inf"), float("-inf")) or now < 0:
        return done({"result": "invalid_argument",
                     "fallback": "github-status"})
    lease = reg.get("leases", {}).get(event_id)
    if lease is None:
        return done({"result": "unknown_event", "event_id": event_id,
                     "fallback": "github-status"})
    state = reg.get("coordinator", {}).get(event_id)
    if state is None:
        # Pre-wiring registry: silence runs from lease creation trace
        # if known, else from now (never fabricate an earlier start).
        state = _coord_state(reg, event_id, now=now,
                             role=lease.get("role", ""))
    if not _valid_coord_state(state):
        return done({"result": "malformed_state",
                     "event_id": event_id,
                     "fallback": "github-status"})
    if actor is not None or generation is not None:
        if state.get("owner") != actor \
                or lease.get("generation") != generation:
            return done({"result": "stale_fence",
                         "event_id": event_id,
                         "current_generation": lease.get("generation")})
    if state["escalate_intent"] is not None:
        return done({"result": "none", "reason": "escalate_replay",
                     "duplicate": True,
                     "intent": state["escalate_intent"]},
                    state["escalate_intent"])
    if lease["state"] in el.TERMINAL:
        return done({"result": "none",
                     "reason": f"state_{lease['state']}",
                     "event_id": event_id})
    silence = now - state["last_progress_at"]
    if silence < 0:
        return done({"result": "none", "reason": "clock_skew",
                     "event_id": event_id})
    if silence > ESCALATE_AFTER_S:
        intent = _make_intent(state, "escalate", 1, now)
        state["escalate_intent"] = intent
        return done({"result": "escalate", "event_id": event_id,
                     "intent": intent, "silence_s": silence}, intent)
    count = len(state["ping_intents"])
    if count >= MAX_PING_DECISIONS:
        return done({"result": "none",
                     "reason": "ping_cap_wait_escalate",
                     "event_id": event_id, "silence_s": silence})
    if silence < PING_INTERVAL_S * (count + 1):
        return done({"result": "none", "reason": "not_due",
                     "event_id": event_id, "silence_s": silence})
    intent = _make_intent(state, "ping", count + 1, now)
    state["ping_intents"].append(intent)
    return done({"result": "ping", "event_id": event_id,
                 "n": count + 1, "intent": intent,
                 "silence_s": silence}, intent)


def resume_worker(reg: dict, *, event_id: str, now, actor: str,
                  generation: int) -> dict:
    """Fence-checked resume: only the lease holder may re-evaluate."""
    if not actor or generation is None:
        return {"result": "stale_fence", "event_id": event_id}
    return coordinator_decision(reg, event_id=event_id, now=now,
                                actor=actor, generation=generation)


def _upsert_expectation(reg: dict, *, event_id: str, role: str,
                        issue: int, kind: str, deadline: int,
                        source: str, status_seq) -> dict:
    reg["expectations"] = [
        e for e in reg["expectations"]
        if not (e["event_id"] == event_id and e["kind"] == kind)]
    exp = {"event_id": event_id, "role": role, "issue": int(issue),
           "kind": kind, "deadline": int(deadline), "source": source,
           "status_seq": status_seq, "last_trace_at": None,
           "satisfied": False}
    reg["expectations"].append(exp)
    return exp


def assign_with_lease(reg: dict, *, event_id: str, role: str, issue: int,
                      now: int, status_seq: int | None = None,
                      ack_s: int = el.DEFAULT_ACK_S,
                      heartbeat_s: int = el.DEFAULT_HEARTBEAT_S,
                      writers: dict | None = None) -> dict:
    """W1: lease + expectations atomically before comment/STATUS/signal.

    ``writers`` maps "comment"/"status"/"signal" to zero-arg callables
    (the deployed path passes the real GitHub writes). They run only
    after the lease and both expectations are stored, in that order.
    A writer failure leaves lease + expectations armed and returns
    ``assign_failed_expectation_armed`` -- never a silent assignment.
    Re-assigning the same event_id is a duplicate: no writer runs.
    """
    started = time.perf_counter()
    if event_id in reg.get("leases", {}):
        _record_overhead(reg, event_id,
                         latency_ms=(time.perf_counter() - started) * 1000)
        return {"result": "duplicate_existing", "event_id": event_id,
                "state": reg["leases"][event_id]["state"],
                "writers_run": []}
    if event_id in reg.get("tombstones", {}):
        # Only an explicit assign re-arms a tombstoned event (W2).
        reg["tombstones"].pop(event_id, None)
    _coord_state(reg, event_id, now=now, role=role)
    created = el.create_lease(reg, event_id=event_id, role=role,
                              issue=issue, now=now, ack_s=ack_s,
                              heartbeat_s=heartbeat_s)
    lease = reg["leases"][event_id]
    _upsert_expectation(reg, event_id=event_id, role=role, issue=issue,
                        kind="ack", deadline=now + ack_s,
                        source="assign", status_seq=status_seq)
    _upsert_expectation(reg, event_id=event_id, role=role, issue=issue,
                        kind="heartbeat", deadline=now + heartbeat_s,
                        source="assign", status_seq=status_seq)
    if status_seq is not None and (
            reg.get("known_max_seq") is None
            or status_seq > reg["known_max_seq"]):
        reg["known_max_seq"] = status_seq
    reg.setdefault("write_order", []).append(
        {"event_id": event_id, "step": "lease_and_expectations",
         "at": now})
    writers_run: list[str] = []
    phase = "expectations_written"
    for step in ("comment", "status", "signal"):
        fn = (writers or {}).get(step)
        if fn is None:
            continue
        try:
            fn()
        except Exception as exc:  # expectation stays armed; fail loud
            _record_overhead(
                reg, event_id,
                latency_ms=(time.perf_counter() - started) * 1000,
                requests=len(writers_run))
            return {"result": "assign_failed_expectation_armed",
                    "event_id": event_id, "phase": phase,
                    "failed_step": step, "error": repr(exc)[:300],
                    "writers_run": writers_run,
                    "deadline": lease["deadline"]}
        writers_run.append(step)
        phase = f"{step}_done"
        reg["write_order"].append(
            {"event_id": event_id, "step": step, "at": now})
    _record_overhead(reg, event_id,
                     latency_ms=(time.perf_counter() - started) * 1000,
                     requests=len(writers_run))
    return {"result": "assigned", "event_id": event_id,
            "deadline": created["deadline"],
            "generation": created["generation"],
            "writers_run": writers_run, "phase": phase,
            "overhead": overhead_for_event(reg, event_id)}


def amend_with_lease(reg: dict, *, event_id: str, now: int,
                     writers: dict | None = None) -> dict:
    """SR-2: amendment for an existing event never re-arms ACK.

    After CLAIM/checkpoint the ack expectation is satisfied; after
    DONE/verdict the event is tombstoned. An amendment may still run
    its comment/status/signal writers, but it must not reset the ack
    deadline/satisfied flag or resurrect expectations -- that was a
    false-overdue / watchdog-blindness source. Unknown events are
    rejected: an amendment is not an assign.
    """
    lease = reg.get("leases", {}).get(event_id)
    traced = [t for t in reg.get("traces", [])
              if t.get("event_id") == event_id
              and t.get("kind") in ("claim", "checkpoint", "pr",
                                    "pr_push", "done", "verdict")]
    if lease is None and event_id not in reg.get("tombstones", {}):
        return {"result": "unknown_event", "event_id": event_id,
                "ack_rearmed": False, "writers_run": []}
    state = lease["state"] if lease is not None else "done"
    ack_before = [(e["deadline"], e.get("satisfied"))
                  for e in reg.get("expectations", [])
                  if e["event_id"] == event_id and e["kind"] == "ack"]
    writers_run: list[str] = []
    for step in ("comment", "status", "signal"):
        fn = (writers or {}).get(step)
        if fn is None:
            continue
        try:
            fn()
        except Exception as exc:
            return {"result": "amend_failed_ack_not_rearmed",
                    "event_id": event_id, "state": state,
                    "failed_step": step, "error": repr(exc)[:300],
                    "ack_rearmed": False, "writers_run": writers_run}
        writers_run.append(step)
    ack_after = [(e["deadline"], e.get("satisfied"))
                 for e in reg.get("expectations", [])
                 if e["event_id"] == event_id and e["kind"] == "ack"]
    assert ack_after == ack_before  # amendment never touches ACK
    return {"result": "amended_no_ack_rearm", "event_id": event_id,
            "state": state, "traced_kinds": [t["kind"] for t in traced],
            "ack_rearmed": False, "writers_run": writers_run}


def ingest_trace(reg: dict, *, event_id: str, kind: str, now: int,
                 worker: str | None = None,
                 generation: int | None = None,
                 progress_hash: str = "", evidence: str = "",
                 comment_id=None, progress: bool | None = None) -> dict:
    """W1/W3: feed a worker trace into lease + expectations.

    CLAIM satisfies the ack expectation; checkpoint (owning worker +
    fencing generation mandatory) satisfies/extends heartbeat only on
    real progress; DONE/verdict/blocked clears expectations and
    tombstones the event so neither watchdog nor stale reconcile can
    resurrect it. Ingesting is what stops false watchdog alerts.
    """
    started = time.perf_counter()
    lease = reg.get("leases", {}).get(event_id)
    if lease is None:
        return {"result": "unknown_event", "event_id": event_id}
    trace = {"event_id": event_id, "kind": kind, "at": now,
             "worker": worker, "comment_id": comment_id}
    if kind == "claim":
        if not worker:
            return {"result": "rejected_missing_worker",
                    "event_id": event_id}
        out = el.claim(reg, event_id=event_id, worker=worker, now=now,
                       expected_generation=generation)
        if out["result"] in ("claimed", "already_claimed"):
            state = _coord_state(reg, event_id, now=now)
            state["owner"] = worker
            state["last_progress_at"] = now
            for exp in reg["expectations"]:
                if exp["event_id"] == event_id:
                    exp["last_trace_at"] = now
                    if exp["kind"] == "ack":
                        exp["satisfied"] = True
                    if exp["kind"] == "heartbeat":
                        exp["deadline"] = lease["deadline"]
    elif kind in ("checkpoint", "pr", "pr_push"):
        # F1 (QA FAIL PR #162): a PR push is real progress. kind
        # "pr"/"pr_push" maps to a fenced checkpoint (owning worker +
        # generation + changed progress_hash/head + evidence), so the
        # watchdog never false-alerts after a push (replay 00:55:31).
        # W3: worker owning the lease AND generation are both mandatory
        # on the wired path (QA note on PR #161: simulate() did not
        # pass worker; production wiring must).
        if not worker or generation is None:
            return {"result": "rejected_missing_fence",
                    "event_id": event_id,
                    "deadline": lease["deadline"]}
        out = el.checkpoint(reg, event_id=event_id,
                            generation=generation,
                            progress_hash=progress_hash,
                            evidence=evidence, now=now, worker=worker)
        if out["result"] == "checkpoint":
            _coord_state(reg, event_id, now=now)[
                "last_progress_at"] = now
            for exp in reg["expectations"]:
                if exp["event_id"] == event_id \
                        and exp["kind"] == "heartbeat":
                    exp["deadline"] = lease["deadline"]
                    exp["last_trace_at"] = now
    elif kind in TERMINAL_TRACE_KINDS:
        to = "done" if kind in ("done", "verdict") else kind
        gen = generation if generation is not None else lease["generation"]
        out = el.transition(reg, event_id=event_id, generation=gen,
                            to=to, now=now, reason=kind)
        if out["result"] == to:
            reg["expectations"] = [
                e for e in reg["expectations"]
                if e["event_id"] != event_id]
            reg.setdefault("tombstones", {})[event_id] = \
                reg.get("known_max_seq")
    elif kind == "heartbeat":
        # Empty heartbeat never resets the escalate clock; only a
        # fenced heartbeat explicitly carrying real progress does.
        if progress is not True:
            out = {"result": "heartbeat_empty_no_reset"}
        elif not worker or generation is None \
                or _coord_state(reg, event_id, now=now).get("owner") \
                != worker or lease["generation"] != generation:
            out = {"result": "stale_fence"}
        else:
            _coord_state(reg, event_id, now=now)[
                "last_progress_at"] = now
            out = {"result": "heartbeat_progress"}
    elif kind == "ping":
        out = ping_worker(reg, event_id=event_id, kind="ack",
                          deadline=lease["deadline"], now=now)
    else:
        return {"result": "unknown_trace_kind", "kind": kind}
    reg.setdefault("traces", []).append(trace)
    _record_overhead(reg, event_id,
                     latency_ms=(time.perf_counter() - started) * 1000)
    return {"event_id": event_id, "kind": kind, **out}


def ping_worker(reg: dict, *, event_id: str, kind: str, deadline: int,
                now: int) -> dict:
    """W4: one ping per event+kind+deadline; a CLAIM trace suppresses it.

    Replay: Lead ping at 00:15:33, QA CLAIM at 00:15:41 (23/12/2026) --
    after the CLAIM trace is ingested, further pings for the same
    deadline are suppressed instead of stacking on the worker.
    """
    lease = reg.get("leases", {}).get(event_id)
    if lease is not None and lease["state"] in ("claimed", "working") \
            and kind == "ack":
        return {"result": "suppressed_claim_exists",
                "event_id": event_id, "state": lease["state"]}
    if lease is not None and lease["state"] in el.TERMINAL:
        return {"result": "suppressed_terminal", "event_id": event_id,
                "state": lease["state"]}
    key = el.ping_key(event_id, kind, deadline)
    pings = reg.setdefault("pings", {})
    if key in pings:
        return {"result": "deduped_no_ping", "ping_key": key}
    pings[key] = now
    return {"result": "ping", "ping_key": key, "event_id": event_id}


def watchdog_evaluate(reg: dict, *, now: int) -> dict:
    """W1/W4: alerts only for expectations with no ingested trace.

    An expectation whose ack/heartbeat trace was ingested (claim,
    checkpoint, done, verdict) never alerts. Overdue active leases go
    through the core coordinator: resume at most twice (ping deduped),
    then escalate to Lead.
    """
    alerts = []
    for exp in reg.get("expectations", []):
        lease = reg.get("leases", {}).get(exp["event_id"])
        if lease is None or lease["state"] in el.TERMINAL:
            continue
        if exp.get("satisfied"):
            continue
        if exp["kind"] == "ack" and lease["state"] in (
                "claimed", "working"):
            continue  # CLAIM trace ingested: no false ack alert
        if now > exp["deadline"]:
            alerts.append({"event_id": exp["event_id"],
                           "kind": exp["kind"],
                           "deadline": exp["deadline"],
                           "state": lease["state"]})
    actions = el.evaluate(reg, now=now)
    # Keep heartbeat expectation deadlines in step with resumed leases.
    for exp in reg.get("expectations", []):
        lease = reg.get("leases", {}).get(exp["event_id"])
        if lease is not None and exp["kind"] == "heartbeat" \
                and lease["state"] not in el.TERMINAL:
            exp["deadline"] = max(exp["deadline"], lease["deadline"])
    return {"alerts": alerts, "actions": actions}


def reconcile_wiring(reg: dict, *, status_seq: int | None,
                     active_events: dict, now: int,
                     heartbeat_s: int = 300) -> dict:
    """W2: reconcile STATUS active events into expectations, stale-safe.

    ``active_events`` maps event_id -> {"role":..., "issue":...}.
    A body with seq older than the newest known seq (or no seq) is a
    safe no-op: it deletes nothing and recreates nothing, however
    active its lines look. Tombstoned/DONE events are never recreated.
    Assign-source expectations are never cleared on mere absence from
    STATUS; only reconcile-source expectations auto-clear.
    """
    # SR-1: known max is a floor from every durable source, never
    # only the cached counter -- a registry restored/reset beside
    # newer expectations/tombstones must still fence stale bodies
    # (seq=352/353 deleting seq=354 expectations, 23/12/2026).
    known_max = reg.get("known_max_seq")
    for exp in reg.get("expectations", []):
        value = exp.get("status_seq")
        if isinstance(value, int) and (known_max is None
                                       or value > known_max):
            known_max = value
    for value in reg.get("tombstones", {}).values():
        if isinstance(value, int) and (known_max is None
                                       or value > known_max):
            known_max = value
    if known_max is not None:
        reg["known_max_seq"] = known_max
    if status_seq is None or (known_max is not None
                              and status_seq < known_max):
        return {"result": "skipped_stale_status_seq", "seq": status_seq,
                "known_max_seq": known_max, "created": [],
                "cleared": []}
    created = []
    for event_id, info in sorted(active_events.items()):
        if event_id in reg.get("tombstones", {}):
            continue  # DONE event: never recreate (W2)
        lease = reg.get("leases", {}).get(event_id)
        if lease is not None and lease["state"] in el.TERMINAL:
            continue
        if not any(e["event_id"] == event_id
                   for e in reg["expectations"]):
            _upsert_expectation(
                reg, event_id=event_id, role=info.get("role", ""),
                issue=info.get("issue") or 0, kind="heartbeat",
                deadline=now + heartbeat_s, source="reconcile-status",
                status_seq=status_seq)
            created.append(event_id)
    cleared = []
    keep = []
    for exp in reg["expectations"]:
        if exp["event_id"] in active_events:
            keep.append(exp)
        elif exp.get("source") == "reconcile-status" and (
                not isinstance(exp.get("status_seq"), int)
                or status_seq > exp["status_seq"]):
            # SR-1: absence at/below the seq that saw it active is
            # not proof of finishing; only a fresher seq clears (and
            # tombstones) a reconcile-source expectation.
            cleared.append(exp["event_id"])
            reg.setdefault("tombstones", {})[exp["event_id"]] = status_seq
        else:
            keep.append(exp)  # assign/manual: retain, fail to alerting
    reg["expectations"] = keep
    if known_max is None or status_seq > known_max:
        reg["known_max_seq"] = status_seq
    return {"result": "reconciled", "seq": status_seq,
            "created": created, "cleared": sorted(set(cleared)),
            "known_max_seq": reg["known_max_seq"]}


def state_action(state: str, *, overdue: bool = False,
                 resume_attempts: int = 0) -> dict:
    """W4: deterministic action for every state, incl. adversarial ones."""
    spec = STATE_ACTIONS.get(state)
    if spec is None:
        return {"state": state, "action": "escalate_lead",
                "deadline_required": True,
                "reason": "unknown_state_fail_closed"}
    action = spec["action"]
    if overdue and spec["overdue_action"]:
        action = spec["overdue_action"]
        if action == "resume" and resume_attempts >= el.MAX_RESUMES:
            action = "escalate_lead"
    return {"state": state, "action": action,
            "deadline_required": spec["deadline_required"],
            "max_resumes": el.MAX_RESUMES}


def guard_card_operation_wired(reg: dict, *, operation: str,
                               account: str, event_id: str, now: int,
                               plan: dict | None) -> dict:
    """W5: card-plan guard + penalty gate on the production path."""
    out = el.guard_card_operation(reg, operation=operation,
                                  account=account, event_id=event_id,
                                  now=now, plan=plan)
    out["pilot_status"] = reg.get("pilot", {}).get("status")
    out["reward_claimable"] = el.reward_window_status(
        reg, now=now)["reward_claimable"]
    return out


def checksum_manifest(base: Path | None = None,
                      files: tuple = CANONICAL_FILES) -> dict:
    """W6/P4: sha256 manifest of the canonical deployed-copy files."""
    base = base or Path(__file__).resolve().parent
    manifest = {}
    for name in files:
        path = base / name
        manifest[name] = hashlib.sha256(path.read_bytes()).hexdigest() \
            if path.exists() else None
    return {"algorithm": "sha256", "files": manifest,
            "sync_contract": (
                "Lead syncs the deployed copy only after QA PASS "
                "exact-head + merge, copies exactly these files, then "
                "verifies every sha256 against this manifest; any "
                "mismatch or missing file blocks declaring wiring "
                "deployed. Dry-run first: verify_manifest() writes "
                "nothing.")}


def verify_manifest(manifest: dict, base: Path) -> dict:
    """W6/P4: dry-run sync check -- compare, write nothing."""
    mismatches, missing = [], []
    for name, expected in manifest.get("files", {}).items():
        path = base / name
        if not path.exists():
            missing.append(name)
        elif hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            mismatches.append(name)
    return {"result": "in_sync" if not mismatches and not missing
            else "out_of_sync",
            "mismatches": mismatches, "missing": missing,
            "writes_performed": 0}


def dry_run_scenarios() -> dict:
    """Fault-injection replays of the real incidents (W1-W5)."""
    out = {}
    # W2 replay: assignment at seq=326, stale reconcile seq=325.
    reg = new_wiring_registry()
    assign_with_lease(reg, event_id="qa-326", role="qa", issue=141,
                      now=1000, status_seq=326)
    stale = reconcile_wiring(reg, status_seq=325, active_events={},
                             now=1100)
    out["stale_reconcile_seq325_vs_326"] = {
        "reconcile": stale,
        "expectations_kept": len(reg["expectations"])}
    # W1 replay: verdict ingested -> watchdog must not false-alert.
    reg = new_wiring_registry()
    assign_with_lease(reg, event_id="qa-verdict", role="qa", issue=141,
                      now=0, status_seq=330)
    ingest_trace(reg, event_id="qa-verdict", kind="claim", now=10,
                 worker="qa")
    ingest_trace(reg, event_id="qa-verdict", kind="verdict", now=20,
                 worker="qa")
    out["verdict_ingested_no_false_alert"] = watchdog_evaluate(
        reg, now=100000)
    # SR-3 replay 02:02-02:12+07 23/12/2026: checkpoint/known seq
    # lagged behind a seq=354 assignment; stale seq=352/353 bodies
    # deleted its expectation and recreated a DONE event. With the
    # SR-1 floor derivation both stale passes are no-ops and the
    # fresh seq=355 body still reconciles.
    reg = new_wiring_registry()
    assign_with_lease(reg, event_id="platform-354", role="platform",
                      issue=141, now=0, status_seq=354)
    reg["tombstones"]["presentation-done"] = 353
    reg["known_max_seq"] = 352  # lagging checkpoint (the bug shape)
    stale352 = reconcile_wiring(
        reg, status_seq=352,
        active_events={"presentation-done": {"role": "presentation",
                                             "issue": 141}}, now=10)
    stale353 = reconcile_wiring(reg, status_seq=353,
                                active_events={}, now=20)
    fresh355 = reconcile_wiring(
        reg, status_seq=355,
        active_events={"platform-354": {"role": "platform",
                                        "issue": 141},
                       "qa-355": {"role": "qa", "issue": 141}}, now=30)
    out["stale_reconcile_seq352_353_vs_354"] = {
        "stale352": stale352, "stale353": stale353,
        "fresh355_created": fresh355["created"],
        "expectations_kept": sorted(
            e["event_id"] for e in reg["expectations"])}
    # W5: unplanned card op blocked before it runs.
    reg = new_wiring_registry()
    assign_with_lease(reg, event_id="e-card", role="platform",
                      issue=141, now=0, status_seq=330)
    out["unplanned_card"] = guard_card_operation_wired(
        reg, operation="cloudflare:deploy", account="platform",
        event_id="e-card", now=10, plan=None)
    return out


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dry-run", action="store_true",
                   help="replay wiring fault scenarios, print JSON")
    p.add_argument("--checksum", action="store_true",
                   help="print sha256 manifest for deployed-copy sync")
    args = p.parse_args()
    if args.checksum:
        print(json.dumps(checksum_manifest(), indent=2))
        return 0
    if args.dry_run:
        print(json.dumps(dry_run_scenarios(), ensure_ascii=False,
                         indent=2, default=str))
        return 0
    p.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
