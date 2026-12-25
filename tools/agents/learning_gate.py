#!/usr/bin/env python3
"""Team-wide learning-gate validator (Issue #141).

Canonical rule: ``AGENTS.md`` section "Learning gate".
Detail: ``docs/agents/learning-gate.md``.
Registry: ``docs/agents/learning-gate.json``.

The gate is fail-closed. Exit 0 means every required role (Lead
included, no exception) has an unlocked gate backed by a real
curriculum file whose sha256 matches the registry, a read receipt
bound to that version/checksum with a valid non-future ``read_at``,
real exercise/test files (test sha256 verified against the file),
and an independent PASS verdict whose ``exact_head`` equals the
entry's required ``tested_exact_head``. No learning incident may be
locked; an unlocked incident needs the same relearning evidence
(receipt + exercises + retest verdict) for the correct role/owner —
a correction alone never closes an incident, and deleting the
``incidents`` key is itself a violation. The game gate may not open
before the infrastructure gate has passed with structured evidence.
Metadata (``status``/``enforcement``/``applies_to``/``source``/
``review_at``/``deadline``) is validated, ``schema_version`` must be
the integer 1 (bool rejected), and wrong-typed input yields
violations, never a crash.

Context mode (``--role``/``--skill-area``/``--event-id``) prints only
the registry slice for that role + skill area and refuses unless the
event id equals the registry ``event_id`` or the entry
``current_event_id``, so a worker never receives another role's or
another event's learning context.

File paths in the registry are repo-relative and verified under
``--root`` (default: current working directory).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

REQUIRED_ROLES = (
    "Lead",
    "Dev-Gameplay",
    "Dev-Presentation",
    "Dev-Platform",
    "Character/Content",
    "QA",
)

ENTRY_FIELDS = (
    "role",
    "skill_area",
    "curriculum_path",
    "curriculum_version",
    "curriculum_sha256",
    "trigger_evidence",
    "owner",
    "examiner_role",
    "read_receipt",
    "exercise_paths",
    "test_path",
    "test_sha256",
    "tested_exact_head",
    "current_event_id",
    "verdict",
    "gate_state",
    "incident_id",
    "detected_at",
    "deadline",
    "blocked_work",
    "blocked_by",
    "review_at",
    "applies_to",
    "enforcement",
    "source",
)

INCIDENT_FIELDS = (
    "incident_id",
    "role",
    "skill_area",
    "evidence",
    "owner",
    "examiner_role",
    "deadline",
    "curriculum_path",
    "curriculum_version",
    "curriculum_sha256",
    "read_receipt",
    "exercise_paths",
    "test_path",
    "test_sha256",
    "tested_exact_head",
    "retest",
    "verdict",
    "gate_state",
)

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
EVENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _is_sha256(value) -> bool:
    return isinstance(value, str) and bool(SHA256_RE.match(value))


def _is_sha1(value) -> bool:
    return isinstance(value, str) and bool(SHA1_RE.match(value))


def _nonempty_str(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _parse_dt(value):
    """Parse an ISO-8601 datetime with timezone; None if invalid."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _file_violations(prefix, label, path_value, sha_value, root):
    """Verify a repo-relative file exists under root and sha matches."""
    out = []
    if not _nonempty_str(path_value):
        return [f"{prefix}:{label}_path_missing"]
    rel = Path(path_value)
    if rel.is_absolute() or ".." in rel.parts:
        return [f"{prefix}:{label}_path_not_repo_relative:{path_value!r}"]
    target = (root / rel).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError:
        return [f"{prefix}:{label}_path_escapes_root:{path_value!r}"]
    if not target.is_file():
        out.append(f"{prefix}:{label}_file_not_found:{path_value}")
        return out
    if sha_value is not None:
        if not _is_sha256(sha_value):
            out.append(f"{prefix}:{label}_sha256_missing_or_malformed")
        else:
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            if digest != sha_value:
                out.append(f"{prefix}:{label}_sha256_mismatch_file")
    return out


def _verdict_violations(prefix, verdict, tested_exact_head):
    out = []
    if not _is_sha1(tested_exact_head):
        out.append(f"{prefix}:tested_exact_head_missing_or_malformed")
    if not isinstance(verdict, dict):
        return out + [f"{prefix}:verdict_missing"]
    if verdict.get("result") != "pass":
        out.append(f"{prefix}:verdict_not_pass:{verdict.get('result')!r}")
    comment_id = verdict.get("comment_id")
    if (
        not isinstance(comment_id, int)
        or isinstance(comment_id, bool)
        or comment_id <= 0
    ):
        out.append(f"{prefix}:verdict_comment_id_missing")
    exact_head = verdict.get("exact_head")
    if not _is_sha1(exact_head):
        out.append(f"{prefix}:verdict_exact_head_missing_or_malformed")
    elif _is_sha1(tested_exact_head) and exact_head != tested_exact_head:
        out.append(f"{prefix}:verdict_exact_head_mismatch")
    return out


