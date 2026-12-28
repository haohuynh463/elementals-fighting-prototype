#!/usr/bin/env python3
"""Fault-injection tests for the pickup helper pilot.

Run: python3 -m unittest tools.agents.pickup_helper.test_pickup
or:  python3 tools/agents/pickup_helper/test_pickup.py
"""

import contextlib
import copy
import io
import json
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
            if self.post_behavior == "card_after_post":
                self.writes += 1
                self._next_id += 1
                self.comments.append({"id": self._next_id, "body": body})
                raise pickup.CardStop("userConfirmationRequired")
            if self.post_behavior == "fail_after_post":
                self.writes += 1
                self._next_id += 1
                self.comments.append({"id": self._next_id, "body": body})
                raise pickup.FailClosed("composio_not_successful")
            if self.post_behavior == "fail_no_post":
                raise pickup.FailClosed("composio_not_successful")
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
             event=EVENT, role="presentation", **extra):
    now = ASSIGN_AT + timedelta(seconds=pickup_s)
    wake = ASSIGN_AT + timedelta(seconds=23)
    return pickup.claim_flow(
        transport, role, 259, event, 8117521268, wake_at=wake,
        wake_source="watchdog sentinel p=27714", current_step="implement",
        dry_run=dry_run, lock_path=lock_path, now_fn=lambda: now,
        helper_started_at=wake + timedelta(seconds=2), **extra)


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

    def test_malformed_create_id_recheck_error_writes_unknown(self):
        # QA FAIL 8123773332: create landed (actual writes=1) but the
        # response has no int id, then the recheck itself errors.
        # Every recheck error kind must report writes="unknown" with
        # recheck_failed, never writes=0 (which would invite a blind
        # retry and a duplicate CLAIM).
        cases = (
            (pickup.UnknownOutcome("timeout"),
             "unknown_outcome_no_retry", None),
            (pickup.FailClosed("composio_not_successful"),
             "fail_closed_after_create", "composio_not_successful"),
            (pickup.CardStop("userConfirmationRequired"),
             "card_stop", None),
        )
        for error, expected_result, expected_reason in cases:
            class RecheckFailsTransport(FakeTransport):
                def list_comments_since(self, *args):
                    if self.writes:
                        raise error
                    return super().list_comments_since(*args)

            transport = RecheckFailsTransport(
                post_behavior="bad_response")
            result = run_flow(transport)
            self.assertEqual(transport.writes, 1, expected_result)
            self.assertEqual(result["result"], expected_result)
            self.assertEqual(result["writes"], "unknown",
                             expected_result)
            self.assertTrue(result["recheck_failed"], expected_result)
            if expected_reason is not None:
                self.assertEqual(result["reason"], expected_reason)
            if expected_result == "card_stop":
                self.assertEqual(
                    result["on_confirmation_required"],
                    "stop_no_retry_other_route")

    def test_card_stop_rechecks_writes_unknown(self):
        transport = FakeTransport(post_behavior="card")
        result = run_flow(transport)
        self.assertEqual(result["result"], "card_stop")
        self.assertEqual(result["writes"], "unknown")
        self.assertEqual(
            result["on_confirmation_required"],
            "stop_no_retry_other_route")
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

