#!/usr/bin/env python3
"""Dev-Platform CLAIM/DONE/BLOCKED + event-bell helper (Issue #75 pilot,
canonical source in repo since Issue #141 helper-pagination fix).

Single enforced path for worker lifecycle reports:
  read comments -> dedupe by event_id -> post comment -> ring bell
  (EVENT.txt on agent-events-platform) -> verify comment + bell -> log.

GitHub access goes only through the confirmed Composio MCP helper;
no secret is embedded, read, or logged. State/log live next to this file
(override with --state-dir, e.g. for mock tests).
"""
import argparse, base64, fcntl, json, os, subprocess, sys, tempfile, time, uuid
from datetime import datetime, timezone, timedelta

VERSION = "1.1.0"
OWNER, REPO = "haohuynh463", "elementals-fighting-prototype"
ROLE, BELL_BRANCH = "platform", "agent-events-platform"
CLIENT = os.path.expanduser("~/workspace/custom-connectors/custom.composio/bin/client.py")
ACTIONS = {  # action -> (comment marker, bell event)
    "claim": ("CLAIM", "claim"),
    "done": ("DONE", "done"),
    "blocked": ("BLOCKED", "blocked"),
    "needs-help": ("NEEDS_HELP", "needs-help"),
    "pr": ("PR", "pr"),
}
VN = timezone(timedelta(hours=7))
# HP-1 (Issue #141): dedupe never scans the whole thread from page 1.
# It reads a bounded `since` window: at most DEDUPE_MAX_PAGES pages of
# DEDUPE_PER_PAGE comments, independent of total thread length. Verify
# reads the single comment by id. Local state records are checked first,
# so a duplicate older than the window is still blocked on any machine
# that already recorded it (see README for the residual limit).
DEDUPE_WINDOW_HOURS = 6
DEDUPE_PER_PAGE = 20
DEDUPE_MAX_PAGES = 10

def now_vn():
    return datetime.now(VN).isoformat(timespec="seconds")

class HelperError(Exception):
    pass

# ---------- backends ----------
class ComposioBackend:
    """Real GitHub via Composio MCP helper subprocess."""
    def __init__(self):
        self.request_count = 0
    def _call(self, tools):
        self.request_count += len(tools)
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

    def list_comments_since(self, issue, since_iso, per_page=DEDUPE_PER_PAGE,
                            max_pages=DEDUPE_MAX_PAGES):
        """Bounded dedupe window (HP-1): `since` filter, at most max_pages
        requests regardless of thread length. Fail closed (HelperError,
        caller must not post) if the window still has more pages than the
        cap or Composio returns truncated data_preview (handled in _call),
        instead of deduping on partial data."""
        comments = []
        for page in range(1, max_pages + 1):
            (data,) = self._call([{"tool_slug": "GITHUB_LIST_ISSUE_COMMENTS", "arguments": {
                "owner": OWNER, "repo": REPO, "issue_number": issue,
                "per_page": per_page, "page": page, "since": since_iso}}])
            batch = data.get("comments") or [] if isinstance(data, dict) else data or []
            comments.extend(batch)
            if len(batch) < per_page:
                return comments
        raise HelperError(
            f"dedupe window since={since_iso} exceeds cap "
            f"{max_pages} pages x {per_page}; refusing to post on partial "
            "dedupe data (narrow --since or raise --dedupe-max-pages)")

    def get_comment(self, comment_id):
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
                "owner": OWNER, "repo": REPO, "branch": BELL_BRANCH}},
            {"tool_slug": "GITHUB_GET_REPOSITORY_CONTENT", "arguments": {
                "owner": OWNER, "repo": REPO, "path": "EVENT.txt", "ref": BELL_BRANCH}}])
        c = content.get("content", content) if isinstance(content, dict) else {}
        text = base64.b64decode(c.get("content") or "").decode()
        commit = branch.get("commit") or {}
        return {"text": text, "file_sha": c.get("sha"), "head_sha": commit.get("sha"),
                "head_message": ((commit.get("commit") or {}).get("message") or "").strip(),
                "head_time": (((commit.get("commit") or {}).get("committer") or {}).get("date"))}

    def ring_bell(self, text, message, file_sha):
        (data,) = self._call([{"tool_slug": "GITHUB_CREATE_OR_UPDATE_FILE_CONTENTS", "arguments": {
            "owner": OWNER, "repo": REPO, "path": "EVENT.txt", "message": message,
            "content": text, "branch": BELL_BRANCH, "sha": file_sha}}])
        commit = (data or {}).get("commit") or {}
        return {"sha": commit.get("sha"), "time": ((commit.get("committer") or {}).get("date"))}

