#!/usr/bin/env python3
"""Worker CLAIM/DONE/BLOCKED + event-bell helper (Issues #75/#141).

Single enforced path for worker lifecycle reports, parameterized by
--role (v1.2.1) with persistent ping expectations (v1.3.0) and
short ACK+CLAIM trace dedupe (v1.3.1) and structured report schema +
heartbeat/continuation gate (v1.4.0, CG-1): CLAIM/HEARTBEAT/DONE/
BLOCKED bodies are generated from structured fields (--fields-json) or
validated field-by-field and refused before any post/bell when a
required field is missing/invalid; a heartbeat with unchanged
progress is refused. Each role signs with its own canonical marker (content
signs [Character/Content], not the legacy [Dev-Content]), rings only its own
bell branch (EVENT.txt on agent-events-<role>) and keeps its own state
file. Default role is platform for backward compatibility.
  read comments -> dedupe by event_id -> post comment -> ring bell
  -> verify comment + bell -> log.

GitHub access goes only through the confirmed Composio MCP helper;
no secret is embedded, read, or logged. State/log live next to this file
(override with --state-dir, e.g. for mock tests).
"""
import argparse, base64, fcntl, hashlib, json, os, re, subprocess, sys, tempfile, time, uuid
from datetime import datetime, timezone, timedelta

VERSION = "1.4.0"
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
    # heartbeat posts a schema-validated comment only; it never rings
    # the bell, so EVENT.txt milestones stay claim/pr/done/blocked.
    "heartbeat": ("HEARTBEAT", None),
}
# CG-1 report schema: required structured fields per action.  A body
# missing/invalid in any of these is refused before post/bell.
REPORT_SCHEMA = {
    "claim": ("event_id", "target_files", "ttl_deadline",
              "current_step", "next_checkpoint_at"),
    "heartbeat": ("event_id", "progress", "next_step",
                  "next_checkpoint_at", "blocker"),
    "done": ("event_id", "duplicate_attempts", "evidence"),
    "blocked": ("event_id", "blocker", "next_step"),
    "needs-help": ("event_id", "blocker", "next_step"),
    "pr": ("event_id",),
}
FIELD_ALIASES = {"eta": "next_checkpoint_at", "next": "next_step",
                 "checkpoint_at": "next_checkpoint_at"}


def parse_report_fields(body):
    """``- field: value`` / ``field: value`` lines -> dict (CG-1)."""
    fields = {}
    for line in (body or "").splitlines():
        match = re.match(r"^\s*[-*]?\s*([a-z_]+)\s*:\s*(.+?)\s*$",
                         line)
        if match:
            name = FIELD_ALIASES.get(match.group(1), match.group(1))
            fields.setdefault(name, match.group(2).strip())
    return fields


def _field_ok(name, value):
    if value is None:
        return False
    if name == "target_files":
        if isinstance(value, (list, tuple)):
            return any(str(v).strip() for v in value)
        return str(value).strip() not in ("", "[]", "none")
    if name == "duplicate_attempts":
        try:
            return int(str(value).strip()) >= 0
        except ValueError:
            return False
    if name in ("ttl_deadline", "next_checkpoint_at"):
        text = str(value).strip()
        return bool(re.search(r"\d{4}-\d{2}-\d{2}", text)
                    or re.fullmatch(r"\d{9,}", text))
    if name == "progress":
        return len(str(value).strip()) >= 3
    return bool(str(value).strip())


def validate_report_body(action, body, event_id):
    """Return missing/invalid required fields for action (CG-1).

    Heartbeat additionally requires target_files or current_step.
    Empty list means the body may be posted.
    """
    fields = parse_report_fields(body)
    if event_id and event_id in (body or ""):
        fields.setdefault("event_id", event_id)
    invalid = [name for name in REPORT_SCHEMA.get(action, ("event_id",))
               if not _field_ok(name, fields.get(name))]
    if action == "heartbeat" and not (
            _field_ok("target_files", fields.get("target_files"))
            or _field_ok("current_step", fields.get("current_step"))):
        invalid.append("target_files/current_step")
    return invalid


