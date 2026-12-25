"""Fault-injection tests for continuation_fault (Issue #141).

Run: python3 -m unittest tools/agent_observability/test_continuation_fault.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from continuation_fault import (  # noqa: E402
    ContinuationEvent, evaluate, run_fault_injection, takeover_event,
)


def ev(kind, minute, run="run-a", fence=1, **fields):
    return ContinuationEvent(
        kind=kind, at=f"2026-12-25T23:{minute:02d}:00+07:00",
        run_id=run, fence=fence, fields=fields)


BASE = [ev("assigned", 0, run=""), ev("claim", 1)]
BEAT = ev("heartbeat", 3, progress_fingerprint="fp-1")


class FaultInjectionScenariosTest(unittest.TestCase):
    def test_all_named_scenarios_pass(self):
        outcomes = run_fault_injection()
        self.assertEqual(len(outcomes), 11)
        for outcome in outcomes:
            self.assertTrue(outcome["ok"], outcome)


class StallSegmentsTest(unittest.TestCase):
    def test_stop_after_claim_names_claim_segment(self):
        verdict = evaluate(BASE, "2026-12-25T23:07:00+07:00")
        self.assertEqual(verdict["classification"], "stalled_after_claim")
        self.assertEqual(verdict["segment"], "claim")
        self.assertEqual(verdict["watchdog_action"], "ping")
        self.assertEqual(verdict["pings_remaining"], 2)

    def test_healthy_within_heartbeat_deadline(self):
        verdict = evaluate(BASE + [BEAT], "2026-12-25T23:07:00+07:00")
        self.assertEqual(verdict["classification"], "healthy_working")
        self.assertEqual(verdict["watchdog_action"], "none")

    def test_empty_heartbeat_never_resets_silence(self):
        trace = BASE + [BEAT, ev("heartbeat", 6)]
        verdict = evaluate(trace, "2026-12-25T23:09:00+07:00")
        self.assertEqual(verdict["classification"], "invalid_trace")
        self.assertIn("empty_heartbeat", verdict["errors"])

    def test_same_fingerprint_is_not_progress(self):
        trace = BASE + [BEAT, ev("heartbeat", 6, progress_fingerprint="fp-1")]
        verdict = evaluate(trace, "2026-12-25T23:09:00+07:00")
        self.assertEqual(verdict["classification"], "dedupe_blocked_heartbeat")
        self.assertEqual(verdict["suppressed_heartbeats"], 1)
        self.assertEqual(verdict["evidence"]["last_progress_at"],
                         "2026-12-25T23:03:00+07:00")

    def test_new_fingerprint_resets_ping_budget(self):
        trace = BASE + [ev("ping", 7, run="watchdog"),
                        ev("heartbeat", 8, progress_fingerprint="fp-2")]
        verdict = evaluate(trace, "2026-12-25T23:09:00+07:00")
        self.assertEqual(verdict["classification"], "healthy_working")
        self.assertEqual(verdict["pings_used"], 0)


class WaitingDependencyTest(unittest.TestCase):
    def _waiting(self, deadline):
        return BASE + [BEAT, ev(
            "heartbeat", 4, progress_fingerprint="fp-wait",
            waiting_dependency=True, blocker="QA verdict",
            dependency_deadline=deadline)]

    def test_waiting_within_deadline_is_not_a_stall(self):
        verdict = evaluate(self._waiting("2026-12-26T00:30:00+07:00"),
                           "2026-12-25T23:40:00+07:00")
        self.assertEqual(verdict["classification"], "waiting_dependency")
        self.assertEqual(verdict["watchdog_action"], "none")
        self.assertEqual(verdict["next_deadline"],
                         "2026-12-26T00:30:00+07:00")

    def test_waiting_without_deadline_fails_closed(self):
        trace = BASE + [BEAT, ev("heartbeat", 4, waiting_dependency=True,
                                 blocker="QA verdict")]
        verdict = evaluate(trace, "2026-12-25T23:05:00+07:00")
        self.assertEqual(verdict["classification"], "invalid_trace")
        self.assertIn("waiting_dependency_without_deadline",
                      verdict["errors"])

    def test_waiting_deadline_must_be_future_vs_event(self):
        for deadline in ("2026-12-25T23:04:00+07:00",
                         "2026-12-25T23:03:00+07:00"):
            with self.subTest(deadline=deadline):
                verdict = evaluate(self._waiting(deadline),
                                   "2026-12-25T23:05:00+07:00")
                self.assertEqual(verdict["classification"],
                                 "invalid_trace")
                self.assertIn("dependency_deadline_not_future",
                              verdict["errors"])

    def test_waiting_renew_same_fingerprint_keeps_ping_budget(self):
        # QA exact case: waiting fingerprint "w", 2 pings, then a
        # same-fingerprint renew past the dependency deadline must
        # not reset pings_used 2->0 or action takeover->ping.
        trace = BASE + [
            ev("heartbeat", 3, progress_fingerprint="w",
               waiting_dependency=True, blocker="QA verdict",
               dependency_deadline="2026-12-25T23:10:00+07:00"),
            ev("ping", 11, run="watchdog"),
            ev("ping", 14, run="watchdog"),
            ev("heartbeat", 15, progress_fingerprint="w",
               waiting_dependency=True, blocker="QA verdict",
               dependency_deadline="2026-12-25T23:40:00+07:00"),
        ]
        verdict = evaluate(trace, "2026-12-25T23:16:00+07:00")
        self.assertEqual(verdict["classification"], "dependency_overdue")
        self.assertEqual(verdict["watchdog_action"], "takeover")
        self.assertEqual(verdict["pings_used"], 2)
        self.assertEqual(verdict["errors"], [])
        self.assertEqual(verdict["evidence"]["dependency_deadline"],
                         "2026-12-25T23:10:00+07:00")
        self.assertEqual(verdict["evidence"]["last_progress_at"],
                         "2026-12-25T23:03:00+07:00")

    def test_waiting_renew_same_fingerprint_does_not_extend_deadline(self):
        trace = self._waiting("2026-12-25T23:20:00+07:00") + [
            ev("heartbeat", 6, progress_fingerprint="fp-wait",
               waiting_dependency=True, blocker="QA verdict",
               dependency_deadline="2026-12-26T01:00:00+07:00"),
        ]
        verdict = evaluate(trace, "2026-12-25T23:30:00+07:00")
        self.assertEqual(verdict["classification"], "dependency_overdue")
        self.assertEqual(verdict["evidence"]["dependency_deadline"],
                         "2026-12-25T23:20:00+07:00")

    def test_waiting_renew_new_fingerprint_is_progress(self):
        trace = self._waiting("2026-12-25T23:20:00+07:00") + [
            ev("heartbeat", 6, progress_fingerprint="fp-wait-2",
               waiting_dependency=True, blocker="QA verdict round 2",
               dependency_deadline="2026-12-26T01:00:00+07:00"),
        ]
        verdict = evaluate(trace, "2026-12-25T23:30:00+07:00")
        self.assertEqual(verdict["classification"], "waiting_dependency")
        self.assertEqual(verdict["watchdog_action"], "none")


class WatchdogTakeoverTest(unittest.TestCase):
    def _stalled_with_pings(self, pings):
        return BASE + [ev("ping", m, run="watchdog") for m in pings]

    def test_takeover_refused_before_ping_budget_spent(self):
        trace = self._stalled_with_pings([7])
        self.assertIsNone(takeover_event(trace, "2026-12-25T23:10:00+07:00",
                                         "run-b"))
        verdict = evaluate(trace, "2026-12-25T23:10:00+07:00")
        self.assertEqual(verdict["watchdog_action"], "ping")
        self.assertEqual(verdict["pings_remaining"], 1)

    def test_third_ping_is_budget_violation(self):
        trace = self._stalled_with_pings([7, 10, 13])
        verdict = evaluate(trace, "2026-12-25T23:14:00+07:00")
        self.assertEqual(verdict["classification"], "invalid_trace")
        self.assertIn("ping_budget_exceeded", verdict["errors"])

    def test_pings_too_close_together_rejected(self):
        trace = self._stalled_with_pings([7, 8])
        verdict = evaluate(trace, "2026-12-25T23:09:00+07:00")
        self.assertIn("ping_too_soon", verdict["errors"])

    def test_takeover_mints_new_fence_and_fences_old_owner(self):
        trace = self._stalled_with_pings([7, 10])
        takeover = takeover_event(trace, "2026-12-25T23:13:00+07:00",
                                  "run-b")
        self.assertIsNotNone(takeover)
        self.assertEqual(takeover.fence, 2)
        resumed = trace + [takeover,
                           ev("heartbeat", 14, run="run-b", fence=2,
                              progress_fingerprint="fp-b1"),
                           ev("heartbeat", 15, run="run-a", fence=1,
                              progress_fingerprint="fp-zombie")]
        verdict = evaluate(resumed, "2026-12-25T23:16:00+07:00")
        self.assertEqual(verdict["classification"], "healthy_working")
        self.assertEqual(verdict["owner_run_id"], "run-b")
        self.assertEqual(verdict["fence"], 2)
        self.assertIn("stale_fence:heartbeat", verdict["errors"])
        self.assertTrue(verdict["fenced_stale_owner"])

    def test_second_takeover_same_episode_refused(self):
        trace = self._stalled_with_pings([7, 10])
        takeover = takeover_event(trace, "2026-12-25T23:13:00+07:00",
                                  "run-b")
        # New owner just took over: no silence episode, no second takeover.
        self.assertIsNone(takeover_event(
            trace + [takeover], "2026-12-25T23:14:00+07:00", "run-c"))

    def test_takeover_with_wrong_fence_rejected(self):
        trace = self._stalled_with_pings([7, 10]) + [
            ev("takeover", 13, run="run-b", fence=1)]
        verdict = evaluate(trace, "2026-12-25T23:14:00+07:00")
        self.assertIn("takeover_fence_not_incremented", verdict["errors"])
        self.assertEqual(verdict["owner_run_id"], "run-a")


class FailClosedTest(unittest.TestCase):
    def test_duplicate_claim_rejected(self):
        verdict = evaluate(BASE + [ev("claim", 2, run="run-b")],
                           "2026-12-25T23:03:00+07:00")
        self.assertIn("duplicate_claim", verdict["errors"])

    def test_heartbeat_before_claim_rejected(self):
        trace = [ev("assigned", 0, run=""), BEAT]
        verdict = evaluate(trace, "2026-12-25T23:04:00+07:00")
        self.assertIn("heartbeat_before_claim", verdict["errors"])

    def test_done_without_acceptance_map_rejected(self):
        verdict = evaluate(BASE + [BEAT, ev("done", 5)],
                           "2026-12-25T23:06:00+07:00")
        self.assertIn("done_missing_acceptance_map", verdict["errors"])
        self.assertNotEqual(verdict["classification"], "completed")

    def test_blocked_without_blocker_rejected(self):
        verdict = evaluate(BASE + [BEAT, ev("blocked", 5)],
                           "2026-12-25T23:06:00+07:00")
        self.assertIn("blocked_missing_blocker", verdict["errors"])

    def test_malformed_now_fails_closed(self):
        verdict = evaluate(BASE, "not-a-time")
        self.assertEqual(verdict["classification"], "invalid_trace")
        self.assertIn("malformed_now", verdict["errors"])

    def test_naive_timestamp_fails_closed(self):
        trace = [ev("assigned", 0, run=""),
                 ContinuationEvent(kind="claim", at="2026-12-25T23:01:00",
                                   run_id="run-a", fence=1)]
        verdict = evaluate(trace, "2026-12-25T23:02:00+07:00")
        self.assertEqual(verdict["classification"], "invalid_trace")

    def test_bool_fence_fails_closed(self):
        trace = [ev("assigned", 0, run=""),
                 ContinuationEvent(kind="claim",
                                   at="2026-12-25T23:01:00+07:00",
                                   run_id="run-a", fence=True)]
        verdict = evaluate(trace, "2026-12-25T23:02:00+07:00")
        self.assertEqual(verdict["classification"], "invalid_trace")

    def test_future_claim_fails_closed(self):
        # QA exact case: claim 01:00+07 evaluated 23:02+07 must not
        # read healthy_working with negative silence.
        trace = [ev("assigned", 0, run=""),
                 ContinuationEvent(kind="claim",
                                   at="2026-12-26T01:00:00+07:00",
                                   run_id="run-a", fence=1)]
        verdict = evaluate(trace, "2026-12-25T23:02:00+07:00")
        self.assertEqual(verdict["classification"], "invalid_trace")
        self.assertEqual(verdict["watchdog_action"], "escalate")
        self.assertTrue(any(e.startswith("future_timestamp:")
                            for e in verdict["errors"]))
        self.assertIsNone(verdict["silence_seconds"])

    def test_future_heartbeat_fails_closed(self):
        trace = BASE + [ContinuationEvent(
            kind="heartbeat", at="2026-12-26T01:00:00+07:00",
            run_id="run-a", fence=1,
            fields={"progress_fingerprint": "fp-future"})]
        verdict = evaluate(trace, "2026-12-25T23:02:00+07:00")
        self.assertEqual(verdict["classification"], "invalid_trace")
        self.assertEqual(verdict["watchdog_action"], "escalate")

    def test_done_nested_empty_acceptance_rejected(self):
        for acceptance in ({"a": {"b": []}}, {"a": []}, {"a": "  "},
                           {"a": {"b": " "}}, {"a": [None]},
                           {"a": {"b": {}}}, {"a": [0]}):
            with self.subTest(acceptance=acceptance):
                verdict = evaluate(
                    BASE + [BEAT, ev("done", 5,
                                     acceptance_map=acceptance)],
                    "2026-12-25T23:06:00+07:00")
                self.assertIn("done_missing_acceptance_map",
                              verdict["errors"])
                self.assertNotEqual(verdict["classification"],
                                    "completed")

    def test_done_nested_valid_acceptance_completed(self):
        verdict = evaluate(
            BASE + [BEAT, ev("done", 5, acceptance_map={
                "a": {"b": ["evidence"]}, "c": "ok"})],
            "2026-12-25T23:06:00+07:00")
        self.assertEqual(verdict["classification"], "completed")

    def test_no_claim_pings_immediately(self):
        verdict = evaluate([ev("assigned", 0, run="")],
                           "2026-12-25T23:02:00+07:00")
        self.assertEqual(verdict["classification"], "no_claim")
        self.assertEqual(verdict["watchdog_action"], "ping")


if __name__ == "__main__":
    unittest.main()