class MockBackend:
    """File-backed fake GitHub for dry tests / failure injection. No network."""
    def __init__(self, state_dir, fail_bell_once=False, fail_dedupe_truncated=False):
        self.path = os.path.join(state_dir, "mock-github.json")
        self.fail_bell_once = fail_bell_once
        self.fail_dedupe_truncated = fail_dedupe_truncated
        self.request_count = 0
        if not os.path.exists(self.path):
            self._save({"comments": [], "bell_text": "", "bell_sha": "mock0",
                        "bell_message": "", "next_id": 9000000001, "bell_calls": 0})
    def _load(self):
        return json.load(open(self.path))
    def _save(self, d):
        json.dump(d, open(self.path, "w"), indent=1)
    def list_comments_since(self, issue, since_iso, per_page=DEDUPE_PER_PAGE,
                            max_pages=DEDUPE_MAX_PAGES):
        # Same bounded contract as ComposioBackend; counts one request
        # per page so tests can prove the constant bound (HP-2).
        if self.fail_dedupe_truncated:
            self.request_count += 1
            raise HelperError("mock injected truncated data_preview; "
                              "refusing to dedupe/verify on partial data")
        rows = [c for c in self._load()["comments"]
                if c["issue"] == issue and (c.get("created_at") or "") >= since_iso]
        comments = []
        for page in range(max_pages):
            self.request_count += 1
            batch = rows[page * per_page:(page + 1) * per_page]
            comments.extend(batch)
            if len(batch) < per_page:
                return comments
        raise HelperError(
            f"dedupe window since={since_iso} exceeds cap "
            f"{max_pages} pages x {per_page}; refusing to post on partial "
            "dedupe data (narrow --since or raise --dedupe-max-pages)")
    def get_comment(self, comment_id):
        self.request_count += 1
        for c in self._load()["comments"]:
            if c["id"] == comment_id:
                return c
        raise HelperError(f"mock comment {comment_id} not found")
    def post_comment(self, issue, body):
        self.request_count += 1
        d = self._load(); cid = d["next_id"]; d["next_id"] += 1
        c = {"id": cid, "issue": issue, "body": body, "created_at": now_vn(),
             "html_url": f"mock://issue/{issue}#comment-{cid}"}
        d["comments"].append(c); self._save(d)
        return {"id": cid, "created_at": c["created_at"], "html_url": c["html_url"]}
    def get_bell(self):
        self.request_count += 2  # branch + content, mirroring ComposioBackend
        d = self._load()
        return {"text": d["bell_text"], "file_sha": "mockfile", "head_sha": d["bell_sha"],
                "head_message": d["bell_message"], "head_time": now_vn()}
    def ring_bell(self, text, message, file_sha):
        self.request_count += 1
        d = self._load(); d["bell_calls"] += 1
        if self.fail_bell_once and d["bell_calls"] == 1:
            self._save(d); raise HelperError("mock injected bell failure")
        d["bell_text"] = text; d["bell_message"] = message
        d["bell_sha"] = f"mock{d['bell_calls']:04d}"; self._save(d)
        return {"sha": d["bell_sha"], "time": now_vn()}

# ---------- state / log ----------
class Store:
    def __init__(self, state_dir):
        os.makedirs(state_dir, exist_ok=True)
        self.dir = state_dir
        self.state_path = os.path.join(state_dir, "state.json")
        self.log_path = os.path.join(state_dir, "log.jsonl")
        self.lock_path = os.path.join(state_dir, ".lock")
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

