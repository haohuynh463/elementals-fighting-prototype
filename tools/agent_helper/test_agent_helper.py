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


class TestFlexPendingPin(Fixture):
    """Issue #259 DECISION 8115115876 A1-A4: flex_worker consumer."""

    def flex_entry(self):
        return self.registry["roles"]["flex_worker"]

    def make_pending_pre_canonical(self):
        self.registry["roles"]["flex_worker"] = {
            "name": "Flex", "prompt_version": None,
            "prompt_file": "docs/agents/prompts/flex-worker.md",
            "prompt_hash": None,
            "pin_status": h.PIN_STATUS_PENDING_PRE_CANONICAL}
        self.write_registry()

    def make_pinned_pending_rollout(self):
        metadata = {"role_id": "flex_worker",
                    "prompt_version": "draft-pending-registry-pin",
                    "contract_version": "pending-platform-pin",
                    "ownership_ref": "#/roles/flex_worker/ownership_paths",
                    "forbidden": ["self_merge_own_pr"],
                    "startup_steps": ["helper_start"],
                    "escalation": ["blocked_confirmation"]}
        text = ("# prompt flex_worker\n\n"
                "```elementals-prompt-metadata\n"
                + json.dumps(metadata) + "\n```\n")
        rel = "docs/agents/prompts/flex-worker.md"
        (self.root / rel).write_text(text)
        self.registry["roles"]["flex_worker"] = {
            "name": "Flex",
            "prompt_version": "draft-pending-registry-pin",
            "prompt_file": rel, "prompt_hash": sha(text),
            "pin_status": h.PIN_STATUS_PINNED_PENDING_ROLLOUT,
            "bootstrap": (
                "bootstrap flex pin "
                "prompt_version=draft-pending-registry-pin "
                f"prompt_hash={sha(text)} "
                f"contract_hash={self.contract['contract_hash']} "
                f"helper_version={h.HELPER_VERSION}")}
        self.write_registry()
        return text

    def test_seven_canonical_roles_incl_flex_verify(self):
        self.assertEqual(
            set(h.ROLES),
            {"lead", "dev_gameplay", "dev_presentation", "dev_platform",
             "character_content", "qa", "flex_worker"})
        self.assertIn("flex_worker", h.verify(self.root)["registry"]["roles"])

    def test_missing_flex_worker_fail(self):
        del self.registry["roles"]["flex_worker"]
        self.write_registry()
        with self.assertRaises(h.HelperError):
            h.verify(self.root)

    def test_registry_malformed_and_duplicate_key_fail(self):
        path = self.root / "docs/agents/prompt-registry.json"
        for raw in ('{"roles": ', '{"roles": {}, "roles": {}}',
                    '{"roles": []}'):
            path.write_text(raw)
            with self.assertRaises(h.HelperError, msg=raw):
                h.verify(self.root)

    def test_registry_entry_non_object_fail(self):
        self.registry["roles"]["flex_worker"] = "flex"
        self.write_registry()
        with self.assertRaises(h.HelperError):
            h.verify(self.root)

    def test_pending_pre_canonical_recognised_but_start_fail_closed(self):
        self.make_pending_pre_canonical()
        self.assertIn("flex_worker", h.verify(self.root)["registry"]["roles"])
        with self.assertRaises(h.HelperError):
            self.start(role="flex_worker")
        self.assertFalse((self.state / "tokens.json").exists())
        with self.assertRaises(h.HelperError):
            h.verify(self.root, {"expected_role": "flex_worker",
                                 "prompt_hash": sha("invented")})

    def test_pending_pre_canonical_invented_pin_fail(self):
        for mutate in (
                lambda e: e.update(prompt_hash=sha("invented")),
                lambda e: e.update(prompt_version="v9.9.9"),
                lambda e: e.update(bootstrap="bootstrap flex ready")):
            self.make_pending_pre_canonical()
            mutate(self.flex_entry())
            self.write_registry()
            with self.assertRaises(h.HelperError):
                h.verify(self.root)

    def test_pinned_pending_rollout_exact_bytes_but_not_ready(self):
        self.make_pinned_pending_rollout()
        self.assertIn("flex_worker", h.verify(self.root)["registry"]["roles"])
        with self.assertRaises(h.HelperError):
            self.start(role="flex_worker")
        self.assertFalse((self.state / "tokens.json").exists())

    def test_pinned_pending_rollout_hash_and_version_mismatch_fail(self):
        self.make_pinned_pending_rollout()
        self.flex_entry()["prompt_hash"] = sha("tampered")
        self.write_registry()
        with self.assertRaises(h.HelperError):
            h.verify(self.root)
        self.make_pinned_pending_rollout()
        self.flex_entry()["prompt_version"] = "v9.9.9"
        self.write_registry()
        with self.assertRaises(h.HelperError):
            h.verify(self.root)

    def test_pinned_pending_rollout_missing_file_fail(self):
        self.make_pinned_pending_rollout()
        (self.root / "docs/agents/prompts/flex-worker.md").unlink()
        with self.assertRaises(h.HelperError):
            h.verify(self.root)

    def test_canonical_status_with_pending_metadata_fail(self):
        # Dropping pin_status must not launder pending metadata into a
        # canonical/ready pin.
        self.make_pinned_pending_rollout()
        del self.flex_entry()["pin_status"]
        self.write_registry()
        with self.assertRaises(h.HelperError):
            h.verify(self.root)

    def test_unknown_pin_status_fail(self):
        self.flex_entry()["pin_status"] = "ready-ish"
        self.write_registry()
        with self.assertRaises(h.HelperError):
            h.verify(self.root)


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


