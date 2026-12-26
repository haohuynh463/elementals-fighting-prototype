#!/usr/bin/env python3
"""Fault-injection tests for lead_decision_gate.py (#141/#259).

Run: python3 tools/agents/lead_decision_gate/test_lead_decision_gate.py
"""

import copy
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lead_decision_gate as gate  # noqa: E402

NOW = datetime(2026, 12, 26, 9, 0, 0,
               tzinfo=timezone(timedelta(hours=7)))


def observer(remaining=42, github_attempts=12, queue_age=30.0, depth=1):
    alerts = []
    if remaining < 20:
        alerts.append("remaining_below_threshold")
    if github_attempts > 80:
        alerts.append("github_attempts_above_threshold")
    if queue_age > 60:
        alerts.append("queue_age_above_threshold")
    return {
        "status": "alert" if alerts else "ok",
        "alerts": alerts,
        "thresholds": {
            "remaining_alert_below": 20,
            "github_attempts_alert_above": 80,
            "queue_age_alert_above_seconds": 60,
        },
        "breaker": {
            "remaining": remaining,
            "limit": 200,
            "github_attempts": github_attempts,
            "github_limit": 100,
            "observed_age_seconds": 3.0,
        },
        "queue": {
            "depth": depth,
            "oldest_age_seconds": queue_age,
            "observed_age_seconds": 3.0,
        },
        "read_only": True,
        "signal_sent": False,
        "breaker_overridden": False,
    }


def worker(idle_seconds=120, backlog_ready=True, observed_at=None):
    return {
        "schema_version": 1,
        "observed_at": observed_at or NOW.isoformat(),
        "worker_id": "Dev-Gameplay",
        "idle_seconds": idle_seconds,
        "backlog_ready": backlog_ready,
        "backlog_ready_count": 2 if backlog_ready else 0,
    }


def lead_override(remaining=19, github_attempts=12, budget=1):
    return {
        "approved_by": "Lead",
        "explicit": True,
        "attempt_budget": budget,
        "breaker_before": {"remaining": remaining,
                           "github_attempts": github_attempts},
        "breaker_after": {"remaining": remaining - budget,
                          "github_attempts": github_attempts + budget},
        "reason": "production decision test",
    }


