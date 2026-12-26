#!/usr/bin/env python3
"""Canonical queue-recorded / alert gate for Lead automation (Issue #259).

The queue-recorded semantics ran only in the Lead-local runtime: a worker
ACKs future work with ``ACK QUEUE-RECORDED`` (parked behind a blocker,
e.g. the Rion canonical-docs queue ACK 8097915987), and until Lead
activates it at the recorded checkpoint nobody may alert, ping the
worker, take the work over, or raise a continuation incident for its
silence.  This module is that contract as a standalone, testable unit
(Lead ASSIGN 8098965865) so Platform/QA can wire it into the watchdog
later.  It is deterministic and read-only:

* ``parse_ack`` strictly parses one ``ACK QUEUE-RECORDED`` comment body
  into a record: ``state`` is always ``blocked`` (parked), with
  ``blocked_by``, ``activation_at`` (the ACK ``checkpoint``, or an
  explicit ``activation_at`` field) and ``deadline`` (``ttl_deadline``).
  Anything malformed raises :class:`QueueRecordedError` -- fail-closed,
  never a guessed record.
* ``evaluate`` decides for one record at one instant.  Before activation
  the decision is silence: no alert, no worker ping, no takeover, no
  continuation incident.  At/after activation the only action is one
  ``lead_activate_queue_recorded_work`` alert addressed to Lead; the
  worker is still never pinged by this gate.  A stale snapshot (STATUS
  seq below the caller's watermark, or an evaluation instant before the
  ACK was recorded) is rejected fail-closed instead of alerting.
* A persisted record dict is re-validated with the same fail-closed
  contract before any decision: bare strings where lists belong,
  empty/non-string list items, unsafe target paths, a zero or
  non-integer ``fence``, conflicting alias spellings
  (``ttl_deadline`` vs ``deadline``, ``activation_at`` vs
  ``activate_at`` -- in the ACK body too) and a tampered
  ``dedupe_key``/``fingerprint`` are malformed, never an alert.
* Duplicate ACKs are idempotent: ``record_ack`` keyed by ``work_key``
  returns the existing record for a replay with identical structured
  fields, and ``evaluate`` alerts at most once per dedupe key through
  the caller-persisted state.  A conflicting re-ACK under the same
  ``work_key`` (different event/activation/deadline/blocker) is
  rejected unless the caller passes ``supersede=True`` for a deliberate
  Lead amendment.

The caller persists the returned state (recorded ACKs, alerted keys,
STATUS watermark); the CLI does that only when ``--state-file`` is given
and ``--dry-run`` is not.  Every evaluation reports ``overhead_ms`` so
the gate's cost is a number, not a guess.  Acting on an alert (Lead
activating the queued work) stays Lead's job; this module never assigns
work and never writes to GitHub.
"""
from __future__ import annotations

import argparse
import copy
import datetime
import hashlib
import json
import re
import sys
import time
from pathlib import Path

ALERT_KIND = "lead_activate_queue_recorded_work"
PARKED_STATES = {"blocked", "queue-recorded", "parked"}
_HEADER_RE = re.compile(r"^\[(?P<role>[^\]\n]+)\]\s+ACK\s+QUEUE-RECORDED\b")
_FIELD_RE = re.compile(r"^(?P<key>[a-z][a-z0-9_]*):\s*(?P<value>\S.*?)\s*$")
_KNOWN_FIELDS = {
    "event_id", "work_key", "fence", "target_files", "ttl_deadline",
    "deadline", "checkpoint", "activation_at", "activate_at",
    "blocked_by", "state", "role", "recorded_at",
}
_REQUIRED_FIELDS = ("event_id", "work_key", "target_files", "blocked_by")


class QueueRecordedError(ValueError):
    """Malformed/stale queue-recorded input; fail-closed, do not alert."""


def _strip_quoted(body: str) -> list[str]:
    """Lines outside fenced code blocks and blockquotes.

    Structured fields quoted from another comment (fence or ``>``) must
    not be read as this ACK's own fields.
    """
    lines = []
    fence = None
    for line in body.splitlines():
        stripped = line.strip()
        marker = None
        if stripped.startswith("```"):
            marker = "```"
        elif stripped.startswith("~~~"):
            marker = "~~~"
        if fence is not None:
            if marker == fence:
                fence = None
            continue
        if marker is not None:
            fence = marker
            continue
        if stripped.startswith(">"):
            continue
        lines.append(line)
    return lines


