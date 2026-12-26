#!/usr/bin/env python3
"""Adapter payload-path lifecycle/trace gate (Issue #141 A5). Fail-closed.

Fix F1-F6 (QA FAIL 8081728245 + F5/F6 queue 8086867305 on PR #243):
payload must be a dict, every
field is type/format validated, target_files must be a non-empty list of
relative paths, head/exact_head must be 40-hex and equal for verdicts,
DONE fields must be correctly typed, and lifecycle transitions must be
valid (heartbeat/done/verdict only after a claim for the same event_id,
nothing renews or completes after completion). F5: any "." path segment
in target_files is rejected (no repo-root or alias claim/renew) and
duplicates after canonicalisation are rejected. F6: head+role are stored
per event_id at claim; heartbeat/done/verdict with a different head or
role, and a second claim while the event is open, are rejected. Any
violation returns
{ok: False, errors: [...], renew: False, complete: False}; process()
never raises on malformed input.
"""
from __future__ import annotations

import math
import re
from datetime import datetime

ROLES = {"lead", "gameplay", "presentation", "content", "qa", "platform"}
KINDS = {"claim", "heartbeat", "done", "verdict"}
HEAD_RE = re.compile(r"^[0-9a-f]{40}$")
DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


ALLOWED_FIELDS = {"event_id", "role", "kind", "comment_id", "timestamp",
                  "head", "exact_head", "target_files", "ttl_deadline",
                  "progress", "acceptance_map", "duplicate_attempts",
                  "card_count_routine"}
MAX_INT = 2**63 - 1


def _clean_str(value) -> bool:
    if not isinstance(value, str):
        return False
    if any(ord(c) < 0x20 or ord(c) == 0x7F or 0xD800 <= ord(c) <= 0xDFFF
           for c in value):
        return False
    try:
        value.encode("utf-8", "strict")
    except UnicodeEncodeError:
        return False
    return True


