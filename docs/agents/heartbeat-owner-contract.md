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
  "contract_version": "1.0.0-pilot",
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
only when Lead issues a takeover with a new fence. `done`, `blocked`, and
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

- malformed JSON, wrong types (for example a string or boolean where an
  integer age/fence is required), or unknown fields that change meaning:
  `reject_fail_closed`;
- unknown role, unknown event, wrong role for the event, wrong/old fence,
  or target files that do not match the assignment: `reject_zero_write`;
- a timestamp more than 60 seconds in the future (clock skew beyond
  tolerance): `reject_fail_closed`. Skew within 60 seconds is tolerated and
  must not make a fresh heartbeat look stale;
- negative heartbeat age or negative no-progress cycles:
  `reject_fail_closed`.

Boundary rule: age exactly 240 seconds is still fresh for a
duplicate-loser (silent); 241 seconds is the first surrogate-eligible age.
Age exactly 300 seconds is stale for escalation/takeover eligibility;
299 seconds is not yet takeover-eligible.

## Fixtures

`tools/agents/heartbeat_owner/fixtures.json` is the exhaustive pilot fixture
set for this contract, and `tools/agents/heartbeat_owner/test_fixtures.py`
validates the fixture schema, category coverage, unique case ids, and the
expected action/write decision for every case against a reference decision
function that mirrors the rules above. The reference function in the test is
a pilot oracle, not production wiring.

## Residuals

Production helper/wiring (Dev-Platform), independent QA exact-head verdict,
per-role sync/canary, and any live watchdog integration remain open after
this pilot. `official_percent` stays null; nothing here merges PR #200/#254.
