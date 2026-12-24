#!/usr/bin/env python3
"""Fault-injection tests for role_key_instrumentation (Issue #141 P0)."""
import unittest

from tools.lead_automation.role_key_instrumentation import (
    build_timeline, guard_send, measure_overhead_ms, validate_role_key,
    verify_receipt,
)

EVENT = "platform-p0-role-key-instrumentation-20261224-0912"


class RoleKeyFailClosed(unittest.TestCase):
    def test_valid_key_ok(self):
        self.assertTrue(validate_role_key("platform", "t")["ok"])
        self.assertTrue(validate_role_key("lead", "l")["ok"])

    def test_empty_missing_malformed_mismatch_classified(self):
        cases = [
            ("", "role_key_empty"), ("   ", "role_key_empty"),
            (None, "role_key_missing"), (7, "role_key_malformed"),
            ("tt", "role_key_malformed"), ("T", "role_key_malformed"),
            ("1", "role_key_malformed"), ("l", "role_key_mismatch"),
        ]
        for key, code in cases:
            verdict = validate_role_key("platform", key)
            self.assertFalse(verdict["ok"], key)
            self.assertEqual(verdict["code"], code, key)
            self.assertTrue(verdict["alert"] and verdict["blocked"], key)

    def test_unknown_role_fails_closed(self):
        self.assertEqual(validate_role_key("gameplay", "g")["code"],
                         "role_unknown")
        self.assertTrue(validate_role_key(
            "gameplay", "g", expected={"gameplay": "g"})["ok"])

    def test_key_value_never_echoed(self):
        self.assertNotIn("l", str(validate_role_key("platform", "l")
                                   .get("actual", "")))

    def test_guard_send_never_sends_or_fabricates_receipt(self):
        calls = []
        for key in ("", None, "l", "tt"):
            out = guard_send("platform", key,
                             lambda: calls.append(1) or {"seq": 1})
            self.assertFalse(out["sent"], key)
            self.assertIsNone(out["receipt"], key)
        self.assertEqual(calls, [])

    def test_guard_send_valid_and_send_failure(self):
        out = guard_send("platform", "t", lambda: {"seq": 587})
        self.assertTrue(out["ok"] and out["sent"])
        self.assertEqual(out["receipt"], {"seq": 587})

        def boom():
            raise RuntimeError("queue down")
        out = guard_send("platform", "t", boom)
        self.assertEqual(out["code"], "send_failed")
        self.assertIsNone(out["receipt"])


class ReceiptVerification(unittest.TestCase):
    def verify(self, receipt):
        return verify_receipt(receipt, role="t", event_id=EVENT, seq=587)

    def test_exact_receipt_ok(self):
        self.assertTrue(self.verify(
            {"role": "t", "event_id": EVENT, "seq": 587})["ok"])

    def test_missing_receipt_alerts_not_silence(self):
        out = self.verify(None)
        self.assertEqual(out["code"], "receipt_missing")
        self.assertTrue(out["alert"] and out["blocked"])

    def test_malformed_receipts_fail_safe(self):
        for bad in ("seq=587", 587, [], {"role": "t"},
                    {"role": "t", "event_id": EVENT, "seq": True},
                    {"role": "t", "event_id": EVENT, "seq": "587"},
                    {"role": "t", "event_id": EVENT, "seq": 0},
                    {"role": 7, "event_id": EVENT, "seq": 587}):
            out = self.verify(bad)
            self.assertFalse(out["ok"], bad)
            self.assertTrue(out["alert"] and out["blocked"], bad)

    def test_mismatch_each_field(self):
        base = {"role": "t", "event_id": EVENT, "seq": 587}
        for field, value in (("role", "l"), ("event_id", "other"),
                             ("seq", 588)):
            out = self.verify({**base, field: value})
            self.assertEqual(out["code"], "receipt_mismatch")
            self.assertEqual(out["field"], field)


class Instrumentation(unittest.TestCase):
    def test_full_timeline_deltas_and_clock_sources(self):
        events = {
            "assign": {"ts": "2026-12-24T02:04:46Z", "clock": "github"},
            "webhook": {"ts": "2026-12-24T02:04:58Z", "clock": "github"},
            "queue": {"ts": "2026-12-24T02:05:00+00:00", "clock": "worker"},
            "send": {"ts": "2026-12-24T02:05:10Z", "clock": "worker"},
            "destination": {"ts": "2026-12-24T02:13:04Z", "clock": "muse"},
            "claim": {"ts": "2026-12-24T02:13:14Z", "clock": "github"},
        }
        tl = build_timeline(events)
        self.assertEqual(tl["assign_to_claim_s"], 508.0)
        self.assertEqual(tl["deltas_s"]["assign->webhook"], 12.0)
        self.assertEqual(tl["segments"]["queue"]["clock"], "worker")
        self.assertEqual(tl["alerts"], [])

    def test_missing_segments_explicit_unknown_no_inference(self):
        tl = build_timeline({"assign": "2026-12-24T02:04:46Z",
                             "claim": "2026-12-24T02:13:14Z"})
        for name in ("webhook", "queue", "send", "destination"):
            self.assertEqual(tl["segments"][name]["status"], "unknown")
            self.assertIsNone(tl["segments"][name]["ts"])
        self.assertIsNone(tl["deltas_s"]["assign->webhook"])
        self.assertEqual(tl["assign_to_claim_s"], 508.0)

    def test_malformed_instrumentation_fail_safe(self):
        for bad in (None, "x", 42, {"assign": {"ts": "not-a-time"},
                                     "claim": {"ts": "2026-12-24 02:13"},
                                     "send": 7}):
            tl = build_timeline(bad)  # must not raise
            self.assertIn("segments", tl)
        tl = build_timeline({"assign": {"ts": "2026-12-24T02:04:46"}})
        self.assertEqual(tl["segments"]["assign"]["status"], "unknown")

    def test_overhead_measurable(self):
        overhead = measure_overhead_ms({"assign": "2026-12-24T02:04:46Z"},
                                       iterations=50)
        self.assertIsInstance(overhead, float)
        self.assertGreaterEqual(overhead, 0.0)
        self.assertLess(overhead, 50.0)


if __name__ == "__main__":
    unittest.main()
