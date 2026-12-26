#!/usr/bin/env python3
"""Fault-injection tests for the canonical queue-recorded gate (#259).

Contract (Lead ASSIGN 8098965865): parse an ``ACK QUEUE-RECORDED`` into
a blocked record with blocked_by/activation/deadline; before activation
no alert/ping/takeover/continuation incident; at/after activation one
``lead_activate_queue_recorded_work`` alert to Lead and still no worker
ping; duplicate ACK idempotent; stale/malformed fail-closed.
"""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.lead_automation.queue_recorded_gate import (
    ALERT_KIND, QueueRecordedError, evaluate, parse_ack, record_ack)

ACK = """[Character/Content] ACK QUEUE-RECORDED amended Rion skills — Issue #259

event_id: content-queue-rion-skills-canonical-20261226-2126
work_key: content:queue:rion-skills:canonical-docs:v1
fence: 1
target_files: [docs/game/Characters/Rion/skills.md]
ttl_deadline: 2026-12-29T17:00:00+07:00
checkpoint: 2026-12-28T09:00:00+07:00
blocked_by: emergency-critical-canonical-docs-batch-lead-activation

Queue-record only: no branch/PR until Lead activation.
"""

BEFORE = "2026-12-27T00:30:00+07:00"
AT_ACTIVATION = "2026-12-28T09:00:00+07:00"
AFTER = "2026-12-28T10:00:00+07:00"
AFTER_DEADLINE = "2026-12-30T09:00:00+07:00"


class ParseAckTest(unittest.TestCase):
    def test_parse_blocked_state_blocked_by_activation_deadline(self):
        record = parse_ack(ACK)
        self.assertEqual(record["role"], "Character/Content")
        self.assertEqual(record["state"], "blocked")
        self.assertEqual(
            record["blocked_by"],
            ["emergency-critical-canonical-docs-batch-lead-activation"])
        self.assertEqual(record["activation_at"], AT_ACTIVATION)
        self.assertEqual(record["checkpoint"], AT_ACTIVATION)
        self.assertEqual(record["deadline"], "2026-12-29T17:00:00+07:00")
        self.assertEqual(record["target_files"],
                         ["docs/game/Characters/Rion/skills.md"])
        self.assertEqual(record["fence"], 1)
        self.assertEqual(
            record["dedupe_key"],
            "queue-recorded:content:queue:rion-skills:canonical-docs:v1")

    def test_explicit_activation_at_overrides_checkpoint(self):
        body = ACK.replace(
            "blocked_by:", "activation_at: 2026-12-28T12:00:00+07:00\n"
            "blocked_by:")
        record = parse_ack(body)
        self.assertEqual(record["activation_at"],
                         "2026-12-28T12:00:00+07:00")
        self.assertEqual(record["checkpoint"], AT_ACTIVATION)

    def test_blocked_by_list_and_state_alias(self):
        body = ACK.replace(
            "blocked_by: emergency-critical-canonical-docs-batch-lead-"
            "activation",
            "state: queue-recorded\nblocked_by: [gate-a, gate-b]")
        record = parse_ack(body)
        self.assertEqual(record["state"], "blocked")
        self.assertEqual(record["blocked_by"], ["gate-a", "gate-b"])

    def test_quoted_fields_do_not_override_own_fields(self):
        body = ACK + (
            "\n> checkpoint: 2026-12-27T09:00:00+07:00\n"
            "```\ncheckpoint: 2026-12-27T09:00:00+07:00\n```\n"
            "~~~\nblocked_by: quoted-blocker\n~~~\n")
        record = parse_ack(body)
        self.assertEqual(record["activation_at"], AT_ACTIVATION)
        self.assertEqual(
            record["blocked_by"],
            ["emergency-critical-canonical-docs-batch-lead-activation"])


