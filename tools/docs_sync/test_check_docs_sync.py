#!/usr/bin/env python3
"""Unit test matrix for check_docs_sync.py (Issue #90).

Run locally or in CI (push to main runs only this suite):

    python3 -m unittest discover -s tools/docs_sync -p 'test_*.py' -v
    # or
    python3 tools/docs_sync/test_check_docs_sync.py
"""

import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import check_docs_sync as gate  # noqa: E402

UPDATED = "Summary.\n\ndocs_sync: updated\n"
NOT_REQUIRED = (
    "Summary.\n\ndocs_sync: not_required\n"
    "docs_sync_reason: small refactor only, no behavior or interface change\n"
)


def check(files, body=UPDATED):
    return gate.evaluate(files, body)


class DocsSyncMatrixTest(unittest.TestCase):
    def assertPass(self, files, body=UPDATED):
        result = check(files, body)
        self.assertTrue(result.ok, msg=f"errors={result.errors}")

    def assertFail(self, files, body=UPDATED, needle=None):
        result = check(files, body)
        self.assertFalse(result.ok, msg=f"notes={result.notes}")
        if needle:
            self.assertTrue(
                any(needle in e for e in result.errors),
                msg=f"errors={result.errors}",
            )

    # --- required matrix (Issue #90) -------------------------------------
    def test_gameplay_without_docs_fails(self):
        self.assertFail(["scripts/main.gd"], needle="gameplay")

    def test_gameplay_with_readme_passes(self):
        self.assertPass(["scripts/main.gd", "README.md"])

    def test_gameplay_with_balance_passes(self):
        self.assertPass(["scripts/combat/hit.gd", "docs/BALANCE.md"])

    def test_gameplay_with_wrong_doc_fails(self):
        self.assertFail(["project.godot", "CREDITS.md"], needle="gameplay")

    def test_asset_without_roster_or_credits_fails(self):
        self.assertFail(["assets/hero.png"], needle="character_asset")
        self.assertFail(["assets.tar.gz.b64"], needle="character_asset")

    def test_asset_with_roster_passes(self):
        self.assertPass(["assets/hero.png", "ROSTER.md"])

    def test_asset_with_credits_passes(self):
        self.assertPass(["icon.svg", "CREDITS.md"])

    def test_ci_tools_with_technical_readme_passes(self):
        self.assertPass(
            [".github/workflows/docs-sync.yml", "tools/docs_sync/README.md"]
        )
        self.assertPass(["tools/balance_report.py", "README.md"])
        self.assertPass(
            ["tools/headless_regression/run_headless_regression.py",
             "tools/headless_regression/README.md"]
        )

    def test_ci_tools_without_docs_fails(self):
        self.assertFail(["export_presets.cfg"], needle="ci_build_tools")

    def test_process_missing_agents_or_roadmap_fails(self):
        # Neither AGENTS/CONTRIBUTING nor ROADMAP.
        self.assertFail(
            [".github/pull_request_template.md", "README.md"],
            needle="process",
        )
        # AGENTS present, ROADMAP missing (all-of).
        self.assertFail(["AGENTS.md"], needle="docs/ROADMAP.md")
        # ROADMAP present, AGENTS/CONTRIBUTING missing.
        self.assertFail(
            ["orchestrator/orchestrator.py", "docs/ROADMAP.md"],
            needle="process",
        )

    def test_process_with_agents_and_roadmap_passes(self):
        self.assertPass(["AGENTS.md", "docs/ROADMAP.md"])
        self.assertPass(
            [".github/pull_request_template.md", "CONTRIBUTING.md",
             "docs/ROADMAP.md"]
        )

    def test_plan_roadmap_passes(self):
        self.assertPass(["docs/ROADMAP.md"])

    def test_missing_docs_sync_field_fails(self):
        self.assertFail(["README.md"], body="Summary only.\n",
                        needle="docs_sync")

    def test_invalid_docs_sync_value_fails(self):
        self.assertFail(["README.md"], body="docs_sync: maybe\n",
                        needle="Invalid docs_sync")

    def test_conflicting_docs_sync_values_fail(self):
        self.assertFail(
            ["README.md"],
            body="docs_sync: updated\ndocs_sync: not_required\n",
            needle="conflicting",
        )

    def test_not_required_without_reason_fails(self):
        self.assertFail(["scripts/main.gd"],
                        body="docs_sync: not_required\n",
                        needle="docs_sync_reason")

    def test_not_required_empty_or_placeholder_reason_fails(self):
        for reason in ("", "todo", "n/a", "...", "fix"):
            with self.subTest(reason=reason):
                self.assertFail(
                    ["scripts/main.gd"],
                    body=f"docs_sync: not_required\ndocs_sync_reason: {reason}\n",
                    needle="docs_sync_reason",
                )

    def test_not_required_with_specific_reason_passes(self):
        # Even for a mapped group: the reason is the documented escape.
        self.assertPass(["scripts/main.gd"], body=NOT_REQUIRED)

    def test_docs_only_passes(self):
        self.assertPass(["README.md"])
        self.assertPass(["docs/BALANCE.md", "ROSTER.md"])

    def test_unknown_small_code_with_not_required_passes(self):
        self.assertPass(["some_new_file.xyz"], body=NOT_REQUIRED)
        self.assertPass(["tests/headless/cases.json"], body=NOT_REQUIRED)

    # --- extra guards -----------------------------------------------------
    def test_updated_without_any_doc_fails(self):
        self.assertFail(["some_new_file.xyz"], needle="no documentation")

    def test_unknown_file_alone_is_not_a_group_failure(self):
        # Unknown paths do not FAIL for being unknown; only the
        # docs_sync field rules apply.
        result = check(["some_new_file.xyz", "README.md"])
        self.assertTrue(result.ok, msg=result.errors)
        self.assertEqual(result.groups, [])

    def test_multiple_groups_all_must_be_satisfied(self):
        self.assertFail(
            ["scripts/main.gd", "assets/hero.png", "README.md"],
            needle="character_asset",
        )
        self.assertPass(
            ["scripts/main.gd", "assets/hero.png", "README.md", "ROSTER.md"]
        )

    def test_docs_screenshot_is_not_a_game_asset(self):
        self.assertPass(["docs/screenshot.png", "docs/BALANCE.md"])


