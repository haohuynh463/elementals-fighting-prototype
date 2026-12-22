"""Fault-injection tests for execution lease/resume/penalty (Issue #141).

Replays: slice A/B claim-heartbeat silence, 22:24-22:45 ping-no-resume,
duplicate ping/CLAIM/wake, stale STATUS, worker death after CLAIM and
after heartbeat, approval-card block (planned vs unplanned), breaker
cap suppression, empty heartbeat, wait without deadline.
"""
import unittest

from tools.lead_automation import execution_lease as el


class TestLeaseStateMachine(unittest.TestCase):
    def setUp(self):
        self.reg = el.new_registry()
        el.create_lease(self.reg, event_id="e", role="platform",
                        issue=141, now=0)

    def test_every_active_state_has_deadline_and_action(self):
        lease = self.reg["leases"]["e"]
        self.assertEqual(lease["deadline"], 60)
        for state in ("assigned", "claimed", "working"):
            self.assertIn(state, el.OVERDUE_ACTION)

    def test_duplicate_assign_deduped_no_penalty(self):
        out = el.create_lease(self.reg, event_id="e", role="platform",
                              issue=141, now=5)
        self.assertEqual(out["result"], "duplicate_existing")
        self.assertEqual(self.reg["pilot"]["status"], "running")

    def test_atomic_claim_single_winner_duplicate_is_penalty(self):
        self.assertEqual(el.claim(self.reg, event_id="e", worker="w1",
                                  now=10)["result"], "claimed")
        out = el.claim(self.reg, event_id="e", worker="w2", now=11)
        self.assertEqual(out["result"], "duplicate_existing")
        self.assertEqual(self.reg["pilot"]["status"], "FAIL")
        self.assertEqual(self.reg["pilot"]["frozen"],
                         ["rollout", "game", "ai_free"])

    def test_empty_heartbeat_never_extends_deadline(self):
        el.claim(self.reg, event_id="e", worker="w1", now=10)
        deadline = self.reg["leases"]["e"]["deadline"]
        out = el.heartbeat(self.reg, event_id="e", generation=1, now=100)
        self.assertEqual(out["result"], "rejected_no_progress")
        self.assertEqual(self.reg["leases"]["e"]["deadline"], deadline)
        el.heartbeat(self.reg, event_id="e", generation=1, now=110)
        kinds = [i["kind"] for i in self.reg["incidents"]]
        self.assertIn("empty_heartbeat_stall", kinds)

    def test_checkpoint_requires_changed_progress_and_evidence(self):
        el.claim(self.reg, event_id="e", worker="w1", now=10)
        ok = el.checkpoint(self.reg, event_id="e", generation=1,
                           progress_hash="h1", evidence="PR pushed", now=50)
        self.assertEqual(ok["result"], "checkpoint")
        same = el.checkpoint(self.reg, event_id="e", generation=1,
                             progress_hash="h1", evidence="again", now=60)
        self.assertEqual(same["result"], "rejected_no_progress")

    def test_fenced_generation_cannot_checkpoint_or_finish(self):
        el.claim(self.reg, event_id="e", worker="w1", now=10)
        el.evaluate(self.reg, now=1000)  # resume fences generation 1
        out = el.checkpoint(self.reg, event_id="e", generation=1,
                            progress_hash="h", evidence="late", now=1001)
        self.assertEqual(out["result"], "fenced")
        out = el.transition(self.reg, event_id="e", generation=1,
                            to="done", now=1002)
        self.assertEqual(out["result"], "fenced")


