#!/usr/bin/env python3
"""Fault-injection tests for agent_helper (Issue #141).

Run: python3 tools/lead_automation/test_agent_helper.py
 or: python3 -m unittest tools.lead_automation.test_agent_helper
"""
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_helper as ah  # noqa: E402


def valid(kind="done"):
    return copy.deepcopy(ah._valid_fixture(kind))


class TestValidRenders(unittest.TestCase):
    def test_each_kind_renders_signed_contract_comment(self):
        for kind, title in (("claim", "CLAIM"),
                            ("heartbeat", "HEARTBEAT-PROGRESS"),
                            ("blocked", "BLOCKED"),
                            ("done", "DONE")):
            with self.subTest(kind=kind):
                fields = valid(kind)
                self.assertTrue(
                    ah.validate_fields(kind, fields)["valid"])
                body = ah.render_comment(kind, fields)
                self.assertIn(f"[Dev-Platform] {title}", body)
                self.assertIn(fields["event_id"], body)
                self.assertIn(fields["work_key"], body)
                self.assertIn("tools/lead_automation/agent_helper.py",
                              body)
                self.assertIn("2026-12-24T22:30:00+07:00", body)

    def test_done_render_carries_validator_fields(self):
        body = ah.render_comment("done", valid())
        for needle in ("pr: #191", "head_sha: `f78339e`",
                       "ci: success 5/5", "duplicate_attempts: 0",
                       "acceptance_map:", "overhead:",
                       "docs_sync: updated"):
            self.assertIn(needle, body)

    def test_role_signatures(self):
        fields = valid("claim")
        fields["role"] = "content"
        self.assertIn("[Character/Content] CLAIM",
                      ah.render_comment("claim", fields))
        fields["role"] = "qa"
        self.assertIn("[QA] CLAIM",
                      ah.render_comment("claim", fields))
        # Flex (Issue #259): own signature, Content unchanged.
        fields["role"] = "flex"
        self.assertIn("[Flex] CLAIM",
                      ah.render_comment("claim", fields))
        fields["role"] = "flexx"
        with self.assertRaises(Exception):
            ah.render_comment("claim", fields)

    def test_pr_url_accepted(self):
        fields = valid()
        fields["pr"] = ("https://github.com/haohuynh463/"
                        "elementals-fighting-prototype/pull/191")
        self.assertTrue(ah.validate_done(fields)["valid"])


class TestCommonRejections(unittest.TestCase):
    def test_missing_common_fields_each_named(self):
        for name in ("event_id", "work_key", "role",
                     "target_files", "ttl_deadline"):
            with self.subTest(name=name):
                fields = valid("claim")
                del fields[name]
                result = ah.validate_fields("claim", fields)
                self.assertFalse(result["valid"])
                self.assertTrue(any(name in e
                                    for e in result["errors"]))

    def test_whitespace_only_rejected(self):
        fields = valid("claim")
        fields["work_key"] = "   \t "
        self.assertIn("whitespace_only:work_key",
                      ah.validate_fields("claim", fields)["errors"])

    def test_placeholder_rejected(self):
        fields = valid("claim")
        fields["event_id"] = "TBD"
        errors = ah.validate_fields("claim", fields)["errors"]
        self.assertTrue(any(e.startswith("placeholder_value")
                            for e in errors))

    def test_template_placeholder_rejected(self):
        fields = valid("heartbeat")
        fields["progress"] = "<progress>"
        self.assertIn("placeholder_value:progress",
                      ah.validate_fields("heartbeat", fields)
                      ["errors"])

    def test_malformed_timestamp_rejected(self):
        for bad in ("tomorrow", "2026-12-24 22:30",
                    "2026-12-24T22:30:00", "24/12/2026"):
            with self.subTest(bad=bad):
                fields = valid("claim")
                fields["ttl_deadline"] = bad
                errors = ah.validate_fields("claim", fields)["errors"]
                self.assertTrue(any(
                    e.startswith("malformed_timestamp:ttl_deadline")
                    for e in errors))

    def test_unknown_role_and_kind_rejected(self):
        fields = valid("claim")
        fields["role"] = "lead"
        self.assertIn("unknown_role:lead",
                      ah.validate_fields("claim", fields)["errors"])
        self.assertEqual(ah.validate_fields("ping", fields),
                         {"valid": False,
                          "errors": ["unknown_kind:ping"]})

    def test_empty_and_duplicate_target_files_rejected(self):
        fields = valid("claim")
        fields["target_files"] = []
        self.assertIn("empty_target_files",
                      ah.validate_fields("claim", fields)["errors"])
        fields["target_files"] = ["a.py", "a.py"]
        self.assertIn("duplicate_target_file:a.py",
                      ah.validate_fields("claim", fields)["errors"])
        fields["target_files"] = ["a.py", "  "]
        self.assertIn("whitespace_only:target_files_entry",
                      ah.validate_fields("claim", fields)["errors"])

    def test_non_dict_fields_rejected(self):
        self.assertFalse(ah.validate_fields("claim", "nope")["valid"])
        self.assertFalse(ah.validate_fields("claim", None)["valid"])


