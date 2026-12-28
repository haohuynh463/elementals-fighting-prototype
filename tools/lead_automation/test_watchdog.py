#!/usr/bin/env python3
"""Fault-injection tests for watchdog P1 ack_rearmed/trace-ingest (#141)."""
import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

from tools.lead_automation.watchdog import (
    apply_amendment, benchmark, cmd_comments_to_traces,
    cmd_prune_pending, comments_payload_to_traces, complete_lead_ping_step,
    continuation_gate, coordinator_step, dry_run_replay, evaluate,
    evaluate_with_expectations, ingest_traces, lead_ping_decision,
    prune_pending_alerts,
    reserve_lead_ping, trace_from_comment, validate_heartbeat,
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


def heartbeat_body(progress="PR opened, CI running", **over):
    fields = {"event_id": EVENT, "progress": progress,
              "target_files": "[tools/lead_automation/watchdog.py]",
              "current_step": "waiting CI", "evidence": "head abc123",
              "next_step": "DONE after CI",
              "next_checkpoint_at": "2027-01-15T16:00:00+07:00",
              "blocker": "none"}
    fields.update(over)
    return "\n".join(f"{k}: {v}" for k, v in fields.items()
                     if v is not None)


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
            traces=[trace(kind="heartbeat", body=heartbeat_body(),
                          timestamp_epoch=NOW - 200)])
        self.assertEqual(alerts, [])
        self.assertEqual(exps[0]["last_trace_epoch"], NOW - 200)
        self.assertIn("within_threshold", results(obs))

    def test_late_trace_recorded_but_alert_still_fires_second_poll(self):
        # Late non-terminal progress on a *heartbeat* expectation: the
        # missed heartbeat deadline still alerts.  (A CLAIM satisfying
        # the ack expectation is the replay case below: no false alert.)
        late = trace(timestamp_epoch=NOW - 60)  # after deadline NOW-180
        alerts, obs, state, exps = evaluate_with_expectations(
            [exp(kind="heartbeat")], {}, {}, NOW, traces=[late])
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
        hb = trace(kind="heartbeat", body=heartbeat_body("tests pass"),
                   timestamp_epoch=NOW - 200)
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


class HeartbeatSchemaCg1(unittest.TestCase):
    """CG-1 fault injection: only schema-valid new progress extends."""

    def hb_exp(self, **over):
        base = {"kind": "heartbeat", "state": "working",
                "progress_rank": 2, "threshold_s": 600}
        base.update(over)
        return exp(**base)

    def test_one_line_heartbeat_rejected_no_extend_incident_ping(self):
        exps, obs, state = ingest_traces(
            [self.hb_exp()], {},
            [trace(kind="heartbeat", body="still working",
                   timestamp_epoch=NOW - 10)], NOW)
        self.assertIn("heartbeat_schema_rejected_no_extend", results(obs))
        self.assertEqual(exps[0]["last_trace_epoch"], NOW - 300)
        self.assertTrue(obs[0]["ping_required"])
        self.assertEqual(len(state["heartbeat_incidents"]), 1)
        self.assertIn("missing_field:progress", obs[0]["errors"])

    def test_missing_each_required_field_rejected(self):
        for field in ("progress", "target_files",
                      "current_step", "evidence", "next_step",
                      "next_checkpoint_at", "blocker"):
            with self.subTest(field=field):
                body = heartbeat_body(**{field: None})
                exps, obs, _ = ingest_traces(
                    [self.hb_exp()], {},
                    [trace(kind="heartbeat", body=body,
                           timestamp_epoch=NOW - 10)], NOW)
                self.assertIn("heartbeat_schema_rejected_no_extend",
                              results(obs))
                self.assertIn(f"missing_field:{field}", obs[0]["errors"])
                self.assertEqual(exps[0]["last_trace_epoch"], NOW - 300)

    def test_malformed_checkpoint_and_wrong_event_rejected(self):
        for over, err in [
                ({"next_checkpoint_at": "soon"},
                 "malformed_field:next_checkpoint_at"),
                ({"event_id": "other-event"}, "event_id_mismatch"),
                ({"target_files": "[]"}, "empty_field:target_files")]:
            with self.subTest(err=err):
                exps, obs, _ = ingest_traces(
                    [self.hb_exp()], {},
                    [trace(kind="heartbeat", body=heartbeat_body(**over),
                           timestamp_epoch=NOW - 10)], NOW)
                self.assertIn(err, obs[0]["errors"])
                self.assertEqual(exps[0]["last_trace_epoch"], NOW - 300)

    def test_valid_heartbeat_extends_and_stores_fingerprint(self):
        exps, obs, _ = ingest_traces(
            [self.hb_exp()], {},
            [trace(kind="heartbeat", body=heartbeat_body(),
                   timestamp_epoch=NOW - 10)], NOW)
        self.assertIn("trace_ingested", results(obs))
        self.assertEqual(exps[0]["last_trace_epoch"], NOW - 10)
        self.assertTrue(exps[0]["last_progress_fingerprint"])

    def test_structured_fields_heartbeat_extends(self):
        fields = {"event_id": EVENT, "progress": "code written",
                  "target_files": ["tools/lead_automation/watchdog.py"],
                  "current_step": "tests", "evidence": "local run",
                  "next_step": "PR", "next_checkpoint_at": NOW + 300,
                  "blocker": "none"}
        exps, obs, _ = ingest_traces(
            [self.hb_exp()], {},
            [trace(kind="heartbeat", fields=fields,
                   timestamp_epoch=NOW - 10)], NOW)
        self.assertIn("trace_ingested", results(obs))
        self.assertEqual(exps[0]["last_trace_epoch"], NOW - 10)

    def test_unchanged_progress_rejected_no_extend(self):
        first, _, state = ingest_traces(
            [self.hb_exp()], {},
            [trace(id="hb1", kind="heartbeat", body=heartbeat_body(),
                   timestamp_epoch=NOW - 200)], NOW)
        self.assertEqual(first[0]["last_trace_epoch"], NOW - 200)
        second, obs, state = ingest_traces(
            first, state,
            [trace(id="hb2", kind="heartbeat", body=heartbeat_body(),
                   timestamp_epoch=NOW - 10)], NOW)
        self.assertIn("heartbeat_progress_unchanged_no_extend",
                      results(obs))
        self.assertEqual(second[0]["last_trace_epoch"], NOW - 200)
        self.assertTrue(state["heartbeat_incidents"])

    def test_changed_progress_extends_again(self):
        first, _, state = ingest_traces(
            [self.hb_exp()], {},
            [trace(id="hb1", kind="heartbeat", body=heartbeat_body(),
                   timestamp_epoch=NOW - 200)], NOW)
        second, obs, _ = ingest_traces(
            first, state,
            [trace(id="hb2", kind="heartbeat",
                   body=heartbeat_body("CI green"),
                   timestamp_epoch=NOW - 10)], NOW)
        self.assertIn("trace_ingested", results(obs))
        self.assertEqual(second[0]["last_trace_epoch"], NOW - 10)

    def test_duplicate_heartbeat_trace_never_extends_twice(self):
        hb = trace(kind="heartbeat", body=heartbeat_body(),
                   timestamp_epoch=NOW - 200)
        exps, _, state = ingest_traces([self.hb_exp()], {}, [hb], NOW)
        replay = dict(hb, timestamp_epoch=NOW - 10)
        exps2, obs, _ = ingest_traces(exps, state, [replay], NOW)
        self.assertIn("trace_duplicate", results(obs))
        self.assertEqual(exps2[0]["last_trace_epoch"], NOW - 200)

    def test_valid_heartbeat_within_deadline_observed_late_no_alert(self):
        # Timestamped before deadline (NOW-180), observed at NOW:
        # trace-ingest before alert, no false pickup-late alert.
        alerts, obs, _, exps = evaluate_with_expectations(
            [self.hb_exp()], {}, {}, NOW,
            traces=[trace(kind="heartbeat", body=heartbeat_body(),
                          timestamp_epoch=NOW - 240)])
        self.assertEqual(alerts, [])
        self.assertIn("trace_ingested", results(obs))

    def test_late_valid_heartbeat_recorded_alert_not_swallowed(self):
        alerts, obs, state, exps = evaluate_with_expectations(
            [self.hb_exp(threshold_s=120)], {}, {}, NOW,
            traces=[trace(kind="heartbeat", body=heartbeat_body(),
                          timestamp_epoch=NOW - 60)])
        self.assertIn("trace_late_after_deadline", results(obs))
        alerts2, _, _, _ = evaluate_with_expectations(
            exps, state, {}, NOW + 60)
        self.assertEqual(len(alerts2), 1)

    def test_rejected_heartbeat_does_not_swallow_overdue_alert(self):
        alerts, obs, state, exps = evaluate_with_expectations(
            [self.hb_exp(threshold_s=120)], {}, {}, NOW,
            traces=[trace(kind="heartbeat", body="ping",
                          timestamp_epoch=NOW - 10)])
        self.assertIn("heartbeat_schema_rejected_no_extend", results(obs))
        alerts2, _, _, _ = evaluate_with_expectations(
            exps, state, {}, NOW + 60)
        self.assertEqual(len(alerts2), 1)
        self.assertTrue(alerts2[0]["ping_required"])

    def test_whitespace_structured_heartbeat_rejected_no_extend(self):
        # QA FAIL PR #185 71188e0: structured whitespace-only fields
        # validated and extended the lease; body lines were rejected.
        fields = {"event_id": EVENT, "progress": " ",
                  "target_files": ["tools/lead_automation/watchdog.py"],
                  "current_step": " ", "evidence": " ",
                  "next_step": " ",
                  "next_checkpoint_at": "2027-01-15T16:00:00+07:00",
                  "blocker": " "}
        ok, errors, _, _ = validate_heartbeat(
            {"event_id": EVENT, "fields": fields}, {"event_id": EVENT})
        self.assertFalse(ok)
        for field in ("progress", "current_step", "evidence",
                      "next_step", "blocker"):
            self.assertIn(f"missing_field:{field}", errors)
        exps, obs, state = ingest_traces(
            [self.hb_exp()], {},
            [trace(kind="heartbeat", fields=fields,
                   timestamp_epoch=NOW - 10)], NOW)
        self.assertIn("heartbeat_schema_rejected_no_extend", results(obs))
        self.assertTrue(obs[0]["ping_required"])
        self.assertEqual(len(state["heartbeat_incidents"]), 1)
        self.assertEqual(exps[0]["last_trace_epoch"], NOW - 300)
        self.assertNotIn("last_progress_fingerprint", exps[0])

    def test_whitespace_body_heartbeat_rejected_same_as_structured(self):
        body = heartbeat_body(progress=" ", current_step=" ",
                              evidence=" ", next_step=" ", blocker=" ")
        ok, errors, _, _ = validate_heartbeat(
            {"body": body}, {"event_id": EVENT})
        self.assertFalse(ok)
        self.assertIn("missing_field:progress", errors)
        self.assertIn("missing_field:blocker", errors)

    def test_stale_checkpoint_time_rejected_no_extend_ping_120s(self):
        # Heartbeat-bypass enforcement 25/12/2026: next_checkpoint_at
        # at/before the trace timestamp is wrong-time, not progress.
        body = heartbeat_body(
            next_checkpoint_at="2027-01-15T07:00:00+07:00")
        exps, obs, state = ingest_traces(
            [self.hb_exp()], {},
            [trace(kind="heartbeat", body=body,
                   timestamp_epoch=NOW - 10)], NOW)
        self.assertIn("heartbeat_schema_rejected_no_extend", results(obs))
        self.assertIn("stale_field:next_checkpoint_at", obs[0]["errors"])
        self.assertEqual(exps[0]["last_trace_epoch"], NOW - 300)
        self.assertTrue(obs[0]["ping_required"])
        self.assertEqual(obs[0]["ping_within_s"], 120)
        self.assertEqual(obs[0]["ping_deadline_epoch"], NOW - 10 + 120)
        self.assertEqual(state["heartbeat_incidents"][0]
                         ["ping_deadline_epoch"], NOW - 10 + 120)

    def test_invalid_heartbeat_ping_deadline_120s_all_kinds(self):
        cases = [
            trace(kind="heartbeat", body="", timestamp_epoch=NOW - 10),
            trace(kind="heartbeat", body="one line",
                  timestamp_epoch=NOW - 10),
        ]
        for hb in cases:
            with self.subTest(body=hb["body"]):
                exps, obs, state = ingest_traces(
                    [self.hb_exp()], {}, [hb], NOW)
                self.assertEqual(exps[0]["last_trace_epoch"], NOW - 300)
                self.assertEqual(obs[0]["ping_deadline_epoch"],
                                 NOW - 10 + 120)
                self.assertEqual(state["heartbeat_incidents"][0]
                                 ["ping_within_s"], 120)

    def test_validate_heartbeat_direct(self):
        ok, errors, _, _ = validate_heartbeat(
            {"body": heartbeat_body()}, {"event_id": EVENT})
        self.assertTrue(ok, errors)
        ok, errors, _, _ = validate_heartbeat({"body": "one line"})
        self.assertFalse(ok)
        self.assertGreaterEqual(len(errors), 8)


