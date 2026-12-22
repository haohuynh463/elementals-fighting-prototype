"""Fault-injection tests for DONE validator / process gate (P1-P6).

Replays the real 22-23/12/2026 incidents: DUPLICATE_NOTE 7959998173
before DONE 7960208558 declaring duplicate_attempts=0 (correct: 1,
source cron), CORRECTION 7960302743 not closing the incident,
duplicate PR #160/#161, pickup latency 15m31s, QA code PASS with
process incident still open.
"""
import unittest

from tools.lead_automation import report_validator as rv


def ev(items, event_id="e1"):
    return rv.parse_evidence(items, event_id=event_id)


BASE = [
    {"id": 7960675474, "created_at_epoch": 0,
     "body": "[Lead] ASSIGN event_id: `e1`"},
    {"id": 7960977464, "created_at_epoch": 551,
     "body": "[Dev-Platform] CLAIM nhận Issue #141 "
             "event_id: `e1` LATE_PICKUP_REPORT: trễ 551s"},
]


def good_done(**over):
    done = {"duplicate_attempts": 0, "duplicate_sources": [],
            "acceptance_map": {"W1": "test_wiring", "P1": "this"},
            "overhead": {"latency_ms": 12.0, "requests": 3,
                         "token_proxy": 100},
            "late_pickup_report": True}
    done.update(over)
    return done


class TestP1DoneValidator(unittest.TestCase):
    def test_duplicate_note_before_done_declaring_zero_rejected(self):
        evidence = ev(BASE + [
            {"id": 7959998173, "created_at_epoch": 600,
             "body": "[Dev-Platform] DUPLICATE_NOTE event_id: `e1` "
                     "cron duplicate"},
            {"id": 7960208558, "created_at_epoch": 900,
             "body": "[Dev-Platform] DONE event_id: `e1` "
                     "duplicate_attempts: 0"},
        ])
        out = rv.validate_done(evidence, good_done())
        self.assertFalse(out["valid"])
        self.assertTrue(any("duplicate_attempts_mismatch" in e
                            for e in out["errors"]))
        self.assertEqual(out["computed"]["duplicate_attempts"], 1)
        self.assertEqual(out["computed"]["duplicate_sources"],
                         ["duplicate_note:7959998173"])

    def test_correct_duplicate_count_accepted(self):
        evidence = ev(BASE + [
            {"id": 3, "created_at_epoch": 600,
             "body": "[Dev-Platform] DUPLICATE_NOTE event_id: `e1`"},
        ])
        out = rv.validate_done(evidence, good_done(
            duplicate_attempts=1,
            duplicate_sources=["duplicate_note:3"]))
        self.assertTrue(out["valid"], out["errors"])

    def test_extra_claim_counts_as_duplicate(self):
        evidence = ev(BASE + [
            {"id": 9, "created_at_epoch": 700,
             "body": "[Dev-Platform] CLAIM nhận Issue #141 "
                     "event_id: `e1`"},
        ])
        computed = rv.compute_duplicates(evidence)
        self.assertEqual(computed["duplicate_attempts"], 1)
        self.assertEqual(computed["duplicate_sources"],
                         ["duplicate_claim:9"])

    def test_missing_late_pickup_report_rejected(self):
        evidence = ev([
            {"id": 1, "created_at_epoch": 0,
             "body": "[Lead] ASSIGN event_id: `e1`"},
            {"id": 2, "created_at_epoch": 931,
             "body": "[Dev-Platform] CLAIM nhận Issue #141 "
                     "event_id: `e1`"},
        ])
        out = rv.validate_done(
            evidence, good_done(late_pickup_report=False))
        self.assertFalse(out["valid"])
        self.assertTrue(any("missing_late_pickup_report" in e
                            for e in out["errors"]))
        self.assertEqual(out["pickup_latency_s"], 931)

    def test_fast_pickup_needs_no_late_report(self):
        evidence = ev([
            {"id": 1, "created_at_epoch": 0,
             "body": "[Lead] ASSIGN event_id: `e1`"},
            {"id": 2, "created_at_epoch": 30,
             "body": "[Dev-Platform] CLAIM nhận Issue #141 "
                     "event_id: `e1`"},
        ])
        out = rv.validate_done(
            evidence, good_done(late_pickup_report=False))
        self.assertTrue(out["valid"], out["errors"])

    def test_missing_acceptance_map_and_overhead_rejected(self):
        out = rv.validate_done(ev(BASE), good_done(
            acceptance_map={}, overhead={"latency_ms": 1}))
        self.assertFalse(out["valid"])
        self.assertIn("missing_acceptance_map", out["errors"])
        self.assertTrue(any("missing_overhead" in e
                            for e in out["errors"]))

    def test_other_event_evidence_excluded(self):
        evidence = ev(BASE + [
            {"id": 5, "created_at_epoch": 600,
             "body": "[Dev-Platform] DUPLICATE_NOTE "
                     "event_id: `other-event`"},
        ])
        self.assertEqual(
            rv.compute_duplicates(evidence)["duplicate_attempts"], 0)


