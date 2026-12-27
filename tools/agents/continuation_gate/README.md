# continuation_gate
Fault-injection harness, local/CI only.

Preflight fail-closed (2026-12-26): wrong-type, bool-as-number, NaN/Inf, huge-int, lone-surrogate, control characters, unknown fields, deep nesting and drive-letter/absolute alias, any whitespace/control in a path, C1 control (U+0080-U+009F) and path alias/traversal in `target_files` return invalid/False without raising. Run: `python3 -m unittest test_fault_injection` (12 tests).