class ContinuationGateCg2(unittest.TestCase):
    """CG-2: ACK/CLAIM/empty heartbeat never closes an expectation."""

    def test_claim_only_silence_is_incident(self):
        gate = continuation_gate(
            [exp(state="claimed", progress_rank=1)], NOW)
        self.assertEqual(gate[0]["kind"],
                         "continuation_claim_only_silence")
        self.assertTrue(gate[0]["ping_required"])

    def test_worker_stops_after_claim_alert_carries_incident(self):
        alerts, obs, state, exps = evaluate_with_expectations(
            [exp()], {}, {}, NOW, traces=[trace(timestamp_epoch=NOW - 240)])
        self.assertEqual(exps[0]["state"], "claimed")
        # Silence after CLAIM: heartbeat expectation overdue.
        hb_exp = dict(exps[0], kind="heartbeat", threshold_s=120)
        _, _, state2, exps2 = evaluate_with_expectations(
            [hb_exp], state, {}, NOW + 200)
        alerts2, _, _, _ = evaluate_with_expectations(
            exps2, state2, {}, NOW + 260)
        self.assertEqual(len(alerts2), 1)
        self.assertEqual(alerts2[0]["continuation_incident"],
                         "continuation_claim_only_silence")

    def test_empty_heartbeat_does_not_close_expectation(self):
        exps, obs, _ = ingest_traces(
            [exp(kind="heartbeat", state="working", progress_rank=2)],
            {}, [trace(kind="heartbeat", timestamp_epoch=NOW - 10)], NOW)
        self.assertIn("empty_heartbeat_no_extend", results(obs))
        gate = continuation_gate(exps, NOW)
        self.assertEqual(gate[0]["kind"],
                         "continuation_no_valid_heartbeat")

    def test_done_blocked_handoff_close_gate(self):
        for state_name in ("done", "blocked", "needs-help", "handoff"):
            with self.subTest(state=state_name):
                self.assertEqual(continuation_gate(
                    [exp(state=state_name, progress_rank=1)], NOW), [])

    def test_valid_heartbeat_within_threshold_clean(self):
        exps, _, _ = ingest_traces(
            [exp(kind="heartbeat", state="working", progress_rank=2)],
            {}, [trace(kind="heartbeat", body=heartbeat_body(),
                       timestamp_epoch=NOW - 10)], NOW)
        self.assertEqual(continuation_gate(exps, NOW), [])

    def test_ack_trace_alone_never_closes(self):
        exps, _, _ = ingest_traces(
            [exp()], {}, [trace(kind="ack", timestamp_epoch=NOW - 240)],
            NOW)
        self.assertNotEqual(exps[0]["state"], "done")
        gate = continuation_gate(exps, NOW + 600)
        self.assertEqual(gate[0]["kind"],
                         "continuation_claim_only_silence")


