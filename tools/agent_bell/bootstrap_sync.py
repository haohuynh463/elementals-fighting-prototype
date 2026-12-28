#!/usr/bin/env python3
"""Canonical self-sync/verify bootstrap for agent_bell + watchdog (#141).

Every worker role (gameplay/presentation/platform/qa/content/flex) and Lead run
this at the start of a turn instead of relying on the agent remembering to
sync. It compares the deployed local copies against
``tools/agent_bell/CANONICAL_MANIFEST.json`` on ``main`` (version + sha256
per file):

- match            -> verified, exit 0, nothing written;
- mismatch/missing -> download the canonical bytes from ``main``, verify
  sha256 against the manifest, back up the old file, atomically replace;
- fetch/hash failure, or ``--check-only`` with a mismatch -> exit 2
  (BLOCKED); helper files are not written (only the guard state/audit
  record the consumed card, see below). All downloads are fetched and verified
  before any file is written, so a partial failure never leaves a
  half-synced helper.

Approval-card machine guard (Issue #141,
``presentation-approval-card-bootstrap-guard-20261226-0626``): running
this script can itself cost an approval card in the worker runtime, and
parallel runs repeating ``--check-only`` generated three cards for one
already-synced helper. The guard therefore enforces, at the source:

- parallel dedupe lock: one run per deployed directory; a concurrent
  run exits 2 ``duplicate_run_in_progress`` before any fetch/write, so
  it cannot generate a second card. A lock older than
  ``LOCK_TTL_SECONDS`` is stale and reclaimed once.
- already-verified refusal: after a verified/synced run the deployed
  version + per-file sha256 are recorded in ``.bootstrap-sync-state.json``
  next to the helper. A later check-only/apply whose local files still
  match that recorded canonical checksum is refused at the source --
  no fetch, no privileged re-run -- and returns ``already_verified``
  with the local version/checksum evidence. ``--force`` (Lead-assigned
  re-sync only) bypasses this refusal.
- card budget: a run that actually has to fetch/write consumes one
  card from the batch budget (default 1) recorded in the state file
  and appended to ``.bootstrap-sync-audit.jsonl``. Needing a second
  card in the same batch exits 2 ``card_budget_exceeded`` (BLOCKED)
  instead of generating another card. Only an explicitly announced
  new batch (``--force --new-batch``, Lead-assigned sync event) resets
  the budget.

No secret is read or embedded: the repo is public and canonical bytes are
fetched over HTTPS from raw.githubusercontent.com. A role is only
"synced" when this script reports ``verified``/``synced``/
``already_verified`` for its own deployed directory; nobody may claim
another role synced without that role's own report.
"""

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
import urllib.request
import uuid
from datetime import datetime, timezone, timedelta

RAW_BASE = ("https://raw.githubusercontent.com/haohuynh463/"
            "elementals-fighting-prototype/main/")
MANIFEST_REPO_PATH = "tools/agent_bell/CANONICAL_MANIFEST.json"
ROLES = ("gameplay", "presentation", "platform", "qa", "content", "lead",
         "flex")

LOCK_NAME = ".bootstrap-sync.lock"
STATE_NAME = ".bootstrap-sync-state.json"
AUDIT_NAME = ".bootstrap-sync-audit.jsonl"
LOCK_TTL_SECONDS = 120
DEFAULT_CARD_BUDGET = 1


class BootstrapBlocked(Exception):
    """Sync cannot be proven; caller must report BLOCKED, not proceed."""


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def _now_iso():
    return datetime.now(timezone(timedelta(hours=7))).isoformat()


def default_fetch(repo_path):
    req = urllib.request.Request(RAW_BASE + repo_path,
                                 headers={"User-Agent": "agent-bell-bootstrap"})
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (fixed https host)
        return resp.read()


def load_manifest(fetch):
    try:
        raw = fetch(MANIFEST_REPO_PATH)
    except Exception as exc:  # network/HTTP: fail closed
        raise BootstrapBlocked(f"manifest_fetch_failed:{exc}") from exc
    try:
        manifest = json.loads(raw.decode("utf-8"))
        files = manifest["files"]
        assert isinstance(files, list) and files
        for entry in files:
            assert entry["repo_path"] and entry["local_name"]
            assert len(entry["sha256"]) == 64
    except Exception as exc:
        raise BootstrapBlocked(f"manifest_malformed:{exc}") from exc
    return manifest


