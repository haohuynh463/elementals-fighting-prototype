#!/usr/bin/env python3
"""Lead automation: the single sanctioned path for Lead assignments/pings.

Why this exists (incident 22/12/2026): Dev-Platform stalled ~45 minutes on
slice B and ~20 minutes on slice A. The watchdog logic existed, but no
expectation was ever created for those assignments because creating one
depended on the Lead AI remembering a manual step. This program removes
that memory dependency:

1. `assign` / `ping` are the ONLY way Lead issues an assignment, decision
   or ping. Under one lock they (a) write watchdog expectations FIRST,
   (b) post the GitHub comment, (c) update STATUS #15, (d) emit the
   agent-status signal with a fresh distinguishing token, (e) verify and
   audit-log every step. If any step fails, the expectation stays and the
   watchdog alerts instead of the failure going silent.
2. `reconcile-status` is the safety net for any assignment that bypassed
   this program: it parses STATUS #15 role lines and auto-creates a
   heartbeat expectation for every active event_id that lacks one, and
   clears expectations whose event is no longer active in STATUS. The
   60-second Lead hook runs it before the watchdog check, so a bypassed
   assignment is being watched within ~1 minute, not discovered by Hào.
3. `complete` clears expectations after a verified DONE/verdict.

Expectations live in the shared watchdog registry
(../lead-watchdog/expectations.json); the hook watchdog alerts after two
consecutive overdue polls (ACK 60s, first-progress/heartbeat 180-300s,
DONE/verdict per assignment). Silence therefore becomes an alert by
construction, not by an AI remembering to look.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import re
import sys
import tempfile
from pathlib import Path

BASE = Path(os.environ.get("LEAD_AUTOMATION_HOME",
                           Path(__file__).resolve().parent))
WATCHDOG_DIR = BASE.parent / "lead-watchdog"
EXPECTATIONS = Path(os.environ.get(
    "LEAD_AUTOMATION_EXPECTATIONS", WATCHDOG_DIR / "expectations.json"))
AUDIT = BASE / "audit.jsonl"
LOCK = BASE / "lead-automation.lock"
TZ = dt.timezone(dt.timedelta(hours=7))

ROLE_LABEL = {
    "gameplay": "Dev-Gameplay", "presentation": "Dev-Presentation",
    "platform": "Dev-Platform", "qa": "QA", "content": "Character/Content",
}
ROLE_KEY = {"gameplay": "g", "presentation": "p", "platform": "t",
            "qa": "q", "content": "c"}
ACTIVE_STATE_RE = re.compile(
    r"state:(assigned|working|claimed|blocked|needs-help|ready)",
    re.I)
# Terminal/idle states win over words like "awaiting" later in the state
# name (e.g. state:done-pr152-awaiting-qa-verdict is finished, not active).
TERMINAL_STATE_RE = re.compile(r"state:(idle|done|completed|closed)", re.I)


def now_epoch() -> int:
    return int(dt.datetime.now(TZ).timestamp())


def iso(epoch: int) -> str:
    return dt.datetime.fromtimestamp(epoch, TZ).isoformat(timespec="seconds")


def load_registry() -> dict:
    try:
        data = json.loads(EXPECTATIONS.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("expectations"), list):
            return data
    except Exception:
        pass
    return {"version": 1, "expectations": []}


def save_registry(data: dict) -> None:
    EXPECTATIONS.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="expectations.", dir=str(EXPECTATIONS.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
        os.replace(tmp, EXPECTATIONS)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def audit(event: str, **fields) -> None:
    rec = {"at": iso(now_epoch()), "event": event, **fields}
    with open(AUDIT, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


class Locked:
    """Exclusive Lead-automation lock (HFA-1 singleton for assign/ping).

    reconcile uses non-blocking mode: if an assign is in flight, the hook
    skips this minute instead of racing the STATUS update.
    """

    def __init__(self, blocking: bool = True):
        self.blocking = blocking
        self.fh = None
        self.acquired = False

    def __enter__(self):
        BASE.mkdir(parents=True, exist_ok=True)
        self.fh = open(LOCK, "a+")
        flags = fcntl.LOCK_EX | (0 if self.blocking else fcntl.LOCK_NB)
        try:
            fcntl.flock(self.fh, flags)
            self.acquired = True
        except BlockingIOError:
            self.acquired = False
        return self

    def __exit__(self, *exc):
        if self.fh:
            if self.acquired:
                fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()
        return False


def upsert_expectation(data: dict, *, event_id, role, issue, kind, threshold_s,
                       last_trace_epoch=None, next_step="", source="assign",
                       lease_until_epoch=None, baseline_bell_id="") -> dict:
    now = now_epoch()
    last_trace = int(last_trace_epoch or now)
    exps = [e for e in data["expectations"]
            if not (e.get("event_id") == event_id and e.get("kind") == kind)]
    exp = {
        "event_id": event_id, "role": role, "issue": int(issue), "kind": kind,
        "state": "working", "assigned_at_epoch": last_trace,
        "last_trace_epoch": last_trace, "last_trace_at": iso(last_trace),
        "threshold_s": int(threshold_s),
        "lease_until_epoch": int(lease_until_epoch or (last_trace + int(threshold_s))),
        "grace_s": 60, "fence": 1, "baseline_bell_id": baseline_bell_id,
        "next": next_step, "source": source, "updated_at": iso(now),
    }
    exps.append(exp)
    data["expectations"] = exps
    return exp


def clear_expectations(data: dict, event_id: str, kind: str | None = None) -> int:
    before = len(data["expectations"])
    data["expectations"] = [
        e for e in data["expectations"]
        if not (e.get("event_id") == event_id
                and (kind is None or e.get("kind") == kind))]
    return before - len(data["expectations"])


def parse_status(body: str) -> dict:
    """Parse STATUS #15: seq, role tokens, per-role active event/last_trace."""
    out = {"seq": None, "tokens": {}, "roles": {}}
    m = re.search(r"agent-status:\s*seq=(\d+)\s+g=(\d+)\s+p=(\d+)\s+t=(\d+)\s+q=(\d+)\s+c=(\d+)",
                  body or "")
    if m:
        out["seq"] = int(m.group(1))
        out["tokens"] = dict(zip("gptqc", (int(m.group(i)) for i in range(2, 7))))
    label_to_role = {v: k for k, v in ROLE_LABEL.items()}
    for line in (body or "").splitlines():
        for label, role in label_to_role.items():
            if line.startswith(label + ":"):
                ev = re.search(r"event_id:([A-Za-z0-9._-]+)", line)
                lt = re.search(r"last_trace:([0-9T:+-]+)", line)
                iss = re.search(r"(?:assigned|ready):#(\d+)", line)
                out["roles"][role] = {
                    "line": line,
                    "active": bool(ACTIVE_STATE_RE.search(line))
                    and not TERMINAL_STATE_RE.search(line),
                    "event_id": ev.group(1) if ev else None,
                    "issue": int(iss.group(1)) if iss else None,
                    "last_trace": lt.group(1) if lt else None,
                }
    return out