def build_report_body(action, signature, event_id, fields):
    """Generate a canonical report body from structured fields (CG-1).

    Refuses (HelperError) when a required field is missing/invalid, so
    a one-line CLAIM/HEARTBEAT/DONE can never be generated or posted.
    """
    marker = ACTIONS[action][0]
    fields = dict(fields or {})
    fields.setdefault("event_id", event_id)
    lines = [f"[{signature}] {marker} — Issue event {event_id}", ""]
    for name in REPORT_SCHEMA.get(action, ("event_id",)):
        if name in fields:
            value = fields[name]
            if isinstance(value, (list, tuple)):
                value = "[" + ", ".join(str(v) for v in value) + "]"
            lines.append(f"- {name}: {value}")
    for name in sorted(fields):
        if name not in REPORT_SCHEMA.get(action, ()) \
                and fields[name] not in (None, ""):
            value = fields[name]
            if isinstance(value, (list, tuple)):
                value = "[" + ", ".join(str(v) for v in value) + "]"
            lines.append(f"- {name}: {value}")
    body = "\n".join(lines)
    invalid = validate_report_body(action, body, event_id)
    if invalid:
        raise HelperError(
            f"{action} schema invalid, missing/invalid fields: "
            f"{', '.join(invalid)}; refusing to generate/post")
    return body


def heartbeat_fingerprint(body):
    fields = parse_report_fields(body)
    src = "|".join(str(fields.get(k, "")).strip()
                   for k in ("progress", "current_step", "next_step"))
    return hashlib.sha256(src.encode("utf-8")).hexdigest()[:16]


def validate_end_of_run(trace_kinds):
    """Continuation gate mirror (CG-1/CG-2): ACK/CLAIM/empty heartbeat
    alone never closes a run; valid heartbeat/checkpoint/PR/DONE/
    BLOCKED/NEEDS_HELP/HANDOFF proves continuation."""
    kinds = [str(k).lower() for k in (trace_kinds or [])]
    if any(k in ("heartbeat", "checkpoint", "pr", "done", "blocked",
                 "needs-help", "handoff") for k in kinds):
        return {"result": "end_of_run_ok", "trace_kinds": kinds}
    return {"result": "end_of_run_no_progress", "trace_kinds": kinds,
            "incident": True,
            "reason": "run ended after ACK/CLAIM only; heartbeat/PR/"
                      "DONE/BLOCKED/HANDOFF still owed"}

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
            # Atomic create-if-absent: parallel mock runs must never
            # observe an empty/partial mock-github.json (CI race flake).
            tmp = f"{self.path}.tmp{os.getpid()}"
            with open(tmp, "w") as f:
                json.dump({"comments": [], "bell_text": "",
                           "bell_sha": "mock0", "bell_message": "",
                           "next_id": 9000000001, "bell_calls": 0,
                           "bells": {}}, f, indent=1)
            try:
                os.link(tmp, self.path)
            except FileExistsError:
                pass
            finally:
                os.unlink(tmp)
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
        tmp = f"{self.path}.tmp{os.getpid()}"
        with open(tmp, "w") as f:
            json.dump(d, f, indent=1)
        os.replace(tmp, self.path)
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
    # v1.3.1 (Issue #141, replay of comment 8006792522): a short
    # "[Dev-Platform] ACK + CLAIM ... event_id ..." trace (or a bare
    # "[Dev-Platform] ACK ..." for the same event) is a claim-family
    # trace and must block a duplicate canonical CLAIM post, exactly
    # like a canonical CLAIM. Matching is anchored to the start of a
    # line and requires this role's signature, so a Lead comment that
    # merely mentions CLAIM/event_id is never counted as a worker
    # trace, and a worker HEARTBEAT quoting the CLAIM is not adopted.
    markers = MARKER_ALIASES.get(marker, (marker,))
    if marker == "CLAIM":
        markers = ("CLAIM", "ACK + CLAIM", "ACK+CLAIM", "ACK/CLAIM", "ACK")
    patterns = []
    for m in markers:
        for sig in (signature, *aliases):
            patterns += [rf"\[{re.escape(sig)}\]\s+{re.escape(m)}\b",
                         rf"\[{re.escape(m)}\]\s+\[{re.escape(sig)}\]"]
    regexes = [re.compile(r"(?m)^[ \t]*(?:" + p + r")") for p in patterns]
    hits = [c for c in comments
            if event_id in (c.get("body") or "")
            and any(rx.search(c.get("body") or "") for rx in regexes)]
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


# ---------- persistent ping expectations (Issue #141, v1.3.0) ----------
# Acceptance matrix (Lead ASSIGN 7977890698): key = work_key + event_id
# + kind + deadline; two parallel Lead runs yield exactly one effective
# assign/ping (flock serializes record_signal); stale STATUS never
# creates/deletes an expectation; amendment/ping after CLAIM/DONE never
# re-arms ACK; state/source enums validate fail-closed; restart/replay
# is idempotent (state is re-read from disk on every operation, writes
# are atomic tmp+replace, a replayed signal dedupes to "duplicate").
EXPECTATION_STATES = ("assigned", "claimed", "done", "blocked")
PING_SOURCES = ("assign", "ping", "amendment", "stale-status")

