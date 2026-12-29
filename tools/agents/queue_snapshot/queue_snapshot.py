#!/usr/bin/env python3
"""Queue snapshot builder (Issue #141, Dev-Presentation).

Fail-closed builder that turns three read-only inputs into the snapshot
schema consumed by the queue-ready audit validator (PR #257):

* ``--status``   STATUS issue body text (header + one line per role),
* ``--approved`` approved-queue JSON,
* ``--next``     next-queue JSON.

Each input is a file path or ``-`` for stdin (at most one stdin input).
The builder never writes GitHub, STATUS, or any queue, never infers
readiness, prints exactly one line of JSON, and exits ``0`` on success
or ``2`` when it fails closed (malformed input, no traceback).

Output on success::

    {"status": "ok", "errors": [],
     "snapshot": {"schema_version": 1,
                  "roles": [{"role": ..., "state": ...}, ...],
                  "queue": [{"work_key": ..., "role": ...,
                             "status": ..., "blocked_by": [...]}, ...]},
     "source": {"approved_count": n, "next_count": n, "queue_count": n,
                "role_count": 5, "status_seq": n, "main": "...",
                "open_prs": n, "updated": "..."}}

``snapshot`` is exactly the audit input schema (no extra keys, so the
strict audit validator accepts it unchanged); provenance counts and the
STATUS stamps live in the sibling ``source`` object instead. Roles are
in canonical STATUS order, queue items are sorted by ``work_key``,
``blocked_by`` is sorted and de-duplicated, and no timestamp is
self-generated, so the same input yields byte-for-byte the same line.

Status mapping (explicit; anything else fails closed, readiness is
never inferred from title/priority/an empty ``blocked_by``):

* ``ready`` -> ``ready`` (only an explicit ready is ready;
  ``approved``/``pending``/``queued`` are *not* ready yet)
* ``approved``/``pending``/``queued``/``not_ready`` -> ``not_ready``
* ``blocked``/``needs-help``/``blocked_by_unresolved`` -> ``blocked``
* ``assigned``/``claimed``/``working``/``active`` -> ``active``
* ``done``/``completed``/``complete``/``closed``/``cancelled``/
  ``canceled`` -> ``done``

See ``docs/agents/queue-snapshot-builder.md`` for the full contract.

Advisory wiring (Issue #315): ``--advisory`` is the repo-side
read-only entrypoint Lead/idle-guard calls. It builds the same
snapshot, then flags ``idle_with_ready:<role>:<work_key>`` for every
explicitly ``ready`` queue item (empty ``blocked_by``) whose role is
``idle`` in STATUS. Flags are advisory only: exit stays ``0``, nothing
is written, and enforcement cutover stays a Lead decision. Malformed
input still fails closed with exit ``2`` and one JSON line.
"""

from __future__ import annotations

import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path

SCHEMA_VERSION = 1

# Canonical STATUS order for worker roles. The five core roles must
# each appear once in the STATUS block; Flex is a sixth worker role
# (Lead decision, Issue #315 ASSIGN 8172110206) that is valid in the
# STATUS block and in queue items with the same lifecycle as the
# core five, but its STATUS line is not required yet: the real
# STATUS still appends the Flex line below the prose/history, so
# requiring it would fail closed on a STATUS without it. A Flex
# (or Worker alias) line is recognized at any valid position in
# the STATUS -- inside the role block or appended below the
# prose -- validated, and included in the snapshot; other
# role-like lines below the prose stay ignored history.
WORKER_ROLES = (
    "Dev-Gameplay",
    "Dev-Presentation",
    "Dev-Platform",
    "Character/Content",
    "QA",
)
OPTIONAL_ROLES = ("Flex",)
SNAPSHOT_ROLES = WORKER_ROLES + OPTIONAL_ROLES
KNOWN_ROLES = SNAPSHOT_ROLES + ("Lead",)
# Existing alias for the Flex worker (its CLAIM/HEARTBEAT signature
# is [Worker ...]); normalized to the canonical role everywhere.
ROLE_ALIASES = {"Worker": "Flex"}

