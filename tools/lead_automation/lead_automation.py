#!/usr/bin/env python3
"""Lead automation: the single sanctioned path for Lead assignments/pings.

Why this exists (incident 22/12/2026): Dev-Platform stalled ~45 minutes on
slice B and ~20 minutes on slice A. The watchdog logic existed, but no
expectation was ever created for those assignments because creating one
depended on the Lead AI remembering a manual step. This program removes
that memory dependency:

1. `assign` / `ping` are the ONLY way Lead issues an assignment, decision
   or ping. Under one lock they (a) write watchdog expectations FIRST,
   (b) post the GitHub comment, (c) update STATUS #15, (d) emit the
   agent-status signal with a fresh distinguishing token, (e) verify and
   audit-log every step. If any step fails, the expectation stays and the
   watchdog alerts instead of the failure going silent.
2. `reconcile-status` is the safety net for any assignment that bypassed
   this program: it parses STATUS #15 role lines and auto-creates a
   heartbeat expectation for every active event_id that lacks one. The
   60-second Lead hook runs it (via `fetch-status-reconcile`, which skips
   reconcile entirely on a failed/invalid STATUS fetch instead of
   reconciling a stale cache) before the watchdog check, so a bypassed
   assignment is being watched within ~1 minute, not discovered by Hào.
   Retention rule (PR #153 QA matrix): reconcile NEVER auto-clears an
   expectation with source="assign" or "manual-expect" merely because
   its event is absent from STATUS -- that absence is exactly what an
   assign that failed before the STATUS step (or a stale STATUS body
   fetched before the assign) looks like. Such expectations clear only
   via `complete`, or when a STATUS body fresher than the assign's
   STATUS seq proves the event reached STATUS and then went terminal /
   the role moved to another event. Only source="reconcile-status"
   expectations auto-clear when their event is no longer active.
3. `complete` clears expectations after a verified DONE/verdict.
4. Idempotent assign (incident 22/12/2026 17:17-17:20+07, Issue #141):
   the singleton lock only stops *concurrent* Lead runs; two sequential
   runs assigned QA the same re-verdict twice under different event_ids,
   producing a duplicate CLAIM. `assign` therefore carries a machine-
   readable work-key (explicit `--work-key`, else derived
   role:issue:kind[:head]) stored on the expectations and appended to
   the role's STATUS line. Before any write, the guard checks both the
   expectation registry and the current STATUS body: an active
   assignment with the same work-key (or same role+issue+head) under a
   different event_id returns `duplicate_existing` with the existing
   event_id and posts no comment/STATUS/signal/token and overwrites no
   expectation. A fresh STATUS (seq newer than the existing assign's
   STATUS seq) proving the role terminal/idle, a genuinely different
   work-key, or a ping/retry under the *same* event_id is not blocked.

5. Reconcile stale-STATUS guard (incident 22/12/2026 18:22:55+07,
   Issue #141): a hook reconcile with a stale STATUS body (seq=270)
   deleted all 3 expectations of an assignment written at seq=271 and
   recreated an already-completed QA expectation, because reconcile
   had no monotonic-seq guard. The registry now carries a durable
   checkpoint (``reconcile_checkpoint.max_status_seq`` plus completed-
   event tombstones): reconcile with seq older than the newest
   assignment/expectation/checkpoint seq is a safe no-op (audit-logged,
   registry untouched), a completed event is never recreated by
   reconcile (only an explicit assign/expect re-arms the same
   event_id), and a stale HTTP 200 body never overwrites a fresher
   STATUS cache. Equal seq still reconciles (304 cache re-checks).

6. Semantic duplicate guard (incident 01:20+07 26/12/2026, Issue
   #141): two parallel Lead runs assigned Dev-Presentation the same
   PR #232 branch update under different event_id AND work_key, so
   the work-key guard (4) saw two different works. `assign` therefore
   also normalizes a semantic identity -- role + issue + action +
   target (PR/file/head) -- from `--action`/`--target` (or `--head`),
   stores it on the expectations and appends `sem:...` to the STATUS
   role line. An active assignment with the same semantic identity
   under a different event_id returns `duplicate_existing` however
   fresh its event_id/work_key look, and writes nothing. A ping under
   the same event_id, an explicit `--supersede`, a genuinely
   different target, and reuse after a fresher terminal STATUS are
   not blocked. A corrupt registry or invalid STATUS/action/target
   fails closed before any write, with the reason audit-logged.

7. STATUS seq regression recovery + canonical inbox (incident
   28/12/2026 11:21-11:55+07, STATUS seq=2247 vs checkpoint 2248):
   `assign` reserves/checkpoints the next seq BEFORE the comment step,
   so an assign that then fails at the comment step (the coordination
   inbox Issue #259 had just been locked at 2,500 comments) left the
   checkpoint one seq ahead of the published STATUS. The regression
   guard then refused every later assign under a different event_id --
   a permanent deadlock, with STATUS stale and no new assignment able
   to land. Two fail-safe rules close it without weakening the stale
   guard: (a) assign to a legacy locked inbox (#141/#259) is refused
   before any expectation/seq reservation, pointing at the canonical
   inbox Issue #315; (b) a one-seq gap is recoverable only when the
   registry proves the checkpointed seq was reserved but never
   published (expectations at that seq still in
   expectations_written/comment_posted, no STATUS-reached phase, no
   tombstone at/above it) -- the recovering assign writes
   known_max+1, never a seq at or below the checkpoint, and the
   failed event's expectations stay armed so the watchdog still
   alerts on it. Follow-up 28/12/2026 13:30+07 (assign Flex still
   refused after the one-seq fix merged): every seq in a bounded
   multi-seq gap must carry the same reserved-but-unpublished proof
   (repeated comment-step failures / same-event retries reserve
   successive seqs, and upsert now preserves the reservation
   history instead of overwriting it); a completed-event tombstone
   at the checkpoint is not publication proof (complete_event
   tombstones at the checkpoint max, whatever STATUS published),
   so it no longer blocks a fully proven gap. Dry-run assigns
   write no registry/checkpoint at all. Any other regression
   (unproven seq in the gap, published proof, corrupt registry)
   still fails closed with zero writes and a structured
   seq_regression_diagnostic (seq/checkpoint/gap/blockers/proven
   seqs/next_step) in the audit, the alert and the raised
   ValueError, plus a read-only `seq-regression-diagnostic` CLI
   Lead can run on the deployed registry without sharing secrets.
   Reconcile/fetch stale-STATUS skips also return a deduped
   `alert` payload so the hook/watchdog caller cannot stay silent
   about a regressed or stale STATUS.

8. Inbox rotation headroom (Issue #315, draft approved by Lead,
   waiver 28/12/2026): coordination inboxes lock at 2,500 comments
   (#141 and #259 both did, mid-assignment). Headroom is therefore
   measured, not guessed: warn at 2,000 comments, rotate at 2,300,
   with the measured comment rate and ETA to the 2,500 ceiling in
   every alert. Alerts name recipient, deadline and the single
   rotation owner, and dedupe per inbox+generation+level. Exactly
   one successor wins a generation (registry claim, idempotent for
   the winner, loser gets the winning successor). The canonical
   pointer carries generation+version; a stale-generation or
   wrong-version pointer fails closed. `assign` accepts an optional
   inbox preflight (comment count / locked / pointer): at/above the
   rotate threshold, locked, legacy, or stale pointer refuses
   before any expectation/seq reservation, so rotation happens
   before the ceiling instead of after a failed comment step.

Expectations live in the shared watchdog registry
(../lead-watchdog/expectations.json); the hook watchdog alerts after two
consecutive overdue polls (ACK 60s, first-progress/heartbeat 180-300s,
DONE/verdict per assignment). Silence therefore becomes an alert by
construction, not by an AI remembering to look.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import math
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = Path(os.environ.get("LEAD_AUTOMATION_HOME",
                           Path(__file__).resolve().parent))
WATCHDOG_DIR = BASE.parent / "lead-watchdog"
EXPECTATIONS = Path(os.environ.get(
    "LEAD_AUTOMATION_EXPECTATIONS", WATCHDOG_DIR / "expectations.json"))
AUDIT = BASE / "audit.jsonl"
LOCK = BASE / "lead-automation.lock"
TZ = dt.timezone(dt.timedelta(hours=7))

ROLE_LABEL = {
    "gameplay": "Dev-Gameplay", "presentation": "Dev-Presentation",
    "platform": "Dev-Platform", "qa": "QA", "content": "Character/Content",
    "flex": "Flex",
}
ROLE_KEY = {"gameplay": "g", "presentation": "p", "platform": "t",
            "qa": "q", "content": "c", "flex": "f"}
# Canonical coordination inbox. #141 locked 26/12/2026 and #259 locked
# 28/12/2026 (2,500 comments each); #315 is the successor inbox.
# Assigning into a locked inbox fails at the comment step AFTER the
# seq reservation, which poisoned the checkpoint (see point 7 above),
# so legacy inboxes are refused before any write.
CANONICAL_INBOX_ISSUE = 315
LEGACY_LOCKED_INBOX_ISSUES = frozenset({141, 259})
# Inbox rotation headroom (point 8): GitHub locks an issue at 2,500
# comments; warn early enough to plan, rotate while the old inbox can
# still carry the pointer comment to its successor.
INBOX_COMMENT_CEILING = 2500
INBOX_WARN_COMMENTS = 2000
INBOX_ROTATE_COMMENTS = 2300
INBOX_POINTER_VERSION = 1
ACTIVE_STATE_RE = re.compile(
    r"state:(assigned|working|claimed|blocked|needs-help|ready)",
    re.I)
# Terminal/idle states win over words like "awaiting" later in the state
# name (e.g. state:done-pr152-awaiting-qa-verdict is finished, not active).
TERMINAL_STATE_RE = re.compile(r"state:(idle|done|completed|closed)", re.I)

# --- role-busy lease + ping idempotency + fencing (Issue #141/#259) ---
# Pure gates (role_busy_gate/ping_gate/fence_check) plus the atomic
# registry wiring used by assign()/complete_event(): check-and-write
# happens under the same Locked() flock and is persisted with
# save_registry() before any GitHub write, so two concurrent Lead
# processes cannot both observe role_free / ping_allowed.
_KNOWN_EXPECTATION_STATES = ("assigned", "claimed", "working", "blocked",
                             "needs-help", "ready", "done")
_EVENT_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_ASSIGNMENT_KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+@-]{0,255}")
_HEAD_RE = re.compile(r"[0-9a-fA-F]{7,40}")
_MAX_EPOCH_S = 4102444800  # 2100-01-01 UTC; beyond = corrupt, not a time
_MAX_FENCE = 1000000000


def _strict_event_id(value) -> bool:
    """ASCII slug only: lone surrogates, control/non-ASCII, whitespace,
    empty and overlong event_ids are corrupt, never role_free (G1)."""
    return isinstance(value, str) and _EVENT_ID_RE.fullmatch(value) is not None


def _strict_assignment_key(value) -> bool:
    return (isinstance(value, str)
            and _ASSIGNMENT_KEY_RE.fullmatch(value) is not None)


def _strict_fence(value) -> bool:
    return (isinstance(value, int) and not isinstance(value, bool)
            and 1 <= value <= _MAX_FENCE)


def _strict_head(value) -> bool:
    """Exact/prefix hex head (7-40 hex chars), type-checked first so
    unhashable/wrong-typed heads reject instead of raising."""
    return isinstance(value, str) and _HEAD_RE.fullmatch(value) is not None


def _strict_epoch_s(value):
    """Finite epoch seconds as float, or None. Huge ints are rejected
    by range check BEFORE any float conversion, so ping_gate can
    never raise OverflowError on 10**400-style input (G2)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return float(value) if 0 <= value <= _MAX_EPOCH_S else None
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value) \
                or value < 0 or value > _MAX_EPOCH_S:
            return None
        return value
    return None


def role_busy_gate(active_expectations, role, event_id, supersede=False):
    """Pure: reject assignment when role has other active expectation.

    Fail-closed: any corrupt expectation (missing/wrong-typed
    role/event_id/state/fence, unknown role/state, surrogate/control
    event_id), a non-enum role, a malformed event_id, or a non-bool
    supersede is rejected with zero writes. Only ``supersede is True``
    supersedes, covering every active lease deterministically.
    """
    if not isinstance(active_expectations, list) \
            or not isinstance(role, str) or role not in ROLE_LABEL \
            or not _strict_event_id(event_id) \
            or not isinstance(supersede, bool):
        return {"ok": False, "reason": "invalid_input", "writes": 0}
    busy = []
    for e in active_expectations:
        if not isinstance(e, dict) \
                or not isinstance(e.get("role"), str) \
                or e.get("role") not in ROLE_LABEL \
                or not _strict_event_id(e.get("event_id")) \
                or e.get("state") not in _KNOWN_EXPECTATION_STATES \
                or ("fence" in e and not _strict_fence(e.get("fence"))):
            return {"ok": False, "reason": "corrupt_expectation",
                    "writes": 0}
        if e["role"] == role and e["event_id"] != event_id \
                and e["state"] != "done":
            busy.append(e["event_id"])
    if busy:
        if supersede:
            return {"ok": True, "reason": "supersede_audit_logged",
                    "superseded": busy, "writes": 1}
        return {"ok": False, "reason": "role_busy",
                "existing_event": busy[0], "existing_events": busy,
                "writes": 0}
    return {"ok": True, "reason": "role_free", "writes": 1}


def ping_gate(last_ping_at, now, cooldown_s=180):
    """Pure ping idempotency: duplicate within cooldown = zero write.

    Fail-closed: last_ping_at/now/cooldown must be finite, in range
    and (for last_ping_at) not in the future; bool/NaN/inf/negative/
    future/huge-int values reject zero-write, never raise, and
    retry_after_s stays within [0, cooldown_s].
    """
    now_s = _strict_epoch_s(now)
    cooldown = _strict_epoch_s(cooldown_s)
    if now_s is None or cooldown is None or cooldown > 86400:
        return {"ok": False, "reason": "invalid_time", "writes": 0}
    if cooldown < 180:
        return {"ok": False, "reason": "cooldown_too_small", "writes": 0}
    if last_ping_at is not None:
        last_s = _strict_epoch_s(last_ping_at)
        if last_s is None or last_s > now_s:
            return {"ok": False, "reason": "corrupt_last_ping",
                    "writes": 0}
        if now_s - last_s < cooldown:
            return {"ok": False, "reason": "ping_cooldown", "writes": 0,
                    "retry_after_s": cooldown - (now_s - last_s)}
    return {"ok": True, "reason": "ping_allowed", "writes": 1,
            "last_ping_at": now_s}


def _fencing_assignments(data: dict):
    """(assignments dict, corrupt?) from a registry dict.

    Absence is the only legacy path: a present ``fencing`` that is
    null/wrong-typed, carries unknown fields, or whose
    ``assignments`` is missing/null/wrong-typed is corrupt, never
    treated as absent (residual PR #255: present-null fencing must
    reject ``corrupt_fencing`` writes: 0, not reset generation 1).
    """
    if "fencing" not in data:
        return {}, False
    raw = data["fencing"]
    if not isinstance(raw, dict) or set(raw) - {"assignments"} \
            or not isinstance(raw.get("assignments"), dict):
        return {}, True
    return raw["assignments"], False


_FENCING_RECORD_FIELDS = {"generation", "event_id", "head",
                          "updated_at_epoch", "state"}


def _fencing_record_corrupt(rec) -> bool:
    """Record-level fencing corruption (QA FAIL PR #255 exact-head
    60c7b8e, F1): a present record must be a dict carrying only the
    known fields, a strict generation, a strict ASCII event_id, a
    None-or-hex head, a finite in-range updated_at_epoch when
    present, and state only ``completed`` (written by
    complete_event). Anything else -- junk/string record, string/
    bool/huge generation, corrupt event_id/head, unknown field --
    is corrupt and must reject zero-write, never be reset to
    generation 1 or bumped/overwritten."""
    if not isinstance(rec, dict) \
            or set(rec) - _FENCING_RECORD_FIELDS:
        return True
    if not _strict_fence(rec.get("generation")) \
            or not _strict_event_id(rec.get("event_id")) \
            or not (rec.get("head") is None
                    or _strict_head(rec.get("head"))):
        return True
    if "updated_at_epoch" in rec \
            and _strict_epoch_s(rec["updated_at_epoch"]) is None:
        return True
    if "state" in rec and rec["state"] != "completed":
        return True
    return False


def _role_lease_map(data: dict):
    if "role_leases" not in data:
        return {}, False
    raw = data["role_leases"]
    if not isinstance(raw, dict):
        return {}, True
    return raw, False


