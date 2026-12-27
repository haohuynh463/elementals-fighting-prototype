#!/usr/bin/env python3
"""Canonical structured-field helper + DONE validator (Issue #141).

Event ``platform-p2-canonical-helper-done-validator-20261224-1922``.

Problem this closes: workers hand-write CLAIM / HEARTBEAT-PROGRESS /
BLOCKED / DONE comments from memory, so required fields go missing
(short ACK+CLAIM without ``target_files``/``ttl_deadline``, empty
heartbeats, DONE without ``acceptance_map``/``overhead`` or with
placeholder numbers) and Lead/QA only discover it by pinging.  Here
the worker fills *structured fields* and this module either renders
a contract-valid comment or refuses with deterministic error codes.
Nothing is guessed: a missing, whitespace-only, malformed or
placeholder value is a rejection, never a default.

This is a pure module (no network, no GitHub calls).  Posting the
rendered comment and ringing the ``agent-events-<role>`` bell stay
with the canonical bell helper (``tools/agent_bell/agent_bell.py``);
wiring this validator into that helper / watchdog is a separate
slice, so nothing here claims production enforcement yet.

Kinds and required fields (common to all kinds: ``event_id``,
``work_key``, ``role``, ``target_files``, ``ttl_deadline``):

- ``claim``: common fields only.
- ``heartbeat``: common + ``progress``, ``current_step``,
  ``evidence``, ``next_step``, ``next_checkpoint_at``, ``blocker``
  (``"none"`` when not blocked; CG-1 heartbeat schema).
- ``blocked``: common + ``blocker``, ``evidence``, ``impact``,
  ``tried``, ``proposed_solution``, ``decision_needed_from_lead``.
- ``done``: common + ``pr``, ``head_sha``, ``ci``, ``test_counts``,
  ``duplicate_attempts``, ``duplicate_sources``, ``acceptance_map``,
  ``overhead``, ``docs_sync`` (``docs_sync_reason`` additionally
  when ``docs_sync == "not_required"``).

Optional context for ``validate_fields``/``render_comment``:
``current_fence`` (a ``fence`` below it is ``stale_fence``) and
``seen_events`` (iterable of ``(event_id, kind)`` pairs or dicts
with ``event_id``/``kind``; re-rendering the same kind for the same
event is ``duplicate_event``).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import time
from pathlib import Path

ROLES = {
    "platform": "Dev-Platform",
    "gameplay": "Dev-Gameplay",
    "presentation": "Dev-Presentation",
    "qa": "QA",
    "content": "Character/Content",
    "flex": "Flex",
}

KINDS = ("claim", "heartbeat", "blocked", "done")

_COMMON = ("event_id", "work_key", "role", "target_files",
           "ttl_deadline")
_REQUIRED = {
    "claim": _COMMON,
    "heartbeat": _COMMON + ("progress", "current_step", "evidence",
                            "next_step", "next_checkpoint_at",
                            "blocker"),
    "blocked": _COMMON + ("blocker", "evidence", "impact", "tried",
                          "proposed_solution",
                          "decision_needed_from_lead"),
    "done": _COMMON + ("pr", "head_sha", "ci", "test_counts",
                       "duplicate_attempts", "duplicate_sources",
                       "acceptance_map", "overhead", "docs_sync"),
}

# Values that look filled-in but carry no information.  Compared
# case-insensitively after stripping; ``<...>`` templates count too.
_PLACEHOLDERS = {
    "", "-", "--", "...", "tbd", "todo", "placeholder", "xxx",
    "n/a", "na", "none-known", "unknown", "?", "fill-me",
    "overhead", "measured-later",
}
_TEMPLATE_RE = re.compile(r"^<[^>]+>$")
_EVENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_HEAD_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
_PR_URL_RE = re.compile(r"/pull/(\d+)(?:[/?#]|$)")


def _is_placeholder(value) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip().lower()
    return text in _PLACEHOLDERS or bool(_TEMPLATE_RE.match(text))


def _parse_timestamp(value):
    """ISO-8601 with timezone -> aware datetime, else None."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = dt.datetime.fromisoformat(
            value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None  # naive timestamp: ambiguous, reject
    return parsed


