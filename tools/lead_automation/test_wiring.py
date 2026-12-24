"""Fault-injection tests for production wiring (Issue #141, W1-W6).

Replays: stale-reconcile seq=325 deleting seq=326 expectation
(00:12:34/00:13:31 23/12/2026), watchdog false QA-heartbeat alert
23:45:32 22/12 (verdict never ingested), QA CLAIM 00:15:41 landing
8s after Lead ping 00:15:33, duplicate PR #160/#161 guard on the
wired path, unplanned approval card.
"""
import tempfile
import unittest
from pathlib import Path

from tools.lead_automation import execution_lease as el
from tools.lead_automation import wiring


def assigned(event="e", seq=330, now=0, **kw):
    reg = wiring.new_wiring_registry()
    out = wiring.assign_with_lease(
        reg, event_id=event, role="platform", issue=141, now=now,
        status_seq=seq, **kw)
    return reg, out


class TestW1AtomicAssignAndIngest(unittest.TestCase):
    def test_lease_and_expectations_before_any_writer(self):
        seen = {}
        reg = wiring.new_wiring_registry()

        def writer(step):
            def fn():
                seen[step] = (
                    "e" in reg["leases"],
                    sorted(x["kind"] for x in reg["expectations"]))
            return fn
        out = wiring.assign_with_lease(
            reg, event_id="e", role="platform", issue=141, now=0,
            status_seq=330,
            writers={s: writer(s)
                     for s in ("comment", "status", "signal")})
        self.assertEqual(out["result"], "assigned")
        self.assertEqual(out["writers_run"],
                         ["comment", "status", "signal"])
        for step in ("comment", "status", "signal"):
            self.assertEqual(seen[step],
                             (True, ["ack", "heartbeat"]), step)
        steps = [w["step"] for w in reg["write_order"]]
        self.assertEqual(steps, ["lease_and_expectations", "comment",
                                 "status", "signal"])

    def test_writer_failure_keeps_expectation_armed(self):
        reg = wiring.new_wiring_registry()

        def boom():
            raise RuntimeError("status write failed")
        out = wiring.assign_with_lease(
            reg, event_id="e", role="platform", issue=141, now=0,
            status_seq=330,
            writers={"comment": lambda: None, "status": boom})
        self.assertEqual(out["result"],
                         "assign_failed_expectation_armed")
        self.assertEqual(len(reg["expectations"]), 2)
        self.assertIn("e", reg["leases"])

    def test_duplicate_assign_runs_no_writer(self):
        reg, _ = assigned()
        calls = []
        out = wiring.assign_with_lease(
            reg, event_id="e", role="platform", issue=141, now=5,
            status_seq=331,
            writers={"comment": lambda: calls.append(1)})
        self.assertEqual(out["result"], "duplicate_existing")
        self.assertEqual(calls, [])

    def test_verdict_ingest_prevents_false_watchdog_alert(self):
        # Replay 23:45:32 false QA heartbeat alert: verdict trace
        # ingested => no alert however late the watchdog polls.
        reg, _ = assigned(event="qa")
        wiring.ingest_trace(reg, event_id="qa", kind="claim", now=10,
                            worker="qa")
        out = wiring.ingest_trace(reg, event_id="qa", kind="verdict",
                                  now=20, worker="qa")
        self.assertEqual(out["result"], "done")
        self.assertEqual(reg["expectations"], [])
        result = wiring.watchdog_evaluate(reg, now=100000)
        self.assertEqual(result["alerts"], [])
        self.assertEqual(result["actions"], [])

    def test_claim_ingest_satisfies_ack_no_false_alert(self):
        reg, _ = assigned()
        wiring.ingest_trace(reg, event_id="e", kind="claim", now=30,
                            worker="w1")
        result = wiring.watchdog_evaluate(reg, now=100)
        self.assertEqual(
            [a for a in result["alerts"] if a["kind"] == "ack"], [])