ACTIVE_STATES = frozenset(
    (
        "assigned",
        "claimed",
        "working",
        "blocked",
        "needs-help",
        "pickup-late",
        "long-running",
    )
)
KNOWN_STATES = ACTIVE_STATES | {"idle", "done", "production"}

# Fields that only make sense while a role holds work. An idle (or
# done) line carrying a real value for a *live* field
# (work_key/checkpoint/deadline/head) fails closed; the literal
# ``none`` is the explicit "nothing held" marker and is accepted.
# ``assigned``/``event_id`` are different: the real STATUS keeps the
# most recent assignment on idle/done lines as history (Lead
# decision, Issue #315 ASSIGN 8172110206), so they are accepted on
# idle/done lines after format validation, never treated as active
# work, and never produce a queue item.
ACTIVE_FIELDS = ("assigned", "event_id", "work_key", "checkpoint", "deadline", "head")
HISTORICAL_FIELDS = ("assigned", "event_id")
LIVE_ACTIVE_FIELDS = tuple(
    name for name in ACTIVE_FIELDS if name not in HISTORICAL_FIELDS
)
REQUIRED_ACTIVE_FIELDS = ("assigned", "event_id", "work_key", "checkpoint", "deadline")

ROLE_LINE_FIELDS = frozenset(
    ACTIVE_FIELDS
    + (
        "state",
        "main",
        "open_prs",
        "exception",
        "next",
        "sem",
        "last",
        "ttl",
        "ttl_deadline",
        "fence",
    )
)

HEADER_FIELDS = frozenset(("updated", "main", "open_prs", "mode", "agent-status"))
AGENT_STATUS_KEYS = frozenset(("seq", "g", "p", "t", "q", "c", "f", "l"))

STATUS_MAP = {
    "ready": "ready",
    "approved": "not_ready",
    "pending": "not_ready",
    "queued": "not_ready",
    "not_ready": "not_ready",
    "blocked": "blocked",
    "needs-help": "blocked",
    "blocked_by_unresolved": "blocked",
    "assigned": "active",
    "claimed": "active",
    "working": "active",
    "active": "active",
    "done": "done",
    "completed": "done",
    "complete": "done",
    "closed": "done",
    "cancelled": "done",
    "canceled": "done",
}

# Queue documents are either a bare list or an object carrying the list
# under exactly one of these keys (the shapes the approved-queue and
# next-queue producers already emit). Any other top-level key fails
# closed so a typo cannot silently drop the queue.
QUEUE_LIST_KEYS = ("queue", "items", "next_queue", "next-queue")
QUEUE_DOC_KEYS = frozenset(
    QUEUE_LIST_KEYS
    + (
        "version",
        "status_seq",
        "seq",
        "main",
        "generated_at",
        "updated_at",
        "observations",
        "surface",
    )
)

# Item fields the existing queue producers emit. They are accepted and
# dropped (only the audit schema fields survive); an unknown field
# fails closed so a typo such as ``blockedby`` cannot drop a blocker.
KNOWN_ITEM_FIELDS = frozenset(
    (
        "work_key",
        "event_id",
        "id",
        "status",
        "state",
        "blocked_by",
        "merge_sha",
        "main_sha",
        "merged_sha",
        "sha",
        "head_sha",
        "pr",
        "issue",
        "owner",
        "role",
        "assignee",
        "title",
        "kind",
        "gate",
        "gated_by",
        "gate_cleared",
        "clearance",
        "clearance_evidence",
        "deadline",
        "ttl_deadline",
        "priority",
        "branch",
        "qa_verdict",
        "merged",
        "note",
        "notes",
        "created_at",
        "updated_at",
        "assigned_at",
        "claim",
        "claim_comment_id",
        "work",
        "target_files",
        "review",
        "review_deadline",
        "reason",
        "label",
        "source",
    )
)

SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
INT_RE = re.compile(r"^(0|[1-9][0-9]*)$")
TOKEN_RE = re.compile(r"^\S+$")
ASSIGNED_RE = re.compile(r"^#[0-9]+$")
ROLE_LIKE_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_/-]*):\s*state:")

