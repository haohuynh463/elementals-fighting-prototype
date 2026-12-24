#!/usr/bin/env python3
"""Fault-injection tests for run_lifecycle (Issue #141).

Run: python3 tools/lead_automation/test_run_lifecycle.py
Mock/pure only: no network, no GitHub writes.
"""
from __future__ import annotations

import copy
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_lifecycle as rl  # noqa: E402

BASE = datetime(2026, 12, 24, 19, 0, tzinfo=timezone.utc)


def rec(phase, offset=0, deadline_offset=300, evidence=None, **over):
    record = {
        "event_id": "content-run-lifecycle-trace-20261224-1855",
        "work_key": "content:p1:run-lifecycle-trace:v1",
        "role": "content",
        "run_id": "run-1",
        "fence": 1,
        "phase": phase,
        "timestamp": (BASE + timedelta(seconds=offset)).isoformat(),
        "wake_source": "hook-60s",
        "evidence": evidence if evidence is not None else {},
        "next_deadline": (BASE + timedelta(
            seconds=deadline_offset)).isoformat()
        if deadline_offset is not None else None,
    }
    record.update(over)
    return record


def codes(trace):
    return [e["code"] for e in rl.validate_trace(trace)["errors"]]


def at(offset):
    return BASE + timedelta(seconds=offset)


class ValidTraceTests(unittest.TestCase):
    def test_valid_done_completed_no_false_report(self):
        trace = [rec("assigned", 0), rec("wake", 5), rec("claim", 10, 900),
                 rec("heartbeat_progress", 100, 400,
                     {"progress": "module written", "tests": "12 pass"}),
                 rec("checkpoint", 150, 450, {"progress": "pr open"}),
                 rec("done", 200, None, {"pr": 190}),
                 rec("run_end", 205, None)]
        self.assertTrue(rl.validate_trace(trace)["valid"])
        result = rl.classify_trace(trace, now=at(9999))
        self.assertEqual(result["classification"], "completed")
        self.assertTrue(result["valid"])

    def test_valid_blocked_no_false_report(self):
        trace = [rec("wake", 0), rec("claim", 10, 900),
                 rec("blocked", 60, None, {"reason": "system gate"})]
        self.assertTrue(rl.validate_trace(trace)["valid"])
        self.assertEqual(rl.classify_trace(trace, now=at(9999))
                         ["classification"], "blocked")

    def test_blocked_then_run_end_still_blocked(self):
        trace = [rec("claim", 0, 900),
                 rec("blocked", 60, None, {"reason": "x"}),
                 rec("run_end", 65, None)]
        self.assertEqual(rl.classify_trace(trace)["classification"],
                         "blocked")

    def test_healthy_inside_lease(self):
        trace = [rec("claim", 0, 900),
                 rec("heartbeat_progress", 100, 400,
                     {"next_step": "open PR"})]
        result = rl.classify_trace(trace, now=at(399))
        self.assertEqual(result["classification"], "healthy_working")
        self.assertFalse(result["lease_expired"])

    def test_handoff_then_takeover_higher_fence_valid(self):
        trace = [rec("claim", 0, 900),
                 rec("checkpoint", 100, 400,
                     {"handoff": True, "progress": "branch pushed"}),
                 rec("wake", 120, 420, run_id="run-2", fence=2),
                 rec("claim", 130, 900, run_id="run-2", fence=2),
                 rec("done", 200, None, {"pr": 190},
                     run_id="run-2", fence=2)]
        self.assertTrue(rl.validate_trace(trace)["valid"],
                        rl.validate_trace(trace))
        self.assertEqual(rl.classify_trace(trace)["classification"],
                         "completed")

    def test_timestamp_regression_with_reason_valid(self):
        trace = [rec("claim", 100, 900),
                 rec("heartbeat_progress", 90, 390,
                     {"progress": "replay ingest",
                      "clock_skew_reason": "replay of buffered record"})]
        self.assertTrue(rl.validate_trace(trace)["valid"])


