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
            "contract_version": "1.2.0",
            "roles": [
                {"id": rid, "ownership_paths": (
                    [] if rid == "qa" else
                    ["tools/*", ".github/workflows/*",
                     "docs/agents/contract.json",
                     "docs/agents/prompt-registry.json",
                     "docs/agents/prompts/*"] if rid == "dev_platform"
                    else ["docs/*"])}
                for rid in h.ROLES],
            "strict_parsing": {"max_work_order_file_bytes": 65536,
                               "max_work_order_block_bytes": 32768},
            "work_order": {
                "schema_version": "1.0.0", "enforcement_status": "pilot",
                "profiles": {
                    "compact": {"required_fields": list(h.WORK_ORDER_COMPACT_FIELDS)},
                    "full": {"required_fields": list(
                        h.WORK_ORDER_COMPACT_FIELDS + h.WORK_ORDER_FULL_EXTRA_FIELDS)}},
                "legacy_transition": {
                    "allowed": True, "expires_at": "2027-01-21T00:00:00+07:00"}},
            "prompt_metadata": {"block": "elementals-prompt-metadata"},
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
            metadata = {"role_id": role_id, "prompt_version": "v3.1.0",
                        "contract_version": "1.2.0",
                        "ownership_ref": f"#/roles/{role_id}/ownership_paths",
                        "forbidden": ["self_merge_own_pr"],
                        "startup_steps": ["helper_start"],
                        "escalation": ["blocked_confirmation"]}
            text = (f"# prompt {role_id}\n\n```elementals-prompt-metadata\n"
                    + json.dumps(metadata) + "\n```\n")
            rel = f"docs/agents/prompts/{role_id}.md"
            (self.root / rel).write_text(text)
            roles[role_id] = {"prompt_version": "v3.1.0", "prompt_file": rel,
                              "prompt_hash": sha(text),
                              "bootstrap": (f"bootstrap {role_id} pin prompt_version=v3.1.0 "
                                            f"prompt_hash={sha(text)} "
                                            f"contract_hash={contract['contract_hash']} "
                                            f"helper_version={h.HELPER_VERSION}")}
        self.work_order = self.make_work_order()
        self.registry = {"registry_version": "1.2.0",
                         "helper_version": h.HELPER_VERSION,
                         "contract_version": "1.2.0",
                         "contract_hash": contract["contract_hash"], "roles": roles}
        self.write_registry()

    def tearDown(self):
        self.tmp.cleanup()

    def make_work_order(self, role="dev_platform", event=EVENT,
                        target_files=None, acceptance=None, profile="compact",
                        name=None, **extra):
        if target_files is None:
            target_files = [] if role == "qa" else [
                "tools/agent_helper/agent_helper.py"]
        wo = {"version": "1.0.0", "profile": profile, "role": role,
              "event_id": event, "base_main": BASE_MAIN,
              "objective": "Do the thing safely.",
              "target_files": target_files,
              "forbidden": ["self merge"],
              "acceptance": acceptance or [
                  {"id": "A1", "check": "first check",
                   **({"verify_by": "unit tests"} if profile == "full" else {})},
                  {"id": "A2", "check": "second check",
                   **({"verify_by": "ci exact head"} if profile == "full" else {})}],
              "evidence_required": ["test output"],
              "escalate_if": ["scope conflict"]}
        if profile == "full":
            wo.update({"context": "ctx", "invariants": ["pilot"],
                       "dependencies": ["none"], "risks": ["drift"],
                       "rollback": "revert by PR", "docs_sync": "updated"})
        wo.update(extra)
        path = Path(self.tmp.name) / (name or f"wo-{role}-{event}.md")
        path.write_text("# work order\nHuman intent.\n\n"
                        "```elementals-work-order\n"
                        + json.dumps(wo, ensure_ascii=False, indent=2)
                        + "\n```\n")
        return path

    def acceptance_pass(self):
        return [{"id": "A1", "result": "pass",
                 "evidence": "unit tests 10 passed"},
                {"id": "A2", "result": "pass",
                 "evidence": "ci run 123 success exact head"}]

    def write_registry(self):
        (self.root / "docs/agents/prompt-registry.json").write_text(json.dumps(self.registry))

    def start(self, role="dev_platform", event=EVENT, **over):
        kw = dict(root=str(self.root), state_dir=str(self.state), role=role,
                  event_id=event, issue=107, base_main=BASE_MAIN,
                  work_order_file=str(self.make_work_order(role, event)),
                  ttl_hours=2.0)
        kw.update(over)
        return h.cmd_start(SimpleNamespace(**kw))

    def payload(self, kind, fields, token=None, role="dev_platform", event=EVENT, **over):
        kw = dict(root=str(self.root), state_dir=str(self.state), kind=kind, role=role,
                  event_id=event,
                  fields_json=fields if isinstance(fields, str) else json.dumps(fields),
                  token=token, issue=107, base_main=BASE_MAIN,
                  work_order_file=str(self.make_work_order(role, event)),
                  work_order_hash=None, allow_repeat=False)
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
        self.assertEqual(h.verify(self.root)["contract"]["contract_version"], "1.2.0")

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
                              "bell_claim": "x", "bell_done": "y",
                              "acceptance_results": self.acceptance_pass()})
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
                                        "ci_head_sha": "a" * 40, "evidence": "ci",
                                        "acceptance_results": self.acceptance_pass()},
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
                  "wake_source": "hook-60s", "bell_claim": "x", "bell_done": "y",
                  "acceptance_results": self.acceptance_pass()}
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
                                  "prompt_version": "v3.1.0",
                                  "prompt_hash": entry["prompt_hash"],
                                  "contract_hash": self.contract["contract_hash"],
                                  "helper_version": h.HELPER_VERSION,
                                  "registry_version": "1.2.0"})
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
                                        "evidence": "ci", "target_files": [],
                                        "acceptance_results": self.acceptance_pass()},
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


