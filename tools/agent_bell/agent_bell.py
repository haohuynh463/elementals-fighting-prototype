#!/usr/bin/env python3
"""Worker CLAIM/HEARTBEAT/DONE/BLOCKED + event-bell helper (#75/#141).

Single enforced path for worker lifecycle reports, parameterized by
--role (v1.2.1) with persistent ping expectations (v1.3.0),
short ACK+CLAIM trace dedupe (v1.3.1) and heartbeat schema +
continuation gate (v1.4.0, CG-1/CG-2; v1.4.1 whitespace/malformed fix;
v1.4.2 stale-time refusal, Issue #141 heartbeat-bypass enforcement;
v1.4.3 structured-marker-only dedupe, v1.4.4 tilde-fence,
Issue #141 false DONE-dedupe; v1.5.0 atomic local claim-gate,
Issue #315 hook+cron concurrent-wake duplicate CLAIM/PR; v1.5.1
corrupt gate-record fields fail closed as malformed):
each role signs with its own
canonical marker (content signs [Character/Content], not the legacy
[Dev-Content]), rings only its own bell branch (EVENT.txt on
agent-events-<role>) and keeps its own state file. Default role is
platform for backward compatibility.
  validate structured fields -> read comments -> dedupe by event_id
  -> post comment -> ring bell -> verify comment + bell -> log.

CG-1 (v1.4.0): CLAIM/HEARTBEAT/DONE are rendered from structured
fields (--fields-json/--fields-file) or validated field lines in the
body; a one-line CLAIM/HEARTBEAT/DONE or any missing required field
is refused before anything is posted or rung. A heartbeat whose
progress fingerprint is unchanged is refused. Heartbeat posts a
comment only (no bell overwrite of the claim milestone).
CG-2 (v1.4.0): ``continuation-check`` is the end-of-run gate: a run
holding a CLAIM may only end cleanly with progress (accepted
heartbeat), PR, DONE, BLOCKED or NEEDS_HELP recorded for the
event_id; ACK/CLAIM alone exits non-zero with an incident record.

GitHub access goes only through the confirmed Composio MCP helper;
no secret is embedded, read, or logged. State/log live next to this file
(override with --state-dir, e.g. for mock tests).
"""
import argparse, base64, fcntl, hashlib, json, math, os, re, socket, subprocess, sys, tempfile, time, uuid
from datetime import datetime, timezone, timedelta

VERSION = "1.5.1"
RECENT_WINDOW = 30  # comments; dedupe reads only the tail (HP-1, Issue #141)
PAGE_SIZE = 5       # small pages avoid Composio data_preview truncation
CLAIM_GATE_STALE_SECONDS = 900  # reclaim only dead-owner gates older than this
CLAIM_GATE_WAIT_SECONDS = 120   # loser waits this long for winner to finish
OWNER, REPO = "haohuynh463", "elementals-fighting-prototype"
ROLES = {  # role -> comment signature; bell branch is agent-events-<role>
    "gameplay": "Dev-Gameplay",
    "presentation": "Dev-Presentation",
    "platform": "Dev-Platform",
    "qa": "QA",
    "content": "Character/Content",
    "flex": "Flex",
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
    "heartbeat": ("HEARTBEAT", "heartbeat"),
    "done": ("DONE", "done"),
    "blocked": ("BLOCKED", "blocked"),
    "needs-help": ("NEEDS_HELP", "needs-help"),
    "pr": ("PR", "pr"),
}
# CG-1 required structured fields per action. Heartbeat fields match
# the watchdog validator (tools/lead_automation/watchdog.py) exactly.
REQUIRED_FIELDS = {
    "claim": ("target_files", "ttl_deadline", "current_step",
              "next_checkpoint_at"),
    "heartbeat": ("progress", "target_files", "current_step",
                  "evidence", "next_step", "next_checkpoint_at",
                  "blocker"),
    "done": ("duplicate_attempts", "duplicate_sources",
             "card_count_routine", "acceptance_map", "overhead",
             "next_step"),
    # Ported from duplicate PR #184 during consolidation (PING6):
    # BLOCKED/NEEDS_HELP also carry machine-checkable fields.
    "blocked": ("blocker", "next_step"),
    "needs-help": ("blocker", "next_step"),
}
LATE_PICKUP_FIELDS = ("pickup_seconds", "wake_source", "evidence",
                      "impact", "tried", "proposed_solution",
                      "decision_needed_from_Lead")
_PROGRESS_FIELDS = ("progress", "current_step", "evidence", "next_step")
VN = timezone(timedelta(hours=7))

def now_vn():
    return datetime.now(VN).isoformat(timespec="seconds")

class HelperError(Exception):
    pass

# ---------- A lightweight ACK/CLAIM + C anti-card route allowlist ----------
# Issue #259 platform-lightweight-flex-anti-card: pure, fail-closed
# preflight helpers. They perform zero network/write; callers must run
# route_decision() before any tool/network execution and stop (no retry
# on another route) when it denies or a confirmation card is required.
SEGMENT_FIELDS = ("assign", "signal", "sentinel_seen", "sentinel_exit",
                  "wake_received", "turn_started", "ack", "claim",
                  "first_progress")
ROUTE_POLICY = {
    "allow": ["composio_helper:connect.composio.dev",
              "sentinel_atom:agent-status.atom",
              "sentinel_atom:agent-events-<role>.atom"],
    "deny": ["browser", "web:github.com", "native_github_connector",
             "curl", "wget", "gh", "api.github.com", "raw.githubusercontent.com"],
    "on_confirmation_required": "stop_no_retry_other_route",
}
_ATOM_BASE = ("https://github.com/haohuynh463/"
              "elementals-fighting-prototype/commits/")

def _valid_target_list(value, source):
    if value is None:
        return []
    if not isinstance(value, (list, tuple)) or not all(
            isinstance(x, str) and x.strip() for x in value):
        raise HelperError(f"target_files from {source} must be list[str]")
    return [x.strip() for x in value]

