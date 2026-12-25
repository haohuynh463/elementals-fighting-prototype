#!/usr/bin/env python3
"""Fault-injection tests for the approved-queue reconcile validator.

Replays the 2026-12-24 stale-queue incident (PRs #189-#194 merged
while the queue still showed them assigned/ready) and the reconciled
queue Lead produced at 22:10+07 the same evening.
"""

import copy
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from tools.lead_automation.approved_queue import (
        surface_ready_work, validate_approved_queue)
except ImportError:  # direct script run next to the module
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from approved_queue import (  # type: ignore
        surface_ready_work, validate_approved_queue)

MERGED = {
    "platform:pr189": "f78339e",
    "gameplay:pr190": "b11f48d",
    "platform:pr191": "acf54ef",
    "gameplay:p1:approved-plan-reconciliation:v1": "b2f76eb",
    "presentation:pr193": "219cd71",
    "platform:pr194": "25026e4",
}
EVIDENCE = {key: {"merged": True, "merge_sha": sha, "qa_verdict": "PASS"}
            for key, sha in MERGED.items()}


def stale_queue_2200():
    """Queue as it stood ~22:00+07 24/12: merged work still active."""
    items = []
    for i, key in enumerate(sorted(MERGED)):
        items.append({"work_key": key,
                      "status": "assigned" if i % 2 == 0 else "ready",
                      "blocked_by": []})
    items.append({"work_key": "platform:coordinator-wiring",
                  "status": "blocked",
                  "blocked_by": ["gameplay:p1:"
                                 "approved-plan-reconciliation:v1"]})
    return {"queue": items, "status_seq": 750, "main": "b2f76eb",
            "generated_at": "2026-12-24T22:00:00+07:00"}


def reconciled_queue_2210():
    """Queue after Lead reconciled at 22:10+07: done + 5 ready + gated."""
    items = [{"work_key": key, "status": "done", "blocked_by": [],
              "merge_sha": sha} for key, sha in sorted(MERGED.items())]
    items += [{"work_key": "role%d:next:v1" % i, "status": "ready",
               "blocked_by": []} for i in range(5)]
    items.append({"work_key": "trial-unknown:prompt-reset",
                  "status": "blocked", "blocked_by": []})
    items.append({"work_key": "pilot:breaker-gate", "status": "blocked",
                  "blocked_by": []})
    return {"queue": items, "status_seq": 755, "main": "25026e4",
            "generated_at": "2026-12-24T22:10:00+07:00"}


STATUS_2210 = {"seq": 755, "main": "25026e4",
               "updated_at": "2026-12-24T22:10:00+07:00"}


def codes(result, work_key=None):
    return {e["code"] for e in result["errors"]
            if work_key is None or e["work_key"] == work_key}


class StaleIncidentTest(unittest.TestCase):
    def test_stale_queue_2200_fails_per_item(self):
        result = validate_approved_queue(
            stale_queue_2200(), evidence=EVIDENCE, status=STATUS_2210)
        self.assertFalse(result["ok"])
        for key in MERGED:
            self.assertTrue(
                codes(result, key) & {"merged_item_still_active",
                                      "merged_item_still_ready"}, key)
        self.assertIn("blocker_satisfied_reconcile_needed",
                      codes(result, "platform:coordinator-wiring"))
        self.assertIn("queue_status_seq_stale", codes(result))
        self.assertIn("queue_main_mismatch", codes(result))
        self.assertTrue(set(MERGED) <= set(result["reconcile_needed"]))
        self.assertIn("platform:coordinator-wiring",
                      result["reconcile_needed"])

    def test_reconciled_queue_2210_passes(self):
        result = validate_approved_queue(
            reconciled_queue_2210(), evidence=EVIDENCE, status=STATUS_2210)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(["pilot:breaker-gate",
                          "trial-unknown:prompt-reset"],
                         result["gated_items"])


