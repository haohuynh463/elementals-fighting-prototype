#!/usr/bin/env python3
"""Approved-queue reconcile validator (Issue #141).

Machine enforcement against the stale-queue incident of 2026-12-24:
PRs #189-#194 had merged, yet the approved queue still showed those
items assigned/ready and their ``blocked_by`` tokens were never
reconciled, so downstream wiring was blocked as ``blocked_by_unresolved``
by mistake.

The validator is pure and deterministic. Inputs are plain JSON values:

* ``queue`` -- a list of items, or an object carrying the list under
  ``queue``/``items``/``next_queue`` plus optional ``status_seq``,
  ``main`` and ``generated_at`` stamps.
* ``evidence`` -- map ``work_key -> {"merged": bool,
  "merge_sha"/"main_sha": str, "qa_verdict": str, "pr": int}``.
* ``status`` -- ``{"seq": int, "main": str, "updated_at": iso}``.
* ``known_gates`` -- extra ``blocked_by`` tokens that resolve to a
  known gate even though no queue item carries that work_key.

It never mutates the queue, never calls GitHub and holds no secret.
Malformed items, statuses, ``blocked_by`` entries, evidence or status
stamps fail closed with a deterministic per-item error code. A done
item must carry explicit evidence ``merged: true``; a missing
``merged`` field never passes by implication.

``surface_ready_work`` is the producer-side companion (Issue #141,
2026-12-25 idle-queue incident): a done/idle role must not sit
forgotten while independent approved work exists, and an empty ready
surface must say why -- gated, stale, overlapping or unclassified --
instead of failing silently. It classifies every item into exactly
one bucket (``ready`` / ``gated`` / ``stale`` / ``held`` /
``unclassified``) and never surfaces done/merged/QA-passed work,
work whose ``blocked_by`` is unsatisfied, gated work without
clearance, or work overlapping ``target_files`` already claimed.
"""

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone

KNOWN_STATUSES = {
    "approved", "pending", "queued", "ready", "assigned", "claimed",
    "working", "blocked", "needs-help", "done", "completed",
    "complete", "closed", "cancelled", "canceled",
}
TERMINAL_STATUSES = {
    "done", "completed", "complete", "closed", "cancelled", "canceled",
}
DONE_STATUSES = {"done", "completed", "complete"}
ACTIVE_STATUSES = {"assigned", "claimed", "working"}
GATED_MARKERS = ("trial-unknown", "trial_unknown", "prompt-reset",
                 "prompt_reset", "pilot", "breaker", "gated")
# Gated names are recognised by segment, not only by the exact legacy
# markers: ``trial:x``, ``trial/x``, ``x:trial`` and the same shapes
# for pilot/prompt-reset/breaker/gated all stay gated (F4/B7).
GATED_RE = re.compile(
    r"(?:^|[:/_\-\s])(?:trial|pilot|prompt[-_]?reset|breaker|gated)"
    r"(?:$|[:/_\-\s])")
# Unknown-field policy (F4/B6): fields outside these schemas are
# rejected fail-closed with ``unknown_field`` -- never silently
# ignored, so a typo such as ``blockedby`` cannot drop a blocker.
KNOWN_ITEM_FIELDS = {
    "work_key", "event_id", "id", "status", "state", "blocked_by",
    "merge_sha", "main_sha", "merged_sha", "sha", "head_sha", "pr",
    "issue", "owner", "role", "assignee", "title", "kind", "gate",
    "gated_by", "gate_cleared", "clearance", "clearance_evidence",
    "deadline", "ttl_deadline", "priority", "branch", "qa_verdict",
    "merged", "note", "notes", "created_at", "updated_at",
    "assigned_at", "claim", "claim_comment_id", "work",
    "target_files", "review", "review_deadline", "reason",
    "label", "source",
}
KNOWN_QUEUE_FIELDS = {
    "queue", "items", "next_queue", "next-queue", "status_seq",
    "seq", "main", "generated_at", "updated_at",
}
KNOWN_EVIDENCE_FIELDS = {
    "merged", "merge_sha", "main_sha", "merged_sha", "sha",
    "qa_verdict", "process_verdict", "pr", "issue", "work_key",
    "merged_at", "updated_at", "timestamp", "url", "html_url",
    "head_sha", "state",
}
KNOWN_STATUS_FIELDS = {"seq", "status_seq", "main", "updated_at",
                       "generated_at"}
