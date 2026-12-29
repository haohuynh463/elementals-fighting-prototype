#!/usr/bin/env python3
"""Card-0 launch validator (Issue #315, platform-card0-launch-validator).

Pure, mock-only enforcement gate. It never spawns a supervisor, never
enables a unit and never touches the network: it only decides, from
structured evidence supplied by the caller, whether a supervisor launch
may proceed card-0 (preflight) and whether a DONE card_count_routine
claim is proven by approval-history delta (done gate).

Decisions (QA matrix 8170255037):
  exit 0 ALLOW/PASS   - card-0 proven by evidence
  exit 2 REJECT/FAIL  - forbidden input (shell compound, argv drift,
                        unit drift/inactive, history delta > 0)
  exit 3 BLOCKED      - evidence missing (no grant, history unreadable,
                        no user bus); never record card_count_routine 0

Fail-closed: anything malformed, missing or unprovable is not ALLOW.
pending_* is auxiliary only and never decides the card count.
"""
import hashlib
import json
import re
import sys

VALID_MODES = ("hook_cron_only", "systemd_user", "systemd_system",
               "exact_argv_grant")
SHELL_TOKENS = (";", "&&", "||", "|", "&", ">", ">>", "<", "$(", "`",
                "\n", "%0a")
WRAPPER_TOKENS = ("sh -c", "bash -c", "python3 -c", "python -c")


def argv_sha256(argv):
    return hashlib.sha256(
        json.dumps(argv, ensure_ascii=False, separators=(",", ":"))
        .encode("utf-8")).hexdigest()


def _result(decision, exit_code, reason, ev, **extra):
    out = {
        "fixture_id": ev.get("fixture_id"),
        "launch_mode": ev.get("launch_mode"),
        "decision": decision,
        "exit_code": exit_code,
        "reason_code": reason,
        "exact_argv_sha256": extra.pop("exact_argv_sha256", None),
        "unit_sha256": extra.pop("unit_sha256", None),
        "grant_id_hash": extra.pop("grant_id_hash", None),
        "pending_before": ev.get("pending_before"),
        "pending_after": ev.get("pending_after"),
        "card_history_marker_before": ev.get("card_history_marker_before"),
        "card_history_marker_after": ev.get("card_history_marker_after"),
        "card_history_delta": extra.pop("card_history_delta", None),
        "card_count_routine": extra.pop("card_count_routine", None),
        "spawn_count": 0,  # validator never spawns (B12 guard)
        "checked_at": ev.get("checked_at"),
    }
    out.update(extra)
    return out


def _shell_hits(text):
    hits = [t for t in SHELL_TOKENS if t in text]
    hits += [t for t in WRAPPER_TOKENS if t in text]
    return hits


def preflight(ev):
    """Decide whether a supervisor launch may proceed card-0."""
    if not isinstance(ev, dict):
        return _result("BLOCKED", 3, "evidence_not_object", {})
    mode = ev.get("launch_mode")
    command = ev.get("command")  # raw shell string, if caller has one
    argv = ev.get("argv")
    launches = bool(ev.get("launches_supervisor", True))

    if mode not in VALID_MODES:
        return _result("REJECT", 2, "shell_compound_or_model_exec", ev,
                       detail="launch_mode missing/unknown/model_exec")
    if isinstance(command, str) and command.strip():
        hits = _shell_hits(command)
        return _result("REJECT", 2, "shell_compound_or_model_exec", ev,
                       metachar_hits=hits or ["raw_shell_command"],
                       exact_argv_sha256=hashlib.sha256(
                           command.encode("utf-8")).hexdigest())
    if mode == "hook_cron_only":
        if launches:
            return _result("REJECT", 2, "hook_cron_with_supervisor_launch",
                           ev)
        return _result("ALLOW", 0, "hook_cron_only_no_launch", ev)
    if not ev.get("card0_evidence"):
        return _result("REJECT", 2, "card0_evidence_missing", ev)

    if mode == "exact_argv_grant":
        if not isinstance(argv, list) or not argv or not all(
                isinstance(a, str) for a in argv):
            return _result("REJECT", 2, "argv_missing_or_malformed", ev)
        joined = " ".join(argv)
        hits = _shell_hits(joined)
        if hits or any(a.startswith(("FOO=",)) or
                       re.match(r"^[A-Z_][A-Z0-9_]*=", a) for a in argv):
            return _result("REJECT", 2, "shell_compound_or_model_exec", ev,
                           metachar_hits=hits or ["env_assignment"],
                           exact_argv_sha256=argv_sha256(argv))
        if not argv[0].startswith("/"):
            return _result("REJECT", 2, "argv_not_absolute", ev,
                           exact_argv_sha256=argv_sha256(argv))
        grant = ev.get("grant")
        if not isinstance(grant, dict) or not grant.get("grant_id"):
            return _result("BLOCKED", 3, "grant_missing", ev,
                           exact_argv_sha256=argv_sha256(argv))
        gid_hash = hashlib.sha256(
            str(grant["grant_id"]).encode("utf-8")).hexdigest()[:16]
        actual = argv_sha256(argv)
        if grant.get("exact_argv_sha256") != actual:
            return _result("REJECT", 2, "argv_drift_vs_grant", ev,
                           exact_argv_sha256=actual, grant_id_hash=gid_hash,
                           expected_argv_sha256=grant.get(
                               "exact_argv_sha256"))
        if grant.get("revoked"):
            return _result("BLOCKED", 3, "grant_revoked", ev,
                           exact_argv_sha256=actual, grant_id_hash=gid_hash)
        expiry = grant.get("expires_at")
        checked = ev.get("checked_at")
        if not expiry or not checked or str(expiry) <= str(checked):
            return _result("BLOCKED", 3, "grant_expired_or_unproven", ev,
                           exact_argv_sha256=actual, grant_id_hash=gid_hash)
        for field in ("role", "state_dir", "host"):
            if grant.get(field) != ev.get(field):
                return _result("BLOCKED", 3, "grant_scope_mismatch", ev,
                               exact_argv_sha256=actual,
                               grant_id_hash=gid_hash, field=field)
        if ev.get("card_history_marker_before") is None:
            return _result("BLOCKED", 3, "marker_before_missing", ev,
                           exact_argv_sha256=actual, grant_id_hash=gid_hash)
        return _result("ALLOW", 0, "exact_argv_grant_match", ev,
                       exact_argv_sha256=actual, grant_id_hash=gid_hash,
                       state_transition="claimed->running (simulated)")

    # systemd_user / systemd_system
    unit = ev.get("unit")
    if not isinstance(unit, dict) or not unit.get("name"):
        return _result("BLOCKED", 3, "unit_evidence_missing", ev)
    unit_sha = unit.get("unit_sha256")
    exec_start = unit.get("exec_start") or ""
    hits = _shell_hits(exec_start)
    if hits or unit.get("exec_start_post"):
        return _result("REJECT", 2, "unit_execstart_shell_or_drift", ev,
                       unit_sha256=unit_sha, metachar_hits=hits)
    if unit.get("expected_unit_sha256") and \
            unit["expected_unit_sha256"] != unit_sha:
        return _result("REJECT", 2, "unit_sha_drift", ev,
                       unit_sha256=unit_sha)
    if mode == "systemd_user" and not ev.get("user_bus_available"):
        return _result("BLOCKED", 3, "user_bus_unavailable", ev,
                       unit_sha256=unit_sha,
                       bus_evidence=ev.get("bus_evidence"))
    if unit.get("is_active") != "active":
        return _result("REJECT", 2, "unit_inactive", ev,
                       unit_sha256=unit_sha,
                       is_active=unit.get("is_active"))
    if not ev.get("lead_approved"):
        return _result("BLOCKED", 3, "lead_approval_missing", ev,
                       unit_sha256=unit_sha)
    return _result("ALLOW", 0, "systemd_unit_active_argv_match", ev,
                   unit_sha256=unit_sha,
                   state_transition="claimed->running (simulated)")


