#!/usr/bin/env python3
"""Watchdog production wiring for coordinator takeover (Issue #141).

PR #214 merged ``coordinator_takeover.py`` as the enforcement core, but
nothing in the running path called it: a merged module nobody invokes
does not stop a dead CLAIM from hanging silently. This module is the
production entrypoint the 60-second Lead watchdog hook calls next to
``watchdog.py``:

    python3 tools/lead_automation/watchdog_takeover.py tick \
        --state <deployed-state.json> --events <events.json> \
        --now <epoch> --status-updated-at <epoch>

Contract:

* Ingest is idempotent. Every input record carries a ``trace_id``;
  a record whose ``trace_id`` was already processed (duplicate
  CLAIM/PR/trace delivery) is suppressed and counted, never acted on
  twice. Coordinator-level duplicate suppression still applies below.
* Empty heartbeats are rejected at the source
  (``reject_empty_heartbeat``) and do not reset any ladder: a
  heartbeat record must carry a non-empty ``progress`` or ``next_step``
  field to count as a sign of life.
* ``run_ended`` records (run finished with no DONE/BLOCKED/HANDOFF)
  are forwarded to the coordinator, which emits one incident plus
  fence+1 takeover on the tick -- never silence, never a repeat
  incident for the same dead run.
* A stale STATUS snapshot only reconciles: the tick emits
  ``reconcile_stale_status``, expectations are kept, terminal (DONE)
  events are never deleted or re-registered, and ping/takeover wait
  for a fresh snapshot.
* Emitted actions are deduplicated by a persisted key
  (event/action/fence/ping_count), so re-running the same tick after
  a hook retry does not double-ping or double-escalate.
* State is persisted atomically (temp file + replace) after every
  tick, including fences, so a watchdog restart does not resurrect a
  taken-over run.

Deployed sync (``sync`` subcommand) is exact-bytes: a checksum
manifest lists repo_path/local_name/sha256; dry-run is the default and
writes nothing; ``--apply`` verifies every source hash before writing
anything, backs up replaced files, atomically replaces, re-verifies,
and rolls back from the backups on any failure. A source whose bytes
do not match the manifest blocks the whole sync -- partial sync is
never reported as production.

Trace-ingest (Issue #141, event
gameplay-trace-ingest-pr-comments-duplicate-fence-20261225-1853):
CLAIM/HEARTBEAT/DONE/BLOCKED/verdict traces are ingested from BOTH
Issue comments and PR comments (``ingest_comment``), keyed by
event_id/work_key/head/comment_id/trace_id and idempotent across
sources and repeated polls. The first CLAIM (earliest ``at``) wins;
a later duplicate CLAIM, and any DONE/verdict from the losing run or
after an official verdict, is classified ``duplicate_non_official``,
counted in ``duplicate_attempts``/``duplicate_sources``, and never
completes an expectation or opens a merge path. A verdict whose head
or work_key is missing or does not match the assignment's expected
head/work_key is rejected fail-closed
(``reject_wrong_head``/``reject_wrong_event``). False-ping guard:
when the PR comment source was not read for a tick
(``pr_source_read=False``), the tick emits ``unknown_degraded`` and
runs no ping/escalate/takeover ladder -- unread PR traces must never
be reported as worker silence.

Takeover/duplicate fence (Issue #259, event
gameplay-fault-injection-takeover-duplicate-20261226-2137): the
duplicate-fence winner slots are only claimed by traces carrying the
coordinator's current fence (and, for CLAIM/DONE, the assignment
owner). A stale/future-fence or wrong-owner CLAIM/DONE arriving after
a takeover is rejected at the source and never poisons the winner
slot, so the replacement run's CLAIM/DONE still wins; a verdict whose
fence is stale, future, or missing after a takeover (missing counts
as the legacy fence 1) is likewise rejected and never becomes
``verdict_official``. Malformed records (non-integer fence, non-finite
or boolean ``at``, unhashable/wrong-typed ids) are rejected
fail-closed as ``reject_malformed_record`` instead of crashing ingest.

Stale-hook gate (Issue #259, PR #261): when the tick is given a
hook/watchdog snapshot (``stale_hook_snapshot`` / CLI
``--stale-hook-snapshot``), ``tools/agents/stale_hook_audit`` classifies
it before any ingest or ladder step. Anything but ``fresh`` (stale
payload age/seq lag/main mismatch, or an invalid snapshot) blocks the
whole tick fail-closed with a single ``stale_hook_gate_blocked``
action and zero writes: no ingest, no state save, no ping/escalate/
takeover, and the emitted-action dedupe set is untouched, so a later
fresh tick can still ping exactly once. A snapshot that cannot even
be parsed/loaded is invalid, never silently skipped.

This module posts no comments and wakes no worker by itself; it emits
the action records the hook/Lead acts on (ping/escalate/takeover).
"""

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from coordinator_takeover import Coordinator  # noqa: E402
from fault_injection import Deadlines  # noqa: E402

STATE_VERSION = 1
RECORD_KINDS = ("assign", "ack", "claim", "heartbeat", "checkpoint",
                "done", "blocked", "handoff", "run_ended", "verdict")
COMMENT_SOURCES = ("issue", "pr")
ACT_DUPLICATE_NON_OFFICIAL = "duplicate_non_official"
ACT_VERDICT_OFFICIAL = "verdict_official"
ACT_UNKNOWN_DEGRADED = "unknown_degraded"
ACT_STALE_HOOK_BLOCKED = "stale_hook_gate_blocked"
ACT_MALFORMED_TICK_BLOCKED = "malformed_tick_input_blocked"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


_EVENT_ID_RE = re.compile(r"event_id:\s*`?([A-Za-z0-9][A-Za-z0-9._:-]*)`?")
_WORK_KEY_RE = re.compile(r"work_key:\s*`?([^`\s]+)`?")
_HEAD_RE = re.compile(
    r"(?:exact-head|head[:=]?\s*)`?([0-9a-f]{7,40})`?")
_ROLE_RE = re.compile(r"^\[([^\]]+)\]")
_ASSIGN_OWNER_RE = re.compile(
    r"ASSIGN\s+(Dev-[A-Za-z-]+|QA|Character/Content)")
_FENCE_RE = re.compile(r"fence[:=]?\s*(\d+)")


