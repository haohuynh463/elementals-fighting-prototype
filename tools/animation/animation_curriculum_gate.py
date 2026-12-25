#!/usr/bin/env python3
"""Animation curriculum gate validator (Issue #141).

Refuses the pilot (exit != 0) unless the evidence manifest proves:
curriculum doc merged to main (main_sha), doc version/checksum match the
registry, per-chapter read receipts from git-main, per-chapter exercise and
test artifacts with sha256, per-chapter QA PASS verdicts on the same
exact-head as the QA overall PASS, and every relearning incident unlocked
by a QA PASS. Self-declared learning never counts.

Usage:
    python3 tools/animation/animation_curriculum_gate.py \
        --registry docs/animation/animation-curriculum-gate.json \
        --manifest assets/red_metal/pilot_pixel_idle/curriculum/gate-manifest.json \
        [--doc docs/animation/animation-curriculum.md] \
        [--exact-head <head of the PR carrying the manifest>]

Exit 0 = gate open. Exit 2 = gate locked (errors printed as JSON).
"""

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
GIT_SHA_RE = re.compile(r"^[0-9a-f]{7,64}$")


def _is_pass(value):
    return isinstance(value, str) and value.strip().lower() == "pass"


def _check_verdict(errors, label, verdict, expected_head=None):
    if not isinstance(verdict, dict):
        errors.append(f"{label}: qa_verdict missing")
        return None
    if not _is_pass(verdict.get("result")):
        errors.append(f"{label}: qa_verdict result is not pass "
                      f"({verdict.get('result')!r})")
    comment_id = verdict.get("comment_id")
    # bool is a subclass of int: True must not pass as comment_id 1.
    if (isinstance(comment_id, bool)
            or not isinstance(comment_id, int) or comment_id <= 0):
        errors.append(f"{label}: qa_verdict comment_id missing/invalid")
    head = verdict.get("exact_head")
    if not isinstance(head, str) or not GIT_SHA_RE.match(head):
        errors.append(f"{label}: qa_verdict exact_head missing/invalid")
        return None
    if expected_head and head != expected_head:
        errors.append(f"{label}: qa_verdict exact_head {head} != "
                      f"expected {expected_head}")
    return head


