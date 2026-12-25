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
