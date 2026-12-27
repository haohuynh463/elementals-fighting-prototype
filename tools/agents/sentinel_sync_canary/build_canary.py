#!/usr/bin/env python3
"""Sync/canary gate for the canonical Sentinel anti-flap + trace schema.

Issue #259, event gameplay-sync-canary-antiflap-trace-mainff81701-20261227-1106.
Dev-Gameplay side of PR #275 (Sentinel anti-flap) + PR #276 (trace
schema/fixtures), built from main ff8170175b1df743323c65f433d988ca0749ac38.

What this proves, without touching production wiring:
1. Exact bytes: every file in tools/agents/emergency_sentinel/manifest.json
   matches its pinned byte count + sha256, and the trace-schema files
   (not covered by that manifest) match the pins below. A canonical
   change must update manifest/pins in the same PR or this canary fails
   closed -- that drift signal is the point of the sync canary.
2. Anti-flap behaviour of the canonical sentinel.run, driven poll by
   poll (supervisor re-arm after every exit) on a fake Atom feed:
   replay/refire of the same role+token+seq after CLAIM, dip-then-rise
   inside the cooldown, token change / back to zero / re-issue, stale
   replay of another token, legitimate seq reset, missing-token no-op,
   and explicit rearm firing exactly once. Each scenario declares its
   expected wake keys; duplicate_wake and missed are counted, both
   must be 0.
3. Trace schema fail-closed: a valid START/EXIT chain passes
   validate_chain + the strict fallback gate, and every malformed
   mutation (one per schema item) is rejected with an error code,
   never an exception.
4. Pickup/overhead: per-scenario poll count, wake count and measured
   wall overhead; detection poll index at the canonical 20s interval
   bounds simulated pickup latency.

Residual (not claimed here): production wiring of this canary into
every role's sync path, and the live trace sink/emitter, stay with
Lead/Dev-Platform. This module is advisory until Lead wires it into
CI/sync; running it locally or in a PR is the evidence, not a rollout.
"""
from __future__ import annotations

import argparse
import copy
import gc
import hashlib
import importlib.util
import json
import math
import os
import sys
import tempfile
import time
import warnings

MANIFEST_PATH = "tools/agents/emergency_sentinel/manifest.json"
# Trace-schema files are not in the emergency_sentinel manifest; pin
# them here so a silent drift in either canonical half fails the canary.
PINNED_TRACE_FILES = {
    "tools/lead_automation/sentinel_trace_schema.py": (
        23421,
        "88d70e88f5d8b1236f2de93132eb5d353a13c254a5951987010183f3d8d58038"),
    "tools/lead_automation/test_sentinel_trace_schema.py": (
        15653,
        "214ad6a92d25aae93ec9cee630580f8daf3665e73274a06f235f31ccef7282cd"),
    "docs/agents/sentinel-trace-schema.md": (
        7366,
        "43fa53eef2289ffe09906831206b45f983f7173f455df6659ce3392e2fb8445d"),
    MANIFEST_PATH: (
        1214,
        "6b22bdb2a05e4b91af6d83f13173310952b8cdccd1c83491f53ba6687168863f"),
}
POLL_INTERVAL_S = 20
# A pickup sample is assign->CLAIM latency. Anything beyond a day is
# a stale/incident record, not a latency sample; capping it also keeps
# median/p95/max overflow-safe by construction.
MAX_PICKUP_SECONDS = 86400.0
# A manifest byte count beyond this is corrupt, not a real repo file;
# rejecting it structurally also keeps huge-int manifest values from
# reaching any arithmetic or formatting path.
MAX_MANIFEST_BYTES = (1 << 63) - 1
_HEX_DIGITS = frozenset("0123456789abcdef")


