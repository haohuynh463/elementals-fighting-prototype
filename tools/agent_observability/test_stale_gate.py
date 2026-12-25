"""SG-1..SG-13 tests for stale_gate (Issue #141).

QA acceptance matrix DONE 8079282446; Lead ASSIGN 8078987362.
Run: python3 -m unittest discover -s tools/agent_observability \
        -p "test_stale_gate.py" -v
"""

import unittest

from stale_gate import (
    MAX_PINGS, PING_INTERVAL_S, STALE_AFTER_S, evaluate,
    fallback_dedupe_decision, ingest_progress, new_expectation,
    overhead_report, record_ping, replay, takeover, validate_write,
)

CLAIM = "2026-12-26T06:26:13+07:00"


def make(**kw):
    base = dict(event_id="evt-1", work_key="platform:p1:gate:v1",
                role="Dev-Platform", claim_comment_id=8078995142,
                claim_at=CLAIM,
                checkpoint_at="2026-12-26T09:00:00+07:00",
                deadline_at="2026-12-26T13:00:00+07:00",
                next_step="implement stale gate")
    base.update(kw)
    return new_expectation(**base)


def heartbeat(at, progress="wrote module", **kw):
    trace = {"kind": "heartbeat", "at": at, "progress": progress,
             "evidence": "comment/PR evidence", "next_step": "tests"}
    trace.update(kw)
    return trace


