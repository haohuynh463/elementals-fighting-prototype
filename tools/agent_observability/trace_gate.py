"""Lifecycle trace enforcement gate (Issue #141, wiring slice).

Wires the pure core in ``lifecycle.py`` into the real run path instead of
leaving it advisory.  Three enforcement points, all stdlib-only, no
network, no secrets, never executing untrusted comment/issue content:

- ``emit`` -- helper/watchdog/coordinator record one lifecycle segment
  (assign/signal/hook_poll/run_start/claim/heartbeat/checkpoint/
  tool_block/end/done/blocked/handoff) into a JSONL trace file.  A
  claim/heartbeat/done/blocked/end event missing its required lifecycle
  fields is refused *before* anything is written (exit 2), and a second
  claim/done for the same ``event_id`` is refused as a duplicate.
  Emitting ``end`` with no terminal done/blocked/handoff in the trace
  writes an incident record naming the faulty segment (exit 1).
- ``check-comment`` -- validate a CLAIM/HEARTBEAT/DONE/BLOCKED comment
  body (``field: value`` lines) before posting / in CI.  A one-line
  CLAIM such as comment 8063497569 (25/12/2026) is rejected with the
  exact missing fields (exit 2); it does not extend any lease.
- ``check-events`` -- classify a whole trace (JSON list or JSONL) with
  ``lifecycle.classify``; a non-healthy classification (dead CLAIM,
  empty heartbeat, late trace, duplicate, ping-no-wake, STATUS stale,
  ended-without-terminal, ...) prints/writes an incident record and
  exits 1.  Healthy working/completed exits 0.
- ``sync-check`` -- deployed-copy sync: compare exact bytes (sha256) of
  the canonical observability modules against a deployed directory.
  Dry-run by default: drift is reported and exits 1, nothing is
  written.  ``--apply`` copies exact bytes and re-verifies checksums.

Exit codes: 0 healthy/in-sync, 1 incident or drift, 2 schema/usage
rejection.  Until QA PASS + merge + deployed sync + production
evidence, a green gate is evidence, not a claim the process is fixed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

try:  # package import (tools.agent_observability.trace_gate)
    from . import lifecycle
except ImportError:  # script / sibling import
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import lifecycle  # type: ignore

SYNC_FILES = ("lifecycle.py", "trace_gate.py")
_FIELD_RE = re.compile(r"^\s*[-*]?\s*`?([a-z_][a-z0-9_]*)`?\s*:\s*(.*?)\s*$")
_STAGE_KEYWORDS = (
    ("heartbeat", ("HEARTBEAT",)),
    ("claim", ("CLAIM",)),
    ("done", ("DONE",)),
    ("blocked", ("BLOCKED", "NEEDS_HELP")),
)


class GateRejected(ValueError):
    """Schema/duplicate rejection at the source (exit 2)."""


def _coerce(value):
    value = value.strip().strip("`")
    if value in ("[]",):
        return []
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        try:
            return json.loads(value)
        except ValueError:
            return [p.strip().strip("'\"") for p in inner.split(",") if p.strip()]
    if value.startswith("{") and value.endswith("}"):
        try:
            return json.loads(value)
        except ValueError:
            return value
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    return value


def parse_comment_fields(body):
    """Extract ``field: value`` lines from a comment body (data only)."""
    fields = {}
    for line in (body or "").splitlines():
        match = _FIELD_RE.match(line)
        if match and match.group(2):
            fields.setdefault(match.group(1), _coerce(match.group(2)))
    return fields


def detect_stage(body):
    head = "\n".join((body or "").splitlines()[:3]).upper()
    for stage, keywords in _STAGE_KEYWORDS:
        if any(k in head for k in keywords):
            return stage
    return None


def validate_comment(body, stage=None):
    """Return (stage, missing_fields) for a lifecycle comment body."""
    stage = stage or detect_stage(body)
    if stage is None:
        raise GateRejected("unknown_stage: no CLAIM/HEARTBEAT/DONE/BLOCKED marker")
    event = lifecycle.TraceEvent(stage=stage, at=datetime.now(timezone.utc),
                                 fields=parse_comment_fields(body))
    return stage, lifecycle.validate_event(event)


def load_events(path):
    text = Path(path).read_text(encoding="utf-8").strip()
    if not text:
        return []
    if text.startswith("["):
        raw = json.loads(text)
    else:
        raw = [json.loads(line) for line in text.splitlines() if line.strip()]
    events = []
    for item in raw:
        if not isinstance(item, dict) or "stage" not in item or "at" not in item:
            raise GateRejected(f"malformed_event:{item!r:.120}")
        events.append(lifecycle.TraceEvent(
            stage=item["stage"], at=item["at"],
            event_id=item.get("event_id", ""),
            fields=item.get("fields") or {},
            ingested_at=item.get("ingested_at")))
    return events


def check_events(events, now=None, status_updated_at=None, event_id=""):
    now = now or datetime.now(timezone.utc).isoformat()
    classification = lifecycle.classify(events, now,
                                        status_updated_at=status_updated_at)
    incident = lifecycle.incident_for(classification, event_id=event_id)
    return classification, incident


def emit_event(path, event):
    """Validate then append one segment; refuse before writing on error.

    Returns (classification, incident) for the trace after appending.
    """
    missing = lifecycle.validate_event(event)
    if missing:
        raise GateRejected(
            f"missing_lifecycle_fields:{event.stage}:{','.join(missing)}")
    existing = load_events(path) if Path(path).exists() else []
    if event.stage in ("claim", "done") and event.event_id:
        for prior in existing:
            if prior.stage == event.stage and prior.event_id == event.event_id:
                raise GateRejected(
                    f"duplicate:{event.stage}:{event.event_id}")
    record = {"stage": event.stage,
              "at": event.at if isinstance(event.at, str)
              else event.at.isoformat(),
              "event_id": event.event_id, "fields": event.fields}
    if event.ingested_at is not None:
        record["ingested_at"] = event.ingested_at
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return check_events(existing + [event], now=record["at"],
                        event_id=event.event_id)


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sync_check(canonical_dir, deployed_dir, apply=False, files=SYNC_FILES):
    """Exact-bytes deployed sync. Dry-run unless apply=True."""
    report = {}
    for name in files:
        canonical = Path(canonical_dir) / name
        deployed = Path(deployed_dir) / name
        if not canonical.exists():
            raise GateRejected(f"canonical_missing:{canonical}")
        canonical_sha = _sha256(canonical)
        deployed_sha = _sha256(deployed) if deployed.exists() else None
        entry = {"canonical_sha256": canonical_sha,
                 "deployed_sha256": deployed_sha,
                 "in_sync": deployed_sha == canonical_sha,
                 "applied": False}
        if apply and not entry["in_sync"]:
            deployed.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(canonical, deployed)
            entry["deployed_sha256"] = _sha256(deployed)
            entry["in_sync"] = entry["deployed_sha256"] == canonical_sha
            entry["applied"] = True
        report[name] = entry
    return report


def _print(payload):
    print(json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=True))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("check-comment")
    p.add_argument("--file", required=True)
    p.add_argument("--stage", choices=("claim", "heartbeat", "done", "blocked"))

    p = sub.add_parser("check-events")
    p.add_argument("--file", required=True)
    p.add_argument("--now")
    p.add_argument("--status-updated-at")
    p.add_argument("--event-id", default="")
    p.add_argument("--incident-file")

    p = sub.add_parser("emit")
    p.add_argument("--file", required=True)
    p.add_argument("--stage", required=True, choices=lifecycle.STAGES)
    p.add_argument("--at", required=True)
    p.add_argument("--event-id", default="")
    p.add_argument("--fields-json", default="{}")
    p.add_argument("--ingested-at")
    p.add_argument("--incident-file")

    p = sub.add_parser("sync-check")
    p.add_argument("--canonical-dir", required=True)
    p.add_argument("--deployed-dir", required=True)
    p.add_argument("--apply", action="store_true",
                   help="copy exact bytes (default: dry-run, write nothing)")

    args = parser.parse_args(argv)
    try:
        if args.command == "check-comment":
            body = Path(args.file).read_text(encoding="utf-8")
            stage, missing = validate_comment(body, args.stage)
            _print({"stage": stage, "missing": missing,
                    "valid": not missing})
            return 2 if missing else 0
        if args.command == "check-events":
            classification, incident = check_events(
                load_events(args.file), now=args.now,
                status_updated_at=args.status_updated_at,
                event_id=args.event_id)
            _print({"classification": classification, "incident": incident})
            if incident and args.incident_file:
                Path(args.incident_file).write_text(
                    json.dumps(incident, ensure_ascii=False, indent=1),
                    encoding="utf-8")
            return 1 if incident else 0
        if args.command == "emit":
            event = lifecycle.TraceEvent(
                stage=args.stage, at=args.at, event_id=args.event_id,
                fields=json.loads(args.fields_json),
                ingested_at=args.ingested_at)
            classification, incident = emit_event(args.file, event)
            _print({"emitted": args.stage, "classification": classification,
                    "incident": incident})
            if incident and args.incident_file:
                Path(args.incident_file).write_text(
                    json.dumps(incident, ensure_ascii=False, indent=1),
                    encoding="utf-8")
            # Ending without a terminal is an incident at the source;
            # other classifications are reported but the segment itself
            # was validly recorded.
            if args.stage == "end" and incident:
                return 1
            return 0
        if args.command == "sync-check":
            report = sync_check(args.canonical_dir, args.deployed_dir,
                                apply=args.apply)
            _print({"dry_run": not args.apply, "files": report})
            return 0 if all(e["in_sync"] for e in report.values()) else 1
    except GateRejected as exc:
        _print({"rejected": str(exc)})
        return 2
    except (OSError, ValueError) as exc:
        _print({"rejected": f"{type(exc).__name__}:{exc}"})
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