def repo_root(start=None):
    here = os.path.dirname(os.path.abspath(start or __file__))
    return os.path.abspath(os.path.join(here, "..", "..", ".."))


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _safe_repr(value, limit=80):
    """repr() that cannot raise or explode on adversarial values
    (e.g. an int with more digits than the int<->str limit)."""
    try:
        text = repr(value)
    except Exception:
        return f"<{type(value).__name__}>"
    if len(text) > limit:
        return text[:limit] + "..."
    return text


def _manifest_path_error(path):
    """None if path is a plain relative repo path, else a reason.
    Absolute paths, backslashes, empty/dot/dot-dot segments and NUL
    are all corrupt: a manifest must never point outside the root."""
    if not isinstance(path, str) or not path:
        return "path_not_nonempty_string"
    if "\x00" in path or "\\" in path or path.startswith("/"):
        return "path_not_relative"
    if len(path) >= 2 and path[1] == ":":
        return "path_not_relative"
    for segment in path.split("/"):
        if segment in ("", ".", ".."):
            return "path_traversal_or_empty_segment"
    return None


def _validate_manifest(manifest):
    """Structural validation. Returns (entries, errors) where entries
    maps repo_path -> (bytes, sha256). Any structural defect is a
    manifest_malformed:... error and yields no entries at all, so a
    corrupt manifest can never partially check out as ok."""
    if not isinstance(manifest, dict):
        return {}, [f"manifest_malformed:root_not_object:"
                    f"{type(manifest).__name__}"]
    if "files" not in manifest:
        return {}, ["manifest_malformed:missing_files"]
    files = manifest["files"]
    if not isinstance(files, list):
        return {}, [f"manifest_malformed:files_not_list:"
                    f"{type(files).__name__}"]
    if not files:
        # An empty manifest would check only the pinned files and
        # silently pass the canonical files it exists to cover.
        return {}, ["manifest_malformed:files_empty"]
    errors = []
    entries = {}
    for index, entry in enumerate(files):
        if not isinstance(entry, dict):
            errors.append(f"manifest_malformed:entry[{index}]_not_object:"
                          f"{type(entry).__name__}")
            continue
        missing = [field for field in ("repo_path", "bytes", "sha256")
                   if field not in entry]
        if missing:
            errors.append(f"manifest_malformed:entry[{index}]_missing:"
                          + ",".join(missing))
            continue
        extra = sorted(set(entry) - {"repo_path", "bytes", "sha256"})
        if extra:
            errors.append(f"manifest_malformed:entry[{index}]_extra:"
                          + ",".join(extra))
            continue
        path, want_bytes, want_sha = (entry["repo_path"],
                                      entry["bytes"], entry["sha256"])
        path_error = _manifest_path_error(path)
        if path_error:
            errors.append(f"manifest_malformed:entry[{index}]_{path_error}:"
                          f"{_safe_repr(path)}")
            continue
        if (isinstance(want_bytes, bool)
                or not isinstance(want_bytes, int)
                or want_bytes < 0 or want_bytes > MAX_MANIFEST_BYTES):
            errors.append(f"manifest_malformed:entry[{index}]_bytes:"
                          f"{_safe_repr(want_bytes)}")
            continue
        if (not isinstance(want_sha, str) or len(want_sha) != 64
                or any(c not in _HEX_DIGITS for c in want_sha)):
            errors.append(f"manifest_malformed:entry[{index}]_sha256:"
                          f"{_safe_repr(want_sha)}")
            continue
        if path in entries:
            errors.append(f"manifest_malformed:duplicate_path:{path}")
            continue
        entries[path] = (want_bytes, want_sha)
    if errors:
        return {}, errors
    return entries, []