class TestW2StaleReconcile(unittest.TestCase):
    def test_stale_seq325_cannot_delete_seq326_expectation(self):
        reg, _ = assigned(event="qa-326", seq=326, now=1000)
        out = wiring.reconcile_wiring(reg, status_seq=325,
                                      active_events={}, now=1100)
        self.assertEqual(out["result"], "skipped_stale_status_seq")
        self.assertEqual(len(reg["expectations"]), 2)
        # Second stale pass (00:13:31 replay) is equally a no-op.
        out = wiring.reconcile_wiring(
            reg, status_seq=325,
            active_events={"qa-326": {"role": "qa", "issue": 141}},
            now=1200)
        self.assertEqual(out["created"], [])
        self.assertEqual(len(reg["expectations"]), 2)

    def test_done_event_never_recreated_by_reconcile(self):
        reg, _ = assigned(event="done-e", seq=326)
        wiring.ingest_trace(reg, event_id="done-e", kind="claim",
                            now=10, worker="w1")
        wiring.ingest_trace(reg, event_id="done-e", kind="done",
                            now=20, worker="w1")
        out = wiring.reconcile_wiring(
            reg, status_seq=400,
            active_events={"done-e": {"role": "platform",
                                      "issue": 141}},
            now=100)
        self.assertEqual(out["created"], [])
        self.assertEqual(reg["expectations"], [])

    def test_fresh_reconcile_creates_and_clears_reconcile_source(self):
        reg = wiring.new_wiring_registry()
        out = wiring.reconcile_wiring(
            reg, status_seq=10,
            active_events={"x": {"role": "qa", "issue": 141}}, now=0)
        self.assertEqual(out["created"], ["x"])
        out = wiring.reconcile_wiring(reg, status_seq=11,
                                      active_events={}, now=10)
        self.assertEqual(out["cleared"], ["x"])
        # Tombstoned: a later active-looking body cannot recreate it.
        out = wiring.reconcile_wiring(
            reg, status_seq=12,
            active_events={"x": {"role": "qa", "issue": 141}}, now=20)
        self.assertEqual(out["created"], [])

    def test_assign_source_never_cleared_on_absence(self):
        reg, _ = assigned(seq=10)
        out = wiring.reconcile_wiring(reg, status_seq=11,
                                      active_events={}, now=10)
        self.assertEqual(out["cleared"], [])
        self.assertEqual(len(reg["expectations"]), 2)

    def test_no_seq_body_is_noop(self):
        reg, _ = assigned(seq=10)
        out = wiring.reconcile_wiring(reg, status_seq=None,
                                      active_events={}, now=10)
        self.assertEqual(out["result"], "skipped_stale_status_seq")
        self.assertEqual(len(reg["expectations"]), 2)


class TestW3CheckpointFence(unittest.TestCase):
    def setUp(self):
        self.reg, _ = assigned()
        wiring.ingest_trace(self.reg, event_id="e", kind="claim",
                            now=10, worker="w1")

    def test_missing_worker_or_generation_rejected(self):
        for kw in ({"worker": None, "generation": 1},
                   {"worker": "w1", "generation": None}):
            out = wiring.ingest_trace(
                self.reg, event_id="e", kind="checkpoint", now=20,
                progress_hash="h1", evidence="pr", **kw)
            self.assertEqual(out["result"], "rejected_missing_fence")

    def test_wrong_worker_and_wrong_generation_rejected(self):
        out = wiring.ingest_trace(
            self.reg, event_id="e", kind="checkpoint", now=20,
            worker="w2", generation=1, progress_hash="h1",
            evidence="pr")
        self.assertEqual(out["result"], "wrong_worker")
        out = wiring.ingest_trace(
            self.reg, event_id="e", kind="checkpoint", now=20,
            worker="w1", generation=99, progress_hash="h1",
            evidence="pr")
        self.assertEqual(out["result"], "fenced")

    def test_empty_heartbeat_never_extends(self):
        deadline = self.reg["leases"]["e"]["deadline"]
        out = wiring.ingest_trace(
            self.reg, event_id="e", kind="checkpoint", now=100,
            worker="w1", generation=1, progress_hash="",
            evidence="")
        self.assertEqual(out["result"], "rejected_no_progress")
        self.assertEqual(self.reg["leases"]["e"]["deadline"], deadline)

    def test_real_checkpoint_extends(self):
        out = wiring.ingest_trace(
            self.reg, event_id="e", kind="checkpoint", now=100,
            worker="w1", generation=1, progress_hash="h1",
            evidence="branch pushed")
        self.assertEqual(out["result"], "checkpoint")
        self.assertGreater(out["deadline"], 100)


