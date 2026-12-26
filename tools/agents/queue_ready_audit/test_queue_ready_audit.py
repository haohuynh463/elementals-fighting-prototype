#!/usr/bin/env python3
"""Fault-injection tests for queue_ready_audit.py (Issue #141).

Covers acceptance A1-A5 of
``presentation-queue-ready-audit-20261226-1123``: strict fail-closed
schema, deterministic per-role classification, ready items that must
not count (wrong role, unresolved blocked_by, unknown status,
duplicate work_key, title/priority inference), stable one-line output,
and the real incident shape (Dev-Presentation idle, next-queue empty,
backlog only not_ready/blocked_by). Also covers QA FAIL G1/G2 on
PR #257: lone surrogates and control strings fail closed everywhere.
"""

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import queue_ready_audit as audit  # noqa: E402

SCRIPT = Path(__file__).resolve().parent / "queue_ready_audit.py"


def base_document():
    """All worker roles active, empty queue: a passing document."""
    return {
        "schema_version": 1,
        "roles": [
            {"role": role, "state": "assigned"} for role in audit.WORKER_ROLES
        ],
        "queue": [],
    }


def set_state(document, role, state):
    for entry in document["roles"]:
        if entry["role"] == role:
            entry["state"] = state
    return document


def run_cli(raw_bytes):
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "-"],
        input=raw_bytes,
        capture_output=True,
    )
    return proc


