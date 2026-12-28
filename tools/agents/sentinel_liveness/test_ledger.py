#!/usr/bin/env python3
"""Fault-injection tests for the Sentinel liveness ledger pilot.

Covers the ASSIGN acceptance seams: kill child, timeout restart, event
exit + restart, VM-restart gap, corrupt/truncated ledger, duplicate
supervisor, PID alive but heartbeat stale/hung, PID reuse, restart
loop/backoff, rotation/size cap, concurrent append, and malformed
records at every seam. Run: python3 test_ledger.py
"""

import json
import multiprocessing
import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger
from ledger import LedgerCorrupt, LedgerError

BASE = "2026-12-27T16:00:00+07:00"


def started(**over):
    record = {
        "schema_version": 1, "event_type": "started", "role": "gameplay",
        "supervisor_pid": 1001, "supervisor_identity": "bootA:111",
        "child_pid": 1002, "child_identity": "bootA:222",
        "started_at": BASE, "baseline_token": "27708", "baseline_seq": 1932,
        "poll_seconds": 20, "max_runtime_seconds": 1500,
    }
    record.update(over)
    return record


def heartbeat(at="2026-12-27T16:00:20+07:00", seq=1932, **over):
    record = {
        "schema_version": 1, "event_type": "heartbeat", "role": "gameplay",
        "supervisor_pid": 1001, "supervisor_identity": "bootA:111",
        "child_pid": 1002, "child_identity": "bootA:222",
        "heartbeat_at": at, "seq": seq,
    }
    record.update(over)
    return record


def exited(at="2026-12-27T16:05:00+07:00", reason="event", **over):
    record = {
        "schema_version": 1, "event_type": "exited", "role": "gameplay",
        "supervisor_pid": 1001, "supervisor_identity": "bootA:111",
        "child_pid": 1002, "child_identity": "bootA:222",
        "started_at": BASE, "exit_at": at, "exit_code": 0,
        "exit_reason": reason,
        "event_key": "gameplay:27708" if reason == "event" else None,
        "event_seq": 1932 if reason == "event" else None,
    }
    record.update(over)
    return record


def acked(at="2026-12-27T16:05:05+07:00", **over):
    record = {
        "schema_version": 1, "event_type": "acked", "role": "gameplay",
        "supervisor_pid": 1001, "supervisor_identity": "bootA:111",
        "event_key": "gameplay:27708", "event_seq": 1932, "acked_at": at,
    }
    record.update(over)
    return record


def restarted(at="2026-12-27T16:05:10+07:00", gap=10, count=1, backoff=0,
              **over):
    record = {
        "schema_version": 1, "event_type": "restarted", "role": "gameplay",
        "previous_supervisor_pid": 1001,
        "previous_supervisor_identity": "bootA:111",
        "previous_child_pid": 1002, "previous_child_identity": "bootA:222",
        "previous_exit_at": "2026-12-27T16:05:00+07:00",
        "supervisor_pid": 2001, "supervisor_identity": "bootA:333",
        "child_pid": 2002, "child_identity": "bootA:444",
        "restarted_at": at, "gap_seconds": gap, "restart_count": count,
        "backoff_seconds": backoff, "baseline_token": "27708",
        "baseline_seq": 1932, "poll_seconds": 20,
        "max_runtime_seconds": 1500,
    }
    record.update(over)
    return record


def alive_probe(pid, identity):
    return True


class LedgerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "gameplay.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def append_all(self, records, **kw):
        for record in records:
            ledger.append_record(self.path, record, **kw)


class TestLiveDecision(LedgerTestCase):
    def test_live_fresh_heartbeat_identity_alive(self):
        self.append_all([started(), heartbeat()])
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:00:50+07:00", probe=alive_probe)
        self.assertTrue(d["live"])
        self.assertEqual(d["reason"], "live")
        self.assertEqual(d["heartbeat_age_seconds"], 30)
        self.assertFalse(d["escalate"])
        self.assertEqual(d["hook_action"], "none")

    def test_flex_role_append_and_assess_live(self):
        # Regression (Issue #259, 2026-12-28): Flex Sentinel heartbeat was
        # fresh but ledger enforce BLOCKED_SYSTEM invalid_record because
        # ROLES had no "flex". Flex must append/assess like other roles,
        # while an unknown role stays fail-closed.
        self.assertIn("flex", ledger.ROLES)
        self.append_all([started(role="flex"), heartbeat(role="flex")])
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:00:50+07:00", probe=alive_probe)
        self.assertTrue(d["live"])
        self.assertEqual(d["reason"], "live")
        self.assertEqual(d["role"], "flex")
        self.assertFalse(d["escalate"])
        size = os.path.getsize(self.path)
        with self.assertRaises(LedgerError):
            ledger.append_record(self.path, started(role="unknown"))
        self.assertEqual(os.path.getsize(self.path), size)

    def test_heartbeat_stale_over_90s_not_live(self):
        self.append_all([started(), heartbeat()])
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:02:00+07:00", probe=alive_probe)
        self.assertFalse(d["live"])
        self.assertEqual(d["reason"], "heartbeat_stale")
        self.assertTrue(d["escalate"])

    def test_pid_alive_but_hung_no_heartbeat(self):
        self.append_all([started()])
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:10:00+07:00", probe=alive_probe)
        self.assertEqual(d["reason"], "heartbeat_stale")

    def test_kill_child_not_live(self):
        self.append_all([started(), heartbeat()])

        def probe(pid, identity):
            return pid != 1002  # child killed, supervisor alive
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:00:50+07:00", probe=probe)
        self.assertFalse(d["live"])
        self.assertEqual(d["reason"], "child_dead")

    def test_pid_reuse_identity_mismatch_not_live(self):
        self.append_all([started(), heartbeat()])

        def probe(pid, identity):
            # Same PID number, different process identity = reuse.
            return identity != "bootA:111"
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:00:50+07:00", probe=probe)
        self.assertEqual(d["reason"], "supervisor_dead")

    def test_probe_exception_fails_closed(self):
        self.append_all([started(), heartbeat()])

        def probe(pid, identity):
            raise RuntimeError("boom")
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:00:50+07:00", probe=probe)
        self.assertEqual(d["reason"], "probe_error")
        self.assertFalse(d["live"])

    def test_run_overdue_past_max_runtime(self):
        self.append_all([started(), heartbeat(
            at="2026-12-27T16:26:00+07:00")])
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:27:00+07:00", probe=alive_probe)
        self.assertEqual(d["reason"], "run_overdue")

    def test_no_ledger_and_empty_not_live(self):
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:00:50+07:00", probe=alive_probe)
        self.assertEqual(d["reason"], "no_ledger")
        open(self.path, "w").close()
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:00:50+07:00", probe=alive_probe)
        self.assertEqual(d["reason"], "no_ledger")

    def test_clock_skew_not_live(self):
        self.append_all([started(), heartbeat()])
        d = ledger.assess_liveness(
            self.path, "2026-12-27T15:59:00+07:00", probe=alive_probe)
        self.assertEqual(d["reason"], "clock_skew")


