#!/usr/bin/env python3
"""Docs-sync gate for pull requests (Issue #90).

Checks only the *presence* of documentation files in the PR diff and of a
machine-readable ``docs_sync`` field in the PR body. It never judges whether
the documentation content is correct; that stays with reviewers/QA.

Usage (local, fixture based)::

    python3 tools/docs_sync/check_docs_sync.py \
        --changed-files-file changed.txt \
        --pr-body-file pr_body.md

    # or inline:
    python3 tools/docs_sync/check_docs_sync.py \
        --changed-file scripts/main.gd --changed-file README.md \
        --pr-body $'docs_sync: updated'

In GitHub Actions the workflow writes the base...head diff to a file and
passes the PR body through an environment variable (``--pr-body-env``) so the
body is never interpolated into a shell script.

Exit codes: 0 = PASS, 1 = FAIL (gate), 2 = usage/input error.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import sys
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Mapping table: changed files -> documentation that must change with them.
#
# ``triggers`` are fnmatch patterns (``*`` also matches ``/`` here, so
# ``scripts/*`` covers nested paths). ``doc_requirements`` is a list of
# any-of sets; ALL sets must be satisfied (all-of between sets, any-of
# inside a set). A requirement entry may itself be a pattern, e.g.
# ``tools/*/README.md``.
#
# Keep this table in sync with tools/docs_sync/README.md.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    name: str
    description: str
    triggers: tuple[str, ...]
    doc_requirements: tuple[tuple[str, ...], ...]
    # Files matching these patterns never trigger this rule (e.g. the
    # documentation files themselves, so a docs-only PR stays PASS).
    trigger_exclusions: tuple[str, ...] = ()


RULES: tuple[Rule, ...] = (
    Rule(
        name="gameplay",
        description="gameplay / controls / scenes / input",
        triggers=(
            "scripts/*",
            "scenes/*",
            "*.tscn",
            "project.godot",
        ),
        # any-of: README.md OR docs/BALANCE.md
        doc_requirements=(("README.md", "docs/BALANCE.md"),),
    ),
    Rule(
        name="character_asset",
        description="character / asset / license",
        triggers=(
            "assets/*",
            "assets.tar.gz.b64",
            "characters/*",
            "icon.svg",
            "*.png",
            "*.jpg",
            "*.jpeg",
            "*.webp",
            "*.wav",
            "*.ogg",
            "*.mp3",
            "*.ttf",
            "*.otf",
        ),
        # any-of: ROSTER.md OR CREDITS.md
        doc_requirements=(("ROSTER.md", "CREDITS.md"),),
        # Screenshots that only illustrate documentation are not game assets.
        trigger_exclusions=("docs/*", ".github/*"),
    ),
    Rule(
        name="ci_build_tools",
        description="CI / build / test / tools / export",
        triggers=(
            ".github/workflows/*",
            "tools/*",
            "tests/*",
            "export_presets.cfg",
        ),
        # any-of: README.md OR tools/**/README.md (technical README).
        # docs/ROADMAP.md is expected *in addition* when the change alters
        # a gate/plan, but the checker cannot detect intent from paths, so
        # it is not mandatory here (avoids false positives); reviewers
        # enforce that part. See tools/docs_sync/README.md.
        doc_requirements=(("README.md", "tools/*/README.md"),),
        # A tool's own README is documentation, not a trigger.
        trigger_exclusions=("tools/*/README.md",),
    ),
    Rule(
        name="process",
        description="process / roles / CLAIM / bell / hook / daemon",
        triggers=(
            "AGENTS.md",
            "CONTRIBUTING.md",
            ".github/pull_request_template.md",
            "orchestrator/*",
            "hooks/*",
        ),
        # all-of: (AGENTS.md OR CONTRIBUTING.md) AND docs/ROADMAP.md
        doc_requirements=(
            ("AGENTS.md", "CONTRIBUTING.md"),
            ("docs/ROADMAP.md",),
        ),
        trigger_exclusions=("orchestrator/README.md",),
    ),
    Rule(
        name="plan",
        description="plan / phase / decision",
        triggers=(
            "docs/ROADMAP.md",
            "docs/PLAN*.md",
        ),
        # any-of: docs/ROADMAP.md (a ROADMAP change satisfies itself)
        doc_requirements=(("docs/ROADMAP.md",),),
    ),
)

# Any Markdown file counts as "documentation changed" for the
# docs_sync: updated sanity check.
DOC_PATTERNS: tuple[str, ...] = ("*.md",)

MIN_REASON_CHARS = 20
MIN_REASON_WORDS = 4
PLACEHOLDER_REASONS = {
    "",
    "-",
    "...",
    "n/a",
    "na",
    "none",
    "no",
    "todo",
    "tbd",
    "xxx",
    "placeholder",
    "not required",
    "khong can",
    "không cần",
    "ly do",
    "lý do",
}

DOCS_SYNC_RE = re.compile(r"^docs_sync:\s*(\S+)\s*$")
DOCS_SYNC_REASON_RE = re.compile(r"^docs_sync_reason:\s*(.*?)\s*$")


def _matches(path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(path, pat) for pat in patterns)


def normalize(path: str) -> str:
    path = path.strip().strip('"').strip("'")
    while path.startswith("./"):
        path = path[2:]
    return path


@dataclass
class GroupResult:
    rule: Rule
    triggering_files: list[str] = field(default_factory=list)
    missing: list[tuple[str, ...]] = field(default_factory=list)

    @property
    def satisfied(self) -> bool:
        return not self.missing


@dataclass
class CheckResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    groups: list[GroupResult] = field(default_factory=list)
    docs_sync: str | None = None


def parse_pr_body(body: str) -> tuple[str | None, str | None, list[str]]:
    """Return (docs_sync value, reason, errors)."""
    values: list[str] = []
    reasons: list[str] = []
    for raw_line in (body or "").splitlines():
        line = raw_line.strip().strip("`").strip()
        m = DOCS_SYNC_RE.match(line)
        if m:
            values.append(m.group(1))
            continue
        m = DOCS_SYNC_REASON_RE.match(line)
        if m:
            reasons.append(m.group(1).strip())

    errors: list[str] = []
    if not values:
        errors.append(
            "PR body is missing the required one-line field "
            "`docs_sync: updated` or `docs_sync: not_required`."
        )
        return None, None, errors
    distinct = sorted(set(values))
    if len(distinct) > 1:
        errors.append(
            "PR body has conflicting docs_sync values: "
            + ", ".join(distinct)
            + "; keep exactly one."
        )
        return None, None, errors
    value = distinct[0]
    if value not in ("updated", "not_required"):
        errors.append(
            f"Invalid docs_sync value {value!r}; expected exactly "
            "`docs_sync: updated` or `docs_sync: not_required`."
        )
        return None, None, errors
    reason = reasons[0] if reasons else None
    return value, reason, errors


def reason_is_valid(reason: str | None) -> tuple[bool, str]:
    if reason is None or not reason.strip():
        return False, "missing `docs_sync_reason: ...` line"
    text = reason.strip().strip("`").strip()
    if text.lower() in PLACEHOLDER_REASONS:
        return False, f"docs_sync_reason is a placeholder: {text!r}"
    if len(text) < MIN_REASON_CHARS or len(text.split()) < MIN_REASON_WORDS:
        return False, (
            "docs_sync_reason is too short to be specific "
            f"(need >= {MIN_REASON_CHARS} chars and >= {MIN_REASON_WORDS} "
            f"words): {text!r}"
        )
    if not any(ch.isalnum() for ch in text):
        return False, f"docs_sync_reason has no meaningful text: {text!r}"
    return True, ""


def evaluate(changed_files: list[str], pr_body: str) -> CheckResult:
    files = [normalize(f) for f in changed_files if normalize(f)]
    result = CheckResult(ok=True)

    docs_sync, reason, errors = parse_pr_body(pr_body)
    result.docs_sync = docs_sync
    if errors:
        result.ok = False
        result.errors.extend(errors)
        return result

    # Which rule groups does this diff trigger, and are their docs present?
    for rule in RULES:
        triggering = [
            f
            for f in files
            if _matches(f, rule.triggers)
            and not _matches(f, rule.trigger_exclusions)
        ]
        if not triggering:
            continue
        group = GroupResult(rule=rule, triggering_files=triggering)
        for requirement in rule.doc_requirements:
            if not any(_matches(f, requirement) for f in files):
                group.missing.append(requirement)
        result.groups.append(group)

    docs_changed = [f for f in files if _matches(f, DOC_PATTERNS)]

    if docs_sync == "not_required":
        valid, why = reason_is_valid(reason)
        if not valid:
            result.ok = False
            result.errors.append(
                "`docs_sync: not_required` requires a specific reason: "
                + why
                + "."
            )
        else:
            result.notes.append(
                "docs_sync: not_required accepted with reason: " + str(reason)
            )
        return result

    # docs_sync == "updated"
    if not docs_changed:
        result.ok = False
        result.errors.append(
            "`docs_sync: updated` but no documentation file (*.md) is in "
            "the diff; update the corresponding docs or use "
            "`docs_sync: not_required` with a specific reason."
        )
    for group in result.groups:
        if group.satisfied:
            continue
        result.ok = False
        for requirement in group.missing:
            result.errors.append(
                f"[{group.rule.name}] {group.rule.description}: changed "
                f"{', '.join(group.triggering_files)} but missing "
                "corresponding documentation (any of: "
                + ", ".join(requirement)
                + "). Update it, or use `docs_sync: not_required` with a "
                "specific `docs_sync_reason:`."
            )
    if result.ok:
        if result.groups:
            result.notes.append(
                "All triggered groups have their corresponding docs: "
                + ", ".join(g.rule.name for g in result.groups)
                + "."
            )
        else:
            result.notes.append(
                "No mapped group triggered and documentation changed "
                f"({', '.join(docs_changed)}); docs-only / unmapped diff."
            )
    return result


def format_report(result: CheckResult, changed_files: list[str]) -> str:
    lines = ["[docs-sync] changed files:"]
    lines += [f"  - {f}" for f in changed_files] or ["  (none)"]
    lines.append(f"[docs-sync] docs_sync field: {result.docs_sync!r}")
    for group in result.groups:
        status = "OK" if group.satisfied else "MISSING DOCS"
        lines.append(
            f"[docs-sync] group {group.rule.name} ({status}): "
            + ", ".join(group.triggering_files)
        )
    for note in result.notes:
        lines.append(f"[docs-sync] {note}")
    for error in result.errors:
        lines.append(f"[docs-sync] FAIL: {error}")
    lines.append("[docs-sync] PASS" if result.ok else "[docs-sync] FAIL")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Docs-sync gate: changed files + PR body -> PASS/FAIL."
    )
    parser.add_argument(
        "--changed-files-file",
        help="File with one changed path per line ('-' for stdin).",
    )
    parser.add_argument(
        "--changed-file",
        action="append",
        default=[],
        help="One changed path; repeatable.",
    )
    parser.add_argument("--pr-body-file", help="File containing the PR body.")
    parser.add_argument("--pr-body", help="PR body text.")
    parser.add_argument(
        "--pr-body-env",
        help="Name of an environment variable holding the PR body "
        "(used by GitHub Actions to avoid shell interpolation).",
    )
    args = parser.parse_args(argv)

    changed: list[str] = list(args.changed_file)
    if args.changed_files_file:
        try:
            if args.changed_files_file == "-":
                text = sys.stdin.read()
            else:
                with open(args.changed_files_file, encoding="utf-8") as fh:
                    text = fh.read()
        except OSError as exc:
            print(f"[docs-sync] cannot read changed-files file: {exc}")
            return 2
        changed += [line for line in text.splitlines() if line.strip()]
    if not changed:
        print(
            "[docs-sync] no changed files given; pass --changed-files-file "
            "or --changed-file."
        )
        return 2
    changed = [normalize(f) for f in changed if normalize(f)]

    if args.pr_body_file:
        try:
            with open(args.pr_body_file, encoding="utf-8") as fh:
                body = fh.read()
        except OSError as exc:
            print(f"[docs-sync] cannot read PR body file: {exc}")
            return 2
    elif args.pr_body_env:
        body = os.environ.get(args.pr_body_env, "")
    elif args.pr_body is not None:
        body = args.pr_body
    else:
        print(
            "[docs-sync] no PR body given; pass --pr-body-file, --pr-body, "
            "or --pr-body-env."
        )
        return 2

    result = evaluate(changed, body)
    print(format_report(result, changed))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
