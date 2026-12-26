#!/usr/bin/env python3
"""Fail-closed wake-trial measurement validator (Issue #141).

Classifies wake-trial samples (group A = Muse Connection pointer,
group B = legacy GitHub signal/hook/cron) as clean or confounded and
computes latency statistics on clean samples only. A sample that is
schema-invalid (missing/wrong-typed field, unparseable or timezone-naive
timestamp) makes the CLI exit non-zero; a confounded sample is flagged
with explicit reasons and excluded from every median/max. The verdict
refuses to name a winner when either group has fewer than ``min_clean``
clean samples (default 5), so a dirty A/B trial cannot be dressed up as
a conclusion.

Usage:
    python3 tools/agents/wake_trial/validate_wake_trial.py samples.json
    python3 tools/agents/wake_trial/validate_wake_trial.py - < samples.json

Input is a JSON list of samples, or an object with a ``samples`` list.
Each sample:
    event_id, role, group ("A"|"B"), size_class, expected_size_class
    (optional), idle_at_assign (bool), assign_ts, pointer_ts (group A;
    null for group B), claim_ts, first_progress_ts, checkpoint_ts,
    done_ts, duplicate_attempts (int), card_count (int), wake_source.
    Unknown fields are schema-invalid; assign/claim/checkpoint
    timestamps must be non-null (only pointer/first_progress/done may
    be null); wake_source is whitelist-checked against the group.
    Duplicate JSON keys at any nesting level and deeply nested input
    are malformed (exit 3), never last-key-wins or a traceback;
    string fields carrying lone surrogates or control/format
    characters are schema-invalid (exit 2), never clean.

Exit codes: 0 = report produced (including an "insufficient" verdict),
2 = at least one schema-invalid sample, 3 = malformed input.
"""

import argparse
import json
import statistics
import sys
import unicodedata
from collections import Counter
from datetime import datetime

MIN_CLEAN_DEFAULT = 5
GROUPS = ("A", "B")
REQUIRED_FIELDS = (
    "event_id", "role", "group", "size_class", "idle_at_assign",
    "assign_ts", "claim_ts", "first_progress_ts", "checkpoint_ts",
    "done_ts", "duplicate_attempts", "card_count", "wake_source",
)
TIMESTAMP_FIELDS = (
    "assign_ts", "pointer_ts", "claim_ts", "first_progress_ts",
    "checkpoint_ts", "done_ts",
)
# Substrings that mark a wake as cron-driven. For group A (pointer
# treatment) a cron wake is a confounder: the sample no longer measures
# the pointer. For group B cron/hook is the treatment itself.
CRON_MARKERS = ("cron", "qa5p", "qa-5p", "worker15p", "worker-15p",
                "15m watch", "5m watch")
# Strict schema: any field outside this set is schema-invalid, so a
# sample cannot smuggle unmeasured confounders (e.g. ``confounders`` or
# ``hook_wake``) past the classifier by hiding them in extra fields.
ALLOWED_FIELDS = frozenset(REQUIRED_FIELDS) | {
    "pointer_ts", "expected_size_class"}
# Only these timestamps may be null (absent pointer for group B, or a
# sample that has not progressed/finished yet -> confounded). A null
# assign/claim/checkpoint is schema-invalid: without them the primary
# assign->claim metric does not exist and must never count as clean.
NULLABLE_TIMESTAMP_FIELDS = frozenset(
    ("pointer_ts", "first_progress_ts", "done_ts"))
# Wake-source whitelist per group (fail-closed). Group A measures the
# Muse Connection pointer, so only a pointer wake is clean there;
# hook/scheduled-fallback/unknown/signal wakes are confounders even
# when they carry no cron marker. Group B measures the legacy
# signal/hook/cron path, so a pointer wake there is a mismatch and an
# unrecognized source is never clean in either group.
POINTER_MARKERS = ("pointer", "muse connection", "muse-connection")
GROUP_A_FORBIDDEN_MARKERS = CRON_MARKERS + (
    "hook", "scheduled", "fallback", "unknown", "poll", "signal",
    "github", "watch", "manual", "chat")
