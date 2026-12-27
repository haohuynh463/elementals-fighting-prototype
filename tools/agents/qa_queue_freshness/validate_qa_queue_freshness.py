#!/usr/bin/env python3
"""Fail-closed QA-queue freshness audit validator (Issue #259).

Lead records the QA queue as an ordered list of PRs with the exact head
SHA each verdict must target.  That record goes stale silently when a
fix round pushes a new head, a PR is closed/merged, or CI reruns.  This
validator audits one explicit snapshot of that queue against freshly
observed PR/check state and fails closed on any drift, so the machine
detects a stale queue instead of Lead/QA having to remember.

Input snapshot (JSON object, read from ``--file``/positional path or
stdin)::

    {
      "observed_main": "<40-hex sha>",
      "queue": [
        {"position": 1, "pr": 242, "expected_head": "<40-hex sha>",
         "state": "active"}
      ],
      "pull_requests": [
        {"pr": 242, "state": "open", "merged": false, "draft": false,
         "head": "<40-hex sha>", "base": "main", "mergeable": true}
      ],
      "checks": [
        {"pr": 242, "head": "<40-hex sha>", "name": "Docs Sync",
         "status": "completed", "conclusion": "success",
         "completed_at": "2026-12-26T13:00:00+07:00"}
      ],
      "required_checks": ["Docs Sync"]          // optional
    }

Output is exactly one line of JSON with ``writes: 0``.  Exit code is 0
only when the queue is fresh and internally consistent; every invalid,
stale or inconsistent snapshot exits 2 with stable machine-readable
error ``code`` values and never a traceback.

The validator only reads the snapshot it is given.  It never calls
GitHub, never edits the queue/STATUS and never merges anything; wiring
it into the Lead assignment flow is a separate step, so until that
wiring exists this tool alone does not close the stale-queue incident
class (see docs/agents/qa-queue-freshness-audit.md).
"""

import argparse
import json
import re
import sys
import unicodedata
from datetime import datetime

MAX_INPUT_BYTES = 1_000_000
MAX_DEPTH = 32
MAX_ITEMS = 1000
MAX_STRING = 500
MAX_NAME = 200
MAX_PR = 999_999_999
MAX_POSITION = 999_999_999

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
BASE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?"
    r"(Z|[+-]\d{2}:\d{2})$"
)

QUEUE_STATES = {"active", "queued", "waiting", "ready"}
PR_STATES = {"open", "closed"}
CHECK_STATUSES = {
    "queued",
    "in_progress",
    "completed",
    "waiting",
    "requested",
    "pending",
}
CHECK_CONCLUSIONS = {
    "success",
    "failure",
    "neutral",
    "cancelled",
    "skipped",
    "timed_out",
    "action_required",
    "stale",
    "startup_failure",
}

TOP_KEYS = {"observed_main", "queue", "pull_requests", "checks"}
TOP_OPTIONAL_KEYS = {"required_checks"}
QUEUE_KEYS = {"position", "pr", "expected_head", "state"}
PR_KEYS = {"pr", "state", "merged", "draft", "head", "base", "mergeable"}
CHECK_KEYS = {"pr", "head", "name", "status", "conclusion", "completed_at"}


class _SnapshotError(ValueError):
    """Parse failure carrying a stable error code."""

    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _error(code, detail):
    return {"code": code, "detail": detail}


# --------------------------------------------------------------------------
# Strict JSON parsing: duplicate keys, NaN/Infinity, floats, huge ints and
# excessive nesting all fail closed before any schema check runs.
# --------------------------------------------------------------------------

def _raw_depth(text):
    """Bracket depth of raw JSON text, ignoring brackets inside strings."""
    depth = 0
    deepest = 0
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            deepest = max(deepest, depth)
        elif char in "]}":
            depth -= 1
    return deepest


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise _SnapshotError("duplicate_key", "duplicate key: %s" % key)
        obj[key] = value
    return obj


def _reject_constant(value):
    raise _SnapshotError("invalid_number", "non-finite number: %s" % value)


def _reject_float(value):
    raise _SnapshotError(
        "invalid_number", "float is not allowed in snapshot: %s" % value
    )


def _bounded_int(value):
    digits = value[1:] if value.startswith("-") else value
    if len(digits) > 18:
        raise _SnapshotError("invalid_number", "integer too large: %s" % value)
    return int(value)


