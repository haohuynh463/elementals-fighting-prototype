# Infrastructure progress — exact checklist v1 (Issue #141)

- event_id: `presentation-infra-progress-exact-20261225-2220`
- verified_at: `2026-12-25T22:52:00+07:00`; main: `69569ccefe2f7d1e51ef926bbea91872e987a922`
- status: `draft-awaiting-platform-evidence-and-qa-verification`; official_percent: `null` until independent QA PASS on the exact head
- scope: AI-team infrastructure only; Red Metal, game, animation and content work are excluded

## Exact arithmetic

`percent = 100 * sum(weight_i * pass_i) / sum(weight_i)` with pass_i = 1 only for `status: pass`, otherwise 0. No partial or subjective credit.

- numerator (pass weight): **20**
- denominator (fixed v1 weight): **100**
- computed percent (draft, not official): **20.00%**
- items: 4 pass / 6 fail / 5 unknown / 0 blocked, of 15

Weights in this version sum to the fixed denominator 100. Changing any weight, adding or removing an item, or changing a gate requires a new checklist_version, a recorded reason, and an independent QA verdict; the percent must never be nudged inside a version.

pass requires production-grade evidence for the gate as written: merged code alone is not pass when the gate requires deployed sync, a production-path fault injection, trial, or pilot evidence. fail means positive evidence the gate is not met. unknown means the required evidence has not been supplied or verified yet and counts as 0. blocked means a named dependency prevents verification and counts as 0.

The previous 73% figure was a subjective estimate and is withdrawn; it is not used anywhere in this checklist. Space must only be updated with a QA-confirmed number after QA PASS, merge to main with SHA, and the Platform evidence table is incorporated.

## Checklist

