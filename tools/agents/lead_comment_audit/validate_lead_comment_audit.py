#!/usr/bin/env python3
"""Fail-closed lead-comment duplicate audit validator (Issue #259).

Audits an explicit JSON snapshot of coordination comments (for
example the comments of the canonical coordination issue) so that
duplicate or out-of-order Lead/worker comments are detected by a
machine instead of by an agent's memory (incident: parallel Lead
runs posting duplicate ACCEPT/ASSIGN/PING comments).

Input schema (one JSON object, no extra keys anywhere)::

    {
      "ping_cooldown_s": <int >= 0>,          # optional, default 180
      "comments": [
        {"id": <int > 0>,
         "created_at": "<ISO-8601 with timezone>",
         "author_role": "<known role>",
         "kind": "assign|claim|heartbeat|done|blocked|accept|ping|verdict|decision",
         "event_id": "<id>",
         "work_key": "<key>"},                # optional
        ...
      ]
    }

Known roles: Lead, Dev-Gameplay, Dev-Presentation, Dev-Platform,
QA, Character/Content, Flex. The Flex worker's comment signature
``Worker Đa Nhiệm`` is accepted as an alias and normalized to
``Flex`` so snapshot producers may emit either name.

The audit reports, with stable error codes:

- duplicate ASSIGN/ACCEPT/DONE/CLAIM for the same ``event_id``
  (PING for the same event is only valid when consecutive pings are
  at least ``ping_cooldown_s`` seconds apart);
- CLAIM/DONE/ACCEPT (and HEARTBEAT/BLOCKED/PING/VERDICT) for an
  event with no ASSIGN, or before its ASSIGN; DECISION comments are
  exempt because queue decisions may reference future work;
- DONE before CLAIM; ACCEPT before DONE and before VERDICT;
- two ASSIGNs with different ``event_id`` but the same ``work_key``
  while the earlier one is still active (no DONE/BLOCKED/ACCEPT
  for it at or before the later ASSIGN);
- duplicate comment ``id`` values, or ``created_at`` decreasing
  when comments are ordered by ``id``;
- a VERDICT whose ``author_role`` is not QA;
- conflicting ``work_key`` values within one ``event_id``.

Exit code is 0 only when the snapshot is fully consistent; any
invalid or inconsistent input exits 2 with a one-line JSON report
(``status: fail_closed``, stable ``code`` values, ``writes: 0``)
and never a traceback.  The validator only reads the snapshot it
is given: it never calls GitHub and never edits comments or
STATUS, so a passing snapshot does not by itself close the
duplicate-comment incident until it is wired into production.
"""

import argparse
import json
import re
import sys
import unicodedata
from datetime import datetime

KNOWN_ROLES = (
    "Lead",
    "Dev-Gameplay",
    "Dev-Presentation",
    "Dev-Platform",
    "QA",
    "Character/Content",
    "Flex",
)
# Snapshot producers may carry the Flex worker under its comment
# signature instead of the canonical role name; normalize it so a
# real Flex claim/done is not rejected as unknown_role (QA FAIL
# 8169945683, Issue #315).
ROLE_ALIASES = {"Worker Đa Nhiệm": "Flex"}
KNOWN_KINDS = (
    "assign",
    "claim",
    "heartbeat",
    "done",
    "blocked",
    "accept",
    "ping",
    "verdict",
    "decision",
)
# Kinds that must be unique per event_id.
SINGLETON_KINDS = ("assign", "claim", "done", "accept")
# Kinds that require an ASSIGN for the same event (decision exempt).
ASSIGN_REQUIRED_KINDS = (
    "claim",
    "heartbeat",
    "done",
    "blocked",
    "accept",
    "ping",
    "verdict",
)
# Kinds that end the "active" window of an assignment for the
# duplicate-work_key rule.
TERMINAL_KINDS = ("done", "blocked", "accept")

DEFAULT_PING_COOLDOWN_S = 180
TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$")
MAX_INPUT_BYTES = 1_000_000
MAX_DEPTH = 32
MAX_INT = 10**18
MAX_COMMENTS = 100_000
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
    if not isinstance(value, str) or _has_bad_chars(value):
        raise ValueError("timestamp must be a clean string")
    text = value.strip()
    if text != value or "T" not in text:
        raise ValueError("timestamp must be ISO-8601 with 'T'")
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

    def token_field(self, obj, key, where):
        value = obj.get(key)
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


