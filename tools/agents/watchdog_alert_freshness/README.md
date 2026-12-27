# Watchdog alert freshness validator

Fail-closed snapshot validator (Issue #259) that classifies a
watchdog alert as `actionable`, `stale_replay`, `superseded` or
`inconsistent` before Lead pings anyone, so a replayed old alert
cannot trigger a duplicate ping/report.

- `validate_watchdog_alert_freshness.py` — reads one JSON snapshot
  (`--file <path>` or stdin), prints exactly one JSON line, exits 0
  for a well-formed snapshot (any classification) and 2 for invalid
  or inconsistent input. Never calls GitHub, never writes
  (`writes: 0`), never prints a traceback.
- `test_validate_watchdog_alert_freshness.py` — unittest suite:
  classification (including the anonymised real stale-replay case
  seq1131/07:18 vs seq1281/13:56), fault injection
  (duplicate-key/NaN/Infinity/deep/non-UTF8/huge-int/bool-as-int,
  naive or future timestamps, duplicate `alert_key`, duplicate,
  empty or mistyped `active_event_ids`) and deterministic mutation
  fuzz.

```bash
python3 tools/agents/watchdog_alert_freshness/validate_watchdog_alert_freshness.py --file snapshot.json
python3 tools/agents/watchdog_alert_freshness/test_validate_watchdog_alert_freshness.py
```

Schema, classification order, error codes and limits are documented
in `docs/agents/watchdog-alert-freshness.md`. This is a snapshot
classification gate only: it is not wired into the production
hook/watchdog yet, and the stale-hook incident stays open until that
wiring lands as its own event.

## Wiring canary (Issue #259, base main c2c7344)

- `build_canary.py` — builds a validator snapshot from a real
  `pending-hao-alerts` JSON payload plus a fresh STATUS body
  (`agent-status: seq=<n>`, `updated:`, `event_id:<token>` lines),
  runs the real validator on it, prints exactly one JSON line with
  `canary: true`, `production_closed: false`, `writes: 0`. Extra
  pending fields are ignored; duplicate `alert_key`, future
  `checked_at`, stale age > 900s, superseded events and malformed
  STATUS/pending input all fail closed through the validator.
- `test_build_canary.py` — fault injection: actionable,
  `stale_replay` (age/seq), `superseded`, duplicate `alert_key`,
  future `checked_at`, seq-ahead, missing STATUS seq/active events,
  empty alerts, corrupt/duplicate-key pending JSON via CLI.

```bash
python3 tools/agents/watchdog_alert_freshness/build_canary.py \
  --pending-file pending-hao-alerts.json --status-file status.txt
python3 tools/agents/watchdog_alert_freshness/test_build_canary.py
```

The canary proves the input path end to end; it is **not**
production-closed until a real hook/watchdog calls it before
pinging and records `classification`/`reasons`.