class CoordinatorCg5(unittest.TestCase):
    """CG-5 fault injection: ping <=2, dedupe, fence, escalate."""

    def claimed(self, **over):
        base = exp(kind="heartbeat", state="claimed", progress_rank=1,
                   work_key="platform:cg5:v1", fence=1,
                   last_trace_epoch=NOW - 300, threshold_s=120)
        base.update(over)
        return base

    def test_claim_then_silence_pings_twice_then_escalates_fences(self):
        actions, obs, state, exps = coordinator_step(
            [self.claimed()], {}, NOW)
        self.assertEqual([(a["action"], a["ping_number"])
                          for a in actions], [("auto_ping", 1)])
        self.assertEqual(actions[0]["next_action"], "auto_ping_2")
        # Replay at the same instant: no duplicate ping.
        actions2, obs2, state, exps = coordinator_step(
            exps, state, NOW)
        self.assertEqual(actions2, [])
        self.assertIn("coordinator_waiting_next_ping", results(obs2))
        actions3, _, state, exps = coordinator_step(
            exps, state, NOW + 180)
        self.assertEqual([(a["action"], a["ping_number"])
                          for a in actions3], [("auto_ping", 2)])
        self.assertEqual(actions3[0]["next_action"],
                         "escalate_lead_if_silent")
        actions4, obs4, state, exps = coordinator_step(
            exps, state, NOW + 360)
        self.assertEqual(len(actions4), 1)
        esc = actions4[0]
        self.assertEqual(esc["action"], "escalate_lead")
        self.assertEqual(esc["ping_count"], 2)
        self.assertEqual(esc["new_fence"], 2)
        self.assertTrue(esc["takeover_eligible"])
        self.assertEqual(esc["incident_kind"],
                         "coordinator_pings_exhausted")
        self.assertEqual(exps[0]["fence"], 2)
        self.assertEqual(esc["network_requests"], 0)

    def test_run_vanished_after_receipt_no_trace_still_pings(self):
        vanished = exp(kind="ack", state="assigned",
                       work_key="platform:cg5:v1", fence=1)
        actions, _, _, _ = coordinator_step([vanished], {}, NOW)
        self.assertEqual([a["ping_number"] for a in actions], [1])

    def test_empty_and_whitespace_heartbeat_never_reset_pings(self):
        for body in ["", "   ", "HEARTBEAT still working"]:
            with self.subTest(body=body):
                actions, obs, state, exps = coordinator_step(
                    [self.claimed()], {}, NOW,
                    traces=[trace(id="hb-empty", kind="heartbeat",
                                  timestamp_epoch=NOW - 10, body=body)])
                self.assertEqual([a["ping_number"] for a in actions],
                                 [1])
                self.assertEqual(exps[0]["last_trace_epoch"], NOW - 300)

    def test_valid_heartbeat_progress_resets_ping_count(self):
        actions, _, state, exps = coordinator_step(
            [self.claimed()], {}, NOW)
        self.assertEqual(len(actions), 1)
        hb = trace(id="hb-ok", kind="heartbeat",
                   timestamp_epoch=NOW + 60,
                   body=heartbeat_body(progress="CG-5 code written"))
        actions2, obs2, state, exps = coordinator_step(
            exps, state, NOW + 60, traces=[hb])
        self.assertEqual(actions2, [])
        self.assertIn("coordinator_within_deadline", results(obs2))
        # Silence again past the renewed deadline: ping 1 afresh,
        # not an immediate escalation.
        actions3, _, _, _ = coordinator_step(
            exps, state, NOW + 60 + 121)
        self.assertEqual([a["ping_number"] for a in actions3], [1])

    def test_duplicate_ping_race_two_coordinators_deduped(self):
        # Second coordinator races with the first one's recorded
        # dedupe key already persisted: it must not re-send ping 1.
        deadline = NOW - 180
        key = f"{EVENT}:platform:cg5:v1:1:{deadline}:ping:1"
        state = {"coordinator": {"sent": [key], "pings": {}}}
        actions, obs, state, exps = coordinator_step(
            [self.claimed()], state, NOW)
        self.assertEqual(actions, [])
        self.assertIn("auto_ping_deduplicated", results(obs))
        # And ping 2 still fires on schedule afterwards.
        actions2, _, _, _ = coordinator_step(
            exps, state, NOW + 180)
        self.assertEqual([a["ping_number"] for a in actions2], [2])

    def test_stale_missing_unissued_fence_traces_never_extend(self):
        fenced = self.claimed(fence=2, state="working",
                              progress_rank=2)
        cases = [
            ({"fence": 1}, "trace_stale_fence_no_extend"),
            ({}, "trace_missing_fence_no_extend"),
            ({"fence": 3}, "trace_unissued_fence_no_extend"),
            ({"fence": "junk"}, "trace_stale_fence_no_extend"),
        ]
        for extra, expected in cases:
            with self.subTest(expected=expected):
                hb = trace(id=f"hb-{expected}", kind="heartbeat",
                           timestamp_epoch=NOW - 10,
                           body=heartbeat_body(), **extra)
                exps, obs, _ = ingest_traces(
                    [dict(fenced)], {}, [hb], NOW)
                self.assertIn(expected, results(obs))
                self.assertEqual(exps[0]["last_trace_epoch"], NOW - 300)
        # Current fence + valid heartbeat does extend.
        hb = trace(id="hb-fence-ok", kind="heartbeat", fence=2,
                   timestamp_epoch=NOW - 10, body=heartbeat_body())
        exps, obs, _ = ingest_traces([dict(fenced)], {}, [hb], NOW)
        self.assertEqual(exps[0]["last_trace_epoch"], NOW - 10)

    def test_escalation_once_per_fence_and_old_fence_rejected(self):
        _, _, state, exps = coordinator_step([self.claimed()], {}, NOW)
        _, _, state, exps = coordinator_step(exps, state, NOW + 180)
        actions, _, state, exps = coordinator_step(
            exps, state, NOW + 360)
        self.assertEqual(actions[0]["action"], "escalate_lead")
        # Old-generation worker trace after takeover: rejected,
        # and it must not come with an auto_ping for the new fence.
        hb = trace(id="hb-old", kind="heartbeat", fence=1,
                   timestamp_epoch=NOW + 370, body=heartbeat_body())
        actions2, obs2, state, exps = coordinator_step(
            exps, state, NOW + 370, traces=[hb])
        self.assertEqual(actions2, [])
        self.assertIn("trace_stale_fence_no_extend", results(obs2))
        self.assertIn("coordinator_awaiting_takeover", results(obs2))
        self.assertEqual(exps[0]["last_trace_epoch"], NOW - 300)
        self.assertEqual(exps[0]["fence"], 2)

    def escalated(self):
        _, _, state, exps = coordinator_step([self.claimed()], {}, NOW)
        _, _, state, exps = coordinator_step(exps, state, NOW + 180)
        actions, _, state, exps = coordinator_step(
            exps, state, NOW + 360)
        self.assertEqual([a["action"] for a in actions],
                         ["escalate_lead"])
        self.assertEqual(exps[0]["fence"], 2)
        self.assertTrue(exps[0]["coordinator_awaiting_takeover"])
        return state, exps

    def test_after_escalate_long_poll_no_ping_no_fence_churn(self):
        state, exps = self.escalated()
        total = []
        # Same instant, then a full hour of silence polled every
        # minute: zero further actions, fence never churns.
        for offset in [360] + list(range(420, 360 + 3601, 60)):
            actions, obs, state, exps = coordinator_step(
                exps, state, NOW + offset)
            total.extend(actions)
            self.assertIn("coordinator_awaiting_takeover",
                          results(obs))
        self.assertEqual(total, [])
        self.assertEqual(exps[0]["fence"], 2)
        self.assertTrue(exps[0]["takeover_eligible"])

    def test_legacy_escalated_without_awaiting_flag_still_waits(self):
        state, exps = self.escalated()
        # Expectations escalated before the awaiting flag existed.
        del exps[0]["coordinator_awaiting_takeover"]
        del exps[0]["coordinator_escalated_deadline_epoch"]
        actions, obs, state, exps = coordinator_step(
            exps, state, NOW + 3600)
        self.assertEqual(actions, [])
        self.assertIn("coordinator_awaiting_takeover", results(obs))
        self.assertEqual(exps[0]["fence"], 2)

    def test_takeover_new_fence_trace_resumes_ping_cycle(self):
        state, exps = self.escalated()
        hb = trace(id="hb-takeover", kind="heartbeat", fence=2,
                   timestamp_epoch=NOW + 370,
                   body=heartbeat_body(progress="takeover started"))
        actions, obs, state, exps = coordinator_step(
            exps, state, NOW + 370, traces=[hb])
        self.assertEqual(actions, [])
        self.assertIn("coordinator_within_deadline", results(obs))
        self.assertFalse(exps[0]["coordinator_awaiting_takeover"])
        self.assertFalse(exps[0]["takeover_eligible"])
        # Silence past the renewed deadline pings afresh, fence 2.
        actions2, _, _, _ = coordinator_step(
            exps, state, NOW + 370 + 121)
        self.assertEqual([(a["action"], a["ping_number"], a["fence"])
                          for a in actions2],
                         [("auto_ping", 1, 2)])

    def test_lead_rearm_new_deadline_resumes_ping_cycle(self):
        state, exps = self.escalated()
        # Lead re-arms with a new deadline (already past by the
        # time of this poll): ping 1 for the new fence/deadline,
        # not another escalation.
        exps[0]["last_trace_epoch"] = NOW + 200
        actions, obs, state, exps = coordinator_step(
            exps, state, NOW + 400)
        self.assertEqual([(a["action"], a["ping_number"], a["fence"])
                          for a in actions],
                         [("auto_ping", 1, 2)])
        self.assertFalse(exps[0]["coordinator_awaiting_takeover"])

    def assert_second_cycle_waits(self, state, exps, escalate_at):
        # Long poll after the second escalation (QA probe offsets):
        # zero actions, fence never churns, still awaiting takeover.
        for offset in [escalate_at + 1, 2000, 5000]:
            actions, obs, state, exps = coordinator_step(
                exps, state, NOW + offset)
            self.assertEqual(actions, [])
            self.assertIn("coordinator_awaiting_takeover",
                          results(obs))
            self.assertEqual(exps[0]["fence"], 3)
            self.assertTrue(exps[0]["coordinator_awaiting_takeover"])
        # An old-fence (cycle-two generation) trace is rejected and
        # must not come with an auto_ping for the new fence.
        hb = trace(id="hb-old-cycle2", kind="heartbeat", fence=2,
                   timestamp_epoch=NOW + 5010,
                   body=heartbeat_body(progress="stale generation"))
        actions, obs, state, exps = coordinator_step(
            exps, state, NOW + 5010, traces=[hb])
        self.assertEqual(actions, [])
        self.assertIn("trace_stale_fence_no_extend", results(obs))
        self.assertIn("coordinator_awaiting_takeover", results(obs))
        self.assertEqual(exps[0]["fence"], 3)
        return state, exps

    def test_second_cycle_takeover_resume_escalates_and_waits(self):
        # Full two cycles, takeover path: escalate -> new-fence
        # trace resumes -> ping/ping/escalate -> long poll waits.
        state, exps = self.escalated()
        first_escalated_at = exps[0]["coordinator_escalated_at"]
        hb = trace(id="hb-takeover-cycle2", kind="heartbeat", fence=2,
                   timestamp_epoch=NOW + 370,
                   body=heartbeat_body(progress="takeover started"))
        actions, obs, state, exps = coordinator_step(
            exps, state, NOW + 370, traces=[hb])
        self.assertEqual(actions, [])
        self.assertFalse(exps[0]["coordinator_awaiting_takeover"])
        self.assertNotIn("coordinator_escalated_at", exps[0])
        self.assertNotIn("coordinator_escalated_deadline_epoch",
                         exps[0])
        actions, _, state, exps = coordinator_step(
            exps, state, NOW + 491)
        self.assertEqual([(a["action"], a["ping_number"], a["fence"])
                          for a in actions], [("auto_ping", 1, 2)])
        actions, _, state, exps = coordinator_step(
            exps, state, NOW + 671)
        self.assertEqual([(a["action"], a["ping_number"], a["fence"])
                          for a in actions], [("auto_ping", 2, 2)])
        actions, _, state, exps = coordinator_step(
            exps, state, NOW + 851)
        self.assertEqual([(a["action"], a["new_fence"])
                          for a in actions], [("escalate_lead", 3)])
        self.assertNotEqual(exps[0]["coordinator_escalated_at"],
                            first_escalated_at)
        self.assert_second_cycle_waits(state, exps, 851)

    def test_second_cycle_lead_rearm_escalates_and_waits(self):
        # Full two cycles, Lead re-arm path: escalate -> re-arm new
        # deadline resumes -> ping/ping/escalate -> long poll waits.
        state, exps = self.escalated()
        first_escalated_at = exps[0]["coordinator_escalated_at"]
        exps[0]["last_trace_epoch"] = NOW + 200
        actions, obs, state, exps = coordinator_step(
            exps, state, NOW + 400)
        self.assertEqual([(a["action"], a["ping_number"], a["fence"])
                          for a in actions], [("auto_ping", 1, 2)])
        self.assertFalse(exps[0]["coordinator_awaiting_takeover"])
        self.assertNotIn("coordinator_escalated_at", exps[0])
        self.assertNotIn("coordinator_escalated_deadline_epoch",
                         exps[0])
        actions, _, state, exps = coordinator_step(
            exps, state, NOW + 580)
        self.assertEqual([(a["action"], a["ping_number"], a["fence"])
                          for a in actions], [("auto_ping", 2, 2)])
        actions, _, state, exps = coordinator_step(
            exps, state, NOW + 760)
        self.assertEqual([(a["action"], a["new_fence"])
                          for a in actions], [("escalate_lead", 3)])
        self.assertNotEqual(exps[0]["coordinator_escalated_at"],
                            first_escalated_at)
        self.assert_second_cycle_waits(state, exps, 760)

    def test_escalation_dedupe_recovers_fence_transition(self):
        # Race/crash: escalate dedupe key persisted, expectation
        # never fenced.  The transition must complete without
        # re-emitting escalate_lead, then wait for takeover.
        deadline = NOW - 180
        prefix = f"{EVENT}:platform:cg5:v1:1:{deadline}"
        key = f"{EVENT}:platform:cg5:v1:1"
        state = {"coordinator": {
            "sent": [f"{prefix}:ping:1", f"{prefix}:escalate"],
            "pings": {key: {"deadline_epoch": deadline,
                            "ping_count": 2,
                            "last_ping_epoch": NOW - 180}}}}
        actions, obs, state, exps = coordinator_step(
            [self.claimed()], state, NOW)
        self.assertEqual(actions, [])
        deduped = [o for o in obs
                   if o.get("result") == "escalation_deduplicated"]
        self.assertTrue(deduped and deduped[0]["recovered_transition"])
        self.assertEqual(deduped[0]["new_fence"], 2)
        self.assertEqual(exps[0]["fence"], 2)
        self.assertTrue(exps[0]["takeover_eligible"])
        self.assertTrue(exps[0]["coordinator_awaiting_takeover"])
        actions2, obs2, state, exps = coordinator_step(
            exps, state, NOW + 1000)
        self.assertEqual(actions2, [])
        self.assertIn("coordinator_awaiting_takeover", results(obs2))
        self.assertEqual(exps[0]["fence"], 2)

    def test_malformed_coordinator_state_fail_safe_no_ping(self):
        deadline = NOW - 180
        key = f"{EVENT}:platform:cg5:v1:1"
        record = {"deadline_epoch": deadline, "ping_count": 1,
                  "last_ping_epoch": NOW - 180}
        cases = [
            {"coordinator": {"sent": "abc", "pings": {}}},
            {"coordinator": {"sent": [], "pings": []}},
            {"coordinator": "x"},
            {"coordinator": {"sent": [123], "pings": {}}},
            {"coordinator": {"sent": [], "pings": {key: "x"}}},
            {"coordinator": {"sent": [], "pings": {
                key: {**record, "ping_count": "x"}}}},
            {"coordinator": {"sent": [], "pings": {
                key: {**record, "last_ping_epoch": "x"}}}},
            {"coordinator": {"sent": [], "pings": {
                key: {**record, "deadline_epoch": "x"}}}},
        ]
        for bad_state in cases:
            with self.subTest(state=bad_state):
                actions, obs, state, exps = coordinator_step(
                    [self.claimed()], bad_state, NOW)
                self.assertEqual(actions, [])
                self.assertIn("coordinator_state_malformed",
                              results(obs))
                coord = state["coordinator"]
                self.assertIsInstance(coord, dict)
                self.assertIsInstance(coord["sent"], list)
                self.assertIsInstance(coord["pings"], dict)
                self.assertEqual(exps[0]["fence"], 1)
                # Normalized returned state resumes without crash.
                actions2, _, _, exps2 = coordinator_step(
                    exps, state, NOW)
                self.assertEqual(
                    [(a["action"], a["ping_number"])
                     for a in actions2], [("auto_ping", 1)])
                self.assertEqual(exps2[0]["fence"], 1)

    def test_done_blocked_close_coordinator_no_ping(self):
        for state_name in ["done", "blocked", "needs-help"]:
            with self.subTest(state=state_name):
                actions, obs, _, _ = coordinator_step(
                    [self.claimed(state=state_name)], {}, NOW)
                self.assertEqual(actions, [])
                self.assertIn("coordinator_closed", results(obs))

    def test_every_state_has_deterministic_next_action(self):
        _, obs, state, exps = coordinator_step(
            [self.claimed(last_trace_epoch=NOW - 10)], {}, NOW)
        within = [o for o in obs
                  if o.get("result") == "coordinator_within_deadline"]
        self.assertTrue(within and within[0]["next_action_at"])
        actions, _, state, exps = coordinator_step(
            [self.claimed()], {}, NOW)
        self.assertTrue(actions[0]["next_action_at"])
        self.assertLessEqual(actions[0]["ping_number"], 2)



