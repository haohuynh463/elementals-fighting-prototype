# Emergency sentinel canonical distribution

The emergency sentinel script is distributed from
`tools/agents/emergency_sentinel/sentinel.py` with `manifest.json` sha256 and
byte counts. Workers fetch exact bytes from the merged main SHA named by Lead,
verify checksum before installing to `~/.elementals-sentinel/sentinel.py`, and
report BLOCKED_SYSTEM on any mismatch. Issue comments are pointers only, not
the script source. Sentinel remains an emergency latency bridge, not proof of
durable wake; pilot samples require sentinel off.

Token re-issue after zero or another token is a new assignment and wakes
again; replay of the same token without an intermediate change does not.
Wrong-type or corrupt persisted state fails closed with exit 5.

Anti-flap: stale Atom replay (seq regression) is suppressed by persisted
(role, token, seq) identity; the same token re-issued with an advancing
seq wakes immediately, a legitimate seq reset (new token persisting two
polls at a regressed seq) re-bases and wakes, and an explicit
`--rearm-key` marker forces one wake and is consumed on any wake of
that key; a title missing the role token or with an empty token is a true
no-op (no wake, no rearm-marker consume, no pending-reset confirm,
no max_seq advance — a later valid token at a lower seq is not stale
and wakes on first sighting), never an empty-token event; a seq reset
needs two truly consecutive polls.
Corrupt state (including bad metrics/pending/max_seq/recent values)
exits 5 with a
`sentinel-<role>.error.json` trace and must surface BLOCKED, not
restart-loop silently.

