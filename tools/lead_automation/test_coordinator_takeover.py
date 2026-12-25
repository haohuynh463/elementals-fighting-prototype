#!/usr/bin/env python3
"""Tests for coordinator_takeover.py (Issue #141).

Fault cases from the ASSIGN acceptance: CLAIM dies / never arrives, ping
does not wake, stale fence revives after takeover, duplicate trace,
stale STATUS, missed checkpoint under fresh heartbeats, run ends
midway. Every fault must end in ping x2 -> escalate + fence+1 takeover
(or a source rejection), never in silence. Positive case: healthy
lifecycle on fence 1 with no coordinator action.
"""

import json
import unittest

from coordinator_takeover import (
    ACT_ESCALATE_LEAD, ACT_REJECT_STALE_FENCE, ACT_TAKEOVER, SCENARIOS,
    Coordinator, measure_overhead, simulate,
)
from fault_injection import (
    ACT_INCIDENT, ACT_PING, ACT_RECONCILE, ACT_SUPPRESS, ASSIGNED, DONE,
    MAX_PINGS, Deadlines,
)
from watchdog_takeover import (
    SCENARIOS as PROD_SCENARIOS, SyncBlocked, WatchdogTakeover,
    simulate_production, sync_deployed,
)

D = Deadlines()
EVENT = "gameplay-coordinator-takeover-wiring-20261225-1725"


def fresh_coord():
    coord = Coordinator(deadlines=D)
    coord.register(EVENT, "Dev-Gameplay", at=0.0)
    return coord


def tick_actions(coord, now, **kw):
    return [a.action for a in coord.tick(now, **kw)]


class PingTakeoverLadderTest(unittest.TestCase):
    def test_claim_never_arrives_pings_twice_then_takeover(self):
        coord = fresh_coord()
        self.assertEqual(tick_actions(coord, D.ack_s + 1), [ACT_PING])
        # Ping interval respected: no second ping early.
        self.assertEqual(tick_actions(coord, D.ack_s + 60), [])
        second = D.ack_s + 1 + D.ping_interval_s
        self.assertEqual(tick_actions(coord, second), [ACT_PING])
        third = second + D.ping_interval_s
        actions = coord.tick(third)
        self.assertEqual([a.action for a in actions],
                         [ACT_ESCALATE_LEAD, ACT_TAKEOVER])
        self.assertEqual(actions[-1].new_fence, 2)
        tracked = coord.tracked[EVENT]
        self.assertEqual(tracked.fence, 2)
        self.assertEqual(tracked.takeover_count, 1)
        self.assertEqual(tracked.assignment.state, ASSIGNED)
        self.assertEqual(tracked.assignment.ping_count, 0)

    def test_ping_does_not_wake_after_claim(self):
        coord = fresh_coord()
        self.assertTrue(coord.accept_trace(EVENT, "claim", 30.0,
                                           fence=1).accepted)
        pings = 0
        takeover_at = None
        now = 30.0
        while now <= D.done_s and takeover_at is None:
            for action in coord.tick(now):
                if action.action == ACT_PING:
                    pings += 1
                if action.action == ACT_TAKEOVER:
                    takeover_at = now
            now += 60.0
        self.assertEqual(pings, MAX_PINGS)
        self.assertIsNotNone(takeover_at)

    def test_replacement_run_also_silent_fences_keep_increasing(self):
        coord = fresh_coord()
        now = 0.0
        while coord.tracked[EVENT].takeover_count < 2 and now <= D.done_s:
            coord.tick(now)
            now += 60.0
        self.assertEqual(coord.tracked[EVENT].fence, 3)
        self.assertEqual(len(coord.tracked[EVENT].escalations), 2)

    def test_missed_checkpoint_pings_despite_fresh_heartbeats(self):
        coord = fresh_coord()
        coord.accept_trace(EVENT, "claim", 30.0, fence=1)
        # Heartbeat every 600s (< heartbeat_s) but never a checkpoint.
        actions = []
        now = 600.0
        while now <= D.checkpoint_s + 3 * D.ping_interval_s:
            coord.accept_trace(EVENT, "heartbeat", now, fence=1)
            actions.extend(coord.tick(now + 1))
            now += 600.0
        kinds = [a.action for a in actions]
        self.assertEqual(kinds.count(ACT_PING), MAX_PINGS)
        self.assertIn(ACT_TAKEOVER, kinds)
        self.assertTrue(all("checkpoint" in a.reason
                            for a in actions if a.action == ACT_PING))

    def test_checkpoint_trace_stops_checkpoint_ladder(self):
        coord = fresh_coord()
        coord.accept_trace(EVENT, "claim", 30.0, fence=1)
        coord.accept_trace(EVENT, "checkpoint", 1200.0, fence=1)
        now = 1800.0
        while now <= D.checkpoint_s + D.ping_interval_s:
            coord.accept_trace(EVENT, "heartbeat", now, fence=1)
            self.assertEqual(coord.tick(now + 1), [])
            now += 600.0


