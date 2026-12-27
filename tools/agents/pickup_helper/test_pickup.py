#!/usr/bin/env python3
"""Fault-injection tests for the pickup helper pilot.

Run: python3 -m unittest tools.agents.pickup_helper.test_pickup
or:  python3 tools/agents/pickup_helper/test_pickup.py
"""

import copy
import os
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pickup  # noqa: E402

ASSIGN_AT = datetime(2026, 12, 27, 17, 0, 48,
                     tzinfo=timezone(timedelta(hours=7)))
EVENT = "presentation-pickup-helper-pilot-20261227-1701"
ASSIGN_BODY = """[Lead] ASSIGN pilot — Issue #259

event_id: presentation-pickup-helper-pilot-20261227-1701
role: Dev-Presentation
checkpoint: 2026-12-27T17:50:00+07:00
deadline: 2026-12-27T18:45:00+07:00
work_key: presentation:pickup-helper:pilot:v1
head: 696f245c64f7748f81273726a174c167959802b7
fence: 1

ASSIGN dung 4 target_files moi:
- docs/agents/pickup-helper-pilot.md
- tools/agents/pickup_helper/README.md
- tools/agents/pickup_helper/pickup.py
- tools/agents/pickup_helper/test_pickup.py

Acceptance: CLAIM mot lan, duplicate=0, missed=0. Gap the xac nhan/userConfirmationRequired thi dung.
"""

BASELINE_PICKUPS = [143, 100, 88, 79, 76, 81, 105, 79, 81, 63]


class FakeTransport:
    def __init__(self, body=ASSIGN_BODY, comments=None,
                 post_behavior="ok"):
        self.body = body
        self.comments = list(comments or [])
        self.post_behavior = post_behavior
        self.requests = 0
        self.bytes_read = 0
        self.writes = 0
        self._lock = threading.Lock()
        self._next_id = 9000

    def get_comment(self, comment_id):
        self.requests += 1
        return {"id": comment_id, "body": self.body,
                "created_at": "2026-12-27T10:00:48Z"}

    def list_comments_since(self, issue, since_iso, per_page, page):
        self.requests += 1
        start = (page - 1) * per_page
        return list(self.comments[start:start + per_page])

    def create_comment(self, issue, body):
        with self._lock:
            self.requests += 1
            if self.post_behavior == "card":
                raise pickup.CardStop("userConfirmationRequired")
            self.writes += 1
            self._next_id += 1
            comment = {"id": self._next_id, "body": body}
            self.comments.append(comment)
            if self.post_behavior == "timeout_after_post":
                raise pickup.UnknownOutcome("timeout")
            if self.post_behavior == "bad_response":
                return {"id": "not-an-int"}
            return comment


def run_flow(transport, pickup_s=70, dry_run=False, lock_path=None,
             event=EVENT, role="presentation"):
    now = ASSIGN_AT + timedelta(seconds=pickup_s)
    wake = ASSIGN_AT + timedelta(seconds=23)
    return pickup.claim_flow(
        transport, role, 259, event, 8117521268, wake_at=wake,
        wake_source="watchdog sentinel p=27714", current_step="implement",
        dry_run=dry_run, lock_path=lock_path, now_fn=lambda: now,
        helper_started_at=wake + timedelta(seconds=2))


