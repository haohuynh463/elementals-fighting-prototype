# Pickup helper pilot

Status: pilot. Not production-closed. Canonical/rollout only after QA PASS
exact-head, merge to main, exact-bytes sync/checksum, and a live canary on
the next real assignment. No fake assignment is created to improve numbers.

## Problem

Pickup latency (ASSIGN to CLAIM) repeatedly exceeds the 60 second
ACK/CLAIM threshold even with duplicate=0 and missed=0. The wake itself is
fast; the slow segment is wake -> read STATUS/ASSIGN -> dedupe many comment
pages -> fill the CLAIM template -> post.

## Baseline (before pilot, measured samples, not invented)

Ten consecutive pickups reported by Lead, seconds:
143, 100, 88, 79, 76, 81, 105, 79, 81, 63.
Median 81, max 143, over-threshold 10/10. The median does not hide the
samples over 60 seconds; every sample is over.

Segment notes from the same reports: wake after ASSIGN usually 22-61
seconds (directly measured on watchdog events); wake -> CLAIM about 37-48
seconds (derived from CLAIM timestamps minus wake timestamps), spent on
STATUS reads and multi-page comment dedupe.

Directly measured reference sample (VFX curriculum queue): assign
16:55:11 -> wake 16:55:39 (28s) -> CLAIM 16:56:45 (wake->CLAIM 66s,
pickup 94s).

This pilot's own assignment, manual path: assign 17:00:48 -> wake
17:01:11 (23s) -> CLAIM 17:01:58 (wake->CLAIM 47s, pickup 70s).

## Frozen interface

One canonical command:

```text
python3 tools/agents/pickup_helper/pickup.py claim \
    --role presentation --issue 259 \
    --event-id <event> --assign-comment-id <id> \
    [--wake-at <iso8601-with-tz>] [--wake-source <text>] \
    [--current-step <text>] [--expect-fence <int>] \
    [--target-files <path,path,...>] [--work-key <key>]
    [--lock-path <path>] [--dry-run]
```

Output is one strict-JSON line, never a traceback. Exit codes: 0 claimed /
already_claimed / dry_run / claimed_recovered, 2 fail_closed (including
fail_closed_after_create) and unknown_outcome_no_retry, 3 card_stop.
A timeout before create (fetch/dedupe) returns
`unknown_outcome_no_retry` with writes=0. After a create error that did
not recover, `writes` is reported as `"unknown"`, never 0.

## How it cuts the segment

- Fetch exactly the assignment comment by pointer id: one request
  (`GITHUB_GET_AN_ISSUE_COMMENT` through the approved Composio helper).
  No whole-issue scan on the normal path. Without a certain pointer the
  helper does not guess: the pointer is a required argument, and a
  missing/ambiguous assignment header fails closed.
- Dedupe scoped to comments since the assignment timestamp, bounded at
  100 comments, paged at the verified-safe per_page=5 (per_page=20 with
  large bodies was truncated by Composio in the live canary, DONE
  8125305549). A truncated page restarts the whole scan at a smaller
  page size (5 -> 2 -> 1); truncation even at per_page=1 fails closed
  as `truncated_response:*`, never masked as an unparsable response
  and never deduped on cut data. Comment ids must strictly increase
  across pages; a duplicate/out-of-order id (pagination shifted) or
  exceeding the 100-comment scope fails closed instead of silently
  truncating dedupe evidence.
