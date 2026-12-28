#!/usr/bin/env python3
"""Fault-injection tests for validate_wake_trial (Issue #141).

Run: python3 tools/agents/wake_trial/test_validate_wake_trial.py
"""

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import validate_wake_trial as vwt  # noqa: E402


def sample(event_id="evt-a1", group="A", **overrides):
    base = {
        "event_id": event_id,
        "role": "gameplay",
        "group": group,
        "size_class": "M",
        "expected_size_class": "M",
        "idle_at_assign": True,
        "assign_ts": "2026-12-26T08:15:22+07:00",
        "pointer_ts": "2026-12-26T08:15:40+07:00" if group == "A" else None,
        "claim_ts": "2026-12-26T08:16:40+07:00",
        "first_progress_ts": "2026-12-26T08:20:00+07:00",
        "checkpoint_ts": "2026-12-26T11:30:00+07:00",
        "done_ts": "2026-12-26T09:00:00+07:00",
        "duplicate_attempts": 0,
        "card_count": 0,
        "wake_source": "muse-connection pointer" if group == "A"
                       else "cron 15m watch",
    }
    base.update(overrides)
    return base


def clean_set(group, claim_offsets_s, prefix):
    """Clean samples whose assign->claim latency is each offset."""
    out = []
    for i, offset in enumerate(claim_offsets_s):
        minute, second = divmod(15 * 60 + 22 + offset, 60)
        claim = f"2026-12-26T08:{minute:02d}:{second:02d}+07:00"
        out.append(sample(event_id=f"{prefix}-{i}", group=group,
                          claim_ts=claim,
                          first_progress_ts="2026-12-26T08:40:00+07:00"))
    return out


class SchemaTests(unittest.TestCase):
    """A1: missing/wrong schema or bad timestamp is invalid."""

    def test_missing_field_invalid(self):
        bad = sample()
        del bad["claim_ts"]
        report = vwt.evaluate([bad])
        self.assertEqual(report["samples"][0]["status"], "invalid")
        self.assertIn("missing_field:claim_ts",
                      report["samples"][0]["errors"])
        self.assertEqual(report["verdict"]["status"], "invalid_samples")

    def test_naive_timestamp_invalid(self):
        report = vwt.evaluate([sample(claim_ts="2026-12-26T08:16:40")])
        self.assertEqual(report["samples"][0]["status"], "invalid")
        self.assertIn("invalid_timestamp:claim_ts",
                      report["samples"][0]["errors"])

    def test_unparseable_timestamp_invalid(self):
        report = vwt.evaluate([sample(assign_ts="not-a-time")])
        self.assertEqual(report["samples"][0]["status"], "invalid")

    def test_bool_counter_and_bad_group_invalid(self):
        report = vwt.evaluate([sample(card_count=True),
                               sample(event_id="evt-x", group="C")])
        self.assertEqual([s["status"] for s in report["samples"]],
                         ["invalid", "invalid"])

    def test_cli_exit_nonzero_on_invalid(self):
        with tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False) as handle:
            json.dump([sample(claim_ts="2026-12-26 08:16")], handle)
            path = handle.name
        try:
            proc = subprocess.run(
                [sys.executable,
                 os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "validate_wake_trial.py"), path],
                capture_output=True, text=True)
        finally:
            os.unlink(path)
        self.assertNotEqual(proc.returncode, 0)