def _receipt_violations(prefix, holder, role, now):
    out = []
    receipt = holder.get("read_receipt")
    if not isinstance(receipt, dict):
        return [f"{prefix}:read_receipt_missing"]
    if receipt.get("curriculum_version") != holder.get("curriculum_version"):
        out.append(f"{prefix}:read_receipt_version_mismatch")
    if receipt.get("curriculum_sha256") != holder.get("curriculum_sha256"):
        out.append(f"{prefix}:read_receipt_checksum_mismatch")
    read_at = _parse_dt(receipt.get("read_at"))
    if read_at is None:
        out.append(f"{prefix}:read_receipt_read_at_missing_or_malformed")
    elif read_at > now:
        out.append(f"{prefix}:read_receipt_read_at_in_future")
    if receipt.get("reader_role") != role:
        out.append(f"{prefix}:read_receipt_reader_not_learner")
    comment_id = receipt.get("comment_id")
    if (
        not isinstance(comment_id, int)
        or isinstance(comment_id, bool)
        or comment_id <= 0
    ):
        out.append(f"{prefix}:read_receipt_comment_id_missing")
    return out


def _learning_evidence_violations(prefix, holder, role, root, now):
    """Shared unlocked-evidence checks for a role entry or incident."""
    out = []
    if not _nonempty_str(holder.get("skill_area")):
        out.append(f"{prefix}:skill_area_missing")
    if not _nonempty_str(holder.get("curriculum_version")):
        out.append(f"{prefix}:curriculum_version_missing")
    out.extend(_file_violations(
        prefix, "curriculum", holder.get("curriculum_path"),
        holder.get("curriculum_sha256"), root))
    out.extend(_receipt_violations(prefix, holder, role, now))
    exercises = holder.get("exercise_paths")
    if not isinstance(exercises, list) or not exercises:
        out.append(f"{prefix}:exercise_paths_missing")
    else:
        for item in exercises:
            out.extend(_file_violations(
                prefix, "exercise", item, None, root))
    out.extend(_file_violations(
        prefix, "test", holder.get("test_path"),
        holder.get("test_sha256"), root))
    out.extend(_verdict_violations(
        prefix, holder.get("verdict"), holder.get("tested_exact_head")))
    return out


def _metadata_violations(prefix, entry):
    out = []
    if entry.get("enforcement") != "advisory":
        out.append(
            f"{prefix}:enforcement_not_advisory:{entry.get('enforcement')!r}")
    applies_to = entry.get("applies_to")
    if not (isinstance(applies_to, str)
            and applies_to.startswith("all-roles-including-lead")):
        out.append(f"{prefix}:applies_to_not_all_roles_including_lead")
    if not _nonempty_str(entry.get("source")):
        out.append(f"{prefix}:source_missing")
    if not _nonempty_str(entry.get("review_at")):
        out.append(f"{prefix}:review_at_missing")
    if not _nonempty_str(entry.get("blocked_work")):
        out.append(f"{prefix}:blocked_work_missing")
    blocked_by = entry.get("blocked_by")
    if not (isinstance(blocked_by, list)
            and all(_nonempty_str(item) for item in blocked_by)):
        out.append(f"{prefix}:blocked_by_malformed")
    for field_name in ("detected_at", "deadline"):
        value = entry.get(field_name)
        if value is not None and _parse_dt(value) is None:
            out.append(f"{prefix}:{field_name}_malformed")
    return out


