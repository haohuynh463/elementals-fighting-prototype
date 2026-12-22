import unittest
from tools.agent_watchdog.watchdog import (winning_claim, duplicate_attempts, latest_decision,
                      watchdog_alerts, latency_segments)


class T(unittest.TestCase):
    def test_smaller_claim_wins(self):
        claims = [{"comment_id": 9, "event_id": "e", "issue": 141},
                  {"comment_id": 3, "event_id": "e", "issue": 141}]
        self.assertEqual(winning_claim(claims)["comment_id"], 3)
        self.assertEqual(duplicate_attempts(claims), 1)

    def test_decision_supersedes_old_choice(self):
        ds = [{"decision_id": "d1", "effective_at": "2026-12-22T00:00:00+07:00"},
              {"decision_id": "d2", "supersedes": "d1",
               "effective_at": "2026-12-22T01:00:00+07:00"}]
        self.assertEqual(latest_decision(ds, "2026-12-22T02:00:00+07:00")["decision_id"], "d2")

    def test_watchdog_ack_and_silence_dedupe(self):
        ev = [{"event_id": "e1", "assigned_s": 0, "ack_s": None, "last_trace_s": None}]
        seen = set()
        a1 = watchdog_alerts(ev, 200, seen)
        a2 = watchdog_alerts(ev, 210, seen)
        self.assertEqual({a["kind"] for a in a1}, {"ack_overdue", "silent_unknown"})
        self.assertEqual(a2, [])

    def test_forgotten_bell_still_silent(self):
        ev = [{"event_id": "e2", "assigned_s": 0, "ack_s": 10, "last_trace_s": 10}]
        kinds = {a["kind"] for a in watchdog_alerts(ev, 200, set())}
        self.assertEqual(kinds, {"silent_unknown"})

    def test_latency_unknown_before_destination(self):
        seg = latency_segments({"push": 0, "destination": 480, "ack": 498})
        self.assertEqual(seg["push->webhook_ingress"], "unknown")
        self.assertEqual(seg["destination->model_start"], "unknown")


if __name__ == "__main__":
    unittest.main()


class Integration(unittest.TestCase):
    def test_filter_by_event_issue_head(self):
        from tools.agent_watchdog.watchdog import claim_outcome, distinguishing_token
        claims = [
            {"comment_id": 1, "event_id": "other", "issue": 141},
            {"comment_id": 2, "event_id": "e", "issue": 999},
            {"comment_id": 5, "event_id": "e", "issue": 141, "head_sha": "abc"},
            {"comment_id": 7, "event_id": "e", "issue": 141, "head_sha": "abc"},
        ]
        out = claim_outcome(claims, "e", 141, 5, head_sha="abc")
        self.assertTrue(out["i_win"])
        self.assertEqual(out["duplicate_attempts"], 1)
        self.assertNotEqual(distinguishing_token(138, 2), distinguishing_token(138, 3))

    def test_paired_report_partial_failure_visible(self):
        from tools.agent_watchdog.watchdog import paired_report

        class T:
            def post_comment(self, issue, body):
                return 42

            def ring_bell(self, branch, content):
                raise RuntimeError("bell down")

        r = paired_report(T(), issue=141, event_id="e", kind="done",
                          body="x", bell_branch="agent-events-platform")
        self.assertEqual(r["comment_id"], 42)
        self.assertIsNone(r["bell_sha"])
        self.assertTrue(r["errors"])

    def test_scan_missing_bell_comment(self):
        from tools.agent_watchdog.watchdog import scan_snapshot
        snap = {"events": [{"event_id": "e", "assigned_s": 0, "ack_s": 5,
                            "last_trace_s": 5, "done": True, "bell": None,
                            "comment": 1, "head_sha": "abc"}]}
        kinds = {a["kind"] for a in scan_snapshot(snap, 10, set())}
        self.assertIn("missing_bell", kinds)