def verify_exact_bytes(root):
    """Return (checked, errors): manifest files + pinned trace files.

    Fail-closed: an unreadable or structurally corrupt manifest
    returns manifest_unreadable:/manifest_malformed: errors and no
    checked entries, never an exception, and no manifest path is
    read unless it validated as a plain relative repo path whose
    resolved location stays inside root."""
    errors = []
    checked = []
    try:
        root = os.fspath(root)
    except Exception:
        return checked, [f"manifest_unreadable:root_type:"
                         f"{type(root).__name__}"]
    if not isinstance(root, str) or not root:
        return checked, [f"manifest_unreadable:root_type:"
                         f"{type(root).__name__}"]
    manifest_file = os.path.join(root, MANIFEST_PATH)
    try:
        with open(manifest_file, "rb") as f:
            manifest = json.loads(f.read().decode("utf-8"))
    except Exception as e:  # unreadable manifest = fail closed
        return checked, [f"manifest_unreadable:{_safe_repr(e)}"]
    entries, structural_errors = _validate_manifest(manifest)
    if structural_errors:
        return checked, structural_errors
    for path, pin in PINNED_TRACE_FILES.items():
        if path in entries and entries[path] != pin:
            # A manifest entry must not override the pin for the
            # manifest itself or a trace file with its own values.
            return checked, [
                f"manifest_malformed:pin_conflict:{path}"]
        entries.setdefault(path, pin)
    root_real = os.path.realpath(root)
    for path in sorted(entries):
        want_bytes, want_sha = entries[path]
        full = os.path.join(root, path)
        # A symlinked component must not smuggle the read outside
        # root even when the manifest path itself looked relative.
        if os.path.commonpath([root_real,
                               os.path.realpath(full)]) != root_real:
            errors.append(f"manifest_malformed:path_outside_root:{path}")
            continue
        try:
            with open(full, "rb") as f:
                data = f.read()
        except OSError as e:
            errors.append(f"missing:{path}:{e.errno}")
            continue
        got_sha = _sha256(data)
        ok = len(data) == want_bytes and got_sha == want_sha
        checked.append({"path": path, "bytes": len(data),
                        "sha256": got_sha, "ok": ok})
        if not ok:
            errors.append(
                f"drift:{path}:bytes {len(data)}!={want_bytes} "
                f"sha256 {got_sha}!={want_sha}")
    return checked, errors


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_canonical(root):
    sentinel = _load_module(
        "canary_sentinel",
        os.path.join(root, "tools/agents/emergency_sentinel/sentinel.py"))
    trace = _load_module(
        "canary_trace_schema",
        os.path.join(root, "tools/lead_automation/sentinel_trace_schema.py"))
    return sentinel, trace


def _atom(title):
    return ("<feed><id>feed</id><title>feed</title>"
            f"<entry><id>h1</id><title>{title}</title></entry></feed>")


def _title(seq, token):
    if token is None:  # title without this role's token at all
        return f"agent-status s{seq} l=0 p=0 t=0 q=0 c=0"
    return f"agent-status s{seq} l=0 g={token} p=0 t=0 q=0 c=0"


class _Clock:
    def __init__(self):
        self.t = 0.0
        self.wall = 1_700_000_000.0

    def mono(self):
        return self.t

    def sleep(self, s):
        self.t += s
        self.wall += s

    def wall_fn(self):
        return self.wall


def drive(sentinel, steps, role="gameplay"):
    """One poll per supervisor re-arm; steps are (seq, token) or
    ("rearm", key). Returns (wake_keys, detection_polls, polls)."""
    wakes, detection, polls = [], [], 0
    clock = _Clock()
    with tempfile.TemporaryDirectory() as state_dir:
        for step in steps:
            if step[0] == "rearm":
                with open(os.path.join(
                        state_dir, f"sentinel-{role}.rearm"), "w") as f:
                    f.write(step[1])
                continue
            title = _title(step[0], step[1])
            polls += 1
            with warnings.catch_warnings():
                # canonical run() leaves its lock file to GC; the
                # ResourceWarning is canonical noise, not a canary fault
                warnings.simplefilter("ignore", ResourceWarning)
                code, out = sentinel.run(
                    role, state_dir, poll_s=POLL_INTERVAL_S,
                    max_runtime_s=0,
                    fetcher=lambda url, etag, t=title: (200, _atom(t),
                                                        '"e"'),
                    sleep=clock.sleep, clock=clock.mono,
                    wall=clock.wall_fn)
            gc.collect()  # canonical run() leaves its lock file to GC
            if code == 0:
                wakes.append(out["key"])
                detection.append(polls)
            elif code != 3:
                wakes.append(f"exit{code}:{out.get('result')}")
    return wakes, detection, polls


