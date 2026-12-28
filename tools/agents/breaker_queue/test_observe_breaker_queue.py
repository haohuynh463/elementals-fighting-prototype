#!/usr/bin/env python3
"""Fault-injection tests for observe_breaker_queue.py (Issue #141).

Run: python3 tools/agents/breaker_queue/test_observe_breaker_queue.py
"""

import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import observe_breaker_queue as obs  # noqa: E402

NOW = datetime(2026, 12, 26, 8, 35, 0, tzinfo=timezone(timedelta(hours=7)))


def iso(moment):
    return moment.isoformat()


def breaker(remaining=42, github_attempts=12, observed_at=None, **extra):
    data = {
        "schema_version": 1,
        "observed_at": iso(observed_at or NOW),
        "remaining": remaining,
        "limit": 200,
        "github_attempts": github_attempts,
        "github_limit": 100,
    }
    data.update(extra)
    return data


def queue(entries=None, observed_at=None):
    return {
        "schema_version": 1,
        "observed_at": iso(observed_at or NOW),
        "entries": entries if entries is not None else [],
    }


def entry(age_seconds, entry_id="evt-1"):
    return {"id": entry_id, "enqueued_at": iso(NOW - timedelta(seconds=age_seconds))}


class BoundaryTest(unittest.TestCase):
    def test_healthy_state_ok(self):
        status, code, report = obs.observe(breaker(), queue([entry(30)]), NOW)
        self.assertEqual((status, code), ("ok", 0))
        self.assertEqual(report["alerts"], [])
        self.assertFalse(report["signal_sent"])
        self.assertFalse(report["breaker_overridden"])

    def test_remaining_boundary_20_ok_19_alerts(self):
        status, code, _ = obs.observe(breaker(remaining=20), queue(), NOW)
        self.assertEqual((status, code), ("ok", 0))
        status, code, report = obs.observe(breaker(remaining=19), queue(), NOW)
        self.assertEqual((status, code), ("alert", 1))
        self.assertIn("remaining_below_threshold", report["alerts"])

    def test_github_boundary_80_ok_81_alerts(self):
        status, code, _ = obs.observe(breaker(github_attempts=80), queue(), NOW)
        self.assertEqual((status, code), ("ok", 0))
        status, code, report = obs.observe(breaker(github_attempts=81), queue(), NOW)
        self.assertEqual((status, code), ("alert", 1))
        self.assertIn("github_attempts_above_threshold", report["alerts"])

    def test_queue_age_boundary_60_ok_61_alerts(self):
        status, code, _ = obs.observe(breaker(), queue([entry(60)]), NOW)
        self.assertEqual((status, code), ("ok", 0))
        status, code, report = obs.observe(breaker(), queue([entry(61)]), NOW)
        self.assertEqual((status, code), ("alert", 1))
        self.assertIn("queue_age_above_threshold", report["alerts"])
        self.assertEqual(report["queue"]["oldest_age_seconds"], 61)

    def test_empty_queue_is_valid(self):
        status, code, report = obs.observe(breaker(), queue([]), NOW)
        self.assertEqual((status, code), ("ok", 0))
        self.assertEqual(report["queue"]["depth"], 0)
        self.assertEqual(report["queue"]["oldest_age_seconds"], 0)

    def test_oldest_entry_wins(self):
        entries = [entry(10, "a"), entry(90, "b"), entry(30, "c")]
        _status, _code, report = obs.observe(breaker(), queue(entries), NOW)
        self.assertEqual(report["queue"]["depth"], 3)
        self.assertEqual(report["queue"]["oldest_age_seconds"], 90)

    def test_multiple_alerts_all_reported(self):
        _status, code, report = obs.observe(
            breaker(remaining=0, github_attempts=100), queue([entry(3600)]), NOW)
        self.assertEqual(code, 1)
        self.assertEqual(len(report["alerts"]), 3)


