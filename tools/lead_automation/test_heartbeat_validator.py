#!/usr/bin/env python3
"""Fault-injection tests for heartbeat_validator (Issue #141).

Replays the acceptance cases: (i) empty heartbeat like the
Dev-Platform ~02:27+07 2026-12-26 incident, (ii) one-line DONE,
(iii) valid heartbeat, (iv) valid shape but wrong event/role,
(v) repeated progress.  Plus wrong-typed fields, past/naive TTL,
target files outside the claim, and malformed DONE payloads.
Run: python3 tools/lead_automation/test_heartbeat_validator.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import heartbeat_validator as hv

NOW = "2026-12-26T07:30:00+07:00"
ASSIGNMENT = {
    "role": "Dev-Gameplay",
    "event_id": "gameplay-heartbeat-bypass-gate-20261226-0658",
    "issue": 141,
    "target_files": ["tools/lead_automation/heartbeat_validator.py",
                     "tools/lead_automation/test_heartbeat_validator.py",
                     "docs/agents/heartbeat-bypass-gate.md"],
    "ttl_deadline": "2026-12-26T13:30:00+07:00",
}
VALID_HB_FIELDS = {
    "event_id": ASSIGNMENT["event_id"],
    "progress": "validator module written, tests replaying incident",
    "target_files": list(ASSIGNMENT["target_files"]),
    "current_step": "running fault-injection tests",
    "evidence": "local test output pending CI exact-head",
    "next_step": "open PR and post DONE with acceptance_map",
    "next_checkpoint_at": "2026-12-26T09:30:00+07:00",
    "blocker": "none",
    "ttl_deadline": ASSIGNMENT["ttl_deadline"],
}
VALID_DONE_FIELDS = {
    "event_id": ASSIGNMENT["event_id"],
    "duplicate_attempts": 0,
    "duplicate_sources": [],
    "card_count_routine": 0,
    "acceptance_map": {"A1": "PASS audit table", "A2": "PASS fail-closed"},
    "overhead": {"latency_ms": 1000, "requests": 3, "token_proxy": 0},
    "next_step": "QA verdict exact-head",
    "docs_sync": "updated",
}


def hb(fields=None, **report):
    base = {"kind": "heartbeat", "role": "Dev-Gameplay", "issue": 141,
            "comment_id": 8079000001,
            "fields": dict(VALID_HB_FIELDS if fields is None else fields)}
    base.update(report)
    return base


def done(fields=None, **report):
    base = {"kind": "done", "role": "Dev-Gameplay", "issue": 141,
            "comment_id": 8079000002,
            "fields": dict(VALID_DONE_FIELDS if fields is None else fields)}
    base.update(report)
    return base


class HeartbeatGateTest(unittest.TestCase):
    def test_i_empty_heartbeat_rejected_no_extend_incident(self):
        # Replay: empty heartbeat body, no structured fields.
        decision = hv.validate_report(
            {"body": "[Dev-Platform] HEARTBEAT — Issue #141",
             "comment_id": 8078000001},
            dict(ASSIGNMENT, role="Dev-Platform"), now=NOW)
        self.assertFalse(decision["accepted"])
        self.assertFalse(decision["extends_lease"])
        self.assertFalse(decision["counts_first_progress"])
        self.assertTrue(decision["audit"]["incident"])
        self.assertIn("one_line_report", decision["errors"])
        self.assertIn("missing_field:progress", decision["errors"])

    def test_ii_one_line_done_rejected(self):
        decision = hv.validate_report(
            {"body": "[Dev-Gameplay] DONE — Issue #141"}, ASSIGNMENT,
            now=NOW)
        self.assertFalse(decision["accepted"])
        self.assertIn("one_line_report", decision["errors"])
        self.assertIn("missing_field:acceptance_map", decision["errors"])
        self.assertIn("missing_field:overhead", decision["errors"])
        self.assertTrue(decision["audit"]["incident"])

    def test_iii_valid_heartbeat_accepted_extends(self):
        decision = hv.validate_report(hb(), ASSIGNMENT, now=NOW)
        self.assertTrue(decision["accepted"], decision["errors"])
        self.assertTrue(decision["extends_lease"])
        self.assertEqual(decision["lease_until"],
                         "2026-12-26T09:30:00+07:00")
        self.assertTrue(decision["counts_first_progress"])
        self.assertFalse(decision["audit"]["incident"])

    def test_iii_valid_heartbeat_body_form_accepted(self):
        body = "\n".join(
            ["[Dev-Gameplay] HEARTBEAT — Issue #141",
             f"event_id: {ASSIGNMENT['event_id']}",
             "progress: validator written and tests passing locally",
             "target_files: [tools/lead_automation/"
             "heartbeat_validator.py]",
             "current_step: opening PR",
             "evidence: local unittest output",
             "next_step: DONE with acceptance_map",
             "next_checkpoint_at: 2026-12-26T09:30:00+07:00",
             "blocker: none",
             "ttl_deadline: 2026-12-26T13:30:00+07:00"])
        decision = hv.validate_report({"body": body}, ASSIGNMENT, now=NOW)
        self.assertTrue(decision["accepted"], decision["errors"])

    def test_iv_wrong_event_rejected(self):
        fields = dict(VALID_HB_FIELDS, event_id="other-event-20261226")
        decision = hv.validate_report(hb(fields), ASSIGNMENT, now=NOW)
        self.assertFalse(decision["accepted"])
        self.assertIn("event_id_mismatch", decision["errors"])
        self.assertFalse(decision["extends_lease"])

    def test_iv_wrong_role_rejected(self):
        decision = hv.validate_report(
            hb(role="Dev-Platform"), ASSIGNMENT, now=NOW)
        self.assertFalse(decision["accepted"])
        self.assertIn("role_mismatch", decision["errors"])

    def test_v_repeated_progress_not_first_progress(self):
        first = hv.validate_report(hb(), ASSIGNMENT, now=NOW)
        second = hv.validate_report(
            hb(), ASSIGNMENT, now=NOW,
            last_fingerprint=first["progress_fingerprint"])
        self.assertFalse(second["accepted"])
        self.assertIn("progress_unchanged", second["errors"])
        self.assertFalse(second["counts_first_progress"])
        self.assertFalse(second["extends_lease"])

    def test_missing_ttl_everywhere_rejected(self):
        fields = {k: v for k, v in VALID_HB_FIELDS.items()
                  if k != "ttl_deadline"}
        assignment = {k: v for k, v in ASSIGNMENT.items()
                      if k != "ttl_deadline"}
        decision = hv.validate_report(hb(fields), assignment, now=NOW)
        self.assertFalse(decision["accepted"])
        self.assertIn("missing_field:ttl_deadline", decision["errors"])

    def test_ttl_bound_from_assignment_when_helper_omits_it(self):
        # v1.4.4 helper heartbeat schema has no ttl_deadline field;
        # the ingest adapter binds the assignment TTL.
        fields = {k: v for k, v in VALID_HB_FIELDS.items()
                  if k != "ttl_deadline"}
        decision = hv.validate_report(hb(fields), ASSIGNMENT, now=NOW)
        self.assertTrue(decision["accepted"], decision["errors"])

    def test_past_ttl_and_naive_ttl_rejected(self):
        for ttl in ("2026-12-26T07:00:00+07:00", "2026-12-26T13:30:00"):
            fields = dict(VALID_HB_FIELDS, ttl_deadline=ttl)
            assignment = dict(ASSIGNMENT, ttl_deadline=ttl)
            decision = hv.validate_report(hb(fields), assignment, now=NOW)
            self.assertFalse(decision["accepted"], ttl)

    def test_checkpoint_after_ttl_rejected(self):
        fields = dict(VALID_HB_FIELDS,
                      next_checkpoint_at="2026-12-26T14:00:00+07:00")
        decision = hv.validate_report(hb(fields), ASSIGNMENT, now=NOW)
        self.assertFalse(decision["accepted"])
        self.assertIn("malformed_field:next_checkpoint_at_after_ttl",
                      decision["errors"])

    def test_target_file_outside_claim_rejected(self):
        fields = dict(VALID_HB_FIELDS,
                      target_files=["tools/agent_watchdog/watchdog.py"])
        decision = hv.validate_report(hb(fields), ASSIGNMENT, now=NOW)
        self.assertFalse(decision["accepted"])
        self.assertTrue(any(e.startswith("target_file_outside_claim")
                            for e in decision["errors"]))

    def test_placeholder_progress_rejected(self):
        for progress in ("none", "todo", "  ", "ok"):
            fields = dict(VALID_HB_FIELDS, progress=progress)
            decision = hv.validate_report(hb(fields), ASSIGNMENT, now=NOW)
            self.assertFalse(decision["accepted"], progress)

    def test_bool_comment_id_rejected(self):
        decision = hv.validate_report(
            hb(comment_id=True), ASSIGNMENT, now=NOW)
        self.assertFalse(decision["accepted"])
        self.assertIn("malformed_field:comment_id", decision["errors"])


class DoneGateTest(unittest.TestCase):
    def test_valid_done_accepted(self):
        decision = hv.validate_report(done(), ASSIGNMENT, now=NOW)
        self.assertTrue(decision["accepted"], decision["errors"])
        self.assertFalse(decision["extends_lease"])

    def test_done_missing_fields_rejected(self):
        for missing in ("acceptance_map", "duplicate_attempts",
                        "overhead", "docs_sync"):
            fields = {k: v for k, v in VALID_DONE_FIELDS.items()
                       if k != missing}
            decision = hv.validate_report(done(fields), ASSIGNMENT,
                                          now=NOW)
            self.assertFalse(decision["accepted"], missing)
            self.assertIn(f"missing_field:{missing}", decision["errors"])

    def test_done_wrong_types_rejected(self):
        cases = [
            dict(VALID_DONE_FIELDS, duplicate_attempts=True),
            dict(VALID_DONE_FIELDS, card_count_routine=-1),
            dict(VALID_DONE_FIELDS, acceptance_map={"A1": "TBD"}),
            dict(VALID_DONE_FIELDS, acceptance_map={}),
            dict(VALID_DONE_FIELDS,
                 overhead={"latency_ms": True, "requests": 1,
                           "token_proxy": 0}),
            dict(VALID_DONE_FIELDS, docs_sync="maybe"),
        ]
        for fields in cases:
            decision = hv.validate_report(done(fields), ASSIGNMENT,
                                          now=NOW)
            self.assertFalse(decision["accepted"], fields)

    def test_bypass_paths_audit_covers_all_paths(self):
        paths = {entry["path"] for entry in hv.BYPASS_PATHS}
        self.assertEqual(paths, {"canonical_helper", "manual_comment_api",
                                 "stale_helper", "pr_comment",
                                 "auxiliary_script_or_bell_only"})

    def test_cli_rejects_one_line_done_exit_2(self):
        import json
        import subprocess
        payload = {"report": {"body": "[Dev-Gameplay] DONE — Issue #141"},
                   "assignment": ASSIGNMENT, "now": NOW}
        proc = subprocess.run(
            [sys.executable,
             os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "heartbeat_validator.py")],
            input=json.dumps(payload), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        decision = json.loads(proc.stdout)
        self.assertFalse(decision["accepted"])
        self.assertTrue(decision["audit"]["incident"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
