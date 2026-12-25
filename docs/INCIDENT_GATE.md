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
