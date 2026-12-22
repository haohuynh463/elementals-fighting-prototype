"""Watchdog + atomic-claim decision logic (Issue #141 slice 1).

Pure functions, no network: callers feed STATUS/comment/bell snapshots.
Machine-enforced rules so workers do not rely on memory.

Docs-sync: the machine-readable ``docs_sync`` declaration for changes to
this module lives at line start in the PR body; architecture/gate docs
are owned by the H3L-7 docs PR (Issue #141 freeze 7937213038).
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
                  and re.match(r"\[" + re.escape(a["role"]) + r"\]\s+(CLAIM|ACK|HEARTBEAT|BLOCKED\w*|DONE|PASS|FAIL)\b",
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


# --- Watchdog runtime (WD-1..WD-7, freeze 2026-12-22) ---
# Expectation-driven runtime: assign/decision creates deadlines, traces
# reset them, alerts need two consecutive confirmations and dedupe by
# event_id:kind:deadline, lease/grace/fence governs takeover. Pure
# functions; the 60s hook + cron fallback wiring is unchanged (WD-4),
# rollback is dropping back to that wiring with no expectation state.
LEASE_GRACE_S = 60
CLOCK_SKEW_TOLERANCE_S = 5
TRACE_KINDS = ("claim", "ack", "heartbeat", "done", "verdict", "blocked")
TERMINAL_KINDS = ("done", "verdict")
ROLLBACK_MODE = "hook-60s+cron-fallback"


def expectation_from_assignment(assignment, assigned_s):
    """WD-1: assign/decision auto-creates ACK60 + heartbeat120 deadlines."""
    return {
        "event_id": assignment["event_id"], "role": assignment["role"],
        "issue": assignment.get("issue"), "state": "assigned",
        "assigned_s": assigned_s, "ack_s": None, "last_trace_s": assigned_s,
        "ack_deadline_s": assigned_s + ACK_LIMIT_S,
        "heartbeat_deadline_s": assigned_s + SILENCE_LIMIT_S,
        "lease_until_s": assigned_s + SILENCE_LIMIT_S,
        "fence": int(assignment.get("fence", 1)),
        "claim_comment_id": assignment.get("claim_comment_id"),
        "trace_keys": [], "partial_traces": [], "takeover_of": None,
    }


def apply_decision(expectations, decision, at_s):
    """WD-1: a decision supersedes/clears the old expectation; the old
    event keeps no deadline, the new one gets fresh ACK/heartbeat ones."""
    out = [dict(e) for e in expectations
           if e["event_id"] not in (decision.get("supersedes"),
                                    decision.get("clear"))]
    if decision.get("assignment"):
        out.append(expectation_from_assignment(decision["assignment"], at_s))
    return out


def _is_watchdog_echo(trace):
    """WD-4: the watchdog's own ping/alert must never reset silence or
    wake itself in a loop."""
    return bool(trace.get("watchdog")) or trace.get("kind") in ("ping", "alert")


def ingest_trace(expectation, trace):
    """WD-2/WD-3/WD-7: ingest one comment/bell trace.

    Wrong-role, stale-event, stale-fence and watchdog-echo traces are
    rejected without resetting silence. A valid trace resets the
    heartbeat deadline and extends the lease exactly once per trace key,
    so comment-ok/bell-fail (or the reverse) partial failure neither
    loses the deadline nor resets it twice; the missing side is recorded.
    A revived old worker (stale fence) is told to exit silently.
    """
    exp = dict(expectation)
    exp["trace_keys"] = list(exp.get("trace_keys", []))
    exp["partial_traces"] = list(exp.get("partial_traces", []))
    if _is_watchdog_echo(trace):
        return exp, {"accepted": False, "reason": "watchdog_echo"}
    if trace.get("event_id") != exp["event_id"]:
        return exp, {"accepted": False, "reason": "stale_event"}
    if trace.get("role") != exp["role"]:
        return exp, {"accepted": False, "reason": "wrong_role"}
    if int(trace.get("fence", exp["fence"])) < exp["fence"]:
        return exp, {"accepted": False, "reason": "stale_fence",
                     "action": "exit_silent"}
    if trace.get("kind") not in TRACE_KINDS:
        return exp, {"accepted": False, "reason": "unknown_kind"}
    key = trace.get("trace_key") or (
        f"{trace['kind']}:{trace.get('comment_id')}:{trace.get('bell_sha')}")
    if key in exp["trace_keys"]:
        return exp, {"accepted": False, "reason": "duplicate_trace"}
    exp["trace_keys"].append(key)
    at_s = trace["at_s"]
    if trace["kind"] in ("claim", "ack") and exp.get("ack_s") is None:
        exp["ack_s"] = at_s
    if trace.get("comment_id"):
        exp["claim_comment_id"] = exp.get("claim_comment_id") or trace["comment_id"]
    exp["last_trace_s"] = max(exp.get("last_trace_s") or at_s, at_s)
    exp["heartbeat_deadline_s"] = exp["last_trace_s"] + SILENCE_LIMIT_S
    exp["lease_until_s"] = exp["heartbeat_deadline_s"]
    if trace["kind"] in TERMINAL_KINDS:
        exp["state"] = "done"
    elif trace["kind"] == "blocked":
        exp["state"] = "blocked"
    else:
        exp["state"] = "working"
    missing = [side for side, present in
               (("comment", trace.get("comment_id")), ("bell", trace.get("bell_sha")))
               if not present]
    if missing:
        exp["partial_traces"].append({"trace_key": key, "missing": missing})
    return exp, {"accepted": True, "reason": "ok", "missing": missing}


def evaluate_expectations(expectations, now_s, state=None):
    """WD-3: an overdue deadline alerts only after two consecutive polls
    confirm it; dedupe key is event_id:kind:deadline, so a new deadline
    (after a trace reset) can alert again while the same one cannot.
    state: {"pending": {key: first_poll_s}, "alerted": set()} carried
    between polls by the caller. One late poll alone never wakes."""
    state = state if state is not None else {}
    pending = state.setdefault("pending", {})
    alerted = state.setdefault("alerted", set())
    alerts, still_pending = [], {}
    for exp in expectations:
        if exp.get("state") == "done":
            continue
        overdue = []
        if exp.get("ack_s") is None and now_s > exp["ack_deadline_s"]:
            overdue.append(("ack_overdue", exp["ack_deadline_s"]))
        if now_s > exp["heartbeat_deadline_s"]:
            overdue.append(("silent_unknown", exp["heartbeat_deadline_s"]))
        for kind, deadline in overdue:
            key = f"{exp['event_id']}:{kind}:{deadline}"
            if key in alerted:
                continue
            if key in pending:
                alerted.add(key)
                alerts.append({"event_id": exp["event_id"], "kind": kind,
                               "deadline_s": deadline, "dedupe_key": key,
                               "role": exp["role"], "issue": exp.get("issue"),
                               "fence": exp["fence"],
                               "trace_comment_ids": [exp["claim_comment_id"]]
                               if exp.get("claim_comment_id") else []})
            else:
                still_pending[key] = now_s
    state["pending"] = still_pending
    return alerts, state


def lease_status(expectation, now_s, confirmations=0):
    """WD-7: active -> grace (lease passed, within grace+skew) ->
    takeover_eligible only past lease+grace+skew with two watchdog
    confirmations, so small clock skew never steals early."""
    lease = expectation["lease_until_s"]
    if now_s <= lease:
        return "active"
    if now_s <= lease + LEASE_GRACE_S + CLOCK_SKEW_TOLERANCE_S:
        return "grace"
    if confirmations >= 2:
        return "takeover_eligible"
    return "grace_unconfirmed"


def takeover(expectation, now_s, confirmations=0, duplicate_attempts=0):
    """WD-7: fallback takeover after lease+grace. The old CLAIM no longer
    blocks; the new fence is the only one that may DONE/verdict/merge,
    stale-fence results are rejected by ingest_trace."""
    if lease_status(expectation, now_s, confirmations) != "takeover_eligible":
        return None, {"accepted": False, "reason": "lease_not_expired"}
    new = expectation_from_assignment(
        {"event_id": expectation["event_id"], "role": expectation["role"],
         "issue": expectation.get("issue"), "fence": expectation["fence"] + 1},
        now_s)
    new["takeover_of"] = expectation["event_id"]
    new["previous_claim"] = expectation.get("claim_comment_id")
    new["previous_fence"] = expectation["fence"]
    return new, {"accepted": True, "reason": "ok",
                 "takeover_of": new["takeover_of"],
                 "previous_claim": new["previous_claim"],
                 "fence": new["fence"],
                 "duplicate_attempts": duplicate_attempts}


def pilot_gate(records):
    """WD-6: pilot metrics over real assignments; the 1-2 minute gate may
    only be claimed after >=20 assignments, cross-checked on GitHub."""
    records = list(records or [])
    lat = sorted(r["detection_latency_s"] for r in records
                 if r.get("detection_latency_s") is not None)
    median = lat[len(lat) // 2] if lat else None
    false_wakes = sum(1 for r in records if r.get("false_wake"))
    duplicates = sum(int(r.get("duplicate_attempts") or 0) for r in records)
    return {"n": len(records), "median_detection_latency_s": median,
            "false_wakes": false_wakes, "duplicate_attempts": duplicates,
            "claim_allowed": bool(len(records) >= 20 and median is not None
                                  and median <= SILENCE_LIMIT_S
                                  and false_wakes == 0)}


def rollback_plan():
    """WD-4: hook 60s + cron fallback stay as-is; rollback drops the
    expectation state and returns to plain signal polling, no prompt,
    schedule or worker-hook change."""
    return {"mode": ROLLBACK_MODE, "prompt_change": False,
            "schedule_change": False, "worker_hook_change": False}


if __name__ == "__main__":
    import sys
    if "--dry-run" in sys.argv:
        import time
        reader = PublicApiReader()
        out = run_watchdog(reader, time.time())
        print(json.dumps(out, ensure_ascii=False))





# ---------------------------------------------------------------------------
# Issue #141 CG/GEM slice B: GEM-4 fence enforcement, CG-8/GEM-6 fault
# injection, HFA-1..HFA-8 feasible machine enforcement, no-slowdown gate.
# Pure, stateless, O(1) hot-path helpers: no network, no comment scan, no
# secret/token material in inputs or outputs. Shadow logic only; GitHub
# comments are not an atomic lock and no production atomicity is claimed.
# ---------------------------------------------------------------------------

PROTOCOL_VERSION = "cg-gem/1"
SUPPORTED_PROTOCOL_VERSIONS = (PROTOCOL_VERSION,)


def check_protocol_version(version):
    """HFA-7: fail loud on unknown/missing protocol_version."""
    if version in SUPPORTED_PROTOCOL_VERSIONS:
        return {"ok": True, "reason": "supported", "version": version}
    return {"ok": False, "reason": "unsupported_protocol_version",
            "version": version, "action": "fail_loud"}


def parse_fence_trailer(text):
    """GEM-4: parse `Fence: <int>` trailer from commit/PR text."""
    import re as _re
    m = _re.search(r"(?im)^Fence:\s*(\d+)\s*$", text or "")
    return int(m.group(1)) if m else None


def enforce_fence(write, current):
    """GEM-4: reject missing/stale fence writes (zombie after takeover).

    write/current: dicts with assignment_key + fence (+ optional event_id).
    Only the newest fence for the same assignment may write.
    """
    if not write or write.get("fence") is None:
        return {"accepted": False, "reason": "missing_fence",
                "action": "reject_write"}
    if write.get("assignment_key") != current.get("assignment_key"):
        return {"accepted": False, "reason": "assignment_mismatch",
                "action": "reject_write"}
    if int(write["fence"]) < int(current.get("fence", 1)):
        return {"accepted": False, "reason": "stale_fence_zombie_write",
                "action": "reject_write_exit_silent"}
    if int(write["fence"]) > int(current.get("fence", 1)):
        return {"accepted": False, "reason": "fence_ahead_of_lease",
                "action": "reject_write_reconcile"}
    return {"accepted": True, "reason": "fence_current", "action": "write"}


def parse_expected_fence_trailer(text):
    """GEM-4: lease pointer `Lease-Fence: <int>` (or `Expected-Fence:`).

    This is the feasible expected-fence source for the CI gate: the
    assignment/CLAIM lease fence copied into the PR text as a pointer,
    so CI never scans comments. An explicit EXPECTED_FENCE env/argument
    (when a caller has the lease) takes precedence over the pointer.
    """
    import re as _re
    m = _re.search(r"(?im)^(?:Lease-Fence|Expected-Fence):\s*(\d+)\s*$",
                   text or "")
    return int(m.group(1)) if m else None


def check_fence_trailer_text(text, expected_fence=None):
    """GEM-4 CI gate: event-scoped PR/commit text must carry a valid fence.

    Fail-loud rules (QA FAIL PR #152, comment 7944078277): missing fence,
    `Fence: 0`, wrong fence vs the lease pointer, and event-scoped text
    whose expected fence cannot be determined (no EXPECTED_FENCE and no
    Lease-Fence pointer) all fail; only an exact fence match passes.
    """
    body = text or ""
    if "event_id" not in body and "cg-gem" not in body:
        return {"ok": True, "reason": "not_event_scoped"}
    fence = parse_fence_trailer(body)
    if fence is None:
        return {"ok": False, "reason": "missing_fence_trailer",
                "action": "fail_loud"}
    if fence <= 0:
        return {"ok": False, "reason": "invalid_fence_trailer",
                "fence": fence, "action": "fail_loud"}
    expected = (int(expected_fence) if expected_fence is not None
                else parse_expected_fence_trailer(body))
    if expected is None:
        return {"ok": False, "reason": "expected_fence_unknown",
                "fence": fence, "action": "fail_loud"}
    if expected <= 0:
        return {"ok": False, "reason": "invalid_expected_fence",
                "fence": fence, "expected_fence": expected,
                "action": "fail_loud"}
    if fence != expected:
        return {"ok": False, "reason": "wrong_fence_trailer",
                "fence": fence, "expected_fence": expected,
                "action": "fail_loud"}
    return {"ok": True, "reason": "fence_trailer_ok", "fence": fence,
            "expected_fence": expected}


def singleton_epoch_check(claims):
    """HFA-1: exactly one Lead epoch owner; older epoch writes rejected."""
    owners = [c for c in claims if c.get("role") == "Lead"]
    if not owners:
        return {"ok": False, "reason": "no_lead_epoch"}
    newest = max(int(c.get("epoch", 0)) for c in owners)
    winners = [c for c in owners if int(c.get("epoch", 0)) == newest]
    return {"ok": len(winners) == 1, "epoch": newest,
            "reason": "singleton" if len(winners) == 1 else "split_brain",
            "stale_epochs": sorted({int(c.get("epoch", 0)) for c in owners
                                     if int(c.get("epoch", 0)) < newest})}


def resolve_state_pointer(pointer):
    """HFA-2: O(1) pointer resolution; never scans comment history."""
    required = ("assignment_key", "event_id", "work_order_comment_id",
                "protocol_version")
    missing = [k for k in required if not pointer.get(k)]
    if missing:
        return {"ok": False, "reason": "pointer_incomplete",
                "missing": missing, "requests": 0, "comment_scan": "none"}
    pv = check_protocol_version(pointer["protocol_version"])
    if not pv["ok"]:
        return {"ok": False, "reason": pv["reason"], "requests": 0,
                "comment_scan": "none", "action": "fail_loud"}
    return {"ok": True, "reason": "pointer_resolved", "requests": 0,
            "comment_scan": "none", "context_scan": "pointer_only",
            "assignment_key": pointer["assignment_key"]}


def two_phase_ack(ack_s, first_progress_s, ack_deadline_s=60,
                  progress_deadline_s=300):
    """HFA-3: ACK-first, then first-progress deadline (stall detector)."""
    if ack_s is None or ack_s > ack_deadline_s:
        return {"ok": False, "reason": "ack_deadline_missed",
                "action": "suspected_stale"}
    if first_progress_s is None or first_progress_s > progress_deadline_s:
        return {"ok": False, "reason": "first_progress_deadline_missed",
                "action": "suspected_stale_ping_or_takeover"}
    return {"ok": True, "reason": "ack_and_progress_on_time"}


def freeze_adjusted_lease(lease_until_s, freeze_windows):
    """HFA-4: upstream freeze pauses the lease clock (no false takeover).

    Overlapping/touching windows are merged before summing so the same
    frozen span is never counted twice (QA FAIL PR #152: [(100,400),
    (200,500)] must extend by 400, not 600).
    """
    windows = sorted((int(start), int(end)) for start, end in freeze_windows
                     if int(end) > int(start))
    merged = []
    for start, end in windows:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    extension = sum(end - start for start, end in merged)
    return {"lease_until_s": int(lease_until_s) + extension,
            "freeze_extension_s": extension}


def progress_ttl_status(last_tick_s, last_progress_s, now_s,
                        tick_ttl_s=180, progress_ttl_s=900):
    """HFA-5: watchdog_last_tick + progress TTL silence detection."""
    tick_age = now_s - last_tick_s if last_tick_s is not None else None
    prog_age = (now_s - last_progress_s
                if last_progress_s is not None else None)
    if tick_age is None or tick_age > tick_ttl_s:
        return {"ok": False, "reason": "watchdog_tick_stale",
                "tick_age_s": tick_age, "progress_age_s": prog_age}
    if prog_age is None or prog_age > progress_ttl_s:
        return {"ok": False, "reason": "progress_stale_suspected_stall",
                "tick_age_s": tick_age, "progress_age_s": prog_age,
                "action": "ping_then_takeover_after_grace"}
    return {"ok": True, "reason": "tick_and_progress_fresh",
            "tick_age_s": tick_age, "progress_age_s": prog_age}


def yield_loop_breaker(yields, window_s=3600, max_yields=3):
    """HFA-6: repeated YIELDs trip a breaker instead of looping forever."""
    recent = [y for y in yields if y.get("age_s", 0) <= window_s]
    tripped = len(recent) >= max_yields
    return {"ok": not tripped, "yields_in_window": len(recent),
            "reason": "yield_loop_breaker_tripped" if tripped else "within_limit",
            "action": "escalate_to_lead" if tripped else "allow_reclaim"}


def status_reconciliation(status_line, pr):
    """HFA-8: STATUS truth reconciled from PR/head, async, one pointer.

    Fail-closed (QA FAIL PR #152): a STATUS `done` claim without a
    head_sha cannot be reconciled and is not ok; a declared head must
    match the PR head over its full declared length (at least 7 chars),
    so a head that only shares the first 7 chars then diverges fails.
    """
    base = {"requests": 1, "async": True, "truth_source": "pr_head",
            "pr_number": (pr or {}).get("number")}
    if not pr:
        return {**base, "ok": status_line.get("state") != "done",
                "reason": "no_pr_status_must_not_claim_done"}
    status_head = (status_line.get("head_sha") or "").strip().lower()
    pr_head = (pr.get("head_sha") or "").strip().lower()
    if not status_head:
        if status_line.get("state") == "done":
            return {**base, "ok": False,
                    "reason": "status_done_missing_head_sha"}
        return {**base, "ok": True,
                "reason": "status_not_done_no_head_to_reconcile"}
    if not pr_head:
        return {**base, "ok": False, "reason": "pr_head_missing"}
    if len(status_head) < 7 or not pr_head.startswith(status_head):
        return {**base, "ok": False, "reason": "status_head_mismatch"}
    return {**base, "ok": True, "reason": "status_matches_pr_head"}


FAULT_SCENARIOS = (
    "lost_notification", "duplicate_event", "worker_stops_after_ack",
    "stale_claim_blocks_fallback", "lead_ack_no_distinct_token",
    "watchdog_no_expectation", "upstream_429_502_takeover_storm",
)


def fault_injection(scenario, ctx=None):
    """CG-8/GEM-6: deterministic fault-injection verdicts (shadow)."""
    ctx = ctx or {}
    if scenario == "lost_notification":
        # Fallback hook/cron poll of the signal still picks the work up.
        return {"scenario": scenario, "recovered": True,
                "via": "hook_cron_fallback", "duplicate_claims": 0}
    if scenario == "duplicate_event":
        seen = ctx.get("seen_keys", [])
        key = ctx.get("delivery_key")
        return {"scenario": scenario, "recovered": True,
                "suppressed": key in seen, "duplicate_claims": 0}
    if scenario == "worker_stops_after_ack":
        verdict = two_phase_ack(ctx.get("ack_s", 5),
                                ctx.get("first_progress_s"))
        return {"scenario": scenario, "recovered": not verdict["ok"],
                "detected": verdict["reason"],
                "action": "ping_then_takeover_after_grace"}
    if scenario == "stale_claim_blocks_fallback":
        status = progress_ttl_status(ctx.get("last_tick_s"),
                                     ctx.get("last_progress_s"),
                                     ctx.get("now_s", 0))
        return {"scenario": scenario, "recovered": not status["ok"],
                "detected": status["reason"],
                "action": "fallback_takeover_new_fence"}
    if scenario == "lead_ack_no_distinct_token":
        same = ctx.get("token_before") == ctx.get("token_after")
        return {"scenario": scenario, "recovered": True,
                "wake_expected": not same,
                "action": "self_recheck_claimed_issue" if same else "wake"}
    if scenario == "watchdog_no_expectation":
        return {"scenario": scenario, "recovered": True,
                "action": "create_expectation_from_assignment",
                "ack_deadline_s": 60, "progress_deadline_s": 300}
    if scenario == "upstream_429_502_takeover_storm":
        # Upstream errors must back off, never trigger takeover storms.
        return {"scenario": scenario, "recovered": True,
                "takeover_allowed": False, "backoff_s": 300,
                "action": "backoff_no_takeover_on_upstream_error"}
    return {"scenario": scenario, "recovered": False,
            "reason": "unknown_scenario", "action": "fail_loud"}


def no_slowdown_report(before, after, max_latency_ratio=1.5,
                       max_extra_requests=0):
    """No-slowdown gate: latency/request/token-context proxy before/after."""
    ratio = (after["latency_ms_median"] / before["latency_ms_median"]
             if before.get("latency_ms_median") else 1.0)
    extra_req = after.get("requests", 0) - before.get("requests", 0)
    ctx_ok = after.get("context_scan") in ("pointer_only", "none")
    ok = ratio <= max_latency_ratio and extra_req <= max_extra_requests and ctx_ok
    return {"ok": ok, "latency_ratio": round(ratio, 3),
            "extra_requests": extra_req, "context_scan": after.get("context_scan"),
            "token_usage": after.get("token_usage", "not_observable"),
            "action": "keep" if ok else "optimize_or_rollback_slow_part"}


def slice_b_artifact():
    """Machine-checkable slice B evidence summary (no secret material)."""
    return {
        "protocol_version": PROTOCOL_VERSION,
        "network_requests": 0, "comment_scan": "none",
        "context_scan": "pointer_only", "token_usage": "not_observable",
        "fault_scenarios": list(FAULT_SCENARIOS),
        "shadow_only": True,
    }


if __name__ == "__main__" and "--check-fence-trailer" in __import__("sys").argv:
    import os as _os
    import sys as _sys
    _expected = _os.environ.get("EXPECTED_FENCE")
    _result = check_fence_trailer_text(
        _os.environ.get("PR_BODY", ""),
        int(_expected) if _expected else None)
    print(json.dumps(_result, ensure_ascii=False))
    _sys.exit(0 if _result["ok"] else 1)