def _parse_timestamp(raw, field: str) -> datetime.datetime:
    if not isinstance(raw, str) or not raw.strip():
        raise QueueRecordedError(f"missing_field:{field}")
    text = raw.strip()
    try:
        parsed = datetime.datetime.fromisoformat(
            text.replace("Z", "+00:00"))
    except ValueError:
        raise QueueRecordedError(f"malformed_field:{field}") from None
    if parsed.tzinfo is None:
        raise QueueRecordedError(f"naive_timestamp:{field}")
    return parsed


def _parse_list(raw, field: str) -> list[str]:
    text = str(raw or "").strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1].strip()
        if not text:
            return []
        items = [part.strip().strip("'\"") for part in text.split(",")]
    elif text:
        items = [text]
    else:
        items = []
    items = [item for item in items if item]
    if len(items) != len(set(items)):
        raise QueueRecordedError(f"duplicate_items:{field}")
    return items


def _check_target_files(target_files) -> None:
    for path in target_files:
        if (path.startswith("/") or "\\" in path
                or any(ord(char) < 32 for char in path)
                or ".." in Path(path).parts):
            raise QueueRecordedError(f"unsafe_target_file:{path}")


def _validate_str_list(raw, field: str) -> list[str]:
    """Strict list-of-non-empty-strings check for persisted records.

    A bare string is malformed here, never a one-item list: iterating
    ``blocked_by='gate-a'`` would silently split it into characters,
    and ``target_files='../outside.md'`` would bypass the unsafe-path
    check.  Empty/non-string items and duplicates are malformed too.
    """
    if not isinstance(raw, list):
        raise QueueRecordedError(f"malformed_field:{field}:not_a_list")
    items = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise QueueRecordedError(f"malformed_field:{field}:item")
        items.append(item.strip())
    if not items:
        raise QueueRecordedError(f"missing_field:{field}")
    if len(items) != len(set(items)):
        raise QueueRecordedError(f"duplicate_items:{field}")
    return items


def _resolve_alias_timestamp(values: dict, canonical: str, alias: str):
    """Resolve a canonical/alias timestamp pair, rejecting conflicts.

    Both spellings may appear only when they name the same instant;
    differing values are a conflicting field, never silently dropped
    in favour of one spelling (QA FAIL 8099585665 on PR #272).
    Returns the parsed datetime or ``None`` when neither is present.
    """
    parsed = {}
    for key in (canonical, alias):
        raw = values.get(key)
        if raw is not None and raw != "":
            parsed[key] = _parse_timestamp(raw, key)
    if len(parsed) == 2 and parsed[canonical] != parsed[alias]:
        raise QueueRecordedError(
            f"conflicting_field:{canonical}_vs_{alias}")
    return parsed.get(canonical) or parsed.get(alias)


