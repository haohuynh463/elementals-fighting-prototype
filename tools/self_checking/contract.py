#!/usr/bin/env python3
"""Self-checking pipeline contract (Issue #141, Phase A DESIGN v2 frozen).

Slice-1 scope: pure, network-free contract logic shared by the worker
helper (slice-1), the watchdog (slice-2, interface only here) and QA
fixtures. GitHub STATUS/Issue comments remain the source of truth; this
module only decides, from already-read evidence, what a trace means.

Acceptance map (DESIGN v2 comment 7935195362, QA MATRIX_READY 7935291289):
  I1  timestamps / latency / retention / redaction
  C1  atomic claim linearization (smallest claim comment id wins)
  C2  lease / heartbeat / grace / silent_unknown
  C3  fencing / idempotency / replay / wrong-role rejection
  C4  outbox write-ahead semantics live in outbox.py; rollback constants here
  H1  STATUS/signal partial failure + bounded retry + reconciliation
  H2  comment+bell pairing, retry only the missing side
  H3  BLOCKED_SYSTEM fields, decision supersedes, ACK lateness
  L1  Lead state-transition table + merge gate (interface for slice-2)
  W1  watchdog thresholds + alert dedupe key (interface for slice-2)
  W2  PR/CI exact-head linkage verdict (interface for slice-2)
  P1  pilot >=20 metrics aggregation (interface; no production claim here)
Gap map: G1=I1+C1+H1, G2=C2+C3, G3=C4+H2, G4=H3+L1, G5=W1+W2, G6=P1,
G7=C4/H2 retention+bell race, G8=C3 role/token + minimal payload +
rollback/kill-switch + versioned state (outbox.py STATE_VERSION).

All timestamps are stored UTC ISO-8601; display timezone is the caller's
concern. Unknown is always reported as unknown with a reason code, never
as a fabricated number.

Docs-sync: slice-1 is locked to 3 target files (docs are slice-3);
this docstring is the in-code acceptance map for the slice.
"""

from __future__ import annotations

import hashlib
import json
import re
import statistics
from datetime import datetime, timedelta, timezone

STATE_VERSION = 1
EVIDENCE_RETENTION_DAYS = 90          # I1
IDEMPOTENCY_RETENTION_DAYS = 30       # C3/C4
MAX_CLOCK_OFFSET_MS = 5000            # I1
ACK_LATE_SECONDS = 60                 # H3/W1
ACK_PING_SECONDS = 180                # W1
HEARTBEAT_SECONDS = 600               # C2 (working)
BLOCKED_HEARTBEAT_SECONDS = 900       # H3 (blocked)
LEASE_GRACE_SECONDS = 300             # C2
SILENT_UNKNOWN_SECONDS = 900          # W1
RETRY_BACKOFF_SECONDS = (30, 60, 120)  # H1/H2, max 3 retries
ALERT_DEDUPE_WINDOW_SECONDS = 1800    # W1

# C4/G8: kill-switch = stop watchdog/coordinator shadow, fall back to the
# existing 60s hook + 15min cron; the STATUS contract does not change.
ROLLBACK_MODE = "hook-60s+cron-15m"


