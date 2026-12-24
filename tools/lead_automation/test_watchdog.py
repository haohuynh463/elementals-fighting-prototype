#!/usr/bin/env python3
"""Fault-injection tests for watchdog P1 ack_rearmed/trace-ingest (#141)."""
import unittest

from tools.lead_automation.watchdog import (
    apply_amendment, benchmark, dry_run_replay, evaluate,
    evaluate_with_expectations, ingest_traces, validate_end_of_run,
    validate_heartbeat,
)

NOW = 1_800_000_000
EVENT = "platform-p1-ack-rearmed-trace-ingest-20261224-1013"


def exp(**over):
    base = {"event_id": EVENT, "role": "platform", "issue": 141,
            "kind": "ack", "state": "assigned",
            "assigned_at_epoch": NOW - 300, "last_trace_epoch": NOW - 300,
            "threshold_s": 120}
    base.update(over)
    return base


def trace(**over):
    base = {"id": "c1", "event_id": EVENT, "role": "platform",
            "kind": "claim", "timestamp_epoch": NOW - 240}
    base.update(over)
    return base


def heartbeat(**over):
    base = trace(kind="heartbeat", timestamp_epoch=NOW - 200,
                 progress="tests written, code in progress",
                 target_files=["tools/lead_automation/watchdog.py"],
                 current_step="implement validator",
                 next_step="open PR",
                 next_checkpoint_at=NOW + 300, blocker="none")
    base.update(over)
    return base


def results(observations):
    return [o.get("result") for o in observations]


class AckRearmedIdempotent(unittest.TestCase):
    def test_amendment_after_claim_checkpoint_done_never_rearms(self):
        for state, rank in [("claimed", 1), ("working", 2), ("done", 3)]:
            with self.subTest(state=state):
                before = exp(state=state, progress_rank=rank,
                             last_trace_epoch=NOW - 240)
                after, obs = apply_amendment(
                    [before],
                    {"event_id": EVENT, "role": "platform", "kind": "ack",
                     "amended_at_epoch": NOW, "amendment_id": "a1"}, NOW)
                self.assertFalse(obs["ack_rearmed"])
                self.assertEqual(obs["result"],
                                 "ack_rearm_suppressed_already_progress")
                self.assertEqual(after[0]["assigned_at_epoch"], NOW - 300)
                self.assertEqual(after[0]["last_trace_epoch"], NOW - 240)
                self.assertEqual(after[0]["state"], state)

    def test_amendment_replay_same_id_is_duplicate_noop(self):
        first, obs1 = apply_amendment(
            [], {"event_id": EVENT, "role": "platform", "kind": "ack",
                 "amended_at_epoch": NOW - 300, "amendment_id": "a1"}, NOW)
        self.assertTrue(obs1["ack_rearmed"])
        second, obs2 = apply_amendment(
            first, {"event_id": EVENT, "role": "platform", "kind": "ack",
                    "amended_at_epoch": NOW, "amendment_id": "a1"}, NOW)
        self.assertEqual(obs2["result"], "ack_rearm_duplicate")
        self.assertFalse(obs2["ack_rearmed"])
        self.assertEqual(second[0]["last_trace_epoch"], NOW - 300)

    def test_rearm_only_assigned_without_progress(self):
        after, obs = apply_amendment(
            [exp()], {"event_id": EVENT, "role": "platform", "kind": "ack",
                      "amended_at_epoch": NOW, "amendment_id": "a2"}, NOW)
        self.assertTrue(obs["ack_rearmed"])
        self.assertEqual(after[0]["last_trace_epoch"], NOW)

    def test_bare_working_assign_expectation_is_not_progress(self):
        # Regression PR #183 CI: lead_automation.assign stamps fresh
        # expectations state="working", last_trace == assigned, no
        # progress_rank.  That must not satisfy ACK: missing trace
        # still alerts on the second overdue poll, and an amendment
        # before any real progress may still re-arm.
        bare = exp(state="working")
        alerts, obs, state, _ = evaluate_with_expectations(
            [bare], {}, {}, NOW)
        self.assertEqual(alerts, [])
        self.assertIn("candidate_first_confirmation", results(obs))
        self.assertNotIn("ack_satisfied_no_alert", results(obs))
        alerts2, _, _, _ = evaluate_with_expectations(
            [exp(state="working")], state, {}, NOW + 60)
        self.assertEqual([(a["event_id"], a["kind"]) for a in alerts2],
                         [(EVENT, "ack")])
        after, amend_obs = apply_amendment(
            [exp(state="working")],
            {"event_id": EVENT, "role": "platform", "kind": "ack",
             "amended_at_epoch": NOW, "amendment_id": "a3"}, NOW)
        self.assertTrue(amend_obs["ack_rearmed"])
        self.assertEqual(after[0]["state"], "assigned")

    def test_stale_status_never_creates_and_wrong_role_malformed_safe(self):
        after, obs = apply_amendment(
            [], {"event_id": EVENT, "role": "platform",
                 "source": "stale-status", "amended_at_epoch": NOW}, NOW)
        self.assertEqual(after, [])
        self.assertEqual(obs["result"], "ack_rearm_stale_ignored")
        after, obs = apply_amendment(
            [exp()], {"event_id": EVENT, "role": "qa",
                      "amended_at_epoch": NOW}, NOW)
        self.assertEqual(obs["result"], "ack_rearm_wrong_role")
        self.assertEqual(after[0]["last_trace_epoch"], NOW - 300)
        for bad in [None, {}, {"event_id": EVENT, "role": "platform",
                               "amended_at_epoch": "not-a-time"}]:
            after, obs = apply_amendment([exp()], bad, NOW)
            self.assertFalse(obs["ack_rearmed"])
            self.assertEqual(after[0]["last_trace_epoch"], NOW - 300)


