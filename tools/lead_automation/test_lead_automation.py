#!/usr/bin/env python3
"""Fault-injection tests: the 22/12/2026 silent-worker incidents must alert.

PR #153 QA pre-review matrix (Issue #141 comment 7944891380): each test
below is named for its acceptance ID (PR153-F1a..F5) so DONE/QA can map
ID -> test -> evidence. Fake clock/fixtures only; no real GitHub, no
real STATUS/signal writes.
"""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

for _candidate in (Path(__file__).resolve().parent.parent / "agent_watchdog",
                   Path(__file__).resolve().parent.parent / "lead-watchdog"):
    if (_candidate / "watchdog.py").exists():
        sys.path.insert(0, str(_candidate))
# Canonical watchdog beside this test (repo) / deployed Lead copy wins.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import lead_automation as la
import watchdog

TZ = dt.timezone(dt.timedelta(hours=7))


def epoch(s):
    return int(dt.datetime.fromisoformat(s).timestamp())


STATUS_SLICE_B = """updated: 2026-12-22T14:27:24+07:00
main: 9d79e26
open_PRS: 0
agent-status: seq=240 g=0 p=0 t=16141 q=0 c=0 l=0

Dev-Platform: state:working-slice-b; assigned:#141; event_id:cg-gem-helper-slice-b-20261222-1426; claim:7941361489; last_trace:2026-12-22T14:27:39+07:00; token:t=16141; next:done-bell-then-qa
QA: state:idle; assigned:none; exception:none; next:wait
Lead: state:production; last:assign-slice-b; next:wait-done
"""

STATUS_DONE = STATUS_SLICE_B.replace(
    "state:working-slice-b; assigned:#141; event_id:cg-gem-helper-slice-b-20261222-1426;",
    "state:idle-after-done-slice-b; assigned:none;")


class FakeCoord:
    def __init__(self, body=STATUS_SLICE_B, fail_signal=False,
                 fail_comment=False, fail_status=False,
                 fail_status_body=False):
        self.body, self.fail_signal, self.calls = body, fail_signal, []
        self.fail_comment, self.fail_status = fail_comment, fail_status
        self.fail_status_body = fail_status_body

    def status_body(self):
        if self.fail_status_body:
            raise RuntimeError("status read boom")
        return self.body

    def current_seq(self, body=None):
        return 240

    def one(self, slug, thought, **args):
        self.calls.append(("comment", args["issue_number"]))
        if self.fail_comment:
            raise RuntimeError("comment boom")
        return {"id": 999}

    def update_status(self, seq, tok, lines, open_pr_count=None):
        self.calls.append(("status", seq, tok))
        if self.fail_status:
            raise RuntimeError("status boom")
        # Simulate the deployed coordinator rewriting STATUS: seq and
        # the token map it was handed become the next read's body, and
        # supplied role lines replace the old ones. Missing token
        # keys would become 0 here, exactly like production.
        import re as _re
        # Canonical template (token f included): a coordinator that
        # formats its own header without f= is the 28-29/12 incident.
        body = la.rewrite_agent_status_line(self.body, seq, tok)
        for label, line in (lines or {}).items():
            if not isinstance(line, str):
                continue
            if _re.search(rf"^{_re.escape(label)}:", body, _re.M):
                body = _re.sub(rf"^{_re.escape(label)}:.*$",
                               line.replace("\\", "\\\\"), body,
                               count=1, flags=_re.M)
            else:
                body = body.rstrip() + "\n" + line + "\n"
        self.body = body
        return "9d79e26"

    def signal(self, seq, tok):
        self.calls.append(("signal", seq, tok))
        if self.fail_signal:
            raise RuntimeError("signal boom")
        return dt.datetime.now(TZ), "abc123"


def status_body(seq, platform_line):
    return (f"updated: 2026-12-22T16:00:00+07:00\nmain: e12884e\n"
            f"open_PRS: 2\nagent-status: seq={seq} g=0 p=0 t=14351 "
            f"q=0 c=0 l=0\n\n{platform_line}\n"
            "QA: state:idle; assigned:none; exception:none; next:wait\n"
            "Lead: state:production; last:x; next:wait\n")


OLD_STATUS = status_body(
    240, "Dev-Platform: state:idle; assigned:none; exception:none; "
         "next:wait-assignment")
T0 = epoch("2026-12-22T16:00:00+07:00")


class LeadAutomationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.base = base
        la.EXPECTATIONS = base / "expectations.json"
        la.AUDIT = base / "audit.jsonl"
        la.LOCK = base / "lead-automation.lock"
        la.BASE = base
        self._real_now = la.now_epoch
        la.now_epoch = lambda: T0

    def tearDown(self):
        la.now_epoch = self._real_now
        self.tmp.cleanup()

    # -- helpers ------------------------------------------------------
    def do_assign(self, coord, event_id="evt-fix", kind="done", **kw):
        role = kw.pop("role", "platform")
        label = la.ROLE_LABEL[role]
        return la.assign(
            role=role, issue=kw.pop("issue", la.CANONICAL_INBOX_ISSUE),
            event_id=event_id, kind=kind,
            threshold_s=600, ack_threshold_s=60, comment_body="work",
            status_lines={label: kw.pop(
                "status_line",
                f"{label}: state:assigned; assigned:#141; "
                f"event_id:{event_id}; next:claim"),
                "Lead": "y"},
            open_pr_count=2, coord=coord, **kw)

    def armed(self, event_id="evt-fix"):
        return [e for e in la.load_registry()["expectations"]
                if e["event_id"] == event_id]

    def assert_armed(self, event_id="evt-fix", kinds=("ack", "heartbeat",
                                                     "done")):
        exps = self.armed(event_id)
        self.assertEqual({e["kind"] for e in exps}, set(kinds))
        self.assertTrue(all(e["source"] == "assign" for e in exps))
        return exps

    def audit_records(self):
        if not la.AUDIT.exists():
            return []
        return [json.loads(l) for l in la.AUDIT.read_text().splitlines()]

    def assert_two_poll_alert(self, event_id="evt-fix"):
        """Ack overdue: poll1 candidate, poll2 one alert, poll3 dedupe."""
        exps = la.load_registry()["expectations"]
        state, seen = {}, []
        for offset in (61, 121, 181):
            alerts, _obs, state = watchdog.evaluate(
                exps, state, {}, T0 + offset)
            seen.append([(a["event_id"], a["kind"]) for a in alerts])
        self.assertEqual(seen[0], [], "first overdue poll must not alert")
        self.assertEqual(seen[1], [(event_id, "ack")],
                         "second consecutive overdue poll alerts once")
        self.assertEqual(seen[2], [], "third poll must dedupe, not re-alert")

    def test_reconcile_autocreates_missing_expectation_and_watchdog_alerts(self):
        # Incident replay: assignment exists in STATUS, nobody created an
        # expectation. Reconcile must create one from last_trace 14:27:39,
        # and the watchdog must alert by ~14:34, not after Hào asks at 15:12.
        result = la.reconcile(STATUS_SLICE_B, now=epoch("2026-12-22T14:28:00+07:00"))
        self.assertEqual(result["created"],
                         ["cg-gem-helper-slice-b-20261222-1426"])
        data = la.load_registry()
        state = {}
        alerts = []
        for minute in range(29, 36):  # hook polls 14:29..14:35
            now = epoch(f"2026-12-22T14:{minute:02d}:00+07:00")
            alerts, _obs, state = watchdog.evaluate(
                data["expectations"], state, {}, now)
            if alerts:
                break
        self.assertTrue(alerts, "silent worker must alert within minutes")
        self.assertLessEqual(minute, 34)

    def test_reconcile_clears_finished_event(self):
        la.reconcile(STATUS_SLICE_B, now=epoch("2026-12-22T14:28:00+07:00"))
        result = la.reconcile(STATUS_DONE, now=epoch("2026-12-22T15:41:00+07:00"))
        self.assertIn("cg-gem-helper-slice-b-20261222-1426", result["cleared"])
        self.assertEqual(la.load_registry()["expectations"], [])

    def test_terminal_awaiting_state_is_not_active(self):
        body = STATUS_SLICE_B.replace(
            "state:working-slice-b;", "state:done-pr152-awaiting-qa-verdict;")
        result = la.reconcile(body, now=epoch("2026-12-22T15:45:00+07:00"))
        self.assertEqual(result["created"], [])

    def test_assign_writes_expectations_before_signal_and_distinct_token(self):
        coord = FakeCoord()
        result = la.assign(
            role="platform", issue=la.CANONICAL_INBOX_ISSUE, event_id="evt-1", kind="done",
            threshold_s=600, ack_threshold_s=60, comment_body="work",
            status_lines={"Dev-Platform": "Dev-Platform: state:assigned; "
                              "assigned:#141; event_id:evt-1",
                              "Lead": "y"},
            open_pr_count=0, coord=coord)
        self.assertEqual(result["token"], 16142)  # prev 16141 + 1, distinct
        kinds = {e["kind"] for e in la.load_registry()["expectations"]}
        self.assertEqual(kinds, {"ack", "heartbeat", "done"})
        self.assertEqual([c[0] for c in coord.calls],
                         ["comment", "status", "signal"])
        audit_events = [json.loads(l)["event"]
                        for l in la.AUDIT.read_text().splitlines()]
        self.assertEqual(audit_events[0], "expectations_written")

    def test_assign_failure_keeps_expectation_armed(self):
        coord = FakeCoord(fail_signal=True)
        with self.assertRaises(RuntimeError):
            la.assign(role="qa", issue=la.CANONICAL_INBOX_ISSUE, event_id="evt-2", kind="verdict",
                      threshold_s=600, ack_threshold_s=60, comment_body="v",
                      status_lines={"QA": "QA: state:assigned; assigned:#141; "
                                    "event_id:evt-2", "Lead": "y"},
                      open_pr_count=1, coord=coord)
        kinds = {e["kind"] for e in la.load_registry()["expectations"]
                 if e["event_id"] == "evt-2"}
        self.assertEqual(kinds, {"ack", "heartbeat", "verdict"})

    def test_complete_clears_only_that_event(self):
        data = la.load_registry()
        la.upsert_expectation(data, event_id="a", role="qa", issue=141,
                              kind="ack", threshold_s=60)
        la.upsert_expectation(data, event_id="b", role="qa", issue=141,
                              kind="ack", threshold_s=60)
        la.save_registry(data)
        self.assertEqual(la.clear_expectations(la.load_registry(), "a"), 1)

    # -- PR153-F1: assign failure / stale STATUS must retain ----------
    def test_pr153_f1a_f1e_assign_fail_comment_reconcile_old_status_retains(self):
        coord = FakeCoord(body=OLD_STATUS, fail_comment=True)
        with self.assertRaises(RuntimeError):
            self.do_assign(coord)
        exps = self.assert_armed()
        self.assertTrue(all(e["assign_phase"] == "expectations_written"
                            for e in exps))
        for poll in range(3):  # F1e: repeated reconcile, idempotent
            result = la.reconcile(OLD_STATUS, now=T0 + 60 * (poll + 1))
            self.assertNotIn("evt-fix", result["cleared"])
            self.assert_armed()
        failed = [r for r in self.audit_records()
                  if r["event"] == "assign_failed_expectation_armed"]
        self.assertEqual(failed[-1]["phase"], "expectations_written")
        self.assertIsNone(failed[-1]["comment_id"])
        self.assert_two_poll_alert()

    def test_pr153_f1b_assign_fail_status_audit_has_comment_id(self):
        coord = FakeCoord(body=OLD_STATUS, fail_status=True)
        with self.assertRaises(RuntimeError):
            self.do_assign(coord)
        exps = self.assert_armed()
        self.assertTrue(all(e["assign_phase"] == "comment_posted"
                            and e["comment_id"] == 999 for e in exps))
        for poll in range(3):
            result = la.reconcile(OLD_STATUS, now=T0 + 60 * (poll + 1))
            self.assertNotIn("evt-fix", result["cleared"])
            self.assert_armed()
        failed = [r for r in self.audit_records()
                  if r["event"] == "assign_failed_expectation_armed"]
        # Retry can find the posted comment instead of duplicating it.
        self.assertEqual(failed[-1]["phase"], "comment_posted")
        self.assertEqual(failed[-1]["comment_id"], 999)
        self.assert_two_poll_alert()

    def test_pr153_f1c_assign_fail_signal_reconcile_active_status_retains(self):
        coord = FakeCoord(body=OLD_STATUS, fail_signal=True)
        with self.assertRaises(RuntimeError):
            self.do_assign(coord)
        exps = self.assert_armed()
        self.assertTrue(all(e["assign_phase"] == "status_updated"
                            for e in exps))
        active = status_body(
            241, "Dev-Platform: state:assigned-fix; assigned:#141; "
                 "event_id:evt-fix; last_trace:2026-12-22T16:00:00+07:00; "
                 "next:claim")
        result = la.reconcile(active, now=T0 + 60)
        self.assertNotIn("evt-fix", result["cleared"])
        self.assert_armed()
        self.assert_two_poll_alert()

    def test_pr153_f1d_stale_body_fetched_before_assign_does_not_clear(self):
        # Hook fetched OLD_STATUS (seq=240) before assign; assign succeeds
        # writing seq=241; hook then reconciles the stale body.
        result = self.do_assign(FakeCoord(body=OLD_STATUS))
        self.assertEqual(result["seq"], 241)
        self.assertEqual(result["phase"], "signal_emitted")
        for poll in range(3):
            rec = la.reconcile(OLD_STATUS, now=T0 + 60 * (poll + 1))
            self.assertNotIn("evt-fix", rec["cleared"])
            self.assert_armed()

    def test_pr153_a4_assign_fail_before_expectations_is_loud_and_audited(self):
        coord = FakeCoord(body=OLD_STATUS, fail_status_body=True)
        with self.assertRaises(RuntimeError):
            self.do_assign(coord)
        self.assertEqual(la.load_registry()["expectations"], [])
        events = [r["event"] for r in self.audit_records()]
        self.assertIn("assign_failed_before_expectations", events)

    def test_pr153_a3_manual_expect_and_legacy_assign_never_auto_clear(self):
        data = la.load_registry()
        la.upsert_expectation(data, event_id="manual-1", role="platform",
                              issue=141, kind="heartbeat", threshold_s=300,
                              source="manual-expect")
        # Legacy assign expectation: no phase/seq recorded (pre-fix copy).
        la.upsert_expectation(data, event_id="legacy-1", role="platform",
                              issue=141, kind="heartbeat", threshold_s=300,
                              source="assign")
        la.save_registry(data)
        fresh_idle = status_body(
            999, "Dev-Platform: state:idle; assigned:none; "
                 "exception:none; next:wait")
        result = la.reconcile(fresh_idle, now=T0 + 3600)
        self.assertEqual(result["cleared"], [])
        self.assertEqual({e["event_id"]
                          for e in la.load_registry()["expectations"]},
                         {"manual-1", "legacy-1"})

    # -- PR153-F3: proven-finished / reconcile-created / complete -----
    def test_pr153_f3a_reconcile_created_clears_once_no_false_alert(self):
        la.reconcile(STATUS_SLICE_B, now=epoch("2026-12-22T14:28:00+07:00"))
        result = la.reconcile(STATUS_DONE,
                              now=epoch("2026-12-22T15:41:00+07:00"))
        self.assertEqual(result["cleared"],
                         ["cg-gem-helper-slice-b-20261222-1426"])
        again = la.reconcile(STATUS_DONE,
                             now=epoch("2026-12-22T15:42:00+07:00"))
        self.assertEqual(again["cleared"], [])
        alerts, _o, _s = watchdog.evaluate(
            la.load_registry()["expectations"], {}, {},
            epoch("2026-12-22T16:00:00+07:00"))
        self.assertEqual(alerts, [])

    def test_pr153_f3b_assign_reached_status_then_terminal_fresh_clears(self):
        self.do_assign(FakeCoord(body=OLD_STATUS))  # writes seq=241
        terminal = status_body(
            242, "Dev-Platform: state:idle-after-done; assigned:none; "
                 "exception:none; next:wait")
        result = la.reconcile(terminal, now=T0 + 900)
        self.assertEqual(result["cleared"], ["evt-fix"])
        self.assertEqual(la.load_registry()["expectations"], [])
        again = la.reconcile(terminal, now=T0 + 960)
        self.assertEqual(again["cleared"], [])

    def test_pr153_f3b_assign_then_role_moved_to_other_event_clears(self):
        self.do_assign(FakeCoord(body=OLD_STATUS))
        moved = status_body(
            242, "Dev-Platform: state:assigned-next; assigned:#141; "
                 "event_id:evt-next; "
                 "last_trace:2026-12-22T16:10:00+07:00; next:claim")
        result = la.reconcile(moved, now=T0 + 900)
        self.assertIn("evt-fix", result["cleared"])
        remaining = {e["event_id"]
                     for e in la.load_registry()["expectations"]}
        self.assertNotIn("evt-fix", remaining)
        self.assertIn("evt-next", remaining)  # F4a autocreate still works

    def test_pr153_f3b2_unknown_or_missing_state_retains_and_alerts(self):
        # QA FAIL round 2: state lạ/thiếu-state không phải bằng chứng
        # kết thúc; retain + alert hai poll (fail toward alerting).
        for line in ("Dev-Platform: state:unknown-thing; next:???",
                     "Dev-Platform: next:???"):
            with self.subTest(line=line):
                self.do_assign(FakeCoord(body=OLD_STATUS))  # writes seq=241
                result = la.reconcile(status_body(242, line), now=T0 + 900)
                self.assertEqual(result["cleared"], [])
                self.assert_armed()
                self.assert_two_poll_alert()
                data = la.load_registry()
                data["expectations"] = []
                # Fresh fixture for the next subTest: the checkpoint
                # from the seq=241 assign must not make the seq=240
                # fixture body a seq regression (A4 fail-closed).
                data.pop("reconcile_checkpoint", None)
                data.pop("role_leases", None)
                data.pop("fencing", None)
                la.save_registry(data)

    def test_pr153_f3c_complete_clears_only_that_event_idempotent(self):
        data = la.load_registry()
        for event_id in ("a", "b"):
            for kind in ("ack", "heartbeat", "done"):
                la.upsert_expectation(data, event_id=event_id, role="qa",
                                      issue=141, kind=kind, threshold_s=60)
        la.save_registry(data)
        self.assertEqual(la.clear_expectations(la.load_registry(), "a"), 3)
        # clear_expectations operates on the dict it is given; persist
        # the way the CLI does, then re-clearing is a no-op.
        data = la.load_registry()
        la.clear_expectations(data, "a")
        la.save_registry(data)
        self.assertEqual(la.clear_expectations(la.load_registry(), "a"), 0)
        self.assertEqual({e["event_id"]
                          for e in la.load_registry()["expectations"]},
                         {"b"})

    # -- PR153-F4: autocreate / lock ----------------------------------
    def test_pr153_f4b_reconcile_skips_while_assign_lock_held(self):
        with la.Locked(blocking=True):
            result = la.reconcile(STATUS_SLICE_B, now=T0)
        self.assertEqual(result["skipped"], "assign_in_flight")
        self.assertEqual(result["created"], [])
        self.assertEqual(result["cleared"], [])
        self.assertEqual(la.load_registry()["expectations"], [])

    # -- PR153-F2: hook fetch / cache / ETag --------------------------
    def _fetch_fixture(self, cache="OLD-CACHE", etag='"old-etag"'):
        cache_file = self.base / "status-body.txt"
        etag_file = self.base / "status-body.etag"
        if cache is not None:
            cache_file.write_text(cache, encoding="utf-8")
        if etag is not None:
            etag_file.write_text(etag, encoding="utf-8")
        return cache_file, etag_file

    def test_pr153_f2a_fetch_errors_skip_reconcile_keep_cache_etag(self):
        for code in (403, 429, 500, 0):
            with self.subTest(http_code=code):
                cache_file, etag_file = self._fetch_fixture()
                with mock.patch.object(la, "reconcile") as rec:
                    payload = la.fetch_status_and_reconcile(
                        "https://example.invalid/issues/15",
                        cache_file, etag_file,
                        fetcher=lambda url, etag, c=code: (c, {}, b"nope"))
                rec.assert_not_called()
                self.assertEqual(payload["skipped"], "fetch_failed")
                self.assertEqual(payload["http_code"], code)
                self.assertEqual(cache_file.read_text(), "OLD-CACHE")
                self.assertEqual(etag_file.read_text(), '"old-etag"')

    def test_pr153_f2b_200_invalid_body_skips_reconcile_keep_cache_etag(self):
        for raw in (b"", b"not-json", b"{}", b'{"body": ""}',
                    b'{"body": null}'):
            with self.subTest(raw=raw):
                cache_file, etag_file = self._fetch_fixture()
                with mock.patch.object(la, "reconcile") as rec:
                    payload = la.fetch_status_and_reconcile(
                        "https://example.invalid/issues/15",
                        cache_file, etag_file,
                        fetcher=lambda url, etag, r=raw: (
                            200, {"ETag": '"new"'}, r))
                rec.assert_not_called()
                self.assertEqual(payload["skipped"], "invalid_200_body")
                self.assertEqual(payload["http_code"], 200)
                self.assertEqual(cache_file.read_text(), "OLD-CACHE")
                self.assertEqual(etag_file.read_text(), '"old-etag"')

    def _seed_reconcile_status_expectation(self, event_id="evt-rec"):
        data = la.load_registry()
        la.upsert_expectation(data, event_id=event_id, role="platform",
                              issue=141, kind="heartbeat", threshold_s=300,
                              source="reconcile-status")
        la.save_registry(data)

    def test_pr153_f2b2_200_garbage_or_truncated_status_skips(self):
        # QA FAIL round 2: .body không phải STATUS (garbage, thiếu seq,
        # thiếu dòng role) không được ghi đè cache/ETag hay reconcile
        # xóa expectation reconcile-status.
        bodies = ("garbage not a status",
                  "updated: 2026-12-22T16:00:00+07:00\n"
                  "Dev-Platform: state:idle; next:wait\n",
                  "agent-status: seq=999 g=0 p=0 t=0 q=0 c=0 l=0\n")
        for body in bodies:
            with self.subTest(body=body[:30]):
                self._seed_reconcile_status_expectation()
                cache_file, etag_file = self._fetch_fixture(
                    cache=OLD_STATUS)
                raw = json.dumps({"body": body}).encode()
                payload = la.fetch_status_and_reconcile(
                    "https://example.invalid/issues/15",
                    cache_file, etag_file,
                    fetcher=lambda url, etag, r=raw: (
                        200, {"ETag": '"new"'}, r))
                self.assertEqual(payload["skipped"], "invalid_200_body")
                self.assertEqual(payload["http_code"], 200)
                self.assertEqual(cache_file.read_text(), OLD_STATUS)
                self.assertEqual(etag_file.read_text(), '"old-etag"')
                self.assertEqual(
                    [e["event_id"]
                     for e in la.load_registry()["expectations"]],
                    ["evt-rec"])

    def test_pr153_f2c2_304_cache_garbage_skips_keep_expectation(self):
        self._seed_reconcile_status_expectation()
        cache_file, etag_file = self._fetch_fixture(
            cache="garbage not a status")
        payload = la.fetch_status_and_reconcile(
            "https://example.invalid/issues/15", cache_file, etag_file,
            fetcher=lambda url, etag: (304, {}, b""))
        self.assertEqual(payload["skipped"], "invalid_cached_status")
        self.assertEqual(payload["http_code"], 304)
        self.assertEqual(cache_file.read_text(), "garbage not a status")
        self.assertEqual(etag_file.read_text(), '"old-etag"')
        self.assertEqual(
            [e["event_id"] for e in la.load_registry()["expectations"]],
            ["evt-rec"])

    def test_pr153_f2c_304_with_cache_reconciles_cache_once(self):
        cache_file, etag_file = self._fetch_fixture(cache=OLD_STATUS)
        with mock.patch.object(
                la, "reconcile",
                return_value={"created": [], "cleared": []}) as rec:
            payload = la.fetch_status_and_reconcile(
                "https://example.invalid/issues/15", cache_file, etag_file,
                fetcher=lambda url, etag: (304, {}, b""))
        rec.assert_called_once()
        self.assertEqual(rec.call_args[0][0], OLD_STATUS)
        self.assertTrue(payload["reconciled"])
        self.assertEqual(payload["http_code"], 304)

    def test_pr153_f2d_304_without_cache_skips_no_crash(self):
        for cache in (None, "", "   \n"):
            with self.subTest(cache=cache):
                cache_file, etag_file = self._fetch_fixture(cache=cache)
                with mock.patch.object(la, "reconcile") as rec:
                    payload = la.fetch_status_and_reconcile(
                        "https://example.invalid/issues/15",
                        cache_file, etag_file,
                        fetcher=lambda url, etag: (304, {}, b""))
                rec.assert_not_called()
                self.assertEqual(payload["skipped"],
                                 "status_body_unavailable")
                self.assertEqual(payload["http_code"], 304)

    def test_pr153_f2e_200_valid_updates_cache_etag_reconciles_once(self):
        cache_file, etag_file = self._fetch_fixture()
        raw = json.dumps({"body": OLD_STATUS}).encode()
        with mock.patch.object(
                la, "reconcile",
                return_value={"created": [], "cleared": []}) as rec:
            payload = la.fetch_status_and_reconcile(
                "https://example.invalid/issues/15", cache_file, etag_file,
                fetcher=lambda url, etag: (200, {"ETag": '"new-etag"'}, raw))
        rec.assert_called_once()
        self.assertEqual(rec.call_args[0][0], OLD_STATUS)
        self.assertEqual(cache_file.read_text(), OLD_STATUS)
        self.assertEqual(etag_file.read_text(), '"new-etag"')
        self.assertTrue(payload["reconciled"])

    def test_pr153_f2_hook_shell_uses_fetch_reconcile_not_stale_cache(self):
        hook = (Path(__file__).resolve().parent
                / "elementals-status-hook-pilot.sh").read_text()
        self.assertIn("fetch-status-reconcile", hook)
        # The old stale-cache path must be gone.
        self.assertNotIn("reconcile-status --status-file", hook)
        # Watchdog still runs after reconcile (fail-open ordering).
        self.assertLess(hook.index("fetch-status-reconcile"),
                        hook.index("watchdog_script="))

    def test_pr153_f2_hook_shell_fixture_watchdog_runs_on_fetch_skip(self):
        # Whole-hook fixture: stub Atom curl + runtime, real
        # lead_automation.py against an unreachable STATUS URL (fetch
        # error -> skipped payload), stub watchdog records it ran.
        root = self.base / "hookfix"
        (root / "bin").mkdir(parents=True)
        (root / "state").mkdir()
        runtime = root / "runtime.sh"
        runtime.write_text(
            'log() { echo "LOG $1 $2" >> "$HOOK_LOG"; }\n'
            'silent() { echo "SILENT $1" >> "$HOOK_LOG"; }\n'
            'wake() { echo "WAKE $1" >> "$HOOK_LOG"; }\n')
        curl_stub = root / "bin" / "curl"
        curl_stub.write_text(
            "#!/usr/bin/env bash\n"
            "out=''; headers=''; prev=''\n"
            "for a in \"$@\"; do\n"
            "  [ \"$prev\" = '-o' ] && out=\"$a\"\n"
            "  [ \"$prev\" = '-D' ] && headers=\"$a\"\n"
            "  prev=\"$a\"\n"
            "done\n"
            "printf '<feed><id>feed</id><title>feed</title><entry><id>entry-1</id>"
            "<title>seq=1 g=0 p=0 t=0 q=0 c=0 l=0</title></entry></feed>'"
            " > \"$out\"\n"
            "printf 'HTTP/2 200\\r\\netag: \"x\"\\r\\n\\r\\n' > \"$headers\"\n"
            "printf '200'\n")
        curl_stub.chmod(0o755)
        here = Path(__file__).resolve().parent
        env = dict(os.environ)
        env.update({
            "PATH": f"{root / 'bin'}:{env['PATH']}",
            "HATCH_HOOK_RUNTIME": str(runtime),
            "HATCH_HOOK_STATE_DIR": str(root / "state"),
            "HATCH_HOOK_DRY_RUN": "0",
            "HOOK_LOG": str(root / "hook.log"),
            "HOME": str(root),
            "LEAD_AUTOMATION_SCRIPT": str(here / "lead_automation.py"),
            "STATUS_ISSUE_URL": "http://127.0.0.1:9/issues/15",
            "LEAD_AUTOMATION_HOME": str(root / "lead-home"),
            "LEAD_AUTOMATION_EXPECTATIONS": str(root / "expectations.json"),
        })
        # Seed a stale cache that must NOT be reconciled on fetch error.
        state_dir = root / "state" / "primary"
        state_dir.mkdir(parents=True)
        (state_dir / "status-body.txt").write_text(OLD_STATUS)
        (state_dir / "status-body.etag").write_text('"old-etag"')
        proc = subprocess.run(
            ["bash", str(here / "elementals-status-hook-pilot.sh")],
            env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        log_text = (root / "hook.log").read_text()
        self.assertIn('"skipped": "fetch_failed"', log_text)
        self.assertIn("watchdog_observed", log_text)
        self.assertEqual((state_dir / "status-body.txt").read_text(),
                         OLD_STATUS)
        self.assertEqual((state_dir / "status-body.etag").read_text(),
                         '"old-etag"')

    # -- IDEM: idempotent assign (incident 17:17-17:20 22/12/2026) ---
    def test_idem1_second_assign_same_work_key_no_writes(self):
        coord = FakeCoord(body=OLD_STATUS)
        first = self.do_assign(coord, event_id="evt-a",
                               work_key="qa-reverdict:pr153:c49c8e3")
        self.assertEqual(first["work_key"], "qa-reverdict:pr153:c49c8e3")
        calls_after_first = list(coord.calls)
        registry_after_first = la.load_registry()
        second = self.do_assign(coord, event_id="evt-b-different",
                                work_key="qa-reverdict:pr153:c49c8e3")
        self.assertTrue(second["duplicate_existing"])
        self.assertEqual(second["event_id"], "evt-a")
        self.assertEqual(second["requested_event_id"], "evt-b-different")
        # No comment/STATUS/signal/token write, no expectation overwrite.
        self.assertEqual(coord.calls, calls_after_first)
        self.assertEqual(la.load_registry(), registry_after_first)
        dup_audit = [r for r in self.audit_records()
                     if r["event"] == "assign_duplicate_existing"]
        self.assertEqual(dup_audit[-1]["existing_event_id"], "evt-a")
        self.assertIn("guard_ms", second["timings_ms"])

    def test_idem1_legacy_caller_derived_key_blocks_duplicate(self):
        # Caller cũ không truyền work-key: key derive role:issue:kind
        # vẫn chặn assign trùng cùng vai/issue/kind dưới event_id khác.
        coord = FakeCoord(body=OLD_STATUS)
        self.do_assign(coord, event_id="evt-a")
        second = self.do_assign(coord, event_id="evt-b")
        self.assertTrue(second["duplicate_existing"])
        self.assertEqual(second["event_id"], "evt-a")
        self.assertEqual(second["work_key"], "platform:315:done")
        self.assertEqual([c[0] for c in coord.calls],
                         ["comment", "status", "signal"])

    def test_idem1_stale_idle_status_does_not_unblock(self):
        # STATUS body cũ (seq=240, idle) fetch trước assign đầu không
        # chứng minh việc đã xong; assign trùng vẫn bị chặn.
        coord = FakeCoord(body=OLD_STATUS)
        self.do_assign(coord, event_id="evt-a", work_key="wk-1")
        second = self.do_assign(coord, event_id="evt-b", work_key="wk-1")
        self.assertTrue(second["duplicate_existing"])

    def test_idem2_status_active_same_work_key_duplicate_existing(self):
        body = ("updated: 2026-12-22T17:18:12+07:00\nmain: 1ba113c\n"
                "open_PRS: 1\nagent-status: seq=259 g=0 p=0 t=0 "
                "q=14359 c=0 l=0\n\n"
                "Dev-Platform: state:idle; assigned:none; next:wait\n"
                "QA: state:assigned-reverdict2-pr153; assigned:#141; "
                "event_id:qa-reverdict2-pr153-20261222-1718; "
                "work_key:qa-reverdict:pr153:c49c8e3; head:c49c8e3; "
                "next:claim-verdict\n"
                "Lead: state:production; last:assign; next:wait\n")
        coord = FakeCoord(body=body)
        result = self.do_assign(
            coord, role="qa", event_id="evt-new", kind="verdict",
            work_key="qa-reverdict:pr153:c49c8e3", head="c49c8e3")
        self.assertTrue(result["duplicate_existing"])
        self.assertEqual(result["event_id"],
                         "qa-reverdict2-pr153-20261222-1718")
        self.assertEqual(result["duplicate_source"], "status")
        self.assertEqual(coord.calls, [])
        self.assertEqual(la.load_registry()["expectations"], [])

    def test_idem2_status_legacy_head_match_duplicate(self):
        # Dòng STATUS cũ chưa có work_key nhưng trùng role+issue+head:
        # caller legacy (key derive) vẫn bị chặn dạng duplicate_existing.
        body = status_body(
            259, "Dev-Platform: state:assigned-fix; assigned:#315; "
                 "event_id:evt-existing; head:c49c8e3ba6e3; next:claim")
        coord = FakeCoord(body=body)
        result = self.do_assign(
            coord, event_id="evt-new",
            head="c49c8e3ba6e353e4264e4f50b4f99d554586c394")
        self.assertTrue(result["duplicate_existing"])
        self.assertEqual(result["event_id"], "evt-existing")
        self.assertEqual(coord.calls, [])
        self.assertEqual(la.load_registry()["expectations"], [])

    def test_idem3_terminal_fresh_different_key_and_same_event_ping(self):
        coord = FakeCoord(body=OLD_STATUS)
        self.do_assign(coord, event_id="evt-a", work_key="wk-1")
        # Work-key khác thật: việc mới/supersede có chủ đích, không chặn.
        other = self.do_assign(coord, event_id="evt-b", work_key="wk-2")
        self.assertNotIn("duplicate_existing", other)
        # Ping/retry cùng event_id: không chặn.
        ping = self.do_assign(coord, event_id="evt-a", work_key="wk-1")
        self.assertNotIn("duplicate_existing", ping)
        # STATUS tươi hơn assign seq + terminal: dùng lại work-key được,
        # expectation cũ cùng work-key bị dọn, chỉ còn assignment mới.
        coord.body = status_body(
            999, "Dev-Platform: state:idle-after-done; assigned:none; "
                 "exception:none; next:wait")
        reuse = self.do_assign(coord, event_id="evt-c", work_key="wk-1")
        self.assertNotIn("duplicate_existing", reuse)
        events = {e["event_id"]
                  for e in la.load_registry()["expectations"]
                  if e.get("work_key") == "wk-1"}
        self.assertEqual(events, {"evt-c"})

    def test_idem3_terminal_fresh_clears_stale_head_expectations(self):
        coord = FakeCoord(body=OLD_STATUS)
        self.do_assign(coord, event_id="evt-a",
                       work_key="qa-reverdict:pr153:c49c8e3",
                       head="c49c8e3ba6e3")
        coord.body = status_body(
            999, "Dev-Platform: state:idle-after-done; assigned:none; "
                 "exception:none; next:wait")
        # Legacy caller, same head, work already proven finished:
        # allowed, and the stale head-matched expectations are dropped.
        reuse = self.do_assign(coord, event_id="evt-b",
                               head="c49c8e3ba6e353e4264e4f50b4f99d554586c394")
        self.assertNotIn("duplicate_existing", reuse)
        events = {e["event_id"]
                  for e in la.load_registry()["expectations"]}
        self.assertEqual(events, {"evt-b"})

    def test_idem4_incident_replay_1717_1720_single_assignment(self):
        # Phát lại sự cố: hai lượt Lead nối tiếp giao QA re-verdict
        # PR #153 exact-head c49c8e3 lúc 17:17:19 và 17:18:07+07
        # 22/12/2026 dưới hai event_id khác nhau. Đúng 1 assignment
        # thắng, 0 comment/STATUS/signal thứ hai -> 0 đường duplicate
        # CLAIM. Lượt thứ ba legacy không work-key nhưng trùng head
        # cũng bị chặn.
        head = "c49c8e3ba6e353e4264e4f50b4f99d554586c394"

        class LiveCoord(FakeCoord):
            def update_status(self, seq, tok, lines, open_pr_count=None):
                super().update_status(seq, tok, lines, open_pr_count)
                self.body = (
                    "updated: 2026-12-22T17:17:19+07:00\nmain: 1ba113c\n"
                    f"open_PRS: 1\nagent-status: seq={seq} g=0 p=0 t=0 "
                    f"q={tok['q']} c=0 l=0\n\n{lines['QA']}\n"
                    "Dev-Platform: state:idle; assigned:none; next:wait\n"
                    "Lead: state:production; last:assign; next:wait\n")
                return "1ba113c"

        coord = LiveCoord(body=status_body(
            258, "Dev-Platform: state:idle; assigned:none; next:wait"))
        first = self.do_assign(
            coord, role="qa", kind="verdict",
            event_id="qa-reverdict2-pr153-c49c8e3-20261222",
            work_key="qa-reverdict:pr153:c49c8e3", head=head,
            status_line="QA: state:assigned-reverdict2-pr153; "
                        "assigned:#141; "
                        "event_id:qa-reverdict2-pr153-c49c8e3-20261222; "
                        "next:claim-verdict")
        self.assertNotIn("duplicate_existing", first)
        # work_key/head được ghi máy đọc được vào STATUS line.
        self.assertIn("work_key:qa-reverdict:pr153:c49c8e3", coord.body)
        self.assertIn(f"head:{head}", coord.body)
        second = self.do_assign(
            coord, role="qa", kind="verdict",
            event_id="qa-reverdict2-pr153-20261222-1718",
            work_key="qa-reverdict:pr153:c49c8e3", head=head)
        self.assertTrue(second["duplicate_existing"])
        self.assertEqual(second["event_id"],
                         "qa-reverdict2-pr153-c49c8e3-20261222")
        third = self.do_assign(
            coord, role="qa", kind="verdict",
            event_id="qa-reverdict2-pr153-legacy-retry", head=head)
        self.assertTrue(third["duplicate_existing"])
        self.assertEqual([c[0] for c in coord.calls],
                         ["comment", "status", "signal"])
        events = {e["event_id"]
                  for e in la.load_registry()["expectations"]}
        self.assertEqual(events, {"qa-reverdict2-pr153-c49c8e3-20261222"})
        self.assertGreaterEqual(second["timings_ms"]["guard_ms"], 0)
        self.assertLess(second["timings_ms"]["guard_ms"], 1000)


    # -- SEM: semantic duplicate guard (PR #232 incident 01:20) ------
    def test_sem1_incident_replay_pr232_different_event_and_work_key(self):
        # Fault-injection replay: hai lượt Lead song song giao
        # Dev-Presentation cập nhật branch PR #232 với event/work_key
        # khác nhau (8073286498 seq1089, 8073292006 seq1090). Lượt hai
        # phải duplicate_existing, 0 comment/STATUS/signal/expectation
        # mới, audit ghi semantic_key + reason.
        coord = FakeCoord(body=OLD_STATUS)
        first = self.do_assign(
            coord, role="presentation", event_id="evt-pr232-a",
            work_key="presentation:pr232-branch-update:v1",
            action="update-branch", target="pr232")
        self.assertNotIn("duplicate_existing", first)
        self.assertEqual(first["semantic_key"],
                         "presentation:315:update-branch:pr232")
        armed = self.armed("evt-pr232-a")
        self.assertTrue(all(
            e["semantic_key"] == "presentation:315:update-branch:pr232"
            and e["action"] == "update-branch" and e["target"] == "pr232"
            for e in armed))
        calls_after_first = list(coord.calls)
        registry_after_first = la.load_registry()
        second = self.do_assign(
            coord, role="presentation", event_id="evt-pr232-b",
            work_key="presentation:other-key:v9",
            action="branch_update", target="PR #232")
        self.assertTrue(second["duplicate_existing"])
        self.assertEqual(second["event_id"], "evt-pr232-a")
        self.assertEqual(second["duplicate_source"], "registry-semantic")
        self.assertEqual(second["reason"], "same_semantic_target")
        self.assertEqual(coord.calls, calls_after_first)
        self.assertEqual(la.load_registry(), registry_after_first)
        dup_audit = [r for r in self.audit_records()
                     if r["event"] == "assign_duplicate_existing"]
        self.assertEqual(dup_audit[-1]["semantic_key"],
                         "presentation:315:update-branch:pr232")
        self.assertEqual(dup_audit[-1]["reason"], "same_semantic_target")
        self.assertLess(second["timings_ms"]["guard_ms"], 1000)

    def test_sem2_status_semantic_duplicate_without_registry(self):
        # Registry mất/rỗng nhưng STATUS còn sem:: vẫn chặn trùng ngữ
        # nghĩa dù work_key khác hẳn.
        body = status_body(
            1115, "Dev-Presentation: state:assigned; assigned:#315; "
                  "event_id:evt-pr232-a; "
                  "work_key:presentation:pr232-branch-update:v1; "
                  "sem:presentation:315:update-branch:pr232; next:claim")
        coord = FakeCoord(body=body)
        result = self.do_assign(
            coord, role="presentation", event_id="evt-pr232-b",
            work_key="presentation:other-key:v9",
            action="update-branch", target="pull/232")
        self.assertTrue(result["duplicate_existing"])
        self.assertEqual(result["duplicate_source"], "status-semantic")
        self.assertEqual(coord.calls, [])
        self.assertEqual(la.load_registry()["expectations"], [])

    def test_sem2_negative_cases_not_blocked(self):
        coord = FakeCoord(body=OLD_STATUS)
        self.do_assign(coord, role="presentation", event_id="evt-a",
                       work_key="wk-a", action="update-branch",
                       target="pr232")
        # Ping cùng event_id: không chặn.
        ping = self.do_assign(coord, role="presentation",
                              event_id="evt-a", work_key="wk-a",
                              action="update-branch", target="pr232")
        self.assertNotIn("duplicate_existing", ping)
        # Target khác thật: không chặn.
        other_target = self.do_assign(
            coord, role="presentation", event_id="evt-b",
            work_key="wk-b", action="update-branch", target="pr233")
        self.assertNotIn("duplicate_existing", other_target)
        # Action khác trên cùng target: không chặn.
        other_action = self.do_assign(
            coord, role="presentation", event_id="evt-c",
            work_key="wk-c", action="verdict", target="pr232")
        self.assertNotIn("duplicate_existing", other_action)
        # Supersede tường minh: qua được, expectation cũ cùng semantic
        # bị dọn, audit ghi supersede.
        supersede = self.do_assign(
            coord, role="presentation", event_id="evt-d",
            work_key="wk-d", action="update-branch", target="pr232",
            supersede=True)
        self.assertNotIn("duplicate_existing", supersede)
        events = {e["event_id"]
                  for e in la.load_registry()["expectations"]
                  if e.get("semantic_key")
                  == "presentation:315:update-branch:pr232"}
        self.assertEqual(events, {"evt-d"})
        cleared = [r for r in self.audit_records()
                   if r["event"] == "assign_cleared_stale_work_key"]
        self.assertTrue(cleared[-1]["supersede"])
        # Reuse sau terminal-fresh: STATUS tươi hơn + idle thì dùng
        # lại semantic target được, expectation cũ bị dọn.
        coord.body = status_body(
            9999, "Dev-Presentation: state:idle-after-done; "
                  "assigned:none; exception:none; next:wait")
        reuse = self.do_assign(
            coord, role="presentation", event_id="evt-e",
            work_key="wk-e", action="update-branch", target="pr232")
        self.assertNotIn("duplicate_existing", reuse)
        events = {e["event_id"]
                  for e in la.load_registry()["expectations"]
                  if e.get("semantic_key")
                  == "presentation:315:update-branch:pr232"}
        self.assertEqual(events, {"evt-e"})

    def test_sem3_corrupt_registry_and_bad_inputs_fail_closed(self):
        # Registry hỏng + STATUS hợp lệ: fail-closed, audit reason,
        # 0 write, file registry nguyên vẹn.
        for corrupt in ("{corrupt json", '{"expectations": {}}',
                        '{"expectations": [{"event_id": "x"}]}',
                        '["not-a-dict"]'):
            with self.subTest(corrupt=corrupt[:24]):
                la.EXPECTATIONS.write_text(corrupt, encoding="utf-8")
                coord = FakeCoord(body=OLD_STATUS)
                with self.assertRaises(ValueError):
                    self.do_assign(coord, event_id="evt-blind",
                                   work_key="wk-blind",
                                   action="update-branch", target="pr232")
                self.assertEqual(coord.calls, [])
                self.assertEqual(
                    la.EXPECTATIONS.read_text(encoding="utf-8"), corrupt)
                fails = [r for r in self.audit_records()
                         if r["event"]
                         == "assign_failed_before_expectations"]
                self.assertTrue(fails[-1]["reason"].startswith("registry_"))
        la.EXPECTATIONS.unlink()
        # Action/target dạng injection: raise trước mọi write.
        for kw in ({"action": "update;sem:evil", "target": "pr232"},
                   {"action": "update-branch", "target": "pr232;evil"},
                   {"action": "update-branch",
                    "target": "pr232\nQA: state:idle"},
                   {"action": "update-branch", "target": "head:xyz"}):
            with self.subTest(kw=str(kw)[:40]):
                coord = FakeCoord(body=OLD_STATUS)
                with self.assertRaises(ValueError):
                    self.do_assign(coord, event_id="evt-inject",
                                   work_key="wk-inject", **kw)
                self.assertEqual(coord.calls, [])
                self.assertEqual(la.load_registry()["expectations"], [])

    def test_sem4_normalization_and_head_prefix(self):
        # Chuẩn hoá: PR spellings, file path ./, head viết tắt vs đầy đủ.
        self.assertEqual(la.normalize_target("PR #232"), "pr232")
        self.assertEqual(la.normalize_target("pull/232"), "pr232")
        self.assertEqual(la.normalize_target("./tools//x.py/"),
                         "tools/x.py")
        self.assertEqual(la.normalize_action("Branch_Update"),
                         "update-branch")
        coord = FakeCoord(body=OLD_STATUS)
        self.do_assign(coord, event_id="evt-head-a", work_key="wk-h1",
                       action="fix", head="c49c8e3ba6e353e4264e4f50b4f99d554586c394")
        # Explicit work_key khác nhưng cùng head target (viết tắt):
        # trước SEM đây là supersede ngầm, nay duplicate_existing.
        second = self.do_assign(coord, event_id="evt-head-b",
                                work_key="wk-h2", action="fix",
                                target="head:c49c8e3")
        self.assertTrue(second["duplicate_existing"])
        self.assertEqual(second["event_id"], "evt-head-a")

    # -- QA FAIL round 1 PR #156: blind assign / head injection -------
    def test_qafail1_garbage_or_truncated_status_assign_fails_loud(self):
        # STATUS body rác/cụt + registry rỗng: guard không còn nguồn
        # sự thật nào; assign phải fail loud + audit trước mọi
        # expectation/write, 0 comment/STATUS/signal.
        bodies = ("garbage not a status",
                  "updated: 2026-12-22T18:00:00+07:00\nmain: abc\n",
                  "agent-status: seq=999 g=0 p=0 t=0 q=0 c=0 l=0\n",
                  "Dev-Platform: state:idle; assigned:none\n", "")
        for body in bodies:
            with self.subTest(body=body[:30]):
                coord = FakeCoord(body=body)
                with self.assertRaises(ValueError):
                    self.do_assign(coord, event_id="evt-blind",
                                   work_key="wk-blind")
                self.assertEqual(coord.calls, [])
                self.assertEqual(la.load_registry()["expectations"], [])
                fails = [r for r in self.audit_records()
                         if r["event"] == "assign_failed_before_expectations"
                         and r.get("reason") == "body_not_valid_status"]
                self.assertTrue(fails)

    def test_qafail1_garbage_status_corrupt_registry_untouched(self):
        # Registry hỏng đồng thời STATUS cụt: không ghi đè registry,
        # không write nào; file registry nguyên vẹn từng byte.
        la.EXPECTATIONS.write_text("{corrupt json", encoding="utf-8")
        coord = FakeCoord(body="garbage not a status")
        with self.assertRaises(ValueError):
            self.do_assign(coord, event_id="evt-blind2", work_key="wk-2")
        self.assertEqual(coord.calls, [])
        self.assertEqual(la.EXPECTATIONS.read_text(encoding="utf-8"),
                         "{corrupt json")

    def test_qafail1_invalid_head_rejected_before_any_write(self):
        # Head inject STATUS line / ngắn / không hex: raise như invalid
        # work_key, trước mọi write, kể cả khi work_key explicit.
        bad_heads = ("1de4aea; work_key:evil",
                     "1de4aea\nQA: state:idle; assigned:none",
                     "1", "abc12", "zzzzzzz", "1de4aea;head:evil",
                     "g" * 41, "1de4ae a")
        for head in bad_heads:
            with self.subTest(head=head):
                coord = FakeCoord(body=OLD_STATUS)
                with self.assertRaises(ValueError):
                    self.do_assign(coord, event_id="evt-head",
                                   work_key="wk-head", head=head)
                self.assertEqual(coord.calls, [])
                self.assertEqual(la.load_registry()["expectations"], [])
        # Head hợp lệ 7..40 hex vẫn đi qua bình thường.
        coord = FakeCoord(body=OLD_STATUS)
        ok = self.do_assign(coord, event_id="evt-head-ok",
                            work_key="wk-head-ok", head="1de4aea")
        self.assertNotIn("duplicate_existing", ok)
        self.assertEqual([c[0] for c in coord.calls],
                         ["comment", "status", "signal"])

    def test_qafail1_status_lines_missing_role_line_rejected(self):
        # Residual: status_lines thiếu dòng của role thì work_key/head
        # không append được vào STATUS (mất IDEM-2 khi registry mất);
        # enforce label trước mọi write.
        coord = FakeCoord(body=OLD_STATUS)
        with self.assertRaises(ValueError):
            la.assign(role="platform", issue=la.CANONICAL_INBOX_ISSUE, event_id="evt-nolabel",
                      kind="done", threshold_s=600, ack_threshold_s=60,
                      comment_body="work",
                      status_lines={"Lead": "Lead: state:production"},
                      open_pr_count=0, coord=coord, work_key="wk-nolabel")
        self.assertEqual(coord.calls, [])
        self.assertEqual(la.load_registry()["expectations"], [])
        with self.assertRaises(ValueError):
            la.assign(role="platform", issue=la.CANONICAL_INBOX_ISSUE, event_id="evt-nolabel2",
                      kind="done", threshold_s=600, ack_threshold_s=60,
                      comment_body="work",
                      status_lines={"Dev-Platform": "x", "Lead": "y"},
                      open_pr_count=0, coord=coord, work_key="wk-nolabel2")
        self.assertEqual(coord.calls, [])
        self.assertEqual(la.load_registry()["expectations"], [])


    # -- REC-1..REC-4: reconcile stale-STATUS guard (18:22:55) -------
    def _seed_incident_182255(self, *, with_checkpoint=True):
        """Assignment seq=271 armed (ack/heartbeat/done); QA completed."""
        data = la.load_registry()
        for kind in ("ack", "heartbeat", "done"):
            la.upsert_expectation(
                data, event_id="presentation-fix-pr157-af3-20261222-1823",
                role="presentation", issue=la.CANONICAL_INBOX_ISSUE, kind=kind, threshold_s=600,
                source="assign", assign_phase="signal_emitted",
                assign_status_seq=271)
        if with_checkpoint:
            data["reconcile_checkpoint"] = {
                "max_status_seq": 271,
                "completed_events": {"qa-verdict-pr157-20261222-1815": 271}}
        la.save_registry(data)
        return la.EXPECTATIONS.read_bytes()

    @staticmethod
    def _incident_stale_body(seq=270):
        # The 18:22:55 stale body: presentation assignment absent/idle,
        # already-completed QA event still shown active.
        return (
            f"updated: 2026-12-22T18:22:55+07:00\nmain: 9bd6b1d\n"
            f"open_PRS: 1\nagent-status: seq={seq} g=0 p=0 t=0 q=157 "
            f"c=0 l=0\n\n"
            "Dev-Presentation: state:idle; assigned:none; exception:none; "
            "next:wait\n"
            "QA: state:assigned; assigned:#141; "
            "event_id:qa-verdict-pr157-20261222-1815; next:verdict\n"
            "Lead: state:production; last:x; next:wait\n")

    def test_rec1_rec2_stale_seq270_reconcile_noop_incident_replay(self):
        for with_checkpoint in (True, False):  # checkpoint + legacy derive
            with self.subTest(with_checkpoint=with_checkpoint):
                before = self._seed_incident_182255(
                    with_checkpoint=with_checkpoint)
                result = la.reconcile(self._incident_stale_body(270),
                                      now=T0)
                self.assertEqual(result["skipped"], "stale_status_seq")
                self.assertEqual(result["created"], [])
                self.assertEqual(result["cleared"], [])
                self.assertEqual(result["known_max_status_seq"], 271)
                # Registry byte-for-byte untouched; all 3 expectations
                # of the seq=271 assignment intact, QA not recreated.
                self.assertEqual(la.EXPECTATIONS.read_bytes(), before)
                exps = la.load_registry()["expectations"]
                self.assertEqual(
                    {e["kind"] for e in exps
                     if e["event_id"].startswith("presentation-fix")},
                    {"ack", "heartbeat", "done"})
                self.assertEqual(
                    [e for e in exps if e["event_id"].startswith("qa-")],
                    [])
                self.assertIn("reconcile_stale_status_skipped",
                              [r["event"] for r in self.audit_records()])

    def test_rec1_completed_event_never_recreated_by_reconcile(self):
        self._seed_incident_182255()
        # Even a fresher body showing the completed QA event active
        # must not recreate it; only explicit assign/expect re-arms.
        result = la.reconcile(self._incident_stale_body(272), now=T0)
        self.assertEqual(result["created"], [])
        self.assertEqual(
            [e for e in la.load_registry()["expectations"]
             if e["event_id"].startswith("qa-")], [])

    def test_rec1_stale_200_fetch_keeps_cache_etag_expectations(self):
        self._seed_incident_182255()
        cache_file, etag_file = self._fetch_fixture(
            cache=self._incident_stale_body(271), etag='"e271"')
        raw = json.dumps({"body": self._incident_stale_body(270)}).encode()
        payload = la.fetch_status_and_reconcile(
            "https://example.invalid/issues/15", cache_file, etag_file,
            fetcher=lambda url, etag: (200, {"ETag": '"e270"'}, raw))
        self.assertEqual(payload["skipped"], "stale_status_seq")
        self.assertEqual(cache_file.read_text(),
                         self._incident_stale_body(271))
        self.assertEqual(etag_file.read_text(), '"e271"')
        self.assertEqual(len(la.load_registry()["expectations"]), 3)

    def test_rec3_fresh_seq_creates_clears_then_tombstones(self):
        active = status_body(
            272, "Dev-Platform: state:assigned; assigned:#141; "
                 "event_id:evt-rec3; last_trace:2026-12-22T16:00:00+07:00; "
                 "next:claim")
        result = la.reconcile(active, now=T0)
        self.assertEqual(result["created"], ["evt-rec3"])
        idle = status_body(
            273, "Dev-Platform: state:idle; assigned:none; "
                 "exception:none; next:wait")
        result = la.reconcile(idle, now=T0 + 60)
        self.assertEqual(result["cleared"], ["evt-rec3"])
        self.assertEqual(la.load_registry()["expectations"], [])
        checkpoint = la.load_registry()["reconcile_checkpoint"]
        self.assertEqual(checkpoint["max_status_seq"], 273)
        self.assertIn("evt-rec3", checkpoint["completed_events"])
        # Stale replay of the active body: no-op, nothing recreated.
        result = la.reconcile(active, now=T0 + 120)
        self.assertEqual(result["skipped"], "stale_status_seq")
        self.assertEqual(la.load_registry()["expectations"], [])
        # Explicit assign under the same event_id re-arms it.
        coord = FakeCoord(body=status_body(
            274, "Dev-Platform: state:assigned; assigned:#141; "
                 "event_id:evt-rec3; next:claim"))
        self.do_assign(coord, event_id="evt-rec3")
        self.assert_armed("evt-rec3")
        self.assertNotIn(
            "evt-rec3",
            la.load_registry()["reconcile_checkpoint"]["completed_events"])

    def test_rec4_checkpoint_persists_restart_legacy_and_corrupt(self):
        # Legacy registry: no checkpoint key at all.
        data = {"version": 1, "expectations": []}
        la.upsert_expectation(
            data, event_id="evt-legacy", role="platform", issue=la.CANONICAL_INBOX_ISSUE,
            kind="ack", threshold_s=60, source="assign",
            assign_phase="signal_emitted", assign_status_seq=249)
        la.save_registry(data)
        idle250 = status_body(
            250, "Dev-Platform: state:idle; assigned:none; "
                 "exception:none; next:wait")
        la.reconcile(idle250, now=T0)
        # Checkpoint persisted in the registry file (survives restart:
        # a fresh load_registry() is all a restarted hook would see).
        on_disk = json.loads(la.EXPECTATIONS.read_text())
        self.assertEqual(
            on_disk["reconcile_checkpoint"]["max_status_seq"], 250)
        stale = status_body(
            249, "Dev-Platform: state:assigned; assigned:#141; "
                 "event_id:evt-other; next:claim")
        result = la.reconcile(stale, now=T0 + 60)
        self.assertEqual(result["skipped"], "stale_status_seq")
        self.assertEqual(result["created"], [])
        # Corrupt checkpoint shape: derive from expectations, still guard.
        data = la.load_registry()
        la.upsert_expectation(
            data, event_id="evt-legacy2", role="platform", issue=la.CANONICAL_INBOX_ISSUE,
            kind="ack", threshold_s=60, source="assign",
            assign_phase="signal_emitted", assign_status_seq=250)
        data["reconcile_checkpoint"] = "garbage"
        la.save_registry(data)
        before = la.EXPECTATIONS.read_bytes()
        result = la.reconcile(stale, now=T0 + 120)
        self.assertEqual(result["skipped"], "stale_status_seq")
        self.assertEqual(la.EXPECTATIONS.read_bytes(), before)

    def test_rec4_complete_tombstones_only_full_complete(self):
        data = la.load_registry()
        for kind in ("ack", "done"):
            la.upsert_expectation(data, event_id="evt-done", role="qa",
                                  issue=141, kind=kind, threshold_s=60,
                                  source="assign",
                                  assign_status_seq=260)
        la.save_registry(data)
        self.assertEqual(la.complete_event("evt-done", "ack"), 1)
        self.assertNotIn(
            "evt-done",
            la._checkpoint(la.load_registry())["completed_events"])
        self.assertEqual(la.complete_event("evt-done"), 1)
        active = (
            "updated: 2026-12-22T16:00:00+07:00\nmain: e12884e\n"
            "open_PRS: 0\nagent-status: seq=261 g=0 p=0 t=0 q=141 c=0 "
            "l=0\n\nQA: state:assigned; assigned:#141; "
            "event_id:evt-done; next:verdict\n"
            "Lead: state:production; last:x; next:wait\n")
        result = la.reconcile(active, now=T0)
        self.assertEqual(result["created"], [])
        self.assertEqual(la.load_registry()["expectations"], [])

    # -- overhead + docs (F5 / Hao speed criterion) -------------------
    def test_assign_reports_measured_overhead_timings(self):
        result = self.do_assign(FakeCoord(body=OLD_STATUS))
        timings = result["timings_ms"]
        for key in ("guard_ms", "expectations_ms", "comment_ms",
                    "status_ms", "signal_ms", "total_ms"):
            self.assertIn(key, timings)
            self.assertGreaterEqual(timings[key], 0)
        signal_audit = [r for r in self.audit_records()
                        if r["event"] == "signal_emitted"][-1]
        self.assertEqual(signal_audit["timings_ms"], timings)

    def test_pr153_f5_readme_documents_retention_and_hook_skip(self):
        readme = (Path(__file__).resolve().parent
                  / "README.md").read_text()
        for phrase in ("never auto-clear", "manual-expect",
                       "fetch-status-reconcile", "stale cache",
                       "304", "timings_ms", "stale-STATUS guard",
                       "reconcile_checkpoint", "tombstone", "REC-1"):
            self.assertIn(phrase, readme)



    # -- SR-1..SR-3: stale reconcile seq352/353 vs assign seq354 ----
    def test_sr1_lagging_checkpoint_cannot_delete_seq354(self):
        # Replay 02:02-02:12+07 23/12/2026: checkpoint lagged at
        # seq=352, QA assigned seq=353, platform assigned seq=354;
        # stale seq=352/353 reconcile deleted expectations and
        # recreated the DONE presentation event.
        data = la.load_registry()
        for kind in ("ack", "heartbeat", "done"):
            la.upsert_expectation(
                data, event_id="platform-fix-stale-reconcile-20261223-0210",
                role="platform", issue=la.CANONICAL_INBOX_ISSUE, kind=kind, threshold_s=600,
                source="assign", assign_phase="signal_emitted",
                assign_status_seq=354)
        data["reconcile_checkpoint"] = {
            "max_status_seq": 352,
            "completed_events": {"presentation-add-a7-20261223-0150": 353}}
        la.save_registry(data)
        before = la.EXPECTATIONS.read_bytes()
        for seq in (352, 353):
            body = (
                f"updated: 2026-12-23T02:02:32+07:00\nmain: de6be91\n"
                f"open_PRS: 0\nagent-status: seq={seq} g=0 p=0 t=0 "
                f"q=0 c=0 l=0\n\n"
                "Dev-Presentation: state:working; assigned:#141; "
                "event_id:presentation-add-a7-20261223-0150; next:done\n"
                "Dev-Platform: state:idle; assigned:none; "
                "exception:none; next:wait\n"
                "Lead: state:production; last:x; next:wait\n")
            result = la.reconcile(body, now=T0)
            self.assertEqual(result["skipped"], "stale_status_seq")
            self.assertEqual(result["known_max_status_seq"], 354)
            self.assertEqual(result["created"], [])
            self.assertEqual(result["cleared"], [])
        self.assertEqual(la.EXPECTATIONS.read_bytes(), before)
        # Fresh seq=355 still reconciles: DONE event not recreated,
        # platform assign expectations retained while active.
        fresh = status_body(
            355, "Dev-Platform: state:working; assigned:#141; "
                 "event_id:platform-fix-stale-reconcile-20261223-0210; "
                 "next:done")
        result = la.reconcile(fresh, now=T0 + 60)
        self.assertEqual(result["created"], [])
        self.assertEqual(result["cleared"], [])
        self.assertEqual(len(self.armed(
            "platform-fix-stale-reconcile-20261223-0210")), 3)

    def test_sr2_amendment_after_claim_or_done_no_ack_rearm(self):
        coord = FakeCoord(body=OLD_STATUS)
        self.do_assign(coord, event_id="evt-amend")
        ack_before = [e for e in self.armed("evt-amend")
                      if e["kind"] == "ack"][0]
        # Amendment reusing event_id; STATUS proves CLAIM/working.
        working = status_body(
            241, "Dev-Platform: state:working; assigned:#141; "
                 "event_id:evt-amend; next:checkpoint")
        result = self.do_assign(FakeCoord(body=working),
                                event_id="evt-amend")
        self.assertFalse(result["ack_rearmed"])
        self.assertEqual(result["amendment_trace_state"], "working")
        ack_after = [e for e in self.armed("evt-amend")
                     if e["kind"] == "ack"][0]
        self.assertEqual(ack_after["last_trace_epoch"],
                         ack_before["last_trace_epoch"])
        # DONE: amendment re-arms nothing, tombstone kept.
        la.complete_event("evt-amend")
        self.assertEqual(self.armed("evt-amend"), [])
        done = status_body(
            242, "Dev-Platform: state:done; assigned:#141; "
                 "event_id:evt-amend; next:wait")
        result = self.do_assign(FakeCoord(body=done),
                                event_id="evt-amend")
        self.assertFalse(result["ack_rearmed"])
        self.assertEqual(self.armed("evt-amend"), [])
        self.assertIn(
            "evt-amend",
            la.load_registry()["reconcile_checkpoint"]["completed_events"])


class RoleBusyLeasePingFenceTests(unittest.TestCase):
    """PR #255 G1-G3 + fencing F1-F8 (Issue #259)."""

    setUp = LeadAutomationTest.setUp
    tearDown = LeadAutomationTest.tearDown
    do_assign = LeadAutomationTest.do_assign
    armed = LeadAutomationTest.armed

    def test_role_busy_zero_write_and_supersede(self):
        act = [{"role": "platform", "event_id": "e1", "state": "working"}]
        r = la.role_busy_gate(act, "platform", "e2")
        self.assertFalse(r["ok"]); self.assertEqual(r["writes"], 0)
        self.assertTrue(
            la.role_busy_gate(act, "platform", "e2", supersede=True)["ok"])
        self.assertTrue(la.role_busy_gate(act, "qa", "e2")["ok"])

    def test_ping_cooldown(self):
        self.assertFalse(la.ping_gate(1000, 1017)["ok"])
        self.assertEqual(la.ping_gate(1000, 1017)["writes"], 0)
        self.assertTrue(la.ping_gate(1000, 1180)["ok"])
        self.assertFalse(la.ping_gate(None, 100, cooldown_s=60)["ok"])

    def test_g1_surrogate_control_event_id_never_role_free(self):
        for bad in ("e\ud800x", "e\udfff", "e\x01x", "e\x7fx",
                    "e\u00e9x", "e x", "", " e1", "-e1", "e" * 129):
            r = la.role_busy_gate([], "platform", bad)
            self.assertFalse(r["ok"], repr(bad))
            self.assertEqual(r["writes"], 0)
            act = [{"role": "platform", "event_id": bad,
                    "state": "working"}]
            r = la.role_busy_gate(act, "platform", "e2")
            self.assertFalse(r["ok"], repr(bad))
            self.assertEqual(r["reason"], "corrupt_expectation")

    def test_g2_huge_int_ping_gate_never_raises(self):
        import math
        for args in ((10 ** 400, 1000), (0, 10 ** 400),
                     (0, 1000, 10 ** 400), (-(10 ** 400), 1000),
                     (True, 1000), (math.nan, 1000), (math.inf, 1000),
                     (2000, 1000), (-1, 1000)):
            r = la.ping_gate(*args)
            self.assertFalse(r["ok"], args)
            self.assertEqual(r["writes"], 0)
        r = la.ping_gate(1000, 1179)
        self.assertEqual(r["retry_after_s"], 1)

    def test_corrupt_expectation_variants_fail_closed(self):
        for bad in ([{}],
                    [{"role": "platform", "event_id": "e1"}],
                    [{"role": "platform", "event_id": "e1",
                      "state": "Working"}],
                    [{"role": "platform", "event_id": "e1",
                      "state": "bogus"}],
                    [{"role": 123, "event_id": "e1", "state": "working"}],
                    [{"role": ["platform"], "event_id": "e1",
                      "state": "working"}],
                    [{"role": "platform", "event_id": "e1",
                      "state": "working", "fence": True}],
                    [{"role": "platform", "event_id": "e1",
                      "state": "working", "fence": 10 ** 400}]):
            r = la.role_busy_gate(bad, "platform", "e2")
            self.assertFalse(r["ok"], bad); self.assertEqual(r["writes"], 0)
        done = [{"role": "platform", "event_id": "e1", "state": "done"}]
        self.assertTrue(la.role_busy_gate(done, "platform", "e2")["ok"])
        for bad_sup in ("false", "true", 1, 0, None, []):
            act = [{"role": "platform", "event_id": "e1",
                    "state": "working"}]
            r = la.role_busy_gate(act, "platform", "e2",
                                  supersede=bad_sup)
            self.assertFalse(r["ok"]); self.assertEqual(r["writes"], 0)

    def test_assign_role_busy_and_duplicate_ping_zero_github_write(self):
        coord = FakeCoord(body=OLD_STATUS)
        first = self.do_assign(coord, event_id="evt-a", work_key="wk-a")
        self.assertEqual(first["fence"], 1)
        calls = list(coord.calls)
        busy = self.do_assign(coord, event_id="evt-b", work_key="wk-b")
        self.assertTrue(busy["role_busy"])
        self.assertEqual(busy["existing_event_id"], "evt-a")
        self.assertEqual(busy["writes"], 0)
        self.assertEqual(coord.calls, calls)
        ping = self.do_assign(coord, event_id="evt-a", work_key="wk-a")
        self.assertTrue(ping["ping_cooldown"])
        self.assertEqual(ping["writes"], 0)
        self.assertEqual(coord.calls, calls)
        # Explicit supersede bumps fence before the GitHub write.
        sup = self.do_assign(coord, event_id="evt-b", work_key="wk-b",
                             supersede=True)
        self.assertEqual(sup["fence"], 2)
        self.assertTrue(all(e["fence"] == 2 for e in self.armed("evt-b")))

    def test_fence_takeover_stale_complete_and_merge_gate(self):
        coord = FakeCoord(body=OLD_STATUS)
        self.do_assign(coord, event_id="evt-a", work_key="wk-x",
                       head="abc1234")
        sup = self.do_assign(coord, event_id="evt-b", work_key="wk-x",
                             head="def5678", supersede=True)
        self.assertEqual(sup["fence"], 2)
        key = sup["assignment_key"]
        data = la.load_registry()
        # Stale / missing / future / malformed / wrong head reject.
        for fence, head, reason in (
                (1, "def5678", "stale_fence"),
                (None, "def5678", "missing_fence"),
                (3, "def5678", "future_fence"),
                (True, "def5678", "malformed_fence"),
                (10 ** 400, "def5678", "malformed_fence"),
                (2, "abc1234", "wrong_head")):
            r = la.fence_check(data, assignment_key=key,
                               event_id="evt-b", fence=fence, head=head)
            self.assertFalse(r["ok"], (fence, head))
            self.assertEqual(r["reason"], reason)
        self.assertTrue(la.merge_fence_gate(
            data, assignment_key=key, event_id="evt-b", fence=2,
            head="def5678")["ok"])
        self.assertFalse(la.merge_fence_gate(
            data, assignment_key=key, event_id="evt-b", fence=None,
            head="def5678")["ok"])
        # Old-generation worker wakes up: stale DONE clears nothing.
        with self.assertRaises(ValueError):
            la.complete_event("evt-a", fence=1, assignment_key=key)
        self.assertTrue(self.armed("evt-b"))
        with self.assertRaises(ValueError):
            la.complete_event("evt-b", assignment_key=key)
        self.assertTrue(self.armed("evt-b"))
        # Current generation completes; duplicate terminal rejects;
        # fencing record persists across reload (restart).
        self.assertEqual(la.complete_event(
            "evt-b", fence=2, assignment_key=key, head="def5678"), 3)
        with self.assertRaises(ValueError):
            la.complete_event("evt-b", fence=2, assignment_key=key)
        rec = la.load_registry()["fencing"]["assignments"][key]
        self.assertEqual(rec["generation"], 2)
        self.assertEqual(rec["state"], "completed")

    def test_reconcile_never_resets_bumped_fence(self):
        coord = FakeCoord(body=OLD_STATUS)
        self.do_assign(coord, event_id="evt-a", work_key="wk-y")
        self.do_assign(coord, event_id="evt-b", work_key="wk-y",
                       supersede=True)
        data = la.load_registry()
        la.clear_expectations(data, "evt-b")
        la.save_registry(data)
        body = status_body(
            999, "Dev-Platform: state:working; assigned:#141; "
                 "event_id:evt-b; work_key:wk-y; fence:2; next:claim")
        result = la.reconcile(body, now=T0)
        self.assertEqual(result["created"], ["evt-b"])
        self.assertEqual(self.armed("evt-b")[0]["fence"], 2)

    def test_two_process_atomic_lease_and_ping(self):
        script = (
            "import json,sys;"
            "sys.path.insert(0,sys.argv[1]);"
            "import lead_automation as la;"
            "from pathlib import Path;"
            "base=Path(sys.argv[2]);"
            "la.BASE=base;la.EXPECTATIONS=base/'expectations.json';"
            "la.AUDIT=base/'audit.jsonl';la.LOCK=base/'lead.lock';"
            "fn=getattr(la,sys.argv[3]);"
            "kw=json.loads(sys.argv[4]);"
            "print(json.dumps(fn(**kw)))")
        here = str(Path(__file__).resolve().parent)

        def spawn(fn, kw):
            return subprocess.Popen(
                [sys.executable, "-c", script, here, str(self.base),
                 fn, json.dumps(kw)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True)

        procs = [spawn("atomic_claim_role_lease",
                       {"role": "platform", "event_id": f"evt-{i}",
                        "assignment_key": "wk-race", "now": T0})
                 for i in (1, 2)]
        results = [json.loads(p.communicate(timeout=30)[0])
                   for p in procs]
        self.assertEqual(sorted(r["ok"] for r in results), [False, True])
        loser = [r for r in results if not r["ok"]][0]
        self.assertEqual(loser["reason"], "role_busy")
        self.assertEqual(loser["writes"], 0)
        winner = la.load_registry()["role_leases"]["platform"]["event_id"]
        procs = [spawn("atomic_ping_role_lease",
                       {"role": "platform", "event_id": winner,
                        "now": T0 + 1000}) for _ in range(2)]
        results = [json.loads(p.communicate(timeout=30)[0])
                   for p in procs]
        self.assertEqual(sorted(r["ok"] for r in results), [False, True])
        self.assertEqual(
            [r for r in results if not r["ok"]][0]["reason"],
            "ping_cooldown")

    def test_atomic_claim_invalid_arguments_zero_write(self):
        # QA FAIL PR #255 exact-head 13f952a (G1 residual): the
        # atomic lease path must validate role/event_id/head before
        # any mutation/persist, with and without an existing lease.
        import copy
        bad_roles = ("bogus", "", ["platform"], {"r": 1}, True,
                     None, 123, b"platform")
        bad_events = ("", " ", " e1", "e 1", "e\x01x", "e\x7fx",
                      "e\ud800x", "e\u00e9x", "-e1", "e" * 129,
                      ["e1"], {"e": 1}, True, None, 123)
        bad_heads = ("", "abc12", "zzzzzzz", "abc123g", "abc 123",
                     "a" * 41, ["abc1234"], {"h": 1}, True, 123,
                     10 ** 400)
        variants = (
            [{"role": r} for r in bad_roles]
            + [{"event_id": e} for e in bad_events]
            + [{"head": h} for h in bad_heads]
            + [{"supersede": "true"}, {"assignment_key": "wk x"},
               {"assignment_key": ["wk"]}])
        for existing in (False, True):
            for override in variants:
                data = {}
                if existing:
                    ok = la.claim_role_lease(
                        data, role="platform", event_id="evt-live",
                        assignment_key="wk-live", head="abc1234",
                        now=T0)
                    self.assertTrue(ok["ok"], ok)
                before = copy.deepcopy(data)
                before_bytes = json.dumps(data, sort_keys=True)
                kw = {"role": "platform", "event_id": "evt-new",
                      "assignment_key": "wk-new", "head": "def5678",
                      "now": T0}
                kw.update(override)
                r = la.claim_role_lease(data, **kw)
                self.assertFalse(r["ok"], (existing, override, r))
                self.assertEqual(r["reason"], "invalid_input",
                                 (existing, override, r))
                self.assertEqual(r["writes"], 0)
                self.assertEqual(data, before, (existing, override))
                self.assertEqual(json.dumps(data, sort_keys=True),
                                 before_bytes, (existing, override))
        # Valid exact/prefix/None heads still claim; role_free only
        # for fully valid arguments.
        for head in (None, "abc1234", "ABC1234",
                     "a" * 40):
            data = {}
            r = la.claim_role_lease(
                data, role="qa", event_id="evt-ok",
                assignment_key="wk-ok", head=head, now=T0)
            self.assertTrue(r["ok"], (head, r))
            self.assertEqual(r["writes"], 1)
        # Atomic wrapper: invalid values and missing/unknown kwargs
        # reject invalid_input zero-write, registry file untouched.
        seed = {"expectations": []}
        la.save_registry(seed)
        before_bytes = la.EXPECTATIONS.read_bytes()
        for kw in ({"role": ["platform"], "event_id": "evt-x",
                    "assignment_key": "wk-x", "now": T0},
                   {"role": "platform", "event_id": "e\x01x",
                    "assignment_key": "wk-x", "now": T0},
                   {"role": "platform", "event_id": "evt-x",
                    "assignment_key": "wk-x", "head": "nope!",
                    "now": T0},
                   {"role": "platform", "event_id": "evt-x"},
                   {"role": "platform", "event_id": "evt-x",
                    "assignment_key": "wk-x", "bogus": 1}):
            r = la.atomic_claim_role_lease(**kw)
            self.assertFalse(r["ok"], kw)
            self.assertEqual(r["reason"], "invalid_input", kw)
            self.assertEqual(r["writes"], 0)
            self.assertEqual(la.EXPECTATIONS.read_bytes(),
                             before_bytes, kw)

    def test_merge_gate_record_head_null_rejects(self):
        # QA FAIL PR #255 exact-head 13f952a (F7 residual): an
        # issued record with head null/missing must not pass the
        # merge gate on fence+event alone.
        for rec in ({"generation": 1, "event_id": "evt-a",
                     "head": None},
                    {"generation": 1, "event_id": "evt-a"},
                    {"generation": 2, "event_id": "evt-a",
                     "head": None}):
            data = {"fencing": {"assignments": {"wk-h": rec}}}
            r = la.merge_fence_gate(
                data, assignment_key="wk-h", event_id="evt-a",
                fence=rec["generation"], head="abc1234")
            self.assertFalse(r["ok"], rec)
            self.assertEqual(r["reason"], "missing_record_head", rec)
            self.assertEqual(r["writes"], 0)
            r = la.fence_check(
                data, assignment_key="wk-h", event_id="evt-a",
                fence=rec["generation"], head="abc1234")
            self.assertFalse(r["ok"], rec)
            self.assertEqual(r["reason"], "missing_record_head", rec)
        # Issued record with head: exact and prefix match pass,
        # wrong head / stale / future / wrong event still reject.
        data = {"fencing": {"assignments": {"wk-h": {
            "generation": 2, "event_id": "evt-a",
            "head": "abc1234def5678"}}}}
        for head in ("abc1234def5678", "abc1234",
                     "abc1234def5678" + "0" * 24):
            self.assertTrue(la.merge_fence_gate(
                data, assignment_key="wk-h", event_id="evt-a",
                fence=2, head=head)["ok"], head)
        for fence, event_id, head, reason in (
                (2, "evt-a", "def5678", "wrong_head"),
                (1, "evt-a", "abc1234", "stale_fence"),
                (3, "evt-a", "abc1234", "future_fence"),
                (2, "evt-b", "abc1234", "wrong_event")):
            r = la.merge_fence_gate(
                data, assignment_key="wk-h", event_id=event_id,
                fence=fence, head=head)
            self.assertFalse(r["ok"], (fence, event_id, head))
            self.assertEqual(r["reason"], reason)
            self.assertEqual(r["writes"], 0)


    def test_corrupt_fencing_record_fail_closed(self):
        # QA FAIL PR #255 exact-head 60c7b8e (F1): a corrupt
        # fencing record must reject corrupt_fencing writes: 0 with
        # the registry unchanged -- never reset generation to 1,
        # never bump/overwrite the corrupt record.
        import copy
        good = {"generation": 5, "event_id": "evt-old",
                "head": "abc1234"}
        variants = [
            None, "junk", 123, ["generation"], True,
            {**good, "generation": "7"},
            {**good, "generation": True},
            {**good, "generation": 10 ** 400},
            {**good, "generation": 0},
            {**good, "generation": 5.0},
            {k: v for k, v in good.items() if k != "generation"},
            {**good, "event_id": "e\x01x"},
            {**good, "event_id": "e\ud800x"},
            {**good, "event_id": ""},
            {**good, "event_id": 123},
            {**good, "head": "nope!"},
            {**good, "head": 123},
            {**good, "head": ["abc1234"]},
            {**good, "bogus": 1},
            {**good, "updated_at_epoch": "soon"},
            {**good, "updated_at_epoch": 10 ** 400},
            {**good, "state": "working"},
        ]
        for rec in variants:
            data = {"expectations": [],
                    "fencing": {"assignments": {"wk-x": rec}}}
            before = copy.deepcopy(data)
            r = la.claim_role_lease(
                data, role="qa", event_id="evt-x",
                assignment_key="wk-x", head="abc1234", now=T0)
            self.assertFalse(r["ok"], rec)
            self.assertEqual(r["reason"], "corrupt_fencing", rec)
            self.assertEqual(r["writes"], 0, rec)
            self.assertEqual(data, before, rec)
            # Atomic wrapper: registry file byte-for-byte unchanged.
            # (A lone-surrogate event_id cannot be persisted by
            # save_registry's ensure_ascii=False dump at all; the
            # direct-path assertion above covers that variant.)
            try:
                la.save_registry(copy.deepcopy(data))
            except UnicodeEncodeError:
                continue
            before_bytes = la.EXPECTATIONS.read_bytes()
            r = la.atomic_claim_role_lease(
                role="qa", event_id="evt-x", assignment_key="wk-x",
                head="abc1234", now=T0)
            self.assertFalse(r["ok"], rec)
            self.assertEqual(r["reason"], "corrupt_fencing", rec)
            self.assertEqual(r["writes"], 0, rec)
            self.assertEqual(la.EXPECTATIONS.read_bytes(),
                             before_bytes, rec)
        # Valid records still work: same event does not churn,
        # new event bumps, completed record re-claims with a bump.
        data = {"fencing": {"assignments": {"wk-x": {
            "generation": 5, "event_id": "evt-x",
            "head": "abc1234", "updated_at_epoch": T0}}}}
        r = la.claim_role_lease(
            data, role="qa", event_id="evt-x",
            assignment_key="wk-x", head="abc1234", now=T0)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["fence"], 5)
        data = {"fencing": {"assignments": {"wk-x": {
            "generation": 5, "event_id": "evt-old",
            "head": "abc1234", "state": "completed",
            "updated_at_epoch": T0}}}}
        r = la.claim_role_lease(
            data, role="qa", event_id="evt-x",
            assignment_key="wk-x", head="abc1234", now=T0)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["fence"], 6)

    def test_present_null_fencing_corrupt_every_entrypoint(self):
        # Residual PR #255 (head 58d35ab): a present null fencing
        # record/container is corrupt_fencing writes: 0 at every
        # entrypoint -- never absent, never generation reset to 1.
        # Absence remains the only legacy path.
        import copy
        containers = [
            {"fencing": None}, {"fencing": "junk"}, {"fencing": 123},
            {"fencing": []}, {"fencing": True}, {"fencing": {}},
            {"fencing": {"assignments": None}},
            {"fencing": {"assignments": "junk"}},
            {"fencing": {"assignments": [], }},
            {"fencing": {"assignments": {}, "bogus": 1}},
            {"fencing": {"bogus": {}}},
        ]
        records = [None, "junk", 123, [], True, 5.0]
        variants = containers + [
            {"fencing": {"assignments": {"wk-x": rec}}}
            for rec in records]
        for variant in variants:
            data = {"expectations": [], **copy.deepcopy(variant)}
            before = copy.deepcopy(data)
            r = la.claim_role_lease(
                data, role="qa", event_id="evt-x",
                assignment_key="wk-x", head="abc1234", now=T0)
            self.assertFalse(r["ok"], variant)
            self.assertEqual(r["reason"], "corrupt_fencing", variant)
            self.assertEqual(r["writes"], 0, variant)
            self.assertEqual(data, before, variant)
            for gate in (la.fence_check, la.merge_fence_gate):
                r = gate(data, assignment_key="wk-x",
                         event_id="evt-x", fence=1, head="abc1234")
                self.assertFalse(r["ok"], (gate, variant))
                self.assertEqual(r["reason"], "corrupt_fencing",
                                 (gate, variant))
                self.assertEqual(r["writes"], 0, (gate, variant))
            # Atomic wrapper + complete: registry file unchanged,
            # complete clears nothing.
            seeded = {"expectations": [{
                "event_id": "evt-x", "kind": "done",
                "assignment_key": "wk-x"}], **copy.deepcopy(variant)}
            la.save_registry(copy.deepcopy(seeded))
            before_bytes = la.EXPECTATIONS.read_bytes()
            r = la.atomic_claim_role_lease(
                role="qa", event_id="evt-x", assignment_key="wk-x",
                head="abc1234", now=T0)
            self.assertFalse(r["ok"], variant)
            self.assertEqual(r["reason"], "corrupt_fencing", variant)
            self.assertEqual(r["writes"], 0, variant)
            self.assertEqual(la.EXPECTATIONS.read_bytes(),
                             before_bytes, variant)
            with self.assertRaises(ValueError):
                la.complete_event("evt-x", fence=1,
                                  assignment_key="wk-x",
                                  head="abc1234")
            self.assertEqual(la.EXPECTATIONS.read_bytes(),
                             before_bytes, variant)
            self.assertTrue(self.armed("evt-x"), variant)
        # Present-null lease container/record: corrupt_lease.
        for variant in ({"role_leases": None},
                        {"role_leases": "junk"},
                        {"role_leases": {"qa": None}},
                        {"role_leases": {"qa": "junk"}}):
            data = copy.deepcopy(variant)
            before = copy.deepcopy(data)
            r = la.claim_role_lease(
                data, role="qa", event_id="evt-x",
                assignment_key="wk-x", head="abc1234", now=T0)
            self.assertFalse(r["ok"], variant)
            self.assertEqual(r["reason"], "corrupt_lease", variant)
            self.assertEqual(r["writes"], 0, variant)
            self.assertEqual(data, before, variant)
        # Absent fencing/lease stays the legacy generation-1 path;
        # merge gate still requires an issued record.
        data = {}
        r = la.claim_role_lease(
            data, role="qa", event_id="evt-x",
            assignment_key="wk-x", head="abc1234", now=T0)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["fence"], 1)
        self.assertTrue(la.fence_check(
            {}, assignment_key="wk-x", event_id="evt-x")["ok"])
        r = la.merge_fence_gate(
            {}, assignment_key="wk-x", event_id="evt-x", fence=1,
            head="abc1234")
        self.assertEqual(r["reason"], "unissued_fence")
        # Reconcile never recreates an expectation at generation 1
        # over a present-null fencing record.
        la.save_registry({
            "expectations": [],
            "fencing": {"assignments": {"wk-y": None}}})
        body = status_body(
            999, "Dev-Platform: state:working; assigned:#141; "
                 "event_id:evt-b; work_key:wk-y; next:claim")
        result = la.reconcile(body, now=T0)
        self.assertEqual(result["created"], [])
        self.assertEqual(self.armed("evt-b"), [])

    def test_atomic_ping_kwargs_invalid_input(self):
        # QA FAIL PR #255 exact-head 60c7b8e (F2): missing/unknown
        # kwargs reject invalid_input writes: 0, never TypeError,
        # registry file untouched.
        la.save_registry({"expectations": []})
        before_bytes = la.EXPECTATIONS.read_bytes()
        for kw in ({}, {"role": "qa"}, {"event_id": "evt-x"},
                   {"role": "qa", "event_id": "evt-x", "bogus": 1},
                   {"role": "qa", "event_id": "evt-x",
                    "assignment_key": "wk-x"}):
            r = la.atomic_ping_role_lease(**kw)
            self.assertFalse(r["ok"], kw)
            self.assertEqual(r["reason"], "invalid_input", kw)
            self.assertEqual(r["writes"], 0, kw)
            self.assertEqual(la.EXPECTATIONS.read_bytes(),
                             before_bytes, kw)
        # Well-formed kwargs still reach the ping gate.
        r = la.atomic_ping_role_lease(
            role="qa", event_id="evt-x", now=T0)
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["reason"], "no_lease", r)
        self.assertEqual(r["writes"], 0, r)

    def test_preflight_common_input_boundary(self):
        cases = [
            (b'{"a":1,"a":2}', "duplicate_key"),
            (b'{"a":"\\ud800"}', "control_or_surrogate"),
            (b'{"a":"x\\u0001y"}', "control_or_surrogate"),
            (b'{"a":' + b'9' * 400 + b'}', "huge_int"),
            (b'{"a":NaN}', "non_finite"),
            (b'{"a":Infinity}', "non_finite"),
            (b'[' * 40 + b']' * 40, "deep_nesting"),
            (b'{"a":"../secret"}', "path_traversal"),
            (b'{"a":"x/../../y"}', "path_traversal"),
            (b'not json', "invalid_json"),
            (b'\xff\xfe{}', "invalid_utf8"),
            (b'', "invalid_json"),
            (b'{"a":{"b":1,"b":2}}', "duplicate_key"),
            (b'{"a":"x\\u007fy"}', "control_or_surrogate"),
            (b'{"a":"x\\u0085y"}', "control_or_surrogate"),
            (b'{"a":"x\\u009fy"}', "control_or_surrogate"),
            (b'{"\\u0085":1}', "control_or_surrogate"),
            (b'{"a":1e999}', "non_finite"),
            (b'{"a":-Infinity}', "non_finite"),
            (b'{"a":9223372036854775808}', "huge_int"),
            (b'{"a":-9223372036854775808}', "huge_int"),
            (b'{"a":"./secret"}', "path_traversal"),
            (b'{"a":"x/./y"}', "path_traversal"),
            (b'{"a":"x/."}', "path_traversal"),
            (b'{"a":"."}', "path_traversal"),
            (b'{"a":"..\\\\secret"}', "path_traversal"),
        ]
        for raw, reason in cases:
            r = la.preflight_json_bytes(raw)
            self.assertFalse(r["ok"], raw)
            self.assertEqual(r["reason"], reason, raw)
            self.assertEqual(r["writes"], 0)
        r = la.preflight_json_bytes(b'{"a":1,"b":2}',
                                    allowed_fields=["a"])
        self.assertEqual(r["reason"], "unknown_field")
        r = la.preflight_json_bytes(b'[1,2]', allowed_fields=["a"])
        self.assertEqual(r["reason"], "wrong_type")
        self.assertTrue(la.preflight_json_bytes(
            b'{"a":[1,2.5,"x",true,null]}',
            allowed_fields=["a"])["ok"])
        # Boundary values pass; one past the boundary rejects.
        self.assertTrue(la.preflight_json_bytes(
            b'{"a":9223372036854775807}')["ok"])
        self.assertTrue(la.preflight_json_bytes(
            b'{"a":"docs/agents/x.md"}')["ok"])
        exact = b'{"a":"' + b'x' * 65528 + b'"}'
        self.assertEqual(len(exact), 65536)
        self.assertTrue(la.preflight_json_bytes(exact)["ok"])
        r = la.preflight_json_bytes(exact + b' ')
        self.assertFalse(r["ok"]); self.assertEqual(r["writes"], 0)
        self.assertTrue(la.preflight_json_bytes(
            b'[' * 33 + b']' * 33)["ok"])
        r = la.preflight_json_bytes(b'[' * 34 + b']' * 34)
        self.assertEqual(r["reason"], "deep_nesting")
        # Wrong-typed parameters reject, never raise.
        for kw in ({"allowed_fields": "a"},
                   {"allowed_fields": 123},
                   {"allowed_fields": [["a"]]},
                   {"allowed_fields": [123]},
                   {"max_bytes": "65536"}, {"max_bytes": True},
                   {"max_bytes": -1}, {"max_depth": 1.5},
                   {"max_depth": None}, {"max_depth": -1}):
            r = la.preflight_json_bytes(b'{"a":1}', **kw)
            self.assertFalse(r["ok"], kw)
            self.assertEqual(r["reason"], "invalid_input", kw)
            self.assertEqual(r["writes"], 0, kw)
        for raw in ("{\"a\":1}", None, 123, ["x"]):
            r = la.preflight_json_bytes(raw)
            self.assertFalse(r["ok"], raw)
            self.assertEqual(r["writes"], 0, raw)


