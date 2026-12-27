#!/usr/bin/env python3
"""Durable supervision for the emergency sentinel (Issue #259).

sentinel.py already fails closed on corrupt state, holds a singleton
flock, and persists its anti-flap baseline (role|token, max_seq,
recent_events) so a restart does not replay an old assignment. What it
cannot do is survive its own process: if the wrapper turn, the VM, or
the sentinel process dies, nothing restarts it and nothing machine-
readable says so. This supervisor is that missing layer:

- Singleton: supervisor flock; a second supervisor exits 4. A PID
  identity file records pid/role/start/cmd fingerprint. A stale PID
  (dead) is recovered; a live PID whose cmdline is not this supervisor
  for this role is a stranger: fail closed, never kill it.
- sentinel_status: atomic (tmp + fsync + os.replace) JSON heartbeat at
  a bounded rate with role, pid, child_pid, started_at, heartbeat_at,
  last_poll_at (sentinel state mtime proxy), baseline seq/token state
  (public Atom token key, no secret), state, restart_count,
  last_error and measured write overhead_ms.
- Restart policy: exit 0 event stops (in-turn wake model) unless
  --restart-on-event (systemd mode; baseline already advanced, so the
  next child cannot replay it). Exit 3 timeout rearms. Exit 4
  duplicate and exit 5 invalid_state fail closed with no restart.
  Network error_budget, other nonzero exits and signal deaths restart
  with exponential backoff under a crash budget; exceeding it is
  fail-closed crash_loop (exit 6) with a trace record, never an
  infinite restart loop burning quota.
- Recovery: if sentinel state was deleted (VM replacement) but the
  supervisor status still knows the baseline, the sentinel state is
  re-seeded from it before the child starts, so a token that changed
  during downtime wakes exactly once and an unchanged token does not
  replay. If every runtime file is gone, the baseline is seeded as
  <role>|__recovery_unknown__ so the first nonzero token wakes once
  (missed=0; CLAIM dedupe, not this file, prevents a duplicate CLAIM).
  If the sentinel baseline advanced past the status baseline while no
  supervisor was alive to deliver it, that pending event is emitted
  once instead of being silently absorbed. A verified orphan sentinel
  child (pid + cmdline identity) left by a killed supervisor is
  terminated and replaced; an unverifiable live PID is never killed.
- Mutual exclusion with watchdog.py: watchdog supervise is the
  in-turn/hook-check layer (event ack file, one restart budget);
  this supervisor is the startup/systemd durable layer (bounded
  crash restarts, recovery seeding). They must not supervise the
  same role/state-dir at once: a fresh watchdog heartbeat with a
  live verified watchdog PID fails this supervisor closed. A live
  PID whose cmdline is still empty/unverified after a bounded retry
  (the just-exec'd race: /proc/<pid>/cmdline reads empty right after
  Popen) also fails closed -- never proceed on unverified identity.
  The sentinel flock is the backstop either way.
- Trace: append-only JSONL, one record per start/stop/restart/
  recovery/fail_closed with role, baseline, restart_count and reason.
  No secret, token credential, or raw child stderr is ever written.

Exit codes: 0 event/stopped, 3 max-cycles timeout, 4 duplicate
supervisor, 5 fail-closed state/identity, 6 crash-loop budget.
"""
import argparse, fcntl, hashlib, json, math, os, signal, subprocess, sys, time
from datetime import datetime, timezone, timedelta

VN = timezone(timedelta(hours=7))
ROLES = ("lead", "gameplay", "presentation", "platform", "qa", "content")
UNKNOWN_BASELINE_SUFFIX = "__recovery_unknown__"
MAX_PID = 2147483647
MAX_SEQ = 9223372036854775807
STATUS_FIELDS = {"schema", "role", "pid", "child_pid", "started_at",
                 "heartbeat_at", "heartbeat_count", "last_poll_at",
                 "baseline", "state", "restart_count",
                 "crash_restart_count", "last_error", "last_exit_code",
                 "overhead_ms", "overhead_max_ms"}
