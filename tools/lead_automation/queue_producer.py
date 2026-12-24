#!/usr/bin/env python3
"""Deterministic next-queue producer for the idle-guard (Issue #141).

The deployed idle-guard adapter can only alert when Lead's hook feeds it
a real queue file.  This producer builds that file mechanically from
three already-approved sources, and from nothing else:

* STATUS #15 body -- role states, ``status_seq`` and any role line that
  is explicitly ``state:ready`` with a ``work_key``;
* the expectations registry -- an armed (non-terminal) expectation for
  a role, work-key or event suppresses the item (work already owned);
* an approved queue embedded as JSON in a Markdown document
  (``docs/ROADMAP.md``) between ``idle-guard-queue`` markers, or a JSON
  file with the same item shape.  Prose is never parsed into ready
  work: no explicit approved item, no queue entry.

An item is emitted only when it is explicitly ready, has a role and a
work-key, carries no unresolved ``blocked_by``/gate, and is not gated
work (trial-unknown / pilot / breaker) without an explicit
``gate_cleared: true``.  Malformed input fails safe: the CLI prints an
empty queue, exits 0 and never overwrites the previous queue file, so
a bad poll cannot manufacture an idle alert or destroy the last good
queue.  Output ordering is deterministic (priority, role, work-key).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

try:  # package import (tests/CI) and direct script import (deployed hook)
    from tools.lead_automation.idle_guard import (
        normalize_expectations, normalize_role, normalize_state,
        parse_status_body)
except ImportError:  # pragma: no cover - exercised by deployed copy
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from idle_guard import (  # type: ignore
        normalize_expectations, normalize_role, normalize_state,
        parse_status_body)

QUEUE_MARKER_RE = re.compile(
    r"<!--\s*idle-guard-queue:start\s*-->\s*```json\s*(.*?)\s*```\s*"
    r"<!--\s*idle-guard-queue:end\s*-->", re.DOTALL)
GATED_MARKERS = ("trial-unknown", "trial_unknown", "pilot", "breaker")
ACTIVE_ROLE_STATES = {"assigned", "claimed", "working", "blocked",
                      "needs-help"}


def parse_approved_queue(raw) -> list:
    """Approved-queue JSON value or Markdown text -> raw item list."""
    if isinstance(raw, str):
        match = QUEUE_MARKER_RE.search(raw)
        if not match:
            return []
        raw = json.loads(match.group(1))
    if isinstance(raw, dict):
        for key in ("queue", "items", "next_queue", "next-queue", "data"):
            if key in raw:
                raw = raw[key]
                break
        else:
            raise ValueError("approved queue object has no queue list")
    if not isinstance(raw, list):
        raise ValueError("approved queue is not a list")
    return raw


def _status_ready_items(status_body: str) -> list:
    """Role lines explicitly state:ready + work_key -> queue items."""
    items = []
    labels = {"Dev-Gameplay": "gameplay",
              "Dev-Presentation": "presentation",
              "Dev-Platform": "platform", "QA": "qa",
              "Character/Content": "content"}
    for label, role in labels.items():
        line = re.search(r"^" + re.escape(label) + r":\s*(.*)$",
                         status_body, flags=re.MULTILINE)
        if not line:
            continue
        text = line.group(1)
        state = re.search(r"state:([^\s;]+)", text)
        work_key = re.search(r"work_key:([A-Za-z0-9._:/-]+)", text)
        if not state or normalize_state(state.group(1)) != "ready" \
                or not work_key:
            continue
        event = re.search(r"event_id:([A-Za-z0-9._-]+)", text)
        issue = re.search(r"(?:assigned|ready):#(\d+)", text)
        items.append({
            "role": role, "status": "ready",
            "work_key": work_key.group(1),
            "event_id": event.group(1) if event else None,
            "issue": int(issue.group(1)) if issue else None,
            "source": "status",
        })
    return items


def _gate_reason(item: dict) -> str | None:
    blocked_by = item.get("blocked_by") or []
    if blocked_by:
        return "blocked_by_unresolved"
    gate = item.get("gate") or item.get("gated_by")
    if gate and not item.get("gate_cleared"):
        return "gate_unresolved"
    if item.get("gate_cleared"):
        return None
    haystack = " ".join(str(item.get(k) or "") for k in
                        ("work_key", "event_id", "title", "kind")).lower()
    if any(marker in haystack for marker in GATED_MARKERS):
        return "gated_work_not_cleared"
    return None


def produce_queue(status_body, expectations_raw, approved_raw) -> dict:
    """Build the next-queue payload. Pure and deterministic."""
    parsed = parse_status_body(status_body)
    roles = {role: normalize_state(state)
             for role, state in parsed["roles"].items()}
    expectations = normalize_expectations(expectations_raw)
    active_roles = {e["role"] for e in expectations
                    if e["state"] != "done"}
    active_events = {e["event_id"] for e in expectations
                     if e["state"] != "done" and e.get("event_id")}

    candidates = []
    for item in parse_approved_queue(approved_raw):
        if not isinstance(item, dict):
            raise ValueError("approved queue item is not an object")
        candidates.append({**item, "source": item.get("source")
                           or "approved-queue"})
    candidates.extend(_status_ready_items(status_body))

    queue, observations, seen = [], [], set()
    for item in candidates:
        role = normalize_role(item.get("role") or item.get("owner")
                              or item.get("assignee")
                              or item.get("label"))
        work_key = item.get("work_key")
        obs = {"role": role or None, "work_key": work_key}
        status = str(item.get("status", item.get("state")) or "").lower()
        if not role or not work_key:
            obs["result"] = "missing_role_or_work_key"
        elif work_key in seen:
            obs["result"] = "duplicate_work_key"
        elif status != "ready":
            obs["result"] = "not_ready"
        elif _gate_reason(item):
            obs["result"] = _gate_reason(item)
        elif roles.get(role) in ACTIVE_ROLE_STATES:
            obs["result"] = "role_active"
        elif role in active_roles or item.get("event_id") in active_events:
            obs["result"] = "expectation_active"
        else:
            seen.add(work_key)
            queue.append({
                "role": role, "status": "ready", "work_key": work_key,
                "event_id": item.get("event_id"),
                "issue": item.get("issue"),
                "priority": item.get("priority", 100),
                "target_files": item.get("target_files") or [],
                "source": item.get("source"),
            })
            obs["result"] = "ready"
        observations.append(obs)

    queue.sort(key=lambda it: (it["priority"], it["role"],
                               it["work_key"]))
    observations.sort(key=lambda o: (str(o.get("role")),
                                     str(o.get("work_key"))))
    return {"version": 1, "status_seq": parsed["status_seq"],
            "queue": queue, "observations": observations}


def _read(path):
    return Path(path).read_text(encoding="utf-8") if path else ""


def _read_json(path):
    return json.loads(_read(path)) if path else []


def run_producer(status_file, expectations_file=None,
                 approved_queue_file=None, out_file=None,
                 dry_run=False):
    """CLI entry point. Returns (payload, exit_code).

    Malformed input: empty queue, exit 0, previous out file untouched.
    """
    try:
        approved_text = _read(approved_queue_file)
        approved = approved_text
        if approved_text.strip().startswith(("{", "[")):
            approved = json.loads(approved_text)
        payload = produce_queue(_read(status_file),
                                _read_json(expectations_file), approved)
    except Exception as exc:  # fail safe silent, keep last good queue
        return ({"version": 1, "status_seq": 0, "queue": [],
                 "observations": [{"result": "malformed_input",
                                   "error": type(exc).__name__}]}, 0)
    if out_file and not dry_run:
        tmp = Path(str(out_file) + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2,
                                  sort_keys=True) + "\n",
                       encoding="utf-8")
        tmp.replace(out_file)
    return payload, 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--status-file", required=True,
                   help="STATUS #15 body file")
    p.add_argument("--expectations",
                   help="expectations registry JSON file")
    p.add_argument("--approved-queue",
                   help="approved queue JSON, or Markdown (ROADMAP) "
                        "with an idle-guard-queue JSON block")
    p.add_argument("--out", help="next-queue JSON file to write")
    p.add_argument("--dry-run", action="store_true",
                   help="print the queue, write nothing")
    args = p.parse_args()
    payload, code = run_producer(
        args.status_file, expectations_file=args.expectations,
        approved_queue_file=args.approved_queue, out_file=args.out,
        dry_run=args.dry_run)
    print(json.dumps(payload, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