class Runner(unittest.TestCase):
    def test_claim_check_win_lose(self):
        from tools.agent_watchdog.watchdog import FixtureReader, claim_check
        reader = FixtureReader(comments=[
            {"id": 10, "issue": 141, "body": "[QA] CLAIM event_id: e1"},
            {"id": 12, "issue": 141, "body": "[QA] CLAIM event_id: other"},
        ])
        self.assertEqual(claim_check(reader, issue=141, event_id="e1",
                                     my_comment_id=10)["action"], "proceed")
        self.assertEqual(claim_check(reader, issue=141, event_id="e1",
                                     my_comment_id=99)["action"], "exit_silent")
        self.assertEqual(claim_check(reader, issue=141, event_id="new")["action"], "claim")

    def test_runner_missing_comment_and_pr_fork(self):
        from tools.agent_watchdog.watchdog import FixtureReader, run_watchdog
        reader = FixtureReader(
            status_body="agent-status: seq=184\nDev-Platform: state:assigned; event_id:e1\n",
            comments=[{"id": 1, "issue": 141, "body": "DONE event_id:e1"}],
            bells={}, prs=[{"number": 7, "head_sha": "abc", "comment": None, "bell": None, "verified_done": True}])
        seen = set()
        out = run_watchdog(reader, 1000, seen)
        kinds = {a["kind"] for a in out["alerts"]}
        self.assertEqual(out["seq"], 184)
        self.assertIn("missing_bell", kinds)
        self.assertIn("missing_comment", kinds)
        out2 = run_watchdog(reader, 1010, seen)
        self.assertEqual(out2["alerts"], [])


class Fix4(unittest.TestCase):
    def test_claim_check_head_sha(self):
        from tools.agent_watchdog.watchdog import FixtureReader, claim_check
        reader = FixtureReader(comments=[
            {"id": 10, "issue": 141, "body": "[QA] CLAIM event_id: e1 head: abc123"}])
        self.assertEqual(claim_check(reader, issue=141, event_id="e1",
                                     my_comment_id=99, head_sha="abc123")["action"],
                         "exit_silent")
        self.assertEqual(claim_check(reader, issue=141, event_id="e1",
                                     my_comment_id=99, head_sha="def456")["action"],
                         "claim")

    def test_runner_real_timestamps_overdue(self):
        from tools.agent_watchdog.watchdog import FixtureReader, run_watchdog
        body = ("updated: 2026-12-22T00:00:00+07:00\nagent-status: seq=1\n"
                "QA: state:assigned; assigned:#999; event_id:e9\n")
        reader = FixtureReader(status_body=body, comments=[], bells={})
        out = run_watchdog(reader, 9999999999, set())
        kinds = {a["kind"] for a in out["alerts"]}
        self.assertIn("ack_overdue", kinds)
        self.assertIn("silent_unknown", kinds)


class Fix5(unittest.TestCase):
    def test_lead_assignment_only_not_trace(self):
        from tools.agent_watchdog.watchdog import FixtureReader, claim_check, run_watchdog
        body = ("updated: 2026-12-22T02:34:31+07:00\nagent-status: seq=187\n"
                "QA: state:assigned; assigned:#141; event_id:e5\n")
        lead = {"id": 7924084197, "issue": 141, "created_at": "2026-12-22T02:34:33+07:00",
                "body": "[Lead] giao CLAIM/DONE event_id:e5 head: 4c76a3f"}
        reader = FixtureReader(status_body=body, comments=[lead], bells={})
        self.assertEqual(claim_check(reader, issue=141, event_id="e5",
                                     head_sha="4c76a3f")["action"], "claim")
        out = run_watchdog(reader, 9999999999, set())
        kinds = {a["kind"] for a in out["alerts"]}
        self.assertIn("ack_overdue", kinds)
        self.assertNotIn("missing_bell", kinds)
        self.assertEqual(out["assignments"][0]["event_id"], "e5")


