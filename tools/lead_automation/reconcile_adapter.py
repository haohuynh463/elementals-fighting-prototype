#!/usr/bin/env python3
"""Real fetcher/executor adapter for the reconcile caller (#259).

Event ``platform-reconcile-fetcher-executor-main406c5a8-20261227-1012``:
close the QA PASS PR #279 / postmerge residual (8110465962 /
8110608467) by wiring :mod:`reconcile_caller` to real GitHub state
through the Lead runtime's confirmed channel (Composio MCP) and to
the canonical comment/bell executor path.  This module is the
adapter only: it does not enable itself in any running watchdog,
schedule, or hook.  Lead enables it after QA exact-head verdict;
until then nothing here is production-closed.

Fetcher contract (what :func:`GitHubFetcher.__call__` returns)::

    {"status_body": <STATUS #15 body str>,
     "comments": [<Issue #259 comment dicts, tail window>],
     "assignments": [<expectation records>],
     "prs": [<{event_id, number, ci}> for PRs naming an event>],
     "fetch": {"ok": bool, "partial": bool, "errors": [str]}}

Fail-closed rules:

- Every part must be fetched fresh in the same pass: STATUS #15,
  Issue #259 comment count + tail window, open PRs, and check-runs
  for PRs that name an assigned ``event_id``.  Any transport error,
  truncated ``data_preview`` payload, short/missing comment page,
  or unmapped assignment makes ``fetch.ok`` False (partial) and
  the caller emits exactly ``fetch_blocked`` -- never a decision
  from incomplete state.  ``None``/absent fields are not "ok"
  (enforced again in ``reconcile_caller.build_snapshot``).
- Assignments come from the STATUS #15 role lines
  (``state:assigned``/``working`` with ``event_id``/``work_key``/
  ``checkpoint``/``deadline``/``fence``).  ``assigned_at`` comes
  from the expectation registry when supplied, else from the Lead
  ASSIGN comment for that ``event_id`` inside the fetched comment
  window.  If neither is available the pass is partial: guessing
  ``assigned_at`` would corrupt ACK/heartbeat discipline.
- Wrong-type records are malformed state, never coerced and never
  an exception escaping the pass (QA FAIL PR #281 ``bb1cea9``
  F1/F2): a PR record whose ``head`` is not an object, whose
  ``head.sha`` is not a non-empty string, or whose
  ``title``/``body`` is not string-or-None, a registry record that
  is not an object, and a tail comment that is not an object or
  whose ``body`` is not a string (int/dict/list/None included)
  all make the fetch partial -> ``fetch_blocked`` with evidence,
  before any executor runs.  Valid comments stay in the returned
  tail; the malformed pass decides nothing from them.
- Comment pagination uses small pages (default 5) because large
  Composio responses return truncated previews; a preview is
  refused, never deduped/decided on.  The tail window (default
  last 100 comments) bounds request volume; assignments whose
  traces fall outside the window stay partial via the
  ``assigned_at`` rule above rather than silently pinging.

Executor contract (:class:`CanonicalExecutor`):

- ``fetch_blocked`` is bookkeeping: no comment is posted (the
  ledger suppresses repeats; Lead reads metrics), so a broken
  fetch cannot spam Issue #259.
- Every other action is posted once as a canonical Lead comment
  on Issue #259 carrying the stable ``action_key`` marker.  Before
  posting, the executor scans the fresh comment tail for that
  marker: a crash after posting but before the caller persisted
  the ledger therefore retries into a no-op post (marker found),
  never a duplicate comment and never a lost action.  An optional
  ``bell(action)`` callable (canonical bell path in the Lead
  runtime) runs after the comment; if it raises, the caller does
  not persist the key and the retry re-runs the bell while the
  marker suppresses a second comment.
- A create-comment response only counts as posted when it carries
  a verifiable comment id (F3): a dict with ``id`` a positive
  ``int`` (bool excluded), or the documented nested shapes
  ``{"comment": {"id": ...}}`` / ``{"data": {"id": ...}}`` with
  the same id rule.  ``[]``/``{}``/missing id/wrong-type id raise
  :class:`AdapterError` before anything is recorded as posted and
  before the bell, so the caller does not persist the action key
  into the ledger and a retry with a valid response posts exactly
  once.  Marker dedupe itself only reads dict comments with a
  string ``body``; malformed tail entries are ignored there (the
  fetcher already fails such a pass closed) instead of crashing.
- The CLI boundary stays emit-only by default (see
  ``reconcile_caller``): it prints actions and persists only the
  monotonic STATUS seq; ``--confirm-executed <key>`` records keys
  after external execution, and ``--execute`` runs one inline
  execute-then-persist pass via ``run_once``.  ``--dry-run``
  persists nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from reconcile_caller import (CallerError, build_snapshot, load_state,
                              run_once, save_state)
from reconcile_loop import parse_status_lines, reconcile

OWNER = "haohuynh463"
REPO = "elementals-fighting-prototype"
STATUS_ISSUE = 15
WORK_ISSUE = 259
COMPOSIO_CLIENT = os.path.expanduser(
    "~/workspace/custom-connectors/custom.composio/bin/client.py")
MARKER = "reconcile-action-key:"


class AdapterError(RuntimeError):
    """Transport/executor failure; the pass fails closed."""


class ComposioTransport:
    """One Composio MCP tool call per invocation (Lead channel).

    Refuses unsuccessful and truncated-preview responses: deciding
    or deduping on partial data is exactly the failure mode the
    reconcile loop exists to prevent.
    """

    def __init__(self, client_path=COMPOSIO_CLIENT, runner=None):
        self.client_path = client_path
        self.runner = runner or subprocess.run
        self.requests = 0

    def __call__(self, tool_slug, arguments):
        self.requests += 1
        payload = {"tools": [{"tool_slug": tool_slug,
                              "arguments": arguments}],
                   "sync_response_to_workbench": False}
        tmp = None
        try:
            import tempfile
            with tempfile.NamedTemporaryFile(
                    "w", suffix=".json", delete=False) as fh:
                json.dump(payload, fh)
                tmp = fh.name
            out = self.runner(
                [sys.executable, self.client_path, "call-tool",
                 "--name", "COMPOSIO_MULTI_EXECUTE_TOOL",
                 "--arguments-file", tmp],
                capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as exc:
            raise AdapterError("%s transport failed: %s"
                               % (tool_slug, exc))
        finally:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        if out.returncode != 0:
            raise AdapterError("%s client exit %s: %s"
                               % (tool_slug, out.returncode,
                                  (out.stderr or "")[:300]))
        try:
            inner = json.loads(json.loads(out.stdout)["content"][0]["text"])
            response = inner["data"]["results"][0]["response"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise AdapterError("%s malformed response: %s"
                               % (tool_slug, exc))
        if not response.get("successful"):
            raise AdapterError("%s failed: %s"
                               % (tool_slug, response.get("error")))
        if response.get("data") is None:
            raise AdapterError(
                "%s returned truncated data_preview; refusing "
                "partial data" % tool_slug)
        return response["data"]


def _items(data, *keys):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in keys:
            if isinstance(data.get(key), list):
                return data[key]
    raise AdapterError("unexpected list payload: %r" % (type(data),))


def _assign_times(comments):
    """event_id -> Lead ASSIGN comment created_at (tail window)."""
    times = {}
    for comment in comments:
        if not isinstance(comment, dict):
            continue
        body = comment.get("body")
        if not isinstance(body, str) or "ASSIGN" not in body:
            continue
        match = re.search(r"event_id[:` ]+\s*`?([A-Za-z0-9._-]+)", body)
        if match and isinstance(comment.get("created_at"), str) \
                and comment["created_at"]:
            times.setdefault(match.group(1), comment["created_at"])
    return times


def assignments_from_status(status_body, comments, registry=None):
    """Desired assignments from STATUS role lines.

    Returns ``(assignments, errors)``; an assigned role line that
    cannot be mapped completely (missing fields or no trustworthy
    ``assigned_at``) is an error, never a guessed record.
    """
    if registry is None:
        registry = {}
    if not isinstance(registry, dict):
        return [], ["registry-not-object:%s" % type(registry).__name__]
    if not isinstance(comments, (list, tuple)):
        return [], ["comments-not-list:%s" % type(comments).__name__]
    assign_times = _assign_times(comments)
    assignments, errors = [], []
    for role, fields in sorted(parse_status_lines(status_body).items()):
        if fields.get("state") not in ("assigned", "working"):
            continue
        event_id = fields.get("event_id")
        if not event_id:
            errors.append("assignment-missing-event_id:%s" % role)
            continue
        raw_record = registry.get(event_id)
        if raw_record is None:
            raw_record = {}
        if not isinstance(raw_record, dict):
            errors.append("assignment-registry-malformed:%s:%s"
                          % (event_id, type(raw_record).__name__))
            continue
        record = dict(raw_record)
        bad_fields = [f for f in ("event_id", "role", "work_key",
                                  "assigned_at", "checkpoint",
                                  "deadline")
                      if f in record and record[f] is not None
                      and not isinstance(record[f], str)]
        if bad_fields:
            errors.append("assignment-registry-field-malformed:%s:%s"
                          % (event_id, ",".join(bad_fields)))
            continue
        if "fence" in record and (
                isinstance(record["fence"], bool)
                or not isinstance(record["fence"], int)
                or record["fence"] < 1):
            errors.append("assignment-registry-field-malformed:%s:fence"
                          % event_id)
            continue
        record.setdefault("event_id", event_id)
        record.setdefault("role", role)
        for field in ("work_key", "checkpoint", "deadline"):
            if fields.get(field):
                record.setdefault(field, fields[field])
        if "fence" not in record:
            fence = fields.get("fence", "1")
            record["fence"] = int(fence) if str(fence).isdigit() else fence
        if not record.get("assigned_at"):
            record["assigned_at"] = assign_times.get(event_id)
        missing = [f for f in ("event_id", "role", "work_key",
                               "assigned_at", "checkpoint", "deadline")
                   if not record.get(f)]
        if missing:
            errors.append("assignment-incomplete:%s:%s"
                          % (event_id, ",".join(missing)))
            continue
        assignments.append(record)
    return assignments, errors


def _ci_state(check_runs):
    if not isinstance(check_runs, (list, tuple)):
        raise AdapterError("check-runs payload malformed: %s"
                           % type(check_runs).__name__)
    if not check_runs:
        return "pending"
    states = []
    for run in check_runs:
        if not isinstance(run, dict):
            raise AdapterError("check-run record malformed: %s"
                               % type(run).__name__)
        for field in ("status", "conclusion"):
            if run.get(field) is not None and not isinstance(
                    run.get(field), str):
                raise AdapterError(
                    "check-run %s malformed: %s"
                    % (field, type(run.get(field)).__name__))
        if run.get("status") != "completed":
            states.append("pending")
        elif run.get("conclusion") == "success":
            states.append("success")
        else:
            states.append("failure")
    if "failure" in states:
        return "failure"
    if "pending" in states:
        return "pending"
    return "success"


class GitHubFetcher:
    """Fresh STATUS/comments/registry/PR-CI fetch, fail-closed."""

    def __init__(self, transport, registry=None, comments_window=100,
                 page_size=5, owner=OWNER, repo=REPO):
        self.transport = transport
        self.registry = registry or {}
        self.comments_window = comments_window
        self.page_size = page_size
        self.owner = owner
        self.repo = repo

    def _call(self, slug, **arguments):
        arguments.setdefault("owner", self.owner)
        arguments.setdefault("repo", self.repo)
        return self.transport(slug, arguments)

    def _tail_comments(self, total):
        want = min(total, self.comments_window)
        if want <= 0:
            return []
        last_page = -(-total // self.page_size)
        comments = []
        page = last_page
        while len(comments) < want and page >= 1:
            data = self._call("GITHUB_LIST_ISSUE_COMMENTS",
                              issue_number=WORK_ISSUE,
                              per_page=self.page_size, page=page)
            batch = _items(data, "comments", "items")
            if not batch:
                raise AdapterError(
                    "comments page %s empty before tail complete" % page)
            comments = list(batch) + comments
            page -= 1
        comments = comments[-want:]
        if len(comments) != want:
            raise AdapterError("comments tail incomplete/malformed")
        for comment in comments:
            if not isinstance(comment, dict):
                raise AdapterError(
                    "comment record malformed: %s"
                    % type(comment).__name__)
            cid = comment.get("id")
            if isinstance(cid, bool) or not isinstance(cid, int):
                raise AdapterError(
                    "comment id malformed: %s" % type(cid).__name__)
            if not isinstance(comment.get("body"), str):
                raise AdapterError(
                    "comment body malformed: id=%s type=%s"
                    % (cid, type(comment.get("body")).__name__))
            created = comment.get("created_at")
            if created is not None and not isinstance(created, str):
                raise AdapterError(
                    "comment created_at malformed: id=%s type=%s"
                    % (cid, type(created).__name__))
        return comments

    def _prs(self, event_ids):
        prs, page = [], 1
        while True:
            data = self._call("GITHUB_LIST_PULL_REQUESTS", state="open",
                              per_page=self.page_size, page=page,
                              sort="created", direction="desc")
            batch = _items(data, "pull_requests", "items")
            prs.extend(batch)
            if len(batch) < self.page_size:
                break
            page += 1
            if page > 20:
                raise AdapterError("open PR pagination unbounded")
        records = []
        for pr in prs:
            if not isinstance(pr, dict):
                raise AdapterError("PR record malformed: %s"
                                   % type(pr).__name__)
            for field in ("title", "body"):
                if pr.get(field) is not None and not isinstance(
                        pr.get(field), str):
                    raise AdapterError(
                        "PR %s %s malformed: %s"
                        % (pr.get("number"), field,
                           type(pr.get(field)).__name__))
            head = pr.get("head")
            if not isinstance(head, dict):
                raise AdapterError(
                    "PR %s head malformed: %s"
                    % (pr.get("number"), type(head).__name__))
            head_sha = head.get("sha")
            if not isinstance(head_sha, str) or not head_sha:
                raise AdapterError(
                    "PR %s head sha malformed: %s"
                    % (pr.get("number"), type(head_sha).__name__))
            number = pr.get("number")
            if isinstance(number, bool) or not isinstance(number, int):
                raise AdapterError(
                    "PR number malformed: %s" % type(number).__name__)
            text = "%s\n%s" % (pr.get("title") or "", pr.get("body") or "")
            matched = [e for e in event_ids if e in text]
            if not matched:
                continue
            data = self._call("GITHUB_LIST_CHECK_RUNS_FOR_A_REF",
                              ref=head_sha, per_page=30, page=1)
            runs = _items(data, "check_runs", "items")
            for event_id in matched:
                records.append({"event_id": event_id,
                                "number": pr.get("number"),
                                "ci": _ci_state(runs)})
        return records

    def __call__(self):
        errors = []
        status_body, comments, assignments, prs = "", [], [], []
        try:
            status = self._call("GITHUB_GET_AN_ISSUE",
                                issue_number=STATUS_ISSUE)
            status_body = status.get("body") if isinstance(status, dict) else None
            if not isinstance(status_body, str):
                raise AdapterError("STATUS body missing/not string")
            work = self._call("GITHUB_GET_AN_ISSUE",
                              issue_number=WORK_ISSUE)
            total = work.get("comments") if isinstance(work, dict) else None
            if not isinstance(total, int) or total < 0:
                raise AdapterError("work issue comment count invalid")
            comments = self._tail_comments(total)
            assignments, map_errors = assignments_from_status(
                status_body, comments, self.registry)
            errors.extend(map_errors)
            prs = self._prs([a["event_id"] for a in assignments])
        except AdapterError as exc:
            errors.append(str(exc))
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            # Malformed transport payloads fail closed with evidence;
            # they never escape run_once/fetcher as a traceback.
            errors.append("fetch-malformed:%s:%s"
                          % (type(exc).__name__, exc))
        return {
            "status_body": status_body,
            "comments": comments,
            "assignments": assignments,
            "prs": prs,
            "fetch": {"ok": not errors, "partial": bool(errors),
                      "errors": errors},
        }


def render_action_comment(action):
    return (
        "[Lead] RECONCILE %s — Issue #%d\n\n"
        "%s %s\n"
        "event_id: %s\nrole: %s\nwork_key: %s\nfence: %s\n"
        "reason: %s\ncheckpoint: %s\ndeadline: %s\n\n"
        "Action idempotent theo action_key trên; worker CLAIM/"
        "HEARTBEAT/DONE/BLOCKED qua agent_bell canonical trên "
        "Issue này. Không tự merge/verdict, không merge PR #200, "
        "official_percent null/NOT_PUBLISHABLE."
        % (action["kind"], WORK_ISSUE, MARKER, action["key"],
           action["event_id"], action["role"], action["work_key"],
           action.get("fence", 1), action.get("reason", ""),
           action.get("checkpoint"), action.get("deadline")))


class CanonicalExecutor:
    """Post each action once (marker dedupe) + optional bell."""

    def __init__(self, transport, comments=(), bell=None,
                 owner=OWNER, repo=REPO):
        self.transport = transport
        if comments is None:
            comments = ()
        self.comments = (list(comments)
                         if isinstance(comments, (list, tuple))
                         else comments)
        self.bell = bell
        self.owner = owner
        self.repo = repo
        self.posted = []

    def _already_posted(self, key):
        needle = "%s %s" % (MARKER, key)
        return any(isinstance(c, dict)
                   and isinstance(c.get("body"), str)
                   and needle in c["body"]
                   for c in self.comments)

    @staticmethod
    def _verifiable_comment_id(data):
        """Comment id from a create-comment response, or None.

        Accepted shapes (documented contract): ``{"id": int}``,
        ``{"comment": {"id": int}}``, ``{"data": {"id": int}}``;
        the id must be a positive int (bool excluded).  Anything
        else -- list, empty dict, missing/wrong-type id -- is not
        evidence that a comment was created.
        """
        candidates = [data]
        if isinstance(data, dict):
            for key in ("comment", "data"):
                if isinstance(data.get(key), dict):
                    candidates.append(data[key])
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            cid = candidate.get("id")
            if (isinstance(cid, int) and not isinstance(cid, bool)
                    and cid > 0):
                return cid
        return None

    def __call__(self, action):
        if action["kind"] == "fetch_blocked":
            return {"skipped": "fetch_blocked-bookkeeping",
                    "key": action["key"]}
        if not isinstance(self.comments, list):
            raise AdapterError(
                "executor comments malformed: %s"
                % type(self.comments).__name__)
        if not self._already_posted(action["key"]):
            body = render_action_comment(action)
            data = self.transport(
                "GITHUB_CREATE_AN_ISSUE_COMMENT",
                {"owner": self.owner, "repo": self.repo,
                 "issue_number": WORK_ISSUE, "body": body})
            comment_id = self._verifiable_comment_id(data)
            if comment_id is None:
                raise AdapterError(
                    "create-comment response has no verifiable "
                    "comment id: %s; not posted, key not persisted, "
                    "retryable" % type(data).__name__)
            self.comments.append({"id": comment_id, "body": body})
            self.posted.append(action["key"])
        if self.bell is not None:
            self.bell(action)
        return {"key": action["key"], "posted": action["key"] in self.posted}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", required=True)
    parser.add_argument("--registry",
                        help="JSON file: event_id -> assignment record")
    parser.add_argument("--comments-window", type=int, default=100)
    parser.add_argument("--dry-run", action="store_true",
                        help="emit-only, persist nothing")
    parser.add_argument("--execute", action="store_true",
                        help="inline execute-then-persist pass")
    parser.add_argument("--confirm-executed", action="append",
                        default=[], metavar="KEY")
    args = parser.parse_args(argv)
    registry = {}
    if args.registry:
        try:
            with open(args.registry, "r", encoding="utf-8") as fh:
                registry = json.load(fh)
            if not isinstance(registry, dict):
                raise ValueError("registry must be an object")
        except (OSError, ValueError) as exc:
            print(json.dumps({"actions": [], "error": str(exc)}))
            return 2
    if args.confirm_executed:
        try:
            state = load_state(args.ledger)
        except CallerError as exc:
            print(json.dumps({"actions": [], "error": str(exc)}))
            return 2
        save_state(args.ledger,
                   set(state["ledger"]) | set(args.confirm_executed),
                   state["last_status_seq"])
        print(json.dumps({"confirmed": sorted(args.confirm_executed),
                          "status_seq": state["last_status_seq"]},
                         sort_keys=True))
        return 0
    transport = ComposioTransport()
    fetcher = GitHubFetcher(transport, registry=registry,
                            comments_window=args.comments_window)
    if args.execute:
        # Executor dedupes on the same fresh tail the fetcher read.
        holder = {}

        def fetch_and_hold():
            fetched = fetcher()
            holder["comments"] = fetched["comments"]
            return fetched

        def execute(action):
            executor = CanonicalExecutor(
                transport, comments=holder.get("comments", ()))
            return executor(action)

        try:
            result = run_once(fetch_and_hold, execute, args.ledger)
        except (CallerError, AdapterError) as exc:
            print(json.dumps({"actions": [], "error": str(exc)}))
            return 2
        print(json.dumps({"actions": result["actions"],
                          "executed": result["executed"],
                          "metrics": result["metrics"],
                          "status_seq": result["status_seq"]},
                         sort_keys=True))
        return 0
    # Emit-only boundary (default): no executor has run, so emitted
    # keys never enter the ledger; only the monotonic seq persists.
    from datetime import datetime, timezone
    try:
        state = load_state(args.ledger)
    except CallerError as exc:
        print(json.dumps({"actions": [], "error": str(exc)}))
        return 2
    fetched = fetcher()
    snapshot, seq = build_snapshot(
        fetched, datetime.now(timezone.utc).isoformat(),
        state["last_status_seq"])
    result = reconcile(snapshot, state["ledger"])
    if not args.dry_run:
        save_state(args.ledger, set(state["ledger"]), seq)
    print(json.dumps({"actions": result["actions"],
                      "metrics": result["metrics"],
                      "emit_only": True, "status_seq": seq},
                     sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
