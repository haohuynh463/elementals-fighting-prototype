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

Fail-closed hardening (QA FAIL F1-F4, PR #266): `evaluate_pilot` and
`classify_sample` never pass before activation — the manifest must be
`activated` with a valid freeze, each sample `exact_head`/`main_sha`
must be 40-hex and equal to the freeze, and `assign_at` must be
strictly after `frozen_at`. Every nested manifest object
(`start_gate`, `freeze`, `phases[]`, `thresholds_seconds`,
`sample_template` + its `timestamps`, `clean_sample_rule`,
`dirty_sample_exclusion`, `fail_declaration`) has an exact key
allowlist with validated rule values. JSON ingestion (`loads_strict`
and the CLI) rejects duplicate keys at every level and
NaN/Infinity. Wrong types return errors instead of raising,
thresholds/counters are strict ints (no bool/float), sample
timestamps are allowlisted, `heartbeat_at` must be strictly
increasing, and control/surrogate characters in
`sample_id`/`role`/`event_id` make a sample dirty.

Residual hardening (QA FAIL 8093168517, PR #266): unknown/missing
field names are escaped (`\uXXXX`) before entering any error string
and CLI output is ASCII-escaped, so an unknown surrogate key at the
top level or nested (JSON `"\ud800"`) fails closed with readable
JSON and exit 2 instead of crashing the encoder. Timestamps must
match the ISO-8601 allowlist `YYYY-MM-DDTHH:MM[:SS[.fraction]]`
plus a `Z` or `+/-HH:MM` timezone; `X`/`_`/space separators, naive
timestamps and colon-less offsets are dirty/invalid.
