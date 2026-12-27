#!/usr/bin/env python3
"""Fault-injection tests for reconcile_loop (Issue #259).

Run: python3 tools/lead_automation/test_reconcile_loop.py
     python3 -m unittest tools.lead_automation.test_reconcile_loop
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from reconcile_loop import parse_status_lines, parse_traces, reconcile, run_bells

ASSIGN = {
    "event_id": "platform-reconcile-loop-event-bell-20261227-0218",
    "role": "Dev-Platform",
    "work_key": "platform:coordinator:reconcile-loop-event-bell:v1",
    "fence": 1,
    "assigned_at": "2026-12-27T02:13:01+07:00",
    "checkpoint": "2026-12-27T03:00:00+07:00",
    "deadline": "2026-12-27T04:30:00+07:00",
}


def snap(now, traces=(), assignments=(ASSIGN,), fetch=None, status="2026-12-27T02:21:26+07:00", prs=()):
    return {
        "now": now,
        "fetch": fetch if fetch is not None else {"ok": True, "partial": False},
        "status_updated_at": status,
        "assignments": [dict(a) if isinstance(a, dict) else a for a in assignments],
        "traces": [dict(t) if isinstance(t, dict) else t for t in traces],
        "prs": [dict(p) if isinstance(p, dict) else p for p in prs],
        "elapsed_ms": 12,
    }


def trace(kind, at, comment_id=1, **kw):
    base = {"event_id": ASSIGN["event_id"], "role": "Dev-Platform",
            "kind": kind, "at": at, "comment_id": comment_id, "fence": 1}
    base.update(kw)
    return base


CLAIM = trace("claim", "2026-12-27T02:13:29+07:00", 8101102010)
HEARTBEAT = trace("heartbeat", "2026-12-27T02:27:38+07:00", 8101375697)
DONE = trace("done", "2026-12-27T03:10:00+07:00", 99)


def kinds(result):
    return [a["kind"] for a in result["actions"]]


class TestReconcileLoop(unittest.TestCase):
    def test_assign_when_unclaimed_within_ack_window(self):
        r = reconcile(snap("2026-12-27T02:13:30+07:00"))
        self.assertEqual(kinds(r), ["assign"])
        self.assertTrue(r["actions"][0]["wake_ai"])

    def test_ping_ack_after_60s_no_claim(self):
        r = reconcile(snap("2026-12-27T02:15:00+07:00"))
        self.assertEqual(kinds(r), ["ping_ack"])

    def test_claimed_fresh_is_noop_without_ai_wake(self):
        r = reconcile(snap("2026-12-27T02:30:00+07:00", [CLAIM, HEARTBEAT]))
        self.assertEqual(r["actions"], [])
        self.assertEqual(r["metrics"]["reconcile_noop"], 1)
        self.assertEqual(r["metrics"]["wake_ai"], 0)
        self.assertEqual(r["metrics"]["token_proxy"], 0)

    def test_ping_heartbeat_after_300s(self):
        r = reconcile(snap("2026-12-27T02:33:00+07:00", [CLAIM, HEARTBEAT]))
        self.assertEqual(kinds(r), ["ping_heartbeat"])

    def test_duplicate_bell_second_pass_suppressed(self):
        s = snap("2026-12-27T02:33:00+07:00", [CLAIM, HEARTBEAT])
        actions, metrics, _ = run_bells(["bell", "bell"], [s, s])
        self.assertEqual([a["kind"] for a in actions], ["ping_heartbeat"])
        self.assertEqual(metrics["duplicate_suppressed"], 1)
        self.assertEqual(metrics["reconcile_noop"], 1)

    def test_lost_bell_recovered_by_periodic_pass(self):
        # No bell delivered at all; the periodic snapshot still pings.
        actions, metrics, _ = run_bells(
            [], [snap("2026-12-27T02:33:00+07:00", [CLAIM, HEARTBEAT])])
        self.assertEqual([a["kind"] for a in actions], ["ping_heartbeat"])
        self.assertEqual(metrics["bells_delivered"], 0)
        self.assertEqual(metrics["missed_action"], 0)

    def test_reordered_traces_sorted_by_timestamp(self):
        r = reconcile(snap("2026-12-27T02:30:00+07:00", [HEARTBEAT, CLAIM]))
        self.assertEqual(r["actions"], [])

    def test_duplicate_traces_suppressed(self):
        r = reconcile(snap("2026-12-27T02:30:00+07:00",
                           [CLAIM, dict(CLAIM), HEARTBEAT, dict(HEARTBEAT)]))
        self.assertEqual(r["actions"], [])
        self.assertEqual(r["metrics"]["duplicate_traces_suppressed"], 2)

    def test_stale_replay_done_before_assign_ignored(self):
        stale = trace("done", "2026-12-27T02:00:00+07:00", 7)
        r = reconcile(snap("2026-12-27T02:15:00+07:00", [stale]))
        self.assertEqual(kinds(r), ["ping_ack"])  # not complete
        self.assertEqual(r["metrics"]["stale_traces_ignored"], 1)

    def test_stale_fence_trace_ignored(self):
        old = trace("done", "2026-12-27T03:10:00+07:00", 8, fence=0 + 2)
        r = reconcile(snap("2026-12-27T03:11:00+07:00", [CLAIM, old]))
        self.assertNotIn("complete", kinds(r))
        self.assertEqual(r["metrics"]["stale_traces_ignored"], 1)

    def test_done_completes_once_idempotent(self):
        s = snap("2026-12-27T03:11:00+07:00", [CLAIM, DONE])
        actions, metrics, _ = run_bells(["b", "b", "b"], [s, s, s])
        self.assertEqual([a["kind"] for a in actions], ["complete"])
        self.assertEqual(metrics["duplicate_suppressed"], 2)

    def test_done_with_red_ci_held_not_completed(self):
        pr = {"event_id": ASSIGN["event_id"], "number": 277, "ci": "failure"}
        r = reconcile(snap("2026-12-27T03:11:00+07:00", [CLAIM, DONE], prs=[pr]))
        self.assertEqual(kinds(r), ["hold_complete"])

    def test_done_with_green_ci_completes(self):
        pr = {"event_id": ASSIGN["event_id"], "number": 277, "ci": "success"}
        r = reconcile(snap("2026-12-27T03:11:00+07:00", [CLAIM, DONE], prs=[pr]))
        self.assertEqual(kinds(r), ["complete"])

    def test_status_older_than_assignment_holds_complete(self):
        r = reconcile(snap("2026-12-27T03:11:00+07:00", [CLAIM, DONE],
                           status="2026-12-27T02:00:00+07:00"))
        self.assertEqual(kinds(r), ["refresh_status"])

    def test_blocked_escalates_once(self):
        blocked = trace("blocked", "2026-12-27T02:40:00+07:00", 42)
        s = snap("2026-12-27T02:41:00+07:00", [CLAIM, blocked])
        actions, _, _ = run_bells(["b", "b"], [s, s])
        self.assertEqual([a["kind"] for a in actions], ["escalate_blocked"])

    def test_takeover_only_after_deadline_and_stale_heartbeat(self):
        r = reconcile(snap("2026-12-27T04:31:00+07:00", [CLAIM, HEARTBEAT]))
        self.assertEqual(kinds(r), ["takeover_candidate"])
        self.assertEqual(r["actions"][0]["next_fence"], 2)

    def test_overdue_but_fresh_heartbeat_pings_not_takeover(self):
        fresh = trace("heartbeat", "2026-12-27T04:29:00+07:00", 55)
        r = reconcile(snap("2026-12-27T04:31:00+07:00", [CLAIM, fresh]))
        self.assertEqual(kinds(r), ["ping_overdue"])

    def test_no_claim_by_deadline_takeover_candidate(self):
        r = reconcile(snap("2026-12-27T04:31:00+07:00"))
        self.assertEqual(kinds(r), ["takeover_candidate"])

    def test_concurrent_reconciles_share_ledger_no_duplicate(self):
        s = snap("2026-12-27T02:15:00+07:00")
        first = reconcile(s, ledger=())
        # Second concurrent pass that persisted first's ledger:
        second = reconcile(s, ledger=first["ledger"])
        self.assertEqual(kinds(first), ["ping_ack"])
        self.assertEqual(second["actions"], [])
        self.assertEqual(second["metrics"]["duplicate_suppressed"], 1)

    def test_fetch_failure_fail_closed(self):
        r = reconcile(snap("2026-12-27T03:11:00+07:00", [CLAIM, DONE],
                           fetch={"ok": False, "errors": ["403"]}))
        self.assertEqual(kinds(r), ["fetch_blocked"])
        self.assertFalse(r["actions"][0]["wake_ai"])

    def test_fetch_partial_fail_closed(self):
        r = reconcile(snap("2026-12-27T03:11:00+07:00", [CLAIM, DONE],
                           fetch={"ok": True, "partial": True, "errors": ["comments-page-2"]}))
        self.assertEqual(kinds(r), ["fetch_blocked"])

    def test_malformed_trace_fail_closed(self):
        bad = {"event_id": ASSIGN["event_id"], "role": "Dev-Platform",
               "kind": "done", "at": "not-a-time"}
        r = reconcile(snap("2026-12-27T03:11:00+07:00", [bad]))
        self.assertEqual(kinds(r), ["fetch_blocked"])

    def test_non_object_trace_fail_closed(self):
        r = reconcile(snap("2026-12-27T03:11:00+07:00", ["oops"]))
        self.assertEqual(kinds(r), ["fetch_blocked"])

    def test_every_assignment_has_deterministic_action_or_noop(self):
        # Sweep the timeline: never a silent stall past a deadline.
        for now in ("2026-12-27T02:13:30+07:00", "2026-12-27T02:20:00+07:00",
                    "2026-12-27T03:00:00+07:00", "2026-12-27T04:30:01+07:00",
                    "2026-12-27T06:00:00+07:00"):
            r = reconcile(snap(now, [CLAIM]))
            self.assertTrue(r["actions"] or r["metrics"]["reconcile_noop"], now)
            for action in r["actions"]:
                self.assertIn("|fence=1|bucket=", action["key"])

    # --- QA FAIL PR #277 exact-head d8fae16: malformed types ------
    # Every corrupt/wrong-type record must yield exactly one
    # fetch_blocked action: no TypeError crash, no fail-open
    # assign/ping/complete/takeover, no ledger swallowed as chars.
    def assert_fetch_blocked(self, result):
        self.assertEqual(kinds(result), ["fetch_blocked"])
        self.assertFalse(result["actions"][0]["wake_ai"])

    def test_pr_event_id_list_fail_closed_not_crash(self):
        pr = {"event_id": [], "ci": "success"}
        r = reconcile(snap("2026-12-27T03:11:00+07:00", [CLAIM, DONE], prs=[pr]))
        self.assert_fetch_blocked(r)

    def test_trace_event_id_list_fail_closed_not_crash(self):
        bad = trace("done", "2026-12-27T03:10:00+07:00", 9, event_id=[])
        r = reconcile(snap("2026-12-27T03:11:00+07:00", [CLAIM, bad]))
        self.assert_fetch_blocked(r)

    def test_assignment_identity_fields_must_be_strings(self):
        for field, value in (("event_id", []), ("role", {"x": 1}),
                             ("work_key", 123), ("event_id", "  ")):
            bad = dict(ASSIGN, **{field: value})
            r = reconcile(snap("2026-12-27T02:15:00+07:00", assignments=[bad]))
            self.assert_fetch_blocked(r)

    def test_assignment_fence_bool_rejected(self):
        bad = dict(ASSIGN, fence=True)
        r = reconcile(snap("2026-12-27T02:15:00+07:00", assignments=[bad]))
        self.assert_fetch_blocked(r)

    def test_trace_fence_bool_and_comment_id_list_rejected(self):
        for kw in ({"fence": True}, {"comment_id": []}, {"role": []},
                   {"kind": ["done"]}):
            bad = dict(trace("done", "2026-12-27T03:10:00+07:00", 9), **kw)
            r = reconcile(snap("2026-12-27T03:11:00+07:00", [bad]))
            self.assert_fetch_blocked(r)

    def test_ledger_corrupt_fail_closed(self):
        s = snap("2026-12-27T02:15:00+07:00")
        for ledger in ({1, "x"}, 5, "abc", {"k": 1}, [1], [None]):
            self.assert_fetch_blocked(reconcile(s, ledger=ledger))

    def test_fetch_ok_string_false_not_fail_open(self):
        r = reconcile(snap("2026-12-27T02:15:00+07:00",
                           fetch={"ok": "false", "partial": False}))
        self.assert_fetch_blocked(r)
        r = reconcile(snap("2026-12-27T02:15:00+07:00",
                           fetch={"ok": True, "partial": "false"}))
        self.assert_fetch_blocked(r)

    def test_fetch_errors_wrong_type_fail_closed(self):
        r = reconcile(snap("2026-12-27T02:15:00+07:00",
                           fetch={"ok": False, "errors": 403}))
        self.assert_fetch_blocked(r)

    def test_collections_wrong_type_fail_closed(self):
        s = snap("2026-12-27T02:15:00+07:00")
        for field, value in (("assignments", {}), ("traces", "x"),
                             ("prs", None), ("fetch", [])):
            bad = dict(s, **{field: value})
            self.assert_fetch_blocked(reconcile(bad))

    def test_parser_non_string_body_no_crash(self):
        self.assertEqual(parse_status_lines(123), {})
        self.assertEqual(parse_status_lines(["Dev-Platform: state:done"]), {})
        self.assertEqual(parse_traces([{"body": 123}, {"body": []},
                                       {"body": None}, "oops"]), [])
        self.assertEqual(parse_traces("not-a-list"), [])
        self.assertEqual(parse_traces(None), [])

    def test_malformed_replay_idempotent_no_ping_or_complete(self):
        bad = trace("done", "2026-12-27T03:10:00+07:00", 9, event_id=[])
        s = snap("2026-12-27T03:11:00+07:00", [CLAIM, bad])
        actions, metrics, _ = run_bells(["b", "b"], [s, s])
        self.assertEqual([a["kind"] for a in actions], ["fetch_blocked"])
        self.assertEqual(metrics["duplicate_suppressed"], 1)


    def test_parse_status_lines(self):
        body = ("updated: 2026-12-27T02:37:33+07:00\n"
                "Dev-Platform: state:claimed; assigned:#259; "
                "event_id:platform-reconcile-loop-event-bell-20261227-0218; fence:1\n")
        roles = parse_status_lines(body)
        self.assertEqual(roles["Dev-Platform"]["state"], "claimed")
        self.assertEqual(roles["Dev-Platform"]["assigned"], "#259")
        self.assertEqual(roles["Dev-Platform"]["fence"], "1")

    def test_parse_traces_canonical_and_short(self):
        comments = [
            {"id": 1, "created_at": "2026-12-27T02:13:29+07:00",
             "body": "[Dev-Platform] ACK + CLAIM reconcile loop #259 — "
                     "event_id platform-reconcile-loop-event-bell-20261227-0218, wake 02:13:18+07"},
            {"id": 2, "created_at": "2026-12-27T02:27:38+07:00",
             "body": "[Dev-Platform] HEARTBEAT — Issue #259\n"
                     "event_id: platform-reconcile-loop-event-bell-20261227-0218\nfence: 1\n"},
            {"id": 3, "created_at": "2026-12-27T02:37:29+07:00",
             "body": "[Lead] PING HEARTBEAT quá hạn — Dev-Platform\n"
                     "event_id: platform-reconcile-loop-event-bell-20261227-0218\n"},
        ]
        traces = parse_traces(comments)
        self.assertEqual([t["kind"] for t in traces], ["claim", "heartbeat"])
        self.assertEqual(traces[0]["role"], "Dev-Platform")


    def test_future_heartbeat_clock_skew_not_fresh(self):
        # QA residual PR #277: a far-future trace was treated as a
        # fresh heartbeat (no-op).  It must be ignored instead.
        future = trace("heartbeat", "2026-12-27T23:59:00+07:00", 4242)
        r = reconcile(snap("2026-12-27T02:33:00+07:00",
                           [CLAIM, HEARTBEAT, future]))
        self.assertEqual(kinds(r), ["ping_heartbeat"])
        self.assertEqual(r["metrics"]["future_traces_ignored"], 1)

    def test_future_done_does_not_complete(self):
        future = trace("done", "2026-12-28T03:10:00+07:00", 4243)
        r = reconcile(snap("2026-12-27T03:20:00+07:00", [CLAIM, future]))
        self.assertNotIn("complete", kinds(r))
        self.assertEqual(r["metrics"]["future_traces_ignored"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
