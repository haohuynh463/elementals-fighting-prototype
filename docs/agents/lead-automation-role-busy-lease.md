# Lead automation role-busy lease
role_busy_gate rejects other active event zero-write unless explicit supersede; ping_gate cooldown >=180s duplicate zero-write. Chưa production canary.

Fail-closed strictness (fix PR #255 F1-F3, QA FAIL 8083933164):
- F1: every expectation must be a dict with role in the ROLE_LABEL enum, a strict non-empty event_id (no whitespace), and state in {assigned, claimed, working, blocked, needs-help, ready, done}; missing/wrong-typed/unknown values reject `corrupt_expectation` with `writes: 0`, never `role_free`. The role/event_id arguments are validated the same way. `done` is terminal/free; other known states are active/busy.
- F2: only `supersede is True` supersedes; `"false"`, `1`, or any non-bool rejects `invalid_input` zero-write. A valid supersede covers every active lease of the role and returns them deterministically as `superseded: [event_id, ...]`; without supersede all busy leases are reported as `existing_events`.
- F3: `ping_gate` requires `last_ping_at` finite, non-negative, and not in the future; bool/NaN/inf/negative/future rejects `corrupt_last_ping` zero-write, so `retry_after_s` always stays within `[0, cooldown_s]`.
- F1 residual: `role` is type-checked with `isinstance(role, str)` before any `ROLE_LABEL` lookup on both the argument and expectation paths, so unhashable list/dict (and bool/None/number) roles reject `invalid_input`/`corrupt_expectation` with `writes: 0` instead of raising `TypeError`.
