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

from tools.lead_automation import idle_guard
from tools.lead_automation.idle_guard import (
    build_snapshot, evaluate, normalize_state, parse_status_body,
    run_adapter)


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



# --- Queue producer + wiring contract (Lead work order 8015789036) ---
# PR #177 merged the adapter, but the deployed hook had no real queue
# file/shape, so the guard stayed inert.  queue_producer.py derives
# next-queue.json mechanically from STATUS + expectations + the
# approved queue / machine queue-item lines; prose never becomes ready
# work and gated trial/pilot/breaker work is never false-ready.

from tools.lead_automation import queue_producer
from tools.lead_automation.queue_producer import produce_queue, run_producer

PRODUCER_STATUS = """updated: 2026-12-24T08:35:51+07:00
main: 89a45e4
open_PRS: 0
agent-status: seq=648 g=0 p=0 t=14748 q=0 c=0 l=0

Dev-Gameplay: state:done-sync-agent-bell-v131; assigned:#141; work_key:gameplay-sync:agent-bell:v1.3.1:191aa5b
Dev-Presentation: state:done-pr178-merged; assigned:#141
Dev-Platform: state:done-idle-guard-adapter; assigned:#141; event_id:platform-idle-guard-adapter-20261224; work_key:platform:idle-guard:adapter:v1; exception:process-fail-pilot-fail-breaker-gate; next:wait-assignment
QA: state:idle; assigned:none; next:wait-assignment
Character/Content: state:done-sync-agent-bell-v131; assigned:#141
Lead: state:production; next:platform-heartbeat-done-0945
"""

APPROVED_QUEUE = {"queue": [
    {"role": "platform", "state": "ready",
     "work_key": "platform:next:v1", "event_id": "ev-next",
     "issue": 141},
    {"role": "qa", "state": "ready",
     "work_key": "qa:pilot-measure:v1", "event_id": "ev-pilot"},
    {"role": "qa", "state": "ready",
     "work_key": "qa:trial-connection:v1", "event_id": "ev-trial"},
    {"role": "platform", "state": "ready",
     "work_key": "platform:breaker-rearm:v1", "event_id": "ev-breaker"},
    {"role": "qa", "state": "ready", "work_key": "qa:verdict:v1",
     "blocked_by": [{"kind": "merge", "ref": "pr-1",
                     "unblock_condition": "merged"}]},
    {"role": "platform", "state": "blocked",
     "work_key": "platform:later:v1"},
    {"state": "ready", "work_key": "no-role:v1"},
    {"role": "platform", "state": "ready",
     "work_key": "platform:next:v1", "event_id": "ev-duplicate"},
]}


def produced_by_work_key(payload):
    return {item["work_key"]: item for item in payload["queue"]}


