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

    def _verify_manifest(self, manifest):
        with tempfile.TemporaryDirectory() as root:
            manifest_dir = os.path.join(
                root, "tools/agents/emergency_sentinel")
            os.makedirs(manifest_dir)
            with open(os.path.join(manifest_dir, "manifest.json"),
                      "w") as f:
                json.dump(manifest, f)
            return canary.verify_exact_bytes(root)

    def test_corrupt_manifest_root_and_files_fail_closed(self):
        for manifest in ([], "nope", None, 42, True, {},
                         {"files": {}}, {"files": "x"},
                         {"files": None}, {"files": 3},
                         {"files": []}):
            with self.subTest(manifest=repr(manifest)):
                checked, errors = self._verify_manifest(manifest)
                self.assertEqual(checked, [])
                self.assertTrue(errors, manifest)
                self.assertTrue(
                    all(e.startswith("manifest_malformed:")
                        for e in errors), errors)

    def test_corrupt_manifest_entries_fail_closed(self):
        good = {"repo_path": "tools/agents/emergency_sentinel/x.py",
                "bytes": 3, "sha256": "0" * 64}
        cases = [
            ["nope"], [[]], [None], [42], [True],
            [{k: v for k, v in good.items() if k != "repo_path"}],
            [{k: v for k, v in good.items() if k != "bytes"}],
            [{k: v for k, v in good.items() if k != "sha256"}],
            [dict(good, repo_path="")], [dict(good, repo_path=42)],
            [dict(good, repo_path=None)],
            [dict(good, bytes="3")], [dict(good, bytes=True)],
            [dict(good, bytes=3.0)], [dict(good, bytes=-1)],
            [dict(good, bytes=10 ** 400)],
            [dict(good, sha256="")], [dict(good, sha256="0" * 63)],
            [dict(good, sha256="Z" * 64)],
            [dict(good, sha256="A" * 64)],
            [dict(good, sha256=42)], [dict(good, sha256=None)],
            [dict(good, extra_field=1)],
            [good, dict(good)],  # duplicate path
        ]
        for files in cases:
            with self.subTest(files=repr(files)[:80]):
                checked, errors = self._verify_manifest(
                    {"files": files})
                self.assertEqual(checked, [])
                self.assertTrue(
                    all(e.startswith("manifest_malformed:")
                        for e in errors), errors)

    def test_manifest_entry_cannot_override_pin(self):
        for path in canary.PINNED_TRACE_FILES:
            with self.subTest(path=path):
                checked, errors = self._verify_manifest({"files": [{
                    "repo_path": path, "bytes": 3,
                    "sha256": "0" * 64}]})
                self.assertEqual(checked, [])
                self.assertEqual(
                    errors,
                    [f"manifest_malformed:pin_conflict:{path}"])

    def test_manifest_path_traversal_never_read_outside_root(self):
        import hashlib
        with tempfile.TemporaryDirectory() as parent:
            secret = os.path.join(parent, "secret.txt")
            with open(secret, "wb") as f:
                f.write(b"secret")
            root = os.path.join(parent, "root")
            manifest_dir = os.path.join(
                root, "tools/agents/emergency_sentinel")
            os.makedirs(manifest_dir)
            digest = hashlib.sha256(b"secret").hexdigest()
            for path in ("../secret.txt", "/etc/passwd",
                         "a/../../secret.txt", "a\\..\\secret.txt",
                         "./x.py", "a//b.py", "C:/secret.txt"):
                with self.subTest(path=path):
                    with open(os.path.join(manifest_dir,
                                           "manifest.json"),
                              "w") as f:
                        json.dump({"files": [{
                            "repo_path": path, "bytes": 6,
                            "sha256": digest}]}, f)
                    checked, errors = canary.verify_exact_bytes(root)
                    self.assertEqual(checked, [])
                    self.assertTrue(
                        all(e.startswith("manifest_malformed:")
                            for e in errors), errors)

    def test_run_canary_corrupt_manifest_reports_not_raises(self):
        with tempfile.TemporaryDirectory() as root:
            manifest_dir = os.path.join(
                root, "tools/agents/emergency_sentinel")
            os.makedirs(manifest_dir)
            with open(os.path.join(manifest_dir, "manifest.json"),
                      "w") as f:
                json.dump({"files": [{"repo_path": "x.py"}]}, f)
            result = canary.run_canary(root, [210])
            self.assertFalse(result["ok"], result)
            self.assertTrue(
                result["exact_bytes"]["errors"], result)
            json.dumps(result, allow_nan=False)  # strict-JSON safe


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

    def test_huge_int_samples_rejected_not_overflow(self):
        for sample in (10 ** 400, -(10 ** 400), 10 ** 30,
                       -(10 ** 30), 86401, -1):
            with self.subTest(sample=repr(sample)[:30]):
                with self.assertRaises(
                        canary.MalformedPickupSeconds):
                    canary.validate_pickup_seconds([sample])
                with self.assertRaises(
                        canary.MalformedPickupSeconds):
                    canary.summarise_pickup_seconds([sample])

    def test_wrong_type_containers_and_elements_rejected(self):
        for container in ("210", b"210", {"s": 210}, {210}, None,
                          210, (s for s in [210])):
            with self.subTest(container=type(container).__name__):
                with self.assertRaises(
                        canary.MalformedPickupSeconds):
                    canary.validate_pickup_seconds(container)
                with self.assertRaises(
                        canary.MalformedPickupSeconds):
                    canary.summarise_pickup_seconds(container)
        for sample in (b"210", {"s": 1}, {1}, (s for s in [1]),
                       object()):
            with self.subTest(sample=type(sample).__name__):
                with self.assertRaises(
                        canary.MalformedPickupSeconds):
                    canary.validate_pickup_seconds([sample])

    def test_parse_non_string_rejected(self):
        for raw in (123, None, ["210"], {"s": 210}, True, b"210",
                    210.0):
            with self.subTest(raw=repr(raw)):
                with self.assertRaises(
                        canary.MalformedPickupSeconds):
                    canary.parse_pickup_seconds(raw)

    def test_valid_boundaries_and_tuple_container(self):
        self.assertEqual(
            canary.validate_pickup_seconds((86400, 0, "210")),
            [0.0, 210.0, 86400.0])
        summary = canary.summarise_pickup_seconds([0, 86400])
        self.assertEqual(summary["median_s"], 43200.0)
        self.assertEqual(summary["max_s"], 86400.0)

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

    def test_cli_corrupt_manifest_exit2_strict_json(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "build_canary.py")
        with tempfile.TemporaryDirectory() as root:
            manifest_dir = os.path.join(
                root, "tools/agents/emergency_sentinel")
            os.makedirs(manifest_dir)
            with open(os.path.join(manifest_dir, "manifest.json"),
                      "w") as f:
                json.dump([{"repo_path": "x.py"}], f)
            proc = subprocess.run(
                [sys.executable, script, "--root", root,
                 "--pickup-seconds", "210"],
                capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(proc.stdout.count("\n"), 1, proc.stdout)
        self.assertNotIn("Traceback", proc.stdout + proc.stderr)
        result = _strict_loads(proc.stdout)
        self.assertFalse(result["ok"], result)
        self.assertTrue(
            any(e.startswith("manifest_malformed:")
                for e in result["exact_bytes"]["errors"]), result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
