#!/usr/bin/env python3
"""Stale expectation supersession / tombstone registry (Issue #141).

Problem (evidence 2026-12-25): a manual watchdog expectation
``qa-reverdict-preview-capture-yavg-20261225-1902`` stayed in the Lead
registry until 23:21+07 even though the work had been replaced by the
exact-head event ``qa-reverdict-pr221-4aa838b-20261225-2010``, which
completed at 20:25:27+07 (post-merge complete 20:35:31+07). Lead had to
complete the stale expectation by hand (cleared=1) to avoid a false
deadline/verdict alert at 23:44+07. Supersession was prompt/manual, not
machine-enforced.

This module is the deterministic enforcement core the Lead watchdog
registry calls at three points:

1. ``declare_supersession`` when an ASSIGN/AMEND replaces a manual or
   queued expectation with a newer event (records ``superseded_by`` plus
   the expected ``work_key``/``head`` of the replacement).
2. ``complete_event`` when a DONE/verdict completes (or fails) an event:
   pending expectations superseded by that exact event, with matching
   work_key and head, are tombstoned exactly once in the same call.
3. ``due_alerts`` on each watchdog scan: only genuinely pending,
   past-deadline expectations alert, and each alerts at most once.

Invariants:
- A tombstoned/completed expectation is terminal: stale STATUS
  (``status_seq`` older than the registry watermark), re-registration,
  duplicate completes and duplicate alerts never resurrect or re-fire it.
- A replacement that FAILs, has not completed, or completes with a
  different work_key/head never tombstones the old expectation.
- Registry snapshot/restore (JSON) preserves terminal states, so a lost
  and restored registry cannot revive a stale expectation.
- A worker that is genuinely silent still alerts at its deadline.

Stdlib only, no network, no secret. This module does not by itself
deploy or cut over production: the running Lead watchdog must call it
(and persist the registry) after QA PASS exact-head, Lead merge to main
with SHA, and sync/checksum of the deployed copy. Until then the
incident stays open/advisory.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
import sys
import tempfile

REGISTRY_VERSION = 1
PENDING = "pending"
COMPLETE = "complete"
FAILED = "failed"
TOMBSTONED = "tombstoned"
TERMINAL_STATES = frozenset({COMPLETE, FAILED, TOMBSTONED})


def empty_registry():
    return {"version": REGISTRY_VERSION, "last_status_seq": 0,
            "expectations": {}}


def _require_text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _check_seq(registry, status_seq):
    """Return True when the signal is stale and must be ignored."""
    if status_seq is None:
        return False
    if not isinstance(status_seq, int) or isinstance(status_seq, bool) \
            or status_seq < 0:
        raise ValueError("status_seq must be a non-negative integer or None")
    if status_seq < registry["last_status_seq"]:
        return True
    registry["last_status_seq"] = status_seq
    return False


def validate_registry(registry):
    if not isinstance(registry, dict):
        raise ValueError("registry must be an object")
    version = registry.get("version")
    if isinstance(version, bool) or version != REGISTRY_VERSION:
        raise ValueError("registry version unsupported")
    last_seq = registry.get("last_status_seq")
    if isinstance(last_seq, bool) or not isinstance(last_seq, int) \
            or last_seq < 0:
        raise ValueError("registry last_status_seq invalid")
    expectations = registry.get("expectations")
    if not isinstance(expectations, dict):
        raise ValueError("registry expectations invalid")
    for event_id, exp in expectations.items():
        if not isinstance(exp, dict) or exp.get("event_id") != event_id:
            raise ValueError(f"expectation {event_id!r} malformed")
        if exp.get("state") not in {PENDING, COMPLETE, FAILED, TOMBSTONED}:
            raise ValueError(f"expectation {event_id!r} state invalid")
    return registry


def register_expectation(registry, event_id, work_key, deadline=None,
                         head=None, source="manual", status_seq=None):
    """Register a pending expectation. Terminal ids never resurrect."""
    validate_registry(registry)
    event_id = _require_text(event_id, "event_id")
    work_key = _require_text(work_key, "work_key")
    if _check_seq(registry, status_seq):
        return "stale-ignored", {"event_id": event_id}
    existing = registry["expectations"].get(event_id)
    if existing is not None:
        return "duplicate-blocked", {"event_id": event_id,
                                     "state": existing["state"]}
    registry["expectations"][event_id] = {
        "event_id": event_id, "work_key": work_key, "head": head,
        "source": source, "state": PENDING, "deadline": deadline,
        "superseded_by": None, "expected_work_key": None,
        "expected_head": None, "completed_at": None,
        "tombstoned_at": None, "tombstone_reason": None,
        "alerted_at": None,
    }
    return "registered", {"event_id": event_id}


def _matches(exp, work_key, head):
    # Fail-closed (QA FAIL bb8a9bc): a missing/blank expected identity
    # never matches. Treating expected None as match-all let a
    # supersession declared without work_key/head tombstone on any
    # completing identity, contrary to the invariant above.
    expected_work_key = exp.get("expected_work_key")
    expected_head = exp.get("expected_head")
    if not isinstance(expected_work_key, str) \
            or not expected_work_key.strip():
        return False
    if not isinstance(expected_head, str) or not expected_head.strip():
        return False
    return expected_work_key.strip() == work_key \
        and expected_head.strip() == head


def _tombstone(exp, replacement_event_id, now):
    exp["state"] = TOMBSTONED
    exp["tombstoned_at"] = now
    exp["tombstone_reason"] = f"superseded_by:{replacement_event_id}"


def declare_supersession(registry, old_event_id, replacement_event_id,
                         work_key=None, head=None, status_seq=None,
                         now=None):
    """Declare that ``replacement_event_id`` replaces ``old_event_id``.

    If the replacement already completed with matching work_key/head,
    the old expectation is tombstoned immediately (exactly once).
    """
    validate_registry(registry)
    old_event_id = _require_text(old_event_id, "old_event_id")
    replacement_event_id = _require_text(replacement_event_id,
                                         "replacement_event_id")
    # Fail-closed (QA FAIL bb8a9bc): expected identity is mandatory;
    # declaring without it must not create a match-all tombstone.
    work_key = _require_text(work_key, "expected work_key")
    head = _require_text(head, "expected head")
    if old_event_id == replacement_event_id:
        raise ValueError("an expectation cannot supersede itself")
    if _check_seq(registry, status_seq):
        return "stale-ignored", {"event_id": old_event_id}
    old = registry["expectations"].get(old_event_id)
    if old is None:
        return "unknown-expectation", {"event_id": old_event_id}
    if old["state"] in TERMINAL_STATES:
        return "duplicate-blocked", {"event_id": old_event_id,
                                     "state": old["state"]}
    old["superseded_by"] = replacement_event_id
    old["expected_work_key"] = work_key
    old["expected_head"] = head
    replacement = registry["expectations"].get(replacement_event_id)
    if replacement is not None and replacement["state"] == COMPLETE:
        if _matches(old, replacement.get("work_key"),
                    replacement.get("head")):
            _tombstone(old, replacement_event_id, now)
            return "tombstoned", {"event_id": old_event_id,
                                  "superseded_by": replacement_event_id}
        return "replacement-mismatch", {
            "event_id": old_event_id,
            "superseded_by": replacement_event_id}
    return "supersession-declared", {
        "event_id": old_event_id, "superseded_by": replacement_event_id}


def complete_event(registry, event_id, outcome="complete", work_key=None,
                   head=None, status_seq=None, now=None):
    """Complete/fail an event; tombstone superseded expectations once.

    Only ``outcome="complete"`` tombstones, and only pending
    expectations whose ``superseded_by`` is this event and whose
    expected work_key/head match the completing event exactly.
    """
    validate_registry(registry)
    event_id = _require_text(event_id, "event_id")
    if outcome not in {COMPLETE, FAILED}:
        raise ValueError("outcome must be 'complete' or 'failed'")
    if _check_seq(registry, status_seq):
        return "stale-ignored", {"event_id": event_id, "tombstoned": []}
    exp = registry["expectations"].get(event_id)
    if exp is not None and exp["state"] in TERMINAL_STATES:
        return "duplicate-blocked", {"event_id": event_id,
                                     "state": exp["state"],
                                     "tombstoned": []}
    if exp is None:
        exp = {"event_id": event_id, "work_key": work_key, "head": head,
               "source": "replacement", "state": PENDING, "deadline": None,
               "superseded_by": None, "expected_work_key": None,
               "expected_head": None, "completed_at": None,
               "tombstoned_at": None, "tombstone_reason": None,
               "alerted_at": None}
        registry["expectations"][event_id] = exp
    if work_key is not None:
        exp["work_key"] = work_key
    if head is not None:
        exp["head"] = head
    exp["state"] = outcome
    exp["completed_at"] = now
    tombstoned = []
    if outcome == COMPLETE:
        for other in registry["expectations"].values():
            if other["state"] == PENDING \
                    and other.get("superseded_by") == event_id \
                    and _matches(other, exp.get("work_key"),
                                 exp.get("head")):
                _tombstone(other, event_id, now)
                tombstoned.append(other["event_id"])
    return outcome, {"event_id": event_id, "tombstoned": sorted(tombstoned)}


def _parse_instant(value, field):
    """Parse an ISO-8601 instant; naive/unparseable is fail-closed."""
    text = _require_text(value, field)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{field} must be ISO-8601 with offset") from None
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must carry a UTC offset")
    return parsed.astimezone(timezone.utc)


def due_alerts(registry, now):
    """Mark and return pending past-deadline expectations, once each.

    ``now`` and deadlines are ISO-8601 instants compared as instants,
    so mixed offsets (deadline +07:00, now Z) compare correctly
    instead of lexicographically. Naive or unparseable values are
    rejected fail-closed. Tombstoned/completed/failed expectations
    never alert.
    """
    validate_registry(registry)
    now = _require_text(now, "now")
    now_instant = _parse_instant(now, "now")
    alerts = []
    for exp in registry["expectations"].values():
        if exp["state"] == PENDING and exp.get("deadline") \
                and _parse_instant(exp["deadline"], "deadline") \
                <= now_instant and exp.get("alerted_at") is None:
            exp["alerted_at"] = now
            alerts.append(exp["event_id"])
    return sorted(alerts)


def snapshot(registry):
    validate_registry(registry)
    return json.dumps(registry, ensure_ascii=False, sort_keys=True)


def restore(text):
    registry = json.loads(text)
    return validate_registry(registry)


def save_registry(registry, path):
    validate_registry(registry)
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(snapshot(registry))
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def load_registry(path):
    """Return (registry, recovered). Missing file -> empty, recovered."""
    if not os.path.exists(path):
        return empty_registry(), True
    with open(path, encoding="utf-8") as handle:
        return restore(handle.read()), False


def dry_run():
    """Replay the 2026-12-25 stale manual expectation evidence."""
    registry = empty_registry()
    register_expectation(
        registry, "qa-reverdict-preview-capture-yavg-20261225-1902",
        work_key="qa:preview-capture:reverdict:v1",
        deadline="2026-12-25T23:44:00+07:00", source="manual",
        status_seq=100)
    declare_supersession(
        registry, "qa-reverdict-preview-capture-yavg-20261225-1902",
        "qa-reverdict-pr221-4aa838b-20261225-2010",
        work_key="qa:pr221:reverdict:v1", head="4aa838b", status_seq=101)
    decision, detail = complete_event(
        registry, "qa-reverdict-pr221-4aa838b-20261225-2010",
        outcome="complete", work_key="qa:pr221:reverdict:v1",
        head="4aa838b", status_seq=102,
        now="2026-12-25T20:25:27+07:00")
    alerts = due_alerts(registry, "2026-12-25T23:44:00+07:00")
    old = registry["expectations"][
        "qa-reverdict-preview-capture-yavg-20261225-1902"]
    result = {"decision": decision, "tombstoned": detail["tombstoned"],
              "old_state": old["state"], "alerts_at_old_deadline": alerts}
    assert old["state"] == TOMBSTONED and alerts == []
    return result


def checksum():
    payload = json.dumps(dry_run(), sort_keys=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--checksum", action="store_true")
    args = parser.parse_args(argv)
    if args.checksum:
        print(checksum())
        return 0
    if args.dry_run:
        print(json.dumps(dry_run(), ensure_ascii=False, sort_keys=True))
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
