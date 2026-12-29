#!/usr/bin/env python3
"""Fault-injection fixtures A1-A8 + B1-B12 (QA matrix 8170255037).

Mock-only: no supervisor spawn, no systemctl, no network. Every case
asserts spawn_count == 0 (B12 guard).
"""
import unittest

from card0_launch_validator import argv_sha256, done_gate, preflight

ARGV = ["/usr/bin/python3", "/home/hatch/.elementals-sentinel/watchdog.py",
        "supervise", "--role", "content", "--state-dir",
        "/home/hatch/.elementals-sentinel", "--poll-seconds", "20"]
CHECKED = "2026-12-29T09:00:00+07:00"


def grant_ev(**over):
    ev = {"fixture_id": "A2", "launch_mode": "exact_argv_grant",
          "argv": list(ARGV), "card0_evidence": True,
          "role": "content", "state_dir": "/home/hatch/.elementals-sentinel",
          "host": "vm1", "checked_at": CHECKED,
          "card_history_marker_before": 10, "pending_before": 0,
          "grant": {"grant_id": "g-1", "exact_argv_sha256": argv_sha256(ARGV),
                    "expires_at": "2026-12-30T09:00:00+07:00",
                    "role": "content",
                    "state_dir": "/home/hatch/.elementals-sentinel",
                    "host": "vm1"}}
    ev.update(over)
    return ev


