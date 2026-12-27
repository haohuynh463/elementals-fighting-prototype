#!/usr/bin/env python3
"""Fault-injection tests for the STATUS snapshot validator (Issue #141)."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import status_snapshot_validator as v

NOW = datetime(2026, 12, 26, 9, 5, tzinfo=timezone(timedelta(hours=7)))

VALID = """updated: 2026-12-26T09:01:50+07:00
main: ebe2e3b
open_PRS: 9
mode: production-after-trial-20
agent-status: seq=1177 g=141 p=141 t=141 q=141 c=141 f=0 l=0

Dev-Gameplay: state:assigned; assigned:#141; event_id:gameplay-x-20261226-0900; checkpoint:2026-12-26T12:00+07:00; deadline:2026-12-26T16:00+07:00; work_key:gameplay:infra:x:v1
Dev-Presentation: state:assigned; assigned:#141; event_id:presentation-y-20261226-0852; checkpoint:2026-12-26T12:00+07:00; deadline:2026-12-26T16:00+07:00; work_key:presentation:infra:y:v1
Dev-Platform: state:working; assigned:#141; event_id:platform-z-20261226-0900; checkpoint:2026-12-26T12:00+07:00; deadline:2026-12-26T16:00+07:00; work_key:platform:fix:z:v1
QA: state:assigned; assigned:#141; event_id:qa-w-20261226-0900; checkpoint:2026-12-26T11:00+07:00; deadline:2026-12-26T13:00+07:00; work_key:qa:verdict:w:v1
Character/Content: state:idle; assigned:none; event_id:none; work_key:none
Flex: state:idle; assigned:none; event_id:none; work_key:none
Lead: state:production; last:lead-0900; next:watch-queue