class ClassificationTests(unittest.TestCase):
    def test_active_roles_no_idle_alert(self):
        code, out = audit.audit(base_document())
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "pass")
        self.assertEqual(out["alerts"], [])
        for role in audit.WORKER_ROLES:
            self.assertEqual(out["classifications"][role], "active")

    def test_every_active_state_never_alerts(self):
        for state in (
            "assigned",
            "claimed",
            "working",
            "blocked",
            "needs-help",
            "pickup-late",
            "long-running",
        ):
            doc = set_state(base_document(), "Dev-Presentation", state)
            code, out = audit.audit(doc)
            self.assertEqual((code, out["status"]), (0, "pass"), state)

    def test_real_incident_idle_empty_queue_backlog_not_ready(self):
        # 2026-12-26 11:19-11:22+07: Dev-Presentation idle after DONE
        # fix PR #251, next-queue queue=[], backlog only
        # not_ready/blocked_by. This must alert, never pass silently.
        doc = set_state(base_document(), "Dev-Presentation", "idle")
        doc["queue"] = []
        doc["backlog"] = [
            {
                "work_key": "presentation:docs:refresh:v1",
                "role": "Dev-Presentation",
                "status": "not_ready",
                "blocked_by": ["qa:verdict:pr251"],
            },
            {
                "work_key": "presentation:hud:indicators:v1",
                "role": "Dev-Presentation",
                "status": "blocked_by_unresolved",
                "blocked_by": ["gameplay:fields:red-metal"],
            },
        ]
        code, out = audit.audit(doc)
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "alert")
        self.assertEqual(
            out["classifications"]["Dev-Presentation"], "idle_backlog_not_ready"
        )
        self.assertEqual(len(out["alerts"]), 1)
        alert = out["alerts"][0]
        self.assertEqual(alert["role"], "Dev-Presentation")
        self.assertEqual(alert["code"], "idle_backlog_not_ready")
        self.assertEqual(
            alert["work_keys"],
            ["presentation:docs:refresh:v1", "presentation:hud:indicators:v1"],
        )
        self.assertEqual(
            alert["blocked_by"],
            ["gameplay:fields:red-metal", "qa:verdict:pr251"],
        )
        self.assertEqual(
            out["counts"]["Dev-Presentation"],
            {"items": 2, "ready": 0, "not_ready": 2},
        )

    def test_idle_empty_queue_no_backlog_alerts(self):
        doc = set_state(base_document(), "QA", "idle")
        code, out = audit.audit(doc)
        self.assertEqual(code, 1)
        self.assertEqual(out["classifications"]["QA"], "idle_no_ready_queue")
        self.assertEqual(
            out["alerts"],
            [
                {
                    "role": "QA",
                    "code": "idle_no_ready_queue",
                    "work_keys": [],
                    "blocked_by": [],
                }
            ],
        )

    def test_idle_with_ready_item_is_ready_available(self):
        doc = set_state(base_document(), "Dev-Presentation", "idle")
        doc["queue"] = [
            {
                "work_key": "presentation:infra:queue-ready-audit:v1",
                "role": "Dev-Presentation",
                "status": "ready",
                "blocked_by": [],
            }
        ]
        code, out = audit.audit(doc)
        self.assertEqual((code, out["status"]), (0, "pass"))
        self.assertEqual(
            out["classifications"]["Dev-Presentation"], "ready_available"
        )

    def test_ready_item_wrong_role_does_not_count(self):
        doc = set_state(base_document(), "Dev-Presentation", "idle")
        doc["queue"] = [
            {
                "work_key": "platform:fix:pr256:v1",
                "role": "Dev-Platform",
                "status": "ready",
                "blocked_by": [],
            }
        ]
        code, out = audit.audit(doc)
        self.assertEqual(code, 1)
        self.assertEqual(
            out["classifications"]["Dev-Presentation"], "idle_no_ready_queue"
        )

    def test_ready_item_with_blocked_by_does_not_count(self):
        doc = set_state(base_document(), "Dev-Presentation", "idle")
        doc["queue"] = [
            {
                "work_key": "presentation:next:v1",
                "role": "Dev-Presentation",
                "status": "ready",
                "blocked_by": ["qa:verdict:pr251"],
            }
        ]
        code, out = audit.audit(doc)
        self.assertEqual(code, 1)
        self.assertEqual(
            out["classifications"]["Dev-Presentation"], "idle_backlog_not_ready"
        )
        self.assertEqual(out["alerts"][0]["blocked_by"], ["qa:verdict:pr251"])

    def test_unknown_status_never_counts_ready(self):
        doc = set_state(base_document(), "Dev-Presentation", "idle")
        doc["queue"] = [
            {
                "work_key": "presentation:next:v1",
                "role": "Dev-Presentation",
                "status": "READY",
                "blocked_by": [],
            }
        ]
        code, out = audit.audit(doc)
        self.assertEqual(code, 1)
        self.assertEqual(
            out["classifications"]["Dev-Presentation"], "idle_backlog_not_ready"
        )

    def test_title_and_priority_never_infer_ready(self):
        doc = set_state(base_document(), "Dev-Presentation", "idle")
        doc["queue"] = [
            {
                "work_key": "presentation:next:v1",
                "role": "Dev-Presentation",
                "status": "not_ready",
                "blocked_by": [],
                "title": "ready to start immediately",
                "priority": 1,
            }
        ]
        code, out = audit.audit(doc)
        self.assertEqual(code, 1)
        self.assertEqual(out["counts"]["Dev-Presentation"]["ready"], 0)

    def test_lead_production_present_no_alert(self):
        doc = base_document()
        doc["roles"].append({"role": "Lead", "state": "production"})
        code, out = audit.audit(doc)
        self.assertEqual((code, out["status"]), (0, "pass"))
        self.assertEqual(out["classifications"]["Lead"], "active")

    def test_multiple_idle_alerts_sorted_by_role(self):
        doc = base_document()
        set_state(doc, "QA", "idle")
        set_state(doc, "Dev-Gameplay", "idle")
        code, out = audit.audit(doc)
        self.assertEqual(code, 1)
        self.assertEqual(
            [alert["role"] for alert in out["alerts"]], ["Dev-Gameplay", "QA"]
        )

    def test_output_byte_for_byte_stable(self):
        doc = set_state(base_document(), "Dev-Presentation", "idle")
        doc["backlog"] = [
            {
                "work_key": "b:key",
                "role": "Dev-Presentation",
                "status": "blocked",
                "blocked_by": ["z", "a"],
            },
            {
                "work_key": "a:key",
                "role": "Dev-Presentation",
                "status": "not_ready",
            },
        ]
        first = audit.render(audit.audit(copy.deepcopy(doc))[1])
        second = audit.render(audit.audit(copy.deepcopy(doc))[1])
        self.assertEqual(first, second)
        self.assertNotIn("\n", first)


