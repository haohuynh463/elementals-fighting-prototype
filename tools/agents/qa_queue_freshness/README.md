# QA-queue freshness audit validator

Fail-closed validator that audits an explicit snapshot of the QA
exact-head queue against freshly observed PR/check state (Issue #259).
It detects a queue that recorded a stale head (e.g. PR #253 moved after
the queue was written), closed/merged/draft/non-mergeable queued PRs,
and CI that is pending, failing, missing, or attached to the wrong
head — including duplicate check names where an old success must not
mask a newer failure or a pending rerun.

Full contract, schema, error codes and Lead runbook:
`docs/agents/qa-queue-freshness-audit.md` (docs_sync: updated in the
same PR).

## Run

```bash
python3 tools/agents/qa_queue_freshness/validate_qa_queue_freshness.py --file snapshot.json
cat snapshot.json | python3 tools/agents/qa_queue_freshness/validate_qa_queue_freshness.py
```

One-line JSON output with `writes: 0`; exit `0` only when the queue is
fresh and consistent, exit `2` for any invalid/stale/inconsistent
snapshot, never a traceback. The validator only reads the snapshot: it
does not call GitHub, edit the queue/STATUS, merge, or verdict.

## Test

```bash
python3 -m unittest discover -s tools/agents/qa_queue_freshness -p 'test_*.py' -v
```

Fault injection covers a valid multi-PR queue, stale head, duplicate
queue PR/position, position gaps, closed/merged/draft PRs, CI
pending/failure, duplicate check-name success-then-failure and
failure-then-success, and corrupt/duplicate-key/NaN/deep JSON.