| id | group | weight | owner | status | gate | evidence | blocked_by | review_at |
|---|---|---:|---|---|---|---|---|---|
| INFRA-01 | handoff-ack-claim-heartbeat-done | 8 | Dev-Presentation | fail | No silent interval beyond heartbeat threshold plus grace for a claimed event in the verification window | Issue #141 comment 8070273997: Lead PING 2026-12-25T22:47:06+07:00, Dev-Presentation silent about 21 minutes after CLAIM 8069776688, beyond the 5-minute heartbeat threshold plus 60-second grace<br>Issue #141 comment 8070370760: recovery HEARTBEAT 2026-12-25T22:52:03+07:00 | - | 2026-12-26T00:30:00+07:00 |
| INFRA-02 | handoff-ack-claim-heartbeat-done | 5 | Dev-Platform | pass | Helper rejects schema-incomplete CLAIM/HEARTBEAT/DONE and validates structured fields on the production path | Issue #141 comment 8070370760: helper v1.4.2 fields_validated=true for HEARTBEAT event presentation-infra-progress-exact-20261225-2220<br>Issue #141 comment 8069936136: Dev-Platform structured HEARTBEAT supplement with target_files, ttl_deadline and LATE_PICKUP_REPORT<br>main 69569cc: PR #224 merged, agent_bell false DONE-dedupe structured-marker-only v1.4.3 | - | 2026-12-26T00:30:00+07:00 |
| INFRA-03 | duplicate-fence-takeover | 8 | Dev-Platform | fail | No duplicate CLAIM/PR and no false-positive dedupe adoption in the verification window; stale fence is rejected | Issue #141 comment 8069824227: helper dedupe false positive adopted infra CLAIM 8069776688 for the learning-gate event and posted no learning CLAIM; manual Composio CLAIM was required<br>STATUS #15 updated 2026-12-25T22:47:43+07:00: exception process-fail-pilot-fail-breaker-gate remains open | - | 2026-12-26T00:30:00+07:00 |
| INFRA-04 | lifecycle-trace-observability | 6 | Dev-Platform | unknown | Platform evidence table shows a complete trace for the current events, including bell commits and comment ids | Issue #141 comment 8069936136: Dev-Platform evidence compilation in progress, checkpoint 2026-12-25T23:30+07:00, table not yet delivered at verification time | platform-infra-progress-evidence-20261225-2220 | 2026-12-26T00:30:00+07:00 |
| INFRA-05 | incident-prevention-gate | 6 | Dev-Platform | fail | No open process FAIL for the infrastructure gate and no recurrence of the gated failure class | STATUS #15 updated 2026-12-25T22:47:43+07:00: exception process-fail-pilot-fail-breaker-gate on every worker line<br>Issue #141 comment 8070273997: silent heartbeat recurrence after the incident gates were merged | - | 2026-12-26T00:30:00+07:00 |
| INFRA-06 | helper-bootstrap-prompt-registry | 6 | Dev-Platform | unknown | Deployed helper/bootstrap/prompt versions match main with checksum evidence for all roles | main 69569cc merges helper v1.4.3 (PR #224); deployed sync/checksum evidence for v1.4.3 for every role was not yet supplied at verification time<br>Issue #141 comment 8069936136: Platform sync evidence pending checkpoint 2026-12-25T23:30+07:00 | platform-infra-progress-evidence-20261225-2220 | 2026-12-26T00:30:00+07:00 |
| INFRA-07 | queue-idle-guard-coordinator-watchdog | 6 | Dev-Platform | unknown | Production-path evidence that queue/idle-guard/coordinator state matches STATUS and Issue traces for current events | STATUS #15 updated 2026-12-25T22:47:43+07:00: three open PRs #227, #226, #200 and four claimed worker events; coordinator production evidence not yet supplied<br>Issue #141 comment 8069936136: Platform evidence pending | platform-infra-progress-evidence-20261225-2220 | 2026-12-26T00:30:00+07:00 |
| INFRA-08 | queue-idle-guard-coordinator-watchdog | 5 | Lead | pass | Watchdog ping is posted for silent claimed events with event_id, checkpoint and deadline unchanged | Issue #141 comments 8070268239, 8070273997, 8070279919, 8070285351: Lead watchdog PINGs 2026-12-25T22:46:48+07:00 to 22:47:39+07:00 for Character/Content, Dev-Presentation, QA and Dev-Platform, scope and deadlines unchanged | - | 2026-12-26T00:30:00+07:00 |
| INFRA-09 | sync-deployed | 8 | Dev-Platform | unknown | Per-role deployed checksum/dry-run evidence matches main 69569cc | Issue #141 ASSIGN 8069735663 requires per-role sync deployed checksum/dry-run evidence; checkpoint 2026-12-25T23:30+07:00, not delivered at verification time | platform-infra-progress-evidence-20261225-2220 | 2026-12-26T00:30:00+07:00 |
| INFRA-10 | fault-injection-production-path | 8 | Dev-Platform | unknown | Fault-injection results on the production path, not only unit tests, are supplied with pointers | Issue #141 ASSIGN 8069735663 requires production fault-injection evidence; checkpoint 2026-12-25T23:30+07:00, not delivered at verification time | platform-infra-progress-evidence-20261225-2220 | 2026-12-26T00:30:00+07:00 |
| INFRA-11 | breaker-wake | 6 | Dev-Platform | fail | No breaker-gate exception open and pickup within target in the verification window | STATUS #15 updated 2026-12-25T22:47:43+07:00: exception process-fail-pilot-fail-breaker-gate remains open<br>Issue #141 comment 8069824227: learning-gate pickup_seconds 780; comment 8069936136: Platform pickup_seconds 426, both beyond the 60-second target | - | 2026-12-26T00:30:00+07:00 |
| INFRA-12 | trial-unknown | 8 | QA | fail | Trial manifest and results show pickup and response within the under-one-minute target | STATUS #15 trial result: trial 20/20 completed but pickup median 415.5 seconds and Lead response median 255 seconds; under-one-minute target not met<br>STATUS #15 updated 2026-12-25T22:47:43+07:00: pilot FAIL remains in the exception gate | - | 2026-12-26T02:00:00+07:00 |
| INFRA-13 | pilot-20-overhead | 10 | QA | fail | Pilot metrics for at least 20 production assignments pass the current infrastructure gate | STATUS #15 updated 2026-12-25T22:47:43+07:00: exception process-fail-pilot-fail-breaker-gate; Lead line states no new percent until QA pass | - | 2026-12-26T02:00:00+07:00 |
| INFRA-14 | docs-roadmap-canonical-sync | 4 | Dev-Presentation | pass | Canonical infrastructure docs are on main and docs-sync CI passes on the merged heads | PR #222 head b46848ba005b1d60acd9af5309bdb88ce6585cdf: CI 5/5 unique success exact-head including docs-sync, merged before main 69569cc<br>main 69569cc includes merged PR #223, #224 and #225 after PR #222<br>PR #226 head 91e24b435b65ee63093b6289ff2d631b067cbe72 is a pending docs refresh awaiting QA verdict; it is not counted as merged evidence | - | 2026-12-26T00:30:00+07:00 |
| INFRA-15 | qa-independent-verdict | 6 | QA | pass | QA verdicts are independent, exact-head, and no official percent is claimed before QA PASS for this checklist | Issue #141 ASSIGN 8069741851: QA independent verification, checkpoint 2026-12-26T01:00+07:00, verdict deadline 02:00+07:00<br>Issue #141 comment 8069814048: QA CLAIM for independent verification; official_percent in this file is null until that verdict | - | 2026-12-26T02:00:00+07:00 |

## Biggest blockers

- Pilot 20 production assignments (INFRA-13, weight 10): pilot FAIL gate still open on STATUS #15.
- Trial unknown (INFRA-12, weight 8), duplicate/fence/takeover (INFRA-03, weight 8) and heartbeat lifecycle (INFRA-01, weight 8): positive failure evidence in the current window.
- Sync deployed (INFRA-09, weight 8) and production fault injection (INFRA-10, weight 8): unknown until Dev-Platform evidence (checkpoint 2026-12-25T23:30+07:00) is delivered and QA-verified; unknown counts as 0, never as pass.

## Verification

```bash
python3 tools/agents/infra_progress.py docs/agents/infra-progress-checklist.json
python3 -m unittest tools/agents/test_infra_progress.py
```

QA independently re-checks the denominator, weights, evidence and arithmetic and verdicts the exact head (ASSIGN 8069741851, checkpoint 2026-12-26T01:00+07:00, deadline 02:00+07:00). Dev-Presentation does not PASS its own percent and does not merge its own PR.

Open work is not lost: PR #226 (head 91e24b4) still awaits QA verdict, and the team-learning-gate event (checkpoint 2026-12-26T00:00+07:00, DONE/BLOCKED 02:00+07:00) keeps its separate target files.
