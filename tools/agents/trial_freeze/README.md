# Trial freeze validator (`tools/agents/trial_freeze/`)

Fail-closed validator for the frozen trial-unknown + pilot-20 protocol
(Issue #259, event `content-freeze-trial-manifest-pilot20-20261226-1730`).
Manifest: `docs/agents/trial-freeze-manifest-pilot20.json`; protocol:
`docs/agents/trial-freeze-manifest-pilot20.md`.

```bash
python3 tools/agents/trial_freeze/trial_freeze_validator.py \
  docs/agents/trial-freeze-manifest-pilot20.json
python3 -m unittest discover -s tools/agents/trial_freeze -p 'test_*.py' -v
```

Exit 0 means only that the frozen manifest is internally valid and still
`frozen_not_started` (or validly `activated`). It does not start a trial
or pilot, does not verdict any PR, and keeps `official_percent` null.
A sample is clean only when pickup and Lead response are each
`<= 60` seconds, every heartbeat gap is `<= 300` seconds, timestamps are
monotonic, and duplicate/card/continuation/breaker/sentinel checks pass;
a dirty sample is excluded with recorded reasons and resets the
20-consecutive-clean pilot streak.
