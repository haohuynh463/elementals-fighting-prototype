#!/usr/bin/env python3
"""P0 role-key fail-closed + receipt verification + instrumentation (Issue #141).

Canonical, deploy-free guard for the MuseKnock-style signal path:

* ``validate_role_key`` / ``guard_send`` -- a missing, empty, malformed or
  mismatched ``role_key`` (the 2026-12-23 incident: a deploy reset
  ``ELEMENTALS_ROLE_KEY`` to empty and receipts silently vanished) must
  fail closed *before* any send, must never fabricate a receipt, and must
  classify the error.  The key value itself is never echoed in a result.
* ``verify_receipt`` -- after a deploy/signal, the receipt ledger entry
  must match the expected role / event_id / seq exactly.  A missing,
  malformed or mismatched receipt is a deterministic alert/BLOCKED,
  never silence.
* ``build_timeline`` -- instrumentation schema for the
  assign -> webhook -> queue -> send -> destination -> CLAIM segments.
  Every segment carries a timestamp and its clock source; a missing or
  malformed segment is recorded as explicit ``unknown`` -- never
  inferred.  Overhead of building a timeline is measurable
  (``measure_overhead_ms`` / ``--benchmark``).

Malformed receipt/instrumentation input is fail-safe: these functions
return classified alerts instead of raising, so a bad payload cannot
crash the main loop.  This module performs no network, deploy or
signal activity; wiring it into a Worker/hook is a separate gated step.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Only role keys verified in production are pinned here.  An unlisted
# role is unknown and fails closed; callers may pass an explicit
# ``expected`` mapping once Lead verifies another role's key.
KNOWN_ROLE_KEYS = {"platform": "t", "lead": "l"}

SEGMENTS = ("assign", "webhook", "queue", "send", "destination", "claim")


def _result(ok, code, **extra):
    out = {"ok": bool(ok), "code": code}
    out.update(extra)
    return out


def validate_role_key(role, role_key, expected=None):
    """Classify ``role_key`` for ``role`` without echoing the value."""
    mapping = KNOWN_ROLE_KEYS if expected is None else expected
    if not isinstance(role, str) or not role.strip():
        return _result(False, "role_missing", alert=True, blocked=True)
    role = role.strip().lower()
    if not isinstance(mapping, dict) or role not in mapping:
        return _result(False, "role_unknown", role=role, alert=True, blocked=True)
    if role_key is None:
        return _result(False, "role_key_missing", role=role, alert=True, blocked=True)
    if not isinstance(role_key, str):
        return _result(False, "role_key_malformed", role=role, alert=True, blocked=True)
    if role_key.strip() == "":
        return _result(False, "role_key_empty", role=role, alert=True, blocked=True)
    if len(role_key) != 1 or not ("a" <= role_key <= "z"):
        return _result(False, "role_key_malformed", role=role, alert=True, blocked=True)
    if role_key != mapping[role]:
        return _result(False, "role_key_mismatch", role=role, alert=True, blocked=True)
    return _result(True, "role_key_ok", role=role, alert=False, blocked=False)


def guard_send(role, role_key, send_fn, expected=None):
    """Run ``send_fn`` only when the role key is valid (fail-closed).

    On an invalid key ``send_fn`` is never called and no receipt is
    fabricated (``receipt`` is ``None``).  A ``send_fn`` exception is
    classified, not propagated, and also yields no receipt.
    """
    verdict = validate_role_key(role, role_key, expected=expected)
    if not verdict["ok"]:
        return _result(False, verdict["code"], role=verdict.get("role"),
                       alert=True, blocked=True, sent=False, receipt=None)
    try:
        receipt = send_fn()
    except Exception as exc:  # fail-safe: classify, never crash caller
        return _result(False, "send_failed", role=verdict["role"], alert=True,
                       blocked=True, sent=False, receipt=None,
                       error_type=type(exc).__name__)
    return _result(True, "sent", role=verdict["role"], alert=False,
                   blocked=False, sent=True, receipt=receipt)


def verify_receipt(receipt, *, role, event_id, seq):
    """Verify a receipt-ledger entry against role/event_id/seq.

    Missing/malformed/mismatched receipts return a deterministic
    alert/BLOCKED classification; this function never raises and never
    treats absence as success.
    """
    expected = {"role": role, "event_id": event_id, "seq": seq}
    if receipt is None:
        return _result(False, "receipt_missing", alert=True, blocked=True,
                       expected=expected)
    if not isinstance(receipt, dict):
        return _result(False, "receipt_malformed", alert=True, blocked=True,
                       expected=expected)
    for field in ("role", "event_id", "seq"):
        if field not in receipt or receipt[field] is None:
            return _result(False, "receipt_field_missing", field=field,
                           alert=True, blocked=True, expected=expected)
    # bool is an int subclass; a boolean seq is malformed, not seq 0/1.
    if isinstance(receipt["seq"], bool) or not isinstance(receipt["seq"], int) \
            or receipt["seq"] <= 0:
        return _result(False, "receipt_seq_malformed", alert=True,
                       blocked=True, expected=expected)
    if not isinstance(receipt["role"], str) or not isinstance(receipt["event_id"], str):
        return _result(False, "receipt_malformed", alert=True, blocked=True,
                       expected=expected)
    for field in ("role", "event_id", "seq"):
        if receipt[field] != expected[field]:
            return _result(False, "receipt_mismatch", field=field, alert=True,
                           blocked=True, expected=expected,
                           actual={field: receipt[field]})
    return _result(True, "receipt_ok", alert=False, blocked=False,
                   expected=expected)


def _parse_ts(value):
    """Parse an ISO-8601 timestamp with tz; return None if malformed."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None  # naive clock: source unknown, do not guess a zone
    return parsed.astimezone(timezone.utc)


