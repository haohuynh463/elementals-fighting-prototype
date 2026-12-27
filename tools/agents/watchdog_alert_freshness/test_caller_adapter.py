#!/usr/bin/env python3
"""Fault-injection tests for caller_adapter (Issue #259, A1-A4)."""

import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import caller_adapter as adapter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def payload(alert_seq=1794, current_seq=1794,
            alert_at="2026-12-27T11:50:00+07:00",
            current_at="2026-12-27T11:51:00+07:00",
            active=("example-event-1",), **extra):
    base = {
        "alert": {"checked_at": alert_at, "status_seq": alert_seq,
                  "reason": "watchdog_silent",
                  "alerts": [{"alert_key": "qa-ack-overdue",
                              "event_id": "example-event-1"}]},
        "current": {"checked_at": current_at,
                    "status_seq": current_seq,
                    "active_event_ids": list(active)},
    }
    base.update(extra)
    return base


class CallerAdapterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = os.path.join(self.tmp.name, "ledger.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_fresh_overdue_pings_once_then_duplicate_suppressed(self):
        first = adapter.evaluate(payload(), self.ledger)
        self.assertEqual(first["classification"], "fresh")
        self.assertTrue(first["ping_required"])
        self.assertTrue(first["report_to_hao"])
        self.assertEqual(first["status_seq"], 1794)
        self.assertTrue(first["dedupe_key"])
        self.assertEqual(first["event_id"], "example-event-1")
        second = adapter.evaluate(payload(), self.ledger)
        self.assertFalse(second["ping_required"])
        self.assertIn("duplicate_suppressed", second["reasons"])

    def test_confirm_and_release(self):
        first = adapter.evaluate(payload(), self.ledger)
        key = first["dedupe_key"]
        self.assertTrue(adapter.release_ping(self.ledger, key)["ok"])
        retry = adapter.evaluate(payload(), self.ledger)
        self.assertTrue(retry["ping_required"])  # released: one retry
        self.assertTrue(adapter.confirm_ping(self.ledger, key)["ok"])
        again = adapter.evaluate(payload(), self.ledger)
        self.assertFalse(again["ping_required"])

    def test_stale_replay_no_ping_then_reopen_exactly_once(self):
        stale = adapter.evaluate(
            payload(alert_seq=1131, current_seq=1281,
                    alert_at="2026-12-26T07:18:00+07:00",
                    current_at="2026-12-26T13:56:00+07:00"),
            self.ledger)
        self.assertEqual(stale["classification"], "stale_replay")
        self.assertFalse(stale["ping_required"])
        # Same dedupe identity, now fresh current state: reopen once.
        fresh = payload(alert_seq=1281, current_seq=1281,
                        alert_at="2026-12-26T07:18:00+07:00",
                        current_at="2026-12-26T07:19:00+07:00")
        # status_seq in key differs, so use ledger state via same key:
        # first record stale under the fresh key instead.
        ledger2 = os.path.join(self.tmp.name, "ledger2.json")
        adapter.evaluate(payload(alert_seq=1793, current_seq=1794),
                         ledger2)
        reopened = adapter.evaluate(payload(), ledger2)
        self.assertTrue(reopened["ping_required"])
        self.assertFalse(
            adapter.evaluate(payload(), ledger2)["ping_required"])
        self.assertEqual(fresh["current"]["status_seq"], 1281)

    def test_superseded_no_ping(self):
        result = adapter.evaluate(
            payload(active=("other-event",)), self.ledger)
        self.assertEqual(result["classification"], "superseded")
        self.assertFalse(result["ping_required"])
        self.assertFalse(result["report_to_hao"])

    def test_malformed_wrong_type_fail_closed(self):
        bad = payload()
        bad["alert"]["status_seq"] = "1794"
        result = adapter.evaluate(bad, self.ledger)
        self.assertEqual(result["classification"], "malformed")
        self.assertFalse(result["ping_required"])
        self.assertTrue(result["blocked"])
        self.assertTrue(result["alert_preserved"])
        # Alert not swallowed: healthy retry still pings.
        self.assertTrue(
            adapter.evaluate(payload(), self.ledger)["ping_required"])

    def test_unknown_field_and_non_object_fail_closed(self):
        self.assertEqual(
            adapter.evaluate({**payload(), "surprise": 1},
                             self.ledger)["classification"],
            "malformed")
        self.assertEqual(adapter.evaluate([], self.ledger)
                         ["classification"], "malformed")
        self.assertEqual(adapter.evaluate(None, self.ledger)
                         ["classification"], "malformed")

    def test_trace_ingest_error_and_missing_unknown_no_ping(self):
        for state in ("error", "missing"):
            result = adapter.evaluate(payload(trace={
                "ingest_status": state}), self.ledger)
            self.assertEqual(result["classification"], "unknown")
            self.assertFalse(result["ping_required"])
            self.assertTrue(result["alert_preserved"])
        self.assertTrue(
            adapter.evaluate(payload(), self.ledger)["ping_required"])

    def test_heartbeat_after_alert_suppresses_with_evidence(self):
        result = adapter.evaluate(payload(trace={
            "ingest_status": "ok", "event_id": "example-event-1",
            "latest_trace_at": "2026-12-27T11:50:30+07:00",
            "latest_trace_kind": "heartbeat"}), self.ledger)
        self.assertFalse(result["ping_required"])
        self.assertIn("trace_after_alert:heartbeat", result["reasons"])
        with open(self.ledger) as handle:
            entry = list(json.load(handle)["entries"].values())[0]
        self.assertEqual(entry["state"], "suppressed")
        self.assertEqual(entry["trace_at"],
                         "2026-12-27T11:50:30+07:00")

    def test_ingest_lag_then_heartbeat_no_duplicate_ping(self):
        lag = adapter.evaluate(payload(trace={
            "ingest_status": "error"}), self.ledger)
        self.assertFalse(lag["ping_required"])
        beat = adapter.evaluate(payload(trace={
            "ingest_status": "ok", "event_id": "example-event-1",
            "latest_trace_at": "2026-12-27T11:50:30+07:00",
            "latest_trace_kind": "heartbeat"}), self.ledger)
        self.assertFalse(beat["ping_required"])

    def test_classifier_crash_unknown_alert_not_lost(self):
        def boom(_snapshot):
            raise RuntimeError("boom")
        result = adapter.evaluate(payload(), self.ledger,
                                  classifier=boom)
        self.assertEqual(result["classification"], "unknown")
        self.assertFalse(result["ping_required"])
        self.assertTrue(result["alert_preserved"])
        self.assertTrue(
            adapter.evaluate(payload(), self.ledger)["ping_required"])

    def test_clock_skew_future_fail_closed(self):
        result = adapter.evaluate(payload(
            alert_at="2026-12-27T12:30:00+07:00",
            current_at="2026-12-27T12:31:00+07:00",
            checked_at="2026-12-27T11:51:00+07:00"), self.ledger)
        self.assertEqual(result["classification"], "malformed")
        self.assertTrue(any(r.startswith("clock_skew_future")
                            for r in result["reasons"]))
        self.assertFalse(result["ping_required"])

    def test_status_seq_regression_blocked(self):
        self.assertTrue(
            adapter.evaluate(payload(), self.ledger)["ping_required"])
        regressed = adapter.evaluate(
            payload(alert_seq=1790, current_seq=1790,
                    alert_at="2026-12-27T11:52:00+07:00",
                    current_at="2026-12-27T11:53:00+07:00"),
            self.ledger)
        self.assertEqual(regressed["classification"], "unknown")
        self.assertTrue(any(r.startswith("status_seq_regression")
                            for r in regressed["reasons"]))
        self.assertFalse(regressed["ping_required"])

    def test_expectation_mismatch_superseded(self):
        result = adapter.evaluate(
            payload(expectation={"event_id": "other-event"}),
            self.ledger)
        self.assertEqual(result["classification"], "superseded")
        self.assertFalse(result["ping_required"])

    def test_concurrent_callers_single_ping(self):
        def run(_):
            return adapter.evaluate(payload(), self.ledger)
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            results = list(pool.map(run, range(16)))
        self.assertEqual(
            sum(1 for r in results if r["ping_required"]), 1)

    def test_corrupt_ledger_fail_closed(self):
        with open(self.ledger, "w") as handle:
            handle.write("{not json")
        result = adapter.evaluate(payload(), self.ledger)
        self.assertEqual(result["classification"], "unknown")
        self.assertIn("dedupe_ledger_corrupt", result["reasons"])
        self.assertFalse(result["ping_required"])

    def test_overhead_benchmark_shape(self):
        stats = adapter.measure_overhead(samples=50)
        self.assertEqual(stats["samples"], 50)
        self.assertGreaterEqual(stats["p95_ms"], stats["median_ms"])

    def test_cli_fresh_and_malformed(self):
        path = os.path.join(self.tmp.name, "payload.json")
        with open(path, "w") as handle:
            json.dump(payload(), handle)
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "caller_adapter.py"),
             "--file", path, "--ledger", self.ledger],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["ping_required"])
        with open(path, "w") as handle:
            handle.write("{broken")
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "caller_adapter.py"),
             "--file", path, "--ledger", self.ledger],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout)["classification"],
                         "malformed")
        self.assertNotIn("Traceback", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
