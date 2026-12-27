#!/usr/bin/env python3
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from trial_freeze_validator import (
    FAIL_DEADLINE, classify_sample, evaluate_pilot, loads_strict,
    validate_manifest)

MANIFEST_PATH = (Path(__file__).resolve().parents[3]
                 / "docs/agents/trial-freeze-manifest-pilot20.json")
MANIFEST = loads_strict(MANIFEST_PATH.read_text(encoding="utf-8"))
HEAD = "a" * 40
MAIN = "b" * 40


def activated_manifest():
    m = copy.deepcopy(MANIFEST)
    m["status"] = "activated"
    m["freeze"].update({
        "exact_head": HEAD,
        "main_sha": MAIN,
        "tool_checksums_sha256": {
            "tools/agents/trial_freeze/trial_freeze_validator.py": "c" * 64,
        },
        "frozen_at": "2026-12-27T08:00:00+07:00",
    })
    m["phases"][0]["required_clean_samples"] = 3
    return m


def clean_sample(index=1, **overrides):
    sample = {
        "sample_id": "pilot-%02d" % index,
        "phase_id": "pilot_20",
        "role": "content",
        "event_id": "event-%02d" % index,
        "size_class": "M",
        "wake_source": "hook",
        "sentinel_enabled": False,
        "assignment_known_in_advance": False,
        "timestamps": {
            "assign_at": "2026-12-27T09:00:00+07:00",
            "signal_at": "2026-12-27T09:00:05+07:00",
            "pointer_at": "2026-12-27T09:00:10+07:00",
            "claim_at": "2026-12-27T09:00:40+07:00",
            "first_progress_at": "2026-12-27T09:01:00+07:00",
            "heartbeat_at": ["2026-12-27T09:03:00+07:00"],
            "done_at": "2026-12-27T09:05:00+07:00",
            "lead_response_at": "2026-12-27T09:05:30+07:00",
            "verdict_at": "2026-12-27T09:06:00+07:00",
        },
        "duplicate_claims": 0,
        "duplicate_prs": 0,
        "card_count_routine": 0,
        "continuation": "clean",
        "breaker": "closed",
        "exact_head": HEAD,
        "main_sha": MAIN,
    }
    sample.update(overrides)
    return sample


class ManifestTests(unittest.TestCase):
    def test_frozen_manifest_valid(self):
        self.assertEqual(validate_manifest(copy.deepcopy(MANIFEST)), [])

    def test_activated_manifest_valid(self):
        self.assertEqual(validate_manifest(activated_manifest()), [])

    def test_sentinel_on_rejected(self):
        m = copy.deepcopy(MANIFEST); m["sentinel_enabled"] = True
        self.assertIn("sentinel_must_be_disabled", validate_manifest(m))
        m = copy.deepcopy(MANIFEST); m["sentinel_enabled"] = 0
        self.assertIn("sentinel_must_be_disabled", validate_manifest(m))

    def test_official_percent_must_stay_null(self):
        for value in (100, 0, False):
            m = copy.deepcopy(MANIFEST); m["official_percent"] = value
            self.assertIn("official_percent_must_stay_null",
                          validate_manifest(m))

    def test_threshold_change_rejected(self):
        m = copy.deepcopy(MANIFEST)
        m["thresholds_seconds"]["pickup_max"] = 61
        self.assertIn("thresholds_changed", validate_manifest(m))

    def test_pilot_count_and_consecutive_locked(self):
        m = copy.deepcopy(MANIFEST)
        m["phases"][1]["required_clean_samples"] = 19
        self.assertIn("pilot_required_clean_samples_not_20",
                      validate_manifest(m))
        m = copy.deepcopy(MANIFEST); m["phases"][1]["consecutive"] = False
        self.assertIn("pilot_must_be_consecutive", validate_manifest(m))

    def test_fail_deadline_locked(self):
        # Canonical deadline: one-time extension to 2027-01-02 (final).
        self.assertEqual(FAIL_DEADLINE, "2027-01-02T18:00:00+07:00")
        self.assertEqual(MANIFEST["fail_deadline_unchanged"],
                         "2027-01-02T18:00:00+07:00")
        self.assertEqual(MANIFEST["fail_declaration"]["deadline"],
                         "2027-01-02T18:00:00+07:00")
        self.assertEqual(validate_manifest(copy.deepcopy(MANIFEST)), [])
        # Old deadline and any other date fail closed in both fields.
        for value in ("2026-12-30T18:00:00+07:00",
                      "2026-12-31T18:00:00+07:00"):
            m = copy.deepcopy(MANIFEST)
            m["fail_deadline_unchanged"] = value
            self.assertIn("fail_deadline_changed", validate_manifest(m))
            m = copy.deepcopy(MANIFEST)
            m["fail_declaration"]["deadline"] = value
            self.assertIn("fail_declaration_deadline_changed",
                          validate_manifest(m))

    def test_unknown_field_rejected(self):
        m = copy.deepcopy(MANIFEST); m["extra"] = 1
        self.assertTrue(any(e.startswith("manifest_unknown_fields")
                            for e in validate_manifest(m)))

    def test_start_gate_all_required(self):
        m = copy.deepcopy(MANIFEST)
        m["start_gate"]["requires_canary"] = False
        self.assertIn("start_gate_requires_canary_not_true",
                      validate_manifest(m))
        m = copy.deepcopy(MANIFEST); m["start_gate"]["requires_merge"] = 1
        self.assertIn("start_gate_requires_merge_not_true",
                      validate_manifest(m))

    def test_activated_freeze_requires_hex_and_checksums(self):
        m = copy.deepcopy(MANIFEST); m["status"] = "activated"
        errors = validate_manifest(m)
        self.assertIn("freeze_exact_head_not_40hex", errors)
        self.assertIn("freeze_checksums_missing", errors)


