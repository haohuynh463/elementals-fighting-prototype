#!/usr/bin/env python3
"""Fault-injection tests for queue_producer surface wiring (#141).

The producer must run ``surface_ready_work`` on the real production
path: idle/done roles surface independent approved work, done /
merged / QA-passed work never re-surfaces, evidence-satisfied
blockers clear while unknown or SHA-less blockers stay gated with
owner/review/deadline/reason, overlapping target_files never both
surface, unclassified work is named (never swallowed), and malformed
input stays fail-safe without overwriting the last good queue.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from tools.lead_automation import queue_producer
except ImportError:  # direct script run next to the module
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import queue_producer  # type: ignore


def status_body(gameplay="done-pr206", presentation="idle",
                platform="working-sync", qa="done-verdict",
                content="working-pilot", seq=904):
    return (
        "updated: 2026-12-25T13:58:19+07:00\n"
        "main: 840d946\nopen_prs: 1\n"
        "agent-status: seq=%d g=0 p=0 t=0 q=1 c=0 l=0\n\n"
        "Dev-Gameplay: state:%s; assigned:#141; "
        "event_id:gameplay-old-1; work_key:gameplay:old:v1\n"
        "Dev-Presentation: state:%s; assigned:#141\n"
        "Dev-Platform: state:%s; assigned:#141\n"
        "QA: state:%s; assigned:#141\n"
        "Character/Content: state:%s; assigned:#141\n"
        % (seq, gameplay, presentation, platform, qa, content))


def item(work_key, role="gameplay", status="ready", **kw):
    return {"work_key": work_key, "role": role, "status": status,
            "issue": 141, **kw}


class ProducerSurfaceWiringTest(unittest.TestCase):
    def test_idle_done_role_independent_ready_surfaced(self):
        approved = [
            item("gameplay:next:v1", status="approved",
                 target_files=["scripts/main.gd"], priority=5),
            item("presentation:hud:v1", role="presentation",
                 target_files=["docs/HUD.md"])]
        payload = queue_producer.produce_queue(
            status_body(), [], approved)
        self.assertEqual(
            [q["work_key"] for q in payload["queue"]],
            ["gameplay:next:v1", "presentation:hud:v1"])
        self.assertEqual(payload["queue"][0]["target_files"],
                         ["scripts/main.gd"])
        self.assertEqual(
            [e["work_key"] for e in payload["surface"]["ready"]],
            ["gameplay:next:v1", "presentation:hud:v1"])
        self.assertEqual(
            payload["surface"]["idle_roles_without_ready"], ["qa"])
        self.assertEqual(payload["status_seq"], 904)
        self.assertEqual(payload["version"], 1)

    def test_done_merged_qa_passed_never_resurfaced(self):
        approved = [
            item("gameplay:done:v1", status="done"),
            item("gameplay:merged:v1"),
            item("gameplay:qa-passed:v1"),
            item("gameplay:old:v1", event_id="gameplay-old-1")]
        evidence = {
            "gameplay:merged:v1": {"merged": True,
                                   "merge_sha": "840d946"},
            "gameplay:qa-passed:v1": {"merged": False,
                                      "qa_verdict": "PASS"}}
        payload = queue_producer.produce_queue(
            status_body(), [], approved, evidence=evidence)
        self.assertEqual(payload["queue"], [])
        stale = {e["work_key"]: e["reason"]
                 for e in payload["surface"]["stale"]}
        self.assertEqual(stale["gameplay:done:v1"], "terminal_status")
        self.assertEqual(stale["gameplay:merged:v1"],
                         "evidence_merged")
        self.assertEqual(stale["gameplay:qa-passed:v1"],
                         "evidence_qa_pass")
        self.assertEqual(stale["gameplay:old:v1"],
                         "already_terminal_same_work")
        self.assertIn(
            "gameplay",
            payload["surface"]["idle_roles_without_ready"])

    def test_blocker_satisfied_by_evidence_clears(self):
        approved = [
            item("gameplay:dep:v1", status="done",
                 merge_sha="840d946"),
            item("gameplay:next:v1", status="blocked",
                 blocked_by=["gameplay:dep:v1"],
                 target_files=["scripts/main.gd"]),
            item("presentation:next:v1", role="presentation",
                 status="blocked",
                 blocked_by=["gameplay:evidence-only:v1"])]
        evidence = {"gameplay:evidence-only:v1":
                    {"merged": True, "merge_sha": "840d946"}}
        payload = queue_producer.produce_queue(
            status_body(), [], approved, evidence=evidence)
        self.assertEqual(
            [q["work_key"] for q in payload["queue"]],
            ["gameplay:next:v1", "presentation:next:v1"])
        obs = {o["work_key"]: o for o in payload["observations"]}
        self.assertEqual(
            obs["gameplay:next:v1"]["stale_blockers_cleared"],
            ["gameplay:dep:v1"])

    def test_blocker_unknown_or_shaless_stays_gated(self):
        approved = [
            item("gameplay:next:v1", status="blocked",
                 blocked_by=["gameplay:no-sha:v1"],
                 owner="gameplay", review="lead",
                 review_deadline="2026-12-26T09:00:00+07:00",
                 reason="waiting on dep merge"),
            item("presentation:next:v1", role="presentation",
                 status="blocked",
                 blocked_by=["unknown:gate:v1"])]
        evidence = {"gameplay:no-sha:v1": {"merged": True}}
        payload = queue_producer.produce_queue(
            status_body(), [], approved, evidence=evidence)
        self.assertEqual(payload["queue"], [])
        gated = {e["work_key"]: e
                 for e in payload["surface"]["gated"]}
        entry = gated["gameplay:next:v1"]
        self.assertEqual(entry["blocked_by"], ["gameplay:no-sha:v1"])
        self.assertEqual(entry["owner"], "gameplay")
        self.assertEqual(entry["review"], "lead")
        self.assertEqual(entry["review_deadline"],
                         "2026-12-26T09:00:00+07:00")
        self.assertEqual(entry["gate_reason"],
                         "waiting on dep merge")
        self.assertFalse(
            gated["presentation:next:v1"]["known_gate"])
        self.assertEqual(
            payload["surface"]["idle_roles_without_ready"],
            ["gameplay", "presentation", "qa"])

    def test_overlapping_target_files_never_both_ready(self):
        approved = [
            item("platform:active:v1", role="platform",
                 status="working",
                 target_files=["tools/lead_automation/watchdog.py"]),
            item("gameplay:a:v1",
                 target_files=["scripts/main.gd"]),
            item("presentation:b:v1", role="presentation",
                 target_files=["scripts/main.gd"]),
            item("gameplay:c:v1",
                 target_files=["tools/lead_automation/watchdog.py"]),
            item("gameplay:d:v1",
                 target_files=["docs/HUD.md"])]
        payload = queue_producer.produce_queue(
            status_body(), [], approved,
            active_target_files=["docs/HUD.md"])
        self.assertEqual([q["work_key"] for q in payload["queue"]],
                         ["gameplay:a:v1"])
        held = {e["work_key"]: e
                for e in payload["surface"]["held"]}
        for key in ("presentation:b:v1", "gameplay:c:v1",
                    "gameplay:d:v1"):
            self.assertEqual(held[key]["reason"],
                             "target_files_overlap")
        self.assertEqual(held["platform:active:v1"]["reason"],
                         "status_active:working")

    def test_unclassified_named_and_empty_ready_explained(self):
        approved = [
            {"work_key": "gameplay:no-role:v1", "status": "approved"},
            item("gameplay:odd:v1", status="someday"),
            item("content:next:v1", role="content")]
        payload = queue_producer.produce_queue(
            status_body(content="idle"), [], approved)
        # content is idle in STATUS, so its ready item surfaces;
        # the other two stay named, not swallowed.
        self.assertEqual([q["work_key"] for q in payload["queue"]],
                         ["content:next:v1"])
        unclassified = {e["work_key"]: e["reason"] for e in
                        payload["surface"]["unclassified"]}
        self.assertEqual(unclassified["gameplay:no-role:v1"],
                         "missing_role_or_work_key")
        self.assertEqual(unclassified["gameplay:odd:v1"],
                         "status_not_classified:someday")
        self.assertEqual(payload["surface"]["counts"]["items"], 3)

    def test_legacy_observation_results_preserved(self):
        approved = [
            item("qa:pilot-20:v1", role="qa", priority=1),
            item("gameplay:blocked:v1", status="blocked",
                 blocked_by=[{"kind": "decision", "ref": "lead"}]),
            item("gameplay:next:v1", priority=10),
            item("gameplay:next:v1", priority=1)]
        payload = queue_producer.produce_queue(
            status_body(), [], approved)
        self.assertEqual([q["work_key"] for q in payload["queue"]],
                         ["gameplay:next:v1"])
        results = [(o["work_key"], o["result"])
                   for o in payload["observations"]]
        self.assertIn(("qa:pilot-20:v1", "gated_work_not_cleared"),
                      results)
        self.assertIn(("gameplay:blocked:v1", "not_ready"), results)
        self.assertIn(("gameplay:next:v1", "duplicate_work_key"),
                      results)
        gated = payload["surface"]["gated"]
        self.assertEqual(
            {tuple(e["blocked_by"]) for e in gated
             if e["work_key"] == "gameplay:blocked:v1"},
            {("decision:lead",)})

    def test_expectation_and_active_role_still_suppress(self):
        approved = [item("gameplay:next:v1")]
        payload = queue_producer.produce_queue(
            status_body(), [{"role": "gameplay", "state": "working",
                             "event_id": "gameplay-x-1"}], approved)
        self.assertEqual(payload["queue"], [])
        self.assertEqual(payload["observations"][0]["result"],
                         "expectation_active")
        payload = queue_producer.produce_queue(
            status_body(gameplay="working-slice"), [], approved)
        self.assertEqual(payload["queue"], [])
        self.assertEqual(payload["observations"][0]["result"],
                         "role_active")

    def test_status_ready_line_and_gate_cleared_surface(self):
        body = status_body(qa="ready").replace(
            "QA: state:ready; assigned:#141",
            "QA: state:ready; assigned:#141; "
            "work_key:qa:verdict-next:v1; event_id:qa-next-1")
        approved = [item("gameplay:breaker-gate:v1",
                         gate="breaker", gate_cleared=True)]
        payload = queue_producer.produce_queue(body, [], approved)
        self.assertEqual(
            [q["work_key"] for q in payload["queue"]],
            ["gameplay:breaker-gate:v1", "qa:verdict-next:v1"])

    def test_deterministic_and_overhead_measurable(self):
        approved = [item("gameplay:next:v1",
                         target_files=["scripts/main.gd"])]
        first = queue_producer.produce_queue(
            status_body(), [], approved)
        second = queue_producer.produce_queue(
            status_body(), [], approved)
        self.assertEqual(first, second)
        result = queue_producer.benchmark(items=20, rounds=20)
        self.assertEqual((result["items"], result["rounds"]),
                         (20, 20))
        self.assertGreaterEqual(result["median_overhead_ms"], 0)
        self.assertLess(result["median_overhead_ms"], 50)
        self.assertEqual(result["surface_counts"]["ready"], 20)
        self.assertEqual(result["surface_counts"]["gated"], 1)


class ProducerCliFailSafeTest(unittest.TestCase):
    def test_malformed_input_keeps_last_good_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            status = root / "status.txt"
            status.write_text(status_body(), encoding="utf-8")
            out = root / "next-queue.json"
            out.write_text('{"queue": ["last-good"]}\n',
                           encoding="utf-8")
            for name, approved_text, evidence_text in (
                    ("bad-approved", "{not json", None),
                    ("bad-evidence", "[]", "{not json"),
                    ("evidence-not-object", "[]", "[]"),
                    ("item-not-object", '["x"]', None)):
                with self.subTest(case=name):
                    approved = root / "approved.json"
                    approved.write_text(approved_text,
                                        encoding="utf-8")
                    evidence = None
                    if evidence_text is not None:
                        evidence = root / "evidence.json"
                        evidence.write_text(evidence_text,
                                            encoding="utf-8")
                    payload, code = queue_producer.run_producer(
                        str(status),
                        approved_queue_file=str(approved),
                        evidence_file=str(evidence) if evidence
                        else None,
                        out_file=str(out))
                    self.assertEqual((payload["queue"], code),
                                     ([], 0))
                    self.assertEqual(
                        payload["observations"][0]["result"],
                        "malformed_input")
                    self.assertEqual(
                        out.read_text(encoding="utf-8"),
                        '{"queue": ["last-good"]}\n')

    def test_cli_inputs_wire_evidence_and_claimed_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            status = root / "status.txt"
            status.write_text(status_body(), encoding="utf-8")
            approved = root / "approved.json"
            approved.write_text(json.dumps([
                item("gameplay:next:v1", status="blocked",
                     blocked_by=["gameplay:dep:v1"],
                     target_files=["scripts/main.gd"]),
                item("presentation:next:v1", role="presentation",
                     target_files=["scripts/main.gd"])]),
                encoding="utf-8")
            evidence = root / "evidence.json"
            evidence.write_text(json.dumps(
                {"gameplay:dep:v1": {"merged": True,
                                     "merge_sha": "840d946"}}),
                encoding="utf-8")
            payload, code = queue_producer.run_producer(
                str(status), approved_queue_file=str(approved),
                evidence_file=str(evidence), dry_run=True)
            self.assertEqual(code, 0)
            self.assertEqual(
                [q["work_key"] for q in payload["queue"]],
                ["gameplay:next:v1"])


if __name__ == "__main__":
    unittest.main()
