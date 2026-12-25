# Incident gate wiring

Issue #141, event `presentation-incident-gate-wiring-20261225-1725`
(Dev-Presentation). This package wires the incident completeness
core from PR #212 (`tools/lead_automation/incident_gate.py`, see
`docs/INCIDENT_GATE.md`) into the real PR path. Before this wiring
the core was advisory in practice: the workflow only ran when
`tools/lead_automation/**` changed, `check-dir` on a missing records
directory passed silently, and nothing inspected a PR that declared
an incident/decision fixed or closed.

## Enforcement point

`.github/workflows/incident-gate.yml` runs on **every** pull request
(opened / synchronize / reopened / edited, no path filter) and on
push to `main`. It runs the core tests, this package's
fault-injection tests, both dry-run matrices, a records scan, a
changed-record-file check, and — on pull requests — the PR-body
closure check. Any rejection exits `2` and fails the job.

## PR-body closure rule

A PR whose title/body declares an incident/decision fixed, closed or
resolved (English or Vietnamese; case, `_`/`-` and repeated
whitespace variants included, e.g. `INCIDENT_FIXED`,
`đã sửa xong sự cố`) must embed a fenced `incident-record` JSON block
with a complete record in status `closed`/`fixed`/`resolved`, which
requires `qa_verdict: "pass"`, `merge_evidence` and `sync_evidence`.
Declaring closure before independent QA pass + merge + sync is
rejected at the source. A fix-candidate PR phrases itself as such
(`awaiting QA`) and may embed an `open` record; any embedded record
is validated either way.

Required record fields are the core's: `incident_id`, `kind`,
`status`, `owner`, `failure_stage`, `root_cause` (or
`root_cause_unknown: true` + `measurement_plan` +
`measurement_deadline`), `enforcement_point`, `fault_injection`
(`scenario` + `expected_result`), `deadline`, `evidence`, `qa_gate`,
`merge_gate`, `sync_gate`, `stale_warning`, `updated_at`.
`enforcement_point` must name a concrete gate (CI, workflow,
validator, helper, exit code, branch protection, hook, coordinator,
watchdog); advisory values — `prompt_only`, `docs_only`,
`reminder_only`, `documentation only`, in any case/spacing — and
intentions such as "team agreement" are rejected. Prompt/docs-only
is not a fix.

## Helper CLI

```bash
python3 tools/incident_gate/validate.py --dry-run
python3 tools/incident_gate/validate.py check-pr-body PR_BODY.txt
python3 tools/incident_gate/validate.py check-record RECORD.json
python3 tools/incident_gate/validate.py check-records --root .
python3 tools/incident_gate/validate.py check-changed-files CHANGED.txt
python3 -m unittest tools.incident_gate.test_validate -v
```

`check-records` scans `tools/lead_automation/incidents/`,
`tools/incident_gate/records/` and `docs/incidents/`, reports
`records_checked` and missing directories explicitly (an empty scan
is not gate evidence; `--require-records` fails on zero), and
`check-changed-files` rejects a deleted incident record file instead
of letting deletion evade the gate.

PR bodies also carry the docs-sync gate field (`docs_sync: updated`
when documentation changed in the same PR, as here); the
incident-gate workflow re-runs on PR edits so a corrected closure
declaration is re-checked without a new commit.
