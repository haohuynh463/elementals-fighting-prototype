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

Ready classification is delegated to
``approved_queue.surface_ready_work`` (merged in PR #206): every
candidate lands in exactly one bucket (ready / gated / stale / held /
unclassified), so an empty queue always carries its reasons plus
``idle_roles_without_ready`` in the additive ``surface`` object,
instead of an idle/done role sitting forgotten while independent
approved work exists (2026-12-25 idle-queue incident).  The producer
wraps the surface with the inputs only it owns -- STATUS role states
(a ``state:ready`` line counts as idle for its own item), expectation
suppression, terminal same-work suppression, ``target_files`` already
claimed by active approved items, and machine-readable evidence
(explicit ``--evidence`` file, or an item's own
merged/QA-verdict/SHA fields passed through, never invented).  The
next-queue contract is unchanged (``version`` / ``status_seq`` /
``queue`` / ``observations`` with the same queue-item shape and legacy
observation results); ``surface`` is additive and its
``overhead_ms`` is dropped so output stays deterministic.  An item is
emitted only from the surface ``ready`` bucket: explicitly
approved/queued/pending/ready (or blocked with every blocker
satisfied by evidence), for an idle/done role, with no unresolved
``blocked_by``/gate, no gated work (trial-unknown / pilot / breaker)
without clearance, and no ``target_files`` overlap with work already
claimed.  An approved item whose ``event_id`` or
``work_key`` matches the same role's STATUS line while that line is in
a terminal state (done/idle/completed/closed) is suppressed as
``already_terminal_same_work``: the expectation registry drops the
item once DONE completes it, so without this check finished work is
re-emitted as ready and re-alerted (2026-12-24 09:32 incident).  A
ready item with a different event/work-key for a terminal role is new
work and is still emitted.  Malformed input fails safe: the CLI prints an
empty queue, exits 0 and never overwrites the previous queue file, so
a bad poll cannot manufacture an idle alert or destroy the last good
queue.  Output ordering is deterministic (priority, role, work-key).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

try:  # package import (tests/CI) and direct script import (deployed hook)
    from tools.lead_automation.approved_queue import surface_ready_work
    from tools.lead_automation.idle_guard import (
        normalize_expectations, normalize_role, normalize_state,
        parse_status_body)
except ImportError:  # pragma: no cover - exercised by deployed copy
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from approved_queue import surface_ready_work  # type: ignore
    from idle_guard import (  # type: ignore
        normalize_expectations, normalize_role, normalize_state,
        parse_status_body)

QUEUE_MARKER_RE = re.compile(
    r"<!--\s*idle-guard-queue:start\s*-->\s*```json\s*(.*?)\s*```\s*"
    r"<!--\s*idle-guard-queue:end\s*-->", re.DOTALL)
ACTIVE_ROLE_STATES = {"assigned", "claimed", "working", "blocked",
                      "needs-help"}
ACTIVE_ITEM_STATUSES = {"assigned", "claimed", "working"}
SURFACEABLE_STATUSES = {"approved", "pending", "queued", "ready",
                        "blocked"}
EVIDENCE_FIELDS = ("merged", "qa_verdict", "merge_sha", "main_sha",
                   "merged_sha", "sha")
TERMINAL_ROLE_STATES = {"done", "idle", "completed", "closed"}
ROLE_LABELS = {"Dev-Gameplay": "gameplay",
               "Dev-Presentation": "presentation",
               "Dev-Platform": "platform", "QA": "qa",
               "Character/Content": "content"}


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
    for label, role in ROLE_LABELS.items():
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


def _status_role_work(status_body: str) -> dict:
    """Role -> {state, event_id, work_key} from its STATUS line.

    Only the role's own line counts: another role finishing the same
    work_key never suppresses this role's ready item.  Missing fields
    stay None and simply cannot match.
    """
    work = {}
    if not isinstance(status_body, str):
        return work
    for label, role in ROLE_LABELS.items():
        line = re.search(r"^" + re.escape(label) + r":\s*(.*)$",
                         status_body, flags=re.MULTILINE)
        if not line:
            continue
        text = line.group(1)
        state = re.search(r"state:([^\s;]+)", text)
        event = re.search(r"event_id:([A-Za-z0-9._-]+)", text)
        work_key = re.search(r"work_key:([A-Za-z0-9._:/-]+)", text)
        work[role] = {
            "state": normalize_state(state.group(1)) if state else "",
            "event_id": event.group(1) if event else None,
            "work_key": work_key.group(1) if work_key else None,
        }
    return work


def _terminal_match(role_work: dict, item: dict) -> list:
    """['event_id'|'work_key', ...] if item replays terminal STATUS work."""
    if not role_work or role_work.get("state") not in TERMINAL_ROLE_STATES:
        return []
    matched = []
    for field in ("event_id", "work_key"):
        value = item.get(field)
        if isinstance(value, str) and value \
                and role_work.get(field) == value:
            matched.append(field)
    return matched


def _normalize_blocked_by(item: dict) -> dict:
    """Copy with dict ``blocked_by`` entries as surface tokens.

    The approved queue historically allowed ``{"kind": "decision",
    "ref": "lead"}`` blockers; the surface speaks string tokens, so
    a dict entry becomes ``kind:ref`` (or its work_key/ref/id) rather
    than being dropped or misclassified as malformed.
    """
    raw = item.get("blocked_by")
    if not isinstance(raw, list):
        return item
    tokens = []
    for entry in raw:
        if isinstance(entry, dict):
            token = entry.get("work_key") or entry.get("id")
            if not token and entry.get("kind") and entry.get("ref"):
                token = "%s:%s" % (entry["kind"], entry["ref"])
            tokens.append(token if isinstance(token, str) else entry)
        else:
            tokens.append(entry)
    return {**item, "blocked_by": tokens}


def _derive_evidence(candidates: list, evidence) -> dict:
    """Explicit evidence plus each item's own evidence fields.

    Only fields already present on an approved item are passed
    through; merged/QA-pass evidence is never invented here.
    """
    derived = dict(evidence) if isinstance(evidence, dict) else {}
    for item in candidates:
        work_key = item.get("work_key")
        if not isinstance(work_key, str) or work_key in derived:
            continue
        entry = {field: item[field] for field in EVIDENCE_FIELDS
                 if field in item}
        if entry:
            derived[work_key] = entry
    return derived


def _claimed_target_files(candidates: list, active_target_files) -> list:
    """Explicit claimed files + active approved items' target_files."""
    claimed = {f.strip() for f in active_target_files
               if isinstance(f, str) and f.strip()} \
        if isinstance(active_target_files, (list, tuple, set)) else set()
    for item in candidates:
        status = str(item.get("status", item.get("state"))
                     or "").strip().lower()
        if status not in ACTIVE_ITEM_STATUSES:
            continue
        files = item.get("target_files")
        if isinstance(files, list):
            claimed.update(f.strip() for f in files
                           if isinstance(f, str) and f.strip())
    return sorted(claimed)


def _surface_entry(index: int, item: dict, role, reason: str) -> dict:
    return {"index": index, "work_key": item.get("work_key"),
            "role": role, "event_id": item.get("event_id"),
            "issue": item.get("issue"), "reason": reason}


def produce_queue(status_body, expectations_raw, approved_raw,
                  evidence=None, known_gates=None,
                  active_target_files=None) -> dict:
    """Build the next-queue payload. Pure and deterministic.

    Classification (ready/gated/stale/held/unclassified) comes from
    ``surface_ready_work``; this wrapper supplies STATUS role states,
    evidence and claimed target_files, and pre-suppresses the two
    cases the surface cannot see: terminal same-work replay against
    the role's own STATUS line, and work already owned by an armed
    expectation.  Active approved items are held, never re-emitted.
    """
    parsed = parse_status_body(status_body)
    roles = {role: normalize_state(state)
             for role, state in parsed["roles"].items()}
    # A role whose STATUS line is explicitly ready is idle for its
    # own ready item; every other state passes through unchanged.
    role_states = {role: ("idle" if state == "ready" else state)
                   for role, state in roles.items()}
    expectations = normalize_expectations(expectations_raw)
    status_work = _status_role_work(status_body)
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

    normalized = []
    for item in candidates:
        role = normalize_role(item.get("role") or item.get("owner")
                              or item.get("assignee")
                              or item.get("label"))
        item = _normalize_blocked_by(item)
        if role:
            item = {**item, "role": role}
        normalized.append((item, role))

    buckets = {"ready": [], "gated": [], "stale": [], "held": [],
               "unclassified": []}
    observations = []
    surface_items, surface_indexes = [], []
    for index, (item, role) in enumerate(normalized):
        status = str(item.get("status", item.get("state"))
                     or "").strip().lower()
        matched = _terminal_match(status_work.get(role) or {}, item) \
            if role else []
        if matched:
            entry = _surface_entry(
                index, item, role, "already_terminal_same_work")
            entry["matched_on"] = matched
            entry["status_state"] = status_work[role]["state"]
            buckets["stale"].append(entry)
            observations.append({
                "role": role, "work_key": item.get("work_key"),
                "result": "already_terminal_same_work",
                "matched_on": matched,
                "status_state": status_work[role]["state"]})
        elif status in ACTIVE_ITEM_STATUSES and role \
                and item.get("work_key"):
            entry = _surface_entry(index, item, role,
                                   "status_active:%s" % status)
            buckets["held"].append(entry)
            observations.append({
                "role": role, "work_key": item.get("work_key"),
                "result": "not_ready", "reason": entry["reason"]})
        elif status in SURFACEABLE_STATUSES and role \
                and item.get("work_key") \
                and roles.get(role) not in ACTIVE_ROLE_STATES \
                and (role in active_roles
                     or item.get("event_id") in active_events):
            entry = _surface_entry(index, item, role,
                                   "expectation_active")
            buckets["held"].append(entry)
            observations.append({
                "role": role, "work_key": item.get("work_key"),
                "result": "expectation_active"})
        else:
            surface_indexes.append(index)
            surface_items.append(item)

    surface = surface_ready_work(
        surface_items,
        evidence=_derive_evidence(candidates, evidence),
        role_states=role_states, known_gates=known_gates,
        active_target_files=_claimed_target_files(
            candidates, active_target_files))

    queue = []
    for bucket in ("ready", "gated", "stale", "held", "unclassified"):
        for entry in surface[bucket]:
            index = surface_indexes[entry["index"]]
            item, role = normalized[index]
            entry = {**entry, "index": index}
            buckets[bucket].append(entry)
            obs = {"role": entry.get("role"),
                   "work_key": entry.get("work_key")}
            reason = entry.get("reason")
            if bucket == "ready":
                obs["result"] = "ready"
                if entry.get("stale_blockers_cleared"):
                    obs["stale_blockers_cleared"] = \
                        entry["stale_blockers_cleared"]
                queue.append({
                    "role": entry["role"], "status": "ready",
                    "work_key": entry["work_key"],
                    "event_id": entry.get("event_id"),
                    "issue": entry.get("issue"),
                    "priority": entry.get("priority", 100),
                    "target_files": entry.get("target_files") or [],
                    "blocked_by": item.get("blocked_by") or [],
                    "awaiting_human": bool(
                        item.get("awaiting_human")
                        or item.get("awaiting_hao")),
                    "source": item.get("source"),
                })
            elif bucket == "gated":
                # Legacy observation results, true classification in
                # the surface bucket + reason fields below.
                if reason == "gated_without_clearance":
                    obs["result"] = "gated_work_not_cleared"
                elif str(item.get("status", item.get("state"))
                         or "").strip().lower() == "blocked":
                    obs["result"] = "not_ready"
                else:
                    obs["result"] = "blocked_by_unresolved"
                obs.update({
                    "reason": reason,
                    "blocked_by": entry.get("blocked_by"),
                    "owner": entry.get("owner"),
                    "review": entry.get("review"),
                    "review_deadline": entry.get("review_deadline"),
                    "gate_reason": entry.get("gate_reason"),
                    "known_gate": entry.get("known_gate"),
                })
            elif bucket == "held":
                obs["result"] = "role_active" \
                    if str(reason).startswith("role_active") else reason
                obs["reason"] = reason
                if entry.get("overlap_files"):
                    obs["overlap_files"] = entry["overlap_files"]
            else:  # stale / unclassified: reason is the result
                obs["result"] = reason
            observations.append(obs)

    for bucket in buckets.values():
        bucket.sort(key=lambda e: (str(e.get("role")),
                                   str(e.get("work_key"))))
    buckets["ready"].sort(key=lambda e: (
        e["priority"] if isinstance(e.get("priority"), (int, float))
        and not isinstance(e.get("priority"), bool) else 100,
        str(e["role"]), str(e["work_key"])))
    queue.sort(key=lambda it: (
        it["priority"] if isinstance(it["priority"], (int, float))
        and not isinstance(it["priority"], bool) else 100,
        it["role"], it["work_key"]))
    observations.sort(key=lambda o: (str(o.get("role")),
                                     str(o.get("work_key"))))
    surface_summary = dict(buckets)
    surface_summary["idle_roles_without_ready"] = \
        surface["idle_roles_without_ready"]
    # Idle-with-backlog gate input (Issue #141, 2026-12-26): an empty
    # ready queue beside idle roles must carry why -- ready count per
    # idle role plus the non-ready reasons -- so the coordinator gate
    # can tell legitimate silence (all backlog blocked/awaiting-human)
    # from the 03:40-06:26 incident (idle team, backlog present,
    # nothing surfaced).  Additive; queue shape above only gains
    # blocked_by/awaiting_human passthrough fields.
    idle_roles = sorted(role for role, state in role_states.items()
                        if state in ("idle", "done"))
    surface_summary["idle_backlog"] = {
        "idle_roles": idle_roles,
        "ready_by_role": {
            role: sum(1 for q in queue if q["role"] == role)
            for role in idle_roles},
        "non_ready_reasons": {
            role: sorted({
                str(entry.get("reason"))
                for bucket in ("gated", "stale", "held",
                               "unclassified")
                for entry in buckets[bucket]
                if entry.get("role") == role})
            for role in idle_roles},
    }
    surface_summary["counts"] = {
        "items": len(candidates),
        **{name: len(entries) for name, entries in buckets.items()}}
    return {"version": 1, "status_seq": parsed["status_seq"],
            "queue": queue, "observations": observations,
            "surface": surface_summary}


def benchmark(items: int = 50, rounds: int = 100) -> dict:
    """Median produce_queue() overhead on a synthetic snapshot.

    Pure local computation: no GitHub request is made anywhere in this
    module, so overhead is CPU only and stays measurable here.
    """
    status = ("agent-status: seq=655\n"
              "Dev-Platform: state:done-example; assigned:#141; "
              "event_id:platform-example-1; "
              "work_key:platform:example:v1\n")
    approved = [{"role": "platform", "status": "ready",
                 "work_key": f"platform:next:{i}", "issue": 141,
                 "target_files": ["tools/example_%d.py" % i]}
                for i in range(items)]
    approved.append({"role": "platform", "status": "blocked",
                     "work_key": "platform:blocked:v1",
                     "blocked_by": ["platform:missing:v1"]})
    samples = []
    payload = None
    for _ in range(rounds):
        started = time.perf_counter()
        payload = produce_queue(status, [], approved)
        samples.append((time.perf_counter() - started) * 1000)
    samples.sort()
    return {"items": items, "rounds": rounds,
            "median_overhead_ms": round(samples[len(samples) // 2], 3),
            "max_overhead_ms": round(samples[-1], 3),
            "surface_counts": payload["surface"]["counts"]}


def _read(path):
    return Path(path).read_text(encoding="utf-8") if path else ""


def _read_json(path):
    return json.loads(_read(path)) if path else []


def run_producer(status_file, expectations_file=None,
                 approved_queue_file=None, out_file=None,
                 dry_run=False, evidence_file=None, known_gates=None,
                 active_target_files=None):
    """CLI entry point. Returns (payload, exit_code).

    Malformed input (including a malformed evidence file): empty
    queue, exit 0, previous out file untouched.
    """
    try:
        approved_text = _read(approved_queue_file)
        approved = approved_text
        if approved_text.strip().startswith(("{", "[")):
            approved = json.loads(approved_text)
        evidence = _read_json(evidence_file) if evidence_file else None
        if evidence is not None and not isinstance(evidence, dict):
            raise ValueError("evidence is not an object")
        payload = produce_queue(
            _read(status_file), _read_json(expectations_file),
            approved, evidence=evidence, known_gates=known_gates,
            active_target_files=active_target_files)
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
    p.add_argument("--status-file",
                   help="STATUS #15 body file (required unless "
                        "--benchmark)")
    p.add_argument("--expectations",
                   help="expectations registry JSON file")
    p.add_argument("--approved-queue",
                   help="approved queue JSON, or Markdown (ROADMAP) "
                        "with an idle-guard-queue JSON block")
    p.add_argument("--evidence",
                   help="evidence JSON file: work_key -> "
                        "{merged, merge_sha, qa_verdict}")
    p.add_argument("--known-gates",
                   help="comma-separated known gate/blocker tokens")
    p.add_argument("--active-target-files",
                   help="comma-separated target_files already "
                        "claimed by open PRs/other slices")
    p.add_argument("--out", help="next-queue JSON file to write")
    p.add_argument("--dry-run", action="store_true",
                   help="print the queue, write nothing")
    p.add_argument("--benchmark", action="store_true",
                   help="print median produce_queue overhead, exit")
    args = p.parse_args()
    if args.benchmark:
        print(json.dumps(benchmark(), ensure_ascii=False))
        return 0
    if not args.status_file:
        p.error("--status-file is required unless --benchmark")
    def split(value):
        return [v.strip() for v in value.split(",") if v.strip()] \
            if value else None
    payload, code = run_producer(
        args.status_file, expectations_file=args.expectations,
        approved_queue_file=args.approved_queue, out_file=args.out,
        dry_run=args.dry_run, evidence_file=args.evidence,
        known_gates=split(args.known_gates),
        active_target_files=split(args.active_target_files))
    print(json.dumps(payload, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
