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
   heartbeat expectation for every active event_id that lacks one. The
   60-second Lead hook runs it (via `fetch-status-reconcile`, which skips
   reconcile entirely on a failed/invalid STATUS fetch instead of
   reconciling a stale cache) before the watchdog check, so a bypassed
   assignment is being watched within ~1 minute, not discovered by Hào.
   Retention rule (PR #153 QA matrix): reconcile NEVER auto-clears an
   expectation with source="assign" or "manual-expect" merely because
   its event is absent from STATUS -- that absence is exactly what an
   assign that failed before the STATUS step (or a stale STATUS body
   fetched before the assign) looks like. Such expectations clear only
   via `complete`, or when a STATUS body fresher than the assign's
   STATUS seq proves the event reached STATUS and then went terminal /
   the role moved to another event. Only source="reconcile-status"
   expectations auto-clear when their event is no longer active.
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
import time
import urllib.error
import urllib.request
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
                       lease_until_epoch=None, baseline_bell_id="",
                       assign_phase="", assign_status_seq=None,
                       comment_id=None) -> dict:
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
        # Phase/seq prove whether an assign reached STATUS (retention
        # rule): expectations_written -> comment_posted -> status_updated
        # -> signal_emitted. assign_status_seq is the STATUS seq the
        # assign writes; a reconcile body with seq <= that value cannot
        # prove the event finished (it may predate the assign).
        "assign_phase": assign_phase,
        "assign_status_seq": assign_status_seq,
        "comment_id": comment_id,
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
    out = {"seq": None, "tokens": {}, "roles": {}, "updated": None}
    mu = re.search(r"^updated:\s*(\S+)", body or "", re.M)
    if mu:
        out["updated"] = mu.group(1)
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


def valid_status_body(body) -> bool:
    """True only if body parses as a STATUS: seq plus a role line.

    QA FAIL round 2 PR #153: a 200 whose .body was garbage (or a
    truncated STATUS missing seq/role lines) still overwrote the cache
    and reconciled, clearing reconcile-status expectations. Anything
    that does not parse as STATUS must be treated like an invalid
    body: skip reconcile, keep cache+ETag (fail toward alerting).
    """
    if not isinstance(body, str) or not body.strip():
        return False
    st = parse_status(body)
    return st["seq"] is not None and bool(st["roles"])


# Sources reconcile must never auto-clear on mere STATUS absence.
PROTECTED_SOURCES = {"assign", "manual-expect"}
# Phases proving the assign's STATUS write happened.
STATUS_REACHED_PHASES = {"status_updated", "signal_emitted",
                         "status_seen_in_reconcile"}


def _assign_proven_finished(exp: dict, st: dict) -> bool:
    """True only if fresh STATUS proves an assign reached STATUS, then ended.

    Requires: phase proves the STATUS step (or a prior reconcile saw the
    event active in STATUS), the reconcile body's seq is strictly newer
    than the assign's STATUS seq (a stale body fetched before the assign
    has seq <= assign_status_seq and proves nothing), and the role line
    is present showing terminal or a different event. Legacy assign
    expectations without phase/seq are never proven finished here; Lead
    clears them with `complete` (fail toward alerting, not silence).
    """
    if exp.get("assign_phase") not in STATUS_REACHED_PHASES:
        return False
    assign_seq = exp.get("assign_status_seq")
    if assign_seq is None:
        assign_seq = exp.get("status_seen_seq")
    if assign_seq is None or st.get("seq") is None:
        return False
    if int(st["seq"]) <= int(assign_seq):
        return False
    info = st["roles"].get(exp.get("role"))
    if not info:
        return False
    if info["active"] and info["event_id"] == exp.get("event_id"):
        return False
    # Only positive proof counts: role terminal/idle, or active on a
    # different event. An unknown/missing state (or active with no
    # event_id) is malformed STATUS, not proof of finishing -- retain
    # and let the watchdog alert (QA FAIL round 2 PR #153).
    if TERMINAL_STATE_RE.search(info["line"]):
        return True
    return bool(info["active"] and info["event_id"]
                and info["event_id"] != exp.get("event_id"))