MAX_INT_DIGITS = 18


class FailClosed(Exception):
    """Raised for any malformed input; carries sorted error codes."""

    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = sorted(set(errors))


# ---------------------------------------------------------------------------
# Strict JSON decoding (shared by both queue inputs)
# ---------------------------------------------------------------------------

def _reject_constant(value):
    raise FailClosed(["non_finite_number:%s" % value])


def _parse_int(text):
    if len(text.lstrip("-")) > MAX_INT_DIGITS:
        raise FailClosed(["huge_int"])
    return int(text)


def _parse_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise FailClosed(["non_finite_number:%s" % text])
    return value


def _has_bad_chars(text):
    """Lone surrogate, DEL, or C0 control other than tab/CR/LF."""
    for ch in text:
        code = ord(ch)
        if 0xD800 <= code <= 0xDFFF or code == 0x7F:
            return True
        if code < 0x20 and ch not in "\t\r\n":
            return True
    return False


def _validate_string_tree(value, label):
    """Reject bad characters in every string/key, dropped fields too.

    A lone surrogate or control character hiding in a field the
    builder would otherwise drop (title, note, nested producer data)
    must fail closed here, not slip through as a false pass or crash
    the one-line JSON render with UnicodeEncodeError.
    """
    stack = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            if _has_bad_chars(node):
                raise FailClosed(["invalid_string_character"])
        elif isinstance(node, dict):
            for key, item in node.items():
                if _has_bad_chars(key):
                    raise FailClosed(["invalid_string_character"])
                stack.append(item)
        elif isinstance(node, (list, tuple)):
            stack.extend(node)