class DecideTest(unittest.TestCase):
    def decide(self, obs=None, wrk=None):
        return gate.decide(obs if obs is not None else observer(),
                           wrk if wrk is not None else worker(), NOW)

    def assert_fail_closed(self, obs=None, wrk=None, reason=None):
        with self.assertRaises(gate.FailClosed) as ctx:
            self.decide(obs, wrk)
        if reason is not None:
            self.assertEqual(ctx.exception.reason, reason)

    # --- allow / boundaries -------------------------------------------
    def test_allow_baseline(self):
        decision, code, report = self.decide()
        self.assertEqual((decision, code), ("allow", 0))
        self.assertEqual(report["reasons"], [])
        self.assertFalse(report["signal_sent"])
        self.assertFalse(report["breaker_overridden"])

    def test_boundary_remaining_20_allow_19_deny(self):
        self.assertEqual(self.decide(observer(remaining=20))[0], "allow")
        decision, code, report = self.decide(observer(remaining=19))
        self.assertEqual((decision, code), ("deny", 1))
        self.assertEqual(report["deny_reasons"],
                         ["remaining_below_threshold"])

    def test_boundary_github_80_allow_81_deny(self):
        self.assertEqual(
            self.decide(observer(github_attempts=80))[0], "allow")
        decision, code, report = self.decide(observer(github_attempts=81))
        self.assertEqual((decision, code), ("deny", 1))
        self.assertEqual(report["deny_reasons"],
                         ["github_attempts_above_threshold"])

    def test_boundary_queue_age_60_allow_61_escalate(self):
        self.assertEqual(self.decide(observer(queue_age=60))[0], "allow")
        decision, code, report = self.decide(observer(queue_age=61))
        self.assertEqual((decision, code), ("escalate", 3))
        self.assertEqual(report["escalate_reasons"],
                         ["queue_age_above_threshold"])

    def test_boundary_idle_900_allow_901_escalate_with_backlog(self):
        self.assertEqual(self.decide(wrk=worker(idle_seconds=900))[0],
                         "allow")
        decision, code, report = self.decide(wrk=worker(idle_seconds=901))
        self.assertEqual((decision, code), ("escalate", 3))
        self.assertEqual(report["escalate_reasons"],
                         ["worker_idle_with_ready_backlog"])

    def test_idle_over_900_without_backlog_allow(self):
        decision, code, _ = self.decide(
            wrk=worker(idle_seconds=5000, backlog_ready=False))
        self.assertEqual((decision, code), ("allow", 0))

    def test_empty_queue_allow(self):
        self.assertEqual(
            self.decide(observer(queue_age=0.0, depth=0))[0], "allow")

    # --- precedence / no override --------------------------------------
    def test_deny_takes_precedence_over_escalate(self):
        decision, code, report = self.decide(
            observer(remaining=5, queue_age=600),
            worker(idle_seconds=5000))
        self.assertEqual((decision, code), ("deny", 1))
        self.assertIn("remaining_below_threshold", report["reasons"])
        self.assertIn("queue_age_above_threshold", report["reasons"])
        self.assertIn("worker_idle_with_ready_backlog", report["reasons"])

    def test_bare_override_rejected_fail_closed(self):
        # Production slice (#259): a bare override is not ignored and
        # never authorizes; it is rejected fail-closed.
        wrk = worker()
        wrk["override"] = True
        self.assert_fail_closed(observer(remaining=0), wrk,
                                reason="override_rejected")

    def test_observer_override_alone_never_authorizes(self):
        obs = observer(remaining=0)
        obs["override"] = lead_override(remaining=0, budget=0)
        decision, code, report = self.decide(obs, worker())
        self.assertEqual((decision, code), ("deny", 1))
        self.assertTrue(report["override_ignored"])
        self.assertFalse(report["override_applied"])
        self.assertFalse(report["breaker_overridden"])

    # --- production slice: signal kinds / override / queue alert ---
    def test_experimental_signal_denied_at_breaker_boundaries(self):
        for obs in (observer(remaining=19),
                    observer(github_attempts=81)):
            wrk = worker()
            wrk["signal_kind"] = "experimental"
            decision, code, report = self.decide(obs, wrk)
            self.assertEqual((decision, code), ("deny", 1))
            self.assertEqual(report["signal_kind"], "experimental")

    def test_essential_signal_not_denied_but_alerted(self):
        wrk = worker()
        wrk["signal_kind"] = "essential"
        decision, code, report = self.decide(
            observer(remaining=19, github_attempts=81), wrk)
        self.assertEqual((decision, code), ("allow", 0))
        self.assertEqual(report["deny_reasons"], [])
        self.assertEqual(len(report["breaker_breach_reasons"]), 2)
        self.assertTrue(report["report_to_hao"])
        self.assertTrue(report["actionable"])

    def test_unknown_signal_kind_fail_closed(self):
        wrk = worker()
        wrk["signal_kind"] = "urgent-please"
        with self.assertRaises(gate.FailClosed):
            self.decide(observer(), wrk)

    def test_valid_lead_override_allows_with_budget_before_after(self):
        wrk = worker()
        wrk["override"] = lead_override(remaining=19, github_attempts=12)
        decision, code, report = self.decide(
            observer(remaining=19), wrk)
        self.assertEqual((decision, code), ("allow", 0))
        self.assertTrue(report["override_applied"])
        self.assertTrue(report["breaker_overridden"])
        self.assertEqual(report["overridden_reasons"],
                         ["remaining_below_threshold"])
        self.assertEqual(report["override"]["attempt_budget"], 1)
        self.assertEqual(
            report["override"]["breaker_after"],
            {"remaining": 18, "github_attempts": 13})
        self.assertTrue(report["report_to_hao"])
        self.assertTrue(report["actionable"])

    def test_override_missing_budget_before_after_rejected(self):
        for field in ("attempt_budget", "breaker_before",
                      "breaker_after", "approved_by", "explicit"):
            wrk = worker()
            override = lead_override()
            del override[field]
            wrk["override"] = override
            with self.subTest(field=field):
                self.assert_fail_closed(observer(remaining=19), wrk,
                                        reason="override_rejected")

    def test_override_non_lead_or_not_explicit_rejected(self):
        for change in ({"approved_by": "Dev-Presentation"},
                       {"explicit": False}, {"explicit": "yes"}):
            wrk = worker()
            override = lead_override()
            override.update(change)
            wrk["override"] = override
            with self.subTest(change=change):
                self.assert_fail_closed(observer(remaining=19), wrk,
                                        reason="override_rejected")

    def test_override_budget_invalid_or_above_remaining_rejected(self):
        for budget in (0, -1, True, 1.0, "1", 20):
            wrk = worker()
            wrk["override"] = lead_override(budget=budget) \
                if isinstance(budget, int) and not isinstance(budget, bool) \
                else dict(lead_override(), attempt_budget=budget)
            with self.subTest(budget=budget):
                self.assert_fail_closed(observer(remaining=19), wrk,
                                        reason="override_rejected")

    def test_override_stale_before_or_inconsistent_after_rejected(self):
        stale = lead_override(remaining=18)
        wrk = worker()
        wrk["override"] = stale
        self.assert_fail_closed(observer(remaining=19), wrk,
                                reason="override_rejected")
        bad_after = lead_override()
        bad_after["breaker_after"] = {"remaining": 19,
                                      "github_attempts": 12}
        wrk = worker()
        wrk["override"] = bad_after
        self.assert_fail_closed(observer(remaining=19), wrk,
                                reason="override_rejected")

    def test_override_does_not_waive_queue_escalate(self):
        wrk = worker()
        wrk["override"] = lead_override(remaining=19)
        decision, code, report = self.decide(
            observer(remaining=19, queue_age=61), wrk)
        self.assertEqual((decision, code), ("escalate", 3))
        self.assertFalse(report["override_applied"])
        self.assertFalse(report["breaker_overridden"])
        self.assertTrue(report["report_to_hao"])
        self.assertTrue(report["actionable"])

    def test_queue_alert_boundary_60_61_report_to_hao(self):
        _, _, report = self.decide(observer(queue_age=60))
        self.assertFalse(report["report_to_hao"])
        self.assertFalse(report["actionable"])
        self.assertFalse(report["alert"]["report_to_hao"])
        decision, code, report = self.decide(observer(queue_age=61))
        self.assertEqual((decision, code), ("escalate", 3))
        self.assertTrue(report["report_to_hao"])
        self.assertTrue(report["actionable"])
        self.assertEqual(report["alert"]["reasons"],
                         ["queue_age_above_threshold"])

    def test_production_limits_must_be_200_and_100(self):
        obs = observer()
        obs["breaker"]["limit"] = 100
        self.assert_fail_closed(obs,
                                reason="inconsistent_observer_report")
        obs = observer()
        obs["breaker"]["github_limit"] = 50
        self.assert_fail_closed(obs,
                                reason="inconsistent_observer_report")

    def test_both_deny_reasons_listed(self):
        _, _, report = self.decide(
            observer(remaining=1, github_attempts=99))
        self.assertEqual(
            report["deny_reasons"],
            ["remaining_below_threshold",
             "github_attempts_above_threshold"])

    # --- fail-closed: observer -----------------------------------------
    def test_observer_fail_closed_status(self):
        obs = observer()
        obs["status"] = "fail_closed"
        obs["reason"] = "stale_state"
        self.assert_fail_closed(obs, reason="observer_fail_closed")

    def test_observer_alerts_inconsistent_with_metrics(self):
        obs = observer(remaining=5)
        obs["alerts"] = []
        obs["status"] = "ok"
        self.assert_fail_closed(obs, reason="inconsistent_observer_report")

    def test_observer_unknown_alert(self):
        obs = observer()
        obs["alerts"] = ["something_else"]
        obs["status"] = "alert"
        self.assert_fail_closed(obs, reason="missing_or_invalid_field")

    def test_observer_missing_field(self):
        obs = observer()
        del obs["breaker"]["remaining"]
        self.assert_fail_closed(obs, reason="missing_or_invalid_field")

    def test_observer_bool_as_int(self):
        obs = observer()
        obs["breaker"]["remaining"] = True
        self.assert_fail_closed(obs, reason="missing_or_invalid_field")

    def test_observer_remaining_out_of_range(self):
        obs = observer()
        obs["breaker"]["remaining"] = 201
        self.assert_fail_closed(obs, reason="value_out_of_range")

    def test_observer_stale_observed_age(self):
        obs = observer()
        obs["queue"]["observed_age_seconds"] = 301.0
        self.assert_fail_closed(obs, reason="stale_state")

    def test_observer_observed_at_naive(self):
        obs = observer()
        obs["observed_at"] = "2026-12-26T09:00:00"
        self.assert_fail_closed(obs, reason="timestamp_without_timezone")

    def test_observer_observed_at_future(self):
        obs = observer()
        obs["observed_at"] = (NOW + timedelta(seconds=3600)).isoformat()
        self.assert_fail_closed(obs, reason="timestamp_in_future")

    def test_observer_observed_at_stale(self):
        obs = observer()
        obs["observed_at"] = (NOW - timedelta(seconds=3600)).isoformat()
        self.assert_fail_closed(obs, reason="stale_state")

    def test_observer_signal_sent_true_rejected(self):
        obs = observer()
        obs["signal_sent"] = True
        self.assert_fail_closed(obs, reason="missing_or_invalid_field")

    # --- fail-closed: worker -------------------------------------------
    def test_worker_missing_idle(self):
        wrk = worker()
        del wrk["idle_seconds"]
        self.assert_fail_closed(wrk=wrk, reason="missing_or_invalid_field")

    def test_worker_bool_as_int_idle(self):
        wrk = worker()
        wrk["idle_seconds"] = True
        self.assert_fail_closed(wrk=wrk, reason="missing_or_invalid_field")

    def test_worker_negative_idle(self):
        self.assert_fail_closed(wrk=worker(idle_seconds=-1),
                                reason="value_out_of_range")

    def test_worker_backlog_ready_not_bool(self):
        wrk = worker()
        wrk["backlog_ready"] = "yes"
        self.assert_fail_closed(wrk=wrk, reason="missing_or_invalid_field")

    def test_worker_backlog_count_inconsistent(self):
        wrk = worker(backlog_ready=True)
        wrk["backlog_ready_count"] = 0
        self.assert_fail_closed(wrk=wrk, reason="inconsistent_worker_state")

    def test_worker_unknown_schema_version(self):
        wrk = worker()
        wrk["schema_version"] = 2
        self.assert_fail_closed(wrk=wrk, reason="unsupported_schema_version")

    def test_worker_naive_timestamp(self):
        self.assert_fail_closed(
            wrk=worker(observed_at="2026-12-26T09:00:00"),
            reason="timestamp_without_timezone")

    def test_worker_future_timestamp(self):
        self.assert_fail_closed(
            wrk=worker(observed_at=(NOW + timedelta(hours=1)).isoformat()),
            reason="timestamp_in_future")

    def test_worker_stale_timestamp(self):
        self.assert_fail_closed(
            wrk=worker(observed_at=(NOW - timedelta(hours=1)).isoformat()),
            reason="stale_state")

    def test_worker_invalid_timestamp(self):
        self.assert_fail_closed(wrk=worker(observed_at="not-a-time"),
                                reason="invalid_timestamp")


    # --- QA FAIL 8083080891 F1-F3 regression ---------------------------
    def test_f1_schema_version_strict_int(self):
        for bad in (1.0, True, "1"):
            wrk = worker()
            wrk["schema_version"] = bad
            self.assert_fail_closed(
                wrk=wrk, reason="unsupported_schema_version")

    def test_f2_nonfinite_or_bool_ages_rejected(self):
        for bad in (math.nan, math.inf, -math.inf, -1.0, True):
            obs = observer()
            obs["breaker"]["observed_age_seconds"] = bad
            self.assert_fail_closed(
                obs, reason="missing_or_invalid_field")
            obs = observer()
            obs["queue"]["observed_age_seconds"] = bad
            self.assert_fail_closed(
                obs, reason="missing_or_invalid_field")
            obs = observer()
            obs["queue"]["oldest_age_seconds"] = bad
            self.assert_fail_closed(
                obs, reason="missing_or_invalid_field")

    def test_f2_nonfinite_or_negative_tuning_rejected(self):
        for bad in (math.nan, math.inf, -math.inf, -1.0, True, "300"):
            with self.assertRaises(gate.FailClosed) as ctx:
                gate.decide(observer(), worker(), NOW,
                            max_age_seconds=bad)
            self.assertEqual(ctx.exception.reason, "invalid_tuning")
            with self.assertRaises(gate.FailClosed) as ctx:
                gate.decide(observer(), worker(), NOW,
                            skew_seconds=bad)
            self.assertEqual(ctx.exception.reason, "invalid_tuning")


