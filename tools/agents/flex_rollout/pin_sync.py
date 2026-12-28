#!/usr/bin/env python3
"""Flex pin/sync/canary gate (fail-closed, zero-write).

Inventories the canonical Flex pin surface, verifies exact bytes against
the prompt registry and the emergency-sentinel manifest, and decides
whether a Flex sync/canary assignment may proceed. This tool never
writes: a real pin edit, an exact-bytes sync, and a canary assignment
are separate Lead events after QA PASS + merge. While any pin marker is
still pending, ``sync_ready`` is False and every sync/canary plan is
rejected with zero writes.

Strictness (QA FAIL PR #301 exact-head 75c5b18a, 7 fail-open groups):
exact keys for registry / rollout_pin / manifest top level; rollout
helper_version + contract_hash must match the registry or stay pending;
registry contract_hash must equal the contract's canonical hash
(SHA-256 of ``json.dumps(contract without contract_hash, sort_keys=True,
separators=(",", ":"), ensure_ascii=False)`` UTF-8, the same
normalization as the agent helper); contract must be a JSON object and
non-standard constants (NaN/Infinity/-Infinity, overflow floats) are
rejected everywhere; Flex name/prompt_version/pin_status/bootstrap are
locked to canonical values/allowlist and prompt_version is cross-checked
against the prompt file; ``plan_sync`` rejects absolute/``..``/backslash/
drive/``.``/``~`` targets; malformed state raises PinError (never
KeyError/TypeError/AttributeError, never truthy-string ready); manifest
and canonical inventory reject symlinks and resolved paths outside root.

Stdlib only. Exit codes: 0 = inventory consistent (see ``sync_ready``),
2 = validation error, 3 = ``--require-ready`` but pin still pending.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

ROLE_ID = "flex_worker"
TOKEN = "f"
BELL_BRANCH = "agent-events-flex"
HOOK = "elementals-flex-signal"
SENTINEL_ROLE = "flex"
FLEX_NAME = "Flex"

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
PIN_STATUS_ALLOWLIST = ("pinned",) + PENDING_MARKERS[:1]
ROLLOUT_STATUS_ALLOWLIST = ("not-rolled-out", "rolled-out")

_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_VERSION_RE = re.compile(r"^v?\d+\.\d+\.\d+$")
_MANIFEST_VERSION_RE = re.compile(r"^emergency-sentinel-v\d+$")


class PinError(ValueError):
    """Validation failure; the caller must not write anything."""


def _reject_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise PinError(f"duplicate JSON key: {key!r}")
        obj[key] = value
    return obj


def _reject_constant(name):
    raise PinError(f"non-standard JSON constant: {name}")


def _finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise PinError(f"non-finite JSON number: {text}")
    return value


def load_json_strict(raw: bytes, label: str):
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PinError(f"{label}: not UTF-8") from exc
    try:
        return json.loads(text, object_pairs_hook=_reject_duplicate_keys,
                          parse_constant=_reject_constant,
                          parse_float=_finite_float)
    except json.JSONDecodeError as exc:
        raise PinError(f"{label}: invalid JSON: {exc}") from exc


def sha256_hex(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def prompt_hash(raw: bytes) -> str:
    """Registry hash: SHA-256 after CRLF/CR -> LF normalization."""
    normalized = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return "sha256:" + sha256_hex(normalized)


def contract_canonical_hash(contract: dict) -> str:
    """Same normalization as the agent helper's contract hash."""
    body = {k: v for k, v in contract.items() if k != "contract_hash"}
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=False, allow_nan=False)
    return "sha256:" + sha256_hex(raw.encode("utf-8"))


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


def _safe_rel_path(rel, label):
    """Repo-relative POSIX path only; anything escaping is PinError."""
    _require(_is_str(rel) and rel == rel.strip(),
             f"{label}: unsafe path {rel!r}")
    _require("\\" not in rel and "\x00" not in rel
             and not any(ord(c) < 32 for c in rel),
             f"{label}: unsafe path {rel!r}")
    _require(not PurePosixPath(rel).is_absolute()
             and not PureWindowsPath(rel).is_absolute()
             and not PureWindowsPath(rel).drive
             and not rel.startswith("~"),
             f"{label}: unsafe path {rel!r}")
    parts = rel.split("/")
    _require(parts and all(p not in ("", ".", "..") for p in parts),
             f"{label}: unsafe path {rel!r}")
    return rel