def fence_check(data: dict, *, assignment_key, event_id, fence=None,
                head=None, require_record=False) -> dict:
    """Authoritative generation check (F3/F7).

    Stale, future/unissued, malformed/bool/huge, missing-after-
    takeover (generation > 1), wrong-event and wrong-head fences all
    reject zero-write. A generation-1 record with no fence is the
    legacy pre-takeover path only; merge_fence_gate always requires
    an explicit fence + exact head + issued record.
    """
    if not isinstance(data, dict) \
            or not _strict_assignment_key(assignment_key) \
            or not _strict_event_id(event_id):
        return {"ok": False, "reason": "invalid_input", "writes": 0}
    if fence is not None and not _strict_fence(fence):
        return {"ok": False, "reason": "malformed_fence", "writes": 0}
    if head is not None and not _strict_head(head):
        return {"ok": False, "reason": "malformed_head", "writes": 0}
    assignments, corrupt = _fencing_assignments(data)
    if corrupt:
        return {"ok": False, "reason": "corrupt_fencing", "writes": 0}
    if assignment_key not in assignments:
        if require_record:
            return {"ok": False, "reason": "unissued_fence", "writes": 0}
        if fence is not None and fence != 1:
            return {"ok": False, "reason": "future_fence", "writes": 0}
        return {"ok": True, "reason": "fence_ok", "generation": 1,
                "writes": 0}
    rec = assignments[assignment_key]
    if _fencing_record_corrupt(rec):
        return {"ok": False, "reason": "corrupt_fencing", "writes": 0}
    generation = rec["generation"]
    if fence is None:
        if generation > 1 or require_record:
            return {"ok": False, "reason": "missing_fence", "writes": 0,
                    "generation": generation}
    elif fence < generation:
        return {"ok": False, "reason": "stale_fence", "writes": 0,
                "generation": generation}
    elif fence > generation:
        return {"ok": False, "reason": "future_fence", "writes": 0,
                "generation": generation}
    if rec["event_id"] != event_id:
        return {"ok": False, "reason": "wrong_event", "writes": 0,
                "generation": generation,
                "existing_event": rec["event_id"]}
    if head is not None:
        # An issued record with head null/missing proves no exact
        # head: never pass a merge/complete gate on fence+event
        # alone (QA FAIL PR #255 exact-head 13f952a, F7 residual).
        if rec.get("head") is None:
            return {"ok": False, "reason": "missing_record_head",
                    "writes": 0, "generation": generation}
        a, b = head.lower(), rec["head"].lower()
        if not (a.startswith(b) or b.startswith(a)):
            return {"ok": False, "reason": "wrong_head", "writes": 0,
                    "generation": generation}
    return {"ok": True, "reason": "fence_ok",
            "generation": generation, "writes": 0}


def merge_fence_gate(data: dict, *, assignment_key, event_id, fence,
                     head) -> dict:
    """Merge gate (F7): issued record + explicit fence + exact head.
    A PR-body trailer self-declaring a fence is never enough."""
    if fence is None or head is None:
        return {"ok": False, "reason": "missing_fence_or_head",
                "writes": 0}
    return fence_check(data, assignment_key=assignment_key,
                       event_id=event_id, fence=fence, head=head,
                       require_record=True)


def _record_fence(data: dict, *, assignment_key, event_id, head=None,
                  floor=0) -> int:
    """Persist generation for assignment_key; bump on takeover/new
    event, never churn on ping/amendment of the same event (F1/F2)."""
    assignments, _ = _fencing_assignments(data)
    rec = assignments.get(assignment_key)
    if isinstance(rec, dict) and rec.get("event_id") == event_id \
            and _strict_fence(rec.get("generation")):
        generation = max(rec["generation"], floor)
        keep_head = head or rec.get("head")
    elif isinstance(rec, dict) and _strict_fence(rec.get("generation")):
        generation = max(rec["generation"] + 1, floor)
        keep_head = head
    else:
        generation = max(1, floor)
        keep_head = head
    assignments = dict(assignments)
    assignments[assignment_key] = {
        "generation": generation, "event_id": event_id,
        "head": keep_head, "updated_at_epoch": now_epoch()}
    data["fencing"] = {"assignments": assignments}
    return generation


def claim_role_lease(data: dict, *, role, event_id, assignment_key,
                     supersede=False, head=None, now=None) -> dict:
    """Atomic-when-locked role lease claim; mutates ``data`` only on
    success. Caller must hold Locked() and save_registry() before
    any external write (assign does; atomic_claim_role_lease wraps
    lock+load+claim+save for other processes).

    Every argument is validated BEFORE any mutation/persist (QA
    FAIL PR #255 exact-head 13f952a, G1 residual): role must be a
    str in the ROLE_LABEL enum (unhashable list/dict included),
    event_id a strict ASCII slug, head None or exact/prefix hex.
    Any invalid argument returns deterministic ``invalid_input``
    with writes: 0 and ``data`` byte-for-byte unchanged -- never
    role_free, never TypeError/traceback, with or without an
    existing lease."""
    now_s = _strict_epoch_s(now_epoch() if now is None else now)
    if not isinstance(data, dict) or now_s is None \
            or not isinstance(role, str) or role not in ROLE_LABEL \
            or not _strict_event_id(event_id) \
            or not _strict_assignment_key(assignment_key) \
            or not isinstance(supersede, bool) \
            or not (head is None or _strict_head(head)):
        return {"ok": False, "reason": "invalid_input", "writes": 0}
    leases, corrupt = _role_lease_map(data)
    if corrupt:
        return {"ok": False, "reason": "corrupt_lease", "writes": 0}
    _assignments, _fence_corrupt = _fencing_assignments(data)
    if _fence_corrupt:
        return {"ok": False, "reason": "corrupt_fencing", "writes": 0}
    if assignment_key in _assignments \
            and _fencing_record_corrupt(_assignments[assignment_key]):
        # Record-level corrupt fencing rejects before any mutation:
        # a present null/wrong-typed record is corrupt, never
        # absent; never reset generation to 1, never bump/overwrite
        # the corrupt record (QA FAIL PR #255 exact-head 60c7b8e F1
        # + present-null residual).
        return {"ok": False, "reason": "corrupt_fencing", "writes": 0}
    lease = leases.get(role)
    if role in leases and (not isinstance(lease, dict)
                              or not _strict_event_id(lease.get("event_id"))
                              or ("fence" in lease
                                  and not _strict_fence(lease.get("fence")))):
        return {"ok": False, "reason": "corrupt_lease", "writes": 0}
    superseded = []
    floor = 0
    if lease is not None and lease["event_id"] != event_id:
        gate = role_busy_gate(
            [{"role": role, "event_id": lease["event_id"],
              "state": "working", "fence": lease.get("fence", 1)}],
            role, event_id, supersede=supersede)
        if not gate["ok"]:
            return {"ok": False, "reason": gate["reason"],
                    "existing_event": lease["event_id"],
                    "fence": lease.get("fence", 1), "writes": 0}
        superseded = gate.get("superseded", [])
        floor = int(lease.get("fence", 1)) + 1
    elif lease is not None:
        floor = int(lease.get("fence", 1))
    generation = _record_fence(data, assignment_key=assignment_key,
                               event_id=event_id, head=head, floor=floor)
    leases = dict(leases)
    leases[role] = {
        "event_id": event_id, "assignment_key": assignment_key,
        "fence": generation, "head": head,
        "last_ping_at": (lease.get("last_ping_at")
                         if lease is not None
                         and lease["event_id"] == event_id else None),
        "claimed_at_epoch": int(now_s)}
    data["role_leases"] = leases
    return {"ok": True,
            "reason": ("supersede_audit_logged" if superseded
                       else "role_free"),
            "superseded": superseded, "fence": generation,
            "generation": generation, "writes": 1}


def ping_role_lease(data: dict, *, role, event_id, now=None,
                    cooldown_s=180) -> dict:
    """Duplicate-ping gate against the persisted lease; mutates
    last_ping_at only when the ping is allowed."""
    leases, corrupt = _role_lease_map(data)
    if corrupt or not isinstance(role, str):
        return {"ok": False, "reason": "corrupt_lease", "writes": 0}
    lease = leases.get(role)
    if not isinstance(lease, dict) \
            or lease.get("event_id") != event_id:
        return {"ok": False, "reason": "no_lease", "writes": 0}
    gate = ping_gate(lease.get("last_ping_at"),
                     now_epoch() if now is None else now,
                     cooldown_s=cooldown_s)
    if gate["ok"]:
        leases = dict(leases)
        lease = dict(lease)
        lease["last_ping_at"] = gate["last_ping_at"]
        leases[role] = lease
        data["role_leases"] = leases
    return {**gate, "fence": lease.get("fence", 1)}


def atomic_claim_role_lease(**kwargs) -> dict:
    """Lock + load + claim + save: exactly one concurrent process
    wins the role lease; the loser gets role_busy zero-write (G3).
    Missing/unknown arguments reject ``invalid_input`` writes: 0
    before the lock, never TypeError; argument values are
    validated inside claim_role_lease before any persist, and the
    registry is saved only on success."""
    if not {"role", "event_id", "assignment_key"} <= set(kwargs) \
            or set(kwargs) - {"role", "event_id", "assignment_key",
                              "supersede", "head", "now"}:
        return {"ok": False, "reason": "invalid_input", "writes": 0}
    with Locked(blocking=True):
        data = load_registry()
        result = claim_role_lease(data, **kwargs)
        if result["ok"]:
            save_registry(data)
        return result


def atomic_ping_role_lease(**kwargs) -> dict:
    """Lock + load + ping-gate + save: duplicate concurrent pings
    collapse to one allowed ping, the rest ping_cooldown (G3).
    Missing/unknown arguments reject ``invalid_input`` writes: 0
    before the lock, never TypeError, mirroring
    atomic_claim_role_lease (QA FAIL PR #255 exact-head 60c7b8e,
    F2); the registry is saved only on success."""
    if not {"role", "event_id"} <= set(kwargs) \
            or set(kwargs) - {"role", "event_id", "now",
                              "cooldown_s"}:
        return {"ok": False, "reason": "invalid_input", "writes": 0}
    with Locked(blocking=True):
        data = load_registry()
        result = ping_role_lease(data, **kwargs)
        if result["ok"]:
            save_registry(data)
        return result


def _strict_text(value) -> bool:
    if not isinstance(value, str):
        return False
    return not any((0xD800 <= ord(ch) <= 0xDFFF)
                   or (ord(ch) < 0x20 and ch not in "\n\t")
                   or 0x7F <= ord(ch) <= 0x9F for ch in value)


