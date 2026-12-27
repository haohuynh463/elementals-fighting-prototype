#!/usr/bin/env python3
"""Fault-injection tests for the QA-queue freshness audit validator.

Covers Issue #259 acceptance A1-A4: a valid multi-PR queue passes;
stale heads (the PR #253 pattern: head moved after the queue recorded
the old one), duplicate queue entries, closed/merged/draft PRs, CI
pending/failure, duplicate check names where an old success must not
mask a newer failure (and the reverse), and corrupt / duplicate-key /
NaN / deep-nested JSON all fail closed with stable codes, exit 2 and
no traceback.
"""

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import validate_qa_queue_freshness as validator

MAIN = "11e5f5503bc28cf415c022b0d922c0ae31ad841c"
HEAD_A = "a" * 40
HEAD_B = "b" * 40
HEAD_C = "c" * 40
OLD_HEAD = "d" * 40


def check(pr, head, name="Docs Sync", status="completed",
          conclusion="success", completed_at="2026-12-26T13:00:00+07:00"):
    return {
        "pr": pr,
        "head": head,
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "completed_at": completed_at,
    }


def valid_snapshot():
    return {
        "observed_main": MAIN,
        "queue": [
            {"position": 1, "pr": 242, "expected_head": HEAD_A,
             "state": "active"},
            {"position": 2, "pr": 243, "expected_head": HEAD_B,
             "state": "queued"},
            {"position": 3, "pr": 255, "expected_head": HEAD_C,
             "state": "waiting"},
        ],
        "pull_requests": [
            {"pr": 242, "state": "open", "merged": False, "draft": False,
             "head": HEAD_A, "base": "main", "mergeable": True},
            {"pr": 243, "state": "open", "merged": False, "draft": False,
             "head": HEAD_B, "base": MAIN, "mergeable": True},
            {"pr": 255, "state": "open", "merged": False, "draft": False,
             "head": HEAD_C, "base": "main", "mergeable": True},
        ],
        "checks": [
            check(242, HEAD_A),
            check(242, HEAD_A, name="Agent Helper"),
            check(243, HEAD_B),
            check(255, HEAD_C),
        ],
    }


def codes(snapshot):
    if isinstance(snapshot, str):
        report = validator.audit(snapshot)
    else:
        report = validator.audit(json.dumps(snapshot))
    return report, [e["code"] for e in report["errors"]]


class ValidQueueTests(unittest.TestCase):
    def test_valid_multi_pr_queue_passes(self):
        report, found = codes(valid_snapshot())
        self.assertEqual(found, [])
        self.assertTrue(report["ok"])
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["writes"], 0)
        self.assertEqual(report["queue_size"], 3)

    def test_empty_queue_is_fresh(self):
        snapshot = valid_snapshot()
        snapshot["queue"] = []
        snapshot["pull_requests"] = []
        snapshot["checks"] = []
        report, found = codes(snapshot)
        self.assertEqual(found, [])
        self.assertTrue(report["ok"])

    def test_required_checks_satisfied(self):
        snapshot = valid_snapshot()
        snapshot["required_checks"] = ["Docs Sync"]
        _, found = codes(snapshot)
        self.assertEqual(found, [])

    def test_old_failure_then_new_success_passes(self):
        snapshot = valid_snapshot()
        snapshot["checks"].append(
            check(242, HEAD_A, conclusion="failure",
                  completed_at="2026-12-26T12:00:00+07:00")
        )
        _, found = codes(snapshot)
        self.assertEqual(found, [])