def _read_inside_root(root: Path, rel: str, label: str) -> bytes:
    """Read rel under root; symlink / resolved-outside is PinError."""
    _safe_rel_path(rel, label)
    root_resolved = Path(root).resolve()
    path = Path(root) / rel
    _require(not path.is_symlink(), f"{label}: symlink rejected: {rel}")
    _require(path.is_file(), f"{label}: missing file: {rel}")
    resolved = path.resolve()
    _require(resolved == root_resolved
             or root_resolved in resolved.parents,
             f"{label}: resolved path outside root: {rel}")
    return path.read_bytes()


def inventory(root: Path) -> list:
    """Exact path/bytes/SHA-256 for every canonical pin file."""
    rows = []
    for rel in CANONICAL_FILES:
        raw = _read_inside_root(root, rel, "canonical inventory")
        rows.append({"path": rel, "bytes": len(raw),
                     "sha256": sha256_hex(raw)})
    return rows


def validate_registry(registry, flex_raw: bytes) -> dict:
    _exact_keys(registry,
                ("schema_version", "registry_version", "helper_version",
                 "contract_version", "contract_hash", "hash_algorithm",
                 "roles", "changelog", "rollback", "rollout_pin"),
                "registry")
    for field in ("schema_version", "registry_version", "helper_version",
                  "contract_version"):
        _require(_is_str(registry[field])
                 and _VERSION_RE.match(registry[field]),
                 f"registry.{field}: bad version {registry[field]!r}")
    _require(_is_str(registry["contract_hash"])
             and _SHA256_RE.match(registry["contract_hash"]),
             "registry.contract_hash: bad sha256")
    _require(_is_str(registry["hash_algorithm"])
             and "CRLF/CR -> LF" in registry["hash_algorithm"],
             "registry.hash_algorithm: unexpected normalization")
    _require(_is_str(registry["rollback"]),
             "registry.rollback: must be non-empty str")
    changelog = registry["changelog"]
    _require(isinstance(changelog, list) and changelog,
             "registry.changelog: non-empty list required")
    for entry in changelog:
        _exact_keys(entry, ("version", "date", "issue", "summary"),
                    "registry.changelog entry")
        _require(_is_str(entry["version"])
                 and _VERSION_RE.match(entry["version"])
                 and _is_str(entry["date"]) and _is_str(entry["summary"])
                 and isinstance(entry["issue"], int)
                 and not isinstance(entry["issue"], bool),
                 "registry.changelog entry: bad field type")
    roles = registry["roles"]
    _require(isinstance(roles, dict) and roles,
             "registry.roles: non-empty object required")
    _require(ROLE_ID in roles, "registry.roles: flex_worker missing")
    for role_id, role in roles.items():
        if role_id == ROLE_ID:
            continue
        _exact_keys(role, ("name", "prompt_version", "prompt_file",
                           "prompt_hash", "bootstrap"),
                    f"registry.roles.{role_id}")
        _require(_is_str(role["name"]) and _is_str(role["bootstrap"])
                 and _is_str(role["prompt_version"])
                 and _VERSION_RE.match(role["prompt_version"]),
                 f"registry.roles.{role_id}: bad identity field")
        _safe_rel_path(role["prompt_file"],
                       f"registry.roles.{role_id}.prompt_file")
        _require(isinstance(role["prompt_hash"], str)
                 and _SHA256_RE.match(role["prompt_hash"]),
                 f"registry.roles.{role_id}.prompt_hash: bad sha256")
    flex = roles[ROLE_ID]
    _exact_keys(flex, ("name", "prompt_version", "prompt_file",
                       "prompt_hash", "pin_status", "bootstrap"),
                "registry.roles.flex_worker")
    _require(flex["name"] == FLEX_NAME,
             f"flex.name: must be {FLEX_NAME!r}, got {flex['name']!r}")
    _require(flex["prompt_file"] == FLEX_PROMPT_PATH,
             "flex prompt_file mismatch")
    _require(_is_str(flex["prompt_version"])
             and (flex["prompt_version"] in PENDING_MARKERS
                  or _VERSION_RE.match(flex["prompt_version"])),
             f"flex.prompt_version: not canonical {flex['prompt_version']!r}")
    _require(flex["pin_status"] in PIN_STATUS_ALLOWLIST,
             f"flex.pin_status: not allowlisted {flex['pin_status']!r}")
    _require(isinstance(flex["prompt_hash"], str)
             and _SHA256_RE.match(flex["prompt_hash"]),
             "flex.prompt_hash: bad sha256")
    actual = prompt_hash(flex_raw)
    _require(flex["prompt_hash"] == actual,
             f"flex prompt_hash mismatch: registry {flex['prompt_hash']} "
             f"!= exact bytes {actual}")
    _require(_is_str(flex["bootstrap"])
             and FLEX_NAME in flex["bootstrap"]
             and f"prompt_version={flex['prompt_version']}"
             in flex["bootstrap"]
             and f"prompt_hash={flex['prompt_hash']}" in flex["bootstrap"]
             and f"contract_hash={registry['contract_hash']}"
             in flex["bootstrap"]
             and f"helper_version={registry['helper_version']}"
             in flex["bootstrap"],
             "flex.bootstrap: pin fields do not match registry")
    rollout = registry["rollout_pin"]
    _exact_keys(rollout, ("status", "registry_version", "helper_version",
                          "contract_hash", "approved_commit", "note"),
                "rollout_pin")
    _require(rollout["status"] in ROLLOUT_STATUS_ALLOWLIST,
             f"rollout_pin.status: not allowlisted {rollout['status']!r}")
    for field in ("registry_version", "helper_version"):
        _require(_is_str(rollout[field])
                 and _VERSION_RE.match(rollout[field]),
                 f"rollout_pin.{field}: bad version {rollout[field]!r}")
    _require(_is_str(rollout["contract_hash"])
             and _SHA256_RE.match(rollout["contract_hash"]),
             "rollout_pin.contract_hash: bad sha256")
    _require(_is_str(rollout["note"]),
             "rollout_pin.note: must be non-empty str")
    _require(rollout["approved_commit"] is None
             or (isinstance(rollout["approved_commit"], str)
                 and _HEX40_RE.match(rollout["approved_commit"])),
             "rollout_pin.approved_commit: null or 40-hex only")
    pending = []
    if flex["pin_status"] in PENDING_MARKERS:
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
    if rollout["helper_version"] != registry["helper_version"]:
        pending.append(
            f"rollout helper_version {rollout['helper_version']} "
            f"!= registry {registry['helper_version']}")
    if rollout["contract_hash"] != registry["contract_hash"]:
        pending.append("rollout contract_hash != registry contract_hash")
    return {"flex": flex, "rollout_pin": rollout, "pending": pending,
            "roles": sorted(roles)}


