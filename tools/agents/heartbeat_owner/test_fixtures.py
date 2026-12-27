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
WRITE_STATES = {"claimed", "working"}
REQUIRED_INPUT_FIELDS = {
    "actor_role", "assigned_role", "actor_is_owner", "event_id",
    "assigned_event_id", "fence", "current_fence", "state",
    "seconds_since_last_heartbeat", "progress_fingerprint",
    "last_fingerprint", "evidence", "next_step", "has_checkpoint",
    "cycles_without_progress", "idempotency_seen",
    "timestamp_offset_seconds", "target_files_match",
    "takeover_authorized", "malformed",
}
# Exact-type field groups: no truthy/string/number coercion is ever applied.
STRING_FIELDS = {
    "actor_role", "assigned_role", "event_id", "assigned_event_id", "state",
}
# Content strings: wrong type is malformed; empty/whitespace is handled as
# no_empty_heartbeat below (never a write either way).
CONTENT_STRING_FIELDS = {"progress_fingerprint", "evidence", "next_step"}
BOOL_FIELDS = {
    "actor_is_owner", "has_checkpoint", "idempotency_seen",
    "target_files_match", "takeover_authorized",
}
# Inclusive integer domains. Bool is not int; float/str/None/NaN/Infinity and
# out-of-domain (including huge) values are malformed, never coerced.
INT_DOMAINS = {
    "fence": (1, 1_000_000_000),
    "current_fence": (1, 1_000_000_000),
    "seconds_since_last_heartbeat": (0, 31_536_000),
    "cycles_without_progress": (0, 1_000_000),
    "timestamp_offset_seconds": (-86_400, 86_400),
}


def _is_int(value):
    return type(value) is int


def _strict_input_ok(case_input):
    """True only for a dict with the exact field set and exact types."""
    if type(case_input) is not dict:
        return False
    if set(case_input) != REQUIRED_INPUT_FIELDS:
        return False
    for field in STRING_FIELDS:
        value = case_input[field]
        if type(value) is not str or not value.strip():
            return False
    for field in CONTENT_STRING_FIELDS:
        if type(case_input[field]) is not str:
            return False
    # last_fingerprint may be "" (no prior heartbeat); a non-empty value must
    # carry real content, and any non-string is malformed.
    last = case_input["last_fingerprint"]
    if type(last) is not str or (last and not last.strip()):
        return False
    for field in BOOL_FIELDS:
        if type(case_input[field]) is not bool:
            return False
    for field, (low, high) in INT_DOMAINS.items():
        value = case_input[field]
        if not _is_int(value) or not low <= value <= high:
            return False
    return True


