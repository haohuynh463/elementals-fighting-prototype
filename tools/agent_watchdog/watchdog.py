"""Watchdog + atomic-claim decision logic (Issue #141 slice 1).

Pure functions, no network: callers feed STATUS/comment/bell snapshots.
Machine-enforced rules so workers do not rely on memory.
"""
from __future__ import annotations

ACK_LIMIT_S = 60
SILENCE_LIMIT_S = 120


def winning_claim(claims):
    """claims: list of dicts {comment_id, event_id, issue}. Smallest id wins."""
    if not claims:
        return None
    return min(claims, key=lambda c: c["comment_id"])


def duplicate_attempts(claims):
    return max(0, len(claims) - 1) if claims else 0


def latest_decision(decisions, now_iso):
    """Pick newest non-expired decision; superseded ones are dropped."""
    superseded = {d.get("supersedes") for d in decisions if d.get("supersedes")}
    live = [d for d in decisions
            if d["decision_id"] not in superseded
            and (not d.get("expires_at") or d["expires_at"] > now_iso)]
    if not live:
        return None
    return max(live, key=lambda d: d["effective_at"])


def watchdog_alerts(events, now_s, seen=None):
    """events: {event_id, assigned_s, ack_s|None, last_trace_s|None}.
    Returns deduped alerts; seen is a set of (event_id, kind, window)."""
    seen = seen if seen is not None else set()
    alerts = []
    for e in events:
        kinds = []
        if e.get("ack_s") is None and now_s - e["assigned_s"] > ACK_LIMIT_S:
            kinds.append("ack_overdue")
        trace = e.get("last_trace_s") or e["assigned_s"]
        if now_s - trace > SILENCE_LIMIT_S:
            kinds.append("silent_unknown")
        for kind in kinds:
            key = (e["event_id"], kind, int(now_s // SILENCE_LIMIT_S))
            if key in seen:
                continue
            seen.add(key)
            alerts.append({"event_id": e["event_id"], "kind": kind,
                           "age_s": now_s - e["assigned_s"]})
    return alerts


def latency_segments(ts):
    """ts keys: push, webhook_ingress, destination, model_start, claim, ack.
    Missing segment endpoints are reported unknown, never guessed."""
    order = ["push", "webhook_ingress", "destination", "model_start", "claim", "ack"]
    out = {}
    for a, b in zip(order, order[1:]):
        out[f"{a}->{b}"] = (ts[b] - ts[a]) if ts.get(a) is not None and ts.get(b) is not None else "unknown"
    return out


# --- Integration layer (fix2 P2a-P3a) ---
import hashlib
import json
import urllib.request


def make_event_id(role, issue, revision, at_iso):
    raw = f"{role}-{issue}-{revision}-{at_iso}"
    return f"{role}-{issue}-{revision}-" + hashlib.sha256(raw.encode()).hexdigest()[:8]


def distinguishing_token(issue, revision):
    """Revision-distinct token so same-Issue fix rounds still wake."""
    return issue * 1000 + revision


def filter_claims(claims, event_id, issue, head_sha=None):
    return [c for c in claims
            if c.get("event_id") == event_id and c.get("issue") == issue
            and (head_sha is None or c.get("head_sha") == head_sha)]


def claim_outcome(claims, event_id, issue, my_comment_id, head_sha=None):
    group = filter_claims(claims, event_id, issue, head_sha)
    winner = winning_claim(group)
    return {"winner": winner, "i_win": bool(winner and winner["comment_id"] == my_comment_id),
            "duplicate_attempts": duplicate_attempts(group)}


def paired_report(transport, *, issue, event_id, kind, body, bell_branch):
    """One operation: comment then bell. Partial failure is reported, never silent.
    transport: object with post_comment(issue, body)->id and ring_bell(branch, content)->sha"""
    result = {"comment_id": None, "bell_sha": None, "errors": []}
    try:
        result["comment_id"] = transport.post_comment(issue, body)
    except Exception as exc:  # noqa: BLE001 - report half-state
        result["errors"].append(f"comment:{exc}")
        return result
    try:
        result["bell_sha"] = transport.ring_bell(
            bell_branch,
            f"event={kind}\nissue={issue}\nevent_id={event_id}\ncomment={result['comment_id']}\n")
    except Exception as exc:  # noqa: BLE001
        result["errors"].append(f"bell:{exc}")
    result["ok"] = not result["errors"]
    return result


def scan_snapshot(snapshot, now_s, seen=None):
    """Runner over real-shaped data: STATUS assignments + traces + bells.
    Detects ack_overdue/silent_unknown/missing_bell/missing_comment, deduped."""
    alerts = watchdog_alerts(snapshot.get("events", []), now_s, seen)
    seen = seen if seen is not None else set()
    for e in snapshot.get("events", []):
        for kind, present in (("missing_bell", e.get("bell")), ("missing_comment", e.get("comment"))):
            if e.get("done") and not present:
                key = (e["event_id"], kind, e.get("head_sha"))
                if key not in seen:
                    seen.add(key)
                    alerts.append({"event_id": e["event_id"], "kind": kind,
                                   "head_sha": e.get("head_sha")})
    return alerts


def fetch_status(repo="haohuynh463/elementals-fighting-prototype"):
    """Dry-run reader for real repo STATUS #15 (public API, read-only)."""
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/issues/15",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "agent-watchdog"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)["body"]


if __name__ == "__main__":
    import sys
    if "--dry-run" in sys.argv:
        body = fetch_status()
        print("\n".join(body.splitlines()[:6]))
        print("watchdog dry-run: STATUS read OK, no alerts emitted, no wake/token created")
