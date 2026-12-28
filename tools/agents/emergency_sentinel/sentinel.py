#!/usr/bin/env python3
"""Emergency sentinel: block in a plain program, wake the model only on event.

One long agent turn runs this via exec. Polling costs 0 model tokens: stdout
stays empty until exit, and exit prints exactly one small JSON line.
Worker roles watch their own token in the agent-status Atom title
(l/g/p/t/q/c/f); lead watches every agent-events-<role> Atom head.
Exit codes: 0 event, 3 max-runtime no event, 4 duplicate sentinel, 5 errors.

Anti-flap: the Atom feed can replay an older title (seq regression, e.g.
s1637 p=X -> s1635 p=0 -> s1637 p=X), which used to re-wake the model for
one assignment. Guards, persisted in the state file so they survive
restart/rearm:
1. Stale replay: a snapshot whose seq is below the highest seq already
   processed is ignored (never prunes seen, resets baseline, or emits),
   unless it is a legitimate seq reset: a never-emitted nonzero token
   persisting for two consecutive polls at the regressed seq is accepted
   as a reset (max_seq re-based) and wakes, so a reset is never blocked
   forever by the old max_seq.
2. Same-event replay: a transition back to a key already emitted at a
   seq >= the current seq is replay and is suppressed silently. The same
   token re-issued with an advancing seq (after zero or another token)
   is a new assignment and wakes immediately, even inside HISTORY_S;
   token identity is (role, token, seq), not token alone. An explicit
   rearm marker (sentinel-<role>.rearm containing the key, or
   --rearm-key) also forces the next sighting of that key to wake;
   the marker is consumed on any wake/sighting of that key, so a
   later replay cannot force a second wake. A title missing this
   role's token is a no-op sighting, never an empty-token event, and
   does not advance max_seq (it carries no token information, so a
   later valid token at a lower seq is not stale).
   Emitted-token history (recent_events: key -> {at, seq}) is durable
   in the state file across restart and retained HISTORY_S seconds /
   HISTORY_MAX entries, longer than the measured 13-18 minute Atom
   flap. It is never pruned by a token transition: pruning it after
   600s made a replayed old token look never-emitted, so the stale
   seq-regression guard mistook it for a legitimate seq reset and
   re-woke (observed p=27741 s2034 -> p=27740 s2030 -> p=27741
   s2035). A regressed-seq sighting of a key still in history is
   replay (metric suppressed_replay), never a reset candidate; only
   a key absent from history can confirm a seq reset. Lead keys
   carry no seq, so lead suppression uses the same HISTORY_S window;
   a wall-clock jump backwards never extends suppression.
3. Corrupt state fails closed exit 5 and writes sentinel-<role>.error.json
   trace; the supervisor must surface BLOCKED, not restart-loop silently.
"""
import argparse, fcntl, hashlib, json, os, re, subprocess, sys, time
import urllib.error, urllib.request
from datetime import datetime, timezone, timedelta

VN = timezone(timedelta(hours=7))
BASE = "https://github.com/haohuynh463/elementals-fighting-prototype/commits"
ROLE_TOKEN = {"lead": "l", "gameplay": "g", "presentation": "p",
              "platform": "t", "qa": "q", "content": "c", "flex": "f"}
WORKERS = ["gameplay", "presentation", "platform", "qa", "content", "flex"]
HISTORY_S = 3600  # emitted-token history retention (seconds); > flap span
HISTORY_MAX = 64  # emitted-token history size cap (newest entries kept)

HOOK_NAME = {r: f"elementals-{r}-signal" for r in WORKERS}
def allowed_atom_urls(role):
    """Exact anti-card Atom allowlist for a role (zero other routes)."""
    if role == "lead":
        return {f"{BASE}/agent-events-{w}.atom" for w in WORKERS}
    if role not in ROLE_TOKEN:
        raise ValueError(f"unknown role {role!r}")
    return {f"{BASE}/agent-status.atom", f"{BASE}/agent-events-{role}.atom"}