class QueueProducerTest(unittest.TestCase):
    def test_approved_ready_deterministic_dedupe_and_warnings(self):
        payload = produce_queue(PRODUCER_STATUS, [],
                                APPROVED_QUEUE)
        again = produce_queue(PRODUCER_STATUS, [], APPROVED_QUEUE)
        self.assertEqual(payload, again)
        self.assertEqual(payload["status_seq"], 648)
        items = produced_by_work_key(payload)
        ready = items["platform:next:v1"]
        self.assertEqual(ready["status"], "ready")
        self.assertEqual(ready["role"], "platform")
        self.assertEqual(ready["event_id"], "ev-next")
        self.assertEqual(
            [i["work_key"] for i in payload["queue"]].count(
                "platform:next:v1"), 1)
        self.assertTrue(any("no role" in w
                            for w in payload["warnings"]))
        self.assertTrue(any("duplicate work_key" in w
                            for w in payload["warnings"]))
        self.assertEqual(items["platform:later:v1"]["status"],
                         "blocked")

    def test_gated_trial_pilot_breaker_never_false_ready(self):
        items = produced_by_work_key(
            produce_queue(PRODUCER_STATUS, [], APPROVED_QUEUE))
        for work_key in ("qa:pilot-measure:v1",
                         "qa:trial-connection:v1",
                         "platform:breaker-rearm:v1"):
            self.assertEqual(items[work_key]["status"], "gated",
                             work_key)
            self.assertEqual(items[work_key]["reason"],
                             "gate_not_cleared")
        self.assertEqual(items["qa:verdict:v1"]["status"], "blocked")
        self.assertEqual(items["qa:verdict:v1"]["reason"],
                         "blocked_by")
        cleared = produce_queue(PRODUCER_STATUS, [], {"queue": [
            {"role": "qa", "state": "ready",
             "work_key": "qa:pilot-measure:v1",
             "gate_cleared": True}]})
        self.assertEqual(cleared["queue"][0]["status"], "ready")

    def test_active_expectation_or_status_work_not_ready_again(self):
        expectations = [{"role": "platform", "state": "working",
                         "work_key": "platform:next:v1",
                         "event_id": "ev-next"}]
        items = produced_by_work_key(produce_queue(
            PRODUCER_STATUS, expectations, APPROVED_QUEUE))
        self.assertEqual(items["platform:next:v1"]["status"],
                         "assigned")
        working_status = PRODUCER_STATUS.replace(
            "state:done-idle-guard-adapter; assigned:#141; "
            "event_id:platform-idle-guard-adapter-20261224; "
            "work_key:platform:idle-guard:adapter:v1",
            "state:working-next; assigned:#141; "
            "event_id:ev-next; work_key:platform:next:v1")
        items = produced_by_work_key(produce_queue(
            working_status, [], APPROVED_QUEUE))
        self.assertEqual(items["platform:next:v1"]["status"],
                         "assigned")

    def test_roadmap_prose_never_ready_machine_line_parsed(self):
        roadmap = (
            "Pilot >=20 assignments, trial unknown, breaker gate: "
            "QA measurement gated tới khi đủ 6/6 ready.\n"
            "- queue-item: role=qa; state=ready; "
            "work_key=qa:roadmap:v1; issue=141\n")
        payload = produce_queue(PRODUCER_STATUS, [], None, roadmap)
        self.assertEqual(len(payload["queue"]), 1)
        self.assertEqual(payload["queue"][0]["work_key"],
                         "qa:roadmap:v1")
        self.assertEqual(payload["queue"][0]["status"], "ready")
        prose_only = produce_queue(
            PRODUCER_STATUS, [], None,
            "Dev-Platform ready làm pilot ngay khi breaker mở.\n")
        self.assertEqual(prose_only["queue"], [])

    def test_status_ready_line_derived_idle_wait_assignment_not(self):
        ready_status = PRODUCER_STATUS.replace(
            "QA: state:idle; assigned:none; next:wait-assignment",
            "QA: state:ready-verdict; assigned:#141; "
            "event_id:qa-verdict-next; work_key:qa:verdict:next:v1")
        items = produced_by_work_key(
            produce_queue(ready_status, [], None))
        self.assertEqual(items["qa:verdict:next:v1"]["status"],
                         "ready")
        self.assertEqual(items["qa:verdict:next:v1"]["source"],
                         "status")
        idle_payload = produce_queue(PRODUCER_STATUS, [], None)
        self.assertEqual(idle_payload["queue"], [])

    def test_malformed_inputs_fail_safe_and_preserve_out_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            status = tmp / "STATUS.txt"
            out = tmp / "next-queue.json"
            out.write_text('{"queue": ["previous-good"]}\n',
                           encoding="utf-8")
            status.write_text("garbage, no seq\n", encoding="utf-8")
            payload, code = run_producer(str(status),
                                         out_file=str(out))
            self.assertEqual(code, 0)
            self.assertIn("error", payload)
            self.assertEqual(out.read_text(encoding="utf-8"),
                             '{"queue": ["previous-good"]}\n')
            status.write_text(PRODUCER_STATUS, encoding="utf-8")
            approved = tmp / "approved.json"
            approved.write_text("{corrupt", encoding="utf-8")
            payload, code = run_producer(
                str(status), approved_queue_file=str(approved),
                out_file=str(out))
            self.assertEqual(code, 0)
            self.assertIn("error", payload)
            self.assertEqual(out.read_text(encoding="utf-8"),
                             '{"queue": ["previous-good"]}\n')

    def test_dry_run_does_not_write_and_write_is_atomic_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            status = tmp / "STATUS.txt"
            approved = tmp / "approved.json"
            out = tmp / "next-queue.json"
            status.write_text(PRODUCER_STATUS, encoding="utf-8")
            approved.write_text(json.dumps(APPROVED_QUEUE),
                                encoding="utf-8")
            payload, code = run_producer(
                str(status), approved_queue_file=str(approved),
                out_file=str(out), dry_run=True)
            self.assertEqual(code, 0)
            self.assertFalse(out.exists())
            payload, code = run_producer(
                str(status), approved_queue_file=str(approved),
                out_file=str(out))
            self.assertEqual(code, 0)
            written = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(written, payload)
            self.assertEqual(list(tmp.glob("*.tmp")), [])