def find_existing(comments, marker, event_id):
    # Recognize marker variants from parallel runs (Issue #75 lesson:
    # "[Dev-Platform] CLAIM ..." vs "[CLAIM] [Dev-Platform] ..." must dedupe
    # against each other, else a second implementation duplicates the claim).
    variants = []
    for m in MARKER_ALIASES.get(marker, (marker,)):
        variants += [f"[Dev-Platform] {m}", f"[{m}] [Dev-Platform]",
                     f"[{m}]"]
    hits = [c for c in comments
            if any(v in (c.get("body") or "") for v in variants)
            and event_id in (c.get("body") or "")]
    return sorted(hits, key=lambda c: c["id"])  # smaller-id-wins

def run(args):
    marker, bell_event = ACTIONS[args.action]
    log_id = uuid.uuid4().hex[:12]
    store = Store(args.state_dir)
    key = f"{args.event_id}:{args.action}"
    bell_message = f"agent-event {ROLE} {bell_event} issue-{args.issue}"
    result = {"helper_version": VERSION, "helper_log_id": log_id, "action": args.action,
              "issue": args.issue, "event_id": args.event_id, "wake_source": args.wake_source,
              "bell_branch": BELL_BRANCH, "bell_message_expected": bell_message,
              "duplicate": False, "dry_run": args.dry_run, "mock": args.mock}

    if args.dry_run:
        result.update(status="dry-run",
                      plan=[f"bounded dedupe window issue #{args.issue} "
                            f"(since, max {args.dedupe_max_pages} pages x "
                            f"{args.dedupe_per_page}, state-first)",
                            f"dedupe marker '[Dev-Platform] {marker}' + event_id",
                            "post comment (skip if exists)",
                            f"ring bell {BELL_BRANCH} EVENT.txt event={bell_event} "
                            f"message '{bell_message}'",
                            "verify comment id + bell head/message", "append log"])
        store.log({**result, "step": "dry-run"})
        print(json.dumps(result, ensure_ascii=False, indent=1)); return 0

    body = open(args.body_file).read().strip() if args.body_file else (args.body or "")
    if f"[Dev-Platform] {marker}" not in body or args.event_id not in body:
        raise HelperError(f"body must contain '[Dev-Platform] {marker}' and event_id {args.event_id}")

    backend = (MockBackend(args.state_dir, args.mock_fail_bell_once,
                           args.mock_fail_dedupe_truncated)
               if args.mock else ComposioBackend())
    phases = {}
    def phase(name, fn):
        # HP-2: per-phase request count + wall time in result/log.
        t0, r0 = time.monotonic(), backend.request_count
        try:
            return fn()
        finally:
            phases[name] = {"requests": backend.request_count - r0,
                            "ms": round((time.monotonic() - t0) * 1000, 1)}
            result["phases"] = phases
    since_iso = args.since or (datetime.now(timezone.utc)
                               - timedelta(hours=args.dedupe_window_hours)
                               ).strftime("%Y-%m-%dT%H:%M:%SZ")
    result["dedupe_since"] = since_iso

    # Serialize concurrent runs: loser waits, then sees winner's state/comment.
    lock_f = open(store.lock_path, "w")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX)
        state = store.load_state()
        rec = state["records"].get(key, {})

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

        # 1) comment (idempotent). HP-1: local state first (blocks a
        # duplicate older than the dedupe window on this machine), then
        # a bounded `since` window -- never a whole-thread scan.
        if args.action == "claim":
            done_rec = state["records"].get(f"{args.event_id}:done", {})
            if done_rec.get("comment_id"):
                result.update(status="already-done", duplicate=True,
                              done_comment_id=done_rec["comment_id"],
                              reason="DONE already recorded in local state for "
                                     "this event_id; no claim comment/bell posted")
                store.log({**result, "step": "claim-after-done-blocked"})
                print(json.dumps(result, ensure_ascii=False, indent=1))
                return 0
        comments = phase("dedupe", lambda: backend.list_comments_since(
            args.issue, since_iso, args.dedupe_per_page, args.dedupe_max_pages))
        if args.action == "claim":
            done_hits = find_existing(comments, "DONE", args.event_id)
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
        hits = find_existing(comments, marker, args.event_id)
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
                   "comment_url": posted["html_url"], "status": "comment-posted"}
            state["records"][key] = rec; store.save_state(state)  # partial state before bell
            store.log({**result, "step": "comment-posted"})

        # 2) bell (idempotent; repairs comment-without-bell on rerun)
        bell = phase("bell", lambda: backend.get_bell())
        cur = parse_bell(bell["text"])
        if (cur.get("event") == bell_event and cur.get("issue") == str(args.issue)
                and cur.get("event_id") == args.event_id
                and bell["head_message"] == bell_message):
            result.update(bell_sha=bell["head_sha"], bell_time=bell["head_time"],
                          bell_source="existing")
        else:
            text = (f"role={ROLE}\nevent={bell_event}\nissue={args.issue}\n"
                    f"event_id={args.event_id}\nat={now_vn()}\n")
            try:
                rung = phase("bell_ring", lambda: backend.ring_bell(
                    text, bell_message, bell["file_sha"]))
            except Exception as e:
                rec = {**state["records"].get(key, {}), "comment_id": result["comment_id"],
                       "status": "bell-pending", "last_error": str(e)[:300]}
                state["records"][key] = rec; store.save_state(state)
                store.log({**result, "step": "bell-failed", "error": str(e)[:300]})
                print(json.dumps({**result, "status": "bell-pending", "error": str(e)[:300],
                                  "recovery": "rerun same command; comment will not duplicate"},
                                 ensure_ascii=False, indent=1))
                return 4
            result.update(bell_sha=rung["sha"], bell_time=rung["time"], bell_source="rung")
            store.log({**result, "step": "bell-rung"})

        # 3) verify both sides. HP-1: comment verify is one get-by-id
        # request, not another thread scan.
        verified = phase("verify", lambda: backend.get_comment(result["comment_id"]))
        assert verified and verified.get("id") == result["comment_id"], \
            "comment verify failed"
        bell = backend.get_bell(); cur = parse_bell(bell["text"])
        assert cur.get("event") == bell_event and cur.get("event_id") == args.event_id, \
            f"bell verify failed: {cur}"
        assert bell["head_message"] == bell_message, f"bell message mismatch: {bell['head_message']}"
        result.update(bell_sha=bell["head_sha"], bell_time=bell["head_time"], status="complete",
                      total_requests=backend.request_count)

        state["records"][key] = {**state["records"].get(key, {}),
                                 "comment_id": result["comment_id"],
                                 "comment_time": result.get("comment_time"),
                                 "comment_url": result.get("comment_url"),
                                 "bell_sha": result["bell_sha"], "bell_time": result["bell_time"],
                                 "status": "complete", "helper_log_id": log_id}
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
    p.add_argument("--wake-source", default="manual")
    p.add_argument("--state-dir", default=os.path.dirname(os.path.abspath(__file__)))
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--mock", action="store_true", help="file-backed fake GitHub, no network")
    p.add_argument("--mock-fail-bell-once", action="store_true")
    p.add_argument("--mock-fail-dedupe-truncated", action="store_true",
                   help="mock only: dedupe read returns truncated data (fail-closed test)")
    p.add_argument("--since", help="dedupe window start ISO8601 UTC "
                   "(default: now - --dedupe-window-hours); pass the assignment "
                   "time to cover an older event")
    p.add_argument("--dedupe-window-hours", type=float, default=DEDUPE_WINDOW_HOURS)
    p.add_argument("--dedupe-per-page", type=int, default=DEDUPE_PER_PAGE)
    p.add_argument("--dedupe-max-pages", type=int, default=DEDUPE_MAX_PAGES)
    p.add_argument("--allow-bootstrap", action="store_true",
                   help="done only: claim predates helper (logged)")
    args = p.parse_args()
    try:
        return run(args)
    except HelperError as e:
        print(json.dumps({"status": "error", "error": str(e)}, ensure_ascii=False)); return 2

if __name__ == "__main__":
    sys.exit(main())