class TestIssue112WorkOrderSchema(Fixture):
    def test_compact_and_full_pass_qa_empty_pass(self):
        for profile in ("compact", "full"):
            info = h.parse_work_order_file(
                self.make_work_order(profile=profile, name=f"wo-{profile}.md"),
                self.contract, expect_role="dev_platform",
                expect_event_id=EVENT, expect_base_main=BASE_MAIN)
            self.assertEqual(info["acceptance_ids"], ["A1", "A2"])
        qa = h.parse_work_order_file(
            self.make_work_order(role="qa", event="qa-wo-platform-20261221-1300"),
            self.contract)
        self.assertEqual(qa["target_files"], [])

    def test_missing_field_each_profile_fail(self):
        for profile, field in (("compact", "objective"),
                               ("compact", "evidence_required"),
                               ("full", "context"), ("full", "rollback")):
            path = self.make_work_order(profile=profile,
                                        name=f"wo-miss-{profile}-{field}.md")
            text = path.read_text()
            wo = h.extract_fenced_block(text, h.WORK_ORDER_BLOCK)
            del wo[field]
            path.write_text("```elementals-work-order\n" + json.dumps(wo) + "\n```\n")
            with self.assertRaises(h.HelperError, msg=field):
                h.parse_work_order_file(path, self.contract)

    def test_strict_parser_failures(self):
        good = self.make_work_order(name="wo-good.md").read_text()
        cases = {
            "duplicate_key": good.replace('"version": "1.0.0"',
                                          '"version": "1.0.0", "version": "1.0.0"'),
            "multiple": good + "\n" + good,
            "unknown": good.replace('"objective"', '"surprise": 1, "objective"'),
            "reserved": good.replace('"objective"', '"token_id": "x", "objective"'),
            "trailing_comma": good.replace('"escalate_if": [\n    "scope conflict"\n  ]',
                                           '"escalate_if": ["scope conflict",]'),
            "bom": "\ufeff" + good,
            "null": good.replace("Human intent.", "Human\x00intent."),
            "non_object": "```elementals-work-order\n[1]\n```\n",
            "nested": good.replace("```\n", "```json\n{}\n```\n", 1),
        }
        for name, text in cases.items():
            with self.assertRaises(h.HelperError, msg=name):
                h.parse_work_order_text(text, self.contract)

    def test_mismatch_and_ownership_fail(self):
        with self.assertRaises(h.HelperError):
            h.parse_work_order_file(self.work_order, self.contract,
                                    expect_role="qa")
        with self.assertRaises(h.HelperError):
            h.parse_work_order_file(
                self.make_work_order(target_files=["scripts/combat/x.gd"],
                                     name="wo-outside.md"), self.contract)
        with self.assertRaises(h.HelperError):
            h.parse_work_order_file(
                self.make_work_order(role="qa",
                                     event="qa-wo2-platform-20261221-1301",
                                     target_files=["tests/x.py"],
                                     name="wo-qa-file.md"), self.contract)
        dup = [{"id": "A1", "check": "x"}, {"id": "A1", "check": "y"}]
        with self.assertRaises(h.HelperError):
            h.parse_work_order_file(
                self.make_work_order(acceptance=dup, name="wo-dup.md"),
                self.contract)

    def test_two_hashes_crlf_bom_trailing_human_text(self):
        text = self.make_work_order(name="wo-hash.md").read_text()
        info = h.parse_work_order_text(text, self.contract)
        crlf = h.parse_work_order_text(text.replace("\n", "\r\n"), self.contract)
        self.assertEqual(info["work_order_file_sha256"],
                         crlf["work_order_file_sha256"])
        self.assertEqual(info["work_order_block_sha256"],
                         crlf["work_order_block_sha256"])
        human = h.parse_work_order_text(
            text.replace("Human intent.", "Human intent changed."),
            self.contract)
        self.assertNotEqual(info["work_order_file_sha256"],
                            human["work_order_file_sha256"])
        self.assertEqual(info["work_order_block_sha256"],
                         human["work_order_block_sha256"])
        trailing = h.parse_work_order_text(text + " ", self.contract)
        self.assertNotEqual(info["work_order_file_sha256"],
                            trailing["work_order_file_sha256"])
        with self.assertRaises(h.HelperError):
            h.parse_work_order_text("\ufeff" + text, self.contract)

    def test_legacy_start_claim_done_visible_no_masquerade(self):
        with self.assertRaises(h.HelperError):
            self.start(work_order_file=None)
        with self.assertRaises(h.HelperError):
            self.start(work_order_file=None, legacy_work_order_reason="short")
        started = self.start(
            work_order_file=None,
            legacy_work_order_reason="pre-schema assignment from Lead")
        self.assertTrue(started["binding"]["legacy_work_order"])
        body = self.payload(
            "claim", self.claim_fields(), token=started["claim_token"],
            work_order_file=None,
            legacy_work_order_reason="pre-schema assignment from Lead")
        block = h.parse_comment(body)["block"]
        self.assertTrue(block["legacy_work_order"])
        self.assertIn("pre-schema", block["legacy_work_order_reason"])
        done = {"pr": 1, "head_sha": "a" * 40, "ci": "success",
                "tests": "unit ok", "duplicate_attempts": 0,
                "duplicate_sources": [], "wake_source": "cron",
                "bell_claim": "x", "bell_done": "y"}
        with self.assertRaises(h.HelperError):
            self.payload("done", dict(done,
                                      acceptance_results=self.acceptance_pass()),
                         work_order_file=None,
                         legacy_work_order_reason="pre-schema assignment")
        body = self.payload("done", done, work_order_file=None,
                            legacy_work_order_reason="pre-schema assignment")
        self.assertTrue(h.parse_comment(body)["block"]["legacy_work_order"])

    def test_acceptance_results_rules(self):
        bound = ["A1", "A2"]
        ok = self.acceptance_pass()
        h.validate_acceptance_results(ok, bound, {}, kind="done")
        bad_cases = [
            ok[:1],  # missing
            ok + [{"id": "A9", "result": "pass", "evidence": "extra evidence here"}],
            [ok[0], ok[0]],  # duplicate
            [dict(ok[0], evidence="ok"), ok[1]],  # generic evidence
            [dict(ok[0], result="deferred",
                  evidence="deferred without permission"), ok[1]],
            [dict(ok[0], result="fail", evidence="test failed in ci run"), ok[1]],
        ]
        for results in bad_cases:
            with self.assertRaises(h.HelperError, msg=str(results)):
                h.validate_acceptance_results(results, bound, {}, kind="done")
        deferred = [dict(ok[0], result="deferred",
                         evidence="lead escalation comment 123"), ok[1]]
        h.validate_acceptance_results(
            deferred, bound, {"A1": True}, kind="verdict", verdict="FAIL")
        with self.assertRaises(h.HelperError):
            h.validate_acceptance_results(ok, bound, {}, kind="verdict",
                                          verdict="FAIL")

    def test_prompt_metadata_drift_fail(self):
        prompt = self.root / "docs/agents/prompts/dev_platform.md"
        original = prompt.read_text()
        for mutate in (
                lambda t: t.replace("#/roles/dev_platform/ownership_paths",
                                    "tools/*"),
                lambda t: t.replace('"contract_version": "1.2.0"',
                                    '"contract_version": "2.0.0"'),
                lambda t: t.replace('"contract_version": "1.2.0"',
                                    '"contract_version": "1.3.0"'),
                lambda t: t.replace('"role_id": "dev_platform"',
                                    '"role_id": "qa"')):
            prompt.write_text(mutate(original))
            # Refresh registry hash so only metadata validation can fail.
            self.registry["roles"]["dev_platform"]["prompt_hash"] = \
                h.file_hash(prompt)
            self.registry["roles"]["dev_platform"]["bootstrap"] = (
                "bootstrap pin prompt_version=v3.1.0 "
                f"prompt_hash={h.file_hash(prompt)} "
                f"contract_hash={self.contract['contract_hash']} "
                f"helper_version={h.HELPER_VERSION}")
            self.write_registry()
            with self.assertRaises(h.HelperError):
                h.verify(self.root)

    def test_import_isolation_no_side_effect(self):
        # Parser functions are pure: importing must not print or mutate env.
        import subprocess, sys
        code = ("import importlib.util, os; before=dict(os.environ); "
                "spec=importlib.util.spec_from_file_location('h', r'%s'); "
                "m=importlib.util.module_from_spec(spec); "
                "spec.loader.exec_module(m); "
                "assert dict(os.environ)==before; print('clean')"
                % (Path(h.__file__).as_posix()))
        out = subprocess.check_output([sys.executable, "-c", code], text=True)
        self.assertEqual(out.strip(), "clean")
        source = Path(h.__file__).read_text()
        parser_section = source.split("WORK_ORDER_COMPACT_FIELDS")[1] \
            .split("def verify(")[0]
        for banned in ("subprocess", "socket", "eval(", "exec("):
            self.assertNotIn(banned, parser_section)


class TestRealRepo(unittest.TestCase):
    def test_real_registry_verifies_if_present(self):
        root = Path(__file__).resolve().parents[2]
        if (root / "docs/agents/prompt-registry.json").exists() and \
                (root / "docs/agents/contract.json").exists():
            h.verify(root)


if __name__ == "__main__":
    unittest.main()