class TestW4ResumeEscalateDedupe(unittest.TestCase):
    def test_every_state_has_deterministic_action(self):
        for state in ("idle", "assigned", "pickup-late", "claimed",
                      "working", "long-running", "blocked",
                      "needs-help", "done"):
            out = wiring.state_action(state)
            self.assertTrue(out["action"], state)
            if state not in ("idle", "done"):
                self.assertTrue(out["deadline_required"], state)
        self.assertEqual(
            wiring.state_action("assigned", overdue=True,
                                resume_attempts=2)["action"],
            "escalate_lead")
        self.assertEqual(
            wiring.state_action("bogus-state")["action"],
            "escalate_lead")

    def test_resume_at_most_twice_then_escalate_deduped(self):
        reg, _ = assigned(now=0)  # ack deadline 60
        actions = []
        for now in (61, 62, 200, 400, 401, 402):
            actions += wiring.watchdog_evaluate(
                reg, now=now)["actions"]
        kinds = [a["action"] for a in actions]
        self.assertEqual(kinds.count("resume"), 2)
        self.assertEqual(kinds.count("escalate_lead"), 1)
        self.assertIn("deduped_no_ping", kinds)

    def test_ping_dedupe_and_claim_suppresses_ping(self):
        # Replay: ping 00:15:33, CLAIM 00:15:41 -- no stacked ping.
        reg, _ = assigned(event="qa", now=0)
        first = wiring.ping_worker(reg, event_id="qa", kind="ack",
                                   deadline=60, now=61)
        second = wiring.ping_worker(reg, event_id="qa", kind="ack",
                                    deadline=60, now=62)
        self.assertEqual(first["result"], "ping")
        self.assertEqual(second["result"], "deduped_no_ping")
        wiring.ingest_trace(reg, event_id="qa", kind="claim", now=69,
                            worker="qa")
        third = wiring.ping_worker(reg, event_id="qa", kind="ack",
                                   deadline=60, now=70)
        self.assertEqual(third["result"], "suppressed_claim_exists")


class TestW5CardPlanPenalty(unittest.TestCase):
    def test_unplanned_card_blocked_before_operation(self):
        reg, _ = assigned()
        out = wiring.guard_card_operation_wired(
            reg, operation="cloudflare:deploy", account="platform",
            event_id="e", now=10, plan=None)
        self.assertEqual(out["result"], "BLOCKED_SYSTEM")
        self.assertEqual(out["pilot_status"], "FAIL")
        self.assertFalse(out["reward_claimable"])

    def test_planned_card_allowed(self):
        reg, _ = assigned()
        plan = {"lead_approved": True, "operation": "op",
                "account": "platform", "purpose": "deploy",
                "expected_cards": 1, "window_start": 0,
                "window_end": 100}
        out = wiring.guard_card_operation_wired(
            reg, operation="op", account="platform", event_id="e",
            now=10, plan=plan)
        self.assertEqual(out["result"], "allowed_planned_card")

    def test_duplicate_pr_guard_on_wired_registry(self):
        reg, _ = assigned()
        self.assertEqual(el.guard_pr_creation(
            reg, event_id="e", pr_number=161, head="2487a56",
            now=10)["result"], "canonical_pr")
        out = el.guard_pr_creation(reg, event_id="e", pr_number=160,
                                   head="deadbee", now=11)
        self.assertEqual(out["result"], "blocked_duplicate_pr")
        self.assertEqual(reg["pilot"]["status"], "FAIL")


