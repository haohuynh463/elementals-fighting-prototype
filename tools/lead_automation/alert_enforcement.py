#!/usr/bin/env python3
"""Alert-enforcement gate wired into the Lead watchdog (Issue #259).

Production contract (Lead ASSIGN 8088674936 A1-A5 + fencing AMENDMENT
8089359128, QA FAIL 8089298638 on the earlier pure-gate stub):

* A1: an overdue expectation produces an actionable alert with
  ``report_to_hao: true`` no later than deadline + 2 watchdog polls
  (60s each; the two-confirmation rule lives in ``watchdog.py``),
  and re-escalates every ``ESCALATE_EVERY_S`` (900s) until a real
  trace lands.  ``decide_alert`` owns the escalation bucket math so
  the watchdog and any other caller dedupe identically.
* A2: duplicate Lead runs produce exactly one alert per
  ``event_id+kind+deadline+generation`` (plus one per escalation
  bucket).  ``ack_rearmed`` is always ``false`` here: an alert or a
  ping/decision reusing the event never resets the silence clock.
* A3: ``classify_stale`` is the shared stale classifier: a snapshot
  checked more than ``STALE_AFTER_S`` (180s) ago, from the future
  beyond skew, or with a superseded ``seq`` is a stale replay and
  must not ping/report; a fresh snapshot still alerts.  ``seq`` and
  ``current_seq`` must come from independent sources (observed seq
  vs persisted seq-max state -- never the same parse twice).
  Missing-seq policy: both ``seq`` and ``current_seq`` absent means
  the caller has no seq source, so freshness is judged by
  ``checked_at`` alone (``fresh_no_seq``) and a fresh alert is never
  suppressed indefinitely for lack of seq; exactly one of the pair
  present is malformed and fails closed (``invalid``).
* A4: traces are ingested by ``watchdog.ingest_traces`` *before*
  this decision; a valid trace at/after the deadline suppresses the
  alert for exactly that event/generation.  Empty, schema-invalid,
  wrong role/event/fence traces never extend (watchdog CG-1/CG-5).
* Fencing: the dedupe key includes ``generation``.  A stale
  generation is ``stale_replay`` and never suppresses or completes
  the current generation's alert; a future/unissued or malformed
  generation is rejected.  ``ack_rearmed`` never resets generation.

Boundary validation is fail-closed and total: NaN/Inf/huge-int/bool/
wrong-type numbers, lone-surrogate/control/non-ASCII event ids, and
malformed ``checked_at``/``seq``/``generation`` return a deterministic
``invalid`` decision instead of raising or false-passing.  The CLI
reads one JSON object on stdin, rejects duplicate keys, unknown
fields and deep nesting with exit 2 and one ASCII JSON line.
"""

from __future__ import annotations

import json
import math
import sys

STALE_AFTER_S = 180
MAX_FUTURE_SKEW_S = 60
ESCALATE_EVERY_S = 900
MAX_EPOCH = 10 ** 15
ALERT_KINDS = ("ack", "heartbeat")
_CLI_FIELDS = {
    "now", "deadline", "last_trace", "checked_at", "seq",
    "current_seq", "event_id", "seen", "generation",
    "current_generation", "kind",
}


def _num(value):
    """Finite, sane-magnitude int/float (never bool), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if abs(value) > MAX_EPOCH:
        return None
    return value


def _int(value):
    """Strict int (never bool/float/str), sane magnitude, else None."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if abs(value) > MAX_EPOCH:
        return None
    return value


def valid_event_id(value) -> bool:
    """Printable ASCII, no whitespace/control/surrogate, bounded."""
    if not isinstance(value, str) or not (1 <= len(value) <= 200):
        return False
    try:
        value.encode("ascii")
    except (UnicodeEncodeError, ValueError):
        return False
    return all(33 <= ord(ch) <= 126 for ch in value)


def classify_stale(now, checked_at, seq, current_seq):
    """Shared stale classifier (A3).

    Returns ``{"stale": bool, "reason": str}``.  Malformed input is
    stale (fail closed): a caller that cannot prove freshness must
    not ping/report from that snapshot.  The one exception is the
    missing-seq policy: ``seq`` and ``current_seq`` both ``None``
    (caller has no seq source at all) judges freshness by
    ``checked_at`` alone, so a fresh alert is not suppressed
    indefinitely; exactly one of the pair present is malformed.
    ``seq``/``current_seq`` must be independent observations --
    passing the same parsed value for both self-certifies and is a
    caller bug (see the hook wiring), not freshness proof.
    """
    now_n = _num(now)
    checked_n = _num(checked_at)
    if now_n is None or checked_n is None:
        return {"stale": True, "reason": "invalid"}
    if (seq is None) != (current_seq is None):
        return {"stale": True, "reason": "invalid"}
    seq_i = _int(seq) if seq is not None else None
    current_i = _int(current_seq) if current_seq is not None else None
    if seq is not None and (seq_i is None or current_i is None
                            or seq_i < 0 or current_i < 0):
        return {"stale": True, "reason": "invalid"}
    if checked_n > now_n + MAX_FUTURE_SKEW_S:
        return {"stale": True, "reason": "future_checked_at"}
    if now_n - checked_n > STALE_AFTER_S:
        return {"stale": True, "reason": "stale_checked_at"}
    if seq_i is None:
        return {"stale": False, "reason": "fresh_no_seq"}
    if seq_i < current_i:
        return {"stale": True, "reason": "superseded_seq"}
    return {"stale": False, "reason": "fresh"}


