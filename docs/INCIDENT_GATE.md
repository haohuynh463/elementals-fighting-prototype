# Incident completeness / prevention gate

Issue #141, event `presentation-incident-completeness-gate-20261225-1606`
(Dev-Presentation). Roadmap note: this gate is the enforcement point
for the production rule that a correction alone never closes an
incident; `docs/ROADMAP.md` append stays with Lead's safe-append
review because that file is ~178 KB and only a truncated preview is
readable through Composio, so appending from a partial read would
risk overwriting it.

## Rule

Every incident/decision record (JSON, one file per record under
`tools/lead_automation/incidents/`) must carry all of:

| Field | Meaning |
|---|---|
| `incident_id`, `kind` (`incident`/`decision`), `status` (`open`/`closed`/`fixed`/`resolved`) | identity and state |
| `owner` | accountable role |
| `failure_stage` | segment where it failed (pickup, claim, qa-verdict, merge, sync, ...) |
| `root_cause` **or** `root_cause_unknown: true` + `measurement_plan` + `measurement_deadline` | unknown without a dated measurement plan is rejected |
| `enforcement_point` | concrete gate (CI job, helper exit code, validator); prompt-only/advisory values are rejected after normalization (lower-case; `-`/`_`/repeated whitespace collapsed), so disguised spellings such as `prompt_only` or `docs_only` are rejected too |
| `fault_injection.scenario` + `fault_injection.expected_result` | negative case proving the gate fires |
| `deadline` (ISO-8601 with timezone) | open records past deadline are rejected |
| `evidence` | non-empty list |
| `qa_gate`, `merge_gate`, `sync_gate` | how each gate is satisfied |
| `stale_warning.threshold_hours` + `stale_warning.action` | open records not updated within the threshold are rejected as stale; `threshold_hours` must be <= 168 |
| `updated_at` (ISO-8601 with timezone) | freshness anchor for the stale check; future timestamps (beyond 5 minutes clock skew) are rejected |

## Closure gate

`status: closed|fixed|resolved` additionally requires
`qa_verdict: "pass"` (independent QA), `merge_evidence` and
`sync_evidence`. Posting a correction is not closure evidence.

## Enforcement

- Validator: `tools/lead_automation/incident_gate.py`
  (`check RECORD.json...`, `check-dir DIR`, `--dry-run`,
  `--now ISO` for deterministic stale/deadline checks).
  Exit code `2` on any incomplete record.
- CI: `.github/workflows/incident-gate.yml` runs the
  fault-injection tests, the dry-run matrix (positive record
  passes; removing each required field, advisory enforcement,
  premature closure and stale open records are rejected) and
  validates `tools/lead_automation/incidents/*.json` when present.
- Tests: `tools/lead_automation/test_incident_gate.py`.

## Wiring into the PR path (PR #215)

Issue #141, event `presentation-incident-gate-wiring-20261225-1725`
(Dev-Presentation), merged as `515fe3d` after independent QA PASS.
Before this wiring the core above was advisory in practice: the
workflow only ran when `tools/lead_automation/**` changed,
`check-dir` on a missing records directory passed silently, and
nothing inspected a PR that declared an incident/decision fixed or
closed. The wiring package is `tools/incident_gate/`
(`validate.py`, `test_validate.py`, `README.md`); this section is
the canonical summary and must stay in sync with that README.

- `.github/workflows/incident-gate.yml` runs on **every** pull
  request (`opened` / `synchronize` / `reopened` / `edited`, no path
  filter, so a closure claim in a PR touching any files is
  inspected) and on push to `main`. It runs the core tests, the
  wiring fault-injection tests, both dry-run matrices, a records
  scan, a changed-record-file check, and — on pull requests — the
  PR-body closure check. Any rejection exits `2` and fails the job.
- PR-body closure rule: a PR whose title/body declares an
  incident/decision fixed, closed or resolved (English or
  Vietnamese; case, `_`/`-` and repeated-whitespace variants
  included, e.g. `INCIDENT_FIXED`, `đã sửa xong sự cố`) must embed
  a fenced `incident-record` JSON block with a complete record in
  status `closed`/`fixed`/`resolved`, which requires
  `qa_verdict: "pass"`, `merge_evidence` and `sync_evidence`.
  Declaring closure before independent QA pass + merge + sync is
  rejected at the source. A fix-candidate PR phrases itself as such
  (`awaiting QA`) and may embed an `open` record; any embedded
  record is validated either way.
- `enforcement_point` must name a concrete gate (CI, workflow,
  validator, helper, exit code, branch protection, hook,
  coordinator, watchdog). Advisory values — `prompt_only`,
  `docs_only`, `reminder_only`, `documentation only`, in any
  case/spacing — and intentions such as "team agreement" are
  rejected after normalization. Prompt/docs-only is not a fix.
- Records scan: `check-records` scans
  `tools/lead_automation/incidents/`, `tools/incident_gate/records/`
  and `docs/incidents/`, reports `records_checked` and missing
  directories explicitly (an empty scan is not gate evidence;
  `--require-records` fails on zero). `check-changed-files` rejects
  a deleted incident record file instead of letting deletion evade
  the gate.

```bash
python3 tools/incident_gate/validate.py --dry-run
python3 tools/incident_gate/validate.py check-pr-body PR_BODY.txt
python3 tools/incident_gate/validate.py check-record RECORD.json
python3 tools/incident_gate/validate.py check-records --root .
python3 tools/incident_gate/validate.py check-changed-files CHANGED.txt
python3 -m unittest tools.incident_gate.test_validate -v
```

Residual: merged is not production-closed. The gate's production
evidence is a real run on a later PR/push to `main` plus the
deployed-path checks owned by the QA post-merge and Dev-Platform
sync slices on Issue #141; until that evidence exists, do not
declare the incident gate (or the process/pilot/breaker gate)
closed on the strength of this document.

