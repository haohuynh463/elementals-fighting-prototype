#!/usr/bin/env python3
"""Acceptance fixtures for sentinel_trace_schema (Issue #259)."""

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

from sentinel_trace_schema import (
    fallback_reduction_gate,
    pickup_latency,
    validate_chain,
    validate_record,
)

HASH = "b66b74ce" + "0" * 56


def start(run, prev, started, gap, **over):
    rec = {
        "schema_version": "sentinel-trace/1",
        "record_type": "START",
        "chain_id": "chain-content-20261227",
        "run_id": run,
        "previous_run_id": prev,
        "role": "content",
        "sentinel_version": "emergency-sentinel-v1",
        "sentinel_hash": HASH,
        "started_at": started,
        "poll_interval_seconds": 20,
        "max_runtime_seconds": 1500,
        "gap_seconds": gap,
    }
    if prev is None:
        rec["chain_start_reason"] = "first_run"
    rec.update(over)
    return rec


def exit_rec(run, prev, started, ended, reason="timeout", polls=74, **over):
    rec = {
        "schema_version": "sentinel-trace/1",
        "record_type": "EXIT",
        "chain_id": "chain-content-20261227",
        "run_id": run,
        "previous_run_id": prev,
        "role": "content",
        "sentinel_version": "emergency-sentinel-v1",
        "sentinel_hash": HASH,
        "started_at": started,
        "ended_at": ended,
        "poll_interval_seconds": 20,
        "max_runtime_seconds": 1500,
        "poll_count": polls,
        "last_seen_token": "0",
        "last_seen_seq": 1640,
        "exit_reason": reason,
        "event_id": None,
        "wake_source": None,
        "error_code": None,
    }
    rec.update(over)
    return rec


def valid_chain():
    """Four consecutive runs: timeout/re-arm x3, then a real event exit."""
    return [
        start("run-001", None, "2026-12-26T18:35:00Z", None),
        exit_rec("run-001", None, "2026-12-26T18:35:00Z",
                 "2026-12-26T19:00:00Z"),
        start("run-002", "run-001", "2026-12-26T19:00:20Z", 20),
        exit_rec("run-002", "run-001", "2026-12-26T19:00:20Z",
                 "2026-12-26T19:13:07Z", reason="event", polls=39,
                 last_seen_token="27546", last_seen_seq=1646,
                 event_id="content-sentinel-trace-schema-fixtures-20261227-0215",
                 wake_source="sentinel"),
        start("run-003", "run-002", "2026-12-26T19:14:00Z", 53),
        exit_rec("run-003", "run-002", "2026-12-26T19:14:00Z",
                 "2026-12-26T19:39:00Z", last_seen_seq=1646),
        start("run-004", "run-003", "2026-12-26T19:39:30Z", 30),
        exit_rec("run-004", "run-003", "2026-12-26T19:39:30Z",
                 "2026-12-26T20:04:30Z", last_seen_seq=1646),
    ]


class ValidChainTest(unittest.TestCase):
    def test_valid_chain_passes(self):
        self.assertEqual(validate_chain(valid_chain()), [])

    def test_gate_passes_strict(self):
        gate = fallback_reduction_gate(valid_chain(),
                                       now="2026-12-26T20:05:00Z")
        self.assertTrue(gate["pass"], gate)
        self.assertEqual(gate["accounted_percent"], 100.0)
        self.assertLessEqual(gate["gap_p95_seconds"], 60)

    def test_start_has_no_ending_fields(self):
        rec = start("run-x", None, "2026-12-26T18:35:00Z", None)
        self.assertEqual(validate_record(rec), [])


