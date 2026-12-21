#!/usr/bin/env python3
"""PASS/FAIL tests for the canonical agent helper (Issue #107)."""
import hashlib
import importlib.util
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

_spec = importlib.util.spec_from_file_location(
    "agent_helper", Path(__file__).with_name("agent_helper.py"))
h = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(h)

EVENT = "stage2-test-platform-20261221-1202"
BASE_MAIN = "6608c2f7802744831bd92dcfbee7e101db3dffae"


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
                              "prompt_hash": sha(text),
                              "bootstrap": (f"bootstrap {role_id} pin prompt_version=v3.0.0 "
                                            f"prompt_hash={sha(text)} "
                                            f"contract_hash={contract['contract_hash']} "
                                            f"helper_version={h.HELPER_VERSION}")}
        self.work_order = Path(self.tmp.name) / "work-order.md"
        self.work_order.write_text("# work order\nDo the thing.\n")
        self.registry = {"registry_version": "1.1.0",
                         "helper_version": h.HELPER_VERSION,
                         "contract_version": "1.1.0",
                         "contract_hash": contract["contract_hash"], "roles": roles}
        self.write_registry()

    def tearDown(self):
        self.tmp.cleanup()

    def write_registry(self):
        (self.root / "docs/agents/prompt-registry.json").write_text(json.dumps(self.registry))

    def start(self, role="dev_platform", event=EVENT, **over):
        kw = dict(root=str(self.root), state_dir=str(self.state), role=role,
                  event_id=event, issue=107, base_main=BASE_MAIN,
                  work_order_file=str(self.work_order), ttl_hours=2.0)
        kw.update(over)
        return h.cmd_start(SimpleNamespace(**kw))

    def payload(self, kind, fields, token=None, role="dev_platform", event=EVENT, **over):
        kw = dict(root=str(self.root), state_dir=str(self.state), kind=kind, role=role,
                  event_id=event,
                  fields_json=fields if isinstance(fields, str) else json.dumps(fields),
                  token=token, issue=107, base_main=BASE_MAIN,
                  work_order_file=str(self.work_order), work_order_hash=None,
                  allow_repeat=False)
        kw.update(over)
        return h.cmd_payload(SimpleNamespace(**kw))

    def commit(self, kind, event=EVENT):
        return h.cmd_commit_event(SimpleNamespace(
            root=str(self.root), state_dir=str(self.state), kind=kind, event_id=event,
            comment_id=123, comment_url="https://example.invalid/123"))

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
        # Same token + same payload while pending reissues idempotently (A1);
        # reuse after commit, or with different fields, fails.
        started = self.start()
        body = self.payload("claim", self.claim_fields(), token=started["claim_token"])
        self.assertEqual(body, self.payload("claim", self.claim_fields(),
                                            token=started["claim_token"]))
        other = dict(self.claim_fields(), wake_source="cron")
        with self.assertRaises(h.HelperError):
            self.payload("claim", other, token=started["claim_token"])
        self.commit("claim")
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
        other = dict(self.claim_fields(), wake_source="cron")
        with self.assertRaises(h.HelperError):
            self.payload("claim", other, token=second["claim_token"])
        self.commit("claim")
        third = self.start()
        with self.assertRaises(h.HelperError):
            self.payload("claim", self.claim_fields(), token=third["claim_token"])

    def test_claim_after_done_fail(self):
        started = self.start()
        self.payload("claim", self.claim_fields(), token=started["claim_token"])
        self.commit("claim")
        self.payload("done", {"pr": 1, "head_sha": "a" * 40, "ci": "success",
                              "tests": "ok", "duplicate_attempts": 0,
                              "duplicate_sources": [], "wake_source": "hook-60s",
                              "bell_claim": "x", "bell_done": "y"})
        # Pending done does not block yet (A1); committed done does.
        self.start()
        self.commit("done")
        with self.assertRaises(h.HelperError):
            self.start()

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


