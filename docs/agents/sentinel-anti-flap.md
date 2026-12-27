# Sentinel anti-flap: emitted-token history

Issue #259, event `presentation-antiflap-token-history-20261228-0005`.
Code: `tools/agents/emergency_sentinel/sentinel.py`,
tests: `tools/agents/emergency_sentinel/test_sentinel.py`.

## Measured failure

The agent-status Atom feed replays older titles (flap). On
2026-12-27 evening, 3 of 31 Presentation Sentinel wakes were repeat
tokens from flap (about 10% of wakes; dedupe prevented duplicate
CLAIMs, but each wake still costs model tokens). Measured pattern,
from the watchdog events file:

```text
p=27740 s2030 -> p=27741 s2034 -> p=27740 s2030 -> p=27741 s2035
p=27745 s2054 -> p=27747 s2062 -> p=27745 s2061 -> p=27747 s2063
p=27748 s2075 -> p=27749 s2079 -> p=27748 s2078 -> p=27749 s2080
```

Root cause: emitted-token history (`recent_events`) was pruned to a
600-second window on every event, and `seen` was pruned on every
token transition. The flap span measured 13-18 minutes, so by the
time the feed replayed the older token, that token was no longer in
history. The stale seq-regression guard then mistook it for a
never-emitted token, the two-poll seq-reset confirmation accepted
it as a legitimate reset, and the model woke for an assignment it
had already handled.

## Contract

- Identity is `(role, token, emit_seq)`, not token alone.
- Emitted-token history is durable in the state file across
  restart/rearm: `recent_events` maps key to `{at, seq}`.
- Retention is bounded: `HISTORY_S = 3600` seconds and
  `HISTORY_MAX = 64` newest entries, pruned by age/count only.
  Token transitions never prune history or `seen` (zeroing a token
  still prunes `seen` for that role, so a later re-issue wakes).
- A regressed-seq sighting of a key still in history is Atom flap
  replay: suppressed silently, counted in metrics
  `suppressed_stale` and `suppressed_replay`, and never a seq-reset
  candidate. Only a key absent from history can confirm a
  legitimate seq reset (two consecutive polls, then wake).
- A token re-issued with seq advancing past its emit seq is a new
  assignment and wakes immediately, even inside the history window.
- Lead keys carry no seq, so lead replay suppression uses the same
  `HISTORY_S` window. A wall-clock jump backwards never extends
  suppression (negative age wakes); future-dated history entries
  are retained by pruning so skew cannot erase replay evidence.
- Corrupt state fails closed (exit 5, `sentinel-<role>.error.json`
  trace, surface BLOCKED; never restart-loop silently). Oversized
  `seen`/`recent_events` (>4096 entries) is corrupt, not trimmed.
- Explicit rearm marker (`--rearm-key`) remains the escape hatch:
  it forces one wake for a key even inside history, consumed on use.

## Fault injection (test_sentinel.py)

- A -> B after >600s -> A replaying its emit seq: no wake,
  `suppressed_replay >= 1`, `seq_resets == 0`; each drive is a
  fresh process over persisted state (restart mid-flap).
- Observed p=27741 pattern above: duplicate wake 0, missed 0.
- Re-issue with advancing seq after >600s still wakes.
- History age/count bounds; future entries kept.
- Lead replay suppressed at 1800s, not after `HISTORY_S`.
- Pre-existing contract still pinned: seq reset with a new token
  wakes, equal-seq different token wakes, missing/empty token is a
  no-op that does not advance `max_seq`, corrupt state exit 5.

## Residuals

- A genuine re-assign of the same token at a regressed seq inside
  the history window is indistinguishable from flap replay and is
  suppressed; the rearm marker or a fresh token is the escape.
- History is per-machine state; a machine with lost state baselines
  on the current token (hook/STATUS rescue covers the wait).
- `tools/agents/emergency_sentinel/manifest.json` and README are
  owned by the concurrent Gameplay liveness-wiring work and are
  intentionally not touched here; the manifest checksum for
  `sentinel.py` must be refreshed by that owner/Lead after merge
  before whole-team sync/canary claims this version.
- Not production-closed until QA verdict exact-head, Lead merge,
  and per-role sync/canary. Cron fallback stays enabled until the
  real reboot canary gate passes.

## CI note

The docs-sync `ci_build_tools` rule wants a tools README in the
diff; that README is owned by the concurrent Gameplay wiring, so
this PR declares `docs_sync: not_required` with the reason in the
PR body and ships the documentation as this file instead.
