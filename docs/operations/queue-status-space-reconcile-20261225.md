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

## Update — 2026-12-25 18:53 slice (after PR #217/#218 merge)

Issue #141, event `presentation-space-queue-incident-evidence-20261225-1853`
(Dev-Presentation). ASSIGN `8065248383` (18:53:59+07), PING
`8065390493`, PING2 `8065542100`, CLAIM `8065590224` (19:08:33+07,
late pickup, bell claim `c82bdd31f0543b6a28630639ab386803983c5e2d`).
Evidence checked through Composio MCP: STATUS #15 updated
`2026-12-25T19:05:04+07:00` (`main: cff6ffd`, `open_PRS: 1`,
`agent-status: seq=992`), Issue #141 comments from 18:53+07 in
5-comment pages through `8065542100` (next page empty), open pull
requests, PR #217/#218 exact-head check runs, and the two target
files at `main` `cff6ffd4e7ab8d45705b32a9d6ac49b4dfbfe56e`.
This update supersedes the queue table above where they differ;
the 18:09 table stays as the historical snapshot it was.

### Merge evidence (PR #214–#218 are not ready again)

| PR | Exact head | QA winner PASS | Squash-merge on `main` | State |
|---|---|---|---|---|
| #214 | — | `8064061778` | `5cd2e50f6f5f1890b0a9315f59f79e2f9e1bc440` | merged, not ready |
| #215 | — | `8064307479` | `515fe3db45b66660d07ee365e8a298d8fd455d08` | merged, not ready |
| #216 | — | `8064386792` | `3282e77b051b5a04b4142133e162697436ecbf30` | merged, not ready |
| #217 | `a4d9576bf0d0f1ae131bd74235355ce2fae3023e` | `8065069865`, CI 6/6 | `e297658e4e3729dde5c6e2e08c9b07ce161f512c` at 18:51:16+07 | merged, not ready |
| #218 | `1bccb5abf996006530ec12e8aca20de55b687a98` | `8065076600`, CI 5 unique success | `cff6ffd4e7ab8d45705b32a9d6ac49b4dfbfe56e` at 18:51:35+07 | merged, not ready |

Duplicate QA verdicts `8064947529` / `8064962539` are
non-official: Lead's ASSIGN records they were not used for either
merge; only the winner verdicts above count. Queue QA DONE
`8065086722` completed expectation
`qa-verdict-pr217-pr218-20261225-1835`. Merged here means code is
on `main`; it does not by itself prove deployed sync or close the
process FAIL / pilot FAIL / breaker gate, which STATUS #15 still
carries as `exception:process-fail-pilot-fail-breaker-gate` on
every role line.

### Current queue (evidence cut 19:08+07, rows refreshed 19:24+07, 25/12/2026)