class FailClosedTest(unittest.TestCase):
    def assert_fail_closed(self, breaker_data, queue_data, reason):
        with self.assertRaises(obs.FailClosed) as ctx:
            obs.observe(breaker_data, queue_data, NOW)
        self.assertEqual(ctx.exception.reason, reason)

    def test_missing_remaining(self):
        data = breaker()
        del data["remaining"]
        self.assert_fail_closed(data, queue(), "missing_or_invalid_field")

    def test_missing_github_attempts(self):
        data = breaker()
        del data["github_attempts"]
        self.assert_fail_closed(data, queue(), "missing_or_invalid_field")

    def test_missing_queue_entries(self):
        data = queue()
        del data["entries"]
        self.assert_fail_closed(breaker(), data, "missing_or_invalid_field")

    def test_bool_is_not_an_int(self):
        self.assert_fail_closed(breaker(remaining=True), queue(),
                                "missing_or_invalid_field")

    def test_remaining_above_limit(self):
        self.assert_fail_closed(breaker(remaining=201), queue(), "value_out_of_range")

    def test_negative_github_attempts(self):
        self.assert_fail_closed(breaker(github_attempts=-1), queue(),
                                "missing_or_invalid_field")

    def test_unknown_schema_version(self):
        data = breaker(schema_version=2)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "breaker.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            with self.assertRaises(obs.FailClosed) as ctx:
                obs.load_json_file(path, "breaker")
        self.assertEqual(ctx.exception.reason, "unsupported_schema_version")

    def test_schema_version_bool_and_float_rejected(self):
        # JSON true and 1.0 both == 1 in Python; neither is schema 1.
        for raw in ('{"schema_version": true}', '{"schema_version": 1.0}',
                    '{"schema_version": "1"}'):
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "breaker.json")
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(raw)
                with self.assertRaises(obs.FailClosed) as ctx:
                    obs.load_json_file(path, "breaker")
            self.assertEqual(ctx.exception.reason,
                             "unsupported_schema_version", raw)

    def test_non_utf8_file_is_corrupt_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "breaker.json")
            with open(path, "wb") as handle:
                handle.write(b'{"schema_version": 1, "x": "\xff\xfe"}')
            with self.assertRaises(obs.FailClosed) as ctx:
                obs.load_json_file(path, "breaker")
        self.assertEqual(ctx.exception.reason, "corrupt_json")

    def test_deeply_nested_json_is_corrupt_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "queue.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("[" * 20000 + "]" * 20000)
            with self.assertRaises(obs.FailClosed) as ctx:
                obs.load_json_file(path, "queue")
        self.assertEqual(ctx.exception.reason, "corrupt_json")

    def test_invalid_tuning_rejected(self):
        for max_age, skew in ((math.nan, 30), (math.inf, 30), (-1, 30),
                              (300, math.nan), (300, math.inf),
                              (300, -math.inf), (300, -1), (True, 30)):
            with self.assertRaises(obs.FailClosed) as ctx:
                obs.observe(breaker(), queue(), NOW,
                            max_age_seconds=max_age, skew_seconds=skew)
            self.assertEqual(ctx.exception.reason, "invalid_tuning",
                             (max_age, skew))

    def test_corrupt_json_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "queue.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{not json")
            with self.assertRaises(obs.FailClosed) as ctx:
                obs.load_json_file(path, "queue")
        self.assertEqual(ctx.exception.reason, "corrupt_json")

    def test_missing_file(self):
        with self.assertRaises(obs.FailClosed) as ctx:
            obs.load_json_file("/nonexistent/breaker.json", "breaker")
        self.assertEqual(ctx.exception.reason, "unreadable_input")

    def test_future_breaker_timestamp(self):
        future = NOW + timedelta(hours=1)
        self.assert_fail_closed(breaker(observed_at=future), queue(),
                                "timestamp_in_future")

    def test_future_queue_entry(self):
        future_entry = {"id": "evt-x",
                        "enqueued_at": iso(NOW + timedelta(hours=1))}
        self.assert_fail_closed(breaker(), queue([future_entry]),
                                "timestamp_in_future")

    def test_stale_breaker_state(self):
        stale = NOW - timedelta(seconds=obs.DEFAULT_MAX_AGE_SECONDS + 1)
        self.assert_fail_closed(breaker(observed_at=stale), queue(), "stale_state")

    def test_stale_queue_state(self):
        stale = NOW - timedelta(seconds=obs.DEFAULT_MAX_AGE_SECONDS + 1)
        self.assert_fail_closed(breaker(), queue(observed_at=stale), "stale_state")

    def test_timestamp_without_timezone(self):
        data = breaker()
        data["observed_at"] = "2026-12-26T08:35:00"
        self.assert_fail_closed(data, queue(), "timestamp_without_timezone")

    def test_duplicate_queue_id(self):
        entries = [entry(10, "dup"), entry(20, "dup")]
        self.assert_fail_closed(breaker(), queue(entries), "duplicate_queue_id")

    def test_entry_missing_id(self):
        bad = {"enqueued_at": iso(NOW)}
        self.assert_fail_closed(breaker(), queue([bad]),
                                "missing_or_invalid_field")


