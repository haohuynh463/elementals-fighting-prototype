# Docs-sync gate (`tools/docs_sync/`)

CI/script gate that keeps documentation in sync with code changes
(Issue #90). The checker verifies only the **presence** of the corresponding
documentation files in the PR diff and of a machine-readable `docs_sync`
field in the PR body. It never judges whether the documentation content is
correct — that stays with reviewers/QA.

## PR body contract

Every PR body must contain exactly one of these lines:

```text
docs_sync: updated
```

or

```text
docs_sync: not_required
docs_sync_reason: <specific reason, at least 20 chars / 4 words>
```

- Missing field, an invalid value, or conflicting `docs_sync` lines: FAIL.
- `not_required` without a reason, or with an empty/placeholder/too-short
  reason (`todo`, `n/a`, `...`, ...): FAIL.
- `updated` but no documentation file (`*.md`) in the diff: FAIL.
- `updated` but the corresponding documentation for a triggered group is
  missing: FAIL, naming the group, the triggering files, and the missing
  documentation.

## Mapping table (changed files -> required documentation)

`any-of` = at least one of the listed files must change. `all-of` = every
listed set must be satisfied. This table mirrors `RULES` in
`check_docs_sync.py`; keep both in sync (changing one without the other is
itself a `ci_build_tools` change and needs this README updated).

| Group | Triggering changed files | Required documentation |
| --- | --- | --- |
| `gameplay` | `scripts/**`, `scenes/**`, `*.tscn`, `project.godot` | any-of: `README.md`, `docs/BALANCE.md` |
| `character_asset` | `assets/**`, `assets.tar.gz.b64`, `characters/**`, `icon.svg`, image/audio/font files (`*.png`, `*.jpg`, `*.jpeg`, `*.webp`, `*.wav`, `*.ogg`, `*.mp3`, `*.ttf`, `*.otf`) | any-of: `ROSTER.md`, `CREDITS.md` |
| `ci_build_tools` | `.github/workflows/**`, `tools/**` (except `tools/**/README.md`), `tests/**`, `export_presets.cfg` | any-of: `README.md`, `tools/**/README.md` (technical README). Also update `docs/ROADMAP.md` when the change alters a gate/plan — the checker cannot detect intent from paths, so ROADMAP is reviewer-enforced for this group, not mandatory, to avoid false positives |
| `process` | `AGENTS.md`, `CONTRIBUTING.md`, `.github/pull_request_template.md`, `orchestrator/**` (except `orchestrator/README.md`), `hooks/**` | all-of: (any-of: `AGENTS.md`, `CONTRIBUTING.md`) AND `docs/ROADMAP.md` |
| `plan` | `docs/ROADMAP.md`, `docs/PLAN*.md` | any-of: `docs/ROADMAP.md` (a ROADMAP change satisfies itself) |

If a diff triggers several groups, every group's documentation must be
present (or use `not_required` with a specific reason).

## Exceptions (avoiding false positives)

- Docs-only PRs (e.g. only `README.md`, `docs/BALANCE.md`, `ROSTER.md`)
  PASS with `docs_sync: updated`.
- Small code / refactor / test-only changes may use
  `docs_sync: not_required` with a specific `docs_sync_reason:`.
- Files with no mapping never FAIL just for being unknown; only the
  `docs_sync` field rules apply to them.
- Screenshots under `docs/**` or `.github/**` are not game assets and do
  not trigger `character_asset`.
- A tool's own `tools/**/README.md` is documentation, not a trigger.
- Process docs are the one deliberate exception to "docs-only passes":
  changing `AGENTS.md`/`CONTRIBUTING.md` alone FAILs until
  `docs/ROADMAP.md` is also updated (or `not_required` with a specific
  reason, e.g. a typo fix), because process/role changes must be reflected
  in the roadmap.

## Running locally

```bash
# Fixture / changed-file list + PR body file:
printf 'scripts/main.gd\nREADME.md\n' > /tmp/changed.txt
printf 'docs_sync: updated\n' > /tmp/pr_body.md
python3 tools/docs_sync/check_docs_sync.py \
  --changed-files-file /tmp/changed.txt \
  --pr-body-file /tmp/pr_body.md

# Inline variant:
python3 tools/docs_sync/check_docs_sync.py \
  --changed-file scripts/main.gd \
  --pr-body 'docs_sync: not_required
docs_sync_reason: small refactor only, no behavior or interface change'

# Unit test matrix:
python3 -m unittest discover -s tools/docs_sync -p 'test_*.py' -v
```

Exit codes: `0` PASS, `1` gate FAIL, `2` usage/input error.

## GitHub Actions (`.github/workflows/docs-sync.yml`)

- `pull_request`: runs the unit test matrix, then the gate on the real
  base...head diff (`git diff --name-only <base>...<head>`) with the PR
  body passed via an environment variable (`--pr-body-env`), never
  interpolated into a shell script. No secret/token beyond the default
  minimal `permissions: contents: read`.
- `push` to `main`: runs only the unit/self-test matrix. The PR-body gate
  is not applied to merge commits, to avoid false positives.
