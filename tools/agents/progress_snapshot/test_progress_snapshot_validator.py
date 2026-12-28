#!/usr/bin/env python3
"""Fault-injection tests for the progress snapshot validator (#141)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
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

    # --- QA FAIL PR #246 F1: non-finite percent/official_percent ---
    def test_nan_inf_percent_rejected(self):
        for bad in (math.nan, math.inf, -math.inf):
            data = valid_snapshot()
            data["percent"] = bad
            self.assert_error(data, "percent_invalid")

    def test_nan_inf_official_percent_rejected_even_with_pass(self):
        for bad in (math.nan, math.inf, -math.inf):
            data = valid_snapshot()
            data["official_percent"] = bad
            data["qa_verdict"] = {"verdict": "PASS",
                                  "exact_head": MAIN_SHA,
                                  "comment_id": 8081000001}
            self.assert_error(data, "official_percent_invalid")

    def test_bool_percent_and_official_rejected(self):
        data = valid_snapshot()
        data["percent"] = True
        self.assert_error(data, "percent_invalid")
        data = valid_snapshot()
        data["official_percent"] = False
        self.assert_error(data, "official_percent_invalid")

    # --- QA FAIL PR #246 F2: percent tolerance boundary ---
    def test_percent_tolerance_boundary_rejected(self):
        data = valid_snapshot()
        data["percent"] = 14.009  # within old 0.01 tolerance
        self.assert_error(data, "percent_mismatch")
        data = valid_snapshot()
        data.update(passed=0, percent=0.01)
        self.assert_error(data, "percent_mismatch")
        data = valid_snapshot()
        data["percent"] = 14.0 + 5e-10  # within epsilon 1e-9
        self.assertEqual(check(data)[0], [])

    def test_official_percent_tolerance_boundary_rejected(self):
        data = valid_snapshot()
        data["official_percent"] = 14.009
        data["qa_verdict"] = {"verdict": "PASS", "exact_head": MAIN_SHA,
                              "comment_id": 8081000001}
        self.assert_error(data, "official_percent_mismatch")

    # --- QA FAIL PR #246 F3: caller/schema strict ---
    def test_max_age_minutes_caller_strict(self):
        # Old snapshot must stay stale-checkable: bad max-age is an
        # error, never a silent pass.
        data = valid_snapshot()
        data["updated_at"] = "2026-12-26T06:00:00+07:00"
        for bad in (math.nan, math.inf, -math.inf, 0, -5, True, "60"):
            self.assert_error(data, "max_age_minutes_invalid",
                              max_age_minutes=bad)

    def test_schema_version_strict_int(self):
        for bad in (1.0, True, "1", 2, None):
            data = valid_snapshot()
            data["schema_version"] = bad
            self.assert_error(data, "schema_version_invalid")

    def test_unknown_top_level_field_rejected(self):
        data = valid_snapshot()
        data["surprise"] = 1
        self.assert_error(data, "unknown_field:surprise")

    def test_qa_verdict_strict_structure(self):
        data = valid_snapshot()
        data["qa_verdict"] = {"verdict": "PASS",
                              "exact_head": MAIN_SHA,
                              "comment_id": 1, "extra": True}
        self.assert_error(data, "qa_verdict_unknown_field:extra")
        data = valid_snapshot()
        data["official_percent"] = 14.0
        data["qa_verdict"] = {"verdict": "PASS",
                              "exact_head": MAIN_SHA,
                              "comment_id": True}
        self.assert_error(data, "qa_verdict_comment_id_invalid")
        data = valid_snapshot()
        data["qa_verdict"] = {"verdict": "MAYBE"}
        self.assert_error(data, "qa_verdict_verdict_invalid")

    def test_worker_and_open_prs_strict(self):
        data = valid_snapshot()
        data["workers"] = [{"role": role, "state": "idle", "x": 1}
                           for role in validator.WORKER_ROLES]
        self.assert_error(data, "worker_unknown_field:x")
        data = valid_snapshot()
        data["open_prs"] = [200, True]
        self.assert_error(data, "open_prs_invalid")
        data = valid_snapshot()
        data["open_prs"] = [200, 200]
        self.assert_error(data, "open_prs_duplicate")
        self.assert_error(valid_snapshot(), "expected_open_prs_invalid",
                          expected_open_prs=[200, 200])
        self.assert_error(valid_snapshot(), "expected_open_prs_invalid",
                          expected_open_prs=[200, True])
        self.assert_error(valid_snapshot(), "expected_main_sha_invalid",
                          expected_main_sha=123)

    # --- QA FAIL PR #246 G2/G3 (validate level) ---
    def test_lone_surrogate_rejected_everywhere(self):
        bad = "\ud800"
        data = valid_snapshot(); data[bad] = 1
        self.assertEqual(check(data)[0], ["lone_surrogate_string"])
        data = valid_snapshot()
        data["qa_verdict"] = {"verdict": "PASS", "exact_head": MAIN_SHA,
                              "comment_id": 1, bad: 1}
        self.assertEqual(check(data)[0], ["lone_surrogate_string"])
        data = valid_snapshot()
        data["workers"] = [{"role": role, "state": bad}
                           for role in validator.WORKER_ROLES]
        self.assertEqual(check(data)[0], ["lone_surrogate_string"])
        data = valid_snapshot()
        data["workers"] = [{"role": role, bad: "idle"}
                           for role in validator.WORKER_ROLES]
        self.assertEqual(check(data)[0], ["lone_surrogate_string"])
        data = valid_snapshot(); data["updated_at"] = bad
        self.assertEqual(check(data)[0], ["lone_surrogate_string"])

    def test_max_age_minutes_upper_bound(self):
        data = valid_snapshot()
        data["updated_at"] = "2020-01-01T00:00:00+07:00"
        for bad in (1e308, validator.MAX_MAX_AGE_MINUTES + 1, 10**400):
            self.assert_error(data, "max_age_minutes_invalid",
                              max_age_minutes=bad)
        # Boundary itself is valid input (snapshot then simply stale).
        errors, stale = check(data, max_age_minutes=
                              validator.MAX_MAX_AGE_MINUTES)
        self.assertTrue(any(e.startswith("stale_updated_at")
                            for e in errors))
        self.assertTrue(stale)

    def test_parse_open_prs_strict(self):
        self.assertEqual(validator.parse_open_prs("200,239"), [200, 239])
        self.assertEqual(validator.parse_open_prs(""), [])
        for bad in ("200,200", "200.0", "-1", "0", "abc", "200,,239",
                    "+200"):
            self.assertIsNone(validator.parse_open_prs(bad), bad)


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

    def test_cli_non_finite_json_tokens_exit_two(self):
        raw = json.dumps(valid_snapshot()).replace(
            '"percent": 14.0', '"percent": NaN')
        rc, out = self.run_cli(raw)
        self.assertEqual(rc, 2)
        self.assertTrue(out["errors"][0].startswith(
            "non_finite_constant"))
        raw = json.dumps(valid_snapshot()).replace(
            '"official_percent": null', '"official_percent": Infinity')
        rc, out = self.run_cli(raw)
        self.assertEqual(rc, 2)
        self.assertTrue(out["errors"][0].startswith(
            "non_finite_constant"))

    def test_cli_duplicate_key_and_bad_utf8_exit_two(self):
        rc, out = self.run_cli(
            '{"schema_version": 1, "schema_version": 1}')
        self.assertEqual(rc, 2)
        self.assertTrue(out["errors"][0].startswith("duplicate_key"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "snapshot.json"
            path.write_bytes(b"\xff\xfe{}")
            proc = subprocess.run(
                [sys.executable,
                 str(Path(__file__).resolve().parent
                     / "progress_snapshot_validator.py"),
                 str(path), "--expected-main-sha", MAIN_SHA,
                 "--expected-open-prs", ""],
                capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout)["errors"],
                         ["snapshot_corrupt_utf8"])

    def test_cli_max_age_minutes_bad_caller_exit_two(self):
        data = valid_snapshot()
        data["updated_at"] = "2026-12-26T06:00:00+07:00"  # stale
        for bad in ("nan", "inf", "-inf", "0", "-5", "abc"):
            rc, out = self.run_cli(json.dumps(data),
                                   extra=(f"--max-age-minutes={bad}",))
            self.assertEqual(rc, 2, bad)
            self.assertEqual(out["errors"],
                             ["max_age_minutes_invalid"], bad)

    # --- QA FAIL PR #246 G1-G3 (CLI level) ---
    def test_cli_deep_nesting_exit_two_no_traceback(self):
        for raw in ("[" * 10000 + "]" * 10000,
                    json.dumps(valid_snapshot()).replace(
                        '"workers": ["Dev-Gameplay"',
                        '"workers": [' + "[" * 10000 + "]" * 10000
                        + ', "Dev-Gameplay"')):
            rc, out = self.run_cli(raw)
            self.assertEqual(rc, 2)
            self.assertEqual(out["errors"], ["snapshot_corrupt"])
            self.assertFalse(out["ok"])

    def test_cli_lone_surrogate_exit_two_or_one_no_traceback(self):
        raw = json.dumps(valid_snapshot())[:-1] + ', "\\ud800": 1}'
        rc, out = self.run_cli(raw)
        self.assertIn(rc, (1, 2))
        self.assertEqual(out["errors"], ["lone_surrogate_string"])
        data = valid_snapshot()
        data["workers"] = [{"role": role, "state": "\ud800"}
                           for role in validator.WORKER_ROLES]
        rc, out = self.run_cli(json.dumps(data))
        self.assertEqual(rc, 1)
        self.assertEqual(out["errors"], ["lone_surrogate_string"])
        self.assertFalse(out["ok"])

    def test_cli_max_age_huge_exit_two_stale_not_disabled(self):
        data = valid_snapshot()
        data["updated_at"] = "2020-01-01T00:00:00+07:00"
        for bad in ("1e308", "43201", "1e999"):
            rc, out = self.run_cli(json.dumps(data),
                                   extra=(f"--max-age-minutes={bad}",))
            self.assertEqual(rc, 2, bad)
            self.assertEqual(out["errors"],
                             ["max_age_minutes_invalid"], bad)
        rc, out = self.run_cli(json.dumps(data),
                               extra=("--max-age-minutes=43200",))
        self.assertEqual(rc, 1)
        self.assertTrue(out["stale"])

    def test_cli_schema_version_float_exit_one(self):
        data = valid_snapshot()
        data["schema_version"] = 1.0
        rc, out = self.run_cli(json.dumps(data))
        self.assertEqual(rc, 1)
        self.assertTrue(any(e.startswith("schema_version_invalid")
                            for e in out["errors"]))


if __name__ == "__main__":
    unittest.main()