def preflight_json_bytes(raw, *, allowed_fields=None,
                         max_bytes=65536, max_depth=32) -> dict:
    """Common input preflight: strict JSON, fail-closed.

    Rejects duplicate keys, lone surrogates, control chars, huge
    ints, NaN/Inf, deep nesting, wrong types, path alias/traversal
    string values and unknown top-level fields. Returns
    {ok, value} or {ok: False, reason, writes: 0}; never raises.
    """
    def reject(reason):
        return {"ok": False, "reason": reason, "writes": 0}
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) \
            or not isinstance(max_depth, int) \
            or isinstance(max_depth, bool) \
            or max_bytes < 0 or max_depth < 0 \
            or (allowed_fields is not None
                and (not isinstance(allowed_fields, (list, tuple, set))
                     or not all(isinstance(f, str)
                                for f in allowed_fields))):
        return reject("invalid_input")
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > max_bytes:
        return reject("invalid_input")
    try:
        text = bytes(raw).decode("utf-8", "strict")
    except Exception:
        return reject("invalid_utf8")
    if not _strict_text(text):
        return reject("control_or_surrogate")

    def no_dupes(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError("duplicate_key")
            obj[k] = v
        return obj

    def strict_int(token):
        if len(token.lstrip("-")) > 19:
            raise ValueError("huge_int")
        value = int(token)
        if abs(value) > 9223372036854775807:
            raise ValueError("huge_int")
        return value

    def strict_float(token):
        value = float(token)
        if math.isnan(value) or math.isinf(value):
            raise ValueError("non_finite")
        return value

    def bad_constant(_token):
        raise ValueError("non_finite")

    try:
        value = json.loads(text, object_pairs_hook=no_dupes,
                           parse_int=strict_int,
                           parse_float=strict_float,
                           parse_constant=bad_constant)
    except ValueError as e:
        return reject(str(e) if str(e) in (
            "duplicate_key", "huge_int", "non_finite") else "invalid_json")
    except Exception:
        return reject("invalid_json")

    def walk(node, depth):
        if depth > max_depth:
            return "deep_nesting"
        if isinstance(node, dict):
            for k, v in node.items():
                if not _strict_text(k):
                    return "control_or_surrogate"
                bad = walk(v, depth + 1)
                if bad:
                    return bad
        elif isinstance(node, list):
            for v in node:
                bad = walk(v, depth + 1)
                if bad:
                    return bad
        elif isinstance(node, str):
            if not _strict_text(node):
                return "control_or_surrogate"
            if "\\" in node or any(
                    seg in (".", "..") for seg in node.split("/")):
                return "path_traversal"
        elif isinstance(node, float):
            if math.isnan(node) or math.isinf(node):
                return "non_finite"
        elif isinstance(node, int) and not isinstance(node, bool):
            if abs(node) > 9223372036854775807:
                return "huge_int"
        return None

    bad = walk(value, 0)
    if bad:
        return reject(bad)
    if allowed_fields is not None:
        if not isinstance(value, dict):
            return reject("wrong_type")
        if set(value) - set(allowed_fields):
            return reject("unknown_field")
    return {"ok": True, "value": value, "writes": 0}



def now_epoch() -> int:
    return int(dt.datetime.now(TZ).timestamp())


def iso(epoch: int) -> str:
    return dt.datetime.fromtimestamp(epoch, TZ).isoformat(timespec="seconds")


def load_registry() -> dict:
    try:
        data = json.loads(EXPECTATIONS.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("expectations"), list):
            return data
    except Exception:
        pass
    return {"version": 1, "expectations": []}


def save_registry(data: dict) -> None:
    EXPECTATIONS.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="expectations.", dir=str(EXPECTATIONS.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
        os.replace(tmp, EXPECTATIONS)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


# Completed-event tombstones are bounded so the registry cannot grow
# without limit; event_ids are unique per assignment, so retaining the
# most recent few hundred completions covers every realistic stale body.
MAX_COMPLETED_TOMBSTONES = 200


def _checkpoint(data: dict) -> dict:
    """Sanitized reconcile checkpoint from a (possibly legacy) registry.

    Backward compatible: a registry written before the checkpoint
    existed, or with a corrupt checkpoint shape, derives the max seq
    from its expectations' assign/status-seen seqs. The guard check
    itself is O(1) (one int compare + dict lookups); the derivation
    scan runs only until the checkpoint is first persisted.
    """
    if not isinstance(data, dict):
        return {"max_status_seq": None, "completed_events": {}}
    raw = data.get("reconcile_checkpoint")
    max_seq = None
    completed: dict = {}
    if isinstance(raw, dict):
        if isinstance(raw.get("completed_events"), dict):
            completed = {str(k): v for k, v in
                         raw["completed_events"].items()
                         if (isinstance(v, int)
                             and not isinstance(v, bool)) or v is None}
        if isinstance(raw.get("max_status_seq"), int) \
                and not isinstance(raw.get("max_status_seq"), bool):
            max_seq = raw["max_status_seq"]
    # SR-1 (incident 02:02-02:12+07 23/12/2026, seq=352/353 vs assign
    # seq=354): the checkpoint is a floor, never a ceiling. A writer
    # that armed an expectation at a newer seq beside an older
    # checkpoint (or a registry restored/reset around it) must still
    # fence stale reconcile: known max is the max of checkpoint,
    # every expectation assign/status-seen seq, and tombstone seqs.
    # The registry is small (one entry per active event/kind), so
    # this scan is bounded; correctness beats the old O(1) hot path
    # that let seq=353 reconcile delete seq=354 expectations and
    # recreate an already-DONE event.
    expectations = data.get("expectations", [])
    if isinstance(expectations, list):
        for exp in expectations:
            if not isinstance(exp, dict):
                continue
            for field in ("assign_status_seq", "status_seen_seq"):
                value = exp.get(field)
                if isinstance(value, int) \
                        and not isinstance(value, bool) \
                        and (max_seq is None or value > max_seq):
                    max_seq = value
    for value in completed.values():
        if isinstance(value, int) and not isinstance(value, bool) \
                and (max_seq is None or value > max_seq):
            max_seq = value
    return {"max_status_seq": max_seq, "completed_events": completed}


def _store_checkpoint(data: dict, checkpoint: dict) -> None:
    completed = checkpoint["completed_events"]
    if len(completed) > MAX_COMPLETED_TOMBSTONES:
        # Dicts keep insertion order; drop the oldest tombstones.
        for event_id in list(completed)[:-MAX_COMPLETED_TOMBSTONES]:
            del completed[event_id]
    data["reconcile_checkpoint"] = checkpoint


def _tombstone(data: dict, event_id: str, seq) -> None:
    checkpoint = _checkpoint(data)
    checkpoint["completed_events"].pop(event_id, None)
    checkpoint["completed_events"][event_id] = seq
    if isinstance(seq, int) and (checkpoint["max_status_seq"] is None
                                 or seq > checkpoint["max_status_seq"]):
        checkpoint["max_status_seq"] = seq
    _store_checkpoint(data, checkpoint)


def audit(event: str, **fields) -> None:
    rec = {"at": iso(now_epoch()), "event": event, **fields}
    with open(AUDIT, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


class Locked:
    """Exclusive Lead-automation lock (HFA-1 singleton for assign/ping).

    reconcile uses non-blocking mode: if an assign is in flight, the hook
    skips this minute instead of racing the STATUS update.
    """

    def __init__(self, blocking: bool = True):
        self.blocking = blocking
        self.fh = None
        self.acquired = False

    def __enter__(self):
        BASE.mkdir(parents=True, exist_ok=True)
        self.fh = open(LOCK, "a+")
        flags = fcntl.LOCK_EX | (0 if self.blocking else fcntl.LOCK_NB)
        try:
            fcntl.flock(self.fh, flags)
            self.acquired = True
        except BlockingIOError:
            self.acquired = False
        return self

    def __exit__(self, *exc):
        if self.fh:
            if self.acquired:
                fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()
        return False


def upsert_expectation(data: dict, *, event_id, role, issue, kind, threshold_s,
                       last_trace_epoch=None, next_step="", source="assign",
                       lease_until_epoch=None, baseline_bell_id="",
                       assign_phase="", assign_status_seq=None,
                       comment_id=None, work_key=None, head=None,
                       semantic_key=None, action=None, target=None,
                       fence=1, assignment_key=None) -> dict:
    # Fail-closed on corrupt registry/args (QA FAIL PR #320): a
    # corrupt existing record must raise ValueError before any
    # mutation, never TypeError/AttributeError mid-preserve.
    if not isinstance(data, dict) \
            or not isinstance(data.get("expectations"), list) \
            or any(not isinstance(e, dict)
                   for e in data["expectations"]):
        raise ValueError("corrupt registry: expectations must be a "
                         "list of records")
    for _name, _val in (("event_id", event_id), ("role", role),
                        ("kind", kind), ("source", source),
                        ("assign_phase", assign_phase),
                        ("next_step", next_step),
                        ("baseline_bell_id", baseline_bell_id)):
        if not isinstance(_val, str):
            raise ValueError(f"corrupt upsert arg: {_name} must be str")
    for _name, _val in (("issue", issue),
                        ("threshold_s", threshold_s)):
        if not isinstance(_val, int) or isinstance(_val, bool) \
                or _val < 0:
            raise ValueError(
                f"corrupt upsert arg: {_name} must be a strict int")
    if assign_status_seq is not None and (
            not isinstance(assign_status_seq, int)
            or isinstance(assign_status_seq, bool)
            or assign_status_seq < 0):
        raise ValueError("corrupt upsert arg: assign_status_seq "
                         "must be a strict int or None")
    for _name, _val in (("last_trace_epoch", last_trace_epoch),
                        ("lease_until_epoch", lease_until_epoch)):
        if _val is not None and (isinstance(_val, bool)
                                 or not isinstance(_val, (int, float))
                                 or _val != _val
                                 or _val in (float("inf"),
                                             float("-inf"))):
            raise ValueError(
                f"corrupt upsert arg: {_name} must be finite")
    now = now_epoch()
    last_trace = int(last_trace_epoch or now)
    existing = next(
        (e for e in data["expectations"]
         if e.get("event_id") == event_id and e.get("kind") == kind),
        None)
    exps = [e for e in data["expectations"]
            if not (e.get("event_id") == event_id and e.get("kind") == kind)]
    exp = {
        "event_id": event_id, "role": role, "issue": int(issue), "kind": kind,
        "state": "working", "assigned_at_epoch": last_trace,
        "last_trace_epoch": last_trace, "last_trace_at": iso(last_trace),
        "threshold_s": int(threshold_s),
        "lease_until_epoch": int(lease_until_epoch or (last_trace + int(threshold_s))),
        "grace_s": 60,
        # Fencing generation issued by claim_role_lease; reconcile
        # must preserve it, never reset a bumped fence to 1 (F5).
        "fence": fence if _strict_fence(fence) else 1,
        "assignment_key": assignment_key,
        "baseline_bell_id": baseline_bell_id,
        "next": next_step, "source": source, "updated_at": iso(now),
        # Phase/seq prove whether an assign reached STATUS (retention
        # rule): expectations_written -> comment_posted -> status_updated
        # -> signal_emitted. assign_status_seq is the STATUS seq the
        # assign writes; a reconcile body with seq <= that value cannot
        # prove the event finished (it may predate the assign).
        "assign_phase": assign_phase,
        "assign_status_seq": assign_status_seq,
        "reserved_status_seqs": [],
        "reserved_status_seq_phases": {},
        "comment_id": comment_id,
        # Idempotency identity of the work (not of this attempt):
        # a second assign for the same work-key under a different
        # event_id is a duplicate, however fresh its event_id looks.
        "work_key": work_key,
        "head": head,
        # Semantic identity (role+issue+action+target): a second
        # assign for the same work under a different event_id AND
        # work_key is still a duplicate (PR #232 incident).
        "semantic_key": semantic_key,
        "action": action,
        "target": target,
    }
    if existing is not None:
        # A2 (Issue #259): ping/decision/amendment reuse of an event
        # must never reset the silence clock, the fence/generation,
        # or recorded progress.  A reconcile may only move
        # last_trace forward to a real trace it observed; it never
        # moves it backward or to "now" on its own.
        try:
            old_trace = int(existing.get("last_trace_epoch") or 0)
        except (TypeError, ValueError):
            old_trace = 0
        if source in ("ping", "decision", "amendment"):
            kept_trace = old_trace or last_trace
        else:
            kept_trace = max(old_trace, last_trace)
        exp["last_trace_epoch"] = kept_trace
        exp["last_trace_at"] = iso(kept_trace)
        try:
            exp["assigned_at_epoch"] = min(
                int(existing.get("assigned_at_epoch") or kept_trace),
                kept_trace)
        except (TypeError, ValueError):
            exp["assigned_at_epoch"] = kept_trace
        try:
            exp["fence"] = max(1, int(existing.get("fence") or 1))
        except (TypeError, ValueError):
            exp["fence"] = 1
        exp["generation"] = exp["fence"]
        try:
            exp["progress_rank"] = max(
                0, int(existing.get("progress_rank") or 0))
        except (TypeError, ValueError):
            exp["progress_rank"] = 0
        old_state = str(existing.get("state") or "")
        if old_state in ("claimed", "blocked", "needs-help", "done",
                         "completed", "closed", "handoff"):
            exp["state"] = old_state
        if existing.get("last_progress_fingerprint"):
            exp["last_progress_fingerprint"] = \
                existing["last_progress_fingerprint"]
        # Reservation proof must survive upserts that carry no phase/seq
        # (manual expect, reconcile recreation): erasing it turned a
        # proven reserved-but-unpublished gap into an unproven one and
        # re-deadlocked assign (28/12/2026 13:30+07). History is kept
        # so successive reservations by retries stay provable.
        _raw_reserved = existing.get("reserved_status_seqs")
        if _raw_reserved is not None and (
                not isinstance(_raw_reserved, list)
                or any(not isinstance(_v, int)
                       or isinstance(_v, bool) or _v < 0
                       for _v in _raw_reserved)):
            raise ValueError("corrupt expectation: "
                             "reserved_status_seqs must be a list "
                             "of strict ints")
        _raw_phases = existing.get("reserved_status_seq_phases")
        if _raw_phases is not None and (
                not isinstance(_raw_phases, dict)
                or any(not isinstance(_k, str) or not _k.isdigit()
                       or not isinstance(_v, str)
                       for _k, _v in _raw_phases.items())):
            raise ValueError("corrupt expectation: "
                             "reserved_status_seq_phases must map "
                             "seq strings to phase strings")
        _reserved = []
        for _v in (_raw_reserved or []):
            if _v not in _reserved:
                _reserved.append(_v)
        # Per-seq phase history (QA FAIL PR #320): the current phase
        # describes only the current assign_status_seq. A seq that
        # reached STATUS stays published proof forever; a later
        # pre-STATUS retry at a newer seq must not launder it into
        # reserved-but-unpublished proof.
        _phases = dict(_raw_phases or {})
        _old_seq = existing.get("assign_status_seq")
        _old_phase = existing.get("assign_phase")
        if isinstance(_old_seq, int) and not isinstance(_old_seq, bool):
            if _old_seq not in _reserved:
                _reserved.append(_old_seq)
            if isinstance(_old_phase, str) and _old_phase:
                _phases[str(_old_seq)] = _old_phase
        _seen = existing.get("status_seen_seq")
        if isinstance(_seen, int) and not isinstance(_seen, bool):
            _phases[str(_seen)] = "status_seen_in_reconcile"
        if assign_status_seq is not None:
            if assign_status_seq not in _reserved:
                _reserved.append(assign_status_seq)
            if assign_phase:
                _phases[str(assign_status_seq)] = assign_phase
        exp["reserved_status_seqs"] = _reserved[-32:]
        exp["reserved_status_seq_phases"] = {
            str(_v): _phases[str(_v)]
            for _v in exp["reserved_status_seqs"]
            if str(_v) in _phases}
        if not assign_phase and existing.get("assign_phase"):
            exp["assign_phase"] = existing["assign_phase"]
        if assign_status_seq is None and _old_seq is not None:
            exp["assign_status_seq"] = _old_seq
        exp["ack_rearmed"] = False
    if existing is None and assign_status_seq is not None:
        exp["reserved_status_seqs"] = [assign_status_seq]
        if assign_phase:
            exp["reserved_status_seq_phases"] = {
                str(assign_status_seq): assign_phase}
    exps.append(exp)
    data["expectations"] = exps
    return exp


def clear_expectations(data: dict, event_id: str, kind: str | None = None) -> int:
    before = len(data["expectations"])
    data["expectations"] = [
        e for e in data["expectations"]
        if not (e.get("event_id") == event_id
                and (kind is None or e.get("kind") == kind))]
    return before - len(data["expectations"])


def parse_status(body: str) -> dict:
    """Parse STATUS #15: seq, role tokens, per-role active event/last_trace."""
    out = {"seq": None, "tokens": {}, "roles": {}, "updated": None}
    mu = re.search(r"^updated:\s*(\S+)", body or "", re.M)
    if mu:
        out["updated"] = mu.group(1)
    # Flex token f= sits between c= and l=; legacy STATUS without f=
    # still parses with f=0 so pre-Flex bodies never fail closed.
    m = re.search(r"agent-status:\s*seq=(\d+)\s+g=(\d+)\s+p=(\d+)\s+t=(\d+)\s+q=(\d+)\s+c=(\d+)(?:\s+f=(\d+))?\s+l=(\d+)",
                  body or "")
    if m:
        out["seq"] = int(m.group(1))
        out["tokens"] = {
            "g": int(m.group(2)), "p": int(m.group(3)),
            "t": int(m.group(4)), "q": int(m.group(5)),
            "c": int(m.group(6)),
            "f": int(m.group(7)) if m.group(7) is not None else 0,
            "l": int(m.group(8)),
        }
    label_to_role = {v: k for k, v in ROLE_LABEL.items()}
    for line in (body or "").splitlines():
        for label, role in label_to_role.items():
            if line.startswith(label + ":"):
                ev = re.search(r"event_id:([A-Za-z0-9._-]+)", line)
                lt = re.search(r"last_trace:([0-9T:+-]+)", line)
                iss = re.search(r"(?:assigned|ready):#(\d+)", line)
                wk = re.search(r"work_key:([A-Za-z0-9._:/-]+)", line)
                hd = re.search(r"(?:^|[;\s])head:([0-9a-fA-F]{7,40})", line)
                sem = re.search(r"(?:^|[;\s])sem:([A-Za-z0-9._:/+@-]+)", line)
                fen = re.search(r"(?:^|[;\s])fence:(\d{1,9})(?:[;\s]|$)", line)
                out["roles"][role] = {
                    "line": line,
                    "active": bool(ACTIVE_STATE_RE.search(line))
                    and not TERMINAL_STATE_RE.search(line),
                    "event_id": ev.group(1) if ev else None,
                    "issue": int(iss.group(1)) if iss else None,
                    "last_trace": lt.group(1) if lt else None,
                    "work_key": wk.group(1) if wk else None,
                    "head": hd.group(1) if hd else None,
                    "semantic_key": sem.group(1) if sem else None,
                    "fence": int(fen.group(1)) if fen else None,
                }
    return out


def valid_status_body(body) -> bool:
    """True only if body parses as a STATUS: seq plus a role line.

    QA FAIL round 2 PR #153: a 200 whose .body was garbage (or a
    truncated STATUS missing seq/role lines) still overwrote the cache
    and reconciled, clearing reconcile-status expectations. Anything
    that does not parse as STATUS must be treated like an invalid
    body: skip reconcile, keep cache+ETag (fail toward alerting).
    """
    if not isinstance(body, str) or not body.strip():
        return False
    st = parse_status(body)
    return st["seq"] is not None and bool(st["roles"])


TOKEN_KEYS = ("g", "p", "t", "q", "c", "f", "l")
_MAX_TOKEN = 10 ** 12


def preserved_token_map(st, role, token) -> dict:
    """Full STATUS/signal token map preserving other active roles.

    Token-preservation invariant (incident 27/12/2026 seq1754-1756):
    assign/ping for one role must never zero another role's nonzero
    token. The coordinator defaults missing keys to 0, so the helper
    -- the single sanctioned assign path -- always passes the complete
    map read from the current STATUS, with only the target role's key
    replaced by its fresh token. Malformed input (missing field,
    wrong type, bool, negative, oversized) raises ValueError so the
    caller fails closed before any expectation/GitHub write; a parse
    failure must never turn an active token into 0.
    """
    if not isinstance(st, dict) or role not in ROLE_KEY:
        raise ValueError("token preservation: invalid status/role")
    seq = st.get("seq")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        raise ValueError("token preservation: malformed seq")
    tokens = st.get("tokens")
    # Legacy token maps predate Flex and lack "f"; treat missing f as 0
    # instead of failing closed, but any other missing/extra key fails.
    if not isinstance(tokens, dict) or not (
            set(tokens) == set(TOKEN_KEYS)
            or set(tokens) == set(TOKEN_KEYS) - {"f"}):
        raise ValueError("token preservation: missing token fields")
    tokens = {**tokens, "f": tokens.get("f", 0)}
    for k in TOKEN_KEYS:
        v = tokens[k]
        if isinstance(v, bool) or not isinstance(v, int) \
                or v < 0 or v > _MAX_TOKEN:
            raise ValueError(f"token preservation: malformed token {k}")
    if isinstance(token, bool) or not isinstance(token, int) \
            or token <= 0 or token > _MAX_TOKEN:
        raise ValueError("token preservation: malformed new token")
    out = {k: tokens[k] for k in TOKEN_KEYS}
    out[ROLE_KEY[role]] = token
    return out


def _validated_agent_status_tokens(seq, tokens) -> dict:
    """Full token map for STATUS/signal formatting, fail-closed.

    Legacy maps predate Flex and lack "f" (treated as 0, Flex idle);
    any other missing/extra key, bool, negative or oversized value
    raises ValueError so a formatter can never silently drop or zero
    an active role token (token f incident, 28-29/12/2026: the
    deployed stage2 coordinator template omitted f= entirely, so the
    Flex hook never woke on f).
    """
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        raise ValueError("agent-status format: malformed seq")
    if not isinstance(tokens, dict) or not (
            set(tokens) == set(TOKEN_KEYS)
            or set(tokens) == set(TOKEN_KEYS) - {"f"}):
        raise ValueError("agent-status format: missing token fields")
    full = {**tokens, "f": tokens.get("f", 0)}
    for k in TOKEN_KEYS:
        v = full[k]
        if isinstance(v, bool) or not isinstance(v, int) \
                or v < 0 or v > _MAX_TOKEN:
            raise ValueError(f"agent-status format: malformed token {k}")
    return {k: full[k] for k in TOKEN_KEYS}


def format_agent_status_line(seq, tokens) -> str:
    """Canonical STATUS header line, Flex token included.

    Single template every STATUS writer must use (the deployed
    coordinator's update_status included): f=<nonzero> while Flex is
    assigned, f=0 while Flex is idle, other tokens unchanged.
    """
    full = _validated_agent_status_tokens(seq, tokens)
    return (f"agent-status: seq={seq} g={full['g']} p={full['p']} "
            f"t={full['t']} q={full['q']} c={full['c']} "
            f"f={full['f']} l={full['l']}")


def format_signal_title(seq, tokens) -> str:
    """Canonical agent-status signal commit title, Flex included."""
    full = _validated_agent_status_tokens(seq, tokens)
    return (f"agent-status s{seq} g={full['g']} p={full['p']} "
            f"t={full['t']} q={full['q']} c={full['c']} "
            f"f={full['f']} l={full['l']}")


_AGENT_STATUS_LINE_RE = re.compile(
    r"^agent-status:\s*seq=\d+\s+g=\d+\s+p=\d+\s+t=\d+\s+"
    r"q=\d+\s+c=\d+(?:\s+f=\d+)?\s+l=\d+\s*$", re.M)


def rewrite_agent_status_line(body, seq, tokens) -> str:
    """STATUS body with its header rewritten by the canonical template.

    Matches a legacy header without f= as well as the current one, so
    the first write after syncing this formatter repairs a body that
    still lacks the Flex token. A body with no agent-status header
    raises ValueError (fail closed, never append a second header).
    """
    if not isinstance(body, str) or not _AGENT_STATUS_LINE_RE.search(body):
        raise ValueError("agent-status format: no header line to rewrite")
    return _AGENT_STATUS_LINE_RE.sub(
        format_agent_status_line(seq, tokens), body, count=1)


# Sources reconcile must never auto-clear on mere STATUS absence.
PROTECTED_SOURCES = {"assign", "manual-expect"}
# Phases proving the assign's STATUS write happened.
STATUS_REACHED_PHASES = {"status_updated", "signal_emitted",
                         "status_seen_in_reconcile"}


def _assign_proven_finished(exp: dict, st: dict) -> bool:
    """True only if fresh STATUS proves an assign reached STATUS, then ended.

    Requires: phase proves the STATUS step (or a prior reconcile saw the
    event active in STATUS), the reconcile body's seq is strictly newer
    than the assign's STATUS seq (a stale body fetched before the assign
    has seq <= assign_status_seq and proves nothing), and the role line
    is present showing terminal or a different event. Legacy assign
    expectations without phase/seq are never proven finished here; Lead
    clears them with `complete` (fail toward alerting, not silence).
    """
    if exp.get("assign_phase") not in STATUS_REACHED_PHASES:
        return False
    assign_seq = exp.get("assign_status_seq")
    if assign_seq is None:
        assign_seq = exp.get("status_seen_seq")
    if assign_seq is None or st.get("seq") is None:
        return False
    if int(st["seq"]) <= int(assign_seq):
        return False
    info = st["roles"].get(exp.get("role"))
    if not info:
        return False
    if info["active"] and info["event_id"] == exp.get("event_id"):
        return False
    # Only positive proof counts: role terminal/idle, or active on a
    # different event. An unknown/missing state (or active with no
    # event_id) is malformed STATUS, not proof of finishing -- retain
    # and let the watchdog alert (QA FAIL round 2 PR #153).
    if TERMINAL_STATE_RE.search(info["line"]):
        return True
    return bool(info["active"] and info["event_id"]
                and info["event_id"] != exp.get("event_id"))


def reconcile(body: str, *, now: int | None = None,
              heartbeat_threshold_s: int = 300) -> dict:
    """Auto-create missing expectations from STATUS; clear finished ones.

    Retention: source="assign"/"manual-expect" (and unknown sources) are
    never cleared because their event is absent from STATUS; see
    _assign_proven_finished. Only source="reconcile-status" auto-clears
    when inactive. `cleared` lists each event once.

    Stale-STATUS guard (REC-1, incident 18:22:55 seq=270 vs assignment
    seq=271): a body whose seq is older than the newest seq already
    known (checkpoint / assignment / expectation) is a safe no-op --
    it deletes nothing and recreates nothing, however active its role
    lines look. A body without a seq proves nothing either. Equal seq
    is the same STATUS re-checked (304 cache) and reconciles normally.
    Completed events are tombstoned in the checkpoint and are never
    recreated here; only an explicit assign/expect re-arms an event_id.
    """
    now = int(now or now_epoch())
    st = parse_status(body)
    active_events = {}
    for role, info in st["roles"].items():
        if info["active"] and info["event_id"]:
            active_events[info["event_id"]] = (role, info)
    with Locked(blocking=False) as lock:
        if not lock.acquired:
            return {"skipped": "assign_in_flight", "created": [], "cleared": []}
        data = load_registry()
        checkpoint = _checkpoint(data)
        known_max = checkpoint["max_status_seq"]
        if st["seq"] is None or (known_max is not None
                                 and st["seq"] < known_max):
            # Fail toward alerting: keep every expectation, create
            # none, leave the registry byte-for-byte untouched.
            audit("reconcile_stale_status_skipped", seq=st["seq"],
                  known_max_status_seq=known_max,
                  active_events=sorted(active_events))
            return {"skipped": "stale_status_seq", "created": [],
                    "cleared": [], "seq": st["seq"],
                    "known_max_status_seq": known_max,
                    "alert": _stale_status_alert(st["seq"], known_max, data),
                    "active_events": sorted(active_events)}
        created, cleared = [], []
        known = {(e.get("event_id"), e.get("kind")) for e in data["expectations"]}
        for event_id, (role, info) in active_events.items():
            if event_id in checkpoint["completed_events"]:
                continue  # tombstoned: never recreate a completed event
            if not any(ev == event_id for ev, _ in known):
                last_trace = now
                if info["last_trace"]:
                    try:
                        last_trace = int(dt.datetime.fromisoformat(
                            info["last_trace"]).timestamp())
                    except Exception:
                        pass
                # F5: a bumped fence (lease/fencing record/STATUS)
                # is never reset to 1 by reconcile upsert.
                _leases, _lease_corrupt = _role_lease_map(data)
                _assigns, _fence_corrupt = _fencing_assignments(data)
                _key = info.get("semantic_key") or info.get("work_key")
                if _fence_corrupt or _lease_corrupt or (
                        _key is not None and _key in _assigns
                        and _fencing_record_corrupt(_assigns[_key])):
                    # Present null/corrupt fencing (or lease) is
                    # never absent: do not recreate an expectation
                    # at generation 1 over it (residual PR #255).
                    audit("reconcile_corrupt_fencing_skipped",
                          event_id=event_id, role=role,
                          assignment_key=_key)
                    continue
                _known_fence = max(
                    [f for f in (info.get("fence"),
                                 (_leases.get(role) or {}).get("fence")
                                 if (_leases.get(role) or {}).get(
                                     "event_id") == event_id else None,
                                 (_assigns.get(_key) or {}).get(
                                     "generation") if _key else None)
                     if _strict_fence(f)] or [1])
                exp = upsert_expectation(
                    data, event_id=event_id, role=role,
                    issue=info["issue"] or 0, kind="heartbeat",
                    threshold_s=heartbeat_threshold_s,
                    last_trace_epoch=last_trace, source="reconcile-status",
                    next_step="auto-created by reconcile: verify GitHub, "
                              "ping distinct token and report Hao if silent",
                    work_key=info.get("work_key"), head=info.get("head"),
                    semantic_key=info.get("semantic_key"),
                    fence=_known_fence, assignment_key=_key)
                # SR-1: record the seq that proved this event active,
                # so a later body at/below it cannot clear the
                # expectation merely by omitting the event.
                exp["status_seen_seq"] = st["seq"]
                exp["assign_phase"] = "status_seen_in_reconcile"
                created.append(event_id)
        changed = bool(created)
        # Seeing an assign event active in STATUS proves it reached
        # STATUS; record that so a later fresher terminal STATUS can
        # clear it even if the assign died at the signal step.
        for exp in data["expectations"]:
            if (exp.get("source") in ("assign", "reconcile-status")
                    and exp.get("event_id") in active_events
                    and st.get("seq") is not None):
                if exp.get("assign_phase") not in STATUS_REACHED_PHASES:
                    exp["assign_phase"] = "status_seen_in_reconcile"
                    changed = True
                if exp.get("status_seen_seq") != st["seq"]:
                    exp["status_seen_seq"] = st["seq"]
                    changed = True
        # Decide per event (all kinds together), cleared listed once.
        by_event: dict[str, list[dict]] = {}
        for exp in data["expectations"]:
            by_event.setdefault(exp.get("event_id"), []).append(exp)
        for event_id, exps in by_event.items():
            if event_id in active_events:
                continue
            sources = {e.get("source") for e in exps}
            if sources == {"reconcile-status"}:
                # SR-1: absence alone at/below the seq that last saw
                # the event active proves nothing (stale/truncated
                # body). Clear only on a strictly fresher seq, or
                # positive proof in this body: the role is terminal
                # or active on a different event.
                seen = [e.get("status_seen_seq") or e.get("assign_status_seq")
                        for e in exps]
                seen_max = max([s for s in seen if isinstance(s, int)],
                               default=None)
                info = st["roles"].get(exps[0].get("role")) or {}
                positive = bool(
                    TERMINAL_STATE_RE.search(info.get("line") or "")
                    or (info.get("active") and info.get("event_id")
                        and info.get("event_id") != event_id))
                if positive or seen_max is None or st["seq"] > seen_max:
                    cleared.append(event_id)
            elif sources <= PROTECTED_SOURCES | {"reconcile-status"} and all(
                    e.get("source") == "reconcile-status"
                    or _assign_proven_finished(e, st) for e in exps):
                # Every protected expectation proven finished on fresh
                # STATUS (manual-expect has no phase/seq, so it blocks
                # this and only `complete` clears it).
                if any(e.get("source") in PROTECTED_SOURCES for e in exps):
                    cleared.append(event_id)
            # Unknown sources: retain (fail toward alerting).
        for event_id in cleared:
            clear_expectations(data, event_id)
            _tombstone(data, event_id, st["seq"])
        # Persist the monotonic checkpoint (durable across restart,
        # REC-4) even when nothing was created/cleared, so a later
        # stale body is recognized from the checkpoint alone.
        checkpoint = _checkpoint(data)
        if checkpoint["max_status_seq"] is None \
                or st["seq"] > checkpoint["max_status_seq"]:
            checkpoint["max_status_seq"] = st["seq"]
            changed = True
        if data.get("reconcile_checkpoint") != checkpoint:
            _store_checkpoint(data, checkpoint)
            changed = True
        if created or cleared or changed:
            save_registry(data)
        if created or cleared:
            audit("reconcile", created=created, cleared=cleared, seq=st["seq"])
        return {"created": created, "cleared": cleared, "seq": st["seq"],
                "known_max_status_seq": checkpoint["max_status_seq"],
                "active_events": sorted(active_events)}


def _default_status_fetcher(url: str, etag: str):
    """GET url with If-None-Match; return (http_code, headers, body_bytes).

    Network failure is code 000, never an exception to the hook.
    """
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        **({"If-None-Match": etag} if etag else {}),
    })
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read() if e.fp else b""
    except Exception:
        return 0, {}, b""


def fetch_status_and_reconcile(url: str, cache_file, etag_file, *,
                               fetcher=None, now: int | None = None) -> dict:
    """Fetch STATUS body conditionally; reconcile only on a fresh body.

    PR #153 matrix F2: fetch error (403/429/5xx/000) or 200 with an
    empty/invalid body skips reconcile entirely and leaves cache+ETag
    byte-for-byte unchanged -- reconciling the stale cache is what
    deleted armed expectations. A 200 .body (or a 304 cache) that does
    not parse as STATUS (seq + role line) is invalid the same way.
    304+valid cache reconciles the cache (the server just confirmed it
    fresh); 304 without cache skips. 200 valid STATUS updates
    cache+ETag, then reconciles the new body exactly once.
    Fail-open: always returns a payload dict for the hook to log; the
    watchdog still evaluates existing expectations either way.
    """
    cache_file, etag_file = Path(cache_file), Path(etag_file)
    etag = ""
    try:
        etag = etag_file.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    fetch = fetcher or _default_status_fetcher
    try:
        code, headers, raw = fetch(url, etag)
    except Exception as e:  # a broken fetcher must not kill the hook
        return {"source": "lead_automation_reconcile",
                "skipped": "fetch_failed", "http_code": 0,
                "error": repr(e)[:200]}
    code = int(code or 0)
    headers = {str(k).lower(): v for k, v in (headers or {}).items()}
    if code == 200:
        body = None
        try:
            parsed = json.loads(raw.decode("utf-8") if isinstance(raw, bytes)
                                else raw)
            if isinstance(parsed, dict) and isinstance(parsed.get("body"), str) \
                    and parsed["body"].strip():
                body = parsed["body"]
        except Exception:
            body = None
        if body is None or not valid_status_body(body):
            # Non-empty .body that is not a STATUS (garbage/truncated)
            # is invalid too: never overwrite cache or reconcile it.
            return {"source": "lead_automation_reconcile",
                    "skipped": "invalid_200_body", "http_code": 200,
                    "reason": "body_not_valid_status"}
        try:
            cached_seq = parse_status(
                cache_file.read_text(encoding="utf-8"))["seq"]
        except Exception:
            cached_seq = None
        body_seq = parse_status(body)["seq"]
        if cached_seq is not None and body_seq is not None \
                and body_seq < cached_seq:
            # A stale 200 body must not regress the cache (or ETag)
            # to an older STATUS; reconcile's seq guard is the second
            # layer, this keeps the cache itself monotonic (REC-1).
            return {"source": "lead_automation_reconcile",
                    "skipped": "stale_status_seq", "http_code": 200,
                    "seq": body_seq, "known_max_status_seq": cached_seq,
                    "alert": _stale_status_alert(body_seq, cached_seq)}
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(cache_file.suffix + ".tmp")
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, cache_file)
        new_etag = headers.get("etag", "")
        if new_etag:
            etag_file.write_text(new_etag, encoding="utf-8")
        elif etag_file.exists():
            # New body without an ETag: the old ETag no longer matches
            # the cache, keeping it would 304 against the wrong body.
            etag_file.unlink()
        result = reconcile(body, now=now)
        return {"source": "lead_automation_reconcile", "http_code": 200,
                "reconciled": True, **result}
    if code == 304:
        try:
            cached = cache_file.read_text(encoding="utf-8")
        except Exception:
            cached = ""
        if not cached.strip():
            return {"source": "lead_automation_reconcile",
                    "skipped": "status_body_unavailable", "http_code": 304}
        if not valid_status_body(cached):
            # A garbage cache must not be reconciled on every 304.
            return {"source": "lead_automation_reconcile",
                    "skipped": "invalid_cached_status", "http_code": 304,
                    "reason": "cache_not_valid_status"}
        result = reconcile(cached, now=now)
        return {"source": "lead_automation_reconcile", "http_code": 304,
                "reconciled": True, **result}
    return {"source": "lead_automation_reconcile",
            "skipped": "fetch_failed", "http_code": code}


