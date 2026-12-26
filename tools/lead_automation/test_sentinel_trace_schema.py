#!/usr/bin/env python3
"""Acceptance fixtures for sentinel_trace_schema (Issue #259)."""

import copy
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
                 "2026-12-26T19:39:00Z"),
        start("run-004", "run-003", "2026-12-26T19:39:30Z", 30),
        exit_rec("run-004", "run-003", "2026-12-26T19:39:30Z",
                 "2026-12-26T20:04:30Z"),
    ]


class ValidChainTest(unittest.TestCase):
    def test_valid_chain_passes(self):
        self.assertEqual(validate_chain(valid_chain()), [])

    def test_gate_passes_strict(self):
        gate = fallback_reduction_gate(valid_chain())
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


if __name__ == "__main__":
    unittest.main()
