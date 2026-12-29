#!/usr/bin/env python3
"""Fault-injection tests for queue_snapshot.py (Issue #141).

Run: python3 tools/agents/queue_snapshot/test_queue_snapshot.py
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import queue_snapshot as qs  # noqa: E402

ACTIVE = (
    "state:assigned; assigned:#141; event_id:{event}; main:0daa416; "
    "open_prs:16; exception:process-fail-pilot-fail-breaker-gate; "
    "checkpoint:2026-12-26T15:15+07:00; deadline:2026-12-26T19:15+07:00; "
    "next:next-step; work_key:{work}; sem:{sem}"
)


def status_body(presentation=None, seq=1250, lead=True, extra=""):
    lines = [
        "updated: 2026-12-26T12:15:00+07:00",
        "main: 0daa416",
        "open_PRS: 16",
        "mode: production-after-trial-20",
        "agent-status: seq=%d g=0 p=0 t=0 q=0 c=0 l=0" % seq,
        "",
        "Dev-Gameplay: " + ACTIVE.format(event="g-1", work="gameplay:x:v1", sem="g"),
        "Dev-Presentation: "
        + (presentation or "state:idle; main:0daa416; open_prs:16; next:cho-viec"),
        "Dev-Platform: " + ACTIVE.format(event="p-1", work="platform:x:v1", sem="p"),
        "QA: " + ACTIVE.format(event="q-1", work="qa:x:v1", sem="q"),
        "Character/Content: " + ACTIVE.format(event="c-1", work="content:x:v1", sem="c"),
    ]
    if lead:
        lines.append("Lead: state:production; last:lead-1215; next:watch")
    if extra:
        lines.append(extra)
    lines += ["", "## History", "- Dev-Presentation mentioned in prose, not a role line."]
    return ("\n".join(lines) + "\n").encode()


def queue_bytes(items):
    return json.dumps(items).encode()


def item(work_key="presentation:infra:x:v1", role="Dev-Presentation",
         status="ready", blocked_by=None, **extra):
    entry = {"work_key": work_key, "role": role, "status": status,
             "blocked_by": [] if blocked_by is None else blocked_by}
    entry.update(extra)
    return entry


class BuilderTest(unittest.TestCase):
    def build(self, status=None, approved=None, nxt=None):
        return qs.build(
            status_body() if status is None else status,
            queue_bytes([]) if approved is None else approved,
            queue_bytes([]) if nxt is None else nxt,
        )

    def assert_ok(self, result):
        code, out = result
        self.assertEqual(code, 0, out)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["errors"], [])
        return out

    def assert_fail(self, result, needle=None):
        code, out = result
        self.assertEqual(code, 2, out)
        self.assertEqual(out["status"], "fail_closed")
        self.assertIsNone(out["snapshot"])
        if needle:
            self.assertTrue(
                any(needle in error for error in out["errors"]),
                "%r not in %r" % (needle, out["errors"]),
            )
        return out

    # -- A5 real-ish case: seq1250 reduced, Presentation idle, empty queue
    def test_idle_empty_queue_snapshot(self):
        out = self.assert_ok(self.build())
        snap = out["snapshot"]
        self.assertEqual(set(snap), {"schema_version", "roles", "queue"})
        self.assertEqual(snap["schema_version"], 1)
        self.assertEqual(
            [r["role"] for r in snap["roles"]],
            ["Dev-Gameplay", "Dev-Presentation", "Dev-Platform",
             "Character/Content", "QA"],
        )
        states = {r["role"]: r["state"] for r in snap["roles"]}
        self.assertEqual(states["Dev-Presentation"], "idle")
        self.assertEqual(snap["queue"], [])
        self.assertEqual(out["source"]["status_seq"], 1250)
        self.assertEqual(out["source"]["main"], "0daa416")
        self.assertEqual(out["source"]["open_prs"], 16)
        self.assertEqual(out["source"]["approved_count"], 0)
        self.assertEqual(out["source"]["next_count"], 0)

    def test_idle_with_ready_item_and_blocked_ready(self):
        out = self.assert_ok(self.build(
            approved=queue_bytes([item()]),
            nxt=queue_bytes([item("presentation:infra:y:v1",
                                  blocked_by=["gate:b", "gate:a", "gate:a"])]),
        ))
        queue = out["snapshot"]["queue"]
        self.assertEqual([q["work_key"] for q in queue],
                         ["presentation:infra:x:v1", "presentation:infra:y:v1"])
        self.assertEqual(queue[0]["status"], "ready")
        self.assertEqual(queue[1]["blocked_by"], ["gate:a", "gate:b"])
        self.assertEqual(out["source"]["queue_count"], 2)

    def test_status_mapping_table(self):
        cases = {
            "ready": "ready", "approved": "not_ready", "pending": "not_ready",
            "queued": "not_ready", "not_ready": "not_ready",
            "blocked": "blocked", "needs-help": "blocked",
            "blocked_by_unresolved": "blocked",
            "assigned": "active", "claimed": "active", "working": "active",
            "active": "active", "done": "done", "completed": "done",
            "complete": "done", "closed": "done", "cancelled": "done",
            "canceled": "done",
        }
        items = [item("k:%02d" % i, status=src) for i, src in enumerate(cases)]
        out = self.assert_ok(self.build(approved=queue_bytes(items)))
        got = {q["work_key"]: q["status"] for q in out["snapshot"]["queue"]}
        for i, (src, mapped) in enumerate(cases.items()):
            self.assertEqual(got["k:%02d" % i], mapped, src)

    def test_ready_never_inferred_from_title_priority_empty_blocked(self):
        out = self.assert_ok(self.build(approved=queue_bytes([
            item(status="approved", title="ready to go", priority=1),
        ])))
        self.assertEqual(out["snapshot"]["queue"][0]["status"], "not_ready")
        self.assertNotIn("title", out["snapshot"]["queue"][0])
        self.assertNotIn("priority", out["snapshot"]["queue"][0])

    def test_queue_doc_object_shapes_and_stamps(self):
        approved = json.dumps({"queue": [item()], "status_seq": 1250,
                               "main": "0daa416"}).encode()
        nxt = json.dumps({"version": 1, "status_seq": 1250, "queue": [],
                          "observations": [], "surface": {}}).encode()
        self.assert_ok(self.build(approved=approved, nxt=nxt))

    def test_output_byte_stable_and_sorted(self):
        approved = queue_bytes([item("z:1"), item("a:1", role="QA")])
        first = qs.render(self.build(approved=approved)[1])
        second = qs.render(self.build(approved=approved)[1])
        self.assertEqual(first, second)
        self.assertNotIn("\n", first)
        queue = json.loads(first)["snapshot"]["queue"]
        self.assertEqual([q["work_key"] for q in queue], ["a:1", "z:1"])

    def test_lead_line_optional(self):
        self.assert_ok(self.build(status=status_body(lead=False)))

    def test_active_presentation_line(self):
        body = status_body(presentation=ACTIVE.format(
            event="presentation-queue-snapshot-builder-20261226-1215",
            work="presentation:infra:queue-snapshot-builder:v1", sem="p"))
        out = self.assert_ok(self.build(status=body))
        states = {r["role"]: r["state"] for r in out["snapshot"]["roles"]}
        self.assertEqual(states["Dev-Presentation"], "assigned")

    # -- A1 STATUS faults
    def test_status_missing_role(self):
        body = status_body().replace(b"QA: state:assigned", b"QA-x: state:assigned")
        self.assert_fail(self.build(status=body), "status_unknown_role:QA-x")

    def test_status_duplicate_role(self):
        body = status_body(extra="QA: state:idle")
        self.assert_fail(self.build(status=body), "status_duplicate_role:QA")

    def test_status_case_mismatched_role(self):
        body = status_body().replace(b"Dev-Presentation:", b"dev-presentation:")
        self.assert_fail(self.build(status=body), "status_unknown_role")

    def test_status_unknown_state(self):
        body = status_body(presentation="state:sleeping")
        self.assert_fail(self.build(status=body), "status_unknown_state")

    def test_status_active_missing_fields(self):
        for missing in ("assigned", "event_id", "work_key", "checkpoint", "deadline"):
            line = ACTIVE.format(event="e", work="w", sem="p")
            line = "; ".join(s for s in line.split("; ")
                             if not s.startswith(missing + ":"))
            self.assert_fail(
                self.build(status=status_body(presentation=line)),
                "status_active_missing_field:Dev-Presentation:%s" % missing,
            )

    def test_status_idle_carries_active_field(self):
        # Live fields still fail closed on idle/done; only the
        # assigned/event_id history pair is relaxed (see
        # test_idle_done_historical_assigned_event_id).
        for state in ("idle", "done"):
            for field in ("work_key:w", "checkpoint:2026-12-26T15:15+07:00",
                          "deadline:2026-12-26T19:15+07:00", "head:0daa416"):
                body = status_body(
                    presentation="state:%s; %s; next:x" % (state, field))
                self.assert_fail(
                    self.build(status=body),
                    "status_%s_carries_active_field" % state)

    def test_status_duplicate_field(self):
        body = status_body(presentation="state:idle; next:a; next:b")
        self.assert_fail(self.build(status=body), "status_duplicate_field")

    def test_status_header_type_faults(self):
        for old, new, needle in [
            (b"agent-status: seq=1250", b"agent-status: seq=abc", "status_agent_status_invalid"),
            (b"main: 0daa416", b"main: not-a-sha!", "status_main_invalid"),
            (b"open_PRS: 16", b"open_PRS: sixteen", "status_open_prs_invalid"),
            (b"open_PRS: 16", b"open_PRS: -1", "status_open_prs_invalid"),
            (b"updated: 2026-12-26T12:15:00+07:00", b"updated: 2026-12-26 12:15",
             "status_updated_invalid"),
        ]:
            self.assert_fail(self.build(status=status_body().replace(old, new)), needle)

    def test_status_checkpoint_after_deadline(self):
        line = ACTIVE.format(event="e", work="w", sem="p").replace(
            "checkpoint:2026-12-26T15:15", "checkpoint:2026-12-26T20:15")
        self.assert_fail(self.build(status=status_body(presentation=line)),
                         "status_checkpoint_after_deadline")

    def test_status_role_stamp_mismatch(self):
        # A per-role main older than the header is historical data,
        # not a mismatch (Lead decision 8172110206); only a
        # malformed stamp fails closed. open_prs still must agree.
        body = status_body(presentation="state:idle; main:abc1234; next:x")
        out = self.assert_ok(self.build(status=body))
        self.assertEqual(out["source"]["main"], "0daa416")
        body = status_body(presentation="state:idle; main:not-a-sha!; next:x")
        self.assert_fail(self.build(status=body), "status_role_main_invalid")
        body = status_body(presentation="state:idle; main:abc1234; open_prs:99")
        out = self.assert_fail(self.build(status=body), "open_prs_mismatch")
        self.assertFalse(any("role_main" in e for e in out["errors"]))

    def test_status_non_utf8_and_empty(self):
        self.assert_fail(self.build(status=b"\xff\xfe"), "status_non_utf8_input")
        self.assert_fail(self.build(status=b"  \n"), "status_empty_input")

    # -- A2 queue faults
    def test_queue_corrupt_family(self):
        for raw, needle in [
            (b"{not json", "approved_corrupt_json"),
            (b"\xff\xfe[]", "approved_non_utf8_input"),
            (b'[{"work_key":"a","work_key":"b"}]', "approved_duplicate_key:work_key"),
            (b'[{"work_key":"a","role":"QA","status":"ready","priority":NaN}]',
             "approved_non_finite_number:NaN"),
            (b'[{"work_key":"a","role":"QA","status":"ready","priority":Infinity}]',
             "approved_non_finite_number:Infinity"),
            (b'[{"work_key":"a","role":"QA","status":"ready","priority":1234567890123456789}]',
             "approved_huge_int"),
            (b"", "approved_empty_input"),
        ]:
            self.assert_fail(self.build(approved=raw), needle)

    def test_queue_not_list(self):
        self.assert_fail(self.build(approved=b'{"queue": {"a": 1}}'),
                         "approved_queue_not_list")
        self.assert_fail(self.build(approved=b'"ready"'), "approved_queue_not_list")
        self.assert_fail(self.build(approved=b'{"items": [], "queue": []}'),
                         "approved_queue_list_key_invalid")
        self.assert_fail(self.build(approved=b'{"bogus": []}'),
                         "approved_unknown_top_level_keys")

    def test_queue_item_missing_or_unknown(self):
        for entry, needle in [
            ({"role": "QA", "status": "ready"}, "approved_item_work_key_invalid"),
            ({"work_key": "a", "status": "ready"}, "approved_item_unknown_role"),
            ({"work_key": "a", "role": "QA"}, "approved_item_status_unmapped"),
            (item(role="dev-presentation"), "approved_item_unknown_role"),
            (item(status="gated"), "approved_item_status_unmapped:gated"),
            (item(status="READY"), "approved_item_status_unmapped:READY"),
            (item(blocked_by="gate:a"), "approved_item_blocked_by_invalid"),
            (item(blocked_by=[{"kind": "decision", "ref": "lead"}]),
             "approved_item_blocked_by_invalid"),
            (item(blocked_by=[""]), "approved_item_blocked_by_invalid"),
            (item(blockedby=[]), "approved_item_unknown_keys:blockedby"),
            ("not-an-object", "approved_item_not_object"),
        ]:
            self.assert_fail(self.build(approved=queue_bytes([entry])), needle)

    def test_duplicate_work_key_within_and_across(self):
        self.assert_fail(
            self.build(approved=queue_bytes([item(), item()])),
            "duplicate_work_key",
        )
        self.assert_fail(
            self.build(approved=queue_bytes([item()]),
                       nxt=queue_bytes([item()])),
            "duplicate_work_key",
        )

    def test_queue_stamp_mismatch(self):
        approved = json.dumps({"queue": [], "status_seq": 999}).encode()
        self.assert_fail(self.build(approved=approved),
                         "approved_status_seq_mismatch")
        nxt = json.dumps({"queue": [], "main": "abc1234"}).encode()
        self.assert_fail(self.build(nxt=nxt), "next_main_mismatch")

    # -- QA FAIL 8169945683 regressions (Issue #315 fix)
    def test_current_status_shape_f_counter_fence_main_prefix(self):
        # STATUS 2026-12-29 shape: agent-status carries the Flex
        # counter f=, every role line carries fence:1, and per-role
        # main is stamped at 8 hex against the 7-hex header main.
        body = status_body().replace(
            b"agent-status: seq=1250 g=0 p=0 t=0 q=0 c=0 l=0",
            b"agent-status: seq=1250 g=0 p=0 t=0 q=0 c=0 f=33862 l=0",
        ).replace(b"main:0daa416", b"main:0daa4160; fence:1")
        out = self.assert_ok(self.build(status=body))
        self.assertEqual(len(out["snapshot"]["roles"]), 5)
        # Queue-document main stamps agree by prefix too (full SHA).
        approved = json.dumps(
            {"queue": [], "main": "0daa4160" + "0" * 32}).encode()
        self.assert_ok(self.build(status=body, approved=approved))
        # A stale per-role main (different stamp, valid format) is
        # historical data and passes; a malformed one fails closed.
        stale = status_body().replace(
            b"Dev-Presentation: state:idle; main:0daa416",
            b"Dev-Presentation: state:idle; main:0daa4170")
        self.assert_ok(self.build(status=stale))
        bad = status_body().replace(
            b"Dev-Presentation: state:idle; main:0daa416",
            b"Dev-Presentation: state:idle; main:XYZ")
        self.assert_fail(self.build(status=bad), "status_role_main_invalid")
        bad_fence = status_body(
            presentation="state:idle; fence:one; next:x")
        self.assert_fail(self.build(status=bad_fence), "status_fence_invalid")

    def test_surrogate_and_control_fail_closed_everywhere(self):
        # Lone surrogate in a kept field (work_key): used to crash
        # the render with UnicodeEncodeError / rc=1 traceback.
        raw = (b'[{"work_key":"a\\ud800","role":"QA",'
               b'"status":"ready","blocked_by":[]}]')
        self.assert_fail(self.build(approved=raw),
                         "approved_invalid_string_character")
        # Surrogate/control hiding in dropped fields (title/note,
        # nested producer data, object keys) must not false-pass.
        for raw in (
            b'[{"work_key":"a","role":"QA","status":"ready",'
            b'"title":"bad\\ud800"}]',
            b'[{"work_key":"a","role":"QA","status":"ready",'
            b'"title":"bad\\u0007control"}]',
            b'[{"work_key":"a","role":"QA","status":"ready",'
            b'"note":{"nested":["ok","bad\\u0001"]}}]',
            b'[{"work_key":"a","role":"QA","status":"ready",'
            b'"bad\\ud800key":1}]',
            b'{"queue":[],"surface":{"x":"bad\\udfff"}}',
        ):
            self.assert_fail(self.build(approved=raw),
                             "approved_invalid_string_character")
        # Duplicate surrogate key: error detail stays renderable.
        raw = b'[{"a\\ud800":1,"a\\ud800":2}]'
        out = self.assert_fail(self.build(approved=raw),
                               "approved_duplicate_key")
        qs.render(out).encode("utf-8")  # one line, no encode crash
        # Control character in the STATUS text itself.
        body = status_body().replace(b"mode: production", b"mode: prod\x07uction")
        self.assert_fail(self.build(status=body), "status_invalid_character")

    def test_flex_line_below_prose_is_counted(self):
        # Current STATUS appends the Flex line after the
        # prose/history sections; Flex is recognized at any valid
        # position, so it is validated and counted (role_count 6),
        # while other role-like history lines stay ignored.
        body = status_body(extra=(
            "Flex: state:assigned; assigned:#315; event_id:flex-1; "
            "main:0daa4160; checkpoint:2026-12-29T08:45:00+07:00; "
            "deadline:2026-12-29T09:15:00+07:00; next:claim-now; "
            "work_key:flex:x:v1; fence:1; sem:flex:315:watch"))
        # extra= lands before the History heading in status_body, so
        # move it below the prose to mirror the real STATUS layout.
        lines = body.decode().splitlines()
        flex = [l for l in lines if l.startswith("Flex:")][0]
        lines.remove(flex)
        lines.append(flex)
        body2 = ("\n".join(lines) + "\n").encode()
        out = self.assert_ok(self.build(status=body2))
        self.assertEqual(len(out["snapshot"]["roles"]), 6)
        states = {r["role"]: r["state"] for r in out["snapshot"]["roles"]}
        self.assertEqual(states["Flex"], "assigned")
        # Byte-stable on rerun; a second Flex line below the prose
        # is a duplicate role, not history.
        again = self.assert_ok(self.build(status=body2))
        self.assertEqual(qs.render(out), qs.render(again))
        dup = body2 + flex.encode() + b"\n"
        self.assert_fail(self.build(status=dup),
                         "status_duplicate_role:Flex")

    # -- QA FAIL 8172015544 regressions (Issue #315 ASSIGN 8172110206)
    def test_idle_done_historical_assigned_event_id(self):
        # Mutation guard: restoring assigned/event_id to the live
        # field list turns this red (rc2 idle_carries_active_field).
        for state in ("idle", "done"):
            body = status_body(presentation=(
                "state:%s; assigned:#315; event_id:presentation-x-20261229-0843; "
                "main:638b8949; next:await-lead-assign; fence:1" % state))
            out = self.assert_ok(self.build(status=body))
            states = {r["role"]: r["state"] for r in out["snapshot"]["roles"]}
            self.assertEqual(states["Dev-Presentation"], state)
            self.assertEqual(out["snapshot"]["queue"], [])
        # Historical values are still format-validated.
        for line, needle in (
            ("state:idle; assigned:315; event_id:e-1", "status_assigned_invalid"),
            ("state:idle; assigned:#315; event_id:has space",
             "status_event_id_invalid"),
        ):
            self.assert_fail(
                self.build(status=status_body(presentation=line)), needle)
        # Active states still fail closed on missing live fields.
        body = status_body(presentation=(
            "state:assigned; assigned:#315; event_id:e-1; next:claim-now"))
        self.assert_fail(self.build(status=body),
                         "status_active_missing_field")

    def test_status_seq2397_real_shape_rc0_byte_stable(self):
        # STATUS #15 seq2397 (updated 2026-12-29T09:37:01+07:00,
        # header main 67378c5) header + role block as QA probed it
        # in FAIL 8172015544: four idle lines carrying assigned/
        # event_id history, Dev-Gameplay + Character/Content role
        # main 638b8949 stale against the header, QA assigned, and
        # the Flex line appended below the prose. Before the fix
        # this was rc2 with 10 errors; it must now build rc0 and
        # render byte-stable on a rerun.
        body = (
            "updated: 2026-12-29T09:37:01+07:00\n"
            "main: 67378c5\n"
            "open_PRS: 0\n"
            "mode: production-after-trial-20\n"
            "agent-status: seq=2397 g=27792 p=27793 t=27842 q=27836 "
            "c=27769 f=33866 l=0\n"
            "\n"
            "Dev-Gameplay: state:idle; assigned:#315; "
            "event_id:gameplay-fi-pr336-blockers-20261229-0900; "
            "main:638b8949; next:await-lead-assign; fence:1\n"
            "Dev-Presentation: state:idle; assigned:#315; "
            "event_id:presentation-fix-pr258-pr263-20261229-0843; "
            "main:67378c51; next:await-lead-assign; fence:1\n"
            "Dev-Platform: state:idle; assigned:#315; "
            "event_id:platform-sync-canary-main9afb8a2-20261229-0927; "
            "main:67378c51; next:await-lead-assign; fence:1\n"
            "QA: state:assigned; assigned:#315; "
            "event_id:qa-reverdict-pr258-pr263-20261229-0937; "
            "main:67378c51; checkpoint:2026-12-29T09:52:00+07:00; "
            "deadline:2026-12-29T10:37:00+07:00; next:claim-now; "
            "work_key:qa:reverdict:pr258-pr263:v1; fence:1\n"
            "Character/Content: state:idle; assigned:#315; "
            "event_id:content-sync-main638b894-20261229-0853; "
            "main:638b8949; next:await-lead-assign; fence:1\n"
            "Lead: state:production; "
            "last:accept-presentation-platform-done-assign-qa-0937; "
            "next:qa-reverdict-pr258-pr263-no-merge-pr200\n"
            "\n"
            "## Lead-only production contract\n"
            "- prose/history below the role block is ignored.\n"
            "Flex: state:idle; assigned:#315; "
            "event_id:flex-fix-pr336-qa-fail-20261229-0900; "
            "main:638b8949; next:await-qa-reverdict-pr336; fence:1\n"
        ).encode()
        first = self.assert_ok(self.build(status=body))
        second = self.assert_ok(self.build(status=body))
        self.assertEqual(qs.render(first), qs.render(second))
        self.assertEqual(first["source"]["status_seq"], 2397)
        self.assertEqual(first["source"]["main"], "67378c5")
        states = {r["role"]: r["state"] for r in first["snapshot"]["roles"]}
        self.assertEqual(states, {
            "Dev-Gameplay": "idle", "Dev-Presentation": "idle",
            "Dev-Platform": "idle", "Character/Content": "idle",
            "QA": "assigned", "Flex": "idle",
        })

    def test_flex_role_in_status_block_and_queue(self):
        # Mutation guard: removing Flex from the known roles turns
        # every assert_ok here red (status_unknown_role /
        # approved_item_unknown_role).
        flex_line = (
            "Flex: state:idle; assigned:#315; "
            "event_id:flex-fix-pr336-qa-fail-20261229-0900; "
            "main:638b8949; next:await-lead-assign; fence:1")
        out = self.assert_ok(self.build(
            status=status_body(extra=flex_line)))
        roles = [r["role"] for r in out["snapshot"]["roles"]]
        self.assertEqual(roles[-1], "Flex")
        self.assertEqual(out["source"]["role_count"], 6)
        # The Worker alias normalizes to Flex in the block too, and
        # Flex + alias together are a duplicate role.
        out = self.assert_ok(self.build(status=status_body(
            extra=flex_line.replace("Flex:", "Worker:", 1))))
        self.assertIn("Flex", [r["role"] for r in out["snapshot"]["roles"]])
        dup = status_body(extra=flex_line + "\n" + flex_line.replace(
            "Flex:", "Worker:", 1))
        self.assert_fail(self.build(status=dup), "status_duplicate_role:Flex")
        # Flex lifecycle matches the core roles: active needs the
        # live fields, idle must not carry them.
        self.assert_fail(
            self.build(status=status_body(
                extra="Flex: state:assigned; assigned:#315; event_id:f-1")),
            "status_active_missing_field:Flex")
        self.assert_fail(
            self.build(status=status_body(
                extra="Flex: state:idle; work_key:flex:x:v1")),
            "status_idle_carries_active_field:Flex:work_key")
        # Queue approved/next items may belong to Flex (or its
        # Worker alias, normalized); unknown roles still fail.
        out = self.assert_ok(self.build(
            approved=queue_bytes([item("flex:x:v1", role="Flex")]),
            nxt=queue_bytes([item("flex:y:v1", role="Worker",
                                  status="approved")]),
        ))
        self.assertEqual(
            [(q["work_key"], q["role"]) for q in out["snapshot"]["queue"]],
            [("flex:x:v1", "Flex"), ("flex:y:v1", "Flex")])
        self.assert_fail(
            self.build(approved=queue_bytes([item(role="Flexx")])),
            "approved_item_unknown_role:Flexx")

    def test_cli_surrogate_input_one_json_line_rc2(self):
        with tempfile.TemporaryDirectory() as tmp:
            status = Path(tmp) / "status.txt"
            approved = Path(tmp) / "approved.json"
            status.write_bytes(status_body())
            approved.write_bytes(
                b'[{"work_key":"a\\ud800","role":"QA",'
                b'"status":"ready","blocked_by":[]}]')
            code, out = self.run_cli(
                ["--status", str(status), "--approved", str(approved),
                 "--next", "-"],
                stdin=b"[]",
            )
            self.assertEqual(code, 2)
            self.assertEqual(out["status"], "fail_closed")

    # -- A4 CLI behaviour
    # -- Advisory wiring (Issue #315): idle-guard/Lead audit entrypoint
    def test_advisory_idle_with_ready_flagged(self):
        code, out = qs.build_advisory(
            status_body(), queue_bytes([item()]), queue_bytes([]))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["advisory"]["mode"], "advisory_read_only")
        self.assertEqual(
            out["advisory"]["flags"],
            ["idle_with_ready:Dev-Presentation:presentation:infra:x:v1"])
        self.assertEqual(out["advisory"]["ready_count"], 1)
        self.assertNotIn("Dev-Presentation",
                         out["advisory"]["idle_without_ready_roles"])

    def test_advisory_empty_queue_idle_no_false_alert(self):
        code, out = qs.build_advisory(
            status_body(), queue_bytes([]), queue_bytes([]))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["advisory"]["flags"], [])
        self.assertIn("Dev-Presentation", out["advisory"]["idle_roles"])
        self.assertIn("Dev-Presentation",
                      out["advisory"]["idle_without_ready_roles"])
        self.assertEqual(out["advisory"]["ready_count"], 0)

    def test_advisory_ready_blocked_or_active_not_flagged(self):
        code, out = qs.build_advisory(
            status_body(),
            queue_bytes([item(blocked_by=["gate:a"]),
                         item("gameplay:x:v2", role="Dev-Gameplay")]),
            queue_bytes([]))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["advisory"]["flags"], [])

    def test_advisory_flex_counted_and_flagged(self):
        body = status_body(extra="Flex: state:idle; main:0daa416; next:cho-viec")
        # Flex must be inside the contiguous role block, before Lead.
        lines = body.decode().splitlines()
        flex = lines.pop(lines.index(
            "Flex: state:idle; main:0daa416; next:cho-viec"))
        lines.insert(lines.index(
            "Lead: state:production; last:lead-1215; next:watch"), flex)
        code, out = qs.build_advisory(
            ("\n".join(lines) + "\n").encode(),
            queue_bytes([item("flex:infra:x:v1", role="Flex")]),
            queue_bytes([]))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["advisory"]["role_count"], 6)
        self.assertIn("Flex", out["advisory"]["roles"])
        self.assertEqual(out["advisory"]["flags"],
                         ["idle_with_ready:Flex:flex:infra:x:v1"])

    def test_advisory_flex_below_prose_counted_and_flagged(self):
        # Real STATUS layout: Flex idle appended below the prose.
        body = status_body()
        body += b"Flex: state:idle; main:0daa416; next:cho-viec\n"
        code, out = qs.build_advisory(
            body, queue_bytes([item("flex:infra:x:v1", role="Flex")]),
            queue_bytes([]))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["advisory"]["role_count"], 6)
        self.assertIn("Flex", out["advisory"]["roles"])
        self.assertEqual(out["advisory"]["flags"],
                         ["idle_with_ready:Flex:flex:infra:x:v1"])
        # No Flex line at all: role_count stays 5 (compatible).
        code, out = qs.build_advisory(
            status_body(), queue_bytes([]), queue_bytes([]))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["advisory"]["role_count"], 5)

    def test_advisory_malformed_fail_closed(self):
        code, out = qs.build_advisory(
            b"not a status", queue_bytes([]), queue_bytes([]))
        self.assertEqual(code, 2, out)
        self.assertEqual(out["status"], "fail_closed")
        self.assertIsNone(out["advisory"])
        self.assertIsNone(out["snapshot"])

    def run_cli(self, args, stdin=b""):
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("queue_snapshot.py"))] + args,
            input=stdin, capture_output=True, timeout=30,
        )
        self.assertEqual(proc.stderr, b"", proc.stderr)
        lines = proc.stdout.decode().strip().splitlines()
        self.assertEqual(len(lines), 1, proc.stdout)
        return proc.returncode, json.loads(lines[0])

    def test_cli_files_and_stdin(self):
        with tempfile.TemporaryDirectory() as tmp:
            status = Path(tmp) / "status.txt"
            approved = Path(tmp) / "approved.json"
            status.write_bytes(status_body())
            approved.write_bytes(queue_bytes([item()]))
            code, out = self.run_cli(
                ["--status", str(status), "--approved", str(approved),
                 "--next", "-"],
                stdin=b"[]",
            )
            self.assertEqual(code, 0)
            self.assertEqual(out["snapshot"]["queue"][0]["status"], "ready")

    def test_cli_advisory_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            status = Path(tmp) / "status.txt"; status.write_bytes(status_body())
            approved = Path(tmp) / "approved.json"
            approved.write_bytes(queue_bytes([item()]))
            nxt = Path(tmp) / "next.json"; nxt.write_bytes(queue_bytes([]))
            code, out = self.run_cli(["--advisory", "--status", str(status),
                                      "--approved", str(approved),
                                      "--next", str(nxt)])
            self.assertEqual(code, 0, out)
            self.assertEqual(
                out["advisory"]["flags"],
                ["idle_with_ready:Dev-Presentation:presentation:infra:x:v1"])
            code, out = self.run_cli(["--advisory", "--advisory",
                                      "--status", str(status),
                                      "--approved", str(approved),
                                      "--next", str(nxt)])
            self.assertEqual(code, 2, out)
            self.assertIsNone(out["advisory"])

    def test_cli_errors_one_json_line_no_traceback(self):
        for args in ([], ["--status"], ["--bogus", "x"],
                     ["--status", "-", "--approved", "-", "--next", "-"],
                     ["--status", "/nonexistent", "--approved", "-",
                      "--next", "/nonexistent"]):
            code, out = self.run_cli(args, stdin=b"[]")
            self.assertEqual(code, 2, args)
            self.assertEqual(out["status"], "fail_closed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
