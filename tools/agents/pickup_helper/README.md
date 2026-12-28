# pickup_helper

One-command CLAIM pickup pilot. See `docs/agents/pickup-helper-pilot.md`
for the frozen interface, baseline measurements, fault-injection list and
residuals.

ACK-first (before any deep read):

```text
python3 tools/agents/pickup_helper/pickup.py ack \
    --role gameplay --issue 315 \
    --event-id <event> --assign-comment-id <id> \
    [--wake-source <text>] [--lock-path <path>] [--dry-run]
```

Posts a skeleton ACK from the pointer alone (one fetch, scoped
dedupe, shared lock); existing ACK/CLAIM returns
`already_acked`/`already_claimed` with zero writes. The canonical
CLAIM addendum below must follow within 180 seconds.

```text
python3 tools/agents/pickup_helper/pickup.py claim \
    --role presentation --issue 259 \
    --event-id <event> --assign-comment-id <id> \
    [--wake-at <iso8601-with-tz>] [--wake-source <text>] \
    [--current-step <text>] [--expect-fence <int>] \
    [--target-files <path,path,...>] [--work-key <key>]
    [--lock-path <path>] [--dry-run]
```

- Fetches exactly the assignment comment by pointer id through the
  approved Composio helper (`COMPOSIO_HELPER` env or the default local
  helper path), strict-validates it, dedupes scoped since the assignment
  timestamp (bounded pages), renders the canonical CLAIM template and
  posts at most once. Existing CLAIM returns `already_claimed`.
- Dedupe is structured-marker only (quoted/fenced/DONE-quoting CLAIM
  text never matches). The cross-process lock is mandatory and on by
  default, keyed by role/issue/event; lock failure fails closed.
  `--expect-fence` rejects stale-fence assignments; `--target-files`
  supplies the canonical list when a real ASSIGN has no target_files
  line; `assignment_key` is accepted as the work key when no `work_key`
  line exists, and `--work-key` supplies it when neither line exists.
  `head:` and/or `main:` give the exact head: both present with the
  same SHA is accepted (real ASSIGN 8138617550); different SHAs,
  neither, duplicate or malformed fails closed with zero writes.
  An optional `base:` merge-base SHA is parsed and strict-validated;
  `--expect-head` / `--expect-base` on claim, or the zero-write
  `assert-head-base` subcommand before a QA verdict, fail closed
  (`exact_head_mismatch` / `merge_base_mismatch` /
  `merge_base_missing`) when the head or base changed. Dedupe pages at
  per_page=5 (bounded 100 comments), restarting smaller (2, then 1)
  on a truncated page; truncated Composio payloads fail closed with a
  clear `truncated_response:*` reason, never masked as unparsable. A fetch/dedupe timeout
  before create returns one strict-JSON `unknown_outcome_no_retry`
  line with writes=0 and exit 2, never a traceback.
- `--dry-run` is zero-write. Confirmation cards stop the run with
  `stop_no_retry_other_route`; no other route is tried. Any error after
  create rechecks GitHub: recovered CLAIM or writes=`"unknown"`.
  A malformed create response (no int id) whose recheck errors also
  reports `recheck_failed` with writes=`"unknown"`, never 0.
- Output is one strict-JSON line with segment timings, request/page/
  comment/byte counts, duplicate/missed and card_count_routine.
- Bell is not wired in the pilot (`bell: not_wired_residual`).

Tests:

```text
python3 tools/agents/pickup_helper/test_pickup.py
```