class TestGeminiGateA1PendingCommit(Fixture):
    def test_post_fail_retry_then_commit_then_duplicate_fail(self):
        started = self.start()
        body = self.payload("claim", self.claim_fields(), token=started["claim_token"])
        # Simulated post failure: retry same token/event/payload reissues.
        self.assertEqual(body, self.payload("claim", self.claim_fields(),
                                            token=started["claim_token"]))
        self.commit("claim")
        with self.assertRaises(h.HelperError):
            self.payload("claim", self.claim_fields(), token=started["claim_token"])

    def test_done_pending_retry_commit_duplicate(self):
        fields = {"pr": 1, "head_sha": "a" * 40, "ci": "success", "tests": "ok",
                  "duplicate_attempts": 0, "duplicate_sources": [],
                  "wake_source": "hook-60s", "bell_claim": "x", "bell_done": "y"}
        body = self.payload("done", fields)
        self.assertEqual(body, self.payload("done", fields))
        with self.assertRaises(h.HelperError):
            self.payload("done", dict(fields, tests="changed"))
        self.commit("done")
        with self.assertRaises(h.HelperError):
            self.payload("done", fields)

    def test_commit_without_pending_fail_and_double_commit_idempotent(self):
        with self.assertRaises(h.HelperError):
            self.commit("blocked")
        self.payload("blocked", {"evidence": "e", "impact": "i", "tried": "t",
                                 "independent_work": "w", "proposed_solution": "p",
                                 "decision_needed_from_lead": "d"})
        self.assertEqual(self.commit("blocked")["status"], "committed")
        self.assertTrue(self.commit("blocked")["already_committed"])


class TestGeminiGateA2Fields(Fixture):
    def test_reserved_override_fail(self):
        started = self.start()
        for key in ("kind", "role", "helper_version", "event_id", "token_id",
                    "prompt_version", "contract_hash", "issue", "base_main",
                    "work_order_hash"):
            fields = dict(self.claim_fields(), **{key: "evil"})
            with self.assertRaises(h.HelperError, msg=key):
                self.payload("claim", fields, token=started["claim_token"])

    def test_duplicate_json_key_fail(self):
        started = self.start()
        raw = ('{"target_files": ["a.py"], "target_files": ["b.py"], '
               '"ttl_deadline": "2026-12-21T15:30:00+07:00", "wake_source": "cron"}')
        with self.assertRaises(h.HelperError):
            self.payload("claim", raw, token=started["claim_token"])

    def test_newline_fence_injection_fail(self):
        started = self.start()
        for bad in ("line1\nline2", "x ```elementals-agent-event", "back`tick"):
            fields = dict(self.claim_fields(), wake_source=bad)
            with self.assertRaises(h.HelperError, msg=bad):
                self.payload("claim", fields, token=started["claim_token"])

    def test_bad_key_and_nested_value_fail(self):
        started = self.start()
        with self.assertRaises(h.HelperError):
            self.payload("claim", dict(self.claim_fields(), **{"Bad-Key": "x"}),
                         token=started["claim_token"])
        with self.assertRaises(h.HelperError):
            self.payload("claim", dict(self.claim_fields(), extra={"nested": 1}),
                         token=started["claim_token"])


class TestGeminiGateA3State(Fixture):
    def test_default_state_outside_repo(self):
        old = os.environ.pop(h.STATE_ENV, None)
        try:
            self.assertEqual(h.default_state_dir(), Path.home() / ".elementals_agent_state")
            os.environ[h.STATE_ENV] = str(Path(self.tmp.name) / "env-state")
            self.assertEqual(h.default_state_dir(), Path(self.tmp.name) / "env-state")
        finally:
            os.environ.pop(h.STATE_ENV, None)
            if old is not None:
                os.environ[h.STATE_ENV] = old

    def test_state_inside_repo_refused_without_flag(self):
        args = SimpleNamespace(root=str(self.root),
                               state_dir=str(self.root / ".agent_helper_state"))
        with self.assertRaises(h.HelperError):
            h.resolve_state_dir(args)
        args.allow_state_in_repo = True
        self.assertEqual(h.resolve_state_dir(args), self.root / ".agent_helper_state")

    def test_stale_lock_recovered_fresh_lock_not_stolen(self):
        state = h.State(self.state, lock_timeout=0.3, stale_after=30)
        lock = self.state / ".lock"
        lock.write_text(json.dumps({"pid": 999999, "acquired_at": time.time() - 3600}))
        with state.locked():
            pass  # stale + dead pid: recovered
        lock.write_text(json.dumps({"pid": os.getpid(), "acquired_at": time.time()}))
        with self.assertRaises(h.HelperError):
            with state.locked():
                pass  # fresh + alive pid: never stolen, times out
        lock.unlink()