def _comment_epoch(value) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value:
        try:
            from datetime import datetime
            return datetime.fromisoformat(
                value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def parse_comment_trace(comment: dict, source: str) -> dict | None:
    """Parse one Issue/PR comment into an ingest record, or None.

    Kind is read from the first line marker (CLAIM/HEARTBEAT/DONE/
    BLOCKED/ACK/PASS/FAIL/ASSIGN); event_id/work_key/head/fence are
    read from the body. A comment without an event_id or a known
    marker is not a trace and returns None (never guessed).
    """
    if source not in COMMENT_SOURCES or not isinstance(comment, dict):
        return None
    body = str(comment.get("body") or "")
    comment_id = comment.get("id")
    at = _comment_epoch(comment.get("created_at", comment.get("at")))
    event_match = _EVENT_ID_RE.search(body)
    if not body or comment_id is None or at is None or not event_match:
        return None
    first = body.splitlines()[0] if body.splitlines() else ""
    role_match = _ROLE_RE.match(first.strip())
    owner = role_match.group(1) if role_match else None
    kind = None
    result = None
    for marker, mapped in (("CLAIM", "claim"), ("HEARTBEAT", "heartbeat"),
                           ("DONE", "done"), ("BLOCKED", "blocked"),
                           ("ACK", "ack")):
        if marker in first:
            kind = mapped
            break
    if kind is None and ("PASS" in first or "FAIL" in first):
        kind = "verdict"
        result = "pass" if "PASS" in first else "fail"
    if kind is None and "ASSIGN" in first:
        kind = "assign"
        owner_match = _ASSIGN_OWNER_RE.search(first)
        owner = owner_match.group(1) if owner_match else owner
    if kind is None:
        return None
    record = {"trace_id": f"comment:{comment_id}",
              "comment_id": comment_id, "source": source,
              "event_id": event_match.group(1), "kind": kind,
              "at": at, "owner": owner,
              "fence": int(_FENCE_RE.search(body).group(1))
              if _FENCE_RE.search(body) else 1}
    work_key = _WORK_KEY_RE.search(body)
    if work_key:
        record["work_key"] = work_key.group(1)
    head = _HEAD_RE.search(body)
    if head:
        record["head"] = head.group(1)
    if result:
        record["result"] = result
    if kind == "heartbeat":
        # A posted HEARTBEAT comment is a sign of life by construction;
        # keep the empty-heartbeat guard for structured records only.
        record["progress"] = first
    return record


def _stale_hook_classify(snapshot) -> dict:
    """Classify a stale-hook snapshot; any failure is invalid.

    The validator lives in ``tools/agents/stale_hook_audit`` relative
    to the repo root. Import is lazy so a deployed copy without the
    snapshot argument keeps working; with a snapshot, a missing or
    broken validator fails closed instead of skipping the gate.
    """
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        audit_dir = os.path.normpath(os.path.join(
            here, "..", "agents", "stale_hook_audit"))
        if audit_dir not in sys.path:
            sys.path.insert(0, audit_dir)
        from validate_stale_hook_audit import classify
        result = classify(snapshot)
    except Exception as exc:  # gate unavailable == invalid, zero-write
        return {"classification": "invalid",
                "errors": ["gate_unavailable", type(exc).__name__],
                "writes": 0}
    if (not isinstance(result, dict)
            or result.get("classification") not in ("fresh", "stale",
                                                    "invalid")):
        return {"classification": "invalid",
                "errors": ["gate_result"], "writes": 0}
    return result


def _stale_hook_blocked_action(now, result) -> dict:
    return {"action": ACT_STALE_HOOK_BLOCKED, "event_id": None,
            "owner": None, "fence": None, "new_fence": None,
            "at": float(now), "ping_count": 0,
            "classification": result["classification"],
            "errors": list(result.get("errors", [])),
            "reason": "stale_hook_gate_not_fresh_zero_write",
            "writes": 0}


def validate_tick_inputs(records, issue_comments=None,
                         pr_comments=None, sources_read=None):
    """Strict shape check for tick inputs (QA FAIL PR #271, #259).

    Returns a list of error strings (empty = valid). ``records`` and
    the comment lists must be lists of dicts; ``sources_read`` must
    be a list of exact ``"issue"``/``"pr"`` tokens. A bare string
    such as ``"xprx"``/``"pr"`` is malformed, never substring-matched
    into "PR source read" -- that bypass manufactured a silence ping
    from an unread PR source.
    """
    errors = []
    if not isinstance(records, list):
        errors.append("records_not_list")
    elif any(not isinstance(item, dict) for item in records):
        errors.append("records_element_not_object")
    for name, comments in (("issue_comments", issue_comments),
                           ("pr_comments", pr_comments)):
        if comments is None:
            continue
        if not isinstance(comments, list):
            errors.append(f"{name}_not_list")
        elif any(not isinstance(item, dict) for item in comments):
            errors.append(f"{name}_element_not_object")
    if sources_read is not None:
        if not isinstance(sources_read, list):
            errors.append("sources_read_not_list")
        elif any(not isinstance(item, str)
                 or item not in COMMENT_SOURCES
                 for item in sources_read):
            errors.append("sources_read_invalid_token")
    return errors


def _malformed_tick_blocked_action(now, errors) -> dict:
    return {"action": ACT_MALFORMED_TICK_BLOCKED, "event_id": None,
            "owner": None, "fence": None, "new_fence": None,
            "at": float(now), "ping_count": 0,
            "classification": "invalid", "errors": list(errors),
            "reason": "malformed_tick_input_zero_write",
            "writes": 0}


class WatchdogTakeover:
    """Stateful production adapter around ``Coordinator``."""

    def __init__(self, deadlines: Deadlines = Deadlines()):
        self.deadlines = deadlines
        self.coordinator = Coordinator(deadlines=deadlines)
        self.processed_trace_ids: set = set()
        self.processed_comment_ids: set = set()
        self.emitted_action_keys: set = set()
        # event_id -> claim/done/verdict winner + duplicate evidence.
        self.trace_events: dict = {}
        self.counters = {
            "duplicate_records_suppressed": 0,
            "empty_heartbeats_rejected": 0,
            "records_rejected": 0,
            "duplicate_non_official": 0,
            "wrong_head_rejected": 0,
        }

    # -- persistence ----------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "version": STATE_VERSION,
            "coordinator": self.coordinator.to_dict(),
            "processed_trace_ids": sorted(self.processed_trace_ids),
            "processed_comment_ids": sorted(
                self.processed_comment_ids, key=str),
            "trace_events": self.trace_events,
            "emitted_action_keys": sorted(self.emitted_action_keys),
            "counters": dict(self.counters),
        }

    @classmethod
    def from_dict(cls, data: dict,
                  deadlines: Deadlines = Deadlines()) -> "WatchdogTakeover":
        if data.get("version") != STATE_VERSION:
            raise ValueError(
                f"unsupported watchdog takeover state version "
                f"{data.get('version')!r}")
        adapter = cls(deadlines=deadlines)
        adapter.coordinator = Coordinator.from_dict(
            data["coordinator"], deadlines=deadlines)
        adapter.processed_trace_ids = set(data["processed_trace_ids"])
        adapter.processed_comment_ids = set(
            data.get("processed_comment_ids", []))
        adapter.trace_events = data.get("trace_events", {})
        adapter.emitted_action_keys = set(data["emitted_action_keys"])
        adapter.counters.update(data.get("counters", {}))
        return adapter

    def save(self, path: str) -> None:
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self.to_dict(), handle, sort_keys=True)
                handle.write("\n")
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    @classmethod
    def load(cls, path: str,
             deadlines: Deadlines = Deadlines()) -> "WatchdogTakeover":
        if not os.path.exists(path):
            return cls(deadlines=deadlines)
        with open(path, encoding="utf-8") as handle:
            return cls.from_dict(json.load(handle), deadlines=deadlines)

    # -- ingest ---------------------------------------------------------
    # -- trace-ingest duplicate fence -----------------------------------
    def _trace_entry(self, event_id: str) -> dict:
        return self.trace_events.setdefault(event_id, {
            "claim_winner": None, "done_winner": None,
            "verdict_winner": None, "expectation_complete": False,
            "verdict_result": None, "duplicate_attempts": 0,
            "duplicate_sources": [], "sources_seen": [],
            "expected_head": None, "work_key": None})

    @staticmethod
    def _winner_of(record: dict) -> dict:
        return {"comment_id": record.get("comment_id"),
                "source": record.get("source"),
                "owner": record.get("owner"),
                "at": float(record["at"]),
                "head": record.get("head")}

    def _duplicate(self, entry: dict, record: dict, reason: str) -> dict:
        entry["duplicate_attempts"] += 1
        entry["duplicate_sources"].append(
            f"{record.get('source')}:{record.get('comment_id')}")
        self.counters["duplicate_non_official"] += 1
        return {"accepted": False, "action": ACT_DUPLICATE_NON_OFFICIAL,
                "event_id": record["event_id"], "kind": record["kind"],
                "source": record.get("source"),
                "comment_id": record.get("comment_id"),
                "duplicate_attempts": entry["duplicate_attempts"],
                "duplicate_sources": list(entry["duplicate_sources"]),
                "expectation_complete": entry["expectation_complete"],
                "reason": reason}

    def _fence_check(self, record: dict) -> dict | None:
        """Duplicate/verdict fence; returns a result to short-circuit
        ingest, or None to let the record through to the coordinator.

        Earliest ``at`` wins, so an out-of-order earlier CLAIM/verdict
        arriving late replaces the winner and the replaced trace is
        counted as the duplicate. Only comment-sourced claim/done and
        verdict records are fenced; structured records keep the
        existing coordinator duplicate suppression.
        """
        kind = record["kind"]
        entry = self._trace_entry(record["event_id"])
        source = record.get("source")
        if source and source not in entry["sources_seen"]:
            entry["sources_seen"].append(source)
        if kind == "assign":
            if record.get("head"):
                entry["expected_head"] = record["head"]
            if record.get("work_key"):
                entry["work_key"] = record["work_key"]
            return None
        if kind == "verdict":
            # Fence fail-closed: a verdict from a taken-over (stale
            # fence), not-yet-issued (future fence) or fence-less
            # (legacy fence 1) run must not become official after a
            # takeover moved the coordinator to a newer fence.
            tracked = self.coordinator.tracked.get(record["event_id"])
            if tracked is not None:
                fence = record.get("fence", 1)
                if fence != tracked.fence:
                    if fence < tracked.fence:
                        tracked.stale_fence_rejections += 1
                    self.counters["records_rejected"] += 1
                    return {"accepted": False,
                            "action": "reject_stale_fence"
                            if fence < tracked.fence
                            else "reject_unknown_fence",
                            "event_id": record["event_id"],
                            "kind": kind, "source": source,
                            "comment_id": record.get("comment_id"),
                            "fence": fence,
                            "current_fence": tracked.fence,
                            "expectation_complete":
                                entry["expectation_complete"],
                            "reason": "verdict_fence_missing"
                            if "fence" not in record
                            else "verdict_fence_stale"
                            if fence < tracked.fence
                            else "verdict_fence_future"}
            # Fail-closed (QA FAIL PR #219, comment 8066063684): when
            # the assignment carries an expected work_key/head, a
            # verdict missing that field is rejected exactly like a
            # mismatched one -- never verdict_official, never
            # expectation_complete, never a merge path.
            if entry["work_key"] and \
                    record.get("work_key") != entry["work_key"]:
                self.counters["records_rejected"] += 1
                return {"accepted": False,
                        "action": "reject_wrong_event",
                        "event_id": record["event_id"], "kind": kind,
                        "source": source,
                        "comment_id": record.get("comment_id"),
                        "expectation_complete":
                            entry["expectation_complete"],
                        "reason": "verdict_work_key_missing"
                        if not record.get("work_key")
                        else "verdict_work_key_mismatch"}
            expected = entry["expected_head"]
            head = record.get("head")
            if expected and (not head or not (
                    expected.startswith(head)
                    or head.startswith(expected))):
                self.counters["wrong_head_rejected"] += 1
                self.counters["records_rejected"] += 1
                return {"accepted": False,
                        "action": "reject_wrong_head",
                        "event_id": record["event_id"], "kind": kind,
                        "source": source,
                        "comment_id": record.get("comment_id"),
                        "expectation_complete":
                            entry["expectation_complete"],
                        "reason": "verdict_head_missing" if not head
                        else f"verdict_head_{head}_!=_{expected}"}
            winner = entry["verdict_winner"]
            if winner is not None and float(record["at"]) >= winner["at"]:
                return self._duplicate(
                    entry, record,
                    "verdict_after_official_winner_not_official")
            if winner is not None:
                entry["duplicate_attempts"] += 1
                entry["duplicate_sources"].append(
                    f"{winner.get('source')}:{winner.get('comment_id')}")
                self.counters["duplicate_non_official"] += 1
            entry["verdict_winner"] = self._winner_of(record)
            entry["verdict_result"] = record.get("result")
            entry["expectation_complete"] = record.get("result") == "pass"
            return {"accepted": True, "action": ACT_VERDICT_OFFICIAL,
                    "event_id": record["event_id"], "kind": kind,
                    "source": source,
                    "comment_id": record.get("comment_id"),
                    "duplicate_attempts": entry["duplicate_attempts"],
                    "duplicate_sources":
                        list(entry["duplicate_sources"]),
                    "expectation_complete":
                        entry["expectation_complete"],
                    "reason": "official_verdict_winner"}
        if kind in ("claim", "done") \
                and record.get("comment_id") is not None:
            # Only a trace carrying the current fence (and the
            # assignment owner) may claim the winner slot. Checking
            # here, before the slot is set, stops a stale/future-fence
            # or wrong-owner trace after a takeover from poisoning
            # the slot and turning the replacement run's legitimate
            # CLAIM/DONE into duplicate_non_official. An unknown event
            # likewise sets no winner; the coordinator rejects it.
            tracked = self.coordinator.tracked.get(record["event_id"])
            if tracked is None:
                return None
            fence = record.get("fence", 0)
            if fence != tracked.fence:
                if fence < tracked.fence:
                    tracked.stale_fence_rejections += 1
                self.counters["records_rejected"] += 1
                return {"accepted": False,
                        "action": "reject_stale_fence"
                        if fence < tracked.fence
                        else "reject_unknown_fence",
                        "event_id": record["event_id"], "kind": kind,
                        "source": source,
                        "comment_id": record.get("comment_id"),
                        "fence": fence,
                        "current_fence": tracked.fence,
                        "state": tracked.assignment.state,
                        "expectation_complete":
                            entry["expectation_complete"],
                        "reason":
                            "stale_fence_run_already_taken_over"
                            if fence < tracked.fence
                            else "fence_ahead_of_coordinator"}
            owner = record.get("owner")
            if owner is not None and owner != tracked.owner:
                self.counters["records_rejected"] += 1
                return {"accepted": False,
                        "action": "reject_owner_mismatch",
                        "event_id": record["event_id"], "kind": kind,
                        "source": source,
                        "comment_id": record.get("comment_id"),
                        "fence": fence,
                        "current_fence": tracked.fence,
                        "state": tracked.assignment.state,
                        "expectation_complete":
                            entry["expectation_complete"],
                        "reason":
                            f"owner {owner!r} != {tracked.owner!r}"}
            slot = "claim_winner" if kind == "claim" else "done_winner"
            winner = entry[slot]
            if winner is not None \
                    and winner["comment_id"] != record["comment_id"]:
                if float(record["at"]) < winner["at"]:
                    entry["duplicate_attempts"] += 1
                    entry["duplicate_sources"].append(
                        f"{winner.get('source')}:"
                        f"{winner.get('comment_id')}")
                    self.counters["duplicate_non_official"] += 1
                    entry[slot] = self._winner_of(record)
                    return None  # earlier trace wins, let it through
                return self._duplicate(
                    entry, record,
                    f"duplicate_{kind}_losing_run_not_official")
            entry[slot] = self._winner_of(record)
        return None

    def ingest_comment(self, comment: dict, source: str) -> dict:
        """Ingest one Issue/PR comment as a trace (idempotent)."""
        record = parse_comment_trace(comment, source)
        if record is None:
            self.counters["records_rejected"] += 1
            return {"accepted": False, "action": "reject_not_a_trace",
                    "source": source,
                    "comment_id": (comment or {}).get("id"),
                    "reason": "no_event_id_or_known_marker"}
        return self.ingest(record)

    def ingest(self, record: dict) -> dict:
        """Apply one production record; returns a result dict.

        Required fields: trace_id, event_id, kind, at (epoch seconds).
        ``assign`` also needs owner; worker traces need fence.
        """
        if not isinstance(record, dict):
            self.counters["records_rejected"] += 1
            return {"accepted": False, "action": "reject_malformed_record",
                    "event_id": None, "kind": None,
                    "reason": "record_not_a_dict"}
        trace_id = record.get("trace_id")
        event_id = record.get("event_id")
        kind = record.get("kind")
        at = record.get("at")
        # Fail-closed on malformed field types instead of crashing
        # ingest (unhashable ids, int(None/list/NaN/Inf) fence, ...)
        # or accepting a boolean/NaN/Inf timestamp that would poison
        # winner/ladder comparisons. A malformed record is not marked
        # processed, so a corrected re-delivery can still land.
        malformed = None
        if not isinstance(trace_id, (str, int)) \
                or isinstance(trace_id, bool) or not trace_id:
            malformed = "trace_id_missing_or_not_a_scalar"
        elif not isinstance(event_id, str) or not event_id:
            malformed = "event_id_missing_or_not_a_string"
        elif kind not in RECORD_KINDS:
            malformed = "kind_missing_or_unknown"
        elif isinstance(at, bool) \
                or not isinstance(at, (int, float)) \
                or (isinstance(at, int)
                    and abs(at) > sys.float_info.max) \
                or (isinstance(at, float)
                    and not math.isfinite(at)):
            # int timestamps compare exactly against the float range:
            # math.isfinite(huge_int) itself raises OverflowError
            # converting to float (QA FAIL PR #268, at=+-10**400).
            malformed = "at_missing_or_not_finite"
        elif "fence" in record and (
                isinstance(record["fence"], bool)
                or not isinstance(record["fence"], int)
                or record["fence"] < 0
                or (kind == "assign" and record["fence"] < 1)):
            malformed = "fence_not_a_non_negative_integer"
        elif record.get("comment_id") is not None and (
                isinstance(record["comment_id"], bool)
                or not isinstance(record["comment_id"], (str, int))):
            malformed = "comment_id_not_a_scalar"
        elif any(record.get(field) is not None
                 and not isinstance(record[field], str)
                 for field in ("owner", "source", "head", "work_key",
                               "result")):
            malformed = "owner/source/head/work_key/result_not_a_string"
        elif kind in ("claim", "done", "verdict") \
                and not record.get("owner"):
            # A worker trace without an owner must not claim the
            # winner slot: owner=None previously slipped past the
            # owner-mismatch check and poisoned the slot so the
            # legitimate owner's CLAIM was suppress_duplicate
            # (QA FAIL PR #268). Fail closed before any winner or
            # processed marking, so a corrected record can land.
            malformed = "owner_missing_for_worker_trace"
        if malformed is not None:
            self.counters["records_rejected"] += 1
            return {"accepted": False, "action": "reject_malformed_record",
                    "event_id": event_id
                    if isinstance(event_id, str) else None,
                    "kind": kind if isinstance(kind, str) else None,
                    "reason": malformed}
        comment_id = record.get("comment_id")
        if comment_id is not None \
                and comment_id in self.processed_comment_ids:
            self.counters["duplicate_records_suppressed"] += 1
            return {"accepted": False, "action": "suppress_duplicate",
                    "event_id": event_id, "kind": kind,
                    "source": record.get("source"),
                    "comment_id": comment_id,
                    "reason": "duplicate_comment_across_sources"}
        if trace_id in self.processed_trace_ids:
            self.counters["duplicate_records_suppressed"] += 1
            return {"accepted": False, "action": "suppress_duplicate",
                    "event_id": event_id, "kind": kind,
                    "reason": "duplicate_trace_id_suppressed"}
        # Mark processed before applying: a crash after this point must
        # not re-apply the same record on hook retry.
        self.processed_trace_ids.add(trace_id)
        if comment_id is not None:
            self.processed_comment_ids.add(comment_id)

        fenced = self._fence_check(record)
        if fenced is not None:
            return fenced

        if kind == "assign":
            owner = record.get("owner")
            if not owner:
                self.counters["records_rejected"] += 1
                return {"accepted": False,
                        "action": "reject_malformed_record",
                        "event_id": event_id, "kind": kind,
                        "reason": "assign_without_owner"}
            result = self.coordinator.register(
                event_id, owner, at=float(at),
                fence=int(record.get("fence", 1)))
        elif kind == "verdict":  # pragma: no cover - fence returns first
            return {"accepted": False, "action": "reject_malformed_record",
                    "event_id": event_id, "kind": kind,
                    "reason": "verdict_without_fence"}
        elif kind == "run_ended":
            result = self.coordinator.report_run_ended(
                event_id, fence=int(record.get("fence", 0)),
                blocked_internally=bool(record.get("blocked_internally")))
        else:
            if kind == "heartbeat" and not (
                    str(record.get("progress") or "").strip()
                    or str(record.get("next_step") or "").strip()):
                self.counters["empty_heartbeats_rejected"] += 1
                return {"accepted": False,
                        "action": "reject_empty_heartbeat",
                        "event_id": event_id, "kind": kind,
                        "reason": "heartbeat_without_progress_or_next_step"}
            result = self.coordinator.accept_trace(
                event_id, kind, float(at),
                fence=int(record.get("fence", 0)),
                owner=record.get("owner"))
        if not result.accepted and result.action != "suppress_duplicate":
            self.counters["records_rejected"] += 1
        return {"accepted": result.accepted, "action": result.action,
                "event_id": event_id, "kind": kind,
                "fence": result.fence,
                "current_fence": result.current_fence,
                "state": result.state, "reason": result.reason}

    # -- tick -----------------------------------------------------------
    def tick(self, now: float, *, status_updated_at: float | None = None,
             trace_lag_s: float = 0.0,
             pr_source_read: bool = True,
             stale_hook_snapshot=None) -> list:
        """One watchdog tick; returns newly emitted action dicts only.

        Stale STATUS (older than ``status_stale_s``) reconciles and
        blocks ping/takeover inside the coordinator; expectations and
        terminal events are preserved either way. False-ping guard:
        with ``pr_source_read=False`` no ladder runs at all -- a
        CLAIM/PASS may exist only on the PR (the PR #214 false-ping
        class), so the tick reports ``unknown_degraded`` per live
        event instead of asserting worker silence.

        Stale-hook gate: with ``stale_hook_snapshot`` given, a
        stale/invalid snapshot blocks the tick before any ladder
        step and mutates nothing (zero-write); only ``fresh``
        proceeds. Duplicate/superseded/fence handling below is
        unchanged once the gate passes.
        """
        if stale_hook_snapshot is not None:
            gate = _stale_hook_classify(stale_hook_snapshot)
            if gate["classification"] != "fresh":
                return [_stale_hook_blocked_action(now, gate)]
        if not pr_source_read:
            degraded = []
            for tracked in self.coordinator.tracked.values():
                a = tracked.assignment
                if a.state in ("done", "blocked", "handoff"):
                    continue
                entry = self.trace_events.get(tracked.event_id, {})
                if entry.get("expectation_complete"):
                    continue
                key = "|".join((tracked.event_id, ACT_UNKNOWN_DEGRADED,
                                str(tracked.fence), str(a.ping_count),
                                a.state))
                if key in self.emitted_action_keys:
                    continue
                self.emitted_action_keys.add(key)
                degraded.append({
                    "action": ACT_UNKNOWN_DEGRADED,
                    "event_id": tracked.event_id,
                    "owner": tracked.owner, "fence": tracked.fence,
                    "new_fence": None, "at": float(now),
                    "ping_count": a.ping_count,
                    "reason": "pr_comments_not_read_cannot_assert_silence",
                    "sources_seen": list(entry.get("sources_seen", [])),
                })
            return degraded
        status_age_s = 0.0
        if status_updated_at is not None:
            status_age_s = max(0.0, now - float(status_updated_at))
        actions = self.coordinator.tick(
            float(now), status_age_s=status_age_s,
            trace_lag_s=trace_lag_s)
        emitted = []
        for action in actions:
            entry = self.trace_events.get(action.event_id, {})
            if entry.get("expectation_complete"):
                continue  # official PASS verdict already closed it
            key = "|".join((action.event_id, action.action,
                            str(action.fence), str(action.ping_count),
                            str(action.new_fence)))
            if key in self.emitted_action_keys:
                continue
            self.emitted_action_keys.add(key)
            emitted.append({
                "action": action.action, "event_id": action.event_id,
                "owner": action.owner, "fence": action.fence,
                "new_fence": action.new_fence, "at": action.at,
                "ping_count": action.ping_count, "reason": action.reason,
                "status_age_s": status_age_s,
            })
        return emitted

    def run_tick(self, records, now: float, *,
                 status_updated_at: float | None = None,
                 sources_read=None, stale_hook_snapshot=None,
                 issue_comments=None, pr_comments=None) -> dict:
        # Validate first (QA FAIL PR #271): malformed records /
        # comments / sources_read fail closed zero-write -- no
        # ingest, no ladder, no crash, and a string sources_read
        # never substring-matches into "PR source read".
        errors = validate_tick_inputs(records, issue_comments,
                                      pr_comments, sources_read)
        if errors:
            return {"ingest": [],
                    "actions": [_malformed_tick_blocked_action(
                        now, errors)],
                    "counters": dict(self.counters),
                    "malformed_input": {"errors": errors},
                    "writes": 0}
        # Gate first: a stale/invalid hook snapshot must not ingest
        # records or advance any ladder (zero-write tick).
        gate = None
        if stale_hook_snapshot is not None:
            gate = _stale_hook_classify(stale_hook_snapshot)
            if gate["classification"] != "fresh":
                return {"ingest": [],
                        "actions": [_stale_hook_blocked_action(now, gate)],
                        "counters": dict(self.counters),
                        "stale_hook_gate": gate, "writes": 0}
        results = [self.ingest(record) for record in records]
        # Production wiring (Issue #259): the live tick ingests raw
        # Issue+PR comments through ingest_comment (idempotent across
        # sources), not only pre-structured records. When comment
        # sources are supplied, sources_read derives from which lists
        # were actually read, so an unread PR source yields
        # unknown_degraded instead of a false silence ping.
        for comments, source in ((issue_comments, "issue"),
                                 (pr_comments, "pr")):
            for comment in comments or []:
                results.append(self.ingest_comment(comment, source))
        if sources_read is None and (issue_comments is not None
                                     or pr_comments is not None):
            sources_read = [name for name, comments in
                            (("issue", issue_comments),
                             ("pr", pr_comments))
                            if comments is not None]
        pr_read = sources_read is None or "pr" in sources_read
        actions = self.tick(now, status_updated_at=status_updated_at,
                            pr_source_read=pr_read)
        report = {"ingest": results, "actions": actions,
                  "counters": dict(self.counters)}
        if gate is not None:
            report["stale_hook_gate"] = gate
        return report


