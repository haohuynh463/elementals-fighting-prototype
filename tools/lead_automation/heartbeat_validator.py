#!/usr/bin/env python3
"""Ingest-side heartbeat/DONE validator (Issue #141, heartbeat bypass gate).

The canonical helper (tools/agent_bell/agent_bell.py v1.4.4) validates
HEARTBEAT/DONE at the source and refuses empty or one-line reports, but
nothing stops a report from reaching GitHub by another path: a manual
comment API call, a stale helper that was never re-synced, a PR comment,
or an auxiliary script.  This module is the second, ingest-side gate:
watchdog/trace/report-validator code feeds every observed HEARTBEAT or
DONE through :func:`validate_report` together with the active assignment
(role, event_id, issue, target_files, ttl_deadline).  The decision is
fail-closed:

* a heartbeat missing real progress, target_files, ttl_deadline, or a
  role/event_id matching the active assignment is rejected;
* a one-line DONE, or a DONE missing acceptance_map /
  duplicate_attempts / overhead / docs_sync, is rejected the same way;
* wrong-typed fields (``comment_id: true``, a past or naive
  ttl_deadline, boolean counters) are rejected;
* a rejected report never extends the lease/deadline, never counts as
  first progress, and always produces an audit/incident record instead
  of being silently accepted;
* repeated progress (same fingerprint as the last accepted heartbeat)
  is not new progress and does not renew anything.

Pure stdlib, no network.  ``validate_report`` returns a plain dict so
callers can log/serialize the decision and its audit record directly.

CLI: read one JSON object ``{"report": {...}, "assignment": {...},
"now": "<iso>", "last_fingerprint": "<hex>"}`` from a file argument or
stdin, print the decision JSON, exit 0 when accepted, 2 when rejected,
3 on malformed input.
"""

import hashlib
import json
import re
import sys
from datetime import datetime, timezone

# Audit of every path a HEARTBEAT/DONE can take to GitHub (acceptance
# A1).  ``source_gate`` says whether that path validates before posting;
# ``ingest_gate`` is this module.  Paths whose production use could not
# be proven from repo/comment evidence are marked unknown, not guessed.
BYPASS_PATHS = (
    {
        "path": "canonical_helper",
        "detail": "tools/agent_bell/agent_bell.py v1.4.4 (CANONICAL_"
                  "MANIFEST.json) renders from structured fields and "
                  "refuses empty/one-line/unchanged-progress reports "
                  "and stale ttl/checkpoint before posting.",
        "source_gate": "validated",
        "ingest_gate": "re-validated here",
    },
    {
        "path": "manual_comment_api",
        "detail": "A direct GitHub/Composio comment create with a "
                  "hand-written body bypasses the helper entirely; "
                  "GitHub accepts any body. An empty heartbeat reached "
                  "production around 02:27+07 on 2026-12-26 (Lead "
                  "ASSIGN 8079562636); the exact comment id/body and "
                  "the sender path were not in that evidence, so the "
                  "concrete path for that incident is unknown.",
        "source_gate": "none",
        "ingest_gate": "rejected here, no lease extension, incident",
    },
    {
        "path": "stale_helper",
        "detail": "A deployed helper older than the canonical manifest "
                  "(missed bootstrap_sync) enforces an older schema; "
                  "helper sync to v1.4.4 was itself a work slice on "
                  "2026-12-26, proving drift happens.",
        "source_gate": "partial (old schema)",
        "ingest_gate": "rejected here when fields are missing/stale",
    },
    {
        "path": "pr_comment",
        "detail": "A HEARTBEAT/DONE posted as a PR review/issue comment "
                  "on the PR instead of the work Issue; whether the "
                  "current trace ingest observes PR comments is "
                  "unknown from repo evidence.",
        "source_gate": "none unless helper used",
        "ingest_gate": "rejected here when fed to the validator; "
                       "wiring PR-comment ingest is an integration "
                       "point, not done in this slice",
    },
    {
        "path": "auxiliary_script_or_bell_only",
        "detail": "An auxiliary script posting comments, or a bell "
                  "branch EVENT.txt push with no valid comment; the "
                  "canonical helper verifies comment+bell together, "
                  "a manual bell push does not. Production use of "
                  "this path for an empty heartbeat is unknown.",
        "source_gate": "none",
        "ingest_gate": "no valid report -> nothing accepted here; "
                       "bell alone never counts as progress",
    },
)