class FenceTest(unittest.TestCase):
    def _taken_over(self):
        coord = fresh_coord()
        coord.accept_trace(EVENT, "claim", 30.0, fence=1)
        now = 30.0
        while coord.tracked[EVENT].fence == 1 and now <= D.done_s:
            coord.tick(now)
            now += 60.0
        self.assertEqual(coord.tracked[EVENT].fence, 2)
        return coord, now

    def test_stale_fence_done_rejected_at_source(self):
        coord, now = self._taken_over()
        result = coord.accept_trace(EVENT, "done", now + 10, fence=1)
        self.assertFalse(result.accepted)
        self.assertEqual(result.action, ACT_REJECT_STALE_FENCE)
        self.assertEqual(result.current_fence, 2)
        # State untouched: replacement run still owns the assignment.
        self.assertEqual(coord.tracked[EVENT].assignment.state, ASSIGNED)
        self.assertEqual(coord.tracked[EVENT].stale_fence_rejections, 1)

    def test_stale_fence_heartbeat_and_claim_also_rejected(self):
        coord, now = self._taken_over()
        for kind in ("claim", "heartbeat", "checkpoint", "blocked"):
            result = coord.accept_trace(EVENT, kind, now + 10, fence=1)
            self.assertFalse(result.accepted, kind)
            self.assertEqual(result.action, ACT_REJECT_STALE_FENCE, kind)

    def test_replacement_run_claims_and_finishes_on_new_fence(self):
        coord, now = self._taken_over()
        self.assertTrue(coord.accept_trace(EVENT, "claim", now + 10,
                                           fence=2).accepted)
        self.assertTrue(coord.accept_trace(EVENT, "done", now + 20,
                                           fence=2).accepted)
        self.assertEqual(coord.tracked[EVENT].assignment.state, DONE)
        self.assertEqual(coord.tick(now + 10 ** 6), [])

    def test_future_fence_and_owner_mismatch_rejected(self):
        coord = fresh_coord()
        future = coord.accept_trace(EVENT, "claim", 10.0, fence=99)
        self.assertFalse(future.accepted)
        self.assertEqual(future.action, "reject_unknown_fence")
        wrong_owner = coord.accept_trace(EVENT, "claim", 10.0, fence=1,
                                         owner="QA")
        self.assertFalse(wrong_owner.accepted)
        self.assertEqual(wrong_owner.action, "reject_owner_mismatch")
        unknown = coord.accept_trace("nope", "claim", 10.0, fence=1)
        self.assertFalse(unknown.accepted)
        bad_kind = coord.accept_trace(EVENT, "explode", 10.0, fence=1)
        self.assertFalse(bad_kind.accepted)

    def test_fence_survives_persistence_round_trip(self):
        coord, now = self._taken_over()
        snapshot = json.loads(json.dumps(coord.to_dict()))
        restored = Coordinator.from_dict(snapshot, deadlines=D)
        self.assertEqual(restored.tracked[EVENT].fence, 2)
        result = restored.accept_trace(EVENT, "done", now + 10, fence=1)
        self.assertFalse(result.accepted)
        self.assertEqual(result.action, ACT_REJECT_STALE_FENCE)
        self.assertTrue(restored.accept_trace(EVENT, "claim", now + 20,
                                              fence=2).accepted)