def reconcile(body: str, *, now: int | None = None,
              heartbeat_threshold_s: int = 300) -> dict:
    """Auto-create missing expectations from STATUS; clear finished ones.

    Retention: source="assign"/"manual-expect" (and unknown sources) are
    never cleared because their event is absent from STATUS; see
    _assign_proven_finished. Only source="reconcile-status" auto-clears
    when inactive. `cleared` lists each event once.
    """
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
        changed = bool(created)
        # Seeing an assign event active in STATUS proves it reached
        # STATUS; record that so a later fresher terminal STATUS can
        # clear it even if the assign died at the signal step.
        for exp in data["expectations"]:
            if (exp.get("source") == "assign"
                    and exp.get("event_id") in active_events
                    and st.get("seq") is not None):
                if exp.get("assign_phase") not in STATUS_REACHED_PHASES:
                    exp["assign_phase"] = "status_seen_in_reconcile"
                    changed = True
                if exp.get("status_seen_seq") != st["seq"]:
                    exp["status_seen_seq"] = st["seq"]
                    changed = True
        # Decide per event (all kinds together), cleared listed once.
        by_event: dict[str, list[dict]] = {}
        for exp in data["expectations"]:
            by_event.setdefault(exp.get("event_id"), []).append(exp)
        for event_id, exps in by_event.items():
            if event_id in active_events:
                continue
            sources = {e.get("source") for e in exps}
            if sources == {"reconcile-status"}:
                cleared.append(event_id)
            elif sources <= PROTECTED_SOURCES | {"reconcile-status"} and all(
                    e.get("source") == "reconcile-status"
                    or _assign_proven_finished(e, st) for e in exps):
                # Every protected expectation proven finished on fresh
                # STATUS (manual-expect has no phase/seq, so it blocks
                # this and only `complete` clears it).
                if any(e.get("source") in PROTECTED_SOURCES for e in exps):
                    cleared.append(event_id)
            # Unknown sources: retain (fail toward alerting).
        for event_id in cleared:
            clear_expectations(data, event_id)
        if created or cleared or changed:
            save_registry(data)
        if created or cleared:
            audit("reconcile", created=created, cleared=cleared, seq=st["seq"])
        return {"created": created, "cleared": cleared, "seq": st["seq"],
                "active_events": sorted(active_events)}


def _default_status_fetcher(url: str, etag: str):
    """GET url with If-None-Match; return (http_code, headers, body_bytes).

    Network failure is code 000, never an exception to the hook.
    """
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        **({"If-None-Match": etag} if etag else {}),
    })
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read() if e.fp else b""
    except Exception:
        return 0, {}, b""