class TestResumeAndPingDedupe(unittest.TestCase):
    def test_silence_resume_twice_then_escalate_no_spam(self):
        sim = el.simulate(el.fault_scenarios()["claim_heartbeat_silence"])
        actions = [a["action"] for t in sim["trace"] if t["op"] == "evaluate"
                   for a in t["out"]["actions"]]
        self.assertEqual(actions, ["resume", "resume", "escalate_lead",
                                   "deduped_no_ping"])
        reg = sim["registry"]
        self.assertEqual(reg["leases"]["e1"]["resume_attempts"], 2)
        self.assertEqual(reg["pilot"]["status"], "FAIL")
        self.assertIn("claim_heartbeat_silence",
                      [i["kind"] for i in reg["incidents"]])
        self.assertEqual(reg["pilot"]["required"],
                         el.REQUIRED_AFTER_PENALTY)

    def test_duplicate_ping_same_event_kind_deadline_deduped(self):
        reg = el.new_registry()
        el.create_lease(reg, event_id="e", role="qa", issue=141, now=0)
        el.claim(reg, event_id="e", worker="w1", now=10)
        lease = reg["leases"]["e"]
        lease["resume_attempts"] = el.MAX_RESUMES
        first = el.evaluate(reg, now=1000)
        second = el.evaluate(reg, now=1001)
        self.assertEqual(first[0]["action"], "escalate_lead")
        self.assertEqual(second[0]["action"], "deduped_no_ping")

    def test_worker_death_after_claim_resumes_exact_event(self):
        reg = el.new_registry()
        el.create_lease(reg, event_id="e", role="platform", issue=141, now=0)
        el.claim(reg, event_id="e", worker="dead", now=10)
        actions = el.evaluate(reg, now=1000)
        self.assertEqual(actions[0]["action"], "resume")
        # New generation can claim; the dead worker's generation is fenced.
        gen = reg["leases"]["e"]["generation"]
        self.assertEqual(el.claim(reg, event_id="e", worker="w2", now=1001,
                                  expected_generation=gen)["result"],
                         "claimed")

    def test_progress_resets_resume_budget(self):
        reg = el.new_registry()
        el.create_lease(reg, event_id="e", role="platform", issue=141, now=0)
        el.claim(reg, event_id="e", worker="w1", now=10)
        el.evaluate(reg, now=1000)
        gen = reg["leases"]["e"]["generation"]
        el.claim(reg, event_id="e", worker="w2", now=1001)
        el.checkpoint(reg, event_id="e", generation=gen,
                      progress_hash="h", evidence="resumed work", now=1010)
        self.assertEqual(reg["leases"]["e"]["resume_attempts"], 0)


class TestPenaltyGate(unittest.TestCase):
    def test_all_non_wake_stalls_fail_pilot(self):
        for kind in el.PENALTY_WEIGHTS:
            reg = el.new_registry()
            inc = el.record_incident(reg, kind=kind, event_id="e", now=0)
            self.assertTrue(inc["penalty"], kind)
            self.assertGreater(inc["weight"], 0, kind)
            self.assertEqual(reg["pilot"]["status"], "FAIL", kind)
            self.assertEqual(reg["pilot"]["frozen"], el.FREEZE_ON_PENALTY)

    def test_wake_only_kinds_measured_not_penalised(self):
        for kind in el.WAKE_KINDS:
            reg = el.new_registry()
            inc = el.record_incident(reg, kind=kind, event_id="e", now=0)
            self.assertFalse(inc["penalty"], kind)
            self.assertEqual(reg["pilot"]["status"], "running", kind)

    def test_unknown_stall_defaults_to_penalty(self):
        reg = el.new_registry()
        inc = el.record_incident(reg, kind="some_new_process_stall",
                                 event_id="e", now=0)
        self.assertTrue(inc["penalty"])
        self.assertEqual(reg["pilot"]["status"], "FAIL")

    def test_stale_status_and_breaker_cap_are_penalty_incidents(self):
        reg = el.new_registry()
        el.record_incident(reg, kind="stale_reconcile_clears_expectation",
                           event_id="e", now=0, detail="seq270 < seq271")
        el.record_incident(reg, kind="breaker_suppress_no_warning",
                           event_id="e", now=1, detail="cap suppressed")
        self.assertEqual([i["weight"] for i in reg["incidents"]], [85, 80])

    def test_wait_without_deadline_is_incident_and_gets_deadline(self):
        reg = el.new_registry()
        el.create_lease(reg, event_id="e", role="platform", issue=141, now=0)
        reg["leases"]["e"]["deadline"] = None
        actions = el.evaluate(reg, now=10)
        self.assertEqual(actions[0]["action"], "deadline_assigned")
        self.assertEqual(reg["pilot"]["status"], "FAIL")