class EvaluateTest(unittest.TestCase):
    def test_before_activation_is_silent(self):
        decision = evaluate(parse_ack(ACK), BEFORE, {})
        self.assertEqual(decision["action"], "none")
        self.assertEqual(decision["reason"], "before_activation")
        self.assertEqual(decision["record_state"], "blocked")
        self.assertIsNone(decision["alert"])
        self.assertFalse(decision["ping_worker"])
        self.assertFalse(decision["takeover_allowed"])
        self.assertFalse(decision["continuation_incident"])
        self.assertGreater(decision["seconds_until_activation"], 0)
        self.assertIn("overhead_ms", decision)

    def test_at_activation_alerts_lead_never_worker(self):
        decision = evaluate(parse_ack(ACK), AT_ACTIVATION, {})
        self.assertEqual(decision["action"], "alert_lead")
        self.assertEqual(decision["alert"], ALERT_KIND)
        self.assertEqual(decision["alert_to"], "lead")
        self.assertEqual(decision["reason"], "activation_due")
        self.assertEqual(decision["record_state"], "activation_due")
        self.assertFalse(decision["ping_worker"])
        self.assertFalse(decision["takeover_allowed"])
        self.assertFalse(decision["continuation_incident"])

    def test_after_activation_alerts_exactly_once(self):
        record = parse_ack(ACK)
        first = evaluate(record, AFTER, {})
        second = evaluate(record, AFTER, first["state"])
        third = evaluate(record, AFTER_DEADLINE, second["state"])
        self.assertEqual(first["action"], "alert_lead")
        self.assertEqual(second["action"], "none")
        self.assertEqual(second["reason"], "already_alerted")
        self.assertTrue(second["already_alerted"])
        self.assertEqual(third["action"], "none")

    def test_after_deadline_still_alerts_lead_not_silence(self):
        decision = evaluate(parse_ack(ACK), AFTER_DEADLINE, {})
        self.assertEqual(decision["action"], "alert_lead")
        self.assertEqual(decision["reason"],
                         "activation_and_deadline_passed")
        self.assertFalse(decision["ping_worker"])

    def test_evaluate_accepts_ack_body_and_does_not_mutate_inputs(self):
        state = {"records": {}, "alerted_keys": [],
                 "status_seq_watermark": 1600}
        snapshot = copy.deepcopy(state)
        decision = evaluate(ACK, AFTER, state, status_seq=1615)
        self.assertEqual(decision["action"], "alert_lead")
        self.assertEqual(state, snapshot)
        self.assertEqual(decision["state"]["status_seq_watermark"], 1615)


class DuplicateAckTest(unittest.TestCase):
    def test_duplicate_ack_idempotent_even_with_amended_text(self):
        first = record_ack({}, ACK)
        amended = ACK.replace("Queue-record only: no branch/PR until "
                              "Lead activation.",
                              "Amended descriptive text, same fields.")
        second = record_ack(first["state"], amended)
        self.assertFalse(first["duplicate"])
        self.assertTrue(second["duplicate"])
        self.assertFalse(second["superseded"])
        self.assertEqual(second["record"]["fingerprint"],
                         first["record"]["fingerprint"])
        self.assertEqual(len(second["state"]["records"]), 1)

    def test_conflicting_ack_rejected_without_supersede(self):
        first = record_ack({}, ACK)
        conflicting = ACK.replace("2026-12-28T09:00:00+07:00",
                                  "2026-12-28T12:00:00+07:00")
        with self.assertRaises(QueueRecordedError):
            record_ack(first["state"], conflicting)

    def test_supersede_replaces_and_rearms_alert(self):
        first = record_ack({}, ACK)
        alerted = evaluate(first["record"], AFTER, first["state"])
        conflicting = ACK.replace("2026-12-28T09:00:00+07:00",
                                  "2026-12-28T12:00:00+07:00")
        replaced = record_ack(alerted["state"], conflicting, supersede=True)
        self.assertTrue(replaced["superseded"])
        decision = evaluate(replaced["record"],
                            "2026-12-28T12:30:00+07:00",
                            replaced["state"])
        self.assertEqual(decision["action"], "alert_lead")