def coordinator():
    sys.path.insert(0, os.environ.get(
        "LEAD_COORDINATOR_DIR",
        str(BASE.parent / "stage2-workorder-2026-12-21")))
    import coordinator as coord  # noqa: PLC0415
    return coord


def _mark_assign_phase(event_id: str, phase: str, *,
                       comment_id=None) -> None:
    """Persist assign progress on its expectations (retention proof)."""
    data = load_registry()
    expectations = data.get("expectations") \
        if isinstance(data, dict) else None
    if not isinstance(expectations, list):
        return
    for exp in expectations:
        if isinstance(exp, dict) \
                and exp.get("event_id") == event_id \
                and exp.get("source") == "assign":
            exp["assign_phase"] = phase
            _seq = exp.get("assign_status_seq")
            if isinstance(_seq, int) and not isinstance(_seq, bool):
                _phases = exp.get("reserved_status_seq_phases")
                if not isinstance(_phases, dict):
                    _phases = {}
                _phases[str(_seq)] = phase
                exp["reserved_status_seq_phases"] = _phases
            if comment_id is not None:
                exp["comment_id"] = comment_id
    save_registry(data)


WORK_KEY_RE = re.compile(r"^[A-Za-z0-9._:/-]+$")
HEAD_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


def validate_head(head):
    """Return the stripped head SHA, or None; raise on anything else.

    QA FAIL round 1 PR #156: an unvalidated --head was appended raw to
    the STATUS role line, so a head containing "; work_key:..." or a
    newline injected a fake role line and broke IDEM-2 parsing for
    later assigns; a 1-char head also false-blocked legacy assigns via
    prefix match. Validate before any expectation/GitHub write, exactly
    like an invalid work_key.
    """
    if head is None:
        return None
    value = str(head).strip()
    if not value:
        return None
    if not HEAD_RE.match(value):
        raise ValueError(
            f"head must match {HEAD_RE.pattern}: {head!r}")
    return value


