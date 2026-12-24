#!/usr/bin/env python3
"""Queue producer for the idle-guard deployed hook (Issue #141).

Lead work order 8015789036: PR #177 merged the idle-guard adapter, but
the deployed hook still had no real queue file/shape to feed it, so the
guard stayed inert.  This producer is the missing half.  It derives
``next-queue.json`` mechanically -- never from prose -- from exactly
three approved sources:

1. STATUS #15 role lines whose leading state token is ``ready``
   (Lead put the work in STATUS as ready, with work_key/event_id).
2. The Lead-owned approved queue JSON (``--approved-queue``), items in
   the canonical next-queue schema (AGENTS.md schema_version 1:
   ``work_key`` primary key, ``role``, ``state``, ``blocked_by[]``).
3. Machine ``queue-item:`` lines in STATUS/ROADMAP text, e.g.
   ``queue-item: role=platform; state=ready; work_key=platform:x:v1;
   event_id=...; issue=141``.  Ordinary roadmap/STATUS prose is never
   parsed, so a gated plan mentioned in a paragraph cannot become
   ready work by accident.

An item is emitted with ``status: "ready"`` only when every gate
passes; otherwise it is emitted with the blocking status so the guard
stays silent but the reason is visible:

* declared state/status is exactly ``ready``;
* ``blocked_by`` is empty and no explicit ``gate``/``gated`` flag is set;
* gated work (trial/pilot/breaker in work_key/event_id) is not ready
  while STATUS carries the matching exception
  (``process-fail``/``pilot-fail``/``breaker-gate``) unless the item
  carries ``gate_cleared: true`` -- no false-ready for gated work;
* the role has no active expectation for the same work_key/event_id
  (already assigned work is not ready again) and STATUS does not
  already show the role active on the same work_key/event_id;
* role and work_key are present (malformed items are dropped with a
  warning, never emitted half-formed for the guard to choke on).

Output is deterministic (sorted by role, priority, work_key; deduped
by work_key, first approved source wins) and shaped for the adapter:
``{"schema_version": 1, "status_seq": N, "queue": [...],
"warnings": [...]}`` where each item carries ``role``, ``status``,
``work_key`` and ``event_id``.  Malformed STATUS/expectations/approved
queue fails safe: exit 0, an ``error`` payload on stdout, and the
existing ``--out`` file is left byte-for-byte untouched (a bad fetch
must not overwrite a good queue, and silence beats a false alert).
The producer never assigns work and never writes to GitHub.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path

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
ACTIVE_STATES = {"assigned", "claimed", "working", "blocked",
                 "needs-help"}
_TERMINAL_EXPECTATION_STATES = {
    "done", "completed", "complete", "cleared", "closed", "cancelled",
    "canceled", "terminal", "idle",
}
# Gated-work markers: while STATUS still carries the exception, work
# whose identity names the gate is not ready unless explicitly cleared.
_GATE_MARKERS = {
    "trial": ("process-fail", "pilot-fail", "breaker-gate"),
    "pilot": ("pilot-fail", "breaker-gate"),
    "breaker": ("breaker-gate",),
}
_QUEUE_ITEM_RE = re.compile(r"^\s*(?:[-*]\s*)?queue-item:\s*(.+)$",
                            flags=re.MULTILINE)


def normalize_role(raw) -> str:
    text = str(raw or "").strip().lower()
    return _ROLE_ALIASES.get(text, text)


def _leading_state(raw) -> str:
    text = str(raw or "").strip().lower()
    for known in sorted(ACTIVE_STATES | {"idle", "done", "ready"},
                        key=len, reverse=True):
        if text == known or text.startswith(known + "-") \
                or text.startswith(known + "_"):
            return known
    return text.split("-", 1)[0].split("_", 1)[0]


def parse_status(body) -> dict:
    """STATUS #15 body -> {status_seq, roles:{role:{state,event_id,
    work_key,issue,exception,next}}}. Raises ValueError on a body that
    does not parse as STATUS (no seq, or no role line with a state)."""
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
        fields = {}
        for part in line.group(1).split(";"):
            if ":" in part:
                key, value = part.split(":", 1)
                fields[key.strip()] = value.strip()
        if "state" not in fields:
            continue
        issue = fields.get("assigned", "").lstrip("#")
        roles[role] = {
            "state": fields["state"],
            "event_id": fields.get("event_id") or None,
            "work_key": fields.get("work_key") or None,
            "issue": int(issue) if issue.isdigit() else None,
            "exception": fields.get("exception", ""),
            "next": fields.get("next", ""),
        }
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
        values = list(raw.values())
        if values and all(isinstance(v, dict) for v in values):
            return values
        if not raw:
            return []
    raise ValueError(f"malformed {what}")


def active_expectation_keys(raw) -> set:
    """(role, work_key|event_id) pairs with an active expectation.
    Presence in the registry means armed unless explicitly terminal,
    matching idle_guard.normalize_expectations."""
    keys = set()
    for exp in _unwrap_list(raw, ("expectations", "items", "data"),
                            "expectations"):
        if not isinstance(exp, dict):
            raise ValueError("expectation is not an object")
        role = normalize_role(exp.get("role") or exp.get("owner")
                              or exp.get("label"))
        if not role:
            raise ValueError("expectation has no role")
        state = _leading_state(exp.get("state", exp.get("status")))
        if state in _TERMINAL_EXPECTATION_STATES:
            continue
        for ident in (exp.get("work_key"), exp.get("event_id")):
            if ident:
                keys.add((role, str(ident)))
        keys.add((role, None))
    return keys


def parse_queue_item_lines(text) -> list:
    """Machine ``queue-item: k=v; k=v`` lines from STATUS/ROADMAP.
    Prose without the exact marker is ignored by construction."""
    items = []
    if not isinstance(text, str):
        return items
    for match in _QUEUE_ITEM_RE.finditer(text):
        item = {}
        for part in match.group(1).split(";"):
            if "=" in part:
                key, value = part.split("=", 1)
                item[key.strip()] = value.strip()
        if item:
            items.append(item)
    return items


def _coerce_item(raw, source):
    if not isinstance(raw, dict):
        return None, f"{source}: item is not an object"
    role = normalize_role(raw.get("role") or raw.get("owner")
                          or raw.get("assignee") or raw.get("label"))
    work_key = raw.get("work_key")
    if not role:
        return None, f"{source}: item has no role"
    if not work_key:
        return None, f"{source}: item for {role} has no work_key"
    issue = raw.get("issue")
    if isinstance(issue, str) and issue.lstrip("#").isdigit():
        issue = int(issue.lstrip("#"))
    blocked_by = raw.get("blocked_by") or []
    if isinstance(blocked_by, str):
        blocked_by = [b.strip() for b in blocked_by.split(",")
                      if b.strip()]
    priority = raw.get("priority")
    return {
        "role": role,
        "work_key": str(work_key),
        "event_id": raw.get("event_id") or None,
        "issue": issue if isinstance(issue, int) else None,
        "declared_state": str(raw.get("status", raw.get("state"))
                              or "").strip().lower(),
        "blocked_by": blocked_by,
        "gate": raw.get("gate"),
        "gated": raw.get("gated") in (True, "true", "True", 1),
        "gate_cleared": raw.get("gate_cleared")
        in (True, "true", "True", 1),
        "priority": priority if isinstance(priority, (int, float))
        else 0,
        "source": source,
    }, None


def _gate_blocked(item, status_roles) -> bool:
    if item["gate"] or item["gated"]:
        return not item["gate_cleared"]
    if item["gate_cleared"]:
        return False
    identity = f"{item['work_key']} {item['event_id'] or ''}".lower()
    exceptions = " ".join(r.get("exception", "")
                          for r in status_roles.values()).lower()
    for marker, exception_names in _GATE_MARKERS.items():
        if marker in identity and any(name in exceptions
                                      for name in exception_names):
            return True
    return False


def produce_queue(status_body, expectations_raw=None,
                  approved_raw=None, roadmap_text=None) -> dict:
    """Derive the next-queue payload. Pure and deterministic.

    Raises ValueError on malformed STATUS/expectations/approved queue
    so the CLI can fail safe without overwriting the previous queue.
    """
    status = parse_status(status_body)
    roles = status["roles"]
    active_keys = active_expectation_keys(
        [] if expectations_raw is None else expectations_raw)
    warnings = []
    candidates = []

    # Source 1: STATUS role lines Lead explicitly marked ready.
    for role in sorted(roles):
        info = roles[role]
        if _leading_state(info["state"]) == "ready" \
                and info["work_key"]:
            candidates.append({
                "role": role, "work_key": info["work_key"],
                "event_id": info["event_id"], "issue": info["issue"],
                "state": "ready", "_source": "status",
            })

    # Source 2: Lead-owned approved queue JSON.
    if approved_raw is not None:
        for raw in _unwrap_list(approved_raw,
                                ("queue", "items", "next_queue",
                                 "next-queue", "data"), "approved queue"):
            if isinstance(raw, dict):
                candidates.append({**raw, "_source": "approved-queue"})

    # Source 3: machine queue-item lines in STATUS / ROADMAP.
    for text, source in ((status_body, "status-queue-item"),
                         (roadmap_text, "roadmap-queue-item")):
        for raw in parse_queue_item_lines(text or ""):
            candidates.append({**raw, "_source": source})

    queue = []
    seen_work_keys = set()
    for raw in candidates:
        item, warning = _coerce_item(raw, raw.get("_source", "queue"))
        if warning:
            warnings.append(warning)
            continue
        if item["work_key"] in seen_work_keys:
            warnings.append(
                f"duplicate work_key {item['work_key']} "
                f"from {item['source']} ignored")
            continue
        seen_work_keys.add(item["work_key"])

        role = item["role"]
        status_info = roles.get(role, {})
        same_work_active = (
            _leading_state(status_info.get("state")) in ACTIVE_STATES
            and item["work_key"] in (status_info.get("work_key"),
                                     status_info.get("event_id")))
        expectation_active = (
            (role, item["work_key"]) in active_keys
            or (item["event_id"]
                and (role, str(item["event_id"])) in active_keys))

        if item["declared_state"] != "ready":
            computed = item["declared_state"] or "blocked"
            reason = "not_declared_ready"
        elif item["blocked_by"]:
            computed, reason = "blocked", "blocked_by"
        elif _gate_blocked(item, roles):
            computed, reason = "gated", "gate_not_cleared"
        elif expectation_active or same_work_active:
            computed, reason = "assigned", "already_assigned"
        else:
            computed, reason = "ready", "approved_ready"

        queue.append({
            "role": role,
            "status": computed,
            "work_key": item["work_key"],
            "event_id": item["event_id"],
            "issue": item["issue"],
            "priority": item["priority"],
            "source": item["source"],
            "reason": reason,
        })

    queue.sort(key=lambda it: (it["role"], it["priority"],
                               it["work_key"]))
    return {
        "schema_version": 1,
        "status_seq": status["status_seq"],
        "queue": queue,
        "warnings": warnings,
    }


def _read_json(path):
    if path is None:
        return None
    return json.loads(Path(path).read_text(encoding="utf-8"))


def run_producer(status_file, expectations_file=None,
                 approved_queue_file=None, roadmap_file=None,
                 out_file=None, dry_run=False):
    """CLI entry point. Returns (payload, exit_code); always exit 0.
    On malformed input the payload carries ``error`` and ``out_file``
    is left untouched. Writes are atomic (tmp file + rename) so the
    guard never reads a half-written queue."""
    try:
        body = Path(status_file).read_text(encoding="utf-8")
        roadmap = (Path(roadmap_file).read_text(encoding="utf-8")
                   if roadmap_file else None)
        payload = produce_queue(
            body,
            expectations_raw=_read_json(expectations_file),
            approved_raw=_read_json(approved_queue_file),
            roadmap_text=roadmap)
    except Exception as exc:  # fail safe: silence, keep old queue
        return {"schema_version": 1, "queue": [], "warnings": [],
                "error": f"{type(exc).__name__}: {exc}"}, 0
    if out_file and not dry_run:
        out = Path(out_file)
        fd, tmp = tempfile.mkstemp(dir=str(out.parent),
                                   prefix=out.name + ".",
                                   suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False,
                                        indent=2, sort_keys=True)
                             + "\n")
            os.replace(tmp, out)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    return payload, 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--status-file", required=True,
                   help="STATUS #15 body file")
    p.add_argument("--expectations",
                   help="expectations registry JSON file")
    p.add_argument("--approved-queue",
                   help="Lead-owned approved next-queue JSON file")
    p.add_argument("--roadmap",
                   help="docs/ROADMAP.md (machine queue-item lines "
                        "only; prose is never parsed)")
    p.add_argument("--out", help="write next-queue.json here "
                                 "(atomic); default: stdout only")
    p.add_argument("--dry-run", action="store_true",
                   help="print payload, never write --out")
    args = p.parse_args()
    payload, code = run_producer(
        args.status_file, expectations_file=args.expectations,
        approved_queue_file=args.approved_queue,
        roadmap_file=args.roadmap, out_file=args.out,
        dry_run=args.dry_run)
    print(json.dumps(payload, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
