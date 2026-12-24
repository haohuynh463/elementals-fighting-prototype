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
stamps fail closed with a deterministic per-item error code.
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
                 "prompt_reset", "pilot", "breaker")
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


def _is_gated(item):
    if item.get("gate_cleared") is True:
        return False
    if item.get("gate") or item.get("gated_by"):
        return True
    haystack = " ".join(str(item.get(k) or "") for k in
                        ("work_key", "event_id", "title", "kind")).lower()
    return any(marker in haystack for marker in GATED_MARKERS)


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
    records = []          # (index, item, work_key, status, tokens)
    seen_keys = {}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            fail("queue_item_not_object", index=index)
            continue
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
        verdict = entry.get("qa_verdict")
        if verdict is not None and not isinstance(verdict, str):
            fail("evidence_qa_verdict_invalid", work_key)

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
            elif len(satisfied) == len(tokens):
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

    # --- queue freshness vs STATUS/main -----------------------------------
    if status is not None:
        status_seq = status.get("seq", status.get("status_seq"))
        queue_seq = queue_meta.get("status_seq", queue_meta.get("seq"))
        if status_seq is not None and not isinstance(status_seq, int):
            fail("malformed_status", detail="seq is not an int")
        elif isinstance(status_seq, int) and isinstance(queue_seq, int) \
                and queue_seq < status_seq:
            fail("queue_status_seq_stale",
                 detail="queue seq %d < STATUS seq %d"
                 % (queue_seq, status_seq))
        status_main = status.get("main")
        queue_main = queue_meta.get("main")
        if isinstance(status_main, str) and isinstance(queue_main, str) \
                and status_main.strip().lower() \
                != queue_main.strip().lower():
            fail("queue_main_mismatch",
                 detail="queue main %s != STATUS main %s"
                 % (queue_main, status_main))
        reference = now_dt or _parse_time(status.get("updated_at"))
        generated = _parse_time(queue_meta.get("generated_at"))
        if generated is not None and reference is not None \
                and isinstance(max_queue_age_seconds, (int, float)) \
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
    args = parser.parse_args(argv)

    def load(path):
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)

    try:
        queue = load(args.queue)
        evidence = load(args.evidence) if args.evidence else None
        status = load(args.status) if args.status else None
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error_codes": ["malformed_input"],
                          "detail": str(exc)}))
        return 2
    gates = [g.strip() for g in args.known_gates.split(",") if g.strip()] \
        if args.known_gates else None
    result = validate_approved_queue(
        queue, evidence=evidence, status=status, known_gates=gates,
        now=args.now, max_queue_age_seconds=args.max_queue_age_seconds)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