def effective_work_key(*, role, issue, kind, work_key=None, head=None) -> str:
    """Machine-readable identity of the work being assigned.

    Explicit --work-key wins (callers should encode the work, e.g.
    ``qa-reverdict:pr153:c49c8e3``). Legacy callers that pass none get a
    derived role:issue:kind[:head] key, so the guard still protects
    them: one active assignment per role+issue+kind. Superseding an
    active assignment with genuinely new work requires an explicit,
    different work-key (IDEM-3) -- that is a deliberate Lead decision,
    never an accident of a fresh event_id.
    """
    head = validate_head(head)
    if work_key:
        key = str(work_key).strip()
        if not WORK_KEY_RE.match(key):
            raise ValueError(
                f"work_key must match {WORK_KEY_RE.pattern}: {work_key!r}")
        return key
    key = f"{role}:{int(issue)}:{kind}"
    if head:
        key += f":{head}"
    return key


def _head_matches(a, b) -> bool:
    """True if two head SHAs (full or abbreviated) name the same commit."""
    if not a or not b:
        return False
    a, b = str(a).lower(), str(b).lower()
    return a.startswith(b) or b.startswith(a)


# --- Semantic duplicate guard (PR #232 incident, 26/12/2026) --------
# The work-key guard alone cannot see two Lead runs assigning the same
# work under different event_id AND work_key. The semantic identity
# below is derived from what the work IS (role + issue + action +
# target), never from attempt identifiers, so renaming the attempt
# cannot rename the work. It only engages when a target is
# identifiable (explicit --target or --head); target-less legacy
# assigns keep the exact IDEM-1..3 behavior.
ACTION_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
TARGET_RE = re.compile(r"^[A-Za-z0-9._:/+@-]+$")
ACTION_ALIASES = {
    "branch-update": "update-branch",
    "update-pr-branch": "update-branch",
    "update-branch-pr": "update-branch",
    "pr-branch-update": "update-branch",
    "assignment": "assign",
}


def normalize_action(action, kind=None):
    """Canonical action slug, or None; raise on injection-shaped input."""
    raw = action if action is not None else kind
    if raw is None:
        return None
    value = re.sub(r"[\s_]+", "-", str(raw).strip().lower())
    value = re.sub(r"-+", "-", value).strip("-")
    if not value:
        return None
    if not ACTION_RE.match(value):
        raise ValueError(f"action must match {ACTION_RE.pattern}: {action!r}")
    return ACTION_ALIASES.get(value, value)


def normalize_target(target, head=None):
    """Canonical target token, or None; raise on injection-shaped input.

    PR spellings (``pr232``, ``pr:232``, ``PR #232``, ``pull/232``)
    collapse to ``pr232``; ``head:<sha>`` validates like ``--head``;
    file paths lose ``./``/duplicate-slash/trailing-slash spelling
    differences; other tokens (``branch:<name>``) are lowercased.
    With no explicit target, ``--head`` is the target.
    """
    if target is None or not str(target).strip():
        head = validate_head(head)
        return f"head:{head.lower()}" if head else None
    value = str(target).strip()
    m = re.match(r"(?i)^(?:pr|pull|pull-request)\s*[#:/-]?\s*(\d+)$", value)
    if m:
        return f"pr{int(m.group(1))}"
    m = re.match(r"(?i)^head:(.+)$", value)
    if m:
        return f"head:{validate_head(m.group(1)).lower()}"
    if "/" in value or value.startswith("."):
        value = value.replace("\\", "/")
        while value.startswith("./"):
            value = value[2:]
        value = re.sub(r"/+", "/", value).rstrip("/")
    else:
        value = value.lower()
    if not value or not TARGET_RE.match(value):
        raise ValueError(
            f"target must match {TARGET_RE.pattern}: {target!r}")
    return value


def semantic_identity(*, role, issue, action=None, target=None,
                      head=None, kind=None):
    """Normalized {role, issue, action, target, head} or None.

    None means no identifiable target: the semantic guard does not
    engage and only the work-key guard applies (legacy behavior).
    Invalid action/target/head raises before any write (fail-closed,
    same contract as an invalid work_key/head).
    """
    head = validate_head(head)
    norm_target = normalize_target(target, head)
    if norm_target is None:
        # Still validate a supplied action so garbage never rides
        # along silently into a later semantic comparison.
        normalize_action(action, kind)
        return None
    return {"role": role, "issue": int(issue),
            "action": normalize_action(action, kind),
            "target": norm_target,
            "head": head.lower() if head else None}


def semantic_key_str(identity) -> str | None:
    """STATUS-safe ``role:issue:action:target`` encoding, or None."""
    if not identity:
        return None
    return (f"{identity['role']}:{identity['issue']}:"
            f"{identity['action']}:{identity['target']}")


def parse_semantic_key(key):
    """Inverse of semantic_key_str; None for absent/malformed keys."""
    if not key or not isinstance(key, str):
        return None
    parts = key.split(":", 3)
    if len(parts) != 4 or parts[0] not in ROLE_LABEL:
        return None
    try:
        issue = int(parts[1])
    except ValueError:
        return None
    if not ACTION_RE.match(parts[2]) or not TARGET_RE.match(parts[3]):
        return None
    head = parts[3][5:] if parts[3].startswith("head:") else None
    return {"role": parts[0], "issue": issue, "action": parts[2],
            "target": parts[3], "head": head}


def _semantic_matches(a, b) -> bool:
    """True if two semantic identities name the same work.

    Role+issue+action must match (a legacy identity with action None
    is a wildcard: it predates action recording, so same role+issue+
    target is treated as the same work, fail-closed; `--supersede`
    is the explicit escape). Targets match exactly, or as head SHAs
    by prefix (abbreviated vs full). Two assigns for the same PR
    target match even if the branch head moved between them.
    """
    if not a or not b:
        return False
    if a["role"] != b["role"] or a["issue"] != b["issue"]:
        return False
    if a.get("action") and b.get("action") \
            and a["action"] != b["action"]:
        return False
    ta, tb = a.get("target"), b.get("target")
    if ta and tb:
        if ta == tb:
            return True
        if ta.startswith("head:") and tb.startswith("head:"):
            return _head_matches(ta[5:], tb[5:])
    # Different target spellings of the same commit (pr target with
    # --head vs bare head target) are still the same work.
    return _head_matches(a.get("head"), b.get("head"))


def _exp_semantic_identity(exp: dict):
    """Semantic identity recorded on an expectation, legacy-aware."""
    identity = parse_semantic_key(exp.get("semantic_key"))
    if identity:
        if exp.get("head") and not identity.get("head"):
            identity["head"] = str(exp["head"]).lower()
        return identity
    if exp.get("head") and exp.get("role") in ROLE_LABEL:
        # Pre-semantic expectation: role+issue+head is all it proves.
        try:
            issue = int(exp.get("issue"))
        except (TypeError, ValueError):
            return None
        return {"role": exp["role"], "issue": issue, "action": None,
                "target": f"head:{str(exp['head']).lower()}",
                "head": str(exp["head"]).lower()}
    return None


def registry_corruption() -> str | None:
    """Reason string if the registry file exists but is unreadable.

    `load_registry` deliberately degrades to empty for reconcile;
    the assign guard must not: a corrupt registry plus a fresh
    event_id/work_key is exactly how a duplicate assign slips past
    (SEM-3 fail-closed). Absent file is fine (first assign ever).
    """
    try:
        raw = EXPECTATIONS.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except Exception as e:
        return f"registry_unreadable:{type(e).__name__}"
    try:
        data = json.loads(raw)
    except Exception:
        return "registry_not_json"
    if not isinstance(data, dict) \
            or not isinstance(data.get("expectations"), list):
        return "registry_bad_shape"
    for exp in data["expectations"]:
        if not isinstance(exp, dict) or not exp.get("event_id") \
                or exp.get("role") not in ROLE_LABEL:
            return "registry_bad_expectation"
    return None


def find_duplicate_assign(*, role, issue, event_id, work_key, head, st,
                          data, work_key_explicit=False, semantic=None,
                          supersede=False) -> dict | None:
    """Return the active assignment this assign would duplicate, or None.

    IDEM-1 (registry): an expectation with the same work-key under a
    different event_id means this work is already assigned, even if the
    STATUS body fetched here predates that assign -- unless this STATUS
    body is fresher than that assign's STATUS seq AND shows the role
    terminal/idle, which proves the earlier work finished (IDEM-3) and
    the registry entry is merely stale. A stale/idle-looking STATUS
    (seq <= assign_status_seq) proves nothing and never unblocks.
    IDEM-2 (STATUS): STATUS already shows an active assignment for this
    role with the same work-key, or (legacy line without work_key) the
    same issue+head, under a different event_id.
    SEM-1/SEM-2 (semantic, PR #232 incident): the same normalized
    role+issue+action+target under a different event_id is a duplicate
    however different the work_key is -- an explicit different
    work_key no longer supersedes by itself when the semantic target
    is the same. Checked against both the registry expectations and
    the STATUS role line (`sem:...`, or a legacy line's head).
    Same event_id is a ping/retry of the same assignment (IDEM-3) and
    is never a duplicate here. `supersede=True` is the one explicit
    escape: a deliberate Lead decision to replace the active
    assignment, recorded in the audit by the caller.
    """
    if supersede:
        return None
    info = st["roles"].get(role) or {}
    status_terminal_fresh = False
    for exp in data["expectations"]:
        if exp.get("role") != role or exp.get("event_id") == event_id:
            continue
        same_work = exp.get("work_key") == work_key
        # Legacy caller (derived key) targeting the same head on the
        # same issue is the same work, whatever key the first assign
        # used. With a semantic identity, same role+issue+action+
        # target is the same work even under an explicit different
        # work_key (SEM-1); only --supersede replaces it deliberately.
        same_head = (not work_key_explicit and head
                     and exp.get("issue") == int(issue)
                     and _head_matches(exp.get("head"), head))
        same_semantic = _semantic_matches(
            semantic, _exp_semantic_identity(exp))
        if not (same_work or same_head or same_semantic):
            continue
        assign_seq = exp.get("assign_status_seq")
        if (TERMINAL_STATE_RE.search(info.get("line") or "")
                and st.get("seq") is not None
                and (assign_seq is None or int(st["seq"]) > int(assign_seq))):
            status_terminal_fresh = True
            continue
        source = ("registry-semantic" if same_semantic
                  and not same_work else "registry")
        return {"source": source, "event_id": exp.get("event_id"),
                "work_key": work_key, "comment_id": exp.get("comment_id"),
                "assign_phase": exp.get("assign_phase"),
                "assign_status_seq": assign_seq,
                "semantic_key": semantic_key_str(semantic),
                "reason": ("same_semantic_target" if same_semantic
                           else "same_work_key_or_head")}
    if info.get("active") and info.get("event_id") \
            and info["event_id"] != event_id:
        status_semantic = parse_semantic_key(info.get("semantic_key"))
        if status_semantic is None and info.get("head") \
                and info.get("issue") is not None:
            # Legacy STATUS line without sem:: role+issue+head only.
            status_semantic = {
                "role": role, "issue": info["issue"], "action": None,
                "target": f"head:{info['head'].lower()}",
                "head": info["head"].lower()}
        if info.get("work_key") == work_key:
            return {"source": "status", "event_id": info["event_id"],
                    "work_key": work_key, "comment_id": None,
                    "assign_phase": None, "assign_status_seq": st.get("seq"),
                    "semantic_key": semantic_key_str(semantic),
                    "reason": "same_work_key"}
        if _semantic_matches(semantic, status_semantic):
            return {"source": "status-semantic",
                    "event_id": info["event_id"],
                    "work_key": work_key, "comment_id": None,
                    "assign_phase": None,
                    "assign_status_seq": st.get("seq"),
                    "semantic_key": semantic_key_str(semantic),
                    "reason": "same_semantic_target"}
        if not work_key_explicit and head \
                and info.get("issue") == int(issue) \
                and _head_matches(info.get("head"), head):
            return {"source": "status-head", "event_id": info["event_id"],
                    "work_key": work_key, "comment_id": None,
                    "assign_phase": None, "assign_status_seq": st.get("seq"),
                    "semantic_key": semantic_key_str(semantic),
                    "reason": "same_head"}
    if status_terminal_fresh:
        return None
    return None

TRACED_STATE_RE = re.compile(
    r"state:(claimed|working|long-running|checkpoint|done|completed|"
    r"closed)", re.I)


def _amendment_trace_state(data: dict, st: dict, role: str,
                           event_id: str) -> str | None:
    """SR-2: trace already landed for this event, if STATUS proves it.

    An amendment/ping reusing the event_id after CLAIM, checkpoint or
    DONE must not re-arm the ACK expectation (fresh ack deadline =
    false overdue alert + watchdog blindness about the real trace).
    STATUS is the proof available here: the role line still naming
    this event in a claimed/working/done state, or a tombstone plus
    a terminal role line (DONE). Merely assigned, or tombstoned with
    the role assigned again, is a genuine re-arm (REC-3) and returns
    None.
    """
    info = st["roles"].get(role) or {}
    line = info.get("line") or ""
    if info.get("event_id") == event_id:
        m = TRACED_STATE_RE.search(line)
        if m:
            return m.group(1).lower()
    checkpoint = _checkpoint(data)
    if event_id in checkpoint["completed_events"] \
            and TERMINAL_STATE_RE.search(line):
        return "done"
    return None


MAX_RECOVERABLE_SEQ_GAP = 16
_PRE_STATUS_PHASES = ("expectations_written", "comment_posted")


def _reserved_seqs(exp: dict) -> list:
    seqs = []
    values = list(exp.get("reserved_status_seqs") or []) \
        if isinstance(exp.get("reserved_status_seqs"), list) else []
    values.append(exp.get("assign_status_seq"))
    for value in values:
        if isinstance(value, int) and not isinstance(value, bool) \
                and value not in seqs:
            seqs.append(value)
    return seqs


