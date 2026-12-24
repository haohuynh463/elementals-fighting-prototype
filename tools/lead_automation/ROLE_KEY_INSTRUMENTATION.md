# Role-key fail-closed + receipt verification + instrumentation (Issue #141 P0)

Canonical module: `tools/lead_automation/role_key_instrumentation.py`
Tests: `tools/lead_automation/test_role_key_instrumentation.py` (fault injection, in Lead Automation CI)

## Contract

- `validate_role_key(role, role_key)`: missing / empty / malformed /
  mismatched / unknown-role keys fail closed with a classified code
  (`role_key_missing`, `role_key_empty`, `role_key_malformed`,
  `role_key_mismatch`, `role_unknown`). The key value is never echoed.
  Only production-verified keys are pinned (`platform=t`, `lead=l`);
  other roles must pass an explicit expected mapping after Lead verifies
  their key — unknown roles never send.
- `guard_send(role, role_key, send_fn)`: on an invalid key the send
  function is never called and no receipt is fabricated
  (`receipt: null`, `sent: false`). Send exceptions are classified
  (`send_failed`), not propagated.
- `verify_receipt(receipt, role=, event_id=, seq=)`: post-deploy receipt
  must match role/event_id/seq exactly. Missing, malformed (including
  boolean/string/non-positive `seq`) or mismatched receipts return a
  deterministic alert/BLOCKED classification — never silence, never a
  crash.
- `build_timeline(events)`: instrumentation schema for
  assign → webhook → queue → send → destination → CLAIM. Each segment
  records timestamp + clock source; missing/malformed/naive-timestamp
  segments are explicit `unknown` and are never inferred. Deltas exist
  only between consecutive known segments. Overhead is measurable via
  `measure_overhead_ms()` / `--benchmark`.

## Gates

This module performs no network, deploy or signal activity. Wiring it
into a Worker/hook, any deploy, and any controlled signal remain
separate Lead-gated steps under the breaker gate (stop experimental
signals when remaining <20/200 or github >80/100 unless Lead explicitly
overrides with an attempt budget). Process FAIL / pilot FAIL stay open.