def derive_target_files(assign=None, status=None, pr_files=None):
    """Deterministic target_files: ASSIGN > STATUS > PR files.

    Empty everywhere is not a rejection: it yields a read-only marker
    with audit source so a lightweight ACK is never lost. Wrong types
    fail closed (HelperError) before any write.
    """
    for source, value in (("assign", assign), ("status", status),
                          ("pr_files", pr_files)):
        files = _valid_target_list(value, source)
        if files:
            return {"target_files": files, "source": source,
                    "read_only": False}
    return {"target_files": [], "source": "none",
            "read_only": True, "marker": "read-only-no-target-files"}

def validate_segment_timestamps(segments):
    """Missing segments are recorded unknown; malformed fails closed."""
    if segments is None:
        segments = {}
    if not isinstance(segments, dict):
        raise HelperError("segments must be an object")
    out = {}
    for field in SEGMENT_FIELDS:
        value = segments.get(field)
        if value is None or value == "unknown":
            out[field] = "unknown"
        elif isinstance(value, str):
            try:
                datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                raise HelperError(f"segment {field} malformed timestamp")
            out[field] = value
        else:
            raise HelperError(f"segment {field} must be str or unknown")
    for extra in ("wake_source", "clock_source"):
        value = segments.get(extra, "unknown")
        if not isinstance(value, str) or not value:
            raise HelperError(f"{extra} must be non-empty str")
        out[extra] = value
    return out

def lightweight_ack_claim(event_id, role, fence, lease_ttl,
                          assign=None, status=None, pr_files=None,
                          segments=None, existing_event_ids=()):
    """Validate a lightweight ACK/CLAIM before deep read; zero-write.

    Wrong role/event/fence/lease/type or a duplicate event fails closed.
    """
    if role not in ROLES:
        raise HelperError(f"unknown role {role!r}")
    if not isinstance(event_id, str) or not event_id.strip():
        raise HelperError("event_id must be non-empty str")
    if event_id in set(existing_event_ids or ()):
        raise HelperError("duplicate ACK/CLAIM event_id")
    if not isinstance(fence, int) or isinstance(fence, bool) or fence < 1:
        raise HelperError("fence must be positive int")
    if not isinstance(lease_ttl, str) or not lease_ttl:
        raise HelperError("lease_ttl must be non-empty str")
    derived = derive_target_files(assign, status, pr_files)
    return {"event_id": event_id, "role": role, "signature": ROLES[role],
            "bell_branch": f"agent-events-{role}", "fence": fence,
            "lease_ttl": lease_ttl, **derived,
            "segments": validate_segment_timestamps(segments)}

def route_decision(route, url=None):
    """Anti-card allowlist: only Composio helper + exact Sentinel Atom.

    Any github.com web/API/raw URL, subdomain/userinfo/query mutation,
    redirect target, browser/native/curl/wget/gh route is denied with
    zero network/write. Returns a redacted route_decision evidence dict.
    """
    def deny(reason):
        return {"decision": "deny", "reason": reason, "route": route,
                "writes": 0, "network": 0,
                "on_confirmation_required": "stop_no_retry_other_route"}
    if route == "composio_helper":
        if url is not None and url != "https://connect.composio.dev/mcp":
            return deny("composio url not exact allowlist")
        return {"decision": "allow", "reason": "composio helper allowlist",
                "route": route}
    if route == "sentinel_atom":
        allowed = {_ATOM_BASE + "agent-status.atom"} | {
            _ATOM_BASE + f"agent-events-{r}.atom" for r in ROLES}
        if url in allowed:
            return {"decision": "allow", "reason": "exact sentinel atom",
                    "route": route}
        return deny("atom url not exact allowlist")
    return deny("route not in allowlist")

def card_incident_trace(role, event_id, route, confirmation_status,
                        wake_source="unknown", seq=None, token=None):
    """Dedupeable card incident trace; approved card never canonicalizes
    a denied route, and the run must stop without retrying elsewhere."""
    if role not in ROLES:
        raise HelperError(f"unknown role {role!r}")
    key = f"{role}|{event_id}|{route}|{confirmation_status}"
    return {"kind": "card_incident", "dedupe_key": key, "role": role,
            "event_id": event_id, "route": route, "seq": seq,
            "token": token, "wake_source": wake_source,
            "confirmation_status": confirmation_status,
            "report_to_hao": True, "action": "stop_no_retry_other_route",
            "canonical": False}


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


# ---------- atomic local claim-gate (v1.5.0, Issue #315) ----------
# Hook and cron can wake for the same event in parallel; GitHub-comment
# dedupe alone is not atomic (both read "no CLAIM" then both post, and
# both can open a PR). The claim-gate is a per-(role,event_id) record in
# <state_dir>/claim-gates/ created with an atomic link(2) (fails if the
# gate already exists, like O_EXCL but readers never see a partial
# file). Exactly one wake wins and may CLAIM / do the work / open the
# PR; losers exit duplicate without posting. Hook/cron must share one
# --state-dir and acquire the gate (``claim-gate`` action, or implicitly
# via ``claim``) before any CLAIM/PR work; the winner passes the printed
# token to ``claim --claim-gate-token`` to adopt its own gate.
# Stale reclaim: a gate whose owner pid is dead on this host (or from
# another host) and older than the stale window may be reclaimed under
# a per-gate flock; a fresh or live-owner gate is never stolen.
# Resumable gates (comment posted, bell pending) with a dead owner are
# reclaimed immediately, preserving comment_id so repair cannot dup.
# A record whose fields are corrupt (wrong type, non-finite epoch,
# unknown status, ...) is malformed exactly like unparseable JSON
# (v1.5.1): fail closed while fresh, reclaim only when stale by mtime;
# it must never crash the reader or be stolen/reclaimed early.
CLAIM_GATE_DIR = "claim-gates"
_GATE_TERMINAL = {"complete": "duplicate", "done": "already-done",
                  "already-done": "already-done",
                  "already-blocked": "already-blocked",
                  "blocked": "already-blocked"}
