# Card-0 launch validator

Pure, mock-only enforcement gate for supervisor launches (Issue #315,
event `platform-card0-launch-validator-20261229-0814`; root cause
Content DONE 8170041938, QA matrix 8170255037).

`card0_launch_validator.py` never spawns a supervisor, never enables a
unit and never touches the network (`spawn_count` is always 0). It
decides from structured evidence supplied by the caller:

- `preflight`: `launch_mode` must be one of `hook_cron_only`,
  `systemd_user`, `systemd_system`, `exact_argv_grant`.
  `model_exec`, missing/unknown mode, any raw shell command or shell
  metacharacter (`; && || | & > >> < $( )` backtick, `sh -c`,
  `python3 -c`, env assignment) around the supervisor is REJECT
  (exit 2). Exact-argv launches require a grant whose
  `exact_argv_sha256` matches the argv byte-for-byte, unexpired,
  unrevoked, same role/state-dir/host, with
  `card_history_marker_before` recorded; missing/expired/revoked/
  scope-mismatched grant is BLOCKED (exit 3), argv drift is REJECT.
  systemd launches require unit sha match, shell-free `ExecStart`,
  `is_active=active`, a user bus for `systemd_user`, and Lead
  approval; no bus or no approval is BLOCKED, inactive/drift REJECT.
- `done_gate`: `card_count_routine` is computed only from approval
  history delta (`marker_after - marker_before`, deduped by approval
  id). `pending_*` never decides the count. Delta > 0 is FAIL
  (exit 2) with `card_count_routine = delta`; unreadable/regressed/
  racing history is BLOCKED (exit 3) and forbids recording 0.
  `dead_again` is reported as a separate durability residual, never
  merged into a healthy verdict.

CLI: one JSON object on stdin
`{"kind": "preflight"|"done_gate", "evidence": {...}}`, one JSON
decision on stdout, exit 0 ALLOW/PASS, 2 REJECT/FAIL, 3 BLOCKED.
Malformed input returns structured BLOCKED, never a traceback.
Only hashes are emitted for argv/unit/grant; no secret is logged.

Tests: `test_card0_launch_validator.py` maps QA fixtures A1-A8 and
B1-B12 to test names (20 tests, mock-only).

Residual: the validator does not create a card-0 path. A1 (user
session + linger), A2 (system service) and A3 (exact-argv grant)
still need platform/Lead provisioning; without one the correct
result is BLOCKED, not a `model_exec` workaround. Live canary only
after merge + QA PASS exact-head + a separate Lead ASSIGN.

Reconcile: marker validated before ids; raw<delta FAIL full count, raw>delta BLOCKED; systemd missing sha/exec_start BLOCKED fail-closed.