def validate_contract(contract, registry) -> None:
    _require(isinstance(contract, dict),
             "contract: must be a JSON object")
    _require(_is_str(contract.get("contract_hash"))
             and _SHA256_RE.match(contract["contract_hash"]),
             "contract.contract_hash: bad sha256")
    actual = contract_canonical_hash(contract)
    _require(contract["contract_hash"] == actual,
             f"contract_hash mismatch: contract "
             f"{contract['contract_hash']} != canonical {actual}")
    _require(registry["contract_hash"] == contract["contract_hash"],
             "registry contract_hash != contract contract_hash")
    if "contract_version" in contract:
        _require(contract["contract_version"]
                 == registry["contract_version"],
                 "contract_version mismatch registry vs contract")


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
        value = match.group(1)
        _require(value in PENDING_MARKERS or _VERSION_RE.match(value),
                 f"flex prompt {field}: not canonical {value!r}")
        versions[field] = value
    pending = [f"{k}={v}" for k, v in versions.items()
               if v in PENDING_MARKERS]
    return {"versions": versions, "pending": pending}


def validate_manifest(root: Path, manifest) -> list:
    _exact_keys(manifest, ("version", "install_path", "files"),
                "manifest")
    _require(_is_str(manifest["version"])
             and _MANIFEST_VERSION_RE.match(manifest["version"]),
             f"manifest.version: unexpected {manifest['version']!r}")
    _require(_is_str(manifest["install_path"]),
             "manifest.install_path: must be non-empty str")
    files = manifest["files"]
    _require(isinstance(files, list) and files,
             "manifest.files: non-empty list required")
    seen = set()
    rows = []
    for entry in files:
        _exact_keys(entry, ("repo_path", "sha256", "bytes"),
                    "manifest file entry")
        rel = _safe_rel_path(entry["repo_path"], "manifest repo_path")
        _require(rel not in seen, f"manifest duplicate path: {rel}")
        seen.add(rel)
        _require(isinstance(entry["sha256"], str)
                 and re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]),
                 f"manifest {rel}: bad sha256")
        _require(isinstance(entry["bytes"], int)
                 and not isinstance(entry["bytes"], bool)
                 and entry["bytes"] >= 0,
                 f"manifest {rel}: bad bytes")
        raw = _read_inside_root(root, rel, "manifest")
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
    _require(root.is_dir(), f"root: not a directory: {root}")
    rows = inventory(root)
    registry = load_json_strict(
        _read_inside_root(root, REGISTRY_PATH, "registry"), "registry")
    contract = load_json_strict(
        _read_inside_root(root, CONTRACT_PATH, "contract"), "contract")
    flex_raw = _read_inside_root(root, FLEX_PROMPT_PATH, "flex prompt")
    reg = validate_registry(registry, flex_raw)
    validate_contract(contract, registry)
    prompt = validate_flex_prompt(flex_raw)
    _require(prompt["versions"]["prompt_version"]
             == reg["flex"]["prompt_version"],
             "flex prompt_version mismatch: prompt file "
             f"{prompt['versions']['prompt_version']} != registry "
             f"{reg['flex']['prompt_version']}")
    if prompt["versions"]["contract_version"] not in PENDING_MARKERS:
        _require(prompt["versions"]["contract_version"]
                 == registry["contract_version"],
                 "flex contract_version mismatch: prompt file "
                 f"{prompt['versions']['contract_version']} != registry "
                 f"{registry['contract_version']}")
    manifest = load_json_strict(
        _read_inside_root(root, MANIFEST_PATH, "manifest"), "manifest")
    manifest_rows = validate_manifest(root, manifest)
    # Registry and prompt file report the same pending prompt_version;
    # dedupe preserving order so pending is an exact blocker list.
    pending = list(dict.fromkeys(reg["pending"] + prompt["pending"]))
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


