#!/usr/bin/env python3
"""Fault-injection tests for the progress snapshot validator (#141)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import progress_snapshot_validator as validator

MAIN_SHA = "d3a4f7c287b7344023b28ba2ead0fbf6b3c368d7"
NOW = datetime(2026, 12, 26, 9, 0, tzinfo=timezone(timedelta(hours=7)))
OPEN_PRS = [200, 239, 240, 242, 243, 244, 245]


def valid_snapshot():
    return {
        "schema_version": 1,
        "main_sha": MAIN_SHA,
        "updated_at": "2026-12-26T08:45:00+07:00",
        "passed": 14,
        "total": 100,
        "percent": 14.0,
        "official_percent": None,
        "qa_verdict": None,
        "workers": list(validator.WORKER_ROLES),
        "open_prs": list(OPEN_PRS),
    }


def check(data, **overrides):
    kwargs = {"expected_main_sha": MAIN_SHA,
              "expected_open_prs": list(OPEN_PRS), "now": NOW}
    kwargs.update(overrides)
    return validator.validate(data, **kwargs)


class ValidateTest(unittest.TestCase):
    def assert_error(self, data, code, **overrides):
        errors, _stale = check(data, **overrides)
        self.assertTrue(any(e.startswith(code) for e in errors),
                        f"{code} not in {errors}")
        return errors

    def test_valid_snapshot_passes(self):
        errors, stale = check(valid_snapshot())
        self.assertEqual(errors, [])
        self.assertFalse(stale)

    def test_worker_objects_with_role_pass(self):
        data = valid_snapshot()
        data["workers"] = [{"role": role, "state": "idle"}
                           for role in validator.WORKER_ROLES]
        self.assertEqual(check(data)[0], [])

    def test_stale_main_sha_fails_and_flags_stale(self):
        data = valid_snapshot()
        data["main_sha"] = "0" * 40
        errors, stale = check(data)
        self.assertTrue(any(e.startswith("stale_main_sha") for e in errors))
        self.assertTrue(stale)

    def test_old_updated_at_fails_and_flags_stale(self):
        data = valid_snapshot()
        data["updated_at"] = "2026-12-26T07:59:00+07:00"  # 61 minutes old
        errors, stale = check(data)
        self.assertTrue(any(e.startswith("stale_updated_at")
                            for e in errors))
        self.assertTrue(stale)

    def test_exactly_sixty_minutes_is_not_stale(self):
        data = valid_snapshot()
        data["updated_at"] = "2026-12-26T08:00:00+07:00"
        self.assertEqual(check(data)[0], [])

    def test_naive_or_future_updated_at_fails(self):
        data = valid_snapshot()
        data["updated_at"] = "2026-12-26T08:45:00"  # no timezone
        self.assert_error(data, "updated_at_invalid")
        data["updated_at"] = "2026-12-26T09:30:00+07:00"
        self.assert_error(data, "updated_at_in_future")

    def test_percent_mismatch_fails(self):
        data = valid_snapshot()
        data["percent"] = 15.0
        self.assert_error(data, "percent_mismatch")

    def test_percent_recomputed_from_counts(self):
        data = valid_snapshot()
        data.update(passed=1, total=3, percent=33.33)
        self.assertEqual(check(data)[0], [])
        data["percent"] = 33.34
        self.assert_error(data, "percent_mismatch")

    def test_official_percent_without_verdict_fails_closed(self):
        data = valid_snapshot()
        data["official_percent"] = 14.0
        self.assert_error(data, "official_percent_without_qa_verdict")

    def test_official_percent_with_fail_verdict_fails(self):
        data = valid_snapshot()
        data["official_percent"] = 14.0
        data["qa_verdict"] = {"verdict": "FAIL", "exact_head": MAIN_SHA,
                              "comment_id": 8081000001}
        self.assert_error(data, "official_percent_without_qa_pass")

    def test_official_percent_wrong_exact_head_fails(self):
        data = valid_snapshot()
        data["official_percent"] = 14.0
        data["qa_verdict"] = {"verdict": "PASS", "exact_head": "1" * 40,
                              "comment_id": 8081000001}
        self.assert_error(data, "qa_verdict_exact_head_mismatch")

    def test_official_percent_missing_comment_id_fails(self):
        data = valid_snapshot()
        data["official_percent"] = 14.0
        data["qa_verdict"] = {"verdict": "PASS", "exact_head": MAIN_SHA}
        self.assert_error(data, "qa_verdict_comment_id_invalid")

    def test_official_percent_with_pass_exact_head_passes(self):
        data = valid_snapshot()
        data["official_percent"] = 14.0
        data["qa_verdict"] = {"verdict": "PASS", "exact_head": MAIN_SHA,
                              "comment_id": 8081000001}
        self.assertEqual(check(data)[0], [])

    def test_lead_in_workers_fails(self):
        data = valid_snapshot()
        data["workers"] = list(validator.WORKER_ROLES) + ["Lead"]
        self.assert_error(data, "worker_lead_present")
        self.assert_error(data, "worker_count_invalid")

    def test_missing_worker_fails(self):
        data = valid_snapshot()
        data["workers"] = list(validator.WORKER_ROLES)[:-1]
        self.assert_error(data, "worker_set_mismatch")

    def test_duplicate_worker_fails(self):
        data = valid_snapshot()
        data["workers"] = list(validator.WORKER_ROLES)
        data["workers"][0] = data["workers"][1]
        self.assert_error(data, "worker_set_mismatch")

    def test_open_prs_mismatch_fails(self):
        data = valid_snapshot()
        data["open_prs"] = OPEN_PRS[:-1]
        self.assert_error(data, "open_prs_mismatch")

    def test_missing_field_fails(self):
        data = valid_snapshot()
        del data["main_sha"]
        self.assert_error(data, "missing_field:main_sha")

    def test_bool_counts_and_bad_types_fail(self):
        data = valid_snapshot()
        data["passed"] = True
        self.assert_error(data, "passed_invalid")
        data = valid_snapshot()
        data["percent"] = "14.0"
        self.assert_error(data, "percent_invalid")
        data = valid_snapshot()
        data["open_prs"] = [200, "239"]
        self.assert_error(data, "open_prs_invalid")

    def test_missing_caller_expectations_fail_closed(self):
        self.assert_error(valid_snapshot(), "missing_expected_main_sha",
                          expected_main_sha=None)
        self.assert_error(valid_snapshot(), "missing_expected_open_prs",
                          expected_open_prs=None)

    def test_not_an_object_fails(self):
        errors, _stale = check([1, 2, 3])
        self.assertEqual(errors, ["snapshot_not_object"])


class CliTest(unittest.TestCase):
    def run_cli(self, content, extra=()):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "snapshot.json"
            path.write_text(content, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable,
                 str(Path(__file__).resolve().parent
                     / "progress_snapshot_validator.py"),
                 str(path), "--expected-main-sha", MAIN_SHA,
                 "--expected-open-prs", ",".join(map(str, OPEN_PRS)),
                 "--now", "2026-12-26T09:00:00+07:00", *extra],
                capture_output=True, text=True)
        return proc.returncode, json.loads(proc.stdout)

    def test_cli_valid_exit_zero(self):
        rc, out = self.run_cli(json.dumps(valid_snapshot()))
        self.assertEqual(rc, 0)
        self.assertTrue(out["ok"])

    def test_cli_corrupt_json_exit_nonzero_machine_reason(self):
        rc, out = self.run_cli("{not json")
        self.assertEqual(rc, 2)
        self.assertFalse(out["ok"])
        self.assertTrue(out["errors"][0].startswith(
            "snapshot_corrupt_json"))

    def test_cli_stale_exit_one(self):
        data = valid_snapshot()
        data["updated_at"] = "2026-12-26T06:00:00+07:00"
        rc, out = self.run_cli(json.dumps(data))
        self.assertEqual(rc, 1)
        self.assertTrue(out["stale"])

    def test_cli_missing_file_exit_two(self):
        proc = subprocess.run(
            [sys.executable,
             str(Path(__file__).resolve().parent
                 / "progress_snapshot_validator.py"),
             "/nonexistent/snapshot.json",
             "--expected-main-sha", MAIN_SHA, "--expected-open-prs", ""],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertFalse(json.loads(proc.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