# ---------------------------------------------------------------- I1 time
def parse_ts(value):
    """Parse an ISO-8601 timestamp to aware UTC; None stays None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_ts(value):
    return parse_ts(value).strftime("%Y-%m-%dT%H:%M:%SZ")


def latency_seconds(start, end, clock_offset_ms=0):
    """Return (seconds|None, reason). Never negative, never invented."""
    if start is None or end is None:
        return None, "missing_mark"
    if abs(clock_offset_ms or 0) > MAX_CLOCK_OFFSET_MS:
        return None, "clock_offset_too_large"
    delta = (parse_ts(end) - parse_ts(start)).total_seconds()
    if delta < 0:
        return None, "negative_delta"
    return delta, "ok"


STAGES = ("signal", "wake", "ack", "claim", "done", "lead_response")


def stage_latencies(marks, clock_offsets_ms=None):
    """marks: stage -> timestamp|None. Returns per-leg latency + reason."""
    offsets = clock_offsets_ms or {}
    out = {}
    for prev, cur in zip(STAGES, STAGES[1:]):
        value, reason = latency_seconds(
            marks.get(prev), marks.get(cur), offsets.get(cur, 0))
        out[f"{prev}->{cur}"] = {"seconds": value, "reason": reason}
    return out


def retention_expired(created_at, now, days=EVIDENCE_RETENTION_DAYS):
    return parse_ts(now) - parse_ts(created_at) > timedelta(days=days)


_SECRET_KEY = re.compile(
    r"(secret|token|password|passwd|api[_-]?key|authorization|cookie|"
    r"private[_-]?key|credential)", re.IGNORECASE)
_SECRET_VALUE = re.compile(
    r"(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9]{20,}|"
    r"Bearer\s+[A-Za-z0-9._-]{16,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def redact_payload(payload):
    """Return (redacted_copy, hits). Evidence keeps ids/hashes/timestamps
    only; secret-looking keys/values and e-mail PII are replaced."""
    hits = []

    def walk(node, path):
        if isinstance(node, dict):
            out = {}
            for key, value in node.items():
                if _SECRET_KEY.search(str(key)):
                    hits.append(f"{path}.{key}:secret_key")
                    out[key] = "[REDACTED]"
                else:
                    out[key] = walk(value, f"{path}.{key}")
            return out
        if isinstance(node, (list, tuple)):
            return [walk(v, f"{path}[{i}]") for i, v in enumerate(node)]
        if isinstance(node, str):
            if _SECRET_VALUE.search(node):
                hits.append(f"{path}:secret_value")
                return "[REDACTED]"
            if _EMAIL.search(node):
                hits.append(f"{path}:pii_email")
                return _EMAIL.sub("[REDACTED]", node)
        return node

    return walk(payload, "$"), hits


def payload_hash(payload):
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                           separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ------------------------------------------------------------- C1 claiming
def assignment_id(role, issue, event_id, seq):
    return f"{role}:{int(issue)}:{event_id}:{int(seq)}"


def decide_claim(claims, expected_assignment_id, expected_role):
    """Linearization point = CLAIM comment creation; smallest id wins.

    claims: [{id, role, assignment_id}]. Wrong-role / wrong-assignment
    entries never win and are reported with a reason, so a Lead assignment
    comment or another role's ACK cannot create a phantom winner.
    """
    valid, rejected = [], []
    for claim in claims or []:
        if claim.get("assignment_id") != expected_assignment_id:
            rejected.append({"id": claim.get("id"), "reason": "wrong_assignment"})
        elif claim.get("role") != expected_role:
            rejected.append({"id": claim.get("id"), "reason": "wrong_role"})
        else:
            valid.append(claim)
    valid.sort(key=lambda c: c["id"])
    winner = valid[0] if valid else None
    losers = valid[1:]
    return {
        "winner_id": winner["id"] if winner else None,
        "loser_ids": [c["id"] for c in losers],
        "duplicate_attempts": len(losers),
        "rejected": rejected,
        # Losers must not bell, open a PR, or post a competing DONE.
        "loser_action": "exit_silently" if losers else None,
    }


# ---------------------------------------------------------------- C2 lease
def lease_state(now, ttl_deadline, last_heartbeat=None,
                heartbeat_seconds=HEARTBEAT_SECONDS,
                grace_seconds=LEASE_GRACE_SECONDS):
    """active | heartbeat_overdue | grace | silent_unknown."""
    now, ttl = parse_ts(now), parse_ts(ttl_deadline)
    beat = parse_ts(last_heartbeat) if last_heartbeat else None
    if now > ttl + timedelta(seconds=grace_seconds):
        # Recovery/reassign is Lead's call; workers never self-steal here.
        if beat is None or beat <= ttl or now - beat > timedelta(
                seconds=heartbeat_seconds + grace_seconds):
            return "silent_unknown"
        return "grace"
    if now > ttl:
        return "grace"
    if beat is not None and now - beat > timedelta(seconds=heartbeat_seconds):
        return "heartbeat_overdue"
    return "active"


# ------------------------------------------------- C3 fencing/idempotency
def fence_check(current_fence, incoming_fence, expected_role, actual_role,
                expected_token=None, actual_token=None):
    if actual_role != expected_role:
        return {"accepted": False, "reason": "wrong_role"}
    if expected_token is not None and actual_token != expected_token:
        return {"accepted": False, "reason": "wrong_token"}
    if int(incoming_fence) < int(current_fence):
        return {"accepted": False, "reason": "stale_fence"}
    return {"accepted": True, "reason": "ok"}


def idempotency_key(role, assignment, action, head_sha="", decision_id=""):
    return "|".join([role, assignment, action, head_sha or "", decision_id or ""])


class IdempotencyRegistry:
    """In-memory view; durable storage is the outbox (C4). Keys are kept
    IDEMPOTENCY_RETENTION_DAYS so a replay after restart still dedupes."""

    def __init__(self, seen=None):
        self.seen = dict(seen or {})  # key -> first_seen ISO timestamp

    def check_and_record(self, key, now):
        now = parse_ts(now)
        self.seen = {k: v for k, v in self.seen.items()
                     if not retention_expired(v, now, IDEMPOTENCY_RETENTION_DAYS)}
        if key in self.seen:
            return {"duplicate": True, "reason": "duplicate",
                    "first_seen": self.seen[key]}
        self.seen[key] = format_ts(now)
        return {"duplicate": False, "reason": "ok", "first_seen": self.seen[key]}


# ------------------------------------------------------------ H1 partial
def retry_delay_seconds(attempt):
    """attempt is 1-based; None means retries exhausted -> reconcile."""
    if 1 <= attempt <= len(RETRY_BACKOFF_SECONDS):
        return RETRY_BACKOFF_SECONDS[attempt - 1]
    return None


def signal_reconciliation(status_assignment, signal_assignment, attempts=0):
    """STATUS and agent-status signal must name the same assignment."""
    if status_assignment and status_assignment == signal_assignment:
        return {"state": "paired", "action": "none"}
    if attempts >= len(RETRY_BACKOFF_SECONDS):
        return {"state": "reconcile", "action": "read_status_and_signal",
                "interval_seconds": 300, "converge_within_seconds": 900}
    missing = "signal" if status_assignment else "status"
    return {"state": f"{missing}_pending", "action": f"retry_{missing}",
            "retry_delay_seconds": retry_delay_seconds(attempts + 1)}


# ------------------------------------------------------------- H2 pairing
def paired_state(comment_id=None, bell_event_id=None, expected_event_id=None,
                 pr_ci_required=False, pr_ci_ok=False):
    """comment_only | bell_only | paired | verified_done (+ retry side)."""
    bell_ok = bool(bell_event_id) and bell_event_id == expected_event_id
    if comment_id and bell_ok:
        if pr_ci_required and not pr_ci_ok:
            return {"state": "paired", "retry_side": None,
                    "reason": "pr_ci_unverified"}
        return {"state": "verified_done", "retry_side": None, "reason": "ok"}
    if comment_id and not bell_ok:
        return {"state": "comment_only", "retry_side": "bell",
                "reason": "bell_missing_or_wrong_event"}
    if bell_ok and not comment_id:
        return {"state": "bell_only", "retry_side": "comment",
                "reason": "comment_missing"}
    return {"state": "missing", "retry_side": "both", "reason": "no_trace"}


# ------------------------------------------------------- H3 blocked/decide
BLOCKED_SYSTEM_FIELDS = ("evidence", "impact", "tried", "independent_work",
                         "proposed_solution", "decision_needed_from_lead")


def validate_blocked_system(fields):
    missing = [f for f in BLOCKED_SYSTEM_FIELDS
               if not str((fields or {}).get(f) or "").strip()]
    return {"valid": not missing, "missing": missing}


def decision_wins(candidate, incumbent):
    """Newer seq wins; ties break on later effective_at. A superseded ACK
    must not create an action (H3 race fixture)."""
    if incumbent is None:
        return True
    cand = (int(candidate.get("seq", 0)), parse_ts(candidate["effective_at"]))
    inc = (int(incumbent.get("seq", 0)), parse_ts(incumbent["effective_at"]))
    return cand > inc


def ack_lateness(signal_at, ack_at):
    seconds, reason = latency_seconds(signal_at, ack_at)
    if seconds is None:
        return {"seconds": None, "late": None, "reason": reason,
                "needs_late_pickup_report": None}
    late = seconds > ACK_LATE_SECONDS
    return {"seconds": seconds, "late": late, "reason": "ok",
            "needs_late_pickup_report": late}


# ------------------------------------------------- L1/W1/W2/P1 interfaces
TRANSITIONS = {
    "assigned": {"claimed", "blocked", "idle"},
    "claimed": {"working", "blocked", "idle"},
    "working": {"done", "blocked", "idle"},
    "blocked": {"working", "idle"},
    "done": {"merge_ready", "working"},   # QA FAIL round n -> working n+1
    "merge_ready": {"merged", "working"},  # head change invalidates PASS
    "merged": set(),
    "idle": {"assigned"},
}


def can_transition(current, target):
    return target in TRANSITIONS.get(current, set())


def merge_ready(state, qa_pass, verdict_head_sha, head_sha, paired):
    """Merge gate: exact-head QA PASS + paired DONE/bell, nothing less."""
    reasons = []
    if state != "done":
        reasons.append("not_done")
    if not qa_pass:
        reasons.append("no_qa_pass")
    if not verdict_head_sha or verdict_head_sha != head_sha:
        reasons.append("verdict_not_exact_head")
    if paired != "verified_done":
        reasons.append("done_bell_not_paired")
    return {"merge_ready": not reasons, "reasons": reasons}


def alert_dedupe_key(assignment, state, fence):
    return f"{assignment}|{state}|{fence}"


def watchdog_evaluation(now, signal_at=None, ack_at=None, last_trace_at=None,
                        confirmations=0):
    """Slice-2 interface: thresholds only, no alerting side effects.
    An alert needs two independent reads >=60s apart agreeing (W1)."""
    findings = []
    if signal_at and not ack_at:
        waited, _ = latency_seconds(signal_at, now)
        if waited is not None and waited > ACK_PING_SECONDS:
            findings.append("ack_missing_ping")
        elif waited is not None and waited > ACK_LATE_SECONDS:
            findings.append("ack_late")
    if last_trace_at:
        silent, _ = latency_seconds(last_trace_at, now)
        if silent is not None and silent > SILENT_UNKNOWN_SECONDS:
            findings.append("silent_unknown")
    return {"findings": findings,
            "alert": bool(findings) and confirmations >= 2,
            "confirmations_required": 2,
            "dedupe_window_seconds": ALERT_DEDUPE_WINDOW_SECONDS}


def pr_ci_linkage(event_id, pr_body, head_sha, ci_head_sha, ci_conclusion,
                  acceptance_complete):
    """CI green alone is never PASS (W2): linkage + acceptance required."""
    reasons = []
    if not event_id or event_id not in (pr_body or ""):
        reasons.append("event_id_not_in_pr_body")
    if not ci_head_sha or ci_head_sha != head_sha:
        reasons.append("ci_not_exact_head")
    if ci_conclusion != "success":
        reasons.append("ci_not_success")
    if not acceptance_complete:
        reasons.append("acceptance_incomplete")
    return {"state": "verified" if not reasons else "unverified",
            "reasons": reasons}


def pilot_metrics(records):
    """P1 aggregation over real production assignments only. Records:
    pickup_seconds|None, ack_seconds|None, duplicate_winner, wrong_role,
    private_chat_wait, cards_pressed. Unknown stays unknown."""
    records = list(records or [])
    pickups = [r["pickup_seconds"] for r in records
               if r.get("pickup_seconds") is not None]
    acks = [r["ack_seconds"] for r in records if r.get("ack_seconds") is not None]
    median_pickup = statistics.median(pickups) if pickups else None
    ack_within = (sum(1 for a in acks if a <= ACK_PING_SECONDS) / len(acks)
                  if acks else None)
    metrics = {
        "n": len(records),
        "median_pickup_seconds": median_pickup,
        "ack_within_180_ratio": ack_within,
        "duplicate_winners": sum(1 for r in records if r.get("duplicate_winner")),
        "wrong_role": sum(1 for r in records if r.get("wrong_role")),
        "private_chat_waits": sum(1 for r in records
                                  if r.get("private_chat_wait")),
        "cards_pressed": sum(int(r.get("cards_pressed") or 0) for r in records),
    }
    metrics["pass"] = bool(
        metrics["n"] >= 20
        and median_pickup is not None and median_pickup <= ACK_LATE_SECONDS
        and ack_within is not None and ack_within >= 0.9
        and metrics["duplicate_winners"] == 0
        and metrics["wrong_role"] == 0
        and metrics["private_chat_waits"] == 0)
    return metrics
