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

## Learning gate (`learning_gate.py`)

Validator fail-closed cho learning-gate toàn đội (Issue #141, gồm
Lead, không ngoại lệ). Chi tiết: `docs/agents/learning-gate.md`;
registry: `docs/agents/learning-gate.json`; quy tắc canonical ngắn:
`AGENTS.md` mục "Learning gate".

```text
python3 tools/agents/learning_gate.py
python3 -m unittest discover -s tools/agents -p 'test_*.py' -v
```

Exit 0 chỉ khi mọi vai (kể cả Lead) mở khóa bằng verdict PASS độc
lập và cổng game nhất quán với cổng hạ tầng. Validator đối chiếu
file thật + sha256 dưới `--root` (mặc định thư mục hiện tại), bắt
buộc `tested_exact_head` khớp verdict, incident mở khóa cần học
lại + retest cấu trúc, metadata/`status`/`enforcement` giữ
`advisory`, context mode ràng đúng event hiện tại. Registry khởi
tạo đang khóa cả 6 vai nên validator exit 1 kèm đúng 6 violation
`gate_locked` — đúng trạng thái cổng đang đóng, advisory cho tới
QA PASS exact-head + merge `main` có SHA + sync/checksum bản
deploy (nếu có).

Validator: qa_verdict.exact_head must equal main_sha (qa_verdict_exact_head_mismatch).

## Trial freeze (`trial_freeze/`)