def parse_snapshot(text):
    """Parse snapshot JSON text strictly.

    Returns ``(data, errors)``; ``data`` is ``None`` when parsing fails.
    """
    if not isinstance(text, str) or not text.strip():
        return None, [_error("empty_snapshot", "snapshot text is empty")]
    if _raw_depth(text) > MAX_DEPTH:
        return None, [
            _error(
                "nesting_too_deep",
                "JSON nesting exceeds %d levels" % MAX_DEPTH,
            )
        ]
    try:
        data = json.loads(
            text,
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_reject_constant,
            parse_float=_reject_float,
            parse_int=_bounded_int,
        )
    except _SnapshotError as exc:
        return None, [_error(exc.code, exc.detail)]
    except (ValueError, RecursionError) as exc:
        return None, [_error("invalid_json", "cannot parse JSON: %s" % exc)]
    return data, []


# --------------------------------------------------------------------------
# Field-level validators.  Each appends stable-coded errors and returns the
# cleaned value or None.
# --------------------------------------------------------------------------

def _clean_string(value, field, errors, max_len=MAX_STRING):
    if not isinstance(value, str):
        errors.append(
            _error("invalid_type", "%s must be a string" % field)
        )
        return None
    if not value or value.strip() != value:
        errors.append(
            _error(
                "invalid_string",
                "%s must be non-empty without surrounding whitespace" % field,
            )
        )
        return None
    if len(value) > max_len:
        errors.append(
            _error("invalid_string", "%s exceeds %d chars" % (field, max_len))
        )
        return None
    for char in value:
        if unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp"):
            errors.append(
                _error(
                    "invalid_string",
                    "%s contains control/format character U+%04X"
                    % (field, ord(char)),
                )
            )
            return None
    return value


def _clean_sha(value, field, errors):
    if not isinstance(value, str) or not SHA_RE.match(value):
        errors.append(
            _error(
                "invalid_sha",
                "%s must be a full 40-char lowercase hex SHA" % field,
            )
        )
        return None
    return value


def _clean_int(value, field, errors, maximum):
    # bool is a subclass of int; reject it (and floats/strings) explicitly.
    if type(value) is not int:
        errors.append(
            _error("invalid_type", "%s must be an integer" % field)
        )
        return None
    if value < 1 or value > maximum:
        errors.append(
            _error(
                "invalid_value",
                "%s must be between 1 and %d" % (field, maximum),
            )
        )
        return None
    return value


def _clean_bool(value, field, errors):
    if type(value) is not bool:
        errors.append(
            _error("invalid_type", "%s must be a boolean" % field)
        )
        return None
    return value


def _clean_enum(value, field, allowed, errors):
    cleaned = _clean_string(value, field, errors)
    if cleaned is None:
        return None
    if cleaned not in allowed:
        errors.append(
            _error(
                "unknown_value",
                "%s has unknown value %r (allowed: %s)"
                % (field, cleaned, ", ".join(sorted(allowed))),
            )
        )
        return None
    return cleaned


def _clean_timestamp(value, field, errors):
    cleaned = _clean_string(value, field, errors)
    if cleaned is None:
        return None
    if not TIMESTAMP_RE.match(cleaned):
        errors.append(
            _error(
                "invalid_timestamp",
                "%s must be ISO-8601 with timezone, got %r"
                % (field, cleaned),
            )
        )
        return None
    text = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        errors.append(
            _error(
                "invalid_timestamp",
                "%s is not a real timestamp: %r" % (field, cleaned),
            )
        )
        return None


def _check_keys(obj, required, field, errors, optional=frozenset()):
    keys = set(obj)
    for missing in sorted(required - keys):
        errors.append(
            _error(
                "missing_field", "%s is missing field %s" % (field, missing)
            )
        )
    for unknown in sorted(keys - required - set(optional)):
        errors.append(
            _error(
                "unknown_field",
                "%s has unknown field %s" % (field, unknown),
            )
        )
    return required <= keys


def _clean_list(value, field, errors):
    if not isinstance(value, list):
        errors.append(_error("invalid_type", "%s must be a list" % field))
        return None
    if len(value) > MAX_ITEMS:
        errors.append(
            _error(
                "invalid_value",
                "%s exceeds %d items" % (field, MAX_ITEMS),
            )
        )
        return None
    return value


# --------------------------------------------------------------------------
# Snapshot validation.
# --------------------------------------------------------------------------

