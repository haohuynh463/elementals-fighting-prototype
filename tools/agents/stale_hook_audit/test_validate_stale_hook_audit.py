import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from validate_stale_hook_audit import classify, parse_snapshot_text  # noqa: E402


def base():
    return {
        "hook": {"polled_at": "2026-12-26T13:24:00+07:00",
                 "status_seq": 1268, "main_sha": "a" * 40,
                 "reason": "watchdog"},
        "observed": {"checked_at": "2026-12-26T13:24:00+07:00",
                     "status_seq": 1268, "main_sha": "a" * 40,
                     "open_prs": 1},
        "thresholds": {"max_payload_age_s": 600, "max_seq_lag": 10}}


class FreshStaleTest(unittest.TestCase):
    def test_fresh(self):
        result = classify(base())
        self.assertEqual(result["classification"], "fresh")
        self.assertEqual(result["writes"], 0)

    def test_stale_age_lag_main(self):
        payload = base()
        payload["hook"].update(
            polled_at="2026-12-26T07:03:00+07:00", status_seq=1128,
            main_sha="b" * 40)
        self.assertEqual(classify(payload)["classification"], "stale")
        payload = base()
        payload["hook"]["main_sha"] = "b" * 40
        self.assertEqual(classify(payload)["classification"], "stale")

    def test_boundaries(self):
        payload = base()  # age 600 fresh, 601 stale
        payload["observed"]["checked_at"] = "2026-12-26T13:34:00+07:00"
        self.assertEqual(classify(payload)["classification"], "fresh")
        payload["observed"]["checked_at"] = "2026-12-26T13:34:01+07:00"
        self.assertEqual(classify(payload)["classification"], "stale")
        payload = base()  # lag 10 fresh, 11 stale, negative stale
        payload["observed"]["status_seq"] = 1278
        self.assertEqual(classify(payload)["classification"], "fresh")
        payload["observed"]["status_seq"] = 1279
        self.assertEqual(classify(payload)["classification"], "stale")
        payload["observed"]["status_seq"] = 1267
        self.assertEqual(classify(payload)["classification"], "stale")


class StrictSchemaTest(unittest.TestCase):
    """QA FAIL 8089916578 mục 2: input biên phải fail-closed."""

    def assert_invalid(self, payload):
        result = classify(payload)
        self.assertEqual(result["classification"], "invalid", payload)
        self.assertEqual(result["writes"], 0)

    def test_extra_nested_keys(self):
        for section in ("hook", "observed", "thresholds"):
            payload = base()
            payload[section]["extra"] = 1
            self.assert_invalid(payload)
        payload = base()
        payload["extra"] = {}
        self.assert_invalid(payload)

    def test_missing_nested_keys(self):
        for section, key in (("hook", "reason"), ("observed", "open_prs"),
                             ("thresholds", "max_seq_lag")):
            payload = base()
            del payload[section][key]
            self.assert_invalid(payload)

    def test_reason_control_and_surrogate(self):
        for reason in ("watch\x00dog", "watch\ndog", "watch\tdog",
                       "watch\ud800dog", "", "   ", None, 7):
            payload = base()
            payload["hook"]["reason"] = reason
            self.assert_invalid(payload)

    def test_watchdog_checked_at_absent_vs_null_empty(self):
        payload = base()  # absent: falls back to polled_at, fresh
        self.assertEqual(classify(payload)["classification"], "fresh")
        payload["hook"]["watchdog_checked_at"] = \
            "2026-12-26T13:24:00+07:00"
        self.assertEqual(classify(payload)["classification"], "fresh")
        for value in (None, "", "   ", 0, True, "not-a-time",
                      "2026-12-26T13:24:00"):  # naive
            payload = base()
            payload["hook"]["watchdog_checked_at"] = value
            self.assert_invalid(payload)

    def test_wrong_types_and_huge(self):
        mutations = [
            ("hook", "status_seq", True), ("hook", "status_seq", 1.5),
            ("hook", "status_seq", -1),
            ("hook", "status_seq", 10 ** 30),
            ("observed", "open_prs", "1"),
            ("thresholds", "max_payload_age_s", -5),
            ("thresholds", "max_seq_lag", None),
            ("hook", "main_sha", "A" * 40),
            ("hook", "main_sha", "a" * 39),
            ("hook", "polled_at", "2026-12-26T13:24:00"),
        ]
        for section, key, value in mutations:
            payload = base()
            payload[section][key] = value
            self.assert_invalid(payload)
        self.assert_invalid(None)
        self.assert_invalid([])
        self.assert_invalid({"hook": {}, "observed": {},
                             "thresholds": {}})

    def test_surrogate_key_and_value(self):
        payload = base()
        payload["hook"]["rea\ud800son"] = payload["hook"].pop("reason")
        self.assert_invalid(payload)


class PreflightParseTest(unittest.TestCase):
    def test_duplicate_keys_rejected(self):
        with self.assertRaises(ValueError):
            parse_snapshot_text('{"hook": {}, "hook": {}}')
        with self.assertRaises(ValueError):
            parse_snapshot_text(
                '{"hook": {"reason": "a", "reason": "b"}}')

    def test_nan_infinity_deep_huge_rejected(self):
        for text in ('{"x": NaN}', '{"x": Infinity}',
                     "[" * 100 + "]" * 100, " " * 70000 + "{}"):
            with self.assertRaises(ValueError, msg=text[:30]):
                parse_snapshot_text(text)

    def test_roundtrip_fresh(self):
        import json
        payload = parse_snapshot_text(json.dumps(base()))
        self.assertEqual(classify(payload)["classification"], "fresh")
        self.assertEqual(copy.deepcopy(payload), base())


if __name__ == "__main__":
    unittest.main()
