#!/usr/bin/env python3
"""Fail-closed validator for the frozen trial-unknown + pilot-20 manifest.

Issue #259, event content-freeze-trial-manifest-pilot20-20261226-1730;
F1-F4 hardening under content-fix-pr266-f1-f4-20261226-1859 (QA FAIL
8092363453 on PR #266); residual hardening under
content-fix-pr266-residual-20261226-1944 (QA FAIL 8093168517). This module only validates the frozen protocol
and, later, sample records recorded under it. It never starts a trial
or pilot, never verdicts a PR, and never merges anything.
``official_percent`` stays null until an independent QA PASS on an
exact head (recorded outside this validator).

Fail-closed rules (F1-F4):
- F1: ``evaluate_pilot``/``classify_sample`` never pass before
  activation: the manifest must be ``activated`` with a valid freeze,
  every sample ``exact_head``/``main_sha`` must be 40-hex and equal to
  the freeze, and ``assign_at`` must be strictly after ``frozen_at``.
- F2: every nested object has an exact key allowlist and its rule
  values are validated (start_gate, freeze, phases[], thresholds,
  sample_template + timestamps, clean_sample_rule,
  dirty_sample_exclusion, fail_declaration).
- F3: JSON ingestion (``loads_strict`` / CLI) rejects duplicate keys
  at every level via ``object_pairs_hook``, and rejects NaN/Infinity.
- F4: wrong types return error lists / dirty reasons, never raise;
  thresholds and counters are strict ints (no bool/float); sample
  timestamps are allowlisted; ``heartbeat_at`` is strictly
  increasing; control/surrogate characters in ids are rejected.
- Residual: unknown/missing field names are escaped before they enter
  any error string and CLI output is ASCII-escaped, so a surrogate
  unknown key (top-level or nested) fails closed with JSON exit 2
  instead of crashing the encoder; timestamps must match the
  ISO-8601 allowlist ``YYYY-MM-DDTHH:MM[:SS[.fraction]]`` plus a
  ``Z`` or ``+/-HH:MM`` timezone (no X/_/space separators).
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

HEX40 = re.compile(r"^[0-9a-f]{40}$")
# ISO-8601 allowlist: T separator and an explicit timezone are mandatory.
TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}"
    r"(?::\d{2}(?:\.\d{1,6})?)?"
    r"(?:Z|[+-]\d{2}:\d{2})$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
SIZE_CLASSES = ("S", "M", "L")
WAKE_SOURCES = ("hook", "cron_fallback", "lead_pointer", "watchdog", "manual_lead")
# Canonical infrastructure deadline: one-time extension decided by
# Hao 2026-12-27 21:16+07 (Lead ASSIGN 8122439983, Issue #259),
# from 2026-12-30T18:00:00+07:00 to the final deadline below.
# No further extension; the old deadline is rejected fail-closed.
FAIL_DEADLINE = "2027-01-02T18:00:00+07:00"
EVENT_ID = "content-freeze-trial-manifest-pilot20-20261226-1730"
WORK_KEY = "content:trial:freeze-manifest-pilot20:v1"
TIMESTAMP_ORDER = (
    "assign_at", "signal_at", "pointer_at", "claim_at",
    "first_progress_at", "done_at", "verdict_at",
)
TIMESTAMP_KEYS = set(TIMESTAMP_ORDER) | {"lead_response_at", "heartbeat_at"}
MANIFEST_KEYS = {
    "manifest_version", "event_id", "work_key", "status", "mode",
    "sentinel_enabled", "official_percent", "fail_deadline_unchanged",
    "start_gate", "freeze", "phases", "thresholds_seconds", "size_classes",
    "wake_sources", "sample_template", "clean_sample_rule",
    "dirty_sample_exclusion", "fail_declaration",
}
START_GATE_KEYS = {
    "requires_critical_qa_pass", "requires_merge",
    "requires_deployed_sync", "requires_canary",
    "requires_lead_activation_comment", "no_trial_or_pilot_before_gate",
}
FREEZE_KEYS = {
    "activation_rule", "exact_head", "frozen_at", "main_sha",
    "tool_checksums_sha256",
}
ACTIVATION_RULE = (
    "Lead records exact_head, main_sha, tool_checksums_sha256 and "
    "frozen_at in the activation comment before the first assignment; "
    "any change after the first assignment invalidates the streak and "
    "requires a new freeze."
)
TRIAL_PHASE_KEYS = {
    "assignment_content_known_in_advance", "phase_id",
    "required_clean_samples", "required_clean_samples_rule",
}
TRIAL_REQUIRED_RULE = (
    "Lead sets an integer >= 1 at activation, before the first "
    "assignment; it cannot change after the first assignment."
)
PILOT_PHASE_KEYS = {
    "assignment_content_known_in_advance", "consecutive", "phase_id",
    "required_clean_samples",
}
THRESHOLD_KEYS = {"pickup_max", "lead_response_max", "heartbeat_gap_max"}
EXPECTED_THRESHOLDS = {"pickup_max": 60, "lead_response_max": 60,
                       "heartbeat_gap_max": 300}
SAMPLE_KEYS = {
    "sample_id", "phase_id", "role", "event_id", "size_class",
    "wake_source", "sentinel_enabled", "assignment_known_in_advance",
    "timestamps", "duplicate_claims", "duplicate_prs",
    "card_count_routine", "continuation", "breaker", "exact_head",
    "main_sha",
}
CLEAN_RULE_KEYS = {
    "assignment_known_in_advance", "breaker", "card_count_routine",
    "continuation", "duplicate_claims", "duplicate_prs",
    "heartbeat_gaps_seconds", "lead_response_seconds", "pickup_seconds",
    "sentinel_enabled", "timestamps_monotonic",
}
EXPECTED_CLEAN_RULE_STRINGS = {
    "breaker": "closed",
    "continuation": "clean",
    "heartbeat_gaps_seconds": (
        "every gap claim_at -> heartbeat_at[] -> done_at "
        "<= thresholds_seconds.heartbeat_gap_max"),
    "lead_response_seconds": (
        "lead_response_at - done_at "
        "<= thresholds_seconds.lead_response_max"),
    "pickup_seconds": (
        "claim_at - assign_at <= thresholds_seconds.pickup_max"),
    "timestamps_monotonic": (
        "assign_at <= signal_at <= pointer_at <= claim_at "
        "<= first_progress_at <= done_at <= verdict_at "
        "and done_at <= lead_response_at"),
}
DIRTY_KEYS = {
    "dirty_sample_counts_toward_streak",
    "dirty_sample_resets_consecutive_streak",
    "excluded_sample_must_record_reasons", "no_retroactive_cleaning",
    "reasons",
}
NO_RETROACTIVE_CLEANING = (
    "A dirty sample is never edited into a clean sample; corrections "
    "are appended as new evidence and the sample stays excluded."
)
EXPECTED_DIRTY_REASONS = [
    "pickup_over_threshold", "lead_response_over_threshold",
    "heartbeat_gap_over_threshold", "timestamps_not_monotonic",
    "duplicate_claim", "duplicate_pr", "routine_card",
    "continuation_not_clean", "breaker_not_closed", "sentinel_enabled",
    "assignment_known_in_advance", "freeze_mismatch",
    "missing_or_invalid_field", "unknown_size_class",
    "unknown_wake_source", "duplicate_sample_id",
]
FAIL_KEYS = {
    "deadline", "deadline_changes_on_fail",
    "declare_fail_if_gate_not_met_by_deadline", "no_self_merge",
    "no_self_verdict",
    "official_percent_stays_null_until_independent_qa_pass",
}
EXPECTED_TEMPLATE_STRINGS = {
    "breaker": "closed",
    "continuation": "clean",
    "event_id": "string",
    "exact_head": "40-hex, must equal freeze.exact_head when activated",
    "main_sha": "40-hex, must equal freeze.main_sha when activated",
    "phase_id": "trial_unknown | pilot_20",
    "role": "string",
    "sample_id": "string, unique within the phase",
    "size_class": "S | M | L",
    "wake_source": "one of wake_sources",
}
EXPECTED_TEMPLATE_TIMESTAMPS = {
    "assign_at": "ISO-8601 with timezone",
    "claim_at": "ISO-8601 with timezone",
    "done_at": "ISO-8601 with timezone",
    "first_progress_at": "ISO-8601 with timezone",
    "heartbeat_at": ["ISO-8601 with timezone, strictly increasing"],
    "lead_response_at": (
        "ISO-8601 with timezone, first Lead ACCEPT/PING/"
        "verdict-routing response after done_at"),
    "pointer_at": "ISO-8601 with timezone",
    "signal_at": "ISO-8601 with timezone",
    "verdict_at": "ISO-8601 with timezone",
}


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _has_control_or_surrogate(value):
    return any(ord(ch) < 32 or ord(ch) == 127
               or 0xD800 <= ord(ch) <= 0xDFFF for ch in value)


def _is_clean_string(value):
    return (isinstance(value, str) and bool(value.strip())
            and not _has_control_or_surrogate(value))


def _safe_field_name(key):
    """Escape a field name for error strings (residual F4).

    Ordinary names pass through unchanged; anything outside
    ``[A-Za-z0-9_.-]`` (control, surrogate, comma, non-ASCII, ...)
    becomes a ``\\uXXXX`` escape, so error strings are always
    encodable and never echo raw surrogate/control characters.
    """
    text = str(key)
    out = []
    for ch in text:
        if ch.isascii() and (ch.isalnum() or ch in "_.-"):
            out.append(ch)
        elif ord(ch) <= 0xFFFF:
            out.append("\\u%04x" % ord(ch))
        else:
            out.append("\\U%08x" % ord(ch))
    return "".join(out)


def _parse_ts(value):
    if not _is_clean_string(value) or not TIMESTAMP_RE.match(value):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _check_exact_keys(obj, expected, label, errors):
    """Append unknown/missing errors for a nested object; True if dict."""
    if not isinstance(obj, dict):
        errors.append("%s_not_object" % label)
        return False
    unknown = set(obj) - expected
    if unknown:
        errors.append("%s_unknown_fields:%s" % (
            label, ",".join(sorted(_safe_field_name(k)
                                   for k in unknown))))
    missing = expected - set(obj)
    if missing:
        errors.append("%s_missing_fields:%s" % (
            label, ",".join(sorted(_safe_field_name(k)
                                   for k in missing))))
    return True


def loads_strict(text):
    """Parse JSON rejecting duplicate keys at every level (F3).

    Also rejects NaN/Infinity constants. Raises ValueError on any
    duplicate key or invalid JSON; RecursionError may propagate for
    pathologically deep nesting (callers must treat it as invalid).
    """
    def _no_duplicates(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate_json_key:%s"
                                 % _safe_field_name(key))
            obj[key] = value
        return obj

    def _no_constant(name):
        raise ValueError("invalid_json_constant:%s" % name)

    return json.loads(text, object_pairs_hook=_no_duplicates,
                      parse_constant=_no_constant)


def validate_manifest(manifest):
    """Return a list of error strings; empty means the freeze is valid.

    Never raises on wrong-typed input (F4): every check is type-safe.
    """
    errors = []
    if not isinstance(manifest, dict):
        return ["manifest_not_object"]
    unknown = set(manifest) - MANIFEST_KEYS
    if unknown:
        errors.append("manifest_unknown_fields:%s"
                      % ",".join(sorted(_safe_field_name(k)
                                        for k in unknown)))
    missing = MANIFEST_KEYS - set(manifest)
    if missing:
        errors.append("manifest_missing_fields:%s"
                      % ",".join(sorted(_safe_field_name(k)
                                        for k in missing)))
        return errors
    if not _is_int(manifest["manifest_version"]) \
            or manifest["manifest_version"] != 1:
        errors.append("manifest_version_not_1")
    if manifest["event_id"] != EVENT_ID:
        errors.append("event_id_changed")
    if manifest["work_key"] != WORK_KEY:
        errors.append("work_key_changed")
    if manifest["status"] not in ("frozen_not_started", "activated"):
        errors.append("status_invalid")
    if manifest["mode"] != "normal":
        errors.append("mode_not_normal")
    if manifest["sentinel_enabled"] is not False:
        errors.append("sentinel_must_be_disabled")
    if manifest["official_percent"] is not None:
        errors.append("official_percent_must_stay_null")
    if manifest["fail_deadline_unchanged"] != FAIL_DEADLINE:
        errors.append("fail_deadline_changed")

    gate = manifest["start_gate"]
    if _check_exact_keys(gate, START_GATE_KEYS, "start_gate", errors):
        for key in sorted(START_GATE_KEYS):
            if gate.get(key) is not True:
                errors.append("start_gate_%s_not_true" % key)

    freeze = manifest["freeze"]
    if _check_exact_keys(freeze, FREEZE_KEYS, "freeze", errors):
        if freeze.get("activation_rule") != ACTIVATION_RULE:
            errors.append("freeze_activation_rule_changed")
        if manifest["status"] == "frozen_not_started":
            if freeze.get("exact_head") is not None \
                    or freeze.get("main_sha") is not None:
                errors.append("freeze_must_be_null_before_activation")
            if freeze.get("tool_checksums_sha256") != {}:
                errors.append(
                    "freeze_checksums_must_be_empty_before_activation")
            if freeze.get("frozen_at") is not None:
                errors.append(
                    "freeze_frozen_at_must_be_null_before_activation")
        elif manifest["status"] == "activated":
            for field in ("exact_head", "main_sha"):
                value = freeze.get(field)
                if not isinstance(value, str) or not HEX40.match(value):
                    errors.append("freeze_%s_not_40hex" % field)
            checksums = freeze.get("tool_checksums_sha256")
            if not isinstance(checksums, dict) or not checksums:
                errors.append("freeze_checksums_missing")
            else:
                for name, digest in checksums.items():
                    if not _is_clean_string(name) \
                            or name.startswith("/") or "\\" in name \
                            or ".." in name.split("/"):
                        errors.append("freeze_checksum_name_invalid")
                        break
                if any(not isinstance(v, str) or not SHA256.match(v)
                       for v in checksums.values()):
                    errors.append("freeze_checksum_not_sha256")
            if _parse_ts(freeze.get("frozen_at")) is None:
                errors.append("freeze_frozen_at_invalid")

    phases = manifest["phases"]
    if not isinstance(phases, list) or len(phases) != 2:
        errors.append("phases_must_be_trial_unknown_then_pilot_20")
    else:
        trial, pilot = phases
        if _check_exact_keys(trial, TRIAL_PHASE_KEYS, "phase_trial",
                             errors):
            if trial.get("phase_id") != "trial_unknown":
                errors.append("phase_trial_unknown_missing")
            if trial.get("assignment_content_known_in_advance") is not False:
                errors.append("trial_assignment_must_be_unknown_in_advance")
            if trial.get("required_clean_samples_rule") \
                    != TRIAL_REQUIRED_RULE:
                errors.append("trial_required_clean_samples_rule_changed")
            required = trial.get("required_clean_samples")
            if manifest["status"] == "activated":
                if not _is_int(required) or required < 1:
                    errors.append("trial_required_clean_samples_invalid")
            elif required is not None:
                errors.append(
                    "trial_required_clean_samples_must_be_null_before_activation")
        if _check_exact_keys(pilot, PILOT_PHASE_KEYS, "phase_pilot",
                             errors):
            if pilot.get("phase_id") != "pilot_20":
                errors.append("phase_pilot_20_missing")
            if not _is_int(pilot.get("required_clean_samples")) \
                    or pilot.get("required_clean_samples") != 20:
                errors.append("pilot_required_clean_samples_not_20")
            if pilot.get("consecutive") is not True:
                errors.append("pilot_must_be_consecutive")
            if pilot.get("assignment_content_known_in_advance") is not False:
                errors.append("pilot_assignment_must_be_unknown_in_advance")

    thresholds = manifest["thresholds_seconds"]
    if _check_exact_keys(thresholds, THRESHOLD_KEYS, "thresholds",
                         errors):
        for key, expected in EXPECTED_THRESHOLDS.items():
            if not _is_int(thresholds.get(key)) \
                    or thresholds.get(key) != expected:
                errors.append("thresholds_changed")
                break
    if not isinstance(manifest["size_classes"], list) \
            or manifest["size_classes"] != list(SIZE_CLASSES):
        errors.append("size_classes_changed")
    if not isinstance(manifest["wake_sources"], list) \
            or manifest["wake_sources"] != list(WAKE_SOURCES):
        errors.append("wake_sources_changed")

    template = manifest["sample_template"]
    if _check_exact_keys(template, SAMPLE_KEYS, "sample_template",
                         errors):
        for key, expected in EXPECTED_TEMPLATE_STRINGS.items():
            if template.get(key) != expected:
                errors.append("sample_template_%s_changed" % key)
        if template.get("sentinel_enabled") is not False:
            errors.append("sample_template_sentinel_must_be_disabled")
        if template.get("assignment_known_in_advance") is not False:
            errors.append(
                "sample_template_assignment_must_be_unknown_in_advance")
        for field in ("duplicate_claims", "duplicate_prs",
                      "card_count_routine"):
            if not _is_int(template.get(field)) \
                    or template.get(field) != 0:
                errors.append("sample_template_%s_not_zero" % field)
        stamps = template.get("timestamps")
        if _check_exact_keys(stamps, TIMESTAMP_KEYS,
                             "sample_template_timestamps", errors):
            for key, expected in EXPECTED_TEMPLATE_TIMESTAMPS.items():
                if stamps.get(key) != expected:
                    errors.append(
                        "sample_template_timestamps_%s_changed" % key)

    clean_rule = manifest["clean_sample_rule"]
    if _check_exact_keys(clean_rule, CLEAN_RULE_KEYS, "clean_sample_rule",
                         errors):
        for key, expected in EXPECTED_CLEAN_RULE_STRINGS.items():
            if clean_rule.get(key) != expected:
                errors.append("clean_sample_rule_%s_changed" % key)
        if clean_rule.get("sentinel_enabled") is not False:
            errors.append("clean_sample_rule_sentinel_must_be_disabled")
        if clean_rule.get("assignment_known_in_advance") is not False:
            errors.append(
                "clean_sample_rule_assignment_must_be_unknown_in_advance")
        for field in ("duplicate_claims", "duplicate_prs",
                      "card_count_routine"):
            if not _is_int(clean_rule.get(field)) \
                    or clean_rule.get(field) != 0:
                errors.append("clean_sample_rule_%s_not_zero" % field)

    dirty = manifest["dirty_sample_exclusion"]
    if _check_exact_keys(dirty, DIRTY_KEYS, "dirty_sample_exclusion",
                         errors):
        if dirty.get("dirty_sample_counts_toward_streak") is not False:
            errors.append("dirty_sample_must_not_count")
        if dirty.get("dirty_sample_resets_consecutive_streak") is not True:
            errors.append("dirty_sample_must_reset_streak")
        if dirty.get("excluded_sample_must_record_reasons") is not True:
            errors.append("dirty_sample_must_record_reasons")
        if dirty.get("no_retroactive_cleaning") != NO_RETROACTIVE_CLEANING:
            errors.append("dirty_no_retroactive_cleaning_changed")
        if dirty.get("reasons") != EXPECTED_DIRTY_REASONS:
            errors.append("dirty_reasons_changed")

    fail = manifest["fail_declaration"]
    if _check_exact_keys(fail, FAIL_KEYS, "fail_declaration", errors):
        if fail.get("deadline") != FAIL_DEADLINE:
            errors.append("fail_declaration_deadline_changed")
        if fail.get("deadline_changes_on_fail") is not False:
            errors.append("fail_must_not_change_deadline")
        if fail.get("declare_fail_if_gate_not_met_by_deadline") is not True:
            errors.append("fail_must_be_declared")
        if fail.get("no_self_merge") is not True:
            errors.append("fail_no_self_merge_must_be_true")
        if fail.get("no_self_verdict") is not True:
            errors.append("fail_no_self_verdict_must_be_true")
        if fail.get(
                "official_percent_stays_null_until_independent_qa_pass") \
                is not True:
            errors.append("fail_official_percent_must_stay_null")
    return errors


def _activation_errors(manifest):
    """F1: errors that block any clean sample / pilot pass."""
    errors = validate_manifest(manifest)
    if errors:
        return errors
    if manifest.get("status") != "activated":
        return ["manifest_not_activated"]
    return []


def classify_sample(sample, manifest):
    """Return (is_clean, reasons). Any doubt makes the sample dirty.

    Fail-closed before activation (F1) and on wrong types (F4);
    never raises.
    """
    reasons = []
    if _activation_errors(manifest):
        reasons.append("missing_or_invalid_field")
    if not isinstance(sample, dict):
        return False, ["missing_or_invalid_field"]
    if set(sample) != SAMPLE_KEYS:
        reasons.append("missing_or_invalid_field")
    if sample.get("size_class") not in SIZE_CLASSES:
        reasons.append("unknown_size_class")
    if sample.get("wake_source") not in WAKE_SOURCES:
        reasons.append("unknown_wake_source")
    if sample.get("sentinel_enabled") is not False:
        reasons.append("sentinel_enabled")
    if sample.get("assignment_known_in_advance") is not False:
        reasons.append("assignment_known_in_advance")
    for field, reason in (("duplicate_claims", "duplicate_claim"),
                          ("duplicate_prs", "duplicate_pr"),
                          ("card_count_routine", "routine_card")):
        if not _is_int(sample.get(field)) or sample[field] != 0:
            reasons.append(reason)
    if sample.get("continuation") != "clean":
        reasons.append("continuation_not_clean")
    if sample.get("breaker") != "closed":
        reasons.append("breaker_not_closed")
    for field in ("sample_id", "role", "event_id"):
        if not _is_clean_string(sample.get(field)):
            reasons.append("missing_or_invalid_field")
    if sample.get("phase_id") not in ("trial_unknown", "pilot_20"):
        reasons.append("missing_or_invalid_field")

    # F1: exact_head/main_sha must be 40-hex and match a valid freeze.
    freeze = manifest.get("freeze") if isinstance(manifest, dict) else None
    if not isinstance(freeze, dict):
        freeze = {}
    for field in ("exact_head", "main_sha"):
        value = sample.get(field)
        frozen = freeze.get(field)
        if not isinstance(value, str) or not HEX40.match(value) \
                or not isinstance(frozen, str) \
                or not HEX40.match(frozen) or value != frozen:
            reasons.append("freeze_mismatch")

    stamps = sample.get("timestamps")
    parsed = {}
    if not isinstance(stamps, dict):
        reasons.append("missing_or_invalid_field")
        stamps = {}
    elif set(stamps) != TIMESTAMP_KEYS:
        reasons.append("missing_or_invalid_field")
    for key in TIMESTAMP_ORDER + ("lead_response_at",):
        parsed[key] = _parse_ts(stamps.get(key))
        if parsed[key] is None:
            reasons.append("missing_or_invalid_field")
    heartbeats = stamps.get("heartbeat_at")
    if not isinstance(heartbeats, list):
        reasons.append("missing_or_invalid_field")
        heartbeats = []
    parsed_heartbeats = [_parse_ts(item) for item in heartbeats]
    if any(item is None for item in parsed_heartbeats):
        reasons.append("missing_or_invalid_field")
    elif any(b <= a for a, b in zip(parsed_heartbeats,
                                     parsed_heartbeats[1:])):
        reasons.append("timestamps_not_monotonic")

    # F1/F4: assignment strictly after the freeze instant.
    frozen_at = _parse_ts(freeze.get("frozen_at"))
    if parsed.get("assign_at") is not None:
        if frozen_at is None or parsed["assign_at"] <= frozen_at:
            reasons.append("missing_or_invalid_field")

    if all(parsed.get(key) is not None for key in TIMESTAMP_ORDER):
        ordered = [parsed[key] for key in TIMESTAMP_ORDER]
        if ordered != sorted(ordered):
            reasons.append("timestamps_not_monotonic")
        pickup = (parsed["claim_at"] - parsed["assign_at"]).total_seconds()
        if pickup < 0 or pickup > 60:
            reasons.append("pickup_over_threshold")
    if parsed.get("done_at") is not None \
            and parsed.get("lead_response_at") is not None:
        lead = (parsed["lead_response_at"]
                - parsed["done_at"]).total_seconds()
        if lead < 0 or lead > 60:
            reasons.append("lead_response_over_threshold")
    if parsed.get("claim_at") is not None \
            and parsed.get("done_at") is not None \
            and all(item is not None for item in parsed_heartbeats):
        points = [parsed["claim_at"]] + parsed_heartbeats \
            + [parsed["done_at"]]
        if points != sorted(points):
            reasons.append("timestamps_not_monotonic")
        gaps = [(b - a).total_seconds()
                for a, b in zip(points, points[1:])]
        if any(gap < 0 or gap > 300 for gap in gaps):
            reasons.append("heartbeat_gap_over_threshold")
    seen = []
    for reason in reasons:
        if reason not in seen:
            seen.append(reason)
    return (not seen), seen


def evaluate_pilot(samples, manifest):
    """Evaluate pilot_20 samples in recorded order.

    Fail-closed before activation (F1): a ``frozen_not_started`` (or
    otherwise invalid) manifest can never pass, whatever the samples
    claim. Pass requires 20 consecutive clean samples; a dirty sample
    resets the streak and never counts.
    """
    errors = _activation_errors(manifest)
    if errors:
        return {"pass": False, "manifest_errors": errors,
                "current_streak": 0, "excluded": [],
                "required_consecutive_clean": 20,
                "official_percent": None}
    if not isinstance(samples, list):
        return {"pass": False,
                "manifest_errors": ["samples_not_list"],
                "current_streak": 0, "excluded": [],
                "required_consecutive_clean": 20,
                "official_percent": None}
    streak = 0
    excluded = []
    seen_ids = set()
    for sample in samples:
        sample_id = sample.get("sample_id") \
            if isinstance(sample, dict) else None
        clean, reasons = classify_sample(sample, manifest)
        if isinstance(sample_id, str) and sample_id in seen_ids:
            clean = False
            reasons = reasons + ["duplicate_sample_id"]
        if isinstance(sample_id, str):
            seen_ids.add(sample_id)
        if not isinstance(sample, dict) \
                or sample.get("phase_id") != "pilot_20":
            clean = False
            if "missing_or_invalid_field" not in reasons:
                reasons = reasons + ["missing_or_invalid_field"]
        if clean:
            streak += 1
        else:
            streak = 0
            safe_id = sample_id
            if isinstance(sample_id, str) \
                    and _has_control_or_surrogate(sample_id):
                safe_id = _safe_field_name(sample_id)
            excluded.append({"sample_id": safe_id, "reasons": reasons})
    return {"pass": streak >= 20, "manifest_errors": [],
            "current_streak": streak, "excluded": excluded,
            "required_consecutive_clean": 20,
            "official_percent": None}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    path = Path(argv[0]) if argv else Path(
        "docs/agents/trial-freeze-manifest-pilot20.json")
    try:
        manifest = loads_strict(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        # ensure_ascii=True: surrogate-bearing input must still yield
        # readable JSON on stdout (fail closed, exit 2), never crash.
        print(json.dumps({"ok": False,
                          "errors": ["unreadable:%s" % exc]},
                         ensure_ascii=True))
        return 2
    errors = validate_manifest(manifest)
    status = manifest.get("status") if isinstance(manifest, dict) else None
    if isinstance(status, str) and _has_control_or_surrogate(status):
        status = _safe_field_name(status)
    print(json.dumps({"ok": not errors, "errors": errors,
                      "status": status,
                      "official_percent": None}, ensure_ascii=True))
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