class Fix6(unittest.TestCase):
    def test_claim_mentioning_done_not_done(self):
        from tools.agent_watchdog.watchdog import FixtureReader, claim_check, run_watchdog
        body = ("updated: 2026-12-22T02:53:22+07:00\nagent-status: seq=189\n"
                "QA: state:assigned; assigned:#141; event_id:e6\n")
        comments = [
            {"id": 1, "issue": 141, "created_at": "2026-12-22T02:55:45+07:00",
             "body": "[QA] CLAIM event_id:e6 alerts trong DONE của Dev-Platform"},
            {"id": 2, "issue": 141, "created_at": "2026-12-22T02:56:00+07:00",
             "body": "[QA] FAIL event_id:other CLAIM: 100"},
        ]
        reader = FixtureReader(status_body=body, comments=comments, bells={})
        out = run_watchdog(reader, 9999999999, set())
        self.assertNotIn("missing_bell", {a["kind"] for a in out["alerts"]})
        # FAIL comment alone is not a pseudo-claim
        reader2 = FixtureReader(comments=[comments[1]])
        self.assertEqual(claim_check(reader2, issue=141, event_id="e6")["action"], "claim")

    def test_head_prefix_and_pr_verified(self):
        from tools.agent_watchdog.watchdog import FixtureReader, claim_check, run_watchdog
        reader = FixtureReader(comments=[
            {"id": 1, "issue": 141, "body": "[QA] CLAIM event_id:e6 head: 678c323bd95185aaf7daddc9c6dd60753974259c"}])
        self.assertEqual(claim_check(reader, issue=141, event_id="e6",
                                     my_comment_id=9, head_sha="678c323")["action"],
                         "exit_silent")
        body = "updated: 2026-12-22T03:00:00+07:00\nagent-status: seq=1\n"
        reader2 = FixtureReader(status_body=body, comments=[], bells={},
                                prs=[{"number": 142, "head_sha": "abc"}])
        self.assertEqual(run_watchdog(reader2, 9999999999, set())["alerts"], [])


class Fix7(unittest.TestCase):
    def test_wrong_role_done_claim_ignored(self):
        from tools.agent_watchdog.watchdog import FixtureReader, claim_check, run_watchdog
        body = ("updated: 2026-12-22T03:08:23+07:00\nagent-status: seq=191\n"
                "QA: state:assigned; assigned:#141; event_id:e7\n")
        comments = [
            {"id": 1, "issue": 141, "created_at": "2026-12-22T03:09:00+07:00",
             "body": "[Dev-Platform] DONE event_id:e7"},
            {"id": 2, "issue": 141, "created_at": "2026-12-22T03:09:10+07:00",
             "body": "[Dev-Platform] CLAIM event_id:e7 head: fc98a7f"},
        ]
        reader = FixtureReader(status_body=body, comments=comments, bells={})
        out = run_watchdog(reader, 9999999999, set())
        self.assertIn("ack_overdue", {a["kind"] for a in out["alerts"]})
        self.assertEqual(claim_check(reader, issue=141, event_id="e7",
                                     head_sha="fc98a7f", expected_role="QA")["action"],
                         "claim")

    def test_verified_done_no_silent(self):
        from tools.agent_watchdog.watchdog import FixtureReader, run_watchdog
        body = "updated: 2026-12-22T03:08:23+07:00\nagent-status: seq=1\n"
        reader = FixtureReader(status_body=body, comments=[], bells={},
                               prs=[{"number": 142, "head_sha": "abc",
                                     "comment": 123, "bell": "sha",
                                     "verified_done": True}])
        self.assertEqual(run_watchdog(reader, 9999999999, set())["alerts"], [])


