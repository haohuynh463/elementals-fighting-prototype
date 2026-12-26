#!/usr/bin/env python3
"""Fault-injection tests for the canonical idle-guard (Issue #141).

Contract (Lead work order 8011752245 / QA NOT_READY 8009254721):
ready queue + idle/done role + no active expectation -> alert exactly once
per dedupe key; active role, empty/not-ready queue, active expectation,
unknown state and stale STATUS seq -> silence.  Deterministic, read-only:
no assignment, no GitHub write anywhere in the module.
"""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.lead_automation import idle_guard, queue_producer
from tools.lead_automation.idle_guard import (
    build_snapshot, evaluate, normalize_state, parse_status_body,
    reconcile_approved_plan, run_adapter, validate_queue_item)


def snapshot(**overrides):
    base = {
        "status_seq": 626,
        "roles": {"platform": "idle"},
        "queue": [{"role": "platform",
                   "work_key": "platform:idle-guard:canonicalize:v1",
                   "issue": 141, "ready": True}],
        "expectations": [],
    }
    base.update(overrides)
    return base


class IdleGuardAlertTest(unittest.TestCase):
    def test_ready_plus_idle_alerts_exactly_once(self):
        result = evaluate(snapshot(), {})
        self.assertEqual(len(result["alerts"]), 1)
        alert = result["alerts"][0]
        self.assertEqual(alert["role"], "platform")
        self.assertEqual(
            alert["dedupe_key"],
            "idle-guard:platform:platform:idle-guard:canonicalize:v1")
        self.assertFalse(result["stale"])
        self.assertIn("overhead_ms", result)

    def test_ready_plus_done_alerts(self):
        result = evaluate(snapshot(roles={"platform": "done"}), {})
        self.assertEqual(len(result["alerts"]), 1)

    def test_dedupe_no_repeat_alert_on_fresher_seq(self):
        first = evaluate(snapshot(), {})
        second = evaluate(snapshot(status_seq=627), first["state"])
        third = evaluate(snapshot(status_seq=700), second["state"])
        self.assertEqual(second["alerts"], [])
        self.assertEqual(third["alerts"], [])
        self.assertEqual(second["observations"][0]["result"],
                         "already_alerted")
        self.assertEqual(third["state"]["status_seq_watermark"], 700)

    def test_new_work_key_alerts_again(self):
        first = evaluate(snapshot(), {})
        snap = snapshot(status_seq=627, queue=[{
            "role": "platform", "work_key": "platform:next:v1",
            "ready": True}])
        self.assertEqual(len(evaluate(snap, first["state"])["alerts"]), 1)


class IdleGuardSilenceTest(unittest.TestCase):
    def test_active_role_is_silent(self):
        for state in ("assigned", "claimed", "working", "blocked",
                      "needs-help", "working-idle-guard-canonicalize"):
            with self.subTest(state=state):
                result = evaluate(snapshot(roles={"platform": state}), {})
                self.assertEqual(result["alerts"], [])
                self.assertEqual(result["observations"][0]["result"],
                                 "role_active")

    def test_empty_queue_is_silent(self):
        result = evaluate(snapshot(queue=[]), {})
        self.assertEqual(result["alerts"], [])
        self.assertEqual(result["observations"][0]["result"], "queue_empty")

    def test_not_ready_queue_is_silent(self):
        snap = snapshot(queue=[{"role": "platform", "work_key": "w:1",
                                "ready": False}])
        result = evaluate(snap, {})
        self.assertEqual(result["alerts"], [])
        self.assertEqual(result["observations"][0]["result"],
                         "queue_not_ready")

    def test_active_expectation_is_silent(self):
        snap = snapshot(expectations=[{
            "role": "platform", "event_id": "platform-x-1",
            "state": "working"}])
        result = evaluate(snap, {})
        self.assertEqual(result["alerts"], [])
        self.assertEqual(result["observations"][0]["result"],
                         "expectation_active")

    def test_terminal_expectation_does_not_block_alert(self):
        snap = snapshot(expectations=[{
            "role": "platform", "event_id": "platform-x-1",
            "state": "done"}])
        self.assertEqual(len(evaluate(snap, {})["alerts"]), 1)

    def test_unknown_role_state_is_silent(self):
        result = evaluate(snapshot(roles={"platform": "mystery"}), {})
        self.assertEqual(result["alerts"], [])
        self.assertEqual(result["observations"][0]["result"],
                         "unknown_role_state")
        result = evaluate(snapshot(roles={}), {})
        self.assertEqual(result["alerts"], [])


class IdleGuardStaleSeqTest(unittest.TestCase):
    def test_stale_seq_never_alerts_and_watermark_holds(self):
        state = {"alerted": [], "status_seq_watermark": 630}
        result = evaluate(snapshot(status_seq=626), state)
        self.assertEqual(result["alerts"], [])
        self.assertTrue(result["stale"])
        self.assertEqual(result["observations"][0]["result"],
                         "stale_status_seq")
        self.assertEqual(result["state"]["status_seq_watermark"], 630)
        self.assertEqual(result["state"]["alerted"], [])

    def test_stale_snapshot_cannot_unblock_duplicate(self):
        # Fresher STATUS assigned the work (role working, alert recorded);
        # a lagging idle-looking snapshot must not alert again.
        first = evaluate(snapshot(status_seq=630), {})
        stale = evaluate(snapshot(status_seq=626), first["state"])
        self.assertEqual(stale["alerts"], [])


class IdleGuardDeterminismTest(unittest.TestCase):
    def test_order_independent_and_inputs_not_mutated(self):
        snap = snapshot(
            roles={"platform": "idle", "qa": "idle"},
            queue=[{"role": "qa", "work_key": "qa:v1", "ready": True},
                   {"role": "platform", "work_key": "platform:v1",
                    "ready": True}])
        original = copy.deepcopy(snap)
        a = evaluate(snap, {})
        b = evaluate(snapshot(
            roles={"qa": "idle", "platform": "idle"},
            queue=list(reversed(snap["queue"]))), {})
        self.assertEqual([x["dedupe_key"] for x in a["alerts"]],
                         [x["dedupe_key"] for x in b["alerts"]])
        self.assertEqual(snap, original)

    def test_normalize_compound_states(self):
        self.assertEqual(normalize_state("working-idle-guard"), "working")
        self.assertEqual(normalize_state("idle"), "idle")
        self.assertEqual(normalize_state("needs-help"), "needs-help")
        self.assertEqual(normalize_state(None), "")

    def test_module_has_no_network_or_github_write_surface(self):
        with open(idle_guard.__file__, encoding="utf-8") as f:
            source = f.read()
        for forbidden in ("urllib", "requests", "socket", "http.client",
                          "subprocess", "os.system"):
            self.assertNotIn(forbidden, source)

    def test_overhead_is_measured_and_small(self):
        bench = idle_guard.benchmark(items=100, rounds=50)
        self.assertEqual(bench["items"], 100)
        # Generous bound: catches pathological regressions, not CI noise.
        self.assertLess(bench["median_overhead_ms"], 50)

    def test_dry_run_replay_contract(self):
        replay = idle_guard.dry_run_replay()
        self.assertEqual(len(replay["first_alerts"]), 1)
        self.assertEqual(replay["second_alerts"], [])
        self.assertEqual(replay["stale_alerts"], [])
        self.assertTrue(replay["stale"])