# (name, steps, expected wake keys) -- token identity is (role, token, seq)
SCENARIOS = [
    ("replay_refire_after_claim",
     [(1, 0), (2, 259), (2, 259), (2, 259)],
     ["gameplay|259"]),
    ("dip_then_rise_in_cooldown",
     [(10, 0), (11, 259), (9, 0), (11, 259), (10, 0), (11, 259)],
     ["gameplay|259"]),
    ("token_change_zero_reissue",
     [(20, 0), (21, 259), (22, 0), (23, 259), (24, 260), (25, 0),
      (26, 260)],
     ["gameplay|259", "gameplay|259", "gameplay|260", "gameplay|260"]),
    ("stale_replay_other_token",
     [(40, 0), (41, 259), (39, 123), (41, 259)],
     ["gameplay|259"]),
    ("seq_reset_new_token_two_polls",
     [(100, 0), (101, 259), (5, 777), (5, 777), (5, 777)],
     ["gameplay|259", "gameplay|777"]),
    ("missing_token_is_noop",
     [(30, 0), (31, None), (32, 259), (33, None), (32, 259)],
     ["gameplay|259"]),
    ("explicit_rearm_fires_once",
     [(50, 0), (51, 259), ("rearm", "gameplay|259"), (51, 259),
      (51, 259)],
     ["gameplay|259", "gameplay|259"]),
]


def run_scenarios(sentinel):
    results = []
    for name, steps, expected in SCENARIOS:
        started = time.perf_counter()
        wakes, detection, polls = drive(sentinel, steps)
        overhead_ms = round((time.perf_counter() - started) * 1000, 3)
        duplicate = max(0, len(wakes) - len(expected)) \
            if wakes[:len(expected)] == expected else \
            sum(1 for w in wakes if wakes.count(w) > expected.count(w))
        missed = sum(1 for e in expected if wakes.count(e) < expected.count(e))
        results.append({
            "name": name, "polls": polls, "wakes": wakes,
            "expected_wakes": expected,
            "duplicate_wake": duplicate, "missed": missed,
            "detection_polls": detection,
            "simulated_pickup_max_s": POLL_INTERVAL_S,
            "overhead_ms": overhead_ms,
            "ok": wakes == expected and duplicate == 0 and missed == 0,
        })
    return results


_HASH = "b66b74ce" + "0" * 56


def _start(run, prev, started, gap, **over):
    rec = {
        "schema_version": "sentinel-trace/1", "record_type": "START",
        "chain_id": "chain-gameplay-canary", "run_id": run,
        "previous_run_id": prev, "role": "gameplay",
        "sentinel_version": "emergency-sentinel-v1",
        "sentinel_hash": _HASH, "started_at": started,
        "poll_interval_seconds": 20, "max_runtime_seconds": 1500,
        "gap_seconds": gap,
    }
    if prev is None:
        rec["chain_start_reason"] = "first_run"
    rec.update(over)
    return rec


def _exit(run, prev, started, ended, reason="timeout", polls=74, **over):
    rec = {
        "schema_version": "sentinel-trace/1", "record_type": "EXIT",
        "chain_id": "chain-gameplay-canary", "run_id": run,
        "previous_run_id": prev, "role": "gameplay",
        "sentinel_version": "emergency-sentinel-v1",
        "sentinel_hash": _HASH, "started_at": started,
        "ended_at": ended, "poll_interval_seconds": 20,
        "max_runtime_seconds": 1500, "poll_count": polls,
        "last_seen_token": "0", "last_seen_seq": 1640,
        "exit_reason": reason, "event_id": None, "wake_source": None,
        "error_code": None,
    }
    rec.update(over)
    return rec


