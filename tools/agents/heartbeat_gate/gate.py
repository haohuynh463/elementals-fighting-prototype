"""Heartbeat bypass enforcement gate (Issue #141). Pure, fail-closed.

Contract (F1/F2/F3, QA verdict 8085317036):
- Freshness and replay checks are mandatory: callers must pass ``now``
  and ``seen_fingerprints``; omitting either is invalid, never a bypass.
- ``timestamp``/``now`` must be finite, non-negative numbers (bool,
  string, None, NaN, +/-Inf and huge ints are invalid, no exception).
- ``seen_fingerprints`` must be a set/frozenset/list/tuple of
  ``(event_id, role, progress, bell_sha)`` string tuples; any corrupt
  container or entry is invalid, never a TypeError.
- Optional ``ttl_deadline``/``lease_expires_at`` (alias ``ttl``), when
  present, must be finite numbers strictly after ``now``.
- Unchanged progress for the same event/role is not a valid heartbeat,
  even with a fresh bell_sha.
- Every invalid result is ``valid=False, reset=False, ping_within_s=120``.
"""
import math

ROLES = {"lead", "gameplay", "presentation", "platform", "qa", "content"}
MAX_AGE_S = 300


def _bad(reason):
    return {"valid": False, "reason": reason, "reset": False,
            "ping_within_s": 120}


def _finite_nonnegative(value):
    """True only for a real, finite, non-negative int/float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value)) and value >= 0
    except (OverflowError, ValueError):
        return False


def _valid_fingerprint(entry):
    return (isinstance(entry, (tuple, list)) and len(entry) == 4
            and all(isinstance(x, str) and x.strip() for x in entry))


def validate_heartbeat(h, event_id, role, bell_shas,
                       seen_fingerprints=None, now=None):
    if not isinstance(h, dict):
        return _bad("not_dict")
    if not isinstance(event_id, str) or not event_id.strip():
        return _bad("invalid_event")
    if not isinstance(role, str) or role not in ROLES:
        return _bad("invalid_role")
    if not isinstance(h.get("event_id"), str) or h.get("event_id") != event_id:
        return _bad("wrong_event")
    if not isinstance(h.get("role"), str) or h.get("role") != role:
        return _bad("wrong_role")
    progress = h.get("progress")
    if (not isinstance(progress, str) or len(progress.split()) < 3
            or len(set(progress.split())) < 2):
        return _bad("empty_progress")
    progress = " ".join(progress.split())
    bell = h.get("bell_sha")
    if not isinstance(bell, str) or not bell.strip():
        return _bad("no_bell")
    if isinstance(bell_shas, (str, bytes)) or not isinstance(
            bell_shas, (set, frozenset, list, tuple)):
        return _bad("invalid_bell_set")
    if any(not isinstance(x, str) or not x.strip() for x in bell_shas):
        return _bad("invalid_bell_set")
    if bell not in set(bell_shas):
        return _bad("no_bell")
    # Freshness is mandatory: missing/corrupt now or timestamp fails closed.
    if now is None:
        return _bad("missing_now")
    if not _finite_nonnegative(now):
        return _bad("invalid_now")
    ts = h.get("timestamp")
    if not _finite_nonnegative(ts):
        return _bad("invalid_timestamp")
    if ts > now or now - ts > MAX_AGE_S:
        return _bad("expired_heartbeat")
    # Optional ttl/lease, when present, must be finite and in the future.
    for field in ("ttl_deadline", "lease_expires_at", "ttl"):
        if field in h:
            value = h[field]
            if not _finite_nonnegative(value):
                return _bad("invalid_" + field)
            if value <= now:
                return _bad("expired_" + field)
    # Replay/unchanged-progress checks are mandatory.
    if seen_fingerprints is None:
        return _bad("missing_seen_fingerprints")
    if isinstance(seen_fingerprints, (str, bytes, dict)) or not isinstance(
            seen_fingerprints, (set, frozenset, list, tuple)):
        return _bad("invalid_seen_fingerprints")
    seen = []
    for entry in seen_fingerprints:
        if not _valid_fingerprint(entry):
            return _bad("invalid_seen_fingerprints")
        seen.append((entry[0], entry[1],
                     " ".join(entry[2].split()), entry[3]))
    fingerprint = (event_id, role, progress, bell)
    if fingerprint in seen:
        return _bad("replay")
    if any(e == event_id and r == role and p == progress
           for e, r, p, _b in seen):
        return _bad("unchanged_progress")
    if h.get("replay"):
        return _bad("replay")
    return {"valid": True, "reason": "ok", "reset": True,
            "fingerprint": fingerprint}