class TestW6OverheadChecksum(unittest.TestCase):
    def test_overhead_measured_per_assignment(self):
        reg, out = assigned()
        wiring.ingest_trace(reg, event_id="e", kind="claim", now=10,
                            worker="w1")
        overhead = wiring.overhead_for_event(reg, "e")
        self.assertTrue(overhead["measured"])
        self.assertGreaterEqual(overhead["decisions"], 2)
        self.assertIn("latency_ms", overhead)
        self.assertIn("token_proxy", overhead)
        self.assertFalse(
            wiring.overhead_for_event(reg, "nope")["measured"])

    def test_checksum_manifest_and_dry_run_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for name in wiring.CANONICAL_FILES:
                (base / name).write_text(f"# {name}\n")
            manifest = wiring.checksum_manifest(base)
            self.assertEqual(
                wiring.verify_manifest(manifest, base)["result"],
                "in_sync")
            (base / "wiring.py").write_text("# tampered\n")
            out = wiring.verify_manifest(manifest, base)
            self.assertEqual(out["result"], "out_of_sync")
            self.assertEqual(out["mismatches"], ["wiring.py"])
            self.assertEqual(out["writes_performed"], 0)
            (base / "wiring.py").unlink()
            self.assertEqual(
                wiring.verify_manifest(manifest, base)["missing"],
                ["wiring.py"])

    def test_dry_run_scenarios_replay_incidents(self):
        out = wiring.dry_run_scenarios()
        self.assertEqual(
            out["stale_reconcile_seq325_vs_326"]
            ["expectations_kept"], 2)
        self.assertEqual(
            out["verdict_ingested_no_false_alert"]["alerts"], [])
        self.assertEqual(out["unplanned_card"]["result"],
                         "BLOCKED_SYSTEM")


class TestQaFailPr162F1PrPushTrace(unittest.TestCase):
    """F1: PR push trace must not false-alert (replay 00:55:31)."""

    def test_pr_push_extends_deadline_no_false_alert(self):
        reg, _ = assigned()
        wiring.ingest_trace(reg, event_id="e", kind="claim", now=10,
                            worker="w1")
        self.assertEqual(reg["leases"]["e"]["deadline"], 190)
        out = wiring.ingest_trace(
            reg, event_id="e", kind="pr", now=100, worker="w1",
            generation=1, progress_hash="afce024",
            evidence="PR #162 push")
        self.assertEqual(out["result"], "checkpoint")
        self.assertEqual(out["deadline"], 280)
        watch = wiring.watchdog_evaluate(reg, now=200)
        self.assertEqual(watch["alerts"], [])
        self.assertEqual(reg["leases"]["e"]["generation"], 1)

    def test_pr_push_alias_and_fence_enforced(self):
        reg, _ = assigned()
        wiring.ingest_trace(reg, event_id="e", kind="claim", now=10,
                            worker="w1")
        bad = wiring.ingest_trace(
            reg, event_id="e", kind="pr_push", now=50, worker="w2",
            generation=1, progress_hash="x", evidence="push")
        self.assertEqual(bad["result"], "wrong_worker")
        self.assertEqual(reg["leases"]["e"]["deadline"], 190)
        ok = wiring.ingest_trace(
            reg, event_id="e", kind="pr_push", now=60, worker="w1",
            generation=1, progress_hash="head2", evidence="push")
        self.assertEqual(ok["result"], "checkpoint")
        self.assertEqual(ok["deadline"], 240)

    def test_qa_claim_ingest_no_false_ack_alert(self):
        # Replay 01:11:20 QA CLAIM vs 01:11:29 false ACK alert.
        reg, _ = assigned(event="qa")
        wiring.ingest_trace(reg, event_id="qa", kind="claim", now=9,
                            worker="qa", comment_id=7962218903)
        watch = wiring.watchdog_evaluate(reg, now=18)
        self.assertEqual(watch["alerts"], [])