class TestGeminiGateA4Parser(Fixture):
    def block(self, obj):
        return "```elementals-agent-event\n" + obj + "\n```\n"

    def test_multiple_blocks_fail(self):
        one = json.dumps({"kind": "claim", "role": "dev_platform", "event_id": EVENT})
        text = "[Dev-Platform] CLAIM\n\n" + self.block(one) + "\n" + self.block(one)
        self.assertFalse(h.parse_comment(text)["valid"])

    def test_duplicate_key_in_block_fail(self):
        raw = ('{"kind": "claim", "kind": "done", "role": "dev_platform", '
               f'"event_id": "{EVENT}"}}')
        text = "[Dev-Platform] CLAIM\n\n" + self.block(raw)
        self.assertFalse(h.parse_comment(text)["valid"])

    def test_non_object_block_and_missing_header_fail(self):
        text = "[Dev-Platform] CLAIM\n\n" + self.block('["claim"]')
        self.assertFalse(h.parse_comment(text)["valid"])
        one = json.dumps({"kind": "claim", "role": "dev_platform", "event_id": EVENT})
        self.assertFalse(h.parse_comment("intro\n\n" + self.block(one))["valid"])

    def test_nested_fence_fail(self):
        text = ("[Dev-Platform] CLAIM\n\n```elementals-agent-event\n"
                "{\"kind\": \"claim\"}\n```\n```\n")
        self.assertFalse(h.parse_comment(text)["valid"])


class TestGeminiGateA5LfHash(Fixture):
    def test_crlf_lf_same_hash_content_diff_still_diff(self):
        lf = Path(self.tmp.name) / "lf.md"
        crlf = Path(self.tmp.name) / "crlf.md"
        lf.write_bytes(b"# prompt\nline\n")
        crlf.write_bytes(b"# prompt\r\nline\r\n")
        self.assertEqual(h.file_hash(lf), h.file_hash(crlf))
        crlf.write_bytes(b"# prompt\r\nchanged\r\n")
        self.assertNotEqual(h.file_hash(lf), h.file_hash(crlf))
        bom = Path(self.tmp.name) / "bom.md"
        bom.write_bytes(b"\xef\xbb\xbf# prompt\nline\n")
        self.assertNotEqual(h.file_hash(lf), h.file_hash(bom))


class TestGeminiGateA6Binding(Fixture):
    def test_start_requires_base_main_and_work_order(self):
        with self.assertRaises(h.HelperError):
            self.start(base_main="6608c2f")  # short SHA
        with self.assertRaises(h.HelperError):
            self.start(work_order_file=None)
        with self.assertRaises(h.HelperError):
            self.start(work_order_file=str(Path(self.tmp.name) / "missing.md"))

    def test_binding_mismatch_each_field_fail(self):
        started = self.start()
        token = started["claim_token"]
        with self.assertRaises(h.HelperError):
            self.payload("claim", self.claim_fields(), token=token, issue=108)
        with self.assertRaises(h.HelperError):
            self.payload("claim", self.claim_fields(), token=token, base_main="a" * 40)
        other_wo = Path(self.tmp.name) / "other-wo.md"
        other_wo.write_text("# different work order\n")
        with self.assertRaises(h.HelperError):
            self.payload("claim", self.claim_fields(), token=token,
                         work_order_file=str(other_wo))
        # Correct binding still passes after the failed attempts.
        body = self.payload("claim", self.claim_fields(), token=token)
        parsed = h.parse_comment(body)
        self.assertTrue(parsed["valid"])
        self.assertEqual(parsed["block"]["base_main"], BASE_MAIN)
        self.assertEqual(parsed["block"]["issue"], 107)
        self.assertTrue(parsed["block"]["work_order_hash"].startswith("sha256:"))