def _audit(local_dir, role, event, card_count, **extra):
    record = {"ts": _now_iso(), "role": role, "event": event,
              "card_count": card_count}
    record.update(extra)
    try:
        with open(os.path.join(local_dir, AUDIT_NAME), "a",
                  encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass  # audit must never turn a refusal into a privileged retry
    return record


def _read_state(local_dir):
    path = os.path.join(local_dir, STATE_NAME)
    try:
        with open(path, encoding="utf-8") as fh:
            state = json.load(fh)
        assert isinstance(state, dict)
        return state
    except Exception:
        return None


def _write_state(local_dir, state):
    path = os.path.join(local_dir, STATE_NAME)
    fd, tmp = tempfile.mkstemp(dir=local_dir, prefix=".bootstrap-state-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _acquire_lock(local_dir, role):
    """Exclusive per-directory run lock; returns the lock token.

    A fresh lock means a parallel run already owns this sync: refuse
    deterministically before any fetch/write (no second card). A stale
    lock (owner died) is reclaimed once.
    """
    os.makedirs(local_dir, exist_ok=True)
    lock_path = os.path.join(local_dir, LOCK_NAME)
    token = uuid.uuid4().hex
    for attempt in (0, 1):
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                age = time.time() - os.path.getmtime(lock_path)
            except OSError:
                age = 0
            if attempt == 0 and age > LOCK_TTL_SECONDS:
                try:
                    os.unlink(lock_path)
                except OSError:
                    pass
                continue
            state = _read_state(local_dir) or {}
            _audit(local_dir, role, "duplicate_run_refused",
                   int(state.get("card_count") or 0),
                   lock_age_seconds=round(age, 3))
            raise BootstrapBlocked(
                "duplicate_run_in_progress:another bootstrap_sync run "
                f"holds {LOCK_NAME} (age {age:.0f}s); dedupe exit, "
                "no fetch, no card")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"token": token, "pid": os.getpid(), "role": role,
                       "started_at": _now_iso()}, fh)
        return token
    raise BootstrapBlocked("duplicate_run_in_progress:lock reclaim failed")


def _release_lock(local_dir, token):
    lock_path = os.path.join(local_dir, LOCK_NAME)
    try:
        with open(lock_path, encoding="utf-8") as fh:
            owner = json.load(fh)
        if owner.get("token") == token:
            os.unlink(lock_path)
    except Exception:
        pass


def _local_sha(local_dir, local_name):
    path = os.path.join(local_dir, local_name)
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as fh:
        return sha256_hex(fh.read())


def _already_verified_report(local_dir, role, include_watchdog, state):
    """Local-evidence refusal, or None if a real sync run is needed."""
    if not state or state.get("role") != role:
        return None
    if bool(state.get("include_watchdog")) != bool(include_watchdog):
        return None
    files = state.get("files")
    if not isinstance(files, dict) or not files or not state.get("version"):
        return None
    items = []
    for local_name in sorted(files):
        local_sha = _local_sha(local_dir, local_name)
        if local_sha != files[local_name]:
            return None  # deployed bytes drifted: a real run is needed
        items.append({"local_name": local_name,
                      "expected_sha256": files[local_name],
                      "local_sha256_before": local_sha,
                      "status": "verified"})
    return {"role": role, "version": state["version"],
            "local_dir": os.path.abspath(local_dir), "files": items,
            "result": "already_verified",
            "card_count": int(state.get("card_count") or 0),
            "evidence": ("deployed version+checksum already match the "
                         "recorded canonical state; repeated "
                         "check-only/apply refused at source, no fetch, "
                         "no privileged re-run, no card")}


def sync(local_dir, role, fetch=default_fetch, check_only=False,
         include_watchdog=None, force=False, new_batch=False,
         card_budget=DEFAULT_CARD_BUDGET):
    """Verify (and unless check_only, repair) local copies. Returns report."""
    if role not in ROLES:
        raise BootstrapBlocked(f"unknown_role:{role}")
    if include_watchdog is None:
        include_watchdog = role == "lead"
    token = _acquire_lock(local_dir, role)
    try:
        return _sync_locked(local_dir, role, fetch, check_only,
                            include_watchdog, force, new_batch, card_budget)
    finally:
        _release_lock(local_dir, token)


