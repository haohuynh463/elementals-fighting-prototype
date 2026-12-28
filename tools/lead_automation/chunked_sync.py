#!/usr/bin/env python3
"""Chunked exact-bytes sync + coordinator/registry recovery contract.

Root cause (Issue #315, 2026-12-28): fetching a large blob such as
``tools/lead_automation/lead_automation.py`` (133354 bytes) through
Composio ``GITHUB_GET_REPOSITORY_CONTENT`` returns only
``data_preview`` with the base64 content truncated (``...`` suffix).
Treating that preview as the file silently corrupts a deployed sync.
The raw-content path (``GITHUB_GET_RAW_REPOSITORY_CONTENT`` -> signed
URL, downloaded promptly, never republished) returned the exact
133354 bytes with sha256 matching the sync manifest.

This module is the fail-closed core every sync path must use, whether
bytes arrive in one raw download or in chunks:

- previews / truncated payloads are rejected, never assembled;
- chunks are verified per-chunk (index/offset/length/sha256) and as a
  whole (total bytes + total sha256) before anything is written;
- missing, duplicate, out-of-range or corrupt chunks fail closed;
- resume/retry is bounded per chunk;
- the coordinator/registry recovery contract (checkpoint 2248
  reserved-but-unpublished over published STATUS seq 2247) is a pure
  function so any role can verify the recovery seq (2249) without
  the Lead-machine coordinator module, which is not in this repo.
"""
from __future__ import annotations

import hashlib
import json

MAX_CHUNKS = 4096
MAX_PREVIEW_DEPTH = 32
MAX_PREVIEW_NODES = 10000
DEFAULT_CHUNK_SIZE = 32768
DEFAULT_MAX_RETRIES = 3

REQUIRED_COORDINATOR_CALLABLES = (
    "assign",
    "publish_status",
    "emit_token",
    "registry_checkpoint",
)


class ChunkedSyncError(ValueError):
    """Fail-closed sync/recovery validation error (zero writes)."""


def _strict_int(value, name, minimum=0):
    if type(value) is not int or value < minimum:
        raise ChunkedSyncError(f"{name} must be int >= {minimum}, got {value!r}")
    return value


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def reject_preview(payload) -> None:
    """Reject Composio data_preview / truncated payloads fail-closed.

    Iterative bounded traversal (QA FAIL 8141268462): cyclic, deeply
    nested or oversized structures raise ChunkedSyncError instead of
    RecursionError/hang. Depth and total visited nodes are capped;
    a container already on the current ancestor path is a cycle.
    Shared acyclic substructures are allowed but still count toward
    the node bound, so exponential DAG expansion cannot hang either.
    """
    # Stack items: (node, depth, is_exit_marker).
    stack = [(payload, 0, False)]
    ancestors = set()
    nodes = 0
    while stack:
        node, depth, is_exit = stack.pop()
        if is_exit:
            ancestors.discard(id(node))
            continue
        nodes += 1
        if nodes > MAX_PREVIEW_NODES:
            raise ChunkedSyncError(
                f"payload exceeds node bound {MAX_PREVIEW_NODES}; "
                "fail closed")
        if depth > MAX_PREVIEW_DEPTH:
            raise ChunkedSyncError(
                f"payload exceeds depth bound {MAX_PREVIEW_DEPTH}; "
                "fail closed")
        if isinstance(node, dict):
            if "data_preview" in node:
                raise ChunkedSyncError(
                    "data_preview payload is truncated; use raw-content "
                    "fetch, never assemble a preview")
            if id(node) in ancestors:
                raise ChunkedSyncError("cyclic payload; fail closed")
            ancestors.add(id(node))
            stack.append((node, depth, True))
            for key, value in node.items():
                stack.append((key, depth + 1, False))
                stack.append((value, depth + 1, False))
        elif isinstance(node, (list, tuple, set, frozenset)):
            if id(node) in ancestors:
                raise ChunkedSyncError("cyclic payload; fail closed")
            ancestors.add(id(node))
            stack.append((node, depth, True))
            for value in node:
                stack.append((value, depth + 1, False))
        elif isinstance(node, str):
            if node.endswith("...") and len(node) > 64:
                raise ChunkedSyncError(
                    "truncated string payload (ellipsis suffix)")


