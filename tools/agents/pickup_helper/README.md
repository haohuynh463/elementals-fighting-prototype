# pickup_helper

One-command CLAIM pickup pilot. See `docs/agents/pickup-helper-pilot.md`
for the frozen interface, baseline measurements, fault-injection list and
residuals.

```text
python3 tools/agents/pickup_helper/pickup.py claim \
    --role presentation --issue 259 \
    --event-id <event> --assign-comment-id <id> \
    [--wake-at <iso8601-with-tz>] [--wake-source <text>] \
    [--current-step <text>] [--lock-path <path>] [--dry-run]
```

- Fetches exactly the assignment comment by pointer id through the
  approved Composio helper (`COMPOSIO_HELPER` env or the default local
  helper path), strict-validates it, dedupes scoped since the assignment
  timestamp (bounded pages), renders the canonical CLAIM template and
  posts at most once. Existing CLAIM returns `already_claimed`.
- `--dry-run` is zero-write. Confirmation cards stop the run with
  `stop_no_retry_other_route`; no other route is tried.
- Output is one strict-JSON line with segment timings, request/page/
  comment/byte counts, duplicate/missed and card_count_routine.
- Bell is not wired in the pilot (`bell: not_wired_residual`).

Tests:

```text
python3 tools/agents/pickup_helper/test_pickup.py
```