class Fix8(unittest.TestCase):
    def _qa_reader(self, bell_text):
        from tools.agent_watchdog.watchdog import FixtureReader
        body = ("updated: 2026-12-22T03:26:39+07:00\nagent-status: seq=193\n"
                "QA: state:assigned; assigned:#141; event_id:e8\n")
        comments = [
            {"id": 7925627450, "issue": 141, "created_at": "2026-12-22T03:30:10+07:00",
             "body": "[QA] CLAIM event_id: e8"},
            {"id": 7925745482, "issue": 141, "created_at": "2026-12-22T03:34:33+07:00",
             "body": "[QA] FAIL event_id: e8"},
        ]
        return FixtureReader(status_body=body, comments=comments,
                             bells={"agent-events-qa": bell_text})

    def test_qa_verdict_bell_real_shape(self):
        from tools.agent_watchdog.watchdog import run_watchdog
        bell = ("role=qa\nevent=verdict\nissue=141\npr=142\nevent_id=e8\n"
                "comment=7925745482\nhead_sha=46acd18\nverdict=FAIL\n"
                "at=2026-12-22T03:34:33+07:00\n")
        self.assertEqual(run_watchdog(self._qa_reader(bell), 9999999999, set())["alerts"], [])

    def test_platform_done_bell_real_shape(self):
        from tools.agent_watchdog.watchdog import FixtureReader, run_watchdog
        body = ("updated: 2026-12-22T03:18:00+07:00\nagent-status: seq=192\n"
                "Dev-Platform: state:assigned; assigned:#141; event_id:e8p\n")
        comments = [{"id": 20, "issue": 141, "created_at": "2026-12-22T03:21:05+07:00",
                     "body": "[Dev-Platform] DONE event_id:e8p"}]
        bell = "role=platform\nevent=done\nissue=141\nevent_id=e8p\nat=2026-12-22T03:21:02+07:00\n"
        reader = FixtureReader(status_body=body, comments=comments,
                               bells={"agent-events-platform": bell})
        self.assertEqual(run_watchdog(reader, 9999999999, set())["alerts"], [])

    def test_bell_wrong_event_or_comment_still_missing(self):
        from tools.agent_watchdog.watchdog import run_watchdog
        for bell in (
            "role=qa\nevent=verdict\nissue=141\nevent_id=other\ncomment=7925745482\n",
            "role=qa\nevent=verdict\nissue=141\nevent_id=e8\ncomment=999\n",
            "role=qa\nevent=claim\nissue=141\nevent_id=e8\ncomment=7925745482\n",
        ):
            alerts = run_watchdog(self._qa_reader(bell), 9999999999, set())["alerts"]
            missing = [a for a in alerts if a["kind"] == "missing_bell"]
            self.assertEqual(len(missing), 1, bell)
            self.assertEqual(missing[0]["trace_comment_ids"],
                             [7925627450, 7925745482])

    def test_missing_alerts_carry_trace_source(self):
        from tools.agent_watchdog.watchdog import FixtureReader, run_watchdog, scan_snapshot
        body = "updated: 2026-12-22T03:26:39+07:00\nagent-status: seq=1\n"
        # PR verified_done, thiếu bell còn comment id
        reader = FixtureReader(status_body=body, comments=[], bells={},
                               prs=[{"number": 142, "head_sha": "abc",
                                     "comment": 123, "bell": None,
                                     "verified_done": True}])
        alerts = run_watchdog(reader, 9999999999, set())["alerts"]
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["kind"], "missing_bell")
        self.assertEqual(alerts[0]["trace_comment_ids"], [123])
        self.assertEqual(alerts[0]["comment"], 123)
        # PR verified_done, thiếu comment còn bell sha
        reader2 = FixtureReader(status_body=body, comments=[], bells={},
                                prs=[{"number": 142, "head_sha": "abc",
                                      "comment": None, "bell": "bellsha",
                                      "verified_done": True}])
        alerts2 = run_watchdog(reader2, 9999999999, set())["alerts"]
        self.assertEqual(len(alerts2), 1)
        self.assertEqual(alerts2[0]["kind"], "missing_comment")
        self.assertEqual(alerts2[0]["bell"], "bellsha")
        self.assertEqual(alerts2[0]["trace_comment_ids"], [])
        # Assignment done thiếu bell còn trace
        snap = {"events": [{"event_id": "e", "assigned_s": 0, "ack_s": 5,
                            "last_trace_s": 5, "done": True, "bell": None,
                            "comment": 20, "head_sha": None,
                            "trace_comment_ids": [20]}]}
        alerts3 = scan_snapshot(snap, 10, set())
        self.assertEqual(alerts3[0]["kind"], "missing_bell")
        self.assertEqual(alerts3[0]["trace_comment_ids"], [20])