class TestHeartbeatAndBlocked(unittest.TestCase):
    def test_empty_heartbeat_rejected(self):
        fields = valid("heartbeat")
        fields["progress"] = ""
        errors = ah.validate_fields("heartbeat", fields)["errors"]
        self.assertIn("whitespace_only:progress", errors)

    def test_heartbeat_missing_schema_fields_rejected(self):
        for name in ("progress", "current_step", "evidence",
                     "next_step", "next_checkpoint_at", "blocker"):
            with self.subTest(name=name):
                fields = valid("heartbeat")
                del fields[name]
                self.assertFalse(
                    ah.validate_fields("heartbeat", fields)["valid"])

    def test_heartbeat_malformed_checkpoint_rejected(self):
        fields = valid("heartbeat")
        fields["next_checkpoint_at"] = "soon"
        errors = ah.validate_fields("heartbeat", fields)["errors"]
        self.assertTrue(any("next_checkpoint_at" in e
                            for e in errors))

    def test_blocked_missing_decision_rejected(self):
        fields = valid("blocked")
        del fields["decision_needed_from_lead"]
        self.assertIn("missing_field:decision_needed_from_lead",
                      ah.validate_fields("blocked", fields)["errors"])


class TestDoneValidator(unittest.TestCase):
    def test_done_missing_acceptance_rejected(self):
        fields = valid()
        del fields["acceptance_map"]
        self.assertIn("missing_field:acceptance_map",
                      ah.validate_done(fields)["errors"])
        fields["acceptance_map"] = {}
        self.assertIn("missing_acceptance_map",
                      ah.validate_done(fields)["errors"])
        fields["acceptance_map"] = {"1": "TBD"}
        self.assertIn("placeholder_value:acceptance_map:1",
                      ah.validate_done(fields)["errors"])

    def test_overhead_placeholder_rejected(self):
        for bad in ("TBD", "measured later", "..."):
            with self.subTest(bad=bad):
                fields = valid()
                fields["overhead"] = bad
                errors = ah.validate_done(fields)["errors"]
                self.assertTrue(any(
                    e.startswith("overhead_placeholder")
                    for e in errors))

    def test_overhead_unmeasured_values_rejected(self):
        for key, value in (("latency_ms", None), ("requests", -1),
                           ("token_proxy", True),
                           ("latency_ms", "fast")):
            with self.subTest(key=key, value=value):
                fields = valid()
                fields["overhead"][key] = value
                errors = ah.validate_done(fields)["errors"]
                self.assertTrue(any(
                    e.startswith(f"overhead_unmeasured:{key}")
                    for e in errors))

    def test_overhead_missing_key_rejected(self):
        fields = valid()
        del fields["overhead"]["token_proxy"]
        self.assertIn("missing_overhead_field:token_proxy",
                      ah.validate_done(fields)["errors"])

    def test_ci_and_head_and_pr_checked(self):
        fields = valid()
        fields["ci"] = {"conclusion": "failure", "passed": 4,
                        "total": 5}
        errors = ah.validate_done(fields)["errors"]
        self.assertTrue(any(e.startswith("ci_not_success")
                            for e in errors))
        self.assertTrue(any(e.startswith("ci_checks_incomplete")
                            for e in errors))
        fields = valid()
        fields["head_sha"] = "not-a-sha!"
        self.assertTrue(any(e.startswith("malformed_head_sha")
                            for e in ah.validate_done(fields)
                            ["errors"]))
        fields = valid()
        fields["pr"] = 0
        self.assertIn("invalid_pr:0",
                      ah.validate_done(fields)["errors"])

    def test_test_counts_checked(self):
        fields = valid()
        fields["test_counts"] = {"test_agent_helper":
                                  {"passed": 29, "total": 30}}
        errors = ah.validate_done(fields)["errors"]
        self.assertTrue(any(e.startswith("invalid_test_count")
                            for e in errors))
        fields["test_counts"] = {}
        self.assertIn("invalid_type:test_counts",
                      ah.validate_done(fields)["errors"])

    def test_duplicate_consistency_checked(self):
        fields = valid()
        fields["duplicate_attempts"] = 1
        self.assertIn(
            "duplicate_sources_required_when_attempts_positive",
            ah.validate_done(fields)["errors"])
        fields = valid()
        fields["duplicate_sources"] = ["cron"]
        self.assertIn(
            "duplicate_sources_must_be_empty_when_attempts_zero",
            ah.validate_done(fields)["errors"])
        fields = valid()
        fields["duplicate_attempts"] = 1
        fields["duplicate_sources"] = ["cron"]
        self.assertTrue(ah.validate_done(fields)["valid"])

    def test_docs_sync_checked(self):
        fields = valid()
        fields["docs_sync"] = "later"
        self.assertTrue(any(e.startswith("invalid_docs_sync")
                            for e in ah.validate_done(fields)
                            ["errors"]))
        fields = valid()
        fields["docs_sync"] = "not_required"
        self.assertIn(
            "docs_sync_reason_required_when_not_required",
            ah.validate_done(fields)["errors"])
        fields["docs_sync_reason"] = (
            "no user-visible behaviour or contract changed here")
        self.assertTrue(ah.validate_done(fields)["valid"])