# Real Lead ASSIGN without any target_files line (comment 8121475941,
# QA verdict PR #300): R2 fixture, verbatim header/prose structure.
REAL_ASSIGN_NO_TARGETS = """[Lead] ACCEPT + ASSIGN QA verdict PR #300 exact-head — Issue #259

event_id: qa-verdict-pr300-20261227-2030
role: QA
checkpoint: 2026-12-27T21:35:00+07:00
deadline: 2026-12-27T22:35:00+07:00
work_key: qa:verdict:pr300:975d912d
head: 975d912d5a448ea24dcce5780cadea68b490c33f

ASSIGN QA: verdict doc lap exact-head PR #300, read-only, khong sua
code/docs, khong merge PR #300/#200, official_percent null.

fence: 1
assignment_key: qa:259:verdict:pr300
"""
# Real Lead ASSIGN with assignment_key and no work_key line
# (comment 8123160442, QA verdict PR #300): verbatim body.
REAL_ASSIGN_ASSIGNMENT_KEY = '[Lead] ACCEPT QA FAIL PR #299 + ASSIGN QA verdict PR #300 — Issue #259\n\nACCEPT [QA] FAIL 8123129416 + DONE 8123142869 (event qa-verdict-pr299-5150b286-20261227-2117): PR #299 exact-head 5150b2867da3adf472eaed5860b33deb2ef3d080 FAIL chặn merge — ledger chứa record event_type là list/dict (unhashable) làm assess_liveness/CLI/append_record raise raw TypeError thay vì fail-closed ledger_corrupt/CLI một dòng JSON exit 2/LedgerError. Không merge PR #299/PR #200. Fix thuộc Dev-Gameplay (owner PR #299): kiểm tra event_type là str trước dict lookup, rà seam unhashable tương tự, thêm regression test malformed list/dict cho validate_record/parse_record_line/read_ledger/assess_liveness/CLI/append zero-write; xếp ngay sau assignment deadline-canonical hiện tại của Dev-Gameplay, QA re-verdict exact-head mới sau fix.\n\nevent_id: qa-verdict-pr300-a250ad7-20261227-2156\nrole: QA\npr: 300\nhead: a250ad714de63670dcbb8eab972466cf8797669b\nbase: cf038ed7fbd033fc859439c8c76b2d352ba57206\ncheckpoint: 2026-12-27T22:56:00+07:00\ndeadline: 2026-12-27T23:56:00+07:00\ntarget_files: [docs/agents/pickup-helper-pilot.md, tools/agents/pickup_helper/README.md, tools/agents/pickup_helper/pickup.py, tools/agents/pickup_helper/test_pickup.py]\n\nVerdict độc lập exact-head PR #300 (pickup helper one-command CLAIM pilot, bản fix sau QA FAIL 8121594178): CLAIM một lần kèm target_files/ttl_deadline (trễ >60 giây bắt buộc LATE_PICKUP_REPORT đầy đủ), phát chuông claim; kiểm scope/head/base, exact bytes, CI exact-head, suite trên exact bytes, adversarial probe các nhóm đã FAIL (structured-marker dedupe, parser target_files, --expect-fence, lock bắt buộc fail-closed, truncation/malformed fail-closed, unknown post outcome recheck, card stop_no_retry_other_route, --dry-run zero-write). Gửi verdict PASS/FAIL + DONE full-schema (duplicate_attempts/duplicate_sources) trên #259 trước checkpoint; kẹt thì HEARTBEAT/BLOCKED kèm evidence. Không sửa code đang kiểm, không tự merge PR #300/PR #200, official_percent null/NOT_PUBLISHABLE. Lượt trùng thoát im lặng.\n\nfence: 2\nassignment_key: qa:259:verdict:pr300\n'


# Real Lead ASSIGN with main: instead of head: (comment 8125424350,
# fix pickup helper defects): verbatim header structure.
REAL_ASSIGN_MAIN_ALIAS = """[Lead] ACCEPT DONE sync/canary pickup + ASSIGN Dev-Gameplay-independent Dev-Presentation fix pickup helper defects — Issue #259
event_id: presentation-fix-pickup-helper-defects-20261227-2350
role: Dev-Presentation
main: 89c9c423f2cc2670b62dca96d3a63f9f4f20f181
checkpoint: 2026-12-28T00:50:00+07:00
deadline: 2026-12-28T01:50:00+07:00
work_key: presentation:fix:pickup-helper:89c9c42
target_files: [docs/agents/pickup-helper-pilot.md, tools/agents/pickup_helper/README.md, tools/agents/pickup_helper/pickup.py, tools/agents/pickup_helper/test_pickup.py]
fence: 1
"""

# Real Lead ASSIGN carrying both main: and head: with the same SHA
# (comment 8138617550, pickup fix): verbatim body.
REAL_ASSIGN_HEAD_MAIN_SAME = """[Lead] ASSIGN Dev-Presentation pickup fix — Issue #259
event_id: presentation-pickup-head-main-20261228-1104
role: Dev-Presentation
main: cf576d442996536229721f5eaefb21da8f546e75
head: cf576d442996536229721f5eaefb21da8f546e75
checkpoint: 2026-12-28T12:30:00+07:00
deadline: 2026-12-28T13:30:00+07:00
work_key: presentation:pickup:fix
fence: 1
target_files: [tools/agents/pickup_helper/pickup.py, tools/agents/pickup_helper/test_pickup.py, tools/agents/pickup_helper/README.md, docs/agents/pickup-helper-pilot.md]

Pickup sync cf576d4: Presentation75 QA88 Gameplay148 Content234 Platform262 giay, muc tieu <=60. Sua pickup helper: ASSIGN co ca head: va main: cung SHA thi chap nhan, khac SHA fail-closed writes=0; regression + fault-injection duplicate/missed/card=0. Mo PR, QA exact-head. Khong tu merge, khong merge PR #200, official_percent null/NOT_PUBLISHABLE.
"""