def _preflight(value, depth=0) -> bool:
    """Common boundary preflight: bounded depth, finite numbers,
    bounded ints, clean strings/keys, plain JSON types only."""
    if depth > 10:
        return False
    if isinstance(value, dict):
        return all(_clean_str(k) and _preflight(v, depth + 1)
                   for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return all(_preflight(v, depth + 1) for v in value)
    if isinstance(value, str):
        return _clean_str(value)
    if isinstance(value, bool) or value is None:
        return True
    if isinstance(value, int):
        return abs(value) <= MAX_INT
    if isinstance(value, float):
        return math.isfinite(value)
    return False


def _parse_ts(value):
    """Return aware datetime for an ISO-8601 string with tz, else None."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _valid_target_files(value) -> bool:
    if not isinstance(value, list) or not value:
        return False
    canonical = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            return False
        path = item.strip()
        if path != item or "\\" in path or not _clean_str(path):
            return False
        if path.startswith(("/", "~")) or DRIVE_RE.match(path):
            return False
        parts = path.split("/")
        # F5: "." segment aliases the repo root / same file; reject any.
        if any(part in ("", ".", "..") for part in parts):
            return False
        canonical.append("/".join(parts))
    # F5: duplicate entries after canonicalisation are rejected.
    if len(set(canonical)) != len(canonical):
        return False
    return True


class Gate:
    def __init__(self):
        self.seen = set()
        self.claimed = set()
        self.completed = set()
        self.claim_identity = {}  # event_id -> (head, role) at claim (F6)

    def _reject(self, errors, trace):
        return {"ok": False, "errors": errors, "trace": trace,
                "renew": False, "complete": False}

    def process(self, p) -> dict:
        # F1: non-dict payload fails closed, never crashes.
        if not isinstance(p, dict):
            trace = {"role": None, "event_id": None, "head": None,
                     "comment_id": None, "timestamp": None, "segment": None,
                     "gate": "reject", "errors": ["payload_not_dict"]}
            return self._reject(["payload_not_dict"], trace)

        e = []
        if not _preflight(p):
            e.append("preflight_invalid")
        if set(p) - ALLOWED_FIELDS:
            e.append("unknown_field")

        event_id = p.get("event_id")
        if not _clean_str(event_id) or not event_id.strip():
            e.append("event_id_invalid")
            event_id = None
        role = p.get("role")
        if not isinstance(role, str) or role not in ROLES:
            e.append("role_invalid")
        kind = p.get("kind")
        if not isinstance(kind, str) or kind not in KINDS:
            e.append("kind_invalid")
            kind = None
        comment_id = p.get("comment_id")
        if not _is_int(comment_id) or not 0 < comment_id <= MAX_INT:
            e.append("comment_id_invalid")
        timestamp = _parse_ts(p.get("timestamp"))
        if timestamp is None:
            e.append("timestamp_invalid")

        # F3: head is mandatory and must be 40-hex for every kind.
        head = p.get("head")
        if not isinstance(head, str) or not HEAD_RE.match(head):
            e.append("head_invalid")
            head = None
        if kind == "verdict":
            exact_head = p.get("exact_head")
            if not isinstance(exact_head, str) or not HEAD_RE.match(exact_head):
                e.append("exact_head_invalid")
            elif head is not None and exact_head != head:
                e.append("verdict_exact_head_mismatch")

        if kind in ("claim", "heartbeat", "done"):
            # F2: target_files list of relative paths only.
            if not _valid_target_files(p.get("target_files")):
                e.append("target_files_invalid")
            ttl = _parse_ts(p.get("ttl_deadline"))
            if ttl is None:
                e.append("ttl_deadline_invalid")
            elif timestamp is not None and ttl < timestamp:
                e.append("ttl_deadline_before_timestamp")
            progress = p.get("progress")
            if not _clean_str(progress) or len(progress.split()) < 3:
                e.append("progress_invalid")

        if kind == "done":
            # F4: DONE fields correctly typed/ranged.
            acceptance = p.get("acceptance_map")
            if (not isinstance(acceptance, dict) or not acceptance
                    or any(not _clean_str(k) or not k.strip()
                           or not _clean_str(v) or not v.strip()
                           for k, v in acceptance.items())):
                e.append("acceptance_map_invalid")
            for field in ("duplicate_attempts", "card_count_routine"):
                value = p.get(field)
                if not _is_int(value) or not 0 <= value <= MAX_INT:
                    e.append(f"{field}_invalid")

        # F4: lifecycle transitions.
        if event_id is not None and kind is not None:
            if event_id in self.completed:
                e.append("event_already_completed")
            elif kind == "claim" and event_id in self.claimed:
                # F6: second claim while the event is open.
                e.append("event_already_claimed")
            elif kind in ("heartbeat", "done", "verdict") \
                    and event_id not in self.claimed:
                e.append(f"{kind}_without_claim")
            elif kind in ("heartbeat", "done", "verdict"):
                # F6: head+role must match the claim for this event_id.
                claimed_head, claimed_role = self.claim_identity.get(
                    event_id, (None, None))
                if head is not None and claimed_head is not None \
                        and head != claimed_head:
                    e.append("head_mismatch_claim")
                if isinstance(role, str) and role in ROLES \
                        and claimed_role is not None \
                        and role != claimed_role:
                    e.append("role_mismatch_claim")

        key = (event_id, comment_id if _is_int(comment_id) else None,
               head, kind)
        if not e and key in self.seen:
            e.append("duplicate_existing")

        trace = {"role": role if isinstance(role, str) else None,
                 "event_id": event_id if _clean_str(event_id) else None, "head": head,
                 "comment_id": comment_id if _is_int(comment_id) else None,
                 "timestamp": p.get("timestamp")
                 if isinstance(p.get("timestamp"), str) else None,
                 "segment": kind,
                 "gate": "reject" if e else "pass", "errors": e}
        if e:
            return self._reject(e, trace)

        self.seen.add(key)
        if kind == "claim":
            self.claimed.add(event_id)
            self.claim_identity[event_id] = (head, role)
        complete = kind in ("done", "verdict")
        if complete:
            self.completed.add(event_id)
        return {"ok": True, "errors": [], "trace": trace,
                "renew": kind in ("claim", "heartbeat"),
                "complete": complete}
