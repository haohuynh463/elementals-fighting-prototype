#!/usr/bin/env python3
"""Validate heartbeat-owner pilot fixtures against the contract oracle.

Pilot only: ``decide`` mirrors docs/agents/heartbeat-owner-contract.md so the
fixture set is self-checking. It is not production wiring; Dev-Platform owns
the helper implementation and QA verdicts the exact head independently.

Run: python3 -m unittest tools.agents.heartbeat_owner.test_fixtures
or:  python3 tools/agents/heartbeat_owner/test_fixtures.py
"""

import json
import pathlib
import time
import unittest

HERE = pathlib.Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures.json"

WRITE_ACTIONS = {"owner_heartbeat", "surrogate_heartbeat", "takeover_heartbeat"}
TERMINAL_STATES = {"done", "blocked", "superseded"}
REQUIRED_INPUT_FIELDS = {
    "actor_role", "assigned_role", "actor_is_owner", "event_id",
    "assigned_event_id", "fence", "current_fence", "state",
    "seconds_since_last_heartbeat", "progress_fingerprint",
    "last_fingerprint", "evidence", "next_step", "has_checkpoint",
    "cycles_without_progress", "idempotency_seen",
    "timestamp_offset_seconds", "target_files_match",
    "takeover_authorized", "malformed",
}


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def decide(case_input, doc):
    """Return (action, heartbeat_write) per the heartbeat-owner contract."""
    thresholds = doc["thresholds_seconds"]
    # 1. Malformed payload / wrong types / unknown state: fail closed.
    if case_input.get("malformed") is not None:
        return "reject_fail_closed", False
    if not _is_int(case_input["seconds_since_last_heartbeat"]):
        return "reject_fail_closed", False
    if not _is_int(case_input["fence"]) or not _is_int(case_input["current_fence"]):
        return "reject_fail_closed", False
    if case_input["state"] not in doc["states"]:
        return "reject_fail_closed", False
    # 2. Wrong/unknown role, wrong event, wrong fence, wrong targets: no write.
    if case_input["actor_role"] not in doc["roles"]:
        return "reject_zero_write", False
    if case_input["actor_role"] != case_input["assigned_role"]:
        return "reject_zero_write", False
    if case_input["event_id"] != case_input["assigned_event_id"]:
        return "reject_zero_write", False
    if case_input["fence"] != case_input["current_fence"]:
        return "reject_zero_write", False
    if not case_input["target_files_match"]:
        return "reject_zero_write", False
    # 3. Terminal states stop heartbeat immediately (DONE/BLOCKED race).
    if case_input["state"] in TERMINAL_STATES:
        return "stop_terminal", False
    # 4. Clock skew beyond tolerance / negative values: fail closed.
    if case_input["timestamp_offset_seconds"] > thresholds["clock_skew_tolerance"]:
        return "reject_fail_closed", False
    if case_input["seconds_since_last_heartbeat"] < 0:
        return "reject_fail_closed", False
    if case_input["cycles_without_progress"] < 0:
        return "reject_fail_closed", False
    # 5. Idempotency: event_id + fingerprint + window admits one write.
    if case_input["idempotency_seen"]:
        return "duplicate_suppressed", False
    # 6. Empty heartbeat content is never written.
    if not str(case_input["evidence"]).strip():
        return "no_empty_heartbeat", False
    if not str(case_input["next_step"]).strip():
        return "no_empty_heartbeat", False
    if not str(case_input["progress_fingerprint"]).strip():
        return "no_empty_heartbeat", False
    if not case_input["has_checkpoint"]:
        return "no_empty_heartbeat", False
    # 7. Unchanged fingerprint: no empty heartbeat; escalate after 2 cycles.
    if case_input["progress_fingerprint"] == case_input["last_fingerprint"]:
        if case_input["cycles_without_progress"] >= thresholds[
            "no_progress_cycles_before_escalate"
        ]:
            return "escalate_no_progress", False
        return "no_empty_heartbeat", False
    # 8. Owner with genuinely new progress heartbeats.
    if case_input["actor_is_owner"]:
        return "owner_heartbeat", True
    # 9. Duplicate-loser: silent while fresh (<=240s), surrogate with new
    #    progress after that, takeover only at >=300s when authorized.
    age = case_input["seconds_since_last_heartbeat"]
    if age <= thresholds["duplicate_loser_silent_max_age"]:
        return "silent_duplicate", False
    if age >= thresholds["stale_heartbeat_age"] and case_input["takeover_authorized"]:
        return "takeover_heartbeat", True
    return "surrogate_heartbeat", True


