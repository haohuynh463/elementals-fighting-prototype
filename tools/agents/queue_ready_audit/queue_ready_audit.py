#!/usr/bin/env python3
"""Queue-ready audit validator (Issue #141, Dev-Presentation).

Fail-closed audit over a STATUS-roles snapshot plus an approved/next
queue JSON document. The validator only reads its input (a file path
argument, ``-`` for stdin, or stdin when no argument is given); it never
writes GitHub, STATUS, or any queue. It prints exactly one line of JSON
and uses a clear exit code:

- ``0``: ``status`` is ``pass`` (no idle role lacks ready work).
- ``1``: ``status`` is ``alert`` (at least one idle role has no ready
  work; see ``alerts``).
- ``2``: ``status`` is ``fail_closed`` (the input is malformed or
  violates the strict schema; see ``errors``). No traceback is printed.

Input schema (schema_version 1)::

    {
      "schema_version": 1,
      "roles": [{"role": "Dev-Presentation", "state": "idle"}, ...],
      "queue": [{"work_key": "...", "role": "Dev-Presentation",
                 "status": "ready", "blocked_by": []}, ...],
      "backlog": [ ... same item shape, optional ... ]
    }

Rules (acceptance A1-A4 of
``presentation-queue-ready-audit-20261226-1123``):

- Strict/fail-closed: the input must be a JSON object with exactly the
  keys above (``backlog`` optional); ``schema_version`` must be the
  integer 1 (bool rejected). ``roles`` must list each required worker
  role exactly once (``Lead`` may also be present); unknown roles,
  case-mismatched roles, duplicate roles, and unknown states fail
  closed. Queue/backlog items must carry ``work_key`` (non-empty
  string), ``role`` (canonical), and ``status`` (non-empty string);
  ``blocked_by`` must be a list of distinct non-empty strings when
  present. Duplicate ``work_key`` values across queue and backlog fail
  closed. Duplicate JSON keys, corrupt JSON, non-UTF8 bytes, NaN/Inf,
  huge integers, lone surrogates, and C0/DEL/C1 control characters in
  any key or string all fail closed with one ASCII-safe JSON line, no
  traceback and no false pass (QA FAIL G1/G2 on PR #257).
- Classification per role is deterministic: active states
  (``assigned``/``claimed``/``working``/``blocked``/``needs-help``/
  ``pickup-late``/``long-running``, plus terminal ``done`` and Lead
  ``production``) never raise an idle alert. An idle role with at
  least one ready item for exactly that role and an empty
  ``blocked_by`` is ``ready_available``. An idle role with no queue or
  backlog items at all for that role is ``idle_no_ready_queue``. An
  idle role whose items are all not ready (``not_ready``/``blocked``/
  ``blocked_by_unresolved``, an unknown status, or ``ready`` with a
  non-empty ``blocked_by``) is ``idle_backlog_not_ready`` and the alert
  lists the ``work_keys`` and the union of ``blocked_by``.
- A ready item for another role, a ready item with unresolved
  ``blocked_by``, an unknown status, or a duplicated ``work_key``
  never counts as ready. Readiness is never inferred from ``title``
  or ``priority`` (both are accepted and ignored).
- Output is stable: keys sorted, alerts sorted by role, work keys and
  blocked_by sorted, no self-generated timestamp, so the same input
  yields byte-for-byte the same output line.

This validator is not production wiring: it is the enforcement point
candidate for Lead/idle-guard wiring later. See
``docs/agents/queue-ready-audit.md``.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

SCHEMA_VERSION = 1

WORKER_ROLES = (
    "Dev-Gameplay",
    "Dev-Presentation",
    "Dev-Platform",
    "Character/Content",
    "QA",
)
KNOWN_ROLES = WORKER_ROLES + ("Lead",)

ACTIVE_STATES = frozenset(
    (
        "assigned",
        "claimed",
        "working",
        "blocked",
        "needs-help",
        "pickup-late",
        "long-running",
        "done",
        "production",
    )
)
KNOWN_STATES = ACTIVE_STATES | {"idle"}

READY_STATUS = "ready"
NOT_READY_STATUSES = frozenset(("not_ready", "blocked", "blocked_by_unresolved"))

TOP_LEVEL_KEYS = frozenset(("schema_version", "roles", "queue", "backlog"))
ROLE_KEYS = frozenset(("role", "state"))
ITEM_KEYS = frozenset(("work_key", "role", "status", "blocked_by", "title", "priority"))

# Integers with more digits than this are rejected as huge-int faults
# before Python materialises an arbitrarily large value.
MAX_INT_DIGITS = 18


class FailClosed(Exception):
    """Raised for any malformed input; carries sorted error codes."""

    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = sorted(set(errors))


def _reject_constant(value):
    raise FailClosed(["non_finite_number:%s" % value])


def _parse_int(text):
    digits = text.lstrip("-")
    if len(digits) > MAX_INT_DIGITS:
        raise FailClosed(["huge_int"])
    return int(text)


def _parse_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise FailClosed(["non_finite_number:%s" % text])
    return value


def _is_invalid_string(value):
    """True for lone surrogates or C0/DEL/C1 control characters."""
    return any(
        0xD800 <= ord(char) <= 0xDFFF or ord(char) < 0x20 or 0x7F <= ord(char) <= 0x9F
        for char in value
    )


def _contains_invalid_string(document):
    """Iteratively scan every key/string so deep input cannot recurse."""
    stack = [document]
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            if _is_invalid_string(node):
                return True
        elif isinstance(node, dict):
            for key, value in node.items():
                if not isinstance(key, str) or _is_invalid_string(key):
                    return True
                stack.append(value)
        elif isinstance(node, (list, tuple)):
            stack.extend(node)
    return False


def _object_no_duplicates(pairs):
    obj = {}
    for key, value in pairs:
        if _is_invalid_string(key):
            raise FailClosed(["invalid_string"])
        if key in obj:
            raise FailClosed(["duplicate_key:%s" % key])
        obj[key] = value
    return obj


def parse_input(raw):
    """Decode raw bytes to a Python object or raise FailClosed."""
    if not isinstance(raw, (bytes, bytearray)):
        raise FailClosed(["input_not_bytes"])
    try:
        text = bytes(raw).decode("utf-8")
    except UnicodeDecodeError:
        raise FailClosed(["non_utf8_input"])
    if not text.strip():
        raise FailClosed(["empty_input"])
    try:
        document = json.loads(
            text,
            object_pairs_hook=_object_no_duplicates,
            parse_constant=_reject_constant,
            parse_int=_parse_int,
            parse_float=_parse_float,
        )
        if _contains_invalid_string(document):
            raise FailClosed(["invalid_string"])
        return document
    except FailClosed:
        raise
    except (ValueError, RecursionError):
        raise FailClosed(["corrupt_json"])


def _is_nonempty_str(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def _validate_roles(value, errors):
    states = {}
    if not isinstance(value, list):
        errors.append("roles_not_list")
        return states
    for entry in value:
        if not isinstance(entry, dict):
            errors.append("role_entry_not_object")
            continue
        if set(entry) != ROLE_KEYS:
            errors.append("role_entry_keys_invalid")
            continue
        role = entry["role"]
        state = entry["state"]
        if not isinstance(role, str) or role not in KNOWN_ROLES:
            errors.append("unknown_role:%s" % (role if isinstance(role, str) else type(role).__name__))
            continue
        if role in states:
            errors.append("duplicate_role:%s" % role)
            continue
        if not isinstance(state, str) or state not in KNOWN_STATES:
            errors.append("unknown_state:%s:%s" % (role, state if isinstance(state, str) else type(state).__name__))
            continue
        if state == "production" and role != "Lead":
            errors.append("production_state_non_lead:%s" % role)
            continue
        states[role] = state
    for role in WORKER_ROLES:
        if role not in states:
            errors.append("missing_role:%s" % role)
    return states


def _validate_items(value, field, errors, seen_work_keys):
    items = []
    if not isinstance(value, list):
        errors.append("%s_not_list" % field)
        return items
    for entry in value:
        if not isinstance(entry, dict):
            errors.append("%s_item_not_object" % field)
            continue
        if not set(entry) <= ITEM_KEYS:
            errors.append("%s_item_unknown_keys" % field)
            continue
        work_key = entry.get("work_key")
        role = entry.get("role")
        status = entry.get("status")
        blocked_by = entry.get("blocked_by", [])
        valid = True
        if not _is_nonempty_str(work_key):
            errors.append("%s_item_work_key_invalid" % field)
            valid = False
        if not isinstance(role, str) or role not in KNOWN_ROLES:
            errors.append(
                "%s_item_unknown_role:%s"
                % (field, role if isinstance(role, str) else type(role).__name__)
            )
            valid = False
        if not _is_nonempty_str(status):
            errors.append("%s_item_status_invalid" % field)
            valid = False
        if not isinstance(blocked_by, list) or any(
            not _is_nonempty_str(blocker) for blocker in blocked_by
        ):
            errors.append("%s_item_blocked_by_invalid" % field)
            valid = False
        elif len(set(blocked_by)) != len(blocked_by):
            errors.append("%s_item_blocked_by_duplicate" % field)
            valid = False
        if "title" in entry and not isinstance(entry["title"], str):
            errors.append("%s_item_title_invalid" % field)
            valid = False
        if "priority" in entry and (
            not isinstance(entry["priority"], int) or isinstance(entry["priority"], bool)
        ):
            errors.append("%s_item_priority_invalid" % field)
            valid = False
        if not valid:
            continue
        if work_key in seen_work_keys:
            errors.append("duplicate_work_key:%s" % work_key)
            continue
        seen_work_keys.add(work_key)
        items.append(
            {
                "work_key": work_key,
                "role": role,
                "status": status,
                "blocked_by": sorted(blocked_by),
            }
        )
    return items


def audit(document):
    """Audit a parsed document; return (exit_code, output_dict)."""
    errors = []
    if _contains_invalid_string(document):
        return 2, _fail_output(["invalid_string"])
    if not isinstance(document, dict):
        return 2, _fail_output(["input_not_object"])
    unknown_keys = set(document) - TOP_LEVEL_KEYS
    if unknown_keys:
        errors.append("unknown_top_level_keys:%s" % ",".join(sorted(unknown_keys)))
    for key in ("schema_version", "roles", "queue"):
        if key not in document:
            errors.append("missing_key:%s" % key)
    version = document.get("schema_version")
    if "schema_version" in document and (
        not isinstance(version, int)
        or isinstance(version, bool)
        or version != SCHEMA_VERSION
    ):
        errors.append("schema_version_invalid")
    states = _validate_roles(document.get("roles"), errors) if "roles" in document else {}
    seen_work_keys = set()
    items = []
    if "queue" in document:
        items.extend(_validate_items(document["queue"], "queue", errors, seen_work_keys))
    if "backlog" in document:
        items.extend(_validate_items(document["backlog"], "backlog", errors, seen_work_keys))
    if errors:
        return 2, _fail_output(errors)

    classifications = {}
    alerts = []
    counts = {}
    for role in sorted(states):
        role_items = [item for item in items if item["role"] == role]
        ready_items = [
            item
            for item in role_items
            if item["status"] == READY_STATUS and not item["blocked_by"]
        ]
        counts[role] = {
            "items": len(role_items),
            "ready": len(ready_items),
            "not_ready": len(role_items) - len(ready_items),
        }
        if states[role] in ACTIVE_STATES:
            classifications[role] = "active"
            continue
        # Idle role: ready work must exist or this is an alert.
        if ready_items:
            classifications[role] = "ready_available"
        elif not role_items:
            classifications[role] = "idle_no_ready_queue"
            alerts.append(
                {
                    "role": role,
                    "code": "idle_no_ready_queue",
                    "work_keys": [],
                    "blocked_by": [],
                }
            )
        else:
            classifications[role] = "idle_backlog_not_ready"
            alerts.append(
                {
                    "role": role,
                    "code": "idle_backlog_not_ready",
                    "work_keys": sorted(item["work_key"] for item in role_items),
                    "blocked_by": sorted(
                        {blocker for item in role_items for blocker in item["blocked_by"]}
                    ),
                }
            )
    alerts.sort(key=lambda alert: alert["role"])
    output = {
        "status": "alert" if alerts else "pass",
        "alerts": alerts,
        "classifications": classifications,
        "counts": counts,
        "errors": [],
    }
    return (1 if alerts else 0), output


def _fail_output(errors):
    return {
        "status": "fail_closed",
        "alerts": [],
        "classifications": {},
        "counts": {},
        "errors": sorted(set(errors)),
    }


def render(output):
    return json.dumps(output, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if len(argv) > 1:
            raise FailClosed(["too_many_arguments"])
        if not argv or argv[0] == "-":
            raw = sys.stdin.buffer.read()
        else:
            try:
                raw = Path(argv[0]).read_bytes()
            except OSError:
                raise FailClosed(["input_unreadable"])
        document = parse_input(raw)
        exit_code, output = audit(document)
    except FailClosed as exc:
        exit_code, output = 2, _fail_output(exc.errors)
    except Exception:  # never leak a traceback; fail closed instead
        exit_code, output = 2, _fail_output(["internal_error"])
    sys.stdout.write(render(output) + "\n")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