def is_allowed_atom_url(role, url):
    # Exact match only: query/userinfo/subdomain/redirect mutations deny.
    return isinstance(url, str) and url in allowed_atom_urls(role)

def now_iso():
    return datetime.now(VN).isoformat(timespec="seconds")

def parse_status_title(title):
    seq = re.search(r"\bs(\d+)\b", title or "")
    tokens = dict(re.findall(r"\b([lgptqcf])=([^\s]+)", title or ""))
    return (int(seq.group(1)) if seq else None), tokens

def atom_head(body):
    ids = re.findall(r"<id>([^<]+)</id>", body or "")
    titles = re.findall(r"<title>([^<]*)</title>", body or "")
    return (ids[1] if len(ids) > 1 else ""), (titles[1].strip() if len(titles) > 1 else "")

class InvalidState(ValueError):
    pass

def _validate_state(data):
    """Fail closed on wrong-type persisted state instead of busy-spinning."""
    if not isinstance(data, dict):
        raise InvalidState("state is not an object")
    seen = data.get("seen", [])
    if not isinstance(seen, list) or len(seen) > 4096 \
            or not all(isinstance(k, str) for k in seen):
        raise InvalidState("seen must be list[str] (<=4096)")
    etags = data.get("etags", {})
    if not isinstance(etags, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in etags.items()):
        raise InvalidState("etags must be dict[str, str]")
    baseline = data.get("baseline")
    if baseline is not None and not isinstance(baseline, str):
        raise InvalidState("baseline must be str or null")
    metrics = data.get("metrics", {})
    if not isinstance(metrics, dict) or not all(
            isinstance(k, str) and (
                (isinstance(v, int) and not isinstance(v, bool) and v >= 0)
                or (k == "last_event_at" and isinstance(v, str)))
            for k, v in metrics.items()):
        raise InvalidState("metrics values must be non-negative int")
    heads = data.get("heads", {})
    if not isinstance(heads, dict) or not all(
            isinstance(k, str) and isinstance(v, list) and len(v) == 2
            and all(isinstance(x, str) for x in v)
            for k, v in heads.items()):
        raise InvalidState("heads must be dict[str, [str, str]]")
    if not isinstance(data.get("status_title", ""), str):
        raise InvalidState("status_title must be str")
    max_seq = data.get("max_seq")
    if max_seq is not None and (not isinstance(max_seq, int)
                                or isinstance(max_seq, bool) or max_seq < 0):
        raise InvalidState("max_seq must be non-negative int or null")
    recent = data.get("recent_events", {})
    def _recent_ok(v):
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return v >= 0  # legacy {key: epoch}
        return (isinstance(v, dict)
                and isinstance(v.get("at"), (int, float))
                and not isinstance(v.get("at"), bool) and v.get("at") >= 0
                and (v.get("seq") is None
                     or (isinstance(v.get("seq"), int)
                         and not isinstance(v.get("seq"), bool)
                         and v.get("seq") >= 0)))
    if not isinstance(recent, dict) or len(recent) > 4096 or not all(
            isinstance(k, str) and _recent_ok(v) for k, v in recent.items()):
        raise InvalidState("recent_events must be dict[str, {at, seq}] (<=4096)")
    pending = data.get("pending_reset")
    if pending is not None and not (
            isinstance(pending, dict) and isinstance(pending.get("key"), str)
            and isinstance(pending.get("seq"), int)
            and not isinstance(pending.get("seq"), bool)
            and pending.get("seq") >= 0
            and isinstance(pending.get("count"), int)
            and not isinstance(pending.get("count"), bool)
            and pending.get("count") >= 1):
        raise InvalidState("pending_reset must be {key, seq, count} or null")

