#!/usr/bin/env python3
"""Incident completeness / prevention gate (Issue #141).

Event ``presentation-incident-completeness-gate-20261225-1606``:
many incidents ended as a correction with no enforcement point, so
nothing forced the missing fields to be filled and nothing stopped
the same failure recurring. This module is the machine-readable
gate: an incident/decision record is *rejected* (non-zero exit in
CI / helper) when any required field is missing or empty, and a
record may not be closed or declared fixed until the QA / merge /
sync evidence is present. Prompt-only / advisory "enforcement" is
rejected by name -- the enforcement point must be a concrete gate
(CI job, helper exit code, validator, branch protection, ...).

Required record fields (JSON object):

- ``incident_id``: stable id of the incident/decision.
- ``kind``: ``incident`` or ``decision``.
- ``status``: ``open`` | ``closed`` | ``fixed`` | ``resolved``.
- ``owner``: role accountable for the record.
- ``failure_stage``: the stage/segment where it failed
  (e.g. ``pickup``, ``claim``, ``qa-verdict``, ``merge``, ``sync``).
- Root cause: either ``root_cause`` (non-empty), or
  ``root_cause_unknown: true`` together with ``measurement_plan``
  and ``measurement_deadline`` (ISO-8601 with timezone). Unknown
  without a measurement plan is rejected.
- ``enforcement_point``: concrete gate that now rejects the
  failure; advisory/prompt-only values are rejected.
- ``fault_injection``: ``{"scenario": ..., "expected_result": ...}``
  -- the negative case that proves the gate fires.
- ``deadline``: ISO-8601 with timezone.
- ``evidence``: non-empty list of evidence strings/links.
- ``qa_gate``, ``merge_gate``, ``sync_gate``: how each gate is
  satisfied (non-empty). For ``closed``/``fixed``/``resolved``
  records these must carry outcome evidence:
  ``qa_verdict: "pass"``, ``merge_evidence`` and ``sync_evidence``.
- ``stale_warning``: ``{"threshold_hours": >0, "action": ...}``;
  an open record whose ``updated_at`` is older than the threshold
  (relative to ``--now``) is rejected as stale, forcing an update
  instead of silent ageing.
- ``updated_at``: ISO-8601 with timezone.

CLI:
  incident_gate.py check RECORD.json [RECORD.json ...] [--now ISO]
  incident_gate.py check-dir DIR [--now ISO]
  incident_gate.py --dry-run   # built-in positive + per-field
                               # negative fault injection; exit 0
                               # only if the positive passes and
                               # every negative is rejected.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import pathlib
import re
import sys

REQUIRED_TEXT_FIELDS = (
    "incident_id",
    "owner",
    "failure_stage",
    "enforcement_point",
    "qa_gate",
    "merge_gate",
    "sync_gate",
)
KINDS = ("incident", "decision")
STATUSES = ("open", "closed", "fixed", "resolved")
CLOSED_STATUSES = ("closed", "fixed", "resolved")
# Enforcement that is only words does not enforce anything.
# Markers are stored in canonical form (see _normalize_enforcement):
# lower-case, with every run of "-", "_" or whitespace collapsed to
# one space, so disguised spellings such as "prompt_only",
# "prompt  only" or "docs-only" cannot slip past the gate
# (QA FAIL PR #212, comment 8062615650).
ADVISORY_MARKERS = (
    "prompt only",
    "advisory",
    "reminder only",
    "docs only",
    "documentation only",
    "be careful",
    "try harder",
)
# A stale threshold beyond a week is not a warning, it is a way to
# never be stale; reject it instead of silently ageing forever.
MAX_STALE_THRESHOLD_HOURS = 168
# updated_at may be a few minutes ahead from clock skew, not days.
MAX_UPDATED_AT_FUTURE_SKEW = dt.timedelta(minutes=5)


def _normalize_enforcement(value: str) -> str:
    """Canonical form for advisory-marker matching."""
    return re.sub(r"[\s\-_]+", " ", value.lower()).strip()


def _parse_iso(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None  # timezone is mandatory; naive times hide staleness
    return parsed


def _nonempty(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_record(record, now=None):
    """Return {"ok": bool, "errors": [...], "warnings": [...]}."""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(record, dict):
        return {"ok": False, "errors": ["record: not a JSON object"],
                "warnings": []}
    if now is None:
        now = dt.datetime.now(dt.timezone.utc)

    for field in REQUIRED_TEXT_FIELDS:
        if not _nonempty(record.get(field)):
            errors.append(f"{field}: missing or empty")

    if record.get("kind") not in KINDS:
        errors.append(f"kind: must be one of {list(KINDS)}")
    status = record.get("status")
    if status not in STATUSES:
        errors.append(f"status: must be one of {list(STATUSES)}")

    # Root cause, or unknown + a dated measurement plan.
    if _nonempty(record.get("root_cause")):
        pass
    elif record.get("root_cause_unknown") is True:
        if not _nonempty(record.get("measurement_plan")):
            errors.append(
                "measurement_plan: required when root_cause_unknown")
        if _parse_iso(record.get("measurement_deadline")) is None:
            errors.append(
                "measurement_deadline: required ISO-8601 with timezone "
                "when root_cause_unknown")
    else:
        errors.append(
            "root_cause: missing (or set root_cause_unknown=true with "
            "measurement_plan + measurement_deadline)")

    enforcement = record.get("enforcement_point")
    if _nonempty(enforcement):
        normalized = _normalize_enforcement(enforcement)
        for marker in ADVISORY_MARKERS:
            if marker in normalized:
                errors.append(
                    "enforcement_point: advisory/prompt-only enforcement "
                    f"({marker!r}) is not a gate")
                break

    fault = record.get("fault_injection")
    if not isinstance(fault, dict):
        errors.append("fault_injection: missing object with scenario + "
                      "expected_result")
    else:
        if not _nonempty(fault.get("scenario")):
            errors.append("fault_injection.scenario: missing or empty")
        if not _nonempty(fault.get("expected_result")):
            errors.append(
                "fault_injection.expected_result: missing or empty")

    deadline = _parse_iso(record.get("deadline"))
    if deadline is None:
        errors.append("deadline: required ISO-8601 with timezone")
    elif status == "open" and now > deadline:
        errors.append("deadline: open record past its deadline")

    evidence = record.get("evidence")
    if (not isinstance(evidence, list) or not evidence
            or not all(_nonempty(item) for item in evidence)):
        errors.append("evidence: required non-empty list of strings")

    stale = record.get("stale_warning")
    threshold = None
    if not isinstance(stale, dict):
        errors.append("stale_warning: missing object with "
                      "threshold_hours + action")
    else:
        threshold = stale.get("threshold_hours")
        if (not isinstance(threshold, (int, float))
                or isinstance(threshold, bool) or threshold <= 0):
            errors.append(
                "stale_warning.threshold_hours: required number > 0")
            threshold = None
        elif threshold > MAX_STALE_THRESHOLD_HOURS:
            errors.append(
                "stale_warning.threshold_hours: must be <= "
                f"{MAX_STALE_THRESHOLD_HOURS} (a larger threshold "
                "never warns)")
            threshold = None
        if not _nonempty(stale.get("action")):
            errors.append("stale_warning.action: missing or empty")

    updated_at = _parse_iso(record.get("updated_at"))
    if updated_at is None:
        errors.append("updated_at: required ISO-8601 with timezone")
    elif updated_at > now + MAX_UPDATED_AT_FUTURE_SKEW:
        errors.append(
            "updated_at: in the future; freshness cannot be "
            "claimed ahead of time")
    elif status == "open" and threshold is not None:
        age_hours = (now - updated_at).total_seconds() / 3600.0
        if age_hours > threshold:
            errors.append(
                f"stale: open record not updated for {age_hours:.1f}h "
                f"(threshold {threshold}h); update it or close it "
                "through the gate")

    # Closure gate: declaring fixed/closed needs outcome evidence,
    # not just a plan. This is what stops "correction posted, therefore
    # incident over".
    if status in CLOSED_STATUSES:
        if record.get("qa_verdict") != "pass":
            errors.append(
                "qa_verdict: closed/fixed record requires qa_verdict="
                "'pass' from independent QA")
        if not _nonempty(record.get("merge_evidence")):
            errors.append(
                "merge_evidence: closed/fixed record requires merge "
                "evidence (commit/PR)")
        if not _nonempty(record.get("sync_evidence")):
            errors.append(
                "sync_evidence: closed/fixed record requires sync "
                "evidence (prompt/schedule/hook/docs synced)")

    return {"ok": not errors, "errors": errors, "warnings": warnings}


def positive_record():
    """A complete record; the dry-run positive case."""
    return {
        "incident_id": "example-qa-silent-verdict-20261225",
        "kind": "incident",
        "status": "open",
        "owner": "QA",
        "failure_stage": "qa-verdict",
        "root_cause_unknown": True,
        "measurement_plan": "compare hook log + agent-status seq with "
                            "claim/ping timestamps",
        "measurement_deadline": "2026-12-25T17:30:00+07:00",
        "enforcement_point": "CI job incident-gate runs "
                             "incident_gate.py check-dir and fails "
                             "the PR on any incomplete record",
        "fault_injection": {
            "scenario": "record with qa_verdict missing is closed",
            "expected_result": "gate rejects with qa_verdict error",
        },
        "deadline": "2026-12-25T20:00:00+07:00",
        "evidence": ["issuecomment-8061830644"],
        "qa_gate": "independent QA verdict exact-head before merge",
        "merge_gate": "Lead merges only after QA pass",
        "sync_gate": "docs/INCIDENT_GATE.md updated in same PR",
        "stale_warning": {"threshold_hours": 4,
                          "action": "ping owner on the issue"},
        "updated_at": "2026-12-25T16:30:00+07:00",
    }


# Every field whose removal must be rejected (fault injection matrix).
NEGATIVE_MUTATIONS = (
    "incident_id", "kind", "status", "owner", "failure_stage",
    "root_cause", "enforcement_point", "fault_injection",
    "deadline", "evidence", "qa_gate", "merge_gate", "sync_gate",
    "stale_warning", "updated_at",
)


def dry_run(now=None):
    """Positive passes; removing any required field is rejected."""
    if now is None:
        now = dt.datetime.fromisoformat("2026-12-25T16:45:00+07:00")
    base = positive_record()
    # Give the base a root_cause too so its removal is a real negative
    # (unknown+plan alone would still pass without it).
    base["root_cause"] = "verdict run ended without a trace"
    base.pop("root_cause_unknown", None)
    results = {"positive": validate_record(base, now=now),
               "negatives": {}}
    ok = results["positive"]["ok"]
    for field in NEGATIVE_MUTATIONS:
        mutated = copy.deepcopy(base)
        mutated.pop(field, None)
        verdict = validate_record(mutated, now=now)
        results["negatives"][field] = verdict
        ok = ok and not verdict["ok"]
    # Advisory enforcement and premature closure are also negatives.
    advisory = copy.deepcopy(base)
    advisory["enforcement_point"] = "prompt-only reminder"
    results["negatives"]["advisory_enforcement"] = validate_record(
        advisory, now=now)
    ok = ok and not results["negatives"]["advisory_enforcement"]["ok"]
    premature = copy.deepcopy(base)
    premature["status"] = "closed"
    results["negatives"]["premature_closure"] = validate_record(
        premature, now=now)
    ok = ok and not results["negatives"]["premature_closure"]["ok"]
    stale = copy.deepcopy(base)
    stale["updated_at"] = "2026-12-25T08:00:00+07:00"
    results["negatives"]["stale_open_record"] = validate_record(
        stale, now=now)
    ok = ok and not results["negatives"]["stale_open_record"]["ok"]
    # Disguised advisory spellings (QA FAIL PR #212) must all be
    # rejected after normalization, not only the canonical spelling.
    for variant in ("prompt_only", "prompt  only", "docs_only",
                    "reminder_only", "documentation_only"):
        disguised = copy.deepcopy(base)
        disguised["enforcement_point"] = variant
        name = "advisory_variant_" + variant.replace(" ", "_")
        results["negatives"][name] = validate_record(
            disguised, now=now)
        ok = ok and not results["negatives"][name]["ok"]
    huge = copy.deepcopy(base)
    huge["stale_warning"]["threshold_hours"] = 10 ** 9
    results["negatives"]["huge_stale_threshold"] = validate_record(
        huge, now=now)
    ok = ok and not results["negatives"]["huge_stale_threshold"]["ok"]
    future = copy.deepcopy(base)
    future["updated_at"] = "2027-01-01T00:00:00+07:00"
    results["negatives"]["future_updated_at"] = validate_record(
        future, now=now)
    ok = ok and not results["negatives"]["future_updated_at"]["ok"]
    results["ok"] = ok
    return results


def _check_paths(paths, now):
    overall_ok = True
    report = {}
    for path in paths:
        try:
            record = json.loads(pathlib.Path(path).read_text(
                encoding="utf-8"))
        except (OSError, ValueError) as exc:
            report[str(path)] = {"ok": False,
                                 "errors": [f"unreadable: {exc}"],
                                 "warnings": []}
            overall_ok = False
            continue
        verdict = validate_record(record, now=now)
        report[str(path)] = verdict
        overall_ok = overall_ok and verdict["ok"]
    return overall_ok, report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true",
                        help="built-in positive/negative fault injection")
    parser.add_argument("--now", help="ISO-8601 with timezone; "
                                      "defaults to current time")
    sub = parser.add_subparsers(dest="command")
    check = sub.add_parser("check")
    check.add_argument("paths", nargs="+")
    check_dir = sub.add_parser("check-dir")
    check_dir.add_argument("directory")
    args = parser.parse_args(argv)

    now = _parse_iso(args.now) if args.now else None
    if args.now and now is None:
        print(json.dumps({"ok": False,
                          "errors": ["--now: ISO-8601 with timezone "
                                     "required"]}))
        return 2

    if args.dry_run:
        results = dry_run(now=now)
        print(json.dumps(results, ensure_ascii=False, indent=1))
        return 0 if results["ok"] else 2
    if args.command == "check":
        ok, report = _check_paths(args.paths, now)
        print(json.dumps({"ok": ok, "records": report},
                         ensure_ascii=False, indent=1))
        return 0 if ok else 2
    if args.command == "check-dir":
        directory = pathlib.Path(args.directory)
        paths = sorted(directory.glob("*.json")) if directory.is_dir() \
            else []
        ok, report = _check_paths(paths, now)
        print(json.dumps({"ok": ok, "records": report},
                         ensure_ascii=False, indent=1))
        return 0 if ok else 2
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