_GATE_RESUMABLE = ("comment-posted", "bell-pending")
_GATE_STATUSES = frozenset(
    ("acquired", "in-progress", *_GATE_RESUMABLE, *_GATE_TERMINAL))

def claim_gate_path(state_dir, role, event_id):
    digest = hashlib.sha256(f"{role}\0{event_id}".encode()).hexdigest()[:32]
    return os.path.join(state_dir, CLAIM_GATE_DIR, f"{digest}.json")

def _gate_record(role, event_id, token, status, extra=None):
    rec = {"role": role, "event_id": event_id, "token": token,
           "status": status, "pid": os.getpid(),
           "host": socket.gethostname(), "created_epoch": time.time(),
           "updated_epoch": time.time(), "at": now_vn()}
    if extra:
        rec.update(extra)
    return rec

def _gate_write_atomic(path, record):
    """Create gate iff absent (atomic link); True iff we created it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".gate-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(record, f, ensure_ascii=False); f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            return False
        return True
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass

def _gate_epoch_ok(value):
    """Strict epoch: int/float (never bool/str), finite, positive."""
    return (isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value) and value > 0)

def _gate_record_valid(rec, role=None, event_id=None):
    """True iff every gate field has its canonical type/value.

    Anything else is a corrupt record and must be treated as
    malformed (fail closed fresh, stale-reclaim by mtime), never
    trusted for status/token/pid/epoch decisions.
    """
    if not isinstance(rec, dict):
        return False
    if not isinstance(rec.get("role"), str) or rec["role"] not in ROLES:
        return False
    if role is not None and rec["role"] != role:
        return False
    if not isinstance(rec.get("event_id"), str) or not rec["event_id"]:
        return False
    if event_id is not None and rec["event_id"] != event_id:
        return False
    if not isinstance(rec.get("token"), str) or not rec["token"]:
        return False
    if not isinstance(rec.get("status"), str) \
            or rec["status"] not in _GATE_STATUSES:
        return False
    pid = rec.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if not isinstance(rec.get("host"), str) or not rec["host"]:
        return False
    created, updated = rec.get("created_epoch"), rec.get("updated_epoch")
    if not _gate_epoch_ok(created) or not _gate_epoch_ok(updated):
        return False
    if updated < created:
        return False
    if "at" in rec and not isinstance(rec["at"], str):
        return False
    if "comment_id" in rec and rec["comment_id"] is not None:
        cid = rec["comment_id"]
        if not isinstance(cid, int) or isinstance(cid, bool) or cid <= 0:
            return False
    for key in ("comment_time", "comment_url"):
        if key in rec and rec[key] is not None \
                and not isinstance(rec[key], str):
            return False
    if "resumed_from" in rec and rec["resumed_from"] is not None \
            and rec["resumed_from"] not in _GATE_STATUSES:
        return False
    return True

def _gate_read(path, role=None, event_id=None):
    """(record|None, malformed_bool). Missing file -> (None, False).

    Unparseable JSON and corrupt-field records are both malformed:
    (None, True), so callers fail closed while the file is fresh
    and reclaim only once it is stale by mtime.
    """
    try:
        with open(path) as f:
            rec = json.load(f)
    except FileNotFoundError:
        return None, False
    except (ValueError, OSError):
        return None, True
    if not _gate_record_valid(rec, role, event_id):
        return None, True
    return rec, False

def _pid_alive(pid):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True

def _gate_stale(rec, path, stale_seconds, now=None):
    now = time.time() if now is None else now
    if rec is None or not _gate_record_valid(rec):
        # Malformed/corrupt: age by mtime, fail closed while fresh.
        try:
            return now - os.path.getmtime(path) > stale_seconds
        except OSError:
            return False
    age = now - float(rec["updated_epoch"])
    if age <= stale_seconds:
        return False
    if rec.get("host") != socket.gethostname():
        return True  # pid meaningless across hosts; age decides
    return not _pid_alive(rec.get("pid"))

def _gate_replace(path, token, **updates):
    """Owner-only gate update (token must match); returns record|None."""
    if not isinstance(token, str) or not token:
        return None
    if "status" in updates and updates["status"] not in _GATE_STATUSES:
        return None
    if "comment_id" in updates and updates["comment_id"] is not None:
        cid = updates["comment_id"]
        if not isinstance(cid, int) or isinstance(cid, bool) or cid <= 0:
            return None
    rec, _bad = _gate_read(path)
    if not rec or rec.get("token") != token:
        return None
    rec = {**rec, **updates, "pid": os.getpid(),
           "host": socket.gethostname(), "updated_epoch": time.time(),
           "at": now_vn()}
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".gate-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(rec, f, ensure_ascii=False); f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return rec

def _gate_reclaim(path, role, event_id, stale_seconds):
    """Reclaim a stale/resumable-dead gate under flock.

    Returns (new_record|None, old_record|None): new_record set iff this
    process became the winner by reclaiming.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lock_f = open(path + ".lock", "a+")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX)
        rec, bad = _gate_read(path, role, event_id)
        if rec is None and not bad:
            return None, None  # vanished; caller retries plain create
        resumable_dead = (rec is not None
                          and rec.get("status") in _GATE_RESUMABLE
                          and rec.get("host") == socket.gethostname()
                          and not _pid_alive(rec.get("pid")))
        if not resumable_dead and not _gate_stale(rec, path, stale_seconds):
            return None, rec
        extra = {}
        if rec and rec.get("comment_id"):
            extra = {"comment_id": rec["comment_id"],
                     "comment_time": rec.get("comment_time"),
                     "comment_url": rec.get("comment_url"),
                     "resumed_from": rec.get("status")}
        new = _gate_record(role, event_id, uuid.uuid4().hex,
                           "in-progress", extra)
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        if _gate_write_atomic(path, new):
            return new, rec
        return None, rec
    finally:
        fcntl.flock(lock_f, fcntl.LOCK_UN); lock_f.close()