class TraceIngestMultiExpectationReplay(unittest.TestCase):
    """24/12/2026 17:06 assign -> 17:09 CLAIM -> 17:12 false alert ->
    17:14 verdict: one event_id arms ack + heartbeat expectations and
    one trace must reach both before any alert decision."""

    T = NOW - 3600

    def pair(self, **over):
        base = {"state": "working", "assigned_at_epoch": self.T,
                "last_trace_epoch": self.T}
        base.update(over)
        return [exp(kind="ack", threshold_s=60, **base),
                exp(kind="heartbeat", threshold_s=300, **base)]

    def test_replay_incident_claim_then_verdict_no_false_alert(self):
        claim = trace(id="8029244586", role="platform", kind="claim",
                      timestamp_epoch=self.T + 185)
        # 17:12:45 poll (age 401s, heartbeat lease ended T+300): CLAIM
        # ingested first satisfies ack + renews heartbeat from T+185.
        alerts, obs, state, exps = evaluate_with_expectations(
            self.pair(), {}, {}, self.T + 401, traces=[claim])
        self.assertEqual(alerts, [])
        self.assertEqual([e["state"] for e in exps],
                         ["claimed", "claimed"])
        self.assertEqual([e["last_trace_epoch"] for e in exps],
                         [self.T + 185, self.T + 185])
        self.assertIn("ack_satisfied_no_alert", results(obs))
        # Next poll, still silent but inside renewed lease: no alert,
        # duplicate CLAIM does not extend again.
        alerts, obs, state, exps = evaluate_with_expectations(
            exps, state, {}, self.T + 461, traces=[claim])
        self.assertEqual(alerts, [])
        self.assertIn("trace_duplicate", results(obs))
        # Verdict closes every expectation exactly once.
        verdict = trace(id="8029396225", kind="verdict",
                        timestamp_epoch=self.T + 517)
        alerts, obs, state, exps = evaluate_with_expectations(
            exps, state, {}, self.T + 517, traces=[verdict])
        self.assertEqual(alerts, [])
        self.assertEqual([e["state"] for e in exps], ["done", "done"])
        alerts, obs, state, exps = evaluate_with_expectations(
            exps, state, {}, self.T + 1200, traces=[verdict])
        self.assertEqual(alerts, [])
        self.assertIn("trace_duplicate", results(obs))
        self.assertEqual([e["state"] for e in exps], ["done", "done"])
        # Amendment/ping after DONE never re-arms ack.
        after, amend = apply_amendment(
            exps, {"event_id": EVENT, "role": "platform",
                   "amended_at_epoch": self.T + 1300,
                   "amendment_id": "ping-after-done"}, self.T + 1300)
        self.assertFalse(amend["ack_rearmed"])
        self.assertEqual([e["state"] for e in after], ["done", "done"])

    def test_real_silence_still_alerts(self):
        alerts, obs, state, exps = evaluate_with_expectations(
            self.pair(), {}, {}, self.T + 401)
        self.assertEqual(alerts, [])  # first confirmation
        alerts, obs, state, exps = evaluate_with_expectations(
            exps, state, {}, self.T + 461)
        self.assertTrue(alerts)
        self.assertEqual({a["kind"] for a in alerts},
                         {"ack", "heartbeat"})

    def test_pr_blocked_checkpoint_traces_ingest_before_alert(self):
        for kind, want in [("pr", "working"), ("checkpoint", "working"),
                           ("blocked", "blocked"), ("done", "done")]:
            with self.subTest(kind=kind):
                alerts, obs, state, exps = evaluate_with_expectations(
                    self.pair(), {}, {}, self.T + 401,
                    traces=[trace(id=f"t-{kind}", kind=kind,
                                  timestamp_epoch=self.T + 185)])
                self.assertEqual(alerts, [])
                self.assertEqual([e["state"] for e in exps],
                                 [want, want])

    def test_valid_heartbeat_extends_both_empty_extends_neither(self):
        claim = trace(id="c-claim", kind="claim",
                      timestamp_epoch=self.T + 100)
        exps, _, state = ingest_traces(self.pair(), {}, [claim],
                                       self.T + 100)
        empty = trace(id="hb-empty", kind="heartbeat", body="   ",
                      timestamp_epoch=self.T + 200)
        exps, obs, state = ingest_traces(exps, state, [empty],
                                         self.T + 200)
        self.assertIn("empty_heartbeat_no_extend", results(obs))
        self.assertEqual([e["last_trace_epoch"] for e in exps],
                         [self.T + 100, self.T + 100])
        good = trace(id="hb-good", kind="heartbeat",
                     body=heartbeat_body("trace-ingest fix written"),
                     timestamp_epoch=self.T + 250)
        exps, obs, state = ingest_traces(exps, state, [good],
                                         self.T + 250)
        self.assertEqual([e["last_trace_epoch"] for e in exps],
                         [self.T + 250, self.T + 250])

    def test_wrong_role_event_stale_fence_extend_neither(self):
        cases = [
            (trace(id="w1", role="qa", timestamp_epoch=self.T + 100),
             "trace_wrong_role"),
            (trace(id="w2", event_id="other",
                   timestamp_epoch=self.T + 100), "trace_wrong_event"),
            (trace(id="w3", fence=0, timestamp_epoch=self.T + 100),
             "trace_stale_fence_no_extend"),
        ]
        for bad, expected in cases:
            with self.subTest(expected=expected):
                exps, obs, _ = ingest_traces(self.pair(), {}, [bad],
                                             self.T + 401)
                self.assertIn(expected, results(obs))
                self.assertEqual([e["last_trace_epoch"] for e in exps],
                                 [self.T, self.T])

    def test_amendment_multi_expectation_ack_rearm_rules(self):
        # Progress on the heartbeat sibling suppresses ack re-arm even
        # though the ack sibling itself still looks bare.
        pair = self.pair()
        pair[1].update(state="claimed", progress_rank=1,
                       last_trace_epoch=self.T + 185)
        after, obs = apply_amendment(
            pair, {"event_id": EVENT, "role": "platform",
                   "amended_at_epoch": self.T + 400,
                   "amendment_id": "ping-1"}, self.T + 400)
        self.assertFalse(obs["ack_rearmed"])
        self.assertEqual(after[0]["last_trace_epoch"], self.T)
        # No progress anywhere: amendment re-arms ack only, heartbeat
        # lease untouched.
        after, obs = apply_amendment(
            self.pair(), {"event_id": EVENT, "role": "platform",
                          "amended_at_epoch": self.T + 400,
                          "amendment_id": "ping-2"}, self.T + 400)
        self.assertTrue(obs["ack_rearmed"])
        self.assertEqual(after[0]["last_trace_epoch"], self.T + 400)
        self.assertEqual(after[1]["last_trace_epoch"], self.T)

    def test_coordinator_claim_satisfies_ack_pings_heartbeat_only(self):
        claim = trace(id="c-coord", kind="claim",
                      timestamp_epoch=self.T + 185)
        actions, obs, state, exps = coordinator_step(
            self.pair(), {}, self.T + 401, traces=[claim])
        self.assertEqual(actions, [])
        self.assertIn("coordinator_ack_satisfied", results(obs))
        # Silence past the renewed heartbeat lease (T+185+300): exactly
        # one ping, for the heartbeat expectation, never for ack.
        actions, obs, state, exps = coordinator_step(
            exps, state, self.T + 486)
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["action"], "auto_ping")


