"""Alert-enforcement production wiring tests (Issue #259 A1-A5).

Covers QA FAIL 8089298638: production wiring into watchdog
evaluate (not a pure gate alone), duplicate/escalation 900s with
ack_rearmed, boundary input fail-closed, trace-ingest before the
alert decision, pending-alert queue, stale classifier, fencing
generation, and ping/decision event reuse not resetting last_trace.
"""
import contextlib
import io
import json
import math
import tempfile
import subprocess
import unittest
from pathlib import Path

from tools.lead_automation.alert_enforcement import (
    ESCALATE_EVERY_S, alert_key, classify_stale, clear_pending_alerts,
    decide_alert, dry_run, enqueue_pending_alert, run_cli)
from tools.lead_automation import lead_automation as la
from tools.lead_automation.watchdog import (
    cmd_check, evaluate_with_expectations, trace_from_comment)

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

    def test_missing_seq_policy_never_suppresses_fresh(self):
        # Both absent: freshness by checked_at alone.
        self.assertEqual(classify_stale(1000, 1000, None, None),
                         {"stale": False, "reason": "fresh_no_seq"})
        self.assertEqual(
            classify_stale(1000, 819, None, None)["reason"],
            "stale_checked_at")
        self.assertEqual(
            classify_stale(1000, 2000, None, None)["reason"],
            "future_checked_at")
        # Exactly one of the pair: malformed, fail closed.
        for seq, current in ((5, None), (None, 5), ("5", 5),
                             (5, 5.0), (-1, 5), (5, True)):
            self.assertEqual(
                classify_stale(1000, 1000, seq, current)["reason"],
                "invalid", (seq, current))
        # decide_alert with no seq source still alerts when fresh.
        result = decide_alert(1000, 900, 0, 1000, None, None, "e",
                              set())
        self.assertTrue(result["alert"])

    def test_cli_seen_nested_and_wrong_types_exit_2(self):
        base = {"now": 1000, "deadline": 900, "last_trace": 0,
                "checked_at": 1000, "seq": 5, "current_seq": 5,
                "event_id": "e"}
        bad_seen = [
            [[["x"], "heartbeat", 900, 1, 0]],      # nested list
            [[{"x": 1}, "heartbeat", 900, 1, 0]],   # dict element
            [["e", ["heartbeat"], 900, 1, 0]],
            [["e", "heartbeat", [900], 1, 0]],
            [["e", "heartbeat", 900, {"g": 1}, 0]],
            [["e", "heartbeat", 900, 1, [0]]],
            [["e", "unknown-kind", 900, 1, 0]],
            [["bad id", "heartbeat", 900, 1, 0]],
            [["e", "heartbeat", True, 1, 0]],
            [["e", "heartbeat", 900.0, 1, 0]],
            [["e", "heartbeat", -1, 1, 0]],
            [["e", "heartbeat", 900, 0, 0]],
            [["e", "heartbeat", 900, 1, -1]],
            [["e", "heartbeat", 900, 1]],           # short item
            ["not-a-list"],
            "not-a-list",
            42,
        ]
        for seen in bad_seen:
            code, line = run_cli(json.dumps(dict(base, seen=seen)))
            self.assertEqual(code, 2, seen)
            self.assertFalse(json.loads(line)["alert"], seen)
            self.assertNotIn("\n", line)
            line.encode("ascii")
        # A well-formed seen key still dedupes (duplicate, exit 0).
        code, line = run_cli(json.dumps(
            dict(base, seen=[["e", "heartbeat", 900, 1, 0]])))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(line)["reason"], "duplicate")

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

    def test_ack_clear_never_clears_other_generation_pending(self):
        pending = [
            {"alert_key": alert_key("e1", "ack", NOW - 300, 1),
             "event_id": "e1", "kind": "ack", "generation": 1},
            {"alert_key": alert_key("e1", "ack", NOW - 300, 2),
             "event_id": "e1", "kind": "ack", "generation": 2},
        ]
        # Old generation (fence 1) ack satisfied: only its own
        # pending entry clears; current generation stays pending.
        alerts, obs, state, _ = evaluate_with_expectations(
            [exp(kind="ack", fence=1, state="claimed",
                 progress_rank=2)],
            {"pending_alerts": list(pending)}, {}, NOW,
            checked_at_epoch=NOW, seq=9, current_seq=9)
        self.assertEqual(alerts, [])
        self.assertEqual(obs[-1]["result"], "ack_satisfied_no_alert")
        self.assertEqual(
            [p["generation"] for p in state["pending_alerts"]], [2])
        # Current generation ack satisfied clears its own entry.
        _, _, state, _ = evaluate_with_expectations(
            [exp(kind="ack", fence=2, state="claimed",
                 progress_rank=2)],
            {"pending_alerts": list(pending)}, {}, NOW,
            checked_at_epoch=NOW, seq=9, current_seq=9)
        self.assertEqual(
            [p["generation"] for p in state["pending_alerts"]], [1])

    def test_f1_does_not_match_f10_confirmed_before(self):
        deadline = NOW - 300
        # f10 alerted before; fence=1 must still need its own
        # two-confirmation (candidate), not alert immediately.
        state = {"alerted": [alert_key("e1", "heartbeat", deadline,
                                        10)]}
        alerts, obs, state, _ = evaluate_with_expectations(
            [exp(fence=1)], state, {}, NOW,
            checked_at_epoch=NOW, seq=9, current_seq=9)
        self.assertEqual(alerts, [])
        self.assertEqual(obs[-1]["result"],
                         "candidate_first_confirmation")
        # Exact f1 key confirmed before: escalation bucket alerts
        # without a fresh candidate.
        state = {"alerted": [alert_key("e1", "heartbeat", deadline,
                                        1)]}
        at = deadline + ESCALATE_EVERY_S + 60
        alerts, _, _, _ = evaluate_with_expectations(
            [exp(fence=1)], state, {}, at,
            checked_at_epoch=at, seq=9, current_seq=9)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["result"], "alert_escalation")
        self.assertTrue(alerts[0]["alert_key"].endswith(":f1:esc1"))

    def test_hook_observation_fault_injection(self):
        # Hook fixture invariants: checked_at is the fetch-completion
        # time, current_seq comes from persisted seq-max state, and
        # the observed seq is never passed as its own current_seq.
        hook = (Path(__file__).with_name(
            "elementals-status-hook-pilot.sh")).read_text()
        self.assertIn('status_checked_at="$FETCH_CHECKED_AT"', hook)
        self.assertIn('--checked-at-epoch "$status_checked_at"', hook)
        self.assertIn('seq_max_file="$state_dir/status.seq-max"', hook)
        self.assertIn('--current-seq "$current_seq"', hook)
        self.assertNotIn('--current-seq "$status_seq"', hook)
        self.assertNotIn('--checked-at-epoch "$now"', hook)
        subprocess.run(
            ["bash", "-n",
             str(Path(__file__).with_name(
                 "elementals-status-hook-pilot.sh"))],
            check=True)
        # Simulated hook args, replayed Atom: observed seq 9 against
        # persisted current_seq 10 is stale, no alert/ingest.
        alerts, obs, _, _ = evaluate_with_expectations(
            [exp()], {}, {}, NOW, checked_at_epoch=NOW, seq=9,
            current_seq=10)
        self.assertEqual(alerts, [])
        self.assertEqual(obs[0]["result"], "stale_replay_rejected")
        self.assertEqual(obs[0]["reason"], "superseded_seq")
        # Simulated hook args, missing seq: checked_at only, fresh
        # alert still fires by deadline + 2 polls (not suppressed).
        alerts, obs, state, _ = evaluate_with_expectations(
            [exp()], {}, {}, NOW, checked_at_epoch=NOW)
        self.assertEqual(alerts, [])
        self.assertEqual(obs[-1]["result"],
                         "candidate_first_confirmation")
        alerts, _, state, _ = evaluate_with_expectations(
            [exp()], state, {}, NOW + 60,
            checked_at_epoch=NOW + 60)
        self.assertEqual(len(alerts), 1)
        self.assertTrue(alerts[0]["report_to_hao"])

    def test_generation_parse_from_comment(self):
        trace = trace_from_comment(
            "[Dev-Platform] HEARTBEAT — Issue #259\n"
            "event_id: e1\ngeneration: 2\n",
            comment_id="c9", created_at=NOW)
        self.assertEqual(trace["fence"], 2)
        self.assertEqual(trace["generation"], 2)


    def test_g1_candidate_never_borrowed_across_generations(self):
        # QA FAIL 8091414494 G1: poll fence=1 candidate, then the
        # first poll of fence=2 (same event/kind/deadline) must be
        # its own candidate_first_confirmation, never an alert.
        for first_gen, second_gen in ((1, 2), (2, 10), (10, 1)):
            with self.subTest(first=first_gen, second=second_gen):
                alerts, obs, state, _ = evaluate_with_expectations(
                    [exp(fence=first_gen)], {}, {}, NOW,
                    checked_at_epoch=NOW, seq=9, current_seq=9)
                self.assertEqual(alerts, [])
                self.assertEqual(obs[-1]["result"],
                                 "candidate_first_confirmation")
                self.assertEqual(
                    list(state["candidates"]),
                    [f"e1:heartbeat:f{first_gen}"])
                record = state["candidates"][
                    f"e1:heartbeat:f{first_gen}"]
                self.assertEqual(record["generation"], first_gen)
                self.assertEqual(record["deadline"], NOW - 300)
                alerts, obs, state, _ = evaluate_with_expectations(
                    [exp(fence=second_gen)], state, {}, NOW + 60,
                    checked_at_epoch=NOW + 60, seq=9, current_seq=9)
                self.assertEqual(alerts, [])
                self.assertEqual(obs[-1]["result"],
                                 "candidate_first_confirmation")
                self.assertEqual(obs[-1]["generation"], second_gen)
                # Second poll of the same generation alerts.
                alerts, obs, state, _ = evaluate_with_expectations(
                    [exp(fence=second_gen)], state, {}, NOW + 120,
                    checked_at_epoch=NOW + 120, seq=9, current_seq=9)
                self.assertEqual(len(alerts), 1)
                self.assertEqual(
                    obs[-1]["result"], "alert_second_confirmation")
                self.assertTrue(
                    alerts[0]["alert_key"].endswith(
                        f":f{second_gen}"))
        # Legacy pre-G1 candidate (no generation) is discarded,
        # never borrowed by any generation.
        legacy = {"candidates": {"e1:heartbeat": {
            "deadline": NOW - 300, "first_seen_epoch": NOW - 60}}}
        alerts, obs, state, _ = evaluate_with_expectations(
            [exp(fence=1)], legacy, {}, NOW,
            checked_at_epoch=NOW, seq=9, current_seq=9)
        self.assertEqual(alerts, [])
        self.assertIn("candidate_legacy_discarded",
                      [o.get("result") for o in obs])
        self.assertEqual(obs[-1]["result"],
                         "candidate_first_confirmation")
        self.assertEqual(list(state["candidates"]),
                         ["e1:heartbeat:f1"])
        # Malformed fence never defaults to generation 1, creates
        # or uses a candidate, or suppresses anything.
        for bad_fence in ("junk", 0, -1, 1.5, True, [2], {"f": 2},
                          10 ** 20):
            alerts, obs, state, _ = evaluate_with_expectations(
                [exp(fence=bad_fence)], {}, {}, NOW,
                checked_at_epoch=NOW, seq=9, current_seq=9)
            self.assertEqual(alerts, [], bad_fence)
            self.assertEqual(obs[-1]["result"],
                             "expectation_malformed", bad_fence)
            self.assertEqual(state.get("candidates"), {})

    def test_g2_corrupt_persisted_state_fails_closed(self):
        # QA FAIL 8091414494 G2 shapes plus boundary variants: no
        # traceback, no silent no-alert pass, state untouched.
        corrupt_states = [
            {"alerted": [{"x": 1}]},
            {"alerted": [123]},
            {"alerted": "junk"},
            {"alerted": ["e1:heartbeat:1:f2", "e1:heartbeat:1:f2"]},
            {"candidates": {"e1:heartbeat": "junk"}},
            {"candidates": "junk"},
            {"candidates": {"e1:heartbeat:f2": {
                "deadline": "junk", "first_seen_epoch": NOW,
                "generation": 2}}},
            {"candidates": {"e1:heartbeat:f2": {
                "deadline": NOW - 300, "first_seen_epoch": NOW,
                "generation": 1}}},
            {"candidates": {"e1:heartbeat:f2": {
                "deadline": NOW - 300, "first_seen_epoch": NOW,
                "generation": 2, "unknown": 1}}},
            {"pending_alerts": "junk"},
            {"pending_alerts": [{"alert_key": 123}]},
            {"traces": []},
            {"late_trace_alerts": {"e1:heartbeat": "junk"}},
            {"alerted": [float("nan")]},
            {"candidates": {"e1:heartbeat:f2": {
                "deadline": 10 ** 20, "first_seen_epoch": NOW,
                "generation": 2}}},
            {"alerted": ["bad\ud800key"]},
            {"alerted": ["bad\x01key"]},
        ]
        deep = {"u": 1}
        for _ in range(25):
            deep = {"nested": deep}
        corrupt_states.append(deep)
        for corrupt in corrupt_states:
            with self.subTest(corrupt=str(corrupt)[:60]):
                alerts, obs, state, _ = evaluate_with_expectations(
                    [exp()], corrupt, {}, NOW,
                    checked_at_epoch=NOW, seq=9, current_seq=9)
                self.assertEqual(
                    obs[0]["result"], "persisted_state_malformed")
                self.assertTrue(obs[0]["errors"])
                self.assertEqual(len(alerts), 1)
                self.assertTrue(alerts[0]["report_to_hao"])
                self.assertTrue(alerts[0]["actionable"])
                self.assertFalse(alerts[0]["ack_rearmed"])
                self.assertIs(state, corrupt)
        # Valid state keeps the exact prior behaviour.
        alerts, obs, state, _ = evaluate_with_expectations(
            [exp()], {"alerted": [], "candidates": {}}, {}, NOW,
            checked_at_epoch=NOW, seq=9, current_seq=9)
        self.assertEqual(alerts, [])
        self.assertEqual(obs[-1]["result"],
                         "candidate_first_confirmation")

    def test_g2_cmd_check_malformed_state_rc10_not_overwritten(self):
        class Args:
            pass
        for state_text in (
                '{"alerted": [{"x": 1}]}',
                '{"candidates": "junk"}',
                '{"alerted": [], "alerted": []}',
                '{"alerted": [NaN]}',
                'not json'):
            with self.subTest(state_text=state_text):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    (root / "expectations.json").write_text(
                        json.dumps({"expectations": [exp()]}))
                    (root / "state.json").write_text(state_text)
                    args = Args()
                    args.expectations = str(root / "expectations.json")
                    args.state = str(root / "state.json")
                    args.now_epoch = NOW
                    args.bells = ""
                    args.dry_run = False
                    args.traces_file = None
                    args.checked_at_epoch = NOW
                    args.seq = 9
                    args.current_seq = 9
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        rc = cmd_check(args)
                    self.assertEqual(rc, 10)
                    payload = json.loads(out.getvalue())
                    self.assertEqual(
                        payload["observations"][0]["result"],
                        "persisted_state_malformed")
                    self.assertTrue(
                        payload["alerts"][0]["report_to_hao"])
                    # Invalid state never overwrites the file.
                    self.assertEqual(
                        (root / "state.json").read_text(), state_text)
        # Hook never resets watchdog_rc to 0 on invalid output and
        # wakes Lead on any non-zero watchdog exit.
        hook = (Path(__file__).with_name(
            "elementals-status-hook-pilot.sh")).read_text()
        self.assertNotIn("watchdog_rc=0\n  fi", hook)
        self.assertIn('[ "$watchdog_rc" = "0" ] && watchdog_rc=2',
                      hook)
        self.assertIn('wake "watchdog_error"', hook)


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
