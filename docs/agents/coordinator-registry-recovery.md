# Coordinator + registry recovery contract (Issue #315)

## Why

On 2026-12-28 the Lead-machine sync of
`tools/lead_automation/lead_automation.py` (133354 bytes) was blocked:
Composio `GITHUB_GET_REPOSITORY_CONTENT` returns only `data_preview`
with truncated base64 content for a blob this large. A preview must
never be assembled or written as the file.

Proven exact-bytes path (Dev-Platform, main `6f882b3`):
`GITHUB_GET_RAW_REPOSITORY_CONTENT` returns a short-lived signed URL;
downloading it promptly yielded exactly 133354 bytes, sha256
`b0b53ab40e661d2938a648bd5e949fa17f0bdabb724027151c2495155d6b276a`,
matching the sync manifest. Signed URLs are never republished.

`tools/lead_automation/chunked_sync.py` is the fail-closed core for
every sync path (single raw download or chunked): preview rejection,
per-chunk index/offset/length/sha256, whole-file bytes+sha256,
bounded resume/retry, zero writes on any mismatch.

## Coordinator publish requirement

The real coordinator (stage2-workorder) module is not in this repo
and not in the Dev-Platform workspace; it lives on the Lead machine.
Team tooling must be downloadable from Git for the whole team, so
Lead must publish the coordinator source into this repo (suggested:
`tools/lead_automation/coordinator.py`) through a normal PR + QA
verdict, after which it joins the sync manifest coverage.

Until then, `chunked_sync.validate_coordinator_contract` defines the
interface a published coordinator must expose: `assign`,
`publish_status`, `emit_token`, `registry_checkpoint` (all callable).

## Registry recovery procedure (seq 2247 / checkpoint 2248)

STATUS #15 published seq is 2247; the Lead registry checkpoint is
2248, reserved by an assign that died before publish (inbox #259 was
locked). `chunked_sync.recovery_next_seq` is the pure contract:

- checkpoint == published: next seq is published + 1;
- checkpoint == published + 1 and the registry proves the reserved
  seq was never published: recover at checkpoint + 1 (2249), never
  re-publish 2248; the following assign is 2250;
- any other state (gap > 1, checkpoint behind published, unproven
  gap, bool/non-int): fail closed, zero writes, escalate to Lead.

Real STATUS update + token `f` emission + Flex ACCEPT require the
Lead-machine coordinator/registry (or its published successor) to run
the assign; no role edits STATUS by hand or fakes a Flex canary.


Preview validation in `chunked_sync.reject_preview` is iterative
with depth/node bounds and ancestor cycle detection, so cyclic or
deeply nested payloads (including inside a manifest) fail closed
with `ChunkedSyncError` instead of `RecursionError`.

## Published coordinator (2026-12-28)

`tools/lead_automation/coordinator.py` now publishes the coordinator
into this repo: durable atomic registry (tmp + fsync + rename + dir
fsync, sha256 checksum, corrupt/duplicate-key fail-closed), reserve-
before-publish assign with proven-gap recovery (2247/2248 -> 2249,
then 2250), idempotent publish/token emission, legacy-inbox and
stale-pointer refusal before any write, and inbox rotation with a
single winning successor per generation. It joins exact-bytes sync
coverage like the other `tools/lead_automation/` modules; sync via
raw/chunked exact bytes and verify sha256 before use. The Lead-machine
registry state itself is not in Git (no secrets, no live checkpoint
bytes); Lead migrates by seeding `published_seq` from fresh STATUS.

QA FAIL fix (PR #325 exact-head `4d8077a`): wrong-typed
role/phase/event values raise `CoordinatorError` (never a bare
`TypeError` from a membership test); `_validate_state` enforces
unique `reserved_seq`, published expectations at or below
`published_seq`, and tokens naming an existing same-role expectation
with `seq == reserved_seq <= checkpoint_seq`; a new `assign` must
target the canonical inbox issue currently in the registry, so after
`rotate_inbox` the rotated-away inbox is refused pre-write even with
no generation or with the current generation. All three groups have
zero-write regression tests in `test_coordinator.py`.