class LeadPingIdempotency(unittest.TestCase):
    """Parallel Lead ping / crash-step fault injection (#141)."""

    def ping(self, **over):
        base = {"event_id": EVENT, "work_key": "platform:cg5:v1",
                "role": "platform", "kind": "heartbeat", "fence": 1,
                "deadline_epoch": NOW - 180, "ping_number": 1,
                "attempt_id": "lead-a", "issue": 141}
        base.update(over)
        return base

    def claimed_pair(self):
        ack = exp(kind="ack", work_key="platform:cg5:v1", fence=1)
        heartbeat = exp(kind="heartbeat", threshold_s=300,
                        work_key="platform:cg5:v1", fence=1)
        claim = trace(id="c-claim", kind="claim",
                      timestamp_epoch=NOW - 240)
        exps, _, _ = ingest_traces([ack, heartbeat], {}, [claim], NOW)
        return exps

    def test_parallel_lead_runs_one_send_one_duplicate_existing(self):
        first, state = reserve_lead_ping({}, self.ping(), NOW)
        self.assertTrue(first["send"])
        self.assertEqual(first["result"], "lead_ping_reserved")
        self.assertEqual(first["steps_to_execute"],
                         ["expectation", "comment", "status",
                          "signal"])
        self.assertFalse(first["ack_rearmed"])
        self.assertEqual(first["network_requests"], 0)
        # Second parallel Lead run, same event/work/fence/deadline.
        second, state = reserve_lead_ping(
            state, self.ping(attempt_id="lead-b"), NOW + 1)
        self.assertEqual(second["result"], "duplicate_existing")
        self.assertFalse(second["send"])
        self.assertFalse(second["ack_rearmed"])
        self.assertEqual(second["winner"]["attempt_id"], "lead-a")
        self.assertEqual(second["winner"]["event_id"], EVENT)
        self.assertEqual(second["winner"]["work_key"],
                         "platform:cg5:v1")
        self.assertEqual(second["winner"]["fence"], 1)
        # Winner completes every step; a later duplicate still no-ops.
        for step in first["steps_to_execute"]:
            done, state = complete_lead_ping_step(
                state, self.ping(), step, NOW + 2,
                evidence_id=f"ev-{step}")
            self.assertEqual(done["result"],
                             "lead_ping_step_completed")
        self.assertEqual(done["status"], "completed")
        third, _ = reserve_lead_ping(
            state, self.ping(attempt_id="lead-c"), NOW + 3)
        self.assertEqual(third["result"], "duplicate_existing")
        self.assertEqual(third["completed_steps"],
                         first["steps_to_execute"])
        self.assertEqual(third["remaining_steps"], [])

    def test_crash_between_steps_resume_remaining_only(self):
        first, state = reserve_lead_ping({}, self.ping(), NOW)
        for step in ("expectation", "comment"):
            _, state = complete_lead_ping_step(
                state, self.ping(), step, NOW + 1,
                evidence_id=f"ev-{step}")
        # Crash, then the same attempt retries the whole ping.
        resumed, state = reserve_lead_ping(state, self.ping(), NOW + 5)
        self.assertEqual(resumed["result"],
                         "lead_ping_resume_existing")
        self.assertFalse(resumed["send"])
        self.assertEqual(resumed["completed_steps"],
                         ["expectation", "comment"])
        self.assertEqual(resumed["remaining_steps"],
                         ["status", "signal"])
        self.assertEqual(resumed["verify_before_resend"]["step"],
                         "status")
        self.assertTrue(resumed["verify_before_resend"]
                        ["step_key"].endswith(":status"))
        # Re-completing a landed step preserves first evidence.
        again, state = complete_lead_ping_step(
            state, self.ping(), "comment", NOW + 6,
            evidence_id="ev-duplicate")
        self.assertEqual(again["result"], "duplicate_existing")
        self.assertEqual(again["evidence_id"], "ev-comment")
        # A different attempt cannot hijack the winner's steps.
        hijack, state = complete_lead_ping_step(
            state, self.ping(attempt_id="lead-b"), "status", NOW + 6,
            evidence_id="ev-hijack")
        self.assertEqual(hijack["result"], "duplicate_existing")
        self.assertIn("status", hijack["remaining_steps"])
        for step in ("status", "signal"):
            done, state = complete_lead_ping_step(
                state, self.ping(), step, NOW + 7,
                evidence_id=f"ev-{step}")
        self.assertEqual(done["status"], "completed")

    def test_decision_suppresses_after_progress_and_wrong_keys(self):
        exps = self.claimed_pair()
        # Ack ping after CLAIM: suppressed, ACK never re-armed.
        ack_ping = self.ping(kind="ack", deadline_epoch=NOW - 180)
        decision, _ = lead_ping_decision(exps, {}, ack_ping, NOW)
        self.assertEqual(decision["result"],
                         "lead_ping_suppressed_progress")
        self.assertFalse(decision["send"])
        self.assertFalse(decision["ack_rearmed"])
        # Heartbeat ping for the renewed lease deadline is the
        # legitimate claim-then-silence ping: sends exactly once.
        heartbeat_deadline = NOW - 240 + 300
        hb_ping = self.ping(deadline_epoch=heartbeat_deadline)
        first, state = lead_ping_decision(
            exps, {}, hb_ping, heartbeat_deadline + 1)
        self.assertTrue(first["send"])
        second, _ = lead_ping_decision(
            exps, state, {**hb_ping, "attempt_id": "lead-b"},
            heartbeat_deadline + 2)
        self.assertEqual(second["result"], "duplicate_existing")
        # Stale deadline (lease renewed past it): suppressed.
        stale, _ = lead_ping_decision(
            exps, {}, self.ping(deadline_epoch=NOW - 180), NOW)
        self.assertEqual(stale["result"],
                         "lead_ping_suppressed_stale_deadline")
        # Wrong event/role/work_key and stale/unissued fence.
        cases = [
            ({"event_id": "other-event"}, "lead_ping_wrong_event"),
            ({"role": "qa"}, "lead_ping_wrong_role"),
            ({"work_key": "platform:other:v1"},
             "lead_ping_wrong_work_key"),
            ({"fence": 2}, "lead_ping_unissued_fence"),
        ]
        for over, expected in cases:
            with self.subTest(expected=expected):
                decision, _ = lead_ping_decision(
                    exps, {}, {**hb_ping, **over}, NOW)
                self.assertEqual(decision["result"], expected)
                self.assertFalse(decision["send"])
                self.assertFalse(decision["ack_rearmed"])
        fenced = [dict(e, fence=2) for e in exps]
        decision, _ = lead_ping_decision(fenced, {}, hb_ping, NOW)
        self.assertEqual(decision["result"], "lead_ping_stale_fence")
        # New fence + renewed deadline after lease expiry: one send.
        decision, _ = lead_ping_decision(
            fenced, {}, {**hb_ping, "fence": 2}, NOW)
        self.assertTrue(decision["send"])
        # DONE closes: no ping at all.
        done_exps = [dict(e, state="done", progress_rank=3)
                     for e in exps]
        decision, _ = lead_ping_decision(
            done_exps, {}, hb_ping, NOW)
        self.assertEqual(decision["result"],
                         "lead_ping_suppressed_closed")
        # Ping budget: a third auto-ping escalates instead.
        decision, _ = reserve_lead_ping(
            {}, self.ping(ping_number=3), NOW)
        self.assertEqual(decision["result"],
                         "lead_ping_budget_exhausted")
        self.assertEqual(decision["next_action"],
                         "escalate_lead_if_silent")

    def test_coordinator_reserves_ledger_race_duplicate_existing(self):
        claimed = exp(kind="heartbeat", state="claimed",
                      progress_rank=1, threshold_s=120,
                      work_key="platform:cg5:v1", fence=1)
        actions, _, state, exps = coordinator_step(
            [claimed], {}, NOW)
        self.assertEqual([a["ping_number"] for a in actions], [1])
        self.assertEqual(actions[0]["steps_to_execute"],
                         ["expectation", "comment", "status",
                          "signal"])
        ledger = state["coordinator"]["lead_pings"]
        self.assertIn(actions[0]["lead_ping_key"], ledger)
        # Racing coordinator with persisted state: duplicate, no
        # second action, even if the legacy sent key was lost.
        state["coordinator"]["sent"] = []
        record = state["coordinator"]["pings"][
            f"{EVENT}:platform:cg5:v1:1"]
        record["ping_count"] = 0
        record["last_ping_epoch"] = None
        actions2, obs2, _, _ = coordinator_step(exps, state, NOW)
        self.assertEqual(actions2, [])
        deduped = [o for o in obs2
                   if o.get("result") == "auto_ping_deduplicated"]
        self.assertEqual(len(deduped), 1)
        self.assertTrue(deduped[0]["duplicate_existing"])
        self.assertFalse(deduped[0]["ack_rearmed"])
        self.assertIsNotNone(deduped[0]["winner"])

    def test_malformed_ledger_fail_safe_no_ping(self):
        decision, state = reserve_lead_ping(
            {"coordinator": {"lead_pings": "junk"}}, self.ping(), NOW)
        self.assertEqual(decision["result"],
                         "coordinator_state_malformed")
        self.assertFalse(decision["send"])
        claimed = exp(kind="heartbeat", state="claimed",
                      progress_rank=1, threshold_s=120,
                      work_key="platform:cg5:v1", fence=1)
        actions, obs, _, _ = coordinator_step(
            [claimed],
            {"coordinator": {"sent": [], "pings": {},
                             "lead_pings": "junk"}}, NOW)
        self.assertEqual(actions, [])
        self.assertIn("coordinator_state_malformed", results(obs))

    def test_short_ack_claim_comment_trace_replay_no_false_alert(self):
        # Replay 24/12/2026: assign 18:12:39, short ACK+CLAIM
        # 18:13:07, watchdog ACK alert 18:14:45 because the short
        # claim was never converted to a trace (bell still showed
        # the previous event's done).  Parsed + ingested first, it
        # satisfies ACK and renews heartbeat: no false alert/ping.
        assign = NOW
        ack = exp(kind="ack", assigned_at_epoch=assign,
                  last_trace_epoch=assign, threshold_s=60,
                  work_key="platform:cg5:v1", fence=1)
        heartbeat = exp(kind="heartbeat", assigned_at_epoch=assign,
                        last_trace_epoch=assign, threshold_s=300,
                        work_key="platform:cg5:v1", fence=1)
        parsed = trace_from_comment(
            "[Dev-Platform] ACK + CLAIM lead ping idempotency "
            f"#141 — event_id {EVENT}, wake seq706.",
            comment_id="8030956360", created_at=assign + 28)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["kind"], "claim")
        self.assertEqual(parsed["role"], "platform")
        alerts, obs, state, exps = evaluate_with_expectations(
            [ack, heartbeat], {}, {}, assign + 126, traces=[parsed])
        self.assertEqual(alerts, [])
        self.assertIn("ack_satisfied_no_alert", results(obs))
        actions, obs, state, exps = coordinator_step(
            exps, state, assign + 126)
        self.assertEqual(actions, [])
        self.assertIn("coordinator_ack_satisfied", results(obs))
        # Lead comments are never worker traces; a short heartbeat
        # parses but still fails CG-1 schema and extends nothing.
        self.assertIsNone(trace_from_comment(
            f"[Lead] PING 1: CLAIM overdue — event_id {EVENT}",
            comment_id="lead-1", created_at=assign + 400))
        short_hb = trace_from_comment(
            f"[Dev-Platform] HEARTBEAT #141 — event_id {EVENT}.",
            comment_id="hb-short", created_at=assign + 200)
        self.assertEqual(short_hb["kind"], "heartbeat")
        exps2, obs2, _ = ingest_traces(
            exps, state, [short_hb], assign + 200)
        self.assertIn("heartbeat_schema_rejected_no_extend",
                      results(obs2))
        heartbeat_exp = [e for e in exps2
                         if e["kind"] == "heartbeat"][0]
        self.assertEqual(heartbeat_exp["last_trace_epoch"],
                         assign + 28)



