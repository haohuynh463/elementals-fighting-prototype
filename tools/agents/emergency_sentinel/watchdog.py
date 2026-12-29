#!/usr/bin/env python3
"""Heartbeat + watchdog supervisor for canonical sentinel.py.

Canonical watchdog (Issue #259, event
presentation-sync-watchdog-canary-20261227-0652). `check` exit semantics,
single source of truth for the 60s hook:
  0  = Sentinel healthy, no restart; hook continues normal signal check.
  10 = restarted successfully (or restart in flight) OR unacked wake
       event pending; hook wakes/handles exactly once.
  5  = corrupt/invalid state or dead-again budget exhausted; NO restart;
       BLOCKED_SYSTEM + trace; hook wakes model.
  4  = transient lock/duplicate/timeout; backoff + trace; hook continues
       signal check, never blocked indefinitely.

- `supervise` runs sentinel.py as a child, writes heartbeat.json atomically
  every HEARTBEAT_S (10s) with supervisor/child PID, start + heartbeat time,
  baseline/title from the sentinel state file, and sentinel sha256.
- `check` is what the 60s hook calls: heartbeat stale threshold is
  STALE_S=90s (sentinel poll 20s + hook cadence 60s margin). Fresh heartbeat
  + live PID -> no-op exit 0. Stale/dead -> restart at most ONCE per
  incident; the restart is appended to restart.jsonl {at, reason, old_pid,
  new_pid}. A second death within DEAD_AGAIN_S=300s of that restart writes
  BLOCKED_SYSTEM.json and exits 5 without restarting (no loop).
- Exit classification of the child:
  * 0 event: append exactly one wake event, then supervise rearms
    itself immediately (fresh detached supervise, baseline already
    advanced so the token cannot replay) without waiting for ack or
    an AI/model turn. The wake event stays unacked for the hook/model;
    ack lag never gates liveness. Repeated event exits for the same
    key in the replay window fail closed BLOCKED (event_replay_loop),
    and the error_budget restarts_used count is preserved across an
    event restart (an event exit neither consumes nor resets the
    crash budget).
  * 3 timeout (max-runtime no-event): supervise autorestarts a fresh
    supervise process itself, no wake event and no AI wake; the
    ledger chain records exited(timeout) -> restarted (backoff 0,
    clean idle cycle). Early rc3 (stopped) surfaces, no autorestart.
  * 4 duplicate_sentinel: no restart, exit 4 (lock already held elsewhere).
  * killed (rc<0, e.g. SIGKILL): supervise restarts the child itself
    without waiting for the next external check, bounded backoff
    5s doubling to a 60s cap (healthy run >=300s resets the ladder),
    restart.jsonl trace with measured gap_seconds; >=5 killed exits
    in 600s fail closed BLOCKED_SYSTEM exit 5 (no silent loop). The
    restart spawns a fresh supervise process synchronously and
    forwards its exit code: the liveness ledger rejects a restarted
    record with the same supervisor identity, so an in-place loop
    would corrupt the chain (same pattern as error_budget/timeout).
    Ledger required_backoff uses the same 5..60s ladder/cap
    (healthy-run reset, boot-change 0s), so the combined restart
    gap stays within the 60s cap plus spawn overhead.
  * 5 invalid_state (corrupt): NO restart; write BLOCKED_SYSTEM.json with
    the sentinel error trace, exit 5. Corrupt state must be fixed by hand.
  * 5 error_budget (network): trace to restart.jsonl, backoff BACKOFF_S,
    restart once (counts against the single-restart budget); dying again
    within 300s -> BLOCKED_SYSTEM, no further restart.
- Anti-duplicate: flock on watchdog-<role>.lock (non-blocking) for both
  supervise and check-restart paths; canonical sentinel keeps its own lock.
- Liveness ledger wiring: supervise is the sole ledger writer
  (started/heartbeat<=30s/exited/restarted+gap/backoff via
  ledger.append_record; ack path appends acked), check assess is
  read-only before signal logic. --ledger-mode shadow (default:
  write + assess log-only, Gameplay shadow-canary first) | enforce
  (check acts on assess) | off. Append fail/corrupt => BLOCKED_SYSTEM,
  ledger never deleted, liveness never claimed on failure.
- `autostart` is the boot entrypoint: same idempotent alive/restart
  decision as `check`, but a successful (re)start returns 0 without an
  AI wake (restart event wake=false), pending wake events are left
  unacked for the hook/model, and dead-again/restart-in-flight traces
  from before the current boot (btime) never block the first start
  after a VM reboot. BLOCKED states still exit 5 + wake event.
  Registering autostart with the runtime boot mechanism and wiring an
  off-VM dead-man sender are outside this file; cron fallback stays ON
  until a real reboot canary passes.
- Backoff reset: a killed/error restart after a boot-identity change
  pays 0s (VM downtime was the backoff) and after a >=300s healthy
  run pays only the 5s first step; same-boot crash loops keep the
  exponential cap. Ledger chain derives both from identity/timestamps.
- State dir is shared with sentinel so baseline/seen/max_seq survive a
  restart: a token already handled stays suppressed, a new token pending
  during the restart wakes on the child's first polls (missed=0 by design,
  verified in mock tests).
"""
import argparse, fcntl, hashlib, importlib.util, json, os, re, subprocess, sys, time, uuid
from datetime import datetime, timezone, timedelta

VN = timezone(timedelta(hours=7))
HEARTBEAT_S = 10
STALE_S = 90          # stale threshold: >90s without heartbeat = dead
DEAD_AGAIN_S = 300    # second death within 5 min of restart -> BLOCKED
BACKOFF_S = 30        # network error_budget backoff before the 1 restart
KILL_BACKOFF_BASE_S = 5    # killed-child restart backoff first step
KILL_BACKOFF_CAP_S = 60    # killed-child restart backoff cap
KILL_LOOP_MAX = 5          # >=5 killed exits in window -> BLOCKED
KILL_LOOP_WINDOW_S = 600   # crash-loop window
KILL_HEALTHY_RESET_S = 300 # healthy run resets the backoff ladder
EVENT_REPLAY_MAX = 3       # same-key event restarts per window, then BLOCKED
EVENT_REPLAY_WINDOW_S = 300

def now_iso(ts=None):
    return datetime.fromtimestamp(ts or time.time(), VN).isoformat(timespec="seconds")

def atomic_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)

def append_jsonl(path, obj):
    """Append one JSON line atomically: flock + single write + fsync."""
    with open(path, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(json.dumps(obj) + "\n")
        f.flush(); os.fsync(f.fileno())
        fcntl.flock(f, fcntl.LOCK_UN)

def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()

def pid_alive(pid):
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError):
        return False

def _boot_epoch_from_stat(text):
    for line in text.splitlines():
        if line.startswith("btime "):
            try:
                return int(line.split()[1])
            except (IndexError, ValueError):
                return None
    return None

