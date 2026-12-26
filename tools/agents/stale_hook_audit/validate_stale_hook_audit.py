#!/usr/bin/env python3
"""Stale-hook audit gate (Issue #259, PR #261 fix round).

Classifies a hook/watchdog snapshot as ``fresh`` / ``stale`` /
``invalid``. The production caller is
``tools/lead_automation/watchdog_takeover.py``: its ping/takeover
tick runs this gate first and, on anything but ``fresh``, emits a
single ``stale_hook_gate_blocked`` action with ``writes: 0`` -- no
ingest, no state save, no ping/escalate/takeover.

Strict nested schema (QA FAIL 8089916578 on head 81d729b):

* exact keys at every level; unknown/extra nested keys are invalid;
* ``hook.watchdog_checked_at`` is the only optional field: absent
  falls back to ``polled_at``, but present-and-null/empty/wrong-type
  is invalid (absent is not null);
* ``reason`` must be a non-blank string without control characters
  or surrogates;
* common preflight: duplicate JSON keys, surrogate/control in any
  string (keys included), huge ints, NaN/Infinity, deep nesting,
  wrong types and unknown keys all fail closed as ``invalid``.
  There is no path field in the schema, so a path-shaped value can
  only arrive via an unknown key, which is rejected.
"""

import argparse
import json
import re
import sys
from datetime import datetime

SHA = re.compile(r"[0-9a-f]{40}\Z")
MAX_INT = 2_147_483_647
MAX_TEXT_BYTES = 65_536
MAX_DEPTH = 32
MAX_REASON_LEN = 200

TOP_KEYS = {"hook", "observed", "thresholds"}
HOOK_REQUIRED = {"polled_at", "status_seq", "main_sha", "reason"}
HOOK_OPTIONAL = {"watchdog_checked_at"}
OBSERVED_KEYS = {"checked_at", "status_seq", "main_sha", "open_prs"}
THRESHOLD_KEYS = {"max_payload_age_s", "max_seq_lag"}


def _bad_string(value):
    """True for non-str, surrogate, or control-char strings."""
    if not isinstance(value, str):
        return True
    for ch in value:
        code = ord(ch)
        if 0xD800 <= code <= 0xDFFF:  # surrogate
            return True
        if code < 0x20 or code == 0x7F:  # control
            return True
    return False


def _scan_strings(node, depth=0):
    """Preflight: depth bound + surrogate/control in keys/values."""
    if depth > MAX_DEPTH:
        return "deep"
    if isinstance(node, dict):
        for key, value in node.items():
            if _bad_string(key):
                return "string"
            found = _scan_strings(value, depth + 1)
            if found:
                return found
    elif isinstance(node, (list, tuple)):
        for value in node:
            found = _scan_strings(value, depth + 1)
            if found:
                return found
    elif isinstance(node, str):
        if _bad_string(node):
            return "string"
    elif isinstance(node, float):
        return "type"  # no float field exists; NaN/inf land here too
    return None


def _is_int(value):
    return (isinstance(value, int) and not isinstance(value, bool)
            and 0 <= value <= MAX_INT)


def _timestamp(value):
    if _bad_string(value) or not value.strip():
        raise ValueError("timestamp")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("timestamp")
    return parsed.timestamp()


def classify(payload):
    """Return {classification, errors, writes: 0}; never raises."""
    invalid = lambda errors: {  # noqa: E731
        "classification": "invalid",
        "errors": sorted(set(errors)), "writes": 0}
    if not isinstance(payload, dict):
        return invalid(["not_object"])
    preflight = _scan_strings(payload)
    if preflight:
        return invalid([preflight])
    if set(payload) != TOP_KEYS:
        return invalid(["keys"])
    hook, observed, thresholds = (payload["hook"], payload["observed"],
                                  payload["thresholds"])
    if not all(isinstance(x, dict)
               for x in (hook, observed, thresholds)):
        return invalid(["type"])
    errors = []
    if not HOOK_REQUIRED <= set(hook) <= HOOK_REQUIRED | HOOK_OPTIONAL:
        errors.append("hook_keys")
    if set(observed) != OBSERVED_KEYS:
        errors.append("observed_keys")
    if set(thresholds) != THRESHOLD_KEYS:
        errors.append("thresholds_keys")
    if errors:
        return invalid(errors)
    try:
        polled = _timestamp(hook["polled_at"])
        checked = _timestamp(observed["checked_at"])
        if "watchdog_checked_at" in hook:
            # Present means present: null/empty/wrong-type is invalid,
            # never silently treated as absent.
            watchdog = _timestamp(hook["watchdog_checked_at"])
        else:
            watchdog = polled
    except Exception:
        return invalid(["timestamp"])
    for value in (hook["status_seq"], observed["status_seq"],
                  observed["open_prs"], thresholds["max_payload_age_s"],
                  thresholds["max_seq_lag"]):
        if not _is_int(value):
            errors.append("int")
    for value in (hook["main_sha"], observed["main_sha"]):
        if _bad_string(value) or not SHA.fullmatch(value):
            errors.append("sha")
    reason = hook["reason"]
    if (_bad_string(reason) or not reason.strip()
            or len(reason) > MAX_REASON_LEN):
        errors.append("reason")
    if errors:
        return invalid(errors)
    stale = []
    if (checked - polled > thresholds["max_payload_age_s"]
            or checked - watchdog > thresholds["max_payload_age_s"]):
        stale.append("payload_age")
    if polled > checked or watchdog > checked:
        stale.append("future_timestamp")
    lag = observed["status_seq"] - hook["status_seq"]
    if lag > thresholds["max_seq_lag"]:
        stale.append("seq_lag")
    if lag < 0:
        stale.append("seq_future")
    if hook["main_sha"] != observed["main_sha"]:
        stale.append("main_mismatch" if lag else "inconsistent_main")
    return {"classification": "stale" if stale else "fresh",
            "errors": stale, "writes": 0}


def _reject_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate_key")
        obj[key] = value
    return obj


def _reject_constant(value):
    raise ValueError("constant")


def parse_snapshot_text(text):
    """Strict JSON parse: size/depth bound, duplicate keys, NaN/inf.

    Raises ValueError on any preflight failure; callers fail closed.
    """
    if not isinstance(text, str):
        raise ValueError("type")
    if len(text.encode("utf-8", "surrogatepass")) > MAX_TEXT_BYTES:
        raise ValueError("huge")
    depth = 0
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                raise ValueError("deep")
        elif ch in "]}":
            depth -= 1
    return json.loads(text, object_pairs_hook=_reject_duplicate_keys,
                      parse_constant=_reject_constant)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    args = parser.parse_args(argv)
    try:
        with open(args.input, encoding="utf-8") as handle:
            payload = parse_snapshot_text(handle.read())
    except Exception as exc:
        print(json.dumps({"classification": "invalid",
                          "errors": [type(exc).__name__], "writes": 0}))
        return 2
    result = classify(payload)
    print(json.dumps(result))
    return 0 if result["classification"] == "fresh" else 2


if __name__ == "__main__":
    sys.exit(main())
