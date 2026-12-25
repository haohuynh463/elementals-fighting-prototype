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
import json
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


def validate(data: dict) -> list[str]:
    errors: list[str] = []
    for field in ("checklist_version", "verified_at", "main_sha", "formula",
                  "denominator_rule", "pass_rule", "computed", "items"):
        if field not in data:
            errors.append(f"missing_top_level:{field}")
    if errors:
        return errors
    if data.get("official_percent") is not None and not data.get("qa_verdict"):
        errors.append("official_percent_without_qa_verdict")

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
        if not isinstance(item["weight"], int) or item["weight"] <= 0:
            errors.append(f"{item_id}:bad_weight")
        if "pass_i" in item or "partial" in item or "score" in item:
            errors.append(f"{item_id}:subjective_credit_field")
        text = f"{item['group']} {item['description']}".lower()
        for term in FORBIDDEN_SCOPE_TERMS:
            if term in text:
                errors.append(f"{item_id}:out_of_scope:{term}")
        if not isinstance(item["evidence"], list) or not item["evidence"]:
            errors.append(f"{item_id}:evidence_required")
        if item["status"] == "pass" and not item["evidence"]:
            errors.append(f"{item_id}:pass_without_evidence")
        if item["status"] in ("unknown", "blocked") and not item["blocked_by"]:
            errors.append(f"{item_id}:unknown_or_blocked_without_blocked_by")
        for field in ("owner", "gate", "review_at"):
            if not str(item[field]).strip():
                errors.append(f"{item_id}:empty_{field}")

    expected = compute(items)
    if data["computed"] != expected:
        errors.append(
            f"computed_mismatch:file={data['computed']} recomputed={expected}"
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
    args = parser.parse_args(argv)
    data = json.loads(Path(args.checklist).read_text(encoding="utf-8"))
    errors = validate(data)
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
