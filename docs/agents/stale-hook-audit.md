# Stale hook audit

Gate chạy trước ping/takeover trên đường production thật
`tools/lead_automation/watchdog_takeover.py` (Issue #259, PR #261;
QA FAIL `8089916578` trên head `81d729b` vì bản đầu chỉ là pure
validator chưa wiring).

## Đường production

- `WatchdogTakeover.tick(..., stale_hook_snapshot=<snapshot>)` và
  `run_tick(..., stale_hook_snapshot=<snapshot>)` classify snapshot
  bằng `tools/agents/stale_hook_audit/validate_stale_hook_audit.py`
  trước mọi ingest/ladder step.
- CLI: `python3 tools/lead_automation/watchdog_takeover.py tick
  --state <state.json> --events <events.json> --now <epoch>
  --stale-hook-snapshot <snapshot.json>`.
- Chỉ `fresh` mới đi tiếp ping/escalate/takeover như cũ (duplicate/
  superseded/fence giữ nguyên cơ chế hiện hành sau gate).
- `stale` hoặc `invalid` (kể cả snapshot không đọc/parse được, hoặc
  validator không nạp được): tick bị chặn fail-closed, phát đúng một
  action `stale_hook_gate_blocked` với `writes: 0` — không ingest,
  không ghi state, không ping/takeover, không chạm dedupe set; CLI
  thoát mã 2 và không chạm file state. Tick fresh sau đó vẫn ping
  đúng một lần.
- Scenario fault-injection: `watchdog_takeover.py simulate
  stale_hook_gate` (stale chặn, fresh ping một lần, tick trùng
  không ping lại).

## Schema snapshot (strict, fail-closed)

```json
{
  "hook": {"polled_at": "<ISO tz>", "status_seq": 1268,
           "main_sha": "<40 hex lowercase>", "reason": "watchdog",
           "watchdog_checked_at": "<ISO tz, optional>"},
  "observed": {"checked_at": "<ISO tz>", "status_seq": 1268,
               "main_sha": "<40 hex lowercase>", "open_prs": 20},
  "thresholds": {"max_payload_age_s": 600, "max_seq_lag": 10}
}
```

- Exact keys mọi cấp; extra/unknown nested key là `invalid`.
- `watchdog_checked_at` vắng mặt thì dùng `polled_at`; có mặt mà
  null/rỗng/sai kiểu/naive là `invalid` (vắng mặt khác null).
- `reason` non-blank, không control char, không surrogate.
- Preflight chung: duplicate JSON key, surrogate/control trong mọi
  string (kể cả key), huge int, NaN/Infinity, deep nesting, sai
  kiểu, unknown key đều `invalid`. Schema không có trường path nên
  giá trị dạng path chỉ vào được qua unknown key và bị reject.
- `stale` khi payload age vượt `max_payload_age_s`, timestamp tương
  lai, seq lag vượt `max_seq_lag`, seq âm lag, hoặc main SHA lệch.

Validator tự nó không gọi GitHub và không ghi gì (`writes: 0` mọi
kết quả); enforcement nằm ở điểm wiring trong `watchdog_takeover`.
Chưa tuyên bố machine-enforced production toàn đội trước QA
re-verdict exact-head + Lead merge.