def validate_snapshot(data):
    """Return a list of ``{"code", "detail"}`` errors (empty = fresh)."""
    errors = []

    if not isinstance(data, dict):
        return [_error("invalid_type", "snapshot must be a JSON object")]
    if not _check_keys(data, TOP_KEYS, "snapshot", errors, TOP_OPTIONAL_KEYS):
        return errors

    observed_main = _clean_sha(data["observed_main"], "observed_main", errors)
    queue_raw = _clean_list(data["queue"], "queue", errors)
    prs_raw = _clean_list(data["pull_requests"], "pull_requests", errors)
    checks_raw = _clean_list(data["checks"], "checks", errors)

    required_checks = []
    if "required_checks" in data:
        raw_required = _clean_list(
            data["required_checks"], "required_checks", errors
        )
        if raw_required is not None:
            for index, name in enumerate(raw_required):
                cleaned = _clean_string(
                    name,
                    "required_checks[%d]" % index,
                    errors,
                    max_len=MAX_NAME,
                )
                if cleaned is not None:
                    if cleaned in required_checks:
                        errors.append(
                            _error(
                                "duplicate_required_check",
                                "required_checks repeats %r" % cleaned,
                            )
                        )
                    else:
                        required_checks.append(cleaned)

    if queue_raw is None or prs_raw is None or checks_raw is None:
        return errors

    # --- queue entries -----------------------------------------------------
    queue = []
    for index, entry in enumerate(queue_raw):
        field = "queue[%d]" % index
        if not isinstance(entry, dict):
            errors.append(
                _error("invalid_type", "%s must be an object" % field)
            )
            continue
        if not _check_keys(entry, QUEUE_KEYS, field, errors):
            continue
        position = _clean_int(
            entry["position"], field + ".position", errors, MAX_POSITION
        )
        pr = _clean_int(entry["pr"], field + ".pr", errors, MAX_PR)
        expected_head = _clean_sha(
            entry["expected_head"], field + ".expected_head", errors
        )
        state = _clean_enum(
            entry["state"], field + ".state", QUEUE_STATES, errors
        )
        if None in (position, pr, expected_head, state):
            continue
        queue.append(
            {
                "position": position,
                "pr": pr,
                "expected_head": expected_head,
                "state": state,
            }
        )

    seen_pr = {}
    seen_position = {}
    for entry in queue:
        if entry["pr"] in seen_pr:
            errors.append(
                _error(
                    "duplicate_queue_pr",
                    "PR #%d appears more than once in queue" % entry["pr"],
                )
            )
        seen_pr[entry["pr"]] = entry
        if entry["position"] in seen_position:
            errors.append(
                _error(
                    "duplicate_queue_position",
                    "queue position %d is used more than once"
                    % entry["position"],
                )
            )
        seen_position[entry["position"]] = entry

    positions = [entry["position"] for entry in queue]
    if positions != sorted(positions):
        errors.append(
            _error(
                "queue_order_mismatch",
                "queue array order does not match ascending position",
            )
        )
    if sorted(positions) != list(range(1, len(queue) + 1)):
        errors.append(
            _error(
                "queue_position_gap",
                "queue positions must be contiguous from 1, got %s"
                % sorted(positions),
            )
        )

    # --- observed pull requests -------------------------------------------
    pull_requests = {}
    for index, entry in enumerate(prs_raw):
        field = "pull_requests[%d]" % index
        if not isinstance(entry, dict):
            errors.append(
                _error("invalid_type", "%s must be an object" % field)
            )
            continue
        if not _check_keys(entry, PR_KEYS, field, errors):
            continue
        pr = _clean_int(entry["pr"], field + ".pr", errors, MAX_PR)
        state = _clean_enum(entry["state"], field + ".state", PR_STATES, errors)
        merged = _clean_bool(entry["merged"], field + ".merged", errors)
        draft = _clean_bool(entry["draft"], field + ".draft", errors)
        head = _clean_sha(entry["head"], field + ".head", errors)
        base = _clean_string(entry["base"], field + ".base", errors)
        if base is not None and (
            not BASE_RE.match(base) or ".." in base or base.endswith(("/", "."))
        ):
            errors.append(
                _error(
                    "invalid_string",
                    "%s.base is not a valid branch name or SHA" % field,
                )
            )
            base = None
        mergeable = entry["mergeable"]
        if mergeable is not None and type(mergeable) is not bool:
            errors.append(
                _error(
                    "invalid_type",
                    "%s.mergeable must be a boolean or null" % field,
                )
            )
            mergeable = None
            mergeable_invalid = True
        else:
            mergeable_invalid = False
        if None in (pr, state, merged, draft, head, base) or mergeable_invalid:
            continue
        if pr in pull_requests:
            errors.append(
                _error(
                    "duplicate_pull_request",
                    "PR #%d observed more than once" % pr,
                )
            )
            continue
        pull_requests[pr] = {
            "pr": pr,
            "state": state,
            "merged": merged,
            "draft": draft,
            "head": head,
            "base": base,
            "mergeable": mergeable,
        }

    for pr in sorted(pull_requests):
        if pr not in seen_pr:
            errors.append(
                _error(
                    "pull_request_not_in_queue",
                    "PR #%d observed but not in queue" % pr,
                )
            )

    # --- observed checks ----------------------------------------------------
    checks = []
    for index, entry in enumerate(checks_raw):
        field = "checks[%d]" % index
        if not isinstance(entry, dict):
            errors.append(
                _error("invalid_type", "%s must be an object" % field)
            )
            continue
        if not _check_keys(entry, CHECK_KEYS, field, errors):
            continue
        pr = _clean_int(entry["pr"], field + ".pr", errors, MAX_PR)
        head = _clean_sha(entry["head"], field + ".head", errors)
        name = _clean_string(
            entry["name"], field + ".name", errors, max_len=MAX_NAME
        )
        status = _clean_enum(
            entry["status"], field + ".status", CHECK_STATUSES, errors
        )
        conclusion = entry["conclusion"]
        if conclusion is not None:
            conclusion = _clean_enum(
                conclusion, field + ".conclusion", CHECK_CONCLUSIONS, errors
            )
            if conclusion is None:
                continue
        completed_at = entry["completed_at"]
        completed_dt = None
        if completed_at is not None:
            completed_dt = _clean_timestamp(
                completed_at, field + ".completed_at", errors
            )
            if completed_dt is None:
                continue
        if None in (pr, head, name, status):
            continue
        if status == "completed":
            if conclusion is None:
                errors.append(
                    _error(
                        "inconsistent_check",
                        "%s is completed but conclusion is null" % field,
                    )
                )
                continue
            if completed_dt is None:
                errors.append(
                    _error(
                        "inconsistent_check",
                        "%s is completed but completed_at is null" % field,
                    )
                )
                continue
        else:
            if conclusion is not None:
                errors.append(
                    _error(
                        "inconsistent_check",
                        "%s is %s but conclusion is %r"
                        % (field, status, conclusion),
                    )
                )
                continue
            if completed_dt is not None:
                errors.append(
                    _error(
                        "inconsistent_check",
                        "%s is %s but completed_at is set" % (field, status),
                    )
                )
                continue
        checks.append(
            {
                "pr": pr,
                "head": head,
                "name": name,
                "status": status,
                "conclusion": conclusion,
                "completed_at": completed_dt,
            }
        )

    # --- freshness: queue vs observed PR state ------------------------------
    for entry in queue:
        pr = entry["pr"]
        observed = pull_requests.get(pr)
        if observed is None:
            errors.append(
                _error(
                    "queue_pr_missing",
                    "queued PR #%d has no observed pull_request" % pr,
                )
            )
            continue
        if observed["merged"]:
            errors.append(
                _error("pr_merged", "queued PR #%d is already merged" % pr)
            )
            if observed["state"] == "open":
                errors.append(
                    _error(
                        "inconsistent_pr_state",
                        "PR #%d is merged but state is open" % pr,
                    )
                )
        elif observed["state"] == "closed":
            errors.append(
                _error("pr_closed", "queued PR #%d is closed" % pr)
            )
        if observed["draft"]:
            errors.append(
                _error("pr_draft", "queued PR #%d is a draft" % pr)
            )
        if observed["mergeable"] is None:
            errors.append(
                _error(
                    "mergeable_unknown",
                    "queued PR #%d mergeable is unknown (null)" % pr,
                )
            )
        elif observed["mergeable"] is False:
            errors.append(
                _error(
                    "pr_not_mergeable",
                    "queued PR #%d is not mergeable" % pr,
                )
            )
        if observed["head"] != entry["expected_head"]:
            errors.append(
                _error(
                    "stale_head",
                    "queued PR #%d expected_head %s but observed head %s"
                    % (pr, entry["expected_head"], observed["head"]),
                )
            )

    # --- freshness: checks per queued PR ------------------------------------
    checks_by_pr = {}
    for check in checks:
        if check["pr"] not in seen_pr:
            errors.append(
                _error(
                    "check_pr_not_in_queue",
                    "check %r belongs to PR #%d which is not in queue"
                    % (check["name"], check["pr"]),
                )
            )
            continue
        checks_by_pr.setdefault(check["pr"], []).append(check)

    for entry in queue:
        pr = entry["pr"]
        expected_head = entry["expected_head"]
        own = checks_by_pr.get(pr, [])
        for check in own:
            if check["head"] != expected_head:
                errors.append(
                    _error(
                        "stale_check_head",
                        "check %r for PR #%d ran on head %s, expected %s"
                        % (check["name"], pr, check["head"], expected_head),
                    )
                )
        current = [c for c in own if c["head"] == expected_head]
        by_name = {}
        for check in current:
            by_name.setdefault(check["name"], []).append(check)

        if required_checks:
            for name in required_checks:
                if name not in by_name:
                    errors.append(
                        _error(
                            "missing_required_check",
                            "PR #%d has no check %r at expected head"
                            % (pr, name),
                        )
                    )
        elif not by_name:
            errors.append(
                _error(
                    "missing_required_check",
                    "PR #%d has no checks at expected head" % pr,
                )
            )

        for name in sorted(by_name):
            runs = by_name[name]
            pending = [c for c in runs if c["status"] != "completed"]
            if pending:
                # A rerun still in flight must not be masked by an older
                # success with the same name.
                errors.append(
                    _error(
                        "check_pending",
                        "latest check %r for PR #%d is %s, not completed"
                        % (name, pr, pending[0]["status"]),
                    )
                )
                continue
            latest_at = max(c["completed_at"] for c in runs)
            latest = [c for c in runs if c["completed_at"] == latest_at]
            conclusions = {c["conclusion"] for c in latest}
            if len(conclusions) > 1:
                errors.append(
                    _error(
                        "ambiguous_check_result",
                        "check %r for PR #%d has conflicting conclusions "
                        "at the same completed_at" % (name, pr),
                    )
                )
                continue
            conclusion = latest[0]["conclusion"]
            if conclusion != "success":
                errors.append(
                    _error(
                        "check_not_success",
                        "latest check %r for PR #%d concluded %s"
                        % (name, pr, conclusion),
                    )
                )

    _ = observed_main  # validated above; base drift alone is not staleness
    return errors


