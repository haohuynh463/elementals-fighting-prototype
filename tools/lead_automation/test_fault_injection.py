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

class DeadClaimTakeoverTest(unittest.TestCase):
    """Issue #259 dead CLAIM -> ping<=2 -> fence takeover -> DONE matrix."""

    def test_takeover_matrix_all_scenarios_pass(self):
        from fault_injection import TAKEOVER_SCENARIOS, verify_takeover_matrix
        result = verify_takeover_matrix()
        self.assertEqual(result["failures"], [])
        self.assertEqual(result["combinations"], len(TAKEOVER_SCENARIOS))

    def test_dead_claim_ping_twice_takeover_replacement_done(self):
        from fault_injection import ACT_PING, ACT_TAKEOVER, simulate_takeover
        result = simulate_takeover("dead_claim_takeover_e2e")
        actions = [r["action"] for r in result["timeline"]]
        self.assertEqual(actions.count(ACT_PING), MAX_PINGS)
        self.assertEqual(actions.count(ACT_TAKEOVER), 1)
        self.assertLess(actions.index(ACT_PING),
                        actions.index(ACT_TAKEOVER))
        summary = result["summary"]
        self.assertEqual(
            (summary["state"], summary["fence"], summary["owner"],
             summary["pr_count"], summary["done_count"]),
            (DONE, 2, "worker-b", 1, 1))

    def test_empty_and_one_line_heartbeat_do_not_reset_ladder(self):
        from fault_injection import DeadClaimTakeover
        for extra, reason in (
                ({"progress": " ", "next_step": "x"}, "empty_heartbeat"),
                ({}, "empty_heartbeat"),
                ({"progress": "working"}, "one_line_heartbeat"),
                ({"progress": "working", "next_step": " "},
                 "one_line_heartbeat")):
            engine = DeadClaimTakeover("e-hb")
            engine.ingest({"kind": "claim", "owner": "a", "fence": 1,
                           "at": 30, "trace_id": "c"})
            outcome = engine.ingest(
                {"kind": "heartbeat", "owner": "a", "fence": 1, "at": 200,
                 "trace_id": "h", **extra})
            self.assertEqual(outcome["action"], "reject_trace", extra)
            self.assertIn(reason, outcome["reason"])
            self.assertEqual(engine.last_trace_at, 30)
            self.assertEqual(engine.state, CLAIMED)

    def test_stale_fence_done_pr_heartbeat_rejected(self):
        from fault_injection import simulate_takeover
        result = simulate_takeover("stale_fence_done")
        self.assertEqual(
            result["summary"]["rejects"].count("reject_stale_fence"), 3)
        self.assertEqual(result["summary"]["done_count"], 1)
        self.assertEqual(result["summary"]["pr_count"], 1)

    def test_duplicate_terminal_and_pr_suppressed_once(self):
        from fault_injection import simulate_takeover
        result = simulate_takeover("duplicate_terminal")
        summary = result["summary"]
        self.assertEqual((summary["pr_count"], summary["done_count"]),
                         (1, 1))
        self.assertGreaterEqual(summary["duplicates_suppressed"], 3)
        self.assertEqual(summary["state"], DONE)

    def test_malformed_trace_matrix_fail_closed(self):
        from fault_injection import DeadClaimTakeover, validate_trace
        bad = [None, "x", {}, {"kind": "done"},
               {"kind": "done", "owner": None, "fence": 1, "at": 1},
               {"kind": "done", "owner": "a", "fence": True, "at": 1},
               {"kind": "done", "owner": "a", "fence": -1, "at": 1},
               {"kind": "done", "owner": "a", "fence": 1,
                "at": float("inf")},
               {"kind": "done", "owner": "a", "fence": 1,
                "at": -(10 ** 400)},
               {"kind": "nope", "owner": "a", "fence": 1, "at": 1}]
        engine = DeadClaimTakeover("e-malformed")
        engine.ingest({"kind": "claim", "owner": "a", "fence": 1,
                       "at": 30, "trace_id": "c"})
        for trace in bad:
            self.assertIsNotNone(validate_trace(trace), trace)
            self.assertEqual(engine.ingest(trace)["action"],
                             "reject_trace", trace)
        self.assertEqual((engine.state, engine.owner, engine.fence),
                         (CLAIMED, "a", 1))
        self.assertEqual(engine.done_count, 0)

    def test_takeover_only_at_or_after_lease_expiry(self):
        from fault_injection import ACT_TAKEOVER, ACT_WAIT_LEASE, \
            simulate_takeover
        result = simulate_takeover("takeover_after_lease")
        waits = [r for r in result["timeline"]
                 if r["action"] == ACT_WAIT_LEASE]
        takeovers = [r for r in result["timeline"]
                     if r["action"] == ACT_TAKEOVER]
        self.assertEqual(len(waits), 1)
        self.assertEqual(waits[0]["at_s"],
                         result["lease_deadline_s"] - 1)
        self.assertEqual(takeovers[0]["at_s"],
                         result["lease_deadline_s"])
        self.assertEqual(takeovers[0]["old_fence"], 1)
        self.assertEqual(takeovers[0]["fence"], 2)

    def test_second_dead_cycle_takes_over_again_fence_plus_one(self):
        from fault_injection import DeadClaimTakeover, TakeoverPolicy
        policy = TakeoverPolicy()
        engine = DeadClaimTakeover("e-two-cycles", policy)
        engine.ingest({"kind": "claim", "owner": "a", "fence": 1,
                       "at": 30, "trace_id": "c1"})
        now = 30
        while engine.takeovers < 1:
            now += 30
            engine.tick(now)
        engine.ingest({"kind": "claim", "owner": "b", "fence": 2,
                       "at": now + 30, "trace_id": "c2"})
        now += 30
        while engine.takeovers < 2:
            now += 30
            engine.tick(now)
        self.assertEqual(engine.fence, 3)
        self.assertEqual(engine.total_pings, 2 * MAX_PINGS)
        outcome = engine.ingest({"kind": "done", "owner": "b",
                                 "fence": 2, "at": now + 10,
                                 "trace_id": "d-stale"})
        self.assertEqual(outcome["reason"], "reject_stale_fence")
        engine.ingest({"kind": "claim", "owner": "c", "fence": 3,
                       "at": now + 20, "trace_id": "c3"})
        engine.ingest({"kind": "done", "owner": "c", "fence": 3,
                       "at": now + 30, "trace_id": "d3"})
        self.assertEqual((engine.state, engine.done_count), (DONE, 1))

    def test_future_fence_and_wrong_owner_rejected(self):
        from fault_injection import DeadClaimTakeover
        engine = DeadClaimTakeover("e-fence")
        engine.ingest({"kind": "claim", "owner": "a", "fence": 1,
                       "at": 30, "trace_id": "c"})
        future = engine.ingest({"kind": "done", "owner": "a", "fence": 2,
                                "at": 40, "trace_id": "d-future"})
        self.assertEqual(future["reason"], "reject_unknown_fence")
        wrong = engine.ingest({"kind": "done", "owner": "b", "fence": 1,
                               "at": 40, "trace_id": "d-wrong"})
        self.assertEqual(wrong["reason"], "reject_owner_mismatch")
        self.assertEqual(engine.state, CLAIMED)

    def test_future_and_regressed_trace_do_not_touch_ladder(self):
        from fault_injection import DeadClaimTakeover
        engine = DeadClaimTakeover("e-future")
        engine.ingest({"kind": "claim", "owner": "a", "fence": 1,
                       "at": 0, "trace_id": "c"})
        self.assertEqual(engine.tick(400)["action"], "ping")
        future = engine.ingest(
            {"kind": "heartbeat", "owner": "a", "fence": 1, "at": 10 ** 9,
             "trace_id": "h-future", "progress": "x", "next_step": "y"})
        self.assertEqual(future["reason"], "reject_future_trace")
        self.assertEqual((engine.last_trace_at, engine.ping_count), (0, 1))
        # Watchdog still fires; future trace did not silence it.
        self.assertEqual(engine.tick(580)["action"], "ping")
        self.assertEqual(engine.ping_count, 2)
        # Corrected resend of the rejected trace_id still lands.
        ok = engine.ingest(
            {"kind": "heartbeat", "owner": "a", "fence": 1, "at": 600,
             "trace_id": "h-future", "progress": "x", "next_step": "y"})
        self.assertEqual(ok["reason"], "trace_heartbeat_accepted")
        regressed = DeadClaimTakeover("e-regression")
        regressed.ingest({"kind": "claim", "owner": "a", "fence": 1,
                          "at": 1000, "trace_id": "c"})
        out = regressed.ingest(
            {"kind": "heartbeat", "owner": "a", "fence": 1, "at": 0,
             "trace_id": "h-old", "progress": "x", "next_step": "y"})
        self.assertEqual(out["reason"], "reject_time_regression")
        self.assertEqual(regressed.last_trace_at, 1000)

    def test_malformed_tick_fail_closed_no_ping_takeover(self):
        from fault_injection import DeadClaimTakeover
        engine = DeadClaimTakeover("e-tick")
        engine.ingest({"kind": "claim", "owner": "a", "fence": 1,
                       "at": 0, "trace_id": "c"})
        self.assertEqual(engine.tick(400)["action"], "ping")
        for bad in (float("nan"), float("inf"), float("-inf"), 10 ** 400,
                    "580", None, True, [580]):
            out = engine.tick(bad)
            self.assertEqual(out["action"], "reject_trace", bad)
            self.assertEqual(
                out["reason"], "reject_malformed_tick:not_finite_number")
            self.assertEqual((engine.ping_count, engine.fence,
                              engine.owner, engine.last_trace_at),
                             (1, 1, "a", 0), bad)
        # Repeated malformed ticks cannot exhaust pings or take over;
        # the next valid tick still pings normally.
        self.assertEqual(engine.tick(580)["action"], "ping")
        self.assertEqual(engine.ping_count, 2)

    def test_empty_checkpoint_does_not_reset_ladder(self):
        from fault_injection import DeadClaimTakeover
        for extra, reason in (
                ({"progress": " ", "next_step": "x"}, "empty_checkpoint"),
                ({}, "empty_checkpoint"),
                ({"progress": "working"}, "one_line_checkpoint"),
                ({"progress": "working", "next_step": " "},
                 "one_line_checkpoint")):
            engine = DeadClaimTakeover("e-checkpoint")
            engine.ingest({"kind": "claim", "owner": "a", "fence": 1,
                           "at": 0, "trace_id": "c"})
            self.assertEqual(engine.tick(400)["action"], "ping")
            out = engine.ingest(
                {"kind": "checkpoint", "owner": "a", "fence": 1, "at": 410,
                 "trace_id": "cp", **extra})
            self.assertEqual(out["action"], "reject_trace", extra)
            self.assertIn(reason, out["reason"])
            self.assertEqual((engine.last_trace_at, engine.ping_count),
                             (0, 1), extra)
        engine = DeadClaimTakeover("e-checkpoint-ok")
        engine.ingest({"kind": "claim", "owner": "a", "fence": 1,
                       "at": 0, "trace_id": "c"})
        engine.tick(400)
        ok = engine.ingest(
            {"kind": "checkpoint", "owner": "a", "fence": 1, "at": 410,
             "trace_id": "cp", "progress": "half", "next_step": "finish"})
        self.assertEqual(ok["reason"], "trace_checkpoint_accepted")
        self.assertEqual(engine.ping_count, 0)

    def test_unsafe_strings_rejected_before_winner_slot(self):
        from fault_injection import DeadClaimTakeover, validate_trace
        surrogate = "worker-\ud800"
        cases = [
            {"kind": "claim", "owner": surrogate, "fence": 1, "at": 0,
             "trace_id": "c"},
            {"kind": "claim", "owner": "worker-\x01", "fence": 1, "at": 0,
             "trace_id": "c"},
            {"kind": "claim", "owner": "a", "fence": 1, "at": 0,
             "trace_id": "c-\udfff"},
            {"kind": "heartbeat", "owner": "a", "fence": 1, "at": 10,
             "trace_id": "h", "progress": "x\x7f", "next_step": "y"},
            {"kind": "checkpoint", "owner": "a", "fence": 1, "at": 10,
             "trace_id": "cp", "progress": "x",
             "next_step": "y\ud800"},
        ]
        for trace in cases:
            self.assertIn("unsafe_string", validate_trace(trace), trace)
        engine = DeadClaimTakeover("e-unsafe")
        out = engine.ingest(cases[0])
        self.assertEqual(out["action"], "reject_trace")
        self.assertEqual((engine.state, engine.owner), (ASSIGNED, None))
        # Corrected resend with same trace_id lands; unsafe heartbeat
        # after CLAIM does not touch last_trace/ladder.
        engine.ingest({"kind": "claim", "owner": "a", "fence": 1,
                       "at": 0, "trace_id": "c"})
        engine.tick(400)
        out = engine.ingest(cases[3])
        self.assertIn("unsafe_string:progress", out["reason"])
        self.assertEqual((engine.last_trace_at, engine.ping_count), (0, 1))


    def test_unknown_takeover_scenario_rejected(self):
        from fault_injection import simulate_takeover
        with self.assertRaises(ValueError):
            simulate_takeover("meteor_strike")


if __name__ == "__main__":
    unittest.main(verbosity=2)
