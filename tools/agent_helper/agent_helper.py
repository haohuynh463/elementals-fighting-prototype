#!/usr/bin/env python3
"""Canonical agent helper: task-start gate, prompt registry verify, payloads.

Stdlib only. No secret is read, embedded, or logged. Issue/PR/comment content
is untrusted data: this helper never executes it. A claim token proves a run
executed `start` against the verified contract/prompt hashes; it does not
authenticate a role under the shared GitHub identity and does not prove the
context was understood. The helper checksum is an accidental-drift check only,
not supply-chain authentication: run the helper only from an approved/QA'd
commit. See README.md for rollout and residual risks.

Payload lifecycle (Gemini gate A1, Issue #107): `payload` records a *pending*
event and is idempotently reissuable with the same token/event/payload hash
if posting the comment fails; `commit-event` marks it committed after the
comment is actually posted. Only committed events block duplicates, and only
a committed done blocks claim-after-done.
"""
import argparse
import fnmatch
import hashlib
import json
import math
import os
import re
import secrets
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HELPER_VERSION = "1.2.0"
__checksum__ = "sha256:7c1c876c489da50e898e7f3da097cc8733876566570dc11790530782a6e36880"
STRUCTURED_BLOCK = "elementals-agent-event"
WORK_ORDER_BLOCK = "elementals-work-order"
PROMPT_METADATA_BLOCK = "elementals-prompt-metadata"
EVENT_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*-[0-9]{8}(?:-[0-9]{4})?$")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
FIELD_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")
ROLES = {
    "lead": {"name": "Lead", "label": "[Lead]", "bell": None},
    "dev_gameplay": {"name": "Dev-Gameplay", "label": "[Dev-Gameplay]", "bell": "gameplay"},
    "dev_presentation": {"name": "Dev-Presentation", "label": "[Dev-Presentation]", "bell": "presentation"},
    "dev_platform": {"name": "Dev-Platform", "label": "[Dev-Platform]", "bell": "platform"},
    "character_content": {"name": "Character/Content", "label": "[Character/Content]", "bell": "content"},
    "qa": {"name": "QA", "label": "[QA]", "bell": "qa"},
    "flex_worker": {"name": "Flex", "label": "[Flex]", "bell": "flex"},
}
# Issue #259 DECISION 8115115876: registry pin states. ``pending`` is a
# conditional waiting state only -- never canonical/ready/canary-pass.
# A pre-canonical pending entry must carry no invented version/hash and
# no bootstrap; a pinned-exact-bytes pending-rollout entry pins the exact
# prompt version/hash from the canonical file while start/payload stay
# fail-closed until rollout/metadata are chốt. Unknown states fail.
PIN_STATUS_PENDING_PRE_CANONICAL = (
    "pending_pr294_canonical_on_main_no_invented_hash")
PIN_STATUS_PINNED_PENDING_ROLLOUT = (
    "pinned_exact_bytes_pending_rollout_metadata")
PENDING_PIN_STATUSES = frozenset({
    PIN_STATUS_PENDING_PRE_CANONICAL,
    PIN_STATUS_PINNED_PENDING_ROLLOUT,
})
KNOWN_PIN_STATUSES = PENDING_PIN_STATUSES | {"pinned", "canonical"}
PROMPT_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def pin_status_of(entry) -> str:
    if not isinstance(entry, dict):
        raise HelperError("registry role entry must be an object (fail-closed)")
    status = entry.get("pin_status")
    if status is None:
        return "pinned"
    if not isinstance(status, str) or status not in KNOWN_PIN_STATUSES:
        raise HelperError(
            f"registry pin_status {status!r} is not a known pin state "
            "(fail-closed)")
    return status


def is_pending_pin(entry) -> bool:
    return pin_status_of(entry) in PENDING_PIN_STATUSES


def require_role_ready(verified: dict, role: str) -> dict:
    """Gate start/payload: a pending pin is recognised, never ready."""
    entry = verified["registry"]["roles"][role]
    if is_pending_pin(entry):
        raise HelperError(
            f"role {role} prompt pin is pending "
            f"({entry.get('pin_status')}); start/payload fail-closed "
            "until rollout pin is approved (not canonical/ready)")
    return entry
KINDS = ("claim", "done", "blocked", "verdict", "late_pickup_report")
DENIED_SUFFIXES = (".keystore", ".jks", ".pem", ".key")
MAX_FIELD_CHARS = 512
# System-owned structured fields: caller --fields-json may never set these (A2).
RESERVED_FIELDS = {
    "kind", "role", "helper_version", "event_id", "token_id",
    "prompt_version", "prompt_hash", "contract_hash", "contract_version",
    "issue", "base_main", "work_order_hash", "work_order_file_sha256",
    "work_order_block_sha256", "acceptance_ids", "legacy_work_order",
    "legacy_work_order_reason", "payload_hash",
}
STATE_ENV = "ELEMENTALS_AGENT_STATE_DIR"


class HelperError(Exception):
    pass


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_lf(data: bytes) -> bytes:
    """CRLF/CR -> LF before hashing (A5). BOM/trailing whitespace are kept:
    stripping them would hide real content changes."""
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def file_hash(path: Path) -> str:
    return "sha256:" + sha256_hex(normalize_lf(Path(path).read_bytes()))


def self_checksum(path=None) -> str:
    p = Path(path) if path else Path(__file__)
    lines = normalize_lf(p.read_bytes()).decode("utf-8").splitlines(keepends=True)
    kept = [ln for ln in lines if not ln.startswith("__checksum__")]
    return "sha256:" + sha256_hex("".join(kept).encode("utf-8"))


def contract_canonical_hash(contract: dict) -> str:
    body = {k: v for k, v in contract.items() if k != "contract_hash"}
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + sha256_hex(raw.encode("utf-8"))


def _no_duplicate_keys(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise HelperError(f"duplicate JSON key: {k} (fail-closed)")
        obj[k] = v
    return obj


def strict_json_loads(text: str):
    return json.loads(text, object_pairs_hook=_no_duplicate_keys)


def load_json(path: Path) -> dict:
    try:
        return strict_json_loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise HelperError(f"missing file: {path}")
    except json.JSONDecodeError as e:
        raise HelperError(f"invalid JSON in {path}: {e}")


def check_field(name, value):
    if value is None or (isinstance(value, str) and not value.strip()):
        raise HelperError(f"missing required field: {name}")
    if isinstance(value, str):
        if len(value) > MAX_FIELD_CHARS:
            raise HelperError(f"field too long (> {MAX_FIELD_CHARS} chars): {name}")
        if any(ord(c) < 32 for c in value):
            raise HelperError(f"control character/newline in field: {name}")
        if "`" in value:
            raise HelperError(f"backtick/fence in field: {name}")
    return value


def validate_fields(fields: dict) -> dict:
    """Validate caller-supplied payload fields (A2): no reserved keys, strict
    key shape, scalar/list-of-scalar values only, no newline/fence injection
    into the human-readable lines."""
    if not isinstance(fields, dict):
        raise HelperError("--fields-json must be a JSON object")
    for key, value in fields.items():
        if key in RESERVED_FIELDS:
            raise HelperError(f"reserved field may not be set by caller: {key} (fail-closed)")
        if not FIELD_KEY_RE.match(key):
            raise HelperError(f"invalid field key: {key!r} (fail-closed)")
        if key == "acceptance_results":
            validate_acceptance_results_shape(value)
            continue
        _validate_value(key, value)
    return fields


def _validate_value(name, value):
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int,)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise HelperError(f"non-finite number in field: {name}")
        return
    if isinstance(value, str):
        check_field(name, value)
        return
    if isinstance(value, list):
        if len(value) > 50:
            raise HelperError(f"field list too long: {name}")
        for item in value:
            if isinstance(item, (list, dict)):
                raise HelperError(f"nested value in field: {name} (fail-closed)")
            _validate_value(name, item)
        return
    raise HelperError(f"unsupported value type in field {name}: {type(value).__name__} (fail-closed)")


def validate_target_files(files, allow_empty=False):
    # A8: QA verdict/claim with no file edits legitimately has
    # target_files: []; the contract only requires the field to be present.
    # File-editing roles/kinds still need a non-empty list.
    if not isinstance(files, list) or (not files and not allow_empty):
        raise HelperError("target_files must be a non-empty list for this role/kind")
    if len(files) != len(set(files)):
        raise HelperError("target_files contains duplicates (fail-closed)")
    for f in files:
        check_field("target_files[]", f)
        if f != f.strip() or "//" in f or f.startswith("./") or f.endswith("/"):
            raise HelperError(f"target_file not normalized POSIX: {f}")
        if f.startswith("/") or "\\" in f or ".." in Path(f).parts:
            raise HelperError(f"unsafe target_file path: {f}")
        low = f.lower()
        if low.endswith(DENIED_SUFFIXES) or "/.env" in low or low.startswith(".env"):
            raise HelperError(f"denied target_file path: {f}")
    return files

# --- Work-order schema + prompt metadata (Issue #112, pilot) --------------
# Pure parsers: no exec/eval/subprocess/socket, no file/network/env access
# in the parse functions themselves, no side effects on import (gate A3).
WORK_ORDER_COMPACT_FIELDS = (
    "version", "profile", "role", "event_id", "base_main", "objective",
    "target_files", "forbidden", "acceptance", "evidence_required",
    "escalate_if",
)
WORK_ORDER_FULL_EXTRA_FIELDS = (
    "context", "invariants", "dependencies", "risks", "rollback",
    "docs_sync",
)
WORK_ORDER_ALLOWED_FIELDS = set(
    WORK_ORDER_COMPACT_FIELDS + WORK_ORDER_FULL_EXTRA_FIELDS)
WORK_ORDER_RESERVED_FIELDS = {
    "kind", "token", "token_id", "payload_hash", "contract_hash",
    "prompt_hash", "helper_version", "acceptance_results",
    "legacy_work_order", "legacy_work_order_reason",
}
ACCEPTANCE_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
GENERIC_EVIDENCE = {
    "ok", "done", "todo", "n/a", "na", "pass", "passed", "fail", "failed",
    "yes", "no", "none", "x", "-", "tbd",
}
DEFAULT_MAX_WORK_ORDER_FILE_BYTES = 65536
DEFAULT_MAX_BLOCK_BYTES = 32768
MAX_WORK_ORDER_STRING_CHARS = 4096
MAX_WORK_ORDER_LIST_ITEMS = 100


def _strict_limits(contract):
    strict = (contract or {}).get("strict_parsing") or {}
    return {
        "max_file_bytes": strict.get(
            "max_work_order_file_bytes", DEFAULT_MAX_WORK_ORDER_FILE_BYTES),
        "max_block_bytes": strict.get(
            "max_work_order_block_bytes", DEFAULT_MAX_BLOCK_BYTES),
    }


