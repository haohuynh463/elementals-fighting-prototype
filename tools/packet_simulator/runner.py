#!/usr/bin/env python3
"""Deterministic packet simulator runner for the frozen 74-vector manifest.

Sources (frozen, do not edit vectors to make a run pass):
  - P0 pack gap-p0-vectors/v1, Issue #141 DONE 7981709851 (41 vectors)
  - P1 pack gap0508-vectors/v1, Issue #141 DONE 7982131604 (33 vectors)
  - Combined manifest, Issue #141 DONE 7982496196 (74 entries)
  - Packet v2 handoff, Issue #141 DONE 7983407939 (acceptance_id order)

The simulator is a pure function of each vector's ``input``: it never reads
``expected``/``assertions`` to decide the outcome. The checker then compares
the simulated outcome and state against the frozen expected/assertions.
No network, no wall clock in the verdict path: ``ms`` in evidence is a
deterministic simulated cost (1 ms per simulated request), ``fake_or_real``
is always ``fake``.

Usage:
  python3 runner.py [--p0 vectors_p0.json] [--p1 vectors_p1.json]
                    [--manifest manifest.json] [--out report.json]
Exit code: 0 when every vector passes, 1 on any fail/invalid input.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

RUNNER_VERSION = "packet-simulator-runner/v1"
REQUIRED_FIELDS = ["vector_id", "fixture_id", "seed", "input", "expected",
                   "assertions", "overhead", "evidence_fields"]
FIXTURE_ORDER = ["SCHEMA", "GAP-01", "GAP-02", "GAP-03", "GAP-04",
                 "GAP-05", "GAP-06", "GAP-07", "GAP-08", "OVERHEAD"]
THRESHOLDS = {"ack": 60, "ping1": 180, "ping2": 240,
              "heartbeat": 300, "silent_unknown": 900}


def canonical_sha256(obj):
    blob = json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


# --- simulator: input -> (outcome, state, simulated_requests) -------------

def sim_gap01(inp):
    reread = inp.get("reread_requests", 0)
    exists = inp.get("backend_state") == "comment-exists"
    state = {"comments_total": 1 if exists else 0,
             "second_post_attempts": 0,
             "reread_requests_max": 3}
    if inp.get("proposed_action") == "blind-repost":
        return "reject-blind-repost", state, min(reread, 3)
    if reread > 3:
        return "fail-closed-unknown-budget-exceed", state, 3
    if exists:
        return "recover-existing-comment", state, reread
    return "blocked-system-no-blind-repost", state, reread


def sim_gap02(inp):
    reread = inp.get("reread_requests", 0)
    state = {"bell_commits_total": 1, "extra_bell_commits": 0,
             "blind_retry": 0}
    if reread > 2:
        return "fail-closed-unknown-budget-exceed", state, 2
    if (inp.get("loser_reread_event_match")
            and inp.get("loser_reread_milestone") == inp.get("winner_milestone")):
        return "treat-as-existing", state, reread
    return "fail-closed-unknown", state, reread


def sim_gap03(inp):
    if "claim_ts_s" in inp and "ping_ts_s" in inp:
        if inp["claim_ts_s"] <= inp["ping_ts_s"]:
            return ("ping_suppressed",
                    {"tie_break": "claim_ts<=ping_ts"}, 0)
        return ("ping_stands_late_pickup_report_required",
                {"tie_break": "claim_ts>ping_ts"}, 0)
    threshold = inp["threshold"]
    elapsed = inp["elapsed_s"]
    limit = THRESHOLDS[threshold]
    state = {"comparison": "deadline-inclusive/trigger-gte"}
    if threshold == "ack":
        verdict = "on_time" if elapsed <= limit else "late"
        if "proposed_verdict" in inp:
            state = {"correct_verdict": verdict}
            if inp["proposed_verdict"] != verdict:
                return "reject-wrong-boundary-verdict", state, 0
            return verdict, state, 0
        return verdict, state, 0
    if threshold == "ping1":
        return ("ping_not_due" if elapsed < limit
                else "ping_due_if_no_claim"), state, 0
    if threshold == "ping2":
        return ("ping2_not_due" if elapsed < limit
                else "ping2_due_if_no_claim"), state, 0
    if threshold == "heartbeat":
        if elapsed < limit:
            return "heartbeat_not_due", state, 0
        if elapsed == limit:
            return "heartbeat_due", state, 0
        return "heartbeat_overdue_if_none", state, 0
    # silent_unknown
    return ("not_silent_unknown" if elapsed < limit
            else "silent_unknown_if_no_trace"), state, 0


def sim_gap04(inp):
    roles = inp.get("roles", [])
    claims = inp.get("claims_s", {})
    ping_count = {role: (0 if role in claims else 1) for role in roles}
    event_ids = list((inp.get("event_ids") or {}).values())
    if len(event_ids) != len(set(event_ids)):
        return ("fail-closed-unknown-duplicate-event-id",
                {"expectation_key": "event_id"}, 0)
    state = {"ping_count": ping_count, "expectation_key": "event_id",
             "done_suppresses_other_roles": False,
             "status_seq_change_resets_expectation": False}
    if inp.get("proposed_action") == "suppress-gameplay-ping-because-qa-done":
        return "reject-cross-role-suppression", state, 0
    if any(ping_count.values()):
        return "ping-each-silent-role-at-own-deadline", state, 0
    return "no-ping-all-claimed", state, 0


def sim_overhead(inp):
    state = {"on_budget_exceed": "fail-closed-unknown"}
    if "metric" in inp:  # TV-OH-*: single metric against its limit
        exceed = inp["value"] > inp["limit"]
        return ("fail-closed-unknown-budget-exceed" if exceed
                else "within-budget"), state, 0
    # TV-OVERHEAD-*: phase request/ms budgets
    budgets = {"pre-ping": (3, 5000), "ingest": (3, None)}
    req_max, ms_max = budgets[inp["phase"]]
    state = {"requests_max": req_max}
    if ms_max is not None:
        state["ms_max"] = ms_max
    exceed = inp.get("requests", 0) > req_max or (
        ms_max is not None and inp.get("ms", 0) > ms_max)
    return ("fail-closed-unknown-budget-exceed" if exceed
            else "within-budget"), state, 0


def sim_schema(inp, pack_fixtures):
    if "vector_missing_field" in inp:
        return ("reject-invalid-vector",
                {"required_fields": REQUIRED_FIELDS, "validator_exit": 1}, 0)
    fixture = inp.get("fixture_id_input") or inp.get("fixture_id")
    if fixture not in pack_fixtures:
        return ("reject-unknown-fixture",
                {"known_fixtures": sorted(pack_fixtures),
                 "validator_exit": 1}, 0)
    return "accept-valid-vector", {"validator_exit": 0}, 0


def sim_gap05(inp):
    trace = inp.get("trace", "")
    if inp.get("ingest_requests", 0) > 3:
        return ("fail-closed-unknown-budget-exceed",
                {"ack_pings": 0, "ingest_requests_max": 3,
                 "state": "unknown"}, 3)
    if inp.get("proposed_action") == "ping-ack-again":
        return ("reject-ack-reping-on-mutated-trace",
                {"ack_pings": 0, "suppressed_reason": "trace-mutated"}, 1)
    if inp.get("proposed_action") == "create-replacement-claim":
        return ("reject-replacement-claim",
                {"comments_total_delta": 0, "replacement_claims": 0}, 1)
    if trace == "claim-edited-marker-and-event-kept":
        return ("trace-intact-normal-ingest",
                {"ack_pings": 0, "state": "working",
                 "suppressed_reason": None}, 1)
    if trace == "done-comment-deleted":
        return ("trace-mutated-keep-done-no-reping",
                {"ack_pings": 0, "done_pings": 0, "replacement_claims": 0,
                 "suppressed_reason": "trace-mutated"}, 1)
    if trace == "claim-deleted" and not inp.get("state_comment_id_known"):
        return ("trace-mutated-unknown-fail-closed",
                {"ack_pings": 0, "replacement_claims": 0, "state": "unknown",
                 "suppressed_reason": "trace-mutated"}, 1)
    return ("trace-mutated-suppress-ack-ping",
            {"ack_pings": 0, "replacement_claims": 0,
             "state": "unknown-trace-mutated",
             "suppressed_reason": "trace-mutated"}, 1)


def sim_gap06(inp):
    if inp.get("ingest_requests", 0) > 3:
        return ("fail-closed-unknown-budget-exceed",
                {"claims": 0, "idle_conclusions": 0,
                 "ingest_requests_max": 3}, 3)
    if inp.get("proposed_action") == "conclude-idle":
        return "reject-idle-on-parse-error", {"idle_conclusions": 0}, 1
    if inp.get("proposed_action") == "claim-status-event":
        return ("reject-claim-wrong-event",
                {"claim_event_id": None, "claims": 0}, 1)
    if (inp.get("status") == "event-id-mismatch-assign"
            or inp.get("assign_comment_found") is False):
        return ("blocked-system-parse-evidence",
                {"blocked_system": 1, "claims": 0, "idle_conclusions": 0}, 1)
    return ("no-idle-claim-from-assign",
            {"claim_event_id": inp.get("assign_comment_event_id"),
             "claims": 1, "idle_conclusions": 0}, 1)


def sim_gap07(inp):
    if "runs" in inp:
        buckets = {(r["version"], r["checksum"]) for r in inp["runs"]}
        counted = sum(1 for r in inp["runs"]
                      if r["checksum"] == "canonical")
        return ("separate-verdicts-by-version",
                {"pilot_samples_counted": counted,
                 "verdict_buckets": len(buckets)}, 0)
    if inp.get("proposed_action") == "pool-pilot-samples":
        checksums = inp.get("checksums", [])
        return ("reject-pooling-across-checksums",
                {"pilot_samples_counted": checksums.count("canonical"),
                 "verdict_buckets": len(set(checksums))}, 0)
    if inp.get("helper_version") is None and "helper_version" in inp:
        return ("reject-count-without-version-evidence",
                {"pilot_samples_counted": 0, "version_recorded": False}, 0)
    if inp.get("checksum") is None:
        return ("exclude-pilot-sample-checksum-missing",
                {"checksum_recorded": False, "pilot_samples_counted": 0}, 0)
    if inp.get("checksum") != inp.get("canonical_checksum"):
        return ("exclude-pilot-sample-version-skew",
                {"pilot_samples_counted": 0,
                 "verdict_bucket": inp.get("checksum")}, 0)
    return ("count-pilot-sample",
            {"checksum_recorded": True, "pilot_samples_counted": 1,
             "version_recorded": True}, 0)


def sim_gap08(inp):
    base = {"claims_effective": 1, "second_claims": 0}
    if inp.get("proposed_action") == "post-second-claim":
        return "reject-second-claim-on-resume", base, 0
    if inp.get("decision_id") is None:
        return ("stay-blocked-no-decision",
                {**base, "state_after": "blocked"}, 0)
    if "heartbeat_check_at_s" in inp:
        age = inp["heartbeat_check_at_s"] - inp["resume_at_s"]
        return ("heartbeat-from-resume",
                {"ack_ping_rearm": False, "heartbeat_age_s": age,
                 "heartbeat_due": age >= THRESHOLDS["heartbeat"]}, 0)
    if "ack_elapsed_at_resume_s" in inp:
        return ("no-ack-rearm-on-resume",
                {"ack_ping_rearm": False, "ack_pings_after_resume": 0}, 0)
    if inp.get("new_deadline_s") is not None:
        if inp.get("decision_states_new_deadline") is False:
            return ("reject-deadline-change-not-in-decision",
                    {**base, "deadline_s": inp["original_deadline_s"],
                     "state_after": "working"}, 0)
        return ("resume-same-claim-new-deadline-from-decision",
                {**base, "ack_ping_rearm": False,
                 "deadline_s": inp["new_deadline_s"],
                 "state_after": "working"}, 0)
    return ("resume-same-claim-original-deadline",
            {**base, "ack_ping_rearm": False,
             "deadline_s": inp["original_deadline_s"],
             "state_after": "working"}, 0)


SIMULATORS = {
    "GAP-01": lambda inp, _pf: sim_gap01(inp),
    "GAP-02": lambda inp, _pf: sim_gap02(inp),
    "GAP-03": lambda inp, _pf: sim_gap03(inp),
    "GAP-04": lambda inp, _pf: sim_gap04(inp),
    "GAP-05": lambda inp, _pf: sim_gap05(inp),
    "GAP-06": lambda inp, _pf: sim_gap06(inp),
    "GAP-07": lambda inp, _pf: sim_gap07(inp),
    "GAP-08": lambda inp, _pf: sim_gap08(inp),
    "OVERHEAD": lambda inp, _pf: sim_overhead(inp),
    "SCHEMA": sim_schema,
}


def validate_vector(vector, pack_fixtures):
    """Return list of schema errors; empty means the vector is runnable."""
    errors = []
    for field in REQUIRED_FIELDS:
        if field not in vector:
            errors.append(f"missing field: {field}")
    if errors:
        return errors
    if vector["fixture_id"] not in pack_fixtures:
        errors.append(f"unknown fixture: {vector['fixture_id']}")
    return errors


def run_vector(vector, pack_fixtures):
    errors = validate_vector(vector, pack_fixtures)
    if errors:
        return {"vector_id": vector.get("vector_id"),
                "fixture_id": vector.get("fixture_id"),
                "kind": vector.get("kind"),
                "expected": vector.get("expected"), "actual": None,
                "pass": False, "first_failure": "; ".join(errors),
                "assertions_checked": {}, "evidence": {
                    "requests": 0, "ms": 0, "fake_or_real": "fake",
                    "verdict": "INVALID"}}
    outcome, state, requests = SIMULATORS[vector["fixture_id"]](
        vector["input"], pack_fixtures)
    failures = []
    if outcome != vector["expected"]:
        failures.append(
            f"outcome: expected {vector['expected']!r}, got {outcome!r}")
    checked = {}
    for key, want in sorted(vector["assertions"].items()):
        got = state.get(key, "<missing>")
        checked[key] = {"expected": want, "actual": got,
                        "pass": got == want}
        if got != want:
            failures.append(f"assertion {key}: expected {want!r}, got {got!r}")
    overhead_max = vector["overhead"].get("real_requests_max")
    if overhead_max is not None and requests > overhead_max:
        failures.append(
            f"overhead: {requests} simulated requests > max {overhead_max}")
    passed = not failures
    return {"vector_id": vector["vector_id"],
            "fixture_id": vector["fixture_id"], "kind": vector["kind"],
            "seed": vector["seed"], "expected": vector["expected"],
            "actual": outcome, "pass": passed,
            "first_failure": failures[0] if failures else None,
            "assertions_checked": checked,
            "evidence": {"requests": requests, "ms": requests,
                         "fake_or_real": "fake",
                         "verdict": "PASS" if passed else "FAIL"}}


def acceptance_ids(manifest):
    """Packet v2 order: P0 before P1, fixture order, vector_id ascending."""
    entries = sorted(
        manifest["entries"],
        key=lambda e: (0 if e["priority"] == "P0" else 1,
                       FIXTURE_ORDER.index(e["fixture_id"]),
                       e["vector_id"]))
    ids, counters = {}, {"P0": 0, "P1": 0}
    for entry in entries:
        counters[entry["priority"]] += 1
        ids[entry["vector_id"]] = (
            f"HP-VEC74-{entry['priority']}-{counters[entry['priority']]:02d}")
    return ids


def run_all(p0, p1, manifest):
    packs = [("P0", p0), ("P1", p1)]
    manifest_by_id = {e["vector_id"]: e for e in manifest["entries"]}
    accept = acceptance_ids(manifest)
    results, seen = [], set()
    for priority, pack in packs:
        pack_fixtures = {v["fixture_id"] for v in pack["vectors"]}
        for vector in pack["vectors"]:
            result = run_vector(vector, pack_fixtures)
            result["priority"] = priority
            result["acceptance_id"] = accept.get(vector["vector_id"])
            entry = manifest_by_id.get(vector["vector_id"])
            if entry is None:
                result["pass"] = False
                result["first_failure"] = (
                    result["first_failure"] or "vector missing from manifest")
            elif entry["acceptance_expected"] != vector["expected"]:
                result["pass"] = False
                result["first_failure"] = (
                    result["first_failure"]
                    or "manifest acceptance_expected != pack expected")
            seen.add(vector["vector_id"])
            results.append(result)
    missing = sorted(set(manifest_by_id) - seen)
    results.sort(key=lambda r: (0 if r["priority"] == "P0" else 1,
                                FIXTURE_ORDER.index(r["fixture_id"]),
                                r["vector_id"]))
    passed = sum(1 for r in results if r["pass"])
    return {
        "runner_version": RUNNER_VERSION,
        "pack_sha256_canonical": {
            "gap-p0-vectors/v1": canonical_sha256(p0),
            "gap0508-vectors/v1": canonical_sha256(p1)},
        "manifest_entries_sha256_canonical": canonical_sha256(
            manifest["entries"]),
        "total": len(results), "pass": passed,
        "fail": len(results) - passed,
        "manifest_missing_vectors": missing,
        "results": results,
    }


def main(argv=None):
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--p0", default=str(here / "vectors_p0.json"))
    parser.add_argument("--p1", default=str(here / "vectors_p1.json"))
    parser.add_argument("--manifest", default=str(here / "manifest.json"))
    parser.add_argument("--out", default=None,
                        help="also write the JSON report to this path")
    args = parser.parse_args(argv)
    try:
        p0 = json.loads(Path(args.p0).read_text(encoding="utf-8"))
        p1 = json.loads(Path(args.p1).read_text(encoding="utf-8"))
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"verdict": "INVALID", "error": str(exc)}))
        return 1
    report = run_all(p0, p1, manifest)
    text = json.dumps(report, indent=1, sort_keys=True, ensure_ascii=False)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    ok = (report["fail"] == 0 and report["total"] == 74
          and not report["manifest_missing_vectors"])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
