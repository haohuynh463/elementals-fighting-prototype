#!/usr/bin/env python3
"""Fault-injection tests for the watchdog alert wiring canary (#259)."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from build_canary import build_snapshot, parse_status_body, run_canary

STATUS = """updated: 2026-12-27T10:35:43+07:00
main: c2c7344
agent-status: seq=1765 g=0 p=27665 t=0 q=0 c=0 l=0

Dev-Presentation: state:assigned; event_id:presentation-watchdog-alert-wiring-canary-mainc2c7344-20261227-1035; fence:1
QA: state:assigned; event_id:qa-verdict-pr280-b4892e1-20261227-1031; fence:1
"""

EVENT = "presentation-watchdog-alert-wiring-canary-mainc2c7344-20261227-1035"


def pending(**overrides):
    payload = {
        "checked_at": "2026-12-27T10:35:00+07:00",
        "status_seq": 1765,
        "reason": "watchdog_silent",
        "alerts": [{"alert_key": "presentation-silent", "event_id": EVENT,
                    "report_to_hao": True, "actionable": True}],
    }
    payload.update(overrides)
    return payload


class CanaryClassificationTest(unittest.TestCase):
    def test_fresh_active_alert_is_actionable(self):
        code, out = run_canary(pending(), STATUS)
        self.assertEqual(code, 0)
        self.assertEqual(out["classification"], "actionable")
        self.assertTrue(out["actionable"])
        self.assertEqual(out["writes"], 0)
        self.assertFalse(out["production_closed"])

    def test_stale_replay_age_over_900(self):
        code, out = run_canary(
            pending(checked_at="2026-12-27T10:19:00+07:00"), STATUS)
        self.assertEqual(code, 0)
        self.assertEqual(out["classification"], "stale_replay")
        self.assertIn("age_exceeded", out["reasons"])
        self.assertFalse(out["actionable"])

    def test_stale_replay_seq_behind(self):
        code, out = run_canary(pending(status_seq=1700), STATUS)
        self.assertEqual(code, 0)
        self.assertEqual(out["classification"], "stale_replay")
        self.assertIn("seq_behind", out["reasons"])

    def test_superseded_event_not_active(self):
        payload = pending(alerts=[{"alert_key": "old",
                                   "event_id": "event-already-done"}])
        code, out = run_canary(payload, STATUS)
        self.assertEqual(code, 0)
        self.assertEqual(out["classification"], "superseded")
        self.assertFalse(out["actionable"])

    def test_duplicate_alert_key_fail_closed(self):
        payload = pending(alerts=[
            {"alert_key": "dup", "event_id": EVENT},
            {"alert_key": "dup", "event_id": EVENT},
        ])
        code, out = run_canary(payload, STATUS)
        self.assertEqual(code, 2)
        self.assertEqual(out["status"], "fail_closed")
        self.assertFalse(out["actionable"])
        self.assertIn("duplicate_alert_key",
                      [e["code"] for e in out["errors"]])

    def test_future_checked_at_fail_closed(self):
        code, out = run_canary(
            pending(checked_at="2026-12-27T11:00:00+07:00"), STATUS)
        self.assertEqual(code, 2)
        self.assertEqual(out["classification"], "inconsistent")
        self.assertFalse(out["actionable"])

    def test_alert_seq_ahead_fail_closed(self):
        code, out = run_canary(pending(status_seq=9999), STATUS)
        self.assertEqual(code, 2)
        self.assertEqual(out["classification"], "inconsistent")


class CanaryInputTest(unittest.TestCase):
    def test_status_parsing(self):
        seq, updated, active = parse_status_body(STATUS)
        self.assertEqual(seq, 1765)
        self.assertEqual(updated, "2026-12-27T10:35:43+07:00")
        self.assertIn(EVENT, active)
        self.assertEqual(len(active), 2)

    def test_status_without_seq_fail_closed(self):
        code, out = run_canary(pending(), "updated: 2026-12-27T10:35:43+07:00\n")
        self.assertEqual(code, 2)
        self.assertEqual(out["errors"][0]["code"], "missing_status_seq")

    def test_status_without_active_events_fail_closed(self):
        code, out = run_canary(
            pending(), "updated: 2026-12-27T10:35:43+07:00\nagent-status: seq=1765\n")
        self.assertEqual(code, 2)
        self.assertEqual(out["errors"][0]["code"], "missing_active_event_ids")

    def test_empty_alerts_fail_closed(self):
        code, out = run_canary(pending(alerts=[]), STATUS)
        self.assertEqual(code, 2)
        self.assertFalse(out["actionable"])

    def test_missing_alert_key_fail_closed_via_validator(self):
        code, out = run_canary(
            pending(alerts=[{"event_id": EVENT}]), STATUS)
        self.assertEqual(code, 2)
        self.assertEqual(out["status"], "fail_closed")

    def test_snapshot_shape_matches_validator_schema(self):
        snapshot = build_snapshot(pending(), STATUS)
        self.assertEqual(set(snapshot), {"alert", "current", "max_alert_age_s"})
        self.assertEqual(snapshot["current"]["status_seq"], 1765)
        self.assertEqual(snapshot["alert"]["alerts"],
                         [{"alert_key": "presentation-silent",
                           "event_id": EVENT}])

    def test_now_overrides_status_updated(self):
        code, out = run_canary(
            pending(), STATUS, now="2026-12-27T10:36:00+07:00")
        self.assertEqual(code, 0)
        self.assertEqual(out["snapshot"]["current"]["checked_at"],
                         "2026-12-27T10:36:00+07:00")


class CanaryCliTest(unittest.TestCase):
    def _run_cli(self, pending_text, status_text=STATUS):
        with tempfile.TemporaryDirectory() as tmp:
            pending_path = os.path.join(tmp, "pending.json")
            status_path = os.path.join(tmp, "status.txt")
            with open(pending_path, "w", encoding="utf-8") as handle:
                handle.write(pending_text)
            with open(status_path, "w", encoding="utf-8") as handle:
                handle.write(status_text)
            script = os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "build_canary.py")
            proc = subprocess.run(
                [sys.executable, script, "--pending-file", pending_path,
                 "--status-file", status_path],
                capture_output=True, text=True, timeout=30)
        lines = proc.stdout.strip().splitlines()
        self.assertEqual(len(lines), 1, proc.stdout)
        self.assertNotIn("Traceback", proc.stdout + proc.stderr)
        return proc.returncode, json.loads(lines[0])

    def test_cli_actionable(self):
        code, out = self._run_cli(json.dumps(pending()))
        self.assertEqual(code, 0)
        self.assertEqual(out["classification"], "actionable")

    def test_cli_corrupt_pending_fail_closed(self):
        code, out = self._run_cli("{not json")
        self.assertEqual(code, 2)
        self.assertEqual(out["status"], "fail_closed")
        self.assertFalse(out["actionable"])

    def test_cli_duplicate_key_in_pending_json_fail_closed(self):
        code, out = self._run_cli(
            '{"checked_at": "2026-12-27T10:35:00+07:00",'
            ' "checked_at": "2026-12-27T10:35:00+07:00",'
            ' "status_seq": 1765, "alerts": []}')
        self.assertEqual(code, 2)
        self.assertEqual(out["errors"][0]["code"], "duplicate_key")


if __name__ == "__main__":
    unittest.main(verbosity=2)
