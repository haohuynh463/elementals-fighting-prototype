#!/usr/bin/env python3
"""Lead watchdog expectation registry + trace-ingest watermark.

Issue #259, event platform-watchdog-expectation-trace-20261228-1104.

Problem (pickup sync cf576d4: Platform pickup 262s vs target <=60s):
the Lead watchdog could (a) lose the expectation for an assignment that
is still active, so an overdue worker is never pinged, and (b) ping a
worker oan (unfairly) when the trace ingest itself was lagging, i.e.
the CLAIM/HEARTBEAT existed on GitHub but had not been ingested yet.

Invariants enforced here, all fail-closed and deterministic (no I/O,
no network; callers feed ASSIGN / trace events and a clock):

1. An active assignment never loses its expectation.
   - Re-registering the same (event_id, fence) is idempotent: it
     returns the existing expectation untouched (assigned_at, ack and
     trace progress are preserved, never reset).
   - A stale assignment replay with a lower fence is rejected.
   - Snapshot/restore round-trips active expectations; a corrupt or
     malformed snapshot raises instead of silently dropping state.
   - If evaluate() is told an assignment is active but no expectation
     exists (expectation missing / lost), the decision is
     ``rebuild_expectation`` -- never a worker ping, never silence.

2. DONE/ACCEPT close an expectation only at the matching fence.
   - A DONE/ACCEPT trace whose fence differs from the active fence
     does not close it (stale trace from a superseded round).
   - Duplicate DONE/ACCEPT at the closing fence is idempotent.
   - A closed expectation is a tombstone: replaying the assignment
     at the same or a lower fence does not resurrect it.  Only a
     strictly higher fence opens a new expectation.

3. Trace lag never causes an unfair ping.
   - The registry tracks a trace-ingest watermark (the newest trace
     timestamp/sequence actually ingested).
   - evaluate() suppresses overdue pings while the ingest watermark
     is stale relative to ``now`` (decision ``defer_trace_lag``),
     because the missing CLAIM/HEARTBEAT may already exist upstream.
   - Out-of-order / duplicate trace events never regress
     last_trace_at or the watermark.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

TRACE_KINDS = ("claim", "heartbeat", "pr", "blocked", "done", "accept")
CLOSING_KINDS = ("done", "accept")
ACK_KINDS = ("claim", "heartbeat", "pr", "blocked", "done", "accept")


class WatchdogError(ValueError):
    """Fail-closed validation error; state is never mutated on raise."""


@dataclass
class Expectation:
    event_id: str
    role: str
    work_key: str
    fence: int
    assigned_at: float
    checkpoint_at: float
    deadline_at: float
    state: str = "active"  # active | closed
    acked: bool = False
    last_trace_at: float | None = None
    last_trace_seq: int | None = None
    last_trace_kind: str | None = None
    closed_by: str | None = None
    closed_at: float | None = None
    seen_trace_keys: set = field(default_factory=set)

    def to_dict(self) -> dict:
        return {
            "event_id": self.event_id,
            "role": self.role,
            "work_key": self.work_key,
            "fence": self.fence,
            "assigned_at": self.assigned_at,
            "checkpoint_at": self.checkpoint_at,
            "deadline_at": self.deadline_at,
            "state": self.state,
            "acked": self.acked,
            "last_trace_at": self.last_trace_at,
            "last_trace_seq": self.last_trace_seq,
            "last_trace_kind": self.last_trace_kind,
            "closed_by": self.closed_by,
            "closed_at": self.closed_at,
            "seen_trace_keys": sorted(self.seen_trace_keys),
        }

    @classmethod
    def from_dict(cls, raw) -> "Expectation":
        if not isinstance(raw, dict):
            raise WatchdogError("expectation record is not an object")
        required = (
            "event_id", "role", "work_key", "fence",
            "assigned_at", "checkpoint_at", "deadline_at",
        )
        for key in required:
            if key not in raw:
                raise WatchdogError(f"expectation record missing {key}")
        known = set(required) | {
            "state", "acked", "last_trace_at", "last_trace_seq",
            "last_trace_kind", "closed_by", "closed_at",
            "seen_trace_keys",
        }
        unknown = set(raw) - known
        if unknown:
            raise WatchdogError(
                f"expectation record unknown fields {sorted(unknown)!r}")
        exp = cls(
            event_id=_require_str(raw["event_id"], "event_id"),
            role=_require_str(raw["role"], "role"),
            work_key=_require_str(raw["work_key"], "work_key"),
            fence=_require_fence(raw["fence"]),
            assigned_at=_require_time(raw["assigned_at"], "assigned_at"),
            checkpoint_at=_require_time(raw["checkpoint_at"], "checkpoint_at"),
            deadline_at=_require_time(raw["deadline_at"], "deadline_at"),
        )
        if not (exp.assigned_at <= exp.checkpoint_at <= exp.deadline_at):
            raise WatchdogError(
                "assigned <= checkpoint <= deadline required")
        state = raw.get("state", "active")
        if state not in ("active", "closed"):
            raise WatchdogError(f"unknown expectation state {state!r}")
        exp.state = state
        exp.acked = _require_bool(raw.get("acked", False), "acked")
        exp.last_trace_at = _require_time_or_none(
            raw.get("last_trace_at"), "last_trace_at")
        exp.last_trace_seq = _require_seq_or_none(
            raw.get("last_trace_seq"), "last_trace_seq")
        exp.last_trace_kind = _require_enum_or_none(
            raw.get("last_trace_kind"), TRACE_KINDS, "last_trace_kind")
        trace_fields = (exp.last_trace_at, exp.last_trace_seq,
                        exp.last_trace_kind)
        if any(v is None for v in trace_fields) and \
                not all(v is None for v in trace_fields):
            raise WatchdogError(
                "last_trace_at/last_trace_seq/last_trace_kind must be "
                "all set or all null")
        if trace_fields[0] is not None and not exp.acked:
            raise WatchdogError("trace recorded but acked is false")
        exp.closed_by = _require_enum_or_none(
            raw.get("closed_by"), CLOSING_KINDS, "closed_by")
        exp.closed_at = _require_time_or_none(
            raw.get("closed_at"), "closed_at")
        seen = raw.get("seen_trace_keys", [])
        if not isinstance(seen, list) or not all(
                isinstance(k, str) and k for k in seen):
            raise WatchdogError(
                "seen_trace_keys must be a list of non-empty strings")
        exp.seen_trace_keys = set(seen)
        if exp.state == "closed":
            if exp.closed_by not in CLOSING_KINDS or exp.closed_at is None:
                raise WatchdogError(
                    "closed expectation requires done/accept + closed_at")
        elif exp.closed_by is not None or exp.closed_at is not None:
            raise WatchdogError(
                "active expectation must not carry closed_by/closed_at")
        return exp

def _require_str(value, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WatchdogError(f"{name} must be a non-empty string")
    return value


def _require_fence(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise WatchdogError("fence must be a non-negative int")
    return value


def _require_time(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WatchdogError(f"{name} must be a number (epoch seconds)")
    value = float(value)
    # NaN comparisons are always false and Inf never becomes overdue:
    # either would silently disable pinging, so both fail closed.
    if not math.isfinite(value) or value < 0:
        raise WatchdogError(
            f"{name} must be a finite, non-negative epoch time")
    return value


def _require_time_or_none(value, name: str) -> float | None:
    return None if value is None else _require_time(value, name)


def _require_seq_or_none(value, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise WatchdogError(f"{name} must be a non-negative int or null")
    return value


def _require_bool(value, name: str) -> bool:
    if not isinstance(value, bool):
        raise WatchdogError(f"{name} must be a bool")
    return value


def _require_enum_or_none(value, allowed, name: str) -> str | None:
    if value is None:
        return None
    if value not in allowed:
        raise WatchdogError(f"{name} must be one of {allowed!r} or null")
    return value


def _require_timeout(value, name: str) -> float:
    value = _require_time(value, name)
    if value <= 0:
        raise WatchdogError(f"{name} must be positive")
    return value


@dataclass
class Decision:
    action: str  # ping | defer_trace_lag | rebuild_expectation | none
    event_id: str
    reason: str


class ExpectationRegistry:
    """Expectations keyed by event_id, plus a trace-ingest watermark."""

    def __init__(self, *, ack_timeout_s: float = 60.0,
                 heartbeat_timeout_s: float = 300.0,
                 max_trace_lag_s: float = 120.0):
        self.ack_timeout_s = _require_timeout(
            ack_timeout_s, "ack_timeout_s")
        self.heartbeat_timeout_s = _require_timeout(
            heartbeat_timeout_s, "heartbeat_timeout_s")
        self.max_trace_lag_s = _require_timeout(
            max_trace_lag_s, "max_trace_lag_s")
        self._expectations: dict[str, Expectation] = {}
        # Trace-ingest watermark: newest trace actually ingested.
        self.trace_watermark_at: float | None = None
        self.trace_watermark_seq: int | None = None

    # -- assignment -------------------------------------------------
    def register_assignment(self, *, event_id, role, work_key, fence,
                            assigned_at, checkpoint_at, deadline_at):
        """Register (or idempotently re-register) an assignment.

        Returns (expectation, status) where status is one of
        ``created``, ``duplicate`` (same event+fence, untouched),
        ``superseded`` (higher fence replaced an active expectation),
        ``reopened`` (higher fence after close).
        A lower fence than the stored one raises WatchdogError
        (stale replay); the stored expectation is left untouched.
        """
        event_id = _require_str(event_id, "event_id")
        role = _require_str(role, "role")
        work_key = _require_str(work_key, "work_key")
        fence = _require_fence(fence)
        assigned_at = _require_time(assigned_at, "assigned_at")
        checkpoint_at = _require_time(checkpoint_at, "checkpoint_at")
        deadline_at = _require_time(deadline_at, "deadline_at")
        if deadline_at < checkpoint_at or checkpoint_at < assigned_at:
            raise WatchdogError("assigned <= checkpoint <= deadline required")

        existing = self._expectations.get(event_id)
        if existing is not None:
            if fence < existing.fence:
                raise WatchdogError(
                    f"stale assignment fence {fence} < {existing.fence} "
                    f"for {event_id}; expectation preserved")
            if fence == existing.fence:
                # Duplicate registration must not reset ack/trace
                # progress or resurrect a closed expectation.
                return existing, "duplicate"
            status = "reopened" if existing.state == "closed" else "superseded"
        else:
            status = "created"

        exp = Expectation(
            event_id=event_id,
            role=role,
            work_key=work_key,
            fence=fence,
            assigned_at=assigned_at,
            checkpoint_at=checkpoint_at,
            deadline_at=deadline_at,
        )
        self._expectations[event_id] = exp
        return exp, status

    def get(self, event_id: str) -> Expectation | None:
        return self._expectations.get(event_id)

    # -- trace ingest ------------------------------------------------
    def ingest_trace(self, *, event_id, kind, fence, seq, at):
        """Ingest one worker trace event.

        Returns a status string: ``recorded``, ``closed``,
        ``duplicate``, ``stale_seq``, ``stale_fence`` or
        ``missing_expectation``.  Only ``recorded``/``closed`` mutate
        the expectation; the watermark advances on every ingested
        trace that is not a duplicate/stale replay, and never
        regresses.
        """
        event_id = _require_str(event_id, "event_id")
        if kind not in TRACE_KINDS:
            raise WatchdogError(f"unknown trace kind {kind!r}")
        fence = _require_fence(fence)
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
            raise WatchdogError("seq must be a non-negative int")
        at = _require_time(at, "at")

        exp = self._expectations.get(event_id)
        if exp is None:
            # Expectation missing: surface it, do not invent state
            # and do not advance the watermark past an event we
            # could not attribute.
            return "missing_expectation"

        key = f"{kind}:{fence}:{seq}"
        if key in exp.seen_trace_keys:
            return "duplicate"
        if fence != exp.fence:
            # Trace from a superseded (or not-yet-registered) round:
            # in particular a stale DONE/ACCEPT must not close the
            # active expectation.
            return "stale_fence"
        if exp.last_trace_seq is not None and seq < exp.last_trace_seq:
            return "stale_seq"
        if exp.state == "closed":
            # Same-fence trace after close: duplicate DONE/ACCEPT is
            # idempotent, anything else is a late replay.  Neither
            # reopens the expectation.
            exp.seen_trace_keys.add(key)
            return "duplicate" if kind in CLOSING_KINDS else "stale_seq"

        exp.seen_trace_keys.add(key)
        if exp.last_trace_at is None or at > exp.last_trace_at:
            exp.last_trace_at = at
            exp.last_trace_kind = kind
        exp.last_trace_seq = seq
        if kind in ACK_KINDS:
            exp.acked = True
        if self.trace_watermark_at is None or at > self.trace_watermark_at:
            self.trace_watermark_at = at
        if self.trace_watermark_seq is None or seq > self.trace_watermark_seq:
            self.trace_watermark_seq = seq

        if kind in CLOSING_KINDS:
            exp.state = "closed"
            exp.closed_by = kind
            exp.closed_at = at
            return "closed"
        return "recorded"

    def note_trace_ingest(self, *, at, seq=None):
        """Advance the ingest watermark for a trace batch with no
        worker event (e.g. an empty poll that proves ingest is fresh).
        The watermark never regresses."""
        at = _require_time(at, "at")
        if self.trace_watermark_at is None or at > self.trace_watermark_at:
            self.trace_watermark_at = at
        if seq is not None:
            if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
                raise WatchdogError("seq must be a non-negative int")
            if self.trace_watermark_seq is None or seq > self.trace_watermark_seq:
                self.trace_watermark_seq = seq

    def trace_lag_s(self, now: float) -> float | None:
        """Seconds since the ingest watermark, or None if no trace
        has ever been ingested (lag unknown -> treat as lagging)."""
        now = _require_time(now, "now")
        if self.trace_watermark_at is None:
            return None
        return max(0.0, now - self.trace_watermark_at)

    # -- evaluation ---------------------------------------------------
    def evaluate(self, *, now, active_assignments=()):
        """Return ping decisions for every known/active assignment.

        ``active_assignments`` is the caller's source of truth for
        which event_ids are currently assigned (e.g. STATUS lines).
        An active assignment with no expectation yields
        ``rebuild_expectation`` instead of silence or a worker ping.
        Overdue pings are deferred while trace ingest is lagging.
        """
        now = _require_time(now, "now")
        lag = self.trace_lag_s(now)
        lagging = lag is None or lag > self.max_trace_lag_s
        decisions: list[Decision] = []

        if isinstance(active_assignments, (str, bytes)) or \
                not hasattr(active_assignments, "__iter__"):
            raise WatchdogError(
                "active_assignments must be an iterable of event_ids")
        seen_ids = set()
        for event_id in active_assignments:
            event_id = _require_str(event_id, "active_assignments entry")
            if event_id in seen_ids:
                continue
            seen_ids.add(event_id)
            if event_id not in self._expectations:
                decisions.append(Decision(
                    "rebuild_expectation", event_id,
                    "assignment active but expectation missing; "
                    "rebuild from ASSIGN, do not ping worker"))
        for event_id, exp in sorted(self._expectations.items()):
            if exp.state == "closed":
                continue
            if not exp.acked and now - exp.assigned_at > self.ack_timeout_s:
                overdue = (
                    f"no ACK/CLAIM {now - exp.assigned_at:.0f}s after "
                    f"assign (timeout {self.ack_timeout_s:.0f}s)")
            elif (exp.acked and exp.last_trace_at is not None
                  and now - exp.last_trace_at > self.heartbeat_timeout_s
                  and now < exp.deadline_at):
                overdue = (
                    f"no trace {now - exp.last_trace_at:.0f}s "
                    f"(heartbeat timeout {self.heartbeat_timeout_s:.0f}s)")
            elif now > exp.deadline_at:
                overdue = "past deadline without DONE/ACCEPT"
            else:
                continue
            if lagging:
                lag_text = "unknown" if lag is None else f"{lag:.0f}s"
                decisions.append(Decision(
                    "defer_trace_lag", event_id,
                    f"{overdue}; trace ingest lag {lag_text} > "
                    f"{self.max_trace_lag_s:.0f}s, ping deferred"))
            else:
                decisions.append(Decision("ping", event_id, overdue))
        return decisions

    # -- persistence --------------------------------------------------
    def snapshot(self) -> str:
        return json.dumps({
            "version": 1,
            "trace_watermark_at": self.trace_watermark_at,
            "trace_watermark_seq": self.trace_watermark_seq,
            "expectations": [
                exp.to_dict()
                for _, exp in sorted(self._expectations.items())
            ],
        }, sort_keys=True)

    @classmethod
    def restore(cls, payload: str, **kwargs) -> "ExpectationRegistry":
        """Restore from snapshot(); corrupt input raises, never
        silently returns an empty registry (expectation loss).

        Every field is type-checked fail-closed (finite times,
        bool acked, int-or-null seq, enum-or-null kinds, validated
        watermark): a malformed snapshot raises WatchdogError here
        instead of being accepted and crashing evaluate() later.
        """
        if not isinstance(payload, str):
            raise WatchdogError("snapshot payload must be a string")

        def _no_duplicate_keys(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise WatchdogError(
                        f"corrupt snapshot: duplicate key {key!r}")
                obj[key] = value
            return obj

        try:
            raw = json.loads(payload, object_pairs_hook=_no_duplicate_keys)
        except WatchdogError:
            raise
        except (TypeError, ValueError, RecursionError) as exc:
            raise WatchdogError(f"corrupt snapshot: {exc}") from exc
        if not isinstance(raw, dict):
            raise WatchdogError("snapshot is not an object")
        unknown = set(raw) - {"version", "trace_watermark_at",
                              "trace_watermark_seq", "expectations"}
        if unknown:
            raise WatchdogError(
                f"snapshot unknown fields {sorted(unknown)!r}")
        version = raw.get("version")
        if isinstance(version, bool) or version != 1:
            raise WatchdogError("unsupported snapshot version")
        records = raw.get("expectations")
        if not isinstance(records, list):
            raise WatchdogError("snapshot expectations is not a list")
        watermark_at = _require_time_or_none(
            raw.get("trace_watermark_at"), "trace_watermark_at")
        watermark_seq = _require_seq_or_none(
            raw.get("trace_watermark_seq"), "trace_watermark_seq")
        registry = cls(**kwargs)
        for record in records:
            exp = Expectation.from_dict(record)
            existing = registry._expectations.get(exp.event_id)
            if existing is not None:
                # Duplicate records: keep the higher fence; a closed
                # record wins over an active one at the same fence.
                if exp.fence < existing.fence:
                    continue
                if exp.fence == existing.fence and existing.state == "closed":
                    continue
            registry._expectations[exp.event_id] = exp
        registry.trace_watermark_at = watermark_at
        registry.trace_watermark_seq = watermark_seq
        return registry
