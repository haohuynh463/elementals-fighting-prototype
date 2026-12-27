#!/usr/bin/env python3
"""Agent contract validator (Stage 1, Issue #101).

Validates ``docs/agents/contract.json`` — the single machine-readable
source for roles/ownership, state-machine thresholds, CLAIM/DONE/
BLOCKED/QA-verdict/LATE_PICKUP_REPORT templates, the docs-sync mapping,
the QA exact-head rule, exception expiry, the prompt/contract
supply-chain guard, and direct-main evaluate/detection criteria.

It also evaluates a main-commit fixture (JSON) against the direct-main
detection criteria. This is detection only: under the shared GitHub
identity it does not claim branch-protection enforcement.

Usage::

    python3 tools/agent_contract/check_agent_contract.py
    python3 tools/agent_contract/check_agent_contract.py \
        --contract docs/agents/contract.json --repo-root .
    python3 tools/agent_contract/check_agent_contract.py --print-hash
    python3 tools/agent_contract/check_agent_contract.py \
        --check-commit-fixture commit.json

Exit codes: 0 = PASS / no flags, 1 = FAIL / flagged, 2 = usage/input error.
No secret is read; the checker is local/CI only and uses little resource.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import importlib.util
import json
import os
import re
import sys

REQUIRED_ROLE_IDS = (
    "lead",
    "dev_gameplay",
    "dev_presentation",
    "dev_platform",
    "character_content",
    "qa",
    "flex_worker",
)
REQUIRED_DOCS_SYNC_GROUPS = (
    "gameplay",
    "character_asset",
    "ci_build_tools",
    "process",
    "plan",
)
REQUIRED_TEMPLATES = {
    "claim": ("event_id", "target_files", "ttl_deadline", "wake_source"),
    "done": (
        "event_id", "pr", "head_sha", "ci", "tests",
        "duplicate_attempts", "duplicate_sources", "wake_source",
        "bell_claim", "bell_done",
    ),
    "blocked": (
        "event_id", "evidence", "impact", "tried", "independent_work",
        "proposed_solution", "decision_needed_from_lead",
    ),
    "blocked_system": (
        "event_id", "evidence", "impact", "tried", "independent_work",
        "proposed_solution", "decision_needed_from_lead",
    ),
    "qa_verdict": (
        "event_id", "pr", "head_sha", "verdict", "ci_head_sha", "evidence",
    ),
    "late_pickup_report": (
        "assigned_at", "pickup_at", "delay", "cause", "impact", "corrective",
    ),
}
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
PARSER_VERSION = "1.2.0"
EVENT_ID_RE = re.compile(
    r"^[a-z0-9]+(?:-[a-z0-9]+)*-[0-9]{8}(?:-[0-9]{4})?$")
HEAD_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
GLOB_CHARS = set("*?[")


def canonical_hash(contract: dict) -> str:
    """sha256 over the canonical JSON of the contract minus contract_hash."""
    payload = {k: v for k, v in contract.items() if k != "contract_hash"}
    text = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _is_nonempty_str(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _check_str_list(errors, where, value, *, allow_empty=False):
    if not isinstance(value, list) or (
        not allow_empty and not value
    ) or not all(_is_nonempty_str(v) for v in value):
        errors.append(f"{where}: must be a non-empty list of strings"
                      if not allow_empty else
                      f"{where}: must be a list of strings")
        return False
    return True


REQUIRED_GEMINI_TRIGGERS = (
    "architecture_process_design_gate",
    "contract_prompt_supply_chain_change",
    "ruleset_direct_main_shared_identity_risk",
    "qa_exact_head_exception_policy",
    "repeated_process_failure",
    "major_tradeoff",
)
REQUIRED_GEMINI_RECORD_FIELDS = (
    "gate", "issue", "pr", "head_sha", "trigger_reason",
    "context_sources", "accounts_tried", "model_used", "fallback_used",
    "confidence_gemini", "confidence_lead", "findings", "lead_accepted",
    "lead_rejected_with_evidence", "owner_response", "qa_verdict_ref",
    "pilot_metrics",
)
REQUIRED_GEMINI_METRICS = (
    "valuable_new_findings", "wrong_findings",
    "duplicate_with_qa_findings", "time_seconds", "quota_attempts",
    "blocked_real_error_before_merge",
)


def _version_tuple(value):
    try:
        return tuple(int(p) for p in str(value).split("."))
    except ValueError:
        return None


def validate_gemini_reviewer(contract, errors):
    """Gemini Reviewer pilot section (Lead supplement, Issue #101).

    Machine-enforced: presence/shape of triggers, participants, flow,
    pool fallback order, required record fields, discussion limit,
    pilot metrics and the role boundary. Not machine-enforced:
    discussion quality, or whether Gemini was actually consulted --
    that needs the Lead record/evidence (docs/checklist).
    """
    gemini = contract.get("gemini_reviewer")
    if not isinstance(gemini, dict):
        errors.append("gemini_reviewer: missing machine-readable section")
        return
    if gemini.get("enabled_pilot") is not True:
        errors.append("gemini_reviewer.enabled_pilot: must be true")
    if gemini.get("role_type") != "virtual_advisor_operated_by_lead":
        errors.append(
            "gemini_reviewer.role_type: must be "
            "'virtual_advisor_operated_by_lead'")
    for field in ("not_worker", "cannot_claim_ownership", "cannot_merge",
                  "cannot_replace_qa_verdict"):
        if gemini.get(field) is not True:
            errors.append(
                f"gemini_reviewer.{field}: must be true (Gemini is a "
                "virtual advisor, not a worker; it must not claim "
                "ownership, merge, or replace the QA verdict)")
    triggers = gemini.get("trigger_conditions") or []
    for trigger in REQUIRED_GEMINI_TRIGGERS:
        if trigger not in triggers:
            errors.append(
                f"gemini_reviewer.trigger_conditions: missing {trigger!r}")
    _check_str_list(errors, "gemini_reviewer.non_trigger_conditions",
                    gemini.get("non_trigger_conditions"))
    participants = gemini.get("participants") or []
    for participant in ("lead", "worker_owner", "gemini_reviewer", "qa"):
        if participant not in participants:
            errors.append(
                f"gemini_reviewer.participants: missing {participant!r}")
    _check_str_list(errors, "gemini_reviewer.flow", gemini.get("flow"))
    pool = gemini.get("pool_rule") or {}
    if pool.get("try_first_model") != "gemini-4-hydrogen" or \
            pool.get("try_first_account_count") != 7 or \
            pool.get("fallback_model") != "gemini-3.8-flash" or \
            pool.get("fallback_only_if_all_first_model_accounts_fail") \
            is not True:
        errors.append(
            "gemini_reviewer.pool_rule: must try gemini-4-hydrogen on "
            "all 7 accounts first and only fall back to "
            "gemini-3.8-flash if all of them fail")
    _check_str_list(errors, "gemini_reviewer.pool_rule.record",
                    pool.get("record"))
    record_fields = gemini.get("required_record_fields") or []
    for field in REQUIRED_GEMINI_RECORD_FIELDS:
        if field not in record_fields:
            errors.append(
                "gemini_reviewer.required_record_fields: "
                f"missing {field!r}")
    limit = gemini.get("discussion_limit") or {}
    rounds = limit.get("default_review_rounds_per_gate")
    if not isinstance(rounds, int) or rounds < 1 or rounds > 1:
        errors.append(
            "gemini_reviewer.discussion_limit."
            "default_review_rounds_per_gate: must be exactly 1 "
            "(absent or unbounded discussion is invalid)")
    if not _is_nonempty_str(limit.get("additional_round_only_if")):
        errors.append(
            "gemini_reviewer.discussion_limit.additional_round_only_if: "
            "required (extra round only for recorded unresolved "
            "technical disagreement)")
    metrics = gemini.get("pilot_metrics") or []
    for metric in REQUIRED_GEMINI_METRICS:
        if metric not in metrics:
            errors.append(
                f"gemini_reviewer.pilot_metrics: missing {metric!r}")
    enforcement = gemini.get("enforcement") or {}
    if not _is_nonempty_str(enforcement.get("machine_enforced")) or \
            not _is_nonempty_str(enforcement.get("docs_checklist_only")):
        errors.append(
            "gemini_reviewer.enforcement: must state what is "
            "machine_enforced vs docs_checklist_only (no over-claiming "
            "automatic enforcement)")



def validate_contract(contract, repo_root=None) -> list[str]:
    """Return a list of human-readable errors; empty means PASS."""
    errors: list[str] = []
    if not isinstance(contract, dict):
        return ["contract: top level must be a JSON object"]

    # --- version / hash / changelog / rollback ---------------------------
    for field in ("schema_version", "contract_version"):
        if not _is_nonempty_str(contract.get(field)) or not VERSION_RE.match(
            str(contract.get(field))
        ):
            errors.append(f"{field}: must be a semver string like '1.0.0'")
    stored_hash = contract.get("contract_hash")
    if not _is_nonempty_str(stored_hash) or not HASH_RE.match(str(stored_hash)):
        errors.append("contract_hash: must match 'sha256:<64 lowercase hex>'")
    elif stored_hash != canonical_hash(contract):
        errors.append(
            "contract_hash: mismatch (tampered or not recomputed); "
            f"stored {stored_hash}, computed {canonical_hash(contract)}"
        )
    hash_algo = contract.get("hash_algorithm") or {}
    if hash_algo.get("name") != "sha256" or "contract_hash" not in (
        hash_algo.get("excluded_fields") or []
    ):
        errors.append(
            "hash_algorithm: must name sha256 and exclude contract_hash "
            "from the hashed payload"
        )
    changelog = contract.get("changelog")
    if not isinstance(changelog, list) or not changelog:
        errors.append("changelog: must be a non-empty list")
    else:
        for i, entry in enumerate(changelog):
            if not isinstance(entry, dict) or not all(
                _is_nonempty_str(entry.get(k))
                for k in ("version", "date", "summary")
            ):
                errors.append(
                    f"changelog[{i}]: needs version, date and summary"
                )
        versions = [e.get("version") for e in changelog if isinstance(e, dict)]
        if contract.get("contract_version") not in versions:
            errors.append(
                "changelog: no entry for current contract_version "
                f"{contract.get('contract_version')!r}"
            )
    rollback = contract.get("rollback") or {}
    if not _is_nonempty_str(rollback.get("procedure")):
        errors.append("rollback.procedure: must describe how to roll back by PR")
    for field in ("previous_version", "previous_hash"):
        if field not in rollback:
            errors.append(f"rollback.{field}: field is required (may be null)")

    # --- roles -------------------------------------------------------------
    roles = contract.get("roles")
    if not isinstance(roles, list) or not roles:
        errors.append("roles: must be a non-empty list")
        roles = []
    seen = {"id": {}, "comment_label": {}, "status_token_key": {},
            "bell_branch": {}}
    for i, role in enumerate(roles):
        where = f"roles[{i}]"
        if not isinstance(role, dict):
            errors.append(f"{where}: must be an object")
            continue
        for field in ("id", "name", "comment_label", "status_token_key"):
            if not _is_nonempty_str(role.get(field)):
                errors.append(f"{where}.{field}: required non-empty string")
        for field in seen:
            value = role.get(field)
            if value is None:
                continue
            if value in seen[field]:
                errors.append(
                    f"{where}.{field}: duplicate value {value!r} "
                    f"(also roles[{seen[field][value]}])"
                )
            else:
                seen[field][value] = i
        token = role.get("status_token_key")
        if _is_nonempty_str(token) and len(token) != 1:
            errors.append(f"{where}.status_token_key: must be one character")
        bell = role.get("bell_branch")
        if role.get("id") == "lead":
            if bell is not None and not (
                _is_nonempty_str(bell) and bell.startswith("agent-events-")
            ):
                errors.append(
                    f"{where}.bell_branch: Lead bell must be null (with "
                    "bell_branch_note) or an agent-events-* branch"
                )
            if bell is None and not _is_nonempty_str(
                role.get("bell_branch_note")
            ):
                errors.append(
                    f"{where}.bell_branch_note: required when Lead "
                    "bell_branch is null"
                )
        elif not (_is_nonempty_str(bell) and bell.startswith("agent-events-")):
            errors.append(
                f"{where}.bell_branch: worker roles need an "
                "agent-events-* branch"
            )
        ownership = role.get("ownership_paths")
        if not isinstance(ownership, list) or not all(
            _is_nonempty_str(p) for p in ownership
        ):
            errors.append(f"{where}.ownership_paths: must be a list of paths")
            ownership = []
        if not ownership and not _is_nonempty_str(role.get("ownership_note")):
            errors.append(
                f"{where}.ownership_note: required when ownership_paths "
                "is empty"
            )
        for path in ownership:
            if path.startswith("/") or ".." in path.split("/"):
                errors.append(
                    f"{where}.ownership_paths: invalid path {path!r} "
                    "(no absolute paths or '..')"
                )
            elif repo_root and not (GLOB_CHARS & set(path)):
                if not os.path.exists(os.path.join(repo_root, path)):
                    errors.append(
                        f"{where}.ownership_paths: literal path {path!r} "
                        "does not exist under repo root"
                    )
        _check_str_list(
            errors, f"{where}.forbidden_self_actions",
            role.get("forbidden_self_actions"),
        )
    role_ids = [r.get("id") for r in roles if isinstance(r, dict)]
    for required in REQUIRED_ROLE_IDS:
        if required not in role_ids:
            errors.append(f"roles: missing required role {required!r}")
    for role_id in role_ids:
        if role_id not in REQUIRED_ROLE_IDS:
            errors.append(
                f"roles: unknown role {role_id!r} is not in the "
                "canonical role set (fail-closed)")
    by_id = {r.get("id"): r for r in roles if isinstance(r, dict)}
    qa = by_id.get("qa") or {}
    if "edit_code_under_test" not in (qa.get("forbidden_self_actions") or []):
        errors.append(
            "roles.qa.forbidden_self_actions: must include "
            "edit_code_under_test (QA must not edit code it verifies)"
        )
    for role_id, role in by_id.items():
        if role_id == "lead":
            continue
        forbidden = role.get("forbidden_self_actions") or []
        if "self_merge_own_pr" not in forbidden:
            errors.append(
                f"roles.{role_id}.forbidden_self_actions: must include "
                "self_merge_own_pr"
            )
        if role_id != "qa" and "self_verdict_own_pr" not in forbidden:
            errors.append(
                f"roles.{role_id}.forbidden_self_actions: must include "
                "self_verdict_own_pr (Dev must not verdict own PR)"
            )

    # --- state machine / thresholds / TTL ---------------------------------
    sm = contract.get("state_machine") or {}
    _check_str_list(errors, "state_machine.states", sm.get("states"))
    thresholds = sm.get("thresholds_seconds") or {}
    for field in ("pickup_late", "lead_ping", "silent_unknown"):
        value = thresholds.get(field)
        if not isinstance(value, int) or value <= 0:
            errors.append(
                f"state_machine.thresholds_seconds.{field}: "
                "must be a positive integer (seconds)"
            )
    if all(isinstance(thresholds.get(f), int)
           for f in ("pickup_late", "lead_ping", "silent_unknown")):
        if not (thresholds["pickup_late"] < thresholds["lead_ping"]
                < thresholds["silent_unknown"]):
            errors.append(
                "state_machine.thresholds_seconds: must satisfy "
                "pickup_late < lead_ping < silent_unknown"
            )
    ttl = sm.get("ttl") or {}
    if ttl.get("heartbeat_or_handoff_before_ttl") is not True:
        errors.append("state_machine.ttl.heartbeat_or_handoff_before_ttl: must be true")
    if not _is_nonempty_str(ttl.get("expired_without_heartbeat")):
        errors.append("state_machine.ttl.expired_without_heartbeat: required")
    _check_str_list(
        errors, "state_machine.ttl.handoff_required_fields",
        ttl.get("handoff_required_fields"),
    )

    # --- event rules / templates -------------------------------------------
    event_rules = contract.get("event_rules") or {}
    for field in ("one_claim_per_event_id", "one_final_report_per_event_id",
                  "one_accept_per_event_id", "claim_after_done_forbidden"):
        if event_rules.get(field) is not True:
            errors.append(f"event_rules.{field}: must be true")
    if not _is_nonempty_str(event_rules.get("duplicate_handling")):
        errors.append("event_rules.duplicate_handling: required")

    templates = contract.get("templates") or {}
    for name, required_fields in REQUIRED_TEMPLATES.items():
        template = templates.get(name)
        if not isinstance(template, dict):
            errors.append(f"templates.{name}: missing template")
            continue
        if not _is_nonempty_str(template.get("marker_pattern")):
            errors.append(f"templates.{name}.marker_pattern: required")
        fields = template.get("required_fields")
        if not isinstance(fields, list):
            errors.append(f"templates.{name}.required_fields: must be a list")
            continue
        for field in required_fields:
            if field not in fields:
                errors.append(
                    f"templates.{name}.required_fields: missing {field!r}"
                )

    # --- docs-sync mapping ---------------------------------------------------
    docs_sync = contract.get("docs_sync") or {}
    pr_body = docs_sync.get("pr_body") or {}
    if pr_body.get("field") != "docs_sync":
        errors.append("docs_sync.pr_body.field: must be 'docs_sync'")
    if set(pr_body.get("allowed_values") or []) != {"updated", "not_required"}:
        errors.append(
            "docs_sync.pr_body.allowed_values: must be exactly "
            "['updated', 'not_required']"
        )
    if pr_body.get("exactly_one") is not True:
        errors.append("docs_sync.pr_body.exactly_one: must be true")
    if pr_body.get("reason_field") != "docs_sync_reason" or \
            pr_body.get("reason_required_when") != "not_required":
        errors.append(
            "docs_sync.pr_body: reason_field must be docs_sync_reason, "
            "required when not_required"
        )
    for field in ("min_reason_chars", "min_reason_words"):
        if not isinstance(pr_body.get(field), int) or pr_body[field] <= 0:
            errors.append(f"docs_sync.pr_body.{field}: positive integer required")
    if not isinstance(pr_body.get("placeholder_reasons"), list):
        errors.append("docs_sync.pr_body.placeholder_reasons: must be a list")
    _check_str_list(errors, "docs_sync.doc_patterns",
                    docs_sync.get("doc_patterns"))
    rules = docs_sync.get("rules")
    if not isinstance(rules, list) or not rules:
        errors.append("docs_sync.rules: must be a non-empty list")
        rules = []
    group_names = []
    for i, rule in enumerate(rules):
        where = f"docs_sync.rules[{i}]"
        if not isinstance(rule, dict):
            errors.append(f"{where}: must be an object")
            continue
        if not _is_nonempty_str(rule.get("name")):
            errors.append(f"{where}.name: required")
        else:
            group_names.append(rule["name"])
        _check_str_list(errors, f"{where}.triggers", rule.get("triggers"))
        requirements = rule.get("doc_requirements")
        if not isinstance(requirements, list) or not requirements or not all(
            isinstance(req, list) and req
            and all(_is_nonempty_str(p) for p in req)
            for req in requirements
        ):
            errors.append(
                f"{where}.doc_requirements: must be a non-empty list of "
                "non-empty any-of lists"
            )
        exclusions = rule.get("trigger_exclusions")
        if not isinstance(exclusions, list) or not all(
            _is_nonempty_str(p) for p in exclusions
        ):
            errors.append(f"{where}.trigger_exclusions: must be a list")
    for group in REQUIRED_DOCS_SYNC_GROUPS:
        if group not in group_names:
            errors.append(f"docs_sync.rules: missing group {group!r}")
    if len(group_names) != len(set(group_names)):
        errors.append("docs_sync.rules: duplicate group names")

    # --- QA exact-head / exceptions -----------------------------------------
    qa_rule = contract.get("qa_exact_head") or {}
    for field in ("verdict_valid_only_for_head_sha",
                  "head_change_invalidates_verdict",
                  "ci_must_succeed_on_same_head_sha",
                  "merge_requires_qa_pass_on_exact_head",
                  "fail_closed_on_head_mismatch"):
        if qa_rule.get(field) is not True:
            errors.append(f"qa_exact_head.{field}: must be true")

    exceptions = contract.get("exceptions") or {}
    exc_fields = exceptions.get("required_fields") or []
    for field in ("owner", "reason", "exception_expires_at"):
        if field not in exc_fields:
            errors.append(f"exceptions.required_fields: missing {field!r}")
    if exceptions.get("expired_behavior") != "invalid_fail_closed":
        errors.append(
            "exceptions.expired_behavior: must be 'invalid_fail_closed' "
            "(expired exception is invalid, fail-closed)"
        )
    if not isinstance(exceptions.get("max_duration_hours"), (int, float)) \
            or exceptions["max_duration_hours"] <= 0:
        errors.append("exceptions.max_duration_hours: positive number required")

    # --- supply chain ---------------------------------------------------------
    supply = contract.get("supply_chain") or {}
    _check_str_list(errors, "supply_chain.canonical_paths",
                    supply.get("canonical_paths"))
    change_requires = supply.get("change_requires") or []
    for item in ("pull_request", "qa_exact_head_verdict", "version_bump",
                 "hash_update", "changelog_entry", "rollback_plan"):
        if item not in change_requires:
            errors.append(f"supply_chain.change_requires: missing {item!r}")
    if supply.get("auto_apply_new_prompt_on_file_change") is not False:
        errors.append(
            "supply_chain.auto_apply_new_prompt_on_file_change: must be "
            "false (never auto-apply a new prompt just because a file changed)"
        )
    if not _is_nonempty_str(supply.get("direct_main_change")):
        errors.append("supply_chain.direct_main_change: required")
    if supply.get("untrusted_cannot_override_contract") is not True:
        errors.append(
            "supply_chain.untrusted_cannot_override_contract: must be true"
        )

    # --- direct-main evaluation ------------------------------------------------
    dm = contract.get("direct_main_evaluation") or {}
    if dm.get("mode") != "evaluate_detection_only":
        errors.append(
            "direct_main_evaluation.mode: must be 'evaluate_detection_only'"
        )
    if dm.get("enforcement_claimed") is not False:
        errors.append(
            "direct_main_evaluation.enforcement_claimed: must be false "
            "(do not claim enforcement that was not tested on repo settings)"
        )
    if dm.get("branch_protection_changed") is not False:
        errors.append(
            "direct_main_evaluation.branch_protection_changed: must be "
            "false for Stage 1"
        )
    if dm.get("shared_identity") is not True:
        errors.append("direct_main_evaluation.shared_identity: must be true")
    _check_str_list(errors, "direct_main_evaluation.residual_risks",
                    dm.get("residual_risks"))
    criteria = dm.get("detection_criteria")
    if not isinstance(criteria, list) or not criteria:
        errors.append(
            "direct_main_evaluation.detection_criteria: non-empty list required"
        )
    else:
        ids = [c.get("id") for c in criteria if isinstance(c, dict)]
        for required in ("no_associated_merged_pr",
                         "qa_verdict_missing_or_head_mismatch",
                         "ci_missing_or_head_mismatch_or_not_success"):
            if required not in ids:
                errors.append(
                    "direct_main_evaluation.detection_criteria: "
                    f"missing {required!r}"
                )
    _check_str_list(
        errors, "direct_main_evaluation.legitimate_merge_criteria",
        dm.get("legitimate_merge_criteria"),
    )
    if not _is_nonempty_str(dm.get("on_detection")):
        errors.append("direct_main_evaluation.on_detection: required")


    # --- accepted design-gate guards (Gemini gate, Issue #101) -------------
    min_parser = contract.get("min_parser_version")
    if not _is_nonempty_str(min_parser) or not VERSION_RE.match(
            str(min_parser)):
        errors.append("min_parser_version: must be a semver string")
    elif _version_tuple(min_parser) > _version_tuple(PARSER_VERSION):
        errors.append(
            "min_parser_version: contract requires parser "
            f"{min_parser} but this checker is {PARSER_VERSION}; "
            "fail-closed instead of guessing new semantics")
    if event_rules.get("event_id_pattern") != EVENT_ID_RE.pattern:
        errors.append(
            "event_rules.event_id_pattern: must be the canonical "
            "event_id regex")
    if event_rules.get("structured_block") != "elementals-agent-event":
        errors.append(
            "event_rules.structured_block: must be "
            "'elementals-agent-event'")
    if event_rules.get("bell_is_pickup_evidence") is not False:
        errors.append(
            "event_rules.bell_is_pickup_evidence: must be false "
            "(the CLAIM comment with matching event_id is the pickup "
            "evidence, not the bell)")
    ownership_policy = contract.get("ownership_policy") or {}
    if ownership_policy.get("overlap_policy") != "DISALLOWED":
        errors.append(
            "ownership_policy.overlap_policy: must be 'DISALLOWED' "
            "(ambiguous overlap fails closed)")
    _check_str_list(errors, "ownership_policy.denied_paths",
                    ownership_policy.get("denied_paths"))
    _check_str_list(errors, "ownership_policy.path_rules",
                    ownership_policy.get("path_rules"))
    if "subset" not in str(ownership_policy.get("target_files_rule")):
        errors.append(
            "ownership_policy.target_files_rule: must state "
            "changed_files subset of target_files subset of role "
            "ownership_paths (normalized POSIX paths)")
    if not _is_nonempty_str(
            ownership_policy.get("target_files_self_reported_caveat")):
        errors.append(
            "ownership_policy.target_files_self_reported_caveat: "
            "required (role/target self-reported in shared identity "
            "only guards accidental scope creep)")
    owner_of_path = {}
    for role in roles:
        if not isinstance(role, dict):
            continue
        for path in role.get("ownership_paths") or []:
            if path in owner_of_path and \
                    owner_of_path[path] != role.get("id"):
                errors.append(
                    "ownership_policy: path "
                    f"{path!r} owned by both {owner_of_path[path]!r} "
                    f"and {role.get('id')!r} (overlap DISALLOWED)")
            owner_of_path[path] = role.get("id")
            if "\\" in path:
                errors.append(
                    f"ownership_policy: path {path!r} must be "
                    "normalized POSIX (no backslashes)")
    if qa_rule.get("head_sha_format") != \
            "full_40_char_lowercase_hex":
        errors.append(
            "qa_exact_head.head_sha_format: verdict payload must "
            "carry the full 40-char head SHA")
    if "authorized_by" not in exc_fields:
        errors.append(
            "exceptions.required_fields: missing 'authorized_by' "
            "(exception needs expiry and authorized-by)")
    _check_str_list(errors, "supply_chain.protected_paths",
                    supply.get("protected_paths"))
    if "lead_work_order_trace" not in change_requires:
        errors.append(
            "supply_chain.change_requires: missing "
            "'lead_work_order_trace' (protected-path changes need a "
            "Lead work-order trace)")
    strict = contract.get("strict_parsing") or {}
    max_len = strict.get("machine_read_fields_max_length_chars")
    if not isinstance(max_len, int) or max_len <= 0:
        errors.append(
            "strict_parsing.machine_read_fields_max_length_chars: "
            "positive integer required")
    if strict.get("control_characters_forbidden") is not True:
        errors.append(
            "strict_parsing.control_characters_forbidden: must be true")
    if strict.get(
            "untrusted_inputs_are_data_not_executable_instructions") \
            is not True:
        errors.append(
            "strict_parsing: Issue/PR/comment/asset are untrusted "
            "data, not executable instructions")
    if dm.get("detection_timing") != "post_mortem_reconciliation" or \
            dm.get("prevention_claimed") is not False:
        errors.append(
            "direct_main_evaluation: detection is post-mortem "
            "reconciliation, not prevention, under shared identity")
    validate_gemini_reviewer(contract, errors)
    validate_work_order_section(contract, errors)
    validate_prompt_metadata_section(contract, errors)

    return errors


WORK_ORDER_COMPACT_FIELDS = (
    "version", "profile", "role", "event_id", "base_main", "objective",
    "target_files", "forbidden", "acceptance", "evidence_required",
    "escalate_if",
)
WORK_ORDER_FULL_FIELDS = WORK_ORDER_COMPACT_FIELDS + (
    "context", "invariants", "dependencies", "risks", "rollback",
    "docs_sync",
)


def validate_work_order_section(contract, errors):
    """Issue #112 S1/S2: schema section must stay pilot + complete."""
    wo = contract.get("work_order")
    if not isinstance(wo, dict):
        errors.append("work_order: section required (schema pilot)")
        return
    if not _is_nonempty_str(wo.get("schema_version")) or not VERSION_RE.match(
            str(wo.get("schema_version"))):
        errors.append("work_order.schema_version: semver required")
    if wo.get("enforcement_status") != "pilot":
        errors.append(
            "work_order.enforcement_status: must be 'pilot' until merge + "
            "real pilot metrics + Lead decision")
    if wo.get("block") != "elementals-work-order":
        errors.append("work_order.block: must be 'elementals-work-order'")
    profiles = wo.get("profiles") or {}
    for name, expected in (("compact", WORK_ORDER_COMPACT_FIELDS),
                           ("full", WORK_ORDER_FULL_FIELDS)):
        fields = (profiles.get(name) or {}).get("required_fields")
        if fields != list(expected):
            errors.append(
                f"work_order.profiles.{name}.required_fields: must be "
                f"{list(expected)}")
    _check_str_list(errors, "work_order.validation_rules",
                    wo.get("validation_rules"))
    _check_str_list(errors, "work_order.pilot_metrics",
                    wo.get("pilot_metrics"))
    legacy = wo.get("legacy_transition") or {}
    if legacy.get("allowed") is not True or \
            legacy.get("no_pilot_events_allowlist") is not True or \
            not _is_nonempty_str(legacy.get("expires_at")):
        errors.append(
            "work_order.legacy_transition: allowed with expiry, visible "
            "flag, and no hard-coded pilot_events allowlist required")
    results = wo.get("acceptance_results") or {}
    if results.get("result_enum") != ["pass", "fail", "deferred"]:
        errors.append(
            "work_order.acceptance_results.result_enum: must be "
            "['pass', 'fail', 'deferred']")
    changed = wo.get("changed_files_ci") or {}
    if changed.get("mode") != "warn_only_pilot_metric" or \
            changed.get("hard_block") is not False:
        errors.append(
            "work_order.changed_files_ci: warn-only pilot metric, "
            "hard_block=false required (gate A7/D1)")
    strict = contract.get("strict_parsing") or {}
    for field in ("max_work_order_file_bytes", "max_work_order_block_bytes"):
        if not isinstance(strict.get(field), int) or strict[field] <= 0:
            errors.append(f"strict_parsing.{field}: positive integer required")
    by_id = {r.get("id"): r for r in contract.get("roles") or []
             if isinstance(r, dict)}
    platform_paths = (by_id.get("dev_platform") or {}).get(
        "ownership_paths") or []
    for needed in ("docs/agents/prompt-registry.json",
                   "docs/agents/prompts/*"):
        if needed not in platform_paths:
            errors.append(
                f"roles.dev_platform.ownership_paths: missing {needed!r} "
                "(Issue #112 S7)")


def validate_prompt_metadata_section(contract, errors):
    """Issue #112 S6/A6: metadata schema declared in contract."""
    meta = contract.get("prompt_metadata")
    if not isinstance(meta, dict):
        errors.append("prompt_metadata: section required")
        return
    if meta.get("block") != "elementals-prompt-metadata":
        errors.append(
            "prompt_metadata.block: must be 'elementals-prompt-metadata'")
    expected = ["role_id", "prompt_version", "contract_version",
                "ownership_ref", "forbidden", "startup_steps", "escalation"]
    if meta.get("required_fields") != expected:
        errors.append(
            f"prompt_metadata.required_fields: must be {expected}")
    if meta.get("ownership_paths_not_repeated") is not True:
        errors.append(
            "prompt_metadata.ownership_paths_not_repeated: must be true "
            "(ownership_ref only, no drift)")


def load_helper(repo_root=None):
    """Import the canonical helper from its fixed repo path only (A3).

    The helper parser is a pure function and importing it has no
    side effects; the checker never imports code from PR-body/issue
    content or any caller-chosen path.
    """
    if repo_root:
        path = os.path.join(
            repo_root, "tools", "agent_helper", "agent_helper.py")
    else:
        here = os.path.dirname(os.path.abspath(__file__))
        path = os.path.normpath(os.path.join(
            here, "..", "agent_helper", "agent_helper.py"))
    spec = importlib.util.spec_from_file_location("agent_helper", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_prompt_metadata_files(contract, repo_root):
    """Validate every registry prompt's metadata block (S6).

    Issue #259 DECISION 8115115876: the registry must carry exactly the
    canonical role set incl. flex_worker. A pre-canonical pending pin
    (null version/hash, no bootstrap) is recognised without inventing a
    prompt; a pinned-exact-bytes pending-rollout pin still has its file
    hash/metadata checked by the helper verify path and is never treated
    as canonical/ready here.
    """
    helper = load_helper(repo_root)
    errors = []
    try:
        with open(os.path.join(repo_root, "docs", "agents",
                               "prompt-registry.json"),
                  encoding="utf-8") as fh:
            registry = helper.strict_json_loads(fh.read())
    except (OSError, ValueError, helper.HelperError) as exc:
        return [f"prompt_metadata: registry unreadable/malformed: {exc}"]
    roles = registry.get("roles") if isinstance(registry, dict) else None
    if not isinstance(roles, dict):
        return ["prompt_metadata: registry roles must be an object"]
    if set(roles) != set(REQUIRED_ROLE_IDS):
        errors.append(
            f"prompt_metadata: registry roles {sorted(roles)} != "
            f"canonical {sorted(REQUIRED_ROLE_IDS)} (fail-closed)")
    for role_id, entry in sorted(roles.items()):
        if not isinstance(entry, dict):
            errors.append(
                f"prompt_metadata[{role_id}]: entry must be an object")
            continue
        try:
            pin_status = helper.pin_status_of(entry)
        except helper.HelperError as exc:
            errors.append(f"prompt_metadata[{role_id}]: {exc}")
            continue
        if pin_status == helper.PIN_STATUS_PENDING_PRE_CANONICAL:
            if entry.get("prompt_version") is not None or \
                    entry.get("prompt_hash") is not None or \
                    entry.get("bootstrap") not in (None, "") or \
                    not _is_nonempty_str(entry.get("prompt_file")):
                errors.append(
                    f"prompt_metadata[{role_id}]: pending pre-canonical "
                    "pin must carry null prompt_version/prompt_hash, no "
                    "bootstrap and a prompt_file (fail-closed)")
            continue
        prompt_path = os.path.join(repo_root, entry.get("prompt_file", ""))
        try:
            with open(prompt_path, encoding="utf-8") as fh:
                text = fh.read()
            if helper.file_hash(prompt_path) != entry.get("prompt_hash"):
                errors.append(
                    f"prompt_metadata[{role_id}]: prompt hash mismatch "
                    "against registry pin (fail-closed)")
                continue
            metadata = helper.parse_prompt_metadata(text, contract)
            helper.validate_prompt_metadata(
                metadata, contract, role_id, entry)
        except (OSError, helper.HelperError) as exc:
            errors.append(f"prompt_metadata[{role_id}]: {exc}")
    return errors


def parse_pr_target_files(pr_body):
    """Safely parse target_files from a PR body (data, never executed).

    Accepts a line `target_files: ["a", "b"]` (JSON list) anywhere in the
    body. Returns (files_or_None, source_label).
    """
    if not pr_body:
        return None, "missing_pr_body"
    for line in pr_body.splitlines():
        stripped = line.strip().lstrip("-* ").strip()
        if stripped.startswith("target_files:"):
            payload = stripped[len("target_files:"):].strip().strip("`")
            try:
                files = json.loads(payload)
            except json.JSONDecodeError:
                return None, "unparseable_pr_body_target_files"
            if isinstance(files, list) and all(
                    isinstance(f, str) for f in files):
                return files, "pr_body"
            return None, "unparseable_pr_body_target_files"
    return None, "missing_target_files_in_pr_body"


def changed_files_warn_metric(pr_body, changed_files):
    """Gate A7/S8: warn-only structured metric, never a hard failure."""
    target_files, source = parse_pr_target_files(pr_body)
    changed = sorted(set(changed_files or []))
    if target_files is None:
        return {
            "status": "warn_missing_target_files",
            "target_files_source": source,
            "changed_files": changed,
            "unexpected_files": [],
            "false_positive_candidate": True,
            "hard_block": False,
        }
    unexpected = [f for f in changed if not any(
        fnmatch.fnmatchcase(f, pat) for pat in target_files)]
    return {
        "status": "warn_unexpected_files" if unexpected else "ok",
        "target_files_source": source,
        "target_files": target_files,
        "changed_files": changed,
        "unexpected_files": unexpected,
        "false_positive_candidate": bool(unexpected),
        "hard_block": False,
    }



def evaluate_main_commit(commit: dict, role_labels=()) -> list[str]:
    """Flag a main commit fixture against the detection criteria.

    Fixture fields (see contract direct_main_evaluation):
    sha, branch, parents, associated_pull_requests
    [{number, merged, head_sha}], qa_verdict {head_sha, verdict} | null,
    ci {head_sha, conclusion} | null, author_login, committer_login, message.

    Returns flag ids; empty means the commit looks like a legitimate
    merge (merged PR + QA PASS on exact head + CI success on exact head).
    Detection only — it never proves who acted under shared identity.
    """
    flags: list[str] = []
    if not isinstance(commit, dict):
        return ["invalid_fixture"]
    if commit.get("branch") not in (None, "main"):
        return flags  # criteria only apply to main
    prs = commit.get("associated_pull_requests") or []
    merged = [p for p in prs if isinstance(p, dict) and p.get("merged")]
    if not merged:
        flags.append("no_associated_merged_pr")
        head_sha = None
    else:
        head_sha = merged[0].get("head_sha")
    verdict = commit.get("qa_verdict") or {}
    if verdict.get("verdict") != "PASS" or not head_sha \
            or verdict.get("head_sha") != head_sha:
        flags.append("qa_verdict_missing_or_head_mismatch")
    ci = commit.get("ci") or {}
    if ci.get("conclusion") != "success" or not head_sha \
            or ci.get("head_sha") != head_sha:
        flags.append("ci_missing_or_head_mismatch_or_not_success")
    parents = commit.get("parents") or []
    message = commit.get("message") or ""
    if len(parents) < 2 and not merged:
        # Non-merge main commit: metadata should at least be present and
        # carry a known role label; otherwise it looks unattributable.
        if not commit.get("author_login") or not commit.get("committer_login") \
                or not message.strip() \
                or (role_labels and not any(
                    label in message for label in role_labels)):
            flags.append("suspicious_commit_metadata")
    return flags


def default_contract_path() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    candidate = os.path.normpath(
        os.path.join(here, "..", "..", "docs", "agents", "contract.json")
    )
    if os.path.exists(candidate):
        return candidate
    return os.path.join("docs", "agents", "contract.json")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate docs/agents/contract.json (Issue #101)."
    )
    parser.add_argument("--contract", default=None,
                        help="Contract path (default: docs/agents/contract.json)")
    parser.add_argument("--repo-root", default=None,
                        help="Also verify literal ownership paths exist here")
    parser.add_argument("--print-hash", action="store_true",
                        help="Print the recomputed contract_hash and exit")
    parser.add_argument("--check-commit-fixture", default=None,
                        help="JSON file with a main-commit fixture to flag")
    parser.add_argument("--check-work-order", default=None,
                        help="Work-order file to strict-parse + validate")
    parser.add_argument("--expect-role", default=None)
    parser.add_argument("--expect-event-id", default=None)
    parser.add_argument("--expect-base-main", default=None)
    parser.add_argument("--check-prompt-metadata", action="store_true",
                        help="Validate prompt metadata for all registry roles")
    parser.add_argument("--changed-files-warn", action="store_true",
                        help="Warn-only changed-files subset metric (A7)")
    parser.add_argument("--pr-body-file", default=None)
    parser.add_argument("--changed-files-file", default=None)
    parser.add_argument("--metric-out", default=None)
    args = parser.parse_args(argv)

    path = args.contract or default_contract_path()
    try:
        with open(path, encoding="utf-8") as fh:
            contract = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[agent-contract] cannot read contract {path}: {exc}")
        return 2

    if args.print_hash:
        print(canonical_hash(contract))
        return 0

    if args.changed_files_warn:
        pr_body = ""
        if args.pr_body_file and os.path.exists(args.pr_body_file):
            with open(args.pr_body_file, encoding="utf-8") as fh:
                pr_body = fh.read()
        changed = []
        if args.changed_files_file and os.path.exists(args.changed_files_file):
            with open(args.changed_files_file, encoding="utf-8") as fh:
                changed = [ln.strip() for ln in fh if ln.strip()]
        metric = changed_files_warn_metric(pr_body, changed)
        text = json.dumps(metric, ensure_ascii=False, sort_keys=True)
        print(f"[changed-files-warn] {text}")
        if args.metric_out:
            with open(args.metric_out, "w", encoding="utf-8") as fh:
                fh.write(text + "\n")
        return 0  # warn-only pilot: never hard-block (gate A7/D1)

    if args.check_work_order:
        helper = load_helper(args.repo_root)
        try:
            info = helper.parse_work_order_file(
                args.check_work_order, contract,
                expect_role=args.expect_role,
                expect_event_id=args.expect_event_id,
                expect_base_main=args.expect_base_main)
        except helper.HelperError as exc:
            print(f"[agent-contract] work-order FAIL: {exc}")
            return 1
        print(json.dumps({
            "ok": True, "profile": info["profile"],
            "acceptance_ids": info["acceptance_ids"],
            "work_order_file_sha256": info["work_order_file_sha256"],
            "work_order_block_sha256": info["work_order_block_sha256"],
        }, ensure_ascii=False, sort_keys=True))
        return 0

    errors = validate_contract(contract, repo_root=args.repo_root)
    if args.check_prompt_metadata:
        if not args.repo_root:
            print("[agent-contract] --check-prompt-metadata needs --repo-root")
            return 2
        errors = errors + check_prompt_metadata_files(
            contract, args.repo_root)
    if errors:
        for error in errors:
            print(f"[agent-contract] FAIL: {error}")
        print("[agent-contract] FAIL")
        return 1
    print(
        "[agent-contract] contract_version="
        f"{contract.get('contract_version')} "
        f"contract_hash={contract.get('contract_hash')}"
    )
    print("[agent-contract] PASS")

    if args.check_commit_fixture:
        try:
            with open(args.check_commit_fixture, encoding="utf-8") as fh:
                commit = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[agent-contract] cannot read fixture: {exc}")
            return 2
        labels = [r.get("comment_label") for r in contract.get("roles", [])]
        flags = evaluate_main_commit(commit, role_labels=labels)
        if flags:
            for flag in flags:
                print(f"[agent-contract] direct-main flag: {flag}")
            print("[agent-contract] commit FLAGGED (detection only)")
            return 1
        print("[agent-contract] commit looks like a legitimate merge")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