def _check_text(fields, name, errors, *, required=True):
    value = fields.get(name)
    if value is None:
        if required:
            errors.append(f"missing_field:{name}")
        return None
    if not isinstance(value, str):
        errors.append(f"invalid_type:{name}")
        return None
    if not value.strip():
        errors.append(f"whitespace_only:{name}")
        return None
    if _is_placeholder(value):
        errors.append(f"placeholder_value:{name}")
        return None
    return value.strip()


def _check_common(fields, errors):
    event_id = _check_text(fields, "event_id", errors)
    if event_id is not None and not _EVENT_ID_RE.match(event_id):
        errors.append(f"malformed_event_id:{event_id}")
    _check_text(fields, "work_key", errors)
    role = _check_text(fields, "role", errors)
    if role is not None and role not in ROLES:
        errors.append(f"unknown_role:{role}")
    target_files = fields.get("target_files")
    if target_files is None:
        errors.append("missing_field:target_files")
    elif not isinstance(target_files, list):
        errors.append("invalid_type:target_files")
    elif not target_files:
        errors.append("empty_target_files")
    else:
        seen = set()
        for entry in target_files:
            if not isinstance(entry, str) or not entry.strip():
                errors.append("whitespace_only:target_files_entry")
            elif _is_placeholder(entry):
                errors.append(
                    f"placeholder_value:target_files:{entry.strip()}")
            elif entry.strip() in seen:
                errors.append(
                    f"duplicate_target_file:{entry.strip()}")
            else:
                seen.add(entry.strip())
    ttl = fields.get("ttl_deadline")
    if ttl is None:
        errors.append("missing_field:ttl_deadline")
    elif _parse_timestamp(ttl) is None:
        errors.append(f"malformed_timestamp:ttl_deadline={ttl!r}")


def _check_fence_and_duplicate(kind, fields, context, errors):
    if not context:
        return
    current_fence = context.get("current_fence")
    if current_fence is not None:
        fence = fields.get("fence")
        if fence is None:
            errors.append("missing_field:fence")
        elif isinstance(fence, bool) or not isinstance(fence, int):
            errors.append("invalid_type:fence")
        elif fence < current_fence:
            errors.append(
                f"stale_fence:fence={fence}:current={current_fence}")
    for seen in context.get("seen_events") or []:
        if isinstance(seen, dict):
            seen_event, seen_kind = seen.get("event_id"), seen.get(
                "kind")
        else:
            seen_event, seen_kind = seen
        if seen_event == fields.get("event_id") \
                and seen_kind == kind:
            errors.append(
                f"duplicate_event:{kind}:{fields.get('event_id')}")
            break


