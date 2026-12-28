#!/usr/bin/env python3
"""Fault-injection tests for lead_watchdog (Issue #259).

Covers the three ASSIGN invariants: active assignment never loses
its expectation, DONE/ACCEPT close only at the matching fence, and
trace lag never causes an unfair ping.  Faults injected: stale
trace, expectation missing, duplicate assignment/trace/DONE.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from watchdog import ExpectationRegistry, WatchdogError

T0 = 1_798_430_400.0  # fixed epoch; no wall clock in tests


def register(reg, event_id="evt-1", fence=1, assigned_at=T0):
    return reg.register_assignment(
        event_id=event_id, role="Dev-Platform",
        work_key="platform:pickup:fix", fence=fence,
        assigned_at=assigned_at,
        checkpoint_at=assigned_at + 3600,
        deadline_at=assigned_at + 7200)


class ExpectationLossTest(unittest.TestCase):
    def test_duplicate_assignment_preserves_ack_and_trace(self):
        reg = ExpectationRegistry()
        exp, status = register(reg)
        self.assertEqual(status, "created")
        self.assertEqual(reg.ingest_trace(
            event_id="evt-1", kind="claim", fence=1, seq=10, at=T0 + 30),
            "recorded")
        again, status = register(reg, assigned_at=T0 + 999)
        self.assertEqual(status, "duplicate")
        self.assertIs(again, exp)
        self.assertTrue(exp.acked)
        self.assertEqual(exp.assigned_at, T0)
        self.assertEqual(exp.last_trace_at, T0 + 30)

    def test_stale_fence_assignment_rejected_expectation_kept(self):
        reg = ExpectationRegistry()
        register(reg, fence=2)
        with self.assertRaises(WatchdogError):
            register(reg, fence=1)
        self.assertEqual(reg.get("evt-1").fence, 2)
        self.assertEqual(reg.get("evt-1").state, "active")

    def test_snapshot_restore_keeps_active_expectation(self):
        reg = ExpectationRegistry()
        register(reg)
        reg.ingest_trace(event_id="evt-1", kind="claim", fence=1,
                         seq=10, at=T0 + 30)
        restored = ExpectationRegistry.restore(reg.snapshot())
        exp = restored.get("evt-1")
        self.assertIsNotNone(exp)
        self.assertEqual(exp.state, "active")
        self.assertTrue(exp.acked)
        self.assertEqual(restored.trace_watermark_at, T0 + 30)

    def test_corrupt_snapshot_fails_closed_not_empty(self):
        for payload in ("not json", '{"version": 99}', '{"version": 1}',
                        '{"version": 1, "expectations": [{"event_id": "x"}]}'):
            with self.assertRaises(WatchdogError):
                ExpectationRegistry.restore(payload)

    def test_missing_expectation_rebuilds_never_pings(self):
        reg = ExpectationRegistry()
        reg.note_trace_ingest(at=T0 + 600, seq=1)
        decisions = reg.evaluate(now=T0 + 600,
                                 active_assignments=["evt-lost"])
        self.assertEqual([(d.action, d.event_id) for d in decisions],
                         [("rebuild_expectation", "evt-lost")])

    def test_trace_for_missing_expectation_surfaced(self):
        reg = ExpectationRegistry()
        self.assertEqual(reg.ingest_trace(
            event_id="evt-ghost", kind="claim", fence=1, seq=1, at=T0),
            "missing_expectation")
        self.assertIsNone(reg.get("evt-ghost"))
        self.assertIsNone(reg.trace_watermark_at)


class FenceCloseTest(unittest.TestCase):
    def test_done_at_matching_fence_closes(self):
        reg = ExpectationRegistry()
        register(reg)
        self.assertEqual(reg.ingest_trace(
            event_id="evt-1", kind="done", fence=1, seq=20, at=T0 + 100),
            "closed")
        exp = reg.get("evt-1")
        self.assertEqual((exp.state, exp.closed_by), ("closed", "done"))
        reg.note_trace_ingest(at=T0 + 8000, seq=99)
        self.assertEqual(reg.evaluate(now=T0 + 8000), [])

    def test_accept_at_matching_fence_closes(self):
        reg = ExpectationRegistry()
        register(reg)
        self.assertEqual(reg.ingest_trace(
            event_id="evt-1", kind="accept", fence=1, seq=20, at=T0 + 100),
            "closed")

    def test_stale_fence_done_does_not_close_active(self):
        reg = ExpectationRegistry()
        register(reg, fence=1)
        _, status = register(reg, fence=2, assigned_at=T0 + 500)
        self.assertEqual(status, "superseded")
        self.assertEqual(reg.ingest_trace(
            event_id="evt-1", kind="done", fence=1, seq=20, at=T0 + 600),
            "stale_fence")
        self.assertEqual(reg.get("evt-1").state, "active")

    def test_duplicate_done_idempotent_and_no_resurrection(self):
        reg = ExpectationRegistry()
        register(reg)
        reg.ingest_trace(event_id="evt-1", kind="done", fence=1,
                         seq=20, at=T0 + 100)
        self.assertEqual(reg.ingest_trace(
            event_id="evt-1", kind="done", fence=1, seq=20, at=T0 + 100),
            "duplicate")
        self.assertEqual(reg.ingest_trace(
            event_id="evt-1", kind="accept", fence=1, seq=21, at=T0 + 110),
            "duplicate")
        _, status = register(reg)
        self.assertEqual(status, "duplicate")
        self.assertEqual(reg.get("evt-1").state, "closed")

    def test_higher_fence_reopens_after_close(self):
        reg = ExpectationRegistry()
        register(reg)
        reg.ingest_trace(event_id="evt-1", kind="done", fence=1,
                         seq=20, at=T0 + 100)
        exp, status = register(reg, fence=2, assigned_at=T0 + 200)
        self.assertEqual(status, "reopened")
        self.assertEqual(exp.state, "active")
        self.assertFalse(exp.acked)


class TraceLagTest(unittest.TestCase):
    def test_overdue_ping_when_trace_fresh(self):
        reg = ExpectationRegistry(ack_timeout_s=60, max_trace_lag_s=120)
        register(reg)
        reg.note_trace_ingest(at=T0 + 300, seq=5)
        decisions = reg.evaluate(now=T0 + 300)
        self.assertEqual([d.action for d in decisions], ["ping"])

    def test_trace_lag_defers_unfair_ping(self):
        reg = ExpectationRegistry(ack_timeout_s=60, max_trace_lag_s=120)
        register(reg)
        # Ingest watermark stuck at assign time: CLAIM may already
        # exist upstream, so no ping oan.
        reg.note_trace_ingest(at=T0, seq=1)
        decisions = reg.evaluate(now=T0 + 300)
        self.assertEqual([d.action for d in decisions], ["defer_trace_lag"])

    def test_no_watermark_at_all_defers(self):
        reg = ExpectationRegistry(ack_timeout_s=60)
        register(reg)
        decisions = reg.evaluate(now=T0 + 300)
        self.assertEqual([d.action for d in decisions], ["defer_trace_lag"])

    def test_heartbeat_overdue_ping_and_lag_defer(self):
        reg = ExpectationRegistry(heartbeat_timeout_s=300,
                                  max_trace_lag_s=120)
        register(reg)
        reg.ingest_trace(event_id="evt-1", kind="claim", fence=1,
                         seq=10, at=T0 + 30)
        reg.note_trace_ingest(at=T0 + 400, seq=11)
        self.assertEqual(
            [d.action for d in reg.evaluate(now=T0 + 400)], ["ping"])
        # Same silence, but ingest now lagging: defer instead.
        self.assertEqual(
            [d.action for d in reg.evaluate(now=T0 + 900)],
            ["defer_trace_lag"])

    def test_stale_and_duplicate_trace_never_regress(self):
        reg = ExpectationRegistry()
        register(reg)
        reg.ingest_trace(event_id="evt-1", kind="heartbeat", fence=1,
                         seq=30, at=T0 + 300)
        self.assertEqual(reg.ingest_trace(
            event_id="evt-1", kind="heartbeat", fence=1, seq=30,
            at=T0 + 300), "duplicate")
        self.assertEqual(reg.ingest_trace(
            event_id="evt-1", kind="claim", fence=1, seq=29, at=T0 + 290),
            "stale_seq")
        exp = reg.get("evt-1")
        self.assertEqual(exp.last_trace_at, T0 + 300)
        self.assertEqual(exp.last_trace_seq, 30)
        self.assertEqual(reg.trace_watermark_at, T0 + 300)

    def test_watermark_never_regresses_on_empty_poll(self):
        reg = ExpectationRegistry()
        reg.note_trace_ingest(at=T0 + 500, seq=50)
        reg.note_trace_ingest(at=T0 + 100, seq=10)
        self.assertEqual(reg.trace_watermark_at, T0 + 500)
        self.assertEqual(reg.trace_watermark_seq, 50)
        self.assertEqual(reg.trace_lag_s(T0 + 560), 60.0)


class ValidationTest(unittest.TestCase):
    def test_invalid_inputs_fail_closed(self):
        reg = ExpectationRegistry()
        with self.assertRaises(WatchdogError):
            register(reg, event_id="")
        with self.assertRaises(WatchdogError):
            reg.register_assignment(
                event_id="e", role="r", work_key="w", fence=1,
                assigned_at=T0, checkpoint_at=T0 - 1, deadline_at=T0)
        register(reg)
        with self.assertRaises(WatchdogError):
            reg.ingest_trace(event_id="evt-1", kind="bogus", fence=1,
                             seq=1, at=T0)
        with self.assertRaises(WatchdogError):
            reg.ingest_trace(event_id="evt-1", kind="claim", fence=True,
                             seq=1, at=T0)
        self.assertEqual(reg.get("evt-1").state, "active")
        self.assertFalse(reg.get("evt-1").acked)

    def test_restore_duplicate_records_closed_wins_same_fence(self):
        reg = ExpectationRegistry()
        register(reg)
        active = reg.get("evt-1").to_dict()
        reg.ingest_trace(event_id="evt-1", kind="done", fence=1,
                         seq=20, at=T0 + 100)
        closed = reg.get("evt-1").to_dict()
        import json
        payload = json.dumps({"version": 1, "expectations": [closed, active]})
        restored = ExpectationRegistry.restore(payload)
        self.assertEqual(restored.get("evt-1").state, "closed")


if __name__ == "__main__":
    unittest.main()