class CliTest(unittest.TestCase):
    def run_cli(self, breaker_data, queue_data, extra_args=()):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "observe_breaker_queue.py")
        with tempfile.TemporaryDirectory() as tmp:
            breaker_path = os.path.join(tmp, "breaker.json")
            queue_path = os.path.join(tmp, "queue.json")
            for path, data in ((breaker_path, breaker_data), (queue_path, queue_data)):
                if isinstance(data, bytes):
                    with open(path, "wb") as handle:
                        handle.write(data)
                else:
                    with open(path, "w", encoding="utf-8") as handle:
                        if isinstance(data, str):
                            handle.write(data)
                        else:
                            json.dump(data, handle)
            proc = subprocess.run(
                [sys.executable, script, "--breaker", breaker_path,
                 "--queue", queue_path, "--now", iso(NOW)] + list(extra_args),
                capture_output=True, text=True, timeout=30)
        return proc.returncode, json.loads(proc.stdout), proc.stderr

    def test_cli_ok_exit_0(self):
        code, report, _stderr = self.run_cli(breaker(), queue())
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "ok")

    def test_cli_alert_exit_1(self):
        code, report, _stderr = self.run_cli(breaker(remaining=5), queue())
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "alert")

    def test_cli_corrupt_exit_2_fail_closed(self):
        code, report, _stderr = self.run_cli("{broken", queue())
        self.assertEqual(code, 2)
        self.assertEqual(report["status"], "fail_closed")
        self.assertEqual(report["reason"], "corrupt_json")
        self.assertFalse(report["signal_sent"])

    def test_cli_non_utf8_exit_2_fail_closed_no_traceback(self):
        code, report, stderr = self.run_cli(
            b'{"schema_version": 1, "x": "\xff"}', queue())
        self.assertEqual(code, 2)
        self.assertEqual(report["status"], "fail_closed")
        self.assertEqual(report["reason"], "corrupt_json")
        self.assertFalse(report["signal_sent"])
        self.assertFalse(report["breaker_overridden"])
        self.assertEqual(stderr, "")

    def test_cli_schema_version_float_exit_2(self):
        raw = json.dumps(breaker()).replace(
            '"schema_version": 1', '"schema_version": 1.0')
        code, report, _stderr = self.run_cli(raw, queue())
        self.assertEqual(code, 2)
        self.assertEqual(report["reason"], "unsupported_schema_version")

    def test_cli_invalid_tuning_exit_2_fail_closed(self):
        for extra in (("--max-age-seconds", "nan"),
                      ("--max-age-seconds", "inf"),
                      ("--max-age-seconds", "-1"),
                      ("--future-skew-seconds", "nan"),
                      ("--future-skew-seconds", "inf"),
                      ("--future-skew-seconds", "-5")):
            code, report, stderr = self.run_cli(breaker(), queue(), extra)
            self.assertEqual(code, 2, extra)
            self.assertEqual(report["status"], "fail_closed", extra)
            self.assertEqual(report["reason"], "invalid_tuning", extra)
            self.assertFalse(report["signal_sent"], extra)
            self.assertFalse(report["breaker_overridden"], extra)
            self.assertEqual(stderr, "", extra)


