# Lead-comment duplicate audit validator

Fail-closed validator that audits an explicit JSON snapshot of
coordination comments so duplicate or out-of-order Lead/worker
comments (parallel Lead runs posting duplicate ACCEPT/ASSIGN/PING)
are detected by a machine instead of by an agent's memory
(Issue #259).

```bash
python3 tools/agents/lead_comment_audit/validate_lead_comment_audit.py \
  --file snapshot.json
# or pipe the snapshot JSON on stdin
python3 tools/agents/lead_comment_audit/test_validate_lead_comment_audit.py
```

Input: `{"ping_cooldown_s": 180, "comments": [{"id": ...,
"created_at": "<ISO-8601 with timezone>", "author_role": "...",
"kind": "assign|claim|heartbeat|done|blocked|accept|ping|verdict|decision",
"event_id": "...", "work_key": "..."}]}` (`ping_cooldown_s` and
`work_key` optional; no extra keys anywhere).

Known `author_role` values: `Lead`, `Dev-Gameplay`,
`Dev-Presentation`, `Dev-Platform`, `QA`, `Character/Content`,
`Flex` (alias `Worker Đa Nhiệm` normalized to `Flex`).

Exit code `0` with a one-line JSON `status: pass` report only when
the snapshot is fully consistent; any invalid or inconsistent
input exits `2` with `status: fail_closed`, stable machine-readable
error `code` values and `writes: 0`. Corrupt/duplicate-key/NaN/deep
JSON, non-UTF8 and huge numbers fail closed with one-line JSON,
never a traceback. The validator only reads its input: it never
calls GitHub and never edits comments or STATUS. Full schema,
error codes, Lead workflow and limits live in
`docs/agents/lead-comment-duplicate-audit.md`.