class StaleQueueTests(unittest.TestCase):
    def test_stale_head_pr253_pattern(self):
        # Queue recorded the old head; a fix round pushed a new one.
        snapshot = valid_snapshot()
        snapshot["queue"][0]["expected_head"] = OLD_HEAD
        _, found = codes(snapshot)
        self.assertIn("stale_head", found)
        self.assertIn("stale_check_head", found)

    def test_observed_head_moved(self):
        snapshot = valid_snapshot()
        snapshot["pull_requests"][1]["head"] = OLD_HEAD
        _, found = codes(snapshot)
        self.assertIn("stale_head", found)

    def test_duplicate_queue_pr(self):
        snapshot = valid_snapshot()
        snapshot["queue"][1]["pr"] = 242
        _, found = codes(snapshot)
        self.assertIn("duplicate_queue_pr", found)

    def test_duplicate_queue_position(self):
        snapshot = valid_snapshot()
        snapshot["queue"][1]["position"] = 1
        _, found = codes(snapshot)
        self.assertIn("duplicate_queue_position", found)

    def test_position_gap(self):
        snapshot = valid_snapshot()
        snapshot["queue"][2]["position"] = 4
        _, found = codes(snapshot)
        self.assertIn("queue_position_gap", found)

    def test_queue_order_mismatch(self):
        snapshot = valid_snapshot()
        snapshot["queue"] = list(reversed(snapshot["queue"]))
        _, found = codes(snapshot)
        self.assertIn("queue_order_mismatch", found)

    def test_closed_pr(self):
        snapshot = valid_snapshot()
        snapshot["pull_requests"][0]["state"] = "closed"
        _, found = codes(snapshot)
        self.assertIn("pr_closed", found)

    def test_merged_pr(self):
        snapshot = valid_snapshot()
        snapshot["pull_requests"][0]["state"] = "closed"
        snapshot["pull_requests"][0]["merged"] = True
        _, found = codes(snapshot)
        self.assertIn("pr_merged", found)

    def test_merged_but_open_inconsistent(self):
        snapshot = valid_snapshot()
        snapshot["pull_requests"][0]["merged"] = True
        _, found = codes(snapshot)
        self.assertIn("pr_merged", found)
        self.assertIn("inconsistent_pr_state", found)

    def test_draft_pr(self):
        snapshot = valid_snapshot()
        snapshot["pull_requests"][2]["draft"] = True
        _, found = codes(snapshot)
        self.assertIn("pr_draft", found)

    def test_not_mergeable_and_unknown(self):
        snapshot = valid_snapshot()
        snapshot["pull_requests"][0]["mergeable"] = False
        snapshot["pull_requests"][1]["mergeable"] = None
        _, found = codes(snapshot)
        self.assertIn("pr_not_mergeable", found)
        self.assertIn("mergeable_unknown", found)

    def test_queue_pr_missing_observation(self):
        snapshot = valid_snapshot()
        del snapshot["pull_requests"][0]
        _, found = codes(snapshot)
        self.assertIn("queue_pr_missing", found)

    def test_observed_pr_not_in_queue(self):
        snapshot = valid_snapshot()
        extra = copy.deepcopy(snapshot["pull_requests"][0])
        extra["pr"] = 999
        snapshot["pull_requests"].append(extra)
        _, found = codes(snapshot)
        self.assertIn("pull_request_not_in_queue", found)

    def test_duplicate_pull_request_observation(self):
        snapshot = valid_snapshot()
        snapshot["pull_requests"].append(
            copy.deepcopy(snapshot["pull_requests"][0])
        )
        _, found = codes(snapshot)
        self.assertIn("duplicate_pull_request", found)


class CheckFreshnessTests(unittest.TestCase):
    def test_ci_pending(self):
        snapshot = valid_snapshot()
        snapshot["checks"][0] = check(
            242, HEAD_A, status="in_progress", conclusion=None,
            completed_at=None,
        )
        _, found = codes(snapshot)
        self.assertIn("check_pending", found)

    def test_ci_failure(self):
        snapshot = valid_snapshot()
        snapshot["checks"][0]["conclusion"] = "failure"
        _, found = codes(snapshot)
        self.assertIn("check_not_success", found)

    def test_old_success_does_not_mask_new_failure(self):
        snapshot = valid_snapshot()
        snapshot["checks"].append(
            check(242, HEAD_A, conclusion="failure",
                  completed_at="2026-12-26T14:00:00+07:00")
        )
        _, found = codes(snapshot)
        self.assertIn("check_not_success", found)

    def test_pending_rerun_not_masked_by_old_success(self):
        snapshot = valid_snapshot()
        snapshot["checks"].append(
            check(242, HEAD_A, status="queued", conclusion=None,
                  completed_at=None)
        )
        _, found = codes(snapshot)
        self.assertIn("check_pending", found)

    def test_missing_checks_for_queued_pr(self):
        snapshot = valid_snapshot()
        snapshot["checks"] = [
            c for c in snapshot["checks"] if c["pr"] != 255
        ]
        _, found = codes(snapshot)
        self.assertIn("missing_required_check", found)

    def test_missing_named_required_check(self):
        snapshot = valid_snapshot()
        snapshot["required_checks"] = ["Docs Sync", "Agent Helper"]
        _, found = codes(snapshot)
        self.assertIn("missing_required_check", found)

    def test_check_on_wrong_head(self):
        snapshot = valid_snapshot()
        snapshot["checks"].append(check(242, OLD_HEAD, name="Extra"))
        _, found = codes(snapshot)
        self.assertIn("stale_check_head", found)

    def test_check_for_pr_not_in_queue(self):
        snapshot = valid_snapshot()
        snapshot["checks"].append(check(999, HEAD_A))
        _, found = codes(snapshot)
        self.assertIn("check_pr_not_in_queue", found)

    def test_ambiguous_same_timestamp_conclusions(self):
        snapshot = valid_snapshot()
        snapshot["checks"].append(
            check(242, HEAD_A, conclusion="failure")
        )
        _, found = codes(snapshot)
        self.assertIn("ambiguous_check_result", found)

    def test_completed_without_conclusion(self):
        snapshot = valid_snapshot()
        snapshot["checks"][0]["conclusion"] = None
        _, found = codes(snapshot)
        self.assertIn("inconsistent_check", found)

    def test_pending_with_conclusion(self):
        snapshot = valid_snapshot()
        snapshot["checks"][0]["status"] = "in_progress"
        snapshot["checks"][0]["completed_at"] = None
        _, found = codes(snapshot)
        self.assertIn("inconsistent_check", found)


