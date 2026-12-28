"""Durable coordinator + registry recovery (Issue #315).

Published successor to the Lead-machine stage2-workorder coordinator,
per docs/agents/coordinator-registry-recovery.md. Interface required by
chunked_sync.validate_coordinator_contract: assign, publish_status,
emit_token, registry_checkpoint (all callable on a Coordinator).

Durability contract:
- Registry state persists atomically: write tmp in same dir, fsync,
  os.replace, fsync dir. A crash leaves old or new state, never torn.
- Every save carries a sha256 checksum over the canonical state JSON;
  load rejects corrupt/truncated/duplicate-key/checksum-mismatch
  state fail-closed with zero writes.
- assign reserves the next seq and persists BEFORE publish, so a crash
  between reserve and publish leaves a proven reserved-but-unpublished
  seq. Recovery never re-publishes a reserved seq and never writes a
  seq <= checkpoint; an unproven gap fails closed.
- Legacy locked inboxes (#141/#259) and stale inbox pointers are
  refused before any write. Token emission is idempotent per event.
No secrets are read, stored, or logged.
"""
import fcntl
import hashlib
import json
import os
import re
import tempfile

SCHEMA_VERSION = 1
CANONICAL_INBOX_ISSUE = 315
LEGACY_LOCKED_INBOXES = frozenset({141, 259})
MAX_RECOVERY_GAP = 16
ROLES = frozenset({"lead", "gameplay", "presentation", "platform",
                   "qa", "content", "flex"})
_EVENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_PHASES = frozenset({"reserved", "published"})


class CoordinatorError(ValueError):
    """Fail-closed coordinator/registry error; zero writes on raise."""


def _strict_int(value, name, minimum=0):
    if type(value) is not int or value < minimum:
        raise CoordinatorError(f"{name} must be int >= {minimum}: {value!r}")
    return value