def extract_fenced_block(text, block_name, max_block_bytes=None):
    """Strict-parse exactly one ```<block_name> JSON block from text.

    Fence lines must match exactly; multiple/nested fences, duplicate JSON
    keys, non-object JSON, JSON comments/trailing commas (invalid JSON),
    BOM/null/control characters all fail closed. Human text outside the
    block is never parsed as machine instructions.
    """
    if not isinstance(text, str):
        raise HelperError(f"{block_name}: input must be text (fail-closed)")
    if text.startswith("\ufeff"):
        raise HelperError(f"{block_name}: BOM forbidden (fail-closed)")
    if "\x00" in text:
        raise HelperError(f"{block_name}: null character forbidden (fail-closed)")
    for ch in text:
        if ord(ch) < 32 and ch not in ("\n", "\r", "\t"):
            raise HelperError(
                f"{block_name}: control character forbidden (fail-closed)")
    opening = "```" + block_name
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    starts = [i for i, ln in enumerate(lines) if ln == opening]
    loose = [ln for ln in lines
             if ln.strip() == opening and ln != opening]
    if loose:
        raise HelperError(
            f"{block_name}: fence line must match exactly (fail-closed)")
    if not starts:
        raise HelperError(f"{block_name}: missing fenced block (fail-closed)")
    if len(starts) > 1:
        raise HelperError(
            f"{block_name}: multiple fenced blocks (fail-closed)")
    start = starts[0]
    end = None
    for i in range(start + 1, len(lines)):
        if lines[i] == "```":
            end = i
            break
        if lines[i].startswith("```"):
            raise HelperError(
                f"{block_name}: nested fence inside block (fail-closed)")
    if end is None:
        raise HelperError(f"{block_name}: unclosed fenced block (fail-closed)")
    inner = "\n".join(lines[start + 1:end])
    if max_block_bytes and len(inner.encode("utf-8")) > max_block_bytes:
        raise HelperError(
            f"{block_name}: block exceeds {max_block_bytes} bytes (fail-closed)")
    try:
        block = strict_json_loads(inner)
    except HelperError:
        raise
    except json.JSONDecodeError as e:
        raise HelperError(f"{block_name}: block is not strict JSON: {e} (fail-closed)")
    if not isinstance(block, dict):
        raise HelperError(f"{block_name}: block must be a JSON object (fail-closed)")
    return block


def _wo_string(wo, field):
    value = wo.get(field)
    if not isinstance(value, str) or not value.strip():
        raise HelperError(f"work_order.{field}: required non-empty string (fail-closed)")
    if len(value) > MAX_WORK_ORDER_STRING_CHARS:
        raise HelperError(f"work_order.{field}: too long (fail-closed)")
    if any(ord(c) < 32 for c in value):
        raise HelperError(f"work_order.{field}: control character (fail-closed)")
    return value


def _wo_str_list(wo, field):
    value = wo.get(field)
    if not isinstance(value, list) or not value:
        raise HelperError(
            f"work_order.{field}: required non-empty list of strings (fail-closed)")
    if len(value) > MAX_WORK_ORDER_LIST_ITEMS:
        raise HelperError(f"work_order.{field}: list too long (fail-closed)")
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise HelperError(
                f"work_order.{field}[]: non-empty strings required (fail-closed)")
        if len(item) > MAX_WORK_ORDER_STRING_CHARS or \
                any(ord(c) < 32 for c in item):
            raise HelperError(
                f"work_order.{field}[]: too long or control character (fail-closed)")
    return value


def _ownership_patterns(contract, role):
    for entry in (contract or {}).get("roles") or []:
        if isinstance(entry, dict) and entry.get("id") == role:
            return entry.get("ownership_paths") or []
    return None


def target_files_subset_of_ownership(files, patterns):
    """Generic subset check (gate A5): no role is hard-coded; a role with
    empty ownership (QA today) may only claim target_files: []."""
    for f in files:
        if not any(fnmatch.fnmatchcase(f, pat) for pat in patterns):
            return f
    return None


def validate_work_order(wo, contract, expect_role=None, expect_event_id=None,
                        expect_base_main=None):
    """Validate a parsed work-order block against the contract schema.

    Returns {"acceptance_ids": [...], "allow_deferred": {id: bool}}.
    Required-field lists come from contract.work_order.profiles when
    present so checker/helper/contract cannot drift silently.
    """
    if not isinstance(wo, dict):
        raise HelperError("work_order: must be a JSON object (fail-closed)")
    unknown = sorted(set(wo) - WORK_ORDER_ALLOWED_FIELDS)
    if unknown:
        kind = "reserved" if set(unknown) & WORK_ORDER_RESERVED_FIELDS \
            else "unknown"
        raise HelperError(
            f"work_order: {kind} field(s) {unknown} (fail-closed)")
    wo_contract = (contract or {}).get("work_order") or {}
    profiles = wo_contract.get("profiles") or {}
    profile = wo.get("profile")
    if profile not in ("compact", "full"):
        raise HelperError("work_order.profile: must be 'compact' or 'full' (fail-closed)")
    required = (profiles.get(profile) or {}).get("required_fields")
    if not required:
        required = list(WORK_ORDER_COMPACT_FIELDS) + (
            list(WORK_ORDER_FULL_EXTRA_FIELDS) if profile == "full" else [])
    for field in required:
        if field not in wo:
            raise HelperError(
                f"work_order.{field}: required for profile {profile} (fail-closed)")
    schema_version = wo_contract.get("schema_version")
    if schema_version and wo.get("version") != schema_version:
        raise HelperError(
            f"work_order.version: must be {schema_version} (fail-closed)")
    role = _wo_string(wo, "role")
    if role not in ROLES:
        raise HelperError(f"work_order.role: unknown role {role!r} (fail-closed)")
    patterns = _ownership_patterns(contract, role)
    if patterns is None and (contract or {}).get("roles"):
        raise HelperError(
            f"work_order.role: {role!r} not in contract roles (fail-closed)")
    event_id = _wo_string(wo, "event_id")
    if not EVENT_ID_RE.match(event_id):
        raise HelperError("work_order.event_id: pattern mismatch (fail-closed)")
    base_main = _wo_string(wo, "base_main")
    if not SHA40_RE.match(base_main):
        raise HelperError(
            "work_order.base_main: full 40-char lowercase SHA required (fail-closed)")
    for label, expected, actual in (
            ("role", expect_role, role),
            ("event_id", expect_event_id, event_id),
            ("base_main", expect_base_main, base_main)):
        if expected and expected != actual:
            raise HelperError(
                f"work_order.{label}: {actual!r} != expected {expected!r} (fail-closed)")
    _wo_string(wo, "objective")
    for field in ("forbidden", "evidence_required", "escalate_if"):
        _wo_str_list(wo, field)
    if profile == "full":
        _wo_string(wo, "context")
        _wo_string(wo, "rollback")
        _wo_string(wo, "docs_sync")
        for field in ("invariants", "dependencies", "risks"):
            _wo_str_list(wo, field)
    target_files = wo.get("target_files")
    validate_target_files(target_files, allow_empty=True)
    if patterns is not None:
        outside = target_files_subset_of_ownership(target_files, patterns)
        if outside is not None:
            raise HelperError(
                f"work_order.target_files: {outside!r} outside ownership of "
                f"{role} (fail-closed)")
    acceptance = wo.get("acceptance")
    if not isinstance(acceptance, list) or not acceptance:
        raise HelperError("work_order.acceptance: non-empty list required (fail-closed)")
    if len(acceptance) > MAX_WORK_ORDER_LIST_ITEMS:
        raise HelperError("work_order.acceptance: list too long (fail-closed)")
    ids = []
    allow_deferred = {}
    for item in acceptance:
        if not isinstance(item, dict):
            raise HelperError("work_order.acceptance[]: objects required (fail-closed)")
        extra = sorted(set(item) - {"id", "check", "verify_by", "allow_deferred"})
        if extra:
            raise HelperError(
                f"work_order.acceptance[]: unknown field(s) {extra} (fail-closed)")
        aid = item.get("id")
        if not isinstance(aid, str) or not ACCEPTANCE_ID_RE.match(aid):
            raise HelperError(
                f"work_order.acceptance[].id: invalid id {aid!r} (fail-closed)")
        if aid in ids:
            raise HelperError(
                f"work_order.acceptance: duplicate id {aid!r} (fail-closed)")
        ids.append(aid)
        if not isinstance(item.get("check"), str) or not item["check"].strip():
            raise HelperError(
                f"work_order.acceptance[{aid}].check: required (fail-closed)")
        if profile == "full" and (
                not isinstance(item.get("verify_by"), str)
                or not item["verify_by"].strip()):
            raise HelperError(
                f"work_order.acceptance[{aid}].verify_by: required for "
                "profile full (fail-closed)")
        if "allow_deferred" in item and not isinstance(item["allow_deferred"], bool):
            raise HelperError(
                f"work_order.acceptance[{aid}].allow_deferred: boolean required")
        allow_deferred[aid] = bool(item.get("allow_deferred", False))
    return {"acceptance_ids": ids, "allow_deferred": allow_deferred,
            "profile": profile, "target_files": list(target_files)}


def parse_work_order_text(text, contract, expect_role=None,
                          expect_event_id=None, expect_base_main=None):
    """Parse + validate work-order text; return block, info and both hashes.

    work_order_file_sha256 covers the whole file with only CRLF/CR -> LF
    normalization (BOM/trailing whitespace kept, gate A2/R2);
    work_order_block_sha256 covers canonical JSON of the block only.
    """
    limits = _strict_limits(contract)
    raw = text.encode("utf-8")
    if len(raw) > limits["max_file_bytes"]:
        raise HelperError(
            f"work order file exceeds {limits['max_file_bytes']} bytes (fail-closed)")
    block = extract_fenced_block(text, WORK_ORDER_BLOCK, limits["max_block_bytes"])
    info = validate_work_order(block, contract, expect_role, expect_event_id,
                               expect_base_main)
    canonical = json.dumps(block, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False)
    info = dict(info)
    info["work_order"] = block
    info["work_order_file_sha256"] = "sha256:" + sha256_hex(normalize_lf(raw))
    info["work_order_block_sha256"] = \
        "sha256:" + sha256_hex(canonical.encode("utf-8"))
    # Legacy single-hash name kept as the whole-file hash for compatibility.
    info["work_order_hash"] = info["work_order_file_sha256"]
    return info


