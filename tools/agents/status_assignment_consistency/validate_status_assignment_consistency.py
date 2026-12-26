#!/usr/bin/env python3
"""Fail-closed STATUS/assignment consistency validator (Issue #259).

Cross-checks an explicit JSON snapshot of STATUS #15 against the
canonical assignment records (Lead ASSIGN comments) and the observed
repository state, so a STATUS overwrite that drops or replaces a
role's active assignment is detected by a machine instead of by an
agent's memory (incident: Dev-Presentation overwritten back to
``idle`` on 2026-12-26).

Input schema (one JSON object, no extra keys anywhere)::

    {
      "status": {
        "seq": <int > 0>, "main": "<hex 7-40>", "open_prs": <int >= 0>,
        "roles": {
          "<worker role>": {
            "state": "<known state>",
            "event_id": "<id>" | null, "work_key": "<key>" | null,
            "checkpoint": "<ISO-8601 aware>" | null,
            "deadline": "<ISO-8601 aware>" | null
          }, ... exactly the five worker roles ...
        }
      },
      "assignments": [
        {"role": "<worker role>", "event_id": "<id>",
         "work_key": "<key>", "state": "<known state>",
         "comment_id": <int > 0>, "assigned_seq": <int > 0>,
         "terminal_seq": <int > 0> | null   # optional key
        }, ...
      ],
      "observed": {"main": "<hex 7-40>", "open_prs": <int >= 0>}
    }

An assignment is *active* when its state is an active state and it
carries no ``terminal_seq``.  Exit code is 0 only when the snapshot
is fully consistent; any invalid or inconsistent input exits 2 with
a one-line JSON report (``status: fail_closed``, stable ``code``
values, ``writes: 0``) and never a traceback.  The validator only
reads the snapshot it is given: it never edits STATUS or GitHub.
"""

import argparse
import json
import re
import sys
import unicodedata
from datetime import datetime

WORKER_ROLES = (
    "Dev-Gameplay",
    "Dev-Presentation",
    "Dev-Platform",
    "QA",
    "Character/Content",
)
ACTIVE_STATES = {
    "assigned",
    "pickup-late",
    "claimed",
    "working",
    "long-running",
    "blocked",
    "needs-help",
}
INACTIVE_STATES = {"idle", "done"}
KNOWN_STATES = ACTIVE_STATES | INACTIVE_STATES

MAIN_RE = re.compile(r"^[0-9a-f]{7,40}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$")
MAX_INPUT_BYTES = 1_000_000
MAX_DEPTH = 32
MAX_INT = 10**18
MAX_ASSIGNMENTS = 10_000
BAD_CATEGORIES = {"Cc", "Cf", "Cs", "Zl", "Zp"}


class _Reject(Exception):
    """Input rejected while parsing, carrying a stable error code."""

    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _safe_detail(value):
    text = str(value)
    text = "".join(
        ch if unicodedata.category(ch) not in BAD_CATEGORIES else "?"
        for ch in text
    )
    return text[:200]


def _check_depth(text):
    depth = 0
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                raise _Reject(
                    "nesting_too_deep", "nesting deeper than %d" % MAX_DEPTH
                )
        elif ch in "]}":
            depth -= 1


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise _Reject("duplicate_key", _safe_detail(key))
        obj[key] = value
    return obj


def _reject_constant(name):
    raise _Reject("invalid_number", name)


def _bounded_int(text):
    digits = text.lstrip("-")
    if len(digits) > 19:
        raise _Reject("invalid_number", "integer literal too large")
    return int(text)


def _reject_float(text):
    raise _Reject("invalid_number", "non-integer number: %s" % text[:40])


def parse_input(raw):
    """Parse raw bytes into a Python object or raise _Reject."""
    if len(raw) > MAX_INPUT_BYTES:
        raise _Reject("input_too_large", "%d bytes" % len(raw))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise _Reject("invalid_encoding", "input is not valid UTF-8")
    if not text.strip():
        raise _Reject("empty_input", "input is empty")
    _check_depth(text)
    try:
        return json.loads(
            text,
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_reject_constant,
            parse_int=_bounded_int,
            parse_float=_reject_float,
        )
    except _Reject:
        raise
    except (ValueError, RecursionError) as exc:
        raise _Reject("invalid_json", _safe_detail(exc))


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _has_bad_chars(text):
    return any(unicodedata.category(ch) in BAD_CATEGORIES for ch in text)


def parse_timestamp(value):
    """Return an aware datetime or raise ValueError (naive is invalid)."""
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError("naive timestamp")
    return parsed


