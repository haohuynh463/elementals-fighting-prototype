#!/usr/bin/env python3
"""Fault-injection tests for caller_adapter.py (#259).

Run: python3 tools/agents/lead_decision_gate/test_caller_adapter.py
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
import caller_adapter  # noqa: E402
from caller_adapter import CallerAdapter  # noqa: E402

NOW = datetime(2026, 12, 27, 11, 0, 0,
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
        "breaker": {"remaining": remaining, "limit": 200,
                    "github_attempts": github_attempts,
                    "github_limit": 100, "observed_age_seconds": 3.0},
        "queue": {"depth": depth, "oldest_age_seconds": queue_age,
                  "observed_age_seconds": 3.0},
        "read_only": True, "signal_sent": False,
        "breaker_overridden": False,
    }


def request(signal_kind="controlled", override=None, observed_at=None):
    req = {"schema_version": 1,
           "observed_at": observed_at or NOW.isoformat(),
           "worker_id": "Dev-Presentation", "idle_seconds": 120,
           "backlog_ready": True, "backlog_ready_count": 2,
           "signal_kind": signal_kind}
    if override is not None:
        req["override"] = override
    return req


def lead_override(remaining=19, github_attempts=12, budget=1, **kw):
    ov = {"approved_by": "Lead", "explicit": True,
          "attempt_budget": budget,
          "breaker_before": {"remaining": remaining,
                             "github_attempts": github_attempts},
          "breaker_after": {"remaining": remaining - budget,
                            "github_attempts": github_attempts + budget}}
    ov.update(kw)
    return ov


class Sender:
    def __init__(self, result=None, exc=None):
        self.calls = []
        self.result = result
        self.exc = exc

    def __call__(self, req):
        self.calls.append(req)
        if self.exc is not None:
            raise self.exc
        return self.result


class CallerAdapterTest(unittest.TestCase):
    def send(self, obs=None, req=None, sender=None, key="k1", **kw):
        sender = sender if sender is not None else Sender()
        adapter = kw.pop("adapter", None) or CallerAdapter(
            sender, **kw)
        evidence = adapter.send_signal(
            obs if obs is not None else observer(),
            req if req is not None else request(), key, now=NOW)
        # Evidence is strict machine-readable JSON (no NaN/Infinity).
        json.dumps(evidence, allow_nan=False)
        self.assertIn("overhead_ms", evidence)
        self.assertGreaterEqual(evidence["overhead_ms"], 0)
        return evidence, sender, adapter

    def test_remaining_20_allows_and_sends_once(self):
        ev, sender, _ = self.send(observer(remaining=20))
        self.assertEqual(ev["decision"], "allow")
        self.assertTrue(ev["signal_sent"])
        self.assertEqual(len(sender.calls), 1)
        self.assertEqual(ev["breaker_before"],
                         {"remaining": 20, "github_attempts": 12})
        self.assertEqual(ev["breaker_after"],
                         {"remaining": 19, "github_attempts": 13})
        self.assertEqual(ev["attempt_budget"], 1)

    def test_remaining_19_denies_no_send(self):
        ev, sender, _ = self.send(observer(remaining=19))
        self.assertEqual(ev["decision"], "deny")
        self.assertFalse(ev["signal_sent"])
        self.assertEqual(sender.calls, [])

    def test_github_80_allows_81_denies(self):
        ev, sender, _ = self.send(observer(github_attempts=80))
        self.assertEqual(ev["decision"], "allow")
        self.assertEqual(len(sender.calls), 1)
        ev, sender, _ = self.send(observer(github_attempts=81))
        self.assertEqual(ev["decision"], "deny")
        self.assertEqual(sender.calls, [])

    def test_queue_60_allows_61_escalates_and_surfaces(self):
        ev, sender, _ = self.send(observer(queue_age=60.0))
        self.assertEqual(ev["decision"], "allow")
        self.assertFalse(ev["report_to_hao"])
        ev, sender, _ = self.send(observer(queue_age=61.0))
        self.assertEqual(ev["decision"], "escalate")
        self.assertEqual(sender.calls, [])
        self.assertTrue(ev["report_to_hao"])
        self.assertTrue(ev["actionable"])
        self.assertIn("queue_age_above_threshold", ev["alert_reasons"])

    def test_signal_kinds_under_breach(self):
        for kind in ("controlled", "experimental"):
            ev, sender, _ = self.send(observer(remaining=19),
                                      request(kind))
            self.assertEqual(ev["decision"], "deny", kind)
            self.assertEqual(sender.calls, [], kind)
        ev, sender, _ = self.send(observer(remaining=19),
                                  request("essential"))
        self.assertEqual(ev["decision"], "allow")
        self.assertTrue(ev["signal_sent"])
        self.assertTrue(ev["report_to_hao"])
        self.assertIn("essential_signal_breaker_breach",
                      ev["alert_reasons"])

    def test_stale_and_malformed_observer_fail_closed(self):
        stale = observer()
        stale["observed_at"] = (NOW - timedelta(hours=1)).isoformat()
        ev, sender, _ = self.send(stale)
        self.assertEqual(ev["decision"], "fail_closed")
        self.assertEqual(sender.calls, [])
        self.assertTrue(ev["report_to_hao"])
        for bad in (None, "x", {}, {"status": "ok"}):
            sender = Sender()
            ev = CallerAdapter(sender).send_signal(
                bad, request(), "k-bad", now=NOW)
            self.assertEqual(ev["decision"], "fail_closed", bad)
            self.assertEqual(sender.calls, [], bad)

    def test_malformed_request_and_signal_kind_fail_closed(self):
        for bad_req in (None, [], request("bogus"),
                        request(observed_at="not-a-time")):
            sender = Sender()
            ev = CallerAdapter(sender).send_signal(
                observer(), bad_req, "k-bad", now=NOW)
            self.assertEqual(ev["decision"], "fail_closed", bad_req)
            self.assertEqual(sender.calls, [], bad_req)

    def test_gate_exception_and_malformed_report_fail_closed(self):
        def boom(*a):
            raise RuntimeError("gate down")
        ev, sender, _ = self.send(decide=boom)
        self.assertEqual(ev["decision"], "fail_closed")
        self.assertEqual(ev["reason"], "gate_exception")
        self.assertEqual(sender.calls, [])
        ev, sender, _ = self.send(decide=lambda *a: ("allow", 0, None))
        self.assertEqual(ev["decision"], "fail_closed")
        self.assertEqual(ev["reason"], "malformed_gate_report")
        self.assertEqual(sender.calls, [])


    def test_malformed_gate_report_subfields_fail_closed(self):
        # F1 regression (QA FAIL exact-head a0a0107): string subfields
        # raised AttributeError out of send_signal, alert.reasons as a
        # string was split into characters and still sent, and bool
        # remaining/github_attempts entered the projection.
        def valid_report():
            return {
                "decision": "allow", "reasons": [],
                "deny_reasons": [], "escalate_reasons": [],
                "breaker_breach_reasons": [],
                "overridden_reasons": [],
                "signal_kind": "controlled",
                "thresholds": {"remaining_deny_below": 20,
                               "remaining_limit": 200,
                               "github_attempts_deny_above": 80,
                               "github_limit": 100,
                               "queue_age_escalate_above_seconds": 60,
                               "idle_escalate_above_seconds": 900},
                "observer": {"remaining": 42, "limit": 200,
                             "github_attempts": 12,
                             "github_limit": 100,
                             "breaker_observed_age_seconds": 3.0,
                             "queue_depth": 1,
                             "queue_oldest_age_seconds": 30.0,
                             "queue_observed_age_seconds": 3.0,
                             "alerts": []},
                "worker": {"worker_id": "Dev-Presentation",
                           "idle_seconds": 120,
                           "backlog_ready": True,
                           "backlog_ready_count": 2,
                           "observed_age_seconds": 3.0,
                           "signal_kind": "controlled"},
                "override": None, "override_applied": False,
                "override_ignored": False,
                "alert": {"report_to_hao": False,
                          "actionable": False, "reasons": []},
                "report_to_hao": False, "actionable": False,
                "read_only": True, "signal_sent": False,
                "breaker_overridden": False,
            }

        def mutated(mutator):
            report = valid_report()
            mutator(report)
            return lambda *a: ("allow", 0, report)

        cases = [
            ("alert string", lambda r: r.update(alert="x")),
            ("observer string", lambda r: r.update(observer="x")),
            ("override string applied", lambda r: r.update(
                override_applied=True, override="x")),
            ("override string", lambda r: r.update(override="x")),
            ("alert.reasons string",
             lambda r: r["alert"].update(reasons="queue")),
            ("alert.reasons bad item",
             lambda r: r["alert"].update(reasons=["ok", 7])),
            ("reasons string", lambda r: r.update(reasons="deny")),
            ("reasons bad item", lambda r: r.update(reasons=[None])),
            ("bool remaining",
             lambda r: r["observer"].update(remaining=True)),
            ("bool github_attempts",
             lambda r: r["observer"].update(github_attempts=False)),
            ("float remaining",
             lambda r: r["observer"].update(remaining=42.0)),
            ("queue age string", lambda r: r["observer"].update(
                queue_oldest_age_seconds="30")),
            ("queue age bool", lambda r: r["observer"].update(
                queue_oldest_age_seconds=True)),
            ("queue age NaN", lambda r: r["observer"].update(
                queue_oldest_age_seconds=math.nan)),
            ("queue age inf", lambda r: r["observer"].update(
                queue_oldest_age_seconds=math.inf)),
            ("override budget bool", lambda r: r.update(
                override_applied=True,
                override={"approved_by": "Lead", "explicit": True,
                          "reason": None, "attempt_budget": True,
                          "breaker_before": {"remaining": 19,
                                             "github_attempts": 12},
                          "breaker_after": {"remaining": 18,
                                            "github_attempts": 13}})),
        ]
        for name, mutator in cases:
            with self.subTest(case=name):
                ev, sender, _ = self.send(decide=mutated(mutator))
                self.assertEqual(ev["decision"], "fail_closed")
                self.assertEqual(ev["reason"], "malformed_gate_report")
                self.assertFalse(ev["signal_sent"])
                self.assertFalse(ev["sender_attempted"])
                self.assertEqual(sender.calls, [])
                self.assertTrue(ev["report_to_hao"])
                self.assertTrue(ev["actionable"])
                self.assertIn("malformed_gate_report",
                              ev["alert_reasons"])
                self.assertIsNotNone(ev["gate_report"])
        # The unmutated seam report still allows and sends once.
        ev, sender, _ = self.send(
            decide=lambda *a: ("allow", 0, valid_report()))
        self.assertEqual(ev["decision"], "allow")
        self.assertTrue(ev["signal_sent"])
        self.assertEqual(len(sender.calls), 1)

    def test_huge_int_gate_report_seam_fail_closed(self):
        # Regression (canary defect 1/24, DONE 8113656957): a seam
        # report with observer.remaining=10**30 passed the strict-int
        # check, decision stayed allow and the sender was called.
        # Every numeric seam field now has a deterministic range.
        huge = 10 ** 30

        def valid_report():
            return {
                "decision": "allow", "reasons": [],
                "deny_reasons": [], "escalate_reasons": [],
                "breaker_breach_reasons": [],
                "overridden_reasons": [],
                "signal_kind": "controlled",
                "thresholds": {"remaining_deny_below": 20,
                               "remaining_limit": 200,
                               "github_attempts_deny_above": 80,
                               "github_limit": 100,
                               "queue_age_escalate_above_seconds": 60,
                               "idle_escalate_above_seconds": 900},
                "observer": {"remaining": 42, "limit": 200,
                             "github_attempts": 12,
                             "github_limit": 100,
                             "breaker_observed_age_seconds": 3.0,
                             "queue_depth": 1,
                             "queue_oldest_age_seconds": 30.0,
                             "queue_observed_age_seconds": 3.0,
                             "alerts": []},
                "worker": {"worker_id": "Dev-Presentation",
                           "idle_seconds": 120,
                           "backlog_ready": True,
                           "backlog_ready_count": 2,
                           "observed_age_seconds": 3.0,
                           "signal_kind": "controlled"},
                "override": None, "override_applied": False,
                "override_ignored": False,
                "alert": {"report_to_hao": False,
                          "actionable": False, "reasons": []},
                "report_to_hao": False, "actionable": False,
                "read_only": True, "signal_sent": False,
                "breaker_overridden": False,
            }

        def with_override(report, **override):
            base = {"approved_by": "Lead", "explicit": True,
                    "attempt_budget": 1, "reason": None,
                    "breaker_before": {"remaining": 19,
                                       "github_attempts": 12},
                    "breaker_after": {"remaining": 18,
                                      "github_attempts": 13}}
            base.update(override)
            report.update(override_applied=True, override=base)
            return report

        cases = []
        for field, bad_values in (
                ("remaining", (huge, 201, -1)),
                ("github_attempts", (huge, 100_001, -1)),
                ("queue_depth", (huge, 100_001, -1)),
                ("limit", (huge, 201, 200.0)),
                ("github_limit", (huge, 101, 100.0)),
                ("queue_oldest_age_seconds",
                 (huge, 10 ** 400, -1.0, 31_536_001.0))):
            for bad in bad_values:
                cases.append((
                    "observer.%s=%r" % (field, bad),
                    lambda r, f=field, b=bad: r["observer"].update(
                        {f: b})))
        for bad in (huge, 201, 0, -1):
            cases.append((
                "attempt_budget=%r" % bad,
                lambda r, b=bad: with_override(
                    r, attempt_budget=b)))
        for view in ("breaker_before", "breaker_after"):
            for sub, bad_values in (
                    ("remaining", (huge, 201, -1)),
                    ("github_attempts", (huge, 100_001, -1))):
                for bad in bad_values:
                    def mutate(r, v=view, f=sub, b=bad):
                        snap = {"remaining": 19,
                                "github_attempts": 12}
                        snap[f] = b
                        with_override(r, **{v: snap})
                    cases.append(("%s.%s=%r" % (view, sub, bad),
                                  mutate))
        for name, mutator in cases:
            with self.subTest(case=name):
                report = valid_report()
                mutator(report)
                ev, sender, _ = self.send(
                    decide=lambda *a, r=report: ("allow", 0, r))
                self.assertEqual(ev["decision"], "fail_closed")
                self.assertEqual(ev["reason"], "malformed_gate_report")
                self.assertFalse(ev["signal_sent"])
                self.assertFalse(ev["sender_attempted"])
                self.assertEqual(sender.calls, [])
                self.assertTrue(ev["report_to_hao"])
                self.assertTrue(ev["actionable"])
                self.assertIn("malformed_gate_report",
                              ev["alert_reasons"])
                self.assertIsNotNone(ev["gate_report"])
        # Range boundaries are still valid seam values and send once.
        boundary = valid_report()
        boundary["observer"].update(
            remaining=200, github_attempts=100_000,
            queue_depth=100_000,
            queue_oldest_age_seconds=31_536_000.0)
        ev, sender, _ = self.send(
            decide=lambda *a: ("allow", 0, boundary))
        self.assertEqual(ev["decision"], "allow")
        self.assertTrue(ev["signal_sent"])
        self.assertEqual(len(sender.calls), 1)
        budget_edge = with_override(
            valid_report(), attempt_budget=200,
            breaker_before={"remaining": 200, "github_attempts": 0},
            breaker_after={"remaining": 0, "github_attempts": 200})
        ev, sender, _ = self.send(
            decide=lambda *a: ("allow", 0, budget_edge))
        self.assertEqual(ev["decision"], "allow")
        self.assertEqual(len(sender.calls), 1)

    def test_nonfinite_gate_report_echo_strict_json(self):
        # Regression (QA FAIL PR #295 exact-head 687e8e9): nan/inf/
        # -inf in any of the 11 numeric seam fields failed closed,
        # but the echoed gate_report still contained the raw
        # non-finite float, so strict JSON (allow_nan=False) raised
        # on the evidence. The echo is now sanitized to string names.
        def valid_report():
            return {
                "decision": "allow", "reasons": [],
                "deny_reasons": [], "escalate_reasons": [],
                "breaker_breach_reasons": [],
                "overridden_reasons": [],
                "signal_kind": "controlled",
                "thresholds": {"remaining_deny_below": 20,
                               "remaining_limit": 200,
                               "github_attempts_deny_above": 80,
                               "github_limit": 100,
                               "queue_age_escalate_above_seconds": 60,
                               "idle_escalate_above_seconds": 900},
                "observer": {"remaining": 42, "limit": 200,
                             "github_attempts": 12,
                             "github_limit": 100,
                             "breaker_observed_age_seconds": 3.0,
                             "queue_depth": 1,
                             "queue_oldest_age_seconds": 30.0,
                             "queue_observed_age_seconds": 3.0,
                             "alerts": []},
                "worker": {"worker_id": "Dev-Presentation",
                           "idle_seconds": 120,
                           "backlog_ready": True,
                           "backlog_ready_count": 2,
                           "observed_age_seconds": 3.0,
                           "signal_kind": "controlled"},
                "override": None, "override_applied": False,
                "override_ignored": False,
                "alert": {"report_to_hao": False,
                          "actionable": False, "reasons": []},
                "report_to_hao": False, "actionable": False,
                "read_only": True, "signal_sent": False,
                "breaker_overridden": False,
            }

        def with_override(report):
            report.update(
                override_applied=True,
                override={"approved_by": "Lead", "explicit": True,
                          "attempt_budget": 1, "reason": None,
                          "breaker_before": {"remaining": 19,
                                             "github_attempts": 12},
                          "breaker_after": {"remaining": 18,
                                            "github_attempts": 13}})
            return report

        setters = []
        for field in ("remaining", "github_attempts", "queue_depth",
                      "limit", "github_limit",
                      "queue_oldest_age_seconds"):
            setters.append((
                "observer." + field,
                lambda r, f=field, b=None: r["observer"].update(
                    {f: b})))
        setters.append((
            "override.attempt_budget",
            lambda r, b=None: with_override(r)["override"].update(
                attempt_budget=b)))
        for view in ("breaker_before", "breaker_after"):
            for sub in ("remaining", "github_attempts"):
                setters.append((
                    "override.%s.%s" % (view, sub),
                    lambda r, v=view, f=sub, b=None:
                    with_override(r)["override"][v].update({f: b})))
        self.assertEqual(len(setters), 11)
        for name, setter in setters:
            for bad, label in ((math.nan, "NaN"),
                               (math.inf, "Infinity"),
                               (-math.inf, "-Infinity")):
                with self.subTest(field=name, value=label):
                    report = valid_report()
                    setter(report, b=bad)
                    ev, sender, _ = self.send(
                        decide=lambda *a, r=report: ("allow", 0, r))
                    self.assertEqual(ev["decision"], "fail_closed")
                    self.assertEqual(ev["reason"],
                                     "malformed_gate_report")
                    self.assertFalse(ev["signal_sent"])
                    self.assertEqual(sender.calls, [])
                    # Strict JSON: no NaN/Infinity tokens anywhere.
                    encoded = json.dumps(ev, allow_nan=False)
                    self.assertNotIn("NaN,", encoded.replace(
                        '"NaN"', ""))
                    self.assertIn('"%s"' % label, encoded)


    def test_missing_and_extra_gate_report_fields_fail_closed(self):
        # Regression (QA FAIL PR #295 exact-head ab1aab9): missing
        # numeric/structure fields and unknown extra fields at every
        # level still allowed and sent once. Presence is now required
        # per context and extra fields are rejected; sender 0 calls.
        def valid_report():
            return {
                "decision": "allow", "reasons": [],
                "deny_reasons": [], "escalate_reasons": [],
                "breaker_breach_reasons": [],
                "overridden_reasons": [],
                "signal_kind": "controlled",
                "thresholds": {"remaining_deny_below": 20,
                               "remaining_limit": 200,
                               "github_attempts_deny_above": 80,
                               "github_limit": 100,
                               "queue_age_escalate_above_seconds": 60,
                               "idle_escalate_above_seconds": 900},
                "observer": {"remaining": 42, "limit": 200,
                             "github_attempts": 12,
                             "github_limit": 100,
                             "breaker_observed_age_seconds": 3.0,
                             "queue_depth": 1,
                             "queue_oldest_age_seconds": 30.0,
                             "queue_observed_age_seconds": 3.0,
                             "alerts": []},
                "worker": {"worker_id": "Dev-Presentation",
                           "idle_seconds": 120,
                           "backlog_ready": True,
                           "backlog_ready_count": 2,
                           "observed_age_seconds": 3.0,
                           "signal_kind": "controlled"},
                "override": None, "override_applied": False,
                "override_ignored": False,
                "alert": {"report_to_hao": False,
                          "actionable": False, "reasons": []},
                "report_to_hao": False, "actionable": False,
                "read_only": True, "signal_sent": False,
                "breaker_overridden": False,
            }

        def with_override(report):
            report.update(
                override_applied=True,
                override={"approved_by": "Lead", "explicit": True,
                          "attempt_budget": 1,
                          "breaker_before": {"remaining": 19,
                                             "github_attempts": 12},
                          "breaker_after": {"remaining": 18,
                                            "github_attempts": 13},
                          "reason": None})
            return report

        def drop(path):
            def mutate(report):
                obj = report
                for key in path[:-1]:
                    obj = obj[key]
                del obj[path[-1]]
            return mutate

        def add(path, value):
            def mutate(report):
                obj = report
                for key in path[:-1]:
                    obj = obj[key]
                obj[path[-1]] = value
            return mutate

        cases = []
        # Missing numeric seam 11/11.
        for field in ("remaining", "limit", "github_attempts",
                      "github_limit", "queue_depth",
                      "queue_oldest_age_seconds"):
            cases.append(("missing observer." + field,
                          drop(("observer", field)), False))
        cases.append(("missing override.attempt_budget",
                      drop(("override", "attempt_budget")), True))
        for view in ("breaker_before", "breaker_after"):
            for sub in ("remaining", "github_attempts"):
                cases.append(("missing override.%s.%s" % (view, sub),
                              drop(("override", view, sub)), True))
        # Missing structure.
        for field in ("observer", "alert", "reasons", "override",
                      "override_applied"):
            cases.append(("missing " + field, drop((field,)), False))
        cases.append(("missing alert.reasons",
                      drop(("alert", "reasons")), False))
        for view in ("breaker_before", "breaker_after"):
            cases.append(("applied missing " + view,
                          drop(("override", view)), True))
        cases.append(("applied override empty",
                      lambda r: r.update(override={}), True))
        cases.append(("applied override null",
                      lambda r: r.update(override=None), True))
        cases.append(("override_applied not bool",
                      lambda r: r.update(override_applied=1), False))
        # Extra/unknown field at every level, incl. NaN/huge-int.
        cases.append(("extra report NaN",
                      add(("bogus",), math.nan), False))
        cases.append(("extra observer huge-int",
                      add(("observer", "bogus"), 10 ** 30), False))
        cases.append(("extra alert", add(("alert", "bogus"), 1),
                      False))
        cases.append(("extra override",
                      add(("override", "bogus"), 1), True))
        for view in ("breaker_before", "breaker_after"):
            cases.append(("extra " + view,
                          add(("override", view, "bogus"), 1), True))
        cases.append(("extra thresholds",
                      add(("thresholds",), {"bogus": 1}), False))
        cases.append(("extra worker",
                      add(("worker",), {"bogus": 1}), False))
        for name, mutator, override in cases:
            with self.subTest(case=name):
                report = valid_report()
                if override:
                    with_override(report)
                mutator(report)
                ev, sender, _ = self.send(
                    decide=lambda *a, r=report: ("allow", 0, r))
                self.assertEqual(ev["decision"], "fail_closed")
                self.assertEqual(ev["reason"], "malformed_gate_report")
                self.assertFalse(ev["signal_sent"])
                self.assertFalse(ev["sender_attempted"])
                self.assertEqual(sender.calls, [])
                json.dumps(ev, allow_nan=False)
        # Canonical full strict-presence shape still allows, as does a
        # valid override seam report.
        canonical = valid_report()
        canonical.update(
            decision="allow", deny_reasons=[], escalate_reasons=[],
            breaker_breach_reasons=[], overridden_reasons=[],
            thresholds={"remaining_deny_below": 20,
                        "remaining_limit": 200,
                        "github_attempts_deny_above": 80,
                        "github_limit": 100,
                        "queue_age_escalate_above_seconds": 60,
                        "idle_escalate_above_seconds": 900},
            worker={"worker_id": "Dev-Presentation",
                    "idle_seconds": 120, "backlog_ready": True,
                    "backlog_ready_count": 2,
                    "observed_age_seconds": 3.0,
                    "signal_kind": "controlled"},
            override_ignored=False, read_only=True,
            signal_sent=False, breaker_overridden=False)
        canonical["observer"].update(
            breaker_observed_age_seconds=3.0,
            queue_observed_age_seconds=3.0, alerts=[])
        canonical["alert"].update(report_to_hao=False,
                                  actionable=False)
        ev, sender, _ = self.send(
            decide=lambda *a: ("allow", 0, canonical))
        self.assertEqual(ev["decision"], "allow")
        self.assertEqual(len(sender.calls), 1)
        ev, sender, _ = self.send(
            decide=lambda *a: ("allow", 0,
                               with_override(valid_report())))
        self.assertEqual(ev["decision"], "allow")
        self.assertEqual(len(sender.calls), 1)
        self.assertEqual(ev["breaker_after_source"],
                         "override_projection")

    def test_missing_every_canonical_field_fail_closed(self):
        # Lead adjudication (ASSIGN 8117828011): strict presence at
        # every level, numeric and non-numeric alike; no defaulting
        # or coercion. Dropping any single canonical field anywhere
        # must fail closed with sender 0 calls and strict JSON.
        def valid_report():
            return {
                "decision": "allow", "reasons": [],
                "deny_reasons": [], "escalate_reasons": [],
                "breaker_breach_reasons": [],
                "overridden_reasons": [],
                "signal_kind": "controlled",
                "thresholds": {"remaining_deny_below": 20,
                               "remaining_limit": 200,
                               "github_attempts_deny_above": 80,
                               "github_limit": 100,
                               "queue_age_escalate_above_seconds": 60,
                               "idle_escalate_above_seconds": 900},
                "observer": {"remaining": 42, "limit": 200,
                             "github_attempts": 12,
                             "github_limit": 100,
                             "breaker_observed_age_seconds": 3.0,
                             "queue_depth": 1,
                             "queue_oldest_age_seconds": 30.0,
                             "queue_observed_age_seconds": 3.0,
                             "alerts": []},
                "worker": {"worker_id": "Dev-Presentation",
                           "idle_seconds": 120,
                           "backlog_ready": True,
                           "backlog_ready_count": 2,
                           "observed_age_seconds": 3.0,
                           "signal_kind": "controlled"},
                "override": {"approved_by": "Lead",
                             "explicit": True,
                             "attempt_budget": 1,
                             "breaker_before": {"remaining": 19,
                                                "github_attempts": 12},
                             "breaker_after": {"remaining": 18,
                                               "github_attempts": 13},
                             "reason": None},
                "override_applied": True,
                "override_ignored": False,
                "alert": {"report_to_hao": False,
                          "actionable": False, "reasons": []},
                "report_to_hao": False, "actionable": False,
                "read_only": True, "signal_sent": False,
                "breaker_overridden": True,
            }

        paths = [(k,) for k in valid_report()]
        for section in ("thresholds", "observer", "worker",
                        "alert", "override"):
            paths += [(section, k)
                      for k in valid_report()[section]]
        for view in ("breaker_before", "breaker_after"):
            paths += [("override", view, k)
                      for k in valid_report()["override"][view]]
        self.assertEqual(len(paths), 53)
        for path in paths:
            with self.subTest(missing=".".join(path)):
                report = valid_report()
                obj = report
                for key in path[:-1]:
                    obj = obj[key]
                del obj[path[-1]]
                ev, sender, _ = self.send(
                    decide=lambda *a, r=report: ("allow", 0, r))
                self.assertEqual(ev["decision"], "fail_closed")
                self.assertEqual(ev["reason"],
                                 "malformed_gate_report")
                self.assertFalse(ev["signal_sent"])
                self.assertEqual(sender.calls, [])
                json.dumps(ev, allow_nan=False)
        # Unmutated canonical override report still sends once.
        ev, sender, _ = self.send(
            decide=lambda *a: ("allow", 0, valid_report()))
        self.assertEqual(ev["decision"], "allow")
        self.assertEqual(len(sender.calls), 1)


    def test_sender_observed_breaker_after_malformed_not_promoted(self):
        # Residual from QA FAIL ab1aab9, now in scope: a malformed
        # sender-observed breaker_after must not be recorded as
        # sender_observed; projected evidence stays, strict JSON.
        bad_views = [
            {"remaining": 10 ** 30, "github_attempts": 13},
            {"remaining": 201, "github_attempts": 13},
            {"remaining": -1, "github_attempts": 13},
            {"remaining": math.nan, "github_attempts": 13},
            {"remaining": 40, "github_attempts": math.inf},
            {"remaining": "41", "github_attempts": "13"},
            {"remaining": True, "github_attempts": 13},
            {"remaining": 40.0, "github_attempts": 13},
            {"remaining": 40},
            {"github_attempts": 13},
            {"remaining": 40, "github_attempts": 13, "bogus": 1},
            {},
            "x",
            None,
        ]
        for bad in bad_views:
            with self.subTest(breaker_after=repr(bad)):
                sender = Sender(result={"breaker_after": bad})
                ev, sender, _ = self.send(sender=sender)
                self.assertEqual(ev["decision"], "allow")
                self.assertTrue(ev["signal_sent"])
                self.assertEqual(len(sender.calls), 1)
                self.assertEqual(ev["breaker_after_source"],
                                 "projection")
                self.assertEqual(
                    ev["breaker_after"],
                    {"remaining": 41, "github_attempts": 13})
                self.assertIn("sender_breaker_after_malformed",
                              ev["alert_reasons"])
                self.assertTrue(ev["report_to_hao"])
                json.dumps(ev, allow_nan=False)

    def test_sender_exception_no_resend_on_duplicate(self):
        sender = Sender(exc=RuntimeError("send blew up"))
        adapter = CallerAdapter(sender)
        ev, _, _ = self.send(sender=sender, adapter=adapter)
        self.assertEqual(ev["decision"], "allow")
        self.assertFalse(ev["signal_sent"])
        self.assertEqual(ev["sender_outcome"], "exception_unknown")
        self.assertTrue(ev["report_to_hao"])
        ev2, _, _ = self.send(sender=sender, adapter=adapter)
        self.assertTrue(ev2["duplicate_invocation"])
        self.assertEqual(len(sender.calls), 1)

    def test_valid_override_sends_with_breaker_evidence(self):
        ev, sender, _ = self.send(
            observer(remaining=19),
            request(override=lead_override()))
        self.assertEqual(ev["decision"], "allow")
        self.assertTrue(ev["override_applied"])
        self.assertEqual(len(sender.calls), 1)
        self.assertEqual(ev["attempt_budget"], 1)
        self.assertEqual(ev["breaker_before"],
                         {"remaining": 19, "github_attempts": 12})
        self.assertEqual(ev["breaker_after"],
                         {"remaining": 18, "github_attempts": 13})
        self.assertTrue(ev["report_to_hao"])

    def test_invalid_overrides_fail_closed_no_send(self):
        missing = lead_override()
        del missing["attempt_budget"]
        cases = [
            missing,
            lead_override(approved_by="Dev-Presentation"),
            lead_override(explicit=False),
            lead_override(remaining=18),          # stale before
            lead_override(budget=0),
            {"approved_by": "Lead", "explicit": True,
             "attempt_budget": 1,
             "breaker_before": {"remaining": 19, "github_attempts": 12},
             "breaker_after": {"remaining": 19, "github_attempts": 12}},
        ]
        for ov in cases:
            ev, sender, _ = self.send(observer(remaining=19),
                                      request(override=ov))
            self.assertEqual(ev["decision"], "fail_closed", ov)
            self.assertEqual(ev["reason"], "override_rejected", ov)
            self.assertEqual(sender.calls, [], ov)

    def test_override_does_not_waive_queue_escalate(self):
        ev, sender, _ = self.send(
            observer(remaining=19, queue_age=61.0),
            request(override=lead_override()))
        self.assertEqual(ev["decision"], "escalate")
        self.assertFalse(ev["override_applied"])
        self.assertEqual(sender.calls, [])
        self.assertTrue(ev["report_to_hao"])

    def test_duplicate_key_never_sends_twice(self):
        sender = Sender()
        adapter = CallerAdapter(sender)
        ev, _, _ = self.send(sender=sender, adapter=adapter)
        self.assertTrue(ev["signal_sent"])
        ev2, _, _ = self.send(sender=sender, adapter=adapter)
        self.assertTrue(ev2["duplicate_invocation"])
        self.assertTrue(ev2["original_signal_sent"])
        self.assertFalse(ev2["signal_sent"])
        self.assertEqual(len(sender.calls), 1)
        ev3, _, _ = self.send(sender=sender, adapter=adapter, key="k2")
        self.assertTrue(ev3["signal_sent"])
        self.assertEqual(len(sender.calls), 2)

    def test_missing_idempotency_key_and_sender_fail_closed(self):
        for key in (None, "", "  ", 7):
            ev, sender, _ = self.send(key=key)
            self.assertEqual(ev["decision"], "fail_closed", key)
            self.assertEqual(sender.calls, [], key)
        adapter = CallerAdapter(None)
        ev = adapter.send_signal(observer(), request(), "k", now=NOW)
        self.assertEqual(ev["decision"], "fail_closed")

    def test_sender_observed_breaker_after_wins(self):
        sender = Sender(result={"breaker_after":
                                {"remaining": 40, "github_attempts": 13}})
        ev, _, _ = self.send(sender=sender)
        self.assertEqual(ev["breaker_after_source"], "sender_observed")
        self.assertEqual(ev["breaker_after"]["remaining"], 40)

    def test_cli_canary_records_only(self):
        here = os.path.dirname(os.path.abspath(__file__))
        with tempfile.TemporaryDirectory() as tmp:
            obs_path = os.path.join(tmp, "observer.json")
            req_path = os.path.join(tmp, "worker.json")
            json.dump(observer(), open(obs_path, "w"))
            json.dump(request(), open(req_path, "w"))
            proc = subprocess.run(
                [sys.executable, os.path.join(here, "caller_adapter.py"),
                 "--observer", obs_path, "--worker", req_path,
                 "--idempotency-key", "canary-1",
                 "--now", NOW.isoformat()],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stdout)
            ev = json.loads(proc.stdout)
            self.assertTrue(ev["canary"])
            self.assertFalse(ev["real_signal_sent"])
            self.assertEqual(ev["canary_recorded"], 1)
            json.dump(observer(remaining=19), open(obs_path, "w"))
            proc = subprocess.run(
                [sys.executable, os.path.join(here, "caller_adapter.py"),
                 "--observer", obs_path, "--worker", req_path,
                 "--idempotency-key", "canary-2",
                 "--now", NOW.isoformat()],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1, proc.stdout)
            self.assertEqual(json.loads(proc.stdout)["canary_recorded"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