class G1G4RegressionTest(unittest.TestCase):
    """QA FAIL 8087586825 G1-G4: duplicate keys, bad strings, huge ints,
    tuning upper bounds."""

    def load_raw(self, raw, label="breaker"):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(raw)
            return obs.load_json_file(path, label)

    def assert_load_reason(self, raw, reason, label="breaker"):
        with self.assertRaises(obs.FailClosed) as ctx:
            self.load_raw(raw, label)
        self.assertEqual(ctx.exception.reason, reason, raw[:80])

    # G1 duplicate keys at every level, never last-wins
    def test_g1_duplicate_key_top_level(self):
        raw = json.dumps(breaker()).replace(
            '"remaining": 42', '"remaining": 0, "remaining": 100')
        self.assert_load_reason(raw, "duplicate_key")

    def test_g1_duplicate_schema_version(self):
        self.assert_load_reason(
            '{"schema_version": 2, "schema_version": 1}', "duplicate_key")

    def test_g1_duplicate_key_in_queue_entry(self):
        raw = json.dumps(queue([entry(10, "a")])).replace(
            '"id": "a"', '"id": "a", "id": "b"')
        self.assert_load_reason(raw, "duplicate_key", label="queue")

    def test_g1_duplicate_key_in_unknown_nested_object(self):
        raw = json.dumps(breaker(extra={"x": 1})).replace(
            '"x": 1', '"x": 1, "x": 2')
        self.assert_load_reason(raw, "duplicate_key")

    # G2 lone surrogate / control / format / separator in any string
    def test_g2_bad_string_in_entry_id(self):
        for bad in ("\\ud800", "\\udfff", "a\\u0000b", "a\\u001fb",
                    "a\\u200bb", "a\\ufeffb", "a\\u2028b", "a\\u2029b",
                    "a\\u2060b", "a\\u00adb"):
            raw = json.dumps(queue([entry(10, "evt")])).replace(
                '"evt"', '"%s"' % bad)
            self.assert_load_reason(raw, "invalid_string", label="queue")

    def test_g2_bad_string_in_unknown_field_and_key(self):
        raw = json.dumps(breaker(note="ok")).replace('"ok"', '"\\ud800"')
        self.assert_load_reason(raw, "invalid_string")
        raw = json.dumps(breaker()).replace(
            '"remaining"', '"rem\\u200baining"')
        self.assert_load_reason(raw, "invalid_string")

    def test_g2_bad_string_via_observe_api(self):
        with self.assertRaises(obs.FailClosed) as ctx:
            obs.observe(breaker(), queue([entry(10, "\ud800")]), NOW)
        self.assertEqual(ctx.exception.reason, "invalid_string")
        with self.assertRaises(obs.FailClosed) as ctx:
            obs.observe(breaker(note="a\u0007b"), queue(), NOW)
        self.assertEqual(ctx.exception.reason, "invalid_string")

    def test_g2_valid_unicode_still_ok(self):
        status, code, _ = obs.observe(
            breaker(), queue([entry(10, "evt-\u00e9-\u4e2d")]), NOW)
        self.assertEqual((status, code), ("ok", 0))

    # G3 huge ints: literal and API, every int field, no traceback
    def test_g3_huge_int_literals(self):
        huge = "9" * 5000
        for field in ("remaining", "limit", "github_attempts",
                      "github_limit", "schema_version"):
            raw = json.dumps(breaker()).replace(
                '"%s": %s' % (field, breaker()[field]),
                '"%s": %s' % (field, huge))
            self.assert_load_reason(raw, "value_out_of_range")

    def test_g3_huge_int_via_observe_api(self):
        for kwargs in ({"remaining": 10 ** 5000},
                       {"github_attempts": 10 ** 5000},
                       {"limit": 10 ** 5000},
                       {"github_limit": 10 ** 5000}):
            with self.assertRaises(obs.FailClosed):
                obs.observe(breaker(**kwargs), queue(), NOW)

    def test_g3_non_json_constants_rejected(self):
        for const in ("NaN", "Infinity", "-Infinity"):
            raw = json.dumps(breaker()).replace(
                '"remaining": 42', '"remaining": %s' % const)
            self.assert_load_reason(raw, "corrupt_json")

    # G4 tuning upper bounds cannot disable stale/future gates
    def test_g4_huge_tuning_rejected(self):
        for max_age, skew in ((1e308, 30), (300, 1e308),
                              (obs.MAX_MAX_AGE_SECONDS + 1, 30),
                              (300, obs.MAX_FUTURE_SKEW_SECONDS + 1)):
            with self.assertRaises(obs.FailClosed) as ctx:
                obs.observe(breaker(), queue(), NOW,
                            max_age_seconds=max_age, skew_seconds=skew)
            self.assertEqual(ctx.exception.reason, "invalid_tuning")

    def test_g4_tuning_at_upper_bound_still_gates(self):
        stale = NOW - timedelta(seconds=obs.MAX_MAX_AGE_SECONDS + 60)
        with self.assertRaises(obs.FailClosed) as ctx:
            obs.observe(breaker(observed_at=stale), queue(), NOW,
                        max_age_seconds=obs.MAX_MAX_AGE_SECONDS)
        self.assertEqual(ctx.exception.reason, "stale_state")
        future = NOW + timedelta(seconds=obs.MAX_FUTURE_SKEW_SECONDS + 60)
        with self.assertRaises(obs.FailClosed) as ctx:
            obs.observe(breaker(observed_at=future), queue(), NOW,
                        skew_seconds=obs.MAX_FUTURE_SKEW_SECONDS)
        self.assertEqual(ctx.exception.reason, "timestamp_in_future")


