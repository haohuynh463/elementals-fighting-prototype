#!/usr/bin/env python3
"""DONE/report validator + process-verdict gate (Issue #141, P1-P6).

Amendment ``platform-process-report-gate-20261223-0024`` (Hao,
23/12/2026 00:23+07): a worker discovering its own process error and
posting a correction is *not* sufficient. The correction fixes the
numbers; it does not erase the incident, clean the reward window,
reverse pilot FAIL / heavy penalty, or prove the error will not
recur. This module machine-enforces that:

- P1: ``validate_done`` cross-checks a DONE report against evidence
  (ASSIGN/CLAIM/DUPLICATE_NOTE/PR/DONE/CORRECTION comments for the
  event_id), computes ``duplicate_attempts``/``duplicate_sources``
  itself, and rejects a DONE with missing/wrong duplicate numbers, a
  missing LATE_PICKUP_REPORT when CLAIM was >60s after ASSIGN, a
  missing acceptance map, or missing overhead. Workers never declare
  duplicate counts from memory.
- P2: ``process_verdict`` keeps incidents open after a correction;
  code PASS never implies process PASS. QA verdicts must carry both
  ``code_verdict`` and ``process_verdict`` (``validate_verdict``).
- P3: fault-injection replays of the real incidents live in
  ``test_report_validator.py`` (DUPLICATE_NOTE before DONE but DONE
  says 0 -> reject; correction after DONE -> incident still open;
  two PRs for one event -> incident; stale STATUS seq -> wiring
  guard; CLAIM landing next to a ping -> dedupe).

Evidence items are plain dicts: {"id", "body", "created_at_epoch"}
(or "created_at" ISO). Classification is by explicit markers in the
comment body, scoped to the event_id when the body names one.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re

LATE_PICKUP_THRESHOLD_S = 60

_EVENT_RE = re.compile(r"event_id[:\s`]*([A-Za-z0-9._-]+)")
_PR_RE = re.compile(r"(?:PR\s*#|pull/)(\d+)")
_DUP_DECLARED_RE = re.compile(r"duplicate_attempts[:\s`]*(\d+)")


def _epoch(item: dict):
    if isinstance(item.get("created_at_epoch"), (int, float)):
        return int(item["created_at_epoch"])
    raw = item.get("created_at")
    if isinstance(raw, str):
        try:
            return int(dt.datetime.fromisoformat(
                raw.replace("Z", "+00:00")).timestamp())
        except ValueError:
            return None
    return None


def classify(body: str) -> str:
    """Marker classification; order matters (DUPLICATE before CLAIM)."""
    text = body or ""
    upper = text.upper()
    first = text.lstrip().splitlines()[0].upper() if text.strip() else ""
    # First-line marker wins: a PR comment mentioning a future QA
    # verdict/PASS is still a PR report, and a Lead ASSIGN discussing
    # corrections is still an assign (both seen on Issue #141).
    if "DUPLICATE_NOTE" in first or "WITHDRAW" in first:
        return "duplicate_note"
    if re.search(r"\bASSIGN\b", first) and "[LEAD]" in first:
        return "assign"
    if re.search(r"^\[.*\]\s*PING\b", first):
        return "ping"
    if "CHECKPOINT" in first:
        return "checkpoint"
    if "CONSOLIDATION" in first:
        return "consolidation"
    if "CORRECTION" in first:
        return "correction"
    if re.search(r"^\[.*\]\s*PR\b", first):
        return "pr"
    if "DUPLICATE_NOTE" in upper or "WITHDRAW" in upper:
        return "duplicate_note"
    if "CORRECTION" in upper:
        return "correction"
    if re.search(r"\bASSIGN\b", upper) and "[LEAD]" in upper:
        return "assign"
    if "CLAIM" in upper and "LATE_PICKUP" not in upper.split(
            "CLAIM")[0][-40:]:
        # A CLAIM comment that also carries LATE_PICKUP_REPORT is
        # still a claim; late-report presence is checked separately.
        if re.search(r"(^|\n)\s*\[.*\]\s*CLAIM\b", text) \
                or "CLAIM nhận" in text or "[CLAIM]" in upper:
            return "claim"
    if re.search(r"(^|\n)\s*\[.*\]\s*DONE\b", text) \
            or "DONE —" in text or "DONE -" in text:
        return "done"
    if "PING" in upper and "[LEAD]" in upper:
        return "ping"
    if "PASS" in upper or "FAIL" in upper:
        if "[QA]" in upper or "VERDICT" in upper:
            return "verdict"
    if _PR_RE.search(text):
        return "pr"
    return "other"


def parse_evidence(comments: list[dict],
                   event_id: str | None = None) -> list[dict]:
    """Classify comments; keep only those naming ``event_id`` if given.

    A comment that names a *different* event_id is excluded; a comment
    naming no event_id is kept only when it is a duplicate/PR marker
    the caller scoped by issue+time (fail toward counting duplicates,
    never toward hiding them).
    """
    out = []
    for item in comments:
        body = item.get("body") or ""
        named = _EVENT_RE.findall(body)
        if event_id and named and event_id not in named:
            continue
        out.append({
            "id": item.get("id"),
            "kind": classify(body),
            "body": body,
            "at": _epoch(item),
            "event_ids": named,
            "pr_numbers": sorted({int(n) for n in _PR_RE.findall(body)}),
            "has_late_pickup_report": "LATE_PICKUP_REPORT" in body,
            "declared_duplicate_attempts": (
                int(_DUP_DECLARED_RE.search(body).group(1))
                if _DUP_DECLARED_RE.search(body) else None),
        })
    out.sort(key=lambda e: (e["at"] is None, e["at"] or 0,
                            e["id"] or 0))
    return out


def compute_duplicates(evidence: list[dict]) -> dict:
    """P1: duplicate count from evidence, never from worker memory.

    Counts: each DUPLICATE_NOTE/WITHDRAW, each CLAIM beyond the first,
    and each PR number beyond the first canonical PR for the event.
    Sources name the comment/PR so QA can re-check every unit.
    """
    sources: list[str] = []
    claims = [e for e in evidence if e["kind"] == "claim"]
    for extra in claims[1:]:
        sources.append(f"duplicate_claim:{extra['id']}")
    for note in (e for e in evidence if e["kind"] == "duplicate_note"):
        # A DUPLICATE_NOTE that merely records an already-counted
        # extra CLAIM still counts once as the duplicate attempt's
        # evidence; the extra CLAIM itself is the same attempt only
        # when the note references that claim id.
        referenced = [c for c in claims[1:]
                      if c["id"] and str(c["id"]) in note["body"]]
        if referenced:
            continue
        sources.append(f"duplicate_note:{note['id']}")
    pr_numbers: list[int] = []
    for e in evidence:
        # Only PR/DONE reports register a PR for this event. An
        # ASSIGN mentioning a previous PR (e.g. merged PR #161 in
        # the wiring ASSIGN) must not make the real PR #162 look
        # like a duplicate.
        if e["kind"] not in ("pr", "done"):
            continue
        for n in e["pr_numbers"]:
            if n not in pr_numbers:
                pr_numbers.append(n)
    for extra_pr in pr_numbers[1:]:
        sources.append(f"duplicate_pr:#{extra_pr}")
    return {"duplicate_attempts": len(sources),
            "duplicate_sources": sources,
            "canonical_pr": pr_numbers[0] if pr_numbers else None,
            "pr_numbers": pr_numbers,
            "claim_ids": [c["id"] for c in claims]}


def pickup_latency_s(evidence: list[dict]):
    assigns = [e for e in evidence if e["kind"] == "assign"
               and e["at"] is not None]
    claims = [e for e in evidence if e["kind"] == "claim"
              and e["at"] is not None]
    if not assigns or not claims:
        return None
    return claims[0]["at"] - assigns[0]["at"]


def validate_done(evidence: list[dict], done: dict) -> dict:
    """P1/P6: reject a DONE that evidence does not support.

    ``done`` fields: duplicate_attempts, duplicate_sources,
    acceptance_map {acceptance_id: test/evidence}, overhead
    {latency_ms, requests, token_proxy}, late_pickup_report (bool).
    """
    errors: list[str] = []
    computed = compute_duplicates(evidence)
    if done.get("duplicate_attempts") is None:
        errors.append("missing_duplicate_attempts")
    elif done["duplicate_attempts"] != computed["duplicate_attempts"]:
        errors.append(
            f"duplicate_attempts_mismatch:done="
            f"{done['duplicate_attempts']}:evidence="
            f"{computed['duplicate_attempts']}")
    if not isinstance(done.get("duplicate_sources"), list):
        errors.append("missing_duplicate_sources")
    elif set(done["duplicate_sources"]) != set(
            computed["duplicate_sources"]):
        # F2: declared sources must match evidence exactly (set
        # equality); bogus/missing/extra sources are rejected.
        errors.append(
            f"duplicate_sources_mismatch:done="
            f"{sorted(done['duplicate_sources'])}:evidence="
            f"{sorted(computed['duplicate_sources'])}")
    latency = pickup_latency_s(evidence)
    late_required = latency is not None \
        and latency > LATE_PICKUP_THRESHOLD_S
    has_late = bool(done.get("late_pickup_report")) or any(
        e["has_late_pickup_report"] for e in evidence
        if e["kind"] in ("claim", "done"))
    if late_required and not has_late:
        errors.append(
            f"missing_late_pickup_report:latency_s={latency}")
    acceptance = done.get("acceptance_map")
    if not isinstance(acceptance, dict) or not acceptance:
        errors.append("missing_acceptance_map")
    else:
        for key, value in acceptance.items():
            if not value:
                errors.append(f"acceptance_unmapped:{key}")
    overhead = done.get("overhead")
    if not isinstance(overhead, dict) or not all(
            k in overhead for k in
            ("latency_ms", "requests", "token_proxy")):
        errors.append("missing_overhead_latency_request_token_proxy")
    else:
        # F2: unmeasured overhead (None / non-numeric / negative)
        # is rejected; a DONE may not declare token_proxy unmeasured
        # and still pass the gate.
        for key in ("latency_ms", "requests", "token_proxy"):
            value = overhead[key]
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)) or value < 0:
                errors.append(f"overhead_unmeasured:{key}={value!r}")
    return {"valid": not errors, "errors": errors,
            "computed": computed, "pickup_latency_s": latency,
            "late_pickup_required": late_required}


def process_incidents(evidence: list[dict]) -> list[dict]:
    """P2: process incidents from evidence; correction never closes."""
    incidents = []
    computed = compute_duplicates(evidence)
    if computed["duplicate_attempts"] > 0:
        incidents.append({
            "kind": "duplicate_ping_claim_pr", "status": "open",
            "penalty": True,
            "detail": f"duplicate_attempts="
                      f"{computed['duplicate_attempts']} sources="
                      f"{computed['duplicate_sources']}"})
    latency = pickup_latency_s(evidence)
    if latency is not None and latency > LATE_PICKUP_THRESHOLD_S:
        incidents.append({
            "kind": "late_pickup", "status": "open", "penalty": True,
            "detail": f"pickup_latency_s={latency} > "
                      f"{LATE_PICKUP_THRESHOLD_S}"})
    # DONE declaring a wrong duplicate count is its own incident,
    # even if a later CORRECTION fixes the number (P2).
    for e in evidence:
        if e["kind"] == "done" \
                and e["declared_duplicate_attempts"] is not None \
                and e["declared_duplicate_attempts"] \
                != computed["duplicate_attempts"]:
            incidents.append({
                "kind": "done_wrong_duplicate_count", "status": "open",
                "penalty": True,
                "detail": f"DONE {e['id']} declared "
                          f"{e['declared_duplicate_attempts']}, "
                          f"evidence {computed['duplicate_attempts']}"})
    corrections = [e for e in evidence if e["kind"] == "correction"]
    for incident in incidents:
        incident["correction_posted"] = bool(corrections)
        # P2 core rule: correction fixes numbers, never closes.
        incident["closed_by_correction"] = False
    return incidents


def process_verdict(evidence: list[dict], *,
                    code_verdict: str | None = None) -> dict:
    """P2: code verdict and process verdict are separate axes."""
    incidents = process_incidents(evidence)
    penalty = [i for i in incidents if i["penalty"]]
    return {
        "code_verdict": code_verdict,
        "process_verdict": "FAIL" if penalty else "PASS",
        "incidents": incidents,
        "pilot_status": "FAIL" if penalty else "running",
        "reward_claimable": False if penalty else None,
        "correction_closes_incident": False,
        "note": ("correction fixes numbers only; incident, pilot "
                 "FAIL and penalty stay until root-cause + "
                 "fault-injection replay + policy rollback are "
                 "QA-verified" if penalty else
                 "no process incident in evidence"),
    }


def validate_verdict(verdict: dict) -> dict:
    """P2: a QA verdict must state both axes; no inference allowed."""
    errors = []
    if verdict.get("code_verdict") not in ("PASS", "FAIL"):
        errors.append("missing_code_verdict")
    if verdict.get("process_verdict") not in ("PASS", "FAIL"):
        errors.append("missing_process_verdict")
    if verdict.get("code_verdict") == "PASS" \
            and verdict.get("process_verdict") is None:
        errors.append("code_pass_must_not_imply_process_pass")
    return {"valid": not errors, "errors": errors}


def dry_run_replay() -> dict:
    """P3 replay: the 22-23/12 duplicate-count incident, minimized."""
    evidence = parse_evidence([
        {"id": 1, "created_at_epoch": 0,
         "body": "[Lead] ASSIGN event_id: `e1`"},
        {"id": 2, "created_at_epoch": 931,
         "body": "[Dev-Platform] CLAIM event_id: `e1` "
                 "LATE_PICKUP_REPORT: latency 931s"},
        {"id": 3, "created_at_epoch": 1000,
         "body": "[Dev-Platform] DUPLICATE_NOTE event_id: `e1` "
                 "cron duplicate"},
        {"id": 4, "created_at_epoch": 2000,
         "body": "[Dev-Platform] DONE event_id: `e1` "
                 "duplicate_attempts: 0"},
        {"id": 5, "created_at_epoch": 2100,
         "body": "[Dev-Platform] CORRECTION event_id: `e1` "
                 "duplicate_attempts correct is 1"},
    ], event_id="e1")
    return {
        "validate_done_declaring_0": validate_done(evidence, {
            "duplicate_attempts": 0, "duplicate_sources": [],
            "acceptance_map": {"P1": "test"},
            "overhead": {"latency_ms": 1, "requests": 1,
                         "token_proxy": 1},
            "late_pickup_report": True}),
        "process": process_verdict(evidence, code_verdict="PASS"),
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dry-run", action="store_true",
                   help="replay the duplicate-count incident fixture")
    args = p.parse_args()
    if args.dry_run:
        print(json.dumps(dry_run_replay(), ensure_ascii=False,
                         indent=2, default=str))
        return 0
    p.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
