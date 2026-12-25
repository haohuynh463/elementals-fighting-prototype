#!/usr/bin/env python3
"""Watchdog production wiring for coordinator takeover (Issue #141).

PR #214 merged ``coordinator_takeover.py`` as the enforcement core, but
nothing in the running path called it: a merged module nobody invokes
does not stop a dead CLAIM from hanging silently. This module is the
production entrypoint the 60-second Lead watchdog hook calls next to
``watchdog.py``:

    python3 tools/lead_automation/watchdog_takeover.py tick \
        --state <deployed-state.json> --events <events.json> \
        --now <epoch> --status-updated-at <epoch>

Contract:

* Ingest is idempotent. Every input record carries a ``trace_id``;
  a record whose ``trace_id`` was already processed (duplicate
  CLAIM/PR/trace delivery) is suppressed and counted, never acted on
  twice. Coordinator-level duplicate suppression still applies below.
* Empty heartbeats are rejected at the source
  (``reject_empty_heartbeat``) and do not reset any ladder: a
  heartbeat record must carry a non-empty ``progress`` or ``next_step``
  field to count as a sign of life.
* ``run_ended`` records (run finished with no DONE/BLOCKED/HANDOFF)
  are forwarded to the coordinator, which emits one incident plus
  fence+1 takeover on the tick -- never silence, never a repeat
  incident for the same dead run.
* A stale STATUS snapshot only reconciles: the tick emits
  ``reconcile_stale_status``, expectations are kept, terminal (DONE)
  events are never deleted or re-registered, and ping/takeover wait
  for a fresh snapshot.
* Emitted actions are deduplicated by a persisted key
  (event/action/fence/ping_count), so re-running the same tick after
  a hook retry does not double-ping or double-escalate.
* State is persisted atomically (temp file + replace) after every
  tick, including fences, so a watchdog restart does not resurrect a
  taken-over run.

Deployed sync (``sync`` subcommand) is exact-bytes: a checksum
manifest lists repo_path/local_name/sha256; dry-run is the default and
writes nothing; ``--apply`` verifies every source hash before writing
anything, backs up replaced files, atomically replaces, re-verifies,
and rolls back from the backups on any failure. A source whose bytes
do not match the manifest blocks the whole sync -- partial sync is
never reported as production.

This module posts no comments and wakes no worker by itself; it emits
the action records the hook/Lead acts on (ping/escalate/takeover).
"""

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from coordinator_takeover import Coordinator  # noqa: E402
from fault_injection import Deadlines  # noqa: E402

