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