class ConfounderTests(unittest.TestCase):
    """A2/A5: dirty samples are flagged and excluded from medians."""

    def test_claim_before_pointer_confounded_not_in_median(self):
        dirty = sample(event_id="evt-dirty",
                       claim_ts="2026-12-26T08:15:30+07:00")
        report = vwt.evaluate([dirty] + clean_set("A", [100, 200], "a"))
        entry = report["samples"][0]
        self.assertEqual(entry["status"], "confounded")
        self.assertIn("claim_before_pointer", entry["flags"])
        # Median over the two clean samples only (100, 200).
        self.assertEqual(report["groups"]["A"]["n_clean"], 2)
        self.assertEqual(
            report["groups"]["A"]["assign_to_claim"]["median_s"], 150)

    def test_fault_injection_flags(self):
        cases = [
            ("not_idle", sample(idle_at_assign=False),
             "not_idle_at_assign"),
            ("size", sample(size_class="S"), "size_mismatch"),
            ("card", sample(card_count=1), "card_count_positive"),
            ("dup_attempts", sample(duplicate_attempts=2),
             "duplicate_attempts_positive"),
            ("cron_a", sample(wake_source="cron 15m watch"),
             "cron_confounder"),
            ("qa_cron", sample(wake_source="qa5p poll"), "cron_confounder"),
            ("no_pointer", sample(pointer_ts=None),
             "missing_timestamp:pointer_ts"),
            ("no_progress", sample(first_progress_ts=None),
             "missing_timestamp:first_progress_ts"),
            ("reversed", sample(
                first_progress_ts="2026-12-26T08:16:00+07:00"),
             "timestamp_reversed:progress_before_claim"),
            ("b_pointer", sample(group="B",
                                 pointer_ts="2026-12-26T08:15:40+07:00"),
             "unexpected_pointer_ts"),
        ]
        for name, bad, flag in cases:
            with self.subTest(name=name):
                report = vwt.evaluate([bad])
                self.assertEqual(report["samples"][0]["status"],
                                 "confounded")
                self.assertIn(flag, report["samples"][0]["flags"])
                self.assertEqual(report["groups"][bad["group"]]["n_clean"],
                                 0)

    def test_duplicate_event_flags_both_copies(self):
        report = vwt.evaluate([sample(event_id="evt-dup"),
                               sample(event_id="evt-dup")])
        self.assertEqual([s["status"] for s in report["samples"]],
                         ["confounded", "confounded"])
        for entry in report["samples"]:
            self.assertIn("duplicate_event", entry["flags"])


class MeasurementTests(unittest.TestCase):
    """A3/A4: clean median/max and the insufficient-sample refusal."""

    def test_clean_median_max_pointer_to_claim(self):
        # pointer at assign+18s; claim offsets 78/118/218 -> pointer
        # latencies 60/100/200, median 100, max 200.
        report = vwt.evaluate(clean_set("A", [78, 118, 218], "a"))
        stats = report["groups"]["A"]["pointer_to_claim"]
        self.assertEqual(stats, {"n": 3, "median_s": 100, "max_s": 200})
        self.assertEqual(
            report["groups"]["A"]["assign_to_claim"]["median_s"], 118)

    def test_group_b_clean_without_pointer(self):
        report = vwt.evaluate(clean_set("B", [398, 588, 704], "b"))
        self.assertEqual(report["groups"]["B"]["n_clean"], 3)
        self.assertEqual(
            report["groups"]["B"]["assign_to_claim"]["median_s"], 588)
        self.assertIsNone(
            report["groups"]["B"]["pointer_to_claim"]["median_s"])

    def test_insufficient_refuses_winner(self):
        samples = clean_set("A", [60, 70, 80, 90], "a") + \
            clean_set("B", [400, 500, 600, 700, 800], "b")
        report = vwt.evaluate(samples)
        self.assertEqual(report["verdict"]["status"], "insufficient")
        self.assertIsNone(report["verdict"]["winner"])

    def test_conclusive_only_with_five_clean_each(self):
        samples = clean_set("A", [60, 70, 80, 90, 100], "a") + \
            clean_set("B", [400, 500, 600, 700, 800], "b")
        report = vwt.evaluate(samples)
        self.assertEqual(report["verdict"]["status"], "conclusive")
        self.assertEqual(report["verdict"]["winner"], "A")

    def test_confounded_do_not_pad_clean_count(self):
        dirty = [sample(event_id=f"dirty-{i}", idle_at_assign=False)
                 for i in range(3)]
        samples = clean_set("A", [60, 70], "a") + dirty + \
            clean_set("B", [400, 500, 600, 700, 800], "b")
        report = vwt.evaluate(samples)
        self.assertEqual(report["groups"]["A"]["n_clean"], 2)
        self.assertEqual(report["verdict"]["status"], "insufficient")

    def test_input_not_mutated(self):
        samples = clean_set("A", [78], "a")
        snapshot = copy.deepcopy(samples)
        vwt.evaluate(samples)
        self.assertEqual(samples, snapshot)


