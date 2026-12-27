#!/usr/bin/env python3
"""Flex pin/sync/canary gate (fail-closed, zero-write).

Inventories the canonical Flex pin surface, verifies exact bytes against
the prompt registry and the emergency-sentinel manifest, and decides
whether a Flex sync/canary assignment may proceed. This tool never
writes: a real pin edit, an exact-bytes sync, and a canary assignment
are separate Lead events after QA PASS + merge. While any pin marker is
still pending, ``sync_ready`` is False and every sync/canary plan is
rejected with zero writes.

Stdlib only. Exit codes: 0 = inventory consistent (see ``sync_ready``),
2 = validation error, 3 = ``--require-ready`` but pin still pending.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROLE_ID = "flex_worker"
TOKEN = "f"
BELL_BRANCH = "agent-events-flex"
HOOK = "elementals-flex-signal"
SENTINEL_ROLE = "flex"

REGISTRY_PATH = "docs/agents/prompt-registry.json"
CONTRACT_PATH = "docs/agents/contract.json"
FLEX_PROMPT_PATH = "docs/agents/prompts/flex-worker.md"
MANIFEST_PATH = "tools/agents/emergency_sentinel/manifest.json"

CANONICAL_FILES = (
    FLEX_PROMPT_PATH,
    REGISTRY_PATH,
    CONTRACT_PATH,
    MANIFEST_PATH,
    "docs/agents/canonical-helper.md",
    "docs/agents/emergency-sentinel.md",
)

PENDING_MARKERS = (
    "pinned_exact_bytes_pending_rollout_metadata",
    "draft-pending-registry-pin",
    "pending-platform-pin",
)

_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_VERSION_RE = re.compile(r"^v?\d+\.\d+\.\d+$")


class PinError(ValueError):
    """Validation failure; the caller must not write anything."""


def _reject_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise PinError(f"duplicate JSON key: {key!r}")
        obj[key] = value
    return obj


def load_json_strict(raw: bytes, label: str):
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PinError(f"{label}: not UTF-8") from exc
    try:
        return json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except json.JSONDecodeError as exc:
        raise PinError(f"{label}: invalid JSON: {exc}") from exc


def sha256_hex(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def prompt_hash(raw: bytes) -> str:
    """Registry hash: SHA-256 after CRLF/CR -> LF normalization."""
    normalized = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return "sha256:" + sha256_hex(normalized)


def _require(condition, message):
    if not condition:
        raise PinError(message)


def _exact_keys(obj, expected, label):
    _require(isinstance(obj, dict), f"{label}: must be an object")
    keys = set(obj)
    _require(keys == set(expected),
             f"{label}: keys {sorted(keys)} != {sorted(expected)}")


def _is_str(value):
    return isinstance(value, str) and bool(value.strip())


def inventory(root: Path) -> list:
    """Exact path/bytes/SHA-256 for every canonical pin file."""
    rows = []
    for rel in CANONICAL_FILES:
        path = root / rel
        _require(path.is_file(), f"missing canonical file: {rel}")
        raw = path.read_bytes()
        rows.append({"path": rel, "bytes": len(raw),
                     "sha256": sha256_hex(raw)})
    return rows


def validate_registry(registry, flex_raw: bytes) -> dict:
    _require(isinstance(registry, dict), "registry: must be an object")
    for field in ("registry_version", "helper_version", "contract_version",
                  "contract_hash", "roles", "rollout_pin"):
        _require(field in registry, f"registry: missing {field}")
    for field in ("registry_version", "helper_version", "contract_version"):
        _require(_is_str(registry[field])
                 and _VERSION_RE.match(registry[field]),
                 f"registry.{field}: bad version {registry[field]!r}")
    _require(_is_str(registry["contract_hash"])
             and _SHA256_RE.match(registry["contract_hash"]),
             "registry.contract_hash: bad sha256")
    roles = registry["roles"]
    _require(isinstance(roles, dict), "registry.roles: must be an object")
    _require(ROLE_ID in roles, "registry.roles: flex_worker missing")
    flex = roles[ROLE_ID]
    _exact_keys(flex, ("name", "prompt_version", "prompt_file",
                       "prompt_hash", "pin_status", "bootstrap"),
                "registry.roles.flex_worker")
    _require(flex["prompt_file"] == FLEX_PROMPT_PATH,
             "flex prompt_file mismatch")
    for field in ("name", "prompt_version", "pin_status", "bootstrap"):
        _require(_is_str(flex[field]), f"flex.{field}: must be non-empty str")
    _require(isinstance(flex["prompt_hash"], str)
             and _SHA256_RE.match(flex["prompt_hash"]),
             "flex.prompt_hash: bad sha256")
    actual = prompt_hash(flex_raw)
    _require(flex["prompt_hash"] == actual,
             f"flex prompt_hash mismatch: registry {flex['prompt_hash']} "
             f"!= exact bytes {actual}")
    rollout = registry["rollout_pin"]
    _require(isinstance(rollout, dict), "rollout_pin: must be an object")
    for field in ("status", "registry_version", "helper_version",
                  "contract_hash", "approved_commit"):
        _require(field in rollout, f"rollout_pin: missing {field}")
    _require(rollout["approved_commit"] is None
             or (isinstance(rollout["approved_commit"], str)
                 and _HEX40_RE.match(rollout["approved_commit"])),
             "rollout_pin.approved_commit: null or 40-hex only")
    pending = []
    if flex["pin_status"] in PENDING_MARKERS or "pending" in flex["pin_status"]:
        pending.append(f"pin_status={flex['pin_status']}")
    if flex["prompt_version"] in PENDING_MARKERS:
        pending.append(f"prompt_version={flex['prompt_version']}")
    if rollout["status"] != "rolled-out":
        pending.append(f"rollout_pin.status={rollout['status']}")
    if rollout["approved_commit"] is None:
        pending.append("rollout_pin.approved_commit=null")
    if rollout["registry_version"] != registry["registry_version"]:
        pending.append(
            f"rollout registry_version {rollout['registry_version']} "
            f"!= registry {registry['registry_version']}")
    return {"flex": flex, "rollout_pin": rollout, "pending": pending,
            "roles": sorted(roles)}


def validate_flex_prompt(flex_raw: bytes) -> dict:
    try:
        text = flex_raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PinError("flex prompt: not UTF-8") from exc
    for needle in (f"role_id: {ROLE_ID}", f"`{TOKEN}`", BELL_BRANCH,
                   HOOK, f"--role {SENTINEL_ROLE}"):
        _require(needle in text, f"flex prompt: missing {needle!r}")
    versions = {}
    for field in ("prompt_version", "contract_version"):
        match = re.search(rf'"{field}"\s*:\s*"([^"]+)"', text)
        _require(match is not None, f"flex prompt: missing {field}")
        versions[field] = match.group(1)
    pending = [f"{k}={v}" for k, v in versions.items()
               if v in PENDING_MARKERS or "pending" in v]
    return {"versions": versions, "pending": pending}


def validate_manifest(root: Path, manifest) -> list:
    _require(isinstance(manifest, dict), "manifest: must be an object")
    files = manifest.get("files")
    _require(isinstance(files, list) and files,
             "manifest.files: non-empty list required")
    seen = set()
    rows = []
    for entry in files:
        _exact_keys(entry, ("repo_path", "sha256", "bytes"),
                    "manifest file entry")
        rel = entry["repo_path"]
        _require(_is_str(rel) and ".." not in Path(rel).parts
                 and not Path(rel).is_absolute(),
                 f"manifest repo_path unsafe: {rel!r}")
        _require(rel not in seen, f"manifest duplicate path: {rel}")
        seen.add(rel)
        _require(isinstance(entry["sha256"], str)
                 and re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]),
                 f"manifest {rel}: bad sha256")
        _require(isinstance(entry["bytes"], int)
                 and not isinstance(entry["bytes"], bool)
                 and entry["bytes"] >= 0,
                 f"manifest {rel}: bad bytes")
        path = root / rel
        _require(path.is_file(), f"manifest file missing: {rel}")
        raw = path.read_bytes()
        _require(len(raw) == entry["bytes"],
                 f"manifest {rel}: bytes {len(raw)} != {entry['bytes']}")
        _require(sha256_hex(raw) == entry["sha256"],
                 f"manifest {rel}: sha256 mismatch")
        rows.append({"path": rel, "bytes": len(raw),
                     "sha256": entry["sha256"]})
    return rows


def check(root: Path) -> dict:
    """Full inventory + pin state. Raises PinError, never writes."""
    root = Path(root)
    rows = inventory(root)
    registry = load_json_strict((root / REGISTRY_PATH).read_bytes(),
                                 "registry")
    # Contract must at least be strict JSON; its hash pin lives in the
    # registry and is verified by the contract validator in CI.
    load_json_strict((root / CONTRACT_PATH).read_bytes(), "contract")
    flex_raw = (root / FLEX_PROMPT_PATH).read_bytes()
    reg = validate_registry(registry, flex_raw)
    prompt = validate_flex_prompt(flex_raw)
    manifest = load_json_strict((root / MANIFEST_PATH).read_bytes(),
                                 "manifest")
    manifest_rows = validate_manifest(root, manifest)
    pending = reg["pending"] + prompt["pending"]
    return {
        "inventory": rows,
        "manifest_files": manifest_rows,
        "roles": reg["roles"],
        "flex_prompt_version": reg["flex"]["prompt_version"],
        "flex_pin_status": reg["flex"]["pin_status"],
        "rollout_pin": {k: reg["rollout_pin"][k] for k in
                        ("status", "registry_version", "helper_version",
                         "approved_commit")},
        "pending": pending,
        "sync_ready": not pending,
    }


def plan_sync(state: dict, assignment) -> dict:
    """Decide one Flex sync/canary assignment. Zero-write either way."""
    _exact_keys(assignment,
                ("role_id", "token", "bell_branch", "fence",
                 "target_files", "event_id", "approved_commit"),
                "assignment")
    _require(assignment["role_id"] == ROLE_ID,
             f"wrong role: {assignment['role_id']!r}")
    _require(assignment["token"] == TOKEN, "wrong token")
    _require(assignment["bell_branch"] == BELL_BRANCH, "wrong bell branch")
    fence = assignment["fence"]
    _require(isinstance(fence, int) and not isinstance(fence, bool)
             and fence >= 1, "fence: positive int required")
    targets = assignment["target_files"]
    _require(isinstance(targets, list) and targets
             and all(_is_str(t) for t in targets),
             "target_files: non-empty list of paths required")
    _require(len(set(targets)) == len(targets),
             "target_files: duplicates rejected")
    _require(_is_str(assignment["event_id"]), "event_id required")
    commit = assignment["approved_commit"]
    _require(isinstance(commit, str) and _HEX40_RE.match(commit),
             "approved_commit: 40-hex required")
    if not state.get("sync_ready"):
        return {"decision": "reject", "reason": "pin-pending",
                "pending": state.get("pending", []), "writes": 0}
    if state["rollout_pin"]["approved_commit"] != commit:
        return {"decision": "reject", "reason": "approved-commit-mismatch",
                "writes": 0}
    return {"decision": "accept", "reason": "pin-ready", "writes": 0,
            "steps": [
                "sync exact bytes from approved_commit, verify sha256",
                "verify token f / bell agent-events-flex / hook "
                "elementals-flex-signal / Sentinel --role flex",
                "one canary assignment, disjoint target_files, "
                "CLAIM full-schema, heartbeat, DONE, Lead ACCEPT",
                "keep hook60/cron fallback and previous rollout_pin "
                "as rollback",
            ]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--dry-run", action="store_true",
                        help="accepted for symmetry; this tool never writes")
    parser.add_argument("--require-ready", action="store_true",
                        help="exit 3 while any pin marker is pending")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        state = check(Path(args.root))
    except PinError as exc:
        print(f"pin_sync: REJECT {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(state, indent=2, sort_keys=True))
    else:
        for row in state["inventory"]:
            print(f"{row['path']} {row['bytes']} sha256:{row['sha256']}")
        print(f"sync_ready: {state['sync_ready']}")
        for item in state["pending"]:
            print(f"pending: {item}")
    if args.require_ready and not state["sync_ready"]:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
