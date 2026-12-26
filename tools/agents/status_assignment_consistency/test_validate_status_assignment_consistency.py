#!/usr/bin/env python3
"""Fault-injection tests for the STATUS/assignment consistency validator."""

import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import validate_status_assignment_consistency as validator  # noqa: E402

MAIN = "4886102161533a7f2954374f52b3568efa13c3bc"


def role_entry(state="idle", event_id=None, work_key=None,
               checkpoint=None, deadline=None):
    return {"state": state, "event_id": event_id, "work_key": work_key,
            "checkpoint": checkpoint, "deadline": deadline}


def active_entry(event_id, work_key):
    return role_entry(
        "assigned", event_id, work_key,
        "2026-12-26T16:05:00+07:00", "2026-12-26T20:05:00+07:00")


def valid_snapshot():
    return {
        "status": {
            "seq": 1260,
            "main": "4886102",
            "open_prs": 15,
            "roles": {
                "Dev-Gameplay": active_entry(
                    "gameplay-fix-pr255-f1residual-20261226-1207",
                    "gameplay:fix:pr255:f1residual:v1"),
                "Dev-Presentation": active_entry(
                    "presentation-status-assignment-consistency-20261226-1305",
                    "presentation:infra:status-assignment-consistency:v1"),
                "Dev-Platform": active_entry(
                    "platform-fix-pr256-f2residual-20261226-1242",
                    "platform:fix:pr256:f2residual:v1"),
                "QA": active_entry(
                    "qa-verdict-pr240-0a77b179-20261226-1309",
                    "qa:verdict:pr240:v1"),
                "Character/Content": active_entry(
                    "content-design-sheet-5chars-production-20261226-0955",
                    "content:art:design-sheet-5chars-production:v1"),
            },
        },
        "assignments": [
            {"role": "Dev-Gameplay",
             "event_id": "gameplay-fix-pr255-f1residual-20261226-1207",
             "work_key": "gameplay:fix:pr255:f1residual:v1",
             "state": "assigned", "comment_id": 8085522189,
             "assigned_seq": 1250},
            {"role": "Dev-Presentation",
             "event_id":
                 "presentation-status-assignment-consistency-20261226-1305",
             "work_key": "presentation:infra:status-assignment-consistency:v1",
             "state": "assigned", "comment_id": 8086156620,
             "assigned_seq": 1260},
            {"role": "Dev-Platform",
             "event_id": "platform-fix-pr256-f2residual-20261226-1242",
             "work_key": "platform:fix:pr256:f2residual:v1",
             "state": "needs-help", "comment_id": 8085724306,
             "assigned_seq": 1252},
            {"role": "QA",
             "event_id": "qa-verdict-pr240-0a77b179-20261226-1309",
             "work_key": "qa:verdict:pr240:v1",
             "state": "assigned", "comment_id": 8086195204,
             "assigned_seq": 1260},
            {"role": "Character/Content",
             "event_id": "content-design-sheet-5chars-production-20261226-0955",
             "work_key": "content:art:design-sheet-5chars-production:v1",
             "state": "assigned", "comment_id": 8084000000,
             "assigned_seq": 1240},
            # Terminal history must not count as a second active assignment.
            {"role": "Dev-Presentation",
             "event_id": "presentation-queue-snapshot-builder-20261226-1215",
             "work_key": "presentation:infra:queue-snapshot-builder:v1",
             "state": "done", "comment_id": 8085336489,
             "assigned_seq": 1255, "terminal_seq": 1259},
        ],
        "observed": {"main": MAIN, "open_prs": 15},
    }


def codes(data):
    errors, _ = validator.validate(data)
    return [e["code"] for e in errors]


def run_cli(raw):
    proc = subprocess.run(
        [sys.executable,
         str(HERE / "validate_status_assignment_consistency.py")],
        input=raw, capture_output=True)
    lines = proc.stdout.decode("utf-8", "replace").strip().splitlines()
    assert len(lines) == 1, proc.stdout
    assert b"Traceback" not in proc.stderr, proc.stderr
    return proc.returncode, json.loads(lines[0])


class ValidTests(unittest.TestCase):
    def test_valid_five_roles_short_main_prefix(self):
        errors, summary = validator.validate(valid_snapshot())
        self.assertEqual(errors, [])
        self.assertEqual(summary["active_assignments"], 5)
        self.assertEqual(len(summary["roles"]), 5)

    def test_cli_valid_exit0_one_line_writes0(self):
        code, report = run_cli(json.dumps(valid_snapshot()).encode())
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["writes"], 0)

    def test_all_idle_no_assignments_valid(self):
        data = valid_snapshot()
        for role in data["status"]["roles"]:
            data["status"]["roles"][role] = role_entry()
        data["assignments"] = []
        self.assertEqual(codes(data), [])