def valid_chain():
    return [
        _start("run-001", None, "2026-12-26T18:35:00Z", None),
        _exit("run-001", None, "2026-12-26T18:35:00Z",
              "2026-12-26T19:00:00Z"),
        _start("run-002", "run-001", "2026-12-26T19:00:20Z", 20),
        _exit("run-002", "run-001", "2026-12-26T19:00:20Z",
              "2026-12-26T19:13:07Z", reason="event", polls=39,
              last_seen_token="27546", last_seen_seq=1646,
              event_id="gameplay-sync-canary-antiflap-trace-20261227",
              wake_source="sentinel"),
        _start("run-003", "run-002", "2026-12-26T19:14:00Z", 53),
        _exit("run-003", "run-002", "2026-12-26T19:14:00Z",
              "2026-12-26T19:39:00Z", last_seen_seq=1646),
        _start("run-004", "run-003", "2026-12-26T19:39:30Z", 30),
        _exit("run-004", "run-003", "2026-12-26T19:39:30Z",
              "2026-12-26T20:04:30Z", last_seen_seq=1646),
    ]


def _mutations():
    """One malformed mutation per schema item; each must fail closed."""
    def mut(fn):
        chain = valid_chain()
        fn(chain)
        return chain
    return [
        ("missing_field", mut(lambda c: c[0].pop("role"))),
        ("extra_field_on_start",
         mut(lambda c: c[0].update(ended_at="2026-12-26T19:00:00Z"))),
        ("gap_on_exit", mut(lambda c: c[1].update(gap_seconds=0))),
        ("forbidden_secret_field",
         mut(lambda c: c[0].update(api_key="x"))),
        ("bad_schema_version",
         mut(lambda c: c[0].update(schema_version="sentinel-trace/2"))),
        ("bad_role", mut(lambda c: c[0].update(role="nobody"))),
        ("bad_sentinel_hash",
         mut(lambda c: c[0].update(sentinel_hash="zz"))),
        ("bad_started_at",
         mut(lambda c: c[0].update(started_at="2026-12-26 18:35"))),
        ("bad_poll_interval",
         mut(lambda c: c[0].update(poll_interval_seconds=0))),
        ("bool_poll_interval",
         mut(lambda c: c[0].update(poll_interval_seconds=True))),
        ("chain_start_without_reason",
         mut(lambda c: c[0].pop("chain_start_reason"))),
        ("gap_unexplained_over_threshold",
         mut(lambda c: c[2].update(gap_seconds=9999))),
        ("event_exit_without_event_id",
         mut(lambda c: c[3].update(event_id=None))),
        ("event_exit_wrong_wake_source",
         mut(lambda c: c[3].update(wake_source="hook"))),
        ("error_code_on_event_exit",
         mut(lambda c: c[3].update(error_code="boom"))),
        ("bad_last_seen_token",
         mut(lambda c: c[3].update(last_seen_token="not-a-token!"))),
        ("bool_last_seen_seq",
         mut(lambda c: c[3].update(last_seen_seq=True))),
        ("poll_count_infeasible",
         mut(lambda c: c[1].update(poll_count=3))),
        ("duplicate_run_record",
         mut(lambda c: c.append(copy.deepcopy(c[0])))),
        ("seq_regression",
         mut(lambda c: c[7].update(last_seen_seq=1000))),
        # overdue only judged against an explicit now (grace 180s)
        ("start_without_exit", valid_chain()[:-1],
         "2026-12-26T21:00:00Z"),
        ("not_a_record", ["nope"]),
        ("empty_chain", []),
    ]