def _validate_state(state) -> dict:
    """State schema: malformed state is PinError, never a crash/accept."""
    _require(isinstance(state, dict), "state: must be an object")
    _require(isinstance(state.get("sync_ready"), bool),
             "state.sync_ready: bool required")
    pending = state.get("pending")
    _require(isinstance(pending, list)
             and all(isinstance(p, str) for p in pending),
             "state.pending: list of str required")
    rollout = state.get("rollout_pin")
    _require(isinstance(rollout, dict),
             "state.rollout_pin: must be an object")
    _require("approved_commit" in rollout,
             "state.rollout_pin.approved_commit: missing")
    commit = rollout["approved_commit"]
    _require(commit is None
             or (isinstance(commit, str) and _HEX40_RE.match(commit)),
             "state.rollout_pin.approved_commit: null or 40-hex only")
    if state["sync_ready"]:
        _require(not pending,
                 "state: sync_ready with pending markers is inconsistent")
        _require(commit is not None,
                 "state: sync_ready without approved_commit")
    return state


def plan_sync(state: dict, assignment, root=None) -> dict:
    """Decide one Flex sync/canary assignment. Zero-write either way."""
    _validate_state(state)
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
    _require(isinstance(targets, list) and targets,
             "target_files: non-empty list of paths required")
    for target in targets:
        _safe_rel_path(target, "target_files")
        if root is not None:
            root_resolved = Path(root).resolve()
            candidate = Path(root) / target
            _require(not candidate.is_symlink(),
                     f"target_files: symlink rejected: {target}")
            resolved = candidate.resolve()
            _require(resolved != root_resolved
                     and root_resolved in resolved.parents,
                     f"target_files: resolves outside root: {target}")
    _require(len(set(targets)) == len(targets),
             "target_files: duplicates rejected")
    _require(_is_str(assignment["event_id"]), "event_id required")
    commit = assignment["approved_commit"]
    _require(isinstance(commit, str) and _HEX40_RE.match(commit),
             "approved_commit: 40-hex required")
    if not state["sync_ready"]:
        return {"decision": "reject", "reason": "pin-pending",
                "pending": list(state["pending"]), "writes": 0}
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
