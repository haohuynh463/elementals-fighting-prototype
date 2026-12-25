#!/usr/bin/env python3
"""Canonical self-sync/verify bootstrap for agent_bell + watchdog (#141).

Every worker role (gameplay/presentation/platform/qa/content) and Lead run
this at the start of a turn instead of relying on the agent remembering to
sync. It compares the deployed local copies against
``tools/agent_bell/CANONICAL_MANIFEST.json`` on ``main`` (version + sha256
per file):

- match            -> verified, exit 0, nothing written;
- mismatch/missing -> download the canonical bytes from ``main``, verify
  sha256 against the manifest, back up the old file, atomically replace;
- fetch/hash failure, or ``--check-only`` with a mismatch -> exit 2
  (BLOCKED) and write nothing. All downloads are fetched and verified
  before any file is written, so a partial failure never leaves a
  half-synced helper.

No secret is read or embedded: the repo is public and canonical bytes are
fetched over HTTPS from raw.githubusercontent.com. A role is only
"synced" when this script reports ``verified``/``synced`` for its own
deployed directory; nobody may claim another role synced without that
role's own report.
"""

import argparse
import hashlib
import json
import os
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone, timedelta

RAW_BASE = ("https://raw.githubusercontent.com/haohuynh463/"
            "elementals-fighting-prototype/main/")
MANIFEST_REPO_PATH = "tools/agent_bell/CANONICAL_MANIFEST.json"
ROLES = ("gameplay", "presentation", "platform", "qa", "content", "lead")


class BootstrapBlocked(Exception):
    """Sync cannot be proven; caller must report BLOCKED, not proceed."""


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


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


def sync(local_dir, role, fetch=default_fetch, check_only=False,
         include_watchdog=None):
    """Verify (and unless check_only, repair) local copies. Returns report."""
    if role not in ROLES:
        raise BootstrapBlocked(f"unknown_role:{role}")
    if include_watchdog is None:
        include_watchdog = role == "lead"
    manifest = load_manifest(fetch)
    entries = [e for e in manifest["files"]
               if include_watchdog or not e.get("lead_only")]
    report = {"role": role, "version": manifest.get("version"),
              "local_dir": os.path.abspath(local_dir), "files": []}
    pending = []  # (entry, canonical_bytes) fetched+verified before any write
    for entry in entries:
        local_path = os.path.join(local_dir, entry["local_name"])
        local_sha = None
        if os.path.isfile(local_path):
            with open(local_path, "rb") as fh:
                local_sha = sha256_hex(fh.read())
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
        with open(local_path, "rb") as fh:
            item["local_sha256_after"] = sha256_hex(fh.read())
        if item["local_sha256_after"] != entry["sha256"]:
            raise BootstrapBlocked(f"post_write_verify_failed:{entry['local_name']}")
    report["result"] = ("synced" if pending else "verified")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", required=True, choices=ROLES)
    parser.add_argument("--local-dir", required=True,
                        help="deployed helper directory for this role")
    parser.add_argument("--check-only", action="store_true",
                        help="verify only; mismatch exits 2, writes nothing")
    parser.add_argument("--include-watchdog", action="store_true",
                        help="also sync lead_only files (default for lead)")
    args = parser.parse_args(argv)
    try:
        report = sync(args.local_dir, args.role, check_only=args.check_only,
                      include_watchdog=True if args.include_watchdog else None)
    except BootstrapBlocked as exc:
        print(json.dumps({"result": "blocked", "role": args.role,
                          "reason": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
