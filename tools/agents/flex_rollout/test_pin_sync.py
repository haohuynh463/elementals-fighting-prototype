#!/usr/bin/env python3
"""Fault-injection tests for pin_sync (fixture only, zero repo writes)."""

import copy
import hashlib
import json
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


def build(root: Path, ready=False):
    (root / "docs/agents/prompts").mkdir(parents=True, exist_ok=True)
    (root / "tools/agents/emergency_sentinel").mkdir(parents=True, exist_ok=True)
    flex = FLEX
    if ready:
        flex = flex.replace("draft-pending-registry-pin", "v1.0.0")
        flex = flex.replace("pending-platform-pin", "1.3.0")
    (root / pin_sync.FLEX_PROMPT_PATH).write_text(flex)
    (root / "docs/agents/canonical-helper.md").write_text("# helper\n")
    (root / "docs/agents/emergency-sentinel.md").write_text("# sentinel\n")
    (root / pin_sync.CONTRACT_PATH).write_text('{"roles": {}}\n')
    sentinel_path = "tools/agents/emergency_sentinel/sentinel.py"
    (root / sentinel_path).write_text(SENTINEL)
    manifest = {"version": "emergency-sentinel-v1", "files": [{
        "repo_path": sentinel_path,
        "sha256": hashlib.sha256(SENTINEL.encode()).hexdigest(),
        "bytes": len(SENTINEL.encode()),
    }]}
    (root / pin_sync.MANIFEST_PATH).write_text(json.dumps(manifest))
    registry = {
        "registry_version": "1.3.0", "helper_version": "1.2.0",
        "contract_version": "1.3.0",
        "contract_hash": "sha256:" + "0" * 64,
        "roles": {"flex_worker": {
            "name": "Flex",
            "prompt_version": "v1.0.0" if ready
            else "draft-pending-registry-pin",
            "prompt_file": pin_sync.FLEX_PROMPT_PATH,
            "prompt_hash": pin_sync.prompt_hash(flex.encode()),
            "pin_status": "pinned" if ready
            else "pinned_exact_bytes_pending_rollout_metadata",
            "bootstrap": "pin",
        }},
        "rollout_pin": {
            "status": "rolled-out" if ready else "not-rolled-out",
            "registry_version": "1.3.0", "helper_version": "1.2.0",
            "contract_hash": "sha256:" + "0" * 64,
            "approved_commit": "a" * 40 if ready else None,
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

    def test_pending_inventory_consistent_but_not_ready(self):
        state = pin_sync.check(self.root)
        self.assertFalse(state["sync_ready"])
        self.assertTrue(any("pending" in p for p in state["pending"]))
        self.assertEqual(len(state["inventory"]), 6)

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
        plan = pin_sync.plan_sync(state, dict(ASSIGNMENT))
        self.assertEqual(plan["decision"], "accept")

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

    def test_wrong_type_and_extra_flex_key_rejected(self):
        registry = json.loads(
            (self.root / pin_sync.REGISTRY_PATH).read_text())
        for mutate in (
                lambda r: r["roles"]["flex_worker"].update(extra=1),
                lambda r: r["roles"]["flex_worker"].update(prompt_hash=7),
                lambda r: r.update(rollout_pin=[]),
                lambda r: r["rollout_pin"].update(approved_commit="xyz"),
        ):
            bad = copy.deepcopy(registry)
            mutate(bad)
            (self.root / pin_sync.REGISTRY_PATH).write_text(json.dumps(bad))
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


if __name__ == "__main__":
    unittest.main()
