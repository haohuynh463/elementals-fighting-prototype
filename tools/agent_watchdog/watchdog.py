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
        if e.get("done"):
            continue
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
                           "age_s": now_s - e["assigned_s"],
                           "trace_comment_ids": e.get("trace_comment_ids", []),
                           "bell": e.get("bell")})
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


def _head_match(a, b):
    return bool(a and b and (a.startswith(b) or b.startswith(a)))


def filter_claims(claims, event_id, issue, head_sha=None):
    return [c for c in claims
            if c.get("event_id") == event_id and c.get("issue") == issue
            and (head_sha is None or _head_match(c.get("head_sha"), head_sha))]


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
        result["ok"] = False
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
        trace_ids = e.get("trace_comment_ids")
        if trace_ids is None:
            trace_ids = [e["comment"]] if e.get("comment") else []
        for kind, present in (("missing_bell", e.get("bell")), ("missing_comment", e.get("comment"))):
            if e.get("done") and not present:
                key = (e["event_id"], kind, e.get("head_sha"))
                if key not in seen:
                    seen.add(key)
                    alerts.append({"event_id": e["event_id"], "kind": kind,
                                   "head_sha": e.get("head_sha"),
                                   "trace_comment_ids": list(trace_ids),
                                   "bell": e.get("bell"),
                                   "comment": e.get("comment")})
    return alerts


def fetch_status(repo="haohuynh463/elementals-fighting-prototype"):
    """Dry-run reader for real repo STATUS #15 (public API, read-only)."""
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/issues/15",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "agent-watchdog"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)["body"]



# --- Runner layer (fix3 P2b/P3a) ---
import re


class FixtureReader:
    """Abstract GitHub reader; production reader wraps Composio/gh with same API."""

    def __init__(self, comments=None, status_body="", bells=None, prs=None):
        self._comments = comments or []
        self._status = status_body
        self._bells = bells or {}
        self._prs = prs or []

    def list_comments(self, issue):
        return [c for c in self._comments if c.get("issue") == issue]

    def status_body(self):
        return self._status

    def bell(self, branch):
        return self._bells.get(branch)

    def list_prs(self):
        return self._prs


def parse_claim_comments(comments, issue):
    claims = []
    for c in comments:
        body = c.get("body", "")
        if not re.match(r"\[(QA|Dev-\w+|Character/Content)\]\s+(CLAIM|ACK)\b", body):
            continue
        m = re.search(r"event_id[: ]+`?([\w-]+)", body)
        if m:
            h = re.search(r"head(?:_sha)?[: ]+`?([0-9a-f]{6,40})", body)
            role_m = re.match(r"\[([^\]]+)\]", body)
            claims.append({"comment_id": c["id"], "event_id": m.group(1), "issue": issue,
                           "role": role_m.group(1) if role_m else None,
                           "head_sha": h.group(1) if h else None})
    return claims


def claim_check(reader, *, issue, event_id, my_comment_id=None, head_sha=None, expected_role=None):
    """Read comments immediately before CLAIM; loser exits silently."""
    claims = parse_claim_comments(reader.list_comments(issue), issue)
    if expected_role:
        claims = [c for c in claims if c.get("role") == expected_role]
    group = filter_claims(claims, event_id, issue, head_sha)
    if not group:
        return {"action": "claim", "duplicate_attempts": 0}
    winner = winning_claim(group)
    if my_comment_id is not None and winner["comment_id"] == my_comment_id:
        return {"action": "proceed", "winner": winner,
                "duplicate_attempts": duplicate_attempts(group)}
    return {"action": "exit_silent", "winner": winner,
            "duplicate_attempts": duplicate_attempts(group)}


ROLE_SLUG = {"Dev-Platform": "platform", "Dev-Gameplay": "gameplay",
             "Dev-Presentation": "presentation", "QA": "qa", "Lead": "lead",
             "Character/Content": "character-content"}


def parse_status(body):
    seq = re.search(r"seq=(\d+)", body)
    upd = re.search(r"updated: ([\dT:+-]+)", body)
    assignments = []
    for line in body.splitlines():
        m = re.match(r"(Dev-\w+|QA|Lead|Character/Content): state:(\w+)(.*)", line)
        if not m:
            continue
        ev = re.search(r"event_id:([\w-]+)", line)
        iss = re.search(r"assigned:#(\d+)", line)
        if ev:
            assignments.append({"role": m.group(1), "state": m.group(2),
                                "event_id": ev.group(1),
                                "issue": int(iss.group(1)) if iss else None})
    # dedupe repeated lines
    seen, uniq = set(), []
    for a in assignments:
        key = (a["role"], a["event_id"])
        if key not in seen:
            seen.add(key); uniq.append(a)
    return {"seq": int(seq.group(1)) if seq else None,
            "updated": upd.group(1) if upd else None, "assignments": uniq}