class QaFailRegressionTests(unittest.TestCase):
    """F1-F3: QA FAIL PR #245 exact-head 6bb9b00 regressions."""

    def test_f1_null_assign_claim_checkpoint_invalid(self):
        for field in ("assign_ts", "claim_ts", "checkpoint_ts"):
            with self.subTest(field=field):
                report = vwt.evaluate([sample(**{field: None})])
                entry = report["samples"][0]
                self.assertEqual(entry["status"], "invalid")
                self.assertIn(f"invalid_timestamp:{field}",
                              entry["errors"])
                self.assertEqual(report["groups"]["A"]["n_clean"], 0)
                self.assertEqual(report["verdict"]["status"],
                                 "invalid_samples")
                self.assertIsNone(report["verdict"]["winner"])

    def test_f1_null_timestamps_never_conclusive_or_crash(self):
        # 5+5 null assign/claim: previously conclusive tie, no metric.
        samples = [sample(event_id=f"a-{i}", assign_ts=None,
                          claim_ts=None) for i in range(5)] + \
            [sample(event_id=f"b-{i}", group="B", assign_ts=None,
                    claim_ts=None) for i in range(5)]
        report = vwt.evaluate(samples)
        self.assertNotEqual(report["verdict"]["status"], "conclusive")
        self.assertIsNone(report["verdict"]["winner"])
        self.assertEqual(report["groups"]["A"]["n_clean"], 0)
        # A null vs B real: previously TypeError median None < float.
        mixed = [sample(event_id=f"a-{i}", assign_ts=None)
                 for i in range(5)] + clean_set("B", [400] * 5, "b")
        report = vwt.evaluate(mixed)
        self.assertNotEqual(report["verdict"]["status"], "conclusive")
        # Empty input with a zero floor must not crash on None median.
        report = vwt.evaluate([], min_clean=0)
        self.assertEqual(report["verdict"]["status"], "insufficient")
        self.assertIsNone(report["verdict"]["winner"])

    def test_f1_nullable_timestamps_stay_confounded_not_invalid(self):
        for overrides, flag in (
                ({"pointer_ts": None}, "missing_timestamp:pointer_ts"),
                ({"first_progress_ts": None},
                 "missing_timestamp:first_progress_ts"),
                ({"done_ts": None}, "missing_timestamp:done_ts")):
            with self.subTest(flag=flag):
                report = vwt.evaluate([sample(**overrides)])
                self.assertEqual(report["samples"][0]["status"],
                                 "confounded")
                self.assertIn(flag, report["samples"][0]["flags"])

    def test_f2_wake_source_whitelist_by_group(self):
        dirty = [
            ("a_hook", sample(wake_source="hook")),
            ("a_scheduled_fallback",
             sample(wake_source="scheduled-fallback-5min")),
            ("a_unknown", sample(wake_source="unknown")),
            ("a_signal", sample(wake_source="github signal")),
            ("a_random", sample(wake_source="carrier pigeon")),
            ("b_pointer",
             sample(group="B", wake_source="Muse Connection pointer")),
            ("b_unknown", sample(group="B", wake_source="unknown")),
            ("b_random", sample(group="B", wake_source="carrier pigeon")),
        ]
        for name, bad in dirty:
            with self.subTest(name=name):
                report = vwt.evaluate([bad])
                entry = report["samples"][0]
                self.assertEqual(entry["status"], "confounded")
                self.assertTrue(
                    {"wake_source_mismatch", "unknown_wake_source",
                     "cron_confounder"} & set(entry["flags"]))
                self.assertEqual(
                    report["groups"][bad["group"]]["n_clean"], 0)
        clean = [
            sample(wake_source="muse-connection pointer"),
            sample(group="B", wake_source="cron 15m watch"),
            sample(group="B", wake_source="github hook signal"),
            sample(group="B", wake_source="scheduled fallback poll"),
        ]
        for good in clean:
            with self.subTest(wake=good["wake_source"]):
                report = vwt.evaluate([good])
                self.assertEqual(report["samples"][0]["status"],
                                 "clean")

    def test_f3_unknown_fields_rejected(self):
        for field in ("confounders", "hook_wake", "extra_note"):
            with self.subTest(field=field):
                report = vwt.evaluate([sample(**{field: ["x"]})])
                entry = report["samples"][0]
                self.assertEqual(entry["status"], "invalid")
                self.assertIn(f"unknown_field:{field}",
                              entry["errors"])
                self.assertEqual(report["verdict"]["status"],
                                 "invalid_samples")

    def test_f3_event_id_whitespace_normalized_for_dedupe(self):
        report = vwt.evaluate([sample(event_id="evt-1"),
                               sample(event_id="  evt-1  ")])
        self.assertEqual([s["status"] for s in report["samples"]],
                         ["confounded", "confounded"])
        for entry in report["samples"]:
            self.assertIn("duplicate_event", entry["flags"])
            self.assertEqual(entry["event_id"], "evt-1")


