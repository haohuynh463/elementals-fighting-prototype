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
import re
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
    # Longest prefix first so needs-help-... stays needs-help and
    # working-idle-guard stays working (never idle).
    for known in sorted(IDLE_STATES | ACTIVE_STATES, key=len, reverse=True):
        if text.startswith(known + "-") or text.startswith(known + "_"):
            return known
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


# --- Deployed-hook adapter (Issue #141, Lead work order 8014165873) ---
# The Lead hook deployed copy calls:
#   idle_guard.py --status-file F --queue F --expectations F --state F
#                 [--dry-run]
# and expects stdout to be one JSON object {source, alerts, status_seq},
# exit 10 iff there is an alert, exit 0 otherwise.  This adapter keeps
# that contract while delegating the ready+idle decision to evaluate()
# above, and adds the deployed safety rules canonical dedupe alone did
# not have: alert only after two consecutive polls with the same
# ready-set, re-alert after 15 minutes if still ready+idle (a missed
# wake must not lose the alert forever), and fail-safe silence (exit 0,
# no alert, no state write) on unknown/malformed STATUS/queue/
# expectations/state or a stale STATUS seq.

ROLE_LABELS = {
    "Dev-Gameplay": "gameplay",
    "Dev-Presentation": "presentation",
    "Dev-Platform": "platform",
    "QA": "qa",
    "Character/Content": "content",
}
_ROLE_ALIASES = {
    "gameplay": "gameplay", "dev-gameplay": "gameplay",
    "presentation": "presentation", "dev-presentation": "presentation",
    "platform": "platform", "dev-platform": "platform",
    "qa": "qa",
    "content": "content", "character/content": "content",
    "character-content": "content", "dev-content": "content",
}
REALERT_SECONDS = 15 * 60
_TERMINAL_EXPECTATION_STATES = {
    "done", "completed", "complete", "cleared", "closed", "cancelled",
    "canceled", "terminal", "idle",
}


def normalize_role(raw) -> str:
    text = str(raw or "").strip().lower()
    return _ROLE_ALIASES.get(text, text)


def parse_status_body(body) -> dict:
    """STATUS #15 body -> {status_seq, roles}. Raises ValueError if the
    body does not parse as STATUS (no agent-status seq, or no role line
    carrying a state). Missing individual roles stay absent, which
    evaluate() reads as unknown state -> silence for that role."""
    if not isinstance(body, str) or not body.strip():
        raise ValueError("empty STATUS body")
    match = re.search(r"agent-status:\s*seq=(\d+)", body)
    if not match:
        raise ValueError("STATUS body has no agent-status seq")
    roles = {}
    for label, role in ROLE_LABELS.items():
        line = re.search(r"^" + re.escape(label) + r":\s*(.*)$",
                         body, flags=re.MULTILINE)
        if not line:
            continue
        state = re.search(r"state:([^\s;]+)", line.group(1))
        if state:
            roles[role] = state.group(1)
    if not roles:
        raise ValueError("STATUS body has no role state lines")
    return {"status_seq": int(match.group(1)), "roles": roles}


def _unwrap_list(raw, keys, what):
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        for key in keys:
            if key in raw:
                if not isinstance(raw[key], list):
                    raise ValueError(f"{what}.{key} is not a list")
                return raw[key]
        # Mapping form: {event_id|role: item, ...}
        values = list(raw.values())
        if values and all(isinstance(v, dict) for v in values):
            return values
        if not raw:
            return []
    raise ValueError(f"malformed {what}")


def normalize_queue(raw) -> list:
    """Next-queue JSON -> canonical queue items. An item is ready only
    when its status is exactly "ready" (a present non-ready status wins
    over a stray ready flag); without a status, a truthy ready flag is
    honoured. Malformed items raise: the adapter fails safe silent."""
    items = []
    for item in _unwrap_list(raw, ("queue", "items", "next_queue",
                                   "next-queue", "data"), "queue"):
        if not isinstance(item, dict):
            raise ValueError("queue item is not an object")
        role = normalize_role(item.get("role") or item.get("owner")
                              or item.get("assignee") or item.get("label"))
        if not role:
            raise ValueError("queue item has no role")
        status = item.get("status", item.get("state"))
        if status is not None:
            ready = str(status).strip().lower() == "ready"
        else:
            ready = bool(item.get("ready"))
        items.append({
            "role": role, "ready": ready,
            "work_key": item.get("work_key"),
            "event_id": item.get("event_id"),
            "issue": item.get("issue"),
            "id": item.get("id"),
        })
    return items


def normalize_expectations(raw) -> list:
    """Expectations registry JSON -> canonical expectations. Presence in
    the registry means armed: an expectation without a state, or with
    an unrecognised state, is treated as active (blocks the alert,
    fail-safe); only an explicitly terminal state stops blocking."""
    expectations = []
    for exp in _unwrap_list(raw, ("expectations", "items", "data"),
                            "expectations"):
        if not isinstance(exp, dict):
            raise ValueError("expectation is not an object")
        role = normalize_role(exp.get("role") or exp.get("owner")
                              or exp.get("label"))
        if not role:
            raise ValueError("expectation has no role")
        raw_state = exp.get("state", exp.get("status"))
        state = normalize_state(raw_state) if raw_state else ""
        if state in _TERMINAL_EXPECTATION_STATES:
            state = "done"
        elif state not in EXPECTATION_ACTIVE_STATES:
            state = "working"
        expectations.append({"role": role, "state": state,
                             "event_id": exp.get("event_id")})
    return expectations