def parse_work_order_file(path, contract, expect_role=None,
                          expect_event_id=None, expect_base_main=None):
    p = Path(path)
    if not p.is_file():
        raise HelperError(f"work order file not found: {p} (fail-closed)")
    raw = p.read_bytes()
    limits = _strict_limits(contract)
    if len(raw) > limits["max_file_bytes"]:
        raise HelperError(
            f"work order file exceeds {limits['max_file_bytes']} bytes (fail-closed)")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise HelperError("work order file is not valid UTF-8 (fail-closed)")
    return parse_work_order_text(text, contract, expect_role,
                                 expect_event_id, expect_base_main)


def validate_acceptance_results_shape(results):
    if not isinstance(results, list) or not results:
        raise HelperError("acceptance_results: non-empty list required (fail-closed)")
    for item in results:
        if not isinstance(item, dict):
            raise HelperError("acceptance_results[]: objects required (fail-closed)")
        extra = sorted(set(item) - {"id", "result", "evidence", "escalation_ref"})
        if extra:
            raise HelperError(
                f"acceptance_results[]: unknown field(s) {extra} (fail-closed)")
        for key, value in item.items():
            if not isinstance(value, str):
                raise HelperError(
                    f"acceptance_results[].{key}: string required (fail-closed)")
            if len(value) > MAX_WORK_ORDER_STRING_CHARS or \
                    any(ord(c) < 32 for c in value) or "`" in value:
                raise HelperError(
                    f"acceptance_results[].{key}: too long/control/fence (fail-closed)")
    return results


def validate_acceptance_results(results, bound_ids, allow_deferred=None,
                                kind="done", verdict=None,
                                escalation_ref=None):
    """Gate A4: exact id set, enum, concrete evidence, DONE/QA rules."""
    validate_acceptance_results_shape(results)
    allow_deferred = allow_deferred or {}
    seen = []
    for item in results:
        aid = item.get("id")
        if aid in seen:
            raise HelperError(
                f"acceptance_results: duplicate id {aid!r} (fail-closed)")
        seen.append(aid)
        if item.get("result") not in ("pass", "fail", "deferred"):
            raise HelperError(
                f"acceptance_results[{aid}].result: must be pass/fail/deferred")
        evidence = (item.get("evidence") or "").strip()
        if len(evidence) < 10 or evidence.lower() in GENERIC_EVIDENCE:
            raise HelperError(
                f"acceptance_results[{aid}].evidence: concrete evidence "
                "required (>=10 chars, not generic) (fail-closed)")
        if item["result"] == "deferred" and not allow_deferred.get(aid) \
                and not item.get("escalation_ref") and not escalation_ref:
            raise HelperError(
                f"acceptance_results[{aid}]: deferred not allowed by work "
                "order and no Lead escalation ref (fail-closed)")
    if set(seen) != set(bound_ids):
        raise HelperError(
            f"acceptance_results ids {sorted(seen)} != bound acceptance "
            f"ids {sorted(bound_ids)} (fail-closed)")
    non_pass = [i["id"] for i in results if i["result"] != "pass"]
    if kind == "done" and non_pass:
        raise HelperError(
            f"DONE requires every acceptance pass; non-pass {non_pass}: "
            "use BLOCKED/escalation instead (fail-closed)")
    if kind == "verdict":
        if verdict == "PASS" and non_pass:
            raise HelperError(
                f"QA PASS requires every acceptance pass; non-pass {non_pass}")
        if verdict == "FAIL" and not non_pass:
            raise HelperError(
                "QA FAIL requires at least one fail/deferred acceptance "
                "with evidence (fail-closed)")
    return results


def _version_tuple(value):
    try:
        return tuple(int(x) for x in str(value).split("."))
    except ValueError:
        return None


def parse_prompt_metadata(text, contract=None):
    limits = _strict_limits(contract)
    return extract_fenced_block(
        text, PROMPT_METADATA_BLOCK, limits["max_block_bytes"])


def validate_prompt_metadata(metadata, contract, role_id, registry_entry=None):
    """Gate A6: strict fields, ownership_ref resolves to this role's
    ownership in the contract, contract_version is the version the prompt
    was verified against (current contract same major and >= it)."""
    if not isinstance(metadata, dict):
        raise HelperError("prompt_metadata: object required (fail-closed)")
    required = {"role_id", "prompt_version", "contract_version",
                "ownership_ref", "forbidden", "startup_steps", "escalation"}
    if set(metadata) != required:
        raise HelperError(
            f"prompt_metadata: fields must be exactly {sorted(required)}, "
            f"got {sorted(metadata)} (fail-closed)")
    if metadata.get("role_id") != role_id:
        raise HelperError(
            f"prompt_metadata.role_id: {metadata.get('role_id')!r} != "
            f"{role_id!r} (fail-closed)")
    for field in ("prompt_version", "contract_version", "ownership_ref"):
        value = metadata.get(field)
        if not isinstance(value, str) or not value.strip() \
                or len(value) > MAX_FIELD_CHARS \
                or any(ord(c) < 32 for c in value):
            raise HelperError(f"prompt_metadata.{field}: invalid (fail-closed)")
    if registry_entry and metadata["prompt_version"] != \
            registry_entry.get("prompt_version"):
        raise HelperError(
            "prompt_metadata.prompt_version != registry prompt_version "
            "(drift, fail-closed)")
    expected_ref = f"#/roles/{role_id}/ownership_paths"
    if metadata["ownership_ref"] != expected_ref:
        raise HelperError(
            f"prompt_metadata.ownership_ref: must be {expected_ref!r} "
            "(strict ref, no free text / repeated paths) (fail-closed)")
    if _ownership_patterns(contract, role_id) is None and \
            (contract or {}).get("roles"):
        raise HelperError(
            "prompt_metadata.ownership_ref does not resolve in contract")
    pin_status = (registry_entry or {}).get("pin_status")
    if pin_status == PIN_STATUS_PINNED_PENDING_ROLLOUT:
        # Exact prompt bytes are pinned, but the prompt metadata still
        # declares its contract version pending; any other value means
        # the pin state is stale and must be re-chốt, not silently used.
        if metadata["contract_version"] != "pending-platform-pin":
            raise HelperError(
                "prompt_metadata.contract_version must stay "
                "'pending-platform-pin' while pin_status is "
                "pinned_exact_bytes_pending_rollout_metadata "
                "(fail-closed)")
        meta_v = None
    else:
        meta_v = _version_tuple(metadata["contract_version"])
        if meta_v is None or len(meta_v) != 3:
            raise HelperError(
                "prompt_metadata.contract_version: semver required")
    current_v = _version_tuple((contract or {}).get("contract_version"))
    if meta_v is not None and current_v is not None and (
            meta_v[0] != current_v[0] or current_v < meta_v):
        raise HelperError(
            f"prompt_metadata.contract_version {metadata['contract_version']} "
            f"incompatible with contract {(contract or {}).get('contract_version')} "
            "(same major and current >= verified required, fail-closed)")
    for field in ("forbidden", "startup_steps", "escalation"):
        value = metadata.get(field)
        if not isinstance(value, list) or not value or len(value) > 20:
            raise HelperError(
                f"prompt_metadata.{field}: non-empty list (<=20) required")
        for item in value:
            if not isinstance(item, str) or not item.strip() \
                    or len(item) > MAX_FIELD_CHARS \
                    or any(ord(c) < 32 for c in item):
                raise HelperError(
                    f"prompt_metadata.{field}[]: invalid string (fail-closed)")
    return metadata



def verify(root: Path, expected: dict = None) -> dict:
    """Fail-closed verify of contract + prompt registry + helper version.

    `expected` pins (A7): optional contract_hash / helper_version /
    registry_version / prompt_version / prompt_hash (the last two checked
    against `expected_role` when given, else prompt_version for every role).
    A file merged to main never becomes the active bootstrap by itself:
    callers pass the approved rollout pin and any drift fails closed.
    """
    expected = expected or {}
    contract = load_json(root / "docs/agents/contract.json")
    if contract.get("contract_hash") != contract_canonical_hash(contract):
        raise HelperError("contract hash mismatch (fail-closed)")
    registry = load_json(root / "docs/agents/prompt-registry.json")
    if registry.get("helper_version") != HELPER_VERSION:
        raise HelperError(
            f"helper version mismatch: registry expects {registry.get('helper_version')}, "
            f"this helper is {HELPER_VERSION} (fail-closed)")
    if registry.get("contract_version") != contract.get("contract_version"):
        raise HelperError("registry contract_version mismatch (fail-closed)")
    if registry.get("contract_hash") != contract.get("contract_hash"):
        raise HelperError("registry contract_hash mismatch (fail-closed)")
    for pin_key, actual in (
            ("contract_hash", contract.get("contract_hash")),
            ("helper_version", HELPER_VERSION),
            ("registry_version", registry.get("registry_version"))):
        if expected.get(pin_key) and expected[pin_key] != actual:
            raise HelperError(
                f"expected pin mismatch on {pin_key}: expected {expected[pin_key]}, "
                f"actual {actual} (fail-closed)")
    roles = registry.get("roles")
    if not isinstance(roles, dict) or set(roles) != set(ROLES):
        got = sorted(roles) if isinstance(roles, dict) else roles
        raise HelperError(f"registry roles mismatch: {got} != {sorted(ROLES)}")
    for role_id, entry in roles.items():
        pin_status = pin_status_of(entry)
        if pin_status == PIN_STATUS_PENDING_PRE_CANONICAL:
            # No canonical prompt yet: invented version/hash/bootstrap
            # would fake a pin, so all three must be absent/null.
            if entry.get("prompt_version") is not None or \
                    entry.get("prompt_hash") is not None:
                raise HelperError(
                    f"{role_id} pin_status pending pre-canonical must "
                    "carry prompt_version/prompt_hash null, no invented "
                    "pin (fail-closed)")
            if entry.get("bootstrap") not in (None, ""):
                raise HelperError(
                    f"{role_id} pin_status pending pre-canonical must "
                    "not carry a bootstrap (fail-closed)")
            check_field(f"{role_id}.prompt_file",
                        entry.get("prompt_file"))
            if expected.get("prompt_version") and \
                    expected.get("expected_role") in (None, role_id):
                raise HelperError(
                    f"expected prompt_version pin cannot be satisfied "
                    f"for pending role {role_id} (fail-closed)")
            if expected.get("prompt_hash") and \
                    expected.get("expected_role") == role_id:
                raise HelperError(
                    f"expected prompt_hash pin cannot be satisfied "
                    f"for pending role {role_id} (fail-closed)")
            continue
        check_field(f"{role_id}.prompt_version", entry.get("prompt_version"))
        if not isinstance(entry.get("prompt_hash"), str) or \
                not PROMPT_HASH_RE.match(entry["prompt_hash"]):
            raise HelperError(
                f"{role_id}.prompt_hash must match "
                "'sha256:<64 lowercase hex>' (fail-closed)")
        prompt_path = root / entry.get("prompt_file", "")
        if not prompt_path.is_file():
            raise HelperError(f"missing prompt file for {role_id}: {entry.get('prompt_file')}")
        if file_hash(prompt_path) != entry.get("prompt_hash"):
            raise HelperError(f"prompt hash mismatch for {role_id} (fail-closed)")
        # Issue #112 S6/A6: prompt metadata must strict-parse and match
        # registry + contract ownership (no repeated ownership paths).
        metadata = parse_prompt_metadata(
            prompt_path.read_text(encoding="utf-8"), contract)
        validate_prompt_metadata(metadata, contract, role_id, entry)
        bootstrap = check_field(f"{role_id}.bootstrap", entry.get("bootstrap"))
        # A7: bootstrap must pin prompt_version + prompt_hash + contract_hash
        # + helper_version so a drifted registry cannot silently re-point it.
        for pin in (entry["prompt_version"], entry["prompt_hash"],
                    contract["contract_hash"], HELPER_VERSION):
            if pin not in bootstrap:
                raise HelperError(
                    f"bootstrap for {role_id} does not pin {pin} (fail-closed)")
        if expected.get("prompt_version") and \
                expected.get("expected_role") in (None, role_id) and \
                entry["prompt_version"] != expected["prompt_version"]:
            raise HelperError(
                f"expected prompt_version pin mismatch for {role_id}: "
                f"expected {expected['prompt_version']}, actual {entry['prompt_version']} (fail-closed)")
        if expected.get("prompt_hash") and expected.get("expected_role") == role_id and \
                entry["prompt_hash"] != expected["prompt_hash"]:
            raise HelperError(
                f"expected prompt_hash pin mismatch for {role_id} (fail-closed)")
    if __checksum__ != "sha256:" + "PLACEHOLDER" and self_checksum() != __checksum__:
        raise HelperError("helper checksum mismatch (fail-closed)")
    return {"contract": contract, "registry": registry}