def fetch_status_and_reconcile(url: str, cache_file, etag_file, *,
                               fetcher=None, now: int | None = None) -> dict:
    """Fetch STATUS body conditionally; reconcile only on a fresh body.

    PR #153 matrix F2: fetch error (403/429/5xx/000) or 200 with an
    empty/invalid body skips reconcile entirely and leaves cache+ETag
    byte-for-byte unchanged -- reconciling the stale cache is what
    deleted armed expectations. A 200 .body (or a 304 cache) that does
    not parse as STATUS (seq + role line) is invalid the same way.
    304+valid cache reconciles the cache (the server just confirmed it
    fresh); 304 without cache skips. 200 valid STATUS updates
    cache+ETag, then reconciles the new body exactly once.
    Fail-open: always returns a payload dict for the hook to log; the
    watchdog still evaluates existing expectations either way.
    """
    cache_file, etag_file = Path(cache_file), Path(etag_file)
    etag = ""
    try:
        etag = etag_file.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    fetch = fetcher or _default_status_fetcher
    try:
        code, headers, raw = fetch(url, etag)
    except Exception as e:  # a broken fetcher must not kill the hook
        return {"source": "lead_automation_reconcile",
                "skipped": "fetch_failed", "http_code": 0,
                "error": repr(e)[:200]}
    code = int(code or 0)
    headers = {str(k).lower(): v for k, v in (headers or {}).items()}
    if code == 200:
        body = None
        try:
            parsed = json.loads(raw.decode("utf-8") if isinstance(raw, bytes)
                                else raw)
            if isinstance(parsed, dict) and isinstance(parsed.get("body"), str) \
                    and parsed["body"].strip():
                body = parsed["body"]
        except Exception:
            body = None
        if body is None or not valid_status_body(body):
            # Non-empty .body that is not a STATUS (garbage/truncated)
            # is invalid too: never overwrite cache or reconcile it.
            return {"source": "lead_automation_reconcile",
                    "skipped": "invalid_200_body", "http_code": 200,
                    "reason": "body_not_valid_status"}
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(cache_file.suffix + ".tmp")
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, cache_file)
        new_etag = headers.get("etag", "")
        if new_etag:
            etag_file.write_text(new_etag, encoding="utf-8")
        elif etag_file.exists():
            # New body without an ETag: the old ETag no longer matches
            # the cache, keeping it would 304 against the wrong body.
            etag_file.unlink()
        result = reconcile(body, now=now)
        return {"source": "lead_automation_reconcile", "http_code": 200,
                "reconciled": True, **result}
    if code == 304:
        try:
            cached = cache_file.read_text(encoding="utf-8")
        except Exception:
            cached = ""
        if not cached.strip():
            return {"source": "lead_automation_reconcile",
                    "skipped": "status_body_unavailable", "http_code": 304}
        if not valid_status_body(cached):
            # A garbage cache must not be reconciled on every 304.
            return {"source": "lead_automation_reconcile",
                    "skipped": "invalid_cached_status", "http_code": 304,
                    "reason": "cache_not_valid_status"}
        result = reconcile(cached, now=now)
        return {"source": "lead_automation_reconcile", "http_code": 304,
                "reconciled": True, **result}
    return {"source": "lead_automation_reconcile",
            "skipped": "fetch_failed", "http_code": code}


def coordinator():
    sys.path.insert(0, os.environ.get(
        "LEAD_COORDINATOR_DIR",
        str(BASE.parent / "stage2-workorder-2026-12-21")))
    import coordinator as coord  # noqa: PLC0415
    return coord


def _mark_assign_phase(event_id: str, phase: str, *,
                       comment_id=None) -> None:
    """Persist assign progress on its expectations (retention proof)."""
    data = load_registry()
    for exp in data["expectations"]:
        if exp.get("event_id") == event_id and exp.get("source") == "assign":
            exp["assign_phase"] = phase
            if comment_id is not None:
                exp["comment_id"] = comment_id
    save_registry(data)


