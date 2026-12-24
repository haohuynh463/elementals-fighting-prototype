#!/usr/bin/env python3
"""Fault-injection tests for the approved-queue reconcile validator.

Replays the 2026-12-24 stale-queue incident (PRs #189-#194 merged
while the queue still showed them assigned/ready) and the reconciled
queue Lead produced at 22:10+07 the same evening.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from tools.lead_automation.approved_queue import (
        validate_approved_queue)
except ImportError:  # direct script run next to the module
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from approved_queue import validate_approved_queue  # type: ignore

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
