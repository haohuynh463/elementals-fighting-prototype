# Continuation stale fault injection
Stale>300s ping1, ping2, fence/takeover one winner. Chưa production deployed.

Preflight table (PR #244, emergency 2026-12-26): tick/takeover reject huge-int, NaN/Inf, bool and wrong-type progress without OverflowError; heartbeat/done reject lone-surrogate, control characters, unknown fields, nested/wrong-type values, huge-int counters and `target_files` alias/traversal (including drive-letter/absolute alias and any whitespace/control in a path) and C1 control characters (U+0080-U+009F). Valid heartbeat/done/takeover paths unchanged; 12/12 unit tests pass locally, CI exact-head is the QA evidence.