class ConsistencyTests(unittest.TestCase):
    def test_presentation_assigned_but_status_idle_overwritten(self):
        data = valid_snapshot()
        data["status"]["roles"]["Dev-Presentation"] = role_entry("idle")
        self.assertIn("status_overwritten_or_stale", codes(data))

    def test_presentation_assigned_but_status_done_overwritten(self):
        data = valid_snapshot()
        data["status"]["roles"]["Dev-Presentation"] = role_entry("done")
        self.assertIn("status_overwritten_or_stale", codes(data))

    def test_status_event_replaced_by_old_event(self):
        data = valid_snapshot()
        entry = data["status"]["roles"]["Dev-Presentation"]
        entry["event_id"] = "presentation-queue-snapshot-builder-20261226-1215"
        entry["work_key"] = "presentation:infra:queue-snapshot-builder:v1"
        result = codes(data)
        self.assertIn("status_overwritten_or_stale", result)
        self.assertIn("status_active_without_assignment", result)

    def test_missing_role_with_active_assignment(self):
        data = valid_snapshot()
        del data["status"]["roles"]["QA"]
        result = codes(data)
        self.assertIn("missing_role", result)
        self.assertIn("status_overwritten_or_stale", result)

    def test_status_active_without_assignment(self):
        data = valid_snapshot()
        data["assignments"] = [
            a for a in data["assignments"] if a["role"] != "QA"]
        self.assertIn("status_active_without_assignment", codes(data))

    def test_same_event_active_two_roles(self):
        data = valid_snapshot()
        data["assignments"].append(
            {"role": "QA",
             "event_id":
                 "presentation-status-assignment-consistency-20261226-1305",
             "work_key": "presentation:infra:status-assignment-consistency:v1",
             "state": "assigned", "comment_id": 8086199999,
             "assigned_seq": 1260})
        result = codes(data)
        self.assertIn("duplicate_active_event", result)
        self.assertIn("duplicate_active_assignment", result)

    def test_same_role_two_active_assignments(self):
        data = valid_snapshot()
        extra = copy.deepcopy(data["assignments"][1])
        extra["event_id"] = "presentation-other-20261226-1400"
        extra["comment_id"] = 8086200000
        data["assignments"].append(extra)
        self.assertIn("duplicate_active_assignment", codes(data))

    def test_duplicate_active_work_key_two_roles(self):
        # QA fault-injection: STATUS matches each assignment, two roles,
        # two event_ids, one shared active work_key.
        data = valid_snapshot()
        shared = data["assignments"][1]["work_key"]
        data["assignments"][0]["work_key"] = shared
        data["status"]["roles"]["Dev-Gameplay"]["work_key"] = shared
        result = codes(data)
        self.assertIn("duplicate_active_work_key", result)
        self.assertNotIn("status_overwritten_or_stale", result)
        code, report = run_cli(json.dumps(data).encode())
        self.assertEqual(code, 2)
        self.assertIn("duplicate_active_work_key",
                      [e["code"] for e in report["errors"]])

    def test_terminal_same_work_key_then_active_retry_passes(self):
        data = valid_snapshot()
        # Terminal history reusing the now-active work_key is a legal retry.
        data["assignments"][-1]["work_key"] = \
            data["assignments"][1]["work_key"]
        self.assertEqual(codes(data), [])
        # Two terminal records sharing a work_key also pass.
        extra = copy.deepcopy(data["assignments"][-1])
        extra["event_id"] = "presentation-queue-snapshot-builder-retry"
        extra["comment_id"] = 8085339999
        data["assignments"].append(extra)
        self.assertEqual(codes(data), [])

    def test_terminal_seq_in_future_rejected_boundary_ok(self):
        data = valid_snapshot()
        data["assignments"][-1]["terminal_seq"] = 9999
        self.assertIn("status_seq_before_terminal_seq", codes(data))
        code, report = run_cli(json.dumps(data).encode())
        self.assertEqual(code, 2)
        self.assertIn("status_seq_before_terminal_seq",
                      [e["code"] for e in report["errors"]])
        # Boundary: terminal_seq == status.seq is consistent.
        data = valid_snapshot()
        data["assignments"][-1]["terminal_seq"] = data["status"]["seq"]
        self.assertEqual(codes(data), [])

    def test_assigned_seq_in_future_terminal_and_active(self):
        data = valid_snapshot()
        data["assignments"][-1]["assigned_seq"] = 1261
        data["assignments"][-1]["terminal_seq"] = 1261
        result = codes(data)
        self.assertIn("status_seq_before_assigned_seq", result)
        self.assertIn("status_seq_before_terminal_seq", result)
        data = valid_snapshot()
        data["assignments"][0]["assigned_seq"] = 1261
        self.assertIn("status_seq_before_assigned_seq", codes(data))
        # Boundary: assigned_seq == status.seq passes (fixture has two).

    def test_seq_regression_below_assigned_seq(self):
        data = valid_snapshot()
        data["status"]["seq"] = 1259
        self.assertIn("status_seq_before_assigned_seq", codes(data))

    def test_main_mismatch(self):
        data = valid_snapshot()
        data["observed"]["main"] = "0" * 40
        self.assertIn("main_mismatch", codes(data))

    def test_open_prs_mismatch(self):
        data = valid_snapshot()
        data["observed"]["open_prs"] = 14
        self.assertIn("open_prs_mismatch", codes(data))

    def test_deadline_not_after_checkpoint(self):
        for deadline in ("2026-12-26T16:05:00+07:00",
                         "2026-12-26T15:05:00+07:00"):
            data = valid_snapshot()
            data["status"]["roles"]["QA"]["deadline"] = deadline
            self.assertIn("deadline_not_after_checkpoint", codes(data))

    def test_invalid_checkpoint_format_and_naive(self):
        for bad in ("tomorrow", "2026-12-26T16:05:00", "", None):
            data = valid_snapshot()
            data["status"]["roles"]["QA"]["checkpoint"] = bad
            self.assertIn("invalid_checkpoint", codes(data), bad)