class TestChainFlows(LedgerTestCase):
    def test_event_exit_restart_ack_then_live(self):
        self.append_all([started(), heartbeat(), exited(), acked(),
                         restarted(),
                         heartbeat(at="2026-12-27T16:05:30+07:00",
                                   supervisor_pid=2001,
                                   supervisor_identity="bootA:333",
                                   child_pid=2002,
                                   child_identity="bootA:444")])
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:06:00+07:00", probe=alive_probe)
        self.assertTrue(d["live"], d)
        self.assertEqual(d["supervisor_pid"], 2001)

    def test_event_exit_restart_pending_not_live_not_escalate(self):
        self.append_all([started(), exited()])
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:05:40+07:00", probe=alive_probe)
        self.assertFalse(d["live"])
        self.assertEqual(d["reason"], "restart_pending")
        self.assertFalse(d["escalate"])
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:10:00+07:00", probe=alive_probe)
        self.assertEqual(d["reason"], "supervisor_exited")
        self.assertTrue(d["escalate"])

    def test_timeout_exit_and_restart_with_backoff(self):
        # Timeout is the clean idle cycle: backoff capped at 0s so
        # supervise autorestarts without an AI wake or stale window.
        self.assertEqual(ledger.required_backoff_seconds("timeout", 1), 0)
        self.assertEqual(ledger.required_backoff_seconds("timeout", 99), 0)
        self.assertEqual(ledger.required_backoff_seconds("error", 1), 5)
        self.assertEqual(ledger.required_backoff_seconds("killed", 99), 60)
        # Hard cap60 ladder (Issue #315 cycle 4): never 80/160/300.
        self.assertEqual(
            [ledger.required_backoff_seconds("killed", n)
             for n in (1, 2, 3, 4, 5, 6, 99)],
            [5, 10, 20, 40, 60, 60, 60])
        self.append_all([
            started(),
            exited(at="2026-12-27T16:25:00+07:00", reason="timeout",
                   exit_code=3),
            restarted(at="2026-12-27T16:25:01+07:00", gap=1, backoff=0,
                      previous_exit_at="2026-12-27T16:25:00+07:00"),
        ])
        records = ledger.read_ledger(self.path)
        self.assertEqual(len(records), 3)

    def test_timeout_exit_too_early_rejected_zero_write(self):
        self.append_all([started()])
        with self.assertRaises(LedgerError):
            ledger.append_record(
                self.path,
                exited(at="2026-12-27T16:01:00+07:00", reason="timeout"))
        self.assertEqual(len(ledger.read_ledger(self.path)), 1)

    def test_vm_restart_gap_abnormal_unacked_escalates(self):
        # Exit on event, VM down 1 hour, restart with unacked event.
        self.append_all([
            started(), exited(),
            restarted(at="2026-12-27T17:05:00+07:00", gap=3600),
            heartbeat(at="2026-12-27T17:05:20+07:00",
                      supervisor_pid=2001, supervisor_identity="bootB:333",
                      child_pid=2002, child_identity="bootB:444"),
        ]) if False else None
        # restarted identity must match the heartbeat above; rebuild:
        self.append_all([
            started(), exited(),
            restarted(at="2026-12-27T17:05:00+07:00", gap=3600,
                      supervisor_identity="bootB:333",
                      child_identity="bootB:444"),
            heartbeat(at="2026-12-27T17:05:20+07:00",
                      supervisor_pid=2001, supervisor_identity="bootB:333",
                      child_pid=2002, child_identity="bootB:444"),
        ])
        d = ledger.assess_liveness(
            self.path, "2026-12-27T17:05:50+07:00", probe=alive_probe)
        self.assertFalse(d["live"])
        self.assertEqual(d["reason"], "abnormal_gap_unacked")
        # Acking the pre-gap event clears the escalation.
        ledger.append_record(self.path, acked(at="2026-12-27T17:06:00+07:00"))
        ledger.append_record(self.path, heartbeat(
            at="2026-12-27T17:06:10+07:00", supervisor_pid=2001,
            supervisor_identity="bootB:333", child_pid=2002,
            child_identity="bootB:444"))
        d = ledger.assess_liveness(
            self.path, "2026-12-27T17:06:40+07:00", probe=alive_probe)
        self.assertTrue(d["live"], d)

    def test_duplicate_supervisor_rejected(self):
        self.append_all([started()])
        with self.assertRaises(LedgerError):
            ledger.append_record(self.path, started(
                supervisor_pid=3001, supervisor_identity="bootA:999",
                child_pid=3002, child_identity="bootA:998",
                started_at="2026-12-27T16:01:00+07:00"))
        self.assertEqual(len(ledger.read_ledger(self.path)), 1)

    def test_restart_loop_not_live(self):
        from datetime import datetime, timedelta, timezone
        tz = timezone(timedelta(hours=7))
        moment = datetime(2026, 12, 27, 16, 0, 0, tzinfo=tz)

        def fmt(m):
            return m.strftime("%Y-%m-%dT%H:%M:%S+07:00")

        sup, child = 1001, 1002
        records = [started(supervisor_identity="bootA:1001",
                           child_identity="bootA:1002")]
        run_started = moment
        for count in range(1, 6):
            exit_at = run_started + timedelta(seconds=60)
            backoff = min(60, 5 * (2 ** (count - 1)))
            restart_at = exit_at + timedelta(seconds=max(10, backoff))
            records.append(exited(
                at=fmt(exit_at), reason="error", exit_code=1,
                supervisor_pid=sup, supervisor_identity="bootA:%d" % sup,
                child_pid=child, child_identity="bootA:%d" % child,
                started_at=fmt(run_started)))
            new_sup, new_child = sup + 1000, child + 1000
            records.append(restarted(
                at=fmt(restart_at),
                gap=int((restart_at - exit_at).total_seconds()),
                count=count, backoff=backoff,
                previous_supervisor_pid=sup,
                previous_supervisor_identity="bootA:%d" % sup,
                previous_child_pid=child,
                previous_child_identity="bootA:%d" % child,
                previous_exit_at=fmt(exit_at),
                supervisor_pid=new_sup,
                supervisor_identity="bootA:%d" % new_sup,
                child_pid=new_child,
                child_identity="bootA:%d" % new_child))
            sup, child = new_sup, new_child
            run_started = restart_at
        records.append(heartbeat(
            at=fmt(run_started + timedelta(seconds=20)),
            supervisor_pid=sup, supervisor_identity="bootA:%d" % sup,
            child_pid=child, child_identity="bootA:%d" % child))
        self.append_all(records)
        d = ledger.assess_liveness(
            self.path, fmt(run_started + timedelta(seconds=50)),
            probe=alive_probe)
        self.assertFalse(d["live"])
        self.assertEqual(d["reason"], "restart_loop")

    def test_backoff_below_required_rejected(self):
        self.append_all([started(),
                         exited(reason="error", exit_code=1)])
        with self.assertRaises(LedgerError):
            ledger.append_record(self.path, restarted(backoff=0, gap=10))
        ledger.append_record(self.path, restarted(backoff=5, gap=10))

    def test_backoff_reset_boot_change_and_healthy_run(self):
        # VM reboot: downtime was the backoff, no second capped charge.
        self.assertEqual(ledger.required_backoff_seconds(
            "killed", 99, boot_changed=True), 0)
        self.assertEqual(ledger.required_backoff_seconds(
            "error", 99, boot_changed=True, prior_run_seconds=10), 0)
        # Long healthy run breaks the streak -> first step only.
        self.assertEqual(ledger.required_backoff_seconds(
            "killed", 99, prior_run_seconds=300), 5)
        self.assertEqual(ledger.required_backoff_seconds(
            "killed", 99, prior_run_seconds=299), 60)
        # Same-boot short crash loop keeps exponential throttle.
        self.assertEqual(ledger.required_backoff_seconds(
            "killed", 3, prior_run_seconds=30), 20)
        for bad in ({"boot_changed": 1}, {"boot_changed": "yes"},
                    {"prior_run_seconds": True},
                    {"prior_run_seconds": -1},
                    {"prior_run_seconds": 1.5}):
            with self.assertRaises(LedgerError):
                ledger.required_backoff_seconds("killed", 1, **bad)
        self.assertEqual(ledger.boot_id_of("bootA:111"), "bootA")
        self.assertIsNone(ledger.boot_id_of("no-colon"))
        self.assertIsNone(ledger.boot_id_of(None))

    def test_chain_boot_change_restart_backoff_zero_accepted(self):
        # Killed on bootA after a short run, restarted on bootB with
        # gap 10 / backoff 0 / lifetime count 99: chain derives the
        # boot change from identities, so this is valid (autostart).
        self.append_all([
            started(),
            exited(at="2026-12-27T16:00:30+07:00", reason="killed",
                   exit_code=-9),
            restarted(at="2026-12-27T16:00:40+07:00", gap=10, count=99,
                      backoff=0,
                      previous_exit_at="2026-12-27T16:00:30+07:00",
                      supervisor_identity="bootB:333",
                      child_identity="bootB:444"),
        ])
        self.assertEqual(len(ledger.read_ledger(self.path)), 3)

    def test_chain_same_boot_short_run_backoff_zero_rejected(self):
        # Forging the reset without a boot change / healthy run fails.
        self.append_all([
            started(),
            exited(at="2026-12-27T16:00:30+07:00", reason="killed",
                   exit_code=-9),
        ])
        with self.assertRaises(LedgerError):
            ledger.append_record(self.path, restarted(
                at="2026-12-27T16:00:40+07:00", gap=10, count=99,
                backoff=0,
                previous_exit_at="2026-12-27T16:00:30+07:00"))
        self.assertEqual(len(ledger.read_ledger(self.path)), 2)

    def test_deadman_decision_stale_escalates_live_none(self):
        self.append_all([started(), heartbeat()])
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:00:50+07:00", probe=alive_probe)
        self.assertTrue(d["live"], d)
        self.assertEqual(d["deadman"]["action"], "none")
        self.assertFalse(d["deadman"]["stale"])
        self.assertEqual(d["deadman"]["stale_threshold_seconds"], 90)
        # Heartbeat stale >90s: dead-man must escalate, not silence.
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:02:30+07:00", probe=alive_probe)
        self.assertEqual(d["reason"], "heartbeat_stale")
        self.assertEqual(d["deadman"]["action"], "escalate")
        self.assertTrue(d["deadman"]["stale"])
        # No ledger at all also escalates (missing proof != live).
        d = ledger.assess_liveness(
            self.path + ".missing", "2026-12-27T16:02:30+07:00",
            probe=alive_probe)
        self.assertEqual(d["deadman"]["action"], "escalate")

    def test_ack_without_event_rejected(self):
        self.append_all([started()])
        with self.assertRaises(LedgerError):
            ledger.append_record(self.path, acked())

    def test_heartbeat_seq_regression_rejected(self):
        self.append_all([started(), heartbeat(seq=2000)])
        with self.assertRaises(LedgerError):
            ledger.append_record(self.path, heartbeat(
                at="2026-12-27T16:00:40+07:00", seq=1999))


