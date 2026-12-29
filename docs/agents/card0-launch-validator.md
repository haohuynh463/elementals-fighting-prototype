# Card-0 launch validator + A1 feasibility (Issue #315)

Event `platform-card0-launch-validator-20261229-0814`, main
`208f9146d50eb4593b765b2ec6813baec7394809`. Root cause: Content DONE
8170041938 (compound shell exec 23:58:54+07 27/12, approval
`3b3271b2`, then a DONE that inferred card=0 from pending=0).
Acceptance matrix: QA pre-review 8170255037 (A1-A8, B1-B12).

## Enforcement point

`tools/agents/card0_validator/card0_launch_validator.py` (see its
README for the contract): preflight rejects `launch_mode=model_exec`
and any compound shell around the supervisor, allowlists exact argv
+ grant hash or systemd unit sha + shell-free `ExecStart`, and the
DONE gate derives `card_count_routine` only from approval-history
delta. Exit 0 ALLOW/PASS, 2 REJECT/FAIL, 3 BLOCKED; unreadable
history forbids recording 0. Mock-only: `spawn_count` always 0, no
supervisor run, no unit enable, no network in tests/CI.

Fixture mapping: `test_a1`..`test_a8`, `test_b1`..`test_b12` in
`tools/agents/card0_validator/test_card0_launch_validator.py`
(20 tests). Mutation proof: pending-only logic fails A5,
removing the exact-argv allowlist fails A4/B1/B3, returning 0 on
unreadable history fails A6.

## A1 feasibility (platform user session + linger + systemd user)

Checked read-only on the Dev-Platform VM 2026-12-29 ~08:34+07:
`uid=0(root)`, `XDG_RUNTIME_DIR` empty, no `/run/user/*`,
`systemctl --user is-system-running` fails "Failed to connect to
bus: No medium found", `loginctl show-user` fails "No such file or
directory" (linger unprovable). PID 1 is systemd and
`/run/systemd/system` exists, so a system manager is present, but
there is no non-root user session, no user bus and no linger
evidence. Conclusion: A1 is NOT feasible as-is on this VM; it needs
platform provisioning (dedicated user, runtime dir, linger, user
unit) outside a model turn, which this slice does not perform or
enable. Until then `systemd_user` preflight correctly returns
BLOCKED `user_bus_unavailable`, and Content stays on hook 60s +
cron 15m with Sentinel off.

## Residual

Validator merge + QA PASS exact-head + separate Lead canary ASSIGN
are still required before any live launch. A2/A3 remain unchosen.
Card-0 does not imply durable wake: `dead_again`/restart gaps stay
a separate durability gate. `official_percent` null; PR #200 not
merged.

Reconcile: marker validated before ids; raw<delta FAIL full count, raw>delta BLOCKED; systemd missing sha/exec_start BLOCKED fail-closed.