class TestP2CorrectionDoesNotClose(unittest.TestCase):
    def incident_evidence(self):
        return ev(BASE + [
            {"id": 7959998173, "created_at_epoch": 600,
             "body": "[Dev-Platform] DUPLICATE_NOTE event_id: `e1`"},
            {"id": 7960208558, "created_at_epoch": 900,
             "body": "[Dev-Platform] DONE event_id: `e1` "
                     "duplicate_attempts: 0"},
            {"id": 7960302743, "created_at_epoch": 1000,
             "body": "[Dev-Platform] CORRECTION event_id: `e1` "
                     "duplicate_attempts correct is 1"},
        ])

    def test_correction_keeps_incident_open_pilot_fail(self):
        out = rv.process_verdict(self.incident_evidence(),
                                 code_verdict="PASS")
        self.assertEqual(out["code_verdict"], "PASS")
        self.assertEqual(out["process_verdict"], "FAIL")
        self.assertEqual(out["pilot_status"], "FAIL")
        self.assertFalse(out["reward_claimable"])
        self.assertFalse(out["correction_closes_incident"])
        kinds = {i["kind"] for i in out["incidents"]}
        self.assertIn("duplicate_ping_claim_pr", kinds)
        self.assertIn("done_wrong_duplicate_count", kinds)
        self.assertIn("late_pickup", kinds)
        for incident in out["incidents"]:
            self.assertEqual(incident["status"], "open")
            self.assertFalse(incident["closed_by_correction"])

    def test_clean_evidence_process_pass(self):
        evidence = ev([
            {"id": 1, "created_at_epoch": 0,
             "body": "[Lead] ASSIGN event_id: `e1`"},
            {"id": 2, "created_at_epoch": 30,
             "body": "[Dev-Platform] CLAIM nhận Issue #141 "
                     "event_id: `e1`"},
        ])
        out = rv.process_verdict(evidence, code_verdict="PASS")
        self.assertEqual(out["process_verdict"], "PASS")
        self.assertEqual(out["incidents"], [])

    def test_verdict_must_carry_both_axes(self):
        self.assertFalse(rv.validate_verdict(
            {"code_verdict": "PASS"})["valid"])
        self.assertTrue(rv.validate_verdict(
            {"code_verdict": "PASS",
             "process_verdict": "FAIL"})["valid"])