BASELINE_FIELDS = {"key", "seq", "token_present", "key_sha256_12"}
STATUS_SCHEMA = "sentinel-supervisor-status-v1"
# Watchdog identity verification (QA FAIL PR #292 guard race, Issue
# #259): /proc/<pid>/cmdline can read empty for a just-exec'd process,
# so a single read raced Popen and proceeded fail-open. Retry a
# bounded number of times; still empty + fresh heartbeat + live PID
# is unverified identity and fails closed (exit 5).
WATCHDOG_CMDLINE_RETRIES = 20
WATCHDOG_CMDLINE_RETRY_S = 0.05
# Every state write_status() can emit; anything else (garbage, empty,
# missing) is corrupt, never a valid status that absorbs a pending
# event (QA FAIL PR #292 exact-head 0cf8eff, Issue #259).
STATUS_STATES = {"starting", "running", "restarting", "event",
                 "fail_closed", "stopped", "stopped_max_cycles"}
# Writer timestamps are now_iso() (tz-aware, seconds). Accept only
# tz-aware ISO datetimes in a sane window: date-only, naive and
# far-future (e.g. 9999-12-31) values are corrupt. One day of future
# clock skew is tolerated; the floor rejects epoch/placeholder dates.
TIMESTAMP_MIN = datetime(2020, 1, 1, tzinfo=timezone.utc)
TIMESTAMP_FUTURE_SKEW = timedelta(days=1)


def now_iso():
    return datetime.now(VN).isoformat(timespec="seconds")


def atomic_write_json(path, obj):
    """Write JSON atomically; return measured overhead in milliseconds."""
    started = time.perf_counter()
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w") as f:
        json.dump(obj, f, sort_keys=True, allow_nan=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    try:
        dir_fd = os.open(directory, os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass
    return round((time.perf_counter() - started) * 1000, 3)


def _reject_constant(value):
    raise ValueError(f"non-strict JSON constant: {value}")


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def read_json(path):
    """Strict JSON: NaN/Infinity/-Infinity and duplicate keys (at any
    nesting level, e.g. a huge pid shadowed by a valid second pid)
    are corrupt, never echoed."""
    with open(path) as f:
        return json.load(f, parse_constant=_reject_constant,
                         object_pairs_hook=_no_duplicate_keys)


def valid_pid(value):
    return (isinstance(value, int) and not isinstance(value, bool)
            and 1 <= value <= MAX_PID)


def valid_nonneg_int(value, maximum=MAX_SEQ):
    return (isinstance(value, int) and not isinstance(value, bool)
            and 0 <= value <= maximum)


def valid_timestamp(value):
    """Tz-aware ISO datetime within sane bounds; date-only, naive,
    space-separated and far-future values are corrupt."""
    if not isinstance(value, str) or "T" not in value:
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00")
                                        if value.endswith("Z") else value)
    except ValueError:
        return False
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return False
    return (TIMESTAMP_MIN <= parsed
            <= datetime.now(timezone.utc) + TIMESTAMP_FUTURE_SKEW)


def valid_iso_or_none(value):
    return value is None or valid_timestamp(value)


def valid_status(status, role):
    """Strict-validate a supervisor status dict before use or echo."""
    if not isinstance(status, dict) or status.get("role") != role:
        return False
    # Frozen writer contract: write_status() always emits exactly
    # STATUS_FIELDS, so a missing field (schema/state/started_at/
    # heartbeat_at/baseline included) is corrupt, not a partial
    # status to proceed on.
    if set(status) != STATUS_FIELDS:
        return False
    if status.get("schema") != STATUS_SCHEMA:
        return False
    if status.get("state") not in STATUS_STATES:
        return False
    if not valid_pid(status.get("pid")):
        return False
    child_pid = status.get("child_pid")
    if child_pid is not None and not valid_pid(child_pid):
        return False
    for field in ("started_at", "heartbeat_at"):
        if not valid_timestamp(status[field]):
            return False
    if not valid_iso_or_none(status["last_poll_at"]):
        return False
    for field in ("heartbeat_count", "restart_count",
                  "crash_restart_count"):
        if not valid_nonneg_int(status[field]):
            return False
    if status.get("last_error") is not None \
            and not isinstance(status["last_error"], str):
        return False
    exit_code = status.get("last_exit_code")
    if exit_code is not None and not (
            isinstance(exit_code, int)
            and not isinstance(exit_code, bool)
            and -255 <= exit_code <= 255):
        return False
    for field in ("overhead_ms", "overhead_max_ms"):
        value = status.get(field)
        if value is not None and not (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value) and value >= 0):
            return False
    baseline = status.get("baseline")
    if not isinstance(baseline, dict) \
            or set(baseline) != BASELINE_FIELDS:
        return False
    if baseline.get("key") is not None \
            and not isinstance(baseline["key"], str):
        return False
    seq = baseline.get("seq")
    if seq is not None and not valid_nonneg_int(seq):
        return False
    if not isinstance(baseline["token_present"], bool):
        return False
    if baseline.get("key_sha256_12") is not None and not isinstance(
            baseline["key_sha256_12"], str):
        return False
    return True


