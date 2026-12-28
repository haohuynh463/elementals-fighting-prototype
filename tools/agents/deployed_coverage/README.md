# Deployed-coverage audit validator (Issue #141)

Fail-closed gate for the deployed-sync manifest. The canonical manifest
(PR #242) currently covers only `agent_bell` and `lead_automation`;
`watchdog`, `coordinator`, `stale`, `lifecycle`, `trace`, and
`infra_progress` were still `not_covered`. Nobody may claim full deployed
coverage until this validator passes against the current `main`.

## Run

```bash
python3 tools/agents/deployed_coverage/validate_deployed_coverage.py \
  --manifest <manifest.json> --main-sha <current main 40-hex> \
  [--expected <expected-sha256.json>] [--check-deployed-files]
python3 tools/agents/deployed_coverage/test_validate_deployed_coverage.py
```

Output is one JSON object: `{"ok": bool, "errors": [...], ...}`.
Exit codes: `0` valid, `1` validation errors, `2` unreadable/corrupt input
or bad CLI values.

## Manifest contract

- Top level: exactly `schema_version` (int `1`, bool/float/str rejected),
  `main_sha` (40 hex, must equal `--main-sha` or `main_stale`), `tools`
  (list). Unknown/missing keys fail.
- Each tool entry: exactly `name`, `canonical_path`, `deployed_path`
  (non-empty string), `sha256` (64 hex), `status` (must be `covered`).
  `canonical_path` is locked to its exact tool: a repo-relative
  `tools/.../<file>.py` path (at least three segments, no
  traversal/absolute/backslash/percent-encoding) whose directory segment
  or file stem is exactly the tool name -- substring segments
  (`xwatchdogx/`), fake paths (`fake/<tool>.txt`), bare names
  (`agent_bell`) and another tool's directory/stem all fail as
  `invalid_canonical_path:<tool>`. Control/format characters anywhere in
  the path (DEL, zero-width space/joiner, BOM, bidi controls, line/
  paragraph separators) also fail; strict hex formats for `sha256` /
  `main_sha` reject trailing whitespace/newlines, and deeply nested JSON
  fails closed with exit `2` instead of recursing.
- Required tools, each exactly once, no extras: `agent_bell`,
  `lead_automation`, `watchdog`, `coordinator`, `stale`, `lifecycle`,
  `trace`, `infra_progress`.
- `--expected` maps tool name -> expected sha256; a differing manifest
  checksum fails as `checksum_mismatch:<tool>`.
  The `--expected` file must contain a JSON object; a non-object top level
  (number, boolean, string, array, or null) fails closed with exit `2`
  and error `expected_not_object`.
- `--check-deployed-files` hashes each `deployed_path` on this machine
  (off by default; deployed paths are per-machine) and additionally
  rejects two tools resolving to the same real file: `./`/`../` aliases,
  symlinks and hardlinks (same resolved path or same `(st_dev, st_ino)`)
  fail as `duplicate_deployed_file:<tool>:<first-tool>`, so one file
  cannot masquerade as all eight tools.
- Corrupt JSON, duplicate keys, and `NaN`/`Infinity` constants fail closed
  with exit `2`.

See `docs/agents/deployed-coverage-audit.md` for the enforcement point,
owner, expiry/review, and bootstrap-sync wiring plan.

CI gate note: PR body must carry the `docs_sync: updated` line for the docs-sync workflow.
