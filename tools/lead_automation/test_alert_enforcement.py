"""Alert-enforcement production wiring tests (Issue #259 A1-A5).

Covers QA FAIL 8089298638: production wiring into watchdog
evaluate (not a pure gate alone), duplicate/escalation 900s with
ack_rearmed, boundary input fail-closed, trace-ingest before the
alert decision, pending-alert queue, stale classifier, fencing
generation, and ping/decision event reuse not resetting last_trace.
"""
import json
import math
import unittest

from tools.lead_automation.alert_enforcement import (
    ESCALATE_EVERY_S, alert_key, classify_stale, clear_pending_alerts,
    decide_alert, dry_run, enqueue_pending_alert, run_cli)
from tools.lead_automation import lead_automation as la
from tools.lead_automation.watchdog import (
    evaluate_with_expectations, trace_from_comment)

NOW = 1_800_000_000


def exp(**over):
    base = {"event_id": "e1", "role": "platform", "issue": 259,
            "kind": "heartbeat", "state": "working",
            "assigned_at_epoch": NOW - 600,
            "last_trace_epoch": NOW - 600, "threshold_s": 300,
            "fence": 2, "work_key": "platform:infra:v1",
            "progress_rank": 2}
    base.update(over)
    return base


class DecideAlertTest(unittest.TestCase):
    def test_overdue_report_to_hao_and_duplicate_then_escalate(self):
        seen = set()
        first = decide_alert(1000, 900, 0, 1000, 5, 5, "e", seen,
                             generation=2, current_generation=2)
        self.assertTrue(first["alert"])
        self.assertTrue(first["report_to_hao"])
        self.assertFalse(first["ack_rearmed"])
        self.assertEqual(first["key"], ("e", "heartbeat", 900, 2, 0))
        dup = decide_alert(1000, 900, 0, 1000, 5, 5, "e", seen,
                           generation=2, current_generation=2)
        self.assertFalse(dup["alert"])
        self.assertEqual(dup["reason"], "duplicate")
        esc = decide_alert(1900, 900, 0, 1900, 5, 5, "e", seen,
                           generation=2, current_generation=2)
        self.assertTrue(esc["alert"])
        self.assertTrue(esc["escalation"])
        self.assertEqual(esc["bucket"], 1)

    def test_boundary_input_never_raises_or_false_passes(self):
        bad = [
            (math.nan, 900, 0, 1000, 5, 5, "e"),
            (1000, math.nan, 0, 1000, 5, 5, "e"),
            (math.inf, 900, 0, 1000, 5, 5, "e"),
            (10 ** 400, 900, 0, 1000, 5, 5, "e"),
            (True, 900, 0, 1000, 5, 5, "e"),
            ("1000", 900, 0, 1000, 5, 5, "e"),
            (1000, 900, 0, None, 5, 5, "e"),
            (1000, 900, 0, 1000 + 10 ** 6, 5, 5, "e"),
            (1000, 900, 0, 1000, None, 5, "e"),
            (1000, 900, 0, 1000, 5, None, "e"),
            (1000, 900, 0, 1000, 5.0, 5, "e"),
            (1000, 900, 0, 1000, 5, 5, "bad\ud800id"),
            (1000, 900, 0, 1000, 5, 5, "bad\x01id"),
            (1000, 900, 0, 1000, 5, 5, "có-dấu"),
            (1000, 900, 0, 1000, 5, 5, {"x": 1}),
            (1000, 900, 0, 1000, 5, 5, ""),
        ]
        for args in bad:
            result = decide_alert(*args, set())
            self.assertFalse(result["alert"], args)
            self.assertFalse(result["report_to_hao"], args)
        self.assertEqual(
            decide_alert(1000, 900, 0, 1000, 5, 5, "e", seen=[])["reason"],
            "invalid")

    def test_stale_superseded_and_fencing(self):
        self.assertEqual(classify_stale(1000, 819, 5, 5)["reason"],
                         "stale_checked_at")
        self.assertEqual(classify_stale(1000, 1000, 4, 5)["reason"],
                         "superseded_seq")
        self.assertFalse(classify_stale(1000, 1000, 5, 5)["stale"])
        old = decide_alert(1000, 900, 0, 1000, 5, 5, "e", set(),
                           generation=1, current_generation=2)
        self.assertEqual(old["reason"], "stale_replay")
        future = decide_alert(1000, 900, 0, 1000, 5, 5, "e", set(),
                              generation=3, current_generation=2)
        self.assertEqual(future["reason"], "unissued_generation")
        missing = decide_alert(1000, 900, 0, 1000, 5, 5, "e", set(),
                               generation=None, current_generation=2)
        self.assertEqual(missing["reason"], "invalid")

    def test_trace_at_deadline_suppresses(self):
        result = decide_alert(1000, 900, 900, 1000, 5, 5, "e", set())
        self.assertFalse(result["alert"])
        self.assertEqual(result["reason"], "trace")

    def test_pending_queue_dedupe_and_generation_clear(self):
        alert = {"alert_key": alert_key("e1", "heartbeat", 900, 2),
                 "event_id": "e1", "role": "platform",
                 "kind": "heartbeat", "generation": 2,
                 "deadline_epoch": 900, "next_escalation_at": "x"}
        queue, added = enqueue_pending_alert([], alert, 1000)
        self.assertTrue(added)
        queue, added = enqueue_pending_alert(queue, alert, 1001)
        self.assertFalse(added)
        self.assertEqual(len(queue), 1)
        # Old generation clear never clears current generation.
        self.assertEqual(
            len(clear_pending_alerts(queue, "e1", generation=1)), 1)
        self.assertEqual(
            len(clear_pending_alerts(queue, "e1", generation=2)), 0)

    def test_cli_json_fail_closed(self):
        code, line = run_cli(json.dumps(
            {"now": 1000, "deadline": 900, "last_trace": 0,
             "checked_at": 1000, "seq": 5, "current_seq": 5,
             "event_id": "e"}))
        self.assertEqual(code, 10)
        self.assertTrue(json.loads(line)["alert"])
        self.assertNotIn("\n", line)
        line.encode("ascii")
        for payload in ('{"now":1,"now":2}',
                        '{"now":1,"unknown":2}',
                        '{"now":' + "[" * 40 + "]" * 40 + "}",
                        "not json"):
            code, line = run_cli(payload)
            self.assertEqual(code, 2, payload)
            self.assertFalse(json.loads(line)["alert"])

    def test_dry_run(self):
        self.assertTrue(dry_run()["ok"])


