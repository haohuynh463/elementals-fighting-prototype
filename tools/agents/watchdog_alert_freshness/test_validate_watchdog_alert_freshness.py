#!/usr/bin/env python3
"""Tests for validate_watchdog_alert_freshness.py (Issue #259)."""

import copy
import json
import random
import subprocess
import sys
import unittest
from pathlib import Path

VALIDATOR = Path(__file__).with_name("validate_watchdog_alert_freshness.py")


def snapshot(**overrides):
    data = {
        "alert": {
            "checked_at": "2026-12-26T13:55:00+07:00",
            "status_seq": 1281,
            "reason": "watchdog_silent",
            "alerts": [
                {"alert_key": "presentation-silent",
                 "event_id": "presentation-example-20261226-1402"}
            ],
        },
        "current": {
            "checked_at": "2026-12-26T13:56:00+07:00",
            "status_seq": 1281,
            "active_event_ids": ["presentation-example-20261226-1402"],
        },
    }
    for key, value in overrides.items():
        data[key] = value
    return data


def run_raw(raw):
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    proc = subprocess.run(
        [sys.executable, str(VALIDATOR)],
        input=raw, capture_output=True, timeout=30,
    )
    return proc


def run(data):
    return run_raw(json.dumps(data))


def report(proc):
    lines = proc.stdout.decode("utf-8").strip().splitlines()
    assert len(lines) == 1, proc.stdout
    assert b"Traceback" not in proc.stderr, proc.stderr
    parsed = json.loads(lines[0])
    assert parsed["writes"] == 0
    return parsed


def codes(proc):
    return {error["code"] for error in report(proc)["errors"]}


class ClassificationTests(unittest.TestCase):
    def test_actionable_same_seq_within_60s_event_active(self):
        proc = run(snapshot())
        self.assertEqual(proc.returncode, 0)
        result = report(proc)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["classification"], "actionable")
        self.assertTrue(result["actionable"])
        self.assertEqual(result["alert_age_s"], 60)
        self.assertEqual(result["max_alert_age_s"], 900)
        self.assertEqual(
            result["actionable_alert_keys"], ["presentation-silent"]
        )

    def test_real_incident_stale_replay(self):
        # Anonymised real case: alert seq1131 checked 07:18 delivered
        # against current seq1281 at 13:56 must be stale_replay.
        data = snapshot()
        data["alert"]["checked_at"] = "2026-12-26T07:18:00+07:00"
        data["alert"]["status_seq"] = 1131
        data["current"]["checked_at"] = "2026-12-26T13:56:00+07:00"
        data["current"]["status_seq"] = 1281
        proc = run(data)
        self.assertEqual(proc.returncode, 0)
        result = report(proc)
        self.assertEqual(result["classification"], "stale_replay")
        self.assertFalse(result["actionable"])
        self.assertEqual(result["reasons"], ["seq_behind", "age_exceeded"])
        self.assertEqual(result["alerts"][0]["classification"], "stale_replay")

    def test_stale_by_seq_only(self):
        data = snapshot()
        data["alert"]["status_seq"] = 1280
        proc = run(data)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(report(proc)["classification"], "stale_replay")
        self.assertEqual(report(proc)["reasons"], ["seq_behind"])

    def test_stale_by_age_only(self):
        data = snapshot()
        data["alert"]["checked_at"] = "2026-12-26T13:40:59+07:00"
        proc = run(data)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(report(proc)["classification"], "stale_replay")
        self.assertEqual(report(proc)["reasons"], ["age_exceeded"])

    def test_age_exactly_max_is_actionable(self):
        data = snapshot()
        data["alert"]["checked_at"] = "2026-12-26T13:41:00+07:00"
        proc = run(data)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(report(proc)["classification"], "actionable")

    def test_custom_max_alert_age(self):
        data = snapshot(max_alert_age_s=30)
        proc = run(data)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(report(proc)["classification"], "stale_replay")

    def test_superseded_event_not_active(self):
        data = snapshot()
        data["current"]["active_event_ids"] = ["other-event-20261226-1402"]
        proc = run(data)
        self.assertEqual(proc.returncode, 0)
        result = report(proc)
        self.assertEqual(result["classification"], "superseded")
        self.assertFalse(result["actionable"])
        self.assertEqual(result["actionable_alert_keys"], [])

    def test_mixed_alerts_actionable_wins(self):
        data = snapshot()
        data["alert"]["alerts"].append(
            {"alert_key": "old-silent", "event_id": "old-event-1"}
        )
        proc = run(data)
        self.assertEqual(proc.returncode, 0)
        result = report(proc)
        self.assertEqual(result["classification"], "actionable")
        self.assertEqual(
            [item["classification"] for item in result["alerts"]],
            ["actionable", "superseded"],
        )

    def test_stale_takes_precedence_over_superseded(self):
        data = snapshot()
        data["alert"]["status_seq"] = 1000
        data["current"]["active_event_ids"] = ["other-event-1"]
        proc = run(data)
        self.assertEqual(report(proc)["classification"], "stale_replay")

    def test_seq_ahead_is_inconsistent_fail_closed(self):
        data = snapshot()
        data["alert"]["status_seq"] = 1282
        proc = run(data)
        self.assertEqual(proc.returncode, 2)
        result = report(proc)
        self.assertEqual(result["status"], "fail_closed")
        self.assertEqual(result["classification"], "inconsistent")
        self.assertFalse(result["actionable"])
        self.assertIn("alert_seq_ahead_of_current", codes(proc))

    def test_future_checked_at_is_inconsistent_fail_closed(self):
        data = snapshot()
        data["alert"]["checked_at"] = "2026-12-26T13:57:00+07:00"
        proc = run(data)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(report(proc)["classification"], "inconsistent")
        self.assertIn("alert_checked_at_in_future", codes(proc))

    def test_zulu_and_offset_timestamps(self):
        data = snapshot()
        data["alert"]["checked_at"] = "2026-12-26T06:55:00Z"
        proc = run(data)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(report(proc)["classification"], "actionable")