def _check_done(fields, errors):
    pr = fields.get("pr")
    if pr is None:
        errors.append("missing_field:pr")
    elif isinstance(pr, bool):
        errors.append("invalid_type:pr")
    elif isinstance(pr, int):
        if pr <= 0:
            errors.append(f"invalid_pr:{pr}")
    elif isinstance(pr, str) and _PR_URL_RE.search(pr.strip()):
        pass
    elif isinstance(pr, str) and pr.strip().isdigit() \
            and int(pr.strip()) > 0:
        pass
    else:
        errors.append(f"invalid_pr:{pr!r}")

    head = fields.get("head_sha")
    if head is None:
        errors.append("missing_field:head_sha")
    elif not isinstance(head, str) or not _HEAD_SHA_RE.match(
            head.strip().lower()):
        errors.append(f"malformed_head_sha:{head!r}")

    ci = fields.get("ci")
    if ci is None:
        errors.append("missing_field:ci")
    elif not isinstance(ci, dict):
        errors.append("invalid_type:ci")
    else:
        if ci.get("conclusion") != "success":
            errors.append(
                f"ci_not_success:{ci.get('conclusion')!r}")
        passed, total = ci.get("passed"), ci.get("total")
        if isinstance(passed, bool) or isinstance(total, bool) \
                or not isinstance(passed, int) \
                or not isinstance(total, int) \
                or total <= 0 or passed < 0 or passed > total:
            errors.append(
                f"invalid_ci_counts:passed={passed!r}:total={total!r}")
        elif passed != total:
            errors.append(
                f"ci_checks_incomplete:passed={passed}:total={total}")

    counts = fields.get("test_counts")
    if counts is None:
        errors.append("missing_field:test_counts")
    elif not isinstance(counts, dict) or not counts:
        errors.append("invalid_type:test_counts")
    else:
        for suite, value in counts.items():
            if isinstance(value, dict):
                passed, total = value.get("passed"), value.get(
                    "total")
            else:
                passed, total = value, value
            if isinstance(passed, bool) \
                    or not isinstance(passed, int) \
                    or not isinstance(total, int) \
                    or total <= 0 or passed != total:
                errors.append(
                    f"invalid_test_count:{suite}="
                    f"{passed!r}/{total!r}")

    attempts = fields.get("duplicate_attempts")
    sources = fields.get("duplicate_sources")
    if attempts is None:
        errors.append("missing_field:duplicate_attempts")
    elif isinstance(attempts, bool) \
            or not isinstance(attempts, int) or attempts < 0:
        errors.append(f"invalid_duplicate_attempts:{attempts!r}")
    if sources is None:
        errors.append("missing_field:duplicate_sources")
    elif not isinstance(sources, list) or any(
            not isinstance(s, str) or not s.strip()
            for s in sources):
        errors.append("invalid_type:duplicate_sources")
    if isinstance(attempts, int) and not isinstance(attempts, bool) \
            and isinstance(sources, list):
        if attempts > 0 and not sources:
            errors.append(
                "duplicate_sources_required_when_attempts_positive")
        if attempts == 0 and sources:
            errors.append(
                "duplicate_sources_must_be_empty_when_attempts_zero")

    acceptance = fields.get("acceptance_map")
    if acceptance is None:
        errors.append("missing_field:acceptance_map")
    elif not isinstance(acceptance, dict) or not acceptance:
        errors.append("missing_acceptance_map")
    else:
        for key, value in acceptance.items():
            if not isinstance(value, str) or not value.strip():
                errors.append(f"acceptance_unmapped:{key}")
            elif _is_placeholder(value):
                errors.append(f"placeholder_value:acceptance_map:{key}")

    overhead = fields.get("overhead")
    if overhead is None:
        errors.append("missing_field:overhead")
    elif isinstance(overhead, str):
        # A string overhead is prose/placeholder, not a measurement.
        errors.append(f"overhead_placeholder:{overhead.strip()!r}")
    elif not isinstance(overhead, dict):
        errors.append("invalid_type:overhead")
    else:
        for key in ("latency_ms", "requests", "token_proxy"):
            if key not in overhead:
                errors.append(f"missing_overhead_field:{key}")
                continue
            value = overhead[key]
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)) or value < 0:
                errors.append(f"overhead_unmeasured:{key}={value!r}")

    docs_sync = fields.get("docs_sync")
    if docs_sync is None:
        errors.append("missing_field:docs_sync")
    elif docs_sync not in ("updated", "not_required"):
        errors.append(f"invalid_docs_sync:{docs_sync!r}")
    elif docs_sync == "not_required":
        reason = fields.get("docs_sync_reason")
        if not isinstance(reason, str) or len(reason.strip()) < 20 \
                or len(reason.strip().split()) < 4:
            errors.append(
                "docs_sync_reason_required_when_not_required")