class FailClosedTests(unittest.TestCase):
    def assert_fail_closed(self, document):
        code, out = audit.audit(document)
        self.assertEqual(code, 2)
        self.assertEqual(out["status"], "fail_closed")
        self.assertTrue(out["errors"])
        return out

    def test_input_not_object(self):
        for bad in ([], "idle", 1, None, True):
            self.assert_fail_closed(bad)

    def test_missing_and_unknown_top_level_keys(self):
        doc = base_document()
        del doc["queue"]
        self.assert_fail_closed(doc)
        doc = base_document()
        doc["extra"] = {}
        self.assert_fail_closed(doc)

    def test_schema_version_strict(self):
        for bad in (0, 2, "1", True, 1.0, None):
            doc = base_document()
            doc["schema_version"] = bad
            self.assert_fail_closed(doc)

    def test_missing_role(self):
        doc = base_document()
        doc["roles"] = doc["roles"][:-1]
        out = self.assert_fail_closed(doc)
        self.assertTrue(any(e.startswith("missing_role:") for e in out["errors"]))

    def test_duplicate_role(self):
        doc = base_document()
        doc["roles"].append({"role": "QA", "state": "idle"})
        self.assert_fail_closed(doc)

    def test_unknown_and_case_mismatched_role(self):
        for bad_role in ("dev-presentation", "DEV-PRESENTATION", "Dev-UI", ""):
            doc = base_document()
            doc["roles"][1] = {"role": bad_role, "state": "idle"}
            self.assert_fail_closed(doc)

    def test_unknown_state(self):
        doc = set_state(base_document(), "QA", "sleeping")
        self.assert_fail_closed(doc)

    def test_role_entry_shape(self):
        doc = base_document()
        doc["roles"][0] = {"role": "Dev-Gameplay"}
        self.assert_fail_closed(doc)
        doc = base_document()
        doc["roles"] = {"Dev-Gameplay": "idle"}
        self.assert_fail_closed(doc)

    def test_queue_item_missing_fields(self):
        for item in (
            {"role": "QA", "status": "ready"},
            {"work_key": "qa:x", "status": "ready"},
            {"work_key": "qa:x", "role": "QA"},
            {"work_key": "", "role": "QA", "status": "ready"},
            {"work_key": "qa:x", "role": "qa", "status": "ready"},
            {"work_key": "qa:x", "role": "QA", "status": ""},
        ):
            doc = base_document()
            doc["queue"] = [item]
            self.assert_fail_closed(doc)

    def test_blocked_by_wrong_type(self):
        for blocked_by in ("qa:verdict", [1], [""], ["a", "a"], None, {"a": 1}):
            doc = base_document()
            doc["queue"] = [
                {
                    "work_key": "qa:x",
                    "role": "QA",
                    "status": "ready",
                    "blocked_by": blocked_by,
                }
            ]
            self.assert_fail_closed(doc)

    def test_duplicate_work_key_across_queue_and_backlog(self):
        doc = base_document()
        item = {"work_key": "qa:x", "role": "QA", "status": "ready"}
        doc["queue"] = [dict(item)]
        doc["backlog"] = [dict(item)]
        out = self.assert_fail_closed(doc)
        self.assertIn("duplicate_work_key:qa:x", out["errors"])

    def test_item_unknown_keys_and_bad_priority(self):
        doc = base_document()
        doc["queue"] = [
            {"work_key": "qa:x", "role": "QA", "status": "ready", "owner": "QA"}
        ]
        self.assert_fail_closed(doc)
        doc = base_document()
        doc["queue"] = [
            {"work_key": "qa:x", "role": "QA", "status": "ready", "priority": True}
        ]
        self.assert_fail_closed(doc)