class FaultInjectionTest(unittest.TestCase):
    def assert_fault(self, records, code):
        errors = validate_chain(records)
        self.assertTrue(any(code in e for e in errors), (code, errors))

    def test_missing_field(self):
        chain = valid_chain()
        del chain[0]["role"]
        self.assert_fault(chain, "missing_field")

    def test_extra_field_on_start(self):
        chain = valid_chain()
        chain[0]["ended_at"] = "2026-12-26T19:00:00Z"
        self.assert_fault(chain, "extra_field")

    def test_gap_on_exit_rejected(self):
        chain = valid_chain()
        chain[1]["gap_seconds"] = 0
        self.assert_fault(chain, "extra_field")

    def test_chain_start_without_reason(self):
        chain = valid_chain()
        del chain[0]["chain_start_reason"]
        self.assert_fault(chain, "missing_chain_start_reason")

    def test_wrong_type_and_enum(self):
        chain = valid_chain()
        chain[0]["poll_interval_seconds"] = "20"
        self.assert_fault(chain, "bad_poll_interval_seconds")
        chain = valid_chain()
        chain[1]["exit_reason"] = "exploded"
        self.assert_fault(chain, "bad_exit_reason")

    def test_bool_is_not_int(self):
        chain = valid_chain()
        chain[1]["poll_count"] = True
        self.assert_fault(chain, "bad_poll_count")

    def test_timestamp_not_monotonic(self):
        chain = valid_chain()
        chain[1]["ended_at"] = "2026-12-26T18:00:00Z"
        self.assert_fault(chain, "timestamp_not_monotonic")

    def test_naive_timestamp_rejected(self):
        chain = valid_chain()
        chain[0]["started_at"] = "2026-12-26T18:35:00+07:00"
        self.assert_fault(chain, "bad_started_at")

    def test_duplicate_run_id(self):
        chain = valid_chain()
        chain.append(copy.deepcopy(chain[0]))
        self.assert_fault(chain, "duplicate_run_id_record")

    def test_wrong_previous_run_id(self):
        chain = valid_chain()
        chain[2]["previous_run_id"] = "run-999"
        chain[3]["previous_run_id"] = "run-999"
        self.assert_fault(chain, "previous_run_id_mismatch")

    def test_gap_mismatch(self):
        chain = valid_chain()
        chain[2]["gap_seconds"] = 5
        self.assert_fault(chain, "gap_seconds_mismatch")

    def test_gap_over_threshold_unexplained(self):
        chain = valid_chain()
        chain[2]["started_at"] = "2026-12-26T19:05:00Z"
        chain[2]["gap_seconds"] = 300
        chain[3]["started_at"] = "2026-12-26T19:05:00Z"
        self.assert_fault(chain, "gap_unexplained_over_threshold")

    def test_poll_count_infeasible(self):
        chain = valid_chain()
        chain[3]["poll_count"] = 500
        self.assert_fault(chain, "poll_count_infeasible")

    def test_hash_wrong(self):
        chain = valid_chain()
        chain[0]["sentinel_hash"] = "zz" * 32
        self.assert_fault(chain, "bad_sentinel_hash")
        errors = validate_chain(valid_chain(), expected_hash="a" * 64)
        self.assertIn("sentinel_hash_mismatch_expected", errors)

    def test_event_exit_wrong_wake_source(self):
        chain = valid_chain()
        chain[3]["wake_source"] = "cron"
        self.assert_fault(chain, "event_exit_wake_source_must_be_sentinel")

    def test_exit_without_rearm(self):
        errors = validate_chain(valid_chain(), now="2026-12-26T20:20:00Z")
        self.assertIn("exit_without_rearm", errors)

    def test_secret_field_rejected(self):
        chain = valid_chain()
        chain[0]["api_key"] = "nope"
        self.assert_fault(chain, "forbidden_secret_field")

    def test_token_must_be_distinguishing_or_hash(self):
        chain = valid_chain()
        chain[3]["last_seen_token"] = "27546-with-secret-suffix"
        self.assert_fault(chain, "bad_last_seen_token")

    def test_gate_rejects_95_percent_accounted(self):
        chain = valid_chain()[:-1]  # last START has no EXIT
        gate = fallback_reduction_gate(chain)
        self.assertFalse(gate["pass"])
        self.assertEqual(gate["missing_exit"], 1)