class QaFailG1G3RegressionTests(unittest.TestCase):
    """G1-G3: QA FAIL PR #245 exact-head 8501ee6 regressions."""

    def run_cli(self, raw):
        proc = subprocess.run(
            [sys.executable,
             os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "validate_wake_trial.py"), "-"],
            input=raw, capture_output=True, text=True)
        self.assertNotIn("Traceback", proc.stderr)
        return proc

    def test_g1_duplicate_key_smuggling_rejected(self):
        good = json.dumps(sample())
        for field, smuggled in (("duplicate_attempts", 5),
                                ("card_count", 3)):
            with self.subTest(field=field):
                raw = good.replace(
                    f'"{field}": 0',
                    f'"{field}": {smuggled}, "{field}": 0')
                self.assertNotEqual(raw, good)
                proc = self.run_cli(f"[{raw}]")
                self.assertEqual(proc.returncode, 3)
                report = json.loads(proc.stdout)
                self.assertFalse(report["ok"])
                self.assertIn(f"duplicate_key:{field}",
                              report["error"])

    def test_g1_duplicate_key_nested_and_top_level_rejected(self):
        for raw in ('{"samples": [], "samples": []}',
                    '[{"event_id": "a", "event_id": "b"}]'):
            with self.subTest(raw=raw):
                proc = self.run_cli(raw)
                self.assertEqual(proc.returncode, 3)
                self.assertIn("duplicate_key", proc.stdout)

    def test_g2_deep_nesting_malformed_no_traceback(self):
        proc = self.run_cli("[" * 10000 + "]" * 10000)
        self.assertEqual(proc.returncode, 3)
        report = json.loads(proc.stdout)
        self.assertFalse(report["ok"])
        self.assertIn("malformed input", report["error"])

    def test_g3_surrogate_and_control_strings_invalid(self):
        bad_values = ["evt-\ud800", "evt\n-1", "evt\r-1", "evt\t-1",
                      "evt\u200b-1", "evt\u202e-1", "evt\x00-1"]
        for field in ("event_id", "role", "size_class", "wake_source",
                      "expected_size_class"):
            for bad in bad_values:
                with self.subTest(field=field, bad=repr(bad)):
                    report = vwt.evaluate([sample(**{field: bad})])
                    entry = report["samples"][0]
                    self.assertEqual(entry["status"], "invalid")
                    self.assertIn(f"invalid_string:{field}",
                                  entry["errors"])
                    self.assertEqual(
                        report["groups"]["A"]["n_clean"], 0)

    def test_g3_surrogate_cli_exit_2_json_no_traceback(self):
        raw = json.dumps([sample()]).replace(
            '"evt-a1"', '"evt-\\ud800"')
        proc = self.run_cli(raw)
        self.assertEqual(proc.returncode, 2)
        report = json.loads(proc.stdout)
        self.assertEqual(report["samples"][0]["status"], "invalid")
        self.assertIn("invalid_string:event_id",
                      report["samples"][0]["errors"])
        self.assertEqual(report["verdict"]["status"],
                         "invalid_samples")

    def test_g3_control_in_timestamp_and_field_name_invalid(self):
        report = vwt.evaluate(
            [sample(claim_ts="2026-12-26T08:16:40+07:00\n")])
        self.assertEqual(report["samples"][0]["status"], "invalid")
        self.assertIn("invalid_timestamp:claim_ts",
                      report["samples"][0]["errors"])
        bad = sample()
        bad["evil\ud800"] = 1
        report = vwt.evaluate([bad])
        self.assertEqual(report["samples"][0]["status"], "invalid")
        self.assertIn("invalid_field_name",
                      report["samples"][0]["errors"])
        # Report must stay JSON-serializable/printable.
        json.dumps(report).encode("utf-8")


if __name__ == "__main__":
    unittest.main(verbosity=2)
