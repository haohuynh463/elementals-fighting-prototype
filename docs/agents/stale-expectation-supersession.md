# Stale expectation supersession / tombstone (Issue #141)

## Evidence / root cause

On 2026-12-25 a manual watchdog expectation
`qa-reverdict-preview-capture-yavg-20261225-1902` remained in the Lead
registry until 23:21+07, although the work had been replaced by the
exact-head event `qa-reverdict-pr221-4aa838b-20261225-2010`, which
completed at 20:25:27+07 (post-merge complete 20:35:31+07). Lead had to
complete the stale expectation by hand at 23:21:53+07 (`cleared=1`) to
avoid a false deadline/verdict alert at 23:44+07.

Root cause: supersession existed only as prompt/work-order convention.
The manual registry had no machine-enforced `superseded_by` link with
expected `work_key`/`head`, so a replacement DONE/verdict could not
close the old expectation by itself, and nothing distinguished a stale
expectation from a genuinely silent worker at scan time.

## Owner and enforcement point

- Owner: Dev-Platform (module + tests), Lead (running watchdog registry
  integration and sync), QA (independent exact-head verdict).
- Canonical code: `tools/lead_automation/expectation_supersession.py`,
  beside `tools/lead_automation/watchdog.py`.
- CI enforcement: `.github/workflows/lead-automation.yml` runs
  `tools.lead_automation.test_expectation_supersession` and the module
  `--dry-run`/`--checksum` replay on every PR/push touching
  `tools/lead_automation/**`.
- Runtime enforcement (Lead watchdog, after merge + sync): call
  `declare_supersession` when an ASSIGN/AMEND replaces a manual/queued
  expectation, `complete_event` on DONE/verdict complete or fail, and
  `due_alerts` on each scan; persist the registry JSON atomically with
  `save_registry`/`load_registry`.

## Semantics

- Pending expectation records `superseded_by`, `expected_work_key`,
  `expected_head`, `deadline`, `source` (manual/queued/replacement).
- Replacement `complete` with matching work_key and exact head
  tombstones the old expectation exactly once, in the same call;
  declaring supersession after the replacement already completed
  tombstones immediately.
- Replacement FAIL, not-yet-completed, or complete with a different
  work_key/head never tombstones the old expectation.
- Expected identity is mandatory and fail-closed (QA FAIL exact-head
  `bb8a9bc`): `declare_supersession` refuses a missing/blank expected
  `work_key` or `head`, and a restored registry carrying null expected
  identity never matches any completing identity. Registry
  `version`/`last_status_seq` booleans are rejected, and `due_alerts`
  compares ISO-8601 instants across offsets (naive values rejected).
- Stale STATUS (`status_seq` below the registry watermark),
  re-registration of a terminal event_id, duplicate completes and
  duplicate alerts are blocked; terminal states never resurrect,
  including after registry snapshot/restore or a lost-registry reload.
- A genuinely silent worker (pending, past deadline, not superseded by
  a completed replacement) still alerts exactly once at its deadline.

## Fault-injection coverage

`tools/lead_automation/test_expectation_supersession.py` covers:
manual replaced by exact-head complete; replacement FAIL; replacement
not completed; different work_key/head; stale STATUS seq; duplicate
complete/alert; registry lost/restored; declare-after-complete;
silent worker alerts at deadline; terminal re-register blocked;
declare without expected identity (exact QA case) plus null-identity
restored registry; bool version/seq; mixed-offset deadline.
The `--dry-run` replay reproduces the 2026-12-25 evidence scenario and
asserts the old expectation is tombstoned with no alert at 23:44+07.

## Status / honesty gate

Advisory until all of: QA PASS exact-head, Lead merge to `main` with
SHA, sync/checksum of the running Lead watchdog copy, and real-path
evidence that a superseded manual expectation closes itself without
manual cleanup. No production deploy/cutover, secret or permission
change is part of this slice; process FAIL / pilot FAIL / breaker gate
remain open.

Checkpoint: PR opened before 2026-12-26T00:30+07:00; DONE/BLOCKED before 2026-12-26T02:30+07:00.

## Stale-CLAIM gate relation (2026-12-26)

Supersession (this doc) closes an expectation replaced by a
completed exact-head replacement. The complementary failure — a
CLAIM/heartbeat whose run simply stops, with no replacement — is
handled by `tools/agent_observability/stale_gate.py` (Lead ASSIGN
8078987362, QA matrix SG-1..SG-13): stale >300s -> ping1 ->
ping2 -> escalate Lead + exactly-one takeover under a new
fence; fallback dedupe must not exit silently on a stale CLAIM.
A takeover supersedes the old fence; old-fence DONE/verdict
writes are rejected, so a revived old worker cannot resurrect
the superseded expectation. Advisory until QA PASS exact-head,
Lead merge, deployed sync/checksum and real-path evidence.