STATUS_BODY = """updated: 2026-12-24T07:25:05+07:00
main: d55406f
open_PRS: 0
agent-status: seq=632 g=0 p=0 t=14732 q=0 c=0 l=0

Dev-Gameplay: state:done-sync-agent-bell-v131; assigned:#141; work_key:gameplay-sync:agent-bell:v1.3.1:191aa5b
Dev-Presentation: state:done-sync-agent-bell-v131; assigned:#141
Dev-Platform: state:working-idle-guard-adapter; assigned:#141; work_key:platform:idle-guard:adapter:v1
QA: state:done-postmerge-pr176-pass; assigned:#141
Character/Content: state:done-sync-agent-bell-v131; assigned:#141
Lead: state:production; next:platform-heartbeat-pr
"""

READY_QUEUE = [{"role": "platform", "status": "ready",
                "work_key": "platform:next:v1", "issue": 141}]


def status_with_platform(state, seq=632):
    return STATUS_BODY.replace(
        "state:working-idle-guard-adapter", f"state:{state}").replace(
        "seq=632", f"seq={seq}")


class AdapterParseTest(unittest.TestCase):
    def test_parse_real_status_shape(self):
        parsed = parse_status_body(STATUS_BODY)
        self.assertEqual(parsed["status_seq"], 632)
        self.assertEqual(parsed["roles"], {
            "gameplay": "done-sync-agent-bell-v131",
            "presentation": "done-sync-agent-bell-v131",
            "platform": "working-idle-guard-adapter",
            "qa": "done-postmerge-pr176-pass",
            "content": "done-sync-agent-bell-v131",
        })

    def test_compound_working_is_not_idle_but_done_is(self):
        # working-idle-guard must not alert; done-... is idle-like.
        snap = build_snapshot(STATUS_BODY, READY_QUEUE, [])
        self.assertEqual(evaluate(snap, {})["alerts"], [])
        snap = build_snapshot(status_with_platform("done-adapter"),
                              READY_QUEUE, [])
        self.assertEqual(len(evaluate(snap, {})["alerts"]), 1)

    def test_queue_ready_only_on_status_ready(self):
        for status in ("assigned", "working", "blocked", "pending"):
            with self.subTest(status=status):
                queue = [{"role": "platform", "status": status,
                           "ready": True, "work_key": "platform:next:v1"}]
                snap = build_snapshot(status_with_platform("idle"),
                                      queue, [])
                self.assertEqual(evaluate(snap, {})["alerts"], [])

    def test_wrapper_and_registry_formats(self):
        snap = build_snapshot(
            status_with_platform("idle"),
            {"queue": READY_QUEUE},
            {"expectations": [{"role": "Dev-Platform",
                               "event_id": "platform-x-1",
                               "kind": "heartbeat"}],
             "reconcile_checkpoint": {"max_status_seq": 632}})
        # Armed expectation (no state field) blocks the alert.
        self.assertEqual(evaluate(snap, {})["alerts"], [])
        snap = build_snapshot(status_with_platform("idle"),
                              {"items": READY_QUEUE},
                              [{"role": "platform", "state": "done"}])
        self.assertEqual(len(evaluate(snap, {})["alerts"]), 1)


class AdapterPollTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.status = root / "status.txt"
        self.queue = root / "queue.json"
        self.expectations = root / "expectations.json"
        self.state = root / "state.json"
        self.queue.write_text(json.dumps(READY_QUEUE), encoding="utf-8")
        self.expectations.write_text("[]", encoding="utf-8")

    def poll(self, body=None, now=1000.0, dry_run=False):
        if body is not None:
            self.status.write_text(body, encoding="utf-8")
        return run_adapter(str(self.status), queue_file=str(self.queue),
                           expectations_file=str(self.expectations),
                           state_file=str(self.state),
                           dry_run=dry_run, now=now)

    def test_alert_on_second_poll_exit_10_then_realert_15min(self):
        body = status_with_platform("idle")
        payload, code = self.poll(body, now=1000.0)
        self.assertEqual((payload["alerts"], code), ([], 0))
        self.assertEqual(set(payload), {"source", "alerts", "status_seq"})
        self.assertEqual(payload["source"], "idle_guard")
        self.assertEqual(payload["status_seq"], 632)

        payload, code = self.poll(now=1060.0)
        self.assertEqual(code, 10)
        self.assertEqual(len(payload["alerts"]), 1)
        self.assertEqual(payload["alerts"][0]["role"], "platform")

        # Within 15 minutes: silence. At 15 minutes: re-alert.
        payload, code = self.poll(now=1060.0 + 899)
        self.assertEqual((payload["alerts"], code), ([], 0))
        payload, code = self.poll(now=1060.0 + 900)
        self.assertEqual(code, 10)
        self.assertEqual(len(payload["alerts"]), 1)

    def test_ready_set_change_resets_two_poll_count(self):
        body = status_with_platform("idle")
        self.poll(body, now=1000.0)
        queue = READY_QUEUE + [{"role": "qa", "status": "ready",
                                "work_key": "qa:next:v1"}]
        self.queue.write_text(json.dumps(queue), encoding="utf-8")
        payload, code = self.poll(now=1060.0)
        self.assertEqual((payload["alerts"], code), ([], 0))
        payload, code = self.poll(now=1120.0)
        self.assertEqual(code, 10)
        self.assertEqual(len(payload["alerts"]), 2)

    def test_silence_cases_never_alert_on_second_poll(self):
        cases = {
            "role_active": (status_with_platform(
                "working-idle-guard-adapter"), READY_QUEUE, []),
            "unknown_state": (status_with_platform("mystery"),
                              READY_QUEUE, []),
            "queue_not_ready": (
                status_with_platform("idle"),
                [{"role": "platform", "status": "assigned",
                  "work_key": "platform:next:v1"}], []),
            "expectation_active": (
                status_with_platform("idle"), READY_QUEUE,
                [{"role": "platform", "state": "working",
                  "event_id": "platform-x-1"}]),
        }
        for name, (body, queue, expectations) in cases.items():
            with self.subTest(case=name):
                self.state.unlink(missing_ok=True)
                self.queue.write_text(json.dumps(queue), encoding="utf-8")
                self.expectations.write_text(json.dumps(expectations),
                                             encoding="utf-8")
                self.poll(body, now=1000.0)
                payload, code = self.poll(now=1060.0)
                self.assertEqual((payload["alerts"], code), ([], 0))

    def test_stale_seq_is_silent_and_state_untouched(self):
        body = status_with_platform("idle", seq=632)
        self.poll(body, now=1000.0)
        before = self.state.read_text(encoding="utf-8")
        payload, code = self.poll(status_with_platform("idle", seq=631),
                                  now=1060.0)
        self.assertEqual((payload["alerts"], code), ([], 0))
        self.assertEqual(payload["status_seq"], 631)
        self.assertEqual(self.state.read_text(encoding="utf-8"), before)

    def test_malformed_inputs_fail_safe_silent(self):
        body = status_with_platform("idle")
        self.poll(body, now=1000.0)
        before = self.state.read_text(encoding="utf-8")
        malformed = []
        self.queue.write_text("{not json", encoding="utf-8")
        malformed.append(("queue_json", None))
        self.queue.write_text(json.dumps(READY_QUEUE), encoding="utf-8")
        self.expectations.write_text('{"expectations": "nope"}',
                                     encoding="utf-8")
        malformed.append(("expectations_shape", None))
        self.expectations.write_text("[]", encoding="utf-8")
        malformed.append(("status_no_seq", "Dev-Platform: state:idle\n"))
        malformed.append(("status_garbage", "hello\n"))
        for name, bad_body in malformed:
            with self.subTest(case=name):
                if name == "queue_json":
                    self.queue.write_text("{not json", encoding="utf-8")
                if name == "expectations_shape":
                    self.queue.write_text(json.dumps(READY_QUEUE),
                                          encoding="utf-8")
                    self.expectations.write_text(
                        '{"expectations": "nope"}', encoding="utf-8")
                payload, code = self.poll(bad_body or body, now=1060.0)
                self.assertEqual((payload["alerts"], code), ([], 0))
                self.assertEqual(payload["source"], "idle_guard")
                self.assertEqual(self.state.read_text(encoding="utf-8"),
                                 before)
                self.queue.write_text(json.dumps(READY_QUEUE),
                                      encoding="utf-8")
                self.expectations.write_text("[]", encoding="utf-8")

    def test_corrupt_state_is_silent_and_preserved(self):
        self.state.write_text("{corrupt", encoding="utf-8")
        payload, code = self.poll(status_with_platform("idle"),
                                  now=1000.0)
        self.assertEqual((payload["alerts"], code), ([], 0))
        self.assertEqual(self.state.read_text(encoding="utf-8"),
                         "{corrupt")

    def test_dry_run_does_not_persist(self):
        body = status_with_platform("idle")
        payload, code = self.poll(body, now=1000.0, dry_run=True)
        self.assertEqual((payload["alerts"], code), ([], 0))
        self.assertFalse(self.state.exists())
        # One real poll arms the pending set; a dry-run second poll may
        # report the alert but must not persist last_alert_at.
        self.poll(now=1000.0)
        before = self.state.read_text(encoding="utf-8")
        payload, code = self.poll(now=1060.0, dry_run=True)
        self.assertEqual(code, 10)
        self.assertEqual(self.state.read_text(encoding="utf-8"), before)

    def test_cli_exit_codes_and_single_json_object(self):
        self.status.write_text(status_with_platform("idle"),
                               encoding="utf-8")
        cmd = [sys.executable, idle_guard.__file__,
               "--status-file", str(self.status),
               "--queue", str(self.queue),
               "--expectations", str(self.expectations),
               "--state", str(self.state), "--now", "1000"]
        first = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(json.loads(first.stdout)["alerts"], [])
        cmd[-1] = "1060"
        second = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(second.returncode, 10, second.stderr)
        payload = json.loads(second.stdout)
        self.assertEqual(payload["source"], "idle_guard")
        self.assertEqual(len(payload["alerts"]), 1)
        self.assertEqual(payload["status_seq"], 632)


APPROVED_QUEUE_MD = """# Roadmap

<!-- idle-guard-queue:start -->
```json
[
  {"role": "platform", "status": "ready", "issue": 141,
   "work_key": "platform:next:v1", "priority": 10,
   "target_files": ["tools/lead_automation/idle_guard.py"]},
  {"role": "qa", "status": "ready", "issue": 141,
   "work_key": "qa:pilot-20:v1", "priority": 1},
  {"role": "platform", "status": "blocked", "issue": 141,
   "work_key": "platform:blocked:v1",
   "blocked_by": [{"kind": "decision", "ref": "lead"}]},
  {"role": "platform", "status": "ready", "issue": 141,
   "work_key": "platform:next:v1", "priority": 1}
]
```
<!-- idle-guard-queue:end -->
"""