STATE_VERSION = 1
RECORD_KINDS = ("assign", "ack", "claim", "heartbeat", "checkpoint",
                "done", "blocked", "handoff", "run_ended")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class WatchdogTakeover:
    """Stateful production adapter around ``Coordinator``."""

    def __init__(self, deadlines: Deadlines = Deadlines()):
        self.deadlines = deadlines
        self.coordinator = Coordinator(deadlines=deadlines)
        self.processed_trace_ids: set = set()
        self.emitted_action_keys: set = set()
        self.counters = {
            "duplicate_records_suppressed": 0,
            "empty_heartbeats_rejected": 0,
            "records_rejected": 0,
        }

    # -- persistence ----------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "version": STATE_VERSION,
            "coordinator": self.coordinator.to_dict(),
            "processed_trace_ids": sorted(self.processed_trace_ids),
            "emitted_action_keys": sorted(self.emitted_action_keys),
            "counters": dict(self.counters),
        }

    @classmethod
    def from_dict(cls, data: dict,
                  deadlines: Deadlines = Deadlines()) -> "WatchdogTakeover":
        if data.get("version") != STATE_VERSION:
            raise ValueError(
                f"unsupported watchdog takeover state version "
                f"{data.get('version')!r}")
        adapter = cls(deadlines=deadlines)
        adapter.coordinator = Coordinator.from_dict(
            data["coordinator"], deadlines=deadlines)
        adapter.processed_trace_ids = set(data["processed_trace_ids"])
        adapter.emitted_action_keys = set(data["emitted_action_keys"])
        adapter.counters.update(data.get("counters", {}))
        return adapter

    def save(self, path: str) -> None:
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self.to_dict(), handle, sort_keys=True)
                handle.write("\n")
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    @classmethod
    def load(cls, path: str,
             deadlines: Deadlines = Deadlines()) -> "WatchdogTakeover":
        if not os.path.exists(path):
            return cls(deadlines=deadlines)
        with open(path, encoding="utf-8") as handle:
            return cls.from_dict(json.load(handle), deadlines=deadlines)

    # -- ingest ---------------------------------------------------------
    def ingest(self, record: dict) -> dict:
        """Apply one production record; returns a result dict.

        Required fields: trace_id, event_id, kind, at (epoch seconds).
        ``assign`` also needs owner; worker traces need fence.
        """
        trace_id = record.get("trace_id")
        event_id = record.get("event_id")
        kind = record.get("kind")
        at = record.get("at")
        if not trace_id or not event_id or kind not in RECORD_KINDS \
                or not isinstance(at, (int, float)):
            self.counters["records_rejected"] += 1
            return {"accepted": False, "action": "reject_malformed_record",
                    "event_id": event_id, "kind": kind,
                    "reason": "missing trace_id/event_id/kind/at"}
        if trace_id in self.processed_trace_ids:
            self.counters["duplicate_records_suppressed"] += 1
            return {"accepted": False, "action": "suppress_duplicate",
                    "event_id": event_id, "kind": kind,
                    "reason": "duplicate_trace_id_suppressed"}
        # Mark processed before applying: a crash after this point must
        # not re-apply the same record on hook retry.
        self.processed_trace_ids.add(trace_id)

        if kind == "assign":
            owner = record.get("owner")
            if not owner:
                self.counters["records_rejected"] += 1
                return {"accepted": False,
                        "action": "reject_malformed_record",
                        "event_id": event_id, "kind": kind,
                        "reason": "assign_without_owner"}
            result = self.coordinator.register(
                event_id, owner, at=float(at),
                fence=int(record.get("fence", 1)))
        elif kind == "run_ended":
            result = self.coordinator.report_run_ended(
                event_id, fence=int(record.get("fence", 0)),
                blocked_internally=bool(record.get("blocked_internally")))
        else:
            if kind == "heartbeat" and not (
                    str(record.get("progress") or "").strip()
                    or str(record.get("next_step") or "").strip()):
                self.counters["empty_heartbeats_rejected"] += 1
                return {"accepted": False,
                        "action": "reject_empty_heartbeat",
                        "event_id": event_id, "kind": kind,
                        "reason": "heartbeat_without_progress_or_next_step"}
            result = self.coordinator.accept_trace(
                event_id, kind, float(at),
                fence=int(record.get("fence", 0)),
                owner=record.get("owner"))
        if not result.accepted and result.action != "suppress_duplicate":
            self.counters["records_rejected"] += 1
        return {"accepted": result.accepted, "action": result.action,
                "event_id": event_id, "kind": kind,
                "fence": result.fence,
                "current_fence": result.current_fence,
                "state": result.state, "reason": result.reason}

    # -- tick -----------------------------------------------------------
    def tick(self, now: float, *, status_updated_at: float | None = None,
             trace_lag_s: float = 0.0) -> list:
        """One watchdog tick; returns newly emitted action dicts only.

        Stale STATUS (older than ``status_stale_s``) reconciles and
        blocks ping/takeover inside the coordinator; expectations and
        terminal events are preserved either way.
        """
        status_age_s = 0.0
        if status_updated_at is not None:
            status_age_s = max(0.0, now - float(status_updated_at))
        actions = self.coordinator.tick(
            float(now), status_age_s=status_age_s,
            trace_lag_s=trace_lag_s)
        emitted = []
        for action in actions:
            key = "|".join((action.event_id, action.action,
                            str(action.fence), str(action.ping_count),
                            str(action.new_fence)))
            if key in self.emitted_action_keys:
                continue
            self.emitted_action_keys.add(key)
            emitted.append({
                "action": action.action, "event_id": action.event_id,
                "owner": action.owner, "fence": action.fence,
                "new_fence": action.new_fence, "at": action.at,
                "ping_count": action.ping_count, "reason": action.reason,
                "status_age_s": status_age_s,
            })
        return emitted

    def run_tick(self, records, now: float, *,
                 status_updated_at: float | None = None) -> dict:
        results = [self.ingest(record) for record in records]
        actions = self.tick(now, status_updated_at=status_updated_at)
        return {"ingest": results, "actions": actions,
                "counters": dict(self.counters)}


