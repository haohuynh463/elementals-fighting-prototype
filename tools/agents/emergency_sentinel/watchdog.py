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
  * 0 event / 3 timeout: surface as-is (model rearms), no restart.
  * 4 duplicate_sentinel: no restart, exit 4 (lock already held elsewhere).
  * 5 invalid_state (corrupt): NO restart; write BLOCKED_SYSTEM.json with
    the sentinel error trace, exit 5. Corrupt state must be fixed by hand.
  * 5 error_budget (network): trace to restart.jsonl, backoff BACKOFF_S,
    restart once (counts against the single-restart budget); dying again
    within 300s -> BLOCKED_SYSTEM, no further restart.
- Anti-duplicate: flock on watchdog-<role>.lock (non-blocking) for both
  supervise and check-restart paths; canonical sentinel keeps its own lock.
- State dir is shared with sentinel so baseline/seen/max_seq survive a
  restart: a token already handled stays suppressed, a new token pending
  during the restart wakes on the child's first polls (missed=0 by design,
  verified in mock tests).
"""
import argparse, fcntl, hashlib, json, os, subprocess, sys, time, uuid
from datetime import datetime, timezone, timedelta

VN = timezone(timedelta(hours=7))
HEARTBEAT_S = 10
STALE_S = 90          # stale threshold: >90s without heartbeat = dead
DEAD_AGAIN_S = 300    # second death within 5 min of restart -> BLOCKED
BACKOFF_S = 30        # network error_budget backoff before the 1 restart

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

def ack_event(paths, event_id, consumer="model"):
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

def write_blocked(paths, reason, detail):
    atomic_json(paths.blocked, {"result": "BLOCKED_SYSTEM", "role": paths.role,
                                "at": now_iso(), "reason": reason, "detail": detail})

def supervise(args):
    paths = Paths(args.state_dir, args.role)
    os.makedirs(args.state_dir, exist_ok=True)
    lock_f = open(paths.lock, "a+")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(json.dumps({"result": "duplicate_watchdog", "role": args.role, "at": now_iso()}))
        return 4
    restarts_used = 0
    while True:
        # Preflight: corrupt sentinel state must not restart-loop.
        if os.path.exists(paths.sentinel_state) and read_json(paths.sentinel_state) is None:
            write_blocked(paths, "corrupt_state_preflight",
                          {"state_file": paths.sentinel_state})
            print(json.dumps({"result": "BLOCKED_SYSTEM", "reason": "corrupt_state",
                              "role": args.role, "at": now_iso()}))
            return 5
        cmd = [sys.executable, args.sentinel, "--role", args.role,
               "--state-dir", args.state_dir,
               "--poll-seconds", str(args.poll_seconds),
               "--max-runtime-seconds", str(args.max_runtime_seconds)]
        child = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)
        started = time.time()
        while child.poll() is None:
            st = read_json(paths.sentinel_state, {}) or {}
            atomic_json(paths.heartbeat, {
                "role": args.role, "supervisor_pid": os.getpid(),
                "child_pid": child.pid, "started_at": now_iso(started),
                "heartbeat_at": now_iso(), "heartbeat_epoch": time.time(),
                "baseline": st.get("baseline"), "status_title": st.get("status_title"),
                "sentinel_sha256": sha256_file(args.sentinel),
                "restarts_used": restarts_used})
            time.sleep(args.heartbeat_s)
        out = (child.stdout.read() or "").strip()
        log_raw_stdout(paths, out)
        try:
            payload = json.loads(out) if out else {}
        except Exception:
            payload = {"raw": out[:200]}
        rc = child.returncode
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
                "reason": "network_error_budget", "old_pid": child.pid,
                "new_pid": None, "epoch": time.time()})
            continue
        # 0 event, 3 timeout, 4 duplicate, other: surface via event file.
        kind = {0: "event", 3: "timeout"}.get(rc, "child_exit")
        ev = append_event(paths, kind, {"returncode": rc, "payload": payload},
                          args.event_max_bytes, args.event_keep)
        summary = {"result": payload.get("result", kind), "kind": kind,
                   "event_id": ev["event_id"], "returncode": rc,
                   "role": args.role, "at": now_iso()}
        if payload.get("key"): summary["key"] = payload["key"]
        print(json.dumps(summary))
        return rc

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
        return _check_locked(args, paths)
    finally:
        fcntl.flock(lock_f, fcntl.LOCK_UN); lock_f.close()

def _check_locked(args, paths):
    pending = unacked_events(paths, wake_only=True)
    if pending:
        blocked = pending[0].get("kind") == "blocked"
        print(json.dumps({"result": "BLOCKED_SYSTEM" if blocked else "wake",
                          "event_id": pending[0]["event_id"],
                          "kind": pending[0].get("kind"), "unacked_wake": len(pending)}))
        return 5 if blocked else 10
    hb = read_json(paths.heartbeat, {}) or {}
    age = time.time() - hb.get("heartbeat_epoch", 0)
    if hb and age <= args.stale_s and pid_alive(hb.get("supervisor_pid")):
        print(json.dumps({"result": "alive", "age_s": round(age, 1),
                          "child_pid": hb.get("child_pid")}))
        return 0
    # Dead or stale. Corrupt state: never restart.
    if os.path.exists(paths.sentinel_state) and read_json(paths.sentinel_state) is None:
        write_blocked(paths, "corrupt_state_check", {"heartbeat_age_s": round(age, 1)})
        ev = append_event(paths, "blocked", {"reason": "corrupt_state"},
                          args.event_max_bytes, args.event_keep)
        print(json.dumps({"result": "BLOCKED_SYSTEM", "reason": "corrupt_state",
                          "event_id": ev["event_id"]}))
        return 5
    prev = last_restart(paths)
    if prev and pid_alive(prev.get("new_pid")):
        # Restart already in flight/alive: idempotent no-op, not BLOCKED.
        print(json.dumps({"result": "restarting", "new_pid": prev.get("new_pid")}))
        return 10
    if prev and time.time() - prev.get("epoch", 0) < args.dead_again_s:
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
        print(json.dumps({"result": "duplicate_watchdog"}))
        return 4
    # Spawn detached supervisor; it re-acquires the lock itself, so release.
    fcntl.flock(lock_f, fcntl.LOCK_UN)
    lock_f.close()
    cmd = [sys.executable, os.path.abspath(__file__), "supervise",
           "--role", args.role, "--state-dir", args.state_dir,
           "--sentinel", args.sentinel,
           "--poll-seconds", str(args.poll_seconds),
           "--max-runtime-seconds", str(args.max_runtime_seconds)]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    append_jsonl(paths.restart_log, {
        "at": now_iso(), "action": "restart", "role": args.role,
        "reason": "heartbeat_stale_or_dead", "heartbeat_age_s": round(age, 1),
        "old_pid": hb.get("supervisor_pid"), "old_child_pid": hb.get("child_pid"),
        "new_pid": proc.pid, "epoch": time.time()})
    append_event(paths, "restart", {"new_pid": proc.pid,
                                    "heartbeat_age_s": round(age, 1)},
                 args.event_max_bytes, args.event_keep)
    print(json.dumps({"result": "restarted", "new_pid": proc.pid,
                      "heartbeat_age_s": round(age, 1)}))
    return 10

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
        ack_event(paths, args.event_id, args.consumer)
        print(json.dumps({"result": "acked", "event_id": args.event_id}))
        return 0
    pending = unacked_events(paths)
    if args.mode == "consume":
        for e in pending:
            ack_event(paths, e["event_id"], args.consumer)
    print(json.dumps({"result": args.mode, "count": len(pending),
                      "events": pending}))
    return 0

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["supervise", "check", "events", "ack", "consume", "emit"])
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
    args = ap.parse_args()
    if args.mode == "supervise": return supervise(args)
    if args.mode == "check": return check(args)
    return events_cmd(args)

if __name__ == "__main__":
    sys.exit(main())