class StaleMalformedTest(unittest.TestCase):
    def test_stale_status_seq_rejected_no_alert(self):
        state = {"records": {}, "alerted_keys": [],
                 "status_seq_watermark": 1615}
        decision = evaluate(parse_ack(ACK), AFTER, state, status_seq=1600)
        self.assertEqual(decision["action"], "reject")
        self.assertEqual(decision["reason"], "stale_status_seq")
        self.assertTrue(decision["stale"])
        self.assertIsNone(decision["alert"])
        self.assertFalse(decision["ping_worker"])
        self.assertEqual(decision["state"]["status_seq_watermark"], 1615)
        self.assertEqual(decision["state"]["alerted_keys"], [])

    def test_evaluation_before_recorded_at_rejected(self):
        body = ACK.replace(
            "blocked_by:",
            "recorded_at: 2026-12-26T23:36:00+07:00\nblocked_by:")
        decision = evaluate(parse_ack(body),
                            "2026-12-26T23:00:00+07:00", {})
        self.assertEqual(decision["action"], "reject")
        self.assertEqual(decision["reason"], "stale_evaluation_time")
        self.assertTrue(decision["stale"])

    def test_malformed_acks_fail_closed(self):
        cases = {
            "empty": "",
            "wrong_header": ACK.replace("ACK QUEUE-RECORDED", "ACK"),
            "missing_event": ACK.replace(
                "event_id: content-queue-rion-skills-canonical-"
                "20261226-2126\n", ""),
            "missing_blocked_by": ACK.replace(
                "blocked_by: emergency-critical-canonical-docs-batch-"
                "lead-activation\n", ""),
            "empty_blocked_by": ACK.replace(
                "blocked_by: emergency-critical-canonical-docs-batch-"
                "lead-activation", "blocked_by: []"),
            "missing_checkpoint": ACK.replace(
                "checkpoint: 2026-12-28T09:00:00+07:00\n", ""),
            "naive_checkpoint": ACK.replace(
                "2026-12-28T09:00:00+07:00", "2026-12-28T09:00:00"),
            "bad_deadline": ACK.replace(
                "2026-12-29T17:00:00+07:00", "next-week"),
            "deadline_before_activation": ACK.replace(
                "2026-12-29T17:00:00+07:00", "2026-12-28T08:00:00+07:00"),
            "conflicting_checkpoint": ACK + (
                "\ncheckpoint: 2026-12-28T12:00:00+07:00\n"),
            "bad_state": ACK.replace(
                "blocked_by:", "state: working\nblocked_by:"),
            "bad_fence": ACK.replace("fence: 1", "fence: zero"),
            "unsafe_target": ACK.replace(
                "docs/game/Characters/Rion/skills.md", "../outside.md"),
            "empty_targets": ACK.replace(
                "[docs/game/Characters/Rion/skills.md]", "[]"),
        }
        for name, body in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(QueueRecordedError):
                    parse_ack(body)

    def test_malformed_record_and_now_fail_closed(self):
        record = parse_ack(ACK)
        broken = dict(record, blocked_by=[])
        with self.assertRaises(QueueRecordedError):
            evaluate(broken, AFTER, {})
        with self.assertRaises(QueueRecordedError):
            evaluate(record, "2026-12-28T10:00:00", {})
        with self.assertRaises(QueueRecordedError):
            evaluate(record, AFTER, {"records": []})


