# Heartbeat-owner contract (fixtures/pilot)

Status: pilot contract + fixtures only. This document does not wire any
production helper, hook, cron, or Sentinel path, and it does not declare the
team heartbeat problem production-closed. Dev-Platform owns helper/wiring;
QA verdicts the exact head independently before any final pilot; each role
still needs its own sync/canary before relying on this contract.

Purpose: stop empty/surrogate heartbeats from masking a stalled owner, and
stop an owner from going silent after CLAIM without the stall becoming
visible to the watchdog/PING path.

## Machine-readable contract

```json
{
  "contract_id": "heartbeat-owner",
  "contract_version": "1.1.0-pilot",
  "thresholds_seconds": {
    "duplicate_loser_silent_max_age": 240,
    "stale_heartbeat_age": 300,
    "clock_skew_tolerance": 60,
    "no_progress_cycles_before_escalate": 2
  },
  "roles": ["lead", "gameplay", "presentation", "platform", "qa", "content"],
  "states": ["assigned", "claimed", "working", "done", "blocked", "superseded"],
  "required_heartbeat_fields": [
    "event_id",
    "role",
    "fence",
    "progress_fingerprint",
    "evidence",
    "next_step",
    "next_checkpoint_at"
  ],
  "idempotency_key": ["event_id", "progress_fingerprint", "window"],
  "actions": [
    "owner_heartbeat",
    "surrogate_heartbeat",
    "takeover_heartbeat",
    "silent_duplicate",
    "no_empty_heartbeat",
    "escalate_no_progress",
    "duplicate_suppressed",
    "stop_terminal",
    "reject_fail_closed",
    "reject_zero_write"
  ],
  "write_actions": ["owner_heartbeat", "surrogate_heartbeat", "takeover_heartbeat"]
}
```

## State machine

`assigned -> claimed -> working -> done | blocked`, with `superseded` entered
only when Lead issues a takeover with a new fence. No owner exists in
`assigned` (before the winning CLAIM), so a heartbeat in `assigned` is
`reject_zero_write`; only `claimed`/`working` may write a heartbeat.
`done`, `blocked`, and
`superseded` are terminal for heartbeat purposes: a heartbeat for a terminal
event, or for an old fence after a takeover, stops immediately and writes
nothing. A heartbeat never extends the progress deadline by itself; only new
progress (a changed `progress_fingerprint` backed by evidence) resets the
no-progress cycle count, and the checkpoint/deadline in STATUS/Issue remain
the authority.

## Owner and duplicate-loser

Exactly one run owns an `event_id` + `fence`: the run whose CLAIM won.
Every other run for the same event is a duplicate-loser.

- Owner with genuinely new progress: post `owner_heartbeat`.
- Duplicate-loser while the last heartbeat is at most 240 seconds old:
  `silent_duplicate` — write nothing, do not CLAIM again.
- Duplicate-loser when the last heartbeat is more than 240 seconds old
  **and** it holds genuinely new progress the owner has not posted:
  `surrogate_heartbeat`, clearly marked surrogate, with the same required
  fields. A surrogate never replaces DONE/BLOCKED and never claims ownership.
- Duplicate-loser past 300 seconds with Lead-authorized continuation:
  `takeover_heartbeat` under the same event/fence (continuation), recording
  that the previous owner went silent. Without that authorization it may
  only surrogate or escalate; it must not silently take ownership.
- Concurrent duplicates racing the same fingerprint/window: the
  idempotency key `event_id + progress_fingerprint + window` admits exactly
  one write; later arrivals are `duplicate_suppressed`.

## Required heartbeat content

Every heartbeat (owner, surrogate, or takeover) must carry `event_id`,
`role`, `fence`, `progress_fingerprint`, non-empty `evidence`, `next_step`,
and `next_checkpoint_at`. Missing or empty `evidence`, `next_step`,
`progress_fingerprint`, or checkpoint is an empty heartbeat:
`no_empty_heartbeat`, write nothing. "Still working" with no new evidence is
not progress.