class InvalidInputTests(unittest.TestCase):
    def assert_invalid(self, data, expected_code):
        proc = run(data)
        self.assertEqual(proc.returncode, 2, proc.stdout)
        result = report(proc)
        self.assertEqual(result["status"], "fail_closed")
        self.assertFalse(result["actionable"])
        self.assertIn(expected_code, codes(proc))

    def test_unknown_and_missing_fields(self):
        data = snapshot()
        data["extra"] = 1
        self.assert_invalid(data, "unknown_field")
        data = snapshot()
        del data["alert"]["reason"]
        self.assert_invalid(data, "missing_field")
        data = snapshot()
        data["alert"]["alerts"][0]["extra"] = 1
        self.assert_invalid(data, "unknown_field")
        data = snapshot()
        del data["current"]
        self.assert_invalid(data, "missing_field")

    def test_bool_is_not_int(self):
        data = snapshot()
        data["alert"]["status_seq"] = True
        self.assert_invalid(data, "invalid_status_seq")
        data = snapshot(max_alert_age_s=True)
        self.assert_invalid(data, "invalid_max_alert_age_s")

    def test_negative_and_huge_seq(self):
        data = snapshot()
        data["current"]["status_seq"] = -1
        self.assert_invalid(data, "invalid_status_seq")
        data = snapshot()
        data["alert"]["status_seq"] = 10**18 + 1
        self.assert_invalid(data, "invalid_status_seq")
        data = snapshot()
        data["alert"]["status_seq"] = 10**19
        self.assert_invalid(data, "invalid_number")

    def test_max_age_bounds(self):
        self.assert_invalid(snapshot(max_alert_age_s=0),
                            "invalid_max_alert_age_s")
        self.assert_invalid(snapshot(max_alert_age_s=10**9),
                            "invalid_max_alert_age_s")
        self.assert_invalid(snapshot(max_alert_age_s="900"),
                            "invalid_max_alert_age_s")

    def test_naive_and_garbage_timestamps(self):
        data = snapshot()
        data["alert"]["checked_at"] = "2026-12-26T13:55:00"
        self.assert_invalid(data, "invalid_checked_at")
        data = snapshot()
        data["current"]["checked_at"] = "not-a-time"
        self.assert_invalid(data, "invalid_checked_at")
        data = snapshot()
        data["alert"]["checked_at"] = " 2026-12-26T13:55:00+07:00"
        self.assert_invalid(data, "invalid_checked_at")

    def test_duplicate_alert_key(self):
        data = snapshot()
        data["alert"]["alerts"].append(
            {"alert_key": "presentation-silent", "event_id": "other-1"}
        )
        self.assert_invalid(data, "duplicate_alert_key")

    def test_empty_alerts(self):
        data = snapshot()
        data["alert"]["alerts"] = []
        self.assert_invalid(data, "invalid_alerts")

    def test_active_event_ids_duplicate_empty_wrong_type(self):
        data = snapshot()
        data["current"]["active_event_ids"] = ["event-1", "event-1"]
        self.assert_invalid(data, "duplicate_active_event_id")
        data = snapshot()
        data["current"]["active_event_ids"] = []
        self.assert_invalid(data, "invalid_active_event_ids")
        data = snapshot()
        data["current"]["active_event_ids"] = "event-1"
        self.assert_invalid(data, "invalid_type")
        data = snapshot()
        data["current"]["active_event_ids"] = [123]
        self.assert_invalid(data, "invalid_active_event_id")

    def test_bad_tokens(self):
        data = snapshot()
        data["alert"]["reason"] = "watchdog silent"
        self.assert_invalid(data, "invalid_reason")
        data = snapshot()
        data["alert"]["alerts"][0]["event_id"] = ""
        self.assert_invalid(data, "invalid_event_id")
        data = snapshot()
        data["alert"]["alerts"][0]["alert_key"] = "key\u200bzero"
        self.assert_invalid(data, "invalid_alert_key")

    def test_top_level_not_object(self):
        self.assert_invalid([1, 2], "invalid_type")
        self.assert_invalid("text", "invalid_type")