def build_timeline(events):
    """Build the assign..CLAIM instrumentation timeline, fail-safe.

    ``events`` maps a segment name to ``{"ts": iso8601, "clock": source}``
    (a bare ISO string is accepted, clock ``unknown``).  Missing or
    malformed segments become explicit ``unknown``; deltas are computed
    only between consecutive known segments, never across a gap by
    inference.  Non-dict input yields an all-unknown timeline + alert.
    """
    alerts = []
    if not isinstance(events, dict):
        alerts.append("instrumentation_malformed")
        events = {}
    segments = {}
    for name in SEGMENTS:
        raw = events.get(name)
        ts_text, clock = None, "unknown"
        if isinstance(raw, dict):
            ts_text = raw.get("ts")
            if isinstance(raw.get("clock"), str) and raw["clock"].strip():
                clock = raw["clock"].strip()
        elif isinstance(raw, str):
            ts_text = raw
        elif raw is not None:
            alerts.append(f"segment_malformed:{name}")
        parsed = _parse_ts(ts_text)
        if parsed is None:
            if raw is not None and f"segment_malformed:{name}" not in alerts:
                alerts.append(f"segment_unknown:{name}")
            segments[name] = {"ts": None, "clock": "unknown",
                              "status": "unknown"}
        else:
            segments[name] = {
                "ts": parsed.isoformat().replace("+00:00", "Z"),
                "clock": clock, "status": "known", "_epoch": parsed.timestamp(),
            }
    deltas = {}
    for prev, cur in zip(SEGMENTS, SEGMENTS[1:]):
        if segments[prev]["status"] == segments[cur]["status"] == "known":
            deltas[f"{prev}->{cur}"] = round(
                segments[cur]["_epoch"] - segments[prev]["_epoch"], 3)
        else:
            deltas[f"{prev}->{cur}"] = None
    total = None
    if segments["assign"]["status"] == segments["claim"]["status"] == "known":
        total = round(segments["claim"]["_epoch"]
                      - segments["assign"]["_epoch"], 3)
    for seg in segments.values():
        seg.pop("_epoch", None)
    return {"segments": segments, "deltas_s": deltas,
            "assign_to_claim_s": total, "alerts": alerts}


def measure_overhead_ms(events, iterations=200):
    """Median-ish mean wall time to build one timeline, in ms."""
    iterations = max(1, int(iterations))
    start = time.perf_counter()
    for _ in range(iterations):
        build_timeline(events)
    return round((time.perf_counter() - start) * 1000.0 / iterations, 4)


def _fixture():
    return {
        "assign": {"ts": "2026-12-24T02:04:46Z", "clock": "github"},
        "webhook": {"ts": "2026-12-24T02:04:58Z", "clock": "github"},
        "queue": None,
        "send": {"ts": "2026-12-24T02:05:10Z", "clock": "worker"},
        "destination": None,
        "claim": {"ts": "2026-12-24T02:13:14Z", "clock": "github"},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--benchmark", action="store_true")
    parser.add_argument("--checksum", action="store_true")
    args = parser.parse_args(argv)
    if args.checksum:
        print(hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
        return 0
    timeline = build_timeline(_fixture())
    out = {
        "role_key_empty": validate_role_key("platform", ""),
        "receipt_missing": verify_receipt(
            None, role="t", event_id="fixture", seq=1),
        "timeline": timeline,
    }
    if args.benchmark or args.dry_run:
        out["overhead_ms_per_timeline"] = measure_overhead_ms(_fixture())
    print(json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