class TraceIngestBeforeAlert(unittest.TestCase):
    def test_trace_within_deadline_observed_late_no_alert(self):
        # Deadline was NOW-180; CLAIM timestamped NOW-240 (within), only
        # observed at NOW. Ingest-before-alert must not alert pickup-late,
        # on this poll or the next.
        alerts, obs, state, exps = evaluate_with_expectations(
            [exp()], {}, {}, NOW, traces=[trace()])
        self.assertEqual(alerts, [])
        self.assertIn("trace_ingested", results(obs))
        self.assertIn("ack_satisfied_no_alert", results(obs))
        self.assertEqual(exps[0]["state"], "claimed")
        alerts2, obs2, _, _ = evaluate_with_expectations(exps, state, {}, NOW + 60,
                                       traces=[trace()])
        self.assertEqual(alerts2, [])
        self.assertIn("trace_duplicate", results(obs2))

    def test_bare_working_rank1_trace_within_deadline_ingested_no_alert(self):
        # Regression QA FAIL PR #183 8aba350: expectation in the real
        # lead_automation.assign shape (bare state="working",
        # last_trace == assigned, no progress_rank) + rank-1 trace
        # timestamped within deadline, observed late.  Bare working is
        # not progress, so ack/claim/blocked is the first real
        # progress: trace_ingested, no alert on poll 1 or poll 2 --
        # never trace_regression_no_extend / false pickup-late.
        for kind, want_state in [("ack", "claimed"),
                                 ("claim", "claimed"),
                                 ("blocked", "blocked")]:
            with self.subTest(kind=kind):
                alerts, obs, state, exps = evaluate_with_expectations(
                    [exp(state="working")], {}, {}, NOW,
                    traces=[trace(kind=kind)])
                self.assertEqual(alerts, [])
                self.assertIn("trace_ingested", results(obs))
                self.assertNotIn("trace_regression_no_extend",
                                 results(obs))
                self.assertIn("ack_satisfied_no_alert", results(obs))
                self.assertEqual(exps[0]["state"], want_state)
                self.assertEqual(exps[0]["progress_rank"], 1)
                self.assertEqual(exps[0]["last_trace_epoch"], NOW - 240)
                alerts2, _, _, _ = evaluate_with_expectations(
                    exps, state, {}, NOW + 60)
                self.assertEqual(alerts2, [])

    def test_heartbeat_within_deadline_extends_from_trace_time(self):
        heartbeat_exp = exp(kind="heartbeat", state="working",
                            progress_rank=2)
        alerts, obs, _, exps = evaluate_with_expectations(
            [heartbeat_exp], {}, {}, NOW - 100,
            traces=[heartbeat(progress="PR opened, CI running")])
        self.assertEqual(alerts, [])
        self.assertEqual(exps[0]["last_trace_epoch"], NOW - 200)
        self.assertIn("within_threshold", results(obs))

    def test_late_trace_recorded_but_alert_still_fires_second_poll(self):
        late = trace(timestamp_epoch=NOW - 60)  # after deadline NOW-180
        alerts, obs, state, exps = evaluate_with_expectations([exp()], {}, {}, NOW,
                                            traces=[late])
        self.assertEqual(alerts, [])  # first confirmation only
        self.assertIn("trace_late_after_deadline", results(obs))
        self.assertIn("candidate_first_confirmation", results(obs))
        self.assertEqual(exps[0]["state"], "claimed")
        alerts2, obs2, state2, exps2 = evaluate_with_expectations(exps, state, {}, NOW + 60,
                                                traces=[late])
        self.assertEqual(len(alerts2), 1)
        self.assertTrue(alerts2[0]["late_trace"])
        self.assertIn("trace_duplicate", results(obs2))
        # Third poll: same deadline never alerts twice.
        alerts3, _, _, _ = evaluate_with_expectations(exps2, state2, {}, NOW + 120,
                                    traces=[late])
        self.assertEqual(alerts3, [])

    def test_missing_trace_alerts_deterministically_second_poll(self):
        alerts, obs, state, _ = evaluate_with_expectations([exp()], {}, {}, NOW)
        self.assertEqual(alerts, [])
        self.assertIn("candidate_first_confirmation", results(obs))
        alerts2, _, state2, _ = evaluate_with_expectations([exp()], state, {}, NOW + 60)
        self.assertEqual(len(alerts2), 1)
        alerts3, obs3, _, _ = evaluate_with_expectations([exp()], state2, {}, NOW + 120)
        self.assertEqual(alerts3, [])
        self.assertIn("already_alerted", results(obs3))

    def test_done_trace_within_deadline_no_alert_then_amendment_safe(self):
        alerts, _, state, exps = evaluate_with_expectations(
            [exp()], {}, {}, NOW, traces=[trace(kind="done")])
        self.assertEqual(alerts, [])
        self.assertEqual(exps[0]["state"], "done")
        after, obs = apply_amendment(
            exps, {"event_id": EVENT, "role": "platform",
                   "amended_at_epoch": NOW + 600, "amendment_id": "a9"},
            NOW + 600)
        self.assertFalse(obs["ack_rearmed"])
        self.assertEqual(after[0]["state"], "done")