class TestMalformed(LedgerTestCase):
    def assert_invalid(self, record):
        with self.assertRaises(LedgerError):
            ledger.validate_record(record)

    def test_malformed_record_every_seam(self):
        cases = []
        r = started(); del r["role"]; cases.append(r)                # missing
        r = started(); r["extra"] = 1; cases.append(r)               # extra
        r = started(); r["token"] = "x"; cases.append(r)             # secret-ish extra
        cases.append(started(schema_version=2))
        cases.append(started(schema_version=True))                   # bool
        cases.append(started(schema_version=1.0))                    # float
        cases.append(started(role="unknown"))
        cases.append(started(supervisor_pid=True))                   # bool pid
        cases.append(started(supervisor_pid=1001.0))
        cases.append(started(supervisor_pid="1001"))                 # coercion
        cases.append(started(supervisor_pid=0))
        cases.append(started(supervisor_pid=-5))
        cases.append(started(supervisor_pid=10 ** 400))              # huge
        cases.append(started(child_pid=1001))                        # same pid
        cases.append(started(supervisor_identity="no-colon"))
        cases.append(started(supervisor_identity="boot:abc"))
        cases.append(started(started_at="2026-12-27T16:00:00"))     # naive
        cases.append(started(started_at="2026-12-27 16:00:00+07:00"))
        cases.append(started(started_at="2026-13-27T16:00:00+07:00"))
        cases.append(started(started_at=1798365045))                 # epoch int
        cases.append(started(baseline_token="27 708"))
        cases.append(started(baseline_seq=-1))
        cases.append(started(baseline_seq=10 ** 400))
        cases.append(started(poll_seconds=0))
        cases.append(started(poll_seconds=20.5))
        cases.append(started(max_runtime_seconds=0))
        cases.append(heartbeat(seq=float("nan")))
        cases.append(heartbeat(seq=float("inf")))
        cases.append(exited(exit_code=256))
        cases.append(exited(exit_code=True))
        cases.append(exited(reason="exploded"))
        cases.append(exited(event_key=None))                         # event needs key
        cases.append(exited(reason="error",
                            event_key="gameplay:27708", event_seq=1932))
        cases.append(exited(at="2026-12-27T15:00:00+07:00"))        # exit<start
        cases.append(restarted(gap=999))                             # gap mismatch
        cases.append(restarted(backoff=60, gap=10))                  # backoff>gap
        cases.append(restarted(supervisor_pid=1001,
                               supervisor_identity="bootA:111"))     # same identity
        cases.append(acked(event_key="has space"))
        cases.append(acked(event_key="ghp_secretvalue"))
        cases.append("not a dict")
        cases.append(None)
        cases.append([])
        for i, record in enumerate(cases):
            with self.subTest(case=i):
                self.assert_invalid(record)

    def test_malformed_json_lines(self):
        bad_lines = [
            b'{"schema_version":1,"schema_version":1}',   # duplicate key
            b'{"seq":NaN}',
            b'{"seq":Infinity}',
            b'not json',
            b'',
            b'   ',
            b'\xff\xfe{}',
            b'[' * 5000 + b']' * 5000,
        ]
        for line in bad_lines:
            with self.subTest(line=line[:30]):
                with self.assertRaises(LedgerError):
                    ledger.parse_record_line(line)

    def test_invalid_append_zero_write(self):
        self.append_all([started()])
        size = os.path.getsize(self.path)
        with self.assertRaises(LedgerError):
            ledger.append_record(self.path, heartbeat(seq=-1))
        self.assertEqual(os.path.getsize(self.path), size)