Fail-closed validator for the frozen trial-unknown + pilot-20 protocol
(Issue #259): manifest `docs/agents/trial-freeze-manifest-pilot20.json`,
protocol `docs/agents/trial-freeze-manifest-pilot20.md`. Pickup and Lead
response each `<= 60` seconds, heartbeat gaps `<= 300` seconds, 20
consecutive clean pilot samples, sentinel off, dirty samples excluded
with reasons and reset the streak, FAIL does not move the
2027-01-02T18:00:00+07:00 deadline (one-time extension decided by Hao
2026-12-27 21:16+07, Lead ASSIGN 8122439983 on Issue #259; final
deadline, no further extension), `official_percent` stays null.
Intermediate milestones (latest): 2026-12-29T12:00+07:00 critical PR
#299/#300/#301 QA PASS/merge/sync/canary + Flex/Content canary;
2026-12-30T18:00+07:00 freeze manifest/start trial unknown;
2026-12-31T18:00+07:00 trial conclusion/fixes;
2027-01-01T18:00+07:00 first pilot-20 conclusion;
2027-01-02T18:00+07:00 pilot rerun if needed + QA locks
`official_percent` or FAIL. The validator rejects the old
2026-12-30 deadline fail-closed.

```bash
python3 tools/agents/trial_freeze/trial_freeze_validator.py \
  docs/agents/trial-freeze-manifest-pilot20.json
python3 -m unittest discover -s tools/agents/trial_freeze -p 'test_*.py' -v
```

Fail-closed F1-F4 (QA FAIL PR #266): no clean sample or pilot pass
before activation (valid freeze, sample 40-hex `exact_head`/`main_sha`
matching the freeze, `assign_at` after `frozen_at`); exact key
allowlists for every nested manifest object; duplicate JSON keys and
NaN/Infinity rejected on ingestion; wrong types fail closed without
raising, strict-int thresholds, allowlisted sample timestamps,
strictly increasing `heartbeat_at`, no control/surrogate ids.
Residual (QA FAIL 8093168517): escaped field names + ASCII-escaped
CLI JSON, so unknown surrogate keys (top/nested) exit 2 with
readable errors; timestamps are ISO-8601 `T`-separator + timezone
allowlisted (`X`/`_`/space separators rejected).

## Breaker gate caller adapter (`lead_decision_gate/caller_adapter.py`)

Canonical caller seam for the breaker gate (Issue #259):
`CallerAdapter(sender).send_signal(observer, request,
idempotency_key)` calls `lead_decision_gate.decide` before any
controlled/experimental signal and invokes the sender callback only
on `allow`; deny/escalate/fail-closed/malformed/stale state and
gate/sender exceptions never send (a gate report with
wrong-typed or out-of-range numeric subfields -- huge-int, negative
or over the deterministic caps: remaining/budget within the 200
breaker limit, `github_attempts`/`queue_depth` at most 100000,
queue age at most 31536000s -- fails closed as
`malformed_gate_report` evidence, sender never called; strict
presence of every canonical field at every level (report,
thresholds, observer, worker, alert, override incl.
approved_by/explicit/reason, breaker views; numeric and
non-numeric alike, no defaulting/coercion) and no unknown extra
fields at any level fail closed the same way; non-finite
NaN/Infinity seam values are
sanitized to string names in the echoed evidence so it stays strict
JSON; a sender-returned `breaker_after` is recorded as
sender-observed only when it passes the same strict shape/range
validation, otherwise the projection stays and
`sender_breaker_after_malformed` is surfaced), duplicate
idempotency keys never
send twice, and every outcome is JSON evidence with
`report_to_hao`/`actionable`, `attempt_budget`,
`breaker_before`/`breaker_after` and `overhead_ms`. CLI is a canary
(`real_signal_sent: false`). Tests:
`python3 tools/agents/lead_decision_gate/test_caller_adapter.py`.
Details and residual live-caller work:
`docs/agents/breaker-gate-production.md`.

## Heartbeat-owner fixtures (`heartbeat_owner/`)

Pilot contract + fixtures only (Issue #259): contract
`docs/agents/heartbeat-owner-contract.md`, fixtures
`tools/agents/heartbeat_owner/fixtures.json` (116 cases, 13 categories,
10 actions). Owner/duplicate-loser boundaries: duplicate-loser silent
at heartbeat age `<= 240` seconds, surrogate only with real new
progress, stale at `>= 300` seconds, escalate after 2 no-progress
cycles; unchanged `progress_fingerprint` must not produce an empty
heartbeat. Required heartbeat fields, idempotency
`event_id + progress_fingerprint + window`, and fail-closed handling are
defined in the contract: exact 20-field input (missing/extra rejected),
exact string/bool/int types with no coercion, numeric domains
(fence >= 1, finite age/cycles/timestamp offset), `assigned` never
writes (only `claimed`/`working`), and unknown role/event/fence/target
is zero-write. This does not wire any production helper/hook/cron/
Sentinel path: Dev-Platform owns helper/wiring, QA verdicts the exact
head independently before any final pilot, and each role still needs
its own sync/canary. `official_percent` stays null.

```bash
python3 tools/agents/heartbeat_owner/test_fixtures.py
```

## Reconcile caller concurrency (`lead_automation/reconcile_caller.py`)

`run_once` serializes fetch/reconcile/execute/save behind an
inter-process flock on `<ledger>.lock` (state/ledger re-read
inside the lock; lock failure/timeout fails closed with zero
executions), and the public `save_state` takes the same pass lock
itself (internal unlocked save for callers already holding it),
strict-validates ledger/seq before writing (malformed =
`CallerError`, zero-write, existing state byte-identical), and
uses unique per-process/thread tmp files with fsync + atomic
replace. `lock_timeout_s` is a finite number in `[0, 3600]` or
exactly `-1` (single non-blocking attempt, same as `0`); CLI
`--dry-run` is zero-write and `--dry-run --confirm-executed` is
rejected zero-write; empty/whitespace confirm keys are rejected.
Regression in `tools/lead_automation/test_reconcile_caller.py`:
4 threads and 4 processes on one ledger execute exactly once,
crash=0; concurrent direct saves keep 160/160 and 8/8 keys over
repeated rounds; dry-run/malformed-save/lock/confirm seams are
zero-write fail-closed. Contract + residual:
`docs/agents/reconcile-loop.md`.
