#!/usr/bin/env python3
"""Fault-injection tests for pin_sync (fixture only, zero repo writes).

Covers the 7 fail-open groups from QA FAIL PR #301 exact-head
75c5b18a (comment 8121766383): extra keys, pin mismatch, contract
loader, Flex identity, dangerous plan_sync targets, malformed state,
and symlink/resolved-path escape.
"""

import copy
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pin_sync  # noqa: E402

FLEX = """# Flex
- role_id: flex_worker
- Token: `f`; bell branch: `agent-events-flex`;
  Sentinel: `--role flex`; hook: `elementals-flex-signal`.
{"prompt_version": "draft-pending-registry-pin",
 "contract_version": "pending-platform-pin"}
"""
SENTINEL = "# sentinel fixture\n"
OTHER_SHA = "sha256:" + "1" * 64


def contract_obj():
    contract = {"schema_version": "1.0.0", "contract_version": "1.3.0",
                "roles": {}}
    contract["contract_hash"] = pin_sync.contract_canonical_hash(contract)
    return contract


def build(root: Path, ready=False):
    (root / "docs/agents/prompts").mkdir(parents=True, exist_ok=True)
    (root / "tools/agents/emergency_sentinel").mkdir(parents=True,
                                                     exist_ok=True)
    flex = FLEX
    if ready:
        flex = flex.replace("draft-pending-registry-pin", "v1.0.0")
        flex = flex.replace("pending-platform-pin", "1.3.0")
    (root / pin_sync.FLEX_PROMPT_PATH).write_text(flex)
    (root / "docs/agents/canonical-helper.md").write_text("# helper\n")
    (root / "docs/agents/emergency-sentinel.md").write_text("# sentinel\n")
    contract = contract_obj()
    (root / pin_sync.CONTRACT_PATH).write_text(json.dumps(contract))
    sentinel_path = "tools/agents/emergency_sentinel/sentinel.py"
    (root / sentinel_path).write_text(SENTINEL)
    manifest = {"version": "emergency-sentinel-v1",
                "install_path": "~/.elementals-sentinel/sentinel.py",
                "files": [{
                    "repo_path": sentinel_path,
                    "sha256": hashlib.sha256(
                        SENTINEL.encode()).hexdigest(),
                    "bytes": len(SENTINEL.encode()),
                }]}
    (root / pin_sync.MANIFEST_PATH).write_text(json.dumps(manifest))
    prompt_version = "v1.0.0" if ready else "draft-pending-registry-pin"
    prompt_hash = pin_sync.prompt_hash(flex.encode())
    registry = {
        "schema_version": "1.0.0", "registry_version": "1.3.0",
        "helper_version": "1.2.0", "contract_version": "1.3.0",
        "contract_hash": contract["contract_hash"],
        "hash_algorithm": "sha256 of exact bytes, CRLF/CR -> LF",
        "roles": {"flex_worker": {
            "name": "Flex",
            "prompt_version": prompt_version,
            "prompt_file": pin_sync.FLEX_PROMPT_PATH,
            "prompt_hash": prompt_hash,
            "pin_status": "pinned" if ready
            else "pinned_exact_bytes_pending_rollout_metadata",
            "bootstrap": (
                f"Flex pin: prompt_version={prompt_version} "
                f"prompt_hash={prompt_hash} "
                f"contract_hash={contract['contract_hash']} "
                "helper_version=1.2.0"),
        }},
        "changelog": [{"version": "1.3.0", "date": "2026-12-27",
                       "issue": 259, "summary": "fixture"}],
        "rollback": "keep previous rollout_pin",
        "rollout_pin": {
            "status": "rolled-out" if ready else "not-rolled-out",
            "registry_version": "1.3.0", "helper_version": "1.2.0",
            "contract_hash": contract["contract_hash"],
            "approved_commit": "a" * 40 if ready else None,
            "note": "fixture rollout pin",
        },
    }
    (root / pin_sync.REGISTRY_PATH).write_text(json.dumps(registry))
    return registry