class TestCorruption(LedgerTestCase):
    def test_truncated_tail_corrupt_prefix_counted(self):
        self.append_all([started(), heartbeat()])
        with open(self.path, "ab") as handle:
            handle.write(b'{"schema_version":1,"event_type":"heartb')
        with self.assertRaises(LedgerCorrupt) as ctx:
            ledger.read_ledger(self.path)
        self.assertEqual(ctx.exception.valid_prefix_records, 2)
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:00:50+07:00", probe=alive_probe)
        self.assertEqual(d["reason"], "ledger_corrupt")
        self.assertFalse(d["live"])
        # Append onto corrupt ledger is refused zero-write.
        size = os.path.getsize(self.path)
        with self.assertRaises(LedgerError):
            ledger.append_record(self.path, heartbeat(
                at="2026-12-27T16:00:40+07:00"))
        self.assertEqual(os.path.getsize(self.path), size)

    def test_corrupt_middle_line(self):
        self.append_all([started(), heartbeat()])
        with open(self.path, "rb") as handle:
            lines = handle.read().split(b"\n")
        lines[0] = b'{"schema_version":1}'
        with open(self.path, "wb") as handle:
            handle.write(b"\n".join(lines))
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:00:50+07:00", probe=alive_probe)
        self.assertEqual(d["reason"], "ledger_corrupt")

    def test_blank_line_corrupt(self):
        self.append_all([started()])
        with open(self.path, "ab") as handle:
            handle.write(b"\n")
        with self.assertRaises(LedgerCorrupt):
            ledger.read_ledger(self.path)