HEARTBEAT_REQUIRED = ("event_id", "progress", "target_files",
                      "current_step", "evidence", "next_step",
                      "next_checkpoint_at", "blocker", "ttl_deadline")
DONE_REQUIRED = ("event_id", "duplicate_attempts", "duplicate_sources",
                 "card_count_routine", "acceptance_map", "overhead",
                 "next_step", "docs_sync")
_PROGRESS_FIELDS = ("progress", "current_step", "evidence", "next_step")
_PLACEHOLDERS = {"", "none", "n/a", "na", "todo", "tbd", "...", "-",
                 "placeholder", "unknown", "pending"}
_MARKER_RE = re.compile(
    r"^\[(?P<role>[^\]]+)\]\s+(?P<kind>HEARTBEAT|DONE)\b", re.M)


def _is_bool(value):
    return isinstance(value, bool)


def _present(value):
    if value is None or _is_bool(value):
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict)):
        return bool(value)
    return True


def _parse_ts(value):
    """Timezone-aware ISO-8601 -> aware datetime, else None.

    Naive timestamps are malformed here (fail-closed): a deadline
    without an offset cannot be compared safely across roles.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def parse_body(body):
    """(role, kind, fields) from a helper-rendered report body.

    ``field: value`` lines only; the first occurrence wins so a later
    quoted block cannot overwrite the declared fields.  JSON-looking
    values (acceptance_map/overhead/duplicate_sources) are decoded.
    """
    body = body if isinstance(body, str) else ""
    match = _MARKER_RE.search(body)
    role = match.group("role").strip() if match else None
    kind = match.group("kind").lower() if match else None
    fields = {}
    for line in body.splitlines():
        name, sep, value = line.partition(":")
        if not sep:
            continue
        name = name.strip().strip("-*` ").lower()
        value = value.strip()
        if not name or not value or name in fields:
            continue
        if value[:1] in "[{":
            try:
                fields[name] = json.loads(value)
                continue
            except json.JSONDecodeError:
                pass
        fields[name] = value
    return role, kind, fields


def progress_fingerprint(fields):
    parts = []
    for name in _PROGRESS_FIELDS:
        value = fields.get(name)
        if isinstance(value, (list, tuple)):
            value = ",".join(str(v) for v in value)
        parts.append(f"{name}={str(value or '').strip()}")
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _target_files(value):
    """Normalize target_files to a list of str, or None if malformed."""
    if isinstance(value, (list, tuple)):
        files = [v.strip() for v in value if isinstance(v, str)
                 and v.strip()]
        return files if len(files) == len(value) else None
    if isinstance(value, str):
        text = value.strip().strip("[]")
        return [p.strip().strip("'\"") for p in text.split(",")
                if p.strip()]
    return None


def _check_assignment(assignment):
    errors = []
    if not isinstance(assignment, dict):
        return ["assignment_invalid:not_a_dict"]
    for name in ("role", "event_id", "ttl_deadline"):
        if not _present(assignment.get(name)):
            errors.append(f"assignment_invalid:missing_{name}")
    if _present(assignment.get("ttl_deadline")) and \
            _parse_ts(assignment.get("ttl_deadline")) is None:
        errors.append("assignment_invalid:malformed_ttl_deadline")
    return errors


def validate_report(report, assignment, now=None, last_fingerprint=None):
    """Fail-closed ingest decision for one HEARTBEAT/DONE report.

    ``report``: dict with ``body`` (raw comment) and/or structured
    ``fields``, plus optional ``kind``, ``role``, ``comment_id``,
    ``issue``.  ``assignment``: the active assignment the report must
    match (role, event_id, issue, target_files, ttl_deadline).
    ``now``: aware datetime or ISO string (default: current UTC).
    ``last_fingerprint``: fingerprint of the last accepted heartbeat.

    Returns the decision dict; ``accepted`` is True only when every
    check passes.  Rejection always sets ``extends_lease`` and
    ``counts_first_progress`` to False and ``audit.incident`` to True.
    """
    if not isinstance(report, dict):
        report = {}
    now_dt = _parse_ts(now) if isinstance(now, str) else now
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)

    body_role, body_kind, body_fields = parse_body(report.get("body"))
    fields = dict(body_fields)
    if isinstance(report.get("fields"), dict):
        fields.update(report["fields"])
    kind = str(report.get("kind") or body_kind or "").lower()
    role = report.get("role") or body_role
    errors = _check_assignment(assignment)
    assignment = assignment if isinstance(assignment, dict) else {}

    # --- identity binding: role/event/issue must match assignment ---
    if kind not in ("heartbeat", "done"):
        errors.append(f"unknown_kind:{kind or 'missing'}")
    if not _present(role):
        errors.append("missing_field:role")
    elif _present(assignment.get("role")) and \
            str(role) != str(assignment["role"]):
        errors.append("role_mismatch")
    if body_role and report.get("role") and \
            str(body_role) != str(report["role"]):
        errors.append("role_mismatch:body_vs_trace")
    if _present(assignment.get("issue")) and \
            _present(report.get("issue")) and \
            str(report["issue"]) != str(assignment["issue"]):
        errors.append("issue_mismatch")
    comment_id = report.get("comment_id")
    if comment_id is not None and (_is_bool(comment_id)
                                   or not isinstance(comment_id, int)
                                   or comment_id <= 0):
        errors.append("malformed_field:comment_id")

    # ttl_deadline: report field wins, assignment binding is the
    # fallback (the v1.4.4 helper heartbeat schema has no ttl field;
    # the ingest adapter binds the assignment TTL).  Missing in both
    # is a rejection, and a report TTL that disagrees with the
    # assignment is a rejection, never a silent extension.
    report_ttl = fields.get("ttl_deadline")
    if _present(report_ttl) and _present(assignment.get("ttl_deadline")):
        a, b = _parse_ts(report_ttl), _parse_ts(assignment["ttl_deadline"])
        if a is not None and b is not None and a != b:
            errors.append("ttl_deadline_mismatch")
    if not _present(report_ttl) and _present(assignment.get("ttl_deadline")):
        fields["ttl_deadline"] = assignment["ttl_deadline"]

    required = HEARTBEAT_REQUIRED if kind == "heartbeat" else DONE_REQUIRED
    for name in required:
        if name == "duplicate_sources":
            value = fields.get(name)
            if not isinstance(value, (list, tuple)):
                errors.append(f"missing_field:{name}")
            continue
        if not _present(fields.get(name)):
            errors.append(f"missing_field:{name}")

    if _present(fields.get("event_id")) and \
            _present(assignment.get("event_id")) and \
            str(fields["event_id"]) != str(assignment["event_id"]):
        errors.append("event_id_mismatch")

    # One-line report: marker with no structured fields at all.
    body = report.get("body")
    if isinstance(body, str) and body.strip() and \
            len([ln for ln in body.splitlines() if ln.strip()]) <= 1:
        errors.append("one_line_report")

    # --- timestamps: malformed, naive, or past is fail-closed ---
    parsed = {}
    for name in ("ttl_deadline", "next_checkpoint_at"):
        if _present(fields.get(name)):
            ts = _parse_ts(fields[name])
            if ts is None:
                errors.append(f"malformed_field:{name}")
            else:
                parsed[name] = ts
                if ts <= now_dt:
                    errors.append(f"stale_field:{name}")
    if "ttl_deadline" in parsed and "next_checkpoint_at" in parsed and \
            parsed["next_checkpoint_at"] > parsed["ttl_deadline"]:
        errors.append("malformed_field:next_checkpoint_at_after_ttl")

    # --- target_files: non-empty, well-typed, inside the claim ---
    if kind == "heartbeat" and _present(fields.get("target_files")):
        files = _target_files(fields["target_files"])
        if not files:
            errors.append("empty_field:target_files")
        else:
            allowed = _target_files(assignment.get("target_files"))
            if allowed:
                for path in files:
                    if path not in allowed:
                        errors.append(f"target_file_outside_claim:{path}")

    fingerprint = progress_fingerprint(fields)
    if kind == "heartbeat":
        progress = fields.get("progress")
        if _present(progress) and (
                not isinstance(progress, str)
                or progress.strip().lower() in _PLACEHOLDERS
                or len(progress.strip()) < 8):
            errors.append("placeholder_field:progress")
        if last_fingerprint and fingerprint == last_fingerprint:
            errors.append("progress_unchanged")

    if kind == "done":
        for name in ("duplicate_attempts", "card_count_routine"):
            value = fields.get(name)
            if _present(value):
                if _is_bool(value) or not isinstance(value, int):
                    # Body-rendered counters arrive as digit strings.
                    if isinstance(value, str) and value.strip().isdigit():
                        value = int(value)
                    else:
                        errors.append(f"malformed_field:{name}")
                        continue
                if value < 0:
                    errors.append(f"malformed_field:{name}")
        acceptance = fields.get("acceptance_map")
        if _present(acceptance):
            if not isinstance(acceptance, dict) or not acceptance or \
                    any(not _present(v)
                        or (isinstance(v, str)
                            and v.strip().lower() in _PLACEHOLDERS)
                        for v in acceptance.values()):
                errors.append("malformed_field:acceptance_map")
        overhead = fields.get("overhead")
        if _present(overhead):
            if not isinstance(overhead, dict):
                errors.append("malformed_field:overhead")
            else:
                for key in ("latency_ms", "requests", "token_proxy"):
                    value = overhead.get(key)
                    if _is_bool(value) or \
                            not isinstance(value, (int, float)) or \
                            value < 0:
                        errors.append(f"malformed_field:overhead.{key}")
        docs_sync = fields.get("docs_sync")
        if _present(docs_sync) and str(docs_sync).strip() not in (
                "updated", "not_required"):
            errors.append("malformed_field:docs_sync")

    accepted = not errors
    extends = bool(accepted and kind == "heartbeat")
    lease_until = None
    if extends:
        lease_until = min(parsed.get("next_checkpoint_at"),
                          parsed.get("ttl_deadline")).isoformat()
    return {
        "accepted": accepted,
        "kind": kind or None,
        "role": role,
        "event_id": fields.get("event_id"),
        "errors": errors,
        "extends_lease": extends,
        "lease_until": lease_until,
        "counts_first_progress": bool(
            accepted and kind == "heartbeat" and not last_fingerprint),
        "progress_fingerprint": fingerprint if kind == "heartbeat"
        else None,
        "audit": {
            "incident": not accepted,
            "reason": "accepted" if accepted else "rejected_fail_closed",
            "errors": errors,
            "comment_id": comment_id,
            "checked_at": now_dt.isoformat(),
            "lease_extended": extends,
            "first_progress_counted": bool(
                accepted and kind == "heartbeat"
                and not last_fingerprint),
        },
    }


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        raw = open(argv[0]).read() if argv else sys.stdin.read()
        payload = json.loads(raw)
        decision = validate_report(
            payload.get("report"), payload.get("assignment"),
            now=payload.get("now"),
            last_fingerprint=payload.get("last_fingerprint"))
    except (OSError, ValueError, AttributeError) as exc:
        print(json.dumps({"accepted": False,
                          "errors": [f"malformed_input:{exc}"]}))
        return 3
    print(json.dumps(decision, ensure_ascii=False, sort_keys=True))
    return 0 if decision["accepted"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