KNOWN_QA_VERDICTS = {"PASS", "FAIL", "NOT_READY", "PENDING"}
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
DEFAULT_MAX_QUEUE_AGE_SECONDS = 3600


def _parse_time(value):
    """ISO-8601 string or epoch seconds -> aware datetime, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _sha_of(mapping):
    for key in ("merge_sha", "main_sha", "merged_sha", "sha"):
        value = mapping.get(key)
        if isinstance(value, str) and SHA_RE.match(value.strip().lower()):
            return value.strip().lower()
    return None


def _blocked_tokens(item):
    """(tokens, error_code) for an item's blocked_by field."""
    if "blocked_by" not in item or item["blocked_by"] is None:
        return [], None
    raw = item["blocked_by"]
    if not isinstance(raw, list):
        return [], "blocked_by_not_list"
    tokens = []
    for entry in raw:
        if isinstance(entry, str) and entry.strip():
            tokens.append(entry.strip())
        elif isinstance(entry, dict) and isinstance(
                entry.get("work_key"), str) and entry["work_key"].strip():
            tokens.append(entry["work_key"].strip())
        else:
            return [], "blocked_by_entry_invalid"
    return tokens, None


def _has_clearance(item):
    """Gate clearance evidence: explicit flag or a clearance record."""
    if item.get("gate_cleared") is True:
        return True
    clearance = item.get("clearance")
    if isinstance(clearance, dict):
        decision = str(clearance.get("decision") or "").strip().lower()
        authority = str(clearance.get("by") or
                        clearance.get("authority") or "").strip().lower()
        return decision in {"approved", "cleared", "open", "granted"} \
            and authority in {"lead", "hao", "hào", "[lead]"}
    return isinstance(clearance, str) and bool(clearance.strip())


def _is_gated(item):
    if _has_clearance(item):
        return False
    if item.get("gate") or item.get("gated_by"):
        return True
    haystack = " ".join(str(item.get(k) or "") for k in
                        ("work_key", "event_id", "title", "kind")).lower()
    return any(marker in haystack for marker in GATED_MARKERS) \
        or bool(GATED_RE.search(haystack))


def _valid_seq(value):
    """A STATUS/queue seq is a real int: bool/NaN/str/float rejected."""
    return isinstance(value, int) and not isinstance(value, bool)


def _sha_compatible(a, b):
    return bool(a and b and (a.startswith(b) or b.startswith(a)))


