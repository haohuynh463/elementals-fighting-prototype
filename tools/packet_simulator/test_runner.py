#!/usr/bin/env python3
"""Tests for runner.py, including the required negative control.

Run: python3 -m unittest test_runner -v   (or: python3 test_runner.py)
The negative control mutates a *copy* of a frozen vector's expected outcome
and of an assertion; the runner must report FAIL (and the CLI exit code must
be non-zero) without the frozen pack files being touched.
"""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runner  # noqa: E402

HERE = Path(__file__).resolve().parent


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


class PacketSimulatorRunnerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p0, cls.p1, cls.manifest = (load("vectors_p0.json"),
                                        load("vectors_p1.json"),
                                        load("manifest.json"))
        cls.report = runner.run_all(cls.p0, cls.p1, cls.manifest)

    def test_all_74_vectors_pass(self):
        self.assertEqual(self.report["total"], 74)
        self.assertEqual(self.report["pass"], 74)
        self.assertEqual(self.report["fail"], 0)
        self.assertEqual(self.report["manifest_missing_vectors"], [])

    def test_frozen_hashes_match_manifest(self):
        self.assertEqual(
            self.report["pack_sha256_canonical"]["gap-p0-vectors/v1"],
            "e0edf3767f4b5d7ff680e27e649d8d8a6814af7592163063f61d324d7af89539")
        self.assertEqual(
            self.report["pack_sha256_canonical"]["gap0508-vectors/v1"],
            "396b88ae6233a0dd5bb5e8c9ae97d744c8edee0ac41b941d1d14e2e1bf281425")
        self.assertEqual(
            self.report["manifest_entries_sha256_canonical"],
            "2ceb319f7d26aa64d1a51fa84cb41a8ea578fa322db741ee861a73a01d8d3840")

    def test_acceptance_ids_cover_p0_41_p1_33(self):
        ids = [r["acceptance_id"] for r in self.report["results"]]
        self.assertEqual(len(set(ids)), 74)
        self.assertIn("HP-VEC74-P0-01", ids)
        self.assertIn("HP-VEC74-P0-41", ids)
        self.assertIn("HP-VEC74-P1-01", ids)
        self.assertIn("HP-VEC74-P1-33", ids)

    def test_negative_control_wrong_expected_is_caught(self):
        p0 = copy.deepcopy(self.p0)
        p0["vectors"][0]["expected"] = "deliberately-wrong-outcome"
        report = runner.run_all(p0, self.p1, self.manifest)
        self.assertEqual(report["fail"], 1)
        failed = [r for r in report["results"] if not r["pass"]]
        self.assertEqual(failed[0]["vector_id"], "TV-GAP01-01")
        self.assertIn("outcome", failed[0]["first_failure"])

    def test_negative_control_wrong_assertion_is_caught(self):
        p0 = copy.deepcopy(self.p0)
        p0["vectors"][0]["assertions"]["comments_total"] = 99
        report = runner.run_all(p0, self.p1, self.manifest)
        self.assertEqual(report["fail"], 1)

    def test_negative_control_cli_exit_code_nonzero(self):
        p0 = copy.deepcopy(self.p0)
        p0["vectors"][0]["expected"] = "deliberately-wrong-outcome"
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "vectors_p0.json"
            bad.write_text(json.dumps(p0), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(HERE / "runner.py"), "--p0", str(bad)],
                capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["fail"], 1)

    def test_cli_exit_zero_on_frozen_packs(self):
        proc = subprocess.run([sys.executable, str(HERE / "runner.py")],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        report = json.loads(proc.stdout)
        self.assertEqual((report["total"], report["pass"]), (74, 74))

    def test_deterministic_two_runs_identical(self):
        again = runner.run_all(self.p0, self.p1, self.manifest)
        self.assertEqual(json.dumps(self.report, sort_keys=True),
                         json.dumps(again, sort_keys=True))


if __name__ == "__main__":
    unittest.main()