class TokenPreservationTest(unittest.TestCase):
    """Incident 27/12/2026 seq1754-1756: assigning one role zeroed
    another active role's token (q=27654 -> q=0) because assign passed
    only {key: token} and the coordinator defaults missing keys to 0.
    A1-A5 fault-injection through the real assign() path."""

    setUp = LeadAutomationTest.setUp
    tearDown = LeadAutomationTest.tearDown
    do_assign = LeadAutomationTest.do_assign
    armed = LeadAutomationTest.armed

    class LiveCoord(FakeCoord):
        """Coordinator double that rewrites STATUS from the token map
        it is handed, exactly like the deployed coordinator: missing
        keys would become 0, so preservation is observable."""

        def update_status(self, seq, tok, lines, open_pr_count=None):
            super().update_status(seq, tok, lines, open_pr_count)
            role_lines = "\n".join(
                v for v in lines.values() if isinstance(v, str))
            self.body = (
                "updated: 2026-12-27T10:25:07+07:00\nmain: 406c5a8\n"
                f"open_PRS: 1\n{la.format_agent_status_line(seq, tok)}"
                f"\n\n{role_lines}\n")
            return "406c5a8"

    def body_with_tokens(self, seq=1754, g=0, p=0, t=0, q=27654, c=0,
                         l=0):
        return ("updated: 2026-12-27T10:19:15+07:00\nmain: 406c5a8\n"
                f"open_PRS: 1\nagent-status: seq={seq} g={g} p={p} "
                f"t={t} q={q} c={c} l={l}\n\n"
                "QA: state:assigned; assigned:#259; "
                "event_id:qa-verdict-pr262-pr264-20261227-1020; "
                "next:claim\n"
                "Dev-Gameplay: state:idle; assigned:none; next:wait\n"
                "Lead: state:production; last:x; next:wait\n")

    def test_a1_assign_preserves_other_active_token(self):
        coord = self.LiveCoord(body=self.body_with_tokens())
        result = self.do_assign(
            coord, role="gameplay", event_id="evt-gameplay-sync",
            status_line="Dev-Gameplay: state:assigned; assigned:#259; "
                        "event_id:evt-gameplay-sync; next:claim")
        status_call = [c for c in coord.calls if c[0] == "status"][0]
        signal_call = [c for c in coord.calls if c[0] == "signal"][0]
        # A5: both writes carry the same preserved full map.
        self.assertEqual(status_call[2], signal_call[2])
        self.assertEqual(status_call[2]["q"], 27654)
        self.assertNotEqual(status_call[2]["g"], 0)
        self.assertNotEqual(status_call[2]["g"], 27654)
        self.assertEqual(status_call[1], 1755)
        self.assertEqual(result["tokens"], status_call[2])
        st = la.parse_status(coord.body)
        self.assertEqual(st["tokens"]["q"], 27654)
        self.assertEqual(st["seq"], 1755)

    def test_a1_consecutive_assigns_keep_both_tokens(self):
        coord = self.LiveCoord(body=self.body_with_tokens(q=0))
        r1 = self.do_assign(coord, role="qa", event_id="evt-qa-1",
                            kind="verdict",
                            status_line="QA: state:assigned; "
                                        "assigned:#259; "
                                        "event_id:evt-qa-1; next:claim")
        r2 = self.do_assign(
            coord, role="gameplay", event_id="evt-gp-1",
            status_line="Dev-Gameplay: state:assigned; assigned:#259; "
                        "event_id:evt-gp-1; next:claim")
        self.assertLess(r1["seq"], r2["seq"])
        self.assertEqual(r2["tokens"]["q"], r1["token"])
        self.assertEqual(r2["tokens"]["g"], r2["token"])
        self.assertNotEqual(r1["token"], r2["token"])

    def test_a2_ping_preserves_other_active_token(self):
        coord = self.LiveCoord(body=self.body_with_tokens())
        first = self.do_assign(
            coord, role="gameplay", event_id="evt-gp-ping",
            status_line="Dev-Gameplay: state:assigned; assigned:#259; "
                        "event_id:evt-gp-ping; next:claim")
        la.now_epoch = lambda: T0 + 181  # past ping cooldown
        ping = self.do_assign(
            coord, role="gameplay", event_id="evt-gp-ping",
            status_line="Dev-Gameplay: state:assigned; assigned:#259; "
                        "event_id:evt-gp-ping; next:claim")
        self.assertEqual(ping["tokens"]["q"], 27654)
        self.assertEqual(ping["fence"], first["fence"])
        self.assertGreater(ping["seq"], first["seq"])

    def test_a3_complete_isolation_and_wrong_fence(self):
        coord = self.LiveCoord(body=self.body_with_tokens(q=0))
        self.do_assign(coord, role="qa", event_id="evt-qa-done",
                       kind="verdict",
                       status_line="QA: state:assigned; assigned:#259; "
                                   "event_id:evt-qa-done; next:claim")
        self.do_assign(coord, role="gameplay", event_id="evt-gp-live",
                       status_line="Dev-Gameplay: state:assigned; "
                                   "assigned:#259; "
                                   "event_id:evt-gp-live; next:claim")
        calls_before = list(coord.calls)
        with self.assertRaises(ValueError):
            la.complete_event("evt-qa-done", fence=99)
        self.assertTrue(self.armed("evt-qa-done"))
        self.assertTrue(self.armed("evt-gp-live"))
        la.complete_event("evt-qa-done", fence=1)
        self.assertEqual(self.armed("evt-qa-done"), [])
        self.assertTrue(self.armed("evt-gp-live"))
        # Complete writes no STATUS/signal: it cannot zero tokens.
        self.assertEqual(coord.calls, calls_before)

    def test_a4_malformed_status_fails_closed_no_writes(self):
        bad_bodies = [
            self.body_with_tokens().replace(" l=0", ""),       # missing l
            self.body_with_tokens().replace("q=27654", "q=-1"),
            self.body_with_tokens().replace("q=27654", "q=abc"),
            self.body_with_tokens().replace(
                "agent-status: seq=1754 g=0 p=0 t=0 q=27654 c=0 l=0",
                "agent-status: seq=1754"),
        ]
        for body in bad_bodies:
            with self.subTest(body=body.splitlines()[3]):
                coord = self.LiveCoord(body=body)
                with self.assertRaises(ValueError):
                    self.do_assign(
                        coord, role="gameplay", event_id="evt-bad",
                        status_line="Dev-Gameplay: state:assigned; "
                                    "assigned:#259; event_id:evt-bad; "
                                    "next:claim")
                self.assertEqual(coord.calls, [])
                self.assertEqual(self.armed("evt-bad"), [])

    def test_a4_preserved_token_map_rejects_bool_and_negative(self):
        st = {"seq": 10, "tokens": {"g": 0, "p": 0, "t": 0, "q": 5,
                                    "c": 0, "l": 0}}
        self.assertEqual(
            la.preserved_token_map(st, "gameplay", 7)["q"], 5)
        for bad in (True, -1, "7", 0, None):
            with self.assertRaises(ValueError):
                la.preserved_token_map(st, "gameplay", bad)
        st_bool = {"seq": 10, "tokens": dict(st["tokens"], q=True)}
        with self.assertRaises(ValueError):
            la.preserved_token_map(st_bool, "gameplay", 7)

    def test_flex_token_f_parse_and_preserve(self):
        # Flex (Issue #259): f= between c= and l=; Content c unchanged;
        # legacy body without f= parses f=0; assign Flex preserves c
        # and assign Content preserves f (no cross-role overwrite).
        body = ("updated: 2026-12-27T13:00:00+07:00\n"
                "agent-status: seq=1900 g=1 p=2 t=3 q=4 c=55 f=77 l=0\n"
                "Flex: state:assigned; assigned:#259; "
                "event_id:flex-evt; fence:1\n"
                "Character/Content: state:assigned; assigned:#259; "
                "event_id:content-evt; fence:1\n")
        st = la.parse_status(body)
        self.assertEqual(st["tokens"]["f"], 77)
        self.assertEqual(st["tokens"]["c"], 55)
        self.assertIn("flex", st["roles"])
        legacy = la.parse_status(body.replace(" f=77", ""))
        self.assertEqual(legacy["tokens"]["f"], 0)
        self.assertEqual(legacy["tokens"]["c"], 55)
        out = la.preserved_token_map(st, "flex", 99)
        self.assertEqual((out["f"], out["c"]), (99, 55))
        out = la.preserved_token_map(st, "content", 66)
        self.assertEqual((out["f"], out["c"]), (77, 66))
        legacy_map = {"seq": 10, "tokens": {"g": 0, "p": 0, "t": 0,
                                             "q": 5, "c": 55, "l": 0}}
        out = la.preserved_token_map(legacy_map, "flex", 99)
        self.assertEqual((out["f"], out["c"], out["q"]), (99, 55, 5))
        with self.assertRaises(ValueError):
            la.preserved_token_map(
                {"seq": 10, "tokens": dict(legacy_map["tokens"], f=True)},
                "flex", 99)

    def test_a4_seq_regression_fails_closed_no_writes(self):
        data = la.load_registry()
        data["reconcile_checkpoint"] = {"max_status_seq": 1800,
                                        "completed_events": {}}
        la.save_registry(data)
        coord = self.LiveCoord(body=self.body_with_tokens(seq=1754))
        with self.assertRaises(ValueError):
            self.do_assign(coord, role="gameplay", event_id="evt-stale",
                           status_line="Dev-Gameplay: state:assigned; "
                                       "assigned:#259; "
                                       "event_id:evt-stale; next:claim")
        self.assertEqual(coord.calls, [])
        self.assertEqual(self.armed("evt-stale"), [])


    # -- SEQ315: seq regression recovery + canonical inbox -----------
    def _seed_reserved_gap(self, phase="expectations_written",
                           seq=2248, tombstone=None):
        data = la.load_registry()
        for kind in ("ack", "heartbeat", "done"):
            la.upsert_expectation(
                data, event_id="evt-locked-inbox", role="qa", issue=259,
                kind=kind, threshold_s=60, source="assign",
                assign_phase=phase, assign_status_seq=seq)
        data["reconcile_checkpoint"] = {
            "max_status_seq": seq,
            "completed_events": tombstone or {}}
        la.save_registry(data)

    def test_seq315_legacy_locked_inbox_refused_before_reservation(self):
        for legacy in (141, 259, True, 0, -1, "315"):
            with self.subTest(issue=legacy):
                coord = self.LiveCoord(body=self.body_with_tokens(seq=2247))
                with self.assertRaises(ValueError):
                    self.do_assign(
                        coord, role="gameplay", issue=legacy,
                        event_id="evt-legacy",
                        status_line="Dev-Gameplay: state:assigned; "
                                    "assigned:#315; "
                                    "event_id:evt-legacy; next:claim")
                self.assertEqual(coord.calls, [])
                self.assertEqual(self.armed("evt-legacy"), [])
                checkpoint = la._checkpoint(la.load_registry())
                self.assertNotEqual(checkpoint["max_status_seq"], 2248)
        audits = [json.loads(line) for line in
                  la.AUDIT.read_text().splitlines()
                  if json.loads(line).get("reason")
                  == "legacy_locked_inbox"]
        self.assertEqual(len(audits), 6)
        self.assertTrue(all(
            r["canonical_inbox_issue"] == 315 for r in audits))

    def test_seq315_reserved_gap_2248_recovers_at_2249(self):
        # Incident replay: STATUS 2247, checkpoint 2248 reserved by an
        # assign that died at the comment step; a different event must
        # recover at 2249, never write <=2248, failed event stays armed.
        self._seed_reserved_gap()
        coord = self.LiveCoord(body=self.body_with_tokens(seq=2247))
        result = self.do_assign(
            coord, role="gameplay", event_id="evt-recovery",
            status_line="Dev-Gameplay: state:assigned; assigned:#315; "
                        "event_id:evt-recovery; next:claim")
        self.assertEqual(result["seq"], 2249)
        self.assertEqual(
            [c for c in coord.calls if c[0] == "status"][0][1], 2249)
        self.assertTrue(self.armed("evt-locked-inbox"))
        self.assertTrue(self.armed("evt-recovery"))
        audits = [json.loads(line) for line in
                  la.AUDIT.read_text().splitlines()
                  if json.loads(line)["event"]
                  == "assign_seq_regression_recovered"]
        self.assertEqual(len(audits), 1)
        self.assertEqual(audits[0]["alert"]["dedupe_key"],
                         "status_seq_regression:2247:2248")

    def test_seq315_published_or_unproven_gap_still_fails_closed(self):
        cases = [
            # STATUS actually published at 2248: body 2247 is stale.
            dict(phase="signal_emitted"),
            dict(phase="status_updated"),
            # Reservation at a different seq than the checkpoint.
            dict(seq=2249),
        ]
        for kw in cases:
            with self.subTest(**kw):
                self._seed_reserved_gap(**kw)
                coord = self.LiveCoord(
                    body=self.body_with_tokens(seq=2247))
                with self.assertRaises(ValueError):
                    self.do_assign(
                        coord, role="gameplay", event_id="evt-blocked",
                        status_line="Dev-Gameplay: state:assigned; "
                                    "assigned:#315; "
                                    "event_id:evt-blocked; next:claim")
                self.assertEqual(coord.calls, [])
                self.assertEqual(self.armed("evt-blocked"), [])
                data = la.load_registry()
                data["expectations"] = []
                data.pop("reconcile_checkpoint", None)
                data.pop("role_leases", None)
                data.pop("fencing", None)
                la.save_registry(data)

    def test_seq315_duplicate_seq_and_stale_reconcile_alert_dedupe(self):
        self._seed_reserved_gap()
        body = self.body_with_tokens(seq=2247)
        first = la.reconcile(body, now=T0)
        second = la.reconcile(body, now=T0 + 60)
        for result in (first, second):
            self.assertEqual(result["skipped"], "stale_status_seq")
            self.assertEqual(result["alert"]["dedupe_key"],
                             "status_seq_regression:2247:2248")
        # Expectations untouched by the stale reconcile (no silence:
        # alert payload present, armed expectations retained).
        self.assertTrue(self.armed("evt-locked-inbox"))
        # Equal seq is not a regression: reconciles normally.
        equal = la.reconcile(self.body_with_tokens(seq=2248), now=T0)
        self.assertNotEqual(equal.get("skipped"), "stale_status_seq")

    def test_seq315_comment_failure_then_recovery_not_deadlock(self):
        # Full fault injection: assign to canonical inbox dies at the
        # comment step (locked-inbox class failure), reserving 2248;
        # the next assign for another role/event recovers at 2249.
        coord = self.LiveCoord(body=self.body_with_tokens(seq=2247))
        coord.fail_comment = True
        with self.assertRaises(RuntimeError):
            self.do_assign(
                coord, role="qa", event_id="evt-comment-boom",
                kind="verdict",
                status_line="QA: state:assigned; assigned:#315; "
                            "event_id:evt-comment-boom; next:claim")
        self.assertTrue(self.armed("evt-comment-boom"))
        coord.fail_comment = False
        result = self.do_assign(
            coord, role="gameplay", event_id="evt-after-boom",
            status_line="Dev-Gameplay: state:assigned; assigned:#315; "
                        "event_id:evt-after-boom; next:claim")
        self.assertEqual(result["seq"], 2249)
        self.assertTrue(self.armed("evt-comment-boom"))


    def test_seq315_tombstone_at_checkpoint_not_publication_proof(self):
        # complete_event tombstones at checkpoint max whatever STATUS
        # published; with reserved proof present recovery must proceed
        # (28/12/2026 13:30 assign Flex still refused).
        self._seed_reserved_gap(tombstone={"evt-done": 2248})
        diag = la.seq_regression_diagnostic(
            la.load_registry(), 2247, 2248)
        self.assertTrue(diag["recoverable"], diag)
        self.assertEqual(diag["tombstone_seqs"], [2248])
        self.assertEqual(diag["recovered_seq"], 2249)
        coord = self.LiveCoord(body=self.body_with_tokens(seq=2247))
        result = self.do_assign(
            coord, role="gameplay", event_id="evt-after-tombstone",
            status_line="Dev-Gameplay: state:assigned; assigned:#315; "
                        "event_id:evt-after-tombstone; next:claim")
        self.assertEqual(result["seq"], 2249)

    def test_seq315_multi_seq_reserved_gap_recovers_flex_token_f(self):
        # Successive comment-step failures reserve 2248 and 2249;
        # Flex assign on #315 recovers at 2250 and emits token f,
        # next assign lands 2251.
        self._seed_reserved_gap(seq=2248)
        data = la.load_registry()
        la.upsert_expectation(
            data, event_id="evt-locked-2", role="qa", issue=315,
            kind="done", threshold_s=60, source="assign",
            assign_phase="comment_posted", assign_status_seq=2249)
        data["reconcile_checkpoint"] = {
            "max_status_seq": 2249, "completed_events": {}}
        la.save_registry(data)
        body = self.body_with_tokens(seq=2247).replace(
            " c=0 l=0", " c=0 f=0 l=0")
        coord = self.LiveCoord(body=body)
        result = self.do_assign(
            coord, role="flex", event_id="flex-canary-20261228-1152",
            status_line="Flex: state:assigned; assigned:#315; "
                        "event_id:flex-canary-20261228-1152; next:claim")
        self.assertEqual(result["seq"], 2250)
        self.assertGreater(result["tokens"]["f"], 0)
        # Deployed coordinator preserves f= in the rewritten body
        # (LiveCoord double drops it; preserved_token_map is covered
        # by test_flex_token_f_parse_and_preserve).
        coord.body = coord.body.replace(
            " c=0 l=0", f" c=0 f={result['tokens']['f']} l=0")
        # STATUS now published at 2250; next assign is 2251, no gap.
        result2 = self.do_assign(
            coord, role="gameplay", event_id="evt-after-flex",
            status_line="Dev-Gameplay: state:assigned; assigned:#315; "
                        "event_id:evt-after-flex; next:claim")
        self.assertEqual(result2["seq"], 2251)
        self.assertEqual(result2["tokens"]["f"], result["tokens"]["f"])

    def test_seq315_same_event_retry_reservation_history_proves_gap(self):
        # Same event retries reserve successive seqs; upsert must keep
        # history so the gap stays provable for a different event.
        coord = self.LiveCoord(body=self.body_with_tokens(seq=2247))
        coord.fail_comment = True
        for _ in range(2):
            with self.assertRaises(RuntimeError):
                self.do_assign(
                    coord, role="qa", event_id="evt-retry-boom",
                    kind="verdict",
                    status_line="QA: state:assigned; assigned:#315; "
                                "event_id:evt-retry-boom; next:claim")
        exps = self.armed("evt-retry-boom")
        self.assertTrue(all(
            e["reserved_status_seqs"] == [2248, 2249] for e in exps))
        coord.fail_comment = False
        result = self.do_assign(
            coord, role="gameplay", event_id="evt-after-retry",
            status_line="Dev-Gameplay: state:assigned; assigned:#315; "
                        "event_id:evt-after-retry; next:claim")
        self.assertEqual(result["seq"], 2250)

    def test_seq315_diagnostic_names_blockers_and_zero_writes(self):
        cases = [
            # no reservation proof at all
            (dict(seq=2248, phase=""), "unproven_reserved_seq"),
            (dict(phase="status_seen_in_reconcile"),
             "status_reached_phase_in_gap"),
            (dict(seq=2265), "gap_too_large"),
        ]
        for kw, blocker in cases:
            with self.subTest(blocker=blocker):
                self._seed_reserved_gap(**kw)
                if kw.get("phase") == "status_seen_in_reconcile":
                    data = la.load_registry()
                    for e in data["expectations"]:
                        e["status_seen_seq"] = 2248
                    la.save_registry(data)
                coord = self.LiveCoord(
                    body=self.body_with_tokens(seq=2247))
                with self.assertRaises(ValueError) as ctx:
                    self.do_assign(
                        coord, role="gameplay", event_id="evt-diag",
                        status_line="Dev-Gameplay: state:assigned; "
                                    "assigned:#315; "
                                    "event_id:evt-diag; next:claim")
                self.assertIn("diagnostic=", str(ctx.exception))
                self.assertIn(blocker, str(ctx.exception))
                self.assertEqual(coord.calls, [])
                self.assertEqual(self.armed("evt-diag"), [])
                data = la.load_registry()
                data["expectations"] = []
                data.pop("reconcile_checkpoint", None)
                data.pop("role_leases", None)
                data.pop("fencing", None)
                la.save_registry(data)

    def test_seq315_dry_run_reserves_nothing(self):
        coord = self.LiveCoord(body=self.body_with_tokens(seq=2247))
        result = self.do_assign(
            coord, role="gameplay", event_id="evt-dry", dry_run=True,
            status_line="Dev-Gameplay: state:assigned; assigned:#315; "
                        "event_id:evt-dry; next:claim")
        self.assertEqual(result["seq"], 2248)
        self.assertEqual(coord.calls, [])
        self.assertEqual(self.armed("evt-dry"), [])
        checkpoint = la._checkpoint(la.load_registry())
        self.assertNotEqual(checkpoint["max_status_seq"], 2248)
        # Real assign after dry-run lands at 2248, not a poisoned gap.
        result2 = self.do_assign(
            coord, role="gameplay", event_id="evt-real-after-dry",
            status_line="Dev-Gameplay: state:assigned; assigned:#315; "
                        "event_id:evt-real-after-dry; next:claim")
        self.assertEqual(result2["seq"], 2248)

    def test_seq315_upsert_preserves_reservation_proof(self):
        self._seed_reserved_gap()
        data = la.load_registry()
        # Manual expect upsert with no phase/seq must not erase proof.
        la.upsert_expectation(
            data, event_id="evt-locked-inbox", role="qa", issue=315,
            kind="done", threshold_s=60, source="manual-expect")
        la.save_registry(data)
        diag = la.seq_regression_diagnostic(
            la.load_registry(), 2247, 2248)
        self.assertTrue(diag["recoverable"], diag)

    def test_seq315_diagnostic_corrupt_registry_fail_closed(self):
        # QA FAIL PR #320 (1): corrupt expectations crashed
        # _checkpoint with AttributeError before the structured
        # blockers. Every corrupt shape must return a diagnostic.
        valid = {"event_id": "evt-x", "kind": "done",
                 "assign_phase": "comment_posted",
                 "assign_status_seq": 2248,
                 "reserved_status_seqs": [2248]}
        cases = [
            ({"expectations": [valid, "junk"],
              "reconcile_checkpoint": {"max_status_seq": 2248,
                                       "completed_events": {}}},
             "corrupt_expectation_record"),
            ({"expectations": "junk"}, "expectations_not_list"),
            ({"expectations": None}, "expectations_not_list"),
            ({"expectations": [dict(valid, assign_phase=["x"])]},
             "corrupt_assign_phase"),
            ({"expectations": [dict(valid, reserved_status_seqs=2248)]},
             "corrupt_reserved_status_seqs"),
            ({"expectations": [dict(
                valid, reserved_status_seq_phases={"2248": 123})]},
             "corrupt_reserved_status_seqs"),
            ("junk", "registry_not_dict"),
        ]
        for data, blocker in cases:
            with self.subTest(blocker=blocker):
                diag = la.seq_regression_diagnostic(data, 2247, 2248)
                self.assertFalse(diag["recoverable"], diag)
                self.assertIn(blocker, diag["blockers"])
        # CLI on a corrupt deployed registry: structured JSON,
        # exit 0, no traceback, no writes.
        data = {"expectations": [valid, "junk"],
                "reconcile_checkpoint": {"max_status_seq": 2248,
                                         "completed_events": {}}}
        la.save_registry(data)
        before = la.EXPECTATIONS.read_bytes()
        proc = subprocess.run(
            [sys.executable, str(Path(la.__file__)),
             "seq-regression-diagnostic", "--status-seq", "2247"],
            capture_output=True, text=True,
            env={**os.environ, "LEAD_AUTOMATION_HOME": str(la.BASE),
                 "LEAD_AUTOMATION_EXPECTATIONS":
                 str(la.EXPECTATIONS)})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        diag = json.loads(proc.stdout)
        self.assertFalse(diag["recoverable"], diag)
        self.assertIn("corrupt_expectation_record", diag["blockers"])
        self.assertEqual(la.EXPECTATIONS.read_bytes(), before)

    def test_seq315_upsert_corrupt_reserved_history_fail_closed(self):
        # QA FAIL PR #320 (2): reserved_status_seqs=2248 (int)
        # crashed preserve-history with TypeError. Every corrupt
        # shape / arg type raises ValueError, registry untouched.
        for bad in (2248, "2248", [2248.0], [True], [None],
                    {"a": 1}, [float("nan")]):
            with self.subTest(bad=repr(bad)):
                data = {"expectations": [{
                    "event_id": "evt-x", "kind": "done",
                    "reserved_status_seqs": bad}]}
                before = json.dumps(data, sort_keys=True, default=str)
                with self.assertRaises(ValueError):
                    la.upsert_expectation(
                        data, event_id="evt-x", role="qa", issue=315,
                        kind="done", threshold_s=60)
                self.assertEqual(
                    json.dumps(data, sort_keys=True, default=str),
                    before)
        for kw in (dict(event_id=1), dict(role=None),
                   dict(issue="315"), dict(issue=True),
                   dict(threshold_s=1.5),
                   dict(assign_status_seq="2248"),
                   dict(assign_phase=3),
                   dict(last_trace_epoch=float("inf"))):
            with self.subTest(kw=kw):
                base = dict(event_id="evt-y", role="qa", issue=315,
                            kind="done", threshold_s=60)
                base.update(kw)
                with self.assertRaises(ValueError):
                    la.upsert_expectation({"expectations": []}, **base)

    def test_seq315_published_seq_not_laundered_by_retry(self):
        # QA FAIL PR #320 (3): status_updated@2248 then retry
        # comment_posted@2249 must not prove 2248 unpublished.
        data = {"expectations": []}
        la.upsert_expectation(
            data, event_id="evt-pub", role="qa", issue=315,
            kind="done", threshold_s=60, source="assign",
            assign_phase="status_updated", assign_status_seq=2248)
        la.upsert_expectation(
            data, event_id="evt-pub", role="qa", issue=315,
            kind="done", threshold_s=60, source="assign",
            assign_phase="comment_posted", assign_status_seq=2249)
        exp = data["expectations"][0]
        self.assertEqual(exp["reserved_status_seqs"], [2248, 2249])
        self.assertEqual(exp["reserved_status_seq_phases"],
                         {"2248": "status_updated",
                          "2249": "comment_posted"})
        diag = la.seq_regression_diagnostic(data, 2247, 2249)
        self.assertFalse(diag["recoverable"], diag)
        self.assertNotIn(2248, diag["proven_reserved_seqs"])
        self.assertIn("status_reached_phase_in_gap", diag["blockers"])
        # Legit all-pre-STATUS multi-seq history still recovers.
        data = {"expectations": []}
        la.upsert_expectation(
            data, event_id="evt-pre", role="qa", issue=315,
            kind="done", threshold_s=60, source="assign",
            assign_phase="comment_posted", assign_status_seq=2248)
        la.upsert_expectation(
            data, event_id="evt-pre", role="qa", issue=315,
            kind="done", threshold_s=60, source="assign",
            assign_phase="expectations_written",
            assign_status_seq=2249)
        diag = la.seq_regression_diagnostic(data, 2247, 2249)
        self.assertTrue(diag["recoverable"], diag)
        self.assertEqual(diag["recovered_seq"], 2250)


    # -- HEADROOM: inbox rotation (Issue #315) -----------------------
    def test_headroom_levels_and_measured_rate_eta(self):
        self.assertEqual(la.inbox_headroom(1999)["level"], "ok")
        self.assertEqual(la.inbox_headroom(2000)["level"], "warn")
        self.assertEqual(la.inbox_headroom(2300)["level"], "rotate")
        self.assertEqual(la.inbox_headroom(2500)["level"], "locked")
        # Measured rate: 100 comments in one hour at 2400 -> 1h to cap.
        h = la.inbox_headroom(2400, samples=[(0, 2300), (3600, 2400)])
        self.assertEqual(h["comments_per_hour"], 100.0)
        self.assertEqual(h["eta_to_ceiling_s"], 3600.0)
        self.assertEqual(h["remaining"], 100)
        for bad in (True, -1, "2000", 2000.5, None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                la.inbox_headroom(bad)
        for bad_samples in ([(0, 1)], [(0, 10), (0, 20)],
                            [(0, 20), (60, 10)], [(0, 1), ("x", 2)]):
            with self.subTest(samples=bad_samples), \
                    self.assertRaises(ValueError):
                la.inbox_headroom(100, samples=bad_samples)

    def test_headroom_alert_names_owner_recipient_deadline_dedupe(self):
        h = la.inbox_headroom(2350, samples=[(0, 2250), (3600, 2350)])
        alert = la.inbox_rotation_alert(
            h, issue=315, generation=3, owner="platform",
            recipient="lead", deadline_epoch=T0 + 3600)
        self.assertEqual(alert["dedupe_key"], "inbox_headroom:315:3:rotate")
        self.assertEqual(alert["owner"], "platform")
        self.assertEqual(alert["recipient"], "lead")
        self.assertEqual(alert["deadline_epoch"], T0 + 3600)
        self.assertEqual(alert["pointer"],
                         {"issue": 315, "generation": 3, "version": 1})
        self.assertIsNone(la.inbox_rotation_alert(
            la.inbox_headroom(10), issue=315, generation=3,
            owner="platform", recipient="lead", deadline_epoch=T0))
        with self.assertRaises(ValueError):
            la.inbox_rotation_alert(
                h, issue=315, generation=3, owner="",
                recipient="lead", deadline_epoch=T0)

    def test_headroom_pointer_stale_generation_and_version_rejected(self):
        pointer = la.inbox_pointer(315, 3)
        self.assertEqual(
            la.validate_inbox_pointer(pointer, current_generation=3),
            pointer)
        with self.assertRaises(ValueError):
            la.validate_inbox_pointer(pointer, current_generation=4)
        with self.assertRaises(ValueError):
            la.inbox_pointer(315, 3, version=99)
        with self.assertRaises(ValueError):
            la.inbox_pointer(259, 3)
        with self.assertRaises(ValueError):
            la.validate_inbox_pointer(
                {"issue": 315, "generation": 3}, current_generation=3)

    def test_headroom_one_successor_wins_idempotent_loser_learns(self):
        data = {}
        first = la.claim_inbox_rotation(
            data, generation=3, successor_issue=400,
            owner="platform", now=T0)
        self.assertTrue(first["won"])
        replay = la.claim_inbox_rotation(
            data, generation=3, successor_issue=400,
            owner="platform", now=T0 + 60)
        self.assertTrue(replay["won"] and replay["idempotent"])
        loser = la.claim_inbox_rotation(
            data, generation=3, successor_issue=401,
            owner="qa", now=T0 + 120)
        self.assertFalse(loser["won"])
        self.assertEqual(loser["successor_issue"], 400)
        self.assertEqual(data["inbox_rotation"]["successor_issue"], 400)
        with self.assertRaises(ValueError):
            la.claim_inbox_rotation(
                data, generation=2, successor_issue=402,
                owner="qa", now=T0)
        with self.assertRaises(ValueError):
            la.claim_inbox_rotation(
                {}, generation=3, successor_issue=259,
                owner="qa", now=T0)

    def test_headroom_preflight_fails_closed_before_assign_writes(self):
        ok = la.inbox_preflight(315, 2100)
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["headroom"]["level"], "warn")
        for kwargs in (dict(comment_count=2300),
                       dict(comment_count=2500),
                       dict(comment_count=100, locked=True)):
            with self.subTest(**kwargs), self.assertRaises(ValueError):
                la.inbox_preflight(315, **kwargs)
        with self.assertRaises(ValueError):
            la.inbox_preflight(
                315, 100, pointer=la.inbox_pointer(315, 2),
                current_generation=3)
        # Wired into assign: rotate inbox refuses with zero coord calls
        # and no armed expectation / seq reservation.
        coord = self.LiveCoord(body=self.body_with_tokens(seq=2247))
        with self.assertRaises(ValueError):
            self.do_assign(
                coord, role="gameplay", event_id="evt-headroom",
                status_line="Dev-Gameplay: state:assigned; "
                            "assigned:#315; "
                            "event_id:evt-headroom; next:claim",
                inbox_comment_count=2350)
        self.assertEqual(coord.calls, [])
        self.assertEqual(self.armed("evt-headroom"), [])
        audits = [json.loads(line) for line in
                  la.AUDIT.read_text().splitlines()
                  if json.loads(line).get("reason")
                  == "inbox_headroom_preflight"]
        self.assertEqual(len(audits), 1)

    def test_headroom_corrupt_existing_rotation_fails_closed(self):
        # QA FAIL 8140384974 F1: corrupt existing record must raise
        # ValueError zero-write, never won=False/successor=None or a
        # legacy/string successor returned as the winner.
        good = {"generation": 3, "successor_issue": 400,
                "owner": "platform",
                "pointer": la.inbox_pointer(400, 3),
                "claimed_at": T0}
        corrupt = [
            {"generation": 3},
            {**good, "successor_issue": 259,
             "pointer": {"issue": 259, "generation": 3, "version": 1}},
            {**good, "successor_issue": "400"},
            {**good, "successor_issue": True},
            {**good, "generation": True},
            {**good, "generation": 3.0},
            {**good, "owner": ""},
            {**good, "owner": 7},
            {**good, "claimed_at": "now"},
            {**good, "claimed_at": True},
            {**good, "claimed_at": -1},
            {**good, "pointer": la.inbox_pointer(401, 3)},
            {**good, "pointer": {"issue": 400, "generation": 3,
                                 "version": True}},
            {**good, "extra": 1},
            {k: v for k, v in good.items() if k != "owner"},
            "not-a-dict", 3, [],
        ]
        for record in corrupt:
            data = {"inbox_rotation": record}
            snapshot = json.dumps(data, sort_keys=True, default=str)
            with self.subTest(record=record), \
                    self.assertRaises(ValueError):
                la.claim_inbox_rotation(
                    data, generation=3, successor_issue=400,
                    owner="platform", now=T0)
            self.assertEqual(
                json.dumps(data, sort_keys=True, default=str), snapshot)
        for bad_now in (True, "now", float("nan"), float("inf"), -1):
            with self.subTest(now=bad_now), self.assertRaises(ValueError):
                la.claim_inbox_rotation(
                    {}, generation=3, successor_issue=400,
                    owner="platform", now=bad_now)

    def test_headroom_malformed_alert_record_fails_closed(self):
        # QA FAIL 8140384974 F2: malformed headroom raises ValueError,
        # never KeyError and never silently None.
        good = la.inbox_headroom(2350, samples=[(0, 2250), (3600, 2350)])
        corrupt = [
            {"level": "rotate"}, None, "rotate", [],
            {**good, "level": "ok"},
            {**good, "level": "bogus"},
            {**good, "comment_count": True},
            {**good, "comment_count": "2350"},
            {**good, "remaining": 999},
            {**good, "ceiling": True},
            {**good, "comments_per_hour": float("nan")},
            {**good, "comments_per_hour": float("inf")},
            {**good, "eta_to_ceiling_s": None},
            {**good, "eta_to_ceiling_s": 1.0},
            {**good, "extra": 1},
            {k: v for k, v in good.items() if k != "remaining"},
        ]
        for record in corrupt:
            with self.subTest(record=record), \
                    self.assertRaises(ValueError):
                la.inbox_rotation_alert(
                    record, issue=315, generation=3, owner="platform",
                    recipient="lead", deadline_epoch=T0 + 3600)
        # Valid ok headroom still returns None; valid rotate alerts.
        self.assertIsNone(la.inbox_rotation_alert(
            la.inbox_headroom(10), issue=315, generation=3,
            owner="platform", recipient="lead", deadline_epoch=T0))
        self.assertEqual(la.inbox_rotation_alert(
            good, issue=315, generation=3, owner="platform",
            recipient="lead", deadline_epoch=T0)["level"], "rotate")

    def test_headroom_pointer_version_strict_int(self):
        # QA FAIL 8140384974 F3: version=True == 1 must not pass.
        for bad in (True, False, 1.0, "1", None, float("nan"),
                    float("inf"), -1, 0, 2):
            with self.subTest(version=bad), self.assertRaises(ValueError):
                la.inbox_pointer(315, 3, version=bad)
            with self.subTest(version=bad), self.assertRaises(ValueError):
                la.validate_inbox_pointer(
                    {"issue": 315, "generation": 3, "version": bad},
                    current_generation=3)
        for bad in (True, 3.0, "3", None, float("nan"), -1):
            with self.subTest(generation=bad), \
                    self.assertRaises(ValueError):
                la.inbox_pointer(315, bad)
            with self.subTest(issue=bad), self.assertRaises(ValueError):
                la.inbox_pointer(bad, 3)