class TestSrStaleReconcileAmendment(unittest.TestCase):
    """SR-1..SR-3 replay 02:02-02:12+07 23/12/2026 (Issue #141)."""

    def test_sr1_lagging_known_max_cannot_delete_seq354(self):
        reg, _ = assigned(event="platform-354", seq=354, now=0)
        reg["tombstones"]["presentation-done"] = 353
        reg["known_max_seq"] = 352  # lagging checkpoint: the bug shape
        for seq, active in (
                (352, {"presentation-done": {"role": "presentation",
                                             "issue": 141}}),
                (353, {})):
            out = wiring.reconcile_wiring(
                reg, status_seq=seq, active_events=active, now=10)
            self.assertEqual(out["result"], "skipped_stale_status_seq")
            self.assertEqual(out["created"], [])
            self.assertEqual(out["cleared"], [])
            self.assertEqual(out["known_max_seq"], 354)
        self.assertEqual(
            sorted(e["kind"] for e in reg["expectations"]),
            ["ack", "heartbeat"])
        # Fresh seq still reconciles: new event created, DONE event
        # never recreated, assign-source expectation retained.
        out = wiring.reconcile_wiring(
            reg, status_seq=355,
            active_events={
                "platform-354": {"role": "platform", "issue": 141},
                "presentation-done": {"role": "presentation",
                                      "issue": 141},
                "qa-355": {"role": "qa", "issue": 141}}, now=20)
        self.assertEqual(out["created"], ["qa-355"])
        self.assertEqual(out["cleared"], [])

    def test_sr1_equal_seq_absence_does_not_clear_reconcile_source(self):
        reg = wiring.new_wiring_registry()
        wiring.reconcile_wiring(
            reg, status_seq=353,
            active_events={"qa-353": {"role": "qa", "issue": 141}},
            now=0)
        out = wiring.reconcile_wiring(reg, status_seq=353,
                                      active_events={}, now=10)
        self.assertEqual(out["cleared"], [])
        self.assertEqual(len(reg["expectations"]), 1)
        out = wiring.reconcile_wiring(reg, status_seq=354,
                                      active_events={}, now=20)
        self.assertEqual(out["cleared"], ["qa-353"])

    def test_sr2_amendment_after_claim_checkpoint_done_no_ack_rearm(self):
        reg, _ = assigned(event="e", seq=354, now=0)
        wiring.ingest_trace(reg, event_id="e", kind="claim", now=10,
                            worker="w1")
        ack = [e for e in reg["expectations"] if e["kind"] == "ack"][0]
        self.assertTrue(ack["satisfied"])
        deadline = ack["deadline"]
        out = wiring.amend_with_lease(reg, event_id="e", now=20)
        self.assertEqual(out["result"], "amended_no_ack_rearm")
        self.assertFalse(out["ack_rearmed"])
        ack = [e for e in reg["expectations"] if e["kind"] == "ack"][0]
        self.assertEqual((ack["deadline"], ack["satisfied"]),
                         (deadline, True))
        wiring.ingest_trace(reg, event_id="e", kind="done", now=30,
                            worker="w1")
        self.assertEqual(reg["expectations"], [])
        out = wiring.amend_with_lease(reg, event_id="e", now=40)
        self.assertEqual(out["result"], "amended_no_ack_rearm")
        self.assertEqual(reg["expectations"], [])  # nothing resurrected
        self.assertIn("e", reg["tombstones"])
        out = wiring.amend_with_lease(reg, event_id="nope", now=50)
        self.assertEqual(out["result"], "unknown_event")