## Contract
- body text is not part of the snapshot header
Dev-Gameplay: state:idle
"""


def codes(text, **kwargs):
    kwargs.setdefault("now", NOW)
    errors, _ = v.validate(text, **kwargs)
    return [e["code"] for e in errors]


class StatusSnapshotValidatorTest(unittest.TestCase):
    def test_valid_snapshot_passes(self):
        errors, summary = v.validate(
            VALID, expected_seq=1177, max_age_seconds=3600, now=NOW
        )
        self.assertEqual(errors, [])
        self.assertEqual(summary["seq"], 1177)
        self.assertEqual(summary["open_prs"], 9)
        self.assertEqual(len(summary["roles"]), 6)

    def test_flex_absent_legacy_snapshot_passes(self):
        text = VALID.replace(
            "Flex: state:idle; assigned:none; event_id:none; "
            "work_key:none\n", "")
        errors, summary = v.validate(text, now=NOW)
        self.assertEqual(errors, [])
        self.assertEqual(len(summary["roles"]), 5)

    def test_flex_assigned_and_duplicate(self):
        text = VALID.replace(
            "Flex: state:idle; assigned:none; event_id:none; "
            "work_key:none",
            "Flex: state:assigned; assigned:#259; "
            "event_id:flex-x-20261227-1300; "
            "checkpoint:2026-12-27T15:00+07:00; "
            "deadline:2026-12-27T17:00+07:00; work_key:flex:infra:x:v1")
        errors, summary = v.validate(text, now=NOW)
        self.assertEqual(errors, [])
        self.assertEqual(summary["roles"]["Flex"]["state"], "assigned")
        dup = text.replace("Lead:", "Flex: state:idle; assigned:none\nLead:")
        self.assertIn("duplicate_role", codes(dup))

    def test_missing_role_fails(self):
        text = VALID.replace("QA: state:assigned", "QA-removed: state:assigned")
        self.assertIn("missing_role", codes(text))

    def test_duplicate_role_fails(self):
        text = VALID.replace(
            "Lead:", "QA: state:idle; assigned:none\nLead:"
        )
        self.assertIn("duplicate_role", codes(text))

    def test_lead_as_worker_fails(self):
        text = VALID.replace(
            "Lead: state:production; last:lead-0900; next:watch-queue",
            "Lead: state:assigned; assigned:#141; event_id:lead-x; "
            "work_key:lead:x:v1; checkpoint:2026-12-26T12:00+07:00; "
            "deadline:2026-12-26T16:00+07:00",
        )
        self.assertIn("lead_as_worker", codes(text))

    def test_duplicate_event_id_fails(self):
        text = VALID.replace("qa-w-20261226-0900", "gameplay-x-20261226-0900")
        self.assertIn("duplicate_event_id", codes(text))

    def test_seq_regressed_fails(self):
        self.assertIn("seq_regressed", codes(VALID, expected_seq=1178))
        self.assertNotIn("seq_regressed", codes(VALID, expected_seq=1177))

    def test_seq_missing_or_zero_fails(self):
        self.assertIn("missing_seq", codes(VALID.replace("seq=1177", "seq=")))
        self.assertIn("invalid_seq", codes(VALID.replace("seq=1177", "seq=0")))

    def test_updated_stale_naive_future_fail(self):
        self.assertIn("updated_stale", codes(VALID, max_age_seconds=60))
        naive = VALID.replace(
            "updated: 2026-12-26T09:01:50+07:00", "updated: 2026-12-26T09:01:50"
        )
        self.assertIn("invalid_updated", codes(naive))
        future = VALID.replace(
            "updated: 2026-12-26T09:01:50+07:00",
            "updated: 2026-12-26T10:01:50+07:00",
        )
        self.assertIn("updated_in_future", codes(future))

    def test_assigned_missing_event_or_work_key_fails(self):
        no_event = VALID.replace("event_id:presentation-y-20261226-0852; ", "")
        self.assertIn("assigned_missing_event_id", codes(no_event))
        no_key = VALID.replace("work_key:presentation:infra:y:v1", "work_key:none")
        self.assertIn("assigned_missing_work_key", codes(no_key))
        no_issue = VALID.replace(
            "Dev-Presentation: state:assigned; assigned:#141",
            "Dev-Presentation: state:assigned; assigned:none",
        )
        self.assertIn("assigned_missing_issue", codes(no_issue))

    def test_idle_with_active_event_fails(self):
        text = VALID.replace(
            "Character/Content: state:idle; assigned:none; event_id:none; work_key:none",
            "Character/Content: state:idle; assigned:#141; "
            "event_id:content-old; work_key:content:old:v1",
        )
        found = codes(text)
        self.assertIn("inactive_role_with_active_event_id", found)
        self.assertIn("inactive_role_with_active_assigned", found)

    def test_open_prs_wrong_type_fails(self):
        for bad in ("nine", "9.0", "-1", "true", ""):
            text = VALID.replace("open_PRS: 9", "open_PRS: " + bad)
            self.assertIn("invalid_open_prs", codes(text), bad)

    def test_main_and_checkpoint_deadline_fail(self):
        self.assertIn("invalid_main", codes(VALID.replace("main: ebe2e3b", "main: xyz")))
        swapped = VALID.replace(
            "checkpoint:2026-12-26T11:00+07:00; deadline:2026-12-26T13:00+07:00",
            "checkpoint:2026-12-26T14:00+07:00; deadline:2026-12-26T13:00+07:00",
        )
        self.assertIn("checkpoint_after_deadline", codes(swapped))
        naive_cp = VALID.replace(
            "checkpoint:2026-12-26T11:00+07:00", "checkpoint:2026-12-26T11:00"
        )
        self.assertIn("invalid_checkpoint", codes(naive_cp))

    def test_empty_and_corrupt_fail_closed(self):
        self.assertIn("empty_snapshot", codes(""))
        self.assertTrue(codes("not a status snapshot at all"))

    def test_cli_exit_codes_and_json(self):
        script = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "status_snapshot_validator.py",
        )
        with tempfile.NamedTemporaryFile(
            "w", suffix=".md", delete=False, encoding="utf-8"
        ) as handle:
            handle.write(VALID)
            path = handle.name
        try:
            ok = subprocess.run(
                [sys.executable, script, "--file", path,
                 "--expected-seq", "1177", "--max-age-seconds", "86400",
                 "--now", "2026-12-26T09:05:00+07:00"],
                capture_output=True, text=True,
            )
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            self.assertEqual(json.loads(ok.stdout)["status"], "pass")
            bad = subprocess.run(
                [sys.executable, script, "--file", path,
                 "--expected-seq", "9999",
                 "--now", "2026-12-26T09:05:00+07:00"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(bad.returncode, 0)
            report = json.loads(bad.stdout)
            self.assertEqual(report["status"], "fail_closed")
            self.assertIn(
                "seq_regressed", [e["code"] for e in report["errors"]]
            )
        finally:
            os.unlink(path)

    def test_seq_token_strict_fails(self):
        for bad in ("seq=1177.9", "seq=1177abc", "seq=1177 seq=1"):
            text = VALID.replace("seq=1177", bad)
            self.assertIn("invalid_seq", codes(text), bad)

    def test_unknown_and_lowercase_role_fail(self):
        unknown = VALID.replace(
            "Lead:",
            "Dev-Foo: state:assigned; assigned:#141; "
            "event_id:qa-w-20261226-0900; work_key:foo:x:v1\nLead:",
        )
        found = codes(unknown)
        self.assertIn("unknown_role", found)
        self.assertIn("duplicate_event_id", found)
        lower = VALID.replace(
            "Lead:",
            "qa: state:assigned; assigned:#999; event_id:other; "
            "work_key:qa:other:v1\nLead:",
        )
        self.assertIn("unknown_role", codes(lower))

    def test_huge_numbers_fail_closed(self):
        huge = "9" * 5000
        self.assertIn(
            "invalid_seq", codes(VALID.replace("seq=1177", "seq=" + huge))
        )
        self.assertIn(
            "invalid_open_prs",
            codes(VALID.replace("open_PRS: 9", "open_PRS: " + huge)),
        )

    def test_cli_non_utf8_and_huge_fail_closed_json(self):
        script = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "status_snapshot_validator.py",
        )
        cases = [
            b"\xff\xfe not utf-8",
            VALID.replace("seq=1177", "seq=" + "9" * 5000).encode(),
            VALID.replace("open_PRS: 9", "open_PRS: " + "9" * 5000).encode(),
        ]
        for raw in cases:
            with tempfile.NamedTemporaryFile(
                "wb", suffix=".md", delete=False
            ) as handle:
                handle.write(raw)
                path = handle.name
            try:
                run = subprocess.run(
                    [sys.executable, script, "--file", path,
                     "--now", "2026-12-26T09:05:00+07:00"],
                    capture_output=True, text=True,
                )
                self.assertNotEqual(run.returncode, 0)
                self.assertEqual(run.stderr, "")
                self.assertEqual(len(run.stdout.strip().splitlines()), 1)
                self.assertEqual(
                    json.loads(run.stdout)["status"], "fail_closed"
                )
            finally:
                os.unlink(path)


if __name__ == "__main__":
    unittest.main()