def verify_exact(data, expected_bytes, expected_sha256) -> bytes:
    if not isinstance(data, (bytes, bytearray)):
        raise ChunkedSyncError(f"data must be bytes, got {type(data).__name__}")
    _strict_int(expected_bytes, "expected_bytes")
    if not isinstance(expected_sha256, str) or len(expected_sha256) != 64:
        raise ChunkedSyncError("expected_sha256 must be 64 hex chars")
    try:
        int(expected_sha256, 16)
    except ValueError:
        raise ChunkedSyncError("expected_sha256 must be hex") from None
    data = bytes(data)
    if len(data) != expected_bytes:
        raise ChunkedSyncError(
            f"byte count mismatch: got {len(data)}, expected {expected_bytes}")
    digest = sha256_hex(data)
    if digest != expected_sha256.lower():
        raise ChunkedSyncError(
            f"sha256 mismatch: got {digest}, expected {expected_sha256.lower()}")
    return data


def plan_chunks(total_bytes, chunk_size=DEFAULT_CHUNK_SIZE):
    """Deterministic chunk plan: [{index, offset, length}, ...]."""
    _strict_int(total_bytes, "total_bytes")
    _strict_int(chunk_size, "chunk_size", minimum=1)
    count = (total_bytes + chunk_size - 1) // chunk_size if total_bytes else 0
    if count > MAX_CHUNKS:
        raise ChunkedSyncError(
            f"chunk count {count} exceeds bound {MAX_CHUNKS}; "
            "increase chunk_size")
    plan = []
    for index in range(count):
        offset = index * chunk_size
        plan.append({"index": index, "offset": offset,
                     "length": min(chunk_size, total_bytes - offset)})
    return plan


def make_manifest(data, chunk_size=DEFAULT_CHUNK_SIZE):
    if not isinstance(data, (bytes, bytearray)):
        raise ChunkedSyncError("data must be bytes")
    data = bytes(data)
    chunks = []
    for part in plan_chunks(len(data), chunk_size):
        piece = data[part["offset"]:part["offset"] + part["length"]]
        chunks.append({**part, "sha256": sha256_hex(piece)})
    return {"total_bytes": len(data), "sha256": sha256_hex(data),
            "chunk_size": chunk_size, "chunks": chunks}


def _validate_manifest(manifest):
    if not isinstance(manifest, dict):
        raise ChunkedSyncError("manifest must be a dict")
    reject_preview(manifest)
    for key in ("total_bytes", "sha256", "chunk_size", "chunks"):
        if key not in manifest:
            raise ChunkedSyncError(f"manifest missing {key}")
    _strict_int(manifest["total_bytes"], "total_bytes")
    _strict_int(manifest["chunk_size"], "chunk_size", minimum=1)
    if not isinstance(manifest["chunks"], list):
        raise ChunkedSyncError("manifest chunks must be a list")
    expected = plan_chunks(manifest["total_bytes"], manifest["chunk_size"])
    if len(manifest["chunks"]) != len(expected):
        raise ChunkedSyncError("manifest chunk count does not match plan")
    for entry, want in zip(manifest["chunks"], expected):
        if not isinstance(entry, dict):
            raise ChunkedSyncError("manifest chunk entry must be a dict")
        for key in ("index", "offset", "length"):
            if entry.get(key) != want[key] or type(entry.get(key)) is not int:
                raise ChunkedSyncError(
                    f"manifest chunk {key} mismatch: {entry.get(key)!r} "
                    f"!= {want[key]!r}")
        digest = entry.get("sha256")
        if not isinstance(digest, str) or len(digest) != 64:
            raise ChunkedSyncError("manifest chunk sha256 must be 64 hex chars")
    return manifest


def assemble(manifest, chunks):
    """Assemble {index: bytes} or [(index, bytes), ...] fail-closed.

    Order of arrival does not matter; duplicate indices, missing
    chunks, wrong lengths and hash mismatches all raise before any
    bytes are returned.
    """
    _validate_manifest(manifest)
    if isinstance(chunks, dict):
        items = list(chunks.items())
    elif isinstance(chunks, (list, tuple)):
        items = list(chunks)
    else:
        raise ChunkedSyncError("chunks must be dict or list of pairs")
    if len(items) > MAX_CHUNKS:
        raise ChunkedSyncError(
            f"chunk item count {len(items)} exceeds bound {MAX_CHUNKS}")
    seen = {}
    for item in items:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ChunkedSyncError("chunk item must be (index, bytes)")
        index, piece = item
        _strict_int(index, "chunk index")
        if index in seen:
            raise ChunkedSyncError(f"duplicate chunk index {index}")
        if not isinstance(piece, (bytes, bytearray)):
            raise ChunkedSyncError(f"chunk {index} must be bytes")
        seen[index] = bytes(piece)
    want = {c["index"]: c for c in manifest["chunks"]}
    if set(seen) != set(want):
        raise ChunkedSyncError(
            f"chunk set mismatch: missing={sorted(set(want)-set(seen))} "
            f"extra={sorted(set(seen)-set(want))}")
    out = bytearray()
    for index in sorted(want):
        piece = seen[index]
        entry = want[index]
        if len(piece) != entry["length"]:
            raise ChunkedSyncError(
                f"chunk {index} length {len(piece)} != {entry['length']}")
        if sha256_hex(piece) != entry["sha256"].lower():
            raise ChunkedSyncError(f"chunk {index} sha256 mismatch")
        out.extend(piece)
    return verify_exact(bytes(out), manifest["total_bytes"],
                        manifest["sha256"])


