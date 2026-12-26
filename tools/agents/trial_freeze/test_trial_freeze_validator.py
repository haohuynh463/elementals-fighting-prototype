#!/usr/bin/env python3
import copy
import json
import unittest
from pathlib import Path

from trial_freeze_validator import classify_sample, evaluate_pilot, validate_manifest

MANIFEST = json.loads(
    (Path(__file__).resolve().parents[3]
     / "docs/agents/trial-freeze-manifest-pilot20.json").read_text(encoding="utf-8"))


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
        "exact_head": None,
        "main_sha": None,
    }
    sample.update(overrides)
    return sample


class ManifestTests(unittest.TestCase):
    def test_frozen_manifest_valid(self):
        self.assertEqual(validate_manifest(copy.deepcopy(MANIFEST)), [])

    def test_sentinel_on_rejected(self):
        m = copy.deepcopy(MANIFEST); m["sentinel_enabled"] = True
        self.assertIn("sentinel_must_be_disabled", validate_manifest(m))

    def test_official_percent_must_stay_null(self):
        m = copy.deepcopy(MANIFEST); m["official_percent"] = 100
        self.assertIn("official_percent_must_stay_null", validate_manifest(m))

    def test_threshold_change_rejected(self):
        m = copy.deepcopy(MANIFEST); m["thresholds_seconds"]["pickup_max"] = 61
        self.assertIn("thresholds_changed", validate_manifest(m))

    def test_pilot_count_and_consecutive_locked(self):
        m = copy.deepcopy(MANIFEST); m["phases"][1]["required_clean_samples"] = 19
        self.assertIn("pilot_required_clean_samples_not_20", validate_manifest(m))
        m = copy.deepcopy(MANIFEST); m["phases"][1]["consecutive"] = False
        self.assertIn("pilot_must_be_consecutive", validate_manifest(m))

    def test_fail_deadline_locked(self):
        m = copy.deepcopy(MANIFEST); m["fail_deadline_unchanged"] = "2026-12-31T18:00:00+07:00"
        self.assertIn("fail_deadline_changed", validate_manifest(m))

    def test_unknown_field_rejected(self):
        m = copy.deepcopy(MANIFEST); m["extra"] = 1
        self.assertTrue(any(e.startswith("manifest_unknown_fields")
                            for e in validate_manifest(m)))

    def test_start_gate_all_required(self):
        m = copy.deepcopy(MANIFEST); m["start_gate"]["requires_canary"] = False
        self.assertIn("start_gate_requires_canary_not_true", validate_manifest(m))

    def test_activated_freeze_requires_hex_and_checksums(self):
        m = copy.deepcopy(MANIFEST); m["status"] = "activated"
        errors = validate_manifest(m)
        self.assertIn("freeze_exact_head_not_40hex", errors)
        self.assertIn("freeze_checksums_missing", errors)


class SampleTests(unittest.TestCase):
    def test_clean_sample(self):
        clean, reasons = classify_sample(clean_sample(), MANIFEST)
        self.assertTrue(clean, reasons)

    def test_pickup_over_60_dirty(self):
        s = clean_sample(); s["timestamps"]["claim_at"] = "2026-12-27T09:01:01+07:00"
        clean, reasons = classify_sample(s, MANIFEST)
        self.assertFalse(clean); self.assertIn("pickup_over_threshold", reasons)

    def test_lead_response_over_60_dirty(self):
        s = clean_sample(); s["timestamps"]["lead_response_at"] = "2026-12-27T09:06:01+07:00"
        clean, reasons = classify_sample(s, MANIFEST)
        self.assertFalse(clean); self.assertIn("lead_response_over_threshold", reasons)

    def test_heartbeat_gap_over_300_dirty(self):
        s = clean_sample(); s["timestamps"]["heartbeat_at"] = []
        s["timestamps"]["done_at"] = "2026-12-27T09:06:00+07:00"
        clean, reasons = classify_sample(s, MANIFEST)
        self.assertFalse(clean); self.assertIn("heartbeat_gap_over_threshold", reasons)

    def test_duplicate_card_continuation_breaker_dirty(self):
        for field, value, reason in (
                ("duplicate_claims", 1, "duplicate_claim"),
                ("duplicate_prs", 1, "duplicate_pr"),
                ("card_count_routine", 1, "routine_card"),
                ("continuation", "dirty", "continuation_not_clean"),
                ("breaker", "open", "breaker_not_closed"),
                ("sentinel_enabled", True, "sentinel_enabled"),
                ("assignment_known_in_advance", True, "assignment_known_in_advance"),
                ("size_class", "XL", "unknown_size_class"),
                ("wake_source", "chat", "unknown_wake_source")):
            clean, reasons = classify_sample(clean_sample(**{field: value}), MANIFEST)
            self.assertFalse(clean, field); self.assertIn(reason, reasons)

    def test_bool_counter_dirty(self):
        clean, reasons = classify_sample(clean_sample(duplicate_claims=False), MANIFEST)
        self.assertFalse(clean); self.assertIn("duplicate_claim", reasons)

    def test_non_monotonic_and_naive_timestamp_dirty(self):
        s = clean_sample(); s["timestamps"]["signal_at"] = "2026-12-27T08:59:00+07:00"
        clean, reasons = classify_sample(s, MANIFEST)
        self.assertFalse(clean); self.assertIn("timestamps_not_monotonic", reasons)
        s = clean_sample(); s["timestamps"]["claim_at"] = "2026-12-27T09:00:40"
        clean, reasons = classify_sample(s, MANIFEST)
        self.assertFalse(clean); self.assertIn("missing_or_invalid_field", reasons)


class PilotTests(unittest.TestCase):
    def test_twenty_consecutive_clean_pass(self):
        result = evaluate_pilot([clean_sample(i) for i in range(1, 21)], MANIFEST)
        self.assertTrue(result["pass"]); self.assertEqual(result["current_streak"], 20)
        self.assertIsNone(result["official_percent"])

    def test_nineteen_clean_not_pass(self):
        result = evaluate_pilot([clean_sample(i) for i in range(1, 20)], MANIFEST)
        self.assertFalse(result["pass"]); self.assertEqual(result["current_streak"], 19)

    def test_dirty_resets_streak_and_is_excluded(self):
        samples = [clean_sample(i) for i in range(1, 20)]
        samples.append(clean_sample(20, duplicate_claims=1))
        samples.append(clean_sample(21))
        result = evaluate_pilot(samples, MANIFEST)
        self.assertFalse(result["pass"]); self.assertEqual(result["current_streak"], 1)
        self.assertEqual(result["excluded"][0]["sample_id"], "pilot-20")

    def test_duplicate_sample_id_dirty(self):
        result = evaluate_pilot([clean_sample(1), clean_sample(1)], MANIFEST)
        self.assertFalse(result["pass"])
        self.assertIn("duplicate_sample_id", result["excluded"][0]["reasons"])


if __name__ == "__main__":
    unittest.main()