class QueueProducerTest(unittest.TestCase):
    def test_producer_ready_only_deterministic_no_false_ready_gated(self):
        payload = queue_producer.produce_queue(
            status_with_platform("idle"), [], APPROVED_QUEUE_MD)
        self.assertEqual(payload["status_seq"], 632)
        self.assertEqual(
            [(q["role"], q["status"], q["work_key"])
             for q in payload["queue"]],
            [("platform", "ready", "platform:next:v1")])
        results = {o["work_key"]: o["result"]
                   for o in payload["observations"]}
        self.assertEqual(results["qa:pilot-20:v1"],
                         "gated_work_not_cleared")
        self.assertEqual(results["platform:blocked:v1"], "not_ready")

    def test_producer_suppresses_active_role_and_expectation(self):
        approved = [{"role": "platform", "status": "ready",
                     "work_key": "platform:next:v1", "issue": 141}]
        for body, expectations in (
                (status_with_platform("working-wiring"), []),
                (status_with_platform("blocked-wiring"), []),
                (status_with_platform("idle"),
                 [{"role": "platform", "state": "working",
                   "event_id": "platform-x-1"}])):
            with self.subTest(body=body, expectations=expectations):
                payload = queue_producer.produce_queue(
                    body, expectations, approved)
                self.assertEqual(payload["queue"], [])

    def test_producer_status_ready_line_and_gate_cleared(self):
        body = status_with_platform("idle").replace(
            "Dev-Platform: state:idle; assigned:#141; "
            "work_key:platform:idle-guard:adapter:v1",
            "Dev-Platform: state:idle; assigned:#141")
        body = body.replace(
            "QA: state:done-postmerge-pr176-pass; assigned:#141",
            "QA: state:ready; assigned:#141; "
            "work_key:qa:verdict-next:v1; event_id:qa-next-1")
        approved = [{"role": "platform", "status": "ready",
                     "work_key": "platform:breaker-gate:v1",
                     "gate": "breaker", "gate_cleared": True,
                     "issue": 141}]
        payload = queue_producer.produce_queue(body, [], approved)
        self.assertEqual([q["work_key"] for q in payload["queue"]],
                         ["platform:breaker-gate:v1",
                          "qa:verdict-next:v1"])

    def test_producer_malformed_fails_safe_and_keeps_last_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            status = root / "status.txt"
            approved = root / "approved.json"
            out = root / "next-queue.json"
            status.write_text(status_with_platform("idle"),
                              encoding="utf-8")
            approved.write_text("{not json", encoding="utf-8")
            out.write_text('{"queue": ["last-good"]}\n',
                           encoding="utf-8")
            payload, code = queue_producer.run_producer(
                str(status), approved_queue_file=str(approved),
                out_file=str(out))
            self.assertEqual((payload["queue"], code), ([], 0))
            self.assertEqual(out.read_text(encoding="utf-8"),
                             '{"queue": ["last-good"]}\n')

    def test_producer_then_adapter_alerts_second_poll_exit_10(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            status = root / "status.txt"
            expectations = root / "expectations.json"
            approved = root / "ROADMAP.md"
            queue = root / "next-queue.json"
            state = root / "idle-guard-state.json"
            status.write_text(status_with_platform("idle"),
                              encoding="utf-8")
            expectations.write_text("[]", encoding="utf-8")
            approved.write_text(APPROVED_QUEUE_MD, encoding="utf-8")
            payload, code = queue_producer.run_producer(
                str(status), expectations_file=str(expectations),
                approved_queue_file=str(approved),
                out_file=str(queue))
            self.assertEqual(code, 0)
            self.assertEqual(len(payload["queue"]), 1)
            first, code = run_adapter(
                str(status), queue_file=str(queue),
                expectations_file=str(expectations),
                state_file=str(state), now=1000.0)
            self.assertEqual((first["alerts"], code), ([], 0))
            second, code = run_adapter(
                str(status), queue_file=str(queue),
                expectations_file=str(expectations),
                state_file=str(state), now=1060.0)
            self.assertEqual(code, 10)
            self.assertEqual(len(second["alerts"]), 1)
            self.assertEqual(second["alerts"][0]["work_key"],
                             "platform:next:v1")

    # -- terminal-suppress fault injection (ASSIGN 8017800029) --
    def _terminal_body(self, state="done-p0-role-key-instrumentation"
                       "-pr181-31766a9"):
        return ("updated: 2026-12-24T09:31:29+07:00\n"
                "main: 5891025\nopen_PRS: 1\n"
                "agent-status: seq=653 g=0 p=0 t=0 q=14753 c=0 l=0\n\n"
                f"Dev-Platform: state:{state}; assigned:#141; "
                "event_id:platform-p0-role-key-instrumentation-"
                "20261224-0912; "
                "work_key:platform:p0:role-key-instrumentation:v1\n"
                "QA: state:assigned-verdict-pr181; assigned:#141\n")

    def test_terminal_replay_same_event_and_work_suppressed(self):
        # Case 1: exact 09:32 replay -- STATUS done + approved ready
        # item with same event_id/work_key, expectation already
        # complete (dropped) -> empty queue, deterministic observation,
        # and the adapter therefore cannot alert.
        approved = [{"role": "platform", "status": "ready",
                     "issue": 141,
                     "event_id": "platform-p0-role-key-"
                                 "instrumentation-20261224-0912",
                     "work_key": "platform:p0:role-key-"
                                 "instrumentation:v1"}]
        payload = queue_producer.produce_queue(
            self._terminal_body(), [], approved)
        self.assertEqual(payload["queue"], [])
        obs = payload["observations"][0]
        self.assertEqual(obs["result"], "already_terminal_same_work")
        self.assertEqual(obs["matched_on"], ["event_id", "work_key"])
        self.assertEqual(obs["status_state"], "done")
        snap = {"status_seq": payload["status_seq"],
                "roles": {"platform": "done"},
                "queue": payload["queue"], "expectations": []}
        self.assertEqual(evaluate(snap, {})["alerts"], [])

    def test_terminal_same_work_key_other_event_suppressed(self):
        # Case 2: same work_key, different event_id, terminal state.
        for state in ("done-x", "idle", "completed-x", "closed-x"):
            with self.subTest(state=state):
                approved = [{"role": "platform", "status": "ready",
                             "issue": 141,
                             "event_id": "platform-other-event-1",
                             "work_key": "platform:p0:role-key-"
                                         "instrumentation:v1"}]
                payload = queue_producer.produce_queue(
                    self._terminal_body(state), [], approved)
                self.assertEqual(payload["queue"], [])
                obs = payload["observations"][0]
                self.assertEqual(obs["result"],
                                 "already_terminal_same_work")
                self.assertEqual(obs["matched_on"], ["work_key"])

    def test_terminal_same_event_other_work_key_suppressed(self):
        # Case 3: same event_id, different work_key, terminal state.
        approved = [{"role": "platform", "status": "ready",
                     "issue": 141,
                     "event_id": "platform-p0-role-key-"
                                 "instrumentation-20261224-0912",
                     "work_key": "platform:renamed:v2"}]
        payload = queue_producer.produce_queue(
            self._terminal_body(), [], approved)
        self.assertEqual(payload["queue"], [])
        obs = payload["observations"][0]
        self.assertEqual(obs["result"], "already_terminal_same_work")
        self.assertEqual(obs["matched_on"], ["event_id"])

    def test_terminal_role_new_work_still_ready(self):
        # Case 4: done/idle role + genuinely new event/work_key.
        for state in ("done-x", "idle"):
            with self.subTest(state=state):
                approved = [{"role": "platform", "status": "ready",
                             "issue": 141,
                             "event_id": "platform-queue-terminal-"
                                         "suppress-20261224-0940",
                             "work_key": "platform:queue-producer:"
                                         "terminal-suppress:v1"}]
                payload = queue_producer.produce_queue(
                    self._terminal_body(state), [], approved)
                self.assertEqual(
                    [q["work_key"] for q in payload["queue"]],
                    ["platform:queue-producer:terminal-suppress:v1"])
                self.assertEqual(payload["observations"][0]["result"],
                                 "ready")

    def test_active_role_same_work_still_role_active(self):
        # Case 5: active role keeps the pre-existing role_active
        # result even when the item matches the STATUS line.
        approved = [{"role": "platform", "status": "ready",
                     "issue": 141,
                     "event_id": "platform-p0-role-key-"
                                 "instrumentation-20261224-0912",
                     "work_key": "platform:p0:role-key-"
                                 "instrumentation:v1"}]
        payload = queue_producer.produce_queue(
            self._terminal_body("assigned-queue-fix"), [], approved)
        self.assertEqual(payload["queue"], [])
        self.assertEqual(payload["observations"][0]["result"],
                         "role_active")

    def test_other_role_terminal_match_does_not_suppress(self):
        # Only the item role's own STATUS line can suppress it.
        body = self._terminal_body().replace(
            "QA: state:assigned-verdict-pr181; assigned:#141",
            "QA: state:done-verdict; assigned:#141; "
            "event_id:qa-done-1; work_key:qa:verdict:v1")
        approved = [{"role": "platform", "status": "ready",
                     "issue": 141, "event_id": "qa-done-1",
                     "work_key": "qa:verdict:v1"}]
        payload = queue_producer.produce_queue(body, [], approved)
        self.assertEqual([q["work_key"] for q in payload["queue"]],
                         ["qa:verdict:v1"])

    def test_malformed_status_and_queue_fail_safe(self):
        # Case 6: malformed STATUS/queue -> empty queue, exit 0,
        # last good queue untouched, no crash.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "next-queue.json"
            out.write_text('{"queue": ["last-good"]}\n',
                           encoding="utf-8")
            for status_text, approved_text in (
                    ("not a status body", "[]"),
                    (self._terminal_body(), "{not json"),
                    (self._terminal_body(), '["not-an-object"]'),
                    (self._terminal_body(), '{"no_queue_list": 1}'),
                    ("", "[]")):
                with self.subTest(status=status_text[:20],
                                  approved=approved_text):
                    status = root / "status.txt"
                    approved = root / "approved.json"
                    status.write_text(status_text, encoding="utf-8")
                    approved.write_text(approved_text,
                                        encoding="utf-8")
                    payload, code = queue_producer.run_producer(
                        str(status),
                        approved_queue_file=str(approved),
                        out_file=str(out))
                    self.assertEqual((payload["queue"], code), ([], 0))
                    self.assertEqual(
                        payload["observations"][0]["result"],
                        "malformed_input")
                    self.assertEqual(
                        out.read_text(encoding="utf-8"),
                        '{"queue": ["last-good"]}\n')

    def test_producer_overhead_measurable_no_network(self):
        # Case 7: overhead is a measured number; the module makes no
        # GitHub request (no network client imported at all).
        result = queue_producer.benchmark(items=20, rounds=20)
        self.assertEqual((result["items"], result["rounds"]), (20, 20))
        self.assertGreaterEqual(result["median_overhead_ms"], 0)
        self.assertLess(result["median_overhead_ms"], 50)
        source = Path(queue_producer.__file__).read_text(
            encoding="utf-8")
        for marker in ("urllib", "requests", "http.client", "socket"):
            self.assertNotIn(marker, source)



def approved_item(**overrides):
    base = {
        "work_key": "platform:poc3-do-coordinator:v1",
        "owner": "platform",
        "status": "approved",
        "blocked_by": [],
        "review_at": "2026-12-24T00:00:00+07:00",
        "evidence_gate": "qa-verdict-exact-head",
    }
    base.update(overrides)
    return base


class ApprovedPlanReconciliationTest(unittest.TestCase):
    """Fault injection for the approved-plan reconciliation gate:
    approved work must not fall out of the queue, blocked work must
    not alert as ready, and stale approved work must surface."""

    NOW = "2026-12-24T12:00:00+07:00"

    def test_poc3_dropped_from_queue_is_caught(self):
        # Case 1: approved PoC3 item missing from the live queue.
        result = reconcile_approved_plan(
            [], approved=[approved_item()], now=self.NOW)
        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["ready_items"], [])
        self.assertEqual(len(result["dropped_alerts"]), 1)
        alert = result["dropped_alerts"][0]
        self.assertEqual(alert["kind"],
                         "approved_item_missing_from_queue")
        self.assertEqual(alert["work_key"],
                         "platform:poc3-do-coordinator:v1")
        # Dedupe: same state on the next poll does not re-alert.
        again = reconcile_approved_plan(
            [], approved=[approved_item()], now=self.NOW,
            state=result["state"])
        self.assertEqual(again["dropped_alerts"], [])
        self.assertEqual(again["stale_alerts"], [])

    def test_blocked_item_marked_ready_is_not_ready(self):
        # Case 2: status=ready but blocked_by unsatisfied -> no alert
        # as ready, in both the gate and the deployed adapter queue.
        blocker = approved_item(
            work_key="platform:blocker:v1", status="working",
            review_at="2026-12-25T00:00:00+07:00")
        item = approved_item(status="ready",
                             blocked_by=["platform:blocker:v1"])
        result = reconcile_approved_plan([blocker, item], now=self.NOW)
        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["ready_items"], [])
        self.assertEqual(len(result["blocked_items"]), 1)
        self.assertEqual(
            result["blocked_items"][0]["unsatisfied_blocked_by"],
            ["platform:blocker:v1"])
        snap = build_snapshot(
            "agent-status: seq=720\nDev-Platform: state:idle;\n",
            [{"role": "platform", "status": "ready",
              "work_key": item["work_key"],
              "blocked_by": ["platform:blocker:v1"]},
             {"role": "platform", "status": "working",
              "work_key": "platform:blocker:v1"}],
            [])
        self.assertEqual(evaluate(snap, {})["alerts"], [])

    def test_ready_when_blocker_terminal_or_satisfied(self):
        blocker = approved_item(
            work_key="platform:blocker:v1", status="done",
            review_at="2026-12-25T00:00:00+07:00")
        item = approved_item(status="ready",
                             blocked_by=["platform:blocker:v1"])
        result = reconcile_approved_plan([blocker, item], now=self.NOW)
        self.assertEqual([i["work_key"] for i in result["ready_items"]],
                         ["platform:poc3-do-coordinator:v1"])
        explicit = approved_item(
            status="ready",
            blocked_by=[{"work_key": "external:gate:v1",
                         "satisfied": True}])
        result = reconcile_approved_plan([explicit], now=self.NOW)
        self.assertEqual(len(result["ready_items"]), 1)
        unknown = approved_item(status="ready",
                                blocked_by=["external:unknown:v1"])
        result = reconcile_approved_plan([unknown], now=self.NOW)
        self.assertEqual(result["ready_items"], [])

    def test_missing_owner_fails_safe_with_code(self):
        # Case 3: thiếu owner.
        item = approved_item(status="ready")
        del item["owner"]
        codes = [e["code"] for e in validate_queue_item(item)]
        self.assertIn("missing_owner", codes)
        result = reconcile_approved_plan([item], now=self.NOW)
        self.assertFalse(result["valid"])
        self.assertEqual(result["ready_items"], [])

    def test_missing_deadline_and_review_fails_safe(self):
        # Case 4: thiếu deadline/review_at; invalid values too.
        item = approved_item(status="ready")
        del item["review_at"]
        codes = [e["code"] for e in validate_queue_item(item)]
        self.assertIn("missing_deadline_or_review_at", codes)
        bad = approved_item(status="ready", review_at="not-a-date")
        codes = [e["code"] for e in validate_queue_item(bad)]
        self.assertIn("invalid_review_at", codes)
        result = reconcile_approved_plan([item], now=self.NOW)
        self.assertFalse(result["valid"])
        self.assertEqual(result["stale_alerts"], [])

    def test_stale_approved_item_alerts_once_deduped(self):
        # Case 5: approved past review_at, never assigned -> stale.
        result = reconcile_approved_plan([approved_item()],
                                         now=self.NOW)
        self.assertEqual(len(result["stale_alerts"]), 1)
        alert = result["stale_alerts"][0]
        self.assertEqual(alert["kind"], "approved_plan_stale")
        self.assertEqual(alert["due_field"], "review_at")
        again = reconcile_approved_plan([approved_item()],
                                        now=self.NOW,
                                        state=result["state"])
        self.assertEqual(again["stale_alerts"], [])
        # Assigned or done approved work is not stale, and a future
        # review_at is not stale either.
        for status in ("assigned", "claimed", "working", "done"):
            with self.subTest(status=status):
                result = reconcile_approved_plan(
                    [approved_item(status=status)], now=self.NOW)
                self.assertEqual(result["stale_alerts"], [])
        future = approved_item(
            review_at="2026-12-25T00:00:00+07:00")
        result = reconcile_approved_plan([future], now=self.NOW)
        self.assertEqual(result["stale_alerts"], [])

    def test_duplicate_work_key_rejected(self):
        # Case 6: duplicate work_key -> neither copy is ready.
        item = approved_item(status="ready")
        result = reconcile_approved_plan([item, dict(item)],
                                         now=self.NOW)
        self.assertFalse(result["valid"])
        self.assertIn("duplicate_work_key",
                      [e["code"] for e in result["errors"]])
        self.assertEqual(result["ready_items"], [])

    def test_malformed_queue_fails_safe(self):
        # Case 7: malformed queue/approved/items never alert.
        for queue in ("not-a-queue", 42, {"no_list": 1},
                      ["not-an-object"], [approved_item(
                          status="ready", blocked_by="oops")],
                      [approved_item(status="ready",
                                     evidence_gate="")],
                      [approved_item(status="mystery")]):
            with self.subTest(queue=str(queue)[:40]):
                result = reconcile_approved_plan(queue, now=self.NOW)
                self.assertFalse(result["valid"])
                self.assertEqual(result["ready_items"], [])
                self.assertEqual(result["stale_alerts"], [])
        result = reconcile_approved_plan(
            [], approved="not-a-plan", now=self.NOW)
        self.assertFalse(result["valid"])
        self.assertEqual(result["dropped_alerts"], [])

    def test_duplicate_or_invalid_blocker_never_satisfies(self):
        # F1 (QA FAIL PR #192): a duplicate blocker (done+working, in
        # either order) or a schema-invalid done blocker must not
        # satisfy blocked_by, in the gate or the adapter.
        main = approved_item(work_key="main:v1", status="ready",
                             blocked_by=["dep:v1"])
        done = approved_item(work_key="dep:v1", status="done",
                             review_at="2026-12-25T00:00:00+07:00")
        working = approved_item(work_key="dep:v1", status="working",
                                review_at="2026-12-25T00:00:00+07:00")
        for deps in ([done, working], [working, done]):
            with self.subTest(order=[d["status"] for d in deps]):
                result = reconcile_approved_plan(
                    [main, *deps], now=self.NOW)
                self.assertFalse(result["valid"])
                self.assertEqual(result["ready_items"], [])
                self.assertEqual(
                    result["blocked_items"][0]
                    ["unsatisfied_blocked_by"], ["dep:v1"])
                adapter = idle_guard.normalize_queue([
                    {"role": "platform", "status": "ready",
                     "work_key": "main:v1", "blocked_by": ["dep:v1"]},
                    *deps])
                self.assertFalse(adapter[0]["ready"])
        invalid_dep = {"work_key": "dep:v1", "status": "done"}
        result = reconcile_approved_plan([main, invalid_dep],
                                         now=self.NOW)
        self.assertFalse(result["valid"])
        self.assertEqual(result["ready_items"], [])
        # Adapter form of the same invalid blocker: it carries an
        # owner (so the adapter can read the queue at all) but is
        # still schema-invalid (no blocked_by/deadline/evidence_gate),
        # so it must not satisfy blocked_by there either.  The
        # owner-less form above fails safe in the adapter instead:
        # normalize_queue raises and no idle alert is produced.
        adapter = idle_guard.normalize_queue([
            {"role": "platform", "status": "ready",
             "work_key": "main:v1", "blocked_by": ["dep:v1"]},
            {"work_key": "dep:v1", "status": "done",
             "owner": "platform"}])
        self.assertFalse(adapter[0]["ready"])
        with self.assertRaises(ValueError):
            idle_guard.normalize_queue([
                {"role": "platform", "status": "ready",
                 "work_key": "main:v1", "blocked_by": ["dep:v1"]},
                invalid_dep])
        # An explicit satisfied entry cannot override a duplicate
        # referenced record either.
        explicit = approved_item(
            work_key="main:v1", status="ready",
            blocked_by=[{"work_key": "dep:v1", "satisfied": True}])
        result = reconcile_approved_plan(
            [explicit, done, working], now=self.NOW)
        self.assertEqual(result["ready_items"], [])

    def test_invalid_or_duplicate_queue_copy_does_not_suppress(self):
        # F2: only a unique schema-valid queue copy suppresses the
        # stale/dropped alerts of an approved item.
        approved = [approved_item()]
        invalid_copy = [{"work_key": approved[0]["work_key"],
                         "status": "assigned"}]
        result = reconcile_approved_plan(invalid_copy,
                                         approved=approved,
                                         now=self.NOW)
        self.assertFalse(result["valid"])
        self.assertEqual(len(result["stale_alerts"]), 1)
        self.assertEqual(len(result["dropped_alerts"]), 1)
        duplicate_copies = [approved_item(status="assigned"),
                            approved_item(status="approved")]
        result = reconcile_approved_plan(duplicate_copies,
                                         approved=approved,
                                         now=self.NOW)
        self.assertFalse(result["valid"])
        self.assertIn("duplicate_work_key",
                      [e["code"] for e in result["errors"]])
        self.assertEqual(len(result["stale_alerts"]), 1)
        self.assertEqual(len(result["dropped_alerts"]), 1)
        # A canonical assigned copy still suppresses both alerts.
        result = reconcile_approved_plan(
            [approved_item(status="assigned")], approved=approved,
            now=self.NOW)
        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["stale_alerts"], [])
        self.assertEqual(result["dropped_alerts"], [])

    def test_invalid_now_and_field_types_fail_closed(self):
        # F3: malformed now -> invalid_now and no stale/dropped alert
        # computed against the system clock; owner / evidence_gate
        # name/id/kind must be non-empty strings.
        for bad_now in ("not-a-time", True):
            with self.subTest(now=bad_now):
                result = reconcile_approved_plan(
                    [], approved=[approved_item()], now=bad_now)
                self.assertFalse(result["valid"])
                self.assertIn("invalid_now",
                              [e["code"] for e in result["errors"]])
                self.assertEqual(result["stale_alerts"], [])
                self.assertEqual(result["dropped_alerts"], [])
        for overrides, code in (
                ({"owner": {"name": "platform"}}, "invalid_owner"),
                ({"owner": 123}, "invalid_owner"),
                ({"evidence_gate": {"name": 123}},
                 "invalid_evidence_gate"),
                ({"evidence_gate": {"id": ["gate"]}},
                 "invalid_evidence_gate")):
            with self.subTest(overrides=str(overrides)):
                item = approved_item(status="ready", **overrides)
                codes = [e["code"]
                         for e in validate_queue_item(item)]
                self.assertIn(code, codes)
                result = reconcile_approved_plan([item],
                                                 now=self.NOW)
                self.assertEqual(result["ready_items"], [])

    def test_reconcile_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reconcile.json"
            path.write_text(json.dumps({
                "queue": [], "approved": [approved_item()],
                "now": self.NOW}), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, idle_guard.__file__,
                 "--reconcile", str(path)],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 10, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(len(payload["dropped_alerts"]), 1)
            path.write_text("{not json", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, idle_guard.__file__,
                 "--reconcile", str(path)],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertFalse(json.loads(proc.stdout)["valid"])

    def test_reconciliation_overhead_measurable_no_network(self):
        result = reconcile_approved_plan([approved_item()],
                                         now=self.NOW)
        self.assertGreaterEqual(result["overhead_ms"], 0)
        self.assertLess(result["overhead_ms"], 50)
        source = Path(idle_guard.__file__).read_text(encoding="utf-8")
        for marker in ("urllib", "requests", "http.client", "socket"):
            self.assertNotIn(marker, source)