def seq_regression_diagnostic(data: dict, st_seq, known_max) -> dict:
    """Structured, secret-free diagnosis of a STATUS seq regression.

    Names exactly why recovery is or is not safe, so a refused assign
    is actionable from the audit/alert/error alone and Lead can run
    the read-only CLI on the deployed registry instead of sharing
    the whole file. Recoverable only when every seq in a bounded
    gap (st_seq, known_max] is proven reserved-but-unpublished:
    an expectation reserved it and is still pre-STATUS, with no
    STATUS-reached phase and no reconcile status_seen in the gap.
    A completed-event tombstone in the gap is recorded but is not
    publication proof (complete_event tombstones at the checkpoint
    max regardless of what STATUS published).
    """
    diag = {"kind": "status_seq_regression", "seq": st_seq,
            "checkpoint_seq": known_max, "gap": None,
            "recoverable": False, "blockers": [],
            "proven_reserved_seqs": [], "unproven_seqs": [],
            "tombstone_seqs": [], "phases_at_checkpoint": [],
            "recovered_seq": None,
            "next_step": ""}
    if not isinstance(data, dict):
        diag["blockers"] = ["registry_not_dict"]
        diag["next_step"] = "registry is not a dict; restore/fix it, do not assign"
        return diag
    if not isinstance(st_seq, int) or isinstance(st_seq, bool) \
            or not isinstance(known_max, int) \
            or isinstance(known_max, bool):
        diag["blockers"] = ["seq_or_checkpoint_not_strict_int"]
        diag["next_step"] = ("STATUS seq / checkpoint missing or not a "
                             "strict int; verify STATUS #15 body and "
                             "registry checkpoint, do not assign")
        return diag
    gap = known_max - st_seq
    diag["gap"] = gap
    if gap <= 0:
        diag["blockers"] = ["not_a_regression"]
        diag["next_step"] = "seq is not below checkpoint; no recovery needed"
        return diag
    if gap > MAX_RECOVERABLE_SEQ_GAP:
        diag["blockers"].append("gap_too_large")
    checkpoint = _checkpoint(data)
    diag["tombstone_seqs"] = sorted(
        v for v in checkpoint["completed_events"].values()
        if isinstance(v, int) and not isinstance(v, bool)
        and st_seq < v <= known_max)
    proven = set()
    published = set()
    phases_at_checkpoint = set()
    expectations = data.get("expectations", [])
    if not isinstance(expectations, list):
        diag["blockers"].append("expectations_not_list")
        expectations = []
    for exp in expectations:
        if not isinstance(exp, dict):
            diag["blockers"].append("corrupt_expectation_record")
            continue
        phase = exp.get("assign_phase")
        if not isinstance(phase, str):
            diag["blockers"].append("corrupt_assign_phase")
            phase = ""
        if exp.get("assign_status_seq") == known_max:
            phases_at_checkpoint.add(str(phase))
        for field in ("assign_status_seq", "status_seen_seq"):
            value = exp.get(field)
            if isinstance(value, int) and not isinstance(value, bool) \
                    and value > known_max:
                diag["blockers"].append("expectation_beyond_checkpoint")
        seen = exp.get("status_seen_seq")
        if isinstance(seen, int) and not isinstance(seen, bool) \
                and st_seq < seen <= known_max:
            # Reconcile actually saw STATUS published inside the gap:
            # the body in hand is stale, recovery would resurrect it.
            diag["blockers"].append("status_seen_in_gap")
        _raw_reserved = exp.get("reserved_status_seqs")
        _raw_phases = exp.get("reserved_status_seq_phases")
        _corrupt_reserved = (
            (_raw_reserved is not None
             and (not isinstance(_raw_reserved, list)
                  or any(not isinstance(_v, int)
                         or isinstance(_v, bool) or _v < 0
                         for _v in _raw_reserved)))
            or (_raw_phases is not None
                and (not isinstance(_raw_phases, dict)
                     or any(not isinstance(_k, str)
                            or not _k.isdigit()
                            or not isinstance(_v, str)
                            for _k, _v in _raw_phases.items()))))
        if _corrupt_reserved:
            diag["blockers"].append("corrupt_reserved_status_seqs")
            continue
        _phases = _raw_phases or {}
        for value in _reserved_seqs(exp):
            if not (st_seq < value <= known_max):
                continue
            # Per-seq phase wins; the current phase describes only
            # the current assign_status_seq. Legacy history seqs
            # without a recorded phase are unproven (fail-closed):
            # a published-then-retry record must not launder the
            # published seq into unpublished proof.
            _seq_phase = _phases.get(str(value))
            if _seq_phase is None \
                    and value == exp.get("assign_status_seq"):
                _seq_phase = phase
            if _seq_phase in STATUS_REACHED_PHASES:
                diag["blockers"].append("status_reached_phase_in_gap")
                proven.discard(value)
                published.add(value)
            elif _seq_phase in _PRE_STATUS_PHASES \
                    and value not in published:
                proven.add(value)
    proven -= published
    diag["proven_reserved_seqs"] = sorted(proven)
    diag["unproven_seqs"] = [v for v in range(st_seq + 1, known_max + 1)
                             if v not in proven]
    if diag["unproven_seqs"]:
        diag["blockers"].append("unproven_reserved_seq")
    diag["phases_at_checkpoint"] = sorted(phases_at_checkpoint)
    diag["blockers"] = sorted(set(diag["blockers"]))
    diag["recoverable"] = not diag["blockers"]
    if diag["recoverable"]:
        diag["recovered_seq"] = known_max + 1
        diag["next_step"] = (
            f"recover at seq={known_max + 1} (never at/below "
            f"checkpoint {known_max}); failed events stay armed")
    else:
        diag["next_step"] = (
            "fail-closed zero writes; Lead runs "
            "seq-regression-diagnostic on the deployed registry and "
            "reports this diagnostic on the canonical inbox; do not "
            "hand-edit STATUS/checkpoint. Unproven seqs need their "
            "reservation proof (expectations_written/comment_posted) "
            "or a Lead decision recorded on the inbox")
    return diag


def _seq_regression_recoverable(data: dict, st_seq, known_max) -> bool:
    """True only for a fully proven reserved-but-unpublished gap."""
    return seq_regression_diagnostic(data, st_seq, known_max)["recoverable"]


def _stale_status_alert(seq, known_max, data=None) -> dict:
    """Deduped alert payload for a regressed/stale STATUS skip.

    The hook/watchdog caller alerts once per dedupe_key; repeated
    polls of the same regression collapse to one alert instead of
    silence or spam.
    """
    return {"kind": "status_seq_regression", "seq": seq,
            "known_max_status_seq": known_max,
            "dedupe_key": f"status_seq_regression:{seq}:{known_max}",
            "canonical_inbox_issue": CANONICAL_INBOX_ISSUE,
            "diagnostic": (seq_regression_diagnostic(data, seq, known_max)
                           if isinstance(data, dict) else None),
            "next_step": "STATUS seq regressed/stale: verify STATUS "
                         "#15 and checkpoint; do not assign from the "
                         "stale body; report Lead/Hao if it persists"}


# --- inbox rotation headroom (Issue #315) ----------------------------
def _strict_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) \
        and 0 <= value <= 10_000_000


def inbox_headroom(comment_count, *, samples=None) -> dict:
    """Measured headroom for a coordination inbox.

    `samples` is an optional list of (epoch_s, comment_count) pairs
    measured from GitHub; the rate uses the oldest->newest span.
    Malformed counts/samples fail closed (ValueError): a guessed
    headroom is how an inbox hits the ceiling mid-assignment.
    """
    if not _strict_count(comment_count):
        raise ValueError(f"invalid comment_count {comment_count!r}")
    rate_per_hour = None
    if samples is not None:
        if not isinstance(samples, (list, tuple)) or len(samples) < 2:
            raise ValueError("samples must contain at least two points")
        pts = []
        for item in samples:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                raise ValueError(f"invalid sample {item!r}")
            epoch_s, count = item
            if isinstance(epoch_s, bool) \
                    or not isinstance(epoch_s, (int, float)) \
                    or not math.isfinite(epoch_s) or epoch_s < 0 \
                    or epoch_s > 253402300799 \
                    or not _strict_count(count):
                raise ValueError(f"invalid sample {item!r}")
            pts.append((float(epoch_s), count))
        pts.sort()
        span_s = pts[-1][0] - pts[0][0]
        delta = pts[-1][1] - pts[0][1]
        if span_s <= 0 or delta < 0:
            raise ValueError("samples must advance in time and count")
        rate_per_hour = delta * 3600.0 / span_s
        if not math.isfinite(rate_per_hour):
            raise ValueError("samples rate is not finite")
    remaining = INBOX_COMMENT_CEILING - comment_count
    if comment_count >= INBOX_COMMENT_CEILING:
        level = "locked"
    elif comment_count >= INBOX_ROTATE_COMMENTS:
        level = "rotate"
    elif comment_count >= INBOX_WARN_COMMENTS:
        level = "warn"
    else:
        level = "ok"
    eta_s = None
    if rate_per_hour:
        eta_s = max(0.0, remaining) * 3600.0 / rate_per_hour
    return {"comment_count": comment_count,
            "ceiling": INBOX_COMMENT_CEILING,
            "warn_at": INBOX_WARN_COMMENTS,
            "rotate_at": INBOX_ROTATE_COMMENTS,
            "remaining": remaining, "level": level,
            "comments_per_hour": rate_per_hour,
            "eta_to_ceiling_s": eta_s}


def inbox_pointer(issue, generation, *,
                  version=INBOX_POINTER_VERSION) -> dict:
    """Canonical inbox pointer; generation+version reject stale copies."""
    if not _strict_count(issue) or issue <= 0 \
            or issue in LEGACY_LOCKED_INBOX_ISSUES:
        raise ValueError(f"invalid inbox issue {issue!r}")
    if not _strict_count(generation) or generation < 1:
        raise ValueError(f"invalid pointer generation {generation!r}")
    if isinstance(version, bool) or not isinstance(version, int) \
            or version != INBOX_POINTER_VERSION:
        raise ValueError(f"unsupported pointer version {version!r}")
    return {"issue": issue, "generation": generation,
            "version": version}


def validate_inbox_pointer(pointer, *, current_generation) -> dict:
    """Fail closed on stale-generation / wrong-version / legacy pointer."""
    if not isinstance(pointer, dict) \
            or set(pointer) != {"issue", "generation", "version"}:
        raise ValueError(f"malformed inbox pointer {pointer!r}")
    checked = inbox_pointer(pointer["issue"], pointer["generation"],
                            version=pointer["version"])
    if not _strict_count(current_generation) \
            or current_generation < 1:
        raise ValueError(
            f"invalid current_generation {current_generation!r}")
    if checked["generation"] < current_generation:
        raise ValueError(
            f"stale inbox pointer generation {checked['generation']} "
            f"< current {current_generation}; refusing")
    return checked


_HEADROOM_FIELDS = frozenset({
    "comment_count", "ceiling", "warn_at", "rotate_at", "remaining",
    "level", "comments_per_hour", "eta_to_ceiling_s"})
_ROTATION_FIELDS = frozenset({
    "generation", "successor_issue", "owner", "pointer", "claimed_at"})


def _validate_headroom(headroom) -> dict:
    """Full fail-closed validation of a headroom record.

    Any corrupt field (missing/unknown key, wrong type, bool-as-int,
    NaN/Inf, inconsistent level/remaining/rate/eta) raises ValueError;
    a malformed record must never reach alert formatting as KeyError
    or be silently treated as no-alert.
    """
    if not isinstance(headroom, dict) \
            or set(headroom) != _HEADROOM_FIELDS:
        raise ValueError(f"malformed headroom record {headroom!r}")
    count = headroom["comment_count"]
    if not _strict_count(count):
        raise ValueError(f"invalid headroom comment_count {count!r}")
    for name, expected in (("ceiling", INBOX_COMMENT_CEILING),
                           ("warn_at", INBOX_WARN_COMMENTS),
                           ("rotate_at", INBOX_ROTATE_COMMENTS)):
        value = headroom[name]
        if isinstance(value, bool) or not isinstance(value, int) \
                or value != expected:
            raise ValueError(f"invalid headroom {name} {value!r}")
    remaining = headroom["remaining"]
    if isinstance(remaining, bool) or not isinstance(remaining, int) \
            or remaining != INBOX_COMMENT_CEILING - count:
        raise ValueError(f"invalid headroom remaining {remaining!r}")
    if count >= INBOX_COMMENT_CEILING:
        level = "locked"
    elif count >= INBOX_ROTATE_COMMENTS:
        level = "rotate"
    elif count >= INBOX_WARN_COMMENTS:
        level = "warn"
    else:
        level = "ok"
    if headroom["level"] != level:
        raise ValueError(
            f"headroom level {headroom['level']!r} inconsistent "
            f"with comment_count {count}")
    rate = headroom["comments_per_hour"]
    eta = headroom["eta_to_ceiling_s"]
    if rate is not None and (isinstance(rate, bool)
                             or not isinstance(rate, (int, float))
                             or not math.isfinite(rate) or rate < 0):
        raise ValueError(f"invalid headroom comments_per_hour {rate!r}")
    if eta is not None and (isinstance(eta, bool)
                            or not isinstance(eta, (int, float))
                            or not math.isfinite(eta) or eta < 0):
        raise ValueError(f"invalid headroom eta_to_ceiling_s {eta!r}")
    if not rate:
        if eta is not None:
            raise ValueError("headroom eta without a positive rate")
    else:
        expected_eta = max(0, remaining) * 3600.0 / rate
        if eta is None or not math.isclose(
                float(eta), expected_eta, rel_tol=1e-9, abs_tol=1e-9):
            raise ValueError("headroom eta inconsistent with rate")
    return headroom


def _validate_rotation_record(existing) -> dict:
    """Full fail-closed validation of an existing rotation record."""
    if not isinstance(existing, dict) \
            or set(existing) != _ROTATION_FIELDS:
        raise ValueError("corrupt inbox_rotation record; refusing")
    generation = existing["generation"]
    if not _strict_count(generation) or generation < 1:
        raise ValueError("corrupt inbox_rotation generation; refusing")
    # successor through the pointer rules: strict int, non-legacy.
    pointer = inbox_pointer(existing["successor_issue"], generation)
    # validate first: dict equality alone equates version True == 1.
    checked = validate_inbox_pointer(
        existing["pointer"], current_generation=generation)
    if checked != pointer:
        raise ValueError(
            "corrupt inbox_rotation pointer mismatch; refusing")
    owner = existing["owner"]
    if not _strict_text(owner) or not owner.strip():
        raise ValueError("corrupt inbox_rotation owner; refusing")
    claimed_at = existing["claimed_at"]
    if isinstance(claimed_at, bool) \
            or not isinstance(claimed_at, int) \
            or not 0 <= claimed_at <= 253402300799:
        raise ValueError("corrupt inbox_rotation claimed_at; refusing")
    return existing


def inbox_rotation_alert(headroom, *, issue, generation, owner,
                         recipient, deadline_epoch) -> dict | None:
    """Deduped warn/rotate alert naming owner, recipient, deadline."""
    _validate_headroom(headroom)
    for name, value in (("owner", owner), ("recipient", recipient)):
        if not _strict_text(value) or not value.strip():
            raise ValueError(f"alert {name} must be non-empty text")
    if isinstance(deadline_epoch, bool) \
            or not isinstance(deadline_epoch, (int, float)) \
            or not math.isfinite(deadline_epoch) or deadline_epoch <= 0:
        raise ValueError(f"invalid alert deadline {deadline_epoch!r}")
    pointer = inbox_pointer(issue, generation)
    level = headroom["level"]
    if level == "ok":
        return None
    return {"kind": "inbox_rotation_headroom", "level": level,
            "issue": issue, "generation": generation,
            "comment_count": headroom["comment_count"],
            "remaining": headroom["remaining"],
            "comments_per_hour": headroom["comments_per_hour"],
            "eta_to_ceiling_s": headroom["eta_to_ceiling_s"],
            "owner": owner, "recipient": recipient,
            "deadline_epoch": deadline_epoch,
            "pointer": pointer,
            "dedupe_key": f"inbox_headroom:{issue}:{generation}:{level}",
            "next_step": "rotation owner creates/announces the single "
                         "successor inbox before the deadline; assign "
                         "into the successor once the pointer advances"}


def claim_inbox_rotation(data: dict, *, generation, successor_issue,
                         owner, now=None) -> dict:
    """One successor wins a generation; winner replay is idempotent.

    Mutates `data` (registry dict) only on a win. A loser learns the
    winning successor instead of creating a second inbox; a stale
    generation fails closed.
    """
    if not isinstance(data, dict):
        raise ValueError("registry data must be a dict")
    pointer = inbox_pointer(successor_issue, generation)
    if not _strict_text(owner) or not owner.strip():
        raise ValueError("rotation owner must be non-empty text")
    if now is not None and (isinstance(now, bool)
                            or not isinstance(now, (int, float))
                            or not math.isfinite(now)
                            or not 0 <= now <= 253402300799):
        raise ValueError(f"invalid rotation claim time {now!r}")
    existing = data.get("inbox_rotation")
    if existing is not None:
        _validate_rotation_record(existing)
        if generation < existing["generation"]:
            raise ValueError(
                f"stale rotation generation {generation} < "
                f"{existing['generation']}; refusing")
        if generation == existing["generation"]:
            won = existing.get("successor_issue") == successor_issue
            return {"won": won, "idempotent": won,
                    "generation": generation,
                    "successor_issue": existing.get("successor_issue"),
                    "owner": existing.get("owner")}
    record = {"generation": generation,
              "successor_issue": successor_issue, "owner": owner,
              "pointer": pointer,
              "claimed_at": int(now if now is not None else now_epoch())}
    data["inbox_rotation"] = record
    return {"won": True, "idempotent": False, **record}


def inbox_preflight(issue, comment_count, *, locked=False,
                    pointer=None, current_generation=None,
                    samples=None) -> dict:
    """Pre-assign/comment gate; raises ValueError before any write.

    ok/warn pass (warn carries the headroom for alerting); rotate,
    locked, legacy, ceiling and stale pointer refuse so the caller
    rotates instead of reserving a seq into a dying inbox.
    """
    if not _strict_count(issue) or issue <= 0 \
            or issue in LEGACY_LOCKED_INBOX_ISSUES:
        raise ValueError(
            f"issue {issue!r} is not an assignable inbox; canonical "
            f"inbox is Issue #{CANONICAL_INBOX_ISSUE}")
    if not isinstance(locked, bool):
        raise ValueError(f"invalid locked flag {locked!r}")
    headroom = inbox_headroom(comment_count, samples=samples)
    if pointer is not None:
        if current_generation is None:
            raise ValueError(
                "current_generation required with an inbox pointer")
        checked = validate_inbox_pointer(
            pointer, current_generation=current_generation)
        if checked["issue"] != issue:
            raise ValueError(
                f"inbox pointer issue {checked['issue']} != assign "
                f"issue {issue}; refusing stale pointer")
    if locked or headroom["level"] in ("rotate", "locked"):
        raise ValueError(
            f"inbox #{issue} headroom level={headroom['level']} "
            f"comments={comment_count}/{INBOX_COMMENT_CEILING} "
            f"locked={locked}; rotate to the successor inbox before "
            "assigning (fail-closed preflight)")
    return {"ok": True, "issue": issue, "headroom": headroom}