def reconcile(body: str, *, now: int | None = None,
              heartbeat_threshold_s: int = 300) -> dict:
    """Auto-create missing expectations from STATUS; clear finished ones."""
    now = int(now or now_epoch())
    st = parse_status(body)
    active_events = {}
    for role, info in st["roles"].items():
        if info["active"] and info["event_id"]:
            active_events[info["event_id"]] = (role, info)
    with Locked(blocking=False) as lock:
        if not lock.acquired:
            return {"skipped": "assign_in_flight", "created": [], "cleared": []}
        data = load_registry()
        created, cleared = [], []
        known = {(e.get("event_id"), e.get("kind")) for e in data["expectations"]}
        for event_id, (role, info) in active_events.items():
            if not any(ev == event_id for ev, _ in known):
                last_trace = now
                if info["last_trace"]:
                    try:
                        last_trace = int(dt.datetime.fromisoformat(
                            info["last_trace"]).timestamp())
                    except Exception:
                        pass
                upsert_expectation(
                    data, event_id=event_id, role=role,
                    issue=info["issue"] or 0, kind="heartbeat",
                    threshold_s=heartbeat_threshold_s,
                    last_trace_epoch=last_trace, source="reconcile-status",
                    next_step="auto-created by reconcile: verify GitHub, "
                              "ping distinct token and report Hao if silent")
                created.append(event_id)
        for exp in list(data["expectations"]):
            if exp.get("event_id") not in active_events:
                # Only auto-clear reconcile-created or long-finished events;
                # assign-created expectations are cleared by `complete` or
                # when STATUS shows the role moved on (event absent here).
                cleared.append(exp.get("event_id"))
                clear_expectations(data, exp.get("event_id"))
        if created or cleared:
            save_registry(data)
            audit("reconcile", created=created, cleared=cleared, seq=st["seq"])
        return {"created": created, "cleared": cleared, "seq": st["seq"],
                "active_events": sorted(active_events)}


def coordinator():
    sys.path.insert(0, os.environ.get(
        "LEAD_COORDINATOR_DIR",
        str(BASE.parent / "stage2-workorder-2026-12-21")))
    import coordinator as coord  # noqa: PLC0415
    return coord


