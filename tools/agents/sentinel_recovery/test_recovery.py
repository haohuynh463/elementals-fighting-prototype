#!/usr/bin/env python3
"""Fault-injection tests for recovery.py (Issue #259, acceptance A4)."""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import recovery  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def passing_evidence():
    """A real reboot canary that passes every gate check."""
    return {
        "schema_version": 1,
        "role": "Dev-Platform",
        "fence": 1,
        "evaluated_at": "2026-12-27T23:00:00+07:00",
        "cron_fallback": {
            "enabled": True, "interval_minutes": 15,
            "last_run_at": "2026-12-27T22:57:00+07:00",
            "next_run_at": "2026-12-27T23:12:00+07:00"},
        "hook": {"enabled": True, "interval_seconds": 60,
                 "last_poll_at": "2026-12-27T22:59:30+07:00"},
        "sentinel": {
            "autostart_after_boot": True,
            "boot_at": "2026-12-27T22:01:00+07:00",
            "started_at": "2026-12-27T22:01:20+07:00",
            "last_heartbeat_at": "2026-12-27T22:59:40+07:00",
            "chain": [
                {"kind": "start", "at": "2026-12-27T21:58:00+07:00"},
                {"kind": "heartbeat", "at": "2026-12-27T22:00:00+07:00"},
                {"kind": "exit", "at": "2026-12-27T22:00:40+07:00"},
                {"kind": "start", "at": "2026-12-27T22:01:20+07:00"},
                {"kind": "heartbeat", "at": "2026-12-27T22:03:00+07:00"}]},
        "canary": {
            "reboot_at": "2026-12-27T22:01:00+07:00",
            "event_id": "platform-reboot-canary-1",
            "pickup_seconds": 42, "duplicate_attempts": 0,
            "missed_events": 0, "card_count_routine": 0},
        "ack": {"event_id": "platform-reboot-canary-1",
                "assigned_at": "2026-12-27T22:02:00+07:00",
                "ack_at": "2026-12-27T22:02:42+07:00",
                "ping_count": 0, "escalation_count": 0,
                "last_escalated_event_id": None},
        "deadman": {"external_wired": False, "owner": "Dev-Platform",
                    "ack_threshold_seconds": 60,
                    "ping_interval_seconds": 300,
                    "max_pings": 2, "max_escalations": 1},
    }


def check_status(decision, name):
    for check in decision["checks"]:
        if check["name"] == name:
            return check["status"]
    return None