class FlexSignLabelAlias(unittest.TestCase):
    """Fault injection: Flex signs [Worker Đa Nhiệm], not [Flex].

    Regression Issue #315 2026-12-28: ROLE_MARKERS lacked the alias,
    so Flex CLAIM/HEARTBEAT/DONE parsed to None, expectations never
    ingested them, and the watchdog raised false overdue alerts.
    """

    FLEX_EVENT = "flex-fix-pr321-docs-sync-20261228-1448"

    def _comment(self, kind, event=None, label="Worker Đa Nhiệm",
                 created_at=None):
        return {"id": 8143553642,
                "created_at": NOW - 60 if created_at is None
                else created_at,
                "body": (f"[{label}] {kind} — Issue #315\n"
                         f"event_id: {event or self.FLEX_EVENT}\n"
                         "role: Flex\nfence: 1\n"
                         "progress: docs_sync updated, CI checking\n"
                         "target_files: [tools/lead_automation/README.md]\n"
                         "current_step: verify CI exact-head\n"
                         "evidence: head e9c1c9c\n"
                         "next_step: DONE after CI\n"
                         "next_checkpoint_at: "
                         "2027-01-15T16:00:00+07:00\n"
                         "blocker: none\n")}

    def test_alias_claim_heartbeat_done_parse_as_flex(self):
        for kind, want in [("CLAIM", "claim"),
                           ("HEARTBEAT", "heartbeat"),
                           ("DONE", "done")]:
            with self.subTest(kind=kind):
                trace = trace_from_comment(self._comment(kind))
                self.assertIsNotNone(trace)
                self.assertEqual(trace["role"], "flex")
                self.assertEqual(trace["kind"], want)
                self.assertEqual(trace["event_id"], self.FLEX_EVENT)
                self.assertEqual(trace["fence"], 1)

    def test_alias_heartbeat_ingests_and_no_false_alert(self):
        heartbeat_exp = exp(event_id=self.FLEX_EVENT, role="flex",
                            kind="heartbeat", state="working",
                            progress_rank=2)
        trace = trace_from_comment(
            self._comment("HEARTBEAT", created_at=NOW - 200))
        alerts, obs, state, exps = evaluate_with_expectations(
            [heartbeat_exp], {}, {}, NOW - 100, traces=[trace])
        self.assertEqual(alerts, [])
        self.assertIn("trace_ingested", results(obs))
        self.assertEqual(exps[0]["last_trace_epoch"], NOW - 200)
        # Second poll past the old deadline still raises nothing.
        alerts2, _, _, _ = evaluate_with_expectations(
            exps, state, {}, NOW + 120)
        self.assertEqual(alerts2, [])

    def test_canonical_flex_label_still_parses(self):
        trace = trace_from_comment(
            self._comment("HEARTBEAT", label="Flex"))
        self.assertEqual(trace["role"], "flex")

    def test_unknown_and_quoted_labels_stay_fail_closed(self):
        self.assertIsNone(trace_from_comment(
            self._comment("HEARTBEAT", label="Worker La")))
        quoted = self._comment("HEARTBEAT")
        quoted["body"] = "> " + quoted["body"]
        self.assertIsNone(trace_from_comment(quoted))
        lead = self._comment("PING HEARTBEAT overdue", label="Lead")
        self.assertIsNone(trace_from_comment(lead))