class ClaimFlowTests(unittest.TestCase):
    def test_happy_path_posts_once_with_late_report(self):
        transport = FakeTransport()
        result = run_flow(transport, pickup_s=70)
        self.assertEqual(result["result"], "claimed")
        self.assertEqual(result["writes"], 1)
        self.assertEqual(transport.writes, 1)
        body = transport.comments[-1]["body"]
        self.assertIn("[Dev-Presentation] CLAIM", body)
        self.assertIn("LATE_PICKUP_REPORT:", body)
        self.assertIn("pickup_seconds: 70", body)
        self.assertIn("assign_to_wake_seconds: 23.0", body)

    def test_pickup_boundaries_59_60_61(self):
        for seconds, late in ((59, False), (60, False), (61, True)):
            transport = FakeTransport()
            result = run_flow(transport, pickup_s=seconds)
            self.assertEqual(result["result"], "claimed")
            self.assertEqual(
                "LATE_PICKUP_REPORT:" in transport.comments[-1]["body"],
                late, seconds)

    def test_dry_run_zero_write(self):
        transport = FakeTransport()
        result = run_flow(transport, dry_run=True)
        self.assertEqual(result["result"], "dry_run")
        self.assertEqual(result["writes"], 0)
        self.assertEqual(transport.writes, 0)
        self.assertIn("CLAIM", result["rendered_claim"])

    def test_existing_claim_already_claimed_zero_write(self):
        existing = {"id": 123, "body":
                    f"[Dev-Presentation] CLAIM\nevent_id: {EVENT}\n"}
        transport = FakeTransport(comments=[existing])
        result = run_flow(transport)
        self.assertEqual(result["result"], "already_claimed")
        self.assertEqual(result["claim_comment_id"], 123)
        self.assertEqual(transport.writes, 0)

    def test_concurrent_runs_one_claim(self):
        transport = FakeTransport()
        lock_path = "/tmp/pickup-helper-test.lock"
        results, errors = [], []

        def worker():
            try:
                results.append(run_flow(transport, lock_path=lock_path))
            except pickup.FailClosed as exc:
                errors.append(exc.reason)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(transport.writes, 1)
        claimed = [r for r in results if r["result"] == "claimed"]
        self.assertEqual(len(claimed), 1)

    def test_timeout_after_post_recovers_without_duplicate(self):
        transport = FakeTransport(post_behavior="timeout_after_post")
        result = run_flow(transport)
        self.assertEqual(result["result"], "claimed_recovered")
        self.assertEqual(transport.writes, 1)

    def test_bad_post_response_rechecks(self):
        transport = FakeTransport(post_behavior="bad_response")
        result = run_flow(transport)
        self.assertEqual(result["result"], "claimed")
        self.assertEqual(transport.writes, 1)

    def test_card_stop_zero_write(self):
        transport = FakeTransport(post_behavior="card")
        with self.assertRaises(pickup.CardStop):
            run_flow(transport)
        self.assertEqual(transport.writes, 0)

    def test_wrong_role_event_fail_closed(self):
        for kwargs in ({"role": "gameplay"}, {"event": "other-event-1"}):
            transport = FakeTransport()
            with self.assertRaises(pickup.FailClosed):
                run_flow(transport, **kwargs)
            self.assertEqual(transport.writes, 0)

    def test_missing_assign_field_fail_closed(self):
        body = ASSIGN_BODY.replace("fence: 1\n", "")
        transport = FakeTransport(body=body)
        with self.assertRaises(pickup.FailClosed):
            run_flow(transport)
        self.assertEqual(transport.writes, 0)

    def test_ambiguous_assign_field_fail_closed(self):
        body = ASSIGN_BODY + "\nfence: 2\n"
        transport = FakeTransport(body=body)
        with self.assertRaises(pickup.FailClosed):
            run_flow(transport)
        self.assertEqual(transport.writes, 0)

    def test_replay_ten_historical_baseline(self):
        summary = pickup.summarize_pickups(BASELINE_PICKUPS)
        self.assertEqual(summary["count"], 10)
        self.assertEqual(summary["max"], 143)
        self.assertEqual(summary["over_threshold"], 10)
        self.assertEqual(summary["median"], 81.0)


def valid_assignment():
    return {
        "role": "presentation", "issue": 259, "event_id": EVENT,
        "work_key": "presentation:pickup-helper:pilot:v1", "fence": 1,
        "head": "696f245c64f7748f81273726a174c167959802b7",
        "checkpoint": "2026-12-27T17:50:00+07:00",
        "deadline": "2026-12-27T18:45:00+07:00",
        "target_files": ["tools/agents/pickup_helper/pickup.py"],
        "assign_comment_id": 8117521268,
        "assign_at": "2026-12-27T17:00:48+07:00",
    }


class ValidateAssignmentTests(unittest.TestCase):
    def assert_fail(self, mutate):
        obj = valid_assignment()
        mutate(obj)
        with self.assertRaises(pickup.FailClosed):
            pickup.validate_assignment(obj, expect_role="presentation",
                                       expect_event=EVENT, expect_issue=259)

    def test_valid(self):
        result = pickup.validate_assignment(valid_assignment())
        self.assertEqual(result["fence"], 1)

    def test_missing_and_extra_keys(self):
        self.assert_fail(lambda o: o.pop("fence"))
        self.assert_fail(lambda o: o.update(extra=1))

    def test_wrong_types_bool_float_nan_huge(self):
        for bad in (True, 1.0, float("nan"), float("inf"), 10**30, 0, -1,
                    "1", None):
            self.assert_fail(lambda o, b=bad: o.update(fence=b))

    def test_timestamps_naive_and_order(self):
        self.assert_fail(lambda o: o.update(
            checkpoint="2026-12-27T17:50:00"))
        self.assert_fail(lambda o: o.update(
            deadline="2026-12-27T17:00:00+07:00"))
        self.assert_fail(lambda o: o.update(checkpoint="not-a-time"))

    def test_target_files_malformed(self):
        for bad in ([], ["a.py", "a.py"], ["/abs.py"], ["../x.py"],
                    ["a/../x.py"], [""], [123], "a.py", ["a b.py"]):
            self.assert_fail(lambda o, b=bad: o.update(target_files=b))

    def test_head_and_ids(self):
        self.assert_fail(lambda o: o.update(head="XYZ"))
        self.assert_fail(lambda o: o.update(head="a" * 39))
        self.assert_fail(lambda o: o.update(event_id="Bad Event"))
        self.assert_fail(lambda o: o.update(issue=True))
        self.assert_fail(lambda o: o.update(assign_comment_id=-5))

    def test_stale_fence_expectation_via_event_mismatch(self):
        obj = valid_assignment()
        with self.assertRaises(pickup.FailClosed):
            pickup.validate_assignment(obj, expect_event="other-event-2")

    def test_summarize_rejects_malformed(self):
        for bad in ([], [True], [float("nan")], [-1], [10**9], ["70"]):
            with self.assertRaises(pickup.FailClosed):
                pickup.summarize_pickups(bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
