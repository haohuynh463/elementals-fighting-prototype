"""Fault-injection tests for the lifecycle wiring gate (Issue #141)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lifecycle  # noqa: E402
import trace_gate  # noqa: E402

HERE = Path(__file__).resolve().parent
CLAIM_FIELDS = {"target_files": ["tools/agent_observability/**"],
                "ttl_deadline": "2026-12-25T20:30:00+07:00",
                "current_step": "wiring",
                "next_checkpoint_at": "2026-12-25T18:30:00+07:00"}
HEARTBEAT_FIELDS = {"progress": "gate coded", "target_files": ["x.py"],
                    "current_step": "test", "evidence": "unittest",
                    "next_step": "pr",
                    "next_checkpoint_at": "2026-12-25T18:30:00+07:00",
                    "blocker": "none"}
T0 = "2026-12-25T17:24:28+07:00"


def ev(stage, at, fields=None, event_id="evt-1", ingested_at=None):
    return lifecycle.TraceEvent(stage=stage, at=at, event_id=event_id,
                                fields=fields or {}, ingested_at=ingested_at)


class TestCheckComment(unittest.TestCase):
    def test_one_line_claim_rejected_with_missing_fields(self):
        # Regression: CLAIM 8063497569, 25/12/2026 17:27:54+07.
        body = ("[Dev-Platform] ACK + CLAIM lifecycle wiring sync #141 — "
                "event_id platform-lifecycle-wiring-sync-20261225-1725, "
                "wake 17:27:45+07 seq952. Checkpoint 18:30, DONE 20:30.")
        stage, missing = trace_gate.validate_comment(body)
        self.assertEqual(stage, "claim")
        self.assertEqual(set(missing), {"target_files", "ttl_deadline",
                                        "current_step", "next_checkpoint_at"})

    def test_structured_claim_and_heartbeat_pass(self):
        body = ("[Dev-Platform] CLAIM — Issue #141\n"
                "target_files: [tools/agent_observability/**]\n"
                "ttl_deadline: 2026-12-25T20:30:00+07:00\n"
                "current_step: wiring\n"
                "next_checkpoint_at: 2026-12-25T18:30:00+07:00\n")
        self.assertEqual(trace_gate.validate_comment(body), ("claim", []))
        body = ("[Dev-Platform] HEARTBEAT — Issue #141\n"
                "progress: gate coded\ntarget_files: [x.py]\n"
                "current_step: test\nevidence: unittest\nnext_step: pr\n"
                "next_checkpoint_at: 2026-12-25T18:30:00+07:00\n"
                "blocker: none\n")
        self.assertEqual(trace_gate.validate_comment(body), ("heartbeat", []))

    def test_whitespace_only_field_is_missing(self):
        stage, missing = trace_gate.validate_comment(
            "[X] CLAIM\ntarget_files: [a]\nttl_deadline:  \n"
            "current_step: s\nnext_checkpoint_at: 2026-12-25T18:30:00+07:00\n")
        self.assertIn("ttl_deadline", missing)


class TestEmit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.trace = str(Path(self.tmp.name) / "trace.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_fields_refused_before_write(self):
        with self.assertRaises(trace_gate.GateRejected):
            trace_gate.emit_event(self.trace, ev("claim", T0, {}))
        self.assertFalse(Path(self.trace).exists())

    def test_duplicate_claim_refused(self):
        trace_gate.emit_event(self.trace, ev("assign", T0))
        trace_gate.emit_event(self.trace, ev("claim", T0, CLAIM_FIELDS))
        with self.assertRaises(trace_gate.GateRejected):
            trace_gate.emit_event(self.trace, ev("claim", T0, CLAIM_FIELDS))

    def test_end_without_terminal_generates_incident(self):
        trace_gate.emit_event(self.trace, ev("assign", T0))
        trace_gate.emit_event(self.trace, ev("claim", T0, CLAIM_FIELDS))
        _, incident = trace_gate.emit_event(
            self.trace, ev("end", "2026-12-25T17:40:00+07:00",
                           {"end_reason": "run_finished"}))
        self.assertIsNotNone(incident)
        self.assertEqual(incident["classification"], "ended_without_terminal")
        self.assertEqual(incident["faulty_segment"], "end")


class TestCheckEventsFaultInjection(unittest.TestCase):
    def classify(self, events, now):
        return trace_gate.check_events(events, now=now, event_id="evt-1")

    def test_dead_claim_stalled_after_claim(self):
        events = [ev("assign", T0), ev("signal", T0),
                  ev("claim", "2026-12-25T17:27:54+07:00", CLAIM_FIELDS)]
        cls, incident = self.classify(events, "2026-12-25T17:45:00+07:00")
        self.assertEqual(cls["classification"], "stalled_after_claim")
        self.assertEqual(incident["faulty_segment"], "claim->progress")

    def test_empty_heartbeat_and_late_trace_and_duplicate(self):
        beats = [ev("assign", T0), ev("claim", T0, CLAIM_FIELDS),
                 ev("heartbeat", "2026-12-25T17:30:00+07:00", HEARTBEAT_FIELDS),
                 ev("heartbeat", "2026-12-25T17:32:00+07:00", HEARTBEAT_FIELDS)]
        cls, _ = self.classify(beats, "2026-12-25T17:33:00+07:00")
        self.assertEqual(cls["classification"], "empty_heartbeat")

        late = [ev("assign", T0),
                ev("claim", T0, CLAIM_FIELDS,
                   ingested_at="2026-12-25T17:40:00+07:00")]
        cls, _ = self.classify(late, "2026-12-25T17:41:00+07:00")
        self.assertEqual(cls["classification"], "late_trace")

        dup = [ev("assign", T0), ev("claim", T0, CLAIM_FIELDS),
               ev("claim", T0, CLAIM_FIELDS)]
        cls, _ = self.classify(dup, "2026-12-25T17:30:00+07:00")
        self.assertEqual(cls["classification"], "duplicate")

    def test_healthy_working_and_completed(self):
        events = [ev("assign", T0), ev("signal", T0),
                  ev("hook_poll", T0), ev("run_start", T0),
                  ev("claim", "2026-12-25T17:25:00+07:00", CLAIM_FIELDS),
                  ev("heartbeat", "2026-12-25T17:28:00+07:00",
                     HEARTBEAT_FIELDS)]
        cls, incident = self.classify(events, "2026-12-25T17:29:00+07:00")
        self.assertEqual(cls["classification"], "working")
        self.assertIsNone(incident)
        self.assertIn("assign->signal", cls["latencies"])


class TestSyncCheck(unittest.TestCase):
    def test_drift_dry_run_then_apply_exact_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            deployed = Path(tmp) / "deployed"
            deployed.mkdir()
            (deployed / "lifecycle.py").write_text("# stale\n")
            report = trace_gate.sync_check(HERE, deployed, apply=False)
            self.assertFalse(report["lifecycle.py"]["in_sync"])
            self.assertEqual((deployed / "lifecycle.py").read_text(),
                             "# stale\n")  # dry-run wrote nothing
            report = trace_gate.sync_check(HERE, deployed, apply=True)
            self.assertTrue(all(e["in_sync"] for e in report.values()))
            for name in trace_gate.SYNC_FILES:
                self.assertEqual((deployed / name).read_bytes(),
                                 (HERE / name).read_bytes())


class TestCliExitCodes(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(HERE / "trace_gate.py"), *args],
            capture_output=True, text=True)

    def test_cli_rejects_one_line_claim_and_stalled_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            comment = Path(tmp) / "claim.md"
            comment.write_text("[Dev-Platform] ACK + CLAIM one line\n")
            result = self.run_cli("check-comment", "--file", str(comment))
            self.assertEqual(result.returncode, 2)
            self.assertIn("target_files", result.stdout)

            trace = Path(tmp) / "trace.json"
            trace.write_text(json.dumps([
                {"stage": "assign", "at": T0, "event_id": "evt-1"},
                {"stage": "claim", "at": T0, "event_id": "evt-1",
                 "fields": CLAIM_FIELDS}]))
            result = self.run_cli(
                "check-events", "--file", str(trace),
                "--now", "2026-12-25T18:00:00+07:00",
                "--incident-file", str(Path(tmp) / "incident.json"))
            self.assertEqual(result.returncode, 1)
            incident = json.loads((Path(tmp) / "incident.json").read_text())
            self.assertEqual(incident["classification"], "stalled_after_claim")


if __name__ == "__main__":
    unittest.main()