class ParseAndCliTests(unittest.TestCase):
    def assert_cli_fail_closed(self, raw):
        proc = run_cli(raw)
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn(b"Traceback", proc.stderr)
        lines = proc.stdout.decode("utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)
        out = json.loads(lines[0])
        self.assertEqual(out["status"], "fail_closed")
        return out

    def test_corrupt_json(self):
        self.assert_cli_fail_closed(b"{not json")

    def test_non_utf8(self):
        self.assert_cli_fail_closed(b'{"schema_version": 1, "x": "\xff"}')

    def test_nan_and_inf(self):
        for raw in (b'{"schema_version": NaN}', b'{"schema_version": Infinity}',
                    b'{"schema_version": -Infinity}'):
            self.assert_cli_fail_closed(raw)

    def test_huge_int(self):
        self.assert_cli_fail_closed(b'{"schema_version": 123456789012345678901234567890}')

    def test_duplicate_json_key(self):
        self.assert_cli_fail_closed(
            b'{"schema_version": 1, "schema_version": 1, "roles": [], "queue": []}'
        )

    def test_empty_input(self):
        self.assert_cli_fail_closed(b"")

    def test_cli_pass_and_alert_exit_codes(self):
        proc = run_cli(json.dumps(base_document()).encode("utf-8"))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout)["status"], "pass")

        doc = set_state(base_document(), "Dev-Presentation", "idle")
        proc = run_cli(json.dumps(doc).encode("utf-8"))
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["status"], "alert")

    def test_cli_file_input_and_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "snapshot.json"
            path.write_text(json.dumps(base_document()), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), str(path)], capture_output=True
            )
            self.assertEqual(proc.returncode, 0)
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), str(Path(tmp) / "missing.json")],
                capture_output=True,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertNotIn(b"Traceback", proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["status"], "fail_closed")

    def test_lone_surrogate_and_control_strings_fail_closed(self):
        # QA FAIL G1/G2 (PR #257 exact-head 39638f4): every schema
        # string/key position must exit 2, one ASCII-safe JSON line,
        # stderr empty of traceback, never a false pass/alert.
        bad_values = ["\ud800", "\udfff", "a\u0000\u001fb", "a\u007fb", "a\u0085b"]
        for bad in bad_values:
            mutations = []
            doc = set_state(base_document(), "Dev-Presentation", "idle")
            doc["queue"] = [{"work_key": bad, "role": "Dev-Presentation",
                             "status": "ready", "blocked_by": []}]
            mutations.append(doc)
            doc = set_state(base_document(), "Dev-Presentation", "idle")
            doc["backlog"] = [{"work_key": bad, "role": "Dev-Presentation",
                               "status": "not_ready", "blocked_by": []}]
            mutations.append(doc)
            doc = base_document()
            doc["queue"] = [{"work_key": "presentation:x", "role": "QA",
                             "status": "ready", "blocked_by": [bad]}]
            mutations.append(doc)
            doc = base_document()
            doc["queue"] = [{"work_key": "presentation:x", "role": "QA",
                             "status": bad, "blocked_by": []}]
            mutations.append(doc)
            doc = base_document()
            doc["queue"] = [{"work_key": "presentation:x", "role": "QA",
                             "status": "ready", "title": bad}]
            mutations.append(doc)
            doc = base_document()
            doc["roles"][0] = {"role": bad, "state": "idle"}
            mutations.append(doc)
            doc = base_document()
            doc["roles"][0] = {"role": "Dev-Gameplay", "state": bad}
            mutations.append(doc)
            doc = base_document()
            doc[bad] = {}
            mutations.append(doc)
            doc = base_document()
            doc["queue"] = [{"work_key": "presentation:x", "role": "QA",
                             "status": "ready", bad: 1}]
            mutations.append(doc)
            for mutated in mutations:
                code, out = audit.audit(copy.deepcopy(mutated))
                self.assertEqual((code, out["status"]), (2, "fail_closed"), bad)
                self.assertIn("invalid_string", out["errors"])
                audit.render(out).encode("ascii")

    def test_lone_surrogate_and_control_cli_raw_json(self):
        # Raw escapes exactly as QA sent them, incl. duplicate key.
        template = json.dumps(set_state(base_document(), "Dev-Presentation", "idle"))
        cases = [
            template.replace('"queue": []',
                             '"queue": [{"work_key": "\\ud800", "role": "Dev-Presentation", "status": "ready"}]'),
            template.replace('"queue": []',
                             '"queue": [{"work_key": "a\\u0000\\u001fb", "role": "Dev-Presentation", "status": "ready"}]'),
            template.replace('"queue": []',
                             '"queue": [{"work_key": "x", "role": "QA", "status": "ready", "title": "\\ud800"}]'),
            '{"schema_version": 1, "\\ud800": 1, "\\ud800": 2, "roles": [], "queue": []}',
            '{"schema_version": 1, "\\ud800": 1, "roles": [], "queue": []}',
        ]
        for raw in cases:
            out = self.assert_cli_fail_closed(raw.encode("ascii"))
            self.assertIn("invalid_string", out["errors"])

    def test_valid_unicode_still_passes_ascii_safe(self):
        doc = set_state(base_document(), "Dev-Presentation", "idle")
        doc["queue"] = [{"work_key": "presentation:tiếng-việt:v1",
                         "role": "Dev-Presentation", "status": "ready",
                         "title": "Việc sẵn sàng ✓"}]
        code, out = audit.audit(doc)
        self.assertEqual((code, out["status"]), (0, "pass"))
        audit.render(out).encode("ascii")


if __name__ == "__main__":
    unittest.main()
