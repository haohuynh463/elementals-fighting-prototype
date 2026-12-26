#!/usr/bin/env python3
"""Fail-closed validator for a STATUS #15 snapshot (Issue #141).

Parses the header block of the team STATUS issue body (everything before
the first ``##`` section) and checks the machine-readable contract the
Space / progress report relies on before reading team state:

* header fields ``updated`` / ``main`` / ``open_PRS`` / ``agent-status``
  seq are present and well formed;
* exactly the five worker roles appear, once each (Lead is not a worker);
* an assigned-like role carries ``assigned:#N``, ``event_id``,
  ``work_key`` and valid ``checkpoint``/``deadline`` timestamps;
* an ``idle``/``done`` role carries no active event;
* ``seq`` is a positive integer and never regresses below the expected
  seq supplied by the caller;
* ``updated`` is timezone-aware, not in the future, and not older than
  the caller-supplied staleness threshold;
* no ``event_id`` is shared by two roles.

Any violation fails closed: exit != 0 with a one-line JSON report whose
``errors`` list carries machine-readable ``code`` values. The validator
only reads the snapshot text it is given; it never edits STATUS or the
Space.
"""

import argparse
import json
import re
import sys
from datetime import datetime, timezone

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
NONE_VALUES = {"", "none", "null", "-"}
MAIN_RE = re.compile(r"^[0-9a-f]{7,40}$")
ASSIGNED_RE = re.compile(r"^#[1-9][0-9]*$")
SEQ_RE = re.compile(r"seq=([0-9]+)")


def parse_timestamp(value):
    """Return an aware datetime or raise ValueError (naive is invalid)."""
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError("naive timestamp")
    return parsed


def header_lines(text):
    lines = []
    for line in text.splitlines():
        if line.startswith("## "):
            break
        lines.append(line.rstrip())
    return lines


def parse_role_fields(rest):
    fields = {}
    errors = []
    for chunk in rest.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        if ":" not in chunk:
            errors.append(("malformed_role_field", chunk))
            continue
        key, _, value = chunk.partition(":")
        key = key.strip()
        value = value.strip()
        if key in fields:
            errors.append(("duplicate_role_field", key))
            continue
        fields[key] = value
    return fields, errors