- ASSIGN parsing accepts inline `target_files: [...]`, prose
  `target_files: a.py, b.py` and bullet path lists. Real Lead ASSIGNs
  may carry no target_files line at all (e.g. read-only QA verdict
  assign 8121475941): the caller then supplies the canonical list from
  the pointer/STATUS via `--target-files`; without it the helper still
  fails closed (`missing:target_files`). Current Lead ASSIGNs may carry
  `assignment_key` instead of `work_key` (e.g. 8123160442), or both:
  `work_key` wins when present, otherwise `assignment_key` is the work
  key, validated exactly like `work_key`; with neither line the caller
  supplies `--work-key` from the pointer/STATUS, and without it the
  helper fails closed (`missing:work_key`). The exact head may arrive
  as `head:` or as `main:` (real sync ASSIGNs such as 8125223889 and
  8125424350 carry `main:` only), or as both lines with the same SHA
  (real ASSIGN 8138617550): the value is strict-validated as a
  40-hex head; both lines with different SHAs, neither, a duplicate,
  or a malformed value fails closed with zero writes. An optional
  `base:` merge-base SHA is parsed and strict-validated the same
  way. Before a QA verdict (or any write keyed to a PR head), the
  zero-write `assert-head-base --expected-head <sha> --actual-head
  <sha> [--expected-base <sha> --actual-base <sha>]` subcommand, or
  `--expect-head` / `--expect-base` on claim, asserts the exact
  head SHA and merge base: a changed head or base, or a missing
  base when one is expected, fails closed with zero writes
  (`exact_head_mismatch` / `merge_base_mismatch` /
  `merge_base_missing`). This is the canonical exact-SHA/base
  assert (AMEND 8138714333, merged from the QA helper slice whose
  `qa_helper` module does not exist at main cf576d4). `--expect-fence` from the
  pointer/STATUS rejects a stale-fence assignment before any write.
- Truncated Composio payloads (`data_preview` / `remote_file_info`
  anywhere in the response envelope, including at the result/response
  level where it replaces `data`) and malformed comment lists fail
  closed with a clear `truncated_response:*` reason; dedupe never
  runs on cut data.
- Strict-validate before any write: role, issue, event_id, work_key,
  fence, head, checkpoint/deadline/assign timestamps, target_files.
  Missing/extra/wrong-type/bool-as-int/float/NaN/Infinity/huge/negative
  out-of-range/naive timestamp/wrong order/wrong role/wrong event/stale
  fence/empty, duplicate, absolute or dotdot target paths all fail
  closed with zero writes and no raw exception or coercion.
- Idempotent: existing CLAIM for the same role/event returns
  `already_claimed`, zero writes. Dedupe is structured-marker only: the
  first non-empty line outside quotes/code fences must be the canonical
  `[Label] CLAIM` header with a bare `event_id:` line; quoted, fenced or
  DONE-quoting-CLAIM text never matches (no substring matching).
  A cross-process file lock is mandatory and on by default, keyed by
  role/issue/event (`--lock-path` only overrides the location); failing
  to lock fails closed before any fetch/write, and concurrent runs post
  at most one CLAIM. Any error after create (timeout, bad response,
  FailClosed, confirmation card) rechecks GitHub before reporting:
  recovered CLAIM returns `claimed_recovered` writes=1, otherwise
  writes=`"unknown"`; it never reposts blindly. A malformed create
  response with no int id is the same after-create path: recheck, and
  if the recheck itself errors (timeout, FailClosed or confirmation
  card) report `recheck_failed` with writes=`"unknown"`, never 0.
  GitHub is the source of
  truth; this pilot keeps no local ledger.
- Template CLAIM is rendered from validated fields only, including
  role/event_id/work_key/fence/assign_comment/target_files/ttl_deadline/
  checkpoint/deadline/wake_source/assign_at/pickup_seconds/current_step.
  Pickup over 60 seconds adds LATE_PICKUP_REPORT with measured segments
  and explicit unknowns. The 60 second threshold is never lowered here;
  if the structural floor stays over 60 seconds after the pilot, DONE
  presents measurements for Lead/Hao to decide.
- Post only through the approved Composio helper. Browser, native
  GitHub, curl, wget, gh, raw/API URLs and any other route are forbidden.
  A confirmation card stops the run (`stop_no_retry_other_route`); card
  detection applies only to failed calls, because a successful response
  body may legitimately mention `userConfirmationRequired` (the
  assignment text itself does; this was a real false positive caught by
  the live dry-run replay and fixed with a regression fixture).
- `--dry-run` is zero-write: no CLAIM post, no bell, no ledger/state
  mutation; fetch, validate, dedupe and render only.
- Bell: not wired in this pilot (`bell: not_wired_residual` in output).
  The paired CLAIM+bell step is therefore not claimed complete;
  production wiring must add exactly-one bell after CLAIM.

## Measurement definition (same segments before/after)

assign->wake, wake->helper-start, fetch assignment, dedupe,
validate/render, post CLAIM, bell, assign->CLAIM total; plus
request/page/comment/byte counts, duplicate, missed, card_count_routine
and helper overhead.