def _sync_locked(local_dir, role, fetch, check_only, include_watchdog,
                 force, new_batch, card_budget):
    state = _read_state(local_dir)
    prior_cards = int((state or {}).get("card_count") or 0)
    if not force:
        refused = _already_verified_report(local_dir, role,
                                           include_watchdog, state)
        if refused is not None:
            _audit(local_dir, role, "already_verified_refused_rerun",
                   refused["card_count"], version=refused["version"],
                   check_only=bool(check_only))
            return refused
    # This run really has to fetch/write: it consumes one card.
    if new_batch:
        card_count = 1
        batch_id = uuid.uuid4().hex[:12]
    elif prior_cards >= card_budget:
        _audit(local_dir, role, "card_budget_exceeded", prior_cards,
               card_budget=card_budget, check_only=bool(check_only),
               force=bool(force))
        raise BootstrapBlocked(
            f"card_budget_exceeded:card_count={prior_cards} "
            f"budget={card_budget}; second card in this sync batch "
            "refused, report BLOCKED instead of re-running; a new "
            "batch needs a Lead-assigned sync event (--force "
            "--new-batch, announced first)")
    else:
        card_count = prior_cards + 1
        batch_id = (state or {}).get("batch_id") or uuid.uuid4().hex[:12]
    # Persist the consumed card before fetching, so a failed/blocked
    # attempt cannot be retried into a second card in the same batch.
    _write_state(local_dir, {
        "role": role, "include_watchdog": bool(include_watchdog),
        "version": (state or {}).get("version"),
        "files": (state or {}).get("files") or {},
        "card_count": card_count, "card_budget": card_budget,
        "batch_id": batch_id, "last_attempt_at": _now_iso(),
        "last_result": "attempt_started"})
    _audit(local_dir, role, "card_consumed", card_count,
           card_budget=card_budget, batch_id=batch_id,
           check_only=bool(check_only), force=bool(force),
           new_batch=bool(new_batch))
    try:
        report = _fetch_and_sync(local_dir, role, fetch, check_only,
                                 include_watchdog)
    except BootstrapBlocked as exc:
        _audit(local_dir, role, "blocked", card_count,
               reason=str(exc)[:300])
        raise
    report["card_count"] = card_count
    report["card_budget"] = card_budget
    report["batch_id"] = batch_id
    _write_state(local_dir, {
        "role": role, "include_watchdog": bool(include_watchdog),
        "version": report["version"],
        "files": {item["local_name"]: item["expected_sha256"]
                  for item in report["files"]},
        "card_count": card_count, "card_budget": card_budget,
        "batch_id": batch_id, "verified_at": _now_iso(),
        "last_result": report["result"]})
    _audit(local_dir, role, report["result"], card_count,
           version=report["version"], batch_id=batch_id)
    return report


def _fetch_and_sync(local_dir, role, fetch, check_only, include_watchdog):
    manifest = load_manifest(fetch)
    entries = [e for e in manifest["files"]
               if include_watchdog or not e.get("lead_only")]
    report = {"role": role, "version": manifest.get("version"),
              "local_dir": os.path.abspath(local_dir), "files": []}
    pending = []  # (entry, canonical_bytes) fetched+verified before any write
    for entry in entries:
        local_sha = _local_sha(local_dir, entry["local_name"])
        item = {"repo_path": entry["repo_path"],
                "local_name": entry["local_name"],
                "expected_sha256": entry["sha256"],
                "local_sha256_before": local_sha}
        report["files"].append(item)
        if local_sha == entry["sha256"]:
            item["status"] = "verified"
            continue
        if check_only:
            item["status"] = "mismatch"
            continue
        try:
            data = fetch(entry["repo_path"])
        except Exception as exc:
            raise BootstrapBlocked(
                f"fetch_failed:{entry['repo_path']}:{exc}") from exc
        if sha256_hex(data) != entry["sha256"]:
            raise BootstrapBlocked(
                f"hash_mismatch:{entry['repo_path']}:downloaded bytes do "
                "not match manifest; nothing written")
        item["status"] = "synced"
        pending.append((entry, data, item))
    if check_only and any(i["status"] == "mismatch" for i in report["files"]):
        report["result"] = "blocked"
        raise BootstrapBlocked("check_only_mismatch:" + ",".join(
            i["local_name"] for i in report["files"]
            if i["status"] == "mismatch"))
    stamp = datetime.now(timezone(timedelta(hours=7))).strftime("%Y%m%d%H%M%S")
    os.makedirs(local_dir, exist_ok=True)
    for entry, data, item in pending:
        local_path = os.path.join(local_dir, entry["local_name"])
        if os.path.isfile(local_path):
            backup = f"{local_path}.bak-{stamp}"
            os.replace(local_path, backup)
            item["backup"] = backup
        fd, tmp = tempfile.mkstemp(dir=local_dir, prefix=".bootstrap-")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp, local_path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        item["local_sha256_after"] = _local_sha(local_dir,
                                                entry["local_name"])
        if item["local_sha256_after"] != entry["sha256"]:
            raise BootstrapBlocked(
                f"post_write_verify_failed:{entry['local_name']}")
    report["result"] = ("synced" if pending else "verified")
    return report