class TestCardPlanGuard(unittest.TestCase):
    PLAN = {"lead_approved": True, "operation": "cloudflare:deploy",
            "account": "platform", "purpose": "deploy breaker fix",
            "expected_cards": 1, "window_start": 100, "window_end": 200}

    def test_unplanned_card_blocked_before_operation(self):
        reg = el.new_registry()
        out = el.guard_card_operation(
            reg, operation="cloudflare:deploy", account="platform",
            event_id="e", now=150, plan=None)
        self.assertEqual(out["result"], "BLOCKED_SYSTEM")
        self.assertEqual(reg["incidents"][0]["kind"], "unplanned_card")
        self.assertEqual(reg["pilot"]["status"], "FAIL")

    def test_planned_card_allowed_only_inside_plan(self):
        reg = el.new_registry()
        ok = el.guard_card_operation(
            reg, operation="cloudflare:deploy", account="platform",
            event_id="e", now=150, plan=dict(self.PLAN))
        self.assertEqual(ok["result"], "allowed_planned_card")
        for bad in (dict(self.PLAN, account="other"),
                    dict(self.PLAN, operation="kv:delete"),
                    dict(self.PLAN, lead_approved=False),
                    dict(self.PLAN, expected_cards=0)):
            out = el.guard_card_operation(
                reg, operation="cloudflare:deploy", account="platform",
                event_id="e", now=150, plan=bad)
            self.assertEqual(out["result"], "BLOCKED_SYSTEM", bad)
        out = el.guard_card_operation(
            reg, operation="cloudflare:deploy", account="platform",
            event_id="e", now=999, plan=dict(self.PLAN))
        self.assertEqual(out["result"], "BLOCKED_SYSTEM")  # outside window


class TestOverheadAndScenarios(unittest.TestCase):
    def test_overhead_counters_reported(self):
        sim = el.simulate(el.fault_scenarios()["duplicate_wake_and_ping"])
        self.assertGreater(sim["overhead"]["decisions"], 0)
        self.assertIn("latency_ms_per_decision", sim["overhead"])

    def test_builtin_scenarios_all_replay(self):
        for name, events in el.fault_scenarios().items():
            sim = el.simulate(events)
            self.assertEqual(len(sim["trace"]), len(events), name)


if __name__ == "__main__":
    unittest.main()


class TestAtomicPrDedupeAndRewardWindow(unittest.TestCase):
    def test_second_pr_same_event_blocked_160_161_replay(self):
        reg = el.new_registry()
        first = el.guard_pr_creation(reg, event_id="e", pr_number=161,
                                     head="770a850", now=0)
        second = el.guard_pr_creation(reg, event_id="e", pr_number=160,
                                      head="aa3cb79", now=1)
        self.assertEqual(first["result"], "canonical_pr")
        self.assertEqual(second["result"], "blocked_duplicate_pr")
        self.assertEqual(second["canonical_pr"], 161)
        self.assertEqual(reg["pilot"]["status"], "FAIL")

    def test_same_pr_reregister_is_idempotent(self):
        reg = el.new_registry()
        el.guard_pr_creation(reg, event_id="e", pr_number=161,
                             head="770a850", now=0)
        out = el.guard_pr_creation(reg, event_id="e", pr_number=161,
                                   head="770a850", now=1)
        self.assertEqual(out["result"], "canonical_pr")
        self.assertEqual(reg["pilot"]["status"], "running")

    def test_reward_window_not_clean_after_penalty_incident(self):
        reg = el.new_registry()
        after_end = "2026-12-23T17:00:01+07:00"
        self.assertTrue(el.reward_window_status(
            reg, now=after_end)["reward_claimable"])
        el.record_incident(reg, kind="duplicate_ping_claim_pr",
                           event_id="e", now=0, detail="PR #160/#161")
        status = el.reward_window_status(reg, now=after_end)
        self.assertFalse(status["clean"])
        self.assertFalse(status["reward_claimable"])
        self.assertEqual(status["end"], "2026-12-23T17:00:00+07:00")

    def test_reward_not_claimable_before_window_end(self):
        # Minor (QA FAIL PR #161): clean is not enough before the end;
        # omitted/malformed now also fails closed.
        reg = el.new_registry()
        before = el.reward_window_status(
            reg, now="2026-12-23T16:59:59+07:00")
        self.assertTrue(before["clean"])
        self.assertFalse(before["window_ended"])
        self.assertFalse(before["reward_claimable"])
        self.assertFalse(el.reward_window_status(reg)["reward_claimable"])
        self.assertFalse(el.reward_window_status(
            reg, now="bad")["reward_claimable"])


