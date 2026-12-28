#!/usr/bin/env python3
"""Build a QA-queue freshness snapshot from a GitHub observation (Issue #259).

Canary wiring for ``validate_qa_queue_freshness.py``: the caller (Lead,
manually or in a canary run) fetches fresh open-PR and check-run state
through its own authenticated channel -- for this team Composio MCP --
and feeds the observation JSON to this builder, then pipes the emitted
snapshot into the validator::

    python3 tools/agents/qa_queue_freshness/build_snapshot.py \
        --file observation.json \
      | python3 tools/agents/qa_queue_freshness/validate_qa_queue_freshness.py

Observation shape (GitHub REST shapes for PRs / check-runs)::

    {
      "observed_main": "<40-hex sha>",
      "queue": [
        {"pr": 280, "expected_head": "<40-hex sha>", "state": "active"}
      ],
      "pull_requests": [
        {"number": 280, "state": "open", "merged": false,
         "draft": false, "mergeable": true,
         "head": {"sha": "<40-hex sha>"}, "base": {"ref": "main"}}
      ],
      "checks": [
        {"pr": 280, "check_runs": [
          {"name": "docs-sync", "status": "completed",
           "conclusion": "success", "head_sha": "<40-hex sha>",
           "completed_at": "2026-12-27T03:20:53Z"}]}
      ],
      "required_checks": ["docs-sync"]          // optional
    }

Safety properties (fail-closed, mirroring the validator):

- No network, no secret, no writes: the builder only transforms the
  observation it is given.  Fetching stays with the caller's channel.
- ``expected_head`` is taken from the recorded queue and is *never*
  filled in or "repaired" from the observed head -- a queue entry
  without it is an error, and a drifted head stays drifted so the
  validator reports ``stale_head`` instead of the builder hiding it.
- ``mergeable: null`` (GitHub has not computed it yet) and pending
  check reruns are preserved verbatim so the validator fails closed
  (``mergeable_unknown`` / ``check_pending``); an old success is never
  used to drop a newer pending/failing run of the same name.
- Duplicate JSON keys, NaN/Infinity, floats, duplicate queue PRs,
  duplicate PR observations, observations for PRs outside the queue,
  missing observations and malformed fields all exit ``2`` with a
  one-line JSON error object and never a traceback.
- Extra fields inside GitHub PR/check-run objects are ignored (the
  REST payloads carry many); unknown top-level / queue fields are not.

This is canary wiring only: nothing here runs in the production Lead
assignment flow yet, so it does not by itself close the stale-queue
incident class (see docs/agents/qa-queue-freshness-audit.md).
"""

import argparse
import json
import re
import sys

MAX_INPUT_BYTES = 1_000_000
MAX_DEPTH = 32
MAX_ITEMS = 1000
MAX_NAME = 200

SHA_RE = re.compile(r"^[0-9a-f]{40}$")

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
QUEUE_KEYS = {"pr", "expected_head", "state"}


class _BuildError(ValueError):
    """Build failure carrying a stable error code."""

    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _error(code, detail):
    return {"code": code, "detail": detail}


# --------------------------------------------------------------------------
# Strict JSON parsing, same rules as the validator: duplicate keys,
# NaN/Infinity, floats, huge ints and excessive nesting fail closed.
# --------------------------------------------------------------------------

def _raw_depth(text):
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
            raise _BuildError("duplicate_key", "duplicate key: %s" % key)
        obj[key] = value
    return obj


def _reject_constant(value):
    raise _BuildError("invalid_number", "non-finite number: %s" % value)


def _reject_float(value):
    raise _BuildError(
        "invalid_number", "float is not allowed in observation: %s" % value
    )


def _bounded_int(value):
    digits = value[1:] if value.startswith("-") else value
    if len(digits) > 18:
        raise _BuildError("invalid_number", "integer too large: %s" % value)
    return int(value)