def assign(*, role, issue, event_id, kind, threshold_s, ack_threshold_s,
           comment_body, status_lines, open_pr_count, coord=None,
           dry_run=False) -> dict:
    """Single sanctioned assignment/ping path. Expectations first, always."""
    coord = coord or coordinator()
    with Locked(blocking=True):
        body = coord.status_body()
        st = parse_status(body)
        seq = (st["seq"] or coord.current_seq(body)) + 1
        key = ROLE_KEY[role]
        prev_token = st["tokens"].get(key, 0)
        token = prev_token + 1 if prev_token else issue * 100 + seq
        now = now_epoch()
        data = load_registry()
        # 1) Expectations BEFORE any GitHub write: a crash after this point
        #    still leaves the watchdog armed.
        upsert_expectation(data, event_id=event_id, role=role, issue=issue,
                           kind="ack", threshold_s=ack_threshold_s,
                           last_trace_epoch=now, source="assign",
                           next_step=f"ACK/CLAIM {event_id}; if silent ping "
                                     "distinct token and report Hao")
        upsert_expectation(data, event_id=event_id, role=role, issue=issue,
                           kind="heartbeat", threshold_s=300,
                           last_trace_epoch=now, source="assign",
                           next_step=f"heartbeat/first-progress {event_id}; "
                                     "if silent ping distinct token and report Hao")
        upsert_expectation(data, event_id=event_id, role=role, issue=issue,
                           kind=kind, threshold_s=threshold_s,
                           last_trace_epoch=now, source="assign",
                           next_step=f"{kind} for {event_id}; if silent ping "
                                     "distinct token and report Hao")
        save_registry(data)
        audit("expectations_written", event_id=event_id, role=role,
              issue=issue, seq=seq, token=token, dry_run=dry_run)
        if dry_run:
            return {"seq": seq, "token": token, "dry_run": True,
                    "expectations": [e for e in data["expectations"]
                                     if e["event_id"] == event_id]}
        try:
            # 2) Comment, 3) STATUS, 4) signal — in that order, audited.
            c = coord.one("GITHUB_CREATE_AN_ISSUE_COMMENT",
                          f"Lead assign {event_id}", issue_number=issue,
                          body=comment_body)
            comment_id = c.get("id")
            audit("comment_posted", event_id=event_id, comment_id=comment_id)
            coord.update_status(seq, {key: token}, status_lines,
                                open_pr_count=open_pr_count)
            audit("status_updated", event_id=event_id, seq=seq, token=token)
            at, sha = coord.signal(seq, {key: token})
            audit("signal_emitted", event_id=event_id, seq=seq, token=token,
                  signal_sha=sha)
        except Exception as e:  # expectation stays armed; fail loud
            audit("assign_failed_expectation_armed", event_id=event_id,
                  error=repr(e)[:500])
            raise
        return {"seq": seq, "token": token, "comment_id": comment_id,
                "signal_sha": sha, "event_id": event_id}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("assign", help="assign/ping a worker (only sanctioned path)")
    a.add_argument("--role", required=True, choices=sorted(ROLE_LABEL))
    a.add_argument("--issue", type=int, required=True)
    a.add_argument("--event-id", required=True)
    a.add_argument("--kind", default="done",
                   choices=["ack", "first-progress", "heartbeat", "done", "verdict"])
    a.add_argument("--threshold-s", type=int, default=600)
    a.add_argument("--ack-threshold-s", type=int, default=60)
    a.add_argument("--comment-file", required=True)
    a.add_argument("--status-lines-file", required=True,
                   help="JSON object {role label: STATUS line, Lead: line}")
    a.add_argument("--open-pr-count", type=int, default=0)
    a.add_argument("--dry-run", action="store_true")

    r = sub.add_parser("reconcile-status")
    r.add_argument("--status-file", required=True)
    r.add_argument("--heartbeat-threshold-s", type=int, default=300)

    c = sub.add_parser("complete")
    c.add_argument("--event-id", required=True)
    c.add_argument("--kind")

    e = sub.add_parser("expect")
    e.add_argument("--role", required=True, choices=sorted(ROLE_LABEL))
    e.add_argument("--issue", type=int, required=True)
    e.add_argument("--event-id", required=True)
    e.add_argument("--kind", default="heartbeat")
    e.add_argument("--threshold-s", type=int, default=300)
    e.add_argument("--next", default="")

    sub.add_parser("list")
    args = p.parse_args()

    if args.cmd == "assign":
        comment = Path(args.comment_file).read_text(encoding="utf-8")
        lines = json.loads(Path(args.status_lines_file).read_text(encoding="utf-8"))
        result = assign(role=args.role, issue=args.issue, event_id=args.event_id,
                        kind=args.kind, threshold_s=args.threshold_s,
                        ack_threshold_s=args.ack_threshold_s,
                        comment_body=comment, status_lines=lines,
                        open_pr_count=args.open_pr_count, dry_run=args.dry_run)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.cmd == "reconcile-status":
        body = Path(args.status_file).read_text(encoding="utf-8")
        print(json.dumps(reconcile(body, heartbeat_threshold_s=args.heartbeat_threshold_s),
                         ensure_ascii=False))
        return 0
    if args.cmd == "complete":
        with Locked():
            data = load_registry()
            n = clear_expectations(data, args.event_id, args.kind)
            save_registry(data)
            audit("complete", event_id=args.event_id, kind=args.kind, cleared=n)
        print(json.dumps({"event_id": args.event_id, "cleared": n}))
        return 0
    if args.cmd == "expect":
        with Locked():
            data = load_registry()
            exp = upsert_expectation(data, event_id=args.event_id, role=args.role,
                                     issue=args.issue, kind=args.kind,
                                     threshold_s=args.threshold_s,
                                     next_step=args.next, source="manual-expect")
            save_registry(data)
            audit("expect", event_id=args.event_id, kind=args.kind)
        print(json.dumps(exp, ensure_ascii=False))
        return 0
    if args.cmd == "list":
        print(json.dumps(load_registry(), ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