GROUP_B_WAKE_MARKERS = CRON_MARKERS + (
    "hook", "scheduled", "fallback", "poll", "signal", "github",
    "watch", "15m", "5m")
# String hygiene (fail-closed): schema string fields must not carry
# lone surrogates (Cs), control characters (Cc, incl. newline/tab),
# format characters (Cf, e.g. zero-width/bidi controls) or line/
# paragraph separators (Zl/Zp). Such a value can smuggle a second
# identity past dedupe/reporting or crash report printing with
# UnicodeEncodeError, so it is schema-invalid, never clean.
BAD_STRING_CATEGORIES = frozenset(("Cc", "Cf", "Cs", "Zl", "Zp"))
STRING_FIELDS = ("event_id", "role", "size_class", "wake_source")


def has_bad_string_chars(value):
    return any(unicodedata.category(ch) in BAD_STRING_CATEGORIES
               for ch in value)


def _object_no_duplicate_keys(pairs):
    """json object_pairs_hook: reject duplicate keys at any level.

    Default json.loads is last-key-wins, so a sample carrying
    ``"duplicate_attempts": 5, "duplicate_attempts": 0`` would hide
    the confounder and classify clean. Fail closed instead.
    """
    obj = {}
    for key, value in pairs:
        if key in obj:
            label = key if not has_bad_string_chars(key) else "<key>"
            raise ValueError(f"duplicate_key:{label}")
        obj[key] = value
    return obj


def parse_payload(raw):
    """Parse input JSON; duplicate keys are malformed input."""
    return json.loads(raw, object_pairs_hook=_object_no_duplicate_keys)


def _is_bool(value):
    return isinstance(value, bool)


def _is_count(value):
    return isinstance(value, int) and not isinstance(value, bool)