class TestRotation(LedgerTestCase):
    def test_rotation_at_boundary_and_retention(self):
        # Small cap forces rotation when the restarted run opens.
        self.append_all([started(), heartbeat(),
                         heartbeat(at="2026-12-27T16:00:40+07:00"),
                         exited(), acked()],
                        max_bytes=1500, retention=2)
        ledger.append_record(self.path, restarted(),
                             max_bytes=1500, retention=2)
        self.assertTrue(os.path.exists(self.path + ".1"))
        records = ledger.read_ledger(self.path, retention=2)
        self.assertEqual(len(records), 6)
        ledger.validate_chain(records)

    def test_heartbeat_at_cap_coalesces_not_blocked(self):
        # Fault injection: segment fills mid-run (heartbeat every 20s,
        # small cap). Heartbeats past the cap must coalesce into the
        # last heartbeat line, never BLOCKED, segment stays bounded,
        # and liveness still reads the freshest heartbeat.
        kw = dict(max_bytes=1024, retention=2)
        self.append_all([started(max_runtime_seconds=21600)], **kw)
        count = None
        for i in range(30):
            count = ledger.append_record(
                self.path,
                heartbeat(at="2026-12-27T16:%02d:20+07:00" % i,
                          seq=1932 + i),
                **kw)
        self.assertLessEqual(os.path.getsize(self.path), 1024 + 512)
        records = ledger.read_ledger(self.path, retention=2)
        self.assertEqual(count, len(records))
        ledger.validate_chain(records)
        last = records[-1]
        self.assertEqual(last["event_type"], "heartbeat")
        self.assertEqual(last["heartbeat_at"], "2026-12-27T16:29:20+07:00")
        self.assertEqual(last["seq"], 1961)
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:29:50+07:00", probe=alive_probe,
            retention=2)
        self.assertTrue(d["live"], d)

    def test_dead_active_reconcile_at_cap_not_blocked(self):
        # Fault injection (Presentation 2026-12-28 deadlock): segment
        # full mid-run, child killed; the reconcile exited append and
        # the ack must land over the cap, unacked evidence must
        # survive, and the restarted run must then rotate cleanly.
        kw = dict(max_bytes=1024, retention=2)
        self.append_all([started()], **kw)
        for i in range(10):
            ledger.append_record(
                self.path,
                heartbeat(at="2026-12-27T16:0%d:20+07:00" % i), **kw)
        # Reconcile append for the killed run lands over the cap.
        ledger.append_record(
            self.path,
            exited(at="2026-12-27T16:10:00+07:00", reason="killed",
                   exit_code=-9),
            **kw)
        records = ledger.read_ledger(self.path, retention=2)
        summary = ledger.validate_chain(records)
        self.assertEqual(summary["state"], "exited")
        ledger.append_record(
            self.path,
            restarted(at="2026-12-27T16:10:10+07:00", gap=10, backoff=5,
                      previous_exit_at="2026-12-27T16:10:00+07:00"),
            **kw)
        self.assertTrue(os.path.exists(self.path + ".1"))
        records = ledger.read_ledger(self.path, retention=2)
        summary = ledger.validate_chain(records)
        self.assertEqual(summary["state"], "active")

    def test_event_exit_and_ack_at_cap_preserve_unacked(self):
        # Event exit + ack at the cap: exit appends over the cap,
        # unacked evidence is visible until the ack lands over the
        # cap too; neither is lost to coalescing/rotation.
        kw = dict(max_bytes=1024, retention=2)
        self.append_all([started()], **kw)
        for i in range(10):
            ledger.append_record(
                self.path,
                heartbeat(at="2026-12-27T16:0%d:20+07:00" % i), **kw)
        ledger.append_record(
            self.path, exited(at="2026-12-27T16:10:00+07:00"), **kw)
        records = ledger.read_ledger(self.path, retention=2)
        summary = ledger.validate_chain(records)
        self.assertIn(("gameplay:27708", 1932), summary["unacked"])
        ledger.append_record(
            self.path, acked(at="2026-12-27T16:10:05+07:00"), **kw)
        records = ledger.read_ledger(self.path, retention=2)
        summary = ledger.validate_chain(records)
        self.assertEqual(summary["unacked"], {})
        keys = [r.get("event_key") for r in records]
        self.assertIn("gameplay:27708", keys)

    def test_heartbeat_coalesce_seq_digit_growth(self):
        # seq 999 -> 1000 makes the heartbeat line one byte longer
        # than the line it would coalesce into: append over the cap
        # once, then coalescing resumes; never BLOCKED, chain valid.
        kw = dict(max_bytes=1024, retention=2)
        self.append_all([started(baseline_seq=999)], **kw)
        for i in range(10):
            ledger.append_record(
                self.path,
                heartbeat(at="2026-12-27T16:0%d:20+07:00" % i, seq=999),
                **kw)
        ledger.append_record(
            self.path,
            heartbeat(at="2026-12-27T16:10:20+07:00", seq=1000), **kw)
        ledger.append_record(
            self.path,
            heartbeat(at="2026-12-27T16:10:40+07:00", seq=1001), **kw)
        records = ledger.read_ledger(self.path, retention=2)
        ledger.validate_chain(records)
        self.assertEqual(records[-1]["seq"], 1001)
        self.assertEqual(records[-1]["heartbeat_at"],
                         "2026-12-27T16:10:40+07:00")

    def test_rotation_never_deletes_unacked_evidence(self):
        # retention=1: second rotation would drop the archive holding
        # the unacked event exit -> refused, evidence preserved.
        kw = dict(max_bytes=1500, retention=1)
        self.append_all([
            started(),
            heartbeat(at="2026-12-27T16:00:20+07:00"),
            heartbeat(at="2026-12-27T16:00:40+07:00"),
            heartbeat(at="2026-12-27T16:01:00+07:00"),
            exited(),
        ], **kw)
        ledger.append_record(self.path, restarted(), **kw)  # rotates
        self.assertTrue(os.path.exists(self.path + ".1"))
        new_run = dict(supervisor_pid=2001, supervisor_identity="bootA:333",
                       child_pid=2002, child_identity="bootA:444")
        ledger.append_record(self.path, heartbeat(
            at="2026-12-27T16:05:30+07:00", **new_run), **kw)
        ledger.append_record(self.path, heartbeat(
            at="2026-12-27T16:05:50+07:00", **new_run), **kw)
        ledger.append_record(self.path, exited(
            at="2026-12-27T16:06:00+07:00",
            started_at="2026-12-27T16:05:10+07:00",
            event_key="gameplay:27709", event_seq=1933, **new_run), **kw)
        # Boundary rotation would drop the archive holding unacked
        # evidence: the restarted record must NOT be refused (that
        # deadlocks liveness at the boundary); it appends over the cap
        # and the unacked evidence survives for a later rotation.
        ledger.append_record(self.path, restarted(
            at="2026-12-27T16:06:10+07:00", gap=10,
            previous_supervisor_pid=2001,
            previous_supervisor_identity="bootA:333",
            previous_child_pid=2002,
            previous_child_identity="bootA:444",
            previous_exit_at="2026-12-27T16:06:00+07:00",
            supervisor_pid=3001, supervisor_identity="bootA:555",
            child_pid=3002, child_identity="bootA:666"), **kw)
        records = ledger.read_ledger(self.path, retention=1)
        summary = ledger.validate_chain(records)
        self.assertEqual(summary["state"], "active")
        keys = [r.get("event_key") for r in records]
        self.assertIn("gameplay:27708", keys)
        self.assertIn(("gameplay:27708", 1932), summary["unacked"])


    def test_default_cap_4mib_flex_sized_ledger_restart_appends(self):
        # Fault injection (Issue #315 Flex 2026-12-28): ledger filled
        # to the old 256KiB cap mid-run (262046B/931 records, 98B
        # headroom); every restarted append then raised
        # rotation_blocked_active zero-write and heartbeat froze.
        # With the 4MiB default the same ledger is far below cap:
        # restarted + heartbeat append with no delete/rotate.
        self.assertEqual(ledger.DEFAULT_MAX_BYTES, 4 * 1024 * 1024)
        lines = [ledger.serialize_record(
            started(max_runtime_seconds=86400))]
        from datetime import datetime, timedelta, timezone
        base = datetime(2026, 12, 27, 16, 0, 20,
                        tzinfo=timezone(timedelta(hours=7)))
        minute = 0
        total = len(lines[0])
        while total <= 262144:
            minute += 1
            at = (base + timedelta(minutes=minute)).isoformat()
            line = ledger.serialize_record(
                heartbeat(at=at, seq=1932 + minute))
            lines.append(line)
            total += len(line)
        with open(self.path, "wb") as handle:
            handle.write(b"".join(lines))
        size = os.path.getsize(self.path)
        self.assertGreater(size, 262144)
        # At the old cap this segment is full (warning, no headroom);
        # at the default cap it is far from full.
        old_status = ledger.cap_status(self.path, max_bytes=262144)
        self.assertTrue(old_status["warning"])
        self.assertLess(old_status["headroom_bytes"], 0)
        # Reconcile exit for the dead run, then restarted appends at
        # the default cap with no archive/rotation/delete needed.
        ledger.append_record(self.path, exited(
            at="2026-12-29T17:59:10+07:00", reason="killed",
            exit_code=-9))
        count = ledger.append_record(self.path, restarted(
            at="2026-12-29T18:00:10+07:00", gap=60, backoff=5,
            previous_exit_at="2026-12-29T17:59:10+07:00"))
        self.assertFalse(os.path.exists(self.path + ".1"))
        new_run = dict(supervisor_pid=2001,
                       supervisor_identity="bootA:333",
                       child_pid=2002, child_identity="bootA:444")
        ledger.append_record(self.path, heartbeat(
            at="2026-12-29T18:00:30+07:00", seq=4000, **new_run))
        records = ledger.read_ledger(self.path)
        self.assertEqual(len(records), count + 1)
        summary = ledger.validate_chain(records)
        self.assertEqual(summary["state"], "active")
        status = ledger.cap_status(self.path)
        self.assertFalse(status["warning"])
        self.assertGreater(status["headroom_bytes"], 3 * 1024 * 1024)

    def test_cap_warning_at_80pct_surfaced_in_assess(self):
        # Early warning (Issue #315): at/above 80% of cap, cap_status
        # and every assess decision surface cap_warning before the
        # segment can fill silently mid-run; below it, no warning.
        kw = dict(max_bytes=1024, retention=2)
        self.append_all([started(max_runtime_seconds=21600)], **kw)
        status = ledger.cap_status(self.path, max_bytes=1024)
        self.assertFalse(status["warning"])
        for i in range(10):
            ledger.append_record(
                self.path,
                heartbeat(at="2026-12-27T16:0%d:20+07:00" % i), **kw)
        status = ledger.cap_status(self.path, max_bytes=1024)
        self.assertGreaterEqual(status["utilization"], 0.8)
        self.assertTrue(status["warning"])
        self.assertEqual(status["warning_ratio"], 0.8)
        d = ledger.assess_liveness(
            self.path, "2026-12-27T16:09:50+07:00", probe=alive_probe,
            retention=2, max_bytes=1024)
        self.assertTrue(d["cap_warning"])
        self.assertEqual(d["cap"]["max_bytes"], 1024)
        # Warning alone is a maintenance signal, not a liveness fail.
        self.assertTrue(d["live"], d)
        with self.assertRaises(LedgerError):
            ledger.cap_status(self.path, max_bytes=100)

    def test_cap_full_mid_run_rotation_after_exit_still_works(self):
        # Cap-full mid-run then clean exit: boundary rotation after
        # exit still seals the segment and the restarted run appends
        # + heartbeats in the fresh segment (no deadlock either way).
        kw = dict(max_bytes=1024, retention=2)
        self.append_all([started()], **kw)
        for i in range(10):
            ledger.append_record(
                self.path,
                heartbeat(at="2026-12-27T16:0%d:20+07:00" % i), **kw)
        self.assertTrue(
            ledger.cap_status(self.path, max_bytes=1024)["warning"])
        ledger.append_record(
            self.path, exited(at="2026-12-27T16:10:00+07:00"), **kw)
        ledger.append_record(
            self.path, acked(at="2026-12-27T16:10:05+07:00"), **kw)
        ledger.append_record(
            self.path,
            restarted(at="2026-12-27T16:10:10+07:00", gap=10,
                      previous_exit_at="2026-12-27T16:10:00+07:00"),
            **kw)
        self.assertTrue(os.path.exists(self.path + ".1"))
        new_run = dict(supervisor_pid=2001,
                       supervisor_identity="bootA:333",
                       child_pid=2002, child_identity="bootA:444")
        ledger.append_record(self.path, heartbeat(
            at="2026-12-27T16:10:30+07:00", **new_run), **kw)
        records = ledger.read_ledger(self.path, retention=2)
        summary = ledger.validate_chain(records)
        self.assertEqual(summary["state"], "active")
        self.assertEqual(records[-1]["event_type"], "heartbeat")