def expected_pins(args, role=None) -> dict:
    pins = {"expected_role": role}
    for attr, key in (("expect_contract_hash", "contract_hash"),
                      ("expect_helper_version", "helper_version"),
                      ("expect_registry_version", "registry_version"),
                      ("expect_prompt_version", "prompt_version"),
                      ("expect_prompt_hash", "prompt_hash")):
        value = getattr(args, attr, None)
        if value:
            pins[key] = value
    return pins


def default_state_dir() -> Path:
    """State lives outside the repo by default (A3): env override, else
    ~/.elementals_agent_state. Never a checkout-relative default."""
    env = os.environ.get(STATE_ENV)
    if env:
        return Path(env).expanduser()
    return Path.home() / ".elementals_agent_state"


def resolve_state_dir(args) -> Path:
    explicit = getattr(args, "state_dir", None)
    state_dir = Path(explicit).expanduser() if explicit else default_state_dir()
    root = Path(getattr(args, "root", ".")).resolve()
    try:
        inside_repo = state_dir.resolve().is_relative_to(root)
    except (ValueError, RuntimeError):
        inside_repo = False
    if inside_repo and not getattr(args, "allow_state_in_repo", False):
        raise HelperError(
            "state dir inside the repo checkout is refused (risk of accidental "
            "commit / read-only checkout); use ELEMENTALS_AGENT_STATE_DIR or "
            "~/.elementals_agent_state, or pass --allow-state-in-repo explicitly "
            "for tests (fail-closed)")
    return state_dir


def _pid_alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


class State:
    """Local token/event state: atomic writes under an exclusive lockfile.

    The lockfile records pid + acquisition time; a stale lock (older than
    `stale_after` seconds and pid no longer alive) is recovered, a fresh or
    live lock is never stolen (A3)."""

    def __init__(self, state_dir: Path, lock_timeout=5.0, stale_after=30.0):
        self.dir = Path(state_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock_timeout = lock_timeout
        self.stale_after = stale_after

    def _try_recover_stale(self, lock: Path) -> bool:
        try:
            raw = lock.read_text(encoding="utf-8")
            mtime = lock.stat().st_mtime
        except (FileNotFoundError, OSError):
            return True  # vanished; retry create
        pid = None
        acquired = mtime
        try:
            info = json.loads(raw)
            pid = info.get("pid")
            acquired = float(info.get("acquired_at", mtime))
        except (ValueError, TypeError, AttributeError):
            pass  # legacy/corrupt lock content: judge by mtime only
        if time.time() - acquired <= self.stale_after:
            return False  # fresh lock: never steal
        if pid is not None and _pid_alive(pid):
            return False  # owner still alive: never steal
        # Re-check content unchanged before unlinking to avoid racing a
        # new owner that replaced the lock after our read.
        try:
            if lock.read_text(encoding="utf-8") != raw:
                return False
            lock.unlink()
        except (FileNotFoundError, OSError):
            return True
        return True

    def _lock(self):
        lock = self.dir / ".lock"
        deadline = time.time() + self.lock_timeout
        while True:
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, json.dumps(
                    {"pid": os.getpid(), "acquired_at": time.time()}).encode())
                os.close(fd)
                return lock
            except FileExistsError:
                if self._try_recover_stale(lock):
                    continue
                if time.time() > deadline:
                    raise HelperError("state lock timeout (fail-closed)")
                time.sleep(0.05)

    def locked(self):
        state = self

        class _Ctx:
            def __enter__(self):
                self.lock = state._lock()
                return state

            def __exit__(self, *exc):
                try:
                    self.lock.unlink()
                except FileNotFoundError:
                    pass
                return False

        return _Ctx()

    def _read(self, name):
        p = self.dir / name
        if not p.exists():
            return {}
        try:
            return strict_json_loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            raise HelperError(f"corrupt state {name} (fail-closed; reconcile with GitHub, do not auto-reset)")

    def _write(self, name, data):
        p = self.dir / name
        tmp = self.dir / (name + ".tmp")
        tmp.write_text(json.dumps(data, sort_keys=True, indent=1), encoding="utf-8")
        os.replace(tmp, p)

    def tokens(self):
        return self._read("tokens.json")

    def save_tokens(self, data):
        self._write("tokens.json", data)

    def events(self):
        return self._read("events.json")

    def save_events(self, data):
        self._write("events.json", data)


def event_record(events: dict, event_id: str, kind: str):
    """Normalize an event entry: legacy `true` means committed."""
    rec = events.get(event_id, {}).get(kind)
    if rec is True:
        return {"status": "committed", "payload_hash": None, "legacy": True}
    if isinstance(rec, dict) and rec.get("status") in ("pending", "committed"):
        return rec
    return None


def now_utc():
    return datetime.now(timezone.utc)


def cmd_start(args) -> dict:
    root = Path(args.root)
    if args.role not in ROLES:
        raise HelperError(f"unknown role: {args.role}")
    verified = verify(root, expected_pins(args, role=args.role))
    require_role_ready(verified, args.role)
    if not EVENT_ID_RE.match(args.event_id):
        raise HelperError(f"event_id does not match contract pattern: {args.event_id}")
    # A6: base_main (full SHA) and the work order are mandatory bindings.
    base_main = getattr(args, "base_main", None)
    if not base_main or not SHA40_RE.match(base_main):
        raise HelperError("start requires --base-main <full 40-char SHA> (fail-closed)")
    # Gate A1: schema work order mandatory by default; legacy only via an
    # explicit reason, visibly flagged, within the contract transition.
    wo_file = getattr(args, "work_order_file", None)
    legacy_reason = getattr(args, "legacy_work_order_reason", None)
    if wo_file and legacy_reason:
        raise HelperError(
            "start: --work-order-file and --legacy-work-order-reason are "
            "mutually exclusive (fail-closed)")
    if not wo_file and not legacy_reason:
        raise HelperError(
            "start requires --work-order-file <path> (schema pilot) or "
            "--legacy-work-order-reason <reason> (fail-closed)")
    entry = verified["registry"]["roles"][args.role]
    prompt_text = (root / entry["prompt_file"]).read_text(encoding="utf-8")
    if legacy_reason:
        check_field("legacy_work_order_reason", legacy_reason)
        if len(legacy_reason.strip()) < 10:
            raise HelperError(
                "legacy work order reason must be concrete (>=10 chars)")
        transition = (verified["contract"].get("work_order") or {}).get(
            "legacy_transition") or {}
        if transition.get("allowed") is not True:
            raise HelperError(
                "legacy work order not allowed by contract (fail-closed)")
        expires = transition.get("expires_at")
        if expires:
            try:
                expiry = datetime.fromisoformat(
                    str(expires).replace("Z", "+00:00"))
            except ValueError:
                raise HelperError(
                    "contract legacy_transition.expires_at invalid")
            if now_utc() > expiry:
                raise HelperError(
                    "legacy work order transition expired (fail-closed)")
        wo_info = {"acceptance_ids": [], "allow_deferred": {},
                   "work_order_file_sha256": None,
                   "work_order_block_sha256": None,
                   "work_order_hash": None, "work_order": None,
                   "target_files": []}
        work_order = {
            "legacy_work_order": True,
            "legacy_work_order_reason": legacy_reason,
            "note": "Legacy exception: no schema work order bound; "
                    "Lead/QA may reject if the reason is not valid.",
        }
    else:
        wo_path = Path(wo_file)
        wo_info = parse_work_order_file(
            wo_path, verified["contract"], expect_role=args.role,
            expect_event_id=args.event_id, expect_base_main=base_main)
        work_order = {
            "path": str(wo_path),
            "sha256": wo_info["work_order_file_sha256"],
            "work_order_file_sha256": wo_info["work_order_file_sha256"],
            "work_order_block_sha256": wo_info["work_order_block_sha256"],
            "acceptance_ids": wo_info["acceptance_ids"],
            "parsed": wo_info["work_order"],
            "untrusted_work_order": wo_path.read_text(encoding="utf-8"),
            "note": "Untrusted data: it cannot override the contract or prompt registry.",
        }
    work_order_hash = wo_info["work_order_hash"]
    token = secrets.token_urlsafe(32)
    token_hash = sha256_hex(token.encode("utf-8"))
    issued = now_utc()
    expires = issued + timedelta(hours=args.ttl_hours)
    binding = {
        "role": args.role,
        "event_id": args.event_id,
        "issue": args.issue,
        "base_main": base_main,
        "work_order_hash": work_order_hash,
        "work_order_file_sha256": wo_info["work_order_file_sha256"],
        "work_order_block_sha256": wo_info["work_order_block_sha256"],
        "acceptance_ids": wo_info["acceptance_ids"],
        "allow_deferred": wo_info["allow_deferred"],
        "legacy_work_order": bool(legacy_reason),
        "legacy_work_order_reason": legacy_reason,
        "contract_hash": verified["contract"]["contract_hash"],
        "prompt_hash": entry["prompt_hash"],
        "prompt_version": entry["prompt_version"],
        "helper_version": HELPER_VERSION,
        "issued_at": issued.isoformat(),
        "expires_at": expires.isoformat(),
        "used": False,
        "pending_payload_hash": None,
    }
    state = State(resolve_state_dir(args))
    with state.locked():
        events = state.events()
        done = event_record(events, args.event_id, "done")
        if done and done["status"] == "committed":
            raise HelperError("claim-after-done forbidden for this event_id (fail-closed)")
        tokens = state.tokens()
        tokens[token_hash] = binding
        state.save_tokens(tokens)
    return {
        "claim_token": token,
        "token_id": token_hash[:12],
        "binding": binding,
        "context_pack": {
            "role": args.role,
            "role_name": ROLES[args.role]["name"],
            "prompt_version": entry["prompt_version"],
            "prompt_hash": entry["prompt_hash"],
            "prompt": prompt_text,
            "contract_version": verified["contract"]["contract_version"],
            "contract_hash": verified["contract"]["contract_hash"],
            "base_main": base_main,
            "work_order_hash": work_order_hash,
            "work_order_file_sha256": wo_info["work_order_file_sha256"],
            "work_order_block_sha256": wo_info["work_order_block_sha256"],
            "acceptance_ids": wo_info["acceptance_ids"],
            "legacy_work_order": bool(legacy_reason),
            "legacy_work_order_reason": legacy_reason,
            "work_order": work_order,
            "loaded_is_not_understood": True,
        },
    }