def validate(text, expected_seq=None, max_age_seconds=None, now=None):
    errors = []

    def fail(code, detail):
        errors.append({"code": code, "detail": detail})

    if not isinstance(text, str) or not text.strip():
        fail("empty_snapshot", "snapshot text is empty")
        return errors, {}

    lines = header_lines(text)
    header = {}
    role_lines = {}
    lead_lines = []
    for line in lines:
        if not line.strip():
            continue
        matched_role = None
        for role in WORKER_ROLES:
            if line.startswith(role + ":"):
                matched_role = role
                break
        if matched_role is not None:
            role_lines.setdefault(matched_role, []).append(
                line[len(matched_role) + 1 :].strip()
            )
        elif line.startswith("Lead:"):
            lead_lines.append(line[len("Lead:") :].strip())
        elif ":" in line:
            key, _, value = line.partition(":")
            key = key.strip()
            if key in header:
                fail("duplicate_header_field", key)
            header[key] = value.strip()
        else:
            fail("malformed_header_line", line.strip()[:120])

    # --- header fields -------------------------------------------------
    updated = None
    if "updated" not in header:
        fail("missing_updated", "header has no updated field")
    else:
        try:
            updated = parse_timestamp(header["updated"])
        except ValueError:
            fail("invalid_updated", header["updated"])
    if updated is not None:
        moment = now or datetime.now(timezone.utc)
        age = (moment - updated).total_seconds()
        if age < 0:
            fail("updated_in_future", header["updated"])
        elif max_age_seconds is not None and age > max_age_seconds:
            fail(
                "updated_stale",
                "age_seconds=%d max_age_seconds=%d" % (int(age), max_age_seconds),
            )

    main = header.get("main", "")
    if not MAIN_RE.match(main):
        fail("invalid_main", main or "missing")

    open_prs_raw = header.get("open_PRS", "")
    open_prs = None
    if re.fullmatch(r"[0-9]+", open_prs_raw):
        open_prs = int(open_prs_raw)
    else:
        fail("invalid_open_prs", open_prs_raw or "missing")

    seq = None
    agent_status = header.get("agent-status", "")
    seq_match = SEQ_RE.search(agent_status)
    if seq_match is None:
        fail("missing_seq", agent_status or "missing agent-status")
    else:
        seq = int(seq_match.group(1))
        if seq <= 0:
            fail("invalid_seq", str(seq))
        elif expected_seq is not None and seq < expected_seq:
            fail(
                "seq_regressed",
                "seq=%d expected_seq>=%d" % (seq, expected_seq),
            )

    # --- Lead is not a worker ------------------------------------------
    if len(lead_lines) > 1:
        fail("duplicate_lead_line", str(len(lead_lines)))
    for rest in lead_lines:
        fields, field_errors = parse_role_fields(rest)
        for code, detail in field_errors:
            fail(code, "Lead: " + detail)
        if fields.get("state") in ACTIVE_STATES or any(
            fields.get(key, "none").lower() not in NONE_VALUES
            for key in ("assigned", "event_id", "work_key")
        ):
            fail("lead_as_worker", "Lead line carries an active assignment")

    # --- worker roles ----------------------------------------------------
    roles = {}
    seen_events = {}
    for role in WORKER_ROLES:
        occurrences = role_lines.get(role, [])
        if not occurrences:
            fail("missing_role", role)
            continue
        if len(occurrences) > 1:
            fail("duplicate_role", role)
            continue
        fields, field_errors = parse_role_fields(occurrences[0])
        for code, detail in field_errors:
            fail(code, "%s: %s" % (role, detail))
        roles[role] = fields
        state = fields.get("state", "")
        if state not in KNOWN_STATES:
            fail("invalid_state", "%s state=%s" % (role, state or "missing"))
            continue
        if state in ACTIVE_STATES:
            assigned = fields.get("assigned", "")
            if not ASSIGNED_RE.match(assigned):
                fail("assigned_missing_issue", "%s assigned=%s" % (role, assigned))
            for key in ("event_id", "work_key"):
                if fields.get(key, "").lower() in NONE_VALUES:
                    fail("assigned_missing_%s" % key, role)
            stamps = {}
            for key in ("checkpoint", "deadline"):
                raw = fields.get(key, "")
                try:
                    stamps[key] = parse_timestamp(raw)
                except ValueError:
                    fail("invalid_%s" % key, "%s %s=%s" % (role, key, raw))
            if (
                "checkpoint" in stamps
                and "deadline" in stamps
                and stamps["checkpoint"] > stamps["deadline"]
            ):
                fail("checkpoint_after_deadline", role)
            event_id = fields.get("event_id", "")
            if event_id and event_id.lower() not in NONE_VALUES:
                if event_id in seen_events:
                    fail(
                        "duplicate_event_id",
                        "%s shared by %s and %s"
                        % (event_id, seen_events[event_id], role),
                    )
                else:
                    seen_events[event_id] = role
        else:  # idle / done must not carry an active event
            for key in ("assigned", "event_id", "work_key"):
                if fields.get(key, "none").lower() not in NONE_VALUES:
                    fail(
                        "inactive_role_with_active_%s" % key,
                        "%s state=%s %s=%s" % (role, state, key, fields[key]),
                    )

    summary = {
        "seq": seq,
        "updated": header.get("updated"),
        "main": main or None,
        "open_prs": open_prs,
        "roles": {
            role: {
                "state": fields.get("state"),
                "assigned": fields.get("assigned"),
                "event_id": fields.get("event_id"),
            }
            for role, fields in roles.items()
        },
    }
    return errors, summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", help="snapshot text file (default: stdin)")
    parser.add_argument("--expected-seq", type=int, default=None)
    parser.add_argument("--max-age-seconds", type=int, default=None)
    parser.add_argument("--now", default=None, help="ISO timestamp override")
    args = parser.parse_args(argv)

    try:
        if args.file:
            with open(args.file, "r", encoding="utf-8") as handle:
                text = handle.read()
        else:
            text = sys.stdin.read()
    except OSError as exc:
        print(json.dumps({"status": "fail_closed", "errors": [
            {"code": "unreadable_snapshot", "detail": str(exc)}]}))
        return 2

    now = None
    if args.now:
        try:
            now = parse_timestamp(args.now)
        except ValueError:
            print(json.dumps({"status": "fail_closed", "errors": [
                {"code": "invalid_now", "detail": args.now}]}))
            return 2
    if args.expected_seq is not None and args.expected_seq <= 0:
        print(json.dumps({"status": "fail_closed", "errors": [
            {"code": "invalid_expected_seq", "detail": str(args.expected_seq)}]}))
        return 2
    if args.max_age_seconds is not None and args.max_age_seconds < 0:
        print(json.dumps({"status": "fail_closed", "errors": [
            {"code": "invalid_max_age_seconds",
             "detail": str(args.max_age_seconds)}]}))
        return 2

    errors, summary = validate(
        text,
        expected_seq=args.expected_seq,
        max_age_seconds=args.max_age_seconds,
        now=now,
    )
    report = {
        "status": "pass" if not errors else "fail_closed",
        "errors": errors,
        **summary,
    }
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