def _concurrent_heartbeat(path, index):
    try:
        ledger.append_record(path, heartbeat(seq=1932))
        return "ok"
    except LedgerError as exc:
        return exc.code


def _concurrent_start(path, index):
    try:
        ledger.append_record(path, started(
            supervisor_pid=5000 + index,
            supervisor_identity="bootA:%d" % (5000 + index),
            child_pid=6000 + index,
            child_identity="bootA:%d" % (6000 + index)))
        return "ok"
    except LedgerError as exc:
        return exc.code


class TestConcurrency(LedgerTestCase):
    def test_concurrent_append_lines_intact(self):
        self.append_all([started()])
        ctx = multiprocessing.get_context("fork")
        with ctx.Pool(8) as pool:
            results = pool.starmap(
                _concurrent_heartbeat,
                [(self.path, i) for i in range(16)])
        self.assertEqual(results, ["ok"] * 16)
        records = ledger.read_ledger(self.path)
        self.assertEqual(len(records), 17)
        ledger.validate_chain(records)

    def test_concurrent_duplicate_supervisor_exactly_one_wins(self):
        ctx = multiprocessing.get_context("fork")
        with ctx.Pool(8) as pool:
            results = pool.starmap(
                _concurrent_start, [(self.path, i) for i in range(8)])
        self.assertEqual(results.count("ok"), 1)
        self.assertEqual(len(ledger.read_ledger(self.path)), 1)