def validate_fields(kind: str, fields, context: dict | None = None
                    ) -> dict:
    """Validate structured ``fields`` for ``kind``; never guesses.

    Returns ``{"valid": bool, "errors": [deterministic codes]}``.
    """
    errors: list[str] = []
    if kind not in KINDS:
        return {"valid": False, "errors": [f"unknown_kind:{kind}"]}
    if not isinstance(fields, dict):
        return {"valid": False, "errors": ["invalid_type:fields"]}
    _check_common(fields, errors)
    if kind == "heartbeat":
        for name in ("progress", "current_step", "evidence",
                     "next_step", "blocker"):
            _check_text(fields, name, errors)
        checkpoint = fields.get("next_checkpoint_at")
        if checkpoint is None:
            errors.append("missing_field:next_checkpoint_at")
        elif _parse_timestamp(checkpoint) is None:
            errors.append(
                "malformed_timestamp:next_checkpoint_at="
                f"{checkpoint!r}")
    elif kind == "blocked":
        for name in ("blocker", "evidence", "impact", "tried",
                     "proposed_solution",
                     "decision_needed_from_lead"):
            _check_text(fields, name, errors)
    elif kind == "done":
        _check_done(fields, errors)
    _check_fence_and_duplicate(kind, fields, context, errors)
    # Deterministic order, duplicates removed.
    return {"valid": not errors,
            "errors": list(dict.fromkeys(errors))}


def validate_done(fields, context: dict | None = None) -> dict:
    """DONE validator: PR/head/CI/test counts/duplicates/acceptance/
    overhead/docs_sync must all be present and non-placeholder."""
    return validate_fields("done", fields, context)


def render_comment(kind: str, fields,
                   context: dict | None = None) -> str:
    """Render a contract comment from structured fields.

    Raises ``ValueError`` carrying the deterministic error codes
    when validation fails; an invalid comment is never rendered.
    """
    result = validate_fields(kind, fields, context)
    if not result["valid"]:
        raise ValueError(
            "invalid_fields:" + ",".join(result["errors"]))
    signature = ROLES[fields["role"]]
    title = {"claim": "CLAIM", "heartbeat": "HEARTBEAT-PROGRESS",
             "blocked": "BLOCKED", "done": "DONE"}[kind]
    lines = [f"[{signature}] {title} — Issue #141", ""]
    lines.append(f"- event_id: `{fields['event_id']}`")
    lines.append(f"- work_key: `{fields['work_key']}`")
    lines.append("- target_files: ["
                 + ", ".join(f"`{p}`" for p in fields["target_files"])
                 + "]")
    lines.append(f"- ttl_deadline: `{fields['ttl_deadline']}`")
    if fields.get("fence") is not None:
        lines.append(f"- fence: {fields['fence']}")
    if kind == "heartbeat":
        for name in ("progress", "current_step", "evidence",
                     "next_step", "next_checkpoint_at", "blocker"):
            lines.append(f"- {name}: {fields[name]}")
    elif kind == "blocked":
        for name in ("blocker", "evidence", "impact", "tried",
                     "proposed_solution",
                     "decision_needed_from_lead"):
            lines.append(f"- {name}: {fields[name]}")
    elif kind == "done":
        pr = fields["pr"]
        lines.append(f"- pr: {pr if isinstance(pr, str) else '#'+str(pr)}")
        lines.append(f"- head_sha: `{fields['head_sha']}`")
        ci = fields["ci"]
        lines.append(f"- ci: {ci['conclusion']} "
                     f"{ci['passed']}/{ci['total']}")
        lines.append("- test_counts: " + json.dumps(
            fields["test_counts"], ensure_ascii=False, sort_keys=True))
        lines.append("- duplicate_attempts: "
                     f"{fields['duplicate_attempts']}")
        lines.append("- duplicate_sources: "
                     f"{fields['duplicate_sources']}")
        lines.append("- acceptance_map:")
        for key in sorted(fields["acceptance_map"]):
            lines.append(f"  - {key}: {fields['acceptance_map'][key]}")
        lines.append("- overhead: " + json.dumps(
            fields["overhead"], ensure_ascii=False, sort_keys=True))
        lines.append(f"- docs_sync: {fields['docs_sync']}")
        if fields.get("docs_sync_reason"):
            lines.append("- docs_sync_reason: "
                         f"{fields['docs_sync_reason']}")
    return "\n".join(lines) + "\n"