def build_snapshot(status_body, queue_raw, expectations_raw) -> dict:
    parsed = parse_status_body(status_body)
    return {
        "status_seq": parsed["status_seq"],
        "roles": parsed["roles"],
        "queue": normalize_queue(queue_raw),
        "expectations": normalize_expectations(expectations_raw),
    }


def evaluate_adapter(snapshot: dict, state: dict | None = None,
                     now: float | None = None) -> dict:
    """One deployed-hook poll. Pure: inputs are not mutated.

    Returns {source, alerts, status_seq, state, observations, stale}.
    The caller persists state (unless --dry-run). Canonical permanent
    dedupe is bypassed for candidate detection (alerted=[]) because
    the adapter owns throttling: two consecutive polls with the same
    ready-set before the first alert, then re-alert every 15 minutes
    while the same work stays ready+idle."""
    now = time.time() if now is None else float(now)
    state = json.loads(json.dumps(state or {}))
    if not isinstance(state, dict):
        raise ValueError("adapter state is not an object")
    adapter = state.get("adapter") or {}
    if not isinstance(adapter, dict):
        raise ValueError("adapter state.adapter is not an object")
    watermark = int(state.get("status_seq_watermark", 0))
    status_seq = int(snapshot.get("status_seq", 0))

    result = evaluate(snapshot, {"alerted": [],
                                 "status_seq_watermark": watermark})
    if result["stale"]:
        # Stale STATUS proves nothing: silence, state untouched.
        return {"source": "idle_guard", "alerts": [],
                "status_seq": status_seq, "state": state,
                "observations": result["observations"], "stale": True}

    candidates = result["alerts"]
    ready_set = sorted(a["dedupe_key"] for a in candidates)
    pending_set = adapter.get("pending_ready_set") or []
    pending_count = int(adapter.get("pending_count", 0))
    if ready_set and ready_set == pending_set:
        pending_count += 1
    elif ready_set:
        pending_count = 1
    else:
        pending_count = 0
    last_alert_at = dict(adapter.get("last_alert_at") or {})

    alerts = []
    if pending_count >= 2:
        for alert in candidates:
            last = last_alert_at.get(alert["dedupe_key"])
            if last is None or now - float(last) >= REALERT_SECONDS:
                alerts.append(alert)
                last_alert_at[alert["dedupe_key"]] = now

    new_state = {
        **state,
        "alerted": sorted(set(state.get("alerted", []))
                          | {a["dedupe_key"] for a in alerts}),
        "status_seq_watermark": max(watermark, status_seq),
        "adapter": {
            "pending_ready_set": ready_set,
            "pending_count": pending_count,
            "last_alert_at": last_alert_at,
            "last_poll_at": now,
        },
    }
    return {"source": "idle_guard", "alerts": alerts,
            "status_seq": status_seq, "state": new_state,
            "observations": result["observations"], "stale": False}


def _read_json_file(path, what):
    if path is None:
        return []
    return json.loads(Path(path).read_text(encoding="utf-8"))


def run_adapter(status_file, queue_file=None, expectations_file=None,
                state_file=None, dry_run=False, now=None):
    """Deployed-hook entry point. Returns (payload, exit_code) where
    payload is exactly {source, alerts, status_seq}. Any malformed
    input fails safe: silence, exit 0, state file untouched."""
    status_seq = 0
    try:
        body = Path(status_file).read_text(encoding="utf-8")
        seq_match = re.search(r"agent-status:\s*seq=(\d+)", body)
        if seq_match:
            status_seq = int(seq_match.group(1))
        snapshot = build_snapshot(
            body,
            _read_json_file(queue_file, "queue"),
            _read_json_file(expectations_file, "expectations"))
        status_seq = snapshot["status_seq"]
        state = {}
        if state_file and Path(state_file).exists():
            state = json.loads(Path(state_file).read_text(encoding="utf-8"))
            if not isinstance(state, dict):
                raise ValueError("state file is not a JSON object")
        result = evaluate_adapter(snapshot, state, now=now)
    except Exception:
        return ({"source": "idle_guard", "alerts": [],
                 "status_seq": status_seq}, 0)
    if state_file and not dry_run and not result["stale"]:
        Path(state_file).write_text(
            json.dumps(result["state"], ensure_ascii=False, indent=2,
                       sort_keys=True) + "\n", encoding="utf-8")
    payload = {"source": "idle_guard", "alerts": result["alerts"],
               "status_seq": result["status_seq"]}
    return payload, (10 if result["alerts"] else 0)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--snapshot", help="JSON snapshot file (default: stdin)")
    p.add_argument("--state", help="JSON state file to read/persist")
    p.add_argument("--dry-run", action="store_true",
                   help="replay contract fixture, or evaluate without "
                        "persisting state")
    p.add_argument("--benchmark", action="store_true",
                   help="print median evaluate() overhead and exit")
    p.add_argument("--status-file",
                   help="deployed-hook adapter: STATUS #15 body file; "
                        "with --queue/--expectations/--state, prints "
                        "{source,alerts,status_seq}, exit 10 on alert")
    p.add_argument("--queue", help="adapter: next-queue JSON file")
    p.add_argument("--expectations",
                   help="adapter: expectations registry JSON file")
    p.add_argument("--now", type=float,
                   help="adapter: epoch seconds override (replay/tests)")
    args = p.parse_args()

    if args.status_file:
        payload, code = run_adapter(
            args.status_file, queue_file=args.queue,
            expectations_file=args.expectations, state_file=args.state,
            dry_run=args.dry_run, now=args.now)
        print(json.dumps(payload, ensure_ascii=False))
        return code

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