def _manifest_entries(manifest):
    """Normalize canonical/deployed-sync manifest entries or fail closed."""
    raw = manifest.get("entries") or manifest.get("files")
    if not isinstance(raw, list) or not raw:
        raise BootstrapBlocked("manifest_malformed:no entries/files list")
    entries = []
    for entry in raw:
        try:
            repo_path = entry["repo_path"]
            sha = entry["sha256"]
            assert isinstance(repo_path, str) and repo_path
            assert isinstance(sha, str) and len(sha) == 64
            int(sha, 16)
        except Exception as exc:
            raise BootstrapBlocked(f"manifest_malformed:{exc}") from exc
        roles = entry.get("roles")
        if roles is None:
            roles = ["lead"] if entry.get("lead_only") else list(ROLES)
        entries.append({
            "repo_path": repo_path,
            "local_name": entry.get("local_name")
            or os.path.basename(repo_path),
            "sha256": sha,
            "bytes": entry.get("bytes"),
            "group": entry.get("group"),
            "roles": list(roles),
        })
    return entries


def dry_run(manifest, canonical_root, deployed_dirs):
    """Exact-bytes dry-run: verify manifest vs canonical, compare deployed.

    Reads only: no fetch, no lock/state/audit, no card, no overwrite.
    A manifest checksum that does not match the canonical bytes, or a
    missing canonical file, fails closed (BootstrapBlocked) before any
    per-role verdict, so a stale manifest can never bless a partial
    sync. Per-role drift/missing/not-accessible is reported, not
    repaired; ``result`` is ``verified`` only when every supplied
    deployed directory matches every entry for its role.
    """
    started = time.monotonic()
    entries = _manifest_entries(manifest)
    canonical = {}
    bytes_checked = 0
    for entry in entries:
        path = os.path.join(canonical_root, entry["repo_path"])
        if not os.path.isfile(path):
            raise BootstrapBlocked(
                f"canonical_missing:{entry['repo_path']}; dry-run "
                "refused, nothing written")
        with open(path, "rb") as fh:
            data = fh.read()
        actual = sha256_hex(data)
        bytes_checked += len(data)
        if actual != entry["sha256"]:
            raise BootstrapBlocked(
                f"manifest_checksum_mismatch:{entry['repo_path']}:"
                f"manifest {entry['sha256']} != canonical {actual}; "
                "stale manifest refused fail-closed, nothing written")
        if entry["bytes"] is not None and entry["bytes"] != len(data):
            raise BootstrapBlocked(
                f"manifest_bytes_mismatch:{entry['repo_path']}:"
                f"manifest {entry['bytes']} != canonical {len(data)}; "
                "nothing written")
        canonical[entry["repo_path"]] = actual
    roles_report = {}
    all_match = True
    for role in sorted(deployed_dirs):
        if role not in ROLES:
            raise BootstrapBlocked(f"unknown_role:{role}")
        local_dir = deployed_dirs[role]
        items = []
        if not local_dir or not os.path.isdir(local_dir):
            roles_report[role] = {
                "local_dir": local_dir, "status": "not_accessible",
                "files": []}
            all_match = False
            continue
        for entry in entries:
            if role not in entry["roles"]:
                continue
            local_sha = _local_sha(local_dir, entry["local_name"])
            if local_sha is None:
                status = "missing"
            elif local_sha == entry["sha256"]:
                status = "match"
            else:
                status = "drift"
            if status != "match":
                all_match = False
            items.append({
                "repo_path": entry["repo_path"],
                "local_name": entry["local_name"],
                "group": entry["group"],
                "expected_sha256": entry["sha256"],
                "deployed_sha256": local_sha,
                "status": status})
        roles_report[role] = {
            "local_dir": os.path.abspath(local_dir),
            "status": ("match" if items and all(
                i["status"] == "match" for i in items) else "drift"),
            "files": items}
    return {
        "result": "verified" if all_match and roles_report else "drift",
        "mode": "dry_run",
        "main_sha": manifest.get("main_sha"),
        "version": manifest.get("version"),
        "event_id": manifest.get("event_id"),
        "canonical_files": len(canonical),
        "roles": roles_report,
        "writes": 0,
        "network_requests": 0,
        "card_count": 0,
        "overhead": {
            "latency_ms": round((time.monotonic() - started) * 1000, 3),
            "requests": 0,
            "bytes_checked": bytes_checked,
            "token_proxy": 0},
    }