def _ts(iso):
    if not iso:
        return None
    from datetime import datetime
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _parse_bell(bell_text):
    """EVENT.txt is key=value lines (role/event/issue/event_id/comment/...)."""
    fields = {}
    for line in (bell_text or "").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            fields[key.strip()] = value.strip()
    return fields


def _bell_ok(bell_text, event_id, trace_ids):
    """Terminal bell: platform rings event=done, QA rings event=verdict
    (with verdict=FAIL/PASS, comment id, head_sha). Both count when the
    event_id matches exactly; a comment field, when present, must point
    at a real trace comment. Platform bells carry no comment field."""
    fields = _parse_bell(bell_text)
    if fields.get("event") not in ("done", "verdict"):
        return False
    if fields.get("event_id") != event_id:
        return False
    comment = fields.get("comment")
    if comment:
        try:
            comment_id = int(comment)
        except ValueError:
            return False
        if comment_id not in trace_ids:
            return False
    return True


def build_snapshot(reader, now_s):
    status = parse_status(reader.status_body())
    assigned_s = _ts(status.get("updated")) or now_s
    events = []
    for a in status["assignments"]:
        comments = reader.list_comments(a["issue"]) if a.get("issue") else []
        traces = [c for c in comments if a["event_id"] in c.get("body", "")
                  and re.match(r"\[" + re.escape(a["role"]) + r"\]\s+(CLAIM|ACK|DONE|PASS|FAIL)\b",
                               c.get("body", ""))]
        trace_ts = [t for t in (_ts(c.get("created_at")) for c in traces) if t]
        slug = ROLE_SLUG.get(a["role"], a["role"].lower())
        bell_text = reader.bell(f"agent-events-{slug}") or ""
        bell_ok = _bell_ok(bell_text, a["event_id"], [c["id"] for c in traces])
        events.append({
            "event_id": a["event_id"], "assigned_s": assigned_s,
            "ack_s": min(trace_ts) if trace_ts else None,
            "last_trace_s": max(trace_ts) if trace_ts else None,
            "done": any(re.match(r"\[(QA|Dev-\w+|Character/Content)\]\s+(DONE|PASS|FAIL)\b",
                                 c.get("body", "")) for c in traces),
            "comment": traces[0]["id"] if traces else None,
            "bell": bell_text if bell_ok else None,
            "head_sha": None, "trace_comment_ids": [c["id"] for c in traces],
        })
    for pr in reader.list_prs():
        # Only alert for PRs with verified trace fields; unverified PRs are
        # not synthetic done events (no false missing/silent alerts).
        if pr.get("verified_done"):
            trace_ids = pr.get("trace_comment_ids")
            if trace_ids is None:
                trace_ids = [pr["comment"]] if pr.get("comment") else []
            events.append({"event_id": f"pr-{pr['number']}", "assigned_s": assigned_s,
                           "ack_s": assigned_s, "last_trace_s": assigned_s,
                           "done": True, "comment": pr.get("comment"),
                           "bell": pr.get("bell"), "head_sha": pr.get("head_sha"),
                           "trace_comment_ids": list(trace_ids)})
    return {"seq": status["seq"], "events": events}


def run_watchdog(reader, now_s, seen=None):
    snap = build_snapshot(reader, now_s)
    status = parse_status(reader.status_body())
    return {"seq": snap["seq"], "assignments": status["assignments"],
            "alerts": scan_snapshot(snap, now_s, seen)}

class PublicApiReader:
    """Real read-only GitHub reader (public API shape; Composio reader swaps in)."""

    def __init__(self, repo="haohuynh463/elementals-fighting-prototype"):
        self.repo = repo
        self._cache = {}

    def _get(self, path):
        if path not in self._cache:
            req = urllib.request.Request(
                f"https://api.github.com/repos/{self.repo}{path}",
                headers={"Accept": "application/vnd.github+json",
                         "User-Agent": "agent-watchdog"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                self._cache[path] = json.load(resp)
        return self._cache[path]

    def status_body(self):
        return self._get("/issues/15")["body"]

    def list_comments(self, issue):
        if not issue:
            return []
        out, page = [], 1
        while True:
            batch = self._get(f"/issues/{issue}/comments?per_page=100&page={page}")
            out += batch
            if len(batch) < 100:
                return out
            page += 1

    def bell(self, branch):
        try:
            import base64
            data = self._get(f"/contents/EVENT.txt?ref={branch}")
            return base64.b64decode(data["content"]).decode()
        except Exception:
            return None

    def list_prs(self):
        return [{"number": p["number"], "head_sha": p["head"]["sha"],
                 "comment": None, "bell": None}
                for p in self._get("/pulls?state=open&per_page=20")]

if __name__ == "__main__":
    import sys
    if "--dry-run" in sys.argv:
        import time
        reader = PublicApiReader()
        out = run_watchdog(reader, time.time())
        print(json.dumps(out, ensure_ascii=False))