def boot_epoch():
    """Current boot time epoch from /proc/stat btime, or None."""
    try:
        with open("/proc/stat") as f:
            return _boot_epoch_from_stat(f.read())
    except OSError:
        return None

class Paths:
    def __init__(self, state_dir, role):
        self.dir = state_dir
        self.role = role
        self.heartbeat = os.path.join(state_dir, f"heartbeat-{role}.json")
        self.restart_log = os.path.join(state_dir, "restart.jsonl")
        self.blocked = os.path.join(state_dir, f"BLOCKED_SYSTEM-{role}.json")
        self.lock = os.path.join(state_dir, f"watchdog-{role}.lock")
        self.sentinel_state = os.path.join(state_dir, f"sentinel-{role}.json")
        self.sentinel_error = os.path.join(state_dir, f"sentinel-{role}.error.json")
        self.events = os.path.join(state_dir, f"events-{role}.jsonl")
        self.acks = os.path.join(state_dir, f"acks-{role}.jsonl")
        self.stdout_log = os.path.join(state_dir, f"sentinel-{role}.stdout.log")
        self.check_lock = os.path.join(state_dir, f"watchdog-check-{role}.lock")
        self.ledger = os.path.join(state_dir, "liveness", f"{role}.jsonl")

WAKE_KINDS = {"event", "timeout", "blocked"}
EVENT_MAX_BYTES = 1048576
EVENT_KEEP = 3

def _rotate_locked(path, keep):
    for i in range(keep, 0, -1):
        src = path if i == 1 else f"{path}.{i-1}"
        dst = f"{path}.{i}"
        if os.path.exists(src):
            os.replace(src, dst)