def _validate_ping(ping):
    if not isinstance(ping, dict):
        raise HelperError("ping must be an object; refusing (fail-closed)")
    for field in ("event_id", "work_key", "kind", "deadline", "source"):
        if not isinstance(ping.get(field), str) or not ping[field]:
            raise HelperError(f"ping.{field} must be a non-empty string; "
                              "refusing (fail-closed)")
    if ping["source"] not in PING_SOURCES:
        raise HelperError(f"unknown ping source {ping['source']!r}; "
                          f"expected one of {list(PING_SOURCES)}; "
                          "refusing (fail-closed)")

def _validate_expectation(exp):
    if not isinstance(exp, dict):
        raise HelperError("stored expectation is not an object; "
                          "refusing (fail-closed)")
    for field in ("event_id", "work_key"):
        if not isinstance(exp.get(field), str) or not exp[field]:
            raise HelperError(f"stored expectation.{field} invalid; "
                              "refusing (fail-closed)")
    if exp.get("state") not in EXPECTATION_STATES:
        raise HelperError(f"stored expectation state {exp.get('state')!r} "
                          f"not in {list(EXPECTATION_STATES)}; "
                          "refusing (fail-closed)")
    pings = exp.get("pings")
    if not isinstance(pings, list) or any(
            not isinstance(x, dict) or not x.get("kind")
            or not x.get("deadline") for x in pings):
        raise HelperError("stored expectation.pings invalid; "
                          "refusing (fail-closed)")

class ExpectationStore:
    """Durable expectation records for Lead/watchdog ping dedupe.

    One JSON file (expectations.json) in state_dir, keyed by work_key.
    Every operation re-reads the file under an exclusive flock and
    writes back atomically, so parallel Lead runs and restart/replay
    cannot double-arm an ACK ping. Corrupt/invalid stored data raises
    HelperError before any write (fail-closed, file left untouched).
    """
    def __init__(self, state_dir):
        os.makedirs(state_dir, exist_ok=True)
        self.dir = state_dir
        self.path = os.path.join(state_dir, "expectations.json")
        self.lock_path = os.path.join(state_dir, ".lock-expectations")

    def _load(self):
        if not os.path.exists(self.path):
            return {"expectations": {}}
        try:
            data = json.load(open(self.path))
        except (ValueError, OSError) as e:
            raise HelperError(f"expectations file unreadable ({e}); "
                              "refusing (fail-closed)")
        if not isinstance(data, dict) or not isinstance(
                data.get("expectations"), dict):
            raise HelperError("expectations file shape invalid; "
                              "refusing (fail-closed)")
        for exp in data["expectations"].values():
            _validate_expectation(exp)
        return data

    def _save(self, data):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=1, ensure_ascii=False)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def _locked(self, fn):
        lock_f = open(self.lock_path, "w")
        try:
            fcntl.flock(lock_f, fcntl.LOCK_EX)
            return fn()
        finally:
            fcntl.flock(lock_f, fcntl.LOCK_UN); lock_f.close()

    @staticmethod
    def _find(data, ping):
        # Pair integrity (QA FAIL PR #168, Lead freeze 7978961402):
        # an expectation matches only when BOTH work_key and event_id
        # match. Matching exactly one key is a mismatched pair: raise
        # fail-closed before any write, so a ping is never appended to
        # the wrong expectation and the caller never gets may_ping for
        # a work_key with no durable expectation. Sole exception: same
        # work_key with a new event_id after DONE stays already-done
        # (no write; expiry/delete of expectations deferred post-pilot).
        for exp in data["expectations"].values():
            same_work = exp["work_key"] == ping["work_key"]
            same_event = exp["event_id"] == ping["event_id"]
            if same_work and same_event:
                return exp
            if same_work and exp.get("state") == "done":
                return exp
            if same_work or same_event:
                raise HelperError(
                    "mismatched event_id/work_key pair: stored "
                    f"(event_id={exp['event_id']!r}, "
                    f"work_key={exp['work_key']!r}) vs ping "
                    f"(event_id={ping['event_id']!r}, "
                    f"work_key={ping['work_key']!r}); "
                    "refusing (fail-closed, file unchanged)")
        return None

    def record_signal(self, ping):
        """Decide + persist one assign/ping/amendment/stale signal.

        Returns (decision, reason, expectation-or-None). Only "send"
        mutates state (creates the expectation on first signal, appends
        the ping key); every other decision leaves the file unchanged,
        so replaying the same signal after a restart is idempotent.
        """
        _validate_ping(ping)
        def op():
            data = self._load()
            exp = self._find(data, ping)
            decision, reason = ping_decision(exp, ping)
            if decision != "send":
                return decision, reason, exp
            if exp is None:
                exp = {"event_id": ping["event_id"],
                       "work_key": ping["work_key"],
                       "state": "assigned", "pings": []}
                data["expectations"][ping["work_key"]] = exp
            exp["pings"].append({"kind": ping["kind"],
                                 "deadline": ping["deadline"],
                                 "source": ping["source"],
                                 "recorded_at": now_vn()})
            exp["updated_at"] = now_vn()
            self._save(data)
            return decision, reason, exp
        return self._locked(op)

    # Transition guard (Lead freeze 7978961402): done is terminal and
    # no transition returns to assigned (that would re-arm ACK).
    # Same-state replay is idempotent.
    _TRANSITIONS = {
        "assigned": ("assigned", "claimed", "blocked", "done"),
        "claimed": ("claimed", "blocked", "done"),
        "blocked": ("blocked", "claimed", "done"),
        "done": ("done",),
    }

    def record_state(self, work_key, state):
        """Persist a worker state transition; never re-arms ACK."""
        if state not in EXPECTATION_STATES:
            raise HelperError(f"unknown expectation state {state!r}; "
                              f"expected one of {list(EXPECTATION_STATES)}; "
                              "refusing (fail-closed)")
        def op():
            data = self._load()
            exp = data["expectations"].get(work_key)
            if exp is None:
                raise HelperError(f"no expectation for work_key "
                                  f"{work_key!r}; refusing (fail-closed)")
            if state not in self._TRANSITIONS[exp["state"]]:
                raise HelperError(
                    f"expectation state transition "
                    f"{exp['state']!r} -> {state!r} not allowed "
                    f"(done is terminal, no re-arm to assigned); "
                    "refusing (fail-closed, file unchanged)")
            exp["state"] = state
            exp["updated_at"] = now_vn()
            self._save(data)
            return exp
        return self._locked(op)

    def get(self, work_key):
        return self._locked(lambda: self._load()["expectations"].get(work_key))