def decide(case_input, doc):
    """Return (action, heartbeat_write) per the heartbeat-owner contract.

    Strict validation runs first and never raises: a non-object input, a
    missing or extra/unknown field, a wrong type (including bool-as-int,
    string-as-bool and str()-coercible content), an out-of-domain number or
    an unknown state is ``reject_fail_closed`` with ``write=False``.
    """
    thresholds = doc["thresholds_seconds"]
    # 1. Exact schema + exact types + numeric domains + malformed flag and
    #    unknown state: fail closed, zero write, no exception.
    if not _strict_input_ok(case_input):
        return "reject_fail_closed", False
    if case_input["malformed"] is not None:
        return "reject_fail_closed", False
    if case_input["state"] not in doc["states"]:
        return "reject_fail_closed", False
    # 2. Wrong/unknown role, wrong event, wrong fence, wrong targets: no write.
    if case_input["actor_role"] not in doc["roles"]:
        return "reject_zero_write", False
    if case_input["assigned_role"] not in doc["roles"]:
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
    # 4. No owner exists before the winning CLAIM: assigned never writes.
    #    Only claimed/working may write a heartbeat.
    if case_input["state"] not in WRITE_STATES:
        return "reject_zero_write", False
    # 5. Clock skew beyond tolerance: fail closed. (Negative age/cycles and
    #    out-of-domain offsets already failed strict validation above.)
    if case_input["timestamp_offset_seconds"] > thresholds["clock_skew_tolerance"]:
        return "reject_fail_closed", False
    # 6. Idempotency: event_id + fingerprint + window admits one write.
    if case_input["idempotency_seen"]:
        return "duplicate_suppressed", False
    # 7. Empty heartbeat content is never written.
    if not case_input["evidence"].strip():
        return "no_empty_heartbeat", False
    if not case_input["next_step"].strip():
        return "no_empty_heartbeat", False
    if not case_input["progress_fingerprint"].strip():
        return "no_empty_heartbeat", False
    if not case_input["has_checkpoint"]:
        return "no_empty_heartbeat", False
    # 8. Unchanged fingerprint: no empty heartbeat; escalate after 2 cycles.
    if case_input["progress_fingerprint"] == case_input["last_fingerprint"]:
        if case_input["cycles_without_progress"] >= thresholds[
            "no_progress_cycles_before_escalate"
        ]:
            return "escalate_no_progress", False
        return "no_empty_heartbeat", False
    # 9. Owner with genuinely new progress heartbeats.
    if case_input["actor_is_owner"]:
        return "owner_heartbeat", True
    # 10. Duplicate-loser: silent while fresh (<=240s), surrogate with new
    #     progress after that, takeover only at >=300s when authorized.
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
            self.assertLessEqual(
                set(case), {"id", "category", "input", "expected",
                            "schema_violation"}, case["id"])
            self.assertEqual(set(case["expected"]),
                             {"action", "heartbeat_write"}, case["id"])
            violation = case.get("schema_violation")
            if violation is None:
                self.assertEqual(set(case["input"]), REQUIRED_INPUT_FIELDS,
                                 case["id"])
            elif violation == "non_object":
                self.assertNotIsInstance(case["input"], dict, case["id"])
            elif violation.startswith("missing:"):
                field = violation.split(":", 1)[1]
                self.assertEqual(set(case["input"]),
                                 REQUIRED_INPUT_FIELDS - {field}, case["id"])
            elif violation.startswith("extra:"):
                field = violation.split(":", 1)[1]
                self.assertEqual(set(case["input"]),
                                 REQUIRED_INPUT_FIELDS | {field}, case["id"])
            else:
                self.fail(f"unknown schema_violation {violation!r}")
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

    def _valid_input(self, **overrides):
        case = next(c for c in self.cases
                    if c["id"] == "fresh-owner-new-progress")
        data = dict(case["input"])
        data.update(overrides)
        return data

    def test_missing_and_extra_fields_fail_closed(self):
        for field in sorted(REQUIRED_INPUT_FIELDS):
            data = self._valid_input()
            del data[field]
            self.assertEqual(decide(data, self.doc),
                             ("reject_fail_closed", False), field)
        for field in ("admin_override", "unknown_field"):
            data = self._valid_input(**{field: True})
            self.assertEqual(decide(data, self.doc),
                             ("reject_fail_closed", False), field)
        for bad in (None, [], "x", 123, True):
            self.assertEqual(decide(bad, self.doc),
                             ("reject_fail_closed", False), repr(bad))

    def test_wrong_types_never_write(self):
        bad_values = [123, None, True, ["x"], {"x": 1}, 1.5]
        for field in ("evidence", "next_step", "progress_fingerprint",
                      "event_id", "assigned_event_id", "actor_role",
                      "assigned_role", "state", "last_fingerprint"):
            for value in bad_values:
                data = self._valid_input(**{field: value})
                self.assertEqual(decide(data, self.doc),
                                 ("reject_fail_closed", False),
                                 f"{field}={value!r}")
        for field in ("actor_is_owner", "has_checkpoint", "idempotency_seen",
                      "target_files_match", "takeover_authorized"):
            for value in ("false", "true", 0, 1, None, [], {}):
                data = self._valid_input(**{field: value})
                self.assertEqual(decide(data, self.doc),
                                 ("reject_fail_closed", False),
                                 f"{field}={value!r}")

    def test_numeric_seam_fail_closed(self):
        import math
        for field in ("fence", "current_fence",
                      "seconds_since_last_heartbeat",
                      "cycles_without_progress", "timestamp_offset_seconds"):
            for value in (True, False, 1.0, "1", None, math.nan, math.inf,
                          -math.inf, 10 ** 400, [], {}):
                data = self._valid_input(**{field: value})
                self.assertEqual(decide(data, self.doc),
                                 ("reject_fail_closed", False),
                                 f"{field}={value!r}")
        for field, value in (("fence", 0), ("fence", -1),
                             ("current_fence", 0), ("current_fence", -1),
                             ("seconds_since_last_heartbeat", -1),
                             ("cycles_without_progress", -1),
                             ("timestamp_offset_seconds", -86_401),
                             ("timestamp_offset_seconds", 86_401)):
            data = self._valid_input(**{field: value})
            self.assertEqual(decide(data, self.doc),
                             ("reject_fail_closed", False), f"{field}={value}")

    def test_assigned_state_never_writes(self):
        for owner in (True, False):
            data = self._valid_input(
                state="assigned", actor_is_owner=owner,
                seconds_since_last_heartbeat=300, takeover_authorized=True)
            self.assertEqual(decide(data, self.doc),
                             ("reject_zero_write", False), owner)
        for state in ("claimed", "working"):
            data = self._valid_input(state=state)
            self.assertEqual(decide(data, self.doc),
                             ("owner_heartbeat", True), state)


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
