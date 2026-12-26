#!/usr/bin/env python3
"""Validate the fixed-denominator infrastructure progress checklist.

The percent is exact arithmetic over binary pass values only:
    percent = 100 * sum(weight_i * pass_i) / sum(weight_i)
pass_i is 1 only for status == "pass"; fail, unknown and blocked are 0.
There is no partial or subjective credit. The computed percent in the
checklist must match a recomputation, and official_percent must stay null
until an independent QA verdict passes the exact head.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import re
import sys
from pathlib import Path

STATUSES = {"pass", "fail", "unknown", "blocked"}
REQUIRED_ITEM_FIELDS = {
    "id",
    "group",
    "description",
    "weight",
    "owner",
    "status",
    "gate",
    "evidence",
    "blocked_by",
    "review_at",
}
# Scope guard: game/content work never enters the infrastructure denominator.
FORBIDDEN_SCOPE_TERMS = ("red metal", "animation", "combat feel", "pixel idle")
# Denominator lock: weights are frozen per checklist version. Changing any
# weight (even while keeping the sum), adding or removing an item requires a
# new checklist_version; the validator rejects in-version nudging.
VERSION_DENOMINATORS = {"v1": 100}
VERSION_WEIGHT_FINGERPRINTS = {
    "v1": {
        "INFRA-01": 8,
        "INFRA-02": 5,
        "INFRA-03": 8,
        "INFRA-04": 6,
        "INFRA-05": 6,
        "INFRA-06": 6,
        "INFRA-07": 6,
        "INFRA-08": 5,
        "INFRA-09": 8,
        "INFRA-10": 8,
        "INFRA-11": 6,
        "INFRA-12": 8,
        "INFRA-13": 10,
        "INFRA-14": 4,
        "INFRA-15": 6,
    }
}
EXACT_HEAD_RE = re.compile(r"^[0-9a-f]{40}$")


def compute(items: list[dict]) -> dict:
    denominator = sum(item["weight"] for item in items)
    numerator = sum(item["weight"] for item in items if item["status"] == "pass")
    percent = round(100 * numerator / denominator, 2) if denominator else 0.0
    return {
        "numerator_weight": numerator,
        "denominator_weight": denominator,
        "percent": percent,
        "items_total": len(items),
        "items_pass": sum(1 for item in items if item["status"] == "pass"),
        "items_fail": sum(1 for item in items if item["status"] == "fail"),
        "items_unknown": sum(1 for item in items if item["status"] == "unknown"),
        "items_blocked": sum(1 for item in items if item["status"] == "blocked"),
    }


def validate(data: dict, expected_main_sha: str | None = None,
             now: datetime | None = None, max_age_hours: float = 24) -> list[str]:
    errors: list[str] = []
    for field in ("checklist_version", "verified_at", "main_sha", "formula",
                  "denominator_rule", "pass_rule", "computed", "items",
                  "status", "official_percent", "qa_verdict"):
        if field not in data:
            errors.append(f"missing_top_level:{field}")
    if errors:
        return errors
    version = data.get("checklist_version")
    if version not in VERSION_DENOMINATORS:
        errors.append(f"unknown_checklist_version:{version}")
    qa_verdict = data.get("qa_verdict")
    status = str(data.get("status", ""))
    if not status.strip():
        errors.append("status_empty")
    if status.startswith("draft") and data.get("official_percent") is not None:
        errors.append("draft_official_percent_not_null")
    if data.get("official_percent") is not None and not status.startswith("qa-pass"):
        errors.append("official_percent_without_qa_pass_status")
    if data.get("official_percent") is not None and not qa_verdict:
        errors.append("official_percent_without_qa_verdict")
    main_sha = str(data.get("main_sha", ""))
    if not EXACT_HEAD_RE.match(main_sha):
        errors.append("main_sha_invalid")
    elif expected_main_sha and main_sha != expected_main_sha:
        errors.append(f"main_sha_stale:{main_sha}!={expected_main_sha}")
    try:
        verified_at = datetime.fromisoformat(str(data.get("verified_at", "")))
        if verified_at.tzinfo is None:
            errors.append("verified_at_naive")
        else:
            current = now or datetime.now(timezone.utc)
            if verified_at > current + timedelta(minutes=5):
                errors.append("verified_at_future")
            elif current - verified_at > timedelta(hours=max_age_hours):
                errors.append("verified_at_stale")
    except ValueError:
        errors.append("verified_at_invalid")
    if qa_verdict is not None:
        # A verdict must be traceable: structured pass + comment id + exact
        # head. A bare string such as "x" never unlocks official_percent.
        if not isinstance(qa_verdict, dict):
            errors.append("qa_verdict_unstructured")
        else:
            if qa_verdict.get("verdict") != "pass":
                errors.append("qa_verdict_not_pass")
            comment_id = qa_verdict.get("comment_id")
            if type(comment_id) is not int or comment_id <= 0:
                errors.append("qa_verdict_comment_id_invalid")
            exact_head = str(qa_verdict.get("exact_head", ""))
            if not EXACT_HEAD_RE.match(exact_head):
                errors.append("qa_verdict_exact_head_invalid")
            elif exact_head != main_sha:
                errors.append(f"qa_verdict_exact_head_mismatch:{exact_head}!={main_sha}")

    items = data["items"]
    if not isinstance(items, list) or not items:
        return ["items_empty"]
    seen: set[str] = set()
    for item in items:
        item_id = item.get("id", "<missing>")
        missing = REQUIRED_ITEM_FIELDS - set(item)
        if missing:
            errors.append(f"{item_id}:missing_fields:{','.join(sorted(missing))}")
            continue
        if item_id in seen:
            errors.append(f"{item_id}:duplicate_id")
        seen.add(item_id)
        if item["status"] not in STATUSES:
            errors.append(f"{item_id}:bad_status:{item['status']}")
        # bool is a subclass of int: weight true/false is never a weight.
        if type(item["weight"]) is not int or item["weight"] <= 0:
            errors.append(f"{item_id}:bad_weight")
        if "pass_i" in item or "partial" in item or "score" in item:
            errors.append(f"{item_id}:subjective_credit_field")
        text = f"{item['group']} {item['description']}".lower()
        for term in FORBIDDEN_SCOPE_TERMS:
            if term in text:
                errors.append(f"{item_id}:out_of_scope:{term}")
        if not isinstance(item["evidence"], list) or not item["evidence"]:
            errors.append(f"{item_id}:evidence_required")
        elif any(
            not isinstance(entry, str) or not entry.strip()
            for entry in item["evidence"]
        ):
            errors.append(f"{item_id}:evidence_empty_string")
        if item["status"] == "pass" and not item["evidence"]:
            errors.append(f"{item_id}:pass_without_evidence")
        if item["status"] in ("unknown", "blocked") and not item["blocked_by"]:
            errors.append(f"{item_id}:unknown_or_blocked_without_blocked_by")
        for field in ("owner", "gate", "review_at"):
            if not str(item[field]).strip():
                errors.append(f"{item_id}:empty_{field}")

    if version in VERSION_WEIGHT_FINGERPRINTS:
        fingerprint = VERSION_WEIGHT_FINGERPRINTS[version]
        actual_weights = {
            item.get("id"): item.get("weight")
            for item in items
            if isinstance(item, dict)
        }
        if actual_weights != fingerprint:
            errors.append(f"weight_fingerprint_mismatch:{version}")
    weights_valid = all(
        isinstance(item, dict) and type(item.get("weight")) is int
        for item in items
    )
    if not weights_valid:
        return errors
    expected = compute(items)
    if version in VERSION_DENOMINATORS:
        locked = VERSION_DENOMINATORS[version]
        if expected["denominator_weight"] != locked:
            errors.append(
                f"denominator_not_locked:{version}:"
                f"{expected['denominator_weight']}!={locked}"
            )
    computed = data["computed"] if isinstance(data["computed"], dict) else {}
    if computed.get("numerator_weight") != expected["numerator_weight"]:
        errors.append("numerator_mismatch")
    if computed.get("denominator_weight") != expected["denominator_weight"]:
        errors.append("denominator_mismatch")
    if data["computed"] != expected:
        errors.append(
            f"computed_mismatch:file={data['computed']} recomputed={expected}"
        )
    official = data.get("official_percent")
    if official is not None and official != expected["percent"]:
        errors.append(
            f"official_percent_mismatch:{official}!={expected['percent']}"
        )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "checklist",
        nargs="?",
        default="docs/agents/infra-progress-checklist.json",
        help="path to infra-progress-checklist.json",
    )
    parser.add_argument("--expected-main-sha", default=None)
    parser.add_argument("--max-age-hours", type=float, default=24)
    args = parser.parse_args(argv)
    data = json.loads(Path(args.checklist).read_text(encoding="utf-8"))
    errors = validate(data, expected_main_sha=args.expected_main_sha,
                      max_age_hours=args.max_age_hours)
    if errors:
        for error in errors:
            print(f"FAIL {error}")
        return 1
    computed = compute(data["items"])
    print(
        "PASS infra-progress {version}: {num}/{den} = {pct:.2f}% "
        "({passed}/{total} items pass, official_percent={official})".format(
            version=data["checklist_version"],
            num=computed["numerator_weight"],
            den=computed["denominator_weight"],
            pct=computed["percent"],
            passed=computed["items_pass"],
            total=computed["items_total"],
            official=data.get("official_percent"),
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