def validate_approved_queue(queue, evidence=None, status=None,
                            known_gates=None, now=None,
                            max_queue_age_seconds=
                            DEFAULT_MAX_QUEUE_AGE_SECONDS):
    """Validate an approved queue against merge/QA evidence + STATUS.

    Returns ``{"ok", "errors", "error_codes", "gated_items",
    "reconcile_needed", "counts", "overhead_ms"}``. Each error is
    ``{"work_key", "index", "code", "detail"}``; queue-level errors
    carry ``work_key: None`` and ``index: -1``.
    """
    started = time.perf_counter()
    errors = []
    gated_items = []
    reconcile_needed = []

    def fail(code, work_key=None, index=-1, detail=""):
        errors.append({"work_key": work_key, "index": index,
                       "code": code, "detail": detail})

    # --- queue envelope -------------------------------------------------
    queue_meta = {}
    items = None
    if isinstance(queue, list):
        items = queue
    elif isinstance(queue, dict):
        queue_meta = queue
        for key in ("queue", "items", "next_queue", "next-queue"):
            if isinstance(queue.get(key), list):
                items = queue[key]
                break
    if items is None:
        fail("malformed_queue")
        items = []

    # --- evidence / status envelopes (fail closed) ----------------------
    if evidence is None:
        evidence = {}
    if not isinstance(evidence, dict):
        fail("malformed_evidence")
        evidence = {}
    if status is not None and not isinstance(status, dict):
        fail("malformed_status")
        status = None
    gates = set()
    if known_gates is not None:
        if not isinstance(known_gates, (list, tuple, set)) or not all(
                isinstance(g, str) and g.strip() for g in known_gates):
            fail("malformed_known_gates")
        else:
            gates = {g.strip() for g in known_gates}
    now_dt = _parse_time(now) if now is not None else None
    if now is not None and now_dt is None:
        fail("invalid_now")

    # --- per-item schema --------------------------------------------------
    if isinstance(queue, dict):
        for field in sorted(set(queue) - KNOWN_QUEUE_FIELDS):
            fail("unknown_field", detail="queue.%s" % field)
    if isinstance(status, dict):
        for field in sorted(set(status) - KNOWN_STATUS_FIELDS):
            fail("unknown_field", detail="status.%s" % field)
    records = []          # (index, item, work_key, status, tokens)
    seen_keys = {}
    seen_ids = {}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            fail("queue_item_not_object", index=index)
            continue
        for field in sorted(set(item) - KNOWN_ITEM_FIELDS):
            fail("unknown_field", item.get("work_key")
                 if isinstance(item.get("work_key"), str) else None,
                 index, "item.%s" % field)
        item_id = item.get("id")
        if item_id is not None:
            if not isinstance(item_id, (str, int)) \
                    or isinstance(item_id, bool):
                fail("invalid_item_id", index=index)
            elif item_id in seen_ids:
                fail("duplicate_item_id", index=index,
                     detail=repr(item_id))
            else:
                seen_ids[item_id] = index
        work_key = item.get("work_key")
        if not isinstance(work_key, str) or not work_key.strip():
            fail("missing_work_key", index=index)
            work_key = None
        else:
            work_key = work_key.strip()
            if work_key in seen_keys:
                fail("duplicate_work_key", work_key, index,
                     "first seen at index %d" % seen_keys[work_key])
            else:
                seen_keys[work_key] = index
        raw_status = item.get("status", item.get("state"))
        if raw_status is None:
            fail("missing_status", work_key, index)
            item_status = None
        elif not isinstance(raw_status, str):
            fail("invalid_status_type", work_key, index)
            item_status = None
        elif raw_status.strip().lower() not in KNOWN_STATUSES:
            fail("unknown_status", work_key, index, raw_status)
            item_status = None
        else:
            item_status = raw_status.strip().lower()
        tokens, token_error = _blocked_tokens(item)
        if token_error:
            fail(token_error, work_key, index)
            tokens = []
        if work_key and work_key in tokens:
            fail("self_blocked", work_key, index)
        records.append((index, item, work_key, item_status, tokens))

    by_key = {}
    for record in records:
        if record[2] and record[2] not in by_key:
            by_key[record[2]] = record
    duplicate_keys = {e["work_key"] for e in errors
                      if e["code"] == "duplicate_work_key"}

    # F1/B3: blocked_by cycles fail closed per member, whatever the
    # member statuses are (a blocked A->B->A cycle used to pass).
    graph = {key: [t for t in record[4] if t in by_key]
             for key, record in by_key.items()}
    cycle_members = set()
    WHITE, GREY, BLACK = 0, 1, 2
    colour = {key: WHITE for key in graph}
    for root in sorted(graph):
        if colour[root] != WHITE:
            continue
        stack = [(root, iter(sorted(graph[root])))]
        path = [root]
        colour[root] = GREY
        while stack:
            node, neighbours = stack[-1]
            advanced = False
            for nxt in neighbours:
                if colour[nxt] == GREY:
                    cycle_members.update(path[path.index(nxt):])
                elif colour[nxt] == WHITE:
                    colour[nxt] = GREY
                    stack.append((nxt, iter(sorted(graph[nxt]))))
                    path.append(nxt)
                    advanced = True
                    break
            if not advanced:
                colour[node] = BLACK
                stack.pop()
                path.pop()
    for key in sorted(cycle_members):
        fail("blocked_by_cycle", key, by_key[key][0],
             "cycle: " + ",".join(sorted(cycle_members)))

    def evidence_for(work_key):
        entry = evidence.get(work_key) if work_key else None
        return entry if isinstance(entry, dict) else None

    def blocker_satisfied(token):
        """Positive evidence only; unknown/duplicate never satisfies."""
        if token in duplicate_keys:
            return False
        record = by_key.get(token)
        if record is not None:
            if record[3] in TERMINAL_STATUSES:
                return True
            entry = evidence_for(token)
            return bool(entry and entry.get("merged") is True
                        and _sha_of(entry))
        entry = evidence_for(token)
        if entry is not None:
            return bool(entry.get("merged") is True and _sha_of(entry))
        return token in gates and False  # known gate, not yet satisfied

    # --- evidence sanity --------------------------------------------------
    for work_key in sorted(evidence, key=str):
        entry = evidence[work_key]
        if not isinstance(work_key, str) or not work_key.strip():
            fail("evidence_key_invalid", detail=repr(work_key))
            continue
        if not isinstance(entry, dict):
            fail("evidence_entry_invalid", work_key)
            continue
        if "merged" in entry and not isinstance(entry["merged"], bool):
            fail("evidence_merged_invalid", work_key)
        if entry.get("merged") is True and not _sha_of(entry):
            fail("evidence_missing_main", work_key,
                 detail="merged evidence without merge/main SHA")
        for field in sorted(set(entry) - KNOWN_EVIDENCE_FIELDS):
            fail("unknown_field", work_key, detail="evidence.%s" % field)
        verdict = entry.get("qa_verdict")
        if verdict is not None and (not isinstance(verdict, str)
                                    or verdict.strip().upper()
                                    not in KNOWN_QA_VERDICTS):
            fail("evidence_qa_verdict_invalid", work_key)
        if entry.get("pr") is not None and (
                not isinstance(entry["pr"], int)
                or isinstance(entry["pr"], bool)):
            fail("evidence_pr_invalid", work_key)
        for stamp in ("merged_at", "updated_at", "timestamp"):
            if entry.get(stamp) is not None \
                    and _parse_time(entry[stamp]) is None:
                fail("evidence_timestamp_invalid", work_key, detail=stamp)
        if entry.get("work_key") is not None \
                and entry["work_key"] != work_key:
            fail("evidence_work_key_mismatch", work_key,
                 detail=str(entry["work_key"]))

    # --- reconcile rules ----------------------------------------------------
    for index, item, work_key, item_status, tokens in records:
        entry = evidence_for(work_key)
        merged = bool(entry and entry.get("merged") is True)
        qa_pass = bool(entry and isinstance(entry.get("qa_verdict"), str)
                       and entry["qa_verdict"].strip().upper() == "PASS")

        if item_status in ACTIVE_STATUSES and merged:
            fail("merged_item_still_active", work_key, index,
                 "status=%s but evidence merged %s"
                 % (item_status, _sha_of(entry) or "?"))
            reconcile_needed.append(work_key)
        elif item_status == "ready" and merged:
            fail("merged_item_still_ready", work_key, index,
                 "evidence merged %s" % (_sha_of(entry) or "?"))
            reconcile_needed.append(work_key)
        elif item_status in ACTIVE_STATUSES | {"ready"} and qa_pass \
                and not merged:
            fail("qa_pass_item_still_active", work_key, index,
                 "QA PASS but status=%s, no merge evidence" % item_status)
            reconcile_needed.append(work_key)

        if item_status in DONE_STATUSES and not _sha_of(item) \
                and not (entry and _sha_of(entry)):
            fail("done_missing_merge_sha", work_key, index)
        # F3/B5: QA PASS is not a merge. Done + evidence merged=False
        # never counts as done-merged, even with a merge_sha on the
        # item; done + QA FAIL likewise fails closed (B10).
        # Evidence-schema slice (Issue #141, QA note on PR #195): a
        # done item must carry explicit evidence merged=True. An
        # evidence entry without the merged field (merge_sha + QA
        # PASS only), or no evidence entry at all, fails closed
        # instead of passing by implication.
        if item_status in DONE_STATUSES and (
                entry is None or "merged" not in entry):
            fail("done_evidence_merged_missing", work_key, index,
                 "done item needs evidence with explicit merged=true")
        if item_status in DONE_STATUSES and entry is not None:
            if entry.get("merged") is False:
                fail("done_but_evidence_not_merged", work_key, index,
                     "qa_verdict=%s" % entry.get("qa_verdict"))
            verdict = entry.get("qa_verdict")
            if isinstance(verdict, str) \
                    and verdict.strip().upper() == "FAIL":
                fail("done_but_qa_fail", work_key, index)
            if _sha_of(item) and _sha_of(entry) and not _sha_compatible(
                    _sha_of(item), _sha_of(entry)):
                fail("done_merge_sha_mismatch", work_key, index,
                     "%s != %s" % (_sha_of(item), _sha_of(entry)))

        for token in tokens:
            if token != work_key and token not in by_key \
                    and token not in gates and token not in evidence:
                fail("unknown_blocked_by", work_key, index, token)

        if tokens and item_status is not None \
                and item_status not in TERMINAL_STATUSES:
            satisfied = [t for t in tokens if blocker_satisfied(t)]
            if item_status == "ready" and len(satisfied) < len(tokens):
                fail("ready_with_unsatisfied_blocker", work_key, index,
                     ",".join(t for t in tokens if t not in satisfied))
            elif item_status in ACTIVE_STATUSES \
                    and len(satisfied) < len(tokens):
                fail("active_with_unsatisfied_blocker", work_key, index,
                     ",".join(t for t in tokens if t not in satisfied))
            if len(satisfied) == len(tokens):
                # Blocker done but the item still carries it: stale
                # metadata (ready) or a queue that never promoted it
                # (blocked/queued/...). Either way Lead must reconcile;
                # the validator never rewrites the queue itself.
                fail("blocker_satisfied_reconcile_needed", work_key, index,
                     ",".join(tokens))
                reconcile_needed.append(work_key)

        if _is_gated(item):
            gated_items.append(work_key)
            if item_status == "ready":
                fail("gated_item_ready_without_clearance", work_key, index)
            elif item_status in ACTIVE_STATUSES:
                fail("gated_item_active_without_clearance",
                     work_key, index)

    # --- queue freshness vs STATUS/main (F2/B8, fail closed) --------
    # A queue carrying STATUS stamps (status_seq/main/generated_at)
    # without STATUS evidence never passes by default, and a seq that
    # is NaN/a string/a bool/a float is rejected wherever it appears.
    queue_seq = queue_meta.get("status_seq", queue_meta.get("seq"))
    queue_main = queue_meta.get("main")
    if "status_seq" in queue_meta or "seq" in queue_meta:
        if not _valid_seq(queue_seq):
            fail("invalid_status_seq",
                 detail="queue status_seq %r is not an int" % (queue_seq,))
    if queue_main is not None and not (isinstance(queue_main, str)
                                       and queue_main.strip()):
        fail("invalid_main_stamp", detail="queue main %r" % (queue_main,))
    if queue_meta.get("generated_at") is not None and _parse_time(
            queue_meta.get("generated_at")) is None:
        fail("invalid_generated_at",
             detail=repr(queue_meta.get("generated_at")))
    has_stamps = any(k in queue_meta for k in
                     ("status_seq", "seq", "main", "generated_at"))
    if has_stamps and status is None:
        fail("missing_status_evidence",
             detail="queue carries STATUS stamps but no STATUS "
                    "evidence was supplied")
    if status is not None:
        status_seq = status.get("seq", status.get("status_seq"))
        if status_seq is not None and not _valid_seq(status_seq):
            fail("malformed_status", detail="seq is not an int")
        if has_stamps and _valid_seq(queue_seq) \
                and not _valid_seq(status_seq):
            fail("missing_status_evidence",
                 detail="STATUS evidence has no valid seq")
        elif _valid_seq(status_seq) and _valid_seq(queue_seq):
            if queue_seq < status_seq:
                fail("queue_status_seq_stale",
                     detail="queue seq %d < STATUS seq %d"
                     % (queue_seq, status_seq))
            elif queue_seq > status_seq:
                fail("status_evidence_stale",
                     detail="queue seq %d > STATUS seq %d"
                     % (queue_seq, status_seq))
        status_main = status.get("main")
        if status_main is not None and not (
                isinstance(status_main, str) and status_main.strip()):
            fail("invalid_main_stamp",
                 detail="STATUS main %r" % (status_main,))
        if isinstance(queue_main, str) and queue_main.strip() \
                and not (isinstance(status_main, str)
                         and status_main.strip()):
            fail("missing_status_evidence",
                 detail="STATUS evidence has no main")
        elif isinstance(status_main, str) and isinstance(queue_main, str) \
                and not _sha_compatible(status_main.strip().lower(),
                                        queue_main.strip().lower()):
            fail("queue_main_mismatch",
                 detail="queue main %s != STATUS main %s"
                 % (queue_main, status_main))
        reference = now_dt or _parse_time(status.get("updated_at"))
        generated = _parse_time(queue_meta.get("generated_at"))
        if generated is not None and reference is not None \
                and isinstance(max_queue_age_seconds, (int, float)) \
                and not isinstance(max_queue_age_seconds, bool) \
                and (reference - generated).total_seconds() \
                > max_queue_age_seconds:
            fail("queue_too_old",
                 detail="generated_at %s is over %ss before STATUS/now"
                 % (queue_meta.get("generated_at"),
                    max_queue_age_seconds))

    errors.sort(key=lambda e: (e["index"], e["code"], e["detail"]))
    return {
        "ok": not errors,
        "errors": errors,
        "error_codes": sorted({e["code"] for e in errors}),
        "gated_items": sorted({g for g in gated_items if g}),
        "reconcile_needed": sorted({r for r in reconcile_needed if r}),
        "counts": {"items": len(items), "errors": len(errors)},
        "overhead_ms": round((time.perf_counter() - started) * 1000, 3),
    }


