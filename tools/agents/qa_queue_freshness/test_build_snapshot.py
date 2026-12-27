#!/usr/bin/env python3
"""Fault-injection tests for the QA-queue snapshot builder (Issue #259).

Canary wiring acceptance: a snapshot built from a GitHub-shaped
observation of the real QA queue passes the PR #262 validator; a stale
recorded head, a pending rerun newer than an old success, mergeable
null and duplicate-key observation JSON all fail closed -- the builder
must preserve those signals, never repair or drop them.
"""

import copy
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import build_snapshot as builder
import validate_qa_queue_freshness as validator

MAIN = "c2c73449a23818fb171f27a07c8cc04d75f0eb3f"
HEAD_280 = "b4892e181c87467eadceaa16cedfc5917a55394e"
HEAD_282 = "f8ae0a59c0f1ffdffc1cfea9a8ec408f781dca46"
OLD_HEAD = "d" * 40


def run(name, head, status="completed", conclusion="success",
        completed_at="2026-12-27T03:20:53Z"):
    return {
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "head_sha": head,
        "completed_at": completed_at,
        # Extra GitHub REST fields must be ignored, not rejected.
        "id": 123,
        "html_url": "https://example.invalid/check",
    }


def pr(number, head, mergeable=True):
    return {
        "number": number,
        "state": "open",
        "merged": False,
        "draft": False,
        "mergeable": mergeable,
        "head": {"sha": head, "ref": "feat/example"},
        "base": {"ref": "main", "sha": MAIN},
        "title": "example",
    }


def observation():
    return {
        "observed_main": MAIN,
        "queue": [
            {"pr": 280, "expected_head": HEAD_280, "state": "active"},
            {"pr": 282, "expected_head": HEAD_282, "state": "queued"},
        ],
        # Observation order deliberately differs from queue order.
        "pull_requests": [pr(282, HEAD_282), pr(280, HEAD_280)],
        "checks": [
            {"pr": 282, "check_runs": [run("docs-sync", HEAD_282)]},
            {"pr": 280, "check_runs": [run("docs-sync", HEAD_280)]},
        ],
        "required_checks": ["docs-sync"],
    }


def build_and_audit(obs):
    snapshot, errors = builder.build_snapshot(obs)
    if snapshot is None:
        return None, [e["code"] for e in errors], None
    report = validator.audit(json.dumps(snapshot))
    return snapshot, [e["code"] for e in report["errors"]], report


class ValidCanaryTests(unittest.TestCase):
    def test_real_shaped_queue_builds_and_validates(self):
        snapshot, codes, report = build_and_audit(observation())
        self.assertIsNotNone(snapshot)
        self.assertEqual(codes, [])
        self.assertTrue(report["ok"])
        self.assertEqual(report["writes"], 0)
        # Queue order/positions come from the recorded queue.
        self.assertEqual([q["pr"] for q in snapshot["queue"]], [280, 282])
        self.assertEqual([q["position"] for q in snapshot["queue"]], [1, 2])
        self.assertEqual(
            [p["pr"] for p in snapshot["pull_requests"]], [280, 282]
        )

    def test_merged_at_shape_accepted(self):
        obs = observation()
        for entry in obs["pull_requests"]:
            del entry["merged"]
            entry["merged_at"] = None
        snapshot, codes, _ = build_and_audit(obs)
        self.assertIsNotNone(snapshot)
        self.assertEqual(codes, [])