def acquire_claim_gate(state_dir, role, event_id, token=None,
                       wait_seconds=CLAIM_GATE_WAIT_SECONDS,
                       stale_seconds=CLAIM_GATE_STALE_SECONDS):
    """Atomically win the right to CLAIM/work this (role,event_id).

    Outcome winner: caller owns the gate (record carries token).
    Outcome duplicate/already-done/already-blocked: another wake owns
    or owned it; caller must not post CLAIM or open a PR for the event.
    Losers wait up to wait_seconds for an in-progress winner to reach a
    terminal/resumable state so they can report its comment_id.
    """
    path = claim_gate_path(state_dir, role, event_id)
    if not isinstance(token, str) or not token:
        token = None
    if not _gate_epoch_ok(wait_seconds) and wait_seconds != 0:
        wait_seconds = CLAIM_GATE_WAIT_SECONDS
    if not _gate_epoch_ok(stale_seconds):
        stale_seconds = CLAIM_GATE_STALE_SECONDS
    deadline = time.monotonic() + max(0.0, float(wait_seconds))
    while True:
        mine = _gate_record(role, event_id, token or uuid.uuid4().hex,
                            "in-progress")
        if _gate_write_atomic(path, mine):
            return {"outcome": "winner", "gate_path": path,
                    "record": mine, "reclaimed": False}
        rec, bad = _gate_read(path, role, event_id)
        if rec is None and not bad:
            continue  # released between create-attempt and read
        if rec is not None and token and rec.get("token") == token \
                and rec.get("status") in ("acquired", "in-progress",
                                          *_GATE_RESUMABLE):
            adopted = _gate_replace(path, token, status="in-progress")
            if adopted:
                return {"outcome": "winner", "gate_path": path,
                        "record": adopted, "reclaimed": False,
                        "adopted": True}
        if rec is not None and rec.get("status") in _GATE_TERMINAL:
            return {"outcome": _GATE_TERMINAL[rec["status"]],
                    "gate_path": path, "record": rec, "reclaimed": False}
        new, _old = _gate_reclaim(path, role, event_id, stale_seconds)
        if new is not None:
            return {"outcome": "winner", "gate_path": path,
                    "record": new, "reclaimed": True}
        if time.monotonic() >= deadline:
            rec, _bad = _gate_read(path, role, event_id)
            if rec is not None and rec.get("status") in _GATE_TERMINAL:
                return {"outcome": _GATE_TERMINAL[rec["status"]],
                        "gate_path": path, "record": rec,
                        "reclaimed": False}
            return {"outcome": "duplicate", "gate_path": path,
                    "record": rec, "reclaimed": False,
                    "reason": "claim-gate held by another wake"}
        time.sleep(0.05)

def release_claim_gate(path, token):
    """Release an unposted gate (owner failure before any comment)."""
    if not isinstance(token, str) or not token:
        return False
    rec, _bad = _gate_read(path)
    if rec and rec.get("token") == token \
            and rec.get("status") in ("acquired", "in-progress") \
            and not rec.get("comment_id"):
        try:
            os.unlink(path)
        except OSError:
            pass
        return True
    return False

def update_claim_gate(state_dir, role, event_id, status, comment_id=None):
    """Mark an existing gate terminal/resumable (done/blocked actions)."""
    if status not in _GATE_STATUSES:
        return None
    path = claim_gate_path(state_dir, role, event_id)
    rec, _bad = _gate_read(path, role, event_id)
    if not rec:
        return None
    updates = {"status": status}
    if comment_id:
        updates["comment_id"] = comment_id
    return _gate_replace(path, rec.get("token"), **updates)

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

_EVENT_ID_TOKEN = r"[A-Za-z0-9][A-Za-z0-9._:-]*"
_EVENT_ID_FIELD = re.compile(
    r"^[ ]{0,3}(?:[-*][ \t]+)?`?event_id`?[ \t]*[:=][ \t]*"
    rf"`?({_EVENT_ID_TOKEN})`?(?:[ \t]*[;,].*)?[ \t]*$")
_EVENT_ID_HEADER = re.compile(
    rf"\bevent_id[ \t]*[:=]?[ \t]*`?({_EVENT_ID_TOKEN})`?")

def _marker_regexes(marker, signature, aliases=()):
    markers = MARKER_ALIASES.get(marker, (marker,))
    if marker == "CLAIM":
        markers = ("CLAIM", "ACK + CLAIM", "ACK+CLAIM", "ACK/CLAIM", "ACK")
    patterns = []
    for m in markers:
        for sig in (signature, *aliases):
            patterns += [rf"\[{re.escape(sig)}\]\s+{re.escape(m)}\b",
                         rf"\[{re.escape(m)}\]\s+\[{re.escape(sig)}\]"]
    return [re.compile(r"^[ \t]*(?:" + p + r")") for p in patterns]

def _visible_lines(body):
    """Body lines outside fenced code blocks (quoted traces excluded).

    Both backtick (```) and tilde (~~~) fences count (v1.4.4: a
    tilde-fenced ``event_id:`` line of another event's DONE must not
    false-dedupe, same as backtick). A fence only closes on a run of
    the same character at least as long as the opening run, so a
    backtick line inside a tilde fence (or vice versa) stays quoted.
    """
    fence_char = None
    fence_len = 0
    for line in (body or "").splitlines():
        stripped = line.lstrip()
        marker = None
        for char in ("`", "~"):
            if stripped.startswith(char * 3):
                marker = (char, len(stripped) - len(stripped.lstrip(char)))
                break
        if marker is not None:
            char, run = marker
            if fence_char is None:
                fence_char, fence_len = char, run
                continue
            if char == fence_char and run >= fence_len:
                fence_char, fence_len = None, 0
                continue
        if fence_char is None:
            yield line

