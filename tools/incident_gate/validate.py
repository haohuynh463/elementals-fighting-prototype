#!/usr/bin/env python3
"""Incident gate wiring: enforce the PR #212 core on the real path.

Event ``presentation-incident-gate-wiring-20261225-1725`` (Issue #141).

The core validator in ``tools/lead_automation/incident_gate.py``
(PR #212) was advisory in practice: the workflow only ran when
``tools/lead_automation/**`` changed, ``check-dir`` on a missing
records directory passed silently, and nothing inspected a pull
request that *declared* an incident/decision fixed or closed.  A PR
touching any other files could claim closure with a prompt-only
"enforcement point" and no owner, root cause, fault injection,
deadline, evidence or QA/merge/sync gate, and no machine rejected it.

This module is the wiring layer, run by
``.github/workflows/incident-gate.yml`` on every pull request and on
push to ``main`` (no path filter), and usable as a local helper:

- ``check-pr-body FILE`` -- if the PR title/body declares an
  incident/decision fixed/closed/resolved (English or Vietnamese,
  any case, ``_``/``-``/repeated-whitespace variants), it must embed
  a fenced ```` ```incident-record ```` JSON block whose record is
  complete *and* closed/fixed/resolved, which the core only accepts
  with ``qa_verdict: pass`` + merge evidence + sync evidence.  A
  premature "fixed" declaration is rejected at the source; a fix
  candidate PR says so and may embed an ``open`` record instead.
  Any embedded record block is validated even without a claim.
- ``check-record FILE...`` -- validate record JSON files.
- ``check-records [--root DIR]`` -- validate every ``*.json`` under
  the known record directories and report how many were checked;
  missing directories are reported, never silently counted as pass
  evidence (``--require-records`` fails when zero were checked).
- ``check-changed-files FILE`` -- validate incident record files in
  a changed-file list; a deleted record file is rejected instead of
  quietly evading the gate.
- ``--dry-run`` -- fault injection: a complete closed record is
  accepted; every missing-field, advisory-enforcement (including
  ``prompt_only``/``docs_only``/``reminder_only`` and case/whitespace
  variants), premature-closure and claim-without-record variant is
  rejected.  Exit 0 only if all of that holds.

On top of the core, ``enforcement_point`` must name a concrete gate
(CI, workflow, validator, helper, exit code, branch protection,
hook, coordinator, watchdog, test/check job); words alone such as
"team agreement" are not enforcement.

Exit code ``2`` on any rejection (fail closed), ``0`` on pass.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import pathlib
import re
import sys

# Run as a script (python3 tools/incident_gate/validate.py) the repo
# root is not on sys.path; add it so the PR #212 core imports the
# same way it does under `python3 -m unittest`.
_REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

try:
    from tools.lead_automation.incident_gate import validate_record
except Exception as exc:  # fail closed: no core, no pass
    print(json.dumps({"ok": False,
                      "errors": [f"incident core unavailable: {exc}"]}))
    raise SystemExit(2)

RECORD_DIRS = (
    "tools/lead_automation/incidents",
    "tools/incident_gate/records",
    "docs/incidents",
)

# A concrete enforcement point names a machine gate, not an intention.
CONCRETE_GATE_MARKERS = (
    "ci", "workflow", "validator", "helper", "exit code",
    "branch protection", "hook", "coordinator", "watchdog",
    "gate", "check", "test",
)

_CLOSURE_WORDS = (
    "fixed", "closed", "resolved", "complete", "completed",
    "da sua xong", "da sua", "da dong", "dong lai", "hoan thanh",
    "khac phuc xong", "da khac phuc",
)
_SUBJECT_WORDS = ("incident", "decision", "su co", "quyet dinh")

_RECORD_BLOCK = re.compile(
    r"```incident-record\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)


def _normalize(text: str) -> str:
    """Lower-case, strip Vietnamese diacritics, collapse separators.

    ``INCIDENT_FIXED``, ``incident  fixed`` and ``sự cố đã sửa``
    all canonicalize to space-separated ASCII words so disguised
    spellings cannot slip past claim detection.
    """
    import unicodedata
    decomposed = unicodedata.normalize("NFKD", text.lower())
    ascii_text = "".join(
        ch for ch in decomposed if not unicodedata.combining(ch))
    ascii_text = ascii_text.replace("đ", "d")
    return re.sub(r"[\s\-_/]+", " ", ascii_text)


def declares_closure(text: str) -> bool:
    """True when the text declares an incident/decision closed/fixed.

    Subject and closure word must share a line (after normalization)
    so a PR that merely discusses the incident gate, or mentions a
    fixed bug elsewhere, is not blocked; a line such as
    ``incident X: fixed`` or ``đã sửa xong sự cố`` is a declaration.
    Negated/candidate phrasing (``not fixed``, ``chưa sửa``,
    ``fix candidate``) is not a declaration.
    """
    for raw_line in text.splitlines():
        line = _normalize(raw_line)
        if any(neg in line for neg in (
                "not fixed", "not closed", "not resolved",
                "chua sua", "chua dong", "chua hoan thanh",
                "fix candidate", "candidate fix", "awaiting qa",
                "cho qa", "pending qa")):
            continue
        # Word boundaries: "incomplete closure claims" and
        # "incidental" must not read as a closure declaration.
        if (any(re.search(r"\b" + re.escape(s) + r"\b", line)
                for s in _SUBJECT_WORDS)
                and any(re.search(r"\b" + re.escape(c) + r"\b", line)
                        for c in _CLOSURE_WORDS)):
            return True
    return False


def validate_wired_record(record, now=None):
    """Core validation plus a concrete-enforcement-point check."""
    verdict = validate_record(record, now=now)
    errors = list(verdict["errors"])
    if isinstance(record, dict):
        enforcement = record.get("enforcement_point")
        if isinstance(enforcement, str) and enforcement.strip():
            normalized = _normalize(enforcement)
            if not any(marker in normalized
                       for marker in CONCRETE_GATE_MARKERS):
                errors.append(
                    "enforcement_point: must name a concrete gate "
                    "(CI/workflow/validator/helper/exit code/branch "
                    "protection/hook/coordinator/watchdog), not an "
                    "intention")
    return {"ok": not errors, "errors": errors,
            "warnings": verdict.get("warnings", [])}


def extract_records(text: str):
    """Return (records, errors) from fenced incident-record blocks."""
    records, errors = [], []
    for match in _RECORD_BLOCK.finditer(text):
        try:
            records.append(json.loads(match.group(1)))
        except ValueError as exc:
            errors.append(f"incident-record block: invalid JSON: {exc}")
    return records, errors


def check_pr_body(text: str, now=None):
    """Validate a PR title+body against the closure gate."""
    errors: list[str] = []
    records, parse_errors = extract_records(text)
    errors.extend(parse_errors)
    for record in records:
        verdict = validate_wired_record(record, now=now)
        errors.extend(verdict["errors"])
    # Quoted examples and the record JSON itself (whose fault
    # injection scenario may mention a closure claim) are not the
    # PR's own declaration; scan only the prose outside code fences.
    prose = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    prose = re.sub(r"`[^`\n]*`", "", prose)
    claim = declares_closure(prose)
    if claim and not records and not parse_errors:
        errors.append(
            "closure claim without an incident-record block: a PR "
            "declaring an incident/decision fixed/closed must embed "
            "a complete ```incident-record JSON block")
    if claim and records:
        closed = [r for r in records if isinstance(r, dict)
                  and r.get("status") in ("closed", "fixed", "resolved")]
        if not closed:
            errors.append(
                "closure claim with no closed/fixed/resolved record: "
                "do not declare an incident fixed before QA pass + "
                "merge + sync evidence; embed an open record and "
                "phrase the PR as a fix candidate instead")
    return {"ok": not errors, "errors": errors,
            "closure_claim": claim, "records_checked": len(records)}


def _check_record_paths(paths, now):
    report, overall_ok = {}, True
    for path in paths:
        path = pathlib.Path(path)
        if not path.is_file():
            report[str(path)] = {
                "ok": False,
                "errors": ["record file missing (deleted record "
                           "cannot evade the gate)"]}
            overall_ok = False
            continue
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            report[str(path)] = {"ok": False,
                                 "errors": [f"unreadable: {exc}"]}
            overall_ok = False
            continue
        verdict = validate_wired_record(record, now=now)
        report[str(path)] = verdict
        overall_ok = overall_ok and verdict["ok"]
    return overall_ok, report


def check_records(root=".", now=None, require_records=False):
    root = pathlib.Path(root)
    paths, missing_dirs = [], []
    for rel in RECORD_DIRS:
        directory = root / rel
        if directory.is_dir():
            paths.extend(sorted(directory.glob("*.json")))
        else:
            missing_dirs.append(rel)
    ok, report = _check_record_paths(paths, now)
    errors = []
    if require_records and not paths:
        ok = False
        errors.append(
            "no incident records found in "
            + ", ".join(RECORD_DIRS)
            + "; an empty scan is not gate evidence")
    return {"ok": ok, "errors": errors, "records_checked": len(paths),
            "missing_dirs": missing_dirs, "records": report}


_RECORD_PATH = re.compile(
    r"(^|/)(incidents|records)/[^/]+\.json$|incident[^/]*\.json$")


def check_changed_files(changed, root=".", now=None):
    root = pathlib.Path(root)
    paths = [root / name.strip() for name in changed
             if name.strip() and _RECORD_PATH.search(name.strip())]
    ok, report = _check_record_paths(paths, now)
    return {"ok": ok, "records_checked": len(paths), "records": report}


def complete_closed_record():
    """Positive case: complete and closed with outcome evidence."""
    return {
        "incident_id": "example-incident-20261225",
        "kind": "incident",
        "status": "closed",
        "owner": "Dev-Presentation",
        "failure_stage": "qa-verdict",
        "root_cause": "gate only ran on path-filtered changes",
        "enforcement_point": "CI workflow incident-gate runs "
                             "tools/incident_gate/validate.py "
                             "check-pr-body on every pull request "
                             "and fails the job on rejection",
        "fault_injection": {
            "scenario": "PR declares incident fixed with "
                        "enforcement_point prompt_only",
            "expected_result": "validator exits 2 naming "
                               "enforcement_point",
        },
        "deadline": "2026-12-25T20:30:00+07:00",
        "evidence": ["issuecomment-8063422975"],
        "qa_gate": "independent QA verdict exact-head before merge",
        "merge_gate": "Lead merges only after QA pass",
        "sync_gate": "workflow + validator synced in same PR",
        "qa_verdict": "pass",
        "merge_evidence": "merge commit on main",
        "sync_evidence": "incident-gate workflow active on main",
        "stale_warning": {"threshold_hours": 4,
                          "action": "ping owner on the issue"},
        "updated_at": "2026-12-25T17:40:00+07:00",
    }


def _pr_body(record=None, claim_line="Incident example: fixed"):
    body = claim_line + "\n"
    if record is not None:
        body += ("\n```incident-record\n"
                 + json.dumps(record) + "\n```\n")
    return body


def dry_run(now=None):
    """Fault injection for the wiring layer (WST-7)."""
    if now is None:
        now = dt.datetime.fromisoformat("2026-12-25T17:45:00+07:00")
    base = complete_closed_record()
    results = {"positives": {}, "negatives": {}}
    ok = True

    def positive(name, verdict):
        nonlocal ok
        results["positives"][name] = verdict
        ok = ok and verdict["ok"]

    def negative(name, verdict):
        nonlocal ok
        results["negatives"][name] = verdict
        ok = ok and not verdict["ok"]

    positive("closed_record_pr_body",
             check_pr_body(_pr_body(base), now=now))
    positive("candidate_pr_no_claim",
             check_pr_body("Fix candidate for the incident gate; "
                           "awaiting QA verdict exact-head.",
                           now=now))
    open_record = copy.deepcopy(base)
    open_record["status"] = "open"
    for field in ("qa_verdict", "merge_evidence", "sync_evidence"):
        open_record.pop(field, None)
    positive("open_record_candidate_pr",
             check_pr_body(_pr_body(
                 open_record,
                 "Incident gate wiring candidate; awaiting QA"),
                 now=now))

    negative("claim_without_record",
             check_pr_body(_pr_body(None), now=now))
    negative("claim_uppercase_underscore",
             check_pr_body("INCIDENT_FIXED\n", now=now))
    negative("claim_vietnamese",
             check_pr_body("Đã sửa xong sự cố pickup\n", now=now))
    negative("claim_with_open_record",
             check_pr_body(_pr_body(open_record), now=now))

    for field in ("owner", "failure_stage", "root_cause",
                  "enforcement_point", "fault_injection", "deadline",
                  "evidence", "qa_gate", "merge_gate", "sync_gate",
                  "qa_verdict", "merge_evidence", "sync_evidence"):
        mutated = copy.deepcopy(base)
        mutated.pop(field, None)
        if field == "root_cause":
            mutated["root_cause_unknown"] = True  # no plan/deadline
        negative("missing_" + field,
                 check_pr_body(_pr_body(mutated), now=now))

    for variant in ("prompt_only", "PROMPT ONLY", "Prompt  Only",
                    "docs-only", "DOCS_ONLY", "reminder_only",
                    "Reminder   Only", "documentation only",
                    "team agreement to be careful"):
        mutated = copy.deepcopy(base)
        mutated["enforcement_point"] = variant
        name = "advisory_" + re.sub(r"[^a-z0-9]+", "_",
                                    variant.lower()).strip("_")
        negative(name, check_pr_body(_pr_body(mutated), now=now))

    results["ok"] = ok
    return results


def _parse_now(value):
    if not value:
        return None
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("--now needs a timezone")
    return parsed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true",
                        help="built-in fault-injection matrix")
    parser.add_argument("--now", help="ISO-8601 with timezone")
    sub = parser.add_subparsers(dest="command")
    pr_body = sub.add_parser("check-pr-body")
    pr_body.add_argument("path", help="file with PR title + body")
    record = sub.add_parser("check-record")
    record.add_argument("paths", nargs="+")
    records = sub.add_parser("check-records")
    records.add_argument("--root", default=".")
    records.add_argument("--require-records", action="store_true")
    changed = sub.add_parser("check-changed-files")
    changed.add_argument("path", help="file listing changed paths")
    changed.add_argument("--root", default=".")
    args = parser.parse_args(argv)

    try:
        now = _parse_now(args.now)
    except ValueError as exc:
        print(json.dumps({"ok": False, "errors": [str(exc)]}))
        return 2

    if args.dry_run:
        results = dry_run(now=now)
        print(json.dumps(results, ensure_ascii=False, indent=1))
        return 0 if results["ok"] else 2
    if args.command == "check-pr-body":
        text = pathlib.Path(args.path).read_text(encoding="utf-8")
        verdict = check_pr_body(text, now=now)
    elif args.command == "check-record":
        ok, report = _check_record_paths(args.paths, now)
        verdict = {"ok": ok, "records": report}
    elif args.command == "check-records":
        verdict = check_records(args.root, now=now,
                                require_records=args.require_records)
    elif args.command == "check-changed-files":
        lines = pathlib.Path(args.path).read_text(
            encoding="utf-8").splitlines()
        verdict = check_changed_files(lines, root=args.root, now=now)
    else:
        parser.print_help()
        return 2
    print(json.dumps(verdict, ensure_ascii=False, indent=1))
    return 0 if verdict["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