class IdleWithBacklogGateTest(unittest.TestCase):
    """Issue #141 2026-12-26: idle team + backlog must not read as
    healthy silence (03:40-06:26 incident)."""

    ROLES = ("gameplay", "presentation", "platform", "qa", "content")

    def backlog(self, role="content", **overrides):
        item = {"role": role, "status": "approved",
                "work_key": "%s:backlog-next:v1" % role,
                "event_id": "%s-backlog-next-20261226" % role,
                "blocked_by": [],
                "target_files": ["tools/%s_next.py" % role],
                "deadline": "2026-12-26T12:00:00+07:00",
                "evidence_gate": "qa-verdict-exact-head"}
        item.update(overrides)
        return item

    def snap(self, backlog, roles=None, **overrides):
        base = {"status_seq": 1115,
                "roles": roles or {r: {"state": "idle", "idle_since":
                                       "2026-12-26T03:40:00+07:00"}
                                   for r in self.ROLES},
                "backlog": backlog, "active_assignments": []}
        base.update(overrides)
        return base

    def test_replay_0340_fires_at_threshold_not_0626(self):
        replay = idle_guard.replay_idle_with_backlog_incident()
        self.assertEqual(replay["threshold_seconds"], 900)
        self.assertEqual(replay["before_threshold_actions"], [])
        self.assertEqual(len(replay["at_threshold_actions"]), 5)
        for action in replay["at_threshold_actions"]:
            self.assertEqual(action["idle_seconds"], 900)
            self.assertEqual(action["kind"], "idle_with_backlog_alert")
            self.assertTrue(action["deadline"])
            self.assertTrue(action["next_review_at"])
        self.assertEqual(replay["repeat_actions"], [])
        self.assertEqual(replay["negative_actions"], [])
        self.assertEqual(len(replay["duplicate_classifications"]), 1)

    def test_idle_below_threshold_waits_with_review_time(self):
        result = idle_guard.evaluate_idle_with_backlog(
            self.snap([self.backlog()]), {},
            now="2026-12-26T03:50:00+07:00")
        self.assertEqual(result["actions"], [])
        obs = [o for o in result["observations"]
               if o["role"] == "content"][0]
        self.assertEqual(obs["result"], "idle_below_threshold")
        self.assertTrue(obs["next_review_at"].endswith("+00:00"))

    def test_blocked_and_awaiting_human_are_legitimate_silence(self):
        result = idle_guard.evaluate_idle_with_backlog(
            self.snap([
                self.backlog(blocked_by=["content:missing:v1"]),
                self.backlog(role="platform", awaiting_human=True)]),
            {}, now="2026-12-26T06:26:00+07:00")
        self.assertEqual(result["actions"], [])
        by_role = {o["role"]: o for o in result["observations"]}
        self.assertEqual(
            by_role["content"]["result"],
            "legitimate_silence_no_ready_backlog")
        self.assertIn("blocked",
                      by_role["content"]["backlog_reasons"])
        self.assertIn("awaiting_human",
                      by_role["platform"]["backlog_reasons"])
        for obs in result["observations"]:
            if obs["result"].startswith("legitimate_silence"):
                self.assertTrue(obs["next_review_at"])

    def test_duplicate_active_event_work_and_files_rejected(self):
        for active in (
                {"event_id": "content-backlog-next-20261226"},
                {"work_key": "content:backlog-next:v1"},
                {"target_files": ["tools/content_next.py"]}):
            with self.subTest(active=active):
                result = idle_guard.evaluate_idle_with_backlog(
                    self.snap([self.backlog()],
                              active_assignments=[
                                  {"role": "content",
                                   "state": "working", **active}]),
                    {}, now="2026-12-26T06:26:00+07:00")
                self.assertEqual(result["actions"], [])
                self.assertEqual(
                    result["classifications"][0]["classification"],
                    "duplicate_active")

    def test_idle_since_tracked_in_state_and_cleared_when_active(self):
        roles = {"content": "idle"}
        first = idle_guard.evaluate_idle_with_backlog(
            self.snap([self.backlog()], roles=roles), {},
            now="2026-12-26T03:40:00+07:00")
        self.assertEqual(first["actions"], [])
        self.assertIn("content", first["state"]["idle_since"])
        second = idle_guard.evaluate_idle_with_backlog(
            self.snap([self.backlog()], roles=roles),
            first["state"], now="2026-12-26T03:55:00+07:00")
        self.assertEqual(len(second["actions"]), 1)
        active = idle_guard.evaluate_idle_with_backlog(
            self.snap([self.backlog()],
                      roles={"content": "working"}),
            second["state"], now="2026-12-26T04:00:00+07:00")
        self.assertEqual(active["actions"], [])
        self.assertNotIn("content", active["state"]["idle_since"])

    def test_invalid_threshold_and_now_fail_closed(self):
        for kwargs in ({"threshold_seconds": 901},
                       {"threshold_seconds": True},
                       {"threshold_seconds": 0},
                       {"poll_interval_seconds": float("nan")},
                       {"now": "not-a-time"}):
            with self.subTest(kwargs=kwargs):
                now = kwargs.pop("now", "2026-12-26T06:26:00+07:00")
                result = idle_guard.evaluate_idle_with_backlog(
                    self.snap([self.backlog()]), {}, now=now, **kwargs)
                self.assertFalse(result["valid"])
                self.assertEqual(result["actions"], [])

    def test_stale_seq_and_producer_idle_backlog_surface(self):
        stale = idle_guard.evaluate_idle_with_backlog(
            self.snap([self.backlog()]),
            {"status_seq_watermark": 2000},
            now="2026-12-26T06:26:00+07:00")
        self.assertTrue(stale["stale"])
        self.assertEqual(stale["actions"], [])
        status = ("agent-status: seq=1115\n"
                  "Character/Content: state:idle; assigned:#141\n")
        payload = queue_producer.produce_queue(
            status, [], [self.backlog()])
        idle_backlog = payload["surface"]["idle_backlog"]
        self.assertEqual(idle_backlog["idle_roles"], ["content"])
        self.assertEqual(idle_backlog["ready_by_role"]["content"], 1)
        self.assertEqual(payload["queue"][0]["blocked_by"], [])
        self.assertFalse(payload["queue"][0]["awaiting_human"])

    def test_idle_backlog_cli_exit_codes_and_overhead(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gate.json"
            path.write_text(json.dumps({
                "snapshot": self.snap([self.backlog()]),
                "now": "2026-12-26T03:55:00+07:00"}),
                encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, idle_guard.__file__,
                 "--idle-backlog", str(path)],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 10, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(len(payload["actions"]), 1)
            self.assertGreaterEqual(payload["overhead_ms"], 0)
            self.assertLess(payload["overhead_ms"], 50)
            path.write_text("{not json", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, idle_guard.__file__,
                 "--idle-backlog", str(path)],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2, proc.stderr)


