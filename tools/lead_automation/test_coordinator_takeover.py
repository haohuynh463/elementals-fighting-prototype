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
    ACT_DUPLICATE_NON_OFFICIAL, ACT_MALFORMED_TICK_BLOCKED,
    ACT_STALE_HOOK_BLOCKED,
    ACT_UNKNOWN_DEGRADED,
    ACT_VERDICT_OFFICIAL, SCENARIOS as PROD_SCENARIOS, SyncBlocked,
    WatchdogTakeover, parse_comment_trace, simulate_production,
    sync_deployed,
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
                        "kind": "claim", "at": 30.0, "fence": 1,
                        "owner": "Dev-Gameplay"})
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
                               "kind": "claim", "at": 40.0, "fence": 1,
                               "owner": "Dev-Gameplay"})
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
                                 "kind": "done", "at": 430.0, "fence": 1,
                                 "owner": "Dev-Gameplay"})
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


class TraceIngestDuplicateFenceTest(unittest.TestCase):
    """Issue #141 trace-ingest: Issue+PR comments, duplicate fence."""

    def _adapter(self):
        adapter = WatchdogTakeover(deadlines=D)
        adapter.ingest({"trace_id": "a1", "event_id": EVENT,
                        "kind": "assign", "at": 0.0,
                        "owner": "Dev-Gameplay", "head": "abc1234",
                        "work_key": "gameplay:trace-ingest:test"})
        return adapter

    def _comment(self, cid, first, at, extra=""):
        # Real traces carry the assignment work_key; the fence is
        # fail-closed, so fixtures include it unless a test overrides
        # it explicitly (wrong/missing work_key negative cases).
        if "work_key:" not in extra:
            extra = (extra + "\nwork_key: gameplay:trace-ingest:test"
                     ).strip()
        return {"id": cid, "created_at": at,
                "body": f"{first}\n\nevent_id: {EVENT}\n{extra}"}

    def test_pr_only_claim_and_pass_no_false_ping(self):
        # Replay PR #214: CLAIM/PASS only on the PR comment source.
        adapter = self._adapter()
        claim = adapter.ingest_comment(self._comment(
            214001, "[QA] CLAIM + LATE_PICKUP_REPORT — PR #214", 30.0),
            "pr")
        # QA claim owner differs; use worker claim for the ladder:
        self.assertIn(claim["action"],
                      ("accepted", "reject_owner_mismatch"))
        adapter2 = self._adapter()
        adapter2.ingest_comment(self._comment(
            214002, "[Dev-Gameplay] CLAIM — Issue #141", 30.0), "pr")
        self.assertEqual(adapter2.tick(D.ack_s + 1), [])
        adapter2.ingest_comment(self._comment(
            141001, "[Dev-Gameplay] DONE — Issue #141", 60.0), "issue")
        verdict = adapter2.ingest_comment(self._comment(
            214003, "[QA] PASS — exact-head `abc1234`", 70.0), "pr")
        self.assertEqual(verdict["action"], ACT_VERDICT_OFFICIAL)
        self.assertTrue(verdict["expectation_complete"])
        self.assertEqual(adapter2.tick(10 ** 6), [])

    def test_duplicate_verdict_after_winner_non_official(self):
        # Replay PR #217/#218 duplicate verdict after winner ping.
        adapter = self._adapter()
        adapter.ingest_comment(self._comment(
            141010, "[Dev-Gameplay] CLAIM", 30.0), "issue")
        adapter.ingest_comment(self._comment(
            141011, "[Dev-Gameplay] DONE", 60.0), "issue")
        winner = adapter.ingest_comment(self._comment(
            217001, "[QA] PASS — exact-head `abc1234`", 70.0), "pr")
        dupe = adapter.ingest_comment(self._comment(
            217002, "[QA] PASS — exact-head `abc1234`", 80.0), "pr")
        self.assertEqual(winner["action"], ACT_VERDICT_OFFICIAL)
        self.assertEqual(dupe["action"], ACT_DUPLICATE_NON_OFFICIAL)
        self.assertFalse(dupe["accepted"])
        self.assertEqual(dupe["duplicate_attempts"], 1)
        self.assertEqual(dupe["duplicate_sources"], ["pr:217002"])
        # Same comment re-polled from the other source: suppressed,
        # not counted as a second duplicate attempt.
        again = adapter.ingest_comment(self._comment(
            217002, "[QA] PASS — exact-head `abc1234`", 80.0), "issue")
        self.assertEqual(again["action"], ACT_SUPPRESS)
        entry = adapter.trace_events[EVENT]
        self.assertEqual(entry["duplicate_attempts"], 1)
        self.assertTrue(entry["expectation_complete"])

    def test_duplicate_claim_loser_done_non_official(self):
        adapter = self._adapter()
        adapter.ingest_comment(self._comment(
            141020, "[Dev-Gameplay] CLAIM", 30.0), "issue")
        dupe_claim = adapter.ingest_comment(self._comment(
            141021, "[Dev-Gameplay] CLAIM", 40.0), "issue")
        self.assertEqual(dupe_claim["action"],
                         ACT_DUPLICATE_NON_OFFICIAL)
        adapter.ingest_comment(self._comment(
            141022, "[Dev-Gameplay] DONE", 60.0), "issue")
        dupe_done = adapter.ingest_comment(self._comment(
            214020, "[Dev-Gameplay] DONE", 70.0), "pr")
        self.assertEqual(dupe_done["action"],
                         ACT_DUPLICATE_NON_OFFICIAL)
        self.assertEqual(
            adapter.trace_events[EVENT]["duplicate_attempts"], 2)

    def test_pr_unread_tick_unknown_degraded_no_ladder(self):
        adapter = self._adapter()
        actions = adapter.tick(D.ack_s + 1, pr_source_read=False)
        self.assertEqual([a["action"] for a in actions],
                         [ACT_UNKNOWN_DEGRADED])
        self.assertEqual(actions[0]["reason"],
                         "pr_comments_not_read_cannot_assert_silence")
        # Ladder did not advance: a later verified tick pings once.
        self.assertEqual(adapter.tick(D.ack_s + 1,
                                      pr_source_read=False), [])
        actions = adapter.tick(D.ack_s + 2)
        self.assertEqual([a["action"] for a in actions], [ACT_PING])
        self.assertEqual(actions[0]["ping_count"], 1)

    def test_out_of_order_and_wrong_head_and_wrong_event(self):
        adapter = self._adapter()
        adapter.ingest_comment(self._comment(
            141030, "[Dev-Gameplay] CLAIM", 50.0), "issue")
        earlier = adapter.ingest_comment(self._comment(
            214030, "[Dev-Gameplay] CLAIM", 30.0), "pr")
        self.assertEqual(earlier["action"], ACT_SUPPRESS)
        entry = adapter.trace_events[EVENT]
        self.assertEqual(entry["claim_winner"]["comment_id"], 214030)
        self.assertEqual(entry["duplicate_sources"], ["issue:141030"])
        wrong_head = adapter.ingest_comment(self._comment(
            214031, "[QA] PASS — exact-head `fff9999`", 70.0), "pr")
        self.assertEqual(wrong_head["action"], "reject_wrong_head")
        self.assertFalse(entry["expectation_complete"])
        wrong_event = adapter.ingest_comment(self._comment(
            214032, "[QA] PASS — exact-head `abc1234`", 75.0,
            extra="work_key: gameplay:other:event"), "pr")
        self.assertEqual(wrong_event["action"], "reject_wrong_event")
        right = adapter.ingest_comment(self._comment(
            214033, "[QA] PASS — exact-head `abc1234`", 80.0), "pr")
        self.assertEqual(right["action"], ACT_VERDICT_OFFICIAL)
        self.assertTrue(entry["expectation_complete"])

    def test_verdict_missing_head_rejected_fail_closed(self):
        # QA FAIL PR #219 (8066063684): assignment has expected head
        # abc1234 + work_key; verdict with work_key but no head must
        # not become verdict_official or complete the expectation.
        adapter = self._adapter()
        result = adapter.ingest_comment(self._comment(
            219001, "[QA] PASS — no head", 70.0), "pr")
        self.assertFalse(result["accepted"])
        self.assertEqual(result["action"], "reject_wrong_head")
        self.assertEqual(result["reason"], "verdict_head_missing")
        self.assertFalse(result["expectation_complete"])
        entry = adapter.trace_events[EVENT]
        self.assertFalse(entry["expectation_complete"])
        self.assertIsNone(entry["verdict_winner"])
        # A later verdict carrying the exact head still wins.
        right = adapter.ingest_comment(self._comment(
            219002, "[QA] PASS — exact-head `abc1234`", 80.0), "pr")
        self.assertEqual(right["action"], ACT_VERDICT_OFFICIAL)
        self.assertTrue(entry["expectation_complete"])

    def test_verdict_missing_work_key_rejected_fail_closed(self):
        # Same QA FAIL: verdict with exact head but no work_key.
        adapter = self._adapter()
        result = adapter.ingest_comment(
            {"id": 219003, "created_at": 70.0,
             "body": "[QA] PASS — exact-head `abc1234`\n\n"
                     f"event_id: {EVENT}"}, "pr")
        self.assertFalse(result["accepted"])
        self.assertEqual(result["action"], "reject_wrong_event")
        self.assertEqual(result["reason"], "verdict_work_key_missing")
        self.assertFalse(result["expectation_complete"])
        entry = adapter.trace_events[EVENT]
        self.assertFalse(entry["expectation_complete"])
        self.assertIsNone(entry["verdict_winner"])
        # Verdict missing both head and work_key (exact QA repro).
        both = adapter.ingest_comment(
            {"id": 219004, "created_at": 75.0,
             "body": "[QA] PASS — no head no work_key\n\n"
                     f"event_id: {EVENT}"}, "pr")
        self.assertFalse(both["accepted"])
        self.assertIn(both["action"],
                      ("reject_wrong_event", "reject_wrong_head"))
        self.assertFalse(entry["expectation_complete"])
        self.assertIsNone(entry["verdict_winner"])

    def test_parse_comment_trace_rejects_non_trace(self):
        self.assertIsNone(parse_comment_trace(
            {"id": 1, "created_at": 0.0, "body": "hello"}, "issue"))
        self.assertIsNone(parse_comment_trace(
            {"id": 2, "created_at": 0.0,
             "body": "[QA] PASS\nevent_id: x"}, "webhook"))
        parsed = parse_comment_trace(
            {"id": 3, "created_at": "2026-12-25T12:00:00Z",
             "body": "[Lead] ASSIGN Dev-Gameplay — x\n"
                     "event_id: ev-1\nwork_key: k:1"}, "issue")
        self.assertEqual(parsed["kind"], "assign")
        self.assertEqual(parsed["owner"], "Dev-Gameplay")

    def test_trace_state_round_trip_keeps_fence(self):
        adapter = self._adapter()
        adapter.ingest_comment(self._comment(
            141040, "[Dev-Gameplay] CLAIM", 30.0), "issue")
        adapter.ingest_comment(self._comment(
            214040, "[QA] PASS — exact-head `abc1234`", 70.0), "pr")
        restored = WatchdogTakeover.from_dict(
            json.loads(json.dumps(adapter.to_dict())), deadlines=D)
        dupe = restored.ingest_comment(self._comment(
            214041, "[QA] PASS — exact-head `abc1234`", 80.0), "pr")
        self.assertEqual(dupe["action"], ACT_DUPLICATE_NON_OFFICIAL)
        self.assertEqual(restored.tick(10 ** 6), [])

    def test_trace_ingest_scenarios(self):
        for scenario in ("pr_only_claim_pass",
                         "duplicate_verdict_after_winner",
                         "pr_source_unread_no_false_ping",
                         "out_of_order_pr_before_issue_done",
                         "wrong_head_verdict"):
            result = simulate_production(scenario, deadlines=D)
            actions = [row["action"] for row in result["timeline"]]
            self.assertNotIn(ACT_PING, actions, scenario)
            self.assertNotIn(ACT_TAKEOVER, actions, scenario)
        dupe = simulate_production("duplicate_verdict_after_winner",
                                   deadlines=D)
        self.assertEqual(dupe["duplicate_attempts"], 1)
        self.assertTrue(dupe["expectation_complete"])
        degraded = simulate_production(
            "pr_source_unread_no_false_ping", deadlines=D)
        self.assertIn(ACT_UNKNOWN_DEGRADED,
                      [row["action"] for row in degraded["timeline"]])


