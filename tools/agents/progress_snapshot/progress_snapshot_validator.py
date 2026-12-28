#!/usr/bin/env python3
"""Fail-closed validator for the Space/progress snapshot (Issue #141).

Run this *before* any auto-refresh of the progress Space. A snapshot may
only be published when every check passes:

- schema: required fields present with strict types (bool is not int,
  unknown fields rejected, non-finite numbers rejected);
- ``main_sha`` is a full 40-hex SHA and equals the expected main SHA
  supplied by the caller (mismatch => stale);
- ``updated_at`` parses with a timezone and is at most
  ``--max-age-minutes`` old (default 60; older => stale);
- ``percent`` equals the recomputation ``100 * passed / total``
  rounded to 2 decimal places exactly (epsilon 1e-9 only);
- ``official_percent`` is non-null only with a QA verdict of PASS whose
  ``exact_head`` equals ``main_sha`` and whose ``comment_id`` is a
  positive integer; otherwise it must stay null (fail-closed);
- ``workers`` is exactly the five worker roles, never Lead;
- ``open_prs`` equals the open-PR list supplied by the caller.

Corrupt JSON (including deep nesting and lone-surrogate strings), a
missing file, or a missing/invalid field exits non-zero
with a machine-readable JSON reason on stdout. Exit codes: 0 = valid,
1 = validation failed (including stale), 2 = unreadable/corrupt input
or bad caller arguments. The validator never edits the snapshot and
never publishes anything itself.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import re
import sys
from pathlib import Path

SCHEMA_VERSION = 1
WORKER_ROLES = (
    "Dev-Gameplay",
    "Dev-Presentation",
    "Dev-Platform",
    "QA",
    "Character/Content",
)
REQUIRED_FIELDS = (
    "schema_version",
    "main_sha",
    "updated_at",
    "passed",
    "total",
    "percent",
    "official_percent",
    "qa_verdict",
    "workers",
    "open_prs",
)
EXACT_HEAD_RE = re.compile(r"^[0-9a-f]{40}$")
DEFAULT_MAX_AGE_MINUTES = 60
# Upper bound so a huge finite --max-age-minutes cannot disable the
# stale check (QA FAIL PR #246 G3); 43200 minutes = 30 days.
MAX_MAX_AGE_MINUTES = 43200
FUTURE_SKEW_SECONDS = 300
VERDICT_FIELDS = ("verdict", "exact_head", "comment_id")
WORKER_OBJECT_FIELDS = ("role", "state")


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value) -> bool:
    """Finite int/float only: bool, NaN and +/-Infinity are invalid."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _has_lone_surrogate(text) -> bool:
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in text)


def _contains_lone_surrogate(data) -> bool:
    """Iterative scan of every key/string (no recursion: deep input
    must not crash here). Lone surrogates cannot be encoded as UTF-8
    downstream and must fail closed (QA FAIL PR #246 G2)."""
    stack = [data]
    seen = set()
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            if _has_lone_surrogate(item):
                return True
        elif isinstance(item, dict):
            if id(item) in seen:
                continue
            seen.add(id(item))
            for key, value in item.items():
                stack.append(key)
                stack.append(value)
        elif isinstance(item, (list, tuple)):
            if id(item) in seen:
                continue
            seen.add(id(item))
            stack.extend(item)
    return False


def _max_age_ok(value) -> bool:
    return (_is_number(value) and 0 < value <= MAX_MAX_AGE_MINUTES)


def _percent_matches(value, recomputed) -> bool:
    """Exact match to the 2-decimal recomputation (epsilon 1e-9)."""
    try:
        return abs(float(value) - recomputed) <= 1e-9
    except (OverflowError, ValueError):
        return False