def append_event(paths, kind, payload, max_bytes=EVENT_MAX_BYTES, keep=EVENT_KEEP):
    """Append event to events-<role>.jsonl under flock; rotate by size.

    Rotation renames current -> .1 -> .2 -> .3 (oldest dropped). Readers
    scan rotated files oldest-first, so unacked events survive rotation
    until they age past `keep` rotations. Returns the event record.
    """
    rec = {"event_id": uuid.uuid4().hex, "at": now_iso(), "epoch": time.time(),
           "role": paths.role, "kind": kind, "wake": kind in WAKE_KINDS,
           "payload": payload}
    lock_path = paths.events + ".lock"
    with open(lock_path, "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            if os.path.exists(paths.events) and os.path.getsize(paths.events) >= max_bytes:
                _rotate_locked(paths.events, keep)
        except OSError:
            pass
        with open(paths.events, "a") as f:
            f.write(json.dumps(rec) + "\n"); f.flush(); os.fsync(f.fileno())
        fcntl.flock(lf, fcntl.LOCK_UN)
    return rec

def read_events(paths, keep=EVENT_KEEP):
    out = []
    for suffix in [f".{i}" for i in range(keep, 0, -1)] + [""]:
        try:
            for line in open(paths.events + suffix):
                line = line.strip()
                if line:
                    try: out.append(json.loads(line))
                    except Exception: pass  # torn/foreign line: skip, never crash hook
        except OSError:
            pass
    return out

def read_acked_ids(paths):
    ids = set()
    try:
        for line in open(paths.acks):
            try: ids.add(json.loads(line)["event_id"])
            except Exception: pass
    except OSError:
        pass
    return ids

def unacked_events(paths, wake_only=False):
    acked = read_acked_ids(paths)
    return [e for e in read_events(paths)
            if e.get("event_id") not in acked and (e.get("wake") or not wake_only)]

def ack_event(paths, event_id, consumer="model", args=None):
    # Ledger acked record first (sole-writer path via append_record):
    # only when the ledger holds a matching unacked event exit. Legacy
    # pre-wiring events (no ledger / no matching exit) ack as before.
    # Corrupt ledger => LedgerBlocked, nothing acked, never claim live.
    target = None
    for e in read_events(paths):
        if e.get("event_id") == event_id:
            target = e; break
    if args is not None and ledger_enabled(args) and \
            (target or {}).get("kind") == "event":
        lpath = ledger_path(args, paths)
        if os.path.exists(lpath):
            try:
                mod = load_ledger_module(args)
                records = mod.read_ledger(lpath)
                summary = mod.validate_chain(records)
            except Exception as exc:
                raise LedgerBlocked(
                    "ledger_corrupt",
                    {"error": getattr(exc, "code", type(exc).__name__),
                     "detail": getattr(exc, "detail", "")})
            payload = (target or {}).get("payload") or {}
            inner = payload.get("payload") if isinstance(payload, dict) else None
            if isinstance(inner, dict) and inner.get("key"):
                ekey, eseq = _event_key_seq(paths.role, inner, 0)
                exited = summary["unacked"].get((ekey, eseq))
                if exited is not None:
                    try:
                        mod.append_record(lpath, {
                            "schema_version": mod.SCHEMA_VERSION,
                            "event_type": "acked", "role": paths.role,
                            "supervisor_pid": exited["supervisor_pid"],
                            "supervisor_identity":
                                exited["supervisor_identity"],
                            "event_key": ekey, "event_seq": eseq,
                            "acked_at": now_iso()})
                    except Exception as exc:
                        raise LedgerBlocked(
                            "ledger_append_failed",
                            {"phase": "acked",
                             "error": getattr(exc, "code",
                                              type(exc).__name__),
                             "detail": getattr(exc, "detail", "")})
    append_jsonl(paths.acks, {"event_id": event_id, "ack_at": now_iso(),
                              "epoch": time.time(), "consumer": consumer})

def log_raw_stdout(paths, raw):
    """Raw child stdout goes to a log file only, never to hook/model output."""
    if raw:
        with open(paths.stdout_log, "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.write(f"[{now_iso()}] {raw}\n"); f.flush()
            fcntl.flock(f, fcntl.LOCK_UN)


def last_restart(paths):
    try:
        lines = open(paths.restart_log).read().strip().splitlines()
        for line in reversed(lines):
            r = json.loads(line)
            if r.get("action") == "restart":
                return r
    except Exception:
        pass
    return None

def _restart_traces(paths):
    out = []
    try:
        lines = open(paths.restart_log).read().strip().splitlines()
    except Exception:
        return out
    for line in lines:
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out

def _event_replay_count(paths, key, now, window_s=EVENT_REPLAY_WINDOW_S,
                        boot=None):
    """Prior same-key event restarts in window (current boot only)."""
    if not key:
        return 0
    n = 0
    for r in _restart_traces(paths):
        epoch = r.get("epoch")
        if r.get("action") == "restart" \
                and r.get("reason") == "event_restart" \
                and r.get("key") == key \
                and isinstance(epoch, (int, float)) \
                and now - epoch <= window_s \
                and not (boot and epoch < boot):
            n += 1
    return n

def dead_again_applies(prev, now, window_s, boot=None,
                       prior_exit_reason=None):
    """Dead-again guard with event/boot exclusion (FI Case 1/3/5).

    A restart that followed an exit_reason=event exit does not consume
    the dead_again budget: the next death (e.g. kill -9 80s later)
    restarts instead of BLOCKED. Traces from before the current boot
    never block the first start after reboot. Every other death
    inside the window still applies, so a real crash loop stays
    fail-closed (at most one exempt restart per event exit, because
    that restart trace records the following exit_reason)."""
    if not prev:
        return False
    if prior_exit_reason == "event":
        return False
    if prev.get("exit_reason") == "event" or prev.get("reason") in (
            "event_restart", "autorestart_event"):
        return False
    epoch = prev.get("epoch")
    if not isinstance(epoch, (int, float)) or isinstance(epoch, bool):
        return False
    if boot and epoch < boot:
        return False
    return now - epoch < window_s

def write_blocked(paths, reason, detail):
    atomic_json(paths.blocked, {"result": "BLOCKED_SYSTEM", "role": paths.role,
                                "at": now_iso(), "reason": reason, "detail": detail})

# ---------------------------------------------------------------------------
# Liveness ledger wiring (Issue #259, event
# gameplay-liveness-wiring-20261227-2358). watchdog.py is the SOLE writer:
# supervise appends started/heartbeat/exited/restarted and the ack path
# appends acked, always through ledger.append_record (never direct file
# writes). `check` (the 60s hook entry) only ASSESSes read-only before the
# ordinary signal logic. Modes: off (no ledger), shadow (write + assess
# log-only in check output; default, Gameplay shadow-canary first),
# enforce (check acts on the assess decision). Append failure/corrupt
# ledger => BLOCKED_SYSTEM + escalate event; the ledger is never deleted
# or repaired by hand here and liveness is never claimed on failure.
# Ledger path: <state-dir>/liveness/<role>.jsonl (packet path
# ~/.elementals-sentinel/liveness/<role>.jsonl with the default state dir).
LEDGER_MODES = ("off", "shadow", "enforce")
_ledger_mod = None

def load_ledger_module(args):
    """Import sentinel_liveness/ledger.py from repo or deployed layout."""
    global _ledger_mod
    if _ledger_mod is not None:
        return _ledger_mod
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = []
    if getattr(args, "ledger_module", None):
        candidates.append(args.ledger_module)
    candidates += [
        os.path.join(here, "..", "sentinel_liveness", "ledger.py"),
        os.path.join(args.state_dir, "sentinel-liveness", "tools", "agents",
                     "sentinel_liveness", "ledger.py"),
        os.path.join(args.state_dir, "sentinel_liveness", "ledger.py"),
        os.path.join(args.state_dir, "ledger.py"),
    ]
    for cand in candidates:
        cand = os.path.normpath(os.path.expanduser(cand))
        if os.path.isfile(cand):
            spec = importlib.util.spec_from_file_location(
                "sentinel_liveness_ledger", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _ledger_mod = mod
            return mod
    raise FileNotFoundError("ledger.py not found in: " + ", ".join(candidates))

def ledger_path(args, paths):
    return os.path.expanduser(args.ledger_path) if getattr(
        args, "ledger_path", None) else paths.ledger

def ledger_enabled(args):
    return getattr(args, "ledger_mode", "shadow") != "off"

def _baseline(paths):
    """(baseline_token, baseline_seq) from the sentinel state file."""
    st = read_json(paths.sentinel_state, {}) or {}
    token = "none"
    base = st.get("baseline")
    if isinstance(base, str) and "|" in base:
        tail = base.rsplit("|", 1)[1]
        if tail.isdigit():
            token = tail
    seq = 0
    m = re.search(r"\bs(\d+)\b", st.get("status_title") or "")
    if m:
        seq = int(m.group(1))
    return token, seq

def _status_seq(paths):
    st = read_json(paths.sentinel_state, {}) or {}
    m = re.search(r"\bs(\d+)\b", st.get("status_title") or "")
    return int(m.group(1)) if m else 0

def _event_key_seq(role, payload, last_seq):
    """Ledger event_key (no '|' allowed by schema) + event_seq."""
    detail = payload.get("detail") if isinstance(payload, dict) else None
    token = None; seq = None
    if isinstance(detail, dict):
        token = detail.get("token"); seq = detail.get("seq")
    key = payload.get("key") if isinstance(payload, dict) else None
    if token is None and isinstance(key, str) and "|" in key:
        token = key.rsplit("|", 1)[1]
    if not (isinstance(token, str) and token.isdigit()):
        token = "unknown"
    if type(seq) is not int or seq < 0:
        seq = last_seq
    return f"{role}:{token}", seq

class LedgerBlocked(Exception):
    def __init__(self, reason, detail):
        super().__init__(reason)
        self.reason = reason; self.detail = detail

def _ledger_blocked(paths, args, reason, detail):
    # Idempotent blocked wake: while a blocked event with the same reason
    # is still unacked, repeated checks (hook 60s enforce corrupt /
    # restart_loop / abnormal_gap / clock / probe / unreadable, supervise
    # preflight) return that same event_id exit5 without appending a
    # duplicate wake. Only after ack may the same reason escalate again.
    for ev in unacked_events(paths, wake_only=True):
        payload = ev.get("payload") or {}
        if ev.get("kind") == "blocked" and payload.get("reason") == reason:
            print(json.dumps({"result": "BLOCKED_SYSTEM", "reason": reason,
                              "event_id": ev["event_id"], "role": args.role,
                              "deduped": True, "at": now_iso()}))
            return 5
    write_blocked(paths, reason, detail)
    ev = append_event(paths, "blocked", {"reason": reason, "detail": detail},
                      args.event_max_bytes, args.event_keep)
    print(json.dumps({"result": "BLOCKED_SYSTEM", "reason": reason,
                      "event_id": ev["event_id"], "role": args.role,
                      "at": now_iso()}))
    return 5

def _reconcile_dead_active(mod, path, records):
    """Close a prior active run whose supervisor+child are provably dead.

    VM restart / SIGKILL leaves the chain active with no exited record.
    The next supervise (sole writer) appends exited(killed) with
    exit_at = last heartbeat (last proof of life, so the following
    restarted gap is a truthful lower bound, never hidden). A still-live
    identity is a duplicate supervisor: refuse, write nothing.
    Returns (records, summary) refreshed after any reconcile append.
    """
    summary = mod.validate_chain(records)
    if summary["state"] != "active":
        return records, summary
    active = summary["active"]
    if mod.default_probe(active["supervisor_pid"],
                         active["supervisor_identity"]) or \
            mod.default_probe(active["child_pid"],
                              active["child_identity"]):
        raise LedgerBlocked("ledger_duplicate_supervisor",
                            {"supervisor_pid": active["supervisor_pid"],
                             "child_pid": active["child_pid"]})
    run_started = active["started_at"] if active["event_type"] == "started" \
        else active["restarted_at"]
    exit_at = run_started
    for rec in records:
        if rec["event_type"] == "heartbeat" and \
                rec["supervisor_identity"] == active["supervisor_identity"]:
            exit_at = rec["heartbeat_at"]
    mod.append_record(path, {
        "schema_version": mod.SCHEMA_VERSION, "event_type": "exited",
        "role": active["role"],
        "supervisor_pid": active["supervisor_pid"],
        "supervisor_identity": active["supervisor_identity"],
        "child_pid": active["child_pid"],
        "child_identity": active["child_identity"],
        "started_at": run_started, "exit_at": exit_at,
        "exit_code": -9, "exit_reason": "killed",
        "event_key": None, "event_seq": None})
    records = mod.read_ledger(path)
    return records, mod.validate_chain(records)


def _prior_killed_restarts(paths, now, window_s):
    """Epochs of prior child_killed restarts in window, current boot.

    Guard/backoff traces from before a boot-epoch change are reset:
    VM downtime was the backoff, the old boot must not charge the new
    one (FI Case 5)."""
    epochs = []
    try:
        lines = open(paths.restart_log).read().strip().splitlines()
    except Exception:
        return epochs
    for line in lines:
        try:
            r = json.loads(line)
        except Exception:
            continue
        boot = boot_epoch()
        if r.get("action") == "restart" and r.get("reason") == "child_killed" \
                and isinstance(r.get("epoch"), (int, float)) \
                and now - r["epoch"] <= window_s \
                and not (boot and r["epoch"] < boot):
            epochs.append(r["epoch"])
    return epochs

def _supervise_cmd(args, restarts_used):
    cmd = [sys.executable, os.path.abspath(__file__), "supervise",
           "--role", args.role, "--state-dir", args.state_dir,
           "--sentinel", args.sentinel,
           "--poll-seconds", str(args.poll_seconds),
           "--max-runtime-seconds", str(args.max_runtime_seconds),
           "--heartbeat-s", str(args.heartbeat_s),
           "--stale-s", str(args.stale_s),
           "--dead-again-s", str(args.dead_again_s),
           "--backoff-s", str(args.backoff_s),
           "--lock-timeout-s", str(args.lock_timeout_s),
           "--event-max-bytes", str(args.event_max_bytes),
           "--event-keep", str(args.event_keep),
           "--ledger-mode", args.ledger_mode,
           "--ledger-heartbeat-s", str(args.ledger_heartbeat_s),
           "--kill-backoff-base-s", str(args.kill_backoff_base_s),
           "--kill-backoff-cap-s", str(args.kill_backoff_cap_s),
           "--kill-loop-max", str(args.kill_loop_max),
           "--kill-loop-window-s", str(args.kill_loop_window_s),
           "--kill-healthy-reset-s", str(args.kill_healthy_reset_s),
           "--restarts-used", str(restarts_used)]
    if args.ledger_path: cmd += ["--ledger-path", args.ledger_path]
    if args.ledger_module: cmd += ["--ledger-module", args.ledger_module]
    return cmd


def supervise(args):
    paths = Paths(args.state_dir, args.role)
    os.makedirs(args.state_dir, exist_ok=True)
    lock_f = open(paths.lock, "a+")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(json.dumps({"result": "duplicate_watchdog", "role": args.role, "at": now_iso()}))
        return 4
    # Liveness ledger writer setup (sole writer; see load_ledger_module).
    mod = None; lpath = None
    if ledger_enabled(args):
        if not (0 < args.ledger_heartbeat_s <= 30):
            return _ledger_blocked(paths, args, "ledger_heartbeat_interval",
                                   {"ledger_heartbeat_s": args.ledger_heartbeat_s})
        try:
            mod = load_ledger_module(args)
            lpath = ledger_path(args, paths)
            os.makedirs(os.path.dirname(os.path.abspath(lpath)), exist_ok=True)
        except Exception as exc:
            return _ledger_blocked(paths, args, "ledger_module_missing",
                                   {"error": type(exc).__name__})
    restarts_used = args.restarts_used
    while True:
        # Preflight: corrupt sentinel state must not restart-loop.
        if os.path.exists(paths.sentinel_state) and read_json(paths.sentinel_state) is None:
            write_blocked(paths, "corrupt_state_preflight",
                          {"state_file": paths.sentinel_state})
            print(json.dumps({"result": "BLOCKED_SYSTEM", "reason": "corrupt_state",
                              "role": args.role, "at": now_iso()}))
            return 5
        # Ledger preflight: read + reconcile a provably-dead prior run.
        # Corrupt ledger => BLOCKED, never delete/repair, never claim live.
        prior_exit = None; restart_count = 1
        if mod is not None:
            try:
                records = mod.read_ledger(lpath)
                records, summary = _reconcile_dead_active(mod, lpath, records)
            except LedgerBlocked as exc:
                return _ledger_blocked(paths, args, exc.reason, exc.detail)
            except Exception as exc:
                return _ledger_blocked(
                    paths, args, "ledger_corrupt",
                    {"error": getattr(exc, "code", type(exc).__name__),
                     "detail": getattr(exc, "detail", "")})
            if summary["state"] == "exited":
                prior_exit = summary["last_exit"]
                restart_count = sum(1 for r in records
                                    if r["event_type"] == "restarted") + 1
                # Deterministic backoff: wait BEFORE spawn so the
                # restarted gap truthfully covers the required backoff.
                # Boot-identity change / long healthy prior run reset
                # it (ledger rule) so VM downtime is not charged twice.
                prior_run = int(mod.parse_timestamp(
                    prior_exit["exit_at"]).timestamp()
                    - mod.parse_timestamp(
                        prior_exit["started_at"]).timestamp())
                cur_identity = mod.process_identity(os.getpid())
                boot_changed = mod.boot_id_of(
                    prior_exit["supervisor_identity"]) != mod.boot_id_of(
                    cur_identity)
                needed = mod.required_backoff_seconds(
                    prior_exit["exit_reason"], restart_count,
                    boot_changed=boot_changed,
                    prior_run_seconds=max(0, prior_run))
                prev_epoch = mod.parse_timestamp(
                    prior_exit["exit_at"]).timestamp()
                wait = prev_epoch + needed - time.time()
                if wait > 0:
                    time.sleep(wait)
        cmd = [sys.executable, args.sentinel, "--role", args.role,
               "--state-dir", args.state_dir,
               "--poll-seconds", str(args.poll_seconds),
               "--max-runtime-seconds", str(args.max_runtime_seconds)]
        child = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)
        started = time.time()
        started_iso = now_iso(started)
        sup_identity = child_identity = None
        last_seq = 0
        if mod is not None:
            sup_identity = mod.process_identity(os.getpid())
            child_identity = mod.process_identity(child.pid)
            token, base_seq = _baseline(paths)
            last_seq = base_seq
            if sup_identity is None or child_identity is None:
                child.kill(); child.wait()
                return _ledger_blocked(paths, args, "ledger_identity_unavailable",
                                       {"supervisor_pid": os.getpid(),
                                        "child_pid": child.pid})
            common = {"schema_version": mod.SCHEMA_VERSION, "role": args.role,
                      "supervisor_pid": os.getpid(),
                      "supervisor_identity": sup_identity,
                      "child_pid": child.pid,
                      "child_identity": child_identity,
                      "baseline_token": token, "baseline_seq": base_seq,
                      "poll_seconds": args.poll_seconds,
                      "max_runtime_seconds": args.max_runtime_seconds}
            try:
                if prior_exit is None:
                    mod.append_record(lpath, dict(
                        common, event_type="started",
                        started_at=started_iso))
                else:
                    restarted_iso = now_iso()
                    gap = int(mod.parse_timestamp(restarted_iso).timestamp()
                              - mod.parse_timestamp(
                                  prior_exit["exit_at"]).timestamp())
                    needed = mod.required_backoff_seconds(
                        prior_exit["exit_reason"], restart_count,
                        boot_changed=mod.boot_id_of(
                            prior_exit["supervisor_identity"])
                        != mod.boot_id_of(sup_identity),
                        prior_run_seconds=max(0, int(
                            mod.parse_timestamp(
                                prior_exit["exit_at"]).timestamp()
                            - mod.parse_timestamp(
                                prior_exit["started_at"]).timestamp())))
                    mod.append_record(lpath, dict(
                        common, event_type="restarted",
                        previous_supervisor_pid=prior_exit["supervisor_pid"],
                        previous_supervisor_identity=prior_exit["supervisor_identity"],
                        previous_child_pid=prior_exit["child_pid"],
                        previous_child_identity=prior_exit["child_identity"],
                        previous_exit_at=prior_exit["exit_at"],
                        restarted_at=restarted_iso, gap_seconds=gap,
                        restart_count=restart_count,
                        backoff_seconds=min(needed, gap)))
                    started_iso = restarted_iso
            except Exception as exc:
                child.kill(); child.wait()
                return _ledger_blocked(
                    paths, args, "ledger_append_failed",
                    {"error": getattr(exc, "code", type(exc).__name__),
                     "detail": getattr(exc, "detail", "")})
        last_ledger_hb = time.time()
        while child.poll() is None:
            st = read_json(paths.sentinel_state, {}) or {}
            atomic_json(paths.heartbeat, {
                "role": args.role, "supervisor_pid": os.getpid(),
                "child_pid": child.pid, "started_at": now_iso(started),
                "heartbeat_at": now_iso(), "heartbeat_epoch": time.time(),
                "baseline": st.get("baseline"), "status_title": st.get("status_title"),
                "sentinel_sha256": sha256_file(args.sentinel),
                "restarts_used": restarts_used})
            if mod is not None and \
                    time.time() - last_ledger_hb >= args.ledger_heartbeat_s:
                last_seq = max(last_seq, _status_seq(paths))
                try:
                    mod.append_record(lpath, {
                        "schema_version": mod.SCHEMA_VERSION,
                        "event_type": "heartbeat", "role": args.role,
                        "supervisor_pid": os.getpid(),
                        "supervisor_identity": sup_identity,
                        "child_pid": child.pid,
                        "child_identity": child_identity,
                        "heartbeat_at": now_iso(), "seq": last_seq})
                    last_ledger_hb = time.time()
                except Exception as exc:
                    child.kill(); child.wait()
                    return _ledger_blocked(
                        paths, args, "ledger_append_failed",
                        {"phase": "heartbeat",
                         "error": getattr(exc, "code", type(exc).__name__),
                         "detail": getattr(exc, "detail", "")})
            time.sleep(args.heartbeat_s)
        out = (child.stdout.read() or "").strip()
        log_raw_stdout(paths, out)
        try:
            payload = json.loads(out) if out else {}
        except Exception:
            payload = {"raw": out[:200]}
        rc = child.returncode
        if mod is not None:
            duration = time.time() - started
            if rc == 0:
                reason = "event"
                ekey, eseq = _event_key_seq(args.role, payload, last_seq)
            elif rc == 3 and duration >= \
                    args.max_runtime_seconds - args.poll_seconds:
                reason, ekey, eseq = "timeout", None, None
            elif rc == 3:
                # Early rc3 is not a max-runtime timeout; the chain
                # rightly rejects timeout-before-max, so record stopped.
                reason, ekey, eseq = "stopped", None, None
            elif rc is not None and rc < 0:
                reason, ekey, eseq = "killed", None, None
            else:
                reason, ekey, eseq = "error", None, None
            try:
                mod.append_record(lpath, {
                    "schema_version": mod.SCHEMA_VERSION,
                    "event_type": "exited", "role": args.role,
                    "supervisor_pid": os.getpid(),
                    "supervisor_identity": sup_identity,
                    "child_pid": child.pid,
                    "child_identity": child_identity,
                    "started_at": started_iso, "exit_at": now_iso(),
                    "exit_code": rc, "exit_reason": reason,
                    "event_key": ekey, "event_seq": eseq})
            except Exception as exc:
                return _ledger_blocked(
                    paths, args, "ledger_append_failed",
                    {"phase": "exited",
                     "error": getattr(exc, "code", type(exc).__name__),
                     "detail": getattr(exc, "detail", "")})
        if rc == 0:
            # Restart-on-event (FI Case 1/2): append the wake event
            # exactly once, then rearm immediately. Ack/model turn is
            # never a liveness condition; the event stays unacked for
            # the hook/model and baseline already advanced in the
            # sentinel state, so the new child cannot replay it.
            # Same-key event exits looping in the window are not a
            # healthy event stream: fail closed instead of spawning.
            ev = append_event(paths, "event",
                              {"returncode": rc, "payload": payload},
                              args.event_max_bytes, args.event_keep)
            key = payload.get("key")
            exit_epoch = time.time()
            replay = _event_replay_count(paths, key, exit_epoch,
                                         boot=boot_epoch())
            if replay >= EVENT_REPLAY_MAX:
                write_blocked(paths, "event_replay_loop",
                              {"key": key, "replay": replay,
                               "window_s": EVENT_REPLAY_WINDOW_S})
                bev = append_event(paths, "blocked",
                                   {"reason": "event_replay_loop",
                                    "key": key, "replay": replay},
                                   args.event_max_bytes, args.event_keep)
                print(json.dumps({"result": "BLOCKED_SYSTEM",
                                  "reason": "event_replay_loop",
                                  "event_id": bev["event_id"],
                                  "wake_event_id": ev["event_id"],
                                  "role": args.role, "at": now_iso()}))
                return 5
            fcntl.flock(lock_f, fcntl.LOCK_UN); lock_f.close()
            try:
                proc = subprocess.Popen(
                    _supervise_cmd(args, restarts_used),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True)
            except Exception as exc:
                bev = append_event(
                    paths, "blocked",
                    {"reason": "event_restart_failed",
                     "error": type(exc).__name__},
                    args.event_max_bytes, args.event_keep)
                print(json.dumps({"result": "BLOCKED_SYSTEM",
                                  "reason": "event_restart_failed",
                                  "event_id": bev["event_id"],
                                  "wake_event_id": ev["event_id"],
                                  "role": args.role, "at": now_iso()}))
                return 5
            append_jsonl(paths.restart_log, {
                "at": now_iso(), "action": "restart", "role": args.role,
                "reason": "event_restart", "exit_reason": "event",
                "key": key, "old_pid": child.pid, "new_pid": proc.pid,
                "exit_code": rc, "epoch": time.time(),
                "boot_epoch": boot_epoch(),
                "gap_seconds": round(time.time() - exit_epoch, 3),
                "restarts_used": restarts_used})
            summary = {"result": payload.get("result", "event"),
                       "kind": "event", "event_id": ev["event_id"],
                       "returncode": rc, "role": args.role,
                       "at": now_iso(), "restarted": True,
                       "new_pid": proc.pid}
            if key: summary["key"] = key
            print(json.dumps(summary))
            return 0
        if rc is not None and rc < 0:
            # Killed child (SIGKILL pattern, Issue #315 cycle 4):
            # restart without waiting for the next external check.
            exit_epoch = time.time()
            duration = exit_epoch - started
            if duration >= args.kill_healthy_reset_s:
                streak = 1
            else:
                streak = len(_prior_killed_restarts(
                    paths, exit_epoch, args.kill_loop_window_s)) + 1
            if streak >= args.kill_loop_max:
                append_jsonl(paths.restart_log, {
                    "at": now_iso(), "action": "crash_loop_blocked",
                    "role": args.role, "reason": "child_killed",
                    "old_pid": child.pid, "exit_code": rc,
                    "streak": streak, "epoch": exit_epoch,
                    "gap_seconds": 0})
                write_blocked(paths, "crash_loop_child_killed",
                              {"streak": streak, "exit_code": rc,
                               "window_s": args.kill_loop_window_s})
                ev = append_event(paths, "blocked",
                                  {"reason": "crash_loop_child_killed",
                                   "streak": streak, "exit_code": rc},
                                  args.event_max_bytes, args.event_keep)
                print(json.dumps({"result": "BLOCKED_SYSTEM",
                                  "reason": "crash_loop_child_killed",
                                  "event_id": ev["event_id"],
                                  "streak": streak, "role": args.role,
                                  "at": now_iso()}))
                return 5
            backoff = min(args.kill_backoff_cap_s,
                          args.kill_backoff_base_s * (2 ** (streak - 1)))
            if backoff > 0:
                time.sleep(backoff)
            # Fresh supervise process (ledger restarted identity rule);
            # release the duplicate lock first so it can re-acquire.
            fcntl.flock(lock_f, fcntl.LOCK_UN); lock_f.close()
            try:
                proc = subprocess.Popen(_supervise_cmd(args, restarts_used))
            except Exception as exc:
                ev = append_event(paths, "blocked",
                                  {"reason": "killed_restart_failed",
                                   "error": type(exc).__name__},
                                  args.event_max_bytes, args.event_keep)
                print(json.dumps({"result": "BLOCKED_SYSTEM",
                                  "reason": "killed_restart_failed",
                                  "event_id": ev["event_id"],
                                  "role": args.role, "at": now_iso()}))
                return 5
            append_jsonl(paths.restart_log, {
                "at": now_iso(), "action": "restart", "role": args.role,
                "reason": "child_killed", "exit_reason": "killed",
                "old_pid": child.pid,
                "new_pid": proc.pid, "exit_code": rc, "streak": streak,
                "backoff_s": backoff, "epoch": time.time(),
                "gap_seconds": round(time.time() - exit_epoch, 3)})
            return proc.wait()
        if rc == 5 and payload.get("error_kind") == "invalid_state":
            write_blocked(paths, "corrupt_state_exit5",
                          {"payload": payload,
                           "error_trace": read_json(paths.sentinel_error)})
            ev = append_event(paths, "blocked", {"reason": "corrupt_state", "payload": payload},
                              args.event_max_bytes, args.event_keep)
            print(json.dumps({"result": "BLOCKED_SYSTEM", "reason": "corrupt_state",
                              "event_id": ev["event_id"],
                              "role": args.role, "at": now_iso()}))
            return 5
        if rc == 5:  # network error_budget: backoff + one restart
            append_jsonl(paths.restart_log, {
                "at": now_iso(), "action": "error_budget", "role": args.role,
                "old_pid": child.pid, "payload": payload,
                "backoff_s": args.backoff_s, "restarts_used": restarts_used})
            if restarts_used >= 1:
                write_blocked(paths, "dead_again_within_budget", {"payload": payload})
                ev = append_event(paths, "blocked", {"reason": "dead_again", "payload": payload},
                                  args.event_max_bytes, args.event_keep)
                print(json.dumps({"result": "BLOCKED_SYSTEM", "event_id": ev["event_id"],
                                  "reason": "dead_again", "role": args.role,
                                  "at": now_iso()}))
                return 5
            time.sleep(args.backoff_s)
            restarts_used += 1
            append_jsonl(paths.restart_log, {
                "at": now_iso(), "action": "restart", "role": args.role,
                "reason": "network_error_budget", "exit_reason": "error",
                "old_pid": child.pid,
                "new_pid": None, "epoch": time.time()})
            # One supervisor process per ledger run: the chain rejects a
            # restarted record with the same supervisor identity as the
            # prior run (duplicate-supervisor guard), so the internal
            # error_budget restart spawns a fresh supervise process and
            # forwards its exit code. Lock released first; the new
            # process re-acquires it (duplicate guard still applies).
            fcntl.flock(lock_f, fcntl.LOCK_UN); lock_f.close()
            return subprocess.run(
                _supervise_cmd(args, restarts_used)).returncode
        if rc == 3 and payload.get("result") == "no_event_timeout" and \
                time.time() - started >= \
                args.max_runtime_seconds - args.poll_seconds:
            # Max-runtime idle timeout: autorestart without AI wake.
            # Spawn a fresh detached supervise (new supervisor identity
            # for the ledger chain), release the lock first so it can
            # re-acquire; no wake event is appended, so hook/check and
            # the model are not woken for a clean cycle. Spawn failure
            # is BLOCKED + wake event, never silent death.
            fcntl.flock(lock_f, fcntl.LOCK_UN); lock_f.close()
            try:
                proc = subprocess.Popen(
                    _supervise_cmd(args, 0), stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, start_new_session=True)
            except Exception as exc:
                ev = append_event(
                    paths, "blocked",
                    {"reason": "timeout_autorestart_failed",
                     "error": type(exc).__name__},
                    args.event_max_bytes, args.event_keep)
                print(json.dumps({"result": "BLOCKED_SYSTEM",
                                  "reason": "timeout_autorestart_failed",
                                  "event_id": ev["event_id"],
                                  "role": args.role, "at": now_iso()}))
                return 5
            append_jsonl(paths.restart_log, {
                "at": now_iso(), "action": "autorestart_timeout",
                "role": args.role, "old_pid": child.pid,
                "new_pid": proc.pid, "epoch": time.time()})
            print(json.dumps({"result": "autorestarted_timeout",
                              "kind": "timeout", "returncode": rc,
                              "new_pid": proc.pid, "role": args.role,
                              "at": now_iso()}))
            return 0
        # Early 3 stopped, 4 duplicate, other: surface (0 handled above).
        kind = {3: "timeout"}.get(rc, "child_exit")
        ev = append_event(paths, kind, {"returncode": rc, "payload": payload},
                          args.event_max_bytes, args.event_keep)
        summary = {"result": payload.get("result", kind), "kind": kind,
                   "event_id": ev["event_id"], "returncode": rc,
                   "role": args.role, "at": now_iso()}
        if payload.get("key"): summary["key"] = payload["key"]
        print(json.dumps(summary))
        return rc

def assess_ledger(args, paths):
    """Read-only liveness assess for the hook check path. Never writes."""
    if not ledger_enabled(args):
        return None
    try:
        mod = load_ledger_module(args)
        return mod.assess_liveness(ledger_path(args, paths), now_iso())
    except Exception as exc:
        return {"live": False, "state": "not_live",
                "reason": "ledger_unreadable", "escalate": True,
                "hook_action": "wake_and_escalate", "role": args.role,
                "heartbeat_age_seconds": None, "record_count": 0,
                "error": type(exc).__name__}


def check(args):
    """Hook entry (see HOOK-CHECK-CONTRACT.md).

    Exit codes: 0 alive (hook continues to signal check), 10 restarted /
    restarting / unacked wake event (hook wakes exactly once), 4 transient
    lock/duplicate (hook continues), 5 BLOCKED_SYSTEM (hook wakes model).
    Idempotent: concurrent/repeated checks never restart twice.
    """
    paths = Paths(args.state_dir, args.role)
    os.makedirs(args.state_dir, exist_ok=True)
    lock_f = open(paths.check_lock, "a+")
    deadline = time.time() + args.lock_timeout_s
    while True:
        try:
            fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB); break
        except BlockingIOError:
            if time.time() >= deadline:
                print(json.dumps({"result": "check_lock_timeout"})); return 4
            time.sleep(0.05)
    try:
        return _check_locked(args, paths,
                             autostart=getattr(args, "mode", "") == "autostart")
    finally:
        fcntl.flock(lock_f, fcntl.LOCK_UN); lock_f.close()

def _check_locked(args, paths, autostart=False):
    # Hook assess (read-only) BEFORE ordinary signal logic. Shadow mode:
    # decision is reported in output only, exit semantics unchanged.
    # Enforce: live -> ordinary alive path; restart_pending -> silent
    # (bounded by the 90s assess window, then supervisor_exited
    # escalates); corrupt/loop/abnormal-gap/clock/probe -> BLOCKED wake,
    # no restart; stale/dead/exited/no-ledger -> ordinary restart path
    # with the assess reason/age/record_count in the output.
    decision = assess_ledger(args, paths)
    if decision is not None and args.ledger_mode == "enforce":
        reason = decision.get("reason")
        if reason == "restart_pending":
            # Rearm already in flight (bounded by the assess window);
            # an unacked wake is reported for exactly-once handling
            # but never blocks or delays that rearm (FI Case 2).
            pend = [] if autostart else unacked_events(
                paths, wake_only=True)
            out = {"result": "restart_pending", "liveness": decision}
            if pend:
                out.update({"event_id": pend[0]["event_id"],
                            "kind": pend[0].get("kind"),
                            "unacked_wake": len(pend)})
                print(json.dumps(out)); return 10
            print(json.dumps(out)); return 0
        if reason in ("ledger_corrupt", "ledger_unreadable",
                      "restart_loop", "abnormal_gap_unacked",
                      "clock_skew", "probe_error"):
            return _ledger_blocked(
                paths, args, "liveness_" + str(reason),
                {"reason": reason,
                 "heartbeat_age_seconds":
                     decision.get("heartbeat_age_seconds"),
                 "record_count": decision.get("record_count")})
    # Autostart never consumes/wakes on a pending event: it only makes
    # sure a supervisor is running and leaves the event for hook/model.
    # Check-unacked never blocks liveness (FI Case 2/3b): alive +
    # unacked wakes exactly once by event_id; dead + unacked restarts
    # FIRST, then wakes with that same event_id. Only a pending
    # fail-closed blocked (crash loop / corrupt / liveness) from the
    # current boot withholds restart.
    pending = [] if autostart else unacked_events(paths, wake_only=True)
    hb = read_json(paths.heartbeat, {}) or {}
    age = time.time() - hb.get("heartbeat_epoch", 0)
    alive = bool(hb and age <= args.stale_s
                 and pid_alive(hb.get("supervisor_pid")))
    if alive:
        if pending:
            blocked = pending[0].get("kind") == "blocked"
            print(json.dumps(
                {"result": "BLOCKED_SYSTEM" if blocked else "wake",
                 "event_id": pending[0]["event_id"],
                 "kind": pending[0].get("kind"),
                 "unacked_wake": len(pending), "alive": True}))
            return 5 if blocked else 10
        print(json.dumps({"result": "alive", "age_s": round(age, 1),
                          "child_pid": hb.get("child_pid"),
                          "liveness": decision}))
        return 0
    btime = boot_epoch()
    if pending and pending[0].get("kind") == "blocked":
        preason = (pending[0].get("payload") or {}).get("reason") or ""
        pepoch = pending[0].get("epoch")
        old_boot = bool(btime and isinstance(pepoch, (int, float))
                        and pepoch < btime)
        if not old_boot and (preason.startswith("crash_loop")
                             or preason.startswith("corrupt")
                             or preason.startswith("liveness_")
                             or preason == "event_replay_loop"):
            print(json.dumps({"result": "BLOCKED_SYSTEM",
                              "reason": preason,
                              "event_id": pending[0]["event_id"],
                              "kind": "blocked",
                              "unacked_wake": len(pending)}))
            return 5
    # Dead or stale. Corrupt state: never restart.
    if os.path.exists(paths.sentinel_state) and read_json(paths.sentinel_state) is None:
        write_blocked(paths, "corrupt_state_check", {"heartbeat_age_s": round(age, 1)})
        ev = append_event(paths, "blocked", {"reason": "corrupt_state"},
                          args.event_max_bytes, args.event_keep)
        print(json.dumps({"result": "BLOCKED_SYSTEM", "reason": "corrupt_state",
                          "event_id": ev["event_id"]}))
        return 5
    prev = last_restart(paths)
    # Traces from before this boot describe a dead VM generation: a
    # reused PID must not read as restart-in-flight and the dead-again
    # budget must not block the first start after reboot (FI Case 5).
    if prev and btime and isinstance(prev.get("epoch"), (int, float)) \
            and prev["epoch"] < btime:
        prev = None
    prior_exit_reason = None
    if pending and pending[0].get("kind") == "event":
        prior_exit_reason = "event"
    if prev and pid_alive(prev.get("new_pid")):
        # Restart already in flight/alive: idempotent no-op, not BLOCKED.
        out = {"result": "restarting", "new_pid": prev.get("new_pid")}
        if pending:
            out.update({"event_id": pending[0]["event_id"],
                        "unacked_wake": len(pending)})
        print(json.dumps(out))
        return 0 if autostart else 10
    if dead_again_applies(prev, time.time(), args.dead_again_s,
                          boot=btime,
                          prior_exit_reason=prior_exit_reason):
        write_blocked(paths, "dead_again_within_5min",
                      {"last_restart": prev, "heartbeat_age_s": round(age, 1)})
        ev = append_event(paths, "blocked", {"reason": "dead_again"},
                          args.event_max_bytes, args.event_keep)
        print(json.dumps({"result": "BLOCKED_SYSTEM", "reason": "dead_again",
                          "event_id": ev["event_id"]}))
        return 5
    lock_f = open(paths.lock, "a+")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        if age > args.stale_s:
            # Lock held (e.g. supervise waiting out a killed/error
            # backoff) but heartbeat already stale >90s: escalate,
            # never return transient 4 silently on a stale heartbeat.
            return _ledger_blocked(
                paths, args, "heartbeat_stale_lock_held",
                {"heartbeat_age_seconds": round(age, 1),
                 "liveness_reason": (decision or {}).get("reason")})
        print(json.dumps({"result": "duplicate_watchdog"}))
        return 4
    # Spawn detached supervisor; it re-acquires the lock itself, so release.
    fcntl.flock(lock_f, fcntl.LOCK_UN)
    lock_f.close()
    cmd = [sys.executable, os.path.abspath(__file__), "supervise",
           "--role", args.role, "--state-dir", args.state_dir,
           "--sentinel", args.sentinel,
           "--poll-seconds", str(args.poll_seconds),
           "--max-runtime-seconds", str(args.max_runtime_seconds),
           "--ledger-mode", args.ledger_mode,
           "--ledger-heartbeat-s", str(args.ledger_heartbeat_s)]
    if args.ledger_path: cmd += ["--ledger-path", args.ledger_path]
    if args.ledger_module: cmd += ["--ledger-module", args.ledger_module]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    append_jsonl(paths.restart_log, {
        "at": now_iso(), "action": "restart", "role": args.role,
        "reason": "autostart_after_boot" if autostart
        else "heartbeat_stale_or_dead",
        "heartbeat_age_s": round(age, 1),
        "old_pid": hb.get("supervisor_pid"), "old_child_pid": hb.get("child_pid"),
        "new_pid": proc.pid, "epoch": time.time(), "boot_epoch": btime,
        "exit_reason": prior_exit_reason,
        "pending_event_id": pending[0]["event_id"] if pending else None,
        "autostart": bool(autostart)})
    append_event(paths, "restart", {"new_pid": proc.pid,
                                    "heartbeat_age_s": round(age, 1),
                                    "autostart": bool(autostart)},
                 args.event_max_bytes, args.event_keep)
    out = {"result": "autostarted" if autostart else "restarted",
           "new_pid": proc.pid, "heartbeat_age_s": round(age, 1),
           "liveness": decision}
    if pending:
        out.update({"event_id": pending[0]["event_id"],
                    "kind": pending[0].get("kind"),
                    "unacked_wake": len(pending)})
    print(json.dumps(out))
    # Autostart success must not wake the AI; the hook check path
    # keeps exit 10 so the model handles the restart exactly once.
    return 0 if autostart else 10

def events_cmd(args):
    paths = Paths(args.state_dir, args.role)
    if args.mode == "emit":
        ev = append_event(paths, args.kind, json.loads(args.payload_json),
                          args.event_max_bytes, args.event_keep)
        print(json.dumps({"event_id": ev["event_id"], "kind": args.kind}))
        return 0
    if args.mode == "ack":
        if not args.event_id:
            print(json.dumps({"result": "missing_event_id"})); return 2
        try:
            ack_event(paths, args.event_id, args.consumer, args)
        except LedgerBlocked as exc:
            return _ledger_blocked(paths, args, exc.reason, exc.detail)
        print(json.dumps({"result": "acked", "event_id": args.event_id}))
        return 0
    pending = unacked_events(paths)
    if args.mode == "consume":
        try:
            for e in pending:
                ack_event(paths, e["event_id"], args.consumer, args)
        except LedgerBlocked as exc:
            return _ledger_blocked(paths, args, exc.reason, exc.detail)
    print(json.dumps({"result": args.mode, "count": len(pending),
                      "events": pending}))
    return 0

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["supervise", "check", "autostart", "events", "ack", "consume", "emit"])
    ap.add_argument("--role", default="presentation")
    ap.add_argument("--state-dir", default=os.path.expanduser("~/.elementals-sentinel"))
    ap.add_argument("--sentinel", default=os.path.expanduser("~/.elementals-sentinel/sentinel.py"))
    ap.add_argument("--poll-seconds", type=int, default=20)
    ap.add_argument("--max-runtime-seconds", type=int, default=21600)
    ap.add_argument("--heartbeat-s", type=float, default=HEARTBEAT_S)
    ap.add_argument("--stale-s", type=float, default=STALE_S)
    ap.add_argument("--dead-again-s", type=float, default=DEAD_AGAIN_S)
    ap.add_argument("--backoff-s", type=float, default=BACKOFF_S)
    ap.add_argument("--lock-timeout-s", type=float, default=5)
    ap.add_argument("--event-max-bytes", type=int, default=EVENT_MAX_BYTES)
    ap.add_argument("--event-keep", type=int, default=EVENT_KEEP)
    ap.add_argument("--event-id", default=None)
    ap.add_argument("--consumer", default="model")
    ap.add_argument("--kind", default="event")
    ap.add_argument("--payload-json", default="{}")
    ap.add_argument("--ledger-mode", choices=LEDGER_MODES, default="shadow")
    ap.add_argument("--ledger-path", default=None,
                    help="default <state-dir>/liveness/<role>.jsonl")
    ap.add_argument("--ledger-module", default=None,
                    help="path to sentinel_liveness/ledger.py")
    ap.add_argument("--kill-backoff-base-s", type=float,
                    default=KILL_BACKOFF_BASE_S)
    ap.add_argument("--kill-backoff-cap-s", type=float,
                    default=KILL_BACKOFF_CAP_S)
    ap.add_argument("--kill-loop-max", type=int, default=KILL_LOOP_MAX)
    ap.add_argument("--kill-loop-window-s", type=float,
                    default=KILL_LOOP_WINDOW_S)
    ap.add_argument("--kill-healthy-reset-s", type=float,
                    default=KILL_HEALTHY_RESET_S)
    ap.add_argument("--restarts-used", type=int, default=0,
                    help="internal: error_budget restarts already used")
    ap.add_argument("--ledger-heartbeat-s", type=float, default=20,
                    help="ledger heartbeat interval, must be <=30")
    args = ap.parse_args()
    if args.mode == "supervise": return supervise(args)
    if args.mode in ("check", "autostart"): return check(args)
    return events_cmd(args)

if __name__ == "__main__":
    sys.exit(main())
