#!/usr/bin/env python3
"""Fault-injection tests for supervisor.py (Issue #259).

Covers: duplicate supervisor, stale/stranger PID (never killed),
corrupt status/sentinel state fail-closed, crash-loop budget with
backoff, timeout rearm, duplicate/invalid-state child no-restart,
network error_budget bounded restart, kill and kill -9 of the child,
kill -9 of the supervisor with a verified orphan child, watchdog
guard race (empty cmdline after Popen retries then fail-closed),
recovery
seeding after sentinel-state deletion (token changed in downtime
wakes exactly once, unchanged token does not replay), pending event
advanced during downtime, atomic status fields/heartbeat bound,
trace records, systemd unit and check-status. No network, no secret.
"""
import json, os, signal, subprocess, sys, tempfile, threading, time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import supervisor as sup_mod

CHILD = r"""
import json, os, sys, time
counter_path, behavior_path = sys.argv[1], sys.argv[2]
try:
    n = int(open(counter_path).read())
except Exception:
    n = 0
n += 1
open(counter_path, "w").write(str(n))
behaviors = json.load(open(behavior_path))
action = behaviors[min(n - 1, len(behaviors) - 1)]
if action == "event":
    print(json.dumps({"result": "event", "key": "platform|222"})); sys.exit(0)
if action == "timeout":
    print(json.dumps({"result": "no_event_timeout"})); sys.exit(3)
if action == "duplicate":
    print(json.dumps({"result": "duplicate_sentinel"})); sys.exit(4)
if action == "invalid":
    print(json.dumps({"result": "error_budget",
                      "error_kind": "invalid_state"})); sys.exit(5)
if action == "network":
    print(json.dumps({"result": "error_budget",
                      "error_kind": "network"})); sys.exit(5)
if action == "crash":
    sys.exit(7)
if action == "sleep":
    time.sleep(30); sys.exit(0)
if action == "baseline_event":
    # Mimic sentinel: wake iff current token != persisted baseline.
    state_dir, token = sys.argv[3], sys.argv[4]
    state_path = os.path.join(state_dir, "sentinel-platform.json")
    state = json.load(open(state_path))
    key = "platform|" + token
    if state.get("baseline") == key:
        print(json.dumps({"result": "no_event_timeout"})); sys.exit(3)
    state["baseline"] = key
    json.dump(state, open(state_path, "w"))
    print(json.dumps({"result": "event", "key": key})); sys.exit(0)
sys.exit(9)
"""


class SupervisorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.counter = os.path.join(self.dir, "counter")
        self.behavior = os.path.join(self.dir, "behavior.json")

    def tearDown(self):
        self.tmp.cleanup()

    def child_cmd(self, behaviors, extra=()):
        with open(self.behavior, "w") as f:
            json.dump(behaviors, f)
        return [sys.executable, "-c", CHILD, self.counter, self.behavior,
                *extra]

    def make(self, behaviors, extra=(), **kw):
        kw.setdefault("heartbeat_s", 0.05)
        kw.setdefault("backoff_base_s", 0.01)
        kw.setdefault("backoff_cap_s", 0.05)
        kw.setdefault("restart_delay_s", 0.01)
        return sup_mod.Supervisor(
            "platform", self.dir,
            child_cmd=self.child_cmd(behaviors, extra), **kw)

    def runs(self):
        try:
            with open(self.counter) as f:
                return int(f.read())
        except Exception:
            return 0

    def status(self):
        with open(os.path.join(
                self.dir, "supervisor-platform.status.json")) as f:
            return json.load(f)

    def trace_events(self):
        path = os.path.join(self.dir, "supervisor-platform.trace.jsonl")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [json.loads(line) for line in f if line.strip()]

    def write_status(self, **over):
        # Full frozen writer contract (write_status emits exactly
        # STATUS_FIELDS); strict validation rejects partial status.
        status = {"schema": "sentinel-supervisor-status-v1",
                  "role": "platform", "pid": 99999999, "child_pid": None,
                  "started_at": "2026-12-27T16:00:00+07:00",
                  "heartbeat_at": "2026-12-27T16:00:00+07:00",
                  "heartbeat_count": 1, "last_poll_at": None,
                  "state": "running", "restart_count": 0,
                  "crash_restart_count": 0, "last_error": None,
                  "last_exit_code": None, "overhead_ms": 1.0,
                  "overhead_max_ms": 1.0,
                  "baseline": sup_mod.baseline_info("platform|111", 10)}
        status.update(over)
        with open(os.path.join(
                self.dir, "supervisor-platform.status.json"), "w") as f:
            json.dump(status, f)
        return status

    def write_sentinel_state(self, baseline="platform|111", seq=10):
        with open(os.path.join(self.dir, "sentinel-platform.json"), "w") as f:
            json.dump({"seen": [baseline], "etags": {}, "baseline": baseline,
                       "metrics": {}, "heads": {}, "status_title": "",
                       "max_seq": seq, "recent_events": {},
                       "pending_reset": None}, f)

    # -- basic lifecycle -------------------------------------------------
    def test_event_stops_and_status_fields(self):
        self.write_sentinel_state()
        code, payload = self.make(["event"]).run()
        self.assertEqual(code, 0)
        self.assertEqual(payload["result"], "event")
        self.assertEqual(self.runs(), 1)
        st = self.status()
        for field in ("role", "pid", "started_at", "heartbeat_at",
                      "last_poll_at", "baseline", "state",
                      "restart_count", "last_error", "overhead_ms"):
            self.assertIn(field, st)
        self.assertEqual(st["state"], "event")
        self.assertEqual(st["baseline"]["key"], "platform|111")
        self.assertEqual(st["baseline"]["seq"], 10)
        self.assertTrue(st["baseline"]["token_present"])
        self.assertIsNotNone(st["overhead_ms"])
        self.assertFalse([n for n in os.listdir(self.dir) if ".tmp." in n])
        events = [t["event"] for t in self.trace_events()]
        self.assertIn("start", events)
        self.assertIn("stop", events)

    def test_timeout_rearms_then_event(self):
        code, payload = self.make(["timeout", "timeout", "event"]).run()
        self.assertEqual((code, payload["result"]), (0, "event"))
        self.assertEqual(self.runs(), 3)
        self.assertEqual(payload["restart_count"], 2)

    def test_restart_on_event_mode_keeps_supervising(self):
        code, payload = self.make(
            ["event", "event"], restart_on_event=True, max_cycles=2).run()
        self.assertEqual(code, 0)
        self.assertEqual(self.runs(), 2)
        self.assertEqual(payload["restart_count"], 1)

    def test_duplicate_and_invalid_child_fail_closed_no_restart(self):
        code, payload = self.make(["duplicate", "event"]).run()
        self.assertEqual(code, 4)
        self.assertEqual(payload["reason"], "duplicate_sentinel_child")
        self.assertEqual(self.runs(), 1)
        os.remove(self.counter)
        code, payload = self.make(["invalid", "event"]).run()
        self.assertEqual(code, 5)
        self.assertEqual(payload["reason"], "invalid_sentinel_state")
        self.assertEqual(self.runs(), 1)

    def test_crash_loop_budget_backoff_fail_closed(self):
        started = time.monotonic()
        code, payload = self.make(["crash"], max_crash_restarts=2).run()
        self.assertEqual(code, 6)
        self.assertIn("crash_loop_budget_exceeded", payload["reason"])
        self.assertEqual(self.runs(), 3)  # initial + 2 bounded restarts
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(self.status()["state"], "fail_closed")
        self.assertIn("fail_closed",
                      [t["event"] for t in self.trace_events()])

    def test_network_error_budget_restarts_bounded_then_event(self):
        code, payload = self.make(["network", "network", "event"]).run()
        self.assertEqual((code, payload["result"]), (0, "event"))
        self.assertEqual(self.runs(), 3)
        self.assertEqual(self.status()["crash_restart_count"], 2)

    # -- singleton / identity ---------------------------------------------
    def test_duplicate_supervisor_flock(self):
        sup = self.make(["sleep"])
        result = {}
        thread = threading.Thread(
            target=lambda: result.update(code=sup.run()[0]), daemon=True)
        thread.start()
        for _ in range(100):
            if os.path.exists(os.path.join(
                    self.dir, "supervisor-platform.status.json")):
                break
            time.sleep(0.02)
        code, payload = self.make(["event"]).run()
        self.assertEqual(code, 4)
        self.assertEqual(payload["result"], "duplicate_supervisor")
        sup.stop_requested = True
        thread.join(timeout=10)
        self.assertEqual(result.get("code"), 0)

    def test_stranger_pid_fail_closed_never_killed(self):
        stranger = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            with open(os.path.join(
                    self.dir, "supervisor-platform.pid.json"), "w") as f:
                json.dump({"pid": stranger.pid, "role": "platform"}, f)
            code, payload = self.make(["event"]).run()
            self.assertEqual(code, 5)
            self.assertEqual(payload["reason"],
                             "stranger_pid_identity_mismatch")
            self.assertTrue(sup_mod.pid_alive(stranger.pid))
            self.assertEqual(self.runs(), 0)
        finally:
            stranger.kill()
            stranger.wait()

    def test_stale_pid_and_dead_status_recover(self):
        self.write_status()  # pid 99999999, dead
        with open(os.path.join(
                self.dir, "supervisor-platform.pid.json"), "w") as f:
            json.dump({"pid": 99999999, "role": "platform"}, f)
        self.write_sentinel_state()
        code, _ = self.make(["event"]).run()
        self.assertEqual(code, 0)
        reasons = [t["reason"] for t in self.trace_events()]
        self.assertIn("stale_pid_recovered", reasons)

    def test_corrupt_status_and_sentinel_state_fail_closed(self):
        with open(os.path.join(
                self.dir, "supervisor-platform.status.json"), "w") as f:
            f.write("{not json")
        code, payload = self.make(["event"]).run()
        self.assertEqual((code, payload["reason"]),
                         (5, "corrupt_supervisor_status"))
        self.assertEqual(self.runs(), 0)
        os.remove(os.path.join(self.dir, "supervisor-platform.status.json"))
        with open(os.path.join(self.dir, "sentinel-platform.json"), "w") as f:
            f.write('{"baseline": 123}')
        code, payload = self.make(["event"]).run()
        self.assertEqual((code, payload["reason"]),
                         (5, "corrupt_sentinel_state"))
        self.assertEqual(self.runs(), 0)
        # Corrupt evidence is preserved, never overwritten by seeding.
        with open(os.path.join(self.dir, "sentinel-platform.json")) as f:
            self.assertEqual(f.read(), '{"baseline": 123}')

    def test_active_watchdog_supervise_blocks_supervisor(self):
        fake_dir = os.path.join(self.dir, "fake")
        os.makedirs(fake_dir)
        with open(os.path.join(fake_dir, "watchdog.py"), "w") as f:
            f.write("import time\ntime.sleep(30)\n")
        watchdog = subprocess.Popen(
            [sys.executable, os.path.join(fake_dir, "watchdog.py")])
        try:
            with open(os.path.join(
                    self.dir, "heartbeat-platform.json"), "w") as f:
                json.dump({"role": "platform",
                           "supervisor_pid": watchdog.pid}, f)
            code, payload = self.make(["event"]).run()
            self.assertEqual(code, 5)
            self.assertEqual(payload["reason"],
                             "duplicate_watchdog_supervise_active")
            self.assertTrue(sup_mod.pid_alive(watchdog.pid))
            self.assertEqual(self.runs(), 0)
        finally:
            watchdog.kill()
            watchdog.wait()

    # -- watchdog guard race (QA FAIL PR #292, Issue #259) ----------------
    def _write_watchdog_heartbeat(self, pid):
        with open(os.path.join(
                self.dir, "heartbeat-platform.json"), "w") as f:
            json.dump({"role": "platform", "supervisor_pid": pid}, f)

    def test_watchdog_cmdline_empty_then_watchdog_blocks(self):
        # Deterministic race: cmdline reads empty right after Popen,
        # then the real watchdog identity appears within the retry
        # budget. Must fail closed as duplicate watchdog, never run.
        sleeper = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            self._write_watchdog_heartbeat(sleeper.pid)
            reads = iter(["", "",
                          "python3 watchdog.py supervise platform"])
            with mock.patch.object(
                    sup_mod, "pid_cmdline",
                    side_effect=lambda pid: next(reads)) as cmdline:
                code, payload = self.make(
                    ["event"], sleep=lambda _s: None).run()
            self.assertEqual(code, 5)
            self.assertEqual(payload["reason"],
                             "duplicate_watchdog_supervise_active")
            self.assertGreaterEqual(cmdline.call_count, 3)
            self.assertEqual(self.runs(), 0)
        finally:
            sleeper.kill()
            sleeper.wait()

    def test_watchdog_cmdline_empty_always_fails_closed(self):
        # Fresh heartbeat + live PID + cmdline still empty after the
        # bounded retry is unverified identity: exit 5, no child run,
        # process never killed.
        sleeper = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            self._write_watchdog_heartbeat(sleeper.pid)
            with mock.patch.object(
                    sup_mod, "pid_cmdline",
                    return_value="") as cmdline:
                code, payload = self.make(
                    ["event"], sleep=lambda _s: None).run()
            self.assertEqual(code, 5)
            self.assertEqual(
                payload["reason"],
                "duplicate_watchdog_identity_unverified")
            self.assertEqual(
                cmdline.call_count,
                sup_mod.WATCHDOG_CMDLINE_RETRIES + 1)
            self.assertTrue(sup_mod.pid_alive(sleeper.pid))
            self.assertEqual(self.runs(), 0)
        finally:
            sleeper.kill()
            sleeper.wait()

    def test_watchdog_cmdline_verified_non_watchdog_proceeds(self):
        # Non-empty cmdline without watchdog.py is verified PID
        # reuse / stale heartbeat: proceed as before (no regression
        # to fail-closed on every stale heartbeat).
        sleeper = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            self._write_watchdog_heartbeat(sleeper.pid)
            with mock.patch.object(
                    sup_mod, "pid_cmdline",
                    return_value="python3 something_else.py"):
                code, payload = self.make(
                    ["event"], sleep=lambda _s: None).run()
            self.assertEqual(code, 0)
            self.assertEqual(payload["result"], "event")
            self.assertEqual(self.runs(), 1)
        finally:
            sleeper.kill()
            sleeper.wait()

    def test_watchdog_real_popen_immediate_heartbeat_blocks(self):
        # Fault injection with a real just-exec'd watchdog: heartbeat
        # written immediately after Popen, when /proc cmdline may
        # still read empty. Retry must verify identity and block.
        fake_dir = os.path.join(self.dir, "fake-race")
        os.makedirs(fake_dir)
        with open(os.path.join(fake_dir, "watchdog.py"), "w") as f:
            f.write("import time\ntime.sleep(30)\n")
        watchdog = subprocess.Popen(
            [sys.executable, os.path.join(fake_dir, "watchdog.py")])
        try:
            self._write_watchdog_heartbeat(watchdog.pid)
            code, payload = self.make(["event"]).run()
            self.assertEqual(code, 5)
            self.assertIn(payload["reason"], (
                "duplicate_watchdog_supervise_active",
                "duplicate_watchdog_identity_unverified"))
            self.assertTrue(sup_mod.pid_alive(watchdog.pid))
            self.assertEqual(self.runs(), 0)
        finally:
            watchdog.kill()
            watchdog.wait()

    # -- kill fault injection ----------------------------------------------
    def _kill_child_and_expect_restart(self, sig):
        sup = self.make(["sleep", "event"])
        result = {}
        thread = threading.Thread(
            target=lambda: result.update(out=sup.run()), daemon=True)
        thread.start()
        child_pid = None
        for _ in range(200):
            try:
                child_pid = self.status().get("child_pid")
            except Exception:
                child_pid = None
            if child_pid and self.runs() >= 1:
                break
            time.sleep(0.02)
        self.assertTrue(child_pid)
        time.sleep(0.2)  # child is inside sleep, counter already written
        os.kill(child_pid, sig)
        thread.join(timeout=15)
        code, payload = result["out"]
        self.assertEqual((code, payload["result"]), (0, "event"))
        self.assertEqual(self.runs(), 2)  # missed=0: restarted, event seen
        self.assertEqual(payload["restart_count"], 1)

    def test_kill_child_restarts(self):
        self._kill_child_and_expect_restart(signal.SIGTERM)

    def test_kill9_child_restarts(self):
        self._kill_child_and_expect_restart(signal.SIGKILL)

    def test_kill9_supervisor_orphan_replaced_on_recovery(self):
        # Supervisor subprocess with a sleeping child named sentinel.py
        # so orphan identity verification can recognize it.
        fake_dir = os.path.join(self.dir, "fake")
        os.makedirs(fake_dir)
        with open(os.path.join(fake_dir, "sentinel.py"), "w") as f:
            f.write("import time, sys\n"
                    "# role platform\n"
                    "time.sleep(30)\n")
        state_dir = os.path.join(self.dir, "state")
        os.makedirs(state_dir)
        self.write_sentinel_state()
        os.rename(os.path.join(self.dir, "sentinel-platform.json"),
                  os.path.join(state_dir, "sentinel-platform.json"))
        runner = (
            "import sys; sys.path.insert(0, %r); import supervisor;"
            "sup = supervisor.Supervisor('platform', %r, child_cmd="
            "[sys.executable, %r, '--role', 'platform'],"
            " heartbeat_s=0.05); print(sup.run())"
            % (os.path.dirname(os.path.abspath(__file__)), state_dir,
               os.path.join(fake_dir, "sentinel.py")))
        proc = subprocess.Popen([sys.executable, "-c", runner],
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        status_path = os.path.join(state_dir,
                                   "supervisor-platform.status.json")
        orphan_pid = None
        for _ in range(200):
            try:
                with open(status_path) as f:
                    orphan_pid = json.load(f).get("child_pid")
            except Exception:
                orphan_pid = None
            if orphan_pid:
                break
            time.sleep(0.02)
        self.assertTrue(orphan_pid)
        proc.kill()  # kill -9 the supervisor; child is orphaned
        proc.wait(timeout=10)
        self.assertTrue(sup_mod.pid_alive(orphan_pid))
        code, payload = sup_mod.check_status("platform", state_dir)
        self.assertEqual((code, payload["result"]),
                         (3, "stale_dead_supervisor"))
        # Recovery: verified orphan replaced, fresh child sees event.
        with open(self.behavior, "w") as f:
            json.dump(["event"], f)
        sup = sup_mod.Supervisor(
            "platform", state_dir, heartbeat_s=0.05,
            backoff_base_s=0.01, restart_delay_s=0.01,
            child_cmd=[sys.executable, "-c", CHILD, self.counter,
                       self.behavior])
        code, payload = sup.run()
        self.assertEqual((code, payload["result"]), (0, "event"))
        self.assertFalse(sup_mod.pid_alive(orphan_pid))

    # -- recovery / downtime ------------------------------------------------
    def test_recovery_seed_token_changed_in_downtime_wakes_once(self):
        self.write_status()  # baseline platform|111, sentinel state deleted
        sup = self.make(["baseline_event"], extra=(self.dir, "222"))
        code, payload = sup.run()
        self.assertEqual((code, payload["result"]), (0, "event"))
        self.assertEqual(self.runs(), 1)
        with open(os.path.join(self.dir, "sentinel-platform.json")) as f:
            state = json.load(f)
        self.assertEqual(state["baseline"], "platform|222")

    def test_recovery_seed_token_unchanged_no_replay(self):
        self.write_status()
        sup = self.make(["baseline_event"], extra=(self.dir, "111"),
                        max_cycles=1)
        code, payload = sup.run()
        self.assertEqual(code, 3)
        self.assertEqual(payload["result"], "max_cycles")
        self.assertEqual(self.runs(), 1)

    def test_pending_event_advanced_in_downtime_emitted_once(self):
        self.write_status()  # status baseline 111, state running
        self.write_sentinel_state(baseline="platform|222", seq=11)
        code, payload = self.make(["crash"]).run()
        self.assertEqual(code, 0)
        self.assertTrue(payload["recovered_pending_event"])
        self.assertEqual(payload["key"], "platform|222")
        self.assertEqual(self.runs(), 0)  # child never started/absorbed

    def test_pending_event_corrupt_state_fail_closed_not_absorbed(self):
        # QA FAIL PR #292 0cf8eff: prev baseline qa|111, sentinel
        # baseline advanced to qa|222 during downtime. state=running
        # emits the pending event; garbage/missing/empty state must
        # fail closed corrupt_supervisor_status exit 5, never
        # proceed and silently absorb qa|222.
        for name, mutate in (
                ("garbage", lambda st: st.update(state="garbage")),
                ("empty", lambda st: st.update(state="")),
                ("missing", lambda st: st.pop("state"))):
            with self.subTest(case=name):
                state_dir = os.path.join(self.dir, name)
                os.makedirs(state_dir)
                status = {"schema": "sentinel-supervisor-status-v1",
                          "role": "qa", "pid": 99999999,
                          "child_pid": None,
                          "started_at": "2026-12-27T16:00:00+07:00",
                          "heartbeat_at": "2026-12-27T16:00:00+07:00",
                          "heartbeat_count": 1, "last_poll_at": None,
                          "state": "running", "restart_count": 0,
                          "crash_restart_count": 0, "last_error": None,
                          "last_exit_code": None, "overhead_ms": 1.0,
                          "overhead_max_ms": 1.0,
                          "baseline": sup_mod.baseline_info("qa|111", 10)}
                mutate(status)
                with open(os.path.join(
                        state_dir, "supervisor-qa.status.json"), "w") as f:
                    json.dump(status, f)
                with open(os.path.join(
                        state_dir, "sentinel-qa.json"), "w") as f:
                    json.dump({"seen": ["qa|222"], "etags": {},
                               "baseline": "qa|222", "metrics": {},
                               "heads": {}, "status_title": "",
                               "max_seq": 11, "recent_events": {},
                               "pending_reset": None}, f)
                sup = sup_mod.Supervisor(
                    "qa", state_dir, heartbeat_s=0.05,
                    child_cmd=self.child_cmd(["crash"]))
                code, payload = sup.run()
                self.assertEqual((code, payload["result"],
                                  payload["reason"]),
                                 (5, "fail_closed",
                                  "corrupt_supervisor_status"))
                self.assertEqual(self.runs(), 0)  # never proceeded

    def test_full_wipe_unknown_baseline_wakes_on_first_nonzero(self):
        sup = self.make(["baseline_event"], extra=(self.dir, "222"))
        code, payload = sup.run()
        self.assertEqual((code, payload["result"]), (0, "event"))
        reasons = [t["reason"] for t in self.trace_events()]
        self.assertIn("unknown_baseline_wake_on_first_nonzero", reasons)

    # -- status / unit / overhead -------------------------------------------
    def test_heartbeat_bounded_and_atomic(self):
        sup = self.make(["sleep", "event"], heartbeat_s=0.05)
        result = {}
        thread = threading.Thread(
            target=lambda: result.update(out=sup.run()), daemon=True)
        thread.start()
        time.sleep(0.3)
        st = self.status()
        self.assertGreaterEqual(st["heartbeat_count"], 2)
        self.assertLessEqual(st["heartbeat_count"], 30)
        child_pid = st["child_pid"]
        os.kill(child_pid, signal.SIGKILL)
        thread.join(timeout=15)
        self.assertEqual(result["out"][0], 0)

    def test_check_status_states(self):
        code, payload = sup_mod.check_status("platform", self.dir)
        self.assertEqual((code, payload["result"]), (3, "missing"))
        self.write_status()
        code, payload = sup_mod.check_status("platform", self.dir)
        self.assertEqual((code, payload["result"]),
                         (3, "stale_dead_supervisor"))
        with open(os.path.join(
                self.dir, "supervisor-platform.status.json"), "w") as f:
            f.write("nope")
        code, payload = sup_mod.check_status("platform", self.dir)
        self.assertEqual((code, payload["result"]), (5, "corrupt_status"))

    def test_check_status_corrupt_fields_strict_json(self):
        path = os.path.join(self.dir, "supervisor-platform.status.json")
        base = {"schema": "sentinel-supervisor-status-v1",
                "role": "platform", "pid": 99999999, "child_pid": None,
                "started_at": "2026-12-27T16:00:00+07:00",
                "heartbeat_at": "2026-12-27T16:00:00+07:00",
                "heartbeat_count": 1, "last_poll_at": None,
                "state": "running", "restart_count": 0,
                "crash_restart_count": 0, "last_error": None,
                "last_exit_code": None, "overhead_ms": 1.0,
                "overhead_max_ms": 1.0,
                "baseline": sup_mod.baseline_info("platform|111", 10)}
        def raw(**over):
            status = dict(base); status.update(over)
            return json.dumps(status)
        cases = {
            "huge_pid": raw(pid=99999999999999999999),
            "bool_pid": raw(pid=True),
            "float_pid": raw(pid=1.5),
            "string_pid": raw(pid="99999999"),
            "negative_pid": raw(pid=-1),
            "missing_pid": json.dumps(
                {k: v for k, v in base.items() if k != "pid"}),
            "huge_child_pid": raw(child_pid=99999999999999999999),
            "heartbeat_nan_raw": raw().replace(
                '"2026-12-27T16:00:00+07:00"', "NaN"),
            "heartbeat_nan_string": raw(heartbeat_at="NaN"),
            "heartbeat_number": raw(heartbeat_at=123),
            "baseline_seq_infinity_raw": raw().replace(
                '"seq": 10', '"seq": Infinity'),
            "baseline_seq_negative": raw(baseline={
                "key": "platform|111", "seq": -1,
                "token_present": True, "key_sha256_12": None}),
            "baseline_seq_float": raw(baseline={
                "key": "platform|111", "seq": 1.5,
                "token_present": True, "key_sha256_12": None}),
            "baseline_seq_string": raw(baseline={
                "key": "platform|111", "seq": "10",
                "token_present": True, "key_sha256_12": None}),
            "baseline_seq_bool": raw(baseline={
                "key": "platform|111", "seq": True,
                "token_present": True, "key_sha256_12": None}),
            "unknown_field": raw(unexpected_field=1),
            "overhead_infinity_raw": raw(overhead_ms=1).replace(
                '"overhead_ms": 1', '"overhead_ms": Infinity'),
            # QA FAIL PR #292 0cf8eff: state presence + enum.
            "state_garbage": raw(state="garbage"),
            "state_empty": raw(state=""),
            "state_missing": json.dumps(
                {k: v for k, v in base.items() if k != "state"}),
            "state_recovering_not_writer_enum": raw(state="recovering"),
            # Writer-always fields: presence is part of the contract.
            "schema_missing": json.dumps(
                {k: v for k, v in base.items() if k != "schema"}),
            "schema_wrong": raw(schema="sentinel-supervisor-status-v2"),
            "started_at_missing": json.dumps(
                {k: v for k, v in base.items() if k != "started_at"}),
            "heartbeat_at_missing": json.dumps(
                {k: v for k, v in base.items() if k != "heartbeat_at"}),
            "baseline_missing": json.dumps(
                {k: v for k, v in base.items() if k != "baseline"}),
            "baseline_none": raw(baseline=None),
            "baseline_field_missing": raw(baseline={
                "key": "platform|111", "seq": 10,
                "token_present": True}),
            # Strict timestamps: tz-aware ISO, bounded.
            "heartbeat_date_only": raw(heartbeat_at="2026-12-27"),
            "heartbeat_naive": raw(
                heartbeat_at="2026-12-27T16:00:00"),
            "heartbeat_far_future": raw(
                heartbeat_at="9999-12-31T00:00:00+07:00"),
            "started_at_date_only": raw(started_at="2026-12-27"),
            "started_at_naive": raw(started_at="2026-12-27T16:00:00"),
            "started_at_far_future": raw(
                started_at="9999-12-31T00:00:00+07:00"),
            "last_poll_at_naive": raw(
                last_poll_at="2026-12-27T16:00:00"),
            # Duplicate JSON keys reject, even when the second value
            # would shadow a corrupt first value into validity.
            "duplicate_pid_key": raw().replace(
                '"pid": 99999999',
                '"pid": 99999999999999999999, "pid": 999999'),
            "duplicate_baseline_seq_key": raw().replace(
                '"seq": 10', '"seq": 99999999999999999999, "seq": 10'),
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                with open(path, "w") as f:
                    f.write(text)
                code, payload = sup_mod.check_status("platform", self.dir)
                self.assertEqual((code, payload["result"]),
                                 (5, "corrupt_status"))
                # Exactly strict JSON, corrupt values never echoed.
                encoded = json.dumps(payload, allow_nan=False)
                json.loads(encoded, parse_constant=lambda v: (_ for _ in ()).throw(ValueError(v)))
                self.assertNotIn("99999999999999999999", encoded)
                self.assertNotIn("NaN", encoded)
                self.assertNotIn("Infinity", encoded)
        # CLI seam: one strict-JSON line, exit 5, no traceback.
        with open(path, "w") as f:
            f.write(cases["heartbeat_nan_raw"])
        proc = subprocess.run(
            [sys.executable,
             os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "supervisor.py"),
             "--role", "platform", "--state-dir", self.dir,
             "--check-status"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 5)
        self.assertEqual(proc.stderr, "")
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        payload = json.loads(
            lines[0],
            parse_constant=lambda v: (_ for _ in ()).throw(ValueError(v)))
        self.assertEqual(payload["result"], "corrupt_status")
        # Valid stale status still exit 3 (no regression).
        self.write_status()
        code, payload = sup_mod.check_status("platform", self.dir)
        self.assertEqual((code, payload["result"]),
                         (3, "stale_dead_supervisor"))

    def test_systemd_unit_and_no_secret_in_trace(self):
        unit = sup_mod.systemd_unit("platform")
        self.assertIn("supervisor.py --role platform", unit)
        self.assertIn("--restart-on-event", unit)
        self.assertIn("Restart=on-failure", unit)
        self.assertIn("%h/.elementals-sentinel/supervisor.py", unit)
        self.assertIn("StartLimitBurst=5", unit)
        self.assertNotIn("secret", unit.lower())
        self.make(["crash"], max_crash_restarts=0).run()
        with open(os.path.join(
                self.dir, "supervisor-platform.trace.jsonl")) as f:
            trace = f.read()
        self.assertNotIn("secret", trace.lower())


if __name__ == "__main__":
    unittest.main()
