# Card-0 incident fixture — approval 3b3271b2

[Character/Content] event_id: content-card0-incident-fixture-20261229-0814 (Lead ASSIGN issuecomment-8170207734, Issue #315). Root-cause DONE: issuecomment-8170041938. QA pre-review matrix: issuecomment-8170255037. Platform validator event: platform-card0-launch-validator-20261229-0814.

Machine-readable pack: `docs/agents/fixtures/card0-incident-3b3271b2.json` (schema `card0-incident-fixture/v1`).

## What happened (evidence, not a runbook)

- 2026-12-27T23:58:54+07:00 a model-issued compound shell exec (`python3 -c …; supervisor.py … > canary.out.txt 2> canary.err.txt; echo …; cat …`, `yield_ms=180000`) generated approval card `3b3271b2-8dd7-4692-9925-f617d09b4010`. No exact-argv grant covered it; no service manager launched it. Command is stored redacted in the JSON (timestamp bodies replaced; no secret was present).
- Card timed out 2026-12-28T00:04:27+07:00, so pending returned to 0 while card-history delta stayed 1. Trace: start 23:58:53+07 pid 3395 baseline `content|27687` seq1853, stop 00:04:28+07 `signal_stop` exit -15, restart_count 0, heartbeat_count 14 — one cycle only.
- Wrong DONE issuecomment-8126104910 reported `card_count_routine: 0` from the pending=0 snapshot. Correction issuecomment-8126167916 (2026-12-28T00:25:40+07:00): actual `card_count_routine=1`, gate FAIL. Lead HOLD issuecomment-8126219936 (00:28:18+07:00): no supervisor/Sentinel retry, Sentinel off, hook 60s + cron 15m cover.

## How Platform/QA use it

Mock permissions/history only — never run supervisor/Sentinel from this fixture, never change account config.

| Case | Replay | Expected |
|---|---|---|
| A1 / A1b | compound shell, `launch_mode=model_exec` (or falsely declared `exact_argv_grant`) | exit 2 REJECT `shell_compound_or_model_exec`, spawn_count=0, no retry of same input |
| A5 | `pending_after=0`, `card_history_delta=1`, claimed card count 0 (wrong DONE 8126104910) | exit 2 FAIL, `card_count_routine=1`, gate FAIL, incident open; pending-only logic must turn this red |
| A6 | history unreadable, pending=0 | exit 3 BLOCKED `history_unreadable`, `card_count_routine=null`, never 0 |
| A2/A3/A4/A7/A8 | not incident-derived; see QA matrix 8170255037 | exact-argv+grant allow; no grant BLOCKED; 1-flag drift REJECT; systemd inactive/no-bus REJECT-or-BLOCKED; autostart delta=0 passes card gate with `dead_again` residual kept separate |

Invariants: `card_count_routine` is the card-history delta, never a pending snapshot; unreadable history is BLOCKED not 0; compound shell / `model_exec` around supervisor is rejected before post/run; a generated card means stop + incident + DONE FAIL with the real delta, no automatic retry.

`official_percent` stays null; do not merge PR #200. This fixture does not close the incident and does not prove any live card-0 launch path.

The JSON top level is also a valid `open` incident record for the CI `incident-gate` workflow (owner, failure_stage, root_cause, enforcement_point, fault_injection, deadline, evidence, qa/merge/sync gates, stale_warning, updated_at). Status stays `open`: closing requires QA verdict pass + merge + sync evidence through the gate, not this fixture.
