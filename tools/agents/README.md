# Agent infrastructure validators (`tools/agents/`)

Validators for machine-readable agent-team infrastructure registries
(Issue #141). Each validator is fail-closed and ships with
fault-injection tests; documentation/registry files live under
`docs/agents/`.

## Infrastructure progress (`infra_progress.py`)

Validates `docs/agents/infra-progress-checklist.json`: denominator
locked per checklist version (v1 = 100) with a per-item weight
fingerprint, so in-version weight changes are rejected even when
`computed` is recomputed; binary pass values only
(`percent = 100 * sum(weight_i * pass_i) / sum(weight_i)`,
unknown/blocked/fail count as 0); evidence must be non-empty strings
and bool weights are rejected; no subjective partial credit and no
game/content scope items. `official_percent` must stay null until a
structured independent QA verdict (`verdict: pass`, `comment_id`,
40-hex `exact_head`) passes the exact head, and then must equal the
recomputed percent.

```bash
python3 tools/agents/infra_progress.py docs/agents/infra-progress-checklist.json
python3 -m unittest tools/agents/test_infra_progress.py
```

See `docs/agents/infra-progress.md` for the checklist, arithmetic,
blockers and verification gate.