class WatchdogRuntimeWD(unittest.TestCase):
    """WD-1..WD-7 matrix (QA 7937105168), incl. negative fixtures."""

    def _exp(self, at=1000):
        from tools.agent_watchdog.watchdog import expectation_from_assignment
        return expectation_from_assignment(
            {"event_id": "e1", "role": "QA", "issue": 141}, at)

    def test_wd1_expectation_and_supersede_clear(self):
        from tools.agent_watchdog.watchdog import apply_decision
        exp = self._exp()
        self.assertEqual(exp["ack_deadline_s"], 1060)
        self.assertEqual(exp["heartbeat_deadline_s"], 1120)
        out = apply_decision([exp], {"supersedes": "e1", "assignment": {
            "event_id": "e2", "role": "QA", "issue": 141}}, 2000)
        self.assertEqual([e["event_id"] for e in out], ["e2"])
        self.assertEqual(out[0]["ack_deadline_s"], 2060)
        self.assertEqual(apply_decision(out, {"clear": "e2"}, 2100), [])

    def test_wd2_trace_partial_failure_no_double_reset(self):
        from tools.agent_watchdog.watchdog import ingest_trace
        exp, res = ingest_trace(self._exp(), {
            "event_id": "e1", "role": "QA", "kind": "heartbeat", "at_s": 1100,
            "comment_id": 55, "bell_sha": None, "trace_key": "hb1"})
        self.assertTrue(res["accepted"])
        self.assertEqual(res["missing"], ["bell"])
        self.assertEqual(exp["heartbeat_deadline_s"], 1220)
        exp2, res2 = ingest_trace(exp, {
            "event_id": "e1", "role": "QA", "kind": "heartbeat", "at_s": 1150,
            "comment_id": 55, "bell_sha": "abc", "trace_key": "hb1"})
        self.assertEqual(res2["reason"], "duplicate_trace")
        self.assertEqual(exp2["heartbeat_deadline_s"], 1220)
        # bell-only blocked trace is ingested, deadline kept
        exp3, res3 = ingest_trace(exp, {
            "event_id": "e1", "role": "QA", "kind": "blocked", "at_s": 1180,
            "comment_id": None, "bell_sha": "def", "trace_key": "bl1"})
        self.assertTrue(res3["accepted"])
        self.assertEqual(exp3["state"], "blocked")
        self.assertEqual(exp3["heartbeat_deadline_s"], 1300)

    def test_wd3_two_confirmations_dedupe_by_deadline(self):
        from tools.agent_watchdog.watchdog import (
            evaluate_expectations, ingest_trace)
        exp = self._exp()
        alerts, state = evaluate_expectations([exp], 1200)
        self.assertEqual(alerts, [])  # one late poll never wakes
        alerts, state = evaluate_expectations([exp], 1260, state)
        self.assertEqual({a["kind"] for a in alerts},
                         {"ack_overdue", "silent_unknown"})
        alerts, state = evaluate_expectations([exp], 1320, state)
        self.assertEqual(alerts, [])  # same deadline deduped
        # trace resets -> new deadline can alert again after two polls
        exp, _ = ingest_trace(exp, {
            "event_id": "e1", "role": "QA", "kind": "ack", "at_s": 1330,
            "comment_id": 56, "bell_sha": "ghi", "trace_key": "ack1"})
        alerts, state = evaluate_expectations([exp], 1500, state)
        self.assertEqual(alerts, [])
        alerts, state = evaluate_expectations([exp], 1560, state)
        self.assertEqual([a["kind"] for a in alerts], ["silent_unknown"])
        self.assertEqual(alerts[0]["dedupe_key"], "e1:silent_unknown:1450")

    def test_wd3_wrong_role_stale_echo_no_reset(self):
        from tools.agent_watchdog.watchdog import ingest_trace
        exp = self._exp()
        for trace, reason in (
                ({"event_id": "e1", "role": "Dev-Platform", "kind": "done",
                  "at_s": 1100, "comment_id": 1, "bell_sha": "x"}, "wrong_role"),
                ({"event_id": "old", "role": "QA", "kind": "heartbeat",
                  "at_s": 1100, "comment_id": 2, "bell_sha": "x"}, "stale_event"),
                ({"event_id": "e1", "role": "Lead", "kind": "ping",
                  "at_s": 1100, "comment_id": 3, "bell_sha": "x",
                  "watchdog": True}, "watchdog_echo")):
            out, res = ingest_trace(exp, trace)
            self.assertEqual(res["reason"], reason)
            self.assertEqual(out["heartbeat_deadline_s"], 1120)
            self.assertEqual(out["state"], "assigned")

    def test_wd4_rollback_keeps_hook_and_cron(self):
        from tools.agent_watchdog.watchdog import rollback_plan
        plan = rollback_plan()
        self.assertEqual(plan["mode"], "hook-60s+cron-fallback")
        self.assertFalse(plan["prompt_change"] or plan["schedule_change"]
                         or plan["worker_hook_change"])

    def test_wd6_pilot_gate_needs_20(self):
        from tools.agent_watchdog.watchdog import pilot_gate
        rec = [{"detection_latency_s": 90, "duplicate_attempts": 0}
               for _ in range(19)]
        self.assertFalse(pilot_gate(rec)["claim_allowed"])
        rec.append({"detection_latency_s": 90, "duplicate_attempts": 1})
        gate = pilot_gate(rec)
        self.assertTrue(gate["claim_allowed"])
        self.assertEqual(gate["duplicate_attempts"], 1)
        rec[0]["false_wake"] = True
        self.assertFalse(pilot_gate(rec)["claim_allowed"])

    def test_wd7_lease_grace_fence_takeover(self):
        from tools.agent_watchdog.watchdog import (
            ingest_trace, lease_status, takeover)
        exp = self._exp()  # lease_until 1120
        exp, _ = ingest_trace(exp, {
            "event_id": "e1", "role": "QA", "kind": "claim", "at_s": 1010,
            "comment_id": 42, "bell_sha": "x", "trace_key": "c1"})
        self.assertEqual(exp["lease_until_s"], 1130)
        self.assertEqual(lease_status(exp, 1130), "active")
        # heartbeat extends lease
        exp, _ = ingest_trace(exp, {
            "event_id": "e1", "role": "QA", "kind": "heartbeat", "at_s": 1120,
            "comment_id": 43, "bell_sha": "y", "trace_key": "h1"})
        self.assertEqual(exp["lease_until_s"], 1240)
        # grace + small clock skew: no early takeover
        self.assertEqual(lease_status(exp, 1240 + 60 + 5, 2), "grace")
        self.assertEqual(lease_status(exp, 1400, 1), "grace_unconfirmed")
        new, res = takeover(exp, 1400, confirmations=2, duplicate_attempts=1)
        self.assertTrue(res["accepted"])
        self.assertEqual(new["fence"], 2)
        self.assertEqual(res["previous_claim"], 42)
        self.assertEqual(res["duplicate_attempts"], 1)
        # stale fence DONE rejected, old worker exits silently
        out, res2 = ingest_trace(new, {
            "event_id": "e1", "role": "QA", "kind": "done", "at_s": 1410,
            "comment_id": 44, "bell_sha": "z", "fence": 1, "trace_key": "d1"})
        self.assertEqual(res2["reason"], "stale_fence")
        self.assertEqual(res2["action"], "exit_silent")
        self.assertEqual(out["state"], "assigned")
        # newest fence DONE accepted
        out, res3 = ingest_trace(new, {
            "event_id": "e1", "role": "QA", "kind": "done", "at_s": 1420,
            "comment_id": 45, "bell_sha": "z", "fence": 2, "trace_key": "d2"})
        self.assertTrue(res3["accepted"])
        self.assertEqual(out["state"], "done")