class _Checker:
    def __init__(self):
        self.errors = []

    def fail(self, code, detail):
        entry = {"code": code, "detail": _safe_detail(detail)}
        if entry not in self.errors:
            self.errors.append(entry)

    def exact_keys(self, obj, required, optional, where):
        if not isinstance(obj, dict):
            self.fail("invalid_type", "%s must be an object" % where)
            return False
        keys = set(obj)
        for key in sorted(required - keys):
            self.fail("missing_field", "%s.%s" % (where, key))
        for key in sorted(keys - required - optional, key=str):
            self.fail("unknown_field", "%s.%s" % (where, key))
        return True

    def int_field(self, obj, key, where, minimum):
        value = obj.get(key)
        if not _is_int(value) or value < minimum or value > MAX_INT:
            self.fail(
                "invalid_%s" % key,
                "%s.%s must be an integer >= %d" % (where, key, minimum),
            )
            return None
        return value

    def token_field(self, obj, key, where, nullable=False):
        value = obj.get(key)
        if value is None and nullable:
            return None
        if (
            not isinstance(value, str)
            or not value
            or value != value.strip()
            or _has_bad_chars(value)
            or TOKEN_RE.fullmatch(value) is None
        ):
            self.fail(
                "invalid_%s" % key,
                "%s.%s must be a non-empty token without "
                "control/format characters" % (where, key),
            )
            return None
        return value

    def main_field(self, obj, where):
        value = obj.get("main")
        if (
            not isinstance(value, str)
            or _has_bad_chars(value)
            or MAIN_RE.fullmatch(value) is None
        ):
            self.fail(
                "invalid_main",
                "%s.main must be lowercase hex, 7-40 characters" % where,
            )
            return None
        return value


def _main_consistent(a, b):
    return a == b or a.startswith(b) or b.startswith(a)