def validate(registry, root=None, now=None) -> list[str]:
    """Return the list of gate violations; empty means the gate passes."""
    root = Path(root) if root is not None else Path.cwd()
    now = now if now is not None else datetime.now(timezone.utc)
    violations: list[str] = []
    if not isinstance(registry, dict):
        return ["registry_not_an_object"]
    schema_version = registry.get("schema_version")
    if (not isinstance(schema_version, int)
            or isinstance(schema_version, bool) or schema_version != 1):
        violations.append(f"schema_version_unsupported:{schema_version!r}")
    if registry.get("status") != "advisory":
        violations.append(
            f"status_not_advisory:{registry.get('status')!r}")
    if not _nonempty_str(registry.get("event_id")):
        violations.append("registry_event_id_missing")
    for field_name in ("registry", "detail_doc", "validator",
                       "canonical_rule"):
        if field_name in registry and not _nonempty_str(
                registry.get(field_name)):
            violations.append(f"registry_{field_name}_missing")

    infra = registry.get("infrastructure_gate")
    infra_passed = isinstance(infra, dict) and infra.get("state") == "passed"
    if not isinstance(infra, dict) or infra.get("state") not in (
        "passed",
        "not_passed",
    ):
        violations.append("infrastructure_gate_state_missing_or_unknown")
    elif infra_passed:
        evidence = infra.get("evidence")
        if not isinstance(evidence, dict):
            violations.append(
                "infrastructure_gate_evidence_not_structured")
        else:
            comment_id = evidence.get("comment_id")
            if (not isinstance(comment_id, int)
                    or isinstance(comment_id, bool) or comment_id <= 0):
                violations.append(
                    "infrastructure_gate_evidence_comment_id_missing")
            if not _is_sha1(evidence.get("exact_head")):
                violations.append(
                    "infrastructure_gate_evidence_exact_head_missing")
            if evidence.get("result") != "pass":
                violations.append(
                    "infrastructure_gate_evidence_result_not_pass")
    elif infra.get("evidence") not in (None,):
        violations.append("infrastructure_gate_evidence_before_pass")

    entries = registry.get("roles")
    if not isinstance(entries, list):
        return violations + ["roles_missing"]
    by_role: dict[str, dict] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            violations.append("role_entry_not_an_object")
            continue
        role = entry.get("role")
        if not isinstance(role, str):
            violations.append(f"role_not_a_string:{role!r}")
            continue
        if role in by_role:
            violations.append(f"duplicate_role:{role}")
        by_role[role] = entry
    for role in REQUIRED_ROLES:
        if role not in by_role:
            violations.append(f"role_missing:{role}")
    for role in by_role:
        if role not in REQUIRED_ROLES:
            violations.append(f"role_unknown:{role}")

    all_unlocked = True
    for role in REQUIRED_ROLES:
        entry = by_role.get(role)
        if entry is None:
            all_unlocked = False
            continue
        prefix = f"role:{role}"
        for field_name in ENTRY_FIELDS:
            if field_name not in entry:
                violations.append(f"{prefix}:field_missing:{field_name}")
        violations.extend(_metadata_violations(prefix, entry))
        if entry.get("owner") != role:
            violations.append(f"{prefix}:owner_not_learner")
        examiner = entry.get("examiner_role")
        if examiner == role:
            # No self-examining, Lead included.
            violations.append(f"{prefix}:examiner_is_learner")
        elif examiner is not None and examiner not in REQUIRED_ROLES:
            violations.append(f"{prefix}:examiner_unknown:{examiner!r}")
        gate_state = entry.get("gate_state")
        if gate_state not in ("locked", "unlocked"):
            violations.append(f"{prefix}:gate_state_unknown:{gate_state!r}")
            all_unlocked = False
            continue
        if gate_state == "locked":
            all_unlocked = False
            violations.append(f"{prefix}:gate_locked")
            if entry.get("related_work_state") == "active":
                violations.append(f"{prefix}:related_work_active_while_locked")
            continue
        # Unlocked: every piece of evidence must be present and exact.
        if not examiner:
            violations.append(f"{prefix}:examiner_missing")
        if not _nonempty_str(entry.get("trigger_evidence")):
            violations.append(f"{prefix}:trigger_evidence_missing")
        if not _nonempty_str(entry.get("current_event_id")):
            violations.append(f"{prefix}:current_event_id_missing")
        deadline = _parse_dt(entry.get("deadline"))
        if deadline is None:
            violations.append(f"{prefix}:deadline_missing_or_malformed")
        receipt = entry.get("read_receipt")
        read_at = _parse_dt(receipt.get("read_at")) \
            if isinstance(receipt, dict) else None
        if deadline is not None and read_at is not None \
                and deadline < read_at:
            violations.append(f"{prefix}:deadline_before_read_receipt")
        review_dt = _parse_dt(entry.get("review_at"))
        if review_dt is not None and read_at is not None \
                and review_dt < read_at:
            violations.append(f"{prefix}:review_at_before_read_receipt")
        violations.extend(_learning_evidence_violations(
            prefix, entry, role, root, now))

    if "incidents" not in registry:
        violations.append("incidents_key_missing")
        incidents = []
    else:
        incidents = registry.get("incidents")
        if not isinstance(incidents, list):
            violations.append("incidents_not_a_list")
            incidents = []
    seen_incidents = set()
    for incident in incidents:
        if not isinstance(incident, dict):
            violations.append("incident_not_an_object")
            continue
        incident_id = incident.get("incident_id")
        prefix = f"incident:{incident_id!r}"
        for field_name in INCIDENT_FIELDS:
            if field_name not in incident:
                violations.append(f"{prefix}:field_missing:{field_name}")
        if not _nonempty_str(incident_id):
            violations.append(f"{prefix}:incident_id_missing")
        elif incident_id in seen_incidents:
            violations.append(f"{prefix}:duplicate_incident_id")
        else:
            seen_incidents.add(incident_id)
        role = incident.get("role")
        if role not in REQUIRED_ROLES:
            violations.append(f"{prefix}:role_unknown:{role!r}")
        if incident.get("owner") != role:
            violations.append(f"{prefix}:owner_not_learner")
        if not _nonempty_str(incident.get("evidence")):
            violations.append(f"{prefix}:evidence_missing")
        if _parse_dt(incident.get("deadline")) is None:
            violations.append(f"{prefix}:deadline_missing_or_malformed")
        examiner = incident.get("examiner_role")
        if examiner == role:
            violations.append(f"{prefix}:examiner_is_learner")
        elif examiner not in REQUIRED_ROLES:
            violations.append(f"{prefix}:examiner_unknown:{examiner!r}")
        if incident.get("gate_state") == "locked":
            violations.append(f"{prefix}:gate_locked")
        elif incident.get("gate_state") == "unlocked":
            # Correction alone never closes an incident: relearning
            # receipt + exercises + structured retest + independent
            # verdict bound to tested_exact_head are all required.
            retest = incident.get("retest")
            if not isinstance(retest, dict) \
                    or retest.get("result") != "pass":
                violations.append(f"{prefix}:retest_not_passed")
            else:
                comment_id = retest.get("comment_id")
                if (not isinstance(comment_id, int)
                        or isinstance(comment_id, bool)
                        or comment_id <= 0):
                    violations.append(f"{prefix}:retest_comment_id_missing")
                if retest.get("exact_head") != \
                        incident.get("tested_exact_head"):
                    violations.append(
                        f"{prefix}:retest_exact_head_mismatch")
            if role in REQUIRED_ROLES:
                violations.extend(_learning_evidence_violations(
                    prefix, incident, role, root, now))
        else:
            violations.append(
                f"{prefix}:gate_state_unknown:"
                f"{incident.get('gate_state')!r}")

    game_gate = registry.get("game_gate")
    game_state = game_gate.get("state") if isinstance(game_gate, dict) else None
    if game_state not in ("locked", "unlocked"):
        violations.append("game_gate_state_missing_or_unknown")
    elif game_state == "unlocked":
        if not infra_passed:
            violations.append("game_unlocked_before_infrastructure_gate")
        if not all_unlocked:
            violations.append("game_unlocked_before_all_roles_pass")
    return violations


