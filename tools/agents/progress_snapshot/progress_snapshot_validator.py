#!/usr/bin/env python3
"""Fail-closed validator for the Space/progress snapshot (Issue #141).

Run this *before* any auto-refresh of the progress Space. A snapshot may
only be published when every check passes:

- schema: required fields present with strict types (bool is not int);
- ``main_sha`` is a full 40-hex SHA and equals the expected main SHA
  supplied by the caller (mismatch => stale);
- ``updated_at`` parses with a timezone and is at most
  ``--max-age-minutes`` old (default 60; older => stale);
- ``percent`` equals the recomputation ``100 * passed / total``
  (2 decimal places);
- ``official_percent`` is non-null only with a QA verdict of PASS whose
  ``exact_head`` equals ``main_sha`` and whose ``comment_id`` is a
  positive integer; otherwise it must stay null (fail-closed);
- ``workers`` is exactly the five worker roles, never Lead;
- ``open_prs`` equals the open-PR list supplied by the caller.

Corrupt JSON, a missing file, or a missing/invalid field exits non-zero
with a machine-readable JSON reason on stdout. Exit codes: 0 = valid,
1 = validation failed (including stale), 2 = unreadable/corrupt input
or bad caller arguments. The validator never edits the snapshot and
never publishes anything itself.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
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
FUTURE_SKEW_SECONDS = 300


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value) -> bool:
    return (isinstance(value, (int, float))
            and not isinstance(value, bool))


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
    if not isinstance(data, dict):
        return ["snapshot_not_object"], False
    for field in REQUIRED_FIELDS:
        if field not in data:
            errors.append(f"missing_field:{field}")
    if errors:
        return errors, stale

    if data["schema_version"] != SCHEMA_VERSION or isinstance(
            data["schema_version"], bool):
        errors.append(f"schema_version_invalid:{data['schema_version']!r}")

    main_sha = data["main_sha"]
    if not isinstance(main_sha, str) or not EXACT_HEAD_RE.match(main_sha):
        errors.append("main_sha_invalid")
        main_sha = None
    if expected_main_sha is None:
        errors.append("missing_expected_main_sha")
    elif not EXACT_HEAD_RE.match(str(expected_main_sha)):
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
        elif age_seconds > max_age_minutes * 60:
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
    elif recomputed is not None and abs(float(percent) - recomputed) > 0.01:
        errors.append(f"percent_mismatch:{percent}!={recomputed}")

    official = data["official_percent"]
    verdict = data["qa_verdict"]
    if official is not None:
        if not _is_number(official):
            errors.append("official_percent_invalid")
        elif recomputed is not None and abs(
                float(official) - recomputed) > 0.01:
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
    elif sorted(open_prs) != sorted(expected_open_prs):
        errors.append(
            f"open_prs_mismatch:{sorted(open_prs)}"
            f"!={sorted(expected_open_prs)}")

    return errors, stale


def parse_open_prs(text):
    """Parse '200,239' (or '' for none) into a list of ints, or None."""
    if text is None:
        return None
    text = text.strip()
    if not text:
        return []
    try:
        values = [int(part.strip()) for part in text.split(",")]
    except ValueError:
        return None
    if any(value <= 0 for value in values):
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
    parser.add_argument("--max-age-minutes", type=float,
                        default=DEFAULT_MAX_AGE_MINUTES)
    args = parser.parse_args(argv)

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
    except OSError as exc:
        print(json.dumps({"ok": False, "stale": False,
                          "errors": [f"snapshot_unreadable:{exc.strerror}"]}))
        return 2
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "stale": False,
                          "errors": [f"snapshot_corrupt_json:{exc.msg}"]}))
        return 2

    errors, stale = validate(
        data, expected_main_sha=args.expected_main_sha,
        expected_open_prs=expected_open_prs, now=now,
        max_age_minutes=args.max_age_minutes)
    print(json.dumps({"ok": not errors, "stale": stale,
                      "errors": errors}, ensure_ascii=False))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