class State:
    def __init__(self, path):
        self.path = path
        self.data = {"seen": [], "etags": {}, "baseline": None, "metrics": {}}
        if os.path.exists(path):
            with open(path) as f:
                loaded = json.load(f)
            _validate_state(loaded)
            self.data.update(loaded)
    def save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.data, f)
        os.replace(tmp, self.path)
    def seen(self, key):
        return key in self.data["seen"]
    def mark(self, key):
        self.data["seen"] = (self.data["seen"] + [key])[-HISTORY_MAX:]
    def prune_role(self, role, keep=None):
        # A token leaving its value ends that generation: drop the role's
        # seen entries so a later re-issue of the same token wakes again.
        prefix = role + "|"
        self.data["seen"] = [k for k in self.data["seen"]
                             if not k.startswith(prefix) or k == keep]

def fetch(url, etag):
    req = urllib.request.Request(url, headers={
        "User-Agent": "elementals-emergency-sentinel/1.0",
        **({"If-None-Match": etag} if etag else {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode("utf-8", "replace"), r.headers.get("ETag")
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return 304, "", etag
        raise

def snapshot(role, state, fetcher=fetch):
    """Return (relevant_key, detail) or (None, detail) for current heads."""
    if role == "lead":
        parts, detail = [], {}
        for w in WORKERS:
            url = f"{BASE}/agent-events-{w}.atom"
            code, body, etag = fetcher(url, state.data["etags"].get(url))
            if etag:
                state.data["etags"][url] = etag
            if code == 200:
                head, title = atom_head(body)
                state.data.setdefault("heads", {})[w] = [head, title]
            head, title = state.data.get("heads", {}).get(w, ["", ""])
            parts.append(f"{w}:{head}")
            detail[w] = title
        return "lead|" + "|".join(parts), detail
    url = f"{BASE}/agent-status.atom"
    code, body, etag = fetcher(url, state.data["etags"].get(url))
    if etag:
        state.data["etags"][url] = etag
    if code == 200:
        _, title = atom_head(body)
        # Store the fetched title as-is; run() decides stale replay vs
        # legitimate seq reset from max_seq. Blocking regressed titles
        # here would make a real reset undetectable.
        state.data["status_title"] = title
    title = state.data.get("status_title", "")
    seq, tokens = parse_status_title(title)
    token = tokens.get(ROLE_TOKEN[role], "")
    if token == "":
        # Missing/empty token in the title is not an event and must not
        # prune seen or reset baseline: report the current baseline key
        # (or zero before any baseline) so the poll is a no-op sighting.
        key = state.data.get("baseline") or f"{role}|0"
        return key, {"seq": seq, "token": "", "title": title,
                     "missing_token": True}
    return f"{role}|{token}", {"seq": seq, "token": token, "title": title}

def _prune_history(state, wall):
    """Bound emitted-token history by age (HISTORY_S) and count.

    Entries from the future (wall clock jumped backwards) are kept:
    dropping them would re-open the replay they suppress, and the
    age check in _is_replay already refuses to extend suppression
    on negative age for lead. Returns the pruned dict.
    """
    now = wall()
    items = []
    for k, v in state.data.get("recent_events", {}).items():
        at = v.get("at") if isinstance(v, dict) else v
        if now - at < HISTORY_S:
            items.append((at, k, v if isinstance(v, dict)
                          else {"at": at, "seq": None}))
    items.sort(key=lambda x: x[0])
    state.data["recent_events"] = {k: v for _at, k, v in items[-HISTORY_MAX:]}
    return state.data["recent_events"]

def _in_history(state, key, wall):
    return key in _prune_history(state, wall)

def _is_replay(state, key, seq, wall):
    """True if key was already emitted and this sighting is not newer."""
    v = _prune_history(state, wall).get(key)
    if v is None:
        return False
    if seq is not None:
        emit_seq = v.get("seq") if isinstance(v, dict) else None
        # Advancing seq = token re-issued = new assignment, never suppress.
        return emit_seq is not None and seq <= emit_seq
    at = v.get("at") if isinstance(v, dict) else v
    age = wall() - at
    # Lead (no seq): suppress inside the history window; clock skew
    # backwards (age < 0) must not extend suppression, so it wakes.
    return 0 <= age < HISTORY_S

def _reset_confirmed(state, key, seq):
    """Two consecutive polls of a new token at regressed seq = seq reset."""
    pending = state.data.get("pending_reset")
    if pending and pending.get("key") == key and pending.get("seq") == seq:
        state.data["pending_reset"] = None
        state.data["max_seq"] = seq  # re-base; event branch emits the wake
        m = state.data.setdefault("metrics", {})
        m["seq_resets"] = m.get("seq_resets", 0) + 1
        return True
    state.data["pending_reset"] = {"key": key, "seq": seq, "count": 1}
    return False

def _rearm_armed(state_dir, role, key):
    try:
        with open(os.path.join(state_dir, f"sentinel-{role}.rearm")) as f:
            return f.read().strip() == key
    except Exception:
        return False

def _consume_rearm(state_dir, role, key):
    """Explicit rearm marker forces one wake for key; consumed on use."""
    path = os.path.join(state_dir, f"sentinel-{role}.rearm")
    try:
        with open(path) as f:
            armed = f.read().strip()
    except Exception:
        return False
    if armed != key:
        return False
    try:
        os.remove(path)
    except Exception:
        pass
    return True

def run(role, state_dir, poll_s=20, max_runtime_s=1500, fetcher=fetch,
        sleep=time.sleep, clock=time.monotonic, wall=time.time):
    os.makedirs(state_dir, exist_ok=True)
    lock_f = open(os.path.join(state_dir, f"sentinel-{role}.lock"), "a+")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return 4, {"result": "duplicate_sentinel", "role": role, "at": now_iso()}
    try:
        state = State(os.path.join(state_dir, f"sentinel-{role}.json"))
    except Exception as e:  # wrong-type/corrupt state: fail closed, no spin
        trace = {"result": "invalid_state", "role": role,
                 "error": f"invalid state: {e!r}"[:200], "at": now_iso(),
                 "action": "surface BLOCKED_SYSTEM; do not restart-loop; "
                           "hook fallback rescues; fix or remove state file"}
        try:
            with open(os.path.join(state_dir,
                                   f"sentinel-{role}.error.json"), "w") as f:
                json.dump(trace, f)
        except Exception:
            pass
        return 5, {"result": "error_budget", "error_kind": "invalid_state",
                   "role": role, "errors": 8, "error": trace["error"],
                   "trace_file": f"sentinel-{role}.error.json",
                   "polls": 0, "at": trace["at"]}
    started, polls, errors, backoff = clock(), 0, 0, poll_s
    baseline = state.data.get("baseline")
    while True:
        try:
            key, detail = snapshot(role, state, fetcher)
            polls += 1
            seq = detail.get("seq") if isinstance(detail, dict) else None
            missing = bool(detail.get("missing_token")) \
                if isinstance(detail, dict) else False
            if missing:
                # Missing/empty role token: true no-op. The snapshot key
                # is only the remembered baseline, not a sighting, so it
                # must never wake, consume a rearm marker, prune seen, or
                # confirm a pending seq reset. It must not advance
                # max_seq either: the title carries no token information,
                # so a later valid token at a lower seq (Atom flap/replay
                # ordering) is not stale and wakes on first sighting
                # instead of needing the two-poll seq-reset path. The
                # poll still breaks a pending reset's two-consecutive-
                # polls chain.
                state.data["pending_reset"] = None
                state.save()
            elif baseline is not None and key == baseline \
                    and key.rsplit("|", 1)[-1] not in ("", "0") \
                    and _rearm_armed(state_dir, role, key):
                # Explicit rearm of the current baseline key: next
                # sighting wakes once (marker consumed in event branch).
                baseline = f"{role}|__rearm__"
            max_seq = state.data.get("max_seq")
            if seq is not None and max_seq is not None and seq >= max_seq:
                state.data["pending_reset"] = None
            if missing:
                pass  # handled above: no transition of any kind
            elif seq is not None and max_seq is not None and seq < max_seq \
                    and not _rearm_armed(state_dir, role, key) and not (
                    key != baseline and key.rsplit("|", 1)[-1] not in ("", "0")
                    and not _in_history(state, key, wall)
                    and _reset_confirmed(state, key, seq)):
                # Stale Atom replay (seq regressed): ignore entirely so it
                # cannot prune seen / reset baseline / re-emit an event.
                # A never-emitted nonzero token persisting two polls at a
                # regressed seq is a legitimate reset instead (handled by
                # _reset_confirmed re-basing max_seq, then falling through
                # to the event branch below on the confirming poll).
                pending = state.data.get("pending_reset")
                if not (pending and pending.get("key") == key
                        and pending.get("seq") == seq):
                    # Any intervening stale poll (seen/recent/zero/
                    # baseline/other candidate) breaks the two
                    # consecutive polls a seq reset requires.
                    state.data["pending_reset"] = None
                m = state.data.setdefault("metrics", {})
                m["suppressed_stale"] = m.get("suppressed_stale", 0) + 1
                if _in_history(state, key, wall):
                    # Regressed sighting of an already-emitted token:
                    # Atom flap replay, counted separately so duplicate
                    # wake reduction is measurable before/after.
                    m["suppressed_replay"] = \
                        m.get("suppressed_replay", 0) + 1
                state.save()
            elif baseline is None:
                if seq is not None:
                    state.data["max_seq"] = seq
                baseline = key
                state.data["baseline"] = key
                state.mark(key)
                state.save()
            elif key != baseline and key.rsplit("|", 1)[-1] == "0":
                if seq is not None:
                    state.data["max_seq"] = max(seq, state.data.get("max_seq") or seq)
                # Token left its value (zeroed); not our event, and the
                # seen entry goes too so a re-issued token wakes again.
                state.prune_role(role)
                baseline = key
                state.data["baseline"] = key
                state.save()
            elif key != baseline and _is_replay(state, key, seq, wall) \
                    and not _consume_rearm(state_dir, role, key):
                # Same event replayed (seq not advancing past its emit
                # seq; lead: inside HISTORY_S): follow silently, never
                # exit. Same token with advancing seq is a re-assign and
                # wakes below; an explicit rearm marker also wakes.
                # History/seen are kept: this sighting must not erase
                # the evidence that suppresses the next flap replay.
                if seq is not None:
                    state.data["max_seq"] = max(seq, state.data.get("max_seq") or seq)
                state.mark(key)
                baseline = key
                state.data["baseline"] = key
                m = state.data.setdefault("metrics", {})
                m["suppressed_duplicates"] = m.get("suppressed_duplicates", 0) + 1
                m["suppressed_replay"] = m.get("suppressed_replay", 0) + 1
                state.save()
            elif key != baseline:
                _consume_rearm(state_dir, role, key)
                if seq is not None:
                    state.data["max_seq"] = max(seq, state.data.get("max_seq") or seq)
                # Transition to a different value is a new generation,
                # even if this token was seen before an intermediate
                # zero/other value (or in a legacy state file), as long
                # as its seq advances past the emit seq in history
                # (_is_replay above). History itself is only pruned by
                # age/count, never by transitions, so a later flap
                # replay of an older token stays recognisable.
                state.mark(key)
                state.data["baseline"] = key
                recent = _prune_history(state, wall)
                recent[key] = {"at": wall(), "seq": seq}
                state.data["recent_events"] = dict(
                    list(recent.items())[-HISTORY_MAX:])
                state.data["pending_reset"] = None
                m = state.data.get("metrics", {})
                m.update({"polls": polls, "last_event_at": now_iso()})
                state.data["metrics"] = m
                state.save()
                return 0, {"result": "event", "role": role, "key": key,
                           "detail": detail, "polls": polls,
                           "waited_s": round(clock() - started, 1), "at": now_iso()}
            else:
                if seq is not None:
                    state.data["max_seq"] = max(seq, state.data.get("max_seq") or seq)
                state.save()
            # Only a fully processed poll resets the error budget; a
            # failure after snapshot must keep counting toward exit 5.
            errors = 0
            backoff = poll_s
        except Exception as e:  # network/429: backoff, never spin, never fake event
            errors += 1
            if errors >= 8:
                return 5, {"result": "error_budget", "role": role, "errors": errors,
                           "error": repr(e)[:200], "polls": polls, "at": now_iso()}
            sleep(min(backoff, 300))
            backoff = min(backoff * 2, 300)
            continue
        if clock() - started >= max_runtime_s:
            return 3, {"result": "no_event_timeout", "role": role, "polls": polls,
                       "waited_s": round(clock() - started, 1), "at": now_iso()}
        sleep(poll_s)


# --- Self-supervision (Issue #315, Flex kill-9/restart-gap root cause) ---
# Evidence 2026-12-29: Flex child lived ~181s, exited -9 (11th consecutive),
# supervisor PID also changed every restart, and the restart gap was
# 718-720s (cycle ~901s). sentinel.py was a child poller only: a killed
# child (rc<0) was surfaced by the external watchdog and the supervisor
# exited, so restart waited for the next external check plus dead-again
# (300s) and ledger backoff instead of a bounded in-process restart.
# supervise_self closes that gap inside the canonical sentinel: it owns
# the child lifecycle, restarts abnormal exits with bounded backoff,
# writes a supervisor heartbeat + restart trace with measured gap, and
# fails closed (exit 5 + BLOCKED trace) on a crash loop instead of
# silently looping or silently staying dead. It does not replace the
# hook/cron fallback: if the whole VM/process group dies, the external
# check remains the rescuer; --detach (start_new_session) only escapes
# an exec process-group kill.
SUPERVISOR_BACKOFF_BASE_S = 5
SUPERVISOR_BACKOFF_CAP_S = 60
SUPERVISOR_CRASH_LOOP_MAX = 5      # abnormal exits inside the window
SUPERVISOR_CRASH_LOOP_WINDOW_S = 600
SUPERVISOR_HEALTHY_RESET_S = 300   # healthy run resets backoff/window
SUPERVISOR_HEARTBEAT_STALE_S = 90

def _atomic_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)

def _append_jsonl(path, obj):
    with open(path, "a") as f:
        f.write(json.dumps(obj) + "\n")
        f.flush()
        os.fsync(f.fileno())

def supervisor_paths(state_dir, role):
    return {
        "lock": os.path.join(state_dir, f"sentinel-{role}.supervisor.lock"),
        "heartbeat": os.path.join(state_dir, f"sentinel-{role}.supervisor.json"),
        "trace": os.path.join(state_dir, f"sentinel-{role}.restart.jsonl"),
        "error": os.path.join(state_dir, f"sentinel-{role}.error.json"),
    }

def assess_supervisor_heartbeat(state_dir, role, now=None,
                                stale_s=SUPERVISOR_HEARTBEAT_STALE_S):
    """Read-only supervisor liveness for hook/check callers.

    Returns {state: live|stale|missing|corrupt, heartbeat_age_s, ...}.
    A stale heartbeat is an explicit restart/escalate signal, never a
    silent healthy result.
    """
    now = time.time() if now is None else now
    path = supervisor_paths(state_dir, role)["heartbeat"]
    try:
        with open(path) as f:
            hb = json.load(f)
    except FileNotFoundError:
        return {"state": "missing", "role": role, "heartbeat_age_s": None}
    except Exception as e:
        return {"state": "corrupt", "role": role,
                "heartbeat_age_s": None, "error": repr(e)[:200]}
    epoch = hb.get("heartbeat_epoch") if isinstance(hb, dict) else None
    if not isinstance(epoch, (int, float)) or isinstance(epoch, bool):
        return {"state": "corrupt", "role": role, "heartbeat_age_s": None,
                "error": "heartbeat_epoch missing/not numeric"}
    age = now - epoch
    return {"state": "live" if age <= stale_s else "stale", "role": role,
            "heartbeat_age_s": round(age, 1),
            "supervisor_pid": hb.get("supervisor_pid"),
            "child_pid": hb.get("child_pid"),
            "restart_count": hb.get("restart_count")}

def supervise_self(role, state_dir, child_cmd=None, poll_s=20,
                   max_runtime_s=1500,
                   backoff_base_s=SUPERVISOR_BACKOFF_BASE_S,
                   backoff_cap_s=SUPERVISOR_BACKOFF_CAP_S,
                   crash_loop_max=SUPERVISOR_CRASH_LOOP_MAX,
                   crash_loop_window_s=SUPERVISOR_CRASH_LOOP_WINDOW_S,
                   healthy_reset_s=SUPERVISOR_HEALTHY_RESET_S,
                   heartbeat_s=1.0, sleep=time.sleep, clock=time.monotonic,
                   wall=time.time):
    """Own the sentinel child lifecycle with bounded restart.

    Exit: 0 event (child payload surfaced), 4 duplicate supervisor,
    5 crash-loop/invalid-state fail-closed with BLOCKED trace.
    Abnormal child exit (killed rc<0, error_budget, other) restarts
    after min(cap, base * 2**n) backoff; a healthy run >=
    healthy_reset_s resets the ladder. Restart gap (exit -> respawn)
    is measured and traced, so the gap is bounded by backoff + spawn,
    not by an external check cadence.
    """
    os.makedirs(state_dir, exist_ok=True)
    paths = supervisor_paths(state_dir, role)
    lock_f = open(paths["lock"], "a+")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock_f.close()
        return 4, {"result": "duplicate_supervisor", "role": role,
                   "at": now_iso()}
    if child_cmd is None:
        child_cmd = [sys.executable, os.path.abspath(__file__),
                     "--role", role, "--state-dir", state_dir,
                     "--poll-seconds", str(poll_s),
                     "--max-runtime-seconds", str(max_runtime_s)]
    restart_count = 0
    abnormal = []  # wall epochs of abnormal exits inside the window
    last_exit_wall = None
    try:
        while True:
            child = subprocess.Popen(child_cmd, stdout=subprocess.PIPE,
                                     text=True, start_new_session=True)
            started_wall, started_mono = wall(), clock()
            gap = None if last_exit_wall is None else round(
                started_wall - last_exit_wall, 3)
            _append_jsonl(paths["trace"], {
                "at": now_iso(), "action": "started" if restart_count == 0
                else "restarted", "role": role,
                "supervisor_pid": os.getpid(), "child_pid": child.pid,
                "restart_count": restart_count, "gap_seconds": gap})
            while child.poll() is None:
                _atomic_json(paths["heartbeat"], {
                    "role": role, "supervisor_pid": os.getpid(),
                    "child_pid": child.pid, "started_at": now_iso(),
                    "heartbeat_at": now_iso(), "heartbeat_epoch": wall(),
                    "restart_count": restart_count})
                sleep(heartbeat_s)
            out = (child.stdout.read() or "").strip() if child.stdout else ""
            try:
                payload = json.loads(out) if out else {}
            except Exception:
                payload = {"raw": out[:200]}
            rc = child.returncode
            ran_s = clock() - started_mono
            last_exit_wall = wall()
            _append_jsonl(paths["trace"], {
                "at": now_iso(), "action": "exited", "role": role,
                "supervisor_pid": os.getpid(), "child_pid": child.pid,
                "exit_code": rc, "ran_seconds": round(ran_s, 3),
                "restart_count": restart_count})
            if rc == 0:
                return 0, dict(payload, result=payload.get("result", "event"),
                               role=role, restart_count=restart_count)
            if rc == 4:
                return 4, {"result": "duplicate_sentinel", "role": role,
                           "restart_count": restart_count, "at": now_iso()}
            if rc == 5 and payload.get("error_kind") == "invalid_state":
                trace = {"result": "BLOCKED_SYSTEM",
                         "reason": "invalid_state", "role": role,
                         "payload": payload, "at": now_iso(),
                         "action": "surface BLOCKED; do not restart-loop"}
                _atomic_json(paths["error"], trace)
                _append_jsonl(paths["trace"], dict(
                    trace, action="blocked", exit_code=rc))
                return 5, trace
            # rc3 clean max-runtime timeout restarts with 0 backoff and
            # is not a crash; everything else abnormal pays backoff.
            if rc == 3 and payload.get("result") == "no_event_timeout":
                restart_count += 1
                continue
            if ran_s >= healthy_reset_s:
                abnormal = []
            abnormal = [t for t in abnormal
                        if last_exit_wall - t < crash_loop_window_s]
            abnormal.append(last_exit_wall)
            if len(abnormal) >= crash_loop_max:
                trace = {"result": "BLOCKED_SYSTEM",
                         "reason": "crash_loop", "role": role,
                         "abnormal_exits": len(abnormal),
                         "window_s": crash_loop_window_s,
                         "last_exit_code": rc, "at": now_iso(),
                         "action": "surface BLOCKED; hook/cron fallback "
                                   "rescues; fix root cause, no silent loop"}
                _atomic_json(paths["error"], trace)
                _append_jsonl(paths["trace"], dict(
                    trace, action="blocked", exit_code=rc))
                return 5, trace
            backoff = min(backoff_cap_s,
                          backoff_base_s * (2 ** (len(abnormal) - 1)))
            _append_jsonl(paths["trace"], {
                "at": now_iso(), "action": "backoff", "role": role,
                "exit_code": rc, "backoff_seconds": backoff,
                "abnormal_exits": len(abnormal)})
            sleep(backoff)
            restart_count += 1
    finally:
        try:
            fcntl.flock(lock_f, fcntl.LOCK_UN)
        except Exception:
            pass
        lock_f.close()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", required=True, choices=sorted(ROLE_TOKEN))
    ap.add_argument("--state-dir", default=os.path.join(
        os.path.expanduser("~"), ".elementals-sentinel"))
    ap.add_argument("--poll-seconds", type=int, default=20)
    ap.add_argument("--max-runtime-seconds", type=int, default=1500)
    ap.add_argument("--rearm-key", default=None,
                    help="write explicit rearm marker for key and exit")
    ap.add_argument("--supervise-self", action="store_true",
                    help="own child lifecycle: bounded restart/backoff, "
                         "heartbeat+trace, crash-loop fail-closed")
    ap.add_argument("--detach", action="store_true",
                    help="with --supervise-self: spawn detached "
                         "(start_new_session) supervisor and exit")
    a = ap.parse_args()
    if a.rearm_key:
        os.makedirs(a.state_dir, exist_ok=True)
        with open(os.path.join(a.state_dir,
                               f"sentinel-{a.role}.rearm"), "w") as f:
            f.write(a.rearm_key)
        print(json.dumps({"result": "rearmed", "role": a.role,
                          "key": a.rearm_key, "at": now_iso()}))
        return 0
    if not (15 <= a.poll_seconds <= 30):
        ap.error("--poll-seconds must be 15..30")
    if a.supervise_self and a.detach and \
            os.environ.get("SENTINEL_SUPERVISOR_DETACHED") != "1":
        env = dict(os.environ, SENTINEL_SUPERVISOR_DETACHED="1")
        proc = subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), "--role", a.role,
             "--state-dir", a.state_dir, "--poll-seconds",
             str(a.poll_seconds), "--max-runtime-seconds",
             str(a.max_runtime_seconds), "--supervise-self"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, env=env)
        print(json.dumps({"result": "supervisor_detached", "role": a.role,
                          "supervisor_pid": proc.pid, "at": now_iso()}))
        return 0
    if a.supervise_self:
        code, payload = supervise_self(a.role, a.state_dir,
                                       poll_s=a.poll_seconds,
                                       max_runtime_s=a.max_runtime_seconds)
        print(json.dumps(payload, ensure_ascii=False))
        return code
    code, payload = run(a.role, a.state_dir, a.poll_seconds, a.max_runtime_seconds)
    print(json.dumps(payload, ensure_ascii=False))
    return code

if __name__ == "__main__":
    sys.exit(main())