class QueueProducerWiringTest(unittest.TestCase):
    """Producer output feeds the adapter exactly as the deployed
    hook will: two consecutive polls -> alert exit 10; active role
    or active expectation -> silence."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.status = tmp / "STATUS.txt"
        self.approved = tmp / "approved.json"
        self.queue = tmp / "next-queue.json"
        self.expectations = tmp / "expectations.json"
        self.state = tmp / "idle-guard-state.json"
        self.approved.write_text(json.dumps(APPROVED_QUEUE),
                                 encoding="utf-8")
        self.expectations.write_text("[]", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def poll(self, body, now):
        self.status.write_text(body, encoding="utf-8")
        payload, code = run_producer(
            str(self.status),
            expectations_file=str(self.expectations),
            approved_queue_file=str(self.approved),
            out_file=str(self.queue))
        self.assertEqual(code, 0)
        self.assertNotIn("error", payload)
        return run_adapter(str(self.status), queue_file=str(self.queue),
                           expectations_file=str(self.expectations),
                           state_file=str(self.state), now=now)

    def test_two_polls_alert_exit_10_gated_items_silent(self):
        first_payload, first_code = self.poll(PRODUCER_STATUS, 1000.0)
        self.assertEqual((first_payload["alerts"], first_code),
                         ([], 0))
        payload, code = self.poll(PRODUCER_STATUS, 1060.0)
        self.assertEqual(code, 10)
        self.assertEqual(len(payload["alerts"]), 1)
        self.assertEqual(payload["alerts"][0]["work_key"],
                         "platform:next:v1")

    def test_working_role_and_active_expectation_silence(self):
        working = PRODUCER_STATUS.replace(
            "state:done-idle-guard-adapter",
            "state:working-idle-guard-queue-wiring")
        for now in (1000.0, 1060.0):
            payload, code = self.poll(working, now)
            self.assertEqual((payload["alerts"], code), ([], 0))
        self.expectations.write_text(json.dumps([
            {"role": "platform", "state": "working",
             "work_key": "platform:other:v1"}]), encoding="utf-8")
        for now in (2000.0, 2060.0):
            payload, code = self.poll(PRODUCER_STATUS, now)
            self.assertEqual((payload["alerts"], code), ([], 0))

    def test_producer_cli_exit_0_and_single_json_object(self):
        self.status.write_text(PRODUCER_STATUS, encoding="utf-8")
        result = subprocess.run(
            [sys.executable, queue_producer.__file__,
             "--status-file", str(self.status),
             "--approved-queue", str(self.approved),
             "--out", str(self.queue)],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status_seq"], 648)
        self.assertTrue(self.queue.exists())

if __name__ == "__main__":
    unittest.main()
