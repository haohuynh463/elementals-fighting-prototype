#!/usr/bin/env python3
"""Fail-closed validator for the deployed-sync coverage manifest (Issue #141).

The canonical deployed-sync manifest (PR #242) only covers agent_bell and
lead_automation so far; watchdog/coordinator/stale/lifecycle/trace/
infra_progress were still ``not_covered``. This validator is the gate that
must pass before anyone claims full deployed coverage: every required tool
must be present exactly once, marked ``covered``, with a canonical path, a
deployed path, a well-formed sha256, and a ``main_sha`` matching the main
commit supplied by the caller. Anything missing, extra, duplicated,
malformed, stale, or corrupt fails closed with a machine-readable JSON
report and a non-zero exit code.

Manifest shape (JSON)::

    {
      "schema_version": 1,
      "main_sha": "<40 hex chars>",
      "tools": [
        {
          "name": "agent_bell",
          "canonical_path": "tools/agent_bell/agent_bell.py",
          "deployed_path": "~/workspace/agent-bell-helper/agent_bell.py",
          "sha256": "<64 hex chars>",
          "status": "covered"
        }
      ]
    }

Usage::

    python3 validate_deployed_coverage.py --manifest MANIFEST.json \
        --main-sha <40hex> [--expected EXPECTED.json] \
        [--check-deployed-files]

``--expected`` is a JSON object mapping tool name -> expected sha256; a
manifest checksum that differs from the expected value fails
(``checksum_mismatch``). ``--check-deployed-files`` additionally hashes each
``deployed_path`` (``~`` expanded) on this machine and fails on a missing
file or a hash mismatch; it is off by default because deployed paths are
per-machine. Canonical paths are locked to their exact tool (directory
segment or file stem, ``tools/.../<file>.py``, no control/format chars),
and with ``--check-deployed-files`` two tools resolving to the same real
file -- via ``./``/``../`` aliases, symlinks or hardlinks (same
``(st_dev, st_ino)``) -- fail as ``duplicate_deployed_file``.

Exit codes: 0 = valid, 1 = validation errors, 2 = unreadable/corrupt input
or bad CLI values. The JSON report is always printed to stdout.
"""

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path

REQUIRED_TOOLS = (
    "agent_bell",
    "lead_automation",
    "watchdog",
    "coordinator",
    "stale",
    "lifecycle",
    "trace",
    "infra_progress",
)

TOP_LEVEL_KEYS = {"schema_version", "main_sha", "tools"}
TOOL_KEYS = {"name", "canonical_path", "deployed_path", "sha256", "status"}

SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
MAIN_SHA_RE = re.compile(r"[0-9a-f]{40}\Z")
# Canonical path segments are plain repo-relative names only. This alone
# rejects percent-encoding, whitespace, DEL and zero-width/format chars;
# _check_canonical_path also checks Unicode categories explicitly so the
# F3 contract does not depend on this charset alone.
SEGMENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
STEM_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")


def _is_bool(value):
    return isinstance(value, bool)


def _reject_constant(name):
    raise ValueError(f"non-finite JSON constant: {name}")


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def load_json_strict(path):
    """Load JSON rejecting duplicate keys and NaN/Infinity constants."""
    text = Path(path).read_text(encoding="utf-8")
    if text.count("[") + text.count("{") > 200:
        raise ValueError("json_too_deep")
    return json.loads(
        text,
        object_pairs_hook=_no_duplicate_keys,
        parse_constant=_reject_constant,
    )


