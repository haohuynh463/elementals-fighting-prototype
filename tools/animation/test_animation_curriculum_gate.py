#!/usr/bin/env python3
"""Fault-injection tests for animation_curriculum_gate (Issue #141).

Run: python3 -m unittest tools.animation.test_animation_curriculum_gate
 or: python3 tools/animation/test_animation_curriculum_gate.py
"""

import copy
import hashlib
import unittest

from animation_curriculum_gate import validate

DOC = b"# curriculum v1\n"
DOC_SHA = hashlib.sha256(DOC).hexdigest()
HEAD = "a" * 40
CHAPTER_IDS = [
    "anatomy-proportions-joints",
    "pose-silhouette-line-of-action",
    "weight-center-inertia",
    "timing-spacing",
    "anticipation-impact-recovery",
    "perspective-volume-rotation",
    "secondary-motion",
    "pixel-clusters-palette-light-outline",
    "reference-reading",
    "onion-skin-self-review",
    "character-design-sheet",
    "splash-art-16x9",
]


def make_registry():
    return {
        "schema_version": 1,
        "doc_path": "docs/animation/animation-curriculum.md",
        "doc_version": "1.1.0",
        "doc_sha256": DOC_SHA,
        "required_roles": ["Character/Content"],
        "chapters": [{"id": cid, "title": cid, "exercise": "e",
                      "test": "t", "pass_criteria": "p"}
                     for cid in CHAPTER_IDS],
        "pilot_blocked_until": ["doc_merged_main", "read_receipts",
                                "exercises_tests", "qa_overall_pass",
                                "validator_exit_0"],
        "relearning_incidents": [{
            "incident_id": "relearn-seed-1",
            "detected_at": "2026-12-25T22:02:51+07:00",
            "event_id": "content-red-metal-anatomy-pixel-idle-20261225-2200",
            "pr": 200,
            "frame_or_action": "attack01 three-arm/guard/identity",
            "chapter_id": "anatomy-proportions-joints",
            "evidence_paths": ["docs/characters/red-metal-mixamo-ab.md"],
            "owner": "Character/Content",
            "qa_owner": "QA",
            "deadline": "2026-12-26T04:00:00+07:00",
            "read_receipt": None,
            "retest_path": None,
            "retest_sha256": None,
            "qa_verdict": {"comment_id": None, "exact_head": None,
                           "result": "pending"},
            "gate_state": "locked",
        }],
    }


def unlocked_incident():
    return {
        "incident_id": "relearn-seed-1",
        "chapter_id": "anatomy-proportions-joints",
        "read_receipt": {"read_at": "2026-12-26T01:00:00+07:00",
                         "source": "git-main", "sha256_verified": True},
        "retest_path": "assets/red_metal/pilot_pixel_idle/curriculum/retest.png",
        "retest_sha256": "b" * 64,
        "qa_verdict": {"comment_id": 123, "exact_head": HEAD,
                       "result": "pass"},
        "gate_state": "unlocked",
    }


def make_manifest():
    return {
        "event_id": "content-red-metal-anatomy-pixel-idle-20261225-2200",
        "role": "Character/Content",
        "doc_path": "docs/animation/animation-curriculum.md",
        "doc_version": "1.1.0",
        "doc_sha256": DOC_SHA,
        "main_sha": "c" * 40,
        "chapters": [{
            "chapter_id": cid,
            "read_receipt": {"read_at": "2026-12-26T01:00:00+07:00",
                             "source": "git-main",
                             "sha256_verified": True},
            "exercise": {"path": f"curriculum/{cid}-exercise.png",
                         "sha256": "d" * 64, "self_check": "pass"},
            "test": {"path": f"curriculum/{cid}-test.md",
                     "sha256": "e" * 64, "self_check": "pass"},
            "qa_verdict": {"comment_id": 100 + i, "exact_head": HEAD,
                           "result": "pass"},
        } for i, cid in enumerate(CHAPTER_IDS)],
        "qa_overall": {"comment_id": 999, "exact_head": HEAD,
                       "result": "pass"},
        "relearning_incidents": [unlocked_incident()],
    }


