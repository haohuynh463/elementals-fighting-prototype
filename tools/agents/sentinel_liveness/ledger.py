#!/usr/bin/env python3
"""Sentinel liveness ledger pilot (Issue #259).

Canonical spec: docs/agents/sentinel-liveness-ledger.md (schema_version 1).

Append-only JSONL ledger proving whether a role's Sentinel supervisor is
actually live: strict-validated records, inter-process locked append with
flush/fsync, boundary-only rotation with retention that never silently
deletes unacknowledged gap evidence, heartbeat coalescing compaction and
a terminal-record cap exemption so a segment that fills mid-run can never
deadlock the run's own exit/ack, and a machine-readable live decision
that fails closed (not-live + escalate) on stale heartbeat, dead/reused
PID, abnormal unacknowledged gap, restart loop, or a corrupt ledger.

Pilot only: this module is not wired into production Sentinel, hooks, or
cron, and a hook/cron wake by itself never proves Sentinel is live.
No secrets/tokens/credentials are ever written to the ledger.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX platform
    fcntl = None

SCHEMA_VERSION = 1
ROLES = ("gameplay", "presentation", "platform", "qa", "content", "lead",
         "flex")
EXIT_REASONS = ("event", "timeout", "error", "stopped", "max_cycles", "killed")
STALE_AFTER_SECONDS = 90
ABNORMAL_GAP_SECONDS = 300
RESTART_LOOP_LIMIT = 5
RESTART_LOOP_WINDOW_SECONDS = 600
# A run that stayed up at least this long breaks the consecutive-failure
# streak: its killed/error restart backoff resets to the first step
# instead of the lifetime-cumulative restart_count cap (300s).
HEALTHY_RUN_SECONDS = 300
BACKOFF_BASE_SECONDS = 5
BACKOFF_CAP_SECONDS = 300
MAX_LINE_BYTES = 8192
DEFAULT_MAX_BYTES = 262144
DEFAULT_RETENTION = 4

MAX_PID = 4194304
MAX_SEQ = 9007199254740991  # 2**53 - 1, exact in every JSON reader
MAX_POLL_SECONDS = 3600
MAX_RUNTIME_SECONDS = 86400
MAX_GAP_SECONDS = 2592000  # 30 days
MAX_BACKOFF_SECONDS = 3600
MAX_RESTART_COUNT = 1000000

_IDENTITY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}:[0-9]{1,20}$")
_TOKEN_RE = re.compile(r"^(none|[0-9]{1,20})$")
_EVENT_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_TS_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})"
    r"(Z|[+-]\d{2}:\d{2})$"
)
_SECRET_MARKERS = ("secret", "password", "credential", "ghp_", "github_pat_",
                   "api_key", "apikey", "bearer ")


class LedgerError(Exception):
    """Fail-closed ledger error with a stable machine-readable code."""

    def __init__(self, code, detail=""):
        self.code = code
        self.detail = detail
        super().__init__(code + (":" + detail if detail else ""))


class LedgerCorrupt(LedgerError):
    def __init__(self, detail, valid_prefix_records=0):
        super().__init__("ledger_corrupt", detail)
        self.valid_prefix_records = valid_prefix_records


# --------------------------------------------------------------------------
# Strict scalar validation. No coercion anywhere: bool is not int, float is
# not int, numeric strings are not numbers, naive timestamps are invalid.
# --------------------------------------------------------------------------

def _is_int(value):
    return type(value) is int


def _check_int(record, field, lo, hi):
    value = record[field]
    if not _is_int(value) or value < lo or value > hi:
        raise LedgerError("invalid_record", "%s out of domain" % field)
    return value


def _check_str(record, field, pattern):
    value = record[field]
    if type(value) is not str or not pattern.match(value):
        raise LedgerError("invalid_record", "%s malformed" % field)
    lowered = value.lower()
    if any(marker in lowered for marker in _SECRET_MARKERS):
        raise LedgerError("invalid_record", "%s secret-like" % field)
    return value


def parse_timestamp(value, field="timestamp"):
    """Strict ISO 8601 whole-second timestamp with timezone -> datetime."""
    if type(value) is not str:
        raise LedgerError("invalid_record", "%s not a string" % field)
    match = _TS_RE.match(value)
    if not match:
        raise LedgerError("invalid_record", "%s not ISO8601+tz" % field)
    year = int(match.group(1))
    if year < 2020 or year > 2100:
        raise LedgerError("invalid_record", "%s year out of domain" % field)
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise LedgerError("invalid_record", "%s unparseable" % field)
    if parsed.tzinfo is None:
        raise LedgerError("invalid_record", "%s naive" % field)
    return parsed


def format_timestamp(moment):
    if not isinstance(moment, datetime):
        raise LedgerError("invalid_record", "not a datetime")
    if moment.tzinfo is None:
        raise LedgerError("invalid_record", "naive datetime")
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _check_ts(record, field):
    return parse_timestamp(record[field], field)


def _check_role(record):
    if type(record["role"]) is not str or record["role"] not in ROLES:
        raise LedgerError("invalid_record", "role unknown")
    return record["role"]


def _check_identity(record, pid_field, identity_field):
    _check_int(record, pid_field, 1, MAX_PID)
    _check_str(record, identity_field, _IDENTITY_RE)


def _check_run_params(record):
    _check_str(record, "baseline_token", _TOKEN_RE)
    _check_int(record, "baseline_seq", 0, MAX_SEQ)
    _check_int(record, "poll_seconds", 1, MAX_POLL_SECONDS)
    _check_int(record, "max_runtime_seconds", 1, MAX_RUNTIME_SECONDS)


# Exact required-field set per event type. Missing or extra fields reject.
_FIELDS = {
    "started": {
        "schema_version", "event_type", "role", "supervisor_pid",
        "supervisor_identity", "child_pid", "child_identity", "started_at",
        "baseline_token", "baseline_seq", "poll_seconds",
        "max_runtime_seconds",
    },
    "heartbeat": {
        "schema_version", "event_type", "role", "supervisor_pid",
        "supervisor_identity", "child_pid", "child_identity",
        "heartbeat_at", "seq",
    },
    "exited": {
        "schema_version", "event_type", "role", "supervisor_pid",
        "supervisor_identity", "child_pid", "child_identity", "started_at",
        "exit_at", "exit_code", "exit_reason", "event_key", "event_seq",
    },
    "acked": {
        "schema_version", "event_type", "role", "supervisor_pid",
        "supervisor_identity", "event_key", "event_seq", "acked_at",
    },
    "restarted": {
        "schema_version", "event_type", "role",
        "previous_supervisor_pid", "previous_supervisor_identity",
        "previous_child_pid", "previous_child_identity", "previous_exit_at",
        "supervisor_pid", "supervisor_identity", "child_pid",
        "child_identity", "restarted_at", "gap_seconds", "restart_count",
        "backoff_seconds", "baseline_token", "baseline_seq", "poll_seconds",
        "max_runtime_seconds",
    },
}

# Primary timestamp field per event type (chain ordering uses this).
_PRIMARY_TS = {
    "started": "started_at",
    "heartbeat": "heartbeat_at",
    "exited": "exit_at",
    "acked": "acked_at",
    "restarted": "restarted_at",
}


def validate_record(record):
    """Validate one record structurally. Returns it or raises LedgerError."""
    if type(record) is not dict:
        raise LedgerError("invalid_record", "not an object")
    if any(type(key) is not str for key in record):
        raise LedgerError("invalid_record", "non-string field name")
    event_type = record.get("event_type")
    # Type-check before any dict/set lookup: an unhashable event_type
    # (list/dict from a corrupt ledger line) must fail closed with
    # LedgerError, never a raw TypeError.
    if type(event_type) is not str or event_type not in _FIELDS:
        raise LedgerError("invalid_record", "event_type unknown")
    if set(record.keys()) != _FIELDS[event_type]:
        raise LedgerError(
            "invalid_record",
            "field set mismatch for %s" % event_type)
    if not _is_int(record["schema_version"]) \
            or record["schema_version"] != SCHEMA_VERSION:
        raise LedgerError("invalid_record", "schema_version unsupported")
    _check_role(record)

    if event_type == "started":
        _check_identity(record, "supervisor_pid", "supervisor_identity")
        _check_identity(record, "child_pid", "child_identity")
        if record["supervisor_pid"] == record["child_pid"]:
            raise LedgerError("invalid_record", "supervisor==child pid")
        _check_ts(record, "started_at")
        _check_run_params(record)
    elif event_type == "heartbeat":
        _check_identity(record, "supervisor_pid", "supervisor_identity")
        _check_identity(record, "child_pid", "child_identity")
        _check_ts(record, "heartbeat_at")
        _check_int(record, "seq", 0, MAX_SEQ)
    elif event_type == "exited":
        _check_identity(record, "supervisor_pid", "supervisor_identity")
        _check_identity(record, "child_pid", "child_identity")
        started = _check_ts(record, "started_at")
        exit_at = _check_ts(record, "exit_at")
        if exit_at < started:
            raise LedgerError("invalid_record", "exit before start")
        _check_int(record, "exit_code", -128, 255)
        if type(record["exit_reason"]) is not str \
                or record["exit_reason"] not in EXIT_REASONS:
            raise LedgerError("invalid_record", "exit_reason unknown")
        if record["exit_reason"] == "event":
            _check_str(record, "event_key", _EVENT_KEY_RE)
            _check_int(record, "event_seq", 0, MAX_SEQ)
        else:
            if record["event_key"] is not None \
                    or record["event_seq"] is not None:
                raise LedgerError(
                    "invalid_record",
                    "event fields only for exit_reason=event")
    elif event_type == "acked":
        _check_identity(record, "supervisor_pid", "supervisor_identity")
        _check_str(record, "event_key", _EVENT_KEY_RE)
        _check_int(record, "event_seq", 0, MAX_SEQ)
        _check_ts(record, "acked_at")
    elif event_type == "restarted":
        _check_identity(record, "previous_supervisor_pid",
                        "previous_supervisor_identity")
        _check_identity(record, "previous_child_pid",
                        "previous_child_identity")
        _check_identity(record, "supervisor_pid", "supervisor_identity")
        _check_identity(record, "child_pid", "child_identity")
        if record["supervisor_pid"] == record["child_pid"]:
            raise LedgerError("invalid_record", "supervisor==child pid")
        previous_exit = _check_ts(record, "previous_exit_at")
        restarted = _check_ts(record, "restarted_at")
        if restarted < previous_exit:
            raise LedgerError("invalid_record", "restart before exit")
        _check_int(record, "gap_seconds", 0, MAX_GAP_SECONDS)
        actual_gap = int((restarted - previous_exit).total_seconds())
        if record["gap_seconds"] != actual_gap:
            raise LedgerError("invalid_record", "gap_seconds mismatch")
        _check_int(record, "restart_count", 1, MAX_RESTART_COUNT)
        _check_int(record, "backoff_seconds", 0, MAX_BACKOFF_SECONDS)
        if record["backoff_seconds"] > record["gap_seconds"]:
            raise LedgerError("invalid_record", "backoff exceeds gap")
        # A reused PID is only acceptable with a different process
        # identity; identical pid+identity is the same process claiming
        # to have restarted, which is a duplicate supervisor.
        if record["supervisor_pid"] == record["previous_supervisor_pid"] \
                and record["supervisor_identity"] \
                == record["previous_supervisor_identity"]:
            raise LedgerError("invalid_record", "restart same identity")
        _check_run_params(record)
    return record


def boot_id_of(identity):
    """Boot-id prefix of a "<boot_id>:<start_ticks>" identity, or None."""
    if type(identity) is not str or ":" not in identity:
        return None
    boot = identity.split(":", 1)[0]
    return boot or None


def required_backoff_seconds(exit_reason, restart_count, boot_changed=False,
                             prior_run_seconds=None):
    """Deterministic restart backoff after a failed run.

    Clean exits (event/stopped/max_cycles/timeout) may restart
    immediately: a max-runtime timeout is the normal idle cycle, so
    its backoff is capped at 0s (no jitter; one supervisor per role,
    flock serializes restarts). error/killed exits back off
    5, 10, 20, ... capped at 300s by consecutive-failure count.

    Two resets keep a VM reboot from paying the cap twice (incident
    2026-12-28: child killed -9, boot-identity changed, gap already
    covered VM downtime yet a further 300s backoff was charged):
    - boot_changed: the previous run died on a different boot, so the
      downtime itself was the backoff; restart immediately (0s) so an
      autostart-after-boot path is never delayed by stale history.
    - prior_run_seconds >= HEALTHY_RUN_SECONDS: a long healthy run
      breaks the failure streak, so the effective count resets to the
      first step (5s) instead of the lifetime restart_count.
    Same-boot short-run failures keep the full exponential backoff,
    so a crash loop is still throttled and restart_loop still fires.
    """
    if type(exit_reason) is not str or exit_reason not in EXIT_REASONS:
        raise LedgerError("invalid_record", "exit_reason unknown")
    if not _is_int(restart_count) or restart_count < 1 \
            or restart_count > MAX_RESTART_COUNT:
        raise LedgerError("invalid_record", "restart_count out of domain")
    if type(boot_changed) is not bool:
        raise LedgerError("invalid_record", "boot_changed not bool")
    if prior_run_seconds is not None and (
            not _is_int(prior_run_seconds) or prior_run_seconds < 0
            or prior_run_seconds > MAX_GAP_SECONDS):
        raise LedgerError("invalid_record", "prior_run_seconds domain")
    if exit_reason in ("event", "stopped", "max_cycles", "timeout"):
        return 0
    if boot_changed:
        return 0
    effective = restart_count
    if prior_run_seconds is not None \
            and prior_run_seconds >= HEALTHY_RUN_SECONDS:
        effective = 1
    exponent = min(effective - 1, 6)
    return min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * (2 ** exponent))


# --------------------------------------------------------------------------
# Chain validation: the ledger is a state machine, not a bag of records.
# idle --started/restarted--> active --heartbeat--> active
# active --exited--> exited --acked--> exited(acked) --restarted--> active
# --------------------------------------------------------------------------

def _primary_ts(record):
    return parse_timestamp(record[_PRIMARY_TS[record["event_type"]]])


def validate_chain(records):
    """Validate a full record chain. Raises LedgerCorrupt on any break."""
    if type(records) is not list:
        raise LedgerCorrupt("records not a list")
    role = None
    state = "idle"  # idle | active | exited
    active = None   # started/restarted record of the live run
    last_exit = None
    last_ts = None
    last_heartbeat_seq = None
    unacked = {}    # (event_key, event_seq) -> exited record
    acked_keys = set()
    restart_times = []

    for index, record in enumerate(records):
        try:
            validate_record(record)
        except LedgerError as exc:
            raise LedgerCorrupt(
                "record %d: %s" % (index, exc.detail), index)
        if role is None:
            role = record["role"]
        elif record["role"] != role:
            raise LedgerCorrupt("record %d: role change" % index, index)
        ts = _primary_ts(record)
        if last_ts is not None and ts < last_ts:
            raise LedgerCorrupt(
                "record %d: timestamp regression" % index, index)
        last_ts = ts
        kind = record["event_type"]

        if kind == "started":
            if state == "active":
                raise LedgerCorrupt(
                    "record %d: duplicate supervisor" % index, index)
            if state == "exited":
                raise LedgerCorrupt(
                    "record %d: started after exit, use restarted" % index,
                    index)
            state, active = "active", record
            last_heartbeat_seq = record["baseline_seq"]
        elif kind == "restarted":
            if state != "exited" or last_exit is None:
                raise LedgerCorrupt(
                    "record %d: restart without prior exit" % index, index)
            if record["previous_supervisor_pid"] \
                    != last_exit["supervisor_pid"] \
                    or record["previous_supervisor_identity"] \
                    != last_exit["supervisor_identity"] \
                    or record["previous_child_pid"] \
                    != last_exit["child_pid"] \
                    or record["previous_child_identity"] \
                    != last_exit["child_identity"] \
                    or parse_timestamp(record["previous_exit_at"]) \
                    != parse_timestamp(last_exit["exit_at"]):
                raise LedgerCorrupt(
                    "record %d: restart does not match prior exit" % index,
                    index)
            # Boot/run-length resets are derived from the chain itself
            # (identity boot prefix + prior run duration), never from a
            # writer-supplied flag a corrupt writer could forge.
            prior_run = int((parse_timestamp(last_exit["exit_at"])
                             - parse_timestamp(last_exit["started_at"])
                             ).total_seconds())
            boot_changed = boot_id_of(
                record["previous_supervisor_identity"]) != boot_id_of(
                record["supervisor_identity"])
            needed = required_backoff_seconds(
                last_exit["exit_reason"], record["restart_count"],
                boot_changed=boot_changed, prior_run_seconds=prior_run)
            if record["backoff_seconds"] < needed:
                raise LedgerCorrupt(
                    "record %d: backoff below required %ds" % (index, needed),
                    index)
            state, active = "active", record
            last_heartbeat_seq = record["baseline_seq"]
            restart_times.append(ts)
        elif kind == "heartbeat":
            if state != "active":
                raise LedgerCorrupt(
                    "record %d: heartbeat without active run" % index, index)
            if record["supervisor_pid"] != active["supervisor_pid"] \
                    or record["supervisor_identity"] \
                    != active["supervisor_identity"] \
                    or record["child_pid"] != active["child_pid"] \
                    or record["child_identity"] != active["child_identity"]:
                raise LedgerCorrupt(
                    "record %d: heartbeat identity mismatch" % index, index)
            if record["seq"] < last_heartbeat_seq:
                raise LedgerCorrupt(
                    "record %d: heartbeat seq regression" % index, index)
            last_heartbeat_seq = record["seq"]
        elif kind == "exited":
            if state != "active":
                raise LedgerCorrupt(
                    "record %d: exit without active run" % index, index)
            run_started = active["started_at"] \
                if active["event_type"] == "started" \
                else active["restarted_at"]
            if record["supervisor_pid"] != active["supervisor_pid"] \
                    or record["supervisor_identity"] \
                    != active["supervisor_identity"] \
                    or record["child_pid"] != active["child_pid"] \
                    or record["child_identity"] != active["child_identity"] \
                    or parse_timestamp(record["started_at"]) \
                    != parse_timestamp(run_started):
                raise LedgerCorrupt(
                    "record %d: exit identity/start mismatch" % index, index)
            duration = (parse_timestamp(record["exit_at"])
                        - parse_timestamp(record["started_at"])
                        ).total_seconds()
            if record["exit_reason"] == "timeout" and duration \
                    < active["max_runtime_seconds"] - active["poll_seconds"]:
                raise LedgerCorrupt(
                    "record %d: timeout exit before max_runtime" % index,
                    index)
            state, last_exit, active = "exited", record, None
            if record["event_key"] is not None:
                key = (record["event_key"], record["event_seq"])
                if key in unacked or key in acked_keys:
                    raise LedgerCorrupt(
                        "record %d: duplicate event exit" % index, index)
                unacked[key] = record
        elif kind == "acked":
            key = (record["event_key"], record["event_seq"])
            if key not in unacked:
                raise LedgerCorrupt(
                    "record %d: ack without unacked event exit" % index,
                    index)
            exited = unacked.pop(key)
            if record["supervisor_pid"] != exited["supervisor_pid"] \
                    or record["supervisor_identity"] \
                    != exited["supervisor_identity"]:
                raise LedgerCorrupt(
                    "record %d: ack identity mismatch" % index, index)
            if parse_timestamp(record["acked_at"]) \
                    < parse_timestamp(exited["exit_at"]):
                raise LedgerCorrupt(
                    "record %d: ack before exit" % index, index)
            acked_keys.add(key)
    return {
        "role": role,
        "state": state,
        "active": active,
        "last_exit": last_exit,
        "unacked": unacked,
        "restart_times": restart_times,
        "record_count": len(records),
    }


def _reject_constant(value):
    raise LedgerError("invalid_record", "non-finite constant %s" % value)


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise LedgerError("invalid_record", "duplicate key %s" % key)
        obj[key] = value
    return obj


def parse_record_line(line):
    """Parse one JSONL line strictly (duplicate keys / NaN reject)."""
    if type(line) is bytes:
        if len(line) > MAX_LINE_BYTES:
            raise LedgerError("invalid_record", "line too large")
        try:
            line = line.decode("utf-8")
        except UnicodeDecodeError:
            raise LedgerError("invalid_record", "line not utf-8")
    elif type(line) is str:
        try:
            if len(line.encode("utf-8")) > MAX_LINE_BYTES:
                raise LedgerError("invalid_record", "line too large")
        except UnicodeEncodeError:
            raise LedgerError("invalid_record", "line not utf-8")
    else:
        raise LedgerError("invalid_record", "line not str/bytes")
    if not line.strip():
        raise LedgerError("invalid_record", "blank line")
    try:
        record = json.loads(
            line,
            parse_constant=_reject_constant,
            object_pairs_hook=_no_duplicate_keys,
        )
    except LedgerError:
        raise
    except (ValueError, RecursionError):
        raise LedgerError("invalid_record", "line not strict JSON")
    return validate_record(record)


def serialize_record(record):
    validate_record(record)
    line = json.dumps(record, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False)
    encoded = (line + "\n").encode("utf-8")
    if len(encoded) > MAX_LINE_BYTES:
        raise LedgerError("invalid_record", "record too large")
    return encoded


# --------------------------------------------------------------------------
# File layout: <path> current segment, <path>.1 newest archive ...
# <path>.N oldest archive. read_ledger concatenates oldest -> current.
# --------------------------------------------------------------------------

def _segment_paths(path, retention):
    archives = ["%s.%d" % (path, i) for i in range(retention, 0, -1)]
    return archives + [path]


def _read_segment_records(segment):
    """Records of one segment; LedgerCorrupt on truncated/corrupt bytes."""
    try:
        with open(segment, "rb") as handle:
            raw = handle.read()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise LedgerCorrupt("unreadable segment: %s" % exc.__class__.__name__)
    if not raw:
        return []
    if not raw.endswith(b"\n"):
        # Crash mid-append or truncation: prior complete records stay
        # countable, but the ledger must never be read as live.
        complete = raw.count(b"\n")
        raise LedgerCorrupt("truncated tail", complete)
    records = []
    for number, line in enumerate(raw.split(b"\n")[:-1]):
        try:
            records.append(parse_record_line(line))
        except LedgerError as exc:
            raise LedgerCorrupt(
                "line %d: %s" % (number + 1, exc.detail), number)
    return records


def _check_path(path):
    if type(path) is not str or not path:
        raise LedgerError("invalid_argument", "path not a non-empty string")
    return path


def read_ledger(path, retention=DEFAULT_RETENTION):
    """All records oldest->newest; raises LedgerCorrupt fail-closed."""
    _check_path(path)
    if not _is_int(retention) or retention < 0 or retention > 64:
        raise LedgerError("invalid_argument", "retention out of domain")
    records = []
    for segment in _segment_paths(path, retention):
        try:
            records.extend(_read_segment_records(segment))
        except LedgerCorrupt as exc:
            raise LedgerCorrupt(
                exc.detail, len(records) + exc.valid_prefix_records)
    return records


def _fsync_dir(directory):
    try:
        fd = os.open(directory or ".", os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass  # some filesystems do not support directory fsync
    finally:
        os.close(fd)


class _FileLock:
    """Exclusive inter-process lock via flock on <path>.lock (POSIX)."""

    def __init__(self, path):
        self._lock_path = path + ".lock"
        self._fd = None

    def __enter__(self):
        if fcntl is None:
            raise LedgerError("unsupported_platform", "flock unavailable")
        self._fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o644)
        fcntl.flock(self._fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        try:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
            self._fd = None
        return False


def _unacked_event_keys(records):
    summary = validate_chain(records)
    return set(summary["unacked"].keys())


def _rotate(path, retention, current_records):
    """Rotate current segment to .1, shifting archives.

    Refuses (zero-write) when rotation would delete the oldest archive
    while it still holds unacknowledged event/gap evidence, or when the
    remaining chain head would dangle (first remaining record is not a
    fresh `started`). Caller holds the lock and has validated the chain.
    """
    if retention < 1:
        raise LedgerError("rotation_blocked", "retention disabled")
    oldest = "%s.%d" % (path, retention)
    if os.path.exists(oldest):
        oldest_records = _read_segment_records(oldest)
        # Evidence check on the combined chain: an event exit in the
        # oldest archive acked in a newer segment is safe to drop.
        all_records = read_ledger(path, retention)
        still_unacked = _unacked_event_keys(all_records)
        for record in oldest_records:
            if record["event_type"] == "exited" \
                    and record["event_key"] is not None \
                    and (record["event_key"], record["event_seq"]) \
                    in still_unacked:
                raise LedgerError(
                    "rotation_blocked_unacked",
                    "oldest archive holds unacknowledged event")
            if record["event_type"] == "restarted" \
                    and record["gap_seconds"] > ABNORMAL_GAP_SECONDS:
                # Abnormal gap evidence is only droppable once every
                # event exit up to it has been acked.
                if still_unacked:
                    raise LedgerError(
                        "rotation_blocked_unacked",
                        "oldest archive holds unacknowledged gap")
        # Chain-head check: after dropping the oldest archive, the next
        # segment must begin a fresh chain.
        remaining = []
        for segment in _segment_paths(path, retention)[1:]:
            remaining.extend(_read_segment_records(segment))
        if remaining and remaining[0]["event_type"] != "started":
            raise LedgerError(
                "rotation_blocked_chain",
                "dropping oldest archive would break chain head")
        os.unlink(oldest)
    for index in range(retention - 1, 0, -1):
        src = "%s.%d" % (path, index)
        if os.path.exists(src):
            os.replace(src, "%s.%d" % (path, index + 1))
    if os.path.exists(path):
        os.replace(path, path + ".1")
    _fsync_dir(os.path.dirname(os.path.abspath(path)))


def _coalesce_heartbeats(records):
    """Drop superseded heartbeats, keep everything else in order.

    A heartbeat is superseded when the next record is also a heartbeat:
    only the latest heartbeat of each run carries liveness/seq evidence,
    so dropping the earlier ones preserves the chain state machine,
    unacked/acked event evidence, restart/gap/backoff derivation, and
    the last heartbeat timestamp/seq exactly. Non-heartbeat records
    (started/restarted/exited/acked) are never dropped.
    """
    kept = []
    for index, record in enumerate(records):
        if record["event_type"] == "heartbeat" \
                and index + 1 < len(records) \
                and records[index + 1]["event_type"] == "heartbeat":
            continue
        kept.append(record)
    return kept


def _atomic_replace_segment(path, payload):
    """Replace the current segment with payload atomically.

    Caller holds the lock. The temp file is written and fsynced in the
    same directory before os.replace, so a crash leaves either the old
    or the new complete segment, never a torn one; a leftover temp
    file from a crash is overwritten by the next compaction.
    """
    tmp = path + ".compact.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        try:
            view = memoryview(payload)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir(os.path.dirname(os.path.abspath(path)))


def append_record(path, record, max_bytes=DEFAULT_MAX_BYTES,
                  retention=DEFAULT_RETENTION):
    """Validate + append one record atomically under the ledger lock.

    Zero-write on any validation/chain/corruption/rotation failure.
    Returns the new total record count; a heartbeat coalesced away at
    a cap full of non-heartbeat evidence (see below) returns the
    unchanged count instead of raising, so it never blocks the caller.
    """
    _check_path(path)
    line = serialize_record(record)  # validate before touching the file
    if not _is_int(max_bytes) or max_bytes < 1024 \
            or max_bytes > 67108864:
        raise LedgerError("invalid_argument", "max_bytes out of domain")
    if not _is_int(retention) or retention < 0 or retention > 64:
        raise LedgerError("invalid_argument", "retention out of domain")
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with _FileLock(path):
        records = read_ledger(path, retention)  # corrupt -> zero-write
        validate_chain(records + [record])      # chain break -> zero-write
        current_size = os.path.getsize(path) if os.path.exists(path) else 0
        if current_size and current_size + len(line) > max_bytes:
            # Cap reached. Rotation stays boundary-only (below), but
            # the cap must never deadlock the live run itself: a 20s
            # heartbeat fills a segment in ~5h, inside a 6h max-runtime,
            # and refusing the heartbeat made the watchdog kill the
            # child, after which the reconcile `exited` for the dead
            # run was refused too -- an unrecoverable BLOCKED loop.
            kind = record["event_type"]
            if kind == "heartbeat":
                # Coalesce: compact superseded heartbeats out of the
                # current segment (archives untouched), then append
                # the fresh heartbeat so liveness proof never goes
                # stale merely because the segment filled. If the
                # segment is full of non-heartbeat evidence that must
                # not be dropped, skip this heartbeat (unchanged
                # count, zero-write) rather than block: the run's
                # exited/acked below still append, and the next
                # boundary rotation frees the segment.
                current_records = _read_segment_records(path)
                kept = _coalesce_heartbeats(current_records)
                kept_bytes = b"".join(
                    serialize_record(item) for item in kept)
                if len(kept_bytes) + len(line) > max_bytes:
                    return len(records)
                archive_records = records[
                    :len(records) - len(current_records)]
                # Re-validate the exact chain that will exist on disk
                # before replacing anything (fail-closed, zero-write
                # on any break).
                validate_chain(archive_records + kept + [record])
                _atomic_replace_segment(path, kept_bytes)
            elif kind in ("exited", "acked"):
                # Terminal evidence is exempt from the cap and appends
                # past it: bounded overshoot (one exited per run; each
                # acked matches a prior unacked exited already in the
                # ledger), and rotation at the next run boundary seals
                # the oversized segment. Refusing these is what made
                # dead-run reconcile unrecoverable.
                pass
            else:
                # Rotation only at a run boundary: the segment being
                # sealed must end exited/acked and the new segment
                # must open with a fresh run, so every segment stays
                # chain-readable. (started/restarted while active, or
                # any other kind here, already failed chain validation
                # above; this stays as a fail-closed guard.)
                summary = validate_chain(records)
                if summary["state"] == "active" \
                        or kind not in ("started", "restarted"):
                    raise LedgerError(
                        "rotation_blocked_active",
                        "size cap reached mid-run; raise cap or wait "
                        "for exit")
                if kind == "restarted" and retention < 1:
                    raise LedgerError(
                        "rotation_blocked", "retention disabled")
                _rotate(path, retention, records)
                current_size = 0
        created = not os.path.exists(path)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            written = os.write(fd, line)
            if written != len(line):
                raise LedgerError("append_failed", "short write")
            os.fsync(fd)
        finally:
            os.close(fd)
        if created:
            _fsync_dir(directory)
        return len(records) + 1


# --------------------------------------------------------------------------
# Process identity (PID-reuse guard) and live decision.
# --------------------------------------------------------------------------

def process_identity(pid):
    """Identity string for a live PID, or None if dead/unreadable.

    Linux: "<boot_id>:<start_ticks>" from /proc. A reused PID gets a
    different start_ticks, so identity mismatch proves PID reuse.
    Other platforms return None (fail-closed: liveness unprovable).
    """
    if not _is_int(pid) or pid < 1 or pid > MAX_PID:
        return None
    try:
        with open("/proc/sys/kernel/random/boot_id", "r") as handle:
            boot_id = handle.read().strip().replace("-", "")[:32]
        with open("/proc/%d/stat" % pid, "rb") as handle:
            stat = handle.read().decode("utf-8", "replace")
        # comm may contain spaces/parens; fields after the last ')'.
        fields = stat.rsplit(")", 1)[1].split()
        start_ticks = fields[19]  # field 22 overall
        if not boot_id or not start_ticks.isdigit():
            return None
        return "%s:%s" % (boot_id, start_ticks)
    except (OSError, IndexError):
        return None


def default_probe(pid, identity):
    """True only if the PID is alive with exactly this identity."""
    return process_identity(pid) == identity


def assess_liveness(path, now, probe=None, retention=DEFAULT_RETENTION):
    """Machine-readable live decision. Never raises for ledger content.

    `now` is a strict ISO8601+tz string or tz-aware datetime. `probe`
    is callable(pid, identity) -> bool; default checks /proc identity.
    Live requires ALL of: valid chain, active run, heartbeat age
    <= 90s, supervisor+child identity alive, no abnormal unacknowledged
    gap, no restart loop, run not past max_runtime + stale window.
    """
    if isinstance(now, datetime):
        if now.tzinfo is None:
            raise LedgerError("invalid_argument", "now naive")
        moment = now
    else:
        moment = parse_timestamp(now, "now")
    if probe is None:
        probe = default_probe
    decision = {
        "schema_version": SCHEMA_VERSION,
        "live": False,
        "state": "not_live",
        "reason": "unknown",
        "escalate": True,
        "hook_action": "wake_and_escalate",
        "role": None,
        "supervisor_pid": None,
        "child_pid": None,
        "heartbeat_age_seconds": None,
        "last_seq": None,
        "record_count": 0,
        "valid_prefix_records": None,
        "checked_at": format_timestamp(moment),
        # Dead-man decision for an off-VM reader: stale>90s (or any
        # other not-live proof) must escalate, never read as silence.
        # This module only DECIDES; the external sender/host wiring is
        # a separate Lead decision (cron fallback stays on until a
        # real reboot canary passes, docs/agents/sentinel-reboot-deadman.md).
        "deadman": {
            "stale_threshold_seconds": STALE_AFTER_SECONDS,
            "stale": True,
            "action": "escalate",
            "reason": "unknown",
        },
    }

    def finish(reason, live=False, escalate=True):
        decision["reason"] = reason
        decision["live"] = live
        decision["state"] = "live" if live else "not_live"
        decision["escalate"] = escalate
        decision["hook_action"] = "none" if live else "wake_and_escalate"
        age = decision.get("heartbeat_age_seconds")
        stale = (age is not None and age > STALE_AFTER_SECONDS) or reason in (
            "heartbeat_stale", "supervisor_dead", "child_dead",
            "supervisor_exited", "no_ledger", "ledger_corrupt",
            "ledger_unreadable", "restart_loop", "run_overdue",
            "abnormal_gap_unacked", "clock_skew", "probe_error")
        decision["deadman"] = {
            "stale_threshold_seconds": STALE_AFTER_SECONDS,
            "stale": bool(stale and not live),
            "action": "escalate" if (escalate and not live) else "none",
            "reason": reason,
        }
        return decision

    try:
        records = read_ledger(path, retention)
    except LedgerCorrupt as exc:
        decision["valid_prefix_records"] = exc.valid_prefix_records
        return finish("ledger_corrupt")
    except LedgerError:
        return finish("ledger_unreadable")
    except Exception:
        # Fail closed: no ledger content or path shape may surface a
        # raw exception instead of a not-live decision.
        return finish("ledger_corrupt")
    decision["record_count"] = len(records)
    if not records:
        return finish("no_ledger")
    try:
        summary = validate_chain(records)
    except LedgerCorrupt as exc:
        decision["valid_prefix_records"] = exc.valid_prefix_records
        return finish("ledger_corrupt")
    except Exception:
        return finish("ledger_corrupt")
    decision["role"] = summary["role"]

    # Restart loop: too many restarts inside the window, even if the
    # newest run heartbeats, is a failure mode, not liveness.
    recent_restarts = [
        ts for ts in summary["restart_times"]
        if moment - timedelta(seconds=RESTART_LOOP_WINDOW_SECONDS)
        <= ts <= moment
    ]
    if len(recent_restarts) >= RESTART_LOOP_LIMIT:
        return finish("restart_loop")

    if summary["state"] != "active":
        last_exit = summary["last_exit"]
        if last_exit is not None:
            decision["supervisor_pid"] = last_exit["supervisor_pid"]
            decision["child_pid"] = last_exit["child_pid"]
            exit_age = (moment - parse_timestamp(
                last_exit["exit_at"])).total_seconds()
            if exit_age < 0:
                return finish("clock_skew")
            # A clean event exit awaiting restart/ack inside the stale
            # window is pending, not an escalation yet; it is still
            # not "live" and a hook wake does not change that.
            if last_exit["exit_reason"] == "event" \
                    and exit_age <= STALE_AFTER_SECONDS:
                return finish("restart_pending", escalate=False)
        return finish("supervisor_exited")

    active = summary["active"]
    decision["supervisor_pid"] = active["supervisor_pid"]
    decision["child_pid"] = active["child_pid"]
    run_started = parse_timestamp(
        active["started_at"] if active["event_type"] == "started"
        else active["restarted_at"])
    if moment < run_started:
        return finish("clock_skew")
    if (moment - run_started).total_seconds() \
            > active["max_runtime_seconds"] + STALE_AFTER_SECONDS:
        return finish("run_overdue")

    # Abnormal gap on the restart that opened this run stays escalated
    # until the event that preceded it is acknowledged.
    if active["event_type"] == "restarted" \
            and active["gap_seconds"] > ABNORMAL_GAP_SECONDS \
            and summary["unacked"]:
        return finish("abnormal_gap_unacked")

    last_heartbeat = run_started
    last_seq = active["baseline_seq"]
    for record in records:
        if record["event_type"] == "heartbeat" and record[
                "supervisor_identity"] == active["supervisor_identity"]:
            last_heartbeat = parse_timestamp(record["heartbeat_at"])
            last_seq = record["seq"]
    decision["last_seq"] = last_seq
    age = (moment - last_heartbeat).total_seconds()
    if age < 0:
        return finish("clock_skew")
    decision["heartbeat_age_seconds"] = int(age)
    if age > STALE_AFTER_SECONDS:
        return finish("heartbeat_stale")

    for pid_field, identity_field, reason in (
            ("supervisor_pid", "supervisor_identity", "supervisor_dead"),
            ("child_pid", "child_identity", "child_dead")):
        try:
            alive = probe(active[pid_field], active[identity_field])
        except Exception:
            return finish("probe_error")
        if alive is not True:
            return finish(reason)
    return finish("live", live=True, escalate=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    assess = sub.add_parser("assess")
    assess.add_argument("--path", required=True)
    assess.add_argument("--now", required=True)
    assess.add_argument("--retention", type=int, default=DEFAULT_RETENTION)
    validate = sub.add_parser("validate")
    validate.add_argument("--path", required=True)
    validate.add_argument("--retention", type=int,
                          default=DEFAULT_RETENTION)
    args = parser.parse_args(argv)
    try:
        if args.command == "assess":
            decision = assess_liveness(args.path, args.now,
                                       retention=args.retention)
            print(json.dumps(decision, sort_keys=True, allow_nan=False))
            return 0 if decision["live"] else 2
        records = read_ledger(args.path, args.retention)
        if not records:
            # Missing/empty ledger is not "valid": fail closed so a
            # validate pass can never be read as liveness evidence.
            print(json.dumps({"ok": False, "live": False,
                              "error": "no_ledger", "records": 0},
                             sort_keys=True, allow_nan=False))
            return 2
        summary = validate_chain(records)
        print(json.dumps({
            "ok": True, "records": len(records),
            "role": summary["role"], "state": summary["state"],
        }, sort_keys=True, allow_nan=False))
        return 0
    except LedgerError as exc:
        print(json.dumps({"ok": False, "live": False, "error": exc.code,
                          "detail": exc.detail},
                         sort_keys=True, allow_nan=False))
        return 2
    except Exception:
        # CLI contract: exactly one strict-JSON line, exit 2, no
        # traceback -- even for corrupt ledger content shapes the
        # validators did not anticipate.
        print(json.dumps({"ok": False, "live": False,
                          "error": "ledger_corrupt"},
                         sort_keys=True, allow_nan=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