def _decision(alert, reason, **extra):
    out = {"alert": bool(alert), "reason": reason,
           "report_to_hao": bool(alert), "actionable": bool(alert),
           "ack_rearmed": False, "escalate_every_s": ESCALATE_EVERY_S}
    out.update(extra)
    return out


def decide_alert(now, deadline, last_trace, checked_at, seq,
                 current_seq, event_id, seen=None, generation=1,
                 current_generation=1, kind="heartbeat"):
    """One alert decision; never raises on boundary input.

    ``seen`` is a caller-persisted set of dedupe keys; the winning
    key is added exactly once, so a duplicate Lead run with the same
    persisted ``seen`` gets ``duplicate`` and a run 900s later gets
    the next escalation bucket instead of a permanent duplicate.
    """
    now_n = _num(now)
    deadline_n = _num(deadline)
    trace_n = _num(last_trace)
    gen = _int(generation)
    current_gen = _int(current_generation)
    if now_n is None or deadline_n is None or trace_n is None \
            or gen is None or current_gen is None \
            or gen < 1 or current_gen < 1 \
            or kind not in ALERT_KINDS \
            or not valid_event_id(event_id):
        return _decision(False, "invalid")
    if seen is not None and not isinstance(seen, (set, frozenset)):
        return _decision(False, "invalid")
    if gen < current_gen:
        return _decision(False, "stale_replay", generation=gen,
                         current_generation=current_gen)
    if gen > current_gen:
        return _decision(False, "unissued_generation", generation=gen,
                         current_generation=current_gen)
    stale = classify_stale(now_n, checked_at, seq, current_seq)
    if stale["stale"]:
        return _decision(False, stale["reason"], generation=gen)
    if trace_n > now_n + MAX_FUTURE_SKEW_S:
        return _decision(False, "invalid", generation=gen)
    if trace_n >= deadline_n:
        # A real trace at/after the deadline was ingested before the
        # decision (A4): suppress exactly this event/generation.
        return _decision(False, "trace", generation=gen)
    if now_n < deadline_n:
        return _decision(False, "not_due", generation=gen)
    bucket = int((now_n - deadline_n) // ESCALATE_EVERY_S)
    key = (event_id, kind, int(deadline_n), gen, bucket)
    if seen is not None and key in seen:
        return _decision(False, "duplicate", generation=gen,
                         bucket=bucket, key=key,
                         next_escalation_at=int(
                             deadline_n + (bucket + 1) * ESCALATE_EVERY_S))
    if isinstance(seen, set):
        seen.add(key)
    return _decision(True, "overdue", generation=gen, bucket=bucket,
                     escalation=bucket > 0, key=key,
                     next_escalation_at=int(
                         deadline_n + (bucket + 1) * ESCALATE_EVERY_S))


def alert_key(event_id, kind, deadline, generation, bucket=0):
    """Persisted dedupe key string; generation always included."""
    base = f"{event_id}:{kind}:{int(deadline)}:f{int(generation)}"
    return base if not bucket else f"{base}:esc{int(bucket)}"


def enqueue_pending_alert(queue, alert, now):
    """Pending-alert queue (A1): dedupe by alert_key, keep order.

    Returns ``(queue, added)``.  Malformed queue entries are dropped
    rather than crashing the watchdog loop; a malformed alert is
    never enqueued.
    """
    clean = [entry for entry in (queue or [])
             if isinstance(entry, dict) and entry.get("alert_key")]
    if not isinstance(alert, dict) or not alert.get("alert_key") \
            or _num(now) is None:
        return clean, False
    if any(entry["alert_key"] == alert["alert_key"] for entry in clean):
        return clean, False
    entry = {
        "alert_key": alert["alert_key"],
        "event_id": alert.get("event_id"),
        "role": alert.get("role"),
        "kind": alert.get("kind"),
        "generation": alert.get("generation", alert.get("fence")),
        "deadline_epoch": alert.get("deadline_epoch"),
        "enqueued_at_epoch": int(now),
        "next_escalation_at": alert.get("next_escalation_at"),
        "report_to_hao": True,
    }
    clean.append(entry)
    return clean, True


def clear_pending_alerts(queue, event_id, kind=None, generation=None):
    """Drop pending alerts resolved by a real trace/DONE.

    Generation-scoped when given: clearing an old generation never
    clears the current generation's pending alert, and vice versa.
    """
    kept = []
    for entry in queue or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("event_id") == event_id \
                and (kind is None or entry.get("kind") == kind) \
                and (generation is None
                     or entry.get("generation") == generation):
            continue
        kept.append(entry)
    return kept


def _no_duplicates(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate key: {key}")
        obj[key] = value
    return obj


def _depth(value, limit=20):
    if isinstance(value, dict):
        return 1 + max((_depth(v, limit) for v in value.values()),
                       default=0)
    if isinstance(value, list):
        return 1 + max((_depth(v, limit) for v in value), default=0)
    return 0


def run_cli(stdin_text):
    """(exit_code, one-line ASCII JSON) for one stdin JSON object."""
    try:
        payload = json.loads(stdin_text,
                             object_pairs_hook=_no_duplicates)
    except (ValueError, RecursionError):
        return 2, json.dumps({"alert": False, "reason": "invalid_json"},
                             ensure_ascii=True, separators=(",", ":"))
    if not isinstance(payload, dict) or _depth(payload) > 20 \
            or set(payload) - _CLI_FIELDS:
        return 2, json.dumps({"alert": False, "reason": "invalid_schema"},
                             ensure_ascii=True, separators=(",", ":"))
    seen_raw = payload.get("seen", [])
    # Validate every seen element's type before hashing: a nested
    # list/dict element (valid JSON, wrong schema) must be exit 2
    # with one ASCII JSON line, never an unhashable-type traceback.
    def _valid_seen_item(item):
        if not isinstance(item, list) or len(item) != 5:
            return False
        event_id, kind, deadline, generation, bucket = item
        return (valid_event_id(event_id)
                and kind in ALERT_KINDS
                and _int(deadline) is not None and deadline >= 0
                and _int(generation) is not None and generation >= 1
                and _int(bucket) is not None and bucket >= 0)
    if not isinstance(seen_raw, list) or any(
            not _valid_seen_item(item) for item in seen_raw):
        return 2, json.dumps({"alert": False, "reason": "invalid_schema"},
                             ensure_ascii=True, separators=(",", ":"))
    seen = {tuple(item) for item in seen_raw}
    result = decide_alert(
        payload.get("now"), payload.get("deadline"),
        payload.get("last_trace"), payload.get("checked_at"),
        payload.get("seq"), payload.get("current_seq"),
        payload.get("event_id"), seen=seen,
        generation=payload.get("generation", 1),
        current_generation=payload.get("current_generation", 1),
        kind=payload.get("kind", "heartbeat"))
    if result["reason"] in ("invalid",):
        code = 2
    elif result["alert"]:
        code = 10
    else:
        code = 0
    out = {key: (list(value) if isinstance(value, tuple) else value)
           for key, value in result.items()}
    return code, json.dumps(out, ensure_ascii=True,
                            separators=(",", ":"))


def dry_run() -> dict:
    seen = set()
    first = decide_alert(1000, 900, 0, 1000, 5, 5, "e1", seen)
    dup = decide_alert(1000, 900, 0, 1000, 5, 5, "e1", seen)
    esc = decide_alert(1900, 900, 0, 1900, 5, 5, "e1", seen)
    stale = decide_alert(1000, 900, 0, 700, 5, 5, "e1", set())
    assert first["alert"] and first["report_to_hao"], first
    assert not dup["alert"] and dup["reason"] == "duplicate", dup
    assert esc["alert"] and esc["escalation"], esc
    assert not stale["alert"] and stale["reason"] == "stale_checked_at"
    no_seq = classify_stale(1000, 1000, None, None)
    assert not no_seq["stale"] and no_seq["reason"] == "fresh_no_seq"
    assert classify_stale(1000, 1000, 5, None)["reason"] == "invalid"
    code, _line = run_cli(json.dumps(
        {"now": 1000, "deadline": 900, "last_trace": 0,
         "checked_at": 1000, "seq": 5, "current_seq": 5,
         "event_id": "e1",
         "seen": [[["x"], "heartbeat", 900, 1, 0]]}))
    assert code == 2, code
    return {"source": "alert_enforcement_dry_run", "ok": True,
            "cases": ["overdue_report_to_hao", "duplicate_dedupe",
                      "escalation_900s", "stale_checked_at_rejected",
                      "fresh_no_seq_not_suppressed",
                      "cli_seen_nested_rejected"],
            "network_requests": 0}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv == ["--dry-run"]:
        print(json.dumps(dry_run(), ensure_ascii=True,
                         separators=(",", ":")))
        return 0
    if argv:
        print(json.dumps({"alert": False, "reason": "invalid_args"},
                         ensure_ascii=True, separators=(",", ":")))
        return 2
    code, line = run_cli(sys.stdin.read())
    print(line)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