# -- deployed sync ------------------------------------------------------

class SyncBlocked(Exception):
    """Sync cannot be proven exact; caller must report BLOCKED."""


def sync_deployed(manifest: dict, source_dir: str, deployed_dir: str,
                  *, apply: bool = False, now: float | None = None) -> dict:
    """Exact-bytes sync of deployed copies against a checksum manifest.

    Dry-run (default) writes nothing. Apply verifies all source
    hashes first, backs up, atomically replaces, re-verifies, and
    rolls back on failure.
    """
    stamp = time.strftime("%Y%m%d%H%M%S",
                          time.gmtime(now if now is not None else time.time()))
    plan = []
    for entry in manifest["files"]:
        repo_path = entry["repo_path"]
        local_name = entry["local_name"]
        expected = entry["sha256"]
        source_path = os.path.join(source_dir, repo_path)
        deployed_path = os.path.join(deployed_dir, local_name)
        if not os.path.exists(source_path):
            raise SyncBlocked(f"source_missing:{repo_path}")
        with open(source_path, "rb") as handle:
            source_bytes = handle.read()
        source_sha = sha256_hex(source_bytes)
        if source_sha != expected:
            raise SyncBlocked(
                f"source_hash_mismatch:{repo_path}:{source_sha}!={expected}")
        before_sha = None
        if os.path.exists(deployed_path):
            with open(deployed_path, "rb") as handle:
                before_sha = sha256_hex(handle.read())
        plan.append({
            "repo_path": repo_path, "local_name": local_name,
            "expected_sha256": expected, "source_sha256": source_sha,
            "deployed_before_sha256": before_sha,
            "action": "skip" if before_sha == expected else "copy",
            "_source_bytes": source_bytes,
            "_deployed_path": deployed_path,
        })
    report = {"mode": "apply" if apply else "dry_run",
              "version": manifest.get("version"),
              "files": [{k: v for k, v in item.items()
                         if not k.startswith("_")} for item in plan],
              "rollback": "backups .bak-<UTC stamp> next to each file; "
                          "restore by copying back"}
    if not apply:
        return report
    os.makedirs(deployed_dir, exist_ok=True)
    backups = []
    try:
        for item in plan:
            if item["action"] == "skip":
                continue
            deployed_path = item["_deployed_path"]
            if os.path.exists(deployed_path):
                backup = f"{deployed_path}.bak-{stamp}"
                with open(deployed_path, "rb") as handle:
                    old = handle.read()
                with open(backup, "wb") as handle:
                    handle.write(old)
                backups.append((deployed_path, backup))
            else:
                backups.append((deployed_path, None))
            fd, tmp = tempfile.mkstemp(dir=deployed_dir, suffix=".tmp")
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(item["_source_bytes"])
                os.replace(tmp, deployed_path)
            except BaseException:
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise
            with open(deployed_path, "rb") as handle:
                after_sha = sha256_hex(handle.read())
            if after_sha != item["expected_sha256"]:
                raise SyncBlocked(
                    f"verify_failed:{item['local_name']}:{after_sha}")
            for file_report in report["files"]:
                if file_report["local_name"] == item["local_name"]:
                    file_report["deployed_after_sha256"] = after_sha
                    file_report["backup"] = (
                        f"{deployed_path}.bak-{stamp}"
                        if item["deployed_before_sha256"] else None)
    except BaseException:
        for deployed_path, backup in reversed(backups):
            if backup and os.path.exists(backup):
                with open(backup, "rb") as handle:
                    old = handle.read()
                with open(deployed_path, "wb") as handle:
                    handle.write(old)
            elif backup is None and os.path.exists(deployed_path):
                os.unlink(deployed_path)
        raise
    return report


