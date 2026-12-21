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


if __name__ == "__main__":
    unittest.main(verbosity=2)