def audit(text):
    """Parse + validate snapshot text; return the one-line report dict."""
    data, errors = parse_snapshot(text)
    queue_size = 0
    observed_main = None
    if data is not None:
        if isinstance(data, dict):
            if isinstance(data.get("queue"), list):
                queue_size = len(data["queue"])
            if isinstance(data.get("observed_main"), str):
                observed_main = data["observed_main"]
        errors = validate_snapshot(data)
    return {
        "status": "pass" if not errors else "fail_closed",
        "ok": not errors,
        "writes": 0,
        "errors": errors,
        "queue_size": queue_size,
        "observed_main": observed_main,
    }


class _JsonArgumentParser(argparse.ArgumentParser):
    """argparse that fails closed with one-line JSON instead of usage text."""

    def error(self, message):
        print(
            json.dumps(
                {
                    "status": "fail_closed",
                    "ok": False,
                    "writes": 0,
                    "errors": [_error("invalid_arguments", message)],
                },
                sort_keys=True,
            )
        )
        raise SystemExit(2)


def main(argv=None):
    parser = _JsonArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "path", nargs="?", help="snapshot JSON file (default: stdin)"
    )
    parser.add_argument("--file", help="snapshot JSON file (default: stdin)")
    args = parser.parse_args(argv)

    path = args.file or args.path
    if args.file and args.path and args.file != args.path:
        print(
            json.dumps(
                {
                    "status": "fail_closed",
                    "ok": False,
                    "writes": 0,
                    "errors": [
                        _error(
                            "invalid_arguments",
                            "positional path and --file disagree",
                        )
                    ],
                },
                sort_keys=True,
            )
        )
        return 2

    try:
        if path:
            with open(path, "rb") as handle:
                raw = handle.read(MAX_INPUT_BYTES + 1)
        else:
            raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    except OSError as exc:
        print(
            json.dumps(
                {
                    "status": "fail_closed",
                    "ok": False,
                    "writes": 0,
                    "errors": [_error("unreadable_snapshot", str(exc))],
                },
                sort_keys=True,
            )
        )
        return 2

    if len(raw) > MAX_INPUT_BYTES:
        report = {
            "status": "fail_closed",
            "ok": False,
            "writes": 0,
            "errors": [
                _error(
                    "snapshot_too_large",
                    "snapshot exceeds %d bytes" % MAX_INPUT_BYTES,
                )
            ],
        }
        print(json.dumps(report, sort_keys=True))
        return 2

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        report = {
            "status": "fail_closed",
            "ok": False,
            "writes": 0,
            "errors": [_error("invalid_utf8", str(exc))],
        }
        print(json.dumps(report, sort_keys=True))
        return 2

    report = audit(text)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