class GateTest(unittest.TestCase):
    def setUp(self):
        self.registry = make_registry()
        self.manifest = make_manifest()

    def errors(self, manifest=None, registry=None, doc=DOC, head=HEAD):
        return validate(registry or self.registry,
                        manifest or self.manifest, doc, head)

    def test_complete_evidence_opens_gate(self):
        self.assertEqual(self.errors(), [])

    def test_doc_checksum_mismatch_locked(self):
        m = copy.deepcopy(self.manifest)
        m["doc_sha256"] = "0" * 64
        self.assertTrue(self.errors(m))

    def test_doc_file_checksum_mismatch_locked(self):
        self.assertTrue(self.errors(doc=b"tampered"))

    def test_doc_version_mismatch_locked(self):
        m = copy.deepcopy(self.manifest)
        m["doc_version"] = "0.9.0"
        self.assertTrue(self.errors(m))

    def test_missing_main_sha_locked(self):
        m = copy.deepcopy(self.manifest)
        m["main_sha"] = None
        self.assertTrue(self.errors(m))

    def test_wrong_role_locked(self):
        m = copy.deepcopy(self.manifest)
        m["role"] = "QA"
        self.assertTrue(self.errors(m))

    def test_missing_chapter_locked(self):
        m = copy.deepcopy(self.manifest)
        m["chapters"] = m["chapters"][:-1]
        self.assertTrue(self.errors(m))

    def test_missing_read_receipt_locked(self):
        m = copy.deepcopy(self.manifest)
        m["chapters"][0]["read_receipt"] = None
        self.assertTrue(self.errors(m))

    def test_read_receipt_not_git_main_locked(self):
        m = copy.deepcopy(self.manifest)
        m["chapters"][0]["read_receipt"]["source"] = "local-draft"
        self.assertTrue(self.errors(m))

    def test_missing_exercise_locked(self):
        m = copy.deepcopy(self.manifest)
        m["chapters"][1]["exercise"] = None
        self.assertTrue(self.errors(m))

    def test_missing_test_locked(self):
        m = copy.deepcopy(self.manifest)
        m["chapters"][1]["test"]["sha256"] = None
        self.assertTrue(self.errors(m))

    def test_chapter_qa_fail_locked(self):
        m = copy.deepcopy(self.manifest)
        m["chapters"][2]["qa_verdict"]["result"] = "fail"
        self.assertTrue(self.errors(m))

    def test_chapter_qa_missing_comment_locked(self):
        m = copy.deepcopy(self.manifest)
        m["chapters"][2]["qa_verdict"]["comment_id"] = None
        self.assertTrue(self.errors(m))

    def test_chapter_qa_exact_head_mismatch_locked(self):
        m = copy.deepcopy(self.manifest)
        m["chapters"][3]["qa_verdict"]["exact_head"] = "f" * 40
        self.assertTrue(self.errors(m))

    def test_overall_qa_pending_locked(self):
        m = copy.deepcopy(self.manifest)
        m["qa_overall"] = {"comment_id": None, "exact_head": None,
                           "result": "pending"}
        self.assertTrue(self.errors(m))

    def test_expected_exact_head_mismatch_locked(self):
        self.assertTrue(self.errors(head="f" * 40))

    def test_locked_incident_without_manifest_evidence_locked(self):
        m = copy.deepcopy(self.manifest)
        m["relearning_incidents"] = []
        self.assertTrue(self.errors(m))

    def test_incident_still_locked_locked(self):
        m = copy.deepcopy(self.manifest)
        m["relearning_incidents"][0]["gate_state"] = "locked"
        self.assertTrue(self.errors(m))

    def test_incident_missing_retest_locked(self):
        m = copy.deepcopy(self.manifest)
        m["relearning_incidents"][0]["retest_path"] = None
        m["relearning_incidents"][0]["retest_sha256"] = None
        self.assertTrue(self.errors(m))

    def test_incident_qa_fail_locked(self):
        m = copy.deepcopy(self.manifest)
        m["relearning_incidents"][0]["qa_verdict"]["result"] = "fail"
        self.assertTrue(self.errors(m))

    def test_missing_character_design_chapter_locked(self):
        m = copy.deepcopy(self.manifest)
        m["chapters"] = [c for c in m["chapters"]
                         if c["chapter_id"] != "character-design-sheet"]
        self.assertTrue(self.errors(m))

    def test_missing_splash_art_chapter_locked(self):
        m = copy.deepcopy(self.manifest)
        m["chapters"] = [c for c in m["chapters"]
                         if c["chapter_id"] != "splash-art-16x9"]
        self.assertTrue(self.errors(m))

    def test_splash_art_qa_fail_locked(self):
        m = copy.deepcopy(self.manifest)
        for c in m["chapters"]:
            if c["chapter_id"] == "splash-art-16x9":
                c["qa_verdict"]["result"] = "fail"
        self.assertTrue(self.errors(m))

    def test_incident_qa_exact_head_mismatch_locked(self):
        # QA FAIL PR #227 992cb16: incident verdict on another head
        # (deadbee) opened the gate; it must stay locked.
        m = copy.deepcopy(self.manifest)
        m["relearning_incidents"][0]["qa_verdict"]["exact_head"] = "deadbee"
        errors = self.errors(m)
        self.assertTrue(errors)
        self.assertTrue(any("exact_head" in e for e in errors))

    def test_incident_qa_bool_comment_id_locked(self):
        # bool is an int subclass: comment_id=true must be rejected.
        m = copy.deepcopy(self.manifest)
        m["relearning_incidents"][0]["qa_verdict"]["comment_id"] = True
        errors = self.errors(m)
        self.assertTrue(errors)
        self.assertTrue(any("comment_id" in e for e in errors))

    def test_chapter_qa_bool_comment_id_locked(self):
        m = copy.deepcopy(self.manifest)
        m["chapters"][0]["qa_verdict"]["comment_id"] = True
        self.assertTrue(self.errors(m))

    def test_overall_qa_bool_comment_id_locked(self):
        m = copy.deepcopy(self.manifest)
        m["qa_overall"]["comment_id"] = True
        self.assertTrue(self.errors(m))

    def test_incident_missing_read_receipt_locked(self):
        m = copy.deepcopy(self.manifest)
        m["relearning_incidents"][0]["read_receipt"] = None
        self.assertTrue(self.errors(m))


if __name__ == "__main__":
    unittest.main(verbosity=2)
