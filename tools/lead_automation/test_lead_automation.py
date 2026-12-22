#!/usr/bin/env python3
"""Fault-injection tests: the 22/12/2026 silent-worker incidents must alert."""
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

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
    def __init__(self, body=STATUS_SLICE_B, fail_signal=False):
        self.body, self.fail_signal, self.calls = body, fail_signal, []

    def status_body(self):
        return self.body

    def current_seq(self, body=None):
        return 240

    def one(self, slug, thought, **args):
        self.calls.append(("comment", args["issue_number"]))
        return {"id": 999}

    def update_status(self, seq, tok, lines, open_pr_count=None):
        self.calls.append(("status", seq, tok))
        return "9d79e26"

    def signal(self, seq, tok):
        self.calls.append(("signal", seq, tok))
        if self.fail_signal:
            raise RuntimeError("signal boom")
        return dt.datetime.now(TZ), "abc123"


class LeadAutomationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        la.EXPECTATIONS = base / "expectations.json"
        la.AUDIT = base / "audit.jsonl"
        la.LOCK = base / "lead-automation.lock"
        la.BASE = base

    def tearDown(self):
        self.tmp.cleanup()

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
            role="platform", issue=141, event_id="evt-1", kind="done",
            threshold_s=600, ack_threshold_s=60, comment_body="work",
            status_lines={"Dev-Platform": "x", "Lead": "y"},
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
            la.assign(role="qa", issue=141, event_id="evt-2", kind="verdict",
                      threshold_s=600, ack_threshold_s=60, comment_body="v",
                      status_lines={"QA": "x", "Lead": "y"},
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