def run_expectation(args):
    """CLI wiring for Lead/watchdog: record one signal or state."""
    store = ExpectationStore(args.state_dir)
    if args.expectation_state:
        if not args.work_key:
            raise HelperError("--work-key required with --expectation-state")
        exp = store.record_state(args.work_key, args.expectation_state)
        print(json.dumps({"status": "complete", "helper_version": VERSION,
                          "expectation": exp}, ensure_ascii=False, indent=1))
        return 0
    if not args.ping_json:
        raise HelperError("expectation needs --ping-json or "
                          "--expectation-state + --work-key")
    try:
        ping = json.loads(args.ping_json)
    except ValueError as e:
        raise HelperError(f"--ping-json invalid JSON ({e}); refusing")
    decision, reason, exp = store.record_signal(ping)
    print(json.dumps({"status": "complete", "helper_version": VERSION,
                      "decision": decision, "reason": reason,
                      "may_ping": decision == "send",
                      "expectation": exp}, ensure_ascii=False, indent=1))
    return 0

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
    bell_message = (f"agent-event {role} {bell_event} issue-{args.issue}"
                    if bell_event else None)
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
    if getattr(args, "fields_json", None):
        # CG-1: generate the canonical body from structured fields;
        # build_report_body refuses missing/invalid required fields.
        try:
            structured = json.loads(args.fields_json)
        except ValueError as e:
            raise HelperError(f"--fields-json invalid JSON ({e}); refusing")
        if not isinstance(structured, dict):
            raise HelperError("--fields-json must be a JSON object; refusing")
        body = build_report_body(args.action, signature, args.event_id,
                                 structured)
    if args.action == "claim" and "wake_source" not in body:
        # v1.3.1: the ACK/CLAIM the helper posts always carries an
        # explicit wake_source (source + seq + wake time when the
        # caller passes them), or "unknown" when it does not.
        body += f"\n- wake_source: {args.wake_source or 'unknown'}"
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

    invalid = validate_report_body(args.action, body, args.event_id)
    if invalid:
        # CG-1 enforcement-first: refuse before any post/bell/request.
        raise HelperError(
            f"{args.action} schema invalid, missing/invalid fields: "
            f"{', '.join(invalid)}; refusing to post/ring")
    result["schema_valid"] = True
    if args.action == "heartbeat":
        result["heartbeat_fingerprint"] = heartbeat_fingerprint(body)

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

        if args.action == "heartbeat":
            # Comment only, no bell.  Unchanged progress is refused;
            # exact-body replay dedupes against the tail window.
            fingerprint = heartbeat_fingerprint(body)
            if rec.get("heartbeat_fingerprint") == fingerprint \
                    and rec.get("status") == "complete":
                raise HelperError(
                    "heartbeat progress unchanged since last accepted "
                    "heartbeat; refusing to post (continuation gate)")
            comments = phase("dedupe",
                             lambda: backend.list_recent_comments(args.issue))
            exact = [c for c in comments
                     if (c.get("body") or "").strip() == body.strip()]
            if exact:
                result.update(duplicate=True, comment_id=exact[0]["id"],
                              comment_time=exact[0].get("created_at"),
                              comment_url=exact[0].get("html_url"),
                              comment_source="existing",
                              bell_source="none-heartbeat",
                              status="complete")
                store.log({**result, "step": "heartbeat-dedupe"})
                print(json.dumps(result, ensure_ascii=False, indent=1))
                return 0
            posted = phase("post",
                           lambda: backend.post_comment(args.issue, body))
            verified = phase("verify_comment", lambda: backend.get_comment(
                args.issue, posted["id"]))
            assert verified and verified.get("id") == posted["id"], \
                "heartbeat comment verify failed"
            result.update(comment_id=posted["id"],
                          comment_time=posted["created_at"],
                          comment_url=posted["html_url"],
                          comment_source="posted",
                          bell_source="none-heartbeat", status="complete")
            state["records"][key] = {
                **state["records"].get(key, {}),
                "comment_id": posted["id"],
                "comment_time": posted["created_at"],
                "comment_url": posted["html_url"],
                "heartbeat_fingerprint": fingerprint,
                "status": "complete", "helper_log_id": log_id,
                "role": role}
            store.save_state(state)
            store.log({**result, "step": "heartbeat-complete"})
            print(json.dumps(result, ensure_ascii=False, indent=1))
            return 0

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
            blocked_hits = find_existing(comments, "BLOCKED", args.event_id, signature, LEGACY_SIGNATURES.get(role, ()))
            if blocked_hits:
                # v1.3.1: a BLOCKED trace for this event_id already
                # owns the round; a later run exits silently instead
                # of posting a competing canonical CLAIM.
                result.update(status="already-blocked", duplicate=True,
                              blocked_comment_id=blocked_hits[0]["id"],
                              reason="BLOCKED already exists for this event_id; "
                                     "no claim comment/bell posted")
                store.log({**result, "step": "claim-after-blocked-blocked"})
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
    p.add_argument("action", choices=sorted(ACTIONS) + ["expectation"])
    p.add_argument("--issue", type=int)
    p.add_argument("--event-id")
    p.add_argument("--body-file"); p.add_argument("--body")
    p.add_argument("--role", default=DEFAULT_ROLE,
                   help="worker role: gameplay|presentation|platform|qa|content "
                        "(default platform, v1.1.0 compatible)")
    p.add_argument("--wake-source", default="unknown")
    p.add_argument("--state-dir", default=os.path.dirname(os.path.abspath(__file__)))
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--mock", action="store_true", help="file-backed fake GitHub, no network")
    p.add_argument("--mock-fail-bell-once", action="store_true")
    p.add_argument("--ping-json", help="expectation only: JSON ping "
                   "{event_id, work_key, kind, deadline, source}")
    p.add_argument("--expectation-state", help="expectation only: "
                   "assigned|claimed|done|blocked")
    p.add_argument("--work-key", help="expectation only: work_key")
    p.add_argument("--fields-json",
                   help="structured report fields JSON; helper generates "
                        "the canonical CLAIM/HEARTBEAT/DONE/BLOCKED body "
                        "and refuses missing/invalid required fields")
    p.add_argument("--allow-bootstrap", action="store_true",
                   help="done only: claim predates helper (logged)")
    args = p.parse_args()
    try:
        if args.action == "expectation":
            return run_expectation(args)
        if args.issue is None or not args.event_id:
            raise HelperError("--issue and --event-id required for "
                              "claim/done/blocked/needs-help/pr")
        return run(args)
    except HelperError as e:
        print(json.dumps({"status": "error", "error": str(e)}, ensure_ascii=False)); return 2

if __name__ == "__main__":
    sys.exit(main())
