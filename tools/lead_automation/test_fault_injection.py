#!/usr/bin/env python3
"""Tests for fault_injection.py (Issue #141).

Positive cases: healthy lifecycle, duplicate suppression, trace-lag grace.
Negative/fault cases: every named fault must end in a deterministic
coordinator action (ping ladder -> escalation, incident, or reconcile),
never in silence. The exhaustive matrix test covers all
state x fault x ping_count combinations.
"""

import unittest

from fault_injection import (
    ACT_ESCALATE, ACT_INCIDENT, ACT_NONE, ACT_PING, ACT_RECONCILE,
    ACT_SUPPRESS, ACT_WAIT_TRACE, ASSIGNED, BLOCKED, CLAIMED, DONE,
    ESCALATED, FAULTS, FAULT_BLOCKED_UNREPORTED, FAULT_DUPLICATE,
    FAULT_NO_ACK, FAULT_NO_DONE, FAULT_NO_HEARTBEAT, FAULT_NONE,
    FAULT_PING_NO_WAKE, FAULT_RUN_ENDED, FAULT_STALE_STATUS,
    FAULT_TRACE_LAG, HANDOFF, MAX_PINGS, TERMINAL_STATES, WORKING,
    Assignment, Deadlines, apply_trace, decide, measure_overhead,
    simulate, tick, verify_matrix,
)

D = Deadlines()


def actions(timeline):
    return [row["action"] for row in timeline]


class MatrixTest(unittest.TestCase):
    def test_exhaustive_matrix_no_silent_hang(self):
        result = verify_matrix(D)
        self.assertEqual(result["failures"], [])
        self.assertEqual(result["combinations"],
                         7 * len(FAULTS) * (MAX_PINGS + 2))

    def test_every_active_state_has_deadline(self):
        for state in (ASSIGNED, CLAIMED, WORKING):
            self.assertIsNotNone(D.stage_deadline(state), state)
        for state in TERMINAL_STATES:
            self.assertIsNone(D.stage_deadline(state), state)

    def test_terminal_states_never_act(self):
        for state in TERMINAL_STATES:
            for fault in FAULTS:
                d = decide(state, overdue_by_s=99999, ping_count=99,
                           fault=fault, deadlines=D)
                self.assertEqual(d.action, ACT_NONE, (state, fault))

    def test_unknown_state_rejected(self):
        with self.assertRaises(ValueError):
            decide("limbo", overdue_by_s=1, ping_count=0, deadlines=D)


class PingLadderTest(unittest.TestCase):
    def test_ping_at_most_twice_then_escalate(self):
        a = Assignment(event_id="e1", state=CLAIMED, last_trace_at=0.0)
        seen = []
        now = D.heartbeat_s + 1
        for _ in range(6):
            d = tick(a, now=now, deadlines=D)
            if d.action != ACT_NONE:
                seen.append(d.action)
            now += D.ping_interval_s
            if a.state == ESCALATED:
                break
        self.assertEqual(seen, [ACT_PING, ACT_PING, ACT_ESCALATE])
        self.assertEqual(a.state, ESCALATED)

    def test_ping_interval_respected(self):
        a = Assignment(event_id="e2", state=ASSIGNED, last_trace_at=0.0)
        self.assertEqual(tick(a, now=D.ack_s + 1, deadlines=D).action, ACT_PING)
        self.assertEqual(tick(a, now=D.ack_s + 60, deadlines=D).action, ACT_NONE)

    def test_new_trace_resets_ping_ladder(self):
        a = Assignment(event_id="e3", state=CLAIMED, last_trace_at=0.0)
        tick(a, now=D.heartbeat_s + 1, deadlines=D)
        self.assertEqual(a.ping_count, 1)
        apply_trace(a, "heartbeat", at=D.heartbeat_s + 100)
        self.assertEqual(a.ping_count, 0)
        self.assertEqual(a.state, WORKING)

    def test_done_deadline_caps_heartbeating_worker(self):
        a = Assignment(event_id="e4", state=WORKING, assigned_at=0.0,
                       last_trace_at=D.done_s - 10)
        d = tick(a, now=D.done_s + 1, deadlines=D)
        self.assertEqual(d.action, ACT_PING)


