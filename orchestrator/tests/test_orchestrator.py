import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import orchestrator as orch


class OrchestratorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = orch.connect(str(Path(self.tmp.name) / "state.db"))
        orch.register_agent(self.conn, "dev-1", "dev")
        orch.register_agent(self.conn, "dev-2", "dev")
        orch.add_task(self.conn, "issue-1", "Fix Android export", url="https://example/1")
        orch.add_task(self.conn, "issue-2", "Character select", priority=5)
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_claim_priority_and_no_double_claim(self):
        self.assertEqual(orch.claim(self.conn, "dev-1"), "issue-2")  # higher priority first
        with self.assertRaises(orch.OrchestratorError):
            orch.claim(self.conn, "dev-2", "issue-2")
        self.assertEqual(orch.claim(self.conn, "dev-2", "issue-1"), "issue-1")

    def test_heartbeat_extends_and_wrong_agent_rejected(self):
        orch.claim(self.conn, "dev-1", "issue-1", lease_seconds=60)
        before = self.conn.execute("SELECT expires_at FROM leases WHERE task_id='issue-1'").fetchone()[0]
        orch.heartbeat(self.conn, "dev-1", "issue-1", lease_seconds=3600)
        after = self.conn.execute("SELECT expires_at FROM leases WHERE task_id='issue-1'").fetchone()[0]
        self.assertGreater(after, before)
        with self.assertRaises(orch.OrchestratorError):
            orch.heartbeat(self.conn, "dev-2", "issue-1")

    def test_expired_lease_requeues_and_drops_locks(self):
        orch.claim(self.conn, "dev-1", "issue-1", lease_seconds=1)
        orch.lock_files(self.conn, "dev-1", "issue-1", ["scripts/main.gd"])
        expired = orch.expire_leases(self.conn, at=time.time() + 10)
        self.assertEqual(expired, ["issue-1"])
        status = self.conn.execute("SELECT status FROM tasks WHERE id='issue-1'").fetchone()[0]
        self.assertEqual(status, "queued")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM file_locks").fetchone()[0], 0)
        self.assertEqual(orch.claim(self.conn, "dev-2", "issue-1"), "issue-1")

    def test_file_lock_conflict(self):
        orch.claim(self.conn, "dev-1", "issue-1")
        orch.claim(self.conn, "dev-2", "issue-2")
        orch.lock_files(self.conn, "dev-1", "issue-1", ["project.godot"])
        with self.assertRaises(orch.OrchestratorError):
            orch.lock_files(self.conn, "dev-2", "issue-2", ["project.godot"])
        orch.lock_files(self.conn, "dev-2", "issue-2", ["scripts/main.gd"])  # different file ok

    def test_quota_soft_threshold_blocks_claim(self):
        orch.set_quota(self.conn, "dev-1", 10)
        with self.assertRaises(orch.OrchestratorError):
            orch.claim(self.conn, "dev-1", "issue-1")

    def test_handoff_writes_files_requeues_and_cooldown(self):
        orch.claim(self.conn, "dev-1", "issue-1")
        orch.lock_files(self.conn, "dev-1", "issue-1", ["export_presets.cfg"])
        out = orch.create_handoff(
            self.conn, "dev-1", "issue-1", "quota", self.tmp.name,
            done="SDK configured", next_step="sign APK", branch="fix/android", commit="abc123",
        )
        data = json.loads((Path(out) / "HANDOFF.json").read_text(encoding="utf-8"))
        self.assertEqual(data["reason"], "quota")
        self.assertEqual(data["locked_files"], ["export_presets.cfg"])
        self.assertIn("sign APK", (Path(out) / "HANDOFF.md").read_text(encoding="utf-8"))
        self.assertEqual(
            self.conn.execute("SELECT status FROM tasks WHERE id='issue-1'").fetchone()[0], "queued")
        self.assertEqual(
            self.conn.execute("SELECT status FROM agents WHERE name='dev-1'").fetchone()[0], "cooldown")
        self.assertEqual(orch.claim(self.conn, "dev-2", "issue-1"), "issue-1")  # next agent takes over

    def test_finish_done_releases_locks(self):
        orch.claim(self.conn, "dev-1", "issue-1")
        orch.lock_files(self.conn, "dev-1", "issue-1", ["scripts/main.gd"])
        orch.finish(self.conn, "dev-1", "issue-1", "done")
        report = orch.status_report(self.conn)
        self.assertEqual(report["file_locks"], [])
        self.assertEqual(report["leases"], [])

    def test_sync_issues_skips_pull_requests(self):
        issues = [
            {"number": 7, "title": "New bug", "html_url": "https://example/7"},
            {"number": 8, "title": "A PR", "html_url": "https://example/8", "pull_request": {}},
        ]
        self.assertEqual(orch.sync_github_issues(self.conn, "o", "r", issues=issues), 1)
        row = self.conn.execute("SELECT title FROM tasks WHERE id='issue-7'").fetchone()
        self.assertEqual(row[0], "New bug")


if __name__ == "__main__":
    unittest.main()
