#!/usr/bin/env python3
"""Negative fixtures for slice-1 contract+outbox (Issue #141).

Run: python3 -m unittest discover -s tests/self_checking -v
Each test names the DESIGN v2 acceptance id it proves; expected values
are machine-readable reason codes, not CI-green inference.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "..", "tools", "self_checking"))
import contract  # noqa: E402
import outbox  # noqa: E402

T0 = "2026-12-22T03:00:00Z"


class I1TimeAndRedaction(unittest.TestCase):
    def test_I1_latency_unknown_never_invented(self):
        self.assertEqual(contract.latency_seconds(T0, None),
                         (None, "missing_mark"))
        self.assertEqual(
            contract.latency_seconds("2026-12-22T03:01:00Z", T0),
            (None, "negative_delta"))
        self.assertEqual(
            contract.latency_seconds(T0, "2026-12-22T03:01:00Z", 6000),
            (None, "clock_offset_too_large"))
        self.assertEqual(
            contract.latency_seconds(T0, "2026-12-22T03:01:30+00:00"),
            (90.0, "ok"))

    def test_I1_stage_latencies_missing_leg(self):
        legs = contract.stage_latencies(
            {"signal": T0, "wake": "2026-12-22T03:00:20Z", "ack": None})
        self.assertEqual(legs["signal->wake"]["seconds"], 20.0)
        self.assertEqual(legs["wake->ack"]["reason"], "missing_mark")

    def test_I1_redaction_blocks_fake_token_and_email(self):
        redacted, hits = contract.redact_payload(
            {"comment_id": 1, "note": "ghp_" + "a" * 30,
             "contact": "someone@example.com", "api_key": "x"})
        self.assertEqual(redacted["comment_id"], 1)
        self.assertEqual(redacted["note"], "[REDACTED]")
        self.assertEqual(redacted["api_key"], "[REDACTED]")
        self.assertNotIn("example.com", redacted["contact"])
        self.assertEqual(len(hits), 3)

    def test_I1_retention_90_days(self):
        self.assertFalse(contract.retention_expired(
            T0, "2027-03-20T03:00:00Z"))
        self.assertTrue(contract.retention_expired(
            T0, "2027-03-23T03:00:01Z"))


class C1Claim(unittest.TestCase):
    AID = contract.assignment_id("platform", 141, "evt-1", 218)

    def test_C1_three_wake_sources_one_winner(self):
        for _ in range(20):  # fixture: 3 sources x20, jitter via id order
            claims = [{"id": 30, "role": "platform",
                       "assignment_id": self.AID},
                      {"id": 10, "role": "platform",
                       "assignment_id": self.AID},
                      {"id": 20, "role": "platform",
                       "assignment_id": self.AID}]
            result = contract.decide_claim(claims, self.AID, "platform")
            self.assertEqual(result["winner_id"], 10)
            self.assertEqual(result["duplicate_attempts"], 2)
            self.assertEqual(result["loser_action"], "exit_silently")

    def test_C1_wrong_role_and_lead_assignment_never_win(self):
        claims = [{"id": 1, "role": "qa", "assignment_id": self.AID},
                  {"id": 2, "role": "lead", "assignment_id": self.AID},
                  {"id": 3, "role": "platform",
                   "assignment_id": "platform:141:evt-1:217"}]
        result = contract.decide_claim(claims, self.AID, "platform")
        self.assertIsNone(result["winner_id"])
        self.assertEqual([r["reason"] for r in result["rejected"]],
                         ["wrong_role", "wrong_role", "wrong_assignment"])


class C2Lease(unittest.TestCase):
    TTL = "2026-12-22T05:00:00Z"

    def test_C2_lease_grace_then_silent_unknown(self):
        self.assertEqual(contract.lease_state(
            "2026-12-22T04:55:00Z", self.TTL, "2026-12-22T04:54:00Z"),
            "active")
        self.assertEqual(contract.lease_state(
            "2026-12-22T04:55:00Z", self.TTL, "2026-12-22T04:40:00Z"),
            "heartbeat_overdue")
        self.assertEqual(contract.lease_state(
            "2026-12-22T05:04:00Z", self.TTL, "2026-12-22T04:59:00Z"),
            "grace")
        self.assertEqual(contract.lease_state(
            "2026-12-22T05:06:00Z", self.TTL, "2026-12-22T04:59:00Z"),
            "silent_unknown")


class C3FencingIdempotency(unittest.TestCase):
    def test_C3_stale_fence_wrong_role_wrong_token(self):
        self.assertEqual(contract.fence_check(218, 217, "platform",
                                              "platform")["reason"],
                         "stale_fence")
        self.assertEqual(contract.fence_check(218, 218, "platform",
                                              "qa")["reason"], "wrong_role")
        self.assertEqual(contract.fence_check(218, 218, "platform",
                                              "platform", 9141, 8141)["reason"],
                         "wrong_token")
        self.assertTrue(contract.fence_check(218, 219, "platform",
                                             "platform", 9141, 9141)["accepted"])

    def test_C3_ack_replay_dedupes(self):
        registry = contract.IdempotencyRegistry()
        key = contract.idempotency_key("platform", "platform:141:evt:218",
                                       "ack", decision_id="d1")
        results = [registry.check_and_record(key, T0) for _ in range(3)]
        self.assertEqual([r["duplicate"] for r in results],
                         [False, True, True])


class C4Outbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "outbox.json")
        self.key = contract.idempotency_key(
            "platform", "platform:141:evt:218", "claim")

    def tearDown(self):
        self.tmp.cleanup()

    def test_C4_write_ahead_restart_resume_exactly_once(self):
        box = outbox.Outbox(self.path)
        entry, dup = box.enqueue(self.key, "comment",
                                 {"issue": 141}, T0)
        self.assertFalse(dup)
        self.assertEqual(entry["status"], "pending")
        # Restart after persist, before send: work resumes, not lost.
        box = outbox.Outbox(self.path)
        self.assertEqual([e["key"] for e in box.pending(T0)], [self.key])
        # Same key+payload replay: duplicate, still one entry.
        _, dup = box.enqueue(self.key, "comment", {"issue": 141}, T0)
        self.assertTrue(dup)
        sent, dup = box.mark_sent(self.key, 7935504672, T0)
        self.assertFalse(dup)
        # Restart after send: nothing pending, replay is idempotent.
        box = outbox.Outbox(self.path)
        self.assertEqual(box.pending(T0), [])
        _, dup = box.mark_sent(self.key, 7935504672, T0)
        self.assertTrue(dup)
        with self.assertRaises(outbox.OutboxError):
            box.mark_sent(self.key, 999, T0)

    def test_C4_conflict_and_secret_payload_rejected(self):
        box = outbox.Outbox(self.path)
        box.enqueue(self.key, "comment", {"issue": 141}, T0)
        with self.assertRaises(outbox.OutboxError):
            box.enqueue(self.key, "comment", {"issue": 142}, T0)
        with self.assertRaises(outbox.OutboxError):
            box.enqueue("k2", "comment", {"token": "x"}, T0)

    def test_C4_redelivery_dedupe_and_prune_keeps_pending(self):
        box = outbox.Outbox(self.path)
        box.enqueue(self.key, "bell", {"issue": 141}, T0)
        self.assertFalse(box.record_delivery("delivery-1", T0))
        self.assertTrue(box.record_delivery("delivery-1", T0))
        box.prune("2027-06-01T00:00:00Z")
        self.assertEqual(len(box.pending("2027-06-01T00:00:00Z")), 1)
        self.assertFalse(box.record_delivery("delivery-1", T0))


class H1H2H3(unittest.TestCase):
    def test_H1_signal_pending_bounded_retry_then_reconcile(self):
        self.assertEqual(contract.signal_reconciliation("a", None, 0),
                         {"state": "signal_pending",
                          "action": "retry_signal",
                          "retry_delay_seconds": 30})
        self.assertEqual(
            contract.signal_reconciliation("a", None, 3)["state"],
            "reconcile")
        self.assertEqual(contract.signal_reconciliation("a", "a")["state"],
                         "paired")
        self.assertEqual([contract.retry_delay_seconds(i)
                          for i in (1, 2, 3, 4)], [30, 60, 120, None])

    def test_H2_retry_only_missing_side(self):
        self.assertEqual(contract.paired_state(1, None, "evt"),
                         {"state": "comment_only", "retry_side": "bell",
                          "reason": "bell_missing_or_wrong_event"})
        self.assertEqual(contract.paired_state(None, "evt", "evt")
                         ["retry_side"], "comment")
        self.assertEqual(contract.paired_state(1, "other", "evt")["state"],
                         "comment_only")  # bell wrong event != paired
        self.assertEqual(contract.paired_state(1, "evt", "evt",
                                               pr_ci_required=True,
                                               pr_ci_ok=False)["state"],
                         "paired")  # not verified_done without PR/CI
        self.assertEqual(contract.paired_state(1, "evt", "evt",
                                               pr_ci_required=True,
                                               pr_ci_ok=True)["state"],
                         "verified_done")

    def test_H2_outbox_failure_backoff_then_dead_letter(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = outbox.Outbox(os.path.join(tmp, "o.json"))
            box.enqueue("k", "bell", {"issue": 141}, T0)
            entry = box.mark_failed("k", T0, "non-fast-forward")
            self.assertEqual(entry["next_retry_at"], "2026-12-22T03:00:30Z")
            box.mark_failed("k", T0, "again")
            box.mark_failed("k", T0, "again")
            entry = box.mark_failed("k", T0, "again")
            self.assertEqual(entry["status"], "dead_letter")

    def test_H3_blocked_fields_and_supersede_and_late_ack(self):
        self.assertEqual(contract.validate_blocked_system(
            {"evidence": "e"})["missing"],
            ["impact", "tried", "independent_work", "proposed_solution",
             "decision_needed_from_lead"])
        old = {"seq": 217, "effective_at": "2026-12-22T03:12:00Z"}
        new = {"seq": 218, "effective_at": "2026-12-22T03:13:00Z"}
        self.assertTrue(contract.decision_wins(new, old))
        self.assertFalse(contract.decision_wins(old, new))
        late = contract.ack_lateness(T0, "2026-12-22T03:04:53Z")
        self.assertTrue(late["late"])
        self.assertTrue(late["needs_late_pickup_report"])


class InterfacesL1W1W2P1(unittest.TestCase):
    def test_L1_transition_and_merge_gate(self):
        self.assertTrue(contract.can_transition("done", "working"))
        self.assertFalse(contract.can_transition("assigned", "merged"))
        self.assertFalse(contract.merge_ready(
            "done", True, "abc", "def", "verified_done")["merge_ready"])
        self.assertTrue(contract.merge_ready(
            "done", True, "abc", "abc", "verified_done")["merge_ready"])

    def test_W1_thresholds_need_two_confirmations(self):
        result = contract.watchdog_evaluation(
            "2026-12-22T03:20:00Z", signal_at=T0,
            last_trace_at=T0, confirmations=1)
        self.assertIn("silent_unknown", result["findings"])
        self.assertFalse(result["alert"])
        self.assertTrue(contract.watchdog_evaluation(
            "2026-12-22T03:20:00Z", signal_at=T0, last_trace_at=T0,
            confirmations=2)["alert"])

    def test_W2_ci_green_alone_is_unverified(self):
        result = contract.pr_ci_linkage("evt", "body without id", "abc",
                                        "abc", "success", True)
        self.assertEqual(result["state"], "unverified")
        self.assertIn("event_id_not_in_pr_body", result["reasons"])
        self.assertEqual(contract.pr_ci_linkage(
            "evt", "event_id: evt", "abc", "abc", "success", False)
            ["reasons"], ["acceptance_incomplete"])

    def test_P1_metrics_thresholds(self):
        records = [{"pickup_seconds": 30, "ack_seconds": 40,
                    "cards_pressed": 0} for _ in range(20)]
        self.assertTrue(contract.pilot_metrics(records)["pass"])
        records[0]["duplicate_winner"] = True
        self.assertFalse(contract.pilot_metrics(records)["pass"])
        self.assertFalse(contract.pilot_metrics(records[:19])["pass"])


if __name__ == "__main__":
    unittest.main()