def load_doc():
    return json.loads(FIXTURES.read_text(encoding="utf-8"))


class HeartbeatOwnerFixturesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = load_doc()
        cls.cases = cls.doc["cases"]

    def test_schema_and_thresholds(self):
        self.assertEqual(self.doc["contract_id"], "heartbeat-owner")
        self.assertEqual(
            self.doc["thresholds_seconds"],
            {
                "duplicate_loser_silent_max_age": 240,
                "stale_heartbeat_age": 300,
                "clock_skew_tolerance": 60,
                "no_progress_cycles_before_escalate": 2,
            },
        )
        for case in self.cases:
            self.assertEqual(set(case["input"]), REQUIRED_INPUT_FIELDS, case["id"])
            self.assertIn(case["expected"]["action"], self.doc["actions"], case["id"])
            self.assertIsInstance(case["expected"]["heartbeat_write"], bool, case["id"])
            self.assertEqual(
                case["expected"]["heartbeat_write"],
                case["expected"]["action"] in WRITE_ACTIONS,
                case["id"],
            )

    def test_unique_case_ids_and_category_coverage(self):
        ids = [case["id"] for case in self.cases]
        self.assertEqual(len(ids), len(set(ids)), "duplicate case id")
        covered = {case["category"] for case in self.cases}
        self.assertEqual(covered, set(self.doc["required_categories"]))
        for category in self.doc["required_categories"]:
            count = sum(1 for case in self.cases if case["category"] == category)
            self.assertGreaterEqual(count, 2, category)

    def test_every_action_is_exercised(self):
        exercised = {case["expected"]["action"] for case in self.cases}
        self.assertEqual(exercised, set(self.doc["actions"]))

    def test_expected_action_for_every_case(self):
        for case in self.cases:
            with self.subTest(case=case["id"]):
                action, write = decide(case["input"], self.doc)
                self.assertEqual(action, case["expected"]["action"])
                self.assertEqual(write, case["expected"]["heartbeat_write"])

    def test_boundary_ages_are_exact(self):
        by_id = {case["id"]: case for case in self.cases}
        self.assertEqual(
            by_id["boundary-duplicate-age-240"]["input"][
                "seconds_since_last_heartbeat"
            ],
            240,
        )
        self.assertEqual(
            by_id["boundary-duplicate-age-300-takeover-authorized"]["input"][
                "seconds_since_last_heartbeat"
            ],
            300,
        )

    def test_overhead_is_small(self):
        start = time.perf_counter()
        for _ in range(200):
            for case in self.cases:
                decide(case["input"], self.doc)
        elapsed_ms = (time.perf_counter() - start) * 1000
        per_case_ms = elapsed_ms / (200 * len(self.cases))
        # Pilot oracle must stay far below any heartbeat cadence budget.
        self.assertLess(per_case_ms, 1.0, f"{per_case_ms:.4f} ms/case")


if __name__ == "__main__":
    doc = load_doc()
    start = time.perf_counter()
    for case in doc["cases"]:
        decide(case["input"], doc)
    elapsed_ms = (time.perf_counter() - start) * 1000
    print(f"fixtures: {len(doc['cases'])} cases, decide overhead {elapsed_ms:.3f} ms total")
    unittest.main(verbosity=2)