def validate(data):
    """Return (errors, summary) for a parsed snapshot object."""
    chk = _Checker()
    summary = {"seq": None, "main": None, "open_prs": None,
               "roles": {}, "active_assignments": 0}

    if not isinstance(data, dict):
        chk.fail("invalid_type", "top level must be an object")
        return chk.errors, summary
    chk.exact_keys(data, {"status", "assignments", "observed"}, set(), "$")
    status = data.get("status")
    assignments = data.get("assignments")
    observed = data.get("observed")

    # --- observed -------------------------------------------------------
    obs_main = obs_open_prs = None
    if isinstance(observed, dict):
        chk.exact_keys(observed, {"main", "open_prs"}, set(), "observed")
        obs_main = chk.main_field(observed, "observed")
        obs_open_prs = chk.int_field(observed, "open_prs", "observed", 0)
    elif "observed" in data:
        chk.fail("invalid_type", "observed must be an object")

    # --- assignments ------------------------------------------------------
    parsed_assignments = []
    if isinstance(assignments, list):
        if len(assignments) > MAX_ASSIGNMENTS:
            chk.fail("too_many_assignments", str(len(assignments)))
        seen_comment_ids = {}
        for index, item in enumerate(assignments):
            where = "assignments[%d]" % index
            if not isinstance(item, dict):
                chk.fail("invalid_type", "%s must be an object" % where)
                continue
            chk.exact_keys(
                item,
                {"role", "event_id", "work_key", "state",
                 "comment_id", "assigned_seq"},
                {"terminal_seq"},
                where,
            )
            role = item.get("role")
            if not isinstance(role, str) or role not in WORKER_ROLES:
                chk.fail("unknown_role", "%s.role=%s" % (where, role))
                role = None
            state = item.get("state")
            if not isinstance(state, str) or state not in KNOWN_STATES:
                chk.fail("unknown_state", "%s.state=%s" % (where, state))
                state = None
            event_id = chk.token_field(item, "event_id", where)
            work_key = chk.token_field(item, "work_key", where)
            comment_id = chk.int_field(item, "comment_id", where, 1)
            assigned_seq = chk.int_field(item, "assigned_seq", where, 1)
            terminal_seq = None
            if item.get("terminal_seq") is not None:
                terminal_seq = chk.int_field(
                    item, "terminal_seq", where, 1)
                if (
                    terminal_seq is not None
                    and assigned_seq is not None
                    and terminal_seq < assigned_seq
                ):
                    chk.fail(
                        "terminal_seq_before_assigned_seq",
                        "%s terminal_seq=%d assigned_seq=%d"
                        % (where, terminal_seq, assigned_seq),
                    )
            if state in ACTIVE_STATES and terminal_seq is not None:
                chk.fail(
                    "active_assignment_with_terminal_seq",
                    "%s state=%s terminal_seq=%d"
                    % (where, state, terminal_seq),
                )
            if comment_id is not None:
                if comment_id in seen_comment_ids:
                    chk.fail(
                        "duplicate_comment_id",
                        "comment_id=%d at %s and assignments[%d]"
                        % (comment_id, where, seen_comment_ids[comment_id]),
                    )
                else:
                    seen_comment_ids[comment_id] = index
            parsed_assignments.append({
                "role": role, "event_id": event_id, "work_key": work_key,
                "state": state, "comment_id": comment_id,
                "assigned_seq": assigned_seq, "terminal_seq": terminal_seq,
                "active": state in ACTIVE_STATES and terminal_seq is None,
            })
    elif "assignments" in data:
        chk.fail("invalid_type", "assignments must be an array")

    active = [a for a in parsed_assignments if a["active"]]
    summary["active_assignments"] = len(active)

    by_role_active = {}
    by_event_active = {}
    by_work_key_active = {}
    for item in active:
        if item["role"] is not None:
            by_role_active.setdefault(item["role"], []).append(item)
        if item["event_id"] is not None:
            by_event_active.setdefault(item["event_id"], []).append(item)
        if item["work_key"] is not None:
            by_work_key_active.setdefault(item["work_key"], []).append(item)
    for role, items in sorted(by_role_active.items()):
        if len(items) > 1:
            chk.fail(
                "duplicate_active_assignment",
                "%s has %d active assignments" % (role, len(items)),
            )
    for event_id, items in sorted(by_event_active.items()):
        roles = {i["role"] for i in items}
        if len(items) > 1:
            chk.fail(
                "duplicate_active_event",
                "event_id=%s active for %s"
                % (event_id, ",".join(sorted(r for r in roles if r))),
            )
    for work_key, items in sorted(by_work_key_active.items()):
        if len(items) > 1:
            chk.fail(
                "duplicate_active_work_key",
                "work_key=%s active for %s"
                % (work_key, ",".join(sorted(
                    "%s/%s" % (i["role"], i["event_id"]) for i in items))),
            )

    # --- status -----------------------------------------------------------
    status_roles = {}
    seq = None
    if isinstance(status, dict):
        chk.exact_keys(
            status, {"seq", "main", "open_prs", "roles"}, set(), "status")
        seq = chk.int_field(status, "seq", "status", 1)
        main = chk.main_field(status, "status")
        open_prs = chk.int_field(status, "open_prs", "status", 0)
        summary.update({"seq": seq, "main": main, "open_prs": open_prs})
        if main is not None and obs_main is not None \
                and not _main_consistent(main, obs_main):
            chk.fail(
                "main_mismatch",
                "status.main=%s observed.main=%s" % (main, obs_main),
            )
        if open_prs is not None and obs_open_prs is not None \
                and open_prs != obs_open_prs:
            chk.fail(
                "open_prs_mismatch",
                "status.open_prs=%d observed.open_prs=%d"
                % (open_prs, obs_open_prs),
            )

        roles = status.get("roles")
        if isinstance(roles, dict):
            for role in sorted(roles):
                if role not in WORKER_ROLES:
                    chk.fail("unknown_role", "status.roles.%s" % role)
            for role in WORKER_ROLES:
                if role not in roles:
                    # The specific overwritten/stale error is added below
                    # when the role holds an active assignment.
                    chk.fail("missing_role", role)
                    continue
                entry = roles[role]
                where = "status.roles.%s" % role
                if not isinstance(entry, dict):
                    chk.fail("invalid_type", "%s must be an object" % where)
                    continue
                chk.exact_keys(
                    entry,
                    {"state", "event_id", "work_key",
                     "checkpoint", "deadline"},
                    set(),
                    where,
                )
                state = entry.get("state")
                if not isinstance(state, str) or state not in KNOWN_STATES:
                    chk.fail(
                        "unknown_state", "%s.state=%s" % (where, state))
                    state = None
                is_active = state in ACTIVE_STATES
                event_id = chk.token_field(
                    entry, "event_id", where, nullable=not is_active)
                work_key = chk.token_field(
                    entry, "work_key", where, nullable=not is_active)
                stamps = {}
                for key in ("checkpoint", "deadline"):
                    raw = entry.get(key)
                    if raw is None and not is_active:
                        stamps[key] = None
                        continue
                    if not isinstance(raw, str) or not raw \
                            or raw != raw.strip() or _has_bad_chars(raw):
                        chk.fail(
                            "invalid_%s" % key,
                            "%s.%s must be an ISO-8601 timestamp "
                            "with timezone" % (where, key),
                        )
                        continue
                    try:
                        stamps[key] = parse_timestamp(raw)
                    except ValueError:
                        chk.fail(
                            "invalid_%s" % key,
                            "%s.%s=%s" % (where, key, raw),
                        )
                if stamps.get("checkpoint") is not None \
                        and stamps.get("deadline") is not None \
                        and stamps["deadline"] <= stamps["checkpoint"]:
                    chk.fail(
                        "deadline_not_after_checkpoint",
                        "%s checkpoint=%s deadline=%s"
                        % (role, entry.get("checkpoint"),
                           entry.get("deadline")),
                    )
                if state in INACTIVE_STATES:
                    for key, value in (("event_id", event_id),
                                       ("work_key", work_key),
                                       ("checkpoint", stamps.get("checkpoint")),
                                       ("deadline", stamps.get("deadline"))):
                        if value is not None:
                            chk.fail(
                                "inactive_role_with_active_%s" % key,
                                "%s state=%s" % (role, state),
                            )
                status_roles[role] = {
                    "state": state, "event_id": event_id,
                    "work_key": work_key,
                }
                summary["roles"][role] = {
                    "state": state, "event_id": event_id,
                }
        elif "roles" in status:
            chk.fail("invalid_type", "status.roles must be an object")
    elif "status" in data:
        chk.fail("invalid_type", "status must be an object")

    # --- seq must not lag any assignment, active or terminal ------------
    if seq is not None:
        for item in parsed_assignments:
            if item["assigned_seq"] is not None \
                    and seq < item["assigned_seq"]:
                chk.fail(
                    "status_seq_before_assigned_seq",
                    "%s event_id=%s status.seq=%d assigned_seq=%d"
                    % (item["role"], item["event_id"], seq,
                       item["assigned_seq"]),
                )
            if item["terminal_seq"] is not None \
                    and seq < item["terminal_seq"]:
                chk.fail(
                    "status_seq_before_terminal_seq",
                    "%s event_id=%s status.seq=%d terminal_seq=%d"
                    % (item["role"], item["event_id"], seq,
                       item["terminal_seq"]),
                )

    # --- cross-check: assignments vs STATUS -------------------------------
    for item in active:
        role, event_id = item["role"], item["event_id"]
        if role is None or event_id is None:
            continue
        entry = status_roles.get(role)
        if entry is None:
            chk.fail(
                "status_overwritten_or_stale",
                "%s has active assignment event_id=%s but STATUS "
                "has no such role" % (role, event_id),
            )
        elif entry["state"] in INACTIVE_STATES:
            chk.fail(
                "status_overwritten_or_stale",
                "%s has active assignment event_id=%s but STATUS "
                "state=%s" % (role, event_id, entry["state"]),
            )
        elif entry["state"] in ACTIVE_STATES and (
            entry["event_id"] != event_id
            or entry["work_key"] != item["work_key"]
        ):
            chk.fail(
                "status_overwritten_or_stale",
                "%s active assignment event_id=%s work_key=%s but "
                "STATUS event_id=%s work_key=%s"
                % (role, event_id, item["work_key"],
                   entry["event_id"], entry["work_key"]),
            )

    for role, entry in sorted(status_roles.items()):
        if entry["state"] in ACTIVE_STATES and entry["event_id"]:
            match = any(
                item["role"] == role
                and item["event_id"] == entry["event_id"]
                and item["work_key"] == entry["work_key"]
                for item in active
            )
            if not match:
                chk.fail(
                    "status_active_without_assignment",
                    "%s STATUS state=%s event_id=%s has no matching "
                    "active assignment"
                    % (role, entry["state"], entry["event_id"]),
                )

    return chk.errors, summary


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps(
            {"status": "fail_closed",
             "errors": [{"code": "invalid_arguments",
                         "detail": _safe_detail(message)}],
             "writes": 0},
            ensure_ascii=True, sort_keys=True))
        sys.exit(2)