class FaultSimulationTest(unittest.TestCase):
    def test_healthy_lifecycle_reaches_done_without_pings(self):
        timeline = simulate(FAULT_NONE, D)
        self.assertNotIn(ACT_PING, actions(timeline))
        self.assertEqual(timeline[-1]["reason"], f"terminal_{DONE}")

    def test_no_ack_pings_then_escalates(self):
        timeline = simulate(FAULT_NO_ACK, D)
        self.assertEqual(actions(timeline).count(ACT_PING), MAX_PINGS)
        self.assertIn(ACT_ESCALATE, actions(timeline))
        first_ping = next(r for r in timeline if r["action"] == ACT_PING)
        self.assertLessEqual(first_ping["at_s"], D.ack_s + 60)

    def test_no_heartbeat_pings_then_escalates(self):
        timeline = simulate(FAULT_NO_HEARTBEAT, D)
        self.assertEqual(actions(timeline).count(ACT_PING), MAX_PINGS)
        self.assertIn(ACT_ESCALATE, actions(timeline))

    def test_no_done_escalates_by_done_deadline(self):
        timeline = simulate(FAULT_NO_DONE, D)
        self.assertIn(ACT_ESCALATE, actions(timeline))
        escalate = next(r for r in timeline if r["action"] == ACT_ESCALATE)
        self.assertLessEqual(
            escalate["at_s"],
            D.done_s + (MAX_PINGS + 1) * D.ping_interval_s)

    def test_ping_no_wake_still_escalates(self):
        timeline = simulate(FAULT_PING_NO_WAKE, D)
        self.assertEqual(actions(timeline).count(ACT_PING), MAX_PINGS)
        self.assertIn(ACT_ESCALATE, actions(timeline))

    def test_run_ended_midway_is_incident_not_ping(self):
        timeline = simulate(FAULT_RUN_ENDED, D)
        self.assertIn(ACT_INCIDENT, actions(timeline))
        incident = next(r for r in timeline if r["action"] == ACT_INCIDENT)
        self.assertEqual(incident["reason"],
                         "run_ended_without_terminal_report")

    def test_blocked_unreported_is_classified_incident(self):
        timeline = simulate(FAULT_BLOCKED_UNREPORTED, D)
        incident = next(r for r in timeline if r["action"] == ACT_INCIDENT)
        self.assertEqual(incident["reason"], "blocked_not_reported")

    def test_duplicate_traces_suppressed_and_counted(self):
        timeline = simulate(FAULT_DUPLICATE, D)
        self.assertEqual(actions(timeline).count(ACT_SUPPRESS), 1)  # duplicate CLAIM; duplicate DONE covered below
        self.assertEqual(timeline[-1]["reason"], f"terminal_{DONE}")
        a = Assignment(event_id="e5")
        apply_trace(a, "claim", at=10)
        d = apply_trace(a, "claim", at=20)
        self.assertEqual(d.action, ACT_SUPPRESS)
        self.assertEqual(a.duplicates_suppressed, 1)
        self.assertEqual(a.state, CLAIMED)
        apply_trace(a, "done", at=30)
        d = apply_trace(a, "done", at=40)
        self.assertEqual(d.action, ACT_SUPPRESS)
        self.assertEqual(a.duplicates_suppressed, 2)
        self.assertEqual(a.state, DONE)

    def test_stale_status_reconciles_before_pinging(self):
        timeline = simulate(FAULT_STALE_STATUS, D)
        self.assertEqual(timeline[0]["action"], ACT_RECONCILE)
        self.assertIn(ACT_ESCALATE, actions(timeline))

    def test_trace_lag_gets_one_grace_window_then_ladder(self):
        timeline = simulate(FAULT_TRACE_LAG, D)
        self.assertEqual(actions(timeline).count(ACT_WAIT_TRACE), 1)
        self.assertEqual(actions(timeline).count(ACT_PING), MAX_PINGS)
        self.assertIn(ACT_ESCALATE, actions(timeline))

    def test_every_fault_terminates_deterministically(self):
        for fault in FAULTS:
            timeline = simulate(fault, D)
            last = timeline[-1]
            self.assertTrue(
                last["reason"].startswith("terminal_")
                or last["action"] in (ACT_ESCALATE, ACT_INCIDENT),
                (fault, timeline[-3:]))
            self.assertNotEqual(
                last["reason"], "horizon_exhausted_without_terminal_state",
                fault)

    def test_unknown_fault_rejected(self):
        with self.assertRaises(ValueError):
            simulate("meteor_strike", D)


class TraceAndOverheadTest(unittest.TestCase):
    def test_terminal_traces(self):
        for kind, state in (("done", DONE), ("blocked", BLOCKED),
                            ("handoff", HANDOFF)):
            a = Assignment(event_id=f"e-{kind}")
            apply_trace(a, "claim", at=10)
            apply_trace(a, kind, at=20)
            self.assertEqual(a.state, state)
            self.assertEqual(
                tick(a, now=10 ** 9, deadlines=D).action, ACT_NONE)

    def test_overhead_measurable_and_small(self):
        result = measure_overhead(n_assignments=200, rounds=20)
        self.assertEqual(result["assignments"], 200)
        self.assertLess(result["median_ms"], 50.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