class SyncSession:
    """Bounded resume/retry state for one chunked sync."""

    def __init__(self, manifest, max_retries=DEFAULT_MAX_RETRIES):
        self.manifest = _validate_manifest(manifest)
        _strict_int(max_retries, "max_retries")
        self.max_retries = max_retries
        self.received = {}
        self.attempts = {}

    def missing(self):
        return [c["index"] for c in self.manifest["chunks"]
                if c["index"] not in self.received]

    def record(self, index, piece):
        _strict_int(index, "chunk index")
        want = {c["index"]: c for c in self.manifest["chunks"]}
        if index not in want:
            raise ChunkedSyncError(f"chunk index {index} out of range")
        if index in self.received:
            raise ChunkedSyncError(f"duplicate chunk index {index}")
        self.attempts[index] = self.attempts.get(index, 0) + 1
        if self.attempts[index] > self.max_retries + 1:
            raise ChunkedSyncError(
                f"chunk {index} retry bound exceeded "
                f"({self.max_retries} retries)")
        entry = want[index]
        if not isinstance(piece, (bytes, bytearray)) \
                or len(piece) != entry["length"] \
                or sha256_hex(bytes(piece)) != entry["sha256"].lower():
            raise ChunkedSyncError(
                f"chunk {index} corrupt; retry "
                f"{self.attempts[index]}/{self.max_retries + 1}")
        self.received[index] = bytes(piece)
        return self.missing()

    def finish(self):
        if self.missing():
            raise ChunkedSyncError(f"missing chunks {self.missing()}")
        return assemble(self.manifest, self.received)

    def state_json(self):
        return json.dumps(
            {"received": sorted(self.received),
             "attempts": {str(k): v for k, v in sorted(self.attempts.items())},
             "total_bytes": self.manifest["total_bytes"],
             "sha256": self.manifest["sha256"]},
            sort_keys=True)


def recovery_next_seq(published_seq, checkpoint_seq, registry_proves_reserved):
    """Registry recovery contract (checkpoint 2248 / published 2247).

    - checkpoint == published: next assign is published + 1.
    - checkpoint == published + 1 and the registry proves that seq was
      reserved-but-unpublished (assign died before publish): recover
      at checkpoint + 1 (2249), never re-publish the reserved seq.
    - anything else (gap > 1, checkpoint behind published, unproven
      gap, non-int/bool): fail closed, zero writes.
    """
    _strict_int(published_seq, "published_seq")
    _strict_int(checkpoint_seq, "checkpoint_seq")
    if type(registry_proves_reserved) is not bool:
        raise ChunkedSyncError("registry_proves_reserved must be bool")
    if checkpoint_seq == published_seq:
        return published_seq + 1
    if checkpoint_seq == published_seq + 1 and registry_proves_reserved:
        return checkpoint_seq + 1
    raise ChunkedSyncError(
        f"unrecoverable seq state published={published_seq} "
        f"checkpoint={checkpoint_seq} "
        f"proven={registry_proves_reserved}; fail closed")


def validate_coordinator_contract(module_attrs):
    """Check a coordinator module/dict exposes the required interface.

    The real coordinator (stage2-workorder) lives on the Lead machine
    and is not in this repo; Lead must publish it to Git (see
    docs/agents/coordinator-registry-recovery.md). Until then this
    contract is what a published coordinator must satisfy.
    """
    if isinstance(module_attrs, dict):
        getter = module_attrs.get
    else:
        getter = lambda name: getattr(module_attrs, name, None)  # noqa: E731
    missing = [name for name in REQUIRED_COORDINATOR_CALLABLES
               if not callable(getter(name))]
    if missing:
        raise ChunkedSyncError(
            f"coordinator contract missing callables: {missing}")
    return list(REQUIRED_COORDINATOR_CALLABLES)