class AdversarialTest(unittest.TestCase):
    def validate(self, items, **kwargs):
        return validate_approved_queue(items, **kwargs)

    def test_unknown_blocked_by_token(self):
        result = self.validate([{"work_key": "a:v1", "status": "blocked",
                                 "blocked_by": ["nope:gate"]}])
        self.assertIn("unknown_blocked_by", codes(result, "a:v1"))

    def test_known_gate_token_resolves_but_stays_unsatisfied(self):
        result = self.validate(
            [{"work_key": "a:v1", "status": "blocked",
              "blocked_by": ["breaker-gate"]}],
            known_gates=["breaker-gate"])
        self.assertTrue(result["ok"], result["errors"])

    def test_status_wrong_type_and_unknown(self):
        result = self.validate([{"work_key": "a:v1", "status": 3},
                                {"work_key": "b:v1", "status": "flying"}])
        self.assertIn("invalid_status_type", codes(result, "a:v1"))
        self.assertIn("unknown_status", codes(result, "b:v1"))

    def test_evidence_missing_main(self):
        result = self.validate(
            [{"work_key": "a:v1", "status": "done"}],
            evidence={"a:v1": {"merged": True}})
        self.assertIn("evidence_missing_main", codes(result, "a:v1"))
        self.assertIn("done_missing_merge_sha", codes(result, "a:v1"))

    def test_done_merged_without_sha(self):
        result = self.validate([{"work_key": "a:v1", "status": "done",
                                 "blocked_by": []}])
        self.assertIn("done_missing_merge_sha", codes(result, "a:v1"))

    def test_ready_blocked_by_satisfied_reconcile_needed(self):
        result = self.validate([
            {"work_key": "a:v1", "status": "done", "merge_sha": "abc1234"},
            {"work_key": "b:v1", "status": "ready",
             "blocked_by": ["a:v1"]}])
        self.assertIn("blocker_satisfied_reconcile_needed",
                      codes(result, "b:v1"))

    def test_ready_with_unsatisfied_blocker(self):
        result = self.validate([
            {"work_key": "a:v1", "status": "working"},
            {"work_key": "b:v1", "status": "ready",
             "blocked_by": ["a:v1"]}])
        self.assertIn("ready_with_unsatisfied_blocker",
                      codes(result, "b:v1"))

    def test_duplicate_work_key(self):
        result = self.validate([
            {"work_key": "a:v1", "status": "ready", "blocked_by": []},
            {"work_key": "a:v1", "status": "ready", "blocked_by": []}])
        self.assertIn("duplicate_work_key", codes(result, "a:v1"))

    def test_gated_trial_pilot_never_auto_opened(self):
        result = self.validate([
            {"work_key": "trial-unknown:x", "status": "ready",
             "blocked_by": []},
            {"work_key": "pilot:y", "status": "blocked",
             "blocked_by": []}])
        self.assertIn("gated_item_ready_without_clearance",
                      codes(result, "trial-unknown:x"))
        self.assertNotIn("gated_item_ready_without_clearance",
                         codes(result, "pilot:y"))
        self.assertEqual(["pilot:y", "trial-unknown:x"],
                         result["gated_items"])

    def test_malformed_inputs_fail_closed(self):
        self.assertIn("malformed_queue",
                      codes(self.validate({"nope": []})))
        self.assertIn("queue_item_not_object",
                      codes(self.validate(["x"])))
        self.assertIn("missing_work_key",
                      codes(self.validate([{"status": "ready"}])))
        self.assertIn("blocked_by_not_list", codes(self.validate(
            [{"work_key": "a:v1", "status": "blocked",
              "blocked_by": "b:v1"}])))
        self.assertIn("self_blocked", codes(self.validate(
            [{"work_key": "a:v1", "status": "blocked",
              "blocked_by": ["a:v1"]}])))
        self.assertIn("malformed_evidence",
                      codes(self.validate([], evidence=[])))
        self.assertIn("invalid_now",
                      codes(self.validate([], now="not-a-time")))

    def test_queue_too_old(self):
        queue = {"queue": [], "generated_at": "2026-12-24T20:00:00+07:00"}
        result = self.validate(queue, status=STATUS_2210)
        self.assertIn("queue_too_old", codes(result))

    def test_qa_pass_still_active(self):
        result = self.validate(
            [{"work_key": "a:v1", "status": "assigned", "blocked_by": []}],
            evidence={"a:v1": {"merged": False, "qa_verdict": "PASS"}})
        self.assertIn("qa_pass_item_still_active", codes(result, "a:v1"))

    def test_overhead_reported(self):
        result = self.validate(reconciled_queue_2210(),
                               evidence=EVIDENCE, status=STATUS_2210)
        self.assertIsInstance(result["overhead_ms"], float)