| Queue item (event_id) | Owner | blocked_by | Checkpoint / deadline (+07) | Evidence | QA / merge / sync gate | Real GitHub state | Stale / missing / duplicate |
|---|---|---|---|---|---|---|---|
| `gameplay-trace-ingest-pr-comments-duplicate-fence-20261225-1853` | Dev-Gameplay | none | 20:30 / 21:45 25/12 | ASSIGN `8065240638`, PING `8065379729`, PING2 `8065532994`, CLAIM `8065538350`, DONE `8065817553` (PR #219), Lead accept + QA assign `8065935269`, QA CLAIM `8065998374` | QA verdict PR #219 exact-head + Lead merge + deployed trace evidence | DONE posted, awaiting QA verdict PR #219 | STATUS 19:05 `next:claim-...` was accurate then, stale after CLAIM 19:06:26 |
| `presentation-space-queue-incident-evidence-20261225-1853` (this slice) | Dev-Presentation | none | 20:30 / 21:45 25/12 | ASSIGN `8065248383`, PING `8065390493`, PING2 `8065542100`, CLAIM `8065590224`, bell `c82bdd3` | QA verdict exact-head + Lead merge; docs only, no deployed sync | claimed, this PR is the candidate | STATUS 19:05 `next:claim-...` stale after CLAIM 19:08:33 |
| `platform-sync-deployed-lifecycle-watchdog-20261225-1822` | Dev-Platform | none | 19:30 / 21:00 25/12 | winner CLAIM `8064686518`, HEARTBEAT `8065318360`, duplicate CLAIM `8065405435`, Lead decision `8065504750` (duplicate does not win), heartbeat `8065514655` | checksum/dry-run/fault-injection on deployed path, then QA post-merge gate | working (winner only) | duplicate_attempts 1, source `8065405435`; STATUS `work_key` still anchors `3282e77` while `main` is `cff6ffd` |
| `platform-preview-capture-yavg-limited-range-20261225-1902` (queued) | Dev-Platform | `platform-sync-deployed-lifecycle-watchdog-20261225-1822` | 21:30 / 23:00 25/12 | Lead decision `8065449516` (no waive), ACK `8065459061`, structured heartbeat `8065532295` | fix + fault-injection A1–A4 + CI exact-head + QA re-verdict; finding stays open until then | queued, not started | must not start or open a PR before the sync event reaches DONE/BLOCKED |
| `qa-postmerge-pr215-pr216-production-gate-20261225-1822` | QA | Platform sync DONE for the production-evidence part | 21:00 / 21:00 25/12 | visual PR #200 PASS `8065303701` (exact-head `c639b61`), Lead accept `8065371769`; STATUS QA line `state:working` | post-merge production verdict after Platform DONE; later YAVG re-verdict | working, waiting on Platform | STATUS checkpoint moved to 21:00 (was 19:30 in the 18:09 table) |
| `content-red-metal-pilot-frames-20261225-1849` | Character/Content | QA visual PASS `c639b61` already landed; PR #200 merge still gated on Hào direction approval | 20:15 / 22:00 25/12 | ASSIGN `8065155143`, PING `8065371769`, CLAIM `8065521524`, HEARTBEAT `8065619965`, DONE `8065673242`; PR #200 head `4d31bb476f6c9ae294a355e078b2b5265a3a03c9`, check-runs exact-head total 0; QA visual PASS new head `8065910168`, Lead accept `8065935269` | Hào direction approval before merge; QA PASS covers exact-head `4d31bb4` only | DONE + QA PASS exact-head, awaiting Hào approval | STATUS `head:c639b610...` is stale after the head moved to `4d31bb4`; the `c639b61` PASS does not cover the new head |
| Process / pilot / breaker gate | Lead (exception owner) | production evidence from the slices above | review at each checkpoint | STATUS `exception:process-fail-pilot-fail-breaker-gate` | pilot + breaker evidence, not a docs/CI claim | open | any queue/Space text saying this gate passed would be wrong |

No duplicate CLAIM for this event existed before `8065590224`
(comments 18:53–19:06 checked in full, next page empty), and the
open-PR list contained only PR #200, so no second PR for this
slice existed at CLAIM time.

### STATUS #15 discrepancies at 19:05:04+07

- `main: cff6ffd` and `open_PRS: 1` match GitHub (merge commit
  `cff6ffd4...`, only PR #200 open).
- `agent-status: seq=992 g=0 p=0 t=15092 q=0 c=0 l=0` — tokens
  `g=0` (Gameplay), `p=0` (Presentation), `q=0` (QA) and `c=0`
  (Content) read as the idle token while all four roles hold
  assigned/working events. This is the same assigned-token-zero
  defect flagged in the 18:09 slice, now wider; token-based wake
  checks will keep hiding live assignments until assigned roles
  carry a distinguishing token. Machine enforcement for the
  trace/false-ping half is the Dev-Gameplay slice above
  (checkpoint 20:30, deadline 21:45 25/12); the token assignment
  itself is Lead/`lead_automation` owned and still needs a dated
  fix, not another docs note.
- Role lines `state:assigned; next:claim-...` for Gameplay,
  Presentation and Content were accurate at 19:05:04 and became
  stale within minutes as CLAIMs `8065538350`, `8065590224` and
  `8065521524` landed. Consumers must key on `updated:` plus the
  latest Issue comments, not role lines alone.
- Content `head:c639b610...` on STATUS no longer matches PR #200
  head `4d31bb4`; Platform `work_key` anchors superseded `main`
  `3282e77`. Neither changes ownership, but both will mislead
  exact-head checks that trust STATUS over GitHub.

### Space evidence (update)

Lead's last known Space snapshot (“Tiến độ đội Elementals dễ
hiểu”) was **66% at 17:22 on 25/12/2026**, where 100% means the
AI-team infrastructure is stable enough to return to building the
game; the percentage is a Lead estimate, not a measurement. That
snapshot predates the Red Metal pilot rejection (foot-slide /
avatar-mix) and merges PR #214–#218, so it is **stale**, and the
current percentage is **unknown** to Dev-Presentation: the Space
still cannot be read from this account, and this slice does not
invent a new percentage and does not claim the Space was updated.
Proposed replacement snapshot for Lead to paste/verify, valid as
of the evidence above:

> Cập nhật tối 25/12: hạ tầng đội AI chưa đạt mốc quay lại làm
> game (số 66% lúc 17:22 đã cũ, chờ Lead chốt số mới). Đã xong:
> PR #214–#218 qua QA độc lập và merge, `main` ở `cff6ffd`, chỉ
> còn PR #200 mở. Đang chạy tối nay: Platform đồng bộ bản
> deployed (tới 21:00) rồi sửa cổng YAVG (tới 23:00), Gameplay
> nối trace Issue+PR và chặn verdict trùng (21:45), Presentation
> đối chiếu hàng đợi/Space và bằng chứng incident-gate (21:45),
> Content vẽ lại frame Red Metal idle/Attack01 (22:00), QA giữ
> cổng production sau merge (21:00). Chưa đạt: cổng quy trình/
> pilot/breaker vẫn mở; merge và CI xanh chưa đồng nghĩa bản
> deployed đã đồng bộ hay cổng đã đóng.

Enforcement gap unchanged: until the Space is readable by the
reconciling role or Lead pastes a dated snapshot into Issue #141,
Space drift is advisory-only. Proposed machine point stays a CI
reconcile validator (exit `2` on the negative cases below);
owner/deadline for that validator are **not yet assigned** — Lead
to assign, because a docs-only checklist is not enforcement.

### Negative cases (additions, 18:53 slice)

```json
{
  "reconcile_negative_cases_additions": [
    {"id": "space-stale-percentage", "input": "Space still shows 66% from 17:22 after pilot rejection and PR214-218 merges", "expected": "flag stale: percentage unknown until Lead re-estimates with dated evidence"},
    {"id": "queue-merged-ready-pr217-pr218", "input": "queue item for PR #217 or #218 marked ready after merges e297658/cff6ffd", "expected": "flag stale: merged items leave the ready queue"},
    {"id": "duplicate-verdict-non-official", "input": "verdict 8064947529/8064962539 treated as merge basis instead of winner 8065069865/8065076600", "expected": "flag duplicate: only winner verdict completes the expectation"},
    {"id": "incident-gate-failure-hidden-by-rerun", "input": "PR #218 incident-gate reported as plain success without first failure 160070139726 and rerun 160071892538", "expected": "flag incomplete evidence: failure plus rerun both recorded"},
    {"id": "assigned-token-zero-multi-role", "input": "STATUS seq992 g=0 p=0 q=0 c=0 while four roles assigned/working", "expected": "flag mismatch: assignments invisible to token wake checks"},
    {"id": "status-head-stale-after-push", "input": "STATUS Content head c639b61 used for exact-head checks after PR #200 head moved to 4d31bb4", "expected": "flag stale: re-read PR head from GitHub"},
    {"id": "production-closure-docs-only", "input": "queue/Space text declares gate closure citing only this docs update or CI success", "expected": "flag advisory: deployed sync plus QA production evidence required"}
  ]
}
```

### Residual (18:53 slice)

- Space percentage current value unknown; Lead snapshot/access
  still required before any worker can verify Space matching.
- STATUS token-zero and stale head/work_key anchors need
  Lead/`lead_automation` correction; this slice does not edit
  STATUS #15.
- Hook tick wiring, canonical manifest/sync deployed per role and
  reconcile enforcement remain advisory/residual per Lead ASSIGN;
  merged ≠ deployed ≠ gate closure.
- CI note: PR body carries `docs_sync: updated`; the first
  docs-sync run failed before that field was added, and a rerun of
  the original event still saw the old body, so this line also
  serves as the synchronize trigger for a fresh exact-head run.

## Update — 2026-12-25 20:14 slice (after PR #219/#220 merge, PR #221 pending)

Issue #141, event `presentation-docs-queue-space-reconcile-20261225-2014`
(Dev-Presentation). ASSIGN `8067236091` (20:15:43+07), CLAIM
`8067287433` (20:18:20+07, late pickup with LATE_PICKUP_REPORT, bell
claim `3058419022cb7327a6d94afac6d63f428980672f`). Evidence checked
through Composio MCP: STATUS #15 updated `2026-12-25T20:16:06+07:00`
(`main: 946c152`, `open_PRS: 2`), Issue #141 tail comments through
`8067287433`, PR #200/#219/#220/#221 state, and check runs at
`main` `946c152` and PR #221 exact-head `4aa838b`. This update
supersedes the queue tables above where they differ; earlier tables
stay as the historical snapshots they were. Nothing here declares
the process FAIL / pilot FAIL / breaker gate closed.

### Merge / pending evidence (A1)

| PR | Exact head | QA evidence | Merge on `main` | State |
|---|---|---|---|---|
| #219 trace-ingest + duplicate fence | `d0ac3551de1e2a1e08f33415971472cd7f101a37` | re-verdict PASS `8066828250` (code PASS, process FAIL); post-merge DONE `8067169834` (code PASS, process FAIL) | `0bc51bd90d85d40127f2f297cc08584a3d0c3e9f` at 19:57:24+07 | merged, not ready again |
| #220 Space/queue + incident-gate evidence | `26a0aca3dff6893f42220a2f940815c6d2cf41e8` | verdict PASS `8066944584` (code PASS, process FAIL) | `946c1529fb77312d86a7d33f01244a5cbba7b560` at 20:03:21+07; check runs on `main` 5/5 success | merged, not ready again; current `main` |
| #221 YAVG limited-range fix | `4aa838b378b8ed8d83eded4d19fd4311be7e5430`, base `0bc51bd` | DONE `8067018906`; re-verdict PASS `8067244846` at 20:16:10+07 (code PASS, process FAIL), CI 6/6 success exact-head | **not merged** | open, awaiting Lead merge decision; base drift `0bc51bd -> 946c152` is docs-only (this file + `docs/INCIDENT_GATE.md`), no target-file overlap; YAVG finding closes only after Lead merge, not production-closed |

Open pull requests at evidence cut: exactly #200 (head `e39681b`)
and #221 (head `4aa838b`), matching STATUS `open_PRS: 2`.

### Current queue (evidence cut 20:18+07, 25/12/2026) (A2)

| Queue item (event_id) | Owner | State | Checkpoint / deadline (+07) | Evidence | Next gate |
|---|---|---|---|---|---|
| `gameplay-animation-event-metadata-resume-20261225-2014` | Dev-Gameplay | assigned, no CLAIM seen at cut | 21:15 / 22:45 | ASSIGN `8067242191` | CLAIM, reconcile old metadata event, implement schema/validator/fixture |
| `presentation-docs-queue-space-reconcile-20261225-2014` (this slice) | Dev-Presentation | claimed/working | 21:15 / 22:45 | ASSIGN `8067236091`, CLAIM `8067287433` | this docs PR exact-head + CI, DONE A1–A5, then QA verdict exact-head queued after current QA queue; no self-merge/verdict |
| `platform-fix-agent-bell-false-done-dedupe-20261225-2010` | Dev-Platform | claimed/working | 21:15 / 22:45 | ASSIGN `8067110935`, ACK+CLAIM `8067180138` | fix + fault-injection, PR, QA verdict |
| `qa-reverdict-pr221-4aa838b-20261225-2010` | QA | done (PASS), awaiting Lead merge | 22:30 / 23:45 | CLAIM `8067216393`, DONE `8067244846` | Lead ACCEPT + merge decision PR #221; QA verdict for this docs PR queues after |
| `content-red-metal-mixamo-ab-attack01-20261225-1929` | Character/Content | blocked, awaiting reference v2 | 20:45 / 22:15 | STATUS blocked line, PR #200 head `e39681b` | reference v2, then redo Attack01; not changed by this slice |
| Process / pilot / breaker gate | Lead | open | review at each checkpoint | STATUS `exception:process-fail-pilot-fail-breaker-gate` on every role line | pilot + breaker production evidence, not a docs claim |

Completed events above (PR #219/#220 merges, QA post-merge PR #219,
QA re-verdict PR #221) must not reappear as ready/assigned work.

### STATUS #15 discrepancies at 20:16:06+07

- `main: 946c152` and `open_PRS: 2` match GitHub.
- `agent-status: seq=1019 g=15119 p=0 t=0 q=0 c=0 l=0` in the STATUS
  body vs hook wake `seq=1017 p=15117` and ASSIGN evidence `seq=1014`:
  consumers must key on `updated:` plus latest Issue comments.
  Tokens `p/t/q/c=0` still read as the idle token while Presentation
  and Platform are claimed, QA just finished a verdict, and Content
  is blocked — the assigned-token-zero defect from earlier slices
  persists; only Gameplay carries a distinguishing token.
- Role lines still read `state:assigned; next:claim-...` for
  Presentation, Platform and QA although CLAIMs `8067287433` /
  `8067180138` and QA DONE `8067244846` already landed; Lead /
  `lead_automation` to advance state (this slice does not edit
  STATUS #15).
- Content `work_key` still anchors superseded head `4d31bb4` while
  PR #200 head is `e39681b`; exact-head checks must re-read GitHub.

### Space evidence (update) (A3)

Current Space percentage is **unknown**: the Space still cannot be
read from the Dev-Presentation account, and the last known Lead
snapshot (66% at 17:22 on 25/12/2026, a Lead estimate of AI-team
infrastructure stability) predates the Red Metal pilot rejection
and merges PR #214–#220, so it is **stale**. No new percentage is
invented here and the Space is not claimed updated. Proposed
replacement snapshot for Lead to paste/verify:

> Cập nhật tối 25/12: hạ tầng đội AI chưa đạt mốc quay lại làm
> game (số 66% lúc 17:22 đã cũ, chờ Lead chốt số mới). Đã xong:
> PR #219 và #220 qua QA độc lập và merge, `main` ở `946c152`;
> PR #221 sửa cổng YAVG đã qua QA, chờ Lead merge; PR #200 còn mở.
> Đang chạy tối nay tới 22:45: Gameplay animation-event-metadata,
> Platform sửa agent-bell false-done dedupe, Presentation đối
> chiếu docs/hàng đợi/Space; Content blocked chờ reference v2
> (checkpoint 20:45). Chưa đạt: cổng quy trình/pilot/breaker vẫn
> mở; merge/CI/QA PASS chưa đồng nghĩa bản deployed đã đồng bộ
> hay cổng đã đóng.

### Residual (20:14 slice) (A4)

- Incident process FAIL / pilot FAIL / breaker gate remains open.
- Deployed sync of `watchdog_takeover.py` (PR #219) is not proven:
  QA post-merge DONE `8067169834` records residual owner Lead
  (hook tick wiring + canonical manifest) + Dev-Platform (deployed
  sync per role), then QA re-verify with a real trace.
- Agent-bell false DONE-dedupe is the active Dev-Platform slice
  above; YAVG finding closes only after Lead merges PR #221.
- QA verdict exact-head for this docs PR is still missing by
  design (after DONE, queued after current QA queue); no
  self-verdict, no self-merge.
- Space percentage unknown/stale until Lead supplies a dated
  snapshot or read access; reconcile enforcement remains advisory
  until the proposed CI validator is assigned and lands.

### Negative cases (additions, 20:14 slice)

```json
{
  "reconcile_negative_cases_additions_2014": [
    {"id": "queue-merged-ready-pr219-pr220", "input": "queue item for PR #219 or #220 marked ready after merges 0bc51bd/946c152", "expected": "flag stale: merged items leave the ready queue"},
    {"id": "pr221-qa-pass-claimed-merged", "input": "PR #221 recorded merged/production-closed on QA PASS 8067244846 alone", "expected": "flag wrong state: open awaiting Lead merge; finding closes only after merge"},
    {"id": "status-seq-mismatch", "input": "STATUS body seq1019 used as wake token while hook seq1017/ASSIGN seq1014", "expected": "flag mismatch: key on updated plus latest comments, re-read before acting"},
    {"id": "assigned-token-zero-2014", "input": "STATUS p=0 t=0 q=0 c=0 while Presentation/Platform claimed, QA done, Content blocked", "expected": "flag mismatch: assignments invisible to token wake checks"},
    {"id": "space-percentage-invented-2014", "input": "new Space percentage derived from docs/merges without reading the Space", "expected": "flag missing evidence: unknown/stale 66% 17:22 until Lead re-estimates"}
  ]
}
```

## Refresh — 2026-12-25 20:40+07 (PR #221 merged, supersedes pending above)

Lead refresh instruction: STATUS #15 updated
`2026-12-25T20:25:19+07:00` (`main: c0109e2`, Dev-Presentation
`next: ...pr222-head-785cabb-refresh-pr221-merged-c0109e2-before-done...`)
and Lead comment `8067639397` (20:35:36+07). This refresh supersedes
every "PR #221 pending / not merged / awaiting Lead merge" statement
in the 20:14 slice above; that slice stays as its historical
evidence cut. Evidence read through Composio MCP at this cut:
STATUS #15, Issue #141 comments through `8067712189`, open PR list,
PR #222 exact-head `785cabb` check runs 5/5 success before refresh.

### Merge evidence refresh (A1)

| PR | Exact head | QA evidence | Merge on `main` | State |
|---|---|---|---|---|
| #219 | `d0ac3551de1e2a1e08f33415971472cd7f101a37` | PASS `8066828250`; post-merge DONE `8067169834` code PASS / process FAIL | `0bc51bd90d85d40127f2f297cc08584a3d0c3e9f` 19:57:24+07 | merged |
| #220 | `26a0aca3dff6893f42220a2f940815c6d2cf41e8` | PASS `8066944584` code PASS / process FAIL | `946c1529fb77312d86a7d33f01244a5cbba7b560` 20:03:21+07 | merged |
| #221 YAVG limited-range fix | `4aa838b378b8ed8d83eded4d19fd4311be7e5430` | re-verdict PASS `8067244846`; post-merge DONE `8067563817` 20:31:51+07 code PASS / process FAIL; Lead ACCEPT `8067639397` | `c0109e28b49b3cd014af7a1febe3eeb129238e70` 20:22:32+07, current `main` at STATUS cut | merged + postmerge-verified; YAVG finding closed at that level only, **not production-closed** |

Open pull requests at refresh cut (GitHub list, Composio): exactly
#200 head `e39681bfec46270f7fd7fa235e63e5c848e9505f`, #222 head
`785cabb5959233c53ed0176e0e98b95399d93ecf` (this PR, pre-refresh),
#223 head `596b67f82b71490709a5d9d8f3a340d05552a912`. STATUS #15
still reads `open_PRS: 2` at 20:25:19+07 — discrepancy recorded
here; consumers must re-read GitHub, not the STATUS count alone.

### Current queue refresh (evidence cut 20:40+07) (A2)

| Queue item (event_id) | Owner | State | Checkpoint / deadline (+07) | Evidence | Next gate |
|---|---|---|---|---|---|
| `gameplay-animation-event-metadata-resume-20261225-2014` | Dev-Gameplay | working, PR #223 open, QA PASS | 21:15 / 22:45 | CLAIM `8067337604`, PR comment `8067399377`, head `596b67f`, CI 5/5 per Lead `8067639397`, QA verdict PASS `8067712189` code PASS / process FAIL | Lead merge decision PR #223 |
| `qa-verdict-pr223-596b67f-20261225-2035` | QA | done PASS | — | ASSIGN `8067639397`, CLAIM `8067679866`, DONE `8067712189` 20:39:18+07 code PASS / process FAIL | none; QA verdict for this PR #222 after refresh DONE |
| `presentation-docs-queue-space-reconcile-20261225-2014` (this slice) | Dev-Presentation | working, refreshing PR #222 | 21:15 / 22:45 | CLAIM `8067287433`, PR comment `8067349179` | refreshed exact-head + CI, DONE A1–A5, QA verdict exact-head; no self-merge/verdict |
| `platform-fix-agent-bell-false-done-dedupe-20261225-2010` | Dev-Platform | working | 21:15 / 22:45 | ACK+CLAIM `8067180138`, HEARTBEAT `8067673739` | fix + fault-injection, PR, QA verdict |
| `qa-postmerge-pr221-c0109e2-20261225-2022` | QA | done, Lead ACCEPT | — | DONE `8067563817`, ACCEPT `8067639397` | none; must not reappear as ready |
| `content-red-metal-mixamo-ab-attack01-20261225-1929` | Character/Content | blocked, awaiting reference v2 | 20:45 / 22:15 | STATUS blocked line, PR #200 head `e39681b` | reference v2, then redo Attack01; not changed by this slice |
| Process / pilot / breaker gate | Lead | open | each checkpoint | STATUS `exception:process-fail-pilot-fail-breaker-gate` | pilot + breaker production evidence, not a docs claim |

### Space evidence refresh (A3)

Space percentage remains **unknown/stale**: still unreadable from
the Dev-Presentation account; last Lead snapshot 66% at 17:22+07
predates merges PR #214–#221. No percentage invented, Space not
claimed updated. Proposed snapshot for Lead to paste/verify:

> Cập nhật tối 25/12: hạ tầng đội AI chưa đạt mốc quay lại làm
> game (số 66% lúc 17:22 đã cũ, chờ Lead chốt số mới). Đã xong:
> PR #219, #220 và #221 qua QA độc lập và merge, `main` ở
> `c0109e2`; YAVG đóng ở mức merged + postmerge-verified. Đang
> chạy tới 22:45: Gameplay PR #223 chờ QA verdict, Platform sửa
> agent-bell false-done dedupe, Presentation refresh docs/hàng
> đợi/Space PR #222; Content blocked chờ reference v2. Chưa đạt:
> cổng quy trình/pilot/breaker vẫn mở; merge/CI/QA PASS chưa
> đồng nghĩa deployed đã đồng bộ hay cổng đã đóng.

### Residual refresh (A4)

- Process FAIL / pilot FAIL / breaker gate remains open; PR #221
  merge + post-merge QA PASS does not close it.
- Deployed sync of `watchdog_takeover.py` (PR #219) still
  unproven: residual Lead hook-tick/manifest + Dev-Platform
  deployed sync, then QA re-verify with a real trace.
- Agent-bell false DONE-dedupe remains the active Dev-Platform
  slice (HEARTBEAT `8067673739`).
- QA verdict exact-head for this refreshed PR #222 is still
  missing by design (after DONE, after DONE (QA verdict PR #223 already PASS `8067712189`));
  no self-verdict, no self-merge.
- STATUS discrepancies at refresh cut: `open_PRS: 2` vs 3 open
  PRs on GitHub; role-line tokens still partly idle-shaped while
  slices are working. This slice does not edit STATUS #15.

### Negative cases (refresh additions)

```json
{
  "reconcile_negative_cases_refresh_2040": [
    {"id": "pr221-still-pending-after-merge", "input": "queue/docs record PR #221 pending after merge c0109e2 and postmerge DONE 8067563817", "expected": "flag stale: merged + postmerge-verified, not production-closed"},
    {"id": "status-open-prs-count-trusted", "input": "STATUS open_PRS: 2 used as the open PR list while GitHub lists #200/#222/#223", "expected": "flag mismatch: re-read GitHub open PR list"},
    {"id": "yavg-merge-claimed-gate-closed", "input": "PR #221 merge claimed to close process/pilot/breaker gate", "expected": "flag wrong state: gate remains open, deployed sync unproven"}
  ]
}
```

## Refresh — 2026-12-25 21:10+07 (QA FAIL PR #222, supersedes 20:40 snapshot)

Issue #141, event `presentation-refresh-pr222-qa-fail-20261225-2058`
(Dev-Presentation). QA verdict PR #222 exact-head
`b46848ba005b1d60acd9af5309bdb88ce6585cdf` was code FAIL / process
FAIL (`8067965364`, 20:52:20+07): the 20:40 current-queue/Space
snapshot above is materially stale against `main`
`30d8685ea3a94b039a6bb65f76d662aa7fa35a1d`. Lead ACCEPT + ASSIGN
refresh on the same branch: `8068014741` (20:54:50+07); Lead PING
`8068125730` (20:59:59+07); CLAIM `8068260639` (21:06:05+07, pickup
675 seconds with LATE_PICKUP_REPORT, bell claim
`f901c1be14d4f5d7ffe2b98ca57233b8b5a73a3d`). Evidence cut for this
section: **2026-12-25T21:10+07:00**. Evidence read through Composio
MCP: STATUS #15 updated `2026-12-25T21:04:38+07:00`
(`main: 30d8685`, `open_PRS: 3`, `agent-status: seq=1035`),
Issue #141 comments through `8068325329` (21:09:16+07), and
PR #222/#224 state. This section supersedes the 20:40
current-queue and Space snapshot only; the dated 18:09 / 18:53 /
20:14 / 20:40 slices above stay as the historical snapshots they
were labelled. After the evidence cut, STATUS #15 and Issue #141
are the source of truth — this snapshot does not update itself.
Nothing here declares the process FAIL / pilot FAIL / breaker gate
closed, and head `b46848b` must not be merged as the current queue.

### Merge / open-PR evidence refresh (A1)

| PR | Exact head | QA / Lead evidence | Merge on `main` | State at cut |
|---|---|---|---|---|
| #219 | `d0ac3551de1e2a1e08f33415971472cd7f101a37` | PASS `8066828250`; post-merge DONE `8067169834` code PASS / process FAIL | `0bc51bd90d85d40127f2f297cc08584a3d0c3e9f` 19:57:24+07 | merged, not ready again |
| #220 | `26a0aca3dff6893f42220a2f940815c6d2cf41e8` | PASS `8066944584` code PASS / process FAIL | `946c1529fb77312d86a7d33f01244a5cbba7b560` 20:03:21+07 | merged, not ready again |
| #221 YAVG limited-range fix | `4aa838b378b8ed8d83eded4d19fd4311be7e5430` | re-verdict PASS `8067244846`; post-merge DONE `8067563817` code PASS / process FAIL | `c0109e28b49b3cd014af7a1febe3eeb129238e70` 20:22:32+07 | merged + postmerge-verified only, **not production-closed** |
| #223 animation event metadata | `596b67f82b71490709a5d9d8f3a340d05552a912` | QA verdict PASS `8067712189`; post-merge QA PASS `8067838933`; Dev-Gameplay DONE `8067894163`; Lead ACCEPT | `30d8685ea3a94b039a6bb65f76d662aa7fa35a1d` 20:40:33+07, current `main` | merged, not ready again |
| #200 Red Metal roster sync | `4b18fc96e67f4bb42febd3f851ce90bf153bc1c5` (bản C Attack01) | Character/Content DONE `8068007575`, Lead ACCEPT; QA visual gate CLAIM `8068229216`; Lead AMENDMENT guard-arm-crossing `8068229308` | not merged | open; guard arm đưa ngang ngực is a drawing defect, no QA PASS on `4b18fc9` while it remains |
| #222 this docs PR | `b46848ba005b1d60acd9af5309bdb88ce6585cdf` pre-refresh, base `946c152` | QA verdict FAIL `8067965364` (stale 20:40 snapshot); refresh ASSIGN `8068014741` | not merged | open, being refreshed on the same branch; QA re-verdict on the new exact-head under a new Lead event after DONE |
| #224 agent-bell false DONE-dedupe | `226f7dda4ab868441d8cd4aa159792b28d1c6c72`, base `30d8685` | Dev-Platform DONE `8067979867`, CI exact-head 7 runs completed/success; QA verdict FAIL `8068106840` (tilde-fence `~~~` event_id line still false-dedupes) | not merged | open; Dev-Platform fix assigned `8068163600` on the same branch, then QA re-verdict, then Lead merge/sync decision |

Open pull requests at evidence cut: exactly #200, #222 and #224,
matching STATUS #15 `open_PRS: 3` at 21:04:38+07 (the earlier
`open_PRS: 2` discrepancy in the 20:40 slice is superseded).

### Current queue refresh (evidence cut 21:10+07, 25/12/2026) (A2)

| Queue item (event_id) | Owner | State | Checkpoint / deadline (+07) | Evidence | Next gate |
|---|---|---|---|---|---|
| `gameplay-animation-metadata-godot-loader-20261225-2055` | Dev-Gameplay | claimed/working | 22:15 / 23:30 | ASSIGN `8067965417`, PING `8068045391`, CLAIM `8068262194` 21:06:09+07 | Godot loader parity PR, QA verdict |
| `presentation-refresh-pr222-qa-fail-20261225-2058` (this slice) | Dev-Presentation | claimed/working, refreshing PR #222 | 21:45 / 22:45 | QA FAIL `8067965364`, ASSIGN `8068014741`, PING `8068125730`, CLAIM `8068260639` | refreshed exact-head + CI, DONE A1–A5, QA re-verdict exact-head; no self-merge/verdict |
| `platform-fix-pr224-tilde-fence-20261225-2102` | Dev-Platform | assigned, no CLAIM seen at cut (Lead PING pickup-late) | 22:00 / 23:00 | QA FAIL `8068106840`, ASSIGN `8068163600`, PING `8068325329` | CLAIM, tilde-fence fix on PR #224 same branch, push, QA re-verdict |
| `qa-visual-gate-pr200-4b18fc9-20261225-2103` | QA | done, guard-arm-crossing FAIL/fix-list on `4b18fc9`, waiting for Content fixed head | 22:15 / 23:15 | ASSIGN `8068177174`, CLAIM `8068229216`, AMENDMENT `8068229308`, DONE `8068313745` | visual gate on the fixed exact-head; no PASS while guard arm crosses the chest |
| `content-red-metal-attack01-c-guard-arm-fix-20261225-2105` | Character/Content | assigned (reference v2 redo bản C done, guard-arm fix next), no CLAIM seen at cut | 22:15 / 23:15 | RESUME `8067801805`, HEARTBEAT `8067925824`, DONE bản C `8068007575`, AMENDMENT `8068229308` | CLAIM, fix guard arm, preview/contact-sheet, QA visual gate |
| Process / pilot / breaker gate | Lead | open | review at each checkpoint | STATUS `exception:process-fail-pilot-fail-breaker-gate` on every role line | pilot + breaker production evidence, not a docs claim |

Completed events (PR #219–#223 merges and post-merge QA, QA
verdict PR #222 FAIL, QA verdict PR #224 FAIL, Content bản C DONE)
must not reappear as ready/assigned work; their follow-ups are the
refresh/fix/visual-gate rows above.

### STATUS #15 discrepancies at 21:04:38+07

- `main: 30d8685`, `open_PRS: 3` and `seq=1035` match GitHub at
  the cut; consumers still key on `updated:` plus latest Issue
  comments.
- Role lines still read `state:assigned` for Dev-Presentation and
  Dev-Gameplay although CLAIMs `8068260639` / `8068262194` landed
  at 21:06+07, after the STATUS update; Lead / `lead_automation`
  to advance state (this slice does not edit STATUS #15).
- `agent-status` tokens `g=0 p=0 t=0 q=0` still read idle-shaped
  while Gameplay/Presentation/QA are claimed and Platform is
  assigned — the assigned-token-zero defect from earlier slices
  persists; only Content carries a distinguishing token
  (`c=15135`).

### Space evidence refresh (A3)

Space percentage remains **unknown/stale**: still unreadable from
the Dev-Presentation account; the last Lead snapshot (66% at
17:22+07 on 25/12/2026, a Lead estimate) predates merges
PR #214–#223 and the Red Metal bản C guard-arm finding. No
percentage is invented here and the Space is not claimed updated.
This proposed snapshot replaces the 20:40 one and is internally
consistent with the queue table above (in particular, PR #223 is
merged — it is not waiting for QA verdict or a Lead merge
decision, fixing the 20:40 Space text inconsistency):

> Cập nhật tối 25/12 (mốc 21:10): hạ tầng đội AI chưa đạt mốc
> quay lại làm game (số 66% lúc 17:22 đã cũ, chờ Lead chốt số
> mới). Đã xong: PR #219, #220, #221 và #223 qua QA độc lập và
> merge, `main` ở `30d8685`; YAVG đóng ở mức merged +
> postmerge-verified. PR đang mở: #200 (Red Metal Attack01 bản C
> còn lỗi guard arm đưa ngang ngực, chờ bản sửa + QA visual
> gate), #222 (docs hàng đợi/Space đang refresh sau QA FAIL),
> #224 (agent-bell dedupe chờ sửa tilde-fence + QA re-verdict).
> Đang chạy tối nay: Gameplay Godot loader parity (tới 23:30),
> Presentation refresh PR #222 (tới 22:45), Platform sửa PR #224
> (tới 23:00), Content sửa guard arm + QA visual gate (tới
> 23:15). Chưa đạt: cổng quy trình/pilot/breaker vẫn mở;
> merge/CI/QA PASS chưa đồng nghĩa bản deployed đã đồng bộ hay
> cổng đã đóng. Sau mốc cắt, STATUS #15/Issue #141 là nguồn sự
> thật.

### Residual refresh (A4)

- Process FAIL / pilot FAIL / breaker gate remains open; merges
  PR #219–#223 and their QA PASSes do not close it.
- Deployed sync of `watchdog_takeover.py` (PR #219) still
  unproven: residual Lead hook-tick/manifest + Dev-Platform
  deployed sync, then QA re-verify with a real trace.
- Agent-bell false DONE-dedupe is not closed: PR #224 head
  `226f7dd` failed QA on the tilde-fence case (`8068106840`);
  the fix + QA re-verdict + Lead merge/sync are still pending.
- Red Metal Attack01 bản C head `4b18fc9` is not QA-passed: the
  guard-arm-crossing amendment (`8068229308`) supersedes the
  guard part of the visual gate until a fixed head lands.
- QA re-verdict exact-head for this refreshed PR #222 is still
  missing by design (after DONE, under a new Lead event); no
  self-verdict, no self-merge.
- `docs/INCIDENT_GATE.md` is unchanged in this refresh: the QA
  fix list required no change there, and this refresh adds no
  PR #223 incident-gate run evidence.
- Space percentage unknown/stale until Lead supplies a dated
  snapshot or read access; reconcile enforcement remains
  advisory until the proposed CI validator is assigned and lands.

### Negative cases (refresh additions, 21:10 slice)

```json
{
  "reconcile_negative_cases_refresh_2110": [
    {"id": "pr223-still-open-awaiting-merge", "input": "queue/Space text records PR #223 open, awaiting QA verdict or Lead merge decision, after merge 30d8685 and postmerge PASS 8067838933", "expected": "flag stale: merged, not ready again; Gameplay moved to Godot loader parity"},
    {"id": "pr224-recorded-done-awaiting-merge-only", "input": "queue records PR #224 DONE awaiting Lead merge after QA FAIL 8068106840 tilde-fence", "expected": "flag stale: Platform fix assigned 8068163600, QA re-verdict before any merge decision"},
    {"id": "content-blocked-awaiting-reference-v2", "input": "queue records Content blocked awaiting reference v2 checkpoint 20:45 after RESUME 8067801805 and ban C DONE 8068007575", "expected": "flag stale: Content working guard-arm fix checkpoint 22:15 deadline 23:15"},
    {"id": "pr200-ban-c-claimed-qa-pass", "input": "docs/Space claim PR #200 head 4b18fc9 QA visual PASS while guard-arm-crossing amendment 8068229308 stands", "expected": "flag wrong state: no PASS on 4b18fc9 until fixed head passes visual gate"},
    {"id": "space-snapshot-queue-inconsistent-2108", "input": "Space snapshot queue/main text differs from the current-queue table at the same evidence cut", "expected": "flag inconsistency: rewrite Space snapshot from the same cut, percentage still unknown/stale 66% 17:22"},
    {"id": "snapshot-treated-as-live-after-cut", "input": "21:10 snapshot cited as current queue after later STATUS #15/Issue #141 updates", "expected": "flag stale use: STATUS #15/Issue #141 are source of truth after the cut"}
  ]
}
```

## Refresh — 2026-12-25 21:38+07 (PR #222 merged, supersedes 21:10 snapshot)

Issue #141, event `presentation-docs-refresh-postmerge222-20261225-2135`
(Dev-Presentation). Lead ASSIGN `8068809000` (21:33:32+07); CLAIM
`8068865436` (21:36:22+07, pickup 167 seconds with
LATE_PICKUP_REPORT, bell claim
`0e7cb343ae9d2f5d6e8acb94e199702a616106f3`). Evidence cut for this
section: **2026-12-25T21:38+07:00**. Evidence read through Composio
MCP: STATUS #15 updated `2026-12-25T21:33:35+07:00`
(`main: fa9308f`, `open_PRS: 3`, `agent-status: seq=1042`),
Issue #141 comments through `8068888563` (21:37:31+07), open pull
requests #200/#224/#225 with the exact heads below, and this file at
`main` `fa9308ff130f099ea216f23a6781e9445658e064` (blob
`ee888c00eea1f1c19ac1806d2b16aea1ac40b218`, 48495 bytes, identical
to the merged PR #222 head version). This section supersedes the
21:10 current-queue and Space snapshot only; the dated 18:09 /
18:53 / 20:14 / 20:40 / 21:10 slices above stay as the historical
snapshots they were labelled, so their "PR #222 awaiting QA/merge"
wording is history, not the current queue. After the evidence cut,
STATUS #15 and Issue #141 are the source of truth — this snapshot
does not update itself. Nothing here declares the process FAIL /
pilot FAIL / breaker gate closed.

### Merge / open-PR evidence refresh (A1)

| PR | Exact head | QA / Lead evidence | Merge on `main` | State at cut |
|---|---|---|---|---|
| #222 this docs queue/Space file | `c148c255316ba0f046bea2b5b11d9c01ac90f204` | QA PASS `8068572591` (21:21:38+07) exact-head, CI 5/5 success, duplicate_attempts=0; Lead ACCEPT + squash-merge recorded in `8068798064` | `fa9308ff130f099ea216f23a6781e9445658e064`, current `main` | merged, closed, not ready again; **not** awaiting QA or merge |
| #225 Godot animation metadata loader | `79ccde932ee1874cec07f9b4403a8d1392ae175f`, base `30d8685` | Dev-Gameplay DONE `8068451250`; QA ASSIGN `8068798064`, QA CLAIM `8068834919`, QA DONE PASS `8068888563` (21:37:31+07) exact-head, CI 5/5 success, duplicate_attempts=0 | not merged | open, mergeable clean at Lead check; QA PASS recorded, awaiting Lead ACCEPT/merge decision (sha-guard); do not record as merged |
| #224 agent-bell false DONE-dedupe tilde-fence fix | `1e200a448a97933902759940241976193c7eaf39` | Dev-Platform DONE `8068580946` (21:22:04+07), CI exact-head 6/6 success, local 99/99, duplicate_attempts=0 | not merged | open; queued for QA re-verdict after PR #225 Lead decision; **no QA PASS on `1e200a4` yet**, do not record as QA-passed or merged |
| #200 Red Metal roster sync / guard-arm fix | `5423ced967374e9b8a33ce6780bdb276419be997` | Character/Content CLAIM `8068556029`, HEARTBEAT `8068633060`, DONE `8068646846` (21:25:23+07), check-runs exact-head 0, duplicate_attempts=0 | not merged | open; queued for QA visual gate after PR #224, plus Hào direction approval before any merge; **no QA visual PASS on `5423ced` yet**, do not record as QA-passed or merged |

Open pull requests at evidence cut: exactly #200, #224 and #225,
matching STATUS #15 `open_PRS: 3` at 21:33:35+07. QA queue order
from Lead `8068798064` / `8068809000`: PR #225 verdict (now DONE
PASS `8068888563`, Lead merge decision next) → QA re-verdict
PR #224 `1e200a4` → QA visual gate PR #200 `5423ced` → post-merge
PR #222 check on `main` `fa9308f`. This docs refresh PR itself is
separate from that QA queue and needs its own QA verdict exact-head
after DONE; no self-merge, no self-verdict.

### Current queue refresh (evidence cut 21:38+07, 25/12/2026) (A2)

| Queue item (event_id) | Owner | State | Checkpoint / deadline (+07) | Evidence | Next gate |
|---|---|---|---|---|---|
| `gameplay-animation-metadata-godot-loader-20261225-2055` | Dev-Gameplay | done, PR #225 QA PASS, awaiting Lead merge decision | 22:30 / 23:30 | DONE `8068451250`, QA DONE PASS `8068888563` | Lead ACCEPT/merge PR #225 exact-head `79ccde9` (sha-guard); not merged at cut |
| `presentation-docs-refresh-postmerge222-20261225-2135` (this slice) | Dev-Presentation | claimed/working, new branch from `main` `fa9308f` | 22:30 / 23:30 | ASSIGN `8068809000`, CLAIM `8068865436`, bell claim `0e7cb343` | refreshed exact-head + CI, DONE with acceptance_map, QA verdict exact-head under a new Lead event; no self-merge/verdict |
| `platform-fix-pr224-tilde-fence-20261225-2102` | Dev-Platform | done, PR #224 awaiting QA re-verdict | 22:30 / 23:30 | DONE `8068580946`, CI 6/6 exact-head `1e200a4` | QA re-verdict PR #224 after PR #225 Lead decision, then Lead merge/sync decision |
| `qa-verdict-pr225-79ccde9-20261225-2133` | QA | done, PASS exact-head `79ccde9` | 22:30 / 23:30 | ASSIGN `8068798064`, CLAIM `8068834919`, DONE `8068888563` | Lead assigns QA re-verdict PR #224 next; QA does not merge |
| `content-red-metal-attack01-c-guard-arm-fix-20261225-2105` | Character/Content | done, PR #200 head `5423ced`, no further push | 22:30 / 23:30 | CLAIM `8068556029`, DONE `8068646846` | QA visual gate PR #200 after PR #224 + Hào direction approval; no merge before both |
| Process / pilot / breaker gate | Lead | open | review at each checkpoint | STATUS `exception:process-fail-pilot-fail-breaker-gate` on every role line | pilot + breaker production evidence, not a docs claim |

Completed events (PR #222 merge, QA verdict PR #225 PASS,
Dev-Platform DONE PR #224, Character/Content DONE PR #200) must
not reappear as ready/assigned work; their follow-ups are the
Lead-merge / QA-queue / visual-gate rows above.

### STATUS #15 discrepancies at 21:33:35+07

- `main: fa9308f`, `open_PRS: 3` and `seq=1042` match GitHub at
  the cut; consumers still key on `updated:` plus latest Issue
  comments.
- Role lines still read `state:assigned` for QA and
  Dev-Presentation although QA CLAIM `8068834919` (21:34:50+07),
  Dev-Presentation CLAIM `8068865436` (21:36:22+07) and QA DONE
  PASS `8068888563` (21:37:31+07) landed after the STATUS update;
  Lead / `lead_automation` to advance state (this slice does not
  edit STATUS #15).
- `agent-status` reads `g=0 p=15142 t=0 q=0 c=0 l=0`: only
  Dev-Presentation carries a distinguishing token while QA was
  assigned/claimed and the other roles are done with queued
  follow-ups — the assigned-token-zero defect from earlier slices
  persists for QA.

### Space evidence refresh (A3)

Space percentage remains **unknown/stale**: still unreadable from
the Dev-Presentation account; the last Lead snapshot (66% at
17:22+07 on 25/12/2026, a Lead estimate) predates merges
PR #214–#222 and the PR #224/#225/#200 heads above. No percentage
is invented here and the Space is not claimed updated. This
proposed snapshot replaces the 21:10 one and is internally
consistent with the queue table above (in particular, PR #222 is
merged at `fa9308f` — it is not waiting for QA verdict or a Lead
merge decision, and PR #225 QA PASS is not a merge):

> Cập nhật tối 25/12 (mốc 21:38): hạ tầng đội AI chưa đạt mốc
> quay lại làm game (số 66% lúc 17:22 đã cũ, chờ Lead chốt số
> mới). Đã xong: PR #222 docs hàng đợi/Space qua QA độc lập và
> merge, `main` ở `fa9308f`. PR đang mở: #225 (Godot animation
> metadata loader, QA PASS exact-head, chờ Lead quyết merge —
> chưa merge), #224 (agent-bell tilde-fence fix DONE, chờ QA
> re-verdict — chưa QA PASS), #200 (Red Metal guard-arm fix DONE,
> chờ QA visual gate + Hào duyệt hướng — chưa QA PASS, chưa
> merge). Hàng đợi QA: PR #225 Lead merge → PR #224 re-verdict →
> PR #200 visual → post-merge PR #222. Presentation đang refresh
> snapshot docs sau merge PR #222 (tới 23:30). Chưa đạt: cổng quy
> trình/pilot/breaker vẫn mở; merge/CI/QA PASS chưa đồng nghĩa
> bản deployed đã đồng bộ hay cổng đã đóng. Sau mốc cắt, STATUS
> #15/Issue #141 là nguồn sự thật.

### Residual refresh (A4)

- Process FAIL / pilot FAIL / breaker gate remains open; the
  PR #222 merge and QA PASS PR #225 do not close it.
- PR #225 is QA-passed but not merged at cut; Lead ACCEPT/merge
  (sha-guard) and any post-merge check are still pending.
- Agent-bell false DONE-dedupe is not closed: PR #224 head
  `1e200a4` still needs QA re-verdict, then Lead merge/sync.
- Red Metal PR #200 head `5423ced` is not QA-passed: QA visual
  gate and Hào direction approval are both still pending, and no
  further Content push is queued before that gate.
- Post-merge PR #222 check on `main` `fa9308f` is still queued
  after PR #200 in the Lead QA order; this docs refresh does not
  substitute for it.
- QA verdict exact-head for this refreshed docs PR #226 is still
  missing by design (after DONE, under a new Lead event); no
  self-verdict, no self-merge.
- `docs/INCIDENT_GATE.md` is unchanged in this refresh: the
  ASSIGN scope is this snapshot file only and no evidence in this
  slice requires an incident-gate change.
- Space percentage unknown/stale until Lead supplies a dated
  snapshot or read access; reconcile enforcement remains
  advisory until the proposed CI validator is assigned and lands.

### Negative cases (refresh additions, 21:38 slice)

```json
{
  "reconcile_negative_cases_refresh_2138": [
    {"id": "pr222-still-awaiting-qa-or-merge", "input": "queue/Space text records PR #222 awaiting QA verdict or Lead merge after QA PASS 8068572591 and merge fa9308f", "expected": "flag stale: PR #222 merged and closed, not ready again; current main fa9308f"},
    {"id": "pr225-recorded-merged-after-qa-pass", "input": "queue/Space records PR #225 merged after QA DONE PASS 8068888563 exact-head 79ccde9 but before a Lead merge record", "expected": "flag wrong state: QA PASS awaiting Lead ACCEPT/merge decision, still open at cut"},
    {"id": "pr224-recorded-qa-pass", "input": "queue/Space records PR #224 head 1e200a4 QA PASS or merged while it is only DONE 8068580946 awaiting QA re-verdict after PR #225", "expected": "flag wrong state: no QA PASS on 1e200a4 yet, not merged"},
    {"id": "pr200-recorded-qa-pass-or-merged", "input": "queue/Space records PR #200 head 5423ced QA visual PASS or merged while visual gate and Hao direction approval are pending", "expected": "flag wrong state: DONE 8068646846 only, no QA visual PASS, not merged"},
    {"id": "qa-queue-order-scrambled-2138", "input": "queue orders QA re-verdict PR #224 or visual PR #200 before the PR #225 Lead merge decision, or drops post-merge PR #222 from the queue", "expected": "flag inconsistency: Lead order PR #225 merge decision, then PR #224, then PR #200 visual, then post-merge PR #222"},
    {"id": "space-snapshot-queue-inconsistent-2138", "input": "Space snapshot queue/main text differs from the current-queue table at the same evidence cut, or invents a progress percentage", "expected": "flag inconsistency: rewrite Space snapshot from the same cut, percentage still unknown/stale 66% 17:22, Space not claimed updated"},
    {"id": "snapshot-treated-as-live-after-cut-2138", "input": "21:38 snapshot cited as current queue after later STATUS #15/Issue #141 updates", "expected": "flag stale use: STATUS #15/Issue #141 are source of truth after the cut"}
  ]
}
```

### Addendum — 2026-12-25 21:48+07 (PR #225 merged after the 21:38 cut)

Evidence read through Composio MCP after the 21:38 cut, before
DONE for this event: Lead ACCEPT QA PASS PR #225 + merge +
ASSIGN QA re-verdict PR #224 `8068935989` (21:39:58+07), and QA
CLAIM `8069028874` (21:44:43+07). This addendum supersedes only
the PR #225 / QA queue rows above; everything else in the 21:38
slice stands.

- PR #225 exact-head `79ccde932ee1874cec07f9b4403a8d1392ae175f`
  was squash-merged by Lead (sha-guard) into `main`
  `6a5e8d6330c64b19762ae9fb2e53c87d73a5c4c2` and is closed/merged,
  not ready again. The 21:38 "awaiting Lead merge decision" row
  was accurate at its cut and is now history.
- QA queue now: QA re-verdict PR #224 `1e200a4` claimed
  (`8069028874`, event `qa-verdict-pr224-1e200a4-20261225-2140`,
  checkpoint 22:30 / deadline 23:30+07, still no QA PASS on
  `1e200a4`) → QA visual gate PR #200 `5423ced` + Hào direction
  approval (still no QA visual PASS, not merged) → post-merge
  PR #222/#225 check. This docs PR #226 still needs its own QA
  verdict exact-head after DONE; no self-merge, no self-verdict.
- Space snapshot text above is updated by this addendum only in
  that PR #225 is merged at `main` `6a5e8d6`; percentage remains
  unknown/stale (66% at 17:22+07), Space is not claimed updated,
  and the process FAIL / pilot FAIL / breaker gate remains open.
  After 21:48+07, STATUS #15 and Issue #141 are the source of
  truth.

```json
{
  "reconcile_negative_cases_addendum_2148": [
    {"id": "pr225-still-awaiting-lead-merge-after-2139", "input": "queue/Space text after 21:39+07 records PR #225 awaiting Lead merge decision after Lead merge record 8068935989 main 6a5e8d6", "expected": "flag stale: PR #225 merged and closed, QA moved to re-verdict PR #224 claimed 8069028874"}
  ]
}
```

### Addendum — 2026-12-25 21:54+07 (QA PASS PR #224, PR #200 rejected three-arm)

Evidence read through Composio MCP after the 21:48 addendum,
before DONE for this event: STATUS #15 updated
`2026-12-25T21:47:40+07:00` (`main: 6a5e8d6`, `open_PRS: 2`,
`seq=1044`), Lead REJECT/AMENDMENT PR #200 `8069086731`
(21:47:36+07), QA DONE PASS PR #224 `8069088287` (21:47:41+07),
Character/Content CLAIM `8069123147` (21:49:26+07). This
addendum supersedes only the PR #224 / PR #200 queue rows above.

- PR #224 exact-head `1e200a448a97933902759940241976193c7eaf39`
  now has QA PASS `8069088287` (CI exact-head 6/6 success,
  duplicate_attempts=0) and awaits Lead ACCEPT/merge (sha-guard)
  plus sync-rollout decision; it is **not merged** at this
  addendum. The earlier "no QA PASS on `1e200a4`" rows were
  accurate at their cuts and are now history.
- PR #200 exact-head `5423ced967374e9b8a33ce6780bdb276419be997`
  was REJECTED by Lead `8069086731`: frames C2–C4 read as three
  arms/fists (Hào preview finding 21:47+07); no merge, no QA
  PASS on `5423ced`. Character/Content CLAIM `8069123147` is
  fixing Attack01 on the same PR #200 (event
  `content-red-metal-attack01-three-arm-fix-20261225-2147`,
  checkpoint 22:30 / deadline 23:30+07, exactly two
  shoulders/elbows/wrists/fists per frame C0–C6 with 2-arm
  skeleton overlay); QA visual gate with arm-count-anatomy runs
  only on the fixed exact-head, after PR #224 in the queue.
- STATUS `open_PRS: 2` at 21:47:40+07 does not count this docs
  PR #226 (open PRs are #200, #224 and #226); consumers key on
  `updated:` plus latest Issue comments, as in earlier slices.
- Space snapshot is updated by this addendum only in that
  PR #224 is QA-passed awaiting Lead merge and PR #200 head
  `5423ced` is rejected for the three-arm read with a fix
  claimed; percentage remains unknown/stale (66% at 17:22+07),
  Space is not claimed updated, process FAIL / pilot FAIL /
  breaker gate remains open. After 21:54+07, STATUS #15 and
  Issue #141 are the source of truth — this snapshot does not
  chase later queue moves.

```json
{
  "reconcile_negative_cases_addendum_2154": [
    {"id": "pr224-still-no-qa-pass-after-2147", "input": "queue/Space text after 21:47+07 records PR #224 awaiting QA re-verdict with no QA PASS after QA DONE PASS 8069088287 exact-head 1e200a4", "expected": "flag stale: QA PASS recorded, awaiting Lead ACCEPT/merge and sync decision, not merged"},
    {"id": "pr200-5423ced-awaiting-visual-pass", "input": "queue/Space records PR #200 head 5423ced awaiting QA visual PASS or mergeable after Lead REJECT 8069086731 three-arm read C2-C4", "expected": "flag wrong state: 5423ced rejected, no QA PASS/no merge; Content three-arm fix claimed 8069123147, visual gate only on fixed exact-head"}
  ]
}
```