def snapshot(root: Path):
    return {str(p.relative_to(root)): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


ASSIGNMENT = {
    "role_id": "flex_worker", "token": "f",
    "bell_branch": "agent-events-flex", "fence": 1,
    "target_files": ["docs/example.md"], "event_id": "flex-canary-1",
    "approved_commit": "a" * 40,
}


class PinSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        build(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def rewrite_registry(self, mutate, ready=True):
        registry = build(self.root, ready=ready)
        mutate(registry)
        (self.root / pin_sync.REGISTRY_PATH).write_text(
            json.dumps(registry))
        return registry

    def rewrite_manifest(self, mutate):
        path = self.root / pin_sync.MANIFEST_PATH
        manifest = json.loads(path.read_text())
        mutate(manifest)
        path.write_text(json.dumps(manifest))

    # --- baseline -----------------------------------------------------
    def test_pending_inventory_consistent_but_not_ready(self):
        state = pin_sync.check(self.root)
        self.assertFalse(state["sync_ready"])
        self.assertTrue(any("pending" in p for p in state["pending"]))
        self.assertEqual(len(state["inventory"]), 6)

    def test_pending_list_deduped_preserving_order(self):
        # Registry and flex prompt both report the pending
        # prompt_version; check() must list each blocker once.
        state = pin_sync.check(self.root)
        self.assertEqual(len(state["pending"]),
                         len(set(state["pending"])))
        self.assertEqual(
            state["pending"].count(
                "prompt_version=draft-pending-registry-pin"), 1)
        self.assertIn("contract_version=pending-platform-pin",
                      state["pending"])

    def test_manifest_stale_bytes_or_sha_rejected(self):
        # Regression: manifest README bytes stale vs exact bytes
        # (16858 != 16114, BLOCKED 8126652599) must fail closed,
        # never report sync_ready from a stale manifest.
        for mutate in (
                lambda m: m["files"][0].update(
                    bytes=m["files"][0]["bytes"] + 744),
                lambda m: m["files"][0].update(sha256="0" * 64)):
            build(self.root, ready=True)
            self.rewrite_manifest(mutate)
            with self.assertRaises(pin_sync.PinError):
                pin_sync.check(self.root)

    def test_pending_plan_rejected_zero_write(self):
        before = snapshot(self.root)
        plan = pin_sync.plan_sync(pin_sync.check(self.root),
                                  dict(ASSIGNMENT))
        self.assertEqual(plan["decision"], "reject")
        self.assertEqual(plan["writes"], 0)
        self.assertEqual(snapshot(self.root), before)

    def test_ready_plan_accepted(self):
        build(self.root, ready=True)
        state = pin_sync.check(self.root)
        self.assertTrue(state["sync_ready"], state["pending"])
        plan = pin_sync.plan_sync(state, dict(ASSIGNMENT),
                                  root=self.root)
        self.assertEqual(plan["decision"], "accept")

    def test_step1_pinned_but_not_rolled_out_still_fail_closed(self):
        # Step1 exact-pin (Issue #259): flex v3.1.0/contract 1.3.0,
        # pin_status=pinned, rollout registry/helper/contract match,
        # but status=not-rolled-out + approved_commit=null until
        # step2 records the step1 merge SHA. Exactly those two
        # blockers remain; sync/canary plan still rejects.
        registry = build(self.root, ready=True)
        flex_path = self.root / pin_sync.FLEX_PROMPT_PATH
        flex = flex_path.read_text().replace("v1.0.0", "v3.1.0")
        flex_path.write_text(flex)
        prompt_hash = pin_sync.prompt_hash(flex.encode())
        flex_role = registry["roles"]["flex_worker"]
        flex_role["prompt_version"] = "v3.1.0"
        flex_role["prompt_hash"] = prompt_hash
        flex_role["pin_status"] = "pinned"
        flex_role["bootstrap"] = (
            f"Flex pin: prompt_version=v3.1.0 "
            f"prompt_hash={prompt_hash} "
            f"contract_hash={registry['contract_hash']} "
            "helper_version=1.2.0")
        registry["rollout_pin"]["status"] = "not-rolled-out"
        registry["rollout_pin"]["registry_version"] = "1.3.0"
        registry["rollout_pin"]["approved_commit"] = None
        (self.root / pin_sync.REGISTRY_PATH).write_text(
            json.dumps(registry))
        state = pin_sync.check(self.root)
        self.assertEqual(state["flex_prompt_version"], "v3.1.0")
        self.assertEqual(state["flex_pin_status"], "pinned")
        self.assertFalse(state["sync_ready"])
        self.assertEqual(state["pending"], [
            "rollout_pin.status=not-rolled-out",
            "rollout_pin.approved_commit=null",
        ])
        before = snapshot(self.root)
        plan = pin_sync.plan_sync(state, dict(ASSIGNMENT),
                                  root=self.root)
        self.assertEqual(plan["decision"], "reject")
        self.assertEqual(plan["reason"], "pin-pending")
        self.assertEqual(plan["writes"], 0)
        self.assertEqual(snapshot(self.root), before)

    def test_step2_rolled_out_approved_commit_ready(self):
        # Step2 (Issue #259): step1 PR #308 QA PASS exact-head
        # 60dda72, Lead merged main cf08a3e...; recording
        # status=rolled-out + approved_commit=<step1 merge SHA>
        # clears exactly the two step1 blockers. Gate is ready
        # (--require-ready exit 0) and plan_sync accepts only an
        # assignment naming that approved_commit; sync/canary
        # themselves still wait for QA PASS + Lead merge of the
        # step2 PR (process gate, not this fixture).
        approved = "cf08a3ec146cc51f2075add8886bcf109c58b15d"
        registry = build(self.root, ready=True)
        flex_path = self.root / pin_sync.FLEX_PROMPT_PATH
        flex = flex_path.read_text().replace("v1.0.0", "v3.1.0")
        flex_path.write_text(flex)
        prompt_hash = pin_sync.prompt_hash(flex.encode())
        flex_role = registry["roles"]["flex_worker"]
        flex_role["prompt_version"] = "v3.1.0"
        flex_role["prompt_hash"] = prompt_hash
        flex_role["pin_status"] = "pinned"
        flex_role["bootstrap"] = (
            f"Flex pin: prompt_version=v3.1.0 "
            f"prompt_hash={prompt_hash} "
            f"contract_hash={registry['contract_hash']} "
            "helper_version=1.2.0")
        registry["rollout_pin"]["status"] = "rolled-out"
        registry["rollout_pin"]["registry_version"] = "1.3.0"
        registry["rollout_pin"]["approved_commit"] = approved
        (self.root / pin_sync.REGISTRY_PATH).write_text(
            json.dumps(registry))
        state = pin_sync.check(self.root)
        self.assertEqual(state["pending"], [])
        self.assertTrue(state["sync_ready"])
        self.assertEqual(
            pin_sync.main(["--root", str(self.root),
                           "--require-ready"]), 0)
        plan = pin_sync.plan_sync(
            state, dict(ASSIGNMENT, approved_commit=approved),
            root=self.root)
        self.assertEqual(plan["decision"], "accept")
        self.assertEqual(plan["writes"], 0)

    def test_ready_wrong_approved_commit_rejected(self):
        build(self.root, ready=True)
        bad = dict(ASSIGNMENT, approved_commit="b" * 40)
        plan = pin_sync.plan_sync(pin_sync.check(self.root), bad)
        self.assertEqual(plan["reason"], "approved-commit-mismatch")

    def test_assignment_fault_injection(self):
        state = pin_sync.check(self.root)
        cases = [
            dict(ASSIGNMENT, role_id="dev_platform"),
            dict(ASSIGNMENT, token="t"),
            dict(ASSIGNMENT, bell_branch="agent-events-platform"),
            dict(ASSIGNMENT, fence=0),
            dict(ASSIGNMENT, fence=True),
            dict(ASSIGNMENT, fence="1"),
            dict(ASSIGNMENT, target_files=[]),
            dict(ASSIGNMENT, target_files=["a.md", "a.md"]),
            dict(ASSIGNMENT, target_files="a.md"),
            dict(ASSIGNMENT, event_id=""),
            dict(ASSIGNMENT, approved_commit="abc"),
            dict(ASSIGNMENT, extra="x"),
            {k: v for k, v in ASSIGNMENT.items() if k != "fence"},
        ]
        for case in cases:
            with self.assertRaises(pin_sync.PinError, msg=str(case)):
                pin_sync.plan_sync(state, case)

    def test_prompt_hash_mismatch_rejected(self):
        path = self.root / pin_sync.FLEX_PROMPT_PATH
        path.write_text(path.read_text() + "drift\n")
        with self.assertRaises(pin_sync.PinError):
            pin_sync.check(self.root)

    def test_manifest_checksum_mismatch_rejected(self):
        path = self.root / "tools/agents/emergency_sentinel/sentinel.py"
        path.write_text("# tampered same-ish\n")
        with self.assertRaises(pin_sync.PinError):
            pin_sync.check(self.root)

    def test_duplicate_json_key_rejected(self):
        (self.root / pin_sync.REGISTRY_PATH).write_text(
            '{"registry_version": "1.3.0", "registry_version": "1.3.0"}')
        with self.assertRaises(pin_sync.PinError):
            pin_sync.check(self.root)

    def test_missing_canonical_file_rejected(self):
        (self.root / "docs/agents/canonical-helper.md").unlink()
        with self.assertRaises(pin_sync.PinError):
            pin_sync.check(self.root)

    def test_cli_require_ready_exit_3_and_dry_run_zero_write(self):
        before = snapshot(self.root)
        self.assertEqual(
            pin_sync.main(["--root", str(self.root), "--dry-run"]), 0)
        self.assertEqual(
            pin_sync.main(["--root", str(self.root), "--require-ready"]), 3)
        self.assertEqual(snapshot(self.root), before)

    # --- QA group 1: extra keys ---------------------------------------
    def test_extra_keys_rejected(self):
        for mutate in (
                lambda r: r.update(extra=1),
                lambda r: r["rollout_pin"].update(extra=1),
                lambda r: r["roles"]["flex_worker"].update(extra=1),
                lambda r: r.pop("rollback"),
                lambda r: r["rollout_pin"].pop("note"),
        ):
            self.rewrite_registry(mutate)
            with self.assertRaises(pin_sync.PinError):
                pin_sync.check(self.root)
        build(self.root, ready=True)
        self.rewrite_manifest(lambda m: m.update(extra=1))
        with self.assertRaises(pin_sync.PinError):
            pin_sync.check(self.root)

    # --- QA group 2: pin mismatch stays pending / rejected ------------
    def test_rollout_pin_mismatch_not_ready(self):
        for mutate in (
                lambda r: r["rollout_pin"].update(helper_version="9.9.9"),
                lambda r: r["rollout_pin"].update(
                    contract_hash=OTHER_SHA),
                lambda r: r["rollout_pin"].update(
                    registry_version="9.9.9"),
        ):
            self.rewrite_registry(mutate)
            state = pin_sync.check(self.root)
            self.assertFalse(state["sync_ready"], state["pending"])
            plan = pin_sync.plan_sync(state, dict(ASSIGNMENT))
            self.assertEqual(plan["decision"], "reject")

    def test_registry_contract_hash_mismatch_rejected(self):
        def mutate(r):
            r["contract_hash"] = OTHER_SHA
            flex = r["roles"]["flex_worker"]
            flex["bootstrap"] = flex["bootstrap"].replace(
                contract_obj()["contract_hash"], OTHER_SHA)
            r["rollout_pin"]["contract_hash"] = OTHER_SHA
        self.rewrite_registry(mutate)
        with self.assertRaises(pin_sync.PinError):
            pin_sync.check(self.root)

    def test_contract_tamper_without_rehash_rejected(self):
        build(self.root, ready=True)
        contract = contract_obj()
        contract["roles"] = {"tampered": True}
        (self.root / pin_sync.CONTRACT_PATH).write_text(
            json.dumps(contract))
        with self.assertRaises(pin_sync.PinError):
            pin_sync.check(self.root)

    # --- QA group 3: contract loader fail-open -------------------------
    def test_contract_must_be_object_no_nonstandard_constants(self):
        build(self.root, ready=True)
        for raw in ("[]", "123", '"x"', '{"x": NaN}',
                    '{"x": Infinity}', '{"x": -Infinity}',
                    '{"x": 1e999}'):
            (self.root / pin_sync.CONTRACT_PATH).write_text(raw)
            with self.assertRaises(pin_sync.PinError, msg=raw):
                pin_sync.check(self.root)

    # --- QA group 4: Flex identity locked ------------------------------
    def test_flex_identity_locked(self):
        for mutate in (
                lambda r: r["roles"]["flex_worker"].update(
                    name="NotFlex"),
                lambda r: r["roles"]["flex_worker"].update(
                    prompt_version="banana"),
                lambda r: r["roles"]["flex_worker"].update(
                    pin_status="banana-ready"),
                lambda r: r["roles"]["flex_worker"].update(
                    bootstrap="banana"),
        ):
            self.rewrite_registry(mutate)
            with self.assertRaises(pin_sync.PinError):
                pin_sync.check(self.root)

    def test_flex_prompt_version_mismatch_prompt_file_rejected(self):
        def mutate(r):
            flex = r["roles"]["flex_worker"]
            flex["prompt_version"] = "v1.0.1"
            flex["bootstrap"] = flex["bootstrap"].replace(
                "prompt_version=v1.0.0", "prompt_version=v1.0.1")
        self.rewrite_registry(mutate)
        with self.assertRaises(pin_sync.PinError):
            pin_sync.check(self.root)

    # --- QA group 5: dangerous plan_sync targets -----------------------
    def test_dangerous_targets_rejected(self):
        build(self.root, ready=True)
        state = pin_sync.check(self.root)
        self.assertTrue(state["sync_ready"])
        for target in ("../outside.md", "/etc/passwd",
                       "docs/../../outside.md", "..\\outside.md",
                       ".", "~/x.md", "C:/outside.md", "C:outside.md",
                       "//server/share.md", "docs/./x.md", "docs//x.md",
                       "docs/x.md/", " docs/x.md", ""):
            case = dict(ASSIGNMENT, target_files=[target])
            with self.assertRaises(pin_sync.PinError, msg=target):
                pin_sync.plan_sync(state, case, root=self.root)

    def test_target_symlink_or_resolved_outside_rejected(self):
        build(self.root, ready=True)
        state = pin_sync.check(self.root)
        outside = Path(self.tmp.name).parent / "outside-target.md"
        outside.write_text("outside\n")
        link = self.root / "docs/link.md"
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlink unsupported")
        case = dict(ASSIGNMENT, target_files=["docs/link.md"])
        with self.assertRaises(pin_sync.PinError):
            pin_sync.plan_sync(state, case, root=self.root)

    # --- QA group 6: malformed state raises PinError -------------------
    def test_malformed_state_raises_pinerror(self):
        states = [
            [],
            "ready",
            {"sync_ready": True, "pending": []},
            {"sync_ready": True, "pending": [], "rollout_pin": []},
            {"sync_ready": "yes", "pending": [],
             "rollout_pin": {"approved_commit": "a" * 40}},
            {"sync_ready": True, "pending": ["x"],
             "rollout_pin": {"approved_commit": "a" * 40}},
            {"sync_ready": True, "pending": [],
             "rollout_pin": {"approved_commit": None}},
            {"sync_ready": True, "pending": [],
             "rollout_pin": {}},
            {"sync_ready": False, "pending": "x",
             "rollout_pin": {"approved_commit": None}},
        ]
        for state in states:
            with self.assertRaises(pin_sync.PinError, msg=str(state)):
                pin_sync.plan_sync(state, dict(ASSIGNMENT))

    # --- QA group 7: symlink / resolved path outside root --------------
    def test_manifest_symlink_outside_root_rejected(self):
        build(self.root, ready=True)
        outside = Path(self.tmp.name).parent / "outside-sentinel.py"
        outside.write_text(SENTINEL)
        target = (self.root
                  / "tools/agents/emergency_sentinel/sentinel.py")
        target.unlink()
        try:
            os.symlink(outside, target)
        except (OSError, NotImplementedError):
            self.skipTest("symlink unsupported")
        with self.assertRaises(pin_sync.PinError):
            pin_sync.check(self.root)

    def test_canonical_symlink_outside_root_rejected(self):
        build(self.root, ready=True)
        outside = Path(self.tmp.name).parent / "outside-helper.md"
        outside.write_text("# helper\n")
        target = self.root / "docs/agents/canonical-helper.md"
        target.unlink()
        try:
            os.symlink(outside, target)
        except (OSError, NotImplementedError):
            self.skipTest("symlink unsupported")
        with self.assertRaises(pin_sync.PinError):
            pin_sync.check(self.root)

    def test_manifest_path_escape_rejected(self):
        build(self.root, ready=True)
        for repo_path in ("../outside.py", "/etc/passwd",
                          "..\\outside.py"):
            def mutate(m, repo_path=repo_path):
                m["files"][0]["repo_path"] = repo_path
            build(self.root, ready=True)
            self.rewrite_manifest(mutate)
            with self.assertRaises(pin_sync.PinError, msg=repo_path):
                pin_sync.check(self.root)


if __name__ == "__main__":
    unittest.main()