def parse_observation(text):
    """Parse observation JSON text strictly -> (data, errors)."""
    if not isinstance(text, str) or not text.strip():
        return None, [_error("empty_observation", "observation text is empty")]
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
    except _BuildError as exc:
        return None, [_error(exc.code, exc.detail)]
    except (ValueError, RecursionError) as exc:
        return None, [_error("invalid_json", "cannot parse JSON: %s" % exc)]
    return data, []


# --------------------------------------------------------------------------
# Field helpers.  Each appends stable-coded errors; builders return None
# for the affected entry so one bad entry never silently passes through.
# --------------------------------------------------------------------------

def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _clean_sha(value, field, errors):
    if not isinstance(value, str) or not SHA_RE.match(value):
        errors.append(
            _error("invalid_sha", "%s must be a 40-hex lowercase sha" % field)
        )
        return None
    return value


def _clean_pr_number(value, field, errors):
    if not _is_int(value) or value <= 0:
        errors.append(
            _error("invalid_value", "%s must be a positive integer" % field)
        )
        return None
    return value


def _build_queue(raw, errors):
    if not isinstance(raw, list) or not raw:
        errors.append(_error("invalid_value", "queue must be a non-empty list"))
        return None
    if len(raw) > MAX_ITEMS:
        errors.append(_error("invalid_value", "queue exceeds %d items" % MAX_ITEMS))
        return None
    queue = []
    seen = set()
    for index, entry in enumerate(raw):
        field = "queue[%d]" % index
        if not isinstance(entry, dict):
            errors.append(_error("invalid_type", "%s must be an object" % field))
            continue
        unknown = set(entry) - QUEUE_KEYS
        if unknown:
            errors.append(
                _error(
                    "unknown_field",
                    "%s has unknown fields: %s" % (field, sorted(unknown)),
                )
            )
            continue
        if "pr" not in entry or "expected_head" not in entry:
            # Never repair a missing expected_head from the observed
            # head: that would erase exactly the staleness signal the
            # validator exists to catch.
            errors.append(
                _error(
                    "missing_field",
                    "%s requires pr and expected_head" % field,
                )
            )
            continue
        pr = _clean_pr_number(entry["pr"], field + ".pr", errors)
        expected_head = _clean_sha(
            entry["expected_head"], field + ".expected_head", errors
        )
        state = entry.get("state", "queued")
        if state not in QUEUE_STATES:
            errors.append(
                _error("unknown_value", "%s.state is not a queue state" % field)
            )
            state = None
        if pr is None or expected_head is None or state is None:
            continue
        if pr in seen:
            errors.append(
                _error("duplicate_queue_pr", "PR %d queued twice" % pr)
            )
            continue
        seen.add(pr)
        queue.append(
            {
                "position": len(queue) + 1,
                "pr": pr,
                "expected_head": expected_head,
                "state": state,
            }
        )
    return queue if len(queue) == len(raw) else None


