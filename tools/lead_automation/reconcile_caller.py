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

CLI (watchdog/cron boundary; stdin/stdout JSON)::

    python3 tools/lead_automation/reconcile_caller.py \
        --ledger /path/to/reconcile-ledger.json < fetched.json

``fetched.json`` is the fetcher dict above plus ``now``.  The CLI
prints ``{"actions": [...], "metrics": {...}}`` for the canonical
executor and persists the ledger for the actions it emitted; use
``--dry-run`` to compute without persisting.  Library callers should
prefer :func:`run_once` with real fetcher/executor callables.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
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
    """Persist state atomically (tmp + replace in the same dir)."""
    payload = {"ledger": sorted(ledger),
               "last_status_seq": last_status_seq}
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = os.path.join(directory, ".reconcile-state.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, sort_keys=True)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def status_seq(status_body):
    if not isinstance(status_body, str):
        return None
    match = _SEQ.search(status_body)
    return int(match.group(1)) if match else None


def build_snapshot(fetched, now, last_status_seq):
    """Turn one fresh fetch into a reconcile snapshot.

    Returns ``(snapshot, seq)``.  A STATUS seq regression (stale
    replay bell / cached STATUS) marks the fetch blocked so the
    controller emits only ``fetch_blocked``; the seq is not advanced.
    """
    if not isinstance(fetched, dict):
        fetched = {"fetch": {"ok": False, "partial": False,
                             "errors": ["fetcher-returned-non-object"]}}
    body = fetched.get("status_body")
    seq = status_seq(body)
    fetch = fetched.get("fetch") or {"ok": True, "partial": False}
    if not isinstance(fetch, dict):
        fetch = {"ok": False, "partial": False,
                 "errors": ["fetch-record-not-object"]}
    else:
        fetch = dict(fetch)
    if (seq is not None and last_status_seq is not None
            and seq < last_status_seq):
        fetch = {"ok": False, "partial": False,
                 "errors": ["stale-status-seq:%s<%s"
                            % (seq, last_status_seq)]}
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
        "assignments": fetched.get("assignments", []),
        "traces": fetched.get("traces")
        if fetched.get("traces") is not None
        else parse_traces(fetched.get("comments", [])),
        "prs": fetched.get("prs", []),
    }
    return snapshot, seq


def run_once(fetcher, executor, ledger_path, clock=None):
    """One production reconcile pass.  Returns the reconcile result
    plus ``executed`` action keys.  Raises CallerError (executing
    nothing) on corrupt persisted state; an executor failure
    persists the actions already executed, then re-raises so the
    next bell retries only the remainder."""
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
    args = parser.parse_args(argv)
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
        state = load_state(args.ledger)
    except CallerError as exc:
        print(json.dumps({"actions": [], "error": str(exc)}))
        return 2
    snapshot, seq = build_snapshot(fetched, now,
                                   state["last_status_seq"])
    result = reconcile(snapshot, state["ledger"])
    if not args.dry_run:
        # CLI boundary: emitted actions are handed to the canonical
        # executor by the watchdog; persist them as emitted so a
        # duplicate bell does not re-emit.  Library callers that
        # execute inline should use run_once() instead.
        save_state(args.ledger, set(result["ledger"]), seq)
    print(json.dumps({"actions": result["actions"],
                      "metrics": result["metrics"],
                      "status_seq": seq}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