class G1G4CliTest(unittest.TestCase):
    run_cli = CliTest.run_cli

    def test_cli_g1_duplicate_key_exit_2(self):
        raw = json.dumps(breaker()).replace(
            '"remaining": 0' if False else '"remaining": 42',
            '"remaining": 0, "remaining": 100')
        code, report, stderr = self.run_cli(raw, queue())
        self.assertEqual((code, report["reason"]), (2, "duplicate_key"))
        self.assertEqual(stderr, "")

    def test_cli_g2_surrogate_exit_2_json_no_traceback(self):
        raw = json.dumps(queue([entry(10, "evt"), entry(20, "evt2")]))
        raw = raw.replace('"evt"', '"\\ud800"').replace(
            '"evt2"', '"\\ud800"')
        code, report, stderr = self.run_cli(breaker(), raw)
        self.assertEqual((code, report["reason"]), (2, "invalid_string"))
        self.assertFalse(report["signal_sent"])
        self.assertEqual(stderr, "")

    def test_cli_g3_huge_int_exit_2_json_no_traceback(self):
        raw = json.dumps(breaker()).replace(
            '"github_attempts": 12',
            '"github_attempts": %s' % ("9" * 5000))
        code, report, stderr = self.run_cli(raw, queue())
        self.assertEqual((code, report["reason"]), (2, "value_out_of_range"))
        self.assertEqual(stderr, "")

    def test_cli_g4_huge_tuning_exit_2(self):
        stale = breaker(observed_at=datetime(2020, 1, 1, tzinfo=timezone.utc))
        code, report, stderr = self.run_cli(
            stale, queue(), ("--max-age-seconds", "1e308"))
        self.assertEqual((code, report["reason"]), (2, "invalid_tuning"))
        self.assertEqual(stderr, "")
        code, report, stderr = self.run_cli(
            breaker(), queue(), ("--max-age-seconds", "-inf"))
        self.assertEqual((code, report["reason"]), (2, "invalid_tuning"))
        self.assertEqual(stderr, "")
        future = breaker(observed_at=datetime(2030, 1, 1, tzinfo=timezone.utc))
        code, report, stderr = self.run_cli(
            future, queue(), ("--future-skew-seconds", "1e308"))
        self.assertEqual((code, report["reason"]), (2, "invalid_tuning"))
        self.assertEqual(stderr, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