## No empty heartbeat, no infinite extension

If `progress_fingerprint` is unchanged from the last posted heartbeat, do
not post another heartbeat to look alive. Leave the gap visible so the
watchdog/PING path exposes the stall, or post BLOCKED with the real blocker.
After two consecutive cycles with no new progress, `escalate_no_progress`
instead of heartbeating again. Repeating a fingerprint must never reset the
stale timer or extend a deadline indefinitely.

## Fail-closed validation (zero write)

The following are rejected before any write, with no partial state change:

- strict schema first, before any other rule and without raising: the input
  must be an object with exactly the 20 required fields
  (`actor_role`, `assigned_role`, `actor_is_owner`, `event_id`,
  `assigned_event_id`, `fence`, `current_fence`, `state`,
  `seconds_since_last_heartbeat`, `progress_fingerprint`,
  `last_fingerprint`, `evidence`, `next_step`, `has_checkpoint`,
  `cycles_without_progress`, `idempotency_seen`,
  `timestamp_offset_seconds`, `target_files_match`, `takeover_authorized`,
  `malformed`). A non-object input, any missing field (including
  `malformed`/`takeover_authorized`), or any extra/unknown field (including
  `admin_override`) is `reject_fail_closed`, write=false;
- exact types, never coerced: role/event/state strings must be non-empty
  `str`; `evidence`/`next_step`/`progress_fingerprint` must be `str`
  (empty/whitespace is `no_empty_heartbeat`, any other type such as
  `123`/`None`/`True`/list/dict is `reject_fail_closed`, never `str(...)`);
  `actor_is_owner`/`has_checkpoint`/`idempotency_seen`/
  `target_files_match`/`takeover_authorized` must be real `bool` (the
  strings `"false"`/`"true"`, `0`/`1` and `None` are rejected, so they
  cannot bypass owner/wrong-target/takeover checks);
- numeric domains, finite `int` only (`bool` is not `int`; float, string,
  `None`, NaN, Infinity and huge values are rejected):
  `fence`/`current_fence` in [1, 1000000000],
  `seconds_since_last_heartbeat` in [0, 31536000],
  `cycles_without_progress` in [0, 1000000],
  `timestamp_offset_seconds` in [-86400, 86400]. Fence 0/-1, negative age
  or negative cycles are `reject_fail_closed`;
- a non-null `malformed` flag or an unknown `state`:
  `reject_fail_closed`;
- unknown role, unknown event, wrong role for the event, wrong/old fence,
  target files that do not match the assignment, or a heartbeat while
  `assigned`: `reject_zero_write`;
- a timestamp more than 60 seconds in the future (clock skew beyond
  tolerance): `reject_fail_closed`. Skew within 60 seconds is tolerated and
  must not make a fresh heartbeat look stale.

Boundary rule: age exactly 240 seconds is still fresh for a
duplicate-loser (silent); 241 seconds is the first surrogate-eligible age.
Age exactly 300 seconds is stale for escalation/takeover eligibility;
299 seconds is not yet takeover-eligible.

## Fixtures

`tools/agents/heartbeat_owner/fixtures.json` is the exhaustive pilot fixture
set for this contract, and `tools/agents/heartbeat_owner/test_fixtures.py`
validates the fixture schema, category coverage, unique case ids, and the
expected action/write decision for every case against a reference decision
function that mirrors the rules above. The set is 116 cases in 13 categories
covering all 10 actions, including a `strict_validation` category with a
missing-field case for every required field, extra-field, wrong-type
string/bool, numeric-seam (fence 0/-1, huge, float/string/bool) and
`assigned`-state cases; NaN/Infinity seams, which strict JSON cannot
represent, are covered by unit tests in the same file. The reference
function in the test is a pilot oracle, not production wiring; a production
helper must apply the same strict validation.

## Residuals

Production helper/wiring (Dev-Platform), independent QA exact-head verdict,
per-role sync/canary, and any live watchdog integration remain open after
this pilot. `official_percent` stays null; nothing here merges PR #200/#254.
