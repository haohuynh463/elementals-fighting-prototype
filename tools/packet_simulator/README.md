# Packet simulator runner (74 vectors)

Deterministic runner for the frozen packet-simulator vectors of Issue #141.
It closes the first blocker of QA NOT_READY `8009254721` (packet runner
74 vectors, owner Dev-Platform). It does **not** open the pilot and does not
claim the process/pilot/breaker gates pass.

## Frozen sources (do not edit vectors to make a run pass)

| File | Source | Vectors | Canonical SHA-256 |
| --- | --- | --- | --- |
| `vectors_p0.json` | pack `gap-p0-vectors/v1`, Issue #141 DONE `7981709851` | 41 | `e0edf3767f4b5d7ff680e27e649d8d8a6814af7592163063f61d324d7af89539` |
| `vectors_p1.json` | pack `gap0508-vectors/v1`, Issue #141 DONE `7982131604` | 33 | `396b88ae6233a0dd5bb5e8c9ae97d744c8edee0ac41b941d1d14e2e1bf281425` |
| `manifest.json` | combined manifest, Issue #141 DONE `7982496196` | 74 entries | entries `2ceb319f7d26aa64d1a51fa84cb41a8ea578fa322db741ee861a73a01d8d3840` |

Canonical hash = SHA-256 of `json.dumps(obj, sort_keys=True,
separators=(",", ":"))`. The runner recomputes and reports all three hashes
on every run; QA can compare them against the freeze comments above.

Acceptance IDs follow the packet v2 handoff (Issue #141 DONE `7983407939`):
sort by priority (P0 before P1), fixture order
`SCHEMA < GAP-01 < … < GAP-08 < OVERHEAD`, then `vector_id` ascending, and
assign `HP-VEC74-P0-01..41` / `HP-VEC74-P1-01..33`. Every report row lists
`(acceptance_id, vector_id, fixture_id, kind)`.

## Run

```sh
python3 tools/packet_simulator/runner.py            # JSON report on stdout
python3 tools/packet_simulator/runner.py --out report.json
python3 tools/packet_simulator/test_runner.py -v    # incl. negative control
```

Exit code is `0` only when all 74 vectors pass and none is missing from the
manifest; any fail or invalid input exits `1`.

## How it works

- The simulator is a pure function of each vector's `input` (fake clock,
  fake backend, no network). It never reads `expected`/`assertions` to
  decide the outcome; the checker compares outcome + state against the
  frozen `expected`/`assertions` and the `overhead.real_requests_max` cap.
- Fixtures: GAP-01 timeout re-read/no blind repost, GAP-02 bell conflict,
  GAP-03 deadline/trigger boundaries, GAP-04 per-role ping expectations,
  GAP-05 trace-mutated suppression, GAP-06 STATUS parse failure (never
  idle), GAP-07 helper version/checksum pilot-sample exclusion, GAP-08
  resume after BLOCKED, OVERHEAD budgets, SCHEMA validation.
- Report rows: `acceptance_id`, `vector_id`, `fixture_id`, `kind`,
  `priority`, `seed`, `expected`, `actual`, `pass`, `first_failure`,
  `assertions_checked`, and `evidence` (`requests`, deterministic simulated
  `ms`, `fake_or_real: "fake"`, `verdict`). Summary: `total`/`pass`/`fail`.
- Negative control (`test_runner.py`): mutating a copy of one vector's
  `expected` or an assertion makes the runner report exactly that vector
  FAIL and the CLI exit `1`, without touching the frozen packs.

CI note: Docs Sync gate reads `docs_sync: updated` from the PR body; this README is the docs update shipped with the runner.