class QaFailFixTest(unittest.TestCase):
    """F1-F4 from QA FAIL 8038418515 on PR #195 head fec58d9."""

    def validate(self, items, **kwargs):
        return validate_approved_queue(items, **kwargs)

    def test_f1_blocked_cycle_fails_per_member(self):  # B3
        result = self.validate([
            {"work_key": "a:v1", "status": "blocked",
             "blocked_by": ["b:v1"]},
            {"work_key": "b:v1", "status": "blocked",
             "blocked_by": ["a:v1"]}])
        self.assertFalse(result["ok"])
        self.assertIn("blocked_by_cycle", codes(result, "a:v1"))
        self.assertIn("blocked_by_cycle", codes(result, "b:v1"))

    def test_f1_longer_and_ready_cycles(self):  # B3
        result = self.validate([
            {"work_key": "a:v1", "status": "ready",
             "blocked_by": ["c:v1"]},
            {"work_key": "b:v1", "status": "blocked",
             "blocked_by": ["a:v1"]},
            {"work_key": "c:v1", "status": "blocked",
             "blocked_by": ["b:v1"]},
            {"work_key": "d:v1", "status": "blocked",
             "blocked_by": ["a:v1"]}])
        for key in ("a:v1", "b:v1", "c:v1"):
            self.assertIn("blocked_by_cycle", codes(result, key), key)
        self.assertNotIn("blocked_by_cycle", codes(result, "d:v1"))

    def test_f2_missing_status_evidence_fail_closed(self):  # B8
        queue = {"queue": [{"work_key": "a:v1", "status": "ready",
                            "blocked_by": []}],
                 "status_seq": 755, "main": "25026e4",
                 "generated_at": "2026-12-24T22:10:00+07:00"}
        result = self.validate(queue)
        self.assertFalse(result["ok"])
        self.assertIn("missing_status_evidence", codes(result))

    def test_f2_status_seq_nan_string_bool_rejected(self):  # B8
        for bad in (math.nan, "755", True, 755.0):
            queue = {"queue": [], "status_seq": bad, "main": "25026e4",
                     "generated_at": "2026-12-24T22:10:00+07:00"}
            result = self.validate(queue, status=STATUS_2210)
            self.assertIn("invalid_status_seq", codes(result), repr(bad))
            result = self.validate(
                reconciled_queue_2210(), evidence=EVIDENCE,
                status={"seq": bad, "main": "25026e4",
                        "updated_at": "2026-12-24T22:10:00+07:00"})
            self.assertIn("malformed_status", codes(result), repr(bad))

    def test_f2_status_evidence_without_seq_or_main(self):  # B8
        result = self.validate(reconciled_queue_2210(),
                               evidence=EVIDENCE, status={})
        self.assertIn("missing_status_evidence", codes(result))

    def test_f3_done_merged_false_qa_pass_not_done_merged(self):  # B5
        result = self.validate(
            [{"work_key": "a:v1", "status": "done",
              "merge_sha": "abc1234", "blocked_by": []}],
            evidence={"a:v1": {"merged": False, "qa_verdict": "PASS",
                               "merge_sha": "abc1234"}})
        self.assertFalse(result["ok"])
        self.assertIn("done_but_evidence_not_merged",
                      codes(result, "a:v1"))

    def test_f3_done_qa_fail_and_sha_mismatch(self):  # B5/B10
        result = self.validate(
            [{"work_key": "a:v1", "status": "done",
              "merge_sha": "abc1234"}],
            evidence={"a:v1": {"merged": True, "merge_sha": "def5678",
                               "qa_verdict": "FAIL"}})
        self.assertIn("done_but_qa_fail", codes(result, "a:v1"))
        self.assertIn("done_merge_sha_mismatch", codes(result, "a:v1"))

    def test_f4_unknown_field_rejected(self):  # B6
        result = self.validate([{"work_key": "a:v1", "status": "ready",
                                 "blockedby": ["b:v1"]}])
        self.assertFalse(result["ok"])
        self.assertIn("unknown_field", codes(result, "a:v1"))
        result = self.validate({"queue": [], "surprise": 1},
                               status=STATUS_2210)
        self.assertIn("unknown_field", codes(result))

    def test_f4_gated_trial_colon_not_ready(self):  # B6/B7
        for key in ("trial:x", "trial/x", "x:trial", "pilot:x",
                    "prompt-reset:x", "breaker:x", "gated:x"):
            result = self.validate([{"work_key": key, "status": "ready",
                                     "blocked_by": []}])
            self.assertIn("gated_item_ready_without_clearance",
                          codes(result, key), key)
            self.assertIn(key, result["gated_items"], key)

    def test_f4_gated_clearance_opens(self):  # B7
        result = self.validate([{"work_key": "trial:x", "status": "ready",
                                 "blocked_by": [],
                                 "clearance": {"decision": "approved",
                                               "by": "lead"}}])
        self.assertTrue(result["ok"], result["errors"])

    def test_b4_assigned_unsatisfied_blocker(self):  # B4
        result = self.validate([
            {"work_key": "a:v1", "status": "working"},
            {"work_key": "b:v1", "status": "assigned",
             "blocked_by": ["a:v1"]}])
        self.assertIn("active_with_unsatisfied_blocker",
                      codes(result, "b:v1"))

    def test_b6_duplicate_item_id(self):  # B6
        result = self.validate([
            {"id": 7, "work_key": "a:v1", "status": "ready"},
            {"id": 7, "work_key": "b:v1", "status": "ready"}])
        self.assertIn("duplicate_item_id", codes(result))

    def test_b9_determinism_purity_order(self):  # B9
        queue = reconciled_queue_2210()
        snapshot = copy.deepcopy(queue)
        first = self.validate(queue, evidence=EVIDENCE,
                              status=STATUS_2210)
        second = self.validate(queue, evidence=EVIDENCE,
                               status=STATUS_2210)
        self.assertEqual(queue, snapshot)
        self.assertEqual(first["error_codes"], second["error_codes"])
        shuffled = dict(queue, queue=list(reversed(queue["queue"])))
        third = self.validate(shuffled, evidence=EVIDENCE,
                              status=STATUS_2210)
        self.assertEqual(first["ok"], third["ok"])
        self.assertEqual(first["gated_items"], third["gated_items"])

    def test_b10_evidence_malformed(self):  # B10
        result = self.validate(
            [{"work_key": "a:v1", "status": "done",
              "merge_sha": "abc1234"}],
            evidence={"a:v1": {"merged": True, "merge_sha": "abc1234",
                               "qa_verdict": "MAYBE",
                               "merged_at": math.nan}})
        self.assertIn("evidence_qa_verdict_invalid", codes(result, "a:v1"))
        self.assertIn("evidence_timestamp_invalid", codes(result, "a:v1"))

    def test_b11_boundaries_and_scale(self):  # B11
        self.assertTrue(self.validate([])["ok"])
        self.assertTrue(self.validate(
            [{"work_key": "pilot:x", "status": "blocked",
              "blocked_by": []}])["ok"])
        big = [{"work_key": "role%d:v1" % i, "status": "ready",
                "blocked_by": []} for i in range(500)]
        result = self.validate(big)
        self.assertTrue(result["ok"], result["errors"][:3])
        self.assertEqual(500, result["counts"]["items"])
        self.assertGreaterEqual(result["overhead_ms"], 0)