class TestQaFailF1F2Fixes(unittest.TestCase):
    """Fault injection for QA FAIL exact-head 9e8919c (PR #161)."""

    def setUp(self):
        self.reg = el.new_registry()
        el.create_lease(self.reg, event_id="e", role="platform",
                        issue=141, now=0)

    def test_f1_reclaim_same_worker_never_extends_deadline(self):
        # QA probe: claim t=10 -> 190; re-claim t=100/250 must stay 190.
        self.assertEqual(el.claim(self.reg, event_id="e", worker="w1",
                                  now=10)["deadline"], 190)
        for now in (100, 250):
            out = el.claim(self.reg, event_id="e", worker="w1", now=now)
            self.assertEqual(out["result"], "already_claimed_idempotent")
            self.assertEqual(out["deadline"], 190)
        lease = self.reg["leases"]["e"]
        self.assertEqual(lease["state"], "claimed")
        self.assertEqual(lease["deadline"], 190)
        self.assertEqual(lease["checkpoints"], 0)
        self.assertEqual(self.reg["incidents"], [])
        # Coordinator still resumes on the original deadline.
        actions = el.evaluate(self.reg, now=191)
        self.assertEqual([a["action"] for a in actions], ["resume"])

    def test_f1_reclaim_while_working_keeps_state_and_deadline(self):
        el.claim(self.reg, event_id="e", worker="w1", now=10)
        el.checkpoint(self.reg, event_id="e", generation=1, worker="w1",
                      progress_hash="h1", evidence="PR pushed", now=50)
        deadline = self.reg["leases"]["e"]["deadline"]
        out = el.claim(self.reg, event_id="e", worker="w1", now=100)
        self.assertEqual(out["result"], "already_claimed_idempotent")
        self.assertEqual(self.reg["leases"]["e"]["state"], "working")
        self.assertEqual(self.reg["leases"]["e"]["deadline"], deadline)

    def test_f2_checkpoint_from_assigned_rejected(self):
        out = el.checkpoint(self.reg, event_id="e", generation=1,
                            progress_hash="h1", evidence="x", now=10)
        self.assertEqual(out["result"], "rejected_invalid_state")
        lease = self.reg["leases"]["e"]
        self.assertEqual(lease["state"], "assigned")
        self.assertIsNone(lease["worker"])
        self.assertEqual(lease["checkpoints"], 0)
        self.assertEqual(lease["deadline"], 60)

    def test_f2_checkpoint_wrong_worker_rejected(self):
        el.claim(self.reg, event_id="e", worker="w1", now=10)
        out = el.checkpoint(self.reg, event_id="e", generation=1,
                            worker="w2", progress_hash="h1",
                            evidence="x", now=20)
        self.assertEqual(out["result"], "rejected_wrong_worker")
        self.assertEqual(self.reg["leases"]["e"]["state"], "claimed")
        self.assertEqual(self.reg["leases"]["e"]["deadline"], 190)

    def test_f2_transition_from_assigned_rejected_all_terminal(self):
        for to in ("done", "blocked", "yield"):
            reg = el.new_registry()
            el.create_lease(reg, event_id="e", role="platform",
                            issue=141, now=0)
            out = el.transition(reg, event_id="e", generation=1,
                                to=to, now=10)
            self.assertEqual(out["result"], "rejected_invalid_state", to)
            self.assertEqual(reg["leases"]["e"]["state"], "assigned")

    def test_f2_transition_wrong_worker_and_retransition_rejected(self):
        el.claim(self.reg, event_id="e", worker="w1", now=10)
        out = el.transition(self.reg, event_id="e", generation=1,
                            worker="w2", to="done", now=20)
        self.assertEqual(out["result"], "rejected_wrong_worker")
        self.assertEqual(self.reg["leases"]["e"]["state"], "claimed")
        ok = el.transition(self.reg, event_id="e", generation=1,
                           worker="w1", to="done", now=30)
        self.assertEqual(ok["result"], "done")
        again = el.transition(self.reg, event_id="e", generation=1,
                              worker="w1", to="blocked", now=40)
        self.assertEqual(again["result"], "rejected_invalid_state")
        self.assertEqual(self.reg["leases"]["e"]["state"], "done")

    def test_minor_malformed_card_plan_fails_closed(self):
        plan = {"lead_approved": True, "operation": "cloudflare:deploy",
                "account": "platform", "purpose": "x",
                "expected_cards": 1, "window_start": 100,
                "window_end": 200}
        for bad in (dict(plan, window_start="bad"),
                    dict(plan, window_end=None),
                    dict(plan, window_start=True),
                    dict(plan, expected_cards=True),
                    "not-a-dict"):
            reg = el.new_registry()
            out = el.guard_card_operation(
                reg, operation="cloudflare:deploy", account="platform",
                event_id="e", now=150, plan=bad)
            self.assertEqual(out["result"], "BLOCKED_SYSTEM", bad)
            self.assertEqual(reg["incidents"][0]["kind"],
                             "unplanned_card")