class OverheadAndReplay(unittest.TestCase):
    def test_benchmark_measurable_no_network(self):
        out = benchmark(items=20, rounds=20)
        self.assertEqual(out["network_requests"], 0)
        self.assertEqual(out["lead_ping_idempotency"], "included")
        self.assertGreaterEqual(out["median_overhead_ms"], 0)
        self.assertLess(out["median_overhead_ms"], 1000)

    def test_dry_run_replay_ok(self):
        self.assertTrue(dry_run_replay()["ok"])

    def test_evaluate_backward_compatible_three_tuple(self):
        alerts, observations, state = evaluate([exp()], {}, {}, NOW)
        self.assertEqual(alerts, [])
        self.assertIn("candidate_first_confirmation", results(observations))



class TraceIngest315Subcommands(unittest.TestCase):
    """Issue #315: inbox #315 trace-ingest + hook subcommands."""

    EVENT315 = "platform-watchdog-trace315-subcommands-20261228-1727"
    FLEX_EVENT = "flex-manifest-bootstrap-role-20261228-1722"

    def _comment(self, kind, event=None, created_at=NOW - 240,
                 label="Dev-Platform", body_extra=""):
        return {"id": abs(hash((kind, event, created_at))) % 10**9,
                "created_at": created_at,
                "body": (f"[{label}] {kind} — Issue #315\n"
                         f"event_id: {event or self.EVENT315}\n"
                         f"fence: 1\n{body_extra}")}

    def _heartbeat_comment(self, created_at=NOW - 120):
        body = heartbeat_body(event_id=self.EVENT315)
        return self._comment("HEARTBEAT", created_at=created_at,
                             body_extra=body + "\n")

    def test_315_claim_heartbeat_done_ingest_no_false_alert(self):
        comments = [
            self._comment("CLAIM", created_at=NOW - 240),
            self._heartbeat_comment(),
            self._comment("DONE", created_at=NOW - 60),
            {"id": 1, "created_at": NOW - 30,
             "body": "[Lead] PING HEARTBEAT overdue\n"
                     f"event_id: {self.EVENT315}"},
        ]
        traces = comments_payload_to_traces({"issue_comments": comments})
        self.assertEqual([t["kind"] for t in traces],
                         ["claim", "heartbeat", "done"])
        heartbeat_exp = exp(event_id=self.EVENT315, issue=315,
                            kind="heartbeat", state="working",
                            progress_rank=2, last_trace_epoch=NOW - 300,
                            threshold_s=120)
        alerts, obs, _state, exps = evaluate_with_expectations(
            [heartbeat_exp], {}, {}, NOW, traces=traces)
        self.assertEqual(alerts, [])
        alerts2, _, _, _ = evaluate_with_expectations(
            exps, _state, {}, NOW + 600, traces=[])
        self.assertEqual(alerts2, [])

    def test_flex_without_claim_still_alerts_actionable(self):
        flex_exp = exp(event_id=self.FLEX_EVENT, role="flex", issue=315,
                       kind="ack", state="assigned",
                       assigned_at_epoch=NOW - 600,
                       last_trace_epoch=NOW - 600, threshold_s=120)
        traces = comments_payload_to_traces([self._comment("CLAIM")])
        alerts, _obs, state, exps = evaluate_with_expectations(
            [flex_exp], {}, {}, NOW, traces=traces)
        self.assertEqual(alerts, [])  # first confirmation only
        alerts, _obs, _state, _exps = evaluate_with_expectations(
            exps, state, {}, NOW + 60, traces=traces)
        self.assertEqual(len(alerts), 1)
        self.assertTrue(alerts[0]["actionable"])
        self.assertTrue(alerts[0]["report_to_hao"])
        self.assertEqual(alerts[0]["event_id"], self.FLEX_EVENT)

    def test_malformed_comments_fail_closed_out_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            comments_file = Path(tmp) / "comments.json"
            out = Path(tmp) / "traces.json"
            out.write_text('{"traces": [{"event_id": "keep-me"}]}')
            for payload in ('{"issue_comments": [{"body": 123}]}',
                            '{"issue_comments": "junk"}',
                            'not json', '{"comments": [42]}'):
                comments_file.write_text(payload)
                rc = cmd_comments_to_traces(types.SimpleNamespace(
                    comments_file=str(comments_file), out=str(out)))
                self.assertEqual(rc, 2, payload)
                self.assertIn("keep-me", out.read_text())

    def test_comments_to_traces_cli_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            comments_file = Path(tmp) / "comments.json"
            out = Path(tmp) / "traces.json"
            comments_file.write_text(json.dumps(
                [self._comment("CLAIM")]))
            rc = cmd_comments_to_traces(types.SimpleNamespace(
                comments_file=str(comments_file), out=str(out)))
            self.assertEqual(rc, 0)
            traces = json.loads(out.read_text())["traces"]
            self.assertEqual(traces[0]["kind"], "claim")
            self.assertEqual(traces[0]["event_id"], self.EVENT315)

    def _pending(self, event, deadline=NOW - 300, generation=1):
        return {"alert_key": f"{event}:heartbeat:{deadline}:f{generation}",
                "event_id": event, "role": "platform",
                "kind": "heartbeat", "generation": generation,
                "deadline_epoch": deadline, "report_to_hao": True,
                "actionable": True}

    def test_prune_done_and_newer_trace_keep_actionable(self):
        pending = [self._pending("done-event"),
                   self._pending(self.EVENT315),
                   self._pending(self.FLEX_EVENT)]
        expectations = [exp(event_id="done-event", state="done"),
                        exp(event_id=self.EVENT315, state="working"),
                        exp(event_id=self.FLEX_EVENT, role="flex",
                            state="assigned")]
        traces = [
            {"id": "t1", "event_id": self.EVENT315, "role": "platform",
             "kind": "claim", "timestamp_epoch": NOW - 60, "fence": 1},
        ]
        fresh = [self._pending(self.FLEX_EVENT),
                 self._pending("fresh-event", deadline=NOW - 60)]
        kept, pruned, added = prune_pending_alerts(
            pending, expectations, traces, fresh)
        self.assertEqual([e["event_id"] for e in kept],
                         [self.FLEX_EVENT, "fresh-event"])
        self.assertEqual({p["event_id"] for p in pruned},
                         {"done-event", self.EVENT315})
        self.assertEqual(added, [fresh[1]["alert_key"]])

    def test_prune_invalid_heartbeat_and_old_generation_keep(self):
        pending = [self._pending(self.EVENT315, generation=2)]
        traces = [
            {"id": "t1", "event_id": self.EVENT315, "role": "platform",
             "kind": "heartbeat", "timestamp_epoch": NOW - 60,
             "fence": 2, "body": "one line heartbeat"},
            {"id": "t2", "event_id": self.EVENT315, "role": "platform",
             "kind": "done", "timestamp_epoch": NOW - 30, "fence": 1},
        ]
        kept, pruned, _added = prune_pending_alerts(
            pending, [], traces, [])
        self.assertEqual(len(kept), 1)
        self.assertEqual(pruned, [])

    def test_prune_pending_corrupt_input_fail_closed_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            pending = Path(tmp) / "pending.json"
            expectations = Path(tmp) / "expectations.json"
            fresh = Path(tmp) / "fresh.json"
            original = json.dumps([self._pending(self.FLEX_EVENT)])
            pending.write_text(original)
            expectations.write_text('{"expectations": []}')
            fresh.write_text('{"alerts": []}')
            # Corrupt expectations: pending must not be rewritten.
            expectations.write_text('{"expectations": "junk"}')
            rc = cmd_prune_pending(types.SimpleNamespace(
                pending=str(pending), expectations=str(expectations),
                traces_file=None, fresh_alerts_file=str(fresh)))
            self.assertEqual(rc, 2)
            self.assertEqual(pending.read_text(), original)
            # Corrupt pending itself: also untouched.
            pending.write_text('[{"no_alert_key": true}]')
            expectations.write_text('{"expectations": []}')
            rc = cmd_prune_pending(types.SimpleNamespace(
                pending=str(pending), expectations=str(expectations),
                traces_file=None, fresh_alerts_file=str(fresh)))
            self.assertEqual(rc, 2)
            self.assertEqual(pending.read_text(),
                             '[{"no_alert_key": true}]')

    def test_hook_calls_only_existing_subcommands_inbox_315(self):
        here = Path(__file__).resolve().parent
        hook = (here / "elementals-status-hook-pilot.sh").read_text()
        self.assertIn('INBOX_ISSUES:-315', hook)
        self.assertIn("watchdog_subcommand_missing", hook)
        help_out = subprocess.run(
            [sys.executable, str(here / "watchdog.py"), "--help"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(help_out.returncode, 0, help_out.stderr)
        for subcommand in ("comments-to-traces", "prune-pending"):
            self.assertIn(subcommand, hook)
            self.assertIn(subcommand, help_out.stdout)
        # Trace file is passed into check (ingest before alert).
        self.assertIn("--traces-file", hook)

if __name__ == "__main__":
    unittest.main()
