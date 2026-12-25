"""Fault-injection tests for the incident gate wiring (WST-7).

Run: python3 -m unittest tools.incident_gate.test_validate -v
"""
import copy
import datetime as dt
import json
import pathlib
import tempfile
import unittest

from tools.incident_gate.validate import (
    check_changed_files,
    check_pr_body,
    check_records,
    complete_closed_record,
    declares_closure,
    dry_run,
    validate_wired_record,
)

NOW = dt.datetime.fromisoformat("2026-12-25T17:45:00+07:00")


def body(record=None, line="Incident example: fixed"):
    text = line + "\n"
    if record is not None:
        text += "\n```incident-record\n" + json.dumps(record) + "\n```\n"
    return text


class ClaimDetectionTest(unittest.TestCase):
    def test_claim_variants_detected(self):
        for text in ("Incident example: fixed",
                     "INCIDENT_FIXED",
                     "incident  closed",
                     "Decision: resolved",
                     "Đã sửa xong sự cố pickup",
                     "quyet dinh da dong"):
            self.assertTrue(declares_closure(text), text)

    def test_candidate_and_discussion_not_claims(self):
        for text in ("Fix candidate; awaiting QA verdict",
                     "Incident gate wiring, not fixed yet",
                     "Chưa sửa sự cố, chờ QA",
                     "Incident gate: reject incomplete closure claims",
                     "Incidental cleanup, completed",
                     "This PR adds a validator."):
            self.assertFalse(declares_closure(text), text)


class PrBodyGateTest(unittest.TestCase):
    def test_complete_closed_record_accepted(self):
        verdict = check_pr_body(body(complete_closed_record()), now=NOW)
        self.assertTrue(verdict["ok"], verdict)

    def test_claim_without_record_rejected(self):
        self.assertFalse(check_pr_body(body(), now=NOW)["ok"])

    def test_claim_with_open_record_rejected(self):
        record = complete_closed_record()
        record["status"] = "open"
        self.assertFalse(check_pr_body(body(record), now=NOW)["ok"])

    def test_missing_fields_rejected(self):
        for field in ("owner", "failure_stage", "enforcement_point",
                      "fault_injection", "deadline", "evidence",
                      "qa_gate", "merge_gate", "sync_gate",
                      "qa_verdict", "merge_evidence", "sync_evidence"):
            record = complete_closed_record()
            record.pop(field, None)
            verdict = check_pr_body(body(record), now=NOW)
            self.assertFalse(verdict["ok"], field)
            self.assertTrue(
                any(field in e for e in verdict["errors"]),
                (field, verdict))

    def test_root_cause_unknown_without_plan_rejected(self):
        record = complete_closed_record()
        record.pop("root_cause")
        record["root_cause_unknown"] = True
        self.assertFalse(check_pr_body(body(record), now=NOW)["ok"])

    def test_advisory_enforcement_variants_rejected(self):
        for variant in ("prompt_only", "PROMPT ONLY", "Prompt  Only",
                        "docs-only", "DOCS_ONLY", "reminder_only",
                        "Reminder   Only", "documentation only",
                        "team agreement to be careful"):
            record = complete_closed_record()
            record["enforcement_point"] = variant
            verdict = validate_wired_record(record, now=NOW)
            self.assertFalse(verdict["ok"], variant)

    def test_quoted_example_not_a_claim(self):
        text = "Negative case: `Incident pickup: fixed` exits 2.\n"
        self.assertTrue(check_pr_body(text, now=NOW)["ok"])

    def test_invalid_record_json_rejected(self):
        text = "Incident: fixed\n```incident-record\n{bad\n```\n"
        self.assertFalse(check_pr_body(text, now=NOW)["ok"])


class RecordsScanTest(unittest.TestCase):
    def test_empty_scan_reported_not_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            verdict = check_records(tmp, now=NOW)
            self.assertEqual(verdict["records_checked"], 0)
            self.assertTrue(verdict["missing_dirs"])
            strict = check_records(tmp, now=NOW, require_records=True)
            self.assertFalse(strict["ok"])

    def test_record_file_validated_and_deleted_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = pathlib.Path(tmp) / "tools/incident_gate/records"
            directory.mkdir(parents=True)
            good = directory / "example.json"
            good.write_text(json.dumps(complete_closed_record()))
            self.assertTrue(check_records(tmp, now=NOW)["ok"])
            changed = check_changed_files(
                ["tools/incident_gate/records/example.json",
                 "scripts/main.gd"], root=tmp, now=NOW)
            self.assertTrue(changed["ok"], changed)
            self.assertEqual(changed["records_checked"], 1)
            deleted = check_changed_files(
                ["tools/incident_gate/records/gone.json"],
                root=tmp, now=NOW)
            self.assertFalse(deleted["ok"])


class DryRunTest(unittest.TestCase):
    def test_fault_injection_matrix(self):
        results = dry_run(now=NOW)
        self.assertTrue(results["ok"], json.dumps(results, indent=1))
        self.assertGreaterEqual(len(results["negatives"]), 20)


if __name__ == "__main__":
    unittest.main()