class TestGeminiGateA7Pins(Fixture):
    def test_expected_pin_mismatch_fail_closed(self):
        entry = self.registry["roles"]["dev_platform"]
        ok = h.verify(self.root, {"expected_role": "dev_platform",
                                  "prompt_version": "v3.0.0",
                                  "prompt_hash": entry["prompt_hash"],
                                  "contract_hash": self.contract["contract_hash"],
                                  "helper_version": h.HELPER_VERSION,
                                  "registry_version": "1.1.0"})
        self.assertIn("registry", ok)
        for pins in ({"prompt_version": "v9.9.9"},
                      {"expected_role": "dev_platform", "prompt_hash": "sha256:" + "0" * 64},
                      {"contract_hash": "sha256:" + "0" * 64},
                      {"helper_version": "9.9.9"},
                      {"registry_version": "9.9.9"}):
            with self.assertRaises(h.HelperError, msg=str(pins)):
                h.verify(self.root, pins)

    def test_bootstrap_without_pin_fail(self):
        self.registry["roles"]["qa"]["bootstrap"] = "bootstrap qa without pins"
        self.write_registry()
        with self.assertRaises(h.HelperError):
            h.verify(self.root)



class TestGeminiGateA8TargetFiles(Fixture):
    def test_qa_empty_target_files_pass(self):
        body = self.payload("verdict", {"pr": 108, "head_sha": "a" * 40,
                                        "verdict": "PASS", "ci_head_sha": "a" * 40,
                                        "evidence": "ci", "target_files": []},
                            role="qa", event="qa-verdict-platform-20261221-1206")
        self.assertTrue(h.parse_comment(body)["valid"])
        started = self.start(role="qa", event="qa-claim-platform-20261221-1207")
        body = self.payload("claim", {"target_files": [],
                                      "ttl_deadline": "2026-12-21T15:30:00+07:00",
                                      "wake_source": "hook-60s"},
                            token=started["claim_token"], role="qa",
                            event="qa-claim-platform-20261221-1207")
        self.assertTrue(h.parse_comment(body)["valid"])

    def test_dev_empty_target_files_fail(self):
        started = self.start()
        fields = dict(self.claim_fields(), target_files=[])
        with self.assertRaises(h.HelperError):
            self.payload("claim", fields, token=started["claim_token"])

    def test_validation_fail_does_not_consume_token_or_lock_event(self):
        started = self.start()
        bad = dict(self.claim_fields(), target_files=["secrets/release.keystore"])
        with self.assertRaises(h.HelperError):
            self.payload("claim", bad, token=started["claim_token"])
        with self.assertRaises(h.HelperError):
            self.payload("claim", dict(self.claim_fields(), kind="done"),
                         token=started["claim_token"])
        # Same token + corrected fields still works; event was not locked.
        body = self.payload("claim", self.claim_fields(), token=started["claim_token"])
        self.assertTrue(h.parse_comment(body)["valid"])
        self.commit("claim")
        with self.assertRaises(h.HelperError):
            self.payload("claim", self.claim_fields(), token=started["claim_token"])


class TestRealRepo(unittest.TestCase):
    def test_real_registry_verifies_if_present(self):
        root = Path(__file__).resolve().parents[2]
        if (root / "docs/agents/prompt-registry.json").exists() and \
                (root / "docs/agents/contract.json").exists():
            h.verify(root)


if __name__ == "__main__":
    unittest.main()