def validate(data):
    """Return (errors, summary) for a parsed snapshot object."""
    chk = _Checker()
    summary = {
        "comments": 0,
        "events": 0,
        "ping_cooldown_s": DEFAULT_PING_COOLDOWN_S,
    }

    if not isinstance(data, dict):
        chk.fail("invalid_type", "top level must be an object")
        return chk.errors, summary
    chk.exact_keys(data, {"comments"}, {"ping_cooldown_s"}, "$")

    cooldown = DEFAULT_PING_COOLDOWN_S
    if "ping_cooldown_s" in data:
        value = chk.int_field(data, "ping_cooldown_s", "$", 0)
        if value is None:
            # int_field already reported invalid_ping_cooldown_s.
            cooldown = None
        else:
            cooldown = value
    summary["ping_cooldown_s"] = cooldown

    comments = data.get("comments")
    if not isinstance(comments, list):
        if "comments" in data:
            chk.fail("invalid_type", "comments must be an array")
        return chk.errors, summary
    if len(comments) > MAX_COMMENTS:
        chk.fail("too_many_comments", str(len(comments)))
        return chk.errors, summary
    summary["comments"] = len(comments)

    parsed = []
    seen_ids = {}
    for index, item in enumerate(comments):
        where = "comments[%d]" % index
        if not isinstance(item, dict):
            chk.fail("invalid_type", "%s must be an object" % where)
            continue
        chk.exact_keys(
            item,
            {"id", "created_at", "author_role", "kind", "event_id"},
            {"work_key"},
            where,
        )
        comment_id = chk.int_field(item, "id", where, 1)
        if comment_id is not None:
            if comment_id in seen_ids:
                chk.fail(
                    "duplicate_comment_id",
                    "id %d at %s and %s"
                    % (comment_id, seen_ids[comment_id], where),
                )
            else:
                seen_ids[comment_id] = where

        created_at = None
        if "created_at" in item:
            try:
                created_at = parse_timestamp(item.get("created_at"))
            except (ValueError, TypeError):
                chk.fail(
                    "invalid_created_at",
                    "%s.created_at must be ISO-8601 with timezone" % where,
                )

        role = item.get("author_role")
        if isinstance(role, str):
            role = ROLE_ALIASES.get(role, role)
        if not isinstance(role, str) or role not in KNOWN_ROLES:
            if "author_role" in item:
                chk.fail(
                    "unknown_role",
                    "%s.author_role=%s" % (where, _safe_detail(role)),
                )
            role = None

        kind = item.get("kind")
        if not isinstance(kind, str) or kind not in KNOWN_KINDS:
            if "kind" in item:
                chk.fail(
                    "unknown_kind",
                    "%s.kind=%s" % (where, _safe_detail(kind)),
                )
            kind = None

        event_id = None
        if "event_id" in item:
            event_id = chk.token_field(item, "event_id", where)
        work_key = None
        if "work_key" in item:
            work_key = chk.token_field(item, "work_key", where)

        if None in (comment_id, created_at, role, kind, event_id):
            continue
        if "work_key" in item and work_key is None:
            continue
        parsed.append(
            {
                "id": comment_id,
                "created_at": created_at,
                "author_role": role,
                "kind": kind,
                "event_id": event_id,
                "work_key": work_key,
            }
        )

    # Canonical order is comment id order (GitHub ids are monotonic).
    parsed.sort(key=lambda c: c["id"])
    previous = None
    for comment in parsed:
        if previous is not None and comment["created_at"] < previous["created_at"]:
            chk.fail(
                "created_at_decreases_by_id",
                "id %d created_at before id %d"
                % (comment["id"], previous["id"]),
            )
        previous = comment

    by_event = {}
    for comment in parsed:
        by_event.setdefault(comment["event_id"], []).append(comment)
    summary["events"] = len(by_event)

    for event_id in sorted(by_event):
        items = by_event[event_id]
        by_kind = {}
        for comment in items:
            by_kind.setdefault(comment["kind"], []).append(comment)

        work_keys = {c["work_key"] for c in items if c["work_key"]}
        if len(work_keys) > 1:
            chk.fail(
                "work_key_mismatch",
                "event_id %s has work_keys %s"
                % (event_id, sorted(work_keys)),
            )

        for kind in SINGLETON_KINDS:
            if len(by_kind.get(kind, [])) > 1:
                chk.fail(
                    "duplicate_%s" % kind,
                    "event_id %s has %d %s comments (ids %s)"
                    % (
                        event_id,
                        len(by_kind[kind]),
                        kind,
                        [c["id"] for c in by_kind[kind]],
                    ),
                )

        assigns = by_kind.get("assign", [])
        assign = assigns[0] if assigns else None
        for kind in ASSIGN_REQUIRED_KINDS:
            for comment in by_kind.get(kind, []):
                if assign is None:
                    chk.fail(
                        "%s_without_assign" % kind,
                        "event_id %s %s id %d has no assign"
                        % (event_id, kind, comment["id"]),
                    )
                elif comment["id"] < assign["id"]:
                    chk.fail(
                        "%s_before_assign" % kind,
                        "event_id %s %s id %d before assign id %d"
                        % (event_id, kind, comment["id"], assign["id"]),
                    )

        claims = by_kind.get("claim", [])
        dones = by_kind.get("done", [])
        accepts = by_kind.get("accept", [])
        verdicts = by_kind.get("verdict", [])

        for done in dones:
            if not claims or claims[0]["id"] > done["id"]:
                chk.fail(
                    "done_before_claim",
                    "event_id %s done id %d without earlier claim"
                    % (event_id, done["id"]),
                )
        for accept in accepts:
            done_before = any(d["id"] < accept["id"] for d in dones)
            verdict_before = any(v["id"] < accept["id"] for v in verdicts)
            if not done_before and not verdict_before:
                chk.fail(
                    "accept_before_done_or_verdict",
                    "event_id %s accept id %d before done/verdict"
                    % (event_id, accept["id"]),
                )
        for verdict in verdicts:
            if verdict["author_role"] != "QA":
                chk.fail(
                    "verdict_not_qa",
                    "event_id %s verdict id %d author_role %s"
                    % (event_id, verdict["id"], verdict["author_role"]),
                )

        if cooldown is not None:
            pings = by_kind.get("ping", [])
            for earlier, later in zip(pings, pings[1:]):
                gap = (later["created_at"] - earlier["created_at"]).total_seconds()
                if gap < cooldown:
                    chk.fail(
                        "ping_cooldown_violation",
                        "event_id %s ping ids %d->%d gap %ss < cooldown %ss"
                        % (event_id, earlier["id"], later["id"], gap, cooldown),
                    )

    # Two ASSIGNs, different event_id, same work_key, earlier still
    # active (no done/blocked/accept for it at or before the later
    # assign) is a duplicate assignment of the same work.
    assigns_by_work_key = {}
    for comment in parsed:
        if comment["kind"] == "assign" and comment["work_key"]:
            assigns_by_work_key.setdefault(comment["work_key"], []).append(comment)
    for work_key in sorted(assigns_by_work_key):
        assigns = assigns_by_work_key[work_key]
        for earlier, later in zip(assigns, assigns[1:]):
            if earlier["event_id"] == later["event_id"]:
                continue  # duplicate_assign already reported
            terminal_ids = [
                c["id"]
                for c in by_event.get(earlier["event_id"], [])
                if c["kind"] in TERMINAL_KINDS
            ]
            if not terminal_ids or min(terminal_ids) > later["id"]:
                chk.fail(
                    "duplicate_active_work_key",
                    "work_key %s assign event_id %s id %d while "
                    "event_id %s id %d still active"
                    % (
                        work_key,
                        later["event_id"],
                        later["id"],
                        earlier["event_id"],
                        earlier["id"],
                    ),
                )

    return chk.errors, summary


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps(
            {"status": "fail_closed",
             "errors": [{"code": "invalid_arguments",
                         "detail": _safe_detail(message)}],
             "writes": 0},
            ensure_ascii=False, sort_keys=True))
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
            ensure_ascii=False, sort_keys=True))
        return 2

    summary = {"comments": 0, "events": 0,
               "ping_cooldown_s": DEFAULT_PING_COOLDOWN_S}
    try:
        data = parse_input(raw)
        errors, summary = validate(data)
    except _Reject as exc:
        errors = [{"code": exc.code, "detail": _safe_detail(exc.detail)}]
    except Exception as exc:  # fail closed, never a traceback
        errors = [{"code": "invalid_input",
                   "detail": _safe_detail(type(exc).__name__)}]

    report = {
        "status": "pass" if not errors else "fail_closed",
        "errors": errors,
        "writes": 0,
        **summary,
    }
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if not errors else 2


if __name__ == "__main__":
    sys.exit(main())