class CliTest(unittest.TestCase):
    def run_cli_full(self, obs, wrk, extra=()):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "lead_decision_gate.py")
        with tempfile.TemporaryDirectory() as tmp:
            obs_path = os.path.join(tmp, "observer.json")
            wrk_path = os.path.join(tmp, "worker.json")
            for path, payload in ((obs_path, obs), (wrk_path, wrk)):
                if isinstance(payload, bytes):
                    with open(path, "wb") as handle:
                        handle.write(payload)
                else:
                    with open(path, "w", encoding="utf-8") as handle:
                        handle.write(payload if isinstance(payload, str)
                                     else json.dumps(payload))
            proc = subprocess.run(
                [sys.executable, script, "--observer", obs_path,
                 "--worker", wrk_path, "--now", NOW.isoformat()]
                + list(extra),
                capture_output=True, text=True)
        return proc.returncode, json.loads(proc.stdout), proc.stderr

    def run_cli(self, obs, wrk):
        code, report, _stderr = self.run_cli_full(obs, wrk)
        return code, report

    def test_cli_allow_exit_0(self):
        code, report = self.run_cli(observer(), worker())
        self.assertEqual(code, 0)
        self.assertEqual(report["decision"], "allow")

    def test_cli_deny_exit_1(self):
        code, report = self.run_cli(observer(remaining=19), worker())
        self.assertEqual(code, 1)
        self.assertEqual(report["decision"], "deny")

    def test_cli_escalate_exit_3(self):
        code, report = self.run_cli(observer(queue_age=61), worker())
        self.assertEqual(code, 3)
        self.assertEqual(report["decision"], "escalate")

    def test_cli_valid_override_exit_0(self):
        wrk = worker()
        wrk["override"] = lead_override(remaining=19)
        code, report = self.run_cli(observer(remaining=19), wrk)
        self.assertEqual(code, 0)
        self.assertEqual(report["decision"], "allow")
        self.assertTrue(report["override_applied"])

    def test_cli_invalid_override_exit_2_no_traceback(self):
        wrk = worker()
        override = lead_override()
        del override["attempt_budget"]
        wrk["override"] = override
        code, report, stderr = self.run_cli_full(
            observer(remaining=19), wrk)
        self.assertEqual(code, 2)
        self.assertEqual(report["decision"], "fail_closed")
        self.assertEqual(report["reason"], "override_rejected")
        self.assertTrue(report["report_to_hao"])
        self.assertTrue(report["actionable"])
        self.assertEqual(stderr, "")

    def test_cli_queue_61_escalate_alert_fields(self):
        code, report = self.run_cli(observer(queue_age=61), worker())
        self.assertEqual(code, 3)
        self.assertTrue(report["report_to_hao"])
        self.assertTrue(report["actionable"])

    def test_cli_corrupt_json_exit_2(self):
        code, report = self.run_cli("{not json", worker())
        self.assertEqual(code, 2)
        self.assertEqual(report["decision"], "fail_closed")
        self.assertEqual(report["reason"], "corrupt_json")

    def test_cli_corrupt_worker_exit_2(self):
        code, report = self.run_cli(observer(), "[1,2")
        self.assertEqual(code, 2)
        self.assertEqual(report["decision"], "fail_closed")

    def test_cli_missing_file_exit_2(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "lead_decision_gate.py")
        proc = subprocess.run(
            [sys.executable, script, "--observer", "/nonexistent/o.json",
             "--worker", "/nonexistent/w.json", "--now", NOW.isoformat()],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout)["reason"],
                         "unreadable_input")


    def test_cli_f1_schema_version_float_exit_2(self):
        wrk = worker()
        wrk["schema_version"] = 1.0
        code, report, stderr = self.run_cli_full(observer(), wrk)
        self.assertEqual(code, 2)
        self.assertEqual(report["decision"], "fail_closed")
        self.assertEqual(report["reason"], "unsupported_schema_version")
        self.assertEqual(stderr, "")

    def test_cli_f2_tuning_nan_inf_negative_exit_2(self):
        # Every spelling: separated and "=" forms, signs, case,
        # overflow literals. Separated "-inf"/"-nan" must not fall
        # into argparse usage text (QA F2 re-verdict, PR #249).
        bad_values = ("nan", "NaN", "-nan", "+nan", "inf", "+inf",
                      "-inf", "infinity", "-infinity", "Infinity",
                      "-1", "-0.5", "1e999", "-1e999")
        for flag in ("--max-age-seconds", "--future-skew-seconds"):
            for bad in bad_values:
                for extra in ((flag, bad), ("%s=%s" % (flag, bad),)):
                    code, report, stderr = self.run_cli_full(
                        observer(), worker(), extra=extra)
                    self.assertEqual(code, 2, extra)
                    self.assertEqual(report["decision"], "fail_closed")
                    self.assertEqual(report["reason"], "invalid_tuning")
                    self.assertFalse(report["signal_sent"])
                    self.assertFalse(report["breaker_overridden"])
                    self.assertEqual(stderr, "")

    def test_cli_f2_tuning_finite_values_still_pass(self):
        for extra in (("--max-age-seconds", "300"),
                      ("--max-age-seconds=300",),
                      ("--future-skew-seconds", "0"),
                      ("--future-skew-seconds=30.5",)):
            code, report, stderr = self.run_cli_full(
                observer(), worker(), extra=extra)
            self.assertEqual(code, 0, extra)
            self.assertEqual(report["decision"], "allow")
            self.assertEqual(stderr, "")

    def test_cli_f2_inf_string_in_non_numeric_field(self):
        wrk = worker()
        wrk["worker_id"] = "inf"
        code, report, stderr = self.run_cli_full(observer(), wrk)
        self.assertEqual(code, 0)
        self.assertEqual(report["decision"], "allow")
        self.assertEqual(stderr, "")

    def test_cli_f2_nan_age_exit_2(self):
        obs = observer()
        obs["breaker"]["observed_age_seconds"] = math.nan
        code, report, stderr = self.run_cli_full(obs, worker())
        self.assertEqual(code, 2)
        self.assertEqual(report["decision"], "fail_closed")
        self.assertEqual(stderr, "")
        obs = observer()
        obs["queue"]["oldest_age_seconds"] = math.nan
        code, report, stderr = self.run_cli_full(obs, worker())
        self.assertEqual(code, 2)
        self.assertEqual(report["decision"], "fail_closed")
        self.assertEqual(stderr, "")

    def test_cli_f3_invalid_utf8_exit_2_no_traceback(self):
        code, report, stderr = self.run_cli_full(b"\xff\xfe", worker())
        self.assertEqual(code, 2)
        self.assertEqual(report["decision"], "fail_closed")
        self.assertEqual(report["reason"], "corrupt_json")
        self.assertEqual(stderr, "")
        code, report, stderr = self.run_cli_full(observer(), b"\xff\xfe")
        self.assertEqual(code, 2)
        self.assertEqual(report["reason"], "corrupt_json")
        self.assertEqual(stderr, "")

    def test_cli_f3_duplicate_key_exit_2(self):
        raw = json.dumps(worker())
        raw = raw.replace('"schema_version": 1',
                          '"schema_version": 1, "schema_version": 1', 1)
        code, report, stderr = self.run_cli_full(observer(), raw)
        self.assertEqual(code, 2)
        self.assertEqual(report["decision"], "fail_closed")
        self.assertEqual(report["reason"], "corrupt_json")
        self.assertEqual(stderr, "")

    def test_cli_f3_deep_nesting_exit_2_no_traceback(self):
        raw = '{"x":' * 20000 + "1" + "}" * 20000
        code, report, stderr = self.run_cli_full(raw, worker())
        self.assertEqual(code, 2)
        self.assertEqual(report["decision"], "fail_closed")
        self.assertEqual(report["reason"], "corrupt_json")
        self.assertEqual(stderr, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
