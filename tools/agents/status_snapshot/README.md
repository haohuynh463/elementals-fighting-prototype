# STATUS snapshot validator

Fail-closed validator for a STATUS Issue #15 snapshot, run before the
Space / progress report reads team state (Issue #141).

```bash
python3 tools/agents/status_snapshot/status_snapshot_validator.py \
  --file status-snapshot.md --expected-seq 1177 --max-age-seconds 3600
python3 tools/agents/status_snapshot/test_status_snapshot_validator.py
```

Exit code `0` with a one-line JSON `status: pass` report when the
snapshot satisfies the contract; otherwise exit != 0 with
`status: fail_closed` and machine-readable error codes. The `seq=`
token is strict (exactly one positive-integer token), unknown or
wrong-case role lines fail closed, and non-UTF8 or huge-number
snapshots return one-line JSON instead of a traceback. Full rules,
enforcement point, owner and expiry/review live in
`docs/agents/status-snapshot-validator.md`.