class GateTests(unittest.TestCase):
    def evaluate(self, evidence, **kwargs):
        kwargs.setdefault("expected_role", "Dev-Platform")
        kwargs.setdefault("expected_fence", 1)
        return recovery.evaluate(evidence, **kwargs)

    def test_real_canary_pass_allows_disable(self):
        decision = self.evaluate(passing_evidence(),
                                 request="disable-cron-fallback")
        self.assertEqual(decision["status"], "pass")
        self.assertTrue(decision["canary_pass"])
        self.assertTrue(decision["allow_disable_cron_fallback"])

    def test_reboot_without_autostart_fails_closed(self):
        evidence = passing_evidence()
        evidence["sentinel"]["autostart_after_boot"] = False
        decision = self.evaluate(evidence, request="disable-cron-fallback")
        self.assertEqual(check_status(decision, "sentinel_autostart"),
                         "fail")
        self.assertFalse(decision["allow_disable_cron_fallback"])

    def test_sentinel_started_before_reboot_fails(self):
        evidence = passing_evidence()
        evidence["sentinel"]["started_at"] = "2026-12-27T21:59:00+07:00"
        decision = self.evaluate(evidence)
        self.assertEqual(check_status(decision, "sentinel_autostart"),
                         "fail")
        self.assertFalse(decision["allow_disable_cron_fallback"])

    def test_cron_disabled_before_canary_fails(self):
        evidence = passing_evidence()
        evidence["cron_fallback"]["enabled"] = False
        evidence["canary"] = None
        decision = self.evaluate(evidence)
        self.assertEqual(
            check_status(decision, "cron_disabled_without_canary"), "fail")
        self.assertFalse(decision["allow_disable_cron_fallback"])

    def test_missing_canary_is_unknown_not_pass(self):
        evidence = passing_evidence()
        evidence["canary"] = None
        decision = self.evaluate(evidence)
        self.assertEqual(decision["status"], "unknown")
        self.assertFalse(decision["canary_pass"])
        self.assertFalse(decision["allow_disable_cron_fallback"])

    def test_null_canary_fields_are_unknown(self):
        evidence = passing_evidence()
        evidence["canary"]["pickup_seconds"] = None
        evidence["canary"]["duplicate_attempts"] = None
        decision = self.evaluate(evidence)
        self.assertEqual(check_status(decision, "canary_pickup"), "unknown")
        self.assertEqual(
            check_status(decision, "canary_duplicate_attempts"), "unknown")
        self.assertFalse(decision["allow_disable_cron_fallback"])

    def test_sentinel_pid_dead_heartbeat_stale_fails(self):
        evidence = passing_evidence()
        evidence["sentinel"]["last_heartbeat_at"] = \
            "2026-12-27T22:40:00+07:00"
        decision = self.evaluate(evidence)
        self.assertEqual(
            check_status(decision, "sentinel_heartbeat_fresh"), "fail")
        self.assertFalse(decision["allow_disable_cron_fallback"])

    def test_chain_without_restart_fails(self):
        evidence = passing_evidence()
        evidence["sentinel"]["chain"] = [
            {"kind": "start", "at": "2026-12-27T21:58:00+07:00"},
            {"kind": "exit", "at": "2026-12-27T22:00:40+07:00"}]
        decision = self.evaluate(evidence)
        self.assertEqual(check_status(decision, "heartbeat_chain"), "fail")

    def test_chain_abnormal_gap_fails(self):
        evidence = passing_evidence()
        evidence["sentinel"]["chain"][4]["at"] = \
            "2026-12-27T22:20:00+07:00"
        decision = self.evaluate(evidence)
        self.assertEqual(check_status(decision, "heartbeat_chain"), "fail")

    def test_ancient_chain_not_bound_to_reboot_fails(self):
        # QA seam 1: a self-consistent 2020 chain must not pass a
        # 2026 reboot canary.
        evidence = passing_evidence()
        evidence["sentinel"]["chain"] = [
            {"kind": "start", "at": "2020-01-01T00:00:00+07:00"},
            {"kind": "exit", "at": "2020-01-01T00:01:00+07:00"},
            {"kind": "start", "at": "2020-01-01T00:02:00+07:00"}]
        decision = self.evaluate(evidence,
                                 request="disable-cron-fallback")
        self.assertEqual(check_status(decision, "heartbeat_chain"), "fail")
        self.assertFalse(decision["canary_pass"])
        self.assertFalse(decision["allow_disable_cron_fallback"])

    def test_chain_next_start_must_match_started_at(self):
        evidence = passing_evidence()
        evidence["sentinel"]["chain"][3]["at"] = \
            "2026-12-27T22:01:50+07:00"
        decision = self.evaluate(evidence,
                                 request="disable-cron-fallback")
        self.assertEqual(check_status(decision, "heartbeat_chain"), "fail")
        self.assertFalse(decision["allow_disable_cron_fallback"])

    def test_future_reboot_boot_started_chain_fail(self):
        # QA seam 1: timestamps after evaluated_at never allow.
        evidence = passing_evidence()
        evidence["canary"]["reboot_at"] = "2027-12-27T22:01:00+07:00"
        evidence["sentinel"]["boot_at"] = "2027-12-27T22:01:00+07:00"
        evidence["sentinel"]["started_at"] = "2027-12-27T22:01:20+07:00"
        decision = self.evaluate(evidence,
                                 request="disable-cron-fallback")
        self.assertEqual(check_status(decision, "sentinel_autostart"),
                         "fail")
        self.assertFalse(decision["allow_disable_cron_fallback"])

        evidence = passing_evidence()
        evidence["sentinel"]["chain"] = [
            {"kind": "start", "at": "2027-12-27T21:58:00+07:00"},
            {"kind": "exit", "at": "2027-12-27T22:00:40+07:00"},
            {"kind": "start", "at": "2027-12-27T22:01:20+07:00"}]
        decision = self.evaluate(evidence,
                                 request="disable-cron-fallback")
        self.assertEqual(check_status(decision, "heartbeat_chain"), "fail")
        self.assertFalse(decision["allow_disable_cron_fallback"])

    def test_disable_requires_expected_role_fence_and_owner(self):
        # QA seam 5 / Lead fail-closed decision.
        decision = self.evaluate(passing_evidence(),
                                 expected_role=None,
                                 request="disable-cron-fallback")
        self.assertEqual(check_status(decision, "role_match"), "unknown")
        self.assertEqual(decision["status"], "unknown")
        self.assertFalse(decision["allow_disable_cron_fallback"])

        decision = self.evaluate(passing_evidence(),
                                 expected_fence=None,
                                 request="disable-cron-fallback")
        self.assertEqual(check_status(decision, "fence_match"), "unknown")
        self.assertEqual(decision["status"], "unknown")
        self.assertFalse(decision["allow_disable_cron_fallback"])

        evidence = passing_evidence()
        evidence["deadman"]["owner"] = None
        decision = self.evaluate(evidence,
                                 request="disable-cron-fallback")
        self.assertEqual(check_status(decision, "deadman_owner"),
                         "unknown")
        self.assertFalse(decision["allow_disable_cron_fallback"])

    def test_validate_without_binding_never_allows(self):
        decision = recovery.evaluate(passing_evidence())
        self.assertEqual(decision["status"], "pass")
        self.assertFalse(decision["allow_disable_cron_fallback"])

    def test_hook_silent_fails(self):
        evidence = passing_evidence()
        evidence["hook"]["last_poll_at"] = "2026-12-27T22:30:00+07:00"
        decision = self.evaluate(evidence)
        self.assertEqual(check_status(decision, "hook_alive"), "fail")
        self.assertFalse(decision["allow_disable_cron_fallback"])

    def test_hook_disabled_fails_and_unknown_hook_is_unknown(self):
        evidence = passing_evidence()
        evidence["hook"]["enabled"] = False
        self.assertEqual(check_status(self.evaluate(evidence),
                                      "hook_alive"), "fail")
        evidence = passing_evidence()
        evidence["hook"]["last_poll_at"] = None
        self.assertEqual(check_status(self.evaluate(evidence),
                                      "hook_alive"), "unknown")

    def test_canary_thresholds(self):
        for field, value in (("pickup_seconds", 61),
                             ("duplicate_attempts", 1),
                             ("missed_events", 1),
                             ("card_count_routine", 1)):
            evidence = passing_evidence()
            evidence["canary"][field] = value
            decision = self.evaluate(evidence)
            self.assertFalse(decision["canary_pass"], field)
            self.assertFalse(decision["allow_disable_cron_fallback"], field)

    def test_wrong_role_and_fence_fail(self):
        evidence = passing_evidence()
        decision = self.evaluate(evidence, expected_role="QA")
        self.assertEqual(check_status(decision, "role_match"), "fail")
        self.assertFalse(decision["allow_disable_cron_fallback"])
        decision = self.evaluate(evidence, expected_fence=2)
        self.assertEqual(check_status(decision, "fence_match"), "fail")
        self.assertFalse(decision["allow_disable_cron_fallback"])