## Production-run evidence (PR #217 / #218, 25/12/2026)

Issue #141, event `presentation-space-queue-incident-evidence-20261225-1853`
(Dev-Presentation), ASSIGN `8065248383`, CLAIM `8065590224`.
Check runs below were read through Composio MCP with
`filter=all` at the exact heads, so a rerun cannot hide the first
failure. Times are +07 (Asia/Saigon).

| PR / exact head | incident-gate check runs | Other CI at exact head | QA / merge |
|---|---|---|---|
| #217 `a4d9576bf0d0f1ae131bd74235355ce2fae3023e` | `160069174920` success 18:25:43–18:25:49 (run `51777566756`) | 6/6 success total (android, test, headless-regression, agent-contract, docs-sync, incident-gate) | winner QA PASS `8065069865`; squash-merge `e297658e4e3729dde5c6e2e08c9b07ce161f512c` 18:51:16 |
| #218 `1bccb5abf996006530ec12e8aca20de55b687a98` | first run `160070139726` **failure** 18:28:15–18:28:24 (run `51777858337`); rerun `160071892538` success 18:32:47–18:32:53 (run `51778413638`) | 5 unique success (headless-regression, agent-contract, docs-sync, android, incident-gate rerun) | winner QA PASS `8065076600`; squash-merge `cff6ffd4e7ab8d45705b32a9d6ac49b4dfbfe56e` 18:51:35 |

What this evidence does and does not prove:

- **CI production run**: the every-PR incident-gate workflow from
  PR #215 has now run for real on two later PRs, including one
  genuine failure on PR #218 that only passed on rerun after the
  PR body was corrected. Reporting PR #218 as a plain success
  without the first failure would be incomplete evidence; both
  runs stay recorded above.
- **Merged**: PR #217/#218 code and docs are on `main`
  (`e297658`, then `cff6ffd`). Duplicate QA verdicts
  `8064947529`/`8064962539` were non-official and were not the
  merge basis.
- **Deployed sync**: not proven by these runs. Canonical
  manifest/sync deployed per role and hook tick wiring are the
  Dev-Platform slice
  (`platform-sync-deployed-lifecycle-watchdog-20261225-1822`,
  checkpoint 19:30, deadline 21:00 25/12) with QA post-merge
  production gate after it (deadline 21:00).
- **Gate closure**: not declared here. Process FAIL / pilot FAIL
  / breaker gate remains open on STATUS #15; docs plus CI success
  alone do not close it. Closure still requires the deployed-path
  evidence, independent QA verdict on that evidence, and Lead's
  decision.

## Production-run evidence (PR #219 / #220 / #221, 25/12/2026)

Issue #141, event `presentation-docs-queue-space-reconcile-20261225-2014`
(Dev-Presentation), ASSIGN `8067236091`, CLAIM `8067287433`.
Evidence read through Composio MCP at exact heads; times +07.

| PR / exact head | CI at exact head / merge | QA / merge |
|---|---|---|
| #219 `d0ac3551de1e2a1e08f33415971472cd7f101a37` | merge `0bc51bd` check runs 6/6 success per QA post-merge DONE `8067169834` | re-verdict PASS `8066828250`; squash-merge `0bc51bd90d85d40127f2f297cc08584a3d0c3e9f` 19:57:24; post-merge code PASS / process FAIL `8067169834` |
| #220 `26a0aca3dff6893f42220a2f940815c6d2cf41e8` | `main` `946c152` check runs 5/5 success (android, docs-sync, agent-contract, headless-regression, incident-gate) | verdict PASS `8066944584`; squash-merge `946c1529fb77312d86a7d33f01244a5cbba7b560` 20:03:21 |
| #221 `4aa838b378b8ed8d83eded4d19fd4311be7e5430` | 6/6 success exact-head (preview-capture, android, headless-regression, docs-sync, agent-contract, incident-gate) per QA DONE `8067244846` | re-verdict PASS `8067244846` (code PASS, process FAIL); **not merged**, awaiting Lead merge decision; base drift docs-only, no target overlap |

What this does and does not prove:

- The every-PR incident-gate workflow has now also run on
  PR #219/#220/#221 exact heads and on `main` after the
  PR #219/#220 merges, with no failure hidden at those refs.
- Merged is still not deployed and not gate-closed: deployed sync
  of `watchdog_takeover.py` from PR #219 is unproven (residual
  Lead hook-tick/manifest + Dev-Platform deployed sync, then QA
  re-verify with a real trace, per `8067169834`); the YAVG finding
  behind PR #221 closes only after Lead merge; agent-bell false
  DONE-dedupe is a separate active Dev-Platform slice.
- Process FAIL / pilot FAIL / breaker gate remains open on
  STATUS #15. Do not declare the incident gate, or that gate,
  closed on the strength of these runs or this document.

### Refresh 20:40+07 — PR #221 merged (supersedes pending above)

Lead refresh instruction STATUS #15 20:25:19+07 + comment
`8067639397`: PR #221 exact-head
`4aa838b378b8ed8d83eded4d19fd4311be7e5430` was squash-merged to
`main` `c0109e28b49b3cd014af7a1febe3eeb129238e70` at 20:22:32+07;
QA post-merge DONE `8067563817` (code PASS / process FAIL), Lead
ACCEPT `8067639397`. The YAVG finding is closed at
merged + postmerge-verified level only. Merged is still not
deployed and not gate-closed: deployed sync of
`watchdog_takeover.py` remains unproven, agent-bell false
DONE-dedupe is the active Dev-Platform slice, and process FAIL /
pilot FAIL / breaker gate remains open on STATUS #15. Do not
declare the incident gate, or that gate, closed on this evidence.
