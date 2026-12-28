# Deployed-coverage audit — enforcement (Issue #141)

## Why

The canonical deployed-sync manifest (PR #242, head `64848f7` at assignment
time) covers only `agent_bell` and `lead_automation`. The remaining agent
tools — `watchdog`, `coordinator`, `stale`, `lifecycle`, `trace`,
`infra_progress` — were `not_covered`, so a green bootstrap sync did not
prove the deployed copies of those tools matched `main`. This audit closes
that gap with a fail-closed validator instead of a prose claim.

## Enforcement point

- Validator: `tools/agents/deployed_coverage/validate_deployed_coverage.py`
  (tests: `test_validate_deployed_coverage.py`, 33 fault-injection cases).
- Gate rule: a deployed-coverage claim is only valid when the validator
  exits `0` against the manifest and the current `main` sha. Any
  `not_covered`/`missing_tool`/`duplicate_tool`/`unknown_tool`/
  `invalid_sha256`/`checksum_mismatch`/`main_stale`/corrupt-input result
  exits non-zero with a machine-readable JSON `errors` list. Canonical
  paths are locked to their exact tool (directory segment or file stem
  under `tools/.../<file>.py`; substring/fake/bare-name paths and
  control/format characters such as DEL or zero-width space fail), and
  `--check-deployed-files` rejects alias/symlink/hardlink duplicates of
  one real deployed file (`duplicate_deployed_file`).
  A `--expected` file whose top level is not a JSON object (number,
  boolean, string, array, or null) fails closed with exit `2` and error
  `expected_not_object`.
- This PR deliberately does **not** edit PR #242's files, so its exact head
  awaiting QA re-verdict does not change.

## Wiring into bootstrap sync (after QA PASS on PR #242)

1. Once PR #242 merges, extend its canonical manifest with the six
   remaining tools (`status: covered`, canonical/deployed paths, sha256,
   `main_sha`).
2. `bootstrap_sync.py` (or its successor entry point) runs the validator
   with `--manifest <canonical manifest> --main-sha <main head>` before
   reporting `verified`/`synced`; a non-zero exit is `BLOCKED`, never a
   partial sync claim. That wiring is a separate Lead-assigned event after
   the QA verdict, not part of this PR.
3. Each role still reports only its own sync result with sha256 evidence;
   the validator passing on one machine does not certify another role.

## Owner / expiry / review

- Owner: Dev-Platform (validator + wiring); QA owns the independent
  verdict; Lead owns the merge and the wiring assignment.
- Expiry: this gate is reviewed when the pilot gate (20 consecutive
  production assignments) is re-evaluated, or sooner if the manifest schema
  changes; a schema change bumps `schema_version` and updates the
  fault-injection tests in the same PR.
- Residual: until the wiring step lands, coverage is enforced by running
  the validator manually/CI on the manifest — the validator alone does not
  sync anything and does not declare process/pilot success.