class TakeoverDuplicateFencePoisonTest(unittest.TestCase):
    """Issue #259 fault-injection takeover/duplicate (2026-12-26):
    stale/future-fence or wrong-owner CLAIM/DONE must not poison the
    duplicate-fence winner slot, a stale/missing/future-fence verdict
    must not become official after takeover, and malformed records
    must fail closed instead of crashing ingest."""

    def _comment(self, cid, first, at, extra=""):
        return {"id": cid, "created_at": at,
                "body": f"{first}\n\nevent_id: {EVENT}\n{extra}"}

    def _taken_over(self, claim_first=True):
        adapter = WatchdogTakeover(deadlines=D)
        adapter.ingest({"trace_id": "a1", "event_id": EVENT,
                        "kind": "assign", "at": 0.0,
                        "owner": "Dev-Gameplay", "fence": 1,
                        "head": "abc1234",
                        "work_key": "gameplay:trace-ingest:test"})
        if claim_first:
            adapter.ingest({"trace_id": "c1", "event_id": EVENT,
                            "kind": "claim", "at": 30.0,
                            "owner": "Dev-Gameplay", "fence": 1})
            base = 30.0 + D.heartbeat_s + 1
        else:
            base = D.ack_s + 1
        for now in (base, base + D.ping_interval_s,
                    base + 2 * D.ping_interval_s):
            adapter.tick(now, status_updated_at=now)
        self.assertEqual(adapter.coordinator.tracked[EVENT].fence, 2)
        return adapter

    def test_stale_done_comment_does_not_poison_winner(self):
        adapter = self._taken_over()
        stale = adapter.ingest_comment(self._comment(
            101, "[Dev-Gameplay] DONE", 2200.0, "fence: 1"), "issue")
        self.assertEqual(stale["action"], ACT_REJECT_STALE_FENCE)
        self.assertIsNone(adapter.trace_events[EVENT]["done_winner"])
        claim = adapter.ingest_comment(self._comment(
            102, "[Dev-Gameplay] CLAIM", 2210.0, "fence: 2"), "issue")
        done = adapter.ingest_comment(self._comment(
            103, "[Dev-Gameplay] DONE", 2220.0, "fence: 2"), "issue")
        self.assertTrue(claim["accepted"])
        self.assertTrue(done["accepted"])
        self.assertEqual(
            adapter.trace_events[EVENT]["done_winner"]["comment_id"],
            103)
        self.assertEqual(
            adapter.coordinator.tracked[EVENT].assignment.state, DONE)

    def test_stale_and_future_claim_comment_do_not_poison_winner(self):
        for cid, fence, action in ((201, 1, ACT_REJECT_STALE_FENCE),
                                   (202, 99, "reject_unknown_fence")):
            adapter = self._taken_over(claim_first=False)
            bad = adapter.ingest_comment(self._comment(
                cid, "[Dev-Gameplay] CLAIM", 1300.0,
                f"fence: {fence}"), "issue")
            self.assertEqual(bad["action"], action)
            self.assertIsNone(
                adapter.trace_events[EVENT]["claim_winner"])
            good = adapter.ingest_comment(self._comment(
                cid + 10, "[Dev-Gameplay] CLAIM", 1310.0, "fence: 2"),
                "issue")
            self.assertTrue(good["accepted"])

    def test_wrong_owner_claim_comment_does_not_poison_winner(self):
        adapter = self._taken_over(claim_first=False)
        bad = adapter.ingest_comment(self._comment(
            301, "[QA] CLAIM", 1300.0, "fence: 2"), "pr")
        self.assertEqual(bad["action"], "reject_owner_mismatch")
        self.assertIsNone(adapter.trace_events[EVENT]["claim_winner"])
        good = adapter.ingest_comment(self._comment(
            302, "[Dev-Gameplay] CLAIM", 1310.0, "fence: 2"), "issue")
        self.assertTrue(good["accepted"])

    def test_verdict_fence_checked_after_takeover(self):
        cases = (("fence: 1", "verdict_fence_stale"),
                 ("", "verdict_fence_stale"),
                 ("fence: 99", "verdict_fence_future"))
        for extra, reason in cases:
            adapter = self._taken_over()
            body_extra = ("work_key: gameplay:trace-ingest:test\n"
                          + extra).strip()
            verdict = adapter.ingest_comment(self._comment(
                401, "[QA] PASS — exact-head `abc1234`", 2200.0,
                body_extra), "pr")
            self.assertFalse(verdict["accepted"], extra)
            self.assertEqual(verdict["reason"], reason, extra)
            entry = adapter.trace_events[EVENT]
            self.assertIsNone(entry["verdict_winner"])
            self.assertFalse(entry["expectation_complete"])
            good = adapter.ingest_comment(self._comment(
                402, "[QA] PASS — exact-head `abc1234`", 2210.0,
                "work_key: gameplay:trace-ingest:test\nfence: 2"),
                "pr")
            self.assertEqual(good["action"], ACT_VERDICT_OFFICIAL)
            self.assertTrue(good["expectation_complete"])

    def test_malformed_records_rejected_fail_closed(self):
        import math
        adapter = self._taken_over()
        base = {"trace_id": "m1", "event_id": EVENT, "kind": "claim",
                "at": 2200.0, "owner": "Dev-Gameplay", "fence": 2}
        patches = ({"fence": None}, {"fence": "2"}, {"fence": [2]},
                   {"fence": {}}, {"fence": math.nan},
                   {"fence": math.inf}, {"fence": True},
                   {"fence": 1.9}, {"fence": -1},
                   {"at": True}, {"at": math.nan}, {"at": math.inf},
                   {"at": 10 ** 400}, {"at": -(10 ** 400)},
                   {"trace_id": [1]}, {"comment_id": [1]},
                   {"event_id": [1]}, {"owner": [1]},
                   {"owner": None}, {"owner": ""},
                   {"head": 123}, {"kind": "explode"})
        for patch in patches:
            record = dict(base, **patch)
            result = adapter.ingest(record)  # must not raise
            self.assertFalse(result["accepted"], patch)
            self.assertEqual(result["action"],
                             "reject_malformed_record", patch)
        self.assertEqual(adapter.ingest("not-a-dict")["action"],
                         "reject_malformed_record")
        # Malformed records are not marked processed: the corrected
        # record with the same trace_id still lands.
        self.assertTrue(adapter.ingest(base)["accepted"])

    def test_missing_owner_claim_does_not_poison_winner(self):
        # QA FAIL PR #268: claim owner=None was accepted, claimed the
        # winner slot, and the legitimate owner's CLAIM was then
        # suppress_duplicate. Missing owner must fail closed for
        # claim/done/verdict without setting winner/processed.
        for kind in ("claim", "done", "verdict"):
            adapter = WatchdogTakeover(deadlines=D)
            adapter.ingest({"trace_id": "a1", "event_id": EVENT,
                            "kind": "assign", "at": 0.0,
                            "owner": "Dev-Gameplay", "fence": 1})
            for owner in (None, ""):
                bad = adapter.ingest(
                    {"trace_id": f"bad-{kind}-{owner!r}",
                     "event_id": EVENT, "kind": kind, "at": 10.0,
                     "owner": owner, "fence": 1,
                     "comment_id": 401})
                self.assertFalse(bad["accepted"], (kind, owner))
                self.assertEqual(bad["action"],
                                 "reject_malformed_record",
                                 (kind, owner))
            entry = adapter.trace_events.get(EVENT, {})
            self.assertIsNone(entry.get("claim_winner"))
            self.assertIsNone(entry.get("done_winner"))
            self.assertIsNone(entry.get("verdict_winner"))
            good = adapter.ingest(
                {"trace_id": "good-claim", "event_id": EVENT,
                 "kind": "claim", "at": 20.0,
                 "owner": "Dev-Gameplay", "fence": 1,
                 "comment_id": 402})
            self.assertTrue(good["accepted"], kind)