PR300_TARGETS = ["docs/agents/pickup-helper-pilot.md",
                 "tools/agents/pickup_helper/README.md",
                 "tools/agents/pickup_helper/pickup.py",
                 "tools/agents/pickup_helper/test_pickup.py"]


class QaFailFixTests(unittest.TestCase):
    def test_r2_real_assign_without_targets_needs_fallback(self):
        with self.assertRaises(pickup.FailClosed):
            pickup.parse_assign_body(
                REAL_ASSIGN_NO_TARGETS, 259, 8121475941,
                "2026-12-27T13:30:05Z")
        parsed = pickup.parse_assign_body(
            REAL_ASSIGN_NO_TARGETS, 259, 8121475941,
            "2026-12-27T13:30:05Z", target_files_fallback=PR300_TARGETS)
        self.assertEqual(parsed["target_files"], PR300_TARGETS)
        assignment = pickup.validate_assignment(
            parsed, expect_role="qa",
            expect_event="qa-verdict-pr300-20261227-2030",
            expect_issue=259, expect_fence=1)
        self.assertEqual(assignment["fence"], 1)

    def test_r2_prose_target_files_line(self):
        body = ASSIGN_BODY.replace(
            "ASSIGN dung 4 target_files moi:\n"
            "- docs/agents/pickup-helper-pilot.md\n"
            "- tools/agents/pickup_helper/README.md\n"
            "- tools/agents/pickup_helper/pickup.py\n"
            "- tools/agents/pickup_helper/test_pickup.py\n",
            "target_files: docs/agents/pickup-helper-pilot.md, "
            "tools/agents/pickup_helper/pickup.py\n")
        parsed = pickup.parse_assign_body(
            body, 259, 8117521268, "2026-12-27T10:00:48Z")
        self.assertEqual(parsed["target_files"], [
            "docs/agents/pickup-helper-pilot.md",
            "tools/agents/pickup_helper/pickup.py"])

    def test_r1_quoted_fenced_done_quoting_not_claim(self):
        quoted = {"id": 1, "body":
                  f"> [Dev-Presentation] CLAIM\n> event_id: {EVENT}\n"}
        fenced = {"id": 2, "body":
                  f"```\n[Dev-Presentation] CLAIM\n"
                  f"event_id: {EVENT}\n```\n"}
        done = {"id": 3, "body":
                f"[Dev-Presentation] DONE — Issue #259\n"
                f"event_id: {EVENT}\n"
                f"CLAIM truoc do: [Dev-Presentation] CLAIM "
                f"event_id: {EVENT}\n"}
        substring = {"id": 4, "body":
                     f"note [Dev-Presentation] CLAIM event_id: {EVENT}"}
        for comment in (quoted, fenced, done, substring):
            self.assertIsNone(pickup.find_existing_claim(
                [comment], "presentation", EVENT), comment["id"])
            transport = FakeTransport(comments=[comment])
            result = run_flow(transport)
            self.assertEqual(result["result"], "claimed", comment["id"])
            self.assertEqual(transport.writes, 1)

    def test_r1_structured_claim_still_dedupes(self):
        existing = {"id": 9, "body":
                    f"[Dev-Presentation] CLAIM — Issue #259\n\n"
                    f"event_id: {EVENT}\nfence: 1\n"}
        self.assertEqual(pickup.find_existing_claim(
            [existing], "presentation", EVENT, fence=1)["id"], 9)
        self.assertIsNone(pickup.find_existing_claim(
            [existing], "presentation", EVENT, fence=2))

    def test_r3_expect_fence_rejects_stale(self):
        transport = FakeTransport()
        with self.assertRaises(pickup.FailClosed) as ctx:
            run_flow(transport, expect_fence=2)
        self.assertIn("stale_fence", ctx.exception.reason)
        self.assertEqual(transport.writes, 0)
        result = run_flow(FakeTransport(), expect_fence=1)
        self.assertEqual(result["result"], "claimed")
        for bad in (True, 1.0, "1", 0, 10**9):
            with self.assertRaises(pickup.FailClosed):
                run_flow(FakeTransport(), expect_fence=bad)

    def test_r4_default_lock_concurrent_one_write(self):
        transport = FakeTransport()
        results, errors = [], []

        def worker():
            try:
                results.append(run_flow(transport))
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
        for result in results:
            self.assertIn(result["result"],
                          ("claimed", "already_claimed"))

    def test_r4_lock_unavailable_fail_closed(self):
        transport = FakeTransport()
        with self.assertRaises(pickup.FailClosed):
            run_flow(transport, lock_path="/nonexistent-dir-xyz/x.lock")
        self.assertEqual(transport.writes, 0)
        self.assertEqual(transport.requests, 0)

    def test_r5_error_after_create_recovers(self):
        for behavior in ("card_after_post", "fail_after_post"):
            transport = FakeTransport(post_behavior=behavior)
            result = run_flow(transport)
            self.assertEqual(result["result"], "claimed_recovered",
                             behavior)
            self.assertEqual(result["writes"], 1)
            self.assertEqual(transport.writes, 1)

    def test_r5_error_no_post_writes_unknown(self):
        transport = FakeTransport(post_behavior="fail_no_post")
        result = run_flow(transport)
        self.assertEqual(result["result"], "fail_closed_after_create")
        self.assertEqual(result["writes"], "unknown")
        self.assertEqual(transport.writes, 0)

    def test_truncation_markers_fail_closed(self):
        transport = pickup.ComposioTransport("o", "r")
        import json as _json

        def fake_run(payload):
            class Proc:
                returncode = 0
                stderr = ""
                stdout = _json.dumps({"content": [{"text": _json.dumps({
                    "successful": True,
                    "data": {"results": [{"response": {
                        "successful": True, "data": payload}}]}})}]})
            return lambda *a, **k: Proc()

        original = pickup.subprocess.run
        try:
            for payload in ({"data_preview": "[]"},
                            {"comments": [], "remote_file_info": {}},
                            {"nested": [{"data_preview": 1}]}):
                pickup.subprocess.run = fake_run(payload)
                with self.assertRaises(pickup.FailClosed) as ctx:
                    transport.list_comments_since(259, "x", 5, 1)
                self.assertIn("truncated_response", ctx.exception.reason)
            pickup.subprocess.run = fake_run({"comments": "nope"})
            with self.assertRaises(pickup.FailClosed):
                transport.list_comments_since(259, "x", 5, 1)
            pickup.subprocess.run = fake_run({"comments": []})
            self.assertEqual(
                transport.list_comments_since(259, "x", 5, 1), [])
        finally:
            pickup.subprocess.run = original

    def test_assignment_key_as_work_key_real_assign(self):
        parsed = pickup.parse_assign_body(
            REAL_ASSIGN_ASSIGNMENT_KEY, 259, 8123160442,
            "2026-12-27T14:55:52Z")
        self.assertEqual(parsed["work_key"], "qa:259:verdict:pr300")
        assignment = pickup.validate_assignment(
            parsed, expect_role="qa",
            expect_event="qa-verdict-pr300-a250ad7-20261227-2156",
            expect_issue=259, expect_fence=2)
        self.assertEqual(assignment["target_files"], PR300_TARGETS)
        # Both keys present: work_key wins; duplicate key fails closed.
        both = ASSIGN_BODY + "\nassignment_key: qa:259:verdict:pr300\n"
        self.assertEqual(pickup.parse_assign_body(
            both, 259, 8117521268,
            "2026-12-27T10:00:48Z")["work_key"],
            "presentation:pickup-helper:pilot:v1")
        dup = REAL_ASSIGN_ASSIGNMENT_KEY + "assignment_key: qa:x\n"
        with self.assertRaises(pickup.FailClosed):
            pickup.parse_assign_body(
                dup, 259, 8123160442, "2026-12-27T14:55:52Z")
        # Neither key: --work-key fallback, still strict-validated.
        neither = ASSIGN_BODY.replace(
            "work_key: presentation:pickup-helper:pilot:v1\n", "")
        with self.assertRaises(pickup.FailClosed):
            pickup.parse_assign_body(
                neither, 259, 8117521268, "2026-12-27T10:00:48Z")
        parsed = pickup.parse_assign_body(
            neither, 259, 8117521268, "2026-12-27T10:00:48Z",
            work_key_fallback="presentation:fix:pr300:a250ad7")
        self.assertEqual(parsed["work_key"],
                         "presentation:fix:pr300:a250ad7")
        bad = pickup.parse_assign_body(
            neither, 259, 8117521268, "2026-12-27T10:00:48Z",
            work_key_fallback="bad key!")
        with self.assertRaises(pickup.FailClosed):
            pickup.validate_assignment(bad, expect_role="presentation",
                                       expect_event=EVENT,
                                       expect_issue=259)

    def test_timeout_before_create_strict_json_exit2(self):
        class TimeoutTransport(FakeTransport):
            def __init__(self, stage):
                super().__init__()
                self.stage = stage

            def get_comment(self, comment_id):
                if self.stage == "fetch":
                    raise pickup.UnknownOutcome("composio_timeout")
                return super().get_comment(comment_id)

            def list_comments_since(self, *args):
                if self.stage == "dedupe":
                    raise pickup.UnknownOutcome("composio_timeout")
                return super().list_comments_since(*args)

        original = pickup.ComposioTransport
        try:
            for stage in ("fetch", "dedupe"):
                transport = TimeoutTransport(stage)
                pickup.ComposioTransport = lambda o, r, t=transport: t
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = pickup.main([
                        "claim", "--role", "presentation", "--issue",
                        "259", "--event-id", EVENT,
                        "--assign-comment-id", "8117521268",
                        "--dry-run"])
                self.assertEqual(rc, 2, stage)
                lines = out.getvalue().strip().splitlines()
                self.assertEqual(len(lines), 1, stage)
                result = json.loads(lines[0])
                self.assertEqual(result["result"],
                                 "unknown_outcome_no_retry", stage)
                self.assertEqual(result["writes"], 0, stage)
                self.assertEqual(transport.writes, 0, stage)
        finally:
            pickup.ComposioTransport = original

    def test_main_alias_as_exact_head_real_assign(self):
        parsed = pickup.parse_assign_body(
            REAL_ASSIGN_MAIN_ALIAS, 259, 8125424350,
            "2026-12-27T16:48:40Z")
        self.assertEqual(
            parsed["head"],
            "89c9c423f2cc2670b62dca96d3a63f9f4f20f181")
        assignment = pickup.validate_assignment(
            parsed, expect_role="presentation",
            expect_event="presentation-fix-pickup-helper-defects-"
                         "20261227-2350",
            expect_issue=259, expect_fence=1)
        self.assertEqual(assignment["target_files"], PR300_TARGETS)
        # Both head: and main: with the same SHA is accepted as
        # that exact head (real ASSIGN 8138617550); different SHAs
        # fail closed; a duplicate of either still fails closed.
        sha = "89c9c423f2cc2670b62dca96d3a63f9f4f20f181"
        parsed = pickup.parse_assign_body(
            REAL_ASSIGN_MAIN_ALIAS + f"head: {sha}\n", 259,
            8125424350, "2026-12-27T16:48:40Z")
        self.assertEqual(parsed["head"], sha)
        with self.assertRaises(pickup.FailClosed) as ctx:
            pickup.parse_assign_body(
                REAL_ASSIGN_MAIN_ALIAS + "head: " + "a" * 40 + "\n",
                259, 8125424350, "2026-12-27T16:48:40Z")
        self.assertEqual(ctx.exception.reason, "head_main_mismatch")
        with self.assertRaises(pickup.FailClosed) as ctx:
            pickup.parse_assign_body(
                REAL_ASSIGN_MAIN_ALIAS + f"main: {sha}\n", 259,
                8125424350, "2026-12-27T16:48:40Z")
        self.assertEqual(ctx.exception.reason,
                         "assign_field_count:main=2")
        # Verbatim real ASSIGN with head: == main: parses and
        # strict-validates; flipping one SHA fails closed.
        parsed = pickup.parse_assign_body(
            REAL_ASSIGN_HEAD_MAIN_SAME, 259, 8138617550,
            "2026-12-28T04:04:23Z")
        self.assertEqual(
            parsed["head"],
            "cf576d442996536229721f5eaefb21da8f546e75")
        assignment = pickup.validate_assignment(
            parsed, expect_role="presentation",
            expect_event="presentation-pickup-head-main-20261228-1104",
            expect_issue=259, expect_fence=1)
        self.assertEqual(assignment["head"], parsed["head"])
        flipped = REAL_ASSIGN_HEAD_MAIN_SAME.replace(
            "head: cf576d442996536229721f5eaefb21da8f546e75",
            "head: " + "b" * 40)
        with self.assertRaises(pickup.FailClosed) as ctx:
            pickup.parse_assign_body(
                flipped, 259, 8138617550, "2026-12-28T04:04:23Z")
        self.assertEqual(ctx.exception.reason, "head_main_mismatch")
        # Full flow on a head: == main: ASSIGN claims exactly once;
        # a mismatched pair writes nothing.
        body = ASSIGN_BODY.replace(
            "head: 696f245c64f7748f81273726a174c167959802b7",
            "main: 696f245c64f7748f81273726a174c167959802b7\n"
            "head: 696f245c64f7748f81273726a174c167959802b7")
        transport = FakeTransport(body=body)
        result = run_flow(transport)
        self.assertEqual(result["result"], "claimed")
        self.assertEqual(transport.writes, 1)
        bad_body = body.replace(
            "head: 696f245c64f7748f81273726a174c167959802b7",
            "head: " + "c" * 40)
        transport = FakeTransport(body=bad_body)
        with self.assertRaises(pickup.FailClosed) as ctx:
            run_flow(transport)
        self.assertEqual(ctx.exception.reason, "head_main_mismatch")
        self.assertEqual(transport.writes, 0)
        # Neither line, and malformed main: value, fail closed.
        neither = REAL_ASSIGN_MAIN_ALIAS.replace(f"main: {sha}\n", "")
        with self.assertRaises(pickup.FailClosed):
            pickup.parse_assign_body(
                neither, 259, 8125424350, "2026-12-27T16:48:40Z")
        bad = REAL_ASSIGN_MAIN_ALIAS.replace(sha, "89c9c42")
        parsed = pickup.parse_assign_body(
            bad, 259, 8125424350, "2026-12-27T16:48:40Z")
        with self.assertRaises(pickup.FailClosed):
            pickup.validate_assignment(parsed)
        # Full flow on a main:-only ASSIGN claims exactly once.
        body = ASSIGN_BODY.replace(
            "head: 696f245c64f7748f81273726a174c167959802b7",
            "main: 696f245c64f7748f81273726a174c167959802b7")
        transport = FakeTransport(body=body)
        result = run_flow(transport)
        self.assertEqual(result["result"], "claimed")
        self.assertEqual(transport.writes, 1)
        self.assertIn(
            "head: 696f245c64f7748f81273726a174c167959802b7",
            transport.comments[-1]["body"])

    def test_dedupe_small_pages_full_coverage(self):
        # 18 comments since assign (live tail size), existing CLAIM
        # last: scan must page at per_page<=5 and still find it.
        comments = [{"id": 100 + i, "body": f"note {i}"}
                    for i in range(17)]
        comments.append({"id": 200, "body":
                         f"[Dev-Presentation] CLAIM\n"
                         f"event_id: {EVENT}\nfence: 1\n"})
        seen_sizes = []

        class RecordingTransport(FakeTransport):
            def list_comments_since(self, issue, since, per_page, page):
                seen_sizes.append(per_page)
                return super().list_comments_since(
                    issue, since, per_page, page)

        transport = RecordingTransport(comments=comments)
        result = run_flow(transport)
        self.assertEqual(result["result"], "already_claimed")
        self.assertEqual(transport.writes, 0)
        self.assertTrue(seen_sizes)
        self.assertLessEqual(max(seen_sizes), 5)
        self.assertEqual(result["metrics"]["dedupe_page_size"], 5)
        # Scope bound preserved: >100 comments fails closed.
        many = [{"id": 100 + i, "body": "x"} for i in range(101)]
        transport = FakeTransport(comments=many)
        with self.assertRaises(pickup.FailClosed) as ctx:
            run_flow(transport)
        self.assertEqual(ctx.exception.reason, "dedupe_scope_exceeded")
        self.assertEqual(transport.writes, 0)

    def test_dedupe_truncated_page_restarts_smaller(self):
        class TruncatingTransport(FakeTransport):
            def list_comments_since(self, issue, since, per_page, page):
                if per_page > 2:
                    raise pickup.FailClosed(
                        "truncated_response:data_preview")
                return super().list_comments_since(
                    issue, since, per_page, page)

        existing = {"id": 123, "body":
                    f"[Dev-Presentation] CLAIM\nevent_id: {EVENT}\n"}
        transport = TruncatingTransport(comments=[existing])
        result = run_flow(transport)
        self.assertEqual(result["result"], "already_claimed")
        self.assertEqual(transport.writes, 0)
        self.assertEqual(result["metrics"]["dedupe_page_size"], 2)
        self.assertEqual(result["metrics"]["truncated_retries"], 1)
        # Truncation even at per_page=1: clear fail-closed, no write.
        class AlwaysTruncated(FakeTransport):
            def list_comments_since(self, *args):
                raise pickup.FailClosed(
                    "truncated_response:data_preview")

        transport = AlwaysTruncated()
        with self.assertRaises(pickup.FailClosed) as ctx:
            run_flow(transport)
        self.assertEqual(ctx.exception.reason,
                         "truncated_response:data_preview")
        self.assertEqual(transport.writes, 0)

    def test_dedupe_pagination_inconsistent_fail_closed(self):
        dup = [{"id": 5, "body": "a"}, {"id": 5, "body": "b"}]
        transport = FakeTransport(comments=dup)
        with self.assertRaises(pickup.FailClosed) as ctx:
            run_flow(transport)
        self.assertEqual(ctx.exception.reason,
                         "dedupe_pagination_inconsistent")
        self.assertEqual(transport.writes, 0)
        bad_id = [{"id": "x", "body": "a"}]
        transport = FakeTransport(comments=bad_id)
        with self.assertRaises(pickup.FailClosed):
            run_flow(transport)
        self.assertEqual(transport.writes, 0)

    def test_truncation_at_envelope_level_not_masked(self):
        # Composio truncation can replace data at the response level;
        # it must surface as truncated_response, never unparsable.
        transport = pickup.ComposioTransport("o", "r")
        import json as _json

        def fake_run(envelope):
            class Proc:
                returncode = 0
                stderr = ""
                stdout = _json.dumps(
                    {"content": [{"text": _json.dumps(envelope)}]})
            return lambda *a, **k: Proc()

        variants = (
            {"successful": True, "data": {"results": [
                {"response": {"successful": True,
                              "data_preview": "[...]"}}]}},
            {"successful": True, "data": {"results": [
                {"data_preview": "[...]",
                 "response": {"successful": True,
                              "data": {"comments": []}}}]}},
            {"successful": True, "data_preview": "[...]",
             "data": {"results": []}},
        )
        original = pickup.subprocess.run
        try:
            for envelope in variants:
                pickup.subprocess.run = fake_run(envelope)
                with self.assertRaises(pickup.FailClosed) as ctx:
                    transport.list_comments_since(259, "x", 5, 1)
                self.assertEqual(
                    ctx.exception.reason,
                    "truncated_response:data_preview")
        finally:
            pickup.subprocess.run = original