After-path evidence so far (live replay, zero-write): dry-run against
the real assignment comment 8117521268 returned `already_claimed`
(the manual CLAIM 8117542428 already existed) with 2 requests,
1 dedupe page, 5 comments read, fetch_assignment 1.629s, dedupe 1.954s,
validate/render ~0s. That bounds the helper wake->post segment at
roughly fetch + dedupe + post (post measured in fault-injection as one
request), versus 47s manual wake->CLAIM on the same assignment. This is
a replay bound, not a live pickup claim: live canary happens only after
QA PASS/merge/sync on the next real assignment.

## Fault injection

`tools/agents/pickup_helper/test_pickup.py` covers: happy path with late
report, pickup boundaries 59/60/61, dry-run zero-write, existing CLAIM,
concurrent duplicate (4 threads, one CLAIM, default lock), timeout after
post recovered without duplicate, bad post response recheck, card stop
recheck with writes unknown, wrong role/event, missing/ambiguous
assignment fields, 10-sample baseline replay, strict-validation classes
(missing/extra keys, bool/float/NaN/Infinity/huge fence, naive/out-of-order
timestamps, malformed target_files, bad head/event/issue), and the six
QA-FAIL merge blockers: real ASSIGN without target_files (fixture
8121475941) plus prose target_files, quoted/fenced/DONE-quoting dedupe
false positives, default lock + lock-unavailable fail-closed, truncation
markers fail-closed, `--expect-fence` stale rejection, and
FailClosed/CardStop after create recovered or writes unknown; plus the
two later QA-FAIL blockers: real ASSIGN with `assignment_key` and no
`work_key` (verbatim fixture 8123160442, both-keys precedence,
duplicate-key and `--work-key` fallback validation), fetch/dedupe
timeout before create returning one strict-JSON line, writes=0, exit 2,
and malformed create id plus recheck error (all three error kinds)
reporting `recheck_failed` with writes=`"unknown"`, never 0; plus the
two live-canary defects from DONE 8125305549: real ASSIGN with `main:`
instead of `head:` (fixture 8125424350, neither/duplicate/malformed
fail closed, full flow claims once), and both `head:` and `main:`
with the same SHA accepted while different SHAs fail closed with
zero writes (fixture 8138617550, full flow claims once / writes 0),
and the exact head/base assert (changed head, changed/missing/
malformed base fail closed zero-write in claim flow and in the
`assert-head-base` CLI), and dedupe truncation
(small-page full coverage over an 18-comment tail, 100-comment scope
bound, truncated page restarting at per_page 2 then 1, truncation at
per_page=1 failing closed clearly, pagination-inconsistent ids
failing closed, envelope-level `data_preview` reported as
`truncated_response`, never masked as unparsable).

## ACK-first audit (2026-12-28, Issue #315)

Dev-Gameplay pickup/CLAIM-duplicate audit samples: wake met the
threshold (assign->Sentinel event 22s PR #301, 25s PR #299 refresh,
41s wiring, 47s restore) while event->CLAIM took 145-180s and total
pickup 202-235s, because the wake run deep-read STATUS, issue tail
and topic/contract before CLAIM. Parallel triggers (Sentinel + hook
+ cron) also produced duplicate CLAIM attempts (wiring-prep
duplicate 17s after canonical, PR #299 update duplicate, PR #255
duplicate) that dedupe caught only after posting.

Machine enforcement added here: `pickup.py ack` posts a skeleton ACK
from the pointer alone -- one assignment fetch, structured event_id
check, scoped dedupe, shared role/issue/event lock -- before any
deep read. First trigger wins visibly (`acked`); later triggers
return `already_acked`/`already_claimed` zero-write and exit
silently. The canonical CLAIM addendum (`pickup.py claim`) must
follow within 180 seconds of assignment; ACK carries no
target_files/head/fence, so it never substitutes for CLAIM.
Wake-path wiring (hook/Sentinel/cron invoking `ack` as the first
action) and the 3-assignment CLAIM-first pilot measurement remain
Lead-gated; this slice does not claim pickup improvement before a
live canary, and does not touch Dev-Platform seq-regression targets.

## Residuals

- Bell wiring (exactly once after CLAIM) is production work, not pilot.
- Live canary and any threshold decision wait for QA PASS exact-head,
  merge, sync, then the next real assignment.
- No production hook/cron/watchdog/lead_automation changes in this slice.
- official_percent remains null; this pilot does not close any gate.