class TraceIdempotencyAndFailSafe(unittest.TestCase):
    def test_duplicate_trace_never_extends_twice(self):
        heartbeat_exp = exp(kind="heartbeat", state="working",
                            progress_rank=2, assigned_at_epoch=NOW - 300,
                            last_trace_epoch=NOW - 300)
        hb = heartbeat(progress="checkpoint: tests pass")
        exps, obs, state = ingest_traces([heartbeat_exp], {}, [hb], NOW)
        self.assertEqual(exps[0]["last_trace_epoch"], NOW - 200)
        # Same id replayed with a forged later timestamp still dedupes.
        replay = dict(hb, timestamp_epoch=NOW - 10)
        exps2, obs2, _ = ingest_traces(exps, state, [replay], NOW)
        self.assertIn("trace_duplicate", results(obs2))
        self.assertEqual(exps2[0]["last_trace_epoch"], NOW - 200)

    def test_empty_heartbeat_never_extends(self):
        heartbeat_exp = exp(kind="heartbeat", state="working",
                            progress_rank=2)
        for body in ["", "   ", None]:
            hb = trace(kind="heartbeat", timestamp_epoch=NOW - 10)
            if body is not None:
                hb["body"] = body
            exps, obs, _ = ingest_traces([heartbeat_exp], {}, [hb], NOW)
            self.assertIn("empty_heartbeat_no_extend", results(obs))
            self.assertEqual(exps[0]["last_trace_epoch"], NOW - 300)

    def test_wrong_role_event_kind_malformed_future_classified(self):
        cases = [
            (trace(role="qa"), "trace_wrong_role"),
            (trace(event_id="other-event"), "trace_wrong_event"),
            (trace(kind="teleport"), "trace_unknown_kind"),
            (trace(timestamp_epoch="not-a-time"),
             "trace_malformed_timestamp"),
            (trace(timestamp_epoch=NOW + 3600), "trace_future_timestamp"),
            ({"event_id": EVENT, "role": "platform", "kind": "claim",
              "timestamp_epoch": NOW - 240}, "trace_malformed"),
            ("not-a-dict", "trace_malformed"),
        ]
        for bad, expected in cases:
            with self.subTest(expected=expected):
                alerts, obs, state, exps = evaluate_with_expectations(
                    [exp()], {}, {}, NOW, traces=[bad])
                self.assertIn(expected, results(obs))
                self.assertEqual(exps[0]["last_trace_epoch"], NOW - 300)
                self.assertEqual(exps[0]["state"], "assigned")
                # Real overdue alert is not swallowed by the bad trace.
                alerts2, _, _, _ = evaluate_with_expectations(exps, state, {}, NOW + 60,
                                            traces=[bad])
                self.assertEqual(len(alerts2), 1)

    def test_iso_timestamp_and_bell_id_trace(self):
        iso_trace = {"bell_id": "abc123", "event_id": EVENT,
                     "role": "platform", "kind": "claim",
                     "created_at": "2027-01-15T08:00:00+07:00"}
        # NOW is 2027-01-15T15:06:40+07:00 approx; use explicit epoch math
        # via a trace one minute after assignment instead of wall dates.
        exps, obs, _ = ingest_traces(
            [exp(assigned_at_epoch=0, last_trace_epoch=0)], {},
            [dict(iso_trace, created_at="1970-01-01T07:01:00+07:00")], 120)
        self.assertIn("trace_ingested", results(obs))
        self.assertEqual(exps[0]["last_trace_epoch"], 60)

    def test_regression_after_done_no_extend(self):
        done_exp = exp(state="done", progress_rank=3,
                       last_trace_epoch=NOW - 240)
        exps, obs, _ = ingest_traces(
            [done_exp], {}, [trace(id="c2", timestamp_epoch=NOW - 10)], NOW)
        self.assertIn("trace_regression_no_extend", results(obs))
        self.assertEqual(exps[0]["state"], "done")
        self.assertEqual(exps[0]["last_trace_epoch"], NOW - 240)