def parse_ack(body) -> dict:
    """Parse one ``ACK QUEUE-RECORDED`` comment body into a record.

    Raises :class:`QueueRecordedError` on anything malformed: wrong
    header, missing/conflicting structured fields, naive or unparsable
    timestamps, empty ``blocked_by``/``target_files``, unsafe target
    paths, or a deadline that is not after activation.
    """
    if not isinstance(body, str) or not body.strip():
        raise QueueRecordedError("malformed_ack:empty_body")
    lines = _strip_quoted(body)
    header = next((line.strip() for line in lines if line.strip()), "")
    match = _HEADER_RE.match(header)
    if not match:
        raise QueueRecordedError("malformed_ack:header")
    role = match.group("role").strip()
    if not role:
        raise QueueRecordedError("malformed_ack:role")

    fields: dict[str, str] = {}
    for line in lines:
        field_match = _FIELD_RE.match(line.strip())
        if not field_match:
            continue
        key = field_match.group("key")
        if key not in _KNOWN_FIELDS:
            continue
        value = field_match.group("value").strip()
        if key in fields and fields[key] != value:
            raise QueueRecordedError(f"conflicting_field:{key}")
        fields[key] = value

    for key in _REQUIRED_FIELDS:
        if not fields.get(key):
            raise QueueRecordedError(f"missing_field:{key}")
    if "checkpoint" not in fields and not (
            fields.get("activation_at") or fields.get("activate_at")):
        raise QueueRecordedError("missing_field:checkpoint")
    if not (fields.get("ttl_deadline") or fields.get("deadline")):
        raise QueueRecordedError("missing_field:ttl_deadline")

    state_raw = fields.get("state", "blocked").strip().lower()
    if state_raw not in PARKED_STATES:
        raise QueueRecordedError(f"malformed_field:state:{state_raw}")

    fence = None
    if fields.get("fence"):
        try:
            fence = int(fields["fence"])
        except ValueError:
            raise QueueRecordedError("malformed_field:fence") from None
        if fence <= 0:
            raise QueueRecordedError("malformed_field:fence")

    target_files = _parse_list(fields["target_files"], "target_files")
    if not target_files:
        raise QueueRecordedError("missing_field:target_files")
    _check_target_files(target_files)

    blocked_by = _parse_list(fields["blocked_by"], "blocked_by")
    if not blocked_by:
        raise QueueRecordedError("missing_field:blocked_by")

    checkpoint = (_parse_timestamp(fields["checkpoint"], "checkpoint")
                  if fields.get("checkpoint") else None)
    # activation_at/activate_at and ttl_deadline/deadline are alias
    # pairs: both spellings present with different instants is a
    # conflicting field, not a silent win for one spelling.  An
    # explicit activation still overrides checkpoint (documented).
    activation_at = _resolve_alias_timestamp(
        fields, "activation_at", "activate_at") or checkpoint
    deadline = _resolve_alias_timestamp(fields, "ttl_deadline", "deadline")
    if deadline is None:
        raise QueueRecordedError("missing_field:ttl_deadline")
    if deadline <= activation_at:
        raise QueueRecordedError("malformed_field:deadline_not_after_activation")
    recorded_at = (_parse_timestamp(fields["recorded_at"], "recorded_at")
                   if fields.get("recorded_at") else None)

    record = {
        "role": role,
        "state": "blocked",
        "event_id": fields["event_id"],
        "work_key": fields["work_key"],
        "fence": fence,
        "target_files": target_files,
        "blocked_by": blocked_by,
        "checkpoint": checkpoint.isoformat() if checkpoint else None,
        "activation_at": activation_at.isoformat(),
        "deadline": deadline.isoformat(),
        "recorded_at": recorded_at.isoformat() if recorded_at else None,
    }
    record["dedupe_key"] = f"queue-recorded:{record['work_key']}"
    record["fingerprint"] = _fingerprint(record)
    return record