class TestCoordinatorAutoEscalateWiring(unittest.TestCase):
    """Auto-ping max 2 + one Muse Connection escalate intent >300s."""

    def test_assigned_unclaimed_pings_cap_then_escalates_once(self):
        reg, _ = assigned(now=0)
        self.assertEqual(wiring.coordinator_decision(
            reg, event_id="e", now=59)["reason"], "not_due")
        p1 = wiring.coordinator_decision(reg, event_id="e", now=60)
        self.assertEqual(p1["intent"]["dedupe_key"], "e:ping:1")
        self.assertEqual(p1["intent"]["channel"], "worker-direct")
        self.assertFalse(p1["intent"]["sent"])
        self.assertEqual(wiring.coordinator_decision(
            reg, event_id="e", now=61)["reason"], "not_due")
        p2 = wiring.coordinator_decision(reg, event_id="e", now=120)
        self.assertEqual(p2["intent"]["dedupe_key"], "e:ping:2")
        capped = wiring.coordinator_decision(reg, event_id="e", now=180)
        self.assertEqual(capped["reason"], "ping_cap_wait_escalate")
        esc = wiring.coordinator_decision(reg, event_id="e", now=301)
        self.assertEqual(esc["result"], "escalate")
        self.assertEqual(esc["intent"]["channel"], "muse-connection")
        self.assertEqual(esc["intent"]["dedupe_key"], "e:escalate")
        replay = wiring.coordinator_decision(reg, event_id="e", now=999)
        self.assertEqual(replay["reason"], "escalate_replay")
        self.assertEqual(replay["intent"], esc["intent"])
        self.assertGreaterEqual(esc["overhead"]["latency_ms"], 0)
        self.assertEqual(esc["overhead"]["requests"], 0)
        self.assertGreater(esc["overhead"]["token_proxy"], 0)

    def test_real_progress_resets_empty_heartbeat_does_not(self):
        reg, _ = assigned(now=0)
        wiring.ingest_trace(reg, event_id="e", kind="claim", now=10,
                            worker="w1")
        empty = wiring.ingest_trace(
            reg, event_id="e", kind="heartbeat", now=200, worker="w1",
            generation=1, progress=False)
        self.assertEqual(empty["result"], "heartbeat_empty_no_reset")
        self.assertEqual(wiring.coordinator_decision(
            reg, event_id="e", now=311)["result"], "escalate")
        reg2, _ = assigned(now=0)
        wiring.ingest_trace(reg2, event_id="e", kind="claim", now=10,
                            worker="w1")
        wiring.ingest_trace(reg2, event_id="e", kind="checkpoint",
                            now=200, worker="w1", generation=1,
                            progress_hash="h1", evidence="pushed")
        self.assertEqual(wiring.coordinator_decision(
            reg2, event_id="e", now=311)["result"], "ping")
        self.assertEqual(wiring.coordinator_decision(
            reg2, event_id="e", now=501)["result"], "escalate")

    def test_stale_fence_cannot_ping_escalate_or_resume(self):
        reg, _ = assigned(now=0)
        wiring.ingest_trace(reg, event_id="e", kind="claim", now=10,
                            worker="w1")
        for out in (
                wiring.coordinator_decision(
                    reg, event_id="e", now=400, actor="w2",
                    generation=1),
                wiring.resume_worker(reg, event_id="e", now=400,
                                     actor="w1", generation=99),
                wiring.resume_worker(reg, event_id="e", now=400,
                                     actor="", generation=1)):
            self.assertEqual(out["result"], "stale_fence")
        state = reg["coordinator"]["e"]
        self.assertEqual(state["ping_intents"], [])
        self.assertIsNone(state["escalate_intent"])
        esc = wiring.resume_worker(reg, event_id="e", now=400,
                                   actor="w1", generation=1)
        self.assertEqual(esc["result"], "escalate")

    def test_malformed_clock_and_state_fail_closed(self):
        reg, _ = assigned(now=100)
        for bad_now in (float("nan"), -1, float("inf"), "301", True):
            out = wiring.coordinator_decision(
                reg, event_id="e", now=bad_now)
            self.assertEqual(out["result"], "invalid_argument")
        skew = wiring.coordinator_decision(reg, event_id="e", now=50)
        self.assertEqual(skew["reason"], "clock_skew")
        reg["coordinator"]["e"]["ping_intents"] = [{"bogus": True}]
        out = wiring.coordinator_decision(reg, event_id="e", now=500)
        self.assertEqual(out["result"], "malformed_state")
        self.assertEqual(out["fallback"], "github-status")
        self.assertEqual(wiring.coordinator_decision(
            reg, event_id="missing", now=500)["result"],
            "unknown_event")

if __name__ == "__main__":
    unittest.main()