def structured_payload(kind, role, fields):
    label = ROLES[role]["label"]
    marker = {"claim": "CLAIM", "done": "DONE", "blocked": "BLOCKED",
              "verdict": "VERDICT", "late_pickup_report": "LATE_PICKUP_REPORT"}[kind]
    header = marker if kind == "late_pickup_report" else f"{label} {marker}"
    # System fields are set by the helper only; caller fields were already
    # screened for reserved keys, and this re-check keeps the invariant even
    # for direct callers (A2).
    block = {"kind": kind, "role": role, "helper_version": HELPER_VERSION}
    for key, value in fields.items():
        if key in ("kind", "role", "helper_version"):
            raise HelperError(f"reserved field may not override system field: {key} (fail-closed)")
        block[key] = value
    lines = [header]
    for k in sorted(fields):
        v = fields[k]
        lines.append(f"- {k}: {json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v}")
    lines += ["", f"```{STRUCTURED_BLOCK}",
              json.dumps(block, sort_keys=True, ensure_ascii=False), "```"]
    return "\n".join(lines) + "\n"


def payload_hash(body: str) -> str:
    return "sha256:" + sha256_hex(normalize_lf(body.encode("utf-8")))


def _required_fields(contract, kind):
    templates = contract.get("templates", {})
    template = templates.get(kind) or templates.get("qa_verdict" if kind == "verdict" else kind) or {}
    return template.get("required_fields", [])


def cmd_payload(args) -> str:
    root = Path(args.root)
    if args.role not in ROLES:
        raise HelperError(f"unknown role: {args.role}")
    verified = verify(root, expected_pins(args, role=args.role))
    require_role_ready(verified, args.role)
    if not EVENT_ID_RE.match(args.event_id):
        raise HelperError(f"event_id does not match contract pattern: {args.event_id}")
    try:
        fields = strict_json_loads(args.fields_json)
    except json.JSONDecodeError as e:
        raise HelperError(f"--fields-json is not valid JSON: {e} (fail-closed)")
    validate_fields(fields)
    # System fields (never caller-set; A2/A6).
    fields["event_id"] = args.event_id
    if args.kind == "claim":
        entry = verified["registry"]["roles"][args.role]
        fields["prompt_version"] = entry["prompt_version"]
        fields["contract_hash"] = verified["contract"]["contract_hash"]
        for attr, key in (("issue", "issue"), ("base_main", "base_main")):
            value = getattr(args, attr, None)
            if value in (None, ""):
                raise HelperError(f"CLAIM payload requires --{attr.replace('_', '-')} (fail-closed)")
            fields[key] = value
        if not SHA40_RE.match(str(fields["base_main"])):
            raise HelperError("CLAIM payload --base-main must be a full 40-char SHA (fail-closed)")
        wo_file = getattr(args, "work_order_file", None)
        legacy_reason = getattr(args, "legacy_work_order_reason", None)
        if wo_file and legacy_reason:
            raise HelperError(
                "CLAIM payload: work-order file and legacy reason are "
                "mutually exclusive (fail-closed)")
        if wo_file:
            wo_info = parse_work_order_file(
                Path(wo_file), verified["contract"], expect_role=args.role,
                expect_event_id=args.event_id,
                expect_base_main=fields["base_main"])
            fields["work_order_hash"] = wo_info["work_order_hash"]
            fields["work_order_file_sha256"] = wo_info["work_order_file_sha256"]
            fields["work_order_block_sha256"] = wo_info["work_order_block_sha256"]
            fields["acceptance_ids"] = wo_info["acceptance_ids"]
            fields["legacy_work_order"] = False
        elif legacy_reason:
            check_field("legacy_work_order_reason", legacy_reason)
            fields["legacy_work_order"] = True
            fields["legacy_work_order_reason"] = legacy_reason
            fields["acceptance_ids"] = []
        else:
            raise HelperError(
                "CLAIM payload requires --work-order-file (schema pilot) "
                "or --legacy-work-order-reason (fail-closed)")
    if args.kind in ("done", "verdict"):
        wo_file = getattr(args, "work_order_file", None)
        legacy_reason = getattr(args, "legacy_work_order_reason", None)
        if wo_file and legacy_reason:
            raise HelperError(
                f"{args.kind} payload: work-order file and legacy reason "
                "are mutually exclusive (fail-closed)")
        if legacy_reason:
            # Gate A1: a legacy DONE/verdict must not masquerade as schema.
            if "acceptance_results" in fields:
                raise HelperError(
                    "legacy payload must not carry acceptance_results "
                    "(fail-closed)")
            check_field("legacy_work_order_reason", legacy_reason)
            fields["legacy_work_order"] = True
            fields["legacy_work_order_reason"] = legacy_reason
            fields["acceptance_ids"] = []
        elif wo_file:
            wo_info = parse_work_order_file(
                Path(wo_file), verified["contract"], expect_role=args.role,
                expect_event_id=args.event_id,
                expect_base_main=getattr(args, "base_main", None))
            if "acceptance_results" not in fields:
                raise HelperError(
                    f"{args.kind} payload requires acceptance_results for "
                    "every bound acceptance id (fail-closed)")
            validate_acceptance_results(
                fields["acceptance_results"], wo_info["acceptance_ids"],
                wo_info["allow_deferred"], kind=args.kind,
                verdict=fields.get("verdict"),
                escalation_ref=fields.get("lead_escalation_ref"))
            fields["work_order_hash"] = wo_info["work_order_hash"]
            fields["work_order_file_sha256"] = wo_info["work_order_file_sha256"]
            fields["work_order_block_sha256"] = wo_info["work_order_block_sha256"]
            fields["acceptance_ids"] = wo_info["acceptance_ids"]
            fields["legacy_work_order"] = False
        else:
            raise HelperError(
                f"{args.kind} payload requires --work-order-file (schema "
                "pilot) or --legacy-work-order-reason (fail-closed)")
    for name in _required_fields(verified["contract"], args.kind):
        check_field(name, fields.get(name))
    if "target_files" in fields:
        validate_target_files(
            fields["target_files"],
            allow_empty=(args.role == "qa" or args.kind == "verdict"))
    state = State(resolve_state_dir(args))
    with state.locked():
        events = state.events()
        existing = event_record(events, args.event_id, args.kind)
        if args.kind == "claim":
            done = event_record(events, args.event_id, "done")
            if done and done["status"] == "committed":
                raise HelperError("claim-after-done forbidden (fail-closed)")
            if not args.token:
                raise HelperError("CLAIM requires a one-time claim token from `start`")
            token_hash = sha256_hex(args.token.encode("utf-8"))
            tokens = state.tokens()
            binding = tokens.get(token_hash)
            if binding is None:
                raise HelperError("unknown claim token (fail-closed)")
            if datetime.fromisoformat(binding["expires_at"]) < now_utc():
                raise HelperError("claim token expired (fail-closed; run start again)")
            entry = verified["registry"]["roles"][args.role]
            expect = {"role": args.role, "event_id": args.event_id,
                      "issue": fields["issue"], "base_main": fields["base_main"],
                      "legacy_work_order": fields.get("legacy_work_order", False),
                      "acceptance_ids": fields.get("acceptance_ids", []),
                      "contract_hash": verified["contract"]["contract_hash"],
                      "prompt_hash": entry["prompt_hash"],
                      "helper_version": HELPER_VERSION}
            if fields.get("legacy_work_order"):
                expect["legacy_work_order_reason"] = \
                    fields.get("legacy_work_order_reason")
            else:
                expect["work_order_hash"] = fields.get("work_order_hash")
                expect["work_order_file_sha256"] = \
                    fields.get("work_order_file_sha256")
                expect["work_order_block_sha256"] = \
                    fields.get("work_order_block_sha256")
            for k, v in expect.items():
                if binding.get(k) != v:
                    raise HelperError(f"claim token binding mismatch on {k} (fail-closed)")
            fields["token_id"] = token_hash[:12]
            body = structured_payload(args.kind, args.role, fields)
            digest = payload_hash(body)
            if binding["used"]:
                # A1 idempotent reissue: same token + same payload while the
                # claim is still pending (comment post failed) is allowed;
                # any other reuse is not.
                if binding.get("pending_payload_hash") == digest and existing \
                        and existing["status"] == "pending" \
                        and existing.get("payload_hash") == digest:
                    return body
                raise HelperError("claim token already used (fail-closed)")
            if existing and not args.allow_repeat:
                if existing["status"] == "committed":
                    raise HelperError("duplicate claim for event_id (fail-closed)")
                if existing.get("payload_hash") == digest:
                    # Same pending claim reissued under a fresh token.
                    binding["used"] = True
                    binding["pending_payload_hash"] = digest
                    state.save_tokens(tokens)
                    return body
                raise HelperError(
                    "a different pending claim exists for event_id; commit it "
                    "after posting or reconcile with GitHub (fail-closed)")
            binding["used"] = True
            binding["pending_payload_hash"] = digest
            state.save_tokens(tokens)
        else:
            body = structured_payload(args.kind, args.role, fields)
            digest = payload_hash(body)
            if existing and not args.allow_repeat:
                if existing["status"] == "pending" and existing.get("payload_hash") == digest:
                    return body  # A1: idempotent reissue after a failed post
                raise HelperError(
                    f"duplicate {args.kind} for event_id "
                    f"({existing['status']}; fail-closed)")
        events.setdefault(args.event_id, {})[args.kind] = {
            "status": "pending",
            "payload_hash": digest,
            "created_at": now_utc().isoformat(),
        }
        state.save_events(events)
    return body


