# Queue / STATUS / Space reconcile — 2026-12-25 18:09 slice

Issue #141, event `presentation-queue-status-space-reconcile-20261225-1809`
(Dev-Presentation). Evidence checked through Composio MCP against
STATUS #15 (updated `2026-12-25T18:22:39+07:00`), Issue #141 comments
up to `8064607565` (18:23:56+07), open pull requests, and `main`
commit list. This document is a reconcile snapshot, not a gate
declaration: the process FAIL / pilot FAIL / breaker gate exception
recorded on STATUS #15 stays open, and nothing here declares the
infrastructure, incident, or lifecycle gates production-closed.

## Verdict in one line

STATUS #15 matches GitHub on `main` and open-PR count at its
18:22:39+07 update, but three role lines still say `next: claim-...`
after real CLAIMs landed, the agent-status tokens for two assigned
roles read `0`, and the progress Space could not be read from the
Dev-Presentation account at all — so Space evidence is **unknown**,
not matching, until Lead supplies a snapshot or access.

## Queue reconcile table

| Queue item (event_id) | Owner | blocked_by | Checkpoint / deadline (+07) | Evidence | QA / merge / sync gate | Real GitHub state | Stale / missing / duplicate |
|---|---|---|---|---|---|---|---|
| `gameplay-watchdog-takeover-production-20261225-1809` | Dev-Gameplay | none (PR #214 merged `5cd2e50`) | 19:30 / 21:00 25/12 | ASSIGN `8064323917`, PING `8064374213`, CLAIM `8064514076` | QA verdict + Lead merge + deployed sync checksum/dry-run evidence | claimed; PR #217 opened after the 18:23 evidence cut, awaiting QA/merge/sync evidence | STATUS `next: claim-watchdog-...` is stale: CLAIM already exists |
| `presentation-queue-status-space-reconcile-20261225-1809` (this slice) | Dev-Presentation | none | 19:30 / 21:00 25/12 | ASSIGN `8064329351`, PING `8064379655`, CLAIM `8064551390`, bell claim `cd484d91a251de619ee57a01ba652202742d3e3b` | QA verdict exact-head + Lead merge; no deployed sync (docs only) | claimed, this PR is the candidate | STATUS `next: claim-queue-...` is stale: CLAIM already exists |
| `platform-sync-deployed-lifecycle-watchdog-20261225-1822` | Dev-Platform | none (PR #215/#216 merged `3282e77`) | 19:30 / 21:00 25/12 | ASSIGN `8064573825` | QA production-evidence gate + checksum/dry-run/fault-injection trace on the deployed path | assigned, no CLAIM seen up to `8064607565` | not stale yet at check time; becomes pickup-late if unclaimed past the Lead ping window |
| `qa-postmerge-pr215-pr216-production-gate-20261225-1822` | QA | `platform-sync-deployed-lifecycle-watchdog-20261225-1822` for the production-evidence part; post-merge `main` check starts now | 19:30 / 21:00 25/12 | ASSIGN `8064580047`, CLAIM `8064607565` | verdict PASS/FAIL on `main` `3282e77`; merged ≠ deployed ≠ production-closed | claimed after the STATUS update | STATUS `next: claim-postmerge-...` was accurate at 18:22:39, stale after CLAIM `8064607565` at 18:23:56 |
| `content-red-metal-model-sheet-plan-20261225-1725` | Character/Content | motion-reference package was split into 3 parts by Lead (RESUME `8064236729`); PR #200 merge gated on QA visual gate + Hào direction approval | 18:30 / 20:30 25/12 | HEARTBEAT `8064548610`, PR #200 head `950eca7397f3d23a3d65b9021fc164d93ab1da33` | QA visual gate + Hào approval before any PR #200 merge | working; PR #200 is the only open PR | STATUS checkpoint `18:30` vs heartbeat `next_checkpoint_at: 2026-12-25T20:30:00+07:00` disagree — Lead to confirm which checkpoint governs |
| PR #214 coordinator takeover (merged) | Dev-Gameplay | — | — | QA PASS `8064061778`, squash-merge `5cd2e50f6f5f1890b0a9315f59f79e2f9e1bc440` | merged; residual: watchdog production wiring is the Gameplay slice above | closed/merged, **not ready** | must not reappear as ready in queue/Space |
| PR #215 incident-gate wiring (merged) | Dev-Presentation | — | — | QA PASS `8064307479`, squash-merge `515fe3db45b66660d07ee365e8a298d8fd455d08` | merged; residual: first real run on a later PR/push is the production evidence (QA slice above) | closed/merged, **not ready** | docs lag fixed by this slice (`docs/INCIDENT_GATE.md`); gate itself not declared production-closed |
| PR #216 lifecycle wiring (merged) | Dev-Platform | — | — | QA PASS `8064386792`, squash-merge `3282e77b051b5a04b4142133e162697436ecbf30` | merged; residual: deployed sync + payload-path cutover is the Platform slice above | closed/merged, **not ready** | must not reappear as ready in queue/Space |
| Process / pilot / breaker gate | Lead (exception owner on STATUS) | production evidence from the slices above | review at each checkpoint | STATUS `exception:process-fail-pilot-fail-breaker-gate` on every role line | pilot + breaker evidence, not a docs claim | open | any Space/queue text saying the infrastructure gate passed would be stale/wrong |

No duplicate CLAIM was found for this event before CLAIM
`8064551390`, and no second PR for this slice existed at check time
(open PR list then contained only PR #200; PR #217 appeared afterwards).

## STATUS #15 evidence

Checked fields at STATUS updated `2026-12-25T18:22:39+07:00`:

- `main: 3282e77` — **matches** GitHub: `main` head
  `3282e77b051b5a04b4142133e162697436ecbf30` (PR #216 squash-merge),
  preceded by `515fe3d` (PR #215) and `5cd2e50` (PR #214).
- `open_PRS: 1` — **matches**: only PR #200 is open.
- Role states/events/checkpoints/deadlines — match the ASSIGN
  comments listed in the table, with these discrepancies for Lead to
  fix through `lead_automation` (Dev-Presentation does not edit
  STATUS #15):
  1. `Dev-Gameplay` and `Dev-Presentation` lines still read
     `state:assigned; next:claim-...` although CLAIMs `8064514076`
     and `8064551390` predate the STATUS update. Expected:
     `state:claimed` (or `working`) and a `next:` naming the
     checkpoint deliverable, not the claim.
  2. `QA` line `next:claim-postmerge-...` became stale at 18:23:56
     when CLAIM `8064607565` landed; same fix as above.
  3. `agent-status: seq=977 g=0 p=0 t=0 q=15077 c=0 l=0` — tokens
     `p=0` (Presentation) and `t=0` (Platform) read as "no work"
     while both roles are assigned. If `0` is the agreed idle token,
     assigned roles need a distinguishing token or the seq line will
     keep hiding live assignments from token-based wake checks.
  4. `Character/Content` checkpoint `18:30` on STATUS vs
     `next_checkpoint_at 20:30` in HEARTBEAT `8064548610` — one of
     the two is stale; Lead/Content to confirm.
- The earlier STATUS revision (updated 18:12:28+07, `main: 5cd2e50`,
  `open_prs: 3`) was superseded within ~10 minutes by the
  PR #215/#216 merges; any consumer caching that revision would
  report two already-merged PRs as awaiting QA. Queue consumers
  must key on `updated:` + `main`, not on role lines alone.

## Space evidence

The progress Space could **not** be read from the Dev-Presentation
account: the artifact catalog visible to this account contains no
Elementals progress Space (checked at reconcile time). Therefore:

- Percentage, last-updated stamp, and done/stuck/next content are
  **unverified** — this slice does not claim they match GitHub.
- Proposed snapshot text for whoever owns the Space, in plain
  language, valid as of the evidence above:

  > Đã xong: PR #214, #215, #216 đã qua QA và merge vào main
  > `3282e77`; chỉ còn PR #200 đang mở (chờ QA hình ảnh + Hào duyệt
  > hướng). Đang làm tới 21:00 tối nay: Gameplay nối watchdog
  > production, Platform đồng bộ bản deployed, QA kiểm chứng
  > production sau merge, Presentation đối chiếu hàng đợi/docs.
  > Content làm Red Metal tới 20:30. Chưa đạt: cổng quy trình/pilot/
  > breaker vẫn mở; merge chưa đồng nghĩa production đã đóng — còn
  > chờ bằng chứng chạy thật trên đường deployed.

- Enforcement gap: until the Space is readable by the reconciling
  role (or Lead pastes a dated snapshot into Issue #141), Space
  drift is undetectable by workers and this check stays advisory.

## Incident-gate docs check

- Core (PR #212, merged `0e12ca1`): `docs/INCIDENT_GATE.md` described
  the record fields, closure gate, validator and CI accurately.
- Wiring (PR #215, merged `515fe3d`): the workflow now runs on every
  PR, rejects incomplete closure declarations in PR title/body,
  scans record directories with an explicit count, and rejects
  deleted record files — but `docs/INCIDENT_GATE.md` was **not**
  updated in PR #215 (wiring was documented only in
  `tools/incident_gate/README.md`). This slice updates
  `docs/INCIDENT_GATE.md` to match; the part that was "awaiting QA
  PR #215" at ASSIGN time is now merged, and the remaining residual
  is production evidence on the next real PR/push, owned by the QA
  post-merge slice — not by this docs change.

## Negative cases (reconcile fault injection)

Machine-readable checklist. Each case must be flagged by a reconcile
pass; a pass that reports "all matching" on any of these inputs is a
failed reconcile. This slice ships the checklist as docs (target
files are docs-only), so enforcement is **advisory** until a
validator lands — proposed enforcement point: a
`tools/lead_automation/reconcile_check.py` (or extension of the
existing watchdog validator) run in CI on STATUS/queue snapshot
files, exit `2` on any flagged case, with these cases as its
fault-injection matrix. Prompt/docs-only enforcement is explicitly
not claimed as a fix.

```json
{
  "reconcile_negative_cases": [
    {"id": "queue-stale-merged-ready", "input": "queue item for PR #215 still marked ready after merge 515fe3d", "expected": "flag stale: merged item must leave the ready queue"},
    {"id": "status-seq-old", "input": "STATUS revision updated 18:12:28 main 5cd2e50 open_prs 3 used after 18:22:39 revision main 3282e77 open_prs 1", "expected": "flag stale: superseded STATUS revision, re-read before acting"},
    {"id": "space-older-than-evidence", "input": "Space snapshot timestamp older than latest merge/CLAIM evidence it contradicts", "expected": "flag stale: Space must be refreshed or marked unknown"},
    {"id": "space-unreadable-claimed-matching", "input": "reconcile claims Space matches without reading it", "expected": "flag missing evidence: unknown is not matching"},
    {"id": "decision-missing-owner", "input": "approved decision/queue item without owner", "expected": "flag missing field: owner required"},
    {"id": "decision-missing-blocked-by", "input": "queue item without blocked_by (use explicit none)", "expected": "flag missing field: blocked_by required"},
    {"id": "decision-missing-deadline", "input": "queue item without deadline/review time", "expected": "flag missing field: deadline required"},
    {"id": "decision-missing-evidence", "input": "queue item marked done/merged without comment/PR/commit evidence", "expected": "flag missing field: evidence required"},
    {"id": "claim-exists-next-says-claim", "input": "STATUS next:claim-... while a CLAIM comment for the event exists", "expected": "flag stale: role state must advance past assigned"},
    {"id": "assigned-token-zero", "input": "assigned role with agent-status token 0 (idle token)", "expected": "flag mismatch: assignment invisible to token wake checks"},
    {"id": "duplicate-claim-same-event", "input": "two CLAIMs from the same role for one event_id", "expected": "flag duplicate: earliest CLAIM wins, later run exits quietly"},
    {"id": "gate-declared-closed-docs-only", "input": "queue/Space text declares process/pilot/breaker gate passed citing only docs", "expected": "flag advisory enforcement: production evidence required"}
  ]
}
```

## Residual

- Space unreadable from this account (above) — needs Lead snapshot
  or access before Space matching can ever be verified by workers.
- STATUS discrepancies 1–4 need Lead/`lead_automation` correction;
  this slice does not edit STATUS #15.
- Reconcile enforcement is advisory until the proposed validator
  exists; the checklist above is its acceptance matrix.
- Production evidence for incident/lifecycle gates remains with the
  QA post-merge and Platform sync slices; merged ≠ production-closed.