def _canonical(state):
    return json.dumps(state, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def _checksum(state):
    return hashlib.sha256(_canonical(state)).hexdigest()


def _no_dupes(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise CoordinatorError(f"duplicate registry key: {key!r}")
        obj[key] = value
    return obj


def _empty_state():
    return {"schema_version": SCHEMA_VERSION, "checkpoint_seq": 0,
            "published_seq": 0, "expectations": {}, "tokens": {},
            "inbox": {"issue": CANONICAL_INBOX_ISSUE, "generation": 1,
                      "version": 1}}


def _validate_state(state):
    if not isinstance(state, dict) or set(state) != {
            "schema_version", "checkpoint_seq", "published_seq",
            "expectations", "tokens", "inbox"}:
        raise CoordinatorError("corrupt registry state shape")
    if state["schema_version"] != SCHEMA_VERSION or \
            type(state["schema_version"]) is not int:
        raise CoordinatorError("corrupt registry schema_version")
    _strict_int(state["checkpoint_seq"], "checkpoint_seq")
    _strict_int(state["published_seq"], "published_seq")
    if state["checkpoint_seq"] < state["published_seq"]:
        raise CoordinatorError("checkpoint behind published; fail closed")
    if not isinstance(state["expectations"], dict) or \
            not isinstance(state["tokens"], dict):
        raise CoordinatorError("corrupt registry maps")
    for event_id, exp in state["expectations"].items():
        if not isinstance(event_id, str) or not _EVENT_RE.match(event_id) \
                or not isinstance(exp, dict) or set(exp) != {
                    "role", "issue", "phase", "reserved_seq"}:
            raise CoordinatorError("corrupt expectation record")
        if exp["role"] not in ROLES or exp["phase"] not in _PHASES:
            raise CoordinatorError("corrupt expectation role/phase")
        _strict_int(exp["issue"], "issue", 1)
        _strict_int(exp["reserved_seq"], "reserved_seq", 1)
        if exp["reserved_seq"] > state["checkpoint_seq"]:
            raise CoordinatorError("reserved seq beyond checkpoint")
    for role, tok in state["tokens"].items():
        if role not in ROLES or not isinstance(tok, dict) or \
                set(tok) != {"event_id", "seq"}:
            raise CoordinatorError("corrupt token record")
        _strict_int(tok["seq"], "token seq", 1)
    inbox = state["inbox"]
    if not isinstance(inbox, dict) or set(inbox) != {
            "issue", "generation", "version"}:
        raise CoordinatorError("corrupt inbox pointer")
    _strict_int(inbox["issue"], "inbox issue", 1)
    _strict_int(inbox["generation"], "inbox generation", 1)
    _strict_int(inbox["version"], "inbox version", 1)
    if inbox["issue"] in LEGACY_LOCKED_INBOXES:
        raise CoordinatorError("inbox pointer at legacy locked inbox")
    return state


class Coordinator:
    """One registry file; every mutation is flock + atomic save."""

    def __init__(self, registry_path):
        if not isinstance(registry_path, (str, os.PathLike)) or \
                not str(registry_path):
            raise CoordinatorError("registry_path required")
        self.path = os.fspath(registry_path)

    # -- persistence -------------------------------------------------
    def _load_locked(self):
        if not os.path.exists(self.path):
            return _empty_state()
        with open(self.path, "rb") as fh:
            raw = fh.read()
        try:
            doc = json.loads(raw.decode("utf-8"),
                             object_pairs_hook=_no_dupes)
        except CoordinatorError:
            raise
        except Exception as exc:
            raise CoordinatorError(f"corrupt registry file: {exc}") from exc
        if not isinstance(doc, dict) or set(doc) != {"state", "sha256"} \
                or not isinstance(doc["sha256"], str):
            raise CoordinatorError("corrupt registry envelope")
        state = _validate_state(doc["state"])
        if _checksum(state) != doc["sha256"]:
            raise CoordinatorError("registry checksum mismatch; fail closed")
        return state

    def _save_locked(self, state):
        _validate_state(state)
        doc = {"state": state, "sha256": _checksum(state)}
        payload = _canonical(doc)
        directory = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".registry-",
                                   suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
            dir_fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _mutate(self, fn):
        directory = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(directory, exist_ok=True)
        with open(self.path + ".lock", "a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = self._load_locked()
            result, dirty = fn(state)
            if dirty:
                self._save_locked(state)
            return result

    # -- contract interface ------------------------------------------
    def registry_checkpoint(self):
        def read(state):
            return ({"checkpoint_seq": state["checkpoint_seq"],
                     "published_seq": state["published_seq"],
                     "inbox": dict(state["inbox"]),
                     "expectations": len(state["expectations"])}, False)
        return self._mutate(read)

    def assign(self, *, event_id, role, issue, published_seq,
               inbox_generation=None):
        """Reserve next seq for event; idempotent per event_id.

        published_seq is the caller's fresh STATUS seq. Recovery: a
        gap (published, checkpoint] is skipped only when every seq in
        it is proven reserved-but-unpublished by an expectation.
        """
        if not isinstance(event_id, str) or not _EVENT_RE.match(event_id):
            raise CoordinatorError(f"invalid event_id {event_id!r}")
        if role not in ROLES:
            raise CoordinatorError(f"invalid role {role!r}")
        _strict_int(issue, "issue", 1)
        _strict_int(published_seq, "published_seq")
        if issue in LEGACY_LOCKED_INBOXES:
            raise CoordinatorError(f"legacy locked inbox #{issue} refused")
        if inbox_generation is not None:
            _strict_int(inbox_generation, "inbox_generation", 1)

        def do(state):
            if inbox_generation is not None and \
                    inbox_generation != state["inbox"]["generation"]:
                raise CoordinatorError("stale inbox pointer generation")
            existing = state["expectations"].get(event_id)
            if existing is not None:
                if existing["role"] != role or existing["issue"] != issue:
                    raise CoordinatorError(
                        "event_id already assigned with other role/issue")
                return ({"event_id": event_id, "role": role,
                         "issue": issue, "seq": existing["reserved_seq"],
                         "phase": existing["phase"],
                         "idempotent": True}, False)
            checkpoint = state["checkpoint_seq"]
            published = max(published_seq, state["published_seq"])
            if checkpoint == 0 and not state["expectations"]:
                checkpoint = published  # fresh registry seeds at STATUS
            if checkpoint < published:
                raise CoordinatorError(
                    "checkpoint behind published; fail closed")
            gap = list(range(published + 1, checkpoint + 1))
            if len(gap) > MAX_RECOVERY_GAP:
                raise CoordinatorError("recovery gap too large; escalate")
            proven = {e["reserved_seq"] for e in
                      state["expectations"].values()
                      if e["phase"] == "reserved"}
            unproven = [s for s in gap if s not in proven]
            if unproven:
                raise CoordinatorError(
                    f"unproven reserved seqs {unproven}; fail closed, "
                    "zero writes, escalate to Lead with diagnostic")
            seq = checkpoint + 1
            state["checkpoint_seq"] = seq
            state["published_seq"] = published
            state["expectations"][event_id] = {
                "role": role, "issue": issue, "phase": "reserved",
                "reserved_seq": seq}
            return ({"event_id": event_id, "role": role, "issue": issue,
                     "seq": seq, "phase": "reserved",
                     "recovered_gap": gap, "idempotent": False}, True)
        return self._mutate(do)

    def publish_status(self, *, event_id):
        """Mark reserved seq published; idempotent, never regresses."""
        if not isinstance(event_id, str) or not _EVENT_RE.match(event_id):
            raise CoordinatorError(f"invalid event_id {event_id!r}")

        def do(state):
            exp = state["expectations"].get(event_id)
            if exp is None:
                raise CoordinatorError(f"unknown event_id {event_id!r}")
            if exp["phase"] == "published":
                return ({"event_id": event_id, "seq": exp["reserved_seq"],
                         "phase": "published", "idempotent": True}, False)
            exp["phase"] = "published"
            state["published_seq"] = max(state["published_seq"],
                                          exp["reserved_seq"])
            return ({"event_id": event_id, "seq": exp["reserved_seq"],
                     "phase": "published", "idempotent": False}, True)
        return self._mutate(do)

    def emit_token(self, *, role, event_id):
        """Emit wake token for an assigned event; deduped per event."""
        if role not in ROLES:
            raise CoordinatorError(f"invalid role {role!r}")
        if not isinstance(event_id, str) or not _EVENT_RE.match(event_id):
            raise CoordinatorError(f"invalid event_id {event_id!r}")

        def do(state):
            exp = state["expectations"].get(event_id)
            if exp is None or exp["role"] != role:
                raise CoordinatorError("token for unassigned event/role")
            current = state["tokens"].get(role)
            if current and current["event_id"] == event_id:
                return ({"role": role, "event_id": event_id,
                         "token": current["seq"], "idempotent": True},
                        False)
            state["tokens"][role] = {"event_id": event_id,
                                     "seq": exp["reserved_seq"]}
            return ({"role": role, "event_id": event_id,
                     "token": exp["reserved_seq"], "idempotent": False},
                    True)
        return self._mutate(do)

    def rotate_inbox(self, *, successor_issue, generation):
        """Advance canonical inbox pointer; stale generation refused."""
        _strict_int(successor_issue, "successor_issue", 1)
        _strict_int(generation, "generation", 1)
        if successor_issue in LEGACY_LOCKED_INBOXES:
            raise CoordinatorError("successor is legacy locked inbox")

        def do(state):
            current = state["inbox"]
            if generation < current["generation"]:
                raise CoordinatorError("stale inbox rotation generation")
            if generation == current["generation"]:
                if successor_issue != current["issue"]:
                    raise CoordinatorError(
                        "same generation, different successor; one wins")
                return (dict(current, idempotent=True), False)
            state["inbox"] = {"issue": successor_issue,
                              "generation": generation,
                              "version": current["version"] + 1}
            return (dict(state["inbox"], idempotent=False), True)
        return self._mutate(do)
