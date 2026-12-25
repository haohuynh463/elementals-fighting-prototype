#!/usr/bin/env python3
"""Fault-injection tests for tools/agents/learning_gate.py (Issue #141)."""

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import learning_gate  # noqa: E402

CURRICULUM_SHA = "a" * 64
TEST_SHA = "b" * 64
HEAD = "c" * 40


def valid_registry():
    roles = []
    for role in learning_gate.REQUIRED_ROLES:
        examiner = "QA" if role != "QA" else "Dev-Presentation"
        roles.append(
            {
                "role": role,
                "skill_area": f"{role.lower()}-core",
                "curriculum_path": f"docs/agents/curriculum/{role}.md",
                "curriculum_version": "1.0.0",
                "curriculum_sha256": CURRICULUM_SHA,
                "trigger_evidence": "issue-141-comment-1",
                "owner": role,
                "examiner_role": examiner,
                "read_receipt": {
                    "reader_role": role,
                    "curriculum_version": "1.0.0",
                    "curriculum_sha256": CURRICULUM_SHA,
                    "read_at": "2026-12-26T00:00:00+07:00",
                },
                "exercise_paths": [f"docs/agents/exercises/{role}.md"],
                "test_path": f"docs/agents/tests/{role}.md",
                "test_sha256": TEST_SHA,
                "tested_exact_head": HEAD,
                "verdict": {
                    "comment_id": 123,
                    "exact_head": HEAD,
                    "result": "pass",
                },
                "gate_state": "unlocked",
                "incident_id": None,
                "detected_at": None,
                "deadline": "2026-12-26T02:00:00+07:00",
                "blocked_work": "game",
                "blocked_by": [],
                "review_at": "infrastructure-gate",
                "applies_to": "all-roles-including-lead",
                "enforcement": "advisory",
                "source": "issue-141",
                "related_work_state": "blocked",
            }
        )
    return {
        "schema_version": 1,
        "infrastructure_gate": {
            "state": "passed",
            "evidence": "pilot-20-assignment-report",
        },
        "game_gate": {"state": "unlocked"},
        "roles": roles,
        "incidents": [],
    }


def entry(registry, role):
    return next(e for e in registry["roles"] if e["role"] == role)