def assign(*, role, issue, event_id, kind, threshold_s, ack_threshold_s,
           comment_body, status_lines, open_pr_count, coord=None,
           dry_run=False, work_key=None, head=None, action=None,
           target=None, supersede=False,
           inbox_comment_count=None, inbox_locked=False,
           inbox_pointer_value=None,
           inbox_generation=None) -> dict:
    """Single sanctioned assignment/ping path. Expectations first, always.

    Phase is persisted on the expectations as each step lands
    (expectations_written -> comment_posted -> status_updated ->
    signal_emitted) together with the STATUS seq being written and the
    comment_id, so reconcile can tell "assign never reached STATUS"
    (retain + alert) from "reached STATUS, later finished" (clearable
    on fresher STATUS), and a retry after a STATUS-step failure can
    find the already-posted comment instead of posting a duplicate.
    `timings_ms` in the result/audit is the measured per-step overhead
    of the machine path (guard/expectations/comment/status/signal).

    Idempotency guard (IDEM-1..3 + SEM-1..3) runs under the same lock,
    before any expectation or GitHub write: a duplicate work-key or
    the same semantic role+issue+action+target under a different
    event_id returns {"duplicate_existing": True, "event_id": <existing>,
    ...} and posts no comment, writes no STATUS, emits no signal/token
    and overwrites no expectation. Retrying a failed assign must reuse
    its event_id (ping/retry, never blocked); replacing an active
    assignment for the same semantic target requires the explicit
    `supersede=True` flag, not merely a fresh event_id/work_key. A
    corrupt registry fails closed (SEM-3) before any write.
    """
    coord = coord or coordinator()
    timings: dict[str, int] = {}
    t_start = time.perf_counter()
    with Locked(blocking=True):
        if not isinstance(role, str) or role not in ROLE_LABEL \
                or not _strict_event_id(event_id) \
                or not isinstance(supersede, bool) \
                or not _strict_text(comment_body):
            audit("assign_failed_before_expectations", event_id=repr(event_id)[:200],
                  role=repr(role)[:100], issue=issue,
                  reason="invalid_input")
            raise ValueError(
                "invalid role/event_id/supersede/comment_body; "
                "refusing to assign (fail-closed preflight)")
        if isinstance(issue, bool) or not isinstance(issue, int) \
                or issue <= 0 or issue in LEGACY_LOCKED_INBOX_ISSUES:
            # Locked-inbox assign would fail at the comment step after
            # reserving a seq and poison the checkpoint (28/12/2026).
            audit("assign_failed_before_expectations", event_id=event_id,
                  role=role, issue=issue,
                  reason="legacy_locked_inbox",
                  canonical_inbox_issue=CANONICAL_INBOX_ISSUE)
            raise ValueError(
                f"issue {issue!r} is not an assignable inbox "
                f"(legacy locked inbox or invalid); canonical inbox "
                f"is Issue #{CANONICAL_INBOX_ISSUE}; refusing to "
                "assign before any expectation/seq reservation")
        if inbox_comment_count is not None:
            # Headroom preflight before expectation/seq reservation:
            # a rotate/locked/stale-pointer inbox refuses here, never
            # at the comment step after the seq is reserved.
            try:
                inbox_preflight(
                    issue, inbox_comment_count, locked=inbox_locked,
                    pointer=inbox_pointer_value,
                    current_generation=inbox_generation)
            except ValueError as e:
                audit("assign_failed_before_expectations",
                      event_id=event_id, role=role, issue=issue,
                      reason="inbox_headroom_preflight",
                      error=repr(e)[:500],
                      canonical_inbox_issue=CANONICAL_INBOX_ISSUE)
                raise
        # Input validation before any expectation/GitHub write: an
        # invalid head must never reach the STATUS line (injection /
        # false prefix-match), and status_lines must carry this role's
        # own line or work_key/head cannot be appended for IDEM-2.
        head = validate_head(head)
        semantic = semantic_identity(
            role=role, issue=issue, action=action, target=target,
            head=head, kind=kind)
        sem_key = semantic_key_str(semantic)
        label = ROLE_LABEL[role]
        role_line = (status_lines or {}).get(label)
        if not isinstance(role_line, str) \
                or not role_line.startswith(label + ":"):
            raise ValueError(
                f"status_lines must contain a {label!r} line starting "
                f"with {label + ':'!r}")
        try:
            body = coord.status_body()
        except Exception as e:
            # Fail loud before any expectation exists: nothing is armed,
            # so the audit + raised error are the trace (matrix A4).
            audit("assign_failed_before_expectations", event_id=event_id,
                  role=role, issue=issue, error=repr(e)[:500])
            raise
        if not valid_status_body(body):
            # QA FAIL round 1 PR #156: a garbage/truncated STATUS body
            # (registry lost/corrupt at the same time) left the guard
            # with no source of truth, yet assign still wrote comment/
            # STATUS/signal -- recreating the duplicate-assign path.
            # Fail loud + audit before any expectation/write, exactly
            # like a STATUS read exception (fail toward alerting).
            audit("assign_failed_before_expectations", event_id=event_id,
                  role=role, issue=issue, reason="body_not_valid_status",
                  body_len=len(body) if isinstance(body, str) else None)
            raise ValueError(
                "STATUS body is not a valid STATUS (seq + role line); "
                "refusing to assign blind")
        st = parse_status(body)
        corrupt = registry_corruption()
        if corrupt is not None:
            # SEM-3: guard with a corrupt registry cannot prove this
            # assign is not a semantic duplicate; fail closed, audit
            # the reason, write nothing, leave the file untouched.
            audit("assign_failed_before_expectations", event_id=event_id,
                  role=role, issue=issue, reason=corrupt,
                  semantic_key=sem_key)
            raise ValueError(
                f"expectation registry is corrupt ({corrupt}); "
                "refusing to assign blind")
        # Monotonic seq: a stale STATUS body must not make the assign
        # write a seq at or below one already checkpointed/assigned.
        known_max = _checkpoint(load_registry())["max_status_seq"]
        seq = max(st["seq"] or coord.current_seq(body),
                  known_max or 0) + 1
        key = ROLE_KEY[role]
        prev_token = st["tokens"].get(key, 0)
        token = prev_token + 1 if prev_token else issue * 100 + seq
        # Token preservation (A1/A2/A4): validate full map.
        _others = {v for k, v in (st.get("tokens") or {}).items()
                   if k != key and isinstance(v, int) and v}
        while token in _others:
            token += 1
        try:
            token_map = preserved_token_map(st, role, token)
        except ValueError as e:
            audit("assign_failed_before_expectations", event_id=event_id,
                  role=role, issue=issue,
                  reason="malformed_token_map", error=str(e))
            raise
        now = now_epoch()
        data = load_registry()
        # 0) Idempotency guard BEFORE any write (IDEM-1/IDEM-2). The
        #    lock makes check-then-assign atomic against a concurrent
        #    Lead run; the registry+STATUS check catches the sequential
        #    duplicate the lock cannot (17:17/17:18 incident).
        eff_work_key = effective_work_key(
            role=role, issue=issue, kind=kind, work_key=work_key, head=head)
        dup = find_duplicate_assign(
            role=role, issue=issue, event_id=event_id,
            work_key=eff_work_key, head=head, st=st, data=data,
            work_key_explicit=bool(work_key), semantic=semantic,
            supersede=supersede)
        timings["guard_ms"] = int((time.perf_counter() - t_start) * 1000)
        if dup is not None:
            audit("assign_duplicate_existing", event_id=event_id,
                  existing_event_id=dup["event_id"], role=role,
                  issue=issue, work_key=eff_work_key,
                  duplicate_source=dup["source"], dry_run=dry_run,
                  semantic_key=sem_key, reason=dup.get("reason"),
                  timings_ms=dict(timings))
            return {"duplicate_existing": True,
                    "event_id": dup["event_id"],
                    "requested_event_id": event_id,
                    "work_key": eff_work_key, "role": role,
                    "issue": int(issue), "comment_id": dup["comment_id"],
                    "duplicate_source": dup["source"],
                    "semantic_key": sem_key,
                    "reason": dup.get("reason"),
                    "seq": dup["assign_status_seq"],
                    "timings_ms": timings}
        # Fresh terminal STATUS proved earlier same-work-key work done;
        # drop its stale expectations so the watchdog tracks only the
        # new assignment (IDEM-3 reuse).
        stale = [e for e in data["expectations"]
                 if e.get("role") == role
                 and e.get("event_id") != event_id
                 and (e.get("work_key") == eff_work_key
                      or _semantic_matches(
                          semantic, _exp_semantic_identity(e))
                      or (not work_key and head
                          and e.get("issue") == int(issue)
                          and _head_matches(e.get("head"), head)))]
        if stale:
            stale_events = sorted({e["event_id"] for e in stale})
            stale_ids = {id(e) for e in stale}
            data["expectations"] = [
                e for e in data["expectations"] if id(e) not in stale_ids]
            for stale_event in stale_events:
                _tombstone(data, stale_event, st["seq"])
            audit("assign_cleared_stale_work_key", event_id=event_id,
                  role=role, issue=issue, work_key=eff_work_key,
                  semantic_key=sem_key, supersede=bool(supersede),
                  cleared_event_ids=stale_events)
        # SR-2: amendment after CLAIM/checkpoint/DONE never re-arms
        # ACK (and after DONE re-arms nothing, tombstone kept).
        trace_state = _amendment_trace_state(data, st, role, event_id)
        ack_rearmed = trace_state is None
        # G3/F1-F2 wiring: atomic role-lease + ping + fencing under
        # this same lock, persisted with the expectations below
        # BEFORE any GitHub write. A busy role (other active event,
        # no explicit supersede) and a duplicate ping (same event,
        # previous assign reached signal, no trace progress, inside
        # the 180s cooldown) both return zero-GitHub-write results.
        assignment_key = sem_key or eff_work_key
        _leases, _lease_corrupt = _role_lease_map(data)
        _lease = _leases.get(role) if not _lease_corrupt else None
        _phases = {e.get("assign_phase") for e in data["expectations"]
                   if e.get("event_id") == event_id}
        if isinstance(_lease, dict) \
                and _lease.get("event_id") == event_id \
                and trace_state is None \
                and _phases and _phases <= {"signal_emitted"}:
            _ping = ping_gate(_lease.get("last_ping_at"), now)
            if not _ping["ok"]:
                audit("assign_ping_cooldown", event_id=event_id,
                      role=role, issue=issue,
                      fence=_lease.get("fence", 1),
                      retry_after_s=_ping.get("retry_after_s"),
                      reason=_ping["reason"], timings_ms=dict(timings))
                return {"ping_cooldown": True, "event_id": event_id,
                        "role": role, "issue": int(issue),
                        "fence": _lease.get("fence", 1),
                        "assignment_key": assignment_key,
                        "retry_after_s": _ping.get("retry_after_s"),
                        "reason": _ping["reason"], "writes": 0,
                        "work_key": eff_work_key,
                        "semantic_key": sem_key,
                        "timings_ms": timings}
        # A fresher terminal STATUS (or the stale-work-key clearing
        # above) proves the lease holder finished: takeover is then
        # allowed without explicit supersede, fence still bumps.
        _effective_supersede = supersede
        if isinstance(_lease, dict) \
                and _lease.get("event_id") != event_id \
                and not _effective_supersede:
            _info = st["roles"].get(role) or {}
            _lease_seqs = [e.get("assign_status_seq")
                           for e in data["expectations"]
                           if e.get("event_id") == _lease.get("event_id")
                           and isinstance(e.get("assign_status_seq"), int)]
            if _lease.get("event_id") in (
                    stale_events if stale else []):
                _effective_supersede = True
            elif TERMINAL_STATE_RE.search(_info.get("line") or "") \
                    and _info.get("event_id") != _lease.get("event_id") \
                    and st.get("seq") is not None \
                    and st["seq"] > max(_lease_seqs or [0]):
                _effective_supersede = True
        _claim = claim_role_lease(
            data, role=role, event_id=event_id,
            assignment_key=assignment_key,
            supersede=_effective_supersede,
            head=head, now=now)
        if not _claim["ok"]:
            audit("assign_role_busy", event_id=event_id, role=role,
                  issue=issue, existing_event_id=_claim.get("existing_event"),
                  fence=_claim.get("fence"), reason=_claim["reason"],
                  work_key=eff_work_key, semantic_key=sem_key,
                  timings_ms=dict(timings))
            return {"role_busy": True, "event_id": _claim.get("existing_event"),
                    "existing_event_id": _claim.get("existing_event"),
                    "requested_event_id": event_id, "role": role,
                    "issue": int(issue), "fence": _claim.get("fence"),
                    "assignment_key": assignment_key,
                    "reason": _claim["reason"], "writes": 0,
                    "work_key": eff_work_key, "semantic_key": sem_key,
                    "timings_ms": timings}
        fence = _claim["fence"]
        # This assign/ping is the ping the cooldown measures from.
        _ping = ping_role_lease(data, role=role, event_id=event_id,
                                now=now)
        if not _ping["ok"] and _ping["reason"] == "ping_cooldown" \
                and trace_state is None and _phases \
                and _phases <= {"signal_emitted"}:
            # Unreachable given the pre-check above; kept fail-closed.
            return {"ping_cooldown": True, "event_id": event_id,
                    "fence": fence, "writes": 0,
                    "retry_after_s": _ping.get("retry_after_s"),
                    "timings_ms": timings}
        if not _ping["ok"]:
            # Amendment/retry with trace progress or a failed prior
            # phase is not a duplicate ping: stamp last_ping_at
            # directly so the next duplicate is measured from here.
            _leases2, _ = _role_lease_map(data)
            if isinstance(_leases2.get(role), dict):
                _leases2 = dict(_leases2)
                _l = dict(_leases2[role])
                _l["last_ping_at"] = float(now)
                _leases2[role] = _l
                data["role_leases"] = _leases2
        # Seq regression (A4): a STATUS body older than the
        # checkpointed seq is stale; preserving tokens from it could
        # resurrect/clear active work, so fail closed before any
        # expectation/GitHub write. Duplicate/role-busy/ping-cooldown
        # returns above already handled zero-write cases, and a
        # same-event retry that never reached STATUS may recover.
        if known_max is not None and st["seq"] is not None \
                and st["seq"] < known_max:
            _retry = any(
                e.get("event_id") == event_id
                and known_max in _reserved_seqs(e)
                and e.get("assign_phase") in _PRE_STATUS_PHASES
                for e in data.get("expectations", [])
                if isinstance(e, dict))
            _diag = seq_regression_diagnostic(data, st["seq"], known_max)
            if not _retry and not _diag["recoverable"]:
                audit("assign_failed_before_expectations",
                      event_id=event_id, role=role, issue=issue,
                      reason="status_seq_regression",
                      status_seq=st["seq"], known_max_seq=known_max,
                      diagnostic=_diag,
                      alert=_stale_status_alert(st["seq"], known_max, data))
                raise ValueError(
                    "STATUS seq regressed below checkpointed seq; "
                    "refusing to assign from a stale STATUS body; "
                    "diagnostic=" + json.dumps(_diag, sort_keys=True))
            if not _retry:
                # Reserved-but-unpublished gap (28/12/2026): proceed
                # at seq=known_max+1 (already computed above, never
                # at/below the checkpoint). The failed event's
                # expectations stay armed for the watchdog.
                audit("assign_seq_regression_recovered",
                      event_id=event_id, role=role, issue=issue,
                      status_seq=st["seq"], known_max_seq=known_max,
                      recovered_seq=seq, diagnostic=_diag,
                      alert=_stale_status_alert(st["seq"], known_max, data))
        # 1) Expectations BEFORE any GitHub write: a crash after this point
        #    still leaves the watchdog armed.
        for exp_kind, exp_threshold, exp_next in (
                ("ack", ack_threshold_s,
                 f"ACK/CLAIM {event_id}; if silent ping distinct token "
                 "and report Hao"),
                ("heartbeat", 300,
                 f"heartbeat/first-progress {event_id}; if silent ping "
                 "distinct token and report Hao"),
                (kind, threshold_s,
                 f"{kind} for {event_id}; if silent ping distinct token "
                 "and report Hao")):
            if trace_state in ("done", "completed", "closed"):
                break  # DONE: amendment re-arms no expectation at all
            if exp_kind == "ack" and not ack_rearmed:
                continue  # CLAIM/checkpoint already satisfied ACK
            upsert_expectation(
                data, event_id=event_id, role=role, issue=issue,
                kind=exp_kind, threshold_s=exp_threshold,
                last_trace_epoch=now, source="assign", next_step=exp_next,
                assign_phase="expectations_written", assign_status_seq=seq,
                work_key=eff_work_key, head=head, semantic_key=sem_key,
                action=semantic["action"] if semantic else None,
                target=semantic["target"] if semantic else None,
                fence=fence, assignment_key=assignment_key)
        # Checkpoint the seq being written and re-arm this event_id
        # (an explicit assign/ping is the only way a tombstoned event
        # becomes active again), before any GitHub write.
        checkpoint = _checkpoint(data)
        if trace_state not in ("done", "completed", "closed"):
            checkpoint["completed_events"].pop(event_id, None)
        if checkpoint["max_status_seq"] is None \
                or seq > checkpoint["max_status_seq"]:
            checkpoint["max_status_seq"] = seq
        _store_checkpoint(data, checkpoint)
        if not dry_run:
            save_registry(data)
        # dry_run reserves nothing: persisting expectations/checkpoint
        # for a canary poisoned the checkpoint ahead of STATUS and
        # deadlocked the next real assign (28/12/2026).
        timings["expectations_ms"] = int(
            (time.perf_counter() - t_start) * 1000)
        audit("expectations_written", event_id=event_id, role=role,
              issue=issue, seq=seq, token=token, dry_run=dry_run,
              work_key=eff_work_key, semantic_key=sem_key,
              supersede=bool(supersede),
              phase="expectations_written", timings_ms=dict(timings))
        if dry_run:
            return {"seq": seq, "token": token, "tokens": dict(token_map), "dry_run": True,
                    "fence": fence, "assignment_key": assignment_key,
                    "ack_rearmed": ack_rearmed,
                    "amendment_trace_state": trace_state,
                    "work_key": eff_work_key, "semantic_key": sem_key,
                    "supersede": bool(supersede),
                    "timings_ms": timings,
                    "expectations": [e for e in data["expectations"]
                                     if e["event_id"] == event_id]}
        phase = "expectations_written"
        comment_id = None
        try:
            # 2) Comment, 3) STATUS, 4) signal — in that order, audited.
            t0 = time.perf_counter()
            _body = comment_body
            if "fence:" not in _body:
                _body = (_body.rstrip() + f"\n\nfence: {fence}\n"
                         f"assignment_key: {assignment_key}\n")
            c = coord.one("GITHUB_CREATE_AN_ISSUE_COMMENT",
                          f"Lead assign {event_id}", issue_number=issue,
                          body=_body)
            comment_id = c.get("id")
            timings["comment_ms"] = int((time.perf_counter() - t0) * 1000)
            phase = "comment_posted"
            _mark_assign_phase(event_id, phase, comment_id=comment_id)
            audit("comment_posted", event_id=event_id,
                  comment_id=comment_id, phase=phase)
            # Machine-readable work identity on the STATUS role line,
            # so a later assign (even with a lost registry) can dedupe
            # against STATUS alone (IDEM-2). Copy: never mutate caller.
            lines = dict(status_lines or {})
            suffix = ""
            if "work_key:" not in str(lines[label]):
                suffix += f"; work_key:{eff_work_key}"
            if head and "head:" not in str(lines[label]):
                suffix += f"; head:{head}"
            if sem_key and "sem:" not in str(lines[label]):
                suffix += f"; sem:{sem_key}"
            if "fence:" not in str(lines[label]):
                suffix += f"; fence:{fence}"
            if suffix:
                lines[label] = str(lines[label]).rstrip("; ") + suffix
            t0 = time.perf_counter()
            coord.update_status(seq, dict(token_map), lines,
                                open_pr_count=open_pr_count)
            timings["status_ms"] = int((time.perf_counter() - t0) * 1000)
            phase = "status_updated"
            _mark_assign_phase(event_id, phase, comment_id=comment_id)
            audit("status_updated", event_id=event_id, seq=seq,
                  token=token, phase=phase, comment_id=comment_id)
            t0 = time.perf_counter()
            at, sha = coord.signal(seq, dict(token_map))
            timings["signal_ms"] = int((time.perf_counter() - t0) * 1000)
            phase = "signal_emitted"
            _mark_assign_phase(event_id, phase, comment_id=comment_id)
            timings["total_ms"] = int(
                (time.perf_counter() - t_start) * 1000)
            audit("signal_emitted", event_id=event_id, seq=seq, token=token,
                  signal_sha=sha, phase=phase, comment_id=comment_id,
                  timings_ms=dict(timings))
        except Exception as e:  # expectation stays armed; fail loud
            timings["total_ms"] = int(
                (time.perf_counter() - t_start) * 1000)
            audit("assign_failed_expectation_armed", event_id=event_id,
                  phase=phase, comment_id=comment_id, seq=seq, token=token,
                  error=repr(e)[:500], timings_ms=dict(timings))
            raise
        return {"seq": seq, "token": token, "tokens": dict(token_map), "comment_id": comment_id,
                "fence": fence, "assignment_key": assignment_key,
                "ack_rearmed": ack_rearmed,
                "amendment_trace_state": trace_state,
                "signal_sha": sha, "event_id": event_id,
                "work_key": eff_work_key, "semantic_key": sem_key,
                "supersede": bool(supersede),
                "phase": phase, "timings_ms": timings}


