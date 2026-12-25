"""Tests for the agent-helper lifecycle gate adapter (Issue #141)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lifecycle_gate  # noqa: E402


class TestLifecycleGateAdapter(unittest.TestCase):
    def test_claim_missing_fields_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            lifecycle_gate.validate_payload_fields("claim", {})
        self.assertIn("target_files", str(ctx.exception))
        self.assertIn("ttl_deadline", str(ctx.exception))

    def test_claim_complete_passes_empty_target_files_valid(self):
        self.assertTrue(lifecycle_gate.validate_payload_fields("claim", {
            "target_files": [],  # QA/read-only precedent PR #108
            "ttl_deadline": "2026-12-25T20:30:00+07:00",
            "current_step": "verdict",
            "next_checkpoint_at": "2026-12-25T18:30:00+07:00"}))

    def test_done_and_comment_rejection(self):
        with self.assertRaises(ValueError):
            lifecycle_gate.validate_payload_fields(
                "done", {"duplicate_attempts": 0})
        with self.assertRaises(ValueError):
            lifecycle_gate.validate_comment_text(
                "[Dev-Platform] ACK + CLAIM one line\n")


if __name__ == "__main__":
    unittest.main()