def _structured_event_ids(body, marker_regexes):
    """Event ids a comment claims as its OWN identity (v1.4.3).

    Only two structured positions count: an ``event_id: <id>`` field
    line, or ``event_id[: ] <id>`` on the marker header line itself
    (canonical render + short ACK+CLAIM trace). An event_id merely
    mentioned in next_step/free text, a blockquote, a code fence, or
    another event's comment is never the comment's identity, so it
    cannot manufacture a false DONE/CLAIM dedupe hit (Issue #141:
    a sync DONE mentioning the YAVG event in next_step blocked that
    event's claim/heartbeat). Tokens match exactly: a prefix/suffix
    neighbour (``<id>-extra``, ``pre-<id>``) is a different event.
    """
    ids = set()
    for line in _visible_lines(body):
        field = _EVENT_ID_FIELD.match(line)
        if field:
            ids.add(field.group(1))
        elif any(rx.search(line) for rx in marker_regexes):
            header = _EVENT_ID_HEADER.search(line)
            if header:
                ids.add(header.group(1))
    return ids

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
    # v1.4.3: the marker alone is not enough -- the comment's own
    # structured event_id (see _structured_event_ids) must equal the
    # target exactly. Substring presence anywhere in the body no
    # longer counts, so mentions in next_step/quotes/other events
    # cannot false-dedupe, while a true CLAIM/DONE for the same
    # event still blocks fail-closed. Truncated/API-error reads
    # still raise in the backend before any post (unchanged).
    regexes = _marker_regexes(marker, signature, aliases)
    hits = []
    for c in comments:
        body = c.get("body") or ""
        if not any(rx.search(line) for line in _visible_lines(body)
                   for rx in regexes):
            continue
        if event_id in _structured_event_ids(body, regexes):
            hits.append(c)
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


# ---------- CG-1 structured report schema (Issue #141, v1.4.0) ----------
def _field_present(value):
    """Present means real content: whitespace-only is missing (QA FAIL
    PR #185 71188e0). Applies to structured values and body lines alike,
    including lists/dicts whose entries are all whitespace/empty."""
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple)):
        return any(_field_present(v) for v in value)
    if isinstance(value, dict):
        return any(_field_present(k) and _field_present(v)
                   for k, v in value.items())
    return True

