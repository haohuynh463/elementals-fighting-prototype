"""Stale-CLAIM / end-of-run gate state machine (Issue #141).

Lead ASSIGN 8078987362 (event
``platform-continuation-endofrun-gate-20261226-0626``) + QA acceptance
matrix SG-1..SG-13 (DONE 8079282446).  This is the deterministic,
pure core the watchdog/coordinator/fallback-dedupe callers run on
every poll; it performs no network I/O and holds no secrets.

Problem it closes: a worker CLAIMs (or heartbeats) and then the run
stops without PR/DONE/BLOCKED (verified: Dev-Platform heartbeat
02:00:41+07 then silence until cron rescue 02:27; QA CLAIM 02:57:52
then silence past the 03:30 checkpoint; Dev-Platform one-line
ACK+CLAIM 8078995142 06:26:13+07 then no trace for >900s).  The old
fallback dedupe saw "CLAIM exists" and exited silently until the long
DONE deadline, so nobody pinged, escalated or took over.

State machine (per fence/epoch, SG-1..SG-3, SG-7)::

    healthy_working
      |  no accepted progress for > STALE_AFTER_S (300s)
      |  or checkpoint missed
      v
    stale_suspect  --ping1 due within PING_DUE_WINDOW_S (60s)-->
    ping1_sent
      |  still no accepted progress PING_INTERVAL_S (300s) later
      v
    ping2_sent            (MAX_PINGS = 2 per fence, never infinite)
      |  still no accepted progress PING_INTERVAL_S later,
      |  or checkpoint missed after ping2
      v
    escalate_lead + takeover_eligible (new fence/epoch, exactly one)

Rules enforced here, fail-closed:

- SG-4/SG-5: a heartbeat with empty/whitespace progress, an unchanged
  progress fingerprint, or no evidence/next_step is *not* progress and
  never renews the lease or the ping budget.
- SG-6: fallback dedupe must check last-progress age; a CLAIM older
  than STALE_AFTER_S triggers the ping/escalate path instead of a
  silent exit, and never waits for the DONE deadline.
- SG-7: at most MAX_PINGS pings per fence; a waiting-renew with the
  same fingerprint resets neither the ping budget nor any deadline.
- SG-8: takeover is exactly-one per fence and requires the new
  fence + work_key (+ head when the expectation carries one); writes
  from an old fence/epoch (incl. duplicate DONE) are rejected.
- SG-9: an accepted PR/DONE/BLOCKED (or accepted progress heartbeat)
  closes/resets the stale timer.
- SG-10: future, naive (no offset) or mixed-offset timestamps are
  ``invalid_trace``; the gate never reports healthy on bad time.
- SG-11: the run-lifecycle trace (final step + timestamp + declared
  next_step) is attached to every alert; a missing trace is
  ``unknown``, never healthy.
- SG-12/SG-13: ``replay`` re-runs the two verified incidents and the
  gate must catch both inside the QA windows (see tests).

Advisory until QA PASS exact-head + Lead merge + deployed sync
(checksum/dry-run) + real-path evidence; this module alone does not
claim the process/pilot gate is fixed.
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timedelta, timezone

STALE_AFTER_S = 300        # SG-1: CLAIM/last progress -> stale_suspect
PING_INTERVAL_S = 300      # SG-2/SG-3: ping1 -> ping2 -> escalate
PING_DUE_WINDOW_S = 60     # SG-1: ping1 at threshold + <=60s
MAX_PINGS = 2              # SG-7: per fence, never infinite
CLOCK_SKEW_S = 30          # tolerated future skew before invalid_trace

TERMINAL_KINDS = ("done", "blocked", "pr")
PROGRESS_KINDS = ("heartbeat", "checkpoint", "pr", "done", "blocked")


def _parse_ts(value):
    """Strict ISO-8601 parse. Returns (datetime, offset) or (None, why).

    Naive timestamps (no offset) are rejected (SG-10); bools/ints are
    not timestamps.
    """
    if isinstance(value, bool) or value is None:
        return None, "invalid_trace:missing_timestamp"
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None, "invalid_trace:unparseable_timestamp"
    else:
        return None, "invalid_trace:unparseable_timestamp"
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None, "invalid_trace:naive_timestamp"
    return dt, dt.utcoffset()


def _iso(dt):
    return dt.isoformat() if isinstance(dt, datetime) else None


def fingerprint(progress):
    return hashlib.sha256(str(progress).strip().encode()).hexdigest()


def new_expectation(*, event_id, work_key, role, claim_comment_id,
                    claim_at, checkpoint_at=None, deadline_at=None,
                    fence=1, head=None, next_step=None):
    """Create the gate expectation for one CLAIM (one fence/epoch)."""
    claim_dt, err = _parse_ts(claim_at)
    if claim_dt is None:
        raise ValueError(err)
    for label, value in (("checkpoint_at", checkpoint_at),
                         ("deadline_at", deadline_at)):
        if value is not None:
            dt, err = _parse_ts(value)
            if dt is None:
                raise ValueError(f"{label}:{err}")
            if dt.utcoffset() != claim_dt.utcoffset():
                raise ValueError(f"{label}:invalid_trace:mixed_offset")
    if not event_id or not work_key or not role:
        raise ValueError("event_id/work_key/role are mandatory (SG-8)")
    if isinstance(fence, bool) or int(fence) < 1:
        raise ValueError("fence must be a positive int (SG-8)")
    return {
        "event_id": event_id, "work_key": work_key, "role": role,
        "claim_comment_id": claim_comment_id,
        "claim_at": _iso(claim_dt), "last_progress_at": _iso(claim_dt),
        "last_progress_kind": "claim",
        "progress_fingerprint": None,
        "checkpoint_at": checkpoint_at, "deadline_at": deadline_at,
        "fence": int(fence), "head": head,
        "pings_sent": 0, "last_ping_at": None, "ping_fence": int(fence),
        "state": "healthy_working", "closed": False, "closed_kind": None,
        "takeover_fence": None,
        "trace": {"final_step": "claim", "at": _iso(claim_dt),
                  "next_step": next_step},
        "offset_s": claim_dt.utcoffset().total_seconds(),
    }


def _check_time(exp, value, now_dt):
    """Validate one trace timestamp against the expectation (SG-10)."""
    dt, err = _parse_ts(value)
    if dt is None:
        return None, err
    if dt.utcoffset().total_seconds() != exp["offset_s"]:
        return None, "invalid_trace:mixed_offset"
    if now_dt is not None and dt > now_dt + timedelta(seconds=CLOCK_SKEW_S):
        return None, "invalid_trace:future_timestamp"
    return dt, None


def ingest_progress(exp, trace, now=None):
    """Ingest one worker trace. Returns (expectation, result).

    Only accepted progress renews the lease (SG-4/SG-5/SG-9); every
    rejection leaves the expectation byte-identical in its deadlines
    and ping budget.
    """
    exp = dict(exp)
    exp["trace"] = dict(exp.get("trace") or {})
    now_dt, _ = _parse_ts(now) if now is not None else (None, None)
    kind = trace.get("kind")
    if exp.get("closed"):
        return exp, {"accepted": False, "reason": "already_closed"}
    if trace.get("event_id") not in (None, exp["event_id"]):
        return exp, {"accepted": False, "reason": "stale_event"}
    if trace.get("work_key") not in (None, exp["work_key"]):
        return exp, {"accepted": False, "reason": "work_key_mismatch"}
    fence = trace.get("fence", exp["fence"])
    if isinstance(fence, bool) or int(fence) != exp["fence"]:
        # SG-8: old-epoch (or ahead) writes, incl. duplicate DONE.
        return exp, {"accepted": False, "reason": "stale_fence",
                     "action": "reject_write_exit_silent"}
    if kind not in PROGRESS_KINDS:
        return exp, {"accepted": False, "reason": "unknown_kind"}
    at_dt, err = _check_time(exp, trace.get("at"), now_dt)
    if err:
        return exp, {"accepted": False, "reason": err,
                     "state": "invalid_trace"}
    if kind == "heartbeat":
        progress = trace.get("progress")
        if not isinstance(progress, str) or not progress.strip():
            return exp, {"accepted": False, "reason": "empty_heartbeat"}
        fp = trace.get("progress_fingerprint") or fingerprint(progress)
        if fp == exp.get("progress_fingerprint"):
            return exp, {"accepted": False,
                         "reason": "unchanged_fingerprint"}
        for field in ("evidence", "next_step"):
            value = trace.get(field)
            if not isinstance(value, str) or not value.strip():
                return exp, {"accepted": False,
                             "reason": f"heartbeat_missing_{field}"}
        exp["progress_fingerprint"] = fp
    # Accepted progress: renew lease, reset ping budget for this fence
    # only because real progress happened (SG-7 waiting-renew cannot).
    exp["last_progress_at"] = _iso(at_dt)
    exp["last_progress_kind"] = kind
    exp["pings_sent"] = 0
    exp["last_ping_at"] = None
    exp["state"] = "healthy_working"
    exp["trace"] = {"final_step": kind, "at": _iso(at_dt),
                    "next_step": trace.get("next_step")}
    if kind in TERMINAL_KINDS:
        exp["closed"] = True
        exp["closed_kind"] = kind
        exp["state"] = "closed"
    return exp, {"accepted": True, "reason": "ok", "kind": kind,
                 "closed": exp["closed"]}


def _alert(exp, state, action, now_dt, age_s, extra=None):
    trace = exp.get("trace") or {}
    out = {
        "event_id": exp["event_id"], "work_key": exp["work_key"],
        "role": exp["role"], "state": state, "action": action,
        "fence": exp["fence"], "pings_sent": exp["pings_sent"],
        "claim_comment_id": exp.get("claim_comment_id"),
        "last_trace_at": exp.get("last_progress_at"),
        "last_trace_kind": exp.get("last_progress_kind"),
        "age_s": round(age_s, 1) if age_s is not None else None,
        "checkpoint_at": exp.get("checkpoint_at"),
        "deadline_at": exp.get("deadline_at"),
        "evaluated_at": _iso(now_dt),
        # SG-11: final step + timestamp + declared next_step, loaded
        # before the alert; missing trace is unknown, never healthy.
        "run_lifecycle_trace": trace if trace.get("final_step") else None,
        "trace_state": "present" if trace.get("final_step") else "unknown",
    }
    if extra:
        out.update(extra)
    return out


def evaluate(exp, now):
    """One watchdog poll. Pure decision; caller sends/records pings
    via :func:`record_ping`. Returns the alert/decision dict."""
    now_dt, err = _parse_ts(now)
    if now_dt is None:
        return {"state": "invalid_trace", "action": "fail_closed",
                "reason": err, "event_id": exp.get("event_id")}
    if now_dt.utcoffset().total_seconds() != exp["offset_s"]:
        return _alert(exp, "invalid_trace", "fail_closed", now_dt, None,
                      {"reason": "invalid_trace:mixed_offset"})
    if exp.get("closed"):
        return _alert(exp, "closed", "none", now_dt, 0.0)
    last_dt, err = _check_time(exp, exp.get("last_progress_at"), now_dt)
    if err:
        return _alert(exp, "invalid_trace", "fail_closed", now_dt, None,
                      {"reason": err})
    if not (exp.get("trace") or {}).get("final_step"):
        return _alert(exp, "unknown_missing_trace", "ping", now_dt,
                      (now_dt - last_dt).total_seconds(),
                      {"reason": "missing_run_lifecycle_trace"})
    age_s = (now_dt - last_dt).total_seconds()
    checkpoint_dt = None
    if exp.get("checkpoint_at"):
        checkpoint_dt, _ = _parse_ts(exp["checkpoint_at"])
    checkpoint_missed = bool(checkpoint_dt and now_dt > checkpoint_dt)
    stale = age_s > STALE_AFTER_S or checkpoint_missed
    if not stale:
        return _alert(exp, "healthy_working", "none", now_dt, age_s,
                      {"next_deadline_s": STALE_AFTER_S - age_s})
    # Stale: walk ping1 -> ping2 -> escalate on the ping clock. The
    # first stale poll is ping1-due (SG-1: within PING_DUE_WINDOW_S of
    # the threshold when the caller polls at least that often).
    pings = int(exp.get("pings_sent") or 0)
    if pings == 0:
        return _alert(exp, "stale_suspect", "ping1", now_dt, age_s,
                      {"ping_number": 1,
                       "checkpoint_missed": checkpoint_missed,
                       "ping_due_by_s": PING_DUE_WINDOW_S})
    last_ping_dt, _ = _parse_ts(exp.get("last_ping_at"))
    since_ping = (now_dt - last_ping_dt).total_seconds() \
        if last_ping_dt else float("inf")
    if pings < MAX_PINGS:
        if since_ping >= PING_INTERVAL_S:
            return _alert(exp, f"ping{pings}_sent", f"ping{pings + 1}",
                          now_dt, age_s, {"ping_number": pings + 1,
                                          "checkpoint_missed":
                                          checkpoint_missed})
        return _alert(exp, f"ping{pings}_sent", "wait", now_dt, age_s,
                      {"next_ping_in_s": PING_INTERVAL_S - since_ping})
    if since_ping >= PING_INTERVAL_S or checkpoint_missed:
        return _alert(exp, "escalate_lead", "escalate_and_takeover",
                      now_dt, age_s,
                      {"takeover_eligible": True,
                       "checkpoint_missed": checkpoint_missed,
                       "new_fence": exp["fence"] + 1})
    return _alert(exp, "ping2_sent", "wait", now_dt, age_s,
                  {"next_action_in_s": PING_INTERVAL_S - since_ping})


def record_ping(exp, ping_number, at):
    """Persist a sent ping. Max MAX_PINGS per fence (SG-7); recording
    the same ping twice is idempotent, a third is refused."""
    exp = dict(exp)
    if isinstance(ping_number, bool) or int(ping_number) < 1:
        return exp, {"accepted": False, "reason": "invalid_ping_number"}
    ping_number = int(ping_number)
    if ping_number > MAX_PINGS:
        return exp, {"accepted": False, "reason": "ping_budget_exhausted",
                     "action": "escalate_lead"}
    if ping_number <= int(exp.get("pings_sent") or 0):
        return exp, {"accepted": False, "reason": "duplicate_ping"}
    at_dt, err = _check_time(exp, at, None)
    if err:
        return exp, {"accepted": False, "reason": err}
    exp["pings_sent"] = ping_number
    exp["last_ping_at"] = _iso(at_dt)
    exp["ping_fence"] = exp["fence"]
    exp["state"] = f"ping{ping_number}_sent"
    return exp, {"accepted": True, "reason": "ok",
                 "pings_sent": ping_number}


def fallback_dedupe_decision(exp, now):
    """SG-6: what a fallback (cron/hook) dedupe run must do when it
    finds an existing CLAIM. Fresh claim -> exit silent (duplicate);
    stale claim -> ping/escalate path, never silent, never wait for
    the DONE deadline."""
    decision = evaluate(exp, now)
    if decision["state"] in ("healthy_working", "closed"):
        return {"action": "exit_silent_duplicate", "decision": decision}
    if decision["action"] == "wait":
        return {"action": "wait_for_ping_window", "decision": decision}
    return {"action": "trigger_ping_or_escalate", "decision": decision}


def takeover(exp, now, *, work_key, head=None):
    """SG-3/SG-8: exactly-one takeover with a new fence/epoch, only
    from the escalate state. Returns (new_expectation, result)."""
    decision = evaluate(exp, now)
    if decision["state"] != "escalate_lead":
        return None, {"accepted": False, "reason": "not_escalated",
                      "state": decision["state"]}
    if work_key != exp["work_key"]:
        return None, {"accepted": False, "reason": "work_key_mismatch"}
    if exp.get("head") and head != exp["head"]:
        return None, {"accepted": False, "reason": "head_mismatch"}
    if exp.get("takeover_fence") is not None:
        return None, {"accepted": False, "reason": "takeover_already_done",
                      "takeover_fence": exp["takeover_fence"]}
    now_dt, _ = _parse_ts(now)
    new = new_expectation(
        event_id=exp["event_id"], work_key=exp["work_key"],
        role=exp["role"], claim_comment_id=exp.get("claim_comment_id"),
        claim_at=_iso(now_dt), checkpoint_at=exp.get("checkpoint_at"),
        deadline_at=exp.get("deadline_at"), fence=exp["fence"] + 1,
        head=head if head is not None else exp.get("head"),
        next_step="takeover: continue original assignment")
    new["takeover_of_fence"] = exp["fence"]
    old = dict(exp)
    old["takeover_fence"] = new["fence"]
    old["state"] = "superseded_by_takeover"
    return new, {"accepted": True, "reason": "ok", "old": old,
                 "new_fence": new["fence"],
                 "previous_claim": exp.get("claim_comment_id")}


def validate_write(exp, write):
    """SG-8: a write (DONE/verdict/PR) is accepted only from the
    current fence + work_key (+ head when pinned)."""
    if not write or isinstance(write.get("fence"), bool) \
            or write.get("fence") is None:
        return {"accepted": False, "reason": "missing_fence"}
    if write.get("work_key") != exp["work_key"]:
        return {"accepted": False, "reason": "work_key_mismatch"}
    if int(write["fence"]) != exp["fence"]:
        return {"accepted": False, "reason": "stale_fence_zombie_write",
                "action": "reject_write_exit_silent"}
    if exp.get("head") and write.get("head") != exp["head"]:
        return {"accepted": False, "reason": "head_mismatch"}
    return {"accepted": True, "reason": "fence_current"}


def replay(case):
    """SG-12/SG-13 fault-injection replay of a verified incident.

    case: {claim_at, last_progress_at, checkpoint_at, polls:[iso...]}
    Polls the gate, recording pings as they come due, and returns the
    timeline of actions with the first stale/escalate instants.
    """
    exp = new_expectation(
        event_id=case.get("event_id", "replay"), work_key="replay:v1",
        role=case.get("role", "Dev-Platform"),
        claim_comment_id=case.get("claim_comment_id"),
        claim_at=case["claim_at"],
        checkpoint_at=case.get("checkpoint_at"),
        deadline_at=case.get("deadline_at"),
        next_step=case.get("next_step", "declared next step"))
    if case.get("last_progress_at") and \
            case["last_progress_at"] != case["claim_at"]:
        exp, res = ingest_progress(exp, {
            "kind": "heartbeat", "at": case["last_progress_at"],
            "progress": "last verified progress before silence",
            "evidence": "incident supplement", "next_step": "continue"},
            now=case["last_progress_at"])
        assert res["accepted"], res
    timeline = []
    for poll in case["polls"]:
        decision = evaluate(exp, poll)
        timeline.append({"at": poll, "state": decision["state"],
                         "action": decision["action"]})
        if decision["action"] in ("ping1", "ping2"):
            exp, res = record_ping(exp, decision["ping_number"], poll)
            assert res["accepted"], res
    return {"timeline": timeline, "expectation": exp}


def overhead_report(samples=200):
    """A4: measured overhead of one gate poll (pure, no requests)."""
    exp = new_expectation(
        event_id="overhead", work_key="overhead:v1", role="Dev-Platform",
        claim_comment_id=1, claim_at="2026-12-26T06:26:13+07:00",
        next_step="measure")
    start = time.perf_counter()
    for _ in range(samples):
        evaluate(exp, "2026-12-26T06:40:00+07:00")
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    return {"samples": samples, "requests": 0,
            "latency_ms_per_poll": round(elapsed_ms / samples, 4),
            "token_proxy": 0}


if __name__ == "__main__":
    import sys
    if "--dry-run" in sys.argv:
        out = {
            "platform_0200": replay({
                "event_id": "platform-helper-v144-deployed-sync-20261226-0057",
                "claim_at": "2026-12-26T01:56:00+07:00",
                "last_progress_at": "2026-12-26T02:00:41+07:00",
                "polls": ["2026-12-26T02:05:41+07:00",
                          "2026-12-26T02:06:41+07:00",
                          "2026-12-26T02:11:41+07:00",
                          "2026-12-26T02:16:41+07:00"]})["timeline"],
            "qa_0257": replay({
                "event_id": "qa-helper-v144-deployed-sync-20261226-0255",
                "role": "QA", "claim_at": "2026-12-26T02:57:52+07:00",
                "checkpoint_at": "2026-12-26T03:30:00+07:00",
                "polls": ["2026-12-26T02:58:00+07:00",
                          "2026-12-26T03:03:00+07:00",
                          "2026-12-26T03:08:00+07:00",
                          "2026-12-26T03:13:00+07:00"]})["timeline"],
            "overhead": overhead_report(),
        }
        print(json.dumps(out, ensure_ascii=False, indent=1))
