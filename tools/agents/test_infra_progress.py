#!/usr/bin/env python3
"""Fault-injection tests for tools/agents/infra_progress.py."""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import infra_progress  # noqa: E402

CHECKLIST = (
    Path(__file__).resolve().parents[2]
    / "docs" / "agents" / "infra-progress-checklist.json"
)


def load() -> dict:
    return json.loads(CHECKLIST.read_text(encoding="utf-8"))


class InfraProgressTest(unittest.TestCase):
    def test_real_checklist_is_valid_and_exact(self) -> None:
        data = load()
        self.assertEqual(infra_progress.validate(data), [])
        computed = infra_progress.compute(data["items"])
        self.assertEqual(computed["denominator_weight"], 100)
        self.assertEqual(
            computed["percent"],
            round(100 * computed["numerator_weight"] / 100, 2),
        )
        self.assertIsNone(data["official_percent"])

    def test_unknown_and_fail_count_zero(self) -> None:
        items = [
            {"weight": 30, "status": "pass"},
            {"weight": 30, "status": "unknown"},
            {"weight": 40, "status": "fail"},
        ]
        computed = infra_progress.compute(items)
        self.assertEqual(computed["numerator_weight"], 30)
        self.assertEqual(computed["percent"], 30.0)

    def test_percent_mismatch_is_rejected(self) -> None:
        data = load()
        data["computed"]["percent"] = 73.0
        self.assertTrue(
            any(e.startswith("computed_mismatch")
                for e in infra_progress.validate(data))
        )

    def test_weight_change_without_recompute_is_rejected(self) -> None:
        data = load()
        data["items"][0]["weight"] += 1
        self.assertTrue(infra_progress.validate(data))

    def test_duplicate_id_is_rejected(self) -> None:
        data = load()
        data["items"][1]["id"] = data["items"][0]["id"]
        self.assertTrue(
            any("duplicate_id" in e for e in infra_progress.validate(data))
        )

    def test_pass_without_evidence_is_rejected(self) -> None:
        data = load()
        for item in data["items"]:
            if item["status"] == "pass":
                item["evidence"] = []
                break
        self.assertTrue(infra_progress.validate(data))

    def test_partial_credit_field_is_rejected(self) -> None:
        data = load()
        data["items"][0]["partial"] = 0.5
        self.assertTrue(
            any("subjective_credit_field" in e
                for e in infra_progress.validate(data))
        )

    def test_game_scope_item_is_rejected(self) -> None:
        data = load()
        item = copy.deepcopy(data["items"][0])
        item["id"] = "INFRA-99"
        item["description"] = "Red Metal pixel idle progress"
        data["items"].append(item)
        data["computed"] = infra_progress.compute(data["items"])
        self.assertTrue(
            any("out_of_scope" in e for e in infra_progress.validate(data))
        )

    def test_official_percent_without_qa_is_rejected(self) -> None:
        data = load()
        data["official_percent"] = data["computed"]["percent"]
        self.assertIn(
            "official_percent_without_qa_verdict",
            infra_progress.validate(data),
        )

    def test_weight_change_with_recompute_is_rejected(self) -> None:
        # QA fault injection: 8 -> 9 with computed recomputed (denominator
        # 101 inside v1) must still fail the denominator/fingerprint lock.
        data = load()
        data["items"][0]["weight"] += 1
        data["computed"] = infra_progress.compute(data["items"])
        errors = infra_progress.validate(data)
        self.assertTrue(
            any(e.startswith("denominator_not_locked") for e in errors)
        )
        self.assertTrue(
            any(e.startswith("weight_fingerprint_mismatch") for e in errors)
        )

    def test_weight_swap_keeping_denominator_is_rejected(self) -> None:
        data = load()
        data["items"][0]["weight"] += 1
        data["items"][1]["weight"] -= 1
        data["computed"] = infra_progress.compute(data["items"])
        self.assertTrue(
            any(
                e.startswith("weight_fingerprint_mismatch")
                for e in infra_progress.validate(data)
            )
        )

    def test_official_percent_with_bare_string_verdict_is_rejected(
        self,
    ) -> None:
        data = load()
        data["official_percent"] = 99
        data["qa_verdict"] = "x"
        errors = infra_progress.validate(data)
        self.assertIn("qa_verdict_unstructured", errors)
        self.assertTrue(
            any(e.startswith("official_percent_mismatch") for e in errors)
        )

    def test_official_percent_with_structured_pass_verdict(self) -> None:
        data = load()
        data["status"] = "qa-pass"
        data["official_percent"] = data["computed"]["percent"]
        data["qa_verdict"] = {
            "verdict": "pass",
            "comment_id": 8071178145,
            "exact_head": data["main_sha"],
        }
        self.assertEqual(infra_progress.validate(data), [])

    def test_official_percent_with_fail_verdict_is_rejected(self) -> None:
        data = load()
        data["official_percent"] = data["computed"]["percent"]
        data["qa_verdict"] = {
            "verdict": "fail",
            "comment_id": 8071178145,
            "exact_head": data["main_sha"],
        }
        self.assertIn(
            "qa_verdict_not_pass", infra_progress.validate(data)
        )

    def test_pass_with_empty_string_evidence_is_rejected(self) -> None:
        data = load()
        for item in data["items"]:
            if item["status"] == "pass":
                item["evidence"] = [""]
                break
        self.assertTrue(
            any(
                "evidence_empty_string" in e
                for e in infra_progress.validate(data)
            )
        )

    def test_bool_weight_is_rejected(self) -> None:
        data = load()
        data["items"][0]["weight"] = True
        self.assertTrue(
            any("bad_weight" in e for e in infra_progress.validate(data))
        )

    def test_unknown_without_blocked_by_is_rejected(self) -> None:
        data = load()
        for item in data["items"]:
            if item["status"] == "unknown":
                item["blocked_by"] = []
                break
        self.assertTrue(infra_progress.validate(data))


    def test_exact_head_mismatch_is_rejected(self) -> None:
        data = load()
        data["status"] = "qa-pass"
        data["official_percent"] = data["computed"]["percent"]
        data["qa_verdict"] = {"verdict": "pass", "comment_id": 123456,
                              "exact_head": "f" * 40}
        self.assertTrue(any(e.startswith("qa_verdict_exact_head_mismatch")
                            for e in infra_progress.validate(data)))


if __name__ == "__main__":
    unittest.main()
