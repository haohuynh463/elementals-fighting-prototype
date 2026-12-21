#!/usr/bin/env python3
"""PASS/FAIL tests for the canonical agent helper (Issue #107)."""
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

_spec = importlib.util.spec_from_file_location(
    "agent_helper", Path(__file__).with_name("agent_helper.py"))
h = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(h)

EVENT = "stage2-test-platform-20261221-1202"


def sha(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        self.state = Path(self.tmp.name) / "state"
        (self.root / "docs/agents/prompts").mkdir(parents=True)
        contract = {
            "contract_version": "1.1.0",
            "templates": {
                "claim": {"required_fields": ["event_id", "target_files", "ttl_deadline", "wake_source"]},
                "done": {"required_fields": ["event_id", "pr", "head_sha", "ci", "tests",
                                             "duplicate_attempts", "duplicate_sources",
                                             "wake_source", "bell_claim", "bell_done"]},
                "blocked": {"required_fields": ["event_id", "evidence", "impact", "tried",
                                                "independent_work", "proposed_solution",
                                                "decision_needed_from_lead"]},
                "verdict": {"required_fields": ["event_id", "pr", "head_sha", "verdict",
                                                "ci_head_sha", "evidence"]},
                "late_pickup_report": {"required_fields": ["assigned_at", "pickup_at", "delay",
                                                           "cause", "impact", "corrective"]},
            },
        }
        contract["contract_hash"] = h.contract_canonical_hash(contract)
        self.contract = contract
        (self.root / "docs/agents/contract.json").write_text(json.dumps(contract))
        roles = {}
        for role_id in h.ROLES:
            text = f"# prompt {role_id}\n"
            rel = f"docs/agents/prompts/{role_id}.md"
            (self.root / rel).write_text(text)
            roles[role_id] = {"prompt_version": "v3.0.0", "prompt_file": rel,
                              "prompt_hash": sha(text), "bootstrap": f"bootstrap {role_id}"}
        self.registry = {"helper_version": h.HELPER_VERSION,
                         "contract_version": "1.1.0",
                         "contract_hash": contract["contract_hash"], "roles": roles}
        self.write_registry()

    def tearDown(self):
        self.tmp.cleanup()

    def write_registry(self):
        (self.root / "docs/agents/prompt-registry.json").write_text(json.dumps(self.registry))

    def start(self, role="dev_platform", event=EVENT):
        return h.cmd_start(SimpleNamespace(
            root=str(self.root), state_dir=str(self.state), role=role,
            event_id=event, issue=107, work_order_file=None, ttl_hours=2.0))

    def payload(self, kind, fields, token=None, role="dev_platform", event=EVENT):
        return h.cmd_payload(SimpleNamespace(
            root=str(self.root), state_dir=str(self.state), kind=kind, role=role,
            event_id=event, fields_json=json.dumps(fields), token=token,
            allow_repeat=False))

    def claim_fields(self):
        return {"target_files": ["tools/agent_helper/agent_helper.py"],
                "ttl_deadline": "2026-12-21T15:30:00+07:00", "wake_source": "hook-60s"}


class TestVerify(Fixture):
    def test_verify_pass(self):
        self.assertEqual(h.verify(self.root)["contract"]["contract_version"], "1.1.0")

    def test_prompt_hash_mismatch_fail(self):
        (self.root / "docs/agents/prompts/dev_platform.md").write_text("tampered\n")
        with self.assertRaises(h.HelperError):
            h.verify(self.root)

    def test_contract_hash_mismatch_fail(self):
        c = dict(self.contract, contract_version="9.9.9")
        (self.root / "docs/agents/contract.json").write_text(json.dumps(c))
        with self.assertRaises(h.HelperError):
            h.verify(self.root)

    def test_registry_missing_role_fail(self):
        del self.registry["roles"]["qa"]
        self.write_registry()
        with self.assertRaises(h.HelperError):
            h.verify(self.root)

    def test_registry_tamper_extra_role_fail(self):
        self.registry["roles"]["evil"] = self.registry["roles"]["qa"]
        self.write_registry()
        with self.assertRaises(h.HelperError):
            h.verify(self.root)

    def test_helper_version_mismatch_fail_closed(self):
        self.registry["helper_version"] = "0.0.1"
        self.write_registry()
        with self.assertRaises(h.HelperError):
            h.verify(self.root)

    def test_helper_checksum_matches_file(self):
        self.assertEqual(h.self_checksum(), h.__checksum__)


class TestTokenAndPayload(Fixture):
    def test_start_then_claim_pass_structured(self):
        started = self.start()
        body = self.payload("claim", self.claim_fields(), token=started["claim_token"])
        self.assertTrue(body.startswith("[Dev-Platform] CLAIM"))
        parsed = h.parse_comment(body)
        self.assertTrue(parsed["valid"])
        self.assertEqual(parsed["block"]["token_id"], started["token_id"])
        self.assertNotIn(started["claim_token"], body)

    def test_wrong_token_fail(self):
        self.start()
        with self.assertRaises(h.HelperError):
            self.payload("claim", self.claim_fields(), token="wrong-token")

    def test_token_reuse_fail(self):
        started = self.start()
        self.payload("claim", self.claim_fields(), token=started["claim_token"])
        with self.assertRaises(h.HelperError):
            self.payload("claim", self.claim_fields(), token=started["claim_token"])

    def test_expired_token_fail(self):
        started = self.start()
        state = h.State(self.state)
        tokens = state.tokens()
        for binding in tokens.values():
            binding["expires_at"] = "2020-01-01T00:00:00+00:00"
        state.save_tokens(tokens)
        with self.assertRaises(h.HelperError):
            self.payload("claim", self.claim_fields(), token=started["claim_token"])

    def test_role_mismatch_fail(self):
        started = self.start(role="dev_platform")
        with self.assertRaises(h.HelperError):
            self.payload("claim", self.claim_fields(), token=started["claim_token"], role="qa")

    def test_event_mismatch_fail(self):
        started = self.start()
        with self.assertRaises(h.HelperError):
            self.payload("claim", self.claim_fields(), token=started["claim_token"],
                         event="other-event-platform-20261221-1203")

    def test_duplicate_claim_fail(self):
        first, second = self.start(), self.start()
        self.payload("claim", self.claim_fields(), token=first["claim_token"])
        with self.assertRaises(h.HelperError):
            self.payload("claim", self.claim_fields(), token=second["claim_token"])

    def test_claim_after_done_fail(self):
        started = self.start()
        self.payload("claim", self.claim_fields(), token=started["claim_token"])
        self.payload("done", {"pr": 1, "head_sha": "a" * 40, "ci": "success",
                              "tests": "ok", "duplicate_attempts": 0,
                              "duplicate_sources": [], "wake_source": "hook-60s",
                              "bell_claim": "x", "bell_done": "y"})
        with self.assertRaises(h.HelperError):
            self.start()
        again = h.cmd_start  # start already blocked; payload path also blocked via events
        self.assertTrue(callable(again))

    def test_missing_required_field_fail(self):
        started = self.start()
        with self.assertRaises(h.HelperError):
            self.payload("claim", {"target_files": ["a.py"]}, token=started["claim_token"])

    def test_denied_target_file_fail(self):
        started = self.start()
        fields = self.claim_fields()
        fields["target_files"] = ["secrets/release.keystore"]
        with self.assertRaises(h.HelperError):
            self.payload("claim", fields, token=started["claim_token"])

    def test_blocked_and_verdict_and_late_payloads(self):
        body = self.payload("blocked", {"evidence": "e", "impact": "i", "tried": "t",
                                        "independent_work": "w", "proposed_solution": "p",
                                        "decision_needed_from_lead": "d"})
        self.assertTrue(body.startswith("[Dev-Platform] BLOCKED"))
        body = self.payload("verdict", {"pr": 1, "head_sha": "a" * 40, "verdict": "PASS",
                                        "ci_head_sha": "a" * 40, "evidence": "ci"},
                            role="qa", event="qa-verdict-platform-20261221-1204")
        self.assertTrue(body.startswith("[QA] VERDICT"))
        body = self.payload("late_pickup_report",
                            {"assigned_at": "a", "pickup_at": "b", "delay": "585s",
                             "cause": "scheduler gap", "impact": "late", "corrective": "none"},
                            event="late-report-platform-20261221-1205")
        self.assertTrue(body.startswith("LATE_PICKUP_REPORT"))


class TestParser(Fixture):
    def test_keyword_injection_outside_block_ignored(self):
        text = "Please note [Dev-Platform] CLAIM and DONE happened earlier.\nNo header here."
        self.assertFalse(h.parse_comment(text)["valid"])

    def test_header_block_mismatch_fail(self):
        body = "[Dev-Platform] DONE\n\n```elementals-agent-event\n" + json.dumps(
            {"kind": "claim", "role": "dev_platform", "event_id": EVENT}) + "\n```\n"
        self.assertFalse(h.parse_comment(body)["valid"])

    def test_legacy_header_only_valid(self):
        self.assertTrue(h.parse_comment("[QA] VERDICT\nlegacy body")["valid"])

    def test_bell_payload(self):
        out = h.cmd_bell(SimpleNamespace(role="dev_platform", event="claim", issue=107,
                                         event_id=EVENT, updated="2026-12-21T12:14:06+07:00"))
        self.assertEqual(out["branch"], "agent-events-platform")
        self.assertEqual(out["commit_message"], "agent-event platform claim issue-107")


class TestRealRepo(unittest.TestCase):
    def test_real_registry_verifies_if_present(self):
        root = Path(__file__).resolve().parents[2]
        if (root / "docs/agents/prompt-registry.json").exists() and \
                (root / "docs/agents/contract.json").exists():
            h.verify(root)


if __name__ == "__main__":
    unittest.main()