def done_gate(ev):
    """Validate card_count_routine from approval-history delta only."""
    if not isinstance(ev, dict):
        return _result("BLOCKED", 3, "evidence_not_object", {})
    if ev.get("history_readable") is not True:
        return _result("BLOCKED", 3, "history_unreadable", ev,
                       card_history_marker_after=None)
    before = ev.get("card_history_marker_before")
    after = ev.get("card_history_marker_after")
    if before is None or after is None:
        return _result("BLOCKED", 3, "history_marker_missing", ev)
    if ev.get("history_reads_disagree"):
        return _result("BLOCKED", 3, "history_read_race", ev)
    ids = ev.get("approval_ids_in_window")
    duplicate_ids = []
    if isinstance(ids, list):
        seen = set()
        for i in ids:
            if i in seen:
                duplicate_ids.append(i)
            seen.add(i)
        delta = len(seen)
    else:
        if not isinstance(before, int) or isinstance(before, bool) or \
                not isinstance(after, int) or isinstance(after, bool):
            return _result("BLOCKED", 3, "history_marker_malformed", ev)
        delta = after - before
    if delta < 0:
        return _result("BLOCKED", 3, "history_marker_regressed", ev,
                       card_history_delta=delta)
    claimed = ev.get("claimed_card_count_routine")
    extra = {"duplicate_ids": duplicate_ids} if duplicate_ids else {}
    if delta > 0:
        return _result("FAIL", 2, "card_history_delta_positive", ev,
                       card_history_delta=delta,
                       card_count_routine=delta,
                       claimed_card_count_routine=claimed, **extra)
    pending_after = ev.get("pending_after")
    if isinstance(pending_after, int) and pending_after > 0:
        if not ev.get("pending_source_explained"):
            return _result("BLOCKED", 3, "pending_unexplained", ev,
                           card_history_delta=0)
        return _result("PASS", 0, "done_pass_with_pending_note", ev,
                       card_history_delta=0, card_count_routine=0,
                       state="done_pass_with_pending_note", **extra)
    residual = {}
    if ev.get("dead_again_count"):
        residual = {"residual": "dead_again",
                    "dead_again_count": ev["dead_again_count"],
                    "durability_gate": "separate_not_healthy"}
    return _result("PASS", 0, "card_history_delta_zero", ev,
                   card_history_delta=0, card_count_routine=0,
                   **residual, **extra)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        payload = json.loads(sys.stdin.read())
        kind = payload.get("kind")
        ev = payload.get("evidence") or {}
        if kind == "preflight":
            out = preflight(ev)
        elif kind == "done_gate":
            out = done_gate(ev)
        else:
            out = _result("BLOCKED", 3, "unknown_kind", ev)
    except Exception as exc:  # never traceback: structured BLOCKED
        out = _result("BLOCKED", 3, "validator_input_error", {},
                      error=type(exc).__name__)
    print(json.dumps(out, ensure_ascii=False, sort_keys=True))
    return out["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