class AgentStatusTokenFTest(unittest.TestCase):
    """Token f (Flex) in STATUS header + signal title (Issue #315,
    event platform-token-f-agent-status-20261229-0712): f nonzero
    while Flex is assigned, f=0 while idle, g/p/t/q/c/l unchanged."""

    TOKENS = {"g": 27782, "p": 27783, "t": 27837, "q": 27827,
              "c": 27764, "f": 27840, "l": 0}

    def test_flex_assigned_f_nonzero_header_and_signal(self):
        self.assertEqual(
            la.format_agent_status_line(2357, self.TOKENS),
            "agent-status: seq=2357 g=27782 p=27783 t=27837 "
            "q=27827 c=27764 f=27840 l=0")
        self.assertEqual(
            la.format_signal_title(2357, self.TOKENS),
            "agent-status s2357 g=27782 p=27783 t=27837 "
            "q=27827 c=27764 f=27840 l=0")

    def test_flex_idle_f_zero_other_tokens_unchanged(self):
        idle = {**self.TOKENS, "f": 0}
        line = la.format_agent_status_line(2357, idle)
        self.assertIn(" f=0 l=0", line)
        parsed = la.parse_status(line + "\nFlex: state:idle\n")
        self.assertEqual(parsed["tokens"], idle)

    def test_round_trip_parse_preserves_every_token(self):
        body = (la.format_agent_status_line(2357, self.TOKENS)
                + "\nFlex: state:assigned; assigned:#315\n")
        parsed = la.parse_status(body)
        self.assertEqual(parsed["seq"], 2357)
        self.assertEqual(parsed["tokens"], self.TOKENS)

    def test_rewrite_repairs_legacy_header_without_f(self):
        legacy = ("updated: 2026-12-29T07:11:45+07:00\nmain: 5906b7c\n"
                  "open_PRS: 4\nagent-status: seq=2356 g=27782 "
                  "p=27783 t=27837 q=27827 c=27764 l=0\n\n"
                  "Flex: state:idle; assigned:#315\n")
        rewritten = la.rewrite_agent_status_line(legacy, 2357, self.TOKENS)
        self.assertIn("f=27840", rewritten)
        self.assertEqual(rewritten.count("agent-status:"), 1)
        self.assertEqual(la.parse_status(rewritten)["tokens"], self.TOKENS)
        # Idempotent: rewriting the repaired body keeps f.
        again = la.rewrite_agent_status_line(rewritten, 2358, self.TOKENS)
        self.assertIn("seq=2358", again)
        self.assertIn("f=27840", again)

    def test_legacy_token_map_without_f_formats_f_zero(self):
        legacy = {k: v for k, v in self.TOKENS.items() if k != "f"}
        self.assertIn(" f=0 l=0", la.format_agent_status_line(1, legacy))

    def test_malformed_tokens_fail_closed(self):
        for bad in ({**self.TOKENS, "f": -1}, {**self.TOKENS, "f": True},
                    {**self.TOKENS, "t": "27837"},
                    {k: v for k, v in self.TOKENS.items() if k != "t"},
                    {**self.TOKENS, "x": 1}, None, []):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                la.format_agent_status_line(2357, bad)
        for bad_seq in (-1, True, "2357", None):
            with self.subTest(bad_seq=bad_seq), \
                    self.assertRaises(ValueError):
                la.format_signal_title(bad_seq, self.TOKENS)
        with self.assertRaises(ValueError):
            la.rewrite_agent_status_line("no header here", 1, self.TOKENS)

    def test_role_key_map_includes_flex_f(self):
        self.assertEqual(la.ROLE_KEY["flex"], "f")
        self.assertEqual(la.TOKEN_KEYS, ("g", "p", "t", "q", "c", "f", "l"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