def main(argv=None):
    parser = _Parser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", help="snapshot JSON file (default: stdin)")
    args = parser.parse_args(argv)

    try:
        if args.file:
            with open(args.file, "rb") as handle:
                raw = handle.read(MAX_INPUT_BYTES + 1)
        else:
            raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    except OSError as exc:
        print(json.dumps(
            {"status": "fail_closed",
             "errors": [{"code": "unreadable_input",
                         "detail": _safe_detail(exc)}],
             "writes": 0},
            ensure_ascii=True, sort_keys=True))
        return 2

    try:
        data = parse_input(raw)
        errors, summary = validate(data)
    except _Reject as exc:
        errors = [{"code": exc.code, "detail": _safe_detail(exc.detail)}]
        summary = {"seq": None, "main": None, "open_prs": None,
                   "roles": {}, "active_assignments": 0}
    except Exception as exc:  # fail closed, never a traceback
        errors = [{"code": "invalid_input",
                   "detail": _safe_detail(type(exc).__name__)}]
        summary = {"seq": None, "main": None, "open_prs": None,
                   "roles": {}, "active_assignments": 0}

    report = {
        "status": "pass" if not errors else "fail_closed",
        "errors": errors,
        "writes": 0,
        **summary,
    }
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    return 0 if not errors else 2


if __name__ == "__main__":
    sys.exit(main())