def _object_no_duplicates(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            detail = "invalid_character" if _has_bad_chars(key) else key
            raise FailClosed(["duplicate_key:%s" % detail])
        obj[key] = value
    return obj


def parse_json_bytes(raw, label):
    if not isinstance(raw, (bytes, bytearray)):
        raise FailClosed(["%s_input_not_bytes" % label])
    try:
        text = bytes(raw).decode("utf-8")
    except UnicodeDecodeError:
        raise FailClosed(["%s_non_utf8_input" % label])
    if not text.strip():
        raise FailClosed(["%s_empty_input" % label])
    try:
        document = json.loads(
            text,
            object_pairs_hook=_object_no_duplicates,
            parse_constant=_reject_constant,
            parse_int=_parse_int,
            parse_float=_parse_float,
        )
        _validate_string_tree(document, label)
        return document
    except FailClosed as exc:
        raise FailClosed(["%s_%s" % (label, code) for code in exc.errors])
    except (ValueError, RecursionError):
        raise FailClosed(["%s_corrupt_json" % label])


def _is_nonempty_str(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def _main_stamps_match(one, other):
    """True when both are hex stamps and one is a prefix of the other.

    STATUS stamps the same main at different lengths (header 7 hex,
    per-role 8 hex, queue documents up to the full 40), so equality
    is prefix agreement, not string equality.
    """
    if not isinstance(one, str) or not isinstance(other, str):
        return False
    if not SHA_RE.match(one) or not SHA_RE.match(other):
        return False
    return one.startswith(other) or other.startswith(one)


# ---------------------------------------------------------------------------
# STATUS parsing
# ---------------------------------------------------------------------------

def _parse_iso_tz(value):
    """Aware ISO-8601 datetime or None (naive timestamps are rejected)."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _parse_role_fields(rest, role, errors):
    fields = {}
    for segment in rest.split(";"):
        segment = segment.strip()
        if not segment:
            errors.append("status_role_field_empty:%s" % role)
            continue
        key, sep, value = segment.partition(":")
        key = key.strip()
        value = value.strip()
        if not sep or not key or not value:
            errors.append("status_role_field_malformed:%s" % role)
            continue
        if key in fields:
            errors.append("status_duplicate_field:%s:%s" % (role, key))
            continue
        if key not in ROLE_LINE_FIELDS:
            errors.append("status_unknown_field:%s:%s" % (role, key))
            continue
        fields[key] = value
    return fields


def _validate_role_line(role, fields, header, errors):
    state = fields.get("state")
    if state is None:
        errors.append("status_missing_state:%s" % role)
        return None
    if state not in KNOWN_STATES:
        errors.append("status_unknown_state:%s:%s" % (role, state))
        return None
    if role == "Lead":
        if state != "production":
            errors.append("status_lead_state_not_production:%s" % state)
        return None  # Lead is validated, then ignored in the snapshot.
    if state == "production":
        errors.append("status_production_state_non_lead:%s" % role)
        return None

    if state in ACTIVE_STATES:
        for name in REQUIRED_ACTIVE_FIELDS:
            if name not in fields or fields[name] == "none":
                errors.append("status_active_missing_field:%s:%s" % (role, name))
    else:  # idle / done must not carry live assignment fields;
        # assigned/event_id history is allowed (format-checked below)
        for name in LIVE_ACTIVE_FIELDS:
            if name in fields and fields[name] != "none":
                errors.append("status_%s_carries_active_field:%s:%s" % (state, role, name))

    assigned = fields.get("assigned")
    if assigned is not None and assigned != "none" and not ASSIGNED_RE.match(assigned):
        errors.append("status_assigned_invalid:%s" % role)
    for name in ("event_id", "work_key"):
        value = fields.get(name)
        if value is not None and value != "none" and not TOKEN_RE.match(value):
            errors.append("status_%s_invalid:%s" % (name, role))
    checkpoint = deadline = None
    for name in ("checkpoint", "deadline"):
        value = fields.get(name)
        if value is not None and value != "none":
            parsed = _parse_iso_tz(value)
            if parsed is None:
                errors.append("status_%s_invalid:%s" % (name, role))
            elif name == "checkpoint":
                checkpoint = parsed
            else:
                deadline = parsed
    if checkpoint is not None and deadline is not None and checkpoint > deadline:
        errors.append("status_checkpoint_after_deadline:%s" % role)
    head = fields.get("head")
    if head is not None and head != "none" and not SHA_RE.match(head):
        errors.append("status_head_invalid:%s" % role)
    fence = fields.get("fence")
    if fence is not None and not INT_RE.match(fence):
        errors.append("status_fence_invalid:%s" % role)
    # Per-role main stamp: a stamp older than the header main is
    # historical data (the role last acted on that main), not an
    # error (Lead decision, Issue #315 ASSIGN 8172110206); only a
    # malformed stamp fails closed. The header main stays the
    # snapshot source stamp.
    if "main" in fields and not SHA_RE.match(fields["main"]):
        errors.append("status_role_main_invalid:%s" % role)
    if "open_prs" in fields:
        if not INT_RE.match(fields["open_prs"]):
            errors.append("status_role_open_prs_invalid:%s" % role)
        elif header.get("open_prs") is not None and int(fields["open_prs"]) != header["open_prs"]:
            errors.append("status_role_open_prs_mismatch:%s" % role)
    return state


def parse_status(raw):
    """Return (header, {role: state}) or raise FailClosed."""
    if not isinstance(raw, (bytes, bytearray)):
        raise FailClosed(["status_input_not_bytes"])
    try:
        text = bytes(raw).decode("utf-8")
    except UnicodeDecodeError:
        raise FailClosed(["status_non_utf8_input"])
    if not text.strip():
        raise FailClosed(["status_empty_input"])
    if _has_bad_chars(text):
        raise FailClosed(["status_invalid_character"])

    errors = []
    header_raw = {}
    role_fields = {}
    seen_roles = set()
    in_role_block = False
    role_block_ended = False

    for line in text.splitlines():
        stripped = line.strip()
        role_match = ROLE_LIKE_RE.match(stripped)
        if role_block_ended:
            # Prose/history below the role block is ignored, except
            # a Flex/Worker line: the real STATUS appends Flex
            # below the prose, and it must still be counted.
            if not role_match or ROLE_ALIASES.get(
                    role_match.group(1), role_match.group(1)) not in OPTIONAL_ROLES:
                continue
        if role_match:
            in_role_block = True
            role = ROLE_ALIASES.get(role_match.group(1), role_match.group(1))
            if role not in KNOWN_ROLES:
                errors.append("status_unknown_role:%s" % role)
                continue
            if role in seen_roles:
                errors.append("status_duplicate_role:%s" % role)
                continue
            seen_roles.add(role)
            rest = stripped[len(role_match.group(1)) + 1 :].strip()
            role_fields[role] = _parse_role_fields(rest, role, errors)
            continue
        if in_role_block:
            if stripped:
                # First prose/heading line ends the contiguous role
                # block; everything below it is history.
                role_block_ended = True
            continue
        if not stripped:
            continue
        key, sep, value = stripped.partition(":")
        key = key.strip().lower()
        value = value.strip()
        if not sep or key not in HEADER_FIELDS:
            errors.append("status_unknown_header:%s" % (key or stripped[:40]))
            continue
        if key in header_raw:
            errors.append("status_duplicate_header:%s" % key)
            continue
        header_raw[key] = value

    header = {}
    updated = header_raw.get("updated")
    if updated is None:
        errors.append("status_missing_header:updated")
    elif _parse_iso_tz(updated) is None:
        errors.append("status_updated_invalid")
    else:
        header["updated"] = updated
    main = header_raw.get("main")
    if main is None:
        errors.append("status_missing_header:main")
    elif not SHA_RE.match(main):
        errors.append("status_main_invalid")
    else:
        header["main"] = main
    open_prs = header_raw.get("open_prs")
    if open_prs is None:
        errors.append("status_missing_header:open_prs")
    elif not INT_RE.match(open_prs):
        errors.append("status_open_prs_invalid")
    else:
        header["open_prs"] = int(open_prs)
    agent_status = header_raw.get("agent-status")
    if agent_status is None:
        errors.append("status_missing_header:agent-status")
    else:
        counters = {}
        for token in agent_status.split():
            ckey, sep, cvalue = token.partition("=")
            if not sep or ckey not in AGENT_STATUS_KEYS or not INT_RE.match(cvalue):
                errors.append("status_agent_status_invalid")
                continue
            if ckey in counters:
                errors.append("status_agent_status_duplicate:%s" % ckey)
                continue
            counters[ckey] = int(cvalue)
        if "seq" not in counters:
            errors.append("status_missing_seq")
        else:
            header["status_seq"] = counters["seq"]
    if "mode" in header_raw and not TOKEN_RE.match(header_raw["mode"]):
        errors.append("status_mode_invalid")

    states = {}
    for role in WORKER_ROLES:
        if role not in role_fields:
            errors.append("status_missing_role:%s" % role)
    for role, fields in role_fields.items():
        state = _validate_role_line(role, fields, header, errors)
        if state is not None and role in SNAPSHOT_ROLES:
            states[role] = state

    if errors:
        raise FailClosed(errors)
    return header, states


# ---------------------------------------------------------------------------
# Queue parsing
# ---------------------------------------------------------------------------

def _queue_items(document, label, header, errors):
    """Extract and stamp-check the item list of one queue document."""
    if isinstance(document, list):
        return document
    if not isinstance(document, dict):
        errors.append("%s_queue_not_list" % label)
        return []
    unknown = set(document) - QUEUE_DOC_KEYS
    if unknown:
        errors.append("%s_unknown_top_level_keys:%s" % (label, ",".join(sorted(unknown))))
    present = [key for key in QUEUE_LIST_KEYS if key in document]
    if len(present) != 1:
        errors.append("%s_queue_list_key_invalid" % label)
        return []
    items = document[present[0]]
    if not isinstance(items, list):
        errors.append("%s_queue_not_list" % label)
        return []
    for stamp_key in ("status_seq", "seq"):
        if stamp_key in document:
            stamp = document[stamp_key]
            if not isinstance(stamp, int) or isinstance(stamp, bool):
                errors.append("%s_status_seq_invalid" % label)
            elif stamp != header["status_seq"]:
                errors.append("%s_status_seq_mismatch" % label)
    if "main" in document:
        stamp = document["main"]
        if not isinstance(stamp, str) or not SHA_RE.match(stamp):
            errors.append("%s_main_invalid" % label)
        elif not _main_stamps_match(stamp, header["main"]):
            errors.append("%s_main_mismatch" % label)
    if "version" in document:
        version = document["version"]
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            errors.append("%s_version_invalid" % label)
    return items


def _validate_items(items, label, errors, seen_work_keys):
    normalized = []
    for entry in items:
        if not isinstance(entry, dict):
            errors.append("%s_item_not_object" % label)
            continue
        unknown = set(entry) - KNOWN_ITEM_FIELDS
        if unknown:
            errors.append("%s_item_unknown_keys:%s" % (label, ",".join(sorted(unknown))))
            continue
        work_key = entry.get("work_key")
        role = entry.get("role")
        if isinstance(role, str):
            role = ROLE_ALIASES.get(role, role)
        status = entry.get("status")
        blocked_by = entry.get("blocked_by", [])
        valid = True
        if not _is_nonempty_str(work_key):
            errors.append("%s_item_work_key_invalid" % label)
            valid = False
        if not isinstance(role, str) or role not in KNOWN_ROLES:
            errors.append(
                "%s_item_unknown_role:%s"
                % (label, role if isinstance(role, str) else type(role).__name__)
            )
            valid = False
        mapped = STATUS_MAP.get(status) if isinstance(status, str) else None
        if mapped is None:
            errors.append(
                "%s_item_status_unmapped:%s"
                % (label, status if isinstance(status, str) else type(status).__name__)
            )
            valid = False
        if not isinstance(blocked_by, list) or any(
            not _is_nonempty_str(blocker) for blocker in blocked_by
        ):
            errors.append("%s_item_blocked_by_invalid" % label)
            valid = False
        if "title" in entry and not isinstance(entry["title"], str):
            errors.append("%s_item_title_invalid" % label)
            valid = False
        if "priority" in entry and (
            not isinstance(entry["priority"], int) or isinstance(entry["priority"], bool)
        ):
            errors.append("%s_item_priority_invalid" % label)
            valid = False
        if not valid:
            continue
        if work_key in seen_work_keys:
            errors.append("duplicate_work_key:%s" % work_key)
            continue
        seen_work_keys.add(work_key)
        normalized.append(
            {
                "work_key": work_key,
                "role": role,
                "status": mapped,
                # Sorted + de-duplicated: the controlled normalization
                # the audit schema requires (it rejects duplicates).
                "blocked_by": sorted(set(blocked_by)),
            }
        )
    return normalized


# ---------------------------------------------------------------------------
# Builder + CLI
# ---------------------------------------------------------------------------

def build(status_raw, approved_raw, next_raw):
    """Return (exit_code, output_dict). Pure; reads nothing itself."""
    try:
        header, states = parse_status(status_raw)
        approved_doc = parse_json_bytes(approved_raw, "approved")
        next_doc = parse_json_bytes(next_raw, "next")
        errors = []
        approved_items = _queue_items(approved_doc, "approved", header, errors)
        next_items = _queue_items(next_doc, "next", header, errors)
        seen = set()
        queue = _validate_items(approved_items, "approved", errors, seen)
        queue.extend(_validate_items(next_items, "next", errors, seen))
        if errors:
            raise FailClosed(errors)
    except FailClosed as exc:
        return 2, _fail_output(exc.errors)

    queue.sort(key=lambda item: item["work_key"])
    snapshot = {
        "schema_version": SCHEMA_VERSION,
        "roles": [
            {"role": role, "state": states[role]}
            for role in SNAPSHOT_ROLES
            if role in states
        ],
        "queue": queue,
    }
    source = {
        "approved_count": len(approved_items),
        "next_count": len(next_items),
        "queue_count": len(queue),
        "role_count": len(snapshot["roles"]),
        "status_seq": header["status_seq"],
        "main": header["main"],
        "open_prs": header["open_prs"],
        "updated": header["updated"],
    }
    return 0, {"status": "ok", "errors": [], "snapshot": snapshot, "source": source}


def build_advisory(status_raw, approved_raw, next_raw):
    """Advisory/read-only wiring entrypoint for Lead/idle-guard.

    Returns (exit_code, output_dict). On success the output carries the
    unchanged snapshot/source plus an ``advisory`` object; on malformed
    input it is the same fail-closed shape with ``advisory: None``.
    Never writes anything; flags never change the exit code.
    """
    exit_code, output = build(status_raw, approved_raw, next_raw)
    if exit_code != 0:
        output = dict(output)
        output["advisory"] = None
        return exit_code, output
    snapshot = output["snapshot"]
    states = {entry["role"]: entry["state"] for entry in snapshot["roles"]}
    idle_roles = [entry["role"] for entry in snapshot["roles"]
                  if entry["state"] == "idle"]
    ready_items = [entry for entry in snapshot["queue"]
                   if entry["status"] == "ready" and not entry["blocked_by"]]
    flags = sorted(
        "idle_with_ready:%s:%s" % (entry["role"], entry["work_key"])
        for entry in ready_items
        if states.get(entry["role"]) == "idle"
    )
    ready_roles = {entry["role"] for entry in ready_items}
    output = dict(output)
    output["advisory"] = {
        "mode": "advisory_read_only",
        "enforcement": "none_lead_cutover_pending",
        "flags": flags,
        "idle_roles": idle_roles,
        "idle_without_ready_roles": [role for role in idle_roles
                                     if role not in ready_roles],
        "ready_count": len(ready_items),
        "role_count": len(snapshot["roles"]),
        "roles": [entry["role"] for entry in snapshot["roles"]],
    }
    return 0, output


def _fail_output(errors):
    return {
        "status": "fail_closed",
        "errors": sorted(set(errors)),
        "snapshot": None,
        "source": None,
    }


def render(output):
    return json.dumps(output, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _parse_args(argv):
    """--status/--approved/--next, each exactly once; else FailClosed."""
    paths = {}
    advisory = False
    index = 0
    while index < len(argv):
        flag = argv[index]
        if flag == "--advisory":
            if advisory:
                raise FailClosed(["cli_duplicate_argument:--advisory"])
            advisory = True
            index += 1
            continue
        if flag not in ("--status", "--approved", "--next"):
            raise FailClosed(["cli_unknown_argument:%s" % flag])
        name = flag[2:]
        if name in paths:
            raise FailClosed(["cli_duplicate_argument:%s" % flag])
        if index + 1 >= len(argv):
            raise FailClosed(["cli_missing_value:%s" % flag])
        paths[name] = argv[index + 1]
        index += 2
    for name in ("status", "approved", "next"):
        if name not in paths:
            raise FailClosed(["cli_missing_argument:--%s" % name])
    if list(paths.values()).count("-") > 1:
        raise FailClosed(["cli_multiple_stdin"])
    paths["advisory"] = advisory
    return paths


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        paths = _parse_args(argv)
        raw = {}
        for name in ("status", "approved", "next"):
            if paths[name] == "-":
                raw[name] = sys.stdin.buffer.read()
            else:
                try:
                    raw[name] = Path(paths[name]).read_bytes()
                except OSError:
                    raise FailClosed(["%s_input_unreadable" % name])
        builder = build_advisory if paths["advisory"] else build
        exit_code, output = builder(raw["status"], raw["approved"], raw["next"])
    except FailClosed as exc:
        exit_code, output = 2, _fail_output(exc.errors)
        if "--advisory" in argv:
            output["advisory"] = None
    except Exception:  # never leak a traceback; fail closed instead
        exit_code, output = 2, _fail_output(["internal_error"])
        if "--advisory" in argv:
            output["advisory"] = None
    sys.stdout.write(render(output) + "\n")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