def _parse_timestamp(value):
    """Epoch seconds from int/float/numeric-string/ISO-8601, else None.
    Mirrors watchdog _parse_epoch so helper and watchdog agree on what
    a malformed ttl_deadline/next_checkpoint_at is."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(float(text))
        except ValueError:
            pass
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=VN)
        return int(parsed.timestamp())
    return None

def _overhead_measured(overhead):
    """True only with real numeric latency_ms/requests/token_proxy.
    Accepts a dict, a JSON-object string (body-line form), or text with
    ``key: <number>`` pairs; key names without numbers are malformed."""
    values = {}
    if isinstance(overhead, dict):
        values = overhead
    elif isinstance(overhead, str):
        text = overhead.strip()
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            values = parsed
        else:
            for key in ("latency_ms", "requests", "token_proxy"):
                m = re.search(rf"{key}\s*[:=]\s*(-?\d+(?:\.\d+)?)",
                              text)
                if m:
                    values[key] = float(m.group(1))
    errors = []
    for key in ("latency_ms", "requests", "token_proxy"):
        value = values.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or value < 0:
            errors.append(f"overhead_unmeasured:{key}")
    return errors

def _acceptance_map_ok(acceptance):
    """Non-empty mapping with real keys/values; a bare string like
    ``x`` is malformed, a JSON-object string (body-line form) parses."""
    if isinstance(acceptance, str):
        try:
            acceptance = json.loads(acceptance.strip())
        except ValueError:
            return False
    return isinstance(acceptance, dict) and bool(acceptance) and all(
        _field_present(k) and _field_present(v)
        for k, v in acceptance.items())

def parse_body_fields(body):
    """``field: value`` lines from a report body (helper-rendered form)."""
    fields = {}
    for line in (body or "").splitlines():
        if ":" not in line:
            continue
        name, _, value = line.partition(":")
        name = name.strip().strip("-*` ").lower()
        if name and value.strip() and name not in fields:
            fields[name] = value.strip()
    return fields

def progress_fingerprint(fields):
    parts = []
    for name in _PROGRESS_FIELDS:
        value = fields.get(name)
        if isinstance(value, (list, tuple)):
            value = ",".join(str(v) for v in value)
        parts.append(f"{name}={str(value or '').strip()}")
    return hashlib.sha256("|".join(parts).encode()).hexdigest()

def validate_report_fields(action, fields, now_epoch=None):
    """Return list of schema errors; empty means the report may post.

    v1.4.2 (heartbeat-bypass enforcement): a ttl_deadline /
    next_checkpoint_at that parses but is already in the past is
    ``stale_field:<name>``, and a checkpoint after the TTL is
    ``malformed_field:next_checkpoint_at_after_ttl_deadline``.  Both are
    refused before anything is posted or rung, so a heartbeat carrying
    a wrong/past time can never be sent through the canonical path
    (manual API comments remain possible by construction; the watchdog
    side rejects those without extending the lease)."""
    errors = []
    for name in REQUIRED_FIELDS.get(action, ()):
        # duplicate_sources may legitimately be [] (zero duplicates);
        # it must be present and a list, not non-empty.
        if name == "duplicate_sources":
            value = fields.get(name)
            if not isinstance(value, (list, tuple, str)) \
                    or (isinstance(value, str) and not value.strip()) \
                    or (isinstance(value, (list, tuple)) and value
                        and not _field_present(value)):
                errors.append(f"missing_field:{name}")
            continue
        if not _field_present(fields.get(name)):
            errors.append(f"missing_field:{name}")
    parsed_times = {}
    for name in ("ttl_deadline", "next_checkpoint_at"):
        value = fields.get(name)
        if _field_present(value):
            parsed = _parse_timestamp(value)
            if parsed is None:
                errors.append(f"malformed_field:{name}")
            else:
                parsed_times[name] = parsed
    if parsed_times:
        now_s = int(time.time()) if now_epoch is None else int(now_epoch)
        for name, parsed in parsed_times.items():
            if parsed <= now_s:
                errors.append(f"stale_field:{name}")
        ttl = parsed_times.get("ttl_deadline")
        checkpoint = parsed_times.get("next_checkpoint_at")
        if ttl is not None and checkpoint is not None \
                and checkpoint > ttl:
            errors.append(
                "malformed_field:next_checkpoint_at_after_ttl_deadline")
    target = fields.get("target_files")
    if _field_present(target):
        if isinstance(target, (list, tuple)):
            if not [t for t in target if str(t).strip()]:
                errors.append("empty_field:target_files")
        elif not str(target).strip("[] ,"):
            errors.append("empty_field:target_files")
    if action == "done":
        for name in ("duplicate_attempts", "card_count_routine"):
            value = fields.get(name)
            if _field_present(value):
                try:
                    if int(value) < 0 or str(value).strip() != str(int(value)):
                        raise ValueError
                except (TypeError, ValueError):
                    errors.append(f"malformed_field:{name}")
        overhead = fields.get("overhead")
        if _field_present(overhead):
            errors.extend(_overhead_measured(overhead))
        acceptance = fields.get("acceptance_map")
        if _field_present(acceptance) and not _acceptance_map_ok(acceptance):
            errors.append("malformed_field:acceptance_map")
    if action == "claim":
        pickup = fields.get("pickup_seconds")
        late = fields.get("late_pickup_report")
        if pickup not in (None, ""):
            try:
                pickup_s = float(pickup)
            except (TypeError, ValueError):
                errors.append("malformed_field:pickup_seconds")
                pickup_s = None
            if pickup_s is not None and pickup_s > 60:
                if not isinstance(late, dict):
                    errors.append("missing_field:late_pickup_report")
                else:
                    for name in LATE_PICKUP_FIELDS:
                        if not _field_present(late.get(name)):
                            errors.append(
                                f"missing_field:late_pickup_report.{name}")
    return errors

def render_report_body(action, signature, issue, event_id, fields):
    """Deterministic CLAIM/HEARTBEAT/DONE body from structured fields."""
    marker, _ = ACTIONS[action]
    lines = [f"[{signature}] {marker} — Issue #{issue}",
             f"event_id: {event_id}"]
    for name in REQUIRED_FIELDS.get(action, ()):
        value = fields.get(name)
        if isinstance(value, (list, tuple)):
            value = "[" + ", ".join(str(v) for v in value) + "]"
        elif isinstance(value, dict):
            value = json.dumps(value, ensure_ascii=False, sort_keys=True)
        lines.append(f"{name}: {value}")
    for name in ("wake_source", "pickup_seconds", "pr", "head", "base",
                 "ci", "bell_claim", "bell_done", "eta"):
        if _field_present(fields.get(name)):
            lines.append(f"{name}: {fields[name]}")
    late = fields.get("late_pickup_report")
    if isinstance(late, dict):
        lines.append("LATE_PICKUP_REPORT:")
        for name in LATE_PICKUP_FIELDS:
            lines.append(f"{name}: {late.get(name)}")
    if action == "heartbeat":
        lines.append(
            f"progress_fingerprint: {progress_fingerprint(fields)}")
    return "\n".join(lines)

def continuation_check(store, event_id):
    """CG-2 end-of-run gate over helper state records.

    Clean only when PR/DONE/BLOCKED/NEEDS_HELP is complete for the
    event, or an accepted heartbeat recorded progress after CLAIM.
    ACK/CLAIM alone (or no record) is an open incident.
    """
    state = store.load_state()
    records = state.get("records", {})
    done_actions = [a for a in ("done", "blocked", "needs-help", "pr")
                    if records.get(f"{event_id}:{a}", {}).get(
                        "status") == "complete"]
    heartbeats = [k for k, v in records.items()
                  if k.startswith(f"{event_id}:heartbeat:")
                  and v.get("status") == "complete"]
    claim = records.get(f"{event_id}:claim", {})
    if done_actions:
        return {"status": "complete", "event_id": event_id,
                "continuation": "clean", "closed_by": done_actions[0],
                "helper_version": VERSION}
    if heartbeats:
        return {"status": "complete", "event_id": event_id,
                "continuation": "progress-recorded",
                "heartbeats": len(heartbeats),
                "helper_version": VERSION}
    return {"status": "continuation-incident", "event_id": event_id,
            "continuation": "claim-only-silence" if claim else "no-claim",
            "ping_required": True, "helper_version": VERSION,
            "reason": "run may not end cleanly on ACK/CLAIM alone; "
                      "record progress heartbeat, PR, DONE, BLOCKED "
                      "or NEEDS_HELP first"}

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
    bell_message = f"agent-event {role} {bell_event} issue-{args.issue}"
    result = {"helper_version": VERSION, "helper_log_id": log_id, "action": args.action,
              "role": role, "signature": signature,
              "issue": args.issue, "event_id": args.event_id, "wake_source": args.wake_source,
              "bell_branch": bell_branch, "bell_message_expected": bell_message,
              "duplicate": False, "dry_run": args.dry_run, "mock": args.mock}

    if args.dry_run:
        result.update(status="dry-run",
                      plan=["validate structured report fields (CG-1)",
                            "claim only: acquire atomic local claim-gate "
                            f"(role+event_id in {CLAIM_GATE_DIR}/); loser "
                            "exits duplicate without posting",
                  f"list recent {RECENT_WINDOW} comments issue #{args.issue} (tail window, HP-1)",
                            f"dedupe marker '[{signature}] {marker}' + event_id",
                            "post comment (skip if exists)",
                            f"ring bell {bell_branch} EVENT.txt event={bell_event} "
                            f"message '{bell_message}'",
                            "verify comment id + bell head/message", "append log"])
        store.log({**result, "step": "dry-run"})
        print(json.dumps(result, ensure_ascii=False, indent=1)); return 0

    fields = None
    if getattr(args, "fields_file", None):
        fields = json.load(open(args.fields_file))
    elif getattr(args, "fields_json", None):
        try:
            fields = json.loads(args.fields_json)
        except ValueError as e:
            raise HelperError(f"--fields-json invalid JSON ({e}); refusing")
    if fields is not None and not isinstance(fields, dict):
        raise HelperError("structured fields must be a JSON object; refusing")
    if fields is not None:
        if fields.get("event_id") not in (None, args.event_id):
            raise HelperError("fields event_id does not match --event-id; "
                              "refusing to post/ring")
        errors = validate_report_fields(args.action, fields)
        if errors:
            raise HelperError(
                f"{args.action} schema rejected, nothing posted: "
                + ", ".join(errors))
        body = render_report_body(args.action, signature, args.issue,
                                  args.event_id, fields)
        result["fields_validated"] = True
    else:
        body = open(args.body_file).read().strip() if args.body_file else (args.body or "")
        if args.action in REQUIRED_FIELDS:
            errors = validate_report_fields(
                args.action, parse_body_fields(body))
            if errors:
                raise HelperError(
                    f"{args.action} schema rejected, nothing posted: "
                    + ", ".join(errors)
                    + "; use --fields-json/--fields-file or full "
                      "field lines")
            result["fields_validated"] = True
    if args.action == "heartbeat":
        hb_fields = fields if fields is not None else parse_body_fields(body)
        fingerprint = progress_fingerprint(hb_fields)
        result["progress_fingerprint"] = fingerprint
        key = f"{args.event_id}:heartbeat:{fingerprint[:16]}"
        if "progress_fingerprint:" not in body:
            body += f"\nprogress_fingerprint: {fingerprint}"
    if args.action == "claim" and "wake_source" not in body:
        # v1.3.1: the ACK/CLAIM the helper posts always carries an
        # explicit wake_source (source + seq + wake time when the
        # caller passes them), or "unknown" when it does not.
        body += f"\n- wake_source: {args.wake_source or 'unknown'}"
    if f"[{signature}] {marker}" not in body or args.event_id not in \
            _structured_event_ids(body, _marker_regexes(marker, signature)):
        raise HelperError(f"body must contain '[{signature}] {marker}' and "
                          f"structured event_id {args.event_id} (event_id "
                          "field line or marker header, not a mention)")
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

    # Atomic local claim-gate (v1.5.0): exactly one concurrent wake
    # (hook vs cron) wins the right to CLAIM/work this event; losers
    # exit duplicate here, before any GitHub read/post or PR work.
    gate = None
    if args.action == "claim":
        gate = acquire_claim_gate(
            args.state_dir, role, args.event_id,
            token=getattr(args, "claim_gate_token", None),
            wait_seconds=getattr(args, "claim_gate_wait_seconds",
                                 CLAIM_GATE_WAIT_SECONDS),
            stale_seconds=getattr(args, "claim_gate_stale_seconds",
                                  CLAIM_GATE_STALE_SECONDS))
        grec = gate.get("record") or {}
        result["claim_gate"] = {"outcome": gate["outcome"],
                                "reclaimed": bool(gate.get("reclaimed")),
                                "adopted": bool(gate.get("adopted"))}
        if gate["outcome"] != "winner":
            result.update(status=("duplicate-claim-gate"
                                  if gate["outcome"] == "duplicate"
                                  else gate["outcome"]),
                          duplicate=True,
                          comment_id=grec.get("comment_id"),
                          comment_source="claim-gate",
                          reason=gate.get("reason") or
                          "another wake holds/held the claim-gate for "
                          "this role+event_id; no CLAIM/PR posted")
            store.log({**result, "step": "claim-gate-duplicate"})
            print(json.dumps(result, ensure_ascii=False, indent=1))
            return 0
        gate_token = grec.get("token")
    def gate_update(status, comment_id=None):
        if gate is not None:
            _gate_replace(gate["gate_path"], gate_token, status=status,
                          **({"comment_id": comment_id} if comment_id
                             else {}))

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
            prior = [v for k, v in state["records"].items()
                     if k.startswith(f"{args.event_id}:heartbeat:")
                     and v.get("status") == "complete"]
            if any(v.get("progress_fingerprint") ==
                   result["progress_fingerprint"] for v in prior):
                raise HelperError(
                    "heartbeat progress unchanged (fingerprint already "
                    "recorded); refusing to post a heartbeat that does "
                    "not extend the lease")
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
            gate_update("already-done")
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
            gate_update("complete")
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
                gate_update("already-done", done_hits[0]["id"])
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
                gate_update("already-blocked", blocked_hits[0]["id"])
                store.log({**result, "step": "claim-after-blocked-blocked"})
                print(json.dumps(result, ensure_ascii=False, indent=1))
                return 0
        hits = find_existing(comments, marker, args.event_id, signature, LEGACY_SIGNATURES.get(role, ()))
        if args.action == "heartbeat":
            if find_existing(comments, "DONE", args.event_id, signature,
                             LEGACY_SIGNATURES.get(role, ())):
                raise HelperError(
                    "DONE already exists for this event_id; heartbeat "
                    "after DONE refused, nothing posted")
            claim_rec = state["records"].get(f"{args.event_id}:claim", {})
            if claim_rec.get("status") != "complete" and not find_existing(
                    comments, "CLAIM", args.event_id, signature,
                    LEGACY_SIGNATURES.get(role, ())):
                raise HelperError(
                    "no CLAIM record/comment for this event_id; "
                    "heartbeat before CLAIM refused, nothing posted")
            hits = [c for c in hits
                    if result["progress_fingerprint"] in (c.get("body") or "")]
            if hits:
                raise HelperError(
                    "heartbeat progress unchanged (fingerprint already "
                    f"on comment {hits[0]['id']}); refusing to post")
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
            gate_update("comment-posted", posted["id"])
            rec = {**rec, "comment_id": posted["id"], "comment_time": posted["created_at"],
                   "comment_url": posted["html_url"], "status": "comment-posted",
                   "role": role}
            state["records"][key] = rec; store.save_state(state)  # partial state before bell
            store.log({**result, "step": "comment-posted"})

        # 2) bell (idempotent; repairs comment-without-bell on rerun).
        # Heartbeat is comment-only: ringing would overwrite the claim
        # milestone in EVENT.txt and manufacture bell-trace progress.
        if args.action == "heartbeat":
            verified = phase("verify_comment",
                             lambda: backend.get_comment(
                                 args.issue, result["comment_id"]))
            assert verified and verified.get("id") == result["comment_id"], \
                "comment verify failed"
            result.update(bell_source="not-rung-heartbeat",
                          status="complete")
            state["records"][key] = {
                **state["records"].get(key, {}),
                "comment_id": result["comment_id"],
                "comment_time": result.get("comment_time"),
                "comment_url": result.get("comment_url"),
                "progress_fingerprint": result["progress_fingerprint"],
                "status": "complete", "helper_log_id": log_id,
                "role": role}
            store.save_state(state)
            store.log({**result, "step": "complete"})
            print(json.dumps(result, ensure_ascii=False, indent=1))
            return 0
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
                gate_update("bell-pending", result["comment_id"])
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
        if gate is not None:
            gate_update("complete", result["comment_id"])
        elif args.action in ("done", "blocked"):
            update_claim_gate(args.state_dir, role, args.event_id,
                              "done" if args.action == "done"
                              else "already-blocked",
                              result["comment_id"])
        store.log({**result, "step": "complete"})
        print(json.dumps(result, ensure_ascii=False, indent=1)); return 0
    except Exception:
        # Winner failed before posting: release the gate so a retry
        # wake can win instead of waiting out the stale window. If a
        # comment already posted, gate stays resumable (comment_id).
        if gate is not None and not result.get("comment_id"):
            release_claim_gate(gate["gate_path"], gate_token)
        raise
    finally:
        fcntl.flock(lock_f, fcntl.LOCK_UN); lock_f.close()

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",
                   choices=sorted(ACTIONS) + ["expectation",
                                              "continuation-check",
                                              "claim-gate"])
    p.add_argument("--issue", type=int)
    p.add_argument("--event-id")
    p.add_argument("--body-file"); p.add_argument("--body")
    p.add_argument("--fields-file", help="JSON file of structured "
                   "report fields (CG-1)")
    p.add_argument("--fields-json", help="JSON object of structured "
                   "report fields (CG-1)")
    p.add_argument("--role", default=DEFAULT_ROLE,
                   help="worker role: gameplay|presentation|platform|qa|content|flex "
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
    p.add_argument("--claim-gate-token",
                   help="claim only: token printed by a prior claim-gate "
                        "win for this role+event_id (adopt own gate)")
    p.add_argument("--claim-gate-wait-seconds", type=float,
                   default=CLAIM_GATE_WAIT_SECONDS,
                   help="claim: loser wait for winner (default %(default)s)")
    p.add_argument("--claim-gate-stale-seconds", type=float,
                   default=CLAIM_GATE_STALE_SECONDS,
                   help="dead-owner gate reclaim age (default %(default)s)")
    p.add_argument("--allow-bootstrap", action="store_true",
                   help="done only: claim predates helper (logged)")
    args = p.parse_args()
    try:
        if args.action == "expectation":
            return run_expectation(args)
        if args.action == "continuation-check":
            if not args.event_id:
                raise HelperError("--event-id required for "
                                  "continuation-check")
            role = args.role or DEFAULT_ROLE
            if role not in ROLES:
                raise HelperError(f"unknown role {role!r}; expected "
                                  f"one of {sorted(ROLES)}")
            outcome = continuation_check(
                Store(args.state_dir, role), args.event_id)
            print(json.dumps(outcome, ensure_ascii=False, indent=1))
            return 0 if outcome["status"] == "complete" else 6
        if args.action == "claim-gate":
            if not args.event_id:
                raise HelperError("--event-id required for claim-gate")
            role = args.role or DEFAULT_ROLE
            if role not in ROLES:
                raise HelperError(f"unknown role {role!r}; expected "
                                  f"one of {sorted(ROLES)}")
            # Immediate decision by default for hook/cron wakes: the
            # caller explicitly passes --claim-gate-wait-seconds to
            # wait for an in-progress winner instead.
            wait = args.claim_gate_wait_seconds
            if wait == CLAIM_GATE_WAIT_SECONDS:
                wait = 0
            gate = acquire_claim_gate(
                args.state_dir, role, args.event_id,
                token=args.claim_gate_token, wait_seconds=wait,
                stale_seconds=args.claim_gate_stale_seconds)
            rec = gate.get("record") or {}
            out = {"status": gate["outcome"], "role": role,
                   "event_id": args.event_id,
                   "duplicate": gate["outcome"] != "winner",
                   "reclaimed": bool(gate.get("reclaimed")),
                   "comment_id": rec.get("comment_id")}
            if gate["outcome"] == "winner":
                # Winner must pass this token to claim (adopt) and is
                # the only wake allowed to do the work / open a PR.
                out["claim_gate_token"] = rec.get("token")
                _gate_replace(gate["gate_path"], rec.get("token"),
                              status="acquired")
                print(json.dumps(out, ensure_ascii=False, indent=1))
                return 0
            out["reason"] = gate.get("reason") or \
                "another wake holds/held the claim-gate; exit duplicate, " \
                "do not CLAIM or open a PR for this event"
            print(json.dumps(out, ensure_ascii=False, indent=1))
            return 7
        if args.issue is None or not args.event_id:
            raise HelperError("--issue and --event-id required for "
                              "claim/done/blocked/needs-help/pr")
        return run(args)
    except HelperError as e:
        print(json.dumps({"status": "error", "error": str(e)}, ensure_ascii=False)); return 2

if __name__ == "__main__":
    sys.exit(main())
