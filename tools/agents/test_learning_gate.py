#!/usr/bin/env python3
"""Fault-injection tests for tools/agents/learning_gate.py (Issue #141).

Includes the exact QA FAIL fault-injection cases for PR #232
exact-head d1eed50 (comment 8071873617): fake self-consistent
checksum/paths, unbound tested_exact_head, correction-only incident
unlock, unknown incident role/owner, deleted incidents key, future/
bool read_at, unrelated context event, production metadata, and
wrong-typed role crashing the validator.
"""

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import learning_gate  # noqa: E402

HEAD = "c" * 40
EVENT_ID = "presentation-team-learning-gate-20261225-2211"


def _write(root, rel, text):
    path = Path(root) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def valid_registry(root):
    """Unlocked registry backed by real files under ``root``."""
    roles = []
    for role in learning_gate.REQUIRED_ROLES:
        examiner = "QA" if role != "QA" else "Dev-Presentation"
        curriculum = f"docs/agents/curriculum/{role}.md"
        exercise = f"docs/agents/exercises/{role}.md"
        test = f"docs/agents/tests/{role}.md"
        curriculum_sha = _write(root, curriculum, f"curriculum {role}\n")
        _write(root, exercise, f"exercise {role}\n")
        test_sha = _write(root, test, f"test {role}\n")
        roles.append(
            {
                "role": role,
                "skill_area": f"{role.lower()}-core",
                "curriculum_path": curriculum,
                "curriculum_version": "1.0.0",
                "curriculum_sha256": curriculum_sha,
                "trigger_evidence": "issue-141-comment-1",
                "owner": role,
                "examiner_role": examiner,
                "read_receipt": {
                    "reader_role": role,
                    "curriculum_version": "1.0.0",
                    "curriculum_sha256": curriculum_sha,
                    "read_at": "2026-12-26T00:00:00+07:00",
                    "comment_id": 122,
                },
                "exercise_paths": [exercise],
                "test_path": test,
                "test_sha256": test_sha,
                "tested_exact_head": HEAD,
                "current_event_id": EVENT_ID,
                "verdict": {
                    "comment_id": 123,
                    "exact_head": HEAD,
                    "result": "pass",
                },
                "gate_state": "unlocked",
                "incident_id": None,
                "detected_at": None,
                "deadline": "2027-12-26T02:00:00+07:00",
                "blocked_work": "game",
                "blocked_by": [],
                "review_at": "infrastructure-gate",
                "applies_to": "all-roles-including-lead-no-exception",
                "enforcement": "advisory",
                "source": "issue-141",
                "related_work_state": "blocked",
            }
        )
    return {
        "schema_version": 1,
        "registry": "learning-gate",
        "status": "advisory",
        "event_id": EVENT_ID,
        "detail_doc": "docs/agents/learning-gate.md",
        "validator": "tools/agents/learning_gate.py",
        "canonical_rule": "AGENTS.md#learning-gate",
        "infrastructure_gate": {
            "state": "passed",
            "evidence": {
                "comment_id": 124,
                "exact_head": HEAD,
                "result": "pass",
            },
        },
        "game_gate": {"state": "unlocked"},
        "roles": roles,
        "incidents": [],
    }


def entry(registry, role):
    return next(e for e in registry["roles"] if e["role"] == role)


def unlocked_incident(root, role="Lead"):
    curriculum = "docs/agents/curriculum/incident.md"
    exercise = "docs/agents/exercises/incident.md"
    test = "docs/agents/tests/incident.md"
    curriculum_sha = _write(root, curriculum, "incident curriculum\n")
    _write(root, exercise, "incident exercise\n")
    test_sha = _write(root, test, "incident test\n")
    return {
        "incident_id": "LG-INC-1",
        "role": role,
        "skill_area": "lead-core",
        "evidence": "issue-141-comment-2",
        "owner": role,
        "examiner_role": "QA",
        "deadline": "2027-12-27T00:00:00+07:00",
        "curriculum_path": curriculum,
        "curriculum_version": "1.0.0",
        "curriculum_sha256": curriculum_sha,
        "read_receipt": {
            "reader_role": role,
            "curriculum_version": "1.0.0",
            "curriculum_sha256": curriculum_sha,
            "read_at": "2026-12-26T00:00:00+07:00",
            "comment_id": 125,
        },
        "exercise_paths": [exercise],
        "test_path": test,
        "test_sha256": test_sha,
        "tested_exact_head": HEAD,
        "retest": {"result": "pass", "comment_id": 126,
                   "exact_head": HEAD},
        "verdict": {"comment_id": 127, "exact_head": HEAD,
                    "result": "pass"},
        "gate_state": "unlocked",
    }


class LearningGateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.registry = valid_registry(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def validate(self, registry=None):
        return learning_gate.validate(
            self.registry if registry is None else registry,
            root=self.root)

    def assertViolation(self, registry, needle):
        violations = self.validate(registry)
        self.assertTrue(
            any(needle in v for v in violations),
            f"{needle!r} not in {violations}",
        )

    def test_valid_registry_passes(self):
        self.assertEqual(self.validate(), [])

    def test_locked_gate_blocks(self):
        entry(self.registry, "Lead")["gate_state"] = "locked"
        self.assertViolation(self.registry, "role:Lead:gate_locked")
        self.assertViolation(
            self.registry, "game_unlocked_before_all_roles_pass")

    def test_missing_test_blocks(self):
        entry(self.registry, "Dev-Platform")["test_path"] = None
        entry(self.registry, "Dev-Platform")["test_sha256"] = None
        self.assertViolation(self.registry, "test_path_missing")

    def test_missing_read_receipt_and_exercise_block(self):
        entry(self.registry, "QA")["read_receipt"] = None
        entry(self.registry, "QA")["exercise_paths"] = []
        self.assertViolation(self.registry, "read_receipt_missing")
        self.assertViolation(self.registry, "exercise_paths_missing")

    def test_lead_self_exam_blocks(self):
        entry(self.registry, "Lead")["examiner_role"] = "Lead"
        self.assertViolation(self.registry, "role:Lead:examiner_is_learner")

    def test_qa_self_exam_blocks(self):
        entry(self.registry, "QA")["examiner_role"] = "QA"
        self.assertViolation(self.registry, "role:QA:examiner_is_learner")

    def test_qa_fail_verdict_blocks(self):
        entry(self.registry, "Dev-Gameplay")["verdict"]["result"] = "fail"
        self.assertViolation(self.registry, "verdict_not_pass")

    def test_checksum_mismatch_blocks(self):
        entry(self.registry, "Character/Content")["read_receipt"][
            "curriculum_sha256"
        ] = "d" * 64
        self.assertViolation(self.registry, "read_receipt_checksum_mismatch")

    def test_exact_head_mismatch_blocks(self):
        entry(self.registry, "Dev-Presentation")["verdict"][
            "exact_head"] = "e" * 40
        self.assertViolation(self.registry, "verdict_exact_head_mismatch")

    def test_locked_incident_blocks(self):
        incident = unlocked_incident(self.root)
        incident["gate_state"] = "locked"
        self.registry["incidents"] = [incident]
        self.assertViolation(
            self.registry, "incident:'LG-INC-1':gate_locked")

    def test_unlocked_incident_with_relearning_passes(self):
        self.registry["incidents"] = [unlocked_incident(self.root)]
        self.assertEqual(self.validate(), [])

    def test_game_unlocked_before_infrastructure_gate_blocks(self):
        self.registry["infrastructure_gate"] = {
            "state": "not_passed",
            "evidence": None,
        }
        self.assertViolation(
            self.registry, "game_unlocked_before_infrastructure_gate")

    def test_missing_role_blocks(self):
        self.registry["roles"] = [
            e for e in self.registry["roles"] if e["role"] != "Lead"
        ]
        self.assertViolation(self.registry, "role_missing:Lead")

    def test_related_work_active_while_locked_blocks(self):
        lead = entry(self.registry, "Lead")
        lead["gate_state"] = "locked"
        lead["related_work_state"] = "active"
        self.assertViolation(
            self.registry, "related_work_active_while_locked")

    def test_unknown_examiner_and_bool_comment_id_block(self):
        entry(self.registry, "Lead")["examiner_role"] = "Nobody"
        self.assertViolation(self.registry, "examiner_unknown")
        registry = valid_registry(self.root)
        entry(registry, "Lead")["verdict"]["comment_id"] = True
        self.assertViolation(registry, "verdict_comment_id_missing")

    def test_blank_exercise_path_blocks(self):
        entry(self.registry, "QA")["exercise_paths"] = [""]
        self.assertViolation(self.registry, "exercise_path_missing")

    # --- QA FAIL PR #232 fault-injection cases (8071873617) ---

    def test_fake_self_consistent_checksum_and_paths_block(self):
        lead = entry(self.registry, "Lead")
        lead["curriculum_path"] = "docs/agents/curriculum/nope.md"
        lead["curriculum_sha256"] = "a" * 64
        lead["read_receipt"]["curriculum_sha256"] = "a" * 64
        lead["exercise_paths"] = ["docs/agents/exercises/nope.md"]
        lead["test_path"] = "docs/agents/tests/nope.md"
        lead["test_sha256"] = "b" * 64
        self.assertViolation(self.registry, "curriculum_file_not_found")
        self.assertViolation(self.registry, "exercise_file_not_found")
        self.assertViolation(self.registry, "test_file_not_found")

    def test_real_file_wrong_checksum_blocks(self):
        lead = entry(self.registry, "Lead")
        lead["curriculum_sha256"] = "a" * 64
        lead["read_receipt"]["curriculum_sha256"] = "a" * 64
        self.assertViolation(
            self.registry, "curriculum_sha256_mismatch_file")
        registry = valid_registry(self.root)
        entry(registry, "Lead")["test_sha256"] = "b" * 64
        self.assertViolation(registry, "test_sha256_mismatch_file")

    def test_tested_exact_head_missing_or_null_blocks(self):
        lead = entry(self.registry, "Lead")
        lead["tested_exact_head"] = None
        lead["verdict"]["exact_head"] = "f" * 40
        self.assertViolation(
            self.registry, "tested_exact_head_missing_or_malformed")
        registry = valid_registry(self.root)
        del entry(registry, "Lead")["tested_exact_head"]
        self.assertViolation(
            registry, "field_missing:tested_exact_head")

    def test_incident_correction_only_unlock_blocks(self):
        incident = unlocked_incident(self.root)
        incident["retest"] = "correction-only"
        incident["read_receipt"] = None
        self.registry["incidents"] = [incident]
        self.assertViolation(self.registry, "retest_not_passed")
        self.assertViolation(self.registry, "read_receipt_missing")

    def test_incident_unknown_role_and_owner_mismatch_block(self):
        incident = unlocked_incident(self.root)
        incident["role"] = "Nobody"
        incident["owner"] = "SomeoneElse"
        self.registry["incidents"] = [incident]
        self.assertViolation(self.registry, "role_unknown")
        self.assertViolation(self.registry, "owner_not_learner")

    def test_incidents_key_deleted_blocks(self):
        del self.registry["incidents"]
        self.assertViolation(self.registry, "incidents_key_missing")

    def test_read_at_future_or_bool_blocks(self):
        entry(self.registry, "Lead")["read_receipt"][
            "read_at"] = "2999-01-01T00:00:00+07:00"
        self.assertViolation(
            self.registry, "read_receipt_read_at_in_future")
        registry = valid_registry(self.root)
        entry(registry, "Lead")["read_receipt"]["read_at"] = True
        self.assertViolation(
            registry, "read_receipt_read_at_missing_or_malformed")

    def test_context_slice_unrelated_event_refused(self):
        with self.assertRaises(ValueError):
            learning_gate.context_slice(
                self.registry, "Lead", "lead-core",
                "totally-unrelated-event-999")

    def test_production_metadata_blocks(self):
        self.registry["status"] = "production"
        entry(self.registry, "Lead")["enforcement"] = "production-enforced"
        self.assertViolation(self.registry, "status_not_advisory")
        self.assertViolation(self.registry, "enforcement_not_advisory")

    def test_metadata_nulls_block(self):
        lead = entry(self.registry, "Lead")
        lead["applies_to"] = None
        lead["source"] = None
        lead["review_at"] = None
        lead["deadline"] = None
        self.assertViolation(
            self.registry, "applies_to_not_all_roles_including_lead")
        self.assertViolation(self.registry, "source_missing")
        self.assertViolation(self.registry, "review_at_missing")
        self.assertViolation(
            self.registry, "deadline_missing_or_malformed")

    def test_infrastructure_trust_me_evidence_blocks(self):
        self.registry["infrastructure_gate"]["evidence"] = "trust-me"
        self.assertViolation(
            self.registry, "infrastructure_gate_evidence_not_structured")

    def test_schema_version_bool_blocks(self):
        self.registry["schema_version"] = True
        self.assertViolation(self.registry, "schema_version_unsupported")

    def test_wrong_typed_role_does_not_crash(self):
        entry(self.registry, "Lead")["role"] = ["Lead"]
        violations = self.validate()  # must not raise TypeError
        self.assertTrue(any("role_not_a_string" in v for v in violations))
        self.assertTrue(any("role_missing:Lead" in v for v in violations))

    def test_context_slice_role_scoped(self):
        slice_ = learning_gate.context_slice(
            self.registry, "Lead", "lead-core", EVENT_ID)
        self.assertEqual(slice_["entry"]["role"], "Lead")
        with self.assertRaises(ValueError):
            learning_gate.context_slice(
                self.registry, "Lead", "qa-core", EVENT_ID)
        with self.assertRaises(ValueError):
            learning_gate.context_slice(
                self.registry, "Nobody", "lead-core", EVENT_ID)
        with self.assertRaises(ValueError):
            learning_gate.context_slice(
                self.registry, "Lead", "lead-core", "")

    def test_cli_exit_codes(self):
        script = Path(__file__).resolve().parent / "learning_gate.py"
        good = self.root / "good.json"
        good.write_text(json.dumps(self.registry), encoding="utf-8")
        bad_registry = copy.deepcopy(self.registry)
        entry(bad_registry, "Lead")["gate_state"] = "locked"
        bad = self.root / "bad.json"
        bad.write_text(json.dumps(bad_registry), encoding="utf-8")
        ok = subprocess.run(
            [sys.executable, str(script), "--registry", str(good),
             "--root", str(self.root)],
            capture_output=True, text=True,
        )
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        fail = subprocess.run(
            [sys.executable, str(script), "--registry", str(bad),
             "--root", str(self.root)],
            capture_output=True, text=True,
        )
        self.assertNotEqual(fail.returncode, 0)
        self.assertIn("gate_locked", fail.stdout)


if __name__ == "__main__":
    unittest.main()