class RawInputTests(unittest.TestCase):
    def assert_raw_invalid(self, raw, expected_code):
        proc = run_raw(raw)
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertEqual(report(proc)["status"], "fail_closed")
        self.assertIn(expected_code, codes(proc))

    def test_duplicate_json_key(self):
        self.assert_raw_invalid(
            '{"alert": {}, "alert": {}, "current": {}}', "duplicate_key"
        )

    def test_nan_and_infinity(self):
        self.assert_raw_invalid('{"max_alert_age_s": NaN}', "invalid_number")
        self.assert_raw_invalid(
            '{"max_alert_age_s": Infinity}', "invalid_number"
        )
        self.assert_raw_invalid(
            '{"max_alert_age_s": -Infinity}', "invalid_number"
        )

    def test_float_rejected(self):
        self.assert_raw_invalid(
            '{"max_alert_age_s": 900.0}', "invalid_number"
        )

    def test_huge_int_literal(self):
        self.assert_raw_invalid(
            '{"max_alert_age_s": %s}' % ("9" * 40), "invalid_number"
        )

    def test_non_utf8_and_empty_and_garbage(self):
        self.assert_raw_invalid(b"\xff\xfe{}", "invalid_encoding")
        self.assert_raw_invalid(b"", "empty_input")
        self.assert_raw_invalid(b"   ", "empty_input")
        self.assert_raw_invalid(b"{not json", "invalid_json")

    def test_deep_nesting(self):
        self.assert_raw_invalid("[" * 100 + "]" * 100, "nesting_too_deep")

    def test_oversized_input(self):
        self.assert_raw_invalid(b" " * 1_000_001, "input_too_large")

    def test_missing_file_and_bad_args(self):
        proc = subprocess.run(
            [sys.executable, str(VALIDATOR), "--file", "/nonexistent/x.json"],
            capture_output=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("unreadable_input", codes(proc))
        proc = subprocess.run(
            [sys.executable, str(VALIDATOR), "--bogus"],
            capture_output=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid_arguments", codes(proc))


class MutationFuzzTests(unittest.TestCase):
    def test_mutations_never_crash_or_false_actionable(self):
        rng = random.Random(20261226)
        base = snapshot()
        mutations = []

        def mutate(value, depth=0):
            value = copy.deepcopy(value)
            choices = ["delete", "replace", "duplicate", "negate"]
            if depth > 3:
                choices = ["replace"]
            action = rng.choice(choices)
            if isinstance(value, dict) and value:
                key = rng.choice(list(value))
                if action == "delete":
                    del value[key]
                elif action == "duplicate" and isinstance(value[key], list):
                    value[key] = value[key] + value[key]
                elif action == "negate" and isinstance(value[key], int):
                    value[key] = -value[key]
                else:
                    value[key] = mutate(value[key], depth + 1) \
                        if isinstance(value[key], (dict, list)) \
                        else rng.choice([None, True, -1, "", "x", 10**20])
            elif isinstance(value, list) and value:
                index = rng.randrange(len(value))
                if action == "delete":
                    value.pop(index)
                elif action == "duplicate":
                    value.append(copy.deepcopy(value[index]))
                else:
                    value[index] = mutate(value[index], depth + 1) \
                        if isinstance(value[index], (dict, list)) \
                        else rng.choice([None, False, 0, "", "y"])
            return value

        for _ in range(60):
            mutations.append(mutate(base))
        for mutated in mutations:
            proc = run(mutated)
            self.assertIn(proc.returncode, (0, 2), proc.stdout)
            result = report(proc)
            if result["actionable"]:
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(result["classification"], "actionable")
                self.assertEqual(result["errors"], [])
            if proc.returncode == 2:
                self.assertEqual(result["status"], "fail_closed")
                self.assertFalse(result["actionable"])


if __name__ == "__main__":
    unittest.main()