Watchdog + event file (Issue #259): `watchdog.py supervise` runs the
canonical sentinel as a child with a 10s atomic heartbeat and flock
singleton; the 60s hook runs canonical `hook-check.sh`
(`timeout 10 watchdog.py check --ledger-mode enforce`) before the
normal signal check. A max-runtime timeout exit 3 autorestarts a
fresh supervise process with no wake event and no AI wake (ledger
exited(timeout) -> restarted, backoff capped at 0s, clean idle
cycle; early rc3 surfaces). Restart-on-event (Issue #315, FI matrix
8170847733 Case 1-5): a child event exit 0 appends exactly one wake
event and supervise rearms itself immediately (fresh detached
supervise, baseline already advanced so the token cannot replay)
without waiting for ack or a model turn; `check` with a dead
supervisor plus an unacked event restarts first and then wakes with
the same event_id, so ack lag never gates liveness. A restart that
followed exit_reason=event does not consume the dead_again budget,
and guard/backoff traces from before the current boot_epoch are
reset, while a real crash loop (error_budget, killed streak, or
same-key event replay >=3 in 300s) still fails closed BLOCKED and
an event exit never resets the crash budget. Stale heartbeat (>90s) or dead PID,
detected by that hook check, restarts at
most once per 300s window with a `restart.jsonl` trace; corrupt state
or a second death exits 5 with BLOCKED_SYSTEM and no restart; network
error_budget traces, backs off, and uses the single restart. `check`
exit semantics: 0 healthy/no restart/hook continues, 10 restarted or
unacked wake event/hook wakes once, 5 corrupt or budget exhausted/
BLOCKED, 4 transient lock/hook continues. Events are JSONL under flock
+ fsync with uuid `event_id`, explicit ack/consume, unacked re-wake,
1 MiB rotation keep 3; raw child stdout is log-only. No team-wide
rollout before QA verdict exact-head and Lead merge.

Flex (Issue #259): Sentinel `--role flex`, token `f`, bell
`agent-events-flex`, hook `elementals-flex-signal`; exact Atom allowlist
only, anti-card policy in `docs/agents/contract.json`
(`anti_card_route_allowlist`), advisory until QA PASS/merge/sync/canary.

Liveness ledger wiring (Issue #259, event
`gameplay-liveness-wiring-20261227-2358`): `watchdog.py` is the sole
writer of `<state-dir>/liveness/<role>.jsonl` (default
`~/.elementals-sentinel/liveness/<role>.jsonl`) via
`ledger.append_record` — supervise appends
started/heartbeat (<=30s)/exited/restarted+gap/backoff, the ack path
appends acked; a provably-dead prior active run is closed with
exited(killed, exit_at=last heartbeat) before restarted, a live
identity is a duplicate supervisor and is refused. Append
failure/corrupt ledger is BLOCKED_SYSTEM + escalate, the ledger is
never deleted or hand-repaired, and liveness is never claimed on
failure. `check` assesses read-only before the ordinary signal:
`--ledger-mode shadow` (default, Gameplay shadow-canary first) logs
the decision only; `enforce` acts on it (live = ordinary alive path,
restart_pending = bounded silence, corrupt/loop/abnormal-gap =
BLOCKED wake with no restart (repeated checks while the same-reason
blocked event is unacked return the same `event_id` exit 5 with no
duplicate append/wake; re-escalation only after ack), stale/dead =
ordinary restart path with
reason/age/record_count); `off` disables wiring. Cron fallback stays
on until canary + QA verdict exact-head + Lead enforce decision per
role. Spec: `docs/agents/sentinel-liveness-ledger.md`.

Self-supervision (Issue #315, Flex kill-9/restart-gap): root cause measured
2026-12-29 — Flex child lived ~181s, exited -9 for the 11th consecutive time,
the supervisor PID also changed at every restart, and the restart gap was
718–720s (cycle ~901s). `sentinel.py` was a child poller only, so a killed
child was surfaced and the supervisor exited; restart then waited for the
next external check plus dead-again (300s) and ledger backoff instead of a
bounded in-process restart. Who/what sends SIGKILL (VM/process-group
replacement vs account limit) is still unknown — boot_epoch also changed
non-monotonically — so no in-repo code claims to prevent the kill itself.
Fix: `sentinel.py --supervise-self` owns the child lifecycle (flock
singleton, duplicate supervisor exit 4 with no spawn), restarts abnormal
exits (killed/error) with bounded backoff 5s doubling to a 60s cap (healthy
run >=300s resets the ladder; clean rc3 timeout restarts at 0 backoff),
writes `sentinel-<role>.supervisor.json` heartbeat and
`sentinel-<role>.restart.jsonl` trace with measured `gap_seconds`, and
fails closed exit 5 with a BLOCKED trace on a crash loop (>=5 abnormal
exits in 600s) or invalid state — never a silent loop, never silently
dead. `--detach` spawns the supervisor with `start_new_session` to escape
an exec process-group kill. `assess_supervisor_heartbeat` gives hook/check
callers an explicit live/stale(>90s)/missing/corrupt decision. Hook/cron
fallback stays on: if the whole VM dies, the external check is still the
rescuer, and Flex owner sync/canary after QA PASS + Lead merge is a
separate step (no live wiring in this change).

Watchdog killed-child restart (Issue #315 cycle 4): `watchdog.py supervise`
no longer surfaces a SIGKILLed child (`rc<0`) and waits for the next
external check. It restarts the child itself with bounded backoff 5s
doubling to a 60s cap (healthy run >=300s resets the ladder), writes a
`restart.jsonl` trace (`reason: child_killed`, measured `gap_seconds`,
`backoff_s`, streak, old/new PID), and fails closed BLOCKED_SYSTEM
exit 5 on a crash loop (>=5 killed exits in 600s). The duplicate
supervisor flock is kept; the restart spawns a fresh supervise process
synchronously and forwards its exit code because the liveness ledger
rejects a `restarted` record with the same supervisor identity (same
pattern as error_budget/timeout autorestart). Ledger alignment (QA FAIL fix): ledger
`required_backoff_seconds` now uses the same 5,10,20,40,60 ladder
with a hard 60s cap (healthy-run reset to 5s, boot-change 0s), so
it cannot extend the restart gap beyond the watchdog cap plus
spawn overhead — the old 300s cap is removed. Fault-injection:
`test_watchdog.py` kills the child after >=3 heartbeat cycles three
times (restart + event), always (crash-loop BLOCKED), and once with
the ledger on (restarted gap/backoff recorded, cap60 asserted),
run in CI.