def complete_event(event_id: str, kind: str | None = None,
                   fence=None, assignment_key=None, head=None) -> int:
    """Clear expectations after a verified DONE/verdict; tombstone it.

    A full complete (kind=None) tombstones the event in the checkpoint
    so a later stale STATUS showing it active cannot recreate its
    expectation via reconcile. A per-kind complete does not tombstone:
    the event's other kinds are still being watched.

    Fencing (F3/F4): when a fencing record/lease exists for the
    assignment, a stale/future/malformed/wrong-event/wrong-head
    fence -- or a missing fence after a takeover (generation > 1) --
    rejects with ValueError and clears nothing (expectation and
    tombstone untouched). A duplicate full complete of an already
    tombstoned event is likewise rejected. Generation-1 legacy
    completes without a fence remain allowed (pre-takeover only).
    """
    if not _strict_event_id(event_id):
        raise ValueError("invalid event_id; complete rejected")
    if fence is not None and not _strict_fence(fence):
        raise ValueError("malformed fence; complete rejected")
    with Locked():
        data = load_registry()
        exps = [e for e in data["expectations"]
                if e.get("event_id") == event_id]
        key = assignment_key or next(
            (e.get("assignment_key") or e.get("semantic_key")
             or e.get("work_key") for e in exps
             if e.get("assignment_key") or e.get("semantic_key")
             or e.get("work_key")), None)
        leases, lease_corrupt = _role_lease_map(data)
        lease_role = next(
            (r for r, l in leases.items()
             if isinstance(l, dict) and l.get("event_id") == event_id),
            None) if not lease_corrupt else None
        if key is None and lease_role is not None:
            key = leases[lease_role].get("assignment_key")
        assignments, fencing_corrupt = _fencing_assignments(data)
        if fencing_corrupt:
            audit("complete_rejected_fence", event_id=event_id,
                  kind=kind, fence=fence, assignment_key=key,
                  reason="corrupt_fencing")
            raise ValueError(
                "complete rejected: corrupt_fencing "
                f"(assignment_key={key})")
        if key is not None and key in assignments:
            check = fence_check(data, assignment_key=key,
                                event_id=event_id, fence=fence,
                                head=head)
            if not check["ok"]:
                audit("complete_rejected_fence", event_id=event_id,
                      kind=kind, fence=fence, assignment_key=key,
                      reason=check["reason"],
                      generation=check.get("generation"))
                raise ValueError(
                    f"complete rejected: {check['reason']} "
                    f"(assignment_key={key})")
        if lease_role is not None:
            lease_fence = leases[lease_role].get("fence", 1)
            if fence is not None and fence != lease_fence:
                audit("complete_rejected_fence", event_id=event_id,
                      kind=kind, fence=fence, reason="stale_fence",
                      generation=lease_fence)
                raise ValueError("complete rejected: stale_fence (lease)")
            if fence is None and _strict_fence(lease_fence) \
                    and lease_fence > 1:
                audit("complete_rejected_fence", event_id=event_id,
                      kind=kind, fence=None, reason="missing_fence",
                      generation=lease_fence)
                raise ValueError("complete rejected: missing_fence")
        if kind is None and not exps and event_id in \
                _checkpoint(data)["completed_events"]:
            audit("complete_rejected_fence", event_id=event_id,
                  kind=kind, fence=fence, reason="duplicate_terminal")
            raise ValueError("complete rejected: duplicate_terminal")
        n = clear_expectations(data, event_id, kind)
        if kind is None:
            _tombstone(data, event_id,
                       _checkpoint(data)["max_status_seq"])
            if lease_role is not None:
                leases = dict(leases)
                del leases[lease_role]
                data["role_leases"] = leases
            if key is not None and key in assignments:
                assignments = dict(assignments)
                rec = dict(assignments[key])
                rec["state"] = "completed"
                assignments[key] = rec
                data["fencing"] = {"assignments": assignments}
        save_registry(data)
        audit("complete", event_id=event_id, kind=kind, cleared=n,
              fence=fence, assignment_key=key)
    return n


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("assign", help="assign/ping a worker (only sanctioned path)")
    a.add_argument("--role", required=True, choices=sorted(ROLE_LABEL))
    a.add_argument("--issue", type=int, required=True)
    a.add_argument("--event-id", required=True)
    a.add_argument("--kind", default="done",
                   choices=["ack", "first-progress", "heartbeat", "done", "verdict"])
    a.add_argument("--threshold-s", type=int, default=600)
    a.add_argument("--ack-threshold-s", type=int, default=60)
    a.add_argument("--comment-file", required=True)
    a.add_argument("--status-lines-file", required=True,
                   help="JSON object {role label: STATUS line, Lead: line}")
    a.add_argument("--open-pr-count", type=int, default=0)
    a.add_argument("--work-key",
                   help="idempotency identity of the work, e.g. "
                        "qa-reverdict:pr153:c49c8e3; default derived "
                        "role:issue:kind[:head] for legacy callers")
    a.add_argument("--head",
                   help="exact head SHA the work targets, if any; "
                        "part of the derived work-key and STATUS line")
    a.add_argument("--action",
                   help="semantic action, e.g. update-branch/fix/verdict; "
                        "default: --kind when a target/head is given")
    a.add_argument("--target",
                   help="semantic target, e.g. pr232, head:<sha>, "
                        "tools/x.py, branch:<name>; same role+issue+"
                        "action+target under a different event/work-key "
                        "is duplicate_existing")
    a.add_argument("--supersede", action="store_true",
                   help="explicitly replace the active assignment for "
                        "the same semantic target (deliberate Lead "
                        "decision; audit-logged)")
    a.add_argument("--dry-run", action="store_true")

    r = sub.add_parser("reconcile-status")
    r.add_argument("--status-file", required=True)
    r.add_argument("--heartbeat-threshold-s", type=int, default=300)

    f = sub.add_parser("fetch-status-reconcile",
                       help="conditional STATUS fetch + reconcile only on "
                            "a fresh body (hook entry point, fail-open)")
    f.add_argument("--url", required=True)
    f.add_argument("--cache-file", required=True)
    f.add_argument("--etag-file", required=True)

    c = sub.add_parser("complete")
    c.add_argument("--event-id", required=True)
    c.add_argument("--kind")
    c.add_argument("--fence", type=int)
    c.add_argument("--assignment-key")
    c.add_argument("--head")

    fc = sub.add_parser("fence-check",
                        help="authoritative merge fence gate (F7)")
    fc.add_argument("--assignment-key", required=True)
    fc.add_argument("--event-id", required=True)
    fc.add_argument("--fence", type=int, required=True)
    fc.add_argument("--head", required=True)

    pf = sub.add_parser("preflight",
                        help="strict JSON input preflight; exit 2 "
                             "one-line ASCII JSON on reject")
    pf.add_argument("--file", required=True)
    pf.add_argument("--allowed-fields",
                    help="comma-separated allowed top-level fields")

    e = sub.add_parser("expect")
    e.add_argument("--role", required=True, choices=sorted(ROLE_LABEL))
    e.add_argument("--issue", type=int, required=True)
    e.add_argument("--event-id", required=True)
    e.add_argument("--kind", default="heartbeat")
    e.add_argument("--threshold-s", type=int, default=300)
    e.add_argument("--next", default="")

    sd = sub.add_parser(
        "seq-regression-diagnostic",
        help="read-only structured diagnosis of STATUS seq vs "
             "registry checkpoint (no secrets, no writes)")
    sd.add_argument("--status-seq", type=int, required=True)

    sub.add_parser("list")
    args = p.parse_args()

    if args.cmd == "assign":
        comment = Path(args.comment_file).read_text(encoding="utf-8")
        _pf = preflight_json_bytes(
            Path(args.status_lines_file).read_bytes(),
            allowed_fields=[*ROLE_LABEL.values(), "Lead"])
        if not _pf["ok"] or not _strict_text(comment):
            print(json.dumps({"ok": False,
                              "reason": _pf.get("reason", "invalid_input"),
                              "writes": 0}, ensure_ascii=True))
            return 2
        lines = _pf["value"]
        result = assign(role=args.role, issue=args.issue, event_id=args.event_id,
                        kind=args.kind, threshold_s=args.threshold_s,
                        ack_threshold_s=args.ack_threshold_s,
                        comment_body=comment, status_lines=lines,
                        open_pr_count=args.open_pr_count, dry_run=args.dry_run,
                        work_key=args.work_key, head=args.head,
                        action=args.action, target=args.target,
                        supersede=args.supersede)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.cmd == "reconcile-status":
        body = Path(args.status_file).read_text(encoding="utf-8")
        print(json.dumps(reconcile(body, heartbeat_threshold_s=args.heartbeat_threshold_s),
                         ensure_ascii=False))
        return 0
    if args.cmd == "fetch-status-reconcile":
        # Fail-open: payload JSON on stdout, exit 0 even on fetch error,
        # so the hook always proceeds to the watchdog check.
        print(json.dumps(fetch_status_and_reconcile(
            args.url, args.cache_file, args.etag_file), ensure_ascii=False))
        return 0
    if args.cmd == "complete":
        try:
            n = complete_event(args.event_id, args.kind,
                               fence=args.fence,
                               assignment_key=args.assignment_key,
                               head=args.head)
        except ValueError as e:
            print(json.dumps({"ok": False, "reason": str(e),
                              "writes": 0}, ensure_ascii=True))
            return 2
        print(json.dumps({"event_id": args.event_id, "cleared": n}))
        return 0
    if args.cmd == "fence-check":
        result = merge_fence_gate(load_registry(),
                                  assignment_key=args.assignment_key,
                                  event_id=args.event_id,
                                  fence=args.fence, head=args.head)
        print(json.dumps(result, ensure_ascii=True))
        return 0 if result["ok"] else 2
    if args.cmd == "preflight":
        try:
            raw = Path(args.file).read_bytes()
        except Exception:
            print(json.dumps({"ok": False, "reason": "invalid_input",
                              "writes": 0}, ensure_ascii=True))
            return 2
        allowed = (args.allowed_fields.split(",")
                   if args.allowed_fields else None)
        result = preflight_json_bytes(raw, allowed_fields=allowed)
        if not result["ok"]:
            print(json.dumps(result, ensure_ascii=True))
            return 2
        print(json.dumps({"ok": True, "writes": 0},
                         ensure_ascii=True))
        return 0
    if args.cmd == "expect":
        with Locked():
            data = load_registry()
            exp = upsert_expectation(data, event_id=args.event_id, role=args.role,
                                     issue=args.issue, kind=args.kind,
                                     threshold_s=args.threshold_s,
                                     next_step=args.next, source="manual-expect")
            checkpoint = _checkpoint(data)
            checkpoint["completed_events"].pop(args.event_id, None)
            _store_checkpoint(data, checkpoint)
            save_registry(data)
            audit("expect", event_id=args.event_id, kind=args.kind)
        print(json.dumps(exp, ensure_ascii=False))
        return 0
    if args.cmd == "seq-regression-diagnostic":
        data = load_registry()
        known_max = _checkpoint(data)["max_status_seq"]
        print(json.dumps(
            seq_regression_diagnostic(data, args.status_seq, known_max),
            ensure_ascii=False, sort_keys=True))
        return 0
    if args.cmd == "list":
        print(json.dumps(load_registry(), ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