class TestP3DuplicatePr(unittest.TestCase):
    def test_two_prs_one_event_is_duplicate_incident(self):
        evidence = ev(BASE + [
            {"id": 10, "created_at_epoch": 800,
             "body": "[Dev-Platform] PR #161 event_id: `e1`"},
            {"id": 11, "created_at_epoch": 810,
             "body": "[Dev-Platform] PR #160 event_id: `e1`"},
        ])
        computed = rv.compute_duplicates(evidence)
        self.assertEqual(computed["pr_numbers"], [161, 160])
        self.assertEqual(computed["duplicate_attempts"], 1)
        out = rv.process_verdict(evidence, code_verdict="PASS")
        self.assertEqual(out["process_verdict"], "FAIL")

    def test_assign_mentioning_old_pr_not_duplicate(self):
        # Regression: wiring ASSIGN cites merged PR #161; the real
        # PR #162 for this event is canonical, not a duplicate.
        evidence = ev([
            {"id": 1, "created_at_epoch": 0,
             "body": "[Lead] ASSIGN event_id: `e1` merge PR #161"},
            {"id": 2, "created_at_epoch": 30,
             "body": "[Dev-Platform] CLAIM nhận Issue #141 "
                     "event_id: `e1`"},
            {"id": 3, "created_at_epoch": 100,
             "body": "[Dev-Platform] PR — event_id: `e1` "
                     "https://github.com/x/y/pull/162"},
        ])
        computed = rv.compute_duplicates(evidence)
        self.assertEqual(computed["pr_numbers"], [162])
        self.assertEqual(computed["duplicate_attempts"], 0)

    def test_pr_comment_mentioning_qa_pass_is_pr_not_verdict(self):
        # Regression from the real PR #162 report comment shape.
        evidence = ev([
            {"id": 1, "created_at_epoch": 0,
             "body": "[Lead] ASSIGN event_id: `e1` correction "
                     "không đủ, merge PR #161"},
            {"id": 2, "created_at_epoch": 30,
             "body": "[Dev-Platform] CLAIM nhận Issue #141 "
                     "event_id: `e1`"},
            {"id": 3, "created_at_epoch": 100,
             "body": "[Dev-Platform] PR — event_id: `e1` "
                     "https://github.com/x/y/pull/162 QA verdict "
                     "độc lập, Lead merge nếu PASS"},
        ])
        self.assertEqual([e["kind"] for e in evidence],
                         ["assign", "claim", "pr"])
        computed = rv.compute_duplicates(evidence)
        self.assertEqual(computed["canonical_pr"], 162)
        self.assertEqual(computed["duplicate_attempts"], 0)

    def test_first_line_markers_beat_body_mentions(self):
        evidence = ev([
            {"id": 1, "created_at_epoch": 0,
             "body": "[Lead] CONSOLIDATION event_id: `e1` "
                     "correction không đóng incident"},
            {"id": 2, "created_at_epoch": 10,
             "body": "[Lead] PING event_id: `e1` correction"},
            {"id": 3, "created_at_epoch": 20,
             "body": "[Dev-Platform] CHECKPOINT event_id: `e1` "
                     "QA verdict PASS correction"},
        ])
        self.assertEqual([e["kind"] for e in evidence],
                         ["consolidation", "ping", "checkpoint"])
        self.assertEqual(
            rv.compute_duplicates(evidence)["duplicate_attempts"], 0)

    def test_dry_run_replay_rejects_and_keeps_fail(self):
        out = rv.dry_run_replay()
        self.assertFalse(
            out["validate_done_declaring_0"]["valid"])
        self.assertEqual(out["process"]["process_verdict"], "FAIL")
        self.assertEqual(out["process"]["code_verdict"], "PASS")


class TestQaFailPr162F2ValidatorContent(unittest.TestCase):
    """F2: exact QA probe must be rejected."""

    def evidence_with_duplicate(self):
        return ev(BASE + [
            {"id": 3, "created_at_epoch": 600,
             "body": "[Dev-Platform] DUPLICATE_NOTE event_id: `e1`"},
        ])

    def test_bogus_duplicate_sources_rejected(self):
        out = rv.validate_done(
            self.evidence_with_duplicate(),
            good_done(duplicate_attempts=1,
                      duplicate_sources=["bogus:999"]))
        self.assertFalse(out["valid"])
        self.assertTrue(any("duplicate_sources_mismatch" in e
                            for e in out["errors"]))

    def test_unmeasured_token_proxy_rejected(self):
        out = rv.validate_done(
            self.evidence_with_duplicate(),
            good_done(duplicate_attempts=1,
                      duplicate_sources=["duplicate_note:3"],
                      overhead={"latency_ms": 1, "requests": 1,
                                "token_proxy": None}))
        self.assertFalse(out["valid"])
        self.assertTrue(any("overhead_unmeasured:token_proxy" in e
                            for e in out["errors"]))

    def test_exact_sources_and_measured_overhead_accepted(self):
        out = rv.validate_done(
            self.evidence_with_duplicate(),
            good_done(duplicate_attempts=1,
                      duplicate_sources=["duplicate_note:3"]))
        self.assertTrue(out["valid"], out["errors"])


if __name__ == "__main__":
    unittest.main()
