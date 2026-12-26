# Queue-ready audit validator (Issue #141)

Owner: Dev-Presentation. Detail: `docs/agents/queue-ready-audit.md`.

Fail-closed audit over a STATUS-roles snapshot plus an approved/next
queue JSON document. It reads only its input (file argument, `-`, or
stdin), never writes GitHub/STATUS/queue, prints exactly one line of
JSON, and exits `0` (`pass`), `1` (`alert`: an idle role has no ready
work), or `2` (`fail_closed`: malformed input, no traceback).

```bash
python3 tools/agents/queue_ready_audit/queue_ready_audit.py snapshot.json
cat snapshot.json | python3 tools/agents/queue_ready_audit/queue_ready_audit.py -
python3 tools/agents/queue_ready_audit/test_queue_ready_audit.py
```

Input (`schema_version: 1`): `roles` lists each worker role
(`Dev-Gameplay`, `Dev-Presentation`, `Dev-Platform`,
`Character/Content`, `QA`; `Lead` optional) exactly once with its
STATUS `state`; `queue` (and optional `backlog`) items carry
`work_key`, canonical `role`, `status`, and optional `blocked_by`
(list of distinct non-empty strings). `title`/`priority` are accepted
and ignored — readiness is never inferred from them. Lone surrogates
and C0/DEL/C1 control characters in any key or string fail closed
(`invalid_string`, exit `2`, one ASCII-safe JSON line, no traceback;
QA FAIL G1/G2 on PR #257); valid Unicode still passes.

Classification per role: active states never alert; idle with a ready
item for exactly that role and empty `blocked_by` is
`ready_available`; idle with no items for that role is
`idle_no_ready_queue`; idle whose items are all not ready is
`idle_backlog_not_ready` with `work_keys` and the `blocked_by` union
listed in the alert. Output is sorted and timestamp-free, so the same
input gives byte-for-byte the same line.

This validator is **not** production wiring yet: it is the enforcement
point candidate for Lead/idle-guard wiring in a later event. QA
verdict is exact-head after DONE; Lead merges. Expiry/review: re-audit
this schema whenever the queue schema or idle-guard wiring changes.
It makes no claim that the process/pilot/breaker gate has passed;
`official_percent` stays `null`.