class ExactHeadBaseAssertTests(unittest.TestCase):
    HEAD = "3bf88968229aff6c6a739e47932a7f58dc36f890"
    BASE = "cf576d442996536229721f5eaefb21da8f546e75"

    def test_exact_head_base_ok(self):
        asserted = pickup.assert_exact_head_base(
            self.HEAD, self.HEAD, expected_base=self.BASE,
            actual_base=self.BASE)
        self.assertEqual(asserted,
                         {"head": self.HEAD, "base": self.BASE})
        # Head-only assert (no base expected) also passes.
        self.assertEqual(
            pickup.assert_exact_head_base(self.HEAD, self.HEAD),
            {"head": self.HEAD, "base": None})

    def test_changed_head_or_base_fails_closed(self):
        for kwargs, reason in (
                ({"expected_head": self.HEAD,
                  "actual_head": "a" * 40}, "exact_head_mismatch"),
                ({"expected_head": self.HEAD,
                  "actual_head": self.HEAD,
                  "expected_base": self.BASE,
                  "actual_base": "b" * 40}, "merge_base_mismatch"),
                ({"expected_head": self.HEAD,
                  "actual_head": self.HEAD,
                  "expected_base": self.BASE},
                 "merge_base_missing"),
                ({"expected_head": "short",
                  "actual_head": self.HEAD}, "bad_expected_head"),
                ({"expected_head": self.HEAD,
                  "actual_head": self.HEAD.upper()},
                 "bad_actual_head")):
            with self.assertRaises(pickup.FailClosed) as ctx:
                pickup.assert_exact_head_base(**kwargs)
            self.assertTrue(
                ctx.exception.reason.startswith(reason),
                ctx.exception.reason)

    def test_assign_base_parsed_and_asserted_in_claim_flow(self):
        body = ASSIGN_BODY.replace(
            "head: 696f245c64f7748f81273726a174c167959802b7",
            "head: 696f245c64f7748f81273726a174c167959802b7\n"
            "base: cf576d442996536229721f5eaefb21da8f546e75")
        parsed = pickup.parse_assign_body(
            body, 259, 8117521268, "2026-12-27T10:00:48Z")
        self.assertEqual(parsed["base"], self.BASE)
        assignment = pickup.validate_assignment(parsed)
        self.assertEqual(assignment["base"], self.BASE)
        # Matching expect-head/base claims exactly once.
        transport = FakeTransport(body=body)
        result = run_flow(
            transport,
            expect_head="696f245c64f7748f81273726a174c167959802b7",
            expect_base=self.BASE)
        self.assertEqual(result["result"], "claimed")
        self.assertEqual(transport.writes, 1)
        # Changed head or base: fail closed, zero writes.
        for extra in ({"expect_head": "a" * 40},
                      {"expect_base": "b" * 40}):
            transport = FakeTransport(body=body)
            with self.assertRaises(pickup.FailClosed):
                run_flow(transport, **extra)
            self.assertEqual(transport.writes, 0)
        # Expected base but ASSIGN carries none: zero writes.
        transport = FakeTransport()
        with self.assertRaises(pickup.FailClosed) as ctx:
            run_flow(transport, expect_base=self.BASE)
        self.assertEqual(ctx.exception.reason, "merge_base_missing")
        self.assertEqual(transport.writes, 0)
        # Malformed/duplicate base fails closed at parse/validate.
        bad = body.replace(self.BASE, "cf576d4")
        parsed = pickup.parse_assign_body(
            bad, 259, 8117521268, "2026-12-27T10:00:48Z")
        with self.assertRaises(pickup.FailClosed):
            pickup.validate_assignment(parsed)
        with self.assertRaises(pickup.FailClosed):
            pickup.parse_assign_body(
                body + f"base: {self.BASE}\n", 259, 8117521268,
                "2026-12-27T10:00:48Z")

    def test_assert_head_base_cli_zero_write(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = pickup.main([
                "assert-head-base", "--expected-head", self.HEAD,
                "--actual-head", self.HEAD,
                "--expected-base", self.BASE,
                "--actual-base", self.BASE])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["result"],
                         "exact_head_base_ok")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = pickup.main([
                "assert-head-base", "--expected-head", self.HEAD,
                "--actual-head", "a" * 40])
        self.assertEqual(rc, 2)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["result"], "fail_closed")
        self.assertEqual(payload["writes"], 0)



