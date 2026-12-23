#!/usr/bin/env python3
"""Worker CLAIM/DONE/BLOCKED + event-bell helper (Issues #75/#141).

Single enforced path for worker lifecycle reports, parameterized by
--role (v1.2.1): each role signs with its own canonical marker (content
signs [Character/Content], not the legacy [Dev-Content]), rings only its own
bell branch (EVENT.txt on agent-events-<role>) and keeps its own state
file. Default role is platform for backward compatibility.
  read comments -> dedupe by event_id -> post comment -> ring bell
  -> verify comment + bell -> log.

GitHub access goes only through the confirmed Composio MCP helper;
no secret is embedded, read, or logged. State/log live next to this file
(override with --state-dir, e.g. for mock tests).
"""
import argparse, base64, fcntl, json, os, subprocess, sys, tempfile, time, uuid
from datetime import datetime, timezone, timedelta

VERSION = "1.2.1"
RECENT_WINDOW = 30  # comments; dedupe reads only the tail (HP-1, Issue #141)
PAGE_SIZE = 5       # small pages avoid Composio data_preview truncation
OWNER, REPO = "haohuynh463", "elementals-fighting-prototype"
ROLES = {  # role -> comment signature; bell branch is agent-events-<role>
    "gameplay": "Dev-Gameplay",
    "presentation": "Dev-Presentation",
    "platform": "Dev-Platform",
    "qa": "QA",
    "content": "Character/Content",
}
DEFAULT_ROLE = "platform"
# Legacy signatures recognized ONLY when deduping existing comments, so a
# pre-v1.2.1 [Dev-Content] CLAIM/DONE still blocks a duplicate post.
# Posting with a legacy marker is rejected fail-closed (canonical marker
# is [Character/Content] per prompt/STATUS, Issue #141).
LEGACY_SIGNATURES = {"content": ("Dev-Content",)}
CLIENT = os.path.expanduser("~/workspace/custom-connectors/custom.composio/bin/client.py")
ACTIONS = {  # action -> (comment marker, bell event)
    "claim": ("CLAIM", "claim"),
    "done": ("DONE", "done"),
    "blocked": ("BLOCKED", "blocked"),
    "needs-help": ("NEEDS_HELP", "needs-help"),
    "pr": ("PR", "pr"),
}
VN = timezone(timedelta(hours=7))

def now_vn():
    return datetime.now(VN).isoformat(timespec="seconds")

class HelperError(Exception):
    pass

