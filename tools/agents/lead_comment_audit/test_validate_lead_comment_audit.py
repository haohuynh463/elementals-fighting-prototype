#!/usr/bin/env python3
"""Fault-injection tests for validate_lead_comment_audit.py (Issue #259)."""

import copy
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import validate_lead_comment_audit as audit  # noqa: E402

SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "validate_lead_comment_audit.py",
)
EVENT = "presentation-lead-comment-duplicate-audit-20261226-1326"
WORK_KEY = "presentation:infra:lead-comment-duplicate-audit:v1"


def comment(cid, minute, role, kind, event_id=EVENT, work_key=WORK_KEY):
    item = {
        "id": cid,
        "created_at": "2026-12-26T13:%02d:00+07:00" % minute,
        "author_role": role,
        "kind": kind,
        "event_id": event_id,
    }
    if work_key is not None:
        item["work_key"] = work_key
    return item


def valid_snapshot():
    return {
        "comments": [
            comment(101, 25, "Lead", "assign"),
            comment(102, 26, "Dev-Presentation", "claim"),
            comment(103, 30, "Dev-Presentation", "heartbeat"),
            comment(104, 40, "Dev-Presentation", "done"),
            comment(105, 45, "Lead", "accept"),
        ]
    }


def codes(data):
    errors, _summary = audit.validate(data)
    return [e["code"] for e in errors]