def assign(*, role, issue, event_id, kind, threshold_s, ack_threshold_s,
           comment_body, status_lines, open_pr_count, coord=None,
           dry_run=False) -> dict:
    """Single sanctioned assignment/ping path. Expectations first, always.

    Phase is persisted on the expectations as each step lands
    (expectations_written -> comment_posted -> status_updated ->
    signal_emitted) together with the STATUS seq being written and the
    comment_id, so reconcile can tell "assign never reached STATUS"
    (retain + alert) from "reached STATUS, later finished" (clearable
    on fresher STATUS), and a retry after a STATUS-step failure can
    find the already-posted comment instead of posting a duplicate.
    `timings_ms` in the result/audit is the measured per-step overhead
    of the machine path (expectations/comment/status/signal).
    """
    coord = coord or coordinator()
    timings: dict[str, int] = {}
    t_start = time.perf_counter()
    with Locked(blocking=True):
        try:
            body = coord.status_body()
        except Exception as e:
            # Fail loud before any expectation exists: nothing is armed,
            # so the audit + raised error are the trace (matrix A4).
            audit("assign_failed_before_expectations", event_id=event_id,
                  role=role, issue=issue, error=repr(e)[:500])
            raise
        st = parse_status(body)
        seq = (st["seq"] or coord.current_seq(body)) + 1
        key = ROLE_KEY[role]
        prev_token = st["tokens"].get(key, 0)
        token = prev_token + 1 if prev_token else issue * 100 + seq
        now = now_epoch()
        data = load_registry()
        # 1) Expectations BEFORE any GitHub write: a crash after this point
        #    still leaves the watchdog armed.
        for exp_kind, exp_threshold, exp_next in (
                ("ack", ack_threshold_s,
                 f"ACK/CLAIM {event_id}; if silent ping distinct token "
                 "and report Hao"),
                ("heartbeat", 300,
                 f"heartbeat/first-progress {event_id}; if silent ping "
                 "distinct token and report Hao"),
                (kind, threshold_s,
                 f"{kind} for {event_id}; if silent ping distinct token "
                 "and report Hao")):
            upsert_expectation(
                data, event_id=event_id, role=role, issue=issue,
                kind=exp_kind, threshold_s=exp_threshold,
                last_trace_epoch=now, source="assign", next_step=exp_next,
                assign_phase="expectations_written", assign_status_seq=seq)
        save_registry(data)
        timings["expectations_ms"] = int(
            (time.perf_counter() - t_start) * 1000)
        audit("expectations_written", event_id=event_id, role=role,
              issue=issue, seq=seq, token=token, dry_run=dry_run,
              phase="expectations_written", timings_ms=dict(timings))
        if dry_run:
            return {"seq": seq, "token": token, "dry_run": True,
                    "timings_ms": timings,
                    "expectations": [e for e in data["expectations"]
                                     if e["event_id"] == event_id]}
        phase = "expectations_written"
        comment_id = None
        try:
            # 2) Comment, 3) STATUS, 4) signal — in that order, audited.
            t0 = time.perf_counter()
            c = coord.one("GITHUB_CREATE_AN_ISSUE_COMMENT",
                          f"Lead assign {event_id}", issue_number=issue,
                          body=comment_body)
            comment_id = c.get("id")
            timings["comment_ms"] = int((time.perf_counter() - t0) * 1000)
            phase = "comment_posted"
            _mark_assign_phase(event_id, phase, comment_id=comment_id)
            audit("comment_posted", event_id=event_id,
                  comment_id=comment_id, phase=phase)
            t0 = time.perf_counter()
            coord.update_status(seq, {key: token}, status_lines,
                                open_pr_count=open_pr_count)
            timings["status_ms"] = int((time.perf_counter() - t0) * 1000)
            phase = "status_updated"
            _mark_assign_phase(event_id, phase, comment_id=comment_id)
            audit("status_updated", event_id=event_id, seq=seq,
                  token=token, phase=phase, comment_id=comment_id)
            t0 = time.perf_counter()
            at, sha = coord.signal(seq, {key: token})
            timings["signal_ms"] = int((time.perf_counter() - t0) * 1000)
            phase = "signal_emitted"
            _mark_assign_phase(event_id, phase, comment_id=comment_id)
            timings["total_ms"] = int(
                (time.perf_counter() - t_start) * 1000)
            audit("signal_emitted", event_id=event_id, seq=seq, token=token,
                  signal_sha=sha, phase=phase, comment_id=comment_id,
                  timings_ms=dict(timings))
        except Exception as e:  # expectation stays armed; fail loud
            timings["total_ms"] = int(
                (time.perf_counter() - t_start) * 1000)
            audit("assign_failed_expectation_armed", event_id=event_id,
                  phase=phase, comment_id=comment_id, seq=seq, token=token,
                  error=repr(e)[:500], timings_ms=dict(timings))
            raise
        return {"seq": seq, "token": token, "comment_id": comment_id,
                "signal_sha": sha, "event_id": event_id,
                "phase": phase, "timings_ms": timings}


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

    f = sub.add_parser("fetch-status-reconcile",
                       help="conditional STATUS fetch + reconcile only on "
                            "a fresh body (hook entry point, fail-open)")
    f.add_argument("--url", required=True)
    f.add_argument("--cache-file", required=True)
    f.add_argument("--etag-file", required=True)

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
    if args.cmd == "fetch-status-reconcile":
        # Fail-open: payload JSON on stdout, exit 0 even on fetch error,
        # so the hook always proceeds to the watchdog check.
        print(json.dumps(fetch_status_and_reconcile(
            args.url, args.cache_file, args.etag_file), ensure_ascii=False))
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
