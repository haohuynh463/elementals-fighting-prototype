#!/usr/bin/env python3
"""Fault-injection tests for reconcile_caller (Issue #259).

Run: python3 tools/lead_automation/test_reconcile_caller.py

Covers the production-caller wiring residuals from QA PASS PR #277
(8107985062): duplicate event, stale STATUS seq, future trace
timestamp / clock skew, CI pending + stranger DONE hold, wrong
role/fence, executor crash mid-pass, corrupt ledger fail-closed.  QA FAIL PR #279 exact-head ``c034c95``
adds: a bad fetch must never clear/lower ``last_status_seq`` (stale
replay after fetch failure/missing-seq/non-object must stay
fetch_blocked), and the CLI emit boundary must not persist emitted
actions before an executor runs (crash re-emits, confirm suppresses).
QA PASS/postmerge residual (8110465962/8110608467) adds: ``None`` or
absent comments/assignments/prs/traces and an absent fetch record
are fetch_blocked, never absent/ok by default.  QA FAIL PR #281
``bb1cea9`` F2 adds: a comment record that is not an object or
whose body is not a string fails closed at the caller boundary.
Canary defect 8116052133 / UNBLOCK 8116135239 adds the concurrent
boundary: 4 threads and 4 processes on one ledger execute exactly
once with zero crashes, lock timeout fails closed, and concurrent
state saves use unique tmp files.  QA FAIL PR #298 exact-head
``48fe6ed`` (8117168740) adds: concurrent direct ``save_state``
must lose no ledger key (160/160 and 8/8, many rounds), CLI
``--dry-run`` (including with ``--confirm-executed``) is
zero-write, malformed ``save_state``/``lock_timeout_s``/confirm
keys fail closed with ``CallerError`` and leave state untouched.
"""

import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from reconcile_caller import (CallerError, load_state, run_once,
                              save_state)

ASSIGN = {
    "event_id": "platform-wire-reconcile-caller-main8d9bd27-20261227-0800",
    "role": "Dev-Platform",
    "work_key": "platform:wire:reconcile-caller:main8d9bd27:v1",
    "fence": 1,
    "assigned_at": "2026-12-27T08:00:00+07:00",
    "checkpoint": "2026-12-27T08:30:00+07:00",
    "deadline": "2026-12-27T09:00:00+07:00",
}
NOW = "2026-12-27T08:20:00+07:00"


def status_body(seq=1733, updated="2026-12-27T08:19:00+07:00"):
    return ("updated: %s\nmain: 8d9bd27\n"
            "agent-status: seq=%d g=0 p=0 t=27632 q=0 c=0 l=0\n\n"
            "Dev-Platform: state:working; assigned:#259\n"
            % (updated, seq))


def comment(body, cid, at):
    return {"id": cid, "created_at": at, "body": body}


CLAIM = comment(
    "[Dev-Platform] CLAIM\n\nevent_id: %s\nfence: 1\n"
    % ASSIGN["event_id"], 11, "2026-12-27T08:13:00+07:00")
DONE = comment(
    "[Dev-Platform] DONE\n\nevent_id: %s\nfence: 1\n"
    % ASSIGN["event_id"], 12, "2026-12-27T08:15:00+07:00")


def fetched(comments=(), seq=1733, prs=(), **kw):
    base = {"status_body": status_body(seq),
            "comments": list(comments),
            "assignments": [dict(ASSIGN)],
            "prs": list(prs),
            "fetch": {"ok": True, "partial": False}}
    base.update(kw)
    return base


