# Queue snapshot builder (Issue #141)

Owner: Dev-Presentation. Detail: `docs/agents/queue-snapshot-builder.md`.

Fail-closed builder that turns a STATUS body plus approved-queue and
next-queue JSON into the snapshot schema the queue-ready audit
validator (PR #257) consumes. It reads only its three inputs (file
paths, or `-` for stdin for at most one of them), never writes
GitHub/STATUS/queue, prints exactly one line of JSON, and exits `0`
(`ok`) or `2` (`fail_closed`, no traceback).

```bash
python3 tools/agents/queue_snapshot/queue_snapshot.py \
  --status status.txt --approved approved.json --next next.json
# Advisory wiring entrypoint for Lead/idle-guard (read-only):
python3 tools/agents/queue_snapshot/queue_snapshot.py --advisory \
  --status status.txt --approved approved.json --next next.json
python3 tools/agents/queue_snapshot/test_queue_snapshot.py
```

`--advisory` adds an `advisory` object flagging
`idle_with_ready:<role>:<work_key>` for explicitly `ready` items
(empty `blocked_by`) whose role is `idle`; empty queue + idle roles
flags nothing, Flex is counted when present, malformed input still
exits `2` fail-closed with one JSON line, and flags never change the
exit code or write anything. Enforcement cutover stays a Lead
decision after QA verdict; see
`docs/agents/queue-snapshot-builder.md`.

Output: `{"status", "errors", "snapshot", "source"}` where `snapshot`
is exactly the audit input (`schema_version: 1`, `roles` in canonical
STATUS order, `queue` items sorted by `work_key` with only
`work_key`/`role`/`status`/`blocked_by`, `blocked_by` sorted and
de-duplicated) and `source` carries the provenance the audit schema
has no room for (approved/next/queue counts, `status_seq`, `main`,
`open_prs`, STATUS `updated`). Same input, byte-for-byte same line;
no timestamp is self-generated.

Only an explicit source status `ready` maps to `ready`
(`approved`/`pending`/`queued` map to `not_ready`); the full mapping
table and the strict STATUS/queue rules are in
`docs/agents/queue-snapshot-builder.md`. Readiness is never inferred
from `title`, `priority`, or an empty `blocked_by`.

Strictness notes (QA FAIL 8169945683 + 8172015544 fixes,
Issue #315): lone surrogates/control characters in any string or
key of either queue document (dropped fields included) and in the
STATUS text fail closed; the agent-status Flex counter `f=` and
per-role `fence:` field are accepted; queue-document `main`
stamps agree with the header by hex prefix. The builder accepts
the real STATUS contract (Lead decision 8172110206): `idle`/`done`
lines may keep `assigned`/`event_id` history (format-validated,
never active), a per-role `main` older than the header is
historical data (only malformed stamps fail), and `Flex` (alias
`Worker`, normalized) is a valid sixth worker role in the STATUS
block and in queue items with the core lifecycle — its STATUS
line is not required, and a Flex line appended below the prose
(the real STATUS layout) is recognized and counted
(`role_count` 6; without Flex it stays 5). The
STATUS seq2397 shape builds `rc0` byte-stable.

The `--advisory` entrypoint is the repo-side wiring for
Lead/idle-guard; it is **not** production enforcement yet — cutover
is a Lead decision after QA verdict + Lead merge of this slice.
QA verdict is exact-head after DONE; Lead merges. Expiry/review:
re-audit whenever the STATUS line format, the queue item schema, or
the audit snapshot schema changes. It makes no claim that the
process/pilot/breaker gate has passed; `official_percent` stays
`null`.