class DuplicateAndStaleTest(unittest.TestCase):
    def test_duplicate_trace_suppressed_and_counted(self):
        coord = fresh_coord()
        self.assertTrue(coord.accept_trace(EVENT, "claim", 30.0,
                                           fence=1).accepted)
        dupe = coord.accept_trace(EVENT, "claim", 40.0, fence=1)
        self.assertFalse(dupe.accepted)
        self.assertEqual(dupe.action, ACT_SUPPRESS)
        self.assertEqual(
            coord.tracked[EVENT].assignment.duplicates_suppressed, 1)

    def test_duplicate_registration_suppressed(self):
        coord = fresh_coord()
        again = coord.register(EVENT, "Dev-Gameplay", at=10.0)
        self.assertFalse(again.accepted)
        self.assertEqual(again.action, ACT_SUPPRESS)
        self.assertEqual(coord.tracked[EVENT].duplicate_registrations, 1)
        self.assertEqual(coord.tracked[EVENT].fence, 1)

    def test_stale_status_reconciles_and_blocks_takeover(self):
        coord = fresh_coord()
        # Far past every deadline, but STATUS is stale: reconcile only.
        actions = coord.tick(D.done_s + 9999,
                             status_age_s=D.status_stale_s + 1)
        self.assertEqual([a.action for a in actions], [ACT_RECONCILE])
        self.assertEqual(coord.tracked[EVENT].fence, 1)
        self.assertEqual(coord.tracked[EVENT].takeover_count, 0)
        # Fresh STATUS again: ladder resumes from the real ages.
        actions = coord.tick(D.done_s + 9999)
        self.assertEqual(actions[0].action, ACT_PING)

    def test_run_ended_incident_then_takeover_once(self):
        coord = fresh_coord()
        coord.accept_trace(EVENT, "claim", 30.0, fence=1)
        coord.report_run_ended(EVENT, fence=1, blocked_internally=True)
        actions = coord.tick(900.0)
        self.assertEqual([a.action for a in actions],
                         [ACT_INCIDENT, ACT_ESCALATE_LEAD, ACT_TAKEOVER])
        self.assertEqual(actions[0].reason, "blocked_not_reported")
        # Incident is not re-emitted on later ticks for the dead run.
        later = coord.tick(960.0)
        self.assertNotIn(ACT_INCIDENT, [a.action for a in later])

    def test_healthy_lifecycle_no_coordinator_action(self):
        coord = fresh_coord()
        for at, kind in ((30, "claim"), (600, "heartbeat"),
                         (1200, "checkpoint"), (1800, "done")):
            self.assertTrue(coord.accept_trace(EVENT, kind, float(at),
                                               fence=1).accepted)
            self.assertEqual(coord.tick(float(at) + 1), [])
        self.assertEqual(coord.tracked[EVENT].assignment.state, DONE)
        self.assertEqual(coord.tracked[EVENT].takeover_count, 0)
        # Trace after DONE is refused, state stays terminal.
        late = coord.accept_trace(EVENT, "heartbeat", 2000.0, fence=1)
        self.assertFalse(late.accepted)
        self.assertEqual(coord.tracked[EVENT].assignment.state, DONE)


class ScenarioTest(unittest.TestCase):
    def test_every_scenario_terminates_deterministically(self):
        for scenario in SCENARIOS:
            timeline = simulate(scenario, deadlines=D)
            last = timeline[-1]["action"]
            self.assertIn(last, ("terminal", "takeover_complete"),
                          (scenario, timeline[-3:]))
            self.assertNotEqual(last, "horizon_exhausted", scenario)

    def test_claim_dies_scenario_pings_then_takeover(self):
        actions = [row["action"] for row in simulate("claim_dies", D)]
        self.assertEqual(actions.count(ACT_PING), MAX_PINGS)
        self.assertIn(ACT_ESCALATE_LEAD, actions)
        self.assertIn(ACT_TAKEOVER, actions)

    def test_stale_fence_returns_scenario(self):
        timeline = simulate("stale_fence_returns", D)
        actions = [row["action"] for row in timeline]
        self.assertIn(ACT_REJECT_STALE_FENCE, actions)
        self.assertEqual(timeline[-1]["action"], "terminal")
        self.assertEqual(timeline[-1]["reason"], DONE)

    def test_overhead_measurable_and_small(self):
        result = measure_overhead(n_assignments=200, rounds=20)
        self.assertEqual(result["assignments"], 200)
        self.assertLess(result["median_ms"], 50.0)


