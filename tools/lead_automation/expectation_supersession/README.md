# Expectation supersession (Issue #141)

Technical README for `tools/lead_automation/expectation_supersession.py`:
deterministic stale-expectation supersession/tombstone registry for the
Lead watchdog. Full evidence, root cause, owner/enforcement points and
honesty gate: `docs/agents/stale-expectation-supersession.md`.

- `declare_supersession` records `superseded_by` + expected
  `work_key`/`head` when an ASSIGN/AMEND replaces a manual/queued
  expectation; expected identity is mandatory (missing/blank refused,
  null expected identity in a restored registry never matches).
- `complete_event` tombstones superseded expectations exactly once on a
  matching complete; FAIL or work_key/head mismatch never tombstones.
- `due_alerts` alerts only pending past-deadline expectations, once each,
  comparing ISO-8601 instants across offsets (naive rejected); stale
  STATUS seq and duplicate completes/alerts never resurrect terminal
  expectations.
- Tests: `python3 -m unittest tools.lead_automation.test_expectation_supersession -v`
- Replay: `python3 tools/lead_automation/expectation_supersession.py --dry-run`