def pid_alive(pid):
    if not valid_pid(pid):
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False
    return True


def pid_cmdline(pid):
    if not valid_pid(pid):
        return ""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return f.read().decode("utf-8", "replace").replace("\0", " ").strip()
    except OSError:
        return ""


def cmd_fingerprint(argv):
    return hashlib.sha256("\0".join(argv).encode()).hexdigest()[:16]


def baseline_info(key, seq):
    token = key.rsplit("|", 1)[-1] if isinstance(key, str) and "|" in key else ""
    return {
        "key": key if isinstance(key, str) else None,
        "seq": seq if valid_nonneg_int(seq) else None,
        "token_present": token not in ("", "0"),
        "key_sha256_12": (hashlib.sha256(key.encode()).hexdigest()[:12]
                          if isinstance(key, str) else None),
    }


def systemd_unit(role, install_dir="%h/.elementals-sentinel",
                 state_dir="%h/.elementals-sentinel"):
    return f"""[Unit]
Description=Elementals emergency sentinel supervisor ({role})
After=network-online.target
StartLimitIntervalSec=600
StartLimitBurst=5

[Service]
Type=simple
ExecStart=/usr/bin/python3 {install_dir}/supervisor.py --role {role} --state-dir {state_dir} --restart-on-event
Restart=on-failure
RestartSec=5
KillSignal=SIGTERM
TimeoutStopSec=15

[Install]
WantedBy=default.target
"""