def parse_timestamp(value):
    """Return an aware datetime or None (naive timestamps are invalid)."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def worker_role(entry):
    """A worker entry is a role string or an object with a role field."""
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict) and isinstance(entry.get("role"), str):
        return entry["role"]
    return None


def validate(data, expected_main_sha=None, expected_open_prs=None,
             now=None, max_age_minutes=DEFAULT_MAX_AGE_MINUTES):
    """Return (errors, stale). Errors are machine-readable codes."""
    errors = []
    stale = False
    if _contains_lone_surrogate(data):
        return ["lone_surrogate_string"], False
    if not isinstance(data, dict):
        return ["snapshot_not_object"], False
    for field in REQUIRED_FIELDS:
        if field not in data:
            errors.append(f"missing_field:{field}")
    for field in sorted(set(data) - set(REQUIRED_FIELDS)):
        errors.append(f"unknown_field:{field}")
    if errors:
        return errors, stale

    max_age_ok = _max_age_ok(max_age_minutes)
    if not max_age_ok:
        errors.append("max_age_minutes_invalid")
    if now is not None and (not isinstance(now, datetime)
                            or now.tzinfo is None):
        errors.append("now_invalid")
        now = None

    if not _is_int(data["schema_version"]) or \
            data["schema_version"] != SCHEMA_VERSION:
        errors.append(f"schema_version_invalid:{data['schema_version']!r}")

    main_sha = data["main_sha"]
    if not isinstance(main_sha, str) or not EXACT_HEAD_RE.match(main_sha):
        errors.append("main_sha_invalid")
        main_sha = None
    if expected_main_sha is None:
        errors.append("missing_expected_main_sha")
    elif not isinstance(expected_main_sha, str) or \
            not EXACT_HEAD_RE.match(expected_main_sha):
        errors.append("expected_main_sha_invalid")
    elif main_sha is not None and main_sha != expected_main_sha:
        errors.append(f"stale_main_sha:{main_sha}!={expected_main_sha}")
        stale = True

    updated_at = parse_timestamp(data["updated_at"])
    if updated_at is None:
        errors.append("updated_at_invalid")
    else:
        moment = now or datetime.now(timezone.utc)
        age_seconds = (moment - updated_at).total_seconds()
        if age_seconds < -FUTURE_SKEW_SECONDS:
            errors.append("updated_at_in_future")
        elif max_age_ok and age_seconds > max_age_minutes * 60:
            errors.append(
                f"stale_updated_at:age_minutes={age_seconds / 60:.1f}"
                f">max_age_minutes={max_age_minutes}")
            stale = True

    passed, total = data["passed"], data["total"]
    counts_ok = True
    if not _is_int(passed) or passed < 0:
        errors.append("passed_invalid")
        counts_ok = False
    if not _is_int(total) or total <= 0:
        errors.append("total_invalid")
        counts_ok = False
    if counts_ok and passed > total:
        errors.append(f"passed_exceeds_total:{passed}>{total}")
        counts_ok = False

    recomputed = round(100 * passed / total, 2) if counts_ok else None
    percent = data["percent"]
    if not _is_number(percent):
        errors.append("percent_invalid")
    elif recomputed is not None and not _percent_matches(
            percent, recomputed):
        errors.append(f"percent_mismatch:{percent}!={recomputed}")

    official = data["official_percent"]
    verdict = data["qa_verdict"]
    if isinstance(verdict, dict):
        for field in sorted(set(verdict) - set(VERDICT_FIELDS)):
            errors.append(f"qa_verdict_unknown_field:{field}")
        if "verdict" in verdict and verdict["verdict"] not in (
                "PASS", "FAIL"):
            errors.append("qa_verdict_verdict_invalid")
        if "exact_head" in verdict and (
                not isinstance(verdict["exact_head"], str)
                or not EXACT_HEAD_RE.match(verdict["exact_head"])):
            errors.append("qa_verdict_exact_head_invalid")
        if "comment_id" in verdict and (
                not _is_int(verdict["comment_id"])
                or verdict["comment_id"] <= 0):
            errors.append("qa_verdict_comment_id_invalid")
    if official is not None:
        if not _is_number(official):
            errors.append("official_percent_invalid")
        elif recomputed is not None and not _percent_matches(
                official, recomputed):
            errors.append(
                f"official_percent_mismatch:{official}!={recomputed}")
        if not isinstance(verdict, dict):
            errors.append("official_percent_without_qa_verdict")
        else:
            if verdict.get("verdict") != "PASS":
                errors.append("official_percent_without_qa_pass")
            exact_head = verdict.get("exact_head")
            if not isinstance(exact_head, str) or not EXACT_HEAD_RE.match(
                    exact_head):
                errors.append("qa_verdict_exact_head_invalid")
            elif main_sha is not None and exact_head != main_sha:
                errors.append(
                    f"qa_verdict_exact_head_mismatch:{exact_head}"
                    f"!={main_sha}")
            comment_id = verdict.get("comment_id")
            if not _is_int(comment_id) or comment_id <= 0:
                errors.append("qa_verdict_comment_id_invalid")
    elif verdict is not None and not isinstance(verdict, dict):
        errors.append("qa_verdict_invalid")

    workers = data["workers"]
    if not isinstance(workers, list):
        errors.append("workers_invalid")
    else:
        roles = [worker_role(entry) for entry in workers]
        if any(role is None for role in roles):
            errors.append("worker_entry_invalid")
        for entry in workers:
            if isinstance(entry, dict):
                for field in sorted(
                        set(entry) - set(WORKER_OBJECT_FIELDS)):
                    errors.append(f"worker_unknown_field:{field}")
                if "state" in entry and (
                        not isinstance(entry["state"], str)
                        or not entry["state"].strip()):
                    errors.append("worker_state_invalid")
        if "Lead" in roles:
            errors.append("worker_lead_present")
        if len(roles) != len(WORKER_ROLES):
            errors.append(
                f"worker_count_invalid:{len(roles)}!={len(WORKER_ROLES)}")
        if sorted(role for role in roles if role) != sorted(WORKER_ROLES):
            errors.append("worker_set_mismatch")

    open_prs = data["open_prs"]
    if not isinstance(open_prs, list) or any(
            not _is_int(pr) or pr <= 0 for pr in open_prs):
        errors.append("open_prs_invalid")
    elif len(set(open_prs)) != len(open_prs):
        errors.append("open_prs_duplicate")
    elif expected_open_prs is None:
        errors.append("missing_expected_open_prs")
    elif not isinstance(expected_open_prs, list) or any(
            not _is_int(pr) or pr <= 0 for pr in expected_open_prs) or \
            len(set(expected_open_prs)) != len(expected_open_prs):
        errors.append("expected_open_prs_invalid")
    elif sorted(open_prs) != sorted(expected_open_prs):
        errors.append(
            f"open_prs_mismatch:{sorted(open_prs)}"
            f"!={sorted(expected_open_prs)}")

    # De-duplicate while preserving order (strict checks above can
    # legitimately flag the same verdict field twice).
    return list(dict.fromkeys(errors)), stale


def parse_open_prs(text):
    """Parse '200,239' (or '' for none) into a list of ints, or None."""
    if text is None:
        return None
    text = text.strip()
    if not text:
        return []
    values = []
    for part in text.split(","):
        part = part.strip()
        if not re.fullmatch(r"[0-9]+", part):
            return None
        values.append(int(part))
    if any(value <= 0 for value in values):
        return None
    if len(set(values)) != len(values):
        return None
    return values


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", help="path to the snapshot JSON file")
    parser.add_argument("--expected-main-sha", required=True,
                        help="full 40-hex SHA of current main")
    parser.add_argument("--expected-open-prs", required=True,
                        help="comma-separated open PR numbers, '' for none")
    parser.add_argument("--now", default=None,
                        help="ISO timestamp override (testing/replay)")
    parser.add_argument("--max-age-minutes", type=str,
                        default=str(DEFAULT_MAX_AGE_MINUTES))
    args = parser.parse_args(argv)

    try:
        max_age_minutes = float(args.max_age_minutes)
    except (TypeError, ValueError):
        max_age_minutes = None
    if max_age_minutes is None or not _max_age_ok(max_age_minutes):
        print(json.dumps({"ok": False, "stale": False,
                          "errors": ["max_age_minutes_invalid"]}))
        return 2
    expected_open_prs = parse_open_prs(args.expected_open_prs)
    if expected_open_prs is None:
        print(json.dumps({"ok": False, "stale": False,
                          "errors": ["expected_open_prs_invalid"]}))
        return 2
    now = None
    if args.now is not None:
        now = parse_timestamp(args.now)
        if now is None:
            print(json.dumps({"ok": False, "stale": False,
                              "errors": ["now_invalid"]}))
            return 2
    try:
        raw = Path(args.snapshot).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        print(json.dumps({"ok": False, "stale": False,
                          "errors": ["snapshot_corrupt_utf8"]}))
        return 2
    except OSError as exc:
        print(json.dumps({"ok": False, "stale": False,
                          "errors": [f"snapshot_unreadable:{exc.strerror}"]}))
        return 2

    def _no_constant(token):
        raise ValueError(f"non_finite_constant:{token}")

    def _no_duplicate_keys(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate_key:{key}")
            obj[key] = value
        return obj

    try:
        data = json.loads(raw, parse_constant=_no_constant,
                          object_pairs_hook=_no_duplicate_keys)
    except ValueError as exc:
        msg = str(exc)
        code = msg if msg.startswith(
            ("non_finite_constant:", "duplicate_key:")) \
            else f"snapshot_corrupt_json:{msg}"
        print(json.dumps({"ok": False, "stale": False,
                          "errors": [code]}))
        return 2
    except RecursionError:
        # Deep nesting (>= ~10000 levels) exhausts the JSON parser
        # recursion; report corrupt input, never a traceback (G1).
        print(json.dumps({"ok": False, "stale": False,
                          "errors": ["snapshot_corrupt"]}))
        return 2
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "stale": False,
                          "errors": [f"snapshot_corrupt_json:{exc.msg}"]}))
        return 2

    errors, stale = validate(
        data, expected_main_sha=args.expected_main_sha,
        expected_open_prs=expected_open_prs, now=now,
        max_age_minutes=max_age_minutes)
    # ensure_ascii (default) keeps stdout encodable even if an error
    # code ever embeds an unusual field name.
    print(json.dumps({"ok": not errors, "stale": stale,
                      "errors": errors}))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