class FailClosedFaultInjectionTests(unittest.TestCase):
    def test_stale_head_preserved_not_repaired(self):
        obs = observation()
        obs["queue"][0]["expected_head"] = OLD_HEAD
        snapshot, codes, report = build_and_audit(obs)
        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot["queue"][0]["expected_head"], OLD_HEAD)
        self.assertIn("stale_head", codes)
        self.assertFalse(report["ok"])

    def test_missing_expected_head_is_error_not_filled(self):
        obs = observation()
        del obs["queue"][0]["expected_head"]
        snapshot, errors = builder.build_snapshot(obs)
        self.assertIsNone(snapshot)
        self.assertIn("missing_field", [e["code"] for e in errors])

    def test_pending_rerun_newer_than_success_not_dropped(self):
        obs = observation()
        obs["checks"][1]["check_runs"].append(
            run("docs-sync", HEAD_280, status="in_progress",
                conclusion=None, completed_at=None)
        )
        snapshot, codes, report = build_and_audit(obs)
        self.assertIsNotNone(snapshot)
        self.assertEqual(len(snapshot["checks"]), 3)
        self.assertIn("check_pending", codes)
        self.assertFalse(report["ok"])

    def test_mergeable_null_preserved(self):
        obs = observation()
        obs["pull_requests"][1]["mergeable"] = None
        snapshot, codes, report = build_and_audit(obs)
        self.assertIsNotNone(snapshot)
        self.assertIsNone(snapshot["pull_requests"][0]["mergeable"])
        self.assertIn("mergeable_unknown", codes)
        self.assertFalse(report["ok"])

    def test_duplicate_key_observation_rejected(self):
        text = (
            '{"observed_main": "%s", "observed_main": "%s",'
            ' "queue": [], "pull_requests": [], "checks": []}'
            % (MAIN, MAIN)
        )
        data, errors = builder.parse_observation(text)
        self.assertIsNone(data)
        self.assertEqual([e["code"] for e in errors], ["duplicate_key"])

    def test_duplicate_queue_pr_rejected(self):
        obs = observation()
        obs["queue"].append(
            {"pr": 280, "expected_head": HEAD_280, "state": "queued"}
        )
        snapshot, errors = builder.build_snapshot(obs)
        self.assertIsNone(snapshot)
        self.assertIn("duplicate_queue_pr", [e["code"] for e in errors])

    def test_missing_pr_observation_rejected(self):
        obs = observation()
        obs["pull_requests"] = obs["pull_requests"][:1]
        snapshot, errors = builder.build_snapshot(obs)
        self.assertIsNone(snapshot)
        self.assertIn("queue_pr_missing", [e["code"] for e in errors])

    def test_pr_outside_queue_rejected(self):
        obs = observation()
        obs["pull_requests"].append(pr(999, HEAD_280))
        snapshot, errors = builder.build_snapshot(obs)
        self.assertIsNone(snapshot)
        self.assertIn(
            "pull_request_not_in_queue", [e["code"] for e in errors]
        )

    def test_unknown_top_level_field_rejected(self):
        obs = observation()
        obs["token"] = "must-not-be-here"
        snapshot, errors = builder.build_snapshot(obs)
        self.assertIsNone(snapshot)
        self.assertIn("unknown_field", [e["code"] for e in errors])

    def test_bool_pr_number_rejected(self):
        obs = observation()
        obs["queue"][0]["pr"] = True
        snapshot, errors = builder.build_snapshot(obs)
        self.assertIsNone(snapshot)
        self.assertIn("invalid_value", [e["code"] for e in errors])

    def test_unknown_check_status_rejected(self):
        obs = observation()
        obs["checks"][0]["check_runs"][0]["status"] = "exploded"
        snapshot, errors = builder.build_snapshot(obs)
        self.assertIsNone(snapshot)
        self.assertIn("unknown_value", [e["code"] for e in errors])


class CliTests(unittest.TestCase):
    def run_builder(self, text):
        here = os.path.dirname(os.path.abspath(__file__))
        return subprocess.run(
            [sys.executable, os.path.join(here, "build_snapshot.py")],
            input=text,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_cli_pipes_into_validator(self):
        proc = self.run_builder(json.dumps(observation()))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        report = validator.audit(proc.stdout)
        self.assertTrue(report["ok"])

    def test_cli_duplicate_key_exit2_no_traceback(self):
        proc = self.run_builder('{"a": 1, "a": 2}')
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("Traceback", proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["writes"], 0)
        self.assertEqual(payload["errors"][0]["code"], "duplicate_key")

    def test_cli_empty_input_exit2(self):
        proc = self.run_builder("")
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("Traceback", proc.stderr)


if __name__ == "__main__":
    unittest.main()