def _stale_hook_snapshot(**hook_overrides):
    sha = "a" * 40
    snapshot = {
        "hook": {"polled_at": "2026-12-26T13:24:00+07:00",
                 "status_seq": 1268, "main_sha": sha,
                 "reason": "watchdog"},
        "observed": {"checked_at": "2026-12-26T13:24:00+07:00",
                     "status_seq": 1268, "main_sha": sha,
                     "open_prs": 20},
        "thresholds": {"max_payload_age_s": 600, "max_seq_lag": 10}}
    snapshot["hook"].update(hook_overrides)
    return snapshot


class StaleHookGateWiringTest(unittest.TestCase):
    """PR #261 fix: gate wired into the production ping/takeover tick."""

    def _adapter(self):
        adapter = WatchdogTakeover(deadlines=D)
        adapter.ingest({"trace_id": "t-assign", "event_id": EVENT,
                        "kind": "assign", "at": 0.0,
                        "owner": "Dev-Gameplay"})
        return adapter

    def test_stale_snapshot_blocks_ping_zero_write(self):
        adapter = self._adapter()
        before = json.dumps(adapter.to_dict(), sort_keys=True)
        stale = _stale_hook_snapshot(
            polled_at="2026-12-26T07:03:00+07:00", status_seq=1128)
        actions = adapter.tick(D.ack_s + 1,
                               stale_hook_snapshot=stale)
        self.assertEqual([a["action"] for a in actions],
                         [ACT_STALE_HOOK_BLOCKED])
        self.assertEqual(actions[0]["classification"], "stale")
        self.assertEqual(actions[0]["writes"], 0)
        # Zero-write: state byte-identical, ladder not advanced.
        self.assertEqual(json.dumps(adapter.to_dict(), sort_keys=True),
                         before)
        # A later fresh tick still pings exactly once (dedupe intact).
        fresh = adapter.tick(D.ack_s + 1,
                             stale_hook_snapshot=_stale_hook_snapshot())
        self.assertEqual([a["action"] for a in fresh], [ACT_PING])
        self.assertEqual(adapter.tick(
            D.ack_s + 1,
            stale_hook_snapshot=_stale_hook_snapshot()), [])

    def test_invalid_snapshot_blocks_takeover_zero_write(self):
        adapter = self._adapter()
        adapter.ingest({"trace_id": "t-claim", "event_id": EVENT,
                        "kind": "claim", "at": 30.0, "fence": 1,
                        "owner": "Dev-Gameplay"})
        invalid = _stale_hook_snapshot(watchdog_checked_at=None)
        now = 30.0 + D.heartbeat_s + 1
        for step in range(3):  # would ping/ping/takeover ungated
            actions = adapter.tick(
                now + step * D.ping_interval_s,
                stale_hook_snapshot=invalid)
            self.assertEqual([a["action"] for a in actions],
                             [ACT_STALE_HOOK_BLOCKED])
            self.assertEqual(actions[0]["classification"], "invalid")
        tracked = adapter.coordinator.tracked[EVENT]
        self.assertEqual(tracked.fence, 1)
        self.assertEqual(tracked.takeover_count, 0)

    def test_run_tick_gate_blocks_ingest(self):
        adapter = WatchdogTakeover(deadlines=D)
        stale = _stale_hook_snapshot(status_seq=100)
        report = adapter.run_tick(
            [{"trace_id": "t-assign", "event_id": EVENT,
              "kind": "assign", "at": 0.0, "owner": "Dev-Gameplay"}],
            D.ack_s + 1, stale_hook_snapshot=stale)
        self.assertEqual(report["ingest"], [])
        self.assertEqual(report["writes"], 0)
        self.assertEqual(adapter.coordinator.tracked, {})
        self.assertEqual(adapter.processed_trace_ids, set())

    def test_superseded_and_fence_after_fresh_gate(self):
        # Gate passes fresh; duplicate claim + stale fence still
        # rejected by the existing fence path, takeover fence+1.
        result = simulate_production("stale_hook_gate", deadlines=D)
        actions = [row["action"] for row in result["timeline"]]
        self.assertEqual(actions.count(ACT_STALE_HOOK_BLOCKED), 1)
        self.assertEqual(actions.count(ACT_PING), 1)
        self.assertNotIn(ACT_TAKEOVER, actions)
        adapter = self._adapter()
        adapter.ingest({"trace_id": "t-claim", "event_id": EVENT,
                        "kind": "claim", "at": 30.0, "fence": 1,
                        "owner": "Dev-Gameplay"})
        now = 30.0 + D.heartbeat_s + 1
        fresh = _stale_hook_snapshot()
        adapter.tick(now, stale_hook_snapshot=fresh)
        adapter.tick(now + D.ping_interval_s,
                     stale_hook_snapshot=fresh)
        actions = adapter.tick(now + 2 * D.ping_interval_s,
                               stale_hook_snapshot=fresh)
        self.assertEqual(actions[-1]["action"], ACT_TAKEOVER)
        self.assertEqual(actions[-1]["new_fence"], 2)
        old = adapter.ingest({"trace_id": "t-old-done",
                              "event_id": EVENT, "kind": "done",
                              "at": now + 2 * D.ping_interval_s + 10,
                              "fence": 1, "owner": "Dev-Gameplay"})
        self.assertFalse(old["accepted"])

    def test_cli_tick_stale_snapshot_no_state_write(self):
        import os
        import tempfile
        import watchdog_takeover
        with tempfile.TemporaryDirectory() as tmp:
            state = os.path.join(tmp, "state.json")
            snap = os.path.join(tmp, "snapshot.json")
            with open(snap, "w", encoding="utf-8") as handle:
                json.dump(_stale_hook_snapshot(status_seq=100), handle)
            code = watchdog_takeover.main(
                ["tick", "--state", state, "--now", "1000",
                 "--stale-hook-snapshot", snap])
            self.assertEqual(code, 2)
            self.assertFalse(os.path.exists(state))
            with open(snap, "w", encoding="utf-8") as handle:
                json.dump(_stale_hook_snapshot(), handle)
            code = watchdog_takeover.main(
                ["tick", "--state", state, "--now", "1000",
                 "--stale-hook-snapshot", snap])
            self.assertEqual(code, 0)
            self.assertTrue(os.path.exists(state))
            # Duplicate-key snapshot file: invalid, state untouched.
            with open(state, encoding="utf-8") as handle:
                before = handle.read()
            with open(snap, "w", encoding="utf-8") as handle:
                handle.write('{"hook": {}, "hook": {}}')
            code = watchdog_takeover.main(
                ["tick", "--state", state, "--now", "1001",
                 "--stale-hook-snapshot", snap])
            self.assertEqual(code, 2)
            with open(state, encoding="utf-8") as handle:
                self.assertEqual(handle.read(), before)