def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=ROLES)
    parser.add_argument("--local-dir",
                        help="deployed helper directory for this role")
    parser.add_argument("--dry-run", action="store_true",
                        help="exact-bytes manifest dry-run: reads only, "
                             "no fetch/write/card; exit 2 on drift")
    parser.add_argument("--manifest-file",
                        help="deployed-sync manifest JSON (dry-run)")
    parser.add_argument("--canonical-root",
                        help="checkout root holding canonical bytes "
                             "(dry-run)")
    parser.add_argument("--deployed-dir", action="append", default=[],
                        metavar="ROLE=PATH",
                        help="deployed dir per role (dry-run, repeat)")
    parser.add_argument("--check-only", action="store_true",
                        help="verify only; mismatch exits 2, writes nothing")
    parser.add_argument("--include-watchdog", action="store_true",
                        help="also sync lead_only files (default for lead)")
    parser.add_argument("--force", action="store_true",
                        help="Lead-assigned re-sync only: bypass the "
                             "already-verified refusal")
    parser.add_argument("--new-batch", action="store_true",
                        help="with --force, start a new card-budget batch "
                             "(announce on the Issue first)")
    parser.add_argument("--card-budget", type=int,
                        default=DEFAULT_CARD_BUDGET,
                        help="max approval cards per sync batch (default 1)")
    args = parser.parse_args(argv)
    if args.dry_run:
        try:
            if not args.manifest_file or not args.canonical_root:
                raise BootstrapBlocked(
                    "dry_run_requires:--manifest-file and "
                    "--canonical-root")
            with open(args.manifest_file, encoding="utf-8") as fh:
                manifest = json.load(fh)
            deployed = {}
            for item in args.deployed_dir:
                role, sep, path = item.partition("=")
                if not sep or not role:
                    raise BootstrapBlocked(
                        f"dry_run_bad_deployed_dir:{item}")
                deployed[role] = path
            if args.role and args.local_dir:
                deployed.setdefault(args.role, args.local_dir)
            if not deployed:
                raise BootstrapBlocked(
                    "dry_run_requires:--deployed-dir ROLE=PATH")
            report = dry_run(manifest, args.canonical_root, deployed)
        except BootstrapBlocked as exc:
            print(json.dumps({"result": "blocked", "mode": "dry_run",
                              "reason": str(exc)}, ensure_ascii=False))
            return 2
        except Exception as exc:  # malformed manifest file: fail closed
            print(json.dumps({"result": "blocked", "mode": "dry_run",
                              "reason": f"manifest_malformed:{exc}"},
                             ensure_ascii=False))
            return 2
        print(json.dumps(report, ensure_ascii=False))
        return 0 if report["result"] == "verified" else 2
    if not args.role or not args.local_dir:
        parser.error("--role and --local-dir are required unless "
                     "--dry-run")
    try:
        report = sync(args.local_dir, args.role, check_only=args.check_only,
                      include_watchdog=True if args.include_watchdog else None,
                      force=args.force, new_batch=args.new_batch,
                      card_budget=args.card_budget)
    except BootstrapBlocked as exc:
        print(json.dumps({"result": "blocked", "role": args.role,
                          "reason": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