class TestReconcileCaller(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.ledger = os.path.join(self.dir, "state.json")
        self.executed = []

    def run_pass(self, data, now=NOW, executor=None):
        return run_once(lambda: data,
                        executor or self.executed.append,
                        self.ledger, clock=lambda: now)

    def kinds(self, result):
        return [a["kind"] for a in result["actions"]]

    def test_duplicate_event_second_pass_executes_nothing(self):
        # No CLAIM, past ACK deadline -> ping_ack once; the duplicate
        # bell with the same fresh state must not ping again.
        first = self.run_pass(fetched())
        second = self.run_pass(fetched())
        self.assertEqual(self.kinds(first), ["ping_ack"])
        self.assertEqual(second["actions"], [])
        self.assertEqual(len(self.executed), 1)
        self.assertEqual(load_state(self.ledger)["last_status_seq"], 1733)

    def test_stale_status_seq_regression_fetch_blocked(self):
        self.run_pass(fetched(seq=1733))
        self.executed.clear()
        stale = self.run_pass(fetched(seq=1700))
        self.assertEqual(self.kinds(stale), ["fetch_blocked"])
        self.assertFalse(stale["actions"][0]["wake_ai"])
        # Seq not rewound by the stale replay.
        self.assertEqual(load_state(self.ledger)["last_status_seq"], 1733)

    def test_future_heartbeat_not_fresh_clock_skew_guard(self):
        future = comment(
            "[Dev-Platform] HEARTBEAT\n\nevent_id: %s\nfence: 1\n"
            % ASSIGN["event_id"], 13, "2026-12-27T23:59:00+07:00")
        # CLAIM at 08:13, now 08:20: heartbeat deadline 08:18 passed.
        # The future heartbeat must not suppress ping_heartbeat.
        result = self.run_pass(fetched([CLAIM, future]))
        self.assertEqual(self.kinds(result), ["ping_heartbeat"])
        self.assertEqual(result["metrics"]["future_traces_ignored"], 1)

    def test_future_done_does_not_complete(self):
        future_done = comment(
            "[Dev-Platform] DONE\n\nevent_id: %s\nfence: 1\n"
            % ASSIGN["event_id"], 14, "2026-12-28T08:15:00+07:00")
        result = self.run_pass(fetched([CLAIM, future_done]))
        self.assertNotIn("complete", self.kinds(result))

    def test_small_clock_skew_tolerated(self):
        soon = comment(
            "[Dev-Platform] HEARTBEAT\n\nevent_id: %s\nfence: 1\n"
            % ASSIGN["event_id"], 15, "2026-12-27T08:21:00+07:00")
        result = self.run_pass(fetched([CLAIM, soon]))
        self.assertEqual(result["actions"], [])

    def test_done_ci_pending_holds_complete(self):
        prs = [{"event_id": ASSIGN["event_id"], "ci": "pending",
                "number": 278}]
        result = self.run_pass(fetched([CLAIM, DONE], prs=prs))
        self.assertEqual(self.kinds(result), ["hold_complete"])

    def test_stranger_done_wrong_role_not_complete(self):
        stranger = comment(
            "[QA] DONE\n\nevent_id: %s\nfence: 1\n"
            % ASSIGN["event_id"], 16, "2026-12-27T08:15:00+07:00")
        result = self.run_pass(fetched([CLAIM, stranger]))
        self.assertNotIn("complete", self.kinds(result))

    def test_wrong_fence_done_ignored(self):
        old_fence = comment(
            "[Dev-Platform] DONE\n\nevent_id: %s\nfence: 99\n"
            % ASSIGN["event_id"], 17, "2026-12-27T08:15:00+07:00")
        result = self.run_pass(fetched([CLAIM, old_fence]))
        self.assertNotIn("complete", self.kinds(result))
        self.assertEqual(result["metrics"]["stale_traces_ignored"], 1)

    def test_executor_crash_retries_only_unexecuted(self):
        other = dict(ASSIGN, event_id="evt-2", work_key="platform:x:v1")
        data = fetched(assignments=[dict(ASSIGN), other])
        calls = []

        def flaky(action):
            calls.append(action["key"])
            if len(calls) == 2:
                raise RuntimeError("executor died")

        with self.assertRaises(RuntimeError):
            self.run_pass(data, executor=flaky)
        # First action persisted as executed; retry emits only rest.
        retry = self.run_pass(data)
        self.assertEqual(len(retry["actions"]), 1)
        self.assertNotEqual(retry["actions"][0]["key"], calls[0])

    def test_corrupt_ledger_fail_closed_executes_nothing(self):
        with open(self.ledger, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        with self.assertRaises(CallerError):
            self.run_pass(fetched())
        self.assertEqual(self.executed, [])

    def test_fetch_failure_fail_closed(self):
        data = fetched(fetch={"ok": False, "partial": False,
                              "errors": ["github-403"]})
        result = self.run_pass(data)
        self.assertEqual(self.kinds(result), ["fetch_blocked"])

    def test_elapsed_ms_measured_and_state_atomic_json(self):
        result = self.run_pass(fetched())
        self.assertIsInstance(result["metrics"]["elapsed_ms"], int)
        with open(self.ledger, encoding="utf-8") as fh:
            raw = json.load(fh)
        self.assertEqual(raw["last_status_seq"], 1733)
        self.assertEqual(len(raw["ledger"]), 1)

    def test_bad_fetch_never_clears_seq_then_stale_replay_blocked(self):
        # QA FAIL PR #279 c034c95 item 1: seq=1733, then one bad
        # pass, then stale replay seq=1700 + DONE must be
        # fetch_blocked (never complete/ping_ack) with seq intact.
        bad_passes = {
            "fetch-failure-no-status-body": {
                "fetch": {"ok": False, "partial": False,
                          "errors": ["github-403"]}},
            "status-body-missing-seq": fetched(
                status_body="updated: 2026-12-27T08:19:00+07:00\n"),
            "status-body-not-string": fetched(status_body=1733),
            "comments-not-list": dict(fetched(), comments={"id": 1}),
            "fetcher-non-object": ["not", "an", "object"],
        }
        for name, bad in bad_passes.items():
            with self.subTest(bad_pass=name):
                if os.path.exists(self.ledger):
                    os.remove(self.ledger)
                self.executed.clear()
                self.run_pass(fetched(seq=1733))
                self.assertEqual(
                    load_state(self.ledger)["last_status_seq"], 1733)
                blocked = self.run_pass(bad)
                self.assertEqual(self.kinds(blocked), ["fetch_blocked"])
                self.assertEqual(
                    load_state(self.ledger)["last_status_seq"], 1733)
                replay = self.run_pass(
                    fetched([CLAIM, DONE], seq=1700))
                self.assertEqual(self.kinds(replay), ["fetch_blocked"])
                self.assertNotIn("complete", self.kinds(replay))
                self.assertEqual(
                    load_state(self.ledger)["last_status_seq"], 1733)

    def test_cli_emit_only_crash_reemits_until_confirmed(self):
        # QA FAIL PR #279 c034c95 item 2: CLI persists no emitted
        # key, so a watchdog crash after emit re-emits ping_ack;
        # only --confirm-executed suppresses it.
        caller = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "reconcile_caller.py")
        payload = dict(fetched(), now=NOW)

        def cli(*extra):
            proc = subprocess.run(
                [sys.executable, "-B", caller, "--ledger", self.ledger,
                 *extra],
                input=json.dumps(payload), capture_output=True,
                text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

        first = cli()
        self.assertEqual([a["kind"] for a in first["actions"]],
                         ["ping_ack"])
        self.assertTrue(first["emit_only"])
        self.assertEqual(load_state(self.ledger)["ledger"], set())
        # Crash at the watchdog boundary: nothing executed/confirmed,
        # the retry must emit the same action again, not lose it.
        second = cli()
        self.assertEqual([a["key"] for a in second["actions"]],
                         [first["actions"][0]["key"]])
        cli("--confirm-executed", first["actions"][0]["key"])
        third = cli()
        self.assertEqual(third["actions"], [])
        self.assertEqual(third["metrics"]["duplicate_suppressed"], 1)
        self.assertEqual(load_state(self.ledger)["last_status_seq"],
                         1733)


    def test_none_or_missing_fields_fetch_blocked_never_ok(self):
        # Residual 8110465962/8110608467: each None/absent field
        # alone must block the pass (no ping/complete), keep the
        # persisted seq, and a later stale replay stays blocked.
        def without(field):
            data = fetched([CLAIM, DONE])
            data.pop(field, None)
            return data

        bad_passes = {}
        for field in ("comments", "assignments", "prs", "traces",
                      "fetch"):
            bad_passes[field + "-none"] = dict(
                fetched([CLAIM, DONE]), **{field: None})
            bad_passes[field + "-missing"] = without(field)
        # traces absent is the one documented derivation (from
        # comments); it must still complete normally.
        ok = self.run_pass(without("traces"))
        self.assertEqual(self.kinds(ok), ["complete"])
        del bad_passes["traces-missing"]
        for name, bad in bad_passes.items():
            with self.subTest(bad_pass=name):
                if os.path.exists(self.ledger):
                    os.remove(self.ledger)
                self.executed.clear()
                self.run_pass(fetched(seq=1733))
                blocked = self.run_pass(bad)
                self.assertEqual(self.kinds(blocked), ["fetch_blocked"])
                self.assertEqual(
                    load_state(self.ledger)["last_status_seq"], 1733)
                replay = self.run_pass(
                    fetched([CLAIM, DONE], seq=1700))
                self.assertEqual(self.kinds(replay), ["fetch_blocked"])
                self.assertEqual(
                    load_state(self.ledger)["last_status_seq"], 1733)

    def test_malformed_comment_record_fetch_blocked(self):
        for bad in ({"id": 21, "created_at": NOW, "body": 123},
                    {"id": 21, "created_at": NOW, "body": None},
                    {"id": 21, "created_at": NOW, "body": ["x"]},
                    "not-a-comment-record"):
            with self.subTest(bad=bad):
                if os.path.exists(self.ledger):
                    os.remove(self.ledger)
                self.executed.clear()
                result = self.run_pass(fetched([CLAIM, bad]))
                self.assertEqual(self.kinds(result), ["fetch_blocked"])
                # Valid comments alone still process normally after.
                if os.path.exists(self.ledger):
                    os.remove(self.ledger)
                ok = self.run_pass(fetched([CLAIM, DONE]))
                self.assertEqual(self.kinds(ok), ["complete"])

    # -- Concurrent boundary (canary defect 8116052133) ----------
    def test_concurrent_threads_execute_exactly_once(self):
        # 4 threads, same ledger/state/tail, repeated rounds to
        # catch the old race (executed 3-4x + tmp replace crash).
        for round_no in range(5):
            with self.subTest(round=round_no):
                if os.path.exists(self.ledger):
                    os.remove(self.ledger)
                executed, errors = [], []
                barrier = threading.Barrier(4)

                def worker():
                    try:
                        barrier.wait(timeout=10)
                        run_once(lambda: fetched(),
                                 executed.append, self.ledger,
                                 clock=lambda: NOW)
                    except Exception as exc:  # noqa: BLE001
                        errors.append(repr(exc))

                threads = [threading.Thread(target=worker)
                           for _ in range(4)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(timeout=30)
                self.assertEqual(errors, [])
                self.assertEqual(len(executed), 1)
                self.assertEqual(executed[0]["kind"], "ping_ack")
                state = load_state(self.ledger)
                self.assertEqual(len(state["ledger"]), 1)
                self.assertEqual(state["last_status_seq"], 1733)

    def test_concurrent_processes_execute_exactly_once(self):
        # 4 processes, same ledger/state/tail: flock must
        # serialize across processes, not only threads.
        fetched_path = os.path.join(self.dir, "fetched.json")
        with open(fetched_path, "w", encoding="utf-8") as fh:
            json.dump(fetched(), fh)
        executed_log = os.path.join(self.dir, "executed.log")
        code = (
            "import json, os, sys\n"
            "sys.path.insert(0, %r)\n"
            "from reconcile_caller import run_once\n"
            "data = json.load(open(%r))\n"
            "def executor(action):\n"
            "    fd = os.open(%r, os.O_APPEND | os.O_CREAT"
            " | os.O_WRONLY)\n"
            "    os.write(fd, (action['key'] + '\\n').encode())\n"
            "    os.close(fd)\n"
            "run_once(lambda: data, executor, %r,"
            " clock=lambda: %r)\n"
            % (os.path.dirname(os.path.abspath(__file__)),
               fetched_path, executed_log, self.ledger, NOW))
        procs = [subprocess.Popen([sys.executable, "-c", code],
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True)
                 for _ in range(4)]
        for proc in procs:
            _out, err = proc.communicate(timeout=60)
            self.assertEqual(proc.returncode, 0, err)
        with open(executed_log, encoding="utf-8") as fh:
            keys = [line.strip() for line in fh if line.strip()]
        self.assertEqual(len(keys), 1)
        state = load_state(self.ledger)
        self.assertEqual(state["ledger"], set(keys))

    def test_lock_timeout_fail_closed_executes_nothing(self):
        # Hold the pass lock externally; a pass with a short
        # timeout must raise CallerError and execute zero actions.
        import fcntl
        lock_path = self.ledger + ".lock"
        with open(lock_path, "a+", encoding="utf-8") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            with self.assertRaises(CallerError):
                run_once(lambda: fetched(), self.executed.append,
                         self.ledger, clock=lambda: NOW,
                         lock_timeout_s=0.2)
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        self.assertEqual(self.executed, [])

    def test_concurrent_save_state_loses_no_key(self):
        # QA FAIL 8117168740 item 1: direct save_state used to
        # read-union-replace without the pass lock, losing keys
        # (111/160 and 3/8 reproduced).  Assert the full key set
        # over repeated rounds, not merely non-empty.
        for round_no in range(3):
            with self.subTest(round=round_no):
                if os.path.exists(self.ledger):
                    os.remove(self.ledger)
                errors = []
                barrier = threading.Barrier(8)

                def saver(n):
                    try:
                        barrier.wait(timeout=10)
                        for i in range(20):
                            save_state(self.ledger,
                                       {"key-%d-%d" % (n, i)}, 1733)
                    except Exception as exc:  # noqa: BLE001
                        errors.append(repr(exc))

                threads = [threading.Thread(target=saver, args=(n,))
                           for n in range(8)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(timeout=30)
                self.assertEqual(errors, [])
                state = load_state(self.ledger)
                self.assertEqual(
                    state["ledger"],
                    {"key-%d-%d" % (n, i)
                     for n in range(8) for i in range(20)})
                self.assertEqual(len(state["ledger"]), 160)
                self.assertEqual(state["last_status_seq"], 1733)
                leftovers = [n for n in os.listdir(self.dir)
                             if n.endswith(".tmp")]
                self.assertEqual(leftovers, [])

    def test_concurrent_save_state_distinct_seq_keeps_all(self):
        for round_no in range(3):
            with self.subTest(round=round_no):
                if os.path.exists(self.ledger):
                    os.remove(self.ledger)
                errors = []
                barrier = threading.Barrier(8)

                def saver(n):
                    try:
                        barrier.wait(timeout=10)
                        for _ in range(20):
                            save_state(self.ledger,
                                       {"k%d" % n}, 1000 + n)
                    except Exception as exc:  # noqa: BLE001
                        errors.append(repr(exc))

                threads = [threading.Thread(target=saver, args=(n,))
                           for n in range(8)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(timeout=30)
                self.assertEqual(errors, [])
                state = load_state(self.ledger)
                self.assertEqual(state["ledger"],
                                 {"k%d" % n for n in range(8)})
                self.assertEqual(state["last_status_seq"], 1007)
                leftovers = [n for n in os.listdir(self.dir)
                             if n.endswith(".tmp")]
                self.assertEqual(leftovers, [])

    def _cli(self, payload=None, *extra):
        caller = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "reconcile_caller.py")
        proc = subprocess.run(
            [sys.executable, "-B", caller, "--ledger", self.ledger,
             *extra],
            input=json.dumps(payload if payload is not None
                             else dict(fetched(), now=NOW)),
            capture_output=True, text=True)
        return proc

    def _state_fingerprint(self):
        if not os.path.exists(self.ledger):
            return None
        with open(self.ledger, "rb") as fh:
            raw = fh.read()
        return (hashlib.sha256(raw).hexdigest(),
                os.stat(self.ledger).st_mtime_ns, raw)

    def test_cli_dry_run_zero_write(self):
        # QA FAIL 8117168740 item 2: --dry-run persists nothing,
        # including no lock/tmp file; --dry-run --confirm-executed
        # is rejected zero-write instead of confirming.
        proc = self._cli(None, "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual([a["kind"] for a in out["actions"]],
                         ["ping_ack"])
        self.assertTrue(out["dry_run"])
        self.assertEqual(os.listdir(self.dir), [])
        proc = self._cli(None, "--dry-run",
                         "--confirm-executed", "drykey")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("error", json.loads(proc.stdout))
        self.assertEqual(os.listdir(self.dir), [])
        # With existing state: bytes/mtime/checksum unchanged.
        save_state(self.ledger, {"kept"}, 1733)
        before = self._state_fingerprint()
        listing = sorted(os.listdir(self.dir))
        for extra in (("--dry-run",),
                      ("--dry-run", "--confirm-executed", "drykey")):
            proc = self._cli(None, *extra)
            self.assertIn(proc.returncode, (0, 2))
            self.assertEqual(self._state_fingerprint(), before)
            self.assertEqual(sorted(os.listdir(self.dir)), listing)
        self.assertEqual(load_state(self.ledger)["ledger"], {"kept"})

    def test_malformed_save_state_fail_closed_zero_write(self):
        # QA FAIL 8117168740 item 3: malformed ledger/seq must
        # raise CallerError before writing, never poison state.
        save_state(self.ledger, {"kept"}, 1733)
        before = self._state_fingerprint()
        bad_ledgers = ["abc", b"abc", 123, {"a": 1}, None,
                       ["ok", 1], ["ok", None], [""], ["   "],
                       [b"key"], [True]]
        bad_seqs = ["1733", True, 1.5, -1, math.nan, math.inf,
                    -math.inf, 10 ** 30, [1733], {"seq": 1}]
        for bad in bad_ledgers:
            with self.subTest(ledger=repr(bad)):
                with self.assertRaises(CallerError):
                    save_state(self.ledger, bad, 1733)
                self.assertEqual(self._state_fingerprint(), before)
        for bad in bad_seqs:
            with self.subTest(seq=repr(bad)):
                with self.assertRaises(CallerError):
                    save_state(self.ledger, {"a"}, bad)
                self.assertEqual(self._state_fingerprint(), before)
        state = load_state(self.ledger)  # still readable, intact
        self.assertEqual(state["ledger"], {"kept"})
        self.assertEqual(state["last_status_seq"], 1733)
        # Fresh path: malformed save creates nothing at all.
        fresh = os.path.join(self.dir, "fresh.json")
        for bad_ledger, bad_seq in (("abc", 1), ({"a"}, "1"),
                                    (None, None), ({"a"}, math.nan)):
            with self.assertRaises(CallerError):
                save_state(fresh, bad_ledger, bad_seq)
            self.assertFalse(os.path.exists(fresh))
            self.assertFalse(os.path.exists(fresh + ".lock"))
        # Valid forms still work: tuple/generator ledger, None seq.
        save_state(fresh, (k for k in ["g1", "g2"]), None)
        self.assertEqual(load_state(fresh)["ledger"], {"g1", "g2"})
        self.assertIsNone(load_state(fresh)["last_status_seq"])

    def test_malformed_lock_timeout_fail_closed(self):
        for bad in ("30", None, True, math.nan, math.inf,
                    -math.inf, -2, -0.5, 10 ** 30, [1]):
            with self.subTest(lock_timeout_s=repr(bad)):
                self.executed.clear()
                with self.assertRaises(CallerError):
                    run_once(lambda: fetched(),
                             self.executed.append, self.ledger,
                             clock=lambda: NOW, lock_timeout_s=bad)
                self.assertEqual(self.executed, [])
        # -1 is the documented sentinel (one non-blocking attempt,
        # same as 0): unlocked it succeeds, locked it fails closed.
        result = run_once(lambda: fetched(), self.executed.append,
                          self.ledger, clock=lambda: NOW,
                          lock_timeout_s=-1)
        self.assertEqual(self.kinds(result), ["ping_ack"])
        import fcntl
        with open(self.ledger + ".lock", "a+",
                  encoding="utf-8") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            for timeout in (-1, 0):
                with self.assertRaises(CallerError):
                    run_once(lambda: fetched(),
                             self.executed.append, self.ledger,
                             clock=lambda: NOW,
                             lock_timeout_s=timeout)
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    def test_cli_confirm_empty_key_rejected_zero_write(self):
        save_state(self.ledger, {"kept"}, 1733)
        before = self._state_fingerprint()
        for key in ("", "   ", "\t"):
            with self.subTest(key=repr(key)):
                proc = self._cli(None, "--confirm-executed", key)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(self._state_fingerprint(), before)
        self.assertEqual(load_state(self.ledger)["ledger"], {"kept"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
