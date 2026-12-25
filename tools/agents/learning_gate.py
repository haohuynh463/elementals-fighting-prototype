#!/usr/bin/env python3
"""Team-wide learning-gate validator (Issue #141).

Canonical rule: ``AGENTS.md`` section "Learning gate".
Detail: ``docs/agents/learning-gate.md``.
Registry: ``docs/agents/learning-gate.json``.

The gate is fail-closed. Exit 0 means every required role (Lead
included, no exception) has an unlocked gate backed by a curriculum
read receipt, exercises, a test and an independent PASS verdict, no
learning incident is locked, and the game gate is not opened before
the infrastructure gate has passed. Anything else exits non-zero and
prints one ``violation:`` line per problem.

Context mode (``--role``/``--skill-area``/``--event-id``) prints only
the registry slice for that role + skill area + event and refuses a
wrong role, a skill-area mismatch or a missing/malformed event id, so
a worker never receives another role's learning context.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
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
    "read_receipt",
    "retest",
    "verdict",
    "gate_state",
)

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SHA1_RE = re.compile(r"^[0-9a-f]{40}$")


def _is_sha256(value) -> bool:
    return isinstance(value, str) and bool(SHA256_RE.match(value))


def _verdict_violations(prefix: str, verdict, tested_exact_head=None) -> list[str]:
    out: list[str] = []
    if not isinstance(verdict, dict):
        return [f"{prefix}:verdict_missing"]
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
    if not (isinstance(exact_head, str) and SHA1_RE.match(exact_head)):
        out.append(f"{prefix}:verdict_exact_head_missing_or_malformed")
    elif tested_exact_head and exact_head != tested_exact_head:
        out.append(f"{prefix}:verdict_exact_head_mismatch")
    return out


def _receipt_violations(prefix: str, entry: dict) -> list[str]:
    out: list[str] = []
    receipt = entry.get("read_receipt")
    if not isinstance(receipt, dict):
        return [f"{prefix}:read_receipt_missing"]
    if receipt.get("curriculum_version") != entry.get("curriculum_version"):
        out.append(f"{prefix}:read_receipt_version_mismatch")
    if receipt.get("curriculum_sha256") != entry.get("curriculum_sha256"):
        out.append(f"{prefix}:read_receipt_checksum_mismatch")
    if not receipt.get("read_at"):
        out.append(f"{prefix}:read_receipt_read_at_missing")
    if not receipt.get("reader_role"):
        out.append(f"{prefix}:read_receipt_reader_missing")
    elif receipt.get("reader_role") != entry.get("role"):
        out.append(f"{prefix}:read_receipt_reader_not_learner")
    return out


def validate(registry) -> list[str]:
    """Return the list of gate violations; empty means the gate passes."""
    violations: list[str] = []
    if not isinstance(registry, dict):
        return ["registry_not_an_object"]
    if registry.get("schema_version") != 1:
        violations.append(
            f"schema_version_unsupported:{registry.get('schema_version')!r}"
        )

    infra = registry.get("infrastructure_gate")
    infra_passed = isinstance(infra, dict) and infra.get("state") == "passed"
    if not isinstance(infra, dict) or infra.get("state") not in (
        "passed",
        "not_passed",
    ):
        violations.append("infrastructure_gate_state_missing_or_unknown")
    elif infra_passed and not infra.get("evidence"):
        violations.append("infrastructure_gate_passed_without_evidence")

    entries = registry.get("roles")
    if not isinstance(entries, list):
        return violations + ["roles_missing"]
    by_role: dict[str, dict] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            violations.append("role_entry_not_an_object")
            continue
        role = entry.get("role")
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
        if not entry.get("skill_area"):
            violations.append(f"{prefix}:skill_area_missing")
        if not entry.get("curriculum_path"):
            violations.append(f"{prefix}:curriculum_path_missing")
        if not entry.get("curriculum_version"):
            violations.append(f"{prefix}:curriculum_version_missing")
        if not _is_sha256(entry.get("curriculum_sha256")):
            violations.append(f"{prefix}:curriculum_sha256_missing_or_malformed")
        if not entry.get("trigger_evidence"):
            violations.append(f"{prefix}:trigger_evidence_missing")
        violations.extend(_receipt_violations(prefix, entry))
        exercises = entry.get("exercise_paths")
        if (
            not isinstance(exercises, list)
            or not exercises
            or not all(isinstance(item, str) and item.strip() for item in exercises)
        ):
            violations.append(f"{prefix}:exercise_paths_missing")
        if not entry.get("test_path"):
            violations.append(f"{prefix}:test_path_missing")
        if not _is_sha256(entry.get("test_sha256")):
            violations.append(f"{prefix}:test_sha256_missing_or_malformed")
        violations.extend(
            _verdict_violations(
                prefix, entry.get("verdict"), entry.get("tested_exact_head")
            )
        )

    incidents = registry.get("incidents", [])
    if not isinstance(incidents, list):
        violations.append("incidents_not_a_list")
        incidents = []
    for incident in incidents:
        if not isinstance(incident, dict):
            violations.append("incident_not_an_object")
            continue
        prefix = f"incident:{incident.get('incident_id')!r}"
        for field_name in INCIDENT_FIELDS:
            if field_name not in incident:
                violations.append(f"{prefix}:field_missing:{field_name}")
        if incident.get("examiner_role") == incident.get("role"):
            violations.append(f"{prefix}:examiner_is_learner")
        elif incident.get("examiner_role") not in REQUIRED_ROLES:
            violations.append(
                f"{prefix}:examiner_unknown:{incident.get('examiner_role')!r}"
            )
        if incident.get("gate_state") == "locked":
            violations.append(f"{prefix}:gate_locked")
        elif incident.get("gate_state") == "unlocked":
            if not incident.get("retest"):
                violations.append(f"{prefix}:retest_missing")
            violations.extend(
                _verdict_violations(prefix, incident.get("verdict"))
            )
        else:
            violations.append(
                f"{prefix}:gate_state_unknown:{incident.get('gate_state')!r}"
            )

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
    """Return only the slice for role+skill_area+event, or raise ValueError."""
    if role not in REQUIRED_ROLES:
        raise ValueError(f"unknown_role:{role}")
    if not skill_area:
        raise ValueError("skill_area_missing")
    if not event_id or not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", event_id):
        raise ValueError("event_id_missing_or_malformed")
    for entry in registry.get("roles", []):
        if isinstance(entry, dict) and entry.get("role") == role:
            if entry.get("skill_area") != skill_area:
                raise ValueError(
                    f"skill_area_mismatch:{role}:{entry.get('skill_area')!r}"
                )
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

    violations = validate(registry)
    if violations:
        for violation in violations:
            print(f"violation: {violation}")
        print(f"learning-gate: FAIL ({len(violations)} violation(s))")
        return 1
    print("learning-gate: PASS (all roles unlocked, game gate consistent)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