def _valid_fixture(kind: str) -> dict:
    fields = {
        "event_id": "platform-p2-canonical-helper-done-validator"
                    "-20261224-1922",
        "work_key": "platform:p2:canonical-helper-done-validator:v1",
        "role": "platform",
        "target_files": ["tools/lead_automation/agent_helper.py",
                         "tools/lead_automation/test_agent_helper.py",
                         "docs/agents/canonical-helper.md"],
        "ttl_deadline": "2026-12-24T22:30:00+07:00",
    }
    if kind == "heartbeat":
        fields.update({
            "progress": "agent_helper.py written, tests running",
            "current_step": "fault-injection tests",
            "evidence": "local unittest output",
            "next_step": "open PR and wait for exact-head CI",
            "next_checkpoint_at": "2026-12-24T20:00:00+07:00",
            "blocker": "none",
        })
    elif kind == "blocked":
        fields.update({
            "blocker": "checkout blocked by system safeguard",
            "evidence": "execution-risk flag on local checkout",
            "impact": "cannot run tests locally",
            "tried": "read-only Composio checks",
            "proposed_solution": "API/CI-first route",
            "decision_needed_from_lead": "approve API/CI-first",
        })
    elif kind == "done":
        fields.update({
            "pr": 191, "head_sha": "f78339e",
            "ci": {"conclusion": "success", "passed": 5, "total": 5},
            "test_counts": {"test_agent_helper": 30},
            "duplicate_attempts": 0, "duplicate_sources": [],
            "acceptance_map": {"1": "CLAIM rendered from fields",
                               "4": "fault-injection tests pass"},
            "overhead": {"latency_ms": 1.0, "requests": 0,
                         "token_proxy": 0},
            "docs_sync": "updated",
        })
    return fields


def dry_run() -> dict:
    """Replay: valid renders for every kind + fault injections."""
    rendered = {kind: render_comment(kind, _valid_fixture(kind))
                .splitlines()[0] for kind in KINDS}
    faults = {}
    bad = _valid_fixture("done")
    bad.pop("acceptance_map")
    faults["done_missing_acceptance"] = validate_done(bad)["errors"]
    bad = _valid_fixture("done")
    bad["overhead"] = "TBD"
    faults["overhead_placeholder"] = validate_done(bad)["errors"]
    bad = _valid_fixture("heartbeat")
    bad["progress"] = "   "
    faults["empty_heartbeat"] = validate_fields(
        "heartbeat", bad)["errors"]
    bad = _valid_fixture("claim")
    bad["ttl_deadline"] = "tomorrow"
    faults["malformed_timestamp"] = validate_fields(
        "claim", bad)["errors"]
    bad = _valid_fixture("claim")
    bad["fence"] = 1
    faults["stale_fence"] = validate_fields(
        "claim", bad, {"current_fence": 2})["errors"]
    faults["duplicate_event"] = validate_fields(
        "claim", _valid_fixture("claim"),
        {"seen_events": [(_valid_fixture("claim")["event_id"],
                          "claim")]})["errors"]
    return {"ok": all(faults.values()), "rendered": rendered,
            "fault_injections": faults, "network_requests": 0}


def benchmark(rounds: int = 1000) -> dict:
    fields = _valid_fixture("done")
    start = time.perf_counter()
    for _ in range(rounds):
        validate_done(fields)
    elapsed_ms = (time.perf_counter() - start) * 1000
    return {"rounds": rounds,
            "average_overhead_ms": round(elapsed_ms / rounds, 4),
            "network_requests": 0}


def checksum() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true",
                        help="valid renders + fault-injection replay")
    parser.add_argument("--benchmark", action="store_true")
    parser.add_argument("--checksum", action="store_true")
    parser.add_argument("--input", metavar="JSON",
                        help="file with {kind, fields, context?}; "
                             "prints the rendered comment")
    args = parser.parse_args()
    if args.dry_run:
        print(json.dumps(dry_run(), ensure_ascii=False, indent=2))
        return 0
    if args.benchmark:
        print(json.dumps(benchmark(), ensure_ascii=False))
        return 0
    if args.checksum:
        print(checksum())
        return 0
    if args.input:
        payload = json.loads(Path(args.input).read_text(
            encoding="utf-8"))
        try:
            print(render_comment(payload["kind"], payload["fields"],
                                 payload.get("context")), end="")
        except (KeyError, ValueError) as exc:
            print(json.dumps({"valid": False, "error": str(exc)}))
            return 1
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