class WatchdogProductionTest(unittest.TestCase):
    """Production adapter: ingest idempotence, tick dedupe, sync."""

    def _adapter_with_claim(self):
        adapter = WatchdogTakeover(deadlines=D)
        adapter.ingest({"trace_id": "a1", "event_id": EVENT,
                        "kind": "assign", "at": 0.0,
                        "owner": "Dev-Gameplay"})
        adapter.ingest({"trace_id": "c1", "event_id": EVENT,
                        "kind": "claim", "at": 30.0, "fence": 1})
        return adapter

    def test_dead_claim_pings_twice_then_takeover_idempotent_tick(self):
        adapter = WatchdogTakeover(deadlines=D)
        adapter.ingest({"trace_id": "a1", "event_id": EVENT,
                        "kind": "assign", "at": 0.0,
                        "owner": "Dev-Gameplay"})
        first = adapter.tick(D.ack_s + 1)
        self.assertEqual([a["action"] for a in first], [ACT_PING])
        # Hook retry of the same tick emits nothing twice.
        self.assertEqual(adapter.tick(D.ack_s + 1), [])
        adapter.tick(D.ack_s + 1 + D.ping_interval_s)
        actions = adapter.tick(D.ack_s + 1 + 2 * D.ping_interval_s)
        self.assertEqual([a["action"] for a in actions],
                         ["escalate_lead", ACT_TAKEOVER])
        self.assertEqual(actions[-1]["new_fence"], 2)

    def test_duplicate_record_and_empty_heartbeat_suppressed(self):
        adapter = self._adapter_with_claim()
        dupe = adapter.ingest({"trace_id": "c1", "event_id": EVENT,
                               "kind": "claim", "at": 40.0, "fence": 1})
        self.assertEqual(dupe["action"], ACT_SUPPRESS)
        empty = adapter.ingest({"trace_id": "h1", "event_id": EVENT,
                                "kind": "heartbeat", "at": 800.0,
                                "fence": 1, "progress": " "})
        self.assertEqual(empty["action"], "reject_empty_heartbeat")
        # Empty heartbeat did not reset the ladder.
        actions = adapter.tick(30.0 + D.heartbeat_s + 1)
        self.assertEqual([a["action"] for a in actions], [ACT_PING])
        self.assertEqual(
            adapter.counters["duplicate_records_suppressed"], 1)
        self.assertEqual(adapter.counters["empty_heartbeats_rejected"], 1)

    def test_stale_status_reconciles_and_preserves_expectation(self):
        adapter = self._adapter_with_claim()
        actions = adapter.tick(D.done_s + 9999, status_updated_at=0.0)
        self.assertEqual([a["action"] for a in actions], [ACT_RECONCILE])
        tracked = adapter.coordinator.tracked[EVENT]
        self.assertEqual(tracked.fence, 1)
        self.assertEqual(tracked.takeover_count, 0)
        # Fresh STATUS: ladder resumes, expectation was never deleted.
        actions = adapter.tick(D.done_s + 9999,
                               status_updated_at=D.done_s + 9999)
        self.assertEqual(actions[0]["action"], ACT_PING)

    def test_state_round_trip_keeps_fence_and_dedupe(self):
        adapter = self._adapter_with_claim()
        adapter.ingest({"trace_id": "e1", "event_id": EVENT,
                        "kind": "run_ended", "at": 300.0, "fence": 1,
                        "blocked_internally": True})
        actions = adapter.tick(360.0)
        self.assertEqual([a["action"] for a in actions],
                         [ACT_INCIDENT, "escalate_lead", ACT_TAKEOVER])
        restored = WatchdogTakeover.from_dict(
            json.loads(json.dumps(adapter.to_dict())), deadlines=D)
        self.assertEqual(restored.tick(420.0), [])
        stale = restored.ingest({"trace_id": "d1", "event_id": EVENT,
                                 "kind": "done", "at": 430.0, "fence": 1})
        self.assertEqual(stale["action"], ACT_REJECT_STALE_FENCE)

    def test_production_scenarios_all_deterministic(self):
        for scenario in PROD_SCENARIOS:
            result = simulate_production(scenario, deadlines=D)
            actions = [row["action"] for row in result["timeline"]]
            self.assertTrue(actions, scenario)
            if scenario in ("dead_claim", "ping_no_wake",
                            "empty_heartbeat", "end_without_terminal"):
                self.assertIn(ACT_TAKEOVER, actions, scenario)
                self.assertEqual(result["fence"], 2, scenario)
            if scenario == "duplicate_claim_pr":
                self.assertEqual(result["final_state"], DONE)
                self.assertEqual(
                    result["counters"]["duplicate_records_suppressed"], 2)
            if scenario == "stale_status":
                self.assertEqual(result["final_state"], DONE)
                self.assertEqual(result["takeover_count"], 0)

    def test_sync_dry_run_apply_and_hash_block(self):
        import hashlib
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "src")
            deployed = os.path.join(tmp, "deployed")
            os.makedirs(os.path.join(source, "tools/lead_automation"))
            os.makedirs(deployed)
            payload = b"watchdog-bytes\n"
            with open(os.path.join(
                    source, "tools/lead_automation/watchdog_takeover.py"),
                    "wb") as handle:
                handle.write(payload)
            with open(os.path.join(deployed, "watchdog_takeover.py"),
                      "wb") as handle:
                handle.write(b"old\n")
            manifest = {"version": "test", "files": [{
                "repo_path": "tools/lead_automation/watchdog_takeover.py",
                "local_name": "watchdog_takeover.py",
                "sha256": hashlib.sha256(payload).hexdigest()}]}
            dry = sync_deployed(manifest, source, deployed)
            self.assertEqual(dry["files"][0]["action"], "copy")
            with open(os.path.join(deployed, "watchdog_takeover.py"),
                      "rb") as handle:
                self.assertEqual(handle.read(), b"old\n")  # dry-run no-op
            applied = sync_deployed(manifest, source, deployed,
                                    apply=True, now=0.0)
            self.assertEqual(
                applied["files"][0]["deployed_after_sha256"],
                hashlib.sha256(payload).hexdigest())
            self.assertTrue(os.path.exists(
                applied["files"][0]["backup"]))
            bad = {"version": "test", "files": [dict(
                manifest["files"][0], sha256="0" * 64)]}
            with self.assertRaises(SyncBlocked):
                sync_deployed(bad, source, deployed, apply=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