class FailClosedTests(unittest.TestCase):
    def test_corrupt_json(self):
        code, report = run_cli(b'{"status": ')
        self.assertEqual(code, 2)
        self.assertEqual(report["errors"][0]["code"], "invalid_json")
        self.assertEqual(report["writes"], 0)

    def test_duplicate_key(self):
        code, report = run_cli(b'{"status": {}, "status": {}}')
        self.assertEqual(code, 2)
        self.assertEqual(report["errors"][0]["code"], "duplicate_key")

    def test_nan_and_infinity(self):
        for raw in (b'{"x": NaN}', b'{"x": Infinity}', b'{"x": -Infinity}'):
            code, report = run_cli(raw)
            self.assertEqual(code, 2)
            self.assertEqual(report["errors"][0]["code"], "invalid_number")

    def test_deep_nesting(self):
        raw = ("[" * 200 + "]" * 200).encode()
        code, report = run_cli(raw)
        self.assertEqual(code, 2)
        self.assertEqual(report["errors"][0]["code"], "nesting_too_deep")

    def test_non_utf8_and_empty_and_huge_int(self):
        code, report = run_cli(b"\xff\xfe{}")
        self.assertEqual((code, report["errors"][0]["code"]),
                         (2, "invalid_encoding"))
        code, report = run_cli(b"  ")
        self.assertEqual((code, report["errors"][0]["code"]),
                         (2, "empty_input"))
        code, report = run_cli(b'{"x": 123456789012345678901234567890}')
        self.assertEqual((code, report["errors"][0]["code"]),
                         (2, "invalid_number"))

    def test_float_and_bool_numbers_rejected(self):
        data = valid_snapshot()
        data["status"]["seq"] = 1260.0
        self.assertIn("invalid_seq", codes(data))
        data = valid_snapshot()
        data["status"]["open_prs"] = True
        self.assertIn("invalid_open_prs", codes(data))
        code, report = run_cli(b'{"x": 1.5}')
        self.assertEqual((code, report["errors"][0]["code"]),
                         (2, "invalid_number"))

    def test_negative_and_zero_numbers(self):
        for mutate, expected in (
            (lambda d: d["status"].update(seq=0), "invalid_seq"),
            (lambda d: d["status"].update(seq=-1), "invalid_seq"),
            (lambda d: d["status"].update(open_prs=-1), "invalid_open_prs"),
            (lambda d: d["assignments"][0].update(comment_id=0),
             "invalid_comment_id"),
            (lambda d: d["assignments"][0].update(assigned_seq=-3),
             "invalid_assigned_seq"),
        ):
            data = valid_snapshot()
            mutate(data)
            self.assertIn(expected, codes(data))

    def test_unknown_role_and_state(self):
        data = valid_snapshot()
        data["status"]["roles"]["Dev-Foo"] = role_entry()
        self.assertIn("unknown_role", codes(data))
        data = valid_snapshot()
        data["status"]["roles"]["qa"] = data["status"]["roles"].pop("QA")
        self.assertIn("unknown_role", codes(data))
        data = valid_snapshot()
        data["assignments"][0]["state"] = "running"
        self.assertIn("unknown_state", codes(data))
        data = valid_snapshot()
        data["status"]["roles"]["QA"]["state"] = "ASSIGNED"
        self.assertIn("unknown_state", codes(data))

    def test_empty_and_control_format_strings(self):
        for bad in ("", " ", "event\u200bid", "event\x01id", " event-id"):
            data = valid_snapshot()
            data["assignments"][1]["event_id"] = bad
            self.assertIn("invalid_event_id", codes(data), repr(bad))

    def test_wrong_types_and_unknown_missing_fields(self):
        data = valid_snapshot()
        data["assignments"] = {}
        self.assertIn("invalid_type", codes(data))
        data = valid_snapshot()
        data["status"]["roles"] = []
        self.assertIn("invalid_type", codes(data))
        data = valid_snapshot()
        data["extra"] = 1
        self.assertIn("unknown_field", codes(data))
        data = valid_snapshot()
        del data["observed"]
        self.assertIn("missing_field", codes(data))
        self.assertIn("invalid_type", codes([1, 2, 3]))
        self.assertIn("invalid_type", codes("text"))

    def test_duplicate_comment_id_and_terminal_rules(self):
        data = valid_snapshot()
        data["assignments"][0]["comment_id"] = \
            data["assignments"][1]["comment_id"]
        self.assertIn("duplicate_comment_id", codes(data))
        data = valid_snapshot()
        data["assignments"][1]["terminal_seq"] = 1261
        self.assertIn("active_assignment_with_terminal_seq", codes(data))
        data = valid_snapshot()
        data["assignments"][-1]["terminal_seq"] = 1200
        self.assertIn("terminal_seq_before_assigned_seq", codes(data))

    def test_inactive_role_carrying_event(self):
        data = valid_snapshot()
        entry = data["status"]["roles"]["QA"]
        entry["state"] = "done"
        result = codes(data)
        self.assertIn("inactive_role_with_active_event_id", result)
        self.assertIn("status_overwritten_or_stale", result)

    def test_unhashable_role_and_state(self):
        for bad in ([], {}, ["assigned"]):
            data = valid_snapshot()
            data["assignments"][0]["state"] = bad
            self.assertIn("unknown_state", codes(data))
            data = valid_snapshot()
            data["assignments"][0]["role"] = bad
            self.assertIn("unknown_role", codes(data))
            data = valid_snapshot()
            data["status"]["roles"]["QA"]["state"] = bad
            self.assertIn("unknown_state", codes(data))

    def test_cli_preflight_surrogate_control_ascii_one_line(self):
        for raw in (b'{"x": "\\ud800"}', b'{"x": "a\\u0001b"}',
                    b'{"status": {"seq": 1, "seq": 2}}'):
            proc = subprocess.run(
                [sys.executable,
                 str(HERE / "validate_status_assignment_consistency.py")],
                input=raw, capture_output=True)
            self.assertEqual(proc.returncode, 2, raw)
            proc.stdout.decode("ascii")  # ASCII-safe one line
            self.assertEqual(len(proc.stdout.strip().splitlines()), 1)
            self.assertNotIn(b"Traceback", proc.stderr)
        # Non-ASCII detail (unknown role) still emits ASCII-safe JSON.
        data = valid_snapshot()
        data["status"]["roles"]["V\u00e0i-L\u1ea1"] = role_entry()
        proc = subprocess.run(
            [sys.executable,
             str(HERE / "validate_status_assignment_consistency.py")],
            input=json.dumps(data).encode(), capture_output=True)
        self.assertEqual(proc.returncode, 2)
        proc.stdout.decode("ascii")
        self.assertNotIn(b"Traceback", proc.stderr)

    def test_cli_unreadable_and_directory_path_fail_closed(self):
        for path in ("../no-such-snapshot-260.json", "."):
            proc = subprocess.run(
                [sys.executable,
                 str(HERE / "validate_status_assignment_consistency.py"),
                 "--file", path],
                capture_output=True, cwd=str(HERE))
            self.assertEqual(proc.returncode, 2, path)
            report = json.loads(proc.stdout.decode("ascii"))
            self.assertEqual(report["errors"][0]["code"],
                             "unreadable_input")
            self.assertEqual(report["writes"], 0)
            self.assertNotIn(b"Traceback", proc.stderr)

    def test_unknown_nested_field_and_wrong_type_seq(self):
        data = valid_snapshot()
        data["assignments"][0]["extra"] = 1
        self.assertIn("unknown_field", codes(data))
        data = valid_snapshot()
        data["assignments"][-1]["terminal_seq"] = "1259"
        self.assertIn("invalid_terminal_seq", codes(data))
        data = valid_snapshot()
        data["assignments"][0]["work_key"] = ["x"]
        self.assertIn("invalid_work_key", codes(data))

    def test_cli_invalid_exit2(self):
        data = valid_snapshot()
        data["status"]["roles"]["Dev-Presentation"] = role_entry("idle")
        code, report = run_cli(json.dumps(data).encode())
        self.assertEqual(code, 2)
        self.assertEqual(report["status"], "fail_closed")
        self.assertEqual(report["writes"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
