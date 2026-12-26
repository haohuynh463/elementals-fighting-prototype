#!/usr/bin/env python3
"""Fail-closed validator for the frozen trial-unknown + pilot-20 manifest.

Issue #259, event content-freeze-trial-manifest-pilot20-20261226-1730.
This module only validates the frozen protocol and, later, sample records
recorded under it. It never starts a trial or pilot, never verdicts a PR,
and never merges anything. ``official_percent`` stays null until an
independent QA PASS on an exact head (recorded outside this validator).
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

HEX40 = re.compile(r"^[0-9a-f]{40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
SIZE_CLASSES = ("S", "M", "L")
WAKE_SOURCES = ("hook", "cron_fallback", "lead_pointer", "watchdog", "manual_lead")
FAIL_DEADLINE = "2026-12-30T18:00:00+07:00"
TIMESTAMP_ORDER = (
    "assign_at", "signal_at", "pointer_at", "claim_at",
    "first_progress_at", "done_at", "verdict_at",
)
MANIFEST_KEYS = {
    "manifest_version", "event_id", "work_key", "status", "mode",
    "sentinel_enabled", "official_percent", "fail_deadline_unchanged",
    "start_gate", "freeze", "phases", "thresholds_seconds", "size_classes",
    "wake_sources", "sample_template", "clean_sample_rule",
    "dirty_sample_exclusion", "fail_declaration",
}
SAMPLE_KEYS = {
    "sample_id", "phase_id", "role", "event_id", "size_class",
    "wake_source", "sentinel_enabled", "assignment_known_in_advance",
    "timestamps", "duplicate_claims", "duplicate_prs",
    "card_count_routine", "continuation", "breaker", "exact_head",
    "main_sha",
}


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_ts(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def validate_manifest(manifest):
    """Return a list of error strings; empty means the freeze is valid."""
    errors = []
    if not isinstance(manifest, dict):
        return ["manifest_not_object"]
    unknown = set(manifest) - MANIFEST_KEYS
    if unknown:
        errors.append("manifest_unknown_fields:%s" % ",".join(sorted(unknown)))
    missing = MANIFEST_KEYS - set(manifest)
    if missing:
        errors.append("manifest_missing_fields:%s" % ",".join(sorted(missing)))
        return errors
    if manifest["manifest_version"] != 1 or not _is_int(manifest["manifest_version"]):
        errors.append("manifest_version_not_1")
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
    if not isinstance(gate, dict):
        errors.append("start_gate_not_object")
    else:
        for key in ("requires_critical_qa_pass", "requires_merge",
                    "requires_deployed_sync", "requires_canary",
                    "requires_lead_activation_comment",
                    "no_trial_or_pilot_before_gate"):
            if gate.get(key) is not True:
                errors.append("start_gate_%s_not_true" % key)

    freeze = manifest["freeze"]
    if not isinstance(freeze, dict):
        errors.append("freeze_not_object")
    elif manifest["status"] == "frozen_not_started":
        if freeze.get("exact_head") is not None or freeze.get("main_sha") is not None:
            errors.append("freeze_must_be_null_before_activation")
        if freeze.get("tool_checksums_sha256") != {}:
            errors.append("freeze_checksums_must_be_empty_before_activation")
        if freeze.get("frozen_at") is not None:
            errors.append("freeze_frozen_at_must_be_null_before_activation")
    else:
        if not HEX40.match(str(freeze.get("exact_head") or "")):
            errors.append("freeze_exact_head_not_40hex")
        if not HEX40.match(str(freeze.get("main_sha") or "")):
            errors.append("freeze_main_sha_not_40hex")
        checksums = freeze.get("tool_checksums_sha256")
        if not isinstance(checksums, dict) or not checksums:
            errors.append("freeze_checksums_missing")
        elif any(not SHA256.match(str(v or "")) for v in checksums.values()):
            errors.append("freeze_checksum_not_sha256")
        if _parse_ts(freeze.get("frozen_at")) is None:
            errors.append("freeze_frozen_at_invalid")

    phases = manifest["phases"]
    if not isinstance(phases, list) or len(phases) != 2:
        errors.append("phases_must_be_trial_unknown_then_pilot_20")
    else:
        trial, pilot = phases
        if not isinstance(trial, dict) or trial.get("phase_id") != "trial_unknown":
            errors.append("phase_trial_unknown_missing")
        elif trial.get("assignment_content_known_in_advance") is not False:
            errors.append("trial_assignment_must_be_unknown_in_advance")
        elif manifest["status"] == "activated" and (
                not _is_int(trial.get("required_clean_samples"))
                or trial["required_clean_samples"] < 1):
            errors.append("trial_required_clean_samples_invalid")
        if not isinstance(pilot, dict) or pilot.get("phase_id") != "pilot_20":
            errors.append("phase_pilot_20_missing")
        else:
            if pilot.get("required_clean_samples") != 20:
                errors.append("pilot_required_clean_samples_not_20")
            if pilot.get("consecutive") is not True:
                errors.append("pilot_must_be_consecutive")
            if pilot.get("assignment_content_known_in_advance") is not False:
                errors.append("pilot_assignment_must_be_unknown_in_advance")

    thresholds = manifest["thresholds_seconds"]
    expected = {"pickup_max": 60, "lead_response_max": 60, "heartbeat_gap_max": 300}
    if thresholds != expected:
        errors.append("thresholds_changed")
    if tuple(manifest["size_classes"] or ()) != SIZE_CLASSES:
        errors.append("size_classes_changed")
    if tuple(manifest["wake_sources"] or ()) != WAKE_SOURCES:
        errors.append("wake_sources_changed")

    dirty = manifest["dirty_sample_exclusion"]
    if not isinstance(dirty, dict):
        errors.append("dirty_sample_exclusion_not_object")
    else:
        if dirty.get("dirty_sample_counts_toward_streak") is not False:
            errors.append("dirty_sample_must_not_count")
        if dirty.get("dirty_sample_resets_consecutive_streak") is not True:
            errors.append("dirty_sample_must_reset_streak")
        if dirty.get("excluded_sample_must_record_reasons") is not True:
            errors.append("dirty_sample_must_record_reasons")

    fail = manifest["fail_declaration"]
    if not isinstance(fail, dict):
        errors.append("fail_declaration_not_object")
    else:
        if fail.get("deadline") != FAIL_DEADLINE:
            errors.append("fail_declaration_deadline_changed")
        if fail.get("deadline_changes_on_fail") is not False:
            errors.append("fail_must_not_change_deadline")
        if fail.get("declare_fail_if_gate_not_met_by_deadline") is not True:
            errors.append("fail_must_be_declared")
    return errors


def classify_sample(sample, manifest):
    """Return (is_clean, reasons). Any doubt makes the sample dirty."""
    reasons = []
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
        if not isinstance(sample.get(field), str) or not sample[field].strip():
            reasons.append("missing_or_invalid_field")
    if sample.get("phase_id") not in ("trial_unknown", "pilot_20"):
        reasons.append("missing_or_invalid_field")

    freeze = manifest.get("freeze") if isinstance(manifest, dict) else {}
    if isinstance(freeze, dict) and freeze.get("exact_head") is not None:
        if sample.get("exact_head") != freeze.get("exact_head"):
            reasons.append("freeze_mismatch")
        if sample.get("main_sha") != freeze.get("main_sha"):
            reasons.append("freeze_mismatch")

    stamps = sample.get("timestamps")
    parsed = {}
    if not isinstance(stamps, dict):
        reasons.append("missing_or_invalid_field")
        stamps = {}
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

    if all(parsed.get(key) is not None for key in TIMESTAMP_ORDER):
        ordered = [parsed[key] for key in TIMESTAMP_ORDER]
        if ordered != sorted(ordered):
            reasons.append("timestamps_not_monotonic")
        pickup = (parsed["claim_at"] - parsed["assign_at"]).total_seconds()
        if pickup < 0 or pickup > 60:
            reasons.append("pickup_over_threshold")
    if parsed.get("done_at") is not None and parsed.get("lead_response_at") is not None:
        lead = (parsed["lead_response_at"] - parsed["done_at"]).total_seconds()
        if lead < 0 or lead > 60:
            reasons.append("lead_response_over_threshold")
    if parsed.get("claim_at") is not None and parsed.get("done_at") is not None \
            and all(item is not None for item in parsed_heartbeats):
        points = [parsed["claim_at"]] + parsed_heartbeats + [parsed["done_at"]]
        if points != sorted(points):
            reasons.append("timestamps_not_monotonic")
        gaps = [(b - a).total_seconds() for a, b in zip(points, points[1:])]
        if any(gap < 0 or gap > 300 for gap in gaps):
            reasons.append("heartbeat_gap_over_threshold")
    # De-duplicate while keeping order.
    seen = []
    for reason in reasons:
        if reason not in seen:
            seen.append(reason)
    return (not seen), seen


def evaluate_pilot(samples, manifest):
    """Evaluate pilot_20 samples in recorded order.

    Returns dict with the longest/current consecutive clean streak, the
    excluded (dirty) samples with reasons, and pass only at 20 consecutive
    clean samples. A dirty sample resets the streak and never counts.
    """
    errors = validate_manifest(manifest)
    if errors:
        return {"pass": False, "manifest_errors": errors,
                "current_streak": 0, "excluded": []}
    streak = 0
    excluded = []
    seen_ids = set()
    for sample in samples or []:
        sample_id = sample.get("sample_id") if isinstance(sample, dict) else None
        clean, reasons = classify_sample(sample, manifest)
        if sample_id in seen_ids:
            clean = False
            reasons = reasons + ["duplicate_sample_id"]
        if isinstance(sample_id, str):
            seen_ids.add(sample_id)
        if not isinstance(sample, dict) or sample.get("phase_id") != "pilot_20":
            clean = False
            if "missing_or_invalid_field" not in reasons:
                reasons = reasons + ["missing_or_invalid_field"]
        if clean:
            streak += 1
        else:
            streak = 0
            excluded.append({"sample_id": sample_id, "reasons": reasons})
    return {"pass": streak >= 20, "manifest_errors": [],
            "current_streak": streak, "excluded": excluded,
            "required_consecutive_clean": 20,
            "official_percent": None}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    path = Path(argv[0]) if argv else Path(
        "docs/agents/trial-freeze-manifest-pilot20.json")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "errors": ["unreadable:%s" % exc]}))
        return 2
    errors = validate_manifest(manifest)
    print(json.dumps({"ok": not errors, "errors": errors,
                      "status": manifest.get("status") if isinstance(manifest, dict) else None,
                      "official_percent": None}, ensure_ascii=False))
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