def context_slice(registry, role: str, skill_area: str, event_id: str) -> dict:
    """Return only the slice for role+skill_area+current event.

    Raises ValueError unless ``event_id`` equals the registry
    ``event_id`` or the entry ``current_event_id``.
    """
    if not isinstance(registry, dict):
        raise ValueError("registry_not_an_object")
    if role not in REQUIRED_ROLES:
        raise ValueError(f"unknown_role:{role!r}")
    if not _nonempty_str(skill_area):
        raise ValueError("skill_area_missing")
    if not isinstance(event_id, str) or not EVENT_ID_RE.match(event_id):
        raise ValueError("event_id_missing_or_malformed")
    entries = registry.get("roles")
    if not isinstance(entries, list):
        raise ValueError("roles_missing")
    for entry in entries:
        if isinstance(entry, dict) and entry.get("role") == role:
            if entry.get("skill_area") != skill_area:
                raise ValueError(
                    f"skill_area_mismatch:{role}:{entry.get('skill_area')!r}"
                )
            if event_id not in (registry.get("event_id"),
                                entry.get("current_event_id")):
                raise ValueError(f"event_id_not_current:{event_id}")
            return {
                "event_id": event_id,
                "role": role,
                "skill_area": skill_area,
                "entry": entry,
                "infrastructure_gate": registry.get("infrastructure_gate"),
                "game_gate": registry.get("game_gate"),
            }
    raise ValueError(f"role_missing:{role}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--registry",
        default="docs/agents/learning-gate.json",
        help="path to the learning-gate registry JSON",
    )
    parser.add_argument(
        "--root",
        default=".",
        help="repo root that registry file paths are relative to",
    )
    parser.add_argument("--role", help="context mode: learner role")
    parser.add_argument("--skill-area", help="context mode: skill area")
    parser.add_argument("--event-id", help="context mode: current event id")
    args = parser.parse_args(argv)

    try:
        registry = json.loads(Path(args.registry).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"violation: registry_unreadable:{exc}")
        return 2

    if args.role or args.skill_area or args.event_id:
        try:
            slice_ = context_slice(
                registry, args.role or "", args.skill_area or "",
                args.event_id or "",
            )
        except ValueError as exc:
            print(f"violation: context_refused:{exc}")
            return 1
        print(json.dumps(slice_, ensure_ascii=False, indent=1, sort_keys=True))
        return 0

    violations = validate(registry, root=Path(args.root))
    if violations:
        for violation in violations:
            print(f"violation: {violation}")
        print(f"learning-gate: FAIL ({len(violations)} violation(s))")
        return 1
    print("learning-gate: PASS (all roles unlocked, game gate consistent)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
