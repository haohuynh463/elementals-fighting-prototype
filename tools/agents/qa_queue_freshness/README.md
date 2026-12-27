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

## Snapshot builder (canary wiring)

`build_snapshot.py` turns a GitHub-shaped observation (recorded queue
with `expected_head`, open-PR payloads, check-runs per PR) into the
snapshot schema below. The caller fetches fresh PR/check state through
its own authenticated channel (for this team: Composio MCP, manual /
canary runs); the builder itself has no network, no secret and no
writes, and never repairs a missing/drifted `expected_head`, drops a
pending rerun, or guesses `mergeable: null` -- those signals are
preserved so the validator fails closed.

```bash
python3 tools/agents/qa_queue_freshness/build_snapshot.py --file observation.json \
  | python3 tools/agents/qa_queue_freshness/validate_qa_queue_freshness.py
```

Canary evidence 2026-12-27 (main `c2c7344`, Issue #259): real queue
PR #280/#281/#282 built from live open-PR/check data correctly failed
closed (`check_not_success`: docs-sync on PR #281), the ready subset
PR #280/#282 passed, and fault injection (stale head, pending rerun
newer than success, mergeable null, duplicate key) all exited `2`.
This is canary wiring only -- no production Lead-flow hook yet, so the
stale-queue incident class is not declared closed.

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
Builder tests (`test_build_snapshot.py`) cover the canary path above:
stale head preserved, missing `expected_head` never filled, pending
rerun and mergeable-null preserved, duplicate-key observation rejected.