def run_trace_canary(trace):
    chain = valid_chain()
    valid_errors = trace.validate_chain(chain)
    gate = trace.fallback_reduction_gate(chain, now="2026-12-26T20:05:00Z")
    mutations = []
    for mutation in _mutations():
        name, records = mutation[0], mutation[1]
        now = mutation[2] if len(mutation) > 2 else None
        try:
            errors = trace.validate_chain(records, now=now)
            rejected = bool(errors)
            detail = errors[:3]
        except Exception as e:  # raising instead of rejecting = fault
            rejected, detail = False, [f"exception:{e!r}"]
        mutations.append({"name": name, "rejected": rejected,
                          "errors": detail})
    return {
        "valid_chain_errors": valid_errors,
        "fallback_gate_pass": bool(gate.get("pass")),
        "mutations": mutations,
        "mutations_rejected": sum(1 for m in mutations if m["rejected"]),
        "mutations_total": len(mutations),
        "ok": (not valid_errors and gate.get("pass")
               and all(m["rejected"] for m in mutations)),
    }



class MalformedPickupSeconds(ValueError):
    """Pickup samples failed the finite/non-negative/capped contract."""


def validate_pickup_seconds(samples):
    """Return sorted float samples, or raise MalformedPickupSeconds.

    The container must be a list or tuple of samples: a bare string
    is not iterated character by character, and bytes/dict/set/
    generator/None containers are malformed, not silently coerced.
    Every sample must be a real number (bool is not a number here) or
    a decimal string for one, finite, >= 0 and <= MAX_PICKUP_SECONDS.
    Ints are range-checked before float() so a huge int such as
    10**400 is malformed, never an OverflowError. NaN/Infinity
    spellings, overflow spellings such as 1e400, negative values,
    empty tokens, underscore numerals and non-numeric text are all
    malformed: the canary must fail closed instead of summarising
    them into a passing report with non-strict JSON. No exception
    type other than MalformedPickupSeconds escapes this API.
    """
    if not isinstance(samples, (list, tuple)):
        raise MalformedPickupSeconds(
            f"malformed_pickup_seconds:container:"
            f"{type(samples).__name__}")
    values = []
    for sample in samples:
        if isinstance(sample, bool) or sample is None:
            raise MalformedPickupSeconds(
                f"malformed_pickup_seconds:{_safe_repr(sample)}")
        if isinstance(sample, str):
            token = sample.strip()
            if not token or "_" in token:
                raise MalformedPickupSeconds(
                    f"malformed_pickup_seconds:{_safe_repr(sample)}")
            try:
                value = float(token)
            except (ValueError, OverflowError):
                raise MalformedPickupSeconds(
                    f"malformed_pickup_seconds:"
                    f"{_safe_repr(sample)}") from None
        elif isinstance(sample, int):
            # Range-check as int first: float(10**400) would raise
            # OverflowError instead of the contract error.
            if sample < 0 or sample > MAX_PICKUP_SECONDS:
                raise MalformedPickupSeconds(
                    f"malformed_pickup_seconds:{_safe_repr(sample)}")
            value = float(sample)
        elif isinstance(sample, float):
            value = sample
        else:
            raise MalformedPickupSeconds(
                f"malformed_pickup_seconds:{_safe_repr(sample)}")
        if (not math.isfinite(value) or value < 0
                or value > MAX_PICKUP_SECONDS):
            raise MalformedPickupSeconds(
                f"malformed_pickup_seconds:{_safe_repr(sample)}")
        values.append(value)
    return sorted(values)


def parse_pickup_seconds(raw):
    """Parse the CLI comma list; empty string means no samples, but an
    empty token inside a non-empty list (``210,,538``, trailing comma)
    is malformed rather than silently dropped. A non-string raw
    value is malformed too, never an AttributeError."""
    if not isinstance(raw, str):
        raise MalformedPickupSeconds(
            f"malformed_pickup_seconds:non_string:"
            f"{type(raw).__name__}")
    if raw == "":
        return []
    return validate_pickup_seconds(raw.split(","))


