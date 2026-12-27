#!/usr/bin/env python3
"""Production caller for the reconcile loop (Issue #259).

Event ``platform-wire-reconcile-caller-main8d9bd27-20261227-0800``:
wire :mod:`reconcile_loop` to real state.  A bell (webhook, Sentinel,
hook 60s, cron) only triggers one pass here; it carries no decision.

Each pass:

1. ``fetcher()`` re-reads fresh GitHub state through the caller's
   confirmed channel (Composio MCP in the Lead runtime): STATUS #15
   body, Issue #259 comments, the expectation registry
   (assignments) and PR/CI records.  It returns them as one dict;
   a failed/partial fetch is reported in ``fetch`` and fails closed
   in the controller -- the caller never invents state.
2. The caller guards STATUS sequence regression: a STATUS ``seq``
   lower than the last persisted seq is a stale replay, so the pass
   is marked fetch-blocked and no assign/ping/complete/takeover is
   executed from it.
3. ``reconcile(snapshot, ledger)`` computes idempotent actions.
   Clock-skew/future trace timestamps are ignored by the controller
   (``MAX_CLOCK_SKEW_S``), never treated as a fresh heartbeat.
4. ``executor(action)`` executes each new action through the
   canonical comment/bell path (agent_bell helper in production).
   The ledger is persisted atomically *after* each successful
   execution, so a crash mid-pass re-emits only the actions that
   were not executed yet -- never a duplicate of an executed one,
   and never a lost action marked done before it ran.

State file (JSON, caller-owned, atomic tmp+replace)::

    {"ledger": ["<action key>", ...], "last_status_seq": 1733}

A corrupt state file fails closed: no fetch decision, no execution.

Concurrency contract (canary defect 8116052133, UNBLOCK 8116135239):
``run_once`` serializes the whole pass -- fetch, reconcile, execute
and save -- behind an inter-process ``flock`` on
``<ledger>.lock``; state/ledger are (re)read inside the lock, so a
waiting pass observes the winner's ledger and executes nothing
twice.  Lock acquisition failure/timeout fails closed with
``CallerError`` and zero executions.  State saves use a unique
tmp file per process/thread plus fsync + atomic replace, so
concurrent saves never crash on a shared tmp path or leave a
half-written state file.  Residual: a crash after ``executor``
posts but before the ledger save can still re-emit that action on
the next pass; the canonical executor's marker dedupe is the
second line of defence there.

CLI (watchdog/cron boundary; stdin/stdout JSON)::

    python3 tools/lead_automation/reconcile_caller.py \
        --ledger /path/to/reconcile-ledger.json < fetched.json

``fetched.json`` is the fetcher dict above plus ``now``.  The CLI is
emit-only: it prints ``{"actions": [...], "metrics": {...}}`` and
persists only the monotonic ``last_status_seq`` -- never the emitted
action keys, because no executor has run yet at that boundary.  A
crash after the CLI prints therefore re-emits the same actions on
the next pass instead of losing them.  After executing, the watchdog
records each key with ``--confirm-executed <key>`` (repeatable);
only confirmed keys enter the ledger.  ``--dry-run`` persists
nothing at all.  Library callers should prefer :func:`run_once`
with real fetcher/executor callables (execute-then-persist inline).
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from reconcile_loop import parse_status_lines, parse_traces, reconcile

_UPDATED = re.compile(r"^updated:\s*(\S+)\s*$", re.M)
_SEQ = re.compile(r"agent-status:[^\n]*\bseq=(\d+)")


class CallerError(RuntimeError):
    """Corrupt caller state; fail closed, execute nothing."""


def load_state(path):
    """Load persisted ledger + last STATUS seq; missing = fresh."""
    if not os.path.exists(path):
        return {"ledger": set(), "last_status_seq": None}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError) as exc:
        raise CallerError("reconcile state unreadable/corrupt: %s" % exc)
    if not isinstance(raw, dict):
        raise CallerError("reconcile state is not an object: %r" % (raw,))
    ledger = raw.get("ledger", [])
    if not isinstance(ledger, list) or not all(
            isinstance(k, str) for k in ledger):
        raise CallerError("reconcile ledger must be a list of strings")
    seq = raw.get("last_status_seq")
    if seq is not None and (isinstance(seq, bool)
                            or not isinstance(seq, int) or seq < 0):
        raise CallerError("last_status_seq invalid: %r" % (seq,))
    return {"ledger": set(ledger), "last_status_seq": seq}


def save_state(path, ledger, last_status_seq):
    """Persist state atomically (tmp + replace in the same dir).

    ``last_status_seq`` is monotonic: it is never lowered or cleared
    relative to the already-persisted value, whatever the caller
    passes, so one bad fetch cannot erase the stale-replay guard.
    """
    ledger = set(ledger)
    if os.path.exists(path):
        try:
            existing_state = load_state(path)
        except CallerError:
            existing_state = None
        if existing_state is not None:
            # Ledger is monotonic too: a concurrent save must never
            # drop keys another pass already confirmed.
            ledger |= existing_state["ledger"]
            existing = existing_state["last_status_seq"]
            if existing is not None and (last_status_seq is None
                                         or last_status_seq < existing):
                last_status_seq = existing
    payload = {"ledger": sorted(ledger),
               "last_status_seq": last_status_seq}
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    # Unique tmp per process/thread: concurrent saves must not
    # share one tmp path (canary crash FileNotFoundError on
    # os.replace of ".reconcile-state.tmp", 8116052133).
    fd, tmp = tempfile.mkstemp(
        dir=directory,
        prefix=".reconcile-state-%d-%d-" % (
            os.getpid(), threading.get_ident()),
        suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def status_seq(status_body):
    if not isinstance(status_body, str):
        return None
    match = _SEQ.search(status_body)
    return int(match.group(1)) if match else None


def build_snapshot(fetched, now, last_status_seq):
    """Turn one fresh fetch into a reconcile snapshot.

    Returns ``(snapshot, seq)``.  Fail-closed validation (QA FAIL
    PR #279 exact-head ``c034c95``; residual QA PASS/postmerge
    8110465962/8110608467): ``status_body`` must be a string
    carrying ``agent-status seq=``; ``comments``/``assignments``/
    ``prs`` must be present lists (``None`` or absent is *not*
    "empty/ok"), ``traces`` when present must be a list (``None``
    blocks; absent derives from ``comments``), and the ``fetch``
    record must be present (absent is *not* ok), and every comment
    record must be an object with a string ``body`` (int/dict/
    list/None body is malformed state, QA FAIL PR #281 F2 -- it
    must fail closed here, not slip through ``ok`` and crash or
    silently vanish in trace parsing).  A fetch failure,
    a non-object fetcher result, a missing/unparseable seq, or a
    seq regression marks the pass fetch-blocked.  On any blocked pass the returned seq is the
    previously persisted ``last_status_seq`` unchanged -- a bad fetch
    never lowers, clears, or advances the stale-replay guard, so a
    later stale replay is still blocked instead of completing.
    """
    errors = []
    if not isinstance(fetched, dict):
        errors.append("fetcher-returned-non-object")
        fetched = {}
    body = fetched.get("status_body")
    seq = status_seq(body)
    if not isinstance(body, str):
        errors.append("status-body-not-string")
    elif seq is None:
        errors.append("status-seq-missing")
    for field in ("comments", "assignments", "prs"):
        if field not in fetched:
            errors.append("%s-missing" % field)
        elif fetched[field] is None:
            errors.append("%s-none" % field)
        elif not isinstance(fetched[field], list):
            errors.append("%s-not-list" % field)
    if isinstance(fetched.get("comments"), list):
        for comment in fetched["comments"]:
            if not isinstance(comment, dict):
                errors.append("comment-record-not-object:%s"
                              % type(comment).__name__)
                break
            if not isinstance(comment.get("body"), str):
                errors.append("comment-body-not-string:%s"
                              % type(comment.get("body")).__name__)
                break
    if "traces" in fetched:
        if fetched["traces"] is None:
            errors.append("traces-none")
        elif not isinstance(fetched["traces"], list):
            errors.append("traces-not-list")
    if "fetch" not in fetched or fetched["fetch"] is None:
        errors.append("fetch-missing")
        fetch = {"ok": False, "partial": False}
    else:
        fetch = fetched["fetch"]
    if not isinstance(fetch, dict):
        errors.append("fetch-record-not-object")
        fetch = {"ok": False, "partial": False}
    else:
        fetch = dict(fetch)
    if (seq is not None and last_status_seq is not None
            and seq < last_status_seq):
        errors.append("stale-status-seq:%s<%s" % (seq, last_status_seq))
    fetch_ok = fetch.get("ok") is True and not fetch.get(
        "partial", False)
    if errors or not fetch_ok:
        if errors:
            fetch = {"ok": False, "partial": False,
                     "errors": errors + [e for e in (
                         fetch.get("errors") if isinstance(
                             fetch.get("errors"), list) else [])
                         if isinstance(e, str)]}
        # Blocked pass: keep the persisted seq exactly as it was.
        seq = last_status_seq
    updated = None
    if isinstance(body, str):
        match = _UPDATED.search(body)
        updated = match.group(1) if match else None
    snapshot = {
        "now": now,
        "fetch": fetch,
        "status_updated_at": fetched.get("status_updated_at", updated),
        "status_roles": parse_status_lines(body),
        "assignments": fetched.get("assignments")
        if isinstance(fetched.get("assignments"), list) else [],
        "traces": fetched["traces"]
        if isinstance(fetched.get("traces"), list)
        else parse_traces(fetched.get("comments"))
        if "traces" not in fetched else [],
        "prs": fetched.get("prs")
        if isinstance(fetched.get("prs"), list) else [],
    }
    return snapshot, seq


@contextlib.contextmanager
def _pass_lock(ledger_path, timeout_s=30.0):
    """Inter-process flock serializing one whole reconcile pass.

    Fail closed: lock open/acquire failure or timeout raises
    CallerError before any fetch/execute, so a contended or
    broken lock can never produce a duplicate post.
    """
    directory = os.path.dirname(os.path.abspath(ledger_path))
    os.makedirs(directory, exist_ok=True)
    lock_path = os.path.abspath(ledger_path) + ".lock"
    try:
        fh = open(lock_path, "a+", encoding="utf-8")
    except OSError as exc:
        raise CallerError("reconcile lock unopenable: %s" % exc)
    deadline = time.monotonic() + max(0.0, float(timeout_s))
    try:
        while True:
            try:
                fcntl.flock(fh.fileno(),
                            fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise CallerError(
                        "reconcile lock timeout after %.3fs; "
                        "fail closed, executed=0" % timeout_s)
                time.sleep(0.005)
            except OSError as exc:
                raise CallerError(
                    "reconcile lock failed: %s; fail closed, "
                    "executed=0" % exc)
        yield
    finally:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        fh.close()


def run_once(fetcher, executor, ledger_path, clock=None,
             lock_timeout_s=30.0):
    """One production reconcile pass.  Returns the reconcile result
    plus ``executed`` action keys.  Raises CallerError (executing
    nothing) on corrupt persisted state or lock failure/timeout;
    an executor failure persists the actions already executed,
    then re-raises so the next bell retries only the remainder.
    The whole pass runs under the inter-process pass lock and
    state/ledger are read inside it, so concurrent bells
    (Sentinel + hook + cron) serialize instead of double-posting.
    """
    with _pass_lock(ledger_path, lock_timeout_s):
        return _run_once_locked(fetcher, executor, ledger_path,
                                clock)


def _run_once_locked(fetcher, executor, ledger_path, clock=None):
    clock = clock or (lambda: datetime.now(timezone.utc))
    state = load_state(ledger_path)
    started = time.monotonic()
    fetched = fetcher()
    now = clock()
    now_iso = now.isoformat() if isinstance(now, datetime) else str(now)
    snapshot, seq = build_snapshot(fetched, now_iso,
                                   state["last_status_seq"])
    snapshot["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    result = reconcile(snapshot, state["ledger"])
    executed = []
    ledger = set(state["ledger"])
    try:
        for action in result["actions"]:
            executor(action)
            executed.append(action["key"])
            ledger.add(action["key"])
            # Persist after each execution: crash-safe idempotency.
            save_state(ledger_path, ledger, seq)
    except Exception:
        save_state(ledger_path, ledger, seq)
        raise
    save_state(ledger_path, ledger, seq)
    result["executed"] = executed
    result["status_seq"] = seq
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", required=True,
                        help="path to the persisted ledger/state JSON")
    parser.add_argument("--dry-run", action="store_true",
                        help="compute actions without persisting state")
    parser.add_argument("--confirm-executed", action="append",
                        default=[], metavar="KEY",
                        help="record an action key as executed "
                             "(repeatable); only confirmed keys "
                             "enter the ledger")
    args = parser.parse_args(argv)
    if args.confirm_executed:
        try:
            with _pass_lock(args.ledger):
                state = load_state(args.ledger)
                ledger = (set(state["ledger"])
                          | set(args.confirm_executed))
                save_state(args.ledger, ledger,
                           state["last_status_seq"])
        except CallerError as exc:
            print(json.dumps({"actions": [], "error": str(exc)}))
            return 2
        print(json.dumps({"confirmed": sorted(args.confirm_executed),
                          "status_seq": state["last_status_seq"]},
                         sort_keys=True))
        return 0
    try:
        fetched = json.load(sys.stdin)
    except ValueError as exc:
        print(json.dumps({"actions": [], "error": "bad input json: %s"
                          % exc}))
        return 2
    if not isinstance(fetched, dict):
        print(json.dumps({"actions": [],
                          "error": "input must be a JSON object"}))
        return 2
    now = fetched.pop("now", None) or datetime.now(
        timezone.utc).isoformat()
    try:
        with _pass_lock(args.ledger):
            state = load_state(args.ledger)
            snapshot, seq = build_snapshot(
                fetched, now, state["last_status_seq"])
            result = reconcile(snapshot, state["ledger"])
            if not args.dry_run:
                # Emit-only: emitted keys must NOT enter the
                # ledger before an executor runs (crash re-emits);
                # persist only monotonic seq + existing ledger.
                save_state(args.ledger, set(state["ledger"]), seq)
    except CallerError as exc:
        print(json.dumps({"actions": [], "error": str(exc)}))
        return 2
    print(json.dumps({"actions": result["actions"],
                      "metrics": result["metrics"],
                      "emit_only": True,
                      "status_seq": seq}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