class TestProductionWiringLivePath(unittest.TestCase):
    """Issue #259: live caller -> tick/coordinator -> persisted state."""

    def _cmd_check(self, tmp, expectations, traces_payload=None,
                   now=1_800_000_000, extra=None):
        import io
        from contextlib import redirect_stdout
        from types import SimpleNamespace
        import watchdog
        exp_path = f"{tmp}/expectations.json"
        state_path = f"{tmp}/state.json"
        with open(exp_path, "w", encoding="utf-8") as handle:
            json.dump({"expectations": expectations}, handle)
        import os
        if not os.path.exists(state_path):
            with open(state_path, "w", encoding="utf-8") as handle:
                json.dump({}, handle)
        traces_file = None
        if traces_payload is not None:
            traces_file = f"{tmp}/traces.json"
            with open(traces_file, "w", encoding="utf-8") as handle:
                if isinstance(traces_payload, str):
                    handle.write(traces_payload)
                else:
                    json.dump(traces_payload, handle)
        args = SimpleNamespace(
            expectations=exp_path, state=state_path, now_epoch=now,
            traces_file=traces_file, bells="", dry_run=False,
            checked_at_epoch=None, seq=None, current_seq=None)
        for key, value in (extra or {}).items():
            setattr(args, key, value)
        out = io.StringIO()
        with redirect_stdout(out):
            code = watchdog.cmd_check(args)
        return code, json.loads(out.getvalue()), exp_path, state_path

    def _claimed(self, now=1_800_000_000):
        return {"event_id": EVENT, "role": "platform", "issue": 259,
                "kind": "heartbeat", "state": "claimed",
                "progress_rank": 1, "work_key": "platform:cg5:v1",
                "fence": 1, "assigned_at_epoch": now - 300,
                "last_trace_epoch": now - 300, "threshold_s": 120}

    def test_cmd_check_runs_coordinator_and_persists_dedupe(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            code, payload, exp_path, state_path = self._cmd_check(
                tmp, [self._claimed()])
            self.assertEqual(code, 10)
            self.assertEqual(
                [(a["action"], a["ping_number"])
                 for a in payload["coordinator_actions"]],
                [("auto_ping", 1)])
            with open(state_path, encoding="utf-8") as handle:
                state = json.load(handle)
            self.assertTrue(state["coordinator"]["sent"])
            # Replay same instant from persisted state: dedupe key
            # survives restart, no duplicate ping.
            code2, payload2, _, _ = self._cmd_check(
                tmp, [self._claimed()])
            self.assertEqual(payload2["coordinator_actions"], [])

    def test_cmd_check_issue_pr_comments_ingested_before_ping(self):
        import tempfile
        now = 1_800_000_000
        body = ("[Dev-Platform] HEARTBEAT — Issue #259\n"
                f"event_id: {EVENT}\n"
                "progress: wiring code written, tests running\n"
                "target_files: [tools/lead_automation/watchdog.py]\n"
                "current_step: fault-injection\n"
                "evidence: head abc123\n"
                "next_step: PR + CI exact-head\n"
                "next_checkpoint_at: 2027-01-15T16:00:00+07:00\n"
                "blocker: none\n")
        comment = {"id": 4242, "body": body,
                   "created_at": now - 10}
        with tempfile.TemporaryDirectory() as tmp:
            code, payload, exp_path, _ = self._cmd_check(
                tmp, [self._claimed(now)],
                traces_payload={"issue_comments": [comment],
                                "pr_comments": [dict(comment)]},
                now=now)
            self.assertEqual(payload["coordinator_actions"], [])
            with open(exp_path, encoding="utf-8") as handle:
                exps = json.load(handle)["expectations"]
            self.assertEqual(exps[0]["last_trace_epoch"], now - 10)

    def test_cmd_check_stale_snapshot_gates_coordinator(self):
        import tempfile
        now = 1_800_000_000
        with tempfile.TemporaryDirectory() as tmp:
            code, payload, _, _ = self._cmd_check(
                tmp, [self._claimed(now)], now=now,
                extra={"checked_at_epoch": now - 3600,
                       "seq": 10, "current_seq": 11})
            self.assertEqual(payload["coordinator_actions"], [])
            results = [o.get("result")
                       for o in payload["observations"]]
            self.assertIn("stale_replay_rejected", results)
            self.assertIn("coordinator_skipped_stale_or_malformed",
                          results)

    def test_takeover_run_tick_comments_and_unread_pr_degrades(self):
        adapter = WatchdogTakeover()
        assign = {"id": 1, "created_at": 0,
                  "body": f"[Lead] ASSIGN Dev-Gameplay x — Issue #259\n"
                          f"event_id: {EVENT}\nfence: 1\n"}
        claim = {"id": 2, "created_at": 10,
                 "body": f"[Dev-Gameplay] CLAIM — Issue #259\n"
                         f"event_id: {EVENT}\nfence: 1\n"}
        report = adapter.run_tick(
            [], 20.0, issue_comments=[assign, claim],
            pr_comments=[dict(claim)])
        self.assertTrue(any(r.get("accepted")
                            for r in report["ingest"]))
        self.assertEqual(report["counters"]
                         ["duplicate_records_suppressed"], 1)
        # PR source unread: no silence ladder, unknown_degraded.
        adapter2 = WatchdogTakeover()
        report2 = adapter2.run_tick(
            [], 100000.0, issue_comments=[assign, claim])
        self.assertEqual([a["action"] for a in report2["actions"]],
                         [ACT_UNKNOWN_DEGRADED])

    def test_takeover_cli_events_dict_comments_sources(self):
        import os
        import tempfile
        import watchdog_takeover
        with tempfile.TemporaryDirectory() as tmp:
            state = os.path.join(tmp, "state.json")
            events = os.path.join(tmp, "events.json")
            assign = {"id": 1, "created_at": 0,
                      "body": "[Lead] ASSIGN Dev-Gameplay x\n"
                              f"event_id: {EVENT}\nfence: 1\n"}
            with open(events, "w", encoding="utf-8") as handle:
                json.dump({"records": [],
                           "issue_comments": [assign],
                           "sources_read": ["issue"]}, handle)
            code = watchdog_takeover.main(
                ["tick", "--state", state, "--now", "100000",
                 "--events", events])
            self.assertEqual(code, 0)
            self.assertTrue(os.path.exists(state))
            with open(state, encoding="utf-8") as handle:
                saved = json.load(handle)
            self.assertIn(EVENT, json.dumps(saved))


    def test_cmd_check_malformed_traces_gates_coordinator(self):
        # QA FAIL PR #271: malformed traces file must not manufacture
        # a coordinator auto_ping/escalate from a blind spot, while
        # alert evaluation still runs.
        import tempfile
        for payload in ("{not json", {"traces": "x"},
                        {"issue_comments": "abc"},
                        # Element-level malformed (QA FAIL PR #271
                        # re-verdict): non-object elements must gate
                        # the coordinator too, never fail open into
                        # an auto_ping from an unreadable trace.
                        {"traces": [1]}, {"traces": [1, 2]},
                        [1], {"issue_comments": [1]},
                        {"pr_comments": [1]},
                        {"issue_comments": ["x"]},
                        {"pr_comments": [None]},
                        {"traces": [{"event_id": EVENT}, 1]},
                        {"issue_comments": [{"id": 1, "body": 2}]},
                        {"issue_comments": None},
                        {"pr_comments": None}):
            with tempfile.TemporaryDirectory() as tmp:
                code, out, _, _ = self._cmd_check(
                    tmp, [self._claimed()], traces_payload=payload)
                self.assertEqual(out["coordinator_actions"], [],
                                 payload)
                results = [o.get("result")
                           for o in out["observations"]]
                self.assertIn("trace_file_malformed", results)
                self.assertIn(
                    "coordinator_skipped_stale_or_malformed", results)
                # Replay of the same malformed payload still
                # manufactures no ping (no duplicate on re-read).
                code2, out2, _, _ = self._cmd_check(
                    tmp, [self._claimed()], traces_payload=payload)
                self.assertEqual(out2["coordinator_actions"], [],
                                 payload)

    def test_cmd_check_field_malformed_traces_gate_coordinator(self):
        # QA FAIL PR #271 exact-head ac3269f: a trace element that
        # is an object but whose fields are the wrong type crashed
        # cmd_check (event_id list/dict -> TypeError unhashable in
        # ingest_traces) instead of gating fail-closed.  Every
        # field-level malformed variant must record
        # trace_file_malformed + coordinator_skipped_stale_or_
        # malformed with zero coordinator_actions, alert
        # evaluation still runs, and replay manufactures no ping.
        import tempfile
        now = 1_800_000_000
        valid = {"event_id": EVENT, "role": "platform",
                 "kind": "heartbeat", "id": 7,
                 "timestamp_epoch": now - 10, "fence": 1}
        bad_patches = (
            {"event_id": []}, {"event_id": {}}, {"event_id": 7},
            {"event_id": True}, {"event_id": None}, {"event_id": ""},
            {"role": []}, {"role": {}}, {"role": 7}, {"role": None},
            {"kind": []}, {"kind": {}}, {"kind": 7}, {"kind": None},
            {"id": []}, {"id": {}}, {"id": True}, {"id": 1.5},
            {"timestamp_epoch": []}, {"timestamp_epoch": {}},
            {"timestamp_epoch": True}, {"timestamp_epoch": "junk"},
            {"timestamp_epoch": None, "timestamp": []},
            {"fence": True}, {"fence": "1"}, {"fence": 1.5},
            {"fence": []}, {"fence": 0}, {"generation": {}},
            {"body": 2}, {"body": []}, {"fields": []},
        )
        for patch in bad_patches:
            trace = dict(valid)
            trace.update(patch)
            if patch.get("timestamp_epoch") is None \
                    and "timestamp_epoch" in patch:
                trace.pop("timestamp_epoch")
            payload = {"traces": [trace]}
            with tempfile.TemporaryDirectory() as tmp:
                code, out, _, _ = self._cmd_check(
                    tmp, [self._claimed(now)], traces_payload=payload,
                    now=now)
                self.assertEqual(out["coordinator_actions"], [], patch)
                results = [o.get("result")
                           for o in out["observations"]]
                self.assertIn("trace_file_malformed", results, patch)
                self.assertIn(
                    "coordinator_skipped_stale_or_malformed", results,
                    patch)
                code2, out2, _, _ = self._cmd_check(
                    tmp, [self._claimed(now)], traces_payload=payload,
                    now=now)
                self.assertEqual(out2["coordinator_actions"], [], patch)
        # Comment-element field malformed gates the same way.
        for comment in ({"id": [], "body": "x", "created_at": now},
                        {"id": {}, "body": "x", "created_at": now},
                        {"id": 1, "body": "x", "created_at": []},
                        {"id": 1, "body": "x", "created_at": "junk"}):
            with tempfile.TemporaryDirectory() as tmp:
                code, out, _, _ = self._cmd_check(
                    tmp, [self._claimed(now)],
                    traces_payload={"issue_comments": [comment]},
                    now=now)
                self.assertEqual(out["coordinator_actions"], [], comment)
                results = [o.get("result")
                           for o in out["observations"]]
                self.assertIn("trace_file_malformed", results, comment)
        # Valid structured heartbeat trace still ingests and renews
        # the lease: no gate, no manufactured ping.
        body = ("progress: field validation fix written\n"
                "target_files: [tools/lead_automation/watchdog.py]\n"
                "current_step: fault-injection\n"
                "evidence: head ac3269f\n"
                "next_step: PR + CI exact-head\n"
                "next_checkpoint_at: 2027-01-15T16:00:00+07:00\n"
                "blocker: none\n")
        with tempfile.TemporaryDirectory() as tmp:
            code, out, exp_path, _ = self._cmd_check(
                tmp, [self._claimed(now)],
                traces_payload={"traces": [dict(valid, body=body)]},
                now=now)
            self.assertEqual(out["coordinator_actions"], [])
            results = [o.get("result") for o in out["observations"]]
            self.assertNotIn("trace_file_malformed", results)
            with open(exp_path, encoding="utf-8") as handle:
                exps = json.load(handle)["expectations"]
            self.assertEqual(exps[0]["last_trace_epoch"], now - 10)

    def test_takeover_run_tick_malformed_inputs_fail_closed(self):
        # QA FAIL PR #271: string sources_read must never substring-
        # match into "PR read"; malformed shapes never crash/ping.
        assign = {"id": 1, "created_at": 0,
                  "body": "[Lead] ASSIGN Dev-Gameplay x\n"
                          f"event_id: {EVENT}\nfence: 1\n"}
        claim = {"id": 2, "created_at": 10,
                 "body": "[Dev-Gameplay] CLAIM\n"
                         f"event_id: {EVENT}\nfence: 1\n"}
        cases = [
            dict(sources_read="xprx"), dict(sources_read="pr"),
            dict(sources_read=123), dict(sources_read=["bogus"]),
            dict(sources_read=[1]), dict(issue_comments="abc"),
            dict(issue_comments={"a": 1}),
            dict(issue_comments=["x"]), dict(pr_comments="abc"),
        ]
        for kw in cases:
            adapter = WatchdogTakeover()
            kw.setdefault("issue_comments", [assign, claim])
            report = adapter.run_tick([], 100000.0, **kw)
            self.assertEqual(
                [a["action"] for a in report["actions"]],
                [ACT_MALFORMED_TICK_BLOCKED], kw)
            self.assertEqual(report["ingest"], [], kw)
            self.assertEqual(report["writes"], 0, kw)
            self.assertTrue(report["malformed_input"]["errors"], kw)
        for bad_records in ("abc", [1], 123, None):
            adapter = WatchdogTakeover()
            report = adapter.run_tick(bad_records, 100000.0)
            self.assertEqual(
                [a["action"] for a in report["actions"]],
                [ACT_MALFORMED_TICK_BLOCKED], bad_records)
        # Blocked tick poisons nothing: a later valid issue-only
        # tick still degrades (no silence ping) exactly once.
        adapter = WatchdogTakeover()
        adapter.run_tick([], 100000.0,
                         issue_comments=[assign, claim],
                         sources_read="xprx")
        report = adapter.run_tick([], 100000.0,
                                  issue_comments=[assign, claim])
        self.assertEqual([a["action"] for a in report["actions"]],
                         [ACT_UNKNOWN_DEGRADED])

    def test_takeover_cli_malformed_events_zero_write(self):
        import io
        import os
        import tempfile
        from contextlib import redirect_stdout
        import watchdog_takeover
        payloads = [{"issue_comments": "abc"},
                    {"sources_read": 123},
                    {"sources_read": "xprx"},
                    {"records": "x"}, {"records": [1]},
                    {"records": None}, 123, "{not json"]
        for payload in payloads:
            with tempfile.TemporaryDirectory() as tmp:
                state = os.path.join(tmp, "state.json")
                events = os.path.join(tmp, "events.json")
                with open(state, "w", encoding="utf-8") as handle:
                    handle.write('{"sentinel": true}')
                with open(events, "w", encoding="utf-8") as handle:
                    if isinstance(payload, str):
                        handle.write(payload)
                    else:
                        json.dump(payload, handle)
                out = io.StringIO()
                with redirect_stdout(out):
                    code = watchdog_takeover.main(
                        ["tick", "--state", state, "--now", "100000",
                         "--events", events])
                self.assertEqual(code, 2, payload)
                report = json.loads(out.getvalue())
                self.assertEqual(
                    [a["action"] for a in report["actions"]],
                    [ACT_MALFORMED_TICK_BLOCKED], payload)
                self.assertEqual(report["writes"], 0, payload)
                with open(state, encoding="utf-8") as handle:
                    self.assertEqual(handle.read(),
                                     '{"sentinel": true}', payload)


if __name__ == "__main__":
    unittest.main(verbosity=2)