class CorruptSnapshotTests(unittest.TestCase):
    def test_corrupt_json(self):
        _, found = codes("{not json")
        self.assertEqual(found, ["invalid_json"])

    def test_empty_snapshot(self):
        _, found = codes("   ")
        self.assertEqual(found, ["empty_snapshot"])

    def test_duplicate_key(self):
        text = (
            '{"observed_main": "%s", "observed_main": "%s",'
            ' "queue": [], "pull_requests": [], "checks": []}'
            % (MAIN, MAIN)
        )
        _, found = codes(text)
        self.assertEqual(found, ["duplicate_key"])

    def test_nan_and_infinity(self):
        for token in ("NaN", "Infinity", "-Infinity"):
            text = (
                '{"observed_main": "%s", "queue": %s,'
                ' "pull_requests": [], "checks": []}' % (MAIN, token)
            )
            _, found = codes(text)
            self.assertEqual(found, ["invalid_number"], token)

    def test_float_and_huge_int(self):
        snapshot = valid_snapshot()
        text = json.dumps(snapshot).replace('"position": 1', '"position": 1.0')
        _, found = codes(text)
        self.assertEqual(found, ["invalid_number"])
        text = json.dumps(snapshot).replace(
            '"position": 1', '"position": 12345678901234567890123'
        )
        _, found = codes(text)
        self.assertEqual(found, ["invalid_number"])

    def test_deep_nesting(self):
        text = "[" * 200 + "]" * 200
        _, found = codes(text)
        self.assertEqual(found, ["nesting_too_deep"])

    def test_top_level_not_object(self):
        _, found = codes("[]")
        self.assertEqual(found, ["invalid_type"])

    def test_missing_and_unknown_fields(self):
        snapshot = valid_snapshot()
        del snapshot["checks"]
        snapshot["surprise"] = True
        _, found = codes(snapshot)
        self.assertIn("missing_field", found)
        self.assertIn("unknown_field", found)

    def test_bool_float_negative_pr_position(self):
        for bad in (True, 1.5, -1, 0, "242", None):
            snapshot = valid_snapshot()
            snapshot["queue"][0]["pr"] = bad
            _, found = codes(snapshot)
            self.assertTrue(
                "invalid_type" in found or "invalid_value" in found
                or "invalid_number" in found,
                (bad, found),
            )
        snapshot = valid_snapshot()
        snapshot["queue"][0]["position"] = False
        _, found = codes(snapshot)
        self.assertIn("invalid_type", found)

    def test_invalid_sha_forms(self):
        for bad in ("abc123", "A" * 40, "g" * 40, "", None, 42,
                    HEAD_A + " ", HEAD_A[:-1]):
            snapshot = valid_snapshot()
            snapshot["queue"][0]["expected_head"] = bad
            _, found = codes(snapshot)
            self.assertIn("invalid_sha", found, bad)

    def test_unknown_states_and_conclusion(self):
        snapshot = valid_snapshot()
        snapshot["queue"][0]["state"] = "verdicting"
        snapshot["pull_requests"][0]["state"] = "merged"
        snapshot["checks"][0]["status"] = "done"
        snapshot["checks"][1]["conclusion"] = "passed"
        _, found = codes(snapshot)
        self.assertEqual(found.count("unknown_value"), 4)

    def test_invalid_timestamps(self):
        for bad in ("2026-12-26 13:00:00+07:00", "2026-12-26T13:00:00",
                    "2026-13-26T13:00:00+07:00", "", "tomorrow", 123):
            snapshot = valid_snapshot()
            snapshot["checks"][0]["completed_at"] = bad
            _, found = codes(snapshot)
            self.assertTrue(
                "invalid_timestamp" in found or "invalid_string" in found
                or "invalid_type" in found,
                (bad, found),
            )

    def test_control_and_format_chars_in_name(self):
        for bad in ("Docs\x00Sync", "Docs\u200bSync", " Docs Sync", ""):
            snapshot = valid_snapshot()
            snapshot["checks"][0]["name"] = bad
            _, found = codes(snapshot)
            self.assertIn("invalid_string", found, repr(bad))

    def test_wrong_container_types(self):
        snapshot = valid_snapshot()
        snapshot["queue"] = {"position": 1}
        _, found = codes(snapshot)
        self.assertIn("invalid_type", found)
        snapshot = valid_snapshot()
        snapshot["queue"][0] = [1, 242]
        _, found = codes(snapshot)
        self.assertIn("invalid_type", found)
        snapshot = valid_snapshot()
        snapshot["pull_requests"][0]["merged"] = "false"
        snapshot["pull_requests"][0]["mergeable"] = "yes"
        _, found = codes(snapshot)
        self.assertEqual(found.count("invalid_type"), 2)

    def test_unhashable_values_do_not_crash(self):
        snapshot = valid_snapshot()
        snapshot["queue"][0]["state"] = ["active"]
        snapshot["checks"][0]["name"] = {"x": 1}
        snapshot["pull_requests"][0]["base"] = ["main"]
        report, found = codes(snapshot)
        self.assertFalse(report["ok"])
        self.assertIn("invalid_type", found)


