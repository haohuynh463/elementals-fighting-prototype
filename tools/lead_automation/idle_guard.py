#!/usr/bin/env python3
"""Canonical idle-guard for Lead automation (Issue #141).

Blocker from QA NOT_READY 8009254721: the idle-guard lived only in the
Lead-local copy, so an idle worker beside a ready queue could go unnoticed
(or wake/comment redundantly) with no canonical, testable contract.  This
module is that contract.  It is deterministic and read-only:

* It never assigns work and never writes to GitHub.  It only evaluates a
  snapshot (STATUS seq, per-role state, ready queue, active expectations)
  plus its own dedupe state, and returns alert *decisions*.  Acting on an
  alert (ping/assign via ``lead_automation.py assign``) stays Lead's job.
* Alert rule: a queue item is ``ready``, its role is ``idle``/``done`` and
  the role has no active expectation -> exactly one alert per dedupe key
  (``idle-guard:<role>:<work_key|event_id|issue>``).  The dedupe key does
  not contain the STATUS seq, so re-polling a fresher STATUS for the same
  ready work never re-alerts.
* Silence rules: role active (assigned/claimed/working/blocked/
  needs-help), queue empty or not ready, an active expectation exists for
  the role, the alert was already emitted, or the role state is unknown
  (fail-safe: never alert on a state we do not understand).
* Stale STATUS: a snapshot whose ``status_seq`` is below the watermark in
  state is ignored entirely (no alert, watermark never regresses), so a
  lagging fetch cannot manufacture an idle alert for work that a fresher
  STATUS already assigned.

The caller persists the returned state (alerted keys + watermark); the CLI
does that only when ``--state`` is given and ``--dry-run`` is not.  Every
evaluation reports its own ``overhead_ms`` so the guard's cost is a number,
not a guess (see ``benchmark``).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

IDLE_STATES = {"idle", "done"}
ACTIVE_STATES = {"assigned", "claimed", "working", "blocked", "needs-help"}
EXPECTATION_ACTIVE_STATES = {"assigned", "claimed", "working", "blocked",
                             "needs-help"}


def normalize_state(raw) -> str:
    """First token of a STATUS state, e.g. working-idle-guard -> working.

    STATUS role lines carry compound states such as
    ``working-idle-guard-canonicalize``; matching on substrings would read
    that as idle.  Only the leading token is the state.
    """
    text = str(raw or "").strip().lower()
    if text in IDLE_STATES or text in ACTIVE_STATES:
        return text
    for sep in ("-", "_", ":", ";", " "):
        if sep in text:
            text = text.split(sep, 1)[0]
    return text


def dedupe_key(item: dict) -> str:
    role = str(item.get("role", ""))
    ident = (item.get("work_key") or item.get("event_id")
             or item.get("issue") or item.get("id"))
    if ident is None:
        canonical = json.dumps(item, sort_keys=True, ensure_ascii=False)
        ident = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return f"idle-guard:{role}:{ident}"


def _is_ready(item: dict) -> bool:
    if "ready" in item:
        return bool(item["ready"])
    return normalize_state(item.get("state")) == "ready"


def evaluate(snapshot: dict, state: dict | None = None) -> dict:
    """Evaluate one snapshot. Pure: inputs are not mutated.

    snapshot: {status_seq, roles: {role: state}, queue: [item, ...],
               expectations: [{role, state, ...}, ...]}
    state:    {alerted: [dedupe_key, ...], status_seq_watermark: int}
    Returns {alerts, observations, state, overhead_ms, stale}.
    """
    started = time.perf_counter()
    state = json.loads(json.dumps(state or {}))
    alerted = set(state.get("alerted", []))
    watermark = int(state.get("status_seq_watermark", 0))
    status_seq = int(snapshot.get("status_seq", 0))
    roles = snapshot.get("roles") or {}
    queue = snapshot.get("queue") or []
    expectations = snapshot.get("expectations") or []

    alerts: list[dict] = []
    observations: list[dict] = []

    if status_seq < watermark:
        observations.append({
            "result": "stale_status_seq",
            "status_seq": status_seq,
            "status_seq_watermark": watermark,
        })
        return _result(alerts, observations, alerted, watermark,
                       started, stale=True)

    active_expectation_roles = {
        str(exp.get("role", ""))
        for exp in expectations
        if normalize_state(exp.get("state", "working"))
        in EXPECTATION_ACTIVE_STATES
    }

    # Deterministic order regardless of caller/queue ordering.
    items = sorted(queue, key=lambda it: (str(it.get("role", "")),
                                          dedupe_key(it)))
    for item in items:
        role = str(item.get("role", ""))
        key = dedupe_key(item)
        obs = {"role": role, "dedupe_key": key, "status_seq": status_seq}
        if not _is_ready(item):
            obs["result"] = "queue_not_ready"
            observations.append(obs)
            continue
        role_state = normalize_state(roles.get(role))
        obs["role_state"] = role_state or None
        if role_state in ACTIVE_STATES:
            obs["result"] = "role_active"
        elif role_state not in IDLE_STATES:
            obs["result"] = "unknown_role_state"
        elif role in active_expectation_roles:
            obs["result"] = "expectation_active"
        elif key in alerted:
            obs["result"] = "already_alerted"
        else:
            alerted.add(key)
            alert = {
                "kind": "idle_guard_alert",
                "role": role,
                "role_state": role_state,
                "dedupe_key": key,
                "status_seq": status_seq,
                "work_key": item.get("work_key"),
                "event_id": item.get("event_id"),
                "issue": item.get("issue"),
                "recommended_action":
                    "lead_verify_github_then_assign_or_ping_via_lead_automation",
            }
            alerts.append(alert)
            obs["result"] = "alert"
        observations.append(obs)

    if not items:
        observations.append({"result": "queue_empty",
                             "status_seq": status_seq})

    return _result(alerts, observations, alerted,
                   max(watermark, status_seq), started, stale=False)


def _result(alerts, observations, alerted, watermark, started, stale):
    return {
        "alerts": alerts,
        "observations": observations,
        "state": {
            "alerted": sorted(alerted),
            "status_seq_watermark": watermark,
        },
        "stale": stale,
        "overhead_ms": round((time.perf_counter() - started) * 1000, 3),
    }


def benchmark(items: int = 100, rounds: int = 200) -> dict:
    """Median evaluate() overhead on a synthetic ready+idle snapshot."""
    snapshot = {
        "status_seq": 1,
        "roles": {f"role-{i}": "idle" for i in range(items)},
        "queue": [{"role": f"role-{i}", "work_key": f"work:{i}",
                   "ready": True} for i in range(items)],
        "expectations": [],
    }
    samples = []
    for _ in range(rounds):
        samples.append(evaluate(snapshot, {})["overhead_ms"])
    samples.sort()
    return {"items": items, "rounds": rounds,
            "median_overhead_ms": samples[len(samples) // 2],
            "max_overhead_ms": samples[-1]}


def dry_run_replay() -> dict:
    """Replay the contract cases; writes nothing, alerts are decisions."""
    ready_idle = {
        "status_seq": 626,
        "roles": {"platform": "idle", "qa": "working-verdict"},
        "queue": [
            {"role": "platform", "work_key": "platform:idle-guard:v1",
             "issue": 141, "ready": True},
            {"role": "qa", "work_key": "qa:verdict:v1", "ready": True},
        ],
        "expectations": [],
    }
    first = evaluate(ready_idle, {})
    second = evaluate({**ready_idle, "status_seq": 627}, first["state"])
    stale = evaluate({**ready_idle, "status_seq": 620}, second["state"])
    return {
        "first_alerts": first["alerts"],
        "second_alerts": second["alerts"],
        "stale_alerts": stale["alerts"],
        "stale": stale["stale"],
        "benchmark": benchmark(),
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--snapshot", help="JSON snapshot file (default: stdin)")
    p.add_argument("--state", help="JSON state file to read/persist")
    p.add_argument("--dry-run", action="store_true",
                   help="replay contract fixture, or evaluate without "
                        "persisting state")
    p.add_argument("--benchmark", action="store_true",
                   help="print median evaluate() overhead and exit")
    args = p.parse_args()

    if args.benchmark:
        print(json.dumps(benchmark(), ensure_ascii=False, indent=2))
        return 0
    if args.dry_run and not args.snapshot:
        print(json.dumps(dry_run_replay(), ensure_ascii=False, indent=2))
        return 0

    raw = (Path(args.snapshot).read_text(encoding="utf-8")
           if args.snapshot else sys.stdin.read())
    snapshot = json.loads(raw)
    state = {}
    if args.state and Path(args.state).exists():
        state = json.loads(Path(args.state).read_text(encoding="utf-8"))
    result = evaluate(snapshot, state)
    if args.state and not args.dry_run:
        Path(args.state).write_text(
            json.dumps(result["state"], ensure_ascii=False, indent=2,
                       sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