class PickupLatencyTest(unittest.TestCase):
    def test_stats_per_wake_source(self):
        samples = [
            {"event_id": "e1", "wake_source": "sentinel",
             "assign_created_at": "2026-12-26T19:10:59Z",
             "sentinel_exit_at": "2026-12-26T19:13:07Z",
             "ack_at": "2026-12-26T19:14:29Z",
             "claim_at": "2026-12-26T19:14:29Z"},
            {"event_id": "e2", "wake_source": "cron",
             "assign_created_at": "2026-12-26T18:00:00Z",
             "sentinel_exit_at": None,
             "ack_at": "2026-12-26T18:03:00Z",
             "claim_at": "2026-12-26T18:04:00Z"},
            {"event_id": "e1", "wake_source": "duplicate_no_claim",
             "assign_created_at": "2026-12-26T19:10:59Z",
             "sentinel_exit_at": None,
             "ack_at": "2026-12-26T19:15:00Z",
             "claim_at": "2026-12-26T19:15:00Z"},
        ]
        result = pickup_latency(samples)
        self.assertEqual(result["faults"], [])
        self.assertEqual(result["stats"]["sentinel"]["n"], 1)
        self.assertEqual(result["stats"]["sentinel"]["median_seconds"], 210)
        self.assertEqual(result["duplicate_no_claim"], 1)

    def test_wrong_wake_source_is_fault_not_stat(self):
        samples = [{
            "event_id": "e3", "wake_source": "cron",
            "assign_created_at": "2026-12-26T19:10:59Z",
            "sentinel_exit_at": "2026-12-26T19:13:07Z",
            "ack_at": "2026-12-26T19:14:29Z",
            "claim_at": "2026-12-26T19:14:29Z",
        }]
        result = pickup_latency(samples)
        self.assertIn("wrong_wake_source", result["faults"])
        self.assertEqual(result["stats"], {})