def _build_pull_requests(raw, queue_prs, errors):
    if not isinstance(raw, list):
        errors.append(_error("invalid_type", "pull_requests must be a list"))
        return None
    if len(raw) > MAX_ITEMS:
        errors.append(
            _error("invalid_value", "pull_requests exceeds %d items" % MAX_ITEMS)
        )
        return None
    observed = {}
    for index, entry in enumerate(raw):
        field = "pull_requests[%d]" % index
        if not isinstance(entry, dict):
            errors.append(_error("invalid_type", "%s must be an object" % field))
            continue
        pr = _clean_pr_number(entry.get("number"), field + ".number", errors)
        if pr is None:
            continue
        if pr in observed:
            errors.append(
                _error("duplicate_pull_request", "PR %d observed twice" % pr)
            )
            continue
        if pr not in queue_prs:
            errors.append(
                _error(
                    "pull_request_not_in_queue",
                    "PR %d observed but not in queue" % pr,
                )
            )
            continue
        state = entry.get("state")
        if state not in PR_STATES:
            errors.append(
                _error("unknown_value", "%s.state must be open|closed" % field)
            )
            continue
        merged = entry.get("merged")
        if merged is None and "merged_at" in entry:
            merged = entry.get("merged_at") is not None
        draft = entry.get("draft")
        mergeable = entry.get("mergeable")
        if not isinstance(merged, bool) or not isinstance(draft, bool):
            errors.append(
                _error(
                    "invalid_type",
                    "%s.merged and %s.draft must be booleans" % (field, field),
                )
            )
            continue
        if mergeable is not None and not isinstance(mergeable, bool):
            errors.append(
                _error(
                    "invalid_type",
                    "%s.mergeable must be boolean or null" % field,
                )
            )
            continue
        head = entry.get("head")
        base = entry.get("base")
        head_sha = head.get("sha") if isinstance(head, dict) else None
        base_ref = base.get("ref") if isinstance(base, dict) else None
        head_sha = _clean_sha(head_sha, field + ".head.sha", errors)
        if not isinstance(base_ref, str) or not base_ref.strip():
            errors.append(
                _error("invalid_string", "%s.base.ref must be a string" % field)
            )
            base_ref = None
        if head_sha is None or base_ref is None:
            continue
        observed[pr] = {
            "pr": pr,
            "state": state,
            "merged": merged,
            "draft": draft,
            # Preserved verbatim: null stays null so the validator
            # reports mergeable_unknown instead of guessing.
            "mergeable": mergeable,
            "head": head_sha,
            "base": base_ref,
        }
    missing = [pr for pr in queue_prs if pr not in observed]
    for pr in missing:
        errors.append(
            _error("queue_pr_missing", "PR %d in queue but not observed" % pr)
        )
    if missing or len(observed) != len(raw):
        return None
    # Snapshot order follows queue order, not observation order.
    return [observed[pr] for pr in queue_prs]


def _build_checks(raw, queue_prs, errors):
    if not isinstance(raw, list):
        errors.append(_error("invalid_type", "checks must be a list"))
        return None
    if len(raw) > MAX_ITEMS:
        errors.append(
            _error("invalid_value", "checks exceeds %d items" % MAX_ITEMS)
        )
        return None
    checks = []
    seen_prs = set()
    for index, group in enumerate(raw):
        field = "checks[%d]" % index
        if not isinstance(group, dict):
            errors.append(_error("invalid_type", "%s must be an object" % field))
            continue
        pr = _clean_pr_number(group.get("pr"), field + ".pr", errors)
        runs = group.get("check_runs")
        if pr is None:
            continue
        if pr not in queue_prs:
            errors.append(
                _error(
                    "check_pr_not_in_queue",
                    "checks for PR %d not in queue" % pr,
                )
            )
            continue
        if pr in seen_prs:
            errors.append(
                _error("duplicate_check_group", "PR %d checks given twice" % pr)
            )
            continue
        seen_prs.add(pr)
        if not isinstance(runs, list):
            errors.append(
                _error("invalid_type", "%s.check_runs must be a list" % field)
            )
            continue
        for run_index, run in enumerate(runs):
            run_field = "%s.check_runs[%d]" % (field, run_index)
            if not isinstance(run, dict):
                errors.append(
                    _error("invalid_type", "%s must be an object" % run_field)
                )
                continue
            name = run.get("name")
            status = run.get("status")
            conclusion = run.get("conclusion")
            completed_at = run.get("completed_at")
            head_sha = _clean_sha(
                run.get("head_sha"), run_field + ".head_sha", errors
            )
            if (
                not isinstance(name, str)
                or not name.strip()
                or len(name) > MAX_NAME
            ):
                errors.append(
                    _error("invalid_string", "%s.name is invalid" % run_field)
                )
                continue
            if status not in CHECK_STATUSES:
                errors.append(
                    _error(
                        "unknown_value",
                        "%s.status is not a check status" % run_field,
                    )
                )
                continue
            if conclusion is not None and conclusion not in CHECK_CONCLUSIONS:
                errors.append(
                    _error(
                        "unknown_value",
                        "%s.conclusion is not a check conclusion" % run_field,
                    )
                )
                continue
            if completed_at is not None and not isinstance(completed_at, str):
                errors.append(
                    _error(
                        "invalid_type",
                        "%s.completed_at must be string or null" % run_field,
                    )
                )
                continue
            if head_sha is None:
                continue
            # Every run is kept, including a pending rerun newer than
            # an old success: dropping it here would mask check_pending.
            checks.append(
                {
                    "pr": pr,
                    "head": head_sha,
                    "name": name,
                    "status": status,
                    "conclusion": conclusion,
                    "completed_at": completed_at,
                }
            )
    missing = [pr for pr in queue_prs if pr not in seen_prs]
    for pr in missing:
        errors.append(
            _error("queue_pr_missing", "PR %d in queue but no checks given" % pr)
        )
    return checks if not missing else None