class TestProcessIdentity(unittest.TestCase):
    def test_real_process_identity_and_kill(self):
        if not os.path.exists("/proc/self/stat"):
            self.skipTest("no /proc on this platform")
        proc = subprocess.Popen([sys.executable, "-c",
                                 "import time; time.sleep(30)"])
        try:
            identity = ledger.process_identity(proc.pid)
            self.assertIsNotNone(identity)
            self.assertTrue(ledger.default_probe(proc.pid, identity))
            self.assertFalse(ledger.default_probe(proc.pid, "bootA:1"))
        finally:
            proc.kill()
            proc.wait()
        deadline = time.time() + 5
        while time.time() < deadline \
                and ledger.process_identity(proc.pid) is not None:
            time.sleep(0.05)
        self.assertIsNone(ledger.process_identity(proc.pid))
        self.assertFalse(ledger.default_probe(proc.pid, identity))


class TestUnhashableTypeSeams(LedgerTestCase):
    """QA FAIL PR #299: unhashable/wrong-type field values (list/dict)
    must fail closed with LedgerError / ledger_corrupt / one-line CLI
    JSON exit 2 -- never a raw TypeError or traceback."""

    def run_cli(self, *args):
        here = os.path.dirname(os.path.abspath(__file__))
        return subprocess.run(
            [sys.executable, os.path.join(here, "ledger.py")] + list(args),
            capture_output=True, text=True, timeout=30)

    def test_event_type_unhashable_validate_and_parse(self):
        for bad in (["started"], {"x": 1}, 1, None, True, 1.0):
            with self.subTest(event_type=repr(bad)):
                with self.assertRaises(LedgerError):
                    ledger.validate_record(started(event_type=bad))
                line = json.dumps(started(event_type=bad))
                with self.assertRaises(LedgerError):
                    ledger.parse_record_line(line)
                with self.assertRaises(LedgerError):
                    ledger.parse_record_line(line.encode("utf-8"))

    def test_every_field_list_and_dict_rejected(self):
        builders = [started, heartbeat, exited, acked, restarted]
        for build in builders:
            for field in list(build().keys()):
                for bad in (["x"], {"x": 1}):
                    record = build()
                    record[field] = bad
                    with self.subTest(event=build()["event_type"],
                                      field=field, bad=type(bad).__name__):
                        with self.assertRaises(LedgerError):
                            ledger.validate_record(record)

    def test_role_and_exit_reason_unhashable(self):
        for bad in (["gameplay"], {"x": 1}):
            with self.assertRaises(LedgerError):
                ledger.validate_record(started(role=bad))
            with self.assertRaises(LedgerError):
                ledger.validate_record(exited(reason="event",
                                              exit_reason=bad))

    def test_parse_line_wrong_type(self):
        for bad in (123, ["{}"], {"a": 1}, None, True):
            with self.subTest(line=repr(bad)):
                with self.assertRaises(LedgerError):
                    ledger.parse_record_line(bad)

    def test_corrupt_event_type_ledger_fail_closed_everywhere(self):
        for bad in (["started"], {"x": 1}):
            with self.subTest(event_type=repr(bad)):
                raw = (json.dumps(started(event_type=bad)) + "\n"
                       ).encode("utf-8")
                with open(self.path, "wb") as handle:
                    handle.write(raw)
                with self.assertRaises(LedgerCorrupt):
                    ledger.read_ledger(self.path)
                with self.assertRaises(LedgerCorrupt):
                    ledger.validate_chain([started(event_type=bad)])
                d = ledger.assess_liveness(
                    self.path, "2026-12-27T16:00:50+07:00",
                    probe=alive_probe)
                self.assertFalse(d["live"])
                self.assertEqual(d["reason"], "ledger_corrupt")
                # Append onto the corrupt ledger: LedgerError, zero-write.
                with self.assertRaises(LedgerError):
                    ledger.append_record(self.path, heartbeat())
                with open(self.path, "rb") as handle:
                    self.assertEqual(handle.read(), raw)
                # CLI assess: one strict-JSON line, exit 2, no traceback.
                result = self.run_cli(
                    "assess", "--path", self.path,
                    "--now", "2026-12-27T16:00:50+07:00")
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stderr, "")
                lines = result.stdout.strip().splitlines()
                self.assertEqual(len(lines), 1)
                decision = json.loads(lines[0])
                self.assertFalse(decision["live"])
                self.assertEqual(decision["reason"], "ledger_corrupt")
                # CLI validate: same fail-closed shape.
                result = self.run_cli("validate", "--path", self.path)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stderr, "")
                self.assertFalse(json.loads(result.stdout)["ok"])

    def test_append_unhashable_record_zero_write(self):
        self.append_all([started()])
        with open(self.path, "rb") as handle:
            before = handle.read()
        for bad in (["heartbeat"], {"x": 1}):
            with self.assertRaises(LedgerError):
                ledger.append_record(self.path,
                                     heartbeat(event_type=bad))
        with open(self.path, "rb") as handle:
            self.assertEqual(handle.read(), before)

    def test_cli_validate_missing_or_empty_fail_closed(self):
        result = self.run_cli("validate", "--path", self.path)
        self.assertEqual(result.returncode, 2)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "no_ledger")
        open(self.path, "wb").close()
        result = self.run_cli("validate", "--path", self.path)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(json.loads(result.stdout)["ok"])

    def test_argument_type_seams_fail_closed(self):
        for bad_path in (["x"], {"x": 1}, None, 123, ""):
            with self.subTest(path=repr(bad_path)):
                with self.assertRaises(LedgerError):
                    ledger.read_ledger(bad_path)
                with self.assertRaises(LedgerError):
                    ledger.append_record(bad_path, started())
                d = ledger.assess_liveness(
                    bad_path, "2026-12-27T16:00:50+07:00",
                    probe=alive_probe)
                self.assertFalse(d["live"])
        for bad in (["error"], {"x": 1}, None, "exploded"):
            with self.assertRaises(LedgerError):
                ledger.required_backoff_seconds(bad, 1)
        for bad_count in (["1"], {"x": 1}, True, 0, -1, 1.0):
            with self.assertRaises(LedgerError):
                ledger.required_backoff_seconds("error", bad_count)
        with self.assertRaises(LedgerError):
            ledger.format_timestamp("2026-12-27T16:00:00+07:00")
        with self.assertRaises(LedgerError):
            ledger.format_timestamp(["2026-12-27"])