IDLE_ROLE_STATES = {"idle", "done", "completed", "complete", "closed",
                    "await-next-assignment", "await_next_assignment",
                    "awaiting-assignment", "waiting"}
SURFACEABLE_STATUSES = {"approved", "pending", "queued", "ready",
                        "blocked"}


def _role_of(item):
    for key in ("role", "owner", "assignee", "label"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _target_files(item):
    raw = item.get("target_files")
    if raw is None:
        return [], None
    if not isinstance(raw, list) or not all(
            isinstance(f, str) and f.strip() for f in raw):
        return [], "target_files_invalid"
    return sorted({f.strip() for f in raw}), None


def surface_ready_work(queue, evidence=None, role_states=None,
                       known_gates=None, active_target_files=None):
    """Classify approved work for idle roles; never silent-empty.

    ``role_states`` maps role -> STATUS state string. Only roles in
    an idle/done state are surfaced work; an active role's item is
    ``held`` (``role_active``), and an item whose role has no known
    state is ``unclassified`` rather than guessed. ``blocked`` items
    whose blockers are all satisfied by machine-readable evidence
    (terminal queue item or evidence ``merged: true`` + SHA) are
    promoted to ``ready`` with ``stale_blockers_cleared`` naming the
    tokens; unsatisfied or unknown blockers keep the item ``gated``
    with its ``blocked_by``/owner/review/deadline/reason preserved.
    Two items (or an item vs ``active_target_files``) sharing a
    target file never both surface: the later one is ``held`` with
    ``target_files_overlap``. Returns ``{"ready", "gated", "stale",
    "held", "unclassified", "idle_roles_without_ready", "counts",
    "overhead_ms"}``; every input item lands in exactly one bucket,
    so an empty ``ready`` list always carries its reasons.
    """
    started = time.perf_counter()
    if isinstance(queue, dict):
        items = []
        for key in ("queue", "items", "next_queue", "next-queue"):
            if isinstance(queue.get(key), list):
                items = queue[key]
                break
    elif isinstance(queue, list):
        items = queue
    else:
        items = []
    if not isinstance(evidence, dict):
        evidence = {}
    if not isinstance(role_states, dict):
        role_states = {}
    gates = {g.strip() for g in known_gates
             if isinstance(g, str) and g.strip()} \
        if isinstance(known_gates, (list, tuple, set)) else set()
    claimed_files = {f.strip() for f in active_target_files
                     if isinstance(f, str) and f.strip()} \
        if isinstance(active_target_files, (list, tuple, set)) else set()

    by_key = {}
    for item in items:
        if isinstance(item, dict) \
                and isinstance(item.get("work_key"), str) \
                and item["work_key"].strip() \
                and item["work_key"].strip() not in by_key:
            by_key[item["work_key"].strip()] = item

    def blocker_satisfied(token):
        record = by_key.get(token)
        if record is not None:
            state = str(record.get("status", record.get("state"))
                        or "").strip().lower()
            if state in TERMINAL_STATUSES:
                return True
        entry = evidence.get(token)
        return bool(isinstance(entry, dict)
                    and entry.get("merged") is True and _sha_of(entry))

    buckets = {"ready": [], "gated": [], "stale": [], "held": [],
               "unclassified": []}
    seen_keys = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            buckets["unclassified"].append(
                {"index": index, "work_key": None, "role": None,
                 "reason": "queue_item_not_object"})
            continue
        work_key = item.get("work_key")
        work_key = work_key.strip() if isinstance(work_key, str) \
            and work_key.strip() else None
        role = _role_of(item)
        entry = {"index": index, "work_key": work_key, "role": role,
                 "event_id": item.get("event_id"),
                 "issue": item.get("issue")}
        if not work_key or not role:
            entry["reason"] = "missing_role_or_work_key"
            buckets["unclassified"].append(entry)
            continue
        if work_key in seen_keys:
            entry["reason"] = "duplicate_work_key"
            buckets["unclassified"].append(entry)
            continue
        seen_keys.add(work_key)
        status = str(item.get("status", item.get("state"))
                     or "").strip().lower()
        evidence_entry = evidence.get(work_key)
        merged = bool(isinstance(evidence_entry, dict)
                      and evidence_entry.get("merged") is True)
        qa_pass = bool(isinstance(evidence_entry, dict)
                       and isinstance(evidence_entry.get("qa_verdict"),
                                      str)
                       and evidence_entry["qa_verdict"].strip().upper()
                       == "PASS")
        if status in TERMINAL_STATUSES or merged or qa_pass:
            entry["reason"] = ("terminal_status" if status
                               in TERMINAL_STATUSES else
                               "evidence_merged" if merged
                               else "evidence_qa_pass")
            buckets["stale"].append(entry)
            continue
        if status not in SURFACEABLE_STATUSES:
            entry["reason"] = "status_not_classified:%s" % (
                status or "missing")
            buckets["unclassified"].append(entry)
            continue
        tokens, token_error = _blocked_tokens(item)
        if token_error:
            entry["reason"] = token_error
            buckets["unclassified"].append(entry)
            continue
        files, files_error = _target_files(item)
        if files_error:
            entry["reason"] = files_error
            buckets["unclassified"].append(entry)
            continue
        unsatisfied = [t for t in tokens
                       if not blocker_satisfied(t)]
        if unsatisfied or _is_gated(item):
            entry.update({
                "reason": "blocked_by_unsatisfied" if unsatisfied
                else "gated_without_clearance",
                "blocked_by": unsatisfied or tokens,
                "owner": item.get("owner") or role,
                "review": item.get("review"),
                "review_deadline": item.get("review_deadline")
                or item.get("deadline") or item.get("ttl_deadline"),
                "gate_reason": item.get("reason") or item.get("note"),
                "known_gate": bool(unsatisfied)
                and all(t in gates or t in by_key or t in evidence
                        for t in unsatisfied),
            })
            buckets["gated"].append(entry)
            continue
        role_state = role_states.get(role)
        if not isinstance(role_state, str) or not role_state.strip():
            entry["reason"] = "role_state_unknown"
            buckets["unclassified"].append(entry)
            continue
        if role_state.strip().lower() not in IDLE_ROLE_STATES:
            entry["reason"] = "role_active:%s" % role_state.strip()
            buckets["held"].append(entry)
            continue
        overlap = sorted(set(files) & claimed_files)
        if overlap:
            entry["reason"] = "target_files_overlap"
            entry["overlap_files"] = overlap
            buckets["held"].append(entry)
            continue
        claimed_files.update(files)
        entry.update({"status": "ready", "target_files": files,
                      "priority": item.get("priority", 100)})
        if tokens:
            entry["stale_blockers_cleared"] = tokens
        buckets["ready"].append(entry)

    for bucket in buckets.values():
        bucket.sort(key=lambda e: (str(e.get("role")),
                                   str(e.get("work_key"))))
    buckets["ready"].sort(key=lambda e: (
        e["priority"] if isinstance(e["priority"], (int, float))
        and not isinstance(e["priority"], bool) else 100,
        str(e["role"]), str(e["work_key"])))
    ready_roles = {e["role"] for e in buckets["ready"]}
    idle_without = sorted(
        role for role, state in role_states.items()
        if isinstance(state, str)
        and state.strip().lower() in IDLE_ROLE_STATES
        and role not in ready_roles)
    result = dict(buckets)
    result["idle_roles_without_ready"] = idle_without
    result["counts"] = {"items": len(items),
                        **{k: len(v) for k, v in buckets.items()}}
    result["overhead_ms"] = round(
        (time.perf_counter() - started) * 1000, 3)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Validate an approved queue against merge/QA "
                    "evidence and STATUS stamps (read-only).")
    parser.add_argument("--queue", required=True,
                        help="JSON file: queue list or {queue, status_seq,"
                             " main, generated_at} object")
    parser.add_argument("--evidence",
                        help="JSON file: work_key -> merge/QA evidence")
    parser.add_argument("--status",
                        help="JSON file: {seq, main, updated_at}")
    parser.add_argument("--known-gates",
                        help="comma-separated blocked_by gate tokens")
    parser.add_argument("--now", help="ISO-8601 reference time")
    parser.add_argument("--max-queue-age-seconds", type=float,
                        default=DEFAULT_MAX_QUEUE_AGE_SECONDS)
    parser.add_argument("--role-states",
                        help="JSON file: role -> STATUS state; adds "
                             "the idle-role ready surface")
    parser.add_argument("--active-target-files",
                        help="comma-separated target_files already "
                             "claimed by open PRs/other slices")
    args = parser.parse_args(argv)

    def load(path):
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)

    try:
        queue = load(args.queue)
        evidence = load(args.evidence) if args.evidence else None
        status = load(args.status) if args.status else None
        role_states = load(args.role_states) if args.role_states \
            else None
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error_codes": ["malformed_input"],
                          "detail": str(exc)}))
        return 2
    gates = [g.strip() for g in args.known_gates.split(",") if g.strip()] \
        if args.known_gates else None
    result = validate_approved_queue(
        queue, evidence=evidence, status=status, known_gates=gates,
        now=args.now, max_queue_age_seconds=args.max_queue_age_seconds)
    if role_states is not None:
        active_files = [f.strip() for f in
                        args.active_target_files.split(",") if f.strip()] \
            if args.active_target_files else None
        result["surface"] = surface_ready_work(
            queue, evidence=evidence, role_states=role_states,
            known_gates=gates, active_target_files=active_files)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