# -- fault-injection harness (production path) --------------------------

def simulate_production(scenario: str,
                        deadlines: Deadlines = Deadlines()) -> dict:
    """Replay one fault through the adapter (ingest + tick + persist).

    Every scenario must end in a deterministic terminal/takeover
    outcome, never silence.
    """
    adapter = WatchdogTakeover(deadlines=deadlines)
    event = f"watchdog-prod-{scenario}"
    timeline = []

    def ingest(trace_id, kind, at, **extra):
        record = {"trace_id": trace_id, "event_id": event, "kind": kind,
                  "at": at}
        record.update(extra)
        result = adapter.ingest(record)
        timeline.append({"at": at, "ingest": kind,
                         "action": result["action"],
                         "accepted": result["accepted"]})
        return result

    def tick(now, status_updated_at=None):
        actions = adapter.tick(now, status_updated_at=status_updated_at)
        for action in actions:
            timeline.append({"at": now, "action": action["action"],
                             "fence": action["fence"],
                             "new_fence": action["new_fence"],
                             "ping_count": action["ping_count"]})
        return actions

    d = deadlines
    ingest("t-assign", "assign", 0.0, owner="Dev-Gameplay")
    if scenario == "dead_claim":
        tick(d.ack_s + 1)
        tick(d.ack_s + 1 + d.ping_interval_s)
        tick(d.ack_s + 1 + 2 * d.ping_interval_s)
    elif scenario == "ping_no_wake":
        ingest("t-claim", "claim", 30.0, fence=1)
        now = 30.0 + d.heartbeat_s + 1
        tick(now)
        tick(now + d.ping_interval_s)
        tick(now + 2 * d.ping_interval_s)
    elif scenario == "duplicate_claim_pr":
        ingest("t-claim", "claim", 30.0, fence=1)
        ingest("t-claim", "claim", 40.0, fence=1)          # same trace_id
        ingest("t-claim-2", "claim", 50.0, fence=1)        # duplicate kind
        ingest("t-done", "done", 60.0, fence=1)
        ingest("t-done", "done", 70.0, fence=1)            # duplicate DONE
        tick(10 ** 6)
    elif scenario == "stale_status":
        ingest("t-claim", "claim", 30.0, fence=1)
        ingest("t-done", "done", 60.0, fence=1)
        # Stale STATUS must not delete the DONE expectation or
        # re-create the event; a fresh tick stays quiet (terminal).
        tick(d.done_s + 9999, status_updated_at=0.0)
        ingest("t-assign-2", "assign", d.done_s + 10000,
               owner="Dev-Gameplay")
        tick(d.done_s + 10001)
    elif scenario == "empty_heartbeat":
        ingest("t-claim", "claim", 30.0, fence=1)
        ingest("t-hb-empty", "heartbeat", 800.0, fence=1, progress="  ")
        now = 30.0 + d.heartbeat_s + 1
        tick(now)
        tick(now + d.ping_interval_s)
        tick(now + 2 * d.ping_interval_s)
    elif scenario == "end_without_terminal":
        ingest("t-claim", "claim", 30.0, fence=1)
        ingest("t-end", "run_ended", 300.0, fence=1,
               blocked_internally=True)
        tick(360.0)
        tick(420.0)  # incident must not repeat for the dead run
    elif scenario == "stale_fence_returns":
        ingest("t-claim", "claim", 30.0, fence=1)
        now = 30.0 + d.heartbeat_s + 1
        tick(now)
        tick(now + d.ping_interval_s)
        tick(now + 2 * d.ping_interval_s)  # takeover fence 2
        ingest("t-old-done", "done", now + 2 * d.ping_interval_s + 10,
               fence=1)
        ingest("t-new-claim", "claim", now + 2 * d.ping_interval_s + 20,
               fence=2)
        ingest("t-new-done", "done", now + 2 * d.ping_interval_s + 30,
               fence=2)
    else:
        raise ValueError(f"unknown scenario {scenario!r}")

    tracked = adapter.coordinator.tracked[event]
    return {"scenario": scenario, "timeline": timeline,
            "final_state": tracked.assignment.state,
            "fence": tracked.fence,
            "takeover_count": tracked.takeover_count,
            "counters": dict(adapter.counters)}