class TestCli(LedgerTestCase):
    def run_cli(self, *args):
        here = os.path.dirname(os.path.abspath(__file__))
        return subprocess.run(
            [sys.executable, os.path.join(here, "ledger.py")] + list(args),
            capture_output=True, text=True, timeout=30)

    def test_cli_assess_live_and_not_live_one_line_json(self):
        self.append_all([started(), heartbeat()])
        # Probe is /proc-based in CLI; fake PIDs are dead -> not live.
        result = self.run_cli("assess", "--path", self.path,
                              "--now", "2026-12-27T16:00:50+07:00")
        self.assertEqual(result.returncode, 2)
        lines = result.stdout.strip().splitlines()
        self.assertEqual(len(lines), 1)
        decision = json.loads(lines[0])
        self.assertFalse(decision["live"])
        self.assertEqual(decision["reason"], "supervisor_dead")
        result = self.run_cli("validate", "--path", self.path)
        self.assertEqual(result.returncode, 0)
        self.assertTrue(json.loads(result.stdout)["ok"])

    def test_cli_naive_now_fails_closed(self):
        self.append_all([started()])
        result = self.run_cli("assess", "--path", self.path,
                              "--now", "2026-12-27T16:00:50")
        self.assertEqual(result.returncode, 2)
        self.assertFalse(json.loads(result.stdout)["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