def _check_read_receipt(errors, label, receipt):
    if not isinstance(receipt, dict):
        errors.append(f"{label}: read_receipt missing")
        return
    if receipt.get("source") != "git-main":
        errors.append(f"{label}: read_receipt source is not git-main "
                      f"({receipt.get('source')!r})")
    if receipt.get("sha256_verified") is not True:
        errors.append(f"{label}: read_receipt sha256_verified is not true")
    read_at = receipt.get("read_at")
    try:
        parsed = datetime.fromisoformat(str(read_at).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("naive timestamp")
    except (ValueError, TypeError):
        errors.append(f"{label}: read_receipt read_at is not ISO8601 "
                      f"with timezone ({read_at!r})")


def _check_artifact(errors, label, artifact):
    if not isinstance(artifact, dict):
        errors.append(f"{label}: artifact missing")
        return
    if not artifact.get("path"):
        errors.append(f"{label}: artifact path missing")
    sha = artifact.get("sha256")
    if not isinstance(sha, str) or not SHA256_RE.match(sha):
        errors.append(f"{label}: artifact sha256 missing/invalid")
    self_check = artifact.get("self_check")
    if not (_is_pass(self_check) or self_check is True):
        errors.append(f"{label}: artifact self_check is not pass")


def validate(registry, manifest, doc_bytes=None, exact_head=None):
    """Return a list of gate errors; empty means the gate is open."""
    errors = []

    if not isinstance(registry, dict):
        return ["registry is not a JSON object"]
    if not isinstance(manifest, dict):
        return ["manifest is not a JSON object"]

    # --- document identity / merge evidence -------------------------------
    if manifest.get("doc_path") != registry.get("doc_path"):
        errors.append("manifest doc_path != registry doc_path")
    if manifest.get("doc_version") != registry.get("doc_version"):
        errors.append(f"doc_version mismatch: manifest "
                      f"{manifest.get('doc_version')!r} != registry "
                      f"{registry.get('doc_version')!r}")
    if manifest.get("doc_sha256") != registry.get("doc_sha256"):
        errors.append("doc_sha256 mismatch between manifest and registry")
    if doc_bytes is not None:
        actual = hashlib.sha256(doc_bytes).hexdigest()
        if actual != registry.get("doc_sha256"):
            errors.append(f"doc file sha256 {actual} != registry "
                          f"{registry.get('doc_sha256')}")
    main_sha = manifest.get("main_sha")
    if not isinstance(main_sha, str) or not GIT_SHA_RE.match(main_sha):
        errors.append("main_sha missing/invalid: curriculum doc is not "
                      "proven merged to main")

    required_roles = registry.get("required_roles") or []
    if required_roles and manifest.get("role") not in required_roles:
        errors.append(f"role {manifest.get('role')!r} not in "
                      f"required_roles {required_roles}")

    # --- per-chapter evidence ---------------------------------------------
    registry_chapters = registry.get("chapters") or []
    registry_ids = [c.get("id") for c in registry_chapters]
    if len(registry_ids) != len(set(registry_ids)) or None in registry_ids:
        errors.append("registry chapters have missing/duplicate ids")

    manifest_chapters = manifest.get("chapters")
    if not isinstance(manifest_chapters, list):
        errors.append("manifest chapters missing")
        manifest_chapters = []
    by_id = {}
    for entry in manifest_chapters:
        if isinstance(entry, dict) and entry.get("chapter_id"):
            if entry["chapter_id"] in by_id:
                errors.append(f"duplicate manifest chapter "
                              f"{entry['chapter_id']}")
            by_id[entry["chapter_id"]] = entry

    overall = manifest.get("qa_overall")
    overall_head = _check_verdict(errors, "qa_overall", overall, exact_head)

    for chapter_id in registry_ids:
        label = f"chapter {chapter_id}"
        entry = by_id.get(chapter_id)
        if entry is None:
            errors.append(f"{label}: missing from manifest")
            continue
        _check_read_receipt(errors, label, entry.get("read_receipt"))
        _check_artifact(errors, f"{label} exercise", entry.get("exercise"))
        _check_artifact(errors, f"{label} test", entry.get("test"))
        _check_verdict(errors, label, entry.get("qa_verdict"),
                       overall_head or exact_head)

    for chapter_id in by_id:
        if chapter_id not in registry_ids:
            errors.append(f"manifest chapter {chapter_id} not in registry")

    # --- relearning incidents ----------------------------------------------
    # Registry incidents are the durable record; a manifest incident with the
    # same incident_id and complete QA-PASS evidence supersedes the registry
    # seed for this gate check (registry is updated in the next docs PR).
    incidents = {}
    for source in (registry.get("relearning_incidents") or [],
                   manifest.get("relearning_incidents") or []):
        if not isinstance(source, list):
            errors.append("relearning_incidents is not a list")
            continue
        for incident in source:
            if isinstance(incident, dict) and incident.get("incident_id"):
                incidents[incident["incident_id"]] = incident
            else:
                errors.append("relearning incident missing incident_id")

    for incident_id, incident in incidents.items():
        label = f"relearning incident {incident_id}"
        if incident.get("chapter_id") not in registry_ids:
            errors.append(f"{label}: chapter_id "
                          f"{incident.get('chapter_id')!r} not in registry")
        if incident.get("gate_state") != "unlocked":
            errors.append(f"{label}: gate_state is "
                          f"{incident.get('gate_state')!r}, pilot locked")
        _check_read_receipt(errors, label, incident.get("read_receipt"))
        if not incident.get("retest_path"):
            errors.append(f"{label}: retest_path missing")
        retest_sha = incident.get("retest_sha256")
        if not isinstance(retest_sha, str) or not SHA256_RE.match(retest_sha):
            errors.append(f"{label}: retest_sha256 missing/invalid")
        # Incident unlock verdict must be on the same exact-head as the
        # QA overall PASS / expected head; a verdict for another head
        # (e.g. deadbee vs the pilot head) keeps the gate locked.
        _check_verdict(errors, label, incident.get("qa_verdict"),
                       overall_head or exact_head)

    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--doc", default=None,
                        help="curriculum doc file; sha256 checked vs registry")
    parser.add_argument("--exact-head", default=None,
                        help="expected exact-head for QA verdicts")
    args = parser.parse_args(argv)

    try:
        registry = json.loads(Path(args.registry).read_text(encoding="utf-8"))
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        doc_bytes = Path(args.doc).read_bytes() if args.doc else None
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"gate": "locked",
                          "errors": [f"cannot read inputs: {exc}"]},
                         ensure_ascii=False, indent=1))
        return 2

    errors = validate(registry, manifest, doc_bytes, args.exact_head)
    print(json.dumps({"gate": "open" if not errors else "locked",
                      "errors": errors}, ensure_ascii=False, indent=1))
    return 0 if not errors else 2


if __name__ == "__main__":
    sys.exit(main())