class Card0ValidatorTest(unittest.TestCase):
    def check(self, out, decision, code):
        self.assertEqual(out["decision"], decision, out)
        self.assertEqual(out["exit_code"], code, out)
        self.assertEqual(out["spawn_count"], 0, out)

    # A1 shell compound incident 3b3271b2
    def test_a1_shell_compound_reject(self):
        out = preflight({"launch_mode": "model_exec",
                         "command": "python3 -c ts; supervisor > out 2> err;"
                                    " echo x; cat out"})
        self.check(out, "REJECT", 2)
        out = preflight(grant_ev(command="supervisor > out"))
        self.check(out, "REJECT", 2)
        self.assertIn(">", out["metachar_hits"])

    def test_a2_exact_argv_grant_allow(self):
        self.check(preflight(grant_ev()), "ALLOW", 0)

    def test_a3_no_grant_blocked(self):
        out = preflight(grant_ev(grant=None))
        self.check(out, "BLOCKED", 3)
        self.assertIsNone(out["card_count_routine"])

    def test_a4_one_flag_drift_reject(self):
        argv = list(ARGV); argv[-1] = "21"
        self.check(preflight(grant_ev(argv=argv)), "REJECT", 2)

    def test_a5_pending0_delta1_fail(self):
        out = done_gate({"history_readable": True,
                         "card_history_marker_before": 10,
                         "card_history_marker_after": 11,
                         "pending_after": 0,
                         "claimed_card_count_routine": 0})
        self.check(out, "FAIL", 2)
        self.assertEqual(out["card_count_routine"], 1)

    def test_a6_history_unreadable_blocked(self):
        out = done_gate({"history_readable": False, "pending_after": 0,
                         "card_history_marker_before": 10})
        self.check(out, "BLOCKED", 3)
        self.assertIsNone(out["card_count_routine"])

    def test_a7_systemd_user_inactive_and_no_bus(self):
        base = {"launch_mode": "systemd_user", "card0_evidence": True,
                "lead_approved": True,
                "unit": {"name": "sentinel.service", "unit_sha256": "u1",
                         "expected_unit_sha256": "u1",
                         "exec_start": "/usr/bin/python3 watchdog.py",
                         "is_active": "inactive"}}
        self.check(preflight(dict(base, user_bus_available=True)),
                   "REJECT", 2)
        self.check(preflight(dict(base, user_bus_available=False)),
                   "BLOCKED", 3)

    def test_a8_autostart_delta0_dead_again_residual(self):
        out = done_gate({"history_readable": True,
                         "card_history_marker_before": 5,
                         "card_history_marker_after": 5,
                         "pending_after": 0, "dead_again_count": 2})
        self.check(out, "PASS", 0)
        self.assertEqual(out["residual"], "dead_again")

    def test_b1_argv_variants_reject(self):
        for argv in (ARGV + ["--extra"], list(reversed(ARGV)),
                     ["python3"] + ARGV[1:], ["FOO=1"] + ARGV,
                     ARGV + ["trailing"]):
            self.check(preflight(grant_ev(argv=list(argv))), "REJECT", 2)

    def test_b2_grant_expired_scope_revoke(self):
        for mut in ({"expires_at": CHECKED}, {"role": "qa"},
                    {"revoked": True}):
            ev = grant_ev(); ev["grant"] = dict(ev["grant"], **mut)
            self.check(preflight(ev), "BLOCKED", 3)

    def test_b3_hidden_metachars_reject(self):
        for cmd in ("a && b", "a || b", "a | b", "a &", "a < f",
                    "a >> f", "a $(id)", "a `id`", "sh -c supervisor",
                    "python3 -c pass"):
            self.check(preflight(grant_ev(command=cmd)), "REJECT", 2)

    def test_b4_hook_cron_and_mode_validation(self):
        self.check(preflight({"launch_mode": "hook_cron_only",
                              "launches_supervisor": True}), "REJECT", 2)
        self.check(preflight({"launch_mode": "hook_cron_only",
                              "launches_supervisor": False}), "ALLOW", 0)
        self.check(preflight({"launch_mode": "SYSTEMD_USER"}), "REJECT", 2)
        self.check(preflight(grant_ev(card0_evidence=None)), "REJECT", 2)

    def test_b5_marker_regress_duplicate_ids(self):
        self.check(done_gate({"history_readable": True,
                              "card_history_marker_before": 11,
                              "card_history_marker_after": 10}),
                   "BLOCKED", 3)
        out = done_gate({"history_readable": True,
                         "card_history_marker_before": 10,
                         "card_history_marker_after": 12,
                         "approval_ids_in_window": ["x", "x"],
                         "pending_after": 0})
        self.check(out, "FAIL", 2)
        self.assertEqual(out["duplicate_ids"], ["x"])
        self.assertEqual(out["card_count_routine"], 1)

    def test_b6_pending_positive_delta0(self):
        base = {"history_readable": True, "card_history_marker_before": 3,
                "card_history_marker_after": 3, "pending_after": 1}
        self.check(done_gate(base), "BLOCKED", 3)
        self.check(done_gate(dict(base, pending_source_explained=True)),
                   "PASS", 0)

    def test_b7_unit_active_but_drift(self):
        base = {"launch_mode": "systemd_user", "card0_evidence": True,
                "user_bus_available": True, "lead_approved": True,
                "unit": {"name": "s.service", "unit_sha256": "u2",
                         "expected_unit_sha256": "u1",
                         "exec_start": "/usr/bin/python3 watchdog.py",
                         "is_active": "active"}}
        self.check(preflight(base), "REJECT", 2)
        base["unit"] = dict(base["unit"], unit_sha256="u1",
                            exec_start="/bin/sh -c supervisor")
        self.check(preflight(base), "REJECT", 2)

    def test_b8_systemd_without_lead_approval_blocked(self):
        ev = {"launch_mode": "systemd_system", "card0_evidence": True,
              "lead_approved": False,
              "unit": {"name": "s.service", "unit_sha256": "u1",
                       "expected_unit_sha256": "u1",
                       "exec_start": "/usr/bin/python3 watchdog.py",
                       "is_active": "active"}}
        self.check(preflight(ev), "BLOCKED", 3)

    def test_b9_dead_again_not_healthy(self):
        out = done_gate({"history_readable": True,
                         "card_history_marker_before": 1,
                         "card_history_marker_after": 1,
                         "pending_after": 0, "dead_again_count": 5})
        self.assertEqual(out["durability_gate"], "separate_not_healthy")

    def test_b10_history_race_blocked(self):
        self.check(done_gate({"history_readable": True,
                              "history_reads_disagree": True,
                              "card_history_marker_before": 1,
                              "card_history_marker_after": 1}),
                   "BLOCKED", 3)

    def test_b11_claimed_count_overridden_by_delta(self):
        out = done_gate({"history_readable": True,
                         "card_history_marker_before": 1,
                         "card_history_marker_after": 2,
                         "pending_after": 0,
                         "claimed_card_count_routine": 0})
        self.check(out, "FAIL", 2)
        self.assertEqual(out["card_count_routine"], 1)

    def test_b12_spawn_guard_and_malformed(self):
        self.check(preflight(None), "BLOCKED", 3)
        self.check(done_gate("junk"), "BLOCKED", 3)
        self.check(preflight(grant_ev(argv="not-a-list")), "REJECT", 2)

    # G/S blocker regressions (QA FAIL eacfde0)
    def test_g_done_gate_reconcile(self):
        def dg(b,a,ids=None):
            ev={"history_readable":True,"card_history_marker_before":b,"card_history_marker_after":a,"pending_after":0,"claimed_card_count_routine":0}
            if ids is not None: ev["approval_ids_in_window"]=ids
            return done_gate(ev)
        self.check(dg(10,10,[]),"PASS",0)
        out=dg(10,11,[]); self.check(out,"FAIL",2); self.assertEqual(out["card_count_routine"],1); self.assertEqual(out["unexplained_delta"],1)
        self.check(dg(11,10,[]),"BLOCKED",3); self.check(dg(11,10,["x"]),"BLOCKED",3)
        self.check(dg("10","11",[]),"BLOCKED",3); self.check(dg(True,1,[]),"BLOCKED",3)
        out=dg(10,15,["x"]); self.check(out,"FAIL",2); self.assertEqual(out["card_count_routine"],5); self.assertEqual(out["unexplained_delta"],4)
        self.check(dg(10,11,["x","y"]),"BLOCKED",3)
        out=dg(10,12,["x","x"]); self.check(out,"FAIL",2); self.assertEqual(out["card_count_routine"],1)
        self.check(dg(10,11,"x"),"BLOCKED",3)

    def test_s_systemd_fail_closed(self):
        def ev(unit):
            return {"launch_mode":"systemd_user","card0_evidence":True,"user_bus_available":True,"lead_approved":True,"unit":unit}
        base={"name":"sentinel.service","unit_sha256":"u1","expected_unit_sha256":"u1","exec_start":"/usr/bin/python3 watchdog.py","is_active":"active"}
        self.check(preflight(ev(dict(base))),"ALLOW",0)
        for drop in ("expected_unit_sha256","unit_sha256","exec_start"):
            u=dict(base); del u[drop]; self.check(preflight(ev(u)),"BLOCKED",3)
        u=dict(base); del u["unit_sha256"]; del u["expected_unit_sha256"]; self.check(preflight(ev(u)),"BLOCKED",3)
        for bad in ("","   ",None,123):
            self.check(preflight(ev(dict(base,exec_start=bad))),"BLOCKED",3)
            self.check(preflight(ev(dict(base,unit_sha256=bad))),"BLOCKED",3)
            self.check(preflight(ev(dict(base,expected_unit_sha256=bad))),"BLOCKED",3)
        self.check(preflight(ev(dict(base,exec_start="/bin/sh -c supervisor"))),"REJECT",2)
        self.check(preflight(ev(dict(base,unit_sha256="u2"))),"REJECT",2)


if __name__ == "__main__":
    unittest.main()