# ---------- backends ----------
class ComposioBackend:
    """Real GitHub via Composio MCP helper subprocess."""
    def __init__(self, bell_branch):
        self.requests = 0
        self.bell_branch = bell_branch
    def _call(self, tools):
        self.requests += len(tools)
        payload = {"tools": tools, "sync_response_to_workbench": False}
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(payload, f); path = f.name
        try:
            out = subprocess.run(
                [sys.executable, CLIENT, "call-tool", "--name",
                 "COMPOSIO_MULTI_EXECUTE_TOOL", "--arguments-file", path],
                capture_output=True, text=True, timeout=120)
        finally:
            os.unlink(path)
        if out.returncode != 0:
            raise HelperError(f"composio client exit {out.returncode}: {out.stderr[:300]}")
        inner = json.loads(json.loads(out.stdout)["content"][0]["text"])
        results = []
        for r in inner["data"]["results"]:
            resp = r["response"]
            if not resp.get("successful"):
                raise HelperError(f"{r['tool_slug']} failed: {resp.get('error')}")
            if resp.get("data") is None and resp.get("data_preview") is not None:
                raise HelperError(f"{r['tool_slug']} returned truncated data_preview; "
                                  "refusing to dedupe/verify on partial data")
            results.append(resp.get("data"))
        return results

    def list_recent_comments(self, issue, window=RECENT_WINDOW):
        # HP-1 (Issue #141): never scan the whole thread. One request for
        # the comment count, then only the tail pages covering `window`
        # comments: O(window/PAGE_SIZE) requests, constant in thread size.
        # Truncation (data_preview) or API error raises in _call, so the
        # caller fails closed and posts nothing.
        (info,) = self._call([{"tool_slug": "GITHUB_GET_AN_ISSUE", "arguments": {
            "owner": OWNER, "repo": REPO, "issue_number": issue}}])
        total = int(info.get("comments") or 0)
        if total == 0:
            return []
        last_page = (total + PAGE_SIZE - 1) // PAGE_SIZE
        first_page = max(1, last_page - (window + PAGE_SIZE - 1) // PAGE_SIZE + 1)
        comments = []
        for page in range(first_page, last_page + 1):
            (data,) = self._call([{"tool_slug": "GITHUB_LIST_ISSUE_COMMENTS", "arguments": {
                "owner": OWNER, "repo": REPO, "issue_number": issue,
                "per_page": PAGE_SIZE, "page": page}}])
            batch = data.get("comments") or [] if isinstance(data, dict) else data or []
            comments.extend(batch)
        return comments[-window:]

    def get_comment(self, issue, comment_id):
        (data,) = self._call([{"tool_slug": "GITHUB_GET_AN_ISSUE_COMMENT", "arguments": {
            "owner": OWNER, "repo": REPO, "comment_id": comment_id}}])
        return data

    def post_comment(self, issue, body):
        (data,) = self._call([{"tool_slug": "GITHUB_CREATE_AN_ISSUE_COMMENT", "arguments": {
            "owner": OWNER, "repo": REPO, "issue_number": issue, "body": body}}])
        return {"id": data["id"], "created_at": data.get("created_at"),
                "html_url": data.get("html_url")}

    def get_bell(self):
        branch, content = self._call([
            {"tool_slug": "GITHUB_GET_A_BRANCH", "arguments": {
                "owner": OWNER, "repo": REPO, "branch": self.bell_branch}},
            {"tool_slug": "GITHUB_GET_REPOSITORY_CONTENT", "arguments": {
                "owner": OWNER, "repo": REPO, "path": "EVENT.txt", "ref": self.bell_branch}}])
        c = content.get("content", content) if isinstance(content, dict) else {}
        text = base64.b64decode(c.get("content") or "").decode()
        commit = branch.get("commit") or {}
        return {"text": text, "file_sha": c.get("sha"), "head_sha": commit.get("sha"),
                "head_message": ((commit.get("commit") or {}).get("message") or "").strip(),
                "head_time": (((commit.get("commit") or {}).get("committer") or {}).get("date"))}

    def ring_bell(self, text, message, file_sha):
        (data,) = self._call([{"tool_slug": "GITHUB_CREATE_OR_UPDATE_FILE_CONTENTS", "arguments": {
            "owner": OWNER, "repo": REPO, "path": "EVENT.txt", "message": message,
            "content": text, "branch": self.bell_branch, "sha": file_sha}}])
        commit = (data or {}).get("commit") or {}
        return {"sha": commit.get("sha"), "time": ((commit.get("committer") or {}).get("date"))}

class MockBackend:
    """File-backed fake GitHub for dry tests / failure injection. No network."""
    def __init__(self, state_dir, bell_branch, fail_bell_once=False):
        self.requests = 0
        self.bell_branch = bell_branch
        self.path = os.path.join(state_dir, "mock-github.json")
        self.fail_bell_once = fail_bell_once
        if not os.path.exists(self.path):
            self._save({"comments": [], "bell_text": "", "bell_sha": "mock0",
                        "bell_message": "", "next_id": 9000000001, "bell_calls": 0,
                        "bells": {}})
    def _bell(self, d):
        bells = d.setdefault("bells", {})
        if self.bell_branch not in bells:
            legacy = self.bell_branch == "agent-events-platform"
            bells[self.bell_branch] = {
                "text": d.get("bell_text", "") if legacy else "",
                "sha": d.get("bell_sha", "mock0") if legacy else "mock0",
                "message": d.get("bell_message", "") if legacy else "",
                "calls": d.get("bell_calls", 0) if legacy else 0}
        return bells[self.bell_branch]
    def _sync_legacy(self, d):
        b = d.get("bells", {}).get("agent-events-platform")
        if b:
            d["bell_text"], d["bell_sha"] = b["text"], b["sha"]
            d["bell_message"], d["bell_calls"] = b["message"], b["calls"]
    def _load(self):
        return json.load(open(self.path))
    def _save(self, d):
        json.dump(d, open(self.path, "w"), indent=1)
    def list_recent_comments(self, issue, window=RECENT_WINDOW):
        self.requests += 1 + (min(window, len(self._load()["comments"])) + PAGE_SIZE - 1) // PAGE_SIZE
        return [c for c in self._load()["comments"] if c["issue"] == issue][-window:]
    def get_comment(self, issue, comment_id):
        self.requests += 1
        for c in self._load()["comments"]:
            if c["id"] == comment_id:
                return c
        raise HelperError(f"comment {comment_id} not found")
    def post_comment(self, issue, body):
        self.requests += 1
        d = self._load(); cid = d["next_id"]; d["next_id"] += 1
        c = {"id": cid, "issue": issue, "body": body, "created_at": now_vn(),
             "html_url": f"mock://issue/{issue}#comment-{cid}"}
        d["comments"].append(c); self._save(d)
        return {"id": cid, "created_at": c["created_at"], "html_url": c["html_url"]}
    def get_bell(self):
        self.requests += 2
        d = self._load(); b = self._bell(d); self._sync_legacy(d); self._save(d)
        return {"text": b["text"], "file_sha": "mockfile", "head_sha": b["sha"],
                "head_message": b["message"], "head_time": now_vn()}
    def ring_bell(self, text, message, file_sha):
        self.requests += 1
        d = self._load(); b = self._bell(d); b["calls"] += 1
        if self.fail_bell_once and b["calls"] == 1:
            self._sync_legacy(d); self._save(d)
            raise HelperError("mock injected bell failure")
        b["text"] = text; b["message"] = message
        b["sha"] = f"mock{b['calls']:04d}"
        self._sync_legacy(d); self._save(d)
        return {"sha": b["sha"], "time": now_vn()}

# ---------- state / log ----------
class Store:
    def __init__(self, state_dir, role=DEFAULT_ROLE):
        os.makedirs(state_dir, exist_ok=True)
        self.dir = state_dir
        self.role = role
        # Platform keeps the legacy filenames (v1.1.0 state stays valid);
        # every other role gets its own state/log/lock (RP-1/RP-3).
        suffix = "" if role == DEFAULT_ROLE else f"-{role}"
        self.state_path = os.path.join(state_dir, f"state{suffix}.json")
        self.log_path = os.path.join(state_dir, f"log{suffix}.jsonl")
        self.lock_path = os.path.join(state_dir, f".lock{suffix}")
    def load_state(self):
        if os.path.exists(self.state_path):
            return json.load(open(self.state_path))
        return {"records": {}}
    def save_state(self, state):
        tmp = self.state_path + ".tmp"
        json.dump(state, open(tmp, "w"), indent=1, ensure_ascii=False)
        os.replace(tmp, self.state_path)
    def log(self, entry):
        entry = {"ts": now_vn(), **entry}
        with open(self.log_path, "a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

def parse_bell(text):
    out = {}
    for line in (text or "").splitlines():
        if "=" in line:
            k, v = line.split("=", 1); out[k.strip()] = v.strip()
    return out

MARKER_ALIASES = {"NEEDS_HELP": ("NEEDS_HELP", "NEEDS-HELP"),
                  "BLOCKED": ("BLOCKED", "BLOCKED_CONFIRMATION",
                              "BLOCKED_SYSTEM")}

def find_existing(comments, marker, event_id, signature="Dev-Platform", aliases=()):
    # Recognize marker variants from parallel runs of the SAME role
    # (Issue #75 lesson: "[Dev-Platform] CLAIM ..." vs
    # "[CLAIM] [Dev-Platform] ..." must dedupe). No bare "[CLAIM]"
    # variant: another role's claim must never be adopted as ours.
    variants = []
    for m in MARKER_ALIASES.get(marker, (marker,)):
        for sig in (signature, *aliases):
            variants += [f"[{sig}] {m}", f"[{m}] [{sig}]"]
    hits = [c for c in comments
            if any(v in (c.get("body") or "") for v in variants)
            and event_id in (c.get("body") or "")]
    return sorted(hits, key=lambda c: c["id"])  # smaller-id-wins

def ping_decision(expectation, ping):
    """Pure ACK-expectation dedupe (Issue #141 fault-injection FI-1..FI-3).

    Canonical primitive for Lead/watchdog: decides whether an incoming
    assign/ping/amendment/stale-STATUS signal may (re-)arm an ACK ping.
    No I/O; the caller owns persistence. Returns (decision, reason) with
    decision in {"send", "duplicate", "already-acked", "already-done",
    "stale-ignored"}. Only "send" may ping/re-arm.
    expectation: {"event_id", "work_key", "state":
                  assigned|claimed|done|blocked,
                  "pings": [{"kind", "deadline"}, ...]} or None.
    ping: {"event_id", "work_key", "kind", "deadline",
           "source": assign|ping|amendment|stale-status}.
    """
    if expectation is None:
        if ping.get("source") == "stale-status":
            return "stale-ignored", "stale STATUS never creates an expectation"
        return "send", "first signal for this work_key/event"
    same_work = bool(ping.get("work_key")) and \
        ping["work_key"] == expectation.get("work_key")
    same_event = ping.get("event_id") == expectation.get("event_id")
    if not (same_work or same_event):
        return "send", "different work_key and event_id"
    if ping.get("source") == "stale-status":
        return "stale-ignored", "stale STATUS never deletes/re-arms expectation"
    state = expectation.get("state")
    if state == "done":
        return "already-done", "amendment/ping after DONE does not re-arm ACK"
    if state in ("claimed", "blocked"):
        return "already-acked", f"state={state}; ping/amendment does not re-arm ACK"
    if ping.get("source") == "assign" and same_work:
        return "duplicate", "duplicate assign for same work_key"
    for sent in expectation.get("pings") or []:
        if sent.get("kind") == ping.get("kind") and \
                sent.get("deadline") == ping.get("deadline"):
            return "duplicate", "ping already sent for event/kind/deadline"
    return "send", "first ping for event/kind/deadline"

def run(args):
    role = getattr(args, "role", None) or DEFAULT_ROLE
    if role not in ROLES:  # fail closed: unknown role posts/rings nothing
        raise HelperError(f"unknown role {role!r}; expected one of {sorted(ROLES)}")
    signature = ROLES[role]
    bell_branch = f"agent-events-{role}"
    marker, bell_event = ACTIONS[args.action]
    log_id = uuid.uuid4().hex[:12]
    store = Store(args.state_dir, role)
    key = f"{args.event_id}:{args.action}"
    bell_message = f"agent-event {role} {bell_event} issue-{args.issue}"
    result = {"helper_version": VERSION, "helper_log_id": log_id, "action": args.action,
              "role": role, "signature": signature,
              "issue": args.issue, "event_id": args.event_id, "wake_source": args.wake_source,
              "bell_branch": bell_branch, "bell_message_expected": bell_message,
              "duplicate": False, "dry_run": args.dry_run, "mock": args.mock}

    if args.dry_run:
        result.update(status="dry-run",
                      plan=[f"list recent {RECENT_WINDOW} comments issue #{args.issue} (tail window, HP-1)",
                            f"dedupe marker '[{signature}] {marker}' + event_id",
                            "post comment (skip if exists)",
                            f"ring bell {bell_branch} EVENT.txt event={bell_event} "
                            f"message '{bell_message}'",
                            "verify comment id + bell head/message", "append log"])
        store.log({**result, "step": "dry-run"})
        print(json.dumps(result, ensure_ascii=False, indent=1)); return 0

    body = open(args.body_file).read().strip() if args.body_file else (args.body or "")
    if f"[{signature}] {marker}" not in body or args.event_id not in body:
        raise HelperError(f"body must contain '[{signature}] {marker}' and event_id {args.event_id}")
    for legacy in LEGACY_SIGNATURES.get(role, ()):
        if f"[{legacy}] {marker}" in body:
            raise HelperError(f"legacy marker [{legacy}] is dedupe-only; "
                              f"canonical marker is [{signature}] {marker}; "
                              "refusing to post/ring")
    for other_role, other_sig in ROLES.items():
        other_sigs = (other_sig, *LEGACY_SIGNATURES.get(other_role, ()))
        if other_role != role and any(f"[{os_}] {marker}" in body
                                      for os_ in other_sigs):
            raise HelperError(f"marker/role mismatch: body signed [{other_sig}] "
                              f"but --role is {role}; refusing to post/ring")

    backend = (MockBackend(args.state_dir, bell_branch, args.mock_fail_bell_once)
               if args.mock else ComposioBackend(bell_branch))
    phases = {}
    def phase(name, fn):
        t0, r0 = time.monotonic(), backend.requests
        out = fn()
        phases[name] = {"ms": round((time.monotonic() - t0) * 1000),
                        "requests": backend.requests - r0}
        result["phases"] = phases
        return out

    # Serialize concurrent runs: loser waits, then sees winner's state/comment.
    lock_f = open(store.lock_path, "w")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX)
        state = store.load_state()
        rec = state["records"].get(key, {})
        for _k in (key, f"{args.event_id}:claim"):
            _r = state["records"].get(_k, {})
            if _r.get("role") and _r["role"] != role:
                raise HelperError(f"state/role mismatch: record {_k} belongs to "
                                  f"role {_r['role']}, not {role}; refusing to post/ring")

        if args.action == "done" and not args.allow_bootstrap:
            claim = state["records"].get(f"{args.event_id}:claim", {})
            if claim.get("status") != "complete" or not claim.get("bell_sha"):
                store.log({**result, "step": "done-precheck", "status": "blocked",
                           "reason": "missing complete claim record / bell_claim evidence"})
                print(json.dumps({**result, "status": "blocked-precheck",
                                  "reason": "DONE blocked: no complete claim+bell_claim in state; "
                                            "use --allow-bootstrap with reason only if claim predates helper"},
                                 ensure_ascii=False, indent=1))
                return 3
            result["bell_claim_sha"] = claim["bell_sha"]
            result["claim_comment_id"] = claim.get("comment_id")

        # 1) comment (idempotent). HP-1: dedupe reads only the tail
        # window; an older duplicate outside the window is still caught
        # by (a) local state comment_id and (b) the bell EVENT.txt check
        # below. Truncation/API error raises before any post (fail-closed).
        comments = phase("dedupe", lambda: backend.list_recent_comments(args.issue))
        bell_pre = phase("bell_precheck", backend.get_bell)
        cur_pre = parse_bell(bell_pre["text"])
        if cur_pre.get("event_id") == args.event_id and cur_pre.get("role") \
                and cur_pre["role"] != role:
            raise HelperError(f"bell/role mismatch: {bell_branch} EVENT.txt role="
                              f"{cur_pre['role']} for this event_id, not {role}; "
                              "refusing to post/ring")
        if args.action == "claim" and cur_pre.get("event") == "done" \
                and cur_pre.get("issue") == str(args.issue) \
                and cur_pre.get("event_id") == args.event_id:
            result.update(status="already-done", duplicate=True,
                          reason="bell EVENT.txt already done for this event_id; "
                                 "no claim comment/bell posted")
            store.log({**result, "step": "claim-after-done-bell-blocked"})
            print(json.dumps(result, ensure_ascii=False, indent=1)); return 0
        if (cur_pre.get("event") == bell_event and cur_pre.get("issue") == str(args.issue)
                and cur_pre.get("event_id") == args.event_id
                and not find_existing(comments, marker, args.event_id, signature, LEGACY_SIGNATURES.get(role, ()))
                and not rec.get("comment_id")):
            # Bell already rung for this milestone but the comment is
            # outside the tail window and unknown to local state: posting
            # again could duplicate. Fail closed (HP-2 negative case).
            result.update(status="blocked-outside-window", duplicate=True,
                          reason="bell already at this milestone; comment outside "
                                 "recent window and no local state; refusing to post")
            store.log({**result, "step": "outside-window-fail-closed"})
            print(json.dumps(result, ensure_ascii=False, indent=1)); return 5
        if args.action == "claim":
            done_hits = find_existing(comments, "DONE", args.event_id, signature, LEGACY_SIGNATURES.get(role, ()))
            if done_hits:
                # Never claim (or ring a claim bell over the done bell)
                # after DONE exists for this event_id.
                result.update(status="already-done", duplicate=True,
                              done_comment_id=done_hits[0]["id"],
                              reason="DONE already exists for this event_id; "
                                     "no claim comment/bell posted")
                store.log({**result, "step": "claim-after-done-blocked"})
                print(json.dumps(result, ensure_ascii=False, indent=1))
                return 0
        hits = find_existing(comments, marker, args.event_id, signature, LEGACY_SIGNATURES.get(role, ()))
        if hits:
            winner = hits[0]
            result.update(duplicate=True, duplicate_attempts=len(hits) - 1,
                          comment_id=winner["id"], comment_time=winner.get("created_at"),
                          comment_url=winner.get("html_url"), comment_source="existing")
            store.log({**result, "step": "comment-dedupe",
                       "all_matching_ids": [h["id"] for h in hits]})
        elif rec.get("comment_id"):
            result.update(comment_id=rec["comment_id"], comment_time=rec.get("comment_time"),
                          comment_url=rec.get("comment_url"), comment_source="state")
        else:
            posted = phase("post", lambda: backend.post_comment(args.issue, body))
            result.update(comment_id=posted["id"], comment_time=posted["created_at"],
                          comment_url=posted["html_url"], comment_source="posted")
            rec = {**rec, "comment_id": posted["id"], "comment_time": posted["created_at"],
                   "comment_url": posted["html_url"], "status": "comment-posted",
                   "role": role}
            state["records"][key] = rec; store.save_state(state)  # partial state before bell
            store.log({**result, "step": "comment-posted"})

        # 2) bell (idempotent; repairs comment-without-bell on rerun)
        bell = bell_pre
        cur = parse_bell(bell["text"])
        if (cur.get("event") == bell_event and cur.get("issue") == str(args.issue)
                and cur.get("event_id") == args.event_id
                and cur.get("role") == role
                and bell["head_message"] == bell_message):
            result.update(bell_sha=bell["head_sha"], bell_time=bell["head_time"],
                          bell_source="existing")
        else:
            text = (f"role={role}\nevent={bell_event}\nissue={args.issue}\n"
                    f"event_id={args.event_id}\nat={now_vn()}\n")
            try:
                rung = phase("bell", lambda: backend.ring_bell(text, bell_message, bell["file_sha"]))
            except Exception as e:
                rec = {**state["records"].get(key, {}), "comment_id": result["comment_id"],
                       "status": "bell-pending", "last_error": str(e)[:300], "role": role}
                state["records"][key] = rec; store.save_state(state)
                store.log({**result, "step": "bell-failed", "error": str(e)[:300]})
                print(json.dumps({**result, "status": "bell-pending", "error": str(e)[:300],
                                  "recovery": "rerun same command; comment will not duplicate"},
                                 ensure_ascii=False, indent=1))
                return 4
            result.update(bell_sha=rung["sha"], bell_time=rung["time"], bell_source="rung")
            store.log({**result, "step": "bell-rung"})

        # 3) verify both sides: single-comment fetch by id (HP-1), not a
        # thread scan; bell re-read.
        verified = phase("verify_comment",
                         lambda: backend.get_comment(args.issue, result["comment_id"]))
        assert verified and verified.get("id") == result["comment_id"], "comment verify failed"
        bell = phase("verify_bell", backend.get_bell); cur = parse_bell(bell["text"])
        assert cur.get("event") == bell_event and cur.get("event_id") == args.event_id \
            and cur.get("role") == role, f"bell verify failed: {cur}"
        assert bell["head_message"] == bell_message, f"bell message mismatch: {bell['head_message']}"
        result.update(bell_sha=bell["head_sha"], bell_time=bell["head_time"], status="complete")

        state["records"][key] = {**state["records"].get(key, {}),
                                 "comment_id": result["comment_id"],
                                 "comment_time": result.get("comment_time"),
                                 "comment_url": result.get("comment_url"),
                                 "bell_sha": result["bell_sha"], "bell_time": result["bell_time"],
                                 "status": "complete", "helper_log_id": log_id, "role": role}
        store.save_state(state)
        store.log({**result, "step": "complete"})
        print(json.dumps(result, ensure_ascii=False, indent=1)); return 0
    finally:
        fcntl.flock(lock_f, fcntl.LOCK_UN); lock_f.close()

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=sorted(ACTIONS))
    p.add_argument("--issue", type=int, required=True)
    p.add_argument("--event-id", required=True)
    p.add_argument("--body-file"); p.add_argument("--body")
    p.add_argument("--role", default=DEFAULT_ROLE,
                   help="worker role: gameplay|presentation|platform|qa|content "
                        "(default platform, v1.1.0 compatible)")
    p.add_argument("--wake-source", default="manual")
    p.add_argument("--state-dir", default=os.path.dirname(os.path.abspath(__file__)))
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--mock", action="store_true", help="file-backed fake GitHub, no network")
    p.add_argument("--mock-fail-bell-once", action="store_true")
    p.add_argument("--allow-bootstrap", action="store_true",
                   help="done only: claim predates helper (logged)")
    args = p.parse_args()
    try:
        return run(args)
    except HelperError as e:
        print(json.dumps({"status": "error", "error": str(e)}, ensure_ascii=False)); return 2

if __name__ == "__main__":
    sys.exit(main())
