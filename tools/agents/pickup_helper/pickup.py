#!/usr/bin/env python3
"""Pickup helper pilot: one command from pointer/event_id to a posted CLAIM.

Canonical interface (frozen in docs/agents/pickup-helper-pilot.md):

    python3 tools/agents/pickup_helper/pickup.py claim \
        --role presentation --issue 259 \
        --event-id <event> --assign-comment-id <id> \
        [--wake-at <iso8601-with-tz>] [--wake-source <text>] \
        [--current-step <text>] [--expect-fence <int>] \
        [--target-files <path,path,...>] [--dry-run]

Design rules:
- ACK-first: the ``ack`` subcommand posts a skeleton ACK from the
  pointer alone (one fetch, scoped dedupe) before any deep read
  (STATUS body, issue tail, topic/contract); the canonical CLAIM
  addendum follows within 180 seconds of the assignment. Audit
  2026-12-28 (Issue #315): wake was 22-66s but event->CLAIM
  145-180s because deep reads preceded CLAIM, and parallel
  triggers produced duplicate CLAIM attempts; ACK-first plus
  the shared lock/dedupe makes the first trigger win visibly.
- Fetch exactly the assignment comment by pointer id (one request), never
  scan the whole issue as the normal path. Dedupe is scoped to comments
  since the assignment timestamp, bounded pages.
- Strict-validate the assignment before any write. Every malformed class
  fails closed with zero writes and one strict-JSON line on stdout.
- Idempotent: an existing CLAIM for the same role/event returns
  ``already_claimed`` with zero writes. A cross-process file lock plus a
  canonical recheck means two concurrent runs post at most one CLAIM.
- Unknown post outcome (timeout/crash after post) rechecks GitHub before
  any retry; it never posts a second CLAIM blindly. GitHub is the source
  of truth; any local ledger is only a cache (this pilot keeps none).
- The only production transport is the approved Composio helper. A
  confirmation card (``userConfirmationRequired``) stops the run with
  ``stop_no_retry_other_route``; no other route is ever tried.
- ``--dry-run`` is zero-write: no CLAIM post, no bell, no ledger/state
  mutation. It only fetches, validates, dedupes and renders.
- The 60 second ACK/CLAIM threshold is never lowered here. Pickup over
  60 seconds renders a LATE_PICKUP_REPORT with measured segments and
  explicit unknowns.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

ROLE_LABELS = {
    "presentation": "Dev-Presentation",
    "gameplay": "Dev-Gameplay",
    "platform": "Dev-Platform",
    "qa": "QA",
    "content": "Character/Content",
    "lead": "Lead",
    "flex": "Flex",
}
ASSIGNMENT_KEYS = {
    "role", "issue", "event_id", "work_key", "fence", "head",
    "checkpoint", "deadline", "target_files", "assign_comment_id",
    "assign_at",
}
EVENT_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,159}$")
WORK_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9:._-]{2,199}$")
HEAD_RE = re.compile(r"^[0-9a-f]{40}$")
PATH_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
MAX_FENCE = 1_000_000
MAX_TARGETS = 50
MAX_DEDUPE_COMMENTS = 100
# Verified-safe page size first (per_page=20 with large bodies was
# truncated by Composio in the live canary, DONE 8125305549); on a
# truncated page the scan restarts at a smaller size, bounded.
DEDUPE_PAGE_SIZES = (5, 2, 1)
PICKUP_THRESHOLD_S = 60
ACK_ADDENDUM_S = 180


class FailClosed(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class CardStop(Exception):
    pass


class UnknownOutcome(Exception):
    pass


def _strict_int(value, lo, hi, field):
    if isinstance(value, bool) or not isinstance(value, int):
        raise FailClosed(f"wrong_type:{field}")
    if value < lo or value > hi:
        raise FailClosed(f"out_of_range:{field}")
    return value


def _strict_str(value, field, max_len=500):
    if not isinstance(value, str) or not value or len(value) > max_len:
        raise FailClosed(f"wrong_type:{field}")
    if any(ord(ch) < 0x20 for ch in value):
        raise FailClosed(f"control_char:{field}")
    return value


def parse_ts(value, field):
    if not isinstance(value, str):
        raise FailClosed(f"wrong_type:{field}")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise FailClosed(f"bad_timestamp:{field}")
    if dt.tzinfo is None:
        raise FailClosed(f"naive_timestamp:{field}")
    return dt


def validate_target_files(value):
    if not isinstance(value, list) or not value or len(value) > MAX_TARGETS:
        raise FailClosed("wrong_type:target_files")
    seen = set()
    for item in value:
        if not isinstance(item, str) or not item or len(item) > 300:
            raise FailClosed("wrong_type:target_files[]")
        if item.startswith("/") or item.startswith("~"):
            raise FailClosed("absolute_path:target_files[]")
        parts = item.split("/")
        if any(part in ("", ".", "..") for part in parts):
            raise FailClosed("dotdot_path:target_files[]")
        if not PATH_RE.match(item):
            raise FailClosed("bad_path:target_files[]")
        if item in seen:
            raise FailClosed("duplicate:target_files[]")
        seen.add(item)
    return list(value)


def validate_assignment(obj, expect_role=None, expect_event=None,
                        expect_issue=None, expect_fence=None):
    """Strict-validate an assignment dict. Raises FailClosed, zero writes."""
    if not isinstance(obj, dict):
        raise FailClosed("wrong_type:assignment")
    keys = set(obj.keys())
    # "base" (merge base SHA) is optional: QA verdict ASSIGNs carry
    # head: + base:; sync ASSIGNs may carry neither base nor pr.
    if not ASSIGNMENT_KEYS <= keys <= ASSIGNMENT_KEYS | {"base"}:
        missing = sorted(ASSIGNMENT_KEYS - keys)
        extra = sorted(keys - ASSIGNMENT_KEYS - {"base"})
        raise FailClosed(f"schema_keys:missing={missing},extra={extra}")
    role = _strict_str(obj["role"], "role", 40)
    if role not in ROLE_LABELS:
        raise FailClosed("unknown_role")
    if expect_role is not None and role != expect_role:
        raise FailClosed("wrong_role")
    issue = _strict_int(obj["issue"], 1, 10_000_000, "issue")
    if expect_issue is not None and issue != expect_issue:
        raise FailClosed("wrong_issue")
    event_id = _strict_str(obj["event_id"], "event_id", 160)
    if not EVENT_RE.match(event_id):
        raise FailClosed("bad_event_id")
    if expect_event is not None and event_id != expect_event:
        raise FailClosed("wrong_event")
    work_key = _strict_str(obj["work_key"], "work_key", 200)
    if not WORK_KEY_RE.match(work_key):
        raise FailClosed("bad_work_key")
    fence = _strict_int(obj["fence"], 1, MAX_FENCE, "fence")
    if expect_fence is not None:
        expected = _strict_int(expect_fence, 1, MAX_FENCE, "expect_fence")
        if fence != expected:
            raise FailClosed(
                f"stale_fence:assign={fence},expected={expected}")
    head = _strict_str(obj["head"], "head", 40)
    if not HEAD_RE.match(head):
        raise FailClosed("bad_head")
    base = None
    if "base" in obj:
        base = _strict_str(obj["base"], "base", 40)
        if not HEAD_RE.match(base):
            raise FailClosed("bad_base")
    checkpoint = parse_ts(obj["checkpoint"], "checkpoint")
    deadline = parse_ts(obj["deadline"], "deadline")
    assign_at = parse_ts(obj["assign_at"], "assign_at")
    if not (assign_at <= checkpoint < deadline):
        raise FailClosed("timestamp_order")
    assign_comment_id = _strict_int(
        obj["assign_comment_id"], 1, 10**15, "assign_comment_id")
    target_files = validate_target_files(obj["target_files"])
    result = {
        "role": role, "issue": issue, "event_id": event_id,
        "work_key": work_key, "fence": fence, "head": head,
        "checkpoint": checkpoint, "deadline": deadline,
        "assign_at": assign_at, "assign_comment_id": assign_comment_id,
        "target_files": target_files,
    }
    if base is not None:
        result["base"] = base
    return result


def _strict_sha(value, field):
    value = _strict_str(value, field, 40)
    if not HEAD_RE.match(value):
        raise FailClosed(f"bad_{field}")
    return value


def assert_exact_head_base(expected_head, actual_head,
                           expected_base=None, actual_base=None):
    """Assert exact head SHA and merge base before a verdict/write.

    Any changed head or base, a missing base when one is expected,
    or a malformed SHA fails closed; callers must not write (zero
    writes) when this raises. Returns the asserted pair.
    """
    expected_head = _strict_sha(expected_head, "expected_head")
    actual_head = _strict_sha(actual_head, "actual_head")
    if actual_head != expected_head:
        raise FailClosed(
            f"exact_head_mismatch:expected={expected_head},"
            f"actual={actual_head}")
    if expected_base is not None:
        expected_base = _strict_sha(expected_base, "expected_base")
        if actual_base is None:
            raise FailClosed("merge_base_missing")
        actual_base = _strict_sha(actual_base, "actual_base")
        if actual_base != expected_base:
            raise FailClosed(
                f"merge_base_mismatch:expected={expected_base},"
                f"actual={actual_base}")
    elif actual_base is not None:
        actual_base = _strict_sha(actual_base, "actual_base")
    return {"head": actual_head, "base": actual_base}


_FIELD_RE = {
    name: re.compile(rf"^{name}:\s*(\S+)\s*$", re.MULTILINE)
    for name in ("event_id", "work_key", "assignment_key", "head",
                 "main", "base", "fence", "checkpoint", "deadline")
}
_ROLE_LINE_RE = re.compile(r"^role:\s*(.+?)\s*$", re.MULTILINE)
_TARGET_LINE_RE = re.compile(r"^target_files:\s*\[(.*)\]\s*$", re.MULTILINE)
_TARGET_PROSE_RE = re.compile(r"^target_files:\s*(\S.*)$", re.MULTILINE)
_BULLET_PATH_RE = re.compile(r"^- ((?:[A-Za-z0-9._-]+/)+[A-Za-z0-9._-]+)\s*$",
                             re.MULTILINE)
_LABEL_TO_ROLE = {label: role for role, label in ROLE_LABELS.items()}


def parse_assign_body(body, issue, assign_comment_id, assign_at_iso,
                      target_files_fallback=None, work_key_fallback=None):
    """Parse a Lead ASSIGN comment body into an assignment dict.

    Only the frozen header fields plus target_files (inline list or the
    bullet list of repo paths) are read. Anything missing or ambiguous
    fails closed; the caller strict-validates the result.
    """
    if not isinstance(body, str) or not body:
        raise FailClosed("empty_assign_body")
    fields = {}
    for name, pattern in _FIELD_RE.items():
        matches = pattern.findall(body)
        if name in ("work_key", "assignment_key", "head", "main",
                    "base"):
            # Current Lead ASSIGNs may carry assignment_key instead of
            # work_key (e.g. 8123160442), or both with different
            # values. At most one of each; resolved below.
            if len(matches) > 1:
                raise FailClosed(f"assign_field_count:{name}={len(matches)}")
            if matches:
                fields[name] = matches[0]
            continue
        if len(matches) != 1:
            raise FailClosed(f"assign_field_count:{name}={len(matches)}")
        fields[name] = matches[0]
    work_key = (fields.get("work_key") or fields.get("assignment_key")
                or work_key_fallback)
    if not work_key:
        raise FailClosed("missing:work_key")
    # Exact head: head: and/or main: (real sync ASSIGNs such as
    # 8125223889 carry main: only; current Lead ASSIGNs such as
    # 8138617550 carry both). Both present with the same SHA is
    # accepted as that exact head; both present with different
    # SHAs, neither, or a duplicate of either is ambiguous and
    # fails closed with zero writes; the value itself is
    # strict-validated as a 40-hex head by validate_assignment.
    head_values = [fields[name] for name in ("head", "main")
                   if name in fields]
    if not head_values:
        raise FailClosed("assign_field_count:head_main=0")
    if len(set(head_values)) != 1:
        raise FailClosed("head_main_mismatch")
    fields["head"] = head_values[0]
    role_matches = _ROLE_LINE_RE.findall(body)
    if len(role_matches) != 1:
        raise FailClosed(f"assign_field_count:role={len(role_matches)}")
    role_label = role_matches[0].strip()
    role = _LABEL_TO_ROLE.get(role_label, role_label)
    try:
        fence = int(fields["fence"])
    except ValueError:
        raise FailClosed("bad_fence")
    if str(fence) != fields["fence"]:
        raise FailClosed("bad_fence")
    target_files = None
    inline = _TARGET_LINE_RE.findall(body)
    if len(inline) == 1 and inline[0].strip():
        target_files = [p.strip() for p in inline[0].split(",")]
    elif len(inline) > 1:
        raise FailClosed("assign_field_count:target_files")
    else:
        prose = [m.strip() for m in _TARGET_PROSE_RE.findall(body)
                 if not m.strip().startswith("[")]
        paths = []
        for line in prose:
            for token in re.split(r"[,\s]+", line):
                token = token.strip("`'\"")
                if "/" in token and "." in token.rsplit("/", 1)[-1]:
                    paths.append(token)
        if paths:
            target_files = paths
    if not target_files:
        bullets = _BULLET_PATH_RE.findall(body)
        # Keep only paths that look like files (have an extension).
        target_files = [p for p in bullets
                        if "." in p.rsplit("/", 1)[-1]]
    if not target_files:
        # Real Lead ASSIGNs (e.g. read-only QA verdict 8121475941) may
        # carry no target_files line at all. The caller may then supply
        # the canonical list from the pointer/STATUS via
        # --target-files; without it this still fails closed.
        if target_files_fallback:
            target_files = list(target_files_fallback)
        else:
            raise FailClosed("missing:target_files")
    parsed = {
        "role": role, "issue": issue, "event_id": fields["event_id"],
        "work_key": work_key, "fence": fence,
        "head": fields["head"], "checkpoint": fields["checkpoint"],
        "deadline": fields["deadline"], "target_files": target_files,
        "assign_comment_id": assign_comment_id,
        "assign_at": assign_at_iso,
    }
    if "base" in fields:
        parsed["base"] = fields["base"]
    return parsed


def _strip_quoted_and_fenced(body):
    """Drop fenced code blocks and blockquote lines (R1)."""
    kept, fence = [], None
    for line in body.splitlines():
        stripped = line.lstrip()
        marker = None
        for token in ("```", "~~~"):
            if stripped.startswith(token):
                marker = token
                break
        if fence is not None:
            if marker == fence:
                fence = None
            continue
        if marker is not None:
            fence = marker
            continue
        if stripped.startswith(">"):
            continue
        kept.append(line)
    return kept


def _find_existing_marker(comments, role, event_id, marker, fence=None):
    label = ROLE_LABELS[role]
    header_re = re.compile(rf"^\[{re.escape(label)}\] {marker}\b")
    event_re = re.compile(rf"^event_id:\s*{re.escape(event_id)}\s*$")
    fence_re = re.compile(r"^fence:\s*(\d+)\s*$")
    for comment in comments:
        if not isinstance(comment, dict):
            continue
        body = comment.get("body")
        if not isinstance(body, str) or not body:
            continue
        lines = _strip_quoted_and_fenced(body)
        first = next((ln.strip() for ln in lines if ln.strip()), "")
        if not header_re.match(first):
            continue
        if not any(event_re.match(ln.strip()) for ln in lines[1:]):
            continue
        if fence is not None:
            fences = [int(m.group(1)) for ln in lines
                      if (m := fence_re.match(ln.strip()))]
            if fences and fence not in fences:
                continue
        return comment
    return None


def find_existing_claim(comments, role, event_id, fence=None):
    """Structured-marker dedupe only (R1).

    A comment counts as an existing CLAIM only when its first non-empty
    line (outside quotes/code fences) is the canonical
    ``[Label] CLAIM`` header and a later bare line is exactly
    ``event_id: <event>``. Quoted, fenced or DONE-quoting-CLAIM text
    never matches, and there is no substring matching.
    """
    return _find_existing_marker(comments, role, event_id, "CLAIM", fence)


def find_existing_ack(comments, role, event_id):
    """Existing skeleton ACK for the same role/event, or None."""
    return _find_existing_marker(comments, role, event_id, "ACK")


def render_ack(role, issue, event_id, assign_comment_id, wake_source,
               pickup_seconds):
    """Skeleton ACK posted before any deep read (ACK-first).

    Deliberately carries only pointer facts the wake already has:
    no target_files/head/fence claim, so it can never be mistaken
    for the canonical CLAIM addendum that must follow within
    ACK_ADDENDUM_S seconds of the assignment.
    """
    label = ROLE_LABELS[role]
    lines = [
        f"[{label}] ACK \u2014 Issue #{issue}",
        "",
        f"event_id: {event_id}",
        f"role: {label}",
        f"assign_comment: {assign_comment_id}",
        f"wake_source: {wake_source}",
        f"pickup_seconds: {pickup_seconds}",
        "ack_kind: skeleton_before_deep_reads",
        f"claim_addendum_due_seconds: {ACK_ADDENDUM_S}",
    ]
    if pickup_seconds > PICKUP_THRESHOLD_S:
        lines.append(
            "LATE_PICKUP_REPORT: skeleton ACK over 60s threshold; "
            "full segments follow in the CLAIM addendum")
    return "\n".join(lines) + "\n"


def render_claim(assignment, wake_at, wake_source, current_step,
                 segments, pickup_seconds):
    a = assignment
    label = ROLE_LABELS[a["role"]]
    lines = [
        f"[{label}] CLAIM — Issue #{a['issue']}",
        "",
        f"event_id: {a['event_id']}",
        f"role: {label}",
        f"work_key: {a['work_key']}",
        f"fence: {a['fence']}",
        f"assign_comment: {a['assign_comment_id']}",
        "target_files: [" + ", ".join(a["target_files"]) + "]",
        f"ttl_deadline: {a['deadline'].isoformat()}",
        f"checkpoint: {a['checkpoint'].isoformat()}",
        f"deadline: {a['deadline'].isoformat()}",
        f"head: {a['head']}",
        f"wake_source: {wake_source}",
        f"assign_at: {a['assign_at'].isoformat()}",
        f"pickup_seconds: {pickup_seconds}",
    ]
    if pickup_seconds > PICKUP_THRESHOLD_S:
        def seg(name):
            value = segments.get(name)
            return "unknown" if value is None else f"{value:.1f}"
        lines += [
            "",
            "LATE_PICKUP_REPORT:",
            f"- pickup_seconds: {pickup_seconds}",
            f"- assign_to_wake_seconds: {seg('assign_to_wake')}",
            f"- wake_to_helper_start_seconds: {seg('wake_to_helper_start')}",
            f"- fetch_assignment_seconds: {seg('fetch_assignment')}",
            f"- dedupe_seconds: {seg('dedupe')}",
            f"- validate_render_seconds: {seg('validate_render')}",
            f"- post_claim_seconds: {seg('post_claim')}",
            "- cause: pickup over 60s threshold; segments above separate "
            "measured values from unknown",
            "- impact: checkpoint/deadline unchanged",
            "- tried: pickup helper one-command claim (pointer fetch, "
            "scoped dedupe, template render, single post)",
            "- proposed_solution: keep measuring before/after with this "
            "helper; duplicate=0 missed=0 required",
            "- decision_needed_from_Lead: none now; if structural floor "
            "stays over 60s after pilot, Lead/Hao decide the threshold",
        ]
    lines += ["", f"current_step: {current_step}"]
    return "\n".join(lines) + "\n"


def summarize_pickups(samples):
    """Baseline summary that never hides samples over the threshold."""
    values = []
    for sample in samples:
        if isinstance(sample, bool) or not isinstance(sample, (int, float)):
            raise FailClosed("wrong_type:pickup_sample")
        if not math.isfinite(sample) or sample < 0 or sample > 86400:
            raise FailClosed("out_of_range:pickup_sample")
        values.append(float(sample))
    if not values:
        raise FailClosed("empty:pickup_samples")
    ordered = sorted(values)
    mid = len(ordered) // 2
    median = (ordered[mid] if len(ordered) % 2
              else (ordered[mid - 1] + ordered[mid]) / 2)
    return {
        "count": len(values),
        "samples": values,
        "median": median,
        "max": max(values),
        "over_threshold": sum(1 for v in values if v > PICKUP_THRESHOLD_S),
        "threshold_s": PICKUP_THRESHOLD_S,
    }


class ComposioTransport:
    """Production transport: approved Composio helper only."""

    def __init__(self, owner, repo, helper_path=None, timeout_s=120):
        self.owner = owner
        self.repo = repo
        self.helper = helper_path or os.environ.get(
            "COMPOSIO_HELPER",
            os.path.expanduser(
                "~/workspace/custom-connectors/custom.composio/bin/client.py"))
        self.timeout_s = timeout_s
        self.requests = 0
        self.bytes_read = 0

    def _call(self, tool_slug, arguments):
        payload = {
            "tools": [{"tool_slug": tool_slug, "arguments": arguments}],
            "sync_response_to_workbench": False,
            "thought": "pickup helper claim",
            "current_step": "WORK",
            "current_step_metric": "0/1",
        }
        args_path = f"/tmp/pickup-helper-args-{os.getpid()}.json"
        with open(args_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        self.requests += 1
        try:
            proc = subprocess.run(
                [sys.executable, self.helper, "call-tool", "--name",
                 "COMPOSIO_MULTI_EXECUTE_TOOL", "--arguments-file", args_path],
                capture_output=True, text=True, timeout=self.timeout_s)
        except subprocess.TimeoutExpired:
            raise UnknownOutcome("composio_timeout")
        finally:
            try:
                os.unlink(args_path)
            except OSError:
                pass
        # Card detection only on a failed call: a successful response can
        # legitimately contain the marker text inside a comment body
        # (the assignment itself may discuss confirmation cards).
        if proc.returncode != 0:
            combined = (proc.stdout or "") + (proc.stderr or "")
            if "userConfirmationRequired" in combined or \
                    "confirmation_required" in combined:
                raise CardStop("userConfirmationRequired")
            raise FailClosed("composio_helper_failed")
        self.bytes_read += len(proc.stdout or "")
        try:
            outer = json.loads(proc.stdout)
            data = json.loads(outer["content"][0]["text"])
        except (ValueError, KeyError, IndexError, TypeError):
            raise FailClosed("composio_unparsable_response")
        # Truncated previews must never feed dedupe/validation, and
        # must be reported as truncation, never masked as an
        # unparsable response: Composio can put data_preview at the
        # result/response level (replacing data), not only inside
        # the payload (live canary defect, DONE 8125305549). Scan
        # the whole parsed envelope for the marker keys first.
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                for key in ("data_preview", "remote_file_info"):
                    if key in node:
                        raise FailClosed(f"truncated_response:{key}")
                stack.extend(node.values())
            elif isinstance(node, list):
                stack.extend(node)
        try:
            if not data.get("successful"):
                raise FailClosed("composio_not_successful")
            result = data["data"]["results"][0]["response"]
            if not result.get("successful"):
                raise FailClosed("github_tool_not_successful")
            payload = result.get("data")
        except FailClosed:
            raise
        except (ValueError, KeyError, IndexError, TypeError,
                AttributeError):
            raise FailClosed("composio_unparsable_response")
        if not isinstance(payload, dict):
            raise FailClosed("composio_unparsable_response")
        return payload

    def get_comment(self, comment_id):
        return self._call("GITHUB_GET_AN_ISSUE_COMMENT", {
            "owner": self.owner, "repo": self.repo,
            "comment_id": comment_id})

    def list_comments_since(self, issue, since_iso, per_page, page):
        data = self._call("GITHUB_LIST_ISSUE_COMMENTS", {
            "owner": self.owner, "repo": self.repo, "issue_number": issue,
            "since": since_iso, "per_page": per_page, "page": page,
            "sort": "created", "direction": "asc"})
        comments = data.get("comments")
        if not isinstance(comments, list) or not all(
                isinstance(c, dict)
                and isinstance(c.get("id"), int)
                and not isinstance(c.get("id"), bool)
                and isinstance(c.get("body"), str)
                for c in comments):
            raise FailClosed("malformed_comment_list")
        return comments

    def create_comment(self, issue, body):
        return self._call("GITHUB_CREATE_AN_ISSUE_COMMENT", {
            "owner": self.owner, "repo": self.repo,
            "issue_number": issue, "body": body})


def _dedupe_scan(transport, assignment, metrics):
    """Scoped dedupe: comments since assign_at, bounded scope.

    Pages at the verified-safe size first; a truncated page restarts
    the whole scan at a smaller page size (5 -> 2 -> 1) instead of
    failing on a false unparsable error or deduping on cut data.
    Truncation even at per_page=1 fails closed as
    ``truncated_response:*``. Comment ids must strictly increase
    across pages; a duplicate or out-of-order id means pagination
    shifted under the scan and fails closed rather than risking a
    missed CLAIM. Scope stays bounded at MAX_DEDUPE_COMMENTS.
    """
    since = assignment["assign_at"].astimezone(timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    for size in DEDUPE_PAGE_SIZES:
        comments = []
        last_id = None
        try:
            max_pages = MAX_DEDUPE_COMMENTS // size + 1
            for page in range(1, max_pages + 1):
                batch = transport.list_comments_since(
                    assignment["issue"], since, size, page)
                metrics["pages"] += 1
                metrics["comments_read"] += len(batch)
                for comment in batch:
                    cid = comment.get("id") if isinstance(
                        comment, dict) else None
                    if not isinstance(cid, int) or isinstance(cid, bool):
                        raise FailClosed("malformed_comment_list")
                    if last_id is not None and cid <= last_id:
                        raise FailClosed(
                            "dedupe_pagination_inconsistent")
                    last_id = cid
                comments.extend(batch)
                if len(comments) > MAX_DEDUPE_COMMENTS:
                    raise FailClosed("dedupe_scope_exceeded")
                if len(batch) < size:
                    metrics["dedupe_page_size"] = size
                    return comments
            raise FailClosed("dedupe_scope_exceeded")
        except FailClosed as exc:
            if exc.reason.startswith("truncated_response:") and \
                    size != DEDUPE_PAGE_SIZES[-1]:
                metrics["truncated_retries"] = \
                    metrics.get("truncated_retries", 0) + 1
                continue
            raise


def default_lock_path(role, issue, event_id):
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", f"{role}-{issue}-{event_id}")
    return os.path.join(tempfile.gettempdir(),
                        f"pickup-claim-{safe}.lock")


def _acquire_lock(path, timeout_s=30.0):
    try:
        fh = open(path, "a+")
    except OSError:
        raise FailClosed("lock_unavailable")
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fh
        except OSError:
            if time.monotonic() >= deadline:
                fh.close()
                raise FailClosed("concurrent_claim_in_progress")
            time.sleep(0.02)


def claim_flow(transport, role, issue, event_id, assign_comment_id,
               wake_at=None, wake_source="unknown", current_step="",
               dry_run=False, lock_path=None, now_fn=None,
               helper_started_at=None, expect_fence=None,
               target_files_fallback=None, work_key_fallback=None,
               expect_head=None, expect_base=None):
    """Run one claim. Returns a result dict; raises FailClosed/CardStop."""
    now_fn = now_fn or (lambda: datetime.now(timezone.utc))
    started = time.monotonic()
    metrics = {"pages": 0, "comments_read": 0}
    segments = {"assign_to_wake": None, "wake_to_helper_start": None,
                "fetch_assignment": None, "dedupe": None,
                "validate_render": None, "post_claim": None, "bell": None}
    lock_fh = None
    if not dry_run:
        # Lock is mandatory and on by default (R4): keyed by
        # role/issue/event so concurrent runs post at most one CLAIM.
        # Failing to lock fails closed before any fetch/write.
        lock_fh = _acquire_lock(
            lock_path or default_lock_path(role, issue, event_id))
    try:
        t0 = time.monotonic()
        raw = transport.get_comment(assign_comment_id)
        segments["fetch_assignment"] = time.monotonic() - t0
        if not isinstance(raw, dict) or raw.get("id") != assign_comment_id:
            raise FailClosed("assign_pointer_mismatch")
        parsed = parse_assign_body(
            raw.get("body"), issue, assign_comment_id,
            raw.get("created_at"),
            target_files_fallback=target_files_fallback,
            work_key_fallback=work_key_fallback)
        t0 = time.monotonic()
        assignment = validate_assignment(
            parsed, expect_role=role, expect_event=event_id,
            expect_issue=issue, expect_fence=expect_fence)
        if expect_head is not None or expect_base is not None:
            # Exact head/base assert before any write: a changed
            # head or merge base fails closed with zero writes.
            assert_exact_head_base(
                expect_head if expect_head is not None
                else assignment["head"],
                assignment["head"], expected_base=expect_base,
                actual_base=assignment.get("base"))
        if wake_at is not None:
            segments["assign_to_wake"] = (
                wake_at - assignment["assign_at"]).total_seconds()
            if helper_started_at is not None:
                segments["wake_to_helper_start"] = (
                    helper_started_at - wake_at).total_seconds()
        segments["validate_render"] = time.monotonic() - t0

        t0 = time.monotonic()
        comments = _dedupe_scan(transport, assignment, metrics)
        segments["dedupe"] = time.monotonic() - t0
        existing = find_existing_claim(
            comments, role, event_id, fence=assignment["fence"])
        now = now_fn()
        pickup_seconds = int(round(
            (now - assignment["assign_at"]).total_seconds()))
        if pickup_seconds < 0:
            raise FailClosed("clock_skew:pickup_negative")
        body = render_claim(assignment, wake_at, wake_source,
                            current_step, segments, pickup_seconds)
        base = {
            "role": role, "issue": issue, "event_id": event_id,
            "fence": assignment["fence"],
            "assign_comment_id": assign_comment_id,
            "pickup_seconds": pickup_seconds,
            "segments": {k: (None if v is None else round(v, 3))
                         for k, v in segments.items()},
            "metrics": metrics,
            "requests": getattr(transport, "requests", None),
            "bytes_read": getattr(transport, "bytes_read", None),
            "duplicate": 0, "missed": 0, "card_count_routine": 0,
            "bell": "not_wired_residual",
        }
        if existing is not None:
            return {**base, "result": "already_claimed",
                    "claim_comment_id": existing.get("id"), "writes": 0}
        if dry_run:
            return {**base, "result": "dry_run", "writes": 0,
                    "rendered_claim": body}
        t0 = time.monotonic()
        try:
            created = transport.create_comment(issue, body)
        except (UnknownOutcome, FailClosed, CardStop) as exc:
            # Any error after create may still have landed (R5):
            # recheck canonical state and report writes truthfully.
            # Never repost blindly.
            try:
                comments = _dedupe_scan(transport, assignment, metrics)
                existing = find_existing_claim(
                    comments, role, event_id, fence=assignment["fence"])
            except Exception:
                existing = None
                recheck_failed = True
            else:
                recheck_failed = False
            if existing is not None:
                return {**base, "result": "claimed_recovered",
                        "claim_comment_id": existing.get("id"), "writes": 1,
                        "recovered_after": type(exc).__name__}
            if isinstance(exc, CardStop):
                return {**base, "result": "card_stop", "writes": "unknown",
                        "on_confirmation_required":
                            "stop_no_retry_other_route",
                        "recheck_failed": recheck_failed}
            if isinstance(exc, FailClosed):
                return {**base, "result": "fail_closed_after_create",
                        "reason": exc.reason, "writes": "unknown",
                        "recheck_failed": recheck_failed}
            return {**base, "result": "unknown_outcome_no_retry",
                    "writes": "unknown", "recheck_failed": recheck_failed}
        segments["post_claim"] = time.monotonic() - t0
        base["segments"]["post_claim"] = round(segments["post_claim"], 3)
        claim_id = created.get("id") if isinstance(created, dict) else None
        if not isinstance(claim_id, int) or isinstance(claim_id, bool):
            # Malformed create response (no int id): the CLAIM may
            # already have landed, so this is an after-create error
            # exactly like the create-exception path above. Recheck
            # canonical state; if the recheck itself fails, writes is
            # "unknown" with recheck_failed, never 0 (QA FAIL
            # 8123773332). Never let a recheck error escape to the
            # before-create handlers in main, which report writes=0.
            try:
                comments = _dedupe_scan(transport, assignment, metrics)
                existing = find_existing_claim(
                    comments, role, event_id, fence=assignment["fence"])
            except CardStop:
                return {**base, "result": "card_stop",
                        "writes": "unknown",
                        "on_confirmation_required":
                            "stop_no_retry_other_route",
                        "recheck_failed": True,
                        "recovered_after": "malformed_create_id"}
            except FailClosed as exc:
                return {**base, "result": "fail_closed_after_create",
                        "reason": exc.reason, "writes": "unknown",
                        "recheck_failed": True,
                        "recovered_after": "malformed_create_id"}
            except Exception:
                return {**base, "result": "unknown_outcome_no_retry",
                        "writes": "unknown", "recheck_failed": True,
                        "recovered_after": "malformed_create_id"}
            if existing is None:
                return {**base, "result": "unknown_outcome_no_retry",
                        "writes": "unknown", "recheck_failed": False,
                        "recovered_after": "malformed_create_id"}
            claim_id = existing.get("id")
        return {**base, "result": "claimed", "claim_comment_id": claim_id,
                "writes": 1,
                "helper_overhead_s": round(time.monotonic() - started, 3)}
    finally:
        if lock_fh is not None:
            fcntl.flock(lock_fh, fcntl.LOCK_UN)
            lock_fh.close()


def ack_flow(transport, role, issue, event_id, assign_comment_id,
             wake_source="unknown", dry_run=False, lock_path=None,
             now_fn=None):
    """Post the skeleton ACK before deep reads; at most one write.

    Only the assignment pointer comment is fetched (one request) and
    only its structured ``event_id:`` line is checked -- no STATUS
    body, no issue tail, no topic/contract deep read happens before
    this returns. Dedupe is the same scoped scan as claim_flow: an
    existing CLAIM returns ``already_claimed`` and an existing ACK
    returns ``already_acked``, both zero-write, so concurrent wake
    triggers (Sentinel/hook/cron) post at most one ACK. The full
    CLAIM addendum (claim_flow) must follow within ACK_ADDENDUM_S.
    """
    now_fn = now_fn or (lambda: datetime.now(timezone.utc))
    metrics = {"pages": 0, "comments_read": 0}
    lock_fh = None
    if not dry_run:
        lock_fh = _acquire_lock(
            lock_path or default_lock_path(role, issue, event_id))
    try:
        raw = transport.get_comment(assign_comment_id)
        if not isinstance(raw, dict) or raw.get("id") != assign_comment_id:
            raise FailClosed("assign_pointer_mismatch")
        body = raw.get("body")
        if not isinstance(body, str) or not body:
            raise FailClosed("empty_assign_body")
        lines = _strip_quoted_and_fenced(body)
        event_re = re.compile(rf"^event_id:\s*{re.escape(event_id)}\s*$")
        if not any(event_re.match(ln.strip()) for ln in lines):
            raise FailClosed("wrong_event")
        assign_at = parse_ts(raw.get("created_at"), "assign_at")
        probe = {"issue": issue, "assign_at": assign_at}
        comments = _dedupe_scan(transport, probe, metrics)
        now = now_fn()
        pickup_seconds = int(round((now - assign_at).total_seconds()))
        if pickup_seconds < 0:
            raise FailClosed("clock_skew:pickup_negative")
        base = {
            "role": role, "issue": issue, "event_id": event_id,
            "assign_comment_id": assign_comment_id,
            "pickup_seconds": pickup_seconds, "metrics": metrics,
            "requests": getattr(transport, "requests", None),
            "bytes_read": getattr(transport, "bytes_read", None),
            "duplicate": 0, "missed": 0, "card_count_routine": 0,
            "claim_addendum_due_seconds": ACK_ADDENDUM_S,
        }
        existing_claim = find_existing_claim(comments, role, event_id)
        if existing_claim is not None:
            return {**base, "result": "already_claimed",
                    "claim_comment_id": existing_claim.get("id"),
                    "writes": 0}
        existing_ack = find_existing_ack(comments, role, event_id)
        if existing_ack is not None:
            return {**base, "result": "already_acked",
                    "ack_comment_id": existing_ack.get("id"), "writes": 0}
        ack_body = render_ack(role, issue, event_id, assign_comment_id,
                              wake_source, pickup_seconds)
        if dry_run:
            return {**base, "result": "dry_run", "writes": 0,
                    "rendered_ack": ack_body}
        try:
            created = transport.create_comment(issue, ack_body)
        except (UnknownOutcome, FailClosed, CardStop) as exc:
            try:
                comments = _dedupe_scan(transport, probe, metrics)
                existing_ack = find_existing_ack(comments, role, event_id)
            except Exception:
                existing_ack = None
                recheck_failed = True
            else:
                recheck_failed = False
            if existing_ack is not None:
                return {**base, "result": "acked_recovered",
                        "ack_comment_id": existing_ack.get("id"),
                        "writes": 1,
                        "recovered_after": type(exc).__name__}
            if isinstance(exc, CardStop):
                return {**base, "result": "card_stop", "writes": "unknown",
                        "on_confirmation_required":
                            "stop_no_retry_other_route",
                        "recheck_failed": recheck_failed}
            if isinstance(exc, FailClosed):
                return {**base, "result": "fail_closed_after_create",
                        "reason": exc.reason, "writes": "unknown",
                        "recheck_failed": recheck_failed}
            return {**base, "result": "unknown_outcome_no_retry",
                    "writes": "unknown", "recheck_failed": recheck_failed}
        ack_id = created.get("id") if isinstance(created, dict) else None
        if not isinstance(ack_id, int) or isinstance(ack_id, bool):
            return {**base, "result": "unknown_outcome_no_retry",
                    "writes": "unknown", "recheck_failed": False,
                    "recovered_after": "malformed_create_id"}
        return {**base, "result": "acked", "ack_comment_id": ack_id,
                "writes": 1}
    finally:
        if lock_fh is not None:
            fcntl.flock(lock_fh, fcntl.LOCK_UN)
            lock_fh.close()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pickup.py")
    sub = parser.add_subparsers(dest="command", required=True)
    claim = sub.add_parser("claim")
    claim.add_argument("--role", required=True)
    claim.add_argument("--issue", required=True, type=int)
    claim.add_argument("--event-id", required=True)
    claim.add_argument("--assign-comment-id", required=True, type=int)
    claim.add_argument("--owner", default="haohuynh463")
    claim.add_argument("--repo", default="elementals-fighting-prototype")
    claim.add_argument("--wake-at", default=None)
    claim.add_argument("--wake-source", default="unknown")
    claim.add_argument("--current-step", default="")
    claim.add_argument("--lock-path", default=None)
    claim.add_argument("--expect-fence", default=None, type=int)
    claim.add_argument("--target-files", default=None,
                       help="comma-separated canonical target_files from "
                            "pointer/STATUS when the ASSIGN body has "
                            "no target_files line")
    claim.add_argument("--work-key", default=None,
                       help="canonical work_key from pointer/STATUS when "
                            "the ASSIGN body has neither work_key nor "
                            "assignment_key")
    claim.add_argument("--expect-head", default=None,
                       help="exact head SHA the ASSIGN must carry; "
                            "a changed head fails closed, zero writes")
    claim.add_argument("--expect-base", default=None,
                       help="exact merge base SHA the ASSIGN must "
                            "carry; a changed/missing base fails "
                            "closed, zero writes")
    claim.add_argument("--dry-run", action="store_true")
    ack = sub.add_parser(
        "ack",
        help="skeleton ACK before deep reads (pointer fetch only)")
    ack.add_argument("--role", required=True)
    ack.add_argument("--issue", required=True, type=int)
    ack.add_argument("--event-id", required=True)
    ack.add_argument("--assign-comment-id", required=True, type=int)
    ack.add_argument("--owner", default="haohuynh463")
    ack.add_argument("--repo", default="elementals-fighting-prototype")
    ack.add_argument("--wake-source", default="unknown")
    ack.add_argument("--lock-path", default=None)
    ack.add_argument("--dry-run", action="store_true")
    assert_cmd = sub.add_parser(
        "assert-head-base",
        help="zero-write exact head SHA + merge base assert "
             "before a QA verdict")
    assert_cmd.add_argument("--expected-head", required=True)
    assert_cmd.add_argument("--actual-head", required=True)
    assert_cmd.add_argument("--expected-base", default=None)
    assert_cmd.add_argument("--actual-base", default=None)
    args = parser.parse_args(argv)
    if args.command == "assert-head-base":
        try:
            asserted = assert_exact_head_base(
                args.expected_head, args.actual_head,
                expected_base=args.expected_base,
                actual_base=args.actual_base)
        except FailClosed as exc:
            print(json.dumps({
                "result": "fail_closed", "reason": exc.reason,
                "writes": 0, "duplicate": 0, "missed": 0},
                allow_nan=False, sort_keys=True))
            return 2
        print(json.dumps({
            "result": "exact_head_base_ok", "head": asserted["head"],
            "base": asserted["base"], "writes": 0,
            "duplicate": 0, "missed": 0},
            allow_nan=False, sort_keys=True))
        return 0
    helper_started_at = datetime.now(timezone.utc)
    try:
        if args.role not in ROLE_LABELS:
            raise FailClosed("unknown_role")
        transport = ComposioTransport(args.owner, args.repo)
        if args.command == "ack":
            result = ack_flow(
                transport, args.role, args.issue, args.event_id,
                args.assign_comment_id, wake_source=args.wake_source,
                dry_run=args.dry_run, lock_path=args.lock_path)
            print(json.dumps(result, allow_nan=False, sort_keys=True))
            if result.get("result") == "card_stop":
                return 3
            if result.get("result") in ("fail_closed_after_create",
                                         "unknown_outcome_no_retry"):
                return 2
            return 0
        wake_at = parse_ts(args.wake_at, "wake_at") if args.wake_at else None
        result = claim_flow(
            transport, args.role, args.issue, args.event_id,
            args.assign_comment_id, wake_at=wake_at,
            wake_source=args.wake_source, current_step=args.current_step,
            dry_run=args.dry_run, lock_path=args.lock_path,
            helper_started_at=helper_started_at,
            expect_fence=args.expect_fence,
            target_files_fallback=(
                [p.strip() for p in args.target_files.split(",")
                 if p.strip()] if args.target_files else None),
            work_key_fallback=args.work_key,
            expect_head=args.expect_head,
            expect_base=args.expect_base)
        print(json.dumps(result, allow_nan=False, sort_keys=True))
        if result.get("result") == "card_stop":
            return 3
        if result.get("result") in ("fail_closed_after_create",
                                     "unknown_outcome_no_retry"):
            return 2
        return 0
    except CardStop:
        print(json.dumps({
            "result": "card_stop", "writes": 0,
            "on_confirmation_required": "stop_no_retry_other_route",
            "duplicate": 0, "missed": 0}, allow_nan=False, sort_keys=True))
        return 3
    except UnknownOutcome as exc:
        # Timeout before create (fetch/dedupe): zero writes, but the
        # frozen output contract still requires one strict-JSON line
        # and exit 2, never a traceback.
        print(json.dumps({
            "result": "unknown_outcome_no_retry",
            "reason": str(exc), "writes": 0,
            "duplicate": 0, "missed": 0}, allow_nan=False, sort_keys=True))
        return 2
    except FailClosed as exc:
        print(json.dumps({
            "result": "fail_closed", "reason": exc.reason, "writes": 0,
            "duplicate": 0, "missed": 0}, allow_nan=False, sort_keys=True))
        return 2


if __name__ == "__main__":
    sys.exit(main())
