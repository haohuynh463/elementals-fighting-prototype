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
