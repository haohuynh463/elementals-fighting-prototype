#!/usr/bin/env python3
"""Fault-injection tests for the canonical idle-guard (Issue #141).

Contract (Lead work order 8011752245 / QA NOT_READY 8009254721):
ready queue + idle/done role + no active expectation -> alert exactly once
per dedupe key; active role, empty/not-ready queue, active expectation,
unknown state and stale STATUS seq -> silence.  Deterministic, read-only:
no assignment, no GitHub write anywhere in the module.
"""
import copy
import unittest

from tools.lead_automation import idle_guard
from tools.lead_automation.idle_guard import evaluate, normalize_state


def snapshot(**overrides):
    base = {
        "status_seq": 626,
        "roles": {"platform": "idle"},
        "queue": [{"role": "platform",
                   "work_key": "platform:idle-guard:canonicalize:v1",
                   "issue": 141, "ready": True}],
        "expectations": [],
    }
    base.update(overrides)
    return base


class IdleGuardAlertTest(unittest.TestCase):
    def test_ready_plus_idle_alerts_exactly_once(self):
        result = evaluate(snapshot(), {})
        self.assertEqual(len(result["alerts"]), 1)
        alert = result["alerts"][0]
        self.assertEqual(alert["role"], "platform")
        self.assertEqual(
            alert["dedupe_key"],
            "idle-guard:platform:platform:idle-guard:canonicalize:v1")
        self.assertFalse(result["stale"])
        self.assertIn("overhead_ms", result)

    def test_ready_plus_done_alerts(self):
        result = evaluate(snapshot(roles={"platform": "done"}), {})
        self.assertEqual(len(result["alerts"]), 1)

    def test_dedupe_no_repeat_alert_on_fresher_seq(self):
        first = evaluate(snapshot(), {})
        second = evaluate(snapshot(status_seq=627), first["state"])
        third = evaluate(snapshot(status_seq=700), second["state"])
        self.assertEqual(second["alerts"], [])
        self.assertEqual(third["alerts"], [])
        self.assertEqual(second["observations"][0]["result"],
                         "already_alerted")
        self.assertEqual(third["state"]["status_seq_watermark"], 700)

    def test_new_work_key_alerts_again(self):
        first = evaluate(snapshot(), {})
        snap = snapshot(status_seq=627, queue=[{
            "role": "platform", "work_key": "platform:next:v1",
            "ready": True}])
        self.assertEqual(len(evaluate(snap, first["state"])["alerts"]), 1)


class IdleGuardSilenceTest(unittest.TestCase):
    def test_active_role_is_silent(self):
        for state in ("assigned", "claimed", "working", "blocked",
                      "needs-help", "working-idle-guard-canonicalize"):
            with self.subTest(state=state):
                result = evaluate(snapshot(roles={"platform": state}), {})
                self.assertEqual(result["alerts"], [])
                self.assertEqual(result["observations"][0]["result"],
                                 "role_active")

    def test_empty_queue_is_silent(self):
        result = evaluate(snapshot(queue=[]), {})
        self.assertEqual(result["alerts"], [])
        self.assertEqual(result["observations"][0]["result"], "queue_empty")

    def test_not_ready_queue_is_silent(self):
        snap = snapshot(queue=[{"role": "platform", "work_key": "w:1",
                                "ready": False}])
        result = evaluate(snap, {})
        self.assertEqual(result["alerts"], [])
        self.assertEqual(result["observations"][0]["result"],
                         "queue_not_ready")

    def test_active_expectation_is_silent(self):
        snap = snapshot(expectations=[{
            "role": "platform", "event_id": "platform-x-1",
            "state": "working"}])
        result = evaluate(snap, {})
        self.assertEqual(result["alerts"], [])
        self.assertEqual(result["observations"][0]["result"],
                         "expectation_active")

    def test_terminal_expectation_does_not_block_alert(self):
        snap = snapshot(expectations=[{
            "role": "platform", "event_id": "platform-x-1",
            "state": "done"}])
        self.assertEqual(len(evaluate(snap, {})["alerts"]), 1)

    def test_unknown_role_state_is_silent(self):
        result = evaluate(snapshot(roles={"platform": "mystery"}), {})
        self.assertEqual(result["alerts"], [])
        self.assertEqual(result["observations"][0]["result"],
                         "unknown_role_state")
        result = evaluate(snapshot(roles={}), {})
        self.assertEqual(result["alerts"], [])


class IdleGuardStaleSeqTest(unittest.TestCase):
    def test_stale_seq_never_alerts_and_watermark_holds(self):
        state = {"alerted": [], "status_seq_watermark": 630}
        result = evaluate(snapshot(status_seq=626), state)
        self.assertEqual(result["alerts"], [])
        self.assertTrue(result["stale"])
        self.assertEqual(result["observations"][0]["result"],
                         "stale_status_seq")
        self.assertEqual(result["state"]["status_seq_watermark"], 630)
        self.assertEqual(result["state"]["alerted"], [])

    def test_stale_snapshot_cannot_unblock_duplicate(self):
        # Fresher STATUS assigned the work (role working, alert recorded);
        # a lagging idle-looking snapshot must not alert again.
        first = evaluate(snapshot(status_seq=630), {})
        stale = evaluate(snapshot(status_seq=626), first["state"])
        self.assertEqual(stale["alerts"], [])


class IdleGuardDeterminismTest(unittest.TestCase):
    def test_order_independent_and_inputs_not_mutated(self):
        snap = snapshot(
            roles={"platform": "idle", "qa": "idle"},
            queue=[{"role": "qa", "work_key": "qa:v1", "ready": True},
                   {"role": "platform", "work_key": "platform:v1",
                    "ready": True}])
        original = copy.deepcopy(snap)
        a = evaluate(snap, {})
        b = evaluate(snapshot(
            roles={"qa": "idle", "platform": "idle"},
            queue=list(reversed(snap["queue"]))), {})
        self.assertEqual([x["dedupe_key"] for x in a["alerts"]],
                         [x["dedupe_key"] for x in b["alerts"]])
        self.assertEqual(snap, original)

    def test_normalize_compound_states(self):
        self.assertEqual(normalize_state("working-idle-guard"), "working")
        self.assertEqual(normalize_state("idle"), "idle")
        self.assertEqual(normalize_state("needs-help"), "needs-help")
        self.assertEqual(normalize_state(None), "")

    def test_module_has_no_network_or_github_write_surface(self):
        with open(idle_guard.__file__, encoding="utf-8") as f:
            source = f.read()
        for forbidden in ("urllib", "requests", "socket", "http.client",
                          "subprocess", "os.system"):
            self.assertNotIn(forbidden, source)

    def test_overhead_is_measured_and_small(self):
        bench = idle_guard.benchmark(items=100, rounds=50)
        self.assertEqual(bench["items"], 100)
        # Generous bound: catches pathological regressions, not CI noise.
        self.assertLess(bench["median_overhead_ms"], 50)

    def test_dry_run_replay_contract(self):
        replay = idle_guard.dry_run_replay()
        self.assertEqual(len(replay["first_alerts"]), 1)
        self.assertEqual(replay["second_alerts"], [])
        self.assertEqual(replay["stale_alerts"], [])
        self.assertTrue(replay["stale"])


if __name__ == "__main__":
    unittest.main()
