#!/usr/bin/env python3
"""Unit tests for check_agent_contract.py (Stage 1, Issue #101).

PASS on the real contract plus deliberate FAIL fixtures: tampered hash,
missing role, duplicate token, missing template field, docs-sync group
missing, QA exact-head / exception expiry missing, supply-chain
changelog/rollback missing, direct-main fixture flagged, legitimate
merge not flagged.

    python3 -m unittest discover -s tools/agent_contract -p 'test_*.py' -v
    # or
    python3 tools/agent_contract/test_check_agent_contract.py
"""

import copy
import hashlib
import shutil
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import check_agent_contract as checker  # noqa: E402

REPO_ROOT = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
)
CONTRACT_PATH = os.path.join(REPO_ROOT, "docs", "agents", "contract.json")


def load_contract():
    with open(CONTRACT_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def mutated(mutate, *, rehash=True):
    """Deep-copy the real contract, mutate it, optionally fix the hash.

    Rehashing isolates the structural failure under test from the hash
    check; the tamper test opts out.
    """
    contract = copy.deepcopy(load_contract())
    mutate(contract)
    if rehash:
        contract["contract_hash"] = checker.canonical_hash(contract)
    return contract


class ContractValidationTest(unittest.TestCase):
    def assertValid(self, contract, repo_root=None):
        errors = checker.validate_contract(contract, repo_root=repo_root)
        self.assertEqual(errors, [], msg=f"errors={errors}")

    def assertInvalid(self, contract, needle):
        errors = checker.validate_contract(contract)
        self.assertTrue(errors, msg="expected validation errors")
        self.assertTrue(
            any(needle in e for e in errors),
            msg=f"needle {needle!r} not in errors={errors}",
        )

    def test_real_contract_passes(self):
        self.assertValid(load_contract())

    def test_real_contract_ownership_paths_exist(self):
        # Literal (non-glob) ownership paths must exist in the repo.
        self.assertValid(load_contract(), repo_root=REPO_ROOT)

    def test_tampered_hash_fails(self):
        contract = mutated(
            lambda c: c["state_machine"]["thresholds_seconds"].update(
                pickup_late=999),
            rehash=False,
        )
        self.assertInvalid(contract, "contract_hash")

    def test_missing_role_fails(self):
        contract = mutated(
            lambda c: c.update(
                roles=[r for r in c["roles"] if r["id"] != "qa"]))
        self.assertInvalid(contract, "missing required role 'qa'")

    def test_missing_flex_worker_role_fails(self):
        contract = mutated(
            lambda c: c.update(
                roles=[r for r in c["roles"] if r["id"] != "flex_worker"]))
        self.assertInvalid(contract, "missing required role 'flex_worker'")

    def test_unknown_role_fails(self):
        def mutate(c):
            evil = copy.deepcopy(c["roles"][-1])
            evil.update(id="evil", comment_label="[Evil]",
                        status_token_key="e",
                        bell_branch="agent-events-evil")
            c["roles"].append(evil)
        self.assertInvalid(mutated(mutate), "unknown role 'evil'")

    def test_duplicate_flex_worker_role_fails(self):
        def mutate(c):
            dup = copy.deepcopy(
                next(r for r in c["roles"] if r["id"] == "flex_worker"))
            dup.update(comment_label="[Flex2]", status_token_key="x",
                       bell_branch="agent-events-flex2")
            c["roles"].append(dup)
        self.assertInvalid(mutated(mutate), "duplicate value 'flex_worker'")

    def _metadata_root(self, registry_roles):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = tmp.name
        os.makedirs(os.path.join(root, "docs", "agents", "prompts"))
        os.makedirs(os.path.join(root, "tools", "agent_helper"))
        shutil.copyfile(
            os.path.join(REPO_ROOT, "tools", "agent_helper",
                         "agent_helper.py"),
            os.path.join(root, "tools", "agent_helper", "agent_helper.py"))
        with open(os.path.join(root, "docs", "agents",
                               "prompt-registry.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({"roles": registry_roles}, fh)
        return root

    def test_prompt_metadata_registry_missing_flex_fails(self):
        roles = {rid: {"prompt_file": f"docs/agents/prompts/{rid}.md",
                       "prompt_version": "v3.1.0",
                       "prompt_hash": "sha256:" + "0" * 64}
                 for rid in checker.REQUIRED_ROLE_IDS if rid != "flex_worker"}
        errors = checker.check_prompt_metadata_files(
            load_contract(), self._metadata_root(roles))
        self.assertTrue(any("registry roles" in e for e in errors), errors)

    def test_prompt_metadata_pending_pre_canonical_flex_recognised(self):
        roles = {rid: {"prompt_file": f"docs/agents/prompts/{rid}.md",
                       "prompt_version": "v3.1.0",
                       "prompt_hash": "sha256:" + "0" * 64}
                 for rid in checker.REQUIRED_ROLE_IDS}
        roles["flex_worker"] = {
            "prompt_file": "docs/agents/prompts/flex-worker.md",
            "prompt_version": None, "prompt_hash": None,
            "pin_status": "pending_pr294_canonical_on_main_no_invented_hash"}
        errors = checker.check_prompt_metadata_files(
            load_contract(), self._metadata_root(roles))
        self.assertFalse(
            any("flex_worker" in e for e in errors), errors)

    def test_prompt_metadata_pinned_pending_hash_mismatch_fails(self):
        roles = {rid: {"prompt_file": f"docs/agents/prompts/{rid}.md",
                       "prompt_version": "v3.1.0",
                       "prompt_hash": "sha256:" + "0" * 64}
                 for rid in checker.REQUIRED_ROLE_IDS}
        roles["flex_worker"] = {
            "prompt_file": "docs/agents/prompts/flex-worker.md",
            "prompt_version": "draft-pending-registry-pin",
            "prompt_hash": "sha256:" + hashlib.sha256(b"x").hexdigest(),
            "pin_status": "pinned_exact_bytes_pending_rollout_metadata"}
        root = self._metadata_root(roles)
        with open(os.path.join(root, "docs", "agents", "prompts",
                               "flex-worker.md"), "w",
                  encoding="utf-8") as fh:
            fh.write("# flex prompt tampered\n")
        errors = checker.check_prompt_metadata_files(
            load_contract(), root)
        self.assertTrue(
            any("flex_worker" in e and "hash mismatch" in e
                for e in errors), errors)

    def test_duplicate_status_token_fails(self):
        def mutate(c):
            c["roles"][1]["status_token_key"] = \
                c["roles"][3]["status_token_key"]
        self.assertInvalid(mutated(mutate), "duplicate value")

    def test_duplicate_bell_branch_fails(self):
        def mutate(c):
            c["roles"][1]["bell_branch"] = c["roles"][3]["bell_branch"]
        self.assertInvalid(mutated(mutate), "bell_branch")

    def test_missing_template_field_fails(self):
        def mutate(c):
            c["templates"]["claim"]["required_fields"].remove("ttl_deadline")
        self.assertInvalid(mutated(mutate), "ttl_deadline")

    def test_docs_sync_group_missing_fails(self):
        def mutate(c):
            c["docs_sync"]["rules"] = [
                r for r in c["docs_sync"]["rules"] if r["name"] != "process"
            ]
        self.assertInvalid(mutated(mutate), "missing group 'process'")

    def test_qa_exact_head_missing_fails(self):
        def mutate(c):
            c["qa_exact_head"]["head_change_invalidates_verdict"] = False
        self.assertInvalid(mutated(mutate), "qa_exact_head")

    def test_exception_expiry_missing_fails(self):
        def mutate(c):
            c["exceptions"]["required_fields"].remove("exception_expires_at")
        self.assertInvalid(mutated(mutate), "exception_expires_at")

    def test_exception_expired_must_fail_closed(self):
        def mutate(c):
            c["exceptions"]["expired_behavior"] = "warn_only"
        self.assertInvalid(mutated(mutate), "invalid_fail_closed")

    def test_supply_chain_changelog_rollback_missing_fails(self):
        def mutate(c):
            c["changelog"] = []
            c["rollback"]["procedure"] = ""
        errors = checker.validate_contract(mutated(mutate))
        self.assertTrue(any("changelog" in e for e in errors), errors)
        self.assertTrue(any("rollback" in e for e in errors), errors)

    def test_supply_chain_auto_apply_fails(self):
        def mutate(c):
            c["supply_chain"]["auto_apply_new_prompt_on_file_change"] = True
        self.assertInvalid(mutated(mutate), "auto_apply_new_prompt")

    def test_enforcement_claim_fails(self):
        def mutate(c):
            c["direct_main_evaluation"]["enforcement_claimed"] = True
        self.assertInvalid(mutated(mutate), "enforcement_claimed")

    def test_qa_must_not_edit_code_under_test(self):
        def mutate(c):
            qa = next(r for r in c["roles"] if r["id"] == "qa")
            qa["forbidden_self_actions"].remove("edit_code_under_test")
        self.assertInvalid(mutated(mutate), "edit_code_under_test")

    # --- Gemini Reviewer supplement + accepted design gate (#101) -------
    def test_gemini_section_missing_fails(self):
        contract = mutated(lambda c: c.pop("gemini_reviewer"))
        self.assertInvalid(contract, "gemini_reviewer")

    def test_gemini_trigger_missing_fails(self):
        def mutate(c):
            c["gemini_reviewer"]["trigger_conditions"].remove(
                "repeated_process_failure")
        self.assertInvalid(mutated(mutate), "trigger_conditions")

    def test_gemini_pool_order_fails(self):
        def mutate(c):
            c["gemini_reviewer"]["pool_rule"][
                "fallback_only_if_all_first_model_accounts_fail"] = False
        self.assertInvalid(mutated(mutate), "pool_rule")

    def test_gemini_record_field_missing_fails(self):
        def mutate(c):
            c["gemini_reviewer"]["required_record_fields"].remove(
                "qa_verdict_ref")
        self.assertInvalid(mutated(mutate), "required_record_fields")

    def test_gemini_discussion_limit_unbounded_fails(self):
        def mutate(c):
            c["gemini_reviewer"]["discussion_limit"][
                "default_review_rounds_per_gate"] = 99
        self.assertInvalid(mutated(mutate), "discussion_limit")

    def test_gemini_role_boundary_fails(self):
        def mutate(c):
            c["gemini_reviewer"]["cannot_merge"] = False
            c["gemini_reviewer"]["cannot_replace_qa_verdict"] = False
        errors = checker.validate_contract(mutated(mutate))
        self.assertTrue(any("cannot_merge" in e for e in errors), errors)
        self.assertTrue(
            any("cannot_replace_qa_verdict" in e for e in errors), errors)

    def test_gemini_pilot_metrics_missing_fails(self):
        def mutate(c):
            c["gemini_reviewer"]["pilot_metrics"].remove("quota_attempts")
        self.assertInvalid(mutated(mutate), "pilot_metrics")

    def test_min_parser_version_newer_than_checker_fails_closed(self):
        contract = mutated(lambda c: c.update(min_parser_version="9.9.9"))
        self.assertInvalid(contract, "min_parser_version")

    def test_event_id_pattern_and_bell_evidence(self):
        self.assertTrue(checker.EVENT_ID_RE.match(
            "stage1-agent-contract-platform-20261221-1028"))
        self.assertFalse(checker.EVENT_ID_RE.match("Bad Event!"))
        contract = mutated(
            lambda c: c["event_rules"].update(
                bell_is_pickup_evidence=True))
        self.assertInvalid(contract, "bell_is_pickup_evidence")

    def test_ownership_overlap_fails(self):
        def mutate(c):
            qa = next(r for r in c["roles"] if r["id"] == "qa")
            qa["ownership_paths"] = ["tools/*"]
        self.assertInvalid(mutated(mutate), "overlap DISALLOWED")

    def test_qa_full_head_sha_and_exception_authorized_by(self):
        def mutate(c):
            c["qa_exact_head"]["head_sha_format"] = "short_ok"
            c["exceptions"]["required_fields"].remove("authorized_by")
        errors = checker.validate_contract(mutated(mutate))
        self.assertTrue(any("head_sha_format" in e for e in errors), errors)
        self.assertTrue(any("authorized_by" in e for e in errors), errors)

    def test_formatting_variant_same_hash_one_char_tamper_fails(self):
        contract = load_contract()
        reformatted = json.loads(json.dumps(contract, indent=4))
        self.assertEqual(checker.canonical_hash(reformatted),
                         contract["contract_hash"])
        contract["gemini_reviewer"]["enabled_pilot"] = False
        self.assertInvalid(contract, "contract_hash")



LEGIT_MERGE = {
    "sha": "a" * 40,
    "branch": "main",
    "parents": ["b" * 40, "c" * 40],
    "associated_pull_requests": [
        {"number": 91, "merged": True, "head_sha": "c" * 40}
    ],
    "qa_verdict": {"head_sha": "c" * 40, "verdict": "PASS"},
    "ci": {"head_sha": "c" * 40, "conclusion": "success"},
    "author_login": "haohuynh463",
    "committer_login": "web-flow",
    "message": "Merge pull request #91",
}

DIRECT_MAIN = {
    "sha": "d" * 40,
    "branch": "main",
    "parents": ["b" * 40],
    "associated_pull_requests": [],
    "qa_verdict": None,
    "ci": None,
    "author_login": "haohuynh463",
    "committer_login": "haohuynh463",
    "message": "quick fix",
}


class DirectMainFixtureTest(unittest.TestCase):
    def labels(self):
        return [r["comment_label"] for r in load_contract()["roles"]]

    def test_legitimate_merge_not_flagged(self):
        flags = checker.evaluate_main_commit(
            copy.deepcopy(LEGIT_MERGE), role_labels=self.labels())
        self.assertEqual(flags, [])

    def test_direct_main_flagged(self):
        flags = checker.evaluate_main_commit(
            copy.deepcopy(DIRECT_MAIN), role_labels=self.labels())
        self.assertIn("no_associated_merged_pr", flags)
        self.assertIn("qa_verdict_missing_or_head_mismatch", flags)
        self.assertIn("ci_missing_or_head_mismatch_or_not_success", flags)
        self.assertIn("suspicious_commit_metadata", flags)

    def test_head_change_invalidates_verdict(self):
        commit = copy.deepcopy(LEGIT_MERGE)
        commit["qa_verdict"] = {"head_sha": "e" * 40, "verdict": "PASS"}
        flags = checker.evaluate_main_commit(commit, role_labels=self.labels())
        self.assertIn("qa_verdict_missing_or_head_mismatch", flags)

    def test_ci_on_other_head_flagged(self):
        commit = copy.deepcopy(LEGIT_MERGE)
        commit["ci"] = {"head_sha": "e" * 40, "conclusion": "success"}
        flags = checker.evaluate_main_commit(commit, role_labels=self.labels())
        self.assertIn("ci_missing_or_head_mismatch_or_not_success", flags)


class CliTest(unittest.TestCase):
    def run_cli(self, *extra):
        return subprocess.run(
            [sys.executable,
             os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "check_agent_contract.py"),
             "--contract", CONTRACT_PATH, *extra],
            capture_output=True, text=True, timeout=30,
        )

    def test_cli_pass_exit_0(self):
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertIn("PASS", proc.stdout)

    def test_cli_tampered_contract_exit_1(self):
        contract = mutated(
            lambda c: c.update(contract_version="9.9.9"), rehash=False)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "contract.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(contract, fh)
            proc = subprocess.run(
                [sys.executable,
                 os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "check_agent_contract.py"),
                 "--contract", path],
                capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(proc.returncode, 1, msg=proc.stdout + proc.stderr)
        self.assertIn("contract_hash", proc.stdout)


class Issue112SchemaTest(ContractValidationTest):
    def test_work_order_section_pilot_required(self):
        self.assertInvalid(
            mutated(lambda c: c.pop("work_order")), "work_order")
        self.assertInvalid(
            mutated(lambda c: c["work_order"].update(
                enforcement_status="mandatory")),
            "enforcement_status")
        self.assertInvalid(
            mutated(lambda c: c["work_order"]["profiles"]["compact"]
                    ["required_fields"].remove("objective")),
            "profiles.compact")
        self.assertInvalid(
            mutated(lambda c: c["work_order"]["changed_files_ci"].update(
                hard_block=True)),
            "changed_files_ci")
        self.assertInvalid(
            mutated(lambda c: c["roles"][3]["ownership_paths"].remove(
                "docs/agents/prompts/*")),
            "ownership_paths")

    def test_prompt_metadata_section_required(self):
        self.assertInvalid(
            mutated(lambda c: c.pop("prompt_metadata")), "prompt_metadata")
        self.assertInvalid(
            mutated(lambda c: c["prompt_metadata"].update(
                ownership_paths_not_repeated=False)),
            "ownership_paths_not_repeated")

    def test_changed_files_warn_metric_never_blocks(self):
        body = '- target_files: ["tools/agent_helper/agent_helper.py", "docs/agents/prompts/*"]\n'
        metric = checker.changed_files_warn_metric(
            body, ["tools/agent_helper/agent_helper.py",
                   "docs/agents/prompts/qa.md"])
        self.assertEqual(metric["status"], "ok")
        self.assertFalse(metric["hard_block"])
        metric = checker.changed_files_warn_metric(
            body, ["scripts/main.gd"])
        self.assertEqual(metric["status"], "warn_unexpected_files")
        self.assertEqual(metric["unexpected_files"], ["scripts/main.gd"])
        self.assertTrue(metric["false_positive_candidate"])
        metric = checker.changed_files_warn_metric("no target list", ["a.py"])
        self.assertEqual(metric["status"], "warn_missing_target_files")
        # PR body is data: shell-looking content is not executed/parsed.
        metric = checker.changed_files_warn_metric(
            'target_files: $(rm -rf /)', ["a.py"])
        self.assertEqual(metric["status"], "warn_missing_target_files")

    def test_check_work_order_cli_compact_qa_and_full(self):
        contract = load_contract()
        base = "e" * 40
        compact = {
            "version": "1.0.0", "profile": "compact", "role": "qa",
            "event_id": "qa-compact-platform-20261221-1400",
            "base_main": base, "objective": "verdict exact head",
            "target_files": [], "forbidden": ["edit code under test"],
            "acceptance": [{"id": "Q1", "check": "ci exact head"}],
            "evidence_required": ["ci link"], "escalate_if": ["head changed"],
        }
        full = dict(compact, profile="full", role="dev_platform",
                    event_id="full-wo-platform-20261221-1401",
                    target_files=["tools/agent_helper/agent_helper.py"],
                    acceptance=[{"id": "S1", "check": "schema",
                                 "verify_by": "unit tests"}],
                    context="ctx", invariants=["pilot"],
                    dependencies=["none"], risks=["drift"],
                    rollback="revert by PR", docs_sync="updated")
        for wo in (compact, full):
            with tempfile.NamedTemporaryFile(
                    "w", suffix=".md", delete=False) as fh:
                fh.write("Human intent.\n\n```elementals-work-order\n"
                         + json.dumps(wo) + "\n```\n")
                name = fh.name
            try:
                rc = checker.main([
                    "--contract", CONTRACT_PATH, "--check-work-order", name,
                    "--expect-role", wo["role"],
                    "--expect-event-id", wo["event_id"],
                    "--expect-base-main", base])
                self.assertEqual(rc, 0)
            finally:
                os.unlink(name)
        self.assertEqual(contract["work_order"]["enforcement_status"],
                         "pilot")


if __name__ == "__main__":
    unittest.main(verbosity=2)