class F2NestedAllowlistTests(unittest.TestCase):
    """QA F2: unknown nested keys and nested rule tampering."""

    def assert_rejected(self, mutate):
        m = copy.deepcopy(MANIFEST); mutate(m)
        self.assertNotEqual(validate_manifest(m), [])

    def test_unknown_nested_keys_rejected_everywhere(self):
        for path in ("start_gate", "freeze", "dirty_sample_exclusion",
                     "fail_declaration", "clean_sample_rule",
                     "sample_template", "thresholds_seconds"):
            self.assert_rejected(
                lambda m, p=path: m[p].update({"extra": 1}))
            self.assert_rejected(
                lambda m, p=path: m[p].update({"sentinel_enabled": True}))
        self.assert_rejected(lambda m: m["phases"][0].update({"extra": 1}))
        self.assert_rejected(lambda m: m["phases"][1].update({"extra": 1}))
        self.assert_rejected(
            lambda m: m["sample_template"]["timestamps"].update(
                {"extra": "x"}))

    def test_nested_rule_tampering_rejected(self):
        cases = [
            lambda m: m["clean_sample_rule"].update(
                {"sentinel_enabled": True}),
            lambda m: m["clean_sample_rule"].update(
                {"duplicate_claims": 99}),
            lambda m: m["clean_sample_rule"].update(
                {"duplicate_claims": False}),
            lambda m: m["clean_sample_rule"].update({"breaker": "open"}),
            lambda m: m["sample_template"].update(
                {"sentinel_enabled": True}),
            lambda m: m["sample_template"].update({"duplicate_prs": 1}),
            lambda m: m["dirty_sample_exclusion"].update({"reasons": []}),
            lambda m: m["dirty_sample_exclusion"].update(
                {"reasons": m["dirty_sample_exclusion"]["reasons"][:-1]}),
            lambda m: m["fail_declaration"].update(
                {"no_self_merge": False}),
            lambda m: m["fail_declaration"].update(
                {"no_self_verdict": False}),
            lambda m: m["fail_declaration"].update(
                {"official_percent_stays_null_until_independent_qa_pass":
                 False}),
            lambda m: m["freeze"].update({"activation_rule": "anything"}),
            lambda m: m["phases"][0].update(
                {"required_clean_samples_rule": "anything"}),
            lambda m: m["phases"][0].update(
                {"required_clean_samples": 3}),
        ]
        for mutate in cases:
            self.assert_rejected(mutate)