class TestCgGemSliceA(unittest.TestCase):
    """Issue #141 slice A: CG-2/3/4/5-shadow, GEM-1/2/3/5 fixtures."""

    NOW = "2026-12-22T07:00:00Z"

    def pointer(self, assignment="assign-1", event="cg-test-20261222-1301",
                **over):
        kw = dict(
            correlation_id="corr-1",
            assignment_key=h.cg_assignment_key(141, event, assignment),
            assignment_id=assignment, generation=1, role="dev_platform",
            work_order_comment_id=7939306622,
            target_files=["tools/agent_helper/agent_helper.py"],
            ttl_deadline="2026-12-23T12:00:00+07:00", work_order_rev=1,
            latest_instruction_comment_id=7939306622, state="open",
            role_token_label="t=15141")
        kw.update(over)
        return h.cg_make_pointer(**kw)

    def assert_artifact(self, art, acceptance):
        for field in ("correlation_id", "assignment_key", "claim_key",
                      "timestamps_utc", "verdict", "reason"):
            self.assertIn(field, art)
        self.assertTrue(set(acceptance) <= set(art["acceptance_ids"]))
        self.assertTrue(art["shadow_only"])
        self.assertFalse(art["production_atomicity_claimed"])
        json.dumps(art)  # machine-checkable JSON

    # CG-2
    def test_cg2_three_keys_separate_same_token_not_merged(self):
        p1, p2 = self.pointer(), self.pointer(
            assignment="assign-2", event="cg-test-20261222-1302")
        self.assertEqual(p1["role_token_label"], p2["role_token_label"])
        self.assertNotEqual(p1["assignment_key"], p2["assignment_key"])
        d1 = h.cg_delivery_key("github", "3860991304718614528", "177d963")
        d2 = h.cg_delivery_key("github", "3860991304718614529", "177d963")
        self.assertNotEqual(d1, d2)
        self.assertNotIn(d1, (p1["assignment_key"],))
        c1 = h.cg_claim_key(p1["assignment_key"], 1)
        c2 = h.cg_claim_key(p1["assignment_key"], 2)
        self.assertNotEqual(c1, c2)
        coord = h.ShadowCoordinator()
        first = coord.ingest_delivery(delivery_key=d1,
                                      assignment_key=p1["assignment_key"],
                                      correlation_id="corr-1")
        replay = coord.ingest_delivery(delivery_key=d1,
                                       assignment_key=p1["assignment_key"],
                                       correlation_id="corr-1")
        other = coord.ingest_delivery(delivery_key=d2,
                                      assignment_key=p2["assignment_key"],
                                      correlation_id="corr-2")
        self.assertEqual(first["dedupe_result"], "new")
        self.assertEqual(replay["dedupe_result"], "duplicate")
        self.assertFalse(replay["filter_pass"])
        self.assertEqual(other["dedupe_result"], "new")
        self.assertEqual(len(coord.assignments), 2)

    # CG-3
    def test_cg3_timestamp_chain_unknown_and_secret_scan(self):
        chain = h.cg_timestamp_chain(
            {"push_commit_at": "2026-12-22T04:36:19Z",
             "github_delivery_at": "2026-12-22T04:36:21.237Z",
             "destination_accepted_at": "not_observable"})
        self.assertEqual(set(chain), set(h.CG_TIMESTAMP_STAGES))
        self.assertEqual(chain["worker_received_at"], "unknown")
        self.assertEqual(chain["destination_accepted_at"], "not_observable")
        log = h.cg_suppression_log(
            correlation_id="corr-1", assignment_key="a", filter_pass=False,
            dedupe_key="d", dedupe_result="suppressed",
            suppression_reason="duplicate_delivery",
            timestamps={"push_commit_at": "2026-12-22T04:36:19Z"})
        for field in ("filter_pass", "dedupe_key", "dedupe_result",
                      "suppression_reason"):
            self.assertIn(field, log)
        with self.assertRaises(h.HelperError):
            h.cg_scan_no_secrets({"authorization": "Bearer abcdefghij"})
        with self.assertRaises(h.HelperError):
            h.cg_scan_no_secrets({"note": "ghp_" + "a" * 30})
        with self.assertRaises(h.HelperError):
            h.cg_timestamp_chain({"invented_stage": self.NOW})

    # CG-4 + GEM-1
    def test_cg4_ack_first_order_and_gem1_deterministic(self):
        coord = h.ShadowCoordinator()
        art = coord.claim(self.pointer(), worker_id="w1", now=self.NOW,
                          t_recv_signal="2026-12-22T06:59:55Z")
        self.assert_artifact(art, ["CG-4", "GEM-1"])
        self.assertEqual(art["event_order"], ["pointer", "claim", "ack"])
        self.assertEqual(art["verdict"], "pass")
        self.assertFalse(art["deterministic"]["llm_inference_used"])
        self.assertEqual(art["deterministic"]["t_script_claim_post"], self.NOW)
        self.assertEqual(art["deterministic"]["t_llm_start"], "not_observable")
        # Lead decision 7940357908: no-slowdown evidence fields.
        self.assertEqual(art["deterministic"]["network_requests"], 0)
        self.assertEqual(art["deterministic"]["context_scan"], "pointer_only")
        self.assertEqual(art["deterministic"]["token_usage"], "not_observable")

    def test_cg4_negative_pointers_rejected_before_claim(self):
        good = self.pointer()
        for mutate, kwargs in (
                ({"role": "qa"}, {}),
                ({"generation": 2}, {"expect_generation": 1}),
                ({"state": "closed"}, {}),
                ({"ttl_deadline": "2026-12-22T06:00:00Z"}, {})):
            bad = dict(good); bad.update(mutate)
            bad["pointer_hash"] = h.cg_pointer_hash(bad)
            with self.assertRaises(h.HelperError):
                h.cg_validate_pointer(bad, expect_role="dev_platform",
                                      now=self.NOW, **kwargs)
        tampered = dict(good); tampered["target_files"] = ["docs/ROADMAP.md"]
        with self.assertRaises(h.HelperError):  # hash no longer matches
            h.cg_validate_pointer(tampered, expect_role="dev_platform",
                                  now=self.NOW)

    # CG-5 shadow + GEM-2
    def test_cg5_dual_claim_one_winner_stale_write_rejected(self):
        coord = h.ShadowCoordinator()
        p = self.pointer()
        winner = coord.claim(p, worker_id="w1", now=self.NOW)
        loser = coord.claim(p, worker_id="w2", now=self.NOW)
        self.assertEqual(winner["verdict"], "pass")
        self.assertEqual(loser["verdict"], "rejected")
        self.assertEqual(loser["dual_claim_rejection_count"], 1)
        # Takeover only after lease+grace; then old fence writes rejected.
        later = "2026-12-22T07:10:00Z"  # lease 120s + grace 60s passed
        takeover = coord.claim(p, worker_id="w2", now=later)
        self.assertEqual(takeover["verdict"], "pass")
        self.assertEqual(takeover["fence"], winner["fence"] + 1)
        stale = coord.authorize_write(
            assignment_key=p["assignment_key"], claim_key=winner["claim_key"],
            fence=winner["fence"], now=later)
        fresh = coord.authorize_write(
            assignment_key=p["assignment_key"], claim_key=takeover["claim_key"],
            fence=takeover["fence"], now=later)
        self.assertEqual(stale["verdict"], "rejected")
        self.assertEqual(fresh["verdict"], "pass")

    def test_gem2_yield_releases_lease_old_fence_rejected_reclaim(self):
        coord = h.ShadowCoordinator()
        p = self.pointer()
        first = coord.claim(p, worker_id="w1", now=self.NOW)
        with self.assertRaises(h.HelperError):
            coord.yield_claim(assignment_key=p["assignment_key"],
                              claim_key=first["claim_key"],
                              fence=first["fence"], error_code="ERR_NOPE",
                              now=self.NOW)
        yielded = coord.yield_claim(
            assignment_key=p["assignment_key"], claim_key=first["claim_key"],
            fence=first["fence"], error_code="ERR_SCOPE_MISMATCH",
            now=self.NOW)
        self.assert_artifact(yielded, ["GEM-2"])
        self.assertTrue(yielded["lease_released"])
        stale = coord.authorize_write(
            assignment_key=p["assignment_key"], claim_key=first["claim_key"],
            fence=first["fence"], now=self.NOW)
        self.assertEqual(stale["verdict"], "rejected")
        reclaim = coord.claim(p, worker_id="w2", now=self.NOW)
        self.assertEqual(reclaim["verdict"], "pass")
        self.assertEqual(reclaim["fence"], first["fence"] + 1)

    # GEM-3
    def test_gem3_rev_monotonic_scope_without_bump_detected(self):
        coord = h.ShadowCoordinator()
        p = self.pointer()
        coord.update_work_order(
            assignment_key=p["assignment_key"], work_order_rev=1,
            latest_instruction_comment_id=100, scope_hash="sha256:aaa")
        with self.assertRaises(h.HelperError):  # scope changed, rev same
            coord.update_work_order(
                assignment_key=p["assignment_key"], work_order_rev=1,
                latest_instruction_comment_id=101, scope_hash="sha256:bbb")
        art = coord.update_work_order(
            assignment_key=p["assignment_key"], work_order_rev=2,
            latest_instruction_comment_id=101, scope_hash="sha256:bbb")
        self.assert_artifact(art, ["GEM-3"])
        with self.assertRaises(h.HelperError):  # rev backwards
            coord.update_work_order(
                assignment_key=p["assignment_key"], work_order_rev=1,
                latest_instruction_comment_id=102, scope_hash="sha256:bbb")
        with self.assertRaises(h.HelperError):  # stale pointer rev=1 < 2
            coord.claim(p, worker_id="w1", now=self.NOW)

    # GEM-5
    def test_gem5_quad_hash_threshold_table(self):
        base = {"contract_hash": "sha256:c1",
                "prompt_registry_hash": "sha256:p1",
                "base_repo_sha": "a" * 40, "work_order_rev_hash": "sha256:w1"}
        targets = ["tools/agent_helper/agent_helper.py"]
        def ev(current=None, drift=(), check_ok=True):
            return h.cg_evaluate_cache(base, current or dict(base),
                                       drift_commits=list(drift),
                                       target_files=targets,
                                       check_ok=check_ok)
        self.assertTrue(ev()["cache_hit"])
        self.assertTrue(ev(drift=[["README.md"], ["ROSTER.md"]])["cache_hit"])
        three = ev(drift=[["README.md"], ["ROSTER.md"], ["CREDITS.md"]])
        self.assertFalse(three["cache_hit"])
        self.assertEqual(three["reason"],
                         "independent_drift_at_least_3_commits")
        touched = ev(drift=[["tools/agent_helper/agent_helper.py"]])
        self.assertEqual(touched["reason"],
                         "base_drift_touches_target_or_core")
        core = ev(drift=[["docs/agents/contract.json"]])
        self.assertFalse(core["cache_hit"])
        for field, reason in (
                ("contract_hash", "contract_hash_changed"),
                ("prompt_registry_hash", "prompt_registry_hash_changed"),
                ("work_order_rev_hash", "work_order_rev_hash_changed")):
            changed = dict(base); changed[field] = "sha256:changed"
            art = ev(current=changed)
            self.assertFalse(art["cache_hit"], field)
            self.assertEqual(art["reason"], reason)
            self.assertNotEqual(art["cached_state_key"],
                                art["current_state_key"])
        self.assertEqual(ev(check_ok=False)["reason"], "status_check_failed")
        self.assertEqual(ev()["thresholds"]["independent_drift_max_commits"], 2)

    def test_cg_shadow_cli_claim_artifact(self):
        p = self.pointer()
        payload = {"operation": "claim", "pointer": p, "now": self.NOW,
                   "delivery_key": h.cg_delivery_key("github", "d-1"),
                   "t_recv_signal": "2026-12-22T06:59:55Z"}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input.json"
            path.write_text(json.dumps(payload))
            art = h.cmd_cg_shadow(SimpleNamespace(
                input_file=str(path), role="dev_platform", worker_id="w1"))
        self.assert_artifact(art, ["CG-2", "CG-3", "CG-4", "CG-5",
                                   "GEM-1", "GEM-3"])
        self.assertEqual(art["suppression_log"]["dedupe_result"], "new")



class TestRealRepo(unittest.TestCase):
    def test_real_registry_verifies_if_present(self):
        root = Path(__file__).resolve().parents[2]
        if (root / "docs/agents/prompt-registry.json").exists() and \
                (root / "docs/agents/contract.json").exists():
            h.verify(root)


if __name__ == "__main__":
    unittest.main()