def _check_canonical_path(value, errors, tool_name):
    """Fail closed unless the canonical path is locked to this exact tool.

    F1a: a substring match is not coverage. The path must be a
    repo-relative ``tools/.../<file>.py`` path with at least three
    segments, and either a directory segment exactly equal to the tool
    name or a file stem exactly equal to the tool name (so
    ``xwatchdogx/tool.py``, ``fake/watchdog.txt`` and the bare name
    ``agent_bell`` all fail). A segment/stem exactly naming a different
    required tool also fails, even if this tool's stem is present.
    F3: every control/format character fails, not only ``ord(c) < 32``
    or whitespace -- DEL (U+007F), zero-width space (U+200B), joiners,
    BOM and bidi controls are Unicode categories Cc/Cf, and line/
    paragraph separators are Zl/Zp.
    """
    if not isinstance(value, str) or not value.strip():
        errors.append(f"invalid_canonical_path:{tool_name}")
        return
    parts = value.split("/")
    basename = parts[-1] if parts else ""
    stem = basename[:-3] if basename.endswith(".py") else ""
    other_tools = set(REQUIRED_TOOLS) - {tool_name}
    if (
        any(
            ord(c) < 32
            or ord(c) == 0x7F
            or c.isspace()
            or unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp")
            for c in value
        )
        or value.startswith("~")
        or "%" in value
        or value.startswith("/")
        or "\\" in value
        or ":" in parts[0]
        or len(parts) < 3
        or parts[0] != "tools"
        or any(part in ("", ".", "..") for part in parts)
        or any(not SEGMENT_RE.fullmatch(part) for part in parts)
        or any(part.endswith(".") or ".." in part for part in parts)
        or not basename.endswith(".py")
        or not STEM_RE.fullmatch(stem)
        or (tool_name not in parts[:-1] and stem != tool_name)
        or any(part in other_tools for part in parts[:-1])
        or stem in other_tools
    ):
        errors.append(f"invalid_canonical_path:{tool_name}")