class HeartbeatSchemaContinuationGate(unittest.TestCase):
    """CG-2 fault injection: schema/unchanged/end-of-run (Issue #141)."""

    def hb_exp(self, **over):
        base = {"kind": "heartbeat", "state": "claimed",
                "progress_rank": 1, "threshold_s": 600}
        base.update(over)
        return exp(**base)

    def test_one_line_heartbeat_rejected_no_extend_incident(self):
        exps, obs, state = ingest_traces(
            [self.hb_exp()], {},
            [trace(kind="heartbeat", body="still working",
                   timestamp_epoch=NOW - 10)], NOW)
        self.assertIn("heartbeat_schema_rejected_no_extend", results(obs))
        self.assertEqual(exps[0]["last_trace_epoch"], NOW - 300)
        self.assertTrue(state["incidents"])
        self.assertEqual(obs[0]["recommended_action"],
                         "lead_ping_worker_heartbeat_or_blocked")

    def test_missing_each_required_field_rejected(self):
        for field in ["progress", "next_step", "next_checkpoint_at",
                      "blocker"]:
            with self.subTest(field=field):
                hb = heartbeat(timestamp_epoch=NOW - 10)
                del hb[field]
                exps, obs, _ = ingest_traces([self.hb_exp()], {}, [hb],
                                             NOW)
                self.assertIn("heartbeat_schema_rejected_no_extend",
                              results(obs))
                self.assertIn(field, obs[0]["invalid_fields"])
                self.assertEqual(exps[0]["last_trace_epoch"], NOW - 300)
        # target_files/current_step both missing
        hb = heartbeat(timestamp_epoch=NOW - 10)
        del hb["target_files"], hb["current_step"]
        _, obs, _ = ingest_traces([self.hb_exp()], {}, [hb], NOW)
        self.assertIn("target_files/current_step", obs[0]["invalid_fields"])
        # event_id mismatch
        ok, invalid, _ = validate_heartbeat(
            heartbeat(event_id="other"), self.hb_exp())
        self.assertFalse(ok)
        self.assertIn("event_id_mismatch", invalid)

    def test_body_line_schema_accepted_and_extends(self):
        body = ("[Dev-Platform] HEARTBEAT\n"
                f"- event_id: {EVENT}\n"
                "- progress: validator coded, tests running\n"
                "- target_files: [tools/lead_automation/watchdog.py]\n"
                "- current_step: run tests\n"
                "- next_step: open PR\n"
                f"- next_checkpoint_at: {NOW + 300}\n"
                "- blocker: none")
        exps, obs, _ = ingest_traces(
            [self.hb_exp()], {},
            [trace(kind="heartbeat", body=body,
                   timestamp_epoch=NOW - 10)], NOW)
        self.assertIn("trace_ingested", results(obs))
        self.assertEqual(exps[0]["last_trace_epoch"], NOW - 10)
        self.assertTrue(exps[0]["last_heartbeat_fingerprint"])

    def test_unchanged_progress_rejected_no_second_extend(self):
        exps, _, state = ingest_traces(
            [self.hb_exp()], {}, [heartbeat(id="h1")], NOW)
        self.assertEqual(exps[0]["last_trace_epoch"], NOW - 200)
        exps2, obs2, state2 = ingest_traces(
            exps, state,
            [heartbeat(id="h2", timestamp_epoch=NOW - 10)], NOW)
        self.assertIn("heartbeat_progress_unchanged_no_extend",
                      results(obs2))
        self.assertEqual(exps2[0]["last_trace_epoch"], NOW - 200)
        self.assertTrue(state2["incidents"])
        # Changed progress extends again.
        exps3, obs3, _ = ingest_traces(
            exps2, state2,
            [heartbeat(id="h3", timestamp_epoch=NOW - 5,
                       progress="PR opened, CI running")], NOW)
        self.assertIn("trace_ingested", results(obs3))
        self.assertEqual(exps3[0]["last_trace_epoch"], NOW - 5)

    def test_worker_stops_after_claim_alerts_and_gate_open(self):
        claimed = self.hb_exp(last_trace_epoch=NOW - 300, threshold_s=120)
        alerts, obs, state, _ = evaluate_with_expectations(
            [claimed], {}, {}, NOW)
        self.assertIn("continuation_gate_awaiting_progress", results(obs))
        alerts2, _, _, _ = evaluate_with_expectations(
            [claimed], state, {}, NOW + 60)
        self.assertEqual(len(alerts2), 1)
        gate = validate_end_of_run(
            claimed, [trace(kind="claim")])
        self.assertEqual(gate["result"], "end_of_run_no_progress")
        self.assertFalse(gate["closes_expectation"])

    def test_end_of_run_gate_cases(self):
        claimed = self.hb_exp()
        for traces, want in [
                ([trace(kind="ack")], "end_of_run_no_progress"),
                ([trace(kind="claim"),
                  trace(kind="heartbeat", body="")],
                 "end_of_run_no_progress"),
                ([trace(kind="claim"), heartbeat(id="h9")],
                 "end_of_run_ok"),
                ([trace(kind="claim"), trace(kind="pr", id="p1")],
                 "end_of_run_ok"),
                ([trace(kind="blocked", id="b1")], "end_of_run_ok"),
                ([trace(kind="done", id="d1")], "end_of_run_ok")]:
            with self.subTest(want=want, kinds=[t["kind"] for t in traces]):
                self.assertEqual(
                    validate_end_of_run(claimed, traces)["result"], want)
        done_gate = validate_end_of_run(
            claimed, [trace(kind="done", id="d1")])
        self.assertTrue(done_gate["closes_expectation"])

    def test_claim_trace_in_deadline_no_false_ack_alert(self):
        # Trace CLAIM timestamped in deadline, observed after it (the
        # 2026-12-24 11:58 CLAIM / watchdog ACK alert case): ingest
        # before alert decision suppresses the false pickup-late alert.
        alerts, obs, state, exps = evaluate_with_expectations(
            [exp()], {}, {}, NOW, traces=[trace()])
        self.assertEqual(alerts, [])
        self.assertIn("trace_ingested", results(obs))
        alerts2, _, _, _ = evaluate_with_expectations(
            exps, state, {}, NOW + 60)
        self.assertEqual(alerts2, [])


class OverheadAndReplay(unittest.TestCase):
    def test_benchmark_measurable_no_network(self):
        out = benchmark(items=20, rounds=20)
        self.assertEqual(out["network_requests"], 0)
        self.assertGreaterEqual(out["median_overhead_ms"], 0)
        self.assertLess(out["median_overhead_ms"], 1000)

    def test_dry_run_replay_ok(self):
        self.assertTrue(dry_run_replay()["ok"])

    def test_evaluate_backward_compatible_three_tuple(self):
        alerts, observations, state = evaluate([exp()], {}, {}, NOW)
        self.assertEqual(alerts, [])
        self.assertIn("candidate_first_confirmation", results(observations))


if __name__ == "__main__":
    unittest.main()
