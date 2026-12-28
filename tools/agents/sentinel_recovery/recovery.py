#!/usr/bin/env python3
"""Sentinel reboot / dead-man recovery gate (Issue #259).

Fail-closed validator for per-role wake/recovery evidence. It answers one
machine question: may this role's cron fallback be disabled yet? The answer
is yes only with a real reboot canary on record:

* Sentinel autostarted after the reboot (started_at >= reboot_at), with
  no reboot/boot/started/chain timestamp in the future vs evaluated_at,
* the heartbeat/ledger chain shows a reboot-bound start -> ... -> exit
  (at or before reboot_at) -> next start exactly at started_at, with
  no abnormal gap,
* the request names the expected role and fence and a non-null
  dead-man owner (required for disable-cron-fallback),
* a real event was picked up within 60 seconds,
* duplicate_attempts == 0, missed_events == 0, card_count_routine == 0.

Missing evidence is reported as ``unknown`` and never counts as PASS;
malformed evidence is rejected with a one-line JSON error and a stable
error code. The validator is read-only: validate/dry-run perform zero
writes and never read or emit secrets/tokens.

It also computes the dead-man escalation decision for an overdue ACK
(none / ping / escalate / suppressed_duplicate) from machine-readable
state, deduped by event_id. Computing a decision does not send anything;
the external (outside-VM) dead-man wiring is a documented residual, see
docs/agents/sentinel-reboot-deadman.md. GitHub remains the source of truth.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

SCHEMA_VERSION = 1
ROLES = ("Dev-Gameplay", "Dev-Presentation", "Dev-Platform", "QA",
         "Character/Content")
MAX_PICKUP_SECONDS = 60
MAX_CHAIN_GAP_SECONDS = 300
MAX_HEARTBEAT_AGE_SECONDS = 300
MAX_HOOK_POLL_AGE_SECONDS = 180
MAX_INPUT_BYTES = 1_000_000

TOP_KEYS = {"schema_version", "role", "fence", "evaluated_at",
            "cron_fallback", "hook", "sentinel", "canary", "ack",
            "deadman"}
CRON_KEYS = {"enabled", "interval_minutes", "last_run_at", "next_run_at"}
HOOK_KEYS = {"enabled", "interval_seconds", "last_poll_at"}
SENTINEL_KEYS = {"autostart_after_boot", "boot_at", "started_at",
                 "last_heartbeat_at", "chain"}
CHAIN_KEYS = {"kind", "at"}
CHAIN_KINDS = ("start", "heartbeat", "exit")
CANARY_KEYS = {"reboot_at", "event_id", "pickup_seconds",
               "duplicate_attempts", "missed_events", "card_count_routine"}
ACK_KEYS = {"event_id", "assigned_at", "ack_at", "ping_count",
            "escalation_count", "last_escalated_event_id"}
DEADMAN_KEYS = {"external_wired", "owner", "ack_threshold_seconds",
                "ping_interval_seconds", "max_pings", "max_escalations"}


class Malformed(Exception):
    """Evidence is malformed; carries a stable machine error code."""

    def __init__(self, code, detail=""):
        super().__init__(code)
        self.code = code
        self.detail = detail


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _exact_keys(obj, keys, where):
    if not isinstance(obj, dict):
        raise Malformed("not_an_object", where)
    if set(obj) != keys:
        raise Malformed(
            "exact_keys",
            "%s missing=%s extra=%s" % (
                where, sorted(keys - set(obj)), sorted(set(obj) - keys)))


def _parse_ts(value, where):
    """ISO-8601 timestamp with explicit timezone, or None (unknown)."""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise Malformed("bad_timestamp", where)
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise Malformed("bad_timestamp", where)
    if parsed.tzinfo is None:
        raise Malformed("naive_timestamp", where)
    return parsed.astimezone(timezone.utc)


def _opt_bool(value, where):
    if value is not None and not isinstance(value, bool):
        raise Malformed("bad_bool", where)
    return value


def _opt_nonneg_int(value, where):
    if value is not None and (not _is_int(value) or value < 0):
        raise Malformed("bad_nonneg_int", where)
    return value


def _pos_int(value, where):
    if not _is_int(value) or value <= 0:
        raise Malformed("bad_pos_int", where)
    return value


def _opt_str(value, where):
    if value is not None and (not isinstance(value, str)
                              or not value.strip()):
        raise Malformed("bad_string", where)
    return value


def validate_shape(evidence):
    """Raise Malformed on any structural/type violation. Returns evidence."""
    _exact_keys(evidence, TOP_KEYS, "evidence")
    if not _is_int(evidence["schema_version"]) or \
            evidence["schema_version"] != SCHEMA_VERSION:
        raise Malformed("bad_schema_version", "schema_version")
    if evidence["role"] not in ROLES:
        raise Malformed("bad_role", "role")
    if not _is_int(evidence["fence"]) or evidence["fence"] < 1:
        raise Malformed("bad_fence", "fence")
    if _parse_ts(evidence["evaluated_at"], "evaluated_at") is None:
        raise Malformed("bad_timestamp", "evaluated_at")

    cron = evidence["cron_fallback"]
    _exact_keys(cron, CRON_KEYS, "cron_fallback")
    _opt_bool(cron["enabled"], "cron_fallback.enabled")
    if cron["interval_minutes"] is not None:
        _pos_int(cron["interval_minutes"], "cron_fallback.interval_minutes")
    _parse_ts(cron["last_run_at"], "cron_fallback.last_run_at")
    _parse_ts(cron["next_run_at"], "cron_fallback.next_run_at")

    hook = evidence["hook"]
    _exact_keys(hook, HOOK_KEYS, "hook")
    _opt_bool(hook["enabled"], "hook.enabled")
    if hook["interval_seconds"] is not None:
        _pos_int(hook["interval_seconds"], "hook.interval_seconds")
    _parse_ts(hook["last_poll_at"], "hook.last_poll_at")

    sentinel = evidence["sentinel"]
    _exact_keys(sentinel, SENTINEL_KEYS, "sentinel")
    _opt_bool(sentinel["autostart_after_boot"],
              "sentinel.autostart_after_boot")
    _parse_ts(sentinel["boot_at"], "sentinel.boot_at")
    _parse_ts(sentinel["started_at"], "sentinel.started_at")
    _parse_ts(sentinel["last_heartbeat_at"], "sentinel.last_heartbeat_at")
    chain = sentinel["chain"]
    if chain is not None:
        if not isinstance(chain, list):
            raise Malformed("bad_chain", "sentinel.chain")
        previous = None
        for index, entry in enumerate(chain):
            where = "sentinel.chain[%d]" % index
            _exact_keys(entry, CHAIN_KEYS, where)
            if entry["kind"] not in CHAIN_KINDS:
                raise Malformed("bad_chain_kind", where)
            at = _parse_ts(entry["at"], where + ".at")
            if at is None:
                raise Malformed("bad_timestamp", where + ".at")
            if previous is not None and at < previous:
                raise Malformed("chain_not_monotonic", where)
            previous = at

    canary = evidence["canary"]
    if canary is not None:
        _exact_keys(canary, CANARY_KEYS, "canary")
        _parse_ts(canary["reboot_at"], "canary.reboot_at")
        _opt_str(canary["event_id"], "canary.event_id")
        _opt_nonneg_int(canary["pickup_seconds"], "canary.pickup_seconds")
        _opt_nonneg_int(canary["duplicate_attempts"],
                        "canary.duplicate_attempts")
        _opt_nonneg_int(canary["missed_events"], "canary.missed_events")
        _opt_nonneg_int(canary["card_count_routine"],
                        "canary.card_count_routine")

    ack = evidence["ack"]
    if ack is not None:
        _exact_keys(ack, ACK_KEYS, "ack")
        _opt_str(ack["event_id"], "ack.event_id")
        _parse_ts(ack["assigned_at"], "ack.assigned_at")
        _parse_ts(ack["ack_at"], "ack.ack_at")
        _opt_nonneg_int(ack["ping_count"], "ack.ping_count")
        _opt_nonneg_int(ack["escalation_count"], "ack.escalation_count")
        _opt_str(ack["last_escalated_event_id"],
                 "ack.last_escalated_event_id")

    deadman = evidence["deadman"]
    _exact_keys(deadman, DEADMAN_KEYS, "deadman")
    if not isinstance(deadman["external_wired"], bool):
        raise Malformed("bad_bool", "deadman.external_wired")
    _opt_str(deadman["owner"], "deadman.owner")
    _pos_int(deadman["ack_threshold_seconds"],
             "deadman.ack_threshold_seconds")
    _pos_int(deadman["ping_interval_seconds"],
             "deadman.ping_interval_seconds")
    _opt_nonneg_int(deadman["max_pings"], "deadman.max_pings")
    _opt_nonneg_int(deadman["max_escalations"], "deadman.max_escalations")
    if deadman["max_pings"] is None or deadman["max_escalations"] is None:
        raise Malformed("bad_nonneg_int", "deadman.max_*")
    return evidence


def _check(checks, name, status, detail):
    checks.append({"name": name, "status": status, "detail": detail})


def _age_seconds(now, then):
    return (now - then).total_seconds()


def evaluate(evidence, expected_role=None, expected_fence=None,
             request="validate"):
    """Return the gate decision dict. Pure and zero-write."""
    validate_shape(evidence)
    if request not in ("validate", "disable-cron-fallback"):
        raise Malformed("bad_request", str(request))
    now = _parse_ts(evidence["evaluated_at"], "evaluated_at")
    checks = []

    # Fail-closed binding (Lead decision, QA FAIL PR #303 seam 5): a
    # disable-cron-fallback request must name the expected role and fence
    # and carry a non-null dead-man owner. Missing binding is unknown
    # evidence, never an implicit match, and never allows disabling.
    if expected_role is not None:
        _check(checks, "role_match",
               "pass" if evidence["role"] == expected_role else "fail",
               "role=%s expected=%s" % (evidence["role"], expected_role))
    elif request == "disable-cron-fallback":
        _check(checks, "role_match", "unknown",
               "expected_role (--expected-role) is required for "
               "disable-cron-fallback")
    if expected_fence is not None:
        _check(checks, "fence_match",
               "pass" if evidence["fence"] == expected_fence else "fail",
               "fence=%s expected=%s" % (evidence["fence"], expected_fence))
    elif request == "disable-cron-fallback":
        _check(checks, "fence_match", "unknown",
               "expected_fence (--expected-fence) is required for "
               "disable-cron-fallback")
    if evidence["deadman"]["owner"] is None:
        _check(checks, "deadman_owner", "unknown",
               "deadman.owner is null; a named owner is required")
    else:
        _check(checks, "deadman_owner", "pass",
               "owner=%s" % evidence["deadman"]["owner"])

    cron = evidence["cron_fallback"]
    if cron["enabled"] is None:
        _check(checks, "cron_fallback_known", "unknown",
               "cron_fallback.enabled is null")
    elif cron["enabled"]:
        _check(checks, "cron_fallback_known", "pass",
               "cron fallback enabled")
    else:
        # Disabled is only acceptable after a passing canary (checked
        # below); record it now, the canary verdict decides the gate.
        _check(checks, "cron_fallback_known", "pass",
               "cron fallback already disabled; canary must pass")

    hook = evidence["hook"]
    if hook["enabled"] is None or hook["last_poll_at"] is None:
        _check(checks, "hook_alive", "unknown",
               "hook enabled/last_poll_at missing")
    elif not hook["enabled"]:
        _check(checks, "hook_alive", "fail", "hook disabled")
    else:
        age = _age_seconds(now, _parse_ts(hook["last_poll_at"], "hook"))
        _check(checks, "hook_alive",
               "pass" if 0 <= age <= MAX_HOOK_POLL_AGE_SECONDS else "fail",
               "hook poll age %.0fs (max %ds)" % (
                   age, MAX_HOOK_POLL_AGE_SECONDS))

    sentinel = evidence["sentinel"]
    canary = evidence["canary"]
    if canary is None:
        _check(checks, "reboot_canary", "unknown",
               "no reboot canary evidence")
    else:
        reboot_at = _parse_ts(canary["reboot_at"], "canary.reboot_at")
        started_at = _parse_ts(sentinel["started_at"], "sentinel.started_at")
        boot_at = _parse_ts(sentinel["boot_at"], "sentinel.boot_at")
        if (reboot_at is None or started_at is None
                or sentinel["autostart_after_boot"] is None):
            _check(checks, "sentinel_autostart", "unknown",
                   "reboot_at/started_at/autostart_after_boot missing")
        elif not sentinel["autostart_after_boot"]:
            _check(checks, "sentinel_autostart", "fail",
                   "sentinel did not autostart after boot")
        elif reboot_at > now or started_at > now or (
                boot_at is not None and boot_at > now):
            _check(checks, "sentinel_autostart", "fail",
                   "reboot_at/boot_at/started_at in the future vs "
                   "evaluated_at")
        elif started_at < reboot_at or (
                boot_at is not None and started_at < boot_at):
            _check(checks, "sentinel_autostart", "fail",
                   "sentinel started before reboot/boot")
        else:
            _check(checks, "sentinel_autostart", "pass",
                   "sentinel autostarted after reboot")

        chain = sentinel["chain"]
        if not chain:
            _check(checks, "heartbeat_chain", "unknown",
                   "heartbeat/ledger chain missing or empty")
        else:
            kinds = [entry["kind"] for entry in chain]
            times = [_parse_ts(entry["at"], "chain") for entry in chain]
            gaps = [(b - a).total_seconds()
                    for a, b in zip(times, times[1:])]
            # The cycle must be bound to this reboot: a start and an
            # exit at or before reboot_at, then the next start at or
            # after reboot_at and exactly at sentinel.started_at. An
            # ancient (e.g. 2020) or unrelated chain never counts, and
            # no chain timestamp may lie in the future.
            reboot_at = _parse_ts(canary["reboot_at"], "canary.reboot_at")
            started_at = _parse_ts(sentinel["started_at"],
                                   "sentinel.started_at")
            has_cycle = False
            if reboot_at is not None and started_at is not None:
                for i in range(len(kinds)):
                    if kinds[i] != "start" or times[i] > reboot_at:
                        continue
                    for j in range(i + 1, len(kinds)):
                        if kinds[j] != "exit" or times[j] > reboot_at:
                            continue
                        for k in range(j + 1, len(kinds)):
                            if kinds[k] == "start" and \
                                    times[k] >= reboot_at and \
                                    times[k] == started_at:
                                has_cycle = True
            if any(at > now for at in times):
                _check(checks, "heartbeat_chain", "fail",
                       "chain timestamp in the future vs evaluated_at")
            elif reboot_at is None or started_at is None:
                _check(checks, "heartbeat_chain", "unknown",
                       "reboot_at/started_at missing; chain cannot be "
                       "bound to the reboot")
            elif not has_cycle:
                _check(checks, "heartbeat_chain", "fail",
                       "chain lacks a reboot-bound start -> exit -> "
                       "next start at started_at")
            elif gaps and max(gaps) > MAX_CHAIN_GAP_SECONDS:
                _check(checks, "heartbeat_chain", "fail",
                       "abnormal chain gap %.0fs (max %ds)" % (
                           max(gaps), MAX_CHAIN_GAP_SECONDS))
            else:
                _check(checks, "heartbeat_chain", "pass",
                       "start->exit->next-start, max gap %.0fs" % (
                           max(gaps) if gaps else 0))

        if canary["event_id"] is None or canary["pickup_seconds"] is None:
            _check(checks, "canary_pickup", "unknown",
                   "canary event_id/pickup_seconds missing")
        else:
            _check(checks, "canary_pickup",
                   "pass" if canary["pickup_seconds"] <= MAX_PICKUP_SECONDS
                   else "fail",
                   "pickup %ds (max %ds) event %s" % (
                       canary["pickup_seconds"], MAX_PICKUP_SECONDS,
                       canary["event_id"]))
        for field in ("duplicate_attempts", "missed_events",
                      "card_count_routine"):
            value = canary[field]
            if value is None:
                _check(checks, "canary_" + field, "unknown",
                       field + " missing")
            else:
                _check(checks, "canary_" + field,
                       "pass" if value == 0 else "fail",
                       "%s=%d (must be 0)" % (field, value))

    last_hb = _parse_ts(sentinel["last_heartbeat_at"], "sentinel")
    if last_hb is None:
        _check(checks, "sentinel_heartbeat_fresh", "unknown",
               "last_heartbeat_at missing")
    else:
        age = _age_seconds(now, last_hb)
        _check(checks, "sentinel_heartbeat_fresh",
               "pass" if 0 <= age <= MAX_HEARTBEAT_AGE_SECONDS else "fail",
               "heartbeat age %.0fs (max %ds)" % (
                   age, MAX_HEARTBEAT_AGE_SECONDS))

    canary_names = {"sentinel_autostart", "heartbeat_chain", "canary_pickup",
                    "canary_duplicate_attempts", "canary_missed_events",
                    "canary_card_count_routine", "reboot_canary"}
    canary_checks = [c for c in checks if c["name"] in canary_names]
    canary_pass = bool(canary_checks) and all(
        c["status"] == "pass" for c in canary_checks)

    if cron["enabled"] is False and not canary_pass:
        _check(checks, "cron_disabled_without_canary", "fail",
               "cron fallback disabled before reboot canary passed")

    if any(c["status"] == "fail" for c in checks):
        status = "fail"
    elif any(c["status"] == "unknown" for c in checks):
        status = "unknown"
    else:
        status = "pass"
    # Fail-closed: disabling cron needs the canary AND every other check
    # (role/fence, hook alive, fresh sentinel heartbeat) passing now,
    # plus the explicit role/fence/owner binding -- even on a plain
    # validate, allow is never true without that binding.
    binding_ok = (
        expected_role is not None
        and evidence["role"] == expected_role
        and expected_fence is not None
        and evidence["fence"] == expected_fence
        and evidence["deadman"]["owner"] is not None)
    allow_disable = canary_pass and status == "pass" and binding_ok

    return {
        "status": status,
        "role": evidence["role"],
        "fence": evidence["fence"],
        "request": request,
        "allow_disable_cron_fallback": allow_disable,
        "canary_pass": canary_pass,
        "checks": checks,
        "deadman": escalation_decision(evidence),
    }


def escalation_decision(evidence):
    """Dead-man ACK escalation decision; pure, sends nothing.

    State machine per event_id: ACK present -> none. Age <= threshold ->
    none. Then ping (at most max_pings, one per ping_interval), then
    escalate at most max_escalations; a replay for an already-escalated
    event_id is suppressed_duplicate. Unknown ACK state never escalates
    blindly: it reports action=unknown so a human/Lead checks GitHub,
    which stays the source of truth.
    """
    validate_shape(evidence)
    deadman = evidence["deadman"]
    base = {"external_wired": deadman["external_wired"],
            "owner": deadman["owner"]}
    ack = evidence["ack"]
    if ack is None or ack["event_id"] is None or ack["assigned_at"] is None:
        return dict(base, action="unknown",
                    detail="ack state missing; check GitHub")
    if ack["ack_at"] is not None:
        return dict(base, action="none", event_id=ack["event_id"],
                    detail="ack present")
    now = _parse_ts(evidence["evaluated_at"], "evaluated_at")
    age = _age_seconds(now, _parse_ts(ack["assigned_at"], "ack"))
    if age < 0:
        return dict(base, action="unknown", event_id=ack["event_id"],
                    detail="assigned_at in the future")
    if age <= deadman["ack_threshold_seconds"]:
        return dict(base, action="none", event_id=ack["event_id"],
                    detail="ack age %.0fs within threshold" % age)
    if ack["ping_count"] is None or ack["escalation_count"] is None:
        # Null counts are missing evidence, never an implicit zero:
        # pinging/escalating blind could duplicate an earlier action.
        return dict(base, action="unknown", event_id=ack["event_id"],
                    detail="ack ping_count/escalation_count missing; "
                           "check GitHub")
    ping_count = ack["ping_count"]
    escalation_count = ack["escalation_count"]
    pings_due = int((age - deadman["ack_threshold_seconds"])
                    // deadman["ping_interval_seconds"]) + 1
    if ping_count < min(pings_due, deadman["max_pings"]):
        return dict(base, action="ping", event_id=ack["event_id"],
                    detail="ack overdue %.0fs; ping %d/%d" % (
                        age, ping_count + 1, deadman["max_pings"]))
    if ack["last_escalated_event_id"] == ack["event_id"] or \
            escalation_count >= deadman["max_escalations"]:
        return dict(base, action="suppressed_duplicate",
                    event_id=ack["event_id"],
                    detail="already escalated for this event_id")
    return dict(base, action="escalate", event_id=ack["event_id"],
                detail="ack overdue %.0fs after %d pings; escalate via "
                       "Muse Connection, GitHub stays source of truth"
                       % (age, ping_count))


def _reject_constant(value):
    raise Malformed("non_finite_number", value)


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise Malformed("duplicate_key", key)
        obj[key] = value
    return obj


def load_evidence(path):
    if os.path.islink(path):
        raise Malformed("symlink_input", path)
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        raise Malformed("input_unreadable", str(exc))
    if size > MAX_INPUT_BYTES:
        raise Malformed("input_too_large", str(size))
    try:
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except UnicodeDecodeError as exc:
        raise Malformed("invalid_utf8", str(exc))
    except OSError as exc:
        raise Malformed("input_unreadable", str(exc))
    try:
        return json.loads(text, parse_constant=_reject_constant,
                          object_pairs_hook=_no_duplicate_keys)
    except Malformed:
        raise
    except (ValueError, RecursionError) as exc:
        raise Malformed("invalid_json", str(exc))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Sentinel reboot/dead-man recovery gate (zero-write).")
    sub = parser.add_subparsers(dest="command", required=True)
    validate = sub.add_parser("validate")
    validate.add_argument("--input", required=True)
    validate.add_argument("--expected-role")
    validate.add_argument("--expected-fence", type=int)
    validate.add_argument(
        "--request", default="validate",
        choices=("validate", "disable-cron-fallback"))
    args = parser.parse_args(argv)
    try:
        evidence = load_evidence(args.input)
        decision = evaluate(evidence, expected_role=args.expected_role,
                            expected_fence=args.expected_fence,
                            request=args.request)
    except Malformed as exc:
        print(json.dumps({"status": "malformed", "error": exc.code,
                          "detail": exc.detail}, sort_keys=True))
        return 2
    print(json.dumps(decision, sort_keys=True))
    if args.request == "disable-cron-fallback":
        return 0 if decision["allow_disable_cron_fallback"] else 1
    return 0 if decision["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