class IdleBacklogFaultF1F4Tests(unittest.TestCase):
    def snap(self, backlog):
        return {"status_seq": 10,
                "roles": {"platform": {"state": "idle",
                          "idle_since": "2026-12-26T03:40:00+07:00"}},
                "backlog": backlog, "active_assignments": []}
    def test_f1_malformed_state_fail_closed(self):
        for st in ({"idle_since": "x"}, {"idle_since": {"platform": "bad"}},
                   {"alerted": 5}, {"status_seq_watermark": "x"}):
            r = idle_guard.evaluate_idle_with_backlog(
                self.snap([]), state=st, now="2026-12-26T04:00:00+07:00")
            self.assertFalse(r["valid"]); self.assertEqual(r["actions"], [])
    def test_f2_unknown_ready_not_silence(self):
        r = idle_guard.evaluate_idle_with_backlog(self.snap(
            [{"role": "mystery", "status": "approved", "work_key": "k1",
              "blocked_by": [], "target_files": []}]),
            now="2026-12-26T04:00:00+07:00")
        self.assertEqual(r["classifications"][0]["classification"], "invalid")
    def test_f3_poll_cap(self):
        r = idle_guard.evaluate_idle_with_backlog(
            self.snap([]), now="2026-12-26T04:00:00+07:00",
            poll_interval_seconds=315360000)
        self.assertFalse(r["valid"])
    def test_f4_target_files_string_invalid(self):
        r = idle_guard.evaluate_idle_with_backlog(self.snap(
            [{"role": "platform", "status": "approved", "work_key": "k2",
              "blocked_by": [], "target_files": "tools/x.py"}]),
            now="2026-12-26T04:00:00+07:00")
        self.assertEqual(r["classifications"][0]["classification"], "invalid")
        self.assertEqual(r["actions"], [])


if __name__ == "__main__":
    unittest.main()