class CliTests(unittest.TestCase):
    def run_cli(self, args, stdin_bytes=None):
        script = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "validate_qa_queue_freshness.py",
        )
        proc = subprocess.run(
            [sys.executable, script] + args,
            input=stdin_bytes,
            capture_output=True,
            timeout=30,
        )
        self.assertNotIn(b"Traceback", proc.stderr)
        lines = proc.stdout.decode("utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1, proc.stdout)
        return proc.returncode, json.loads(lines[0])

    def test_cli_valid_file_exit_0(self):
        with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False
        ) as handle:
            json.dump(valid_snapshot(), handle)
            path = handle.name
        try:
            code, report = self.run_cli(["--file", path])
        finally:
            os.unlink(path)
        self.assertEqual(code, 0)
        self.assertTrue(report["ok"])
        self.assertEqual(report["writes"], 0)

    def test_cli_stale_stdin_exit_2(self):
        snapshot = valid_snapshot()
        snapshot["pull_requests"][0]["head"] = OLD_HEAD
        code, report = self.run_cli(
            [], stdin_bytes=json.dumps(snapshot).encode("utf-8")
        )
        self.assertEqual(code, 2)
        self.assertFalse(report["ok"])
        self.assertIn(
            "stale_head", [e["code"] for e in report["errors"]]
        )

    def test_cli_non_utf8_and_missing_file_exit_2(self):
        code, report = self.run_cli([], stdin_bytes=b"\xff\xfe{}")
        self.assertEqual(code, 2)
        self.assertEqual(report["errors"][0]["code"], "invalid_utf8")
        code, report = self.run_cli(["--file", "/nonexistent/snap.json"])
        self.assertEqual(code, 2)
        self.assertEqual(report["errors"][0]["code"], "unreadable_snapshot")

    def test_cli_unknown_argument_exit_2_json(self):
        code, report = self.run_cli(["--bogus"])
        self.assertEqual(code, 2)
        self.assertEqual(report["errors"][0]["code"], "invalid_arguments")


if __name__ == "__main__":
    unittest.main()