class F3DuplicateJsonKeyTests(unittest.TestCase):
    """QA F3: duplicate JSON keys rejected at every level."""

    def test_duplicate_top_level_rejected(self):
        text = MANIFEST_PATH.read_text(encoding="utf-8")
        for prefix in ('{"official_percent":100,', '{"status":"activated",'):
            with self.assertRaises(ValueError):
                loads_strict(prefix + text[1:])

    def test_duplicate_nested_rejected(self):
        with self.assertRaises(ValueError):
            loads_strict('{"freeze":{"exact_head":null,"exact_head":"x"}}')
        with self.assertRaises(ValueError):
            loads_strict('{"samples":[{"sample_id":"a","sample_id":"b"}]}')

    def test_nan_inf_rejected(self):
        for text in ('{"x":NaN}', '{"x":Infinity}', '{"x":-Infinity}'):
            with self.assertRaises(ValueError):
                loads_strict(text)

    def test_cli_rejects_duplicate_key_file(self):
        text = MANIFEST_PATH.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            path.write_text('{"official_percent":100,' + text[1:],
                            encoding="utf-8")
            proc = subprocess.run(
                [sys.executable,
                 str(Path(__file__).with_name("trial_freeze_validator.py")),
                 str(path)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertIn('"ok": false', proc.stdout)


class F4RobustnessTests(unittest.TestCase):
    """QA F4: wrong types fail closed, never raise."""

    def test_wrong_type_size_and_wake(self):
        for field, value in (("size_classes", 123),
                             ("wake_sources", 123),
                             ("size_classes", "SML"),
                             ("wake_sources", "hook"),
                             ("size_classes", ["S", "M"]),
                             ("size_classes", None)):
            m = copy.deepcopy(MANIFEST); m[field] = value
            self.assertNotEqual(validate_manifest(m), [], (field, value))

    def test_thresholds_strict_int(self):
        for value in (60.0, True, "60", None, 10 ** 40):
            m = copy.deepcopy(MANIFEST)
            m["thresholds_seconds"]["pickup_max"] = value
            self.assertIn("thresholds_changed", validate_manifest(m),
                          repr(value))

    def test_wrong_type_nested_objects(self):
        for field in ("start_gate", "freeze", "phases",
                      "thresholds_seconds", "sample_template",
                      "clean_sample_rule", "dirty_sample_exclusion",
                      "fail_declaration"):
            for value in (123, "x", [], None, True):
                m = copy.deepcopy(MANIFEST); m[field] = value
                self.assertNotEqual(validate_manifest(m), [],
                                    (field, value))
        self.assertEqual(validate_manifest(123), ["manifest_not_object"])
        self.assertEqual(validate_manifest(None), ["manifest_not_object"])
        self.assertEqual(validate_manifest("x"), ["manifest_not_object"])

    def test_version_and_counts_strict_int(self):
        for value in (True, 1.0, "1", 10 ** 40):
            m = copy.deepcopy(MANIFEST); m["manifest_version"] = value
            self.assertIn("manifest_version_not_1", validate_manifest(m))
        m = copy.deepcopy(MANIFEST)
        m["phases"][1]["required_clean_samples"] = 20.0
        self.assertIn("pilot_required_clean_samples_not_20",
                      validate_manifest(m))


class SampleTests(unittest.TestCase):
    def setUp(self):
        self.manifest = activated_manifest()

    def test_clean_sample(self):
        clean, reasons = classify_sample(clean_sample(), self.manifest)
        self.assertTrue(clean, reasons)

    def test_pickup_over_60_dirty(self):
        s = clean_sample()
        s["timestamps"]["claim_at"] = "2026-12-27T09:01:01+07:00"
        clean, reasons = classify_sample(s, self.manifest)
        self.assertFalse(clean)
        self.assertIn("pickup_over_threshold", reasons)

    def test_lead_response_over_60_dirty(self):
        s = clean_sample()
        s["timestamps"]["lead_response_at"] = "2026-12-27T09:06:01+07:00"
        clean, reasons = classify_sample(s, self.manifest)
        self.assertFalse(clean)
        self.assertIn("lead_response_over_threshold", reasons)

    def test_heartbeat_gap_over_300_dirty(self):
        s = clean_sample(); s["timestamps"]["heartbeat_at"] = []
        s["timestamps"]["done_at"] = "2026-12-27T09:06:00+07:00"
        clean, reasons = classify_sample(s, self.manifest)
        self.assertFalse(clean)
        self.assertIn("heartbeat_gap_over_threshold", reasons)

    def test_duplicate_card_continuation_breaker_dirty(self):
        for field, value, reason in (
                ("duplicate_claims", 1, "duplicate_claim"),
                ("duplicate_prs", 1, "duplicate_pr"),
                ("card_count_routine", 1, "routine_card"),
                ("continuation", "dirty", "continuation_not_clean"),
                ("breaker", "open", "breaker_not_closed"),
                ("sentinel_enabled", True, "sentinel_enabled"),
                ("assignment_known_in_advance", True,
                 "assignment_known_in_advance"),
                ("size_class", "XL", "unknown_size_class"),
                ("wake_source", "chat", "unknown_wake_source")):
            clean, reasons = classify_sample(
                clean_sample(**{field: value}), self.manifest)
            self.assertFalse(clean, field); self.assertIn(reason, reasons)

    def test_bool_counter_dirty(self):
        clean, reasons = classify_sample(
            clean_sample(duplicate_claims=False), self.manifest)
        self.assertFalse(clean); self.assertIn("duplicate_claim", reasons)

    def test_non_monotonic_and_naive_timestamp_dirty(self):
        s = clean_sample()
        s["timestamps"]["signal_at"] = "2026-12-27T08:59:00+07:00"
        clean, reasons = classify_sample(s, self.manifest)
        self.assertFalse(clean)
        self.assertIn("timestamps_not_monotonic", reasons)
        s = clean_sample()
        s["timestamps"]["claim_at"] = "2026-12-27T09:00:40"
        clean, reasons = classify_sample(s, self.manifest)
        self.assertFalse(clean)
        self.assertIn("missing_or_invalid_field", reasons)

    # F4 sample robustness.
    def test_unknown_timestamp_key_dirty(self):
        s = clean_sample(); s["timestamps"]["extra_at"] = \
            "2026-12-27T09:04:00+07:00"
        clean, reasons = classify_sample(s, self.manifest)
        self.assertFalse(clean)
        self.assertIn("missing_or_invalid_field", reasons)

    def test_heartbeat_not_strictly_increasing_dirty(self):
        s = clean_sample()
        s["timestamps"]["heartbeat_at"] = ["2026-12-27T09:03:00+07:00",
                                           "2026-12-27T09:03:00+07:00"]
        clean, reasons = classify_sample(s, self.manifest)
        self.assertFalse(clean)
        self.assertIn("timestamps_not_monotonic", reasons)

    def test_control_and_surrogate_ids_dirty(self):
        for field, value in (("sample_id", "pilot-\x01"),
                             ("sample_id", "pilot-\ud800"),
                             ("role", "con\x7ftent"),
                             ("event_id", "event-\udfff")):
            clean, reasons = classify_sample(
                clean_sample(**{field: value}), self.manifest)
            self.assertFalse(clean, (field, repr(value)))
            self.assertIn("missing_or_invalid_field", reasons)

    def test_wrong_type_sample_fields_dirty_not_raise(self):
        for overrides in ({"size_class": ["M"]}, {"wake_source": {}},
                          {"timestamps": 123}, {"sample_id": ["x"]},
                          {"exact_head": 123}, {"duplicate_claims": "0"}):
            clean, _ = classify_sample(
                clean_sample(**overrides), self.manifest)
            self.assertFalse(clean, overrides)
        self.assertFalse(classify_sample(123, self.manifest)[0])
        self.assertFalse(classify_sample(clean_sample(), 123)[0])


class F1ActivationGateTests(unittest.TestCase):
    """QA F1: no pilot pass before activation/freeze."""

    def test_frozen_not_started_never_passes(self):
        samples = [clean_sample(i, exact_head=None, main_sha=None)
                   for i in range(1, 21)]
        result = evaluate_pilot(samples, copy.deepcopy(MANIFEST))
        self.assertFalse(result["pass"])
        self.assertEqual(result["current_streak"], 0)
        self.assertIn("manifest_not_activated", result["manifest_errors"])

    def test_garbage_head_never_passes(self):
        samples = [clean_sample(i, exact_head="garbage", main_sha="../x")
                   for i in range(1, 21)]
        result = evaluate_pilot(samples, copy.deepcopy(MANIFEST))
        self.assertFalse(result["pass"])
        result = evaluate_pilot(samples, activated_manifest())
        self.assertFalse(result["pass"])
        self.assertEqual(result["current_streak"], 0)

    def test_freeze_mismatch_dirty(self):
        clean, reasons = classify_sample(
            clean_sample(exact_head="d" * 40), activated_manifest())
        self.assertFalse(clean); self.assertIn("freeze_mismatch", reasons)
        clean, reasons = classify_sample(
            clean_sample(main_sha=None), activated_manifest())
        self.assertFalse(clean); self.assertIn("freeze_mismatch", reasons)

    def test_assign_before_or_at_frozen_at_dirty(self):
        for assign in ("2026-12-27T07:59:59+07:00",
                       "2026-12-27T08:00:00+07:00"):
            s = clean_sample()
            # Shift the whole sample before/at the freeze instant.
            s["timestamps"] = {
                "assign_at": assign,
                "signal_at": assign, "pointer_at": assign,
                "claim_at": assign, "first_progress_at": assign,
                "heartbeat_at": [], "done_at": assign,
                "lead_response_at": assign, "verdict_at": assign,
            }
            clean, reasons = classify_sample(s, activated_manifest())
            self.assertFalse(clean, assign)
            self.assertIn("missing_or_invalid_field", reasons)


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.manifest = activated_manifest()

    def test_twenty_consecutive_clean_pass(self):
        result = evaluate_pilot(
            [clean_sample(i) for i in range(1, 21)], self.manifest)
        self.assertTrue(result["pass"])
        self.assertEqual(result["current_streak"], 20)
        self.assertIsNone(result["official_percent"])

    def test_nineteen_clean_not_pass(self):
        result = evaluate_pilot(
            [clean_sample(i) for i in range(1, 20)], self.manifest)
        self.assertFalse(result["pass"])
        self.assertEqual(result["current_streak"], 19)

    def test_dirty_resets_streak_and_is_excluded(self):
        samples = [clean_sample(i) for i in range(1, 20)]
        samples.append(clean_sample(20, duplicate_claims=1))
        samples.append(clean_sample(21))
        result = evaluate_pilot(samples, self.manifest)
        self.assertFalse(result["pass"])
        self.assertEqual(result["current_streak"], 1)
        self.assertEqual(result["excluded"][0]["sample_id"], "pilot-20")

    def test_duplicate_sample_id_dirty(self):
        result = evaluate_pilot(
            [clean_sample(1), clean_sample(1)], self.manifest)
        self.assertFalse(result["pass"])
        self.assertIn("duplicate_sample_id",
                      result["excluded"][0]["reasons"])

    def test_wrong_type_samples_not_pass(self):
        for samples in (None, "x", {"a": 1}, 123):
            result = evaluate_pilot(samples, self.manifest)
            self.assertFalse(result["pass"], repr(samples))


class ResidualQaFailTests(unittest.TestCase):
    """QA FAIL 8093168517: surrogate unknown keys + timestamp format."""

    def _run_cli(self, manifest):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            # ensure_ascii=True writes the surrogate as a \ud800 escape,
            # exactly the JSON input QA probed.
            path.write_text(json.dumps(manifest), encoding="utf-8")
            return subprocess.run(
                [sys.executable,
                 str(Path(__file__).with_name("trial_freeze_validator.py")),
                 str(path)], capture_output=True, text=True)

    def test_cli_unknown_surrogate_key_top_and_nested_exit2(self):
        for label, mutate in (
                ("manifest", lambda m: m.update({"\ud800": 1})),
                ("start_gate",
                 lambda m: m["start_gate"].update({"\ud800": 1})),
                ("freeze", lambda m: m["freeze"].update({"\udfff": 1}))):
            m = copy.deepcopy(MANIFEST); mutate(m)
            proc = self._run_cli(m)
            self.assertEqual(proc.returncode, 2, (label, proc.stderr))
            self.assertEqual(proc.stderr, "", label)
            payload = json.loads(proc.stdout)
            self.assertFalse(payload["ok"], label)
            self.assertTrue(
                any("unknown_fields:" in e and "\\ud8" in e
                    or "unknown_fields:" in e and "\\udf" in e
                    for e in payload["errors"]),
                (label, payload["errors"]))
            # Error strings themselves must be UTF-8 encodable.
            for error in payload["errors"]:
                error.encode("utf-8")

    def test_cli_surrogate_status_and_duplicate_key_exit2(self):
        m = copy.deepcopy(MANIFEST); m["status"] = "\ud800"
        proc = self._run_cli(m)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertFalse(json.loads(proc.stdout)["ok"])
        with self.assertRaises(ValueError) as ctx:
            loads_strict('{"\\ud800":1,"\\ud800":2}')
        str(ctx.exception).encode("utf-8")
        self.assertIn("\\ud800", str(ctx.exception))

    def test_timestamp_separator_allowlist_dirty(self):
        manifest = activated_manifest()
        for separator in ("X", "_", " "):
            s = clean_sample()
            s["timestamps"] = {
                key: ([] if key == "heartbeat_at"
                      else value.replace("T", separator))
                for key, value in s["timestamps"].items()}
            clean, reasons = classify_sample(s, manifest)
            self.assertFalse(clean, separator)
            self.assertIn("missing_or_invalid_field", reasons)
            # A single bad separator (incl. heartbeat/frozen_at) is dirty.
            s = clean_sample()
            s["timestamps"]["heartbeat_at"] = [
                "2026-12-27%s09:03:00+07:00" % separator]
            clean, reasons = classify_sample(s, manifest)
            self.assertFalse(clean, separator)
            self.assertIn("missing_or_invalid_field", reasons)
            bad_freeze = activated_manifest()
            bad_freeze["freeze"]["frozen_at"] = \
                "2026-12-27%s08:00:00+07:00" % separator
            self.assertIn("freeze_frozen_at_invalid",
                          validate_manifest(bad_freeze))

    def test_timestamp_timezone_forms_still_clean(self):
        # Z form of the same instants (09:00+07:00 == 02:00Z) and a
        # fractional-seconds heartbeat stay clean.
        s = clean_sample()
        s["timestamps"] = {
            "assign_at": "2026-12-27T02:00:00Z",
            "signal_at": "2026-12-27T02:00:05Z",
            "pointer_at": "2026-12-27T02:00:10Z",
            "claim_at": "2026-12-27T02:00:40Z",
            "first_progress_at": "2026-12-27T02:01:00Z",
            "heartbeat_at": ["2026-12-27T02:03:00.500000Z"],
            "done_at": "2026-12-27T02:05:00Z",
            "lead_response_at": "2026-12-27T02:05:30Z",
            "verdict_at": "2026-12-27T02:06:00Z",
        }
        clean, reasons = classify_sample(s, activated_manifest())
        self.assertTrue(clean, reasons)
        # Naive / offset-without-colon forms are not allowlisted.
        for bad in ("2026-12-27T09:00:40",
                    "2026-12-27T09:00:40+0700",
                    "2026-12-27T09:00:40+07"):
            s = clean_sample(); s["timestamps"]["claim_at"] = bad
            clean, reasons = classify_sample(s, activated_manifest())
            self.assertFalse(clean, bad)
            self.assertIn("missing_or_invalid_field", reasons)


if __name__ == "__main__":
    unittest.main()