class MalformedTests(unittest.TestCase):
    def assert_malformed(self, evidence, code=None):
        with self.assertRaises(recovery.Malformed) as caught:
            recovery.evaluate(evidence)
        if code:
            self.assertEqual(caught.exception.code, code)

    def test_extra_and_missing_keys(self):
        evidence = passing_evidence()
        evidence["surprise"] = 1
        self.assert_malformed(evidence, "exact_keys")
        evidence = passing_evidence()
        del evidence["canary"]["event_id"]
        self.assert_malformed(evidence, "exact_keys")

    def test_bool_is_not_int(self):
        evidence = passing_evidence()
        evidence["canary"]["duplicate_attempts"] = False
        self.assert_malformed(evidence, "bad_nonneg_int")
        evidence = passing_evidence()
        evidence["fence"] = True
        self.assert_malformed(evidence, "bad_fence")

    def test_bad_role_schema_and_timestamps(self):
        evidence = passing_evidence()
        evidence["role"] = "Dev-Android"
        self.assert_malformed(evidence, "bad_role")
        evidence = passing_evidence()
        evidence["schema_version"] = 2
        self.assert_malformed(evidence, "bad_schema_version")
        evidence = passing_evidence()
        evidence["evaluated_at"] = "2026-12-27T23:00:00"
        self.assert_malformed(evidence, "naive_timestamp")
        evidence = passing_evidence()
        evidence["hook"]["last_poll_at"] = "not-a-time"
        self.assert_malformed(evidence, "bad_timestamp")

    def test_chain_not_monotonic_and_bad_kind(self):
        evidence = passing_evidence()
        evidence["sentinel"]["chain"][1]["at"] = \
            "2026-12-27T21:00:00+07:00"
        self.assert_malformed(evidence, "chain_not_monotonic")
        evidence = passing_evidence()
        evidence["sentinel"]["chain"][0]["kind"] = "restart"
        self.assert_malformed(evidence, "bad_chain_kind")

    def test_schema_version_must_be_real_int(self):
        # QA seam 2: 1.0 == 1 in Python but is not schema_version 1.
        for value in (1.0, "1", [1], {"v": 1}, True, None):
            evidence = passing_evidence()
            evidence["schema_version"] = value
            self.assert_malformed(evidence, "bad_schema_version")

    def test_negative_counts_rejected(self):
        evidence = passing_evidence()
        evidence["canary"]["missed_events"] = -1
        self.assert_malformed(evidence, "bad_nonneg_int")