def parse_ts(value):
    """Parse an ISO-8601 timestamp; require an explicit timezone."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timestamp must be a non-empty string")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError("timestamp must carry a timezone offset")
    return parsed


def validate_schema(sample):
    """Return (errors, timestamps). Errors mean schema-invalid (A1)."""
    errors = []
    timestamps = {}
    if not isinstance(sample, dict):
        return ["sample_not_object"], timestamps
    for field in REQUIRED_FIELDS:
        if field not in sample:
            errors.append(f"missing_field:{field}")
    for field in sorted(sample):
        if has_bad_string_chars(field):
            errors.append("invalid_field_name")
        elif field not in ALLOWED_FIELDS:
            errors.append(f"unknown_field:{field}")
    for field in STRING_FIELDS:
        value = sample.get(field)
        if field in sample and (not isinstance(value, str)
                                or not value.strip()):
            errors.append(f"invalid_field:{field}")
        elif isinstance(value, str) and has_bad_string_chars(value):
            errors.append(f"invalid_string:{field}")
    if "group" in sample and sample.get("group") not in GROUPS:
        errors.append("invalid_field:group")
    if "idle_at_assign" in sample and not _is_bool(sample["idle_at_assign"]):
        errors.append("invalid_field:idle_at_assign")
    for field in ("duplicate_attempts", "card_count"):
        value = sample.get(field)
        if field in sample and (not _is_count(value) or value < 0):
            errors.append(f"invalid_field:{field}")
    expected = sample.get("expected_size_class")
    if expected is not None and (not isinstance(expected, str)
                                 or not expected.strip()):
        errors.append("invalid_field:expected_size_class")
    elif isinstance(expected, str) and has_bad_string_chars(expected):
        errors.append("invalid_string:expected_size_class")
    for field in TIMESTAMP_FIELDS:
        if field not in sample:
            if field != "pointer_ts":
                continue  # already reported as missing above
            timestamps[field] = None
            continue
        value = sample[field]
        if value is None:
            if field not in NULLABLE_TIMESTAMP_FIELDS:
                errors.append(f"invalid_timestamp:{field}")
            timestamps[field] = None
            continue
        if isinstance(value, str) and has_bad_string_chars(value):
            errors.append(f"invalid_timestamp:{field}")
            timestamps[field] = None
            continue
        try:
            timestamps[field] = parse_ts(value)
        except (ValueError, TypeError):
            errors.append(f"invalid_timestamp:{field}")
            timestamps[field] = None
    return errors, timestamps


def confounder_flags(sample, ts, duplicate_event_ids):
    """Reasons a schema-valid sample is not a clean measurement."""
    flags = []
    group = sample["group"]
    if normalize_event_id(sample["event_id"]) in duplicate_event_ids:
        flags.append("duplicate_event")
    if not sample["idle_at_assign"]:
        flags.append("not_idle_at_assign")
    expected = sample.get("expected_size_class")
    if expected is not None and expected != sample["size_class"]:
        flags.append("size_mismatch")
    if sample["duplicate_attempts"] > 0:
        flags.append("duplicate_attempts_positive")
    if sample["card_count"] > 0:
        flags.append("card_count_positive")
    wake = sample["wake_source"].lower()
    if group == "A":
        if any(marker in wake for marker in CRON_MARKERS):
            flags.append("cron_confounder")
        elif any(marker in wake
                 for marker in GROUP_A_FORBIDDEN_MARKERS) \
                or not any(marker in wake
                           for marker in POINTER_MARKERS):
            flags.append("wake_source_mismatch")
    else:
        if any(marker in wake for marker in POINTER_MARKERS):
            flags.append("wake_source_mismatch")
        elif not any(marker in wake
                     for marker in GROUP_B_WAKE_MARKERS):
            flags.append("unknown_wake_source")
    # Missing timestamps: pointer is required to measure group A and
    # must be absent for group B; progress/done complete the sample.
    if group == "A" and ts.get("pointer_ts") is None:
        flags.append("missing_timestamp:pointer_ts")
    if group == "B" and ts.get("pointer_ts") is not None:
        flags.append("unexpected_pointer_ts")
    for field in ("first_progress_ts", "done_ts"):
        if ts.get(field) is None:
            flags.append(f"missing_timestamp:{field}")
    # Ordering: assign <= pointer <= claim <= first_progress <= done,
    # and the checkpoint is scheduled after the assignment.
    assign, pointer = ts.get("assign_ts"), ts.get("pointer_ts")
    claim, progress = ts.get("claim_ts"), ts.get("first_progress_ts")
    checkpoint, done = ts.get("checkpoint_ts"), ts.get("done_ts")
    if pointer is not None and claim is not None and claim < pointer:
        flags.append("claim_before_pointer")
    if claim is not None and assign is not None and claim < assign:
        flags.append("timestamp_reversed:claim_before_assign")
    if pointer is not None and assign is not None and pointer < assign:
        flags.append("timestamp_reversed:pointer_before_assign")
    if progress is not None and claim is not None and progress < claim:
        flags.append("timestamp_reversed:progress_before_claim")
    if done is not None and progress is not None and done < progress:
        flags.append("timestamp_reversed:done_before_progress")
    if checkpoint is not None and assign is not None \
            and checkpoint < assign:
        flags.append("timestamp_reversed:checkpoint_before_assign")
    return flags


def _latencies(ts):
    def seconds(later, earlier):
        if ts.get(later) is None or ts.get(earlier) is None:
            return None
        return (ts[later] - ts[earlier]).total_seconds()
    return {
        "assign_to_claim_s": seconds("claim_ts", "assign_ts"),
        "pointer_to_claim_s": seconds("claim_ts", "pointer_ts"),
        "claim_to_first_progress_s": seconds("first_progress_ts",
                                             "claim_ts"),
    }


def _summarize(values):
    present = [v for v in values if v is not None]
    if not present:
        return {"n": 0, "median_s": None, "max_s": None}
    return {"n": len(present),
            "median_s": statistics.median(present),
            "max_s": max(present)}


def normalize_event_id(value):
    """Canonical event_id for dedupe: collapse all whitespace runs."""
    return " ".join(value.split()) if isinstance(value, str) else value


def evaluate(samples, min_clean=MIN_CLEAN_DEFAULT):
    """Classify samples and build the measurement report."""
    if not isinstance(samples, list):
        raise ValueError("samples must be a list")
    event_counts = Counter(
        normalize_event_id(s.get("event_id")) for s in samples
        if isinstance(s, dict) and isinstance(s.get("event_id"), str))
    duplicate_event_ids = {eid for eid, n in event_counts.items() if n > 1}

    classified = []
    for index, sample in enumerate(samples):
        errors, ts = validate_schema(sample)
        entry = {
            "index": index,
            "event_id": normalize_event_id(sample.get("event_id"))
            if isinstance(sample, dict) else None,
            "role": sample.get("role") if isinstance(sample, dict) else None,
            "group": sample.get("group")
            if isinstance(sample, dict) else None,
        }
        if errors:
            entry.update(status="invalid", errors=errors, flags=[],
                         latencies=None)
        else:
            flags = confounder_flags(sample, ts, duplicate_event_ids)
            entry.update(
                status="confounded" if flags else "clean",
                errors=[], flags=flags, latencies=_latencies(ts))
        classified.append(entry)

    groups = {}
    for group in GROUPS:
        members = [c for c in classified if c["group"] == group]
        clean = [c for c in members if c["status"] == "clean"]
        groups[group] = {
            "n_total": len(members),
            "n_clean": len(clean),
            "n_confounded": sum(1 for c in members
                                if c["status"] == "confounded"),
            "n_invalid": sum(1 for c in members
                             if c["status"] == "invalid"),
            "assign_to_claim": _summarize(
                c["latencies"]["assign_to_claim_s"] for c in clean),
            "pointer_to_claim": _summarize(
                c["latencies"]["pointer_to_claim_s"] for c in clean),
            "claim_to_first_progress": _summarize(
                c["latencies"]["claim_to_first_progress_s"] for c in clean),
        }

    invalid = [c for c in classified if c["status"] == "invalid"]
    enough = all(groups[g]["n_clean"] >= min_clean for g in GROUPS)
    # The primary metric must actually exist on both sides; a clean
    # count without assign->claim latencies can never be conclusive
    # (and must not crash comparing a None median).
    metric_ready = all(
        groups[g]["assign_to_claim"]["n"] >= min_clean
        and groups[g]["assign_to_claim"]["median_s"] is not None
        for g in GROUPS)
    if invalid:
        verdict = {"status": "invalid_samples", "winner": None,
                   "reason": "schema-invalid samples present; fix the "
                             "sample source before measuring"}
    elif not enough or not metric_ready:
        verdict = {"status": "insufficient", "winner": None,
                   "reason": f"fewer than {min_clean} clean samples "
                             "with a primary assign_to_claim metric "
                             "in at least one group; no winner "
                             "declared"}
    else:
        median_a = groups["A"]["assign_to_claim"]["median_s"]
        median_b = groups["B"]["assign_to_claim"]["median_s"]
        winner = "tie" if median_a == median_b else (
            "A" if median_a < median_b else "B")
        verdict = {"status": "conclusive", "winner": winner,
                   "primary_metric": "assign_to_claim median_s (clean only)",
                   "reason": "both groups meet the clean-sample floor"}
    return {
        "min_clean_per_group": min_clean,
        "n_samples": len(samples),
        "samples": classified,
        "groups": groups,
        "verdict": verdict,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("input", help="samples JSON file, or - for stdin")
    parser.add_argument("--min-clean", type=int,
                        default=MIN_CLEAN_DEFAULT,
                        help="clean samples required per group "
                             f"(default {MIN_CLEAN_DEFAULT})")
    args = parser.parse_args(argv)
    if args.min_clean < 1:
        print(json.dumps({"ok": False,
                          "error": "--min-clean must be >= 1"}))
        return 3
    try:
        raw = sys.stdin.read() if args.input == "-" else \
            open(args.input, encoding="utf-8").read()
        payload = parse_payload(raw)
        samples = payload.get("samples") if isinstance(payload, dict) \
            else payload
        report = evaluate(samples, min_clean=args.min_clean)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        print(json.dumps({"ok": False, "error": f"malformed input: {exc}"}))
        return 3
    # ensure_ascii (default) so an echoed invalid string (e.g. a lone
    # surrogate in event_id/role) can never crash report printing.
    print(json.dumps(report, indent=1, sort_keys=True))
    return 2 if report["verdict"]["status"] == "invalid_samples" else 0


if __name__ == "__main__":
    raise SystemExit(main())