SCENARIOS = ("dead_claim", "ping_no_wake", "duplicate_claim_pr",
             "stale_status", "empty_heartbeat", "end_without_terminal",
             "stale_fence_returns")


def measure_overhead(n_assignments: int = 200, rounds: int = 20) -> dict:
    adapter = WatchdogTakeover()
    for index in range(n_assignments):
        adapter.ingest({"trace_id": f"t-{index}",
                        "event_id": f"event-{index}", "kind": "assign",
                        "at": 0.0, "owner": "Dev-Gameplay"})
    samples = []
    for round_index in range(rounds):
        start = time.perf_counter()
        adapter.tick(10.0 + round_index)
        samples.append((time.perf_counter() - start) * 1000.0)
    samples.sort()
    return {"assignments": n_assignments, "rounds": rounds,
            "median_ms": samples[len(samples) // 2],
            "max_ms": samples[-1]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    tick_parser = sub.add_parser("tick")
    tick_parser.add_argument("--state", required=True)
    tick_parser.add_argument("--events", help="JSON list of records")
    tick_parser.add_argument("--now", type=float, default=None)
    tick_parser.add_argument("--status-updated-at", type=float, default=None)

    sync_parser = sub.add_parser("sync")
    sync_parser.add_argument("--manifest", required=True)
    sync_parser.add_argument("--source-dir", required=True)
    sync_parser.add_argument("--deployed-dir", required=True)
    sync_parser.add_argument("--apply", action="store_true")

    sim_parser = sub.add_parser("simulate")
    sim_parser.add_argument("scenario", choices=SCENARIOS + ("all",))

    sub.add_parser("benchmark")
    args = parser.parse_args(argv)

    if args.command == "tick":
        adapter = WatchdogTakeover.load(args.state)
        records = []
        if args.events:
            with open(args.events, encoding="utf-8") as handle:
                records = json.load(handle)
        now = args.now if args.now is not None else time.time()
        report = adapter.run_tick(
            records, now, status_updated_at=args.status_updated_at)
        adapter.save(args.state)
        print(json.dumps(report, sort_keys=True))
        return 0
    if args.command == "sync":
        with open(args.manifest, encoding="utf-8") as handle:
            manifest = json.load(handle)
        try:
            report = sync_deployed(manifest, args.source_dir,
                                   args.deployed_dir, apply=args.apply)
        except SyncBlocked as exc:
            print(json.dumps({"blocked": str(exc)}, sort_keys=True))
            return 2
        print(json.dumps(report, sort_keys=True))
        return 0
    if args.command == "simulate":
        scenarios = SCENARIOS if args.scenario == "all" else (args.scenario,)
        print(json.dumps([simulate_production(name) for name in scenarios],
                         sort_keys=True))
        return 0
    if args.command == "benchmark":
        print(json.dumps(measure_overhead(), sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