class EvidenceSchemaTest(unittest.TestCase):
    """Evidence-schema slice: done needs explicit merged=true."""

    def validate(self, items, **kwargs):
        return validate_approved_queue(items, **kwargs)

    def done_item(self):
        return [{"work_key": "a:v1", "status": "done",
                 "merge_sha": "abc1234", "blocked_by": []}]

    def test_done_evidence_missing_merged_field_fails(self):
        result = self.validate(
            self.done_item(),
            evidence={"a:v1": {"merge_sha": "abc1234",
                               "qa_verdict": "PASS"}})
        self.assertFalse(result["ok"])
        self.assertIn("done_evidence_merged_missing",
                      codes(result, "a:v1"))

    def test_done_without_evidence_entry_fails(self):
        result = self.validate(self.done_item())
        self.assertFalse(result["ok"])
        self.assertIn("done_evidence_merged_missing",
                      codes(result, "a:v1"))

    def test_done_evidence_merged_false_fails(self):
        result = self.validate(
            self.done_item(),
            evidence={"a:v1": {"merged": False,
                               "merge_sha": "abc1234",
                               "qa_verdict": "PASS"}})
        self.assertFalse(result["ok"])
        self.assertIn("done_but_evidence_not_merged",
                      codes(result, "a:v1"))
        self.assertNotIn("done_evidence_merged_missing",
                         codes(result, "a:v1"))

    def test_done_evidence_merged_true_pass_sha_match_passes(self):
        result = self.validate(
            self.done_item(),
            evidence={"a:v1": {"merged": True,
                               "merge_sha": "abc1234",
                               "qa_verdict": "PASS"}})
        self.assertTrue(result["ok"], result["errors"])

    def test_done_evidence_sha_mismatch_fails(self):
        result = self.validate(
            self.done_item(),
            evidence={"a:v1": {"merged": True,
                               "merge_sha": "def5678",
                               "qa_verdict": "PASS"}})
        self.assertFalse(result["ok"])
        self.assertIn("done_merge_sha_mismatch", codes(result, "a:v1"))


