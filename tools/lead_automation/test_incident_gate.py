#!/usr/bin/env python3
"""Fault-injection tests for incident_gate (Issue #141).

Event presentation-incident-completeness-gate-20261225-1606:
positive record passes; removing each required field, advisory
enforcement, premature closure, unknown-without-measurement-plan
and stale open records are all rejected.
"""
import copy
import datetime as dt
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import incident_gate as gate  # noqa: E402

NOW = dt.datetime.fromisoformat("2026-12-25T16:45:00+07:00")


def base_record():
    record = gate.positive_record()
    record["root_cause"] = "verdict run ended without a trace"
    record.pop("root_cause_unknown", None)
    return record


class IncidentGateTest(unittest.TestCase):
    def test_positive_record_passes(self):
        verdict = gate.validate_record(base_record(), now=NOW)
        self.assertTrue(verdict["ok"], verdict)

    def test_unknown_with_measurement_plan_passes(self):
        verdict = gate.validate_record(gate.positive_record(), now=NOW)
        self.assertTrue(verdict["ok"], verdict)

    def test_missing_each_required_field_rejected(self):
        for field in gate.NEGATIVE_MUTATIONS:
            with self.subTest(field=field):
                record = base_record()
                record.pop(field, None)
                verdict = gate.validate_record(record, now=NOW)
                self.assertFalse(verdict["ok"], (field, verdict))
                self.assertTrue(
                    any(field in error for error in verdict["errors"]),
                    (field, verdict))

    def test_empty_string_field_rejected(self):
        record = base_record()
        record["owner"] = "  "
        self.assertFalse(gate.validate_record(record, now=NOW)["ok"])

    def test_unknown_without_measurement_plan_rejected(self):
        record = gate.positive_record()
        record.pop("measurement_plan")
        verdict = gate.validate_record(record, now=NOW)
        self.assertFalse(verdict["ok"])
        self.assertTrue(any("measurement_plan" in e
                            for e in verdict["errors"]))

    def test_unknown_without_measurement_deadline_rejected(self):
        record = gate.positive_record()
        record.pop("measurement_deadline")
        self.assertFalse(gate.validate_record(record, now=NOW)["ok"])

    def test_advisory_enforcement_rejected(self):
        for value in ("prompt-only reminder", "advisory note in docs",
                      "be careful next time"):
            with self.subTest(value=value):
                record = base_record()
                record["enforcement_point"] = value
                self.assertFalse(
                    gate.validate_record(record, now=NOW)["ok"])

    def test_advisory_enforcement_variants_rejected(self):
        # QA FAIL PR #212 (8062615650): disguised spellings passed
        # when markers matched only the canonical string.
        for value in ("prompt_only", "prompt  only", "docs_only",
                      "reminder_only", "documentation_only",
                      "PROMPT-ONLY", "Prompt_Only", "docs-only",
                      "reminder\tonly", "documentation--only",
                      "advisory_only", "CI prompt_only fallback"):
            with self.subTest(value=value):
                record = base_record()
                record["enforcement_point"] = value
                verdict = gate.validate_record(record, now=NOW)
                self.assertFalse(verdict["ok"], (value, verdict))
                self.assertTrue(
                    any("enforcement_point" in e
                        for e in verdict["errors"]), verdict)

    def test_concrete_enforcement_still_passes(self):
        record = base_record()
        record["enforcement_point"] = (
            "CI job incident-gate fails the PR; helper exits 2")
        self.assertTrue(gate.validate_record(record, now=NOW)["ok"])

    def test_huge_stale_threshold_rejected(self):
        record = base_record()
        record["stale_warning"]["threshold_hours"] = 10 ** 9
        verdict = gate.validate_record(record, now=NOW)
        self.assertFalse(verdict["ok"])
        self.assertTrue(any("threshold_hours" in e
                            for e in verdict["errors"]), verdict)

    def test_future_updated_at_rejected(self):
        record = base_record()
        record["updated_at"] = "2027-01-01T00:00:00+07:00"
        verdict = gate.validate_record(record, now=NOW)
        self.assertFalse(verdict["ok"])
        self.assertTrue(any("updated_at" in e
                            for e in verdict["errors"]), verdict)

    def test_fault_injection_subfields_required(self):
        for sub in ("scenario", "expected_result"):
            with self.subTest(sub=sub):
                record = base_record()
                record["fault_injection"].pop(sub)
                self.assertFalse(
                    gate.validate_record(record, now=NOW)["ok"])

    def test_premature_closure_rejected(self):
        record = base_record()
        record["status"] = "closed"
        verdict = gate.validate_record(record, now=NOW)
        self.assertFalse(verdict["ok"])
        for field in ("qa_verdict", "merge_evidence", "sync_evidence"):
            self.assertTrue(any(field in e for e in verdict["errors"]),
                            verdict)

    def test_closure_with_evidence_passes(self):
        record = base_record()
        record.update({
            "status": "closed",
            "qa_verdict": "pass",
            "merge_evidence": "merge commit abc1234",
            "sync_evidence": "docs/INCIDENT_GATE.md in same PR",
        })
        verdict = gate.validate_record(record, now=NOW)
        self.assertTrue(verdict["ok"], verdict)

    def test_stale_open_record_rejected(self):
        record = base_record()
        record["updated_at"] = "2026-12-25T08:00:00+07:00"
        verdict = gate.validate_record(record, now=NOW)
        self.assertFalse(verdict["ok"])
        self.assertTrue(any("stale" in e for e in verdict["errors"]))

    def test_open_record_past_deadline_rejected(self):
        record = base_record()
        record["deadline"] = "2026-12-25T16:00:00+07:00"
        self.assertFalse(gate.validate_record(record, now=NOW)["ok"])

    def test_naive_datetime_rejected(self):
        record = base_record()
        record["deadline"] = "2026-12-25T20:00:00"
        self.assertFalse(gate.validate_record(record, now=NOW)["ok"])

    def test_dry_run_matrix(self):
        results = gate.dry_run(now=NOW)
        self.assertTrue(results["ok"], results)
        self.assertTrue(results["positive"]["ok"])
        for name, verdict in results["negatives"].items():
            self.assertFalse(verdict["ok"], name)

    def test_cli_check_exit_codes(self):
        script = pathlib.Path(__file__).with_name("incident_gate.py")
        with tempfile.TemporaryDirectory() as tmp:
            good = pathlib.Path(tmp) / "good.json"
            good.write_text(json.dumps(base_record()), encoding="utf-8")
            bad_record = base_record()
            bad_record.pop("owner")
            bad = pathlib.Path(tmp) / "bad.json"
            bad.write_text(json.dumps(bad_record), encoding="utf-8")
            now = NOW.isoformat()
            ok_run = subprocess.run(
                [sys.executable, str(script), "--now", now,
                 "check", str(good)],
                capture_output=True, text=True)
            self.assertEqual(ok_run.returncode, 0, ok_run.stdout)
            bad_run = subprocess.run(
                [sys.executable, str(script), "--now", now,
                 "check", str(bad)],
                capture_output=True, text=True)
            self.assertEqual(bad_run.returncode, 2, bad_run.stdout)
            dry = subprocess.run(
                [sys.executable, str(script), "--dry-run"],
                capture_output=True, text=True)
            self.assertEqual(dry.returncode, 0, dry.stdout)


if __name__ == "__main__":
    unittest.main()
