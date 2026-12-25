"""Lifecycle trace + stall classification for agent assignments (Issue #141).

Production enforcement point requested by Lead ASSIGN 8061818328: every
assignment must leave a reconstructable trace
assign/signal/hook-poll/run-start/CLAIM/heartbeat/checkpoint/tool-block/
end-reason/DONE-BLOCKED with a timestamp per segment. This module is the
pure, testable core:

- ``validate_event`` rejects CLAIM/heartbeat/DONE events that are missing
  their required lifecycle fields (the canonical helper enforces the same
  schema at post time; this is the shared definition + watchdog-side check).
- ``classify`` takes a trace and ``now`` and names the exact segment where
  an assignment is stuck, instead of a generic "silent": no-wake,
  ping-no-wake, stalled-after-claim, empty-heartbeat, late-trace,
  duplicate, status-stale, ended-without-terminal, working, completed.
- ``incident_for`` turns a non-healthy classification into an incident
  record with the faulty segment, evidence timestamps and the watchdog
  action (ping -> resume -> escalate) chosen by how far past deadline.
- ``segment_latencies`` measures per-segment latency so overhead is
  reported from data, not estimated.

No network, no secrets: callers feed events parsed from GitHub comments /
bell EVENT.txt / STATUS. Until QA PASS + merge + sync this is advisory:
classifications are evidence, not proof the process is fixed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

STAGES = (
    "assign", "signal", "hook_poll", "run_start", "claim", "heartbeat",
    "checkpoint", "tool_block", "end", "done", "blocked", "handoff",
)
TERMINAL = ("done", "blocked", "handoff")

REQUIRED_FIELDS = {
    "claim": ("target_files", "ttl_deadline", "current_step",
              "next_checkpoint_at"),
    "heartbeat": ("progress", "target_files", "current_step", "evidence",
                  "next_step", "next_checkpoint_at", "blocker"),
    "done": ("duplicate_attempts", "duplicate_sources",
             "card_count_routine", "acceptance_map", "overhead",
             "next_step"),
    "blocked": ("blocker", "next_step"),
    "end": ("end_reason",),
}

# Deadlines (seconds) after the previous segment before it is a stall.
ACK_DEADLINE_S = 60          # assign -> run_start/claim
HEARTBEAT_DEADLINE_S = 300   # claim/last progress -> next progress
STATUS_STALE_S = 3600        # STATUS updated older than this while assigned
TRACE_LATE_S = 120           # event timestamp vs ingestion timestamp


def _parse(ts):
    if isinstance(ts, datetime):
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))


@dataclass
class TraceEvent:
    stage: str
    at: object                      # ISO-8601 str or datetime
    event_id: str = ""
    fields: dict = field(default_factory=dict)
    ingested_at: object = None      # when the watchdog first saw it

    @property
    def ts(self):
        return _parse(self.at)


def _missing(name, value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return True
    # Empty containers are missing only where content is the point.
    # target_files=[] is a real value (QA verdict / read-only work edits
    # no files; precedent PR #108), as are duplicate_sources=[] and
    # duplicate_attempts=0. Only an absent/None/blank target_files is
    # missing, handled above.
    return name in ("acceptance_map", "overhead") \
        and isinstance(value, (list, dict)) and not value


def validate_event(event):
    """Return list of missing required lifecycle fields (empty = valid)."""
    if event.stage not in STAGES:
        return [f"unknown_stage:{event.stage}"]
    return [name for name in REQUIRED_FIELDS.get(event.stage, ())
            if _missing(name, event.fields.get(name))]


def segment_latencies(events):
    """Seconds between consecutive stages, keyed 'a->b'.

    A repeated pair (e.g. heartbeat->heartbeat) keeps every segment:
    the first keeps the plain key, later ones get '#2', '#3', ... so
    earlier latencies are never overwritten/lost.
    """
    ordered = sorted(events, key=lambda e: e.ts)
    out = {}
    seen = {}
    for prev, cur in zip(ordered, ordered[1:]):
        key = f"{prev.stage}->{cur.stage}"
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            key = f"{key}#{seen[key]}"
        out[key] = (cur.ts - prev.ts).total_seconds()
    return out


def _action(overdue_s, deadline_s):
    if overdue_s >= 3 * deadline_s:
        return "escalate"
    if overdue_s >= deadline_s:
        return "resume"
    return "ping"


def classify(events, now, status_updated_at=None):
    """Classify a trace. Returns dict with classification, segment,
    overdue_seconds, action and evidence timestamps."""
    now = _parse(now)
    ordered = sorted(events, key=lambda e: e.ts)
    by_stage = {}
    for e in ordered:
        by_stage.setdefault(e.stage, []).append(e)

    def result(name, segment, overdue=0.0, deadline=ACK_DEADLINE_S,
               evidence=None):
        return {"classification": name, "segment": segment,
                "overdue_seconds": round(max(overdue, 0.0), 1),
                "action": "none" if name in ("working", "completed")
                else _action(overdue, deadline),
                "evidence": evidence or {},
                "latencies": segment_latencies(ordered)}

    # Duplicate: more than one claim/done for the same event_id.
    for stage in ("claim", "done"):
        ids = [e.event_id for e in by_stage.get(stage, []) if e.event_id]
        if len(ids) != len(set(ids)):
            return result("duplicate", stage,
                          evidence={"stage": stage, "count": len(ids)})

    # Unknown stage: never silently ignored by classify.
    for e in ordered:
        if e.stage not in STAGES:
            return result("unknown_stage", e.stage,
                          evidence={"stage": e.stage,
                                    "at": e.ts.isoformat()})

    # Schema: a claim/heartbeat/done missing fields does not extend lease.
    for e in ordered:
        missing = validate_event(e)
        if missing and e.stage in ("claim", "heartbeat", "done"):
            return result("missing_lifecycle_fields", e.stage,
                          evidence={"stage": e.stage, "missing": missing,
                                    "at": e.ts.isoformat()})

    # Empty heartbeat: progress fingerprint unchanged between heartbeats.
    beats = by_stage.get("heartbeat", [])
    for prev, cur in zip(beats, beats[1:]):
        if prev.fields.get("progress") == cur.fields.get("progress"):
            return result("empty_heartbeat", "heartbeat",
                          evidence={"at": cur.ts.isoformat()})

    # Late trace: watchdog saw an event long after it happened.
    for e in ordered:
        if e.ingested_at is not None:
            lag = (_parse(e.ingested_at) - e.ts).total_seconds()
            if lag > TRACE_LATE_S:
                return result("late_trace", e.stage, lag - TRACE_LATE_S,
                              TRACE_LATE_S,
                              {"stage": e.stage, "lag_seconds": lag})

    terminal = [e for s in TERMINAL for e in by_stage.get(s, [])]
    if terminal:
        return result("completed", terminal[-1].stage)

    # Run ended (end event) without DONE/BLOCKED/HANDOFF -> incident.
    if by_stage.get("end"):
        end = by_stage["end"][-1]
        return result("ended_without_terminal", "end",
                      (now - end.ts).total_seconds(), HEARTBEAT_DEADLINE_S,
                      {"end_reason": end.fields.get("end_reason"),
                       "ended_at": end.ts.isoformat()})

    assign = by_stage.get("assign", [None])[0]
    if assign is None:
        # No assign segment: the trace is incomplete, never blind
        # working/none. An old claim without assign is still a stall
        # risk, so escalate by the age of the last progress point.
        progress = [e for s in ("claim", "heartbeat", "checkpoint",
                                "tool_block") for e in by_stage.get(s, [])]
        last = max(progress, key=lambda e: e.ts) if progress else ordered[-1]
        age = (now - last.ts).total_seconds()
        return result("incomplete_trace", "assign",
                      age - HEARTBEAT_DEADLINE_S, HEARTBEAT_DEADLINE_S,
                      {"missing": "assign",
                       "last_progress_stage": last.stage,
                       "last_progress_at": last.ts.isoformat()})

    started = by_stage.get("run_start") or by_stage.get("claim")
    if not started:
        overdue = (now - assign.ts).total_seconds() - ACK_DEADLINE_S
        if overdue > 0:
            # Signal sent but no run = ping/signal did not wake the worker;
            # no signal at all = wake path never fired.
            name = "ping_no_wake" if by_stage.get("signal") else "no_wake"
            return result(name, "assign->run_start", overdue,
                          ACK_DEADLINE_S,
                          {"assigned_at": assign.ts.isoformat(),
                           "signal": bool(by_stage.get("signal")),
                           "hook_poll": bool(by_stage.get("hook_poll"))})
        return result("working", "assign")

    if status_updated_at is not None:
        stale = (now - _parse(status_updated_at)).total_seconds()
        if stale > STATUS_STALE_S:
            return result("status_stale", "status", stale - STATUS_STALE_S,
                          STATUS_STALE_S,
                          {"status_updated_at":
                           _parse(status_updated_at).isoformat()})

    # Stalled after claim: no progress (heartbeat/checkpoint/tool_block)
    # within the heartbeat deadline of the last progress point.
    progress = [e for s in ("claim", "heartbeat", "checkpoint",
                            "tool_block") for e in by_stage.get(s, [])]
    last = max(progress, key=lambda e: e.ts) if progress else started[-1]
    overdue = (now - last.ts).total_seconds() - HEARTBEAT_DEADLINE_S
    if overdue > 0:
        return result("stalled_after_claim", f"{last.stage}->progress",
                      overdue, HEARTBEAT_DEADLINE_S,
                      {"last_progress_stage": last.stage,
                       "last_progress_at": last.ts.isoformat()})
    return result("working", last.stage)


def incident_for(classification, event_id=""):
    """Incident record for a non-healthy classification, else None."""
    if classification["classification"] in ("working", "completed"):
        return None
    return {
        "kind": "lifecycle_incident",
        "event_id": event_id,
        "classification": classification["classification"],
        "faulty_segment": classification["segment"],
        "overdue_seconds": classification["overdue_seconds"],
        "watchdog_action": classification["action"],
        "evidence": classification["evidence"],
        "latencies": classification["latencies"],
        "advisory": True,  # until QA PASS + merge + sync, not "fixed"
    }