class SurfaceReadyWorkTest(unittest.TestCase):
    """Idle-queue reconcile surface (Issue #141, 2026-12-25).

    Acceptance map: stale-after-merge, blocker satisfied, blocker
    unsatisfied, idle role with independent ready work, idle role
    with only gated work, overlapping target_files, and an empty
    ready surface that still names unclassified approved items.
    """

    IDLE = {"gameplay": "done", "presentation": "idle",
            "platform": "working"}

    def item(self, work_key, role="gameplay", status="ready", **kw):
        return {"work_key": work_key, "role": role,
                "status": status, **kw}

    def test_stale_after_merge_not_surfaced(self):
        queue = [self.item("gameplay:old:v1", status="assigned"),
                 self.item("gameplay:qa-passed:v1")]
        evidence = {
            "gameplay:old:v1": {"merged": True, "merge_sha": "abc1234",
                                "qa_verdict": "PASS"},
            "gameplay:qa-passed:v1": {"merged": False,
                                      "qa_verdict": "PASS"}}
        result = surface_ready_work(queue, evidence=evidence,
                                    role_states=self.IDLE)
        self.assertEqual([], result["ready"])
        self.assertEqual({"evidence_merged", "evidence_qa_pass"},
                         {e["reason"] for e in result["stale"]})
        self.assertEqual(["gameplay", "presentation"],
                         result["idle_roles_without_ready"])

    def test_blocker_satisfied_promotes_with_stale_note(self):
        queue = [self.item("gameplay:dep:v1", status="done",
                           merge_sha="abc1234"),
                 self.item("gameplay:next:v1", status="blocked",
                           blocked_by=["gameplay:dep:v1"],
                           target_files=["scripts/main.gd"])]
        evidence = {"gameplay:dep:v1": {"merged": True,
                                        "merge_sha": "abc1234"}}
        result = surface_ready_work(queue, evidence=evidence,
                                    role_states=self.IDLE)
        self.assertEqual(["gameplay:next:v1"],
                         [e["work_key"] for e in result["ready"]])
        self.assertEqual(["gameplay:dep:v1"],
                         result["ready"][0]["stale_blockers_cleared"])
        self.assertEqual(["scripts/main.gd"],
                         result["ready"][0]["target_files"])

    def test_blocker_unsatisfied_stays_gated_with_owner_review(self):
        queue = [self.item("gameplay:dep:v1", status="working"),
                 self.item("gameplay:next:v1", status="blocked",
                           blocked_by=["gameplay:dep:v1"],
                           owner="gameplay", review="lead",
                           review_deadline="2026-12-26T09:00:00+07:00",
                           reason="waiting on dep")]
        result = surface_ready_work(queue, role_states=self.IDLE)
        self.assertEqual([], result["ready"])
        gated = result["gated"][0]
        self.assertEqual("blocked_by_unsatisfied", gated["reason"])
        self.assertEqual(["gameplay:dep:v1"], gated["blocked_by"])
        self.assertEqual("lead", gated["review"])
        self.assertEqual("2026-12-26T09:00:00+07:00",
                         gated["review_deadline"])
        self.assertTrue(gated["known_gate"])

    def test_idle_role_independent_ready_surfaced(self):
        queue = [self.item("presentation:hud:v1",
                           role="presentation", status="approved",
                           target_files=["docs/HUD.md"], issue=141)]
        result = surface_ready_work(queue, role_states=self.IDLE)
        self.assertEqual(1, len(result["ready"]))
        ready = result["ready"][0]
        self.assertEqual(("presentation", "presentation:hud:v1"),
                         (ready["role"], ready["work_key"]))
        self.assertEqual(["gameplay"],
                         result["idle_roles_without_ready"])

    def test_idle_role_only_gated_work_not_silent(self):
        queue = [self.item("gameplay:pilot:v1", status="blocked",
                           blocked_by=["pilot:breaker-gate"])]
        result = surface_ready_work(
            queue, role_states=self.IDLE,
            known_gates=["pilot:breaker-gate"])
        self.assertEqual([], result["ready"])
        self.assertEqual(1, len(result["gated"]))
        self.assertIn("gameplay", result["idle_roles_without_ready"])

    def test_overlapping_target_files_never_both_ready(self):
        queue = [self.item("gameplay:a:v1",
                           target_files=["scripts/main.gd"]),
                 self.item("presentation:b:v1", role="presentation",
                           target_files=["scripts/main.gd"]),
                 self.item("gameplay:c:v1",
                           target_files=["assets/red_metal/skill1/00.png"])]
        result = surface_ready_work(
            queue, role_states=self.IDLE,
            active_target_files=["assets/red_metal/skill1/00.png"])
        self.assertEqual(["gameplay:a:v1"],
                         [e["work_key"] for e in result["ready"]])
        held = {e["work_key"]: e for e in result["held"]}
        self.assertEqual("target_files_overlap",
                         held["presentation:b:v1"]["reason"])
        self.assertEqual(["scripts/main.gd"],
                         held["presentation:b:v1"]["overlap_files"])
        self.assertEqual("target_files_overlap",
                         held["gameplay:c:v1"]["reason"])

    def test_empty_ready_names_unclassified_approved(self):
        queue = [self.item("gameplay:mystery:v1", status="approved",
                           role="unknown-role"),
                 {"work_key": "gameplay:no-role:v1",
                  "status": "approved"},
                 self.item("gameplay:odd:v1", status="someday")]
        result = surface_ready_work(queue, role_states=self.IDLE)
        self.assertEqual([], result["ready"])
        self.assertEqual(3, len(result["unclassified"]))
        self.assertEqual(3, result["counts"]["items"])
        reasons = {e["reason"] for e in result["unclassified"]}
        self.assertIn("role_state_unknown", reasons)
        self.assertIn("missing_role_or_work_key", reasons)
        self.assertIn("status_not_classified:someday", reasons)