class TestFenceAndDuplicateEvent(unittest.TestCase):
    def test_stale_fence_rejected_current_fence_ok(self):
        fields = valid("claim")
        fields["fence"] = 1
        errors = ah.validate_fields(
            "claim", fields, {"current_fence": 2})["errors"]
        self.assertIn("stale_fence:fence=1:current=2", errors)
        fields["fence"] = 2
        self.assertTrue(ah.validate_fields(
            "claim", fields, {"current_fence": 2})["valid"])

    def test_missing_fence_when_context_requires_it(self):
        errors = ah.validate_fields(
            "claim", valid("claim"), {"current_fence": 2})["errors"]
        self.assertIn("missing_field:fence", errors)

    def test_duplicate_event_rejected_other_kind_ok(self):
        fields = valid("claim")
        seen = [(fields["event_id"], "claim")]
        errors = ah.validate_fields(
            "claim", fields, {"seen_events": seen})["errors"]
        self.assertTrue(any(e.startswith("duplicate_event:claim:")
                            for e in errors))
        # Same event, later kind (DONE after CLAIM) is the normal
        # lifecycle, not a duplicate.
        done = valid("done")
        self.assertTrue(ah.validate_done(
            done, {"seen_events": seen})["valid"])

    def test_render_refuses_invalid_fields(self):
        fields = valid()
        del fields["acceptance_map"]
        with self.assertRaises(ValueError) as ctx:
            ah.render_comment("done", fields)
        self.assertIn("missing_field:acceptance_map",
                      str(ctx.exception))


class TestCliHelpers(unittest.TestCase):
    def test_dry_run_replay(self):
        result = ah.dry_run()
        self.assertTrue(result["ok"])
        self.assertEqual(result["network_requests"], 0)
        for errors in result["fault_injections"].values():
            self.assertTrue(errors)

    def test_benchmark_and_checksum(self):
        bench = ah.benchmark(rounds=50)
        self.assertEqual(bench["network_requests"], 0)
        self.assertGreaterEqual(bench["average_overhead_ms"], 0)
        self.assertEqual(len(ah.checksum()), 64)


if __name__ == "__main__":
    unittest.main(verbosity=2)