class AckFlowTests(unittest.TestCase):
    """ACK-first skeleton before deep reads (Issue #315 audit)."""

    def run_ack(self, transport, pickup_s=30, **extra):
        now = ASSIGN_AT + timedelta(seconds=pickup_s)
        return pickup.ack_flow(
            transport, "presentation", 259, EVENT, 8117521268,
            wake_source="sentinel", now_fn=lambda: now, **extra)

    def test_ack_posts_skeleton_once(self):
        transport = FakeTransport()
        result = self.run_ack(transport)
        self.assertEqual(result["result"], "acked")
        self.assertEqual(result["writes"], 1)
        self.assertEqual(result["pickup_seconds"], 30)
        body = transport.comments[-1]["body"]
        self.assertTrue(body.startswith("[Dev-Presentation] ACK"))
        self.assertIn("ack_kind: skeleton_before_deep_reads", body)
        self.assertNotIn("target_files:", body)

    def test_ack_duplicate_trigger_already_acked_zero_write(self):
        transport = FakeTransport()
        self.run_ack(transport)
        writes = transport.writes
        result = self.run_ack(transport, pickup_s=40)
        self.assertEqual(result["result"], "already_acked")
        self.assertEqual(result["writes"], 0)
        self.assertEqual(transport.writes, writes)

    def test_ack_after_claim_already_claimed_zero_write(self):
        transport = FakeTransport()
        run_flow(transport, pickup_s=70)
        writes = transport.writes
        result = self.run_ack(transport, pickup_s=80)
        self.assertEqual(result["result"], "already_claimed")
        self.assertEqual(transport.writes, writes)

    def test_claim_after_ack_still_claims(self):
        transport = FakeTransport()
        self.run_ack(transport)
        result = run_flow(transport, pickup_s=70)
        self.assertEqual(result["result"], "claimed")
        self.assertEqual(transport.writes, 2)

    def test_ack_wrong_event_fail_closed_zero_write(self):
        transport = FakeTransport(body="[Lead] ASSIGN\n\n"
                                  "event_id: other-event-1\n")
        with self.assertRaises(pickup.FailClosed):
            self.run_ack(transport)
        self.assertEqual(transport.writes, 0)

    def test_ack_dry_run_zero_write(self):
        transport = FakeTransport()
        result = self.run_ack(transport, dry_run=True)
        self.assertEqual(result["result"], "dry_run")
        self.assertEqual(transport.writes, 0)
        self.assertIn("rendered_ack", result)

    def test_ack_late_over_threshold_marks_report(self):
        transport = FakeTransport()
        result = self.run_ack(transport, pickup_s=90)
        self.assertEqual(result["result"], "acked")
        self.assertIn("LATE_PICKUP_REPORT",
                      transport.comments[-1]["body"])

    def test_ack_timeout_after_post_recovers_no_duplicate(self):
        transport = FakeTransport(post_behavior="timeout_after_post")
        result = self.run_ack(transport)
        self.assertEqual(result["result"], "acked_recovered")
        self.assertEqual(transport.writes, 1)

    def test_ack_quoted_ack_text_not_dedupe(self):
        quoted = {"id": 8001, "body": "> [Dev-Presentation] ACK\n"
                  "> event_id: " + EVENT + "\n"}
        transport = FakeTransport(comments=[quoted])
        result = self.run_ack(transport)
        self.assertEqual(result["result"], "acked")


if __name__ == "__main__":
    unittest.main(verbosity=2)
