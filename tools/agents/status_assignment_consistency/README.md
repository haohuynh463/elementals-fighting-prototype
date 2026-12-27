# STATUS/assignment consistency validator

Fail-closed validator that cross-checks an explicit JSON snapshot of
STATUS #15 against the canonical assignment records (Lead ASSIGN
comments) and the observed repository state (Issue #259). It exists
so a STATUS overwrite that drops or replaces a role's active
assignment (Dev-Presentation overwritten back to `idle`,
2026-12-26) is caught by a machine instead of an agent's memory.

```bash
python3 tools/agents/status_assignment_consistency/validate_status_assignment_consistency.py \
  --file snapshot.json
# or pipe the snapshot JSON on stdin
python3 tools/agents/status_assignment_consistency/test_validate_status_assignment_consistency.py
```

Exit code `0` with a one-line ASCII-safe JSON `status: pass` report
only when the snapshot is fully consistent; any invalid or
inconsistent input exits `2` with `status: fail_closed`, stable
machine-readable error `code` values and `writes: 0`. That includes
a `work_key` shared by two active assignments
(`duplicate_active_work_key`; a terminal record reusing the key is a
legal retry) and future seq values
(`status_seq_before_assigned_seq` /
`status_seq_before_terminal_seq` when `assigned_seq` or
`terminal_seq` exceeds `status.seq`). Corrupt/duplicate-key/NaN/deep
JSON, non-UTF8 and huge numbers fail closed with one-line JSON,
never a traceback. The validator only reads its input: it never edits
STATUS or GitHub. Full schema, error codes, Lead workflow and
limits live in `docs/agents/status-assignment-consistency.md`.
