"""Fault-injection tests for execution lease/resume (Issue #141).

Matrix: LEASE-1 state machine/deadlines, LEASE-2 resume<=2+fence+
escalate-once, LEASE-3 ping dedupe, LEASE-4 atomic claim/checkpoint
(empty heartbeat never extends), LEASE-5 simulator replays (slice A/B,
22:24-22:45, stale STATUS, duplicate wake, card, breaker),
LEASE-6 penalty gate, LEASE-7 overhead/checksum dry-run.
"""

import unittest

from tools.lead_automation.execution_lease import (
    MAX_RESUME_ATTEMPTS,
    PENALTY_WEIGHTS,
    STATE_POLICY,
    LeaseStore,
    evaluate_penalty_gate,
    measure_overhead,
    module_checksum,
    simulate,
)


def claimed_store(event="evt"):
    store = LeaseStore()
    store.assign(event, "platform", 141, 0)
    store.claim(event, "worker-a", 10)
    return store


class TestStateMachine(unittest.TestCase):
    def test_lease1_every_state_has_deadline_and_action(self):
        for state, policy in STATE_POLICY.items():
            self.assertIn("overdue_action", policy, state)
            if state != "done":
                self.assertGreater(policy["deadline_s"], 0, state)

    def test_lease1_illegal_transition_rejected(self):
        store = LeaseStore()
        store.assign("evt", "platform", 141, 0)
        with self.assertRaises(ValueError):
            store.transition("evt", "worker-a", 5, "done", 1)

    def test_lease1_yield_fences_and_reassigns(self):
        store = claimed_store()
        result = store.transition("evt", "worker-a", 20, "yield", 1)
        self.assertEqual(result["generation"], 2)
        actions = store.tick(20 + 61)
        self.assertEqual([a["action"] for a in actions], ["reassign"])
        self.assertEqual(store.get("evt").state, "assigned")


class TestResume(unittest.TestCase):
    def test_lease2_resume_at_most_twice_then_escalate_once(self):
        store = claimed_store()
        actions = []
        for t in (400, 800, 1200, 1600, 2000):
            actions.extend(store.tick(t))
            lease = store.get("evt")
            if lease.state == "assigned":
                store.claim("evt", "worker-b", t, generation=lease.generation)
        kinds = [a["action"] for a in actions]
        self.assertEqual(kinds.count("resume"), MAX_RESUME_ATTEMPTS)
        self.assertEqual(kinds.count("escalate_lead"), 1)

    def test_lease2_resume_fences_old_generation(self):
        store = claimed_store()
        store.tick(400)
        lease = store.get("evt")
        self.assertEqual(lease.generation, 2)
        stale = store.checkpoint("evt", "worker-a", 410, "late", generation=1)
        self.assertEqual(stale["result"], "fenced")

    def test_lease3_duplicate_ping_same_deadline_suppressed(self):
        store = claimed_store()
        first = store.ping("evt", "heartbeat_overdue", 400)
        second = store.ping("evt", "heartbeat_overdue", 405)
        self.assertEqual(first["result"], "ping_sent")
        self.assertEqual(second["result"], "ping_suppressed_duplicate")


class TestAtomicClaimCheckpoint(unittest.TestCase):
    def test_lease4_duplicate_claim_changes_nothing(self):
        store = claimed_store()
        dup = store.claim("evt", "cron", 11)
        self.assertEqual(dup["result"], "duplicate_claim")
        self.assertEqual(store.get("evt").owner, "worker-a")

    def test_lease4_empty_heartbeat_never_extends(self):
        store = claimed_store()
        deadline = store.get("evt").deadline
        for t in (100, 200, 300):
            result = store.checkpoint("evt", "worker-a", t, "", generation=1)
            self.assertEqual(result["result"], "empty_heartbeat_no_extension")
        self.assertEqual(store.get("evt").deadline, deadline)

    def test_lease4_unchanged_progress_does_not_extend(self):
        store = claimed_store()
        first = store.checkpoint("evt", "worker-a", 100, "pr-open", 1)
        again = store.checkpoint("evt", "worker-a", 200, "pr-open", 1)
        self.assertEqual(again["deadline"], first["deadline"])

    def test_lease4_real_progress_extends_and_moves_to_working(self):
        store = claimed_store()
        result = store.checkpoint("evt", "worker-a", 100, "pr-open", 1)
        self.assertEqual(store.get("evt").state, "working")
        self.assertGreater(result["deadline"], 310)


class TestSimulator(unittest.TestCase):
    def test_lease5_all_scenarios_present(self):
        names = [s["scenario"] for s in simulate()["scenarios"]]
        self.assertEqual(names, [
            "slice_a_claim_then_silent",
            "slice_b_heartbeat_then_silent",
            "incident_2224_2245_duplicate_ping",
            "stale_status",
            "duplicate_wake",
            "card_blocked",
            "breaker_cap",
        ])

    def test_lease5_slice_replays_resume_then_escalate(self):
        for scenario in simulate()["scenarios"][:2]:
            result = scenario["trace"][0]["result"]
            self.assertEqual(result["resume_attempts"], MAX_RESUME_ATTEMPTS)
            self.assertTrue(result["escalated"])

    def test_lease5_2224_duplicate_ping_one_sent_one_suppressed(self):
        scenario = simulate()["scenarios"][2]
        result = scenario["trace"][0]["result"]
        self.assertEqual(result["pings"],
                         ["ping_sent", "ping_suppressed_duplicate"])
        self.assertEqual(result["actions"][0]["action"], "resume")

    def test_lease5_stale_status_ignored(self):
        scenario = simulate()["scenarios"][3]
        self.assertEqual(scenario["trace"][0]["result"]["result"],
                         "stale_status_ignored")

    def test_lease5_card_blocked_escalates_once(self):
        scenario = simulate()["scenarios"][5]
        result = scenario["trace"][0]["result"]
        self.assertEqual(len(result["actions_at_deadline"]), 1)
        self.assertEqual(result["actions_later"], [])


class TestPenaltyGate(unittest.TestCase):
    def test_lease6_each_severe_category_fails_pilot_and_freezes(self):
        for category in PENALTY_WEIGHTS:
            gate = evaluate_penalty_gate([category])
            self.assertEqual(gate["pilot"], "FAIL", category)
            self.assertEqual(gate["freeze"], ["rollout", "game", "ai_free"])
            self.assertIn("fault_injection_replay", gate["required_actions"])
            self.assertIn("rollback_faulty_policy", gate["required_actions"])

    def test_lease6_clean_pilot_passes(self):
        gate = evaluate_penalty_gate([])
        self.assertEqual(gate["pilot"], "PASS")
        self.assertEqual(gate["penalty_score"], 0)

    def test_lease6_unknown_category_rejected_loudly(self):
        with self.assertRaises(ValueError):
            evaluate_penalty_gate(["typo_category"])


class TestOverheadChecksum(unittest.TestCase):
    def test_lease7_overhead_measured(self):
        overhead = measure_overhead(n=200)
        self.assertEqual(overhead["n"], 200)
        self.assertGreaterEqual(overhead["p95_ms"], overhead["median_ms"])

    def test_lease7_checksum_for_deployed_sync(self):
        checksum = module_checksum()
        self.assertEqual(len(checksum["sha256"]), 64)
        self.assertGreater(checksum["bytes"], 0)


if __name__ == "__main__":
    unittest.main()