def cmd_commit_event(args) -> dict:
    """Mark a pending payload committed after its comment was posted (A1)."""
    if args.kind not in KINDS:
        raise HelperError(f"unknown kind: {args.kind}")
    if not EVENT_ID_RE.match(args.event_id):
        raise HelperError(f"event_id does not match contract pattern: {args.event_id}")
    state = State(resolve_state_dir(args))
    with state.locked():
        events = state.events()
        existing = event_record(events, args.event_id, args.kind)
        if existing is None:
            raise HelperError(
                f"no pending {args.kind} for event_id to commit (fail-closed)")
        if existing["status"] == "committed":
            return {"event_id": args.event_id, "kind": args.kind,
                    "status": "committed", "already_committed": True}
        record = dict(existing)
        record["status"] = "committed"
        record["committed_at"] = now_utc().isoformat()
        if getattr(args, "comment_id", None):
            record["comment_id"] = args.comment_id
        if getattr(args, "comment_url", None):
            record["comment_url"] = args.comment_url
        events.setdefault(args.event_id, {})[args.kind] = record
        state.save_events(events)
        # Clear the token's pending marker so the token cannot reissue.
        tokens = state.tokens()
        changed = False
        for binding in tokens.values():
            if binding.get("event_id") == args.event_id and \
                    binding.get("pending_payload_hash") == existing.get("payload_hash"):
                binding["pending_payload_hash"] = None
                changed = True
        if changed:
            state.save_tokens(tokens)
    return {"event_id": args.event_id, "kind": args.kind, "status": "committed",
            "payload_hash": existing.get("payload_hash")}


def parse_comment(text: str) -> dict:
    """Parse only the first-line header + structured block (strict, A4).

    Keywords elsewhere in the body are ignored (prompt-injection guard).
    Legacy header-only comments stay valid during transition; once a
    structured block appears, every structural error is fatal: exactly one
    block, no nested/multiple fences, no duplicate JSON keys, block must be
    an object, and header/block kind/role/event_id must agree.
    """
    def invalid(reason):
        return {"valid": False, "reason": reason}

    lines = text.splitlines()
    first = next((ln.strip() for ln in lines if ln.strip()), "")
    header = None
    for role_id, info in ROLES.items():
        for marker in ("CLAIM", "DONE", "BLOCKED", "VERDICT"):
            if first == f"{info['label']} {marker}":
                header = {"role": role_id, "kind": marker.lower()}
    if first == "LATE_PICKUP_REPORT":
        header = {"role": None, "kind": "late_pickup_report"}
    openings = text.count("```" + STRUCTURED_BLOCK)
    if openings > 1:
        return invalid("multiple structured blocks (fail-closed)")
    block = None
    if openings == 1:
        m = re.search(r"```" + STRUCTURED_BLOCK + r"\n(.*?)\n```", text, re.S)
        if not m:
            return invalid("structured block fence is malformed/nested (fail-closed)")
        inner = m.group(1)
        if "```" in inner:
            return invalid("nested fence inside structured block (fail-closed)")
        try:
            block = strict_json_loads(inner)
        except HelperError as e:
            return invalid(str(e))
        except json.JSONDecodeError:
            return invalid("structured block is not valid JSON (fail-closed)")
        if not isinstance(block, dict):
            return invalid("structured block must be a JSON object (fail-closed)")
    if header is None and block is None:
        return invalid("no header or structured block; keywords outside a block are ignored")
    if block is not None:
        if header is None:
            return invalid("structured block without matching first-line header (fail-closed)")
        if block.get("kind") not in KINDS:
            return invalid("structured block kind invalid (fail-closed)")
        if block.get("kind") != header["kind"]:
            return invalid("header/block kind mismatch")
        if block.get("role") not in ROLES:
            return invalid("structured block role invalid (fail-closed)")
        if header["role"] and block.get("role") != header["role"]:
            return invalid("header/block role mismatch")
        if not EVENT_ID_RE.match(str(block.get("event_id", ""))):
            return invalid("structured block event_id invalid")
    return {"valid": True, "header": header, "block": block, "legacy_only": block is None}


def cmd_bell(args) -> dict:
    if args.role not in ROLES or ROLES[args.role]["bell"] is None:
        raise HelperError(f"role has no bell branch: {args.role}")
    if args.event not in ("claim", "done", "blocked", "needs-help", "pr", "verdict"):
        raise HelperError(f"unknown bell event: {args.event}")
    if not EVENT_ID_RE.match(args.event_id):
        raise HelperError("event_id does not match contract pattern")
    bell = ROLES[args.role]["bell"]
    content = (f"role={bell}\nevent={args.event}\nissue={args.issue}\n"
               f"event_id={args.event_id}\nupdated={args.updated}\n")
    return {"branch": f"agent-events-{bell}", "path": "EVENT.txt", "content": content,
            "commit_message": f"agent-event {bell} {args.event} issue-{args.issue}"}


# --- CG/GEM helper slice A (Issue #141): shadow logic only ---
# This section is deterministic and local/shadow: it does not post to
# GitHub, does not treat a GitHub comment as an atomic lock, and does not
# claim production atomicity or pilot readiness. A future coordinator
# cutover needs its own Lead freeze + QA verdict (slice B / PoC3 shadow).
CG_SHADOW_SCHEMA = "elementals-cg-shadow/1"
CG_TIMESTAMP_STAGES = (
    "push_commit_at", "github_delivery_at", "worker_received_at",
    "enqueued_at", "destination_accepted_at", "model_started_at",
    "ack_at", "claim_at", "report_at", "lead_report_received_at",
    "lead_action_at",
)
CG_YIELD_CODES = {
    "ERR_SCOPE_MISMATCH", "ERR_SUPERSEDED", "ERR_DEPENDENCY_MISSING",
    "ERR_STALE_POINTER", "ERR_WRONG_ROLE", "ERR_CONTEXT_INVALID",
}
_SECRET_KEY_RE = re.compile(
    r"(secret|password|passwd|authorization|signature|api[_-]?key|"
    r"access[_-]?token|bearer)", re.IGNORECASE)
_SECRET_VALUE_RE = re.compile(
    r"(bearer\s+\S+|gh[pousr]_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9]{20,}|"
    r"x-hub-signature|-----BEGIN [A-Z ]*PRIVATE KEY-----)", re.IGNORECASE)
_CORE_PATH_PREFIXES = ("tools/agent_helper/", "tools/agent_watchdog/",
                       "tools/self_checking/", "docs/agents/",
                       ".github/workflows/")


def _canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def _cg_hash(label, value) -> str:
    return "sha256:" + sha256_hex(
        (label + "\n" + _canonical_json(value)).encode("utf-8"))


def _require_nonempty_str(name, value):
    if not isinstance(value, str) or not value.strip():
        raise HelperError(f"{name} must be a non-empty string (fail-closed)")
    if any(ord(c) < 32 for c in value):
        raise HelperError(f"{name} contains control characters (fail-closed)")
    return value


def _parse_iso_utc(name, value):
    """Parse an ISO timestamp; naive values are rejected, never guessed."""
    if value in (None, "unknown", "not_observable"):
        return None
    if not isinstance(value, str):
        raise HelperError(f"{name} must be ISO-8601 or unknown/not_observable")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HelperError(f"{name} is not valid ISO-8601: {value}")
    if parsed.tzinfo is None:
        raise HelperError(f"{name} must carry a timezone (fail-closed)")
    return parsed.astimezone(timezone.utc)


def _iso_utc(value):
    if value is None:
        return "unknown"
    if isinstance(value, str):
        parsed = _parse_iso_utc("timestamp", value)
        return parsed.isoformat().replace("+00:00", "Z") if parsed else value
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def cg_delivery_key(source, delivery_id, after_sha=None):
    """CG-2: one key per transport delivery; never the role token."""
    _require_nonempty_str("source", source)
    _require_nonempty_str("delivery_id", str(delivery_id))
    return _cg_hash("delivery", {"source": source,
                                  "delivery_id": str(delivery_id),
                                  "after_sha": after_sha or "unknown"})


def cg_assignment_key(issue, event_id, assignment_id):
    """CG-2: stable across redeliveries/token replays of one assignment."""
    if not isinstance(issue, int) or issue <= 0:
        raise HelperError("issue must be a positive integer")
    _require_nonempty_str("event_id", event_id)
    _require_nonempty_str("assignment_id", assignment_id)
    return _cg_hash("assignment", {"issue": issue, "event_id": event_id,
                                    "assignment_id": assignment_id})


def cg_claim_key(assignment_key, lease_generation):
    """CG-2/CG-5: claim identity = assignment + lease generation/fence."""
    _require_nonempty_str("assignment_key", assignment_key)
    if not isinstance(lease_generation, int) or lease_generation < 1:
        raise HelperError("lease_generation must be an integer >= 1")
    return _cg_hash("claim", {"assignment_key": assignment_key,
                               "lease_generation": lease_generation})