def _fingerprint(record: dict) -> str:
    canonical = {key: record.get(key) for key in (
        "role", "state", "event_id", "work_key", "fence", "target_files",
        "blocked_by", "activation_at", "deadline")}
    payload = json.dumps(canonical, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _validate_record(record) -> dict:
    """Re-validate a record dict (e.g. loaded from persisted state).

    Same fail-closed contract as :func:`parse_ack`: a persisted record
    is untrusted input, so every field is type-checked -- bare strings
    where lists belong, empty/non-string list items, unsafe target
    paths, a zero/non-integer ``fence``, conflicting alias spellings
    (``ttl_deadline`` vs ``deadline``, ``activation_at`` vs
    ``activate_at``) and a tampered ``dedupe_key``/``fingerprint`` are
    all malformed and must never reach an alert decision.
    """
    if not isinstance(record, dict):
        raise QueueRecordedError("malformed_record:not_a_dict")
    for key in ("role", "event_id", "work_key"):
        value = record.get(key)
        if not isinstance(value, str) or not value.strip():
            raise QueueRecordedError(f"missing_field:{key}")
    state_raw = record.get("state", "blocked")
    if not isinstance(state_raw, str) \
            or state_raw.strip().lower() not in PARKED_STATES:
        raise QueueRecordedError("malformed_field:state")
    fence = record.get("fence")
    if fence is not None and (isinstance(fence, bool)
                              or not isinstance(fence, int) or fence <= 0):
        raise QueueRecordedError("malformed_field:fence")
    blocked_by = _validate_str_list(record.get("blocked_by"), "blocked_by")
    target_files = _validate_str_list(
        record.get("target_files"), "target_files")
    _check_target_files(target_files)
    checkpoint = (_parse_timestamp(record["checkpoint"], "checkpoint")
                  if record.get("checkpoint") is not None else None)
    activation_at = _resolve_alias_timestamp(
        record, "activation_at", "activate_at") or checkpoint
    if activation_at is None:
        raise QueueRecordedError("missing_field:activation_at")
    deadline = _resolve_alias_timestamp(record, "deadline", "ttl_deadline")
    if deadline is None:
        raise QueueRecordedError("missing_field:deadline")
    if deadline <= activation_at:
        raise QueueRecordedError("malformed_field:deadline_not_after_activation")
    recorded_at = (_parse_timestamp(record["recorded_at"], "recorded_at")
                   if record.get("recorded_at") is not None else None)
    normalized = dict(record)
    normalized["role"] = record["role"].strip()
    normalized["event_id"] = record["event_id"].strip()
    normalized["work_key"] = record["work_key"].strip()
    normalized["state"] = "blocked"
    normalized["blocked_by"] = blocked_by
    normalized["target_files"] = target_files
    normalized["checkpoint"] = checkpoint.isoformat() if checkpoint else None
    normalized["activation_at"] = activation_at.isoformat()
    normalized["deadline"] = deadline.isoformat()
    normalized["recorded_at"] = recorded_at.isoformat() if recorded_at else None
    # Alias spellings are consumed into the canonical fields above.
    normalized.pop("activate_at", None)
    normalized.pop("ttl_deadline", None)
    dedupe_key = f"queue-recorded:{normalized['work_key']}"
    if record.get("dedupe_key") is not None \
            and record["dedupe_key"] != dedupe_key:
        raise QueueRecordedError("malformed_field:dedupe_key")
    normalized["dedupe_key"] = dedupe_key
    fingerprint = _fingerprint(normalized)
    if record.get("fingerprint") is not None \
            and record["fingerprint"] != fingerprint:
        raise QueueRecordedError("malformed_field:fingerprint")
    normalized["fingerprint"] = fingerprint
    return normalized


def _empty_state() -> dict:
    return {"records": {}, "alerted_keys": [], "status_seq_watermark": None}


def _coerce_state(state) -> dict:
    if state is None:
        return _empty_state()
    if not isinstance(state, dict):
        raise QueueRecordedError("malformed_state:not_a_dict")
    records = state.get("records", {})
    alerted = state.get("alerted_keys", [])
    watermark = state.get("status_seq_watermark")
    if not isinstance(records, dict) or not isinstance(alerted, list):
        raise QueueRecordedError("malformed_state:shape")
    if any(not isinstance(key, str) or not key.strip()
           for key in alerted):
        raise QueueRecordedError("malformed_state:alerted_keys")
    if watermark is not None and (isinstance(watermark, bool)
                                  or not isinstance(watermark, int)
                                  or watermark < 0):
        raise QueueRecordedError("malformed_state:status_seq_watermark")
    return {"records": copy.deepcopy(records),
            "alerted_keys": list(alerted),
            "status_seq_watermark": watermark}


def record_ack(state, ack, *, supersede: bool = False) -> dict:
    """Record one ACK (body string or parsed record) into ``state``.

    Idempotent: replaying an ACK with identical structured fields under
    the same ``work_key`` returns ``duplicate: True`` and changes
    nothing, even if the descriptive text was amended.  A conflicting
    re-ACK raises unless ``supersede=True`` (deliberate Lead amendment),
    which replaces the record and re-arms its activation alert.
    Inputs are not mutated.
    """
    record = parse_ack(ack) if isinstance(ack, str) else _validate_record(ack)
    new_state = _coerce_state(state)
    existing = new_state["records"].get(record["work_key"])
    if existing is not None:
        existing = _validate_record(existing)
        if existing["fingerprint"] == record["fingerprint"]:
            return {"record": existing, "duplicate": True,
                    "superseded": False, "state": new_state}
        if not supersede:
            raise QueueRecordedError(
                f"conflicting_ack:{record['work_key']}")
        new_state["alerted_keys"] = [
            key for key in new_state["alerted_keys"]
            if key != record["dedupe_key"]]
        new_state["records"][record["work_key"]] = record
        return {"record": record, "duplicate": False,
                "superseded": True, "state": new_state}
    new_state["records"][record["work_key"]] = record
    return {"record": record, "duplicate": False,
            "superseded": False, "state": new_state}


def evaluate(record, now, state=None, *, status_seq=None) -> dict:
    """Decide what a queue-recorded record means at instant ``now``.

    Pure: inputs are not mutated; persist ``result["state"]`` to keep
    the at-most-once alert and the STATUS watermark.  ``now`` may be a
    timezone-aware datetime or an ISO timestamp string.  Malformed
    records raise :class:`QueueRecordedError`; stale snapshots return a
    ``reject`` decision with no alert (fail-closed).
    """
    started = time.perf_counter()
    parsed = parse_ack(record) if isinstance(record, str) \
        else _validate_record(record)
    if isinstance(now, str):
        now = _parse_timestamp(now, "now")
    if not isinstance(now, datetime.datetime) or now.tzinfo is None:
        raise QueueRecordedError("naive_timestamp:now")
    if status_seq is not None and (isinstance(status_seq, bool)
                                   or not isinstance(status_seq, int)
                                   or status_seq < 0):
        raise QueueRecordedError("malformed_field:status_seq")
    new_state = _coerce_state(state)

    decision = {
        "action": "none",
        "alert": None,
        "alert_to": None,
        "ping_worker": False,
        "takeover_allowed": False,
        "continuation_incident": False,
        "reason": None,
        "record_state": "blocked",
        "role": parsed.get("role"),
        "event_id": parsed["event_id"],
        "work_key": parsed["work_key"],
        "blocked_by": list(parsed["blocked_by"]),
        "activation_at": parsed["activation_at"],
        "deadline": parsed["deadline"],
        "dedupe_key": parsed["dedupe_key"],
        "already_alerted": parsed["dedupe_key"] in new_state["alerted_keys"],
        "stale": False,
    }

    watermark = new_state["status_seq_watermark"]
    if status_seq is not None and watermark is not None \
            and status_seq < watermark:
        decision.update(action="reject", reason="stale_status_seq",
                        stale=True)
        return _finish(decision, new_state, started)
    if status_seq is not None:
        new_state["status_seq_watermark"] = max(
            status_seq, watermark or status_seq)

    if parsed.get("recorded_at"):
        recorded_at = _parse_timestamp(parsed["recorded_at"], "recorded_at")
        if now < recorded_at:
            decision.update(action="reject", reason="stale_evaluation_time",
                            stale=True)
            return _finish(decision, new_state, started)

    activation_at = _parse_timestamp(parsed["activation_at"], "activation_at")
    deadline = _parse_timestamp(parsed["deadline"], "deadline")
    if now < activation_at:
        decision["reason"] = "before_activation"
        decision["seconds_until_activation"] = int(
            (activation_at - now).total_seconds())
        return _finish(decision, new_state, started)

    decision["record_state"] = "activation_due"
    if decision["already_alerted"]:
        decision["reason"] = "already_alerted"
        return _finish(decision, new_state, started)

    decision.update(
        action="alert_lead",
        alert=ALERT_KIND,
        alert_to="lead",
        reason=("activation_and_deadline_passed" if now > deadline
                else "activation_due"),
    )
    new_state["alerted_keys"].append(parsed["dedupe_key"])
    return _finish(decision, new_state, started)


def _finish(decision: dict, state: dict, started: float) -> dict:
    decision["overhead_ms"] = round(
        (time.perf_counter() - started) * 1000, 3)
    decision["state"] = state
    return decision


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate one ACK QUEUE-RECORDED record.")
    parser.add_argument("--ack-file", required=True,
                        help="file containing the ACK comment body")
    parser.add_argument("--now", required=True,
                        help="evaluation instant, ISO timestamp with offset")
    parser.add_argument("--status-seq", type=int, default=None)
    parser.add_argument("--state-file", default=None,
                        help="persist gate state JSON here")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    state = None
    if args.state_file and Path(args.state_file).exists():
        try:
            state = json.loads(Path(args.state_file).read_text(
                encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(json.dumps({"action": "reject",
                              "reason": f"malformed_state_file:{exc}"}))
            return 2
    try:
        record = parse_ack(Path(args.ack_file).read_text(encoding="utf-8"))
        recorded = record_ack(state, record)
        decision = evaluate(recorded["record"], args.now, recorded["state"],
                            status_seq=args.status_seq)
    except (OSError, QueueRecordedError) as exc:
        print(json.dumps({"action": "reject", "reason": str(exc),
                          "ping_worker": False}))
        return 2
    decision["duplicate_ack"] = recorded["duplicate"]
    if args.state_file and not args.dry_run:
        Path(args.state_file).write_text(
            json.dumps(decision["state"], ensure_ascii=False, indent=1),
            encoding="utf-8")
    print(json.dumps(decision, ensure_ascii=False, indent=1))
    return 2 if decision["action"] == "reject" else 0


if __name__ == "__main__":
    sys.exit(main())