class QaFail20261227Test(unittest.TestCase):
    """Fault injection for QA FAIL 8101963643, one case per finding."""

    def test_exit_shared_fields_must_match_start(self):
        for field, value in (("poll_interval_seconds", 15),
                             ("max_runtime_seconds", 1510),
                             ("sentinel_version", "other-v9"),
                             ("role", "qa"),
                             ("chain_id", "chain-other-20261227")):
            chain = valid_chain()
            chain[1][field] = value
            errors = validate_chain(chain)
            self.assertTrue(
                any(f"exit_start_field_mismatch:{field}" in e
                    or "mismatch" in e for e in errors),
                (field, errors))

    def test_poll_count_lower_bound(self):
        chain = valid_chain()
        chain[1]["poll_count"] = 1
        self.assertIn("poll_count_infeasible", validate_chain(chain))

    def test_gate_min_pilot_runs_and_now_required(self):
        gate = fallback_reduction_gate(valid_chain()[:2],
                                       now="2026-12-26T19:00:30Z")
        self.assertFalse(gate["pass"])
        self.assertIn("gate_min_pilot_runs", gate["errors"])
        gate = fallback_reduction_gate(valid_chain())
        self.assertFalse(gate["pass"])
        self.assertIn("gate_requires_now", gate["errors"])
        stale = fallback_reduction_gate(valid_chain(),
                                        now="2026-12-26T21:00:00Z")
        self.assertFalse(stale["pass"])

    def test_gate_and_pickup_wrong_type_no_crash(self):
        self.assertFalse(fallback_reduction_gate(None)["pass"])
        self.assertFalse(fallback_reduction_gate("x", now=1)["pass"])
        result = pickup_latency(None)
        self.assertEqual(result["faults"], ["samples_not_list"])
        self.assertEqual(pickup_latency([None, 3])["stats"], {})

    def test_huge_seq_gap_explanation_type_seq_regression(self):
        chain = valid_chain()
        chain[1]["last_seen_seq"] = 10 ** 100
        self.assertTrue(any("bad_last_seen_seq" in e
                            for e in validate_chain(chain)))
        chain = valid_chain()
        chain[2]["gap_explanation"] = 123
        self.assertTrue(any("bad_gap_explanation" in e
                            for e in validate_chain(chain)))
        chain = valid_chain()
        chain[5]["last_seen_seq"] = 1000
        self.assertIn("seq_regression", validate_chain(chain))
        chain = valid_chain()
        chain[0]["role"] = ["content"]
        self.assertTrue(validate_chain(chain))

    def test_ack_before_sentinel_exit_is_fault(self):
        result = pickup_latency([{
            "event_id": "e-ack", "wake_source": "sentinel",
            "assign_created_at": "2026-12-26T19:10:59Z",
            "sentinel_exit_at": "2026-12-26T19:13:07Z",
            "ack_at": "2026-12-26T19:11:30Z",
            "claim_at": "2026-12-26T19:14:29Z"}])
        self.assertIn("ack_before_sentinel_exit", result["faults"])
        self.assertEqual(result["stats"], {})

    def test_duplicate_requires_event_id_and_timestamps(self):
        result = pickup_latency([{"wake_source": "duplicate_no_claim"}])
        self.assertEqual(result["duplicate_no_claim"], 0)
        self.assertTrue(result["faults"])

    def test_poll_interval_zero_negative_huge_wrong_type_no_crash(self):
        # QA FAIL 8102469551: interval=0 crashed validate_chain/gate/CLI
        # with ZeroDivisionError instead of a fault. Every out-of-range
        # or wrong-typed interval stays bad_poll_interval_seconds.
        for value in (0, -20, 14, 31, 10 ** 400, "20", 20.0, True, None,
                      [20]):
            for indexes in ((0, 1), (1,)):
                chain = valid_chain()
                for index in indexes:
                    chain[index]["poll_interval_seconds"] = value
                errors = validate_chain(chain)
                self.assertIn("bad_poll_interval_seconds", errors,
                              (value, indexes, errors))
                gate = fallback_reduction_gate(
                    chain, now="2026-12-26T20:05:00Z")
                self.assertFalse(gate["pass"], (value, indexes, gate))
                self.assertIn("bad_poll_interval_seconds", gate["errors"])

    def test_cli_poll_interval_zero_exit2_one_line_json(self):
        here = os.path.dirname(os.path.abspath(__file__))
        chain = valid_chain()
        chain[0]["poll_interval_seconds"] = 0
        chain[1]["poll_interval_seconds"] = 0
        with tempfile.NamedTemporaryFile(
                "w", suffix=".json", delete=False) as handle:
            json.dump({"records": chain,
                       "now": "2026-12-26T20:05:00Z"}, handle)
            path = handle.name
        try:
            proc = subprocess.run(
                [sys.executable,
                 os.path.join(here, "sentinel_trace_schema.py"), path],
                capture_output=True, text=True, timeout=30)
        finally:
            os.unlink(path)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertEqual(len(proc.stdout.strip().splitlines()), 1)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["gate"]["pass"])
        self.assertIn("bad_poll_interval_seconds",
                      payload["gate"]["errors"])

    def test_cli_exit_nonzero_when_gate_fails(self):
        here = os.path.dirname(os.path.abspath(__file__))
        payloads = [
            {"records": valid_chain()[:-1]},  # missing EXIT, no now
            {"records": valid_chain(),
             "now": "2026-12-26T20:05:00Z"},  # pass -> exit 0
        ]
        codes = []
        for payload in payloads:
            with tempfile.NamedTemporaryFile(
                    "w", suffix=".json", delete=False) as handle:
                json.dump(payload, handle)
                path = handle.name
            try:
                proc = subprocess.run(
                    [sys.executable,
                     os.path.join(here, "sentinel_trace_schema.py"), path],
                    capture_output=True, text=True, timeout=30)
                codes.append((proc.returncode, json.loads(proc.stdout)))
            finally:
                os.unlink(path)
        self.assertNotEqual(codes[0][0], 0)
        self.assertFalse(codes[0][1]["ok"])
        self.assertFalse(codes[0][1]["gate"]["pass"])
        self.assertEqual(codes[1][0], 0)
        self.assertTrue(codes[1][1]["ok"])


if __name__ == "__main__":
    unittest.main()