class Supervisor:
    def __init__(self, role, state_dir, child_cmd=None, heartbeat_s=30.0,
                 backoff_base_s=2.0, backoff_cap_s=60.0,
                 max_crash_restarts=5, crash_window_s=600.0,
                 restart_delay_s=1.0, max_cycles=0, restart_on_event=False,
                 poll_seconds=20, max_runtime_seconds=1500,
                 sleep=time.sleep, clock=time.monotonic):
        if role not in ROLES:
            raise ValueError(f"unknown role: {role!r}")
        if heartbeat_s <= 0:
            raise ValueError("heartbeat_s must be positive")
        self.role = role
        self.state_dir = state_dir
        self.heartbeat_s = heartbeat_s
        self.backoff_base_s = backoff_base_s
        self.backoff_cap_s = backoff_cap_s
        self.max_crash_restarts = max_crash_restarts
        self.crash_window_s = crash_window_s
        self.restart_delay_s = restart_delay_s
        self.max_cycles = max_cycles
        self.restart_on_event = restart_on_event
        self.sleep = sleep
        self.clock = clock
        if child_cmd is None:
            sentinel = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "sentinel.py")
            child_cmd = [sys.executable, sentinel, "--role", role,
                         "--state-dir", state_dir,
                         "--poll-seconds", str(poll_seconds),
                         "--max-runtime-seconds", str(max_runtime_seconds)]
        self.child_cmd = list(child_cmd)
        self.started_at = now_iso()
        self.restart_count = 0
        self.crash_restart_count = 0
        self.crash_times = []
        self.heartbeat_count = 0
        self.overhead_ms = None
        self.overhead_max_ms = None
        self.last_error = None
        self.last_exit_code = None
        self.child_pid = None
        self.child = None
        self.stop_requested = False
        self._lock_f = None
        self._prev_status = None

    # -- paths ---------------------------------------------------------
    def _p(self, name):
        return os.path.join(self.state_dir, name)

    @property
    def status_path(self):
        return self._p(f"supervisor-{self.role}.status.json")

    @property
    def pid_path(self):
        return self._p(f"supervisor-{self.role}.pid.json")

    @property
    def trace_path(self):
        return self._p(f"supervisor-{self.role}.trace.jsonl")

    @property
    def sentinel_state_path(self):
        return self._p(f"sentinel-{self.role}.json")

    # -- status / trace -------------------------------------------------
    def _sentinel_baseline(self):
        """(key, seq, corrupt) from sentinel state; never raises."""
        if not os.path.exists(self.sentinel_state_path):
            return None, None, False
        try:
            data = read_json(self.sentinel_state_path)
        except Exception:
            return None, None, True
        if not isinstance(data, dict):
            return None, None, True
        key, seq = data.get("baseline"), data.get("max_seq")
        if key is not None and not isinstance(key, str):
            return None, None, True
        if seq is not None and not valid_nonneg_int(seq):
            return None, None, True
        return key, seq, False

    def _last_poll_at(self):
        try:
            mtime = os.path.getmtime(self.sentinel_state_path)
        except OSError:
            return None
        return datetime.fromtimestamp(mtime, VN).isoformat(timespec="seconds")

    def write_status(self, state):
        key, seq, _ = self._sentinel_baseline()
        status = {
            "schema": "sentinel-supervisor-status-v1",
            "role": self.role,
            "pid": os.getpid(),
            "child_pid": self.child_pid,
            "started_at": self.started_at,
            "heartbeat_at": now_iso(),
            "heartbeat_count": self.heartbeat_count + 1,
            "last_poll_at": self._last_poll_at(),
            "baseline": baseline_info(key, seq),
            "state": state,
            "restart_count": self.restart_count,
            "crash_restart_count": self.crash_restart_count,
            "last_error": self.last_error,
            "last_exit_code": self.last_exit_code,
            "overhead_ms": self.overhead_ms,
            "overhead_max_ms": self.overhead_max_ms,
        }
        overhead = atomic_write_json(self.status_path, status)
        self.heartbeat_count += 1
        self.overhead_ms = overhead
        self.overhead_max_ms = max(overhead, self.overhead_max_ms or 0)
        return status

    def trace(self, event, reason, exit_code=None):
        key, seq, _ = self._sentinel_baseline()
        record = {
            "at": now_iso(), "event": event, "role": self.role,
            "pid": os.getpid(), "child_pid": self.child_pid,
            "baseline_key": key, "baseline_seq": seq,
            "restart_count": self.restart_count,
            "crash_restart_count": self.crash_restart_count,
            "reason": reason, "exit_code": exit_code,
        }
        os.makedirs(self.state_dir, exist_ok=True)
        with open(self.trace_path, "a") as f:
            f.write(json.dumps(record, sort_keys=True, allow_nan=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return record

    # -- preflight / recovery -------------------------------------------
    def _fail_closed(self, reason, exit_code=5):
        self.last_error = reason
        self.trace("fail_closed", reason, exit_code)
        try:
            self.write_status("fail_closed")
        except Exception:
            pass
        return exit_code, {"result": "fail_closed", "role": self.role,
                           "reason": reason, "restart_count": self.restart_count,
                           "at": now_iso()}

    def _check_pid_identity(self):
        """Return (ok, reason). Stranger live PID -> not ok, never killed."""
        if not os.path.exists(self.pid_path):
            return True, "no_pid_file"
        try:
            ident = read_json(self.pid_path)
        except Exception:
            return False, "corrupt_pid_identity"
        if not isinstance(ident, dict):
            return False, "corrupt_pid_identity"
        pid = ident.get("pid")
        if not valid_pid(pid) or ident.get("role") not in (None, self.role):
            return False, "corrupt_pid_identity"
        if pid == os.getpid():
            return True, "own_pid"
        if not pid_alive(pid):
            return True, "stale_pid_recovered"
        cmdline = pid_cmdline(pid)
        if "supervisor.py" in cmdline and self.role in cmdline:
            # Flock is already ours, so this cannot be a live peer
            # supervisor holding the lock; a matching cmdline with a
            # free flock is a dying/zombie peer. Still fail closed:
            # two supervisors must never race the same sentinel.
            return False, "live_peer_supervisor_pid"
        return False, "stranger_pid_identity_mismatch"

    def _recover_orphan_child(self):
        """Terminate a verified orphan sentinel child; fail on stranger."""
        prev = self._prev_status or {}
        child_pid = prev.get("child_pid")
        if child_pid is not None and not valid_pid(child_pid):
            return False, "corrupt_child_pid_identity"
        if not pid_alive(child_pid) or child_pid == os.getpid():
            return True, "no_orphan_child"
        cmdline = pid_cmdline(child_pid)
        if "sentinel.py" not in cmdline or self.role not in cmdline:
            return False, "stranger_child_pid_identity_mismatch"
        # Identity verified (our sentinel, our role): safe to replace.
        try:
            os.kill(child_pid, signal.SIGTERM)
        except OSError:
            return True, "orphan_child_already_gone"
        deadline = self.clock() + 5
        while pid_alive(child_pid) and self.clock() < deadline:
            self.sleep(0.05)
        if pid_alive(child_pid):
            try:
                os.kill(child_pid, signal.SIGKILL)
            except OSError:
                pass
        self.trace("recovery", "terminated_verified_orphan_sentinel_child")
        return True, "orphan_child_replaced"

    def _seed_sentinel_state(self, key, seq):
        state = {
            "seen": [key] if key else [], "etags": {}, "baseline": key,
            "metrics": {}, "heads": {}, "status_title": "",
            "max_seq": seq,
            "recent_events": ({key: {"at": time.time(), "seq": seq}}
                              if key else {}),
            "pending_reset": None,
        }
        atomic_write_json(self.sentinel_state_path, state)

    def _preflight(self):
        """Return (exit_code, payload) to stop, or None to run."""
        os.makedirs(self.state_dir, exist_ok=True)
        self._lock_f = open(self._p(f"supervisor-{self.role}.lock"), "a+")
        try:
            fcntl.flock(self._lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 4, {"result": "duplicate_supervisor", "role": self.role,
                       "at": now_iso()}
        if os.path.exists(self.status_path):
            try:
                prev = read_json(self.status_path)
                if not valid_status(prev, self.role):
                    raise ValueError("corrupt supervisor status fields")
                self._prev_status = prev
            except Exception:
                return self._fail_closed("corrupt_supervisor_status")
        ok, reason = self._check_pid_identity()
        if not ok:
            return self._fail_closed(reason)
        if reason == "stale_pid_recovered":
            self.trace("recovery", reason)
        watchdog_hb = self._p(f"heartbeat-{self.role}.json")
        if os.path.exists(watchdog_hb):
            try:
                hb = read_json(watchdog_hb)
            except Exception:
                hb = None
            if isinstance(hb, dict):
                wpid = hb.get("supervisor_pid")
                fresh = (time.time() - os.path.getmtime(watchdog_hb)
                         < 90)
                if fresh and pid_alive(wpid) and wpid != os.getpid():
                    cmdline = pid_cmdline(wpid)
                    retries = 0
                    while not cmdline and pid_alive(wpid) \
                            and retries < WATCHDOG_CMDLINE_RETRIES:
                        self.sleep(WATCHDOG_CMDLINE_RETRY_S)
                        cmdline = pid_cmdline(wpid)
                        retries += 1
                    if "watchdog.py" in cmdline:
                        return self._fail_closed(
                            "duplicate_watchdog_supervise_active")
                    if not cmdline and pid_alive(wpid):
                        # Fresh heartbeat + live PID but identity
                        # still unverified after bounded retry:
                        # fail closed, never proceed (guard race).
                        return self._fail_closed(
                            "duplicate_watchdog_identity_unverified")
                    # Non-empty cmdline without watchdog.py is a
                    # verified non-watchdog (PID reuse / stale
                    # heartbeat): proceed, as before.
        ok, reason = self._recover_orphan_child()
        if not ok:
            return self._fail_closed(reason)
        key, seq, corrupt = self._sentinel_baseline()
        if corrupt:
            return self._fail_closed("corrupt_sentinel_state")
        prev = self._prev_status or {}
        prev_base = (prev.get("baseline") or {})
        prev_key, prev_seq = prev_base.get("key"), prev_base.get("seq")
        if key is None and not os.path.exists(self.sentinel_state_path):
            if isinstance(prev_key, str) and prev_key:
                self._seed_sentinel_state(prev_key, prev_seq)
                self.trace("recovery", "seeded_baseline_from_status")
                key, seq = prev_key, prev_seq
            else:
                unknown = f"{self.role}|{UNKNOWN_BASELINE_SUFFIX}"
                self._seed_sentinel_state(unknown, None)
                self.trace("recovery", "unknown_baseline_wake_on_first_nonzero")
                key = unknown
        atomic_write_json(self.pid_path, {
            "pid": os.getpid(), "role": self.role,
            "started_at": self.started_at,
            "cmd_fingerprint": cmd_fingerprint(sys.argv),
        })
        # Pending event: baseline advanced while no supervisor delivered
        # it (killed between child event and status write, or orphan
        # emitted during downtime). Emit once; do not absorb silently.
        if (isinstance(prev_key, str) and prev_key
                and isinstance(key, str) and key != prev_key
                and key.rsplit("|", 1)[-1] not in ("", "0")
                and prev.get("state") in ("running", "restarting", "starting")):
            self.trace("recovery", "pending_event_from_downtime")
            self.write_status("event")
            return 0, {"result": "event", "role": self.role,
                       "key": key, "recovered_pending_event": True,
                       "restart_count": self.restart_count, "at": now_iso()}
        return None

    # -- child loop -------------------------------------------------------
    def _run_child_once(self):
        self.child = subprocess.Popen(
            self.child_cmd, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True)
        self.child_pid = self.child.pid
        self.write_status("running")
        next_heartbeat = self.clock() + self.heartbeat_s
        while True:
            rc = self.child.poll()
            if rc is not None:
                break
            if self.stop_requested:
                self.child.terminate()
                try:
                    rc = self.child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.child.kill()
                    rc = self.child.wait()
                break
            if self.clock() >= next_heartbeat:
                self.write_status("running")
                next_heartbeat = self.clock() + self.heartbeat_s
            self.sleep(min(0.05, self.heartbeat_s))
        stdout, _stderr = self.child.communicate()
        self.child_pid = None
        self.last_exit_code = rc
        payload = {}
        for line in reversed((stdout or "").strip().splitlines()):
            try:
                parsed = json.loads(line)
            except Exception:
                continue
            if isinstance(parsed, dict):
                payload = parsed
                break
        return rc, payload

    def _crash_restart_allowed(self):
        now = self.clock()
        self.crash_times = [t for t in self.crash_times
                            if now - t < self.crash_window_s]
        return len(self.crash_times) < self.max_crash_restarts

    def run(self):
        stop = self._preflight()
        if stop is not None:
            if self._lock_f is not None:
                try:
                    self._lock_f.close()
                except Exception:
                    pass
                self._lock_f = None
            return stop
        self.trace("start", "supervisor_start")
        self.write_status("starting")
        cycles = 0
        try:
            while True:
                cycles += 1
                rc, payload = self._run_child_once()
                if self.stop_requested:
                    self.trace("stop", "signal_stop", rc)
                    self.write_status("stopped")
                    return 0, {"result": "stopped", "role": self.role,
                               "restart_count": self.restart_count,
                               "at": now_iso()}
                if rc == 0:
                    self.trace("stop", "event", rc)
                    self.write_status("event")
                    if not self.restart_on_event:
                        return 0, {"result": "event", "role": self.role,
                                   "child": payload,
                                   "restart_count": self.restart_count,
                                   "at": now_iso()}
                    if self.max_cycles and cycles >= self.max_cycles:
                        self.write_status("stopped_max_cycles")
                        return 0, {"result": "event", "role": self.role,
                                   "child": payload,
                                   "restart_count": self.restart_count,
                                   "at": now_iso()}
                    self.restart_count += 1
                    self.trace("restart", "event_restart_on_event_mode", rc)
                    self.sleep(self.restart_delay_s)
                    continue
                if rc == 4:
                    return self._fail_closed("duplicate_sentinel_child", 4)
                if rc == 5 and payload.get("error_kind") == "invalid_state":
                    return self._fail_closed("invalid_sentinel_state", 5)
                if self.max_cycles and cycles >= self.max_cycles:
                    self.trace("stop", "max_cycles", rc)
                    self.write_status("stopped_max_cycles")
                    return (3 if rc == 3 else rc), {
                        "result": "max_cycles", "role": self.role,
                        "child": payload,
                        "restart_count": self.restart_count, "at": now_iso()}
                if rc == 3:
                    # Healthy timeout rearm; resets the crash streak.
                    self.crash_times = []
                    self.restart_count += 1
                    self.trace("restart", "timeout_rearm", rc)
                    self.write_status("restarting")
                    self.sleep(self.restart_delay_s)
                    continue
                # Crash / signal death / network error_budget: bounded.
                reason = (f"child_exit_{rc}" if rc >= 0
                          else f"child_signal_{-rc}")
                if payload.get("error_kind"):
                    reason = f"child_{payload['error_kind']}"
                self.last_error = reason
                if not self._crash_restart_allowed():
                    return self._fail_closed(
                        f"crash_loop_budget_exceeded:{reason}", 6)
                self.crash_times.append(self.clock())
                self.crash_restart_count += 1
                self.restart_count += 1
                backoff = min(self.backoff_cap_s,
                              self.backoff_base_s
                              * (2 ** (self.crash_restart_count - 1)))
                self.trace("restart", f"{reason}_backoff_{backoff:g}s", rc)
                self.write_status("restarting")
                self.sleep(backoff)
        finally:
            if self._lock_f is not None:
                try:
                    fcntl.flock(self._lock_f, fcntl.LOCK_UN)
                    self._lock_f.close()
                except Exception:
                    pass
                self._lock_f = None


def check_status(role, state_dir):
    """Machine-readable liveness check; never kills anything."""
    status_path = os.path.join(state_dir, f"supervisor-{role}.status.json")
    if not os.path.exists(status_path):
        return 3, {"result": "missing", "role": role, "at": now_iso()}
    try:
        status = read_json(status_path)
        if not valid_status(status, role):
            raise ValueError("corrupt supervisor status fields")
    except Exception:
        return 5, {"result": "corrupt_status", "role": role, "at": now_iso()}
    pid = status.get("pid")
    if pid_alive(pid):
        cmdline = pid_cmdline(pid)
        if "supervisor.py" not in cmdline or role not in cmdline:
            return 5, {"result": "stranger_pid", "role": role, "pid": pid,
                       "state": status.get("state"), "at": now_iso()}
        return 0, {"result": "running", "role": role, "pid": pid,
                   "state": status.get("state"),
                   "heartbeat_at": status.get("heartbeat_at"),
                   "baseline": status.get("baseline"), "at": now_iso()}
    return 3, {"result": "stale_dead_supervisor", "role": role, "pid": pid,
               "state": status.get("state"),
               "heartbeat_at": status.get("heartbeat_at"),
               "baseline": status.get("baseline"), "at": now_iso()}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", required=True, choices=ROLES)
    ap.add_argument("--state-dir", default=os.path.join(
        os.path.expanduser("~"), ".elementals-sentinel"))
    ap.add_argument("--poll-seconds", type=int, default=20)
    ap.add_argument("--max-runtime-seconds", type=int, default=1500)
    ap.add_argument("--heartbeat-seconds", type=float, default=30.0)
    ap.add_argument("--backoff-base-seconds", type=float, default=2.0)
    ap.add_argument("--backoff-cap-seconds", type=float, default=60.0)
    ap.add_argument("--max-crash-restarts", type=int, default=5)
    ap.add_argument("--restart-on-event", action="store_true",
                    help="systemd mode: record event, keep supervising")
    ap.add_argument("--max-cycles", type=int, default=0,
                    help="canary/test bound on child runs (0 = unbounded)")
    ap.add_argument("--check-status", action="store_true")
    ap.add_argument("--print-systemd-unit", action="store_true")
    ap.add_argument("--benchmark-status", type=int, default=0,
                    help="write status N times, print overhead stats")
    a = ap.parse_args(argv)
    if a.print_systemd_unit:
        print(systemd_unit(a.role), end="")
        return 0
    if a.check_status:
        code, payload = check_status(a.role, a.state_dir)
        print(json.dumps(payload, sort_keys=True, allow_nan=False))
        return code
    sup = Supervisor(a.role, a.state_dir, heartbeat_s=a.heartbeat_seconds,
                     backoff_base_s=a.backoff_base_seconds,
                     backoff_cap_s=a.backoff_cap_seconds,
                     max_crash_restarts=a.max_crash_restarts,
                     restart_delay_s=1.0, max_cycles=a.max_cycles,
                     restart_on_event=a.restart_on_event,
                     poll_seconds=a.poll_seconds,
                     max_runtime_seconds=a.max_runtime_seconds)
    if a.benchmark_status:
        # Benchmark the atomic write path on a scratch file; never
        # clobber a live supervisor status in the same state dir.
        os.makedirs(a.state_dir, exist_ok=True)
        scratch = os.path.join(a.state_dir,
                               f".benchmark-{a.role}-{os.getpid()}.json")
        samples = []
        try:
            for i in range(a.benchmark_status):
                samples.append(atomic_write_json(scratch, {
                    "schema": "sentinel-supervisor-status-v1",
                    "role": a.role, "state": "benchmark", "sample": i}))
        finally:
            try:
                os.remove(scratch)
            except OSError:
                pass
        samples.sort()
        print(json.dumps({
            "result": "benchmark_status", "role": a.role,
            "samples": len(samples),
            "median_ms": samples[len(samples) // 2],
            "p95_ms": samples[min(len(samples) - 1,
                                  int(len(samples) * 0.95))],
            "max_ms": samples[-1]}, sort_keys=True, allow_nan=False))
        return 0

    def _stop(signum, frame):
        sup.stop_requested = True
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    code, payload = sup.run()
    print(json.dumps(payload, sort_keys=True, allow_nan=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
