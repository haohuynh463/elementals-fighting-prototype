"""Fault-injection tests for lifecycle classification (Issue #141).

Each test injects one failure mode named in Lead ASSIGN 8061818328 and
asserts the watchdog classification names the right segment + action:
worker stops after CLAIM, ping does not wake, empty heartbeat, late
trace, duplicate, STATUS stale, plus ended-without-terminal,
missing lifecycle fields, and the healthy paths.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lifecycle import (TraceEvent, classify, incident_for,
                       segment_latencies, validate_event)

T0 = "2026-12-25T16:00:00+07:00"
CLAIM_FIELDS = {"target_files": ["tools/agent_observability/lifecycle.py"],
                "ttl_deadline": "2026-12-25T20:00:00+07:00",
                "current_step": "code",
                "next_checkpoint_at": "2026-12-25T17:30:00+07:00"}
BEAT = {"progress": "p1", "target_files": ["x.py"], "current_step": "code",
        "evidence": "ci", "next_step": "pr",
        "next_checkpoint_at": "2026-12-25T17:30:00+07:00",
        "blocker": "none"}


def ev(stage, at, fields=None, event_id="e1", ingested_at=None):
    return TraceEvent(stage, at, event_id, fields or {}, ingested_at)


class FaultInjection(unittest.TestCase):
    def test_worker_stops_after_claim(self):
        trace = [ev("assign", T0), ev("signal", "2026-12-25T16:00:05+07:00"),
                 ev("run_start", "2026-12-25T16:00:30+07:00"),
                 ev("claim", "2026-12-25T16:01:00+07:00", CLAIM_FIELDS)]
        c = classify(trace, "2026-12-25T16:20:00+07:00")
        self.assertEqual(c["classification"], "stalled_after_claim")
        self.assertEqual(c["segment"], "claim->progress")
        self.assertIn(c["action"], ("resume", "escalate"))
        self.assertIsNotNone(incident_for(c, "e1"))

    def test_ping_does_not_wake(self):
        trace = [ev("assign", T0), ev("signal", "2026-12-25T16:00:05+07:00"),
                 ev("hook_poll", "2026-12-25T16:01:00+07:00")]
        c = classify(trace, "2026-12-25T16:10:00+07:00")
        self.assertEqual(c["classification"], "ping_no_wake")
        self.assertTrue(c["evidence"]["signal"])

    def test_no_signal_at_all_is_no_wake(self):
        c = classify([ev("assign", T0)], "2026-12-25T16:10:00+07:00")
        self.assertEqual(c["classification"], "no_wake")

    def test_empty_heartbeat(self):
        trace = [ev("assign", T0),
                 ev("claim", "2026-12-25T16:01:00+07:00", CLAIM_FIELDS),
                 ev("heartbeat", "2026-12-25T16:03:00+07:00", BEAT),
                 ev("heartbeat", "2026-12-25T16:05:00+07:00", dict(BEAT))]
        c = classify(trace, "2026-12-25T16:06:00+07:00")
        self.assertEqual(c["classification"], "empty_heartbeat")

    def test_late_trace(self):
        trace = [ev("assign", T0),
                 ev("claim", "2026-12-25T16:01:00+07:00", CLAIM_FIELDS,
                    ingested_at="2026-12-25T16:10:00+07:00")]
        c = classify(trace, "2026-12-25T16:11:00+07:00")
        self.assertEqual(c["classification"], "late_trace")
        self.assertEqual(c["evidence"]["lag_seconds"], 540)

    def test_duplicate_claim(self):
        trace = [ev("assign", T0),
                 ev("claim", "2026-12-25T16:01:00+07:00", CLAIM_FIELDS),
                 ev("claim", "2026-12-25T16:02:00+07:00", CLAIM_FIELDS)]
        c = classify(trace, "2026-12-25T16:03:00+07:00")
        self.assertEqual(c["classification"], "duplicate")

    def test_status_stale(self):
        trace = [ev("assign", T0),
                 ev("claim", "2026-12-25T16:01:00+07:00", CLAIM_FIELDS),
                 ev("heartbeat", "2026-12-25T17:59:00+07:00", BEAT)]
        c = classify(trace, "2026-12-25T18:00:00+07:00",
                     status_updated_at=T0)
        self.assertEqual(c["classification"], "status_stale")

    def test_ended_without_terminal_generates_incident(self):
        trace = [ev("assign", T0),
                 ev("claim", "2026-12-25T16:01:00+07:00", CLAIM_FIELDS),
                 ev("end", "2026-12-25T16:04:00+07:00",
                    {"end_reason": "turn_ended"})]
        c = classify(trace, "2026-12-25T16:05:00+07:00")
        self.assertEqual(c["classification"], "ended_without_terminal")
        incident = incident_for(c, "e1")
        self.assertEqual(incident["faulty_segment"], "end")
        self.assertTrue(incident["advisory"])

    def test_one_line_claim_missing_fields_rejected(self):
        # Regression: CLAIM 8061958704 (one line, no target_files/ttl).
        bad = ev("claim", "2026-12-25T16:13:05+07:00", {})
        self.assertEqual(set(validate_event(bad)),
                         {"target_files", "ttl_deadline", "current_step",
                          "next_checkpoint_at"})
        c = classify([ev("assign", T0), bad], "2026-12-25T16:14:00+07:00")
        self.assertEqual(c["classification"], "missing_lifecycle_fields")

    def test_healthy_working_and_completed(self):
        trace = [ev("assign", T0),
                 ev("claim", "2026-12-25T16:00:40+07:00", CLAIM_FIELDS),
                 ev("heartbeat", "2026-12-25T16:03:00+07:00", BEAT)]
        c = classify(trace, "2026-12-25T16:04:00+07:00")
        self.assertEqual(c["classification"], "working")
        self.assertIsNone(incident_for(c, "e1"))
        self.assertEqual(c["latencies"]["assign->claim"], 40)
        done = trace + [ev("done", "2026-12-25T16:30:00+07:00",
                           {"duplicate_attempts": 0, "duplicate_sources": [],
                            "card_count_routine": 0,
                            "acceptance_map": {"pr": "open"},
                            "overhead": {"requests": 3},
                            "next_step": "QA"})]
        c2 = classify(done, "2026-12-25T16:31:00+07:00")
        self.assertEqual(c2["classification"], "completed")

    def test_empty_target_files_is_valid_qa_claim_and_heartbeat(self):
        # OBS-TARGET-FILES-EMPTY (QA FAIL 8062698760): QA verdict work
        # edits no files, target_files=[] is present-and-valid (PR #108
        # precedent), not a missing field.
        claim = dict(CLAIM_FIELDS, target_files=[])
        self.assertEqual(validate_event(ev("claim", T0, claim)), [])
        beat = dict(BEAT, target_files=[])
        self.assertEqual(validate_event(ev("heartbeat", T0, beat)), [])
        trace = [ev("assign", T0),
                 ev("claim", "2026-12-25T16:00:40+07:00", claim),
                 ev("heartbeat", "2026-12-25T16:03:00+07:00", beat)]
        c = classify(trace, "2026-12-25T16:04:00+07:00")
        self.assertEqual(c["classification"], "working")
        # Absent / None / blank target_files is still missing.
        for bad_value in (None, "", "   "):
            bad = ev("claim", T0, dict(CLAIM_FIELDS,
                                       target_files=bad_value))
            self.assertIn("target_files", validate_event(bad))
        absent = {k: v for k, v in CLAIM_FIELDS.items()
                  if k != "target_files"}
        self.assertIn("target_files",
                      validate_event(ev("claim", T0, absent)))

    def test_missing_assign_old_claim_is_not_blind_working(self):
        trace = [ev("claim", "2026-12-25T14:00:00+07:00", CLAIM_FIELDS)]
        c = classify(trace, "2026-12-25T16:00:00+07:00")
        self.assertEqual(c["classification"], "incomplete_trace")
        self.assertEqual(c["segment"], "assign")
        self.assertNotEqual(c["action"], "none")
        self.assertEqual(c["evidence"]["missing"], "assign")
        self.assertIsNotNone(incident_for(c, "e1"))

    def test_unknown_stage_is_classified_not_ignored(self):
        trace = [ev("assign", T0),
                 ev("claim", "2026-12-25T16:00:40+07:00", CLAIM_FIELDS),
                 ev("bogus", "2026-12-25T16:01:00+07:00")]
        c = classify(trace, "2026-12-25T16:02:00+07:00")
        self.assertEqual(c["classification"], "unknown_stage")
        self.assertEqual(c["evidence"]["stage"], "bogus")
        self.assertIsNotNone(incident_for(c, "e1"))

    def test_segment_latencies_keeps_repeated_pairs(self):
        trace = [ev("assign", T0),
                 ev("heartbeat", "2026-12-25T16:01:00+07:00", BEAT),
                 ev("heartbeat", "2026-12-25T16:03:00+07:00",
                    dict(BEAT, progress="p2")),
                 ev("heartbeat", "2026-12-25T16:06:30+07:00",
                    dict(BEAT, progress="p3"))]
        lat = segment_latencies(trace)
        self.assertEqual(lat["heartbeat->heartbeat"], 120)
        self.assertEqual(lat["heartbeat->heartbeat#2"], 210)


if __name__ == "__main__":
    unittest.main()