class TestCgGemSliceB(unittest.TestCase):
    """Issue #141 slice B: GEM-4, CG-8/GEM-6, HFA-1..8, no-slowdown."""

    def test_gem4_missing_and_zombie_fence_rejected(self):
        from tools.agent_watchdog.watchdog import enforce_fence
        cur = {"assignment_key": "a1", "fence": 2}
        self.assertEqual(enforce_fence({"assignment_key": "a1"}, cur)["reason"],
                         "missing_fence")
        zombie = enforce_fence({"assignment_key": "a1", "fence": 1}, cur)
        self.assertFalse(zombie["accepted"])
        self.assertEqual(zombie["reason"], "stale_fence_zombie_write")
        self.assertTrue(enforce_fence(
            {"assignment_key": "a1", "fence": 2}, cur)["accepted"])
        self.assertFalse(enforce_fence(
            {"assignment_key": "other", "fence": 2}, cur)["accepted"])

    def test_gem4_fence_trailer_ci_gate(self):
        from tools.agent_watchdog.watchdog import check_fence_trailer_text
        self.assertFalse(check_fence_trailer_text(
            "event_id: cg-gem-helper-slice-b")["ok"])
        self.assertFalse(check_fence_trailer_text(
            "event_id: x\nFence: 1", expected_fence=2)["ok"])
        self.assertTrue(check_fence_trailer_text(
            "event_id: x\nFence: 2", expected_fence=2)["ok"])
        self.assertTrue(check_fence_trailer_text("docs only")["ok"])
        # QA FAIL PR #152 (7944078277): wrong/zero/unknown-expected fence
        # must fail loud exactly as CI runs it (no EXPECTED_FENCE env).
        unknown = check_fence_trailer_text("event_id: x\nFence: 999")
        self.assertFalse(unknown["ok"])
        self.assertEqual(unknown["reason"], "expected_fence_unknown")
        zero = check_fence_trailer_text(
            "event_id: x\nFence: 0\nLease-Fence: 1")
        self.assertFalse(zero["ok"])
        self.assertEqual(zero["reason"], "invalid_fence_trailer")
        wrong = check_fence_trailer_text(
            "event_id: x\nFence: 999\nLease-Fence: 1")
        self.assertFalse(wrong["ok"])
        self.assertEqual(wrong["reason"], "wrong_fence_trailer")
        self.assertTrue(check_fence_trailer_text(
            "event_id: x\nFence: 1\nLease-Fence: 1")["ok"])

    def test_gem4_fence_trailer_cli_exit_codes(self):
        # CI-level: same CLI/env the workflow step runs.
        import os
        import subprocess
        import sys
        from pathlib import Path
        script = Path(__file__).with_name("watchdog.py")
        cases = [
            ("event_id: x", 1),                              # missing
            ("event_id: x\nFence: 999", 1),                  # unknown exp.
            ("event_id: x\nFence: 0\nLease-Fence: 1", 1),    # zero
            ("event_id: x\nFence: 999\nLease-Fence: 1", 1),  # wrong
            ("event_id: x\nFence: 1\nLease-Fence: 1", 0),    # exact
        ]
        for body, want in cases:
            env = {k: v for k, v in os.environ.items()
                   if k != "EXPECTED_FENCE"}
            env["PR_BODY"] = body
            out = subprocess.run(
                [sys.executable, str(script), "--check-fence-trailer"],
                env=env, capture_output=True, text=True)
            self.assertEqual(out.returncode, want, body + out.stdout)

    def test_cg8_gem6_fault_injection_all_scenarios(self):
        from tools.agent_watchdog.watchdog import fault_injection, FAULT_SCENARIOS
        ctx = {"seen_keys": ["d1"], "delivery_key": "d1", "ack_s": 5,
               "first_progress_s": None, "last_tick_s": 0,
               "last_progress_s": 0, "now_s": 5000,
               "token_before": 16141, "token_after": 16141}
        for name in FAULT_SCENARIOS:
            out = fault_injection(name, ctx)
            self.assertTrue(out["recovered"], name)
        self.assertFalse(fault_injection(
            "upstream_429_502_takeover_storm", ctx)["takeover_allowed"])
        self.assertEqual(fault_injection(
            "lead_ack_no_distinct_token", ctx)["action"],
            "self_recheck_claimed_issue")
        self.assertFalse(fault_injection("bogus", ctx)["recovered"])

    def test_hfa1_singleton_epoch(self):
        from tools.agent_watchdog.watchdog import singleton_epoch_check
        out = singleton_epoch_check([
            {"role": "Lead", "epoch": 1}, {"role": "Lead", "epoch": 2}])
        self.assertTrue(out["ok"]); self.assertEqual(out["stale_epochs"], [1])
        self.assertFalse(singleton_epoch_check([
            {"role": "Lead", "epoch": 2},
            {"role": "Lead", "epoch": 2}])["ok"])

    def test_hfa2_pointer_o1_no_scan(self):
        from tools.agent_watchdog.watchdog import resolve_state_pointer
        out = resolve_state_pointer({
            "assignment_key": "a1", "event_id": "e1",
            "work_order_comment_id": 1, "protocol_version": "cg-gem/1"})
        self.assertTrue(out["ok"])
        self.assertEqual((out["requests"], out["comment_scan"]), (0, "none"))
        self.assertFalse(resolve_state_pointer({"assignment_key": "a1"})["ok"])

    def test_hfa3_two_phase_ack_progress_deadline(self):
        from tools.agent_watchdog.watchdog import two_phase_ack
        self.assertTrue(two_phase_ack(10, 120)["ok"])
        self.assertEqual(two_phase_ack(10, None)["reason"],
                         "first_progress_deadline_missed")
        self.assertEqual(two_phase_ack(None, 10)["reason"],
                         "ack_deadline_missed")

    def test_hfa4_freeze_pauses_lease_clock(self):
        from tools.agent_watchdog.watchdog import freeze_adjusted_lease
        out = freeze_adjusted_lease(1000, [(100, 400), (500, 560)])
        self.assertEqual(out, {"lease_until_s": 1360,
                               "freeze_extension_s": 360})
        # Overlapping windows merge first: 400, not 600 (QA PR #152).
        overlap = freeze_adjusted_lease(1000, [(100, 400), (200, 500)])
        self.assertEqual(overlap, {"lease_until_s": 1400,
                                   "freeze_extension_s": 400})

    def test_hfa5_tick_and_progress_ttl(self):
        from tools.agent_watchdog.watchdog import progress_ttl_status
        self.assertTrue(progress_ttl_status(990, 900, 1000)["ok"])
        self.assertEqual(progress_ttl_status(0, 900, 1000)["reason"],
                         "watchdog_tick_stale")
        self.assertEqual(progress_ttl_status(4990, 0, 5000)["reason"],
                         "progress_stale_suspected_stall")

    def test_hfa6_yield_loop_breaker(self):
        from tools.agent_watchdog.watchdog import yield_loop_breaker
        self.assertTrue(yield_loop_breaker([{"age_s": 1}])["ok"])
        out = yield_loop_breaker([{"age_s": 1}] * 3)
        self.assertFalse(out["ok"])
        self.assertEqual(out["action"], "escalate_to_lead")

    def test_hfa7_protocol_version_fail_loud(self):
        from tools.agent_watchdog.watchdog import check_protocol_version
        self.assertTrue(check_protocol_version("cg-gem/1")["ok"])
        out = check_protocol_version("cg-gem/99")
        self.assertFalse(out["ok"]); self.assertEqual(out["action"], "fail_loud")
        self.assertFalse(check_protocol_version(None)["ok"])

    def test_hfa8_status_reconciliation_from_pr_head(self):
        from tools.agent_watchdog.watchdog import status_reconciliation
        pr = {"number": 150, "head_sha": "f337ac7827"}
        self.assertTrue(status_reconciliation(
            {"state": "done", "head_sha": "f337ac7"}, pr)["ok"])
        self.assertFalse(status_reconciliation(
            {"state": "done", "head_sha": "deadbee"}, pr)["ok"])
        self.assertFalse(status_reconciliation({"state": "done"}, None)["ok"])
        # QA FAIL PR #152: done without head, and head matching only the
        # first 7 chars then diverging, must both fail closed.
        missing = status_reconciliation({"state": "done"}, pr)
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["reason"], "status_done_missing_head_sha")
        partial = status_reconciliation(
            {"state": "done", "head_sha": "f337ac7XXXX"},
            {"number": 152, "head_sha": "f337ac7827"})
        self.assertFalse(partial["ok"])
        self.assertEqual(partial["reason"], "status_head_mismatch")

    def test_no_slowdown_gate_and_artifact(self):
        from tools.agent_watchdog.watchdog import (
            no_slowdown_report, slice_b_artifact)
        before = {"latency_ms_median": 0.212, "requests": 0}
        after = {"latency_ms_median": 0.220, "requests": 0,
                 "context_scan": "pointer_only",
                 "token_usage": "not_observable"}
        self.assertTrue(no_slowdown_report(before, after)["ok"])
        slow = dict(after, latency_ms_median=2.0, requests=5)
        out = no_slowdown_report(before, slow)
        self.assertFalse(out["ok"])
        self.assertEqual(out["action"], "optimize_or_rollback_slow_part")
        art = slice_b_artifact()
        self.assertEqual(art["network_requests"], 0)
        self.assertEqual(art["comment_scan"], "none")
        self.assertEqual(len(art["fault_scenarios"]), 7)