def summarise_pickup_seconds(samples):
    values = validate_pickup_seconds(samples)
    if not values:
        return {}
    mid = len(values) // 2
    if len(values) % 2:
        median = values[mid]
    else:
        # Halve before adding so the median cannot overflow even if
        # the cap above is ever raised.
        median = values[mid - 1] / 2.0 + values[mid] / 2.0
    return {
        "n": len(values),
        "median_s": median,
        "p95_s": values[min(len(values) - 1, int(0.95 * len(values)))],
        "max_s": values[-1],
    }


def run_canary(root=None, pickup_seconds=()):
    # Validate the pickup seam first: malformed samples fail closed
    # before any canary work, never summarise into ok=true.
    pickup = summarise_pickup_seconds(pickup_seconds)
    root = root or repo_root()
    started = time.perf_counter()
    checked, byte_errors = verify_exact_bytes(root)
    # A corrupt tree (bad manifest, missing canonical modules) must
    # report ok=false, not raise out of run_canary: the CLI contract
    # is exit 2 with one strict-JSON line, no traceback.
    error = None
    scenarios = []
    trace_result = {"ok": False, "valid_chain_errors": [],
                    "fallback_gate_pass": False, "mutations": [],
                    "mutations_rejected": 0, "mutations_total": 0}
    try:
        sentinel, trace = load_canonical(root)
        scenarios = run_scenarios(sentinel)
        trace_result = run_trace_canary(trace)
    except Exception as e:
        error = _safe_repr(e, limit=300)
    overhead_ms = round((time.perf_counter() - started) * 1000, 3)
    ok = (error is None and not byte_errors
          and all(s["ok"] for s in scenarios)
          and trace_result["ok"])
    result = {
        "canary": "sentinel-sync-canary",
        "ok": ok,
        "exact_bytes": {"checked": checked, "errors": byte_errors},
        "scenarios": scenarios,
        "duplicate_wake_total": sum(s["duplicate_wake"] for s in scenarios),
        "missed_total": sum(s["missed"] for s in scenarios),
        "trace": trace_result,
        "pickup_seconds": pickup,
        "overhead_ms": overhead_ms,
        "residual": ("production wiring to every role + live trace "
                     "sink/emitter not claimed; advisory until Lead "
                     "wires this canary into sync/CI"),
    }
    if error is not None:
        result["error"] = error
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=None, help="repo root (default: "
                    "three levels above this file)")
    ap.add_argument("--pickup-seconds", default="",
                    help="comma-separated measured pickup samples")
    # Normalise `--pickup-seconds -inf` to the equals form: argparse
    # would otherwise treat a leading-dash sample as an unknown option
    # and print usage instead of the one-line strict JSON contract.
    argv = list(sys.argv[1:] if argv is None else argv)
    normalised = []
    i = 0
    while i < len(argv):
        if argv[i] == "--pickup-seconds" and i + 1 < len(argv):
            normalised.append(f"--pickup-seconds={argv[i + 1]}")
            i += 2
        else:
            normalised.append(argv[i])
            i += 1
    a = ap.parse_args(normalised)
    try:
        pickup = parse_pickup_seconds(a.pickup_seconds)
        result = run_canary(a.root, pickup)
        # allow_nan=False: output is always one line of strict JSON;
        # a non-finite value anywhere fails closed below instead of
        # emitting NaN/Infinity tokens.
        line = json.dumps(result, ensure_ascii=False, sort_keys=True,
                          allow_nan=False)
    except Exception as e:  # canary itself must fail closed, one line
        print(json.dumps({"canary": "sentinel-sync-canary", "ok": False,
                          "error": _safe_repr(e, limit=300)},
                         allow_nan=False))
        return 2
    print(line)
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
