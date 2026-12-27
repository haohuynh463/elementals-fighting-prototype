#!/usr/bin/env python3
"""Tests for the Sentinel sync/canary gate (Issue #259).

Run: python3 tools/agents/sentinel_sync_canary/test_build_canary.py
"""
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_canary as canary


class ExactBytesTest(unittest.TestCase):
    def test_canonical_files_match_manifest_and_pins(self):
        checked, errors = canary.verify_exact_bytes(canary.repo_root())
        self.assertEqual(errors, [])
        # 6 manifest files + manifest itself + 3 trace files
        self.assertEqual(len(checked), 10)
        self.assertTrue(all(c["ok"] for c in checked))

    def test_drift_fails_closed(self):
        with tempfile.TemporaryDirectory() as root:
            manifest_dir = os.path.join(
                root, "tools/agents/emergency_sentinel")
            os.makedirs(manifest_dir)
            with open(os.path.join(manifest_dir, "manifest.json"),
                      "w") as f:
                json.dump({"files": [{
                    "repo_path": "tools/agents/emergency_sentinel/x.py",
                    "bytes": 3, "sha256": "0" * 64}]}, f)
            with open(os.path.join(manifest_dir, "x.py"), "wb") as f:
                f.write(b"abc")
            checked, errors = canary.verify_exact_bytes(root)
            self.assertTrue(any(e.startswith("drift:") for e in errors),
                            errors)


class ScenarioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sentinel, cls.trace = canary.load_canonical(canary.repo_root())
        cls.results = {s["name"]: s
                       for s in canary.run_scenarios(cls.sentinel)}

    def test_all_scenarios_no_duplicate_no_missed(self):
        for name, result in self.results.items():
            self.assertTrue(result["ok"], (name, result))
            self.assertEqual(result["duplicate_wake"], 0, name)
            self.assertEqual(result["missed"], 0, name)

    def test_replay_after_claim_wakes_once(self):
        result = self.results["replay_refire_after_claim"]
        self.assertEqual(result["wakes"], ["gameplay|259"])

    def test_dip_then_rise_in_cooldown_wakes_once(self):
        result = self.results["dip_then_rise_in_cooldown"]
        self.assertEqual(result["wakes"], ["gameplay|259"])

    def test_token_zero_and_reissue_wake_again(self):
        result = self.results["token_change_zero_reissue"]
        self.assertEqual(result["wakes"],
                         ["gameplay|259", "gameplay|259",
                          "gameplay|260", "gameplay|260"])


class TraceCanaryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.trace = canary.load_canonical(canary.repo_root())
        cls.result = canary.run_trace_canary(cls.trace)

    def test_valid_chain_and_gate_pass(self):
        self.assertEqual(self.result["valid_chain_errors"], [])
        self.assertTrue(self.result["fallback_gate_pass"])

    def test_every_malformed_mutation_rejected(self):
        self.assertEqual(self.result["mutations_rejected"],
                         self.result["mutations_total"])
        for mutation in self.result["mutations"]:
            self.assertTrue(mutation["rejected"], mutation)



def _strict_loads(line):
    def _reject(token):
        raise ValueError(f"non-strict JSON token {token}")
    return json.loads(line, parse_constant=_reject)


class PickupSecondsTest(unittest.TestCase):
    MALFORMED = [
        "nan", "NaN", "inf", "+inf", "-inf", "Infinity", "1e400",
        "-5", "-0.1", "1e308", "86400.1", "abc", "  ", "1_0",
        "210,,538", "210,", ",210", "210, ,538",
    ]

    def test_malformed_cli_values_rejected(self):
        for raw in self.MALFORMED:
            with self.subTest(raw=raw):
                with self.assertRaises(canary.MalformedPickupSeconds):
                    canary.parse_pickup_seconds(raw)

    def test_malformed_sample_values_rejected(self):
        for sample in (float("nan"), float("inf"), float("-inf"),
                       -5, -5.0, 1e308, True, False, None, [1], {"s": 1}):
            with self.subTest(sample=repr(sample)):
                with self.assertRaises(canary.MalformedPickupSeconds):
                    canary.validate_pickup_seconds([sample])
        with self.assertRaises(canary.MalformedPickupSeconds):
            canary.validate_pickup_seconds(["1e308", "1e308"])

    def test_valid_samples_summarise_finite(self):
        summary = canary.summarise_pickup_seconds(["210", 538, 0])
        self.assertEqual(summary["n"], 3)
        self.assertEqual(summary["median_s"], 210.0)
        self.assertEqual(summary["max_s"], 538.0)
        for key in ("median_s", "p95_s", "max_s"):
            self.assertTrue(math.isfinite(summary[key]), summary)
        # Cap boundary is accepted and the pair median cannot overflow.
        capped = canary.summarise_pickup_seconds(
            [canary.MAX_PICKUP_SECONDS, canary.MAX_PICKUP_SECONDS])
        self.assertEqual(capped["median_s"], canary.MAX_PICKUP_SECONDS)
        self.assertEqual(canary.parse_pickup_seconds(""), [])
        self.assertEqual(canary.summarise_pickup_seconds([]), {})

    def test_cli_malformed_pickup_fails_closed_strict_json(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "build_canary.py")
        for raw in ("nan", "inf", "-inf", "1e400", "-5",
                    "1e308,1e308", "210,,538", "abc"):
            with self.subTest(raw=raw):
                proc = subprocess.run(
                    [sys.executable, script, "--pickup-seconds", raw],
                    capture_output=True, text=True, timeout=120)
                self.assertNotEqual(proc.returncode, 0, proc.stdout)
                self.assertEqual(proc.stdout.count("\n"), 1, proc.stdout)
                self.assertNotIn("Traceback", proc.stdout + proc.stderr)
                result = _strict_loads(proc.stdout)
                self.assertFalse(result["ok"], result)
                self.assertIn("malformed_pickup_seconds",
                              result["error"])

class CliTest(unittest.TestCase):
    def test_cli_exit_zero_and_one_json_line(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "build_canary.py")
        proc = subprocess.run(
            [sys.executable, script, "--pickup-seconds", "210,538"],
            capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        result = _strict_loads(proc.stdout)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["duplicate_wake_total"], 0)
        self.assertEqual(result["missed_total"], 0)
        self.assertEqual(result["pickup_seconds"]["n"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