def validate_manifest(manifest, main_sha, expected=None, check_deployed=False):
    """Return a list of machine-readable error strings (empty == valid)."""
    errors = []

    if not isinstance(manifest, dict):
        return ["manifest_not_object"]

    for key in sorted(set(manifest) - TOP_LEVEL_KEYS):
        errors.append(f"unknown_top_level_key:{key}")
    for key in sorted(TOP_LEVEL_KEYS - set(manifest)):
        errors.append(f"missing_top_level_key:{key}")

    schema_version = manifest.get("schema_version")
    if _is_bool(schema_version) or not isinstance(schema_version, int):
        if "schema_version" in manifest:
            errors.append("invalid_schema_version")
    elif schema_version != 1:
        errors.append(f"unsupported_schema_version:{schema_version}")

    manifest_main = manifest.get("main_sha")
    if "main_sha" in manifest:
        if not isinstance(manifest_main, str) or not MAIN_SHA_RE.fullmatch(
            manifest_main.lower()
        ):
            errors.append("invalid_main_sha")
        elif manifest_main.lower() != main_sha.lower():
            errors.append("main_stale")

    tools = manifest.get("tools")
    if "tools" in manifest and not isinstance(tools, list):
        errors.append("tools_not_list")
        tools = None

    seen = {}
    # F1b: resolved deployed-file identity -> first tool claiming it.
    # String inequality is not distinctness: ./, ../, symlink and
    # hardlink aliases of one real file must not read as eight tools.
    deployed_identities = {}
    if isinstance(tools, list):
        for index, entry in enumerate(tools):
            if not isinstance(entry, dict):
                errors.append(f"tool_entry_not_object:{index}")
                continue
            name = entry.get("name")
            label = name if isinstance(name, str) and name else f"index{index}"
            for key in sorted(set(entry) - TOOL_KEYS):
                errors.append(f"unknown_tool_key:{label}:{key}")
            for key in sorted(TOOL_KEYS - set(entry)):
                errors.append(f"missing_tool_key:{label}:{key}")

            if not isinstance(name, str) or not name:
                errors.append(f"invalid_tool_name:{label}")
                continue
            if name in seen:
                errors.append(f"duplicate_tool:{name}")
                continue
            seen[name] = entry
            if name not in REQUIRED_TOOLS:
                errors.append(f"unknown_tool:{name}")
                continue

            if "canonical_path" in entry:
                _check_canonical_path(entry["canonical_path"], errors, name)

            deployed = entry.get("deployed_path")
            if "deployed_path" in entry and (
                not isinstance(deployed, str) or not deployed.strip()
            ):
                errors.append(f"invalid_deployed_path:{name}")

            sha = entry.get("sha256")
            if "sha256" in entry:
                if _is_bool(sha) or not isinstance(sha, str) or not SHA256_RE.fullmatch(
                    sha.lower()
                ):
                    errors.append(f"invalid_sha256:{name}")
                elif isinstance(expected,dict) and name in expected:
                    if sha.lower() != str(expected[name]).lower():
                        errors.append(f"checksum_mismatch:{name}")

            status = entry.get("status")
            if "status" in entry and status != "covered":
                errors.append(f"not_covered:{name}:{status}")

            if check_deployed and isinstance(deployed, str) and deployed.strip():
                path = Path(deployed).expanduser()
                if not path.is_file():
                    errors.append(f"deployed_file_missing:{name}")
                else:
                    try:
                        resolved = str(path.resolve())
                        stat = path.stat()
                        identity = (stat.st_dev, stat.st_ino)
                    except OSError:
                        errors.append(f"deployed_file_missing:{name}")
                    else:
                        for key in (("resolved", resolved), ("inode", identity)):
                            first = deployed_identities.get(key)
                            if first is not None and first != name:
                                errors.append(
                                    f"duplicate_deployed_file:{name}:{first}"
                                )
                                break
                        else:
                            deployed_identities[("resolved", resolved)] = name
                            deployed_identities[("inode", identity)] = name
                    if isinstance(sha, str) and SHA256_RE.fullmatch(sha.lower()):
                        digest = hashlib.sha256(path.read_bytes()).hexdigest()
                        if digest != sha.lower():
                            errors.append(f"deployed_checksum_mismatch:{name}")

    for field in ("canonical_path", "deployed_path"):
        vals = [e.get(field) for e in seen.values() if isinstance(e.get(field), str)]
        if len(vals) != len(set(vals)):
            errors.append(f"duplicate_{field}")
    for name in REQUIRED_TOOLS:
        if name not in seen:
            errors.append(f"missing_tool:{name}")

    if expected is not None:
        if not isinstance(expected, dict):
            errors.append("expected_not_object")
        else:
            for name in sorted(set(expected) - set(REQUIRED_TOOLS)):
                errors.append(f"unknown_expected_tool:{name}")
            for name, value in expected.items():
                if not isinstance(value, str) or not SHA256_RE.fullmatch(value.lower()):
                    errors.append(f"invalid_expected_sha256:{name}")

    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", required=True, help="manifest JSON path")
    parser.add_argument(
        "--main-sha", required=True, help="current main commit (40 hex chars)"
    )
    parser.add_argument(
        "--expected",
        help="optional JSON object mapping tool name -> expected sha256",
    )
    parser.add_argument(
        "--check-deployed-files",
        action="store_true",
        help="also hash each deployed_path on this machine",
    )
    args = parser.parse_args(argv)

    if not MAIN_SHA_RE.fullmatch(args.main_sha.lower()):
        print(json.dumps({"ok": False, "errors": ["invalid_main_sha_argument"]}))
        return 2

    try:
        manifest = load_json_strict(args.manifest)
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        print(
            json.dumps(
                {"ok": False, "errors": [f"manifest_unreadable:{type(exc).__name__}"]}
            )
        )
        return 2

    expected = None
    if args.expected:
        try:
            expected = load_json_strict(args.expected)
        except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "errors": [f"expected_unreadable:{type(exc).__name__}"],
                    }
                )
            )
            return 2

    if args.expected and not isinstance(expected, dict):
        print(json.dumps({"ok": False, "errors": ["expected_not_object"]}))
        return 2
    errors = validate_manifest(
        manifest,
        args.main_sha,
        expected=expected,
        check_deployed=args.check_deployed_files,
    )
    report = {
        "ok": not errors,
        "errors": errors,
        "required_tools": list(REQUIRED_TOOLS),
        "main_sha": args.main_sha.lower(),
    }
    print(json.dumps(report, sort_keys=True))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