def build_snapshot(data):
    """Observation dict -> (snapshot dict or None, errors)."""
    errors = []
    if not isinstance(data, dict):
        return None, [_error("invalid_type", "observation must be an object")]
    unknown = set(data) - TOP_KEYS - TOP_OPTIONAL_KEYS
    if unknown:
        errors.append(
            _error("unknown_field", "unknown top-level fields: %s" % sorted(unknown))
        )
    missing = TOP_KEYS - set(data)
    if missing:
        errors.append(
            _error("missing_field", "missing top-level fields: %s" % sorted(missing))
        )
    if errors:
        return None, errors

    observed_main = _clean_sha(data["observed_main"], "observed_main", errors)
    queue = _build_queue(data["queue"], errors)
    if queue is None:
        return None, errors
    queue_prs = [entry["pr"] for entry in queue]
    pull_requests = _build_pull_requests(data["pull_requests"], queue_prs, errors)
    checks = _build_checks(data["checks"], queue_prs, errors)

    required_checks = data.get("required_checks")
    if required_checks is not None:
        if (
            not isinstance(required_checks, list)
            or any(
                not isinstance(name, str) or not name.strip()
                for name in required_checks
            )
            or len(set(required_checks)) != len(required_checks)
        ):
            errors.append(
                _error(
                    "invalid_value",
                    "required_checks must be a list of unique names",
                )
            )
            required_checks = None

    if errors or observed_main is None or pull_requests is None or checks is None:
        return None, errors
    snapshot = {
        "observed_main": observed_main,
        "queue": queue,
        "pull_requests": pull_requests,
        "checks": checks,
    }
    if required_checks is not None:
        snapshot["required_checks"] = required_checks
    return snapshot, []


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Build a QA-queue freshness snapshot from a GitHub "
        "observation JSON (canary wiring for validate_qa_queue_freshness.py)."
    )
    parser.add_argument(
        "--file",
        help="observation JSON file (default: read stdin)",
    )
    args = parser.parse_args(argv)
    try:
        if args.file:
            with open(args.file, "rb") as handle:
                raw = handle.read(MAX_INPUT_BYTES + 1)
        else:
            raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    except OSError as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "writes": 0,
                    "errors": [
                        _error("unreadable_observation", "cannot read input: %s" % exc)
                    ],
                }
            )
        )
        return 2
    if len(raw) > MAX_INPUT_BYTES:
        print(
            json.dumps(
                {
                    "ok": False,
                    "writes": 0,
                    "errors": [
                        _error(
                            "observation_too_large",
                            "observation exceeds %d bytes" % MAX_INPUT_BYTES,
                        )
                    ],
                }
            )
        )
        return 2
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "writes": 0,
                    "errors": [_error("invalid_utf8", "input is not UTF-8: %s" % exc)],
                }
            )
        )
        return 2
    data, errors = parse_observation(text)
    snapshot = None
    if data is not None:
        snapshot, errors = build_snapshot(data)
    if snapshot is None:
        print(json.dumps({"ok": False, "writes": 0, "errors": errors}))
        return 2
    # Exactly the snapshot schema the validator accepts, nothing else.
    print(json.dumps(snapshot))
    return 0


if __name__ == "__main__":
    sys.exit(main())