class SilenceClassificationTests(unittest.TestCase):
    def test_claim_only_silence_on_lease_expiry(self):
        trace = [rec("assigned", 0), rec("wake", 5), rec("claim", 10, 310)]
        result = rl.classify_trace(trace, now=at(311))
        self.assertEqual(result["classification"], "claim_only_silence")
        self.assertTrue(result["lease_expired"])

    def test_heartbeat_then_silence_on_lease_expiry(self):
        trace = [rec("claim", 0, 900),
                 rec("heartbeat_progress", 100, 400,
                     {"progress": "tests running"})]
        result = rl.classify_trace(trace, now=at(401))
        self.assertEqual(result["classification"],
                         "heartbeat_then_silence")

    def test_explicit_unknown_silence_after_claim(self):
        trace = [rec("claim", 0, 900), rec("unknown_silence", 400, 400)]
        self.assertEqual(rl.classify_trace(trace)["classification"],
                         "claim_only_silence")

    def test_explicit_unknown_silence_after_heartbeat(self):
        trace = [rec("claim", 0, 900),
                 rec("heartbeat_progress", 100, 400,
                     {"progress": "coding"}),
                 rec("unknown_silence", 500, 500)]
        self.assertEqual(rl.classify_trace(trace)["classification"],
                         "heartbeat_then_silence")

    def test_silence_without_claim_is_interrupted_unknown(self):
        trace = [rec("assigned", 0, 300)]
        self.assertEqual(rl.classify_trace(trace, now=at(301))
                         ["classification"], "interrupted_unknown")

    def test_interrupted_record(self):
        trace = [rec("claim", 0, 900), rec("interrupted", 50, 350)]
        self.assertEqual(rl.classify_trace(trace)["classification"],
                         "interrupted_unknown")