class CliTest(unittest.TestCase):
    def run_cli(self, files, body):
        with tempfile.TemporaryDirectory() as tmp:
            changed = os.path.join(tmp, "changed.txt")
            body_file = os.path.join(tmp, "body.md")
            with open(changed, "w", encoding="utf-8") as fh:
                fh.write("\n".join(files) + "\n")
            with open(body_file, "w", encoding="utf-8") as fh:
                fh.write(body)
            proc = subprocess.run(
                [sys.executable,
                 os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "check_docs_sync.py"),
                 "--changed-files-file", changed,
                 "--pr-body-file", body_file],
                capture_output=True, text=True, timeout=30,
            )
        return proc

    def test_cli_pass_exit_0(self):
        proc = self.run_cli(["scripts/main.gd", "README.md"], UPDATED)
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertIn("PASS", proc.stdout)

    def test_cli_fail_exit_1_with_group_and_missing_doc(self):
        proc = self.run_cli(["scripts/main.gd"], UPDATED)
        self.assertEqual(proc.returncode, 1, msg=proc.stdout + proc.stderr)
        self.assertIn("gameplay", proc.stdout)
        self.assertIn("docs/BALANCE.md", proc.stdout)




class ContractMappingSourceTest(unittest.TestCase):
    """Stage 1 (Issue #101): mapping comes from docs/agents/contract.json."""

    REPO_ROOT = os.path.normpath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
    )
    CONTRACT = os.path.join(REPO_ROOT, "docs", "agents", "contract.json")

    def test_contract_mapping_matches_fallback_no_drift(self):
        import json
        with open(self.CONTRACT, encoding="utf-8") as fh:
            contract = json.load(fh)
        config = gate.config_from_contract(contract)
        self.assertEqual(config["rules"], gate.RULES)
        self.assertEqual(config["doc_patterns"], gate.DOC_PATTERNS)
        self.assertEqual(config["min_reason_chars"], gate.MIN_REASON_CHARS)
        self.assertEqual(config["min_reason_words"], gate.MIN_REASON_WORDS)

    def test_evaluate_reports_contract_as_mapping_source(self):
        result = gate.evaluate(["scripts/main.gd", "README.md"], UPDATED)
        self.assertTrue(result.ok, msg=result.errors)
        self.assertTrue(
            result.mapping_source.startswith("contract:"),
            msg=result.mapping_source,
        )

    def test_custom_contract_mapping_is_used(self):
        # A contract whose gameplay group requires ROSTER.md instead of
        # README.md proves evaluate() reads the contract, not the table.
        import json
        with open(self.CONTRACT, encoding="utf-8") as fh:
            contract = json.load(fh)
        for rule in contract["docs_sync"]["rules"]:
            if rule["name"] == "gameplay":
                rule["doc_requirements"] = [["ROSTER.md"]]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "contract.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(contract, fh)
            fail = gate.evaluate(
                ["scripts/main.gd", "README.md"], UPDATED,
                contract_path=path,
            )
            ok = gate.evaluate(
                ["scripts/main.gd", "ROSTER.md"], UPDATED,
                contract_path=path,
            )
        self.assertFalse(fail.ok)
        self.assertTrue(any("ROSTER.md" in e for e in fail.errors),
                        msg=fail.errors)
        self.assertTrue(ok.ok, msg=ok.errors)

    def test_malformed_contract_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "contract.json")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("{not json")
            result = gate.evaluate(
                ["README.md"], UPDATED, contract_path=path)
        self.assertFalse(result.ok)
        self.assertTrue(
            any("failing closed" in e for e in result.errors),
            msg=result.errors,
        )

    def test_missing_explicit_contract_fails_closed(self):
        result = gate.evaluate(
            ["README.md"], UPDATED,
            contract_path="/nonexistent/contract.json",
        )
        self.assertFalse(result.ok)

    def test_no_contract_fallback_still_passes_old_cases(self):
        result = gate.evaluate(
            ["scripts/main.gd"], UPDATED, use_contract=False)
        self.assertFalse(result.ok)
        result = gate.evaluate(
            ["scripts/main.gd", "README.md"], UPDATED, use_contract=False)
        self.assertTrue(result.ok, msg=result.errors)
        self.assertIn("fallback", result.mapping_source)

if __name__ == "__main__":
    unittest.main(verbosity=2)