class EscalationTests(unittest.TestCase):
    def overdue(self, **ack_overrides):
        evidence = passing_evidence()
        evidence["ack"].update({
            "event_id": "evt-overdue",
            "assigned_at": "2026-12-27T22:40:00+07:00",
            "ack_at": None, "ping_count": 0, "escalation_count": 0,
            "last_escalated_event_id": None})
        evidence["ack"].update(ack_overrides)
        return evidence

    def test_ack_present_or_within_threshold_no_action(self):
        self.assertEqual(
            recovery.escalation_decision(passing_evidence())["action"],
            "none")
        evidence = self.overdue(
            assigned_at="2026-12-27T22:59:30+07:00")
        self.assertEqual(
            recovery.escalation_decision(evidence)["action"], "none")

    def test_ack_overdue_pings_then_escalates(self):
        # Age 1200s: pings due capped at max_pings=2.
        self.assertEqual(
            recovery.escalation_decision(self.overdue())["action"], "ping")
        self.assertEqual(
            recovery.escalation_decision(
                self.overdue(ping_count=1))["action"], "ping")
        self.assertEqual(
            recovery.escalation_decision(
                self.overdue(ping_count=2))["action"], "escalate")

    def test_duplicate_escalate_replay_suppressed(self):
        decision = recovery.escalation_decision(self.overdue(
            ping_count=2, escalation_count=1,
            last_escalated_event_id="evt-overdue"))
        self.assertEqual(decision["action"], "suppressed_duplicate")
        decision = recovery.escalation_decision(self.overdue(
            ping_count=2, escalation_count=1,
            last_escalated_event_id="evt-other"))
        self.assertEqual(decision["action"], "suppressed_duplicate")

    def test_null_ack_counts_are_unknown_not_zero(self):
        # QA seam 4: null ping/escalation counts are missing evidence.
        for overrides in ({"ping_count": None},
                          {"escalation_count": None},
                          {"ping_count": None, "escalation_count": None},
                          {"ping_count": 2, "escalation_count": None}):
            decision = recovery.escalation_decision(
                self.overdue(**overrides))
            self.assertEqual(decision["action"], "unknown", overrides)

    def test_unknown_ack_state_never_escalates_blindly(self):
        evidence = passing_evidence()
        evidence["ack"] = None
        self.assertEqual(
            recovery.escalation_decision(evidence)["action"], "unknown")