class FaultInjectionTests(unittest.TestCase):
    def test_claim_then_run_end_without_terminal(self):
        trace = [rec("claim", 0, 900), rec("run_end", 50, None)]
        self.assertIn("run_end_without_terminal", codes(trace))
        self.assertEqual(rl.classify_trace(trace)["classification"],
                         "run_ended_without_terminal")

    def test_heartbeat_then_run_end_without_terminal(self):
        trace = [rec("claim", 0, 900),
                 rec("heartbeat_progress", 100, 400,
                     {"progress": "coding"}),
                 rec("run_end", 150, None)]
        self.assertEqual(rl.classify_trace(trace)["classification"],
                         "run_ended_without_terminal")

    def test_run_end_after_handoff_is_not_fault(self):
        trace = [rec("claim", 0, 900),
                 rec("checkpoint", 100, 400,
                     {"handoff": True, "next_step": "takeover"}),
                 rec("run_end", 110, None)]
        self.assertNotIn("run_end_without_terminal", codes(trace))

    def test_duplicate_run_same_fence_rejected(self):
        trace = [rec("claim", 0, 900),
                 rec("claim", 10, 900, run_id="run-2")]
        self.assertIn("duplicate_run_same_fence", codes(trace))
        self.assertEqual(rl.classify_trace(trace)["classification"],
                         "interrupted_unknown")

    def test_duplicate_live_run_higher_fence_rejected(self):
        trace = [rec("claim", 0, 900),
                 rec("heartbeat_progress", 10, 310,
                     {"progress": "other"}, run_id="run-2", fence=2)]
        self.assertIn("duplicate_live_run", codes(trace))

    def test_stale_fence_rejected(self):
        trace = [rec("claim", 0, 900, fence=2),
                 rec("heartbeat_progress", 100, 400,
                     {"progress": "coding"}, fence=1)]
        self.assertIn("stale_fence", codes(trace))
        self.assertEqual(rl.classify_trace(trace)["classification"],
                         "interrupted_unknown")

    def test_fence_change_without_release_rejected(self):
        trace = [rec("claim", 0, 900, fence=1),
                 rec("heartbeat_progress", 100, 400,
                     {"progress": "coding"}, fence=2)]
        self.assertIn("fence_change_without_release", codes(trace))

    def test_timestamp_out_of_order_rejected(self):
        trace = [rec("claim", 100, 900),
                 rec("heartbeat_progress", 90, 390,
                     {"progress": "coding"})]
        self.assertIn("timestamp_regression", codes(trace))

    def test_empty_heartbeat_rejected_and_not_progress(self):
        trace = [rec("claim", 0, 900),
                 rec("heartbeat_progress", 100, 400, {})]
        self.assertIn("empty_heartbeat", codes(trace))
        # Empty heartbeat must not turn claim-only silence into
        # heartbeat-then-silence, and must not read as healthy.
        self.assertEqual(rl.classify_trace(trace, now=at(401))
                         ["classification"], "claim_only_silence")
        self.assertNotEqual(rl.classify_trace(trace, now=at(200))
                            ["classification"], "healthy_working")

    def test_heartbeat_lease_over_300s_rejected(self):
        trace = [rec("claim", 0, 900),
                 rec("heartbeat_progress", 100, 401,
                     {"progress": "coding"})]
        self.assertIn("heartbeat_lease_too_long", codes(trace))

    def test_heartbeat_lease_exactly_300s_ok(self):
        trace = [rec("claim", 0, 900),
                 rec("heartbeat_progress", 100, 400,
                     {"progress": "coding"})]
        self.assertTrue(rl.validate_trace(trace)["valid"])

    def test_missing_field_rejected(self):
        record = rec("claim", 0, 900)
        del record["fence"]
        self.assertIn("missing_field", codes([record]))

    def test_unknown_phase_rejected(self):
        self.assertIn("unknown_phase", codes([rec("sleeping", 0)]))

    def test_malformed_timestamp_rejected(self):
        trace = [rec("claim", 0, 900, timestamp="not-a-time")]
        self.assertIn("malformed_timestamp", codes(trace))
        naive = [rec("claim", 0, 900, timestamp="2026-12-24T19:00:00")]
        self.assertIn("malformed_timestamp", codes(naive))

    def test_malformed_trace_shapes(self):
        for bad in (None, [], "trace", [42], [{"phase": "claim"}]):
            result = rl.classify_trace(bad)
            self.assertEqual(result["classification"],
                             "interrupted_unknown", bad)
            self.assertFalse(result["valid"], bad)

    def test_identity_drift_rejected(self):
        trace = [rec("claim", 0, 900),
                 rec("done", 100, None, {}, event_id="other-event")]
        self.assertIn("identity_mismatch", codes(trace))
        self.assertNotEqual(rl.classify_trace(trace)["classification"],
                            "completed")

    def test_invalid_transition_heartbeat_before_claim(self):
        trace = [rec("wake", 0),
                 rec("heartbeat_progress", 10, 310,
                     {"progress": "coding"})]
        self.assertIn("invalid_transition", codes(trace))

    def test_invalid_transition_claim_after_done(self):
        trace = [rec("claim", 0, 900), rec("done", 100, None),
                 rec("claim", 110, 900)]
        self.assertIn("invalid_transition", codes(trace))
        self.assertNotEqual(rl.classify_trace(trace)["classification"],
                            "completed")

    def test_second_claim_same_run_rejected(self):
        trace = [rec("claim", 0, 900), rec("claim", 10, 900)]
        self.assertIn("invalid_transition", codes(trace))

    def test_deadline_before_timestamp_rejected(self):
        trace = [rec("claim", 100, 50)]
        self.assertIn("deadline_before_timestamp", codes(trace))

    def test_non_terminal_without_deadline_rejected(self):
        trace = [rec("claim", 0, None)]
        self.assertIn("missing_next_deadline", codes(trace))

    def test_bool_fence_rejected(self):
        trace = [rec("claim", 0, 900, fence=True)]
        self.assertIn("malformed_fence", codes(trace))

    def test_input_trace_not_mutated(self):
        trace = [rec("claim", 0, 900), rec("run_end", 50, None)]
        snapshot = copy.deepcopy(trace)
        rl.classify_trace(trace, now=at(9999))
        self.assertEqual(trace, snapshot)


if __name__ == "__main__":
    unittest.main(verbosity=2)