def run_cli(raw):
    proc = subprocess.run(
        [sys.executable, SCRIPT],
        input=raw,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    lines = proc.stdout.decode("utf-8").strip().splitlines()
    assert len(lines) == 1, proc.stdout
    assert b"Traceback" not in proc.stderr, proc.stderr
    return proc.returncode, json.loads(lines[0])


class ValidTests(unittest.TestCase):
    def test_valid_full_lifecycle(self):
        self.assertEqual(codes(valid_snapshot()), [])

    def test_valid_ping_after_cooldown_and_verdict_accept(self):
        data = valid_snapshot()
        data["comments"] = [
            comment(101, 25, "Lead", "assign"),
            comment(102, 26, "Lead", "ping"),
            comment(103, 30, "Lead", "ping"),  # 240s >= 180s default
            comment(104, 31, "Dev-Presentation", "claim"),
            comment(105, 40, "Dev-Presentation", "done"),
            comment(106, 41, "QA", "verdict"),
            comment(107, 42, "Lead", "accept"),
        ]
        self.assertEqual(codes(data), [])

    def test_valid_custom_cooldown_zero_and_decision_without_assign(self):
        data = {
            "ping_cooldown_s": 0,
            "comments": [
                comment(101, 25, "Lead", "decision",
                        event_id="queued-future-work", work_key=None),
                comment(102, 26, "Lead", "assign"),
                comment(103, 26, "Lead", "ping"),
                comment(104, 26, "Lead", "ping"),
            ],
        }
        self.assertEqual(codes(data), [])

    def test_valid_reassign_same_work_key_after_done(self):
        data = valid_snapshot()
        data["comments"].append(
            comment(106, 50, "Lead", "assign", event_id="event-two")
        )
        self.assertEqual(codes(data), [])

    def test_valid_empty_comments(self):
        self.assertEqual(codes({"comments": []}), [])


class FlexRoleTests(unittest.TestCase):
    """QA FAIL 8169945683: Flex is a real worker on Issue #315."""

    def flex_snapshot(self, role="Flex"):
        return {"comments": [
            comment(101, 25, "Lead", "assign",
                    event_id="flex-event", work_key="flex:x:v1"),
            comment(102, 26, role, "claim",
                    event_id="flex-event", work_key="flex:x:v1"),
            comment(103, 30, role, "heartbeat",
                    event_id="flex-event", work_key="flex:x:v1"),
            comment(104, 40, role, "done",
                    event_id="flex-event", work_key="flex:x:v1"),
            comment(105, 45, "Lead", "accept",
                    event_id="flex-event", work_key="flex:x:v1"),
        ]}

    def test_valid_flex_lifecycle(self):
        self.assertEqual(codes(self.flex_snapshot()), [])

    def test_valid_flex_signature_alias(self):
        self.assertEqual(codes(self.flex_snapshot("Worker Đa Nhiệm")), [])

    def test_duplicate_flex_claim_still_fails(self):
        data = self.flex_snapshot()
        data["comments"].append(
            comment(106, 46, "Flex", "claim",
                    event_id="flex-event", work_key="flex:x:v1"))
        self.assertIn("duplicate_claim", codes(data))

    def test_flex_verdict_still_not_qa(self):
        data = self.flex_snapshot()
        data["comments"].insert(
            4, comment(105, 42, "Flex", "verdict",
                       event_id="flex-event", work_key="flex:x:v1"))
        data["comments"][-1]["id"] = 106
        self.assertIn("verdict_not_qa", codes(data))


class DuplicateTests(unittest.TestCase):
    def test_duplicate_accept_two_lead_runs(self):
        data = valid_snapshot()
        data["comments"].append(comment(106, 46, "Lead", "accept"))
        self.assertIn("duplicate_accept", codes(data))

    def test_duplicate_assign_claim_done(self):
        for kind, role in (
            ("assign", "Lead"),
            ("claim", "Dev-Presentation"),
            ("done", "Dev-Presentation"),
        ):
            data = valid_snapshot()
            data["comments"].append(comment(106, 46, role, kind))
            self.assertIn("duplicate_%s" % kind, codes(data), kind)

    def test_duplicate_assign_different_event_same_work_key_active(self):
        data = {
            "comments": [
                comment(101, 25, "Lead", "assign"),
                comment(102, 26, "Lead", "assign", event_id="event-two"),
            ]
        }
        self.assertIn("duplicate_active_work_key", codes(data))

    def test_ping_inside_cooldown(self):
        data = {
            "comments": [
                comment(101, 25, "Lead", "assign"),
                comment(102, 26, "Lead", "ping"),
                comment(103, 27, "Lead", "ping"),  # 60s < 180s
            ]
        }
        self.assertIn("ping_cooldown_violation", codes(data))

    def test_ping_inside_custom_cooldown(self):
        data = {
            "ping_cooldown_s": 600,
            "comments": [
                comment(101, 25, "Lead", "assign"),
                comment(102, 26, "Lead", "ping"),
                comment(103, 30, "Lead", "ping"),  # 240s < 600s
            ],
        }
        self.assertIn("ping_cooldown_violation", codes(data))

    def test_duplicate_comment_id(self):
        data = valid_snapshot()
        data["comments"][1]["id"] = 101
        self.assertIn("duplicate_comment_id", codes(data))

    def test_created_at_decreases_by_id(self):
        data = valid_snapshot()
        data["comments"][1]["created_at"] = "2026-12-26T13:20:00+07:00"
        self.assertIn("created_at_decreases_by_id", codes(data))


class OrderingTests(unittest.TestCase):
    def test_claim_done_accept_without_assign(self):
        for kind, role in (
            ("claim", "Dev-Presentation"),
            ("done", "Dev-Presentation"),
            ("accept", "Lead"),
            ("heartbeat", "Dev-Presentation"),
            ("blocked", "Dev-Presentation"),
            ("ping", "Lead"),
            ("verdict", "QA"),
        ):
            data = {"comments": [comment(101, 25, role, kind)]}
            self.assertIn("%s_without_assign" % kind, codes(data), kind)

    def test_done_without_claim(self):
        data = {
            "comments": [
                comment(101, 25, "Lead", "assign"),
                comment(102, 26, "Dev-Presentation", "done"),
            ]
        }
        self.assertIn("done_before_claim", codes(data))

    def test_accept_without_done_or_verdict(self):
        data = {
            "comments": [
                comment(101, 25, "Lead", "assign"),
                comment(102, 26, "Dev-Presentation", "claim"),
                comment(103, 27, "Lead", "accept"),
            ]
        }
        self.assertIn("accept_before_done_or_verdict", codes(data))

    def test_claim_before_assign(self):
        data = {
            "comments": [
                comment(101, 25, "Dev-Presentation", "claim"),
                comment(102, 26, "Lead", "assign"),
            ]
        }
        self.assertIn("claim_before_assign", codes(data))

    def test_verdict_not_qa(self):
        data = valid_snapshot()
        data["comments"].insert(4, comment(106, 41, "Lead", "verdict"))
        data["comments"][-1]["id"] = 107
        self.assertIn("verdict_not_qa", codes(data))

    def test_work_key_mismatch(self):
        data = valid_snapshot()
        data["comments"][1]["work_key"] = "presentation:infra:other:v1"
        self.assertIn("work_key_mismatch", codes(data))


class SchemaTests(unittest.TestCase):
    def test_unknown_role_and_kind(self):
        data = valid_snapshot()
        data["comments"][0]["author_role"] = "dev-presentation"
        data["comments"][1]["kind"] = "ack"
        result = codes(data)
        self.assertIn("unknown_role", result)
        self.assertIn("unknown_kind", result)

    def test_missing_and_unknown_fields(self):
        data = valid_snapshot()
        del data["comments"][0]["event_id"]
        data["comments"][1]["body"] = "text"
        data["extra"] = 1
        result = codes(data)
        self.assertIn("missing_field", result)
        self.assertIn("unknown_field", result)

    def test_bad_id_values(self):
        for bad in (True, 1.5, 0, -3, "101", None, [101]):
            data = valid_snapshot()
            data["comments"][0]["id"] = bad
            self.assertIn("invalid_id", codes(data), repr(bad))

    def test_bad_cooldown_values(self):
        for bad in (True, 1.5, -1, "180", None):
            data = valid_snapshot()
            data["ping_cooldown_s"] = bad
            self.assertIn(
                "invalid_ping_cooldown_s", codes(data), repr(bad)
            )

    def test_bad_timestamps(self):
        for bad in (
            "2026-12-26T13:25:00",          # no timezone
            "2026-12-26 13:25:00+07:00",    # no T
            "not-a-time",
            "",
            123,
            None,
        ):
            data = valid_snapshot()
            data["comments"][0]["created_at"] = bad
            self.assertIn("invalid_created_at", codes(data), repr(bad))

    def test_bad_event_and_work_key_strings(self):
        for field, bad in (
            ("event_id", ""),
            ("event_id", "has space"),
            ("event_id", "bad\u0007control"),
            ("event_id", "bad\u200bformat"),
            ("event_id", 42),
            ("work_key", ""),
            ("work_key", ["x"]),
        ):
            data = valid_snapshot()
            data["comments"][0][field] = bad
            self.assertIn("invalid_%s" % field, codes(data), (field, bad))

    def test_wrong_container_types(self):
        self.assertIn("invalid_type", codes([]))
        self.assertIn("invalid_type", codes({"comments": {}}))
        self.assertIn("invalid_type", codes({"comments": ["x"]}))
        self.assertIn("missing_field", codes({}))


class CliTests(unittest.TestCase):
    def test_cli_valid_exit0_one_line_writes0(self):
        code, report = run_cli(json.dumps(valid_snapshot()).encode())
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["writes"], 0)
        self.assertEqual(report["comments"], 5)
        self.assertEqual(report["events"], 1)

    def test_cli_corrupt_inputs_fail_closed(self):
        cases = [
            b"{not json",
            b'{"comments": [], "comments": []}',      # duplicate key
            b'{"comments": NaN}',
            b'{"ping_cooldown_s": Infinity, "comments": []}',
            b'{"comments": [{"id": 1.0}]}',           # float id
            b'{"comments": [{"id": 99999999999999999999999}]}',
            b"\xff\xfe{}",                            # non-UTF8
            b"",
            b"[" * 40 + b"]" * 40,                    # deep nesting
            json.dumps({"comments": "x"}).encode(),
        ]
        for raw in cases:
            code, report = run_cli(raw)
            self.assertEqual(code, 2, raw[:40])
            self.assertEqual(report["status"], "fail_closed", raw[:40])
            self.assertEqual(report["writes"], 0, raw[:40])
            self.assertTrue(report["errors"], raw[:40])

    def test_cli_duplicate_accept_exit2(self):
        data = valid_snapshot()
        data["comments"].append(comment(106, 46, "Lead", "accept"))
        code, report = run_cli(json.dumps(data).encode())
        self.assertEqual(code, 2)
        self.assertIn(
            "duplicate_accept", [e["code"] for e in report["errors"]]
        )

    def test_mutation_fuzz_never_raises(self):
        base = valid_snapshot()
        mutations = [None, True, 0, -1, 1.5, "", "x", [], {}, [[]]]
        checked = 0
        for index in range(len(base["comments"])):
            for field in list(base["comments"][index]):
                for value in mutations:
                    data = copy.deepcopy(base)
                    data["comments"][index][field] = value
                    errors, _summary = audit.validate(data)
                    self.assertIsInstance(errors, list)
                    checked += 1
        self.assertGreaterEqual(checked, 300)


if __name__ == "__main__":
    unittest.main()
