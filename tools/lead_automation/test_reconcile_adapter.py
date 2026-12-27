#!/usr/bin/env python3
"""Fault-injection tests for reconcile_adapter (Issue #259).

Run: python3 tools/lead_automation/test_reconcile_adapter.py

Covers the fetcher/executor wiring residual from QA PASS PR #279
(8110465962) / postmerge (8110608467): fresh STATUS/comments/
registry/PR-CI fetch through an injected transport, partial fetch
fail-closed, Character/Content STATUS line mapping, executor
marker dedupe, and crash-boundary retry (post-then-crash and
bell-failure) without duplicate or lost actions.  QA FAIL
PR #281 ``bb1cea9`` F1-F3 adds: wrong-type PR head/title/body and
registry records fail closed, wrong-type comment bodies never
reach the executor as ``ok``, and a create-comment response
without a verifiable comment id is not posted/persisted.  No network:
the transport is a fake recording every slug it is asked for.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from reconcile_adapter import (AdapterError, CanonicalExecutor,
                               GitHubFetcher, assignments_from_status)
from reconcile_caller import load_state, run_once

EVENT = "platform-reconcile-fetcher-executor-main406c5a8-20261227-1012"
NOW = "2026-12-27T10:20:00+07:00"
STATUS = (
    "updated: 2026-12-27T10:16:27+07:00\nmain: 406c5a8\n"
    "agent-status: seq=1752 g=0 p=0 t=27652 q=0 c=0 l=0\n\n"
    "Dev-Platform: state:assigned; assigned:#259; event_id:%s; "
    "checkpoint:2026-12-27T13:00:00+07:00; "
    "deadline:2026-12-27T13:00:00+07:00; "
    "work_key:platform:reconcile:fetcher-executor:v1; fence:1\n"
    "Character/Content: state:assigned; assigned:#259; "
    "event_id:content-docs-20261227; "
    "checkpoint:2026-12-27T12:30:00+07:00; "
    "deadline:2026-12-27T12:30:00+07:00; "
    "work_key:content:docs:v1; fence:1\n"
    "Lead: state:production; next:watch\n" % EVENT)
ASSIGN_COMMENT = {
    "id": 101, "created_at": "2026-12-27T10:10:35+07:00",
    "body": "[Lead] ASSIGN Dev-Platform — Issue #259\n"
            "event_id: `%s`\n" % EVENT}
ASSIGN_CONTENT = {
    "id": 102, "created_at": "2026-12-27T10:11:32+07:00",
    "body": "[Lead] ASSIGN Character/Content — Issue #259\n"
            "event_id: `content-docs-20261227`\n"}
CLAIM = {
    "id": 103, "created_at": "2026-12-27T10:13:05+07:00",
    "body": "[Dev-Platform] CLAIM — Issue #259\n"
            "event_id: %s\nfence: 1\n" % EVENT}
COMMENTS = [ASSIGN_COMMENT, ASSIGN_CONTENT, CLAIM]


class FakeTransport:
    def __init__(self, comments=COMMENTS, prs=(), check_runs=(),
                 fail_slug=None, create_responses=()):
        self.comments = list(comments)
        self.prs = list(prs)
        self.check_runs = list(check_runs)
        self.fail_slug = fail_slug
        self.create_responses = list(create_responses)
        self.calls = []
        self.created = []

    def __call__(self, slug, arguments):
        self.calls.append((slug, dict(arguments)))
        if slug == self.fail_slug:
            raise AdapterError("%s simulated failure" % slug)
        if slug == "GITHUB_GET_AN_ISSUE":
            if arguments["issue_number"] == 15:
                return {"body": STATUS}
            return {"comments": len(self.comments)}
        if slug == "GITHUB_LIST_ISSUE_COMMENTS":
            per, page = arguments["per_page"], arguments["page"]
            return {"comments":
                    self.comments[(page - 1) * per:page * per]}
        if slug == "GITHUB_LIST_PULL_REQUESTS":
            per, page = arguments["per_page"], arguments["page"]
            return {"pull_requests":
                    self.prs[(page - 1) * per:page * per]}
        if slug == "GITHUB_LIST_CHECK_RUNS_FOR_A_REF":
            return {"check_runs": self.check_runs}
        if slug == "GITHUB_CREATE_AN_ISSUE_COMMENT":
            if self.create_responses:
                response = self.create_responses.pop(0)
                # A queued malformed response simulates a transport
                # reply with no verifiable created comment; only a
                # response carrying an id records a creation.
                if isinstance(response, dict) and isinstance(
                        response.get("id"), int) and not isinstance(
                        response.get("id"), bool):
                    self.created.append(
                        {"id": response["id"],
                         "body": arguments["body"]})
                    self.comments.append(self.created[-1])
                return response
            comment = {"id": 900 + len(self.created),
                       "body": arguments["body"]}
            self.created.append(comment)
            self.comments.append(comment)
            return comment
        raise AdapterError("unexpected slug %s" % slug)


class TestReconcileAdapter(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.ledger = os.path.join(self.dir, "state.json")

    def test_fetcher_maps_status_registry_and_pr_ci(self):
        pr = {"number": 281, "title": "[Dev-Platform] adapter",
              "body": "event_id: %s" % EVENT,
              "head": {"sha": "abc123"}}
        runs = [{"status": "completed", "conclusion": "success"},
                {"status": "completed", "conclusion": "success"}]
        transport = FakeTransport(prs=[pr], check_runs=runs)
        fetched = GitHubFetcher(transport)()
        self.assertTrue(fetched["fetch"]["ok"], fetched["fetch"])
        roles = {a["role"] for a in fetched["assignments"]}
        self.assertEqual(roles, {"Dev-Platform", "Character/Content"})
        platform = [a for a in fetched["assignments"]
                    if a["role"] == "Dev-Platform"][0]
        self.assertEqual(platform["assigned_at"],
                         "2026-12-27T10:10:35+07:00")
        self.assertEqual(fetched["prs"],
                         [{"event_id": EVENT, "number": 281,
                           "ci": "success"}])

    def test_fetcher_partial_on_transport_failure_fail_closed(self):
        transport = FakeTransport(fail_slug="GITHUB_LIST_PULL_REQUESTS")
        fetched = GitHubFetcher(transport)()
        self.assertFalse(fetched["fetch"]["ok"])
        self.assertTrue(fetched["fetch"]["partial"])
        executed = []
        result = run_once(lambda: fetched, executed.append,
                          self.ledger, clock=lambda: NOW)
        self.assertEqual([a["kind"] for a in result["actions"]],
                         ["fetch_blocked"])

    def test_assignment_without_assigned_at_is_partial(self):
        # No ASSIGN comment in window and no registry entry:
        # assigned_at must not be guessed from STATUS updated.
        assignments, errors = assignments_from_status(
            STATUS, [CLAIM], registry={})
        self.assertEqual(assignments, [])
        self.assertTrue(any("assigned_at" in e for e in errors), errors)
        registry = {EVENT: {"assigned_at": "2026-12-27T10:10:35+07:00"},
                    "content-docs-20261227":
                    {"assigned_at": "2026-12-27T10:11:32+07:00"}}
        assignments, errors = assignments_from_status(
            STATUS, [CLAIM], registry=registry)
        self.assertEqual(errors, [])
        self.assertEqual(len(assignments), 2)

    def test_executor_posts_once_marker_dedupe(self):
        transport = FakeTransport()
        action = {"kind": "ping_ack", "key": "k|e|ping_ack|fence=1|b",
                  "event_id": EVENT, "role": "Dev-Platform",
                  "work_key": "platform:reconcile:fetcher-executor:v1",
                  "fence": 1, "reason": "no CLAIM",
                  "checkpoint": "2026-12-27T13:00:00+07:00",
                  "deadline": "2026-12-27T13:00:00+07:00"}
        executor = CanonicalExecutor(transport, comments=COMMENTS)
        executor(action)
        # Retry with the fresh tail (marker present): no duplicate.
        retry = CanonicalExecutor(transport,
                                  comments=transport.comments)
        retry(action)
        self.assertEqual(len(transport.created), 1)
        self.assertIn(action["key"], transport.created[0]["body"])

    def test_executor_fetch_blocked_posts_nothing(self):
        transport = FakeTransport()
        executor = CanonicalExecutor(transport, comments=COMMENTS)
        result = executor({"kind": "fetch_blocked", "key": "fb|1"})
        self.assertEqual(result["skipped"], "fetch_blocked-bookkeeping")
        self.assertEqual(transport.created, [])

    def test_crash_after_post_before_ledger_retry_no_duplicate(self):
        # Bell raises after the comment posted: run_once must not
        # persist the key; the retry sees the marker, re-runs the
        # bell, posts no second comment, then persists.
        claim_content = {
            "id": 104, "created_at": "2026-12-27T10:15:17+07:00",
            "body": "[Character/Content] CLAIM — Issue #259\n"
                    "event_id: content-docs-20261227\nfence: 1\n"}
        transport = FakeTransport(comments=[ASSIGN_COMMENT,
                                            ASSIGN_CONTENT,
                                            claim_content])
        fetcher = GitHubFetcher(transport)
        bell_calls = []

        def flaky_bell(action):
            bell_calls.append(action["key"])
            if len(bell_calls) == 1:
                raise AdapterError("bell crash after post")

        def attempt():
            holder = {}

            def fetch():
                fetched = fetcher()
                holder["comments"] = fetched["comments"]
                return fetched

            def execute(action):
                return CanonicalExecutor(
                    transport, comments=holder["comments"],
                    bell=flaky_bell)(action)

            return run_once(fetch, execute, self.ledger,
                            clock=lambda: NOW)

        with self.assertRaises(AdapterError):
            attempt()
        self.assertEqual(len(transport.created), 1)
        self.assertEqual(load_state(self.ledger)["ledger"], set())
        result = attempt()
        self.assertEqual(len(transport.created), 1)
        self.assertEqual(len(bell_calls), 2)
        self.assertEqual(len(result["executed"]), 1)
        self.assertEqual(len(load_state(self.ledger)["ledger"]), 1)

    def _action(self):
        return {"kind": "ping_ack", "key": "k|e|ping_ack|fence=1|b",
                "event_id": EVENT, "role": "Dev-Platform",
                "work_key": "platform:reconcile:fetcher-executor:v1",
                "fence": 1, "reason": "no CLAIM",
                "checkpoint": "2026-12-27T13:00:00+07:00",
                "deadline": "2026-12-27T13:00:00+07:00"}

    def test_f1_malformed_pr_and_registry_fail_closed(self):
        # QA reproduction: head as string for an assigned event.
        bad_prs = [
            {"number": 1, "title": EVENT, "body": "", "head": "abc"},
            {"number": 1, "title": EVENT, "body": "",
             "head": {"sha": 123}},
            {"number": 1, "title": 123, "body": EVENT,
             "head": {"sha": "abc"}},
            {"number": 1, "title": EVENT, "body": {"x": 1},
             "head": {"sha": "abc"}},
            {"number": "1", "title": EVENT, "body": "",
             "head": {"sha": "abc"}},
            "not-a-pr-record",
        ]
        for pr in bad_prs:
            with self.subTest(pr=pr):
                fetched = GitHubFetcher(FakeTransport(prs=[pr]))()
                self.assertFalse(fetched["fetch"]["ok"])
                self.assertTrue(fetched["fetch"]["partial"])
                self.assertTrue(fetched["fetch"]["errors"])
                executed = []
                result = run_once(lambda: fetched, executed.append,
                                  self.ledger, clock=lambda: NOW)
                self.assertEqual([a["kind"] for a in result["actions"]],
                                 ["fetch_blocked"])
        # Registry record / field wrong-type: no ValueError escapes.
        for registry in ({EVENT: "oops"},
                         {EVENT: {"assigned_at": 123}},
                         {EVENT: {"fence": True}},
                         "not-a-registry"):
            with self.subTest(registry=registry):
                assignments, errors = assignments_from_status(
                    STATUS, COMMENTS, registry=registry)
                self.assertTrue(errors, registry)
                fetched = GitHubFetcher(
                    FakeTransport(), registry=registry)()
                self.assertFalse(fetched["fetch"]["ok"])

    def test_f2_malformed_comment_body_fetch_blocked(self):
        for body in (123, {"x": 1}, ["x"], None):
            with self.subTest(body=body):
                bad = {"id": 104,
                       "created_at": "2026-12-27T10:15:00+07:00",
                       "body": body}
                transport = FakeTransport(
                    comments=COMMENTS + [bad])
                fetched = GitHubFetcher(transport)()
                self.assertFalse(fetched["fetch"]["ok"])
                self.assertTrue(any("comment body malformed" in e
                                    for e in fetched["fetch"]["errors"]),
                                fetched["fetch"])
                executed = []
                result = run_once(lambda: fetched, executed.append,
                                  self.ledger, clock=lambda: NOW)
                self.assertEqual([a["kind"] for a in result["actions"]],
                                 ["fetch_blocked"])
                self.assertEqual(transport.created, [])
        # Executor dedupe defense-in-depth: malformed entries are
        # ignored, a valid marker comment still dedupes, and a
        # valid action still posts exactly once.
        action = self._action()
        marker = {"id": 105, "body": "reconcile-action-key: %s"
                  % action["key"]}
        transport = FakeTransport()
        executor = CanonicalExecutor(
            transport,
            comments=[{"id": 1, "body": 123}, "junk", marker])
        result = executor(action)
        self.assertFalse(result["posted"])
        self.assertEqual(transport.created, [])
        transport2 = FakeTransport()
        CanonicalExecutor(
            transport2, comments=[{"id": 1, "body": None}])(action)
        self.assertEqual(len(transport2.created), 1)

    def test_f3_unverifiable_create_response_not_persisted(self):
        # QA reproduction through run_once: assignment past ACK
        # deadline, create-comment replies without a verifiable
        # id -> AdapterError, ledger stays empty, retry with a
        # valid response posts exactly once and only then persists.
        for response in ([], {}, {"id": "900"}, {"id": True},
                         {"id": None}, {"comment": {}}):
            with self.subTest(response=response):
                if os.path.exists(self.ledger):
                    os.remove(self.ledger)
                claim_content = {
                    "id": 104,
                    "created_at": "2026-12-27T10:15:17+07:00",
                    "body": "[Character/Content] CLAIM — Issue #259\n"
                            "event_id: content-docs-20261227\n"
                            "fence: 1\n"}
                transport = FakeTransport(
                    comments=[ASSIGN_COMMENT, ASSIGN_CONTENT,
                               claim_content],
                    create_responses=[response, {"id": 901}])
                fetcher = GitHubFetcher(transport)

                def attempt():
                    holder = {}

                    def fetch():
                        fetched = fetcher()
                        holder["comments"] = fetched["comments"]
                        return fetched

                    def execute(action):
                        return CanonicalExecutor(
                            transport,
                            comments=holder["comments"])(action)

                    return run_once(fetch, execute, self.ledger,
                                    clock=lambda: NOW)

                with self.assertRaises(AdapterError):
                    attempt()
                self.assertEqual(load_state(self.ledger)["ledger"],
                                 set())
                self.assertEqual(transport.created, [])
                result = attempt()
                self.assertEqual(len(transport.created), 1)
                self.assertEqual(len(result["executed"]), 1)
                self.assertEqual(
                    len(load_state(self.ledger)["ledger"]), 1)
        # Documented nested shape with a valid id counts as posted.
        transport = FakeTransport(
            create_responses=[{"comment": {"id": 902}}])
        result = CanonicalExecutor(transport, comments=[])(
            self._action())
        self.assertTrue(result["posted"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