# -- deployed sync ------------------------------------------------------

class SyncBlocked(Exception):
    """Sync cannot be proven exact; caller must report BLOCKED."""


def sync_deployed(manifest: dict, source_dir: str, deployed_dir: str,
                  *, apply: bool = False, now: float | None = None) -> dict:
    """Exact-bytes sync of deployed copies against a checksum manifest.

    Dry-run (default) writes nothing. Apply verifies all source
    hashes first, backs up, atomically replaces, re-verifies, and
    rolls back on failure.
    """
    stamp = time.strftime("%Y%m%d%H%M%S",
                          time.gmtime(now if now is not None else time.time()))
    plan = []
    for entry in manifest["files"]:
        repo_path = entry["repo_path"]
        local_name = entry["local_name"]
        expected = entry["sha256"]
        source_path = os.path.join(source_dir, repo_path)
        deployed_path = os.path.join(deployed_dir, local_name)
        if not os.path.exists(source_path):
            raise SyncBlocked(f"source_missing:{repo_path}")
        with open(source_path, "rb") as handle:
            source_bytes = handle.read()
        source_sha = sha256_hex(source_bytes)
        if source_sha != expected:
            raise SyncBlocked(
                f"source_hash_mismatch:{repo_path}:{source_sha}!={expected}")
        before_sha = None
        if os.path.exists(deployed_path):
            with open(deployed_path, "rb") as handle:
                before_sha = sha256_hex(handle.read())
        plan.append({
            "repo_path": repo_path, "local_name": local_name,
            "expected_sha256": expected, "source_sha256": source_sha,
            "deployed_before_sha256": before_sha,
            "action": "skip" if before_sha == expected else "copy",
            "_source_bytes": source_bytes,
            "_deployed_path": deployed_path,
        })
    report = {"mode": "apply" if apply else "dry_run",
              "version": manifest.get("version"),
              "files": [{k: v for k, v in item.items()
                         if not k.startswith("_")} for item in plan],
              "rollback": "backups .bak-<UTC stamp> next to each file; "
                          "restore by copying back"}
    if not apply:
        return report
    os.makedirs(deployed_dir, exist_ok=True)
    backups = []
    try:
        for item in plan:
            if item["action"] == "skip":
                continue
            deployed_path = item["_deployed_path"]
            if os.path.exists(deployed_path):
                backup = f"{deployed_path}.bak-{stamp}"
                with open(deployed_path, "rb") as handle:
                    old = handle.read()
                with open(backup, "wb") as handle:
                    handle.write(old)
                backups.append((deployed_path, backup))
            else:
                backups.append((deployed_path, None))
            fd, tmp = tempfile.mkstemp(dir=deployed_dir, suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(item["_source_bytes"])
                os.replace(tmp, deployed_path)
            except BaseException:
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise
            with open(deployed_path, "rb") as handle:
                after_sha = sha256_hex(handle.read())
            if after_sha != item["expected_sha256"]:
                raise SyncBlocked(
                    f"verify_failed:{item['local_name']}:{after_sha}")
            for file_report in report["files"]:
                if file_report["local_name"] == item["local_name"]:
                    file_report["deployed_after_sha256"] = after_sha
                    file_report["backup"] = (
                        f"{deployed_path}.bak-{stamp}"
                        if item["deployed_before_sha256"] else None)
    except BaseException:
        for deployed_path, backup in reversed(backups):
            if backup and os.path.exists(backup):
                with open(backup, "rb") as handle:
                    old = handle.read()
                with open(deployed_path, "wb") as handle:
                    handle.write(old)
            elif backup is None and os.path.exists(deployed_path):
                os.unlink(deployed_path)
        raise
    return report


# -- fault-injection harness (production path) --------------------------

def simulate_production(scenario: str,
                        deadlines: Deadlines = Deadlines()) -> dict:
    """Replay one fault through the adapter (ingest + tick + persist).

    Every scenario must end in a deterministic terminal/takeover
    outcome, never silence.
    """
    adapter = WatchdogTakeover(deadlines=deadlines)
    event = f"watchdog-prod-{scenario}"
    timeline = []

    def ingest(trace_id, kind, at, **extra):
        record = {"trace_id": trace_id, "event_id": event, "kind": kind,
                  "at": at}
        record.update(extra)
        result = adapter.ingest(record)
        timeline.append({"at": at, "ingest": kind,
                         "action": result["action"],
                         "accepted": result["accepted"]})
        return result

    def tick(now, status_updated_at=None):
        actions = adapter.tick(now, status_updated_at=status_updated_at)
        for action in actions:
            timeline.append({"at": now, "action": action["action"],
                             "fence": action["fence"],
                             "new_fence": action["new_fence"],
                             "ping_count": action["ping_count"]})
        return actions

    d = deadlines
    ingest("t-assign", "assign", 0.0, owner="Dev-Gameplay")
    if scenario == "dead_claim":
        tick(d.ack_s + 1)
        tick(d.ack_s + 1 + d.ping_interval_s)
        tick(d.ack_s + 1 + 2 * d.ping_interval_s)
    elif scenario == "ping_no_wake":
        ingest("t-claim", "claim", 30.0, fence=1, owner="Dev-Gameplay")
        now = 30.0 + d.heartbeat_s + 1
        tick(now)
        tick(now + d.ping_interval_s)
        tick(now + 2 * d.ping_interval_s)
    elif scenario == "duplicate_claim_pr":
        ingest("t-claim", "claim", 30.0, fence=1, owner="Dev-Gameplay")
        ingest("t-claim", "claim", 40.0, fence=1, owner="Dev-Gameplay")          # same trace_id
        ingest("t-claim-2", "claim", 50.0, fence=1, owner="Dev-Gameplay")        # duplicate kind
        ingest("t-done", "done", 60.0, fence=1, owner="Dev-Gameplay")
        ingest("t-done", "done", 70.0, fence=1, owner="Dev-Gameplay")            # duplicate DONE
        tick(10 ** 6)
    elif scenario == "stale_status":
        ingest("t-claim", "claim", 30.0, fence=1, owner="Dev-Gameplay")
        ingest("t-done", "done", 60.0, fence=1, owner="Dev-Gameplay")
        # Stale STATUS must not delete the DONE expectation or
        # re-create the event; a fresh tick stays quiet (terminal).
        tick(d.done_s + 9999, status_updated_at=0.0)
        ingest("t-assign-2", "assign", d.done_s + 10000,
               owner="Dev-Gameplay")
        tick(d.done_s + 10001)
    elif scenario == "empty_heartbeat":
        ingest("t-claim", "claim", 30.0, fence=1, owner="Dev-Gameplay")
        ingest("t-hb-empty", "heartbeat", 800.0, fence=1, progress="  ")
        now = 30.0 + d.heartbeat_s + 1
        tick(now)
        tick(now + d.ping_interval_s)
        tick(now + 2 * d.ping_interval_s)
    elif scenario == "end_without_terminal":
        ingest("t-claim", "claim", 30.0, fence=1, owner="Dev-Gameplay")
        ingest("t-end", "run_ended", 300.0, fence=1,
               blocked_internally=True)
        tick(360.0)
        tick(420.0)  # incident must not repeat for the dead run
    elif scenario == "stale_fence_returns":
        ingest("t-claim", "claim", 30.0, fence=1, owner="Dev-Gameplay")
        now = 30.0 + d.heartbeat_s + 1
        tick(now)
        tick(now + d.ping_interval_s)
        tick(now + 2 * d.ping_interval_s)  # takeover fence 2
        ingest("t-old-done", "done", now + 2 * d.ping_interval_s + 10,
               fence=1, owner="Dev-Gameplay")
        ingest("t-new-claim", "claim", now + 2 * d.ping_interval_s + 20,
               fence=2, owner="Dev-Gameplay")
        ingest("t-new-done", "done", now + 2 * d.ping_interval_s + 30,
               fence=2, owner="Dev-Gameplay")
    elif scenario == "pr_only_claim_pass":
        # Replay PR #214 class: QA CLAIM/PASS exist only on the PR;
        # ingesting PR comments means no false ping/escalate.
        ingest("t-claim-pr", "claim", 30.0, fence=1, source="pr",
               comment_id=214001, owner="Dev-Gameplay")
        tick(d.ack_s + 1)
        ingest("t-done-issue", "done", 60.0, fence=1, source="issue",
               comment_id=141001, owner="Dev-Gameplay")
        ingest("t-verdict-pr", "verdict", 70.0, fence=1, source="pr",
               comment_id=214002, owner="QA", result="pass")
        tick(10 ** 6)
    elif scenario == "duplicate_verdict_after_winner":
        # Replay PR #217/#218 class: duplicate QA verdict after the
        # winner ping is duplicate_non_official, never a second
        # official verdict or merge path.
        ingest("t-claim", "claim", 30.0, fence=1, source="issue",
               comment_id=141010, owner="Dev-Gameplay")
        ingest("t-done", "done", 60.0, fence=1, source="issue",
               comment_id=141011, owner="Dev-Gameplay")
        ingest("t-verdict-win", "verdict", 70.0, fence=1, source="pr",
               comment_id=217001, owner="QA", result="pass")
        ingest("t-verdict-dupe", "verdict", 80.0, fence=1, source="pr",
               comment_id=217002, owner="QA", result="pass")
        ingest("t-verdict-dupe", "verdict", 90.0, fence=1, source="issue",
               comment_id=217002, owner="QA", result="pass")
        tick(10 ** 6)
    elif scenario == "pr_source_unread_no_false_ping":
        # PR comments not read this tick: unknown/degraded, and the
        # ping ladder does not advance on unverified silence.
        actions = adapter.tick(d.ack_s + 1, pr_source_read=False)
        for action in actions:
            timeline.append({"at": d.ack_s + 1,
                             "action": action["action"],
                             "fence": action["fence"],
                             "new_fence": action["new_fence"],
                             "ping_count": action["ping_count"]})
        ingest("t-claim-pr", "claim", d.ack_s + 2, fence=1, source="pr",
               comment_id=214010, owner="Dev-Gameplay")
        tick(d.ack_s + 3)
    elif scenario == "out_of_order_pr_before_issue_done":
        # PR verdict arrives before the Issue DONE, and an earlier
        # PR CLAIM arrives after a later Issue CLAIM: earliest wins,
        # the later duplicate is counted, expectation still closes.
        ingest("t-claim-issue", "claim", 50.0, fence=1, source="issue",
               comment_id=141020, owner="Dev-Gameplay")
        ingest("t-claim-pr", "claim", 30.0, fence=1, source="pr",
               comment_id=214020, owner="Dev-Gameplay")
        ingest("t-verdict-pr", "verdict", 70.0, fence=1, source="pr",
               comment_id=214021, owner="QA", result="pass")
        ingest("t-done-issue", "done", 60.0, fence=1, source="issue",
               comment_id=141021, owner="Dev-Gameplay")
        tick(10 ** 6)
    elif scenario == "wrong_head_verdict":
        ingest("t-claim", "claim", 30.0, fence=1, source="issue",
               comment_id=141030, owner="Dev-Gameplay")
        ingest("t-done", "done", 60.0, fence=1, source="issue",
               comment_id=141031, owner="Dev-Gameplay")
        # assign carried no head in this harness; set expectation via
        # a second assign-shaped record is suppressed, so seed entry:
        adapter.trace_events[event]["expected_head"] = "abc1234"
        ingest("t-verdict-wrong", "verdict", 70.0, fence=1,
               source="pr", comment_id=214030, owner="QA",
               result="pass", head="fff9999")
        ingest("t-verdict-right", "verdict", 80.0, fence=1,
               source="pr", comment_id=214031, owner="QA",
               result="pass", head="abc1234")
        tick(10 ** 6)
    elif scenario == "stale_hook_gate":
        # Stale hook snapshot blocks the ping ladder zero-write; the
        # same tick with a fresh snapshot pings exactly once, and a
        # duplicate tick does not re-ping.
        sha = "a" * 40
        stale_snapshot = {
            "hook": {"polled_at": "2026-12-26T13:00:00+07:00",
                     "status_seq": 100, "main_sha": sha,
                     "reason": "watchdog"},
            "observed": {"checked_at": "2026-12-26T13:24:00+07:00",
                         "status_seq": 1268, "main_sha": sha,
                         "open_prs": 20},
            "thresholds": {"max_payload_age_s": 600,
                           "max_seq_lag": 10}}
        fresh_snapshot = {
            "hook": {"polled_at": "2026-12-26T13:24:00+07:00",
                     "status_seq": 1268, "main_sha": sha,
                     "reason": "watchdog"},
            "observed": {"checked_at": "2026-12-26T13:24:00+07:00",
                         "status_seq": 1268, "main_sha": sha,
                         "open_prs": 20},
            "thresholds": {"max_payload_age_s": 600,
                           "max_seq_lag": 10}}
        for snapshot in (stale_snapshot, fresh_snapshot,
                         fresh_snapshot):
            actions = adapter.tick(
                d.ack_s + 1, stale_hook_snapshot=snapshot)
            for action in actions:
                timeline.append({"at": d.ack_s + 1,
                                 "action": action["action"],
                                 "fence": action["fence"],
                                 "new_fence": action["new_fence"],
                                 "ping_count": action["ping_count"]})
    else:
        raise ValueError(f"unknown scenario {scenario!r}")

    tracked = adapter.coordinator.tracked[event]
    entry = adapter.trace_events.get(event, {})
    return {"scenario": scenario, "timeline": timeline,
            "duplicate_attempts": entry.get("duplicate_attempts", 0),
            "duplicate_sources": entry.get("duplicate_sources", []),
            "expectation_complete":
                entry.get("expectation_complete", False),
            "sources_seen": entry.get("sources_seen", []),
            "final_state": tracked.assignment.state,
            "fence": tracked.fence,
            "takeover_count": tracked.takeover_count,
            "counters": dict(adapter.counters)}


SCENARIOS = ("dead_claim", "ping_no_wake", "duplicate_claim_pr",
             "stale_status", "empty_heartbeat", "end_without_terminal",
             "stale_fence_returns", "pr_only_claim_pass",
             "duplicate_verdict_after_winner",
             "pr_source_unread_no_false_ping",
             "out_of_order_pr_before_issue_done", "wrong_head_verdict",
             "stale_hook_gate")


def measure_overhead(n_assignments: int = 200, rounds: int = 20) -> dict:
    adapter = WatchdogTakeover()
    for index in range(n_assignments):
        adapter.ingest({"trace_id": f"t-{index}",
                        "event_id": f"event-{index}", "kind": "assign",
                        "at": 0.0, "owner": "Dev-Gameplay"})
    samples = []
    for round_index in range(rounds):
        start = time.perf_counter()
        adapter.tick(10.0 + round_index)
        samples.append((time.perf_counter() - start) * 1000.0)
    samples.sort()
    comment_samples = []
    for index in range(rounds):
        start = time.perf_counter()
        for offset in range(50):
            adapter.ingest_comment(
                {"id": 900000 + index * 50 + offset,
                 "created_at": 100.0 + offset,
                 "body": "[QA] PASS exact-head `abc1234`\n"
                         f"event_id: bench-{index}-{offset}"},
                "pr")
        comment_samples.append(
            (time.perf_counter() - start) * 1000.0 / 50)
    comment_samples.sort()
    return {"assignments": n_assignments, "rounds": rounds,
            "median_ms": samples[len(samples) // 2],
            "max_ms": samples[-1],
            "comment_ingest_median_ms_per_comment":
                comment_samples[len(comment_samples) // 2]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    tick_parser = sub.add_parser("tick")
    tick_parser.add_argument("--state", required=True)
    tick_parser.add_argument("--events", help="JSON list of records")
    tick_parser.add_argument("--now", type=float, default=None)
    tick_parser.add_argument("--status-updated-at", type=float, default=None)
    tick_parser.add_argument(
        "--sources-read",
        help="comma list of comment sources actually read "
             "(issue,pr); omitted PR source degrades fail-closed")
    tick_parser.add_argument(
        "--stale-hook-snapshot",
        help="JSON hook/watchdog snapshot; stale/invalid blocks the "
             "tick fail-closed with zero writes (no state save)")

    sync_parser = sub.add_parser("sync")
    sync_parser.add_argument("--manifest", required=True)
    sync_parser.add_argument("--source-dir", required=True)
    sync_parser.add_argument("--deployed-dir", required=True)
    sync_parser.add_argument("--apply", action="store_true")

    sim_parser = sub.add_parser("simulate")
    sim_parser.add_argument("scenario", choices=SCENARIOS + ("all",))

    sub.add_parser("benchmark")
    args = parser.parse_args(argv)

    if args.command == "tick":
        now = args.now if args.now is not None else time.time()
        snapshot = None
        if args.stale_hook_snapshot:
            # Parse + classify before touching state: an unreadable,
            # unparseable, stale or invalid snapshot is a zero-write
            # blocked tick (exit 2, state file untouched).
            try:
                here = os.path.dirname(os.path.abspath(__file__))
                audit_dir = os.path.normpath(os.path.join(
                    here, "..", "agents", "stale_hook_audit"))
                if audit_dir not in sys.path:
                    sys.path.insert(0, audit_dir)
                from validate_stale_hook_audit import (
                    parse_snapshot_text)
                with open(args.stale_hook_snapshot,
                          encoding="utf-8") as handle:
                    snapshot = parse_snapshot_text(handle.read())
            except Exception as exc:
                gate = {"classification": "invalid",
                        "errors": ["snapshot_unreadable",
                                   type(exc).__name__], "writes": 0}
                print(json.dumps(
                    {"ingest": [],
                     "actions": [_stale_hook_blocked_action(now, gate)],
                     "stale_hook_gate": gate, "writes": 0},
                    sort_keys=True))
                return 2
            gate = _stale_hook_classify(snapshot)
            if gate["classification"] != "fresh":
                print(json.dumps(
                    {"ingest": [],
                     "actions": [_stale_hook_blocked_action(now, gate)],
                     "stale_hook_gate": gate, "writes": 0},
                    sort_keys=True))
                return 2
        # Parse + validate events before touching state (QA FAIL
        # PR #271): a malformed payload is a JSON blocked tick
        # (exit 2, zero writes, state untouched), never a traceback
        # and never a manufactured silence ping.
        records = []
        issue_comments = pr_comments = None
        sources_read = None
        if args.sources_read:
            sources_read = [item.strip() for item in
                            args.sources_read.split(",") if item.strip()]
        if args.events:
            try:
                with open(args.events, encoding="utf-8") as handle:
                    payload = json.load(handle)
            except Exception as exc:
                errors = ["events_unreadable", type(exc).__name__]
                print(json.dumps(
                    {"ingest": [],
                     "actions": [_malformed_tick_blocked_action(
                         now, errors)],
                     "malformed_input": {"errors": errors},
                     "writes": 0}, sort_keys=True))
                return 2
            if isinstance(payload, dict):
                records = payload.get("records", [])
                issue_comments = payload.get("issue_comments")
                pr_comments = payload.get("pr_comments")
                if sources_read is None:
                    sources_read = payload.get("sources_read")
            elif isinstance(payload, list):
                records = payload
            else:
                records = payload  # validator rejects non-list below
        errors = validate_tick_inputs(records, issue_comments,
                                      pr_comments, sources_read)
        if errors:
            print(json.dumps(
                {"ingest": [],
                 "actions": [_malformed_tick_blocked_action(
                     now, errors)],
                 "malformed_input": {"errors": errors},
                 "writes": 0}, sort_keys=True))
            return 2
        adapter = WatchdogTakeover.load(args.state)
        report = adapter.run_tick(
            records, now, status_updated_at=args.status_updated_at,
            sources_read=sources_read,
            stale_hook_snapshot=snapshot,
            issue_comments=issue_comments, pr_comments=pr_comments)
        if report.get("malformed_input"):
            print(json.dumps(report, sort_keys=True))
            return 2
        adapter.save(args.state)
        print(json.dumps(report, sort_keys=True))
        return 0
    if args.command == "sync":
        with open(args.manifest, encoding="utf-8") as handle:
            manifest = json.load(handle)
        try:
            report = sync_deployed(manifest, args.source_dir,
                                   args.deployed_dir, apply=args.apply)
        except SyncBlocked as exc:
            print(json.dumps({"blocked": str(exc)}, sort_keys=True))
            return 2
        print(json.dumps(report, sort_keys=True))
        return 0
    if args.command == "simulate":
        scenarios = SCENARIOS if args.scenario == "all" else (args.scenario,)
        print(json.dumps([simulate_production(name) for name in scenarios],
                         sort_keys=True))
        return 0
    if args.command == "benchmark":
        print(json.dumps(measure_overhead(), sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