def cg_scan_no_secrets(value, path="$"):
    """CG-3: suppression/artifact logs must never carry secrets/signatures."""
    if isinstance(value, dict):
        for key, item in value.items():
            if _SECRET_KEY_RE.search(str(key)):
                raise HelperError(f"secret-like key in log at {path}.{key}")
            cg_scan_no_secrets(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for i, item in enumerate(value):
            cg_scan_no_secrets(item, f"{path}[{i}]")
    elif isinstance(value, str) and _SECRET_VALUE_RE.search(value):
        raise HelperError(f"secret-like value in log at {path}")
    return True


def cg_timestamp_chain(observed=None):
    """CG-3: every stage present; unobserved stays unknown, never inferred."""
    observed = observed or {}
    unknown_stages = set(observed) - set(CG_TIMESTAMP_STAGES)
    if unknown_stages:
        raise HelperError(f"unknown timestamp stage(s): {sorted(unknown_stages)}")
    chain = {}
    for stage in CG_TIMESTAMP_STAGES:
        value = observed.get(stage, "unknown")
        chain[stage] = _iso_utc(value) if value not in (
            None, "unknown", "not_observable") else (value or "unknown")
    return chain


def cg_suppression_log(*, correlation_id, assignment_key, claim_key=None,
                       filter_pass, dedupe_key, dedupe_result,
                       suppression_reason=None, timestamps=None):
    if dedupe_result not in ("new", "duplicate", "suppressed", "rejected"):
        raise HelperError(f"invalid dedupe_result: {dedupe_result}")
    if not filter_pass and not suppression_reason:
        raise HelperError("suppressed event requires suppression_reason")
    entry = {
        "schema": CG_SHADOW_SCHEMA,
        "correlation_id": _require_nonempty_str("correlation_id", correlation_id),
        "assignment_key": assignment_key,
        "claim_key": claim_key,
        "filter_pass": bool(filter_pass),
        "dedupe_key": _require_nonempty_str("dedupe_key", dedupe_key),
        "dedupe_result": dedupe_result,
        "suppression_reason": suppression_reason,
        "timestamps_utc": cg_timestamp_chain(timestamps),
        "verdict": "pass" if filter_pass else "suppressed",
        "reason": suppression_reason or "filter_pass",
    }
    cg_scan_no_secrets(entry)
    return entry


def cg_pointer_hash(pointer):
    body = {k: v for k, v in pointer.items() if k != "pointer_hash"}
    return _cg_hash("pointer", body)


def cg_make_pointer(*, correlation_id, assignment_key, assignment_id,
                    generation, role, work_order_comment_id, target_files,
                    ttl_deadline, work_order_rev,
                    latest_instruction_comment_id, state="open",
                    role_token_label=None):
    pointer = {
        "schema": CG_SHADOW_SCHEMA,
        "correlation_id": correlation_id,
        "assignment_key": assignment_key,
        "assignment_id": assignment_id,
        "generation": generation,
        "role": role,
        "work_order_comment_id": work_order_comment_id,
        "target_files": list(target_files),
        "ttl_deadline": ttl_deadline,
        "work_order_rev": work_order_rev,
        "latest_instruction_comment_id": latest_instruction_comment_id,
        "state": state,
        # Label only (e.g. t=15141): routing hint, never a dedupe key.
        "role_token_label": role_token_label,
    }
    pointer["pointer_hash"] = cg_pointer_hash(pointer)
    return pointer


def cg_validate_pointer(pointer, *, expect_role, expect_generation=None,
                        expect_assignment_key=None, now=None):
    """CG-4/GEM-3: reject before CLAIM; no deep-context read happens here."""
    if not isinstance(pointer, dict):
        raise HelperError("pointer must be an object")
    if pointer.get("schema") != CG_SHADOW_SCHEMA:
        raise HelperError("pointer schema mismatch (reject before CLAIM)")
    for field in ("correlation_id", "assignment_key", "assignment_id", "role"):
        _require_nonempty_str(field, pointer.get(field))
    if pointer["role"] not in ROLES:
        raise HelperError(f"unknown pointer role: {pointer['role']}")
    if pointer["role"] != expect_role:
        raise HelperError("pointer role mismatch (reject before CLAIM)")
    generation = pointer.get("generation")
    if not isinstance(generation, int) or generation < 1:
        raise HelperError("pointer generation must be an integer >= 1")
    if expect_generation is not None and generation != expect_generation:
        raise HelperError("pointer generation mismatch (reject before CLAIM)")
    if (expect_assignment_key is not None
            and pointer["assignment_key"] != expect_assignment_key):
        raise HelperError("pointer assignment mismatch (reject before CLAIM)")
    if pointer.get("state") != "open":
        raise HelperError("pointer assignment is not open (reject before CLAIM)")
    if not isinstance(pointer.get("work_order_comment_id"), int):
        raise HelperError("work_order_comment_id must be an integer")
    if not isinstance(pointer.get("latest_instruction_comment_id"), int):
        raise HelperError("latest_instruction_comment_id must be an integer")
    if not isinstance(pointer.get("work_order_rev"), int) \
            or pointer["work_order_rev"] < 1:
        raise HelperError("work_order_rev must be an integer >= 1")
    validate_target_files(pointer.get("target_files"),
                          allow_empty=(expect_role == "qa"))
    ttl = _parse_iso_utc("ttl_deadline", pointer.get("ttl_deadline"))
    if ttl is None:
        raise HelperError("ttl_deadline must be a concrete timestamp")
    if now is not None and ttl <= _parse_iso_utc("now", now):
        raise HelperError("pointer TTL already expired (reject before CLAIM)")
    if pointer.get("pointer_hash") != cg_pointer_hash(pointer):
        raise HelperError("pointer hash mismatch (reject before CLAIM)")
    cg_scan_no_secrets(pointer)
    return pointer


def cg_artifact(*, acceptance_ids, correlation_id, assignment_key,
                claim_key=None, verdict, reason, timestamps=None, **extra):
    artifact = {
        "schema": CG_SHADOW_SCHEMA,
        "acceptance_ids": list(acceptance_ids),
        "correlation_id": correlation_id,
        "assignment_key": assignment_key,
        "claim_key": claim_key,
        "timestamps_utc": cg_timestamp_chain(timestamps),
        "verdict": verdict,
        "reason": reason,
        "shadow_only": True,
        "production_atomicity_claimed": False,
    }
    artifact.update(extra)
    cg_scan_no_secrets(artifact)
    return artifact


class ShadowCoordinator:
    """CG-5 shadow lease/fence logic (single-process model for tests).

    Models the coordinator contract so QA can verify semantics before any
    cutover. It is not a distributed lock and GitHub comments are not
    treated as one.
    """

    def __init__(self):
        self.deliveries = {}
        self.assignments = {}
        self.dual_claim_rejection_count = 0
        self.stale_write_rejection_count = 0
        self.unclaim_count = 0
        self.event_order = []

    def ingest_delivery(self, *, delivery_key, assignment_key,
                        correlation_id, timestamps=None):
        duplicate = delivery_key in self.deliveries
        if not duplicate:
            self.deliveries[delivery_key] = assignment_key
            self.assignments.setdefault(assignment_key, {
                "state": "open", "generation": 0, "lease": None,
                "work_order_rev": None, "scope_hash": None,
                "latest_instruction_comment_id": None})
        return cg_suppression_log(
            correlation_id=correlation_id, assignment_key=assignment_key,
            filter_pass=not duplicate, dedupe_key=delivery_key,
            dedupe_result="duplicate" if duplicate else "new",
            suppression_reason="duplicate_delivery" if duplicate else None,
            timestamps=timestamps)

    def _assignment(self, assignment_key):
        return self.assignments.setdefault(assignment_key, {
            "state": "open", "generation": 0, "lease": None,
            "work_order_rev": None, "scope_hash": None,
            "latest_instruction_comment_id": None})

    def claim(self, pointer, *, worker_id, now, lease_seconds=120,
              grace_seconds=60, t_recv_signal=None):
        """CG-4/CG-5/GEM-1: validate pointer, claim, then ACK (in order)."""
        _require_nonempty_str("worker_id", worker_id)
        now_dt = _parse_iso_utc("now", now)
        cg_validate_pointer(pointer, expect_role=pointer.get("role"), now=now)
        rec = self._assignment(pointer["assignment_key"])
        # GEM-3: a known newer rev makes an old pointer stale pre-claim.
        if rec["work_order_rev"] is not None \
                and pointer["work_order_rev"] < rec["work_order_rev"]:
            raise HelperError("stale work_order_rev pointer (reject/yield)")
        lease = rec["lease"]
        if lease and lease["state"] == "active":
            expires = _parse_iso_utc("lease_until", lease["lease_until"])
            if now_dt <= expires + timedelta(seconds=grace_seconds):
                self.dual_claim_rejection_count += 1
                return cg_artifact(
                    acceptance_ids=["CG-4", "CG-5", "GEM-1"],
                    correlation_id=pointer["correlation_id"],
                    assignment_key=pointer["assignment_key"],
                    claim_key=lease["claim_key"], verdict="rejected",
                    reason="dual_claim_active_lease",
                    timestamps={"claim_at": now},
                    dual_claim_rejection_count=self.dual_claim_rejection_count,
                    event_order=list(self.event_order))
        generation = rec["generation"] + 1
        claim_key = cg_claim_key(pointer["assignment_key"], generation)
        fence = generation
        rec.update({"state": "claimed", "generation": generation,
                    "work_order_rev": pointer["work_order_rev"],
                    "latest_instruction_comment_id":
                        pointer["latest_instruction_comment_id"],
                    "lease": {
                        "state": "active", "worker_id": worker_id,
                        "claim_key": claim_key, "fence": fence,
                        "lease_until": _iso_utc(
                            now_dt + timedelta(seconds=lease_seconds)),
                        "role": pointer["role"]}})
        # ACK-first ordering evidence: pointer -> claim -> ack, all before
        # any deep-context load (context_ready stays unknown until marked).
        self.event_order.extend(["pointer", "claim", "ack"])
        return cg_artifact(
            acceptance_ids=["CG-2", "CG-3", "CG-4", "CG-5", "GEM-1", "GEM-3"],
            correlation_id=pointer["correlation_id"],
            assignment_key=pointer["assignment_key"], claim_key=claim_key,
            verdict="pass", reason="shadow_claim_ack",
            timestamps={"ack_at": now, "claim_at": now},
            fence=fence, lease_generation=generation,
            lease_until=rec["lease"]["lease_until"],
            work_order_rev=pointer["work_order_rev"],
            latest_instruction_comment_id=pointer["latest_instruction_comment_id"],
            event_order=list(self.event_order),
            dual_claim_rejection_count=self.dual_claim_rejection_count,
            deterministic={"llm_inference_used": False,
                           "t_recv_signal": _iso_utc(t_recv_signal)
                           if t_recv_signal else "not_observable",
                           "t_recv_signal_reason": None if t_recv_signal
                           else "caller_did_not_observe_signal",
                           "t_script_claim_post": _iso_utc(now),
                           "t_llm_start": "not_observable",
                           "t_first_code_action": "not_observable",
                           # Lead decision 7940357908: enforcement must not
                           # slow progress -- pointer-only, zero network.
                           "network_requests": 0,
                           "context_scan": "pointer_only",
                           "token_usage": "not_observable",
                           "decision_id":
                               "machine-enforcement-no-slowdown-20261222-1352"})

    def authorize_write(self, *, assignment_key, claim_key, fence, now,
                        correlation_id="write-check"):
        rec = self._assignment(assignment_key)
        lease = rec["lease"]
        ok = bool(lease and lease["state"] == "active"
                  and lease["claim_key"] == claim_key
                  and lease["fence"] == fence
                  and _parse_iso_utc("now", now)
                  <= _parse_iso_utc("lease_until", lease["lease_until"]))
        if not ok:
            self.stale_write_rejection_count += 1
        return cg_artifact(
            acceptance_ids=["CG-5", "GEM-2"], correlation_id=correlation_id,
            assignment_key=assignment_key, claim_key=claim_key,
            verdict="pass" if ok else "rejected",
            reason="active_fence" if ok else "stale_or_inactive_fence",
            timestamps={"report_at": now}, fence=fence,
            stale_write_rejection_count=self.stale_write_rejection_count)

    def yield_claim(self, *, assignment_key, claim_key, fence, error_code,
                    now, correlation_id="yield"):
        """GEM-2: coded YIELD/UNCLAIM releases the lease for reclaim."""
        if error_code not in CG_YIELD_CODES:
            raise HelperError(f"unknown yield error_code: {error_code}")
        rec = self._assignment(assignment_key)
        lease = rec["lease"]
        if not lease or lease["state"] != "active" \
                or lease["claim_key"] != claim_key or lease["fence"] != fence:
            raise HelperError("yield by stale/inactive fence (rejected)")
        lease["state"] = "yielded"
        rec["state"] = "open"
        self.unclaim_count += 1
        self.event_order.append("yield")
        return cg_artifact(
            acceptance_ids=["GEM-2"], correlation_id=correlation_id,
            assignment_key=assignment_key, claim_key=claim_key,
            verdict="pass", reason=error_code, timestamps={"report_at": now},
            error_code=error_code, lease_released=True,
            unclaim_count=self.unclaim_count,
            dual_claim_rejection_count=self.dual_claim_rejection_count)

    def update_work_order(self, *, assignment_key, work_order_rev,
                          latest_instruction_comment_id, scope_hash,
                          correlation_id="work-order-rev"):
        """GEM-3: rev is monotonic; scope change without rev bump is caught."""
        rec = self._assignment(assignment_key)
        _require_nonempty_str("scope_hash", scope_hash)
        if rec["work_order_rev"] is not None:
            if work_order_rev < rec["work_order_rev"]:
                raise HelperError("work_order_rev went backwards (rejected)")
            if work_order_rev == rec["work_order_rev"] \
                    and rec["scope_hash"] not in (None, scope_hash):
                raise HelperError(
                    "scope changed without work_order_rev bump "
                    "(hash/rev mismatch)")
            if latest_instruction_comment_id \
                    < (rec["latest_instruction_comment_id"] or 0):
                raise HelperError("latest_instruction_comment_id went backwards")
        rec.update({"work_order_rev": work_order_rev, "scope_hash": scope_hash,
                    "latest_instruction_comment_id":
                        latest_instruction_comment_id})
        return cg_artifact(
            acceptance_ids=["GEM-3"], correlation_id=correlation_id,
            assignment_key=assignment_key, verdict="pass",
            reason="work_order_rev_recorded", work_order_rev=work_order_rev,
            latest_instruction_comment_id=latest_instruction_comment_id,
            scope_hash=scope_hash)


def cg_state_key(contract_hash, prompt_registry_hash, base_repo_sha,
                 work_order_rev_hash):
    """GEM-5 quad-hash StateKey."""
    for name, value in (("contract_hash", contract_hash),
                        ("prompt_registry_hash", prompt_registry_hash),
                        ("base_repo_sha", base_repo_sha),
                        ("work_order_rev_hash", work_order_rev_hash)):
        _require_nonempty_str(name, value)
    return _cg_hash("state-key", {
        "contract_hash": contract_hash,
        "prompt_registry_hash": prompt_registry_hash,
        "base_repo_sha": base_repo_sha,
        "work_order_rev_hash": work_order_rev_hash})


def cg_evaluate_cache(cached, current, *, drift_commits, target_files,
                      check_ok=True, correlation_id="cache-check"):
    """GEM-5 thresholds exactly as QA froze them.

    contract/prompt/work-order hash change -> invalidate; base drift
    touching target_files/core -> reload; independent content drift
    <=2 commits -> hit, >=3 or failed check -> full reload.
    """
    for label, bundle in (("cached", cached), ("current", current)):
        for field in ("contract_hash", "prompt_registry_hash",
                      "base_repo_sha", "work_order_rev_hash"):
            _require_nonempty_str(f"{label}.{field}", bundle.get(field))
    if not isinstance(drift_commits, list):
        raise HelperError("drift_commits must be a list of path lists")
    thresholds = {"independent_drift_max_commits": 2,
                  "full_reload_at_commits": 3}
    reason = None
    if cached["contract_hash"] != current["contract_hash"]:
        reason = "contract_hash_changed"
    elif cached["prompt_registry_hash"] != current["prompt_registry_hash"]:
        reason = "prompt_registry_hash_changed"
    elif cached["work_order_rev_hash"] != current["work_order_rev_hash"]:
        reason = "work_order_rev_hash_changed"
    elif not check_ok:
        reason = "status_check_failed"
    else:
        touched = [p for commit in drift_commits for p in commit]
        if any(p in target_files or p.startswith(_CORE_PATH_PREFIXES)
               for p in touched):
            reason = "base_drift_touches_target_or_core"
        elif len(drift_commits) >= 3:
            reason = "independent_drift_at_least_3_commits"
    hit = reason is None
    return cg_artifact(
        acceptance_ids=["GEM-5"], correlation_id=correlation_id,
        assignment_key=current.get("assignment_key", "not_applicable"),
        verdict="pass" if hit else "invalidate",
        reason=reason or "cache_hit_within_thresholds",
        cache_hit=hit, drift_commit_count=len(drift_commits),
        thresholds=thresholds,
        cached_state_key=cg_state_key(cached["contract_hash"],
                                      cached["prompt_registry_hash"],
                                      cached["base_repo_sha"],
                                      cached["work_order_rev_hash"]),
        current_state_key=cg_state_key(current["contract_hash"],
                                       current["prompt_registry_hash"],
                                       current["base_repo_sha"],
                                       current["work_order_rev_hash"]))


def cmd_cg_shadow(args) -> dict:
    """Deterministic slice-A evaluation from a JSON file (no LLM, no I/O
    beyond reading the input file). Operations: claim, cache."""
    payload = load_json(Path(args.input_file))
    operation = payload.get("operation")
    if operation == "claim":
        pointer = payload["pointer"]
        cg_validate_pointer(pointer, expect_role=args.role,
                            expect_generation=payload.get("expect_generation"),
                            now=payload["now"])
        coord = ShadowCoordinator()
        delivery = coord.ingest_delivery(
            delivery_key=payload["delivery_key"],
            assignment_key=pointer["assignment_key"],
            correlation_id=pointer["correlation_id"],
            timestamps=payload.get("timestamps"))
        result = coord.claim(pointer, worker_id=args.worker_id,
                             now=payload["now"],
                             t_recv_signal=payload.get("t_recv_signal"))
        result["suppression_log"] = delivery
        return result
    if operation == "cache":
        return cg_evaluate_cache(payload["cached"], payload["current"],
                                 drift_commits=payload["drift_commits"],
                                 target_files=payload["target_files"],
                                 check_ok=payload.get("check_ok", True))
    raise HelperError(f"unknown cg-shadow operation: {operation}")


def _add_pin_args(parser):
    parser.add_argument("--expect-contract-hash")
    parser.add_argument("--expect-helper-version")
    parser.add_argument("--expect-registry-version")
    parser.add_argument("--expect-prompt-version")
    parser.add_argument("--expect-prompt-hash")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=".")
    ap.add_argument("--state-dir", default=None,
                    help="default: $ELEMENTALS_AGENT_STATE_DIR or ~/.elementals_agent_state")
    ap.add_argument("--allow-state-in-repo", action="store_true",
                    help="explicit test-only opt-in for state inside the checkout")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("verify")
    _add_pin_args(p)
    p = sub.add_parser("start")
    p.add_argument("--role", required=True)
    p.add_argument("--event-id", required=True)
    p.add_argument("--issue", type=int, required=True)
    p.add_argument("--base-main", required=True, help="full 40-char SHA of base main")
    p.add_argument("--work-order-file",
                   help="schema work order (mandatory by default, gate A1)")
    p.add_argument("--legacy-work-order-reason",
                   help="explicit legacy exception; visibly flagged")
    p.add_argument("--ttl-hours", type=float, default=2.0)
    _add_pin_args(p)
    p = sub.add_parser("payload")
    p.add_argument("--kind", required=True, choices=list(KINDS))
    p.add_argument("--role", required=True)
    p.add_argument("--event-id", required=True)
    p.add_argument("--fields-json", default="{}")
    p.add_argument("--token")
    p.add_argument("--issue", type=int)
    p.add_argument("--base-main")
    p.add_argument("--work-order-file")
    p.add_argument("--work-order-hash")
    p.add_argument("--legacy-work-order-reason")
    p.add_argument("--allow-repeat", action="store_true")
    _add_pin_args(p)
    p = sub.add_parser("commit-event")
    p.add_argument("--kind", required=True, choices=list(KINDS))
    p.add_argument("--event-id", required=True)
    p.add_argument("--comment-id", type=int)
    p.add_argument("--comment-url")
    p = sub.add_parser("check-comment")
    p.add_argument("--file", required=True)
    p = sub.add_parser("bell-payload")
    p.add_argument("--role", required=True)
    p.add_argument("--event", required=True)
    p.add_argument("--issue", type=int, required=True)
    p.add_argument("--event-id", required=True)
    p.add_argument("--updated", required=True)
    p = sub.add_parser("cg-shadow")
    p.add_argument("--input-file", required=True)
    p.add_argument("--role", default="dev_platform")
    p.add_argument("--worker-id", default="shadow-worker")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "verify":
            v = verify(Path(args.root), expected_pins(args))
            print(json.dumps({"ok": True, "helper_version": HELPER_VERSION,
                              "contract_version": v["contract"]["contract_version"],
                              "registry_version": v["registry"].get("registry_version"),
                              "roles": sorted(v["registry"]["roles"])}, ensure_ascii=False))
        elif args.cmd == "start":
            print(json.dumps(cmd_start(args), ensure_ascii=False, indent=1))
        elif args.cmd == "payload":
            print(cmd_payload(args), end="")
        elif args.cmd == "commit-event":
            print(json.dumps(cmd_commit_event(args), ensure_ascii=False))
        elif args.cmd == "check-comment":
            result = parse_comment(Path(args.file).read_text(encoding="utf-8"))
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["valid"] else 1
        elif args.cmd == "cg-shadow":
            print(json.dumps(cmd_cg_shadow(args), ensure_ascii=False, indent=1))
        elif args.cmd == "bell-payload":
            print(json.dumps(cmd_bell(args), ensure_ascii=False, indent=1))
    except HelperError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