class LearningGateTest(unittest.TestCase):
    def assertViolation(self, registry, needle):
        violations = learning_gate.validate(registry)
        self.assertTrue(
            any(needle in v for v in violations),
            f"{needle!r} not in {violations}",
        )

    def test_valid_registry_passes(self):
        self.assertEqual(learning_gate.validate(valid_registry()), [])

    def test_locked_gate_blocks(self):
        registry = valid_registry()
        entry(registry, "Lead")["gate_state"] = "locked"
        self.assertViolation(registry, "role:Lead:gate_locked")
        self.assertViolation(registry, "game_unlocked_before_all_roles_pass")

    def test_missing_test_blocks(self):
        registry = valid_registry()
        entry(registry, "Dev-Platform")["test_path"] = None
        entry(registry, "Dev-Platform")["test_sha256"] = None
        self.assertViolation(registry, "test_path_missing")

    def test_missing_read_receipt_and_exercise_block(self):
        registry = valid_registry()
        entry(registry, "QA")["read_receipt"] = None
        entry(registry, "QA")["exercise_paths"] = []
        self.assertViolation(registry, "read_receipt_missing")
        self.assertViolation(registry, "exercise_paths_missing")

    def test_lead_self_exam_blocks(self):
        registry = valid_registry()
        entry(registry, "Lead")["examiner_role"] = "Lead"
        self.assertViolation(registry, "role:Lead:examiner_is_learner")

    def test_qa_self_exam_blocks(self):
        registry = valid_registry()
        entry(registry, "QA")["examiner_role"] = "QA"
        self.assertViolation(registry, "role:QA:examiner_is_learner")

    def test_qa_fail_verdict_blocks(self):
        registry = valid_registry()
        entry(registry, "Dev-Gameplay")["verdict"]["result"] = "fail"
        self.assertViolation(registry, "verdict_not_pass")

    def test_checksum_mismatch_blocks(self):
        registry = valid_registry()
        entry(registry, "Character/Content")["read_receipt"][
            "curriculum_sha256"
        ] = "d" * 64
        self.assertViolation(registry, "read_receipt_checksum_mismatch")

    def test_exact_head_mismatch_blocks(self):
        registry = valid_registry()
        entry(registry, "Dev-Presentation")["verdict"]["exact_head"] = "e" * 40
        self.assertViolation(registry, "verdict_exact_head_mismatch")

    def test_locked_incident_blocks(self):
        registry = valid_registry()
        registry["incidents"] = [
            {
                "incident_id": "LG-INC-1",
                "role": "Lead",
                "skill_area": "lead-core",
                "evidence": "issue-141-comment-2",
                "owner": "Lead",
                "examiner_role": "QA",
                "deadline": "2026-12-27T00:00:00+07:00",
                "read_receipt": None,
                "retest": None,
                "verdict": None,
                "gate_state": "locked",
            }
        ]
        self.assertViolation(registry, "incident:'LG-INC-1':gate_locked")

    def test_game_unlocked_before_infrastructure_gate_blocks(self):
        registry = valid_registry()
        registry["infrastructure_gate"] = {
            "state": "not_passed",
            "evidence": None,
        }
        self.assertViolation(
            registry, "game_unlocked_before_infrastructure_gate"
        )

    def test_missing_role_blocks(self):
        registry = valid_registry()
        registry["roles"] = [
            e for e in registry["roles"] if e["role"] != "Lead"
        ]
        self.assertViolation(registry, "role_missing:Lead")

    def test_related_work_active_while_locked_blocks(self):
        registry = valid_registry()
        lead = entry(registry, "Lead")
        lead["gate_state"] = "locked"
        lead["related_work_state"] = "active"
        self.assertViolation(registry, "related_work_active_while_locked")

    def test_unknown_examiner_and_bool_comment_id_block(self):
        registry = valid_registry()
        entry(registry, "Lead")["examiner_role"] = "Nobody"
        self.assertViolation(registry, "examiner_unknown")
        registry = valid_registry()
        entry(registry, "Lead")["verdict"]["comment_id"] = True
        self.assertViolation(registry, "verdict_comment_id_missing")

    def test_blank_exercise_path_blocks(self):
        registry = valid_registry()
        entry(registry, "QA")["exercise_paths"] = [""]
        self.assertViolation(registry, "exercise_paths_missing")

    def test_context_slice_role_scoped(self):
        registry = valid_registry()
        slice_ = learning_gate.context_slice(
            registry, "Lead", "lead-core", "event-1"
        )
        self.assertEqual(slice_["entry"]["role"], "Lead")
        with self.assertRaises(ValueError):
            learning_gate.context_slice(
                registry, "Lead", "qa-core", "event-1"
            )
        with self.assertRaises(ValueError):
            learning_gate.context_slice(
                registry, "Nobody", "lead-core", "event-1"
            )
        with self.assertRaises(ValueError):
            learning_gate.context_slice(registry, "Lead", "lead-core", "")

    def test_cli_exit_codes(self):
        script = Path(__file__).resolve().parent / "learning_gate.py"
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.json"
            good.write_text(json.dumps(valid_registry()), encoding="utf-8")
            bad_registry = copy.deepcopy(valid_registry())
            entry(bad_registry, "Lead")["gate_state"] = "locked"
            bad = Path(tmp) / "bad.json"
            bad.write_text(json.dumps(bad_registry), encoding="utf-8")
            ok = subprocess.run(
                [sys.executable, str(script), "--registry", str(good)],
                capture_output=True, text=True,
            )
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            fail = subprocess.run(
                [sys.executable, str(script), "--registry", str(bad)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(fail.returncode, 0)
            self.assertIn("gate_locked", fail.stdout)


if __name__ == "__main__":
    unittest.main()
