#!/usr/bin/env python3
"""Lead-local assignment watchdog.

The 60-second Lead hook calls this module after observing the agent-status and
agent-events Atom feeds.  Expectations are explicit machine state written by
Lead when an assignment/decision is issued.  A worker bell change is a trace;
GitHub STATUS/Issue/PR remains the source of truth and the woken Lead verifies
there before acting.

Alert rule: an expectation is overdue when now > last_trace_epoch +
threshold_s.  The first overdue poll only records a candidate; the next
consecutive overdue poll emits one alert for that exact deadline.  This gives
1-2 minute detection for ACK/heartbeat expectations without waking on a single
possibly stale observation.  Alerts are deduplicated by
event_id+kind+deadline, not forever by event_id.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
EXPECTATIONS = BASE / "expectations.json"
STATE = BASE / "state.json"
TZ = dt.timezone(dt.timedelta(hours=7))
ACTIVE_STATES = {"assigned", "claimed", "working", "blocked", "needs-help"}


def now_epoch() -> int:
    return int(dt.datetime.now(TZ).timestamp())


def iso(epoch: int) -> str:
    return dt.datetime.fromtimestamp(epoch, TZ).isoformat(timespec="seconds")


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def parse_bells(raw: str) -> dict[str, str]:
    bells = {}
    for part in (raw or "").split(";"):
        if ":" in part:
            role, bell_id = part.split(":", 1)
            if role and bell_id:
                bells[role] = bell_id
    return bells


def evaluate(expectations, state, bells, now, dry_run=False):
    """Return (alerts, observations, new_state). Pure except caller persists."""
    state = json.loads(json.dumps(state or {}))
    candidates = state.setdefault("candidates", {})
    alerted = set(state.setdefault("alerted", []))
    traces = state.setdefault("traces", {})
    alerts = []
    observations = []

    for exp in expectations:
        if exp.get("state", "working") not in ACTIVE_STATES:
            continue
        event_id = str(exp["event_id"])
        role = str(exp["role"])
        kind = str(exp.get("kind", "heartbeat"))
        threshold = int(exp.get("threshold_s", 120))
        last_trace = int(exp.get("last_trace_epoch", exp.get("assigned_at_epoch", now)))
        baseline_bell = str(exp.get("baseline_bell_id", ""))
        observed_bell = bells.get(role, "")

        # A new bell for the role after the expectation baseline is a trace.
        # The hook's normal worker_event_changed path wakes Lead for it; here
        # it only resets silence so watchdog does not also wake.
        trace_key = f"{event_id}:{kind}"
        if observed_bell and baseline_bell and observed_bell != baseline_bell:
            if traces.get(trace_key) != observed_bell:
                traces[trace_key] = observed_bell
                last_trace = max(last_trace, now)
                candidates.pop(trace_key, None)
                observations.append({
                    "event_id": event_id, "role": role, "kind": kind,
                    "result": "trace_bell_changed", "bell_id": observed_bell,
                })
                continue

        deadline = last_trace + threshold
        lease_until = int(exp.get("lease_until_epoch", deadline))
        grace_s = int(exp.get("grace_s", 60))
        fence = int(exp.get("fence", 1))
        age = now - last_trace
        obs = {
            "event_id": event_id, "role": role, "issue": exp.get("issue"),
            "kind": kind, "state": exp.get("state", "working"),
            "last_trace_at": iso(last_trace), "deadline_at": iso(deadline),
            "age_s": age, "threshold_s": threshold,
            "lease_until_at": iso(lease_until), "grace_s": grace_s,
            "fence": fence,
            "lease_expired": now > lease_until + grace_s,
            "takeover_eligible": now > lease_until + grace_s,
            "recommended_action": (
                "lead_verify_github_then_issue_new_fence_token_for_fallback_takeover"
                if now > lease_until + grace_s else "lead_verify_github_then_ping_or_wait"
            ),
        }
        if now <= deadline:
            candidates.pop(trace_key, None)
            obs["result"] = "within_threshold"
            observations.append(obs)
            continue

        alert_key = f"{event_id}:{kind}:{deadline}"
        if alert_key in alerted:
            obs["result"] = "already_alerted"
            observations.append(obs)
            continue

        first_seen = candidates.get(trace_key)
        if first_seen is None or int(first_seen.get("deadline", 0)) != deadline:
            candidates[trace_key] = {"deadline": deadline, "first_seen_epoch": now}
            obs["result"] = "candidate_first_confirmation"
            observations.append(obs)
            continue

        # Second consecutive overdue observation: alert once for deadline.
        alerted.add(alert_key)
        candidates.pop(trace_key, None)
        obs["result"] = "alert_second_confirmation"
        obs["alert_key"] = alert_key
        obs["first_seen_at"] = iso(int(first_seen["first_seen_epoch"]))
        observations.append(obs)
        alerts.append(obs)

    state["alerted"] = sorted(alerted)[-500:]
    state["updated_at"] = iso(now)
    return alerts, observations, state


def cmd_check(args) -> int:
    lock_path = BASE / "watchdog.lock"
    BASE.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = load_json(Path(args.expectations), {"expectations": []})
        expectations = data.get("expectations", []) if isinstance(data, dict) else data
        state = load_json(Path(args.state), {})
        now = int(args.now_epoch or now_epoch())
        alerts, observations, new_state = evaluate(
            expectations, state, parse_bells(args.bells), now, dry_run=args.dry_run
        )
        if not args.dry_run:
            save_json(Path(args.state), new_state)
        print(json.dumps({
            "source": "lead_watchdog_v2",
            "checked_at": iso(now),
            "dry_run": bool(args.dry_run),
            "alerts": alerts,
            "observations": observations,
        }, ensure_ascii=False, separators=(",", ":")))
        return 10 if alerts else 0


def cmd_set(args) -> int:
    data = load_json(EXPECTATIONS, {"version": 1, "expectations": []})
    exps = [e for e in data.get("expectations", []) if e.get("event_id") != args.event_id]
    last_trace = int(args.last_trace_epoch or now_epoch())
    exps.append({
        "event_id": args.event_id,
        "role": args.role,
        "issue": args.issue,
        "kind": args.kind,
        "state": args.state,
        "assigned_at_epoch": int(args.assigned_at_epoch or last_trace),
        "last_trace_epoch": last_trace,
        "last_trace_at": iso(last_trace),
        "threshold_s": int(args.threshold_s),
        "lease_until_epoch": int(args.lease_until_epoch or (last_trace + int(args.threshold_s))),
        "grace_s": int(args.grace_s),
        "fence": int(args.fence),
        "baseline_bell_id": args.baseline_bell_id or "",
        "next": args.next or "",
        "updated_at": iso(now_epoch()),
    })
    data["expectations"] = exps
    save_json(EXPECTATIONS, data)
    print(json.dumps(exps[-1], ensure_ascii=False))
    return 0


def cmd_clear(args) -> int:
    data = load_json(EXPECTATIONS, {"version": 1, "expectations": []})
    before = len(data.get("expectations", []))
    data["expectations"] = [
        e for e in data.get("expectations", []) if e.get("event_id") != args.event_id
    ]
    save_json(EXPECTATIONS, data)
    print(json.dumps({"cleared": before - len(data["expectations"]), "event_id": args.event_id}))
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--bells", default="")
    c.add_argument("--now-epoch", type=int)
    c.add_argument("--expectations", default=str(EXPECTATIONS))
    c.add_argument("--state", default=str(STATE))
    c.add_argument("--dry-run", action="store_true")
    c.set_defaults(fn=cmd_check)
    s = sub.add_parser("set")
    s.add_argument("--event-id", required=True)
    s.add_argument("--role", required=True)
    s.add_argument("--issue", type=int, required=True)
    s.add_argument("--kind", default="heartbeat")
    s.add_argument("--state", default="working")
    s.add_argument("--threshold-s", type=int, default=120)
    s.add_argument("--lease-until-epoch", type=int)
    s.add_argument("--grace-s", type=int, default=60)
    s.add_argument("--fence", type=int, default=1)
    s.add_argument("--assigned-at-epoch", type=int)
    s.add_argument("--last-trace-epoch", type=int)
    s.add_argument("--baseline-bell-id", default="")
    s.add_argument("--next", default="")
    s.set_defaults(fn=cmd_set)
    d = sub.add_parser("clear")
    d.add_argument("--event-id", required=True)
    d.set_defaults(fn=cmd_clear)
    args = p.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