class PersistedRecordValidationTest(unittest.TestCase):
    """QA FAIL 8099585665 probes: malformed persisted records and
    conflicting alias spellings must fail closed, never alert."""

    def test_malformed_persisted_records_fail_closed(self):
        record = parse_ack(ACK)
        cases = {
            # Bare string must not split into characters / bypass
            # the unsafe-path check.
            "blocked_by_str": dict(record, blocked_by="gate-a"),
            "target_files_str_unsafe": dict(
                record, target_files="../outside.md"),
            "target_files_list_unsafe": dict(
                record, target_files=["../outside.md"]),
            "target_files_absolute": dict(
                record, target_files=["/etc/passwd"]),
            "blocked_by_empty_item": dict(record, blocked_by=[""]),
            "blocked_by_non_str_item": dict(record, blocked_by=[123]),
            "target_files_empty_item": dict(record, target_files=[""]),
            "blocked_by_duplicate": dict(
                record, blocked_by=["gate-a", "gate-a"]),
            "fence_zero": dict(record, fence=0),
            "fence_negative": dict(record, fence=-1),
            "fence_str": dict(record, fence="1"),
            "fence_bool": dict(record, fence=True),
            "event_id_non_str": dict(record, event_id=123),
            "work_key_empty": dict(record, work_key="  "),
            "role_missing": {k: v for k, v in record.items()
                             if k != "role"},
            "state_non_str": dict(record, state=123),
            "activation_non_str": dict(record, activation_at=123),
            "dedupe_key_tampered": dict(record, dedupe_key="other"),
            "fingerprint_tampered": dict(record, fingerprint="0" * 64),
            "alias_deadline_conflict": dict(
                record, ttl_deadline="2026-12-30T17:00:00+07:00"),
            "alias_activation_conflict": dict(
                record, activate_at="2026-12-28T12:00:00+07:00"),
        }
        for name, broken in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(QueueRecordedError):
                    evaluate(broken, AFTER, {})
                with self.assertRaises(QueueRecordedError):
                    record_ack({}, broken)

    def test_alias_only_record_normalized_and_equal_alias_ok(self):
        record = parse_ack(ACK)
        alias_only = dict(record)
        alias_only["ttl_deadline"] = alias_only.pop("deadline")
        alias_only["activate_at"] = alias_only.pop("activation_at")
        decision = evaluate(alias_only, AFTER, {})
        self.assertEqual(decision["action"], "alert_lead")
        equal = dict(record, ttl_deadline=record["deadline"],
                     activate_at=record["activation_at"])
        self.assertEqual(evaluate(equal, AFTER, {})["action"],
                         "alert_lead")

    def test_conflicting_alias_fields_in_ack_fail_closed(self):
        conflicting_deadline = ACK.replace(
            "blocked_by:",
            "deadline: 2026-12-30T17:00:00+07:00\nblocked_by:")
        with self.assertRaises(QueueRecordedError):
            parse_ack(conflicting_deadline)
        conflicting_activation = ACK.replace(
            "blocked_by:",
            "activation_at: 2026-12-28T12:00:00+07:00\n"
            "activate_at: 2026-12-28T13:00:00+07:00\nblocked_by:")
        with self.assertRaises(QueueRecordedError):
            parse_ack(conflicting_activation)
        # Same instant in both spellings is not a conflict.
        equal_alias = ACK.replace(
            "blocked_by:",
            "deadline: 2026-12-29T17:00:00+07:00\n"
            "activation_at: 2026-12-28T09:00:00+07:00\n"
            "activate_at: 2026-12-28T09:00:00+07:00\nblocked_by:")
        self.assertEqual(parse_ack(equal_alias)["deadline"],
                         "2026-12-29T17:00:00+07:00")

    def test_malformed_state_and_status_seq_fail_closed(self):
        record = parse_ack(ACK)
        with self.assertRaises(QueueRecordedError):
            evaluate(record, AFTER, {"alerted_keys": [123]})
        with self.assertRaises(QueueRecordedError):
            evaluate(record, AFTER, {}, status_seq=True)
        with self.assertRaises(QueueRecordedError):
            evaluate(record, AFTER, {}, status_seq=-1)


class CliTest(unittest.TestCase):
    def run_cli(self, ack_text, now, state_path=None):
        with tempfile.TemporaryDirectory() as tmp:
            ack_path = Path(tmp) / "ack.md"
            ack_path.write_text(ack_text, encoding="utf-8")
            cmd = [sys.executable, "-m",
                   "tools.lead_automation.queue_recorded_gate",
                   "--ack-file", str(ack_path), "--now", now]
            if state_path:
                cmd += ["--state-file", str(state_path)]
            return subprocess.run(cmd, capture_output=True, text=True,
                                  cwd=Path(__file__).resolve().parents[2])

    def test_cli_before_and_after_activation_with_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            before = self.run_cli(ACK, BEFORE, state_path)
            self.assertEqual(before.returncode, 0, before.stderr)
            self.assertEqual(json.loads(before.stdout)["action"], "none")
            after = self.run_cli(ACK, AFTER, state_path)
            self.assertEqual(after.returncode, 0, after.stderr)
            decision = json.loads(after.stdout)
            self.assertEqual(decision["action"], "alert_lead")
            # ACK was already recorded by the before-activation run.
            self.assertTrue(decision["duplicate_ack"])
            replay = self.run_cli(ACK, AFTER, state_path)
            replay_decision = json.loads(replay.stdout)
            self.assertEqual(replay_decision["action"], "none")
            self.assertTrue(replay_decision["duplicate_ack"])

    def test_cli_malformed_ack_exit_2_no_ping(self):
        result = self.run_cli("not an ack", AFTER)
        self.assertEqual(result.returncode, 2)
        decision = json.loads(result.stdout)
        self.assertEqual(decision["action"], "reject")
        self.assertFalse(decision["ping_worker"])


if __name__ == "__main__":
    unittest.main()