class StaleGateTest(unittest.TestCase):
    def test_sg1_claim_no_heartbeat_stale_ping1(self):
        exp = make()
        fresh = evaluate(exp, "2026-12-26T06:31:13+07:00")  # exactly 300s
        self.assertEqual(fresh["state"], "healthy_working")
        stale = evaluate(exp, "2026-12-26T06:32:13+07:00")  # threshold+60
        self.assertEqual(stale["state"], "stale_suspect")
        self.assertEqual(stale["action"], "ping1")
        self.assertEqual(stale["claim_comment_id"], 8078995142)
        self.assertEqual(stale["last_trace_at"], CLAIM)

    def test_sg2_sg3_ping2_then_escalate_takeover(self):
        exp = make()
        exp, res = record_ping(exp, 1, "2026-12-26T06:32:13+07:00")
        self.assertTrue(res["accepted"])
        wait = evaluate(exp, "2026-12-26T06:35:00+07:00")
        self.assertEqual(wait["action"], "wait")
        ping2 = evaluate(exp, "2026-12-26T06:37:13+07:00")
        self.assertEqual(ping2["action"], "ping2")
        exp, _ = record_ping(exp, 2, "2026-12-26T06:37:13+07:00")
        esc = evaluate(exp, "2026-12-26T06:42:13+07:00")
        self.assertEqual(esc["state"], "escalate_lead")
        self.assertTrue(esc["takeover_eligible"])
        self.assertEqual(esc["new_fence"], 2)

    def test_sg3_checkpoint_missed_escalates(self):
        exp = make(checkpoint_at="2026-12-26T06:40:00+07:00")
        exp, _ = record_ping(exp, 1, "2026-12-26T06:32:13+07:00")
        exp, _ = record_ping(exp, 2, "2026-12-26T06:37:13+07:00")
        esc = evaluate(exp, "2026-12-26T06:40:01+07:00")
        self.assertEqual(esc["state"], "escalate_lead")
        self.assertTrue(esc["checkpoint_missed"])

    def test_sg4_empty_or_unchanged_heartbeat_no_renew(self):
        exp = make()
        exp, res = ingest_progress(
            exp, heartbeat("2026-12-26T06:28:00+07:00"),
            now="2026-12-26T06:28:00+07:00")
        self.assertTrue(res["accepted"])
        for bad in (heartbeat("2026-12-26T06:33:00+07:00", progress="  "),
                    heartbeat("2026-12-26T06:33:00+07:00",
                              progress="wrote module")):
            exp2, res = ingest_progress(
                exp, bad, now="2026-12-26T06:33:00+07:00")
            self.assertFalse(res["accepted"], res)
            self.assertEqual(exp2["last_progress_at"],
                             "2026-12-26T06:28:00+07:00")
        stale = evaluate(exp, "2026-12-26T06:33:01+07:00")
        self.assertEqual(stale["action"], "ping1")

    def test_sg5_heartbeat_without_evidence_or_next_step(self):
        exp = make()
        for field in ("evidence", "next_step"):
            trace = heartbeat("2026-12-26T06:28:00+07:00")
            trace[field] = " "
            _, res = ingest_progress(exp, trace,
                                     now="2026-12-26T06:28:00+07:00")
            self.assertFalse(res["accepted"])
            self.assertIn(field, res["reason"])

    def test_sg6_fallback_dedupe_not_silent_when_stale(self):
        exp = make()
        fresh = fallback_dedupe_decision(exp, "2026-12-26T06:28:00+07:00")
        self.assertEqual(fresh["action"], "exit_silent_duplicate")
        # 06:42 cron fallback: CLAIM from 06:26, DONE deadline 13:00.
        stale = fallback_dedupe_decision(exp, "2026-12-26T06:42:26+07:00")
        self.assertEqual(stale["action"], "trigger_ping_or_escalate")
        self.assertEqual(stale["decision"]["action"], "ping1")

    def test_sg7_ping_max2_waiting_renew_no_reset(self):
        exp = make()
        exp, _ = record_ping(exp, 1, "2026-12-26T06:32:13+07:00")
        exp, res = record_ping(exp, 1, "2026-12-26T06:33:00+07:00")
        self.assertEqual(res["reason"], "duplicate_ping")
        exp, _ = record_ping(exp, 2, "2026-12-26T06:37:13+07:00")
        _, res = record_ping(exp, MAX_PINGS + 1,
                             "2026-12-26T06:42:13+07:00")
        self.assertFalse(res["accepted"])
        self.assertEqual(res["reason"], "ping_budget_exhausted")
        # Waiting-renew heartbeat (same fingerprint) resets nothing.
        exp, res = ingest_progress(
            exp, heartbeat("2026-12-26T06:40:00+07:00",
                           progress="waiting"),
            now="2026-12-26T06:40:00+07:00")
        self.assertTrue(res["accepted"])  # first real progress renews
        exp, res = ingest_progress(
            exp, heartbeat("2026-12-26T06:45:00+07:00",
                           progress="waiting"),
            now="2026-12-26T06:45:00+07:00")
        self.assertFalse(res["accepted"])
        self.assertEqual(exp["last_progress_at"],
                         "2026-12-26T06:40:00+07:00")

    def test_sg8_takeover_exactly_one_old_fence_rejected(self):
        exp = make(head="c774e139")
        exp, _ = record_ping(exp, 1, "2026-12-26T06:32:13+07:00")
        exp, _ = record_ping(exp, 2, "2026-12-26T06:37:13+07:00")
        now = "2026-12-26T06:42:13+07:00"
        new, res = takeover(exp, now, work_key="platform:p1:gate:v1",
                            head="c774e139")
        self.assertTrue(res["accepted"], res)
        self.assertEqual(new["fence"], 2)
        # Second takeover from the superseded expectation is refused.
        _, res2 = takeover(res["old"], now,
                           work_key="platform:p1:gate:v1", head="c774e139")
        self.assertFalse(res2["accepted"])
        # Old-epoch DONE/write rejected; wrong work_key/head rejected.
        self.assertFalse(validate_write(new, {
            "fence": 1, "work_key": "platform:p1:gate:v1",
            "head": "c774e139"})["accepted"])
        self.assertFalse(validate_write(new, {
            "fence": 2, "work_key": "other:v1",
            "head": "c774e139"})["accepted"])
        self.assertFalse(validate_write(new, {
            "fence": 2, "work_key": "platform:p1:gate:v1",
            "head": "deadbeef"})["accepted"])
        self.assertTrue(validate_write(new, {
            "fence": 2, "work_key": "platform:p1:gate:v1",
            "head": "c774e139"})["accepted"])
        _, res3 = ingest_progress(new, {
            "kind": "done", "at": now, "fence": 1},
            now=now)
        self.assertEqual(res3["reason"], "stale_fence")

    def test_sg9_terminal_closes_timer(self):
        for kind in ("done", "blocked", "pr"):
            exp = make()
            exp, res = ingest_progress(exp, {
                "kind": kind, "at": "2026-12-26T06:30:00+07:00",
                "next_step": "QA verdict"},
                now="2026-12-26T06:30:00+07:00")
            self.assertTrue(res["accepted"], (kind, res))
            later = evaluate(exp, "2026-12-26T12:00:00+07:00")
            self.assertEqual(later["state"], "closed", kind)

    def test_sg10_future_naive_mixed_offset_invalid(self):
        exp = make()
        _, res = ingest_progress(
            exp, heartbeat("2026-12-26T07:00:00+07:00"),
            now="2026-12-26T06:30:00+07:00")
        self.assertIn("future_timestamp", res["reason"])
        _, res = ingest_progress(
            exp, heartbeat("2026-12-26T06:28:00"),
            now="2026-12-26T06:30:00+07:00")
        self.assertIn("naive_timestamp", res["reason"])
        _, res = ingest_progress(
            exp, heartbeat("2026-12-25T23:28:00+00:00"),
            now="2026-12-26T06:30:00+07:00")
        self.assertIn("mixed_offset", res["reason"])
        bad = evaluate(exp, "2026-12-26T06:30:00")
        self.assertEqual(bad["state"], "invalid_trace")
        with self.assertRaises(ValueError):
            make(claim_at="2026-12-26T06:26:13")

    def test_sg11_trace_attached_missing_is_unknown(self):
        exp = make()
        stale = evaluate(exp, "2026-12-26T06:32:13+07:00")
        self.assertEqual(stale["trace_state"], "present")
        self.assertEqual(stale["run_lifecycle_trace"]["final_step"],
                         "claim")
        self.assertEqual(stale["run_lifecycle_trace"]["next_step"],
                         "implement stale gate")
        exp["trace"] = {}
        unknown = evaluate(exp, "2026-12-26T06:28:00+07:00")
        self.assertEqual(unknown["state"], "unknown_missing_trace")
        self.assertNotEqual(unknown["state"], "healthy_working")

    def test_sg12_replay_platform_heartbeat_then_vanish(self):
        out = replay({
            "event_id": "platform-helper-v144-deployed-sync-20261226-0057",
            "claim_at": "2026-12-26T01:56:00+07:00",
            "last_progress_at": "2026-12-26T02:00:41+07:00",
            "polls": ["2026-12-26T02:05:41+07:00",
                      "2026-12-26T02:06:41+07:00",
                      "2026-12-26T02:11:41+07:00",
                      "2026-12-26T02:16:41+07:00"]})
        actions = [t["action"] for t in out["timeline"]]
        # ping1 at threshold(02:05:41)+60s, escalate 02:16:41, both
        # well before the real 02:27 cron rescue.
        self.assertEqual(actions, ["none", "ping1", "ping2",
                                   "escalate_and_takeover"])

    def test_sg13_replay_qa_claim_then_silence(self):
        out = replay({
            "event_id": "qa-helper-v144-deployed-sync-20261226-0255",
            "role": "QA", "claim_at": "2026-12-26T02:57:52+07:00",
            "checkpoint_at": "2026-12-26T03:30:00+07:00",
            "polls": ["2026-12-26T02:58:00+07:00",
                      "2026-12-26T03:03:00+07:00",
                      "2026-12-26T03:08:00+07:00",
                      "2026-12-26T03:13:00+07:00"]})
        actions = [t["action"] for t in out["timeline"]]
        # Fallback polls are never dedupe-silent once stale; escalate
        # 03:13, before the 03:30 checkpoint.
        self.assertEqual(actions, ["none", "ping1", "ping2",
                                   "escalate_and_takeover"])

    def test_constants_and_overhead(self):
        self.assertEqual((STALE_AFTER_S, PING_INTERVAL_S, MAX_PINGS),
                         (300, 300, 2))
        report = overhead_report(samples=50)
        self.assertEqual(report["requests"], 0)
        self.assertGreaterEqual(report["latency_ms_per_poll"], 0)


if __name__ == "__main__":
    unittest.main()