class CliTests(unittest.TestCase):
    def run_cli(self, payload_text, *extra):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "evidence.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(payload_text)
            before = pathlib.Path(path).read_bytes()
            proc = subprocess.run(
                [sys.executable, os.path.join(HERE, "recovery.py"),
                 "validate", "--input", path,
                 "--expected-role", "Dev-Platform",
                 "--expected-fence", "1", *extra],
                capture_output=True, text=True)
            after = pathlib.Path(path).read_bytes()
            self.assertEqual(before, after)  # zero-write
            self.assertEqual(len(proc.stdout.strip().splitlines()), 1)
            return proc.returncode, json.loads(proc.stdout)

    def test_cli_pass_and_disable_request(self):
        code, out = self.run_cli(json.dumps(passing_evidence()),
                                 "--request", "disable-cron-fallback")
        self.assertEqual(code, 0)
        self.assertTrue(out["allow_disable_cron_fallback"])

    def test_cli_gate_fail_exit_1(self):
        evidence = passing_evidence()
        evidence["canary"] = None
        code, out = self.run_cli(json.dumps(evidence),
                                 "--request", "disable-cron-fallback")
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "unknown")

    def test_cli_malformed_one_line_json_exit_2(self):
        for payload, code_name in (
                ("{not json", "invalid_json"),
                ('{"a": NaN}', "non_finite_number"),
                ('{"a": 1, "a": 2}', "duplicate_key")):
            code, out = self.run_cli(payload)
            self.assertEqual(code, 2, payload)
            self.assertEqual(out["status"], "malformed")
            self.assertEqual(out["error"], code_name)

    def test_cli_invalid_utf8_one_line_json_exit_2(self):
        # QA seam 3: bad UTF-8 bytes, no traceback / rc 1.
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "evidence.json")
            with open(path, "wb") as handle:
                handle.write(b'{"schema_version": 1, "x": "\xff"}')
            proc = subprocess.run(
                [sys.executable, os.path.join(HERE, "recovery.py"),
                 "validate", "--input", path,
                 "--expected-role", "Dev-Platform",
                 "--expected-fence", "1",
                 "--request", "disable-cron-fallback"],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(proc.stderr, "")
            self.assertEqual(len(proc.stdout.strip().splitlines()), 1)
            out = json.loads(proc.stdout)
            self.assertEqual(out["status"], "malformed")
            self.assertEqual(out["error"], "invalid_utf8")

    def test_cli_disable_without_expected_binding_exit_1(self):
        # QA seam 5: omitting --expected-role/--expected-fence on a
        # disable-cron-fallback request never allows, exit 1.
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "evidence.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(passing_evidence()))
            for extra in ([], ["--expected-role", "Dev-Platform"],
                          ["--expected-fence", "1"]):
                proc = subprocess.run(
                    [sys.executable, os.path.join(HERE, "recovery.py"),
                     "validate", "--input", path, *extra,
                     "--request", "disable-cron-fallback"],
                    capture_output=True, text=True)
                self.assertEqual(proc.returncode, 1, extra)
                out = json.loads(proc.stdout)
                self.assertEqual(out["status"], "unknown", extra)
                self.assertFalse(out["allow_disable_cron_fallback"], extra)

    def test_cli_disable_owner_null_exit_1(self):
        evidence = passing_evidence()
        evidence["deadman"]["owner"] = None
        code, out = self.run_cli(json.dumps(evidence),
                                 "--request", "disable-cron-fallback")
        self.assertEqual(code, 1)
        self.assertFalse(out["allow_disable_cron_fallback"])

    def test_cli_symlink_input_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = os.path.join(tmp, "real.json")
            link = os.path.join(tmp, "link.json")
            with open(real, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(passing_evidence()))
            os.symlink(real, link)
            proc = subprocess.run(
                [sys.executable, os.path.join(HERE, "recovery.py"),
                 "validate", "--input", link],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(json.loads(proc.stdout)["error"],
                             "symlink_input")


if __name__ == "__main__":
    unittest.main()