class WatchdogWiringTest(unittest.TestCase):
    def test_a1_alert_by_deadline_plus_two_polls_and_escalates(self):
        # deadline = NOW-300; poll 1 candidate, poll 2 (+60s) alert.
        alerts, obs, state, _ = evaluate_with_expectations(
            [exp()], {}, {}, NOW, checked_at_epoch=NOW, seq=9,
            current_seq=9)
        self.assertEqual(alerts, [])
        self.assertEqual(obs[-1]["result"],
                         "candidate_first_confirmation")
        alerts, _, state, _ = evaluate_with_expectations(
            [exp()], state, {}, NOW + 60, checked_at_epoch=NOW + 60,
            seq=9, current_seq=9)
        self.assertEqual(len(alerts), 1)
        self.assertTrue(alerts[0]["report_to_hao"])
        self.assertTrue(alerts[0]["actionable"])
        self.assertFalse(alerts[0]["ack_rearmed"])
        self.assertEqual(alerts[0]["generation"], 2)
        self.assertTrue(alerts[0]["alert_key"].endswith(":f2"))
        self.assertEqual(len(state["pending_alerts"]), 1)
        # Duplicate Lead run on persisted state: no second alert.
        alerts, obs, state, _ = evaluate_with_expectations(
            [exp()], state, {}, NOW + 120, checked_at_epoch=NOW + 120,
            seq=9, current_seq=9)
        self.assertEqual(alerts, [])
        self.assertEqual(obs[-1]["result"], "already_alerted")
        # Silence past deadline+900: exactly one escalation.
        at = NOW - 300 + ESCALATE_EVERY_S + 60
        alerts, _, state, _ = evaluate_with_expectations(
            [exp()], state, {}, at, checked_at_epoch=at, seq=9,
            current_seq=9)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["result"], "alert_escalation")
        self.assertTrue(alerts[0]["report_to_hao"])

    def test_a3_stale_snapshot_rejected_fresh_alerts(self):
        for kwargs in ({"checked_at_epoch": NOW - 181, "seq": 9,
                        "current_seq": 9},
                       {"checked_at_epoch": NOW, "seq": 8,
                        "current_seq": 9},
                       {"checked_at_epoch": NOW + 3600, "seq": 9,
                        "current_seq": 9}):
            alerts, obs, state, exps = evaluate_with_expectations(
                [exp()], {}, {}, NOW, **kwargs)
            self.assertEqual(alerts, [], kwargs)
            self.assertEqual(obs[0]["result"], "stale_replay_rejected")
            self.assertFalse(obs[0]["report_to_hao"])
            self.assertEqual(exps[0]["last_trace_epoch"], NOW - 600)

    def test_a4_trace_ingested_before_decision_suppresses(self):
        trace = {"id": "c1", "event_id": "e1", "role": "platform",
                 "kind": "done", "timestamp_epoch": NOW - 10,
                 "fence": 2}
        alerts, _, state, exps = evaluate_with_expectations(
            [exp()], {}, {}, NOW, traces=[trace],
            checked_at_epoch=NOW, seq=9, current_seq=9)
        self.assertEqual(alerts, [])
        self.assertEqual(exps[0]["state"], "done")
        # Wrong-fence DONE never suppresses/completes.
        bad = dict(trace, id="c2", fence=1)
        _, obs, _, exps = evaluate_with_expectations(
            [exp()], {}, {}, NOW, traces=[bad],
            checked_at_epoch=NOW, seq=9, current_seq=9)
        self.assertEqual(exps[0]["state"], "working")
        self.assertIn("trace_stale_fence_no_extend",
                      [o.get("result") for o in obs])

    def test_generation_parse_from_comment(self):
        trace = trace_from_comment(
            "[Dev-Platform] HEARTBEAT — Issue #259\n"
            "event_id: e1\ngeneration: 2\n",
            comment_id="c9", created_at=NOW)
        self.assertEqual(trace["fence"], 2)
        self.assertEqual(trace["generation"], 2)


class UpsertReuseTest(unittest.TestCase):
    def test_a2_ping_reuse_never_resets_trace_or_fence(self):
        data = {"expectations": [{
            "event_id": "e1", "kind": "heartbeat", "role": "platform",
            "issue": 259, "state": "claimed",
            "assigned_at_epoch": NOW - 600,
            "last_trace_epoch": NOW - 300, "fence": 2,
            "progress_rank": 2}]}
        out = la.upsert_expectation(
            data, event_id="e1", role="platform", issue=259,
            kind="heartbeat", threshold_s=300,
            last_trace_epoch=NOW + 9999, source="ping")
        self.assertEqual(out["last_trace_epoch"], NOW - 300)
        self.assertEqual(out["fence"], 2)
        self.assertEqual(out["generation"], 2)
        self.assertEqual(out["progress_rank"], 2)
        self.assertEqual(out["state"], "claimed")
        self.assertFalse(out["ack_rearmed"])


if __name__ == "__main__":
    unittest.main()