class CliTest(unittest.TestCase):
    def run_cli(self, queue, evidence=None, status=None):
        module = Path(__file__).resolve().parent / "approved_queue.py"
        with tempfile.TemporaryDirectory() as tmp:
            paths = {}
            for name, payload in (("queue", queue),
                                  ("evidence", evidence),
                                  ("status", status)):
                if payload is not None:
                    path = Path(tmp) / (name + ".json")
                    path.write_text(json.dumps(payload), encoding="utf-8")
                    paths[name] = str(path)
            argv = [sys.executable, str(module), "--queue", paths["queue"]]
            if "evidence" in paths:
                argv += ["--evidence", paths["evidence"]]
            if "status" in paths:
                argv += ["--status", paths["status"]]
            return subprocess.run(argv, capture_output=True, text=True)

    def test_cli_exit_codes(self):
        ok = self.run_cli(reconciled_queue_2210(), EVIDENCE, STATUS_2210)
        self.assertEqual(0, ok.returncode, ok.stdout + ok.stderr)
        bad = self.run_cli(stale_queue_2200(), EVIDENCE, STATUS_2210)
        self.assertEqual(1, bad.returncode, bad.stdout + bad.stderr)
        self.assertIn("merged_item_still", bad.stdout)


if __name__ == "__main__":
    unittest.main()
